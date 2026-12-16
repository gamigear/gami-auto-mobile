"""Clone trang user Douyin trong "Từ link": dán link trang user (douyin.com/user/<sec_uid> hoặc link rút gọn v.douyin.com
dẫn tới trang user) → Gami đọc danh sách video (gami/douyin_user.py: Chrome headless với hồ sơ đã đăng nhập Douyin) →
người dùng chọn video → mỗi video thành 1 việc "Từ link" như dán link video (POST /api/link-jobs, trường `videos`).

- Đăng nhập: POST /api/douyin/login mở cửa sổ Chrome để quét QR bằng app Douyin. Hồ sơ Chrome ở
  <GAMI_DATA_DIR>/douyin-chrome (đổi bằng GAMI_DOUYIN_PROFILE), không dùng chung với Chrome của người dùng.
  Đăng xuất = xoá hồ sơ.
- Chọn sẵn N video mới nhất chưa làm (mặc định 20, tối đa 100). Video đã làm (việc đang chạy hoặc đã xong cùng mã
  video douyin:<id>) không chọn được và không bao giờ tạo lại; video lần trước lỗi / huỷ thì làm lại được.
- Một Chrome cho hồ sơ một lúc: đang mở cửa sổ đăng nhập thì chưa đọc trang user được, và ngược lại.
- Lượt đọc giữ trong bộ nhớ (vài lượt gần nhất); app khởi động lại thì dán link lại là đọc lại.
"""

from __future__ import annotations

import logging
import os
import shutil
import threading
import uuid
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import douyin_user
from ..douyin_user import DouyinError, NeedLogin
from . import db, krillin_jobs

log = logging.getLogger("gami.douyin")

PROFILE = Path(os.environ.get("GAMI_DOUYIN_PROFILE") or db.DATA_DIR / "douyin-chrome")
DEFAULT_WANT = 20
KEEP_SCANS = 8
TAKEN = (*krillin_jobs.ACTIVE, "done")      # việc của video coi như đã làm

_busy = threading.Lock()                    # hồ sơ Chrome đang được dùng (cửa sổ đăng nhập hoặc lượt đọc)
_login: dict = {"open": False, "error": "", "stop": None}
_scans: dict[str, dict] = {}
router = APIRouter()


# ---------------------------------------------------------------- dữ liệu
def video_jobs(site: str = "douyin") -> dict[str, dict]:
    """mã video → việc tiêu biểu: việc đang chạy / đã xong mới nhất; không có thì việc mới nhất (lỗi / huỷ).
    site: tiền tố source_key (douyin | xhs)."""
    krillin_jobs._backfill_keys()
    out: dict[str, dict] = {}
    for r in db.rows("SELECT id, source_key, status, post_id FROM link_jobs WHERE source_key LIKE ? ORDER BY id DESC",
                     f"{site}:%"):
        aid = r.pop("source_key")[len(site) + 1:]
        cur = out.get(aid)
        if cur is None or (cur["status"] not in TAKEN and r["status"] in TAKEN):
            out[aid] = r
    return out


def taken(jobs: dict[str, dict]) -> set[str]:
    return {aid for aid, j in jobs.items() if j["status"] in TAKEN}


def sec_uid_of(url: str) -> str:
    """sec_uid của link trang user (link rút gọn thì mở chuyển hướng như link video). Không phải trang user → 400."""
    key, sure = krillin_jobs.link_keys([url])[url]
    if key.startswith("dyuser:"):
        return key[7:]
    if not sure:
        raise HTTPException(502, "Chưa mở được link rút gọn Douyin (mạng?) — thử lại sau ít phút")
    raise HTTPException(400, "Không phải link trang user Douyin (dạng douyin.com/user/… hoặc link rút gọn dẫn tới trang user)")


def _view(s: dict) -> dict:
    """Lượt đọc cho giao diện: video mới nhất trước, kèm việc đã có của từng video."""
    jobs = video_jobs()
    vids = sorted(s["videos"], key=lambda v: v["create_time"], reverse=True)
    return {**{k: v for k, v in s.items() if k not in ("stop", "videos")},
            "videos": [{**v, "job": jobs.get(v["id"]), "taken": jobs.get(v["id"], {}).get("status") in TAKEN} for v in vids]}


def _running() -> dict | None:
    return next((s for s in _scans.values() if s["status"] == "running"), None)


# ---------------------------------------------------------------- đăng nhập
def status() -> dict:
    return {"login": {**douyin_user.login_status(PROFILE), "window": _login["open"], "error": _login["error"]},
            "scan": (r := _running()) and r["id"]}


@router.get("/api/douyin/status")
def douyin_status():
    return status()


