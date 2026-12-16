"""Font chữ cho vietsub (gami/subtitles.py): font có sẵn trong repo + font người dùng tải lên.

- Font có sẵn: gami/fonts/<họ font>/*.ttf, đều là font OFL có đủ chữ tiếng Việt (giấy phép: gami/fonts/OFL-*.txt).
- Font tải lên: <GAMI_DATA_DIR>/fonts (trang Từ link → Thêm font), .ttf / .otf. Kiểm tra đọc được và đủ chữ tiếng Việt
  (thiếu thì vẫn nhận nhưng cảnh báo, libass sẽ mượn font khác cho chữ thiếu). Chọn tên cho libass:
  subtitles.ass_name (thử bằng ffmpeg thật).
- Đọc thẳng bảng name / cmap / OS/2 / hhea / head trong file (không cần fontTools). Chưa nhận .ttc (nhiều font một file).
- libass hiểu cỡ chữ ASS là chiều cao dòng winAscent + winDescent chứ không phải em, tỷ lệ này mỗi font một khác
  (Mali 2,1 em, Itim 1,2 em). Nên Gami chọn cỡ theo chiều cao chữ hoa (cap, đo bằng Pillow): cùng một mức "Vừa"
  thì font nào trông cũng to như nhau. Đo kiểm trên 15 font: bề rộng Pillow ở em = cỡ ASS × UPM / (winAscent +
  winDescent) khớp libass trong khoảng 2%.
"""

from __future__ import annotations

import functools
import hashlib
import re
import struct
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path

BUNDLED_DIR = Path(__file__).resolve().parent / "fonts"
DEFAULT_FONT = "BeVietnamPro-ExtraBold"
EXTS = (".ttf", ".otf")
MAX_UPLOAD = 20 * 1024 * 1024
_VI = "aăâbcdđeêghiklmnoôơpqrstuưvxyàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ"
VI_LETTERS = _VI + _VI.upper()
_TALL = "ẤẪỖỮẰẲẨỄÂÊ"       # dấu chồng hai tầng — cao nhất trong tiếng Việt
_DEEP = "gjpqyỵỹ"


class FontError(ValueError):
    pass


@dataclass(frozen=True)
class FontInfo:
    id: str                   # tên file không đuôi — font tải lên không trùng id font có sẵn
    path: Path
    label: str                # tên hiện trên giao diện
    names: tuple[str, ...]    # tên thử cho libass theo thứ tự: tên đầy đủ, họ font, tên PostScript
    upm: int
    line: int                 # chiều cao dòng libass (winAscent + winDescent, đơn vị font)
    descent: int              # phần dưới chân chữ của dòng libass (winDescent)
    cap: float                # chiều cao chữ hoa / em
    top: float                # đỉnh dấu cao nhất (Ấ, Ỗ…) trên chân chữ / em
    bottom: float             # đáy chữ thấp nhất (g, y, ỵ…) dưới chân chữ / em
    missing: str              # chữ tiếng Việt font không có
    variable: bool            # font biến thiên: libass chỉ dùng độ đậm mặc định
    user: bool                # font tải lên (xoá được)

    def public(self) -> dict:
        d = asdict(self)
        return {"id": d["id"], "label": d["label"], "user": d["user"], "missing": d["missing"], "variable": d["variable"],
                "default": self.id == DEFAULT_FONT}


# ---------------------------------------------------------------- đọc file font
def _tables(data: bytes) -> dict[str, bytes]:
    if len(data) < 12:
        raise FontError("File quá ngắn, không phải font")
    tag = data[:4]
    if tag == b"ttcf":
        raise FontError("File .ttc chứa nhiều font — tách ra .ttf / .otf rồi tải lên")
    if tag not in (b"\x00\x01\x00\x00", b"OTTO", b"true"):
        raise FontError("Không phải file font TrueType / OpenType (.ttf / .otf)")
    n = struct.unpack(">H", data[4:6])[0]
    out = {}
    for i in range(n):
        rec = data[12 + 16 * i: 28 + 16 * i]
        if len(rec) < 16:
            raise FontError("File font hỏng (bảng mục lục cụt)")
        t, _, off, ln = struct.unpack(">4sIII", rec)
        if off + ln > len(data):
            raise FontError("File font hỏng (bảng vượt cuối file)")
        out[t.decode("latin-1")] = data[off:off + ln]
    for need in ("name", "cmap", "head", "hhea"):
        if need not in out:
            raise FontError(f"File font thiếu bảng {need}")
    return out


