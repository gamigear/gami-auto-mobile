"""Kiểm thử Xiaohongshu (rednote): nhận link trang user / bài, đọc danh sách bài của user qua DevTools (Chrome giả: trang
đầu render sẵn trong window.__INITIAL_STATE__, trang kế qua API user_posted), nhận ra phiên đăng nhập đã hết, đọc trang bài
(link video, mô tả) và tải video.

Chạy: .venv/bin/python -m unittest discover -s tests -t . -v
Không mở mạng, không mở Chrome: CDP giả trả state + JSON như rednote.com; urlopen giả khi tải video.
"""

import base64
import contextlib
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.parse
from collections import deque
from pathlib import Path
from unittest import mock

os.environ.setdefault("GAMI_DATA_DIR", tempfile.mkdtemp(prefix="gami-test-"))
os.environ.setdefault("GAMI_NO_WORKER", "1")

from gami import xhs_user as xu  # noqa: E402
from gami.app import krillin_jobs as kj  # noqa: E402

UID = "5a9c1a220000000000000002"
OTHER = "5eba62160000000000000003"
USER_URL = f"https://www.xiaohongshu.com/user/profile/{UID}?xsec_token=UTOK&xsec_source=pc_note"
T0 = 1_793_000_000


def nid(i: int, age: int = 0) -> str:
    """Mã bài thứ i (ObjectId: 8 hex đầu = giờ tạo), tạo trước T0 `age` giờ."""
    return f"{T0 - age * 3600:08x}{i:016x}"


def api_note(i: int, age: int = 0, pinned: bool = False, images: bool = False, blank: bool = False) -> dict:
    """Bài trong response API user_posted (snake_case). blank = khách xem: mã bài bị xoá trắng."""
    return {"note_id": "" if blank else nid(i, age), "xsec_token": f"tok{i}", "type": "normal" if images else "video",
            "display_title": f" bài {i} ", "time": (T0 - age * 3600) * 1000, "interact_info": {"sticky": pinned},
            "cover": {"url_default": f"http://sns-web-i10.rednotecdn.com/c{i}", "url_pre": "http://x/pre"}}


def ssr_note(i: int, age: int = 0, pinned: bool = False, blank: bool = False) -> dict:
    """Bài trong __INITIAL_STATE__ (camelCase, lồng trong noteCard, không có trường time)."""
    return {"id": "" if blank else nid(i, age), "noteCard": {
        "noteId": "" if blank else nid(i, age), "xsecToken": f"tok{i}", "type": "video", "displayTitle": f"bài {i}",
        "interactInfo": {"sticky": pinned}, "cover": {"infoList": [{"url": f"http://x/c{i}"}]}}}


def posted(notes: list[dict], more: bool, code: int = 0) -> str:
    if code:
        return json.dumps({"code": code, "success": False, "msg": "无登录信息，或登录信息为空"})
    return json.dumps({"code": 0, "success": True, "msg": "成功", "data": {"notes": notes, "has_more": more, "cursor": "c"}})


def state(first: list[dict] | None, more: bool = True, logged=True) -> str:
    """Thẻ script __INITIAL_STATE__ của trang user (JS: undefined, new Set)."""
    st = {"user": {"loggedIn": logged, "userPageData": {"basicInfo": {"nickname": "作者乙", "redId": "123456",
                                                                       "images": "https://a/avatar.jpg"}, "posted": 120},
                   "notes": [first if first is not None else [], [], [], []],
                   "noteQueries": [{"cursor": "c0", "hasMore": more}, {}, {}, {}]},
          "note": {"marker": "UNDEF", "ids": "SET"}}
    if first is None:
        st["user"]["notes"] = {"_rawValue": []}
    js = json.dumps(st, ensure_ascii=False).replace('"UNDEF"', "undefined").replace('"SET"', "new Set([])")
    return f"window.__INITIAL_STATE__={js}"


