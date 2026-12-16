"""Caption gợi ý cho bài "Từ link" không lồng tiếng: đọc mô tả gốc của video rồi nhờ Claude viết lại thành caption
TikTok tiếng Việt (hashtag gốc dịch sang hashtag Việt không dấu, bỏ @nhắc tên).

- Mô tả gốc Douyin: trang douyin.com chặn tải bằng HTTP thường (chỉ trả JS chống bot), nên mở trang video bằng Chrome
  ẩn danh rồi đọc DOM: thẻ meta "lark:url:video_title" / <title> chứa đúng mô tả + hashtag. Chrome trên Mac không chạy
  xong --virtual-time-budget (DOM rỗng), nên dùng --timeout: dừng tải sau DOUYIN_WAIT_MS rồi xuất DOM.
- Trang khác (Xiaohongshu, YouTube…): yt-dlp đọc description / title, không tải video.
- Viết lại: gọi API dạng OpenAI của shim Claude mà Krillin dùng để dịch (launchd ai.krillin.claude-shim, cổng 20140,
  chạy `claude -p`), nên Gami không giữ key nào. Đổi bằng env GAMI_CAPTION_LLM_URL / GAMI_CAPTION_LLM_MODEL.
"""

from __future__ import annotations

import html
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

from .hashtags import MAX_HASHTAGS
from .source_video import CHROME, YTDLP, chrome_ua, is_douyin

LLM_URL = os.environ.get("GAMI_CAPTION_LLM_URL", "http://127.0.0.1:20140/v1/chat/completions")
LLM_MODEL = os.environ.get("GAMI_CAPTION_LLM_MODEL", "claude-sonnet-5-5")
LLM_TIMEOUT = 125           # shim tự bỏ sau 118 giây
DOUYIN_WAIT_MS = 25000      # trang video Douyin cần ~20 s để qua bước chống bot và vẽ mô tả
CHROME_TIMEOUT = 75
DOUYIN_SESSIONS = 2         # phiên ẩn danh đôi khi bị chặn (trang chỉ có "视频数据加载中", không có <title>): thử phiên mới
YTDLP_TIMEOUT = 90
SOURCE_MAX = 1500           # mô tả gốc dài (YouTube…) chỉ gửi phần đầu
# Chrome chỉ cần trang, không cần byte video: chặn DNS các CDN video (như bộ tải Douyin của Krillin)
_BLOCK_MEDIA = "MAP *.douyinvod.com ~NOTFOUND, MAP *.zjcdn.com ~NOTFOUND"
_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")

SYSTEM = """Bạn viết caption TikTok tiếng Việt cho video lấy từ Douyin (hoặc trang video khác) đăng lại với tiếng gốc, \
không lồng tiếng. Đầu vào là mô tả gốc của video, thường là tiếng Trung.

Yêu cầu:
- Viết lại thành caption tiếng Việt tự nhiên, gọn, đúng giọng TikTok Việt. Giữ đúng ý gốc, không bịa thêm chi tiết, \
không thêm lời kêu gọi like/follow/share.
- Caption thường 1–3 câu. Mô tả gốc dài thì rút lại còn ý chính, không dịch từng câu.
- Giữ emoji nếu gốc có, không tự thêm emoji.
- Bỏ @nhắc tên tài khoản, lời quảng cáo của nền tảng (vd. @DOU+小助手, 上热门), dòng ghi tên nhạc nền (🎵…, BGM…) \
và chữ bị cắt cụt ở cuối mô tả.
- Hashtag gốc: dịch sang hashtag tiếng Việt không dấu, viết liền, chữ thường (vd. #射雕英雄传 → anhhungxadieu, \
#武侠 → kiemhiep). Tên riêng hoặc từ viết tắt tiếng Anh giữ nguyên (vd. AIGC). Bỏ hashtag vô nghĩa với người xem Việt \
(vd. 抖音, 热门, dou+). Tối đa {max_tags} hashtag, hashtag sát nội dung nhất đứng trước.
- Mô tả gốc đã là tiếng Việt thì chỉ sửa cho gọn.
- Mô tả gốc chỉ có hashtag: caption là một câu ngắn dựa trên các hashtag đó.

Chỉ trả về JSON trên một dòng, không giải thích:
{"caption": "<caption, không chứa hashtag>", "hashtags": ["<hashtag không có dấu #>"]}"""
# hashtag kênh được giữ trước, gợi ý chỉ lấp chỗ còn trống (krillin_jobs.with_hashtags)
SYSTEM = SYSTEM.replace("{max_tags}", str(MAX_HASHTAGS))


