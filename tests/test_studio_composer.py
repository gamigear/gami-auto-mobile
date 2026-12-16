"""Màn soạn bài dở của TikTok Studio và cú chạm nhầm "Nhật ký của bạn" (R3CN00CCCCC, @kenhreview, 08/11/2026).

1. Bài #163 (Nháp, nhãn AI) lỗi trong set_ai_label: bảng "Gắn nhãn nội dung do AI tạo" (Bật / Để sau) hiện đúng lúc
   vừa thấy công tắc, đọc công tắc báo UiObjectNotFoundError. Giờ xử lý bảng rồi tìm lại công tắc.
2. StudioPoster không có abandon(): màn soạn bài dở nằm lại. Giờ back + "Bỏ" tới khi rời hẳn, cuối cùng tắt app.
3. Bài #165: bước kiểm tài khoản bấm lùi, màn sửa video cũ của #163 hiện lại. Nút "Nhật ký của bạn" (đăng thẳng lên
   Nhật ký) nằm đúng chỗ thanh tab dưới cùng, bị chạm, bài lên công khai lúc 23:03. Giờ go_home bỏ màn soạn bài
   trước khi đi tiếp, và mọi cú chạm vào "Nhật ký của bạn" (hay "Đăng" ngoài lúc đăng có chủ ý) đều bị chặn.

Chạy: .venv/bin/python -m unittest tests.test_studio_composer -v
Không đụng máy thật: màn hình Studio là đồ giả, toạ độ lấy từ bản dump thật
(tests/fixtures/studio_editor_story_20261108.xml, studio_ai_prompt_20261108.xml — debug/ lúc 23:03:03 và 22:59:04).
"""

import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from xml.sax.saxutils import quoteattr

os.environ.setdefault("GAMI_DATA_DIR", tempfile.mkdtemp(prefix="gami-test-"))
os.environ.setdefault("GAMI_NO_WORKER", "1")

import uiautomator2 as u2  # noqa: E402

from gami import hub, tiktok  # noqa: E402
from gami.social import FacebookPoster  # noqa: E402
from gami.tiktok import PostJob, PostResult, StepError, StudioPoster, no_tap_zones  # noqa: E402

FIX = Path(__file__).parent / "fixtures"
PKG = "com.ss.android.tt.creator"
MAIN = "com.ss.android.ugc.aweme.main.MainActivity"
SETTINGS = "com.ss.android.ugc.aweme.setting.ui.SettingContainerActivity"
# Tên activity soạn bài của Studio chưa đo được: tên giả không khớp COMPOSER_ACTIVITY_RE, để phải nhận theo màn hình.
EDITOR_ACT = "com.ss.android.ugc.aweme.lv.LvEditorActivity"
LAUNCHER = "com.sec.android.app.launcher/.activities.LauncherActivity"
BUTTON = "android.widget.Button"
STORY = "Nhật ký của bạn"
HOME_TAB = (107, 2213)          # tab "Trang chủ" của Studio trên S20 Ultra (ảnh 230218_draft_done), x = 40 × 1080/405


class Clock:
    """Thay module time trong gami.tiktok: sleep chỉ cộng giờ giả, các vòng chờ có hạn giờ chạy xong ngay."""

    def __init__(self):
        self.t = 1000.0

    def time(self):
        return self.t

    def sleep(self, s):
        self.t += s

    def strftime(self, fmt):
        return "20261108_230303"


def N(text="", desc="", cls="android.view.View", b=(0, 0, 10, 10), click=False, checkable=False, checked=False,
      name="", kids=()):
    return {"text": text, "desc": desc, "cls": cls, "b": b, "click": click, "checkable": checkable,
            "checked": checked, "name": name or text or desc, "kids": list(kids), "pkg": PKG}


def flat(nodes):
    for n in nodes:
        yield n
        yield from flat(n["kids"])


def matches(n, kw):
    for k, v in kw.items():
        if k == "text" and n["text"] != v:
            return False
        if k == "textMatches" and not re.fullmatch(v, n["text"]):
            return False
        if k == "textStartsWith" and not (n["text"] and n["text"].startswith(v)):
            return False
        if k == "description" and n["desc"] != v:
            return False
        if k == "descriptionMatches" and not re.fullmatch(v, n["desc"]):
            return False
        if k == "descriptionStartsWith" and not (n["desc"] and n["desc"].startswith(v)):
            return False
        if k == "className" and n["cls"] != v:
            return False
        if k == "packageName" and n["pkg"] != v:
            return False
        if k in ("clickable", "checkable") and n["click" if k == "clickable" else "checkable"] != v:
            return False
        if k == "resourceIdMatches":
            return False
    return True


