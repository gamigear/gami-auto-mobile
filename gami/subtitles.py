"""Gắn phụ đề tiếng Việt (vietsub) vào video bài "Từ link" bằng ffmpeg + libass — TUỲ CHỌN THEO VIỆC, MẶC ĐỊNH TẮT.

Quyết định 25/10/2026 vẫn giữ: Krillin không burn phụ đề (embed_subtitles: false), người dùng làm vietsub trong CapCut
từ phu_de_tieng_viet.srt. Module này chỉ chạy khi việc bật options.subs (gami/app/krillin_jobs.py); video / bài đã có
không đổi.

- SRT của Krillin → ASS. Font chọn được (gami/subfonts.py: font OFL có sẵn trong gami/fonts + font người dùng tải lên),
  mặc định Be Vietnam Pro ExtraBold; libass chỉ nạp đúng file font đã chọn (fontsdir tạm), không cần cài vào máy.
  Cỡ chữ theo chiều cao chữ hoa nên font nào cũng to như nhau (SIZES: Nhỏ / Vừa / Lớn / Rất lớn). Câu dài chia thành
  đoạn ≤ 2 dòng theo bề rộng chữ thật (đo bằng Pillow ở đúng cỡ libass vẽ), thời gian chia theo số ký tự. Mỗi dòng là
  một sự kiện ASS riêng để khoảng cách dòng đều nhau ở mọi font; kiểu hộp vẽ hộp nền riêng (_box_event).
  Ảnh mẫu cho form chọn font: sample().
- Vị trí tránh giao diện TikTok trên khung 1080×1920: chừa lề trái/phải (cột nút bên phải), không xuống dưới vùng
  caption + tên kênh + thanh nhạc (SAFE_BOTTOM). Video ngang trong khung "Nền mờ": phụ đề nằm ngay dưới mép video,
  trên nền mờ, không che hình.
- Kiểu (STYLES): classic = chữ trắng viền đen; box = chữ trắng trên nền đen mờ; karaoke = chữ tô vàng dần theo từng từ
  (\\kf, thời gian mỗi từ ước theo độ dài vì Krillin chỉ có mốc theo câu). Màu chữ / viền (hộp) / tô đổi được
  (COLORS, mặc định như trên); kiểu chữ (CASES) giữ nguyên, IN HOA hoặc chữ thường — đổi trước khi chia dòng.
- Sub Trung đã burn sẵn: luôn dò vị trí bằng OCR Vision của macOS (tools/ocr, zh-Hans) ở giữa vài câu thoại (~3–5 s).
  Mặc định chỉ đặt vietsub tránh ra (lên trên dải đó); chọn "che" (cover) thì làm mờ + tối dải đó trong lúc có thoại và
  đặt vietsub lên đúng dải.
- ffmpeg Homebrew bản thường không có libass: dùng ffmpeg-full (keg-only, /opt/homebrew/opt/ffmpeg-full) hoặc đặt
  GAMI_FFMPEG_SUBS. Không có thì báo lỗi rõ ràng, không bao giờ âm thầm bỏ phụ đề.
"""

from __future__ import annotations

import functools
import logging
import math
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import subfonts
from .reframe import H, W, ReframeError, probe
from .subfonts import FontInfo

log = logging.getLogger("gami.subtitles")

BASE_SIZE = 64              # cỡ 100%: Be Vietnam Pro ExtraBold cỡ ASS 64 (≈ 31 px chữ hoa trên khung 1920, ~21 ký tự /
                            # dòng); font khác lấy cùng chiều cao chữ hoa
SIZES = {85: "Nhỏ", 100: "Vừa", 120: "Lớn", 140: "Rất lớn"}     # % so với BASE_SIZE
DEFAULT_SIZE = 100
SIZE_RANGE = (60, 180)
PITCH_CAPS = 2.06           # khoảng cách hai chân chữ = 2,06 × chiều cao chữ hoa (font có dấu cao / đuôi dài thì giãn thêm)
TOP_CAPS = 1.70             # từ đỉnh khối chữ tới chân chữ dòng đầu (dấu chồng hai tầng Ấ, Ỗ)
BOTTOM_CAPS = 0.36          # dưới chân chữ dòng cuối (g, y, p)
LINE_CAPS = 17.7            # dòng dài tối đa = 17,7 × chiều cao chữ hoa (~21 ký tự Be Vietnam Pro), không quá khung trừ lề
BOX_PAD = (0.45, 0.25)      # kiểu Hộp đen: lề trong hộp ngang / dọc, theo chiều cao chữ hoa (cỡ 100%: 14 / 8 px)
LINE_GAP = 1.22             # khối chữ khi tính chỗ đặt / né sub Trung: nới thêm 22% cho chắc
MAX_LINES = 2
SIDE = 120                  # lề trái/phải (px): cột nút thích / bình luận / chia sẻ bên phải ~120 px
SAFE_BOTTOM = 470           # px tính từ đáy: caption, tên kênh, thanh nhạc của TikTok (chỗ đặt mặc định)
HARD_BOTTOM = 380           # px tính từ đáy: giới hạn cứng — phụ đề (kể cả khi đè dải sub Trung / nằm dưới video) không thấp hơn
SAFE_TOP = 260              # px tính từ đỉnh: thanh "Đang theo dõi / Dành cho bạn"
GAP_BELOW_VIDEO = 36        # khung Nền mờ: phụ đề cách mép dưới video
MIN_PIECE_SEC = 0.5         # đoạn chia ra không ngắn hơn (trừ khi cả câu đã ngắn hơn)
COVER_PAD_SEC = 0.25        # dải che sub Trung bật sớm / tắt muộn hơn câu thoại chút ít

