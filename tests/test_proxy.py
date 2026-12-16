"""Kiểm thử proxy cho máy Android: đọc danh sách, cấu hình sing-box, API danh sách/gán, và bước kiểm tra
trước khi đăng (gami/proxy.py, gami/app/proxies.py).

Chạy: .venv/bin/python -m unittest discover -s tests -t . -v
DB tạm riêng cho file này, không chạy worker; app sing-box trên máy và curl là đồ giả.
"""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("GAMI_DATA_DIR", tempfile.mkdtemp(prefix="gami-test-"))
os.environ.setdefault("GAMI_NO_WORKER", "1")

from fastapi import HTTPException  # noqa: E402

from gami import proxy  # noqa: E402
from gami.app import db, proxies  # noqa: E402
from gami.proxy import SFA, Proxy, judge, parse_line, singbox_config  # noqa: E402
from gami.tiktok import StepError  # noqa: E402


class ParseTest(unittest.TestCase):
    def test_formats(self):
        cases = {
            "1.2.3.4:1080": Proxy("socks5", "1.2.3.4", 1080),
            "1.2.3.4:1080:user:pass": Proxy("socks5", "1.2.3.4", 1080, "user", "pass"),
            "1.2.3.4:1080:user:pa:ss": Proxy("socks5", "1.2.3.4", 1080, "user", "pa:ss"),
            "user:pass:1.2.3.4:3128": Proxy("socks5", "1.2.3.4", 3128, "user", "pass"),
            "user:pass@1.2.3.4:3128": Proxy("socks5", "1.2.3.4", 3128, "user", "pass"),
            "http://u:p@proxy.example.com:8080/": Proxy("http", "proxy.example.com", 8080, "u", "p"),
            "socks5h://u%40mail:p%3A1@1.2.3.4:1": Proxy("socks5", "1.2.3.4", 1, "u@mail", "p:1"),
        }
        for line, want in cases.items():
            self.assertEqual(parse_line(line)[0], want, line)

    def test_default_scheme_and_label(self):
        p, label = parse_line("  1.2.3.4:8080:u:p   VN Viettel 1 ", "http")
        self.assertEqual(p.scheme, "http")
        self.assertEqual(label, "VN Viettel 1")

    def test_rejects(self):
        for line in ["1.2.3.4", "https://1.2.3.4:443", "1.2.3.4:0", "1.2.3.4:70000", "1.2.3.4:abc", "a_b:1"]:
            with self.assertRaises(ValueError, msg=line):
                parse_line(line)

    def test_fingerprint_changes_with_password(self):
        self.assertNotEqual(Proxy("http", "h", 1, "u", "a").fingerprint(), Proxy("http", "h", 1, "u", "b").fingerprint())

    def test_url_quotes_credentials(self):
        self.assertEqual(Proxy("socks5", "h", 1, "u@x", "p:w").url("socks5h"), "socks5h://u%40x:p%3Aw@h:1")


class ConfigTest(unittest.TestCase):
    def test_socks_with_auth(self):
        c = singbox_config(Proxy("socks5", "1.2.3.4", 1080, "u", "p"))
        self.assertEqual(c["outbounds"], [{"type": "socks", "version": "5", "tag": "proxy", "server": "1.2.3.4",
                                           "server_port": 1080, "username": "u", "password": "p"}])
        self.assertEqual(c["route"]["final"], "proxy")
        self.assertTrue(c["inbounds"][0]["strict_route"])
        # DNS cũng qua proxy, UDP bị chặn để không đi vòng proxy
        self.assertEqual(c["dns"]["servers"][0]["detour"], "proxy")
        self.assertIn({"network": "udp", "action": "reject"}, c["route"]["rules"])

    def test_http_without_auth(self):
        out = singbox_config(Proxy("http", "h.example.com", 3128))["outbounds"][0]
        self.assertEqual(out, {"type": "http", "tag": "proxy", "server": "h.example.com", "server_port": 3128})


class JudgeTest(unittest.TestCase):
    def test_cases(self):
        self.assertIsNone(judge("9.9.9.9", "9.9.9.9", "1.1.1.1"))
        self.assertIn("không ra được mạng", judge("", "9.9.9.9", "1.1.1.1"))
        self.assertIn("IP nhà", judge("1.1.1.1", "9.9.9.9", "1.1.1.1"))
        self.assertIsNone(judge("8.8.8.8", "9.9.9.9", "1.1.1.1"))      # proxy xoay IP
        self.assertIsNone(judge("1.1.1.1", "1.1.1.1", "1.1.1.1"))      # proxy đặt trong mạng nhà

    def test_device_own_network(self):
        """Máy ở hub: mạng riêng của máy (5.5.5.5) khác mạng của Mac (1.1.1.1)."""
        self.assertIn("IP nhà 5.5.5.5", judge("5.5.5.5", "9.9.9.9", "1.1.1.1", "5.5.5.5"))
        self.assertIsNone(judge("8.8.8.8", "9.9.9.9", "1.1.1.1", "5.5.5.5"))  # proxy xoay IP
        self.assertIsNone(judge("8.8.8.8", "9.9.9.9", "1.1.1.1", ""))         # chưa biết IP riêng của máy


