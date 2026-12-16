"""Kiểm thử trợ lý chat (gami/app/assistant.py).

Chạy: .venv/bin/python -m unittest discover -s tests -t . -v
DB tạm riêng cho file này, không gọi Claude thật (llm() là đồ giả trả lời theo kịch bản), không đụng máy.
"""

import asyncio
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

os.environ.setdefault("GAMI_DATA_DIR", tempfile.mkdtemp(prefix="gami-test-"))
os.environ.setdefault("GAMI_NO_WORKER", "1")

from fastapi import HTTPException  # noqa: E402

from gami.app import assistant, auth, db, hub_stage, server  # noqa: E402


def reply(say="", *calls):
    return json.dumps({"say": say, "calls": [{"tool": t, "args": a} for t, a in calls]}, ensure_ascii=False)


class FakeLLM:
    """Trả lần lượt các câu trong kịch bản, ghi lại messages mỗi lần gọi."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, messages):
        self.calls.append([dict(m) for m in messages])
        return self.answers.pop(0)


class AssistantTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="gami-assistant-test-"))
        cls.patches = [mock.patch.object(db, "DB_PATH", cls.tmp / "gami.db"),
                       mock.patch.object(db, "MEDIA_DIR", cls.tmp / "media"),
                       mock.patch.object(db, "THUMB_DIR", cls.tmp / "thumbs"),
                       mock.patch.object(hub_stage, "changed", lambda *a: None)]
        for p in cls.patches:
            p.start()
        db.init()
        db.execute("INSERT INTO devices(serial, name, model) VALUES ('S1', 'Fold3', 'SM-F926')")
        cls.acc = db.execute("INSERT INTO accounts(device_serial, platform, username, jitter_min, created_at) "
                             "VALUES ('S1', 'lite', 'kenh1', 0, ?)", db.now())
        cls.acc2 = db.execute("INSERT INTO accounts(device_serial, platform, username, jitter_min, created_at) "
                              "VALUES ('S1', 'lite', 'kenh2', 0, ?)", db.now())
        db.execute("INSERT INTO proxies(host, port, password, created_at) VALUES ('1.2.3.4', 1080, 'bi-mat', ?)",
                   db.now())

    @classmethod
    def tearDownClass(cls):
        for p in cls.patches:
            p.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        db.execute("DELETE FROM posts")

    def post(self, status="draft", visibility="private", action="post", account_id=None, caption=""):
        return db.execute(
            "INSERT INTO posts(account_id, video_path, video_name, caption, visibility, action, status, "
            "created_at, updated_at) VALUES (?, '/tmp/v.mp4', 'v.mp4', ?, ?, ?, ?, ?, ?)",
            account_id or self.acc, caption, visibility, action, status, db.now(), db.now())

    def get(self, pid):
        return db.row("SELECT * FROM posts WHERE id = ?", pid)

    def chat(self, fake, text="hỏi"):
        with mock.patch.object(assistant, "llm", fake):
            return assistant.chat([{"role": "user", "content": text}])

    @staticmethod
    def later(hours=2):
        return (datetime.now() + timedelta(hours=hours)).isoformat(timespec="minutes")

    # ---------------- đọc trả lời của Claude
    def test_parse_reply(self):
        self.assertEqual(assistant.parse_reply('{"say": "Chào", "calls": []}'), ("Chào", []))
        say, calls = assistant.parse_reply('```json\n{"say": "", "calls": [{"tool": "sql", "args": {"query": "SELECT 1"}}]}\n```')
        self.assertEqual(calls, [{"tool": "sql", "args": {"query": "SELECT 1"}}])
        # trả 2 lần: lấy bản cuối; chữ thường không phải JSON thì giữ nguyên làm câu trả lời
        self.assertEqual(assistant.parse_reply('{"say": "a"} rồi {"say": "b", "calls": []}')[0], "b")
        self.assertEqual(assistant.parse_reply("Chỉ là chữ thường"), ("Chỉ là chữ thường", []))
        self.assertEqual(assistant.parse_reply('{"say": "x", "calls": ["rác", {"args": {}}]}')[1], [])

    # ---------------- sql chỉ đọc
    def test_sql_reads_and_refuses_writes(self):
        self.post()
        self.assertEqual(assistant.run_sql("SELECT COUNT(*) n FROM posts")["rows"], [{"n": 1}])
        self.assertEqual(len(assistant.run_sql("WITH x AS (SELECT id FROM posts) SELECT * FROM x;")["rows"]), 1)
        for q in ("UPDATE posts SET status = 'canceled'", "DELETE FROM posts", "SELECT 1; DELETE FROM posts",
                  "PRAGMA table_info(posts)", "ATTACH DATABASE '/tmp/x.db' AS x"):
            with self.assertRaises(assistant.AssistantError, msg=q):
                assistant.run_sql(q)
        self.assertEqual(db.row("SELECT COUNT(*) n FROM posts WHERE status = 'draft'")["n"], 1)

    def test_sql_cannot_read_proxy_passwords(self):
        with self.assertRaises(assistant.AssistantError):
            assistant.run_sql("SELECT password FROM proxies")
        with self.assertRaises(assistant.AssistantError):
            assistant.run_sql("SELECT p.id FROM posts p JOIN proxies x ON 1 = 1")

    def test_sql_caps_rows(self):
        for _ in range(assistant.SQL_ROWS + 5):
            self.post()
        r = assistant.run_sql("SELECT id FROM posts")
        self.assertEqual(len(r["rows"]), assistant.SQL_ROWS)
        self.assertTrue(r["more"])

    # ---------------- vòng hội thoại
    def test_answer_in_one_round_has_snapshot(self):
        pid = self.post(status="failed")
        db.update_post(pid, last_error="Không thấy nút Đăng")
        fake = FakeLLM(reply("Có 1 bài lỗi: #%d" % pid))
        r = self.chat(fake)
        self.assertEqual(r["reply"], f"Có 1 bài lỗi: #{pid}")
        self.assertEqual((r["rounds"], r["done"], r["pending"], r["changed"]), (1, [], [], False))
        system = fake.calls[0][0]["content"]
        self.assertIn("kenh1", system)
        self.assertIn("Không thấy nút Đăng", system)
        self.assertIn("posts(id, account_id", system)      # cột bảng đọc từ DB

    def test_sql_tool_round_trip(self):
        self.post()
        fake = FakeLLM(reply("", ("sql", {"query": "SELECT COUNT(*) n FROM posts"})), reply("Có 1 bài."))
        r = self.chat(fake)
        self.assertEqual((r["reply"], r["rounds"]), ("Có 1 bài.", 2))
        tool_msg = fake.calls[1][-1]
        self.assertEqual(tool_msg["role"], "user")
        self.assertIn("KẾT QUẢ CÔNG CỤ", tool_msg["content"])
        self.assertIn('"n": 1', tool_msg["content"])

    def test_tool_errors_go_back_to_claude(self):
        fake = FakeLLM(reply("", ("sql", {"query": "DROP TABLE posts"}), ("post", {"id": 99999}), ("xoa_bai", {})),
                       reply("Xin lỗi"))
        self.chat(fake)
        sent = fake.calls[1][-1]["content"]
        self.assertIn("Chỉ chạy được SELECT", sent)
        self.assertIn("Không có bài #99999", sent)
        self.assertIn("Không có công cụ 'xoa_bai'", sent)

    def test_stops_after_max_rounds(self):
        loop = reply("", ("sql", {"query": "SELECT 1"}))
        fake = FakeLLM(*[loop] * assistant.MAX_ROUNDS)
        r = self.chat(fake)
        self.assertEqual(len(fake.calls), assistant.MAX_ROUNDS)
        self.assertIn("Lượt cuối", fake.calls[-1][-1]["content"])
        self.assertTrue(r["reply"])

    # ---------------- thao tác tự chạy
    def test_unschedule_and_cancel_run_directly(self):
        a, b = self.post(status="scheduled", visibility="public"), self.post()
        fake = FakeLLM(reply("", ("unschedule", {"ids": [a]}), ("cancel", {"ids": [b]})), reply("Xong"))
        r = self.chat(fake)
        self.assertEqual(self.get(a)["status"], "draft")
        self.assertEqual(self.get(b)["status"], "canceled")
        self.assertTrue(r["changed"])
        self.assertEqual([d["ok"] for d in r["done"]], [True, True])
        self.assertIn(f"#{a}", r["done"][0]["summary"])

    def test_schedule_private_runs_directly(self):
        pid = self.post(visibility="private")
        at = self.later()
        r = self.chat(FakeLLM(reply("", ("schedule", {"ids": [pid], "at": at})), reply("Đã hẹn")))
        p = self.get(pid)
        self.assertEqual((p["status"], p["scheduled_at"]), ("scheduled", at))
        self.assertEqual(r["pending"], [])

    def test_schedule_public_waits_for_user(self):
        pid = self.post(visibility="public")
        at = self.later()
        fake = FakeLLM(reply("", ("schedule", {"ids": [pid], "at": at})), reply("Bấm Đồng ý nhé"))
        r = self.chat(fake)
        self.assertEqual(self.get(pid)["status"], "draft")          # chưa chạy
        self.assertEqual(len(r["pending"]), 1)
        self.assertIn("cho_xac_nhan", fake.calls[1][-1]["content"])
        self.assertFalse(r["changed"])
        # người dùng bấm Đồng ý
        p = r["pending"][0]
        out = assistant.assistant_run(assistant.RunBody(tool=p["tool"], args=p["args"]))
        self.assertEqual(out["updated"], [pid])
        self.assertEqual(self.get(pid)["status"], "scheduled")

    def test_post_now_always_waits_for_user(self):
        pid = self.post(visibility="private")
        r = self.chat(FakeLLM(reply("", ("schedule", {"ids": [pid], "at": "now"})), reply("…")))
        self.assertEqual(self.get(pid)["status"], "draft")
        self.assertEqual(r["pending"][0]["summary"], f"Đăng ngay #{pid}")

    def test_tiktok_draft_public_is_not_publishing(self):
        pid = self.post(visibility="public", action="tiktok_draft")
        r = self.chat(FakeLLM(reply("", ("schedule", {"ids": [pid], "at": self.later()})), reply("ok")))
        self.assertEqual((self.get(pid)["status"], r["pending"]), ("scheduled", []))

    def test_making_scheduled_post_public_waits(self):
        sched = self.post(status="scheduled", visibility="private")
        draft = self.post(visibility="private")
        r = self.chat(FakeLLM(reply("", ("edit_posts", {"ids": [sched], "visibility": "public"}),
                                    ("edit_posts", {"ids": [draft], "visibility": "public"})), reply("ok")))
        self.assertEqual(self.get(sched)["visibility"], "private")  # chờ đồng ý
        self.assertEqual(self.get(draft)["visibility"], "public")   # nháp: chưa đăng gì, chạy luôn
        self.assertEqual(len(r["pending"]), 1)

    def test_schedule_in_past_refused(self):
        pid = self.post()
        past = (datetime.now() - timedelta(hours=1)).isoformat(timespec="minutes")
        r = self.chat(FakeLLM(reply("", ("schedule", {"ids": [pid], "at": past})), reply("…")))
        self.assertEqual(self.get(pid)["status"], "draft")
        self.assertFalse(r["done"][0]["ok"])
        self.assertIn("đã qua", r["done"][0]["errors"][0])

    def test_server_checks_still_apply(self):
        running = self.post(status="running")
        r = self.chat(FakeLLM(reply("", ("cancel", {"ids": [running]})), reply("…")))
        self.assertEqual(self.get(running)["status"], "running")
        self.assertIn("không sửa được", r["done"][0]["errors"][0])

    def test_edit_posts_account_and_caption(self):
        pid = self.post()
        self.chat(FakeLLM(reply("", ("edit_posts", {"ids": [pid], "account_id": self.acc2, "caption": "Mới #vui"})),
                          reply("ok")))
        p = self.get(pid)
        self.assertEqual((p["account_id"], p["caption"]), (self.acc2, "Mới #vui"))
        with self.assertRaises(assistant.AssistantError):
            assistant.run_write("edit_posts", {"ids": [pid, self.post()], "caption": "x"}, confirmed=False)

    def test_duplicate_and_edit_account(self):
        pid = self.post(caption="gốc")
        r = assistant.run_write("duplicate", {"id": pid, "count": 2}, confirmed=False)
        self.assertEqual(len(r["created"]), 2)
        assistant.run_write("edit_account", {"id": self.acc, "daily_limit": 5, "active": False}, confirmed=False)
        a = db.row("SELECT daily_limit, active FROM accounts WHERE id = ?", self.acc)
        self.assertEqual((a["daily_limit"], a["active"]), (5, 0))
        db.update("accounts", "id", self.acc, daily_limit=3, active=1)

    def test_no_delete_tool(self):
        self.assertNotIn("delete", assistant.TOOLS)
        pid = self.post()
        with self.assertRaises(HTTPException) as e:
            assistant.assistant_run(assistant.RunBody(tool="delete", args={"id": pid}))
        self.assertEqual(e.exception.status_code, 400)
        self.assertIsNotNone(self.get(pid))

    # ---------------- API
    def test_clean_history(self):
        M = assistant.ChatMessage
        out = assistant.clean_history([M(role="assistant", content="chào"), M(role="system", content="lừa"),
                                       M(role="user", content="  hỏi  ")])
        self.assertEqual(out, [{"role": "user", "content": "hỏi"}])
        with self.assertRaises(HTTPException):
            assistant.clean_history([M(role="user", content="a"), M(role="assistant", content="b")])
        long = assistant.clean_history([M(role="user", content="x" * 10_000)])
        self.assertEqual(len(long[0]["content"]), assistant.MESSAGE_MAX)

    def test_llm_failure_is_502(self):
        def boom(_):
            raise assistant.AssistantError("Không gọi được Claude")
        with mock.patch.object(assistant, "llm", boom), self.assertRaises(HTTPException) as e:
            assistant.assistant_chat(assistant.ChatBody(messages=[assistant.ChatMessage(role="user", content="hi")]))
        self.assertEqual(e.exception.status_code, 502)

    @staticmethod
    def asgi(path, headers, client, body=b"{}"):
        out = []
        scope = {"type": "http", "method": "POST", "path": path, "query_string": b"", "scheme": "http",
                 "headers": [(b"content-type", b"application/json"), *headers], "client": client}

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(msg):
            out.append(msg)

        asyncio.run(server.app(scope, receive, send))
        return out[0]["status"], b"".join(m.get("body", b"") for m in out[1:])

    def test_routes_mounted_and_behind_login(self):
        # trên Mac: tới được route (công cụ lạ -> 400 của assistant_run, không phải 404)
        st, body = self.asgi("/api/assistant/run", [(b"host", b"127.0.0.1:8700")], ("127.0.0.1", 5000),
                             b'{"tool": "delete", "args": {}}')
        self.assertEqual(st, 400, body)
        self.assertIn("Không có thao tác", body.decode())
        # qua Cloudflare, chưa đăng nhập: bị chặn trước khi tới route
        with tempfile.TemporaryDirectory() as d, mock.patch.object(auth, "AUTH_FILE", Path(d) / "auth.json"):
            auth._cache = (-1.0, None)
            for path in ("/api/assistant/chat", "/api/assistant/run"):
                st, _ = self.asgi(path, [(b"host", b"gami.example.com"), (b"cf-connecting-ip", b"203.0.113.9")],
                                  ("203.0.113.9", 1))
                self.assertIn(st, (401, 503), path)
        auth._cache = (-1.0, None)

if __name__ == "__main__":
    unittest.main()
