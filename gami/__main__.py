"""CLI.

  python -m gami post VIDEO --caption "..." [--visibility private] [--mode stop|draft|post]
  python -m gami queue queue/tiktok.jsonl [--daily-limit 3] [--min-gap 120] [--jitter 20]
"""

from __future__ import annotations

import argparse
import json
import logging
import random
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

from .posters import POSTERS, PostJob, PostResult, StepError, make_poster

log = logging.getLogger("gami")
LOG_DIR = Path("logs")


def record(job: PostJob, result: PostResult | None, error: str = "", app: str = "tiktok") -> None:
    """Ghi mỗi lượt chạy thành 1 dòng trong logs/posts.jsonl."""
    row = {
        "time": datetime.now().isoformat(timespec="seconds"), "app": app,
        "video": str(job.video), "caption": job.caption,
        "visibility": job.visibility, "mode": job.mode, "ai_label": job.ai_label,
        "status": result.status if result else "error",
        "detail": result.detail if result else error,
        "screenshot": str(result.screenshot) if result else "",
    }
    with open(LOG_DIR / "posts.jsonl", "a") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def cmd_post(a) -> int:
    caption = a.caption if a.caption is not None else Path(a.caption_file).read_text().strip()
    poster = make_poster(a.serial, a.app)
    job = PostJob(Path(a.video), caption, a.visibility, a.mode,
                  verify=not a.no_verify, cleanup=not a.keep_remote, ai_label=a.ai_label)
    try:
        result = poster.run(job)
    except StepError as e:
        shot = poster.snapshot("error")
        log.error("%s (ảnh lỗi: %s)", e, shot)
        if poster.pressed_publish:   # đã bấm Đăng: có thể bài đã lên, không chạy lại tự động
            result = PostResult("unverified", shot, "", f"lỗi sau khi bấm Đăng — kiểm tra tay: {e}")
            record(job, result, app=a.app)
            return 2
        record(job, None, str(e), a.app)
        return 1
    record(job, result, app=a.app)
    log.info("Kết quả: %s %s", result.status, result.detail)
    return 0 if result.status != "unverified" else 2