class FakeSingBox:
    """Máy giả: `vpn` = gói đang giữ VPN, `ips` = IP lần lượt máy thấy khi curl."""

    def __init__(self, vpn="", ips=("9.9.9.9",)):
        self.serial, self.vpn, self.ips, self.applied = "S1", vpn, list(ips), 0

    def __call__(self, serial):
        return self

    def vpn_package(self):
        return self.vpn

    def public_ip(self):
        return self.ips.pop(0) if len(self.ips) > 1 else self.ips[0]


class ApiCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="gami-proxy-test-"))
        cls.patches = [mock.patch.object(db, "DB_PATH", cls.tmp / "gami.db"),
                       mock.patch.object(db, "MEDIA_DIR", cls.tmp / "media"),
                       mock.patch.object(db, "THUMB_DIR", cls.tmp / "thumbs")]
        for p in cls.patches:
            p.start()
        db.init()

    @classmethod
    def tearDownClass(cls):
        for p in cls.patches:
            p.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        db.execute("DELETE FROM devices")
        db.execute("DELETE FROM proxies")
        db.execute("INSERT INTO devices(serial, name) VALUES ('S1', 'Fold3')")
        proxies._served.clear()

    def add(self, text, scheme="socks5"):
        return proxies.add_proxies(proxies.ProxyImport(text=text, scheme=scheme))


class ListApiTest(ApiCase):
    def test_add_skips_duplicates_comments_and_reports_errors(self):
        r = self.add("1.2.3.4:1080:u:p A\n\n# ghi chú\n1.2.3.4:1080:u:khac\nhttp://5.6.7.8:3128\nsai-dong\n")
        self.assertEqual(len(r["added"]), 2)
        self.assertEqual(r["duplicates"], 1)
        self.assertEqual(r["errors"], [{"line": 6, "error": "không đúng dạng host:port hoặc host:port:user:pass"}])
        listed = proxies.list_proxies()
        self.assertEqual([(x["scheme"], x["label"]) for x in listed], [("socks5", "A"), ("http", "")])
        self.assertNotIn("password", listed[0])        # không trả mật khẩu ra giao diện
        self.assertTrue(listed[0]["has_password"])

    def test_delete_refused_while_assigned(self):
        pid = self.add("1.2.3.4:1080")["added"][0]
        db.update("devices", "serial", "S1", proxy_id=pid)
        with self.assertRaises(HTTPException) as cm:
            proxies.delete_proxy(pid)
        self.assertEqual(cm.exception.status_code, 409)
        self.assertEqual(proxies.list_proxies()[0]["devices"], ["S1"])
        db.update("devices", "serial", "S1", proxy_id=None)
        proxies.delete_proxy(pid)
        self.assertEqual(proxies.list_proxies(), [])

    def test_profile_served_only_when_assigned(self):
        with self.assertRaises(HTTPException):
            proxies.singbox_profile("S1")
        pid = self.add("http://u:p@1.2.3.4:3128")["added"][0]
        db.update("devices", "serial", "S1", proxy_id=pid)
        cfg = proxies.singbox_profile("S1")
        self.assertEqual(cfg["outbounds"][0]["type"], "http")
        self.assertEqual(proxies._served["S1"][0], Proxy("http", "1.2.3.4", 3128, "u", "p").fingerprint())

    def test_assign_offline_device_only_saves(self):
        pid = self.add("1.2.3.4:1080")["added"][0]
        with mock.patch.object(proxies, "_connected", return_value=False):
            r = proxies.set_device_proxy("S1", proxies.DeviceProxy(proxy_id=pid))
        self.assertEqual(r, {"applied": False})
        self.assertEqual(db.row("SELECT proxy_id FROM devices")["proxy_id"], pid)