class FakeCDP:
    """Chrome giả mở trang user: /user/me + (state trang đầu) + API trang kế; mỗi lần cuộn → trang API kế."""

    def __init__(self, ssr: str = "", pages: list[str] = (), me: dict | None = None, captcha: bool = False,
                 other_user: bool = False):
        self.ssr, self.pages, self.captcha, self.other_user = ssr, list(pages), captcha, other_user
        self.me = me if me is not None else {"user_id": "600000000000000003000001", "guest": False}
        self.events, self.bodies, self.calls, self.n = deque(), {}, [], 0
        self.read = 0                   # số trang API user_posted Gami đã đọc

    def _push(self, path: str, body: str) -> None:
        self.n += 1
        self.bodies[f"r{self.n}"] = (path, body)
        self.events.append({"method": "Fetch.requestPaused", "params": {
            "requestId": f"r{self.n}", "request": {"url": f"https://webapi.rednote.com{path}"}}})

    def _next(self) -> None:
        if self.pages:
            self._push(f"{xu._POSTED_API}?num=30&cursor=c&user_id={UID}&xsec_token=", self.pages.pop(0))

    def call(self, method, params=None, session=None, timeout=30):
        self.calls.append((method, params))
        if method == "Target.createTarget":
            return {"targetId": "T1"}
        if method == "Target.attachToTarget":
            return {"sessionId": "S1"}
        if method == "Page.navigate":
            self._push(xu._ME_API, json.dumps({"code": 0, "success": True, "data": self.me}))
            if self.other_user:         # bài gợi ý của user khác cũng đi qua API này
                self._push(f"{xu._POSTED_API}?num=30&user_id={OTHER}", posted([api_note(900)], True))
            self._next()                # trang tự gọi trang 2 ngay khi mở
        elif method == "Fetch.getResponseBody":
            path, body = self.bodies[params["requestId"]]
            self.read += path.startswith(f"{xu._POSTED_API}?num=30&cursor")
            return {"body": base64.b64encode(body.encode()).decode(), "base64Encoded": True}
        elif method == "Runtime.evaluate":
            expr = params["expression"]
            if expr == xu._STATE_JS:
                return {"result": {"value": self.ssr}}
            if expr == xu._SCROLL_JS:
                self._next()
                return {"result": {}}
            if expr == xu._CAPTCHA_JS:
                return {"result": {"value": self.captcha}}
            if expr.startswith(xu._LIVE_NOTE_JS[:40]):
                return {"result": {"value": getattr(self, "live", "")}}
        return {}

    def event(self, timeout):
        if self.events:
            return self.events.popleft()
        time.sleep(0.002)
        return None


class Base(unittest.TestCase):
    def setUp(self):
        self.prof = Path(tempfile.mkdtemp(prefix="gami-xhs-prof-"))
        self.addCleanup(shutil.rmtree, self.prof, True)
        for name, val in (("SCROLL_SEC", 0), ("STALL_SEC", 0.3), ("FIRST_PAGE_SEC", 0.3)):
            p = mock.patch.object(xu, name, val)
            p.start()
            self.addCleanup(p.stop)

    def login(self, user_id="600000000000000003000001", days=365):
        """Hồ sơ đã đăng nhập: gami-login.json có user_id + cookie web_session còn hạn."""
        xu._write_info(self.prof, user_id=user_id, nickname="Gami phụ", at="2026-11-03T15:00")
        (self.prof / "Default").mkdir(exist_ok=True)
        con = sqlite3.connect(self.prof / "Default" / "Cookies")
        con.execute("CREATE TABLE IF NOT EXISTS cookies (host_key TEXT, name TEXT, expires_utc INTEGER, has_expires INTEGER)")
        con.execute("DELETE FROM cookies")
        con.execute("INSERT INTO cookies VALUES ('.rednote.com', 'web_session', ?, 1)",
                    (int((time.time() + days * 86400 + xu._CHROME_EPOCH) * 1e6),))
        con.commit()
        con.close()

    def scan(self, cdp, want=20, done=(), since=0, stop=None, timeout=5):
        seen = []
        r = xu._scan(cdp, self.prof, UID, want, set(done), seen.append, stop or threading.Event(), timeout, since, "UTOK")
        return r, seen


