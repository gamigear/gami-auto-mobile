"""Kiểm thử Claude kiểm tra bài đã lên qua trình duyệt + báo cáo cuối ngày (gami/app/web_check.py, day_report.py,
gami/browser_mcp.py, gami/tiktok_web.py).

Chạy: .venv/bin/python -m unittest discover -s tests -t . -v
Không gọi Claude thật, không mở Chrome, không đụng máy: `claude -p`, DevTools và poster đều là đồ giả.
"""

import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("GAMI_DATA_DIR", tempfile.mkdtemp(prefix="gami-test-"))
os.environ.setdefault("GAMI_NO_WORKER", "1")

from fastapi import HTTPException  # noqa: E402

from gami import browser_mcp, tiktok_web  # noqa: E402
from gami.app import day_report, db, server, web_check  # noqa: E402
from gami.app import worker as worker_mod  # noqa: E402

REPO = Path(__file__).resolve().parents[1]


def iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def item(vid, desc, created: datetime, user="kenh1", views=0, pinned=False):
    return {"id": vid, "desc": desc, "createTime": int(created.timestamp()), "author": {"uniqueId": user},
            "stats": {"playCount": views}, "isPinnedItem": pinned}


# ---------------------------------------------------------------- tiktok_web
class FakeCDP:
    """DevTools giả: phát lần lượt các response item_list, trả dữ liệu trang cho Runtime.evaluate."""

    def __init__(self, bodies, page=None):
        self.queue = [{"method": "Fetch.requestPaused", "params": {"requestId": str(i)}} for i in range(len(bodies))]
        self.bodies = {str(i): b for i, b in enumerate(bodies)}
        self.page = page or {}
        self.calls = []

    def call(self, method, params=None, session=None, timeout=30):
        self.calls.append(method)
        if method == "Fetch.getResponseBody":
            b = self.bodies[params["requestId"]]
            return {"body": b if isinstance(b, str) else json.dumps(b), "base64Encoded": False}
        if method == "Runtime.evaluate":
            return {"result": {"value": json.dumps(self.page)}}
        return {}

    def event(self, timeout):
        return self.queue.pop(0) if self.queue else None


class TikTokWebTest(unittest.TestCase):
    def browser(self, cdp):
        @contextlib.contextmanager
        def fake():
            yield cdp, "S"
        return mock.patch.object(tiktok_web, "_browser", fake)

    def test_helpers(self):
        self.assertEqual(tiktok_web.profile_url("@kenh.1"), "https://www.tiktok.com/@kenh.1")
        self.assertEqual(tiktok_web.video_id("https://www.tiktok.com/@a/video/7703?lang=vi"), "7703")
        self.assertEqual(tiktok_web.video_id("https://www.tiktok.com/@a"), "")
        self.assertTrue(tiktok_web.is_tiktok_url("https://www.tiktok.com/@a/video/1"))
        self.assertFalse(tiktok_web.is_tiktok_url("https://tiktok.com.evil.vn/x"))
        self.assertFalse(tiktok_web.is_tiktok_url("http://www.tiktok.com/@a"))
        t = datetime(2026, 11, 3, 9, 1, 2)
        v = tiktok_web.parse_item(item("9", " Mèo ngủ #meo ", t, views=5, pinned=True))
        self.assertEqual(v, {"id": "9", "url": "https://www.tiktok.com/@kenh1/video/9", "caption": "Mèo ngủ #meo",
                             "posted_at": "2026-11-03T09:01:02", "views": 5, "likes": None, "comments": None,
                             "shares": None, "saves": None, "duration": None, "pinned": True})

    def test_profile_reads_pages_newest_first(self):
        t = datetime(2026, 11, 3, 9, 0)
        bodies = [{"statusCode": 0, "hasMore": True, "itemList": [item("1", "ghim", t - timedelta(days=9), pinned=True),
                                                                   item("3", "mới", t)]},
                  "{không phải json", {"statusCode": 0, "hasMore": False, "itemList": [item("2", "cũ", t - timedelta(hours=2))]}]
        page = {"user": {"statusCode": 0, "user": {"uniqueId": "kenh1"}, "stats": {"videoCount": 3}}}
        cdp = FakeCDP(bodies, page)
        with self.browser(cdp), mock.patch.object(tiktok_web, "SCROLL_SEC", 0):
            r = tiktok_web.profile_videos("@kenh1")
        self.assertEqual([v["id"] for v in r["videos"]], ["3", "2", "1"])
        self.assertEqual((r["end"], r["has_more"], r["user"]["video_count"]), ("all", False, 3))
        self.assertIn("Page.navigate", cdp.calls)

    def test_profile_errors_say_why(self):
        cases = [({"user": {"statusCode": 10221}}, "Không thấy kênh"),
                 ({"user": {"statusCode": 0, "user": {"uniqueId": "kenh1", "privateAccount": True}}}, "riêng tư"),
                 ({"user": {"statusCode": 0, "user": {"uniqueId": "kenh1"}, "stats": {"videoCount": 0}}}, "chưa có video"),
                 ({"captcha": True}, "captcha"),
                 ({"text": "Something went wrong"}, "Something went wrong")]
        for page, want in cases:
            with self.subTest(want=want), self.browser(FakeCDP([], page)), \
                    mock.patch.object(tiktok_web, "FIRST_PAGE_SEC", 0), \
                    self.assertRaisesRegex(tiktok_web.WebError, want):
                tiktok_web.profile_videos("kenh1")
        with self.assertRaisesRegex(tiktok_web.WebError, "không hợp lệ"):
            tiktok_web.profile_videos("a b; rm")

    def test_page_only_opens_tiktok(self):
        with self.assertRaisesRegex(tiktok_web.WebError, "Chỉ mở được"):
            tiktok_web.page("https://example.com/")


