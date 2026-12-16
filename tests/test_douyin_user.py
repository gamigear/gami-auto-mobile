"""Kiểm thử clone trang user Douyin ("Từ link"): nhận link trang user, đọc danh sách video qua DevTools (Chrome giả),
chọn video mới nhất chưa làm, tạo việc cho video đã chọn và không bao giờ tạo lại video đã làm.

Chạy: .venv/bin/python -m unittest discover -s tests -t . -v
Không mở mạng, không mở Chrome: CDP giả trả các trang JSON như API /aweme/v1/web/aweme/post/; DB tạm riêng cho file này.
"""

import base64
import contextlib
import json
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
from collections import deque
from pathlib import Path
from unittest import mock

os.environ.setdefault("GAMI_DATA_DIR", tempfile.mkdtemp(prefix="gami-test-"))
os.environ.setdefault("GAMI_NO_WORKER", "1")

from fastapi import HTTPException  # noqa: E402

from gami import douyin_user as du  # noqa: E402
from gami.app import db  # noqa: E402
from gami.app import douyin_users as dus  # noqa: E402
from gami.app import krillin_jobs as kj  # noqa: E402

SEC = "MS4wLjABAAAAMau_0123456789-Mau_0123456789-Mau_0123456789-Mau_0123456789-abcd"
USER_URL = f"https://www.douyin.com/user/{SEC}?from_tab_name=main&vid=7000000000000000007"
T0 = 1_793_000_000


def aid(i: int) -> str:
    return str(7_600_000_000_000_000_000 + i)


def aweme(i: int, age: int = 0, pinned: bool = False, images: bool = False) -> dict:
    """Video thứ i, đăng trước T0 `age` giờ."""
    return {"aweme_id": aid(i), "desc": f" video {i} #tag ", "create_time": T0 - age * 3600, "is_top": int(pinned),
            "aweme_type": 68 if images else 0, "images": [{"url_list": ["x"]}] if images else None,
            "video": {"duration": 12_500, "cover": {"url_list": [f"https://p3.douyinpic.com/c{i}.jpeg"]}}}


def page(items: list[dict], more: bool) -> str:
    return json.dumps({"status_code": 0, "aweme_list": items, "has_more": int(more), "max_cursor": 1})


def vid(i: int, age: int = 0, **kw) -> dict:
    return du.parse_aweme(aweme(i, age, **kw))


class FakeCDP:
    """Chrome giả: mở trang user → API profile + trang video đầu; mỗi lần cuộn → trang video kế (nếu còn)."""

    def __init__(self, pages: list[str], other_user: bool = False, captcha: bool = False):
        self.pages, self.other_user, self.captcha = list(pages), other_user, captcha
        self.events, self.bodies, self.calls, self.n = deque(), {}, [], 0

    def _push(self, path: str, sec: str, body: str) -> None:
        self.n += 1
        self.bodies[f"r{self.n}"] = body
        self.events.append({"method": "Fetch.requestPaused", "params": {
            "requestId": f"r{self.n}", "request": {"url": f"https://www.douyin.com{path}?sec_user_id={sec}&count=18&a_bogus=x"}}})

    def _next(self) -> None:
        if self.pages:
            self._push(du._POST_API, SEC, self.pages.pop(0))

    def call(self, method, params=None, session=None, timeout=30):
        self.calls.append(method)
        if method == "Target.createTarget":
            return {"targetId": "T1"}
        if method == "Target.attachToTarget":
            return {"sessionId": "S1"}
        if method == "Page.navigate":
            if self.other_user:         # video gợi ý của user khác cũng đi qua API này
                self._push(du._POST_API, "MS4wLjABAAAAother_user_sec_uid_xx", page([aweme(900)], True))
            self._push(du._PROFILE_API, SEC, json.dumps({"user": {"nickname": "作者甲", "sec_uid": SEC, "aweme_count": 69,
                                                                  "unique_id": "92986391549"}}))
            self._next()
        elif method == "Input.dispatchMouseEvent":
            self._next()
        elif method == "Fetch.getResponseBody":
            return {"body": base64.b64encode(self.bodies[params["requestId"]].encode()).decode(), "base64Encoded": True}
        elif method == "Runtime.evaluate":
            return {"result": {"value": self.captcha}}
        return {}

    def event(self, timeout):
        return self.events.popleft() if self.events else None


