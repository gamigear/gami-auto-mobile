"""Kiểm thử theo dõi kênh (gami/app/follows.py): chọn video mới sau mốc lần quét trước, lịch quét hằng ngày, không kéo
trùng (kể cả video đã làm tay qua "Từ link", kể cả sau khi xoá kênh), mỗi lần chỉ đưa 1 video sang "Từ link" (video lồng
tiếng chỉ khi Krillin rảnh), bài luôn là nháp, kênh lỗi không kéo theo kênh khác.

Chạy: .venv/bin/python -m unittest discover -s tests -t . -v
Kênh Xiaohongshu (rednote) đi cùng luồng: mã xhs:<mã bài>, hồ sơ đăng nhập / khoá hồ sơ riêng, không chặn kênh Douyin.

Không mở Chrome / mạng / Krillin: douyin_user.scan, xhs_user.scan, login_status, krillin.queue giả; DB tạm riêng cho file này.
"""

import json
import os
import shutil
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

os.environ.setdefault("GAMI_DATA_DIR", tempfile.mkdtemp(prefix="gami-test-"))
os.environ.setdefault("GAMI_NO_WORKER", "1")

from fastapi import HTTPException  # noqa: E402

from gami import douyin_user as du  # noqa: E402
from gami import xhs_user as xu  # noqa: E402
from gami.app import db  # noqa: E402
from gami.app import douyin_users as dus  # noqa: E402
from gami.app import follows as fw  # noqa: E402
from gami.app import krillin_jobs as kj  # noqa: E402
from gami.app import xhs_users as xus  # noqa: E402
from gami.douyin_user import DouyinError, NeedLogin  # noqa: E402
from tests.test_douyin_user import SEC, T0, FakeCDP, aid, aweme, page, vid  # noqa: E402
from tests.test_xhs_user import UID, api_note, nid  # noqa: E402

USER_URL = f"https://www.douyin.com/user/{SEC}"
SEC2 = "MS4wLjABAAAAsecond_user_sec_uid_for_follow_tests_0123456789"
USER2_URL = f"https://www.douyin.com/user/{SEC2}"
XHS_URL = f"https://www.xiaohongshu.com/user/profile/{UID}?xsec_token=UTOK&xsec_source=pc_note"


def note(i: int, age: int = 0, **kw) -> dict:
    """Bài XHS thứ i như xhs_user.scan trả về."""
    return xu.parse_note(api_note(i, age, **kw))


def row(f: dict | None = None, **kw) -> dict:
    """Kênh theo dõi giả cho các hàm thuần (plan / due / next_scan)."""
    base = {"enabled": 1, "scan_at": "06:00", "next_try_at": None, "last_scan_at": None, "since_time": 0, "backfill": 5,
            "max_videos": 5}
    return {**base, **(f or {}), **kw}


class PlanTest(unittest.TestCase):
    def test_first_scan_takes_backfill_newest(self):
        vids = [vid(1, 5), vid(2, 1), vid(3, 2), vid(4, 3), vid(5, 0, images=True)]
        take, skip = fw.plan(row(backfill=2), vids, set(), {aid(2): {"id": 9, "status": "done"}})
        self.assertEqual([v["id"] for v in take], [aid(3), aid(4)])     # mới nhất chưa làm, bỏ bài ảnh / video đã làm
        self.assertEqual(skip, [])                                       # lần đầu không ghi video cũ còn lại

    def test_first_scan_zero_only_marks(self):
        take, skip = fw.plan(row(backfill=0), [vid(1), vid(2, 1)], set(), {})
        self.assertEqual((take, skip), ([], []))

    def test_later_scan_only_after_mark(self):
        since = T0 - 10 * 3600
        vids = [vid(i, i) for i in range(1, 13)]                         # vid(i) đăng trước T0 i giờ
        jobs = {aid(2): {"id": 7, "status": "processing"}, aid(3): {"id": 8, "status": "failed"}}
        take, skip = fw.plan(row(since_time=since, max_videos=3), vids, {aid(4)}, jobs)
        self.assertEqual([v["id"] for v in take], [aid(1), aid(3), aid(5)])   # việc lỗi cũ thì làm lại được
        self.assertEqual([(v["id"], r, j) for v, r, j in skip],
                         [(aid(2), "taken", 7), (aid(6), "limit", None), (aid(7), "limit", None), (aid(8), "limit", None),
                          (aid(9), "limit", None)])                      # 10, 11, 12 giờ: không sau mốc; 4: đã thấy


