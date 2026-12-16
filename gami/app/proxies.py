"""Danh sách proxy và gán proxy cho máy / tài khoản Android (cách chạy trên máy: gami/proxy.py).

- Trang Proxy: dán danh sách (mỗi dòng 1 proxy), kiểm tra từ Mac (IP ra ngoài, quốc gia, nhà mạng).
- Trang Thiết bị: chọn proxy cho máy → Gami nạp ngay vào sing-box trên máy và kiểm tra IP máy thấy.
- Trang Tài khoản: chọn proxy riêng cho tài khoản (app ở hồ sơ chính) → nạp trước mỗi việc của tài khoản đó.
- Trước mỗi bài và lúc đồng bộ tài khoản: ensure() — máy có proxy mà không đi qua proxy thì không làm.

Proxy dùng cho một việc của tài khoản (effective): proxy riêng của tài khoản → proxy của máy → không proxy. Máy chỉ có
1 VPN nên mỗi lần đổi tài khoản có proxy khác thì nạp lại sing-box (~15 s); tài khoản không có proxy (và máy cũng
không) thì tắt VPN Gami đã bật, để tài khoản đó không đi nhờ IP của tài khoản khác. App khác đang chạy nền trên máy
cũng ra mạng bằng proxy đang nạp.
"""

from __future__ import annotations

import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..posters import APPS, BROWSER_APPS, IOS_APPS
from ..proxy import SFA, Proxy, SingBox, check, direct_ip, judge, parse_line, singbox_config
from ..tiktok import StepError
from . import db

log = logging.getLogger("gami.proxy")
router = APIRouter()

# serial -> (mã cấu hình, lúc máy tải): để biết sing-box đã tải đúng cấu hình mới chưa
_served: dict[str, tuple[str, float]] = {}
# serial -> proxy đang nạp (của tài khoản hoặc của máy): singbox.json phát đúng proxy này
_want: dict[str, Proxy] = {}


def gami_port() -> int:
    return int(os.environ.get("GAMI_PORT", "8700"))


def _proxy(proxy_id: int) -> dict:
    r = db.row("SELECT * FROM proxies WHERE id = ?", proxy_id)
    if r is None:
        raise HTTPException(404, "Không có proxy này")
    return r


def _save_check(proxy_id: int, res: dict) -> dict:
    info = " · ".join(x for x in (res["country"], res["org"]) if x)
    db.update("proxies", "id", proxy_id, check_ok=int(res["ok"]), check_ip=res["ip"], check_info=info,
              check_error=res["error"], checked_at=db.now())
    return res


def _record(serial: str, ip: str = "", error: str = "") -> None:
    db.update("devices", "serial", serial, proxy_ip=ip, proxy_error=error, proxy_at=db.now())


# ---------------- trên máy ----------------
def _remember_direct(sb: SingBox) -> str:
    """Máy đang không có VPN: ghi IP ra ngoài của chính máy (mạng nhà nơi máy cắm — máy ở hub khác mạng của Mac)."""
    ip = sb.public_ip()
    if ip:
        db.update("devices", "serial", sb.serial, direct_ip=ip, direct_ip_at=db.now())
    return ip


def _phone_ok(serial: str, row: dict, p: Proxy, phone_ip: str) -> str | None:
    """None = máy đang ra mạng qua proxy. Khớp IP lần kiểm tra trước thì thôi, không thì hỏi lại proxy từ Mac và so
    với IP ra mạng thẳng đã biết (của Mac và của chính máy): proxy xoay IP thì IP máy thấy khác IP lúc kiểm tra."""
    if phone_ip and phone_ip == row["check_ip"]:
        return None
    res = _save_check(row["id"], check(p))
    own = (db.row("SELECT direct_ip FROM devices WHERE serial = ?", serial) or {}).get("direct_ip") or ""
    return judge(phone_ip, res["ip"], direct_ip(), own)


def _apply(sb: SingBox, p: Proxy) -> None:
    """Nạp proxy vào sing-box trên máy rồi bật lại VPN."""
    port, fp = gami_port(), p.fingerprint()
    _want[sb.serial] = p
    try:
        sb.prepare(port)
        t0 = time.time()
        sb.open()
        if sb.select_profile():
            sb.update_profile()
        else:
            sb.import_profile(f"http://127.0.0.1:{port}/api/devices/{quote(sb.serial, safe='')}/singbox.json")
        end = time.time() + 10
        while (_served.get(sb.serial) or ("", 0.0))[1] < t0 or _served[sb.serial][0] != fp:
            if time.time() > end:
                raise StepError("sing-box trên máy chưa tải được cấu hình proxy từ Gami")
            time.sleep(0.5)
    finally:
        sb.close_route()        # máy ở hub: đóng đường hầm tải cấu hình
    sb.restart()
    sb.d.press("home")
    db.update("devices", "serial", sb.serial, proxy_applied=fp)
    log.info("Đã nạp proxy %s:%s vào sing-box", p.host, p.port)


