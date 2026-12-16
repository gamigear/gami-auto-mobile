"""Kiểm thử việc "Từ link" (KrillinAI): caption/hashtag, chuyển khung 9:16, luồng nền với Krillin giả,
chế độ tắt lồng tiếng (tải video gốc giả, không gọi Krillin), caption gợi ý từ mô tả gốc (Chrome / Claude giả).

Chạy: .venv/bin/python -m unittest discover -s tests -t . -v
Không gọi Krillin / Chrome / Claude thật, không đụng máy: Krillin giả trong bộ nhớ, DB tạm riêng cho file này.
"""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
import urllib.error
from concurrent.futures import Future
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

os.environ.setdefault("GAMI_DATA_DIR", tempfile.mkdtemp(prefix="gami-test-"))
os.environ.setdefault("GAMI_NO_WORKER", "1")

from fastapi import HTTPException  # noqa: E402

from gami import hashtags, krillin, reframe, source_caption, source_video  # noqa: E402
from gami.app import db  # noqa: E402
from gami.app import krillin_jobs as kj  # noqa: E402
from gami.tiktok import caption_len, shorten_caption  # noqa: E402

HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))

SRT = """1
00:00:00,000 --> 00:00:02,000
Hôm nay mình thử món này,

2
00:00:02,000 --> 00:00:04,000
<i>Ngon</i> hơn mình nghĩ

3
00:00:04,000 --> 00:00:06,000
AI cũng phải khen!
"""


# Lời thoại dài kiểu bài Kênh mèo (mô tả hơn 1000 ký tự, TikTok Lite chỉ nhận 150)
LINES = ["Ông ơi, hôm nay mình ra vườn nhé?", "Đợi cháu lấy cái mũ đã.", "Nhanh lên nào!", "Nắng sắp gắt rồi đấy.",
         "Ô kìa, Mèo Mun!", "Đừng giẫm lên luống rau.", "Không sao đâu, đất còn mềm lắm.", "Mình trồng cây gì bây giờ nhỉ?",
         "Cà chua, trồng cả hai luôn!", "Đừng đào, mau ra đây nào!", "Ông có mệt không?", "Nghỉ tay uống nước nhé?"]
LONG_SRT = "\n".join(f"{i + 1}\n00:00:{i:02d},000 --> 00:00:{i:02d},900\n{t}\n" for i, t in enumerate(LINES * 3))


DESC = "周末在家，随手做了一支小短片，送给大家。 本片由libTV创作 #猫咪日常 #AIGC #搞笑动画 @DOU+小助手"
SUGGESTED = "Cuối tuần rảnh nên mình ngồi làm một đoạn phim ngắn. Video được tạo bằng libTV."


class SyncPool:
    """Thay ThreadPoolExecutor của caption gợi ý: chạy ngay trong luồng gọi để kiểm thử không phụ thuộc thời điểm."""

    def submit(self, fn, *args, **kwargs):
        f = Future()
        f.set_result(fn(*args, **kwargs))
        return f


def make_video(path: Path, w: int, h: int, sec: float = 1.0) -> Path:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc=size={w}x{h}:rate=25:duration={sec}",
                    "-f", "lavfi", "-i", f"sine=frequency=440:duration={sec}", "-shortest",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)], check=True)
    return path


class CaptionTest(unittest.TestCase):
    def test_extract_urls_from_share_text(self):
        text = "6.92 复制打开抖音，看看【作者丁的作品】这也太可爱了 https://v.douyin.com/AbCdEfGhIjK/ C@u.Fh 01/19 lpd:/\n" \
               "https://v.douyin.com/AbCdEfGhIjK/ và https://www.douyin.com/video/123，"
        self.assertEqual(kj.extract_urls(text), ["https://v.douyin.com/AbCdEfGhIjK/", "https://www.douyin.com/video/123"])
        self.assertEqual(kj.extract_urls("xem https://v.douyin.com/abc."), ["https://v.douyin.com/abc"])

    def test_normalize_hashtags(self):
        self.assertEqual(kj.normalize_hashtags("douyin, #longtieng  ##kenhmeo Douyin;x"), "#douyin #longtieng #kenhmeo #x")
        self.assertEqual(kj.normalize_hashtags("  "), "")

    def test_subtitle_caption(self):
        self.assertEqual(kj.subtitle_caption(SRT), "Hôm nay mình thử món này, ngon hơn mình nghĩ AI cũng phải khen!")
        self.assertEqual(kj.subtitle_caption("1\n00:00:00,000 --> 00:00:01,000\nxin chào,\n"), "Xin chào.")
        self.assertEqual(kj.subtitle_caption(""), "")
        noted = SRT.rstrip() + "\n\n9\n00:00:09,000 --> 00:00:09,050\n(Không nghe rõ)\n"
        self.assertEqual(kj.subtitle_caption(noted), kj.subtitle_caption(SRT))

    def test_truncate(self):
        text = "Câu một rất dài. " * 200
        out = kj.truncate(text, 100)
        self.assertLessEqual(len(out), 100)
        self.assertTrue(out.endswith("."))
        self.assertTrue(kj.truncate("a " * 100, 21).endswith("…"))

    def test_hashtags_and_retag(self):
        cap = kj.with_hashtags("Ngon quá.", "douyin longtieng")
        self.assertEqual(cap, "Ngon quá.\n\n#douyin #longtieng")
        self.assertEqual(kj.retag(cap, "#douyin #longtieng", "#review"), "Ngon quá.\n\n#review")
        self.assertEqual(kj.retag("Ngon quá.", "", "#review"), "Ngon quá.\n\n#review")
        self.assertEqual(kj.retag(cap, "#douyin #longtieng", ""), "Ngon quá.")
        edited = "Ngon quá. #tusua"
        self.assertEqual(kj.retag(edited, "#douyin #longtieng", "#review"), edited)
        self.assertLessEqual(len(kj.with_hashtags("x" * 3000, "#a")), kj.CAPTION_MAX)

    def test_caption_never_over_hashtag_limit(self):
        """TikTok không đăng bài quá MAX_HASHTAGS hashtag: hashtag kênh giữ trước, hashtag gợi ý lấp chỗ còn trống."""
        self.assertEqual(hashtags.MAX_HASHTAGS, 4)
        self.assertEqual(kj.with_hashtags("Câu. #a #b #c #d", "#x #y"), "Câu. #a #b\n\n#x #y")
        self.assertEqual(kj.with_hashtags("Câu. #a #b", "#w #x #y #z"), "Câu.\n\n#w #x #y #z")
        self.assertEqual(kj.with_hashtags("Câu. #Trending #a #b #c", "#trending #x"), "Câu. #a #b\n\n#trending #x")
        self.assertEqual(kj.with_hashtags("#a #b #c", "#w #x #y"), "#a\n\n#w #x #y")
        self.assertEqual(kj.with_hashtags("Câu. #a #b #c #d #e", ""), "Câu. #a #b #c #d")
        self.assertEqual(kj.with_hashtags("Câu.", "#a #b #c #d #e"), "Câu.\n\n#a #b #c #d")   # kênh lưu trước khi có giới hạn
        # 4 hashtag gợi ý + 4 hashtag kênh = 8, TikTok không đăng
        base = "Mèo con tìm được cá rồi! #ai #meocon #meovui #meongu"
        self.assertEqual(kj.with_hashtags(base, "#kenhmau #trending #thucung #vuinhon"),
                         "Mèo con tìm được cá rồi!\n\n#kenhmau #trending #thucung #vuinhon")
        # đổi sang kênh nhiều hashtag hơn: bớt hashtag gợi ý
        self.assertEqual(kj.retag("Câu. #a #b\n\n#x #y", "#x #y", "#p #q #r"), "Câu. #a\n\n#p #q #r")
        self.assertEqual(hashtags.fit("Xem #phim này #a nhé", ["#w", "#x", "#y", "#z"]), "Xem này nhé")
        self.assertEqual(hashtags.fit("Không đổi  gì #a", []), "Không đổi  gì #a")

    def test_lite_caption_fits_box(self):
        """TikTok Lite chỉ nhận mô tả 150 ký tự: tạo sẵn bản rút gọn (câu đầu + hashtag kênh), app khác giữ cả lời."""
        base = kj.subtitle_caption(LONG_SRT)
        self.assertGreater(len(base), 600)
        full = kj.with_hashtags(base, "#meo&cho #trending #giadinhvuive")
        self.assertEqual(full, f"{base}\n\n#meo&cho #trending #giadinhvuive")
        self.assertEqual(kj.with_hashtags(base, "#meo&cho #trending #giadinhvuive", "tiktok"), full)
        for app in ("lite", "lite_island"):
            cap = kj.with_hashtags(base, "#meo&cho #trending #giadinhvuive", app)
            self.assertLessEqual(caption_len(cap), 150)
            self.assertTrue(cap.endswith("\n\n#meo&cho #trending #giadinhvuive"), cap)
            body = cap.rsplit("\n\n", 1)[0]
            self.assertTrue(base.startswith(body), body)
            self.assertIn(body[-1], ".!?")                         # cắt ở cuối câu
            self.assertGreater(len(body), 60)
            self.assertEqual(shorten_caption(cap, 150), cap)       # poster không cắt thêm lúc đăng
        self.assertEqual(kj.with_hashtags("Câu ngắn.", "#a", "lite"), "Câu ngắn.\n\n#a")
        cap = kj.with_hashtags(base, "", "lite")                   # kênh chưa có hashtag
        self.assertLessEqual(caption_len(cap), 150)
        self.assertTrue(base.startswith(cap))
        # hashtag gợi ý (không lồng tiếng) vẫn nằm trong lời, hashtag kênh tách riêng ở cuối
        cap = kj.with_hashtags(base[:300] + " #goiy", "#kenh", "lite")
        self.assertLessEqual(caption_len(cap), 150)
        self.assertTrue(cap.endswith(" #goiy\n\n#kenh"), cap)
        # hashtag kênh quá dài: vẫn vừa ô mô tả (bỏ bớt hashtag từ cuối như lúc đăng)
        long_tags = " ".join(f"#hashtagkenhraatdaiso{i}" for i in range(4))
        cap = kj.with_hashtags(base, long_tags, "lite")
        self.assertLessEqual(caption_len(cap), 150)
        self.assertIn("#hashtagkenhraatdaiso0", cap)

    def test_video_name(self):
        self.assertEqual(kj._video_name("https://v.douyin.com/AbCdEfGhIjK/?x=1"), "douyin-AbCdEfGhIjK.mp4")


