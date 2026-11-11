"""验证一键部署的编排和失败处理；所有服务器操作均由测试桩隔离。"""
from pathlib import Path
import os
import re
import subprocess
import tempfile
import unittest


SOURCE = (Path(__file__).resolve().parents[1] / "sb.sh").read_text()


def function_source(name):
    start = SOURCE.find(f"{name}(){{")
    if start < 0:
        return ""
    end = re.search(r"(?m)^}\n(?=\n(?:[A-Za-z_]\w*\(\)\{|if\b|clear\b))", SOURCE[start:])
    if end is None:
        raise AssertionError(f"无法提取函数 {name}")
    return SOURCE[start:start + end.end()]


class AutoDeployTests(unittest.TestCase):
    def run_auto(self, failing=""):
        function = function_source("one_click_deploy")
        self.assertTrue(function, "缺少一键部署入口")
        harness = """
red(){ :; }
green(){ :; }
auto_install_dependencies(){ echo dependencies; [ "$FAIL" != dependencies ]; }
instsllsingbox(){ echo install; [ "$FAIL" != install ]; }
auto_verify_listeners(){ echo listeners; [ "$FAIL" != listeners ]; }
auto_clear_firewall(){ echo firewall; [ "$FAIL" != firewall ]; }
auto_configure_bbr(){ echo bbr; [ "$FAIL" != bbr ]; }
auto_forward_udp(){ echo forwarding; [ "$FAIL" != forwarding ]; }
cfargo(){ echo tunnel; [ "$FAIL" != tunnel ]; }
ipsub(){ echo subscription; [ "$FAIL" != subscription ]; }
auto_show_subscriptions(){ echo links; [ "$FAIL" != links ]; }
""" + function + "\none_click_deploy\n"
        return subprocess.run(["/bin/bash", "-c", harness], text=True, capture_output=True,
                              env={"PATH": "/usr/bin:/bin", "FAIL": failing})

    def test_success_runs_all_steps_in_order(self):
        result = self.run_auto()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), ["dependencies", "firewall", "bbr", "install", "listeners", "forwarding", "tunnel", "subscription", "links"])

    def test_failure_stops_before_later_steps(self):
        for failed in ("dependencies", "install", "listeners", "firewall", "bbr", "forwarding", "tunnel", "subscription"):
            with self.subTest(failed=failed):
                result = self.run_auto(failed)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout.splitlines()[-1], failed)

    def test_auto_entry_is_before_interactive_menu(self):
        self.assertTrue('one_click_deploy' in SOURCE)
        self.assertTrue('--auto' in SOURCE)
        self.assertLess(SOURCE.index('one_click_deploy\n'), SOURCE.index('readp "请输入数字【0-16】'))

    def test_udp_rules_target_the_installed_ports_and_persist(self):
        with tempfile.TemporaryDirectory(prefix="sbyg-forward-") as tmp:
            root = Path(tmp)
            box = root / "box"
            systemd = root / "systemd"
            box.mkdir()
            systemd.mkdir()
            (box / "sb.json").write_text('{"inbounds":[{"type":"hysteria2","listen_port":12345},{"type":"tuic","listen_port":23456}]}')
            function = function_source("auto_forward_udp").replace("/etc/s-box", str(box)).replace("/etc/systemd/system", str(systemd))
            harness = """
red(){ echo "$*" >&2; }
yellow(){ :; }
iptables(){ echo "iptables $*" >> "$TEST_LOG"; [[ " $* " != *" -C "* ]]; }
ip6tables(){ echo "ip6tables $*" >> "$TEST_LOG"; [[ " $* " != *" -C "* ]]; }
systemctl(){ echo "systemctl $*" >> "$TEST_LOG"; [[ "$1" != is-enabled ]]; }
""" + function + "\nauto_forward_udp\n"
            log = root / "commands.log"
            result = subprocess.run(["/bin/bash", "-c", harness], text=True, capture_output=True,
                                    env={**os.environ, "TEST_LOG": str(log)})
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            commands = log.read_text()
            self.assertIn("-A PREROUTING -p udp --dport 42000:42100 -j DNAT --to-destination :12345", commands)
            self.assertIn("-A PREROUTING -p udp --dport 54000:54100 -j DNAT --to-destination :23456", commands)
            self.assertEqual(commands.count("-A PREROUTING"), 4)
            restore = (box / "restore-udp-forward.sh").read_text()
            self.assertIn("iptables -t nat -C PREROUTING", restore)
            self.assertIn("ip6tables -t nat -C PREROUTING", restore)
            self.assertIn("ExecStart=" + str(box / "restore-udp-forward.sh"),
                          (systemd / "sbyg-udp-forward.service").read_text())

    def test_firewall_cleanup_sets_accept_before_flushing_both_families(self):
        with tempfile.TemporaryDirectory(prefix="sbyg-firewall-") as tmp:
            log = Path(tmp) / "commands.log"
            function = function_source("auto_clear_firewall")
            harness = """
green(){ :; }
red(){ echo "$*" >&2; }
systemctl(){ return 1; }
iptables(){ echo "iptables $*" >> "$TEST_LOG"; }
ip6tables(){ echo "ip6tables $*" >> "$TEST_LOG"; }
""" + function + "\nauto_clear_firewall\n"
            result = subprocess.run(["/bin/bash", "-c", harness], capture_output=True, text=True,
                                    env={**os.environ, "TEST_LOG": str(log)})
            self.assertEqual(result.returncode, 0, result.stderr)
            commands = log.read_text().splitlines()
            for fw in ("iptables", "ip6tables"):
                for chain in ("INPUT", "FORWARD", "OUTPUT"):
                    self.assertLess(commands.index(f"{fw} -P {chain} ACCEPT"), commands.index(f"{fw} -F"))
                self.assertIn(f"{fw} -X", commands)

    def test_subscription_output_requires_all_files_to_be_reachable(self):
        with tempfile.TemporaryDirectory(prefix="sbyg-links-") as tmp:
            box = Path(tmp)
            for name, value in {"subport.log": "12345", "subtoken.log": "test-token",
                                "server_ip.log": "192.0.2.1", "clmi.yaml": "proxies: []",
                                "sbox.json": "{}", "jhsub.txt": "test"}.items():
                (box / name).write_text(value)
            function = function_source("auto_show_subscriptions").replace("/etc/s-box", str(box))
            harness = """
red(){ echo "$*" >&2; }
green(){ :; }
curl(){ [[ "$*" != *"$FAIL_FILE"* ]] || return 1; local url=${!#}; cat "$TEST_BOX/${url##*/}"; }
""" + function + "\nauto_show_subscriptions\n"
            for failed in ("", "sbox.json"):
                result = subprocess.run(["/bin/bash", "-c", harness], text=True, capture_output=True,
                                        env={**os.environ, "FAIL_FILE": failed or "never-matches", "TEST_BOX": str(box)})
                if failed:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertNotIn("Mihomo:", result.stdout)
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn("http://192.0.2.1:12345/test-token/clmi.yaml", result.stdout)

    def test_warp_registration_uses_generated_wireguard_keys_in_auto_mode(self):
        start = SOURCE.index("warpwg(){")
        start = SOURCE.index("reg(){", start)
        end = SOURCE.index("\nreserved(){", start)
        with tempfile.TemporaryDirectory(prefix="sbyg-warp-") as tmp:
            binary = Path(tmp) / "sing-box"
            binary.write_text("#!/bin/sh\nprintf 'PrivateKey: test-private\\nPublicKey: test-public\\n'\n")
            binary.chmod(0o755)
            reg = SOURCE[start:end].replace("/etc/s-box/sing-box", str(binary))
            harness = """
sbyg_auto=1
openssl(){ echo '系统 OpenSSL 不支持 X25519' >&2; return 1; }
curl(){ printf '{"account_type":"free","key":"test-public"}'; }
sed(){ printf 'private_key=%s\\n' "$private_key"; cat; }
""" + reg + "\nreg\n"
            result = subprocess.run(["/bin/bash", "-c", harness], capture_output=True, text=True, env=os.environ)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('private_key=test-private', result.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