class LinkTest(unittest.TestCase):
    def test_hosts(self):
        for u in (USER_URL, "http://xhslink.com/a/AbC", "www.rednote.com/explore/1", "https://m.xiaohongshu.com/x"):
            self.assertTrue(xu.is_xhs(u), u)
        for u in ("https://www.douyin.com/user/x", "https://notrednote.com/user/profile/" + UID):
            self.assertFalse(xu.is_xhs(u), u)

    def test_user_and_note_ids(self):
        n = nid(1)
        self.assertEqual(xu.user_id(USER_URL), UID)
        self.assertEqual(xu.user_id(f"https://www.rednote.com/user/profile/{UID}/"), UID)
        self.assertEqual(xu.user_id(f"https://www.rednote.com/user/profile/{UID}/{n}"), "")     # bài trên trang user
        self.assertEqual(xu.user_id("https://xhslink.com/a/AbC"), "")                         # rút gọn: phải mở ra
        for u in (f"https://www.xiaohongshu.com/explore/{n}?xsec_token=T", f"https://www.rednote.com/discovery/item/{n}",
                  f"https://www.xiaohongshu.com/user/profile/{UID}/{n}?xsec_token=T"):
            self.assertEqual(xu.note_id(u), n, u)
        self.assertEqual(xu.note_id(USER_URL), "")
        self.assertEqual(xu.token_of(USER_URL), "UTOK")
        self.assertEqual(xu.note_url(n, "a=b"), f"{xu.HOME}/explore/{n}?xsec_token=a%3Db&xsec_source=pc_user")
        self.assertEqual(xu.note_url(n), f"{xu.HOME}/explore/{n}")
        self.assertEqual(xu.user_url(UID), f"{xu.HOME}/user/profile/{UID}")
        self.assertEqual(xu.note_time(nid(1, 2)), T0 - 7200)
        self.assertEqual(xu.note_time("abc"), 0)

    def test_source_keys(self):
        self.assertEqual(kj._source_id(USER_URL), f"xhsuser:{UID}")
        self.assertEqual(kj._source_id(f"https://www.rednote.com/user/profile/{UID}"), f"xhsuser:{UID}")
        self.assertEqual(kj._source_id(f"https://www.rednote.com/explore/{nid(3)}?xsec_token=T"), f"xhs:{nid(3)}")
        self.assertEqual(kj._source_id(f"https://www.xiaohongshu.com/user/profile/{UID}/{nid(3)}"), f"xhs:{nid(3)}")

    def test_expand_short_link(self):
        full = f"https://www.xiaohongshu.com/discovery/item/{nid(4)}?xsec_token=T4&xsec_source=app_share"

        hops = {"http://xhslink.com/a/AbC": "/m/AbC", "http://xhslink.com/m/AbC": full}

        def fake_run(cmd, **kw):         # curl -w %{redirect_url}: in link chuyển tới, rỗng nếu không chuyển
            self.assertEqual(cmd[0], xu.CURL)
            return subprocess.CompletedProcess(cmd, 0, hops.get(cmd[-1], ""), "")
        with mock.patch.object(xu.subprocess, "run", side_effect=fake_run):
            self.assertEqual(xu.expand("http://xhslink.com/a/AbC"), full)
        with mock.patch.object(xu.subprocess, "run", return_value=subprocess.CompletedProcess([], 6, "", "")):
            self.assertEqual(xu.expand("http://xhslink.com/a/AbC"), "http://xhslink.com/a/AbC")
        login = "https://www.rednote.com/login?redirectPath=" + urllib.parse.quote(full)
        self.assertEqual(xu.expand(login), full)                        # link thật kẹp trong trang đăng nhập
        self.assertEqual(xu.expand(USER_URL), USER_URL)                 # link đầy đủ: không mở mạng