STYLES = {"classic": "Chữ trắng viền đen", "box": "Nền đen mờ", "karaoke": "Tô vàng theo từ"}
DEFAULT_STYLE = "classic"
CASES = {"": "Như bản dịch", "upper": "IN HOA", "lower": "chữ thường"}     # kiểu chữ: giữ nguyên / in hoa / thường
DEFAULT_CASE = ""
# màu "#RRGGBB": text = chữ (Karaoke: chữ chưa tô), edge = viền chữ (kiểu Hộp đen: màu hộp nền, vẫn mờ 35%),
# fill = màu tô của Karaoke. Mặc định như trước khi chọn được màu: chữ trắng, viền / hộp đen, tô vàng.
COLORS = {"text": "#FFFFFF", "edge": "#000000", "fill": "#FFE600"}
_HEX_RE = re.compile(r"#?([0-9a-fA-F]{6}|[0-9a-fA-F]{3})")

_FFMPEG_CANDIDATES = ("/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg", "/usr/local/opt/ffmpeg-full/bin/ffmpeg")
_CJK_RE = re.compile(r"[㐀-鿿豈-﫿]")
_TIME_RE = re.compile(r"(\d+):(\d{1,2}):(\d{1,2})[,.](\d{1,3})\s*-->\s*(\d+):(\d{1,2}):(\d{1,2})[,.](\d{1,3})")
_NOTE_RE = re.compile(r"[(\[（【][^()\[\]（）【】]*[)\]）】][.!?…]*")


def is_note(text: str) -> bool:
    """Câu chỉ gồm một ghi chú trong ngoặc, không phải lời thoại: AI dịch của Krillin tự thêm "(Không nghe rõ)" cho
    đoạn whisper nghe ra rác. Ngoặc giải thích nằm trong câu ("vội vàng (cứ từ từ)") vẫn là lời thoại."""
    return bool(_NOTE_RE.fullmatch(text.strip()))


class SubtitleError(ReframeError):
    """Lỗi gắn phụ đề — cùng nhánh xử lý với lỗi chuyển khung (việc tự thử lại tối đa 3 lần rồi báo lỗi)."""


def color(value: str | None, default: str) -> str:
    """"#abc" / "abc" / "#aabbcc" → "#AABBCC"; rỗng → default; sai → SubtitleError."""
    if not value:
        return default
    m = _HEX_RE.fullmatch(str(value).strip())
    if not m:
        raise SubtitleError(f"Màu không hợp lệ: {value}")
    h = m.group(1).upper()
    return "#" + (h if len(h) == 6 else "".join(c * 2 for c in h))


def palette(given: dict | None = None) -> dict:
    """Màu người dùng chọn (thiếu / rỗng = mặc định) → đủ 3 màu {text, edge, fill}. Màu sai → SubtitleError."""
    given = given or {}
    return {k: color(given.get(k), v) for k, v in COLORS.items()}


def apply_case(text: str, case: str = DEFAULT_CASE) -> str:
    """Đổi kiểu chữ trước khi chia dòng (chữ in hoa rộng hơn). Python đổi đúng cả chữ có dấu: ữ → Ữ, đ → Đ."""
    return text.upper() if case == "upper" else text.lower() if case == "lower" else text


@dataclass(frozen=True)
class Cue:
    start: float
    end: float
    text: str


# ---------------------------------------------------------------- SRT
def _sec(h: str, m: str, s: str, ms: str) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000


def parse_srt(text: str) -> list[Cue]:
    """SRT → các câu (bỏ thẻ <i>/{\\an8}, gộp nhiều dòng thành một, bỏ câu rỗng / mốc hỏng / chỉ là ghi chú trong ngoặc
    như "(Không nghe rõ)"), xếp theo thời gian."""
    cues = []
    for block in re.split(r"\n\s*\n", (text or "").replace("\r", "").lstrip("﻿").strip()):
        rows = block.splitlines()
        at = next((i for i, r in enumerate(rows) if _TIME_RE.search(r)), None)
        if at is None:
            continue
        m = _TIME_RE.search(rows[at])
        start, end = _sec(*m.groups()[:4]), _sec(*m.groups()[4:])
        body = " ".join(r.strip() for r in rows[at + 1:] if r.strip())
        body = re.sub(r"\s+", " ", re.sub(r"<[^>]+>|\{[^}]*\}", "", body)).strip()
        if body and end > start and not is_note(body):
            cues.append(Cue(start, end, body))
    return sorted(cues, key=lambda c: c.start)


# ---------------------------------------------------------------- font, cỡ chữ
@dataclass(frozen=True)
class Look:
    """Font + cỡ chữ đã quy ra px trên khung ra (mọi số đo theo px của video)."""
    font: FontInfo
    name: str               # tên font ghi vào dòng Style của ASS
    size: float             # cỡ chữ ASS (libass: chiều cao dòng winAscent + winDescent)
    em: float               # cỡ em thật libass vẽ (= cỡ Pillow để đo bề rộng)
    cap: float              # chiều cao chữ hoa
    pitch: float            # khoảng cách hai chân chữ liền nhau
    top: float              # từ đỉnh khối chữ tới chân chữ dòng đầu
    bottom: float           # dưới chân chữ dòng cuối
    descent: float          # hộp dòng libass thò dưới chân chữ (đặt \an2 theo chân chữ)
    width: float            # dòng dài tối đa (chữ, chưa tính lề hộp)
    pad: float = 0          # kiểu Hộp đen: lề trong hộp hai bên chữ (top / bottom đã gồm lề trên / dưới)

    def block(self, lines: int) -> float:
        """Chiều cao khối chữ `lines` dòng."""
        return self.top + self.bottom + (max(1, lines) - 1) * self.pitch


def _scale(out_w: int, out_h: int) -> float:
    return min(out_w / W, out_h / H) if out_h >= out_w else out_h / W     # video ngang (Giữ nguyên): theo chiều cao