def run_scan(cdp, want=20, done=(), stop=None, timeout=5):
    seen = []
    r = du._scan(cdp, Path("/nonexistent"), SEC, want, set(done), seen.append, stop or threading.Event(), timeout)
    return r, seen


class LinkTest(unittest.TestCase):
    def test_sec_uid(self):
        for u in (USER_URL, f"https://douyin.com/user/{SEC}", f"https://www.iesdouyin.com/share/user/{SEC}?u_code=1",
                  f"https://m.douyin.com/share/user/{SEC}/"):
            self.assertEqual(du.sec_uid(u), SEC, u)
        for u in ("https://www.douyin.com/user/self", f"https://www.douyin.com/video/{aid(1)}",
                  f"https://www.example.com/user/{SEC}", "https://www.douyin.com/"):
            self.assertEqual(du.sec_uid(u), "", u)

    def test_source_key(self):
        self.assertEqual(kj._source_id(USER_URL), f"dyuser:{SEC}")      # vid= trên trang user: vẫn là trang user
        self.assertEqual(kj._source_id(f"https://www.douyin.com/user/{SEC}?modal_id={aid(5)}"), f"douyin:{aid(5)}")
        self.assertEqual(kj._source_id(f"https://www.douyin.com/jingxuan?vid={aid(5)}"), f"douyin:{aid(5)}")

    def test_short_link_to_user_page(self):
        def fake_open(req, timeout):
            raise kj.urllib.error.HTTPError(req.full_url, 302, "Found", {"Location": f"https://www.iesdouyin.com/share/user/{SEC}?u=1"}, None)
        with mock.patch.object(kj._opener, "open", side_effect=fake_open):
            self.assertEqual(kj._resolve("https://v.douyin.com/UsEr1/"), f"dyuser:{SEC}")


class ParseTest(unittest.TestCase):
    def test_aweme(self):
        v = vid(1, 2, pinned=True)
        self.assertEqual(v, {"id": aid(1), "url": f"https://www.douyin.com/video/{aid(1)}", "kind": "video", "desc": "video 1 #tag",
                             "create_time": T0 - 7200, "duration": 12.5, "pinned": True, "cover": "https://p3.douyinpic.com/c1.jpeg"})
        img = vid(2, images=True)
        self.assertEqual((img["kind"], img["url"]), ("images", f"https://www.douyin.com/note/{aid(2)}"))

    def test_page_and_user(self):
        p = du.parse_page(json.loads(page([aweme(1), {"bad": 1}], True)))
        self.assertEqual(([v["id"] for v in p["items"]], p["has_more"]), ([aid(1)], True))
        self.assertEqual(du.parse_page({"aweme_list": None}), {"items": [], "has_more": False, "cursor": None})
        u = du.parse_user({"user": {"nickname": "A", "aweme_count": "12", "avatar_thumb": {"url_list": ["av"]}}}, SEC)
        self.assertEqual(u, {"sec_uid": SEC, "nickname": "A", "unique_id": "", "aweme_count": 12, "avatar": "av"})

    def test_pick_newest_not_done(self):
        # Douyin trả video ghim (cũ) lên đầu; bài ảnh và video đã làm không chọn
        vids = [vid(1, 100, pinned=True), vid(2, 1), vid(3, 2, images=True), vid(4, 3), vid(5, 4), vid(6, 5)]
        self.assertEqual(du.pick(vids, 3, {aid(4)}), [aid(2), aid(5), aid(6)])
        self.assertEqual(du.pick(vids, 10, set()), [aid(2), aid(4), aid(5), aid(6), aid(1)])
        self.assertEqual([v["id"] for v in du.fresh(vids, {aid(2)})], [aid(4), aid(5), aid(6), aid(1)])


