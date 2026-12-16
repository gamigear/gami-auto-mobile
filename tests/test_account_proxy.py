"""Proxy riêng cho từng tài khoản app Android, và nạp proxy cho máy ở hub (11/11/2026).

- Proxy dùng cho một việc của tài khoản: proxy riêng của tài khoản → proxy của máy → không proxy (proxies.effective).
  Máy chỉ có 1 VPN: trước mỗi việc Gami nạp đúng proxy đó vào sing-box; việc không cần proxy mà VPN còn bật proxy
  nạp trước đó thì tắt VPN.
- App ở hồ sơ Island không gán được (VPN sing-box chỉ phủ hồ sơ chính).
- Máy ở hub: sing-box tải cấu hình qua `ssh -R` từ hub về cổng Gami trên Mac + `adb reverse` của hub.

Chạy: .venv/bin/python -m unittest discover -s tests -t . -v
DB tạm riêng cho file này, không chạy worker; sing-box, ssh và adb là đồ giả.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("GAMI_DATA_DIR", tempfile.mkdtemp(prefix="gami-test-"))
os.environ.setdefault("GAMI_NO_WORKER", "1")

from fastapi import HTTPException  # noqa: E402

from gami import proxy  # noqa: E402
from gami.app import db, proxies  # noqa: E402
from gami.app import worker as worker_mod  # noqa: E402
from gami.posters import APPS  # noqa: E402
from gami.proxy import SFA, Proxy  # noqa: E402
from gami.tiktok import StepError  # noqa: E402

P_DEV = Proxy("socks5", "1.1.1.10", 1080, "u", "p")       # proxy của máy
P_ACC = Proxy("http", "2.2.2.20", 3128, "a", "b")         # proxy riêng của tài khoản


class FakeSingBox:
    def __init__(self, vpn="", ip="9.9.9.9"):
        self.serial, self.vpn, self.ip = "S1", vpn, ip

    def __call__(self, serial):
        return self

    def vpn_package(self):
        return self.vpn

    def public_ip(self):
        return self.ip


class DbCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="gami-acc-proxy-"))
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
        for t in ("posts", "accounts"):
            db.execute(f"DELETE FROM {t}")
        db.execute("DELETE FROM devices WHERE serial != ?", db.WEB_SERIAL)
        db.execute("DELETE FROM proxies")
        db.execute("INSERT INTO devices(serial, name) VALUES ('S1', 'Galaxy S20 Ultra'), ('S2', 'Fold3')")
        proxies._served.clear()
        proxies._want.clear()
        self.pid_dev = self.proxy(P_DEV, check_ip="9.9.9.9")
        self.pid_acc = self.proxy(P_ACC, check_ip="8.8.8.8")

    def proxy(self, p: Proxy, **kw) -> int:
        pid = db.execute("INSERT INTO proxies(scheme, host, port, username, password, label, created_at) "
                         "VALUES (?, ?, ?, ?, ?, '', ?)", p.scheme, p.host, p.port, p.username, p.password, db.now())
        if kw:
            db.update("proxies", "id", pid, **kw)
        return pid

    def account(self, platform="tiktok", username="kenhcongnghe", serial="S1", **kw) -> int:
        cols = {"device_serial": serial, "platform": platform, "username": username, "jitter_min": 0,
                "created_at": db.now(), **kw}
        return db.execute(f"INSERT INTO accounts({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                          *cols.values())


class EffectiveTest(DbCase):
    def test_account_proxy_wins_over_device(self):
        db.update("devices", "serial", "S1", proxy_id=self.pid_dev)
        aid = self.account(proxy_id=self.pid_acc)
        row, src = proxies.effective("S1", aid)
        self.assertEqual((row["id"], src), (self.pid_acc, "account"))

    def test_account_without_proxy_uses_device(self):
        db.update("devices", "serial", "S1", proxy_id=self.pid_dev)
        row, src = proxies.effective("S1", self.account())
        self.assertEqual((row["id"], src), (self.pid_dev, "device"))
        self.assertEqual(proxies.effective("S1")[1], "device")      # việc của cả máy (đồng bộ)

    def test_nothing(self):
        self.assertEqual(proxies.effective("S1", self.account()), (None, ""))

    def test_removed_proxy_is_an_error_not_home_ip(self):
        aid, real = self.account(proxy_id=self.pid_acc), db.row
        # khoá ngoại giữ proxy đang gán; vẫn phòng trường hợp DB cũ / sửa tay
        with mock.patch.object(proxies.db, "row", lambda sql, *a: None if "FROM proxies" in sql else real(sql, *a)), \
                self.assertRaisesRegex(StepError, "tài khoản"):
            proxies.effective("S1", aid)


class EnsureTest(DbCase):
    def setUp(self):
        super().setUp()
        self.applies, self.disables = [], []
        for p in [mock.patch.object(proxies, "_apply", side_effect=lambda sb, p: (
                      self.applies.append(p), db.update("devices", "serial", "S1", proxy_applied=p.fingerprint()),
                      setattr(sb, "vpn", SFA))),
                  mock.patch.object(proxies, "disable", side_effect=lambda s: (
                      self.disables.append(s), db.update("devices", "serial", s, proxy_applied=""))),
                  mock.patch.object(proxies, "check", side_effect=lambda p: {
                      "ok": True, "ip": "8.8.8.8" if p == P_ACC else "9.9.9.9", "country": "", "org": "", "ms": 1,
                      "error": ""}),
                  mock.patch.object(proxies, "direct_ip", return_value="1.1.1.1")]:
            p.start()
            self.addCleanup(p.stop)

    def ensure(self, sb, **kw):
        with mock.patch.object(proxies, "SingBox", sb):
            return proxies.ensure("S1", **kw)

    def test_switches_between_account_and_device_proxy(self):
        db.update("devices", "serial", "S1", proxy_id=self.pid_dev, proxy_applied=P_DEV.fingerprint())
        own, plain = self.account(proxy_id=self.pid_acc), self.account(username="kenh.phu")
        self.assertTrue(self.ensure(FakeSingBox(vpn=SFA, ip="8.8.8.8"), account_id=own)["applied"])
        self.assertEqual(self.applies, [P_ACC])
        # tài khoản khác trên cùng máy: về proxy của máy
        self.assertTrue(self.ensure(FakeSingBox(vpn=SFA, ip="9.9.9.9"), account_id=plain)["applied"])
        self.assertEqual(self.applies, [P_ACC, P_DEV])
        self.assertEqual(self.disables, [])

    def test_same_proxy_already_on_only_checks_ip(self):
        aid = self.account(proxy_id=self.pid_acc)
        db.update("devices", "serial", "S1", proxy_applied=P_ACC.fingerprint())
        self.assertEqual(self.ensure(FakeSingBox(vpn=SFA, ip="8.8.8.8"), account_id=aid),
                         {"ip": "8.8.8.8", "applied": False})
        self.assertEqual(self.applies, [])

    def test_account_without_any_proxy_turns_vpn_off(self):
        """Không để tài khoản không có proxy đi nhờ IP proxy của tài khoản khác."""
        db.update("devices", "serial", "S1", proxy_applied=P_ACC.fingerprint())
        self.assertIsNone(self.ensure(FakeSingBox(vpn=SFA), account_id=self.account()))
        self.assertEqual(self.disables, ["S1"])

    def test_sync_turns_off_leftover_vpn_too(self):
        db.update("devices", "serial", "S1", proxy_applied=P_ACC.fingerprint())
        self.assertIsNone(self.ensure(FakeSingBox(vpn=SFA)))
        self.assertEqual(self.disables, ["S1"])

    def test_no_proxy_never_applied_does_nothing(self):
        self.assertIsNone(self.ensure(FakeSingBox(), account_id=self.account()))
        self.assertEqual((self.applies, self.disables), ([], []))

    def test_account_proxy_showing_home_ip_blocks(self):
        aid = self.account(proxy_id=self.pid_acc)
        with self.assertRaisesRegex(StepError, "IP nhà"):
            self.ensure(FakeSingBox(ip="1.1.1.1"), account_id=aid)


class SeqSingBox(FakeSingBox):
    """Máy giả: VPN tắt cho tới khi Gami nạp proxy; `ips` = IP máy thấy lần lượt mỗi lần curl."""

    def __init__(self, ips, vpn=""):
        super().__init__(vpn=vpn)
        self.ips, self.d = list(ips), mock.Mock()
        self.open = self.stop = mock.Mock()

    def public_ip(self):
        return self.ips.pop(0) if len(self.ips) > 1 else self.ips[0]


class LeakTest(DbCase):
    """Máy ở hub ra mạng thẳng bằng IP riêng (5.5.5.5), khác IP của Mac (1.1.1.1); proxy xoay IP (Mac thấy 9.9.9.9)."""

    def setUp(self):
        super().setUp()
        for p in [mock.patch.object(proxies, "_apply", side_effect=lambda sb, p: (
                      db.update("devices", "serial", "S1", proxy_applied=p.fingerprint()), setattr(sb, "vpn", SFA))),
                  mock.patch.object(proxies, "check", return_value={"ok": True, "ip": "9.9.9.9", "country": "",
                                                                    "org": "", "ms": 1, "error": ""}),
                  mock.patch.object(proxies, "direct_ip", return_value="1.1.1.1")]:
            p.start()
            self.addCleanup(p.stop)
        self.aid = self.account(proxy_id=self.pid_acc)

    def ensure(self, sb):
        with mock.patch.object(proxies, "SingBox", sb):
            return proxies.ensure("S1", account_id=self.aid)

    def own_ip(self):
        return db.row("SELECT direct_ip FROM devices WHERE serial = 'S1'")["direct_ip"]

    def test_leak_through_device_own_network_blocks(self):
        with self.assertRaisesRegex(StepError, "IP nhà 5.5.5.5"):
            self.ensure(SeqSingBox(["5.5.5.5", "5.5.5.5"]))
        self.assertEqual(self.own_ip(), "5.5.5.5")      # ghi lúc VPN còn tắt, trước khi nạp

    def test_rotating_proxy_accepted(self):
        self.assertEqual(self.ensure(SeqSingBox(["5.5.5.5", "8.8.8.8"])), {"ip": "8.8.8.8", "applied": True})

    def test_remembered_ip_used_while_vpn_already_on(self):
        db.update("devices", "serial", "S1", direct_ip="5.5.5.5", proxy_applied=P_ACC.fingerprint())
        sb = SeqSingBox(["5.5.5.5", "8.8.8.8"], vpn=SFA)   # VPN đang bật mà máy lộ IP riêng → nạp lại
        self.assertTrue(self.ensure(sb)["applied"])
        self.assertEqual(self.own_ip(), "5.5.5.5")         # VPN đang bật: không ghi đè IP riêng

    def test_other_vpn_not_recorded(self):
        with self.assertRaises(StepError):
            with mock.patch.object(proxies, "_apply", side_effect=StepError("VPN khác")):
                self.ensure(SeqSingBox(["7.7.7.7"], vpn="com.genymobile.gnirehtet"))
        self.assertEqual(self.own_ip(), "")

    def test_disable_records_own_ip(self):
        sb = SeqSingBox(["5.5.5.5"], vpn=SFA)
        with mock.patch.object(proxies, "SingBox", sb):
            proxies.disable("S1")
        sb.stop.assert_called()
        self.assertEqual(self.own_ip(), "5.5.5.5")


class ApplyTest(DbCase):
    def sing_box(self):
        sb = mock.Mock(serial="S1")
        sb.select_profile.return_value = True
        sb.update_profile.side_effect = lambda: proxies.singbox_profile("S1")    # sing-box tải cấu hình
        return sb

    def test_serves_wanted_proxy_and_closes_route_before_restart(self):
        db.update("devices", "serial", "S1", proxy_id=self.pid_dev)
        sb = self.sing_box()
        proxies._apply(sb, P_ACC)
        self.assertEqual(proxies._served["S1"][0], P_ACC.fingerprint())    # không phải proxy của máy
        names = [c[0] for c in sb.method_calls]
        self.assertLess(names.index("close_route"), names.index("restart"))
        self.assertEqual(db.row("SELECT proxy_applied FROM devices WHERE serial = 'S1'")["proxy_applied"],
                         P_ACC.fingerprint())

    def test_route_closed_on_failure(self):
        sb = self.sing_box()
        sb.prepare.side_effect = StepError("hub hỏng")
        with self.assertRaises(StepError):
            proxies._apply(sb, P_ACC)
        sb.close_route.assert_called_once()
        sb.restart.assert_not_called()

    def test_profile_served_without_device_proxy(self):
        proxies._want["S1"] = P_ACC
        self.assertEqual(proxies.singbox_profile("S1")["outbounds"][0]["type"], "http")
        proxies._want.clear()
        with self.assertRaises(HTTPException):
            proxies.singbox_profile("S1")


class BlocksAppTest(DbCase):
    def test_island_app_with_account_proxy_blocked(self):
        aid = self.account("tiktok_island", proxy_id=self.pid_acc)
        self.assertIn("Tài khoản có proxy riêng", proxies.blocks_app("S1", APPS["tiktok_island"], aid))
        self.assertIsNone(proxies.blocks_app("S1", APPS["tiktok_island"], self.account("tiktok_island", "khac")))

    def test_main_profile_app_fine(self):
        self.assertIsNone(proxies.blocks_app("S1", APPS["tiktok"], self.account(proxy_id=self.pid_acc)))


class ApiTest(DbCase):
    def put(self, aid, pid):
        return proxies.set_account_proxy(aid, proxies.AccountProxy(proxy_id=pid))

    def status(self, aid, pid):
        with self.assertRaises(HTTPException) as cm:
            self.put(aid, pid)
        return cm.exception.status_code

    def test_set_and_clear(self):
        aid = self.account()
        self.assertEqual(self.put(aid, self.pid_acc), {"ok": True})
        self.assertEqual(db.row("SELECT proxy_id FROM accounts WHERE id = ?", aid)["proxy_id"], self.pid_acc)
        listed = {p["id"]: p for p in proxies.list_proxies()}
        self.assertEqual(listed[self.pid_acc]["accounts"], ["tiktok:kenhcongnghe"])
        self.assertEqual(self.put(aid, None), {"ok": True})
        self.assertIsNone(db.row("SELECT proxy_id FROM accounts WHERE id = ?", aid)["proxy_id"])

    def test_refusals(self):
        self.assertEqual(self.status(999, self.pid_acc), 404)
        self.assertEqual(self.status(self.account(deleted_at=db.now()), self.pid_acc), 404)
        self.assertEqual(self.status(self.account(username="khac"), 12345), 404)        # proxy không có
        self.assertEqual(self.status(self.account("ios_tiktok", "kenh.ios"), self.pid_acc), 400)
        self.assertEqual(self.status(self.account("youtube_web", "k", serial=db.WEB_SERIAL), self.pid_acc), 400)
        island = self.account("tiktok_island", "isl")
        self.assertEqual(self.status(island, self.pid_acc), 400)
        self.assertEqual(self.put(island, None), {"ok": True})        # bỏ proxy thì luôn được

    def test_busy_account_refused(self):
        aid, twin = self.account(), self.account(serial="S2")
        for col, who in (("account_id", aid), ("run_account_id", twin)):
            with self.subTest(col=col):
                db.execute("DELETE FROM posts")
                db.execute(f"INSERT INTO posts(account_id, {col if col != 'account_id' else 'caption'}, video_path, "
                           "action, status, created_at, updated_at) VALUES (?, ?, '/tmp/v.mp4', 'post', 'running', "
                           "?, ?)", aid, twin if col != "account_id" else "", db.now(), db.now())
                self.assertEqual(self.status(who, self.pid_acc), 409)

    def test_delete_proxy_refused_while_account_uses_it(self):
        self.put(self.account(), self.pid_acc)
        with self.assertRaises(HTTPException) as cm:
            proxies.delete_proxy(self.pid_acc)
        self.assertEqual(cm.exception.status_code, 409)
        self.assertIn("tài khoản kenhcongnghe", cm.exception.detail)


class CheckApiTest(DbCase):
    def test_runs_ensure_for_the_account_on_device(self):
        aid = self.account(proxy_id=self.pid_acc)
        with mock.patch.object(proxies, "_connected", return_value=True), \
                mock.patch.object(proxies, "_device_op", side_effect=lambda s, label, fn: fn()) as op, \
                mock.patch.object(proxies, "ensure", return_value={"ip": "8.8.8.8", "applied": True}) as ens:
            self.assertEqual(proxies.check_account_proxy(aid), {"proxy": True, "ip": "8.8.8.8", "applied": True})
        ens.assert_called_once_with("S1", force=False, account_id=aid)
        self.assertEqual(op.call_args.args[0], "S1")

    def test_no_proxy_reports_false(self):
        with mock.patch.object(proxies, "_connected", return_value=True), \
                mock.patch.object(proxies, "_device_op", side_effect=lambda s, label, fn: fn()), \
                mock.patch.object(proxies, "ensure", return_value=None):
            self.assertEqual(proxies.check_account_proxy(self.account()), {"proxy": False})

    def test_refusals(self):
        def status(aid):
            with self.assertRaises(HTTPException) as cm:
                proxies.check_account_proxy(aid)
            return cm.exception.status_code
        with mock.patch.object(proxies, "_connected", return_value=False):
            self.assertEqual(status(self.account()), 409)
            self.assertEqual(status(999), 404)
            self.assertEqual(status(self.account("ios_tiktok", "kenh.ios")), 400)
            db.update("devices", "serial", "S1", proxy_id=self.pid_dev)
            self.assertEqual(status(self.account("tiktok_island", "isl")), 400)    # Island trên máy có proxy


class WorkerTest(DbCase):
    def test_proxy_account_for_twin_device(self):
        own, twin = self.account(), self.account(serial="S2")
        self.assertEqual(worker_mod.proxy_account(own, None), own)
        self.assertEqual(worker_mod.proxy_account(own, twin), twin)          # không ai có proxy: theo máy chạy
        db.update("accounts", "id", own, proxy_id=self.pid_acc)
        self.assertEqual(worker_mod.proxy_account(own, twin), own)           # kênh có proxy: giữ IP của kênh
        db.update("accounts", "id", twin, proxy_id=self.pid_dev)
        self.assertEqual(worker_mod.proxy_account(own, twin), twin)          # máy chạy gán riêng: theo máy chạy

    def test_post_passes_account_to_proxy_checks(self):
        aid = self.account("lite", "kenhlite", proxy_id=self.pid_acc)
        db.execute("INSERT INTO posts(account_id, video_path, caption, action, status, run_at, created_at, updated_at) "
                   "VALUES (?, '/tmp/v.mp4', 'Thử #a', 'tiktok_draft', 'scheduled', ?, ?, ?)",
                   aid, db.now(), db.now(), db.now())
        w = worker_mod.Worker()
        with mock.patch.object(worker_mod, "all_devices", return_value={"S1": {"state": "device"}}), \
                mock.patch.object(worker_mod.threading, "Thread") as thread:
            w.tick()
        run = thread.call_args.kwargs["args"][0]
        poster = mock.Mock(pressed_publish=False)
        poster.run.return_value = SimpleNamespace(status="drafted", detail="", screenshot="")

        @contextlib.contextmanager
        def video_for(p, serial, ios=False):
            yield Path("/tmp/v.mp4"), ""
        with mock.patch.object(worker_mod, "make_poster", return_value=poster), \
                mock.patch.object(worker_mod.proxies, "blocks_app", return_value=None) as blocks, \
                mock.patch.object(worker_mod.proxies, "ensure") as ensure, \
                mock.patch.object(worker_mod.hub_stage, "video_for", video_for), \
                mock.patch.object(worker_mod.hub_stage, "after_run"):
            w.run_post(run)
        ensure.assert_called_once_with("S1", account_id=aid)
        self.assertEqual(blocks.call_args.args[2], aid)


class HubRouteTest(unittest.TestCase):
    """Máy ở hub: ssh -R từ hub về Gami trên Mac, adb reverse của hub trỏ vào cổng đó."""

    def setUp(self):
        self.sb = object.__new__(proxy.SingBox)
        self.sb.serial, self.sb.p, self.sb._route = "R3CN00CCCCC", mock.Mock(remote=mock.Mock()), None
        self.sb.p.shell.side_effect = lambda cmd: "" if "dumpsys" in cmd else f"package:{SFA}"
        self.hub = proxy.hub.Hub("hub3", adb="127.0.0.1:35037", ssh="hub3", files=False)
        self.argvs, self.procs, self.outputs = [], [], []
        for p in (mock.patch.object(proxy.hub, "hub_of", return_value=self.hub),
                  mock.patch.object(proxy.subprocess, "Popen", side_effect=self.popen),
                  mock.patch.object(proxy.time, "sleep")):
            p.start()
            self.addCleanup(p.stop)

    def popen(self, argv, stdout=None, **kw):
        """ssh giả: ghi dòng kế tiếp trong self.outputs vào log; mã thoát None = đang chạy."""
        text, code = self.outputs.pop(0)
        stdout.write(text)
        stdout.flush()
        proc = mock.Mock()
        proc.poll.return_value = code
        self.argvs.append(argv)
        self.procs.append(proc)
        return proc

    def forward(self, argv):
        return argv[argv.index("-R") + 1]

    def test_opens_tunnel_then_reverse(self):
        self.outputs = [("debug1: remote forward success for: listen 127.0.0.1:x, connect 127.0.0.1:8700\n", None)]
        self.sb.prepare(8700)
        fwd = self.forward(self.argvs[0])
        hub_port = int(fwd.split(":")[1])
        self.assertTrue(proxy.HUB_PORT_BASE <= hub_port < proxy.HUB_PORT_BASE + 100)
        self.assertEqual(fwd, f"127.0.0.1:{hub_port}:127.0.0.1:8700")
        self.assertEqual(self.argvs[0][-1], "hub3")
        self.assertIn("ExitOnForwardFailure=yes", self.argvs[0])
        self.sb.p.remote.reverse.assert_called_once_with("tcp:8700", f"tcp:{hub_port}")
        self.sb.p.adb.assert_not_called()          # không dùng adb CLI cho máy ở hub
        self.sb.close_route()
        self.sb.p.remote.reverse_remove.assert_called_once_with("tcp:8700")
        self.procs[0].terminate.assert_called_once()
        self.sb.close_route()                      # gọi lại: không làm gì
        self.procs[0].terminate.assert_called_once()

    def test_busy_hub_port_tries_next(self):
        self.outputs = [("Error: remote port forwarding failed for listen port 28712\n", 255),
                        ("debug1: remote forward success for: listen\n", None)]
        self.sb.prepare(8700)
        p1, p2 = (int(self.forward(a).split(":")[1]) for a in self.argvs)
        self.assertEqual(p2, p1 + 100)
        self.sb.p.remote.reverse.assert_called_once_with("tcp:8700", f"tcp:{p2}")

    def test_ssh_failure_reported(self):
        self.outputs = [("debug1: Connecting to hub3\nhub3: Permission denied (publickey).\n", 255)]
        with self.assertRaisesRegex(StepError, "Permission denied"):
            self.sb.prepare(8700)
        self.sb.p.remote.reverse.assert_not_called()

    def test_reverse_failure_closes_tunnel(self):
        self.outputs = [("debug1: remote forward success\n", None)]
        self.sb.p.remote.reverse.side_effect = proxy.adbutils.AdbError("device offline")
        with self.assertRaisesRegex(StepError, "device offline"):
            self.sb.prepare(8700)
        self.procs[0].terminate.assert_called_once()
        self.assertIsNone(self.sb._route)


if __name__ == "__main__":
    unittest.main()
