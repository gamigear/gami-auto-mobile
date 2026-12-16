"""Lấy font .ttf / .otf từ file nén (.zip / .rar / .7z) người dùng tải lên ở form vietsub.

Font Việt hoá thường phát hành dạng file nén, kèm rác macOS (`__MACOSX/`, `._*`, `.DS_Store`), file `.url`,
bản `.woff`, và đôi khi có mật khẩu (ghi ở trang tải font).

- `.zip`: zipfile của Python (đọc được mã hoá ZipCrypto). Zip mã hoá AES → chuyển sang unar.
- `.rar` / `.7z`: `lsar` liệt kê + `unar` giải nén (Homebrew: `brew install unar`), chỉ giải nén các font.
- Có cả `.ttf` và `.otf` cùng tên → lấy `.ttf`.
- Giới hạn chống file nén "bom": tối đa MAX_FONTS font, mỗi font MAX_UPLOAD, tổng MAX_UNPACKED.
"""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import tempfile
import zipfile
import zlib
from pathlib import Path, PurePosixPath

from gami.subfonts import EXTS, MAX_UPLOAD, FontError

ARCHIVE_EXTS = (".zip", ".rar", ".7z")
MAX_ARCHIVE = 50 * 1024 * 1024        # file nén tải lên
MAX_FONTS = 60                        # font trong một file nén
MAX_UNPACKED = 200 * 1024 * 1024      # tổng dung lượng các font sau khi giải nén
_TOOL_DIRS = ("/opt/homebrew/bin", "/usr/local/bin")


class NeedPassword(FontError):
    """File nén có mật khẩu: chưa nhập (wrong=False) hoặc nhập sai (wrong=True)."""

    def __init__(self, wrong: bool):
        self.wrong = wrong
        super().__init__("Mật khẩu chưa đúng" if wrong else "File nén có mật khẩu")


def is_archive(filename: str) -> bool:
    return Path(filename or "").suffix.lower() in ARCHIVE_EXTS


def _font_name(path: str) -> str | None:
    """Tên file font trong file nén, hoặc None nếu là thư mục, rác macOS hay không phải font."""
    p = PurePosixPath(path.replace("\\", "/"))
    if not p.name or any(part == "__MACOSX" or part.startswith("._") for part in p.parts):
        return None
    return p.name if p.suffix.lower() in EXTS else None


def _pick(entries: list[tuple[str, int, object]]) -> list[tuple[str, object]]:
    """[(tên font, cỡ, khoá)] → bỏ trùng tên (ưu tiên .ttf), kiểm tra giới hạn → [(tên, khoá)]."""
    best: dict[str, tuple[str, int, object]] = {}
    for name, size, key in entries:
        stem = PurePosixPath(name).stem.lower()
        old = best.get(stem)
        if old is None or (PurePosixPath(old[0]).suffix.lower() != ".ttf" and name.lower().endswith(".ttf")):
            best[stem] = (name, size, key)
    picked = list(best.values())
    if not picked:
        raise FontError("Không có file font .ttf / .otf nào trong file nén")
    if len(picked) > MAX_FONTS:
        raise FontError(f"File nén có {len(picked)} font — tối đa {MAX_FONTS} font một lần")
    big = next((n for n, s, _ in picked if s > MAX_UPLOAD), None)
    if big:
        raise FontError(f"{big}: file font quá lớn (tối đa {MAX_UPLOAD // 1048576} MB)")
    if sum(s for _, s, _ in picked) > MAX_UNPACKED:
        raise FontError("File nén quá lớn sau khi giải nén")
    return [(n, k) for n, _, k in picked]


def unpack(filename: str, data: bytes, password: str = "") -> list[tuple[str, bytes]]:
    """Các font trong file nén → [(tên file, nội dung)]. Lỗi → FontError; cần / sai mật khẩu → NeedPassword."""
    if len(data) > MAX_ARCHIVE:
        raise FontError(f"File nén quá lớn (tối đa {MAX_ARCHIVE // 1048576} MB)")
    if Path(filename or "").suffix.lower() == ".zip":
        try:
            return _unzip(data, password)
        except NotImplementedError:          # zip mã hoá AES / kiểu nén lạ → unar
            pass
    return _unar(filename, data, password)


def _zip_name(info: zipfile.ZipInfo) -> str:
    if info.flag_bits & 0x800:               # tên đã là UTF-8
        return info.filename
    try:                                     # zip tạo trên macOS / Windows mới: UTF-8 nhưng không bật cờ
        return info.filename.encode("cp437").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return info.filename