def cmd_queue(a) -> int:
    """Đăng lần lượt các mục đến hạn trong file JSONL.

    Mỗi dòng: {"id": "...", "video": "...", "caption": "...", "at": "2026-10-23 19:00",
               "visibility": "public", "mode": "post"}
    Trạng thái lưu ở <file>.state.json, nên chạy lại không đăng trùng.
    """
    qfile = Path(a.file)
    state_file = qfile.with_suffix(".state.json")
    state = json.loads(state_file.read_text()) if state_file.exists() else {}
    items = [json.loads(l) for l in qfile.read_text().splitlines() if l.strip()]
    poster = make_poster(a.serial, a.app)

    def save():
        state_file.write_text(json.dumps(state, ensure_ascii=False, indent=2))

    while True:
        pending = [it for it in items if state.get(it["id"], {}).get("status") != "done"]
        if not pending:
            log.info("Hết hàng đợi.")
            return 0

        now = datetime.now()
        done_times = sorted(datetime.fromisoformat(s["at"]) for s in state.values() if s.get("status") == "done")
        today = [t for t in done_times if t.date() == now.date()]
        last = done_times[-1] if done_times else None

        for it in pending:
            # Giờ đăng thực tế = giờ hẹn + độ lệch ngẫu nhiên cố định cho từng mục.
            jitter = state.setdefault(it["id"], {}).setdefault(
                "jitter_min", round(random.uniform(-a.jitter, a.jitter), 1))
            due = datetime.fromisoformat(it["at"]) + timedelta(minutes=jitter)
            if due > now:
                continue
            if len(today) >= a.daily_limit:
                log.info("Đã đủ %d bài hôm nay, chờ sang ngày.", a.daily_limit)
                break
            if last and now - last < timedelta(minutes=a.min_gap):
                break
            if state[it["id"]].get("fails", 0) >= 3:
                continue

            log.info("Đăng %s (hẹn %s, lệch %+.1f phút)", it["id"], it["at"], jitter)
            job = PostJob(Path(it["video"]), it["caption"], it.get("visibility"),
                          it.get("mode", "post"), verify=it.get("verify", True),
                          ai_label=it.get("ai_label", False))
            try:
                result = poster.run(job)
                # Đã bấm Đăng thì coi là done kể cả khi chưa xác nhận được,
                # để không đăng lại trùng; "result" cho biết có cần xem tay không.
                state[it["id"]].update(status="done", at=datetime.now().isoformat(timespec="seconds"),
                                       result=result.status, detail=result.detail,
                                       screenshot=str(result.screenshot))
                record(job, result, app=a.app)
                if result.status == "unverified":
                    log.warning("%s: đã bấm Đăng nhưng chưa thấy trên hồ sơ, cần kiểm tra tay", it["id"])
            except StepError as e:
                shot = poster.snapshot("error")
                if poster.pressed_publish:   # có thể đã lên: đánh dấu done để không đăng trùng
                    state[it["id"]].update(status="done", at=datetime.now().isoformat(timespec="seconds"),
                                           result="unverified", detail=f"lỗi sau khi bấm Đăng: {e}",
                                           screenshot=str(shot))
                    record(job, PostResult("unverified", shot, "", str(e)), app=a.app)
                    log.error("Lỗi sau khi bấm Đăng %s: %s — kiểm tra tay", it["id"], e)
                    save()
                    break
                state[it["id"]]["fails"] = state[it["id"]].get("fails", 0) + 1
                state[it["id"]]["last_error"] = f"{e} ({shot})"
                record(job, None, str(e), a.app)
                log.error("Lỗi %s: %s", it["id"], e)
            save()
            break  # mỗi vòng tối đa 1 bài
        save()
        if a.once:
            return 0
        time.sleep(60)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="gami")
    p.add_argument("-s", "--serial", help="adb serial, hoặc UDID iPhone với --app ios_tiktok (mặc định: máy duy nhất đang cắm)")
    p.add_argument("--app", choices=list(POSTERS), default="tiktok",
                   help="app dùng để đăng (hồ sơ chính của máy)")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    pp = sub.add_parser("post", help="đăng 1 video")
    pp.add_argument("video")
    g = pp.add_mutually_exclusive_group(required=True)
    g.add_argument("--caption")
    g.add_argument("--caption-file")
    pp.add_argument("--visibility", choices=["public", "friends", "private"])
    pp.add_argument("--mode", choices=["stop", "draft", "post"], default="stop",
                    help="stop: dừng ở màn hình Đăng (mặc định); draft: lưu nháp; post: đăng thật")
    pp.add_argument("--no-verify", action="store_true", help="không vào hồ sơ kiểm tra sau khi đăng")
    pp.add_argument("--keep-remote", action="store_true", help="giữ file video trên máy sau khi đăng")
    pp.add_argument("--ai-label", action="store_true", help='bật nhãn "Nội dung do AI tạo" (chỉ app TikTok)')
    pp.set_defaults(fn=cmd_post)

    pq = sub.add_parser("queue", help="chạy hàng đợi theo lịch")
    pq.add_argument("file")
    pq.add_argument("--daily-limit", type=int, default=3)
    pq.add_argument("--min-gap", type=int, default=120, help="phút tối thiểu giữa 2 bài")
    pq.add_argument("--jitter", type=float, default=20, help="± phút lệch so với giờ hẹn")
    pq.add_argument("--once", action="store_true", help="chạy 1 vòng rồi thoát (dùng với cron/launchd)")
    pq.set_defaults(fn=cmd_queue)

    a = p.parse_args(argv)
    LOG_DIR.mkdir(exist_ok=True)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%Y-%m-%d %H:%M:%S",
                        handlers=[logging.StreamHandler(), logging.FileHandler(LOG_DIR / "gami.log")])
    for noisy in ("uiautomator2", "urllib3", "adbutils"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
