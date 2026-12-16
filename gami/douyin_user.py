"""Trang user Douyin → danh sách video, để "Từ link" clone cả trang user (gami/app/douyin_users.py).

- Douyin chỉ trả danh sách video của user (API /aweme/v1/web/aweme/post/) cho phiên đã đăng nhập: phiên ẩn danh nhận
  body rỗng, trang hiện "服务异常，重新刷新拉取数据". Gami giữ một hồ sơ Chrome riêng (<GAMI_DATA_DIR>/douyin-chrome);
  người dùng đăng nhập 1 lần bằng quét QR trong cửa sổ Chrome thật (login_window), sau đó Chrome headless dùng lại
  hồ sơ đó để đọc trang user (scan).
- Không tự ký a_bogus: trang Douyin tự ký request của nó. Gami điều khiển Chrome qua DevTools Protocol, chặn response
  (Fetch.requestPaused) để đọc JSON, rồi cuộn trang cho trang tự tải trang kế (mỗi trang ~18 video, mới nhất trước,
  video ghim lên đầu).
- Headless bị Douyin nhận ra qua navigator.webdriver và client hints "HeadlessChrome" (API trả 403 "Sign Invalid"):
  tắt AutomationControlled, đặt UA + client hints đúng bản Chrome đang cài.
- Mỗi hồ sơ Chrome chỉ một tiến trình dùng được một lúc: nơi gọi tự khoá (douyin_users).
- Thỉnh thoảng (11/2026) Douyin chặn API danh sách dù đã đăng nhập: 403 "Blocked by ArgusSecurityPlugin Sign Invalid"
  (hoặc body rỗng). Đã bị chặn thì phiên Chrome đó bị chặn tiếp: tải lại trang (Page.reload) chỉ nhận thêm 403, chặn
  dồn lâu thì cả Chrome mới cũng bị chặn 1–2 phút. Mở Chrome mới (cùng hồ sơ) thì thường đọc được ngay → scan() đóng
  Chrome, chờ giãn dần (RETRY_WAIT) rồi mở lại, tối đa RETRIES lần. Cửa sổ Chrome thật đặt ngoài màn hình không đỡ hơn
  headless (và treo khi cuộn). Iframe xác minh ngầm "nocaptcha" luôn nằm sẵn trong trang (display:none) nên chỉ coi là
  đòi captcha khi khung xác minh hiện thật trên màn hình.
"""

from __future__ import annotations

import base64
import contextlib
import json
import logging
import os
import re
import signal
import sqlite3
import subprocess
import sys
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
from typing import Callable, Iterator, Sequence
from urllib.parse import parse_qs, quote, urlsplit

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

from .source_video import CHROME, chrome_ua

log = logging.getLogger("gami.douyin")

HOME = "https://www.douyin.com"
LOGIN_URL = HOME + "/user/self"     # trang của chính mình: chưa đăng nhập thì Douyin tự mở hộp quét QR
LOGIN_TIMEOUT = 300
SCAN_TIMEOUT = 180                  # 100 video mới ≈ 6 trang, mỗi lần cuộn vài giây
FIRST_PAGE_SEC = 40                 # trang user chưa trả danh sách sau 40 s → bị chặn / chưa đăng nhập
EMPTY_WAIT_SEC = 6                  # Douyin đã trả danh sách rỗng (chưa đăng nhập / bị chặn): chờ trang tự thử lại ngần ấy
RETRY_WAIT = (2, 10, 25)            # bị chặn (403 Sign Invalid / rỗng): đóng Chrome, chờ ngần ấy giây rồi mở Chrome mới
RETRIES = len(RETRY_WAIT)
STALL_SEC = 25                      # cuộn mà 25 s không có trang mới → Douyin ngừng trả
SCROLL_SEC = 2.5
MAX_WANT = 100
SESSION_COOKIES = ("sessionid", "sessionid_ss")
IMAGE_TYPES = {2, 68, 150}          # aweme_type của bài ảnh (图文): không có video để clone
LOGIN_INFO = "gami-login.json"      # tên tài khoản đã đăng nhập, ghi lúc đăng nhập xong
_POST_API = "/aweme/v1/web/aweme/post/"
_PROFILE_API = "/aweme/v1/web/user/profile/other/"
_BLOCK_MEDIA = "MAP *.douyinvod.com ~NOTFOUND, MAP *.zjcdn.com ~NOTFOUND"   # đọc danh sách, không cần byte video
_SEC_UID = re.compile(r"[A-Za-z0-9_-]{16,}")
_CHROME_EPOCH = 11644473600         # giây từ 1601-01-01 (mốc thời gian cookie của Chrome) tới 1970-01-01
_SCROLL_JS = ("(() => { for (const e of [document.scrollingElement, ...document.querySelectorAll("
              "'[data-e2e=\"user-post-list\"], [data-e2e=\"scroll-list\"], #douyin-right-container, main')])"
              " if (e) e.scrollTop = e.scrollHeight; window.scrollTo(0, document.body.scrollHeight); })()")
