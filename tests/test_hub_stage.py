"""Kiểm thử đẩy sẵn video của bài lên hub (gami/app/hub_stage.py, chế độ "stage_to"/"local" của gami/drive_fetch.py).

Chạy: .venv/bin/python -m unittest discover -s tests -t . -v
DB tạm riêng cho file này, không chạy worker, không đụng hub hay máy thật: `ssh` là script giả chạy lệnh trong một thư
mục nhà tạm, đẩy video vào máy / tải Drive là đồ giả.
"""

import hashlib
import json
import os
import shutil
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("GAMI_DATA_DIR", tempfile.mkdtemp(prefix="gami-test-"))
os.environ.setdefault("GAMI_NO_WORKER", "1")

from gami import drive, drive_fetch, hub  # noqa: E402
from gami.app import db, hub_stage, server, watermarks  # noqa: E402
from gami.app import worker as worker_mod  # noqa: E402
from gami.tiktok import DEVICE_DIR  # noqa: E402

HUB = hub.Hub("hub1", "127.0.0.1:15037", ssh="hub1")
TARGET_HUB = hub_stage.target_hub       # bản thật (StagerTest patch hub_stage.target_hub)
FID = "1AbCdEfGhIjKlMnOpQrStUvWxYz012345"

# `ssh [tuỳ chọn] host lệnh` giả: chạy lệnh cuối bằng sh trong thư mục nhà giả của hub
FAKE_SSH = """#!/bin/sh
[ -n "$FAKE_SSH_DOWN" ] && { echo "ssh: connect to host hub1: Connection refused" >&2; exit 255; }
for a; do cmd="$a"; done
cd "$FAKE_HUB_HOME" && exec sh -c "$cmd"
"""
# md5sum của coreutils (macOS không có sẵn); FAKE_BAD_MD5 = giả file trên hub bị hỏng
FAKE_MD5SUM = """#!/usr/bin/env python3
import hashlib, os, sys
d = hashlib.md5(sys.stdin.buffer.read()).hexdigest()
print(("0" * 32 if os.environ.get("FAKE_BAD_MD5") else d) + "  -")
"""


def iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


