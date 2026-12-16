"""Bỏ bước kiểm tra tài khoản khi app chỉ đăng nhập một tài khoản (11/11/2026).

Trước đây mỗi bài đều mở hồ sơ đọc @username (Studio: avatar -> Cài đặt -> Sửa hồ sơ), mất ~15–45 s, kể cả khi app trên
máy chỉ có đúng một tài khoản. Giờ worker xem bảng accounts (lần đồng bộ gần nhất): app trên máy đó chỉ có đúng tài
khoản của bài thì PostJob.check_account = False, poster đăng thẳng. Có 2+ tài khoản thì vẫn kiểm tra / chuyển như cũ.

Chạy: .venv/bin/python -m unittest discover -s tests -t . -v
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

from gami import hub  # noqa: E402
from gami.app import db  # noqa: E402
from gami.app import worker as worker_mod  # noqa: E402
from gami.social import FacebookPoster, YouTubePoster  # noqa: E402
from gami.tiktok import LitePoster, PostJob, StudioPoster, TikTokPoster  # noqa: E402


class Stop(Exception):
    """Dừng run() ngay ở bước đẩy video: chỉ cần biết trước đó có kiểm tra tài khoản không."""


class DbCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="gami-acc-check-"))
        cls.patches = [mock.patch.object(db, "DB_PATH", cls.tmp / "gami.db"),
                       mock.patch.object(db, "MEDIA_DIR", cls.tmp / "media"),
                       mock.patch.object(db, "THUMB_DIR", cls.tmp / "thumbs")]
        for p in cls.patches:
            p.start()
        db.init()
        db.execute("INSERT INTO devices(serial, name) VALUES ('S1', 'Galaxy S20 Ultra'), ('S2', 'Fold3')")

    @classmethod
    def tearDownClass(cls):
        for p in cls.patches:
            p.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        db.execute("DELETE FROM posts")
        db.execute("DELETE FROM accounts")

    def account(self, platform, username, serial="S1", **kw):
        cols = {"device_serial": serial, "platform": platform, "username": username, "jitter_min": 0,
                "created_at": db.now(), **kw}
        return db.execute(f"INSERT INTO accounts({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                          *cols.values())


class NeedsCheckTest(DbCase):
    check = staticmethod(worker_mod.needs_account_check)

    def test_single_account_skips(self):
        self.account("lite", "kenhlite")
        self.assertFalse(self.check("S1", "lite", "kenhlite"))
        self.assertFalse(self.check("S1", "lite", "@KenhLite"))      # hoa thường, @ như channel_key

    def test_several_accounts_check(self):
        """Như TikTok trên S20 Ultra: kenhanngon, kenhcongnghe, kenh.phu."""
        for name in ("kenhanngon", "kenhcongnghe", "kenh.phu"):
            self.account("tiktok", name)
        self.assertTrue(self.check("S1", "tiktok", "kenhcongnghe"))

    def test_only_this_app_and_device_count(self):
        """Cùng app ở hồ sơ Island, app khác, máy khác không tính."""
        self.account("tiktok", "kenhtruyen")
        self.account("tiktok_island", "khac")
        self.account("lite", "khac2")
        self.account("tiktok", "khac3", serial="S2")
        self.assertFalse(self.check("S1", "tiktok", "kenhtruyen"))

    def test_gone_or_deleted_accounts_not_counted(self):
        self.account("studio", "kenhreview")
        self.account("studio", "cu", on_device=0)                 # lần đồng bộ trước không còn thấy
        self.account("studio", "da_xoa", deleted_at=db.now())
        self.assertFalse(self.check("S1", "studio", "kenhreview"))

    def test_unknown_still_checks(self):
        """Chưa đồng bộ, hay app chỉ có một tài khoản nhưng là tài khoản khác: vẫn kiểm tra (sẽ báo lỗi rõ)."""
        self.assertTrue(self.check("S1", "lite", "kenhlite"))
        self.account("lite", "khac")
        self.assertTrue(self.check("S1", "lite", "kenhlite"))


class WorkerPassesFlagTest(DbCase):
    def run_one(self, account_id):
        pid = db.execute("INSERT INTO posts(account_id, video_path, caption, action, status, run_at, created_at, "
                         "updated_at) VALUES (?, '/tmp/v.mp4', 'Thử #a', 'tiktok_draft', 'scheduled', ?, ?, ?)",
                         account_id, db.now(), db.now(), db.now())
        w = worker_mod.Worker()
        with mock.patch.object(worker_mod, "all_devices", return_value={"S1": {"state": "device"}}), \
                mock.patch.object(worker_mod.threading, "Thread") as thread:
            w.tick()
        run = next(c.kwargs["args"][0] for c in thread.call_args_list if c.kwargs["args"][0]["id"] == pid)
        jobs = []
        poster = mock.Mock(pressed_publish=False)
        poster.run.side_effect = lambda job: jobs.append(job) or SimpleNamespace(status="drafted", detail="",
                                                                                 screenshot="")

        @contextlib.contextmanager
        def video_for(p, serial, ios=False):
            yield Path("/tmp/v.mp4"), ""
        with mock.patch.object(worker_mod, "make_poster", return_value=poster), \
                mock.patch.object(worker_mod.proxies, "blocks_app", return_value=None), \
                mock.patch.object(worker_mod.proxies, "ensure"), \
                mock.patch.object(worker_mod.hub_stage, "video_for", video_for), \
                mock.patch.object(worker_mod.hub_stage, "after_run"):
            w.run_post(run)
        return jobs[0]

    def test_single_account_job_skips_check(self):
        job = self.run_one(self.account("lite", "kenhlite"))
        self.assertEqual(job.account, "kenhlite")
        self.assertFalse(job.check_account)

    def test_multi_account_job_checks(self):
        acc = self.account("tiktok", "kenhcongnghe")
        self.account("tiktok", "kenh.phu")
        self.assertTrue(self.run_one(acc).check_account)


class PosterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gami-acc-poster-"))
        for p in (mock.patch.object(TikTokPoster, "shell", return_value=""),
                  mock.patch.object(hub, "adb_device", return_value=None),
                  mock.patch("gami.tiktok.u2.connect", return_value=mock.MagicMock()),
                  mock.patch("gami.tiktok.human_pause"),
                  mock.patch("gami.tiktok.time.sleep")):
            p.start()
            self.addCleanup(p.stop)

    def run_until_push(self, cls, check, mode="draft"):
        p = cls("S1", debug_dir=self.tmp)
        with mock.patch.multiple(p, ensure_app=mock.DEFAULT, switch_account=mock.DEFAULT,
                                 push_video=mock.Mock(side_effect=Stop)) as m, self.assertRaises(Stop):
            p.run(PostJob(video=Path("a.mp4"), caption="Thử #a", mode=mode, account="kenhlite",
                          check_account=check))
        return m

    def test_android_apps_skip_when_single(self):
        for cls in (TikTokPoster, LitePoster, StudioPoster, FacebookPoster):
            with self.subTest(app=cls.__name__):
                m = self.run_until_push(cls, check=False)
                m["switch_account"].assert_not_called()
                m["ensure_app"].assert_not_called()

    def test_android_apps_still_check_when_several(self):
        for cls in (TikTokPoster, LitePoster, StudioPoster, FacebookPoster):
            with self.subTest(app=cls.__name__):
                self.run_until_push(cls, check=True)["switch_account"].assert_called_once_with("kenhlite")

    def test_youtube(self):
        m = self.run_until_push(YouTubePoster, check=False, mode="post")
        m["switch_account"].assert_not_called()
        m = self.run_until_push(YouTubePoster, check=True, mode="post")
        m["switch_account"].assert_called_once_with("kenhlite")

    def test_default_is_check(self):
        self.assertTrue(PostJob(video=Path("a.mp4"), caption="").check_account)


if __name__ == "__main__":
    unittest.main()