class CaptionError(RuntimeError):
    pass


# ---------------------------------------------------------------- mô tả gốc
def fetch(url: str) -> str:
    """Mô tả gốc của video ('' nếu video không có mô tả). Lỗi mở trang -> CaptionError."""
    if not is_douyin(url):
        return _ytdlp_desc(url)
    for _ in range(DOUYIN_SESSIONS):
        dom = _douyin_dom(url)
        if "lark:url:video_title" in dom or re.search(r"<title[^>]*>\s*[^<\s]", dom, re.I):
            return douyin_desc(dom)
    raise CaptionError("Douyin chưa cho xem trang video (phiên ẩn danh bị chặn) — bấm Tạo lại gợi ý để thử lại")


def _kill(p: subprocess.Popen) -> None:
    """Dừng cả nhóm tiến trình Chrome (renderer, GPU…), không để sót tiến trình con."""
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    p.wait()


def _douyin_dom(url: str) -> str:
    if not Path(CHROME).is_file():
        raise CaptionError(f"Không thấy Chrome ở {CHROME} (đặt CHROMIUM_PATH)")
    with tempfile.TemporaryDirectory(prefix="gami-douyin-desc-") as profile:
        cmd = [CHROME, "--headless", "--disable-gpu", "--no-sandbox", "--mute-audio",
               *(["--use-mock-keychain"] if sys.platform == "darwin" else []),
               f"--user-data-dir={profile}", f"--user-agent={chrome_ua()}", "--window-size=1280,900",
               f"--host-resolver-rules={_BLOCK_MEDIA}", f"--timeout={DOUYIN_WAIT_MS}", "--dump-dom", url]
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            out, _ = p.communicate(timeout=CHROME_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise CaptionError("Mở trang Douyin quá thời gian") from None
        finally:
            _kill(p)
    return out.decode("utf-8", errors="replace")


def _generic(t: str) -> bool:
    """Tiêu đề chung của Douyin (trang bị chặn / trang xác minh), không phải mô tả video."""
    return not t or ("记录美好生活" in t and len(t) <= 40) or "验证" in t[:12]


def douyin_desc(dom: str) -> str:
    """Mô tả video trong DOM trang douyin.com/video/<id>, '' nếu không thấy. <title> có đủ mô tả dài; meta
    "lark:url:video_title" bị cắt còn ~35 chữ, meta description kèm "- tác giả于ngày发布在抖音…" ở cuối."""
    metas = [dict(re.findall(r'([\w:-]+)="([^"]*)"', tag)) for tag in re.findall(r"<meta\b[^>]*>", dom or "", re.I)]
    meta = {m.get("name") or m.get("property"): m.get("content", "") for m in metas}
    title = re.search(r"<title[^>]*>(.*?)</title>", dom or "", re.S | re.I)
    suffix = r"\s*[-–—]\s*抖音\s*$"
    for raw, tail in ((title and title[1], suffix), (meta.get("lark:url:video_title"), suffix),
                      (meta.get("description"), r"\s+-\s+(?:(?!\s-\s).)*于\d{8}发布在抖音.*$")):
        t = re.sub(r"[ \t\r\f\v]+", " ", html.unescape(raw or ""))
        t = re.sub(tail, "", re.sub(r" ?\n\s*", "\n", t)).strip()
        if not _generic(t):
            return t
    return ""


def _ytdlp_desc(url: str) -> str:
    cmd = [YTDLP, "--skip-download", "--dump-single-json", "--no-playlist", "--no-warnings", url]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=YTDLP_TIMEOUT)
    except FileNotFoundError:
        raise CaptionError("Chưa cài yt-dlp (brew install yt-dlp) hoặc đặt GAMI_YTDLP") from None
    except subprocess.TimeoutExpired:
        raise CaptionError("yt-dlp đọc thông tin video quá thời gian") from None
    try:
        info = json.loads(r.stdout) if r.returncode == 0 else None
    except ValueError:
        info = None
    if not isinstance(info, dict):
        lines = [ln for ln in (r.stderr or "").splitlines() if ln.strip()]
        raise CaptionError(f"yt-dlp không đọc được mô tả: {(lines[-1] if lines else 'không rõ lỗi')[:200]}")
    return (info.get("description") or info.get("title") or "").strip()


