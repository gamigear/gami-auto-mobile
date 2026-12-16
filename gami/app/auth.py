"""Đăng nhập cho Gami khi mở ra ngoài (gami.example.com qua Cloudflare Tunnel).

- Truy cập thẳng trên Mac (127.0.0.1 / localhost, không qua proxy) không cần đăng nhập: script, phiên Claude,
  điện thoại tải cấu hình sing-box qua adb reverse / đường hầm hub, sandbox thử giao diện vẫn chạy như cũ.
- Mọi yêu cầu khác (có header Cloudflare / X-Forwarded-For, hoặc Host không phải loopback) phải có cookie phiên hợp lệ.
  Chưa đặt mật khẩu thì từ chối hết (503), không bao giờ mở cửa.
- Mật khẩu lưu dạng băm scrypt trong <data>/auth.json (quyền 600), đặt bằng:
      .venv/bin/python -m gami.app.auth set-password
  Đổi mật khẩu thì đổi luôn khoá ký cookie nên mọi phiên cũ bị đăng xuất.
- Cookie phiên: "<user>|<hết hạn>|<HMAC-SHA256>", HttpOnly, SameSite=Lax (chặn form/fetch từ trang khác gửi kèm cookie),
  Secure khi đi qua HTTPS. Sai mật khẩu nhiều lần thì khoá theo IP một lúc.
"""

from __future__ import annotations

import getpass
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import sys
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, quote

from . import db

AUTH_FILE = db.DATA_DIR / "auth.json"
COOKIE = "gami_session"
SESSION_DAYS = 30
MAX_FAILS, FAIL_WINDOW, LOCK_SEC = 5, 15 * 60, 15 * 60
LOOPBACK = {"127.0.0.1", "::1", "localhost"}
PROXY_HEADERS = (b"cf-connecting-ip", b"cf-ray", b"x-forwarded-for", b"x-real-ip", b"forwarded")
PUBLIC_PATHS = {"/login", "/logout", "/favicon.ico"}
SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}

_fails: dict[str, list[float]] = {}
_fails_lock = threading.Lock()
_cache: tuple[float, dict | None] = (-1.0, None)


# ---------------- lưu mật khẩu ----------------
def _hash(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, maxmem=64 * 1024 * 1024, dklen=32)


def load() -> dict | None:
    """auth.json (đọc lại khi file đổi), None nếu chưa đặt mật khẩu."""
    global _cache
    try:
        mtime = AUTH_FILE.stat().st_mtime
    except FileNotFoundError:
        _cache = (-1.0, None)
        return None
    if _cache[0] != mtime:
        try:
            data = json.loads(AUTH_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}       # file hỏng: coi như chưa đặt mật khẩu (từ chối truy cập từ xa)
        _cache = (mtime, data if data.get("hash") and data.get("secret") and data.get("user") else None)
    return _cache[1]


def set_password(user: str, password: str) -> None:
    user = user.strip()
    if not re.fullmatch(r"[A-Za-z0-9._@-]{1,64}", user):
        raise ValueError("Tên đăng nhập chỉ gồm chữ không dấu, số và . _ @ -")
    if len(password) < 10:
        raise ValueError("Mật khẩu cần ít nhất 10 ký tự")
    salt = secrets.token_bytes(16)
    data = {"user": user, "salt": salt.hex(), **SCRYPT,
            "hash": _hash(password, salt, **SCRYPT).hex(), "secret": secrets.token_hex(32), "updated": db.now()}
    AUTH_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = AUTH_FILE.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, AUTH_FILE)


def check_password(user: str, password: str) -> bool:
    cfg = load()
    if not cfg:
        return False
    got = _hash(password, bytes.fromhex(cfg["salt"]), cfg["n"], cfg["r"], cfg["p"])
    ok_pass = hmac.compare_digest(got.hex(), cfg["hash"])
    return hmac.compare_digest(user.strip().lower(), cfg["user"].lower()) and ok_pass


# ---------------- cookie phiên ----------------
def _sign(secret: str, payload: str) -> str:
    return hmac.new(bytes.fromhex(secret), payload.encode(), hashlib.sha256).hexdigest()


def make_session(now: float | None = None) -> str:
    cfg = load()
    payload = f"{cfg['user']}|{int((now or time.time()) + SESSION_DAYS * 86400)}"
    return f"{payload}|{_sign(cfg['secret'], payload)}"


