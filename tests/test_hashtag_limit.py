"""Kiểm thử giới hạn hashtag của TikTok (gami/hashtags.py MAX_HASHTAGS): caption quá giới hạn không vào được hàng chờ
qua API, và worker báo lỗi trước khi mở máy (không tính lượt chạy).

Chạy: .venv/bin/python -m unittest discover -s tests -t . -v
DB tạm riêng cho file này, không chạy worker nền, không đụng máy.
"""

import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

os.environ.setdefault("GAMI_DATA_DIR", tempfile.mkdtemp(prefix="gami-test-"))
os.environ.setdefault("GAMI_NO_WORKER", "1")

from fastapi import HTTPException  # noqa: E402

from gami import hashtags  # noqa: E402
from gami.app import db  # noqa: E402
from gami.app import server  # noqa: E402
from gami.app import worker as worker_mod  # noqa: E402

OK = "Câu hay #a #b #c #d"
OVER = "Câu hay #a #b #c #d #e"


class HashtagLimitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="gami-tags-test-"))
        cls.patches = [mock.patch.object(db, "DB_PATH", cls.tmp / "gami.db"),
                       mock.patch.object(db, "MEDIA_DIR", cls.tmp / "media"),
                       mock.patch.object(db, "THUMB_DIR", cls.tmp / "thumbs")]
        for p in cls.patches:
            p.start()
        db.init()
        db.execute("INSERT INTO devices(serial) VALUES ('S1')")
        cls.lite = db.execute("INSERT INTO accounts(device_serial, platform, username, jitter_min, created_at) "
                              "VALUES ('S1', 'lite', 'kenh1', 0, ?)", db.now())
        cls.fb = db.execute("INSERT INTO accounts(device_serial, platform, username, jitter_min, created_at) "
                            "VALUES ('S1', 'facebook', 'trang', 0, ?)", db.now())

    @classmethod
    def tearDownClass(cls):
        for p in cls.patches:
            p.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        db.execute("DELETE FROM posts")

    def post(self, caption, status="draft", account_id=None, run_at=None):
        return db.execute(
            "INSERT INTO posts(account_id, video_path, video_name, caption, visibility, action, status, run_at, "
            "created_at, updated_at) VALUES (?, '/tmp/v.mp4', 'v.mp4', ?, 'public', 'post', ?, ?, ?, ?)",
            account_id, caption, status, run_at, db.now(), db.now())

    def get(self, pid):
        return db.row("SELECT * FROM posts WHERE id = ?", pid)

    def assertRejected(self, fn, *args):
        with self.assertRaises(HTTPException) as cm:
            fn(*args)
        self.assertEqual(cm.exception.status_code, 400)
        self.assertIn("Caption có 5 hashtag — TikTok chỉ nhận tối đa 4", cm.exception.detail)

    def test_over_limit(self):
        self.assertEqual(hashtags.over_limit(OK), "")
        self.assertEqual(hashtags.over_limit(OVER), "Caption có 5 hashtag — TikTok chỉ nhận tối đa 4")
        self.assertEqual(hashtags.over_limit(""), "")

    # ---------- API: bài sai không vào được hàng chờ ----------
    def test_create_queued_tiktok_post_rejected_draft_allowed(self):
        at = (datetime.now() + timedelta(hours=1)).isoformat(timespec="minutes")
        self.assertRejected(server._check_new, "public", "post", False, self.lite, "schedule", at, [OVER])
        self.assertRejected(server._check_new, "public", "post", False, self.lite, "now", None, [OK, OVER])
        self.assertEqual(server._check_new("public", "post", False, self.lite, "draft", None, [OVER])["id"], self.lite)
        self.assertEqual(server._check_new("public", "post", False, self.lite, "now", None, [OK])["id"], self.lite)
        self.assertEqual(server._check_new("public", "post", False, self.fb, "now", None, [OVER])["id"], self.fb)
        with mock.patch.object(server.drive, "cached_meta") as meta:     # Drive: caption riêng của từng video
            body = server.DrivePosts(files=[server.DriveFile(id="a" * 33), server.DriveFile(id="b" * 33, caption=OVER)],
                                     caption=OK, account_id=self.lite, when="now")
            self.assertRejected(server.create_drive_posts, body)
            meta.assert_not_called()
        self.assertEqual(db.row("SELECT COUNT(*) n FROM posts")["n"], 0)

    def test_schedule_and_run_now_rejected(self):
        bad, good, fb = self.post(OVER, account_id=self.lite), self.post(OK, account_id=self.lite), \
            self.post(OVER, account_id=self.fb)
        self.assertRejected(server.schedule_post, bad, server.ScheduleBody())
        self.assertRejected(server.schedule_post, bad, server.ScheduleBody(scheduled_at="2030-01-01T09:00"))
        self.assertEqual(self.get(bad)["status"], "draft")
        server.schedule_post(good, server.ScheduleBody())
        server.schedule_post(fb, server.ScheduleBody())         # Facebook không có giới hạn này
        self.assertEqual((self.get(good)["status"], self.get(fb)["status"]), ("scheduled", "scheduled"))

    def test_patch_caption_of_scheduled_post(self):
        sched, draft = self.post(OK, "scheduled", self.lite, db.now()), self.post(OK, account_id=self.lite)
        self.assertRejected(server.patch_post, sched, server.PostPatch(caption=OVER))
        self.assertEqual(self.get(sched)["caption"], OK)
        server.patch_post(draft, server.PostPatch(caption=OVER))   # nháp: vẫn lưu, chặn lúc hẹn giờ
        self.assertEqual(self.get(draft)["caption"], OVER)
        fb = self.post(OVER, "scheduled", self.fb, db.now())
        server.patch_post(fb, server.PostPatch(visibility="private"))
        self.assertRejected(server.patch_post, fb, server.PostPatch(account_id=self.lite))   # đổi sang kênh TikTok

    def test_bulk_schedule_skips_over_limit(self):
        bad, good = self.post(OVER, account_id=self.lite), self.post(OK, account_id=self.lite)
        r = server.bulk_patch_posts(server.BulkPatch(ids=[bad, good], when="now"))
        self.assertEqual(r["updated"], [good])
        self.assertEqual(r["errors"][0]["id"], bad)
        self.assertIn("tối đa 4", r["errors"][0]["error"])
        self.assertEqual((self.get(bad)["status"], self.get(good)["status"]), ("draft", "scheduled"))

    # ---------- worker: báo lỗi trước khi mở máy ----------
    def test_worker_fails_over_limit_post_without_opening_device(self):
        due = (datetime.now() - timedelta(minutes=1)).isoformat(timespec="seconds")
        bad, good = self.post(OVER, "scheduled", self.lite, due), self.post(OK, "scheduled", self.lite, due)
        fb = self.post(OVER, "scheduled", self.fb, due)
        w = worker_mod.Worker()
        with mock.patch.object(worker_mod, "all_devices", return_value={"S1": {"state": "device"}}), \
                mock.patch.object(worker_mod.threading, "Thread") as thread, \
                mock.patch.object(worker_mod, "make_poster") as make_poster:
            w.tick()
        started = [c.kwargs["args"][0]["id"] for c in thread.call_args_list]
        self.assertNotIn(bad, started)
        self.assertEqual(started, [good])                   # cùng máy S1: bài Facebook chờ lượt sau
        self.assertIn(fb, w.waiting)
        make_poster.assert_not_called()
        p = self.get(bad)
        self.assertEqual((p["status"], p["attempts"]), ("failed", 0))
        self.assertEqual(p["last_error"], "Caption có 5 hashtag — TikTok chỉ nhận tối đa 4. Bớt hashtag rồi hẹn lại.")
        self.assertTrue(p["finished_at"])


    def test_state_lists_caption_limits(self):
        """Giao diện đọc giới hạn ô mô tả (TikTok Lite 150 ký tự) cạnh max_hashtags để báo trước mô tả bị cắt."""
        with mock.patch.object(server, "all_devices", return_value={}), \
                mock.patch.object(server.hub, "status", return_value=[]):
            st = server.state()
        self.assertEqual(st["caption_limits"], {"lite": 150, "lite_island": 150, "lite_xspace": 150})
        self.assertEqual(st["max_hashtags"], hashtags.MAX_HASHTAGS)


if __name__ == "__main__":
    unittest.main()
