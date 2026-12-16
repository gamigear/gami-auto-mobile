"""Trang TikTok công khai trên web: danh sách video của một kênh, chi tiết một video. Dùng cho việc Claude kiểm tra
bài đã lên chưa (gami/browser_mcp.py, gami/app/web_check.py).

- Chrome headless ẩn danh (hồ sơ tạm, xoá khi xong), điều khiển qua DevTools bằng client của gami/douyin_user.py.
- Trang hồ sơ tự gọi /api/post/item_list/ (TikTok tự ký request). Gami chặn response (Fetch.requestPaused) để đọc
  JSON: id, caption (desc), giờ đăng (createTime), lượt xem. Mỗi trang ~16 video, mới nhất trước, video ghim lên đầu.
  Đã thử 03/11/2026 với @kenhtruyen: đọc được, không cần đăng nhập.
- Trang công khai chỉ có video Công khai: video Riêng tư / Bạn bè không hiện.
"""

from __future__ import annotations

import base64
import contextlib
import json
import re
import shutil
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Iterator
from urllib.parse import quote, urlsplit

from . import douyin_user as du

HOME = "https://www.tiktok.com"
FIRST_PAGE_SEC = 40         # trang hồ sơ chưa trả danh sách sau 40 s → bị chặn / mạng chậm
STALL_SEC = 15
PEEK_SEC = 5                # chưa có danh sách: cứ ngần ấy giây xem dữ liệu trang đã báo kênh không có / riêng tư chưa
SCROLL_SEC = 2.5
PAGE_WAIT_SEC = 8           # mở 1 trang (video): chờ dữ liệu trang tối đa ngần ấy
MAX_VIDEOS = 60
TEXT_LIMIT = 4000
_ITEM_API = "/api/post/item_list/"
_VIDEO_ID = re.compile(r"/video/(\d+)")
_SCROLL_JS = "window.scrollTo(0, document.body.scrollHeight)"
# Dữ liệu trang TikTok nhúng sẵn: hồ sơ (webapp.user-detail) / video (webapp.video-detail)
_DATA_JS = """(() => {
  const s = document.getElementById('__UNIVERSAL_DATA_FOR_REHYDRATION__');
  let d = null;
  try { d = s ? JSON.parse(s.textContent).__DEFAULT_SCOPE__ : null; } catch (e) {}
  const u = d && d['webapp.user-detail'], v = d && d['webapp.video-detail'];
  return JSON.stringify({
    user: u ? {statusCode: u.statusCode, user: u.userInfo && u.userInfo.user, stats: u.userInfo && u.userInfo.stats} : null,
    video: v ? {statusCode: v.statusCode, item: v.itemInfo && v.itemInfo.itemStruct} : null,
    title: document.title,
    captcha: !!document.querySelector('[id*="captcha"], [class*="captcha"]'),
    text: (document.body ? document.body.innerText : '').slice(0, %d),
    links: [...document.querySelectorAll('a[href*="/video/"]')].slice(0, 40).map(a => a.href),
  });
})()""" % TEXT_LIMIT


class WebError(RuntimeError):
    pass


def username(name: str) -> str:
    return (name or "").strip().lstrip("@")


def profile_url(name: str) -> str:
    return f"{HOME}/@{quote(username(name))}"


def video_id(url: str) -> str:
    """Mã video trong link tiktok.com/@kênh/video/<mã>, '' nếu không phải link video."""
    m = _VIDEO_ID.search(urlsplit(url or "").path)
    return m[1] if m else ""


def is_tiktok_url(url: str) -> bool:
    p = urlsplit(url or "")
    host = (p.hostname or "").lower()
    return p.scheme == "https" and (host == "tiktok.com" or host.endswith(".tiktok.com"))


def _local(ts) -> str | None:
    """createTime (giây Unix) → giờ máy dạng ISO, như giờ Gami lưu trong DB."""
    try:
        ts = int(ts)
    except (TypeError, ValueError):
        return None
    return datetime.fromtimestamp(ts).isoformat(timespec="seconds") if ts > 0 else None