class FakeHubCase(unittest.TestCase):
    """`ssh` và `md5sum` giả đứng đầu PATH, thư mục nhà của hub là thư mục tạm."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gami-stage-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        bindir, self.home = self.tmp / "bin", self.tmp / "home"
        bindir.mkdir()
        self.home.mkdir()
        for name, body in (("ssh", FAKE_SSH), ("md5sum", FAKE_MD5SUM)):
            (bindir / name).write_text(body)
            (bindir / name).chmod(0o755)
        env = mock.patch.dict(os.environ, {"PATH": f"{bindir}:{os.environ['PATH']}", "FAKE_HUB_HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        self.stage_dir = self.home / hub_stage.STAGE_DIR


class UploadTest(FakeHubCase):
    def test_upload_writes_file_and_checks_md5(self):
        src = self.tmp / "a.mp4"
        src.write_bytes(os.urandom(3 * hub_stage.CHUNK + 123))
        seen = []
        n = hub_stage.upload(HUB, src, "p1_abc.mp4", lambda done, total: seen.append((done, total)))
        self.assertEqual(n, src.stat().st_size)
        self.assertEqual((self.stage_dir / "p1_abc.mp4").read_bytes(), src.read_bytes())
        self.assertFalse((self.stage_dir / "p1_abc.mp4.part").exists())
        self.assertEqual(seen[-1], (n, n))

    def test_md5_mismatch_removes_file(self):
        src = self.tmp / "a.mp4"
        src.write_bytes(b"video")
        with mock.patch.dict(os.environ, {"FAKE_BAD_MD5": "1"}), \
                self.assertRaisesRegex(hub_stage.StageError, "md5"):
            hub_stage.upload(HUB, src, "p1_abc.mp4")
        self.assertEqual(list(self.stage_dir.iterdir()), [])

    def test_hub_unreachable(self):
        src = self.tmp / "a.mp4"
        src.write_bytes(b"video")
        with mock.patch.dict(os.environ, {"FAKE_SSH_DOWN": "1"}), \
                self.assertRaisesRegex(hub_stage.StageError, "Không SSH được vào hub hub1"):
            hub_stage.upload(HUB, src, "p1_abc.mp4")

    def test_remove_skips_unsafe_names(self):
        self.stage_dir.mkdir(parents=True)
        for n in ("p1_a.mp4", "p1_a.mp4.part", "p2_b.mp4"):
            (self.stage_dir / n).write_bytes(b"x")
        (self.home / "keep.txt").write_text("x")
        hub_stage.remove(HUB, "p1_a.mp4", "../keep.txt", "a b", "")
        self.assertEqual(sorted(f.name for f in self.stage_dir.iterdir()), ["p2_b.mp4"])
        self.assertTrue((self.home / "keep.txt").exists())
        hub_stage.remove(HUB, "p9.mp4")         # file không có: không lỗi


class HubScriptTest(unittest.TestCase):
    """Phần chạy trên hub (drive_fetch.main): tải sẵn về ổ hub, đẩy file có sẵn trên hub vào máy."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gami-fetch-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def main(self, **params) -> list[dict]:
        out = []
        with mock.patch.object(drive_fetch, "_emit", side_effect=lambda **kw: out.append(kw)):
            drive_fetch.main(json.dumps(params))
        return out

    def test_stage_to_downloads_and_keeps(self):
        src = self.tmp / "src.mp4"
        src.write_bytes(b"x" * 5000)
        dest = self.tmp / "stage" / "p1_k.mp4"
        out = self.main(url=src.as_uri(), size=5000, md5=hashlib.md5(src.read_bytes()).hexdigest(),
                        stage_to=str(dest))
        self.assertEqual(out[-1], {"ok": True, "bytes": 5000, "md5": hashlib.md5(b"x" * 5000).hexdigest()})
        self.assertEqual(dest.read_bytes(), src.read_bytes())

    def test_local_pushes_and_keeps_file(self):
        local = self.tmp / "p1_k.mp4"
        local.write_bytes(b"video")
        with mock.patch.object(drive_fetch, "_port_open", return_value=True), \
                mock.patch.object(drive_fetch, "_run") as run:
            out = self.main(local=str(local), name="gami_x.mp4", kind="android", serial="R58N",
                            device_dir=DEVICE_DIR, adb_port=5037)
        self.assertTrue(out[-1]["ok"], out)
        self.assertEqual(run.call_args_list[-1].args[0],
                         ["adb", "-s", "R58N", "push", str(local), f"{DEVICE_DIR}/gami_x.mp4"])
        self.assertTrue(local.exists())

    def test_local_missing(self):
        with mock.patch.object(drive_fetch, "_port_open", return_value=True), \
                mock.patch.object(drive_fetch, "_run") as run:
            out = self.main(local=str(self.tmp / "gone.mp4"), name="g.mp4", kind="android", serial="R58N",
                            device_dir=DEVICE_DIR, adb_port=5037)
        run.assert_not_called()
        self.assertEqual((out[-1]["ok"], out[-1]["code"]), (False, "missing"))


class DbCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="gami-stage-db-"))
        cls.patches = [mock.patch.object(db, "DB_PATH", cls.tmp / "gami.db"),
                       mock.patch.object(db, "DATA_DIR", cls.tmp),
                       mock.patch.object(db, "MEDIA_DIR", cls.tmp / "media"),
                       mock.patch.object(db, "THUMB_DIR", cls.tmp / "thumbs")]
        for p in cls.patches:
            p.start()
        db.init()
        db.execute("INSERT INTO devices(serial, hub) VALUES ('S1', 'hub1')")
        cls.acc = db.execute("INSERT INTO accounts(device_serial, platform, username, jitter_min, created_at) "
                             "VALUES ('S1', 'lite', 'kenh1', 0, ?)", db.now())
        cls.video = db.MEDIA_DIR / "goc.mp4"

    @classmethod
    def tearDownClass(cls):
        for p in cls.patches:
            p.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        db.execute("DELETE FROM posts")
        db.update("accounts", "id", self.acc, watermark="", deleted_at=None)
        self.video.write_bytes(b"video-goc")
        p = mock.patch.object(hub, "by_name", side_effect=lambda n: HUB if n == HUB.name else None)
        p.start()
        self.addCleanup(p.stop)

    def add_post(self, status="draft", source="upload", run_at=None, video_path=None, meta=None) -> int:
        return db.execute(
            "INSERT INTO posts(account_id, video_path, video_name, video_meta, caption, visibility, action, source, "
            "status, run_at, attempts, created_at, updated_at) VALUES (?, ?, 'goc.mp4', ?, 'cap', 'private', 'post', "
            "?, ?, ?, 0, '2026-11-01T08:00:00', '2026-11-01T08:00:00')",
            self.acc, video_path or str(self.video), json.dumps(meta or {}), source, status, run_at)

    def post(self, pid: int) -> dict:
        return db.row("SELECT p.*, a.device_serial, a.platform, a.username FROM posts p "
                      "JOIN accounts a ON a.id = p.account_id WHERE p.id = ?", pid)

    def logo_on(self):
        watermarks.logo_dir().mkdir(parents=True, exist_ok=True)
        (watermarks.logo_dir() / "logo.png").write_bytes(b"png")
        db.update("accounts", "id", self.acc, watermark=json.dumps({"on": True, "logo": "logo.png"}))


class StageKeyTest(DbCase):
    def test_key_follows_file_and_logo(self):
        p = self.post(self.add_post(source="link"))
        k1 = hub_stage.stage_key(p)
        self.assertEqual(hub_stage.stage_key(p), k1)
        self.logo_on()
        k2 = hub_stage.stage_key(p)
        self.assertNotEqual(k2, k1)
        db.update("accounts", "id", self.acc, watermark=json.dumps({"on": True, "logo": "logo.png", "opacity": 40}))
        self.assertNotEqual(hub_stage.stage_key(p), k2)
        self.video.write_bytes(b"video-moi-dai-hon")
        self.assertNotIn(hub_stage.stage_key(p), (k1, k2))

    def test_missing_file(self):
        p = self.post(self.add_post(video_path="/khong/co.mp4"))
        with self.assertRaisesRegex(hub_stage.StageError, "Không thấy file"):
            hub_stage.stage_key(p)

    def test_drive_key_and_name(self):
        p = self.post(self.add_post(video_path=f"gdrive:{FID}", meta={"md5": "abc", "name": "a.MOV", "size": 9}))
        k = hub_stage.stage_key(p)
        self.assertEqual(hub_stage._file_name(p, k), f"p{p['id']}_{k}.mov")
        db.execute("UPDATE posts SET video_meta = ? WHERE id = ?", json.dumps({"md5": "def"}), p["id"])
        self.assertNotEqual(hub_stage.stage_key(self.post(p["id"])), k)


