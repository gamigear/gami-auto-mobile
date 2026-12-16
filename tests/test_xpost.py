"""Kiểm thử sao chép kênh TikTok sang Facebook / Instagram / YouTube (gami/xpost.py, gami/app/xposts.py), kênh đăng
bằng Chrome (gami/app/web_accounts.py) và proxy cục bộ (gami/local_proxy.py).

Chạy: .venv/bin/python -m unittest discover -s tests -t . -v
DB tạm riêng cho file này, không chạy worker, không mở Chrome, không đụng máy.
"""

import base64
import json
import os
import shutil
import socket
import struct
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

os.environ.setdefault("GAMI_DATA_DIR", tempfile.mkdtemp(prefix="gami-test-"))
os.environ.setdefault("GAMI_NO_WORKER", "1")

from fastapi import HTTPException  # noqa: E402

from gami import local_proxy, xpost  # noqa: E402
from gami.app import db, server, web_accounts, xposts  # noqa: E402
from gami.app.worker import Worker  # noqa: E402
from gami.proxy import Proxy  # noqa: E402


# ---------------------------------------------------------------- hàm thuần
class ConvertCase(unittest.TestCase):
    def test_drops_tiktok_only_tags_and_mentions(self):
        out = xpost.convert("Mèo con @kenh.meo đáng yêu #fyp #xuhuong #meo", "instagram_web")
        self.assertEqual(out, "Mèo con kenh.meo đáng yêu #meo")

    def test_swaps_channel_tags(self):
        out = xpost.convert("Phim hay #review #kenhA", "facebook", drop_tags="#kenhA", add_tags="#kenhB #phim")
        self.assertEqual(out, "Phim hay #review\n\n#kenhB #phim")

    def test_keeps_source_tags_without_target_tags(self):
        self.assertEqual(xpost.convert("Phim hay #kenhA", "facebook", drop_tags="#kenhA"), "Phim hay #kenhA")

    def test_max_tags(self):
        tags = " ".join(f"#t{i}" for i in range(40))
        self.assertEqual(len(xpost.tags_of(xpost.convert("x " + tags, "instagram_web"))), 30)
        self.assertEqual(len(xpost.tags_of(xpost.convert("x " + tags, "youtube_web"))), 15)

    def test_youtube_title_and_description(self):
        out = xpost.convert("Chú mèo biết nói. Xem tới cuối nhé!\nPhần 2 #meo #fyp", "youtube_web")
        title, desc = xpost.youtube_parts(out)
        self.assertEqual(title, "Chú mèo biết nói. Xem tới cuối nhé!")
        self.assertIn("Phần 2", desc)
        self.assertIn("#meo", desc)
        self.assertNotIn("#fyp", desc)

    def test_youtube_title_limits(self):
        long = "Một câu rất dài " * 20
        title = xpost.youtube_parts(xpost.convert(long, "youtube_web"))[0]
        self.assertLessEqual(len(title), xpost.TITLE_MAX)
        self.assertEqual(xpost.title_of("<b>Hay</b> quá"), "bHay/b quá")
        self.assertEqual(xpost.title_of("#a #b", "Kênh Mèo"), "Kênh Mèo")

    def test_youtube_description_bytes(self):
        out = xpost.convert("Tiêu đề\n" + "ạ" * 4000, "youtube_web")
        self.assertLessEqual(len(out.encode()), xpost.DESC_MAX_BYTES)
        self.assertLessEqual(len(xpost.youtube_parts(out)[1].encode()), xpost.DESC_MAX_BYTES)

    def test_caption_cut_keeps_tags(self):
        out = xpost.convert("chữ " * 800 + "#a #b", "facebook")
        self.assertLessEqual(len(out), 2200)
        self.assertTrue(out.endswith("#a #b"))

    def test_too_long(self):
        self.assertEqual(xpost.too_long("youtube_web", 170), "")
        self.assertIn("180", xpost.too_long("youtube_web", 200))
        self.assertIn("90", xpost.too_long("facebook", 120))
        self.assertEqual(xpost.too_long("facebook", None), "")


