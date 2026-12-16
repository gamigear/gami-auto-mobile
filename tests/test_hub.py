"""Kiểm thử hub (máy khác cắm điện thoại, Gami điều khiển qua đường hầm SSH): cấu hình, liệt kê máy,
định tuyến adb/pymobiledevice3.

Chạy: .venv/bin/python -m unittest discover -s tests -t . -v
Không đụng máy thật, không cần đường hầm: adb server / usbmuxd của hub là đồ giả.
"""

import json
import os
import socket
import struct
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("GAMI_DATA_DIR", tempfile.mkdtemp(prefix="gami-test-"))
os.environ.setdefault("GAMI_NO_WORKER", "1")

import adbutils  # noqa: E402

from gami import hub, ios  # noqa: E402
from gami.app import worker  # noqa: E402
from gami.tiktok import StepError, TikTokPoster  # noqa: E402

HUBS = [{"name": "hub1", "adb": "127.0.0.1:15037", "usbmux": "127.0.0.1:27016"}]


class HubCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gami-hub-"))
        self.cfg = self.tmp / "hubs.json"
        self.cfg.write_text(json.dumps(HUBS))
        patcher = mock.patch.dict(os.environ, {"GAMI_HUBS_FILE": str(self.cfg)})
        patcher.start()
        self.addCleanup(patcher.stop)
        hub._cache = (-1.0, [])
        hub._android.clear()
        hub._ios.clear()
        hub._status.clear()
        hub._adb_serial.clear()

    def fake_list(self, items=None, error=None):
        def factory(self_hub, timeout=10):
            client = mock.Mock()
            if error:
                client.list.side_effect = error
            else:
                client.list.return_value = items or []
            client.device.side_effect = lambda serial: SimpleNamespace(serial=serial)
            return client
        return mock.patch.object(hub.Hub, "client", factory)


class ConfigTest(HubCase):
    def test_reads_config(self):
        hs = hub.hubs()
        self.assertEqual([h.name for h in hs], ["hub1"])
        self.assertEqual(hs[0].adb, "127.0.0.1:15037")

    def test_files_option_keeps_ssh_for_remote_only(self):
        self.cfg.write_text(json.dumps(HUBS + [
            {"name": "hub2", "adb": "127.0.0.1:25037", "files": False},
            {"name": "nossh", "adb": "127.0.0.1:35037", "ssh": ""}]))
        gg, mac, nossh = hub.hubs()
        self.assertTrue(gg.keeps_files)
        self.assertEqual((mac.ssh, mac.files, mac.keeps_files), ("hub2", False, False))
        self.assertFalse(nossh.keeps_files)

    def test_missing_or_bad_config_means_no_hub(self):
        self.cfg.unlink()
        self.assertEqual(hub.hubs(), [])
        self.cfg.write_text("{không phải json")
        self.assertEqual(hub.hubs(), [])
        self.assertIsNone(hub.hub_of("ABC"))