class ParseTest(unittest.TestCase):
    def test_api_note(self):
        v = xu.parse_note(api_note(1, 2, pinned=True))
        self.assertEqual((v["id"], v["kind"], v["desc"], v["create_time"], v["pinned"], v["token"]),
                         (nid(1, 2), "video", "bài 1", T0 - 7200, True, "tok1"))
        self.assertEqual(v["url"], xu.note_url(nid(1, 2), "tok1"))
        self.assertEqual(v["cover"], "http://sns-web-i10.rednotecdn.com/c1")
        self.assertEqual(xu.parse_note(api_note(2, images=True))["kind"], "images")

    def test_ssr_note_time_from_id(self):
        v = xu.parse_note(ssr_note(3, 5))
        self.assertEqual((v["id"], v["create_time"], v["token"], v["cover"]), (nid(3, 5), T0 - 5 * 3600, "tok3", "http://x/c3"))

    def test_page_drops_blank_ids(self):
        p = xu.parse_page(json.loads(posted([api_note(1), api_note(2, blank=True)], True)))
        self.assertEqual(([v["id"] for v in p["items"]], p["has_more"], p["blank"]), ([nid(1)], True, 1))

    def test_state(self):
        st = xu._state(state([ssr_note(1), ssr_note(2, 1)], more=False))
        user, page, logged = xu.state_page(st, UID)
        self.assertEqual((user["nickname"], user["note_count"], user["avatar"]), ("作者乙", 120, "https://a/avatar.jpg"))
        self.assertEqual(([v["id"] for v in page["items"]], page["has_more"], logged), ([nid(1), nid(2, 1)], False, True))
        self.assertEqual(xu.state_page(xu._state(state(None)), UID)[1], None)      # chưa có trang đầu
        self.assertEqual(xu._state("không phải state"), {})


class ScanTest(Base):
    def test_ssr_first_page_then_api_until_want(self):
        self.login()
        cdp = FakeCDP(state([ssr_note(1, 1, pinned=True), ssr_note(2, 2)]),
                      [posted([api_note(3, 3), api_note(4, 4, images=True)], True), posted([api_note(5, 5), api_note(6, 6)], True),
                       posted([api_note(7, 7)], False)])
        r, seen = self.scan(cdp, want=3)
        self.assertEqual(r["end"], "want")
        self.assertEqual([v["id"] for v in xu.fresh(r["videos"], set())][:3], [nid(1, 1), nid(2, 2), nid(3, 3)])
        self.assertEqual(r["user"]["nickname"], "作者乙")
        self.assertTrue(seen and seen[-1]["fresh"] >= 3)
        nav = next(p for m, p in cdp.calls if m == "Page.navigate")
        self.assertEqual(nav["url"], xu.user_url(UID, "UTOK"))
        self.assertEqual(cdp.read, 2)                                   # đủ thì thôi, không đọc trang 3

    def test_reads_until_mark_and_skips_done(self):
        self.login()
        cdp = FakeCDP(state([ssr_note(1, 1, pinned=True), ssr_note(2, 2)]),
                      [posted([api_note(3, 30), api_note(4, 40)], True), posted([api_note(5, 50)], True)])
        r, _ = self.scan(cdp, want=1, since=T0 - 10 * 3600, done={nid(2, 2)})
        self.assertEqual(r["end"], "since")                             # bài ghim cũ không làm dừng sớm
        self.assertEqual([v["id"] for v in xu.fresh(r["videos"], {nid(2, 2)})][:2], [nid(1, 1), nid(3, 30)])
        self.assertEqual(cdp.read, 1)

    def test_all_read_when_no_more(self):
        self.login()
        r, _ = self.scan(FakeCDP(state([ssr_note(1)], more=False)))
        self.assertEqual((r["end"], [v["id"] for v in r["videos"]]), ("all", [nid(1)]))

    def test_other_users_list_ignored(self):
        self.login()
        r, _ = self.scan(FakeCDP(state([], more=True), [posted([api_note(1)], False)], other_user=True))
        self.assertEqual([v["id"] for v in r["videos"]], [nid(1)])

    def test_guest_state_means_logged_out(self):
        self.login()
        with self.assertRaises(xu.XhsNeedLogin):
            self.scan(FakeCDP(state([ssr_note(1, blank=True)], logged=False)))
        self.assertFalse(xu.login_status(self.prof)["logged_in"])      # quên phiên: giao diện nhắc đăng nhập lại
        self.assertTrue(xu.login_status(self.prof)["expired"])

    def test_guest_me_or_101_means_logged_out(self):
        self.login()
        with self.assertRaises(xu.XhsNeedLogin):
            self.scan(FakeCDP("", me={"guest": True, "user_id": "x"}))
        self.login()
        with self.assertRaises(xu.XhsNeedLogin):
            self.scan(FakeCDP("", [posted([], False, code=-101)]))
        self.login()
        with self.assertRaises(xu.XhsNeedLogin):                       # chỉ thấy bài bị xoá trắng
            self.scan(FakeCDP(state([ssr_note(1, blank=True), ssr_note(2, blank=True)], more=False, logged=None)))

    def test_api_error(self):
        self.login()
        bad = json.dumps({"code": 300013, "success": False, "msg": "访问频次异常"})
        with self.assertRaises(xu.XhsError) as e:
            self.scan(FakeCDP("", [bad]))
        self.assertNotIsInstance(e.exception, xu.XhsNeedLogin)
        self.assertIn("300013", str(e.exception))

    def test_nothing_loaded(self):
        with self.assertRaises(xu.XhsNeedLogin):                       # chưa đăng nhập
            self.scan(FakeCDP("", me={}))
        self.login()
        with self.assertRaises(xu.XhsError) as e:
            self.scan(FakeCDP("", me={}, captcha=True))
        self.assertIn("captcha", str(e.exception))

    def test_stop(self):
        self.login()
        stop = threading.Event()
        stop.set()
        r, _ = self.scan(FakeCDP(state([ssr_note(1)])), stop=stop)
        self.assertEqual(r["end"], "stop")


