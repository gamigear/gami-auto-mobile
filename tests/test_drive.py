"""Kiểm thử video Google Drive: đọc link, chọn nơi tải (hub hay Mac), tải + kiểm tra file, script chạy trên hub,
tạo bài từ Drive, worker thử lại khi tải lỗi.

Chạy: .venv/bin/python -m unittest discover -s tests -t . -v
Không gọi Google, không SSH, không đụng máy thật: Drive là máy chủ HTTP cục bộ, ssh/adb là script giả.
"""

import contextlib
import hashlib
import http.server
import io
import json
import os
import shutil
import socket
import stat
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("GAMI_DATA_DIR", tempfile.mkdtemp(prefix="gami-test-"))
os.environ.setdefault("GAMI_NO_WORKER", "1")

from fastapi import HTTPException  # noqa: E402

from gami import drive, drive_fetch, hub  # noqa: E402
from gami.app import db, server  # noqa: E402
from gami.app import worker as worker_mod  # noqa: E402
from gami.tiktok import DEVICE_DIR  # noqa: E402

FID = "1AbCdEfGhIjKlMnOpQrStUvWxYz012345"     # mã file giả, đúng dạng mã Drive
FID2 = "1ZyXwVuTsRqPoNmLkJiHgFeDcBa987654"
FOLDER = "1FoLdErIdFoLdErIdFoLdErId_-0"


class ParseLinkTest(unittest.TestCase):
    def ref(self, text):
        r = drive.parse_link(text)
        return (r.id, r.kind, r.resource_key) if r else None

    def test_file_links(self):
        for link in (f"https://drive.google.com/file/d/{FID}/view?usp=sharing",
                     f"https://drive.google.com/file/d/{FID}/view?usp=drive_link",
                     f"https://drive.google.com/file/u/1/d/{FID}/view",
                     f"https://drive.google.com/open?id={FID}",
                     f"https://drive.google.com/uc?id={FID}&export=download",
                     f"https://drive.usercontent.google.com/download?id={FID}&export=download",
                     f"drive.google.com/file/d/{FID}/view",
                     f"<https://drive.google.com/file/d/{FID}/view>",
                     FID, f"gdrive:{FID}"):
            self.assertEqual(self.ref(link), (FID, "file", ""), link)

    def test_folder_links_and_resource_key(self):
        for link in (f"https://drive.google.com/drive/folders/{FOLDER}?usp=sharing",
                     f"https://drive.google.com/drive/u/0/folders/{FOLDER}",
                     f"https://drive.google.com/folderview?id={FOLDER}"):
            self.assertEqual(self.ref(link), (FOLDER, "folder", ""), link)
        self.assertEqual(self.ref(f"https://drive.google.com/file/d/{FID}/view?resourcekey=0-abcDEF"),
                         (FID, "file", "0-abcDEF"))

    def test_folder_for_account(self):
        ref = drive.parse_folder(f"https://drive.google.com/drive/u/0/folders/{FOLDER}?usp=sharing")
        self.assertEqual(drive.folder_link(ref), f"https://drive.google.com/drive/folders/{FOLDER}")
        self.assertEqual(drive.parse_folder(f" {FOLDER} "), drive.DriveRef(FOLDER, "folder"))   # mã trần = thư mục
        rk = drive.parse_folder(f"https://drive.google.com/drive/folders/{FOLDER}?resourcekey=0-ab")
        self.assertEqual(drive.parse_link(drive.folder_link(rk)), rk)
        for bad in (f"https://drive.google.com/file/d/{FID}/view", "https://example.com/x", "rác"):
            self.assertIsNone(drive.parse_folder(bad), bad)

    def test_rejects_non_drive(self):
        for link in (f"https://docs.google.com/document/d/{FID}/edit",
                     f"https://docs.google.com/spreadsheets/d/{FID}/edit",
                     f"https://example.com/file/d/{FID}/view",
                     "https://www.youtube.com/watch?v=abc", "https://drive.google.com/drive/my-drive",
                     "abc123", ""):
            self.assertIsNone(drive.parse_link(link), link)

    def test_parse_links_many_dedup_and_bad(self):
        text = (f"video 1: https://drive.google.com/file/d/{FID}/view?usp=sharing, video 2: "
                f"(https://drive.google.com/open?id={FID2})\n"
                f"https://drive.google.com/file/d/{FID}/view\n"     # trùng
                f"\n{FID2}, {FID}\n"
                f"https://drive.google.com/drive/folders/{FOLDER}\n"
                "xem giúp mình\n"
                "https://www.tiktok.com/@a/video/1\n")
        refs, bad = drive.parse_links(text)
        self.assertEqual([(r.id, r.kind) for r in refs], [(FID, "file"), (FID2, "file"), (FOLDER, "folder")])
        self.assertEqual(bad, ["xem giúp mình", "https://www.tiktok.com/@a/video/1"])

    def test_video_path_helpers(self):
        self.assertTrue(drive.is_drive(f"gdrive:{FID}"))
        self.assertFalse(drive.is_drive("/data/media/a.mp4"))
        self.assertFalse(drive.is_drive(None))
        self.assertEqual(drive.drive_id(f"gdrive:{FID}"), FID)
        self.assertFalse(drive.valid_id("../../etc/passwd"))


