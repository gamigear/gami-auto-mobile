"""Đăng video lên TikTok / TikTok Lite / TikTok Studio trên máy Android thật
qua share intent + uiautomator2.

Luồng: adb push video -> media scan -> share intent vào TikTok -> "Video"
-> "Tiếp" -> điền mô tả -> (tuỳ chọn) quyền xem -> Nháp / Đăng / dừng lại.

TikTok làm rối resource-id (vd. `qhi`, `tiq`) và đổi theo phiên bản, nên mọi
selector ở đây dựa vào text hiển thị, có bản tiếng Việt lẫn tiếng Anh.
"""

from __future__ import annotations

import difflib
import logging
import random
import re
import shlex
import subprocess
import time
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import adbutils
import uiautomator2 as u2
from lxml import etree

from . import hub

log = logging.getLogger("gami.tiktok")

DEVICE_DIR = "/sdcard/DCIM/GamiAuto"


@dataclass(frozen=True)
class AppSpec:
    key: str
    name: str
    package: str
    share_activity: str
    profile: str = ""       # "" = hồ sơ chính (user 0); khác thì là tên hồ sơ trên máy, vd "Island"


# App ở hồ sơ chính (user 0) và bản nhân bản trong hồ sơ Island (hồ sơ công việc) hay XSpace ("Ứng dụng kép" của
# MIUI, user 999 — Redmi Note 10S): cùng package, tài khoản riêng. Gami gọi bản XSpace là "song song".
# Dual App của Samsung / Secure Folder chưa hỗ trợ.
APPS = {
    "tiktok": AppSpec("tiktok", "TikTok", "com.ss.android.ugc.trill",
                      "com.ss.android.ugc.aweme.share.SystemShareActivity"),
    "lite": AppSpec("lite", "TikTok Lite", "com.zhiliaoapp.musically.go",
                    "com.ss.android.ugc.aweme.creativetool.sysshare.ToolsSystemShareActivity"),
    "studio": AppSpec("studio", "TikTok Studio", "com.ss.android.tt.creator",
                      "com.ss.android.ugc.aweme.share.SystemShareActivity"),
    "tiktok_island": AppSpec("tiktok_island", "TikTok (Island)", "com.ss.android.ugc.trill",
                             "com.ss.android.ugc.aweme.share.SystemShareActivity", "Island"),
    "lite_island": AppSpec("lite_island", "TikTok Lite (Island)", "com.zhiliaoapp.musically.go",
                           "com.ss.android.ugc.aweme.creativetool.sysshare.ToolsSystemShareActivity", "Island"),
    "studio_island": AppSpec("studio_island", "TikTok Studio (Island)", "com.ss.android.tt.creator",
                             "com.ss.android.ugc.aweme.share.SystemShareActivity", "Island"),
    "tiktok_xspace": AppSpec("tiktok_xspace", "TikTok (song song)", "com.ss.android.ugc.trill",
                             "com.ss.android.ugc.aweme.share.SystemShareActivity", "XSpace"),
    "lite_xspace": AppSpec("lite_xspace", "TikTok Lite (song song)", "com.zhiliaoapp.musically.go",
                           "com.ss.android.ugc.aweme.creativetool.sysshare.ToolsSystemShareActivity", "XSpace"),
    "studio_xspace": AppSpec("studio_xspace", "TikTok Studio (song song)", "com.ss.android.tt.creator",
                             "com.ss.android.ugc.aweme.share.SystemShareActivity", "XSpace"),
    # TikTok bản quốc tế (package com.zhiliaoapp.musically) đã vá bằng ReVanced, cài tay — S20 Ultra,
    # bản 43.6.2: giao diện tiếng Việt như TikTok (trill) nên dùng chung TikTokPoster. Không tự cập nhật qua Play.
    "tiktok_mod": AppSpec("tiktok_mod", "TikTok (mod)", "com.zhiliaoapp.musically",
                          "com.ss.android.ugc.aweme.share.SystemShareActivity"),
    # Facebook / YouTube: xem gami/social.py
    "facebook": AppSpec("facebook", "Facebook", "com.facebook.katana",
                        "com.facebook.composer.shareintent.ImplicitShareIntentHandlerDefaultAlias"),
    "youtube": AppSpec("youtube", "YouTube", "com.google.android.youtube", ""),
    # iPhone: xem gami/ios.py (package = bundle id)
    "ios_tiktok": AppSpec("ios_tiktok", "TikTok (iPhone)", "com.ss.iphone.ugc.Ame", ""),
    # Đăng bằng Chrome trên Mac (thiết bị "web", không phải app trên máy): xem gami/web_post.py
    "youtube_web": AppSpec("youtube_web", "YouTube (web)", "", ""),
    "instagram_web": AppSpec("instagram_web", "Instagram (web)", "", ""),
}

# Text trên giao diện TikTok, theo thứ tự ưu tiên (VI trước, EN sau).
T = {
    "share_sheet": ["Chia sẻ lên TikTok", "Share to TikTok"],
    "video": ["Video"],
    "next": ["Tiếp", "Next"],
    "caption_hint": ["Thêm mô tả...", "Add description..."],
    "post": ["Đăng", "Post"],
    "draft": ["Nháp", "Bản nháp", "Drafts", "Draft"],
    "visibility_row": ["Ai cũng có thể xem bài đăng này", "Everyone can view this post",
                       "Bạn bè có thể xem bài đăng này", "Friends can view this post",
                       "Chỉ mình bạn có thể xem bài đăng này", "Chỉ bạn có thể xem bài đăng này",
                       "Only you can view this post"],
    # Thanh chọn quyền xem: TikTok/Studio "Người có thể xem…", Studio "Cài đặt quyền riêng tư", Lite "Chính sách…"
    "vis_sheet": ["Người có thể xem bài đăng này", "Who can watch this video",
                  "Cài đặt quyền riêng tư", "Privacy settings", "Chính sách Quyền riêng tư"],
    "vis_public": ["Mọi người", "Everyone"],
    "vis_friends": ["Bạn bè", "Friends"],
    "vis_private": ["Chỉ mình bạn", "Chỉ bạn", "Only you"],
    # Hồ sơ (selector theo content-desc)
    "nav_profile": ["Hồ sơ", "Profile"],
    # App mới mở lần đầu: lớp hướng dẫn che cả màn (bấm gì cũng không ăn, vuốt lên một lần là tắt);
    # chưa có tài khoản thì bấm hồ sơ ra màn đăng ký — Gami không đăng nhập hộ.
    "swipe_hint": ["Vuốt lên để xem thêm", "Swipe up for more"],
    "login_sheet": ["Đăng ký TikTok", "Đăng nhập vào TikTok", "Sign up for TikTok", "Log in to TikTok"],
    "tab_public": ["Video", "Videos"],
    "tab_private": ["Video riêng tư", "Private videos"],
    # Chuyển tài khoản
    "switch_title": ["Chuyển đổi tài khoản", "Switch account"],
    "add_account": ["Thêm tài khoản", "Add account"],
    "close": ["Đóng", "Close"],
    # Studio hỏi lại khi đăng bài chỉ mình bạn xem
    "private_confirm": ["Xác nhận rằng chỉ có bạn", "Confirm that only you"],
    "confirm": ["Xác nhận", "Confirm"],
    # Màn Đăng -> "Tùy chọn khác" -> công tắc nhãn AI (Lite: Cài đặt nâng cao)
    "more_options": ["Tùy chọn khác", "Cài đặt khác", "More options"],
    # Android (khớp đúng content-desc): TikTok 12/2026 đổi dòng này thành "Xem thêm".
    # Không gộp vào more_options: iOS so OCR kiểu "chứa", sẽ khớp nhầm "Vuốt lên để xem thêm"/caption.
    "more_options_row": ["Tùy chọn khác", "Cài đặt khác", "More options", "Xem thêm"],
    "ai_label": ["Nội dung do AI tạo", "AI-generated content"],
    "ai_label_ok": ["Đã hiểu", "Got it"],
    # Studio: lần đầu mở "Tùy chọn khác" hiện bảng mời gắn nhãn AI ("Bật" / "Để sau")
    "ai_label_prompt": ["Gắn nhãn nội dung do AI tạo", "Label AI-generated content"],
    "ai_label_enable": ["Bật", "Turn on"],
    # Đổi quyền xem video đã đăng: trình phát -> (Chia sẻ video ->) Cài đặt quyền riêng tư -> "Chỉ bạn"
    "privacy_settings": ["Cài đặt quyền riêng tư", "Privacy settings"],
    "share_video": ["Chia sẻ video", "Share video"],
    "vis_private_row": ["Chỉ bạn", "Chỉ mình bạn", "Only you"],
    # TikTok xin xem email + danh sách bạn bè Facebook (OK / Không cho phép) — xem deny_facebook_access()
    "fb_access": ["Facebook"],
    "deny": ["Không cho phép", "Don't allow", "Don’t allow"],
    # Trình sửa video (TikTok/Studio), góc trái dưới: đăng thẳng lên Nhật ký (Story), không qua màn Đăng.
    # Gami không bao giờ bấm nút này (xem TikTokPoster.guard_taps).
    "your_story": ["Nhật ký của bạn", "Your story", "Your Story"],
}

# Popup hay gặp, an toàn để bấm bỏ qua. Không đưa nút "Đăng"/"Xoá" vào đây.
# Cũng không đưa "Không cho phép" vào: hộp thoại xin quyền ảnh/video của Android phải để người dùng cho phép.
DISMISS = ["Để sau", "Không phải bây giờ", "Không, cảm ơn", "Đã hiểu", "Bỏ qua",
           "Not now", "Maybe later", "No thanks", "Got it", "Skip"]


def any_text_re(labels: list[str], prefix: bool = False) -> str:
    """Regex (Java, cho textMatches/descriptionMatches của uiautomator) khớp đúng một trong các nhãn;
    `prefix` = nhãn chỉ là phần đầu."""
    alt = "|".join(re.escape(t) for t in labels)
    return rf"(?s)^\s*(?:{alt})" + (".*$" if prefix else r"\s*$")


def _bounds(node) -> tuple[int, int, int, int] | None:
    b = tuple(map(int, re.findall(r"-?\d+", node.get("bounds") or "")))
    return b if len(b) == 4 else None


def no_tap_zones(xml: str | bytes, pkg: str, allow_post: bool = False) -> list[tuple[str, tuple[int, int, int, int]]]:
    """Các vùng Gami không được chạm trên màn hiện tại (nhãn, (x1, y1, x2, y2)):
    - nút "Nhật ký của bạn" của trình sửa video: đăng thẳng lên Nhật ký, không qua màn Đăng;
    - nút "Đăng", trừ khi `allow_post` (đúng lúc _compose bấm Đăng có chủ ý).
    Vùng là cả khung bấm được quanh chữ (chữ "Nhật ký của bạn" chỉ nằm giữa nút, ảnh đại diện ở bên trái),
    tìm ngược lên tối đa 3 tầng; không có thì lấy khung của chính chữ."""
    root = etree.fromstring(xml.encode() if isinstance(xml, str) else xml)
    labels = set(T["your_story"]) | (set() if allow_post else set(T["post"]))
    zones = []
    for n in root.iter("node"):
        text = (n.get("text") or "").strip()
        if n.get("package") != pkg or text not in labels:
            continue
        box, up = n, 0
        while box.get("clickable") != "true" and up < 3:
            parent = box.getparent()
            if parent is None or parent.tag != "node":
                break
            box, up = parent, up + 1
        b = _bounds(box if box.get("clickable") == "true" else n)
        if b:
            zones.append((text, b))
    return zones


class StepError(RuntimeError):
    pass


class CaptionCutError(StepError):
    """Ô mô tả của app cắt mất phần cuối caption: thử lại cũng vậy."""
    retry = False


@dataclass
class PostJob:
    video: Path
    caption: str
    visibility: str | None = None      # public | friends | private | None (giữ mặc định)
    mode: str = "stop"                 # stop | draft | post
    account: str | None = None         # username TikTok (không có @); None = tài khoản đang mở
    # False = app trên máy chỉ đăng nhập đúng tài khoản này (lần đồng bộ gần nhất): bỏ bước mở hồ sơ đọc / chuyển
    # tài khoản trước khi đăng. Worker đặt theo bảng accounts (worker.needs_account_check).
    check_account: bool = True
    verify: bool = True                # sau khi Đăng: vào hồ sơ tìm bài có đúng caption
    cleanup: bool = True               # xoá bản video trên máy sau khi xác nhận đã lên
    ai_label: bool = False             # bật "Nội dung do AI tạo" (Tùy chọn khác) trước khi đăng
    # Video đã nằm sẵn trên máy (hub tải từ Google Drive rồi đẩy vào, xem gami/drive.py) -> bỏ bước đẩy.
    # Android: đường dẫn trong DEVICE_DIR; iPhone: tên file trong Documents của DOCS_APP. `video` chỉ còn để lấy đuôi file.
    device_video: str = ""
    # Nhạc thay âm gốc (gami/app/sounds.py: title, author, tab, orig, music, fallback); None = giữ âm gốc, không mở
    # bảng nhạc. Chỉ các app trong tiktok_sound.SOUND_APPS.
    sound: dict | None = None


@dataclass
class PostResult:
    status: str                        # ready | drafted | posted | verified | unverified
    screenshot: Path
    remote: str
    detail: str = ""
    url: str = ""                      # link bài trên nền tảng nếu poster biết (đăng bằng Chrome, gami/web_post.py)


def _norm(text: str) -> str:
    # bỏ ký tự vô hình: TikTok cắt caption thành "…" + U+2060 (word joiner, \s không bắt) + "thêm"
    text = re.sub(r"[\u200b-\u200d\u2060\ufeff]", "", unicodedata.normalize("NFC", text))
    return re.sub(r"\s+", " ", text).strip()


def caption_matches(on_screen: str, caption: str) -> bool:
    """So caption hiển thị với caption đã đăng. TikTok cắt caption dài kèm '... thêm'.
    Không phân biệt khoảng trắng: TikTok Lite hiện caption bỏ hẳn dấu xuống dòng ("nhanh.\\n\\n#tag" -> "nhanh.#tag")."""
    shown = re.sub(r"\s+", "", re.sub(r"\s*(…|\.\.\.)\s*(thêm|more)?$", "", _norm(on_screen)))
    want = re.sub(r"\s+", "", _norm(caption))
    if shown == want:
        return True
    return len(shown) >= min(20, len(want)) and want.startswith(shown)


def caption_len(text: str) -> int:
    """Độ dài như ô nhập của Android đếm (UTF-16): emoji ngoài BMP tính 2."""
    return len(text.encode("utf-16-le")) // 2


SENTENCE_END = re.compile(r"[.!?…。！？](?=\s|$)")
# khối hashtag cuối caption. Không viết (?:\s*#\S+)+: "#a#b#c…" dính liền rồi thêm chữ thì regex đó thử mọi cách tách
# (theo cấp số nhân, 22 hashtag dính liền mất 0,5 s, 30 cái mất vài phút); static/caption.js dùng cùng mẫu này.
TAIL_TAGS = re.compile(r"\s*#\S+(?:\s+#\S+)*\s*$")
MIN_BODY = 40       # cắt caption: còn ít chỗ hơn thế cho lời thì bỏ bớt hashtag cuối


