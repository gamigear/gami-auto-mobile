"""Chọn nhạc thay âm gốc cho bài TikTok: lưu lựa chọn, mặc định kênh, gắn nhạc ở màn chỉnh sửa, đọc danh sách nhạc.

Chạy: .venv/bin/python -m unittest tests.test_sounds -v
Không đụng máy thật: màn chỉnh sửa / bảng nhạc của TikTok là đồ giả dựng theo cây giao diện thật (Fold3, 05/11/2026);
tests/fixtures/tiktok_sound_sheet_recent.xml là bản dump thật của bảng nhạc (tab Gần đây); studio_*.xml là dump thật
của TikTok Studio (07/11/2026, id bị làm rối: q2i, pi7, pt7…), đã bỏ cửa sổ của app khác.
"""

import contextlib
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("GAMI_DATA_DIR", tempfile.mkdtemp(prefix="gami-test-"))
os.environ.setdefault("GAMI_NO_WORKER", "1")

from fastapi import HTTPException  # noqa: E402

from gami import tiktok, tiktok_sound  # noqa: E402
from gami.app import db, hub_stage, proxies, server, sounds  # noqa: E402
from gami.app import worker as worker_mod  # noqa: E402
from gami.tiktok import APPS, LitePoster, PostJob, TikTokPoster  # noqa: E402
from gami.tiktok_sound import SoundError, apply_sound, read_lists, sheet_rows, top_sound  # noqa: E402

PKG = "com.ss.android.ugc.trill"
FIXTURE = Path(__file__).parent / "fixtures" / "tiktok_sound_sheet_recent.xml"
STUDIO = "com.ss.android.tt.creator"
STUDIO_FIX = {name: Path(__file__).parent / "fixtures" / f"studio_{name}.xml"
              for name in ("sound_sheet_favorites", "sound_sheet_recent_empty", "editor")}


def choice(title="Mưa Rơi", author="Ca sĩ A", tab="favorites", orig=0, music=100, fallback="fail"):
    return {"title": title, "author": author, "duration": "0:30", "tab": tab, "orig": orig, "music": music,
            "fallback": fallback}


# ---------------- đọc cây giao diện ----------------
class ParseTest(unittest.TestCase):
    def test_real_sheet_dump(self):
        xml = FIXTURE.read_text(encoding="utf-8")
        rows = sheet_rows(xml, PKG)
        self.assertEqual([(r.title, r.author, r.duration) for r in rows],
                         [("Một Ngày Thật Fresh", "Lan Ngọc Diệp", "2:19"),
                          (".. .. .. ố .. ? - âm thanh gốc", ".. .. .. ố .. ?", "0:20")])
        self.assertTrue(tiktok_sound.sheet_open(xml, PKG))
        self.assertEqual(tiktok_sound.selected_tab(xml, PKG), "Gần đây")
        self.assertIsNone(top_sound(xml, PKG))      # bảng nhạc che màn chỉnh sửa
        self.assertEqual(rows[0].center, (400, 970))  # chạm vào chữ tên nhạc, không chạm nút Cắt / Yêu thích
        self.assertEqual(sheet_rows(xml, "com.other"), [])

    def test_studio_sheet_dump(self):
        xml = STUDIO_FIX["sound_sheet_favorites"].read_text(encoding="utf-8")
        rows = sheet_rows(xml, STUDIO)
        self.assertEqual([(r.title, r.author, r.duration) for r in rows],
                         [("Chú lăng nghiêm (remix)", "Camillia", "0:31"),
                          ("Nhạc đi trước phước đi sau", "Camillia", "0:26"),
                          ("Chú Đại Bi", "LKT Media", "1:12"),
                          ("Chú Đại Bi", "LKT Media", "0:59")])
        self.assertEqual(len({r.key for r in rows}), 4)     # 2 bài "Chú Đại Bi" khác thời lượng là 2 nhạc
        self.assertTrue(tiktok_sound.sheet_open(xml, STUDIO))
        self.assertEqual(tiktok_sound.selected_tab(xml, STUDIO), "Yêu thích")
        self.assertIsNone(top_sound(xml, STUDIO))
        empty = STUDIO_FIX["sound_sheet_recent_empty"].read_text(encoding="utf-8")
        self.assertEqual(sheet_rows(empty, STUDIO), [])
        self.assertTrue(tiktok_sound.sheet_empty(empty, STUDIO))
        self.assertEqual(tiktok_sound.selected_tab(empty, STUDIO), "Gần đây")

    def test_studio_editor_top_label(self):
        xml = STUDIO_FIX["editor"].read_text(encoding="utf-8")
        self.assertEqual(top_sound(xml, STUDIO), "Thêm âm thanh")
        # đã gắn nhạc: chữ (id q2i) thành tên nhạc, vẫn nằm cạnh ảnh "Nhạc"
        self.assertEqual(top_sound(xml.replace('text="Thêm âm thanh"', 'text="Chú Đại Bi"'), STUDIO), "Chú Đại Bi")

    def test_author_and_title_match(self):
        self.assertEqual(tiktok_sound.split_author("Lan Ngọc Diệp · ‎Bài đăng của 401"), "Lan Ngọc Diệp")
        self.assertEqual(tiktok_sound.split_author("Camillia > · ‎Bài đăng của 12.7K"), "Camillia")
        self.assertTrue(tiktok_sound.matches("Một Ngày Thật Fresh", "Một Ngày Thật Fresh"))
        self.assertTrue(tiktok_sound.matches("Một Ngày Thật Fresh - Remix 2026", "Một Ngày Thật Fresh - R…"))
        self.assertFalse(tiktok_sound.matches("Một Ngày Thật Fresh", "Thêm âm thanh"))
        self.assertFalse(tiktok_sound.matches("Một Ngày Thật Fresh", ""))


