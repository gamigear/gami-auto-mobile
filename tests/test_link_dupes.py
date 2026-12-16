"""Kiểm thử cảnh báo link đã xử lý ("Từ link"): mã video Douyin / Xiaohongshu, link rút gọn ↔ link đầy đủ.

Chạy: .venv/bin/python -m unittest discover -s tests -t . -v
Không mở mạng: link rút gọn phân giải bằng bảng giả, DB tạm riêng cho file này.
"""

import os
import shutil
import tempfile
import time
import unittest
import urllib.error
from email.message import Message
from pathlib import Path
from unittest import mock

os.environ.setdefault("GAMI_DATA_DIR", tempfile.mkdtemp(prefix="gami-test-"))
os.environ.setdefault("GAMI_NO_WORKER", "1")

from gami.app import db  # noqa: E402
from gami.app import krillin_jobs as kj  # noqa: E402

AWEME = "7000000000000000009"
NOTE = "66c0d1f2000000001e000004"
SHORT = {                      # link rút gọn → mã video (giả lập chuyển hướng)
    "https://v.douyin.com/AbC123/": f"douyin:{AWEME}",
    "https://v.douyin.com/Other99/": "douyin:7000000000000000001",
    "http://xhslink.com/a/XyZ": f"xhs:{NOTE}",
    "https://v.douyin.com/dead/": "",          # link hỏng: chuyển về trang chủ
}


class SourceIdTest(unittest.TestCase):
    def test_douyin_forms(self):
        for u in (f"https://www.douyin.com/video/{AWEME}", f"https://www.douyin.com/video/{AWEME}?previous_page=app_code_link",
                  f"https://www.iesdouyin.com/share/video/{AWEME}/?region=VN&mid=1", f"https://www.douyin.com/jingxuan?modal_id={AWEME}",
                  f"https://www.douyin.com/user/MS4wLj?modal_id={AWEME}", f"https://m.douyin.com/share/video/{AWEME}"):
            self.assertEqual(kj._source_id(u), f"douyin:{AWEME}", u)
        self.assertEqual(kj._source_id(f"https://www.douyin.com/note/{AWEME}"), f"douyin:{AWEME}")

    def test_xhs_forms(self):
        for u in (f"https://www.xiaohongshu.com/explore/{NOTE}?xsec_token=AB", f"http://www.xiaohongshu.com/discovery/item/{NOTE}",
                  f"https://www.xiaohongshu.com/user/profile/5f00aa11/{NOTE}"):
            self.assertEqual(kj._source_id(u), f"xhs:{NOTE}", u)

    def test_no_id(self):
        for u in ("https://v.douyin.com/AbC123/", "http://xhslink.com/a/XyZ", "https://www.douyin.com/",
                  f"https://evil.example/?u=www.douyin.com/video/{AWEME}", "https://www.youtube.com/watch?v=x"):
            self.assertEqual(kj._source_id(u), "", u)

    def test_norm(self):
        self.assertEqual(kj._norm("https://www.Example.com/a/b/"), kj._norm("http://example.com/a/b"))
        self.assertNotEqual(kj._norm("https://example.com/a?x=1"), kj._norm("https://example.com/a?x=2"))


def _redirect(location: str | None, code: int = 302):
    hdrs = Message()
    if location:
        hdrs["Location"] = location
    return urllib.error.HTTPError("https://v.douyin.com/x/", code, "Found", hdrs, None)