def _cut_body(body: str, room: int) -> str:
    """Cắt lời cho vừa `room`: ở cuối câu nếu giữ được quá nửa chỗ, không thì ở cuối từ kèm '…'."""
    ends = [m.end() for m in SENTENCE_END.finditer(body) if caption_len(body[:m.end()]) <= room]
    if ends and caption_len(body[:ends[-1]]) * 2 > room:
        return body[:ends[-1]]
    head, n = [], 0
    for ch in body:
        n += caption_len(ch)
        if n > room - 1:        # chừa chỗ cho "…"
            break
        head.append(ch)
    cut = "".join(head)
    if body[len(cut):len(cut) + 1].strip() and re.search(r"\s", cut):     # đang ở giữa từ: lùi về cuối từ trước
        cut = re.sub(r"\s+\S*$", "", cut)
    return cut.rstrip(" \t\n,;:-–—") + "…"


def shorten_caption(caption: str, limit: int) -> str:
    """Caption vừa `limit` (đếm như caption_len), giữ khối hashtag cuối caption. Lời bị cắt ở cuối câu / cuối từ;
    không đủ chỗ cho lời thì bỏ bớt hashtag từ cuối."""
    text = caption.strip()
    if caption_len(text) <= limit:
        return text
    m = TAIL_TAGS.search(text)
    body = text[:m.start()].rstrip() if m else text
    tags = m.group(0).split() if m else []
    sep = "\n\n" if m and "\n" in m.group(0)[:len(m.group(0)) - len(m.group(0).lstrip())] else " "
    while True:
        tail = (sep if body else "") + " ".join(tags) if tags else ""
        room = limit - caption_len(tail)
        if caption_len(body) <= room:
            return body + tail
        if not tags or (body and room > MIN_BODY):
            return _cut_body(body, room) + tail
        tags.pop()


def human_pause(lo: float = 0.8, hi: float = 2.2) -> None:
    time.sleep(random.uniform(lo, hi))


# ---------- video 0 lượt xem ----------
@dataclass
class ZeroViewVideo:
    """Một video công khai 0 lượt xem tìm được khi quét."""
    caption: str
    posted_at: datetime | None         # giờ đăng (TikTok: ước lượng từ "11 giờ trước"; chỉ có ngày nếu > 1 tuần)
    posted_label: str                  # chữ giờ đăng như trên màn hình
    precision_min: float               # độ chính xác của posted_at (phút) — dùng khi so trùng video
    views: int | None = 0
    shot: str = ""

    def age_hours(self) -> float | None:
        return (datetime.now() - self.posted_at).total_seconds() / 3600 if self.posted_at else None

    def old_enough(self, hours: float | None) -> bool:
        """Đăng từ `hours` giờ trở lên (không rõ giờ đăng thì không)? hours None -> luôn False (chỉ quét)."""
        age = self.age_hours()
        return hours is not None and age is not None and age >= hours

    def as_dict(self) -> dict:
        return {"caption": self.caption, "posted_at": self.posted_at.isoformat(timespec="minutes") if self.posted_at
                else None, "posted_label": self.posted_label, "precision_min": self.precision_min,
                "views": self.views, "shot": self.shot}


def parse_count(text: str) -> int | None:
    """'0', '1,2K', '3.4 N', '579 lượt xem' -> số lượt xem (None nếu không đọc được)."""
    m = re.match(r"^\s*([\d.,]+)\s*([KMBN]?)", (text or "").replace("\xa0", " "), re.I)
    if not m:
        return None
    num = m.group(1)
    unit = m.group(2).upper()
    if unit:
        num = float(num.replace(",", "."))
        return int(num * {"K": 1e3, "N": 1e3, "M": 1e6, "B": 1e9}[unit])
    return int(re.sub(r"[.,]", "", num))


REL_TIME_RE = re.compile(r"(\d+)\s*(giây|phút|giờ|ngày|tuần|s|m|h|d|w)\b", re.I)
REL_UNIT_MIN = {"giây": 1 / 60, "s": 1 / 60, "phút": 1, "m": 1, "giờ": 60, "h": 60, "ngày": 1440, "d": 1440,
                "tuần": 10080, "w": 10080}