class LlmSelectionTest(unittest.TestCase):
    PROFILES = {"profiles": [
        {"profile": {"profile_id": "9router"},
         "selection": {"translation_model": "video-content-free", "translation_review_model": "video-structured-free"}},
        {"profile": {"profile_id": "claude-code"},
         "selection": {"translation_model": "claude-sonnet-5-5", "translation_review_model": "claude-sonnet-5-5"}},
    ]}

    def pick(self, profiles, wanted):
        with mock.patch.object(krillin, "_request", return_value=profiles), \
                mock.patch.object(krillin, "LLM_PROFILE", wanted):
            return krillin.llm_selection()

    def test_default_is_claude_code(self):
        self.assertEqual(krillin.LLM_PROFILE, os.environ.get("GAMI_KRILLIN_LLM_PROFILE", "claude-code"))
        self.assertEqual(self.pick(self.PROFILES, "claude-code"), {
            "llm_profile_id": "claude-code", "translation_model": "claude-sonnet-5-5", "task_model": "claude-sonnet-5-5"})

    def test_fallback_to_first_profile(self):
        only_9router = {"profiles": self.PROFILES["profiles"][:1]}
        self.assertEqual(self.pick(only_9router, "claude-code")["llm_profile_id"], "9router")
        self.assertEqual(self.pick(self.PROFILES, "")["llm_profile_id"], "9router")
        self.assertEqual(self.pick({"profiles": []}, "claude-code"), {})


    def test_batch_voice_louder_and_keeps_hq_mix_mode(self):
        sent = {}
        def fake_request(method, path, body=None, timeout=None):
            if path == "/api/batches":
                sent.update(body)
            return {"profiles": []} if path == "/api/llm/profiles" else {"id": "b"}
        with mock.patch.object(krillin, "_request", side_effect=fake_request):
            krillin.create_batch("https://v.douyin.com/x/", voice_id="vieneu-1", quality="high")
            self.assertEqual(sent["audio_mix"]["mode"], "separate_background")
            self.assertEqual(sent["audio_mix"]["voice_volume"], krillin.VOICE_VOLUME)
            self.assertEqual(sent["content_style"], "dialogue")
            krillin.create_batch("https://v.douyin.com/x/", voice_id="vieneu-1", quality="fast")
            self.assertEqual(sent["audio_mix"]["mode"], "mix_original")
        self.assertTrue(125 < krillin.VOICE_VOLUME <= 150)

    def test_story_style_lowers_chinese_voice_and_ducks_hard(self):
        sent = {}
        def fake_request(method, path, body=None, timeout=None):
            if path == "/api/batches":
                sent.update(body)
            return {"profiles": []} if path == "/api/llm/profiles" else {"id": "b"}
        with mock.patch.object(krillin, "_request", side_effect=fake_request):
            krillin.create_batch("https://v.douyin.com/x/", voice_id="vieneu-1", style="story")
            story = dict(sent["audio_mix"])
            self.assertEqual(sent["content_style"], "story")
            krillin.create_batch("https://v.douyin.com/x/", voice_id="vieneu-1", style="dialogue")
            dialogue = sent["audio_mix"]
        self.assertLess(story["vocal_volume"], dialogue["vocal_volume"])
        self.assertEqual((story["ducking"], story["ducking_strength"]), (True, "strong"))
        self.assertEqual(story["original_volume"], 75)

    def test_mute_sends_voice_only_mix(self):
        """Tắt tiếng gốc: mode replace (chỉ giọng lồng tiếng), cả bản HQ lẫn bản nhanh, mọi loại video."""
        sent = {}
        def fake_request(method, path, body=None, timeout=None):
            if path == "/api/batches":
                sent.update(body)
            return {"profiles": []} if path == "/api/llm/profiles" else {"id": "b"}
        with mock.patch.object(krillin, "_request", side_effect=fake_request):
            for quality in ("high", "fast"):
                for style in krillin.CONTENT_STYLES:
                    sent.clear()
                    krillin.create_batch("https://v.douyin.com/x/", voice_id="vieneu-1", quality=quality, style=style, mute=True)
                    self.assertEqual(sent["audio_mix"], {"mode": "replace", "voice_volume": krillin.VOICE_VOLUME})
                    self.assertEqual(sent["content_style"], style)      # vẫn rút gọn lời Việt theo loại video
        self.assertEqual(krillin.audio_mix("high", "dialogue", False)["mode"], "separate_background")


