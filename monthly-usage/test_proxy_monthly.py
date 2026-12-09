import datetime as dt
import http.client
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest

import proxy_monthly as usage


def beijing(year, month, day, hour=0, minute=0):
    return dt.datetime(year, month, day, hour, minute, tzinfo=usage.BEIJING)


class AccountingTest(unittest.TestCase):
    def test_kernel_rules_separate_both_directions_and_use_utc_boundaries(self):
        rules = usage.make_rules(usage.TABLES["sbyg"], None, beijing(2026, 12, 31), {8443}, {54321})
        self.assertIn('tcp dport { 8443 } meta time >= "2026-11-30 16:00:00"', rules)
        self.assertIn('udp sport { 54321 } meta time >= "2026-11-30 16:00:00"', rules)
        self.assertIn('meta time < "2026-12-31 16:00:00" counter name m202612_upload', rules)
        self.assertIn('meta time >= "2026-12-31 16:00:00" meta time < "2027-01-31 16:00:00"'
                      ' counter name m202701_download', rules)
        self.assertNotIn("prerouting", rules)
        self.assertNotIn("postrouting", rules)

    def test_reconfiguration_keeps_existing_counters(self):
        rules = usage.make_rules(usage.TABLES["sbyg"], (4, {"m202612_upload": 23}),
                                 beijing(2026, 12, 31), {8443}, set())
        self.assertIn("flush chain", rules)
        self.assertNotIn("add counter inet proxy_monthly_sbyg m202612_upload", rules)
        self.assertIn("counter name m202612_upload", rules)

    def test_monthly_totals_survive_restart_and_reboot_without_double_counting(self):
        table = usage.TABLES["argosbx"]
        december = {"m202612_upload": 55, "m202612_download": 194}
        state = usage.merge(None, table, "boot-a:1", december)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "usage.json"
            usage.persist(path, state)
            state = usage.merge(usage.load(path), table, "boot-a:1", december)
            state = usage.merge(state, table, "boot-b:1", {"m202612_upload": 13,
                                "m202612_download": 26, "m202701_upload": 3})
            usage.persist(path, state)
            self.assertEqual(usage.userinfo(path, "argosbx", beijing(2026, 12, 31, 23, 59)),
                             "upload=68; download=220")
            self.assertEqual(usage.userinfo(path, "argosbx", beijing(2027, 1, 1)),
                             "upload=3; download=0")
            self.assertIsNone(usage.userinfo(path, "sbyg", beijing(2027, 1, 1)))


class SubscriptionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        self.body = b"proxies: []\n"
        (folder / "clmi.yaml").write_bytes(self.body)
        (folder / "sbox.json").write_bytes(b"{}")
        (folder / "jhsub.txt").write_bytes(b"text")
        (folder / "subtoken.log").write_bytes(b"private-token\n")
        (folder / "sb.json").write_bytes(b"never serve server config")
        self.state = folder / "usage.json"
        month = dt.datetime.now(usage.BEIJING).strftime("%Y%m")
        usage.persist(self.state, {"source": usage.TABLES["sbyg"], "months": {
            month: {"upload": 123, "download": 987},
        }})
        args = SimpleNamespace(instance="sbyg", config_dir=folder, state=self.state)
        self.server = usage.SubscriptionServer(("127.0.0.1", 0), usage.handler(args))
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, path, method="GET"):
        client = http.client.HTTPConnection(*self.server.server_address, timeout=2)
        try:
            client.request(method, path)
            reply = client.getresponse()
            return reply.status, reply.getheader("Subscription-Userinfo"), reply.read()
        finally:
            client.close()

    def test_get_and_head_return_standard_header_and_leave_yaml_unchanged(self):
        self.assertEqual(self.request("/private-token/clmi.yaml?refresh=1"),
                         (200, "upload=123; download=987", self.body))
        self.assertEqual(self.request("/private-token/clmi.yaml", "HEAD"),
                         (200, "upload=123; download=987", b""))

    def test_other_subscriptions_and_missing_stats_still_work(self):
        self.assertEqual(self.request("/private-token/sbox.json"), (200, None, b"{}"))
        self.assertEqual(self.request("/private-token/jhsub.txt"), (200, None, b"text"))
        self.state.write_bytes(b"damaged")
        self.assertEqual(self.request("/private-token/clmi.yaml"), (200, None, self.body))

    def test_rejects_wrong_token_and_paths_outside_allowlist(self):
        for path in ("/incorrect/clmi.yaml", "/private-token/sb.json",
                     "/private-token/%2e%2e%2fsb.json", "/private-token/"):
            self.assertEqual(self.request(path)[:2], (404, None))


if __name__ == "__main__":
    unittest.main()
