"""Kiểm thử logo watermark: lưu logo, cài đặt theo tài khoản, ffmpeg chồng logo, gắn lúc chạy bài "Từ link".

Chạy: .venv/bin/python -m unittest discover -s tests -t . -v
DB tạm riêng cho file này, không chạy worker, không đụng máy. Cần ffmpeg (video thử tạo bằng lavfi).
"""

import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("GAMI_DATA_DIR", tempfile.mkdtemp(prefix="gami-test-"))
os.environ.setdefault("GAMI_NO_WORKER", "1")

from fastapi import HTTPException, UploadFile  # noqa: E402
from PIL import Image  # noqa: E402

from gami import drive, watermark  # noqa: E402
from gami.app import db, server, watermarks  # noqa: E402
from gami.app import worker as worker_mod  # noqa: E402
from gami.watermark import WatermarkError  # noqa: E402

HAS_FFMPEG = shutil.which("ffmpeg") is not None


def png(size=(200, 100), color=(255, 0, 0, 255), pad=0, fmt="PNG") -> bytes:
    """Ảnh màu đặc, có thể kèm viền trong suốt `pad` px."""
    im = Image.new("RGBA", (size[0] + 2 * pad, size[1] + 2 * pad), (0, 0, 0, 0))
    im.paste(Image.new("RGBA", size, color), (pad, pad))
    buf = io.BytesIO()
    (im.convert("RGB") if fmt == "JPEG" else im).save(buf, fmt)
    return buf.getvalue()


def make_video(path: Path, w=360, h=640, seconds=2, audio=True) -> Path:
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c=blue:s={w}x{h}:r=25:d={seconds}"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=f=440:d={seconds}", "-c:a", "aac", "-shortest"]
    subprocess.run(cmd + ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


def pixel(video: Path, xy, at=1.0) -> tuple:
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "f.png"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(at), "-i", str(video), "-frames:v", "1",
                        str(out)], check=True)
        with Image.open(out) as im:
            return im.convert("RGB").getpixel(xy)


def close(rgb, want, tol=40) -> bool:
    return all(abs(a - b) <= tol for a, b in zip(rgb, want))


class SettingsTest(unittest.TestCase):
    def test_normalize_defaults_and_bad_values(self):
        self.assertEqual(watermark.normalize(""), watermark.DEFAULTS)
        self.assertEqual(watermark.normalize("{hỏng"), watermark.DEFAULTS)
        s = watermark.normalize('{"on": true, "pos": "zz", "opacity": 500, "size": "x"}')
        self.assertEqual((s["pos"], s["opacity"], s["size"]), ("tl", 100, 22))
        self.assertFalse(s["on"])        # bật mà chưa có logo = tắt
        s = watermark.normalize({"on": 1, "logo": "../../etc/passwd", "opacity": 1, "size": 99, "extra": 1})
        self.assertEqual(s, {"on": True, "logo": "passwd", "pos": "tl", "opacity": 10, "size": 60})

    def test_geometry(self):
        s = {**watermark.DEFAULTS, "size": 20}
        self.assertEqual(watermark.geometry(1080, 1920, 400, 200, s), (216, 108))
        # logo dọc: không cao quá 25% khung
        self.assertEqual(watermark.geometry(1080, 1920, 100, 1000, {**s, "size": 60}), (48, 480))

    def test_overlay_positions(self):
        g = watermark.overlay_graph({**watermark.DEFAULTS, "pos": "br", "opacity": 55}, 100, 50)
        self.assertIn("scale=100:50", g)
        self.assertIn("colorchannelmixer=aa=0.55", g)
        self.assertIn("overlay=x=W-w-W*0.04:y=H-h-H*0.15", g)
        g = watermark.overlay_graph({**watermark.DEFAULTS, "pos": "ml"}, 100, 50)
        self.assertIn("overlay=x=W*0.04:y=(H-h)/2", g)


class SaveLogoTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="gami-wm-logo-"))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def test_crops_transparent_border(self):
        size = watermark.save_logo(png((120, 40), pad=30), self.dir / "a.png")
        self.assertEqual(size, (120, 40))
        with Image.open(self.dir / "a.png") as im:
            self.assertEqual((im.format, im.mode, im.size), ("PNG", "RGBA", (120, 40)))

    def test_jpeg_and_big_logo_shrunk(self):
        size = watermark.save_logo(png((3200, 800), fmt="JPEG"), self.dir / "b.png")
        self.assertEqual(size, (1600, 400))

    def test_rejects_bad_images(self):
        for data in (b"khong phai anh", png(color=(0, 0, 0, 0)), png(fmt="GIF")):
            with self.assertRaises(WatermarkError):
                watermark.save_logo(data, self.dir / "c.png")
        self.assertFalse((self.dir / "c.png").exists())


