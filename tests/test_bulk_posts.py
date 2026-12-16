"""Kiểm thử sửa nhanh hàng loạt bài (POST /api/posts/bulk).

Chạy: .venv/bin/python -m unittest discover -s tests -t . -v
DB tạm riêng cho file này, không chạy worker, không đụng máy.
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

from gami.app import db  # noqa: E402
from gami.app import server  # noqa: E402


class BulkPatchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="gami-bulk-test-"))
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

    def post(self, status="draft", source="upload", ai_label=1, account_id=None):
        return db.execute(
            "INSERT INTO posts(account_id, video_path, video_name, caption, visibility, action, ai_label, source, "
            "status, created_at, updated_at) VALUES (?, '/tmp/v.mp4', 'v.mp4', '', 'private', 'post', ?, ?, ?, ?, ?)",
            account_id, ai_label, source, status, db.now(), db.now())

    def get(self, pid):
        return db.row("SELECT * FROM posts WHERE id = ?", pid)

    def bulk(self, ids, **kw):
        return server.bulk_patch_posts(server.BulkPatch(ids=ids, **kw))

    def test_edits_fields_including_ai_label_on_dubbed_posts(self):
        up, dub = self.post(), self.post(source="krillin")
        r = self.bulk([up, dub], visibility="public", ai_label=False, account_id=self.lite, action="tiktok_draft")
        self.assertEqual((r["updated"], r["errors"]), ([up, dub], []))
        self.assertEqual((self.get(up)["visibility"], self.get(up)["ai_label"], self.get(up)["action"]), ("public", 0, "tiktok_draft"))
        self.assertEqual((self.get(dub)["ai_label"], self.get(dub)["account_id"], self.get(dub)["status"]), (0, self.lite, "draft"))

    def test_schedule_spaces_posts_and_skips_bad_ones(self):
        a, b, running = self.post(account_id=self.lite), self.post(account_id=self.lite), self.post(status="running")
        no_acc = self.post()
        at = (datetime.now() + timedelta(hours=2)).replace(second=0, microsecond=0)
        r = self.bulk([a, running, no_acc, b], when="schedule", scheduled_at=at.isoformat(), spacing_min=30)
        self.assertEqual(r["updated"], [a, b])
        self.assertEqual({e["id"] for e in r["errors"]}, {running, no_acc})
        self.assertEqual(self.get(b)["scheduled_at"], (at + timedelta(minutes=30)).isoformat(timespec="minutes"))
        self.assertEqual(self.get(no_acc)["status"], "draft")

    def test_run_now_and_ai_label_on_unsupported_app(self):
        a = self.post(account_id=self.lite, ai_label=0)
        fb = self.post(account_id=self.fb, ai_label=0)
        r = self.bulk([a, fb], when="now", ai_label=True)
        self.assertEqual(r["updated"], [a])
        self.assertIn("nhãn AI", r["errors"][0]["error"])
        self.assertEqual((self.get(a)["status"], self.get(a)["scheduled_at"], self.get(a)["ai_label"]), ("scheduled", None, 1))
        self.assertEqual(self.get(fb)["status"], "draft")

    def test_validation(self):
        with self.assertRaises(HTTPException):
            self.bulk([], visibility="public")
        with self.assertRaises(HTTPException):
            self.bulk([self.post()], when="schedule")
        r = self.bulk([self.post()], visibility="everyone")
        self.assertEqual(r["updated"], [])


if __name__ == "__main__":
    unittest.main()
