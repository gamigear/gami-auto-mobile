"""Kiểm thử nút "Điều khiển" (cửa sổ scrcpy trên Mac, gami/app/remote.py): lệnh cho máy cắm Mac / máy ở hub,
đường hầm video riêng, báo lỗi khi scrcpy dừng ngay, đóng cửa sổ thì đóng đường hầm.

Chạy: .venv/bin/python -m unittest discover -s tests -t . -v
Không mở scrcpy/ssh thật: subprocess.Popen là đồ giả ghi log như scrcpy.
"""

import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("GAMI_DATA_DIR", tempfile.mkdtemp(prefix="gami-test-"))
os.environ.setdefault("GAMI_NO_WORKER", "1")

from gami import hub  # noqa: E402
from gami.app import db, remote  # noqa: E402

HUB = hub.Hub("hub1", adb="127.0.0.1:15037", ssh="hub1")


class FakeProc:
    """Giả subprocess.Popen: scrcpy ghi `lines` vào log; `exit_code` != None = thoát ngay."""

    def __init__(self, args, lines=(), exit_code=None, stdout=None, **kw):
        self.args, self.env = args, kw.get("env")
        self.returncode = exit_code
        self._done = threading.Event()
        if exit_code is not None:
            self._done.set()
        if stdout is not None and lines:
            stdout.write("".join(f"{x}\n" for x in lines))
            stdout.flush()
        self.terminated = False

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self._done.wait(timeout)
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = -15
        self._done.set()

    kill = terminate


class RemoteCase(unittest.TestCase):
    def setUp(self):
        db.init()
        db.execute("INSERT OR REPLACE INTO devices(serial, name, model, last_seen) VALUES (?, ?, ?, ?)",
                   "R1", "", "SM-F926B", db.now())
        tmp = Path(tempfile.mkdtemp(prefix="gami-remote-"))
        self.listening = set()      # cổng mà đường hầm ssh giả đang nghe
        for p in (mock.patch.object(remote, "LOG_DIR", tmp), mock.patch.object(remote, "GRACE", 0.05),
                  mock.patch.object(remote, "_listening", lambda port: port in self.listening),
                  mock.patch.object(remote.shutil, "which", lambda name: f"/opt/homebrew/bin/{name}")):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(remote.close_all)
        self.procs = []

    def popen(self, scrcpy_lines=("[server] INFO: Device: [samsung] samsung SM-F926B (Android 15)",), scrcpy_exit=None):
        def factory(args, **kw):
            if args[0] == "ssh":
                p = FakeProc(args, **kw)
                self.listening.add(int(args[args.index("-L") + 1].split(":")[1]))
            else:
                p = FakeProc(args, lines=scrcpy_lines, exit_code=scrcpy_exit, **kw)
            self.procs.append(p)
            return p
        return mock.patch.object(remote.subprocess, "Popen", side_effect=factory)


class CommandTest(RemoteCase):
    def test_direct_device_uses_mac_adb(self):
        args, env = remote.command("R1", "SM-F926B", None, None)
        self.assertEqual(args[:3], ["/opt/homebrew/bin/scrcpy", "--serial=R1", "--no-audio"])
        self.assertNotIn("ADB_SERVER_SOCKET", env)
        self.assertNotIn("--force-adb-forward", args)
        self.assertNotIn("--turn-screen-off", args)

    def test_hub_device_goes_through_hub_adb_and_video_tunnel(self):
        args, env = remote.command("R1", "SM-F926B (hub1)", HUB, 27190)
        self.assertEqual(env["ADB_SERVER_SOCKET"], "tcp:127.0.0.1:15037")
        for a in ("--force-adb-forward", "--port=27190", "--tunnel-host=127.0.0.1", "--tunnel-port=27190",
                  "--max-size=1200", "--video-bit-rate=3M", "--turn-screen-off", "--window-title=SM-F926B (hub1)"):
            self.assertIn(a, args)
        tun = remote.tunnel_command(HUB, 27190)
        self.assertEqual(tun[0], "ssh")
        self.assertIn("127.0.0.1:27190:127.0.0.1:27190", tun)
        self.assertIn("ControlMaster=no", tun)
        self.assertEqual(tun[-1], "hub1")

    def test_hub_wifi_device_uses_hub_adb_serial(self):
        with mock.patch.dict(remote.hub._adb_serial, {"R1": "192.168.1.25:5555"}):
            args, _ = remote.command("R1", "SM-F926B (hub1)", HUB, 27190)
            self.assertIn("--serial=192.168.1.25:5555", args)
            args, _ = remote.command("R1", "SM-F926B", None, None)      # cắm thẳng Mac: serial như cũ
            self.assertIn("--serial=R1", args)