def parse_item(it: dict, fallback_user: str = "") -> dict:
    author = (it.get("author") or {}).get("uniqueId") or username(fallback_user)
    vid = str(it.get("id") or "")
    st = it.get("stats") or {}
    return {"id": vid, "url": f"{HOME}/@{author}/video/{vid}", "caption": (it.get("desc") or "").strip(),
            "posted_at": _local(it.get("createTime")), "views": st.get("playCount"),
            "likes": st.get("diggCount"), "comments": st.get("commentCount"), "shares": st.get("shareCount"),
            "saves": st.get("collectCount"), "duration": (it.get("video") or {}).get("duration"),
            "pinned": bool(it.get("isPinnedItem"))}


def parse_user(d: dict | None) -> dict:
    d = d or {}
    u, st = d.get("user") or {}, d.get("stats") or {}
    return {"status_code": d.get("statusCode"), "unique_id": u.get("uniqueId") or "", "nickname": u.get("nickname") or "",
            "private_account": bool(u.get("privateAccount")), "video_count": st.get("videoCount")}


# ---------------------------------------------------------------- Chrome
@contextlib.contextmanager
def _browser() -> Iterator[tuple[du.CDP, str]]:
    prof = Path(tempfile.mkdtemp(prefix="gami-tiktok-web-"))
    try:
        with du.chrome(prof) as cdp:
            sid = cdp.call("Target.attachToTarget", {"targetId": cdp.call("Target.createTarget", {"url": "about:blank"})["targetId"],
                                                     "flatten": True})["sessionId"]
            cdp.call("Emulation.setUserAgentOverride", {**du.ua_override(), "acceptLanguage": "vi-VN,vi"}, sid)
            yield cdp, sid
    except du.DouyinError as e:         # lỗi chung của Chrome / DevTools (tên lớp là của douyin_user)
        raise WebError(str(e).replace("hồ sơ Douyin", "hồ sơ Chrome")) from None
    finally:
        shutil.rmtree(prof, ignore_errors=True)


def _page_data(cdp: du.CDP, sid: str) -> dict:
    try:
        r = cdp.call("Runtime.evaluate", {"expression": _DATA_JS, "returnByValue": True}, sid)
        return json.loads((r.get("result") or {}).get("value") or "{}")
    except (du.DouyinError, ValueError):
        return {}


def _take(cdp: du.CDP, sid: str, p: dict):
    """Đọc body của response bị chặn rồi cho request đi tiếp; JSON hỏng / rỗng → None."""
    try:
        body = cdp.call("Fetch.getResponseBody", {"requestId": p["requestId"]}, sid)
    except du.CDPError:
        body = {}
    with contextlib.suppress(du.CDPError):
        cdp.call("Fetch.continueRequest", {"requestId": p["requestId"]}, sid)
    text = body.get("body") or ""
    if body.get("base64Encoded"):
        text = base64.b64decode(text).decode("utf-8", "replace")
    try:
        return json.loads(text) if text.strip() else None
    except ValueError:
        return None


