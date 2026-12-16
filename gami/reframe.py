"""Chuyển video sang khung dọc 1080×1920 (9:16) cho TikTok bằng ffmpeg.

Krillin xuất video đúng tỷ lệ nguồn. Ở đây:
- nguồn đã dọc (cao/rộng ≥ 1,7): chỉ đưa về 1080×1920 (thêm viền đen nếu lệch tỷ lệ chút ít);
- nguồn ngang/vuông: `blur` = video gốc nằm giữa nền mờ của chính nó (giữ trọn khung),
  `crop` = cắt giữa cho kín màn hình (mất hai bên), `keep` = giữ nguyên tỷ lệ, không mã hoá lại.
Âm thanh giữ nguyên (copy), không đụng tới bản phối của Krillin.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

W, H = 1080, 1920
MODES = ("blur", "crop", "keep")
VERTICAL_RATIO = 1.7

_FIT = f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1"
FILTERS = {
    "vertical": _FIT,
    "blur": (f"split[a][b];[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=20[bg];"
             f"[b]scale={W}:-2[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1"),
    "crop": f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1",
}


class ReframeError(RuntimeError):
    pass


def probe(path: Path) -> dict:
    """{width, height, duration, has_audio} — width/height đã tính cả xoay (video quay dọc trên điện thoại)."""
    r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise ReframeError(f"ffprobe không đọc được {path.name}: {r.stderr.strip()[:300]}")
    return probe_info(json.loads(r.stdout), path.name)


def probe_info(info: dict, name: str) -> dict:
    """Kết quả `ffprobe -print_format json -show_streams -show_format` -> {width, height, duration, has_audio}."""
    video = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), None)
    if not video:
        raise ReframeError(f"{name} không có luồng hình")
    w, h = int(video["width"]), int(video["height"])
    rotation = 0
    for sd in video.get("side_data_list", []):
        if "rotation" in sd:
            rotation = int(sd["rotation"])
    if "rotate" in video.get("tags", {}):
        rotation = int(video["tags"]["rotate"])
    if abs(rotation) % 180 == 90:
        w, h = h, w
    return {
        "width": w, "height": h,
        "duration": float(info.get("format", {}).get("duration") or video.get("duration") or 0),
        "has_audio": any(s.get("codec_type") == "audio" for s in info.get("streams", [])),
    }


def plan(info: dict, mode: str) -> str | None:
    """Tên bộ lọc sẽ dùng, None = giữ nguyên file."""
    if mode not in MODES:
        raise ReframeError(f"Kiểu khung không hợp lệ: {mode}")
    if mode == "keep":
        return None
    if info["width"] == W and info["height"] == H:
        return None
    if info["height"] / info["width"] >= VERTICAL_RATIO:
        return "vertical"
    return mode


def reframe(src: Path, dest: Path, mode: str = "blur") -> dict:
    """Ghi dest = src ở khung 1080×1920. Trả về {width, height, duration, has_audio, filter}."""
    src_info = probe(src)
    kind = plan(src_info, mode)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.stem + ".part" + dest.suffix)
    if kind is None:
        shutil.copyfile(src, tmp)
    else:
        base = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-filter_complex", f"[0:v]{FILTERS[kind]}[v]",
                "-map", "[v]", "-map", "0:a?", "-c:v", "libx264", "-crf", "20", "-preset", "medium",
                "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
        r = subprocess.run(base + ["-c:a", "copy", str(tmp)], capture_output=True, text=True)
        if r.returncode != 0:        # codec âm thanh không chép được vào MP4 -> mã hoá lại AAC
            r = subprocess.run(base + ["-c:a", "aac", "-b:a", "192k", str(tmp)], capture_output=True, text=True)
        if r.returncode != 0:
            tmp.unlink(missing_ok=True)
            raise ReframeError(f"ffmpeg lỗi khi chuyển khung: {r.stderr.strip()[-400:]}")
    out = probe(tmp)
    problems = []
    if src_info["has_audio"] and not out["has_audio"]:
        problems.append("mất tiếng")
    if abs(out["duration"] - src_info["duration"]) > 0.3:
        problems.append(f"thời lượng {out['duration']:.1f}s khác nguồn {src_info['duration']:.1f}s")
    if kind is not None and (out["width"], out["height"]) != (W, H):
        problems.append(f"kích thước ra {out['width']}×{out['height']}")
    if problems:
        tmp.unlink(missing_ok=True)
        raise ReframeError("Video sau khi chuyển khung không đạt: " + ", ".join(problems))
    tmp.replace(dest)
    return {**out, "filter": kind or "copy", "source": src_info}