_CAPTCHA_JS = ("[...document.querySelectorAll('#captcha_container, .captcha_verify_container, .vc-captcha-verify,"
               " iframe[src*=\"verifycenter\"]')].some(e => { const r = e.getBoundingClientRect();"
               " return r.width > 40 && r.height > 40 && getComputedStyle(e).visibility !== 'hidden'; })")


class DouyinError(RuntimeError):
    pass


class NeedLogin(DouyinError):
    pass


class Blocked(DouyinError):
    """Đã đăng nhập mà Douyin trả danh sách rỗng / 403 Sign Invalid: mở Chrome mới thử lại."""


class CDPError(DouyinError):
    """Chrome trả lỗi cho một lệnh DevTools."""


class ChromeClosed(DouyinError):
    pass


# ---------------------------------------------------------------- link + dữ liệu
def sec_uid(url: str) -> str:
    """sec_uid của link trang user (douyin.com/user/<sec_uid>, iesdouyin.com/share/user/<sec_uid>), '' nếu không phải."""
    p = urlsplit(url if "://" in url else "https://" + url)
    host = (p.hostname or "").lower()
    if not (host == "douyin.com" or host.endswith((".douyin.com", "iesdouyin.com"))):
        return ""
    m = re.match(r"/(?:share/)?user/([^/?#]+)", p.path)
    return m[1] if m and _SEC_UID.fullmatch(m[1]) else ""


def _first_url(obj) -> str:
    return ((obj or {}).get("url_list") or [""])[0]


def parse_aweme(a: dict) -> dict:
    v = a.get("video") or {}
    image = bool(a.get("images")) or a.get("aweme_type") in IMAGE_TYPES
    vid = str(a["aweme_id"])
    return {"id": vid, "url": f"{HOME}/{'note' if image else 'video'}/{vid}", "kind": "images" if image else "video",
            "desc": (a.get("desc") or "").strip(), "create_time": int(a.get("create_time") or 0),
            "duration": round((v.get("duration") or 0) / 1000, 1), "pinned": bool(a.get("is_top")),
            "cover": _first_url(v.get("cover")) or _first_url(v.get("origin_cover"))}


def parse_page(d: dict) -> dict:
    items = [parse_aweme(a) for a in d.get("aweme_list") or [] if isinstance(a, dict) and a.get("aweme_id")]
    return {"items": items, "has_more": bool(d.get("has_more")), "cursor": d.get("max_cursor")}


def parse_user(d: dict, sec: str) -> dict:
    u = d.get("user") or {}
    return {"sec_uid": u.get("sec_uid") or sec, "nickname": u.get("nickname") or "",
            "unique_id": u.get("unique_id") or u.get("short_id") or "", "aweme_count": int(u.get("aweme_count") or 0),
            "avatar": _first_url(u.get("avatar_thumb")) or _first_url(u.get("avatar_168x168"))}


def fresh(videos, done: set[str]) -> list[dict]:
    """Video chưa làm (không tính bài ảnh), mới nhất trước theo ngày đăng."""
    return sorted((v for v in videos if v["kind"] == "video" and v["id"] not in done),
                  key=lambda v: v["create_time"], reverse=True)


def pick(videos, want: int, done: set[str]) -> list[str]:
    """Video chọn sẵn: `want` video mới nhất chưa làm. Video ghim chỉ được chọn khi nằm trong số đó theo ngày đăng."""
    return [v["id"] for v in fresh(videos, done)[:want]]


