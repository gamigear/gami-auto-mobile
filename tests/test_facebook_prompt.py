"""Kiểm thử hộp thoại TikTok xin xem email và bạn bè Facebook (Fold3 R5CT00AAAAA, @kenhtruyen, 08–09/11/2026).

Hộp thoại "Cho phép TikTok có quyền truy cập vào email và danh sách bạn bè trên Facebook của bạn?" (OK / Không cho
phép) che cả màn: cây giao diện chỉ còn hộp thoại, back không tắt được. Bài #161 và #164 hỏng 3 lần với "Không về
được trang Hồ sơ"; lần đầu nó bật lên ngay sau khi bấm Hồ sơ nên "Không đọc được @username". Giờ Gami chọn
"Không cho phép" (chỉ với hộp thoại có chữ Facebook của chính app, không đụng hộp thoại xin quyền khác).

Chạy: .venv/bin/python -m unittest discover -s tests -t . -v
Không đụng máy thật: adb shell và uiautomator là đồ giả theo màn hình thật của Fold3.
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("GAMI_DATA_DIR", tempfile.mkdtemp(prefix="gami-test-"))
os.environ.setdefault("GAMI_NO_WORKER", "1")

from gami import hub  # noqa: E402
from gami.social import FacebookPoster  # noqa: E402
from gami.tiktok import StepError, TikTokPoster  # noqa: E402

TT = "com.ss.android.ugc.trill"
# Chữ thật trong cây giao diện (có ký tự định hướng ở đầu)
FB_PROMPT = ("‎‎Cho phép TikTok có quyền truy cập vào email và danh sách bạn bè trên Facebook của bạn?‎ "
             "⁨Thông tin này sẽ được sử dụng để cải thiện trải nghiệm TikTok cho bạn…⁩")
MEDIA_PROMPT = "Cho phép TikTok truy cập ảnh và video trên thiết bị này?"


class TikTokPhone:
    """Fold3: TikTok (user 0) ở Trang chủ hoặc Hồ sơ. `dialog` = chữ hộp thoại đang che màn (None = không có):
    lúc đó chỉ thấy hộp thoại, back không tắt được. Back ở Trang chủ thoát ra màn chính của máy."""

    def __init__(self, screen="feed", dialog=None, pop_on_profile=False):
        self.screen, self.dialog, self.pop_on_profile = screen, dialog, pop_on_profile
        self.backs, self.taps = 0, []

    def shell(self, cmd):
        if cmd.startswith("dumpsys activity activities"):
            comp = ("com.sec.android.app.launcher/.activities.LauncherActivity" if self.screen == "launcher"
                    else f"{TT}/com.ss.android.ugc.aweme.main.MainActivity")
            return f"topResumedActivity=ActivityRecord{{4f5fe50 u0 {comp} t12}}\n"
        if cmd.startswith("cmd package resolve-activity"):
            return f"priority=0\n{TT}/com.ss.android.ugc.aweme.splash.SplashActivity\n"
        if cmd.startswith("am start"):
            self.screen = "feed"
            return "Starting: Intent { ... }\n"
        return ""

    def visible(self) -> tuple[set, set]:
        """(text, content-desc) đang thấy."""
        if self.dialog:
            buttons = {"OK", "Không cho phép"}
            return {self.dialog} | buttons, set()
        if self.screen == "profile":
            return {"@kenhtruyen", "Video"}, {"Hồ sơ"}
        if self.screen == "feed":
            return {"Đề xuất"}, {"Hồ sơ"}
        return set(), set()

    def __call__(self, **kw):
        texts, descs = self.visible()
        if kw.get("packageName") not in (None, TT):
            texts, descs = set(), set()
        if "textContains" in kw:
            hits = [t for t in texts if kw["textContains"] in t]
        elif "textStartsWith" in kw:
            hits = [t for t in texts if t.startswith(kw["textStartsWith"])]
        elif "description" in kw:
            hits = [kw["description"]] if kw["description"] in descs else []
        else:
            hits = [kw["text"]] if kw.get("text") in texts else []
        el = mock.MagicMock()
        el.exists = bool(hits)
        el.wait.return_value = bool(hits)
        el.get_text.return_value = hits[0] if hits else None
        el.click.side_effect = lambda: self.tap(hits[0])
        return el

    def tap(self, label):
        self.taps.append(label)
        if self.dialog:
            if label in ("OK", "Không cho phép"):
                self.dialog = None
            return
        if label == "Hồ sơ":
            self.screen = "profile"
            if self.pop_on_profile:
                self.dialog, self.pop_on_profile = FB_PROMPT, False

    def press(self, key):
        self.backs += 1
        if self.dialog:
            return
        if self.screen == "feed":
            self.screen = "launcher"
        elif self.screen == "profile":
            self.screen = "feed"

    def window_size(self):
        return 1768, 2208

    def swipe(self, *a, **kw):
        pass


class FacebookPromptTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gami-fb-prompt-"))
        self.phone = TikTokPhone()
        for p in (mock.patch.object(TikTokPoster, "shell", lambda poster, cmd: self.phone.shell(cmd)),
                  mock.patch.object(hub, "adb_device", return_value=None),
                  mock.patch("gami.tiktok.u2.connect", return_value=mock.MagicMock()),
                  mock.patch("gami.tiktok.human_pause"),
                  mock.patch("gami.tiktok.time.sleep")):
            p.start()
            self.addCleanup(p.stop)

    def poster(self, cls=TikTokPoster):
        p = cls("R5CT00AAAAA", debug_dir=self.tmp)
        p.d = self.phone
        return p

    def test_prompt_over_feed_is_denied_then_profile_opens(self):
        """Như bài #161/#164 sáng 09/11: hộp thoại che Trang chủ, không thấy nút Hồ sơ."""
        self.phone.dialog = FB_PROMPT
        p = self.poster()
        self.assertEqual(p.current_account(), "kenhtruyen")
        self.assertEqual(self.phone.screen, "profile")
        self.assertIn("Không cho phép", self.phone.taps)
        self.assertNotIn("OK", self.phone.taps)

    def test_prompt_popping_up_on_profile_is_denied(self):
        """Như bài #164 lần đầu (23:00 08/11): hộp thoại bật lên ngay sau khi bấm Hồ sơ, che @username."""
        self.phone.pop_on_profile = True
        p = self.poster()
        self.assertEqual(p.current_account(), "kenhtruyen")
        self.assertEqual(self.phone.taps, ["Hồ sơ", "Không cho phép"])

    def test_old_behaviour_back_never_closes_it(self):
        """Không từ chối thì back mãi không tắt -> lỗi như log 08–09/11."""
        self.phone.dialog = FB_PROMPT
        p = self.poster()
        with mock.patch.object(TikTokPoster, "deny_facebook_access", return_value=False), \
             self.assertRaisesRegex(StepError, "Không về được trang Hồ sơ"):
            p.go_profile()
        self.assertEqual(self.phone.backs, 5)

    def test_other_permission_prompt_left_alone(self):
        """Hộp thoại xin quyền ảnh/video cũng có nút "Không cho phép": không bấm, để người dùng tự cho phép."""
        self.phone.dialog = MEDIA_PROMPT
        p = self.poster()
        self.assertFalse(p.deny_facebook_access())
        p.dismiss_popups()
        self.assertEqual(self.phone.taps, [])
        self.assertEqual(self.phone.dialog, MEDIA_PROMPT)

    def test_facebook_app_never_uses_it(self):
        """Trong app Facebook chữ "Facebook" có khắp nơi: không tự bấm "Không cho phép"."""
        self.phone.dialog = FB_PROMPT
        p = FacebookPoster.__new__(FacebookPoster)
        p.d, p.pkg = self.phone, TT
        self.assertFalse(p.deny_facebook_access())
        self.assertEqual(self.phone.taps, [])


if __name__ == "__main__":
    unittest.main()