class MatchCase(unittest.TestCase):
    posts = [
        {"id": 1, "caption": "Mèo con đáng yêu #meo", "started_at": "2026-11-01T21:21:52",
         "finished_at": "2026-11-01T21:22:45", "video_url": ""},
        {"id": 2, "caption": "Chó con", "started_at": "2026-11-01T22:00:00", "finished_at": "2026-11-01T22:01:00",
         "video_url": "https://www.tiktok.com/@k/video/777"},
        {"id": 3, "caption": "Mèo con đáng yêu #meo", "started_at": "2026-11-02T08:00:00",
         "finished_at": "2026-11-02T08:01:00", "video_url": ""},
    ]
    videos = [
        {"id": "111", "caption": "Mèo con đáng yêu #meo", "posted_at": "2026-11-01T21:22:31"},
        {"id": "777", "caption": "Chó con (sửa)", "posted_at": "2026-11-01T22:00:40"},
        {"id": "333", "caption": "Meo con dang yeu", "posted_at": "2026-11-02T08:00:50"},
        {"id": "999", "caption": "Mèo con đáng yêu #meo", "posted_at": "2026-11-03T08:00:50"},
    ]

    def test_match(self):
        m = xpost.match(self.posts, self.videos)
        self.assertEqual({k: v["id"] for k, v in m.items()}, {1: "111", 2: "777", 3: "333"})

    def test_other_caption_not_matched(self):
        m = xpost.match(self.posts[:1], [{"id": "5", "caption": "Khác hẳn", "posted_at": "2026-11-01T21:22:31"}])
        self.assertEqual(m, {})

    def test_qualifies(self):
        now = datetime(2026, 11, 3, 12)
        cfg = {"min_views": 500, "min_age_h": 24, "max_age_d": 60}
        self.assertEqual(xpost.qualifies({"views": 800}, "2026-11-01T12:00:00", cfg, now), "")
        self.assertIn("lượt xem", xpost.qualifies({"views": 100}, "2026-11-01T12:00:00", cfg, now))
        self.assertIn("mới đăng", xpost.qualifies({"views": 900}, "2026-11-03T01:00:00", cfg, now))
        self.assertIn("quá 60", xpost.qualifies({"views": 900}, "2026-08-01T01:00:00", cfg, now))
        self.assertIn("chưa có", xpost.qualifies(None, "2026-11-01T12:00:00", cfg, now))