# ---------------- màn chỉnh sửa giả ----------------
def _n(text="", rid="", cls="android.widget.TextView", bounds=(0, 0, 10, 10), selected=False, children="", desc=""):
    b = "[%d,%d][%d,%d]" % bounds
    attrs = (f'text="{text}" resource-id="{PKG + ":id/" + rid if rid else ""}" class="{cls}" package="{PKG}" '
             f'content-desc="{desc}" bounds="{b}" selected="{"true" if selected else "false"}"')
    return f"<node {attrs}>{children}</node>" if children else f"<node {attrs} />"


def _xml(*nodes):
    return '<?xml version="1.0"?><hierarchy rotation="0">' + "".join(nodes) + "</hierarchy>"


class FakeEditor:
    """Màn chỉnh sửa + bảng nhạc của TikTok, cư xử như trên Fold3: mở bảng là tự gắn bài gợi ý đầu (và bài đó vào
    Gần đây), chạm dòng là gắn nhạc, back đóng bảng, thanh âm lượng 0–200 đặt theo chỗ chạm."""

    W = 1000
    TABS = [("hot", "Hot", 20), ("suggest", "Gợi ý", 140), ("favorites", "Yêu thích", 280), ("recent", "Gần đây", 440)]
    ROW_H, LIST_TOP, PAGE = 100, 600, 4

    def __init__(self, favorites=(), recent=(), suggest=(("Gợi Ý Một", "TikTok"),), autoapply=True, bias=0,
                 studio=False):
        # mỗi nhạc: (tên, tác giả) hoặc (tên, tác giả, thời lượng); studio = id bị làm rối như TikTok Studio
        self.lists = {"favorites": list(favorites), "recent": list(recent), "suggest": list(suggest), "hot": []}
        self.studio = studio
        self.autoapply = autoapply
        self.bias = bias            # thanh âm lượng lệch so với chỗ chạm (lần chạm đầu)
        self.state, self.tab, self.offset = "editor", "suggest", 0
        self.applied = None
        self.vol = [100.0, 100.0]
        self.taps = 0
        self.backs = 0
        self.log = []

    # --- uiautomator2 ---
    def window_size(self):
        return self.W, 2000

    def dump_hierarchy(self, compressed=False):
        if self.state == "editor":
            label = self.applied[0] if self.applied else "Thêm âm thanh"
            top = (_n(rid="c7n", cls="android.widget.LinearLayout", bounds=(300, 60, 700, 110),
                      children=_n(rid="c7k", cls="android.widget.ImageView", desc="Nhạc", bounds=(300, 65, 340, 105))
                      + _n(label, "q2i", bounds=(340, 60, 700, 110)))
                   if self.studio else _n(label, "tv_top_text", bounds=(300, 60, 700, 110)))
            return _xml(top, _n("Tiếp", cls="android.widget.Button", bounds=(800, 1900, 980, 1980)))
        if self.state == "volume":
            return _xml(_n("Gốc", bounds=(20, 1300, 120, 1340)),
                        _n(f"{self.vol[0]:.1f}", "vrn", "android.widget.SeekBar", (0, 1350, 1000, 1400)),
                        _n("Âm thanh", bounds=(20, 1450, 160, 1490)),
                        _n(f"{self.vol[1]:.1f}", "vro", "android.widget.SeekBar", (0, 1500, 1000, 1550)),
                        _n("Xong", "m08", bounds=(850, 1250, 980, 1290)))
        tabs = "".join(_n(label, "o5s" if self.studio else "y_7", bounds=(x, 500, x + 110, 540),
                          selected=key == self.tab)
                       for key, label, x in self.TABS)
        items = self.lists[self.tab]
        rows = ""
        for i, item in enumerate(items[self.offset:self.offset + self.PAGE]):
            title, author, dur = (*item, "0:30")[:3]
            y = self.LIST_TOP + i * self.ROW_H
            name = _n(title, "title", bounds=(150, y + 10, 600, y + 50))
            if self.studio:     # Studio: tên nằm trong khung riêng, tác giả có mũi tên ">"
                name = _n(rid="ovo", cls="android.widget.LinearLayout", bounds=(150, y + 10, 620, y + 50), children=name)
            rows += _n(rid="qeu" if self.studio else "vertical_item_music_new_rl", cls="android.widget.RelativeLayout",
                       bounds=(0, y, self.W, y + self.ROW_H),
                       children=name
                       + _n(f"{author}{' >' if self.studio else ''} · ‎Bài đăng của 12",
                            "pi7" if self.studio else "tv_author", bounds=(150, y + 55, 500, y + 90))
                       + _n(f" · {dur}", "pt7" if self.studio else "tv_music_duration_and_post",
                            bounds=(500, y + 55, 580, y + 90))
                       + _n(desc="Thêm vào mục Yêu thích", cls="android.widget.ImageView",
                            bounds=(900, y + 20, 980, y + 80)))
        if not items and self.tab == "favorites":
            rows = _n("Chưa có mục yêu thích nào", bounds=(300, 800, 700, 840))
        if not items and self.tab == "recent" and self.studio:
            rows = _n("Âm thanh bạn sử dụng gần đây sẽ xuất hiện tại đây", "eab", bounds=(300, 800, 700, 840))
        bottom = (_n("Gốc", bounds=(150, 1600, 220, 1640)) + _n("Âm thanh", bounds=(450, 1600, 560, 1640))
                  + _n("Âm lượng", bounds=(750, 1600, 860, 1640)))
        return _xml(_n(cls="android.widget.FrameLayout", desc="Trang tính dưới cùng", bounds=(0, 480, self.W, 1700),
                       children=tabs + rows + bottom))

    def click(self, x, y):
        self.taps += 1
        if self.state == "editor":
            if 60 <= y <= 110:
                self.state, self.tab, self.offset = "sheet", "suggest", 0
                if self.autoapply and self.lists["suggest"]:
                    self.applied = self.lists["suggest"][0]
                    self.lists["recent"] = [self.applied] + [s for s in self.lists["recent"] if s != self.applied]
                self.log.append("open")
            return
        if self.state == "volume":
            if 1250 <= y <= 1290:
                self.state = "sheet"
                return
            idx = 0 if 1350 <= y <= 1400 else 1 if 1500 <= y <= 1550 else None
            if idx is not None:
                pad = round(self.W * 0.019)
                v = (x - pad) / (self.W - 2 * pad) * 200 + self.bias
                self.bias = 0
                self.vol[idx] = float(max(0, min(200, round(v))))
            return
        if 500 <= y <= 540:
            for key, _, tx in self.TABS:
                if tx <= x <= tx + 110:
                    self.tab, self.offset = key, 0
            return
        if 1600 <= y <= 1640 and 750 <= x <= 860:
            self.state = "volume"
            return
        if self.LIST_TOP <= y < self.LIST_TOP + self.PAGE * self.ROW_H and x < 900:
            i = self.offset + (y - self.LIST_TOP) // self.ROW_H
            if i < len(self.lists[self.tab]):
                self.applied = self.lists[self.tab][i]
                self.log.append(("pick", self.applied[0]))

    def swipe(self, x1, y1, x2, y2, duration=0.3):
        n = len(self.lists[self.tab])
        self.offset = min(max(0, n - self.PAGE), self.offset + max(1, round((y1 - y2) / self.ROW_H)))

    def press(self, key):
        assert key == "back"
        self.backs += 1
        if self.state == "volume":
            self.state = "sheet"
        elif self.state == "sheet":
            self.state = "editor"
        else:
            self.state = "left"     # thoát khỏi màn chỉnh sửa: không được xảy ra


