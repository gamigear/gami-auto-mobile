"""Video 0 lượt xem: tìm các video công khai chưa có lượt xem nào của một tài khoản và ẩn chúng (chuyển quyền xem
sang "Chỉ bạn"). Không xoá video.

- Ẩn (`/hide`): người dùng bấm nút trên tài khoản -> máy duyệt các video công khai 0 lượt xem và ẩn luôn mọi video
  đăng từ MIN_AGE_HOURS trở lên (video mới hơn TikTok có thể chưa kịp đếm/phân phối: để nguyên). Lần bấm đó là
  sự đồng ý của người dùng cho lượt chạy; ngoài nút này không có đường nào khác đổi quyền xem.
- Chỉ quét (`/scan`): như trên nhưng không đổi gì, để xem trước.
Studio: bộ lọc "Lượt xem video < 1" + "Mọi người" ở tab Quản lý; TikTok: lưới hồ sơ. Trước khi đổi, máy mở video
kiểm tra lại vẫn 0 lượt xem; đổi xong mở lại Cài đặt quyền riêng tư xem đã giữ "Chỉ bạn".

Mỗi lượt chạy nền trong luồng `zv-<id>`, giữ khoá máy của worker (bài hẹn giờ trên máy đó chờ tới khi xong).
"""

from __future__ import annotations

import json
import logging
import threading

from fastapi import APIRouter, HTTPException

from ..posters import APPS, StepError, make_poster
from . import db, proxies
from .worker import worker

log = logging.getLogger("gami.zero_views")
router = APIRouter()

ZERO_VIEW_APPS = {"tiktok", "studio", "lite", "tiktok_island", "studio_island", "lite_island", "tiktok_xspace", "studio_xspace", "lite_xspace"}
MIN_AGE_HOURS = 24
steps: dict[int, str] = {}      # job id -> bước đang làm (log của poster trong luồng zv-<id>)


class _Progress(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        name = threading.current_thread().name
        if name.startswith("zv-"):
            steps[int(name[3:])] = record.getMessage()


logging.getLogger("gami.tiktok").addHandler(_Progress(logging.INFO))


def recover() -> None:
    """Việc đang chạy khi app tắt: không biết đã làm tới đâu."""
    db.execute("UPDATE view_jobs SET status = 'failed', error = 'App khởi động lại khi đang chạy', finished_at = ? "
               "WHERE status = 'running'", db.now())


def _account(account_id: int) -> dict:
    a = db.row("SELECT * FROM accounts WHERE id = ? AND deleted_at IS NULL", account_id)
    if not a:
        raise HTTPException(404, "Không có tài khoản này")
    if a["platform"] not in ZERO_VIEW_APPS:
        raise HTTPException(400, f"Chưa hỗ trợ quét video 0 lượt xem trên {APPS[a['platform']].name} "
                                 f"(có: TikTok, TikTok Lite, TikTok Studio)")
    return a


def _job(job_id: int | None) -> dict | None:
    if job_id is None:
        return None
    j = db.row("SELECT * FROM view_jobs WHERE id = ?", job_id)
    if j:
        j["items"] = json.loads(j["items"])
        if j["status"] == "running":
            j["step"] = steps.get(j["id"], "Bắt đầu")
    return j


def _poster(a: dict):
    """Mở app đúng tài khoản (qua proxy của tài khoản / của máy nếu có gán), như lúc đăng bài."""
    serial = a["device_serial"]
    if why := proxies.blocks_app(serial, APPS[a["platform"]], a["id"]):
        raise StepError(why)
    proxies.ensure(serial, account_id=a["id"])
    p = make_poster(serial, a["platform"])
    p.ensure_app()
    p.switch_account(a["username"])
    return p


def _start(a: dict, kind: str, label: str, fn) -> int:
    """Giữ khoá máy, tạo việc, chạy fn(job_id) trong luồng nền. Máy bận -> 409."""
    serial = a["device_serial"]
    lk = worker.lock(serial)
    if not lk.acquire(blocking=False):
        raise HTTPException(409, f"Thiết bị đang bận: {worker.busy_reason(serial)}")
    try:
        job_id = db.execute("INSERT INTO view_jobs(account_id, kind, created_at) VALUES (?, ?, ?)",
                            a["id"], kind, db.now())
    except Exception:
        lk.release()
        raise
    worker.busy[serial] = label

    def body():
        try:
            fn(job_id)
            db.update("view_jobs", "id", job_id, status="done", finished_at=db.now())
        except Exception as e:
            log.exception("Việc %s #%s lỗi", kind, job_id)
            db.update("view_jobs", "id", job_id, status="failed", finished_at=db.now(),
                      error=f"{type(e).__name__}: {e}" if not isinstance(e, StepError) else str(e))
        finally:
            steps.pop(job_id, None)
            worker.busy.pop(serial, None)
            lk.release()

    threading.Thread(target=body, name=f"zv-{job_id}", daemon=True).start()
    return job_id


@router.get("/api/accounts/{account_id}/zero-views")
def zero_views(account_id: int):
    """Lượt quét/ẩn gần nhất của tài khoản (kèm từng video tìm thấy)."""
    a = _account(account_id)
    last = db.row("SELECT id FROM view_jobs WHERE account_id = ? ORDER BY id DESC LIMIT 1", a["id"])
    return {"job": _job(last and last["id"]), "min_age_hours": MIN_AGE_HOURS,
            "busy": worker.busy.get(a["device_serial"], "")}


def _run(account_id: int, hide: bool) -> dict:
    a = _account(account_id)

    def run(job_id: int):
        p = _poster(a)
        items: list[dict] = []

        def on_video(v, res):
            age = v.age_hours()
            it = {**v.as_dict(), "idx": len(items), "age_hours": round(age, 1) if age is not None else None,
                  # không rõ giờ đăng cũng để nguyên
                  "too_new": not v.old_enough(MIN_AGE_HOURS), "hide": None}
            if isinstance(res, StepError):
                try:
                    shot = str(p.snapshot("hide_error"))
                except Exception:
                    shot = ""
                it["hide"] = {"ok": False, "detail": str(res), "shot": shot, "at": db.now()}
            elif res:
                it["hide"] = {"ok": True, "detail": res[0], "shot": str(res[1]), "at": db.now()}
            items.append(it)
            db.update("view_jobs", "id", job_id, items=json.dumps(items, ensure_ascii=False))

        p.zero_views(on_video, MIN_AGE_HOURS if hide else None)
        log.info("%s %s: %d video công khai 0 lượt xem, đã ẩn %d", "Ẩn" if hide else "Quét", a["username"],
                 len(items), sum(1 for it in items if (it["hide"] or {}).get("ok")))

    what = "ẩn video 0 lượt xem" if hide else "quét video 0 lượt xem"
    return {"id": _start(a, "hide" if hide else "scan", f"{what} · {a['username']}", run)}


@router.post("/api/accounts/{account_id}/zero-views/scan")
def scan(account_id: int):
    """Chỉ quét, không đổi gì."""
    return _run(account_id, hide=False)


@router.post("/api/accounts/{account_id}/zero-views/hide")
def hide(account_id: int):
    """Ẩn mọi video công khai 0 lượt xem đăng từ MIN_AGE_HOURS trở lên. Chỉ gọi khi người dùng bấm nút."""
    return _run(account_id, hide=True)
