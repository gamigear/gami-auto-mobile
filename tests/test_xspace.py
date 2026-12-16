"""Kiểm thử app song song (XSpace, "Ứng dụng kép" của MIUI, user 999): chọn đúng user khi mở app, nhận đúng hồ sơ.

Chạy: .venv/bin/python -m unittest tests.test_xspace -v
Không đụng máy thật: adb shell là đồ giả theo đầu ra thật của Redmi Note 10S AB1CD2EFGHIJ34KL (13/12/2026).
"""

import unittest

from tests.test_island import IslandCase, FakePhone, TRILL  # dựng sẵn GAMI_DATA_DIR / GAMI_NO_WORKER

from gami.posters import APPS, DRAFT_APPS, POSTERS  # noqa: E402
from gami.tiktok import StepError, TikTokPoster  # noqa: E402

USERS_REDMI = "Users:\n\tUserInfo{0:Chủ sở hữu:c13} running\n\tUserInfo{999:XSpace:801010} running\n"
# Fold3: không có XSpace (Dual App của Samsung là user 95 "DUAL_APP", chưa hỗ trợ)
USERS_FOLD3 = ("Users:\n\tUserInfo{0:Chủ sở hữu:4c13} running\n\tUserInfo{10: Island :1030} running\n"
               "\tUserInfo{95:DUAL_APP:20001010} running\n")


class RegistryTest(unittest.TestCase):
    def test_xspace_apps_mirror_main_apps(self):
        for key in ("tiktok", "lite", "studio"):
            main, dual = APPS[key], APPS[f"{key}_xspace"]
            self.assertEqual((dual.package, dual.share_activity), (main.package, main.share_activity))
            self.assertEqual(dual.profile, "XSpace")
            self.assertIn("song song", dual.name)
            self.assertTrue(issubclass(POSTERS[f"{key}_xspace"], POSTERS[key]))
            self.assertIn(f"{key}_xspace", DRAFT_APPS)


class XSpaceTest(IslandCase):
    def setUp(self):
        super().setUp()
        self.phone.users = USERS_REDMI

    def test_xspace_poster_uses_user_999(self):
        self.assertEqual(self.make("tiktok_xspace").user, 999)
        self.assertEqual(self.make("lite_xspace").user, 999)

    def test_profile_match(self):
        profs = TikTokPoster.profiles(self.make("tiktok"))
        self.assertEqual(TikTokPoster.match_profile(profs, "XSpace"), "xspace")
        self.assertIsNone(TikTokPoster.match_profile(profs, "Island"))

    def test_launch_opens_in_xspace(self):
        p = self.make("tiktok_xspace")
        self.phone.front = (TRILL, 0)
        p.launch()
        starts = [c for c in self.phone.calls if c.startswith("am start")]
        self.assertIn("--user 999", starts[-1])
        self.assertEqual(self.phone.front, (TRILL, 999))

    def test_main_tiktok_in_front_is_not_xspace(self):
        p = self.make("tiktok_xspace")
        self.phone.front = (TRILL, 0)
        with self.assertRaises(StepError):
            p.require_app("đăng")

    def test_no_xspace_on_samsung(self):
        self.phone.users = USERS_FOLD3
        with self.assertRaises(StepError):
            self.make("tiktok_xspace")


if __name__ == "__main__":
    unittest.main()
