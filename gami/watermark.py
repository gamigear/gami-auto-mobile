"""Chồng logo (watermark) lên video bằng ffmpeg — mỗi tài khoản một logo, gắn vào bài "Từ link" (gami/app/watermarks.py).

- Logo là ảnh người dùng tải lên (PNG/JPG/WebP), lưu lại thành PNG có kênh trong suốt, cắt bỏ viền trong suốt thừa.
  ffmpeg Homebrew trên Mac không có bộ lọc drawtext, nên chỉ chồng ảnh (overlay), không vẽ chữ.
- Cỡ = chiều rộng logo theo % chiều rộng khung (logo dọc thì giới hạn cao tối đa 25% khung).
- Vị trí tính theo vùng an toàn của TikTok: chừa thanh tab ở trên (8% chiều cao) và caption ở dưới (15%).
- Hình mã hoá lại libx264 CRF 18 (video đã qua chuyển khung, giữ chất lượng cao cho lần mã hoá thứ hai);
  âm thanh giữ nguyên (copy).
"""

from __future__ import annotations

import io
import json
import subprocess
from pathlib import Path

from .reframe import W, H, ReframeError, probe
from .tiktok import StepError

POSITIONS = {"tl": "Trên trái", "tr": "Trên phải", "ml": "Giữa trái", "mr": "Giữa phải",
             "bl": "Dưới trái", "br": "Dưới phải"}
DEFAULTS = {"on": False, "logo": "", "pos": "tl", "opacity": 80, "size": 22}
OPACITY = (10, 100)     # % độ đậm
SIZE = (5, 60)          # % chiều rộng khung
MAX_LOGO_H = 0.25       # logo dọc: cao tối đa 25% khung
MARGIN_X, TOP, BOTTOM = 0.04, 0.08, 0.15
MAX_LOGO_PX = 1600      # logo lưu lại không quá 1600 px mỗi chiều
MAX_UPLOAD = 10 * 1024 * 1024
IMAGE_FORMATS = {"PNG", "JPEG", "WEBP"}

_X = {"l": f"W*{MARGIN_X}", "r": f"W-w-W*{MARGIN_X}"}
_Y = {"t": f"H*{TOP}", "m": "(H-h)/2", "b": f"H-h-H*{BOTTOM}"}


class WatermarkError(StepError):
    pass