# ---------------------------------------------------------------- browser_mcp
class BrowserMcpTest(unittest.TestCase):
    def setUp(self):
        self.log = Path(tempfile.mkdtemp(prefix="gami-mcp-")) / "browser.jsonl"
        p = mock.patch.dict(os.environ, {"GAMI_BROWSER_LOG": str(self.log)})
        p.start()
        self.addCleanup(p.stop)

    def call(self, name, args):
        r = browser_mcp.handle({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": name, "arguments": args}})
        return r["result"]

    def test_handshake_and_list(self):
        r = browser_mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}})
        self.assertEqual(r["result"]["protocolVersion"], "2025-03-26")
        self.assertIsNone(browser_mcp.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        names = [t["name"] for t in browser_mcp.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]]
        self.assertEqual(names, ["tiktok_profile_videos", "tiktok_page"])
        self.assertEqual(browser_mcp.handle({"jsonrpc": "2.0", "id": 3, "method": "x"})["error"]["code"], -32601)

    def test_profile_tool_cuts_captions_and_logs_full_result(self):
        long = "câu " * 200
        res = {"profile_url": "u", "user": {}, "videos": [{"id": "5", "url": "https://www.tiktok.com/@k/video/5",
                                                          "caption": long, "posted_at": "2026-11-03T09:00:00"}]}
        with mock.patch.object(tiktok_web, "profile_videos", return_value=res) as pv:
            out = self.call("tiktok_profile_videos", {"username": "k"})
        pv.assert_called_once_with("k", 30)
        self.assertFalse(out["isError"])
        v = json.loads(out["content"][0]["text"])["videos"][0]
        self.assertEqual((len(v["caption"]), v["caption_len"]), (browser_mcp.CAPTION_CUT + 1, len(long)))
        logged = json.loads(self.log.read_text().splitlines()[0])
        self.assertEqual(logged["videos"][0]["caption"], long)

    def test_tool_error_goes_back_to_claude(self):
        with mock.patch.object(tiktok_web, "page", side_effect=tiktok_web.WebError("bị chặn")):
            out = self.call("tiktok_page", {"url": "https://www.tiktok.com/@k/video/5"})
        self.assertTrue(out["isError"])
        self.assertIn("bị chặn", out["content"][0]["text"])
        self.assertEqual(json.loads(self.log.read_text())["error"], "bị chặn")
        self.assertTrue(self.call("rm_rf", {})["isError"])

    def test_stdio_server_answers(self):
        msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
        r = subprocess.run([sys.executable, "-m", "gami.browser_mcp"], input="\n".join(map(json.dumps, msgs)) + "\n",
                           capture_output=True, text=True, timeout=60, cwd=REPO)
        replies = [json.loads(ln) for ln in r.stdout.splitlines()]
        self.assertEqual([m["id"] for m in replies], [1, 2])
        self.assertEqual(len(replies[1]["result"]["tools"]), 2)