class StagerTest(DbCase):
    """Xét từng bài khi có sự kiện (tạo / sửa / đổi trạng thái), không quét định kỳ."""

    def setUp(self):
        super().setUp()
        self.uploads, self.removed = [], []

        def fake_upload(h, src, name, report=None):
            self.uploads.append((h.name, name, Path(src).read_bytes()))
            return Path(src).stat().st_size
        for p in (mock.patch.object(hub_stage, "target_hub", return_value=HUB),
                  mock.patch.object(hub_stage, "upload", side_effect=fake_upload),
                  mock.patch.object(hub_stage, "remove", side_effect=lambda h, *n: self.removed.extend(n)),
                  mock.patch.object(hub_stage, "gc", return_value=0)):
            p.start()
            self.addCleanup(p.stop)
        self.st = hub_stage.Stager()

    def row(self, pid):
        return db.row("SELECT * FROM posts WHERE id = ?", pid)

    def queued(self) -> list:
        out = []
        while not self.st._q.empty():
            out.append(self.st._q.get_nowait())
        return out

    def test_draft_staged_once_without_touching_updated_at(self):
        pid = self.add_post()
        self.assertEqual(self.st.process(pid), "ready")
        r = self.row(pid)
        self.assertEqual((r["stage_status"], r["stage_hub"], r["stage_bytes"]), ("ready", "hub1", 9))
        self.assertTrue(r["stage_file"].startswith(f"p{pid}_") and r["stage_file"].endswith(".mp4"))
        self.assertEqual(r["updated_at"], "2026-11-01T08:00:00")
        self.assertIn("Đã có sẵn trên hub hub1", r["stage_detail"])
        self.assertEqual(self.uploads, [("hub1", r["stage_file"], b"video-goc")])
        self.assertEqual(self.st.process(pid), "skip")      # sửa caption, lên lịch…: không đẩy lại
        self.assertEqual(len(self.uploads), 1)

    def test_changed_video_restaged_and_old_removed(self):
        pid = self.add_post()
        self.st.process(pid)
        old = self.row(pid)["stage_file"]
        time.sleep(0.01)
        self.video.write_bytes(b"video-da-sua")
        self.assertEqual(self.st.process(pid), "ready")
        r = self.row(pid)
        self.assertNotEqual(r["stage_file"], old)
        self.assertIn(old, self.removed)
        self.assertEqual(self.uploads[-1][2], b"video-da-sua")

    def test_finished_canceled_or_unassigned_posts_dropped(self):
        a, b, c = self.add_post(), self.add_post(), self.add_post()
        for pid in (a, b, c):
            self.st.process(pid)
        files = {self.row(pid)["stage_file"] for pid in (a, b, c)}
        db.execute("UPDATE posts SET status = 'posted' WHERE id = ?", a)
        db.execute("UPDATE posts SET status = 'canceled' WHERE id = ?", b)
        db.execute("UPDATE posts SET account_id = NULL WHERE id = ?", c)
        self.assertEqual([self.st.process(pid) for pid in (a, b, c)], ["drop"] * 3)
        self.assertEqual(set(self.removed), files)
        for pid in (a, b, c):
            self.assertEqual((self.row(pid)["stage_status"], self.row(pid)["stage_file"]), ("", ""))
        self.assertEqual(self.st.process(a), "skip")

    def test_running_post_kept(self):
        pid = self.add_post()
        self.st.process(pid)
        db.execute("UPDATE posts SET status = 'running' WHERE id = ?", pid)
        self.assertEqual(self.st.process(pid), "skip")
        self.assertEqual(self.removed, [])

    def test_due_and_overdue_posts_staged(self):
        # vd. bài quá giờ đang chờ giãn cách / máy chưa cắm: vẫn đẩy, cắm lại / tới lượt là chạy ngay
        for run_at in (datetime.now() - timedelta(hours=1), datetime.now() + timedelta(minutes=1)):
            self.assertEqual(self.st.process(self.add_post("scheduled", run_at=iso(run_at))), "ready")

    def test_busy_hub_deferred_until_run_ends(self):
        self.st._thread = mock.Mock()       # coi như luồng nền đang chạy: request() xếp vào hàng đợi
        running = self.add_post("running")
        pid = self.add_post()
        self.assertEqual(self.st.process(pid), "defer")
        self.assertEqual(self.uploads, [])
        db.execute("UPDATE posts SET status = 'posted' WHERE id = ?", running)
        self.st.after_run(running)
        self.assertEqual(sorted(i[1] for i in self.queued()), sorted([pid, running]))
        self.assertEqual(self.st.process(pid), "ready")

    def test_target_hub_falls_back_to_last_seen_hub(self):
        with mock.patch.object(hub, "hub_of", return_value=None):       # máy đang rớt USB
            self.assertEqual(TARGET_HUB("S1"), HUB)     # devices.hub = hub1
        with mock.patch.object(hub, "hub_of", return_value=hub.Hub("hub2")):    # hub không có ssh
            self.assertIsNone(TARGET_HUB("S1"))
        with mock.patch.object(hub, "hub_of", return_value=hub.Hub("hub2", ssh="hub2", files=False)):  # hub macOS
            self.assertIsNone(TARGET_HUB("S1"))
        self.assertIsNone(TARGET_HUB(None))

    def test_ios_needs_pmd3_on_hub(self):
        db.update("accounts", "id", self.acc, platform="ios_tiktok")
        self.addCleanup(db.update, "accounts", "id", self.acc, platform="lite")
        pid = self.add_post()
        with mock.patch.object(hub_stage, "has_pmd3", return_value=False) as hp:
            self.assertEqual(self.st.process(pid), "skip")
            self.st.process(pid)
        self.assertEqual(hp.call_count, 1)      # nhớ kết quả, không hỏi hub mỗi lần
        self.st._pmd3_seen.clear()
        with mock.patch.object(hub_stage, "has_pmd3", return_value=True):
            self.assertEqual(self.st.process(pid), "ready")

    def test_error_then_next_event_retries(self):
        pid = self.add_post()
        with mock.patch.object(hub_stage, "upload", side_effect=hub_stage.StageError("Không SSH được vào hub x")):
            self.assertEqual(self.st.process(pid), "error")
        r = self.row(pid)
        self.assertEqual((r["stage_status"], r["stage_detail"]), ("error", "Không SSH được vào hub x"))
        self.assertIn(r["stage_file"], self.removed)        # file dở trên hub
        self.assertEqual(self.st.process(pid), "ready")     # vd. người dùng lên lịch bài

    def test_missing_video_marked(self):
        pid = self.add_post(video_path="/khong/co.mp4")
        self.assertEqual(self.st.process(pid), "error")
        self.assertIn("Không thấy file", self.row(pid)["stage_detail"])

    def test_size_cap(self):
        a, b = self.add_post(), self.add_post()
        self.st.process(a)
        with mock.patch.object(hub_stage, "MAX_BYTES", 12):
            self.assertEqual(self.st.process(b), "error")
        self.assertEqual(self.row(a)["stage_status"], "ready")
        self.assertIn("quá giới hạn", self.row(b)["stage_detail"])

    def test_post_started_mid_upload_aborts(self):
        pid = self.add_post()

        def upload(h, src, name, report=None):
            db.execute("UPDATE posts SET status = 'running' WHERE id = ?", pid)
            report(1, 10)
            return 10
        with mock.patch.object(hub_stage, "upload", side_effect=upload):
            self.assertEqual(self.st.process(pid), "aborted")
        r = self.row(pid)
        self.assertEqual((r["stage_status"], r["stage_file"], r["stage_key"]), ("", "", ""))
        self.assertEqual(len(self.removed), 1)
        self.assertIn(pid, self.st._deferred)      # xét lại khi worker chạy xong

    def test_watermarked_post_uploads_logo_version(self):
        self.logo_on()
        pid = self.add_post(source="link")
        made = []

        def apply(src, dest, logo, s):
            made.append(dest)
            dest.write_bytes(Path(src).read_bytes() + b"+logo")
        with mock.patch.object(hub_stage.watermark, "apply", side_effect=apply):
            self.assertEqual(self.st.process(pid), "ready")
        self.assertEqual(self.uploads[-1][2], b"video-goc+logo")
        self.assertFalse(made[0].exists())      # file tạm trên Mac đã xoá
        self.assertEqual(self.video.read_bytes(), b"video-goc")

    def test_drive_video_downloaded_by_hub(self):
        pid = self.add_post(video_path=f"gdrive:{FID}", meta={"md5": "abc", "size": 5, "mime": "video/mp4"})
        with mock.patch.object(drive, "stage_on_hub", return_value=5) as soh:
            self.assertEqual(self.st.process(pid), "ready")
        h, meta, dest = soh.call_args.args[:3]
        self.assertEqual((h, meta["id"], dest), (HUB, FID, f"{hub_stage.STAGE_DIR}/{self.row(pid)['stage_file']}"))
        self.assertEqual(self.uploads, [])

    def test_device_left_hub_drops(self):
        pid = self.add_post()
        self.st.process(pid)
        file = self.row(pid)["stage_file"]
        with mock.patch.object(hub_stage, "target_hub", return_value=None):
            self.assertEqual(self.st.process(pid), "drop")
        self.assertIn(file, self.removed)

    def test_request_dedups_and_forget_queues_removal(self):
        self.assertEqual((self.st.request(1), self.queued()), (None, []))     # luồng nền chưa chạy: bỏ qua
        self.st._thread = mock.Mock()
        self.st.request(1, 1, 2)
        self.st.request(2)
        self.st.forget({"stage_hub": "hub1", "stage_file": "p3_k.mp4"})
        self.st.forget({"stage_hub": "", "stage_file": ""})
        self.assertEqual(self.queued(), [("post", 1), ("post", 2), ("rm", "hub1", "p3_k.mp4")])

    def test_startup_pass(self):
        self.st._thread = mock.Mock()
        draft = self.add_post()
        done = self.add_post("posted")
        db.execute("UPDATE posts SET stage_hub = 'hub1', stage_file = 'p_old.mp4', stage_status = 'ready' "
                   "WHERE id = ?", done)
        self.add_post("posted")         # đã xong, không có file trên hub: không cần xét
        with mock.patch.object(hub, "hubs", return_value=[HUB]):
            self.st.startup()
        hub_stage.gc.assert_called_once_with(HUB)
        ids = [i[1] for i in self.queued()]
        self.assertEqual(sorted(ids), sorted([draft, done]))
        for pid in ids:
            self.st.process(pid)
        self.assertEqual(self.row(draft)["stage_status"], "ready")
        self.assertEqual(self.removed, ["p_old.mp4"])

    def test_background_thread_handles_events(self):
        st = hub_stage.Stager()
        st.enabled = True
        st.start()
        self.addCleanup(st.stop)
        pid = self.add_post()
        st.request(pid)
        for _ in range(100):
            if self.row(pid)["stage_status"] == "ready":
                break
            time.sleep(0.02)
        self.assertEqual(self.row(pid)["stage_status"], "ready")

    def test_start_disabled_resets_interrupted_upload(self):
        pid = self.add_post()
        db.execute("UPDATE posts SET stage_status = 'uploading', stage_file = 'x.mp4', stage_key = 'k' WHERE id = ?",
                   pid)
        with mock.patch.dict(os.environ, {"GAMI_HUB_STAGE": "0"}):
            st = hub_stage.Stager()
            st.start()
        self.assertEqual(self.row(pid)["stage_status"], "")
        self.assertIsNone(st._thread)


