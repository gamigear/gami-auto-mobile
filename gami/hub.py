"""Hub: máy khác cắm điện thoại qua USB (vd. laptop "hub1", nối qua Tailscale), Gami trên Mac điều khiển từ xa.

adb server và usbmuxd của hub được đưa về Mac bằng đường hầm SSH (LaunchAgent `com.gami.hub-hub1`):
    127.0.0.1:15037 -> adb server của laptop (dịch vụ `gami-adb` của systemd --user trên laptop)
    127.0.0.1:27016 -> /var/run/usbmuxd của laptop (chỉ có khi đang cắm iPhone)
Cấu hình ở <GAMI_DATA_DIR>/hubs.json (hoặc đường dẫn trong GAMI_HUBS_FILE):
    [{"name": "hub1", "adb": "127.0.0.1:15037", "usbmux": "127.0.0.1:27016"}]
Tuỳ chọn: "ssh" (host để `ssh <host>` chạy lệnh trên hub, mặc định = name; "" = không dùng) cho video Google Drive
(hub tự tải rồi đẩy vào máy, xem gami/drive.py), video đẩy sẵn (gami/app/hub_stage.py) và đường hầm video của nút
Điều khiển (gami/app/remote.py); "files": false = hub không tải / giữ video (hub macOS: hai việc đó cần lệnh GNU + adb
trong PATH của ssh), Mac đẩy video qua đường hầm adb, ssh chỉ để Điều khiển; "pmd3" (đường dẫn pymobiledevice3 trên
hub, để đẩy video vào iPhone).

Máy Android ở hub đi qua adbutils chứ không gọi `adb -P 15037`: khi đường hầm rớt, adb CLI sẽ tự bật
một adb server thứ hai trên Mac ở cổng đó, tranh cổng USB với adb server chính.

Máy nối adb qua wifi với hub (`adb tcpip 5555` rồi hub `adb connect ip:5555`, để máy cắm sạc tường) có serial adb là
"ip:5555": Gami vẫn gọi máy bằng serial thật (ro.serialno) như khi cắm USB, hub tự đổi sang serial adb (adb_serial).
"""

from __future__ import annotations

import json
import logging
import os
import re
import socket
import stat
import struct
import time
from dataclasses import dataclass
from pathlib import Path

import adbutils

log = logging.getLogger("gami.hub")


def config_path() -> Path:
    return Path(os.environ.get("GAMI_HUBS_FILE") or Path(os.environ.get("GAMI_DATA_DIR", "data")) / "hubs.json")


def _split(addr: str) -> tuple[str, int]:
    host, _, port = addr.rpartition(":")
    return host or "127.0.0.1", int(port)


def port_open(addr: str, timeout: float = 1.0) -> bool:
    try:
        socket.create_connection(_split(addr), timeout=timeout).close()
        return True
    except OSError:
        return False


@dataclass(frozen=True)
class Hub:
    name: str
    adb: str = ""       # "host:port" của adb server (qua đường hầm)
    usbmux: str = ""    # "host:port" của usbmuxd (pymobiledevice3 --usbmux)
    ssh: str = ""       # host SSH của hub (tải video Drive ngay trên hub); "" = Mac tải
    pmd3: str = ""      # pymobiledevice3 trên hub; "" = tự tìm trong PATH / ~/.local/bin
    files: bool = True  # hub tự tải video Drive / giữ video đẩy sẵn (cần ssh); False = Mac đẩy qua đường hầm adb

    @property
    def keeps_files(self) -> bool:
        """Hub tải / giữ video thay Mac được không (gami/drive.py, gami/app/hub_stage.py)."""
        return bool(self.ssh) and self.files

    def client(self, timeout: float = 10) -> adbutils.AdbClient:
        host, port = _split(self.adb)
        return adbutils.AdbClient(host=host, port=port, socket_timeout=timeout)