class El:
    """Như UiObject của uiautomator2: selector được tìm lại mỗi lần dùng; click() đi qua phone.click(x, y)
    (u2 gọi session.click), nên đi qua cả lớp chặn chạm của Gami."""

    def __init__(self, phone, kw):
        self.phone, self.kw = phone, kw

    def _nodes(self):
        hits = [n for n in self.phone.visible() if matches(n, self.kw)]
        if hits and "descriptionStartsWith" in self.kw and self.phone.late_prompt:
            # Bảng nhắc nhãn AI hiện ngay sau khi Gami vừa thấy công tắc (bài #163, 22:59:04)
            self.phone.late_prompt = False
            self.phone.stack.append("ai_prompt")
        return hits

    def _one(self):
        hits = [n for n in self.phone.visible() if matches(n, self.kw)]
        if not hits:
            raise u2.UiObjectNotFoundError(-32001, "UiObjectNotFoundException", self.kw)
        return hits[0]

    @property
    def exists(self):
        return bool(self._nodes())

    def wait(self, timeout=None):
        return self.exists

    @property
    def info(self):
        n = self._one()
        x1, y1, x2, y2 = n["b"]
        return {"bounds": {"left": x1, "top": y1, "right": x2, "bottom": y2}, "checked": n["checked"],
                "text": n["text"], "contentDescription": n["desc"]}

    def get_text(self):
        return self._one()["text"]

    def click(self):
        x1, y1, x2, y2 = self._one()["b"]
        self.phone.click((x1 + x2) / 2, (y1 + y2) / 2)

    def __iter__(self):
        return iter([El(self.phone, {**self.kw, "_i": i}) for i, _ in enumerate(self._nodes())])


NAV = [N(desc=d, cls="android.widget.FrameLayout", b=(216 * i, 2150, 216 * (i + 1), 2274), click=True)
       for i, d in enumerate(["Trang chủ", "Phân tích", "Tạo", "Hộp thư", "Quản lý"])]
COMPOSER = {"editor", "dialog", "post", "options", "ai_prompt"}
MODAL = {"dialog", "ai_prompt"}


