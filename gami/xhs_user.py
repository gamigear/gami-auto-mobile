"""Trang user Xiaohongshu (rednote) → danh sách bài, và tải video của bài: cho theo dõi kênh (gami/app/follows.py) và
việc "Từ link" với link bài XHS (gami/app/krillin_jobs.py).

- Từ IP Việt Nam xiaohongshu.com chuyển sang rednote.com (cùng dữ liệu, cùng app 小红书). Khách chưa đăng nhập chỉ thấy
  trang đầu với mã bài bị xoá trắng ("登录即可查看 Ta 的笔记"), trang kế trả -101 "无登录信息", trang bài trả 404 — nên
  Gami giữ một hồ sơ Chrome riêng (<GAMI_DATA_DIR>/xhs-chrome) đăng nhập 1 lần bằng quét QR với app 小红书
  (login_window), sau đó Chrome headless dùng lại hồ sơ đó (giống gami/douyin_user.py, dùng chung client DevTools).
- Khách cũng có cookie web_session (phiên khách), nên "đã đăng nhập" = lúc đăng nhập API /user/me trả tài khoản thật
  (ghi user_id vào gami-login.json) và cookie web_session còn hạn. rednote báo hết phiên (-101 / guest) khi đọc trang
  thì xoá user_id → login_status báo chưa đăng nhập.
- Danh sách bài: trang user tự gọi API /api/sns/web/v1/user_posted (trang tự ký x-s); Gami chặn response
  (Fetch.requestPaused) để đọc JSON, cuộn trang cho trang tự tải trang kế (cursor). Trang đầu có thể nằm sẵn trong
  window.__INITIAL_STATE__ (render phía server) thay vì qua API: đọc cả hai.
- Mỗi bài có xsec_token: mở trang bài phải kèm token (thiếu thì 404). Giờ đăng: trường time (ms); thiếu thì lấy từ mã
  bài (ObjectId: 8 ký tự hex đầu là giờ tạo, unix).
- Tải video: mở trang bài bằng hồ sơ đã đăng nhập, đọc luồng video (h264 trước) trong __INITIAL_STATE__ rồi tải thẳng
  từ CDN bằng HTTP (CDN không cần cookie; link video gốc originVideoKey thì CDN trả 403). yt-dlp không dùng được: không
  có cookie đăng nhập.
"""

from __future__ import annotations

import base64
import contextlib
import json
import re
import sqlite3
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
from typing import Callable
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit

from .douyin_user import _CHROME_EPOCH, CDP, CDPError, ChromeClosed, DouyinError, NeedLogin, chrome, ua_override
from .source_video import chrome_ua

HOME = "https://www.rednote.com"
LOGIN_URL = HOME + "/explore"
HOSTS = ("xiaohongshu.com", "rednote.com", "xhslink.com")
LOGIN_TIMEOUT = 300
SCAN_TIMEOUT = 180
FIRST_PAGE_SEC = 40
STALL_SEC = 25
SCROLL_SEC = 2.5
NOTE_TIMEOUT = 45
DOWNLOAD_TIMEOUT = 600
CURL = "/usr/bin/curl"
SESSION_COOKIE = "web_session"
LOGIN_INFO = "gami-login.json"
_POSTED_API = "/api/sns/web/v1/user_posted"
_ME_API = "/api/sns/web/v2/user/me"
# đọc trang không cần byte video / ảnh lớn
_BLOCK_MEDIA = "MAP sns-v*.rednotecdn.com ~NOTFOUND, MAP sns-video-*.xhscdn.com ~NOTFOUND, MAP *.douyinvod.com ~NOTFOUND"
_ID = re.compile(r"[0-9a-f]{24}")
_STATE_JS = ("(() => { const s = [...document.scripts].find(e => /^\\s*window\\.__INITIAL_STATE__\\s*=/.test(e.textContent));"
             " return s ? s.textContent : ''; })()")
_SCROLL_JS = "window.scrollTo(0, document.body.scrollHeight)"
_LOGIN_BTN_JS = ("(() => { const e = document.querySelector('.side-bar-component.login-btn, .login-btn');"
                 " if (!e) return null; const r = e.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; })()")
