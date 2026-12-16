"""Kiểm thử app "TikTok (mod)": TikTok quốc tế đã vá ReVanced (com.zhiliaoapp.musically) trên S20 Ultra R3CN00CCCCC.
Dùng chung TikTokPoster, chỉ khác package; đồng bộ tài khoản chỉ đọc khi máy có cài bản mod.

Chạy: .venv/bin/python -m unittest discover -s tests -t . -v
Không đụng máy thật: adb shell giả (FakePhone của test_island).
"""

import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("GAMI_DATA_DIR", tempfile.mkdtemp(prefix="gami-test-"))
os.environ.setdefault("GAMI_NO_WORKER", "1")

from gami.app import web_check, zero_views  # noqa: E402
from gami.posters import AI_LABEL_APPS, APPS, DRAFT_APPS, POSTERS, SOUND_APPS, TIKTOK_APPS  # noqa: E402
from gami.tiktok import TikTokPoster  # noqa: E402
from tests.test_island import USERS_S20U, FakePhone, IslandCase  # noqa: E402

MOD = "com.zhiliaoapp.musically"
RESOLVE_MOD = ("priority=0 preferredOrder=0 match=0x108000 specificIndex=-1 isDefault=false\n"
               f"{MOD}/com.ss.android.ugc.aweme.splash.SplashActivity\n")


class RegistryTest(unittest.TestCase):
    def test_mod_is_tiktok_with_its_own_package(self):
        mod, main = APPS["tiktok_mod"], APPS["tiktok"]
        self.assertEqual((mod.package, mod.profile), (MOD, ""))
        self.assertEqual(mod.share_activity, main.share_activity)
        self.assertIs(POSTERS["tiktok_mod"].__mro__[1], TikTokPoster)
        self.assertNotEqual(MOD, APPS["lite"].package)      # Lite là com.zhiliaoapp.musically.go

    def test_features(self):
        for group in (DRAFT_APPS, AI_LABEL_APPS, TIKTOK_APPS, web_check.WEB_APPS):
            self.assertIn("tiktok_mod", group)
        # chọn nhạc / ẩn video 0 view chưa thử trên bản mod (43.6.2) nên chưa bật
        self.assertNotIn("tiktok_mod", SOUND_APPS)
        self.assertNotIn("tiktok_mod", zero_views.ZERO_VIEW_APPS)


class LaunchTest(IslandCase):
    def test_launch_opens_mod_package_in_main_profile(self):
        self.phone = FakePhone(front=None, resolve=RESOLVE_MOD)
        p = POSTERS["tiktok_mod"]("R3CN00CCCCC", debug_dir=self.tmp)
        self.assertEqual((p.pkg, p.user), (MOD, 0))
        p.launch(stop=True)
        cmds = [c for c in self.phone.calls if not c.startswith(("pm list users", "dumpsys"))]
        self.assertEqual(cmds[0], f"am force-stop --user 0 {MOD}")
        self.assertTrue(cmds[2].startswith("am start --user 0 "))
        self.assertTrue(cmds[2].endswith(f"-n {MOD}/com.ss.android.ugc.aweme.splash.SplashActivity"))


class SyncTest(IslandCase):
    def sync(self, user0_pkgs):
        from gami.app import server
        self.phone.users = USERS_S20U
        phone, orig = self.phone, FakePhone.__call__

        def shell(poster, cmd):
            if cmd.startswith("pm list packages --user "):
                phone.calls.append(cmd)
                return user0_pkgs if cmd.endswith(" 0") else ""
            return orig(phone, poster, cmd)

        fake = mock.Mock()
        fake.list_accounts.return_value = (["ls201695"], "ls201695")
        with mock.patch.object(TikTokPoster, "shell", shell), \
                mock.patch.object(server, "ios_devices", return_value={}), \
                mock.patch.object(server.proxies, "ensure"), \
                mock.patch.object(server, "db"), \
                mock.patch.object(server.worker, "device_op", side_effect=lambda serial, what, op: op()), \
                mock.patch.object(server, "make_poster", return_value=fake) as make:
            res = server.sync_accounts("R3CN00CCCCC")["apps"]
        return res, sorted(c.args[1] for c in make.call_args_list)

    def test_reads_mod_when_installed(self):
        res, made = self.sync(f"package:com.ss.android.ugc.trill\npackage:{MOD}\npackage:{MOD}.go\n")
        self.assertEqual(made, ["lite", "tiktok", "tiktok_mod"])
        self.assertEqual(res["tiktok_mod"], {"accounts": ["ls201695"], "current": "ls201695"})

    def test_lite_alone_is_not_the_mod(self):
        res, made = self.sync(f"package:{MOD}.go\n")
        self.assertEqual(made, ["lite"])


if __name__ == "__main__":
    unittest.main()
