#!/usr/bin/env python3
"""Chờ các việc "Từ link" của Gami chạy xong, in tiến độ khi đổi và bảng kết quả cuối.

Dùng: python3 wait_jobs.py <job_id> [<job_id> ...] [--gami http://127.0.0.1:8700] [--every 20]
Thoát 0 khi mọi việc đã kết thúc (done / failed / canceled), kể cả khi có việc lỗi.
"""
import json
import sys
import time
import urllib.request

ACTIVE = {"submitted", "processing", "awaiting_source_ok", "finishing"}


def fetch(base: str) -> list[dict]:
    with urllib.request.urlopen(base + "/api/link-jobs", timeout=15) as r:
        return json.load(r)


def main() -> int:
    args, base, every = [], "http://127.0.0.1:8700", 20
    it = iter(sys.argv[1:])
    for a in it:
        if a == "--gami":
            base = next(it).rstrip("/")
        elif a == "--every":
            every = int(next(it))
        else:
            args.append(int(a))
    ids = set(args)
    if not ids:
        print("Cần ít nhất một job_id", file=sys.stderr)
        return 2
    seen, errors = {}, 0
    while True:
        try:
            jobs = {j["id"]: j for j in fetch(base) if j["id"] in ids}
            errors = 0
        except OSError as e:
            errors += 1
            print(f"{time.strftime('%H:%M:%S')} không gọi được Gami ({e}); thử lại", flush=True)
            if errors >= 15:
                return 1
            time.sleep(every)
            continue
        for jid in sorted(ids):
            j = jobs.get(jid)
            line = "đã bị xoá" if j is None else f"{j['status']} · {j.get('stage') or ''} {j.get('progress') or 0}%"
            if seen.get(jid) != line:
                seen[jid] = line
                print(f"{time.strftime('%H:%M:%S')} #{jid} {line}", flush=True)
        if all(j["status"] not in ACTIVE for j in jobs.values()):
            break
        time.sleep(every)
    print("\nKẾT QUẢ")
    for jid in sorted(ids):
        j = jobs.get(jid)
        if j is None:
            print(f"#{jid}: đã bị xoá khỏi Gami")
            continue
        notes = j.get("quality_notes") or {}
        info = j.get("video_info") or {}
        print(json.dumps({
            "job": jid, "url": j["url"], "status": j["status"], "dub": (j.get("options") or {}).get("dub", True) is not False,
            "style": (j.get("options") or {}).get("style", "dialogue"), "size": info.get("source"), "out": info.get("out"),
            "quality": j.get("quality_status") or "",
            "reason_codes": notes.get("reason_codes") or [], "warnings": notes.get("warnings") or [],
            "post_id": j.get("post_id"), "post_status": j.get("post_status"),
            "post_caption": j.get("post_caption") or "", "caption_error": j.get("caption_error") or "",
            "duration_s": info.get("duration"), "krillin_batch": j.get("krillin_batch_id"),
            "error": j.get("last_error") or "", "created_at": j["created_at"], "finished_at": j.get("finished_at"),
        }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
