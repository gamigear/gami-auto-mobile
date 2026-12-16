"""Đẩy sẵn video của bài lên ổ của hub (vd. laptop) trước giờ đăng.

Trước đây video chỉ chuyển lúc chạy bài: file trên Mac đi qua đường hầm SSH sang hub rồi vào máy, video Drive thì hub tải
về rồi đẩy vào máy. Giờ bài nháp / hẹn giờ của tài khoản trên máy ở hub được đẩy sẵn video lên hub ngay khi bài được tạo
(vd. vừa xong từ "Từ link") hoặc sửa, lúc chạy bài hub chỉ còn chép từ ổ của nó vào máy qua USB (vài giây).

Không quét định kỳ: chỗ tạo / sửa / huỷ / xoá bài gọi changed() / forget(), worker chạy xong bài gọi after_run(); một
luồng nền làm lần lượt các việc trong hàng đợi. Lúc app khởi động xét lại một lượt (bài tạo lúc app tắt, lần đẩy dở).

- Video trên Mac: Mac gửi qua `ssh <hub>` vào STAGE_DIR, kiểm tra md5. Bài "Từ link" của kênh bật watermark: đẩy bản
  đã gắn logo (gắn trên Mac lúc đẩy).
- Video Google Drive: hub tự tải về STAGE_DIR (gami/drive_fetch.py, "stage_to"), không đi qua Mac.
- Đẩy lên ổ laptop chứ không vào máy: máy có thể đang rớt USB lúc đẩy, bộ nhớ máy ít; hub biết máy qua devices.hub.
- stage_key = mã của bản sẽ đăng (file, kích thước, giờ sửa, logo + cài đặt logo). Đổi video / logo / kênh sang máy
  khác thì đẩy lại; lúc chạy bài mà mã không khớp, hub mất file hay lỗi thì quay về cách cũ (drive.staged).
- Bài xong (đã đăng, lỗi, huỷ, xoá…) thì xoá file trên hub; file sót (app tắt giữa chừng) dọn lúc app khởi động.

posts.stage_status: '' chưa đẩy · uploading đang đẩy · ready đã có trên hub · error lỗi (lý do ở stage_detail; sửa /
hẹn giờ bài thì đẩy lại, lúc chạy bài chuyển video như cũ).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import queue
import re
import shlex
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path, PurePosixPath

from .. import drive, hub, watermark
from ..posters import IOS_APPS
from ..tiktok import DEVICE_DIR
from ..watermark import WatermarkError
from . import db, watermarks

log = logging.getLogger("gami.hub_stage")

STAGE_DIR = ".cache/gami-stage"     # trên hub, tính từ thư mục nhà (lệnh ssh chạy ở đó)
ACTIVE = ("draft", "scheduled")
PMD3_TTL = 30 * 60                  # nhớ hub có pymobiledevice3 hay không trong ngần ấy giây
MAX_BYTES = float(os.environ.get("GAMI_STAGE_MAX_GB", "30")) * 1024 ** 3     # tổng video đẩy sẵn trên mỗi hub
CHUNK = 1024 * 1024
NAME_RE = re.compile(r"^[\w.-]+$")


class StageError(RuntimeError):
    pass


class Aborted(StageError):
    """Bài đổi trạng thái / app tắt giữa lúc đẩy."""


def _set(post_id: int, expect_key: str | None = None, **fields) -> bool:
    """Ghi các cột stage_* (không đổi updated_at: danh sách bài xếp theo cột đó). expect_key: chỉ ghi khi bài vẫn
    đang đẩy đúng bản này."""
    cols = ", ".join(f"{k} = ?" for k in fields)
    sql, args = f"UPDATE posts SET {cols} WHERE id = ?", [*fields.values(), post_id]
    if expect_key is not None:
        sql += " AND stage_key = ? AND stage_status = 'uploading'"
        args.append(expect_key)
    with db.connect() as c:
        return c.execute(sql, args).rowcount > 0


def _clear(post_id: int) -> None:
    _set(post_id, stage_status="", stage_hub="", stage_file="", stage_key="", stage_bytes=0, stage_detail="",
         stage_at=None)


# ---------------------------------------------------------------- bản sẽ đăng
def _meta(p: dict) -> dict:
    return {"id": drive.drive_id(p["video_path"]), **json.loads(p.get("video_meta") or "{}")}


def stage_key(p: dict) -> str:
    """Mã của bản video sẽ đăng. Không có file / thiếu logo -> StageError / WatermarkError."""
    wm = watermarks.for_post(p)
    if drive.is_drive(p["video_path"]):
        if wm is not None:      # bài Từ link luôn là file trên Mac
            raise StageError("Video Google Drive không gắn logo được nên không đẩy sẵn")
        m = _meta(p)
        src: list = ["drive", m["id"], m.get("md5") or m.get("size") or ""]
    else:
        try:
            st = Path(p["video_path"]).stat()
        except OSError:
            raise StageError("Không thấy file video trên Mac") from None
        src = ["file", p["video_path"], st.st_size, st.st_mtime_ns]
    if wm is not None:
        logo, s = wm
        src += ["logo", str(logo), logo.stat().st_mtime_ns, json.dumps(s, sort_keys=True)]
    return hashlib.sha1(json.dumps(src).encode()).hexdigest()[:16]


def _file_name(p: dict, key: str) -> str:
    if drive.is_drive(p["video_path"]):
        m = _meta(p)
        ext = m.get("ext") or drive._video_ext(m.get("name", ""), m.get("mime", "")) or ".mp4"
    else:
        ext = Path(p["video_path"]).suffix.lower() or ".mp4"
    return f"p{p['id']}_{key}{ext if NAME_RE.match(ext) else '.mp4'}"


@contextlib.contextmanager
def _local_video(p: dict):
    """File trên Mac để gửi lên hub: bản có logo (file tạm) nếu bài cần, không thì file gốc."""
    wm = watermarks.for_post(p)
    if wm is None:
        yield Path(p["video_path"])
        return
    logo, s = wm
    tmp = watermarks.tmp_dir() / f"stage{p['id']}_{uuid.uuid4().hex[:6]}.mp4"
    try:
        watermark.apply(Path(p["video_path"]), tmp, logo, s)
        yield tmp
    finally:
        tmp.unlink(missing_ok=True)


# ---------------------------------------------------------------- lệnh trên hub
def _ssh(h: hub.Hub, command: str, timeout: float = 60) -> str:
    try:
        r = subprocess.run(["ssh", *drive.SSH_OPTS, h.ssh, command], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise StageError(f"Hub {h.name} không trả lời sau {timeout:.0f}s") from None
    if r.returncode != 0:
        what = "Không SSH được vào hub" if r.returncode == 255 else "Lệnh trên hub lỗi"
        raise StageError(f"{what} {h.name}: {(r.stderr or r.stdout).strip()[-200:]}")
    return r.stdout


def upload(h: hub.Hub, src: Path, name: str, report=None) -> int:
    """Gửi file trên Mac lên STAGE_DIR/<name> của hub (ghi .part rồi đổi tên, so md5). Trả về số byte."""
    size = src.stat().st_size
    remote = f"{STAGE_DIR}/{name}"
    command = f"mkdir -p {STAGE_DIR} && cat > {remote}.part && md5sum < {remote}.part && mv -f {remote}.part {remote}"
    digest, done, out = hashlib.md5(), 0, b""
    timeout = 600 + size / 200_000      # sàn 0,2 MB/s
    with tempfile.TemporaryFile() as err, \
            subprocess.Popen(["ssh", *drive.SSH_OPTS, h.ssh, command], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=err) as proc:
        fired = threading.Event()
        timer = threading.Timer(timeout, lambda: (fired.set(), proc.kill()))
        timer.start()
        try:
            with open(src, "rb") as f:
                while chunk := f.read(CHUNK):
                    proc.stdin.write(chunk)
                    digest.update(chunk)
                    done += len(chunk)
                    if report:
                        report(done, size)
            proc.stdin.close()
            out = proc.stdout.read()
            rc = proc.wait()
        except BrokenPipeError:     # ssh thoát giữa chừng
            rc = proc.wait()
        except BaseException:
            proc.kill()
            raise
        finally:
            timer.cancel()
        err.seek(0)
        stderr = err.read().decode(errors="replace").strip()
    if fired.is_set():
        raise StageError(f"Đẩy lên hub {h.name} quá {timeout / 60:.0f} phút, đã dừng")
    if rc != 0:
        what = "Không SSH được vào hub" if rc == 255 else "Hub lỗi khi nhận video"
        raise StageError(f"{what} {h.name}: {stderr[-200:] or f'mã {rc}'}")
    if out.split()[:1] != [digest.hexdigest().encode()]:
        remove(h, name)
        raise StageError(f"Video trên hub {h.name} không khớp md5 với file trên Mac")
    return done


def remove(h: hub.Hub, *names: str) -> None:
    names = tuple(n for n in names if n and NAME_RE.match(n))
    if names:
        _ssh(h, f"cd {STAGE_DIR} 2>/dev/null && rm -f -- " + " ".join(f"{n} {n}.part" for n in names) + " || true")


def gc(h: hub.Hub) -> int:
    """Xoá file trên hub mà không bài nào giữ (bài bị xoá, lần đẩy bị ngắt), sửa lần cuối hơn 1 giờ trước."""
    out = _ssh(h, f"find {STAGE_DIR} -maxdepth 1 -type f -mmin +60 -printf '%f\\n' 2>/dev/null || true")
    keep = {r["stage_file"] for r in db.rows("SELECT stage_file FROM posts WHERE stage_hub = ? AND stage_file != ''",
                                              h.name)}
    stale = [n for n in out.split() if n.removesuffix(".part") not in keep]
    if stale:
        remove(h, *{n.removesuffix(".part") for n in stale})
        log.info("Hub %s: xoá %d file video đẩy sẵn không còn bài nào dùng", h.name, len(stale))
    return len(stale)


# ---------------------------------------------------------------- đẩy một bài
def target_hub(serial: str | None) -> hub.Hub | None:
    """Hub giữ máy của bài. Máy rớt USB lúc này thì lấy hub lần cuối thấy máy: vẫn đẩy sẵn lên đó được, cắm lại là
    chạy bài ngay."""
    if not serial:
        return None
    h = hub.hub_of(serial)
    if h is None:
        h = hub.by_name((db.row("SELECT hub FROM devices WHERE serial = ?", serial) or {}).get("hub"))
    return h if h is not None and h.keeps_files else None


def has_pmd3(h: hub.Hub) -> bool:
    """Hub có pymobiledevice3 (chép video từ hub vào iPhone) không. Không có thì bài iPhone đi đường Mac như cũ."""
    out = _ssh(h, f'for c in {shlex.quote(h.pmd3)} "$(command -v pymobiledevice3)" ~/.local/bin/pymobiledevice3; '
                  'do [ -n "$c" ] && [ -x "$c" ] && { echo yes; exit 0; }; done; echo no')
    return out.strip() == "yes"


def _post(post_id: int) -> dict | None:
    return db.row("SELECT status, stage_key FROM posts WHERE id = ?", post_id)


def hub_busy(name: str) -> bool:
    """Hub đang chạy bài: không đẩy video lên lúc này (điều khiển máy qua đường hầm cần mạng thông thoáng)."""
    return db.row("SELECT 1 FROM posts p JOIN accounts a ON a.id = COALESCE(p.run_account_id, p.account_id) JOIN devices d "
                  "ON d.serial = a.device_serial WHERE p.status = 'running' AND d.hub = ?", name) is not None


def stage(p: dict, h: hub.Hub, key: str, stop: threading.Event | None = None) -> str:
    """Đẩy video của bài p lên hub h -> "ready" | "error" | "aborted" (bài đổi / hub bắt đầu chạy bài / app tắt)."""
    name = _file_name(p, key)
    if p.get("stage_file") not in ("", None, name) and (oh := hub.by_name(p.get("stage_hub"))) is not None and oh.keeps_files:
        with contextlib.suppress(StageError):       # bản cũ (video / logo đổi, kênh đổi máy); không xoá được thì gc dọn
            remove(oh, p["stage_file"])
    _set(p["id"], stage_status="uploading", stage_hub=h.name, stage_file=name, stage_key=key, stage_bytes=0,
         stage_detail=f"Đang đẩy lên hub {h.name}…", stage_at=db.now())
    last = {"t": 0.0}

    def report(done: int, total: int | None) -> None:
        if time.monotonic() - last["t"] < 5:
            return
        last["t"] = time.monotonic()
        cur = _post(p["id"])
        if (stop is not None and stop.is_set()) or not cur or cur["status"] not in ACTIVE or cur["stage_key"] != key \
                or hub_busy(h.name):
            raise Aborted("Bài đã đổi / hub bắt đầu chạy bài, dừng đẩy")
        pct = f"{done * 100 // total}% · " if total else ""
        _set(p["id"], key, stage_detail=f"Đang đẩy lên hub {h.name}: {pct}{drive._mb(done)}/{drive._mb(total)} MB")

    t0 = time.monotonic()
    try:
        if drive.is_drive(p["video_path"]):
            n = drive.stage_on_hub(h, _meta(p), f"{STAGE_DIR}/{name}", report)
        else:
            with _local_video(p) as src:
                n = upload(h, src, name, report)
    except Exception as e:      # noqa: BLE001 — ghi lý do vào bài, lần sau thử lại
        with contextlib.suppress(Exception):
            remove(h, name)
        if isinstance(e, Aborted):
            _set(p["id"], key, stage_status="", stage_file="", stage_key="", stage_detail="")
            return "aborted"
        log.warning("Bài #%s: không đẩy sẵn được video lên hub %s: %s", p["id"], h.name, e)
        _set(p["id"], key, stage_status="error", stage_detail=str(e)[:300], stage_at=db.now())
        return "error"
    if not _set(p["id"], key, stage_status="ready", stage_bytes=n, stage_at=db.now(),
                stage_detail=f"Đã có sẵn trên hub {h.name} ({drive._mb(n)} MB)"):
        with contextlib.suppress(Exception):
            remove(h, name)
        return "aborted"
    log.info("Bài #%s: đã đẩy sẵn video lên hub %s (%s MB, %.0fs)", p["id"], h.name, drive._mb(n),
             time.monotonic() - t0)
    return "ready"


# ---------------------------------------------------------------- lúc chạy bài (worker)
def use_staged(p: dict, serial: str, ios: bool) -> str:
    """Bài đã có video trên hub đang giữ máy: hub chép vào máy qua USB, trả về chỗ trên máy. '' = dùng cách cũ."""
    if p.get("stage_status") != "ready" or not p.get("stage_file"):
        return ""
    h = hub.hub_of(serial)
    if h is None or h.name != p.get("stage_hub") or not h.keeps_files:
        return ""
    try:
        if stage_key(p) != p.get("stage_key"):
            return ""       # video / logo đổi sau khi đẩy: worker tự làm như cũ (bản mới đúng hơn)
    except (StageError, WatermarkError, OSError):
        return ""
    ext = PurePosixPath(p["stage_file"]).suffix or ".mp4"
    name = f"gami_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}{ext}"
    try:
        drive.push_from_hub(h, serial, f"{STAGE_DIR}/{p['stage_file']}", name, ios)
    except drive.DriveError as e:
        log.warning("Bài #%s: không dùng được video đẩy sẵn trên hub (%s) — chuyển như cũ", p["id"], e)
        _set(p["id"], stage_status="error", stage_detail=f"Lúc chạy bài: {e}"[:300], stage_at=db.now())
        return ""
    log.info("Bài #%s: dùng video đẩy sẵn trên hub %s", p["id"], h.name)
    return name if ios else f"{DEVICE_DIR}/{name}"


@contextlib.contextmanager
def video_for(p: dict, serial: str, ios: bool = False):
    """-> (video, on_device) để đăng: bản đẩy sẵn trên hub nếu có, không thì như cũ (Drive: hub tải / Mac tải;
    bài Từ link: gắn logo nếu kênh bật watermark)."""
    on_device = use_staged(p, serial, ios)
    if on_device:
        yield Path(PurePosixPath(on_device).name), on_device
        return
    with drive.staged(p["video_path"], json.loads(p.get("video_meta") or "{}"), serial, ios=ios) as (video, dev), \
            watermarks.applied(p, video, dev) as video:
        yield video, dev


# ---------------------------------------------------------------- luồng nền (hàng đợi)
class Stager:
    def __init__(self):
        # Mặc định tắt khi GAMI_NO_WORKER=1 (thử giao diện / chạy test): đặt GAMI_HUB_STAGE=1 để bật riêng.
        default = "0" if os.environ.get("GAMI_NO_WORKER") == "1" else "1"
        self.enabled = os.environ.get("GAMI_HUB_STAGE", default) == "1"
        self.current: int | None = None
        self._q: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        self._queued: set[int] = set()          # bài đang nằm trong hàng đợi (không xếp trùng)
        self._deferred: set[int] = set()        # bài đợi hub chạy xong bài đang chạy
        self._pmd3_seen: dict[str, tuple[float, bool]] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        # lần đẩy dở khi app tắt: lượt xét lúc khởi động đẩy lại
        db.execute("UPDATE posts SET stage_status = '', stage_file = '', stage_key = '', stage_detail = '' "
                   "WHERE stage_status = 'uploading'")
        if not self.enabled:
            log.warning("Đẩy sẵn video lên hub đang tắt (GAMI_HUB_STAGE)")
            return
        self._thread = threading.Thread(target=self._loop, name="hub-stage", daemon=True)
        self._thread.start()
        self._q.put(("startup",))

    def stop(self) -> None:
        self._stop.set()
        self._q.put(None)

    # ---------- sự kiện (gọi từ server / worker / Từ link, trả về ngay) ----------
    def request(self, *post_ids: int) -> None:
        """Bài vừa tạo / sửa / đổi trạng thái: xét lại (đẩy lên, đẩy lại hay xoá file trên hub)."""
        if self._thread is None:
            return
        with self._lock:
            new = [i for i in dict.fromkeys(post_ids) if i and i not in self._queued]
            self._queued.update(new)
        for i in new:
            self._q.put(("post", i))

    def forget(self, post: dict) -> None:
        """Bài đã bị xoá khỏi DB: xoá file của nó trên hub."""
        if self._thread is not None and post.get("stage_file"):
            self._q.put(("rm", post.get("stage_hub"), post["stage_file"]))

    def after_run(self, post_id: int) -> None:
        """Worker chạy xong một bài: bỏ file của bài đó, đẩy các bài đang đợi hub rảnh."""
        with self._lock:
            ids = [post_id, *self._deferred]
            self._deferred.clear()
        self.request(*ids)

    def _loop(self) -> None:
        while not self._stop.is_set():
            item = self._q.get()
            if item is None:
                return
            try:
                if item[0] == "post":
                    with self._lock:
                        self._queued.discard(item[1])
                    self.process(item[1])
                elif item[0] == "rm":
                    _remove_on(item[1], item[2])
                elif item[0] == "startup":
                    self.startup()
            except Exception:
                log.exception("Lỗi khi đẩy sẵn video lên hub (%s)", item)

    # ---------- việc ----------
    def startup(self) -> None:
        """Một lượt lúc app khởi động: bài tạo / sửa lúc app tắt, lần đẩy dở, file sót trên hub."""
        rows = db.rows("SELECT p.id FROM posts p LEFT JOIN accounts a ON a.id = p.account_id "
                       "WHERE (p.status IN ('draft', 'scheduled') AND a.deleted_at IS NULL) "
                       "OR (p.stage_file != '' AND p.status != 'running') "
                       "ORDER BY p.status = 'scheduled' DESC, p.run_at, p.id DESC")
        for h in hub.hubs():
            if h.keeps_files:
                try:
                    gc(h)
                except StageError as e:
                    log.info("Chưa dọn được thư mục đẩy sẵn trên hub %s: %s", h.name, e)
        self.request(*(r["id"] for r in rows))

    def _pmd3(self, h: hub.Hub) -> bool:
        at, ok = self._pmd3_seen.get(h.name, (-1e9, False))
        if time.monotonic() - at >= PMD3_TTL:
            try:
                ok = has_pmd3(h)
            except StageError:
                return False        # hub không trả lời: lần sau hỏi lại
            self._pmd3_seen[h.name] = (time.monotonic(), ok)
        return ok

    def process(self, post_id: int) -> str:
        """Xét một bài -> việc đã làm (để log / test): ready · error · aborted · skip · drop · defer · ..."""
        p = db.row("SELECT p.*, a.device_serial, a.platform, a.deleted_at account_deleted FROM posts p "
                   "LEFT JOIN accounts a ON a.id = p.account_id WHERE p.id = ?", post_id)
        if p is None or p["status"] == "running":
            return "skip"
        h = target_hub(p["device_serial"]) if p["account_id"] and not p["account_deleted"] else None
        if p["status"] not in ACTIVE or h is None or (p["platform"] in IOS_APPS and not self._pmd3(h)):
            # bài xong / huỷ / bỏ tài khoản / kênh ở máy cắm thẳng vào Mac / iPhone mà hub không chép được
            if not (p["stage_status"] or p["stage_file"]):
                return "skip"
            _remove_on(p["stage_hub"], p["stage_file"])
            _clear(p["id"])
            return "drop"
        try:
            key = stage_key(p)
        except (StageError, WatermarkError, OSError) as e:
            _set(p["id"], stage_status="error", stage_detail=str(e)[:300], stage_at=db.now())
            return "error"
        if p["stage_key"] == key and p["stage_hub"] == h.name and p["stage_status"] == "ready":
            return "skip"
        # Cả bài đã tới giờ cũng đẩy (vd. đang chờ giãn cách, máy chưa cắm): worker mà chạy bài giữa lúc đang đẩy thì
        # nó chuyển video như cũ, lần đẩy tự dừng (stage: bài rời nháp / hẹn giờ, hub bắt đầu chạy bài).
        if hub_busy(h.name):
            with self._lock:
                self._deferred.add(p["id"])
            return "defer"      # đẩy khi worker chạy xong bài đang chạy (after_run)
        held = (db.row("SELECT COALESCE(SUM(stage_bytes), 0) n FROM posts WHERE stage_hub = ? "
                       "AND stage_status = 'ready' AND id != ?", h.name, p["id"]) or {}).get("n", 0)
        size = (_meta(p).get("size") if drive.is_drive(p["video_path"]) else Path(p["video_path"]).stat().st_size) or 0
        if held + size > MAX_BYTES:
            _set(p["id"], stage_status="error", stage_at=db.now(),
                 stage_detail=f"Hub {h.name} đang giữ {drive._mb(held)} MB video đẩy sẵn, quá giới hạn "
                              f"{MAX_BYTES / 1024 ** 3:.0f} GB (GAMI_STAGE_MAX_GB)")
            return "error"
        self.current = p["id"]
        try:
            done = stage(p, h, key, self._stop)
        finally:
            self.current = None
        if done == "aborted" and not self._stop.is_set():
            with self._lock:
                self._deferred.add(p["id"])
        return done


def _remove_on(hub_name: str | None, name: str | None) -> None:
    h = hub.by_name(hub_name)
    if h is None or not h.keeps_files or not name:
        return
    try:
        remove(h, name)
    except StageError as e:
        log.info("Chưa xoá được video đẩy sẵn %s trên hub %s: %s", name, h.name, e)     # gc lúc khởi động dọn


stager = Stager()
changed = stager.request
forget = stager.forget
after_run = stager.after_run


def account_changed(account_id: int) -> None:
    """Logo / cài đặt watermark của kênh đổi: xét lại các bài chưa chạy của kênh."""
    if stager._thread is None:
        return
    stager.request(*(r["id"] for r in db.rows(
        "SELECT id FROM posts WHERE account_id = ? AND status IN ('draft', 'scheduled')", account_id)))
