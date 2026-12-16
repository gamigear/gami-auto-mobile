"""Đăng video bằng Chrome trên Mac (thiết bị "web" trong Gami): YouTube Shorts qua YouTube Studio, Instagram Reels
qua instagram.com. Dùng cho kênh sao chép từ TikTok (gami/app/xposts.py).

- Mỗi kênh một hồ sơ Chrome riêng (data/web-chrome/<id tài khoản>): người dùng tự đăng nhập trong cửa sổ Chrome do
  Gami mở (login_window), Gami không nhập mật khẩu. Đăng bài: Chrome headless cùng hồ sơ, điều khiển qua DevTools
  (client của gami/douyin_user.py). GAMI_WEB_HEADFUL=1 để thấy cửa sổ khi đăng.
- Kênh có gán proxy: Chrome ra mạng qua proxy cục bộ (gami/local_proxy.py) tới proxy của kênh, chặn WebRTC/QUIC đi
  thẳng. Trước khi mở Chrome, Gami hỏi IP ra ngoài qua đúng đường đó; trùng IP nhà thì không đăng. Kênh không gán
  proxy: ra mạng bằng mạng của Mac.
- Đúng kênh: lúc đăng nhập Gami ghi lại mã kênh YouTube (UC…) / mã người dùng Instagram; lúc đăng mà trang đang ở kênh
  khác thì dừng trước khi tải video.
- mode="stop": điền xong mọi thứ rồi dừng trước nút Lưu / Chia sẻ (YouTube giữ video ở dạng Nháp trong Studio).

YouTube Studio (hộp tải lên): file → tiêu đề, mô tả → "Không, nội dung này không dành cho trẻ em" → nội dung đã qua
chỉnh sửa (nhãn AI) → Tiếp ×3 → chế độ hiển thị → chờ tải xong → Lưu. Instagram: Tạo → Bài viết → file → (thông báo
reels: OK) → cắt khung Gốc → Tiếp → Tiếp → chú thích → Cài đặt nâng cao (nhãn AI, tắt chia sẻ sang Facebook) →
Chia sẻ. Bộ chọn viết theo giao diện 2025–2026 (cả tiếng Việt và tiếng Anh); giao diện đổi thì bước đó báo lỗi kèm
ảnh chụp, không bấm bừa.
"""

from __future__ import annotations

import base64
import contextlib
import json
import logging
import os
import re
import sqlite3
import time
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
from typing import Callable, Iterator
from urllib.parse import quote

from . import douyin_user as du
from .local_proxy import LocalProxy
from .proxy import IP_URL, Proxy, direct_ip
from .tiktok import PostJob, PostResult, StepError
from .xpost import youtube_parts

log = logging.getLogger("gami.web_post")

HEADFUL = os.environ.get("GAMI_WEB_HEADFUL") == "1"
LOGIN_TIMEOUT = 600
LOGIN_INFO = "gami-web-login.json"
UPLOAD_TIMEOUT = 20 * 60
_CHROME_EPOCH = 11644473600


@dataclass(frozen=True)
class Site:
    key: str
    name: str
    login_url: str
    domain: str                     # cookie đăng nhập nằm ở tên miền này
    session: tuple[str, ...]        # tên cookie phiên đăng nhập


SITES = {
    "youtube_web": Site("youtube_web", "YouTube", "https://studio.youtube.com/", "youtube.com",
                        ("SAPISID", "__Secure-3PAPISID")),
    "instagram_web": Site("instagram_web", "Instagram", "https://www.instagram.com/accounts/login/", "instagram.com",
                          ("sessionid",)),
}


class NeedLogin(StepError):
    pass