@unittest.skipUnless(HAS_FFMPEG, "cần ffmpeg")
class ApplyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp(prefix="gami-wm-apply-"))
        cls.src = make_video(cls.dir / "src.mp4")
        cls.logo = cls.dir / "logo.png"
        watermark.save_logo(png((200, 100)), cls.logo)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)

    def run_apply(self, **over):
        s = watermark.normalize({"on": True, "logo": "logo.png", "size": 20, "opacity": 100, **over})
        out = self.dir / f"out_{s['pos']}_{s['opacity']}.mp4"
        info = watermark.apply(self.src, out, self.logo, s)
        return out, info

    def test_top_left_logo_keeps_audio_and_length(self):
        out, info = self.run_apply(pos="tl")
        self.assertEqual((info["width"], info["height"]), (360, 640))
        self.assertTrue(info["has_audio"])
        self.assertAlmostEqual(info["duration"], 2.0, delta=0.3)
        # logo 72×36 ở x = 4% · 360 ≈ 14, y = 8% · 640 ≈ 51
        self.assertTrue(close(pixel(out, (50, 69)), (255, 0, 0)), pixel(out, (50, 69)))
        self.assertTrue(close(pixel(out, (309, 526)), (0, 0, 255)))
        self.assertFalse(list(self.dir.glob("*.part.mp4")))

    def test_bottom_right_and_opacity(self):
        out, _ = self.run_apply(pos="br", opacity=50)
        mixed = pixel(out, (309, 526))       # nửa đỏ nửa xanh
        self.assertTrue(close(mixed, (128, 0, 128), tol=45), mixed)
        self.assertTrue(close(pixel(out, (50, 69)), (0, 0, 255)))

    def test_video_without_audio(self):
        src = make_video(self.dir / "mute.mp4", audio=False)
        s = watermark.normalize({"on": True, "logo": "logo.png"})
        info = watermark.apply(src, self.dir / "mute_wm.mp4", self.logo, s)
        self.assertFalse(info["has_audio"])

    def test_broken_video(self):
        bad = self.dir / "bad.mp4"
        bad.write_bytes(b"not a video")
        with self.assertRaises(WatermarkError):
            watermark.apply(bad, self.dir / "bad_wm.mp4", self.logo, watermark.normalize({}))
        self.assertFalse((self.dir / "bad_wm.mp4").exists())

    def test_preview(self):
        out = self.dir / "prev.jpg"
        s = watermark.normalize({"logo": "logo.png", "pos": "tl", "opacity": 100, "size": 20})
        watermark.preview(self.src, self.logo, s, out)
        with Image.open(out) as im:
            self.assertEqual(im.size, (360, 640))
            self.assertTrue(close(im.convert("RGB").getpixel((50, 69)), (255, 0, 0)))
        watermark.preview(None, self.logo, s, out)       # chưa có video: nền xám 1080×1920
        with Image.open(out) as im:
            self.assertEqual(im.size, (360, 640))


class DbCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="gami-wm-db-"))
        cls.patches = [mock.patch.object(db, "DB_PATH", cls.tmp / "gami.db"),
                       mock.patch.object(db, "DATA_DIR", cls.tmp),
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
        db.update("accounts", "id", self.acc, watermark="")
        shutil.rmtree(watermarks.logo_dir(), ignore_errors=True)

    def upload(self, data=None):
        return watermarks.upload_logo(self.acc, UploadFile(io.BytesIO(data or png()), filename="logo.png"))

    def saved(self) -> dict:
        return watermarks.settings(db.row("SELECT watermark FROM accounts WHERE id = ?", self.acc))


class ApiTest(DbCase):
    def test_upload_patch_delete(self):
        r = self.upload()
        name = r["watermark"]["logo"]
        self.assertTrue((watermarks.logo_dir() / name).is_file())
        self.assertFalse(r["watermark"]["on"])          # tải logo không tự bật
        r = watermarks.patch_watermark(self.acc, watermarks.WatermarkPatch(on=True, pos="br", opacity=60, size=30))
        self.assertEqual(r["watermark"], {"on": True, "logo": name, "pos": "br", "opacity": 60, "size": 30})
        self.assertEqual(self.saved(), r["watermark"])
        # đổi logo: file cũ bị xoá, cài đặt giữ nguyên
        r2 = self.upload(png((50, 50), (0, 255, 0, 255)))
        self.assertNotEqual(r2["watermark"]["logo"], name)
        self.assertFalse((watermarks.logo_dir() / name).exists())
        self.assertEqual((r2["watermark"]["on"], r2["watermark"]["pos"]), (True, "br"))
        # danh sách tài khoản trả cài đặt đã chuẩn hoá cho giao diện
        a = next(x for x in server.list_accounts() if x["id"] == self.acc)
        self.assertEqual(a["watermark"], r2["watermark"])
        r3 = watermarks.delete_logo(self.acc)
        self.assertEqual((r3["watermark"]["logo"], r3["watermark"]["on"]), ("", False))
        self.assertFalse(list(watermarks.logo_dir().iterdir()))

    def test_validation(self):
        with self.assertRaises(HTTPException) as cm:     # bật khi chưa có logo
            watermarks.patch_watermark(self.acc, watermarks.WatermarkPatch(on=True))
        self.assertEqual(cm.exception.status_code, 400)
        self.upload()
        for bad in (dict(pos="center"), dict(opacity=5), dict(opacity=101), dict(size=4), dict(size=61)):
            with self.assertRaises(HTTPException) as cm:
                watermarks.patch_watermark(self.acc, watermarks.WatermarkPatch(**bad))
            self.assertEqual(cm.exception.status_code, 400, bad)
        with self.assertRaises(HTTPException) as cm:
            self.upload(b"khong phai anh")
        self.assertEqual(cm.exception.status_code, 400)
        with self.assertRaises(HTTPException) as cm:
            watermarks.patch_watermark(9999, watermarks.WatermarkPatch(on=False))
        self.assertEqual(cm.exception.status_code, 404)

    @unittest.skipUnless(HAS_FFMPEG, "cần ffmpeg")
    def test_preview_uses_link_post_video(self):
        with self.assertRaises(HTTPException):          # chưa có logo
            watermarks.preview_watermark(self.acc)
        self.upload()
        db.MEDIA_DIR.mkdir(parents=True, exist_ok=True)
        video = make_video(db.MEDIA_DIR / "link.mp4", audio=False)
        pid = db.execute("INSERT INTO posts(account_id, video_path, source, created_at, updated_at) "
                         "VALUES (?, ?, 'link', ?, ?)", self.acc, str(video), db.now(), db.now())
        self.assertEqual(watermarks._preview_video(self.acc, None), video)
        self.assertEqual(watermarks._preview_video(self.acc, pid), video)
        r = watermarks.preview_watermark(self.acc, pos="tl", opacity=100, size=20)
        with Image.open(io.BytesIO(r.body)) as im:
            self.assertEqual((im.format, im.size), ("JPEG", (360, 640)))
            self.assertTrue(close(im.convert("RGB").getpixel((50, 69)), (255, 0, 0)))
            self.assertTrue(close(im.convert("RGB").getpixel((200, 300)), (0, 0, 255)))


@unittest.skipUnless(HAS_FFMPEG, "cần ffmpeg")
class WorkerTest(DbCase):
    """Bài "Từ link" của tài khoản bật watermark: poster nhận bản có logo; bài khác nhận video gốc."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        db.MEDIA_DIR.mkdir(parents=True, exist_ok=True)
        cls.video = make_video(db.MEDIA_DIR / "goc.mp4")

    def setUp(self):
        super().setUp()
        self.seen = {}

        def run(job):
            self.seen.update(video=job.video, exists=job.video.exists(),
                             pixel=pixel(job.video, (50, 69)) if job.video.exists() else None)
            return SimpleNamespace(status="posted", detail="ok", screenshot="")
        self.poster = mock.Mock(pressed_publish=False)
        self.poster.snapshot.return_value = ""
        self.poster.run.side_effect = run
        self.w = worker_mod.Worker()
        for p in (mock.patch.object(worker_mod, "make_poster", return_value=self.poster),
                  mock.patch.object(drive.hub, "hub_of", return_value=None)):
            p.start()
            self.addCleanup(p.stop)

    def run_post(self, source):
        pid = db.execute(
            "INSERT INTO posts(account_id, video_path, video_name, caption, visibility, action, source, status, "
            "attempts, created_at, updated_at) VALUES (?, ?, 'goc.mp4', 'cap', 'private', 'post', ?, 'scheduled', 0, "
            "?, ?)", self.acc, str(self.video), source, db.now(), db.now())
        self.w.run_post(db.row("SELECT p.*, a.device_serial, a.platform, a.username FROM posts p "
                               "JOIN accounts a ON a.id = p.account_id WHERE p.id = ?", pid))
        return db.row("SELECT * FROM posts WHERE id = ?", pid)

    def turn_on(self):
        self.upload()
        watermarks.patch_watermark(self.acc, watermarks.WatermarkPatch(on=True, pos="tl", opacity=100, size=20))

    def test_link_post_gets_logo_then_temp_removed(self):
        self.turn_on()
        for source in ("link", "krillin"):
            p = self.run_post(source)
            self.assertEqual(p["status"], "posted", p["last_error"])
            self.assertTrue(self.seen["exists"])
            self.assertNotEqual(self.seen["video"], self.video)
            self.assertTrue(close(self.seen["pixel"], (255, 0, 0)), self.seen["pixel"])
            self.assertFalse(self.seen["video"].exists())        # file tạm đã xoá
            self.assertTrue(close(pixel(self.video, (50, 69)), (0, 0, 255)))   # video gốc không đổi

    def test_upload_post_and_watermark_off_keep_original(self):
        self.turn_on()
        p = self.run_post("upload")
        self.assertEqual((p["status"], self.seen["video"]), ("posted", self.video))
        watermarks.patch_watermark(self.acc, watermarks.WatermarkPatch(on=False))
        p = self.run_post("link")
        self.assertEqual((p["status"], self.seen["video"]), ("posted", self.video))

    def test_missing_logo_reschedules_without_posting(self):
        self.turn_on()
        for f in watermarks.logo_dir().iterdir():
            f.unlink()
        p = self.run_post("link")
        self.poster.run.assert_not_called()
        self.assertEqual((p["status"], p["attempts"]), ("scheduled", 1))
        self.assertIn("logo", p["last_error"])


if __name__ == "__main__":
    unittest.main()
