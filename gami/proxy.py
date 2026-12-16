"""Proxy cho máy Android: mỗi máy gán 1 proxy trong danh sách của Gami, chạy bằng app sing-box (VPN).

- Danh sách proxy (HTTP / SOCKS5, có hoặc không user:pass) nằm trong Gami; mỗi máy gán 1 proxy.
- Gami phát cấu hình sing-box của từng máy ở /api/devices/<serial>/singbox.json; máy tải về qua
  `adb reverse` cổng của Gami. App sing-box (io.nekohasekai.sfa) trên máy có hồ sơ Remote tên "Gami"
  trỏ vào URL đó: đổi proxy = Update profile rồi Stop/Start. Lần đầu nhập hồ sơ bằng link
  sing-box://import-remote-profile (sing-box không có lệnh adb để bật/tắt, nên bấm bằng uiautomator2).
- Mọi kết nối của máy đi qua VPN → proxy, cả DNS (DoH qua proxy). UDP (QUIC) bị chặn để app quay về TCP;
  VPN không có IPv6 nên Android chặn IPv6. Proxy chết thì app mất mạng chứ không lộ IP nhà.
- Trước mỗi bài (gami/app/proxies.py), Gami kiểm tra VPN đang là sing-box với đúng proxy được gán và
  IP ra ngoài của máy (curl qua adb) khớp proxy; sai thì bật lại, vẫn sai thì không đăng.

Máy ở hub: `adb reverse` của hub trỏ về chính hub chứ không về Mac, nên lúc nạp cấu hình Gami mở thêm đường hầm
`ssh -R` từ hub về cổng Gami trên Mac (máy → hub:<cổng 28700+> → Mac:<cổng Gami>), nạp xong thì đóng. Cần "ssh" của hub
trong hubs.json.
Android chỉ chạy 1 VPN một lúc: gnirehtet chỉ bám máy không có mạng riêng (tools/gnirehtet-autorun.sh).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shlex
import subprocess
import tempfile
import time
import zlib
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, unquote

import adbutils

from . import hub
from .tiktok import StepError, TikTokPoster

log = logging.getLogger("gami.proxy")

SFA = "io.nekohasekai.sfa"
SFA_ACTIVITY = f"{SFA}/.compose.MainActivity"
PROFILE = "Gami"                       # tên hồ sơ trong app sing-box
SCHEMES = {"socks5": "socks5", "socks5h": "socks5", "socks": "socks5", "http": "http"}
IP_URL = "https://api.ipify.org"
HUB_PORT_BASE = 28700                  # cổng trên hub cho đường hầm tải cấu hình (tránh 8700: hub có thể chạy Gami riêng)


@dataclass(frozen=True)
class Proxy:
    scheme: str            # socks5 | http
    host: str
    port: int
    username: str = ""
    password: str = ""

    @classmethod
    def from_row(cls, r: dict) -> "Proxy":
        return cls(r["scheme"], r["host"], int(r["port"]), r["username"], r["password"])

    def url(self, scheme: str | None = None) -> str:
        cred = f"{quote(self.username, safe='')}:{quote(self.password, safe='')}@" if self.username else ""
        return f"{scheme or self.scheme}://{cred}{self.host}:{self.port}"

    def fingerprint(self) -> str:
        """Mã của cấu hình đang nạp trên máy: đổi proxy (hay đổi mật khẩu) thì phải nạp lại."""
        raw = json.dumps([self.scheme, self.host, self.port, self.username, self.password])
        return hashlib.sha1(raw.encode()).hexdigest()[:12]


def parse_line(line: str, default_scheme: str = "socks5") -> tuple[Proxy, str]:
    """Một dòng trong danh sách → (proxy, nhãn). Nhận các dạng
        host:port    host:port:user:pass    user:pass:host:port    user:pass@host:port
        socks5://user:pass@host:port    http://host:port
    Phần sau khoảng trắng đầu tiên là nhãn (vd. "1.2.3.4:1080:u:p  VN Viettel 1")."""
    token, *rest = line.strip().split(None, 1)
    label = rest[0].strip() if rest else ""
    scheme = default_scheme
    m = re.match(r"^([a-z0-9]+)://(.*)$", token, re.I)
    if m:
        s = m.group(1).lower()
        if s not in SCHEMES:
            raise ValueError(f"không hỗ trợ kiểu {s}:// (chỉ http, socks5)")
        scheme, token = SCHEMES[s], m.group(2).rstrip("/")
    user = pw = ""
    if "@" in token:
        cred, _, hostport = token.rpartition("@")
        user, _, pw = cred.partition(":")
        user, pw = unquote(user), unquote(pw)
        host, _, port = hostport.rpartition(":")
    else:
        parts = token.split(":")
        if len(parts) == 2:
            host, port = parts
        elif len(parts) == 4 and not parts[1].isdigit() and parts[3].isdigit():
            user, pw, host, port = parts
        elif len(parts) >= 4:
            host, port, user, pw = parts[0], parts[1], parts[2], ":".join(parts[3:])
        else:
            raise ValueError("không đúng dạng host:port hoặc host:port:user:pass")
    if not host or not re.fullmatch(r"[A-Za-z0-9.\-]+", host):
        raise ValueError(f"host không hợp lệ: {host!r}")
    if not port.isdigit() or not 0 < int(port) < 65536:
        raise ValueError(f"cổng không hợp lệ: {port!r}")
    return Proxy(scheme, host, int(port), user, pw), label


def singbox_config(p: Proxy) -> dict:
    """Cấu hình sing-box (≥ 1.12) cho máy: tun bắt mọi app, mọi thứ ra qua proxy."""
    out = {"type": "socks", "version": "5"} if p.scheme == "socks5" else {"type": "http"}
    out.update({"tag": "proxy", "server": p.host, "server_port": p.port})
    if p.username:
        out.update({"username": p.username, "password": p.password})
    return {
        "log": {"level": "warn"},
        "dns": {
            "servers": [
                # DoH qua proxy: không lộ DNS, và đi cổng 443 (nhiều proxy chặn cổng 53)
                {"type": "https", "tag": "remote", "server": "1.1.1.1", "detour": "proxy"},
                {"type": "local", "tag": "local"},      # chỉ để phân giải tên miền của chính proxy
            ],
            "final": "remote",
            "strategy": "ipv4_only",
        },
        "inbounds": [{"type": "tun", "tag": "tun-in", "address": ["172.19.0.1/30"],
                      "auto_route": True, "strict_route": True, "stack": "mixed"}],
        "outbounds": [out],
        "route": {
            "rules": [
                {"action": "sniff"},
                {"protocol": "dns", "action": "hijack-dns"},
                {"network": "udp", "action": "reject"},   # QUIC/UDP: proxy HTTP không chở được → app tự quay về TCP
            ],
            "final": "proxy",
            "auto_detect_interface": True,
            "default_domain_resolver": "local",
        },
    }


# ---------------- kiểm tra từ Mac ----------------
def _curl(url: str, proxy: Proxy | None, timeout: int) -> str:
    # đưa proxy (có mật khẩu) qua stdin (-K -) để không hiện trong danh sách tiến trình
    cfg = f'proxy = "{proxy.url("socks5h" if proxy.scheme == "socks5" else "http")}"\n' if proxy else 'noproxy = "*"\n'
    r = subprocess.run(["curl", "-sS", "-m", str(timeout), "-K", "-", url],
                       input=cfg, capture_output=True, text=True)
    if r.returncode != 0:
        raise StepError(r.stderr.strip().removeprefix("curl: ") or f"curl lỗi {r.returncode}")
    return r.stdout.strip()


def check(p: Proxy, timeout: int = 20) -> dict:
    """Thử proxy từ Mac: {"ok", "ip", "country", "org", "ms", "error"}."""
    t0 = time.time()
    try:
        try:
            info = json.loads(_curl("https://ipinfo.io/json", p, timeout))
            ip = info["ip"]
        except (ValueError, KeyError):          # ipinfo giới hạn lượt / trả trang lỗi → chỉ lấy IP
            info, ip = {}, _curl(IP_URL, p, timeout)
        return {"ok": True, "ip": ip, "country": info.get("country", ""), "org": info.get("org", ""),
                "ms": int((time.time() - t0) * 1000), "error": ""}
    except StepError as e:
        return {"ok": False, "ip": "", "country": "", "org": "", "ms": 0, "error": str(e)}


_direct: tuple[float, str] = (0.0, "")


def direct_ip() -> str:
    """IP nhà (Mac ra mạng không qua proxy), nhớ 10 phút. "" nếu không hỏi được."""
    global _direct
    if time.time() - _direct[0] > 600 or not _direct[1]:
        try:
            _direct = (time.time(), _curl(IP_URL, None, 10))
        except StepError:
            return _direct[1]
    return _direct[1]


def judge(phone_ip: str, proxy_ip: str, *home_ips: str) -> str | None:
    """IP máy thấy có ổn không: None = ổn, chuỗi = lý do không đăng. home_ips: IP ra mạng thẳng đã biết — của Mac, và
    của chính máy lúc không có VPN (máy ở hub nằm ở mạng khác Mac)."""
    if not phone_ip:
        return "Máy không ra được mạng qua proxy (proxy chết, sai user/pass, hoặc hết hạn?)"
    if phone_ip == proxy_ip:
        return None
    if phone_ip in {ip for ip in home_ips if ip}:
        return f"Máy vẫn ra mạng bằng IP nhà {phone_ip}, không qua proxy"
    return None     # IP khác cả proxy lẫn mạng nhà: proxy xoay IP theo lượt — chấp nhận


# ---------------- app sing-box trên máy ----------------
def _stop(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


class SingBox:
    """Điều khiển app sing-box trên 1 máy Android (dùng lại adb/uiautomator2 của TikTokPoster)."""

    def __init__(self, serial: str):
        self.serial = serial
        self.p = TikTokPoster(serial)
        self.d = self.p.d
        self._route: tuple[subprocess.Popen, int] | None = None     # (ssh -R, cổng Gami) khi máy ở hub

    def shell(self, cmd: str) -> str:
        return self.p.shell(cmd)

    def vpn_package(self) -> str:
        """Gói app đang giữ VPN ("" = không có VPN)."""
        out = self.shell("dumpsys connectivity | grep -o 'VPN CONNECTED extra: VPN:[A-Za-z0-9_.]*'; true")
        m = re.search(r"VPN:([\w.]+)", out)
        return m.group(1) if m else ""

    def public_ip(self, timeout: int = 15) -> str:
        """IP ra ngoài của máy (shell của adb cũng đi qua VPN như app). "" nếu không ra được mạng."""
        out = self.shell(f"curl -s -m {timeout} {IP_URL}; true").strip()
        return out if re.fullmatch(r"[0-9a-fA-F.:]{3,45}", out) else ""

    def prepare(self, port: int) -> None:
        """Cài sing-box cho hồ sơ chính nếu mới có trong Island, cho phép VPN + thông báo, mở cổng tải cấu hình."""
        # Android chỉ chạy 1 VPN: bật sing-box sẽ tắt VPN kia (vd gnirehtet — máy hỏng wifi mất mạng luôn)
        other = self.vpn_package()
        if other and other != SFA:
            raise StepError(f"Máy đang dùng VPN khác ({other}) — Android chỉ chạy 1 VPN một lúc; "
                            "tắt VPN đó (gnirehtet: bỏ máy khỏi GNIREHTET_SERIALS) hoặc bỏ proxy của máy")
        if f"package:{SFA}" not in self.shell(f"pm list packages --user 0 {SFA}; true").split():
            out = self.shell(f"cmd package install-existing --user 0 {SFA} 2>&1; true")
            if "installed for user" not in out:
                raise StepError(f"Máy chưa cài app sing-box ({SFA}) — cài sing-box từ Play hoặc GitHub rồi thử lại")
            log.info("Đã bật sing-box cho hồ sơ chính (bản có sẵn trong hồ sơ khác)")
        # không có hai quyền này thì bấm Start sẽ hiện hộp thoại hỏi
        self.shell(f"appops set --user 0 {SFA} ACTIVATE_VPN allow")
        self.shell(f"pm grant --user 0 {SFA} android.permission.POST_NOTIFICATIONS 2>/dev/null; true")
        if self.p.remote is None:
            self.p.adb("reverse", f"tcp:{port}", f"tcp:{port}")
        else:
            self._route_via_hub(port)

    @staticmethod
    def tunnel_command(ssh_host: str, hub_port: int, port: int) -> list[str]:
        # -v: ssh ghi "remote forward success" khi hub đã nghe cổng (không cần ssh thêm lần nữa để thử)
        return ["ssh", "-v", "-N", "-o", "BatchMode=yes", "-o", "ControlMaster=no", "-o", "ControlPath=none",
                "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=15", "-o", "ConnectTimeout=15",
                "-R", f"127.0.0.1:{hub_port}:127.0.0.1:{port}", ssh_host]

    def _route_via_hub(self, port: int, wait: float = 25) -> None:
        """Máy ở hub: mở `ssh -R` từ hub về cổng Gami trên Mac rồi reverse cổng của máy vào đó."""
        h = hub.hub_of(self.serial)
        if h is None or not h.ssh:
            raise StepError(f"Hub {h.name if h else ''} chưa khai báo ssh trong hubs.json — không nạp được proxy "
                            "cho máy ở hub")
        self.close_route()
        base = HUB_PORT_BASE + zlib.crc32(self.serial.encode()) % 100
        for hub_port in (base, base + 100, base + 200):          # cổng đang bận trên hub thì thử cổng khác
            log_path = Path(tempfile.gettempdir()) / f"gami-singbox-tunnel-{hub_port}.log"
            with open(log_path, "w") as out:
                proc = subprocess.Popen(self.tunnel_command(h.ssh, hub_port, port), stdin=subprocess.DEVNULL,
                                        stdout=out, stderr=subprocess.STDOUT)
            end = time.time() + wait
            while True:
                text = log_path.read_text(errors="replace")
                if "remote forward success" in text:
                    break
                if proc.poll() is not None or time.time() > end:
                    _stop(proc)
                    if "forwarding failed" in text:
                        break
                    err = [x for x in text.splitlines() if x.strip() and not x.startswith("debug")]
                    raise StepError(f"Không mở được đường hầm tải cấu hình proxy tới hub {h.name}: "
                                    f"{(err or ['quá thời gian'])[-1].strip()}")
                time.sleep(0.3)
            if proc.poll() is not None:
                continue
            self._route = (proc, port)
            try:
                self.p.remote.reverse(f"tcp:{port}", f"tcp:{hub_port}")
            except (adbutils.AdbError, OSError) as e:
                self.close_route()
                raise StepError(f"adb reverse qua hub {h.name} lỗi: {e}")
            log.info("Mở đường hầm tải cấu hình sing-box qua hub %s (cổng %s)", h.name, hub_port)
            return
        raise StepError(f"Hub {h.name}: các cổng {base}, {base + 100}, {base + 200} đều đang bận")

    def close_route(self) -> None:
        """Đóng đường hầm của máy ở hub (máy cắm Mac: không có gì để đóng)."""
        if self._route is None:
            return
        proc, port = self._route
        self._route = None
        try:
            self.p.remote.reverse_remove(f"tcp:{port}")
        except (adbutils.AdbError, OSError):
            pass
        _stop(proc)

    def _wait_any(self, conds: list[dict], timeout: float) -> dict | None:
        end = time.time() + timeout
        while time.time() < end:
            for c in conds:
                if self.d(**c).exists:
                    return c
            time.sleep(0.4)
        return None

    def open(self) -> None:
        """Mở sing-box về màn Dashboard."""
        self.d.screen_on()
        self.shell(f"am start -n {SFA_ACTIVITY}")
        for _ in range(4):
            hit = self._wait_any([{"text": "No, thanks"}, {"description": "Start"}, {"description": "Stop"},
                                  {"description": "Back"}, {"text": "Dashboard"}], 10)
            if hit is None:
                raise StepError("Không mở được app sing-box")
            if hit.get("text") == "No, thanks":            # lần đầu: hỏi bật tự kiểm tra cập nhật
                self.d(text="No, thanks").click()
            elif hit.get("description") == "Back":         # đang ở màn sửa hồ sơ
                self.d(description="Back").click()
            elif hit.get("text") == "Dashboard" and not self.d(text="Profiles").exists:
                self.d(text="Dashboard").click()           # đang ở tab Logs/Settings
            else:
                return
            time.sleep(1)
        raise StepError("Không về được màn Dashboard của sing-box")

    def running(self) -> bool:
        return self.d(description="Stop").exists

    def select_profile(self) -> bool:
        """Chọn hồ sơ "Gami" nếu đã có. False = chưa có hồ sơ (cần nhập)."""
        if self.d(text=PROFILE).exists:
            return True
        if not self.d(description="Expand").exists:        # chưa có hồ sơ nào
            return False
        self.d(description="Expand").click()
        time.sleep(1.2)
        row = self.d(text=PROFILE)
        if not row.exists:
            self.d.press("back")                           # đóng bảng chọn
            time.sleep(0.8)
            return False
        row.click()
        time.sleep(1.5)
        if self.d(description="Expand").exists and self.d(text=PROFILE).exists:
            return True
        raise StepError('Không chọn được hồ sơ "Gami" trong sing-box')

    def import_profile(self, url: str) -> None:
        link = f"sing-box://import-remote-profile?url={quote(url, safe='')}#{PROFILE}"
        self.shell(f"am start -a android.intent.action.VIEW -d {shlex.quote(link)} {SFA}")
        if not self.d(text="Import remote profile").wait(timeout=10):
            raise StepError("sing-box không hiện hộp thoại nhập hồ sơ")
        self.d(text="OK").click()
        if not self.d(text="Create").wait(timeout=10):
            raise StepError("sing-box không mở màn tạo hồ sơ")
        self.d(text="Create").click()
        # tạo xong sing-box tải cấu hình rồi mở màn sửa hồ sơ
        if self._wait_any([{"text": "Edit Profile"}], 20) is None:
            raise StepError("sing-box không tạo được hồ sơ (không tải được cấu hình từ Gami?)")
        self.d(description="Back").click()
        time.sleep(1)
        log.info('Đã nhập hồ sơ "%s" vào sing-box', PROFILE)

    def update_profile(self) -> None:
        btn = self.d(description="Update profile")
        if not btn.exists:
            raise StepError('Không thấy nút "Update profile" trong sing-box')
        btn.click()
        time.sleep(2)

    def stop(self) -> None:
        if self.running():
            self.d(description="Stop").click()
            if not self.d(description="Start").wait(timeout=15):
                raise StepError("sing-box không dừng được")

    def start(self) -> None:
        self.d(description="Start").click()
        if self._wait_any([{"description": "Stop"}], 20) is None:
            self.p.check_permission_dialog()
            raise StepError("sing-box không bật được VPN")

    def restart(self) -> None:
        self.stop()
        self.start()
        end = time.time() + 15
        while self.vpn_package() != SFA:
            if time.time() > end:
                raise StepError(f"VPN trên máy vẫn là {self.vpn_package() or 'không có'} sau khi bật sing-box")
            time.sleep(1)