class LoginStatusTest(Base):
    def test_status(self):
        self.assertFalse(xu.login_status(self.prof / "nope")["logged_in"])
        self.login()
        s = xu.login_status(self.prof)
        self.assertEqual((s["logged_in"], s["nickname"], s["expired"]), (True, "Gami phụ", False))
        self.assertTrue(s["expires"])
        self.login(days=-1)                                             # cookie phiên hết hạn
        self.assertFalse(xu.login_status(self.prof)["logged_in"])
        self.login()
        xu._write_info(self.prof, user_id="")                           # khách: có cookie web_session nhưng chưa đăng nhập
        self.assertFalse(xu.login_status(self.prof)["logged_in"])


NOTE_STATE = {"user": {"loggedIn": True}, "note": {"noteDetailMap": {nid(7): {"note": {
    "noteId": nid(7), "type": "video", "title": "Tiêu đề", "desc": "Mô tả #tag[话题]#", "time": (T0 - 60) * 1000,
    "user": {"nickname": "作者乙"},
    "video": {"capa": {"duration": 15}, "media": {"stream": {
        "h264": [{"masterUrl": "https://v/low.mp4", "backupUrls": ["https://b/low.mp4"], "width": 720, "height": 1280},
                 {"masterUrl": "https://v/hi.mp4", "backupUrls": [], "width": 1080, "height": 1920}],
        "h265": [{"masterUrl": "https://v/h265.mp4"}], "av1": []}}}}}}}}


