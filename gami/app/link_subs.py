"""Font chữ cho vietsub bài "Từ link" (gami/subfonts.py, gami/subtitles.py): danh sách font, tải lên / xoá font,
ảnh mẫu để chọn font / cỡ / kiểu trên form.

- Font tải lên nằm ở <GAMI_DATA_DIR>/fonts. Tải lên thì kiểm tra: đúng file font, libass chọn được (ffmpeg thật),
  thiếu chữ tiếng Việt thì vẫn nhận nhưng giao diện cảnh báo.
- Tải lên được cả file nén .zip / .rar / .7z (gami/font_archive.py): lấy các font bên trong. File nén có mật khẩu →
  lỗi kèm `password: "need" | "wrong"`, giao diện hỏi mật khẩu rồi gửi lại file đó kèm trường `password`.
- Xoá font mà việc đang chờ còn dùng: việc đó gắn bằng font mặc định (krillin_jobs ghi cảnh báo vào log).
- Ảnh mẫu: vùng quanh một câu phụ đề ở chỗ đặt mặc định, nền là khung hình của video Từ link gần nhất chưa gắn vietsub
  (không có thì nền chuyển màu).
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response

from .. import font_archive, subfonts, subtitles
from ..subfonts import FontError, FontInfo
from . import db

log = logging.getLogger("gami.subtitles")

router = APIRouter()
MAX_FILES = 20


def fonts_dir() -> Path:
    return db.DATA_DIR / "fonts"


def find(font_id: str) -> FontInfo | None:
    return subfonts.find(font_id, fonts_dir())


def _list() -> list[dict]:
    return [f.public() for f in subfonts.catalog(fonts_dir())]


@router.get("/api/subs/fonts")
def list_fonts():
    return {"fonts": _list(), "default": subfonts.DEFAULT_FONT, "sizes": subtitles.SIZES,
            "default_size": subtitles.DEFAULT_SIZE}


@router.get("/api/subs/fonts/{font_id}/file")
def font_file(font_id: str):
    """File font cho @font-face của giao diện (vẽ tên font bằng chính font đó)."""
    f = find(font_id)
    if not f:
        raise HTTPException(404, "Không có font này")
    kind = "font/otf" if f.path.suffix.lower() == ".otf" else "font/ttf"
    return FileResponse(f.path, media_type=kind, headers={"Cache-Control": "max-age=86400"})


@router.post("/api/subs/fonts")
def upload_fonts(files: Annotated[list[UploadFile], File()], password: Annotated[str, Form()] = ""):
    """Tải lên font .ttf / .otf, hoặc file nén .zip / .rar / .7z chứa font. Có file lỗi thì vẫn nhận các file còn lại;
    lỗi hết → 400 — trừ khi có file nén cần mật khẩu (200, `added` rỗng, để giao diện hỏi mật khẩu)."""
    if len(files) > MAX_FILES:
        raise HTTPException(400, f"Tối đa {MAX_FILES} file một lần")
    added, errors = [], []
    for up in files:
        name = up.filename or "font"
        if font_archive.is_archive(name):
            try:
                items = [(f"{name} › {n}", n, blob)
                         for n, blob in font_archive.unpack(name, up.file.read(font_archive.MAX_ARCHIVE + 1), password)]
            except font_archive.NeedPassword as e:
                errors.append({"file": name, "error": str(e), "password": "wrong" if e.wrong else "need"})
                continue
            except FontError as e:
                errors.append({"file": name, "error": str(e)})
                continue
        else:
            items = [(name, name, up.file.read(subfonts.MAX_UPLOAD + 1))]
        for shown, fname, blob in items:
            try:
                added.append(_add(fname, blob))
            except FontError as e:
                errors.append({"file": shown, "error": str(e)})
    if not added and not any(e.get("password") for e in errors):
        raise HTTPException(400, "; ".join(f"{e['file']}: {e['error']}" for e in errors) or "Không có file nào")
    return {"fonts": _list(), "added": added, "errors": errors}


def _add(filename: str, data: bytes) -> dict:
    font, new = subfonts.save(filename, data, fonts_dir())
    if new:
        try:
            subtitles.check_font(font)
        except subtitles.SubtitleError as e:
            font.path.unlink(missing_ok=True)
            raise FontError(str(e)) from None
        log.info("Font vietsub mới: %s (%s)%s", font.label, font.path.name,
                 f" — thiếu {len(font.missing)} chữ tiếng Việt" if font.missing else "")
    return {**font.public(), "new": new}


@router.delete("/api/subs/fonts/{font_id}")
def delete_font(font_id: str):
    try:
        f = subfonts.delete(font_id, fonts_dir())
    except FontError as e:
        raise HTTPException(400, str(e))
    log.info("Đã xoá font vietsub %s (%s)", f.label, f.path.name)
    return {"fonts": _list()}


def _background() -> Path | None:
    """Video dọc của việc Từ link gần nhất chưa gắn vietsub (để ảnh mẫu không lẫn phụ đề cũ)."""
    media = db.MEDIA_DIR.resolve()
    for j in db.rows("SELECT video_path, options, video_info FROM link_jobs WHERE status = 'done' AND video_path != '' "
                     "ORDER BY id DESC LIMIT 30"):
        try:
            if json.loads(j["options"] or "{}").get("subs"):
                continue
            out = json.loads(j["video_info"] or "{}").get("out") or [0, 0]
        except (ValueError, AttributeError):
            continue
        path = Path(j["video_path"])
        if out[1] > out[0] and path.parent.resolve() == media and path.is_file():
            return path
    return None


@router.get("/api/subs/sample")
def sample(font: str = "", size: int = subtitles.DEFAULT_SIZE, style: str = subtitles.DEFAULT_STYLE,
           case: str = subtitles.DEFAULT_CASE, color: str = "", edge: str = "", fill: str = ""):
    """Ảnh JPEG vùng phụ đề (960×540 trên khung 9:16) với một câu mẫu theo font / cỡ / kiểu / kiểu chữ / màu đang chọn
    trên form. Màu "#RRGGBB" (rỗng = mặc định): color = chữ, edge = viền hoặc hộp nền, fill = màu tô Karaoke."""
    f = find(font or subfonts.DEFAULT_FONT)
    if not f:
        raise HTTPException(404, "Không có font này")
    if style not in subtitles.STYLES:
        raise HTTPException(400, "Kiểu phụ đề không hợp lệ")
    if case not in subtitles.CASES:
        raise HTTPException(400, "Kiểu chữ không hợp lệ")
    try:
        colors = subtitles.palette({"text": color, "edge": edge, "fill": fill})
    except subtitles.SubtitleError as e:
        raise HTTPException(400, str(e))
    lo, hi = subtitles.SIZE_RANGE
    with tempfile.TemporaryDirectory(prefix="gami-subsample-") as d:
        out = Path(d) / "sample.jpg"
        try:
            subtitles.sample(out, f, max(lo, min(hi, size)), style, _background(), case=case, colors=colors)
        except subtitles.SubtitleError as e:
            raise HTTPException(500, str(e))
        return Response(out.read_bytes(), media_type="image/jpeg", headers={"Cache-Control": "no-store"})