class Clock:
    def __init__(self):
        self.t = 1000.0

    def time(self):
        return self.t

    def sleep(self, s):
        self.t += s


def fake_poster(editor):
    return SimpleNamespace(d=editor, pkg=PKG, snapshot=lambda tag: Path(f"/tmp/{tag}.png"))


class DeviceCase(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(tiktok_sound, "human_pause"), mock.patch.object(tiktok_sound, "time", Clock())):
            p.start()
            self.addCleanup(p.stop)


def songs(n, prefix="Bài"):
    return [(f"{prefix} {i}", f"Tác giả {i}") for i in range(n)]


class ApplySoundTest(DeviceCase):
    def test_pick_from_favorites_after_scrolling_and_mute_original(self):
        ed = FakeEditor(favorites=songs(9))
        note = apply_sound(fake_poster(ed), choice("Bài 7", "Tác giả 7", orig=0, music=100))
        self.assertEqual(note, "")
        self.assertEqual(ed.applied, ("Bài 7", "Tác giả 7"))
        self.assertEqual(ed.vol, [0.0, 100.0])
        self.assertEqual(ed.state, "editor")    # đóng bảng, vẫn ở màn chỉnh sửa (chưa bấm Tiếp)

    def test_mix_volume_converges_when_first_tap_is_off(self):
        ed = FakeEditor(favorites=songs(2), bias=9)
        apply_sound(fake_poster(ed), choice("Bài 1", "Tác giả 1", orig=100, music=50))
        self.assertLessEqual(abs(ed.vol[0] - 100), tiktok_sound.VOL_TOLERANCE)
        self.assertLessEqual(abs(ed.vol[1] - 50), tiktok_sound.VOL_TOLERANCE)

    def test_default_volume_skips_volume_panel(self):
        ed = FakeEditor(recent=songs(2))
        apply_sound(fake_poster(ed), choice("Bài 0", "Tác giả 0", tab="recent", orig=100, music=100))
        self.assertEqual(ed.vol, [100.0, 100.0])
        self.assertEqual(ed.applied, ("Bài 0", "Tác giả 0"))

    def test_found_in_other_tab(self):
        ed = FakeEditor(favorites=songs(3), recent=[("Mưa Rơi", "Ca sĩ A")])
        apply_sound(fake_poster(ed), choice(tab="favorites"))
        self.assertEqual(ed.applied, ("Mưa Rơi", "Ca sĩ A"))

    def test_same_title_other_author_is_not_a_match(self):
        ed = FakeEditor(favorites=[("Mưa Rơi", "Ca sĩ B")])
        with self.assertRaises(SoundError):
            apply_sound(fake_poster(ed), choice())
        self.assertNotIn(("pick", "Mưa Rơi"), ed.log)

    def test_missing_sound_fails_without_retry(self):
        ed = FakeEditor(favorites=songs(2))
        with self.assertRaises(SoundError) as cm:
            apply_sound(fake_poster(ed), choice())
        self.assertIn("Mưa Rơi", str(cm.exception))
        self.assertFalse(cm.exception.retry)
        self.assertEqual(ed.state, "editor")

    def test_missing_sound_keep_original_when_tiktok_added_nothing(self):
        ed = FakeEditor(favorites=songs(2), autoapply=False)
        note = apply_sound(fake_poster(ed), choice(fallback="original"))
        self.assertIn("đã giữ âm gốc", note)
        self.assertIsNone(ed.applied)

    def test_missing_sound_keep_original_but_tiktok_auto_added_a_sound(self):
        # mở bảng là TikTok tự gắn bài gợi ý: không được đăng kèm bài đó
        ed = FakeEditor(favorites=songs(2))
        with self.assertRaises(SoundError) as cm:
            apply_sound(fake_poster(ed), choice(fallback="original"))
        self.assertIn("Gợi Ý Một", str(cm.exception))

    def test_same_title_and_author_picks_the_chosen_duration(self):
        ed = FakeEditor(favorites=[("Chú Đại Bi", "LKT Media", "1:12"), ("Chú Đại Bi", "LKT Media", "0:59")])
        c = {**choice("Chú Đại Bi", "LKT Media"), "duration": "0:59"}
        apply_sound(fake_poster(ed), c)
        self.assertEqual(ed.applied, ("Chú Đại Bi", "LKT Media", "0:59"))

    def test_duration_changed_still_finds_the_sound(self):
        ed = FakeEditor(recent=[("Mưa Rơi", "Ca sĩ A", "0:31")])
        apply_sound(fake_poster(ed), {**choice(tab="recent"), "duration": "0:30"})
        self.assertEqual(ed.applied, ("Mưa Rơi", "Ca sĩ A", "0:31"))

    def test_studio_ids(self):
        ed = FakeEditor(favorites=songs(6), studio=True)
        note = apply_sound(fake_poster(ed), choice("Bài 5", "Tác giả 5", orig=40, music=120))
        self.assertEqual(note, "")
        self.assertEqual(ed.applied, ("Bài 5", "Tác giả 5"))
        self.assertEqual(ed.vol, [40.0, 120.0])
        self.assertEqual(ed.state, "editor")

    def test_wrong_sound_on_screen_is_an_error(self):
        ed = FakeEditor(favorites=[("Mưa Rơi", "Ca sĩ A")])
        orig_click = ed.click

        def click(x, y):        # chạm dòng mà TikTok không đổi nhạc
            before = ed.applied
            orig_click(x, y)
            if ed.log and ed.log[-1] == ("pick", "Mưa Rơi"):
                ed.applied = before
        ed.click = click
        with self.assertRaises(SoundError) as cm:
            apply_sound(fake_poster(ed), choice())
        self.assertIn("Gợi Ý Một", str(cm.exception))


