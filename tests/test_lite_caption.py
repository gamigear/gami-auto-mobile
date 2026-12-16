"""Kiểm thử mô tả dài trên TikTok Lite và màn soạn bài dở (bài thật, kênh kenhhangngay, 04–07/11/2026).

1. Ô mô tả của Lite chỉ giữ 152 ký tự đầu ("Đã vượt quá giới hạn ký tự") -> caption dài được cắt trước
   (giữ hashtag cuối), còn nếu app vẫn cắt thì báo rõ và không thử lại.
2. Lần lỗi trước để lại màn Đăng của Lite: back chỉ lùi về trình chỉnh sửa rồi đóng/mở menu "Hủy bỏ", nên bước về
   trang Tôi kẹt ("Không về được trang Tôi"). Giờ bấm "Hủy bỏ" để thoát, và lỗi trước khi bấm Đăng thì thoát luôn.

Chạy: .venv/bin/python -m unittest discover -s tests -t . -v
Không đụng máy thật: adb shell và uiautomator là đồ giả theo màn hình thật của Fold3 R5CT00AAAAA.
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("GAMI_DATA_DIR", tempfile.mkdtemp(prefix="gami-test-"))
os.environ.setdefault("GAMI_NO_WORKER", "1")

from gami import hub  # noqa: E402
from gami.tiktok import (CaptionCutError, LitePoster, PostJob, PostResult, StepError,  # noqa: E402
                         TikTokPoster, caption_len, shorten_caption)

TAGS = "#meo&cho #trending #giadinhvuive"
# Caption dài kiểu lời thoại (câu tự đặt, cùng cỡ với ca lỗi gặp trên máy)
BODY_154 = ("Này. Hôm nay trời đẹp, mình ra vườn chơi nhé? Vâng. Đợi cháu lấy cái mũ đã. Nhanh lên nào! Nắng sắp gắt rồi. "
            "Ô kìa! Mèo Mun! Đừng giẫm lên luống rau. Không sao đâu, đất còn mềm lắm. Mình trồng thêm cây gì bây giờ "
            "nhỉ? Cà chua! Dưa leo! Cà chua! Trồng cả hai luôn! Mèo Mun! Đừng đào. Mau ra đây nào! "
            "Cái xẻng nhỏ để đâu mất rồi ấy nhỉ! Vừa nãy cháu còn thấy nó ở cạnh thùng tưới! Ông ơi! Mèo đang ngồi lên cái xẻng "
            "kia rồi! Thật thế à? Ông ơi. Ông có mệt không? Nghỉ tay uống nước nhé? Ừm.")
CAPTION_154 = BODY_154 + "\n\n" + TAGS
# Ô mô tả đọc lại trên máy (07/11 18:35): đúng 152 ký tự đầu
SHOWN_154 = CAPTION_154[:152]

LITE = "com.zhiliaoapp.musically.go"
CREATION = "com.ss.android.ugc.aweme.creativetool.CreationActivity"


class ShortenCaptionTest(unittest.TestCase):
    def test_lite_kept_152_chars(self):
        self.assertEqual(caption_len(SHOWN_154), 152)
        self.assertTrue(SHOWN_154.endswith("Kh"))

    def test_post_154_keeps_hashtags_and_cuts_at_sentence(self):
        short = shorten_caption(CAPTION_154, 150)
        self.assertLessEqual(caption_len(short), 150)
        self.assertTrue(short.endswith("\n\n" + TAGS))
        body = short[:-len("\n\n" + TAGS)]
        self.assertTrue(BODY_154.startswith(body))
        self.assertEqual(body[-1], "!")          # dừng ở cuối câu ("Ô kìa!"), không thêm "…"
        self.assertGreater(len(body), 100)

    def test_short_caption_unchanged(self):
        self.assertEqual(shorten_caption("  Câu ngắn #a #b \n", 150), "Câu ngắn #a #b")

    def test_word_cut_adds_ellipsis_without_half_words(self):
        text = "Không dấu câu nào cả mà dài lắm lắm " * 6 + "\n\n#tag1 #tag2"
        short = shorten_caption(text, 150)
        self.assertLessEqual(caption_len(short), 150)
        body, tags = short.split("\n\n")
        self.assertEqual(tags, "#tag1 #tag2")
        self.assertTrue(body.endswith("…"))
        self.assertTrue(text.startswith(body[:-1] + " "))      # cắt ở cuối từ

    def test_emoji_counts_two(self):
        self.assertEqual(caption_len("😀"), 2)
        short = shorten_caption("Xin chào 😀 " * 20 + "#x #y", 150)
        self.assertLessEqual(caption_len(short), 150)
        self.assertGreater(len(short.encode("utf-16-le")) // 2, len(short))
        self.assertTrue(short.endswith("… #x #y"))

    def test_too_many_tags_dropped_from_end(self):
        tags = " ".join(f"#chude{i:04d}" for i in range(12))       # 12 × 10 ký tự
        short = shorten_caption("Một câu rất dài. " * 10 + "\n\n" + tags, 150)
        self.assertLessEqual(caption_len(short), 150)
        kept = short.split("\n\n")[1].split()
        self.assertEqual(kept, tags.split()[:len(kept)])           # hashtag đầu được giữ, bỏ từ cuối
        self.assertGreater(len(short.split("\n\n")[0]), 40)

    def test_only_hashtags(self):
        short = shorten_caption(" ".join(f"#tag{i:03d}" for i in range(40)), 150)
        self.assertLessEqual(caption_len(short), 150)
        self.assertTrue(short.startswith("#tag000 #tag001"))
        self.assertNotIn("…", short)


class CaptionLimitsTest(unittest.TestCase):
    """Bảng giới hạn ô mô tả cho giao diện (/api/state caption_limits) và bài "Từ link": cắt y như poster lúc đăng."""

    def test_limits(self):
        from gami.posters import CAPTION_LIMITS
        self.assertEqual(CAPTION_LIMITS, {"lite": 150, "lite_island": 150, "lite_xspace": 150})

    def test_fit_caption_same_as_poster(self):
        from gami.posters import fit_caption
        self.assertEqual(fit_caption(CAPTION_154, "lite"), shorten_caption(CAPTION_154, 150))
        self.assertEqual(fit_caption(CAPTION_154, "lite_island"), shorten_caption(CAPTION_154, 150))
        for app in ("tiktok", "studio", "facebook", "ios_tiktok", None):
            self.assertEqual(fit_caption(CAPTION_154, app), CAPTION_154)
        self.assertEqual(fit_caption(" Câu ngắn #a \n", "lite"), " Câu ngắn #a \n")     # vừa ô: không đụng tới


class PosterCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gami-lite-caption-"))
        self.phone = LeftoverLite()
        for p in (mock.patch.object(TikTokPoster, "shell", lambda poster, cmd: self.phone.shell(cmd)),
                  mock.patch.object(hub, "adb_device", return_value=None),
                  mock.patch("gami.tiktok.u2.connect", return_value=mock.MagicMock()),
                  mock.patch("gami.tiktok.human_pause"),
                  mock.patch("gami.tiktok.time.sleep")):
            p.start()
            self.addCleanup(p.stop)

    def lite(self, ui=True):
        p = LitePoster("R5CT00AAAAA", debug_dir=self.tmp)
        if ui:
            p.d = self.phone
        return p


class CheckCaptionTest(PosterCase):
    def shown(self, text):
        self.phone.screen, self.phone.caption = "post", text
        return self.lite()

    def test_cut_by_app_is_clear_and_not_retried(self):
        p = self.shown(SHOWN_154)
        with self.assertRaisesRegex(CaptionCutError, r"TikTok Lite cắt mô tả còn 152/\d+ ký tự") as cm:
            p.check_caption(CAPTION_154)
        self.assertFalse(cm.exception.retry)

    def test_other_mismatch_still_retried(self):
        p = self.shown("Mô tả của bài khác")
        with self.assertRaisesRegex(StepError, "Mô tả không khớp") as cm:
            p.check_caption(CAPTION_154)
        self.assertNotIsInstance(cm.exception, CaptionCutError)

    def test_same_text_ok(self):
        self.shown(CAPTION_154 + " ").check_caption(CAPTION_154)


class FitCaptionTest(PosterCase):
    def test_lite_cuts_and_notes(self):
        p = self.lite()
        p.caption_note = ""
        short = p.fit_caption(CAPTION_154)
        self.assertEqual(short, shorten_caption(CAPTION_154, 150))
        self.assertIn(f"Mô tả cắt còn {caption_len(short)}/{caption_len(CAPTION_154)} ký tự", p.caption_note)
        self.assertIn("TikTok Lite nhận tối đa 150", p.caption_note)

    def test_lite_short_caption_untouched(self):
        p = self.lite()
        p.caption_note = ""
        self.assertEqual(p.fit_caption("Câu ngắn #a"), "Câu ngắn #a")
        self.assertEqual(p.caption_note, "")

    def test_tiktok_has_no_limit(self):
        self.phone.screen = "home"
        p = TikTokPoster("R5CT00AAAAA", debug_dir=self.tmp)
        p.caption_note = ""
        self.assertEqual(p.fit_caption(CAPTION_154), CAPTION_154)
        self.assertEqual(p.caption_note, "")


class RunTest(PosterCase):
    def run_lite(self, mode="stop", **over):
        p = self.lite(ui=False)
        btn = mock.MagicMock()
        stub = dict(push_video=mock.Mock(return_value="/sdcard/DCIM/GamiAuto/a.mp4"),
                    media_uri=mock.Mock(return_value="content://media/external/video/media/1"),
                    open_share=mock.Mock(), pick_video_share=mock.Mock(), set_caption=mock.Mock(),
                    check_caption=mock.Mock(), find=mock.Mock(return_value=btn), require_app=mock.Mock(),
                    snapshot=mock.Mock(return_value=self.tmp / "shot.png"), abandon=mock.Mock(),
                    dismiss_popups=mock.Mock())
        stub.update(over)
        with mock.patch.multiple(p, **stub):
            try:
                return p, stub, p.run(PostJob(video=Path("a.mp4"), caption=CAPTION_154, mode=mode))
            except StepError as e:
                return p, stub, e

    def test_uses_short_caption_and_reports_it(self):
        p, stub, res = self.run_lite()
        short = shorten_caption(CAPTION_154, 150)
        stub["set_caption"].assert_called_once_with(short)
        self.assertIsInstance(res, PostResult)
        self.assertIn("Mô tả cắt còn", res.detail)
        stub["abandon"].assert_not_called()      # "stop": giữ màn Đăng cho người xem

    def test_error_before_post_leaves_composer_after_screenshot(self):
        order = []
        p, stub, err = self.run_lite(
            set_caption=mock.Mock(side_effect=StepError("Không thấy ô mô tả")),
            snapshot=mock.Mock(side_effect=lambda tag: order.append("snapshot") or self.tmp / f"{tag}.png"),
            abandon=mock.Mock(side_effect=lambda: order.append("abandon")))
        self.assertIsInstance(err, StepError)
        self.assertEqual(order, ["snapshot", "abandon"])     # ảnh lỗi là màn lỗi, không phải màn sau khi huỷ
        self.assertEqual(err.screenshot, self.tmp / "error.png")

    def test_error_after_pressing_post_keeps_screen(self):
        p, stub, err = self.run_lite(mode="draft", confirm_dialogs=mock.Mock(side_effect=StepError("x")))
        self.assertIsInstance(err, StepError)
        self.assertTrue(p.pressed_publish)
        stub["abandon"].assert_not_called()
        self.assertFalse(hasattr(err, "screenshot"))


class LeftoverLite:
    """Fold3 07/11 18:45, Lite (user 0) chỉ còn CreationActivity: màn Đăng của lần lỗi trước.
    back: màn Đăng -> trình chỉnh sửa -> menu chỉ có "Hủy bỏ" <-> đóng menu. Bấm "Hủy bỏ": CreationActivity đóng,
    về màn chính của máy. `am start` Lite: Trang chủ có tab "Tôi"; bấm "Tôi": hồ sơ @kenhhangngay."""

    SCREENS = {
        "post": {"Đăng", "Bản nháp", "Ai cũng có thể xem bài đăng này", "Tùy chọn khác", "EditText"},
        "editor": {"Creative back", "Âm thanh", "Tiếp"},
        "home": {"Trang chủ", "Tôi"},
        "profile": {"Tôi", "@kenhhangngay"},
        "launcher": set(),
    }

    def __init__(self):
        self.screen, self.menu, self.caption = "post", False, ""
        self.backs, self.taps, self.calls = 0, [], []

    # ----- adb shell -----
    def shell(self, cmd):
        self.calls.append(cmd)
        if cmd.startswith("dumpsys activity activities"):
            comp = ("com.sec.android.app.launcher/.activities.LauncherActivity" if self.screen == "launcher"
                    else f"{LITE}/{CREATION}" if self.screen in ("post", "editor")
                    else f"{LITE}/.mini.MainActivity")
            return f"topResumedActivity=ActivityRecord{{4f5fe50 u0 {comp} t388}}\n"
        if cmd.startswith("cmd package resolve-activity"):
            return f"priority=0\n{LITE}/com.ss.android.ugc.aweme.splash.SplashActivity\n"
        if cmd.startswith("am start"):
            self.screen = "home"
            return "Starting: Intent { ... }\n"
        return ""

    # ----- uiautomator -----
    def visible(self):
        return self.SCREENS[self.screen] | ({"Hủy bỏ"} if self.menu else set())

    def __call__(self, **kw):
        on = self.visible()
        el = mock.MagicMock()
        if "textStartsWith" in kw:
            hits = [t for t in on if t.startswith(kw["textStartsWith"])]
        elif kw.get("className") == "android.widget.EditText":
            hits = ["EditText"] if "EditText" in on else []
        else:
            label = kw.get("text") or kw.get("description")
            hits = [label] if label in on else []
        el.exists = bool(hits)
        el.wait.return_value = bool(hits)
        el.get_text.return_value = self.caption if hits == ["EditText"] else (hits[0] if hits else None)
        el.click.side_effect = lambda: self.tap(hits[0])
        return el

    def tap(self, label):
        self.taps.append(label)
        if label == "Hủy bỏ":
            self.screen, self.menu = "launcher", False
        elif label == "Tôi":
            self.screen = "profile"

    def press(self, key):
        self.backs += 1
        if self.screen == "post":
            self.screen = "editor"
        elif self.screen == "editor":
            self.menu = not self.menu

    def window_size(self):
        return 1768, 2208

    def swipe(self, *a, **kw):
        pass


class LeftoverComposerTest(PosterCase):
    def test_go_profile_discards_leftover_composer(self):
        p = self.lite()
        p.go_profile()
        self.assertEqual(self.phone.screen, "profile")
        self.assertEqual(self.phone.taps, ["Hủy bỏ", "Tôi"])
        self.assertEqual(self.phone.backs, 2)        # màn Đăng -> trình chỉnh sửa -> menu
        self.assertTrue(any(c.startswith("am start") for c in self.phone.calls))
        self.assertEqual(p.current_account(), "kenhhangngay")

    def test_back_alone_never_leaves_composer(self):
        """Hành vi cũ (và sau khi đã bấm Đăng: không huỷ gì): back chỉ đóng/mở menu -> báo lỗi như log 06–07/11."""
        p = self.lite()
        p.pressed_publish = True
        with self.assertRaisesRegex(StepError, "Không về được trang Tôi"):
            p.go_profile()
        self.assertNotIn("Hủy bỏ", self.phone.taps)
        self.assertEqual(self.phone.screen, "editor")

    def test_abandon_from_menu_and_outside_composer(self):
        self.phone.screen, self.phone.menu = "editor", True
        p = self.lite()
        p.abandon()
        self.assertEqual((self.phone.taps, self.phone.backs, self.phone.screen), (["Hủy bỏ"], 0, "launcher"))
        self.phone.screen = "home"
        p.abandon()                                   # không ở màn soạn bài: không bấm gì
        self.assertEqual((self.phone.taps, self.phone.backs), (["Hủy bỏ"], 0))


class WorkerTest(unittest.TestCase):
    """Worker: ảnh lỗi lấy từ e.screenshot (chụp trước khi thoát màn soạn bài); app cắt mô tả thì không thử lại."""

    @classmethod
    def setUpClass(cls):
        import contextlib
        import shutil
        from gami.app import db, hub_stage, proxies
        from gami.app import worker as worker_mod
        cls.db, cls.worker_mod = db, worker_mod
        cls.tmp = Path(tempfile.mkdtemp(prefix="gami-lite-worker-"))
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)

        @contextlib.contextmanager
        def video_for(p, serial, ios=False):
            yield Path("/tmp/v.mp4"), ""
        for p in (mock.patch.object(db, "DB_PATH", cls.tmp / "gami.db"),
                  mock.patch.object(db, "MEDIA_DIR", cls.tmp / "media"),
                  mock.patch.object(db, "THUMB_DIR", cls.tmp / "thumbs"),
                  mock.patch.object(hub_stage, "video_for", video_for), mock.patch.object(hub_stage, "after_run"),
                  mock.patch.object(proxies, "blocks_app", return_value=None), mock.patch.object(proxies, "ensure")):
            p.start()
            cls.addClassCleanup(p.stop)
        db.init()
        db.execute("INSERT INTO devices(serial) VALUES ('S1')")
        cls.acc = db.execute("INSERT INTO accounts(device_serial, platform, username, jitter_min, created_at) "
                             "VALUES ('S1', 'lite', 'kenhhangngay', 0, ?)", db.now())

    def run_post(self, error):
        db = self.db
        pid = db.execute(
            "INSERT INTO posts(account_id, video_path, video_name, caption, visibility, action, status, run_at, "
            "created_at, updated_at) VALUES (?, '/tmp/v.mp4', 'v.mp4', ?, 'public', 'post', 'scheduled', ?, ?, ?)",
            self.acc, CAPTION_154, db.now(), db.now(), db.now())
        poster = mock.Mock(pressed_publish=False)
        poster.run.side_effect = error
        poster.snapshot.return_value = Path("debug/sau_khi_huy.png")
        with mock.patch.object(self.worker_mod, "make_poster", return_value=poster):
            self.worker_mod.Worker().run_post(db.row(
                "SELECT p.*, a.username, a.platform, a.device_serial, a.sound_default FROM posts p "
                "JOIN accounts a ON a.id = p.account_id WHERE p.id = ?", pid))
        return db.row("SELECT * FROM posts WHERE id = ?", pid), poster

    def test_screenshot_taken_before_abandon_is_kept(self):
        err = StepError("Không thấy ô mô tả")
        err.screenshot = Path("debug/man_loi.png")
        p, poster = self.run_post(err)
        self.assertEqual((p["status"], p["screenshot"]), ("scheduled", "debug/man_loi.png"))   # vẫn thử lại
        poster.snapshot.assert_not_called()

    def test_caption_cut_fails_without_retry(self):
        p, poster = self.run_post(CaptionCutError("TikTok Lite cắt mô tả còn 152/1018 ký tự"))
        self.assertEqual(p["status"], "failed")
        self.assertIn("152/1018", p["last_error"])
        self.assertEqual(p["screenshot"], "debug/sau_khi_huy.png")


if __name__ == "__main__":
    unittest.main()
