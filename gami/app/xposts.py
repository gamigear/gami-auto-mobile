"""Sao chép kênh TikTok sang Facebook / Instagram / YouTube Shorts: kênh TikTok đã có tương tác thì bài tốt của nó
được đăng lại ở các kênh tương ứng trên nền tảng khác.

- Mỗi kênh TikTok nguồn (accounts.xpost, JSON) có danh sách kênh đích (Facebook trên máy Android; YouTube Shorts,
  Instagram Reels đăng bằng Chrome trên Mac — gami/web_post.py) và ngưỡng: lượt xem tối thiểu, đã đăng ít nhất N giờ,
  không quá M ngày.
- Mỗi ngày (GAMI_XPOST_AT, mặc định 07:30) Gami đọc trang TikTok công khai của kênh nguồn (gami/tiktok_web.py, không
  cần đăng nhập), khớp video với bài Gami đã đăng (gami/xpost.match), lưu lượt xem / thích vào posts.stats. Kênh bật
  "Tự động" thì bài đạt ngưỡng thành NHÁP trong Gami cho từng kênh đích (caption đã chuyển cho nền tảng đó, chưa đăng
  gì); người dùng xem lại rồi tự hẹn giờ. Đọc lỗi (vd. TikTok đòi captcha) thì thử lại sau 1 giờ, tối đa 3 lần/ngày.
- Chỉ bài đăng qua Gami (còn file gốc không logo TikTok, hoặc video Google Drive) mới sao chép được.
- Không đăng trùng: bảng xposts nhớ bài nguồn nào đã chép sang kênh nào, kể cả khi bài sao chép bị xoá / huỷ (lượt tự
  động không tạo lại). Người dùng bấm "Sao chép lại" thì tạo lại được nếu bản trước đã xoá / huỷ.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import drive, tiktok_web, xpost
from ..posters import APPS, TIKTOK_APPS
from . import db, hub_stage

log = logging.getLogger("gami.xpost")
router = APIRouter()

SOURCE_APPS = TIKTOK_APPS
TARGET_APPS = xpost.TARGET_APPS
DONE = ("verified", "posted", "unverified")
DAILY_AT = os.environ.get("GAMI_XPOST_AT", "07:30")
RETRY_MIN = 60
MAX_TRIES = 3
TICK_SEC = 60
MAX_VIDEOS = 60
TIMEOUT = 150


def _now() -> datetime:
    return datetime.now()


# ---------------------------------------------------------------- cấu hình kênh nguồn
DEFAULTS = {"targets": [], "auto": True, "min_views": xpost.DEFAULT_MIN_VIEWS, "min_age_h": xpost.DEFAULT_MIN_AGE_H,
            "max_age_d": xpost.DEFAULT_MAX_AGE_D}


def config(a: dict | None) -> dict:
    try:
        raw = json.loads((a or {}).get("xpost") or "{}")
    except ValueError:
        raw = {}
    cfg = {**DEFAULTS, **{k: v for k, v in raw.items() if k in DEFAULTS}}
    cfg["targets"] = [int(t) for t in cfg["targets"] if str(t).isdigit()]
    return cfg


def _account(account_id: int) -> dict:
    a = db.row("SELECT * FROM accounts WHERE id = ? AND deleted_at IS NULL", account_id)
    if not a:
        raise HTTPException(404, "Không có tài khoản này")
    return a


def _source(account_id: int) -> dict:
    a = _account(account_id)
    if a["platform"] not in SOURCE_APPS:
        raise HTTPException(400, f"Chỉ sao chép từ kênh TikTok ({APPS[a['platform']].name} không phải TikTok)")
    return a


def live_targets(cfg: dict, source_id: int | None = None) -> list[dict]:
    if not cfg["targets"]:
        return []
    marks = ",".join("?" * len(cfg["targets"]))
    rows = db.rows(f"SELECT * FROM accounts WHERE id IN ({marks}) AND deleted_at IS NULL", *cfg["targets"])
    by_id = {r["id"]: r for r in rows if r["platform"] in TARGET_APPS and r["id"] != source_id}
    return [by_id[t] for t in cfg["targets"] if t in by_id]


def save_config(account_id: int, patch: dict) -> dict:
    a = _source(account_id)
    cfg = config(a)
    if "targets" in patch:
        ids = list(dict.fromkeys(int(t) for t in patch["targets"]))
        for t in ids:
            row = db.row("SELECT * FROM accounts WHERE id = ? AND deleted_at IS NULL", t)
            if not row:
                raise HTTPException(400, f"Không có tài khoản #{t}")
            if row["platform"] not in TARGET_APPS:
                raise HTTPException(400, f"{APPS[row['platform']].name} không phải kênh đích (chỉ Facebook, "
                                         "YouTube, Instagram)")
        cfg["targets"] = ids
    for k, lo, hi in (("min_views", 0, 10**9), ("min_age_h", 0, 24 * 90), ("max_age_d", 0, 3650)):
        if k in patch and patch[k] is not None:
            v = int(patch[k])
            if not lo <= v <= hi:
                raise HTTPException(400, f"{k} phải trong khoảng {lo}–{hi}")
            cfg[k] = v
    if "auto" in patch and patch["auto"] is not None:
        cfg["auto"] = bool(patch["auto"])
    db.update("accounts", "id", account_id, xpost=json.dumps(cfg))
    return cfg


# ---------------------------------------------------------------- bài nguồn + lượt xem
def handle_of(a: dict) -> str:
    return tiktok_web.username(a["username"]).lower()


def source_posts(handle: str) -> list[dict]:
    """Bài đã đăng (không phải bài sao chép) của mọi tài khoản TikTok trong Gami có cùng tên kênh."""
    marks = ",".join("?" * len(SOURCE_APPS))
    return db.rows(
        "SELECT p.*, a.username, a.platform FROM posts p JOIN accounts a ON a.id = p.account_id "
        f"WHERE lower(a.username) = ? AND a.platform IN ({marks}) AND p.status IN {DONE} AND p.action = 'post' "
        "AND p.xpost_of IS NULL ORDER BY p.finished_at DESC, p.id DESC",
        handle, *sorted(SOURCE_APPS))


def stats_of(p: dict) -> dict | None:
    try:
        st = json.loads(p.get("stats") or "null")
    except ValueError:
        return None
    return st if isinstance(st, dict) else None


def read_stats(a: dict) -> dict:
    """Đọc trang TikTok công khai, ghi lượt xem… vào bài Gami khớp được. Lỗi đọc → tiktok_web.WebError."""
    handle = handle_of(a)
    r = tiktok_web.profile_videos(handle, max_videos=MAX_VIDEOS, timeout=TIMEOUT)
    posts = source_posts(handle)
    matched = xpost.match(posts, r["videos"])
    at = db.now()
    by_id = {p["id"]: p for p in posts}
    for pid, v in matched.items():
        st = {k: v.get(k) for k in ("views", "likes", "comments", "shares", "saves", "duration", "posted_at", "url")}
        fields = {"stats": json.dumps(st), "stats_at": at}
        if not by_id[pid].get("video_url"):
            fields["video_url"] = v["url"]
        db.update("posts", "id", pid, **fields)
    return {"videos": len(r["videos"]), "matched": len(matched), "posts": len(posts), "end": r["end"],
            "nickname": (r.get("user") or {}).get("nickname") or ""}


# ---------------------------------------------------------------- sao chép
class Skip(Exception):
    pass


def duration_of(p: dict, probe: bool = True) -> float | None:
    """Thời lượng video (giây): TikTok báo, thông tin Google Drive, không thì ffprobe file trên Mac (probe=True)."""
    st = stats_of(p) or {}
    if st.get("duration"):
        return float(st["duration"])
    try:
        meta = json.loads(p.get("video_meta") or "{}")
    except ValueError:
        meta = {}
    if meta.get("duration"):
        return float(meta["duration"])
    if not probe or drive.is_drive(p["video_path"]) or not Path(p["video_path"]).is_file():
        return None
    from ..reframe import ReframeError, probe as ffprobe
    try:
        return float(ffprobe(Path(p["video_path"])).get("duration") or 0) or None
    except (ReframeError, OSError, ValueError):
        return None


def existing(source_post_id: int, target_id: int) -> dict | None:
    """Bản ghi đã sao chép + trạng thái bài sao chép (None khi bài đã bị xoá)."""
    x = db.row("SELECT * FROM xposts WHERE source_post_id = ? AND target_account_id = ?", source_post_id, target_id)
    if x:
        p = db.row("SELECT id, status FROM posts WHERE id = ?", x["post_id"]) if x["post_id"] else None
        x["post_status"] = p["status"] if p else None
    return x


def copy_post(src: dict, target: dict, how: str = "auto", again: bool = False, nickname: str = "") -> int:
    """Tạo bài nháp cho `target` từ bài TikTok `src`. Đã sao chép rồi → Skip (again=True và bản trước đã xoá / huỷ thì
    tạo lại)."""
    if target["platform"] not in TARGET_APPS:
        raise Skip(f"{APPS[target['platform']].name} không phải kênh đích")
    ex = existing(src["id"], target["id"])
    if ex and (not again or ex["post_status"] not in (None, "canceled")):
        raise Skip(f"đã sao chép (bài #{ex['post_id']})" if ex["post_status"] else "đã sao chép trước đây (bài đã xoá)")
    if why := xpost.too_long(target["platform"], duration_of(src)):
        raise Skip(why)
    if not drive.is_drive(src["video_path"]) and not Path(src["video_path"]).is_file():
        raise Skip("không còn file video gốc")
    source_acc = db.row("SELECT * FROM accounts WHERE id = ?", src["account_id"]) or {}
    caption = xpost.convert(src["caption"], target["platform"], drop_tags=source_acc.get("hashtags", ""),
                            add_tags=target.get("hashtags", ""),
                            fallback_title=nickname or source_acc.get("label") or "")
    now = db.now()
    with db.connect() as c:
        cur = c.execute(
            "INSERT INTO posts(account_id, video_path, video_name, video_meta, caption, visibility, action, ai_label, "
            "source, link_job_id, status, xpost_of, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 'post', ?, ?, ?, 'draft', ?, ?, ?)",
            (target["id"], src["video_path"], src["video_name"], src["video_meta"], caption, src["visibility"],
             src["ai_label"], src["source"], src["link_job_id"], src["id"], now, now))
        pid = cur.lastrowid
        if ex:
            c.execute("UPDATE xposts SET post_id = ?, how = ?, created_at = ? WHERE id = ?", (pid, how, now, ex["id"]))
        else:
            c.execute("INSERT INTO xposts(source_post_id, target_account_id, post_id, how, created_at) "
                      "VALUES (?, ?, ?, ?, ?)", (src["id"], target["id"], pid, how, now))
    log.info("Sao chép bài #%s → %s %s: nháp #%s", src["id"], APPS[target["platform"]].name, target["username"], pid)
    hub_stage.changed(pid)
    return pid


def auto_copy(a: dict, cfg: dict, nickname: str = "") -> dict:
    """Bài đạt ngưỡng chưa chép sang kênh đích nào thì tạo nháp. → {created: [...], skipped: [...]}"""
    created, skipped = [], []
    targets = live_targets(cfg, a["id"])
    if not targets:
        return {"created": created, "skipped": skipped}
    for p in source_posts(handle_of(a)):
        st = stats_of(p)
        if xpost.qualifies(st, (st or {}).get("posted_at") or p["finished_at"], cfg, _now()):
            continue
        for t in targets:
            if existing(p["id"], t["id"]):
                continue
            try:
                pid = copy_post(p, t, "auto", nickname=nickname)
                created.append({"source": p["id"], "target": t["id"], "post": pid})
            except Skip as e:
                skipped.append({"source": p["id"], "target": t["id"], "reason": str(e)})
    return {"created": created, "skipped": skipped}


# ---------------------------------------------------------------- lượt quét
_running: set[int] = set()
_run_lock = threading.Lock()


def recover() -> None:
    db.execute("UPDATE xpost_scans SET status = 'failed', error = 'App khởi động lại khi đang quét', finished_at = ? "
               "WHERE status = 'running'", db.now())


def scan(account_id: int, trigger: str = "auto") -> dict:
    """Chạy 1 lượt quét (đồng bộ). → bản ghi xpost_scans."""
    with _run_lock:
        if account_id in _running:
            raise HTTPException(409, "Kênh này đang được quét")
        _running.add(account_id)
    sid = db.execute("INSERT INTO xpost_scans(account_id, trigger, created_at) VALUES (?, ?, ?)",
                     account_id, trigger, db.now())
    try:
        a = _source(account_id)
        cfg = config(a)
        summary = read_stats(a)
        if cfg["auto"]:
            summary.update(auto_copy(a, cfg, summary.get("nickname", "")))
        db.update("xpost_scans", "id", sid, status="done", summary=json.dumps(summary, ensure_ascii=False),
                  finished_at=db.now())
        log.info("Quét %s: %s video, khớp %s bài, tạo %s nháp", a["username"], summary["videos"], summary["matched"],
                 len(summary.get("created", [])))
    except Exception as e:
        err = str(e.detail) if isinstance(e, HTTPException) else str(e) if isinstance(e, tiktok_web.WebError) \
            else f"{type(e).__name__}: {e}"
        if not isinstance(e, (HTTPException, tiktok_web.WebError)):
            log.exception("Lỗi quét kênh #%s", account_id)
        db.update("xpost_scans", "id", sid, status="failed", error=err, finished_at=db.now())
    finally:
        with _run_lock:
            _running.discard(account_id)
    return db.row("SELECT * FROM xpost_scans WHERE id = ?", sid)


def start_scan(account_id: int, trigger: str = "manual") -> None:
    _source(account_id)
    if account_id in _running:
        raise HTTPException(409, "Kênh này đang được quét")
    threading.Thread(target=scan, args=(account_id, trigger), name=f"xp-{account_id}", daemon=True).start()


def due_accounts(now: datetime | None = None) -> list[int]:
    """Kênh nguồn tới lượt quét hằng ngày: bật tự động, có kênh đích, hôm nay chưa quét xong, chưa thử quá
    MAX_TRIES lần, lần thử trước cách RETRY_MIN phút."""
    now = now or _now()
    hh, mm = (int(x) for x in DAILY_AT.split(":"))
    if now < now.replace(hour=hh, minute=mm, second=0, microsecond=0):
        return []
    day = now.date().isoformat()
    out = []
    marks = ",".join("?" * len(SOURCE_APPS))
    for a in db.rows(f"SELECT * FROM accounts WHERE deleted_at IS NULL AND xpost != '' AND platform IN ({marks})",
                     *sorted(SOURCE_APPS)):
        cfg = config(a)
        if not cfg["auto"] or not live_targets(cfg, a["id"]) or a["id"] in _running:
            continue
        runs = db.rows("SELECT status, created_at FROM xpost_scans WHERE account_id = ? AND substr(created_at, 1, 10) = ? "
                       "ORDER BY id", a["id"], day)
        if any(r["status"] == "done" for r in runs) or len(runs) >= MAX_TRIES:
            continue
        if runs and datetime.fromisoformat(runs[-1]["created_at"]) + timedelta(minutes=RETRY_MIN) > now:
            continue
        out.append(a["id"])
    return out


class Daily:
    def __init__(self):
        default = "0" if os.environ.get("GAMI_NO_WORKER") == "1" else "1"
        self.enabled = os.environ.get("GAMI_XPOST", default) == "1"
        self._stop = threading.Event()

    def start(self) -> None:
        recover()
        if not self.enabled:
            log.warning("Quét sao chép kênh hằng ngày đang tắt (GAMI_XPOST)")
            return
        threading.Thread(target=self._loop, name="xpost-daily", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        self._stop.wait(90)         # để app khởi động xong
        while not self._stop.is_set():
            try:
                for aid in due_accounts():
                    if self._stop.is_set():
                        break
                    scan(aid, "auto")
            except Exception:
                log.exception("Lỗi vòng quét sao chép kênh")
            self._stop.wait(TICK_SEC)


daily = Daily()


# ---------------------------------------------------------------- API
def _target_view(t: dict) -> dict:
    return {"id": t["id"], "platform": t["platform"], "username": t["username"], "label": t["label"],
            "active": t["active"]}


def overview(account_id: int) -> dict:
    a = _source(account_id)
    cfg = config(a)
    targets = live_targets(cfg, a["id"])
    last = db.row("SELECT * FROM xpost_scans WHERE account_id = ? ORDER BY id DESC LIMIT 1", account_id)
    if last:
        last["summary"] = json.loads(last["summary"] or "{}")
    posts = []
    now = _now()
    for p in source_posts(handle_of(a))[:60]:
        st = stats_of(p)
        dur = duration_of(p, probe=False)
        copies = {}
        for t in targets:
            x = existing(p["id"], t["id"])
            copies[t["id"]] = ({"post": x["post_id"], "status": x["post_status"], "how": x["how"]} if x else
                               {"too_long": xpost.too_long(t["platform"], dur) or None})
        posts.append({"id": p["id"], "caption": p["caption"][:200], "video_name": p["video_name"],
                      "finished_at": p["finished_at"], "visibility": p["visibility"], "video_url": p["video_url"],
                      "ai_label": p["ai_label"], "stats": st, "stats_at": p["stats_at"],
                      "account_id": p["account_id"], "platform": p["platform"],
                      "below": ("bài riêng tư trên TikTok, không có lượt xem công khai — sao chép tay nếu muốn"
                                if not st and p["visibility"] in ("private", "friends") else
                                xpost.qualifies(st, (st or {}).get("posted_at") or p["finished_at"], cfg, now) or None),
                      "copies": copies})
    return {"config": cfg, "targets": [_target_view(t) for t in targets], "scan": last,
            "running": account_id in _running, "daily_at": DAILY_AT, "posts": posts}


class XpostPatch(BaseModel):
    targets: list[int] | None = None
    auto: bool | None = None
    min_views: int | None = None
    min_age_h: int | None = None
    max_age_d: int | None = None


class CopyBody(BaseModel):
    posts: list[int]
    targets: list[int]
    again: bool = False         # bản trước đã xoá / huỷ thì tạo lại


@router.get("/api/xpost/{account_id}")
def get_xpost(account_id: int):
    return overview(account_id)


@router.patch("/api/xpost/{account_id}")
def patch_xpost(account_id: int, body: XpostPatch):
    return {"config": save_config(account_id, body.model_dump(exclude_none=True))}


@router.post("/api/xpost/{account_id}/scan")
def post_scan(account_id: int):
    start_scan(account_id, "manual")
    return {"ok": True}


@router.post("/api/xpost/copy")
def post_copy(body: CopyBody):
    """Người dùng tự chọn bài để sao chép (bỏ qua ngưỡng)."""
    if not body.posts or not body.targets:
        raise HTTPException(400, "Chọn bài và kênh đích")
    created, skipped = [], []
    targets = []
    for t in dict.fromkeys(body.targets):
        row = db.row("SELECT * FROM accounts WHERE id = ? AND deleted_at IS NULL", t)
        if not row or row["platform"] not in TARGET_APPS:
            raise HTTPException(400, f"Tài khoản #{t} không phải kênh đích")
        targets.append(row)
    for pid in dict.fromkeys(body.posts):
        src = db.row("SELECT p.*, a.platform FROM posts p JOIN accounts a ON a.id = p.account_id WHERE p.id = ?", pid)
        if not src or src["platform"] not in SOURCE_APPS or src["status"] not in DONE or src["xpost_of"]:
            skipped.append({"source": pid, "target": None, "reason": "không phải bài TikTok đã đăng"})
            continue
        for t in targets:
            try:
                created.append({"source": pid, "target": t["id"], "post": copy_post(src, t, "manual", body.again)})
            except Skip as e:
                skipped.append({"source": pid, "target": t["id"], "reason": str(e)})
    return {"created": created, "skipped": skipped}


