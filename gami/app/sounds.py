"""Nhạc thay âm gốc cho bài TikTok (Android TikTok / Studio, cả bản Island) — thao tác trên máy ở gami/tiktok_sound.py.

Lưu trong DB:
- accounts.sounds: JSON {"favorites": [...], "recent": [...], "at": giờ đọc, "error": lỗi lần làm mới gần nhất};
  mỗi nhạc {"title", "author", "duration"}, đọc trên máy bằng nút "Làm mới".
- accounts.sound_default: nhạc mặc định của kênh ('' = giữ âm gốc).
- posts.sound: '' = theo mặc định kênh (lúc chạy bài), 'original' = giữ âm gốc, JSON = nhạc chọn riêng cho bài.

Một lựa chọn nhạc: {"title", "author", "duration", "tab": favorites|recent, "orig": 0..200, "music": 1..200,
"fallback": fail|original}. orig/music là âm lượng theo thang của TikTok (100 = như cũ, orig 0 = tắt âm gốc);
fallback = không thấy nhạc trên máy thì báo lỗi (fail) hay vẫn đăng với âm gốc (original).

Bài lồng tiếng (source 'krillin') có lời thoại trong âm gốc: nhạc mặc định kênh mà tắt âm gốc thì với bài này đổi
thành trộn (âm gốc 100, nhạc nhỏ lại). Bài chọn riêng thì làm đúng như chọn — giao diện đã cảnh báo.
"""

from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..posters import APPS, StepError
from ..tiktok_sound import SOUND_APPS, TABS, SoundError, clean, read_lists
from . import db, proxies

log = logging.getLogger("gami.sounds")
router = APIRouter()

ORIGINAL = "original"
DUB_MUSIC = 40          # bài lồng tiếng theo nhạc mặc định kênh: nhạc nhỏ hơn lời thoại
MAX_LIST = 100


# ---------------- lựa chọn nhạc ----------------
def clean_choice(v) -> dict:
    """Kiểm tra + chuẩn hoá một lựa chọn nhạc (dict hoặc chuỗi JSON). Sai thì HTTPException 400."""
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            raise HTTPException(400, "Nhạc không hợp lệ") from None
    if not isinstance(v, dict):
        raise HTTPException(400, "Nhạc không hợp lệ")
    title = clean(str(v.get("title") or ""))[:200]
    if not title:
        raise HTTPException(400, "Chưa chọn nhạc")
    tab = v.get("tab") or "favorites"
    if tab not in TABS:
        raise HTTPException(400, "tab nhạc phải là favorites hoặc recent")
    try:
        orig, music = int(v.get("orig", 0)), int(v.get("music", 100))
    except (TypeError, ValueError):
        raise HTTPException(400, "Âm lượng phải là số") from None
    if not (0 <= orig <= 200 and 1 <= music <= 200):
        raise HTTPException(400, "Âm lượng: âm gốc 0–200, nhạc 1–200 (100 = như cũ)")
    fallback = v.get("fallback") or "fail"
    if fallback not in ("fail", ORIGINAL):
        raise HTTPException(400, "fallback phải là fail hoặc original")
    return {"title": title, "author": clean(str(v.get("author") or ""))[:200],
            "duration": clean(str(v.get("duration") or ""))[:16], "tab": tab, "orig": orig, "music": music,
            "fallback": fallback}


def post_value(v) -> str:
    """Giá trị posts.sound từ API: None/'' = theo kênh, 'original' = giữ âm gốc, dict/JSON = nhạc chọn."""
    if v is None or v == "":
        return ""
    if v == ORIGINAL:
        return ORIGINAL
    return json.dumps(clean_choice(v), ensure_ascii=False)


def parse(raw: str | None):
    """posts.sound / accounts.sound_default -> None ('' ), 'original', hoặc dict."""
    if not raw:
        return None
    if raw == ORIGINAL:
        return ORIGINAL
    try:
        v = json.loads(raw)
    except ValueError:
        log.warning("Nhạc lưu sai định dạng: %r", raw[:100])
        return None
    return v if isinstance(v, dict) and v.get("title") else None


def check_app(account: dict | None, sound: str) -> None:
    """Bài có chọn nhạc riêng chỉ được gán cho kênh ở app hỗ trợ chọn nhạc."""
    if account and isinstance(parse(sound), dict) and account["platform"] not in SOUND_APPS:
        raise HTTPException(400, f"Chưa hỗ trợ chọn nhạc trên {APPS[account['platform']].name} — đổi nhạc của bài về "
                                 "\"Giữ âm gốc\" để đăng")


