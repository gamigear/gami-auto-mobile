"""Logo watermark riêng của từng tài khoản, gắn vào video bài "Từ link" (lồng tiếng hay không) lúc chạy bài.

- accounts.watermark = JSON {on, logo, pos, opacity, size} (gami/watermark.py); file logo ở <GAMI_DATA_DIR>/watermarks.
- Gắn lúc chạy bài (Worker.run_post), không gắn lúc chuyển khung: việc Từ link có thể tạo khi chưa chọn kênh hoặc đổi
  kênh sau, nên logo luôn theo kênh thật sự đăng; file trong media/ giữ sạch, đổi logo / vị trí áp cho cả bài đã tạo.
  Video có logo ghi ra thư mục tạm, chạy bài xong thì xoá.
- Bài tải lên từ máy và bài Google Drive không gắn logo.
- Lỗi gắn logo (logo mất, ffmpeg lỗi) xảy ra trước khi bấm Đăng → worker thử lại như lỗi khác; không đăng khi thiếu logo.
"""

from __future__ import annotations

import contextlib
import json
import logging
import tempfile
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from .. import watermark
from ..watermark import OPACITY, POSITIONS, SIZE, WatermarkError
from . import db

log = logging.getLogger("gami.watermark")

SOURCES = ("krillin", "link")       # posts.source của bài "Từ link"


def logo_dir() -> Path:
    return db.DATA_DIR / "watermarks"


def tmp_dir() -> Path:
    d = db.DATA_DIR / "watermark-tmp"
    d.mkdir(parents=True, exist_ok=True)
    for f in d.iterdir():       # sót lại khi app tắt giữa chừng
        try:
            if time.time() - f.stat().st_mtime > 86400:
                f.unlink()
        except OSError:
            pass
    return d


def settings(account: dict | None) -> dict:
    return watermark.normalize((account or {}).get("watermark"))


def for_post(post: dict) -> tuple[Path, dict] | None:
    """(file logo, cài đặt) nếu bài cần gắn logo; None nếu không. Bật mà mất file logo -> WatermarkError."""
    if post.get("source") not in SOURCES or not post.get("account_id"):
        return None
    s = settings(db.row("SELECT watermark FROM accounts WHERE id = ?", post["account_id"]))
    if not s["on"]:
        return None
    logo = logo_dir() / s["logo"]
    if not logo.is_file():
        raise WatermarkError("Không thấy file logo watermark của tài khoản — tải lại logo hoặc tắt watermark "
                             "ở trang Tài khoản")
    return logo, s


@contextlib.contextmanager
def applied(post: dict, video: Path, on_device: str = ""):
    """-> video để đăng: bài Từ link của tài khoản bật watermark thì là bản có logo (file tạm), không thì video gốc."""
    wm = for_post(post)
    if wm is None:
        yield video
        return
    if on_device:       # bài Từ link luôn là file trên Mac; video đã nằm sẵn trên máy thì không gắn được
        raise WatermarkError("Video đã được đẩy sẵn vào máy, không gắn logo được")
    logo, s = wm
    tmp = tmp_dir() / f"wm{post.get('id', '')}_{uuid.uuid4().hex[:6]}.mp4"
    log.info("Đang gắn logo watermark (%s)", watermark.describe(s))
    try:
        watermark.apply(video, tmp, logo, s)
        log.info("Đã gắn logo watermark")
        yield tmp
    finally:
        tmp.unlink(missing_ok=True)


# ---------------------------------------------------------------- API
router = APIRouter()


def _account(account_id: int) -> dict:
    a = db.row("SELECT * FROM accounts WHERE id = ? AND deleted_at IS NULL", account_id)
    if not a:
        raise HTTPException(404, "Không có tài khoản này")
    return a


def _save(account_id: int, s: dict) -> dict:
    db.update("accounts", "id", account_id, watermark=json.dumps(s))
    from . import hub_stage     # nhập muộn: hub_stage nhập module này
    hub_stage.account_changed(account_id)       # bản trên hub mang logo cũ: đẩy lại
    return watermark.normalize(s)


class WatermarkPatch(BaseModel):
    on: bool | None = None
    pos: str | None = None          # tl | tr | ml | mr | bl | br
    opacity: int | None = None      # % độ đậm
    size: int | None = None         # % chiều rộng khung


