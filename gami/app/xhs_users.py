"""Hồ sơ Chrome đăng nhập Xiaohongshu (rednote) của Gami: đăng nhập QR, khoá hồ sơ, tải video bài XHS.

- Đăng nhập: POST /api/xhs/login mở cửa sổ Chrome ở rednote.com để quét QR bằng app 小红书. Hồ sơ ở
  <GAMI_DATA_DIR>/xhs-chrome (đổi bằng GAMI_XHS_PROFILE), không dùng chung với Chrome của người dùng hay hồ sơ Douyin.
  Đăng xuất = xoá hồ sơ.
- Một Chrome cho hồ sơ một lúc (_busy): cửa sổ đăng nhập, lượt quét theo dõi kênh (follows.py) và lượt tải video bài
  XHS (krillin_jobs.py) lần lượt dùng hồ sơ.
- Video bài XHS (việc "Từ link", lồng tiếng hay không) do Gami tải bằng hồ sơ này (gami/xhs_user.py): yt-dlp của Gami
  lẫn của Krillin không có cookie đăng nhập nên không tải được. Việc lồng tiếng thì Gami tải rồi đẩy file sang Krillin.
"""

from __future__ import annotations

import contextlib
import logging
import os
import shutil
import threading
from pathlib import Path

from fastapi import APIRouter, HTTPException

from .. import xhs_user
from ..douyin_user import DouyinError
from ..source_video import SourceError
from . import db

log = logging.getLogger("gami.xhs")

PROFILE = Path(os.environ.get("GAMI_XHS_PROFILE") or db.DATA_DIR / "xhs-chrome")
BUSY_WAIT = 20                              # tải video chờ hồ sơ rảnh tối đa ngần ấy giây, quá thì để vòng sau

_busy = threading.Lock()
_login: dict = {"open": False, "error": "", "stop": None}
router = APIRouter()


class Busy(SourceError):
    """Hồ sơ rednote đang được dùng (cửa sổ đăng nhập / đang quét kênh): việc chờ vòng sau, không tính là lỗi."""


# ---------------------------------------------------------------- dữ liệu
def video_jobs() -> dict[str, dict]:
    """mã bài XHS → việc Từ link tiêu biểu (như douyin_users.video_jobs)."""
    from . import douyin_users      # nhập muộn: douyin_users nhập krillin_jobs, krillin_jobs nhập module này
    return douyin_users.video_jobs("xhs")


def status() -> dict:
    return {"login": {**xhs_user.login_status(PROFILE), "window": _login["open"], "error": _login["error"]}}


@contextlib.contextmanager
def _use(what: str):
    """Giữ hồ sơ trong khối (chờ tối đa BUSY_WAIT giây, quá thì Busy)."""
    if not _busy.acquire(timeout=BUSY_WAIT):
        raise Busy(f"Hồ sơ rednote đang bận ({'cửa sổ đăng nhập đang mở' if _login['open'] else 'đang quét kênh'}) — "
                   f"{what} khi xong")
    try:
        yield
    finally:
        _busy.release()


def note(url: str) -> dict:
    """Thông tin bài (mô tả, link video) bằng hồ sơ đã đăng nhập. Lỗi → SourceError."""
    if not xhs_user.login_status(PROFILE)["logged_in"]:
        raise SourceError("Chưa đăng nhập rednote — vào trang Theo dõi kênh bấm “Đăng nhập rednote” (quét QR bằng app 小红书)")
    with _use("đọc bài"):
        try:
            return xhs_user.note(PROFILE, url)
        except DouyinError as e:
            raise SourceError(str(e)) from None


def download(url: str, dest: Path, info: dict | None = None) -> dict:
    """Tải video bài XHS về dest → thông tin bài. Lỗi → SourceError (Busy: hồ sơ bận, thử vòng sau)."""
    info = info or note(url)
    try:
        return xhs_user.download(PROFILE, url, dest, info)     # tải từ CDN bằng HTTP, không cần giữ hồ sơ
    except DouyinError as e:
        raise SourceError(str(e)) from None


# ---------------------------------------------------------------- đăng nhập
@router.get("/api/xhs/status")
def xhs_status():
    return status()


@router.post("/api/xhs/login")
def xhs_login():
    """Mở cửa sổ Chrome ở rednote.com để quét QR bằng app 小红书 (đăng nhập lại / tự xác minh captcha cũng ở đây)."""
    if _login["open"]:
        return status()
    if not _busy.acquire(blocking=False):
        raise HTTPException(409, "Gami đang dùng hồ sơ rednote (quét kênh / tải video) — đợi xong rồi đăng nhập")
    stop = threading.Event()
    _login.update(open=True, error="", stop=stop)

    def run():
        try:
            r = xhs_user.login_window(PROFILE, stop)
            log.info("Đã đăng nhập rednote: %s", r["nickname"] or r["user_id"])
        except DouyinError as e:
            _login["error"] = str(e)
        except Exception as e:
            log.exception("Lỗi cửa sổ đăng nhập rednote")
            _login["error"] = f"{type(e).__name__}: {e}"
        finally:
            _login["open"] = False
            _busy.release()

    threading.Thread(target=run, name="xhs-login", daemon=True).start()
    return status()


@router.post("/api/xhs/login/close")
def xhs_login_close():
    if _login["open"] and _login["stop"]:
        _login["stop"].set()
    return status()


@router.post("/api/xhs/logout")
def xhs_logout():
    """Xoá hồ sơ Chrome rednote của Gami. Chrome của người dùng không bị ảnh hưởng."""
    if not _busy.acquire(blocking=False):
        raise HTTPException(409, "Hồ sơ rednote đang được dùng (cửa sổ đăng nhập, quét kênh hoặc tải video)")
    try:
        shutil.rmtree(PROFILE, ignore_errors=True)
        _login["error"] = ""
    finally:
        _busy.release()
    return status()


def close() -> None:
    """App tắt: đóng cửa sổ đăng nhập (Chrome của Gami không sót lại)."""
    if _login["stop"]:
        _login["stop"].set()
