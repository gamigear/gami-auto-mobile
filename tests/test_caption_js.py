"""Bản JS của shorten_caption (gami/app/static/caption.js, giao diện xem trước mô tả TikTok Lite sẽ đăng) phải cắt
y như bản Python mà LitePoster dùng lúc đăng. Chạy caption.js bằng node; máy không có node thì bỏ qua.

Chạy: .venv/bin/python -m unittest discover -s tests -t . -v
"""

import json
import random
import shutil
import subprocess
import time
import unittest
from pathlib import Path

from gami.tiktok import TAIL_TAGS, caption_len, shorten_caption

CAPTION_JS = Path(__file__).resolve().parent.parent / "gami" / "app" / "static" / "caption.js"
NODE = shutil.which("node")
RUNNER = """
const vm = require("vm"), fs = require("fs");
vm.runInThisContext(fs.readFileSync(process.argv[1], "utf8"));
const cases = JSON.parse(fs.readFileSync(0, "utf8"));
process.stdout.write(JSON.stringify(cases.map(([c, n]) => [shortenCaption(c, n), c.length])));
"""

BODY = ("Này. Hôm nay trời đẹp, mình ra vườn chơi nhé? Vâng. Đợi cháu lấy cái mũ đã. Nhanh lên nào! Nắng sắp gắt rồi. "
        "Ô kìa! Mèo Mun! Đừng giẫm lên luống rau. Không sao đâu, đất còn mềm lắm. Mình trồng thêm cây gì bây giờ "
        "nhỉ? Cà chua! Dưa leo! Cà chua! Trồng cả hai luôn! Mèo Mun! Đừng đào. Mau ra đây nào! ")
FIXED = [
    BODY + "\n\n#meo&cho #trending #giadinhvuive",
    BODY + " #a #b",
    "Không dấu câu nào cả mà dài lắm lắm " * 6 + "\n\n#tag1 #tag2",
    "Câu ngắn #a #b",
    "  Câu ngắn có khoảng trắng hai đầu \n",
    "😀" * 100 + " #emoji",                                        # emoji ngoài BMP: 2 đơn vị UTF-16
    "Chữ😀xen😀emoji " * 20 + "\n\n#x",
    "中文句子。很长很长！" * 20 + " #抖音",                            # dấu câu CJK
    "x" * 300,                                                     # không có khoảng trắng nào
    "Lời ngắn. " + " ".join(f"#tag{i:02d}dai" for i in range(30)),  # hashtag chiếm hết chỗ: bỏ bớt từ cuối
    "#a#b#c#d#e#f#g#h#i#j#k#l#m#n#o#p#q#r#s#t#u#v#w#x#y#z#a#b#c#d xong " * 3,
    "Dòng một\nDòng hai dài " * 15 + "\n#cuoi",
    "Có\xa0khoảng\xa0trắng\xa0không ngắt " * 10 + "\xa0#nbsp",      # NBSP: khoảng trắng ở cả hai bên
    "Ký tự lạ\x1cnhư\x85khoảng trắng của Python\ufeffcòn JS thì khác. " * 5 + "#ws",
    "Câu hỏi?Không cách. Câu sau!\n\n" * 8 + "#a",
    "Từ cuối dính dấu, ; : - – — " * 10 + "#d",
    "Kết bằng hashtag dính chữ#tag " * 10,
]


def random_caption(rng: random.Random) -> str:
    words = ["Mèo", "Chó", "ơi", "đi", "chơi", "không", "😀", "#tag", "#meo&cho", "中文", "x" * 12, "#", "a#b"]
    seps = [" ", " ", " ", "\n", "\n\n", ". ", "! ", "? ", "… ", ", ", "。", "\xa0", "\t"]
    out = "".join(rng.choice(words) + rng.choice(seps) for _ in range(rng.randint(1, 90)))
    if rng.random() < 0.7:
        out += rng.choice(["\n\n", " ", "\n"]) + " ".join(rng.sample(["#a", "#kenhmeo", "#longtieng", "#giadinh"],
                                                                    rng.randint(1, 4)))
    return out


@unittest.skipUnless(NODE, "không có node")
class CaptionJsParityTest(unittest.TestCase):
    def run_js(self, cases: list[tuple[str, int]]) -> list:
        out = subprocess.run([NODE, "-e", RUNNER, str(CAPTION_JS)], input=json.dumps(cases), capture_output=True,
                             text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_same_cut_as_python(self):
        rng = random.Random(20261107)
        cases = [(c, n) for c in FIXED for n in (150, 80, 30)]
        cases += [(random_caption(rng), rng.choice((150, 150, 100, 60))) for _ in range(1500)]
        for (caption, limit), (js, js_len) in zip(cases, self.run_js(cases)):
            with self.subTest(caption=caption[:60], limit=limit):
                self.assertEqual(js_len, caption_len(caption))      # String.length = caption_len (UTF-16)
                self.assertEqual(js, shorten_caption(caption, limit))

    def test_cut_fits_limit(self):
        for caption in FIXED:
            self.assertLessEqual(caption_len(shorten_caption(caption, 150)), 150, caption[:40])


class TailTagsTest(unittest.TestCase):
    def test_glued_hashtags_do_not_backtrack_forever(self):
        """Mẫu cũ (?:\\s*#\\S+)+\\s*$ mất ~0,5 s với 22 hashtag dính liền, gấp đôi mỗi hashtag thêm."""
        text = "#a" * 40 + " xong"
        t = time.monotonic()
        self.assertEqual(TAIL_TAGS.search(text), None)
        shorten_caption(("Lời dài lắm. " * 20) + text, 150)
        self.assertLess(time.monotonic() - t, 0.5)

    def test_tail_block(self):
        m = TAIL_TAGS.search("Lời. #a  #b\n#c ")
        self.assertEqual(m.group(0).split(), ["#a", "#b", "#c"])
        self.assertEqual(TAIL_TAGS.search("Lời chữ#tag").group(0), "#tag")
        self.assertIsNone(TAIL_TAGS.search("Lời #a cuối"))


if __name__ == "__main__":
    unittest.main()