# ---------------------------------------------------------------- hồ sơ
def profile_videos(name: str, max_videos: int = 30, timeout: float = 90) -> dict:
    """Video công khai trên trang hồ sơ, mới nhất trước.
    → {profile_url, user, videos: [{id, url, caption, posted_at, views, likes, comments, shares, saves, duration,
    pinned}], has_more, end}. Không đọc được → WebError."""
    name = username(name)
    if not re.fullmatch(r"[\w.]{1,64}", name):
        raise WebError(f"Tên kênh TikTok không hợp lệ: {name!r}")
    max_videos = max(1, min(int(max_videos or 30), MAX_VIDEOS))
    url = profile_url(name)
    with _browser() as (cdp, sid):
        cdp.call("Fetch.enable", {"patterns": [{"urlPattern": f"*{_ITEM_API}*", "requestStage": "Response"}]}, sid)
        cdp.call("Page.navigate", {"url": url}, sid)
        videos: dict[str, dict] = {}
        pages, has_more, end = 0, True, "timeout"
        start = last = scrolled = peeked = time.monotonic()
        while True:
            now = time.monotonic()
            if not pages and now - peeked > PEEK_SEC:
                peeked = now
                if _hopeless(parse_user(_page_data(cdp, sid).get("user"))):
                    break           # kênh không có / riêng tư / chưa có video: trang không gọi danh sách
            if pages and not has_more:
                end = "all"
                break
            if pages and len(videos) >= max_videos:
                end = "max"
                break
            if now - start > timeout or (not pages and now - start > FIRST_PAGE_SEC):
                break
            if pages and now - last > STALL_SEC:
                end = "stall"
                break
            if pages and now - scrolled > SCROLL_SEC:
                scrolled = now
                with contextlib.suppress(du.CDPError):
                    cdp.call("Runtime.evaluate", {"expression": _SCROLL_JS}, sid)
            ev = cdp.event(0.5)
            if not ev or ev.get("method") != "Fetch.requestPaused":
                continue
            data = _take(cdp, sid, ev["params"])
            if not isinstance(data, dict) or ("itemList" not in data and data.get("statusCode") != 0):
                continue                # bị chặn / body rỗng: chờ trang tự thử lại
            pages, last = pages + 1, time.monotonic()
            for it in data.get("itemList") or []:
                if isinstance(it, dict) and it.get("id"):
                    v = parse_item(it, name)
                    videos.setdefault(v["id"], v)
            has_more = bool(data.get("hasMore"))
        page = _page_data(cdp, sid)
    user = parse_user(page.get("user"))
    if not pages:
        _blocked(name, user, page)
    items = sorted(videos.values(), key=lambda v: v["posted_at"] or "", reverse=True)
    return {"profile_url": url, "user": user, "videos": items, "has_more": has_more, "end": end}


def _hopeless(user: dict) -> bool:
    return (user["status_code"] not in (None, 0) and not user["unique_id"]) or user["private_account"] \
        or user["video_count"] == 0


def _blocked(name: str, user: dict, page: dict) -> None:
    """Không đọc được trang danh sách nào: nói rõ lý do."""
    if user["status_code"] not in (None, 0) and not user["unique_id"]:
        raise WebError(f"Không thấy kênh @{name} trên TikTok (mã {user['status_code']})")
    if user["private_account"]:
        raise WebError(f"Kênh @{name} để tài khoản riêng tư: trang công khai không hiện video")
    if user["video_count"] == 0:
        raise WebError(f"Trang hồ sơ @{name} chưa có video công khai nào")
    if page.get("captcha"):
        raise WebError("TikTok đòi xác minh (captcha) nên không xem được danh sách video")
    text = re.sub(r"\s+", " ", page.get("text") or "")[:200]
    raise WebError("Trang hồ sơ không tải danh sách video (mạng chậm hoặc TikTok chặn)"
                   + (f". Trang hiện: {text!r}" if text else ""))


# ---------------------------------------------------------------- một trang bất kỳ của TikTok
def page(url: str, wait: float = PAGE_WAIT_SEC) -> dict:
    """Mở một trang tiktok.com (thường là link video) → {url, title, video (nếu là trang video), text, links}."""
    if not is_tiktok_url(url):
        raise WebError("Chỉ mở được trang https://www.tiktok.com/…")
    with _browser() as (cdp, sid):
        cdp.call("Page.navigate", {"url": url}, sid)
        end = time.monotonic() + wait
        data: dict = {}
        while time.monotonic() < end:
            time.sleep(1)
            data = _page_data(cdp, sid)
            if (data.get("video") or {}).get("item") or (data.get("user") or {}).get("user"):
                break
        try:
            final = cdp.call("Runtime.evaluate", {"expression": "location.href", "returnByValue": True}, sid)
            final = (final.get("result") or {}).get("value") or url
        except du.DouyinError:
            final = url
    item = (data.get("video") or {}).get("item")
    return {"url": final, "title": data.get("title") or "",
            "video": parse_item(item) if isinstance(item, dict) and item.get("id") else None,
            "captcha": bool(data.get("captcha")), "text": data.get("text") or "",
            "links": sorted(set(data.get("links") or []))}