def blocks_app(serial: str, app, account_id: int | None = None) -> str | None:
    """Lý do không cho app (AppSpec) chạy vì proxy, hoặc None. VPN sing-box chạy ở hồ sơ chính mà Android tách
    VPN theo từng hồ sơ: app trong Island sẽ ra mạng thẳng, không qua proxy gán cho máy / tài khoản."""
    if not app.profile:
        return None
    if account_id and (db.row("SELECT proxy_id FROM accounts WHERE id = ?", account_id) or {}).get("proxy_id"):
        return (f"Tài khoản có proxy riêng nhưng VPN chỉ phủ hồ sơ chính — {app.name} sẽ ra mạng thẳng. "
                "Bỏ proxy của tài khoản ở trang Tài khoản")
    dev = db.row("SELECT proxy_id FROM devices WHERE serial = ?", serial)
    if dev and dev["proxy_id"]:
        return (f"Máy có gán proxy nhưng VPN chỉ phủ hồ sơ chính — {app.name} sẽ ra mạng thẳng. "
                "Bỏ proxy của máy hoặc dùng app ở hồ sơ chính")
    return None


def effective(serial: str, account_id: int | None = None) -> tuple[dict | None, str]:
    """(proxy, nguồn) dùng cho một việc trên máy: proxy riêng của tài khoản ("account") → proxy của máy ("device")
    → (None, ""). Proxy đã gán mà không còn trong danh sách → StepError."""
    if account_id:
        a = db.row("SELECT proxy_id FROM accounts WHERE id = ?", account_id)
        if a and a["proxy_id"]:
            row = db.row("SELECT * FROM proxies WHERE id = ?", a["proxy_id"])
            if row is None:
                raise StepError("Proxy gán cho tài khoản không còn trong danh sách — chọn lại ở trang Tài khoản")
            return row, "account"
    dev = db.row("SELECT proxy_id FROM devices WHERE serial = ?", serial)
    if dev and dev["proxy_id"]:
        row = db.row("SELECT * FROM proxies WHERE id = ?", dev["proxy_id"])
        if row is None:
            raise StepError("Proxy gán cho máy không còn trong danh sách")
        return row, "device"
    return None, ""


def ensure(serial: str, force: bool = False, account_id: int | None = None) -> dict | None:
    """Bảo đảm máy đang ra mạng qua đúng proxy cho việc sắp làm (effective: của tài khoản, không thì của máy),
    nạp lại nếu cần. Không có proxy nào → None; khi đó VPN còn bật proxy Gami nạp trước đó (của tài khoản khác, hay
    của máy đã bỏ lúc máy rút) thì tắt VPN. Không bảo đảm được → StepError (không đăng bài). Gọi khi đang giữ khoá máy."""
    dev = db.row("SELECT * FROM devices WHERE serial = ?", serial)
    if not dev:
        return None
    row, src = effective(serial, account_id)
    if row is None:
        if dev["proxy_applied"]:
            log.info("Việc này không dùng proxy: tắt VPN sing-box (đang bật proxy nạp trước đó)")
            disable(serial)
        return None
    p = Proxy.from_row(row)
    sb = SingBox(serial)
    vpn = sb.vpn_package()
    if not vpn:
        _remember_direct(sb)        # máy đang ra mạng thẳng: nhớ IP này để nhận ra khi proxy bị lọt
    if not force and dev["proxy_applied"] == p.fingerprint() and vpn == SFA:
        log.info("Kiểm tra proxy trên máy")
        ip = sb.public_ip()
        err = _phone_ok(serial, row, p, ip)
        if err is None:
            _record(serial, ip)
            return {"ip": ip, "applied": False}
        log.warning("Proxy trên %s chưa ổn (%s) — nạp lại", serial, err)
    log.info("Bật proxy %s:%s trên máy (%s)", p.host, p.port, "của tài khoản" if src == "account" else "của máy")
    try:
        _apply(sb, p)
        ip = sb.public_ip()
        err = _phone_ok(serial, row, p, ip)
    except StepError as e:
        _record(serial, error=str(e))
        raise
    if err:
        _record(serial, error=err)
        raise StepError(f"Proxy: {err}")
    _record(serial, ip)
    return {"ip": ip, "applied": True}


def disable(serial: str) -> None:
    """Bỏ proxy: tắt VPN sing-box trên máy (máy về mạng thường)."""
    sb = SingBox(serial)
    vpn = sb.vpn_package()
    if vpn == SFA:
        sb.open()
        sb.stop()
        sb.d.press("home")
        vpn = ""
    if not vpn:
        _remember_direct(sb)
    _want.pop(serial, None)
    db.update("devices", "serial", serial, proxy_applied="", proxy_ip="", proxy_error="", proxy_at=None)


