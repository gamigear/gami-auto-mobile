"""Báo cáo cuối ngày: 23:30 Claude kiểm tra một lượt các bài "Cần kiểm tra", rồi Gami gom bài còn treo + bài lỗi
thành một báo cáo (thẻ trên trang Tổng quan + thông báo trên Mac) để người dùng xác nhận, đưa bài lỗi về nháp hoặc
lên lịch lại.

Người dùng chọn 03/11/2026 (thay cho lượt kiểm tra 10 phút sau khi đăng): chạy 23:30; gồm mọi bài "Cần kiểm tra" (qua
hub hay trên Mac) và bài lỗi; Claude thấy video thì bài tự thành "Đã đăng"; mỗi bài Claude chỉ tự kiểm tra 1 lần.

- Báo cáo gồm bài chạy xong từ mốc của báo cáo trước tới 10 phút trước giờ chạy (TikTok cần vài phút mới hiện video
  trên hồ sơ); bài xong muộn hơn vào báo cáo hôm sau. Bài "Cần kiểm tra" còn treo từ trước vẫn vào báo cáo.
- App tắt đúng giờ báo cáo: bật lại thì chạy bù. Lần đầu (chưa có báo cáo nào) thì chờ tới giờ báo cáo.
- Chạy trong luồng kiểm tra của web_check (cùng luồng với "Nhờ Claude kiểm tra"), nên tắt GAMI_WEBCHECK=0 là tắt luôn.
- Trong báo cáo: bài Claude không thấy → "Đã lên" / "Không lên"; bài lỗi (kể cả bài vừa bấm "Không lên") → "Về nháp" /
  "Lên lịch lại". Không đăng lại thẳng bài "Cần kiểm tra" để tránh đăng trùng (gami/app/static/report.js).
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
from datetime import datetime, timedelta

from fastapi import APIRouter, HTTPException

from . import db, web_check

log = logging.getLogger("gami.day_report")
router = APIRouter()

REPORT_AT = os.environ.get("GAMI_REPORT_AT", "23:30")
NOTIFY = os.environ.get("GAMI_REPORT_NOTIFY", "1") == "1"     # thông báo trên Mac khi có báo cáo
SETTLE_MIN = 10             # bài vừa chạy xong chưa tới ngần ấy phút: để báo cáo sau
FIRST_WINDOW_H = 24         # báo cáo đầu tiên: bài lỗi trong 24 giờ qua
DONE_AT = "COALESCE(finished_at, updated_at)"
STARTED = datetime.now()    # lúc app bật: lần đầu chỉ chạy khi tới giờ báo cáo trong lúc app đang chạy
_requested = False          # người dùng bấm "Chạy báo cáo ngay"


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def _hm() -> tuple[int, int]:
    try:
        h, m = (int(x) for x in REPORT_AT.split(":"))
        if 0 <= h < 24 and 0 <= m < 60:
            return h, m
    except ValueError:
        pass
    log.warning("GAMI_REPORT_AT=%r không hợp lệ, dùng 23:30", REPORT_AT)
    return 23, 30


def last_slot(now: datetime) -> datetime:
    """Giờ báo cáo gần nhất đã qua."""
    h, m = _hm()
    slot = now.replace(hour=h, minute=m, second=0, microsecond=0)
    return slot if now >= slot else slot - timedelta(days=1)


def latest(done: bool = False) -> dict | None:
    return db.row("SELECT * FROM day_reports" + (" WHERE status = 'done'" if done else "") + " ORDER BY id DESC LIMIT 1")


def due(now: datetime) -> bool:
    slot = last_slot(now)
    last = latest()
    if last and last["created_at"] >= _iso(slot):
        return False
    return last is not None or slot >= STARTED


# ---------------------------------------------------------------- chạy báo cáo
def run(now: datetime | None = None) -> int:
    """Claude kiểm tra các bài treo chưa kiểm tra, rồi lưu báo cáo → id báo cáo."""
    now = now or datetime.now()
    until = _iso(now - timedelta(minutes=SETTLE_MIN))
    prev = latest(done=True)
    since = prev["until"] if prev else _iso(now - timedelta(hours=FIRST_WINDOW_H))
    todo = [r["id"] for r in db.rows(f"SELECT id FROM posts WHERE status = 'unverified' AND web_check_status = '' "
                                     f"AND {DONE_AT} <= ? ORDER BY {DONE_AT}", until)]
    rid = db.execute("INSERT INTO day_reports(status, since, until, summary, created_at) VALUES ('running', ?, ?, ?, ?)",
                     since, until, json.dumps({"checking": len(todo)}), db.now())
    log.info("Báo cáo #%s: Claude kiểm tra %s bài", rid, len(todo))
    found = []
    for pid in todo:
        try:
            if web_check.check_now(pid) == "found":
                found.append(pid)
        except Exception:
            log.exception("Báo cáo #%s: lỗi khi kiểm tra bài #%s", rid, pid)
    items, summary = collect(since, until, found)
    db.execute("UPDATE day_reports SET status = 'done', items = ?, summary = ?, finished_at = ? WHERE id = ?",
               json.dumps(items, ensure_ascii=False), json.dumps(summary), db.now(), rid)
    log.info("Báo cáo #%s: %s", rid, message(summary))
    notify(summary)
    return rid


def collect(since: str, until: str, found: list[int]) -> tuple[list[dict], dict]:
    items = [{"post_id": r["id"], "kind": "found", "detail": r["web_check_detail"]}
             for r in db.rows(f"SELECT id, web_check_detail FROM posts WHERE id IN ({','.join('?' * len(found))}) "
                              "AND status = 'verified'", *found)] if found else []
    for r in db.rows(f"SELECT id, web_check_detail, result_detail, last_error FROM posts WHERE status = 'unverified' "
                     f"AND {DONE_AT} <= ? ORDER BY {DONE_AT}", until):
        items.append({"post_id": r["id"], "kind": "unverified",
                      "detail": r["web_check_detail"] or r["result_detail"] or r["last_error"]})
    for r in db.rows(f"SELECT id, last_error, result_detail FROM posts WHERE status = 'failed' "
                     f"AND {DONE_AT} > ? AND {DONE_AT} <= ? ORDER BY {DONE_AT}", since, until):
        items.append({"post_id": r["id"], "kind": "failed", "detail": r["last_error"] or r["result_detail"]})
    posted = db.row(f"SELECT COUNT(*) n FROM posts WHERE status IN ('verified', 'posted') AND action = 'post' "
                    f"AND {DONE_AT} > ? AND {DONE_AT} <= ?", since, until)["n"]
    kinds = [i["kind"] for i in items]
    return items, {"posted": posted, "found": kinds.count("found"), "unverified": kinds.count("unverified"),
                   "failed": kinds.count("failed")}


def message(s: dict) -> str:
    need = s.get("unverified", 0) + s.get("failed", 0)
    return (f"{s.get('posted', 0)} bài đã đăng" + (f" (Claude xác nhận {s['found']})" if s.get("found") else "")
            + (f", {need} bài cần xử lý" if need else ", không có bài nào cần xử lý"))


def notify(summary: dict) -> None:
    """Thông báo trên Mac (app chạy bằng LaunchAgent trong phiên đăng nhập của người dùng)."""
    if not NOTIFY:
        return
    script = ["-e", "on run argv", "-e", 'display notification (item 1 of argv) with title "Gami · Báo cáo cuối ngày"',
              "-e", "end run"]
    try:
        r = subprocess.run(["osascript", *script, message(summary)], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError) as e:
        log.warning("Không gửi được thông báo báo cáo: %s", e)
        return
    if r.returncode:
        log.warning("Không gửi được thông báo báo cáo (mã %s): %s", r.returncode, (r.stderr or "").strip()[:200])


# ---------------------------------------------------------------- luồng nền (hook của web_check.checker)
def tick() -> None:
    global _requested
    if _requested or due(datetime.now()):
        _requested = False
        run()


def start() -> None:
    # Báo cáo đang chạy khi app tắt: bỏ, vòng sau chạy lại (bài đã kiểm tra không bị kiểm tra lại)
    db.execute("DELETE FROM day_reports WHERE status = 'running'")
    if tick not in web_check.checker.hooks:
        web_check.checker.hooks.append(tick)


# ---------------------------------------------------------------- API
def brief() -> dict:
    """Cho /api/state: giờ báo cáo, lượt kế tiếp, báo cáo gần nhất."""
    now = datetime.now()
    out = {"at": "%02d:%02d" % _hm(), "next_at": _iso(last_slot(now) + timedelta(days=1)),
           "enabled": web_check.checker.enabled, "latest": None}
    if r := latest():
        out["latest"] = {**r, "items": json.loads(r["items"] or "[]"), "summary": json.loads(r["summary"] or "{}")}
    return out


@router.post("/api/reports/run")
def request_run():
    """Người dùng bấm "Chạy báo cáo ngay" (không đợi tới giờ báo cáo)."""
    global _requested
    if not web_check.checker.enabled:
        raise HTTPException(409, "Kiểm tra bằng Claude đang tắt (GAMI_WEBCHECK=0)")
    if (r := latest()) and r["status"] == "running":
        raise HTTPException(409, "Báo cáo đang chạy")
    _requested = True
    web_check.checker.wake()
    return {"ok": True}


@router.post("/api/reports/{report_id}/seen")
def mark_seen(report_id: int):
    if not db.row("SELECT 1 FROM day_reports WHERE id = ?", report_id):
        raise HTTPException(404, "Không có báo cáo này")
    db.execute("UPDATE day_reports SET seen_at = COALESCE(seen_at, ?) WHERE id = ?", db.now(), report_id)
    return {"ok": True}
