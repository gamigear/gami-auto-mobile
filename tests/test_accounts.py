"""Kiểm thử tài khoản: xoá khỏi Gami (DELETE /api/accounts/{id}), ghi chú (PATCH notes).

Chạy: .venv/bin/python -m unittest discover -s tests -t . -v
DB tạm riêng cho file này, không chạy worker, không đụng máy.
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

from gami.app import db  # noqa: E402
from gami.app import server  # noqa: E402


class AccountsCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="gami-acc-test-"))
        cls.patches = [mock.patch.object(db, "DB_PATH", cls.tmp / "gami.db"),
                       mock.patch.object(db, "MEDIA_DIR", cls.tmp / "media"),
                       mock.patch.object(db, "THUMB_DIR", cls.tmp / "thumbs")]
        for p in cls.patches:
            p.start()
        db.init()
        db.execute("INSERT INTO devices(serial) VALUES ('S1')")
        cls.acc = db.execute("INSERT INTO accounts(device_serial, platform, username, jitter_min, created_at) "
                             "VALUES ('S1', 'lite', 'kenh1', 0, ?)", db.now())
        cls.other = db.execute("INSERT INTO accounts(device_serial, platform, username, jitter_min, created_at) "
                               "VALUES ('S1', 'tiktok', 'kenh2', 0, ?)", db.now())

    @classmethod
    def tearDownClass(cls):
        for p in cls.patches:
            p.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        for t in ("posts", "link_jobs", "view_jobs"):
            db.execute(f"DELETE FROM {t}")
        db.execute("UPDATE accounts SET deleted_at = NULL, on_device = 1, notes = '', label = ''")

    def post(self, status, account_id=None, at=None):
        return db.execute(
            "INSERT INTO posts(account_id, video_path, video_name, status, scheduled_at, run_at, created_at, updated_at) "
            "VALUES (?, '/tmp/v.mp4', 'v.mp4', ?, ?, ?, ?, ?)",
            account_id or self.acc, status, at, at, db.now(), db.now())

    def job(self, status):
        return db.execute("INSERT INTO link_jobs(url, status, account_id, created_at, updated_at) "
                          "VALUES ('https://v.douyin.com/x/', ?, ?, ?, ?)", status, self.acc, db.now(), db.now())

    def get(self, table, rid):
        return db.row(f"SELECT * FROM {table} WHERE id = ?", rid)


class DeleteAccountTest(AccountsCase):
    def test_hides_account_keeps_history_and_frees_unfinished_posts(self):
        done, drafted = self.post("verified"), self.post("drafted")
        draft, sched, failed = self.post("draft"), self.post("scheduled", at="2026-11-03T09:00:00"), self.post("failed")
        other = self.post("scheduled", self.other, at="2026-11-03T09:00:00")
        open_job, done_job = self.job("processing"), self.job("done")

        self.assertEqual(server.delete_account(self.acc), {"ok": True, "moved": 3, "kept": 2, "jobs": 1})

        self.assertNotIn(self.acc, [a["id"] for a in server.list_accounts()])
        gone = {a["id"]: a for a in server.list_accounts(deleted=True)}[self.acc]
        self.assertTrue(gone["deleted_at"])
        # bài đã chạy: giữ tài khoản cũ (lịch sử); bài chưa chạy: thành nháp/lỗi chưa chọn tài khoản
        self.assertEqual([self.get("posts", i)["account_id"] for i in (done, drafted)], [self.acc, self.acc])
        s = self.get("posts", sched)
        self.assertEqual((s["status"], s["account_id"], s["run_at"], s["scheduled_at"]), ("draft", None, None, None))
        self.assertEqual((self.get("posts", draft)["account_id"], self.get("posts", failed)["status"]), (None, "failed"))
        self.assertEqual(self.get("posts", other)["account_id"], self.other)          # kênh khác không đụng
        self.assertEqual(self.get("link_jobs", open_job)["account_id"], None)
        self.assertEqual(self.get("link_jobs", done_job)["account_id"], self.acc)

        with self.assertRaises(HTTPException) as cm:                 # không tạo / gán bài mới cho tài khoản đã xoá
            server._account(self.acc)
        self.assertIn("đã bị xoá", cm.exception.detail)
        self.assertIsNone(self.get("posts", server.duplicate_post(done)["id"])["account_id"])
        with self.assertRaises(HTTPException) as cm:
            server.delete_account(self.acc)
        self.assertEqual(cm.exception.status_code, 404)

    def test_refuses_while_running(self):
        running = self.post("running")
        with self.assertRaises(HTTPException) as cm:
            server.delete_account(self.acc)
        self.assertEqual(cm.exception.status_code, 409)
        db.update_post(running, status="verified")
        db.execute("INSERT INTO view_jobs(account_id, kind, status, created_at) VALUES (?, 'scan', 'running', ?)",
                   self.acc, db.now())
        with self.assertRaises(HTTPException) as cm:
            server.delete_account(self.acc)
        self.assertEqual(cm.exception.status_code, 409)
        self.assertIsNone(self.get("accounts", self.acc)["deleted_at"])
        self.assertEqual(self.get("posts", running)["account_id"], self.acc)

    def test_sync_brings_back_account_still_on_device(self):
        server.delete_account(self.acc)
        found = {"lite": {"accounts": ["kenh1"], "current": "kenh1"}}
        with mock.patch.object(server.worker, "device_op", return_value=found):
            server.sync_accounts("S1")
        self.assertIn(self.acc, [a["id"] for a in server.list_accounts()])
        self.assertIsNone(self.get("accounts", self.acc)["deleted_at"])


class AccountNotesTest(AccountsCase):
    """Ghi chú nhiều dòng của tài khoản (trang Tài khoản)."""

    def test_saves_trimmed_multiline_notes(self):
        notes = "  Nguồn clone: https://www.douyin.com/user/MS4wLjABAAAA   \n\nChưa chuyển:\nhttps://v.douyin.com/abc/  \n\n"
        server.patch_account(self.acc, server.AccountPatch(notes=notes))
        a = {x["id"]: x for x in server.list_accounts()}[self.acc]
        self.assertEqual(a["notes"], "Nguồn clone: https://www.douyin.com/user/MS4wLjABAAAA\n\nChưa chuyển:\n"
                                     "https://v.douyin.com/abc/")
        server.patch_account(self.acc, server.AccountPatch(label="kênh review"))       # sửa ô khác: giữ ghi chú
        self.assertIn("Chưa chuyển", self.get("accounts", self.acc)["notes"])
        server.patch_account(self.acc, server.AccountPatch(notes=""))
        self.assertEqual(self.get("accounts", self.acc)["notes"], "")

    def test_channel_hashtags_at_most_tiktok_limit(self):
        server.patch_account(self.acc, server.AccountPatch(hashtags="a, #b c #d"))
        self.assertEqual(self.get("accounts", self.acc)["hashtags"], "#a #b #c #d")
        with self.assertRaises(HTTPException) as cm:            # TikTok không đăng bài quá 4 hashtag
            server.patch_account(self.acc, server.AccountPatch(hashtags="#a #b #c #d #e"))
        self.assertEqual(cm.exception.status_code, 400)
        self.assertIn("tối đa 4", cm.exception.detail)
        self.assertEqual(self.get("accounts", self.acc)["hashtags"], "#a #b #c #d")

    def test_rejects_huge_notes(self):
        with self.assertRaises(HTTPException) as cm:
            server.patch_account(self.acc, server.AccountPatch(notes="x" * (server.NOTES_MAX + 1)))
        self.assertEqual(cm.exception.status_code, 400)
        self.assertEqual(self.get("accounts", self.acc)["notes"], "")


if __name__ == "__main__":
    unittest.main()
