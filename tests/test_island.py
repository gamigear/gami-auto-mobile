"""Kiểm thử app nhân bản trong hồ sơ Island (hồ sơ công việc): chọn đúng user khi mở app / chia sẻ video,
không dùng monkey, và chặn bấm Tiếp/Đăng khi app ở trước là bản cùng package ở hồ sơ kia.

Chạy: .venv/bin/python -m unittest discover -s tests -t . -v
Không đụng máy thật: adb shell là đồ giả theo đầu ra thật của Fold3 R5CT00AAAAA (02/11/2026).
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("GAMI_DATA_DIR", tempfile.mkdtemp(prefix="gami-test-"))
os.environ.setdefault("GAMI_NO_WORKER", "1")

from gami import hub, tiktok  # noqa: E402
from gami.app import proxies  # noqa: E402
from gami.posters import APPS, DRAFT_APPS, POSTERS  # noqa: E402
from gami.tiktok import PostJob, StepError, TikTokPoster  # noqa: E402

TRILL = "com.ss.android.ugc.trill"
USERS = ("Users:\n\tUserInfo{0:Chủ sở hữu:4c13} running\n\tUserInfo{10: Island :1030} running\n"
         "\tUserInfo{95:DUAL_APP:20001010} running\n\tUserInfo{150:Secure Folder:10061030} running\n")
# S20 Ultra R3CN00CCCCC (09/11/2026): hồ sơ công việc đặt tên "GamiIsland"
USERS_S20U = ("Users:\n\tUserInfo{0:Chủ sở hữu:c13} running\n\tUserInfo{11:GamiIsland:1030} running\n"
              "\tUserInfo{95:DUAL_APP:20001010} running\n")
RESOLVE = ("priority=0 preferredOrder=0 match=0x108000 specificIndex=-1 isDefault=false\n"
           "com.ss.android.ugc.trill/com.ss.android.ugc.aweme.splash.SplashActivity\n")


def top(pkg, user):
    return f"topResumedActivity=ActivityRecord{{91a30e2 u{user} {pkg}/com.ss.android.ugc.aweme.main.MainActivity t290}}\n"


class FakePhone:
    """adb shell giả: trả lời vài lệnh Gami dùng, ghi lại mọi lệnh. `am start` đưa app được mở lên trước."""

    def __init__(self, users=USERS, front=(TRILL, 0), resolve=RESOLVE):
        self.users, self.front, self.resolve = users, front, resolve
        self.calls: list[str] = []

    def __call__(self, poster, cmd):
        self.calls.append(cmd)
        if cmd == "pm list users":
            return self.users
        if cmd.startswith("dumpsys activity activities"):
            return top(*self.front) if self.front else ""
        if cmd.startswith("cmd package resolve-activity"):
            return self.resolve
        if cmd.startswith("am start"):
            user = int(cmd.split("--user ")[1].split()[0])
            self.front = (cmd.split(" -n ")[1].split("/")[0], user)
            return "Starting: Intent { ... }\n"
        return ""


class IslandCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gami-island-"))
        self.phone = FakePhone()
        for p in (mock.patch.object(TikTokPoster, "shell", lambda poster, cmd: self.phone(poster, cmd)),
                  mock.patch.object(hub, "adb_device", return_value=None),
                  mock.patch("gami.tiktok.u2.connect", return_value=mock.MagicMock()),
                  mock.patch("gami.tiktok.human_pause"),
                  mock.patch("gami.tiktok.time.sleep")):
            p.start()
            self.addCleanup(p.stop)

    def make(self, app):
        return POSTERS[app]("R5CT00AAAAA", debug_dir=self.tmp)


class RegistryTest(unittest.TestCase):
    def test_island_apps_mirror_main_apps(self):
        for key in ("tiktok", "lite", "studio"):
            main, island = APPS[key], APPS[f"{key}_island"]
            self.assertEqual((island.package, island.share_activity), (main.package, main.share_activity))
            self.assertEqual((main.profile, island.profile), ("", "Island"))
            self.assertTrue(issubclass(POSTERS[f"{key}_island"], POSTERS[key]))
            self.assertIn(f"{key}_island", DRAFT_APPS)


class ProfileTest(IslandCase):
    def test_island_poster_uses_user_10(self):
        self.assertEqual(self.make("tiktok_island").user, 10)
        self.assertEqual(self.make("studio_island").user, 10)

    def test_main_poster_is_user_0_without_asking(self):
        self.assertEqual(self.make("tiktok").user, 0)
        self.assertNotIn("pm list users", self.phone.calls)

    def test_missing_or_paused_profile(self):
        self.phone.users = USERS.replace(" Island ", "Work")
        with self.assertRaisesRegex(StepError, "không có hồ sơ Island"):
            self.make("tiktok_island")
        self.phone.users = USERS.replace("Island :1030} running", "Island :1030}")
        with self.assertRaisesRegex(StepError, "tạm dừng"):
            self.make("lite_island")

    def test_profile_name_containing_island(self):
        self.phone.users = USERS_S20U      # hồ sơ công việc tên "GamiIsland", user 11
        self.assertEqual(self.make("tiktok_island").user, 11)

    def test_exact_island_name_wins_over_longer_names(self):
        self.phone.users = USERS + "\tUserInfo{12:GamiIsland:1030} running\n"
        self.assertEqual(self.make("lite_island").user, 10)

    def test_two_profiles_containing_island_is_an_error(self):
        self.phone.users = USERS.replace(" Island ", "IslandA") + "\tUserInfo{12:IslandB:1030} running\n"
        with self.assertRaisesRegex(StepError, "nhiều hồ sơ cùng chứa tên Island"):
            self.make("tiktok_island")


class LaunchTest(IslandCase):
    def test_launch_into_island_without_monkey(self):
        p = self.make("tiktok_island")
        p.launch(stop=True)
        cmds = [c for c in self.phone.calls if not c.startswith(("pm list users", "dumpsys"))]
        self.assertEqual(cmds[0], f"am force-stop --user 10 {TRILL}")
        self.assertIn("--user 10", cmds[1])
        self.assertTrue(cmds[2].startswith("am start --user 10 "))
        self.assertTrue(cmds[2].endswith(f"-n {TRILL}/com.ss.android.ugc.aweme.splash.SplashActivity"))
        self.assertFalse(any("monkey" in c for c in self.phone.calls))
        p.d.app_start.assert_not_called()   # u2 app_start không kèm activity = monkey = bật lại tự xoay

    def test_activity_with_dollar_is_quoted(self):
        self.phone.resolve = "priority=0\ncom.google.android.youtube/.app.honeycomb.Shell$HomeActivity\n"
        p = self.make("youtube")
        p.launch()
        cmd = next(c for c in self.phone.calls if c.startswith("am start"))
        self.assertTrue(cmd.endswith("-n 'com.google.android.youtube/.app.honeycomb.Shell$HomeActivity'"))

    def test_disabled_app_reports_instead_of_launching(self):
        self.phone.resolve = "No activity found\n"
        p = self.make("lite_island")
        with self.assertRaisesRegex(StepError, "tắt hoặc đóng băng"):
            p.launch()
        self.assertFalse(any(c.startswith("am start") for c in self.phone.calls))

    def test_ensure_app_switches_from_main_profile_copy(self):
        p = self.make("tiktok_island")        # TikTok ở hồ sơ chính đang ở trước: cùng package, khác user
        p.ensure_app()
        self.assertEqual(self.phone.front, (TRILL, 10))
        self.assertTrue(any(c.startswith("am start --user 10") for c in self.phone.calls))

    def test_ensure_app_noop_when_right_copy_or_its_permission_dialog(self):
        p = self.make("tiktok")
        p.ensure_app()
        self.phone.front = ("com.google.android.permissioncontroller", 0)
        p.ensure_app()
        self.assertFalse(any(c.startswith("am start") for c in self.phone.calls))

    def test_ensure_app_main_poster_leaves_island_copy(self):
        self.phone.front = (TRILL, 10)
        p = self.make("tiktok")
        p.ensure_app()
        self.assertEqual(self.phone.front, (TRILL, 0))


class ShareTest(IslandCase):
    def share(self, app):
        p = self.make(app)
        p.open_share("content://media/external/video/media/943")
        return next(c for c in self.phone.calls if "android.intent.action.SEND" in c)

    def test_island_share_uses_profile_qualified_uri(self):
        cmd = self.share("tiktok_island")
        self.assertTrue(cmd.startswith("am start --user 10 "))
        self.assertIn("--eu android.intent.extra.STREAM content://0@media/external/video/media/943 ", cmd)
        # am start chỉ cấp quyền đọc tạm cho data → thiếu -d thì Studio ở Island bị chặn đọc video (thử thật 02/11)
        self.assertIn(" -d content://0@media/external/video/media/943 ", cmd)
        self.assertIn("--grant-read-uri-permission", cmd)

    def test_main_share_unchanged(self):
        cmd = self.share("tiktok")
        self.assertTrue(cmd.startswith("am start --user 0 "))
        self.assertIn(" content://media/external/video/media/943 ", cmd)
        self.assertNotIn(" -d ", cmd)


class GuardTest(IslandCase):
    def test_foreground_parses_user(self):
        self.phone.front = (TRILL, 10)
        self.assertEqual(self.make("tiktok").foreground(), (TRILL, 10))
        self.phone.front = None
        self.assertIsNone(self.make("tiktok").foreground())

    def test_require_app_rejects_other_profile_copy(self):
        p = self.make("tiktok_island")
        with self.assertRaisesRegex(StepError, r"bấm Đăng.*user 0"):
            p.require_app("bấm Đăng")
        self.phone.front = (TRILL, 10)
        p.require_app("bấm Đăng")

    def test_run_never_presses_post_in_wrong_profile(self):
        p = self.make("tiktok_island")
        btn = mock.MagicMock()
        stub = dict(push_video=mock.Mock(return_value="/sdcard/DCIM/GamiAuto/a.mp4"),
                    media_uri=mock.Mock(return_value="content://media/external/video/media/1"),
                    open_share=mock.Mock(), pick_video_share=mock.Mock(), set_caption=mock.Mock(),
                    check_caption=mock.Mock(), find=mock.Mock(return_value=btn),
                    # tới lúc Tiếp còn đúng app Island, lúc Đăng thì TikTok hồ sơ chính đã lên trước
                    foreground=mock.Mock(side_effect=[(TRILL, 10), (TRILL, 0)]))
        with mock.patch.multiple(p, **stub):
            with self.assertRaisesRegex(StepError, "bấm Đăng"):
                p.run(PostJob(video=Path("a.mp4"), caption="x", mode="post"))
        self.assertFalse(p.pressed_publish)
        self.assertEqual(btn.click.call_count, 1)   # chỉ nút Tiếp


class FakeUI:
    """uiautomator giả: phần tử tồn tại khi text / content-desc của nó đang có trên màn hình.
    `taps[label]` = màn hình sau khi bấm phần tử đó; vuốt lên thì mất lớp hướng dẫn."""

    def __init__(self, screen, taps=None):
        self.screen, self.taps, self.swipes = set(screen), taps or {}, 0

    def __call__(self, **kw):
        label = kw.get("text") or kw.get("description")
        el = mock.MagicMock()
        el.exists = label in self.screen if label else any(
            s.startswith(kw.get("textStartsWith", "\0")) for s in self.screen)
        el.click.side_effect = lambda: setattr(self, "screen", set(self.taps.get(label, self.screen)))
        return el

    def window_size(self):
        return 1768, 2208

    def swipe(self, *a, **kw):
        self.swipes += 1
        self.screen.discard("Vuốt lên để xem thêm")

    def press(self, key):
        pass


LOGIN = ["Đăng ký TikTok", "Tiếp tục với Google", "Bạn đã có tài khoản? Đăng nhập"]


class FirstRunTest(IslandCase):
    """App mới mở lần đầu (Lite Island 02/11): lớp 'Vuốt lên để xem thêm' chắn bấm, chưa đăng nhập."""

    def test_lite_swipes_hint_then_reports_not_logged_in(self):
        self.phone.front = ("com.zhiliaoapp.musically.go", 10)
        p = self.make("lite_island")
        p.d = FakeUI(["Vuốt lên để xem thêm", "Tôi", "Trang chủ"], taps={"Tôi": LOGIN})
        with self.assertRaisesRegex(StepError, r"TikTok Lite \(Island\) chưa đăng nhập"):
            p.go_profile()
        self.assertEqual(p.d.swipes, 1)

    def test_lite_logged_in_profile_unchanged(self):
        self.phone.front = ("com.zhiliaoapp.musically.go", 0)
        p = self.make("lite")
        p.d = FakeUI(["Tôi"], taps={"Tôi": ["@kenhhangngay", "Tôi"]})
        p.go_profile()
        self.assertEqual(p.d.swipes, 0)

    def test_tiktok_reports_not_logged_in(self):
        self.phone.front = (TRILL, 10)
        p = self.make("tiktok_island")
        p.d = FakeUI(["Vuốt lên để xem thêm", "Hồ sơ"], taps={"Hồ sơ": LOGIN})
        with self.assertRaisesRegex(StepError, r"TikTok \(Island\) chưa đăng nhập"):
            p.go_profile()
        self.assertEqual(p.d.swipes, 1)


class SyncTest(IslandCase):
    """Đồng bộ tài khoản: app Island chỉ đọc khi có cài trong hồ sơ Island; máy có proxy thì báo lỗi riêng app đó."""

    def sync(self, proxy_id=None, island_user=10):
        from gami.app import server
        pkgs = {0: "package:com.ss.android.ugc.trill\npackage:com.zhiliaoapp.musically.go\n",
                island_user: "package:com.ss.android.tt.creator\npackage:io.nekohasekai.sfa\n"}
        phone = self.phone
        orig = FakePhone.__call__

        def shell(poster, cmd):
            if cmd.startswith("pm list packages --user "):
                phone.calls.append(cmd)
                return pkgs.get(int(cmd.rsplit(" ", 1)[1]), "")
            return orig(phone, poster, cmd)

        fake = mock.Mock()
        fake.list_accounts.return_value = (["a"], "a")
        with mock.patch.object(TikTokPoster, "shell", shell), \
                mock.patch.object(server, "ios_devices", return_value={}), \
                mock.patch.object(server.proxies, "ensure"), \
                mock.patch.object(server.proxies.db, "row", return_value={"proxy_id": proxy_id}), \
                mock.patch.object(server, "db"), \
                mock.patch.object(server.worker, "device_op", side_effect=lambda serial, what, op: op()), \
                mock.patch.object(server, "make_poster", return_value=fake) as make:
            res = server.sync_accounts("R5CT00AAAAA")["apps"]
        return res, [c.args[1] for c in make.call_args_list]

    def test_reads_island_apps_installed_in_island(self):
        res, made = self.sync()
        self.assertEqual(sorted(made), ["lite", "studio_island", "tiktok"])
        self.assertNotIn("pm list packages --user 95", self.phone.calls)   # hồ sơ không có app nào của Gami

    def test_reads_island_apps_from_profile_named_gamiisland(self):
        self.phone.users = USERS_S20U
        res, made = self.sync(island_user=11)
        self.assertEqual(sorted(made), ["lite", "studio_island", "tiktok"])
        self.assertIn("pm list packages --user 11", self.phone.calls)

    def test_skips_island_apps_when_device_has_no_island(self):
        self.phone.users = USERS.replace(" Island ", "Work")
        res, made = self.sync()
        self.assertEqual(sorted(made), ["lite", "tiktok"])
        self.assertNotIn("pm list packages --user 10", self.phone.calls)

    def test_island_app_reported_when_device_has_proxy(self):
        res, made = self.sync(proxy_id=3)
        self.assertNotIn("studio_island", made)
        self.assertIn("VPN chỉ phủ hồ sơ chính", res["studio_island"]["error"])
        self.assertEqual(res["tiktok"], {"accounts": ["a"], "current": "a"})


class ConnectTest(unittest.TestCase):
    def test_device_dropped_while_connecting_is_step_error(self):
        import adbutils
        with mock.patch.object(hub, "adb_device", return_value=mock.Mock()), \
                mock.patch("gami.tiktok.u2.connect", side_effect=adbutils.AdbError("device 'R5CT00AAAAA' not found")):
            with self.assertRaisesRegex(StepError, "Mất kết nối adb"):
                TikTokPoster("R5CT00AAAAA", debug_dir=Path(tempfile.mkdtemp()))


class ProxyTest(unittest.TestCase):
    def test_island_app_blocked_when_device_has_proxy(self):
        with mock.patch.object(proxies.db, "row", return_value={"proxy_id": 3}):
            self.assertIn("VPN chỉ phủ hồ sơ chính", proxies.blocks_app("S1", APPS["tiktok_island"]))
            self.assertIsNone(proxies.blocks_app("S1", APPS["tiktok"]))
        with mock.patch.object(proxies.db, "row", return_value={"proxy_id": None}):
            self.assertIsNone(proxies.blocks_app("S1", APPS["lite_island"]))


if __name__ == "__main__":
    unittest.main()
