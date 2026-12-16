"""Client HTTP cho dashboard KrillinAI ("Xưởng Việt hóa", repo krillin-vietsub) ở 127.0.0.1:8888.

Krillin tự tải video từ link (yt-dlp / Chromium), nhận dạng lời tiếng Trung, dịch sang tiếng Việt và
lồng tiếng VieNeu. Gami chỉ gọi API JSON của dashboard — không gọi CLI, không giữ key LLM nào.
Đổi địa chỉ bằng biến môi trường GAMI_KRILLIN_URL.
"""

from __future__ import annotations

import json
import os
import shutil
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE_URL = os.environ.get("GAMI_KRILLIN_URL", "http://127.0.0.1:8888").rstrip("/")
# Profile LLM trên dashboard Krillin (nút "Cấu hình AI"). Mặc định "claude-code" (shim gọi Claude, dịch nhanh và
# qua quality gate tốt hơn 9router); không có profile này hoặc đặt rỗng = profile đầu tiên đã lưu.
LLM_PROFILE = os.environ.get("GAMI_KRILLIN_LLM_PROFILE", "claude-code")
DEFAULT_VOICE = "Ngọc Huyền"
# Âm lượng giọng lồng tiếng Việt (%, Krillin cho 50–150, mặc định 125; mỗi nguồn được chuẩn về cùng độ to
# trước khi nhân %). 140 ≈ +1 dB so với 125: giọng Ái Cúc nổi hơn nhạc nền một chút.
VOICE_VOLUME = int(os.environ.get("GAMI_KRILLIN_VOICE_VOLUME", "140"))
# Loại video (content_style của Krillin) quyết định mức rút gọn lời Việt cho khớp nhịp và cách trộn giọng Trung gốc
# (bản HQ đã tách giọng Trung khỏi nhạc nền). Video kể chuyện nói liên tục: giọng Trung nhỏ hẳn và tự hạ mạnh khi
# giọng Việt nói để hai giọng không lẫn vào nhau.
CONTENT_STYLES = {
    "dialogue": {"label": "Đối thoại nhân vật", "music": 75, "vocal": 50, "ducking": "light"},
    "scenery": {"label": "Phong cảnh / ít lời", "music": 85, "vocal": 30, "ducking": "medium"},
    "story": {"label": "Kể chuyện / review", "music": 75, "vocal": 15, "ducking": "strong"},
}
DEFAULT_STYLE = "dialogue"


class KrillinError(RuntimeError):
    """Lỗi khi gọi Krillin. status = mã HTTP (0 = không kết nối được)."""

    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status

    @property
    def unreachable(self) -> bool:
        return self.status == 0


def _request(method: str, path: str, body: dict | None = None, timeout: float = 10) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE_URL + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"} if data else {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        msg = f"HTTP {e.code}"
        try:
            j = json.loads(e.read())
            msg = j.get("error") or j.get("detail") or msg
            if isinstance(msg, dict):
                msg = msg.get("message") or json.dumps(msg, ensure_ascii=False)
        except Exception:
            pass
        raise KrillinError(f"Krillin: {msg}", e.code) from None
    except (urllib.error.URLError, OSError) as e:
        reason = getattr(e, "reason", e)
        raise KrillinError(f"Không kết nối được Krillin ở {BASE_URL} ({reason})") from None
    return json.loads(raw) if raw else {}


def health() -> dict:
    return _request("GET", "/api/health", timeout=5)


def queue() -> dict:
    return _request("GET", "/api/queue", timeout=5)


def voices() -> list[dict]:
    return _request("GET", "/api/voices", timeout=10).get("voices", [])


def llm_selection() -> dict:
    """Profile LLM + model dịch/model nhiệm vụ đã lưu trên dashboard (giống lựa chọn mặc định của trang Krillin)."""
    profiles = _request("GET", "/api/llm/profiles", timeout=5).get("profiles", [])
    chosen = next((p for p in profiles if p["profile"]["profile_id"] == LLM_PROFILE), None) if LLM_PROFILE else None
    chosen = chosen or (profiles[0] if profiles else None)
    if not chosen:
        return {}       # Krillin dùng cấu hình legacy-env
    sel = chosen.get("selection") or {}
    out = {"llm_profile_id": chosen["profile"]["profile_id"]}
    if sel.get("translation_model"):
        out["translation_model"] = sel["translation_model"]
        out["task_model"] = sel.get("translation_review_model") or sel["translation_model"]
    return out