_CAPTCHA_JS = "!!document.querySelector('.red-captcha-slider, #red-captcha, [class*=captcha]') || /\\/website-login\\/captcha/.test(location.href)"
_CODECS = ("h264", "h265", "av1", "h266")
# Bài trong kho dữ liệu đang chạy của trang (bản SSR có lúc không kèm bài, trang tải sau bằng API): {note, user} như SSR
_LIVE_NOTE_JS = ("(() => { try { const s = window.__INITIAL_STATE__, u = x => x && x.__v_isRef ? x._rawValue : x;"
                 " const d = (u(s.note.noteDetailMap) || {})[%(nid)s], n = d && u(d.note); if (!n || !n.type) return '';"
                 " return JSON.stringify({note: {noteDetailMap: {[%(nid)s]: {note: n}}}, user: {loggedIn: u(s.user.loggedIn)}},"
                 " (k, v) => v && typeof v === 'object' && v.__v_isRef ? v._rawValue : v); } catch (e) { return ''; } })()")


class XhsError(DouyinError):
    pass


class XhsNeedLogin(XhsError, NeedLogin):
    pass


# ---------------------------------------------------------------- link + dữ liệu
def _parts(url: str) -> tuple[str, str]:
    p = urlsplit(url if "://" in url else "https://" + url)
    return (p.hostname or "").lower(), p.path


def is_xhs(url: str) -> bool:
    host = _parts(url)[0]
    return any(host == h or host.endswith("." + h) for h in HOSTS)


def _full_host(url: str) -> bool:
    host = _parts(url)[0]
    return any(host == h or host.endswith("." + h) for h in ("xiaohongshu.com", "rednote.com"))


def user_id(url: str) -> str:
    """Mã user của link trang user (xiaohongshu.com / rednote.com /user/profile/<mã>), '' nếu không phải."""
    if not _full_host(url):
        return ""
    m = re.fullmatch(r"/user/profile/([0-9a-f]{24})/?", _parts(url)[1])
    return m[1] if m else ""


def note_id(url: str) -> str:
    """Mã bài của link bài (/explore/<mã>, /discovery/item/<mã>, /user/profile/<user>/<mã>), '' nếu không phải."""
    if not _full_host(url):
        return ""
    m = re.match(r"/(?:explore|discovery/item|user/profile/[0-9a-f]{24})/([0-9a-f]{24})(?:/|$)", _parts(url)[1])
    return m[1] if m else ""


def token_of(url: str) -> str:
    return (parse_qs(urlsplit(url).query).get("xsec_token") or [""])[0]


def note_url(nid: str, token: str = "", source: str = "pc_user") -> str:
    return f"{HOME}/explore/{nid}" + (f"?{urlencode({'xsec_token': token, 'xsec_source': source})}" if token else "")


def user_url(uid: str, token: str = "") -> str:
    return f"{HOME}/user/profile/{uid}" + (f"?{urlencode({'xsec_token': token, 'xsec_source': 'pc_note'})}" if token else "")