class AndroidTest(HubCase):
    def test_lists_hub_devices_and_routes(self):
        items = [adbutils.AdbDeviceInfo("R58N", "device", {"model": "SM_A515F"})]
        with self.fake_list(items):
            found = hub.android_devices()
            self.assertEqual(found, {"R58N": {"state": "device", "model": "SM-A515F", "hub": "hub1"}})
            self.assertEqual(hub.hub_of("R58N").name, "hub1")
            self.assertIsNone(hub.hub_of("LOCAL1"))
            self.assertEqual(hub.adb_device("R58N").serial, "R58N")
            self.assertIsNone(hub.adb_device("LOCAL1"))
        self.assertEqual(hub.status()[0]["adb"], "ok")
        self.assertEqual(hub.status()[0]["devices"], ["R58N"])

    def test_unplugged_device_loses_route(self):
        with self.fake_list([adbutils.AdbDeviceInfo("R58N", "device", {})]):
            hub.android_devices()
        with self.fake_list([]):
            hub.android_devices()
        self.assertNotIn("R58N", hub._android)

    def test_tunnel_down_is_reported_not_raised(self):
        with self.fake_list([adbutils.AdbDeviceInfo("R58N", "device", {})]):
            hub.android_devices()
        with self.fake_list(error=adbutils.AdbError("connect refused")):
            self.assertEqual(hub.android_devices(), {})
        self.assertIn("mất kết nối", hub.status()[0]["adb"])
        self.assertEqual(hub.status()[0]["devices"], [])

    def wifi_list(self, items, serialno="R5CT00", calls=None):
        """Như fake_list, thêm máy wifi trả ro.serialno = serialno."""
        def factory(self_hub, timeout=10):
            client = mock.Mock()
            client.list.return_value = items

            def device(serial):
                def shell(cmd, timeout=None):
                    if calls is not None:
                        calls.append((serial, cmd))
                    return serialno + "\n"
                return SimpleNamespace(serial=serial, shell=shell)
            client.device.side_effect = device
            return client
        return mock.patch.object(hub.Hub, "client", factory)

    def test_wifi_device_keeps_real_serial(self):
        hub._net_real.clear()
        calls = []
        items = [adbutils.AdbDeviceInfo("192.168.1.25:5555", "device", {"model": "SM_F926B"})]
        with self.wifi_list(items, calls=calls):
            found = hub.android_devices()
            self.assertEqual(found, {"R5CT00": {"state": "device", "model": "SM-F926B", "hub": "hub1"}})
            self.assertEqual(hub.adb_serial("R5CT00"), "192.168.1.25:5555")
            self.assertEqual(hub.adb_device("R5CT00").serial, "192.168.1.25:5555")
            hub.android_devices()
        self.assertEqual(calls, [("192.168.1.25:5555", "getprop ro.serialno")])    # nhớ, không hỏi máy mỗi lần
        self.assertEqual(hub.status()[0]["devices"], ["R5CT00"])

    def test_wifi_offline_uses_known_serial_or_stays_unknown(self):
        hub._net_real.clear()
        with self.wifi_list([adbutils.AdbDeviceInfo("192.168.1.25:5555", "offline", {})]):
            self.assertIn("192.168.1.25:5555", hub.android_devices())      # chưa từng hỏi được: giữ serial wifi
        with self.wifi_list([adbutils.AdbDeviceInfo("192.168.1.25:5555", "device", {})]):
            hub.android_devices()
        with self.wifi_list([adbutils.AdbDeviceInfo("192.168.1.25:5555", "offline", {})]):
            self.assertEqual(hub.android_devices()["R5CT00"]["state"], "offline")

    def test_usb_preferred_over_wifi_for_same_phone(self):
        hub._net_real.clear()
        both = [adbutils.AdbDeviceInfo("192.168.1.25:5555", "device", {}),
                adbutils.AdbDeviceInfo("R5CT00", "device", {})]
        with self.wifi_list(both):
            self.assertEqual(list(hub.android_devices()), ["R5CT00"])
            self.assertEqual(hub.adb_serial("R5CT00"), "R5CT00")
        # rút USB: chuyển sang wifi; USB còn treo "offline" thì vẫn chọn wifi đang dùng được
        with self.wifi_list([adbutils.AdbDeviceInfo("R5CT00", "offline", {}), both[0]]):
            self.assertEqual(hub.android_devices()["R5CT00"]["state"], "device")
            self.assertEqual(hub.adb_serial("R5CT00"), "192.168.1.25:5555")
        with self.wifi_list([adbutils.AdbDeviceInfo("R5CT00", "device", {})]):
            hub.android_devices()
            self.assertEqual(hub.adb_serial("R5CT00"), "R5CT00")

    def multi_hub(self, lists, serialno="R5CT00"):
        """Mỗi hub một danh sách máy: {tên hub: [AdbDeviceInfo] hoặc lỗi}; máy wifi trả ro.serialno = serialno.
        adb_device() trả về đồ giả ghi lại hub nào được gọi."""
        def factory(self_hub, timeout=10):
            client = mock.Mock()
            got = lists.get(self_hub.name, [])
            if isinstance(got, Exception):
                client.list.side_effect = got
            else:
                client.list.return_value = got
            client.device.side_effect = lambda serial: SimpleNamespace(
                serial=serial, hub=self_hub.name, shell=lambda cmd, timeout=None: serialno + "\n")
            return client
        return mock.patch.object(hub.Hub, "client", factory)

    def use_hubs(self, names):
        self.cfg.write_text(json.dumps([{"name": n, "adb": f"127.0.0.1:{25037 + 10000 * i}"} for i, n in enumerate(names)]))
        hub._cache = (-1.0, [])

    def test_usb_at_one_hub_beats_wifi_at_another(self):
        """16/11/2026: hub2 bật lại, tự `adb connect` Fold3 qua wifi trong khi Fold3 cắm USB ở hub3. Gami chọn
        hub3 nhưng còn giữ serial "ip:5555" của hub2 → "device '192.168.1.25:5555' not found"."""
        wifi = adbutils.AdbDeviceInfo("192.168.1.25:5555", "device", {"model": "SM_F926B"})
        usb = adbutils.AdbDeviceInfo("R5CT00", "device", {"model": "SM_F926B"})
        for names in (["hub2", "hub3"], ["hub3", "hub2"]):
            with self.subTest(order=names):
                hub._net_real.clear()
                hub._android.clear()
                hub._adb_serial.clear()
                self.use_hubs(names)
                with self.multi_hub({"hub2": [wifi], "hub3": [usb]}):
                    found = hub.android_devices()
                    self.assertEqual(found, {"R5CT00": {"state": "device", "model": "SM-F926B", "hub": "hub3"}})
                    self.assertEqual(hub.adb_serial("R5CT00"), "R5CT00")
                    dev = hub.adb_device("R5CT00")
                    self.assertEqual((dev.hub, dev.serial), ("hub3", "R5CT00"))
                self.assertEqual({s["name"]: s["devices"] for s in hub.status()},
                                 {"hub2": [], "hub3": ["R5CT00"]})

    def test_route_follows_phone_between_hubs(self):
        """Máy đổi đường giữa các hub: serial adb luôn của hub đang giữ máy, không sót "ip:5555" của hub cũ."""
        hub._net_real.clear()
        self.use_hubs(["hub2", "hub3"])
        wifi = adbutils.AdbDeviceInfo("192.168.1.25:5555", "device", {})
        usb = adbutils.AdbDeviceInfo("R5CT00", "device", {})

        def route():
            hub.android_devices()
            dev = hub.adb_device("R5CT00")
            return dev.hub, dev.serial

        with self.multi_hub({"hub2": [wifi], "hub3": []}):        # chỉ có wifi qua hub2
            self.assertEqual(route(), ("hub2", "192.168.1.25:5555"))
        with self.multi_hub({"hub2": [wifi], "hub3": [usb]}):     # cắm USB vào hub3
            self.assertEqual(route(), ("hub3", "R5CT00"))
        with self.multi_hub({"hub2": OSError("tunnel down"), "hub3": [usb]}):   # hub2 tắt
            self.assertEqual(route(), ("hub3", "R5CT00"))
        with self.multi_hub({"hub2": [wifi], "hub3": []}):        # rút USB: quay về wifi
            self.assertEqual(route(), ("hub2", "192.168.1.25:5555"))
        with self.multi_hub({"hub2": [wifi], "hub3": [adbutils.AdbDeviceInfo("R5CT00", "offline", {})]}):
            self.assertEqual(route(), ("hub2", "192.168.1.25:5555"))   # USB treo offline: wifi đang dùng được

    def test_wifi_serial_unreadable_keeps_wifi_serial(self):
        hub._net_real.clear()
        with self.wifi_list([adbutils.AdbDeviceInfo("10.0.0.9:5555", "device", {})], serialno=""):
            self.assertEqual(list(hub.android_devices()), ["10.0.0.9:5555"])
            self.assertEqual(hub.adb_serial("10.0.0.9:5555"), "10.0.0.9:5555")

    def test_all_devices_merges_local_and_hub(self):
        with self.fake_list([adbutils.AdbDeviceInfo("R58N", "device", {"model": "A51"})]), \
                mock.patch.object(worker, "adb_devices", return_value={"LOCAL1": {"state": "device", "model": "F926", "hub": ""}}), \
                mock.patch.object(worker, "ios_devices", return_value={}):
            devs = worker.all_devices()
        self.assertEqual(devs["R58N"]["hub"], "hub1")
        self.assertEqual(devs["LOCAL1"]["hub"], "")


