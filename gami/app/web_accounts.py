"""Kênh đăng bằng Chrome trên Mac (YouTube / Instagram, gami/web_post.py): thêm kênh, đăng nhập, proxy riêng.

- Kênh web là tài khoản thuộc thiết bị "web" (db.WEB_SERIAL), không đồng bộ từ máy: người dùng tự thêm (tên kênh)
  rồi bấm "Đăng nhập" — Gami mở cửa sổ Chrome với hồ sơ riêng của kênh (data/web-chrome/<id>), người dùng tự đăng
  nhập trong đó. Gami không thấy, không lưu mật khẩu.
- Proxy riêng của kênh (accounts.proxy_id, chọn trong danh sách trang Proxy): cả cửa sổ đăng nhập lẫn lúc đăng đều
  ra mạng qua proxy đó. Không gán thì dùng mạng của Mac.
- Mỗi hồ sơ Chrome chỉ một Chrome mở được: cửa sổ đăng nhập đang mở thì bài của kênh chờ (lỗi trước khi đăng, worker
  thử lại sau), bài đang chạy thì không mở cửa sổ đăng nhập.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import web_post
from ..local_proxy import LocalProxy
from ..posters import APPS, BROWSER_APPS, POSTERS, StepError
from ..proxy import Proxy, direct_ip
from . import db

log = logging.getLogger("gami.web_post")
router = APIRouter()

_locks: dict[int, threading.Lock] = {}
_logins: dict[int, dict] = {}       # account id -> {stop, error, running}


def profile_dir(account_id: int) -> Path:
    return (db.DATA_DIR / "web-chrome" / str(account_id)).resolve()


def lock(account_id: int) -> threading.Lock:
    return _locks.setdefault(account_id, threading.Lock())


def _web_account(account_id: int) -> dict:
    a = db.row("SELECT * FROM accounts WHERE id = ? AND deleted_at IS NULL", account_id)
    if not a:
        raise HTTPException(404, "Không có tài khoản này")
    if a["platform"] not in BROWSER_APPS:
        raise HTTPException(400, f"{APPS[a['platform']].name} không phải kênh đăng bằng Chrome")
    return a


def proxy_of(a: dict) -> Proxy | None:
    if not a.get("proxy_id"):
        return None
    r = db.row("SELECT * FROM proxies WHERE id = ?", a["proxy_id"])
    if not r:
        raise StepError("Proxy gán cho kênh không còn trong danh sách — chọn lại proxy")
    return Proxy.from_row(r)


def status(a: dict) -> dict:
    st = web_post.login_status(a["platform"], profile_dir(a["id"]))
    lg = _logins.get(a["id"]) or {}
    return {**st, "window": bool(lg.get("running")), "error": lg.get("error", "")}


# ---------------------------------------------------------------- dùng trong worker
class ProfileHeld:
    """Giữ hồ sơ Chrome của kênh suốt lúc đăng (cửa sổ đăng nhập không mở chen được)."""

    def __init__(self, poster, account_id: int):
        self.poster, self.account_id = poster, account_id

    def __getattr__(self, name):
        return getattr(self.poster, name)

    def run(self, job):
        lk = lock(self.account_id)
        if not lk.acquire(blocking=False):
            raise StepError("Cửa sổ đăng nhập của kênh đang mở — đóng cửa sổ rồi bài sẽ chạy lại")
        try:
            return self.poster.run(job)
        finally:
            lk.release()


def poster_for(p: dict, debug_dir: Path = Path("debug")):
    """Poster đã gán hồ sơ Chrome + proxy của kênh. p: bài (kèm account_id, platform, username)."""
    a = db.row("SELECT * FROM accounts WHERE id = ?", p["account_id"])
    poster = POSTERS[p["platform"]](db.WEB_SERIAL, debug_dir)
    poster.configure(profile_dir(a["id"]), proxy_of(a), a["username"])
    return ProfileHeld(poster, a["id"])


# ---------------------------------------------------------------- API
class WebAccountNew(BaseModel):
    platform: str
    username: str
    label: str = ""


@router.post("/api/web-accounts")
def add_web_account(body: WebAccountNew):
    if body.platform not in BROWSER_APPS:
        raise HTTPException(400, f"Chỉ thêm được kênh {', '.join(APPS[k].name for k in sorted(BROWSER_APPS))}")
    name = body.username.strip().lstrip("@").strip()
    if not name or len(name) > 100:
        raise HTTPException(400, "Nhập tên kênh (YouTube: @handle hoặc tên kênh; Instagram: tên người dùng)")
    old = db.row("SELECT * FROM accounts WHERE device_serial = ? AND platform = ? AND username = ?",
                 db.WEB_SERIAL, body.platform, name)
    if old and not old["deleted_at"]:
        raise HTTPException(409, f"Đã có kênh {APPS[body.platform].name} {name}")
    if old:
        db.update("accounts", "id", old["id"], deleted_at=None, label=body.label.strip() or old["label"])
        return {"id": old["id"]}
    aid = db.execute("INSERT INTO accounts(device_serial, platform, username, label, on_device, created_at) "
                     "VALUES (?, ?, ?, ?, 1, ?)", db.WEB_SERIAL, body.platform, name, body.label.strip(), db.now())
    return {"id": aid}


@router.get("/api/web-accounts/{account_id}/login")
def get_login(account_id: int):
    return status(_web_account(account_id))


def _login(a: dict, stop: threading.Event) -> None:
    aid = a["id"]
    lk = lock(aid)
    try:
        try:
            proxy = proxy_of(a)
            info = web_post.login_window(a["platform"], profile_dir(aid), proxy, stop)
            log.info("Đã đăng nhập %s %s (%s)", APPS[a["platform"]].name, a["username"], info.get("id") or "?")
        except StepError as e:
            _logins[aid]["error"] = str(e)
            log.info("Đăng nhập %s %s: %s", APPS[a["platform"]].name, a["username"], e)
    finally:
        _logins[aid]["running"] = False
        lk.release()


@router.post("/api/web-accounts/{account_id}/login")
def open_login(account_id: int):
    a = _web_account(account_id)
    if (_logins.get(account_id) or {}).get("running"):
        raise HTTPException(409, "Cửa sổ đăng nhập của kênh đang mở")
    lk = lock(account_id)
    if not lk.acquire(blocking=False):
        raise HTTPException(409, "Kênh đang đăng bài bằng Chrome — chờ xong rồi mở đăng nhập")
    stop = threading.Event()
    _logins[account_id] = {"stop": stop, "error": "", "running": True}
    threading.Thread(target=_login, args=(a, stop), name=f"web-login-{account_id}", daemon=True).start()
    return {"ok": True}


@router.delete("/api/web-accounts/{account_id}/login")
def close_login(account_id: int):
    lg = _logins.get(account_id)
    if lg and lg.get("running"):
        lg["stop"].set()
    return {"ok": True}


class WebProxy(BaseModel):
    proxy_id: int | None = None


@router.put("/api/web-accounts/{account_id}/proxy")
def set_proxy(account_id: int, body: WebProxy):
    _web_account(account_id)
    if body.proxy_id is not None and not db.row("SELECT 1 FROM proxies WHERE id = ?", body.proxy_id):
        raise HTTPException(404, "Không có proxy này")
    if db.row("SELECT 1 FROM posts WHERE account_id = ? AND status = 'running'", account_id):
        raise HTTPException(409, "Kênh đang đăng bài — chờ xong rồi đổi proxy")
    db.update("accounts", "id", account_id, proxy_id=body.proxy_id)
    return {"ok": True}


@router.post("/api/web-accounts/{account_id}/proxy/check")
def check_proxy(account_id: int):
    """IP ra ngoài của Chrome kênh này (qua proxy riêng nếu có)."""
    a = _web_account(account_id)
    home = direct_ip()
    try:
        p = proxy_of(a)
        if p is None:
            return {"ip": home, "home": home, "proxy": False}
        with LocalProxy(p) as lp:
            ip = web_post.proxy_ip(lp)
    except StepError as e:
        raise HTTPException(502, str(e))
    if home and ip == home:
        raise HTTPException(502, f"Qua proxy mà IP ra ngoài vẫn là IP nhà {home}")
    return {"ip": ip, "home": home, "proxy": True}


def close() -> None:
    for lg in _logins.values():
        if lg.get("running"):
            lg["stop"].set()