# ---------------------------------------------------------------- DB
class XpostDBCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="gami-xpost-test-"))
        cls.patches = [mock.patch.object(db, "DB_PATH", cls.tmp / "gami.db"),
                       mock.patch.object(db, "MEDIA_DIR", cls.tmp / "media"),
                       mock.patch.object(db, "THUMB_DIR", cls.tmp / "thumbs"),
                       mock.patch.object(db, "DATA_DIR", cls.tmp),
                       mock.patch.object(xposts.hub_stage, "changed", lambda *a: None)]
        for p in cls.patches:
            p.start()
        db.init()
        db.execute("INSERT INTO devices(serial) VALUES ('S1')")
        acc = "INSERT INTO accounts(device_serial, platform, username, hashtags, created_at) VALUES (?, ?, ?, ?, ?)"
        cls.src = db.execute(acc, "S1", "lite", "kenhmeo", "#kenhmeo", db.now())
        cls.src2 = db.execute(acc, "S1", "tiktok", "kenhmeo", "", db.now())     # cùng kênh, app khác
        cls.fb = db.execute(acc, "S1", "facebook", "Meo Page", "#meopage", db.now())
        cls.yt = db.execute(acc, db.WEB_SERIAL, "youtube_web", "kenhmeo", "", db.now())
        cls.ig = db.execute(acc, db.WEB_SERIAL, "instagram_web", "kenh.meo", "", db.now())
        cls.video = cls.tmp / "media" / "v.mp4"
        cls.video.write_bytes(b"x")

    @classmethod
    def tearDownClass(cls):
        for p in cls.patches:
            p.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        for t in ("xposts", "xpost_scans", "posts"):
            db.execute(f"DELETE FROM {t}")
        db.execute("UPDATE accounts SET xpost = '', deleted_at = NULL, proxy_id = NULL")
        xposts._running.clear()

    def post(self, caption="Mèo con #kenhmeo #fyp", status="verified", account=None, finished="2026-11-01T21:22:45",
             stats=None, ai=0, **kw):
        return db.execute(
            "INSERT INTO posts(account_id, video_path, video_name, caption, visibility, status, started_at, "
            "finished_at, ai_label, source, stats, video_url, created_at, updated_at) "
            "VALUES (?, ?, 'v.mp4', ?, 'public', ?, ?, ?, ?, 'krillin', ?, ?, ?, ?)",
            account or self.src, kw.get("path", str(self.video)), caption, status, finished, finished, ai,
            json.dumps(stats) if stats else "", kw.get("url", ""), db.now(), db.now())

    def get(self, pid):
        return db.row("SELECT * FROM posts WHERE id = ?", pid)

    # ---- cấu hình
    def test_config_targets(self):
        cfg = xposts.save_config(self.src, {"targets": [self.yt, self.fb, self.yt], "min_views": 1000})
        self.assertEqual(cfg["targets"], [self.yt, self.fb])
        self.assertEqual(xposts.config(db.row("SELECT * FROM accounts WHERE id = ?", self.src))["min_views"], 1000)
        with self.assertRaises(HTTPException):
            xposts.save_config(self.src, {"targets": [self.src2]})          # TikTok không phải kênh đích
        with self.assertRaises(HTTPException):
            xposts.save_config(self.fb, {"targets": [self.yt]})             # nguồn phải là TikTok
        with self.assertRaises(HTTPException):
            xposts.save_config(self.src, {"min_views": -1})

    # ---- sao chép
    def test_copy_post_converts_and_dedupes(self):
        src = self.post(caption="Mèo con @ban.be #kenhmeo #fyp #meo", ai=1)
        p = self.get(src)
        pid = xposts.copy_post(p, db.row("SELECT * FROM accounts WHERE id = ?", self.fb), "manual")
        c = self.get(pid)
        self.assertEqual(c["status"], "draft")
        self.assertEqual(c["account_id"], self.fb)
        self.assertEqual(c["xpost_of"], src)
        self.assertEqual(c["caption"], "Mèo con ban.be #meo\n\n#meopage")
        self.assertEqual((c["video_path"], c["source"], c["ai_label"]), (str(self.video), "krillin", 1))
        with self.assertRaises(xposts.Skip):
            xposts.copy_post(p, db.row("SELECT * FROM accounts WHERE id = ?", self.fb))
        # bản trước bị xoá: tự động không tạo lại, "Sao chép lại" thì được
        db.execute("DELETE FROM posts WHERE id = ?", pid)
        with self.assertRaises(xposts.Skip):
            xposts.copy_post(p, db.row("SELECT * FROM accounts WHERE id = ?", self.fb))
        again = xposts.copy_post(p, db.row("SELECT * FROM accounts WHERE id = ?", self.fb), "manual", again=True)
        self.assertEqual(db.row("SELECT post_id FROM xposts WHERE source_post_id = ?", src)["post_id"], again)

    def test_copy_skips_long_and_missing_video(self):
        long = self.post(stats={"views": 9000, "duration": 150})
        with self.assertRaises(xposts.Skip) as e:
            xposts.copy_post(self.get(long), db.row("SELECT * FROM accounts WHERE id = ?", self.fb))
        self.assertIn("90 giây", str(e.exception))
        xposts.copy_post(self.get(long), db.row("SELECT * FROM accounts WHERE id = ?", self.yt))     # Shorts 3 phút
        gone = self.post(path="/khong/co.mp4")
        with self.assertRaises(xposts.Skip):
            xposts.copy_post(self.get(gone), db.row("SELECT * FROM accounts WHERE id = ?", self.yt))

    def test_youtube_caption(self):
        src = self.post(caption="Chú mèo biết nói #kenhmeo #fyp")
        pid = xposts.copy_post(self.get(src), db.row("SELECT * FROM accounts WHERE id = ?", self.yt))
        self.assertEqual(xpost.youtube_parts(self.get(pid)["caption"])[0], "Chú mèo biết nói")

    def test_auto_copy_threshold(self):
        xposts.save_config(self.src, {"targets": [self.fb, self.yt]})
        old = (datetime.now() - timedelta(days=2)).isoformat(timespec="seconds")
        good = self.post(stats={"views": 900, "posted_at": old}, finished=old)
        self.post(stats={"views": 10, "posted_at": old}, finished=old)            # ít lượt xem
        self.post(stats=None, finished=old)                                        # chưa thấy trên trang
        other_app = self.post(stats={"views": 5000, "posted_at": old}, finished=old, account=self.src2)
        self.post(stats={"views": 900, "posted_at": old}, finished=old, status="failed")
        a = db.row("SELECT * FROM accounts WHERE id = ?", self.src)
        out = xposts.auto_copy(a, xposts.config(a))
        self.assertEqual(sorted((c["source"], c["target"]) for c in out["created"]),
                         sorted([(good, self.fb), (good, self.yt), (other_app, self.fb), (other_app, self.yt)]))
        again = xposts.auto_copy(a, xposts.config(a))
        self.assertEqual(again["created"], [])

    def test_scan_reads_stats_and_copies(self):
        xposts.save_config(self.src, {"targets": [self.ig]})
        old = datetime.now() - timedelta(days=2)
        pid = self.post(caption="Mèo con đáng yêu #kenhmeo", finished=old.isoformat(timespec="seconds"))
        video = {"id": "123", "url": "https://www.tiktok.com/@kenhmeo/video/123", "caption": "Mèo con đáng yêu #kenhmeo",
                 "posted_at": (old - timedelta(seconds=20)).isoformat(timespec="seconds"), "views": 2000, "likes": 50,
                 "comments": 1, "shares": 0, "saves": 2, "duration": 30, "pinned": False}
        res = {"videos": [video], "end": "all", "user": {"nickname": "Kênh Mèo"}}
        with mock.patch.object(xposts.tiktok_web, "profile_videos", return_value=res) as pv:
            scan = xposts.scan(self.src, "manual")
        pv.assert_called_once()
        self.assertEqual(scan["status"], "done", scan["error"])
        p = self.get(pid)
        self.assertEqual(json.loads(p["stats"])["views"], 2000)
        self.assertEqual(p["video_url"], video["url"])
        summary = json.loads(scan["summary"])
        self.assertEqual((summary["matched"], len(summary["created"])), (1, 1))
        copy = self.get(summary["created"][0]["post"])
        self.assertEqual((copy["account_id"], copy["status"]), (self.ig, "draft"))

    def test_scan_failure_recorded(self):
        with mock.patch.object(xposts.tiktok_web, "profile_videos",
                               side_effect=xposts.tiktok_web.WebError("TikTok đòi captcha")):
            scan = xposts.scan(self.src)
        self.assertEqual((scan["status"], scan["error"]), ("failed", "TikTok đòi captcha"))

    def test_due_accounts(self):
        xposts.save_config(self.src, {"targets": [self.fb]})
        at = datetime.now().replace(hour=9, minute=0, second=0, microsecond=0)
        hh, mm = (int(x) for x in xposts.DAILY_AT.split(":"))
        if (hh, mm) > (9, 0):
            self.skipTest("GAMI_XPOST_AT sau 9:00")
        self.assertEqual(xposts.due_accounts(at), [self.src])
        self.assertEqual(xposts.due_accounts(at.replace(hour=0)), [])           # chưa tới giờ quét
        db.execute("INSERT INTO xpost_scans(account_id, status, created_at) VALUES (?, 'failed', ?)", self.src,
                   (at - timedelta(minutes=10)).isoformat(timespec="seconds"))
        self.assertEqual(xposts.due_accounts(at), [])                           # vừa lỗi: chờ 1 giờ
        self.assertEqual(xposts.due_accounts(at + timedelta(hours=1)), [self.src])
        db.execute("INSERT INTO xpost_scans(account_id, status, created_at) VALUES (?, 'done', ?)", self.src,
                   at.isoformat(timespec="seconds"))
        self.assertEqual(xposts.due_accounts(at + timedelta(hours=2)), [])      # hôm nay xong rồi
        xposts.save_config(self.src, {"auto": False})
        db.execute("DELETE FROM xpost_scans")
        self.assertEqual(xposts.due_accounts(at), [])

    def test_manual_copy_api(self):
        src = self.post()
        out = xposts.post_copy(xposts.CopyBody(posts=[src, 99999], targets=[self.fb, self.ig]))
        self.assertEqual(len(out["created"]), 2)
        self.assertEqual([s["source"] for s in out["skipped"]], [99999])
        again = xposts.post_copy(xposts.CopyBody(posts=[src], targets=[self.fb]))
        self.assertEqual(len(again["skipped"]), 1)
        with self.assertRaises(HTTPException):
            xposts.post_copy(xposts.CopyBody(posts=[src], targets=[self.src2]))
        priv = self.post()
        db.execute("UPDATE posts SET visibility = 'private' WHERE id = ?", priv)
        xposts.save_config(self.src, {"targets": [self.fb]})
        ov = xposts.overview(self.src)
        self.assertEqual([p["id"] for p in ov["posts"]], [priv, src])
        self.assertIn("riêng tư", ov["posts"][0]["below"])          # bài riêng tư: không có lượt xem công khai
        self.assertEqual(ov["posts"][1]["copies"][self.fb]["post"], out["created"][0]["post"])

    def test_copy_not_a_source(self):
        src = self.post()
        copy = xposts.copy_post(self.get(src), db.row("SELECT * FROM accounts WHERE id = ?", self.fb))
        out = xposts.post_copy(xposts.CopyBody(posts=[copy], targets=[self.yt]))
        self.assertEqual(out["created"], [])

    # ---- nhãn AI ở kênh chưa hỗ trợ
    def test_ai_label_on_facebook_copy(self):
        src = self.post(ai=1)
        copy = xposts.copy_post(self.get(src), db.row("SELECT * FROM accounts WHERE id = ?", self.fb))
        server.patch_post(copy, server.PostPatch(caption="Sửa caption"))       # sửa caption vẫn được
        with self.assertRaises(HTTPException) as e:
            server.schedule_post(copy, server.ScheduleBody(scheduled_at=None))
        self.assertIn("tắt nhãn AI", e.exception.detail)
        server.patch_post(copy, server.PostPatch(ai_label=False))
        server.schedule_post(copy, server.ScheduleBody(scheduled_at=None))
        self.assertEqual(self.get(copy)["status"], "scheduled")
        yt = xposts.copy_post(self.get(src), db.row("SELECT * FROM accounts WHERE id = ?", self.yt))
        server.schedule_post(yt, server.ScheduleBody(scheduled_at=None))      # YouTube web gắn được nhãn AI

    # ---- kênh web
    def test_web_account_api(self):
        out = web_accounts.add_web_account(web_accounts.WebAccountNew(platform="instagram_web", username="@moi.kenh"))
        a = db.row("SELECT * FROM accounts WHERE id = ?", out["id"])
        self.assertEqual((a["device_serial"], a["username"]), (db.WEB_SERIAL, "moi.kenh"))
        with self.assertRaises(HTTPException):
            web_accounts.add_web_account(web_accounts.WebAccountNew(platform="instagram_web", username="moi.kenh"))
        with self.assertRaises(HTTPException):
            web_accounts.add_web_account(web_accounts.WebAccountNew(platform="tiktok", username="x"))
        st = web_accounts.get_login(out["id"])
        self.assertFalse(st["logged_in"])
        pid = db.execute("INSERT INTO proxies(scheme, host, port, username, password, created_at) "
                         "VALUES ('http', '10.0.0.1', 8080, 'u', 'p', ?)", db.now())
        web_accounts.set_proxy(out["id"], web_accounts.WebProxy(proxy_id=pid))
        self.assertEqual(web_accounts.proxy_of(db.row("SELECT * FROM accounts WHERE id = ?", out["id"])).host,
                         "10.0.0.1")
        accs = {x["id"]: x for x in server.list_accounts()}
        self.assertIn("web", accs[out["id"]])
        self.assertIn("xpost", accs[self.src])
        self.assertNotIn("xpost", accs[self.fb])
        with self.assertRaises(HTTPException):
            server.proxies.delete_proxy(pid)        # proxy đang gán cho kênh
        web_accounts.set_proxy(out["id"], web_accounts.WebProxy(proxy_id=None))
        server.proxies.delete_proxy(pid)
        with self.assertRaises(HTTPException):
            server.sync_accounts(db.WEB_SERIAL)

    def test_state_web_device(self):
        with mock.patch.object(server, "all_devices", return_value={}), \
                mock.patch.object(server.hub, "status", return_value=[]):
            st = server.state()
        web = next(d for d in st["devices"] if d["serial"] == db.WEB_SERIAL)
        self.assertEqual(web["state"], "device")
        self.assertIn("youtube_web", st["apps"])

    def test_worker_runs_web_post_without_device(self):
        pid = db.execute("INSERT INTO posts(account_id, video_path, video_name, caption, status, run_at, created_at, "
                         "updated_at) VALUES (?, ?, 'v.mp4', 'x', 'scheduled', ?, ?, ?)", self.yt, str(self.video),
                         db.now(), db.now(), db.now())
        w = Worker()
        started = []
        with mock.patch("gami.app.worker.all_devices", return_value={}), \
                mock.patch("gami.app.worker.threading.Thread") as th:
            th.return_value.start.side_effect = lambda: started.append(th.call_args.kwargs["args"][0]["id"])
            w.tick()
        self.assertEqual(started, [pid])

    def test_worker_web_post_result(self):
        from gami.tiktok import PostResult
        pid = db.execute("INSERT INTO posts(account_id, video_path, video_name, caption, status, run_at, created_at, "
                         "updated_at) VALUES (?, ?, 'v.mp4', 'Tiêu đề', 'scheduled', ?, ?, ?)", self.yt,
                         str(self.video), db.now(), db.now(), db.now())
        p = db.row("SELECT p.*, a.username, a.platform, a.device_serial, a.daily_limit, a.min_gap_min, a.active "
                   "FROM posts p JOIN accounts a ON a.id = p.account_id WHERE p.id = ?", pid)
        jobs = []

        def fake_run(self_, job):
            jobs.append(job)
            return PostResult("posted", self.tmp / "s.png", "", "YouTube (Riêng tư)", url="https://youtu.be/abc")

        with mock.patch("gami.web_post.YouTubeWebPoster.run", fake_run), \
                mock.patch("gami.app.worker.proxies.ensure") as ensure:
            Worker().run_post(p)
        ensure.assert_not_called()          # kênh web: không đụng proxy của máy Android
        row = self.get(pid)
        self.assertEqual((row["status"], row["video_url"]), ("posted", "https://youtu.be/abc"))
        self.assertEqual(jobs[0].account, "kenhmeo")