class PosterRemoteAdbTest(HubCase):
    def make(self, remote):
        with mock.patch.object(hub, "adb_device", return_value=remote), \
                mock.patch("gami.tiktok.u2.connect", return_value=mock.Mock()) as conn:
            p = TikTokPoster("R58N", debug_dir=self.tmp / "debug")
        conn.assert_called_once_with(remote or "R58N")   # máy cắm thẳng vào Mac: u2 nhận serial như cũ
        return p

    def test_shell_and_push_go_through_adbutils(self):
        remote = mock.Mock()
        remote.shell2.return_value = SimpleNamespace(returncode=0, output="_id=42\n")
        p = self.make(remote)
        with mock.patch("gami.tiktok.subprocess.run") as run, mock.patch.object(hub, "push") as push:
            self.assertEqual(p.shell("content query"), "_id=42\n")
            p.adb("push", "/tmp/a.mp4", "/sdcard/DCIM/GamiAuto/a.mp4")
        run.assert_not_called()   # không gọi adb CLI (tránh bật adb server thứ hai trên Mac)
        remote.shell2.assert_called_once_with("content query", timeout=120)
        push.assert_called_once_with(remote, "/tmp/a.mp4", "/sdcard/DCIM/GamiAuto/a.mp4")
        remote.sync.push.assert_not_called()   # adbutils sync.push lệch giao thức qua đường hầm, xem hub.push

    def test_shell_error_and_unsupported(self):
        remote = mock.Mock()
        remote.shell2.return_value = SimpleNamespace(returncode=1, output="No such file")
        p = self.make(remote)
        with self.assertRaises(StepError):
            p.shell("rm /x")
        self.assertEqual(p.adb("shell", "rm /x", check=False), "No such file")
        with self.assertRaises(StepError):
            p.adb("install", "x.apk")
        for err in (adbutils.AdbError("push x: invalid data message"), EOFError("closed")):
            with mock.patch.object(hub, "push", side_effect=err), self.assertRaises(StepError):
                p.adb("push", "a", "b")

    def test_local_device_keeps_adb_cli(self):
        p = self.make(None)
        with mock.patch("gami.tiktok.subprocess.run", return_value=SimpleNamespace(returncode=0, stdout="ok", stderr="")) as run:
            self.assertEqual(p.shell("echo ok"), "ok")
        self.assertEqual(run.call_args[0][0], ["adb", "-s", "R58N", "shell", "echo ok"])