class FakeStudio:
    """Studio (user 0) trên S20 Ultra 1080×2400. `stack`: các màn từ dưới lên, màn cuối là màn đang hiện.
    back: bảng nhắc AI -> Tùy chọn khác -> màn Đăng -> trình sửa video -> hộp thoại "Bỏ video?" (che hết trình sửa);
    back ở Trang chủ: app lùi xuống, lộ màn bên dưới. "Bỏ": bỏ cả luồng soạn bài. am start: Trang chủ.
    `posted` ghi lại mọi lần bài bị đưa đi (nháp / công khai / nhật ký) — test nào cũng phải biết rõ."""

    def __init__(self, *stack, composer_act=EDITOR_ACT):
        self.stack = list(stack) or ["launcher"]
        self.composer_act = composer_act
        self.ai_on = False
        self.late_prompt = False           # bảng nhắc nhãn AI hiện ngay sau khi thấy công tắc
        self.prompt_on_switch = False      # chạm công tắc lần đầu thì ra bảng nhắc thay vì bật
        self.switch_dead = False           # chạm công tắc không ăn
        self.editor_back_noop = False      # back ở trình sửa video không làm gì
        self.resurface_on_manage = 0       # số lần chạm tab Quản lý mà trình sửa video cũ lại hiện lên
        self.taps, self.posted, self.calls = [], [], []
        self.backs = 0

    # ----- màn hình -----
    def screen(self, name):
        if name in ("home", "manage"):
            extra = ([N(cls="android.widget.ImageView", b=(960, 150, 1040, 230), click=True, name="avatar")]
                     if name == "manage" else [N(text="Tải lên", cls=BUTTON, b=(40, 470, 1040, 560), click=True)])
            return NAV + extra
        if name == "settings":
            return [N(text="Cài đặt và quyền riêng tư"), N(text="Sửa hồ sơ", click=True, b=(0, 400, 1080, 500))]
        if name == "editor":       # theo dump thật 230303_error.xml
            return [N(desc="Quay lại", cls="android.widget.ImageView", b=(32, 138, 137, 243), click=True),
                    N(desc="Cài đặt", cls=BUTTON, b=(933, 137, 1080, 274), click=True,
                      kids=[N(cls="android.widget.ImageView", b=(970, 170, 1043, 243))]),
                    N(cls="android.widget.FrameLayout", b=(32, 2129, 534, 2245), click=True, name=STORY,
                      kids=[N(cls="android.widget.LinearLayout", b=(70, 2143, 496, 2230),
                              kids=[N(text=STORY, cls="android.widget.TextView", b=(173, 2160, 496, 2213))])]),
                    N(cls="android.widget.LinearLayout", b=(545, 2129, 1048, 2245), click=True, name="Tiếp",
                      kids=[N(text="Tiếp", cls="android.widget.TextView", b=(753, 2160, 839, 2213))])]
        if name == "dialog":
            return [N(text="Bỏ video này?", b=(100, 1100, 980, 1200)),
                    N(text="Bỏ", cls=BUTTON, b=(100, 1300, 980, 1420), click=True),
                    N(text="Hủy", cls=BUTTON, b=(100, 1450, 980, 1570), click=True)]
        if name == "post":
            return [N(text="Phương tiện của bạn…", cls="android.widget.EditText", b=(40, 400, 1040, 700), click=True),
                    N(desc="Ai cũng có thể xem bài đăng này", b=(0, 900, 1080, 1000), click=True),
                    N(desc="Tùy chọn khác", b=(0, 1000, 1080, 1100), click=True),
                    N(text="Nháp", cls=BUTTON, b=(40, 2129, 520, 2245), click=True),
                    N(text="Đăng", cls=BUTTON, b=(560, 2129, 1040, 2245), click=True)]
        if name == "options":
            return [N(desc="Nội dung do AI tạo", b=(0, 900, 1080, 1040), click=True, checkable=True,
                      checked=self.ai_on)]
        if name == "ai_prompt":    # theo dump thật 225904_error.xml
            return [N(text="Gắn nhãn nội dung do AI tạo", b=(186, 1268, 894, 1472)),
                    N(text="Bật", cls=BUTTON, b=(84, 1942, 996, 2079), click=True),
                    N(text="Để sau", cls=BUTTON, b=(84, 2095, 996, 2232), click=True)]
        return []

    def top(self):
        return self.stack[-1]

    def visible(self):
        return list(flat(self.screen(self.top())))

    def activity(self):
        top = self.top()
        if top == "launcher":
            return LAUNCHER
        act = self.composer_act if top in COMPOSER else SETTINGS if top == "settings" else MAIN
        return f"{PKG}/{act}"

    def leave_composer(self):
        while self.stack and self.top() in COMPOSER:
            self.stack.pop()
        if not self.stack:
            self.stack = ["launcher"]

    # ----- adb shell -----
    def shell(self, cmd):
        self.calls.append(cmd)
        if cmd.startswith("dumpsys activity activities"):
            return f"  topResumedActivity=ActivityRecord{{4f5fe50 u0 {self.activity()} t412}}\n"
        if cmd.startswith("cmd package resolve-activity"):
            return f"priority=0\n{PKG}/com.ss.android.ugc.aweme.splash.SplashActivity\n"
        if cmd.startswith("am force-stop"):
            self.stack = ["launcher"]
            return ""
        if cmd.startswith("am start"):
            if self.top() == "launcher":
                self.stack.append("home")
            return "Starting: Intent { ... }\n"
        return ""

    # ----- uiautomator -----
    def __call__(self, **kw):
        return El(self, kw)

    def app_current(self):
        return {"package": self.activity().split("/")[0]}

    def window_size(self):
        return 1080, 2400

    def swipe_ext(self, *a, **kw):
        pass

    def swipe(self, *a, **kw):
        pass

    def dump_hierarchy(self, compressed=False):
        def xml(n):
            x1, y1, x2, y2 = n["b"]
            attrs = (f'text={quoteattr(n["text"])} content-desc={quoteattr(n["desc"])} class="{n["cls"]}" '
                     f'package="{n["pkg"]}" clickable="{str(n["click"]).lower()}" '
                     f'checkable="{str(n["checkable"]).lower()}" checked="{str(n["checked"]).lower()}" '
                     f'bounds="[{x1},{y1}][{x2},{y2}]"')
            return f"<node {attrs}>{''.join(xml(k) for k in n['kids'])}</node>"
        return ('<?xml version="1.0" encoding="UTF-8"?><hierarchy rotation="0">'
                + "".join(xml(n) for n in self.screen(self.top())) + "</hierarchy>")

    def press(self, key):
        assert key == "back", key
        self.backs += 1
        top = self.top()
        if top == "editor":
            if not self.editor_back_noop:
                self.stack.append("dialog")
        elif top != "launcher":
            self.stack.pop()
            if not self.stack:
                self.stack = ["launcher"]

    def click(self, x, y):
        """Cú chạm thật: phần tử bấm được trên cùng có chứa điểm (x, y)."""
        hit = None
        for n in self.visible():
            x1, y1, x2, y2 = n["b"]
            if n["click"] and x1 <= x <= x2 and y1 <= y <= y2:
                hit = n
        if hit is None:
            return
        label = hit["name"]
        self.taps.append(label)
        top = self.top()
        if label == "Bỏ":
            self.leave_composer()
        elif label == "Hủy":
            self.stack.pop()
        elif label == "Bật":
            self.ai_on = True
            self.stack.pop()
        elif label == "Để sau":
            self.stack.pop()
        elif label == "Nội dung do AI tạo":
            if self.prompt_on_switch:
                self.prompt_on_switch = False
                self.stack.append("ai_prompt")
            elif not self.switch_dead:
                self.ai_on = not self.ai_on
        elif label == "Tiếp":
            self.stack.append("post")
        elif label == "Tùy chọn khác":
            self.stack.append("options")
        elif label in ("Nháp", "Đăng", STORY):
            self.posted.append({"Nháp": "draft", "Đăng": "public", STORY: "story"}[label])
            self.leave_composer()
            self.stack.append("home")
        elif label == "Quản lý" and top in ("home", "manage"):
            if self.resurface_on_manage:
                self.resurface_on_manage -= 1
                self.stack.append("editor")
            else:
                self.stack[-1] = "manage"
        elif label == "Trang chủ" and top in ("home", "manage"):
            self.stack[-1] = "home"
        elif label == "avatar":
            self.stack.append("settings")


class StudioCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gami-studio-composer-"))
        for p in (mock.patch.object(hub, "adb_device", return_value=None),
                  mock.patch("gami.tiktok.u2.connect", return_value=mock.MagicMock()),
                  mock.patch("gami.tiktok.human_pause"),
                  mock.patch.object(tiktok, "time", Clock())):
            p.start()
            self.addCleanup(p.stop)

    def studio(self, phone):
        self.phone = phone
        p = StudioPoster("R3CN00CCCCC", debug_dir=self.tmp)
        p.shell = phone.shell
        p.d = phone
        p.guard_taps(phone)        # như TikTokPoster.__init__ làm với máy thật
        return p

    def assertNothingPosted(self):
        self.assertEqual(self.phone.posted, [])
        self.assertNotIn(STORY, self.phone.taps)
        self.assertNotIn("Đăng", self.phone.taps)


# ---------------------------------------------------------------------------

class NoTapZonesTest(unittest.TestCase):
    def test_story_button_in_real_dump_covers_home_tab(self):
        """Dump thật lúc 23:03:03: cả khung bấm được của "Nhật ký của bạn", không chỉ chữ. Tab "Trang chủ" của
        Studio nằm gọn trong khung đó — một cú chạm về tab lúc trình sửa video hiện lại là đăng lên Nhật ký."""
        zones = no_tap_zones((FIX / "studio_editor_story_20261108.xml").read_bytes(), PKG)
        self.assertEqual(zones, [(STORY, (32, 2129, 534, 2245))])
        x1, y1, x2, y2 = zones[0][1]
        self.assertTrue(x1 <= HOME_TAB[0] <= x2 and y1 <= HOME_TAB[1] <= y2)

    def test_fold3_editor_dump(self):
        self.assertEqual(no_tap_zones((FIX / "studio_editor.xml").read_bytes(), PKG), [(STORY, (27, 1983, 879, 2082))])

    def test_ai_prompt_dump_has_nothing_to_block(self):
        self.assertEqual(no_tap_zones((FIX / "studio_ai_prompt_20261108.xml").read_bytes(), PKG), [])

    def test_post_button_blocked_unless_allowed(self):
        xml = FakeStudio("post").dump_hierarchy()
        self.assertEqual(no_tap_zones(xml, PKG), [("Đăng", (560, 2129, 1040, 2245))])
        self.assertEqual(no_tap_zones(xml, PKG, allow_post=True), [])

    def test_other_app_ignored(self):
        xml = FakeStudio("editor").dump_hierarchy().replace(PKG, "com.ss.android.ugc.trill")
        self.assertEqual(no_tap_zones(xml, PKG), [])


