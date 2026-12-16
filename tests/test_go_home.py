"""Bài xong (thành công hay lỗi) thì đưa máy về màn hình chính, trừ khi máy còn bài chạy ngay sau
(gami/app/worker.py: Worker.go_home, next_on_device; poster: TikTokPoster.go_home, IOSTikTokPoster.go_home)."""

from __future__ import annotations

import contextlib
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("GAMI_DATA_DIR", tempfile.mkdtemp(prefix="gami-test-"))
os.environ.setdefault("GAMI_NO_WORKER", "1")

from gami import ios, tiktok  # noqa: E402
from gami.app import db, hub_stage, proxies  # noqa: E402
from gami.app import worker as worker_mod  # noqa: E402
from gami.tiktok import StepError  # noqa: E402


def later(minutes: float) -> str:
    return (datetime.now() + timedelta(minutes=minutes)).isoformat(timespec="seconds")


class WorkerGoHomeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="gami-home-"))
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)

        @contextlib.contextmanager
        def video_for(p, serial, ios=False):
            yield Path("/tmp/v.mp4"), ""
        for p in (mock.patch.object(db, "DB_PATH", cls.tmp / "gami.db"),
                  mock.patch.object(db, "MEDIA_DIR", cls.tmp / "media"),
                  mock.patch.object(db, "THUMB_DIR", cls.tmp / "thumbs"),
                  mock.patch.object(hub_stage, "video_for", video_for), mock.patch.object(hub_stage, "after_run"),
                  mock.patch.object(proxies, "blocks_app", return_value=None), mock.patch.object(proxies, "ensure")):
            p.start()
            cls.addClassCleanup(p.stop)
        db.init()
        for serial in ("S1", "S2"):
            db.execute("INSERT INTO devices(serial) VALUES (?)", serial)

    def setUp(self):
        db.execute("DELETE FROM posts")
        db.execute("DELETE FROM accounts")
        self.tiktok = self.account("S1", "tiktok", "kenh_a")
        self.facebook = self.account("S1", "facebook", "trang_b")
        self.poster = mock.Mock(pressed_publish=False)
        self.poster.run.return_value = SimpleNamespace(status="posted", detail="ok", screenshot="")
        self.poster.snapshot.return_value = Path("debug/loi.png")
        p = mock.patch.object(worker_mod, "make_poster", return_value=self.poster)
        p.start()
        self.addCleanup(p.stop)

    def account(self, serial, platform, username, **kw):
        cols = {"device_serial": serial, "platform": platform, "username": username, "jitter_min": 0,
                "created_at": db.now(), **kw}
        return db.execute(f"INSERT INTO accounts({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                          *cols.values())

    def post(self, account_id, run_at=None, scheduled=True, status="scheduled", **kw):
        cols = {"account_id": account_id, "video_path": "/tmp/v.mp4", "video_name": "v.mp4", "caption": "cap",
                "visibility": "public", "action": "post", "status": status, "run_at": run_at or db.now(),
                "scheduled_at": db.now() if scheduled else None, "created_at": db.now(), "updated_at": db.now(), **kw}
        return db.execute(f"INSERT INTO posts({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                          *cols.values())

    def run_post(self, pid):
        worker_mod.Worker().run_post(db.row(
            "SELECT p.*, a.username, a.platform, a.device_serial, a.sound_default FROM posts p "
            "JOIN accounts a ON a.id = p.account_id WHERE p.id = ?", pid))
        return db.row("SELECT * FROM posts WHERE id = ?", pid)

    # ---------- về Home ----------
    def test_home_after_success(self):
        p = self.run_post(self.post(self.tiktok, scheduled=False))
        self.assertEqual(p["status"], "posted")
        self.poster.go_home.assert_called_once_with()

    def test_home_after_error_and_retry_later(self):
        self.poster.run.side_effect = StepError("Không thấy ô mô tả")
        p = self.run_post(self.post(self.tiktok))
        self.assertEqual(p["status"], "scheduled")          # thử lại sau 10 phút: không tính là bài chạy ngay
        self.poster.go_home.assert_called_once_with()

    def test_home_after_error_post_publish(self):
        def run(job):
            self.poster.pressed_publish = True
            raise StepError("Không thấy bài trên hồ sơ")
        self.poster.run.side_effect = run
        p = self.run_post(self.post(self.tiktok))
        self.assertEqual(p["status"], "unverified")
        self.poster.go_home.assert_called_once_with()

    def test_home_error_only_logged(self):
        self.poster.go_home.side_effect = StepError("adb shell lỗi: device offline")
        with self.assertLogs("gami.worker", "WARNING") as logs:
            p = self.run_post(self.post(self.tiktok, scheduled=False))
        self.assertEqual((p["status"], p["last_error"]), ("posted", ""))
        self.assertIn("về màn hình chính", logs.output[-1])

    def test_web_channel_skipped(self):
        web = self.account(db.WEB_SERIAL, "youtube_web", "kenh_web")
        with mock.patch.object(worker_mod.web_accounts, "poster_for", return_value=self.poster):
            p = self.run_post(self.post(web, scheduled=False))
        self.assertEqual(p["status"], "posted")
        self.poster.go_home.assert_not_called()

    # ---------- còn bài chạy ngay trên cùng máy ----------
    def test_stays_when_next_post_due_on_same_device(self):
        nxt = self.post(self.facebook)                       # app khác, cùng máy, đến hạn
        with self.assertLogs("gami.worker", "INFO") as logs:
            self.run_post(self.post(self.tiktok, scheduled=False))
        self.poster.go_home.assert_not_called()
        self.assertTrue(any(f"#{nxt}" in line for line in logs.output))

    def test_stays_when_next_post_due_within_window(self):
        self.post(self.facebook, run_at=later(worker_mod.NEXT_WITHIN_SEC / 60 / 2))
        self.run_post(self.post(self.tiktok, scheduled=False))
        self.poster.go_home.assert_not_called()

    def test_home_when_next_post_is_later(self):
        self.post(self.facebook, run_at=later(30))
        self.run_post(self.post(self.tiktok, scheduled=False))
        self.poster.go_home.assert_called_once_with()

    def test_home_when_next_post_on_other_device(self):
        self.post(self.account("S2", "tiktok", "kenh_c"))
        self.run_post(self.post(self.tiktok, scheduled=False))
        self.poster.go_home.assert_called_once_with()

    def test_home_when_next_post_waits_for_gap(self):
        # bài kế của cùng tài khoản phải giãn cách 120 phút sau bài vừa đăng: còn lâu mới chạy
        self.post(self.tiktok)
        self.run_post(self.post(self.tiktok))
        self.poster.go_home.assert_called_once_with()

    def test_home_when_next_account_is_off(self):
        self.post(self.account("S1", "youtube", "kenh_tat", active=0))
        self.run_post(self.post(self.tiktok, scheduled=False))
        self.poster.go_home.assert_called_once_with()


class PosterGoHomeTest(unittest.TestCase):
    def test_android_local_presses_home(self):
        p = object.__new__(tiktok.TikTokPoster)
        p.serial, p.remote = "S1", None
        with mock.patch.object(tiktok.subprocess, "run",
                               return_value=SimpleNamespace(returncode=0, stdout="", stderr="")) as run:
            p.go_home()
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], ["adb", "-s", "S1", "shell", "input keyevent KEYCODE_HOME"])

    def test_android_hub_presses_home_via_adbutils(self):
        p = object.__new__(tiktok.TikTokPoster)
        p.serial, p.remote = "R3CN00CCCCC", mock.Mock()
        p.remote.shell2.return_value = SimpleNamespace(returncode=0, output="")
        p.go_home()
        p.remote.shell2.assert_called_once_with("input keyevent KEYCODE_HOME", timeout=120)

    def test_ios_presses_home_through_wda(self):
        p = object.__new__(ios.IOSTikTokPoster)
        p.wda = mock.Mock(sid="abc")
        p.go_home()
        p.wda.press_home.assert_called_once_with()

    def test_ios_without_wda_session_does_nothing(self):
        p = object.__new__(ios.IOSTikTokPoster)
        p.wda = mock.Mock(sid="")
        p.go_home()
        p.wda.press_home.assert_not_called()


if __name__ == "__main__":
    unittest.main()
