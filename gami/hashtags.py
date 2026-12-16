"""Hashtag trong caption. TikTok không đăng bài có caption quá MAX_HASHTAGS hashtag (bài báo lỗi, không lên),
nên mọi chỗ ghép hashtag (caption bài "Từ link", hashtag kênh, ô sửa caption), API đưa bài vào hàng chờ và worker
trước khi mở máy dùng chung hằng số này.
Giao diện đọc nó qua /api/state (max_hashtags)."""

from __future__ import annotations

import re

MAX_HASHTAGS = 4
TAG = re.compile(r"#\w+")     # giống hashtags() ở static/app.js


def find(text: str) -> list[str]:
    return TAG.findall(text or "")


def over_limit(text: str) -> str:
    """Lý do TikTok sẽ không đăng caption này ('' = đăng được)."""
    n = len(find(text))
    return f"Caption có {n} hashtag — TikTok chỉ nhận tối đa {MAX_HASHTAGS}" if n > MAX_HASHTAGS else ""


def fit(text: str, taken: list[str] = ()) -> str:
    """Bỏ hashtag trong text trùng `taken` (không phân biệt hoa thường) hoặc vượt số chỗ còn lại
    (MAX_HASHTAGS - số hashtag `taken`); hashtag đứng trước được giữ."""
    seen = {t.lower() for t in taken}
    room = MAX_HASHTAGS - len(seen)

    def keep(m: re.Match) -> str:
        nonlocal room
        t = m.group(0).lower()
        if t in seen or room <= 0:
            return ""
        seen.add(t)
        room -= 1
        return m.group(0)

    out = TAG.sub(keep, text or "")
    if out == (text or ""):
        return out
    out = "\n".join(re.sub(r"[ \t]{2,}", " ", ln).strip() for ln in out.splitlines())
    return re.sub(r"\n{3,}", "\n\n", out).strip()
