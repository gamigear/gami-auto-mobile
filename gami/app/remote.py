"""Điều khiển máy Android từ xa: nút "Điều khiển" ở trang Thiết bị mở cửa sổ scrcpy trên màn hình Mac (máy chạy Gami),
để người dùng tự bấm trên điện thoại (đăng nhập, cấp quyền, đồng ý điều khoản…) khi không ngồi cạnh máy.

- Máy cắm thẳng Mac: `scrcpy --serial <máy>` qua adb server của Mac.
- Máy ở hub: scrcpy nói chuyện với adb server của hub (ADB_SERVER_SOCKET = đường hầm adb của hub), `--force-adb-forward`
  mở cổng video trên hub, Gami mở thêm một đường hầm SSH riêng `-L <cổng>:127.0.0.1:<cổng>` để Mac nhận video.
  Máy ở hub sạc yếu qua cổng USB laptop (Fold3 rớt USB 2 lần khi chiếu 1600px/6 Mbps, 02/11/2026) nên dùng bản
  nhẹ: 1200px, 3 Mbps, 30 fps, tắt màn hình thật (cửa sổ trên Mac vẫn hiện; đóng cửa sổ thì màn hình máy sáng lại).
Không giữ khoá máy của worker: bài hẹn giờ vẫn chạy trong lúc cửa sổ mở (người dùng thấy Gami bấm).
Đóng cửa sổ hoặc máy rớt USB thì scrcpy thoát, Gami tự đóng đường hầm. Gami khởi động lại thì cửa sổ đóng theo.
"""

from __future__ import annotations

import logging
import os
import shutil
import socket
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import APIRouter, HTTPException

from .. import hub
from ..posters import ios_devices
from . import db

log = logging.getLogger("gami.remote")
router = APIRouter()

PORT_BASE = 27190       # cổng video cho máy ở hub (27183 = mặc định của scrcpy, 27184 = ioscpy của dự án khác)
LIGHT = ["--max-size=1200", "--video-bit-rate=3M", "--max-fps=30", "--turn-screen-off"]
# Dòng của scrcpy-server (đi qua adb, ghi ngay): đã chạy trên máy. Log của scrcpy (client) bị đệm tới lúc thoát
# khi ghi ra file nên không chờ "INFO: Texture" được; thấy dòng này rồi chờ thêm GRACE giây xem client có thoát không.
READY = "[server] INFO: Device:"
GRACE = 2.0
LOG_DIR = Path("logs")


class RemoteError(Exception):
    pass


@dataclass
class Session:
    serial: str
    title: str
    proc: subprocess.Popen
    tunnel: subprocess.Popen | None = None
    port: int | None = None
    started: float = field(default_factory=time.time)


_sessions: dict[str, Session] = {}
_lock = threading.Lock()


def running(serial: str) -> bool:
    s = _sessions.get(serial)
    return s is not None and s.proc.poll() is None


def command(serial: str, title: str, h: hub.Hub | None, port: int | None) -> tuple[list[str], dict]:
    """Lệnh scrcpy + biến môi trường cho một máy (h = hub đang giữ máy, None = cắm thẳng Mac)."""
    # máy ở hub nối qua wifi: adb server của hub biết máy bằng "ip:5555", không phải serial thật
    adb_serial = hub.adb_serial(serial) if h is not None else serial
    args = [shutil.which("scrcpy") or "scrcpy", f"--serial={adb_serial}", "--no-audio", f"--window-title={title}"]
    env = dict(os.environ)
    if h is not None:
        # adb CLI tự bật adb server khi không nối được: chỉ chạy khi đường hầm adb của hub đang lên (open_window kiểm tra)
        env["ADB_SERVER_SOCKET"] = f"tcp:{h.adb}"
        args += ["--force-adb-forward", f"--port={port}", "--tunnel-host=127.0.0.1", f"--tunnel-port={port}", *LIGHT]
    return args, env


def tunnel_command(h: hub.Hub, port: int) -> list[str]:
    """Đường hầm riêng cho cổng video (không dùng ControlMaster: forward nằm trong master, master chết là mất)."""
    return ["ssh", "-N", "-o", "BatchMode=yes", "-o", "ControlMaster=no", "-o", "ControlPath=none",
            "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=15", "-o", "ConnectTimeout=15",
            "-L", f"127.0.0.1:{port}:127.0.0.1:{port}", h.ssh]


def _listening(port: int) -> bool:
    """Đã có tiến trình nghe ở 127.0.0.1:<port> (thử bind thay vì kết nối: kết nối vào đường hầm khi bên hub chưa có
    gì nghe làm ssh ghi "open failed" vào log)."""
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            return True
    return False