class TapGuardTest(StudioCase):
    def test_stale_home_tab_tap_on_editor_is_blocked(self):
        """Ca #165: tưởng còn ở Trang chủ, chạm tab dưới cùng — đúng lúc đó trình sửa video cũ đã hiện lại."""
        p = self.studio(FakeStudio("launcher", "editor"))
        with self.assertRaisesRegex(StepError, "Đã chặn một cú chạm vào nút 'Nhật ký của bạn'"):
            p.d.click(*HOME_TAB)
        with self.assertRaisesRegex(StepError, "Nhật ký của bạn"):
            p.d.click(0.1, 0.92)                         # toạ độ tương đối = (108, 2208)
        with self.assertRaises(StepError):
            p.d(text=STORY).click()
        self.assertEqual(self.phone.taps, [])
        self.assertNothingPosted()

    def test_other_taps_pass(self):
        p = self.studio(FakeStudio("launcher", "editor"))
        p.d(text="Tiếp").click()
        self.assertEqual((self.phone.taps, self.phone.top()), (["Tiếp"], "post"))
        p.d(text="Nháp", className=BUTTON).click()       # nút Nháp ngay cạnh nút Đăng: không bị chặn
        self.assertEqual(self.phone.posted, ["draft"])

    def test_post_button_only_while_publishing(self):
        p = self.studio(FakeStudio("launcher", "editor", "post"))
        with self.assertRaisesRegex(StepError, "'Đăng'"):
            p.d(text="Đăng", className=BUTTON).click()
        self.assertEqual(self.phone.posted, [])
        p.publish_tap = True
        p.d(text="Đăng", className=BUTTON).click()
        self.assertEqual(self.phone.posted, ["public"])

    def test_guard_only_on_real_tiktok_devices_and_not_nested(self):
        dev = mock.MagicMock(spec=u2.Device)
        with mock.patch("gami.tiktok.u2.connect", return_value=dev):
            p = StudioPoster("R3CN00CCCCC", debug_dir=self.tmp)
        raw = vars(p.d)["_gami_raw_click"]
        p.guard_taps(p.d)
        self.assertIs(vars(p.d)["_gami_raw_click"], raw)    # bọc lại không lồng thêm lớp
        with mock.patch("gami.tiktok.u2.connect", return_value=mock.MagicMock(spec=u2.Device)):
            fb = FacebookPoster("R3CN00CCCCC", debug_dir=self.tmp)
        self.assertNotIn("_gami_raw_click", vars(fb.d))     # Facebook / YouTube: không chặn

    def test_compose_allows_post_button_only_for_the_post_tap(self):
        for mode, want in (("post", ["public"]), ("draft", ["draft"])):
            with self.subTest(mode=mode):
                p = self.studio(FakeStudio("launcher", "editor"))
                seen = []
                raw = vars(self.phone)["_gami_raw_click"]

                def spy(x, y, raw=raw, p=p, seen=seen):
                    seen.append(p.publish_tap)
                    raw(x, y)
                self.phone._gami_raw_click = spy
                p.guard_taps(self.phone)
                stub = dict(pick_video_share=mock.Mock(), set_caption=mock.Mock(), check_caption=mock.Mock(),
                            snapshot=mock.Mock(return_value=self.tmp / "s.png"))
                with mock.patch.multiple(p, **stub):
                    res = p._compose(PostJob(video=Path("a.mp4"), caption="c", mode=mode, verify=False),
                                     "c", "/sdcard/DCIM/GamiAuto/a.mp4", "content://media/external/video/media/1")
                self.assertIsInstance(res, PostResult)
                self.assertEqual(self.phone.posted, want)
                self.assertEqual(seen, [False, mode == "post"])     # "Tiếp", rồi nút Nháp / Đăng
                self.assertFalse(p.publish_tap)