class EnsureTest(ApiCase):
    def setUp(self):
        super().setUp()
        self.pid = self.add("1.2.3.4:1080:u:p")["added"][0]
        db.update("proxies", "id", self.pid, check_ip="9.9.9.9")
        db.update("devices", "serial", "S1", proxy_id=self.pid)
        self.fp = Proxy("socks5", "1.2.3.4", 1080, "u", "p").fingerprint()
        self.applies = []
        for p in [mock.patch.object(proxies, "_apply", side_effect=lambda sb, p: (
                      self.applies.append(p), db.update("devices", "serial", "S1", proxy_applied=p.fingerprint()),
                      setattr(sb, "vpn", SFA))),
                  mock.patch.object(proxies, "check", return_value={"ok": True, "ip": "9.9.9.9", "country": "VN",
                                                                    "org": "", "ms": 1, "error": ""}),
                  mock.patch.object(proxies, "direct_ip", return_value="1.1.1.1")]:
            p.start()
            self.addCleanup(p.stop)

    def run_ensure(self, sb, **kw):
        with mock.patch.object(proxies, "SingBox", sb):
            return proxies.ensure("S1", **kw)

    def test_no_proxy_does_nothing(self):
        db.update("devices", "serial", "S1", proxy_id=None)
        self.assertIsNone(self.run_ensure(FakeSingBox()))
        self.assertEqual(self.applies, [])

    def test_already_applied_and_ip_matches(self):
        db.update("devices", "serial", "S1", proxy_applied=self.fp)
        self.assertEqual(self.run_ensure(FakeSingBox(vpn=SFA)), {"ip": "9.9.9.9", "applied": False})
        self.assertEqual(self.applies, [])
        self.assertEqual(db.row("SELECT proxy_ip FROM devices")["proxy_ip"], "9.9.9.9")

    def test_vpn_taken_over_reapplies(self):
        db.update("devices", "serial", "S1", proxy_applied=self.fp)
        r = self.run_ensure(FakeSingBox(vpn="com.genymobile.gnirehtet"))
        self.assertEqual(r, {"ip": "9.9.9.9", "applied": True})
        self.assertEqual(len(self.applies), 1)

    def test_proxy_changed_reapplies(self):
        db.update("devices", "serial", "S1", proxy_applied="cu")
        self.assertTrue(self.run_ensure(FakeSingBox(vpn=SFA))["applied"])

    def test_home_ip_after_apply_blocks_posting(self):
        with self.assertRaises(StepError) as cm:
            self.run_ensure(FakeSingBox(ips=["1.1.1.1"]))
        self.assertIn("IP nhà", str(cm.exception))
        self.assertIn("IP nhà", db.row("SELECT proxy_error FROM devices")["proxy_error"])

    def test_no_internet_blocks_posting(self):
        with self.assertRaises(StepError):
            self.run_ensure(FakeSingBox(ips=[""]))

    def test_wrong_ip_while_applied_triggers_reapply(self):
        db.update("devices", "serial", "S1", proxy_applied=self.fp)
        r = self.run_ensure(FakeSingBox(vpn=SFA, ips=["1.1.1.1", "9.9.9.9"]))
        self.assertTrue(r["applied"])


class CurlTest(unittest.TestCase):
    def test_password_not_in_argv(self):
        with mock.patch.object(proxy.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=0, stdout='{"ip": "9.9.9.9", "country": "VN", "org": "AS1 X"}')
            res = proxy.check(Proxy("socks5", "h", 1, "u", "secret"))
        argv, kw = run.call_args
        self.assertNotIn("secret", " ".join(argv[0]))
        self.assertIn("socks5h://u:secret@h:1", kw["input"])
        self.assertEqual((res["ok"], res["ip"], res["country"]), (True, "9.9.9.9", "VN"))

    def test_failure(self):
        with mock.patch.object(proxy.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=97, stdout="", stderr="curl: (97) User was rejected")
            res = proxy.check(Proxy("socks5", "h", 1))
        self.assertEqual((res["ok"], res["error"]), (False, "(97) User was rejected"))


class PrepareTest(unittest.TestCase):
    def sing_box(self, vpn_line: str, remote=None):
        sb = object.__new__(proxy.SingBox)
        sb.serial, sb.p, sb._route = "S1", mock.Mock(remote=remote), None
        sb.p.shell.side_effect = lambda cmd: vpn_line if "dumpsys" in cmd else f"package:{SFA}"
        return sb

    def test_refuses_to_take_over_other_vpn(self):
        sb = self.sing_box("VPN CONNECTED extra: VPN:com.genymobile.gnirehtet")
        with self.assertRaisesRegex(StepError, "com.genymobile.gnirehtet"):
            sb.prepare(8700)
        sb.p.adb.assert_not_called()

    def test_hub_device_without_ssh_refused(self):
        """Máy ở hub nạp cấu hình qua đường hầm ssh của hub (tests/test_account_proxy.py) — hub không có ssh thì thôi."""
        with mock.patch.object(proxy.hub, "hub_of", return_value=proxy.hub.Hub("hub1", ssh="")), \
                self.assertRaisesRegex(StepError, "ssh"):
            self.sing_box("", remote=object()).prepare(8700)

    def test_no_vpn_or_own_vpn_opens_reverse_port(self):
        for line in ("", f"VPN CONNECTED extra: VPN:{SFA}"):
            sb = self.sing_box(line)
            sb.prepare(8700)
            sb.p.adb.assert_called_once_with("reverse", "tcp:8700", "tcp:8700")


if __name__ == "__main__":
    unittest.main()