def parse_post_time(text: str, now: datetime | None = None) -> tuple[datetime | None, float]:
    """Giờ đăng trên trình phát TikTok: '· 11 giờ trước', '· 10-23', '· 2025-1-13' -> (giờ ước lượng, sai số phút)."""
    now = now or datetime.now()
    t = (text or "").strip(" ·•").strip()
    m = REL_TIME_RE.search(t)
    if m and ("trước" in t or "ago" in t or re.fullmatch(r"\d+\s*[smhdw]", t)):
        n, unit = int(m.group(1)), REL_UNIT_MIN[m.group(2).lower()]
        return now - timedelta(minutes=n * unit), max(1.0, unit)
    m = re.fullmatch(r"(?:(\d{4})-)?(\d{1,2})-(\d{1,2})", t)
    if m:
        try:
            d = datetime(int(m.group(1) or now.year), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None, 0
        if not m.group(1) and d > now:
            d = d.replace(year=d.year - 1)
        return d, 1440
    return None, 0


def caption_close(a: str, b: str) -> bool:
    """Phần đầu hai caption gần giống nhau (bỏ dấu; một bên có thể là OCR hoặc bị cắt '…thêm')."""
    fa, fb = (fold(re.sub(r"(…|\.\.\.)\s*(thêm|more)?\s*$", "", _norm(s))) for s in (a, b))
    n = min(len(fa), len(fb), 40)
    if n < 6:
        return fa == fb
    return difflib.SequenceMatcher(None, fa[:n], fb[:n]).ratio() >= 0.85


def same_video(a: ZeroViewVideo, b: ZeroViewVideo) -> bool:
    """Hai lần đọc (quét / lúc ẩn) có phải cùng một video: giờ đăng khớp và phần đầu caption gần giống."""
    if a.posted_at and b.posted_at:
        # "11 giờ trước" lúc quét thành "12 giờ trước" lúc ẩn: cho lệch 1,5 lần độ chính xác
        tol = max(a.precision_min, b.precision_min) * 1.5 + 2
        if abs((a.posted_at - b.posted_at).total_seconds()) / 60 > tol:
            return False
    elif a.posted_label != b.posted_label:
        return False
    return caption_close(a.caption, b.caption)


class TikTokPoster:
    APP = "tiktok"
    CAPTION_MAX: int | None = None     # ô mô tả nhận tối đa bao nhiêu ký tự (caption_len); None = không cắt trước
    GUARD_TAPS = True                  # chặn chạm vào "Nhật ký của bạn" / "Đăng" ngoài ý muốn (guard_taps)
    publish_tap = False

    def __init__(self, serial: str | None = None, debug_dir: Path = Path("debug")):
        self.serial = serial
        self.app = APPS[self.APP]
        self.pkg = self.app.package
        self.remote = hub.adb_device(serial)   # máy cắm ở hub (vd. laptop): đi qua adb server của hub
        try:
            self.d = u2.connect(self.remote or serial)
        except adbutils.AdbError as e:   # máy vừa rớt USB: báo rõ thay vì lỗi 500 khi đồng bộ
            raise StepError(f"Mất kết nối adb với máy {serial}: {e}") from e
        self.debug_dir = debug_dir
        self.pressed_publish = False   # True khi đã bấm Đăng — lỗi sau đó KHÔNG được tự thử lại (tránh đăng trùng)
        self.publish_tap = False       # True đúng lúc _compose bấm nút Đăng (mode "post"): chỉ khi đó mới được chạm "Đăng"
        if self.GUARD_TAPS and isinstance(self.d, u2.Device):
            self.guard_taps(self.d)
        self.debug_dir.mkdir(parents=True, exist_ok=True)
        self.user = self.profile_user(self.app.profile) if self.app.profile else 0

    # ---------- adb ----------
    def adb(self, *args: str, check: bool = True) -> str:
        if self.remote is not None:
            return self._adb_remote(args, check)
        cmd = ["adb"] + (["-s", self.serial] if self.serial else []) + list(args)
        r = subprocess.run(cmd, capture_output=True, text=True)
        if check and r.returncode != 0:
            raise StepError(f"adb {' '.join(args)} lỗi: {r.stderr.strip() or r.stdout.strip()}")
        return r.stdout

    def _adb_remote(self, args: tuple[str, ...], check: bool) -> str:
        """`adb shell` / `adb push` cho máy ở hub, qua adbutils (không gọi adb CLI — xem gami/hub.py)."""
        try:
            if args[0] == "shell" and len(args) == 2:
                r = self.remote.shell2(args[1], timeout=120)
                if check and r.returncode != 0:
                    raise StepError(f"adb shell {args[1]} lỗi: {r.output.strip()}")
                return r.output
            if args[0] == "push" and len(args) == 3:
                hub.push(self.remote, args[1], args[2])
                return ""
        except (adbutils.AdbError, OSError, EOFError) as e:
            raise StepError(f"adb {args[0]} qua hub lỗi: {e}")
        raise StepError(f"adb {' '.join(args)}: chưa hỗ trợ cho máy ở hub")

    def shell(self, command: str) -> str:
        return self.adb("shell", command)

    def go_home(self) -> None:
        """Về màn hình chính sau lượt đăng (worker gọi, mọi app Android: TikTok, Facebook, YouTube…) để app không
        đứng ở trước cả ngày. Máy ở hub đi qua adbutils (self.adb)."""
        self.shell("input keyevent KEYCODE_HOME")

    # ---------- hồ sơ (user) & app đang ở trước ----------
    def profiles(self) -> dict[str, tuple[int, bool]]:
        """Các hồ sơ trên máy: tên (chữ thường) -> (số user, đang chạy). Vd {"island": (10, True)}."""
        out = {}
        for m in re.finditer(r"UserInfo\{(\d+):([^:]*):[0-9a-fA-F]+\}(.*)", self.shell("pm list users")):
            out[m.group(2).strip().casefold()] = (int(m.group(1)), "running" in m.group(3))
        return out

    @staticmethod
    def match_profile(profiles: dict[str, tuple[int, bool]], profile: str) -> str | None:
        """Tên hồ sơ trên máy (khoá của `profiles()`) ứng với hồ sơ của AppSpec, vd "Island": trùng tên (không phân
        biệt hoa thường), không thì hồ sơ **duy nhất** có tên chứa chữ đó — S20 Ultra đặt tên hồ sơ công
        việc là "GamiIsland". Không có, hoặc nhiều hồ sơ cùng chứa chữ đó → None."""
        want = profile.casefold()
        if want in profiles:
            return want
        hits = [name for name in profiles if want in name]
        return hits[0] if len(hits) == 1 else None

    def profile_user(self, profile: str) -> int:
        profiles = self.profiles()
        name = self.match_profile(profiles, profile)
        if name is None:
            many = [n for n in profiles if profile.casefold() in n]
            raise StepError(f"Máy có nhiều hồ sơ cùng chứa tên {profile} ({', '.join(many)}) — đổi tên cho khác nhau"
                            if many else f"Máy không có hồ sơ {profile}")
        user, running = profiles[name]
        if not running:
            raise StepError(f"Hồ sơ {profile} đang tạm dừng — bật lại ứng dụng {profile} trên máy")
        return user

    def top(self) -> tuple[str, int, str] | None:
        """(package, user, activity) đang ở trước, đọc một lần dumpsys."""
        out = self.shell("dumpsys activity activities 2>/dev/null "
                         "| grep -m1 -E 'topResumedActivity|mResumedActivity'; true")
        m = re.search(r"ActivityRecord\{\S+ u(\d+) ([\w.]+)/([\w.$]*)", out)
        return (m.group(2), int(m.group(1)), m.group(3)) if m else None

    def foreground(self) -> tuple[str, int] | None:
        """(package, user) của activity đang ở trước. Không dùng app_current(): nó chỉ có package, mà cùng
        một app có thể nằm ở cả hồ sơ chính lẫn Island."""
        t = self.top()
        return t[:2] if t else None

    def top_activity(self) -> str:
        """Tên activity đang ở trước (vd '…setting.ui.SettingContainerActivity'), không rõ thì ''."""
        t = self.top()
        return t[2] if t else ""

    def require_app(self, step: str) -> None:
        """Dừng nếu app đang ở trước không đúng app + hồ sơ của bài (vd bản TikTok ở hồ sơ kia)."""
        fg = self.foreground()
        if fg != (self.pkg, self.user):
            now = f"{fg[0]} (user {fg[1]})" if fg else "không rõ"
            raise StepError(f"Trước khi {step}: app đang ở trước là {now}, không phải {self.app.name} "
                            f"(user {self.user})")

    def launch(self, stop: bool = False) -> None:
        """Mở app vào đúng hồ sơ bằng `am start`. Không dùng d.app_start(pkg): thiếu activity thì uiautomator2
        mở bằng monkey, mà monkey bật lại tự xoay màn hình."""
        if stop:
            self.shell(f"am force-stop --user {self.user} {self.pkg}")
        main = "-a android.intent.action.MAIN -c android.intent.category.LAUNCHER"
        out = self.shell(f"cmd package resolve-activity --brief --user {self.user} {main} {self.pkg}").split()
        comp = out[-1] if out else ""
        if not comp.startswith(self.pkg + "/"):
            raise StepError(f"Không thấy màn mở của {self.app.name} (user {self.user}) — app đang bị tắt "
                            "hoặc đóng băng? Mở app một lần trên máy")
        # quote: tên activity có thể chứa `$` (YouTube: ...Shell$HomeActivity) — shell sẽ nuốt mất
        out = self.shell(f"am start --user {self.user} {main} -f 0x10200000 -n {shlex.quote(comp)}")
        if "Error" in out:
            raise StepError(f"Không mở được {self.app.name}: {out.strip()}")

    # ---------- media ----------
    def push_video(self, video: Path, on_device: str = "") -> str:
        if on_device:       # hub đã đẩy sẵn video (Google Drive)
            if not on_device.startswith(DEVICE_DIR + "/"):
                raise StepError(f"Video trên máy phải nằm trong {DEVICE_DIR}: {on_device}")
            remote = on_device
        else:
            if not video.is_file():
                raise StepError(f"Không thấy file {video}")
            name = f"{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}{video.suffix.lower()}"
            remote = f"{DEVICE_DIR}/{name}"
            self.shell(f"mkdir -p {DEVICE_DIR}")
            self.adb("push", str(video), remote)
        # adb push giữ mtime của file gốc; đặt lại "bây giờ" để video mới nằm đầu thư viện/bộ chọn ảnh.
        self.shell(f"touch {shlex.quote(remote)}")
        self.shell("am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE "
                   f"-d {shlex.quote('file://' + remote)}")
        log.info("Đã đẩy video lên máy: %s", remote)
        return remote

    def media_uri(self, remote: str, timeout: float = 15) -> str:
        data_path = remote.replace("/sdcard/", "/storage/emulated/0/", 1)
        where = f"_data='{data_path}'"
        q = ("content query --uri content://media/external/video/media "
             f"--projection _id --where {shlex.quote(where)}")
        end = time.time() + timeout
        while time.time() < end:
            out = self.shell(q)
            if "_id=" in out:
                mid = out.split("_id=")[1].split()[0].strip(",")
                return f"content://media/external/video/media/{mid}"
            time.sleep(1)
        raise StepError(f"MediaStore chưa thấy {data_path} sau {timeout}s")

    # ---------- UI helpers ----------
    def find(self, key: str, timeout: float = 15, by: str = "text", **extra):
        """Chờ phần tử có text/description khớp một trong các biến thể của key.
        `by` có thể là text, description, descriptionStartsWith…; `extra` thêm điều kiện (vd. className)."""
        end = time.time() + timeout
        while time.time() < end:
            for label in T[key]:
                el = self.d(**{by: label}, **extra)
                if el.exists:
                    return el
            self.dismiss_popups()
            time.sleep(0.5)
        self.check_permission_dialog()
        raise StepError(f"Không thấy '{key}' {T[key]} trên màn hình")

    def check_permission_dialog(self) -> None:
        """Hộp thoại cấp quyền của Android che màn hình: người dùng phải tự chọn, script không bấm."""
        if "permissioncontroller" in (self.d.app_current().get("package") or ""):
            msg = self.d(resourceIdMatches=r".*:id/permission_message$")
            text = msg.get_text() if msg.exists else "một app đang xin quyền"
            raise StepError(f"Hộp thoại xin quyền đang che màn hình ({text}) — "
                            "hãy chọn trên điện thoại rồi chạy lại")

    def dismiss_popups(self) -> None:
        for label in DISMISS:
            el = self.d(text=label, clickable=True)
            if el.exists:
                log.info("Đóng popup: %s", label)
                el.click()
                human_pause(0.5, 1.0)
        self.deny_facebook_access()

    def deny_facebook_access(self) -> bool:
        """TikTok hỏi "Cho phép TikTok có quyền truy cập vào email và danh sách bạn bè trên Facebook…" (OK /
        Không cho phép; gặp 08–09/11/2026). Back không tắt được, hộp thoại che
        nút Hồ sơ -> "Không về được trang Hồ sơ". Chọn "Không cho phép" (giữ nguyên, không chia sẻ thêm dữ liệu).
        Chỉ bấm khi chính app này hiện cả chữ Facebook lẫn nút từ chối, để không đụng hộp thoại xin quyền khác."""
        if not any(self.d(textContains=t, packageName=self.pkg).exists for t in T["fb_access"]):
            return False
        btn = next((b for t in T["deny"]
                    if (b := self.d(text=t, className="android.widget.Button", packageName=self.pkg)).exists), None)
        if btn is None:
            return False
        log.info("%s xin xem email và bạn bè Facebook: chọn Không cho phép", self.app.name)
        btn.click()
        human_pause(0.8, 1.2)
        return True

    # ---------- chặn chạm nhầm ----------
    def guard_taps(self, dev) -> None:
        """Bọc dev.click: mọi cú chạm của uiautomator2 (`d.click(x, y)`, `d(...).click()`, xpath) đều đi qua đây.
        Không bao giờ chạm vào nút "Nhật ký của bạn" (đăng thẳng lên Nhật ký) hay "Đăng" ngoài lúc _compose bấm
        Đăng có chủ ý — cú chạm rơi vào đó thì dừng bằng StepError.
        Ca 08/11/2026 (Studio): màn sửa video của lần lỗi trước hiện lại đúng lúc Gami đi
        về tab; nút "Nhật ký của bạn" nằm ngay chỗ thanh tab dưới cùng, bị chạm, bài lên công khai."""
        raw = vars(dev).get("_gami_raw_click") or dev.click

        def click(x, y):
            self.check_tap(x, y, dev)
            return raw(x, y)

        dev._gami_raw_click = raw
        dev.click = click

    def check_tap(self, x, y, dev=None) -> None:
        dev = dev if dev is not None else self.d
        if (0 < x < 1) or (0 < y < 1):          # toạ độ tương đối, như uiautomator2 nhận
            w, h = dev.window_size()
            x, y = (x * w if 0 < x < 1 else x), (y * h if 0 < y < 1 else y)
        for label, (x1, y1, x2, y2) in self.no_tap_zones(dev):
            if x1 <= x <= x2 and y1 <= y <= y2:
                log.error("Chặn cú chạm (%d, %d): rơi vào nút %r [%d,%d][%d,%d]", x, y, label, x1, y1, x2, y2)
                raise StepError(f"Đã chặn một cú chạm vào nút {label!r} — Gami không bấm nút này "
                                "(màn hình vừa đổi ngay trước cú chạm?)")

    def no_tap_zones(self, dev=None) -> list[tuple[str, tuple[int, int, int, int]]]:
        """Vùng cấm chạm đang có trên màn (xem no_tap_zones). Hỏi trước bằng một selector, chỉ dump cây giao diện
        khi màn có nhãn cần chặn (trình sửa video, màn Đăng)."""
        dev = dev if dev is not None else self.d
        labels = T["your_story"] + ([] if self.publish_tap else T["post"])
        sel = dev(textMatches=any_text_re(labels), packageName=self.pkg)
        if not sel.exists:
            return []
        try:
            return no_tap_zones(dev.dump_hierarchy(compressed=False), self.pkg, allow_post=self.publish_tap)
        except Exception as e:     # dump bị ngắt khi màn đang vẽ: lấy khung chữ, nới rộng (ảnh đại diện bên trái chữ)
            log.debug("Không dump được cây giao diện để chặn chạm: %s", e)
        zones = []
        for el in sel:
            try:
                info = el.info
            except Exception:
                continue
            b, text = info["bounds"], (info.get("text") or "").strip()
            pad = (220, 50, 50, 50) if text in T["your_story"] else (20, 20, 20, 20)
            zones.append((text, (b["left"] - pad[0], b["top"] - pad[1], b["right"] + pad[2], b["bottom"] + pad[3])))
        return zones

    def dismiss_swipe_hint(self) -> bool:
        if not any(self.d(text=t, packageName=self.pkg).exists for t in T["swipe_hint"]):
            return False
        w, h = self.d.window_size()
        self.d.swipe(w // 2, int(h * 0.75), w // 2, int(h * 0.3), duration=0.3)
        log.info("Tắt hướng dẫn 'Vuốt lên để xem thêm' của %s", self.app.name)
        human_pause(1.5, 2.5)
        return True

    def check_logged_in(self) -> None:
        if any(self.d(text=t, packageName=self.pkg).exists for t in T["login_sheet"]):
            raise StepError(f"{self.app.name} chưa đăng nhập tài khoản nào — đăng nhập trên máy rồi đồng bộ lại")

    def snapshot(self, tag: str) -> Path:
        path = self.debug_dir / f"{time.strftime('%Y%m%d_%H%M%S')}_{tag}"
        img = self.d.screenshot()
        img.thumbnail((700, 900))
        img.save(path.with_suffix(".png"))
        try:
            path.with_suffix(".xml").write_text(self.d.dump_hierarchy(compressed=True))
        except Exception as e:  # trang có animation nặng đôi khi làm dump bị ngắt
            log.debug("Không dump được cây giao diện: %s", e)
        return path.with_suffix(".png")

    # ---------- steps ----------
    def open_share(self, uri: str, mime: str = "video/mp4") -> None:
        self.d.screen_on()
        data = ""
        if self.user != 0:
            # Video nằm trong MediaStore của hồ sơ chính (adb không ghi được bộ nhớ của Island): gửi URI kèm số
            # hồ sơ, như bảng chia sẻ của Android làm khi chia sẻ sang hồ sơ công việc. URI phải có cả ở data (-d):
            # `am start` chỉ cấp quyền đọc tạm cho data, không cho extra STREAM; thiếu quyền thì app ở hồ sơ kia
            # bị chặn đọc (INTERACT_ACROSS_USERS) và đóng màn chia sẻ ngay.
            uri = uri.replace("content://", "content://0@", 1)
            data = f"-d {shlex.quote(uri)} "
        # 0x10008000 = NEW_TASK | CLEAR_TASK: bỏ màn hình soạn bài dở dang của lần trước.
        self.shell(
            f"am start --user {self.user} -a android.intent.action.SEND -t {mime} {data}-f 0x10008000 "
            f"--eu android.intent.extra.STREAM {shlex.quote(uri)} --grant-read-uri-permission "
            f"-n {self.pkg}/{self.app.share_activity}"
        )

    def pick_video_share(self) -> None:
        """Bảng 'Chia sẻ lên TikTok' -> chọn 'Video' (không chọn 'Tin nhắn')."""
        self.find("share_sheet", timeout=20)
        human_pause()
        self.find("video").click()
        log.info("Đã chọn chia sẻ dạng Video")

    def confirm_dialogs(self, job: PostJob) -> None:
        """Hộp thoại hỏi lại sau khi bấm Đăng. Chỉ xác nhận khi đúng ý lệnh đăng."""
        if job.visibility == "private" and any(self.d(textStartsWith=t).exists for t in T["private_confirm"]):
            ok = next((self.d(text=t, className="android.widget.Button") for t in T["confirm"]
                       if self.d(text=t, className="android.widget.Button").exists), None)
            if ok is not None:
                log.info("Xác nhận bài chỉ mình bạn xem")
                ok.click()
                human_pause(1.0, 1.5)

    def set_caption(self, caption: str) -> None:
        """Dán caption từ clipboard (như người dùng dán). Không dùng set_text: Studio chỉ hiển thị chữ
        gán bằng set_text chứ không ghi nhận, khi ô mất focus chữ bị xoá và bài lên không có mô tả."""
        box = self.d(className="android.widget.EditText")
        if not box.wait(timeout=20):
            raise StepError("Không thấy ô mô tả")
        box.click()
        human_pause(0.4, 0.9)
        # Dấu cách cuối đóng hashtag/mention đang gõ dở, để bảng gợi ý không bật lên che các nút bên dưới
        # (Studio từng thay "#gami" bằng gợi ý "#gamis").
        self.d.clipboard = caption.rstrip() + " "
        self.d.jsonrpc.pasteClipboard()
        human_pause()
        self.d.press("back")  # ẩn bàn phím
        human_pause(0.5, 1.0)
        self.check_caption(caption)

    def check_caption(self, caption: str) -> None:
        """Đọc lại ô mô tả; sai thì dừng (gọi cả ngay trước khi bấm Đăng)."""
        box = self.d(className="android.widget.EditText")
        got = (box.get_text() if box.exists else "") or ""
        have, want = _norm(got), _norm(caption)
        if have == want:
            return
        if have and want.startswith(have):
            # Ô mô tả có giới hạn ký tự (Lite hiện "Đã vượt quá giới hạn ký tự"), chỉ giữ phần đầu
            raise CaptionCutError(f"{self.app.name} cắt mô tả còn {caption_len(have)}/{caption_len(want)} ký tự "
                                  f"(giới hạn ký tự của ô mô tả) — rút gọn mô tả rồi hẹn lại. Thực tế {got!r}")
        raise StepError(f"Mô tả không khớp. Mong muốn {caption!r}, thực tế {got!r}")

    def fit_caption(self, caption: str) -> str:
        """Caption dài quá CAPTION_MAX của app thì cắt trước (giữ hashtag cuối), ghi chú vào caption_note."""
        full = caption_len(caption.strip())
        if not self.CAPTION_MAX or full <= self.CAPTION_MAX:
            return caption
        short = shorten_caption(caption, self.CAPTION_MAX)
        self.caption_note = (f"Mô tả cắt còn {caption_len(short)}/{full} ký tự "
                             f"({self.app.name} nhận tối đa {self.CAPTION_MAX})")
        log.info("%s: %r", self.caption_note, short)
        return short

    def set_visibility(self, visibility: str) -> None:
        self.find("visibility_row", by="description").click()
        human_pause()
        option = self.find(f"vis_{visibility}", by="descriptionStartsWith")
        option.click()
        human_pause()
        # Sheet đôi khi tự đóng sau khi chọn; nếu chưa thì đóng bằng back.
        if any(self.d(text=t).exists for t in T["vis_sheet"]):
            self.d.press("back")
            human_pause(0.5, 1.0)

    def accept_ai_prompt(self) -> None:
        """Studio: bảng "Gắn nhãn nội dung do AI tạo" — bấm "Bật" (chỉ bật nhãn, không đăng)."""
        if not any(self.d(text=t).exists for t in T["ai_label_prompt"]):
            return
        btn = next((self.d(text=t, className="android.widget.Button") for t in T["ai_label_enable"]
                    if self.d(text=t, className="android.widget.Button").exists), None)
        if btn is not None:
            log.info("Bảng nhắc nhãn AI: bấm %s", T["ai_label_enable"][0])
            btn.click()
            human_pause(1.5, 2.0)

    def _ai_switch(self):
        """Công tắc "Nội dung do AI tạo" (Lite/TikTok: android.widget.Switch; Studio: cả hàng là phần tử checkable)."""
        return next((self.d(descriptionStartsWith=t, checkable=True) for t in T["ai_label"]
                     if self.d(descriptionStartsWith=t, checkable=True).exists), None)

    def _ai_ok(self) -> None:
        """Bảng giải thích nhãn AI (lần đầu bật): bấm "Đã hiểu"."""
        ok = next((self.d(text=t, className="android.widget.Button") for t in T["ai_label_ok"]
                   if self.d(text=t, className="android.widget.Button").exists), None)
        if ok is not None:
            ok.click()
            human_pause(1.0, 1.5)

    @staticmethod
    def _checked(sw) -> bool | None:
        """Trạng thái công tắc; None khi công tắc vừa bị che / mất khỏi cây giao diện (bảng hiện đè lên)."""
        try:
            return bool(sw.info["checked"])
        except u2.UiObjectNotFoundError:
            return None

    def set_ai_label(self) -> None:
        """Bật công tắc "Nội dung do AI tạo" trong "Tùy chọn khác" rồi quay lại màn Đăng.
        Lần đầu bật, TikTok hiện bảng giải thích nhãn AI (chỉ có nút "Đã hiểu"). Studio còn có bảng mời gắn nhãn
        ("Bật" / "Để sau"), có khi hiện muộn, đúng lúc vừa thấy công tắc (08/11/2026): bảng che công tắc
        nên đọc công tắc báo UiObjectNotFoundError -> xử lý bảng rồi tìm lại công tắc."""
        self.find("more_options_row", by="description").click()
        human_pause(1.5, 2.5)
        for attempt in range(3):
            sw = None
            for _ in range(4):
                self.accept_ai_prompt()
                self._ai_ok()
                sw = self._ai_switch()
                if sw is not None:
                    break
                self.d.swipe_ext("up", scale=0.5)
                human_pause(0.8, 1.2)
            if sw is None:
                self.d.press("back")
                raise StepError(f"Không thấy công tắc {T['ai_label'][0]!r} trong {T['more_options'][0]!r}")
            checked = self._checked(sw)
            if checked is False:
                try:
                    sw.click()
                except u2.UiObjectNotFoundError:
                    checked = None
                else:
                    human_pause(1.5, 2.0)
                    self._ai_ok()
                    checked = self._checked(sw)
                    if checked is False:
                        self.d.press("back")
                        raise StepError(f"Bật {T['ai_label'][0]!r} không ăn")
            if checked:
                break
            log.info("Công tắc %r bị che (bảng nhắc nhãn AI hiện muộn?): xử lý bảng rồi tìm lại (lần %d)",
                     T["ai_label"][0], attempt + 1)
            human_pause(1.0, 1.5)
        else:
            self.d.press("back")
            raise StepError(f"Công tắc {T['ai_label'][0]!r} cứ bị bảng khác che, chưa bật được")
        log.info("Đã bật nhãn %s", T["ai_label"][0])
        self.d.press("back")
        human_pause(1.0, 1.5)
        self.find("more_options_row", by="description", timeout=8)   # đã về màn Đăng

    def run(self, job: PostJob) -> PostResult:
        self.pressed_publish = False
        self.sound_note = ""           # ghi chú về nhạc (vd không thấy nhạc nên giữ âm gốc), worker ghi vào bài
        self.caption_note = ""         # caption bị cắt cho vừa ô mô tả: ghi vào detail của kết quả
        caption = self.fit_caption(job.caption)
        if job.account and job.check_account:
            self.ensure_app()
            self.switch_account(job.account)
        elif job.account:
            log.info("%s chỉ có tài khoản @%s: bỏ qua bước kiểm tra tài khoản", self.app.name, job.account)

        remote = self.push_video(job.video, job.device_video)
        uri = self.media_uri(remote)
        log.info("Media URI: %s", uri)

        mime = "video/quicktime" if job.video.suffix.lower() == ".mov" else "video/mp4"
        self.open_share(uri, mime)
        try:
            res = self._compose(job, caption, remote, uri)
        except Exception as e:
            if not self.pressed_publish:
                # Chụp màn lỗi trước (worker lấy ảnh này qua e.screenshot), rồi thoát màn soạn bài dở để lần sau
                # bắt đầu sạch
                try:
                    e.screenshot = self.snapshot("error")
                except Exception as e2:
                    log.debug("Không chụp được màn lỗi: %s", e2)
                self.abandon()
            raise
        if self.caption_note:
            res.detail = " · ".join(x for x in (self.caption_note, res.detail) if x)
        return res

    def _in_composer(self) -> bool:
        """App đang ở màn soạn bài (trình sửa video / màn Đăng). Mặc định không biết (LitePoster, StudioPoster có)."""
        return False

    def abandon(self) -> None:
        """Lỗi trước khi bấm Đăng: thoát màn soạn bài. Mặc định không làm gì (LitePoster, StudioPoster có làm)."""

    def _compose(self, job: PostJob, caption: str, remote: str, uri: str) -> PostResult:
        self.pick_video_share()

        self.find("next", timeout=30)
        human_pause(1.5, 3.0)  # để video load xong trong editor
        if job.sound:
            from .tiktok_sound import SOUND_APPS, SoundError, apply_sound
            if self.APP not in SOUND_APPS:
                raise SoundError(f"Chưa hỗ trợ chọn nhạc trên {self.app.name}")
            self.require_app("chọn nhạc")
            self.sound_note = apply_sound(self, job.sound)
        self.require_app("bấm Tiếp")
        self.find("next").click()
        log.info("Đã bấm Tiếp")

        self.set_caption(caption)
        log.info("Đã điền mô tả")

        if job.visibility:
            self.set_visibility(job.visibility)
            log.info("Đã đặt quyền xem: %s", job.visibility)

        if job.ai_label:
            self.set_ai_label()

        if job.mode == "stop":
            shot = self.snapshot("ready")
            log.info("Dừng trước khi đăng. Ảnh màn hình: %s", shot)
            return PostResult("ready", shot, remote)

        self.check_caption(caption)
        btn = self.find("post" if job.mode == "post" else "draft", className="android.widget.Button")
        human_pause()
        self.require_app("bấm " + ("Đăng" if job.mode == "post" else "Nháp"))
        self.pressed_publish = True
        self.publish_tap = job.mode == "post"       # chỉ cú chạm này được rơi vào nút Đăng
        try:
            btn.click()
        finally:
            self.publish_tap = False
        log.info("Đã bấm %s", "Đăng" if job.mode == "post" else "Nháp")

        # Rời màn hình soạn bài = app đã nhận lệnh (upload chạy nền trong app).
        # Phải mất cả ô mô tả lẫn nút Đăng: hộp thoại xác nhận cũng che ô mô tả.
        end = time.time() + 30
        while True:
            human_pause(1.0, 1.5)
            self.dismiss_popups()
            self.confirm_dialogs(job)
            if (not self.d(className="android.widget.EditText").exists
                    and not any(self.d(text=t, className="android.widget.Button").exists for t in T["post"])):
                break
            if time.time() > end:
                shot = self.snapshot(job.mode + "_stuck")
                raise StepError(f"Vẫn ở màn hình soạn bài sau 30s, xem {shot}")
        shot = self.snapshot(job.mode + "_done")
        log.info("TikTok đã nhận lệnh. Ảnh màn hình: %s", shot)

        if job.mode == "draft":
            return PostResult("drafted", shot, remote)
        if not job.verify:
            return PostResult("posted", shot, remote)

        ok, detail, shot = self.verify_post(caption, job.visibility)
        if ok:
            log.info("Đã xác nhận bài trên hồ sơ: %s", detail)
            if job.cleanup:
                self.delete_remote(uri, remote)
            return PostResult("verified", shot, remote, detail)
        log.warning("Chưa thấy bài trên hồ sơ: %s", detail)
        return PostResult("unverified", shot, remote, detail)

    # ---------- kiểm tra sau khi đăng ----------
    def go_profile(self) -> None:
        for _ in range(5):
            self.ensure_app()   # back có thể thoát ra app khác — kể cả bản cùng app ở hồ sơ kia
            if self.dismiss_swipe_hint():
                continue
            nav = next((self.d(description=t) for t in T["nav_profile"]
                        if self.d(description=t).exists), None)
            if nav is not None:
                nav.click()
                human_pause(2.0, 3.0)
                self.deny_facebook_access()     # hộp thoại Facebook hay bật lên ngay khi vào hồ sơ, che @username
                self.check_logged_in()
                self._profile_to_top()
                return
            self.dismiss_popups()
            self.d.press("back")
            human_pause(0.8, 1.2)
        raise StepError("Không về được trang Hồ sơ")

    def _profile_to_top(self) -> None:
        """Hồ sơ giữ chỗ đã cuộn lần trước (vd sau khi quét lưới): kéo về đầu, chỗ có @username và hàng tab."""
        w, h = self.d.window_size()
        for _ in range(20):     # lưới dài (vài chục video): kéo nhanh cho trôi quán tính
            if self.d(textStartsWith="@", packageName=self.pkg).exists:
                return
            self.d.swipe(w // 2, int(h * 0.3), w // 2, int(h * 0.85), 0.12)
            human_pause(0.6, 0.9)

    def grid_tiles(self) -> list[tuple[int, int]]:
        """Toạ độ các ô video đang hiện trên lưới hồ sơ, theo thứ tự hiển thị."""
        return [(x, y) for x, y, _ in self.grid_items()]

    def grid_items(self) -> list[tuple[int, int, str]]:
        """(x, y, số lượt xem) của các ô video đang hiện trên lưới hồ sơ; (x, y) là chỗ chạm để mở video.

        Neo vào `tv_play_count` (id không bị làm rối). Ô nháp không có lượt xem nên tự bị bỏ qua.
        """
        root = etree.fromstring(self.d.dump_hierarchy(compressed=False).encode())
        width = self.d.info["displayWidth"]
        tiles = []
        for n in root.iter("node"):
            if not n.get("resource-id", "").endswith(":id/tv_play_count"):
                continue
            if n.get("visible-to-user") == "false":
                continue
            x1, y1, x2, y2 = map(int, re.findall(r"\d+", n.get("bounds")))
            if x1 < 0 or x1 >= width:
                continue  # thuộc tab đang ẩn trong ViewPager
            tiles.append((y1, x1, x1 + 120, y1 - 250, n.get("text") or ""))
        return [(x, y, text) for _, _, x, y, text in sorted(tiles)]

    def verify_post(self, caption: str, visibility: str | None,
                    timeout: float = 180, check_first: int = 3) -> tuple[bool, str, Path]:
        """Vào hồ sơ, mở vài ô đầu của tab tương ứng, tìm bài có đúng caption."""
        tab_key = "tab_private" if visibility == "private" else "tab_public"
        end = time.time() + timeout
        seen: list[str] = []
        while True:
            self.go_profile()
            tab = next((self.d(description=t) for t in T[tab_key] if self.d(description=t).exists), None)
            if tab is None:
                raise StepError(f"Không thấy tab {T[tab_key]} trên hồ sơ")
            tab.click()
            human_pause(1.5, 2.5)

            for x, y in self.grid_tiles()[:check_first]:
                self.d.click(x, y)
                desc = self.d(resourceIdMatches=r".*:id/desc$")
                text = desc.get_text() if desc.wait(timeout=8) else ""
                seen.append(text)
                if text and caption_matches(text, caption):
                    shot = self.snapshot("verified")
                    self.d.press("back")
                    return True, f"thấy ở tab {T[tab_key][0]}: {text!r}", shot
                self.d.press("back")
                human_pause(1.0, 1.5)

            if time.time() > end:
                break
            log.info("Chưa thấy bài (có thể đang upload), thử lại sau 15s")
            time.sleep(15)
        shot = self.snapshot("unverified")
        return False, f"sau {timeout:.0f}s không thấy; caption các ô đã mở: {seen[-check_first:]}", shot

    def delete_remote(self, uri: str, remote: str) -> None:
        """Xoá bản video script đã đẩy lên máy (chỉ file trong DEVICE_DIR)."""
        if not remote.startswith(DEVICE_DIR + "/"):
            return
        self.shell(f"content delete --uri {shlex.quote(uri)}")
        self.shell(f"rm -f {shlex.quote(remote)}")
        log.info("Đã xoá file tạm trên máy: %s", remote)

    # ---------- video 0 lượt xem: quét (chỉ đọc) và ẩn (chuyển sang "Chỉ bạn") ----------
    def ocr_screen(self) -> list[tuple[int, int, int, int, str]]:
        path = self.debug_dir / "_ocr.png"
        self.d.screenshot().save(path)
        return ocr_boxes(path)

    def _open_public_grid(self) -> None:
        self.go_profile()
        tab = next((self.d(description=t) for t in T["tab_public"] if self.d(description=t).exists), None)
        if tab is None:
            raise StepError(f"Không thấy tab {T['tab_public']} trên hồ sơ")
        tab.click()
        human_pause(1.5, 2.5)

    def _player_video(self) -> ZeroViewVideo | None:
        """Video đang mở trong trình phát của app TikTok: caption, giờ đăng, lượt xem."""
        desc = self.d(resourceIdMatches=r".*:id/desc$", packageName=self.pkg)
        if not desc.wait(timeout=8):
            return None
        posted = self.d(resourceIdMatches=r".*:id/tv_post_time$", packageName=self.pkg)
        label = (posted.get_text() if posted.exists else "").strip(" ·")
        when, precision = parse_post_time(label)
        views = self.d(resourceIdMatches=r".*:id/view_entrance_text$", packageName=self.pkg)
        return ZeroViewVideo(_norm(desc.get_text() or ""), when, label, precision,
                             parse_count(views.get_text()) if views.exists else None)

    def _each_zero_video(self, max_scrolls: int = 40):
        """Lần lượt mở các ô 0 lượt xem ở tab Video (công khai) của hồ sơ, yield ZeroViewVideo khi trình phát đang
        mở video đó; bên gọi dùng xong thì để nguyên trình phát (hàm này tự back về lưới). Lưới đổi sau khi back
        (video vừa ẩn rời tab công khai) thì đọc lại màn đó từ đầu, nên một video có thể được yield nhiều lần."""
        self._open_public_grid()
        w, h = self.d.window_size()
        last = None
        for _ in range(max_scrolls):
            items = self.grid_items()
            i = rereads = 0
            while i < len(items):
                x, y, text = items[i]
                i += 1
                if parse_count(text) != 0 or y < h * 0.15:   # ô bị che dưới thanh tab dính ở đầu màn
                    continue
                self.d.click(x, y)
                human_pause(2.0, 3.0)
                video = self._player_video()
                if video is not None:
                    yield video
                self.d.press("back")
                human_pause(1.0, 1.5)
                now = self.grid_items()
                if not now:
                    raise StepError("Rời trình phát xong không còn ở lưới hồ sơ")
                if now != items:
                    if rereads >= 10:
                        raise StepError("Lưới hồ sơ cứ đổi sau mỗi lần mở video — dừng cho chắc")
                    items, i, rereads = now, 0, rereads + 1
            sig = [(y, t) for _, y, t in items]
            if sig == last:   # kéo không đi nữa: hết lưới
                return
            last = sig
            self.d.swipe(w // 2, int(h * 0.8), w // 2, int(h * 0.35), 0.3)
            human_pause(1.2, 1.8)

    def zero_views(self, on_video, hide_after: float | None = None) -> None:
        """Quét các video công khai 0 lượt xem của tài khoản đang mở; hide_after (giờ) thì ẩn luôn (quyền xem
        "Chỉ bạn") video đăng từ chừng ấy giờ trở lên. Không xoá gì.

        on_video(video, kết quả) báo từng video tìm thấy: None = để nguyên (chỉ quét, còn mới hoặc không rõ giờ
        đăng), (chi tiết, ảnh) = đã ẩn, StepError = ẩn lỗi (rồi dừng cả lượt).

        Ẩn xong, lưới dồn ô lên nhưng có độ trễ (Lite): video kế tiếp trượt vào ô vừa duyệt và bị bỏ qua. Nên vòng
        nào có ẩn thì duyệt lại lưới từ đầu, tới khi một vòng không ẩn gì."""
        seen: list[ZeroViewVideo] = []
        for _ in range(6):
            hid = False
            for video in self._each_zero_video():
                if video.views not in (0, None) or any(same_video(video, s) for s in seen):
                    continue
                seen.append(video)
                video.shot = str(self.snapshot("zeroview"))
                log.info("Video 0 lượt xem: %s · %s", video.posted_label, video.caption[:60])
                if not video.old_enough(hide_after):
                    on_video(video, None)
                    continue
                try:
                    res = self.make_private_in_player()
                except StepError as e:
                    on_video(video, e)
                    raise
                on_video(video, res)
                hid = True
            if not hid:
                return
            log.info("Duyệt lại lưới từ đầu: có thể còn video bị trượt chỗ sau khi ẩn")
        raise StepError("Đã duyệt lại lưới 6 vòng mà vẫn còn video để ẩn — chạy lại lần nữa")

    def _open_privacy_sheet(self) -> None:
        """Trình phát -> "Cài đặt quyền riêng tư". App TikTok có nút này ngay dưới video; Studio phải mở
        "Chia sẻ video" (nút "...") trước."""
        btn = next((self.d(text=t, packageName=self.pkg) for t in T["privacy_settings"]
                    if self.d(text=t, packageName=self.pkg).exists), None)
        if btn is None:
            share = next((self.d(descriptionStartsWith=t, packageName=self.pkg) for t in T["share_video"]
                          if self.d(descriptionStartsWith=t, packageName=self.pkg).exists), None)
            if share is None:
                raise StepError("Không thấy nút Chia sẻ / Cài đặt quyền riêng tư trên trình phát")
            share.click()
            human_pause(1.5, 2.0)
            btn = self.find("privacy_settings", by="description", timeout=8)
        btn.click()
        human_pause(1.5, 2.5)

    def _private_option(self, timeout: float = 8) -> tuple[tuple[int, int], bool]:
        """Dòng "Chỉ bạn" trong sheet "Ai có thể xem video này": (chỗ chạm, đang được chọn?)."""
        end = time.time() + timeout
        while True:
            root = etree.fromstring(self.d.dump_hierarchy(compressed=False).encode())
            nodes = [n for n in root.iter("node") if n.get("package") == self.pkg]
            label = next((n for n in nodes if (n.get("text") or "").strip() in T["vis_private_row"]), None)
            if label is not None:
                x1, y1, x2, y2 = map(int, re.findall(r"\d+", label.get("bounds")))
                for n in nodes:
                    if not n.get("class", "").endswith("RadioButton"):
                        continue
                    _, r1, _, r2 = map(int, re.findall(r"\d+", n.get("bounds")))
                    if y1 - 40 <= (r1 + r2) // 2 <= y2 + 40:
                        return ((x1 + x2) // 2, (y1 + y2) // 2), n.get("checked") == "true"
            if time.time() > end:
                raise StepError(f"Không thấy lựa chọn {T['vis_private_row'][0]!r} trong Cài đặt quyền riêng tư")
            time.sleep(0.5)

    def _close_sheet(self) -> None:
        close = next((self.d(description=t, packageName=self.pkg) for t in T["close"]
                      if self.d(description=t, packageName=self.pkg).exists), None)
        if close is not None:
            close.click()
        else:
            self.d.press("back")
        human_pause(1.0, 1.5)

    def make_private_in_player(self) -> tuple[str, Path]:
        """Video đang mở trong trình phát -> quyền xem "Chỉ bạn", rồi mở lại sheet kiểm tra đã lưu."""
        self._open_privacy_sheet()
        pos, checked = self._private_option()
        if checked:
            shot = self.snapshot("hide_already")
            self._close_sheet()
            return "video đã ở chế độ Chỉ bạn từ trước", shot
        self.require_app("đổi quyền xem")
        self.d.click(*pos)
        log.info("Đã chọn %s", T["vis_private_row"][0])
        human_pause(2.0, 3.0)
        try:
            _, checked = self._private_option(timeout=5)
        except StepError:
            shot = self.snapshot("hide_after_tap")
            raise StepError(f"Chọn {T['vis_private_row'][0]!r} xong không còn thấy sheet quyền riêng tư "
                            f"(có hộp thoại lạ?) — xem {shot.name}") from None
        if not checked:
            shot = self.snapshot("hide_not_checked")
            self._close_sheet()
            raise StepError(f"Chạm {T['vis_private_row'][0]!r} không ăn (ảnh {shot.name})")
        self._close_sheet()
        # Kiểm tra lại: đóng rồi mở sheet lần nữa xem "Chỉ bạn" có được giữ không.
        self._open_privacy_sheet()
        _, checked = self._private_option()
        shot = self.snapshot("hidden")
        self._close_sheet()
        if not checked:
            raise StepError(f"Mở lại Cài đặt quyền riêng tư thì {T['vis_private_row'][0]!r} chưa được chọn "
                            f"(ảnh {shot.name})")
        log.info("Đã chuyển video sang %s", T["vis_private_row"][0])
        return f"đã chuyển sang {T['vis_private_row'][0]} (mở lại Cài đặt quyền riêng tư: đang chọn " \
               f"{T['vis_private_row'][0]})", shot

    # ---------- tài khoản ----------
    def ensure_app(self) -> None:
        """Mở app (đúng hồ sơ) nếu app đó chưa ở trước. Hộp thoại xin quyền của chính app thì để nguyên."""
        def here() -> bool:
            fg = self.foreground()
            return fg is not None and fg[1] == self.user and (fg[0] == self.pkg or "permissioncontroller" in fg[0])
        if here():
            return
        self.launch()
        human_pause(4.0, 6.0)
        end = time.time() + 10
        while not here():
            if time.time() > end:
                self.require_app(f"dùng {self.app.name}")   # báo app nào đang chắn
            time.sleep(1)

    def current_account(self) -> str:
        self.go_profile()
        handle = self.d(textStartsWith="@", packageName=self.pkg)
        if not handle.wait(timeout=10):
            shot = self.snapshot("no_handle")
            raise StepError(f"Không đọc được @username trên hồ sơ của {self.app.name} (ảnh: {shot.name})")
        return handle.get_text().lstrip("@").strip()

    def _open_switcher(self) -> None:
        self.go_profile()
        handle = self.d(textStartsWith="@", packageName=self.pkg)
        if not handle.wait(timeout=10):
            raise StepError("Không thấy @username trên hồ sơ")
        b = handle.info["bounds"]
        # Tên hiển thị (có mũi tên ⌄) nằm ngay trên @username; chạm vào đó mở trình chuyển tài khoản.
        self.d.click((b["left"] + b["right"]) // 2, b["top"] - 30)
        self.find("switch_title", timeout=8)
        human_pause(0.8, 1.2)

    def _close_switcher(self) -> None:
        close = next((self.d(description=t) for t in T["close"] if self.d(description=t).exists), None)
        if close is not None:
            close.click()
        else:
            self.d.press("back")
        human_pause(0.6, 1.0)

    def list_accounts(self) -> tuple[list[str], str]:
        """Các tài khoản đã đăng nhập trong TikTok trên máy, và tài khoản đang dùng."""
        current = self.current_account()
        self._open_switcher()
        title = self.find("switch_title")
        top = title.info["bounds"]["bottom"]
        skip = set(T["add_account"] + T["close"] + T["switch_title"])
        names = []
        for el in self.d(className="android.widget.Button", packageName=self.pkg):
            desc = (el.info.get("contentDescription") or "").strip()
            if desc and desc not in skip and el.info["bounds"]["top"] > top and desc not in names:
                names.append(desc)
        self._close_switcher()
        return names, current

    def switch_account(self, username: str) -> None:
        username = username.lstrip("@")
        if self.current_account() == username:
            log.info("Đang dùng sẵn tài khoản @%s", username)
            return
        self._open_switcher()
        target = self.d(description=username, packageName=self.pkg)
        if not target.exists:
            self._close_switcher()
            raise StepError(f"Tài khoản @{username} chưa đăng nhập trong {self.app.name} trên máy này")
        target.click()
        log.info("Chuyển sang @%s", username)
        human_pause(4.0, 6.0)
        self.dismiss_popups()
        now = self.current_account()
        if now != username:
            raise StepError(f"Chuyển tài khoản thất bại: đang là @{now}, cần @{username}")


# ---------------------------------------------------------------------------
# TikTok Studio
# ---------------------------------------------------------------------------

OCR_BIN = Path(__file__).resolve().parent.parent / "tools" / "ocr"
# Dòng giờ dưới caption: "9/20 8:04 PM", bài hôm nay chỉ có "2:29 AM", có thể kèm "· Chỉ mình bạn".
DATE_RE = re.compile(r"^(?:(\d{1,2})/(\d{1,2})\s+)?(\d{1,2}):(\d{2})\s*([AP]M)\b", re.I)

T.update({
    "studio_nav_manage": ["Quản lý", "Manage"],
    "studio_nav_home": ["Trang chủ", "Home"],
    "studio_settings": ["Cài đặt và quyền riêng tư", "Settings and privacy"],
    "check_mark": ["Dấu kiểm", "Checkmark"],
    "studio_edit_profile": ["Sửa hồ sơ", "Edit profile"],
    # Hộp thoại / menu khi bỏ dở trình sửa video. "Bỏ" trước: có hộp thoại dùng "Hủy bỏ" theo nghĩa "ở lại".
    "studio_discard": ["Bỏ", "Hủy bỏ", "Discard"],
})
# Activity của luồng soạn bài (chia sẻ vào app -> trình sửa video -> màn Đăng). Tên activity soạn bài của Studio chưa
# đo được (không export nên `dumpsys package` không liệt kê): nhận theo tên gói như TikTok/Lite, cộng thêm dấu hiệu trên
# màn hình (StudioPoster._composer_marks).
COMPOSER_ACTIVITY_RE = re.compile(r"\.(?:creativetool|shortvideo|cut_ui_impl)\.|SystemShareActivity|Publish", re.I)
# Màn Sửa hồ sơ của Studio: nút "TikTok ID, <username>" và dòng "tiktok.com/@<username>".
# Cả dòng phải là link hồ sơ (tiểu sử có thể chứa link @ người khác).
STUDIO_ID_RE = re.compile(r"^(?:https?://)?(?:www\.)?tiktok\.com/@([\w.]+)/?$")
STUDIO_ID_DESC_RE = re.compile(r"^TikTok ID(?:\s*[,:]\s*|\s+)@?([\w.]+)$", re.I)


def studio_tiktok_id(xml: str, pkg: str) -> str | None:
    """TikTok ID trong cây giao diện màn Sửa hồ sơ của Studio: nút "TikTok ID, <username>",
    dự phòng là dòng "tiktok.com/@<username>". Không thấy thì None."""
    nodes = [n for n in etree.fromstring(xml.encode()).iter("node") if n.get("package") == pkg]
    for rx, attrs in ((STUDIO_ID_DESC_RE, ("content-desc", "text")), (STUDIO_ID_RE, ("text", "content-desc"))):
        for n in nodes:
            for attr in attrs:
                m = rx.match((n.get(attr) or "").strip())
                if m:
                    return m.group(1)
    return None


def fold(text: str) -> str:
    """Bỏ dấu, chữ thường, chỉ giữ chữ + số — để so caption với chữ OCR."""
    text = unicodedata.normalize("NFD", text.replace("đ", "d").replace("Đ", "D"))
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]", "", text.lower())


# Vision đọc nhầm chữ Latin thành chữ Kirin trông giống hệt ("Тiếр"), kể cả chữ có dấu ("Tiếp" -> "Tiёp").
_OCR_LATIN = str.maketrans("АВСЕНІКМОРТХУаеорсуіхѕј", "ABCEHIKMOPTXYaeopcyixsj")
OCR_FUZZY_MIN = 7       # nhãn ngắn hơn (sau ocr_fold) phải khớp đúng ("Chỉ bạn" không được khớp "cho bạn")
OCR_JUNK = 2            # icon đứng trước nhãn hay bị đọc thành 1–2 ký tự rác ("2 Chi minh ban")


def ocr_fold(text: str) -> str:
    """fold() cho chữ OCR, chịu lỗi đọc dấu của Vision. macOS dưới 14 (vd. Ventura) không có OCR tiếng Việt:
    dấu đọc lung tung ("Tạo bài đăng mới" -> "Tao bài däng mói"), fold() bỏ dấu là hết; còn lại:
    - chữ Kirin trông giống Latin -> Latin, cả khi mang dấu ("ё" tách thành "е" + dấu);
    - "l" -> "i" (Vision hay đọc "AI" thành "Al");
    - "v" -> "u" ("ư" hay bị đọc thành "v": "Lượt" -> "Lvot", "Đường" -> "Dvöng")."""
    text = unicodedata.normalize("NFD", text).translate(_OCR_LATIN)
    return fold(text).replace("l", "i").replace("v", "u")


def _fold_marked(label: str) -> tuple[str, list[bool]]:
    """ocr_fold(label) kèm cờ cho từng ký tự: True nếu ký tự gốc có dấu (hoặc là đ)."""
    out, marks = [], []
    for ch in unicodedata.normalize("NFC", label):
        f = ocr_fold(ch)
        out.append(f)
        marks += [ch in "đĐ" or unicodedata.normalize("NFD", ch) != ch] * len(f)
    return "".join(out), marks


def _close(got: str, want: str, marks: list[bool]) -> bool:
    """got và want (cùng dài) chỉ khác nhau ở vài chữ CÓ DẤU của nhãn: Vision không có tiếng Việt chỉ đọc sai chữ có dấu
    ("Lượt" -> "LUdt", "Tự" -> "Ty"). Chữ không dấu phải khớp đúng ("Discard" không khớp "Discord"), không thêm/bớt chữ
    ("Videos" không khớp "video"), tối đa 1 chữ sai mỗi 8 chữ."""
    if len(got) != len(want) or len(want) < OCR_FUZZY_MIN:
        return False
    bad = [i for i, (x, y) in enumerate(zip(got, want)) if x != y]
    return 0 < len(bad) <= max(1, len(want) // 8) and all(marks[i] for i in bad)


def ocr_fuzzy_in(hay: str, label: str) -> bool:
    """label (chữ gốc, có dấu) có trong hay (đã ocr_fold) không, cho phép vài chữ có dấu bị đọc sai (_close)."""
    want, marks = _fold_marked(label)
    if not want or not hay:
        return False
    if want in hay:
        return True
    n = len(want)
    return n >= OCR_FUZZY_MIN and any(_close(hay[i:i + n], want, marks) for i in range(len(hay) - n + 1))


def ocr_same(text: str, label: str) -> bool:
    """Dòng OCR text có đúng là nhãn label không: chịu lỗi đọc dấu (_close) và icon đứng trước thành
    tối đa OCR_JUNK ký tự rác ("2 Chi minh ban" vẫn là "Chỉ mình bạn")."""
    a, (b, marks) = ocr_fold(text), _fold_marked(label)
    if not a or not b:
        return False
    if a == b:
        return True
    return 0 <= len(a) - len(b) <= OCR_JUNK and (a.endswith(b) or _close(a[len(a) - len(b):], b, marks))


def ocr_has(text: str, label: str) -> bool:
    """Dòng OCR text có chứa nhãn label không (chịu lỗi như ocr_same)."""
    return ocr_fuzzy_in(ocr_fold(text), label)


def ocr_starts(text: str, label: str) -> bool:
    """Dòng OCR text có bắt đầu bằng nhãn label không (chịu lỗi như ocr_same)."""
    a, (b, marks) = ocr_fold(text), _fold_marked(label)
    if not a or not b:
        return False
    return a.startswith(b) or _close(a[:len(b)], b, marks)


def ocr_boxes(image: Path, langs: tuple[str, ...] = ()) -> list[tuple[int, int, int, int, str]]:
    """(y, x, w, h, text) của từng dòng chữ trên ảnh, dùng Vision của macOS (tools/ocr).
    langs: ngôn ngữ nhận dạng (mặc định vi-VN + en-US; dò sub Trung trong video: zh-Hans, zh-Hant)."""
    src = OCR_BIN.with_suffix(".swift")
    if not OCR_BIN.exists() or OCR_BIN.stat().st_mtime < src.stat().st_mtime:
        subprocess.run(["swiftc", "-O", str(src), "-o", str(OCR_BIN)], check=True)
    out = subprocess.run([str(OCR_BIN), str(image), *([",".join(langs)] if langs else [])],
                         capture_output=True, text=True, check=True).stdout
    boxes = []
    for ln in out.splitlines():
        parts = ln.split("\t", 4)
        if len(parts) == 5:
            y, x, w, h = (int(float(v)) for v in parts[:4])
            boxes.append((y, x, w, h, parts[4]))
    return sorted(boxes)


def ocr_caption_matches(line: str, caption: str) -> bool:
    """Dòng đầu caption trong danh sách Studio (đã OCR, có thể bị cắt '...') có khớp caption không."""
    shown = ocr_fold(re.sub(r"(…|\.\.\.)\s*$", "", line))
    want = ocr_fold(caption)
    if not shown or not want:
        return False
    if len(shown) < min(12, len(want)):
        return False
    return difflib.SequenceMatcher(None, shown, want[:len(shown)]).ratio() >= 0.85


T.update({
    # tab Quản lý: bộ lọc (React Native, không có node chữ — đọc bằng OCR)
    "no_results": ["Không tìm thấy kết quả", "No results found"],
    "done": ["Xong", "Done"],
    "private_suffix": ["Chỉ mình bạn", "Only you", "Only me"],
    "private_label": ["Riêng tư", "Private"],   # nhãn ổ khoá trên trình phát
})
# Dòng giờ trên thẻ của tab Quản lý: "11/1 11:51 PM", "10/23 2:38 AM · Chỉ mình bạn", có thể kèm năm.
STUDIO_DATE_RE = re.compile(r"^(?:(?:(\d{4})/)?(\d{1,2})/(\d{1,2})\s+)?(\d{1,2}):(\d{2})\s*([AP]M)\b(.*)$", re.I)


def studio_when(m: re.Match, now: datetime | None = None) -> datetime | None:
    now = now or datetime.now()
    yy, mo, dd, hh, mi, ap = m.groups()[:6]
    hour = int(hh) % 12 + (12 if ap.upper() == "PM" else 0)
    try:
        when = datetime(int(yy or now.year), int(mo or now.month), int(dd or now.day), hour, int(mi))
    except ValueError:
        return None
    if not mo and when > now + timedelta(minutes=5):   # chỉ có giờ = bài hôm nay (lệch qua nửa đêm: hôm qua)
        when -= timedelta(days=1)
    elif not yy and when > now + timedelta(days=1):
        when = when.replace(year=when.year - 1)
    return when


def studio_cards(boxes: list[tuple[int, int, int, int, str]], width: int, list_top: int = 0) -> list[dict]:
    """Thẻ bài trong danh sách tab Quản lý của Studio từ chữ OCR (y, x, w, h, text), từ trên xuống.

    Mỗi thẻ: caption (các dòng ngay trên dòng giờ, cùng lề trái), giờ đăng, riêng tư?, lượt xem (dòng "▷ 0" dưới
    dòng giờ, lệch lề trái), vùng thẻ (top/bottom) và chỗ chạm ảnh bìa để mở trình phát. Thẻ bị cắt phần đầu
    (caption bắt đầu trên `list_top`) bị bỏ, vì caption đọc được không đủ để nhận lại video.
    """
    tol = width * 0.015
    cards, block = [], []
    for i, (y, x, w, h, text) in enumerate(boxes):
        m = STUDIO_DATE_RE.match(text.strip())
        if not m:
            block.append((y, x, text))
            continue
        caps = []
        for by, bx, bt in reversed(block):
            if abs(bx - x) > tol or len(caps) == 3:
                break
            caps.insert(0, (by, bt))
        block = []
        top = caps[0][0] if caps else y
        if not caps or top < list_top:
            continue
        private = any(ocr_has(text, s) for s in T["private_suffix"]) or any(
            abs(oy - y) < h and ox > x + w * 0.5 and any(ocr_has(ot, s) for s in T["private_suffix"])
            for oy, ox, _, _, ot in boxes)
        views, bottom = None, y + h + 60
        for oy, ox, _, oh, ot in boxes[i + 1:]:
            if oy > y + h * 5:
                break
            if oy > y + h * 0.8 and ox < x - tol:
                views, bottom = parse_count(re.sub(r"^\D+", "", ot)), oy + oh
                break
        cards.append({"caption": " ".join(t for _, t in caps), "when": studio_when(m),
                      "label": text.strip()[:m.start(7)].strip(" ·"), "private": private, "views": views, "top": top, "bottom": bottom,
                      "tap": (int(x * 0.55), (top + y + h) // 2)})
    return cards


class StudioPoster(TikTokPoster):
    """TikTok Studio: soạn bài giống TikTok, nhưng danh sách bài (tab Quản lý) là React Native
    không có text trong cây giao diện -> kiểm tra bằng OCR ảnh màn hình.
    Trình chuyển tài khoản nằm trong Cài đặt và chỉ hiện tên hiển thị (không có @username), nên
    Gami nhận tài khoản Studio theo TikTok ID đọc ở màn Sửa hồ sơ."""

    APP = "studio"

    # ---------- màn soạn bài ----------
    def _composer_marks(self) -> bool:
        """Trên màn có dấu hiệu của luồng soạn bài: nút "Nhật ký của bạn" (trình sửa video), bảng nhắc nhãn AI,
        hàng quyền xem (màn Đăng), công tắc nhãn AI (Tùy chọn khác)."""
        pkg = self.pkg
        return (self.d(textMatches=any_text_re(T["your_story"] + T["ai_label_prompt"]), packageName=pkg).exists
                or self.d(descriptionMatches=any_text_re(T["visibility_row"]), packageName=pkg).exists
                or self.d(descriptionMatches=any_text_re(T["ai_label"], prefix=True), checkable=True,
                          packageName=pkg).exists)

    def _in_composer(self) -> bool:
        """Studio (đúng hồ sơ của bài) đang ở luồng soạn bài: trình sửa video, màn Đăng, Tùy chọn khác, bảng nhắc
        nhãn AI. Nhận theo tên activity hoặc dấu hiệu trên màn."""
        top = self.top()
        if top is None or top[:2] != (self.pkg, self.user):
            return False
        if COMPOSER_ACTIVITY_RE.search(top[2]) or self._composer_marks():
            log.info("Studio đang ở màn soạn bài (activity %s)", top[2] or "?")   # ghi tên activity để sau nhận theo tên
            return True
        return False

    def abandon(self) -> None:
        """Thoát màn soạn bài dở của Studio: lỗi trước khi bấm Nháp/Đăng, hoặc màn của lần lỗi trước hiện lại.
        Back qua bảng nhắc nhãn AI -> Tùy chọn khác -> màn Đăng -> trình sửa video; gặp hộp thoại bỏ video thì bấm
        "Bỏ" / "Hủy bỏ"; lặp tới khi rời hẳn luồng soạn bài. Back mãi không ra thì tắt hẳn app (như
        tiktok_sound.read_lists: bỏ màn chỉnh sửa, không lưu nháp). Ngoài các nút đó không bấm gì: nút "Nhật ký của
        bạn" của trình sửa video đăng thẳng lên Nhật ký (ca 08/11/2026). Chỉ gọi khi chưa bấm Đăng."""
        try:
            backed = False      # vừa back từ màn soạn bài: hộp thoại bỏ video có thể che hết màn đó
            for _ in range(8):
                label = next((t for t in T["studio_discard"] if self.d(text=t, packageName=self.pkg).exists),
                             None) if backed else None
                backed = False
                if label is not None:
                    self.d(text=label, packageName=self.pkg).click()
                    log.info("Đã bỏ bài đang soạn dở trong %s (%s)", self.app.name, label)
                    human_pause(1.5, 2.5)
                    continue
                if not self._in_composer():
                    return
                self.d.press("back")
                backed = True
                human_pause(1.0, 1.5)
            if self._in_composer():
                log.warning("Back không thoát được màn soạn bài của %s: tắt hẳn app", self.app.name)
                self.shell(f"am force-stop --user {self.user} {self.pkg}")
                human_pause(1.5, 2.5)
        except Exception as e:
            log.warning("Không thoát được màn soạn bài của %s: %s", self.app.name, e)

    def _leave_composer(self) -> bool:
        """Đang ở màn soạn bài dở (chưa bấm Đăng trong bài này) thì bỏ nó; True nếu có bỏ."""
        if self.pressed_publish or not self._in_composer():
            return False
        self.abandon()
        return True

    def go_home(self) -> None:
        self.ensure_app()
        for i in range(6):
            # Màn soạn bài dở (lần lỗi trước để lại, hoặc vừa hiện lại sau một lần back): bỏ hẳn trước khi đi tiếp.
            # Không bấm gì trên màn đó — nút "Nhật ký của bạn" nằm đúng chỗ thanh tab dưới cùng.
            if self._leave_composer():
                self.ensure_app()
                continue
            if any(self.d(description=t, packageName=self.pkg).exists for t in T["studio_nav_manage"]):
                return
            if i == 3:
                # Mở lại app có khi về thẳng màn Cài đặt, back thì thoát ra app khác -> khởi động lại hẳn.
                self.launch(stop=True)
                human_pause(5.0, 7.0)
                continue
            self.dismiss_popups()
            self.d.press("back")
            human_pause(0.8, 1.2)
            self.ensure_app()
        raise StepError(f"Không về được màn hình chính của {self.app.name}")

    def _tab(self, key: str) -> None:
        self.go_home()
        tab = next(self.d(description=t, packageName=self.pkg) for t in T[key]
                   if self.d(description=t, packageName=self.pkg).exists)
        tab.click()
        human_pause(2.0, 3.0)

    def manage_cards(self) -> tuple[list[tuple[str, datetime | None]], Path]:
        """Các thẻ bài trên tab Quản lý: (dòng đầu caption, giờ đăng) theo thứ tự từ trên xuống."""
        path = self.debug_dir / f"{time.strftime('%Y%m%d_%H%M%S')}_studio_manage.png"
        self.d.screenshot().save(path)
        lines = [(y, x, t) for y, x, _, _, t in ocr_boxes(path)]
        tol = self.d.window_size()[0] * 0.015
        cards, block = [], []
        for y, x, text in lines:
            m = DATE_RE.match(text.strip())
            if not m:
                block.append((x, text))
                continue
            # Caption là 1-2 dòng ngay trên dòng giờ, thẳng lề trái với dòng giờ
            # (số liệu, tiêu đề cột lệch lề nên bị loại).
            caps = []
            for bx, bt in reversed(block):
                if abs(bx - x) > tol or len(caps) == 2:
                    break
                caps.insert(0, bt)
            mo, dd, hh, mi, ap = m.groups()
            hour = int(hh) % 12 + (12 if ap.upper() == "PM" else 0)
            today = datetime.now()
            try:
                when = datetime(today.year, int(mo or today.month), int(dd or today.day), hour, int(mi))
                if when > datetime.now() + timedelta(days=1):
                    when = when.replace(year=when.year - 1)
            except ValueError:
                when = None
            cards.append((caps[0] if caps else "", when))
            block = []
        return cards, path

    def verify_post(self, caption: str, visibility: str | None,
                    timeout: float = 180, check_first: int = 3) -> tuple[bool, str, Path]:
        started = datetime.now() - timedelta(minutes=10)
        end = time.time() + timeout
        seen: list[str] = []
        shot = None
        self._tab("studio_nav_manage")
        while True:
            cards, shot = self.manage_cards()
            seen = [c for c, _ in cards[:check_first]]
            for first, when in cards[:check_first]:
                if when is not None and when < started:
                    continue  # bài cũ trùng phần đầu caption
                if ocr_caption_matches(first, caption):
                    return True, f"thấy ở tab Quản lý (OCR): {first!r}", shot
            if time.time() > end:
                break
            log.info("Chưa thấy bài trong Quản lý (có thể đang upload), thử lại sau 15s")
            time.sleep(15)
            w, h = self.d.window_size()
            self.d.swipe(w // 2, int(h * 0.3), w // 2, int(h * 0.75), 0.4)  # kéo để làm mới
            human_pause(2.0, 3.0)
        return False, f"sau {timeout:.0f}s không thấy; dòng đầu các thẻ (OCR): {seen}", shot

    # ---------- video 0 lượt xem ----------
    # Tab Quản lý có sẵn bộ lọc của TikTok: "Lượt xem video" (dưới N) và "Quyền riêng tư" (Mọi người) — lọc
    # "dưới 1" + "Mọi người" là đúng danh sách cần tìm, đọc bằng OCR cả caption lẫn giờ đăng mà không mở video.
    def _filter_chips(self) -> list[tuple[int, int, int, int]]:
        """3 nút lọc (Sắp xếp theo · Quyền riêng tư · Lượt xem video): node React Native có desc "[object Object]"."""
        root = etree.fromstring(self.d.dump_hierarchy(compressed=False).encode())
        h = self.d.window_size()[1]
        chips = sorted(tuple(map(int, re.findall(r"\d+", n.get("bounds")))) for n in root.iter("node")
                       if n.get("package") == self.pkg and "[object Object]" in (n.get("content-desc") or ""))
        chips = [c for c in chips if c[1] < h * 0.3]
        if len(chips) < 3:
            raise StepError("Không thấy các nút lọc (Sắp xếp / Quyền riêng tư / Lượt xem) ở tab Quản lý của Studio")
        return chips[:3]

    def _sheet_radios(self, n: int, timeout: float = 6) -> list:
        """Các nút chọn (desc "ON,undefined" / "OFF,undefined") trong sheet lọc, từ trên xuống."""
        end = time.time() + timeout
        while True:
            radios = [el for el in self.d(descriptionMatches=r"(ON|OFF),.*", packageName=self.pkg)]
            if len(radios) == n:
                return sorted(radios, key=lambda el: el.info["bounds"]["top"])
            if time.time() > end:
                raise StepError(f"Sheet lọc của Studio có {len(radios)} lựa chọn, cần {n}")
            time.sleep(0.5)

    def _set_zero_view_filters(self, privacy: int = 1) -> None:
        """Tab Quản lý -> lọc "Lượt xem video" dưới 1 và "Quyền riêng tư" (0 Tất cả · 1 Mọi người · 2 Bạn bè ·
        3 Chỉ bạn)."""
        self._tab("studio_nav_manage")
        x1, y1, x2, y2 = self._filter_chips()[2]
        self.d.click(x1 + (x2 - x1) // 3, (y1 + y2) // 2)   # tránh nút ✕ ở mép phải khi đã có bộ lọc
        human_pause(1.0, 1.5)
        self._sheet_radios(2)[1].click()                    # "Video có dưới"
        human_pause(0.6, 1.0)
        box = self.d(className="android.widget.EditText", packageName=self.pkg)
        if not box.wait(timeout=5):
            raise StepError("Không thấy ô nhập số lượt xem trong bộ lọc của Studio")
        box.click()
        old = box.get_text() or ""
        if old and parse_count(old) is not None:
            self.d.press(123)   # KEYCODE_MOVE_END
            for _ in range(len(old) + 2):
                self.d.press("delete")
        self.d.send_keys("1")
        human_pause(0.8, 1.2)
        done = next(((y + h // 2, x + w // 2) for y, x, w, h, t in self.ocr_screen()
                     if any(ocr_same(t, s) for s in T["done"])), None)
        if done is None:
            self.d.press("back")
            raise StepError(f"Không thấy nút {T['done'][0]!r} trong bộ lọc lượt xem của Studio")
        self.d.click(done[1], done[0])
        human_pause(2.5, 3.5)
        x1, y1, x2, y2 = self._filter_chips()[1]
        self.d.click((x1 + x2) // 2, (y1 + y2) // 2)
        human_pause(1.0, 1.5)
        self._sheet_radios(4)[privacy].click()              # chọn là áp dụng luôn
        human_pause(2.5, 3.5)
        if self.d(descriptionMatches=r"(ON|OFF),.*", packageName=self.pkg).exists:
            self.d.press("back")
            human_pause(1.0, 1.5)

    def _each_zero_card(self, max_scrolls: int = 30, privacy: int = 1):
        """Đặt bộ lọc rồi đọc danh sách (OCR, vừa đọc vừa kéo xuống). yield (ZeroViewVideo, thẻ, ảnh màn hình)
        khi thẻ đó đang hiện trên màn hình."""
        self._set_zero_view_filters(privacy)
        list_top = max(c[3] for c in self._filter_chips()) + 50   # thẻ trôi xuống dưới thanh lọc: dòng đầu bị che
        w, h = self.d.window_size()
        seen: list[ZeroViewVideo] = []
        for i in range(max_scrolls):
            img = self.d.screenshot()
            path = self.debug_dir / "_studio_list.png"
            img.save(path)
            boxes = ocr_boxes(path)
            texts = [t.strip() for *_, t in boxes]
            if i == 0:
                chip_line = " ".join(t for y, _, _, _, t in boxes if y < list_top)
                if "< 1" not in chip_line and "<1" not in chip_line:
                    raise StepError(f"Bộ lọc lượt xem chưa ăn (thanh lọc đọc được: {chip_line!r})")
            if any(ocr_same(t, s) for t in texts for s in T["no_results"]):
                return
            new = 0
            for card in studio_cards(boxes, w, list_top):
                video = ZeroViewVideo(card["caption"], card["when"], card["label"], 1, card["views"])
                # cùng phút đăng = cùng thẻ (OCR caption lần sau có thể sai khác)
                if any(same_video(video, s) or (video.posted_at and video.posted_at == s.posted_at) for s in seen):
                    continue
                seen.append(video)
                new += 1
                yield video, card, img
            if not new and i > 0:
                return
            self.d.swipe(w // 2, int(h * 0.75), w // 2, int(h * 0.35), 1.0)   # kéo chậm: không trôi quán tính
            human_pause(2.0, 2.5)

    def zero_views(self, on_video, hide_after: float | None = None) -> None:
        """Như TikTokPoster.zero_views, đọc danh sách đã lọc ở tab Quản lý. Ẩn xong một video thì đặt lại bộ lọc
        và đọc lại từ đầu (danh sách có thể đã đổi, toạ độ các thẻ cũ không còn đúng)."""
        seen: list[ZeroViewVideo] = []
        stamp = time.strftime("%Y%m%d_%H%M%S")
        for _ in range(200):
            for video, card, img in self._each_zero_card():
                if card["private"] or video.views not in (0, None) or any(
                        same_video(video, s) or (video.posted_at and video.posted_at == s.posted_at) for s in seen):
                    continue
                seen.append(video)
                crop = img.crop((0, max(0, card["top"] - 45), img.width, min(img.height, card["bottom"] + 35)))
                crop.thumbnail((900, 400))
                path = self.debug_dir / f"{stamp}_zeroview_{len(seen)}.png"
                crop.save(path)
                video.shot = str(path)
                log.info("Video 0 lượt xem: %s · %s", video.posted_label, video.caption[:60])
                if not video.old_enough(hide_after):
                    on_video(video, None)
                    continue
                try:
                    res = self._hide_card(video, card)
                except StepError as e:
                    on_video(video, e)
                    raise
                on_video(video, res)
                break
            else:
                return
        raise StepError("Đã ẩn 200 video trong một lượt — dừng, chạy lại nếu còn")

    def _hide_card(self, video: ZeroViewVideo, card: dict) -> tuple[str, Path]:
        """Thẻ đang hiện trong danh sách -> trình phát (kiểm tra đúng video, vẫn 0 lượt xem) -> "Chỉ bạn"."""
        self.d.click(*card["tap"])                       # ảnh bìa -> trình phát (chữ -> trang Phân tích)
        human_pause(3.0, 4.0)
        desc = self.d(resourceIdMatches=r".*:id/desc$", packageName=self.pkg)
        if not desc.wait(timeout=10):
            shot = self.snapshot("hide_no_player")
            raise StepError(f"Chạm ảnh bìa không mở được trình phát (ảnh {shot.name})")
        shown = desc.get_text() or ""
        if shown.strip() and not caption_close(shown, video.caption):
            self.d.press("back")
            raise StepError(f"Mở nhầm video: caption trên trình phát {shown[:60]!r}")
        plays = self.d(resourceIdMatches=r".*:id/glp$", packageName=self.pkg)
        n = parse_count(plays.get_text()) if plays.exists else None
        if n:
            self.d.press("back")
            raise StepError(f"Video đã có {n} lượt xem — không ẩn")
        detail, shot = self.make_private_in_player()
        label = self.d(resourceIdMatches=r".*:id/pr0$", packageName=self.pkg)
        if label.exists and (label.get_text() or "").strip() in T["private_label"]:
            detail += f"; trình phát hiện nhãn {T['private_label'][0]!r}"
        self.d.press("back")
        human_pause(1.0, 1.5)
        return detail, shot

    # ---------- tài khoản ----------
    def _avatar(self) -> tuple[int, int] | None:
        """Ảnh đại diện ở góc phải thanh đầu tab Quản lý: ô vuông nhỏ ngoài cùng bên phải.
        Phần đầu trang là React Native, không có id/text nên nhận theo hình dạng + vị trí."""
        root = etree.fromstring(self.d.dump_hierarchy(compressed=False).encode())
        width = self.d.window_size()[0]
        best = None
        for n in root.iter("node"):
            if n.get("package") != self.pkg:
                continue
            x1, y1, x2, y2 = map(int, re.findall(r"\d+", n.get("bounds")))
            w, h = x2 - x1, y2 - y1
            if 40 <= w <= 110 and abs(w - h) <= 10 and y2 < 260 and x2 > width * 0.85:
                if best is None or x2 > best[0]:
                    best = (x2, ((x1 + x2) // 2, (y1 + y2) // 2))
        return best[1] if best else None

    def _open_avatar_menu(self) -> None:
        """Tab Quản lý -> bấm avatar -> màn Cài đặt (có Sửa hồ sơ, Chuyển đổi tài khoản)."""
        for attempt in range(2):
            self._tab("studio_nav_manage")
            end = time.time() + 10
            while (pos := self._avatar()) is None:   # phần đầu trang React Native vẽ chậm
                if time.time() > end:
                    raise StepError("Không thấy ảnh đại diện ở góc phải tab Quản lý của Studio")
                time.sleep(1)
            # "Ảnh đại diện" chỉ nhận theo hình dạng + vị trí: trình sửa video hiện lại thì nút Cài đặt của nó cũng khớp
            # (08/11/2026) -> bỏ màn soạn bài rồi về tab Quản lý lại.
            if not self._leave_composer():
                break
            log.warning("Màn soạn bài của Studio hiện lại khi đang mở tab Quản lý: đã bỏ, về tab lại")
        else:
            raise StepError("Màn soạn bài của Studio cứ hiện lại, không mở được tab Quản lý")
        self.d.click(*pos)
        self.find("studio_settings", timeout=10)
        # Chữ trong màn Cài đặt có trong cây giao diện trước khi màn trượt vào xong; bấm lúc đó thì Android
        # không giao cú chạm cho cửa sổ nào (logcat Fold3 03/11: bấm Sửa hồ sơ 0,65 s sau khi mở -> mất).
        human_pause(1.5, 2.0)

    def _open_profile_edit(self, tries: int = 3) -> bool:
        """Cài đặt -> Sửa hồ sơ. Bấm xong phải thấy activity mới mở; cú bấm bị mất thì bấm lại."""
        for i in range(tries):
            before = self.top_activity()
            self.find("studio_edit_profile", timeout=10).click()
            end, now = time.time() + 6, ""
            while time.time() < end:
                time.sleep(0.7)
                now = self.top_activity()
                if "ProfileEdit" in now or (before and now and now != before):
                    return True
            log.warning("Studio: bấm %r không mở màn Sửa hồ sơ (lần %d/%d, đang ở %s)",
                        T["studio_edit_profile"][0], i + 1, tries, now or "?")
            self.dismiss_popups()
        return False

    def _wait_studio_id(self, timeout: float = 15) -> str | None:
        """Đọc TikTok ID ở màn Sửa hồ sơ; màn tải hồ sơ qua mạng nên chờ thêm, đóng popup nếu có."""
        end = time.time() + timeout
        while True:
            try:
                username = studio_tiktok_id(self.d.dump_hierarchy(compressed=False), self.pkg)
            except Exception as e:   # dump bị ngắt khi màn đang vẽ
                log.debug("Không dump được cây giao diện: %s", e)
                username = None
            if username or time.time() > end:
                return username
            self.dismiss_popups()
            time.sleep(1.0)

    def _open_switcher(self) -> None:
        self._open_avatar_menu()
        human_pause(0.8, 1.2)
        for _ in range(6):
            el = next((self.d(text=t) for t in T["switch_title"] if self.d(text=t).exists), None)
            if el is not None and el.info["bounds"]["bottom"] < self.d.window_size()[1] - 150:
                el.click()
                break
            self.d.swipe_ext("up", scale=0.6)
            human_pause(0.6, 1.0)
        else:
            raise StepError("Không thấy mục Chuyển đổi tài khoản trong Cài đặt Studio")
        self.find("add_account", by="description", timeout=8)
        human_pause(0.6, 1.0)

    def _switcher_accounts(self) -> tuple[list[str], str]:
        title = self.find("switch_title")
        top = title.info["bounds"]["bottom"]
        skip = set(T["add_account"] + T["close"] + T["switch_title"])
        names, current = [], ""
        marks = [m.info["bounds"] for t in T["check_mark"]
                 for m in self.d(description=t, packageName=self.pkg)]
        for el in self.d(className="android.widget.Button", packageName=self.pkg):
            info = el.info
            desc = (info.get("contentDescription") or "").strip()
            b = info["bounds"]
            if not desc or desc in skip or b["top"] <= top or desc in names:
                continue
            names.append(desc)
            if any(b["top"] <= m["top"] and m["bottom"] <= b["bottom"] for m in marks):
                current = desc
        return names, current

    def _leave_settings(self) -> None:
        self._close_switcher()
        self.go_home()

    def current_account(self, tries: int = 2) -> str:
        """TikTok ID (username, không @) của tài khoản đang dùng: avatar -> Cài đặt -> Sửa hồ sơ.
        Chỗ duy nhất Studio hiện @username, nên luôn đọc lại (người dùng có thể tự đổi tài khoản trên máy)."""
        why = ""
        for i in range(tries):
            self._open_avatar_menu()
            if not self._open_profile_edit():
                why = f"bấm {T['studio_edit_profile'][0]!r} không mở được màn Sửa hồ sơ"
            elif username := self._wait_studio_id():
                self.go_home()
                return username
            else:
                why = "màn Sửa hồ sơ không có TikTok ID"
            if i + 1 < tries:
                log.warning("Studio: %s, thử lại từ đầu", why)
                self.go_home()
        shot = self.snapshot("studio_no_id")   # chụp trước khi về Trang chủ để thấy màn đang kẹt
        self.go_home()
        raise StepError(f"Không đọc được TikTok ID ở màn Sửa hồ sơ của Studio: {why} (ảnh: {shot.name})")

    def list_accounts(self) -> tuple[list[str], str]:
        """Tài khoản đang dùng theo TikTok ID; các tài khoản khác chỉ biết tên hiển thị."""
        self._open_switcher()
        names, shown = self._switcher_accounts()
        self._leave_settings()
        current = self.current_account()
        return [current] + [n for n in names if n != shown], current

    def switch_account(self, username: str) -> None:
        """`username` là TikTok ID (hoặc tên hiển thị như cũ). Trình chuyển chỉ có tên hiển thị nên
        nếu không khớp tên thì lần lượt thử từng tài khoản khác, đọc TikTok ID sau mỗi lần chuyển."""
        username = username.lstrip("@")
        if self.current_account() == username:
            log.info("Studio đang dùng sẵn tài khoản %s", username)
            return
        self._open_switcher()
        names, shown = self._switcher_accounts()
        self._leave_settings()
        if shown == username:
            log.info("Studio đang dùng sẵn tài khoản %s", username)
            return
        others = [n for n in names if n != shown]
        tries = [username] if username in others else others
        if not tries:
            raise StepError(f"Tài khoản {username!r} chưa đăng nhập trong {self.app.name} trên máy này")
        for name in tries:
            self._open_switcher()
            self.d(description=name, packageName=self.pkg).click()
            log.info("Studio chuyển sang %s", name)
            human_pause(5.0, 7.0)
            self.dismiss_popups()
            now = self.current_account()
            if username in (now, name):
                return
        raise StepError(f"Tài khoản {username!r} chưa đăng nhập trong {self.app.name} trên máy này "
                        f"(đã thử {tries}, đang là {now!r})")


# ---------------------------------------------------------------------------
# TikTok Lite
# ---------------------------------------------------------------------------

T.update({
    "lite_nav_profile": ["Tôi", "Me", "Profile"],
    "lite_sort_newest": ["Mới nhất", "Latest"],   # menu sắp xếp khi bấm lại tab video đang chọn
    "lite_discard": ["Hủy bỏ", "Discard"],        # menu của nút quay lại ở trình chỉnh sửa (chỉ có mục này)
})
PLAY_COUNT_RE = re.compile(r"^[\d.,]+\s*[KMBN]?$", re.I)


class LitePoster(TikTokPoster):
    """TikTok Lite: bảng 'Chia sẻ lên TikTok' không có trong cây giao diện (bấm qua OCR, và đôi khi
    Lite bỏ qua bảng này, vào thẳng editor). Hồ sơ: tab 'Tôi', các tab video không có nhãn
    (tab đầu = công khai, tab cuối có ổ khoá = riêng tư). Popup gợi ý follow / bật thông báo chỉ
    đóng bằng back, không bấm nút đồng ý."""

    APP = "lite"
    # Ô mô tả của Lite giữ tối đa 152 ký tự rồi báo "Đã vượt quá giới hạn ký tự" (đo trên Fold3 04–07/11/2026,
    # bốn bài thử đều còn đúng 152). Chừa 2 ký tự: set_caption dán thêm một dấu cách cuối.
    CAPTION_MAX = 150

    def pick_video_share(self) -> None:
        end = time.time() + 25
        while time.time() < end:
            if any(self.d(text=t).exists for t in T["next"]):
                log.info("Lite vào thẳng editor")
                return
            boxes = self.ocr_screen()
            if any(ocr_same(t, s) for *_, t in boxes for s in T["share_sheet"]):
                for y, x, w, h, t in boxes:
                    if any(ocr_same(t, s) for s in T["video"]):
                        human_pause()
                        self.d.click(x + w // 2, y + h // 2)
                        log.info("Đã chọn chia sẻ dạng Video (OCR)")
                        return
            self.check_permission_dialog()
            time.sleep(1.0)
        raise StepError(f"Không thấy bảng 'Chia sẻ lên TikTok' hay editor của {self.app.name}")

    # ---------- hồ sơ ----------
    def _handle(self):
        return self.d(textStartsWith="@", packageName=self.pkg)

    def go_profile(self) -> None:
        tapped = False
        for _ in range(6):
            self.ensure_app()
            if self._handle().exists:
                return
            if not self.pressed_publish and self._in_composer():
                self.abandon()      # màn soạn bài dở (lần lỗi trước để lại): back chỉ đóng/mở menu "Hủy bỏ"
                continue
            self.check_logged_in()
            if self.dismiss_swipe_hint():
                continue
            nav = next((self.d(text=t, packageName=self.pkg) for t in T["lite_nav_profile"]
                        if self.d(text=t, packageName=self.pkg).exists), None)
            if nav is not None and not tapped:
                nav.click()
                tapped = True
                human_pause(2.0, 3.0)
                continue
            if nav is not None:
                # Bấm "Tôi" rồi vẫn chưa thấy @: hồ sơ có thể đang cuộn xuống (vd sau khi quét lưới) -> kéo về đầu
                self._profile_to_top()
                if self._handle().exists:
                    return
            tapped = False
            self.d.press("back")   # popup / bottom sheet che hồ sơ, hoặc đang ở màn khác
            human_pause(1.0, 1.5)
        if not self._handle().exists:
            raise StepError(f"Không về được trang Tôi (hồ sơ) của {self.app.name}")

    # ---------- màn soạn bài ----------
    def _in_composer(self) -> bool:
        """Lite (đúng hồ sơ của bài) đang ở trình chỉnh sửa / màn Đăng: CreationActivity, ToolsSystemShareActivity."""
        return self.foreground() == (self.pkg, self.user) and ".creativetool." in self.top_activity()

    def abandon(self) -> None:
        """Thoát màn soạn bài dở: back (màn Đăng -> trình chỉnh sửa -> menu chỉ có "Hủy bỏ") rồi bấm "Hủy bỏ".
        Không thoát thì lần sau go_profile kẹt ở đây (back thêm chỉ đóng/mở lại menu). Chỉ gọi khi chưa bấm Đăng."""
        try:
            for _ in range(8):
                if not self._in_composer():
                    return
                item = next((self.d(text=t, packageName=self.pkg) for t in T["lite_discard"]
                             if self.d(text=t, packageName=self.pkg).exists), None)
                if item is not None:
                    item.click()
                    log.info("Đã huỷ bài đang soạn dở trong %s", self.app.name)
                    human_pause(1.5, 2.5)
                else:
                    self.d.press("back")
                    human_pause(1.0, 1.5)
            log.warning("Chưa thoát được màn soạn bài của %s", self.app.name)
        except Exception as e:
            log.warning("Không thoát được màn soạn bài của %s: %s", self.app.name, e)

    def _profile_tabs(self, root) -> list[tuple[int, int]]:
        """Hàng tab video: các FrameLayout bấm được, không nhãn, cùng hàng, phủ ngang màn hình."""
        width = self.d.window_size()[0]
        rows: dict[int, list[tuple[int, int, int]]] = {}
        for n in root.iter("node"):
            if (n.get("package") != self.pkg or n.get("clickable") != "true"
                    or not n.get("class", "").endswith("FrameLayout") or n.get("text") or n.get("content-desc")
                    or any(c.get("text") for c in n.iter("node"))):  # tab bottom-nav có chữ; tab video chỉ có icon
                continue
            x1, y1, x2, y2 = map(int, re.findall(r"\d+", n.get("bounds")))
            if 50 <= y2 - y1 <= 150:
                rows.setdefault(y1, []).append((x1, x2, y2))
        for top in sorted(rows):
            cells = sorted(rows[top])
            if len(cells) >= 2 and cells[-1][1] - cells[0][0] >= width * 0.9:
                return [((a + b) // 2, (top + c) // 2) for a, b, c in cells]
        return []

    def grid_items(self) -> list[tuple[int, int, str]]:
        """Ô video trên lưới hồ sơ Lite: ô bấm được rộng ~1/3 màn, có con là số lượt xem (id bị làm rối).
        Ô "Bản nháp" không có số nên tự bị bỏ qua."""
        root = etree.fromstring(self.d.dump_hierarchy(compressed=False).encode())
        width = self.d.window_size()[0]
        tiles = []
        for n in root.iter("node"):
            if n.get("package") != self.pkg or n.get("clickable") != "true":
                continue
            x1, y1, x2, y2 = map(int, re.findall(r"\d+", n.get("bounds")))
            if not (width * 0.28 <= x2 - x1 <= width * 0.36 and y2 - y1 >= (x2 - x1) * 0.5):
                continue
            count = next((t for c in n.iter("node") if c is not n
                          for t in [(c.get("text") or "").replace("\xa0", " ").strip()] if PLAY_COUNT_RE.match(t)), None)
            if count is not None:
                tiles.append((y1, x1, (x1 + x2) // 2, (y1 + y2) // 2, count))
        return [(x, y, count) for _, _, x, y, count in sorted(tiles)]

    def _open_video_tab(self, private: bool = False) -> None:
        """Hồ sơ -> tab video công khai (đầu) / riêng tư (cuối, có ổ khoá), xếp Mới nhất, làm mới lưới."""
        self.go_profile()
        tabs = self._profile_tabs(etree.fromstring(self.d.dump_hierarchy(compressed=False).encode()))
        if len(tabs) < 2:
            raise StepError(f"Không thấy hàng tab video trên hồ sơ {self.app.name}")
        self.d.click(*(tabs[-1] if private else tabs[0]))
        human_pause(1.5, 2.5)
        # Bấm lại tab video đang chọn thì Lite mở menu sắp xếp; chọn "Mới nhất" để đóng menu
        # (back sẽ rời hồ sơ) và để bài mới nằm đầu lưới.
        newest = next((self.d(text=t, packageName=self.pkg) for t in T["lite_sort_newest"]
                       if self.d(text=t, packageName=self.pkg).exists), None)
        if newest is not None:
            newest.click()
            human_pause(1.0, 1.5)
        # Lưới hồ sơ Lite giữ bản cũ tới khi kéo xuống làm mới: bài vừa đăng không tự hiện.
        w, h = self.d.window_size()
        self.d.swipe(w // 2, int(h * 0.42), w // 2, int(h * 0.85), 0.4)
        human_pause(3.0, 4.0)

    def verify_post(self, caption: str, visibility: str | None,
                    timeout: float = 180, check_first: int = 3) -> tuple[bool, str, Path]:
        end = time.time() + timeout
        seen: list[str] = []
        while True:
            self._open_video_tab(private=visibility == "private")
            for x, y in self.grid_tiles()[:check_first]:
                self.d.click(x, y)
                desc = self.d(resourceIdMatches=r".*:id/desc$")
                text = desc.get_text() if desc.wait(timeout=8) else ""
                seen.append(text)
                if text and caption_matches(text, caption):
                    shot = self.snapshot("verified")
                    self.d.press("back")
                    tab = "riêng tư" if visibility == "private" else "video"
                    return True, f"thấy ở tab {tab} (Lite): {text!r}", shot
                self.d.press("back")
                human_pause(1.0, 1.5)
                self.go_profile()
            if time.time() > end:
                break
            log.info("Chưa thấy bài (có thể đang upload), thử lại sau 15s")
            time.sleep(15)
        shot = self.snapshot("unverified")
        return False, f"sau {timeout:.0f}s không thấy; caption các ô đã mở: {seen[-check_first:]}", shot

    # ---------- video 0 lượt xem (dùng TikTokPoster.zero_views) ----------
    def _open_public_grid(self) -> None:
        self._open_video_tab(private=False)

    def _player_video(self) -> ZeroViewVideo | None:
        """Trình phát Lite: caption (id desc), "· 2 ngày trước" cạnh tên, "590 lượt xem" ở thanh dưới."""
        desc = self.d(resourceIdMatches=r".*:id/desc$", packageName=self.pkg)
        if not desc.wait(timeout=8):
            return None
        root = etree.fromstring(self.d.dump_hierarchy(compressed=False).encode())
        texts = [(n.get("text") or "").replace("\xa0", " ").strip() for n in root.iter("node")
                 if n.get("package") == self.pkg]
        label = next((t.lstrip("· ").strip() for t in texts if t.startswith("·")), "")
        when, precision = parse_post_time(label)
        views = next((parse_count(t) for t in texts if re.search(r"lượt xem$|\bviews?$", t, re.I)), None)
        return ZeroViewVideo(_norm(desc.get_text() or ""), when, label, precision, views)

    def _private_option(self, timeout: float = 8) -> tuple[tuple[int, int], bool]:
        """Sheet "Cài đặt quyền riêng tư" của Lite là React Native: chỉ có các nút tròn (desc "ON,…"/"OFF,…"),
        chữ "Chỉ bạn" không có trong cây giao diện -> tìm bằng OCR rồi lấy nút tròn cùng hàng."""
        end = time.time() + timeout
        while True:
            root = etree.fromstring(self.d.dump_hierarchy(compressed=False).encode())
            radios = []
            for n in root.iter("node"):
                d = n.get("content-desc") or ""
                if n.get("package") == self.pkg and re.match(r"(ON|OFF),", d):
                    x1, y1, x2, y2 = map(int, re.findall(r"\d+", n.get("bounds")))
                    radios.append(((x1 + x2) // 2, y1, y2, d.startswith("ON")))
            if radios:
                rows = [y + h // 2 for y, x, w, h, t in self.ocr_screen()
                        if any(ocr_same(t, s) for s in T["vis_private_row"])]
                for cx, y1, y2, on in radios:
                    if any(y1 - 40 <= r <= y2 + 40 for r in rows):
                        return (cx, (y1 + y2) // 2), on
            if time.time() > end:
                raise StepError(f"Không thấy lựa chọn {T['vis_private_row'][0]!r} trong Cài đặt quyền riêng tư")
            time.sleep(0.5)

    # ---------- tài khoản ----------
    def current_account(self) -> str:
        self.go_profile()
        return self._handle().get_text().lstrip("@").strip()

    def _open_switcher(self) -> None:
        self.go_profile()
        b = self._handle().info["bounds"]
        # Tên hiển thị (có ⌄) nằm ngay trên @username.
        name = next((el for el in self.d(className="android.widget.Button", packageName=self.pkg)
                     if el.info["bounds"]["bottom"] <= b["top"] + 10
                     and el.info["bounds"]["bottom"] >= b["top"] - 80), None)
        if name is None:
            raise StepError(f"Không thấy tên hiển thị trên hồ sơ {self.app.name}")
        name.click()
        self.find("switch_title", timeout=8)
        human_pause(0.8, 1.2)

    def _close_switcher(self) -> None:
        if any(self.d(text=t).exists for t in T["switch_title"]):
            self.d.press("back")
            human_pause(0.6, 1.0)

    def _switcher_rows(self) -> dict[str, object]:
        top = self.find("switch_title").info["bounds"]["bottom"]
        skip = set(T["add_account"] + T["switch_title"])
        rows = {}
        for el in self.d(className="android.widget.TextView", packageName=self.pkg):
            info = el.info
            text = (info.get("text") or "").strip()
            if text and text not in skip and info["bounds"]["top"] > top:
                rows.setdefault(text.lstrip("@"), el)
        return rows

    def list_accounts(self) -> tuple[list[str], str]:
        current = self.current_account()
        self._open_switcher()
        names = list(self._switcher_rows())
        self._close_switcher()
        return names, current

    def switch_account(self, username: str) -> None:
        username = username.lstrip("@")
        if self.current_account() == username:
            log.info("Lite đang dùng sẵn tài khoản @%s", username)
            return
        self._open_switcher()
        rows = self._switcher_rows()
        if username not in rows:
            self._close_switcher()
            raise StepError(f"Tài khoản @{username} chưa đăng nhập trong {self.app.name} trên máy này")
        rows[username].click()
        log.info("Lite chuyển sang @%s", username)
        human_pause(5.0, 7.0)
        now = self.current_account()
        if now != username:
            raise StepError(f"Chuyển tài khoản {self.app.name} thất bại: đang là @{now}, cần @{username}")


# ---------------------------------------------------------------------------
# Bản nhân bản trong hồ sơ Island: giao diện y hệt, chỉ khác hồ sơ (user) — xem AppSpec.profile.
# ---------------------------------------------------------------------------

class TikTokIslandPoster(TikTokPoster):
    APP = "tiktok_island"


class LiteIslandPoster(LitePoster):
    APP = "lite_island"


class StudioIslandPoster(StudioPoster):
    APP = "studio_island"


# Bản song song (XSpace của MIUI): như Island, chỉ khác tên hồ sơ.
class TikTokXSpacePoster(TikTokPoster):
    APP = "tiktok_xspace"


class LiteXSpacePoster(LitePoster):
    APP = "lite_xspace"


class StudioXSpacePoster(StudioPoster):
    APP = "studio_xspace"


class TikTokModPoster(TikTokPoster):
    """TikTok quốc tế đã mod (com.zhiliaoapp.musically): cùng giao diện với TikTok, chỉ khác package — xem APPS."""
    APP = "tiktok_mod"


POSTERS: dict[str, type[TikTokPoster]] = {
    "tiktok": TikTokPoster, "lite": LitePoster, "studio": StudioPoster,
    "tiktok_island": TikTokIslandPoster, "lite_island": LiteIslandPoster, "studio_island": StudioIslandPoster,
    "tiktok_xspace": TikTokXSpacePoster, "lite_xspace": LiteXSpacePoster, "studio_xspace": StudioXSpacePoster,
    "tiktok_mod": TikTokModPoster,
}


def make_poster(serial: str | None, app: str = "tiktok", debug_dir: Path = Path("debug")) -> TikTokPoster:
    if app not in POSTERS:
        raise StepError(f"Chưa hỗ trợ app {app!r} (có: {', '.join(POSTERS)})")
    return POSTERS[app](serial, debug_dir)