# ---------------------------------------------------------------- đăng nhập (hồ sơ Chrome)
def login_status(profile: Path) -> dict:
    """{logged_in, expires, nickname, at}: đọc file Cookies của hồ sơ, chỉ tên + hạn cookie phiên (giá trị đã mã hoá).
    Cookie còn hạn chưa chắc Douyin còn nhận: scan() báo lại nếu Douyin trả danh sách rỗng."""
    info: dict = {}
    with contextlib.suppress(OSError, ValueError):
        info = json.loads((profile / LOGIN_INFO).read_text(encoding="utf-8"))
    rows, path = [], profile / "Default" / "Cookies"
    if path.is_file():
        try:
            con = sqlite3.connect(f"file:{quote(str(path))}?mode=ro&immutable=1", uri=True)
            try:
                rows = con.execute("SELECT expires_utc, has_expires FROM cookies WHERE host_key LIKE '%douyin.com' "
                                   "AND name IN (?, ?)", SESSION_COOKIES).fetchall()
            finally:
                con.close()
        except sqlite3.Error:
            rows = []
    now = (time.time() + _CHROME_EPOCH) * 1e6
    alive = [r for r in rows if not r[1] or r[0] > now]
    exp = max((r[0] for r in alive if r[1]), default=0)
    return {"logged_in": bool(alive), "nickname": info.get("nickname", "") if alive else "", "at": info.get("at", ""),
            "expires": datetime.fromtimestamp(exp / 1e6 - _CHROME_EPOCH, timezone.utc).astimezone().isoformat(timespec="minutes")
            if exp else None}


def login_window(profile: Path, stop: Event, timeout: float = LOGIN_TIMEOUT) -> dict:
    """Mở cửa sổ Chrome (hồ sơ của Gami) ở trang Douyin để người dùng quét QR bằng app Douyin (hoặc tự xác minh captcha).
    Có phiên đăng nhập mới thì đóng cửa sổ (Chrome ghi cookie xuống hồ sơ). Cửa sổ đóng / hết giờ / stop mà hồ sơ có
    phiên đăng nhập (cũ hay mới) cũng là xong. → {"nickname"}; không có phiên nào → DouyinError."""
    reason = f"Hết {timeout / 60:.0f} phút chưa thấy đăng nhập — bấm Đăng nhập Douyin để mở lại"
    session, name = "", ""
    try:
        with chrome(profile, headless=False, url=LOGIN_URL) as cdp:
            before = _session(cdp)
            end = time.monotonic() + timeout
            while time.monotonic() < end:
                if stop.is_set():
                    reason = "Đã huỷ đăng nhập"
                    break
                if not any(t.get("type") == "page" for t in cdp.call("Target.getTargets").get("targetInfos", [])):
                    reason = "Cửa sổ đăng nhập đã đóng trước khi đăng nhập xong"
                    break
                if (now := _session(cdp)) and now != before:
                    stop.wait(4)        # để trang chạy xong các bước sau đăng nhập (cookie phụ, chuyển về trang mình)
                    break
                stop.wait(2)
            session, name = _session(cdp), _nickname(cdp)
    except ChromeClosed:                # người dùng thoát hẳn Chrome (⌘Q): cookie đã ghi xuống hồ sơ
        reason = "Cửa sổ đăng nhập đã đóng trước khi đăng nhập xong"
        session = "?" if login_status(profile)["logged_in"] else ""
    if not session:
        raise DouyinError(reason)
    old = {}
    with contextlib.suppress(OSError, ValueError):
        old = json.loads((profile / LOGIN_INFO).read_text(encoding="utf-8"))
    name = name or old.get("nickname", "")
    (profile / LOGIN_INFO).write_text(json.dumps({"nickname": name, "at": datetime.now().isoformat(timespec="minutes")},
                                                 ensure_ascii=False), encoding="utf-8")
    return {"nickname": name}


def _session(cdp: CDP) -> str:
    """Giá trị cookie phiên đăng nhập Douyin, '' nếu chưa đăng nhập."""
    return next((c["value"] for c in cdp.call("Storage.getCookies").get("cookies", [])
                 if c.get("name") in SESSION_COOKIES and c.get("value") and c.get("domain", "").endswith("douyin.com")), "")


def _nickname(cdp: CDP) -> str:
    """Tên tài khoản từ tiêu đề trang của mình ("<tên>的抖音 - 抖音"), '' nếu chưa đọc được."""
    for t in cdp.call("Target.getTargets").get("targetInfos", []):
        if t.get("type") == "page" and "douyin.com" in t.get("url", ""):
            m = re.match(r"\s*(.+?)的抖音", t.get("title") or "")
            if m:
                return m[1]
    return ""