def _unzip(data: bytes, password: str) -> list[tuple[str, bytes]]:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, ValueError) as e:
        raise FontError(f"File .zip hỏng: {e}") from None
    with zf:
        entries = []
        for info in zf.infolist():
            name = None if info.is_dir() else _font_name(_zip_name(info))
            if name:
                entries.append((name, info.file_size, info))
        out = []
        for name, info in _pick(entries):
            locked = bool(info.flag_bits & 0x1)
            if locked and not password:
                raise NeedPassword(False)
            try:
                with zf.open(info, pwd=password.encode() if locked else None) as f:
                    blob = f.read(MAX_UPLOAD + 1)
            except RuntimeError as e:        # "Bad password for file …"
                if locked:
                    raise NeedPassword(True) from None
                raise FontError(f"{name}: {e}") from None
            except (zipfile.BadZipFile, zlib.error, EOFError) as e:
                if locked:                   # ZipCrypto: mật khẩu sai vẫn có 1/256 khả năng lọt bước kiểm tra
                    raise NeedPassword(True) from None
                raise FontError(f"{name}: file nén hỏng ({e})") from None
            if len(blob) > MAX_UPLOAD:
                raise FontError(f"{name}: file font quá lớn (tối đa {MAX_UPLOAD // 1048576} MB)")
            out.append((name, blob))
        return out


def _tool(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for d in _TOOL_DIRS:
        p = Path(d) / name
        if p.is_file():
            return str(p)
    return None


def _wrong_pw(text: str) -> bool:
    t = text.lower()
    return "password" in t or "encrypted" in t


def _unar(filename: str, data: bytes, password: str) -> list[tuple[str, bytes]]:
    try:
        return _unar_run(filename, data, password)
    except subprocess.TimeoutExpired:
        raise FontError("Giải nén quá lâu — file nén quá lớn hoặc hỏng") from None


def _unar_run(filename: str, data: bytes, password: str) -> list[tuple[str, bytes]]:
    lsar, unar = _tool("lsar"), _tool("unar")
    ext = Path(filename or "").suffix.lower()
    if not (lsar and unar):
        raise FontError(f"Máy chưa có công cụ giải nén {ext} (cài bằng: brew install unar) — "
                        "hoặc giải nén trên máy rồi tải từng file font lên")
    pw = ["-p", password] if password else []
    with tempfile.TemporaryDirectory(prefix="gami-fontpack-") as tmp:
        src = Path(tmp) / f"in{ext}"
        src.write_bytes(data)
        r = subprocess.run([lsar, "-j", *pw, str(src)], capture_output=True, text=True, timeout=60)
        if "requires a password" in (r.stdout + r.stderr).lower():    # tên file cũng mã hoá, chưa nhập mật khẩu
            raise NeedPassword(bool(password))
        try:
            listing = json.loads(r.stdout[r.stdout.find("{"):]) if "{" in r.stdout else {}
        except json.JSONDecodeError:
            listing = {}
        if not listing.get("lsarFormatName"):
            raise FontError(f"Không đọc được file {ext} (file hỏng hoặc không phải file nén)")
        if listing.get("lsarError"):
            if password and not listing.get("lsarContents"):         # tên file mã hoá, mật khẩu sai
                raise NeedPassword(True)
            raise FontError(f"File {ext} hỏng (lsar báo lỗi {listing['lsarError']})")
        entries = []
        for e in listing.get("lsarContents") or []:
            if e.get("XADIsDirectory") or e.get("XADIsLink") or e.get("XADIsResourceFork"):
                continue
            name = _font_name(str(e.get("XADFileName") or ""))
            if name and isinstance(e.get("XADIndex"), int):
                entries.append((name, int(e.get("XADFileSize") or 0), e))
        picked = _pick(entries)
        if any(e.get("XADIsEncrypted") for _, e in picked) and not password:
            raise NeedPassword(False)
        out_dir = Path(tmp) / "out"
        out_dir.mkdir()
        idx = [str(e["XADIndex"]) for _, e in picked]
        r = subprocess.run([unar, "-q", "-f", "-D", "-nr", "-k", "skip", "-o", str(out_dir), *pw, "-i", str(src), *idx],
                           capture_output=True, text=True, timeout=120)
        if r.returncode != 0:
            if any(e.get("XADIsEncrypted") for _, e in picked) or _wrong_pw(r.stdout + r.stderr):
                raise NeedPassword(bool(password))
            raise FontError(f"Giải nén {ext} lỗi: {(r.stderr or r.stdout).strip()[-200:]}")
        root = out_dir.resolve()
        files = {}                           # unar có thể đổi tên lạ trong đường dẫn → tìm theo tên file
        for p in out_dir.rglob("*"):
            if p.is_file() and not p.is_symlink():
                files.setdefault(p.name, p)
        out = []
        for name, e in picked:
            p = out_dir / str(e["XADFileName"]).replace("\\", "/").lstrip("/")
            if not p.is_file() or p.is_symlink():
                p = files.get(name)
            if p is None or not p.resolve().is_relative_to(root):
                raise FontError(f"{name}: không giải nén được")
            if p.stat().st_size > MAX_UPLOAD:
                raise FontError(f"{name}: file font quá lớn (tối đa {MAX_UPLOAD // 1048576} MB)")
            out.append((name, p.read_bytes()))
        return out