@router.patch("/api/accounts/{account_id}/watermark")
def patch_watermark(account_id: int, body: WatermarkPatch):
    s = settings(_account(account_id))
    fields = body.model_dump(exclude_none=True)
    if "pos" in fields and fields["pos"] not in POSITIONS:
        raise HTTPException(400, "Vị trí logo không hợp lệ")
    for key, (lo, hi), label in (("opacity", OPACITY, "Độ đậm"), ("size", SIZE, "Cỡ logo")):
        if key in fields and not lo <= fields[key] <= hi:
            raise HTTPException(400, f"{label} phải từ {lo} đến {hi}%")
    if fields.get("on") and not s["logo"]:
        raise HTTPException(400, "Chưa có logo — tải ảnh logo lên trước")
    return {"watermark": _save(account_id, {**s, **fields})}


@router.post("/api/accounts/{account_id}/watermark/logo")
def upload_logo(account_id: int, file: UploadFile = File(...)):
    """Tải logo mới (thay logo cũ). Không tự bật watermark: bật bằng PATCH on=true."""
    s = settings(_account(account_id))
    data = file.file.read(watermark.MAX_UPLOAD + 1)
    name = f"acc{account_id}_{uuid.uuid4().hex[:8]}.png"
    try:
        size = watermark.save_logo(data, logo_dir() / name)
    except WatermarkError as e:
        raise HTTPException(400, str(e))
    if s["logo"] and s["logo"] != name:
        (logo_dir() / s["logo"]).unlink(missing_ok=True)
    log.info("Tài khoản #%s: logo watermark mới %s (%d×%d)", account_id, name, *size)
    return {"watermark": _save(account_id, {**s, "logo": name}), "logo_size": list(size)}


@router.delete("/api/accounts/{account_id}/watermark/logo")
def delete_logo(account_id: int):
    s = settings(_account(account_id))
    if s["logo"]:
        (logo_dir() / s["logo"]).unlink(missing_ok=True)
    return {"watermark": _save(account_id, {**s, "logo": "", "on": False})}


@router.get("/api/accounts/{account_id}/watermark/logo")
def get_logo(account_id: int):
    s = settings(db.row("SELECT watermark FROM accounts WHERE id = ?", account_id))
    logo = logo_dir() / s["logo"] if s["logo"] else None
    if not logo or not logo.is_file():
        raise HTTPException(404, "Chưa có logo")
    return FileResponse(logo, media_type="image/png", headers={"Cache-Control": "max-age=86400"})


def _preview_video(account_id: int, post_id: int | None) -> Path | None:
    """Video lấy khung hình xem trước: video của bài post_id; không có thì bài Từ link mới nhất của tài khoản,
    rồi bài bất kỳ của tài khoản có file trên Mac. Không có -> None (nền xám)."""
    media = db.MEDIA_DIR.resolve()

    def local(p: dict | None) -> Path | None:
        path = Path(p["video_path"]) if p else None
        return path if path and path.parent.resolve() == media and path.is_file() else None

    if post_id is not None:
        return local(db.row("SELECT video_path FROM posts WHERE id = ?", post_id))
    for sql in ("SELECT video_path FROM posts WHERE account_id = ? AND source IN ('krillin', 'link') "
                "ORDER BY id DESC LIMIT 20",
                "SELECT video_path FROM posts WHERE account_id = ? AND video_path NOT LIKE 'gdrive:%' "
                "ORDER BY id DESC LIMIT 20"):
        for p in db.rows(sql, account_id):
            if found := local(p):
                return found
    return None


@router.get("/api/accounts/{account_id}/watermark/preview")
def preview_watermark(account_id: int, pos: str | None = None, opacity: int | None = None, size: int | None = None,
                      post_id: int | None = None):
    """Ảnh JPEG khung hình có logo, theo cài đặt đã lưu hoặc giá trị đang chỉnh (pos/opacity/size, chưa lưu)."""
    a = db.row("SELECT * FROM accounts WHERE id = ?", account_id)
    if not a:
        raise HTTPException(404, "Không có tài khoản này")
    s = settings(a)
    if not s["logo"] or not (logo_dir() / s["logo"]).is_file():
        raise HTTPException(404, "Chưa có logo")
    over = {k: v for k, v in (("pos", pos), ("opacity", opacity), ("size", size)) if v is not None}
    s = watermark.normalize({**s, **over})
    with tempfile.TemporaryDirectory(prefix="gami-wm-") as d:
        out = Path(d) / "preview.jpg"
        try:
            watermark.preview(_preview_video(account_id, post_id), logo_dir() / s["logo"], s, out)
        except WatermarkError as e:
            raise HTTPException(500, str(e))
        return Response(out.read_bytes(), media_type="image/jpeg", headers={"Cache-Control": "no-store"})