class LoginStatusTest(unittest.TestCase):
    def setUp(self):
        self.prof = Path(tempfile.mkdtemp(prefix="gami-dy-prof-"))
        self.addCleanup(shutil.rmtree, self.prof, True)

    def cookies(self, *rows):
        (self.prof / "Default").mkdir(exist_ok=True)
        con = sqlite3.connect(self.prof / "Default" / "Cookies")
        con.execute("CREATE TABLE cookies (host_key TEXT, name TEXT, expires_utc INTEGER, has_expires INTEGER)")
        con.executemany("INSERT INTO cookies VALUES (?, ?, ?, ?)", rows)
        con.commit()
        con.close()

    @staticmethod
    def chrome_time(t: float) -> int:
        return int((t + du._CHROME_EPOCH) * 1e6)

    def test_no_profile(self):
        self.assertEqual(du.login_status(self.prof / "nope"), {"logged_in": False, "nickname": "", "at": "", "expires": None})

    def test_logged_in(self):
        (self.prof / du.LOGIN_INFO).write_text(json.dumps({"nickname": "用户1", "at": "2026-11-03T08:24"}))
        self.cookies((".douyin.com", "sessionid", self.chrome_time(time.time() + 86400 * 60), 1),
                     (".douyin.com", "ttwid", self.chrome_time(time.time() + 86400 * 365), 1))
        s = du.login_status(self.prof)
        self.assertTrue(s["logged_in"])
        self.assertEqual((s["nickname"], s["at"]), ("用户1", "2026-11-03T08:24"))
        self.assertTrue(s["expires"].startswith(time.strftime("%Y", time.localtime(time.time() + 86400 * 60))))

    def test_expired(self):
        (self.prof / du.LOGIN_INFO).write_text(json.dumps({"nickname": "用户1"}))
        self.cookies((".douyin.com", "sessionid", self.chrome_time(time.time() - 60), 1),
                     (".example.com", "sessionid", self.chrome_time(time.time() + 3600), 1))
        self.assertEqual(du.login_status(self.prof)["logged_in"], False)
        self.assertEqual(du.login_status(self.prof)["nickname"], "")