# ---------------------------------------------------------------- đọc trang user
def scan(profile: Path, sec: str, want: int, done: set[str], progress: Callable[[dict], None] | None = None,
         stop: Event | None = None, timeout: float = SCAN_TIMEOUT, since: int = 0) -> dict:
    """Đọc video trên trang user tới khi có `want` video mới (chưa có trong done, không tính video ghim / bài ảnh) hoặc
    hết video. since > 0 (theo dõi kênh, gami/app/follows.py): đọc tới khi gặp video không ghim đăng từ mốc đó trở về
    trước (danh sách mới nhất trước) để thấy hết video mới, không dừng ở `want`.
    → {user, videos (thứ tự Douyin trả), has_more, end: all | want | since | stall | timeout | stop}."""
    stop = stop or Event()
    end_at = time.monotonic() + timeout
    for attempt in range(RETRIES + 1):
        try:
            with chrome(profile) as cdp:
                return _scan(cdp, profile, sec, want, done, progress, stop, end_at - time.monotonic(), since)
        except Blocked as e:
            if attempt == RETRIES or time.monotonic() + RETRY_WAIT[attempt] + EMPTY_WAIT_SEC > end_at:
                raise Blocked(f"{e} (đã mở lại Chrome {attempt} lần)") from None
            log.info("Douyin chặn danh sách video của %s (lần %d) — %d s nữa mở Chrome mới", sec[:24], attempt + 1,
                     RETRY_WAIT[attempt])
            if progress:
                progress({"user": {}, "scanned": 0, "fresh": 0, "retry": attempt + 1})
            if stop.wait(RETRY_WAIT[attempt]):
                return {"user": {}, "videos": [], "has_more": True, "end": "stop"}
    raise AssertionError("unreachable")


def _scan(cdp: CDP, profile: Path, sec: str, want: int, done: set[str], progress, stop: Event, timeout: float,
          since: int = 0) -> dict:
    sid = cdp.call("Target.attachToTarget", {"targetId": cdp.call("Target.createTarget", {"url": "about:blank"})["targetId"],
                                             "flatten": True})["sessionId"]
    cdp.call("Emulation.setUserAgentOverride", ua_override(), sid)
    cdp.call("Fetch.enable", {"patterns": [{"urlPattern": f"*{p}*", "requestStage": "Response"}
                                           for p in (_POST_API, _PROFILE_API)]}, sid)
    cdp.call("Page.navigate", {"url": f"{HOME}/user/{sec}"}, sid)
    user, seen, has_more, end, pages, empty = {}, {}, True, "timeout", 0, 0
    start = last = emptied = time.monotonic()
    scrolled = 0.0
    while True:
        now = time.monotonic()
        if stop.is_set():
            end = "stop"
            break
        if now - start > timeout or (not pages and (now - start > FIRST_PAGE_SEC or (empty and now - emptied > EMPTY_WAIT_SEC))):
            end = "timeout"
            break
        if pages and now - last > STALL_SEC:
            end = "stall"
            break
        if pages and now - scrolled > SCROLL_SEC:
            scrolled = now
            _scroll(cdp, sid)
        ev = cdp.event(0.5)
        if not ev or ev.get("method") != "Fetch.requestPaused":
            continue
        kind, data = _take(cdp, sid, ev["params"], sec)
        if kind == "user":
            user = data
        elif kind == "empty":
            empty, emptied = empty + 1, time.monotonic()
            log.info("Douyin trả danh sách video rỗng cho %s: HTTP %s, %s", sec[:24], ev["params"].get("responseStatusCode"),
                     data or "body rỗng")
        elif kind == "page":
            pages, last = pages + 1, time.monotonic()
            for v in data["items"]:
                seen.setdefault(v["id"], v)
            has_more = data["has_more"]
            n = sum(1 for v in fresh(seen.values(), done) if not v["pinned"])
            if progress:
                progress({"user": user, "scanned": len(seen), "fresh": n, "retry": 0})
            if since and has_more and any(not v["pinned"] and v["create_time"] <= since for v in data["items"]):
                end = "since"
                break
            if not has_more or (n >= want and not since):
                end = "want" if has_more else "all"
                break
    if not pages and end != "stop":
        _blocked(cdp, sid, profile, empty)
    return {"user": user, "videos": list(seen.values()), "has_more": has_more, "end": end}