_cache: tuple[float, list[Hub]] = (-1.0, [])
# serial (Android) / UDID (iPhone) -> hub đang thấy máy đó, cập nhật mỗi lần liệt kê
_android: dict[str, Hub] = {}
_ios: dict[str, Hub] = {}
_status: dict[str, dict] = {}     # tên hub -> {"adb": ok/lỗi, "usbmux": ...} lần liệt kê gần nhất
_adb_serial: dict[str, str] = {}  # serial thật -> serial adb ở hub, chỉ khi khác nhau (máy nối qua wifi: "ip:5555")
_net_real: dict[tuple[str, str], tuple[str, float]] = {}    # (hub, serial wifi) -> (serial thật, lúc hỏi máy)
NET_TTL = 600                     # hỏi lại serial thật của máy wifi sau ngần ấy giây (IP có thể đổi máy)


def hubs() -> list[Hub]:
    """Danh sách hub trong file cấu hình (đọc lại khi file đổi). Không có file = không có hub."""
    global _cache
    path = config_path()
    try:
        mtime = path.stat().st_mtime
    except OSError:
        _cache = (-1.0, [])
        return []
    if mtime != _cache[0]:
        try:
            items = json.loads(path.read_text())
            _cache = (mtime, [Hub(str(h["name"]), h.get("adb", ""), h.get("usbmux", ""),
                                  str(h.get("ssh", h["name"]) or ""), h.get("pmd3", ""),
                                  h.get("files", True) is not False) for h in items])
        except (ValueError, KeyError, TypeError) as e:
            log.error("Không đọc được %s: %s", path, e)
            _cache = (mtime, [])
    return _cache[1]


def is_network(serial: str) -> bool:
    """Serial adb của máy nối qua wifi: "192.168.1.25:5555" (adb tcpip) hay "adb-<serial>-xxxx._adb-tls-connect._tcp"."""
    return ":" in serial or "._adb-tls-" in serial


def _real_serial(h: Hub, serial: str, state: str) -> str:
    """Serial thật (ro.serialno) của máy nối qua wifi, để bài / kênh vẫn khớp máy như khi cắm USB. Hỏi máy rồi nhớ
    NET_TTL giây; máy chưa dùng được (offline, unauthorized) thì dùng lần hỏi trước, chưa từng hỏi được thì giữ serial wifi."""
    key = (h.name, serial)
    known = _net_real.get(key)
    if state == "device" and (known is None or time.time() - known[1] > NET_TTL):
        try:
            real = str(h.client(timeout=5).device(serial).shell("getprop ro.serialno", timeout=5)).strip()
        except (adbutils.AdbError, OSError) as e:
            log.info("Không đọc được serial thật của %s ở hub %s: %s", serial, h.name, e)
            real = ""
        if re.fullmatch(r"[\w.-]+", real) and not is_network(real):
            known = _net_real[key] = (real, time.time())
    return known[0] if known else serial


def android_devices() -> dict[str, dict]:
    """Máy Android ở các hub: {serial thật: {state, model, hub}} (cùng dạng với worker.adb_devices).
    Cùng máy vừa cắm USB vừa nối wifi: lấy đường đang dùng được, ngang nhau thì USB. Xét chung mọi hub: máy cắm USB ở
    hub này mà hub khác vẫn nối wifi tới nó (vd. hub2 bật lại, `adb connect ip:5555` tự chạy) thì đi USB, và serial
    adb luôn là của đúng hub được chọn (16/11/2026: hub được chọn là hub3 nhưng còn giữ "ip:5555" của hub2 →
    "device '192.168.1.25:5555' not found", mọi bài trên máy hỏng)."""
    found: dict[str, dict] = {}
    best: dict[str, tuple[tuple[bool, bool], Hub, adbutils.AdbDeviceInfo]] = {}
    for h in hubs():
        if not h.adb:
            continue
        for serial in [s for s, hub in _android.items() if hub.name == h.name]:
            _android.pop(serial)
            _adb_serial.pop(serial, None)
        try:
            items = h.client(timeout=3).list(extended=True)
        except (adbutils.AdbError, OSError) as e:
            set_status(h.name, "adb", f"mất kết nối ({e.__class__.__name__})")
            continue
        set_status(h.name, "adb", "ok")
        for d in items:
            real = _real_serial(h, d.serial, d.state) if is_network(d.serial) else d.serial
            rank = (d.state == "device", not is_network(d.serial))
            if real not in best or rank > best[real][0]:
                best[real] = (rank, h, d)
    for real, (_, h, d) in best.items():
        found[real] = {"state": d.state, "model": d.tags.get("model", "").replace("_", "-"), "hub": h.name}
        _android[real] = h
        if d.serial != real:
            _adb_serial[real] = d.serial
        else:
            _adb_serial.pop(real, None)
    return found