@mock.patch.object(du, "SCROLL_SEC", 0)
class ScanTest(unittest.TestCase):
    def test_reads_all_pages(self):
        cdp = FakeCDP([page([aweme(i, i) for i in range(0, 18)], True), page([aweme(i, i) for i in range(18, 30)], False)])
        r, prog = run_scan(cdp, want=100)
        self.assertEqual((r["end"], r["has_more"], len(r["videos"])), ("all", False, 30))
        self.assertEqual(r["user"]["nickname"], "作者甲")
        self.assertEqual([p["scanned"] for p in prog], [18, 30])
        self.assertIn("Emulation.setUserAgentOverride", cdp.calls)      # không để lộ HeadlessChrome
        self.assertEqual(cdp.calls.count("Fetch.continueRequest"), cdp.n)  # request nào cũng cho đi tiếp

    def test_stops_when_enough_fresh(self):
        pages = [page([aweme(i, i) for i in range(k * 18, k * 18 + 18)], True) for k in range(5)]
        cdp = FakeCDP(pages)
        r, _ = run_scan(cdp, want=20, done={aid(0), aid(1)})
        self.assertEqual((r["end"], len(r["videos"])), ("want", 36))       # 34 video mới ≥ 20 → thôi cuộn
        self.assertEqual(len(cdp.pages), 3)

    def test_pinned_not_counted(self):
        cdp = FakeCDP([page([aweme(1, 900, pinned=True), aweme(2, 1)], True), page([aweme(3, 2)], False)])
        r, prog = run_scan(cdp, want=2)
        self.assertEqual((r["end"], prog[0]["fresh"]), ("all", 1))

    def test_skips_other_user(self):
        cdp = FakeCDP([page([aweme(1)], False)], other_user=True)
        r, _ = run_scan(cdp)
        self.assertEqual([v["id"] for v in r["videos"]], [aid(1)])

    def test_stop(self):
        stop = threading.Event()
        stop.set()
        r, _ = run_scan(FakeCDP([page([aweme(1)], True)]), stop=stop)
        self.assertEqual((r["end"], r["videos"]), ("stop", []))

    def test_stall_keeps_what_was_read(self):
        with mock.patch.object(du, "STALL_SEC", 0.05):
            r, _ = run_scan(FakeCDP([page([aweme(1)], True)]), want=50)
        self.assertEqual((r["end"], r["has_more"], len(r["videos"])), ("stall", True, 1))

    def _scan_chromes(self, cdps):
        """scan() với mỗi lần mở Chrome là một Chrome giả kế tiếp → (kết quả, số Chrome đã mở, tiến độ)."""
        opened, prog = [], []

        @contextlib.contextmanager
        def chrome(profile):
            opened.append(1)
            yield cdps[len(opened) - 1]
        with mock.patch.object(du, "chrome", chrome), mock.patch.object(du, "RETRY_WAIT", (0, 0, 0)), \
                mock.patch.object(du, "login_status", return_value={"logged_in": True}):
            return du.scan(Path("/nonexistent"), SEC, 20, set(), prog.append, timeout=5), len(opened), prog

    @mock.patch.object(du, "EMPTY_WAIT_SEC", 0.05)
    def test_blocked_then_new_chrome(self):
        """Douyin chặn (403 Sign Invalid / rỗng) → đóng Chrome, mở Chrome mới là đọc được."""
        sign = '{"status_code": 403, "status_msg": "Blocked by ArgusSecurityPlugin Sign Invalid"}'
        r, n, prog = self._scan_chromes([FakeCDP([sign]), FakeCDP([""]), FakeCDP([page([aweme(1), aweme(2, 1)], False)])])
        self.assertEqual((r["end"], len(r["videos"]), n), ("all", 2, 3))
        self.assertEqual([p["retry"] for p in prog], [1, 2, 0])

    @mock.patch.object(du, "EMPTY_WAIT_SEC", 0.05)
    def test_blocked_gives_up(self):
        with self.assertRaisesRegex(du.Blocked, f"mở lại Chrome {du.RETRIES} lần"):
            self._scan_chromes([FakeCDP([""]) for _ in range(du.RETRIES + 2)])

    @mock.patch.object(du, "EMPTY_WAIT_SEC", 0.05)
    def test_empty_needs_login(self):
        with mock.patch.object(du, "login_status", return_value={"logged_in": False}):
            with self.assertRaises(du.NeedLogin):
                run_scan(FakeCDP(["", ""]))
        with mock.patch.object(du, "login_status", return_value={"logged_in": True}):
            with self.assertRaisesRegex(du.DouyinError, "hết hạn"):
                run_scan(FakeCDP(['{"status_code": 0}']))
            with self.assertRaisesRegex(du.DouyinError, "captcha"):
                run_scan(FakeCDP([""], captcha=True))

    @mock.patch.object(du, "FIRST_PAGE_SEC", 0.05)
    def test_no_response(self):
        with mock.patch.object(du, "login_status", return_value={"logged_in": True}):
            with self.assertRaisesRegex(du.DouyinError, "không tải danh sách"):
                run_scan(FakeCDP([]))


class AppTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="gami-dyuser-test-"))
        cls.patches = [mock.patch.object(db, "DB_PATH", cls.tmp / "gami.db"),
                       mock.patch.object(db, "MEDIA_DIR", cls.tmp / "media"),
                       mock.patch.object(db, "THUMB_DIR", cls.tmp / "thumbs"),
                       mock.patch.object(dus, "PROFILE", cls.tmp / "douyin-chrome"),
                       mock.patch.object(kj, "_resolve", side_effect=AssertionError("không mở mạng trong test"))]
        for p in cls.patches:
            p.start()
        db.init()

    @classmethod
    def tearDownClass(cls):
        for p in cls.patches:
            p.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        db.execute("DELETE FROM link_jobs")
        dus._scans.clear()
        dus._login.update(open=False, error="", stop=None)

    def job(self, i, status="done", post_id=None):
        u = f"https://www.douyin.com/video/{aid(i)}"
        return db.execute("INSERT INTO link_jobs(url, source_key, status, post_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                          u, f"douyin:{aid(i)}", status, post_id, db.now(), db.now())

    def create(self, videos=(), text="", **kw):
        return kj.create_link_jobs(kj.LinkJobsIn(text=text, videos=[{"url": f"https://www.douyin.com/video/{aid(i)}",
                                                                     "desc": f"mô tả {i}"} for i in videos], **kw))

    def wait(self, cond):
        end = time.monotonic() + 5
        while not cond():
            if time.monotonic() > end:
                self.fail("quá giờ chờ luồng nền")
            time.sleep(0.01)

    # ---- tạo việc từ video đã chọn
    def test_create_skips_taken_videos(self):
        self.job(1, "done", post_id=7)
        self.job(2, "processing")
        self.job(3, "failed")
        r = self.create([1, 2, 3, 4, 4], from_user="作者甲", dub=False)
        urls = {f"https://www.douyin.com/video/{aid(i)}": i for i in range(1, 5)}
        self.assertEqual(sorted(urls[u] for u in r["skipped"]), [1, 2])     # đã xong, đang làm (video trùng gộp làm 1)
        self.assertEqual(len(r["created"]), 2)
        rows = db.rows(f"SELECT * FROM link_jobs WHERE id IN ({','.join(map(str, r['created']))}) ORDER BY id")
        self.assertEqual([row["source_key"] for row in rows], [f"douyin:{aid(3)}", f"douyin:{aid(4)}"])
        self.assertEqual([row["source_caption"] for row in rows], ["mô tả 3", "mô tả 4"])
        self.assertEqual(json.loads(rows[0]["options"]), {"dub": False, "frame": "blur", "user": "作者甲"})
        self.assertEqual(self.create([3, 4])["created"], [])                   # gửi lại: không bao giờ tạo lại

    def test_pasted_link_of_done_video_still_allowed(self):
        self.job(1, "done")
        self.assertEqual(len(self.create(text=f"https://www.douyin.com/video/{aid(1)}")["created"]), 1)

    def test_user_link_is_not_a_job(self):
        r = self.create([5], text=f"{USER_URL}\nhttps://www.douyin.com/video/{aid(6)}")
        self.assertEqual((len(r["created"]), r["users"]), (2, [USER_URL]))
        self.assertEqual(db.row("SELECT COUNT(*) n FROM link_jobs WHERE url = ?", USER_URL)["n"], 0)
        with self.assertRaisesRegex(HTTPException, "Lấy danh sách video"):
            self.create(text=USER_URL)

    def test_create_validates_videos(self):
        with self.assertRaisesRegex(HTTPException, "video Douyin"):
            kj.create_link_jobs(kj.LinkJobsIn(videos=[{"url": USER_URL}]))
        with self.assertRaisesRegex(HTTPException, "Tối đa 100"):
            self.create(range(101))
        with self.assertRaises(HTTPException):
            kj.create_link_jobs(kj.LinkJobsIn())

    def test_video_jobs_prefers_taken(self):
        self.job(1, "done", post_id=9)
        self.job(1, "failed")
        self.job(2, "canceled")
        jobs = dus.video_jobs()
        self.assertEqual((jobs[aid(1)]["status"], jobs[aid(1)]["post_id"], jobs[aid(2)]["status"]), ("done", 9, "canceled"))
        self.assertEqual(dus.taken(jobs), {aid(1)})

    def test_sec_uid_of(self):
        self.assertEqual(dus.sec_uid_of(USER_URL), SEC)
        with self.assertRaises(HTTPException) as e:
            dus.sec_uid_of(f"https://www.douyin.com/video/{aid(1)}")
        self.assertEqual(e.exception.status_code, 400)
        with mock.patch.object(kj, "_resolve", return_value=None):
            kj._short.clear()
            with self.assertRaises(HTTPException) as e:
                dus.sec_uid_of("https://v.douyin.com/offline1/")
        self.assertEqual(e.exception.status_code, 502)

    # ---- đọc trang user
    def test_scan_flow(self):
        self.job(2, "done", post_id=3)
        vids = [vid(1, 900, pinned=True), vid(2, 1), vid(3, 2), vid(4, 3), vid(5, 4, images=True)]
        go = threading.Event()

        def fake_scan(profile, sec, want, done, progress, stop):
            self.assertEqual((profile, sec, want, done), (dus.PROFILE, SEC, 2, {aid(2)}))
            progress({"user": {"nickname": "作者甲"}, "scanned": 5, "fresh": 3})
            go.wait(5)
            return {"user": {"nickname": "作者甲", "aweme_count": 69}, "videos": vids, "has_more": True, "end": "want"}

        with mock.patch.object(dus.douyin_user, "scan", side_effect=fake_scan):
            s = dus.start_scan(dus.ScanIn(url=f"复制打开抖音，看看【作者甲的作品】 {USER_URL} ", limit=2))
            self.assertEqual((s["status"], s["sec_uid"]), ("running", SEC))
            self.wait(lambda: dus._scans[s["id"]]["scanned"] == 5)
            self.assertEqual(dus.status()["scan"], s["id"])
            self.assertEqual(dus.start_scan(dus.ScanIn(url=USER_URL))["id"], s["id"])      # cùng trang: lượt đang chạy
            with self.assertRaises(HTTPException) as e:
                dus.douyin_login()
            self.assertEqual(e.exception.status_code, 409)
            go.set()
            self.wait(lambda: dus._scans[s["id"]]["status"] != "running")
        v = dus.get_scan(s["id"])
        self.assertEqual(v["status"], "done", v["error"])
        self.assertEqual(v["pick"], [aid(3), aid(4)])
        self.assertEqual([x["id"] for x in v["videos"]], [aid(2), aid(3), aid(4), aid(5), aid(1)])   # mới nhất trước
        self.assertEqual([x["taken"] for x in v["videos"]], [True, False, False, False, False])
        self.assertEqual(v["videos"][0]["job"]["post_id"], 3)
        self.assertNotIn("stop", v)
        self.assertFalse(dus._busy.locked())

    def test_scan_need_login(self):
        with mock.patch.object(dus.douyin_user, "scan", side_effect=du.NeedLogin("Chưa đăng nhập Douyin")):
            s = dus.start_scan(dus.ScanIn(url=USER_URL))
            self.wait(lambda: dus._scans[s["id"]]["status"] != "running")
        v = dus.get_scan(s["id"])
        self.assertEqual((v["status"], v["need_login"], v["error"]), ("failed", True, "Chưa đăng nhập Douyin"))
        with self.assertRaises(HTTPException):
            dus.start_scan(dus.ScanIn(url=f"https://www.douyin.com/video/{aid(1)}"))
        with self.assertRaises(HTTPException) as e:
            dus.get_scan("nope")
        self.assertEqual(e.exception.status_code, 404)

    def test_login_window_blocks_scan(self):
        def fake_login(profile, stop):
            stop.wait(5)
            raise du.DouyinError("Đã huỷ đăng nhập")

        with mock.patch.object(dus.douyin_user, "login_window", side_effect=fake_login):
            self.assertTrue(dus.douyin_login()["login"]["window"])
            self.assertTrue(dus.douyin_login()["login"]["window"])        # bấm lại: không mở cửa sổ thứ hai
            with self.assertRaises(HTTPException) as e:
                dus.start_scan(dus.ScanIn(url=USER_URL))
            self.assertEqual(e.exception.status_code, 409)
            dus.douyin_login_close()
            self.wait(lambda: not dus._login["open"])
        st = dus.status()["login"]
        self.assertEqual((st["window"], st["error"], st["logged_in"]), (False, "Đã huỷ đăng nhập", False))
        self.assertFalse(dus._busy.locked())

    def test_logout_removes_profile(self):
        (dus.PROFILE / "Default").mkdir(parents=True)
        dus.douyin_logout()
        self.assertFalse(dus.PROFILE.exists())


if __name__ == "__main__":
    unittest.main()