class OpenCloseTest(RemoteCase):
    def test_direct_device_opens_once(self):
        with mock.patch.object(remote.hub, "hub_of", return_value=None), self.popen():
            r = remote.open_window("R1", wait=2)
            self.assertEqual(r, {"title": "SM-F926B", "already": False})
            self.assertTrue(remote.running("R1"))
            self.assertEqual(remote.open_window("R1", wait=2)["already"], True)
        self.assertEqual(len(self.procs), 1)          # không có đường hầm, không mở cửa sổ thứ hai

    def test_hub_device_opens_tunnel_then_closes_it_with_window(self):
        with mock.patch.object(remote.hub, "hub_of", return_value=HUB), \
             mock.patch.object(remote.hub, "port_open", return_value=True), self.popen():
            r = remote.open_window("R1", wait=2)
        self.assertEqual(r["title"], "SM-F926B (hub1)")
        tunnel, scrcpy = self.procs
        self.assertEqual(tunnel.args[0], "ssh")
        port = remote._sessions["R1"].port
        self.assertIn(f"--tunnel-port={port}", scrcpy.args)
        remote.close_window("R1")
        self.assertTrue(scrcpy.terminated and tunnel.terminated)
        self.assertFalse(remote.running("R1"))

    def test_window_closed_by_user_drops_tunnel(self):
        with mock.patch.object(remote.hub, "hub_of", return_value=HUB), \
             mock.patch.object(remote.hub, "port_open", return_value=True), self.popen():
            remote.open_window("R1", wait=2)
        tunnel, scrcpy = self.procs
        watcher = next(t for t in threading.enumerate() if t.name == "scrcpy-R1")
        scrcpy.returncode = 0
        scrcpy._done.set()                            # người dùng bấm đóng cửa sổ
        watcher.join(2)
        self.assertTrue(tunnel.terminated)
        self.assertNotIn("R1", remote._sessions)

    def test_scrcpy_failing_reports_its_error_and_drops_tunnel(self):
        lines = ("INFO: ADB device found:", "ERROR: Could not find any ADB device", "ERROR: Server connection failed")
        with mock.patch.object(remote.hub, "hub_of", return_value=HUB), \
             mock.patch.object(remote.hub, "port_open", return_value=True), self.popen(lines, scrcpy_exit=1):
            with self.assertRaisesRegex(remote.RemoteError, "scrcpy dừng ngay: ERROR: Server connection failed"):
                remote.open_window("R1", wait=2)
        self.assertTrue(self.procs[0].terminated)
        self.assertFalse(remote.running("R1"))

    def test_hub_adb_tunnel_down_refuses_before_running_adb(self):
        # adb CLI với ADB_SERVER_SOCKET sẽ tự bật adb server trên Mac nếu đường hầm hub rớt -> không được chạy scrcpy
        with mock.patch.object(remote.hub, "hub_of", return_value=HUB), \
             mock.patch.object(remote.hub, "port_open", return_value=False), self.popen():
            with self.assertRaisesRegex(remote.RemoteError, "Mất đường hầm adb tới hub hub1"):
                remote.open_window("R1", wait=2)
        self.assertEqual(self.procs, [])

    def test_missing_scrcpy(self):
        with mock.patch.object(remote.shutil, "which", return_value=None), self.popen():
            with self.assertRaisesRegex(remote.RemoteError, "chưa cài scrcpy"):
                remote.open_window("R1", wait=2)


if __name__ == "__main__":
    unittest.main()