@functools.lru_cache(maxsize=1)
def _base_cap() -> float:
    """Chiều cao chữ hoa (px, khung 1920) ở cỡ 100% = Be Vietnam Pro ExtraBold cỡ ASS BASE_SIZE."""
    try:
        d = subfonts.default_font()
        return BASE_SIZE * d.upm / d.line * d.cap
    except (subfonts.FontError, OSError):
        return 31.0


def make_look(font: FontInfo | None = None, size: int = DEFAULT_SIZE, out_w: int = W, out_h: int = H,
              style: str = DEFAULT_STYLE, name: str | None = None) -> Look:
    f = font or subfonts.default_font()
    k = _scale(out_w, out_h)
    cap = _base_cap() * k * size / 100
    em = cap / f.cap
    ass = em * f.line / f.upm
    descent = ass * f.descent / f.line
    width = min(out_w - 2 * SIDE * (out_w / W if out_h >= out_w else k), LINE_CAPS * cap)
    top, bottom = max(TOP_CAPS * cap, f.top * em), max(BOTTOM_CAPS * cap, f.bottom * em)
    pad = (BOX_PAD[0] * cap, BOX_PAD[1] * cap) if style == "box" else (0, 0)
    return Look(f, name or f.names[0], ass, em, cap, pitch=max(PITCH_CAPS * cap, (f.top + f.bottom) * em),
                top=top + pad[1], bottom=bottom + pad[1], descent=descent, width=width, pad=pad[0])


# ---------------------------------------------------------------- chia dòng / chia đoạn
@functools.lru_cache(maxsize=32)
def _pil(path: str, em: float):
    try:
        from PIL import ImageFont
        return ImageFont.truetype(path, em)
    except Exception:       # thiếu Pillow / font hỏng: ước theo số ký tự
        return None


def text_width(text: str, look: Look | None = None) -> float:
    look = look or make_look()
    f = _pil(str(look.font.path), round(look.em * 4) / 4)
    return f.getlength(text) if f is not None else len(text) * look.em * 0.5


def _greedy(words: list[str], width: float, look: Look) -> list[str]:
    lines, cur = [], ""
    for w in words:
        cand = f"{cur} {w}".strip()
        if cur and text_width(cand, look) > width:
            lines.append(cur)
            cur = w
        else:
            cur = cand
    return lines + [cur] if cur else lines


def wrap(text: str, width: float | None = None, look: Look | None = None) -> list[str]:
    """Xuống dòng theo bề rộng px (mặc định look.width). Đủ 2 dòng thì cân lại cho hai dòng gần bằng nhau (dòng trên
    không ngắn hơn hẳn), ưu tiên ngắt sau dấu câu."""
    look = look or make_look()
    width = width or look.width
    words = text.split()
    lines = _greedy(words, width, look)
    if len(lines) != 2:
        return lines
    best, best_score = lines, None
    for i in range(1, len(words)):
        a, b = " ".join(words[:i]), " ".join(words[i:])
        wa, wb = text_width(a, look), text_width(b, look)
        if max(wa, wb) > width:
            continue
        score = max(wa, wb) - (0.5 * look.cap if a[-1] in ",.;:!?…" else 0)
        if best_score is None or score < best_score:
            best, best_score = [a, b], score
    return best


def _split_points(words: list[str]) -> list[int]:
    """Chỉ số i (ngắt giữa words[i-1] và words[i]) sau dấu câu — nơi ngắt đoạn tự nhiên."""
    return [i for i in range(1, len(words)) if words[i - 1][-1] in ",.;:!?…"]


def chunk_text(text: str, width: float | None = None, look: Look | None = None,
               max_lines: int = MAX_LINES) -> list[list[str]]:
    """Câu → các đoạn, mỗi đoạn ≤ max_lines dòng (đã xuống dòng). Câu dài chia ở dấu câu gần điểm chia đều nhất,
    không có thì ở khoảng trắng."""
    look = look or make_look()
    words = text.split()
    lines = wrap(text, width, look)
    if len(lines) <= max_lines or len(words) < 2:
        return [lines]
    n = math.ceil(len(lines) / max_lines)
    target = len(text) / n
    pos, acc = [], 0
    for i, w in enumerate(words[:-1], 1):
        acc += len(w) + 1
        pos.append((i, acc))
    punct = set(_split_points(words))
    # điểm chia đầu tiên: gần target nhất, dấu câu được cộng điểm (trong khoảng ±35% target)
    i = min(pos, key=lambda p: abs(p[1] - target) - (0.35 * target if p[0] in punct else 0))[0]
    return (chunk_text(" ".join(words[:i]), width, look, max_lines)
            + chunk_text(" ".join(words[i:]), width, look, max_lines))


def split_cue(cue: Cue, width: float | None = None, look: Look | None = None) -> list[tuple[Cue, list[str]]]:
    """Câu → [(đoạn, các dòng)], thời gian chia theo số ký tự (không tính khoảng trắng) của từng đoạn."""
    parts = chunk_text(cue.text, width, look)
    if len(parts) == 1:
        return [(cue, parts[0])]
    weights = [max(1, len("".join(p).replace(" ", ""))) for p in parts]
    dur, total = cue.end - cue.start, sum(weights)
    if dur / len(parts) < MIN_PIECE_SEC:      # câu quá ngắn để chia: giữ 1 đoạn, chấp nhận 3+ dòng
        return [(cue, [line for p in parts for line in p])]
    out, t = [], cue.start
    for k, (p, wgt) in enumerate(zip(parts, weights)):
        end = cue.end if k == len(parts) - 1 else round(t + dur * wgt / total, 3)
        out.append((Cue(t, end, " ".join(p)), p))
        t = end
    return out