def _free_port() -> int:
    used = {s.port for s in _sessions.values()}
    for port in range(PORT_BASE, PORT_BASE + 50):
        if port in used:
            continue
        if not _listening(port):
            return port
    raise RemoteError(f"Hết cổng trống {PORT_BASE}–{PORT_BASE + 49} cho cửa sổ điều khiển")


def _title(serial: str, h: hub.Hub | None) -> str:
    row = db.row("SELECT name, model FROM devices WHERE serial = ?", serial) or {}
    name = (row.get("name") or "").strip() or row.get("model") or serial
    return f"{name} ({h.name})" if h is not None else name


def _stop(p: subprocess.Popen | None) -> None:
    if p is None or p.poll() is not None:
        return
    p.terminate()
    try:
        p.wait(timeout=5)
    except subprocess.TimeoutExpired:
        p.kill()


def _last_line(path: Path) -> str:
    try:
        lines = [x.strip() for x in path.read_text(errors="replace").splitlines() if x.strip()]
    except OSError:
        return ""
    errors = [x for x in lines if x.startswith(("ERROR", "error:", "adb:"))]
    return (errors or lines or [""])[-1]


def open_window(serial: str, wait: float = 15.0) -> dict:
    """Mở cửa sổ điều khiển (đang mở thì thôi). Trả {"title", "already"}; lỗi -> RemoteError."""
    with _lock:
        s = _sessions.get(serial)
        if s is not None and s.proc.poll() is None:
            return {"title": s.title, "already": True}
        _end(serial)
        if not shutil.which("scrcpy"):
            raise RemoteError("Mac chưa cài scrcpy (brew install scrcpy)")
        h = hub.hub_of(serial)
        if h is not None:
            if not h.adb or not hub.port_open(h.adb):
                raise RemoteError(f"Mất đường hầm adb tới hub {h.name} — kiểm tra LaunchAgent com.gami.hub-{h.name}")
            if not h.ssh:
                raise RemoteError(f"Hub {h.name} chưa khai báo ssh trong hubs.json, không mở được đường hầm video")
        title = _title(serial, h)
        LOG_DIR.mkdir(exist_ok=True)
        log_path = LOG_DIR / f"scrcpy-{serial}.log"
        tunnel = port = None
        with open(log_path, "w") as out:
            if h is not None:
                port = _free_port()
                tunnel = subprocess.Popen(tunnel_command(h, port), stdin=subprocess.DEVNULL, stdout=out,
                                          stderr=subprocess.STDOUT)
                deadline = time.time() + 20
                while not _listening(port):
                    if tunnel.poll() is not None or time.time() > deadline:
                        _stop(tunnel)
                        raise RemoteError(f"Không mở được đường hầm video tới hub {h.name}: {_last_line(log_path)}")
                    time.sleep(0.3)
            args, env = command(serial, title, h, port)
            proc = subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT)
        deadline, ready = time.time() + wait, None
        while ready is None or time.time() < ready + GRACE:
            if proc.poll() is not None:
                _stop(tunnel)
                raise RemoteError(f"scrcpy dừng ngay: {_last_line(log_path) or f'mã thoát {proc.returncode}'}")
            if ready is None and READY in log_path.read_text(errors="replace"):
                ready = time.time()
            if time.time() > deadline:
                break       # máy chậm, scrcpy vẫn chạy: coi như đã mở
            time.sleep(0.2)
        s = _sessions[serial] = Session(serial, title, proc, tunnel, port)
    threading.Thread(target=_watch, args=(s,), name=f"scrcpy-{serial}", daemon=True).start()
    log.info("Mở cửa sổ điều khiển %s%s", title, f" (cổng {port})" if port else "")
    return {"title": title, "already": False}


def _watch(s: Session) -> None:
    """scrcpy thoát (người dùng đóng cửa sổ, máy rớt USB) -> đóng đường hầm, bỏ phiên."""
    code = s.proc.wait()
    with _lock:
        if _sessions.get(s.serial) is s:
            _sessions.pop(s.serial)
        _stop(s.tunnel)
    log.info("Cửa sổ điều khiển %s đã đóng (mã %s)", s.title, code)


def _end(serial: str) -> None:
    s = _sessions.pop(serial, None)
    if s is not None:
        _stop(s.proc)
        _stop(s.tunnel)


def close_window(serial: str) -> None:
    with _lock:
        _end(serial)


def close_all() -> None:
    with _lock:
        for serial in list(_sessions):
            _end(serial)


@router.post("/api/devices/{serial}/control")
def open_control(serial: str):
    if serial in ios_devices():
        raise HTTPException(400, "Chưa điều khiển iPhone từ xa được — chỉ máy Android")
    try:
        return open_window(serial)
    except RemoteError as e:
        raise HTTPException(502, str(e))


@router.delete("/api/devices/{serial}/control")
def close_control(serial: str):
    close_window(serial)
    return {"ok": True}
