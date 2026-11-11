"""在隔离环境中验证本地订阅服务依赖，不修改宿主系统。"""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SOURCE = (Path(__file__).resolve().parents[1] / "sb.sh").read_text()


def function_source(name):
    start = SOURCE.find(f"{name}(){{")
    if start < 0:
        return ""
    return SOURCE[start:SOURCE.index("\n}\n", start) + 3]


class BusyboxTests(unittest.TestCase):
    def run_check(self, manager, installed=False, applet=True, install_ok=True):
        with tempfile.TemporaryDirectory(prefix="sbyg-busybox-") as tmp:
            root = Path(tmp)
            bindir = root / "bin"
            bindir.mkdir()
            (bindir / "grep").symlink_to("/usr/bin/grep")
            log = root / "install.log"
            if installed:
                binary = bindir / ("busybox-extras" if manager == "apk" else "busybox")
                binary.write_text("#!/bin/sh\n" + ("printf 'httpd\\n'\n" if applet else "printf 'sh\\n'\n"))
                binary.chmod(0o755)
            if manager:
                installer = bindir / manager
                binary = "busybox-extras" if manager == "apk" else "busybox"
                installer.write_text(
                    "#!/bin/sh\n"
                    "printf '%s\\n' \"$*\" >> \"$TEST_LOG\"\n"
                    + ("exit 1\n" if not install_ok else
                       f"printf '%s\\n' '#!/bin/sh' 'echo httpd' > \"$TEST_BIN/{binary}\"\n"
                       f"/bin/chmod +x \"$TEST_BIN/{binary}\"\n")
                )
                installer.chmod(0o755)
            function = function_source("ensure_busybox_httpd")
            self.assertTrue(function, "缺少 BusyBox httpd 依赖检查函数")
            script = function + "\nred(){ printf '%s\\n' \"$*\"; }\nyellow(){ :; }\ngreen(){ :; }\nensure_busybox_httpd\n"
            result = subprocess.run(["/bin/bash", "-c", script], text=True, capture_output=True,
                                    env={"PATH": str(bindir), "TEST_BIN": str(bindir), "TEST_LOG": str(log)})
            return result, log.read_text() if log.exists() else ""

    def test_existing_httpd_needs_no_install(self):
        result, log = self.run_check("apt-get", installed=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(log, "")

    def test_missing_httpd_is_installed_for_supported_package_managers(self):
        for manager, package in (("apt-get", "busybox"), ("dnf", "busybox"),
                                 ("yum", "busybox"), ("apk", "busybox-extras")):
            with self.subTest(manager=manager):
                result, log = self.run_check(manager)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn(package, log)

    def test_busybox_without_httpd_is_reinstalled(self):
        result, log = self.run_check("apt-get", installed=True, applet=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("busybox", log)

    def test_failed_or_unsupported_install_returns_error(self):
        for manager, install_ok in (("apt-get", False), (None, True)):
            with self.subTest(manager=manager):
                result, _ = self.run_check(manager, install_ok=install_ok)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("BusyBox", result.stdout + result.stderr)

    def test_subscription_checks_before_changing_existing_state(self):
        start = SOURCE.index("ipsub(){")
        end = SOURCE.index("\nvmesscfadd(){", start)
        body = SOURCE[start:end]
        guard = body.find("ensure_busybox_httpd")
        self.assertGreaterEqual(guard, 0, "本地订阅缺少依赖检查")
        self.assertLess(guard, body.index('if [ "$menu" = "1" ]'))
        self.assertGreater(guard, body.index('请选择【0-4】'))

    def test_failed_httpd_does_not_report_subscription_success(self):
        start = SOURCE.index("ipsub(){")
        end = SOURCE.index("\nvmesscfadd(){", start)
        with tempfile.TemporaryDirectory(prefix="sbyg-httpd-") as tmp:
            root = Path(tmp)
            box = root / "box"
            box.mkdir()
            body = (SOURCE[start:end].replace("/etc/s-box", str(box))
                    .replace("/root/websbox", str(root / "websbox"))
                    .replace("/tmp/crontab.tmp", str(root / "crontab.tmp")))
            harness = """
sbyg_auto=0
readp(){ case "$1" in *路径密码*) menu=test-token;; *订阅链接端口*) menu=12345;; *) menu=1;; esac; }
red(){ echo "$*"; }
green(){ echo "$*"; }
yellow(){ :; }
ensure_busybox_httpd(){ :; }
stop_managed_subscription(){ :; }
openssl(){ printf 'test-token\\n'; }
shuf(){ printf '12345\\n'; }
ss(){ :; }
pgrep(){ :; }
kill(){ if [[ $1 == -0 ]]; then builtin kill "$@"; fi; }
sleep(){ /bin/sleep 0.1; }
busybox(){ return 1; }
crontab(){ echo 'ERROR: cron must not be changed'; }
sbshare(){ echo 'ERROR: subscription must not be reported'; }
""" + body + "\nipsub\n"
            result = subprocess.run(["/bin/bash", "-c", harness], text=True, capture_output=True,
                                    env={**os.environ, "PATH": "/usr/bin:/bin"}, timeout=5)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("启动失败", result.stdout)
            self.assertNotIn("已更新完成", result.stdout)
            self.assertNotIn("ERROR:", result.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