# ---------------------------------------------------------------- web_check
class WebCheckCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="gami-webcheck-test-"))
        cls.patches = [mock.patch.object(db, "DB_PATH", cls.tmp / "gami.db"),
                       mock.patch.object(db, "MEDIA_DIR", cls.tmp / "media"),
                       mock.patch.object(db, "THUMB_DIR", cls.tmp / "thumbs"),
                       mock.patch.object(web_check, "WORK_DIR", cls.tmp / "web_check")]
        for p in cls.patches:
            p.start()
        db.init()
        db.execute("INSERT INTO devices(serial, hub) VALUES ('HUB1', 'hub1'), ('MAC1', '')")
        acc = "INSERT INTO accounts(device_serial, platform, username, jitter_min, created_at) VALUES (?, ?, ?, 0, ?)"
        cls.tt = db.execute(acc, "HUB1", "tiktok", "kenh1", db.now())
        cls.studio = db.execute(acc, "HUB1", "studio_island", "kenh1", db.now())     # cùng kênh, tài khoản khác
        cls.fb = db.execute(acc, "HUB1", "facebook", "Trang FB", db.now())
        cls.mac = db.execute(acc, "MAC1", "tiktok", "kenh2", db.now())

    @classmethod
    def tearDownClass(cls):
        for p in cls.patches:
            p.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        db.execute("DELETE FROM posts")
        db.execute("DELETE FROM day_reports")
        self.started = datetime.now() - timedelta(minutes=14)

    def post(self, account=None, status="unverified", visibility="public", caption="Mèo ngủ trưa #meo", **extra):
        cols = {**dict(account_id=account or self.tt, video_path="/tmp/v.mp4", video_name="v.mp4", caption=caption,
                       visibility=visibility, action="post", status=status, started_at=iso(self.started),
                       finished_at=iso(self.started + timedelta(minutes=4)), result_detail="sau 180s không thấy",
                       created_at=db.now(), updated_at=db.now()), **extra}
        return db.execute(f"INSERT INTO posts({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", *cols.values())

    def get(self, pid):
        return db.row("SELECT * FROM posts WHERE id = ?", pid)