class ResolveTest(unittest.TestCase):
    def run_with(self, *responses):
        calls = []

        def fake_open(req, timeout):
            calls.append(req.full_url)
            r = responses[len(calls) - 1]
            if isinstance(r, BaseException):
                raise r
            return mock.MagicMock()        # 200: không chuyển hướng

        with mock.patch.object(kj._opener, "open", side_effect=fake_open):
            return kj._resolve("https://v.douyin.com/AbC123/"), calls

    def test_douyin_redirect(self):
        sid, calls = self.run_with(_redirect(f"https://www.iesdouyin.com/share/video/{AWEME}/?region=VN"))
        self.assertEqual(sid, f"douyin:{AWEME}")
        self.assertEqual(len(calls), 1)

    def test_follows_only_short_hosts(self):
        sid, calls = self.run_with(_redirect("http://xhslink.com/m/Q"), _redirect(f"https://www.xiaohongshu.com/discovery/item/{NOTE}?a=1"))
        self.assertEqual((sid, len(calls)), (f"xhs:{NOTE}", 2))
        sid, calls = self.run_with(_redirect("https://www.douyin.com"))          # link hỏng → trang chủ, không đi tiếp
        self.assertEqual((sid, len(calls)), ("", 1))

    def test_id_inside_login_redirect(self):
        sid, _ = self.run_with(_redirect(f"https://www.xiaohongshu.com/website-login/captcha?redirectPath="
                                         f"https%3A%2F%2Fwww.xiaohongshu.com%2Fdiscovery%2Fitem%2F{NOTE}"))
        self.assertEqual(sid, f"xhs:{NOTE}")

    def test_errors(self):
        self.assertIsNone(self.run_with(urllib.error.URLError("offline"))[0])
        self.assertIsNone(self.run_with(_redirect(None, 403))[0])
        self.assertEqual(self.run_with("ok")[0], "")


class RepeatsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="gami-dupes-test-"))
        cls.patches = [mock.patch.object(db, "DB_PATH", cls.tmp / "gami.db"),
                       mock.patch.object(db, "MEDIA_DIR", cls.tmp / "media"),
                       mock.patch.object(db, "THUMB_DIR", cls.tmp / "thumbs")]
        for p in cls.patches:
            p.start()
        db.init()

    @classmethod
    def tearDownClass(cls):
        for p in cls.patches:
            p.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        db.execute("DELETE FROM link_jobs")
        kj._short.clear()
        self.resolved = []
        self.offline = False

        def fake_resolve(u):
            self.resolved.append(u)
            return None if self.offline else SHORT.get(u, "")

        p = mock.patch.object(kj, "_resolve", side_effect=fake_resolve)
        p.start()
        self.addCleanup(p.stop)

    def job(self, url, status="done", key="", post_id=None):
        return db.execute("INSERT INTO link_jobs(url, source_key, status, post_id, created_at, updated_at, finished_at) "
                          "VALUES (?, ?, ?, ?, ?, ?, ?)", url, key, status, post_id, db.now(), db.now(), db.now())

    def submit(self, text):
        return kj.create_link_jobs(kj.LinkJobsIn(text=text))

    def test_short_matches_long(self):
        old = self.job(f"https://www.douyin.com/video/{AWEME}", post_id=39)
        r = kj.find_repeats(["https://v.douyin.com/AbC123/"])["https://v.douyin.com/AbC123/"]
        self.assertEqual((r["key"], r["sure"], r["count"]), (f"douyin:{AWEME}", True, 1))
        self.assertEqual((r["jobs"][0]["id"], r["jobs"][0]["post_id"], r["jobs"][0]["status"]), (old, 39, "done"))
        # chiều ngược lại + modal_id
        self.job("http://xhslink.com/a/XyZ")
        for u in (f"https://www.xiaohongshu.com/explore/{NOTE}?xsec_token=T", f"https://www.douyin.com/jingxuan?modal_id={AWEME}"):
            self.assertEqual(kj.find_repeats([u])[u]["count"], 1, u)

    def test_backfill_old_rows_once(self):
        a = self.job("https://v.douyin.com/AbC123/")
        b = self.job(f"https://www.douyin.com/video/{AWEME}")
        kj.find_repeats(["https://example.com/x"])
        keys = {r["id"]: r["source_key"] for r in db.rows("SELECT id, source_key FROM link_jobs")}
        self.assertEqual(keys, {a: f"douyin:{AWEME}", b: f"douyin:{AWEME}"})
        kj._short.clear()
        kj.find_repeats(["https://v.douyin.com/AbC123/"])        # mã đã lưu trong DB: không mở lại link
        self.assertEqual(self.resolved, ["https://v.douyin.com/AbC123/"])

    def test_offline_falls_back_to_same_link(self):
        self.offline = True
        old = self.job("https://v.douyin.com/AbC123/")
        r = kj.find_repeats(["https://v.douyin.com/AbC123"])["https://v.douyin.com/AbC123"]
        self.assertFalse(r["sure"])
        self.assertEqual([j["id"] for j in r["jobs"]], [old])       # vẫn bắt được link y hệt (khác dấu /)
        self.assertEqual(db.row("SELECT source_key FROM link_jobs WHERE id = ?", old)["source_key"], "")
        # lỗi mạng: 5 phút sau mới thử lại
        n = len(self.resolved)
        kj.find_repeats(["https://v.douyin.com/AbC123"])
        self.assertEqual(len(self.resolved), n)
        self.offline = False
        with mock.patch.object(kj.time, "monotonic", return_value=time.monotonic() + kj.RESOLVE_RETRY_SEC + 1):
            kj.find_repeats(["https://v.douyin.com/AbC123"])
        self.assertEqual(db.row("SELECT source_key FROM link_jobs WHERE id = ?", old)["source_key"], f"douyin:{AWEME}")

    def test_dead_short_link_only_matches_itself(self):
        self.job("https://v.douyin.com/dead/")
        r = kj.find_repeats(["https://v.douyin.com/dead/", "https://v.douyin.com/Other99/"])
        self.assertEqual((r["https://v.douyin.com/dead/"]["count"], r["https://v.douyin.com/Other99/"]["count"]), (1, 0))

    def test_dup_inside_one_paste(self):
        urls = ["https://v.douyin.com/AbC123/", "https://v.douyin.com/Other99/", f"https://www.douyin.com/video/{AWEME}"]
        r = kj.find_repeats(urls)
        self.assertEqual([r[u]["dup_of"] for u in urls], [None, None, urls[0]])

    def test_create_skips_active_and_dup_keeps_done(self):
        self.job(f"https://www.douyin.com/video/{AWEME}", status="processing")
        done = self.job("https://v.douyin.com/Other99/", status="done", post_id=7)
        r = self.submit(f"https://v.douyin.com/AbC123/ https://www.douyin.com/video/7000000000000000001 "
                        f"https://www.xiaohongshu.com/explore/{NOTE} http://xhslink.com/a/XyZ")
        self.assertEqual(r["skipped"], ["https://v.douyin.com/AbC123/", "http://xhslink.com/a/XyZ"])
        self.assertEqual(len(r["created"]), 2)
        self.assertEqual(r["repeats"], [{"url": "https://www.douyin.com/video/7000000000000000001",
                                         "jobs": [{"id": done, "status": "done", "post_id": 7}]}])
        keys = [x["source_key"] for x in db.rows(f"SELECT source_key FROM link_jobs WHERE id IN ({r['created'][0]}, {r['created'][1]}) ORDER BY id")]
        self.assertEqual(keys, ["douyin:7000000000000000001", f"xhs:{NOTE}"])

    def test_create_offline_stores_no_key(self):
        self.offline = True
        r = self.submit("https://v.douyin.com/AbC123/")
        self.assertEqual(db.row("SELECT source_key FROM link_jobs WHERE id = ?", r["created"][0])["source_key"], "")

    def test_check_endpoint(self):
        self.job(f"https://www.douyin.com/video/{AWEME}", post_id=3)
        out = kj.check_links(kj.LinkCheckIn(text="复制打开抖音 https://v.douyin.com/AbC123/ xem https://v.douyin.com/Other99/"))
        self.assertEqual([(x["url"], x["count"]) for x in out], [("https://v.douyin.com/AbC123/", 1), ("https://v.douyin.com/Other99/", 0)])
        self.assertEqual(out[0]["jobs"][0]["post_id"], 3)
        self.assertNotIn("keys", out[0]["jobs"][0])


if __name__ == "__main__":
    unittest.main()