class ReadListsTest(DeviceCase):
    def poster(self, ed, fail_at=None):
        calls = []

        def step(name):
            def f(*a, **k):
                calls.append(name)
                if name == fail_at:
                    raise tiktok.StepError("hỏng")
                if name == "push_video":
                    return "/sdcard/DCIM/GamiAuto/probe.mp4"
                if name == "media_uri":
                    return "content://media/external/video/media/9"
            return f
        p = fake_poster(ed)
        for name in ("ensure_app", "switch_account", "push_video", "media_uri", "open_share", "pick_video_share",
                     "find", "require_app", "shell", "delete_remote"):
            setattr(p, name, step(name))
        p.user = 0
        p.find = lambda *a, **k: (calls.append("find"), setattr(ed, "state", "editor"))
        return p, calls

    def test_reads_both_tabs_and_drops_auto_suggestion(self):
        ed = FakeEditor(favorites=songs(6, "Yêu"), recent=songs(2, "Gần"))
        p, calls = self.poster(ed)
        out = read_lists(p, Path("probe.mp4"), "kenh1")
        self.assertEqual([s["title"] for s in out["favorites"]], [f"Yêu {i}" for i in range(6)])
        self.assertEqual([s["title"] for s in out["recent"]], ["Gần 0", "Gần 1"])   # bỏ "Gợi Ý Một" TikTok tự gắn
        self.assertEqual(out["favorites"][0], {"title": "Yêu 0", "author": "Tác giả 0", "duration": "0:30"})
        self.assertEqual(calls[:2], ["ensure_app", "switch_account"])
        self.assertEqual(calls[-2:], ["shell", "delete_remote"])     # tắt app (không lưu nháp) + xoá video mẫu

    def test_studio_reads_lists_and_keeps_same_title_sounds(self):
        ed = FakeEditor(favorites=[("Chú Đại Bi", "LKT Media", "1:12"), ("Chú Đại Bi", "LKT Media", "0:59")],
                        suggest=[("Chú lăng nghiêm (remix)", "Camillia", "0:31")], studio=True)
        p, _ = self.poster(ed)
        out = read_lists(p, Path("probe.mp4"), "kenh.live77")
        self.assertEqual(out["favorites"], [{"title": "Chú Đại Bi", "author": "LKT Media", "duration": "1:12"},
                                            {"title": "Chú Đại Bi", "author": "LKT Media", "duration": "0:59"}])
        self.assertEqual(out["recent"], [])     # chỉ có bài tự gắn khi mở bảng: bỏ

    def test_empty_favorites(self):
        ed = FakeEditor(recent=songs(1))
        p, _ = self.poster(ed)
        self.assertEqual(read_lists(p, Path("probe.mp4"))["favorites"], [])

    def test_cleans_up_on_error(self):
        ed = FakeEditor()
        p, calls = self.poster(ed, fail_at="pick_video_share")
        with self.assertRaises(tiktok.StepError):
            read_lists(p, Path("probe.mp4"), "kenh1")
        self.assertEqual(calls[-2:], ["shell", "delete_remote"])