# ---------------------------------------------------------------- bố cục
def video_rect(src_w: int, src_h: int, out_w: int, out_h: int, frame_filter: str | None) -> tuple[int, int, int, int]:
    """(x, y, w, h) của hình video gốc trong khung ra, theo bộ lọc chuyển khung (gami/reframe.py)."""
    if frame_filter == "blur":                    # rộng = khung, cao theo tỷ lệ, giữa khung
        fh = min(out_h, round(out_w * src_h / src_w / 2) * 2)
        return 0, (out_h - fh) // 2, out_w, fh
    if frame_filter == "vertical":                # vừa khung, viền đen nếu lệch tỷ lệ
        if src_w / src_h > out_w / out_h:
            fh = round(out_w * src_h / src_w)
            return 0, (out_h - fh) // 2, out_w, fh
        fw = round(out_h * src_w / src_h)
        return (out_w - fw) // 2, 0, fw, out_h
    return 0, 0, out_w, out_h                     # crop / copy / keep: hình kín khung


def placement(out_w: int, out_h: int, rect: tuple[int, int, int, int], band: tuple[int, int, int, int] | None = None,
              block: float | None = None, cover: bool = False) -> dict:
    """Chỗ đặt phụ đề → {an, x, y}: an = căn ASS (8 = mép trên, 2 = mép dưới, 5 = giữa), (x, y) = điểm neo.
    band = dải sub Trung có sẵn trong video (locate_burned) hoặc None.
    - cover (dải đã làm mờ): đè vietsub lên đúng dải đó, nếu dải không quá thấp;
    - mặc định: ngay dưới video (khung Nền mờ, đủ chỗ), không thì sát vùng an toàn phía dưới;
    - không che mà chỗ mặc định đè lên sub Trung: dời vietsub lên ngay trên dải sub Trung.
    block = chiều cao khối chữ lớn nhất (mặc định: MAX_LINES dòng cỡ 100% font mặc định, nới LINE_GAP)."""
    k = out_h / H
    floor = out_h - SAFE_BOTTOM * k               # chỗ đặt mặc định: mép dưới phụ đề
    if block is None:
        block = make_look(out_w=out_w, out_h=out_h).block(MAX_LINES) * LINE_GAP
    cx = out_w // 2
    if band and cover:
        mid = band[1] + band[3] // 2
        if SAFE_TOP * k + block / 2 <= mid <= out_h - HARD_BOTTOM * k - block / 2:
            return {"an": 5, "x": cx, "y": mid}
    _, ry, _, rh = rect
    below = ry + rh + GAP_BELOW_VIDEO * k
    if ry + rh < out_h * 0.9 and below + block <= out_h - HARD_BOTTOM * k:
        pos, top, bottom = {"an": 8, "x": cx, "y": round(below)}, below, below + block
    else:
        pos, top, bottom = {"an": 2, "x": cx, "y": round(floor)}, floor - block, floor
    if band and not cover and top < band[1] + band[3] and band[1] < bottom:
        above = band[1] - GAP_BELOW_VIDEO * k / 2
        if above - block >= SAFE_TOP * k:
            return {"an": 2, "x": cx, "y": round(above)}
    return pos


