"""Đọc TikTok ID của Studio ở màn Sửa hồ sơ (lỗi "Không đọc được TikTok ID…", bài thật ngày 03/11/2026).

Logcat Fold3 R5CT00AAAAA: Gami bấm "Sửa hồ sơ" 0,65 s sau khi màn Cài đặt mở, lúc màn còn đang trượt vào,
Android không giao cú chạm cho cửa sổ nào nên ProfileEditActivity không mở. Bấm xong giờ phải thấy màn
Sửa hồ sơ mở, không thì bấm lại.

Chạy: .venv/bin/python -m unittest tests.test_studio_account -v
Không đụng máy thật: màn hình Studio là đồ giả.
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("GAMI_DATA_DIR", tempfile.mkdtemp(prefix="gami-test-"))
os.environ.setdefault("GAMI_NO_WORKER", "1")

from gami import tiktok  # noqa: E402
from gami.tiktok import StepError, StudioPoster, studio_tiktok_id  # noqa: E402

PKG = "com.ss.android.tt.creator"
SETTINGS = "com.ss.android.ugc.aweme.setting.ui.SettingContainerActivity"
EDIT = "com.ss.android.ugc.profile.business.ur.ui.ProfileEditActivity"
MAIN = "com.ss.android.ugc.aweme.main.MainActivity"


def node(text="", desc="", pkg=PKG):
    return f'<node text="{text}" content-desc="{desc}" package="{pkg}" bounds="[0,0][10,10]" />'


def hierarchy(*nodes):
    return f'<?xml version="1.0"?><hierarchy rotation="0">{"".join(nodes)}</hierarchy>'


EDIT_SCREEN = hierarchy(node(text="Sửa hồ sơ"), node(desc="Tên, An"), node(desc="TikTok ID, kenhlite"),
                        node(text="Tiểu sử"), node(text="tiktok.com/@kenhlite"))


class StudioIdParseTest(unittest.TestCase):
    def test_button_desc(self):
        self.assertEqual(studio_tiktok_id(EDIT_SCREEN, PKG), "kenhlite")

    def test_link_line_fallback(self):
        xml = hierarchy(node(text="Sửa hồ sơ"), node(text="tiktok.com/@kenh.lite_99"))
        self.assertEqual(studio_tiktok_id(xml, PKG), "kenh.lite_99")
        xml = hierarchy(node(text="https://www.tiktok.com/@kenhlite/"))
        self.assertEqual(studio_tiktok_id(xml, PKG), "kenhlite")

    def test_bio_link_is_not_the_id(self):
        xml = hierarchy(node(text="Theo dõi kênh phụ tiktok.com/@kenhphu nhé"), node(desc="TikTok ID"))
        self.assertIsNone(studio_tiktok_id(xml, PKG))

    def test_desc_wins_over_link(self):
        xml = hierarchy(node(text="tiktok.com/@cu"), node(desc="TikTok ID, moi"))
        self.assertEqual(studio_tiktok_id(xml, PKG), "moi")

    def test_other_package_and_empty(self):
        self.assertIsNone(studio_tiktok_id(hierarchy(node(desc="TikTok ID, x", pkg="com.android.systemui")), PKG))
        self.assertIsNone(studio_tiktok_id(hierarchy(node(text="Quản lý")), PKG))


class Clock:
    """Thay module time trong gami.tiktok: sleep chỉ cộng giờ giả, test chạy ngay."""

    def __init__(self):
        self.t = 1000.0

    def time(self):
        return self.t

    def sleep(self, s):
        self.t += s

    def strftime(self, fmt):
        return "20261103_112900"


class FakeStudio:
    """Màn hình Studio giả: Quản lý -> Cài đặt -> Sửa hồ sơ. `lost` = số cú bấm Sửa hồ sơ bị mất."""

    def __init__(self, lost=0, edit_xml=EDIT_SCREEN):
        self.screen, self.lost, self.edit_xml = "manage", lost, edit_xml
        self.log: list[str] = []

    def open_menu(self):
        self.screen = "settings"
        self.log.append("menu")

    def find(self, key, timeout=15, **kw):
        self.log.append(f"find:{key}")
        studio = self

        class El:
            def click(self):
                studio.log.append("click")
                if studio.screen == "settings":
                    if studio.lost:
                        studio.lost -= 1
                    else:
                        studio.screen = "edit"
        return El()

    def top_activity(self):
        return {"manage": MAIN, "settings": SETTINGS, "edit": EDIT}[self.screen]

    def dump(self, compressed=False):
        return self.edit_xml if self.screen == "edit" else hierarchy(node(text="Cài đặt và quyền riêng tư"))

    def go_home(self):
        self.log.append(f"home<-{self.screen}")
        self.screen = "manage"

    def snapshot(self, tag):
        self.log.append(f"snap:{tag}@{self.screen}")
        return Path(f"/tmp/{tag}.png")


class StudioCurrentAccountTest(unittest.TestCase):
    def poster(self, fake):
        p = StudioPoster.__new__(StudioPoster)
        p.pkg = PKG
        p.d = mock.Mock()
        p.d.dump_hierarchy.side_effect = fake.dump
        p._open_avatar_menu = fake.open_menu
        p.find = fake.find
        p.top_activity = fake.top_activity
        p.go_home = fake.go_home
        p.snapshot = fake.snapshot
        p.dismiss_popups = lambda: None
        return p

    def setUp(self):
        patcher = mock.patch.object(tiktok, "time", Clock())
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_reads_id_first_try(self):
        fake = FakeStudio()
        self.assertEqual(self.poster(fake).current_account(), "kenhlite")
        self.assertEqual(fake.log.count("click"), 1)
        self.assertEqual(fake.log[-1], "home<-edit")

    def test_lost_tap_is_retried(self):
        # Ca #70 lúc 11:28: cú bấm đầu bị mất, màn vẫn là Cài đặt -> bấm lại.
        fake = FakeStudio(lost=1)
        self.assertEqual(self.poster(fake).current_account(), "kenhlite")
        self.assertEqual(fake.log.count("click"), 2)
        self.assertEqual(fake.log.count("menu"), 1)

    def test_reopens_menu_when_all_taps_lost(self):
        fake = FakeStudio(lost=3)
        self.assertEqual(self.poster(fake).current_account(), "kenhlite")
        self.assertEqual(fake.log.count("menu"), 2)

    def test_gives_up_with_screenshot_of_stuck_screen(self):
        fake = FakeStudio(lost=99)
        with self.assertRaises(StepError) as cm:
            self.poster(fake).current_account()
        msg = str(cm.exception)
        self.assertIn("Không đọc được TikTok ID ở màn Sửa hồ sơ của Studio", msg)
        self.assertIn("không mở được màn Sửa hồ sơ", msg)
        self.assertIn("studio_no_id.png", msg)
        # Chụp lúc còn kẹt ở Cài đặt, rồi mới về Trang chủ
        self.assertEqual(fake.log[-2:], ["snap:studio_no_id@settings", "home<-settings"])
        self.assertEqual(fake.log.count("click"), 6)

    def test_edit_screen_without_id(self):
        fake = FakeStudio(edit_xml=hierarchy(node(text="Sửa hồ sơ")))
        with self.assertRaises(StepError) as cm:
            self.poster(fake).current_account()
        self.assertIn("màn Sửa hồ sơ không có TikTok ID", str(cm.exception))
        self.assertEqual(fake.log[-2:], ["snap:studio_no_id@edit", "home<-edit"])


class TopActivityTest(unittest.TestCase):
    def test_parses_dumpsys_line(self):
        p = StudioPoster.__new__(StudioPoster)
        line = f"  topResumedActivity=ActivityRecord{{2b20783 u10 {PKG}/{SETTINGS} t342}}\n"
        with mock.patch.object(StudioPoster, "shell", return_value=line):
            self.assertEqual(p.top_activity(), SETTINGS)
        with mock.patch.object(StudioPoster, "shell", return_value=""):
            self.assertEqual(p.top_activity(), "")


if __name__ == "__main__":
    unittest.main()
