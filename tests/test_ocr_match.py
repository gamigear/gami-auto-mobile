"""So chữ OCR chịu lỗi đọc dấu. Mẫu lấy từ ảnh chụp thật của Gami OCR trên macOS dưới 14 (macOS 13 Ventura: Vision
không có tiếng Việt nên dấu đọc lung tung, "ư" thành "v"/"U", chữ có dấu thành chữ Kirin)."""

import unittest

from gami.ios import IOSTikTokPoster
from gami.tiktok import T, ocr_caption_matches, ocr_fold, ocr_has, ocr_same, ocr_starts


class VenturaMisreads(unittest.TestCase):
    def test_lost_diacritics(self):
        self.assertTrue(ocr_same("Tao bài däng mói", "Tạo bài đăng mới"))
        self.assertTrue(ocr_same("Dāng nhâp bāng so diên thoai", "Đăng nhập bằng số điện thoại"))
        self.assertTrue(ocr_same("Chia sê lên TikTok", T["share_sheet"][0]))
        self.assertTrue(ocr_same("Không tim thây két quà", T["no_results"][0]))
        self.assertTrue(ocr_same("Tv chói", "Từ chối"))

    def test_u_horn_read_as_v_or_capital_u(self):
        self.assertTrue(ocr_has("Lvot xem video: < 1 X", "Lượt xem video"))
        self.assertTrue(ocr_has("LUdt xem video v", "Lượt xem video"))
        self.assertTrue(ocr_has("Ty dông chia sê voi:", "Tự động chia sẻ"))

    def test_cyrillic_lookalikes_even_with_marks(self):
        self.assertEqual(ocr_fold("Tiёp"), ocr_fold("Tiếp"))
        self.assertTrue(ocr_same("Тiếр", "Tiếp"))
        self.assertTrue(ocr_same("Gán nhãn do Al tao", "Gắn nhãn do AI tạo"))

    def test_icon_junk_before_label(self):
        self.assertTrue(any(ocr_same("2 Chi minh ban", s) for s in T["vis_private_row"]))
        self.assertTrue(any(ocr_has("7:05 PM • 2 Chi minh ban", s) for s in T["private_suffix"]))

    def test_youtube_rows(self):
        self.assertTrue(ocr_starts("Khong, dây không phai nôi dung dành cho tré em", "Không, đây không phải"))
        self.assertTrue(ocr_same("Riêng tv", "Riêng tư"))

    def test_studio_caption(self):
        caption = "Mèo Mun và Cún Bông: cá vàng bị lạc đường nên tìm rùa biển giúp về nhà #ai #meovui"
        self.assertTrue(ocr_caption_matches(
            "Mèo Mun và Cún Bông: cá vàng bi lac dvöng nên tim rùa bièn giúp vê nhà", caption))
        self.assertFalse(ocr_caption_matches(
            "Mèo Mun và Cún Bông: môt quà dua hãu däng gây ra cà môt trân hôn loan", caption))


class NoFalseMatches(unittest.TestCase):
    def test_similar_labels_stay_apart(self):
        self.assertFalse(ocr_same("Không công khai", "Công khai"))
        self.assertFalse(ocr_same("Chỉ mình bạn", "Chỉ bạn"))
        self.assertFalse(ocr_same("Following", "Follower"))
        self.assertFalse(ocr_has("Following", "Follower"))
        self.assertFalse(ocr_same("Công khai", "Riêng tư"))

    def test_real_screens_that_once_matched_wrongly(self):
        # Tỉ lệ giống nhau (difflib) từng cho các cặp này khớp; chỉ cho THAY chữ thì không.
        self.assertFalse(ocr_has("• Ai cûng có thê xem bäi däng này", "Chỉ bạn có thể xem bài đăng này"))
        self.assertFalse(ocr_has("Ai có thê xem video này", "Videos"))
        self.assertFalse(ocr_has("Nhüng follower ma ban follow lai", "Đã follow"))
        self.assertFalse(ocr_has("Hà Nôi Banbè Däfollow Dêxuät", "Follower"))
        self.assertTrue(ocr_has("Hà Nôi Banbè Däfollow Dêxuät", "Đã follow"))

    def test_short_labels_must_match_exactly(self):
        self.assertTrue(ocr_same("Xong", "Xong"))
        self.assertFalse(ocr_same("Xonq", "Xong"))
        self.assertFalse(ocr_same("Video", "Vide0"))
        self.assertFalse(ocr_has("Tiền", "Tiếp"))

    def test_empty(self):
        self.assertFalse(ocr_same("", "Xong"))
        self.assertFalse(ocr_has("Xong", ""))
        self.assertFalse(ocr_starts("•", "Không, đây không phải"))


class IOSScreens(unittest.TestCase):
    def test_find_text_tolerates_misreads(self):
        boxes = [(100, 10, 300, 40, "LUdt xem video v"), (300, 10, 200, 40, "Tiёp")]
        self.assertEqual(IOSTikTokPoster.find_text(None, ["Tiếp"], boxes=boxes), boxes[1])
        self.assertEqual(IOSTikTokPoster.find_text(None, ["Lượt xem"], boxes=boxes), boxes[0])
        self.assertIsNone(IOSTikTokPoster.find_text(None, ["Hủy bỏ"], boxes=boxes))

    def test_deny_alert_without_vietnamese_ocr(self):
        tapped = []

        class Fake:
            def tap_box(self, b):
                tapped.append(b)

        boxes = [(200, 20, 600, 40, "\"TikTok\" muôn truy câp Anh"), (500, 300, 120, 40, "Tv chói"),
                 (500, 40, 80, 40, "OK")]
        self.assertTrue(IOSTikTokPoster.deny_alerts(Fake(), boxes))
        self.assertEqual(tapped, [boxes[1]])
        self.assertFalse(IOSTikTokPoster.deny_alerts(Fake(), [(10, 10, 100, 40, "Tiёp")]))


if __name__ == "__main__":
    unittest.main()