def _names(t: bytes) -> dict[int, str]:
    """name ID → chuỗi, ưu tiên bản Windows tiếng Anh (libass chỉ đọc tên nền Windows)."""
    _, count, so = struct.unpack(">HHH", t[:6])
    best: dict[int, tuple[int, str]] = {}
    for i in range(count):
        pid, eid, lid, nid, ln, off = struct.unpack(">HHHHHH", t[6 + 12 * i: 18 + 12 * i])
        raw = t[so + off: so + off + ln]
        if pid in (0, 3):
            s, pri = raw.decode("utf-16-be", "replace"), 0 if (pid == 3 and lid == 0x409) else 1
        elif pid == 1 and eid == 0:
            s, pri = raw.decode("mac_roman", "replace"), 2
        else:
            continue
        s = s.replace("\x00", "")
        if s.strip() and (nid not in best or pri < best[nid][0]):
            best[nid] = (pri, s)
    return {k: v[1] for k, v in best.items()}


def _cmap(t: bytes) -> set[int]:
    """Các mã Unicode font có hình chữ (bảng cmap định dạng 4 hoặc 12)."""
    n = struct.unpack(">H", t[2:4])[0]
    best = None
    for i in range(n):
        pid, eid, off = struct.unpack(">HHI", t[4 + 8 * i: 12 + 8 * i])
        fmt = struct.unpack(">H", t[off:off + 2])[0]
        rank = {12: 0, 4: 1}.get(fmt)
        if rank is not None and (pid == 0 or (pid == 3 and eid in (1, 10))) and (best is None or rank < best[0]):
            best = (rank, fmt, off)
    cps: set[int] = set()
    if not best:
        return cps
    _, fmt, off = best
    if fmt == 12:
        ng = struct.unpack(">I", t[off + 12: off + 16])[0]
        for i in range(ng):
            s, e, _ = struct.unpack(">III", t[off + 16 + 12 * i: off + 28 + 12 * i])
            if e - s < 0x110000:
                cps.update(range(s, e + 1))
        return cps
    segx2 = struct.unpack(">H", t[off + 6: off + 8])[0]
    seg = segx2 // 2
    ends = struct.unpack(f">{seg}H", t[off + 14: off + 14 + segx2])
    starts = struct.unpack(f">{seg}H", t[off + 16 + segx2: off + 16 + 2 * segx2])
    deltas = struct.unpack(f">{seg}h", t[off + 16 + 2 * segx2: off + 16 + 3 * segx2])
    ro_at = off + 16 + 3 * segx2
    ros = struct.unpack(f">{seg}H", t[ro_at: ro_at + segx2])
    for i in range(seg):
        for c in range(starts[i], ends[i] + 1):
            if c == 0xFFFF:
                continue
            if ros[i] == 0:
                g = (c + deltas[i]) & 0xFFFF
            else:
                p = ro_at + 2 * i + ros[i] + 2 * (c - starts[i])
                g = struct.unpack(">H", t[p:p + 2])[0] if p + 2 <= len(t) else 0
                g = (g + deltas[i]) & 0xFFFF if g else 0
            if g:
                cps.add(c)
    return cps


def _ink(path: Path) -> tuple[float, float, float]:
    """(chiều cao chữ hoa, đỉnh dấu cao nhất, đáy chữ thấp nhất) / em, đo bằng Pillow. Thiếu Pillow: số điển hình."""
    try:
        from PIL import ImageFont
        f = ImageFont.truetype(str(path), 1000)
        cap = -f.getbbox("H", anchor="ls")[1]
        top = max(-f.getbbox(c, anchor="ls")[1] for c in _TALL)
        bottom = max(f.getbbox(c, anchor="ls")[3] for c in _DEEP)
    except Exception:
        return 0.72, 1.0, 0.25
    cap = cap if cap > 100 else 720
    return cap / 1000, max(top, cap) / 1000, max(bottom, 0) / 1000


def _label(nm: dict[int, str], stem: str) -> str:
    fam = (nm.get(16) or nm.get(1) or "").strip()
    sub = (nm.get(17) or nm.get(2) or "").strip()
    full = (nm.get(4) or "").strip()
    if fam and sub and sub.lower() not in ("regular", "normal", "book"):
        label = fam if sub.lower() in fam.lower() else f"{fam} {sub}"
    else:
        label = fam or full or stem
    return label[:60]


def read(path: Path, user: bool = False) -> FontInfo:
    st = path.stat()
    return _read(str(path), st.st_mtime_ns, st.st_size, user)