# ---------------- API ----------------
def _public(r: dict, used_by: dict[int, list[str]]) -> dict:
    out = {k: v for k, v in r.items() if k != "password"}
    out["has_password"] = bool(r["password"])
    out["devices"] = used_by.get(r["id"], [])
    out["accounts"] = [f"{a['platform']}:{a['username']}" for a in db.rows(
        "SELECT platform, username FROM accounts WHERE proxy_id = ? AND deleted_at IS NULL", r["id"])]
    return out


@router.get("/api/proxies")
def list_proxies():
    used_by: dict[int, list[str]] = {}
    for d in db.rows("SELECT serial, proxy_id FROM devices WHERE proxy_id IS NOT NULL"):
        used_by.setdefault(d["proxy_id"], []).append(d["serial"])
    return [_public(r, used_by) for r in db.rows("SELECT * FROM proxies ORDER BY id")]


class ProxyImport(BaseModel):
    text: str
    scheme: str = "socks5"      # kiểu cho dòng không ghi socks5:// hay http://


@router.post("/api/proxies")
def add_proxies(body: ProxyImport):
    if body.scheme not in ("socks5", "http"):
        raise HTTPException(400, "Kiểu proxy chỉ có socks5 hoặc http")
    added, dup, errors = [], 0, []
    for n, line in enumerate(body.text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        try:
            p, label = parse_line(line, body.scheme)
        except ValueError as e:
            errors.append({"line": n, "error": str(e)})     # không trả lại nội dung dòng (có mật khẩu)
            continue
        if db.row("SELECT 1 FROM proxies WHERE scheme = ? AND host = ? AND port = ? AND username = ?",
                  p.scheme, p.host, p.port, p.username):
            dup += 1
            continue
        added.append(db.execute(
            "INSERT INTO proxies(scheme, host, port, username, password, label, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            p.scheme, p.host, p.port, p.username, p.password, label, db.now()))
    return {"added": added, "duplicates": dup, "errors": errors}


class ProxyPatch(BaseModel):
    label: str


@router.patch("/api/proxies/{proxy_id}")
def patch_proxy(proxy_id: int, body: ProxyPatch):
    _proxy(proxy_id)
    db.update("proxies", "id", proxy_id, label=body.label.strip())
    return {"ok": True}


@router.delete("/api/proxies/{proxy_id}")
def delete_proxy(proxy_id: int):
    _proxy(proxy_id)
    using = [d["name"] or d["serial"] for d in db.rows("SELECT * FROM devices WHERE proxy_id = ?", proxy_id)]
    using += [f"tài khoản {a['username']}" for a in db.rows(
        "SELECT username FROM accounts WHERE proxy_id = ? AND deleted_at IS NULL", proxy_id)]
    if using:
        raise HTTPException(409, f"Proxy đang gán cho {', '.join(using)} — đổi proxy của máy / tài khoản trước")
    db.execute("UPDATE accounts SET proxy_id = NULL WHERE proxy_id = ?", proxy_id)     # kênh đã xoá
    db.execute("DELETE FROM proxies WHERE id = ?", proxy_id)
    return {"ok": True}


@router.post("/api/proxies/{proxy_id}/check")
def check_proxy(proxy_id: int):
    return _save_check(proxy_id, check(Proxy.from_row(_proxy(proxy_id))))


@router.post("/api/proxies/check-all")
def check_all():
    rows = db.rows("SELECT * FROM proxies")
    with ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(lambda r: check(Proxy.from_row(r)), rows))
    for r, res in zip(rows, results):
        _save_check(r["id"], res)
    return {"checked": len(rows), "ok": sum(res["ok"] for res in results)}


class DeviceProxy(BaseModel):
    proxy_id: int | None


def _connected(serial: str) -> bool:
    from .worker import all_devices
    return all_devices().get(serial, {}).get("state") == "device"


def _device_op(serial: str, label: str, fn):
    from .worker import DeviceBusy, worker
    try:
        return worker.device_op(serial, label, fn)
    except DeviceBusy as e:
        raise HTTPException(409, f"Thiết bị đang bận: {e}")
    except StepError as e:
        raise HTTPException(502, str(e))


@router.put("/api/devices/{serial}/proxy")
def set_device_proxy(serial: str, body: DeviceProxy):
    """Gán (hoặc bỏ) proxy cho máy. Máy đang cắm thì nạp/tắt ngay; không thì nạp trước bài đầu tiên."""
    if db.row("SELECT 1 FROM devices WHERE serial = ?", serial) is None:
        raise HTTPException(404, "Không có thiết bị này")
    if body.proxy_id is not None:
        _proxy(body.proxy_id)
    db.update("devices", "serial", serial, proxy_id=body.proxy_id, proxy_error="")
    if not _connected(serial):
        return {"applied": False}
    if body.proxy_id is None:
        _device_op(serial, "tắt proxy", lambda: disable(serial))
        return {"applied": True}
    return {"applied": True, **_device_op(serial, "bật proxy", lambda: ensure(serial, force=True))}


class AccountProxy(BaseModel):
    proxy_id: int | None = None


@router.put("/api/accounts/{account_id}/proxy")
def set_account_proxy(account_id: int, body: AccountProxy):
    """Gán (hoặc bỏ) proxy riêng cho tài khoản app Android (None = theo proxy của máy). Không nạp ngay: Gami nạp vào
    sing-box trước việc kế tiếp của tài khoản (bài đăng, đổi nhạc…), vì máy có thể đang làm việc cho tài khoản khác."""
    a = db.row("SELECT * FROM accounts WHERE id = ? AND deleted_at IS NULL", account_id)
    if not a:
        raise HTTPException(404, "Không có tài khoản này")
    app = APPS.get(a["platform"])
    if a["device_serial"] == db.WEB_SERIAL or a["platform"] in BROWSER_APPS:
        raise HTTPException(400, "Kênh đăng bằng Chrome: chọn proxy ở ô Chrome của kênh")
    if a["platform"] in IOS_APPS:
        raise HTTPException(400, "Chưa hỗ trợ proxy cho tài khoản trên iPhone")
    if body.proxy_id is not None:
        _proxy(body.proxy_id)
        if app is not None and app.profile:
            raise HTTPException(400, f"{app.name} chạy ở hồ sơ {app.profile} mà VPN sing-box chỉ phủ hồ sơ chính — "
                                     "app sẽ ra mạng thẳng, không qua proxy")
    if db.row("SELECT 1 FROM posts WHERE (account_id = ? OR run_account_id = ?) AND status = 'running'",
              account_id, account_id):
        raise HTTPException(409, "Tài khoản đang đăng bài — chờ xong rồi đổi proxy")
    db.update("accounts", "id", account_id, proxy_id=body.proxy_id)
    return {"ok": True}


@router.post("/api/accounts/{account_id}/proxy/check")
def check_account_proxy(account_id: int, force: bool = False):
    """Nạp proxy cho việc của tài khoản (riêng, không thì của máy) vào sing-box và hỏi IP máy thấy, như trước một bài
    của tài khoản. Không có proxy nào: tắt VPN Gami đã nạp trước đó (nếu còn) → {"proxy": False}."""
    a = db.row("SELECT * FROM accounts WHERE id = ? AND deleted_at IS NULL", account_id)
    if not a:
        raise HTTPException(404, "Không có tài khoản này")
    serial = a["device_serial"]
    if serial == db.WEB_SERIAL or a["platform"] in BROWSER_APPS or a["platform"] in IOS_APPS:
        raise HTTPException(400, "Chỉ kiểm tra được proxy của tài khoản app Android")
    if (app := APPS.get(a["platform"])) is not None and (why := blocks_app(serial, app, account_id)):
        raise HTTPException(400, why)
    if not _connected(serial):
        raise HTTPException(409, "Máy chưa kết nối")
    r = _device_op(serial, f"kiểm tra proxy {a['username']}",
                   lambda: ensure(serial, force=force, account_id=account_id))
    return {"proxy": r is not None, **(r or {})}


@router.post("/api/devices/{serial}/proxy/check")
def check_device_proxy(serial: str, force: bool = False):
    """Kiểm tra máy có đang ra mạng qua proxy được gán không (force: nạp lại vào sing-box dù đang ổn)."""
    if not (db.row("SELECT proxy_id FROM devices WHERE serial = ?", serial) or {}).get("proxy_id"):
        raise HTTPException(400, "Máy chưa gán proxy")
    if not _connected(serial):
        raise HTTPException(409, "Máy chưa kết nối")
    return _device_op(serial, "kiểm tra proxy", lambda: ensure(serial, force=force))


@router.get("/api/devices/{serial}/singbox.json")
def singbox_profile(serial: str):
    """Cấu hình sing-box của máy — app sing-box trên máy tải qua adb reverse (hồ sơ Remote "Gami")."""
    dev = db.row("SELECT proxy_id FROM devices WHERE serial = ?", serial)
    if serial not in _want and (not dev or not dev["proxy_id"]):
        raise HTTPException(404, "Máy chưa gán proxy")
    p = _want.get(serial) or Proxy.from_row(_proxy(dev["proxy_id"]))
    _served[serial] = (p.fingerprint(), time.time())
    return singbox_config(p)