def valid_session(value: str, now: float | None = None) -> bool:
    cfg = load()
    if not cfg or not value or value.count("|") != 2:
        return False
    user, exp, sig = value.split("|")
    payload = f"{user}|{exp}"
    return (hmac.compare_digest(sig, _sign(cfg["secret"], payload)) and user == cfg["user"]
            and exp.isdigit() and int(exp) > (now or time.time()))


# ---------------- khoá khi sai nhiều lần ----------------
def locked(ip: str, now: float | None = None) -> int:
    """Số giây còn bị khoá (0 = được thử)."""
    now = now or time.time()
    with _fails_lock:
        hits = [t for t in _fails.get(ip, []) if now - t < FAIL_WINDOW + LOCK_SEC]
        _fails[ip] = hits
        if len(hits) >= MAX_FAILS:
            return max(0, int(hits[-1] + LOCK_SEC - now))
    return 0


def note_fail(ip: str, now: float | None = None) -> None:
    with _fails_lock:
        _fails.setdefault(ip, []).append(now or time.time())


def note_ok(ip: str) -> None:
    with _fails_lock:
        _fails.pop(ip, None)


# ---------------- phân loại yêu cầu ----------------
def _headers(scope) -> dict[bytes, bytes]:
    return {k.lower(): v for k, v in scope.get("headers", [])}


def _host_name(host: str) -> str:
    host = host.strip().lower()
    if host.startswith("["):
        return host[1:host.find("]")] if "]" in host else host
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def is_local(scope) -> bool:
    """Yêu cầu sinh ra ngay trên Mac: client loopback, Host loopback, không có dấu vết proxy/Cloudflare."""
    h = _headers(scope)
    if any(k in h for k in PROXY_HEADERS):
        return False
    client = (scope.get("client") or ("", 0))[0]
    return client in LOOPBACK and _host_name(h.get(b"host", b"").decode("latin-1")) in LOOPBACK


def client_ip(scope) -> str:
    h = _headers(scope)
    for k in (b"cf-connecting-ip", b"x-forwarded-for"):
        if k in h:
            return h[k].decode("latin-1").split(",")[0].strip()
    return (scope.get("client") or ("?", 0))[0]


def _cookie(scope, name: str) -> str:
    raw = _headers(scope).get(b"cookie", b"").decode("latin-1")
    for part in raw.split(";"):
        k, _, v = part.strip().partition("=")
        if k == name:
            return v
    return ""


def _https(scope) -> bool:
    h = _headers(scope)
    return scope.get("scheme") == "https" or h.get(b"x-forwarded-proto", b"") == b"https" or b'"https"' in h.get(b"cf-visitor", b"")


def safe_next(target: str) -> str:
    return target if target.startswith("/") and not target.startswith("//") and "\\" not in target else "/"


# ---------------- trang đăng nhập ----------------
def login_page(msg: str = "", nxt: str = "/") -> bytes:
    err = f'<p class="err">{html.escape(msg)}</p>' if msg else ""
    return f"""<!doctype html><html lang="vi"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Đăng nhập · Gami</title>
<meta name="robots" content="noindex,nofollow">
<style>
:root{{color-scheme:light dark;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}}
body{{margin:0;min-height:100vh;display:grid;place-items:center;background:Canvas;color:CanvasText}}
form{{width:min(340px,90vw);display:grid;gap:12px;padding:28px;border:1px solid color-mix(in srgb,CanvasText 15%,transparent);border-radius:14px}}
h1{{margin:0 0 4px;font-size:20px}} label{{display:grid;gap:4px;font-size:13px}}
input{{font:inherit;padding:10px 12px;border-radius:8px;border:1px solid color-mix(in srgb,CanvasText 25%,transparent);background:Canvas;color:CanvasText}}
button{{font:inherit;font-weight:600;padding:10px;border:0;border-radius:8px;background:#e11d48;color:#fff;cursor:pointer}}
.err{{margin:0;color:#e11d48;font-size:13px}}
</style></head><body>
<form method="post" action="/login"><h1>Gami</h1>{err}
<input type="hidden" name="next" value="{html.escape(safe_next(nxt))}">
<label>Tên đăng nhập<input name="user" autocomplete="username" required autofocus></label>
<label>Mật khẩu<input name="password" type="password" autocomplete="current-password" required></label>
<button type="submit">Đăng nhập</button></form></body></html>""".encode()