class IPhoneLockTest(unittest.TestCase):
    """Hai iPhone (vd. cùng cắm ở hub) dùng chung cổng WDA 8100 trên Mac → không được chạy song song."""

    OLD, NEW, ANDROID = "0123456789abcdef0123456789abcdef01234567", "00008150-0001234567890ABC", "R5CT00AAAAA"

    def test_serial_kinds(self):
        self.assertTrue(worker.is_ios_serial(self.OLD))
        self.assertTrue(worker.is_ios_serial(self.NEW))
        for s in (self.ANDROID, "R3CR00BBBBB", "emulator-5554", "192.168.1.5:5555", "0123456789ABCDEF"):
            self.assertFalse(worker.is_ios_serial(s), s)

    def test_iphones_share_one_lock_android_does_not(self):
        w = worker.Worker()
        self.assertIs(w.lock(self.OLD), w.lock(self.NEW))
        self.assertIsNot(w.lock(self.ANDROID), w.lock(self.OLD))
        self.assertIsNot(w.lock(self.ANDROID), w.lock("R3CR00BBBBB"))

    def test_second_iphone_waits_while_first_runs(self):
        w = worker.Worker()
        seen = []

        def first():
            with self.assertRaisesRegex(worker.DeviceBusy, "iPhone khác đang chạy.*đồng bộ"):
                w.device_op(self.NEW, "chụp màn hình", lambda: None)
            seen.append(w.device_op(self.ANDROID, "chụp màn hình", lambda: "android vẫn chạy"))
            return "ok"

        self.assertEqual(w.device_op(self.OLD, "đồng bộ tài khoản", first), "ok")
        self.assertEqual(seen, ["android vẫn chạy"])
        self.assertEqual(w.device_op(self.NEW, "chụp màn hình", lambda: "xong"), "xong")   # nhả khoá rồi thì chạy được