class CheckTest(WebCheckCase):
    def pending(self, **kw):
        pid = self.post(web_check_status="pending", web_check_at=db.now(), **kw)
        return pid

    def fake_claude(self, verdict, videos=(), error="", side=None):
        """`claude -p` giả: ghi kết quả 'trình duyệt' vào log như browser_mcp rồi trả verdict."""
        def run(prompt, browser_log, cwd):
            self.prompt = prompt
            if side:
                side()
            with open(browser_log, "a") as f:
                f.write(json.dumps({"tool": "tiktok_profile_videos", "error": error, "videos": list(videos)}) + "\n")
            if isinstance(verdict, Exception):
                raise verdict
            return verdict
        return mock.patch.object(web_check, "run_claude", side_effect=run)

    def video(self, vid, minutes_after_start=2, caption="Mèo ngủ trưa #meo"):
        return {"id": vid, "url": f"https://www.tiktok.com/@kenh1/video/{vid}", "caption": caption,
                "posted_at": iso(self.started + timedelta(minutes=minutes_after_start))}

    def test_found_marks_verified_with_link(self):
        pid = self.pending()
        v = self.video("777")
        with self.fake_claude({"found": True, "video_url": v["url"] + "?lang=vi", "profile_read": True,
                               "reason": "Caption khớp, đăng 09:02"}, [v]):
            self.assertEqual(web_check.check(pid), "found")
        p = self.get(pid)
        self.assertEqual((p["status"], p["web_check_status"], p["video_url"]), ("verified", "found", v["url"]))
        self.assertIn("Claude kiểm tra trên web: bài đã lên — Caption khớp", p["result_detail"])
        self.assertIn("ghi nhận lúc chạy: sau 180s không thấy", p["result_detail"])
        self.assertIn("@kenh1", self.prompt)
        self.assertIn("Mèo ngủ trưa #meo", self.prompt)

    def test_not_found_keeps_manual_check_with_reason(self):
        pid = self.pending()
        with self.fake_claude({"found": False, "video_url": "", "profile_read": True,
                               "reason": "Trang có 14 video, không video nào khớp caption"}, [self.video("1", -600)]):
            self.assertEqual(web_check.check(pid), "not_found")
        p = self.get(pid)
        self.assertEqual((p["status"], p["web_check_status"]), ("unverified", "not_found"))
        self.assertEqual(p["web_check_detail"], "Trang có 14 video, không video nào khớp caption")

    def test_profile_unreadable_is_error(self):
        pid = self.pending()
        with self.fake_claude({"found": False, "video_url": "", "profile_read": False, "reason": ""},
                              error="TikTok đòi xác minh (captcha)"):
            self.assertEqual(web_check.check(pid), "error")
        p = self.get(pid)
        self.assertEqual((p["status"], p["web_check_detail"]), ("unverified", "TikTok đòi xác minh (captcha)"))

    def test_claude_link_must_come_from_the_browser(self):
        pid = self.pending()
        with self.fake_claude({"found": True, "video_url": "https://www.tiktok.com/@kenh1/video/999",
                               "profile_read": True, "reason": "thấy"}, [self.video("777")]):
            self.assertEqual(web_check.check(pid), "error")
        p = self.get(pid)
        self.assertEqual((p["status"], p["video_url"]), ("unverified", ""))
        self.assertIn("không có trong trang đã đọc", p["web_check_detail"])

    def test_video_older_than_the_run_is_rejected(self):
        pid = self.pending()
        old = self.video("555", minutes_after_start=-60)
        with self.fake_claude({"found": True, "video_url": old["url"], "profile_read": True, "reason": "khớp"}, [old]):
            self.assertEqual(web_check.check(pid), "not_found")
        self.assertIn("trước lúc chạy bài", self.get(pid)["web_check_detail"])

    def test_video_taken_by_another_post_of_same_channel(self):
        v = self.video("777")
        other = self.post(self.studio, status="verified", video_url=v["url"])
        pid = self.pending()
        with self.fake_claude({"found": True, "video_url": v["url"], "profile_read": True, "reason": "khớp"}, [v]):
            self.assertEqual(web_check.check(pid), "not_found")
        self.assertIn(f"bài #{other}", self.get(pid)["web_check_detail"])
        self.assertIn(v["url"], self.prompt)       # Claude được báo trước link đã gắn

    def test_claude_failure_is_recorded(self):
        pid = self.pending()
        with self.fake_claude(web_check.CheckError("Claude kiểm tra quá 5 phút")):
            self.assertEqual(web_check.check(pid), "error")
        p = self.get(pid)
        self.assertEqual((p["status"], p["web_check_status"], p["web_check_detail"]),
                         ("unverified", "error", "Claude kiểm tra quá 5 phút"))

    def test_resolved_by_hand_before_check(self):
        pid = self.pending(status="verified")
        with self.fake_claude({"found": True}) as rc:
            self.assertIsNone(web_check.check(pid))
        rc.assert_not_called()
        self.assertEqual(self.get(pid)["web_check_status"], "")

    def test_resolved_by_hand_while_claude_runs(self):
        pid = self.pending()
        v = self.video("777")
        mark = lambda: db.update_post(pid, status="failed", result_detail="Kiểm tra tay: bài không lên")  # noqa: E731
        with self.fake_claude({"found": True, "video_url": v["url"], "profile_read": True, "reason": "khớp"}, [v], side=mark):
            web_check.check(pid)
        p = self.get(pid)
        self.assertEqual((p["status"], p["result_detail"]), ("failed", "Kiểm tra tay: bài không lên"))
        self.assertEqual((p["web_check_status"], p["video_url"]), ("found", v["url"]))

    def test_check_now_runs_once_per_post(self):
        pid = self.post()
        v = self.video("777")
        with self.fake_claude({"found": False, "video_url": "", "profile_read": True, "reason": "không thấy"}, [v]) as rc:
            self.assertEqual(web_check.check_now(pid), "not_found")
            self.assertIsNone(web_check.check_now(pid))         # đã kiểm tra rồi: báo cáo sau không kiểm tra lại
        self.assertEqual(rc.call_count, 1)
        private = self.post(visibility="private")
        with self.fake_claude({"found": True}) as rc:
            self.assertEqual(web_check.check_now(private), "skipped")
        rc.assert_not_called()
        self.assertIn("kiểm tra tay", self.get(private)["web_check_detail"])

    def test_tick_runs_hooks_then_due_checks_and_restart_resumes(self):
        due = self.pending()
        later = self.post(web_check_status="pending", web_check_at=iso(datetime.now() + timedelta(minutes=5)))
        stuck = self.post(web_check_status="running", web_check_at=db.now())
        order = []
        with mock.patch.object(web_check, "check", side_effect=lambda pid: order.append(pid)):
            c = web_check.Checker()
            c.enabled = False
            c.hooks.append(lambda: order.append("hook"))
            c.start()           # 'running' của lần chạy trước → 'pending'
            c.tick()
        self.assertEqual(order[0], "hook")
        self.assertEqual(sorted(order[1:]), sorted([due, stuck]))
        self.assertEqual(self.get(later)["web_check_status"], "pending")


class RunClaudeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gami-claude-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def fake_popen(self, out="", err="", code=0, hang=False):
        test = self

        class P:
            def __init__(self, cmd, **kw):
                test.cmd, test.kw = cmd, kw
                self.pid, self.returncode = 4242, code

            def communicate(self, prompt, timeout=None):
                test.stdin = prompt
                if hang:
                    raise subprocess.TimeoutExpired("claude", timeout)
                return out, err
        return mock.patch.object(web_check.subprocess, "Popen", P)

    def run_it(self):
        return web_check.run_claude("câu hỏi", self.tmp / "b.jsonl", self.tmp)

    def test_structured_output_and_safe_command(self):
        verdict = {"found": True, "video_url": "https://www.tiktok.com/@k/video/1", "profile_read": True, "reason": "ok"}
        out = "cảnh báo\n" + json.dumps({"is_error": False, "result": "", "structured_output": verdict, "num_turns": 3})
        with self.fake_popen(out):
            self.assertEqual(self.run_it(), verdict)
        cmd = self.cmd
        self.assertEqual(cmd[cmd.index("--tools") + 1], "")
        self.assertIn("--strict-mcp-config", cmd)
        self.assertEqual(cmd[cmd.index("--setting-sources") + 1], "")
        self.assertEqual(cmd[cmd.index("--allowedTools") + 1].split(","), web_check.TOOL_NAMES)
        mcp = json.loads(cmd[cmd.index("--mcp-config") + 1])["mcpServers"][web_check.SERVER]
        self.assertEqual(mcp["args"], ["-m", "gami.browser_mcp"])
        self.assertEqual(mcp["env"]["GAMI_BROWSER_LOG"], str(self.tmp / "b.jsonl"))
        self.assertEqual(json.loads(cmd[cmd.index("--json-schema") + 1]), web_check.SCHEMA)
        self.assertEqual(self.kw["env"]["ANTHROPIC_BASE_URL"], "https://api.anthropic.com")
        self.assertTrue(self.kw["start_new_session"])
        self.assertEqual(self.stdin, "câu hỏi")

    def test_result_text_fallback(self):
        verdict = {"found": False, "video_url": "", "profile_read": True, "reason": "không thấy"}
        with self.fake_popen(json.dumps({"is_error": False, "result": json.dumps(verdict)})):
            self.assertEqual(self.run_it(), verdict)

    def test_errors(self):
        cases = [(dict(out=json.dumps({"is_error": True, "result": "Not logged in"})), "Not logged in"),
                 (dict(out="", err="command not found", code=127), "command not found"),
                 (dict(out=json.dumps({"is_error": False, "result": "tôi nghĩ là có"})), "không đúng mẫu")]
        for kw, want in cases:
            with self.subTest(want=want), self.fake_popen(**kw), self.assertRaisesRegex(web_check.CheckError, want):
                self.run_it()

    def test_timeout_stops_process_group(self):
        with self.fake_popen(hang=True), mock.patch.object(web_check, "_killpg") as kill, \
                self.assertRaisesRegex(web_check.CheckError, "quá"):
            self.run_it()
        kill.assert_called_once()


