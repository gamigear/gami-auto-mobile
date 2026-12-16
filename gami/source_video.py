"""Tải video gốc từ link, không qua KrillinAI: dùng cho việc "Từ link" tắt lồng tiếng.

- Douyin chặn yt-dlp ("Fresh cookies … are needed"). Link Douyin đi qua bộ tải Chromium ẩn danh của Krillin
  (`douyin_source_downloader.py` trong repo krillin-vietsub). Script này chạy độc lập bằng python3 + Google Chrome,
  không cần dashboard :8888, nên việc vẫn chạy khi Krillin tắt.
- Trang khác (Xiaohongshu, YouTube…) tải bằng yt-dlp.
"""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

DOUYIN_HELPER = Path(os.environ.get("GAMI_DOUYIN_DOWNLOADER",
                                    "~/krillin-vietsub/douyin_source_downloader.py")).expanduser()
CHROME = os.environ.get("CHROMIUM_PATH", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
YTDLP = os.environ.get("GAMI_YTDLP") or shutil.which("yt-dlp") or "yt-dlp"
DOUYIN_TIMEOUT = 180        # hạn chung cho mọi phiên Chromium của bộ tải Krillin (như dashboard Krillin)
YTDLP_TIMEOUT = 600


class SourceError(RuntimeError):
    pass


def is_douyin(url: str) -> bool:
    host = (urlsplit(url if "://" in url else "https://" + url).hostname or "").lower()
    return host == "douyin.com" or host.endswith((".douyin.com", "iesdouyin.com"))


def chrome_ua() -> str:
    """UA đúng bản Chrome đang cài: Douyin so UA với client hints, UA giả lệch bản thì không vẽ video."""
    try:
        with (Path(CHROME).parents[1] / "Info.plist").open("rb") as f:
            major = str(plistlib.load(f)["CFBundleShortVersionString"]).split(".")[0]
    except (OSError, KeyError, IndexError, ValueError, plistlib.InvalidFileException):
        major = "140"
    return f"Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"


def download(url: str, dest: Path) -> Path:
    """Tải video gốc về dest (mp4, ghi file tạm rồi đổi tên). Lỗi -> SourceError."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if is_douyin(url) and DOUYIN_HELPER.is_file():
        _douyin(url, dest)
    else:
        _ytdlp(url, dest)
    return dest


def _last_error(output: str) -> str:
    """Dòng lỗi cuối của script (bỏ tiền tố 'RuntimeError: ' / 'ERROR: ')."""
    lines = [ln.strip() for ln in (output or "").splitlines() if ln.strip()]
    if not lines:
        return "không rõ lỗi"
    last = lines[-1]
    for prefix in ("RuntimeError: ", "ERROR: "):
        if last.startswith(prefix):
            last = last[len(prefix):]
    return last[:300]


def _douyin(url: str, dest: Path) -> None:
    tmp = dest.with_name(dest.stem + ".part.mp4")
    cmd = [sys.executable, "-I", str(DOUYIN_HELPER), url, str(tmp), "--timeout", str(DOUYIN_TIMEOUT)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=DOUYIN_TIMEOUT + 30,
                           env={**os.environ, "CHROMIUM_PATH": CHROME})
    except subprocess.TimeoutExpired:
        tmp.unlink(missing_ok=True)
        raise SourceError("Tải video Douyin quá thời gian") from None
    if r.returncode or not tmp.is_file():
        tmp.unlink(missing_ok=True)
        raise SourceError(f"Không tải được video Douyin: {_last_error(r.stderr or r.stdout)}")
    tmp.replace(dest)


def _ytdlp(url: str, dest: Path) -> None:
    work = dest.with_name(dest.stem + ".ytdlp")
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    cmd = [YTDLP, "--no-playlist", "--no-write-thumbnail", "--no-write-subs", "--no-write-auto-subs",
           "-f", "bv*+ba/b", "--merge-output-format", "mp4", "--remux-video", "mp4",
           "-o", str(work / "source.%(ext)s"), url]
    try:
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=YTDLP_TIMEOUT)
        except FileNotFoundError:
            raise SourceError("Chưa cài yt-dlp (brew install yt-dlp) hoặc đặt GAMI_YTDLP") from None
        except subprocess.TimeoutExpired:
            raise SourceError(f"yt-dlp tải quá {YTDLP_TIMEOUT // 60} phút") from None
        out = next((p for p in sorted(work.iterdir()) if p.suffix.lower() == ".mp4"), None)
        if r.returncode or out is None:
            detail = _last_error(r.stderr or r.stdout)
            if is_douyin(url):
                detail = (f"Douyin chặn yt-dlp ({detail}) và không thấy bộ tải Douyin của Krillin ở {DOUYIN_HELPER} "
                          "(đặt GAMI_DOUYIN_DOWNLOADER)")
            raise SourceError(f"Không tải được video: {detail}")
        out.replace(dest)
    finally:
        shutil.rmtree(work, ignore_errors=True)