class HookTest(DbCase):
    """Chỗ tạo / sửa / huỷ / xoá bài báo cho hub_stage."""

    def setUp(self):
        super().setUp()
        patches = [mock.patch.object(hub_stage, "changed"), mock.patch.object(hub_stage, "forget")]
        self.changed, self.forget = (p.start() for p in patches)
        for p in patches:
            self.addCleanup(p.stop)

    def test_post_endpoints(self):
        pid = self.add_post()
        server.patch_post(pid, server.PostPatch(caption="moi"))
        server.schedule_post(pid, server.ScheduleBody(scheduled_at=None))
        server.unschedule_post(pid)
        server.cancel_post(pid)
        dup = server.duplicate_post(pid)["id"]
        r = server.bulk_patch_posts(server.BulkPatch(ids=[dup], visibility="private"))
        self.assertEqual(r["updated"], [dup])
        self.assertEqual([c.args for c in self.changed.call_args_list], [(pid,)] * 4 + [(dup,), (dup,)])
        p = db.row("SELECT * FROM posts WHERE id = ?", pid)
        server.delete_post(pid)
        self.forget.assert_called_once_with(p)

    def test_watermark_change_rechecks_account_posts(self):
        with mock.patch.object(hub_stage, "account_changed") as ac:
            watermarks.patch_watermark(self.acc, watermarks.WatermarkPatch(pos="br"))
        ac.assert_called_once_with(self.acc)