# ---------------- poster: bước chọn nhạc nằm trước "Tiếp" ----------------
class PosterHookTest(unittest.TestCase):
    def make(self, cls=TikTokPoster):
        p = cls.__new__(cls)
        p.app = APPS[cls.APP]
        p.pkg, p.user, p.d = p.app.package, 0, mock.Mock()
        self.order = []
        for name in ("ensure_app", "switch_account", "open_share", "pick_video_share", "set_caption", "set_visibility",
                     "set_ai_label"):
            setattr(p, name, mock.Mock())
        p.push_video = mock.Mock(return_value="/sdcard/DCIM/GamiAuto/v.mp4")
        p.media_uri = mock.Mock(return_value="content://media/external/video/media/1")
        p.snapshot = mock.Mock(return_value=Path("/tmp/ready.png"))
        p.require_app = mock.Mock(side_effect=lambda step: self.order.append(step))
        p.find = mock.Mock(side_effect=lambda key, **k: self.order.append("find " + key) or mock.Mock())
        return p

    def run_job(self, p, sound):
        with mock.patch.object(tiktok, "human_pause"), \
                mock.patch.object(tiktok_sound, "apply_sound", side_effect=lambda poster, c: self.order.append("sound")
                                  or "ghi chú") as ap:
            r = p.run(PostJob(video=Path("v.mp4"), caption="cap", mode="stop", sound=sound))
        return r, ap

    def test_no_sound_does_not_touch_sound_sheet(self):
        p = self.make()
        r, ap = self.run_job(p, None)
        ap.assert_not_called()
        self.assertEqual(r.status, "ready")
        self.assertEqual(p.sound_note, "")
        self.assertNotIn("chọn nhạc", self.order)

    def test_sound_applied_in_editor_before_next(self):
        p = self.make()
        self.run_job(p, choice())
        self.assertEqual(self.order[:4], ["find next", "chọn nhạc", "sound", "bấm Tiếp"])
        self.assertEqual(p.sound_note, "ghi chú")

    def test_unsupported_app_refuses_sound(self):
        p = self.make(LitePoster)
        with self.assertRaises(SoundError):
            self.run_job(p, choice())