class ScheduleTest(unittest.TestCase):
    NOW = datetime(2026, 11, 3, 9, 0)

    def test_due(self):
        self.assertTrue(fw.due(row(), self.NOW))                                         # chưa quét lần nào
        self.assertFalse(fw.due(row(enabled=0), self.NOW))
        self.assertFalse(fw.due(row(last_scan_at="2026-11-03T06:00:05"), self.NOW))      # đã quét sau 06:00 hôm nay
        self.assertTrue(fw.due(row(last_scan_at="2026-11-02T23:00:00"), self.NOW))       # quét hôm qua, đã qua 06:00
        self.assertFalse(fw.due(row(last_scan_at="2026-11-02T23:00:00", scan_at="10:30"), self.NOW))  # chưa tới 10:30
        self.assertTrue(fw.due(row(last_scan_at="2026-11-03T08:00:00", next_try_at="2026-11-03T08:59:00"), self.NOW))
        self.assertFalse(fw.due(row(last_scan_at="2026-11-03T08:00:00", next_try_at="2026-11-03T10:00:00"), self.NOW))

    def test_next_scan(self):
        self.assertEqual(fw.next_scan(row(last_scan_at="2026-11-03T06:00:05"), self.NOW), "2026-11-04T06:00:00")
        self.assertEqual(fw.next_scan(row(last_scan_at="2026-11-02T23:00:00", scan_at="21:15"), self.NOW), "2026-11-03T21:15:00")
        self.assertEqual(fw.next_scan(row(last_scan_at="2026-11-03T08:00:00", next_try_at="2026-11-03T10:00:00"), self.NOW),
                         "2026-11-03T10:00:00")
        self.assertIsNone(fw.next_scan(row(enabled=0), self.NOW))

    def test_norm_at(self):
        self.assertEqual(fw.norm_at("7:05"), "07:05")
        for bad in ("24:00", "7h", "", "06:60"):
            with self.assertRaises(HTTPException):
                fw.norm_at(bad)

    def test_is_xhs(self):
        for u in ("https://www.xiaohongshu.com/user/profile/5f1", "http://xhslink.com/a/AbC", "www.rednote.com/user/profile/1"):
            self.assertTrue(fw.is_xhs(u), u)
        self.assertFalse(fw.is_xhs(USER_URL))


class SinceScanTest(unittest.TestCase):
    """douyin_user.scan(since=…): đọc tới khi gặp video cũ hơn mốc, không dừng ở `want`."""

    def run_scan(self, cdp, want, since):
        return du._scan(cdp, Path("/nonexistent"), SEC, want, set(), None, threading.Event(), 5, since)

    def test_reads_until_mark(self):
        pages = [page([aweme(i, i) for i in range(k * 18, k * 18 + 18)], True) for k in range(4)]
        cdp = FakeCDP(pages)
        r = self.run_scan(cdp, want=2, since=T0 - 25 * 3600)             # video 0..25 giờ: mới; trang 2 có video cũ hơn
        self.assertEqual((r["end"], len(r["videos"])), ("since", 36))
        self.assertEqual(len(cdp.pages), 2)

    def test_pinned_old_video_does_not_stop(self):
        cdp = FakeCDP([page([aweme(1, 900, pinned=True), aweme(2, 1)], True), page([aweme(3, 2), aweme(4, 50)], True),
                       page([aweme(5, 60)], False)])
        r = self.run_scan(cdp, want=1, since=T0 - 10 * 3600)
        self.assertEqual((r["end"], len(r["videos"])), ("since", 4))

    def test_without_since_stops_at_want(self):
        cdp = FakeCDP([page([aweme(i, i) for i in range(18)], True), page([aweme(18, 18)], False)])
        r = self.run_scan(cdp, want=2, since=0)
        self.assertEqual((r["end"], len(r["videos"])), ("want", 18))


