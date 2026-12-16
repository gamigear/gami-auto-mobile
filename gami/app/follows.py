"""Theo dõi kênh: mỗi ngày quét video mới trên trang user Douyin / Xiaohongshu (rednote) mà người dùng theo dõi, kéo
video mới về thành bài nháp
bằng đúng luồng "Từ link" (tải, lồng tiếng qua KrillinAI hoặc không, chuyển khung 9:16, caption gợi ý / phụ đề + hashtag
kênh, tối đa 4 hashtag). Bài luôn là nháp: không tự hẹn giờ, không tự đăng.

- Mỗi kênh theo dõi (bảng follows): kênh Gami nhận bài, bật/tắt lồng tiếng, bật/tắt theo dõi, tối đa N video mỗi lần
  quét, giờ quét hằng ngày. Lần quét đầu kéo về `backfill` video mới nhất đang có (0 = chỉ ghi mốc).
- Video mới = đăng sau mốc lần quét trước (since_time: giờ đăng của video mới nhất đã thấy). Mọi video đã thấy được nhớ
  trong follow_videos (mã douyin:<id> / xhs:<mã bài>, kể cả video bỏ qua, kể cả sau khi xoá kênh) nên không bao giờ
  kéo trùng; video đã có việc "Từ link" đang chạy / đã xong (nhập tay) cũng bỏ qua. Bài ảnh không kéo.
- Đọc trang user bằng Chrome riêng đã đăng nhập của từng nền tảng: Douyin (gami/douyin_user.py, như clone trang user trong
  "Từ link", chung khoá hồ sơ với douyin_users), rednote (gami/xhs_user.py, chung khoá hồ sơ với xhs_users — hồ sơ đó
  cũng dùng để đọc bài / tải video XHS). Hồ sơ đang bận (cửa sổ đăng nhập, đang đọc) thì các kênh cùng nền tảng chờ
  vòng sau; nền tảng kia vẫn quét.
- Quét lần lượt từng kênh trong 1 luồng nền. Kênh lỗi (cookie hết hạn, bị chặn, mạng) ghi lỗi vào kênh đó, thử lại sau
  RETRY_MIN phút (tối đa MAX_FAILS lần mỗi ngày), không ảnh hưởng kênh khác hay worker đăng bài.
- Không dồn việc nặng: video mới xếp hàng (status queued), mỗi lần chỉ đưa 1 video sang "Từ link" và chỉ khi máy rảnh:
  không còn việc "Từ link" nào đang chạy (kể cả việc dán tay) và hàng chờ Krillin trống — nên việc dán tay luôn được làm
  trước, theo dõi kênh chỉ thêm tối đa 1 việc. Krillin không kết nối được: video không lồng tiếng vẫn đi, video lồng
  tiếng chờ.
- Xiaohongshu / rednote: từ Việt Nam xiaohongshu.com chuyển sang rednote.com; khách chưa đăng nhập chỉ thấy trang đầu
  với mã bài bị xoá trắng, trang kế trả -101 — phải đăng nhập (quét QR bằng app 小红书, "Đăng nhập rednote").
- Tắt cả lịch quét: GAMI_FOLLOW=0. Giờ quét mặc định của kênh mới: GAMI_FOLLOW_AT (06:00).
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import douyin_user, krillin, xhs_user
from ..douyin_user import DouyinError, NeedLogin
from ..krillin import KrillinError
from ..posters import AI_LABEL_APPS, APPS
from ..reframe import MODES as FRAME_MODES
from . import db, douyin_users, krillin_jobs, xhs_users

log = logging.getLogger("gami.follows")
router = APIRouter()

_HM = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
ENABLED = os.environ.get("GAMI_FOLLOW", "1") != "0"
DEFAULT_AT = os.environ.get("GAMI_FOLLOW_AT", "06:00").strip()
if not _HM.match(DEFAULT_AT):
    log.warning("GAMI_FOLLOW_AT=%r không hợp lệ, dùng 06:00", DEFAULT_AT)
    DEFAULT_AT = "06:00"
TICK_SEC = 30
RETRY_MIN = 60
MAX_FAILS = 3
MAX_VIDEOS = 30
ACTIVE = krillin_jobs.ACTIVE
SITE_NAMES = {"douyin": "Douyin", "xhs": "rednote"}


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def _hm(s: str) -> tuple[int, int]:
    m = _HM.match(s or "")
    return (int(m[1]), int(m[2])) if m else (6, 0)


def norm_at(s: str) -> str:
    """'7:5' / '07:05' → '07:05'; sai dạng → 400."""
    m = _HM.match((s or "").strip())
    if not m:
        raise HTTPException(400, "Giờ quét phải có dạng HH:MM, ví dụ 06:00")
    return f"{int(m[1]):02d}:{m[2]}"


def is_xhs(url: str) -> bool:
    host = (urlsplit(url if "://" in url else "https://" + url).hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in ("xiaohongshu.com", "xhslink.com", "rednote.com"))


def user_of(url: str) -> tuple[str, str]:
    """Link trang user → (nền tảng douyin | xhs, mã user). Link rút gọn mở chuyển hướng. Không phải trang user → 400."""
    if not is_xhs(url):
        return "douyin", douyin_users.sec_uid_of(url)
    key, sure = krillin_jobs.link_keys([url])[url]
    if key.startswith("xhsuser:"):
        return "xhs", key[8:]
    if not sure:
        raise HTTPException(502, "Chưa mở được link rút gọn xhslink (mạng?) — thử lại sau ít phút")
    raise HTTPException(400, "Không phải link trang user Xiaohongshu / rednote (dạng xiaohongshu.com/user/profile/… hoặc "
                             "rednote.com/user/profile/…)")


def _lock(platform: str) -> threading.Lock:
    """Khoá hồ sơ Chrome của nền tảng (dùng chung với cửa sổ đăng nhập / đọc trang user / tải bài XHS)."""
    return xhs_users._busy if platform == "xhs" else douyin_users._busy


def _logged_in(platform: str) -> bool:
    if platform == "xhs":
        return xhs_user.login_status(xhs_users.PROFILE)["logged_in"]
    return douyin_user.login_status(douyin_users.PROFILE)["logged_in"]


# ---------------------------------------------------------------- lịch quét
def last_slot(f: dict, now: datetime) -> datetime:
    """Giờ quét hằng ngày gần nhất đã qua của kênh."""
    h, m = _hm(f["scan_at"])
    slot = now.replace(hour=h, minute=m, second=0, microsecond=0)
    return slot if now >= slot else slot - timedelta(days=1)


def due(f: dict, now: datetime) -> bool:
    """Tới lượt quét: có hẹn quét sớm (Quét ngay / vừa thêm / thử lại) đã tới giờ, hoặc chưa quét từ giờ quét gần nhất."""
    if not f["enabled"]:
        return False
    if f["next_try_at"] and f["next_try_at"] <= _iso(now):
        return True
    return not f["last_scan_at"] or f["last_scan_at"] < _iso(last_slot(f, now))


def next_scan(f: dict, now: datetime) -> str | None:
    if not f["enabled"]:
        return None
    if due(f, now):
        return _iso(now)
    daily = _iso(last_slot(f, now) + timedelta(days=1))
    return min(daily, f["next_try_at"]) if f["next_try_at"] else daily


# ---------------------------------------------------------------- dữ liệu
def _follow(fid: int) -> dict:
    f = db.row("SELECT * FROM follows WHERE id = ?", fid)
    if not f:
        raise HTTPException(404, "Không có kênh theo dõi này")
    return f


def _opts(f: dict) -> dict:
    try:
        return json.loads(f["options"] or "{}")
    except ValueError:
        return {}


def _set(fid: int, **fields) -> None:
    db.update("follows", "id", fid, updated_at=db.now(), **fields)


def _vid(video_key: str) -> str:
    """'douyin:<id>' / 'xhs:<id>' → mã video."""
    return video_key.split(":", 1)[1]


def _known(platform: str = "douyin") -> set[str]:
    """Mã video của nền tảng đã thấy khi theo dõi (mọi kênh, kể cả kênh đã xoá)."""
    return {_vid(r["video_key"]) for r in db.rows("SELECT video_key FROM follow_videos WHERE video_key LIKE ?", f"{platform}:%")}


def _account(account_id: int | None) -> dict | None:
    """Kênh Gami còn dùng được cho bài từ link (chưa xoá, là kênh TikTok); không thì None (nháp chung)."""
    a = db.row("SELECT * FROM accounts WHERE id = ? AND deleted_at IS NULL", account_id) if account_id else None
    return a if a and a["platform"] in AI_LABEL_APPS else None


def _check_account(account_id: int | None) -> None:
    if account_id is None:
        return
    a = db.row("SELECT * FROM accounts WHERE id = ? AND deleted_at IS NULL", account_id)
    if not a:
        raise HTTPException(400, "Tài khoản không tồn tại")
    if a["platform"] not in AI_LABEL_APPS:
        raise HTTPException(400, f"Bài từ link chỉ đăng lên kênh TikTok — {APPS[a['platform']].name} chưa hỗ trợ")


def _record(fid: int, v: dict, status: str, reason: str = "", job_id: int | None = None, platform: str = "douyin") -> None:
    db.execute("INSERT OR IGNORE INTO follow_videos(follow_id, video_key, url, descr, create_time, cover, duration, status, "
               "reason, link_job_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
               fid, f"{platform}:{v['id']}", v["url"], v.get("desc") or "", v.get("create_time") or 0, v.get("cover") or "",
               v.get("duration") or 0, status, reason, job_id, db.now(), db.now())


def plan(f: dict, videos: list[dict], known: set[str], jobs: dict[str, dict]) -> tuple[list[dict], list[tuple[dict, str, int | None]]]:
    """Kết quả 1 lượt quét → (video kéo về, mới nhất trước; [(video bỏ qua, lý do, việc đã có)]).
    Lần đầu (since_time = 0): `backfill` video mới nhất chưa làm, không ghi các video cũ còn lại.
    Các lần sau: video đăng sau mốc, tối đa max_videos video mới nhất; video đã có việc Từ link → bỏ qua (taken);
    quá số → bỏ qua (limit, kéo về tay được)."""
    since, first = f["since_time"], not f["since_time"]
    vids = sorted((v for v in videos if v["kind"] == "video" and v["id"] not in known and v["create_time"] > since),
                  key=lambda v: v["create_time"], reverse=True)
    take, skip = [], []
    for v in vids:
        j = jobs.get(v["id"])
        if j and j["status"] in douyin_users.TAKEN:
            if not first:
                skip.append((v, "taken", j["id"]))
        elif len(take) < (f["backfill"] if first else f["max_videos"]):
            take.append(v)
        elif not first:
            skip.append((v, "limit", None))
    return take, skip


# ---------------------------------------------------------------- luồng nền
class Scanner:
    def __init__(self):
        self.enabled = ENABLED
        self.current: int | None = None       # kênh đang quét
        self.progress: dict = {}
        self.waiting = ""                     # lý do đang chờ (hồ sơ Douyin / rednote bận…)
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if not self.enabled:
            log.warning("GAMI_FOLLOW=0: không quét kênh theo dõi")
            return
        self._thread = threading.Thread(target=self._loop, name="follow-scanner", daemon=True)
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
                log.exception("Lỗi vòng theo dõi kênh")
            self._wake.wait(TICK_SEC)
            self._wake.clear()

    def tick(self, now: datetime | None = None) -> None:
        self._relogin()
        waits: dict[str, str] = {}              # nền tảng có hồ sơ bận → lý do
        for f in db.rows("SELECT * FROM follows WHERE enabled = 1 ORDER BY COALESCE(last_scan_at, ''), id"):
            if self._stop.is_set():
                return
            if f["platform"] not in waits and due(f, now or datetime.now()):
                if self.scan(f) == "busy":
                    waits[f["platform"]] = self.waiting     # các kênh cùng nền tảng cũng chờ vòng sau
                    continue
                self.feed()
        self.waiting = " · ".join(waits.values())
        self.feed()

    def _relogin(self) -> None:
        """Kênh dừng vì chưa đăng nhập (Douyin / rednote): người dùng vừa đăng nhập thì quét lại ngay."""
        for p in SITE_NAMES:
            q = "WHERE enabled = 1 AND platform = ? AND last_status = 'need_login' AND next_try_at IS NULL"
            if db.row(f"SELECT 1 FROM follows {q}", p) and _logged_in(p):
                db.execute(f"UPDATE follows SET next_try_at = ? {q}", db.now(), p)

    # -- quét 1 kênh
    def scan(self, f: dict) -> str:
        """→ ok | new (có video mới) | error | busy (hồ sơ của nền tảng đang được dùng, thử vòng sau) | stop"""
        lock = _lock(f["platform"])
        if not lock.acquire(blocking=False):
            self.waiting = (f"Hồ sơ {SITE_NAMES.get(f['platform'], f['platform'])} đang bận (cửa sổ đăng nhập hoặc đang "
                            f"đọc trang user / bài) — quét khi xong")
            return "busy"
        self.waiting, self.current, self.progress = "", f["id"], {"scanned": 0, "fresh": 0}
        started = db.now()
        try:
            return self._scan(f, started)
        except NeedLogin as e:
            log.warning("Theo dõi #%s: %s", f["id"], e)
            _set(f["id"], last_scan_at=started, last_status="need_login", last_error=str(e), next_try_at=None)
            return "error"
        except Exception as e:
            # đếm lại từ đầu mỗi ngày: lần quét theo giờ hằng ngày đầu tiên không tính các lần lỗi hôm trước
            today = f["last_scan_at"] and f["last_scan_at"] >= _iso(last_slot(f, datetime.now()))
            fails = (f["fails"] if today else 0) + 1
            msg = str(e) if isinstance(e, DouyinError) else f"{type(e).__name__}: {e}"
            if not isinstance(e, DouyinError):
                log.exception("Theo dõi #%s: lỗi khi quét", f["id"])
            else:
                log.warning("Theo dõi #%s: quét lỗi (lần %d): %s", f["id"], fails, e)
            retry = _iso(datetime.now() + timedelta(minutes=RETRY_MIN)) if fails < MAX_FAILS else None
            _set(f["id"], last_scan_at=started, last_status="error", last_error=msg, fails=fails, next_try_at=retry)
            return "error"
        finally:
            self.current, self.progress = None, {}
            lock.release()

    def _scan(self, f: dict, started: str) -> str:
        platform = f["platform"]
        if not _logged_in(platform):
            site = SITE_NAMES.get(platform, platform)
            raise NeedLogin(f"Chưa đăng nhập {site} — {site} chỉ cho xem danh sách video của user khi đã đăng nhập")
        known, jobs = _known(platform), douyin_users.video_jobs(platform)
        first = not f["since_time"]
        want = max(1, f["backfill"]) if first else f["max_videos"]

        def progress(p: dict) -> None:
            self.progress = {"scanned": p["scanned"], "fresh": p["fresh"]}

        done = douyin_users.taken(jobs) | known
        if platform == "xhs":
            r = xhs_user.scan(xhs_users.PROFILE, f["user_key"], want, done, progress, self._stop, since=f["since_time"],
                              token=xhs_user.token_of(f["url"]))
        else:
            r = douyin_user.scan(douyin_users.PROFILE, f["user_key"], want, done, progress, self._stop,
                                 since=f["since_time"])
        if r["end"] == "stop":
            return "stop"
        cur = db.row("SELECT * FROM follows WHERE id = ?", f["id"])
        if not cur:                             # kênh bị xoá trong lúc quét
            return "stop"
        take, skip = plan(cur, r["videos"], known, jobs)
        for v, reason, jid in skip:
            _record(f["id"], v, "skipped", reason, jid, platform)
        for v in reversed(take):                # cũ trước: bài nháp tạo theo thứ tự đăng gốc
            _record(f["id"], v, "queued", platform=platform)
        u = r["user"] or {}
        mark = max([cur["since_time"], *(v["create_time"] for v in r["videos"])])
        _set(f["id"], since_time=mark, nickname=u.get("nickname") or cur["nickname"], avatar=u.get("avatar") or cur["avatar"],
             video_count=u.get("aweme_count") or u.get("note_count") or cur["video_count"], last_scan_at=started, last_status="ok", last_error="",
             last_new=len(take), last_seen=len(r["videos"]), fails=0, next_try_at=None)
        log.info("Theo dõi #%s %s: xem %d video, %d mới%s (%s)", f["id"], u.get("nickname") or cur["nickname"],
                 len(r["videos"]), len(take), f", bỏ qua {len(skip)}" if skip else "", r["end"])
        return "new" if take else "ok"

    # -- đưa video đang chờ sang "Từ link"
    def feed(self) -> int | None:
        """Mỗi lần 1 video, chỉ khi không còn việc "Từ link" nào đang chạy và Krillin rảnh.
        → id việc vừa tạo (None nếu chưa đưa được video nào)."""
        rows = db.rows("SELECT v.id vid, v.follow_id, v.video_key, v.url, v.descr, f.nickname, f.account_id, f.dub, "
                       "f.options, f.visibility FROM follow_videos v JOIN follows f ON f.id = v.follow_id "
                       "WHERE v.status = 'queued' AND f.enabled = 1 ORDER BY v.id")
        if not rows:
            return None
        jobs: dict[str, dict] = {}                  # nền tảng → việc Từ link theo mã video
        ready = []
        for r in rows:
            site = r["video_key"].split(":", 1)[0]
            if site not in jobs:
                jobs[site] = douyin_users.video_jobs(site)
            j = jobs[site].get(_vid(r["video_key"]))
            if j and j["status"] in douyin_users.TAKEN:     # người dùng vừa làm tay video này
                db.execute("UPDATE follow_videos SET status = 'skipped', reason = 'taken', link_job_id = ?, updated_at = ? "
                           "WHERE id = ?", j["id"], db.now(), r["vid"])
            else:
                ready.append(r)
        if not ready or db.row(f"SELECT 1 FROM link_jobs WHERE status IN {ACTIVE} LIMIT 1"):
            return None
        idle: dict[bool, bool] = {}
        for r in ready:
            dub = bool(r["dub"])
            if dub not in idle:
                idle[dub] = krillin_idle(dub)
            if idle[dub]:
                return self._release(r)
        return None

    def _release(self, r: dict) -> int:
        o = _opts(r)
        style = o.get("style") if o.get("style") in krillin.CONTENT_STYLES else krillin.DEFAULT_STYLE
        frame = o.get("frame") if o.get("frame") in FRAME_MODES else "blur"
        base = ({"dub": True, "voice_id": "", "voice": "", "quality": "high", "style": style, "frame": frame,
                 "auto_low_source": True} if r["dub"] else {"dub": False, "frame": frame})
        if r["nickname"]:
            base["user"] = r["nickname"][:80]
        base["follow"] = r["follow_id"]
        account = _account(r["account_id"])
        jid = krillin_jobs.add_job(r["url"], r["video_key"], json.dumps(base, ensure_ascii=False),
                                   account["id"] if account else None, r["visibility"], "post", "draft", None, r["descr"])
        db.execute("UPDATE follow_videos SET status = 'job', link_job_id = ?, updated_at = ? WHERE id = ?",
                   jid, db.now(), r["vid"])
        log.info("Theo dõi #%s: video %s → việc Từ link #%s (%s)", r["follow_id"], r["video_key"], jid,
                 "lồng tiếng" if r["dub"] else "không lồng tiếng")
        krillin_jobs.poller.wake()
        return jid


def krillin_idle(dub: bool = True) -> bool:
    """Hàng chờ Krillin trống (Krillin chạy trên cùng máy: đang lồng tiếng thì máy bận). Không kết nối được Krillin:
    video lồng tiếng chờ, video không lồng tiếng vẫn đi."""
    try:
        c = krillin.queue().get("counts") or {}
    except KrillinError:
        return not dub
    return not (c.get("running") or c.get("pending"))


scanner = Scanner()


# ---------------------------------------------------------------- API
def _counts() -> dict[int, dict]:
    out: dict[int, dict] = {}
    for r in db.rows("SELECT v.follow_id, v.status, j.status job_status, COUNT(*) n FROM follow_videos v "
                     "LEFT JOIN link_jobs j ON j.id = v.link_job_id GROUP BY v.follow_id, v.status, j.status"):
        c = out.setdefault(r["follow_id"], {"queued": 0, "jobs": 0, "active": 0, "done": 0, "failed": 0, "skipped": 0})
        if r["status"] == "queued":
            c["queued"] += r["n"]
        elif r["status"] == "job":
            c["jobs"] += r["n"]
            key = "active" if r["job_status"] in ACTIVE else "done" if r["job_status"] == "done" else "failed"
            c[key] += r["n"]
        elif r["status"] == "skipped":
            c["skipped"] += r["n"]
    return out


def _view(f: dict, counts: dict, now: datetime) -> dict:
    a = db.row("SELECT id, username, label, platform, deleted_at FROM accounts WHERE id = ?", f["account_id"]) \
        if f["account_id"] else None
    return {**f, "options": _opts(f), "account": a, "next_scan": next_scan(f, now), "scanning": scanner.current == f["id"],
            "progress": scanner.progress if scanner.current == f["id"] else None,
            "counts": counts.get(f["id"]) or {"queued": 0, "jobs": 0, "active": 0, "done": 0, "failed": 0, "skipped": 0}}


def _one(fid: int) -> dict:
    return _view(_follow(fid), _counts(), datetime.now())


@router.get("/api/follows")
def list_follows():
    now, counts = datetime.now(), _counts()
    inflight = db.row(f"SELECT v.follow_id, j.id job_id, j.status FROM follow_videos v JOIN link_jobs j ON j.id = v.link_job_id "
                      f"WHERE v.status = 'job' AND j.status IN {ACTIVE} ORDER BY j.id LIMIT 1")
    return {"follows": [_view(f, counts, now) for f in db.rows("SELECT * FROM follows ORDER BY id DESC")],
            "login": douyin_users.status()["login"], "xhs_login": xhs_users.status()["login"],
            "scanner": {"enabled": scanner.enabled, "current": scanner.current, "waiting": scanner.waiting,
                        "inflight": inflight, "default_at": norm_at(DEFAULT_AT)}}


class FollowIn(BaseModel):
    url: str
    account_id: int | None = None   # None = nháp chung
    dub: bool = False
    style: str = krillin.DEFAULT_STYLE
    frame: str = "blur"
    visibility: str = "public"
    max_videos: int = 5
    scan_at: str = ""               # '' = GAMI_FOLLOW_AT
    backfill: int = 5               # lần quét đầu: số video mới nhất đang có kéo về luôn (0 = chỉ ghi mốc)
    enabled: bool = True


class FollowPatch(BaseModel):
    account_id: int | None = None
    clear_account: bool = False     # đặt về nháp chung (account_id None không phân biệt được với "không đổi")
    dub: bool | None = None
    style: str | None = None
    frame: str | None = None
    visibility: str | None = None
    max_videos: int | None = None
    scan_at: str | None = None
    enabled: bool | None = None


def _check_opts(style: str | None, frame: str | None, visibility: str | None, max_videos: int | None) -> None:
    if style is not None and style not in krillin.CONTENT_STYLES:
        raise HTTPException(400, "Loại video không hợp lệ")
    if frame is not None and frame not in FRAME_MODES:
        raise HTTPException(400, "Kiểu khung không hợp lệ")
    if visibility is not None and visibility not in ("public", "friends", "private"):
        raise HTTPException(400, "visibility không hợp lệ")
    if max_videos is not None and not 1 <= max_videos <= MAX_VIDEOS:
        raise HTTPException(400, f"Số video mỗi lần quét từ 1 tới {MAX_VIDEOS}")


@router.post("/api/follows")
def add_follow(body: FollowIn):
    url = (krillin_jobs.extract_urls(body.url) or [body.url.strip()])[0]
    if not url:
        raise HTTPException(400, "Dán link trang user Douyin hoặc Xiaohongshu (rednote)")
    platform, key = user_of(url)
    old = db.row("SELECT id, nickname FROM follows WHERE platform = ? AND user_key = ?", platform, key)
    if old:
        raise HTTPException(409, f"Kênh {old['nickname'] or 'này'} đã có trong danh sách theo dõi")
    _check_account(body.account_id)
    _check_opts(body.style, body.frame, body.visibility, body.max_videos)
    if not 0 <= body.backfill <= MAX_VIDEOS:
        raise HTTPException(400, f"Số video lấy luôn lần đầu từ 0 tới {MAX_VIDEOS}")
    at = norm_at(body.scan_at or DEFAULT_AT)
    fid = db.execute(
        "INSERT INTO follows(platform, user_key, url, account_id, dub, options, visibility, enabled, max_videos, scan_at, "
        "backfill, next_try_at, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        platform, key, url, body.account_id, int(body.dub), json.dumps({"style": body.style, "frame": body.frame}), body.visibility,
        int(body.enabled), body.max_videos, at, body.backfill, db.now() if body.enabled else None, db.now(), db.now())
    scanner.wake()                  # quét luôn lần đầu: lấy tên kênh, ghi mốc (+ kéo backfill video mới nhất)
    return _one(fid)


@router.patch("/api/follows/{fid}")
def patch_follow(fid: int, body: FollowPatch):
    f = _follow(fid)
    _check_opts(body.style, body.frame, body.visibility, body.max_videos)
    fields: dict = {}
    if body.clear_account:
        fields["account_id"] = None
    elif body.account_id is not None:
        _check_account(body.account_id)
        fields["account_id"] = body.account_id
    if body.dub is not None:
        fields["dub"] = int(body.dub)
    if body.style is not None or body.frame is not None:
        o = _opts(f)
        o.update({k: v for k, v in (("style", body.style), ("frame", body.frame)) if v is not None})
        fields["options"] = json.dumps(o)
    for k in ("visibility", "max_videos"):
        if getattr(body, k) is not None:
            fields[k] = getattr(body, k)
    if body.scan_at is not None:
        fields["scan_at"] = norm_at(body.scan_at)
    if body.enabled is not None:
        fields["enabled"] = int(body.enabled)
        if body.enabled and not f["enabled"] and not f["last_scan_at"]:
            fields["next_try_at"] = db.now()
    if fields:
        _set(fid, **fields)
        scanner.wake()
    return _one(fid)


@router.delete("/api/follows/{fid}")
def delete_follow(fid: int):
    """Bỏ theo dõi. Video đã kéo về giữ trong follow_videos (thêm lại kênh cũng không kéo trùng); video còn chờ thì bỏ."""
    _follow(fid)
    if scanner.current == fid:
        raise HTTPException(409, "Đang quét kênh này — đợi xong rồi xoá")
    db.execute("DELETE FROM follow_videos WHERE follow_id = ? AND status = 'queued'", fid)
    db.execute("DELETE FROM follows WHERE id = ?", fid)
    return {"ok": True}


@router.post("/api/follows/scan-all")
def scan_all():
    db.execute("UPDATE follows SET next_try_at = ?, fails = 0 WHERE enabled = 1", db.now())
    scanner.wake()
    return {"ok": True, "count": db.row("SELECT COUNT(*) n FROM follows WHERE enabled = 1")["n"]}


@router.post("/api/follows/{fid}/scan")
def scan_now(fid: int):
    f = _follow(fid)
    if not f["enabled"]:
        raise HTTPException(409, "Kênh đang tắt theo dõi — bật lại rồi quét")
    if scanner.current != fid:
        _set(fid, next_try_at=db.now(), fails=0)
        scanner.wake()
    return _one(fid)


@router.get("/api/follows/{fid}/videos")
def follow_videos(fid: int):
    _follow(fid)
    return db.rows("SELECT v.*, j.status job_status, j.stage job_stage, j.last_error job_error, j.post_id, p.status post_status "
                   "FROM follow_videos v LEFT JOIN link_jobs j ON j.id = v.link_job_id LEFT JOIN posts p ON p.id = j.post_id "
                   "WHERE v.follow_id = ? ORDER BY v.create_time DESC, v.id DESC LIMIT 100", fid)


@router.post("/api/follows/{fid}/videos/{vid}/{action}")
def follow_video_action(fid: int, vid: int, action: str):
    """pull: video bỏ qua vì quá số mỗi lần quét → xếp hàng kéo về · drop: video đang chờ → bỏ, không kéo về."""
    v = db.row("SELECT * FROM follow_videos WHERE id = ? AND follow_id = ?", vid, fid)
    if not v:
        raise HTTPException(404, "Không có video này")
    if action == "pull":
        if not (v["status"] == "canceled" or (v["status"] == "skipped" and v["reason"] == "limit")):
            raise HTTPException(409, "Video này không kéo về được (đã kéo hoặc đã có việc Từ link)")
        j = douyin_users.video_jobs(v["video_key"].split(":", 1)[0]).get(_vid(v["video_key"]))
        if j and j["status"] in douyin_users.TAKEN:
            raise HTTPException(409, f"Video đã có việc Từ link #{j['id']}")
        db.execute("UPDATE follow_videos SET status = 'queued', reason = '', updated_at = ? WHERE id = ?", db.now(), vid)
        scanner.wake()
    elif action == "drop":
        if v["status"] != "queued":
            raise HTTPException(409, "Video không còn ở hàng chờ")
        db.execute("UPDATE follow_videos SET status = 'canceled', updated_at = ? WHERE id = ?", db.now(), vid)
    else:
        raise HTTPException(404, "Thao tác không hợp lệ")
    return {"ok": True}