# ---------------------------------------------------------------- proxy cục bộ
def _serve(handler):
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(5)

    def loop():
        while True:
            try:
                c, _ = srv.accept()
            except OSError:
                return
            threading.Thread(target=handler, args=(c,), daemon=True).start()
    threading.Thread(target=loop, daemon=True).start()
    return srv


def _echo(c):
    with c:
        while data := c.recv(1024):
            c.sendall(b"echo:" + data)


class LocalProxyCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.echo = _serve(_echo)
        cls.echo_port = cls.echo.getsockname()[1]

    @classmethod
    def tearDownClass(cls):
        cls.echo.close()

    def _pipe_to_echo(self, c, rest=b""):
        e = socket.create_connection(("127.0.0.1", self.echo_port))
        if rest:
            e.sendall(rest)
        local_proxy._pipe(c, e)

    def test_http_upstream_with_auth(self):
        seen = {}

        def upstream(c):
            head, rest = local_proxy._read_head(c)
            seen["head"] = head.decode()
            if b"Proxy-Authorization: Basic " + base64.b64encode(b"u:p@ss") not in head:
                c.sendall(b"HTTP/1.1 407 Proxy Authentication Required\r\n\r\n")
                c.close()
                return
            c.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
            self._pipe_to_echo(c, rest)

        up = _serve(upstream)
        try:
            p = Proxy("http", "127.0.0.1", up.getsockname()[1], "u", "p@ss")
            with local_proxy.LocalProxy(p) as lp:
                s = socket.create_connection(("127.0.0.1", lp.port))
                s.sendall(b"CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\n\r\n")
                head, _ = local_proxy._read_head(s)
                self.assertIn(b" 200 ", head)
                s.sendall(b"hello")
                self.assertEqual(s.recv(100), b"echo:hello")
                s.close()
            self.assertTrue(seen["head"].startswith("CONNECT example.com:443"))
            bad = Proxy("http", "127.0.0.1", up.getsockname()[1], "u", "sai")
            with local_proxy.LocalProxy(bad) as lp:
                s = socket.create_connection(("127.0.0.1", lp.port))
                s.sendall(b"CONNECT example.com:443 HTTP/1.1\r\n\r\n")
                self.assertIn(b"502", s.recv(100))
                s.close()
        finally:
            up.close()

    def test_socks5_upstream(self):
        seen = {}

        def upstream(c):
            ver, n = local_proxy._recv_exact(c, 2)
            methods = local_proxy._recv_exact(c, n)
            self.assertIn(2, methods)
            c.sendall(b"\x05\x02")
            _, ul = local_proxy._recv_exact(c, 2)
            user = local_proxy._recv_exact(c, ul)
            pl = local_proxy._recv_exact(c, 1)[0]
            pw = local_proxy._recv_exact(c, pl)
            seen["auth"] = (user, pw)
            c.sendall(b"\x01\x00")
            _, cmd, _, atyp = local_proxy._recv_exact(c, 4)
            host = local_proxy._recv_exact(c, local_proxy._recv_exact(c, 1)[0])
            port = struct.unpack(">H", local_proxy._recv_exact(c, 2))[0]
            seen["dest"] = (cmd, atyp, host, port)
            c.sendall(b"\x05\x00\x00\x01" + bytes(4) + b"\x00\x00")
            self._pipe_to_echo(c)

        up = _serve(upstream)
        try:
            p = Proxy("socks5", "127.0.0.1", up.getsockname()[1], "u", "p")
            with local_proxy.LocalProxy(p) as lp:
                s = socket.create_connection(("127.0.0.1", lp.port))
                s.sendall(b"CONNECT www.instagram.com:443 HTTP/1.1\r\n\r\n")
                head, _ = local_proxy._read_head(s)
                self.assertIn(b" 200 ", head)
                s.sendall(b"hi")
                self.assertEqual(s.recv(100), b"echo:hi")
                s.close()
            self.assertEqual(seen["auth"], (b"u", b"p"))
            self.assertEqual(seen["dest"], (1, 3, b"www.instagram.com", 443))
        finally:
            up.close()


if __name__ == "__main__":
    unittest.main()