def _take(cdp: CDP, sid: str, p: dict, sec: str) -> tuple[str, dict | str | None]:
    """Đọc body của response bị chặn rồi cho request đi tiếp.
    → ("user", thông tin user) | ("page", trang video) | ("empty", đầu body) bị chặn / rỗng | ("skip", None) của user khác."""
    try:
        body = cdp.call("Fetch.getResponseBody", {"requestId": p["requestId"]}, sid)
    except CDPError:
        body = {}
    with contextlib.suppress(CDPError):
        cdp.call("Fetch.continueRequest", {"requestId": p["requestId"]}, sid)
    text = body.get("body") or ""
    if body.get("base64Encoded"):
        text = base64.b64decode(text).decode("utf-8", "replace")
    try:
        data = json.loads(text) if text.strip() else None
    except ValueError:
        data = None
    u = urlsplit(p["request"]["url"])
    if (parse_qs(u.query).get("sec_user_id") or [""])[0] != sec:
        return "skip", None             # trang khác gọi API (video gợi ý, user khác…)
    if _PROFILE_API in u.path:
        return ("user", parse_user(data, sec)) if isinstance(data, dict) and data.get("user") else ("skip", None)
    if not isinstance(data, dict) or "aweme_list" not in data:     # 403 "Sign Invalid" / body rỗng / bị chặn tạm
        return "empty", (text.strip()[:160] or None)
    return "page", parse_page(data)


def _scroll(cdp: CDP, sid: str) -> None:
    cdp.call("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": 640, "y": 1000, "deltaX": 0, "deltaY": 2400}, sid)
    cdp.call("Runtime.evaluate", {"expression": _SCROLL_JS}, sid)


def _blocked(cdp: CDP, sid: str, profile: Path, empty: int) -> None:
    """Không đọc được trang video nào: nói rõ lý do."""
    if not login_status(profile)["logged_in"]:
        raise NeedLogin("Chưa đăng nhập Douyin — Douyin chỉ cho xem danh sách video của user khi đã đăng nhập")
    try:
        captcha = cdp.call("Runtime.evaluate", {"expression": _CAPTCHA_JS, "returnByValue": True}, sid)
    except DouyinError:
        captcha = {}
    if (captcha.get("result") or {}).get("value"):
        raise DouyinError("Douyin đòi xác minh (captcha) — bấm “Đăng nhập Douyin”, tự xác minh trong cửa sổ Chrome rồi thử lại")
    if empty:
        raise Blocked("Douyin không trả danh sách video (bị chặn tạm, hoặc phiên đăng nhập đã hết hạn) — thử lại sau "
                      "ít phút, vẫn lỗi thì bấm “Đăng nhập Douyin”")
    raise DouyinError("Trang user Douyin không tải danh sách video — link sai hoặc mạng chậm, thử lại sau")


def ua_override() -> dict:
    """UA + client hints như Chrome thật (headless tự khai "HeadlessChrome" trong client hints)."""
    ua = chrome_ua()
    major = re.search(r"Chrome/(\d+)", ua)[1]
    brands = [{"brand": "Google Chrome", "version": major}, {"brand": "Chromium", "version": major},
              {"brand": "Not.A/Brand", "version": "99"}]
    return {"userAgent": ua, "acceptLanguage": "zh-CN,zh", "platform": "MacIntel", "userAgentMetadata": {
        "brands": brands, "fullVersionList": [{**b, "version": b["version"] + ".0.0.0"} for b in brands],
        "platform": "macOS", "platformVersion": "15.0.0", "architecture": "arm", "model": "", "mobile": False,
        "bitness": "64", "wow64": False}}