class ProfileTabTest(unittest.TestCase):
    """Tab hồ sơ TikTok iOS, nút đọc thật qua WDA ngày 01/11/2026 (@kenhiphone, iPhone ở hub)."""

    NODES = [
        {"type": "Button", "label": "Bài đăng 784", "name": "profile_tab_public_post", "rect": {"x": 16, "y": 340}},
        {"type": "Button", "label": "Riêng tư", "name": "profile_tab_private", "rect": {"x": 134, "y": 340}},
        {"type": "Button", "label": "Bài đăng mới nhất #trending . Video. 0 lượt xem.", "name": "", "rect": {"x": 0, "y": 381}},
    ]

    def poster(self, nodes):
        p = ios.IOSTikTokPoster.__new__(ios.IOSTikTokPoster)
        p.wda = mock.Mock()
        p.wda.nodes.return_value = nodes
        return p

    def test_finds_tabs_by_name_even_with_post_count(self):
        p = self.poster(self.NODES)
        self.assertEqual(p.profile_tab("public")["name"], "profile_tab_public_post")
        self.assertEqual(p.profile_tab(None)["name"], "profile_tab_public_post")
        self.assertEqual(p.profile_tab("private")["name"], "profile_tab_private")

    def test_label_fallback_ignores_video_tiles(self):
        nodes = [dict(n, name="") for n in self.NODES]          # bản TikTok không có name
        self.assertEqual(self.poster(nodes).profile_tab("public")["label"], "Bài đăng 784")
        with self.assertRaises(StepError):                       # chỉ còn ô video có chữ "Bài đăng" → không bấm nhầm
            self.poster(nodes[2:]).profile_tab("public", timeout=0)


class FakeSyncDevice:
    """adbd giả cho giao thức sync: đầu kia của socketpair đọc SEND/DATA/DONE rồi trả OKAY hoặc FAIL."""

    def __init__(self, fail: str = ""):
        self.fail = fail
        self.received = b""
        self.path = ""
        self.commands = []

    def open_transport(self, timeout=None):
        ours, theirs = socket.socketpair()
        ours.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)   # bộ đệm nhỏ như đường hầm đầy: send() gửi dở
        self.thread = threading.Thread(target=self._serve, args=(theirs,))
        self.thread.start()
        conn = mock.MagicMock()
        conn.conn = ours
        conn.__enter__.return_value = conn
        conn.__exit__.side_effect = lambda *a: ours.close()
        conn.send_command.side_effect = self.commands.append
        conn.read_exact.side_effect = lambda n: self._read(ours, n)
        conn.read_uint32.side_effect = lambda: struct.unpack("<I", self._read(ours, 4))[0]
        return conn

    @staticmethod
    def _read(sock, n):
        buf = b""
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                raise EOFError
            buf += chunk
        return buf

    def _serve(self, sock):
        with sock:
            cmd, n = struct.unpack("<4sI", self._read(sock, 8))
            assert cmd == b"SEND"
            self.path = self._read(sock, n).decode()
            while True:
                cmd, n = struct.unpack("<4sI", self._read(sock, 8))
                if cmd == b"DONE":
                    break
                assert cmd == b"DATA" and n <= 64 * 1024, (cmd, n)
                self.received += self._read(sock, n)
            if self.fail:
                sock.sendall(b"FAIL" + struct.pack("<I", len(self.fail)) + self.fail.encode())
            else:
                sock.sendall(b"OKAY" + struct.pack("<I", 0))