# ---------------------------------------------------------------- ASS
def _ass_time(t: float) -> str:
    cs = max(0, round(t * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _esc(text: str) -> str:
    """Chữ thường trong ASS: \\ và {} là ký tự lệnh."""
    return text.replace("\\", "/").replace("{", "(").replace("}", ")")


def _karaoke(lines: list[str], dur: float) -> list[str]:
    """Từng dòng: {\\kf N}từ … — thời gian mỗi từ theo độ dài (ký tự + 1), tổng cả đoạn = thời lượng (centi-giây).
    Dòng sau mở đầu bằng {\\k M} rỗng (M = thời gian các dòng trước) vì mỗi dòng là một sự kiện ASS riêng."""
    words = [(li, w) for li, line in enumerate(lines) for w in line.split()]
    total_cs = max(len(words), round(dur * 100))
    weights = [len(w) + 1 for _, w in words]
    out: list[list[str]] = [[] for _ in lines]
    starts = [0] * len(lines)
    used = 0
    for k, ((li, w), wgt) in enumerate(zip(words, weights)):
        cs = total_cs - used if k == len(words) - 1 else max(1, round(total_cs * wgt / sum(weights)))
        if not out[li]:
            starts[li] = used
        used += cs
        out[li].append(f"{{\\kf{cs}}}{_esc(w)}")
    return [(f"{{\\k{starts[i]}}}" if starts[i] else "") + " ".join(ws) for i, ws in enumerate(out)]


BOX_ALPHA = "5A"            # hộp nền mờ (AA = 5A: trong suốt 35%)
SHADOW = "&H80000000"       # bóng đen mờ dưới chữ (kiểu Viền / Karaoke), giữ nguyên dù viền màu gì


def ass_colour(hex_colour: str, alpha: str = "00") -> str:
    """"#RRGGBB" → màu ASS &HAABBGGRR (AA = độ trong suốt, 00 = đặc)."""
    h = color(hex_colour, "#FFFFFF")[1:]
    return f"&H{alpha}{h[4:6]}{h[2:4]}{h[0:2]}"


def _style_line(style: str, look: Look, colors: dict | None = None) -> str:
    # Viền / bóng theo chiều cao chữ hoa (cỡ 100%: 6 / 2 px)
    pal = palette(colors)
    text, edge, fill = ass_colour(pal["text"]), ass_colour(pal["edge"]), ass_colour(pal["fill"])
    u = look.cap / _base_cap()
    outline, shadow = max(1, round(6 * u)), max(1, round(2 * u))
    head = f"Style: Sub,{look.name},{look.size:.2f}"
    if style == "box":       # chữ không viền; hộp nền là hình vẽ riêng (style Box, xem _box_event)
        box = ass_colour(pal["edge"], BOX_ALPHA)
        return (f"{head},{text},{text},{edge},{edge},0,0,0,0,100,100,0,0,1,0,0,2,0,0,0,1\n"
                f"Style: Box,{look.name},{look.size:.2f},{box},{box},{box},{box},"
                "0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1")
    if style == "karaoke":   # Secondary = trước khi tô, Primary = đã tô
        return f"{head},{fill},{text},{edge},{SHADOW},0,0,0,0,100,100,0,0,1,{outline},{shadow},2,0,0,0,1"
    return f"{head},{text},{text},{edge},{SHADOW},0,0,0,0,100,100,0,0,1,{outline},{shadow},2,0,0,0,1"


def _box_event(times: str, lines: list[str], x: float, baselines: list[float], look: Look) -> str:
    """Kiểu Hộp đen: hộp nền ôm từng dòng (rộng theo chữ, cao theo look.top / look.bottom quanh chân chữ), vẽ
    chung một hình \\p1 — chỗ hai hộp chồng nhau không đậm hơn, hộp không phụ thuộc winAscent / winDescent của font
    (BorderStyle 3 của libass thì có: font dòng cao như Mali ra hộp cao gấp đôi chữ, hai hộp chồng thành vệt đậm)."""
    rects = []
    for line, b in zip(lines, baselines):
        half = text_width(line, look) / 2 + look.pad
        rects.append((x - half, b - look.top, x + half, b + look.bottom))
    x0, y0 = round(min(r[0] for r in rects)), round(min(r[1] for r in rects))
    path = " ".join(f"m {round(a) - x0} {round(b) - y0} l {round(c) - x0} {round(b) - y0} {round(c) - x0} "
                    f"{round(d) - y0} {round(a) - x0} {round(d) - y0}" for a, b, c, d in rects)
    return f"Dialogue: 0,{times},Box,,0,0,0,,{{\\an7\\pos({x0},{y0})\\p1}}{path}"


def _dialogue(piece: Cue, lines: list[str], pos: dict, look: Look, style: str) -> list[str]:
    """Sự kiện ASS của một đoạn: mỗi dòng một sự kiện \\an2 đặt theo chân chữ, để khoảng dòng đều ở mọi font (\\N
    thì libass giãn dòng theo winAscent / winDescent: font này sát, font kia thưa gấp rưỡi). Kiểu Hộp đen thêm
    một sự kiện hộp nền nằm dưới chữ."""
    times = f"{_ass_time(piece.start)},{_ass_time(piece.end)}"
    texts = _karaoke(lines, piece.end - piece.start) if style == "karaoke" else [_esc(li) for li in lines]
    h = look.block(len(lines))
    top = {8: pos["y"], 5: pos["y"] - h / 2, 2: pos["y"] - h}[pos["an"]]
    baselines = [top + look.top + i * look.pitch for i in range(len(lines))]
    out = [_box_event(times, lines, pos["x"], baselines, look)] if style == "box" else []
    return out + [f"Dialogue: {len(out)},{times},Sub,,0,0,0,,{{\\an2\\pos({pos['x']},{round(b + look.descent)})}}{text}"
                  for b, text in zip(baselines, texts)]


def to_ass(cues: list[Cue], out_w: int = W, out_h: int = H, rect: tuple[int, int, int, int] | None = None,
           style: str = DEFAULT_STYLE, band: tuple[int, int, int, int] | None = None,
           cover: bool = False, font: FontInfo | None = None, size: int = DEFAULT_SIZE,
           font_name: str | None = None, case: str = DEFAULT_CASE, colors: dict | None = None) -> tuple[str, int]:
    """(nội dung file .ass, số đoạn hiện ra). rect = vùng hình video gốc trong khung (video_rect), band = dải sub Trung
    có sẵn (locate_burned) hoặc None, cover = dải đó đã được làm mờ (xem placement). font / size = font và cỡ chữ (%)
    người dùng chọn (mặc định Be Vietnam Pro ExtraBold, 100%); font_name = tên libass nhận (ass_name), mặc định tên
    đầy đủ của font. case = kiểu chữ (CASES), colors = màu {text, edge, fill} (COLORS, thiếu = mặc định)."""
    if style not in STYLES:
        raise SubtitleError(f"Kiểu phụ đề không hợp lệ: {style}")
    if case not in CASES:
        raise SubtitleError(f"Kiểu chữ không hợp lệ: {case}")
    look = make_look(font, size, out_w, out_h, style, font_name)
    pos = placement(out_w, out_h, rect or (0, 0, out_w, out_h), band, look.block(MAX_LINES) * LINE_GAP, cover)
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {out_w}
PlayResY: {out_h}
WrapStyle: 2
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
{_style_line(style, look, colors)}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events, pieces = [], 0
    for cue in cues:
        for piece, lines in split_cue(Cue(cue.start, cue.end, apply_case(cue.text, case)), None, look):
            events += _dialogue(piece, lines, pos, look, style)
            pieces += 1
    return head + "\n".join(events) + "\n", pieces


# ---------------------------------------------------------------- che sub Trung gốc
def intervals(cues: list[Cue], pad: float = COVER_PAD_SEC, join: float = 0.4) -> list[tuple[float, float]]:
    """Khoảng thời gian có thoại (nới pad mỗi bên, gộp khoảng cách nhau < join giây) để bật dải che."""
    out: list[list[float]] = []
    for c in sorted(cues, key=lambda c: c.start):
        s, e = max(0.0, c.start - pad), c.end + pad
        if out and s - out[-1][1] < join:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [(round(s, 3), round(e, 3)) for s, e in out]


def band_from_boxes(frames: list[list[tuple[int, int, int, int, str]]], out_w: int, out_h: int,
                    rect: tuple[int, int, int, int]) -> tuple[int, int, int, int] | None:
    """Kết quả OCR của vài khung hình (y, x, w, h, chữ) → dải sub Trung (x, y, w, h) hoặc None.
    Chỉ lấy dòng có chữ Hán, nằm trong hình video, ở nửa dưới hình; cần thấy ở ≥ 1/3 số khung (tối thiểu 2)."""
    rx, ry, rw, rh = rect
    hits = []
    for boxes in frames:
        rows = [(y, x, w, h) for y, x, w, h, t in boxes
                if len(_CJK_RE.findall(t)) >= 2 and ry + rh * 0.45 <= y + h / 2 <= ry + rh and h < rh * 0.15]
        if rows:   # nhiều dòng chữ Hán: lấy dòng rộng nhất (sub thường rộng hơn chữ trang trí / logo)
            hits.append(max(rows, key=lambda r: r[2]))
    if len(hits) < max(2, math.ceil(len(frames) / 3)):
        return None
    mids = sorted(y + h / 2 for y, _, _, h in hits)
    mid = mids[len(mids) // 2]
    near = [r for r in hits if abs(r[0] + r[3] / 2 - mid) <= max(r[3] for r in hits)]
    top = min(r[0] for r in near)
    bot = max(r[0] + r[3] for r in near)
    pad = max(10, round((bot - top) * 0.35))
    y0, y1 = max(ry, top - pad), min(ry + rh, bot + pad)
    left = min(r[1] for r in near)
    right = max(r[1] + r[2] for r in near)
    # sub Trung thường căn giữa và dài ngắn theo câu: che đối xứng quanh tâm hình, đủ rộng cho câu dài nhất đã thấy
    half = max(abs(rx + rw / 2 - left), abs(right - (rx + rw / 2))) + pad * 2
    x0, x1 = max(rx, round(rx + rw / 2 - half)), min(rx + rw, round(rx + rw / 2 + half))
    return x0, y0, (x1 - x0) // 2 * 2, (y1 - y0) // 2 * 2


def sample_times(cues: list[Cue], samples: int = 6) -> list[float]:
    """Mốc chụp để dò sub Trung: giữa các câu dài nhất; ít câu thì lấy thêm 1/4 và 3/4 mỗi câu (đủ ≥ 3 ảnh)."""
    picks = sorted(cues, key=lambda c: c.end - c.start, reverse=True)[:samples]
    times = [(c.start + c.end) / 2 for c in picks]
    if len(times) < 3:
        times += [c.start + (c.end - c.start) * f for c in picks for f in (0.25, 0.75)]
    return sorted(round(t, 3) for t in times[:max(samples, 3)])


def locate_burned(video: Path, cues: list[Cue], rect: tuple[int, int, int, int], samples: int = 6,
                  ocr=None) -> tuple[int, int, int, int] | None:
    """Dò dải sub Trung đã burn sẵn trong video (khung ra 1080×1920): OCR ảnh giữa các câu thoại dài nhất."""
    if ocr is None:
        from .tiktok import ocr_boxes
        ocr = functools.partial(ocr_boxes, langs=("zh-Hans", "zh-Hant"))
    info = probe(video)
    frames = []
    with tempfile.TemporaryDirectory(prefix="gami-subloc-") as d:
        for i, at in enumerate(sample_times(cues, samples)):
            img = Path(d) / f"f{i}.png"
            r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{at:.3f}", "-i", str(video),
                                "-frames:v", "1", "-update", "1", str(img)], capture_output=True, text=True)
            if r.returncode == 0 and img.is_file():
                try:
                    frames.append(ocr(img))
                except (OSError, subprocess.SubprocessError) as e:     # OCR hỏng: không che, vẫn gắn phụ đề
                    log.warning("Không OCR được khung hình để dò sub Trung: %s", e)
                    return None
    return band_from_boxes(frames, info["width"], info["height"], rect)


def cover_filter(band: tuple[int, int, int, int], spans: list[tuple[float, float]]) -> str:
    """Bộ lọc làm mờ + tối dải band trong các khoảng spans: [0:v] → [cv]."""
    x, y, w, h = band
    enable = "+".join(f"between(t,{s:.3f},{e:.3f})" for s, e in spans) or "0"
    return (f"[0:v]split[cbase][cin];[cin]crop={w}:{h}:{x}:{y},gblur=sigma=14,eq=brightness=-0.12[cblur];"
            f"[cbase][cblur]overlay={x}:{y}:enable='{enable}'[cv]")


# ---------------------------------------------------------------- ffmpeg
def _has_libass(exe: str) -> bool:
    try:
        r = subprocess.run([exe, "-hide_banner", "-filters"], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return False
    return bool(re.search(r"^\s*\S+\s+ass\s+V->V", r.stdout, re.M))


@functools.lru_cache(maxsize=1)
def ffmpeg_bin() -> str:
    """ffmpeg có bộ lọc ass (libass): GAMI_FFMPEG_SUBS → ffmpeg-full của Homebrew → ffmpeg trong PATH."""
    env = os.environ.get("GAMI_FFMPEG_SUBS", "")
    for exe in (env, *_FFMPEG_CANDIDATES, shutil.which("ffmpeg") or ""):
        if exe and os.access(exe, os.X_OK) and _has_libass(exe):
            return exe
    raise SubtitleError("Không có ffmpeg hỗ trợ phụ đề (libass) — cài: brew install ffmpeg-full, "
                        "hoặc đặt GAMI_FFMPEG_SUBS=<đường dẫn ffmpeg có libass>")


def _filter_path(p: Path) -> str:
    """Đường dẫn trong chuỗi bộ lọc ffmpeg (thoát : ' , [ ] ; \\)."""
    s = str(p)
    if any(c in s for c in "\x00\n\r"):
        raise SubtitleError("Đường dẫn không hợp lệ")
    s = s.replace("\\", "\\\\")
    for c in ":',[];":
        s = s.replace(c, "\\" + c)
    return s


def _font_dir(where: Path, font: FontInfo) -> Path:
    """Thư mục chỉ có đúng file font đã chọn (liên kết mềm) cho fontsdir của libass: libass nạp mọi file trong
    fontsdir, và không để font khác cùng tên tranh chỗ."""
    d = where / "fonts"
    d.mkdir(parents=True, exist_ok=True)
    link = d / ("font" + font.path.suffix.lower())
    link.unlink(missing_ok=True)
    link.symlink_to(font.path.resolve())
    return d


def ass_name(font: FontInfo) -> str:
    """Tên font libass nhận ra đúng file này. Mỗi font một kiểu: font PS Việt hoá chỉ nhận họ font, vài font khác chỉ
    nhận tên đầy đủ — thử lần lượt bằng ffmpeg thật (debug log "fontselect"), nhớ kết quả theo file."""
    st = font.path.stat()
    return _ass_name(str(font.path), st.st_mtime_ns, font.names)


@functools.lru_cache(maxsize=128)
def _ass_name(path: str, _mtime: int, names: tuple[str, ...]) -> str:
    exe = ffmpeg_bin()
    font = subfonts.read(Path(path))
    with tempfile.TemporaryDirectory(prefix="gami-subfont-") as d:
        fdir = _font_dir(Path(d), font)
        ass = Path(d) / "t.ass"
        for name in names:
            ass.write_text(to_ass([Cue(0, 1, "Hôm nay")], 64, 64, font=font, font_name=name)[0], encoding="utf-8")
            try:
                r = subprocess.run([exe, "-hide_banner", "-loglevel", "debug", "-f", "lavfi", "-i", "color=black:s=64x64:d=0.2",
                                    "-vf", f"ass=filename={_filter_path(ass)}:fontsdir={_filter_path(fdir)}",
                                    "-frames:v", "1", "-f", "null", "-"], capture_output=True, text=True, timeout=30)
            except subprocess.TimeoutExpired:
                continue
            m = re.search(r"fontselect: \(.*\) -> (.*?), -?\d+, ", r.stderr)
            if m and not m.group(1).startswith("/"):        # font nạp từ fontsdir, không phải font hệ thống
                return name
    raise SubtitleError(f"libass không dùng được font “{font.label}” (đã thử tên {', '.join(names)})")


def check_font(font: FontInfo) -> str:
    """Kiểm tra font tải lên dùng được để gắn vietsub → tên libass. Không dùng được → SubtitleError."""
    return ass_name(font)


def build(src: Path, srt_text: str, ass_path: Path, style: str = DEFAULT_STYLE, frame_filter: str | None = None,
          source_size: tuple[int, int] | None = None, cover: bool = False, font: FontInfo | None = None,
          size: int = DEFAULT_SIZE, case: str = DEFAULT_CASE, colors: dict | None = None) -> tuple[str, dict]:
    """Ghi ass_path (+ thư mục font cạnh nó), trả về (chuỗi -filter_complex ra [v], thông tin). Dùng chung cho burn()
    và preview(). Luôn dò sub Trung có sẵn (vài giây OCR): cover = làm mờ dải đó và đặt vietsub lên, không thì đặt
    vietsub tránh ra."""
    font = font or subfonts.default_font()
    name = ass_name(font)
    info = probe(src)
    out_w, out_h = info["width"], info["height"]
    cues = parse_srt(srt_text)
    if not cues:
        raise SubtitleError("File phụ đề không có câu nào")
    sw, sh = source_size or (out_w, out_h)
    rect = video_rect(sw, sh, out_w, out_h, frame_filter)
    band = locate_burned(src, cues, rect)
    text, pieces = to_ass(cues, out_w, out_h, rect, style, band, cover, font, size, name, case, colors)
    ass_path.write_text(text, encoding="utf-8")
    fdir = _font_dir(ass_path.parent / (ass_path.stem + ".d"), font)
    sub = f"ass=filename={_filter_path(ass_path)}:fontsdir={_filter_path(fdir)}"
    graph = (cover_filter(band, intervals(cues)) + f";[cv]{sub}[v]") if band and cover else f"[0:v]{sub}[v]"
    return graph, {"style": style, "font": font.id, "font_label": font.label, "size": size, "case": case,
                   "colors": palette(colors), "cues": len(cues),
                   "pieces": pieces, "burned": list(band) if band else None,
                   "cover": list(band) if band and cover else None, "cover_asked": cover,
                   "duration": info["duration"], "width": out_w, "height": out_h}


def burn(src: Path, dest: Path, srt_text: str, style: str = DEFAULT_STYLE, frame_filter: str | None = None,
         source_size: tuple[int, int] | None = None, cover: bool = False, font: FontInfo | None = None,
         size: int = DEFAULT_SIZE, case: str = DEFAULT_CASE, colors: dict | None = None) -> dict:
    """dest = src có vietsub (mã hoá lại libx264 CRF 18, âm thanh giữ nguyên). src == dest được (ghi file tạm rồi thay).
    source_size + frame_filter = kích thước video gốc và bộ lọc reframe đã dùng, để biết hình gốc nằm đâu trong khung.
    font / size = font (subfonts.FontInfo, mặc định Be Vietnam Pro ExtraBold) và cỡ chữ % (SIZES); case = kiểu chữ
    (CASES); colors = màu chữ / viền / tô (COLORS)."""
    exe = ffmpeg_bin()
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.stem + ".subs.part" + dest.suffix)
    ass = dest.with_name(dest.stem + ".subs.ass")
    try:
        graph, meta = build(src, srt_text, ass, style, frame_filter, source_size, cover, font, size, case, colors)
        base = [exe, "-y", "-loglevel", "error", "-i", str(src), "-filter_complex", graph, "-map", "[v]", "-map", "0:a?",
                "-c:v", "libx264", "-crf", "18", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
        r = subprocess.run(base + ["-c:a", "copy", str(tmp)], capture_output=True, text=True)
        if r.returncode != 0:        # codec âm thanh không chép được vào MP4 -> mã hoá lại AAC
            r = subprocess.run(base + ["-c:a", "aac", "-b:a", "192k", str(tmp)], capture_output=True, text=True)
        if r.returncode != 0:
            raise SubtitleError(f"ffmpeg lỗi khi gắn phụ đề: {r.stderr.strip()[-400:]}")
        out = probe(tmp)
        problems = []
        if abs(out["duration"] - meta["duration"]) > 0.3:
            problems.append(f"thời lượng {out['duration']:.1f}s khác nguồn {meta['duration']:.1f}s")
        if (out["width"], out["height"]) != (meta["width"], meta["height"]):
            problems.append(f"kích thước ra {out['width']}×{out['height']}")
        if problems:
            raise SubtitleError("Video sau khi gắn phụ đề không đạt: " + ", ".join(problems))
        tmp.replace(dest)
        return {**meta, "ffmpeg": exe}
    finally:
        tmp.unlink(missing_ok=True)
        ass.unlink(missing_ok=True)
        shutil.rmtree(ass.parent / (ass.stem + ".d"), ignore_errors=True)


def preview(src: Path, srt_text: str, at: float, out: Path, width: int = 540, **kw) -> dict:
    """Ảnh JPEG 1 khung hình lúc `at` giây, cùng bộ lọc với burn() (để so kiểu / vị trí, không mã hoá cả video)."""
    exe = ffmpeg_bin()
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="gami-subprev-") as d:
        graph, meta = build(src, srt_text, Path(d) / "p.ass", **kw)
        # -ss sau -i: giữ mốc thời gian gốc để phụ đề / dải che hiện đúng câu
        r = subprocess.run([exe, "-y", "-loglevel", "error", "-i", str(src), "-ss", f"{at:.3f}",
                            "-filter_complex", graph + f";[v]scale={width}:-2[p]", "-map", "[p]", "-frames:v", "1",
                            "-update", "1", "-q:v", "3", str(out)], capture_output=True, text=True)
    if r.returncode != 0 or not out.is_file():
        raise SubtitleError(f"Không tạo được ảnh xem trước: {r.stderr.strip()[-300:]}")
    return meta


SAMPLE_TEXT = "Hôm nay mình thử món này, ngon hơn mình nghĩ nhiều luôn đó!"


SAMPLE_CROP = (960, 540)    # ảnh mẫu: vùng quanh phụ đề trên khung 1080×1920 (cùng vùng ở mọi cỡ để so được to / nhỏ)


def sample(out: Path, font: FontInfo | None = None, size: int = DEFAULT_SIZE, style: str = DEFAULT_STYLE,
           video: Path | None = None, width: int = 720, text: str = SAMPLE_TEXT, case: str = DEFAULT_CASE,
           colors: dict | None = None) -> None:
    """Ảnh JPEG vùng 960×540 quanh câu phụ đề mẫu ở chỗ đặt mặc định của khung 9:16 (chọn font / cỡ / kiểu trên
    form). Cắt vùng thay vì cả khung vì cả khung thu nhỏ trên form thì chữ quá bé, không so được font.
    video = video dọc đã chuyển khung (lấy một khung hình giữa video làm nền), None = nền chuyển màu."""
    exe = ffmpeg_bin()
    font = font or subfonts.default_font()
    name = ass_name(font)
    look = make_look(font, size, style=style, name=name)
    text = apply_case(text, case)
    piece, lines = split_cue(Cue(0, 4, text), None, look)[0]
    at = piece.start + (piece.end - piece.start) * 0.55       # Karaoke: đoạn đầu tô vàng được một nửa
    pos = placement(W, H, (0, 0, W, H), block=look.block(MAX_LINES) * LINE_GAP)
    h = look.block(len(lines))
    top = {8: pos["y"], 5: pos["y"] - h / 2, 2: pos["y"] - h}[pos["an"]]
    cw, ch = SAMPLE_CROP
    crop = f"crop={cw}:{ch}:{(W - cw) // 2}:{round(min(max(0, top + h / 2 - ch / 2), H - ch))}"
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="gami-subsample-") as d:
        ass = Path(d) / "s.ass"
        ass.write_text(to_ass([Cue(0, 4, text)], W, H, style=style, font=font, size=size, font_name=name,
                              colors=colors)[0], encoding="utf-8")
        sub = f"ass=filename={_filter_path(ass)}:fontsdir={_filter_path(_font_dir(Path(d), font))}"
        if video:
            src = ["-ss", f"{max(0.0, probe(video)['duration'] * 0.35):.2f}", "-i", str(video)]
            pre = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
        else:
            src = ["-f", "lavfi", "-i", f"gradients=s={W}x{H}:c0=0x3b4d61:c1=0x7a5c45:x0=0:y0=0:x1={W}:y1={H}:d=3"]
            pre = ""
        r = subprocess.run([exe, "-y", "-loglevel", "error", *src,
                            "-vf", f"{pre}setpts=PTS-STARTPTS+{at:.2f}/TB,{sub},{crop},scale={width}:-2",
                            "-frames:v", "1", "-update", "1", "-q:v", "3", str(out)], capture_output=True, text=True)
    if r.returncode != 0 or not out.is_file():
        raise SubtitleError(f"Không tạo được ảnh mẫu: {r.stderr.strip()[-300:]}")