@functools.lru_cache(maxsize=128)
def _read(path: str, _mtime: int, _size: int, user: bool) -> FontInfo:
    p = Path(path)
    try:
        t = _tables(p.read_bytes())
        nm = _names(t["name"])
        upm = struct.unpack(">H", t["head"][18:20])[0] or 1000
        asc, desc = struct.unpack(">hh", t["hhea"][4:8])
        os2 = t.get("OS/2", b"")
        wa, wd = struct.unpack(">HH", os2[74:78]) if len(os2) >= 78 else (0, 0)
        if wa + wd <= 0:                 # không có OS/2: libass dùng hhea
            wa, wd = asc, -desc
        cps = _cmap(t["cmap"])
    except FontError:
        raise
    except (struct.error, IndexError, ValueError) as e:
        raise FontError(f"File font hỏng: {e}") from None
    names = []
    for n in (nm.get(4), nm.get(1), nm.get(6), nm.get(16)):
        n = (n or "").strip()
        if n and "," not in n and n not in names:     # dấu phẩy làm hỏng dòng Style của ASS
            names.append(n)
    if not names:
        raise FontError("Font không có tên (bảng name rỗng)")
    if not cps:
        raise FontError("Font không có bảng mã Unicode (cmap)")
    cap, top, bottom = _ink(p)
    return FontInfo(id=p.stem, path=p, label=_label(nm, p.stem), names=tuple(names), upm=upm, line=wa + wd,
                    descent=wd, cap=cap, top=top, bottom=bottom,
                    missing="".join(c for c in VI_LETTERS if ord(c) not in cps), variable="fvar" in t, user=user)


# ---------------------------------------------------------------- danh mục
def _scan(folder: Path, user: bool) -> list[FontInfo]:
    if not folder.is_dir():
        return []
    files = folder.rglob("*") if not user else folder.iterdir()
    out = []
    for f in sorted(files):
        if f.is_file() and f.suffix.lower() in EXTS:
            try:
                out.append(read(f, user))
            except (FontError, OSError):
                continue
    return out


def catalog(user_dir: Path | None) -> list[FontInfo]:
    """Font có sẵn (font mặc định đứng đầu) rồi font tải lên, theo tên."""
    bundled = sorted(_scan(BUNDLED_DIR, False), key=lambda f: (f.id != DEFAULT_FONT, f.label.lower()))
    taken = {f.id for f in bundled}
    users = [f for f in _scan(user_dir, True) if f.id not in taken] if user_dir else []
    return bundled + sorted(users, key=lambda f: f.label.lower())


def find(font_id: str, user_dir: Path | None) -> FontInfo | None:
    return next((f for f in catalog(user_dir) if f.id == font_id), None) if font_id else None


def default_font() -> FontInfo:
    for f in _scan(BUNDLED_DIR, False):
        if f.id == DEFAULT_FONT:
            return f
    raise FontError(f"Thiếu font mặc định {DEFAULT_FONT} trong {BUNDLED_DIR}")


def _safe_stem(filename: str) -> str:
    stem = Path(filename or "").stem
    stem = unicodedata.normalize("NFKD", stem.replace("đ", "d").replace("Đ", "D")).encode("ascii", "ignore").decode()
    stem = re.sub(r"[^A-Za-z0-9_-]+", "-", stem).strip("-_")[:60]
    return stem or "font"


def save(filename: str, data: bytes, user_dir: Path) -> tuple[FontInfo, bool]:
    """Lưu font tải lên → (font, mới thêm?). Font đã có (cùng nội dung) thì trả font cũ, không lưu thêm.
    Lỗi (không phải font, quá lớn, trùng tên với font khác) → FontError."""
    ext = Path(filename or "").suffix.lower()
    if ext not in EXTS:
        raise FontError("Chỉ nhận file .ttf hoặc .otf")
    if len(data) > MAX_UPLOAD:
        raise FontError(f"File font quá lớn (tối đa {MAX_UPLOAD // 1048576} MB)")
    _tables(data)                                   # kiểm tra nhanh trước khi ghi đĩa
    digest = hashlib.sha1(data).hexdigest()
    existing = catalog(user_dir)
    for f in existing:
        if f.user and hashlib.sha1(f.path.read_bytes()).hexdigest() == digest:
            return f, False
    user_dir.mkdir(parents=True, exist_ok=True)
    stem, taken = _safe_stem(filename), {f.id for f in existing} | {f.id for f in _scan(BUNDLED_DIR, False)}
    cand, k = stem, 2
    while cand in taken or any((user_dir / (cand + e)).exists() for e in EXTS):
        cand, k = f"{stem}-{k}", k + 1
    dest = user_dir / (cand + ext)
    tmp = dest.with_name(dest.name + ".part")
    tmp.write_bytes(data)
    try:
        info = _read.__wrapped__(str(tmp), 0, len(data), True)      # file tạm: không đưa vào bộ nhớ đệm
        same = next((f for f in existing if f.label.lower() == info.label.lower()), None)
        if same:
            raise FontError(f"Đã có font “{same.label}”" + (" (font có sẵn)" if not same.user else ""))
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)
    return read(dest, True), True


def delete(font_id: str, user_dir: Path) -> FontInfo:
    f = find(font_id, user_dir)
    if not f:
        raise FontError("Không có font này")
    if not f.user:
        raise FontError("Font có sẵn của Gami, không xoá được")
    f.path.unlink(missing_ok=True)
    return f
