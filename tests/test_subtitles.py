"""Kiểm thử gắn vietsub vào video "Từ link" (gami/subtitles.py, gami/subfonts.py, gami/app/link_subs.py) và tuỳ chọn
options.subs của việc (mặc định tắt; kiểu / font / cỡ chữ).

Chạy: .venv/bin/python -m unittest discover -s tests -t . -v
Không gọi Krillin thật, không OCR thật (OCR giả), DB tạm riêng cho file này. Phần burn thật cần ffmpeg có libass
(ffmpeg-full của Homebrew) — không có thì bỏ qua, phần còn lại vẫn chạy.
"""

import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("GAMI_DATA_DIR", tempfile.mkdtemp(prefix="gami-test-"))
os.environ.setdefault("GAMI_NO_WORKER", "1")

from fastapi import HTTPException, UploadFile  # noqa: E402

from gami import reframe, subfonts, subtitles as S  # noqa: E402
from gami.app import db  # noqa: E402
from gami.app import krillin_jobs as kj  # noqa: E402
from gami.app import link_subs  # noqa: E402
from tests.test_link_jobs import SRT, FakeKrillin, SyncPool, make_video  # noqa: E402

HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
try:
    LIBASS = S.ffmpeg_bin()
except S.SubtitleError:
    LIBASS = None

PANGOLIN = subfonts.BUNDLED_DIR / "Pangolin" / "Pangolin-Regular.ttf"
LONG = ("Hôm nay mình sẽ hướng dẫn mọi người làm món sủi cảo nhân thịt thật ngon, "
        "chỉ cần vài nguyên liệu đơn giản có sẵn trong bếp là xong ngay.")


class ParseTest(unittest.TestCase):
    def test_parse_srt(self):
        text = ("﻿1\r\n00:00:01,500 --> 00:00:03,000\r\n<i>Xin chào</i>\r\ncả nhà\r\n\r\n"
                "x\n00:00:00.2 --> 00:00:01.0\n{\\an8}Mở đầu\n\n"
                "3\n00:00:05,000 --> 00:00:04,000\nmốc ngược\n\n"
                "4\n00:00:06,000 --> 00:00:07,000\n\n\n"
                "rác không có mốc thời gian\n")
        cues = S.parse_srt(text)
        self.assertEqual([(c.start, c.end, c.text) for c in cues],
                         [(0.2, 1.0, "Mở đầu"), (1.5, 3.0, "Xin chào cả nhà")])
        self.assertEqual(len(S.parse_srt(SRT)), 3)
        self.assertEqual(S.parse_srt(""), [])

    def test_note_only_cues_dropped(self):
        # #107: AI dịch của Krillin ghi "(Không nghe rõ)" cho đoạn whisper nghe ra rác → không được nháy lên video
        text = ("1\n00:01:04,880 --> 00:01:06,980\nHóa ra Mèo Mun vẫn thích ăn cá kho nhỉ.\n\n"
                "2\n00:01:07,940 --> 00:01:07,990\n(Không nghe rõ)\n\n"
                "3\n00:01:07,940 --> 00:01:08,120\n [Nhạc]. \n\n"
                "4\n00:01:09,000 --> 00:01:10,000\nkhông cần vội vàng (cứ từ từ, thong thả mà làm).\n\n"
                "5\n00:01:10,000 --> 00:01:11,000\n(Cười) Thật à?\n")
        self.assertEqual([c.text for c in S.parse_srt(text)],
                         ["Hóa ra Mèo Mun vẫn thích ăn cá kho nhỉ.",
                          "không cần vội vàng (cứ từ từ, thong thả mà làm).", "(Cười) Thật à?"])
        for note in ("(Không nghe rõ)", "（听不清）", "【Nhạc nền】", "(Không nghe rõ)…"):
            self.assertTrue(S.is_note(note), note)
        for line in ("(Cười) Thật à?", "Ba loại rau (rau ăn lá).", "(a) và (b)", ""):
            self.assertFalse(S.is_note(line), line)