class ReframeTest(unittest.TestCase):
    def test_plan(self):
        p = reframe.plan
        self.assertEqual(p({"width": 1080, "height": 1920}, "blur"), None)
        self.assertEqual(p({"width": 720, "height": 1280}, "blur"), "vertical")
        self.assertEqual(p({"width": 576, "height": 1024}, "crop"), "vertical")
        self.assertEqual(p({"width": 1920, "height": 1080}, "blur"), "blur")
        self.assertEqual(p({"width": 1080, "height": 1080}, "crop"), "crop")
        self.assertEqual(p({"width": 1920, "height": 1080}, "keep"), None)
        with self.assertRaises(reframe.ReframeError):
            p({"width": 1, "height": 1}, "zoom")

    @unittest.skipUnless(HAS_FFMPEG, "cần ffmpeg")
    def test_reframe_outputs_vertical_with_audio(self):
        with tempfile.TemporaryDirectory() as d:
            src = make_video(Path(d) / "h.mp4", 640, 360)
            for mode in ("blur", "crop"):
                info = reframe.reframe(src, Path(d) / f"{mode}.mp4", mode)
                self.assertEqual((info["width"], info["height"]), (1080, 1920))
                self.assertTrue(info["has_audio"])
                self.assertAlmostEqual(info["duration"], info["source"]["duration"], delta=0.3)
            info = reframe.reframe(src, Path(d) / "keep.mp4", "keep")
            self.assertEqual((info["width"], info["height"], info["filter"]), (640, 360, "copy"))


