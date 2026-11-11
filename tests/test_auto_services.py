"""验证自动部署的服务持久化、隧道就绪和 HTTP 内容校验。"""
import os
import functools
import http.server
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest

from test_auto_deploy import SOURCE, function_source


class AutoServiceTests(unittest.TestCase):
    def test_systemd_service_is_enabled_and_supervised(self):
        function = function_source("auto_install_service")
        self.assertTrue(function, "缺少自动服务安装")
        with tempfile.TemporaryDirectory(prefix="sbyg-service-") as tmp:
            root = Path(tmp)
            log = root / "commands"
            function = function.replace("/etc/systemd/system", str(root))
            harness = """
red(){ echo "$*" >&2; }
systemctl(){ echo "$*" >> "$TEST_LOG"; }
""" + function + '\nauto_install_service sbyg-subscription /usr/bin/busybox "httpd -f -p 0.0.0.0:12345 -h /root/websbox"\n'
            result = subprocess.run(["/bin/bash", "-c", harness], capture_output=True, text=True,
                                    env={**os.environ, "TEST_LOG": str(log)})
            self.assertEqual(result.returncode, 0, result.stderr)
            unit = (root / "sbyg-subscription.service").read_text()
            self.assertIn("Restart=on-failure", unit)
            self.assertIn("0.0.0.0:12345", unit)
            self.assertIn("enable --now sbyg-subscription.service", log.read_text())

    def test_core_service_has_no_dependency_on_itself(self):
        function = function_source("auto_install_service")
        with tempfile.TemporaryDirectory(prefix="sbyg-core-unit-") as tmp:
            root = Path(tmp)
            function = function.replace("/etc/systemd/system", str(root))
            harness = 'systemctl(){ :; }\n' + function + '\nauto_install_service sing-box /etc/s-box/sing-box "run -c /etc/s-box/sb.json"\n'
            result = subprocess.run(["/bin/bash", "-c", harness], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            unit = (root / "sing-box.service").read_text()
            self.assertIn("Restart=on-failure", unit)
            self.assertNotIn("After=network-online.target sing-box.service", unit)

    def test_tunnel_ready_handles_one_url_line_and_rejects_503(self):
        function = function_source("auto_tunnel_ready")
        parser = function_source("argo_domain")
        self.assertTrue(function and parser, "缺少临时隧道就绪检测")
        with tempfile.TemporaryDirectory(prefix="sbyg-tunnel-") as tmp:
            root = Path(tmp)
            (root / "argo.log").write_text("tunnel available at https://example-test.trycloudflare.com\n")
            functions = (parser + function).replace("/etc/s-box", str(root))
            harness = "sleep(){ :; }\ncurl(){ printf '%s' \"$HTTP_STATUS\"; }\n" + functions + "\nauto_tunnel_ready\n"
            for status in ("400", "404", "503"):
                result = subprocess.run(["/bin/bash", "-c", harness], text=True, capture_output=True,
                                        env={**os.environ, "HTTP_STATUS": status}, timeout=5)
                self.assertEqual(result.returncode == 0, status != "503", result.stderr)

    def test_wrong_http_content_is_not_reported_as_success(self):
        function = function_source("auto_show_subscriptions")
        with tempfile.TemporaryDirectory(prefix="sbyg-content-") as tmp:
            root = Path(tmp)
            for name, text in {"subport.log": "12345", "subtoken.log": "fake-token",
                               "server_ip.log": "192.0.2.1", "clmi.yaml": "proxies: []",
                               "sbox.json": "{}", "jhsub.txt": "vmess://test"}.items():
                (root / name).write_text(text)
            harness = 'red(){ echo "$*" >&2; }\ngreen(){ :; }\ncurl(){ echo "wrong website"; }\n'
            harness += function.replace("/etc/s-box", str(root)) + "\nauto_show_subscriptions\n"
            result = subprocess.run(["/bin/bash", "-c", harness], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0, "错误的 HTTP 页面不应通过订阅验证")
            self.assertNotIn("Mihomo:", result.stdout)

    def test_auto_dispatch_does_not_use_first_install_marker(self):
        self.assertIn("auto_install_dependencies", function_source("one_click_deploy"))
        self.assertTrue('sbyg_refresh' in SOURCE)

    def test_real_http_server_serves_all_subscription_files(self):
        with tempfile.TemporaryDirectory(prefix="sbyg-http-") as tmp:
            root = Path(tmp)
            web = root / "web" / "fake-token"
            web.mkdir(parents=True)
            contents = {"clmi.yaml": "proxies: []\n", "sbox.json": '{"outbounds": []}\n',
                        "jhsub.txt": "vmess://test\n"}
            for name, text in contents.items():
                (root / name).write_text(text)
                (web / name).symlink_to(root / name)
            class QuietHandler(http.server.SimpleHTTPRequestHandler):
                def log_message(self, *args):
                    pass
            handler = functools.partial(QuietHandler, directory=str(root / "web"))
            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                (root / "subport.log").write_text(str(server.server_port))
                (root / "subtoken.log").write_text("fake-token")
                (root / "server_ip.log").write_text("192.0.2.1")
                function = function_source("auto_show_subscriptions").replace("/etc/s-box", str(root))
                harness = 'red(){ echo "$*" >&2; }\ngreen(){ :; }\n' + function + '\nauto_show_subscriptions\n'
                result = subprocess.run(["/bin/bash", "-c", harness], text=True, capture_output=True,
                                        env={**os.environ, "http_proxy": "http://127.0.0.1:1"}, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                for name in contents:
                    self.assertIn(f"/fake-token/{name}", result.stdout)
            finally:
                server.shutdown()
                server.server_close()
                worker.join()

    def test_openrc_service_is_supervised_and_enabled(self):
        function = function_source("auto_install_service")
        with tempfile.TemporaryDirectory(prefix="sbyg-openrc-") as tmp:
            root = Path(tmp)
            log = root / "commands"
            function = function.replace("/etc/init.d", str(root))
            harness = """
apk(){ :; }
rc-update(){ echo "update $*" >> "$TEST_LOG"; }
rc-service(){ echo "service $*" >> "$TEST_LOG"; }
""" + function + '\nauto_install_service sbyg-argo /bin/bash /etc/s-box/run-argo.sh\n'
            result = subprocess.run(["/bin/bash", "-c", harness], capture_output=True, text=True,
                                    env={**os.environ, "TEST_LOG": str(log)})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("supervisor=supervise-daemon", (root / "sbyg-argo").read_text())
            self.assertIn("update add sbyg-argo default", log.read_text())
            self.assertIn("service sbyg-argo start", log.read_text())

    def test_dependency_install_failure_stops_before_services(self):
        function = function_source("auto_install_dependencies")
        harness = 'red(){ :; }\ngreen(){ :; }\napt-get(){ return 1; }\n' + function + '\nauto_install_dependencies\n'
        result = subprocess.run(["/bin/bash", "-c", harness], capture_output=True, text=True, env={"PATH": "/nonexistent"})
        self.assertNotEqual(result.returncode, 0)

    def test_tunnel_restart_refreshes_subscriptions_without_stale_hostname(self):
        with tempfile.TemporaryDirectory(prefix="sbyg-restart-") as tmp:
            root = Path(tmp)
            box = root / "box"
            tools = root / "bin"
            box.mkdir()
            tools.mkdir()
            (box / "sb.json").write_text('{"inbounds":[{"type":"vmess","listen_port":8080}]}')
            cloudflared = box / "cloudflared"
            cloudflared.write_text('#!/bin/sh\necho "https://$TEST_DOMAIN.trycloudflare.com"\nexec /bin/sleep 20\n')
            cloudflared.chmod(0o755)
            (tools / "curl").write_text('#!/bin/sh\nprintf 400\n')
            (tools / "curl").chmod(0o755)
            refresh = root / "sb"
            refresh.write_text('#!/bin/sh\nprintf "%s\\n" "$TEST_DOMAIN" >> "$TEST_REFRESH"\n')
            refresh.chmod(0o755)
            functions = "\n".join(function_source(name) for name in ("argo_domain", "auto_tunnel_ready", "auto_start_tunnel", "auto_wait_tunnel_refresh"))
            functions = functions.replace("/etc/s-box", str(box)).replace("/usr/bin/sb", str(refresh))
            harness = """
red(){ echo "$*" >&2; }
cloudflaredargo(){ :; }
sleep(){ /bin/sleep 0.1; }
auto_install_service(){ /bin/bash "$3" > "$TEST_LOG" 2>&1 & service_pid=$!; }
""" + functions + """
trap 'if [[ -n $service_pid ]]; then kill "$service_pid" 2>/dev/null; wait "$service_pid" 2>/dev/null; fi' EXIT
for TEST_DOMAIN in first-test second-test; do
export TEST_DOMAIN
auto_start_tunnel || exit 1
grep -q "$TEST_DOMAIN.trycloudflare.com" "$TEST_BOX/argo.ready" || exit 1
kill "$service_pid"
wait "$service_pid" 2>/dev/null
service_pid=
done
"""
            result = subprocess.run(["/bin/bash", "-c", harness], capture_output=True, text=True, timeout=10,
                                    env={**os.environ, "PATH": str(tools) + ":" + os.environ["PATH"],
                                         "TEST_LOG": str(root / "service.log"), "TEST_BOX": str(box),
                                         "TEST_REFRESH": str(root / "refreshed")})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((root / "refreshed").read_text().splitlines(), ["first-test", "second-test"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
