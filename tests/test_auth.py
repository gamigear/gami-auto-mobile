"""Đăng nhập khi mở Gami ra ngoài (gami/app/auth.py): trên Mac vào thẳng, qua Cloudflare phải có phiên."""

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from gami.app import auth

CF = [(b"host", b"gami.example.com"), (b"cf-connecting-ip", b"203.0.113.9"), (b"x-forwarded-proto", b"https")]
LOCAL = [(b"host", b"127.0.0.1:8700")]


async def _inner(scope, receive, send):
    await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/plain")]})
    await send({"type": "http.response.body", "body": b"app"})


def call(path="/", method="GET", headers=(), body=b"", client=("127.0.0.1", 5000), query=b""):
    scope = {"type": "http", "method": method, "path": path, "query_string": query, "headers": list(headers),
             "client": client, "scheme": "http"}
    out = []

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(msg):
        out.append(msg)

    asyncio.run(auth.AuthMiddleware(_inner)(scope, receive, send))
    start = out[0]
    hdr = {k.decode(): v.decode() for k, v in start["headers"]}
    return start["status"], hdr, b"".join(m.get("body", b"") for m in out[1:])


class AuthTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        p = mock.patch.object(auth, "AUTH_FILE", Path(self.tmp.name) / "auth.json")
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)
        auth._cache = (-1.0, None)
        auth._fails.clear()

    def login(self, user="gami", pw="mat-khau-dai-1", ip=b"203.0.113.9"):
        headers = [(b"host", b"gami.example.com"), (b"cf-connecting-ip", ip), (b"x-forwarded-proto", b"https"),
                   (b"content-type", b"application/x-www-form-urlencoded")]
        body = f"user={user}&password={pw}&next=/%23/new".encode()
        return call("/login", "POST", headers, body, client=(ip.decode(), 1))

    def test_local_passes_without_password(self):
        self.assertEqual(call(headers=LOCAL)[0], 200)
        self.assertEqual(call("/api/state", headers=[(b"host", b"localhost:8700")])[0], 200)
        self.assertEqual(call(headers=[(b"host", b"[::1]:8700")], client=("::1", 1))[0], 200)

    def test_remote_refused_until_password_set(self):
        self.assertEqual(call(headers=CF, client=("203.0.113.9", 1))[0], 503)
        self.assertEqual(call("/login", headers=CF, client=("203.0.113.9", 1))[0], 503)

    def test_proxy_headers_or_foreign_host_never_count_as_local(self):
        auth.set_password("gami", "mat-khau-dai-1")
        self.assertEqual(call("/api/state", headers=LOCAL + [(b"cf-ray", b"x")])[0], 401)
        self.assertEqual(call("/api/state", headers=LOCAL + [(b"x-forwarded-for", b"1.2.3.4")])[0], 401)
        self.assertEqual(call("/api/state", headers=[(b"host", b"gami.example.com")])[0], 401)
        self.assertEqual(call("/api/state", headers=LOCAL, client=("100.64.0.5", 1))[0], 401)

    def test_page_redirects_to_login_and_api_gets_401(self):
        auth.set_password("gami", "mat-khau-dai-1")
        st, hdr, _ = call("/media/a.mp4", headers=CF, client=("203.0.113.9", 1), query=b"x=1")
        self.assertEqual(st, 303)
        self.assertEqual(hdr["location"], "/login?next=/media/a.mp4%3Fx%3D1")
        st, _, body = call("/api/posts", "POST", headers=CF)
        self.assertEqual(st, 401)
        self.assertIn("đăng nhập".encode(), body)
        st, _, body = call("/login", headers=CF)
        self.assertEqual(st, 200)
        self.assertIn(b'type="password"', body)

    def test_login_sets_cookie_and_opens_app(self):
        auth.set_password("gami", "mat-khau-dai-1")
        st, hdr, _ = self.login(user="GAMI")
        self.assertEqual(st, 303)
        self.assertEqual(hdr["location"], "/#/new")
        cookie = hdr["set-cookie"]
        for flag in ("HttpOnly", "SameSite=Lax", "Secure", "Path=/"):
            self.assertIn(flag, cookie)
        value = cookie.split(";")[0]
        self.assertEqual(call("/api/state", headers=CF + [(b"cookie", value.encode())])[0], 200)
        # đổi mật khẩu → khoá ký mới → phiên cũ hết hiệu lực
        auth.set_password("gami", "mat-khau-moi-22")
        self.assertEqual(call("/api/state", headers=CF + [(b"cookie", value.encode())])[0], 401)

    def test_wrong_password_and_lockout(self):
        auth.set_password("gami", "mat-khau-dai-1")
        for _ in range(auth.MAX_FAILS):
            self.assertEqual(self.login(pw="sai-roi-nhe")[0], 401)
        self.assertEqual(self.login()[0], 429)          # đúng mật khẩu cũng phải chờ
        self.assertEqual(self.login(ip=b"198.51.100.7")[0], 303)   # IP khác không bị khoá

    def test_session_tamper_and_expiry(self):
        auth.set_password("gami", "mat-khau-dai-1")
        good = auth.make_session()
        self.assertTrue(auth.valid_session(good))
        user, exp, sig = good.split("|")
        self.assertFalse(auth.valid_session(f"{user}|{int(exp) + 999}|{sig}"))
        self.assertFalse(auth.valid_session(f"admin|{exp}|{sig}"))
        self.assertFalse(auth.valid_session(good, now=int(exp) + 1))
        self.assertFalse(auth.valid_session(""))

    def test_open_redirect_blocked(self):
        for bad in ("//evil.com", "https://evil.com", "/\\evil.com", "evil"):
            self.assertEqual(auth.safe_next(bad), "/")
        self.assertEqual(auth.safe_next("/#/posts"), "/#/posts")

    def test_password_rules_and_file_mode(self):
        with self.assertRaises(ValueError):
            auth.set_password("gami", "ngan")
        with self.assertRaises(ValueError):
            auth.set_password("ga mi;x", "mat-khau-dai-1")
        auth.set_password("gami", "mat-khau-dai-1")
        self.assertEqual(auth.AUTH_FILE.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("mat-khau-dai-1", auth.AUTH_FILE.read_text())

    def test_corrupt_file_fails_closed(self):
        auth.AUTH_FILE.write_text("{not json")
        self.assertEqual(call(headers=CF, client=("203.0.113.9", 1))[0], 503)


if __name__ == "__main__":
    unittest.main()