class LayoutTest(unittest.TestCase):
    width = S.W - 2 * S.SIDE

    def test_wrap_balanced_within_width(self):
        lines = S.wrap("Haizz, cuối cùng cũng được uống trà nóng hổi.", self.width)
        self.assertEqual(len(lines), 2)
        for li in lines:
            self.assertLessEqual(S.text_width(li), self.width)
        a, b = (S.text_width(li) for li in lines)
        self.assertLess(abs(a - b), S.make_look().cap * 8)      # hai dòng gần bằng nhau
        self.assertEqual(S.wrap("Ối chà!", self.width), ["Ối chà!"])

    def test_long_cue_split_into_short_pieces(self):
        cue = S.Cue(10.0, 18.0, LONG)
        parts = S.split_cue(cue, self.width)
        self.assertGreater(len(parts), 1)
        self.assertEqual(parts[0][0].start, 10.0)
        self.assertEqual(parts[-1][0].end, 18.0)
        for (a, _), (b, _) in zip(parts, parts[1:]):
            self.assertEqual(a.end, b.start)                    # nối liền, không hở không chồng
        for piece, lines in parts:
            self.assertLessEqual(len(lines), S.MAX_LINES)
            self.assertEqual(" ".join(lines), piece.text)
        self.assertEqual(" ".join(p.text for p, _ in parts), LONG)  # không mất / lặp chữ

    def test_short_cue_not_split_even_if_long_text(self):
        parts = S.split_cue(S.Cue(0, 0.6, LONG), self.width)
        self.assertEqual(len(parts), 1)
        self.assertGreater(len(parts[0][1]), S.MAX_LINES)

    def test_video_rect(self):
        self.assertEqual(S.video_rect(1920, 1080, 1080, 1920, "blur"), (0, 656, 1080, 608))
        self.assertEqual(S.video_rect(1080, 1922, 1080, 1920, "vertical"), (0, 0, 1079, 1920))
        self.assertEqual(S.video_rect(1280, 720, 1080, 1920, "crop"), (0, 0, 1080, 1920))
        self.assertEqual(S.video_rect(1080, 1920, 1080, 1920, "copy"), (0, 0, 1080, 1920))

    def test_placement(self):
        blur = S.video_rect(1920, 1080, 1080, 1920, "blur")
        p = S.placement(1080, 1920, blur)
        self.assertEqual((p["an"], p["y"]), (8, 656 + 608 + S.GAP_BELOW_VIDEO))   # ngay dưới video, trên nền mờ
        full = (0, 0, 1080, 1920)
        self.assertEqual(S.placement(1080, 1920, full), {"an": 2, "x": 540, "y": 1920 - S.SAFE_BOTTOM})
        # che sub Trung: vietsub đè đúng dải đã làm mờ
        self.assertEqual(S.placement(1080, 1920, full, band=(170, 1150, 740, 60), cover=True), {"an": 5, "x": 540, "y": 1180})
        low = S.placement(1080, 1920, full, band=(170, 1700, 740, 60), cover=True)    # dải quá thấp: chỗ an toàn
        self.assertEqual((low["an"], low["y"]), (2, 1920 - S.SAFE_BOTTOM))
        # không che: sub Trung không vướng chỗ mặc định thì giữ nguyên, vướng thì dời vietsub lên trên dải
        self.assertEqual(S.placement(1080, 1920, full, band=(170, 1150, 740, 60)), {"an": 2, "x": 540, "y": 1450})
        self.assertEqual(S.placement(1080, 1920, full, band=(170, 1378, 738, 106)),
                         {"an": 2, "x": 540, "y": 1378 - S.GAP_BELOW_VIDEO // 2})
        self.assertEqual(S.placement(1080, 1920, blur, band=(382, 1148, 316, 56))["an"], 8)   # sub Trung trong hình
        # mọi kiểu đặt: khối 2 dòng không lấn vùng giao diện TikTok, không đè sub Trung khi không che
        block = S.make_look().block(S.MAX_LINES) * S.LINE_GAP
        for band in (None, (170, 1378, 738, 106), (382, 1148, 316, 56), (170, 1250, 740, 70)):
            for rect in (blur, full):
                for cover in (False, True):
                    p = S.placement(1080, 1920, rect, band, cover=cover)
                    top, bottom = {8: (p["y"], p["y"] + block), 5: (p["y"] - block / 2, p["y"] + block / 2),
                                   2: (p["y"] - block, p["y"])}[p["an"]]
                    self.assertLessEqual(bottom, 1920 - S.HARD_BOTTOM)
                    self.assertGreaterEqual(top, S.SAFE_TOP)
                    if band and not cover:
                        self.assertFalse(top < band[1] + band[3] and band[1] < bottom, (band, rect))


class AssTest(unittest.TestCase):
    def test_classic(self):
        cues = S.parse_srt(SRT) + [S.Cue(6, 7, "a {b} \\N c")]
        text, n = S.to_ass(cues, rect=(0, 656, 1080, 608))
        self.assertIn("PlayResX: 1080\nPlayResY: 1920", text)
        self.assertIn("Style: Sub,Be Vietnam Pro ExtraBold,64.00,", text)      # mặc định: như trước khi chọn được font
        events = [ln for ln in text.splitlines() if ln.startswith("Dialogue:")]
        self.assertEqual(n, 4)
        # mỗi dòng một sự kiện, đặt theo chân chữ: khối chữ bắt đầu ngay dưới video (y = 1300), dòng cách nhau đều
        self.assertEqual(events[:2], ["Dialogue: 0,0:00:00.00,0:00:02.00,Sub,,0,0,0,,{\\an2\\pos(540,1364)}Hôm nay mình",
                                      "Dialogue: 0,0:00:00.00,0:00:02.00,Sub,,0,0,0,,{\\an2\\pos(540,1428)}thử món này,"])
        self.assertEqual(len(events), 5)
        self.assertTrue(events[-1].endswith("{\\an2\\pos(540,1364)}a (b) /N c"))   # chữ người dùng không thành lệnh ASS
        self.assertNotIn("<i>", text)

    def test_karaoke_durations_add_up(self):
        text, _ = S.to_ass([S.Cue(1.0, 3.5, "Dứa lại ra đời rồi!")], style="karaoke")
        ev = next(ln for ln in text.splitlines() if ln.startswith("Dialogue:"))
        ks = [int(x) for x in __import__("re").findall(r"\\kf(\d+)", ev)]
        self.assertEqual(len(ks), 5)
        self.assertEqual(sum(ks), 250)
        self.assertIn("&H0000E6FF,&H00FFFFFF", text)              # tô vàng (Primary) từ trắng (Secondary)

    def test_karaoke_two_lines(self):
        # dòng 2 là sự kiện riêng: mở đầu bằng {\k} rỗng dài đúng bằng thời gian tô dòng 1
        text, _ = S.to_ass([S.Cue(0, 2, "Hôm nay mình sẽ hướng dẫn mọi người")], style="karaoke")
        a, b = [ln for ln in text.splitlines() if ln.startswith("Dialogue:")]
        ka, kb = ([int(x) for x in re.findall(r"\\kf(\d+)", ev)] for ev in (a, b))
        self.assertIn(f"{{\\k{sum(ka)}}}{{\\kf", b)
        self.assertEqual(sum(ka) + sum(kb), 200)

    def test_box_and_bad_style(self):
        text, _ = S.to_ass(S.parse_srt(SRT), style="box")
        self.assertIn("Style: Box,", text)                    # hộp nền là hình vẽ, chữ không viền
        self.assertRegex(text, r"Style: Sub,.*,0,0,0,0,100,100,0,0,1,0,0,2,")
        box, a, b = [ln for ln in S.to_ass([S.Cue(0, 2, "Hôm nay mình sẽ hướng dẫn mọi người")], style="box")[0]
                     .splitlines() if ln.startswith("Dialogue:")]
        # một hình vẽ gồm 2 hộp (chỗ chồng nhau không đậm hơn), nằm dưới 2 dòng chữ
        self.assertRegex(box, r"^Dialogue: 0,.*,Box,,0,0,0,,\{\\an7\\pos\(\d+,\d+\)\\p1\}m ")
        path = box.split("\\p1}")[1]
        self.assertEqual(path.count("m "), 2)
        self.assertEqual(min(int(v) for v in re.findall(r"-?\d+", path)), 0)    # hình bắt đầu ở góc (0, 0) của \pos
        self.assertTrue(a.startswith("Dialogue: 1,") and b.startswith("Dialogue: 1,"))
        with self.assertRaises(S.SubtitleError):
            S.to_ass(S.parse_srt(SRT), style="neon")

    def test_landscape_keep(self):
        text, _ = S.to_ass(S.parse_srt(SRT), 1920, 1080)
        self.assertIn("PlayResX: 1920\nPlayResY: 1080", text)
        self.assertIn("Style: Sub,Be Vietnam Pro ExtraBold,64.00,", text)    # video ngang: cỡ theo chiều cao


class CaseColorTest(unittest.TestCase):
    """Kiểu chữ (in hoa / thường) và màu chữ / viền / hộp / tô."""

    @staticmethod
    def events(text):
        return [ln.split("}", 1)[-1] for ln in text.splitlines() if ln.startswith("Dialogue:") and ",Box," not in ln]

    def test_case(self):
        self.assertEqual(S.apply_case("Đừng ăn nữa, Ữ ơi!", "upper"), "ĐỪNG ĂN NỮA, Ữ ƠI!")
        self.assertEqual(S.apply_case("Đừng ĂN Nữa", "lower"), "đừng ăn nữa")
        self.assertEqual(S.apply_case("Đừng ĂN", ""), "Đừng ĂN")
        up, _ = S.to_ass(S.parse_srt(SRT), case="upper")
        self.assertEqual(self.events(up)[:2], ["HÔM NAY MÌNH", "THỬ MÓN NÀY,"])
        low, _ = S.to_ass([S.Cue(0, 2, "Hôm Nay")], case="lower")
        self.assertEqual(self.events(low), ["hôm nay"])
        kara, _ = S.to_ass([S.Cue(0, 2, "dứa lại ra đời")], style="karaoke", case="upper")
        self.assertIn("{\\kf", kara)
        self.assertIn("DỨA", kara)
        with self.assertRaises(S.SubtitleError):
            S.to_ass([S.Cue(0, 2, "a")], case="title")

    def test_upper_is_wider_so_wraps_earlier(self):
        text = "Hôm nay mình thử món này, ngon hơn mình nghĩ nhiều luôn đó bạn ơi"
        look = S.make_look()
        self.assertGreater(S.text_width(text.upper(), look), S.text_width(text, look))
        n_up = S.to_ass([S.Cue(0, 6, text)], case="upper")[1]
        self.assertGreaterEqual(n_up, S.to_ass([S.Cue(0, 6, text)])[1])

    def test_colour_parsing(self):
        self.assertEqual(S.color("#ffe600", "#000000"), "#FFE600")
        self.assertEqual(S.color("f0a", "#000000"), "#FF00AA")
        self.assertEqual(S.color("", "#123456"), "#123456")
        for bad in ("vàng", "#12345", "#GGGGGG", "rgb(1,2,3)"):
            with self.assertRaises(S.SubtitleError, msg=bad):
                S.color(bad, "#000000")
        self.assertEqual(S.palette(None), S.COLORS)
        self.assertEqual(S.palette({"text": "#00f"}), {**S.COLORS, "text": "#0000FF"})
        self.assertEqual(S.ass_colour("#FFE600"), "&H0000E6FF")             # &HAABBGGRR
        self.assertEqual(S.ass_colour("#112233", "5A"), "&H5A332211")

    def test_style_colours(self):
        pal = {"text": "#FFE600", "edge": "#FF0000", "fill": "#00FF00"}
        classic, _ = S.to_ass([S.Cue(0, 2, "a")], colors=pal)
        self.assertRegex(classic, r"Style: Sub,[^,]+,64.00,&H0000E6FF,&H0000E6FF,&H000000FF,&H80000000,")
        kara, _ = S.to_ass([S.Cue(0, 2, "a")], style="karaoke", colors=pal)
        self.assertRegex(kara, r"Style: Sub,[^,]+,64.00,&H0000FF00,&H0000E6FF,&H000000FF,")   # tô xanh từ vàng
        box, _ = S.to_ass([S.Cue(0, 2, "a")], style="box", colors=pal)
        self.assertRegex(box, r"Style: Sub,[^,]+,64.00,&H0000E6FF,")
        self.assertIn("Style: Box,", box)
        self.assertRegex(box, r"Style: Box,[^,]+,[\d.]+,&H5A0000FF,&H5A0000FF,")     # hộp đỏ, vẫn mờ 35%
        default, _ = S.to_ass([S.Cue(0, 2, "a")], style="box")
        self.assertRegex(default, r"Style: Box,[^,]+,[\d.]+,&H5A000000,")           # mặc định: hộp đen như trước


class FontCatalogTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gami-fonts-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.user = self.tmp / "user"

    def test_bundled_fonts(self):
        fonts = subfonts.catalog(None)
        self.assertEqual(fonts[0].id, subfonts.DEFAULT_FONT)
        self.assertGreaterEqual(len(fonts), 9)
        self.assertEqual(len({f.label for f in fonts}), len(fonts))
        for f in fonts:
            self.assertEqual(f.missing, "", f.id)                       # đủ chữ tiếng Việt
            self.assertFalse(f.variable or f.user, f.id)
            self.assertTrue((subfonts.BUNDLED_DIR / f"OFL-{f.path.parent.name}.txt").is_file(), f.id)   # có giấy phép
            self.assertTrue(0.5 < f.cap < 0.85 and f.top > f.cap and 0 < f.bottom < 0.5, (f.id, f.cap, f.top, f.bottom))
            self.assertTrue(f.names[0].startswith(f.label), f.id)       # nhãn: tên đầy đủ bỏ chữ "Regular"
        self.assertEqual(subfonts.find("Pangolin-Regular", None).label, "Pangolin")
        self.assertIsNone(subfonts.find("", None))

    def test_upload_dedupe_delete(self):
        bundled = self.tmp / "bundled"
        bundled.mkdir()
        default = subfonts.default_font()
        shutil.copy(default.path, bundled)
        data = PANGOLIN.read_bytes()
        with mock.patch.object(subfonts, "BUNDLED_DIR", bundled):       # Pangolin chưa có sẵn → tải lên được
            f, new = subfonts.save("Phông chữ đẹp.TTF", data, self.user)
            self.assertTrue(new and f.user)
            self.assertEqual((f.id, f.label, f.path.name), ("Phong-chu-dep", "Pangolin", "Phong-chu-dep.ttf"))
            again, new = subfonts.save("khac.ttf", data, self.user)     # cùng nội dung: không lưu thêm
            self.assertEqual((again.id, new), (f.id, False))
            with self.assertRaisesRegex(subfonts.FontError, "Đã có font “Be Vietnam Pro ExtraBold” \\(font có sẵn\\)"):
                subfonts.save("x.ttf", default.path.read_bytes(), self.user)
            for name, blob in (("a.woff2", data), ("a.ttf", b"x" * 40), ("a.otf", b"ttcf" + data[4:]), ("a.ttf", b"")):
                with self.assertRaises(subfonts.FontError, msg=name):
                    subfonts.save(name, blob, self.user)
            self.assertEqual([x.id for x in subfonts.catalog(self.user)], [subfonts.DEFAULT_FONT, "Phong-chu-dep"])
            self.assertEqual([x.name for x in self.user.iterdir()], ["Phong-chu-dep.ttf"])     # không sót file .part
            with self.assertRaisesRegex(subfonts.FontError, "không xoá được"):
                subfonts.delete(subfonts.DEFAULT_FONT, self.user)
            self.assertEqual(subfonts.delete("Phong-chu-dep", self.user).label, "Pangolin")
            self.assertIsNone(subfonts.find("Phong-chu-dep", self.user))
            # tên file trùng id font có sẵn: đổi id, không che font có sẵn
            f, _ = subfonts.save(f"{subfonts.DEFAULT_FONT}.ttf", data, self.user)
            self.assertEqual(f.id, f"{subfonts.DEFAULT_FONT}-2")
            self.assertEqual(subfonts.find(subfonts.DEFAULT_FONT, self.user).path, bundled / default.path.name)


class LookTest(unittest.TestCase):
    def test_default_look_unchanged(self):
        look = S.make_look()
        self.assertEqual((look.name, round(look.size, 6)), ("Be Vietnam Pro ExtraBold", S.BASE_SIZE))
        self.assertAlmostEqual(look.width, 549, delta=2)       # dòng dài tối đa như trước (~21 ký tự)
        self.assertAlmostEqual(look.block(2), 128, delta=1)

    def test_every_font_same_cap_height(self):
        base = S.make_look()
        for f in subfonts.catalog(None):
            for style in S.STYLES:
                look = S.make_look(f, style=style)
                self.assertAlmostEqual(look.cap, base.cap, places=6, msg=f.id)
                self.assertAlmostEqual(look.width, base.width, places=6, msg=f.id)
                if style != "box":
                    self.assertGreaterEqual(look.pitch, S.PITCH_CAPS * look.cap - 1e-9)
                    self.assertGreaterEqual(look.pitch, (f.top + f.bottom) * look.em - 1e-9)   # dấu dòng dưới không chạm chân dòng trên
        big, small = S.make_look(size=140), S.make_look(size=85)
        self.assertAlmostEqual(big.cap / base.cap, 1.4)
        self.assertAlmostEqual(small.width / base.width, 0.85)
        self.assertLessEqual(S.make_look(size=180).width, S.W - 2 * S.SIDE)    # chữ to: dòng không quá khung trừ lề
        self.assertAlmostEqual(S.make_look(out_w=720, out_h=1280).cap, base.cap * 720 / 1080)

    def test_font_in_ass(self):
        mali = subfonts.find("Mali-SemiBold", None)
        text, _ = S.to_ass([S.Cue(0, 2, "Hôm nay mình sẽ hướng dẫn mọi người")], font=mali, size=120,
                           font_name="Mali SemiBold")
        look = S.make_look(mali, 120)
        self.assertIn(f"Style: Sub,Mali SemiBold,{look.size:.2f},", text)
        self.assertGreater(look.size, 64 * 1.2 * 1.3)          # Mali: dòng libass cao 2,1 em → cỡ ASS lớn hơn hẳn
        ys = [int(y) for y in re.findall(r"\\pos\(540,(\d+)\)", text)]
        self.assertEqual(len(ys), 2)
        self.assertAlmostEqual(ys[1] - ys[0], look.pitch, delta=1)
        self.assertIn(",1,7,2,2,", text)                       # viền to theo cỡ chữ (100%: viền 6, bóng 2)


class LinkSubsApiTest(unittest.TestCase):
    """/api/subs/…: danh sách font, tải lên / xoá, file font cho giao diện."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gami-subs-api-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        bundled = self.tmp / "bundled"
        bundled.mkdir()
        shutil.copy(subfonts.default_font().path, bundled)
        for p in (mock.patch.object(db, "DATA_DIR", self.tmp), mock.patch.object(subfonts, "BUNDLED_DIR", bundled)):
            p.start()
            self.addCleanup(p.stop)

    @staticmethod
    def up(name, data):
        return UploadFile(file=io.BytesIO(data), filename=name)

    def test_upload_list_delete(self):
        r = link_subs.list_fonts()
        self.assertEqual(([f["id"] for f in r["fonts"]], r["default"], r["default_size"]), ([subfonts.DEFAULT_FONT], subfonts.DEFAULT_FONT, 100))
        self.assertEqual(r["fonts"][0]["default"], True)
        with mock.patch.object(S, "check_font", return_value="Pangolin") as check:
            r = link_subs.upload_fonts([self.up("Pangolin.ttf", PANGOLIN.read_bytes()), self.up("ghi-chu.txt", b"x")])
        check.assert_called_once()
        self.assertEqual([(a["id"], a["new"]) for a in r["added"]], [("Pangolin", True)])
        self.assertEqual(r["errors"], [{"file": "ghi-chu.txt", "error": "Chỉ nhận file .ttf hoặc .otf"}])
        self.assertEqual([f["id"] for f in r["fonts"]], [subfonts.DEFAULT_FONT, "Pangolin"])
        self.assertTrue((self.tmp / "fonts" / "Pangolin.ttf").is_file())
        self.assertEqual(link_subs.font_file("Pangolin").media_type, "font/ttf")
        with self.assertRaises(HTTPException):
            link_subs.font_file("nope")
        self.assertEqual([f["id"] for f in link_subs.delete_font("Pangolin")["fonts"]], [subfonts.DEFAULT_FONT])
        with self.assertRaises(HTTPException):
            link_subs.delete_font(subfonts.DEFAULT_FONT)

    def test_sample_validation(self):
        for kw in ({"case": "title"}, {"color": "vàng"}, {"edge": "#12"}, {"style": "neon"}):
            with self.assertRaises(HTTPException, msg=kw) as e:
                link_subs.sample(**kw)
            self.assertEqual(e.exception.status_code, 400)
        seen = {}
        with mock.patch.object(S, "sample", side_effect=lambda out, *a, **kw: (seen.update(kw), out.write_bytes(b"jpg"))), \
                mock.patch.object(link_subs, "_background", return_value=None):
            r = link_subs.sample(case="upper", color="ffe600", edge="", fill="#0f0")
        self.assertEqual(r.body, b"jpg")
        self.assertEqual(seen, {"case": "upper", "colors": {"text": "#FFE600", "edge": "#000000", "fill": "#00FF00"}})

    def test_libass_reject_removes_file(self):
        with mock.patch.object(S, "check_font", side_effect=S.SubtitleError("libass không dùng được font")), \
                self.assertRaises(HTTPException) as e:
            link_subs.upload_fonts([self.up("Pangolin.ttf", PANGOLIN.read_bytes())])
        self.assertIn("libass", e.exception.detail)
        self.assertEqual(list((self.tmp / "fonts").iterdir()), [])


@unittest.skipUnless(LIBASS, "cần ffmpeg có libass (brew install ffmpeg-full)")
class FontLibassTest(unittest.TestCase):
    """libass thật: tên font nhận được, ảnh mẫu."""

    def test_ass_name_every_bundled_font(self):
        for f in subfonts.catalog(None):
            self.assertIn(S.ass_name(f), f.names, f.id)

    def test_sample_differs_by_font(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d) / "a.jpg", Path(d) / "b.jpg"
            S.sample(a)
            S.sample(b, subfonts.find("Pangolin-Regular", None), 140, "karaoke")
            c = Path(d) / "c.jpg"
            S.sample(c, case="upper", colors={"text": "#FFE600", "edge": "#FF0000"})
            self.assertNotEqual(a.read_bytes(), c.read_bytes())
            self.assertEqual(a.read_bytes()[:3], b"\xff\xd8\xff")       # JPEG
            self.assertNotEqual(a.read_bytes(), b.read_bytes())
            self.assertEqual(sorted(p.name for p in Path(d).iterdir()), ["a.jpg", "b.jpg", "c.jpg"])   # không sót file tạm


class CoverTest(unittest.TestCase):
    rect = (0, 0, 1080, 1920)

    def test_intervals(self):
        cues = [S.Cue(1, 2, "a"), S.Cue(2.3, 3, "b"), S.Cue(10, 11, "c")]
        self.assertEqual(S.intervals(cues), [(0.75, 3.25), (9.75, 11.25)])

    def test_sample_times(self):
        self.assertEqual(S.sample_times([S.Cue(36, 38, "x")]), [36.5, 37.0, 37.5])
        many = [S.Cue(i, i + 0.5 + i / 100, "x") for i in range(20)]
        self.assertEqual(len(S.sample_times(many, 6)), 6)

    def test_band_from_boxes(self):
        sub = (1400, 300, 480, 60, "差点就吃荤馅饺子了")
        frames = [[sub, (100, 50, 300, 50, "抖音号 12345"), (1500, 700, 200, 40, "@Demo Lab")],
                  [(1404, 340, 400, 58, "妈妈只是靠一下")], [], [(1398, 320, 440, 62, "好的")]]
        band = S.band_from_boxes(frames, 1080, 1920, self.rect)
        x, y, w, h = band
        self.assertLessEqual(y, 1398)
        self.assertGreaterEqual(y + h, 1460)
        self.assertLess(h, 140)
        self.assertAlmostEqual(x + w / 2, 540, delta=2)          # che đối xứng quanh tâm hình
        self.assertLessEqual(x, 300)
        # chỉ thấy ở 1 khung, chữ Latin, chữ ở nửa trên → không che gì
        self.assertIsNone(S.band_from_boxes([[sub], [], [], []], 1080, 1920, self.rect))
        self.assertIsNone(S.band_from_boxes([[(1400, 300, 480, 60, "Hello world")]] * 4, 1080, 1920, self.rect))
        self.assertIsNone(S.band_from_boxes([[(300, 300, 480, 60, "标题文字")]] * 4, 1080, 1920, self.rect))

    def test_cover_filter(self):
        g = S.cover_filter((170, 1378, 738, 106), [(0.5, 2.0), (3.0, 4.0)])
        self.assertIn("crop=738:106:170:1378", g)
        self.assertIn("enable='between(t,0.500,2.000)+between(t,3.000,4.000)'", g)
        self.assertTrue(g.endswith("[cv]"))


class FfmpegPickTest(unittest.TestCase):
    def setUp(self):
        S.ffmpeg_bin.cache_clear()
        self.addCleanup(S.ffmpeg_bin.cache_clear)

    def test_env_first_then_raise_when_none_has_libass(self):
        with mock.patch.dict(os.environ, {"GAMI_FFMPEG_SUBS": "/bin/echo"}), \
                mock.patch.object(S, "_has_libass", side_effect=lambda exe: exe == "/bin/echo"):
            self.assertEqual(S.ffmpeg_bin(), "/bin/echo")
        S.ffmpeg_bin.cache_clear()
        with mock.patch.object(S, "_has_libass", return_value=False), self.assertRaises(S.SubtitleError) as e:
            S.ffmpeg_bin()
        self.assertIn("ffmpeg-full", str(e.exception))


def frame_rgb(video: Path, at: float, crop: str) -> bytes:
    return subprocess.run(["ffmpeg", "-v", "error", "-ss", str(at), "-i", str(video), "-frames:v", "1",
                           "-vf", f"crop={crop}", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                          capture_output=True, check=True).stdout


@unittest.skipUnless(HAS_FFMPEG and LIBASS, "cần ffmpeg có libass (brew install ffmpeg-full)")
class BurnTest(unittest.TestCase):
    def test_burn_keeps_size_duration_audio(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "in.mp4"
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=0x406080:s=1080x1920:r=25:d=3",
                            "-f", "lavfi", "-i", "sine=frequency=440:duration=3", "-shortest", "-c:v", "libx264",
                            "-pix_fmt", "yuv420p", "-c:a", "aac", str(src)], check=True)
            dest = Path(d) / "out.mp4"
            with mock.patch.object(S, "locate_burned", return_value=None):     # không OCR thật trong test
                meta = S.burn(src, dest, SRT, "classic", "copy", (1080, 1920))
            out = reframe.probe(dest)
            self.assertEqual((out["width"], out["height"], out["has_audio"]), (1080, 1920, True))
            self.assertAlmostEqual(out["duration"], 3, delta=0.3)
            self.assertEqual((meta["cues"], meta["cover"]), (3, None))
            band = "1080:300:0:1250"           # vùng phụ đề (mặc định: mép dưới ở y = 1450)
            self.assertNotEqual(frame_rgb(src, 1.0, band), frame_rgb(dest, 1.0, band))
            self.assertEqual(sorted(p.name for p in Path(d).iterdir()), ["in.mp4", "out.mp4"])   # không sót file tạm
            # ghi đè chính file nguồn (cách krillin_jobs dùng), kèm che sub Trung ở dải đã biết
            with mock.patch.object(S, "locate_burned", return_value=(170, 1378, 738, 106)):
                meta = S.burn(dest, dest, SRT, "karaoke", "copy", (1080, 1920), cover=True,
                              font=subfonts.find("Sriracha-Regular", None), size=120)
            self.assertEqual(meta["cover"], [170, 1378, 738, 106])
            self.assertEqual((meta["font"], meta["font_label"], meta["size"]), ("Sriracha-Regular", "Sriracha", 120))
            self.assertEqual(reframe.probe(dest)["width"], 1080)
            self.assertEqual(sorted(p.name for p in Path(d).iterdir()), ["in.mp4", "out.mp4"])


@unittest.skipUnless(HAS_FFMPEG, "cần ffmpeg")
class LinkJobSubsTest(unittest.TestCase):
    """options.subs của việc Từ link: mặc định tắt, bật thì burn sau khi chuyển khung."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="gami-subs-test-"))
        cls.patches = [mock.patch.object(db, "DB_PATH", cls.tmp / "gami.db"),
                       mock.patch.object(db, "MEDIA_DIR", cls.tmp / "media"),
                       mock.patch.object(db, "THUMB_DIR", cls.tmp / "thumbs"),
                       mock.patch.object(kj, "JOBS_DIR", cls.tmp / "link_jobs"),
                       mock.patch.object(kj, "_suggest_pool", SyncPool()),
                       mock.patch.object(kj.source_caption, "fetch", mock.Mock(return_value="")),
                       mock.patch.object(kj, "_resolve", return_value="")]
        for p in cls.patches:
            p.start()
        db.init()
        cls.video = make_video(cls.tmp / "krillin_out.mp4", 640, 360, 2.0)

    @classmethod
    def tearDownClass(cls):
        for p in cls.patches:
            p.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        db.execute("DELETE FROM posts")
        db.execute("DELETE FROM link_jobs")
        self.fake = FakeKrillin(self.video)
        p = mock.patch.multiple(kj.krillin, create_batch=self.fake.create_batch, get_batch=self.fake.get_batch,
                                queue_action=self.fake.queue_action, download=self.fake.download)
        p.start()
        self.addCleanup(p.stop)
        self.poller = kj.Poller()

    def run_job(self, **kw):
        jid = kj.create_link_jobs(kj.LinkJobsIn(text="https://v.douyin.com/abc/", **kw))["created"][0]
        self.poller.tick()
        self.fake.done("completed")
        self.poller.tick()
        return db.row("SELECT * FROM link_jobs WHERE id = ?", jid)

    def test_off_by_default(self):
        with mock.patch.object(kj.subtitles, "burn", side_effect=AssertionError("không được gắn phụ đề")):
            j = self.run_job()
        self.assertEqual(j["status"], "done", j["last_error"])
        self.assertNotIn("subs", json.loads(j["options"]))
        self.assertNotIn("subs", json.loads(j["video_info"]))
        self.assertTrue(Path(j["srt_path"]).is_file())          # vẫn có SRT cho CapCut như cũ

    def test_on_burns_after_reframe(self):
        calls = []

        def burn(src, dest, srt_text, style, frame_filter, source_size, cover, font=None, size=100, case="", colors=None):
            calls.append((src == dest, reframe.probe(src)["height"], style, frame_filter, source_size, cover, srt_text,
                          font.id, size, case, colors))
            return {"style": style, "font": font.id, "font_label": font.label, "size": size, "case": case, "colors": colors,
                    "pieces": 3, "burned": None, "cover": None, "cover_asked": cover, "cues": 3}

        with mock.patch.object(kj.subtitles, "burn", side_effect=burn):
            j = self.run_job(subs="karaoke", subs_cover=True)
        self.assertEqual(j["status"], "done", j["last_error"])
        self.assertEqual(json.loads(j["options"])["subs"],
                         {"style": "karaoke", "cover": True, "font": subfonts.DEFAULT_FONT, "size": 100, "case": "",
                          "colors": S.COLORS})
        self.assertEqual(calls, [(True, 1920, "karaoke", "blur", (640, 360), True, SRT, subfonts.DEFAULT_FONT, 100, "",
                                  S.COLORS)])
        self.assertEqual(json.loads(j["video_info"])["subs"],
                         {"style": "karaoke", "font": subfonts.DEFAULT_FONT, "font_label": "Be Vietnam Pro ExtraBold",
                          "size": 100, "case": "", "colors": S.COLORS, "pieces": 3, "burned": None, "cover": None,
                          "cover_asked": True})
        p = db.row("SELECT * FROM posts WHERE id = ?", j["post_id"])
        self.assertEqual(p["video_path"], j["video_path"])
        self.assertTrue(p["caption"].startswith("Hôm nay mình thử món này"))   # caption vẫn từ phụ đề như cũ

    def test_font_size_case_colors(self):
        seen = []
        burn = lambda *a, font=None, size=100, case="", colors=None: seen.append((font and font.id, size, case, colors)) or {"style": a[3], "pieces": 1}  # noqa: E731
        with mock.patch.object(kj.subtitles, "burn", side_effect=burn):
            j = self.run_job(subs="box", subs_font="Pangolin-Regular", subs_size=120, subs_case="upper",
                             subs_color="#ffe600", subs_edge="f0f")
        self.assertEqual(j["status"], "done", j["last_error"])
        colors = {"text": "#FFE600", "edge": "#FF00FF", "fill": "#FFE600"}
        self.assertEqual(json.loads(j["options"])["subs"], {"style": "box", "cover": False, "font": "Pangolin-Regular",
                                                            "size": 120, "case": "upper", "colors": colors})
        self.assertEqual(seen, [("Pangolin-Regular", 120, "upper", colors)])

    def test_deleted_font_falls_back_to_default(self):
        jid = kj.create_link_jobs(kj.LinkJobsIn(text="https://v.douyin.com/del/", subs="classic",
                                                subs_font="Pangolin-Regular"))["created"][0]
        seen = []
        burn = lambda *a, font=None, **kw: seen.append(font) or {"style": a[3], "pieces": 1}  # noqa: E731
        with mock.patch.object(kj.link_subs, "find", return_value=None), \
                mock.patch.object(kj.subtitles, "burn", side_effect=burn), self.assertLogs("gami", "WARNING") as logs:
            self.poller.tick()
            self.fake.done("completed")
            self.poller.tick()
        self.assertEqual(db.row("SELECT status FROM link_jobs WHERE id = ?", jid)["status"], "done")
        self.assertEqual(seen, [None])                          # None = font mặc định
        self.assertIn("Pangolin-Regular", "\n".join(logs.output))

    def test_burn_error_retries_and_leaves_no_file(self):
        with mock.patch.object(kj.subtitles, "burn", side_effect=S.SubtitleError("ffmpeg thiếu libass")):
            j = self.run_job(subs="classic")
            self.assertEqual((j["status"], j["attempts"]), ("finishing", 1))
            self.assertIn("libass", j["last_error"])
            self.assertEqual(list((self.tmp / "media").glob("*_link*")), [])
            for _ in range(2):
                self.poller.tick()
        j = db.row("SELECT * FROM link_jobs WHERE id = ?", j["id"])
        self.assertEqual(j["status"], "failed")
        self.assertIsNone(j["post_id"])

    def test_validation(self):
        with self.assertRaises(HTTPException):
            kj.create_link_jobs(kj.LinkJobsIn(text="https://v.douyin.com/x1/", subs="neon"))
        with self.assertRaises(HTTPException):          # không lồng tiếng: chưa có phụ đề để gắn
            kj.create_link_jobs(kj.LinkJobsIn(text="https://v.douyin.com/x2/", dub=False, subs="classic"))
        for kw in ({"subs_font": "khong-co"}, {"subs_size": 10}, {"subs_size": 500}, {"subs_case": "title"},
                   {"subs_color": "vàng"}, {"subs_edge": "#12345"}, {"subs_fill": "#GGGGGG"}):
            with self.assertRaises(HTTPException, msg=kw):
                kj.create_link_jobs(kj.LinkJobsIn(text="https://v.douyin.com/x3/", subs="classic", **kw))
        self.assertEqual(db.rows("SELECT id FROM link_jobs"), [])

    def test_old_or_broken_options_mean_off(self):
        for opts in ({}, {"subs": True}, {"subs": {"style": "neon"}}, {"subs": None}):
            self.assertIsNone(kj._subs({"options": json.dumps(opts)}))
        self.assertEqual(kj._subs({"options": json.dumps({"subs": {"style": "box"}})}),       # việc tạo trước khi có font
                         {"style": "box", "cover": False, "font": "", "size": 100, "case": "", "colors": S.COLORS})
        self.assertEqual(kj._subs({"options": json.dumps({"subs": {"style": "box", "font": "X", "size": 999}})})["size"], 100)
        odd = kj._subs({"options": json.dumps({"subs": {"style": "box", "case": "title",
                                                        "colors": {"text": "#00f", "edge": "xanh", "fill": None}}})})
        self.assertEqual((odd["case"], odd["colors"]), ("", {**S.COLORS, "text": "#0000FF"}))


if __name__ == "__main__":
    unittest.main()