def expand(url: str, hops: int = 4) -> str:
    """Link rút gọn xhslink.com → link đầy đủ (kèm xsec_token): chỉ đọc chuyển hướng (curl, xem download()), không tải
    trang. Không mở được thì trả lại link cũ. Trang đăng nhập / xác minh kẹp link thật trong tham số thì lấy link đó."""
    for _ in range(hops):
        if not is_xhs(url) or _full_host(url):
            break
        try:
            r = subprocess.run([CURL, "-s", "-o", "/dev/null", "--max-time", "10", "-A", chrome_ua(), "-w", "%{redirect_url}",
                                url], capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            break
        if r.returncode or not r.stdout.strip():
            break
        url = urljoin(url, r.stdout.strip())
    if _full_host(url) and not (note_id(url) or user_id(url)):
        url = next((v for vs in parse_qs(urlsplit(url).query).values() for v in vs if note_id(v) or user_id(v)), url)
    return url


def note_time(nid: str) -> int:
    """Giờ tạo bài (unix) từ mã bài (ObjectId: 8 hex đầu), 0 nếu mã lạ."""
    return int(nid[:8], 16) if _ID.fullmatch(nid or "") else 0


def _cover(c) -> str:
    if not isinstance(c, dict):
        return ""
    for k in ("url_default", "urlDefault", "url_pre", "urlPre", "url"):
        if c.get(k):
            return c[k]
    return next((i.get("url") for i in c.get("info_list") or c.get("infoList") or [] if i.get("url")), "")


def parse_note(n: dict) -> dict:
    """Bài trong danh sách (API user_posted: snake_case; __INITIAL_STATE__: camelCase, lồng trong noteCard)."""
    n = n.get("noteCard") or n.get("note_card") or n
    nid = str(n.get("note_id") or n.get("noteId") or n.get("id") or "")
    token = n.get("xsec_token") or n.get("xsecToken") or ""
    inter = n.get("interact_info") or n.get("interactInfo") or {}
    return {"id": nid, "url": note_url(nid, token), "kind": "video" if n.get("type") == "video" else "images",
            "desc": (n.get("display_title") or n.get("displayTitle") or n.get("title") or "").strip(),
            "create_time": int((n.get("time") or 0) / 1000) or note_time(nid), "duration": 0, "pinned": bool(inter.get("sticky")), "cover": _cover(n.get("cover")),
            "token": token}


def parse_page(d: dict) -> dict:
    """Response user_posted → {items, has_more, cursor}. Bài khách xem (mã bị xoá trắng) bỏ qua."""
    data = d.get("data") or {}
    items = [parse_note(n) for n in data.get("notes") or [] if isinstance(n, dict)]
    return {"items": [v for v in items if _ID.fullmatch(v["id"])], "has_more": bool(data.get("has_more")),
            "cursor": data.get("cursor") or "", "blank": sum(1 for v in items if not v["id"])}


def parse_user(info: dict, uid: str) -> dict:
    """userPageData của __INITIAL_STATE__ (hoặc data của API user/otherinfo) → thông tin user."""
    b = info.get("basicInfo") or info.get("basic_info") or {}
    return {"user_id": uid, "nickname": b.get("nickname") or "", "red_id": str(b.get("redId") or b.get("red_id") or ""),
            "avatar": b.get("images") or b.get("imageb") or "", "note_count": int(info.get("posted") or 0)}


def _state(text: str) -> dict:
    """Nội dung thẻ <script>window.__INITIAL_STATE__=…</script> → dict (JS có `undefined`)."""
    m = re.match(r"\s*window\.__INITIAL_STATE__\s*=\s*(.*?);?\s*$", text or "", re.S)
    if not m:
        return {}
    js = re.sub(r"(?<=[:\[,])\s*undefined(?=\s*[,}\]])", "null", m[1])
    js = re.sub(r"new (?:Set|Map)\((\[.*?\])\)", r"\1", js)       # originalCommentIds: new Set([])
    try:
        return json.loads(js)
    except ValueError:
        return {}


def _unref(v):
    """Giá trị ref của Vue trong state render sẵn ({"_value": …} / {"_rawValue": …}) → giá trị thật."""
    while isinstance(v, dict) and ("_rawValue" in v or "_value" in v):
        v = v.get("_rawValue", v.get("_value"))
    return v


def state_page(st: dict, uid: str) -> tuple[dict, dict | None, bool | None]:
    """__INITIAL_STATE__ trang user → (user, trang bài đầu hoặc None, đã đăng nhập: True/False/None không rõ)."""
    u = st.get("user") or {}
    info = _unref(u.get("userPageData")) or {}
    user = parse_user(info, uid) if isinstance(info, dict) else {}
    notes, queries = _unref(u.get("notes")) or [], _unref(u.get("noteQueries")) or []
    first = notes[0] if notes and isinstance(notes[0], list) else None
    page = None
    if first is not None:
        q = queries[0] if queries and isinstance(queries[0], dict) else {}
        items = [parse_note(n) for n in first if isinstance(n, dict)]
        page = {"items": [v for v in items if _ID.fullmatch(v["id"])], "has_more": bool(q.get("hasMore", True)),
                "cursor": q.get("cursor") or "", "blank": sum(1 for v in items if not v["id"])}
    logged = _unref(u.get("loggedIn"))
    return user, page, logged if isinstance(logged, bool) else None


def fresh(videos, done: set[str]) -> list[dict]:
    """Bài video chưa làm (không tính bài ảnh), mới nhất trước."""
    return sorted((v for v in videos if v["kind"] == "video" and v["id"] not in done),
                  key=lambda v: v["create_time"], reverse=True)


# ---------------------------------------------------------------- đăng nhập (hồ sơ Chrome)
def _info(profile: Path) -> dict:
    with contextlib.suppress(OSError, ValueError):
        d = json.loads((profile / LOGIN_INFO).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    return {}


def _write_info(profile: Path, **fields) -> None:
    profile.mkdir(parents=True, exist_ok=True)
    (profile / LOGIN_INFO).write_text(json.dumps({**_info(profile), **fields}, ensure_ascii=False), encoding="utf-8")


def logged_out(profile: Path) -> None:
    """rednote báo phiên đã hết: quên tài khoản (giữ tên để giao diện nhắc đăng nhập lại)."""
    if _info(profile).get("user_id"):
        _write_info(profile, user_id="", expired_at=datetime.now().isoformat(timespec="minutes"))


def login_status(profile: Path) -> dict:
    """{logged_in, expires, nickname, at}: tài khoản ghi lúc đăng nhập + hạn cookie web_session trong file Cookies
    của hồ sơ (chỉ đọc tên + hạn, giá trị đã mã hoá)."""
    info, rows, path = _info(profile), [], profile / "Default" / "Cookies"
    if path.is_file():
        try:
            con = sqlite3.connect(f"file:{quote(str(path))}?mode=ro&immutable=1", uri=True)
            try:
                rows = con.execute("SELECT expires_utc, has_expires FROM cookies WHERE (host_key LIKE '%rednote.com' "
                                   "OR host_key LIKE '%xiaohongshu.com') AND name = ?", (SESSION_COOKIE,)).fetchall()
            finally:
                con.close()
        except sqlite3.Error:
            rows = []
    now = (time.time() + _CHROME_EPOCH) * 1e6
    alive = [r for r in rows if not r[1] or r[0] > now]
    exp = max((r[0] for r in alive if r[1]), default=0)
    ok = bool(alive) and bool(info.get("user_id"))
    return {"logged_in": ok, "nickname": info.get("nickname", ""), "at": info.get("at", ""),
            "expired": bool(info.get("expired_at")) and not ok,
            "expires": datetime.fromtimestamp(exp / 1e6 - _CHROME_EPOCH, timezone.utc).astimezone().isoformat(timespec="minutes")
            if exp and ok else None}


def login_window(profile: Path, stop: Event, timeout: float = LOGIN_TIMEOUT) -> dict:
    """Mở cửa sổ Chrome (hồ sơ của Gami) ở rednote.com, tự bấm "Đăng nhập" cho hiện mã QR để người dùng quét bằng app
    小红书. Thấy /user/me trả tài khoản thật (không phải khách) thì đóng cửa sổ. → {"nickname", "user_id"}."""
    reason = f"Hết {timeout / 60:.0f} phút chưa thấy đăng nhập — bấm Đăng nhập rednote để mở lại"
    me: dict = {}
    try:
        with chrome(profile, headless=False, url="about:blank") as cdp:
            sid = _page_session(cdp)
            cdp.call("Fetch.enable", {"patterns": [{"urlPattern": f"*{_ME_API}*", "requestStage": "Response"}]}, sid)
            cdp.call("Page.navigate", {"url": LOGIN_URL}, sid)
            end, clicked, opened = time.monotonic() + timeout, False, time.monotonic()
            while time.monotonic() < end and not me:
                if stop.is_set():
                    reason = "Đã huỷ đăng nhập"
                    break
                if not any(t.get("type") == "page" for t in cdp.call("Target.getTargets").get("targetInfos", [])):
                    reason = "Cửa sổ đăng nhập đã đóng trước khi đăng nhập xong"
                    break
                ev = cdp.event(1)
                if ev and ev.get("method") == "Fetch.requestPaused" and ev.get("sessionId") in (sid, None):
                    d = _body(cdp, sid, ev["params"])
                    data = (d or {}).get("data") or {}
                    if d and d.get("success") and data.get("user_id") and not data.get("guest"):
                        me = data
                    elif d and data.get("guest") and not clicked and time.monotonic() - opened > 3:
                        clicked = _click_login(cdp, sid)
                elif not clicked and time.monotonic() - opened > 8:
                    clicked = _click_login(cdp, sid)
            if me:
                stop.wait(3)            # để trang ghi xong cookie sau đăng nhập
    except ChromeClosed:
        reason = "Cửa sổ đăng nhập đã đóng trước khi đăng nhập xong"
    if not me:
        raise XhsError(reason)
    name = me.get("nickname") or ""
    _write_info(profile, user_id=me["user_id"], nickname=name, red_id=str(me.get("red_id") or ""),
                at=datetime.now().isoformat(timespec="minutes"), expired_at="")
    return {"nickname": name, "user_id": me["user_id"]}


def _page_session(cdp: CDP) -> str:
    """Gắn vào tab đang mở (cửa sổ có giao diện) → sessionId."""
    for _ in range(50):
        t = next((t for t in cdp.call("Target.getTargets").get("targetInfos", []) if t.get("type") == "page"), None)
        if t:
            return cdp.call("Target.attachToTarget", {"targetId": t["targetId"], "flatten": True})["sessionId"]
        time.sleep(0.1)
    tid = cdp.call("Target.createTarget", {"url": "about:blank"})["targetId"]
    return cdp.call("Target.attachToTarget", {"targetId": tid, "flatten": True})["sessionId"]


def _click_login(cdp: CDP, sid: str) -> bool:
    """Bấm nút "Đăng nhập" ở thanh bên cho hiện hộp quét QR (click bằng JS không ăn, phải giả chuột)."""
    try:
        r = cdp.call("Runtime.evaluate", {"expression": _LOGIN_BTN_JS, "returnByValue": True}, sid)
        xy = (r.get("result") or {}).get("value")
        if not xy:
            return False
        for kind in ("mousePressed", "mouseReleased"):
            cdp.call("Input.dispatchMouseEvent", {"type": kind, "x": xy[0], "y": xy[1], "button": "left", "clickCount": 1}, sid)
        return True
    except CDPError:
        return False


def _body(cdp: CDP, sid: str, p: dict) -> dict | None:
    """Body JSON của response bị chặn (rồi cho request đi tiếp). Preflight / body rỗng → None."""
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
        d = json.loads(text) if text.strip() else None
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


# ---------------------------------------------------------------- đọc trang user
def scan(profile: Path, uid: str, want: int, done: set[str], progress: Callable[[dict], None] | None = None,
         stop: Event | None = None, timeout: float = SCAN_TIMEOUT, since: int = 0, token: str = "") -> dict:
    """Đọc bài trên trang user tới khi có `want` video mới (chưa có trong done) hoặc hết bài; since > 0: đọc tới khi gặp
    bài không ghim tạo từ mốc đó trở về trước. → {user, videos, has_more, end: all | want | since | stall | timeout | stop}."""
    with chrome(profile, block=_BLOCK_MEDIA) as cdp:
        return _scan(cdp, profile, uid, want, done, progress, stop or Event(), timeout, since, token)


def _scan(cdp: CDP, profile: Path, uid: str, want: int, done: set[str], progress, stop: Event, timeout: float,
          since: int = 0, token: str = "") -> dict:
    sid = cdp.call("Target.attachToTarget", {"targetId": cdp.call("Target.createTarget", {"url": "about:blank"})["targetId"],
                                             "flatten": True})["sessionId"]
    cdp.call("Emulation.setUserAgentOverride", ua_override(), sid)
    cdp.call("Fetch.enable", {"patterns": [{"urlPattern": f"*{p}*", "requestStage": "Response"}
                                           for p in (_POSTED_API, _ME_API)]}, sid)
    cdp.call("Page.navigate", {"url": user_url(uid, token)}, sid)
    user, seen, has_more, end, pages, blank, guest = {}, {}, True, "timeout", 0, 0, False
    start = last = time.monotonic()
    scrolled, tried, state_read = 0.0, 0.0, False

    def add(page: dict) -> bool:
        """Thêm 1 trang bài → True nếu đủ (dừng đọc)."""
        nonlocal pages, last, has_more, end, blank
        pages, last, blank = pages + 1, time.monotonic(), blank + page["blank"]
        for v in page["items"]:
            seen.setdefault(v["id"], v)
        has_more = page["has_more"] and bool(page["items"] or page["blank"])
        n = sum(1 for v in fresh(seen.values(), done) if not v["pinned"])
        if progress:
            progress({"user": user, "scanned": len(seen), "fresh": n})
        if since and has_more and any(not v["pinned"] and v["create_time"] <= since for v in page["items"]):
            end = "since"
            return True
        if not has_more or (n >= want and not since):
            end = "want" if has_more else "all"
            return True
        return False

    while True:
        now = time.monotonic()
        if stop.is_set():
            end = "stop"
            break
        if now - start > timeout or (not pages and now - start > FIRST_PAGE_SEC):
            end = "timeout"
            break
        if pages and now - last > STALL_SEC:
            end = "stall"
            break
        if pages and now - scrolled > SCROLL_SEC:
            scrolled = now
            with contextlib.suppress(CDPError):
                cdp.call("Runtime.evaluate", {"expression": _SCROLL_JS}, sid)
        ev = cdp.event(0.5)
        paused = bool(ev) and ev.get("method") == "Fetch.requestPaused"
        # trang đầu render sẵn trong __INITIAL_STATE__: đọc trước mọi trang API (trang tự gọi trang 2 ngay khi mở)
        if not state_read and (paused or time.monotonic() - tried > 1):
            tried = time.monotonic()
            st = _eval(cdp, sid, _STATE_JS)
            if st:
                state_read = True
                user, page, logged = state_page(_state(st), uid)
                if logged is False:
                    guest = True
                    break
                if page and (page["items"] or page["blank"] or not page["has_more"]) and add(page):
                    break
        if not paused:
            continue
        u = urlsplit(ev["params"]["request"]["url"])
        d = _body(cdp, sid, ev["params"])
        if d is None:
            continue
        if _ME_API in u.path:
            if (d.get("data") or {}).get("guest") or d.get("code") == -101:
                guest = True
                break
            continue
        if (parse_qs(u.query).get("user_id") or [""])[0] != uid:
            continue                    # danh sách của user khác
        if d.get("code") == -101:
            guest = True
            break
        if not d.get("success"):
            raise XhsError(f"rednote không trả danh sách bài ({d.get('code')}: {d.get('msg') or 'lỗi'})")
        if add(parse_page(d)):
            break
    if guest or (pages and not seen and blank):
        logged_out(profile)
        raise XhsNeedLogin("Phiên đăng nhập rednote đã hết — bấm “Đăng nhập rednote” để quét QR lại")
    if not pages and end != "stop":
        _blocked(cdp, sid, profile)
    return {"user": user, "videos": list(seen.values()), "has_more": has_more, "end": end}


def _eval(cdp: CDP, sid: str, expr: str):
    try:
        return (cdp.call("Runtime.evaluate", {"expression": expr, "returnByValue": True}, sid).get("result") or {}).get("value")
    except CDPError:
        return None


def _blocked(cdp: CDP, sid: str, profile: Path) -> None:
    if not login_status(profile)["logged_in"]:
        raise XhsNeedLogin("Chưa đăng nhập rednote — rednote chỉ cho xem danh sách bài của user khi đã đăng nhập")
    if _eval(cdp, sid, _CAPTCHA_JS):
        raise XhsError("rednote đòi xác minh (captcha) — bấm “Đăng nhập rednote”, tự xác minh trong cửa sổ Chrome rồi thử lại")
    raise XhsError("Trang user rednote không tải danh sách bài — link sai, user ẩn bài, hoặc mạng chậm; thử lại sau")


# ---------------------------------------------------------------- trang bài + tải video
def note(profile: Path, url: str, timeout: float = NOTE_TIMEOUT) -> dict:
    """Mở trang bài (kèm xsec_token của link) bằng hồ sơ đã đăng nhập → {id, kind, title, desc, text, time, streams}.
    streams: link video tốt nhất trước (h264 trước, độ phân giải cao trước)."""
    nid = note_id(url)
    if not nid and is_xhs(url):         # link rút gọn xhslink.com
        url = expand(url)
        nid = note_id(url)
    if not nid:
        raise XhsError(f"Không phải link bài Xiaohongshu: {url[:120]}")
    with chrome(profile, block=_BLOCK_MEDIA) as cdp:
        sid = cdp.call("Target.attachToTarget", {"targetId": cdp.call("Target.createTarget", {"url": "about:blank"})["targetId"],
                                                 "flatten": True})["sessionId"]
        cdp.call("Emulation.setUserAgentOverride", ua_override(), sid)
        cdp.call("Page.navigate", {"url": note_url(nid, token_of(url), (parse_qs(urlsplit(url).query).get("xsec_source")
                                                                         or ["pc_user"])[0])}, sid)
        end, n, logged = time.monotonic() + timeout, None, None
        while time.monotonic() < end:
            time.sleep(1)
            st = _state(_eval(cdp, sid, _STATE_JS) or "")
            n = note_detail(st, nid) if st else None
            if not n:
                with contextlib.suppress(ValueError):
                    st = json.loads(_eval(cdp, sid, _LIVE_NOTE_JS % {"nid": json.dumps(nid)}) or "null") or st
                n = note_detail(st, nid) if st else None
            if st:
                logged = _unref((st.get("user") or {}).get("loggedIn"))
            if n:
                break
        if not n:
            if logged is False:
                logged_out(profile)
                raise XhsNeedLogin("Chưa đăng nhập rednote (hoặc phiên đã hết) — bấm “Đăng nhập rednote” rồi thử lại")
            if _eval(cdp, sid, _CAPTCHA_JS):
                raise XhsError("rednote đòi xác minh (captcha) — bấm “Đăng nhập rednote”, tự xác minh trong cửa sổ Chrome")
            raise XhsError("Không mở được bài rednote (bài đã xoá / riêng tư, hoặc link thiếu xsec_token)")
    return n


def note_detail(st: dict, nid: str) -> dict | None:
    """__INITIAL_STATE__ trang bài → thông tin bài, None nếu chưa có."""
    m = _unref((st.get("note") or {}).get("noteDetailMap")) or {}
    n = ((m.get(nid) or {}).get("note")) if isinstance(m, dict) else None
    if not isinstance(n, dict) or not (n.get("noteId") or n.get("type")):
        return None
    title, desc = (n.get("title") or "").strip(), (n.get("desc") or "").strip()
    v = n.get("video") or {}
    media = (v.get("media") or {}).get("stream") or {}
    streams = []
    # khoá luồng có lúc là tên codec (h264…), có lúc bị đổi thành mã lạ (EF4…, vẫn là mp4 h264): lấy cả, codec quen trước
    for codec in [*_CODECS, *sorted(k for k in media if k not in _CODECS)]:
        for s in sorted((x for x in media.get(codec) or [] if isinstance(x, dict)),
                        key=lambda s: (s.get("height") or 0) * (s.get("width") or 0), reverse=True):
            streams += [u for u in [s.get("masterUrl"), *(s.get("backupUrls") or [])] if u]
    text = title if not desc or desc.startswith(title) else f"{title}\n{desc}" if title else desc
    return {"id": nid, "kind": "video" if n.get("type") == "video" else "images", "title": title, "desc": desc,
            "text": text, "time": int((n.get("time") or 0) / 1000) or note_time(nid), "streams": list(dict.fromkeys(streams)),
            "duration": (v.get("capa") or {}).get("duration") or 0, "user": ((n.get("user") or {}).get("nickname") or "")}


def download(profile: Path, url: str, dest: Path, info: dict | None = None) -> dict:
    """Tải video của bài về dest (ghi file tạm rồi đổi tên) → thông tin bài (note()). Lỗi → XhsError.
    Tải bằng curl ở tiến trình riêng như helper Douyin: kết nối CDN rednote ngay trong tiến trình Gami có lúc làm macOS
    nạp libnetworkextension vào tiến trình, từ đó mọi lần mở tiến trình con (ffmpeg, Chrome…) chết SIGSEGV ngay khi fork."""
    n = info or note(profile, url)
    if n["kind"] != "video" or not n["streams"]:
        raise XhsError("Bài rednote này là bài ảnh, không có video")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp, err = dest.with_name(dest.stem + ".part.mp4"), ""
    for s in n["streams"]:
        try:
            r = subprocess.run([CURL, "-fsSL", "--connect-timeout", "30", "--max-time", str(DOWNLOAD_TIMEOUT),
                                "-A", chrome_ua(), "-e", HOME + "/", "-o", str(tmp), s],
                               capture_output=True, text=True, timeout=DOWNLOAD_TIMEOUT + 30)
            if r.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 10_000:
                tmp.replace(dest)
                return n
            err = (r.stderr.strip().splitlines() or [f"curl mã {r.returncode}"])[-1].removeprefix("curl: ") \
                if r.returncode else "file tải về rỗng"
        except subprocess.TimeoutExpired:
            err = f"tải quá {DOWNLOAD_TIMEOUT // 60} phút"
        except OSError as e:
            err = str(e)
        tmp.unlink(missing_ok=True)
    raise XhsError(f"Không tải được video rednote ({err})")