# ---------------------------------------------------------------- đăng nhập / hồ sơ
def read_info(profile: Path) -> dict:
    try:
        return json.loads((profile / LOGIN_INFO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_info(profile: Path, **info) -> dict:
    data = {**read_info(profile), **info, "at": datetime.now().isoformat(timespec="minutes")}
    profile.mkdir(parents=True, exist_ok=True)
    (profile / LOGIN_INFO).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data


def login_status(app: str, profile: Path) -> dict:
    """{logged_in, expires, id, name, at}: đọc file Cookies của hồ sơ (chỉ tên + hạn, giá trị đã mã hoá)."""
    site = SITES[app]
    rows, path = [], profile / "Default" / "Cookies"
    if path.is_file():
        try:
            con = sqlite3.connect(f"file:{quote(str(path))}?mode=ro&immutable=1", uri=True)
            try:
                marks = ",".join("?" * len(site.session))
                rows = con.execute(f"SELECT expires_utc, has_expires FROM cookies WHERE host_key LIKE ? "
                                   f"AND name IN ({marks})", (f"%{site.domain}", *site.session)).fetchall()
            finally:
                con.close()
        except sqlite3.Error:
            rows = []
    now = (time.time() + _CHROME_EPOCH) * 1e6
    alive = [r for r in rows if not r[1] or r[0] > now]
    exp = max((r[0] for r in alive if r[1]), default=0)
    info = read_info(profile)
    return {"logged_in": bool(alive), "id": info.get("id", ""), "name": info.get("name", ""), "at": info.get("at", ""),
            "ip": info.get("ip", ""),
            "expires": datetime.fromtimestamp(exp / 1e6 - _CHROME_EPOCH, timezone.utc).astimezone()
            .isoformat(timespec="minutes") if exp else None}


def _session(cdp: du.CDP, site: Site) -> str:
    return next((c["value"] for c in cdp.call("Storage.getCookies").get("cookies", [])
                 if c.get("name") in site.session and c.get("value") and c.get("domain", "").endswith(site.domain)), "")


def _cookie(cdp: du.CDP, domain: str, name: str) -> str:
    return next((c["value"] for c in cdp.call("Storage.getCookies").get("cookies", [])
                 if c.get("name") == name and c.get("domain", "").endswith(domain)), "")


def _pages(cdp: du.CDP) -> list[dict]:
    return [t for t in cdp.call("Target.getTargets").get("targetInfos", []) if t.get("type") == "page"]


YT_CHANNEL = re.compile(r"studio\.youtube\.com/channel/(UC[\w-]{20,})")


def _identity(cdp: du.CDP, site: Site) -> str:
    """Kênh đang đăng nhập: YouTube = mã kênh trên URL Studio; Instagram = cookie ds_user_id."""
    if site.key == "youtube_web":
        for t in _pages(cdp):
            if m := YT_CHANNEL.search(t.get("url", "")):
                return m[1]
        return ""
    return _cookie(cdp, "instagram.com", "ds_user_id")


def chrome_args(lp: LocalProxy | None) -> list[str]:
    args = ["--lang=vi-VN", "--disable-quic", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"]
    if lp:
        args.append(f"--proxy-server={lp.url}")
    return args


def proxy_ip(lp: LocalProxy, timeout: float = 20) -> str:
    """IP ra ngoài qua proxy cục bộ (đúng đường Chrome sẽ đi)."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": lp.url, "https": lp.url}))
    try:
        with opener.open(IP_URL, timeout=timeout) as r:
            return r.read().decode().strip()
    except OSError as e:
        raise StepError(f"Proxy của kênh không ra được mạng: {e}") from None


@contextlib.contextmanager
def browser(profile: Path, proxy: Proxy | None, headless: bool = True, url: str = "about:blank") -> Iterator[tuple[du.CDP, str]]:
    """Chrome của kênh (qua proxy nếu có) → (cdp, IP ra ngoài hoặc '' khi dùng mạng Mac)."""
    with contextlib.ExitStack() as st:
        lp, ip = None, ""
        if proxy:
            lp = st.enter_context(LocalProxy(proxy))
            ip = proxy_ip(lp)
            home = direct_ip()
            if home and ip == home:
                raise StepError(f"Kênh gán proxy nhưng IP ra ngoài vẫn là IP nhà {home} — không mở Chrome")
            log.info("Chrome ra mạng qua proxy, IP %s", ip)
        try:
            cdp = st.enter_context(du.chrome(profile, headless=headless, url=url, args=chrome_args(lp)))
        except du.DouyinError as e:
            raise StepError(str(e).replace("hồ sơ Douyin", "hồ sơ Chrome của kênh")) from None
        yield cdp, ip


def login_window(app: str, profile: Path, proxy: Proxy | None, stop: Event, timeout: float = LOGIN_TIMEOUT) -> dict:
    """Mở cửa sổ Chrome của kênh ở trang đăng nhập để người dùng tự đăng nhập (Gami không nhập mật khẩu). Có phiên mới
    thì chờ thêm (YouTube: tới khi Studio mở đúng kênh) rồi đóng. Đã đăng nhập sẵn thì để cửa sổ mở tới khi người dùng
    đóng (đổi kênh YouTube trong Studio…). → thông tin đăng nhập; không có phiên nào → StepError."""
    site = SITES[app]
    reason = f"Hết {timeout / 60:.0f} phút chưa thấy đăng nhập {site.name}"
    session, ident, name, ip = "", "", "", ""
    try:
        with browser(profile, proxy, headless=False, url=site.login_url) as (cdp, ip):
            before = _session(cdp, site)
            end = time.monotonic() + timeout
            got_at = None
            while time.monotonic() < end:
                if stop.is_set():
                    reason = "Đã đóng cửa sổ đăng nhập"
                    break
                if not _pages(cdp):
                    reason = "Cửa sổ đăng nhập đã đóng trước khi đăng nhập xong"
                    break
                ident = _identity(cdp, site) or ident
                name = _name(cdp, site) or name
                now = _session(cdp, site)
                if now and now != before:
                    got_at = got_at or time.monotonic()
                    # YouTube: chờ Studio mở kênh (tối đa 60 s) để biết mã kênh
                    if ident or site.key != "youtube_web" or time.monotonic() - got_at > 60:
                        stop.wait(3)
                        ident = _identity(cdp, site) or ident
                        break
                stop.wait(2)
            session = _session(cdp, site)
    except du.ChromeClosed:
        session = "?" if login_status(app, profile)["logged_in"] else ""
        reason = "Cửa sổ đăng nhập đã đóng trước khi đăng nhập xong"
    if not session:
        raise StepError(reason)
    old = read_info(profile)
    return write_info(profile, id=ident or old.get("id", ""), name=name or old.get("name", ""), ip=ip)


def _name(cdp: du.CDP, site: Site) -> str:
    """Tên kênh hiện trên trang (để người dùng nhận ra), '' nếu chưa đọc được."""
    if site.key != "youtube_web":
        return ""
    for t in _pages(cdp):
        if "studio.youtube.com" in t.get("url", ""):
            try:
                sid = cdp.call("Target.attachToTarget", {"targetId": t["targetId"], "flatten": True})["sessionId"]
                r = cdp.call("Runtime.evaluate", {"expression": "(document.querySelector('#entity-name') || {}).innerText"
                                                                " || ''", "returnByValue": True}, sid)
                with contextlib.suppress(du.DouyinError):
                    cdp.call("Target.detachFromTarget", {"sessionId": sid})
                return ((r.get("result") or {}).get("value") or "").strip()[:100]
            except du.DouyinError:
                return ""
    return ""


# ---------------------------------------------------------------- điều khiển 1 tab
_G = r"""const G = {
  norm: s => (s || '').replace(/\s+/g, ' ').trim().toLowerCase(),
  vis: e => { if (!e || !e.getBoundingClientRect) return false; const r = e.getBoundingClientRect();
              const st = getComputedStyle(e); return r.width > 0 && r.height > 0 && st.visibility !== 'hidden'
              && st.display !== 'none'; },
  all(sel, root) { root = root || document; const out = [...root.querySelectorAll(sel)]; if (out.length) return out;
    const walk = n => { for (const el of n.querySelectorAll('*')) if (el.shadowRoot) {
      out.push(...el.shadowRoot.querySelectorAll(sel)); walk(el.shadowRoot); } };
    walk(root); return out; },
  q(sel, root) { return G.all(sel, root).find(G.vis) || null; },
  label: e => G.norm(e.getAttribute('aria-label') || e.innerText || e.textContent),
  text(sel, texts, root) { const want = texts.map(G.norm);
    return G.all(sel, root).find(e => G.vis(e) && want.includes(G.label(e))) || null; },
  has(sel, texts, root) { const want = texts.map(G.norm);
    return G.all(sel, root).find(e => G.vis(e) && want.some(w => G.label(e).includes(w))) || null; },
  dialog() { return [...document.querySelectorAll('div[role=dialog]')].filter(G.vis).pop() || null; },
};"""


class Tab:
    def __init__(self, cdp: du.CDP, sid: str, debug_dir: Path):
        self.cdp, self.sid, self.debug_dir = cdp, sid, debug_dir
        self.handlers: list[Callable[[dict], None]] = []

    @classmethod
    def first(cls, cdp: du.CDP, debug_dir: Path, headless: bool) -> "Tab":
        pages = _pages(cdp)
        tid = pages[0]["targetId"] if pages else cdp.call("Target.createTarget", {"url": "about:blank"})["targetId"]
        sid = cdp.call("Target.attachToTarget", {"targetId": tid, "flatten": True})["sessionId"]
        cdp.call("Network.enable", {"maxTotalBufferSize": 20_000_000}, sid)
        cdp.call("Page.enable", {}, sid)
        if headless:
            cdp.call("Emulation.setUserAgentOverride", {**du.ua_override(), "acceptLanguage": "vi-VN,vi,en"}, sid)
        cdp.call("Emulation.setFocusEmulationEnabled", {"enabled": True}, sid)
        return cls(cdp, sid, debug_dir)

    def call(self, method: str, params: dict | None = None, timeout: float = 30) -> dict:
        return self.cdp.call(method, params, self.sid, timeout)

    def pump(self, wait: float = 0.0) -> None:
        """Xử lý sự kiện đã đến (mạng…) rồi bỏ, để hàng đợi sự kiện không phình."""
        end = time.monotonic() + wait
        while True:
            ev = self.cdp.event(max(0.0, end - time.monotonic()) if wait else 0)
            if ev is None:
                if time.monotonic() >= end:
                    return
                continue
            for h in self.handlers:
                h(ev)

    def js(self, expr: str, objekt: bool = False):
        r = self.call("Runtime.evaluate", {"expression": f"(() => {{ {_G} return ({expr}); }})()",
                                           "returnByValue": not objekt, "awaitPromise": True})
        if r.get("exceptionDetails"):
            raise StepError(f"Lỗi JS trên trang: {(r['exceptionDetails'].get('exception') or {}).get('description', '')[:200]}")
        res = r.get("result") or {}
        if objekt:
            return res.get("objectId") if res.get("subtype") != "null" and res.get("type") == "object" else None
        return res.get("value")

    def wait(self, expr: str, timeout: float, what: str, objekt: bool = False):
        end = time.monotonic() + timeout
        while True:
            v = self.js(expr, objekt)
            if v:
                return v
            if time.monotonic() > end:
                raise StepError(f"Không thấy {what} sau {timeout:.0f} giây")
            self.pump(0.5)

    def url(self) -> str:
        return self.js("location.href") or ""

    def goto(self, url: str) -> None:
        self.call("Page.navigate", {"url": url})
        self.pump(1.5)
        self.wait("document.readyState !== 'loading'", 60, f"trang {url} tải xong")

    def click(self, find: str, what: str, timeout: float = 20) -> None:
        pt = self.wait(f"(() => {{ const e = {find}; if (!e) return null; e.scrollIntoView({{block: 'center', inline: "
                       f"'center'}}); const r = e.getBoundingClientRect(); return {{x: r.left + r.width / 2, "
                       f"y: r.top + r.height / 2}}; }})()", timeout, what)
        self.pump(0.3)
        for kind in ("mouseMoved", "mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent", {"type": kind, "x": pt["x"], "y": pt["y"], "clickCount": 1,
                                                   "button": "none" if kind == "mouseMoved" else "left"})
        self.pump(0.6)

    def type_lines(self, text: str) -> None:
        lines = text.split("\n")
        for i, line in enumerate(lines):
            if line:
                self.call("Input.insertText", {"text": line})
            if i < len(lines) - 1:
                for kind in ("keyDown", "keyUp"):
                    self.call("Input.dispatchKeyEvent", {"type": kind, "key": "Enter", "code": "Enter",
                                                         "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13,
                                                         **({"text": "\r"} if kind == "keyDown" else {})})
        self.pump(0.3)

    def replace_text(self, text: str) -> None:
        """Ô đang focus (contenteditable): chọn hết rồi gõ đè."""
        self.js("document.execCommand('selectAll', false, null)")
        self.call("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Backspace", "code": "Backspace",
                                             "windowsVirtualKeyCode": 8})
        self.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Backspace", "code": "Backspace",
                                             "windowsVirtualKeyCode": 8})
        self.type_lines(text)

    def set_file(self, find: str, path: Path, what: str, timeout: float = 60) -> None:
        oid = self.wait(find, timeout, what, objekt=True)
        self.call("DOM.setFileInputFiles", {"files": [str(Path(path).resolve())], "objectId": oid})
        self.pump(1)

    def screenshot(self, tag: str) -> Path:
        path = self.debug_dir / f"{time.strftime('%Y%m%d_%H%M%S')}_{tag}.png"
        data = base64.b64decode(self.call("Page.captureScreenshot", {"format": "png"}, timeout=20)["data"])
        try:
            import io
            from PIL import Image
            img = Image.open(io.BytesIO(data))
            img.thumbnail((900, 1400))
            img.save(path)
        except Exception:
            path.write_bytes(data)
        return path


# ---------------------------------------------------------------- poster chung
class WebPoster:
    """Cùng giao diện với poster Android (run, snapshot, pressed_publish) để worker chạy như mọi bài."""

    app = ""

    def __init__(self, serial: str | None = None, debug_dir: Path = Path("debug")):
        self.serial = serial
        self.debug_dir = Path(debug_dir)
        self.debug_dir.mkdir(parents=True, exist_ok=True)
        self.profile: Path | None = None
        self.proxy: Proxy | None = None
        self.account = ""
        self.headless = not HEADFUL
        self.pressed_publish = False
        self._shot: Path | None = None
        self.site = SITES[self.app]

    def configure(self, profile: Path, proxy: Proxy | None, account: str) -> "WebPoster":
        self.profile, self.proxy, self.account = Path(profile), proxy, account
        return self

    def snapshot(self, tag: str) -> Path:
        """Ảnh chụp lúc lỗi: chụp trong run() trước khi đóng Chrome (Chrome đã đóng thì không chụp lại được)."""
        if self._shot is None:
            raise StepError("Không có ảnh chụp")
        return self._shot

    def run(self, job: PostJob) -> PostResult:
        if self.profile is None:
            raise StepError("Poster web chưa được gán hồ sơ Chrome của kênh")
        if not Path(job.video).is_file():
            raise StepError(f"Không thấy file video {job.video}")
        self.pressed_publish = False
        st = login_status(self.app, self.profile)
        if not st["logged_in"]:
            raise NeedLogin(f"Chưa đăng nhập {self.site.name} trong Chrome của kênh — bấm “Đăng nhập” ở trang Tài khoản")
        with browser(self.profile, self.proxy, self.headless) as (cdp, ip):
            tab = Tab.first(cdp, self.debug_dir, self.headless)
            try:
                return self.post(tab, job, st)
            except (StepError, du.DouyinError) as e:
                with contextlib.suppress(Exception):
                    self._shot = tab.screenshot("error")
                if isinstance(e, StepError):
                    raise
                raise StepError(f"Chrome: {e}") from None

    def post(self, tab: Tab, job: PostJob, st: dict) -> PostResult:
        raise NotImplementedError


# ---------------------------------------------------------------- YouTube Studio
YT_VIS = {"public": "PUBLIC", "friends": "UNLISTED", "private": "PRIVATE"}
YT_VIS_LABEL = {"PUBLIC": "Công khai", "UNLISTED": "Không công khai", "PRIVATE": "Riêng tư"}
_YT_PROGRESS = "(G.q('ytcp-video-upload-progress') || G.q('.progress-label') || {}).innerText || ''"
_YT_DONE_TEXT = re.compile(r"upload complete|uploaded|tải lên xong|đã tải lên|hoàn tất|checks complete|processing|"
                           r"đang xử lý|đã xử lý|kiểm tra xong", re.I)
_YT_UPLOADING = re.compile(r"uploading|đang tải lên", re.I)


class YouTubeWebPoster(WebPoster):
    app = "youtube_web"

    def post(self, tab: Tab, job: PostJob, st: dict) -> PostResult:
        title, desc = youtube_parts(job.caption)
        if not title:
            raise StepError("Caption trống — YouTube cần tiêu đề (dòng đầu caption)")
        vis = YT_VIS.get(job.visibility or "", "PRIVATE")
        uploaded = {"final": False}

        def on_net(ev: dict) -> None:
            if ev.get("method") != "Network.responseReceived":
                return
            resp = ev["params"].get("response") or {}
            if "upload.youtube.com" not in resp.get("url", ""):
                return
            headers = {k.lower(): v for k, v in (resp.get("headers") or {}).items()}
            if str(headers.get("x-goog-upload-status", "")).lower() == "final":
                uploaded["final"] = True

        tab.handlers.append(on_net)
        log.info("Mở YouTube Studio")
        tab.goto("https://studio.youtube.com/")
        url = tab.wait("(/studio\\.youtube\\.com\\/channel\\//.test(location.href) || "
                       "/accounts\\.google\\.com/.test(location.href)) && location.href", 60, "trang YouTube Studio")
        if "accounts.google.com" in url:
            raise NeedLogin("Phiên YouTube đã hết — bấm “Đăng nhập” ở trang Tài khoản để đăng nhập lại")
        channel = YT_CHANNEL.search(url)[1]
        if st.get("id") and st["id"] != channel:
            raise StepError(f"Chrome của kênh đang mở kênh YouTube {channel}, không phải kênh {st['id']} đã đăng nhập "
                            "— mở “Đăng nhập” để chọn lại kênh")
        log.info("Mở hộp tải video lên (kênh %s)", channel)
        tab.goto(f"https://studio.youtube.com/channel/{channel}/videos/upload?d=ud")
        tab.set_file("G.all('ytcp-uploads-dialog input[type=file], input[type=file][name=Filedata], input[type=file]')[0]"
                     " || null", job.video, "nút chọn file trong hộp tải lên")
        log.info("Đang tải video lên, điền tiêu đề")
        tab.click("G.q('#title-textarea #textbox')", "ô tiêu đề", 120)
        tab.replace_text(title)
        tab.click("G.q('#description-textarea #textbox')", "ô mô tả")
        tab.replace_text(desc)
        tab.click("G.q('tp-yt-paper-radio-button[name=VIDEO_MADE_FOR_KIDS_NOT_MFK]')", "ô “Không dành cho trẻ em”")
        self.altered(tab, job.ai_label)
        for _ in range(5):
            if tab.js(f"!!G.q('tp-yt-paper-radio-button[name={vis}]')"):
                break
            tab.wait("G.q('#next-button') && G.q('#next-button').getAttribute('aria-disabled') !== 'true'", 60,
                     "nút Tiếp bật")
            tab.click("G.q('#next-button')", "nút Tiếp")
            tab.pump(1.5)
        tab.click(f"G.q('tp-yt-paper-radio-button[name={vis}]')", f"ô {YT_VIS_LABEL[vis]}")
        log.info("Đã chọn %s, chờ tải video xong", YT_VIS_LABEL[vis])
        end = time.monotonic() + UPLOAD_TIMEOUT
        while not uploaded["final"]:
            text = tab.js(_YT_PROGRESS) or ""
            if _YT_DONE_TEXT.search(text) and not _YT_UPLOADING.search(text):
                break
            if time.monotonic() > end:
                raise StepError(f"Hết {UPLOAD_TIMEOUT // 60} phút video chưa tải lên xong ({text.strip()[:80]})")
            tab.pump(2)
        link = tab.js("(G.q('a.ytcp-video-info') || G.q('.video-url-fadeable a') || {}).href || ''") or ""
        shot = tab.screenshot("youtube_ready")
        if job.mode == "stop":
            return PostResult("ready", shot, "", f"Đã điền xong, dừng trước nút Lưu (video nằm ở Nháp trong Studio) {link}"
                              .strip(), url=link)
        tab.wait("G.q('#done-button') && G.q('#done-button').getAttribute('aria-disabled') !== 'true'", 60,
                 "nút Lưu bật")
        self.pressed_publish = True
        tab.click("G.q('#done-button')", "nút Lưu")
        log.info("Đã bấm Lưu (%s)", YT_VIS_LABEL[vis])
        ok = False
        with contextlib.suppress(StepError):
            ok = bool(tab.wait("G.q('ytcp-video-share-dialog') || G.q('ytcp-uploads-still-processing-dialog') || "
                               "G.q('ytcp-prechecks-warning-dialog') || !G.q('ytcp-uploads-dialog #done-button')", 60,
                               "hộp “Đã lưu video”"))
        tab.pump(3)
        shot = tab.screenshot("youtube_done")
        link = link or tab.js("(G.q('ytcp-video-share-dialog a') || G.q('a.ytcp-video-info') || {}).href || ''") or ""
        if ok and link:
            return PostResult("posted", shot, "", f"YouTube ({YT_VIS_LABEL[vis]}): {link}", url=link)
        return PostResult("unverified", shot, "", f"Đã bấm Lưu nhưng chưa thấy xác nhận của YouTube {link}".strip(),
                          url=link)

    def altered(self, tab: Tab, ai_label: bool) -> None:
        """Nội dung đã qua chỉnh sửa / tạo bằng AI (nhãn AI của YouTube)."""
        want = "YES" if ai_label else "NO"
        find = f"G.all('tp-yt-paper-radio-button').find(e => G.vis(e) && /ALTERED_CONTENT_{want}$/.test(e.getAttribute('name') || ''))"
        if not tab.js(f"!!({find})"):
            with contextlib.suppress(StepError):
                tab.click("G.q('#toggle-button') || G.text('ytcp-button, button', ['Hiện thêm', 'Show more'])",
                          "nút Hiện thêm", timeout=5)
        if tab.js(f"!!({find})"):
            tab.click(find, f"ô nội dung đã qua chỉnh sửa: {want}")
            log.info("Nội dung đã qua chỉnh sửa (nhãn AI): %s", "Có" if ai_label else "Không")
        elif ai_label:
            raise StepError("Không thấy câu hỏi “Nội dung đã qua chỉnh sửa” trong YouTube Studio để gắn nhãn AI — "
                            "không đăng; tắt nhãn AI của bài hoặc đăng tay")
        else:
            log.info("Không thấy câu hỏi nội dung đã qua chỉnh sửa (bỏ qua, bài không có nhãn AI)")


# ---------------------------------------------------------------- Instagram
IG_APP_ID = "936619743392459"       # mã app web của instagram.com (header X-IG-App-ID)


class InstagramWebPoster(WebPoster):
    app = "instagram_web"

    def post(self, tab: Tab, job: PostJob, st: dict) -> PostResult:
        if job.visibility in ("private", "friends"):
            raise StepError("Instagram không có chế độ Riêng tư / Bạn bè cho từng bài — đổi bài sang Công khai "
                            "hoặc bỏ kênh này")
        media = {"code": "", "rid": None}

        def on_net(ev: dict) -> None:
            p = ev.get("params") or {}
            if ev.get("method") == "Network.responseReceived" and re.search(
                    r"/media/configure_to_clips|/media/configure/", (p.get("response") or {}).get("url", "")):
                media["rid"] = p.get("requestId")
            elif ev.get("method") == "Network.loadingFinished" and p.get("requestId") == media["rid"]:
                with contextlib.suppress(du.DouyinError, ValueError):
                    body = tab.call("Network.getResponseBody", {"requestId": media["rid"]})
                    text = body.get("body") or ""
                    if body.get("base64Encoded"):
                        text = base64.b64decode(text).decode("utf-8", "replace")
                    media["code"] = (json.loads(text).get("media") or {}).get("code") or ""

        tab.handlers.append(on_net)
        log.info("Mở Instagram")
        tab.goto("https://www.instagram.com/")
        state = tab.wait("(/\\/accounts\\/login|\\/challenge\\//.test(location.pathname) || "
                         "document.querySelector('input[name=username]')) ? 'login' : "
                         "(document.querySelector('svg[aria-label]') ? 'home' : '')", 60, "trang Instagram")
        if state == "login":
            raise NeedLogin("Phiên Instagram đã hết — bấm “Đăng nhập” ở trang Tài khoản để đăng nhập lại")
        self.check_user(tab, st)
        log.info("Mở hộp tạo bài")
        create = ("G.all('svg[aria-label]').filter(G.vis).find(s => ['bài viết mới', 'new post', 'tạo', 'create']"
                  ".includes(G.norm(s.getAttribute('aria-label'))))?.closest('a, div[role=button], div[role=link], "
                  "span') || null")
        tab.click(create, "nút Tạo")
        file_input = "(G.dialog() && G.dialog().querySelector('input[type=file]')) || null"
        if not tab.js(f"!!({file_input})"):
            with contextlib.suppress(StepError):
                tab.click("G.has('a, div[role=button], div[role=menuitem], span', ['Bài viết', 'Post'])"
                          "?.closest('a, div[role=button], div[role=menuitem]') || null", "mục Bài viết", timeout=6)
        tab.set_file(file_input, job.video, "nút chọn file trên máy tính")
        log.info("Đã chọn video")
        with contextlib.suppress(StepError):           # "Bài viết video giờ được chia sẻ dưới dạng thước phim"
            tab.click("G.dialog() && G.text('button', ['OK'], G.dialog())", "nút OK", timeout=6)
        self.crop_original(tab)
        nxt = "G.dialog() && G.text('div[role=button], button', ['Tiếp', 'Next'], G.dialog())"
        tab.click(nxt, "nút Tiếp (cắt khung)", 120)
        tab.click(nxt, "nút Tiếp (chỉnh sửa)", 60)
        cap = ("G.dialog() && (G.q('div[contenteditable=true][role=textbox]', G.dialog()) || "
               "G.q('div[contenteditable=true]', G.dialog()))")
        tab.click(cap, "ô chú thích", 60)
        tab.type_lines(job.caption)
        log.info("Đã điền chú thích")
        self.advanced(tab, job.ai_label)
        shot = tab.screenshot("instagram_ready")
        if job.mode == "stop":
            return PostResult("ready", shot, "", "Đã điền xong, dừng trước nút Chia sẻ")
        share = "G.dialog() && G.text('div[role=button], button', ['Chia sẻ', 'Share'], G.dialog())"
        tab.wait(share, 30, "nút Chia sẻ")
        self.pressed_publish = True
        tab.click(share, "nút Chia sẻ")
        log.info("Đã bấm Chia sẻ, chờ Instagram đăng xong")
        done_text = ("G.dialog() && /đã chia sẻ thước phim|đã chia sẻ bài viết|reel has been shared|post has been "
                     "shared|reel shared|post shared/i.test(G.dialog().innerText)")
        end = time.monotonic() + UPLOAD_TIMEOUT
        ok = False
        while time.monotonic() < end:
            if media["code"] or tab.js(done_text):
                ok = True
                tab.pump(2)
                break
            tab.pump(2)
        shot = tab.screenshot("instagram_done")
        url = f"https://www.instagram.com/reel/{media['code']}/" if media["code"] else ""
        if ok:
            return PostResult("posted", shot, "", f"Instagram: {url or 'đã chia sẻ'}", url=url)
        return PostResult("unverified", shot, "", "Đã bấm Chia sẻ nhưng chưa thấy Instagram báo đăng xong")

    def check_user(self, tab: Tab, st: dict) -> None:
        """Tài khoản Instagram đang đăng nhập phải đúng kênh trong Gami (so mã người dùng)."""
        logged = _cookie(tab.cdp, "instagram.com", "ds_user_id")
        want = ""
        name = self.account.strip().lstrip("@")
        if re.fullmatch(r"[\w.]{1,30}", name):
            want = tab.js(f"fetch('/api/v1/users/web_profile_info/?username={name}', {{headers: {{'X-IG-App-ID': "
                          f"'{IG_APP_ID}'}}, credentials: 'include'}}).then(r => r.ok ? r.json() : null)"
                          ".then(j => (j && j.data && j.data.user && j.data.user.id) || '').catch(() => '')") or ""
        if want and logged and want != logged:
            raise StepError(f"Chrome của kênh đang đăng nhập Instagram khác, không phải @{name} — đăng nhập lại")
        if not want and st.get("id") and logged and st["id"] != logged:
            raise StepError("Chrome của kênh đang đăng nhập Instagram khác lần đăng nhập trước — đăng nhập lại")
        if not want:
            log.info("Không hỏi được mã của @%s, so với lần đăng nhập trước", name)

    def crop_original(self, tab: Tab) -> None:
        """Khung cắt: Gốc (video đã là 9:16). Không thấy nút thì giữ mặc định."""
        with contextlib.suppress(StepError):
            tab.click("G.dialog() && (G.all('svg[aria-label]', G.dialog()).filter(G.vis).find(s => /chọn cắt|select "
                      "crop|crop/i.test(s.getAttribute('aria-label')))?.closest('button, div[role=button]') || null)",
                      "nút cắt khung", timeout=15)
            tab.click("G.dialog() && (G.text('div[role=button], button, span', ['Gốc', 'Original', '9:16'], G.dialog()))",
                      "khung Gốc", timeout=5)
            log.info("Khung cắt: Gốc")

    def advanced(self, tab: Tab, ai_label: bool) -> None:
        """Cài đặt nâng cao: nhãn AI theo bài; tắt chia sẻ sang Facebook (Facebook có bài sao chép riêng)."""
        with contextlib.suppress(StepError):
            tab.click("G.dialog() && G.has('div[role=button], span', ['Cài đặt nâng cao', 'Advanced settings'], "
                      "G.dialog())", "Cài đặt nâng cao", timeout=8)
        switches = tab.js("""(() => { const d = G.dialog(); if (!d) return [];
            return [...d.querySelectorAll('input[type=checkbox]')].map((c, i) => {
              let n = c, t = ''; for (let k = 0; k < 6 && n; k++) { n = n.parentElement; t = G.norm(n && n.innerText);
                if (t) break; }
              return {i, on: c.checked, text: t.slice(0, 160)}; }); })()""") or []
        ai = next((s for s in switches if re.search(r"nhãn ai|ai label|ai info|thông tin về ai", s["text"])), None)
        if ai_label and ai is None:
            raise StepError("Không thấy công tắc nhãn AI trong Instagram web — không đăng; tắt nhãn AI của bài hoặc "
                            "đăng tay")
        for s in switches:
            want = None
            if s is ai:
                want = ai_label
            elif "facebook" in s["text"]:
                want = False
            if want is not None and s["on"] != want:
                tab.click(f"(() => {{ const c = G.dialog().querySelectorAll('input[type=checkbox]')[{s['i']}]; "
                          "return c.closest('div[role=button], label') || c.parentElement; })()",
                          f"công tắc {s['text'][:40]}", timeout=5)
        if ai is not None:
            log.info("Nhãn AI trên Instagram: %s", "bật" if ai_label else "tắt")


POSTERS = {"youtube_web": YouTubeWebPoster, "instagram_web": InstagramWebPoster}
