"""Video trên Google Drive: bài nháp chỉ giữ tham chiếu (posts.video_path = "gdrive:<file id>", thông tin file ở
posts.video_meta), đến lượt chạy mới tải về — video không phải nằm trên Mac.

Xác thực (chọn tự động):
- Không cấu hình gì: chỉ đọc được file chia sẻ "Bất kỳ ai có đường liên kết" (tải qua drive.usercontent.google.com).
- Tài khoản dịch vụ (service account): khoá JSON ở <GAMI_DATA_DIR>/google-drive-sa.json (hoặc GAMI_DRIVE_SA_FILE).
  Chia sẻ thư mục video cho email của tài khoản dịch vụ (quyền Người xem) là đọc được file riêng tư và duyệt cả thư
  mục. File mà tài khoản dịch vụ không thấy thì vẫn thử đường công khai.

Lúc chạy bài (`staged`, gọi từ Worker.run_post):
- Máy ở hub có SSH (hubs.json "ssh", mặc định = tên hub): hub tự tải từ Drive rồi đẩy vào máy (adb push /
  pymobiledevice3 chạy ngay trên hub, xem gami/drive_fetch.py). Mac chỉ gửi lệnh + access token ngắn hạn qua stdin.
- Máy cắm thẳng vào Mac, hub không SSH được, hoặc iPhone ở hub mà hub chưa có pymobiledevice3: Mac tải về
  <GAMI_DATA_DIR>/drive-tmp, chạy bài xong thì xoá.
Mọi lỗi tải đều xảy ra trước khi bấm Đăng, nên worker thử lại như các lỗi khác (10 phút, tối đa 3 lần).
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import timezone
from pathlib import Path

from . import drive_fetch, hub
from .ios import DOCS_APP
from .reframe import ReframeError, probe_info
from .tiktok import DEVICE_DIR, StepError

log = logging.getLogger("gami.drive")

PREFIX = "gdrive:"
API = "https://www.googleapis.com/drive/v3/files"
SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]
FIELDS = "id,name,mimeType,size,md5Checksum,videoMediaMetadata,trashed,resourceKey"
FOLDER_MIME = "application/vnd.google-apps.folder"
VIDEO_MIME = {"video/mp4": ".mp4", "video/quicktime": ".mov", "video/x-m4v": ".m4v"}
VIDEO_EXT = set(VIDEO_MIME.values())
ID_RE = r"[A-Za-z0-9_-]{20,}"
META_TTL = 3600
MAX_FOLDERS = 1000      # đọc thư mục cùng mọi thư mục con: tối đa bấy nhiêu thư mục (chống dán nhầm cả Drive)
FOLDER_THREADS = 16     # số thư mục con hỏi Drive song song (230 thư mục ~ 10 giây)
HUB_ADB_PORT = 5037     # adb server của hub (dịch vụ gami-adb), nhìn từ chính hub
SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "-o", "ControlMaster=no", "-o", "ControlPath=none",
            "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=4"]
NOT_SHARED = ("chưa chia sẻ công khai (\"Bất kỳ ai có đường liên kết\")"
              " và chưa chia sẻ cho tài khoản dịch vụ của Gami")


class DriveError(StepError):
    pass


class HubFallback(DriveError):
    """Hub không tải được thay Mac (SSH không vào được, iPhone mà hub chưa có pymobiledevice3) → Mac tải."""


@dataclass(frozen=True)
class DriveRef:
    id: str
    kind: str = "file"          # file | folder
    resource_key: str = ""      # link chia sẻ cũ có ?resourcekey=…


def data_dir() -> Path:
    return Path(os.environ.get("GAMI_DATA_DIR", "data"))


# ---------------- link ----------------
def is_drive(video_path: str | None) -> bool:
    return bool(video_path) and video_path.startswith(PREFIX)


def drive_id(video_path: str) -> str:
    return video_path[len(PREFIX):]


def valid_id(file_id: str) -> bool:
    return bool(re.fullmatch(ID_RE, file_id))


def parse_link(text: str) -> DriveRef | None:
    """Link Google Drive (file hoặc thư mục, đủ các dạng chia sẻ) hoặc mã file trần -> DriveRef; không phải -> None."""
    s = text.strip().strip("<>\"'()[],;")
    if s.startswith(PREFIX):
        s = s[len(PREFIX):]
    if re.fullmatch(ID_RE, s):
        return DriveRef(s)
    u = urllib.parse.urlsplit(s if "://" in s else "https://" + s)
    host = (u.hostname or "").lower()
    if host not in ("drive.google.com", "docs.google.com", "drive.usercontent.google.com"):
        return None
    q = dict(urllib.parse.parse_qsl(u.query))
    rk = q.get("resourcekey", "")
    if m := re.search(rf"/folders/({ID_RE})", u.path):
        return DriveRef(m.group(1), "folder", rk)
    if host == "docs.google.com" and re.match(r"/(document|spreadsheets|presentation|forms|drawings)/", u.path):
        return None     # Docs/Sheets… không phải video
    if m := re.search(rf"/d/({ID_RE})", u.path):
        return DriveRef(m.group(1), "file", rk)
    if re.fullmatch(ID_RE, q.get("id", "")):
        return DriveRef(q["id"], "folder" if u.path.startswith("/folderview") else "file", rk)
    return None


def parse_folder(text: str) -> DriveRef | None:
    """Link thư mục, hoặc mã trần (hiểu là mã thư mục) -> DriveRef thư mục; link file / không phải Drive -> None."""
    ref = parse_link(text)
    if ref and ref.kind == "file" and valid_id(text.strip()):
        return DriveRef(ref.id, "folder")
    return ref if ref and ref.kind == "folder" else None


def folder_link(ref: DriveRef) -> str:
    """Link chuẩn của thư mục (lưu vào tài khoản; parse_link đọc lại được)."""
    url = f"https://drive.google.com/drive/folders/{ref.id}"
    return url + (f"?resourcekey={urllib.parse.quote(ref.resource_key)}" if ref.resource_key else "")


def parse_links(text: str) -> tuple[list[DriveRef], list[str]]:
    """Mọi link/mã Drive trong đoạn văn bản (mỗi dòng một hay nhiều link)
    -> (các DriveRef không trùng, những phần không hiểu)."""
    refs: dict[str, DriveRef] = {}
    bad: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        urls = re.findall(r"(?:https?://)?(?:drive|docs)\.(?:usercontent\.)?google\.com/\S+|https?://\S+", line)
        if urls:
            for u in urls:
                if ref := parse_link(u):
                    refs.setdefault(ref.id, ref)
                else:
                    bad.append(u[:200])
            continue
        found = [parse_link(t) for t in line.replace(",", " ").split()]     # mã file trần, cách nhau bằng dấu cách/phẩy
        if all(found):
            for ref in found:
                refs.setdefault(ref.id, ref)
        else:
            bad.append(line[:200])
    return list(refs.values()), bad


# ---------------- xác thực ----------------
_token = {"value": "", "exp": 0.0, "key": None}
_token_lock = threading.Lock()


def sa_file() -> Path:
    return Path(os.environ.get("GAMI_DRIVE_SA_FILE") or data_dir() / "google-drive-sa.json")


def sa_email() -> str:
    try:
        return json.loads(sa_file().read_text())["client_email"]
    except (OSError, ValueError, KeyError, TypeError):
        return ""


def access_token() -> str | None:
    """Access token (sống ~1 giờ) của tài khoản dịch vụ; None nếu chưa cấu hình (chỉ đọc file công khai)."""
    path = sa_file()
    try:
        key = (str(path), path.stat().st_mtime)
    except OSError:
        return None
    with _token_lock:
        if _token["key"] == key and _token["exp"] - time.time() > 300:
            return _token["value"]
        try:
            from google.auth.transport.requests import Request
            from google.oauth2 import service_account
        except ImportError:
            raise DriveError("Thiếu thư viện google-auth: chạy .venv/bin/pip install -r requirements.txt") from None
        try:
            creds = service_account.Credentials.from_service_account_file(str(path), scopes=SCOPES)
            creds.refresh(Request())
        except Exception as e:      # khoá hỏng, bị thu hồi, mất mạng…
            raise DriveError(f"Không lấy được quyền đọc Drive bằng tài khoản dịch vụ: {e}") from None
        # creds.expiry là giờ UTC không kèm múi giờ
        exp = creds.expiry.replace(tzinfo=timezone.utc).timestamp() if creds.expiry else time.time() + 3000
        _token.update(value=creds.token, exp=exp, key=key)
        return creds.token


def status() -> dict:
    """Cách Gami đang đọc Drive, cho giao diện."""
    out = {"mode": "public", "account": "", "error": "",
           "hubs": [{"name": h.name, "ssh": h.ssh if h.keeps_files else ""} for h in hub.hubs()]}
    if sa_file().is_file():
        out["mode"] = "service_account"
        out["account"] = sa_email()
        if not out["account"]:
            out["error"] = f"Không đọc được khoá tài khoản dịch vụ {sa_file().name}"
        try:
            import google.oauth2.service_account  # noqa: F401
        except ImportError:
            out["error"] = "Thiếu thư viện google-auth: chạy .venv/bin/pip install -r requirements.txt"
    return out


# ---------------- HTTP ----------------
def _headers(ref: DriveRef, token: str | None) -> dict:
    h = {"Authorization": f"Bearer {token}"} if token else {}
    if ref.resource_key:
        h["X-Goog-Drive-Resource-Keys"] = f"{ref.id}/{ref.resource_key}"
    return h


def _open(url: str, headers: dict | None = None, timeout: float = 30):
    req = urllib.request.Request(url, headers={"User-Agent": drive_fetch.UA, **(headers or {})})
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = json.loads(e.read()).get("error", {}).get("message", "")
        except (ValueError, AttributeError, OSError):
            pass
        e.close()
        err = DriveError(drive_fetch.http_error(e.code) + (f" — {detail}" if detail else ""))
        err.status = e.code
        raise err from None
    except (urllib.error.URLError, OSError) as e:
        raise DriveError(f"Không kết nối được Google Drive: {getattr(e, 'reason', e)}") from None


def _api(path: str, params: dict, ref: DriveRef, token: str) -> dict:
    url = f"{API}{path}?{urllib.parse.urlencode({**params, 'supportsAllDrives': 'true'})}"
    with _open(url, _headers(ref, token)) as r:
        return json.loads(r.read())


def public_url(ref: DriveRef) -> str:
    q = {"id": ref.id, "export": "download", "confirm": "t"}
    if ref.resource_key:
        q["resourcekey"] = ref.resource_key
    return "https://drive.usercontent.google.com/download?" + urllib.parse.urlencode(q)


def _ref(meta: dict) -> DriveRef:
    return DriveRef(meta["id"], "file", meta.get("resource_key", ""))


def source(meta: dict) -> tuple[str, dict]:
    """(url, headers) để tải nội dung file. File đọc bằng tài khoản dịch vụ thì kèm access token."""
    ref = _ref(meta)
    if meta.get("access") == "sa" and (token := access_token()):
        return f"{API}/{ref.id}?alt=media&supportsAllDrives=true", _headers(ref, token)
    return public_url(ref), {}


# ---------------- thông tin file ----------------
def _video_ext(name: str, mime: str) -> str:
    ext = Path(name).suffix.lower()
    return ext if ext in VIDEO_EXT else VIDEO_MIME.get(mime, "")


def _probe(url: str, headers: dict) -> dict:
    """Thời lượng + khung hình bằng ffprobe đọc thẳng qua HTTP (chỉ tải phần đầu/cuối file, không tải cả video)."""
    cmd = ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format"]
    if headers:
        # token chỉ sống ~1 giờ và chỉ hiện trong tiến trình ffprobe trên Mac
        cmd += ["-headers", "".join(f"{k}: {v}\r\n" for k, v in headers.items())]
    try:
        r = subprocess.run(cmd + [url], capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            raise ReframeError(r.stderr.strip()[:200])
        info = probe_info(json.loads(r.stdout), "video")
        return {"duration": round(info["duration"], 2), "width": info["width"], "height": info["height"]}
    except (ReframeError, ValueError, subprocess.TimeoutExpired) as e:
        log.info("Không đọc được thời lượng/khung hình qua mạng: %s", e)
        return {}


def _meta_from_api(f: dict, ref: DriveRef) -> dict:
    if f.get("mimeType") == "application/vnd.google-apps.folder":
        raise DriveError(f"{f.get('name')}: là thư mục — dán link thư mục để chọn video bên trong")
    if f.get("trashed"):
        raise DriveError(f"{f.get('name')}: file đang nằm trong thùng rác")
    ext = _video_ext(f.get("name", ""), f.get("mimeType", ""))
    if not ext:
        raise DriveError(f"{f.get('name')}: không phải video MP4/MOV/M4V ({f.get('mimeType')})")
    meta = {"id": f["id"], "name": f.get("name") or f["id"], "size": int(f.get("size") or 0) or None,
            "mime": f.get("mimeType", ""), "md5": f.get("md5Checksum", ""), "ext": ext,
            "resource_key": f.get("resourceKey") or ref.resource_key, "access": "sa"}
    vm = f.get("videoMediaMetadata") or {}
    if vm.get("width"):
        meta.update(width=vm["width"], height=vm["height"],
                    duration=round(int(vm.get("durationMillis") or 0) / 1000, 2) or None)
    return meta


def _public_meta(ref: DriveRef) -> dict:
    """Tên, kích thước, kiểu file của file công khai: hỏi 1 byte đầu (Range) ở link tải."""
    try:
        with _open(public_url(ref), {"Range": "bytes=0-0"}) as r:
            ctype = r.headers.get_content_type()
            if ctype == "text/html":
                raise DriveError(f"File {NOT_SHARED}")
            name = r.headers.get_filename() or ref.id
            total = (r.headers.get("Content-Range") or "").rpartition("/")[2]
            size = int(total) if total.isdigit() else int(r.headers.get("Content-Length") or 0) or None
    except DriveError as e:
        if getattr(e, "status", 0) in (401, 403, 404):
            raise DriveError(f"Không đọc được file: link sai, file đã xoá, hoặc {NOT_SHARED}") from None
        raise
    ext = _video_ext(name, ctype)
    if not ext:
        raise DriveError(f"{name}: không phải video MP4/MOV/M4V ({ctype})")
    return {"id": ref.id, "name": name, "size": size, "mime": ctype, "md5": "", "ext": ext,
            "resource_key": ref.resource_key, "access": "public"}


def file_meta(ref: DriveRef, probe: bool = True) -> dict:
    """{id, name, size, mime, md5, ext, resource_key, access: sa|public, duration, width, height} của một video.
    Không tải cả file: thông tin lấy từ Drive API, file công khai thì đọc header + ffprobe qua HTTP."""
    meta = None
    sa_err = None
    if token := access_token():
        try:
            meta = _meta_from_api(_api(f"/{ref.id}", {"fields": FIELDS}, ref, token), ref)
        except DriveError as e:
            if getattr(e, "status", 0) not in (403, 404):
                raise
            sa_err = e      # tài khoản dịch vụ không thấy file: thử đường công khai
    if meta is None:
        try:
            meta = _public_meta(ref)
        except DriveError:
            if sa_err is not None:
                raise DriveError(f"Không đọc được file: link sai, file đã xoá, hoặc {NOT_SHARED} "
                                 f"({sa_email()})") from None
            raise
    if probe and not meta.get("width"):
        meta.update(_probe(*source(meta)))
    _cache[meta["id"]] = (time.time(), meta)
    return meta


_cache: dict[str, tuple[float, dict]] = {}


def cached_meta(ref: DriveRef) -> dict:
    """file_meta có nhớ tạm 1 giờ (giao diện kiểm tra link rồi mới tạo bài: không hỏi Drive hai lần)."""
    hit = _cache.get(ref.id)
    if hit and time.time() - hit[0] < META_TTL:
        return hit[1]
    return file_meta(ref)


def _pages(q: str, fields: str, ref: DriveRef, token: str):
    """Mọi file khớp truy vấn q (đi hết các trang)."""
    page = ""
    while True:
        params = {"q": q, "fields": f"nextPageToken,files({fields})", "pageSize": 1000,
                  "includeItemsFromAllDrives": "true"}
        if page:
            params["pageToken"] = page
        res = _api("", params, ref, token)
        yield from res.get("files", [])
        page = res.get("nextPageToken", "")
        if not page:
            return


def _children(folder_id: str, ref: DriveRef, token: str) -> list[dict]:
    """Thư mục con và video nằm ngay trong một thư mục. Phải hỏi từng thư mục: gộp nhiều thư mục bằng
    "'A' in parents or 'B' in parents" thì Drive trả rỗng với thư mục chia sẻ qua link."""
    q = f"'{folder_id}' in parents and trashed = false and (mimeType = '{FOLDER_MIME}' or mimeType contains 'video/')"
    return list(_pages(q, FIELDS, ref, token))


def list_folder(ref: DriveRef) -> tuple[str, list[dict]]:
    """(tên thư mục, các video trong thư mục và mọi thư mục con). Cần tài khoản dịch vụ.
    Mỗi video có "dir": đường dẫn thư mục con chứa nó ("" = nằm ngay trong thư mục, "A/B" = trong A rồi B)."""
    token = access_token()
    if not token:
        raise DriveError("Duyệt thư mục cần cấu hình tài khoản dịch vụ (xem README, mục Google Drive) — "
                         "hoặc dán link từng video")
    try:
        folder = _api(f"/{ref.id}", {"fields": "id,name,mimeType"}, ref, token)
    except DriveError as e:
        if getattr(e, "status", 0) in (403, 404):
            raise DriveError(f"Tài khoản dịch vụ chưa được chia sẻ thư mục này — chia sẻ cho {sa_email()}") from None
        raise
    if folder.get("mimeType") != FOLDER_MIME:
        raise DriveError(f"{folder.get('name')}: không phải thư mục")
    out, seen = {}, {ref.id}
    level = {ref.id: ""}        # thư mục đang đọc -> đường dẫn từ thư mục gốc
    with ThreadPoolExecutor(FOLDER_THREADS) as pool:
        while level:
            deeper = {}
            for where, files in zip(level.values(), pool.map(lambda fid: _children(fid, ref, token), level)):
                for f in files:
                    if f.get("mimeType") == FOLDER_MIME:
                        if f["id"] not in seen:
                            seen.add(f["id"])
                            deeper[f["id"]] = f"{where}/{f.get('name', f['id'])}".lstrip("/")
                        continue
                    try:
                        meta = {**_meta_from_api(f, DriveRef(f["id"])), "dir": where}
                    except DriveError:
                        continue    # video không phải MP4/MOV/M4V
                    if meta["id"] not in out:       # cùng video nằm ở hai thư mục: giữ chỗ gặp trước
                        _cache[meta["id"]] = (time.time(), meta)
                        out[meta["id"]] = meta
            if len(seen) > MAX_FOLDERS:
                raise DriveError(f"{folder.get('name')}: hơn {MAX_FOLDERS} thư mục con — chọn thư mục nhỏ hơn")
            level = deeper
    videos = sorted(out.values(), key=lambda m: (m["dir"] != "", m["dir"].casefold(), m["name"].casefold()))
    return folder.get("name", ref.id), videos


def list_folders(parent: DriveRef | None = None) -> dict:
    """Duyệt thư mục cho hộp "Chọn thư mục" của tài khoản. Cần tài khoản dịch vụ.
    parent None -> các thư mục được chia sẻ thẳng cho tài khoản dịch vụ; có parent -> thư mục con + số video trong đó
    (tính cả video trong thư mục con, đúng số hộp "Lấy từ Google Drive" sẽ thấy)."""
    token = access_token()
    if not token:
        raise DriveError("Chọn thư mục cần cấu hình tài khoản dịch vụ (xem README, mục Google Drive) — "
                         "hoặc dán link thư mục")
    out = {"id": "", "name": "", "link": "", "videos": 0, "folders": []}
    if parent:
        out["name"], videos = list_folder(parent)       # kiểm tra luôn quyền đọc và đúng là thư mục
        out.update(id=parent.id, link=folder_link(parent), videos=len(videos))
        q = f"'{parent.id}' in parents and trashed = false and mimeType = '{FOLDER_MIME}'"
    else:
        q = f"sharedWithMe and trashed = false and mimeType = '{FOLDER_MIME}'"
    for f in _pages(q, "id,name,resourceKey,owners(emailAddress)", parent or DriveRef("", "folder"), token):
        sub = DriveRef(f["id"], "folder", f.get("resourceKey", ""))
        out["folders"].append({"id": sub.id, "name": f.get("name", sub.id), "link": folder_link(sub),
                               "resource_key": sub.resource_key,
                               "owner": ",".join(o.get("emailAddress", "") for o in f.get("owners", []))})
    out["folders"].sort(key=lambda f: f["name"].casefold())
    return out


def thumbnail(meta: dict, out: Path) -> None:
    """Ảnh bìa nhỏ: ảnh Drive tự tạo (không tải video); không có thì ffmpeg lấy khung hình giây 0.5 qua HTTP."""
    ref = _ref(meta)
    tries = []
    token = access_token() if meta.get("access") == "sa" else None
    if token:
        try:
            link = _api(f"/{ref.id}", {"fields": "thumbnailLink"}, ref, token).get("thumbnailLink", "")
            if link:
                link = re.sub(r"=s\d+$", "=s400", link)
                tries += [(link, {"Authorization": f"Bearer {token}"}), (link, {})]
        except DriveError as e:
            log.info("Không lấy được thumbnailLink: %s", e)
    q = {"id": ref.id, "sz": "w400", **({"resourcekey": ref.resource_key} if ref.resource_key else {})}
    tries.append(("https://drive.google.com/thumbnail?" + urllib.parse.urlencode(q), {}))
    for url, headers in tries:
        try:
            with _open(url, headers) as r:
                if r.headers.get_content_type().startswith("image/"):
                    out.write_bytes(r.read())
                    return
        except DriveError:
            continue
    url, headers = source(meta)
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-ss", "0.5"]
    if headers:
        cmd += ["-headers", "".join(f"{k}: {v}\r\n" for k, v in headers.items())]
    r = subprocess.run(cmd + ["-i", url, "-frames:v", "1", "-vf", "scale=270:-2", "-q:v", "4", str(out)],
                       capture_output=True, timeout=60)
    if r.returncode != 0 or not out.exists():
        raise DriveError("Không tạo được ảnh bìa từ Drive")


# ---------------- tải lúc chạy bài ----------------
def tmp_dir() -> Path:
    d = data_dir() / "drive-tmp"
    d.mkdir(parents=True, exist_ok=True)
    for f in d.iterdir():       # sót lại khi app tắt giữa chừng
        try:
            if time.time() - f.stat().st_mtime > 86400:
                f.unlink()
        except OSError:
            pass
    return d


def _mb(n) -> str:
    return f"{(n or 0) / 1048576:.0f}"


def _progress(where: str, meta: dict):
    shown = {"pct": -10}

    def report(done: int, total: int | None) -> None:
        if not total:
            return
        pct = int(done * 100 / total)
        if pct - shown["pct"] >= 10 or done == total:
            shown["pct"] = pct
            log.info("%s tải video từ Drive: %d%% (%s/%s MB)", where, pct, _mb(done), _mb(total))
    return report


def download(meta: dict, dest: Path) -> None:
    """Mac tự tải (máy cắm thẳng vào Mac / hub không tải được)."""
    url, headers = source(meta)
    log.info("Mac đang tải video từ Drive: %s", meta.get("name"))
    try:
        drive_fetch.download(url, headers, dest, meta.get("size"), meta.get("md5", ""),
                             on_progress=_progress("Mac", meta))
    except drive_fetch.FetchError as e:
        raise DriveError(str(e)) from None


def _on_hub(h: hub.Hub, params: dict, timeout: float, doing: str, report=None) -> dict:
    """Chạy gami/drive_fetch.py trên hub với tham số `params`, trả về dòng kết quả {"ok": true, ...}.
    report(done, total) nhận tiến độ tải; report ném lỗi thì dừng lệnh trên hub."""
    # tham số (cả token) nằm trong mã gửi qua stdin, không lên dòng lệnh của hub
    script = (Path(drive_fetch.__file__).read_text(encoding="utf-8")
              + f"\n\nimport sys\nsys.exit(main({json.dumps(params)!r}))\n")
    with tempfile.TemporaryFile() as err, \
            subprocess.Popen(["ssh", *SSH_OPTS, h.ssh, "python3", "-"], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=err, text=True, encoding="utf-8") as proc:
        fired = threading.Event()
        timer = threading.Timer(timeout, lambda: (fired.set(), proc.kill()))
        timer.start()
        result = None
        try:
            proc.stdin.write(script)
            proc.stdin.close()
            for line in proc.stdout:
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if "progress" in msg:
                    if report:
                        report(msg["progress"], msg.get("total"))
                elif "ok" in msg:
                    result = msg
            rc = proc.wait()
        except OSError as e:        # ssh thoát sớm (BrokenPipe khi ghi stdin)
            with contextlib.suppress(OSError):
                proc.stdin.close()
            rc = proc.wait()
            log.info("ssh %s: %s", h.ssh, e)
        except BaseException:
            proc.kill()
            raise
        finally:
            timer.cancel()
        err.seek(0)
        stderr = err.read().decode(errors="replace").strip()
    if result is None:
        if fired.is_set():
            raise DriveError(f"Hub {h.name} {doing} quá {timeout / 60:.0f} phút, đã dừng")
        if rc == 255:
            raise HubFallback(f"Không SSH được vào hub {h.name}: {stderr[-200:] or 'lỗi kết nối'}")
        raise DriveError(f"Hub {h.name} không chạy được lệnh {doing} (mã {rc}): {stderr[-300:]}")
    if not result.get("ok"):
        if result.get("code") == "no_pmd3":
            raise HubFallback(f"Hub {h.name}: {result.get('error')}")
        raise DriveError(f"Hub {h.name}: {result.get('error')}")
    return result


def _device_params(h: hub.Hub, serial: str, name: str, ios: bool) -> dict:
    return {"name": name, "kind": "ios" if ios else "android", "serial": serial if ios else hub.adb_serial(serial),
            "device_dir": DEVICE_DIR, "adb_port": HUB_ADB_PORT, "pmd3": h.pmd3, "docs_app": DOCS_APP}


def fetch_on_hub(h: hub.Hub, serial: str, meta: dict, name: str, ios: bool) -> None:
    """Hub tải video từ Drive rồi đẩy thẳng vào máy: Android -> DEVICE_DIR/<name>, iPhone -> Documents/<name> của
    DOCS_APP. Không có byte nào của video đi qua Mac."""
    url, headers = source(meta)
    params = {"url": url, "headers": headers, "size": meta.get("size"), "md5": meta.get("md5", ""),
              **_device_params(h, serial, name, ios)}
    timeout = 600 + (meta.get("size") or 0) / 500_000      # sàn 0,5 MB/s
    log.info("Hub %s đang tải video từ Drive: %s", h.name, meta.get("name"))
    result = _on_hub(h, params, timeout, "tải video", _progress(f"Hub {h.name}", meta))
    log.info("Hub %s đã tải và đẩy video vào máy (%s MB)", h.name, _mb(result.get("bytes")))


def stage_on_hub(h: hub.Hub, meta: dict, dest: str, report=None) -> int:
    """Hub tải sẵn video Drive về file `dest` trên ổ của hub (đường dẫn tính từ thư mục nhà), chưa đẩy vào máy
    (gami/app/hub_stage.py). Trả về số byte."""
    url, headers = source(meta)
    params = {"url": url, "headers": headers, "size": meta.get("size"), "md5": meta.get("md5", ""), "stage_to": dest}
    timeout = 600 + (meta.get("size") or 0) / 500_000
    return int(_on_hub(h, params, timeout, "tải sẵn video", report).get("bytes") or 0)


def push_from_hub(h: hub.Hub, serial: str, local: str, name: str, ios: bool) -> None:
    """Đẩy file video đã nằm sẵn trên ổ hub (`local`, tính từ thư mục nhà) vào máy qua USB, file trên hub giữ lại."""
    result = _on_hub(h, {"local": local, **_device_params(h, serial, name, ios)}, 600, "đẩy video vào máy")
    log.info("Hub %s đã đẩy video có sẵn trên hub vào máy (%s MB)", h.name, _mb(result.get("bytes")))


@contextlib.contextmanager
def staged(video_path: str, meta: dict | None, serial: str, ios: bool = False):
    """-> (video, on_device). Video thường: (file trên Mac, ""). Video Drive: hub tải + đẩy sẵn vào máy ->
    (Path(tên file), chỗ trên máy); hoặc Mac tải về thư mục tạm -> (file tạm, ""), xoá khi xong."""
    if not is_drive(video_path):
        yield Path(video_path), ""
        return
    meta = {"id": drive_id(video_path), **(meta or {})}
    ext = meta.get("ext") or _video_ext(meta.get("name", ""), meta.get("mime", "")) or ".mp4"
    name = f"gami_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}{ext}"
    on_device = None
    h = hub.hub_of(serial)
    if h is not None and h.keeps_files:
        try:
            fetch_on_hub(h, serial, meta, name, ios)
            on_device = name if ios else f"{DEVICE_DIR}/{name}"
        except HubFallback as e:
            log.warning("%s — Mac tải thay", e)
    if on_device is not None:
        yield Path(name), on_device
        return
    tmp = tmp_dir() / name
    try:
        download(meta, tmp)
        yield tmp, ""
    finally:
        tmp.unlink(missing_ok=True)