async def _send(send, status: int, body: bytes, ctype: str = "text/html; charset=utf-8", extra=()) -> None:
    headers = [(b"content-type", ctype.encode()), (b"content-length", str(len(body)).encode()),
               (b"cache-control", b"no-store"), (b"x-frame-options", b"DENY"), (b"referrer-policy", b"same-origin"),
               *extra]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


async def _read_body(receive, limit: int = 16 * 1024) -> bytes:
    body = b""
    while True:
        msg = await receive()
        body += msg.get("body", b"")
        if len(body) > limit:
            return b""
        if not msg.get("more_body"):
            return body


def _cookie_header(value: str, max_age: int, secure: bool) -> tuple[bytes, bytes]:
    flags = f"{COOKIE}={value}; Path=/; Max-Age={max_age}; HttpOnly; SameSite=Lax" + ("; Secure" if secure else "")
    return b"set-cookie", flags.encode()


class AuthMiddleware:
    """ASGI middleware bọc cả app (kể cả /media, /static)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket") or is_local(scope):
            return await self.app(scope, receive, send)
        path, method = scope.get("path", "/"), scope.get("method", "GET")
        if scope["type"] == "websocket":
            if load() and valid_session(_cookie(scope, COOKIE)):
                return await self.app(scope, receive, send)
            return await send({"type": "websocket.close", "code": 4401})
        if not load():
            return await _send(send, 503, "Gami chưa đặt mật khẩu nên chưa mở truy cập từ xa.".encode(),
                               "text/plain; charset=utf-8")
        if path == "/login":
            return await self._login(scope, receive, send, method)
        if path == "/logout":
            return await _send(send, 303, b"", extra=[(b"location", b"/login"), _cookie_header("", 0, _https(scope))])
        if valid_session(_cookie(scope, COOKIE)):
            return await self.app(scope, receive, send)
        if path.startswith("/api/") or method != "GET":
            return await _send(send, 401, json.dumps({"detail": "Cần đăng nhập lại"}, ensure_ascii=False).encode(), "application/json; charset=utf-8")
        nxt = path + ("?" + scope["query_string"].decode("latin-1") if scope.get("query_string") else "")
        return await _send(send, 303, b"", extra=[(b"location", f"/login?next={quote(nxt, safe='/')}".encode())])

    async def _login(self, scope, receive, send, method):
        query = parse_qs(scope.get("query_string", b"").decode("latin-1"))
        if method != "POST":
            if valid_session(_cookie(scope, COOKIE)):
                return await _send(send, 303, b"", extra=[(b"location", safe_next(query.get("next", ["/"])[0]).encode())])
            return await _send(send, 200, login_page(nxt=query.get("next", ["/"])[0]))
        form = parse_qs((await _read_body(receive)).decode("utf-8", "replace"))
        user, pw = form.get("user", [""])[0], form.get("password", [""])[0]
        nxt = safe_next(form.get("next", ["/"])[0])
        ip = client_ip(scope)
        wait = locked(ip)
        if wait:
            return await _send(send, 429, login_page(f"Sai quá nhiều lần, thử lại sau {wait // 60 + 1} phút.", nxt))
        if not check_password(user, pw):
            note_fail(ip)
            return await _send(send, 401, login_page("Sai tên đăng nhập hoặc mật khẩu.", nxt))
        note_ok(ip)
        return await _send(send, 303, b"", extra=[(b"location", nxt.encode()),
                                                  _cookie_header(make_session(), SESSION_DAYS * 86400, _https(scope))])


# ---------------- lệnh đặt mật khẩu ----------------
def main(argv: list[str]) -> int:
    if len(argv) < 1 or argv[0] != "set-password":
        print("Dùng: python -m gami.app.auth set-password [tên đăng nhập]")
        return 2
    default = (load() or {}).get("user") or "gami"
    user = (argv[1] if len(argv) > 1 else input(f"Tên đăng nhập [{default}]: ").strip()) or default
    pw = getpass.getpass("Mật khẩu mới (ít nhất 10 ký tự): ")
    if pw != getpass.getpass("Nhập lại: "):
        print("Hai lần nhập không khớp, chưa đổi gì.")
        return 1
    try:
        set_password(user, pw)
    except ValueError as e:
        print(e)
        return 1
    print(f"Đã lưu mật khẩu cho '{user}' vào {AUTH_FILE}. Các phiên đăng nhập cũ đã bị đăng xuất.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