# ---------------- lựa chọn nhạc + mặc định kênh ----------------
class ChoiceTest(unittest.TestCase):
    def test_clean_and_post_value(self):
        self.assertEqual(sounds.post_value(None), "")
        self.assertEqual(sounds.post_value(""), "")
        self.assertEqual(sounds.post_value("original"), "original")
        v = json.loads(sounds.post_value({"title": " Mưa ‎Rơi ", "author": "A", "orig": "100", "music": 40}))
        self.assertEqual(v, {"title": "Mưa Rơi", "author": "A", "duration": "", "tab": "favorites", "orig": 100,
                             "music": 40, "fallback": "fail"})
        self.assertEqual(sounds.post_value(json.dumps(v)), json.dumps(v, ensure_ascii=False))
        for bad in ({"title": ""}, {"title": "x", "tab": "hot"}, {"title": "x", "orig": 300},
                    {"title": "x", "music": 0}, {"title": "x", "fallback": "y"}, "không phải json", [1]):
            with self.assertRaises(HTTPException, msg=bad):
                sounds.post_value(bad)

    def resolve(self, sound="", default="", source="upload", platform="tiktok"):
        return sounds.resolve({"sound": sound, "sound_default": default, "source": source, "platform": platform})

    def test_resolve(self):
        mine, chan = json.dumps(choice("Bài riêng")), json.dumps(choice("Nhạc kênh", orig=0, music=80))
        self.assertEqual(self.resolve(), (None, ""))
        self.assertEqual(self.resolve(default=chan)[0]["title"], "Nhạc kênh")
        self.assertEqual(self.resolve(sound="original", default=chan), (None, ""))
        self.assertEqual(self.resolve(sound=mine, default=chan)[0]["title"], "Bài riêng")
        self.assertEqual(self.resolve(default=chan, platform="lite"), (None, ""))
        with self.assertRaises(SoundError):
            self.resolve(sound=mine, platform="lite")

    def test_dubbed_post_mixes_channel_default_instead_of_muting(self):
        chan = json.dumps(choice("Nhạc kênh", orig=0, music=80))
        c, note = self.resolve(default=chan, source="krillin")
        self.assertEqual((c["orig"], c["music"]), (100, sounds.DUB_MUSIC))
        self.assertIn("lồng tiếng", note)
        # chọn riêng cho bài lồng tiếng: làm đúng như chọn (giao diện đã cảnh báo)
        c, note = self.resolve(sound=chan, source="krillin")
        self.assertEqual((c["orig"], note), (0, ""))


# ---------------- API ----------------
class ApiCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="gami-sound-db-"))
        cls.patches = [mock.patch.object(db, "DB_PATH", cls.tmp / "gami.db"),
                       mock.patch.object(db, "DATA_DIR", cls.tmp),
                       mock.patch.object(db, "MEDIA_DIR", cls.tmp / "media"),
                       mock.patch.object(db, "THUMB_DIR", cls.tmp / "thumbs")]
        for p in cls.patches:
            p.start()
        db.init()
        db.execute("INSERT INTO devices(serial) VALUES ('S1')")
        acc = "INSERT INTO accounts(device_serial, platform, username, jitter_min, created_at) VALUES ('S1', ?, ?, 0, ?)"
        cls.tt = db.execute(acc, "tiktok", "kenh1", db.now())
        cls.lite = db.execute(acc, "lite", "kenh2", db.now())
        cls.studio = db.execute(acc, "studio_island", "kenh3", db.now())

    @classmethod
    def tearDownClass(cls):
        for p in cls.patches:
            p.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        db.execute("DELETE FROM posts")
        db.execute("UPDATE accounts SET sounds = '', sound_default = ''")

    def add_post(self, account, sound="", status="draft", source="upload", run_at=None):
        return db.execute(
            "INSERT INTO posts(account_id, video_path, video_name, caption, visibility, action, source, sound, status, "
            "run_at, attempts, created_at, updated_at) VALUES (?, '/tmp/v.mp4', 'v.mp4', 'cap', 'private', 'post', ?, ?, "
            "?, ?, 0, ?, ?)", account, source, sound, status, run_at, db.now(), db.now())

    def sound_of(self, pid):
        return db.row("SELECT sound FROM posts WHERE id = ?", pid)["sound"]


