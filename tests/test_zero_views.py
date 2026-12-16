import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from PIL import Image

from gami.posters import StepError
from gami.tiktok import LitePoster, StudioPoster, TikTokPoster, ZeroViewVideo, parse_count, parse_post_time, same_video, studio_cards

NOW = datetime(2026, 11, 2, 11, 30)
W = 1768

# Chữ OCR (y, x, w, h, text) của 2 thẻ trong tab Quản lý của Studio (Fold3, 02/11/2026), đã lọc "< 1 lượt xem".
BOXES = [
    (120, 36, 220, 60, "Quản lý"),
    (340, 760, 400, 40, "Lượt xem video: < 1"),
    (480, 205, 900, 40, "Gami test Studio 0237 – kiểm tra tự động #gami"),
    (530, 205, 330, 34, "10/23 2:38 AM · Chỉ mình bạn"),
    (660, 120, 40, 34, "D0"),
    (660, 860, 40, 34, "0"),
    (660, 1620, 40, 34, "0"),
    (800, 205, 1500, 40, "Cái cây được tưới nước đều thì mới lớn. Vườn chỉ xanh khi có người chăm sóc.#lamvuon"),
    (845, 205, 1300, 40, "#câyxanhtrongnhà #trending #trongraungoaibancong #vuonnha"),
    (895, 205, 200, 34, "1/13 1:13 PM"),
    (1025, 118, 40, 34, "▷0"),
]


class ParseTest(unittest.TestCase):
    def test_counts(self):
        self.assertEqual(parse_count("0"), 0)
        self.assertEqual(parse_count("579 lượt xem"), 579)
        self.assertEqual(parse_count("1,2K"), 1200)
        self.assertEqual(parse_count("1.234"), 1234)
        self.assertIsNone(parse_count("Bóc tem"))

    def test_post_time(self):
        when, prec = parse_post_time("· 11 giờ trước", NOW)
        self.assertEqual((when, prec), (datetime(2026, 11, 2, 0, 30), 60))
        self.assertEqual(parse_post_time("10-23", NOW), (datetime(2026, 10, 23), 1440))
        self.assertEqual(parse_post_time("12-30", NOW)[0], datetime(2025, 12, 30))
        self.assertEqual(parse_post_time("2025-1-13", NOW)[0], datetime(2025, 1, 13))
        self.assertEqual(parse_post_time("Thỉnh Kinh", NOW), (None, 0))


class StudioCardsTest(unittest.TestCase):
    def test_cards(self):
        cards = studio_cards(BOXES, W, list_top=416)
        self.assertEqual(len(cards), 2)
        a, b = cards
        self.assertEqual(a["caption"], "Gami test Studio 0237 – kiểm tra tự động #gami")
        self.assertEqual(a["label"], "10/23 2:38 AM")
        self.assertTrue(a["private"])
        self.assertEqual(a["views"], 0)
        self.assertTrue(b["caption"].endswith("#vuonnha"))
        self.assertFalse(b["private"])
        self.assertEqual(b["views"], 0)
        self.assertEqual(b["when"].month, 1)
        self.assertLess(b["tap"][0], 205)

    def test_card_cut_at_top_is_skipped(self):
        cards = studio_cards(BOXES, W, list_top=820)
        self.assertEqual([c["label"] for c in cards], [])


class SameVideoTest(unittest.TestCase):
    def test_relative_time_drifts(self):
        w1, p1 = parse_post_time("11 giờ trước", NOW)
        w2, p2 = parse_post_time("12 giờ trước", datetime(2026, 11, 2, 12, 10))
        scan = ZeroViewVideo("Đúng rồi. Trời mưa to à? Chiếc ô…⁠thêm", w1, "11 giờ trước", p1)
        later = ZeroViewVideo("Đúng rồi. Trời mưa to à? Chiếc ô này trông", w2, "12 giờ trước", p2)
        self.assertTrue(same_video(scan, later))

    def test_ocr_noise_ok_other_video_not(self):
        when = datetime(2026, 10, 31, 12, 46)
        a = ZeroViewVideo("Bạn ơi, tuyệt đối đừng nghĩ rằng mình không trồng được cây.", when, "10/31 12:46 PM", 1)
        b = ZeroViewVideo("Bạn ơi, tuyệt đối đừng nghĩ răng mình không trồng được cây.", when, "10/31 12:46 PM", 1)
        c = ZeroViewVideo("Bạn ơi, tuyệt đối đừng nghĩ rằng mình không trồng được cây.",
                          datetime(2026, 11, 1, 23, 51), "11/1 11:51 PM", 1)
        self.assertTrue(same_video(a, b))
        self.assertFalse(same_video(a, c))   # cùng caption, khác giờ đăng: video khác