class FakeKrillin:
    """Krillin giả: 1 batch / link, trạng thái item do test đặt."""

    def __init__(self, video: Path | None):
        self.video, self.batches, self.actions = video, {}, []
        self.item = {"status": "queued", "stage": "Đang chờ", "progress": 0}

    def create_batch(self, url, voice_id="", quality="high", style="dialogue", uploaded="", mute=False):
        bid = f"b{len(self.batches) + 1}"
        self.styles = getattr(self, "styles", []) + [style]
        self.mutes = getattr(self, "mutes", []) + [mute]
        self.uploaded = getattr(self, "uploaded", []) + [uploaded]
        self.batches[bid] = url
        return {"id": bid, "items": [{"id": "i1", "status": "queued", "stage": "Đang chờ", "progress": 0}]}

    def get_batch(self, bid):
        if bid not in self.batches:
            raise krillin.KrillinError("Krillin: not found", 404)
        return {"id": bid, "items": [{"id": "i1", **self.item}]}

    def upload(self, path, name):
        """Bài XHS lồng tiếng: Gami đẩy file video gốc lên Krillin."""
        self.uploads = getattr(self, "uploads", []) + [(name, Path(path).stat().st_size)]
        return f"/krillin/uploads/{name}"

    def queue_action(self, bid, iid, action):
        self.actions.append(action)
        return {"ok": True}

    def download(self, path, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        if path.endswith(".srt"):
            dest.write_text(getattr(self, "srt", SRT), encoding="utf-8")
        else:
            shutil.copyfile(self.video, dest)
        return dest

    def done(self, quality="completed"):
        self.item = {"status": "completed" if quality == "completed" else "failed", "stage": "Hoàn tất", "progress": 100,
                     "quality_status": quality, "quality_warnings": [] if quality == "completed" else ["Câu 3 lệch thời lượng"],
                     "outputs": {"video": "/api/batches/b/items/i1/files/video_hoan_chinh.mp4",
                                 "subtitle": "/api/batches/b/items/i1/files/phu_de_tieng_viet.srt"}}


@unittest.skipUnless(HAS_FFMPEG, "cần ffmpeg")
class PollerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="gami-link-test-"))
        cls.patches = [mock.patch.object(db, "DB_PATH", cls.tmp / "gami.db"),
                       mock.patch.object(db, "MEDIA_DIR", cls.tmp / "media"),
                       mock.patch.object(db, "THUMB_DIR", cls.tmp / "thumbs"),
                       mock.patch.object(kj, "JOBS_DIR", cls.tmp / "link_jobs"),
                       mock.patch.object(kj, "_suggest_pool", SyncPool()),
                       # caption gợi ý: mặc định video gốc không có mô tả; không bao giờ mở Chrome / gọi Claude thật
                       mock.patch.object(kj.source_caption, "fetch", mock.Mock(return_value="")),
                       mock.patch.object(kj.source_caption, "suggest", mock.Mock(side_effect=AssertionError("Claude")))]
        for p in cls.patches:
            p.start()
        db.init()
        db.execute("INSERT INTO devices(serial) VALUES ('S1')")
        cls.acc = db.execute("INSERT INTO accounts(device_serial, platform, username, hashtags, jitter_min, created_at) "
                             "VALUES ('S1', 'lite', 'kenh1', '#douyin #longtieng', 0, ?)", db.now())
        cls.acc2 = db.execute("INSERT INTO accounts(device_serial, platform, username, hashtags, created_at) "
                              "VALUES ('S1', 'tiktok', 'kenh2', '#review', ?)", db.now())
        cls.fb = db.execute("INSERT INTO accounts(device_serial, platform, username, created_at) "
                            "VALUES ('S1', 'facebook', 'trang', ?)", db.now())
        cls.video = make_video(cls.tmp / "krillin_out.mp4", 576, 1024)
        cls.wide = make_video(cls.tmp / "douyin_wide.mp4", 640, 360)

    @classmethod
    def tearDownClass(cls):
        for p in cls.patches:
            p.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        db.execute("DELETE FROM posts")
        db.execute("DELETE FROM link_jobs")
        self.fake = FakeKrillin(self.video)
        kj.source_caption.fetch.reset_mock(return_value=True, side_effect=True)
        kj.source_caption.fetch.return_value = ""
        kj.source_caption.suggest.reset_mock(return_value=True, side_effect=True)
        kj.source_caption.suggest.side_effect = AssertionError("không có mô tả gốc thì không gọi Claude")
        self.krillin_patch = mock.patch.multiple(kj.krillin, create_batch=self.fake.create_batch, get_batch=self.fake.get_batch,
                                                 queue_action=self.fake.queue_action, download=self.fake.download,
                                                 upload=self.fake.upload)
        self.krillin_patch.start()
        self.addCleanup(self.krillin_patch.stop)
        resolve = mock.patch.object(kj, "_resolve", return_value="")     # không mở link rút gọn thật
        resolve.start()
        self.addCleanup(resolve.stop)
        self.poller = kj.Poller()

    def submit(self, **kw):
        body = kj.LinkJobsIn(text="https://v.douyin.com/abc/", **kw)
        r = kj.create_link_jobs(body)
        return r["created"][0] if r["created"] else None

    def job(self, jid):
        return db.row("SELECT * FROM link_jobs WHERE id = ?", jid)

    def test_scheduled_post_when_quality_ok(self):
        at = (datetime.now() + timedelta(hours=2)).isoformat(timespec="minutes")
        jid = self.submit(account_id=self.acc, when="schedule", scheduled_at=at)
        self.poller.tick()
        self.assertEqual(self.job(jid)["status"], "processing")
        self.fake.item = {"status": "running", "stage": "Đang dịch", "progress": 40}
        self.poller.tick()
        self.assertEqual((self.job(jid)["stage"], self.job(jid)["progress"]), ("Đang dịch", 40))
        self.fake.done("completed")
        self.poller.tick()
        j = self.job(jid)
        self.assertEqual(j["status"], "done", j["last_error"])
        p = db.row("SELECT * FROM posts WHERE id = ?", j["post_id"])
        self.assertEqual((p["ai_label"], p["source"], p["link_job_id"], p["account_id"]), (1, "krillin", jid, self.acc))
        self.assertEqual(p["status"], "scheduled")
        self.assertEqual(p["scheduled_at"], at)
        self.assertEqual(p["visibility"], "private")
        self.assertEqual(p["caption"], "Hôm nay mình thử món này, ngon hơn mình nghĩ AI cũng phải khen!\n\n#douyin #longtieng")
        info = reframe.probe(Path(p["video_path"]))
        self.assertEqual((info["width"], info["height"]), (1080, 1920))
        self.assertTrue(Path(j["srt_path"]).is_file())

    def test_lite_channel_gets_short_caption(self):
        """Kênh TikTok Lite (acc): caption bài lồng tiếng vừa 150 ký tự, giữ hashtag kênh; kênh TikTok (acc2) giữ cả lời."""
        self.fake.srt = LONG_SRT
        base = kj.subtitle_caption(LONG_SRT)
        for account, tags in ((self.acc, "#douyin #longtieng"), (self.acc2, "#review")):
            self.fake.item = {"status": "queued", "stage": "Đang chờ", "progress": 0}
            jid = self.submit(account_id=account)
            self.poller.tick()
            self.fake.done("completed")
            self.poller.tick()
            j = self.job(jid)
            self.assertEqual(j["status"], "done", j["last_error"])
            self.assertEqual(j["caption"], base)                   # việc vẫn giữ cả lời thoại đã dịch
            cap = db.row("SELECT caption FROM posts WHERE id = ?", j["post_id"])["caption"]
            if account == self.acc:
                self.assertLessEqual(caption_len(cap), 150)
                self.assertTrue(cap.endswith("\n\n" + tags))
                self.assertTrue(base.startswith(cap[:-len("\n\n" + tags)]))
            else:
                self.assertEqual(cap, f"{base}\n\n{tags}")

    def test_quality_fail_keeps_draft(self):
        jid = self.submit(account_id=self.acc, when="now")
        self.poller.tick()
        self.fake.done("failed")
        self.poller.tick()
        j = self.job(jid)
        self.assertEqual(j["status"], "done", j["last_error"])
        p = db.row("SELECT * FROM posts WHERE id = ?", j["post_id"])
        self.assertEqual(p["status"], "draft")
        self.assertIn("Chưa đạt", p["result_detail"])

    def test_style_reaches_krillin(self):
        self.submit(style="story")
        self.poller.tick()
        self.assertEqual(self.fake.styles, ["story"])

    def test_mute_original_reaches_krillin(self):
        """Tắt tiếng gốc: options.mute chỉ ghi khi bật, poller gửi mute sang Krillin; tắt lồng tiếng thì không cho bật."""
        on = self.submit(mute_original=True)
        self.poller.tick()
        self.assertEqual(json.loads(self.job(on)["options"]).get("mute"), True)
        db.execute("DELETE FROM link_jobs")
        off = self.submit()
        self.poller.tick()
        self.assertNotIn("mute", json.loads(self.job(off)["options"]))
        self.assertEqual(self.fake.mutes, [True, False])
        with self.assertRaises(HTTPException) as e:
            self.submit(dub=False, mute_original=True)
        self.assertIn("Tắt tiếng gốc", e.exception.detail)

    def test_no_account_goes_to_shared_draft(self):
        jid = self.submit()
        self.poller.tick()
        self.fake.done()
        self.poller.tick()
        p = db.row("SELECT * FROM posts WHERE id = ?", self.job(jid)["post_id"])
        self.assertEqual((p["status"], p["account_id"], p["ai_label"]), ("draft", None, 1))
        self.assertFalse(p["caption"].endswith("#douyin #longtieng"))

    def test_low_source(self):
        auto = self.submit()
        self.poller.tick()
        self.fake.item = {"status": "awaiting_confirmation", "stage": "Nguồn 720p", "progress": 5}
        self.poller.tick()
        self.assertEqual(self.job(auto)["status"], "processing")
        self.assertEqual(self.fake.actions, ["continue_low_source"])
        db.execute("DELETE FROM link_jobs")
        manual = self.submit(auto_low_source=False)
        self.poller.tick()
        self.poller.tick()
        self.assertEqual(self.job(manual)["status"], "awaiting_source_ok")
        kj.link_job_action(manual, "continue_low")
        self.assertEqual(self.job(manual)["status"], "processing")

    def test_krillin_down_waits_then_sends(self):
        down = mock.patch.object(kj.krillin, "create_batch", side_effect=krillin.KrillinError("down"))
        jid = self.submit()
        with down:
            self.poller.tick()
        self.assertEqual(self.job(jid)["status"], "submitted")
        self.assertEqual(self.job(jid)["last_error"], kj.NOT_RUNNING)
        self.poller.tick()
        self.assertEqual(self.job(jid)["status"], "processing")

    def test_validation(self):
        with self.assertRaises(HTTPException):
            self.submit(account_id=self.fb)                     # Facebook chưa gắn được nhãn AI
        with self.assertRaises(HTTPException):
            self.submit(when="now")                             # đăng khi xong cần kênh
        with self.assertRaises(HTTPException):
            kj.create_link_jobs(kj.LinkJobsIn(text="không có link"))
        with self.assertRaises(HTTPException):
            self.submit(style="vlog")                           # loại video lạ
        self.submit()
        self.assertEqual(kj.create_link_jobs(kj.LinkJobsIn(text="https://v.douyin.com/abc/"))["skipped"],
                         ["https://v.douyin.com/abc/"])        # đang xử lý -> bỏ qua

    def test_post_patch_allows_ai_label_off_and_retags(self):
        jid = self.submit(account_id=self.acc)
        self.poller.tick()
        self.fake.done()
        self.poller.tick()
        p = db.row("SELECT * FROM posts WHERE id = ?", self.job(jid)["post_id"])
        kj.check_post_patch(p, {"ai_label": False})     # nhãn AI bật sẵn nhưng người dùng tự tắt được
        fields = {"account_id": self.acc2}
        kj.check_post_patch(p, fields)
        self.assertTrue(fields["caption"].endswith("\n\n#review"))

    # ------------------------------------------------ công tắc lồng tiếng
    def no_krillin(self):
        """Mọi lời gọi Krillin đều là lỗi (việc tắt lồng tiếng không được chạm Krillin)."""
        boom = mock.Mock(side_effect=AssertionError("không được gọi Krillin khi tắt lồng tiếng"))
        p = mock.patch.multiple(kj.krillin, create_batch=boom, get_batch=boom, queue_action=boom, download=boom)
        p.start()
        self.addCleanup(p.stop)
        return boom

    def fake_source(self, video: Path):
        """Tải video gốc giả: chép video mẫu vào chỗ cần tải. Trả về danh sách link đã tải."""
        calls = []

        def download(url, dest):
            calls.append(url)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(video, dest)
            return dest
        p = mock.patch.object(kj.source_video, "download", side_effect=download)
        p.start()
        self.addCleanup(p.stop)
        return calls

    def test_dub_on_by_default_goes_through_krillin(self):
        src = self.fake_source(self.wide)
        jid = self.submit()
        self.assertIs(kj._opts(self.job(jid))["dub"], True)
        self.poller.tick()
        self.assertEqual(self.job(jid)["status"], "processing")
        self.assertEqual(len(self.fake.batches), 1)
        self.fake.done()
        self.poller.tick()
        j = self.job(jid)
        self.assertEqual(j["status"], "done", j["last_error"])
        self.assertEqual(db.row("SELECT source FROM posts WHERE id = ?", j["post_id"])["source"], "krillin")
        self.assertEqual(src, [])                               # bật lồng tiếng: Gami không tự tải video gốc
        kj.source_caption.fetch.assert_not_called()             # caption = phụ đề dịch, không viết gợi ý

    def test_no_dub_reframes_without_krillin(self):
        boom = self.no_krillin()
        src = self.fake_source(self.wide)
        jid = self.submit(dub=False, account_id=self.acc, when="now", voice_id="v1", style="story")
        self.assertEqual(kj._opts(self.job(jid)), {"dub": False, "frame": "blur"})
        self.poller.tick()
        j = self.job(jid)
        self.assertEqual(j["status"], "done", j["last_error"])
        boom.assert_not_called()
        self.assertEqual(src, ["https://v.douyin.com/abc/"])
        p = db.row("SELECT * FROM posts WHERE id = ?", j["post_id"])
        self.assertEqual((p["source"], p["ai_label"], p["link_job_id"], p["account_id"]), ("link", 0, jid, self.acc))  # nhãn AI tắt sẵn
        self.assertEqual(p["status"], "scheduled")             # không có cổng chất lượng Krillin: đăng khi xong
        self.assertEqual((p["caption"], p["result_detail"]), ("#douyin #longtieng", ""))
        info = reframe.probe(Path(p["video_path"]))
        self.assertEqual((info["width"], info["height"]), (1080, 1920))
        self.assertTrue(info["has_audio"])
        self.assertEqual(json.loads(j["video_info"])["source"], [640, 360])
        self.assertEqual(json.loads(j["video_info"])["filter"], "blur")
        self.assertEqual((j["srt_path"], j["quality_status"], j["krillin_batch_id"]), ("", "", None))
        self.assertFalse((kj.JOBS_DIR / str(jid)).exists())    # video gốc không giữ lại
        with self.assertRaises(HTTPException) as e:
            kj.link_job_action(jid, "refetch")                  # không có bản Krillin để tải lại
        self.assertEqual(e.exception.status_code, 409)
        fields = {"account_id": self.acc2}
        kj.check_post_patch(p, fields)                          # đổi kênh vẫn đổi hashtag kênh
        self.assertEqual(fields["caption"], "#review")

    # ------------------------------------------------ caption gợi ý từ mô tả gốc
    def test_no_dub_suggests_caption_from_source(self):
        self.no_krillin()
        self.fake_source(self.wide)
        kj.source_caption.fetch.return_value = DESC
        kj.source_caption.suggest.side_effect = None
        kj.source_caption.suggest.return_value = (SUGGESTED, ["meohangngay", "AIGC", "douyin"])
        jid = kj.create_link_jobs(kj.LinkJobsIn(text="https://www.douyin.com/video/7000000000000000008", dub=False,
                                                account_id=self.acc))["created"][0]
        self.poller.tick()
        j = self.job(jid)
        self.assertEqual(j["status"], "done", j["last_error"])
        kj.source_caption.fetch.assert_called_once_with("https://www.douyin.com/video/7000000000000000008")
        kj.source_caption.suggest.assert_called_once_with(DESC)
        self.assertEqual((j["source_caption"], j["caption_error"]), (DESC, ""))
        self.assertEqual(j["caption"], f"{SUGGESTED} #meohangngay #AIGC")    # #douyin đã có trong hashtag kênh
        p = db.row("SELECT * FROM posts WHERE id = ?", j["post_id"])
        self.assertEqual(p["caption"], f"{SUGGESTED} #meohangngay #AIGC\n\n#douyin #longtieng")
        self.assertEqual((p["status"], p["ai_label"]), ("draft", 0))
        fields = {"account_id": self.acc2}
        kj.check_post_patch(p, fields)                          # đổi kênh: chỉ thay khối hashtag kênh
        self.assertEqual(fields["caption"], f"{SUGGESTED} #meohangngay #AIGC\n\n#review")

    def test_no_dub_suggested_tags_only_fill_free_slots(self):
        self.no_krillin()
        self.fake_source(self.wide)
        kj.source_caption.fetch.return_value = DESC
        kj.source_caption.suggest.side_effect = None
        kj.source_caption.suggest.return_value = (SUGGESTED, ["meohangngay", "AIGC", "hoathinh", "Longtieng"])
        jid = kj.create_link_jobs(kj.LinkJobsIn(text="https://www.douyin.com/video/7000000000000000008", dub=False,
                                                account_id=self.acc))["created"][0]
        self.poller.tick()
        p = db.row("SELECT * FROM posts WHERE id = ?", self.job(jid)["post_id"])
        self.assertEqual(p["caption"], f"{SUGGESTED} #meohangngay #AIGC\n\n#douyin #longtieng")   # 2 + 2 kênh = 4
        self.assertEqual(len(hashtags.find(p["caption"])), hashtags.MAX_HASHTAGS)

    def test_no_dub_short_link_opens_douyin_video_page(self):
        self.no_krillin()
        self.fake_source(self.wide)
        jid = self.submit(dub=False)
        db.execute("UPDATE link_jobs SET source_key = 'douyin:7000000000000000008' WHERE id = ?", jid)
        self.poller.tick()
        j = self.job(jid)
        self.assertEqual(j["status"], "done", j["last_error"])
        kj.source_caption.fetch.assert_called_once_with("https://www.douyin.com/video/7000000000000000008")
        self.assertEqual((j["caption"], j["caption_error"]), ("", "Video gốc không có mô tả"))

    def test_no_dub_suggest_error_still_makes_post(self):
        self.no_krillin()
        self.fake_source(self.wide)
        kj.source_caption.fetch.return_value = DESC
        kj.source_caption.suggest.side_effect = source_caption.CaptionError("Không gọi được Claude ở http://x")
        jid = self.submit(dub=False, account_id=self.acc, when="now")
        self.poller.tick()
        j = self.job(jid)
        self.assertEqual(j["status"], "done", j["last_error"])
        self.assertIn("Claude", j["caption_error"])
        self.assertEqual(j["source_caption"], DESC)             # đã có mô tả gốc: "Tạo lại gợi ý" khỏi mở lại trang
        p = db.row("SELECT * FROM posts WHERE id = ?", j["post_id"])
        self.assertEqual((p["caption"], p["status"], p["result_detail"]), ("#douyin #longtieng", "scheduled", ""))

    def test_no_dub_suggest_can_be_turned_off(self):
        self.no_krillin()
        self.fake_source(self.wide)
        with mock.patch.object(kj, "SUGGEST", False):
            jid = self.submit(dub=False, account_id=self.acc)
            self.poller.tick()
        self.assertEqual(self.job(jid)["status"], "done", self.job(jid)["last_error"])
        kj.source_caption.fetch.assert_not_called()

    def test_suggest_endpoint(self):
        self.no_krillin()
        self.fake_source(self.wide)
        jid = self.submit(dub=False, account_id=self.acc)
        self.poller.tick()
        post_id = self.job(jid)["post_id"]
        with self.assertRaises(HTTPException) as e:             # video gốc không có mô tả
            kj.suggest_link_caption(jid, kj.SuggestIn(account_id=self.acc))
        self.assertEqual(e.exception.status_code, 502)
        self.assertIn("không có mô tả", e.exception.detail)
        kj.source_caption.fetch.return_value = DESC
        kj.source_caption.suggest.side_effect = None
        kj.source_caption.suggest.return_value = (SUGGESTED, ["meohangngay", "review"])
        r = kj.suggest_link_caption(jid, kj.SuggestIn(account_id=self.acc2))      # kênh đang chọn trong khung sửa bài
        self.assertEqual(r, {"caption": f"{SUGGESTED} #meohangngay\n\n#review", "base": f"{SUGGESTED} #meohangngay",
                             "source": DESC})
        self.assertEqual(db.row("SELECT caption FROM posts WHERE id = ?", post_id)["caption"], "#douyin #longtieng")
        self.assertEqual((self.job(jid)["caption"], self.job(jid)["caption_error"]), (f"{SUGGESTED} #meohangngay", ""))
        self.assertEqual(kj.source_caption.fetch.call_count, 3)   # lúc tạo bài, 2 lần chưa có mô tả gốc
        kj.suggest_link_caption(jid, kj.SuggestIn())             # mô tả gốc đã lưu: không mở lại trang
        self.assertEqual(kj.source_caption.fetch.call_count, 3)
        kj.suggest_link_caption(jid, kj.SuggestIn(refetch=True))
        self.assertEqual(kj.source_caption.fetch.call_count, 4)
        kj.source_caption.suggest.side_effect = source_caption.CaptionError("Claude trả kết quả lạ")
        with self.assertRaises(HTTPException):
            kj.suggest_link_caption(jid, kj.SuggestIn())
        self.assertEqual((self.job(jid)["caption"], self.job(jid)["caption_error"]),
                         (f"{SUGGESTED} #meohangngay #review", "Claude trả kết quả lạ"))   # gợi ý trước (không chọn kênh) vẫn giữ
        long = SUGGESTED + " Đoạn phim kể lại cảnh kinh điển của truyện chưởng, có cả nhạc nền hào hùng và cảnh đánh nhau."
        kj.source_caption.suggest.side_effect = None
        kj.source_caption.suggest.return_value = (long, ["meohangngay"])
        r = kj.suggest_link_caption(jid, kj.SuggestIn(account_id=self.acc))       # kênh TikTok Lite: gợi ý vừa 150 ký tự
        self.assertLessEqual(caption_len(r["caption"]), 150)
        self.assertTrue(r["caption"].endswith("\n\n#douyin #longtieng"), r["caption"])
        self.assertEqual(r["base"], f"{long} #meohangngay")
        dub = kj.create_link_jobs(kj.LinkJobsIn(text="https://www.douyin.com/video/1234567890"))["created"][0]
        with self.assertRaises(HTTPException) as e:
            kj.suggest_link_caption(dub, kj.SuggestIn())
        self.assertEqual(e.exception.status_code, 409)

    def test_no_dub_vertical_source_stays_vertical(self):
        self.no_krillin()
        self.fake_source(self.video)                            # 576×1024: video dọc sẵn
        jid = self.submit(dub=False, frame="crop")
        self.poller.tick()
        j = self.job(jid)
        self.assertEqual(j["status"], "done", j["last_error"])
        self.assertEqual(json.loads(j["video_info"])["filter"], "vertical")   # chỉ đưa về 1080×1920, không cắt
        p = db.row("SELECT * FROM posts WHERE id = ?", j["post_id"])
        self.assertEqual((p["status"], p["account_id"], p["caption"]), ("draft", None, ""))

    def test_no_dub_runs_while_krillin_down(self):
        self.fake_source(self.wide)
        dub = self.submit()                                     # việc lồng tiếng xếp trước
        plain = kj.create_link_jobs(kj.LinkJobsIn(text="https://www.douyin.com/video/7000000000000000009",
                                                  dub=False))["created"][0]
        with mock.patch.object(kj.krillin, "create_batch", side_effect=krillin.KrillinError("down")):
            self.poller.tick()
        self.assertEqual((self.job(dub)["status"], self.job(dub)["last_error"]), ("submitted", kj.NOT_RUNNING))
        self.assertEqual(self.job(plain)["status"], "done", self.job(plain)["last_error"])
        self.assertEqual(self.job(plain)["last_error"], "")

    def test_no_dub_download_error_retries_then_fails(self):
        self.no_krillin()
        jid = self.submit(dub=False)
        with mock.patch.object(kj.source_video, "download", side_effect=kj.SourceError("Douyin chặn")):
            self.poller.tick()
            j = self.job(jid)
            self.assertEqual((j["status"], j["attempts"]), ("finishing", 1))
            self.assertIn("sẽ thử lại", j["last_error"])
            self.poller.tick()
            self.poller.tick()
        j = self.job(jid)
        self.assertEqual(j["status"], "failed")
        self.assertNotIn("Krillin", j["last_error"])
        self.fake_source(self.wide)
        kj.link_job_action(jid, "retry")
        self.assertEqual(self.job(jid)["status"], "finishing")
        self.poller.tick()
        self.assertEqual(self.job(jid)["status"], "done", self.job(jid)["last_error"])

    def test_no_dub_broken_download_is_fetched_again(self):
        self.no_krillin()
        broken = self.tmp / "broken.mp4"
        broken.write_bytes(b"not a video")
        src = self.fake_source(broken)
        jid = self.submit(dub=False)
        self.poller.tick()
        self.assertEqual((self.job(jid)["status"], self.job(jid)["attempts"]), ("finishing", 1))
        self.assertFalse((kj.JOBS_DIR / str(jid) / "source.mp4").exists())    # file hỏng bị xoá để tải lại
        self.fake_source(self.wide)
        self.poller.tick()
        self.assertEqual(self.job(jid)["status"], "done", self.job(jid)["last_error"])
        self.assertEqual(len(src), 1)

    # ------------------------------------------------ bài Xiaohongshu: Gami tự tải bằng hồ sơ rednote đã đăng nhập
    XHS_ID = "6a579dd50000000021000005"
    XHS_NOTE = f"https://www.xiaohongshu.com/explore/{XHS_ID}?xsec_token=T1&xsec_source=pc_user"

    def fake_xhs(self, video: Path):
        """Hồ sơ rednote giả: note() trả thông tin bài, download() chép video mẫu. → danh sách lời gọi."""
        calls, info = [], {"id": self.XHS_ID, "kind": "video", "title": "Tiêu đề", "desc": DESC, "text": f"Tiêu đề\n{DESC}",
                           "streams": ["https://v/x.mp4"]}

        def note(url):
            calls.append(("note", url))
            return info

        def download(url, dest, i=None):
            calls.append(("download", url, i is info))
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(video, dest)
            return info
        p = mock.patch.multiple(kj.xhs_users, note=mock.Mock(side_effect=note), download=mock.Mock(side_effect=download))
        p.start()
        self.addCleanup(p.stop)
        return calls

    def test_xhs_no_dub_downloads_with_profile(self):
        self.no_krillin()
        src, calls = self.fake_source(self.wide), self.fake_xhs(self.wide)
        kj.source_caption.suggest.side_effect = None
        kj.source_caption.suggest.return_value = (SUGGESTED, ["AIGC"])
        jid = kj.create_link_jobs(kj.LinkJobsIn(text=self.XHS_NOTE, dub=False, account_id=self.acc))["created"][0]
        self.assertEqual(self.job(jid)["source_key"], f"xhs:{self.XHS_ID}")
        self.poller.tick()
        j = self.job(jid)
        self.assertEqual(j["status"], "done", j["last_error"])
        self.assertEqual(calls, [("note", self.XHS_NOTE), ("download", self.XHS_NOTE, True)])   # đọc trang bài 1 lần
        self.assertEqual(src, [])                               # không qua yt-dlp (không có cookie rednote)
        kj.source_caption.fetch.assert_not_called()
        kj.source_caption.suggest.assert_called_once_with(f"Tiêu đề\n{DESC}")
        self.assertEqual((j["source_caption"], j["caption"]), (f"Tiêu đề\n{DESC}", f"{SUGGESTED} #AIGC"))
        self.assertFalse((kj.JOBS_DIR / str(jid)).exists())

    def test_xhs_dub_uploads_file_to_krillin(self):
        calls = self.fake_xhs(self.wide)
        jid = kj.create_link_jobs(kj.LinkJobsIn(text=self.XHS_NOTE, account_id=self.acc))["created"][0]
        self.poller.tick()
        j = self.job(jid)
        self.assertEqual(j["status"], "processing", j["last_error"])
        self.assertEqual(calls, [("download", self.XHS_NOTE, False)])
        self.assertEqual(self.fake.uploads, [(f"xhs-{self.XHS_ID}.mp4", self.wide.stat().st_size)])
        self.assertEqual(self.fake.uploaded, [f"/krillin/uploads/xhs-{self.XHS_ID}.mp4"])
        self.assertEqual(self.fake.batches["b1"], self.XHS_NOTE)
        self.assertFalse((kj.JOBS_DIR / str(jid)).exists())    # Krillin giữ bản đã tải lên
        self.assertEqual(j["source_caption"], f"Tiêu đề\n{DESC}")
        self.fake.done()
        self.poller.tick()
        self.assertEqual(self.job(jid)["status"], "done", self.job(jid)["last_error"])

    def test_xhs_busy_waits_errors_retry(self):
        jid = kj.create_link_jobs(kj.LinkJobsIn(text=self.XHS_NOTE))["created"][0]
        busy = kj.xhs_users.Busy("Hồ sơ rednote đang bận (đang quét kênh) — đọc bài khi xong")
        with mock.patch.object(kj.xhs_users, "download", side_effect=busy):
            self.poller.tick()
            self.poller.tick()
        j = self.job(jid)
        self.assertEqual((j["status"], j["attempts"], j["last_error"]), ("submitted", 0, ""))   # bận: không tính lỗi
        self.assertIn("bận", j["stage"])
        with mock.patch.object(kj.xhs_users, "download", side_effect=kj.SourceError("Chưa đăng nhập rednote")):
            self.poller.tick()
            self.assertEqual((self.job(jid)["status"], self.job(jid)["attempts"]), ("submitted", 1))
            self.poller.tick()
            self.poller.tick()
        j = self.job(jid)
        self.assertEqual((j["status"], j["attempts"], self.fake.batches), ("failed", 0, {}))
        self.assertIn("Thử lại", j["last_error"])
        self.fake_xhs(self.wide)
        kj.link_job_action(jid, "retry")
        self.assertEqual(self.job(jid)["status"], "submitted")
        self.poller.tick()
        self.assertEqual(self.job(jid)["status"], "processing", self.job(jid)["last_error"])
        # tắt lồng tiếng: hồ sơ bận ở bước tải thì cũng chờ, không tính lỗi
        db.execute("UPDATE link_jobs SET status = 'canceled' WHERE id = ?", jid)
        self.no_krillin()
        plain = kj.create_link_jobs(kj.LinkJobsIn(text=self.XHS_NOTE, dub=False))["created"][0]
        with mock.patch.object(kj.xhs_users, "note", side_effect=busy):
            self.poller.tick()
        j = self.job(plain)
        self.assertEqual((j["status"], j["attempts"]), ("finishing", 0))
        self.assertIn("bận", j["stage"])

    def test_xhs_user_page_is_not_a_job(self):
        url = "https://www.xiaohongshu.com/user/profile/5a9c1a220000000000000002?xsec_token=U"
        with self.assertRaises(HTTPException) as e:
            kj.create_link_jobs(kj.LinkJobsIn(text=url))
        self.assertIn("Theo dõi kênh", e.exception.detail)
        r = kj.create_link_jobs(kj.LinkJobsIn(text=f"{url} {self.XHS_NOTE}"))
        self.assertEqual((len(r["created"]), r["skipped"]), (1, [url]))

    def test_no_dub_cancel_before_download(self):
        self.no_krillin()
        self.fake_source(self.wide)
        jid = self.submit(dub=False)
        kj.link_job_action(jid, "cancel")
        self.assertEqual(self.job(jid)["status"], "canceled")
        self.poller.tick()
        self.assertEqual(self.job(jid)["status"], "canceled")
        kj.link_job_action(jid, "retry")
        self.poller.tick()
        self.assertEqual(self.job(jid)["status"], "done", self.job(jid)["last_error"])


