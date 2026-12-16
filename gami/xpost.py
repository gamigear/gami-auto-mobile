"""Sao chép bài TikTok sang nền tảng khác (Facebook Thước phim / Instagram Reels / YouTube Shorts): luật của từng
nền tảng, chuyển caption cho hợp, khớp video trên trang TikTok công khai với bài Gami đã đăng, xét ngưỡng tương tác.
Chỉ là hàm thuần (không đụng DB, mạng); phần chạy nằm ở gami/app/xposts.py.

Giới hạn (11/2026):
- YouTube Shorts: video dọc / vuông tối đa 3 phút; tiêu đề tối đa 100 ký tự, không có "<" ">"; mô tả tối đa
  5000 byte; quá 60 hashtag thì YouTube bỏ hết hashtag (Gami giữ tối đa 15).
- Instagram Reels: tối đa 3 phút (dài hơn thành video thường); caption tối đa 2200 ký tự, 30 hashtag, 20 lượt @.
- Facebook Thước phim (đăng trong app Android): Gami giữ tối đa 90 giây — trình tạo thước phim có thể cắt video
  dài hơn; caption Gami giữ tối đa 2200 ký tự, 30 hashtag.
Lượt @ của TikTok là tên kênh TikTok, sang nền tảng khác có thể trỏ nhầm người → bỏ dấu @.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta

TAG = re.compile(r"#\w+")
MENTION = re.compile(r"(?<![\w.@])@([\w.]{2,})")


@dataclass(frozen=True)
class Rule:
    name: str
    max_sec: int            # video dài hơn thì không sao chép
    caption_max: int        # ký tự
    max_tags: int
    title: bool = False     # YouTube: dòng đầu caption là tiêu đề


TITLE_MAX = 100
DESC_MAX_BYTES = 5000
RULES = {
    "facebook": Rule("Facebook", 90, 2200, 30),
    "instagram_web": Rule("Instagram", 180, 2200, 30),
    "youtube": Rule("YouTube", 180, DESC_MAX_BYTES, 15, title=True),
    "youtube_web": Rule("YouTube", 180, DESC_MAX_BYTES, 15, title=True),
}
TARGET_APPS = set(RULES)

# Hashtag chỉ có nghĩa trên TikTok: bỏ khi sao chép sang nền tảng khác
TIKTOK_ONLY = {"#fyp", "#foryou", "#foryoupage", "#fypシ", "#xuhuong", "#xuhuongtiktok", "#tiktok", "#tiktokvietnam",
               "#tiktokviet", "#trendtiktok", "#capcut"}

# Ngưỡng mặc định của chế độ tự sao chép (đổi được cho từng kênh nguồn)
DEFAULT_MIN_VIEWS = 500
DEFAULT_MIN_AGE_H = 24
DEFAULT_MAX_AGE_D = 60       # bài đăng lâu hơn ngần ấy ngày thì không tự sao chép nữa


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s or "")


def fold(text: str) -> str:
    """Bỏ dấu, chữ thường, chỉ giữ chữ + số — để so caption."""
    text = unicodedata.normalize("NFD", (text or "").replace("đ", "d").replace("Đ", "D"))
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _tidy(text: str) -> str:
    lines = [re.sub(r"[ \t]{2,}", " ", ln).strip() for ln in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _cut(text: str, limit: int) -> str:
    """Cắt ở ranh giới từ, thêm "…"."""
    if len(text) <= limit:
        return text
    cut = text[:limit - 1]
    if " " in cut[limit // 2:]:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,.;:-–") + "…"


def _cut_bytes(text: str, limit: int) -> str:
    if len(text.encode("utf-8")) <= limit:
        return text
    head = text.encode("utf-8")[:limit - 3].decode("utf-8", "ignore")      # "…" là 3 byte
    return _cut(head + " ", len(head))


def tags_of(text: str) -> list[str]:
    return TAG.findall(text or "")


def title_of(text: str, fallback: str = "") -> str:
    """Tiêu đề YouTube: dòng đầu không kể hashtag, tối đa 100 ký tự (ưu tiên cắt ở hết câu), không có < >."""
    plain = _tidy(TAG.sub("", text or ""))
    first = next((ln for ln in plain.splitlines() if ln.strip()), "")
    if not first:       # caption chỉ có hashtag: tên kênh (nếu có), không thì chính dòng hashtag
        first = fallback or next((ln for ln in _tidy(text or "").splitlines() if ln.strip()), "")
    first = re.sub(r"[<>]", "", first).strip()
    if len(first) > TITLE_MAX:
        ends = [m.end() for m in re.finditer(r"[.!?…](\s|$)", first[:TITLE_MAX]) if m.end() >= 20]
        first = first[:ends[-1]].strip() if ends else _cut(first, TITLE_MAX)
    return first


def convert(caption: str, platform: str, *, drop_tags: str = "", add_tags: str = "", fallback_title: str = "") -> str:
    """Caption TikTok → caption cho `platform` (khoá trong RULES).
    - bỏ hashtag chỉ của TikTok; có `add_tags` (hashtag kênh đích) thì bỏ `drop_tags` (hashtag kênh nguồn) rồi nối add_tags;
    - bỏ dấu @ của lượt nhắc tên kênh TikTok;
    - giữ tối đa số hashtag và độ dài của nền tảng;
    - YouTube: dòng đầu là tiêu đề (≤100 ký tự), sau 1 dòng trống là mô tả (caption gốc)."""
    rule = RULES[platform]
    drop = {t.lower() for t in TIKTOK_ONLY}
    add = tags_of(nfc(add_tags))
    if add:
        drop |= {t.lower() for t in tags_of(nfc(drop_tags))}
    text = TAG.sub(lambda m: "" if m.group(0).lower() in drop else m.group(0), nfc(caption))
    text = MENTION.sub(r"\1", text)
    text = _tidy(text)
    have = {t.lower() for t in tags_of(text)}
    extra = [t for t in dict.fromkeys(add) if t.lower() not in have]
    if extra:
        text = (text + ("\n\n" if text else "") + " ".join(extra)).strip()
    # giữ rule.max_tags hashtag đầu tiên
    seen: set[str] = set()

    def keep(m: re.Match) -> str:
        t = m.group(0).lower()
        if t in seen or len(seen) >= rule.max_tags:
            return ""
        seen.add(t)
        return m.group(0)

    text = _tidy(TAG.sub(keep, text))
    if rule.title:
        title = title_of(text, fallback_title)
        body = text if text.strip() != title else ""
        text = f"{title}\n\n{body}".strip() if body else title
        if len(text.encode("utf-8")) > rule.caption_max:
            text = _cut_bytes(text, rule.caption_max)
        return text
    if len(text) > rule.caption_max:
        tags = " ".join(tags_of(text))
        body = _tidy(TAG.sub("", text))
        room = rule.caption_max - (len(tags) + 2 if tags else 0)
        text = (_cut(body, max(room, 1)) + ("\n\n" + tags if tags else "")).strip()
    return text


def youtube_parts(caption: str) -> tuple[str, str]:
    """(tiêu đề, mô tả) từ caption dạng convert(..., "youtube_web"): dòng đầu là tiêu đề, phần sau là mô tả."""
    caption = _tidy(nfc(caption))
    first, _, rest = caption.partition("\n")
    title = re.sub(r"[<>]", "", first).strip()
    if len(title) > TITLE_MAX:
        return _cut(title, TITLE_MAX), _cut_bytes(caption, DESC_MAX_BYTES)
    return title, _cut_bytes(rest.strip(), DESC_MAX_BYTES)


def too_long(platform: str, duration: float | None) -> str:
    """Lý do không sao chép được vì độ dài ('' = được; không rõ thời lượng thì cho qua)."""
    rule = RULES[platform]
    if duration and duration > rule.max_sec:
        return f"video {duration:.0f} giây, {rule.name} tối đa {rule.max_sec} giây"
    return ""


# ---------------------------------------------------------------- khớp video TikTok ↔ bài Gami
EARLY_MIN = 3        # TikTok ghi giờ đăng lúc bấm Đăng: trong khoảng bài chạy (started_at … finished_at)
LATE_MIN = 20
CAPTION_KEY = 40     # số ký tự (đã fold) đầu caption dùng để so


def _key(text: str) -> str:
    return fold(text)[:CAPTION_KEY]


def same_caption(a: str, b: str) -> bool:
    ka, kb = _key(a), _key(b)
    if not ka or not kb:
        return ka == kb
    n = min(len(ka), len(kb))
    return n >= min(6, max(len(ka), len(kb))) and ka[:n] == kb[:n]


def video_id(url: str) -> str:
    m = re.search(r"/video/(\d+)", url or "")
    return m[1] if m else ""


def _dt(s: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(s) if s else None
    except ValueError:
        return None


def match(posts: list[dict], videos: list[dict]) -> dict[int, dict]:
    """{post id: video}. posts: bài Gami đã đăng (id, caption, started_at, finished_at, video_url); videos: kết quả
    tiktok_web.profile_videos (id, caption, posted_at…). Khớp theo link video nếu bài đã có, không thì theo giờ đăng
    nằm trong lúc chạy bài + đầu caption giống nhau; mỗi video chỉ gắn 1 bài."""
    out: dict[int, dict] = {}
    by_id = {v["id"]: v for v in videos if v.get("id")}
    used: set[str] = set()
    for p in posts:
        vid = video_id(p.get("video_url") or "")
        if vid and vid in by_id and vid not in used:
            out[p["id"]] = by_id[vid]
            used.add(vid)
    rest = sorted((p for p in posts if p["id"] not in out and not video_id(p.get("video_url") or "")),
                  key=lambda p: p.get("finished_at") or "")
    for p in rest:
        start, end = _dt(p.get("started_at") or p.get("finished_at")), _dt(p.get("finished_at"))
        if not start or not end:
            continue
        lo, hi = start - timedelta(minutes=EARLY_MIN), end + timedelta(minutes=LATE_MIN)
        best, gap = None, None
        for v in videos:
            at = _dt(v.get("posted_at"))
            if not at or v["id"] in used or not lo <= at <= hi or not same_caption(p.get("caption") or "", v.get("caption") or ""):
                continue
            d = abs((at - end).total_seconds())
            if gap is None or d < gap:
                best, gap = v, d
        if best:
            out[p["id"]] = best
            used.add(best["id"])
    return out


def qualifies(stats: dict | None, posted_at: str | None, cfg: dict, now: datetime | None = None) -> str:
    """'' khi bài đạt ngưỡng tự sao chép, không thì lý do."""
    if not stats or stats.get("views") is None:
        return "chưa có lượt xem (chưa thấy video trên trang công khai)"
    now = now or datetime.now()
    at = _dt(posted_at)
    if at is None:
        return "không rõ giờ đăng"
    age_h = (now - at).total_seconds() / 3600
    if age_h < cfg.get("min_age_h", DEFAULT_MIN_AGE_H):
        return f"mới đăng {age_h:.0f} giờ (chờ đủ {cfg.get('min_age_h', DEFAULT_MIN_AGE_H)} giờ)"
    if cfg.get("max_age_d") and age_h > cfg["max_age_d"] * 24:
        return f"đăng quá {cfg['max_age_d']} ngày"
    if stats["views"] < cfg.get("min_views", DEFAULT_MIN_VIEWS):
        return f"{stats['views']} lượt xem (cần {cfg.get('min_views', DEFAULT_MIN_VIEWS)})"
    if stats.get("likes") is not None and stats["likes"] < cfg.get("min_likes", 0):
        return f"{stats['likes']} lượt thích (cần {cfg['min_likes']})"
    return ""