class FakeScan:
    """douyin_user.scan giả: trả video theo sec_uid; ghi lại tham số mỗi lần gọi."""

    def __init__(self):
        self.videos: dict[str, list[dict]] = {}
        self.errors: dict[str, Exception] = {}
        self.calls: list[dict] = []

    def __call__(self, profile, sec, want, done, progress=None, stop=None, timeout=0, since=0, token=None):
        self.calls.append({"sec": sec, "want": want, "done": set(done), "since": since, "token": token})
        if sec in self.errors:
            raise self.errors[sec]
        if progress:
            progress({"scanned": 1, "fresh": 1})
        if sec == UID:
            user = {"nickname": "作者乙", "note_count": 120, "avatar": "https://sns-avatar-qc.rednotecdn.com/a.jpg"}
        else:
            user = {"nickname": "作者甲" if sec == SEC else "第二", "aweme_count": 69, "avatar": "https://p3.douyinpic.com/a.jpeg"}
        return {"user": user, "videos": list(self.videos.get(sec, [])), "has_more": False, "end": "all"}


class ScannerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="gami-follow-test-"))
        cls.patches = [mock.patch.object(db, "DB_PATH", cls.tmp / "gami.db"),
                       mock.patch.object(db, "MEDIA_DIR", cls.tmp / "media"),
                       mock.patch.object(db, "THUMB_DIR", cls.tmp / "thumbs"),
                       mock.patch.object(dus, "PROFILE", cls.tmp / "douyin-chrome"),
                       mock.patch.object(xus, "PROFILE", cls.tmp / "xhs-chrome"),
                       mock.patch.object(kj, "_resolve", side_effect=AssertionError("không mở mạng trong test")),
                       mock.patch.object(kj.poller, "wake")]
        for p in cls.patches:
            p.start()
        db.init()
        db.execute("INSERT INTO devices(serial) VALUES ('S1')")
        cls.acc = db.execute("INSERT INTO accounts(device_serial, platform, username, hashtags, created_at) "
                             "VALUES ('S1', 'lite', 'kenh1', '#douyin', ?)", db.now())
        cls.fb = db.execute("INSERT INTO accounts(device_serial, platform, username, created_at) "
                            "VALUES ('S1', 'facebook', 'trang', ?)", db.now())

    @classmethod
    def tearDownClass(cls):
        for p in cls.patches:
            p.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        for t in ("follow_videos", "follows", "link_jobs"):
            db.execute(f"DELETE FROM {t}")
        self.scan = FakeScan()
        self.logged_in = self.xhs_logged_in = True
        self.queue = {"counts": {"running": 0, "pending": 0}}
        for p in (mock.patch.object(fw.douyin_user, "scan", side_effect=self.scan),
                  mock.patch.object(fw.douyin_user, "login_status", side_effect=lambda _p: {"logged_in": self.logged_in}),
                  mock.patch.object(fw.xhs_user, "scan", side_effect=self.scan),
                  mock.patch.object(fw.xhs_user, "login_status", side_effect=lambda _p: {"logged_in": self.xhs_logged_in}),
                  mock.patch.object(fw.krillin, "queue", side_effect=lambda: self.queue)):
            p.start()
            self.addCleanup(p.stop)
        self.s = fw.Scanner()
        p = mock.patch.object(fw, "scanner", self.s)        # API (Quét ngay, danh sách) dùng luồng quét của test
        p.start()
        self.addCleanup(p.stop)

    # ---- tiện ích
    def add(self, url=USER_URL, **kw):
        return fw.add_follow(fw.FollowIn(url=url, **kw))

    def f(self, fid):
        return db.row("SELECT * FROM follows WHERE id = ?", fid)

    def vids(self, fid):
        return {r["video_key"].split(":", 1)[1]: r for r in db.rows("SELECT * FROM follow_videos WHERE follow_id = ?", fid)}

    def jobs(self):
        return db.rows("SELECT * FROM link_jobs ORDER BY id")

    def finish_jobs(self, status="done"):
        db.execute(f"UPDATE link_jobs SET status = ? WHERE status IN {kj.ACTIVE}", status)

    def manual_job(self, i, status="done"):
        return db.execute("INSERT INTO link_jobs(url, source_key, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                          f"https://www.douyin.com/video/{aid(i)}", f"douyin:{aid(i)}", status, db.now(), db.now())

    def later(self, fid, *videos):
        """Lần quét theo lịch sau: video mới (đăng sau mốc) + vài video cũ đã thấy."""
        self.scan.videos[SEC] = list(videos)
        db.execute("UPDATE follows SET next_try_at = ? WHERE id = ?", db.now(), fid)
        self.s.tick()

    # ---- thêm kênh
    def test_add_validation(self):
        with self.assertRaises(HTTPException) as e:                     # link bài XHS, không phải trang user
            self.add(f"https://www.xiaohongshu.com/explore/{nid(1)}?xsec_token=T")
        self.assertEqual(e.exception.status_code, 400)
        with self.assertRaises(HTTPException) as e:
            self.add(f"https://www.douyin.com/video/{aid(1)}")
        self.assertEqual(e.exception.status_code, 400)                  # link video, không phải trang user
        for bad in ({"account_id": self.fb}, {"account_id": 9999}, {"scan_at": "25:00"}, {"max_videos": 0},
                    {"max_videos": 31}, {"frame": "x"}, {"backfill": -1}):
            with self.assertRaises(HTTPException, msg=bad) as e:
                self.add(**bad)
            self.assertEqual(e.exception.status_code, 400, bad)
        f = self.add(f"复制打开抖音，看看【作者甲的作品】 {USER_URL}?from_tab_name=main ", account_id=self.acc, scan_at="7:30")
        self.assertEqual((f["user_key"], f["scan_at"], f["account"]["id"], f["dub"]), (SEC, "07:30", self.acc, 0))
        self.assertTrue(f["next_try_at"])                                # quét luôn lần đầu
        with self.assertRaises(HTTPException) as e:
            self.add(USER_URL + "?vid=1")
        self.assertEqual(e.exception.status_code, 409)

    # ---- quét + đưa sang Từ link
    def test_first_scan_then_feed_one_at_a_time(self):
        fid = self.add(account_id=self.acc, backfill=2, visibility="friends", frame="crop")["id"]
        self.scan.videos[SEC] = [vid(1, 1), vid(2, 2), vid(3, 3), vid(4, 4, images=True)]
        self.s.tick()
        f = self.f(fid)
        self.assertEqual((f["last_status"], f["nickname"], f["last_new"], f["last_seen"]), ("ok", "作者甲", 2, 4))
        self.assertEqual(f["since_time"], T0 - 3600)
        self.assertIsNone(f["next_try_at"])
        self.assertEqual(self.scan.calls[0]["since"], 0)
        self.assertEqual(self.scan.calls[0]["want"], 2)
        v = self.vids(fid)
        self.assertEqual(set(v), {aid(1), aid(2)})                       # video 3 cũ, bài ảnh 4: không ghi
        # tick() đã đưa video cũ hơn (2) sang Từ link; video 1 chờ tới khi việc trước xong
        jobs = self.jobs()
        self.assertEqual(len(jobs), 1)
        j = jobs[0]
        self.assertEqual((j["source_key"], j["account_id"], j["visibility"], j["action"], j["post_when"], j["scheduled_at"]),
                         (f"douyin:{aid(2)}", self.acc, "friends", "post", "draft", None))
        self.assertEqual(j["source_caption"], "video 2 #tag")
        self.assertEqual(json.loads(j["options"]), {"dub": False, "frame": "crop", "user": "作者甲", "follow": fid})
        self.assertEqual((v[aid(2)]["status"], v[aid(2)]["link_job_id"], v[aid(1)]["status"]), ("job", j["id"], "queued"))
        self.assertIsNone(self.s.feed())
        self.finish_jobs()
        self.assertIsNotNone(self.s.feed())
        self.assertEqual([j["source_key"] for j in self.jobs()], [f"douyin:{aid(2)}", f"douyin:{aid(1)}"])
        self.assertTrue(kj.poller.wake.called)

    def test_later_scan_new_videos_only_no_duplicates(self):
        fid = self.add(backfill=0)["id"]
        self.scan.videos[SEC] = [vid(5, 5), vid(6, 6)]
        self.s.tick()
        self.assertEqual((self.vids(fid), self.jobs()), ({}, []))        # lần đầu = 0: chỉ ghi mốc
        mark = self.f(fid)["since_time"]
        self.manual_job(3)                                               # video 3 đã dán tay vào Từ link
        self.later(fid, vid(1, 1), vid(2, 2), vid(3, 3), vid(4, 4), vid(5, 5))
        self.assertEqual(self.scan.calls[-1]["since"], mark)
        self.assertIn(aid(3), self.scan.calls[-1]["done"])
        v = self.vids(fid)
        self.assertEqual({k: (r["status"], r["reason"]) for k, r in v.items()},
                         {aid(1): ("queued", ""), aid(2): ("queued", ""), aid(3): ("skipped", "taken"), aid(4): ("job", "")})
        # quét lại thấy cùng video: không ghi / không tạo việc lần 2
        self.finish_jobs()
        self.s.feed()
        self.finish_jobs()
        self.s.feed()
        self.later(fid, vid(1, 1), vid(2, 2), vid(3, 3), vid(4, 4))
        self.assertEqual(len(self.vids(fid)), 4)
        keys = [j["source_key"] for j in self.jobs()]
        self.assertEqual(sorted(keys), sorted({*keys}))
        self.assertEqual(len(keys), 4)                                   # 3 việc theo dõi + 1 việc dán tay

    def test_limit_then_pull_and_drop(self):
        fid = self.add(backfill=0, max_videos=2)["id"]
        self.scan.videos[SEC] = [vid(9, 9)]
        self.s.tick()
        self.later(fid, vid(1, 1), vid(2, 2), vid(3, 3), vid(4, 4))
        v = self.vids(fid)
        self.assertEqual({k: (r["status"], r["reason"]) for k, r in v.items()},
                         {aid(1): ("queued", ""), aid(2): ("job", ""), aid(3): ("skipped", "limit"), aid(4): ("skipped", "limit")})
        with self.assertRaises(HTTPException):
            fw.follow_video_action(fid, v[aid(2)]["id"], "pull")        # đã có việc
        fw.follow_video_action(fid, v[aid(3)]["id"], "pull")
        fw.follow_video_action(fid, v[aid(1)]["id"], "drop")
        v = self.vids(fid)
        self.assertEqual((v[aid(1)]["status"], v[aid(3)]["status"]), ("canceled", "queued"))
        self.finish_jobs()
        self.manual_job(3, "processing")                                 # người dùng dán tay video 3 trong lúc chờ
        self.assertIsNone(self.s.feed())
        self.assertEqual((self.vids(fid)[aid(3)]["status"], self.vids(fid)[aid(3)]["reason"]), ("skipped", "taken"))
        self.assertEqual(sum(j["source_key"] == f"douyin:{aid(3)}" for j in self.jobs()), 1)

    def test_dub_waits_for_idle_krillin(self):
        fid = self.add(backfill=1, dub=True, style="story")["id"]
        self.queue = {"counts": {"running": 1, "pending": 0}}           # Krillin đang làm việc của nơi khác
        self.scan.videos[SEC] = [vid(1, 1)]
        self.s.tick()
        self.assertEqual((self.jobs(), self.vids(fid)[aid(1)]["status"]), ([], "queued"))
        self.queue = {"counts": {"running": 0, "pending": 0}}
        with mock.patch.object(fw.krillin, "queue", side_effect=fw.KrillinError("down")):
            self.assertIsNone(self.s.feed())                             # Krillin không kết nối được: video lồng tiếng chờ
        jid = self.s.feed()
        o = json.loads(db.row("SELECT options FROM link_jobs WHERE id = ?", jid)["options"])
        self.assertEqual((o["dub"], o["style"], o["quality"], o["auto_low_source"]), (True, "story", "high", True))

    def test_waits_for_manual_jobs(self):
        fid = self.add(backfill=2)["id"]
        self.manual_job(8, "finishing")                                  # việc dán tay đang chuyển khung
        self.scan.videos[SEC] = [vid(1, 1), vid(2, 2)]
        self.s.tick()
        self.assertEqual(len(self.jobs()), 1)                            # chỉ việc dán tay
        self.assertEqual({r["status"] for r in self.vids(fid).values()}, {"queued"})
        self.finish_jobs()
        self.queue = {"counts": {"running": 0, "pending": 2}}           # Krillin còn hàng chờ (dán trên dashboard)
        self.assertIsNone(self.s.feed())
        self.queue = {"counts": {"running": 0, "pending": 0}}
        with mock.patch.object(fw.krillin, "queue", side_effect=fw.KrillinError("down")):
            self.assertIsNotNone(self.s.feed())                          # không lồng tiếng: Krillin tắt vẫn đi

    def test_errors_isolated_and_retry(self):
        bad = self.add()["id"]
        good = self.add(USER2_URL)["id"]
        self.scan.errors[SEC] = DouyinError("Douyin bắt xác minh captcha")
        self.scan.videos[SEC2] = [vid(1, 1)]
        self.s.tick()
        b, g = self.f(bad), self.f(good)
        self.assertEqual((b["last_status"], b["fails"], b["last_error"]), ("error", 1, "Douyin bắt xác minh captcha"))
        self.assertGreater(b["next_try_at"], db.now())
        self.assertEqual((g["last_status"], g["last_new"]), ("ok", 1))
        self.assertEqual(len(self.jobs()), 1)
        # lỗi lạ (không phải DouyinError) cũng chỉ ghi vào kênh đó
        self.scan.errors[SEC] = RuntimeError("boom")
        db.execute("UPDATE follows SET next_try_at = ? WHERE id = ?", db.now(), bad)
        with self.assertLogs("gami.follows", "ERROR"):
            self.s.tick()
        self.assertEqual((self.f(bad)["fails"], self.f(bad)["last_error"]), (2, "RuntimeError: boom"))
        db.execute("UPDATE follows SET next_try_at = ? WHERE id = ?", db.now(), bad)
        with self.assertLogs("gami.follows", "ERROR"):
            self.s.tick()
        self.assertEqual(self.f(bad)["fails"], 3)
        self.assertIsNone(self.f(bad)["next_try_at"])                    # thôi thử lại trong ngày
        self.assertFalse(dus._busy.locked())
        # Quét ngay: đếm lại từ đầu
        del self.scan.errors[SEC]
        fw.scan_now(bad)
        self.s.tick()
        self.assertEqual((self.f(bad)["last_status"], self.f(bad)["fails"]), ("ok", 0))

    def test_need_login_rescans_after_login(self):
        fid = self.add()["id"]
        self.logged_in = False
        self.s.tick()
        f = self.f(fid)
        self.assertEqual((f["last_status"], f["next_try_at"]), ("need_login", None))
        self.assertEqual(self.scan.calls, [])
        self.s.tick()
        self.assertEqual(self.scan.calls, [])                            # chưa đăng nhập: không quét lại
        self.logged_in = True
        self.s.tick()
        self.assertEqual((self.f(fid)["last_status"], len(self.scan.calls)), ("ok", 1))
        self.scan.errors[SEC] = NeedLogin("Douyin trả danh sách rỗng — cookie hết hạn?")
        fw.scan_now(fid)
        self.s.tick()
        self.assertEqual(self.f(fid)["last_status"], "need_login")

    def test_busy_profile_waits(self):
        fid = self.add()["id"]
        with dus._busy:
            self.s.tick()
            self.assertEqual(self.scan.calls, [])
            self.assertTrue(self.s.waiting)
            self.assertEqual(fw.list_follows()["scanner"]["waiting"], self.s.waiting)
        self.s.tick()
        self.assertEqual((len(self.scan.calls), self.s.waiting, self.f(fid)["last_status"]), (1, "", "ok"))

    # ---- Xiaohongshu (rednote)
    def test_xhs_add_scan_feed_no_duplicates(self):
        f = self.add(f"小红书 看看【作者乙的个人主页】 {XHS_URL} 复制此链接", account_id=self.acc, backfill=2)
        self.assertEqual((f["platform"], f["user_key"]), ("xhs", UID))
        with self.assertRaises(HTTPException) as e:                     # cùng user, link rednote.com
            self.add(f"https://www.rednote.com/user/profile/{UID}")
        self.assertEqual(e.exception.status_code, 409)
        fid = f["id"]
        self.scan.videos[UID] = [note(1, 1), note(2, 2), note(3, 3), note(4, 0, images=True)]
        self.s.tick()
        f = self.f(fid)
        self.assertEqual((f["last_status"], f["nickname"], f["video_count"], f["last_new"]), ("ok", "作者乙", 120, 2))
        self.assertEqual(f["since_time"], T0)                            # bài ảnh mới nhất cũng tính mốc
        self.assertEqual((self.scan.calls[0]["sec"], self.scan.calls[0]["token"]), (UID, "UTOK"))
        self.assertEqual(set(self.vids(fid)), {nid(1, 1), nid(2, 2)})    # bài ảnh không kéo
        jobs = self.jobs()
        self.assertEqual([(j["source_key"], j["url"]) for j in jobs], [(f"xhs:{nid(2, 2)}", xu.note_url(nid(2, 2), "tok2"))])
        self.assertEqual((jobs[0]["source_caption"], jobs[0]["account_id"]), ("bài 2", self.acc))
        o = json.loads(jobs[0]["options"])
        self.assertEqual((o["dub"], o["follow"], o["user"]), (False, fid, "作者乙"))
        self.finish_jobs()
        self.s.feed()
        self.finish_jobs()
        # lần sau: bài mới sau mốc + bài cũ đã thấy; bài làm tay qua Từ link thì bỏ qua (taken)
        db.execute("INSERT INTO link_jobs(url, source_key, status, created_at, updated_at) VALUES (?, ?, 'done', ?, ?)",
                   xu.note_url(nid(6, -2)), f"xhs:{nid(6, -2)}", db.now(), db.now())
        self.scan.videos[UID] = [note(5, -1), note(6, -2), note(1, 1), note(2, 2)]
        db.execute("UPDATE follows SET next_try_at = ? WHERE id = ?", db.now(), fid)
        self.s.tick()
        self.assertEqual(self.scan.calls[-1]["since"], T0)
        self.assertEqual(self.scan.calls[-1]["done"], {nid(1, 1), nid(2, 2), nid(6, -2)})
        v = self.vids(fid)
        self.assertEqual((v[nid(5, -1)]["status"], v[nid(6, -2)]["reason"]), ("job", "taken"))
        keys = [j["source_key"] for j in self.jobs()]
        self.assertEqual(len(keys), len(set(keys)))                      # không việc nào trùng bài
        self.assertEqual(self.f(fid)["since_time"], T0 + 7200)

    def test_xhs_short_link(self):
        with mock.patch.object(kj, "_resolve", return_value=None):      # mất mạng: chưa mở được link rút gọn
            with self.assertRaises(HTTPException) as e:
                self.add("http://xhslink.com/a/NoNet1")
        self.assertEqual(e.exception.status_code, 502)
        with mock.patch.object(kj, "_resolve", return_value=f"xhs:{nid(1)}"):
            with self.assertRaises(HTTPException) as e:                 # link rút gọn tới 1 bài
                self.add("http://xhslink.com/a/Note1")
        self.assertEqual(e.exception.status_code, 400)
        with mock.patch.object(kj, "_resolve", return_value=f"xhsuser:{UID}"):
            f = self.add("http://xhslink.com/a/User1")
        self.assertEqual((f["platform"], f["user_key"], f["url"]), ("xhs", UID, "http://xhslink.com/a/User1"))

    def test_xhs_login_and_busy_do_not_block_douyin(self):
        dy, xhs = self.add(backfill=1)["id"], self.add(XHS_URL, backfill=1)["id"]
        self.scan.videos[SEC], self.scan.videos[UID] = [vid(1, 1)], [note(1, 1)]
        self.xhs_logged_in = False
        self.s.tick()
        self.assertEqual((self.f(dy)["last_status"], self.f(xhs)["last_status"]), ("ok", "need_login"))
        self.assertIn("rednote", self.f(xhs)["last_error"])
        self.assertEqual([c["sec"] for c in self.scan.calls], [SEC])
        lst = fw.list_follows()
        self.assertEqual((lst["login"]["logged_in"], lst["xhs_login"]["logged_in"]), (True, False))
        self.xhs_logged_in = True                                       # vừa đăng nhập rednote nhưng hồ sơ còn bận
        fw.scan_now(dy)
        with xus._busy:
            self.s.tick()
            self.assertIn("rednote", self.s.waiting)
            self.assertEqual([c["sec"] for c in self.scan.calls], [SEC, SEC])     # Douyin vẫn quét
            self.assertEqual(self.f(xhs)["last_status"], "need_login")
        self.s.tick()
        self.assertEqual((self.f(xhs)["last_status"], self.s.waiting), ("ok", ""))
        self.assertFalse(xus._busy.locked())
        self.assertEqual({j["source_key"].split(":")[0] for j in self.jobs()}, {"douyin"})   # 1 việc mỗi lần
        self.finish_jobs()
        self.s.feed()
        self.assertEqual(self.jobs()[-1]["source_key"], f"xhs:{nid(1, 1)}")
        self.assertEqual(fw.follow_videos(xhs)[0]["job_status"], "submitted")

    def test_disabled_not_scanned_nor_fed(self):
        fid = self.add(backfill=2)["id"]
        self.scan.videos[SEC] = [vid(1, 1), vid(2, 2)]
        jid = db.execute("INSERT INTO link_jobs(url, source_key, status, created_at, updated_at) VALUES ('x', 'douyin:0', "
                         "'processing', ?, ?)", db.now(), db.now())    # 1 video theo dõi đang làm
        db.execute("INSERT INTO follow_videos(follow_id, video_key, url, status, link_job_id, created_at, updated_at) "
                   "VALUES (?, 'douyin:0', 'x', 'job', ?, ?, ?)", fid, jid, db.now(), db.now())
        self.s.tick()
        self.assertEqual(len(self.vids(fid)), 3)
        fw.patch_follow(fid, fw.FollowPatch(enabled=False))
        self.finish_jobs()
        self.assertIsNone(self.s.feed())                                 # kênh tắt: video chờ không đưa đi
        with self.assertRaises(HTTPException):
            fw.scan_now(fid)
        self.assertEqual(fw.list_follows()["follows"][0]["next_scan"], None)
        fw.patch_follow(fid, fw.FollowPatch(enabled=True))
        self.assertIsNotNone(self.s.feed())

    def test_patch(self):
        fid = self.add(account_id=self.acc)["id"]
        f = fw.patch_follow(fid, fw.FollowPatch(dub=True, style="scenery", max_videos=9, scan_at="5:05"))
        self.assertEqual((f["dub"], f["options"]["style"], f["options"]["frame"], f["max_videos"], f["scan_at"]),
                         (1, "scenery", "blur", 9, "05:05"))
        self.assertEqual(fw.patch_follow(fid, fw.FollowPatch(clear_account=True))["account_id"], None)
        with self.assertRaises(HTTPException):
            fw.patch_follow(fid, fw.FollowPatch(account_id=self.fb))
        with self.assertRaises(HTTPException):
            fw.patch_follow(fid, fw.FollowPatch(scan_at="noon"))

    def test_delete_keeps_memory(self):
        fid = self.add(backfill=2)["id"]
        self.scan.videos[SEC] = [vid(1, 1), vid(2, 2)]
        self.s.tick()
        self.assertEqual({r["status"] for r in self.vids(fid).values()}, {"job", "queued"})
        fw.delete_follow(fid)
        self.assertIsNone(self.f(fid))
        self.assertEqual(db.row("SELECT COUNT(*) n FROM follow_videos")["n"], 1)   # video đã kéo vẫn nhớ, video chờ bỏ
        self.finish_jobs()
        fid = self.add(backfill=5)["id"]                                 # theo dõi lại: không kéo lại video 2
        self.s.tick()
        self.assertEqual(set(self.vids(fid)), {aid(1)})
        self.assertEqual(sum(j["source_key"] == f"douyin:{aid(2)}" for j in self.jobs()), 1)

    def test_list_view(self):
        fid = self.add(backfill=1)["id"]
        self.scan.videos[SEC] = [vid(1, 1)]
        self.s.tick()
        d = fw.list_follows()
        f = d["follows"][0]
        self.assertEqual((f["id"], f["counts"]["jobs"], f["counts"]["active"], f["scanning"]), (fid, 1, 1, False))
        self.assertEqual(d["scanner"]["inflight"]["follow_id"], fid)
        self.assertEqual(d["scanner"]["default_at"], "06:00")
        vs = fw.follow_videos(fid)
        self.assertEqual((vs[0]["video_key"], vs[0]["job_status"]), (f"douyin:{aid(1)}", "submitted"))


if __name__ == "__main__":
    unittest.main()