def set_ios_routes(hub: Hub, udids) -> None:
    """ios.ios_devices() báo các iPhone đang thấy qua usbmuxd của hub."""
    for udid in [u for u, h in _ios.items() if h.name == hub.name]:
        _ios.pop(udid)
    for udid in udids:
        _ios[udid] = hub


def set_status(name: str, key: str, value) -> None:
    _status.setdefault(name, {})[key] = value


def hub_of(serial: str | None) -> Hub | None:
    """Hub đang giữ máy này (None = cắm thẳng vào Mac). Chưa biết thì hỏi lại các hub một lần."""
    if not serial or not hubs():
        return None
    if serial not in _android and serial not in _ios:
        android_devices()
    return _android.get(serial) or _ios.get(serial)


def by_name(name: str | None) -> Hub | None:
    return next((h for h in hubs() if h.name == name), None) if name else None


def adb_serial(serial: str) -> str:
    """Serial để gọi adb server của hub: khác serial thật khi máy nối qua wifi ("ip:5555")."""
    return _adb_serial.get(serial, serial)


def adb_device(serial: str | None) -> adbutils.AdbDevice | None:
    """AdbDevice qua adb server của hub cho máy ở hub; None nếu máy cắm thẳng vào Mac."""
    h = hub_of(serial)
    return h.client().device(adb_serial(serial)) if h is not None and h.adb else None


SYNC_CHUNK = 32 * 1024    # mỗi gói DATA của giao thức sync, adbd nhận tối đa 64 KiB


def push(dev: adbutils.AdbDevice, src: str | Path, dst: str, mode: int = 0o644) -> int:
    """`adb push` một file qua adb server của hub, trả về số byte đã gửi.

    Không dùng `dev.sync.push`: adbutils gửi bằng socket.send(), có thể chỉ gửi được một phần gói. Qua đường hầm
    SSH bộ đệm hay đầy nên file từ ~1 MB bị lệch giao thức, máy trả FAIL "invalid data message" (đo 01/11/2026)."""
    path = f"{dst},{stat.S_IFREG | mode}".encode()
    total = 0
    with dev.open_transport(timeout=120) as c, open(src, "rb") as f:
        c.send_command("sync:")
        c.check_okay()
        sock = c.conn
        sock.sendall(b"SEND" + struct.pack("<I", len(path)) + path)
        while chunk := f.read(SYNC_CHUNK):
            sock.sendall(b"DATA" + struct.pack("<I", len(chunk)) + chunk)
            total += len(chunk)
        sock.sendall(b"DONE" + struct.pack("<I", int(time.time())))
        status = c.read_exact(4)
        if status != b"OKAY":
            msg = c.read_exact(c.read_uint32()).decode(errors="replace") if status == b"FAIL" else repr(status)
            raise adbutils.AdbError(f"push {dst}: {msg}")
    return total


def usbmux_args(udid: str | None) -> list[str]:
    """Tham số thêm cho pymobiledevice3 khi iPhone ở hub."""
    h = _ios.get(udid or "")
    return ["--usbmux", h.usbmux] if h is not None and h.usbmux else []


def status() -> list[dict]:
    """Trạng thái từng hub cho giao diện: đường hầm adb/usbmux có lên không, đang thấy mấy máy."""
    out = []
    for h in hubs():
        st = _status.get(h.name, {})
        out.append({
            "name": h.name,
            "adb": st.get("adb", "chưa kiểm tra") if h.adb else "",
            "usbmux": st.get("usbmux", "chưa kiểm tra") if h.usbmux else "",
            "devices": sorted(s for s, hub in {**_android, **_ios}.items() if hub.name == h.name),
        })
    return out