class NoteTest(Base):
    def chrome(self, st: dict | None):
        cdp = FakeCDP(f"window.__INITIAL_STATE__={json.dumps(st)}" if st else "")

        @contextlib.contextmanager
        def fake_chrome(profile, headless=True, url="about:blank", block=""):
            yield cdp
        p = mock.patch.object(xu, "chrome", fake_chrome)
        p.start()
        self.addCleanup(p.stop)
        return cdp

    def test_note_detail(self):
        n = xu.note_detail(NOTE_STATE, nid(7))
        self.assertEqual((n["kind"], n["text"], n["time"], n["duration"], n["user"]),
                         ("video", "Tiêu đề\nMô tả #tag[话题]#", T0 - 60, 15, "作者乙"))
        self.assertEqual(n["streams"], ["https://v/hi.mp4", "https://v/low.mp4", "https://b/low.mp4", "https://v/h265.mp4"])
        self.assertIsNone(xu.note_detail(NOTE_STATE, nid(8)))
        # rednote có lúc đổi khoá luồng thành mã lạ (EF4…): vẫn lấy, sau các codec quen
        st = json.loads(json.dumps(NOTE_STATE))
        stream = st["note"]["noteDetailMap"][nid(7)]["note"]["video"]["media"]["stream"]
        stream.clear()
        stream.update(EF6=[], EF5={"x": 1}, EF4=[{"masterUrl": "http://v/ef4.mp4", "backupUrls": ["http://b/ef4.mp4"]}],
                      h264=[{"masterUrl": "https://v/h264.mp4"}])
        self.assertEqual(xu.note_detail(st, nid(7))["streams"], ["https://v/h264.mp4", "http://v/ef4.mp4", "http://b/ef4.mp4"])

    def test_note_opens_with_token(self):
        cdp = self.chrome(NOTE_STATE)
        n = xu.note(self.prof, f"https://www.xiaohongshu.com/explore/{nid(7)}?xsec_token=T7&xsec_source=pc_feed")
        self.assertEqual(n["title"], "Tiêu đề")
        nav = next(p for m, p in cdp.calls if m == "Page.navigate")
        self.assertEqual(nav["url"], xu.note_url(nid(7), "T7", "pc_feed"))

    def test_note_from_live_store(self):
        # bản SSR không kèm bài (trang tải bài sau bằng API): đọc kho dữ liệu đang chạy của trang
        cdp = self.chrome({"user": {"loggedIn": True}, "note": {"noteDetailMap": {}}})
        cdp.live = json.dumps(NOTE_STATE)
        n = xu.note(self.prof, f"https://www.rednote.com/explore/{nid(7)}?xsec_token=T7", timeout=3)
        self.assertEqual((n["title"], n["streams"][0]), ("Tiêu đề", "https://v/hi.mp4"))
        self.assertIn('"%s"' % nid(7), next(p["expression"] for m, p in cdp.calls
                                            if m == "Runtime.evaluate" and p["expression"] != xu._STATE_JS))

    def test_note_logged_out(self):
        self.login()
        self.chrome({"user": {"loggedIn": False}, "note": {"noteDetailMap": {}}})
        with self.assertRaises(xu.XhsNeedLogin):
            xu.note(self.prof, f"https://www.rednote.com/explore/{nid(7)}?xsec_token=T7", timeout=1.5)
        self.assertFalse(xu.login_status(self.prof)["logged_in"])

    def test_not_a_note(self):
        with self.assertRaises(xu.XhsError):
            xu.note(self.prof, USER_URL)


class DownloadTest(Base):
    def test_tries_streams_in_order(self):
        info = xu.note_detail(NOTE_STATE, nid(7))
        urls = []

        def fake_run(cmd, **kw):         # curl -fsSL … -e <referer> -o <file> <link>
            urls.append(cmd[-1])
            self.assertEqual((cmd[0], cmd[cmd.index("-e") + 1]), (xu.CURL, xu.HOME + "/"))
            if cmd[-1] == "https://v/hi.mp4":
                Path(cmd[cmd.index("-o") + 1]).write_bytes(b"403")
                return subprocess.CompletedProcess(cmd, 22, "", "curl: (22) The requested URL returned error: 403\n")
            Path(cmd[cmd.index("-o") + 1]).write_bytes(b"\0" * 20_000)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        dest = self.prof / "job" / "source.mp4"
        with mock.patch.object(xu.subprocess, "run", side_effect=fake_run):
            self.assertIs(xu.download(self.prof, "x", dest, info), info)
        self.assertEqual(urls, ["https://v/hi.mp4", "https://v/low.mp4"])
        self.assertEqual(dest.stat().st_size, 20_000)
        self.assertEqual([p.name for p in dest.parent.iterdir()], ["source.mp4"])     # không sót file tạm

    def test_images_or_all_fail(self):
        with self.assertRaises(xu.XhsError):
            xu.download(self.prof, "x", self.prof / "a.mp4", {"kind": "images", "streams": []})
        info = xu.note_detail(NOTE_STATE, nid(7))
        fail = subprocess.CompletedProcess([], 22, "", "curl: (22) The requested URL returned error: 403\n")
        with mock.patch.object(xu.subprocess, "run", return_value=fail), self.assertRaises(xu.XhsError) as e:
            xu.download(self.prof, "x", self.prof / "a.mp4", info)
        self.assertIn("(22) The requested URL returned error: 403", str(e.exception))
        self.assertFalse((self.prof / "a.mp4").exists())


if __name__ == "__main__":
    unittest.main()
