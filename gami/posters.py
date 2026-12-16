"""Danh sách poster theo app: TikTok / TikTok Lite / TikTok Studio / Facebook / YouTube (Android),
TikTok trên iPhone, YouTube / Instagram đăng bằng Chrome trên Mac."""

from __future__ import annotations

from pathlib import Path

from .ios import IOSTikTokPoster, ios_devices
from .social import FacebookPoster, YouTubePoster
from .tiktok import APPS, POSTERS as _TIKTOK, PostJob, PostResult, StepError, TikTokPoster, caption_len, shorten_caption
from .tiktok_sound import SOUND_APPS     # chọn nhạc thay âm gốc: TikTok + Studio, cả bản Island
from .web_post import POSTERS as _WEB

POSTERS: dict[str, type[TikTokPoster]] = {**_TIKTOK, "facebook": FacebookPoster, "youtube": YouTubePoster,
                                          "ios_tiktok": IOSTikTokPoster, **_WEB}

# App chạy trên iPhone (thiết bị nhận diện bằng UDID qua pymobiledevice3, không phải adb).
IOS_APPS = {"ios_tiktok"}

# Đăng bằng Chrome trên Mac: tài khoản nằm ở thiết bị "web" (db.WEB_SERIAL), mỗi kênh một hồ sơ Chrome.
BROWSER_APPS = set(_WEB)

# Lệnh "lưu nháp trong app" chỉ có ở các app TikTok.
DRAFT_APPS = set(_TIKTOK) | IOS_APPS
# Công tắc "Nội dung do AI tạo" ở màn Đăng: các app TikTok (đã kiểm tra trên Lite và iPhone); YouTube / Instagram
# trên web: "nội dung đã qua chỉnh sửa" / "nhãn AI" (không thấy thì không đăng).
AI_LABEL_APPS = set(_TIKTOK) | IOS_APPS | BROWSER_APPS
# Mọi app TikTok: caption quá hashtags.MAX_HASHTAGS hashtag thì TikTok không đăng.
TIKTOK_APPS = set(_TIKTOK) | IOS_APPS
# Ô mô tả chỉ nhận tối đa CAPTION_MAX ký tự (đếm UTF-16 như tiktok.caption_len): TikTok Lite (cả Island) 150. Poster
# tự cắt lúc đăng (shorten_caption); giao diện đọc bảng này qua /api/state (caption_limits) để báo trước kèm bản xem
# trước (static/caption.js chép lại shorten_caption), bài "Từ link" tạo sẵn mô tả vừa giới hạn.
CAPTION_LIMITS = {k: P.CAPTION_MAX for k, P in POSTERS.items() if getattr(P, "CAPTION_MAX", None)}


def fit_caption(caption: str, app: str | None) -> str:
    """Caption như app `app` sẽ đăng: dài quá giới hạn ô mô tả của app thì cắt (giữ hashtag cuối), không thì giữ nguyên."""
    limit = CAPTION_LIMITS.get(app or "")
    if not limit or caption_len(caption.strip()) <= limit:
        return caption
    return shorten_caption(caption, limit)


def make_poster(serial: str | None, app: str = "tiktok", debug_dir: Path = Path("debug")) -> TikTokPoster:
    if app not in POSTERS:
        raise StepError(f"Chưa hỗ trợ app {app!r} (có: {', '.join(POSTERS)})")
    return POSTERS[app](serial, debug_dir)


__all__ = ["APPS", "POSTERS", "BROWSER_APPS", "CAPTION_LIMITS", "DRAFT_APPS", "AI_LABEL_APPS", "IOS_APPS", "TIKTOK_APPS", "SOUND_APPS", "ios_devices", "PostJob", "PostResult", "StepError", "TikTokPoster", "fit_caption", "make_poster"]