class PushTest(HubCase):
    def test_push_sends_whole_file_in_valid_packets(self):
        src = self.tmp / "v.mp4"
        data = os.urandom(3 * 1024 * 1024 + 123)
        src.write_bytes(data)
        dev = FakeSyncDevice()
        self.assertEqual(hub.push(dev, src, "/sdcard/DCIM/GamiAuto/v.mp4"), len(data))
        dev.thread.join(5)
        self.assertEqual(dev.commands, ["sync:"])
        self.assertEqual(dev.path, "/sdcard/DCIM/GamiAuto/v.mp4,33188")   # 0o100644
        self.assertEqual(dev.received, data)

    def test_push_reports_device_error(self):
        src = self.tmp / "v.mp4"
        src.write_bytes(b"x" * 1000)
        dev = FakeSyncDevice(fail="No space left on device")
        with self.assertRaisesRegex(adbutils.AdbError, "No space left"):
            hub.push(dev, src, "/sdcard/v.mp4")
        dev.thread.join(5)


class IOSTest(HubCase):
    def setUp(self):
        super().setUp()
        ios._devs_cache = (0.0, {})

    def fake_pmd3(self, local, remote):
        calls = []

        def run(*args, timeout=60, check=True):
            calls.append(args)
            if args[:2] == ("usbmux", "list"):
                items = remote if "--usbmux" in args else local
                if items is None:
                    raise StepError("ConnectionResetError")
                return json.dumps(items)
            return ""
        return run, calls

    def phone(self, udid, ver="15.8.4"):
        return {"UniqueDeviceID": udid, "ConnectionType": "USB", "ProductType": "iPhone8,1",
                "DeviceName": "iPhone", "ProductVersion": ver}

    def test_lists_hub_iphones_and_routes_pmd3(self):
        run, calls = self.fake_pmd3(local=[self.phone("MAC-UDID")], remote=[self.phone("HUB-UDID")])
        with mock.patch.object(ios, "pmd3", side_effect=run), mock.patch.object(hub, "port_open", return_value=True), \
                mock.patch.object(ios.Path, "exists", return_value=True):
            devs = ios.ios_devices(fresh=True)
            self.assertEqual(devs["HUB-UDID"]["hub"], "hub1")
            self.assertEqual(devs["MAC-UDID"]["hub"], "")
            self.assertEqual(hub.usbmux_args("HUB-UDID"), ["--usbmux", "127.0.0.1:27016"])
            self.assertEqual(hub.usbmux_args("MAC-UDID"), [])
            self.assertEqual(hub.status()[0]["usbmux"], "ok")
            d = ios.IOSDevice("HUB-UDID")
            d.pmd("mounter", "list")
        self.assertEqual(calls[-1], ("mounter", "list", "--udid", "HUB-UDID", "--usbmux", "127.0.0.1:27016"))

    def test_hub_without_iphone(self):
        run, _ = self.fake_pmd3(local=[], remote=None)    # usbmuxd của laptop chưa chạy
        with mock.patch.object(ios, "pmd3", side_effect=run), mock.patch.object(hub, "port_open", return_value=True), \
                mock.patch.object(ios.Path, "exists", return_value=True):
            self.assertEqual(ios.ios_devices(fresh=True), {})
        self.assertIn("chưa có iPhone", hub.status()[0]["usbmux"])

    def test_tunnel_down_skips_hub(self):
        run, calls = self.fake_pmd3(local=[self.phone("MAC-UDID")], remote=[self.phone("HUB-UDID")])
        with mock.patch.object(ios, "pmd3", side_effect=run), mock.patch.object(hub, "port_open", return_value=False), \
                mock.patch.object(ios.Path, "exists", return_value=True):
            self.assertEqual(list(ios.ios_devices(fresh=True)), ["MAC-UDID"])
        self.assertFalse(any("--usbmux" in c for c in calls))
        self.assertEqual(hub.status()[0]["usbmux"], "mất kết nối")


if __name__ == "__main__":
    unittest.main()
