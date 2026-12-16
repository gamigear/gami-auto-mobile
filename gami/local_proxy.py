"""Proxy HTTP cục bộ (127.0.0.1, không mật khẩu) chuyển tiếp tới proxy của kênh (HTTP có Basic auth, hoặc SOCKS5
có user/pass). Chrome không nhận user:pass trong --proxy-server, nên Chrome của kênh web (gami/web_post.py) trỏ vào
proxy cục bộ này; mật khẩu chỉ nằm trong bộ nhớ Gami, không nằm trong dòng lệnh Chrome.

- CONNECT host:port (HTTPS, mọi trang đăng bài): mở đường hầm qua proxy của kênh, tên miền phân giải ở phía proxy.
- Request http:// thường: mở đường hầm tới host:80 rồi gửi request dạng origin-form, `Connection: close`.
- Proxy của kênh lỗi → trả 502 cho Chrome (trang không tải) chứ không ra mạng bằng IP nhà.
"""

from __future__ import annotations

import base64
import ipaddress
import logging
import socket
import struct
import threading
from urllib.parse import urlsplit

from .proxy import Proxy

log = logging.getLogger("gami.proxy")

CONNECT_TIMEOUT = 20
IDLE_TIMEOUT = 300
BUF = 64 * 1024


class UpstreamError(OSError):
    pass


def _read_head(sock: socket.socket, limit: int = 64 * 1024) -> tuple[bytes, bytes]:
    """Đọc tới hết phần đầu HTTP (\\r\\n\\r\\n) → (đầu, phần thừa đã đọc)."""
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(BUF)
        if not chunk:
            raise UpstreamError("kết nối đóng trước khi hết phần đầu HTTP")
        data += chunk
        if len(data) > limit:
            raise UpstreamError("phần đầu HTTP quá dài")
    head, _, rest = data.partition(b"\r\n\r\n")
    return head, rest


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    out = b""
    while len(out) < n:
        chunk = sock.recv(n - len(out))
        if not chunk:
            raise UpstreamError("proxy SOCKS5 đóng kết nối")
        out += chunk
    return out


def open_tunnel(up: Proxy, host: str, port: int) -> socket.socket:
    """Socket đã nối tới host:port qua proxy `up`."""
    s = socket.create_connection((up.host, up.port), timeout=CONNECT_TIMEOUT)
    try:
        if up.scheme == "http":
            req = f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n"
            if up.username:
                cred = base64.b64encode(f"{up.username}:{up.password}".encode()).decode()
                req += f"Proxy-Authorization: Basic {cred}\r\n"
            s.sendall((req + "\r\n").encode())
            head, rest = _read_head(s)
            status = head.split(b"\r\n", 1)[0].decode("latin-1")
            parts = status.split()
            if len(parts) < 2 or parts[1] != "200":
                raise UpstreamError(f"proxy trả {status!r}")
            if rest:
                raise UpstreamError("proxy gửi dữ liệu thừa sau CONNECT")
        else:
            methods = b"\x00\x02" if up.username else b"\x00"
            s.sendall(b"\x05" + bytes([len(methods)]) + methods)
            ver, method = _recv_exact(s, 2)
            if ver != 5 or method == 0xFF:
                raise UpstreamError("proxy SOCKS5 không nhận cách đăng nhập")
            if method == 2:
                u, p = up.username.encode(), up.password.encode()
                s.sendall(b"\x01" + bytes([len(u)]) + u + bytes([len(p)]) + p)
                if _recv_exact(s, 2)[1] != 0:
                    raise UpstreamError("proxy SOCKS5 từ chối user/pass")
            try:
                ip = ipaddress.ip_address(host)
                addr = (b"\x01" if ip.version == 4 else b"\x04") + ip.packed
            except ValueError:
                name = host.encode("idna")
                addr = b"\x03" + bytes([len(name)]) + name
            s.sendall(b"\x05\x01\x00" + addr + struct.pack(">H", port))
            ver, rep, _, atyp = _recv_exact(s, 4)
            if rep != 0:
                raise UpstreamError(f"proxy SOCKS5 không nối được {host}:{port} (mã {rep})")
            _recv_exact(s, {1: 4, 4: 16}.get(atyp) or _recv_exact(s, 1)[0])
            _recv_exact(s, 2)
        s.settimeout(IDLE_TIMEOUT)
        return s
    except BaseException:
        s.close()
        raise


def _pipe(a: socket.socket, b: socket.socket) -> None:
    def one(src, dst):
        try:
            while chunk := src.recv(BUF):
                dst.sendall(chunk)
        except OSError:
            pass
        finally:
            for s, how in ((dst, socket.SHUT_WR), (src, socket.SHUT_RD)):
                try:
                    s.shutdown(how)
                except OSError:
                    pass

    t = threading.Thread(target=one, args=(b, a), daemon=True)
    t.start()
    one(a, b)
    t.join(IDLE_TIMEOUT)


class LocalProxy:
    """with LocalProxy(proxy) as lp: Chrome dùng --proxy-server=lp.url"""

    def __init__(self, upstream: Proxy):
        self.up = upstream
        self.sock: socket.socket | None = None
        self.port = 0
        self._stop = threading.Event()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def __enter__(self) -> "LocalProxy":
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(64)
        self.sock.settimeout(0.5)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._serve, name=f"local-proxy-{self.port}", daemon=True).start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        if self.sock:
            self.sock.close()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                c, _ = self.sock.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            threading.Thread(target=self._handle, args=(c,), daemon=True).start()

    def _handle(self, c: socket.socket) -> None:
        up = None
        try:
            c.settimeout(CONNECT_TIMEOUT)
            head, rest = _read_head(c)
            lines = head.decode("latin-1").split("\r\n")
            method, target, version = (lines[0].split(" ") + ["", ""])[:3]
            if method.upper() == "CONNECT":
                host, _, port = target.rpartition(":")
                up = open_tunnel(self.up, host.strip("[]"), int(port or 443))
                c.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                if rest:
                    up.sendall(rest)
            else:
                u = urlsplit(target)
                if u.scheme != "http" or not u.hostname:
                    c.sendall(b"HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n")
                    return
                up = open_tunnel(self.up, u.hostname, u.port or 80)
                path = (u.path or "/") + (f"?{u.query}" if u.query else "")
                keep = [ln for ln in lines[1:] if ln and not ln.lower().startswith(("proxy-", "connection:"))]
                up.sendall(("\r\n".join([f"{method} {path} {version}", *keep, "Connection: close"]) + "\r\n\r\n")
                           .encode("latin-1") + rest)
            c.settimeout(IDLE_TIMEOUT)
            _pipe(c, up)
        except (OSError, ValueError) as e:
            log.debug("Proxy cục bộ: %s", e)
            try:
                c.sendall(b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n")
            except OSError:
                pass
        finally:
            for s in (c, up):
                if s is not None:
                    try:
                        s.close()
                    except OSError:
                        pass
