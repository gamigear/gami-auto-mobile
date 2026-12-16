"""Tải một video từ Google Drive và (nếu chạy trên hub) đẩy thẳng vào điện thoại.

File này chạy ở hai nơi nên chỉ dùng thư viện chuẩn (Python 3.8+, không import gì của Gami):
- Trên Mac: gami/drive.py import `download()` để tải về thư mục tạm khi máy cắm thẳng vào Mac.
- Trên hub (vd. laptop): Mac gửi cả file này qua `ssh <hub> python3 -` rồi gọi `main(<tham số JSON>)`.
  Access token Drive nằm trong tham số, tức là đi qua stdin của ssh, không hiện trên dòng lệnh (`ps`) của hub.

Trên hub, mỗi dòng in ra stdout là một JSON: {"progress": byte đã tải, "total": tổng} trong lúc tải, dòng cuối là
{"ok": true, "bytes": n, "md5": ...} hoặc {"ok": false, "code": ..., "error": ...}.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

CHUNK = 1024 * 1024
UA = "Mozilla/5.0 (Gami auto-mobile)"


class FetchError(Exception):
    """code: http | html | size | md5 | adb | no_adb | no_pmd3 | push | missing | error"""

    def __init__(self, message: str, code: str = "error"):
        super().__init__(message)
        self.code = code


def http_error(status: int) -> str:
    return {
        401: "Drive từ chối (HTTP 401): quyền truy cập hết hạn",
        403: "Drive từ chối (HTTP 403): file chưa chia sẻ cho Gami, bị chặn tải, hoặc vượt hạn mức tải",
        404: "Drive không thấy file (HTTP 404): link sai, file đã xoá hoặc chưa chia sẻ",
        416: "Drive báo file trống (HTTP 416)",
        429: "Drive báo tải quá nhiều (HTTP 429), thử lại sau",
    }.get(status, f"Drive trả lỗi HTTP {status}")


def download(url: str, headers: dict, dest: Path, size: int | None = None, md5: str = "",
             on_progress=None, timeout: float = 60) -> tuple[int, str]:
    """Tải url về dest (ghi qua dest.part rồi đổi tên). Kiểm tra: không phải trang HTML, đủ số byte, đúng md5
    (nếu biết). Trả về (số byte, md5)."""
    part = dest.with_name(dest.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": UA, **headers})
    try:
        resp = urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        e.close()
        raise FetchError(http_error(e.code), "http") from None
    except (urllib.error.URLError, OSError) as e:
        raise FetchError(f"Không kết nối được Google Drive: {getattr(e, 'reason', e)}", "net") from None
    digest = hashlib.md5()
    total = 0
    try:
        with resp:
            ctype = resp.headers.get("Content-Type", "")
            if ctype.startswith("text/html"):
                # trang đăng nhập / cảnh báo / hết hạn mức thay cho file
                raise FetchError("Drive trả về trang web thay vì video: file chưa chia sẻ công khai, "
                                 "hoặc Google đang chặn tải (vượt hạn mức)", "html")
            expect = size or int(resp.headers.get("Content-Length") or 0) or None
            last = 0.0
            with open(part, "wb") as out:
                while True:
                    chunk = resp.read(CHUNK)
                    if not chunk:
                        break
                    out.write(chunk)
                    digest.update(chunk)
                    total += len(chunk)
                    if on_progress and time.monotonic() - last >= 2:
                        last = time.monotonic()
                        on_progress(total, expect)
    except FetchError:
        part.unlink(missing_ok=True)
        raise
    except (OSError, ValueError) as e:     # mạng đứt giữa chừng, hết chỗ đĩa…
        part.unlink(missing_ok=True)
        raise FetchError(f"Tải dở thì lỗi sau {total // CHUNK} MB: {e}", "net") from None
    if size and total != size:
        part.unlink(missing_ok=True)
        raise FetchError(f"Tải được {total} byte, Drive báo file {size} byte", "size")
    if md5 and digest.hexdigest() != md5.lower():
        part.unlink(missing_ok=True)
        raise FetchError("File tải về không khớp md5 của Drive", "md5")
    part.replace(dest)
    if on_progress:
        on_progress(total, total)
    return total, digest.hexdigest()


# ---------------- phần chạy trên hub ----------------
CACHE = Path.home() / ".cache" / "gami-drive"


def _emit(**kw) -> None:
    print(json.dumps(kw, ensure_ascii=False), flush=True)


def _port_open(port: int) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), timeout=2).close()
        return True
    except OSError:
        return False


def _find_pmd3(hint: str) -> str:
    for cand in (hint, shutil.which("pymobiledevice3") or "", str(Path.home() / ".local/bin/pymobiledevice3")):
        if cand and os.access(cand, os.X_OK):
            return cand
    return ""


def _run(cmd: list[str], timeout: float, code: str) -> None:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise FetchError(f"{Path(cmd[0]).name} chạy quá {timeout:.0f}s", code) from None
    if r.returncode != 0:
        raise FetchError(f"{Path(cmd[0]).name} lỗi: {(r.stderr or r.stdout).strip()[-300:]}", code)


def _clean_cache(max_age: float = 86400) -> None:
    """Xoá file sót lại từ lần chạy bị ngắt (quá 1 ngày)."""
    for f in CACHE.glob("*"):
        try:
            if time.time() - f.stat().st_mtime > max_age:
                f.unlink()
        except OSError:
            pass


def main(raw: str) -> int:
    """Tham số: url, headers, size, md5, name (tên file trên máy), kind ("android" | "ios"), serial,
    android: device_dir, adb_port; ios: pmd3, docs_app.
    Video đẩy sẵn lên hub (gami/app/hub_stage.py): "stage_to" = chỉ tải về file này trên hub và giữ lại, không đẩy vào
    máy; "local" = không tải, đẩy file đã có sẵn trên hub vào máy (file vẫn giữ lại)."""
    p = json.loads(raw)
    try:
        if p.get("stage_to"):
            dest = Path(p["stage_to"])
            dest.parent.mkdir(parents=True, exist_ok=True)
            n, digest = download(p["url"], p.get("headers") or {}, dest, p.get("size"), p.get("md5", ""),
                                 on_progress=lambda done, total: _emit(progress=done, total=total))
            _emit(ok=True, bytes=n, md5=digest)
            return 0
        if p["kind"] == "android":
            # Không để adb CLI tự bật adb server mới (thiếu khoá adb của Mac thì máy báo unauthorized).
            if not _port_open(int(p.get("adb_port") or 5037)):
                raise FetchError("adb server của hub không chạy (dịch vụ gami-adb)", "no_adb")
        else:
            pmd3 = _find_pmd3(p.get("pmd3", ""))
            if not pmd3:
                raise FetchError("Hub chưa cài pymobiledevice3", "no_pmd3")
        keep = bool(p.get("local"))
        if keep:
            local = Path(p["local"])
            if not local.is_file():
                raise FetchError(f"Hub không còn file video đẩy sẵn {local.name}", "missing")
        else:
            CACHE.mkdir(parents=True, exist_ok=True)
            _clean_cache()
            local = CACHE / p["name"]
        try:
            if keep:
                n, digest = local.stat().st_size, ""
            else:
                n, digest = download(p["url"], p.get("headers") or {}, local, p.get("size"), p.get("md5", ""),
                                     on_progress=lambda done, total: _emit(progress=done, total=total))
            if p["kind"] == "android":
                serial, remote = p["serial"], f"{p['device_dir']}/{p['name']}"
                _run(["adb", "-s", serial, "shell", f"mkdir -p {p['device_dir']}"], 60, "adb")
                _run(["adb", "-s", serial, "push", str(local), remote], 120 + n / 2_000_000, "push")
            else:
                _run([pmd3, "apps", "push", "--documents", p["docs_app"], str(local), f"/Documents/{p['name']}",
                      "--udid", p["serial"]], 120 + n / 1_000_000, "push")
        finally:
            for f in () if keep else (local, local.with_name(local.name + ".part")):
                f.unlink(missing_ok=True)
        _emit(ok=True, bytes=n, md5=digest)
        return 0
    except FetchError as e:
        _emit(ok=False, code=e.code, error=str(e))
    except Exception as e:      # noqa: BLE001 — báo mọi lỗi về Mac thay vì traceback
        _emit(ok=False, code="error", error=f"{type(e).__name__}: {e}")
    return 1
