"""Việc "từ link": dán link Douyin → KrillinAI tải, dịch Trung→Việt, lồng tiếng → Gami tải thành phẩm,
chuyển khung 9:16, tạo bài (luôn bật nhãn "Nội dung do AI tạo") → nháp / đăng khi xong / hẹn giờ.

Trạng thái việc (bảng link_jobs):
  submitted           chờ gửi sang Krillin (Krillin chưa chạy thì chờ ở đây, tự gửi lại)
  processing          Krillin đang xếp hàng / xử lý (stage + progress sao từ Krillin)
  awaiting_source_ok  Krillin chờ xác nhận nguồn < 1080p (Tiếp tục / Bỏ qua)
  finishing           Gami đang tải video + chuyển khung + tạo bài (lỗi thử lại tối đa 3 lần)
  done                đã tạo bài (post_id)
  failed | canceled

Cổng chất lượng: chỉ tự lên lịch khi Krillin báo đạt (quality_status = completed); "Chưa đạt" → bài luôn về
nháp kèm cảnh báo. Không chọn tài khoản → bài vào nháp chung.
Caption = phụ đề tiếng Việt Krillin đã dịch (phu_de_tieng_viet.srt) + hashtag riêng của kênh (accounts.hashtags).
Kênh có ô mô tả giới hạn ký tự (TikTok Lite 150, posters.CAPTION_LIMITS): caption tạo sẵn bản rút gọn vừa giới hạn —
mấy câu thoại đầu (cắt ở cuối câu) + hashtag kênh — thay vì cả lời thoại (with_hashtags).

Tắt lồng tiếng (options.dub = false): không gọi Krillin. submitted → finishing: Gami tự tải video gốc
(gami/source_video.py), chuyển khung 9:16 (video dọc giữ khung dọc), tạo bài source = "link" với nhãn AI tắt sẵn (video
gốc, không có nội dung AI), không có cổng chất lượng. Việc này vẫn chạy khi Krillin tắt.
Caption = gợi ý tiếng Việt Claude viết lại từ mô tả gốc của video (gami/source_caption.py, chạy song song với lúc tải
video; hashtag gốc dịch sang hashtag Việt) + hashtag kênh. Không có gợi ý (lỗi, video không có mô tả) thì chỉ có hashtag
kênh; trong khung sửa bài bấm "Tạo lại gợi ý" (POST /api/link-jobs/<id>/suggest). Tắt gợi ý: GAMI_CAPTION_SUGGEST=0.
Cả hai kiểu: caption không quá hashtags.MAX_HASHTAGS hashtag (TikTok từ chối bài quá số đó) — hashtag kênh giữ trước,
hashtag gợi ý chỉ lấp chỗ còn trống (with_hashtags).

Link bài Xiaohongshu (rednote): chỉ xem / tải được khi đã đăng nhập, nên Gami tự tải video bằng hồ sơ Chrome đã đăng
nhập rednote (xhs_users.py) cho cả hai kiểu: không lồng tiếng như trên; lồng tiếng thì tải ở bước submitted rồi đẩy file
sang Krillin (krillin.upload) thay vì đưa link (yt-dlp của Krillin không có cookie). Mô tả gốc đọc từ trang bài.
Hồ sơ rednote đang bận (cửa sổ đăng nhập / quét kênh): việc chờ vòng sau, không tính là một lần lỗi.

Gắn vietsub (options.subs = {style, cover, font, size, case, colors}, chỉ việc lồng tiếng, MẶC ĐỊNH TẮT): sau khi
chuyển khung, burn phu_de_tieng_viet.srt vào video trong media/ (gami/subtitles.py). Tắt = như cũ: video sạch, tải SRT
làm trong CapCut. font = id font (gami/subfonts.py: có sẵn hoặc tải lên ở link_subs.py), size = cỡ chữ %
(subtitles.SIZES), case = kiểu chữ (subtitles.CASES), colors = màu {text, edge, fill} (subtitles.COLORS); font đã bị
xoá thì dùng font mặc định. Việc tạo trước khi có các tuỳ chọn này: mặc định.
"Tải lại video từ Krillin" gắn lại phụ đề theo SRT mới. Không có SRT / ffmpeg thiếu libass → lỗi rõ ràng, không đăng
video thiếu phụ đề.

Tắt tiếng gốc (options.mute = true, chỉ việc lồng tiếng, MẶC ĐỊNH TẮT): Krillin trộn audio_mix mode replace — video ra
chỉ còn giọng lồng tiếng Việt, bỏ cả nhạc nền lẫn giọng Trung (krillin.audio_mix). Chỉ có hiệu lực lúc gửi sang Krillin.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urljoin, urlsplit

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .. import douyin_user, hashtags, krillin, source_caption, source_video, subtitles, xhs_user
from ..krillin import KrillinError
from ..posters import AI_LABEL_APPS, APPS, CAPTION_LIMITS, DRAFT_APPS, fit_caption
from ..reframe import MODES as FRAME_MODES, ReframeError, reframe
from ..source_video import SourceError
from ..tiktok import MIN_BODY, caption_len, shorten_caption
from . import db, hub_stage, link_subs, xhs_users

log = logging.getLogger("gami.krillin")

JOBS_DIR = db.DATA_DIR / "link_jobs"
TICK_SEC = int(os.environ.get("GAMI_KRILLIN_POLL_SEC", "15"))
MAX_FINISH_ATTEMPTS = 3
CAPTION_MAX = 2200
MAX_LINKS = 20
ACTIVE = ("submitted", "processing", "awaiting_source_ok", "finishing")
URL_RE = re.compile(r"https?://[^\s<>\"'，。！？、；）)]+")
SUGGEST = os.environ.get("GAMI_CAPTION_SUGGEST", "1") != "0"
NOT_RUNNING = "Krillin chưa chạy — mở Docker Desktop rồi bật dashboard Krillin (cổng 8888); Gami sẽ tự gửi lại"


# ---------------------------------------------------------------- caption
def extract_urls(text: str) -> list[str]:
    """Link trong đoạn dán (cả đoạn chia sẻ Douyin "复制打开抖音… https://v.douyin.com/xxx/ …"), bỏ trùng."""
    seen, out = set(), []
    for u in URL_RE.findall(text or ""):
        u = u.rstrip(".,;:!?")
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


# ---------------------------------------------------------------- link đã xử lý
# link_jobs.source_key = mã video nguồn, để link rút gọn và link đầy đủ của cùng 1 video nhận ra nhau:
#   douyin:<aweme_id> · xhs:<note_id> · url:<link chuẩn hoá> (trang khác, link rút gọn hỏng)
#   dyuser:<sec_uid> = link trang user Douyin: không thành việc, giao diện mở khung chọn video (douyin_users.py)
#   xhsuser:<user_id> = link trang user Xiaohongshu / rednote (theo dõi kênh, follows.py)
# Link rút gọn (v.douyin.com, xhslink.com) mở 1 lần, chỉ đọc chuyển hướng, không tải trang.
SHORT_HOSTS = {"v.douyin.com", "xhslink.com", "www.xhslink.com"}
RESOLVE_TIMEOUT = 5
RESOLVE_RETRY_SEC = 300       # mở link rút gọn lỗi (mất mạng…) thì 5 phút sau mới thử lại
_UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"
_short: dict[str, tuple[float, str | None]] = {}   # link rút gọn → (lúc mở, mã video | "" không có mã | None lỗi)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _split(url: str):
    p = urlsplit(url if "://" in url else "https://" + url)
    return (p.hostname or "").lower(), p.path, p.query


def _source_id(url: str) -> str:
    """Mã video từ link đầy đủ Douyin / Xiaohongshu ('dyuser:<sec_uid>' với trang user Douyin), '' nếu không có."""
    host, path, query = _split(url)
    if host == "douyin.com" or host.endswith((".douyin.com", "iesdouyin.com")):
        # modal_id = đang mở 1 video (cả trên trang user); vid= trên trang user chỉ là video vừa xem → vẫn là trang user
        m = re.search(r"/(?:video|note|slides)/(\d{8,})", path) or re.search(r"(?:^|&)modal_id=(\d{8,})", query)
        if not m and (sec := douyin_user.sec_uid(url)):
            return f"dyuser:{sec}"
        m = m or re.search(r"(?:^|&)vid=(\d{8,})", query)
        return f"douyin:{m[1]}" if m else ""
    if host in ("xiaohongshu.com", "rednote.com") or host.endswith((".xiaohongshu.com", ".rednote.com")):
        m = re.search(r"/(?:explore|discovery/item|user/profile/[^/]+)/([0-9a-zA-Z]{16,})", path)
        if not m and (uid := xhs_user.user_id(url)):
            return f"xhsuser:{uid}"
        return f"xhs:{m[1]}" if m else ""
    return ""


def _norm(url: str) -> str:
    host, path, query = _split(url)
    return "url:" + re.sub(r"^(www|m)\.", "", host) + (path.rstrip("/") or "/") + (f"?{query}" if query else "")


def _resolve(url: str) -> str | None:
    """Đi theo chuyển hướng của link rút gọn (tối đa 4 bước, chỉ trong SHORT_HOSTS) tới mã video.
    '' = mở được nhưng không ra video (link hỏng/hết hạn), None = không mở được."""
    for _ in range(4):
        try:
            with _opener.open(urllib.request.Request(url, headers={"User-Agent": _UA}), timeout=RESOLVE_TIMEOUT):
                return ""
        except urllib.error.HTTPError as e:
            loc = e.headers.get("Location") if 300 <= e.code < 400 else None
            e.close()
            if not loc:
                return None
        except (OSError, ValueError):
            return None
        url = urljoin(url, loc)
        # trang đăng nhập/xác minh có thể kẹp link thật trong tham số (redirectPath=…)
        sid = _source_id(url) or next((s for _, v in parse_qsl(_split(url)[2]) if (s := _source_id(v))), "")
        if sid or _split(url)[0] not in SHORT_HOSTS:
            return sid
    return ""


def link_keys(urls: list[str]) -> dict[str, tuple[str, bool]]:
    """link → (source_key, chắc chắn). Chưa chắc = link rút gọn chưa mở được: tạm so theo link, sau mở lại."""
    known = {r["url"]: r["source_key"] for r in db.rows("SELECT url, source_key FROM link_jobs WHERE source_key != ''")}
    now = time.monotonic()
    todo = [u for u in dict.fromkeys(urls) if _split(u)[0] in SHORT_HOSTS and u not in known
            and not ((hit := _short.get(u)) and (hit[1] is not None or now - hit[0] < RESOLVE_RETRY_SEC))]
    if todo:
        with ThreadPoolExecutor(min(8, len(todo))) as ex:
            for u, sid in zip(todo, ex.map(_resolve, todo)):
                _short[u] = (time.monotonic(), sid)
    out = {}
    for u in urls:
        if u in known:
            out[u] = (known[u], True)
        elif _split(u)[0] in SHORT_HOSTS:
            sid = _short[u][1]
            out[u] = (sid or _norm(u), sid is not None)
        else:
            out[u] = (_source_id(u) or _norm(u), True)
    return out


def _backfill_keys() -> None:
    """Việc tạo trước khi có source_key (hoặc lúc link rút gọn chưa mở được) → điền mã video."""
    rows = db.rows("SELECT id, url FROM link_jobs WHERE source_key = ''")
    if not rows:
        return
    keys = link_keys([r["url"] for r in rows])
    for r in rows:
        key, sure = keys[r["url"]]
        if sure:
            db.execute("UPDATE link_jobs SET source_key = ? WHERE id = ? AND source_key = ''", key, r["id"])


def find_repeats(urls: list[str]) -> dict[str, dict]:
    """Mỗi link → key, sure, dup_of (link trước đó trong cùng lần dán, cùng video), jobs (việc cũ cùng video,
    mới nhất trước, tối đa 5), count. So cả theo mã video lẫn theo link, nên link rút gọn chưa mở được vẫn bắt trùng y hệt."""
    _backfill_keys()
    keys = link_keys(urls)
    rows = db.rows("SELECT j.id, j.url, j.source_key, j.status, j.post_id, j.quality_status, j.created_at, j.finished_at, "
                   "p.status post_status FROM link_jobs j LEFT JOIN posts p ON p.id = j.post_id ORDER BY j.id DESC")
    for r in rows:
        r["keys"] = {r.pop("source_key"), _norm(r["url"])} - {""}
    out, first = {}, {}
    for u in urls:
        key, sure = keys[u]
        mine = {key, _norm(u)}
        jobs = [r for r in rows if mine & r["keys"]]
        prev = next((first[k] for k in mine if k in first), None)
        for k in mine:
            first.setdefault(k, u)
        out[u] = {"key": key, "sure": sure, "dup_of": prev, "count": len(jobs),
                  "jobs": [{k: v for k, v in j.items() if k != "keys"} for j in jobs[:5]]}
    return out


def normalize_hashtags(text: str) -> str:
    """'a, #b  c' -> '#a #b #c' (bỏ trùng, giữ thứ tự)."""
    seen, out = set(), []
    for w in re.split(r"[\s,;]+", text or ""):
        w = w.strip().lstrip("#")
        if w and w.lower() not in seen:
            seen.add(w.lower())
            out.append("#" + w)
    return " ".join(out)


def _first(t: str, upper: bool) -> str:
    word = t.split(" ", 1)[0]
    if len(word) > 1 and word.isupper():      # viết tắt (AI, TV…) giữ nguyên
        return t
    return (t[:1].upper() if upper else t[:1].lower()) + t[1:]


def truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit - 1]
    end = max(cut.rfind(c) for c in ".!?…")
    if end >= limit // 2:
        return cut[:end + 1]
    return cut[:cut.rfind(" ")].rstrip(",;: ") + "…" if " " in cut else cut + "…"


def subtitle_caption(srt_text: str, limit: int = CAPTION_MAX) -> str:
    """Nối các câu phụ đề SRT thành 1 đoạn văn: câu kết thúc bằng dấu phẩy thì nối tiếp chữ thường."""
    lines: list[str] = []
    for block in re.split(r"\n\s*\n", (srt_text or "").replace("\r", "").strip()):
        rows = [r.strip() for r in block.splitlines()]
        text = " ".join(r for r in rows if r and not r.isdigit() and "-->" not in r)
        text = re.sub(r"<[^>]+>|\{[^}]*\}", "", text).strip()
        if text and not subtitles.is_note(text) and (not lines or text != lines[-1]):    # bỏ "(Không nghe rõ)"
            lines.append(text)
    out = ""
    for t in lines:
        if not out:
            out = _first(t, True)
        elif out[-1] in ".!?…":
            out += " " + _first(t, True)
        else:
            out += " " + _first(t, False)
    if out and out[-1] in ",;:-–":
        out = out[:-1] + "."
    elif out and out[-1] not in ".!?…\"”":
        out += "."
    return truncate(out, limit)


def channel_tags(tags: str) -> str:
    """Khối hashtag kênh ở cuối caption: tối đa MAX_HASHTAGS (kênh lưu trước khi có giới hạn có thể nhiều hơn)."""
    return " ".join(normalize_hashtags(tags).split()[:hashtags.MAX_HASHTAGS])


def with_hashtags(base: str, tags: str, app: str | None = None) -> str:
    """base + khối hashtag kênh ở cuối, tổng không quá MAX_HASHTAGS hashtag: hashtag kênh (người dùng tự đặt) giữ trước,
    hashtag trong base (gợi ý từ mô tả gốc) chỉ lấp chỗ còn trống, bỏ hashtag trùng không phân biệt hoa thường.
    `app` của kênh có ô mô tả giới hạn ký tự (TikTok Lite 150): rút gọn sẵn phần lời (cắt ở cuối câu, như poster cắt lúc
    đăng) để cả caption vừa giới hạn mà vẫn giữ nguyên khối hashtag kênh."""
    tags = channel_tags(tags)
    base = hashtags.fit(base, hashtags.find(tags))
    if not tags:
        return fit_caption(truncate(base, CAPTION_MAX), app)
    base = truncate(base, CAPTION_MAX - len(tags) - 2)
    limit = CAPTION_LIMITS.get(app or "")
    if base and limit and caption_len(f"{base}\n\n{tags}") > limit and (room := limit - caption_len(tags) - 2) > MIN_BODY:
        base = shorten_caption(base, room)
    return fit_caption(f"{base}\n\n{tags}" if base else tags, app)     # hashtag kênh dài quá: bỏ bớt từ cuối


def retag(caption: str, old_tags: str, new_tags: str) -> str:
    """Đổi kênh của bài từ link: thay khối hashtag kênh cũ ở cuối caption bằng hashtag kênh mới.
    Người dùng đã sửa phần hashtag (không còn khớp) thì giữ nguyên caption."""
    old, new = channel_tags(old_tags), channel_tags(new_tags)
    body = caption.rstrip()
    if old:
        if not body.endswith(old):
            return caption
        body = body[: -len(old)].rstrip()
    return with_hashtags(body, new)


# ---------------------------------------------------------------- caption gợi ý (không lồng tiếng)
_suggest_pool = ThreadPoolExecutor(2, thread_name_prefix="caption-suggest")


def _account_tags(account_id: int | None) -> str:
    row = db.row("SELECT hashtags FROM accounts WHERE id = ?", account_id) if account_id else None
    return (row or {}).get("hashtags", "")


def _page_url(job: dict) -> str:
    """Trang để đọc mô tả gốc: link Douyin đã biết mã video thì mở thẳng trang douyin.com/video/<mã>."""
    key = job.get("source_key") or link_keys([job["url"]])[job["url"]][0]
    return f"https://www.douyin.com/video/{key[7:]}" if key.startswith("douyin:") else job["url"]


def suggest_caption(job: dict, skip_tags: str = "", refetch: bool = False) -> tuple[str, str]:
    """(caption gợi ý chưa có hashtag kênh, lý do không có gợi ý). Mô tả gốc lưu ở link_jobs.source_caption để lần sau
    (thử lại, "Tạo lại gợi ý") khỏi mở lại trang. Không ném lỗi: gợi ý hỏng không được làm hỏng việc."""
    src = "" if refetch else job.get("source_caption") or ""
    try:
        if not src:
            src = xhs_users.note(job["url"])["text"] if xhs_user.is_xhs(job["url"]) else source_caption.fetch(_page_url(job))
            db.execute("UPDATE link_jobs SET source_caption = ? WHERE id = ?", src, job["id"])
        if not src:
            return "", "Video gốc không có mô tả"
        text, tags = source_caption.suggest(src)
        return source_caption.compose(text, tags, skip_tags), ""
    except (source_caption.CaptionError, SourceError) as e:
        log.warning("Việc #%s: chưa tạo được caption gợi ý: %s", job["id"], e)
        return "", str(e)
    except Exception as e:
        log.exception("Việc #%s: lỗi khi tạo caption gợi ý", job["id"])
        return "", f"{type(e).__name__}: {e}"


# ---------------------------------------------------------------- dữ liệu
def _cas(job_id: int, expect: str, **fields) -> bool:
    """Cập nhật việc nếu vẫn đang ở trạng thái expect (luồng nền và thao tác người dùng không giẫm lên nhau)."""
    fields["updated_at"] = db.now()
    cols = ", ".join(f"{k} = ?" for k in fields)
    with db.connect() as c:
        return c.execute(f"UPDATE link_jobs SET {cols} WHERE id = ? AND status = ?",
                         (*fields.values(), job_id, expect)).rowcount > 0


def _job(job_id: int) -> dict:
    j = db.row("SELECT * FROM link_jobs WHERE id = ?", job_id)
    if not j:
        raise HTTPException(404, "Không có việc này")
    return j


def _opts(job: dict) -> dict:
    try:
        return json.loads(job["options"] or "{}")
    except ValueError:
        return {}


def _dub(job: dict) -> bool:
    """Việc có lồng tiếng qua Krillin không (việc tạo trước khi có công tắc: có)."""
    return _opts(job).get("dub", True) is not False


def _subs(job: dict) -> dict | None:
    """{style, cover, font, size, case, colors} nếu việc bật gắn vietsub, None nếu không (mặc định, cả việc tạo trước
    khi có tuỳ chọn). Việc tạo trước khi chọn được font / cỡ / kiểu chữ / màu: mặc định (màu sai cũng về mặc định)."""
    s = _opts(job).get("subs")
    if not isinstance(s, dict) or s.get("style") not in subtitles.STYLES:
        return None
    size = s.get("size")
    lo, hi = subtitles.SIZE_RANGE
    given = s.get("colors") if isinstance(s.get("colors"), dict) else {}
    colors = {}
    for k, v in subtitles.COLORS.items():
        try:
            colors[k] = subtitles.color(given.get(k), v)
        except subtitles.SubtitleError:
            colors[k] = v
    return {"style": s["style"], "cover": bool(s.get("cover")), "font": str(s.get("font") or ""),
            "size": size if isinstance(size, int) and lo <= size <= hi else subtitles.DEFAULT_SIZE,
            "case": s.get("case") if s.get("case") in subtitles.CASES else subtitles.DEFAULT_CASE, "colors": colors}


def _quality_notes(item: dict) -> str:
    notes = {"reason_codes": item.get("reason_codes") or [], "warnings": item.get("quality_warnings") or []}
    return json.dumps(notes, ensure_ascii=False) if notes["reason_codes"] or notes["warnings"] else ""


def _item(job: dict) -> dict:
    try:
        b = krillin.get_batch(job["krillin_batch_id"])
    except KrillinError as e:
        if e.status == 404:
            raise _Fail("Krillin không còn batch này (đã bị xoá?) — bấm Thử lại để gửi lại link") from None
        raise
    item = next((i for i in b.get("items", []) if i.get("id") == job["krillin_item_id"]), None)
    if item is None:
        raise _Fail("Không thấy video trong batch Krillin")
    return item


class _Fail(Exception):
    """Lỗi làm việc dừng hẳn (failed), không thử lại tự động."""


# ---------------------------------------------------------------- luồng nền
class Poller:
    def __init__(self):
        # GAMI_NO_KRILLIN=1: không gửi / theo dõi việc nào (vd. chỉ thử giao diện).
        self.enabled = os.environ.get("GAMI_NO_KRILLIN") != "1"
        self.current: int | None = None       # việc đang tải/chuyển khung
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        JOBS_DIR.mkdir(parents=True, exist_ok=True)
        if not self.enabled:
            log.warning("GAMI_NO_KRILLIN=1: không theo dõi việc từ link")
            return
        self._thread = threading.Thread(target=self._loop, name="krillin-poller", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def wake(self) -> None:
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                log.exception("Lỗi vòng theo dõi Krillin")
            self._wake.wait(TICK_SEC)
            self._wake.clear()

    def tick(self) -> None:
        krillin_down = False
        for job in db.rows(f"SELECT * FROM link_jobs WHERE status IN {ACTIVE} ORDER BY id"):
            if self._stop.is_set():
                return
            if krillin_down and _dub(job):
                continue
            try:
                getattr(self, f"_step_{job['status']}")(job)
            except _Fail as e:
                log.warning("Việc #%s lỗi: %s", job["id"], e)
                _cas(job["id"], job["status"], status="failed", last_error=str(e), finished_at=db.now())
            except KrillinError as e:
                _cas(job["id"], job["status"], last_error=NOT_RUNNING if e.unreachable else str(e))
                if e.unreachable:     # Krillin tắt: các việc lồng tiếng khác chờ vòng sau, việc không lồng tiếng vẫn chạy
                    krillin_down = True
                    for j in db.rows(f"SELECT id, status, options FROM link_jobs WHERE status IN {ACTIVE} AND id != ?",
                                     job["id"]):
                        if j["status"] != "finishing" and _dub(j):
                            _cas(j["id"], j["status"], last_error=NOT_RUNNING)
            except Exception as e:
                log.exception("Việc #%s: lỗi không lường trước", job["id"])
                _cas(job["id"], job["status"], last_error=f"{type(e).__name__}: {e}")

    # -- submitted: gửi link sang Krillin (tắt lồng tiếng: Gami tự tải video gốc ở bước finishing)
    def _step_submitted(self, job: dict) -> None:
        o = _opts(job)
        if not _dub(job):
            f = dict(status="finishing", stage="Đang tải video gốc", attempts=0, last_error="")
            if _cas(job["id"], "submitted", **f):
                self._step_finishing({**job, **f})
            return
        try:
            uploaded = ""
            if xhs_user.is_xhs(job["url"]):     # Krillin không tải được bài XHS: Gami tải rồi đẩy file sang
                uploaded = self._xhs_upload(job)
                if not uploaded:
                    return
            b = krillin.create_batch(job["url"], o.get("voice_id", ""), o.get("quality", "high"),
                                     o.get("style", krillin.DEFAULT_STYLE), uploaded=uploaded,
                                     mute=bool(o.get("mute")))
        except KrillinError as e:
            if 400 <= e.status < 500:
                raise _Fail(str(e)) from None
            raise
        item = b["items"][0]
        log.info("Việc #%s: gửi Krillin batch %s", job["id"], b["id"])
        _cas(job["id"], "submitted", status="processing", krillin_batch_id=b["id"], krillin_item_id=item["id"],
             krillin_status=item.get("status", ""), stage=item.get("stage") or "Đã gửi Krillin",
             progress=int(item.get("progress") or 0), last_error="")

    def _xhs_upload(self, job: dict) -> str:
        """Việc lồng tiếng bài XHS: tải video bằng hồ sơ rednote rồi đẩy lên Krillin → đường dẫn file trên Krillin.
        '' = chưa xong (hồ sơ bận: chờ vòng sau; tải lỗi: thử lại tối đa MAX_FINISH_ATTEMPTS lần rồi failed)."""
        d = JOBS_DIR / str(job["id"])
        raw = d / "source.mp4"
        try:
            if not raw.is_file():
                _cas(job["id"], "submitted", stage="Đang tải video gốc từ rednote")
                info = xhs_users.download(job["url"], raw)
                _keep_source_caption(job, info)
            _cas(job["id"], "submitted", stage="Đang gửi video sang Krillin")
            path = krillin.upload(raw, f"xhs-{xhs_user.note_id(job['url']) or job['id']}.mp4")
        except xhs_users.Busy as e:
            _cas(job["id"], "submitted", stage=str(e), last_error="")
            return ""
        except SourceError as e:
            attempts = job["attempts"] + 1
            log.warning("Việc #%s: tải video rednote lỗi (lần %d): %s", job["id"], attempts, e)
            if attempts >= MAX_FINISH_ATTEMPTS:     # attempts về 0: Thử lại đi lại từ bước gửi Krillin
                _cas(job["id"], "submitted", status="failed", attempts=0, finished_at=db.now(),
                     last_error=f"{e} (đã thử {attempts} lần — bấm Thử lại)")
            else:
                _cas(job["id"], "submitted", attempts=attempts, last_error=f"{e} — sẽ thử lại")
            return ""
        shutil.rmtree(d, ignore_errors=True)        # Krillin giữ bản đã tải lên
        return path

    # -- processing / awaiting_source_ok: sao tiến độ từ Krillin
    def _step_processing(self, job: dict) -> None:
        item = _item(job)
        st, outputs = item.get("status", ""), item.get("outputs") or {}
        f = dict(krillin_status=st, stage=item.get("stage") or "", progress=int(item.get("progress") or 0),
                 quality_status=item.get("quality_status") or "", quality_notes=_quality_notes(item), last_error="")
        if st == "awaiting_confirmation":
            if _opts(job).get("auto_low_source", True) and job["status"] == "processing":
                krillin.queue_action(job["krillin_batch_id"], job["krillin_item_id"], "continue_low_source")
                f.update(stage="Nguồn dưới 1080p · Gami tự xác nhận tiếp tục")
            else:
                f.update(status="awaiting_source_ok")
        elif st in ("queued", "running"):
            f.update(status="processing")
        elif outputs.get("video") and st in ("completed", "failed"):
            # "failed" kèm video = Krillin xuất video nhưng quality gate chưa đạt -> vẫn tạo bài nháp
            f.update(status="finishing", attempts=0)
        elif st == "failed":
            f.update(status="failed", last_error=item.get("error") or item.get("stage") or "Krillin xử lý thất bại",
                     finished_at=db.now())
        elif st == "cancelled":
            f.update(status="canceled", finished_at=db.now())
        if _cas(job["id"], job["status"], **f) and f.get("status") == "finishing":
            self._step_finishing({**job, **f})

    _step_awaiting_source_ok = _step_processing

    # -- finishing: tải video + SRT, chuyển khung 9:16, tạo bài
    def _step_finishing(self, job: dict) -> None:
        self.current = job["id"]
        try:
            self._finish(job)
        except KrillinError as e:
            if e.unreachable:
                raise
            self._finish_error(job, e)
        except xhs_users.Busy as e:     # hồ sơ rednote đang bận: chờ vòng sau, không tính là lỗi
            _cas(job["id"], "finishing", stage=str(e))
        except (_Fail, ReframeError, SourceError, OSError) as e:
            self._finish_error(job, e)
        except Exception as e:
            log.exception("Việc #%s: lỗi khi hoàn tất", job["id"])
            self._finish_error(job, Exception(f"{type(e).__name__}: {e}"))
        finally:
            self.current = None

    def _finish_error(self, job: dict, e: Exception) -> None:
        attempts = job["attempts"] + 1
        log.warning("Việc #%s: lỗi khi hoàn tất (lần %d): %s", job["id"], attempts, e)
        if attempts >= MAX_FINISH_ATTEMPTS:
            kept = "; file Krillin vẫn giữ" if _dub(job) else ""
            _cas(job["id"], "finishing", status="failed", attempts=attempts, finished_at=db.now(),
                 last_error=f"{e} (đã thử {attempts} lần{kept} — bấm Thử lại)")
        else:
            _cas(job["id"], "finishing", attempts=attempts, last_error=f"{e} — sẽ thử lại")

    def _finish(self, job: dict) -> None:
        o, dub = _opts(job), _dub(job)
        d = JOBS_DIR / str(job["id"])
        srt, quality, notes, pending, cap_err = None, "", "", None, ""
        if dub:
            item = _item(job)
            outputs = item.get("outputs") or {}
            if not outputs.get("video"):
                raise _Fail("Krillin chưa có video thành phẩm")
            _cas(job["id"], "finishing", stage="Đang tải video lồng tiếng từ Krillin")
            raw = krillin.download(outputs["video"], d / "video_hoan_chinh.mp4")
            for key in ("subtitle", "dubbing_script"):
                if outputs.get(key):
                    srt = krillin.download(outputs[key], d / Path(outputs[key]).name)
                    break
            quality, notes = item.get("quality_status") or "", _quality_notes(item)
        else:
            raw = d / "source.mp4"
            xhs, info = xhs_user.is_xhs(job["url"]), None
            if xhs and not raw.is_file():   # bài XHS: đọc trang bài (link video + mô tả gốc) bằng hồ sơ đã đăng nhập
                _cas(job["id"], "finishing", stage="Đang đọc bài rednote")
                info = xhs_users.note(job["url"])
                job = _keep_source_caption(job, info)
            if SUGGEST:                 # mở trang gốc + gọi Claude song song với lúc tải video
                pending = _suggest_pool.submit(suggest_caption, job, _account_tags(job["account_id"]))
            if not raw.is_file():       # lần thử trước đã tải xong (lỗi ở bước sau) thì dùng lại
                _cas(job["id"], "finishing", stage="Đang tải video gốc")
                if xhs:
                    xhs_users.download(job["url"], raw, info)
                else:
                    source_video.download(job["url"], raw)
        subs = _subs(job) if dub else None
        if subs and not srt:
            raise _Fail("Krillin không trả file phụ đề — không gắn được vietsub (tắt Gắn vietsub rồi gửi lại link)")
        _cas(job["id"], "finishing", stage="Đang chuyển khung 9:16")
        name = f"{datetime.now():%Y%m%d_%H%M%S}_link{job['id']}_{uuid.uuid4().hex[:6]}.mp4"
        try:
            info = reframe(raw, db.MEDIA_DIR / name, o.get("frame", "blur"))
        except ReframeError:
            if not dub:                 # video gốc tải cụt / hỏng: lần thử sau tải lại
                raw.unlink(missing_ok=True)
            raise
        srt_text = srt.read_text(encoding="utf-8", errors="replace") if srt else ""
        sub_info = None
        if subs:
            _cas(job["id"], "finishing", stage="Đang gắn vietsub")
            font = link_subs.find(subs["font"]) if subs["font"] else None
            if subs["font"] and not font:
                log.warning("Việc #%s: không còn font vietsub %s — dùng font mặc định", job["id"], subs["font"])
            try:
                sub_info = subtitles.burn(db.MEDIA_DIR / name, db.MEDIA_DIR / name, srt_text, subs["style"], info["filter"],
                                          (info["source"]["width"], info["source"]["height"]), subs["cover"],
                                          font=font, size=subs["size"], case=subs["case"], colors=subs["colors"])
            except Exception:
                (db.MEDIA_DIR / name).unlink(missing_ok=True)   # không để lại video chưa có phụ đề trong media/
                raise
        base = subtitle_caption(srt_text) if srt else ""
        if pending:
            if not pending.done():
                _cas(job["id"], "finishing", stage="Đang viết caption gợi ý")
            base, cap_err = pending.result()
        post_id = self._make_post(job, db.MEDIA_DIR / name, base, quality)
        video_info = {"source": [info["source"]["width"], info["source"]["height"]], "out": [info["width"], info["height"]],
                      "duration": round(info["duration"], 2), "filter": info["filter"]}
        if sub_info:
            video_info["subs"] = {k: sub_info[k] for k in ("style", "font", "font_label", "size", "case", "colors", "pieces",
                                                           "burned", "cover", "cover_asked") if k in sub_info}
        _cas(job["id"], "finishing", status="done", post_id=post_id, video_path=str(db.MEDIA_DIR / name),
             srt_path=str(srt or ""), caption=base, caption_error=cap_err, video_info=json.dumps(video_info), quality_status=quality,
             quality_notes=notes, stage="Đã tạo bài", progress=100, last_error="", finished_at=db.now())
        if not dub:                     # bài đã có video 9:16 trong media/, không cần giữ video gốc
            shutil.rmtree(d, ignore_errors=True)
        log.info("Việc #%s xong: bài #%s (%s, %s)", job["id"], post_id, info["filter"],
                 (quality or "?") if dub else "không lồng tiếng")

    def _make_post(self, job: dict, video: Path, base: str, quality: str) -> int:
        account = (db.row("SELECT * FROM accounts WHERE id = ? AND deleted_at IS NULL", job["account_id"])
                   if job["account_id"] else None)
        dub = _dub(job)
        note = ""
        if dub and quality != "completed":
            note = f"Krillin đánh dấu {'Chưa đạt' if quality else 'chưa rõ chất lượng'} — bài giữ ở nháp, xem lại video trước khi lên lịch"
        old = db.row("SELECT * FROM posts WHERE id = ?", job["post_id"]) if job["post_id"] else None
        if old and old["status"] in db.EDITABLE:
            # "Tải lại từ Krillin" (vd. sau khi sửa câu dịch trên dashboard): chỉ thay video, giữ caption đã sửa
            prev = Path(old["video_path"])
            db.update_post(old["id"], video_path=str(video), result_detail=note or "Đã tải lại video từ Krillin")
            if prev != video and prev.parent.resolve() == db.MEDIA_DIR.resolve() \
                    and not db.row("SELECT 1 FROM posts WHERE video_path = ?", str(prev)):
                prev.unlink(missing_ok=True)
            hub_stage.changed(old["id"])        # video mới: đẩy lại lên hub
            return old["id"]
        fields = dict(account_id=account["id"] if account else None, video_path=str(video),
                      video_name=_video_name(job["url"]),
                      caption=with_hashtags(base, account["hashtags"] if account else "", account["platform"] if account else None),
                      visibility=job["visibility"], action=job["action"], ai_label=int(dub), source="krillin" if dub else "link",
                      link_job_id=job["id"], status="draft", result_detail=note)
        if account and job["post_when"] in ("now", "schedule") and (quality == "completed" or not dub):
            from .server import _schedule_fields      # nhập muộn: server nhập module này
            fields.update(_schedule_fields(account, job["scheduled_at"] if job["post_when"] == "schedule" else None))
        cols = ", ".join(list(fields) + ["created_at", "updated_at"])
        marks = ", ".join("?" * (len(fields) + 2))
        post_id = db.execute(f"INSERT INTO posts({cols}) VALUES ({marks})", *fields.values(), db.now(), db.now())
        hub_stage.changed(post_id)      # kênh ở máy cắm vào hub: đẩy sẵn video lên hub ngay
        return post_id


def _keep_source_caption(job: dict, info: dict) -> dict:
    """Mô tả gốc đọc từ trang bài XHS (tiêu đề + mô tả) thay cho mô tả ngắn có sẵn (tiêu đề từ danh sách bài)."""
    text = info.get("text") or ""
    if len(text) > len(job.get("source_caption") or ""):
        db.execute("UPDATE link_jobs SET source_caption = ? WHERE id = ?", text, job["id"])
        return {**job, "source_caption": text}
    return job


def _video_name(url: str) -> str:
    """Tên hiển thị của video: douyin-<mã link>.mp4"""
    host, _, path = re.split(r"[?#]", url.split("://", 1)[-1])[0].partition("/")
    tail = [p for p in path.split("/") if p]
    site = "douyin" if "douyin" in host else re.sub(r"^www\.", "", host).split(".")[0] or "link"
    return f"{site}-{tail[-1] if tail else 'video'}.mp4"


poller = Poller()


# ---------------------------------------------------------------- API
router = APIRouter()
router.include_router(link_subs.router)     # /api/subs/…: font chữ + ảnh mẫu cho vietsub
_cache: dict[str, tuple[float, object]] = {}


def _cached(key: str, ttl: float, fn):
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < ttl:
        return hit[1]
    val = fn()
    _cache[key] = (time.monotonic(), val)
    return val


@router.get("/api/krillin/health")
def krillin_health():
    def check():
        out = {"url": krillin.BASE_URL, "poller": poller.enabled}
        try:
            h, q = krillin.health(), krillin.queue()
        except KrillinError as e:
            return {**out, "reachable": False, "ok": False, "error": NOT_RUNNING if e.unreachable else str(e)}
        counts = q.get("counts") or {}
        return {**out, "reachable": True, "ok": bool(h.get("ok")), "services": h.get("service_status") or {},
                "separator": (h.get("audio_separator") or {}).get("status", ""),
                "queue": {"running": counts.get("running", 0), "pending": counts.get("pending", 0),
                          "paused": bool(q.get("paused")), "hold": q.get("service_hold")}}
    return _cached("health", 5, check)


@router.get("/api/krillin/voices")
def krillin_voices():
    def load():
        vs = [v for v in krillin.voices() if v.get("status", "available") == "available"]
        default = next((v["id"] for v in vs if v.get("display_name") == krillin.DEFAULT_VOICE), vs[0]["id"] if vs else "")
        return {"default": default, "voices": [
            {"id": v["id"], "name": v.get("display_name") or v.get("value"), "gender": v.get("gender") or "",
             "description": (v.get("metadata") or {}).get("description", "")} for v in vs]}
    try:
        return _cached("voices", 600, load)
    except KrillinError as e:
        raise HTTPException(503, NOT_RUNNING if e.unreachable else str(e))


class PickedVideo(BaseModel):
    url: str                        # https://www.douyin.com/video/<id>
    desc: str = ""                  # mô tả gốc đọc từ trang user (đỡ phải mở trang video lần nữa để gợi ý caption)


class LinkJobsIn(BaseModel):
    text: str = ""                  # 1 hoặc nhiều link, dán cả đoạn chia sẻ cũng được
    videos: list[PickedVideo] = []  # video chọn từ trang user Douyin: video đã làm / đang làm thì bỏ qua
    from_user: str = ""             # tên user Douyin của các video trên (hiện "từ <user>" trong danh sách việc)
    dub: bool = True                # False = không gọi Krillin: chỉ tải video gốc + chuyển khung 9:16
    voice_id: str = ""
    voice_name: str = ""
    quality: str = "high"           # high | fast
    style: str = "dialogue"         # dialogue | scenery | story — loại video, xem krillin.CONTENT_STYLES
    frame: str = "blur"             # blur | crop | keep
    auto_low_source: bool = True    # tự bấm "Tiếp tục với nguồn thấp" khi nguồn < 1080p
    mute_original: bool = False     # tắt tiếng gốc: video chỉ còn giọng lồng tiếng (Krillin audio_mix mode replace)
    subs: str = ""                  # gắn vietsub: "" = không (mặc định) | classic | box | karaoke (subtitles.STYLES)
    subs_cover: bool = False        # gắn vietsub: che sub Trung có sẵn trong video (dò bằng OCR)
    subs_font: str = ""             # gắn vietsub: id font (GET /api/subs/fonts), "" = mặc định Be Vietnam Pro ExtraBold
    subs_size: int = subtitles.DEFAULT_SIZE     # gắn vietsub: cỡ chữ % (subtitles.SIZES)
    subs_case: str = subtitles.DEFAULT_CASE     # gắn vietsub: "" = như bản dịch | upper = IN HOA | lower = chữ thường
    subs_color: str = ""            # gắn vietsub: màu chữ "#RRGGBB", "" = mặc định (trắng)
    subs_edge: str = ""             # gắn vietsub: màu viền / hộp nền, "" = mặc định (đen)
    subs_fill: str = ""             # gắn vietsub: màu tô Karaoke, "" = mặc định (vàng)
    account_id: int | None = None   # None = nháp chung
    visibility: str = "private"
    action: str = "post"            # post | tiktok_draft
    when: str = "draft"             # draft | now | schedule
    scheduled_at: str | None = None
    spacing_min: int = 0


def add_job(url: str, key: str, options: str, account_id: int | None, visibility: str, action: str = "post",
            post_when: str = "draft", scheduled_at: str | None = None, source_caption: str = "") -> int:
    """Thêm 1 việc (đã kiểm tra tuỳ chọn) → id. Dùng chung cho form "Từ link" và theo dõi kênh (follows.py)."""
    return db.execute(
        "INSERT INTO link_jobs(url, source_key, options, account_id, visibility, action, post_when, scheduled_at, "
        "source_caption, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        url, key, options, account_id, visibility, action, post_when, scheduled_at, source_caption, db.now(), db.now())


@router.post("/api/link-jobs")
def create_link_jobs(body: LinkJobsIn):
    urls = extract_urls(body.text)
    if not urls and not body.videos:
        raise HTTPException(400, "Không thấy link nào (cần bắt đầu bằng http:// hoặc https://)")
    if len(urls) > MAX_LINKS:
        raise HTTPException(400, f"Tối đa {MAX_LINKS} link một lần")
    if len(body.videos) > douyin_user.MAX_WANT:
        raise HTTPException(400, f"Tối đa {douyin_user.MAX_WANT} video một lần")
    picked = {}
    for v in body.videos:
        if not _source_id(v.url).startswith("douyin:"):
            raise HTTPException(400, f"Không phải link video Douyin: {v.url[:120]}")
        picked.setdefault(v.url, v.desc.strip())
    if body.quality not in ("high", "fast"):
        raise HTTPException(400, "quality không hợp lệ")
    if body.style not in krillin.CONTENT_STYLES:
        raise HTTPException(400, "Loại video không hợp lệ")
    if body.frame not in FRAME_MODES:
        raise HTTPException(400, "Kiểu khung không hợp lệ")
    if body.subs and body.subs not in subtitles.STYLES:
        raise HTTPException(400, "Kiểu phụ đề không hợp lệ")
    if body.subs and not body.dub:
        raise HTTPException(400, "Gắn vietsub hiện chỉ dùng cho video lồng tiếng (cần phụ đề Krillin dịch)")
    if body.mute_original and not body.dub:
        raise HTTPException(400, "Tắt tiếng gốc chỉ dùng cho video lồng tiếng (không lồng tiếng thì video sẽ câm)")
    if body.subs and body.subs_font and not link_subs.find(body.subs_font):
        raise HTTPException(400, "Không có font vietsub này (có thể vừa bị xoá) — chọn font khác")
    if body.subs and not subtitles.SIZE_RANGE[0] <= body.subs_size <= subtitles.SIZE_RANGE[1]:
        raise HTTPException(400, "Cỡ chữ vietsub không hợp lệ")
    if body.subs and body.subs_case not in subtitles.CASES:
        raise HTTPException(400, "Kiểu chữ vietsub không hợp lệ")
    sub_colors = None
    if body.subs:
        try:
            sub_colors = subtitles.palette({"text": body.subs_color, "edge": body.subs_edge, "fill": body.subs_fill})
        except subtitles.SubtitleError as e:
            raise HTTPException(400, f"{e} (vietsub)")
    if body.visibility not in ("public", "friends", "private"):
        raise HTTPException(400, "visibility không hợp lệ")
    if body.action not in ("post", "tiktok_draft"):
        raise HTTPException(400, "action không hợp lệ")
    if body.when not in ("draft", "now", "schedule"):
        raise HTTPException(400, "when không hợp lệ")
    account = None
    if body.account_id is not None:
        account = db.row("SELECT * FROM accounts WHERE id = ? AND deleted_at IS NULL", body.account_id)
        if not account:
            raise HTTPException(400, "Tài khoản không tồn tại")
        if account["platform"] not in AI_LABEL_APPS:
            what = "Video lồng tiếng AI phải bật nhãn AI" if body.dub else "Từ link hiện chỉ đăng lên kênh TikTok"
            raise HTTPException(400, f"{what} — {APPS[account['platform']].name} chưa hỗ trợ")
        if body.action == "tiktok_draft" and account["platform"] not in DRAFT_APPS:
            raise HTTPException(400, f"{APPS[account['platform']].name} không hỗ trợ lưu nháp trong app")
    if body.when != "draft" and account is None:
        raise HTTPException(400, "Cần chọn kênh để đăng khi xong hoặc hẹn giờ (không chọn kênh = lưu nháp chung)")
    at = None
    if body.when == "schedule":
        try:
            at = datetime.fromisoformat(body.scheduled_at or "")
        except ValueError:
            raise HTTPException(400, "Cần chọn giờ hẹn") from None
    seen = find_repeats(urls + [u for u in picked if u not in urls])   # link đã làm trước đây (cùng video, kể cả link rút gọn ↔ đầy đủ)
    users = [u for u in urls if seen[u]["key"].startswith("dyuser:")]
    if users and len(users) == len(urls) and not picked:
        raise HTTPException(400, "Đây là link trang user Douyin — bấm “Lấy danh sách video” rồi chọn video cần làm")
    xusers = [u for u in urls if seen[u]["key"].startswith("xhsuser:")]     # trang user XHS: không thành việc
    if xusers and len(xusers + users) == len(urls) and not picked:
        raise HTTPException(400, "Đây là link trang user Xiaohongshu (rednote) — theo dõi kênh này ở trang Theo dõi kênh "
                                 "để Gami tự kéo video mới về, hoặc dán link từng bài")
    base = ({"dub": True, "voice_id": body.voice_id, "voice": body.voice_name, "quality": body.quality,
             "style": body.style, "frame": body.frame, "auto_low_source": body.auto_low_source}
            if body.dub else {"dub": False, "frame": body.frame})
    if body.mute_original:          # chỉ ghi khi bật (như subs): Krillin trộn mode replace, bỏ hẳn âm thanh gốc
        base["mute"] = True
    if body.subs:                   # chỉ ghi khi bật: việc không bật giữ nguyên dạng options như trước
        base["subs"] = {"style": body.subs, "cover": body.subs_cover, "font": body.subs_font or subtitles.subfonts.DEFAULT_FONT,
                        "size": body.subs_size, "case": body.subs_case, "colors": sub_colors}
    opts = json.dumps(base, ensure_ascii=False)
    user_opts = json.dumps({**base, "user": body.from_user.strip()[:80]} if body.from_user.strip() else base, ensure_ascii=False)
    created, skipped = [], list(xusers)
    for u in [*(u for u in urls if u not in users and u not in xusers), *(u for u in picked if u not in urls)]:
        r, mine = seen[u], u in picked
        # trùng link trên / đang xử lý; video chọn từ trang user: đã xong cũng bỏ qua (không bao giờ làm lại)
        if r["dup_of"] or any(j["status"] in (*ACTIVE, "done") if mine else j["status"] in ACTIVE for j in r["jobs"]):
            skipped.append(u)
            continue
        sched = (at + timedelta(minutes=max(0, body.spacing_min) * len(created))).isoformat(timespec="minutes") if at else None
        created.append(add_job(u, r["key"] if r["sure"] else "", user_opts if mine else opts, body.account_id,
                               body.visibility, body.action, body.when, sched, picked.get(u, "")))
    poller.wake()
    # repeats: link đã làm trước đây mà vẫn gửi lại (UI đã cảnh báo trước khi gửi); users: link trang user (không thành việc)
    return {"created": created, "skipped": skipped, "users": users,
            "repeats": [{"url": u, "jobs": [{k: j[k] for k in ("id", "status", "post_id")} for j in seen[u]["jobs"]]}
                        for u in seen if u not in skipped and u not in users and seen[u]["count"]]}


class LinkCheckIn(BaseModel):
    text: str


@router.post("/api/link-jobs/check")
def check_links(body: LinkCheckIn):
    """Cảnh báo trước khi gửi: link nào đã làm trước đây (cùng video), link nào trùng trong lần dán."""
    urls = extract_urls(body.text)[:MAX_LINKS * 2]
    seen = find_repeats(urls)
    return [{"url": u, **seen[u]} for u in urls]


@router.get("/api/link-jobs")
def list_link_jobs():
    jobs = db.rows(
        "SELECT j.*, p.status post_status, p.video_path post_video, p.run_at post_run_at, p.caption post_caption, "
        "a.username, a.platform FROM link_jobs j LEFT JOIN posts p ON p.id = j.post_id "
        "LEFT JOIN accounts a ON a.id = j.account_id ORDER BY j.id DESC LIMIT 200")
    for j in jobs:
        j["options"] = _opts(j)
        for k in ("quality_notes", "video_info"):
            try:
                j[k] = json.loads(j[k]) if j[k] else None
            except ValueError:
                j[k] = None
        j["has_srt"] = bool(j["srt_path"]) and Path(j["srt_path"]).is_file()
        j["busy"] = poller.current == j["id"]
    return jobs


class SuggestIn(BaseModel):
    account_id: int | None = None   # kênh đang chọn trong khung sửa bài: hashtag kênh nối vào cuối caption
    refetch: bool = False           # đọc lại mô tả gốc từ trang video


@router.post("/api/link-jobs/{job_id}/suggest")
def suggest_link_caption(job_id: int, body: SuggestIn):
    """Viết lại caption gợi ý cho bài không lồng tiếng. Không sửa bài: giao diện điền vào ô caption, người dùng tự lưu."""
    j = _job(job_id)
    if _dub(j):
        raise HTTPException(409, "Bài lồng tiếng đã có caption từ phụ đề dịch")
    account = db.row("SELECT hashtags, platform FROM accounts WHERE id = ?", body.account_id) if body.account_id else None
    tags = (account or {}).get("hashtags", "")
    base, err = suggest_caption(j, tags, body.refetch)
    db.execute("UPDATE link_jobs SET caption = ?, caption_error = ?, updated_at = ? WHERE id = ?",
               base or j["caption"], err, db.now(), job_id)
    if not base:
        raise HTTPException(502, err)
    return {"caption": with_hashtags(base, tags, (account or {}).get("platform")), "base": base,
            "source": _job(job_id)["source_caption"]}


@router.post("/api/link-jobs/{job_id}/{action}")
def link_job_action(job_id: int, action: str):
    j = _job(job_id)
    st, b, i = j["status"], j["krillin_batch_id"], j["krillin_item_id"]
    msg = ""
    try:
        if action == "retry":
            if st == "failed" and j["attempts"]:          # lỗi ở bước tải / chuyển khung của Gami
                ok = _cas(job_id, st, status="finishing", attempts=0, last_error="", finished_at=None)
            elif st == "failed" and b and j["krillin_status"] == "failed":
                krillin.queue_action(b, i, "retry")       # Krillin chạy tiếp từ tiến độ đã lưu
                ok = _cas(job_id, st, status="processing", stage="Đã gửi lại Krillin", last_error="", finished_at=None)
            elif st in ("failed", "canceled", "submitted"):
                ok = _cas(job_id, st, status="submitted", krillin_batch_id=None, krillin_item_id=None, krillin_status="",
                          stage="", progress=0, quality_status="", quality_notes="", attempts=0, last_error="",
                          finished_at=None)
            else:
                raise HTTPException(409, "Việc đang chạy, chưa cần thử lại")
        elif action == "cancel":
            if st not in ACTIVE:
                raise HTTPException(409, "Việc đã kết thúc")
            if st == "finishing":
                raise HTTPException(409, "Gami đang tải / chuyển khung video, đợi xong rồi xoá bài nếu không cần")
            if b and j["krillin_status"] in ("queued", "awaiting_confirmation", ""):
                r = krillin.queue_action(b, i, "cancel" if j["krillin_status"] != "awaiting_confirmation" else "skip_low_source")
                if r.get("cancelled") is False:
                    msg = "Krillin đang xử lý video này nên không dừng được; Gami sẽ bỏ qua kết quả"
            elif b and j["krillin_status"] == "running":
                msg = "Krillin đang xử lý video này nên không dừng được; Gami sẽ bỏ qua kết quả"
            ok = _cas(job_id, st, status="canceled", finished_at=db.now())
        elif action in ("continue_low", "skip_low"):
            if st != "awaiting_source_ok":
                raise HTTPException(409, "Việc không ở trạng thái chờ xác nhận nguồn")
            krillin.queue_action(b, i, "continue_low_source" if action == "continue_low" else "skip_low_source")
            ok = _cas(job_id, st, **(dict(status="processing", stage="Đã xác nhận dùng nguồn thấp · chờ xử lý")
                                     if action == "continue_low" else dict(status="canceled", finished_at=db.now(),
                                                                           stage="Bỏ qua · nguồn thấp")))
        elif action == "refetch":
            if st != "done":
                raise HTTPException(409, "Chỉ tải lại được việc đã xong")
            if not _dub(j):
                raise HTTPException(409, "Việc không lồng tiếng không có video Krillin để tải lại")
            ok = _cas(job_id, st, status="finishing", attempts=0, last_error="", stage="Tải lại từ Krillin")
        else:
            raise HTTPException(404, "Thao tác không hợp lệ")
    except KrillinError as e:
        raise HTTPException(503 if e.unreachable else 502, NOT_RUNNING if e.unreachable else str(e))
    if not ok:
        raise HTTPException(409, "Trạng thái việc vừa thay đổi, tải lại trang rồi thử lại")
    poller.wake()
    return {"ok": True, "message": msg}


@router.delete("/api/link-jobs/{job_id}")
def delete_link_job(job_id: int):
    j = _job(job_id)
    if j["status"] in ACTIVE:
        raise HTTPException(409, "Việc đang chạy — huỷ trước khi xoá")
    db.execute("DELETE FROM link_jobs WHERE id = ?", job_id)
    if not (j["post_id"] and db.row("SELECT 1 FROM posts WHERE id = ?", j["post_id"])):
        shutil.rmtree(JOBS_DIR / str(job_id), ignore_errors=True)   # còn bài thì giữ SRT để tải về
    return {"ok": True}


@router.get("/api/link-jobs/{job_id}/srt")
def link_job_srt(job_id: int):
    j = _job(job_id)
    p = Path(j["srt_path"] or "")
    if not j["srt_path"] or not p.is_file():
        raise HTTPException(404, "Chưa có file phụ đề")
    return FileResponse(p, media_type="application/x-subrip", filename=f"link{job_id}_{p.name}")


# ---------------------------------------------------------------- móc cho server.py
def check_post_patch(post: dict, fields: dict) -> None:
    """Bài từ link (lồng tiếng hay không): đổi kênh thì đổi luôn khối hashtag kênh ở cuối caption.
    Nhãn AI chỉ đặt sẵn khi tạo bài (lồng tiếng: bật, không lồng tiếng: tắt); người dùng tự đổi được."""
    if post.get("source") not in ("krillin", "link"):
        return
    if "account_id" in fields and fields["account_id"] != post["account_id"] and "caption" not in fields:
        old = db.row("SELECT hashtags FROM accounts WHERE id = ?", post["account_id"]) if post["account_id"] else None
        new = db.row("SELECT hashtags FROM accounts WHERE id = ?", fields["account_id"]) if fields["account_id"] else None
        caption = retag(post["caption"], (old or {}).get("hashtags", ""), (new or {}).get("hashtags", ""))
        if caption != post["caption"]:
            fields["caption"] = caption