class WorkerAndApiTest(WebCheckCase):
    def run_post(self, account, serial, result=None, error=None):
        poster = mock.Mock(pressed_publish=True)
        poster.snapshot.return_value = ""
        if error:
            poster.run.side_effect = error
        else:
            poster.run.return_value = result
        pid = self.post(account, status="scheduled")
        with mock.patch.object(worker_mod, "make_poster", return_value=poster):
            worker_mod.Worker().run_post(db.row("SELECT p.*, a.device_serial, a.platform, a.username FROM posts p "
                                                "JOIN accounts a ON a.id = p.account_id WHERE p.id = ?", pid))
        return self.get(pid)

    def test_worker_leaves_check_for_the_day_report(self):
        # Không còn lượt kiểm tra 10 phút sau khi đăng: bài chờ báo cáo cuối ngày
        res = SimpleNamespace(status="unverified", detail="sau 180s không thấy", screenshot="")
        p = self.run_post(self.tt, "HUB1", res)
        self.assertEqual((p["status"], p["web_check_status"], p["web_check_at"]), ("unverified", "", None))
        p = self.run_post(self.tt, "HUB1", error=RuntimeError("rớt USB sau khi bấm Đăng"))
        self.assertEqual((p["status"], p["web_check_status"]), ("unverified", ""))

    def test_manual_request(self):
        pid = self.post(self.mac)           # bài không qua hub vẫn nhờ Claude kiểm tra tay được
        with mock.patch.object(web_check.checker, "enabled", True), \
                mock.patch.object(web_check.checker, "wake") as wake:
            self.assertEqual(web_check.request_check(pid), {"ok": True})
            wake.assert_called_once()
            p = self.get(pid)
            self.assertEqual(p["web_check_status"], "pending")
            db.update_post(pid, web_check_status="running")
            with self.assertRaises(HTTPException) as e:
                web_check.request_check(pid)
            self.assertEqual(e.exception.detail, "Claude đang kiểm tra bài này")
            for kw, want in ((dict(status="verified"), "Chỉ dùng"), (dict(visibility="private"), "Riêng tư"),
                             (dict(account=self.fb), "chỉ kiểm tra được bài TikTok")):
                with self.subTest(want=want), self.assertRaises(HTTPException) as e:
                    web_check.request_check(self.post(**kw))
                self.assertIn(want, e.exception.detail)
        with mock.patch.object(web_check.checker, "enabled", False), self.assertRaises(HTTPException) as e:
            web_check.request_check(self.post())
        self.assertIn("đang tắt", e.exception.detail)

    def test_manual_resolve_cancels_pending_check(self):
        pid = self.post(web_check_status="pending", web_check_at=db.now())
        server.resolve_post(pid, {"ok": True})
        p = self.get(pid)
        self.assertEqual((p["status"], p["web_check_status"]), ("verified", ""))