def _video(caption, hours_ago, views=0):
    when = datetime.now() - timedelta(hours=hours_ago) if hours_ago is not None else None
    return ZeroViewVideo(caption, when, f"{hours_ago} giờ trước", 1, views)


class ZeroViewsFlowTest(unittest.TestCase):
    """Luồng quét/ẩn với máy giả: chỉ ẩn video công khai 0 lượt xem đủ tuổi, mỗi video một lần."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.hidden: list[str] = []
        self.calls: list = []

    def tearDown(self):
        self.tmp.cleanup()

    def _poster(self, cls):
        p = object.__new__(cls)
        p.debug_dir = Path(self.tmp.name)
        p.snapshot = lambda name: Path(self.tmp.name) / f"{name}.png"
        return p

    def test_old_enough(self):
        self.assertTrue(_video("a", 30).old_enough(24))
        self.assertFalse(_video("a", 5).old_enough(24))
        self.assertFalse(_video("a", None).old_enough(24))
        self.assertFalse(_video("a", 30).old_enough(None))

    def test_tiktok_hides_old_only(self):
        p = self._poster(TikTokPoster)
        cur = {}
        vids = [_video("Mới đăng sáng nay", 3), _video("Video cũ không ai xem", 50),
                _video("Video cũ không ai xem", 50), _video("Đã có người xem", 60, views=4),
                _video("Không rõ giờ đăng", None)]

        def each():
            for v in vids:
                cur["v"] = v
                yield v
        p._each_zero_video = each
        p.make_private_in_player = lambda: (self.hidden.append(cur["v"].caption) or ("ok", Path("x.png")))
        p.zero_views(lambda v, r: self.calls.append((v.caption, r)), hide_after=24)
        self.assertEqual(self.hidden, ["Video cũ không ai xem"])
        self.assertEqual(self.calls, [("Mới đăng sáng nay", None), ("Video cũ không ai xem", ("ok", Path("x.png"))),
                                      ("Không rõ giờ đăng", None)])

    def test_rescans_grid_after_hiding(self):
        """Lưới dồn ô chậm: lượt đầu bỏ sót video xen kẽ, lượt sau gặp lại và ẩn nốt; video đã ẩn không ẩn lại."""
        p = self._poster(TikTokPoster)
        all_videos = [_video(f"Video số {n} không ai xem", 30 + n) for n in range(5)]
        cur, passes = {}, []

        def each():
            passes.append(1)
            left = [v for v in all_videos if v.caption not in self.hidden]
            for v in (left[::2] if len(passes) == 1 else left):   # lượt 1 trượt mất ô xen kẽ
                cur["v"] = v
                yield v
        p._each_zero_video = each
        p.make_private_in_player = lambda: (self.hidden.append(cur["v"].caption) or ("ok", Path("x.png")))
        p.zero_views(lambda v, r: self.calls.append(v.caption), hide_after=24)
        self.assertEqual(sorted(self.hidden), sorted(v.caption for v in all_videos))
        self.assertEqual(len(self.calls), 5)
        self.assertEqual(len(passes), 3)

    def test_scan_only_changes_nothing(self):
        p = self._poster(TikTokPoster)
        p._each_zero_video = lambda: iter([_video("Video cũ", 50)])
        p.make_private_in_player = lambda: self.fail("chỉ quét mà lại đổi quyền xem")
        p.zero_views(lambda v, r: self.calls.append(r))
        self.assertEqual(self.calls, [None])

    def test_hide_error_stops_run(self):
        p = self._poster(TikTokPoster)
        p._each_zero_video = lambda: iter([_video("Một", 50), _video("Hai khác hẳn", 70)])

        def boom():
            raise StepError("hộp thoại lạ")
        p.make_private_in_player = boom
        with self.assertRaises(StepError):
            p.zero_views(lambda v, r: self.calls.append((v.caption, str(r))), hide_after=24)
        self.assertEqual(self.calls, [("Một", "hộp thoại lạ")])

    def test_studio_rereads_list_after_each_hide(self):
        p = self._poster(StudioPoster)
        img = Image.new("RGB", (100, 300))
        card = lambda private=False: {"private": private, "top": 50, "bottom": 120, "tap": (10, 80)}
        listing = [(_video("Còn mới", 2), card()), (_video("Cũ một", 40), card()),
                   (_video("Đã riêng tư rồi", 90), card(private=True)), (_video("Cũ hai", 80), card())]
        passes = []

        def each():
            passes.append(1)
            # danh sách đã lọc "Mọi người": video vừa ẩn không còn
            for v, c in listing:
                if v.caption not in self.hidden:
                    yield ZeroViewVideo(v.caption, v.posted_at, v.posted_label, 1, 0), c, img
        p._each_zero_card = each
        p._hide_card = lambda v, c: (self.hidden.append(v.caption) or ("ok", Path("x.png")))
        p.zero_views(lambda v, r: self.calls.append((v.caption, r is not None)), hide_after=24)
        self.assertEqual(self.hidden, ["Cũ một", "Cũ hai"])
        self.assertEqual(self.calls, [("Còn mới", False), ("Cũ một", True), ("Cũ hai", True)])
        self.assertEqual(len(passes), 3)


LITE = "com.zhiliaoapp.musically.go"


def _node(bounds, text="", desc="", rid="", cls="TextView", clickable=False, kids=""):
    return (f'<node package="{LITE}" class="android.widget.{cls}" bounds="{bounds}" text="{text}" '
            f'content-desc="{desc}" resource-id="{LITE}:id/{rid}" clickable="{str(clickable).lower()}">{kids}</node>')


class _FakeLite:
    """Giả uiautomator2 cho LitePoster: cây giao diện cố định (rút từ máy Fold3, 02/11/2026)."""

    def __init__(self, nodes):
        self.xml = f'<hierarchy>{"".join(nodes)}</hierarchy>'

    def dump_hierarchy(self, compressed=False):
        return self.xml

    def window_size(self):
        return 1768, 2208

    def __call__(self, **kw):
        class El:
            def wait(self, timeout=0):
                return True

            def get_text(self):
                return "Chụp với mèo thì không có tấm nào ngồi yên hết... #MeoVaCho"
        return El()


class LiteTest(unittest.TestCase):
    def _poster(self, nodes):
        p = object.__new__(LitePoster)
        p.pkg = LITE
        p.d = _FakeLite(nodes)
        return p

    def test_player(self):
        p = self._poster([
            _node("[27,1796][226,1846]", "Mèo và Chó", rid="title", cls="Button"),
            _node("[235,1801][459,1844]", "· 2 ngày trước", rid="gkf"),
            _node("[27,1864][1588,1907]", "Chụp với mèo…", rid="desc"),
            _node("[149,2024][349,2065]", "590 lượt xem", rid="goy"),
            _node("[1374,2024][1714,2065]", "Cài đặt quyền riêng tư", rid="fqe")])
        v = p._player_video()
        self.assertEqual((v.posted_label, v.views, v.precision_min), ("2 ngày trước", 590, 1440))
        self.assertTrue(v.caption.startswith("Chụp với mèo"))

    def test_grid_items_skip_draft(self):
        tile = lambda b, kids="": _node(b, cls="FrameLayout", rid="i2p", clickable=True, kids=kids)
        p = self._poster([
            _node("[0,973][587,1755]", cls="RelativeLayout", rid="i2p", clickable=True,
                  kids=_node("[201,1379][385,1420]", "Bản nháp: 2")),
            tile("[590,973][1177,1755]", _node("[640,1712][696,1748]", "0")),
            tile("[1180,973][1768,1755]", _node("[1230,1712][1283,1748]", "1,6\xa0N"))])
        self.assertEqual(p.grid_items(), [(883, 1364, "0"), (1474, 1364, "1,6 N")])

    def test_private_option_by_ocr(self):
        p = self._poster([_node("[1678,1291][1732,1345]", desc="ON,undefined", cls="View"),
                          _node("[1678,1414][1732,1468]", desc="OFF,undefined", cls="View"),
                          _node("[1678,1585][1732,1639]", desc="OFF,undefined", cls="View")])
        p.ocr_screen = lambda: [(1306, 35, 173, 38, "Mọi người"), (1427, 35, 125, 42, "Bạn bè"),
                                (1593, 34, 136, 44, "Chỉ bạn"), (1732, 35, 346, 48, "Cho phép bình luận")]
        self.assertEqual(p._private_option(), ((1705, 1612), False))


if __name__ == "__main__":
    unittest.main()