class SourceVideoTest(unittest.TestCase):
    """Tải video gốc khi tắt lồng tiếng: Douyin qua bộ tải Chromium của Krillin, trang khác qua yt-dlp (giả)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gami-source-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.helper = self.tmp / "douyin_source_downloader.py"
        self.helper.write_text("")
        self.calls = []

    def run_download(self, url, run, helper=None):
        with mock.patch.object(source_video, "DOUYIN_HELPER", helper or self.helper), \
                mock.patch.object(source_video.subprocess, "run", side_effect=run):
            return source_video.download(url, self.tmp / "job" / "source.mp4")

    def test_is_douyin(self):
        self.assertTrue(source_video.is_douyin("https://v.douyin.com/abc/"))
        self.assertTrue(source_video.is_douyin("https://www.iesdouyin.com/share/video/1/"))
        self.assertFalse(source_video.is_douyin("https://www.xiaohongshu.com/explore/abc"))
        self.assertFalse(source_video.is_douyin("https://notdouyin.com/x"))

    def test_douyin_uses_krillin_helper(self):
        def run(cmd, **kw):
            self.calls.append((cmd, kw))
            Path(cmd[4]).write_bytes(b"video")
            return subprocess.CompletedProcess(cmd, 0, '{"ok": true}', "")
        out = self.run_download("https://v.douyin.com/abc/", run)
        self.assertEqual(out.read_bytes(), b"video")
        cmd, kw = self.calls[0]
        self.assertEqual(cmd[1:4], ["-I", str(self.helper), "https://v.douyin.com/abc/"])
        self.assertEqual(kw["env"]["CHROMIUM_PATH"], source_video.CHROME)
        self.assertEqual(sorted(p.name for p in out.parent.iterdir()), ["source.mp4"])

    def test_douyin_error_keeps_last_line(self):
        def run(cmd, **kw):
            Path(cmd[4]).write_bytes(b"half")
            return subprocess.CompletedProcess(cmd, 1, "", "Traceback …\nRuntimeError: Không tải được video Douyin "
                                               "sau 3 phiên anonymous: Chromium không thấy video\n")
        with self.assertRaises(source_video.SourceError) as e:
            self.run_download("https://www.douyin.com/video/1", run)
        self.assertIn("Chromium không thấy video", str(e.exception))
        self.assertNotIn("RuntimeError", str(e.exception))
        self.assertEqual(list((self.tmp / "job").iterdir()), [])

    def test_other_sites_use_ytdlp(self):
        def run(cmd, **kw):
            self.calls.append(cmd)
            Path(cmd[cmd.index("-o") + 1].replace("%(ext)s", "mp4")).write_bytes(b"video")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        out = self.run_download("https://www.xiaohongshu.com/explore/abc", run)
        self.assertEqual(out.read_bytes(), b"video")
        self.assertEqual(self.calls[0][0], source_video.YTDLP)
        self.assertEqual(sorted(p.name for p in out.parent.iterdir()), ["source.mp4"])   # thư mục tạm đã dọn

    def test_douyin_without_helper_says_where_to_set_it(self):
        def run(cmd, **kw):
            return subprocess.CompletedProcess(cmd, 1, "", "ERROR: [Douyin] 1: Fresh cookies (not necessarily logged in) are needed")
        with self.assertRaises(source_video.SourceError) as e:
            self.run_download("https://www.douyin.com/video/1", run, helper=self.tmp / "missing.py")
        self.assertIn("GAMI_DOUYIN_DOWNLOADER", str(e.exception))
        self.assertIn("Fresh cookies", str(e.exception))


class FakeResponse:
    def __init__(self, body: dict):
        self.body = json.dumps(body).encode()

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class SourceCaptionTest(unittest.TestCase):
    """Mô tả gốc (DOM Douyin, yt-dlp giả) và caption Claude viết lại (shim giả)."""

    DOM = ('<html><head><title>周末在家，送给大家。\n本片由libTV创作   #猫咪日常 &amp; #AIGC @DOU+小助手 - 抖音</title>'
           '<meta name="description" content="周末在家 - A-B-C｜作者丙于20261001发布在抖音，已经收获了1.6万个喜欢" data-rh="true">'
           '<meta name="lark:url:video_title" content="周末在家，送给大家。 本片由 - 抖音" data-rh="true">'
           '</head><body></body></html>')

    def test_douyin_desc_from_dom(self):
        self.assertEqual(source_caption.douyin_desc(self.DOM),
                         "周末在家，送给大家。\n本片由libTV创作 #猫咪日常 & #AIGC @DOU+小助手")   # <title> đủ nhất
        no_title = self.DOM.replace("<title>", "<!--").replace("</title>", "-->")
        self.assertEqual(source_caption.douyin_desc(no_title), "周末在家，送给大家。 本片由")
        only_meta = no_title.replace("lark:url:video_title", "x")
        self.assertEqual(source_caption.douyin_desc(only_meta), "周末在家")
        dashed = '<meta name="description" content="A - B - C - X-Y于20261001发布在抖音，已经收获了1个喜欢">'
        self.assertEqual(source_caption.douyin_desc(dashed), "A - B - C")      # chỉ cắt đoạn "- tác giả于ngày…"
        blocked = "<html><head><title>在抖音记录美好生活20261102 - 抖音</title></head></html>"
        self.assertEqual(source_caption.douyin_desc(blocked), "")       # trang bị chặn: tiêu đề chung, không phải mô tả
        self.assertEqual(source_caption.douyin_desc(""), "")

    def test_douyin_page_not_loaded_tries_new_session(self):
        loading = "<html><head></head><body>视频数据加载中</body></html>"
        with mock.patch.object(source_caption, "_douyin_dom", side_effect=[loading, self.DOM]) as dom:
            self.assertIn("libTV", source_caption.fetch("https://www.douyin.com/video/1"))
        self.assertEqual(dom.call_count, 2)
        with mock.patch.object(source_caption, "_douyin_dom", return_value=loading) as dom:
            with self.assertRaises(source_caption.CaptionError) as e:
                source_caption.fetch("https://www.douyin.com/video/1")
        self.assertEqual(dom.call_count, source_caption.DOUYIN_SESSIONS)
        self.assertIn("Tạo lại gợi ý", str(e.exception))

    def test_parse_reply(self):
        cap, tags = source_caption.parse_reply(
            'Đây: {"caption": "\u201cCuối tuần rảnh @DOU+小助手 nên mình làm phim #vui\u201d", '
            '"hashtags": ["meohangngay", "AIGC", "动画", "#hoathinh", "Hoạt hình", "meohangngay"]}')
        self.assertEqual(cap, "Cuối tuần rảnh nên mình làm phim")
        self.assertEqual(tags, ["meohangngay", "AIGC", "hoathinh", "vui"])   # bỏ chữ Trung, bỏ trùng (không phân biệt hoa thường)
        self.assertEqual(source_caption.parse_reply("Câu hay quá #hoathinh\n\n\n\ndòng hai"),
                         ("Câu hay quá\n\ndòng hai", ["hoathinh"]))      # Claude trả chữ thường, không phải JSON
        twice = ('{"caption": "Bản đầu.", "hashtags": ["a", "vothuat"]}\n\nWait, sửa lại:\n\n'
                 '{"caption": "Bản sửa.", "hashtags": ["hoathinh"]}')
        self.assertEqual(source_caption.parse_reply(twice), ("Bản sửa.", ["hoathinh"]))   # Claude tự sửa: lấy bản cuối
        with self.assertRaises(source_caption.CaptionError):
            source_caption.parse_reply('{"caption": "", "hashtags": ["动画"]}')
        with self.assertRaises(source_caption.CaptionError):                    # JSON hỏng: không điền chữ lạ vào caption
            source_caption.parse_reply('{"caption": "Câu", "hashtags": [')

    def test_clean_tag_and_compose(self):
        self.assertEqual(source_caption.clean_tag("Hoạt hình đỉnh cao!"), "Hoathinhdinhcao")
        self.assertEqual(source_caption.clean_tag("#AIGC"), "AIGC")
        self.assertEqual(source_caption.clean_tag("猫咪"), "")
        self.assertEqual(source_caption.clean_tag("2026"), "")
        self.assertEqual(source_caption.compose("Câu.", ["hoathinh", "Douyin"], "#douyin, longtieng"), "Câu. #hoathinh")
        self.assertEqual(source_caption.compose("", ["hoathinh"]), "#hoathinh")
        self.assertEqual(source_caption.compose("Câu.", []), "Câu.")

    def test_suggest_calls_claude_shim(self):
        seen = []

        def urlopen(req, timeout):
            seen.append((req, timeout))
            reply = json.dumps({"caption": SUGGESTED, "hashtags": ["meohangngay", "AIGC"]}, ensure_ascii=False)
            return FakeResponse({"choices": [{"message": {"role": "assistant", "content": reply}}]})
        with mock.patch.object(source_caption.urllib.request, "urlopen", side_effect=urlopen):
            self.assertEqual(source_caption.suggest(DESC), (SUGGESTED, ["meohangngay", "AIGC"]))
        req, timeout = seen[0]
        self.assertEqual(req.full_url, source_caption.LLM_URL)
        body = json.loads(req.data)
        self.assertEqual(body["model"], source_caption.LLM_MODEL)
        self.assertEqual([m["role"] for m in body["messages"]], ["system", "user"])
        self.assertEqual(body["messages"][1]["content"], DESC)
        self.assertNotIn("Authorization", req.headers)            # shim không cần key
        self.assertGreater(timeout, 118)

    def test_suggest_errors(self):
        down = urllib.error.URLError(ConnectionRefusedError(61, "Connection refused"))
        with mock.patch.object(source_caption.urllib.request, "urlopen", side_effect=down):
            with self.assertRaises(source_caption.CaptionError) as e:
                source_caption.suggest(DESC)
        self.assertIn(source_caption.LLM_URL, str(e.exception))
        with mock.patch.object(source_caption.urllib.request, "urlopen", return_value=FakeResponse({"oops": 1})):
            with self.assertRaises(source_caption.CaptionError):
                source_caption.suggest(DESC)

    def test_fetch_douyin_reads_dom_and_others_use_ytdlp(self):
        with mock.patch.object(source_caption, "_douyin_dom", return_value=self.DOM) as dom:
            self.assertIn("libTV", source_caption.fetch("https://www.douyin.com/video/7000000000000000008"))
        dom.assert_called_once_with("https://www.douyin.com/video/7000000000000000008")
        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"title": "Tiêu đề", "description": "Mô tả  "}), "")
        with mock.patch.object(source_caption.subprocess, "run", side_effect=run):
            self.assertEqual(source_caption.fetch("https://www.xiaohongshu.com/explore/abc"), "Mô tả")
        self.assertEqual(calls[0][0], source_caption.YTDLP)
        self.assertIn("--skip-download", calls[0])
        with mock.patch.object(source_caption.subprocess, "run",
                               return_value=subprocess.CompletedProcess([], 1, "", "ERROR: Unsupported URL\n")):
            with self.assertRaises(source_caption.CaptionError) as e:
                source_caption.fetch("https://example.com/v")
        self.assertIn("Unsupported URL", str(e.exception))

    def test_douyin_without_chrome(self):
        with mock.patch.object(source_caption, "CHROME", "/khong/co/chrome"):
            with self.assertRaises(source_caption.CaptionError) as e:
                source_caption.fetch("https://www.douyin.com/video/1")
        self.assertIn("CHROMIUM_PATH", str(e.exception))


if __name__ == "__main__":
    unittest.main()
