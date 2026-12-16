import unittest

from gami.tiktok import caption_matches

# Caption và chữ hiện ở ô đầu tab Bài đăng (câu tự đặt, đúng dạng trên máy):
# TikTok cắt caption dài thành "…" + U+2060 (word joiner) + "thêm".
CAPTION_47 = ("Đúng rồi. Trời mưa to à? Chiếc ô này trông xinh xắn thật đấy. Hôm qua mình còn định mua chiếc màu "
              "xanh dương. Đó là chuyện")
SHOWN_47 = "Đúng rồi. Trời mưa to à? Chiếc ô này trông xinh xắn thật đấy. Hôm q…⁠thêm"
SHOWN_48 = "Lại quên mang áo mưa nữa à? Chỉ có một chiếc này thôi. Gió mà to t…⁠thêm"


class CaptionMatchTest(unittest.TestCase):
    def test_truncated_with_word_joiner(self):
        self.assertTrue(caption_matches(SHOWN_47, CAPTION_47))

    def test_other_post_does_not_match(self):
        self.assertFalse(caption_matches(SHOWN_48, CAPTION_47))

    def test_old_forms_still_match(self):
        self.assertTrue(caption_matches("Đúng rồi. Trời mưa to à? Chiếc ô… thêm", CAPTION_47))
        self.assertTrue(caption_matches("Đúng rồi. Trời mưa to à? Chiếc ô...more", CAPTION_47))
        self.assertTrue(caption_matches(CAPTION_47, CAPTION_47))

    def test_nfd_on_screen(self):
        import unicodedata
        self.assertTrue(caption_matches(unicodedata.normalize("NFD", SHOWN_47), CAPTION_47))

    def test_too_short_prefix_rejected(self):
        self.assertFalse(caption_matches("Đúng…⁠thêm", CAPTION_47))

    def test_lite_drops_newline_before_tags(self):
        # Caption đã cắt cho Lite, ô video trên hồ sơ Lite bỏ hẳn "\n\n" trước hashtag
        self.assertTrue(caption_matches(SHOWN_245, CAPTION_245))
        self.assertTrue(caption_matches(SHOWN_245 + "⁠thêm", CAPTION_245))
        self.assertTrue(caption_matches(CAPTION_245.replace("\n\n", ""), CAPTION_245))

    def test_whitespace_insensitive_still_rejects_other_post(self):
        self.assertFalse(caption_matches("Mình vừa tìm ra một cách sắp xếp khác.#kenhdemo #c…", CAPTION_245))
        self.assertFalse(caption_matches(SHOWN_245, CAPTION_47))


CAPTION_245 = ("Mình vừa tìm ra một cách sắp xếp bàn làm việc để dọn dẹp rất nhanh.\n\n"
               "#kenhdemo #cuocsong #meohaymoingay")
SHOWN_245 = "Mình vừa tìm ra một cách sắp xếp bàn làm việc để dọn dẹp rất nhanh.#kenhdemo #c…"


if __name__ == "__main__":
    unittest.main()