class StudioAbandonTest(StudioCase):
    def test_abandon_from_ai_prompt_after_error(self):
        """Ca #163 lúc 22:59:04: lỗi khi bảng nhắc nhãn AI đang che trang Tùy chọn khác."""
        p = self.studio(FakeStudio("launcher", "editor", "post", "options", "ai_prompt"))
        self.assertTrue(p._in_composer())
        p.abandon()
        self.assertEqual(self.phone.stack, ["launcher"])
        self.assertEqual(self.phone.taps, ["Bỏ"])          # không bấm "Bật", không bấm gì khác
        self.assertEqual(self.phone.backs, 4)              # bảng nhắc, Tùy chọn khác, màn Đăng, trình sửa video
        self.assertFalse(self.phone.ai_on)
        self.assertFalse(any(c.startswith("am force-stop") for c in self.phone.calls))
        self.assertNothingPosted()

    def test_abandon_by_activity_name(self):
        p = self.studio(FakeStudio("launcher", "post",
                                   composer_act="com.ss.android.ugc.aweme.creativetool.CreationActivity"))
        with mock.patch.object(p, "_composer_marks", return_value=False):
            self.assertTrue(p._in_composer())
            self.phone.stack = ["launcher", "editor", "post"]
            p.abandon()
        self.assertEqual((self.phone.stack, self.phone.taps), (["launcher"], ["Bỏ"]))

    def test_outside_composer_does_nothing(self):
        for stack in (["launcher"], ["launcher", "home"], ["launcher", "home", "settings"]):
            p = self.studio(FakeStudio(*stack))
            self.assertFalse(p._in_composer())
            p.abandon()
            self.assertEqual((self.phone.stack, self.phone.taps, self.phone.backs), (stack, [], 0))

    def test_other_profile_is_not_ours(self):
        p = self.studio(FakeStudio("launcher", "editor"))
        p.user = 10                                        # Studio (Island): bản ở hồ sơ chính không phải của bài
        self.assertFalse(p._in_composer())

    def test_force_stop_when_back_never_leaves(self):
        phone = FakeStudio("launcher", "editor")
        phone.editor_back_noop = True
        p = self.studio(phone)
        p.abandon()
        self.assertIn(f"am force-stop --user 0 {PKG}", phone.calls)
        self.assertEqual(phone.stack, ["launcher"])
        self.assertNothingPosted()

    def test_abandon_never_raises(self):
        p = self.studio(FakeStudio("launcher", "editor"))
        with mock.patch.object(self.phone, "press", side_effect=RuntimeError("uiautomator chết")):
            with self.assertLogs("gami.tiktok", "WARNING"):
                p.abandon()

    def test_run_error_before_publish_abandons_after_screenshot(self):
        """Lỗi trong _compose (chưa bấm Nháp/Đăng): chụp màn lỗi, rồi bỏ màn soạn bài."""
        p = self.studio(FakeStudio("launcher"))
        order = []

        def compose(*a):
            self.phone.stack += ["editor", "post", "options", "ai_prompt"]
            raise u2.UiObjectNotFoundError(-32001, "UiObjectNotFoundException", {})
        stub = dict(push_video=mock.Mock(return_value="/sdcard/DCIM/GamiAuto/a.mp4"),
                    media_uri=mock.Mock(return_value="content://media/external/video/media/1"),
                    open_share=mock.Mock(), _compose=compose,
                    snapshot=mock.Mock(side_effect=lambda tag: order.append(self.phone.top()) or self.tmp / "e.png"))
        with mock.patch.multiple(p, **stub):
            with self.assertRaises(u2.UiObjectNotFoundError) as cm:
                p.run(PostJob(video=Path("a.mp4"), caption="c", mode="draft", ai_label=True))
        self.assertEqual(order, ["ai_prompt"])            # ảnh lỗi là màn lỗi
        self.assertEqual(cm.exception.screenshot, self.tmp / "e.png")
        self.assertEqual(self.phone.stack, ["launcher"])
        self.assertNothingPosted()