class PostApiTest(ApiCase):
    def test_patch_sound(self):
        pid = self.add_post(self.tt)
        server.patch_post(pid, server.PostPatch(sound=choice()))
        self.assertEqual(json.loads(self.sound_of(pid))["title"], "Mưa Rơi")
        server.patch_post(pid, server.PostPatch(caption="mới"))        # không gửi sound: giữ nguyên
        self.assertEqual(json.loads(self.sound_of(pid))["title"], "Mưa Rơi")
        server.patch_post(pid, server.PostPatch(sound="original"))
        self.assertEqual(self.sound_of(pid), "original")
        server.patch_post(pid, server.PostPatch(sound=""))
        self.assertEqual(self.sound_of(pid), "")

    def test_sound_needs_supported_app(self):
        pid = self.add_post(self.lite)
        with self.assertRaises(HTTPException) as cm:
            server.patch_post(pid, server.PostPatch(sound=choice()))
        self.assertIn("TikTok Lite", cm.exception.detail)
        server.patch_post(pid, server.PostPatch(sound="original"))      # giữ âm gốc: app nào cũng được
        pid = self.add_post(self.tt, sound=json.dumps(choice()))
        with self.assertRaises(HTTPException):
            server.patch_post(pid, server.PostPatch(account_id=self.lite))    # chuyển sang kênh Lite mà còn nhạc
        server.patch_post(pid, server.PostPatch(account_id=self.studio))    # Studio (Island) có chọn nhạc
        self.assertEqual(json.loads(self.sound_of(pid)), choice())

    def test_bulk_sound(self):
        a, b = self.add_post(self.tt), self.add_post(self.lite)
        r = server.bulk_patch_posts(server.BulkPatch(ids=[a, b], sound=choice()))
        self.assertEqual(r["updated"], [a])
        self.assertEqual([e["id"] for e in r["errors"]], [b])
        self.assertEqual(self.sound_of(b), "")
        r = server.bulk_patch_posts(server.BulkPatch(ids=[a, b], sound="original"))
        self.assertEqual(r["updated"], [a, b])
        with self.assertRaises(HTTPException):
            server.bulk_patch_posts(server.BulkPatch(ids=[a], sound={"title": ""}))
        r = server.bulk_patch_posts(server.BulkPatch(ids=[a], visibility="public"))
        self.assertEqual(self.sound_of(a), "original")      # không gửi sound: giữ nguyên

    def test_duplicate_and_schedule_keep_sound(self):
        pid = self.add_post(self.tt, sound=json.dumps(choice()))
        dup = server.duplicate_post(pid)["id"]
        self.assertEqual(self.sound_of(dup), self.sound_of(pid))
        bad = self.add_post(self.lite, sound=json.dumps(choice()))     # dữ liệu cũ / sửa tay: không cho lên lịch
        with self.assertRaises(HTTPException):
            server.schedule_post(bad, server.ScheduleBody())
        server.schedule_post(pid, server.ScheduleBody())
        self.assertEqual(db.row("SELECT status FROM posts WHERE id = ?", pid)["status"], "scheduled")

    def test_drive_posts_store_sound(self):
        meta = {"id": "f" * 33, "name": "v.mp4", "size": 1}
        with mock.patch.object(server.drive, "cached_meta", return_value=meta), \
                mock.patch.object(server.hub_stage, "changed"):
            r = server.create_drive_posts(server.DrivePosts(files=[server.DriveFile(id="f" * 33)],
                                                            account_id=self.tt, sound=choice()))
            self.assertEqual(json.loads(self.sound_of(r["created"][0]))["title"], "Mưa Rơi")
            with self.assertRaises(HTTPException):
                server.create_drive_posts(server.DrivePosts(files=[server.DriveFile(id="f" * 33)],
                                                            account_id=self.lite, sound=choice()))

    def test_state_lists_sound_apps(self):
        with mock.patch.object(server, "all_devices", return_value={}), \
                mock.patch.object(server.hub, "status", return_value=[]):
            st = server.state()
        self.assertEqual(st["sound_apps"], ["studio", "studio_island", "studio_xspace", "tiktok", "tiktok_island", "tiktok_xspace"])