@router.post("/api/douyin/login")
def douyin_login():
    """Mở cửa sổ Chrome ở trang Douyin để quét QR bằng app Douyin (đăng nhập lại / tự xác minh captcha cũng ở đây)."""
    if _login["open"]:
        return status()
    if not _busy.acquire(blocking=False):
        raise HTTPException(409, "Gami đang đọc trang user Douyin — đợi xong rồi đăng nhập")
    stop = threading.Event()
    _login.update(open=True, error="", stop=stop)

    def run():
        try:
            r = douyin_user.login_window(PROFILE, stop)
            log.info("Đã đăng nhập Douyin: %s", r["nickname"] or "?")
        except DouyinError as e:
            _login["error"] = str(e)
        except Exception as e:
            log.exception("Lỗi cửa sổ đăng nhập Douyin")
            _login["error"] = f"{type(e).__name__}: {e}"
        finally:
            _login["open"] = False
            _busy.release()

    threading.Thread(target=run, name="douyin-login", daemon=True).start()
    return status()


@router.post("/api/douyin/login/close")
def douyin_login_close():
    if _login["open"] and _login["stop"]:
        _login["stop"].set()
    return status()


@router.post("/api/douyin/logout")
def douyin_logout():
    """Xoá hồ sơ Chrome của Gami (cookie đăng nhập Douyin). Chrome của người dùng không bị ảnh hưởng."""
    if not _busy.acquire(blocking=False):
        raise HTTPException(409, "Hồ sơ Douyin đang được dùng (cửa sổ đăng nhập hoặc đang đọc trang user)")
    try:
        shutil.rmtree(PROFILE, ignore_errors=True)
        _login["error"] = ""
    finally:
        _busy.release()
    return status()


# ---------------------------------------------------------------- đọc trang user
class ScanIn(BaseModel):
    url: str
    limit: int = DEFAULT_WANT       # số video mới (chưa làm) cần lấy, mới nhất trước


@router.post("/api/douyin/user-scan")
def start_scan(body: ScanIn):
    urls = krillin_jobs.extract_urls(body.url) or [body.url.strip()]
    sec = sec_uid_of(urls[0])
    want = max(1, min(body.limit, douyin_user.MAX_WANT))
    if (cur := _running()) and cur["sec_uid"] == sec:
        return _view(cur)
    if cur:
        raise HTTPException(409, "Đang đọc một trang user khác — đợi xong hoặc bấm Dừng")
    if _login["open"]:
        raise HTTPException(409, "Cửa sổ đăng nhập Douyin đang mở — quét QR xong (hoặc đóng cửa sổ) rồi thử lại")
    if not _busy.acquire(blocking=False):
        raise HTTPException(409, "Hồ sơ Douyin đang bận, thử lại sau vài giây")
    s = {"id": uuid.uuid4().hex[:10], "url": urls[0], "sec_uid": sec, "want": want, "status": "running", "error": "",
         "need_login": False, "user": {}, "videos": [], "scanned": 0, "fresh": 0, "has_more": True, "end": "",
         "pick": [], "retry": 0, "started_at": db.now(), "finished_at": None, "stop": threading.Event()}
    _scans[s["id"]] = s
    for old in list(_scans)[:-KEEP_SCANS]:
        _scans.pop(old, None)

    def progress(p: dict) -> None:
        s.update(scanned=p["scanned"], fresh=p["fresh"], user=p["user"] or s["user"], retry=p.get("retry", 0))

    def run():
        try:
            done = taken(video_jobs())
            r = douyin_user.scan(PROFILE, sec, want, done, progress, s["stop"])
            s.update(user=r["user"] or s["user"], videos=r["videos"], has_more=r["has_more"], end=r["end"],
                     scanned=len(r["videos"]), pick=douyin_user.pick(r["videos"], want, done),
                     fresh=len(douyin_user.fresh(r["videos"], done)), status="done")
            log.info("Trang user Douyin %s: %d video, %d chưa làm (%s)", s["user"].get("nickname") or sec,
                     len(r["videos"]), s["fresh"], r["end"])
        except NeedLogin as e:
            s.update(status="failed", error=str(e), need_login=True)
        except DouyinError as e:
            s.update(status="failed", error=str(e))
        except Exception as e:
            log.exception("Lỗi khi đọc trang user Douyin")
            s.update(status="failed", error=f"{type(e).__name__}: {e}")
        finally:
            s["finished_at"] = db.now()
            _busy.release()

    threading.Thread(target=run, name="douyin-user-scan", daemon=True).start()
    return _view(s)


def _scan(scan_id: str) -> dict:
    s = _scans.get(scan_id)
    if not s:
        raise HTTPException(404, "Lượt đọc này không còn (app vừa khởi động lại?) — bấm Lấy danh sách video lần nữa")
    return s


@router.get("/api/douyin/user-scan/{scan_id}")
def get_scan(scan_id: str):
    return _view(_scan(scan_id))


@router.post("/api/douyin/user-scan/{scan_id}/stop")
def stop_scan(scan_id: str):
    """Dừng đọc tiếp: giữ các video đã đọc được."""
    s = _scan(scan_id)
    s["stop"].set()
    return _view(s)


def close() -> None:
    """App tắt: đóng cửa sổ đăng nhập / dừng lượt đọc (Chrome của Gami không sót lại)."""
    if _login["stop"]:
        _login["stop"].set()
    for s in _scans.values():
        s["stop"].set()