class DayReportTest(WebCheckCase):
    NOW = datetime(2026, 11, 3, 23, 30, 5)

    def setUp(self):
        super().setUp()
        for target, attr, val in ((day_report, "REPORT_AT", "23:30"), (day_report, "NOTIFY", False),
                                  (day_report, "STARTED", datetime(2026, 11, 3, 8, 0)), (day_report, "_requested", False)):
            p = mock.patch.object(target, attr, val)
            p.start()
            self.addCleanup(p.stop)

    def at(self, minutes_before_now, **kw):
        """Bài chạy xong `minutes_before_now` phút trước 23:30 hôm nay."""
        done = self.NOW - timedelta(minutes=minutes_before_now)
        return self.post(started_at=iso(done - timedelta(minutes=3)), finished_at=iso(done), **kw)

    def report(self, rid):
        r = db.row("SELECT * FROM day_reports WHERE id = ?", rid)
        return {**r, "items": json.loads(r["items"]), "summary": json.loads(r["summary"])}

    def test_slots(self):
        self.assertEqual(day_report.last_slot(datetime(2026, 11, 3, 10, 0)), datetime(2026, 11, 2, 23, 30))
        self.assertEqual(day_report.last_slot(datetime(2026, 11, 3, 23, 45)), datetime(2026, 11, 3, 23, 30))
        with mock.patch.object(day_report, "REPORT_AT", "25:99"):
            self.assertEqual(day_report.last_slot(datetime(2026, 11, 3, 23, 45)), datetime(2026, 11, 3, 23, 30))

    def test_due_rules(self):
        # lần đầu: chỉ khi tới giờ báo cáo trong lúc app đang chạy
        self.assertTrue(day_report.due(self.NOW))
        with mock.patch.object(day_report, "STARTED", datetime(2026, 11, 3, 23, 40)):
            self.assertFalse(day_report.due(datetime(2026, 11, 4, 8, 0)))
        ins = "INSERT INTO day_reports(status, since, until, created_at) VALUES ('done', '', '', ?)"
        db.execute(ins, "2026-11-03T23:30:07")
        self.assertFalse(day_report.due(datetime(2026, 11, 3, 23, 50)))
        self.assertTrue(day_report.due(datetime(2026, 11, 4, 23, 30)))
        # app tắt lúc 23:30 hôm sau: bật lại sáng ngày kia thì chạy bù
        with mock.patch.object(day_report, "STARTED", datetime(2026, 11, 5, 8, 0)):
            self.assertTrue(day_report.due(datetime(2026, 11, 5, 8, 0, 30)))

    def test_run_checks_hanging_posts_and_lists_what_needs_work(self):
        found = self.at(60)
        not_found = self.at(50)
        private = self.at(40, visibility="private")
        checked_before = self.at(70, web_check_status="not_found", web_check_detail="Trang có 3 video, không khớp")
        old_hanging = self.post(started_at="2026-11-01T20:00:00", finished_at="2026-11-01T20:04:00")
        too_fresh = self.at(5)
        failed = self.at(30, status="failed", last_error="Không thấy nút Đăng")
        old_failed = self.post(status="failed", started_at="2026-11-02T10:00:00", finished_at="2026-11-02T10:04:00")
        self.at(90, status="verified")
        self.at(80, status="verified", action="tiktok_draft")

        def claude(prompt, browser_log, cwd):
            pid = int(prompt.split("Bài #")[1].split(":")[0])
            p = self.get(pid)
            v = {"id": str(pid), "url": f"https://www.tiktok.com/@kenh1/video/{pid}", "caption": p["caption"],
                 "posted_at": p["finished_at"]}
            with open(browser_log, "a") as f:
                f.write(json.dumps({"tool": "tiktok_profile_videos", "error": "", "videos": [v]}) + "\n")
            if pid == found:
                return {"found": True, "video_url": v["url"], "profile_read": True, "reason": "Caption khớp"}
            return {"found": False, "video_url": "", "profile_read": True, "reason": "Không video nào khớp"}

        prev = db.execute("INSERT INTO day_reports(status, since, until, created_at) VALUES ('done', ?, ?, ?)",
                          "2026-11-02T23:20:00", "2026-11-02T23:20:05", "2026-11-02T23:30:05")
        with mock.patch.object(web_check, "run_claude", side_effect=claude) as rc, \
                mock.patch.object(day_report, "notify") as notify:
            rid = day_report.run(self.NOW)
        checked = sorted(int(c.args[0].split("Bài #")[1].split(":")[0]) for c in rc.call_args_list)
        self.assertEqual(checked, sorted([found, not_found, old_hanging]))     # mỗi bài chưa kiểm tra: 1 lần
        r = self.report(rid)
        self.assertNotEqual(rid, prev)
        self.assertEqual((r["status"], r["since"], r["until"]), ("done", "2026-11-02T23:20:05", "2026-11-03T23:20:05"))
        kinds = {(i["post_id"], i["kind"]) for i in r["items"]}
        self.assertEqual(kinds, {(found, "found"), (not_found, "unverified"), (private, "unverified"),
                                 (checked_before, "unverified"), (old_hanging, "unverified"), (failed, "failed")})
        detail = {i["post_id"]: i["detail"] for i in r["items"]}
        self.assertIn("Riêng tư", detail[private])
        self.assertEqual(detail[checked_before], "Trang có 3 video, không khớp")
        self.assertEqual(detail[failed], "Không thấy nút Đăng")
        self.assertEqual(r["summary"], {"posted": 2, "found": 1, "unverified": 4, "failed": 1})
        self.assertEqual(self.get(found)["status"], "verified")
        self.assertEqual(self.get(too_fresh)["web_check_status"], "")          # để báo cáo hôm sau
        self.assertNotIn(old_failed, detail)
        notify.assert_called_once_with(r["summary"])

    def test_first_report_and_message(self):
        failed = self.at(60 * 20, status="failed", last_error="lỗi")
        older = self.at(60 * 30, status="failed", last_error="lỗi cũ")
        with mock.patch.object(web_check, "run_claude") as rc:
            r = self.report(day_report.run(self.NOW))
        rc.assert_not_called()
        self.assertEqual([i["post_id"] for i in r["items"]], [failed])           # báo cáo đầu: bài lỗi trong 24 giờ
        self.assertNotIn(older, [i["post_id"] for i in r["items"]])
        self.assertEqual(day_report.message(r["summary"]), "0 bài đã đăng, 1 bài cần xử lý")
        self.assertEqual(day_report.message({"posted": 5, "found": 2, "unverified": 0, "failed": 0}),
                         "5 bài đã đăng (Claude xác nhận 2), không có bài nào cần xử lý")

    def test_notify_passes_text_as_argument(self):
        with mock.patch.object(day_report, "NOTIFY", True), mock.patch.object(day_report.subprocess, "run") as run:
            day_report.notify({"posted": 1, "found": 0, "unverified": 1, "failed": 0})
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[0], "osascript")
        self.assertEqual(cmd[-1], "1 bài đã đăng, 1 bài cần xử lý")
        self.assertNotIn("1 bài cần xử lý", " ".join(cmd[1:-1]))

    def test_start_tick_and_api(self):
        db.execute("INSERT INTO day_reports(status, since, until, created_at) VALUES ('running', '', '', ?)", db.now())
        hooks = []
        with mock.patch.object(web_check.checker, "hooks", hooks):
            day_report.start()
            day_report.start()
        self.assertEqual(hooks, [day_report.tick])
        self.assertIsNone(day_report.latest())                     # báo cáo dở dang khi app tắt: bỏ
        with mock.patch.object(web_check.checker, "enabled", True), \
                mock.patch.object(web_check.checker, "wake") as wake, \
                mock.patch.object(day_report, "run") as run, \
                mock.patch.object(day_report, "due", return_value=False):
            day_report.tick()
            run.assert_not_called()
            self.assertEqual(day_report.request_run(), {"ok": True})
            wake.assert_called_once()
            day_report.tick()
            day_report.tick()
            run.assert_called_once()                               # bấm 1 lần chạy 1 lần
        with mock.patch.object(web_check.checker, "enabled", False), self.assertRaises(HTTPException) as e:
            day_report.request_run()
        self.assertIn("đang tắt", e.exception.detail)
        with mock.patch.object(web_check, "run_claude"):
            rid = day_report.run(self.NOW)
        b = day_report.brief()
        self.assertEqual((b["at"], b["latest"]["id"], b["latest"]["seen_at"]), ("23:30", rid, None))
        self.assertIsInstance(b["latest"]["items"], list)
        self.assertEqual(day_report.mark_seen(rid), {"ok": True})
        self.assertIsNotNone(day_report.latest()["seen_at"])
        with self.assertRaises(HTTPException):
            day_report.mark_seen(rid + 99)
        db.execute("UPDATE day_reports SET status = 'running' WHERE id = ?", rid)
        with mock.patch.object(web_check.checker, "enabled", True), self.assertRaises(HTTPException) as e:
            day_report.request_run()
        self.assertEqual(e.exception.detail, "Báo cáo đang chạy")


if __name__ == "__main__":
    unittest.main()