# ---------------------------------------------------------------- Chrome + DevTools
class CDP:
    """Client DevTools Protocol tối giản (websockets đồng bộ): call() chờ đúng câu trả lời, sự kiện đến trong lúc chờ
    xếp hàng cho event()."""

    def __init__(self, ws):
        self.ws, self._id, self.events = ws, 0, deque()

    def call(self, method: str, params: dict | None = None, session: str | None = None, timeout: float = 30) -> dict:
        self._id += 1
        mid = self._id
        msg = {"id": mid, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        try:
            self.ws.send(json.dumps(msg))
        except WebSocketException:
            raise ChromeClosed("Chrome đã đóng") from None
        end = time.monotonic() + timeout
        while True:
            m = self._recv(end - time.monotonic())
            if m is None:
                raise DouyinError(f"Chrome không trả lời ({method})")
            if m.get("id") == mid:
                if "error" in m:
                    raise CDPError(f"{method}: {m['error'].get('message')}")
                return m.get("result") or {}
            if "method" in m:
                self.events.append(m)

    def event(self, timeout: float) -> dict | None:
        if self.events:
            return self.events.popleft()
        m = self._recv(timeout)
        return m if m and "method" in m else None

    def _recv(self, timeout: float) -> dict | None:
        try:
            return json.loads(self.ws.recv(timeout=max(timeout, 0)))
        except TimeoutError:
            return None
        except WebSocketException:
            raise ChromeClosed("Chrome đã đóng") from None


@contextlib.contextmanager
def chrome(profile: Path, headless: bool = True, url: str = "about:blank", args: Sequence[str] = (),
           block: str = _BLOCK_MEDIA) -> Iterator[CDP]:
    """Mở Chrome với hồ sơ `profile`, trả client CDP nối vào trình duyệt. Ra khỏi khối: đóng êm (Chrome ghi cookie
    xuống hồ sơ) rồi dừng cả nhóm tiến trình. `args`: cờ thêm (vd. --proxy-server của kênh web, gami/web_post.py).
    block: CDN video chặn DNS khi chạy headless (chỉ đọc trang)."""
    if not Path(CHROME).is_file():
        raise DouyinError(f"Không thấy Chrome ở {CHROME} (đặt CHROMIUM_PATH)")
    profile.mkdir(parents=True, exist_ok=True)
    _free(profile)
    port_file = profile / "DevToolsActivePort"
    port_file.unlink(missing_ok=True)
    mode = (["--headless", "--disable-gpu", "--mute-audio", f"--host-resolver-rules={block}", "--window-size=1280,2000"]
            if headless else ["--window-size=1000,860", "--new-window"])
    cmd = [CHROME, *mode, *(["--use-mock-keychain"] if sys.platform == "darwin" else []), f"--user-data-dir={profile}",
           "--remote-debugging-port=0", "--disable-blink-features=AutomationControlled", "--no-first-run",
           "--no-default-browser-check", "--disable-search-engine-choice-screen", *args, url]
    p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        with connect(_devtools_url(p, port_file), max_size=None, open_timeout=10, proxy=None) as ws:
            cdp = CDP(ws)
            yield cdp
            with contextlib.suppress(DouyinError):
                cdp.call("Browser.close", timeout=5)
        with contextlib.suppress(subprocess.TimeoutExpired):
            p.wait(timeout=10)
    finally:
        _kill(p)


def _devtools_url(p: subprocess.Popen, port_file: Path, timeout: float = 20) -> str:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if (rc := p.poll()) is not None:
            raise DouyinError(f"Chrome thoát ngay khi mở (mã {rc}; hồ sơ {port_file.parent.name} đang bị Chrome khác giữ?)")
        with contextlib.suppress(OSError, ValueError):
            port, path = port_file.read_text().split("\n")[:2]
            if port.strip().isdigit() and path.startswith("/devtools/"):
                return f"ws://127.0.0.1:{port.strip()}{path.strip()}"
        time.sleep(0.1)
    raise DouyinError("Chrome không mở cổng DevTools")


def _free(profile: Path) -> None:
    """Chrome cũ còn giữ hồ sơ (app tắt khi cửa sổ đăng nhập đang mở) → tắt nó, vì Chrome mới mở cùng hồ sơ chỉ chuyển
    URL cho Chrome cũ rồi thoát. Chỉ tắt đúng tiến trình Chrome của hồ sơ này (pid có thể đã bị tiến trình khác dùng lại)."""
    try:
        pid = os.readlink(profile / "SingletonLock").rsplit("-", 1)[-1]       # "<tên máy>-<pid>"
    except OSError:
        return
    if pid.isdigit():
        r = subprocess.run(["ps", "-o", "command=", "-p", pid], capture_output=True, text=True)
        if f"--user-data-dir={profile}" in r.stdout:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(int(pid), signal.SIGTERM)
                for _ in range(50):
                    time.sleep(0.1)
                    os.kill(int(pid), 0)        # hết tiến trình → ProcessLookupError
                os.kill(int(pid), signal.SIGKILL)
    for name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
        with contextlib.suppress(OSError):
            (profile / name).unlink()


def _kill(p: subprocess.Popen) -> None:
    """Dừng cả nhóm tiến trình Chrome (renderer, GPU…), không để sót tiến trình con."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(p.pid, signal.SIGKILL)
    p.wait()