class GcTest(DbCase):
    def test_gc_keeps_files_of_live_posts(self):
        pid = self.add_post()
        db.execute("UPDATE posts SET stage_hub = 'hub1', stage_file = 'p1_keep.mp4', stage_status = 'ready' "
                   "WHERE id = ?", pid)
        calls = []

        def ssh(h, command, timeout=60):
            calls.append(command)
            return "p1_keep.mp4\np2_old.mp4\np3_x.mp4.part\n" if command.startswith("find") else ""
        with mock.patch.object(hub_stage, "_ssh", side_effect=ssh):
            self.assertEqual(hub_stage.gc(HUB), 2)
        rm = calls[-1]
        self.assertIn("p2_old.mp4", rm)
        self.assertIn("p3_x.mp4.part", rm)
        self.assertNotIn("p1_keep", rm)


class WorkerStagedTest(DbCase):
    """Lúc chạy bài: dùng bản trên hub (hub chép vào máy), không được thì chuyển video như cũ."""

    def setUp(self):
        super().setUp()
        self.seen = {}

        def run(job):
            self.seen.update(video=job.video, device_video=job.device_video)
            return SimpleNamespace(status="posted", detail="ok", screenshot="")
        self.poster = mock.Mock(pressed_publish=False)
        self.poster.snapshot.return_value = ""
        self.poster.run.side_effect = run
        self.w = worker_mod.Worker()
        for p in (mock.patch.object(worker_mod, "make_poster", return_value=self.poster),
                  mock.patch.object(hub, "hub_of", return_value=HUB),
                  mock.patch.object(drive, "push_from_hub")):
            self.push = p.start()
            self.addCleanup(p.stop)

    def staged_post(self, status="scheduled") -> int:
        pid = self.add_post(status, run_at=db.now())
        key = hub_stage.stage_key(self.post(pid))
        db.execute("UPDATE posts SET stage_status = 'ready', stage_hub = 'hub1', stage_file = ?, stage_key = ? "
                   "WHERE id = ?", f"p{pid}_{key}.mp4", key, pid)
        return pid

    def run_post(self, pid):
        self.w.run_post(self.post(pid))
        return db.row("SELECT * FROM posts WHERE id = ?", pid)

    def test_uses_hub_copy(self):
        pid = self.staged_post()
        with mock.patch.object(hub_stage, "after_run") as after:
            p = self.run_post(pid)
        after.assert_called_once_with(pid)      # worker báo chạy xong: xoá bản trên hub
        self.assertEqual(p["status"], "posted", p["last_error"])
        h, serial, local, name, ios = self.push.call_args.args
        self.assertEqual((h, serial, local, ios), (HUB, "S1", f"{hub_stage.STAGE_DIR}/{p['stage_file']}", False))
        self.assertEqual(self.seen["device_video"], f"{DEVICE_DIR}/{name}")
        self.assertEqual(self.seen["video"], Path(name))

    def test_push_failure_falls_back_to_mac_file(self):
        pid = self.staged_post()
        self.push.side_effect = drive.DriveError("Hub hub1: Hub không còn file video đẩy sẵn")
        p = self.run_post(pid)
        self.assertEqual(p["status"], "posted")
        self.assertEqual((self.seen["video"], self.seen["device_video"]), (self.video, ""))
        self.assertEqual(p["stage_status"], "error")
        self.assertIn("Lúc chạy bài", p["stage_detail"])

    def test_changed_video_or_other_hub_ignores_copy(self):
        pid = self.staged_post()
        time.sleep(0.01)
        self.video.write_bytes(b"video-sua-sau-khi-day")
        self.run_post(pid)
        self.push.assert_not_called()
        self.assertEqual(self.seen["video"], self.video)
        pid = self.staged_post()
        with mock.patch.object(hub, "hub_of", return_value=hub.Hub("hub2", ssh="hub2")):
            self.run_post(pid)
        self.push.assert_not_called()

    def test_ios_gets_documents_name(self):
        pid = self.staged_post()
        with hub_stage.video_for(self.post(pid), "UDID1", ios=True) as (video, on_device):
            pass
        self.assertEqual(on_device, self.push.call_args.args[3])
        self.assertTrue(self.push.call_args.args[4])
        self.assertEqual(video, Path(on_device))


if __name__ == "__main__":
    unittest.main()