# ---------------------------------------------------------------- viết lại
def suggest(source: str) -> tuple[str, list[str]]:
    """(caption tiếng Việt không có hashtag, hashtag Việt không dấu) viết từ mô tả gốc. Lỗi -> CaptionError."""
    body = {"model": LLM_MODEL, "messages": [{"role": "system", "content": SYSTEM},
                                             {"role": "user", "content": source.strip()[:SOURCE_MAX]}]}
    req = urllib.request.Request(LLM_URL, data=json.dumps(body, ensure_ascii=False).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=LLM_TIMEOUT) as r:
            text = json.loads(r.read())["choices"][0]["message"]["content"]
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read())["error"]["message"]
        except Exception:
            detail = f"HTTP {e.code}"
        raise CaptionError(f"Claude lỗi khi viết caption: {str(detail)[:200]}") from None
    except (urllib.error.URLError, OSError) as e:
        raise CaptionError(f"Không gọi được Claude ở {LLM_URL} ({getattr(e, 'reason', e)})") from None
    except (ValueError, KeyError, IndexError, TypeError):
        raise CaptionError("Claude trả kết quả lạ") from None
    return parse_reply(text)


def parse_reply(text: str) -> tuple[str, list[str]]:
    """Đọc JSON {caption, hashtags} Claude trả về (có lúc kèm lời giải thích hoặc trả 2 lần, lấy bản cuối);
    trả chữ thường thì hashtag trong chữ được tách ra."""
    caption, tags, found = text or "", [], []
    dec = json.JSONDecoder()
    for m in re.finditer(r"\{", caption):
        try:
            d = dec.raw_decode(caption, m.start())[0]
        except ValueError:
            continue
        if isinstance(d, dict) and "caption" in d:
            found.append(d)
    if found:
        d = found[-1]
        caption, tags = str(d.get("caption") or ""), [t for t in d.get("hashtags") or [] if isinstance(t, str)]
    elif '"caption"' in caption:
        raise CaptionError("Claude trả kết quả lạ")
    tags += re.findall(r"#([^\s#@]+)", caption)                 # hashtag lọt vào caption: chuyển xuống khối hashtag
    caption = re.sub(r"(^|\s)[#@][^\s#@]+", " ", caption)       # bỏ hashtag và @nhắc tên khỏi câu
    caption = "\n".join(re.sub(r"[ \t]+", " ", ln).strip() for ln in caption.strip().strip("\"“”'").splitlines())
    caption = re.sub(r"\n{3,}", "\n\n", caption).strip()
    out, seen = [], set()
    for t in map(clean_tag, tags):
        if t and t.lower() not in seen and len(out) < MAX_HASHTAGS:
            seen.add(t.lower())
            out.append(t)
    if not caption and not out:
        raise CaptionError("Claude không viết được caption từ mô tả gốc")
    return caption, out


def clean_tag(tag: str) -> str:
    """Hashtag TikTok Việt: bỏ dấu, bỏ khoảng trắng / ký tự lạ; còn chữ Trung (chưa dịch) thì bỏ hẳn."""
    t = unicodedata.normalize("NFD", tag.replace("đ", "d").replace("Đ", "D"))
    t = re.sub(r"[^\w]", "", "".join(c for c in t if not unicodedata.combining(c)))
    return "" if _CJK.search(t) or t.isdigit() else t


def compose(caption: str, tags: list[str], skip_tags: str = "") -> str:
    """Caption gợi ý + hashtag dịch từ gốc (bỏ hashtag trùng với hashtag kênh skip_tags, sẽ nối riêng ở cuối)."""
    skip = {w.lstrip("#").lower() for w in re.split(r"[\s,;]+", skip_tags or "") if w.strip("#")}
    extra = " ".join("#" + t for t in tags if t.lower() not in skip)
    return f"{caption} {extra}".strip() if caption else extra