class AccountApiTest(ApiCase):
    def test_default_and_listing(self):
        sounds.set_default(self.tt, sounds.DefaultBody(sound=choice("Nhạc kênh")))
        with mock.patch.object(server.watermarks, "settings", return_value={}):
            accs = {a["id"]: a for a in server.list_accounts()}
        self.assertEqual(accs[self.tt]["sounds"]["default"]["title"], "Nhạc kênh")
        self.assertTrue(accs[self.tt]["sounds"]["supported"])
        self.assertNotIn("sounds", accs[self.lite])
        self.assertNotIn("sound_default", accs[self.tt])
        sounds.set_default(self.tt, sounds.DefaultBody(sound=None))
        self.assertIsNone(sounds.get_sounds(self.tt)["default"])
        with self.assertRaises(HTTPException):
            sounds.set_default(self.lite, sounds.DefaultBody(sound=choice()))

    def test_refresh_saves_lists_or_error(self):
        found = {"favorites": [{"title": "Yêu 0", "author": "A", "duration": "0:30"}], "recent": []}
        ok = mock.Mock(side_effect=lambda serial, label, fn: found)
        with mock.patch.object(worker_mod.worker, "device_op", ok):
            r = sounds.refresh_sounds(self.tt)
        self.assertEqual(r["favorites"], found["favorites"])
        self.assertTrue(r["at"])
        self.assertEqual(ok.call_args.args[0], "S1")

        def boom(serial, label, fn):
            raise tiktok.StepError("Mất kết nối adb")
        with mock.patch.object(worker_mod.worker, "device_op", boom), self.assertRaises(HTTPException) as cm:
            sounds.refresh_sounds(self.tt)
        self.assertEqual(cm.exception.status_code, 502)
        kept = sounds.get_sounds(self.tt)
        self.assertEqual((kept["favorites"], kept["error"]), (found["favorites"], "Mất kết nối adb"))   # giữ danh sách cũ
        # máy không kết nối (uiautomator2 ConnectError, không phải StepError): vẫn 502 + lưu lý do, không 500
        with mock.patch.object(worker_mod.worker, "device_op", side_effect=ConnectionError("device S1 not online")), \
                self.assertLogs("gami.sounds", "WARNING"), self.assertRaises(HTTPException) as cm:
            sounds.refresh_sounds(self.tt)
        self.assertEqual(cm.exception.status_code, 502)
        self.assertIn("S1", sounds.get_sounds(self.tt)["error"])
        with mock.patch.object(worker_mod.worker, "device_op", side_effect=worker_mod.DeviceBusy("bài #3")), \
                self.assertRaises(HTTPException) as cm:
            sounds.refresh_sounds(self.tt)
        self.assertEqual(cm.exception.status_code, 409)


# ---------------- worker ----------------
class WorkerSoundTest(ApiCase):
    def setUp(self):
        super().setUp()
        self.jobs = []
        self.poster = mock.Mock(pressed_publish=False, sound_note="")
        self.poster.snapshot.return_value = ""

        def run(job):
            self.jobs.append(job)
            return SimpleNamespace(status="posted", detail="ok", screenshot="")
        self.poster.run.side_effect = run
        self.w = worker_mod.Worker()

        @contextlib.contextmanager
        def video_for(p, serial, ios=False):
            yield Path("/tmp/v.mp4"), ""
        for p in (mock.patch.object(worker_mod, "make_poster", return_value=self.poster),
                  mock.patch.object(hub_stage, "video_for", video_for), mock.patch.object(hub_stage, "after_run"),
                  mock.patch.object(proxies, "blocks_app", return_value=None), mock.patch.object(proxies, "ensure")):
            p.start()
            self.addCleanup(p.stop)

    def run_post(self, pid):
        p = db.row("SELECT p.*, a.username, a.platform, a.device_serial, a.sound_default FROM posts p "
                   "JOIN accounts a ON a.id = p.account_id WHERE p.id = ?", pid)
        self.w.run_post(p)
        return db.row("SELECT * FROM posts WHERE id = ?", pid)

    def test_no_sound_job_unchanged(self):
        p = self.run_post(self.add_post(self.tt, status="scheduled"))
        self.assertEqual((p["status"], p["result_detail"]), ("posted", "ok"))
        self.assertIsNone(self.jobs[0].sound)

    def test_channel_default_and_notes(self):
        db.update("accounts", "id", self.tt, sound_default=json.dumps(choice("Nhạc kênh", orig=0)))
        self.poster.sound_note = "Không thấy nhạc — đã giữ âm gốc"
        p = self.run_post(self.add_post(self.tt, status="scheduled", source="krillin"))
        self.assertEqual(self.jobs[0].sound["title"], "Nhạc kênh")
        self.assertEqual(self.jobs[0].sound["orig"], 100)          # bài lồng tiếng: trộn, không tắt lời thoại
        self.assertIn("lồng tiếng", p["result_detail"])
        self.assertIn("đã giữ âm gốc", p["result_detail"])
        self.assertTrue(p["result_detail"].endswith("ok"))

    def test_sound_error_fails_without_retry(self):
        self.poster.run.side_effect = SoundError("Không thấy nhạc “Mưa Rơi”")
        p = self.run_post(self.add_post(self.tt, sound=json.dumps(choice()), status="scheduled"))
        self.assertEqual(p["status"], "failed")
        self.assertIn("Mưa Rơi", p["last_error"])

    def test_other_errors_still_retry(self):
        self.poster.run.side_effect = tiktok.StepError("Không thấy 'next'")
        p = self.run_post(self.add_post(self.tt, sound=json.dumps(choice()), status="scheduled"))
        self.assertEqual(p["status"], "scheduled")


if __name__ == "__main__":
    unittest.main()
