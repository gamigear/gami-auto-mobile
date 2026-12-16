"""Một tài khoản TikTok đăng nhập trên nhiều máy: máy của tài khoản trong bài chưa kết nối thì bài chạy trên máy khác
đang kết nối có cùng kênh (gami/app/worker.py: channel_key, fits_app, Worker.pick_account)."""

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

from gami.app import db, hub_stage, server  # noqa: E402
from gami.app import worker as worker_mod  # noqa: E402

LONG = "Cảnh báo lừa đảo " * 12 + "#kenhreview"      # > 150 ký tự: TikTok Lite cắt bớt
SHORT = "Soi tin nhắn giả ngân hàng #kenhreview"


class TwinDeviceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="gami-twin-"))
        cls.patches = [mock.patch.object(db, "DB_PATH", cls.tmp / "gami.db"),
                       mock.patch.object(db, "MEDIA_DIR", cls.tmp / "media"),
                       mock.patch.object(db, "THUMB_DIR", cls.tmp / "thumbs")]
        for p in cls.patches:
            p.start()
        db.init()
        for serial, name in (("S1", "Galaxy S20 Ultra"), ("S2", "Fold3"), ("S3", "A52")):
            db.execute("INSERT INTO devices(serial, name) VALUES (?, ?)", serial, name)

    @classmethod
    def tearDownClass(cls):
        for p in cls.patches:
            p.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        db.execute("DELETE FROM posts")
        db.execute("DELETE FROM accounts")
        self.own = self.account("S1", "studio", "kenhreview")
        self.twin = self.account("S2", "studio", "@KenhReview")       # cùng kênh: khác hoa thường, có @
        self.w = worker_mod.Worker()
        self.connected = {"S1"}

    # ---------- dựng dữ liệu ----------
    def account(self, serial, platform, username, **kw):
        cols = {"device_serial": serial, "platform": platform, "username": username, "jitter_min": 0,
                "created_at": db.now(), **kw}
        return db.execute(f"INSERT INTO accounts({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                          *cols.values())

    def post(self, account_id, caption=SHORT, action="post", status="scheduled", scheduled=True, **kw):
        cols = {"account_id": account_id, "video_path": "/tmp/v.mp4", "caption": caption, "action": action,
                "status": status, "run_at": db.now(), "scheduled_at": db.now() if scheduled else None,
                "created_at": db.now(), "updated_at": db.now(), **kw}
        return db.execute(f"INSERT INTO posts({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                          *cols.values())

    def tick(self, keep=False):
        """Một vòng lịch; trả về {post_id: bài đưa cho _run} — các luồng không chạy thật, nên mặc định trả kênh
        ngay sau vòng (keep=True: giữ như bài vẫn đang chạy)."""
        devices = {s: {"state": "device"} for s in self.connected}
        with mock.patch.object(worker_mod, "all_devices", return_value=devices), \
                mock.patch.object(worker_mod.threading, "Thread") as thread:
            self.w.tick()
        if not keep:
            self.w.channels.clear()
        out = {}
        for call in thread.call_args_list:
            run, channel = call.kwargs["args"]
            out[run["id"]] = run
        return out

    # ---------- kênh ----------
    def test_channel_key_groups_tiktok_apps_only(self):
        ck = worker_mod.channel_key
        self.assertEqual(ck("studio", "kenhreview"), ck("lite", "@KenhReview "))
        self.assertEqual(ck("ios_tiktok", "KenhReview"), "tiktok:kenhreview")
        self.assertIsNone(ck("facebook", "kenhreview"))
        self.assertIsNone(ck("youtube_web", "kenhreview"))
        self.assertIsNone(ck("tiktok", " @ "))

    # ---------- chọn máy ----------
    def test_own_device_connected_runs_there(self):
        self.connected = {"S1", "S2"}
        pid = self.post(self.own)
        run = self.tick()[pid]
        self.assertEqual((run["device_serial"], run["platform"]), ("S1", "studio"))
        self.assertIsNone(run["run_account_id"])

    def test_own_device_offline_runs_on_twin(self):
        self.connected = {"S2"}
        pid = self.post(self.own)
        run = self.tick()[pid]
        self.assertEqual((run["device_serial"], run["platform"], run["run_account_id"], run["own_serial"]),
                         ("S2", "studio", self.twin, "S1"))
        self.assertEqual(run["account_id"], self.own)       # bài vẫn thuộc tài khoản người dùng chọn
        self.assertEqual(self.w.waiting, {})

    def test_no_device_connected_waits(self):
        self.connected = set()
        pid = self.post(self.own)
        self.assertEqual(self.tick(), {})
        self.assertEqual(self.w.waiting[pid], "thiết bị chưa kết nối")

    def test_twin_skipped_when_off_or_gone(self):
        self.connected = {"S2"}
        db.update("accounts", "id", self.twin, active=0)
        pid = self.post(self.own)
        self.assertEqual(self.tick(), {})
        db.update("accounts", "id", self.twin, active=1, on_device=0)     # lần đồng bộ gần nhất không thấy trên máy
        self.assertEqual(self.tick(), {})
        db.update("accounts", "id", self.twin, on_device=1, deleted_at=db.now())
        self.assertEqual(self.tick(), {})
        self.assertEqual(self.w.waiting[pid], "thiết bị chưa kết nối")

    def test_other_platform_family_never_grouped(self):
        fb = self.account("S1", "facebook", "kenhreview")
        self.account("S2", "facebook", "kenhreview")
        self.connected = {"S2"}
        pid = self.post(fb)
        self.assertEqual(self.tick(), {})
        self.assertEqual(self.w.waiting[pid], "thiết bị chưa kết nối")

    def test_lite_twin_runs_long_caption(self):
        # Máy của kênh chưa kết nối, máy online chỉ có kênh ở TikTok Lite: vẫn chạy, poster tự cắt caption cho vừa
        # ô mô tả (TikTokPoster.fit_caption) thay vì để bài chờ mãi (bài #244–247 @kenhcongnghe, 14/11/2026)
        db.execute("DELETE FROM accounts WHERE id = ?", self.twin)
        lite = self.account("S3", "lite", "kenhreview")
        self.connected = {"S3"}
        for caption in (LONG, SHORT):
            db.execute("DELETE FROM posts")
            pid = self.post(self.own, caption=caption)
            run = self.tick()[pid]
            self.assertEqual((run["device_serial"], run["platform"], run["run_account_id"]), ("S3", "lite", lite))
            self.assertEqual(run["caption"], caption)       # bài giữ caption đầy đủ, chỉ lúc đăng mới cắt
            self.assertEqual(self.w.waiting, {})

    def test_prefers_twin_keeping_full_caption(self):
        db.execute("DELETE FROM accounts WHERE id = ?", self.twin)
        lite = self.account("S3", "lite", "kenhreview")                  # id nhỏ hơn: không xét caption thì thắng
        full = self.account("S2", "tiktok", "kenhreview")                # khác app của bài nhưng không cắt caption
        self.connected = {"S2", "S3"}
        pid = self.post(self.own, caption=LONG)
        self.assertEqual(self.tick()[pid]["run_account_id"], full)
        short = self.post(self.own, caption=SHORT)
        db.execute("DELETE FROM posts WHERE id = ?", pid)
        self.assertEqual(self.tick()[short]["run_account_id"], lite)       # caption vừa Lite: xếp như cũ
        self.w.lock("S2").acquire()
        try:
            db.execute("DELETE FROM posts")
            pid = self.post(self.own, caption=LONG)
            self.assertEqual(self.tick()[pid]["run_account_id"], lite)     # máy giữ caption đang bận: lấy máy rảnh
        finally:
            self.w.lock("S2").release()
        self.assertTrue(worker_mod.cuts_caption({"platform": "studio", "caption": LONG}, "lite"))
        self.assertFalse(worker_mod.cuts_caption({"platform": "studio", "caption": SHORT}, "lite"))
        self.assertFalse(worker_mod.cuts_caption({"platform": "lite", "caption": LONG}, "lite_island"))

    def test_twin_without_sound_support_not_used_when_post_has_sound(self):
        db.execute("DELETE FROM accounts WHERE id = ?", self.twin)
        self.account("S3", "lite", "kenhreview")
        self.connected = {"S3"}
        pid = self.post(self.own, sound='{"title": "Nhạc nền", "author": "A", "tab": "favorites"}')
        self.assertEqual(self.tick(), {})
        self.assertIn("chưa chọn được nhạc", self.w.waiting[pid])

    def test_prefers_free_then_same_app_twin(self):
        lite = self.account("S3", "lite", "kenhreview")
        self.connected = {"S2", "S3"}
        pid = self.post(self.own)
        self.assertEqual(self.tick()[pid]["run_account_id"], self.twin)     # cùng app Studio
        self.w.lock("S2").acquire()
        try:
            self.assertEqual(self.tick()[pid]["run_account_id"], lite)      # S2 bận: lấy máy rảnh
            self.w.lock("S3").acquire()
            try:
                self.assertEqual(self.tick(), {})
                self.assertEqual(self.w.waiting[pid], "máy của kênh chưa kết nối, máy Fold3 có cùng kênh đang bận")
            finally:
                self.w.lock("S3").release()
        finally:
            self.w.lock("S2").release()

    def test_busy_own_device_still_waits_for_it(self):
        self.connected = {"S1", "S2"}
        pid = self.post(self.own)
        self.w.lock("S1").acquire()
        try:
            self.assertEqual(self.tick(), {})
            self.assertEqual(self.w.waiting[pid], "thiết bị đang bận")
        finally:
            self.w.lock("S1").release()

    # ---------- mỗi kênh một bài, giới hạn chung ----------
    def test_one_post_per_channel_at_a_time(self):
        self.connected = {"S1", "S2"}
        a = self.post(self.own)
        b = self.post(self.twin)
        started = self.tick(keep=True)
        self.assertEqual(list(started), [a])
        self.assertEqual(self.w.waiting[b], f"kênh đang chạy bài #{a}")
        self.assertEqual(self.tick(keep=True), {})      # vòng sau: bài a vẫn đang chạy
        with mock.patch.object(self.w, "run_post"):
            self.w._run(started[a], worker_mod.channel_key("studio", "kenhreview"))
        self.assertEqual(list(self.tick(keep=True)), [a])       # a xong (giả): kênh rảnh, lại chạy được
        self.assertEqual(self.w.waiting[b], f"kênh đang chạy bài #{a}")

    def test_daily_limit_counts_whole_channel(self):
        self.connected = {"S1"}
        db.update("accounts", "id", self.own, daily_limit=1)
        self.post(self.twin, status="posted", finished_at=db.now())        # đã đăng hôm nay từ máy kia
        pid = self.post(self.own)
        self.assertEqual(self.tick(), {})
        self.assertIn("đủ 1 bài hôm nay", self.w.waiting[pid])
        other = self.account("S1", "studio", "kenhkhac", daily_limit=1)
        self.assertIn(self.post(other), self.tick())     # kênh khác không bị tính

    def test_run_now_ignores_limit_but_not_channel_lock(self):
        self.connected = {"S2"}
        db.update("accounts", "id", self.own, daily_limit=0)
        pid = self.post(self.own, scheduled=False)
        self.assertEqual(self.tick()[pid]["device_serial"], "S2")

    # ---------- chạy bài ----------
    def run_post(self, run, status="posted"):
        poster = mock.Mock(pressed_publish=False)
        poster.run.return_value = SimpleNamespace(status=status, detail="Đã lưu nháp", screenshot="")

        @contextlib.contextmanager
        def video_for(p, serial, ios=False):
            yield Path("/tmp/v.mp4"), ""
        with mock.patch.object(worker_mod, "make_poster", return_value=poster) as make, \
                mock.patch.object(worker_mod.proxies, "blocks_app", return_value=None), \
                mock.patch.object(worker_mod.proxies, "ensure"), \
                mock.patch.object(worker_mod.hub_stage, "video_for", video_for), \
                mock.patch.object(worker_mod.hub_stage, "after_run"):
            self.w.run_post(run)
        return make, db.row("SELECT * FROM posts WHERE id = ?", run["id"])

    def test_run_on_twin_records_device(self):
        self.connected = {"S2"}
        pid = self.post(self.own, action="tiktok_draft")
        run = self.tick()[pid]
        make, p = self.run_post(run, status="drafted")
        make.assert_called_once_with("S2", "studio")
        self.assertEqual((p["status"], p["run_account_id"]), ("drafted", self.twin))
        self.assertTrue(p["result_detail"].startswith(
            "Chạy trên Fold3 (TikTok Studio) vì máy của kênh (Galaxy S20 Ultra) chưa kết nối — nháp nằm trên máy đó"),
            p["result_detail"])
        listed = next(x for x in server.list_posts() if x["id"] == pid)
        self.assertEqual((listed["device_serial"], listed["run_serial"], listed["run_platform"]), ("S1", "S2", "studio"))
        # lần sau máy của kênh kết nối lại: chạy trên máy đó, bỏ ghi chú máy khác
        db.update_post(pid, status="scheduled")
        self.connected = {"S1", "S2"}
        run = self.tick()[pid]
        make, p = self.run_post(run)
        make.assert_called_once_with("S1", "studio")
        self.assertIsNone(p["run_account_id"])
        self.assertFalse(p["result_detail"].startswith("Chạy trên"))

    def test_hub_busy_follows_run_device(self):
        db.execute("UPDATE devices SET hub = CASE serial WHEN 'S2' THEN 'hub1' ELSE '' END")
        pid = self.post(self.own, status="running")
        self.assertFalse(hub_stage.hub_busy("hub1"))
        db.update_post(pid, run_account_id=self.twin)
        self.assertTrue(hub_stage.hub_busy("hub1"))

    def test_migration_adds_column(self):
        cols = {r["name"] for r in db.rows("PRAGMA table_info(posts)")}
        self.assertIn("run_account_id", cols)


class ChannelThreadTest(unittest.TestCase):
    """_run luôn trả kênh, kể cả khi run_post lỗi."""

    def test_channel_released_on_error(self):
        w = worker_mod.Worker()
        w.channels["tiktok:x"] = 7
        with mock.patch.object(w, "run_post", side_effect=RuntimeError("boom")), self.assertRaises(RuntimeError):
            w._run({"id": 7}, "tiktok:x")
        self.assertEqual(w.channels, {})
        w.channels["tiktok:x"] = 8          # bài khác của kênh đã giành chỗ: không xoá nhầm
        with mock.patch.object(w, "run_post"):
            w._run({"id": 7}, "tiktok:x")
        self.assertEqual(w.channels, {"tiktok:x": 8})


if __name__ == "__main__":
    unittest.main()