class StudioGoHomeTest(StudioCase):
    def test_editor_resurfacing_after_back_is_discarded(self):
        """Ca #165: đang ở Cài đặt (bước kiểm tài khoản), back làm lộ trình sửa video cũ của #163. Trước đây bước
        sau chạm tab dưới cùng; giờ bỏ trình sửa video rồi mới về Trang chủ."""
        p = self.studio(FakeStudio("launcher", "editor", "settings"))
        p._tab("studio_nav_manage")
        self.assertEqual(self.phone.top(), "manage")
        self.assertEqual(self.phone.taps, ["Bỏ", "Quản lý"])
        self.assertNothingPosted()

    def test_leftover_composer_in_front(self):
        p = self.studio(FakeStudio("launcher", "editor", "post"))
        p.go_home()
        self.assertEqual(self.phone.stack, ["launcher", "home"])
        self.assertEqual(self.phone.taps, ["Bỏ"])
        self.assertNothingPosted()

    def test_after_pressing_publish_composer_is_not_discarded(self):
        p = self.studio(FakeStudio("launcher", "editor"))
        p.pressed_publish = True
        self.assertFalse(p._leave_composer())
        self.assertEqual((self.phone.taps, self.phone.backs), ([], 0))

    def test_avatar_menu_when_editor_resurfaces_after_tab_tap(self):
        """Trình sửa video hiện lại sau khi chạm tab Quản lý: nút Cài đặt của nó cũng giống "ảnh đại diện"
        (ô vuông nhỏ góc phải trên) — không chạm, bỏ màn đó rồi về tab lại."""
        phone = FakeStudio("launcher", "home")
        phone.resurface_on_manage = 1
        p = self.studio(phone)
        p._open_avatar_menu()
        self.assertEqual(phone.top(), "settings")
        self.assertEqual(phone.taps, ["Quản lý", "Bỏ", "Quản lý", "avatar"])
        self.assertNothingPosted()

    def test_editor_keeps_resurfacing_gives_up(self):
        phone = FakeStudio("launcher", "home")
        phone.resurface_on_manage = 5
        p = self.studio(phone)
        with self.assertRaisesRegex(StepError, "cứ hiện lại"):
            p._open_avatar_menu()
        self.assertNotIn("avatar", phone.taps)
        self.assertNothingPosted()


class SetAiLabelTest(StudioCase):
    def post_screen(self, **flags):
        phone = FakeStudio("launcher", "editor", "post")
        for k, v in flags.items():
            setattr(phone, k, v)
        return self.studio(phone)

    def test_prompt_right_after_switch_found(self):
        """Ca #163: thấy công tắc, rồi bảng "Bật / Để sau" hiện đè lên — trước đây UiObjectNotFoundError."""
        p = self.post_screen(late_prompt=True)
        p.set_ai_label()
        self.assertTrue(self.phone.ai_on)
        self.assertEqual(self.phone.top(), "post")
        self.assertEqual(self.phone.taps, ["Tùy chọn khác", "Bật"])
        self.assertNothingPosted()

    def test_prompt_instead_of_toggle(self):
        p = self.post_screen(prompt_on_switch=True)
        p.set_ai_label()
        self.assertTrue(self.phone.ai_on)
        self.assertEqual(self.phone.taps, ["Tùy chọn khác", "Nội dung do AI tạo", "Bật"])
        self.assertEqual(self.phone.top(), "post")

    def test_plain_toggle_and_already_on(self):
        p = self.post_screen()
        p.set_ai_label()
        self.assertEqual((self.phone.ai_on, self.phone.taps), (True, ["Tùy chọn khác", "Nội dung do AI tạo"]))
        self.phone.taps.clear()
        p.set_ai_label()                                   # đã bật: không chạm công tắc (chạm là tắt)
        self.assertEqual((self.phone.ai_on, self.phone.taps), (True, ["Tùy chọn khác"]))

    def test_switch_does_not_turn_on(self):
        p = self.post_screen(switch_dead=True)
        with self.assertRaisesRegex(StepError, "không ăn"):
            p.set_ai_label()
        self.assertEqual(self.phone.top(), "post")         # đã back về màn Đăng


if __name__ == "__main__":
    unittest.main()