def resolve(p: dict) -> tuple[dict | None, str]:
    """Nhạc worker sẽ gắn cho bài p (cần p['sound'], p['sound_default'], p['source'], p['platform'])
    -> (lựa chọn | None = giữ âm gốc, ghi chú)."""
    raw = p.get("sound") or ""
    if raw == ORIGINAL:
        return None, ""
    channel = not raw
    choice = parse(p.get("sound_default") if channel else raw)
    if not isinstance(choice, dict):
        if raw:
            raise SoundError("Nhạc của bài lưu sai định dạng — chọn lại nhạc")
        return None, ""
    if p.get("platform") not in SOUND_APPS:
        if channel:
            return None, ""
        raise SoundError(f"Chưa hỗ trợ chọn nhạc trên {APPS[p['platform']].name}")
    note = ""
    if channel and p.get("source") == "krillin" and choice.get("orig", 0) == 0:
        choice = {**choice, "orig": 100, "music": min(int(choice.get("music", 100)), DUB_MUSIC)}
        note = "Bài lồng tiếng: trộn nhạc mặc định của kênh với âm gốc (không tắt lời thoại)"
    return choice, note


# ---------------- danh sách nhạc của kênh ----------------
def lists(account: dict) -> dict:
    out = {"favorites": [], "recent": [], "at": None, "error": ""}
    try:
        v = json.loads(account.get("sounds") or "{}")
    except ValueError:
        v = {}
    if isinstance(v, dict):
        out.update({k: v[k] for k in out if k in v})
    return out


def info(account: dict) -> dict:
    """Nhạc của kênh cho giao diện (gắn vào /api/accounts)."""
    default = parse(account.get("sound_default"))
    return {"supported": account["platform"] in SOUND_APPS, **lists(account),
            "default": default if isinstance(default, dict) else None}


def _account(account_id: int) -> dict:
    a = db.row("SELECT * FROM accounts WHERE id = ? AND deleted_at IS NULL", account_id)
    if not a:
        raise HTTPException(404, "Không có tài khoản này")
    if a["platform"] not in SOUND_APPS:
        raise HTTPException(400, f"Chưa hỗ trợ chọn nhạc trên {APPS[a['platform']].name}")
    return a


def sample_video() -> Path:
    """Video mẫu 3 giây (đen, không tiếng) để vào màn chỉnh sửa đọc danh sách nhạc; tạo một lần bằng ffmpeg."""
    path = db.DATA_DIR / "sound_probe.mp4"
    if path.is_file() and path.stat().st_size > 0:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp.mp4")
    r = subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=black:s=720x1280:r=30:d=3",
         "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", "3", "-c:v", "libx264", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-shortest", str(tmp)], capture_output=True, text=True)
    if r.returncode != 0 or not tmp.is_file():
        raise StepError(f"Không tạo được video mẫu: {r.stderr.strip()[-300:]}")
    tmp.replace(path)
    return path


@router.get("/api/accounts/{account_id}/sounds")
def get_sounds(account_id: int):
    return info(_account(account_id))


@router.post("/api/accounts/{account_id}/sounds/refresh")
def refresh_sounds(account_id: int):
    """Đọc lại nhạc Yêu thích + Gần đây trên máy (~1 phút): vào màn chỉnh sửa bằng video mẫu rồi thoát, không đăng."""
    from ..posters import make_poster
    from .worker import DeviceBusy, worker

    a = _account(account_id)
    old = lists(a)

    def op():
        if why := proxies.blocks_app(a["device_serial"], APPS[a["platform"]], a["id"]):
            raise StepError(why)
        proxies.ensure(a["device_serial"], account_id=a["id"])
        return read_lists(make_poster(a["device_serial"], a["platform"]), sample_video(), a["username"])
    try:
        found = worker.device_op(a["device_serial"], f"đọc danh sách nhạc {a['username']}", op)
    except DeviceBusy as e:
        raise HTTPException(409, f"Thiết bị đang bận: {e}") from None
    except Exception as e:   # StepError, hoặc máy rớt kết nối (adb / uiautomator2): báo rõ + lưu lên thẻ kênh
        why = str(e) if isinstance(e, StepError) else f"Không đọc được trên máy {a['device_serial']}: {e}"
        if not isinstance(e, StepError):
            log.warning("Đọc danh sách nhạc %s lỗi", a["username"], exc_info=True)
        db.update("accounts", "id", account_id, sounds=json.dumps({**old, "error": why[:300]}, ensure_ascii=False))
        raise HTTPException(502, why) from None
    data = {"favorites": found["favorites"][:MAX_LIST], "recent": found["recent"][:MAX_LIST], "at": db.now(),
            "error": ""}
    db.update("accounts", "id", account_id, sounds=json.dumps(data, ensure_ascii=False))
    log.info("Danh sách nhạc %s (%s): %d yêu thích, %d gần đây", a["username"], a["platform"],
             len(data["favorites"]), len(data["recent"]))
    return info({**a, "sounds": json.dumps(data)})


class DefaultBody(BaseModel):
    sound: dict | None = None       # None = giữ âm gốc


@router.put("/api/accounts/{account_id}/sound-default")
def set_default(account_id: int, body: DefaultBody):
    _account(account_id)
    value = json.dumps(clean_choice(body.sound), ensure_ascii=False) if body.sound else ""
    db.update("accounts", "id", account_id, sound_default=value)
    return {"ok": True, "default": parse(value) if value else None}