class ServiceAccountTest(unittest.TestCase):
    """access_token: không có khoá -> None (chế độ công khai); có khoá -> token, nhớ tạm tới gần hết hạn."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gami-sa-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.key = self.tmp / "sa.json"
        env = mock.patch.dict(os.environ, {"GAMI_DRIVE_SA_FILE": str(self.key)})
        env.start()
        self.addCleanup(env.stop)
        drive._token.update(value="", exp=0.0, key=None)
        self.refreshes = 0

    def fake_google(self, fail=False):
        """google-auth giả (không cần cài thư viện, không gọi mạng)."""
        from datetime import datetime, timedelta, timezone

        test = self

        class Creds:
            token, expiry = None, None

            @classmethod
            def from_service_account_file(cls, path, scopes):
                test.assertEqual((path, scopes), (str(test.key), drive.SCOPES))
                return cls()

            def refresh(self, request):
                if fail:
                    raise RuntimeError("invalid_grant: Invalid JWT Signature.")
                test.refreshes += 1
                self.token = f"tok{test.refreshes}"
                # google-auth: giờ UTC không kèm múi giờ
                self.expiry = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=1)

        sa = SimpleNamespace(Credentials=Creds)
        req = SimpleNamespace(Request=lambda: None)
        return mock.patch.dict(sys.modules, {"google": SimpleNamespace(), "google.oauth2": SimpleNamespace(
            service_account=sa), "google.oauth2.service_account": sa, "google.auth": SimpleNamespace(),
            "google.auth.transport": SimpleNamespace(), "google.auth.transport.requests": req})

    def test_public_mode_without_key(self):
        self.assertIsNone(drive.access_token())
        self.assertEqual(drive.status()["mode"], "public")

    def test_token_cached_until_near_expiry(self):
        self.key.write_text(json.dumps({"client_email": "gami@proj.iam.gserviceaccount.com"}))
        with self.fake_google():
            self.assertEqual((drive.access_token(), drive.access_token()), ("tok1", "tok1"))
            st = drive.status()
            drive._token["exp"] = drive.time.time() + 200      # còn < 5 phút -> lấy token mới
            self.assertEqual(drive.access_token(), "tok2")
        self.assertEqual((st["mode"], st["account"]), ("service_account", "gami@proj.iam.gserviceaccount.com"))

    def test_bad_key_is_drive_error(self):
        self.key.write_text("{}")
        with self.fake_google(fail=True), self.assertRaises(drive.DriveError) as cm:
            drive.access_token()
        self.assertIn("invalid_grant", str(cm.exception))


class StagedRouteTest(unittest.TestCase):
    """drive.staged chọn nơi tải: hub tải + đẩy vào máy, hoặc Mac tải về thư mục tạm."""

    META = {"id": FID, "name": "clip.mov", "ext": ".mov", "size": 5, "access": "public"}

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gami-drive-tmp-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        for p in (mock.patch.object(drive, "tmp_dir", return_value=self.tmp),
                  mock.patch.object(drive, "download", side_effect=self.fake_download)):
            self.mocks = getattr(self, "mocks", []) + [p.start()]
            self.addCleanup(p.stop)
        self.downloads = []

    def fake_download(self, meta, dest):
        self.downloads.append(dest)
        dest.write_bytes(b"video")

    def hub_of(self, h):
        return mock.patch.object(drive.hub, "hub_of", return_value=h)

    def test_local_file_unchanged(self):
        with self.hub_of(None) as hub_of, drive.staged("/data/media/a.mp4", {}, "S1") as (video, on_device):
            self.assertEqual((video, on_device), (Path("/data/media/a.mp4"), ""))
        hub_of.assert_not_called()
        self.assertEqual(self.downloads, [])

    def test_device_on_mac_downloads_to_tmp_and_cleans_up(self):
        with self.hub_of(None), drive.staged(f"gdrive:{FID}", self.META, "S1") as (video, on_device):
            self.assertEqual(on_device, "")
            self.assertEqual(video.parent, self.tmp)
            self.assertTrue(video.name.startswith("gami_") and video.name.endswith(".mov"))
            self.assertEqual(video.read_bytes(), b"video")
        self.assertFalse(video.exists())

    def test_tmp_removed_when_posting_fails(self):
        with self.assertRaises(RuntimeError), self.hub_of(None), \
                drive.staged(f"gdrive:{FID}", self.META, "S1") as (video, _):
            raise RuntimeError("poster lỗi")
        self.assertFalse(video.exists())

    def test_hub_device_fetched_on_hub(self):
        h = hub.Hub("hub1", "127.0.0.1:15037", "127.0.0.1:27016", "hub1")
        with self.hub_of(h), mock.patch.object(drive, "fetch_on_hub") as fetch:
            with drive.staged(f"gdrive:{FID}", self.META, "R58N", ios=False) as (video, on_device):
                self.assertEqual(on_device, f"{DEVICE_DIR}/{video.name}")
            with drive.staged(f"gdrive:{FID}", self.META, "UDID1", ios=True) as (video2, on_device2):
                self.assertEqual(on_device2, video2.name)
        self.assertEqual(self.downloads, [])        # Mac không tải byte nào
        (h1, serial, meta, name, ios), _ = fetch.call_args_list[0]
        self.assertEqual((h1, serial, meta["id"], name, ios), (h, "R58N", FID, video.name, False))
        self.assertTrue(fetch.call_args_list[1].args[4])

    def test_hub_without_ssh_or_unreachable_falls_back_to_mac(self):
        no_ssh = hub.Hub("hub1", "127.0.0.1:15037", "", "")
        no_files = hub.Hub("hub2", "127.0.0.1:25037", "", "hub2", files=False)     # hub macOS: ssh chỉ để Điều khiển
        for h0 in (no_ssh, no_files):
            with self.hub_of(h0), mock.patch.object(drive, "fetch_on_hub") as fetch, \
                    drive.staged(f"gdrive:{FID}", self.META, "R58N") as (video, on_device):
                self.assertEqual((video.parent, on_device), (self.tmp, ""))
            fetch.assert_not_called()
        h = hub.Hub("hub1", "127.0.0.1:15037", "", "hub1")
        with self.hub_of(h), mock.patch.object(drive, "fetch_on_hub", side_effect=drive.HubFallback("ssh lỗi")), \
                drive.staged(f"gdrive:{FID}", self.META, "R58N") as (video, on_device):
            self.assertEqual((video.parent, on_device), (self.tmp, ""))
        self.assertEqual(len(self.downloads), 3)

    def test_hub_download_error_is_not_retried_on_mac(self):
        h = hub.Hub("hub1", "127.0.0.1:15037", "", "hub1")
        with self.hub_of(h), mock.patch.object(drive, "fetch_on_hub", side_effect=drive.DriveError("HTTP 404")):
            with self.assertRaises(drive.DriveError), drive.staged(f"gdrive:{FID}", self.META, "R58N"):
                self.fail("không được chạy bài khi chưa có video")
        self.assertEqual(self.downloads, [])


class _Files(http.server.BaseHTTPRequestHandler):
    """Drive giả: /video trả file, /html trả trang web, /missing trả 404. Ghi lại header nhận được."""
    body = b"x" * 3_000_000
    seen: list = []

    def do_GET(self):
        self.seen.append(dict(self.headers))
        if self.path == "/missing":
            self.send_error(404)
            return
        html = self.path == "/html"
        data = b"<html>Sign in</html>" if html else self.body
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8" if html else "video/mp4")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


class FakeDrive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Files)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        cls.md5 = hashlib.md5(_Files.body).hexdigest()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gami-drive-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        _Files.seen.clear()


class DownloadTest(FakeDrive):
    def test_ok_checks_size_and_md5(self):
        dest = self.tmp / "v.mp4"
        progress = []
        n, digest = drive_fetch.download(f"{self.base}/video", {"Authorization": "Bearer t"}, dest,
                                         len(_Files.body), self.md5, on_progress=lambda d, t: progress.append((d, t)))
        self.assertEqual((n, digest, dest.stat().st_size), (len(_Files.body), self.md5, len(_Files.body)))
        self.assertEqual(progress[-1], (n, n))
        self.assertEqual(_Files.seen[0]["Authorization"], "Bearer t")
        self.assertEqual(list(self.tmp.iterdir()), [dest])      # không sót file .part

    def test_rejects_wrong_size_md5_html_and_404(self):
        cases = [("/video", len(_Files.body) + 1, "", "size"), ("/video", None, "0" * 32, "md5"),
                 ("/html", None, "", "html"), ("/missing", None, "", "http")]
        for path, size, md5, code in cases:
            with self.subTest(code=code), self.assertRaises(drive_fetch.FetchError) as cm:
                drive_fetch.download(f"{self.base}{path}", {}, self.tmp / "v.mp4", size, md5)
            self.assertEqual(cm.exception.code, code)
            self.assertEqual(list(self.tmp.iterdir()), [])
        self.assertIn("HTTP 404", str(cm.exception))

    def test_unreachable(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        with self.assertRaises(drive_fetch.FetchError) as cm:
            drive_fetch.download(f"http://127.0.0.1:{port}/video", {}, self.tmp / "v.mp4")
        self.assertEqual(cm.exception.code, "net")

    def test_mac_download_wraps_errors_as_drive_error(self):
        with mock.patch.object(drive, "source", return_value=(f"{self.base}/html", {})), \
                self.assertRaises(drive.DriveError) as cm:
            drive.download({"id": FID, "name": "a.mp4"}, self.tmp / "v.mp4")
        self.assertIn("trang web", str(cm.exception))


def _script(path: Path, body: str) -> None:
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


class HubScriptTest(FakeDrive):
    """drive_fetch.main (chạy trên hub) và drive.fetch_on_hub (Mac gửi script qua ssh), với ssh/adb giả."""

    def setUp(self):
        super().setUp()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.device = self.tmp / "device"       # "bộ nhớ" của điện thoại giả
        self.device.mkdir()
        self.log = self.tmp / "calls.log"
        # adb giả: ghi lại lệnh; "push <local> <remote>" chép file vào self.device
        _script(self.bin / "adb", f'echo "adb $*" >> "{self.log}"\n'
                f'if [ "$3" = push ]; then cp "$4" "{self.device}/$(basename "$5")"; fi\n')
        self.adb_server = socket.socket()       # adb server của hub (chỉ cần cổng đang nghe)
        self.adb_server.bind(("127.0.0.1", 0))
        self.adb_server.listen()
        self.addCleanup(self.adb_server.close)
        self.adb_port = self.adb_server.getsockname()[1]
        env = mock.patch.dict(os.environ, {"PATH": f"{self.bin}:{os.environ['PATH']}", "HOME": str(self.tmp)})
        env.start()
        self.addCleanup(env.stop)
        cache = mock.patch.object(drive_fetch, "CACHE", self.tmp / "cache")
        cache.start()
        self.addCleanup(cache.stop)

    def params(self, **kw):
        return {"url": f"{self.base}/video", "headers": {}, "size": len(_Files.body), "md5": self.md5,
                "name": "gami_1.mp4", "kind": "android", "serial": "R58N", "device_dir": DEVICE_DIR,
                "adb_port": self.adb_port, "pmd3": "", "docs_app": "com.example.docs", **kw}

    def main(self, **kw):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = drive_fetch.main(json.dumps(self.params(**kw)))
        return rc, [json.loads(line) for line in out.getvalue().splitlines()]

    def test_android_push(self):
        rc, lines = self.main()
        self.assertEqual(rc, 0)
        self.assertEqual(lines[-1], {"ok": True, "bytes": len(_Files.body), "md5": self.md5})
        self.assertEqual((self.device / "gami_1.mp4").read_bytes(), _Files.body)
        calls = self.log.read_text().splitlines()
        self.assertEqual(calls[0], f"adb -s R58N shell mkdir -p {DEVICE_DIR}")
        self.assertTrue(calls[1].startswith("adb -s R58N push ") and calls[1].endswith(f"{DEVICE_DIR}/gami_1.mp4"))
        self.assertEqual(list((self.tmp / "cache").iterdir()), [])     # hub không giữ lại video

    def test_no_adb_server_or_pmd3(self):
        self.adb_server.close()
        rc, lines = self.main()
        self.assertEqual((rc, lines[-1]["code"]), (1, "no_adb"))
        self.assertEqual(_Files.seen, [])       # chưa tải gì
        with mock.patch.object(drive_fetch, "_find_pmd3", return_value=""):
            rc, lines = self.main(kind="ios")
        self.assertEqual(lines[-1]["code"], "no_pmd3")

    def test_bad_download_reported(self):
        rc, lines = self.main(url=f"{self.base}/html")
        self.assertEqual((rc, lines[-1]["ok"], lines[-1]["code"]), (1, False, "html"))
        self.assertFalse(self.log.exists())     # không đẩy gì vào máy

    def test_ios_push(self):
        pmd3 = self.bin / "pymobiledevice3"
        _script(pmd3, f'echo "pmd3 $*" >> "{self.log}"\ncp "$5" "{self.device}/$(basename "$6")"\n')
        rc, lines = self.main(kind="ios", serial="UDID1", pmd3=str(pmd3))
        self.assertEqual(rc, 0, lines)
        self.assertIn("pmd3 apps push --documents com.example.docs ", self.log.read_text())
        self.assertIn("/Documents/gami_1.mp4 --udid UDID1", self.log.read_text())
        self.assertTrue((self.device / "gami_1.mp4").exists())

    def fake_ssh(self, body):
        _script(self.bin / "ssh", f'echo "ssh $*" >> "{self.log}"\n{body}')

    def test_fetch_on_hub_end_to_end(self):
        # ssh giả chạy "python3 -" ngay trên máy này, HOME tạm làm nơi hub lưu tạm
        self.fake_ssh(f'exec "{sys.executable}" -\n')
        meta = {"id": FID, "name": "clip.mp4", "size": len(_Files.body), "md5": self.md5}
        h = hub.Hub("hub1", "", "", "hub1-ssh")
        src = (f"{self.base}/video", {"Authorization": "Bearer SECRET"})
        with mock.patch.object(drive, "source", return_value=src), mock.patch.object(drive, "HUB_ADB_PORT", self.adb_port):
            drive.fetch_on_hub(h, "R58N", meta, "gami_2.mp4", ios=False)
        self.assertEqual((self.device / "gami_2.mp4").read_bytes(), _Files.body)
        self.assertEqual(_Files.seen[0]["Authorization"], "Bearer SECRET")
        calls = self.log.read_text()
        self.assertIn("hub1-ssh python3 -", calls)
        self.assertNotIn("SECRET", calls)      # token đi qua stdin, không lên dòng lệnh
        self.assertEqual(list((self.tmp / ".cache" / "gami-drive").iterdir()), [])

    def test_fetch_on_hub_errors(self):
        meta = {"id": FID, "name": "clip.mp4", "size": 1}
        h = hub.Hub("hub1", "", "", "hub1")
        with mock.patch.object(drive, "source", return_value=(f"{self.base}/missing", {})), \
                mock.patch.object(drive, "HUB_ADB_PORT", self.adb_port):
            self.fake_ssh('echo "ssh: connect to host hub1: No route to host" >&2\nexit 255\n')
            with self.assertRaises(drive.HubFallback):
                drive.fetch_on_hub(h, "R58N", meta, "a.mp4", ios=False)
            self.fake_ssh(f'exec "{sys.executable}" -\n')
            with self.assertRaises(drive.DriveError) as cm:
                drive.fetch_on_hub(h, "R58N", meta, "a.mp4", ios=False)
            self.assertNotIsInstance(cm.exception, drive.HubFallback)      # link hỏng: Mac tải cũng hỏng
            self.assertIn("HTTP 404", str(cm.exception))


class DbCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="gami-drive-db-"))
        cls.patches = [mock.patch.object(db, "DB_PATH", cls.tmp / "gami.db"),
                       mock.patch.object(db, "MEDIA_DIR", cls.tmp / "media"),
                       mock.patch.object(db, "THUMB_DIR", cls.tmp / "thumbs")]
        for p in cls.patches:
            p.start()
        db.init()
        db.execute("INSERT INTO devices(serial) VALUES ('S1')")
        cls.acc = db.execute("INSERT INTO accounts(device_serial, platform, username, jitter_min, created_at) "
                             "VALUES ('S1', 'lite', 'kenh1', 0, ?)", db.now())

    @classmethod
    def tearDownClass(cls):
        for p in cls.patches:
            p.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        db.execute("DELETE FROM posts")

    @staticmethod
    def meta(fid, name="clip.mp4"):
        return {"id": fid, "name": name, "size": 3054175, "mime": "video/mp4", "md5": "", "ext": ".mp4",
                "resource_key": "", "access": "public", "duration": 10.01, "width": 720, "height": 1280}


class DrivePostsApiTest(DbCase):
    def test_creates_reference_posts_without_downloading(self):
        metas = {FID: self.meta(FID, "a.mp4"), FID2: self.meta(FID2, "b.mp4")}
        with mock.patch.object(drive, "cached_meta", side_effect=lambda ref: metas[ref.id]):
            r = server.create_drive_posts(server.DrivePosts(
                files=[server.DriveFile(id=FID), server.DriveFile(id=FID2, caption="riêng")],
                caption="chung", visibility="private", account_id=self.acc, when="draft"))
        posts = [db.row("SELECT * FROM posts WHERE id = ?", i) for i in r["created"]]
        self.assertEqual([p["video_path"] for p in posts], [f"gdrive:{FID}", f"gdrive:{FID2}"])
        self.assertEqual([p["video_name"] for p in posts], ["a.mp4", "b.mp4"])
        self.assertEqual([p["caption"] for p in posts], ["chung", "riêng"])
        self.assertEqual(json.loads(posts[0]["video_meta"])["duration"], 10.01)
        self.assertFalse((self.tmp / "media").exists() and any((self.tmp / "media").iterdir()))
        # nhân bản giữ tham chiếu Drive; xoá bài không đụng gì tới file
        dup = server.duplicate_post(r["created"][0])
        dup_id = dup["id"] if isinstance(dup, dict) else dup
        self.assertEqual(db.row("SELECT video_meta FROM posts WHERE id = ?", dup_id)["video_meta"],
                         posts[0]["video_meta"])
        server.delete_post(r["created"][0])

    def test_rejects_bad_id_and_unreadable_file(self):
        with self.assertRaises(HTTPException) as cm:
            server.create_drive_posts(server.DrivePosts(files=[server.DriveFile(id="../x")]))
        self.assertEqual(cm.exception.status_code, 400)
        with mock.patch.object(drive, "cached_meta", side_effect=drive.DriveError("chưa chia sẻ")), \
                self.assertRaises(HTTPException) as cm:
            server.create_drive_posts(server.DrivePosts(files=[server.DriveFile(id=FID)]))
        self.assertIn("chưa chia sẻ", cm.exception.detail)
        self.assertIsNone(db.row("SELECT 1 FROM posts"))

    def test_resolve_merges_folder_and_files(self):
        with mock.patch.object(drive, "list_folder", return_value=("Mẫu", [self.meta(FID, "a.mp4")])), \
                mock.patch.object(drive, "file_meta", side_effect=lambda ref: self.meta(ref.id)
                                  if ref.id == FID else (_ for _ in ()).throw(drive.DriveError("HTTP 404"))):
            r = server.drive_resolve(server.DriveResolve(
                links=f"https://drive.google.com/drive/folders/{FOLDER}\n{FID}\n{FID2}\nkhông phải link"))
        self.assertEqual([f["id"] for f in r["files"]], [FID])          # trùng giữa thư mục và link file
        self.assertEqual(r["files"][0]["folder"], "Mẫu")
        self.assertEqual(r["folders"], [{"id": FOLDER, "name": "Mẫu", "count": 1, "dirs": 0}])
        self.assertEqual(sorted(e["error"] for e in r["errors"]), ["HTTP 404", "Không phải link Google Drive"])

    def test_resolve_counts_existing_posts(self):
        metas = {FID: self.meta(FID, "a.mp4"), FID2: self.meta(FID2, "b.mp4")}
        with mock.patch.object(drive, "cached_meta", side_effect=lambda ref: metas[ref.id]):
            ids = server.create_drive_posts(server.DrivePosts(
                files=[server.DriveFile(id=FID), server.DriveFile(id=FID), server.DriveFile(id=FID2)],
                account_id=self.acc, when="draft"))["created"]
        db.update_post(ids[2], status="canceled")       # bài đã huỷ không tính
        with mock.patch.object(drive, "list_folder", return_value=("Mẫu", list(metas.values()))):
            r = server.drive_resolve(server.DriveResolve(links=f"https://drive.google.com/drive/folders/{FOLDER}"))
        self.assertEqual({f["id"]: f["posts"] for f in r["files"]}, {FID: 2, FID2: 0})
        self.assertNotIn("posts", metas[FID])           # không ghi vào meta trong cache (meta này lưu vào bài)

    def test_subfolder_goes_into_post_name(self):
        # 2 thư mục con cùng có HC-01.mp4: tên bài kèm thư mục con. Thư mục con lấy từ giao diện, hoặc từ cache
        metas = {FID: self.meta(FID, "HC-01.mp4"), FID2: {**self.meta(FID2, "HC-01.mp4"), "dir": "HC-01-3d"}}
        with mock.patch.object(drive, "list_folder", return_value=("Demo", [{**metas[FID], "dir": "HC-01"},
                                                                               metas[FID2]])):
            r = server.drive_resolve(server.DriveResolve(links=f"https://drive.google.com/drive/folders/{FOLDER}"))
        self.assertEqual(r["folders"][0]["dirs"], 2)
        with mock.patch.object(drive, "cached_meta", side_effect=lambda ref: metas[ref.id]):
            ids = server.create_drive_posts(server.DrivePosts(
                files=[server.DriveFile(id=FID, dir="HC-01"), server.DriveFile(id=FID2)],
                account_id=self.acc, when="draft"))["created"]
        posts = [db.row("SELECT * FROM posts WHERE id = ?", i) for i in ids]
        self.assertEqual([p["video_name"] for p in posts], ["HC-01/HC-01.mp4", "HC-01-3d/HC-01.mp4"])
        self.assertEqual(json.loads(posts[0]["video_meta"])["dir"], "HC-01")
        self.assertNotIn("dir", metas[FID])             # không ghi vào meta trong cache


def _folder(fid, name):
    return {"id": fid, "name": name, "mimeType": drive.FOLDER_MIME}


def _video(fid, name, mime="video/mp4"):
    return {"id": fid, "name": name, "mimeType": mime, "size": "100"}


class FolderWalkTest(unittest.TestCase):
    """list_folder đọc video trong thư mục và mọi thư mục con."""
    A, B, C = "1SubAaaaaaaaaaaaaaaaaaaaaa", "1SubBbbbbbbbbbbbbbbbbbbbbb", "1SubCccccccccccccccccccccc"
    V1, V2, V3, V4, V5 = (f"1Vid{i}xxxxxxxxxxxxxxxxxxxxx" for i in range(1, 6))

    def walk(self, tree):
        queries = []

        def api(path, params, ref, token):
            if path == f"/{FOLDER}":
                return {"id": FOLDER, "name": "Demo Reels", "mimeType": drive.FOLDER_MIME}
            queries.append(params["q"])
            return {"files": tree.get(params["q"].split("'")[1], [])}
        with mock.patch.object(drive, "access_token", return_value="tok"), \
                mock.patch.object(drive, "_api", side_effect=api):
            name, videos = drive.list_folder(drive.DriveRef(FOLDER, "folder"))
        return name, videos, queries

    def test_reads_every_subfolder(self):
        tree = {
            FOLDER: [_folder(self.A, "HC-01-cong-chung"), _folder(self.B, "HC-01-bang-chuyen"),
                     _video(self.V1, "top.mp4"), _video(self.V5, "clip.webm", "video/webm")],
            self.A: [_video(self.V2, "HC-01.mp4"), _folder(self.C, "3d")],
            self.B: [_video(self.V3, "HC-01.mp4"), _video(self.V2, "HC-01.mp4")],   # V2 nằm ở cả A và B
            self.C: [_video(self.V4, "a.mp4"), _folder(self.A, "vòng lại")],          # thư mục lặp: không đọc lại
        }
        name, videos, queries = self.walk(tree)
        self.assertEqual(name, "Demo Reels")
        self.assertEqual([(v["dir"], v["name"]) for v in videos], [
            ("", "top.mp4"), ("HC-01-bang-chuyen", "HC-01.mp4"), ("HC-01-cong-chung", "HC-01.mp4"),
            ("HC-01-cong-chung/3d", "a.mp4")])                                    # webm bỏ qua, V2 chỉ một lần
        self.assertEqual(sorted(q.split("'")[1] for q in queries), sorted([FOLDER, self.A, self.B, self.C]))
        self.assertTrue(all(" or " not in q.split(" and ")[0] for q in queries))  # mỗi lần hỏi đúng một thư mục
        self.assertEqual(drive._cache[self.V4][1]["dir"], "HC-01-cong-chung/3d")

    def test_stops_on_huge_tree(self):
        tree = {FOLDER: [_folder(self.A, "a"), _folder(self.B, "b")]}
        with mock.patch.object(drive, "MAX_FOLDERS", 2), self.assertRaises(drive.DriveError) as cm:
            self.walk(tree)
        self.assertIn("hơn 2 thư mục con", str(cm.exception))


class FolderBrowseTest(unittest.TestCase):
    def test_root_lists_folders_shared_with_service_account(self):
        calls = []

        def api(path, params, ref, token):
            calls.append(params)
            if not params.get("pageToken"):
                return {"files": [{"id": FID2, "name": "kênh B"}], "nextPageToken": "p2"}
            return {"files": [{"id": FOLDER, "name": "Kênh a", "resourceKey": "0-rk",
                               "owners": [{"emailAddress": "me@gmail.com"}]}]}
        with mock.patch.object(drive, "access_token", return_value="tok"), \
                mock.patch.object(drive, "_api", side_effect=api), \
                mock.patch.object(drive, "list_folder") as lf:
            r = drive.list_folders()
        lf.assert_not_called()
        self.assertIn("sharedWithMe", calls[0]["q"])
        self.assertIn(drive.FOLDER_MIME, calls[0]["q"])
        self.assertEqual(calls[1]["pageToken"], "p2")
        self.assertEqual([f["name"] for f in r["folders"]], ["Kênh a", "kênh B"])     # xếp theo tên, không phân biệt hoa
        self.assertEqual(r["folders"][0]["link"], f"https://drive.google.com/drive/folders/{FOLDER}?resourcekey=0-rk")
        self.assertEqual((r["id"], r["videos"]), ("", 0))

    def test_subfolder_counts_videos_and_lists_children(self):
        with mock.patch.object(drive, "access_token", return_value="tok"), \
                mock.patch.object(drive, "list_folder", return_value=("Gami", [{}, {}])), \
                mock.patch.object(drive, "_api", return_value={"files": []}) as api:
            r = drive.list_folders(drive.DriveRef(FOLDER, "folder"))
        self.assertIn(f"'{FOLDER}' in parents", api.call_args.args[1]["q"])
        self.assertEqual((r["id"], r["name"], r["videos"], r["folders"]), (FOLDER, "Gami", 2, []))

    def test_needs_service_account_and_valid_id(self):
        with mock.patch.object(drive, "access_token", return_value=None), self.assertRaises(HTTPException) as cm:
            server.drive_folders()
        self.assertIn("tài khoản dịch vụ", cm.exception.detail)
        with self.assertRaises(HTTPException) as cm:
            server.drive_folders(parent="../x")
        self.assertEqual(cm.exception.status_code, 400)


class AccountDriveFolderTest(DbCase):
    def folder(self):
        return db.row("SELECT drive_folder FROM accounts WHERE id = ?", self.acc)["drive_folder"]

    def test_saves_canonical_link_and_reports_folder(self):
        with mock.patch.object(drive, "list_folder", return_value=("Kênh 1", [self.meta(FID)])) as lf:
            r = server.patch_account(self.acc, server.AccountPatch(
                drive_folder=f"https://drive.google.com/drive/u/0/folders/{FOLDER}?usp=sharing"))
        self.assertEqual(lf.call_args.args[0], drive.DriveRef(FOLDER, "folder"))
        link = f"https://drive.google.com/drive/folders/{FOLDER}"
        self.assertEqual(r, {"ok": True, "drive_folder": link, "drive": {"name": "Kênh 1", "count": 1, "error": ""}})
        self.assertEqual(self.folder(), link)
        self.assertIn(link, [a["drive_folder"] for a in server.list_accounts()])

    def test_unreadable_folder_still_saved_with_error(self):
        err = drive.DriveError("Tài khoản dịch vụ chưa được chia sẻ thư mục này — chia sẻ cho sa@x")
        with mock.patch.object(drive, "list_folder", side_effect=err):
            r = server.patch_account(self.acc, server.AccountPatch(drive_folder=FOLDER))
        self.assertIn("chưa được chia sẻ", r["drive"]["error"])
        self.assertEqual(self.folder(), f"https://drive.google.com/drive/folders/{FOLDER}")

    def test_clear_and_reject_non_folder(self):
        db.update("accounts", "id", self.acc, drive_folder="https://drive.google.com/drive/folders/cu")
        with mock.patch.object(drive, "list_folder") as lf:
            r = server.patch_account(self.acc, server.AccountPatch(drive_folder="  "))
            for bad in (f"https://drive.google.com/file/d/{FID}/view", "không phải link"):
                with self.assertRaises(HTTPException) as cm:
                    server.patch_account(self.acc, server.AccountPatch(drive_folder=bad))
                self.assertEqual(cm.exception.status_code, 400)
        lf.assert_not_called()
        self.assertEqual(r, {"ok": True, "drive_folder": "", "drive": None})
        self.assertEqual(self.folder(), "")


class WorkerDriveTest(DbCase):
    """Lỗi tải video Drive xảy ra trước khi bấm Đăng -> bài được hẹn thử lại, không đăng."""

    def setUp(self):
        super().setUp()
        self.pid = db.execute(
            "INSERT INTO posts(account_id, video_path, video_name, video_meta, caption, visibility, action, ai_label, "
            "status, attempts, created_at, updated_at) VALUES (?, ?, 'a.mp4', ?, 'cap', 'private', 'post', 0, "
            "'scheduled', 0, ?, ?)", self.acc, f"gdrive:{FID}", json.dumps(self.meta(FID)), db.now(), db.now())
        self.poster = mock.Mock(pressed_publish=False)
        self.poster.snapshot.return_value = ""
        self.poster.run.return_value = SimpleNamespace(status="posted", detail="ok", screenshot="")
        self.w = worker_mod.Worker()
        for p in (mock.patch.object(worker_mod, "make_poster", return_value=self.poster),
                  mock.patch.object(drive.hub, "hub_of", return_value=None)):
            p.start()
            self.addCleanup(p.stop)

    def run_post(self):
        p = db.row("SELECT p.*, a.device_serial, a.platform, a.username FROM posts p "
                   "JOIN accounts a ON a.id = p.account_id WHERE p.id = ?", self.pid)
        self.w.run_post(p)
        return db.row("SELECT * FROM posts WHERE id = ?", self.pid)

    def test_download_error_reschedules(self):
        with mock.patch.object(drive, "download", side_effect=drive.DriveError("Drive từ chối (HTTP 403)")):
            p = self.run_post()
        self.poster.run.assert_not_called()
        self.assertEqual((p["status"], p["attempts"]), ("scheduled", 1))
        self.assertIn("HTTP 403", p["last_error"])

    def test_mac_download_used_then_removed(self):
        seen = {}

        def fake_download(meta, dest):
            dest.write_bytes(b"video")

        def run(job):
            seen.update(video=job.video, exists=job.video.exists(), device_video=job.device_video)
            return SimpleNamespace(status="posted", detail="ok", screenshot="")
        self.poster.run.side_effect = run
        with mock.patch.object(drive, "download", side_effect=fake_download):
            p = self.run_post()
        self.assertEqual(p["status"], "posted")
        self.assertTrue(seen["exists"])
        self.assertEqual(seen["device_video"], "")
        self.assertFalse(seen["video"].exists())


if __name__ == "__main__":
    unittest.main()