def audio_mix(quality: str, style: str = DEFAULT_STYLE, mute: bool = False) -> dict:
    """audio_mix gửi thiếu khoá sẽ lấy mặc định chung (mix_original) của Krillin, nên ghi rõ mode: bản HQ tách
    nhạc nền khỏi giọng Trung như mặc định HQ của dashboard; bản nhanh trộn nguyên âm thanh gốc.
    mute (tuỳ chọn "Tắt tiếng gốc"): mode replace — video ra chỉ còn giọng lồng tiếng, bỏ cả nhạc nền lẫn giọng Trung."""
    s = CONTENT_STYLES.get(style) or CONTENT_STYLES[DEFAULT_STYLE]
    if mute:
        return {"mode": "replace", "voice_volume": VOICE_VOLUME}
    if quality != "high":
        return {"mode": "mix_original", "voice_volume": VOICE_VOLUME,
                "ducking": True, "ducking_strength": s["ducking"]}
    return {"mode": "separate_background", "original_volume": s["music"], "vocal_volume": s["vocal"],
            "voice_volume": VOICE_VOLUME, "ducking": True, "ducking_strength": s["ducking"]}


def create_batch(url: str, voice_id: str = "", quality: str = "high", style: str = DEFAULT_STYLE,
                 uploaded: str = "", mute: bool = False) -> dict:
    """1 link = 1 batch 1 item. Không burn phụ đề Việt (vietsub làm trong CapCut từ file SRT).
    uploaded: đường dẫn Krillin trả từ upload() — Krillin xử lý file đó thay vì tự tải link (trang cần đăng nhập).
    mute: tắt tiếng gốc, chỉ giữ giọng lồng tiếng (xem audio_mix)."""
    body = {
        "inputs": [{"type": "upload", "input": uploaded, "input_name": url} if uploaded else {"type": "url", "input": url}],
        "embed_subtitles": False,
        "translation_source": "auto",
        "translation_quality": quality,
        "audio_mix": audio_mix(quality, style, mute),
        "content_style": style if style in CONTENT_STYLES else DEFAULT_STYLE,
        **llm_selection(),
    }
    if voice_id:
        body["voice_id"] = voice_id
    else:
        body["voice"] = DEFAULT_VOICE
    return _request("POST", "/api/batches", body, timeout=30)


def upload(path: Path, name: str, timeout: float = 600) -> str:
    """Đẩy 1 video lên vùng tải lên của dashboard (POST /api/uploads, body là byte file) → đường dẫn để create_batch."""
    size = path.stat().st_size
    req = urllib.request.Request(f"{BASE_URL}/api/uploads?{urllib.parse.urlencode({'name': name})}", method="POST",
                                 data=path.open("rb"), headers={"Content-Length": str(size),
                                                                "Content-Type": "application/octet-stream"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            out = json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("error") or f"HTTP {e.code}"
        except Exception:
            msg = f"HTTP {e.code}"
        raise KrillinError(f"Krillin: tải video lên lỗi: {msg}", e.code) from None
    except (urllib.error.URLError, OSError) as e:
        raise KrillinError(f"Không kết nối được Krillin ở {BASE_URL} ({getattr(e, 'reason', e)})") from None
    finally:
        req.data.close()
    if not out.get("path"):
        raise KrillinError("Krillin không trả đường dẫn file vừa tải lên", 502)
    return out["path"]


def get_batch(batch_id: str) -> dict:
    return _request("GET", f"/api/batches/{batch_id}")


def queue_action(batch_id: str, item_id: str, action: str) -> dict:
    """action: cancel | retry | continue_low_source | skip_low_source"""
    return _request("PATCH", f"/api/queue/{batch_id}/{item_id}", {"action": action})


def download(path: str, dest: Path, timeout: float = 300) -> Path:
    """Tải 1 file thành phẩm (path dạng /api/batches/…/files/<tên>) về dest (ghi file tạm rồi đổi tên)."""
    if not path.startswith("/api/batches/"):
        raise KrillinError(f"Đường dẫn file Krillin không hợp lệ: {path}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    try:
        with urllib.request.urlopen(BASE_URL + path, timeout=timeout) as r, tmp.open("wb") as out:
            shutil.copyfileobj(r, out, 1 << 20)
    except urllib.error.HTTPError as e:
        tmp.unlink(missing_ok=True)
        raise KrillinError(f"Krillin: tải {Path(path).name} lỗi HTTP {e.code}", e.code) from None
    except (urllib.error.URLError, OSError) as e:
        tmp.unlink(missing_ok=True)
        raise KrillinError(f"Không tải được {Path(path).name} từ Krillin ({getattr(e, 'reason', e)})") from None
    tmp.replace(dest)
    return dest
