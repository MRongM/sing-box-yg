import datetime as dt
import http.client
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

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

    def test_legacy_utc_boundaries_are_inclusive_without_overlap(self):
        rules = usage.legacy_desired("sbyg", 6, beijing(2026, 12, 31), {8443}, {443})
        self.assertEqual(rules["m202612_upload_6_tcp_8443"], (
            "PM_SBYG_I", "-p", "tcp", "-m", "tcp", "--dport", "8443", "-m", "time",
            "--datestart", "2026-11-30T16:00:00", "--datestop", "2026-12-31T15:59:59"))
        self.assertEqual(rules["m202701_download_6_udp_443"][5:11], (
            "--sport", "443", "-m", "time", "--datestart", "2026-12-31T16:00:00"))

    def test_legacy_parsing_and_rule_recreation(self):
        marker = "m202612_upload_4_tcp_8443_1234567812345678"
        parsed = usage.legacy_rules("sbyg", 4, "\n".join((
            ":PM_SBYG_I - [0:0]", ":PM_SBYG_O - [0:0]",
            "[3:120] -A INPUT -j PM_SBYG_I", "[3:120] -A OUTPUT -j PM_SBYG_O",
            "[1:1] -A OUTSIDE -j DROP", '[2:100] -A PM_SBYG_I -p tcp -m tcp --dport 8443'
            ' -m time --datestart 2026-11-30T16:00:00 --datestop 2026-12-31T15:59:59'
            ' -m comment --comment "pm_' + marker + '"',
        )))
        self.assertEqual(parsed[:2], ({"PM_SBYG_I", "PM_SBYG_O"}, {"INPUT", "OUTPUT"}))
        self.assertEqual(usage.Legacy.counters({4: parsed}), {marker: 100})
        table = usage.TABLES["sbyg"]
        state = usage.merge(None, table, "boot:iptables", {marker: 100})
        state = usage.merge(state, table, "boot:iptables", {marker: 130})
        new_marker = marker[:-16] + "78abcd1278abcd12"
        state = usage.merge(state, table, "boot:iptables", {new_marker: 149})
        self.assertEqual(state["months"]["202612"]["upload"], 279)

    def test_backend_auto_and_saved_state_compatibility(self):
        args = (beijing(2026, 12, 31), {8443}, set())
        with patch.object(usage.shutil, "which", return_value=None):
            self.assertEqual(usage.backend_for("auto", None, *args), "iptables")
        self.assertEqual(usage.backend_for("auto", {}, *args), "nft")
        self.assertEqual(usage.backend_for("auto", {"backend": "iptables"}, *args), "iptables")
        with self.assertRaises(ValueError):
            usage.backend_for("iptables", {}, *args)


    def test_interface_baseline_mapping_reboot_and_quota_header(self):
        table = usage.TABLES["sbyg"]
        state = usage.merge_interface(None, table, "ens3", "boot-a", (1000, 2000),
                                      beijing(2026, 12, 10, 12))
        self.assertEqual(state["months"]["202612"], {"upload": 0, "download": 0})
        state = usage.merge_interface(state, table, "ens3", "boot-a", (1300, 2400),
                                      beijing(2026, 12, 10, 12, 1))
        self.assertEqual(state["months"]["202612"], {"upload": 400, "download": 300})
        state = usage.merge_interface(state, table, "ens3", "boot-b", (50, 70),
                                      beijing(2026, 12, 10, 12, 2))
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "usage.json"
            usage.persist(path, state)
            total = 10 * 1024 ** 4
            self.assertEqual(usage.userinfo(path, "sbyg", beijing(2026, 12, 10), total),
                             f"upload=470; download=350; total={total}; "
                             f"expire={int(beijing(2027, 1, 1).timestamp())}")

    def test_cumulative_display_sums_all_months_without_quota(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "usage.json"
            usage.persist(path, {"source": usage.TABLES["sbyg"], "months": {
                "202611": {"upload": 100, "download": 200},
                "202612": {"upload": 23, "download": 45},
                "202701": {"upload": 1, "download": 2},
            }})
            self.assertEqual(usage.userinfo(path, "sbyg", beijing(2027, 2, 1), cumulative=True),
                             "upload=124; download=247")
            self.assertEqual(usage.userinfo(path, "sbyg", beijing(2026, 12, 10)),
                             "upload=23; download=45")

    def test_interface_delta_splits_at_beijing_month_boundary(self):
        table = usage.TABLES["sbyg"]
        state = usage.merge_interface(None, table, "ens3", "boot", (0, 0),
                                      beijing(2026, 12, 31, 23, 59))
        state = usage.merge_interface(state, table, "ens3", "boot", (120, 240),
                                      beijing(2027, 1, 1, 0, 1))
        self.assertEqual(state["months"]["202612"], {"upload": 120, "download": 60})
        self.assertEqual(state["months"]["202701"], {"upload": 120, "download": 60})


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