def normalize(raw) -> dict:
    """accounts.watermark (JSON hoặc dict, có thể rỗng / hỏng) -> cài đặt đủ trường, giá trị nằm trong khoảng cho phép."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw.strip() else {}
        except ValueError:
            raw = {}
    s = {**DEFAULTS, **(raw if isinstance(raw, dict) else {})}
    s = {k: s[k] for k in DEFAULTS}
    if s["pos"] not in POSITIONS:
        s["pos"] = DEFAULTS["pos"]
    for key, (lo, hi) in (("opacity", OPACITY), ("size", SIZE)):
        try:
            s[key] = min(hi, max(lo, int(s[key])))
        except (TypeError, ValueError):
            s[key] = DEFAULTS[key]
    s["logo"] = Path(str(s["logo"] or "")).name
    s["on"] = bool(s["on"]) and bool(s["logo"])
    return s


def describe(s: dict) -> str:
    return f"{POSITIONS[s['pos']]} · đậm {s['opacity']}% · rộng {s['size']}%"


# ---------------- logo ----------------
def save_logo(data: bytes, dest: Path) -> tuple[int, int]:
    """Ảnh tải lên -> dest (PNG RGBA, đã cắt viền trong suốt, thu nhỏ nếu quá lớn). Trả về (rộng, cao)."""
    from PIL import Image, ImageOps

    if len(data) > MAX_UPLOAD:
        raise WatermarkError(f"Ảnh logo quá lớn (tối đa {MAX_UPLOAD // 1048576} MB)")
    try:
        im = Image.open(io.BytesIO(data))
        fmt = im.format
        im.load()
    except Exception:       # không phải ảnh, ảnh hỏng, ảnh quá nhiều điểm ảnh (DecompressionBombError)
        raise WatermarkError("Không đọc được ảnh logo — dùng ảnh PNG, JPG hoặc WebP") from None
    if fmt not in IMAGE_FORMATS:
        raise WatermarkError(f"Logo phải là ảnh PNG, JPG hoặc WebP (đang là {fmt or 'không rõ'})")
    im = ImageOps.exif_transpose(im).convert("RGBA")
    box = im.getchannel("A").getbbox()
    if box is None:
        raise WatermarkError("Ảnh logo trong suốt hoàn toàn")
    im = im.crop(box)
    im.thumbnail((MAX_LOGO_PX, MAX_LOGO_PX), Image.Resampling.LANCZOS)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.stem + ".part.png")
    im.save(tmp, "PNG", optimize=True)
    tmp.replace(dest)
    return im.size


def logo_size(logo: Path) -> tuple[int, int]:
    from PIL import Image
    try:
        with Image.open(logo) as im:
            return im.size
    except Exception:
        raise WatermarkError(f"Không đọc được file logo {logo.name} — tải lại logo") from None


# ---------------- ffmpeg ----------------
def geometry(video_w: int, video_h: int, logo_w: int, logo_h: int, s: dict) -> tuple[int, int]:
    """Kích thước logo (px) trên khung video_w × video_h."""
    lw = video_w * s["size"] / 100
    lh = lw * logo_h / logo_w
    if lh > video_h * MAX_LOGO_H:
        lh = video_h * MAX_LOGO_H
        lw = lh * logo_w / logo_h
    return max(2, round(lw)), max(2, round(lh))


def overlay_graph(s: dict, lw: int, lh: int) -> str:
    """Bộ lọc: [0:v] = video, [1:v] = logo. Chưa gắn nhãn đầu ra (người gọi nối thêm bộ lọc + nhãn)."""
    x, y = _X[s["pos"][1]], _Y[s["pos"][0]]
    return (f"[1:v]scale={lw}:{lh}:flags=lanczos,format=rgba,colorchannelmixer=aa={s['opacity'] / 100:.2f}[wm];"
            f"[0:v][wm]overlay=x={x}:y={y}:eval=init")


def _probe(path: Path) -> dict:
    try:
        return probe(path)
    except ReframeError as e:
        raise WatermarkError(str(e)) from None


def apply(src: Path, dest: Path, logo: Path, s: dict) -> dict:
    """dest = src có logo. Trả về {width, height, duration, has_audio} của dest."""
    src_info = _probe(src)
    lw, lh = geometry(src_info["width"], src_info["height"], *logo_size(logo), s)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.stem + ".part" + dest.suffix)
    base = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-i", str(logo),
            "-filter_complex", overlay_graph(s, lw, lh) + ",format=yuv420p[v]",
            "-map", "[v]", "-map", "0:a?", "-c:v", "libx264", "-crf", "18", "-preset", "veryfast",
            "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
    r = subprocess.run(base + ["-c:a", "copy", str(tmp)], capture_output=True, text=True)
    if r.returncode != 0:        # codec âm thanh không chép được vào MP4 -> mã hoá lại AAC
        r = subprocess.run(base + ["-c:a", "aac", "-b:a", "192k", str(tmp)], capture_output=True, text=True)
    if r.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise WatermarkError(f"ffmpeg lỗi khi gắn logo: {r.stderr.strip()[-400:]}")
    out = _probe(tmp)
    problems = []
    if src_info["has_audio"] and not out["has_audio"]:
        problems.append("mất tiếng")
    if abs(out["duration"] - src_info["duration"]) > 0.3:
        problems.append(f"thời lượng {out['duration']:.1f}s khác nguồn {src_info['duration']:.1f}s")
    if (out["width"], out["height"]) != (src_info["width"], src_info["height"]):
        problems.append(f"kích thước ra {out['width']}×{out['height']}")
    if problems:
        tmp.unlink(missing_ok=True)
        raise WatermarkError("Video sau khi gắn logo không đạt: " + ", ".join(problems))
    tmp.replace(dest)
    return out


def preview(src: Path | None, logo: Path, s: dict, out: Path, width: int = 360) -> None:
    """Ảnh JPEG một khung hình có logo (cùng bộ lọc với apply). src None -> nền xám 1080×1920."""
    if src is not None:
        info = _probe(src)
        inputs = ["-ss", f"{min(1.0, info['duration'] / 2):.2f}", "-i", str(src)]
    else:
        info = {"width": W, "height": H}
        inputs = ["-f", "lavfi", "-i", f"color=c=0x30343b:s={W}x{H}"]
    lw, lh = geometry(info["width"], info["height"], *logo_size(logo), s)
    out.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-i", str(logo),
                        "-filter_complex", overlay_graph(s, lw, lh) + f",scale={width}:-2[v]",
                        "-map", "[v]", "-frames:v", "1", "-q:v", "3", str(out)], capture_output=True, text=True)
    if r.returncode != 0 or not out.is_file():
        raise WatermarkError(f"Không tạo được ảnh xem trước: {r.stderr.strip()[-300:]}")

