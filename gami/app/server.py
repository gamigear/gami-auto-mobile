"""Web app quản lý đăng bài: chạy `python -m gami.app` rồi mở http://127.0.0.1:8700"""

from __future__ import annotations

import json
import logging
import random
import shutil
import subprocess
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path

import adbutils
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .. import drive, hub
from ..hashtags import MAX_HASHTAGS, find as find_tags, over_limit as tags_over
from ..ios import IOSDevice
from ..posters import (AI_LABEL_APPS, APPS, BROWSER_APPS, CAPTION_LIMITS, DRAFT_APPS, IOS_APPS, POSTERS, SOUND_APPS, TIKTOK_APPS,
                       StepError, TikTokPoster, ios_devices, make_poster)
from . import (assistant, auth, db, day_report, douyin_users, follows, hub_stage, krillin_jobs, proxies, remote, sounds, watermarks,
               web_accounts, web_check, xhs_users, xposts, zero_views)
from .worker import DeviceBusy, all_devices, worker

log = logging.getLogger("gami.app")
STATIC = Path(__file__).parent / "static"
VIDEO_EXT = {".mp4", ".mov", ".m4v"}


@asynccontextmanager
async def lifespan(_app):
    db.init()
    zero_views.recover()
    Path("debug").mkdir(exist_ok=True)
    worker.start()
    krillin_jobs.poller.start()     # việc "từ link" (KrillinAI)
    day_report.start()              # báo cáo cuối ngày 23:30, chạy trong luồng kiểm tra của web_check
    web_check.checker.start()       # Claude kiểm tra bài đã lên chưa (trang hồ sơ web)
    hub_stage.stager.start()        # đẩy sẵn video của bài nháp / hẹn giờ lên hub
    follows.scanner.start()         # theo dõi kênh: quét video mới của user Douyin / Xiaohongshu mỗi ngày → bài nháp
    xposts.daily.start()            # sao chép kênh TikTok: đọc lượt xem hằng ngày, bài đạt ngưỡng thành nháp
    yield
    worker.stop()
    krillin_jobs.poller.stop()
    web_check.checker.stop()
    hub_stage.stager.stop()
    follows.scanner.stop()
    xposts.daily.stop()
    web_accounts.close()        # cửa sổ đăng nhập YouTube / Instagram (Chrome của kênh web)
    douyin_users.close()        # cửa sổ đăng nhập Douyin / lượt đọc trang user (Chrome riêng của Gami)
    xhs_users.close()           # cửa sổ đăng nhập rednote
    remote.close_all()          # cửa sổ điều khiển scrcpy + đường hầm video


app = FastAPI(title="Gami auto mobile", lifespan=lifespan)
app.add_middleware(auth.AuthMiddleware)   # mở ra ngoài (gami.example.com) thì phải đăng nhập; trên Mac thì không
app.include_router(assistant.router)     # trợ lý chat (Claude qua shim), nút nổi góc phải
app.include_router(day_report.router)
app.include_router(krillin_jobs.router)
app.include_router(douyin_users.router)
app.include_router(xhs_users.router)
app.include_router(follows.router)
app.include_router(proxies.router)
app.include_router(remote.router)
app.include_router(sounds.router)
app.include_router(watermarks.router)
app.include_router(web_accounts.router)
app.include_router(web_check.router)
app.include_router(xposts.router)
app.include_router(zero_views.router)
app.mount("/media", StaticFiles(directory=db.MEDIA_DIR, check_dir=False), name="media")
app.mount("/debug", StaticFiles(directory="debug", check_dir=False), name="debug")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    # gắn ?v=<mtime> để trình duyệt luôn lấy CSS/JS mới sau khi cập nhật
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    for name in ("app.css", "caption.js", "app.js", "link.css", "link.js", "dyuser.js", "proxy.css", "proxy.js", "zeroview.css", "zeroview.js",
                 "watermark.css", "watermark.js", "follow.css", "follow.js", "xpost.css", "xpost.js",
                 "sound.css", "sound.js", "assistant.css", "assistant.js"):
        html = html.replace(f"/static/{name}", f"/static/{name}?v={int((STATIC / name).stat().st_mtime)}")
    return Response(html, media_type="text/html", headers={"Cache-Control": "no-cache"})


# ---------------- trạng thái chung ----------------
@app.get("/api/state")
def state():
    connected = all_devices()
    for serial, info in connected.items():
        if info["state"] == "device":
            db.execute(
                "INSERT INTO devices(serial, model, last_seen, hub) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(serial) DO UPDATE SET model = excluded.model, last_seen = excluded.last_seen, "
                "hub = excluded.hub",
                serial, info["model"], db.now(), info.get("hub", ""))
    devices = db.rows("SELECT * FROM devices ORDER BY serial")
    for d in devices:
        live = connected.get(d["serial"], {})
        d["state"] = live.get("state", "offline")
        if d["serial"] == db.WEB_SERIAL:    # Chrome trên Mac (kênh YouTube / Instagram web): luôn sẵn sàng
            d["state"], d["web"] = "device", True
        d["hub"] = live.get("hub", d["hub"])   # đang thấy máy ở đâu (cả lúc chưa cho phép gỡ lỗi); mất hẳn thì giữ hub lần cuối
        d["busy"] = worker.busy.get(d["serial"], "")
        d["control"] = remote.running(d["serial"])   # cửa sổ điều khiển (scrcpy) đang mở trên Mac
    counts = {r["status"]: r["n"] for r in db.rows("SELECT status, COUNT(*) n FROM posts GROUP BY status")}
    return {"devices": devices, "hubs": hub.status(), "counts": counts, "waiting": worker.waiting,
            "progress": worker.progress,
            "worker_enabled": worker.enabled, "now": db.now(),
            "apps": {k: {"name": a.name, "package": a.package, "profile": a.profile} for k, a in APPS.items() if k in POSTERS},
            "draft_apps": sorted(DRAFT_APPS), "ai_label_apps": sorted(AI_LABEL_APPS), "ios_apps": sorted(IOS_APPS),
            "max_hashtags": MAX_HASHTAGS, "tiktok_apps": sorted(TIKTOK_APPS), "report": day_report.brief(),
            "caption_limits": CAPTION_LIMITS,
            "browser_apps": sorted(BROWSER_APPS), "xpost_targets": sorted(xposts.TARGET_APPS),
            "sound_apps": sorted(SOUND_APPS),
            "web_serial": db.WEB_SERIAL}


# ---------------- thiết bị ----------------
class DevicePatch(BaseModel):
    name: str


@app.patch("/api/devices/{serial}")
def rename_device(serial: str, body: DevicePatch):
    db.update("devices", "serial", serial, name=body.name.strip())
    return {"ok": True}


@app.post("/api/devices/{serial}/sync")
def sync_accounts(serial: str):
    """Đọc các tài khoản đã đăng nhập trong từng app (TikTok, Lite, Studio, Facebook, YouTube) trên máy."""
    if serial == db.WEB_SERIAL:
        raise HTTPException(400, "Kênh Chrome trên Mac thêm tay ở trang Tài khoản, không đồng bộ")

    def op():
        out = {}
        if serial in ios_devices(fresh=True):
            keys = sorted(IOS_APPS)
        else:
            proxies.ensure(serial)      # mở app khi máy chưa đi qua proxy được gán = lộ IP nhà
            p0 = TikTokPoster(serial)
            # hồ sơ của AppSpec ("" = chính, "Island") -> package đã cài ở hồ sơ đó; tên hồ sơ trên máy có thể khác
            # chút (vd "GamiIsland") — xem TikTokPoster.match_profile. Máy không có hồ sơ đó thì bỏ qua các app của nó.
            profs = p0.profiles()
            users = {"": 0}
            for prof in {APPS[k].profile for k in POSTERS} - {""}:
                if (name := p0.match_profile(profs, prof)) is not None:
                    users[prof] = profs[name][0]
            installed = {prof: p0.shell(f"pm list packages --user {uid}").split() for prof, uid in users.items()}
            keys = [k for k in POSTERS if k not in IOS_APPS and k not in BROWSER_APPS
                    and f"package:{APPS[k].package}" in installed.get(APPS[k].profile, [])]
        for key in keys:
            if why := proxies.blocks_app(serial, APPS[key]):
                out[key] = {"error": why}
                continue
            try:
                p = make_poster(serial, key)
                p.ensure_app()
                names, current = p.list_accounts()
                out[key] = {"accounts": names, "current": current}
            except StepError as e:
                out[key] = {"error": str(e)}
            except adbutils.AdbError as e:   # máy rớt USB giữa chừng: báo theo app thay vì lỗi 500
                out[key] = {"error": f"Mất kết nối adb: {e}"}
        return out
    try:
        found = worker.device_op(serial, "đồng bộ tài khoản", op)
    except DeviceBusy as e:
        raise HTTPException(409, f"Thiết bị đang bận: {e}")
    except StepError as e:
        raise HTTPException(502, str(e))
    db.execute("INSERT OR IGNORE INTO devices(serial, last_seen) VALUES (?, ?)", serial, db.now())
    for app_key, res in found.items():
        if "error" in res:
            continue
        db.execute("UPDATE accounts SET on_device = 0 WHERE device_serial = ? AND platform = ?", serial, app_key)
        for n in res["accounts"]:
            db.execute(
                "INSERT INTO accounts(device_serial, platform, username, created_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(device_serial, platform, username) DO UPDATE SET on_device = 1, deleted_at = NULL",
                serial, app_key, n, db.now())
    if found and all("error" in r for r in found.values()):
        raise HTTPException(500, "; ".join(f"{APPS[k].name}: {r['error']}" for k, r in found.items()))
    return {"apps": found}


@app.get("/api/devices/{serial}/screen")
def screen(serial: str):
    def op():
        import io
        if serial in ios_devices():
            import tempfile
            from PIL import Image
            with tempfile.TemporaryDirectory() as tmp:
                img = Image.open(IOSDevice(serial).screenshot(Path(tmp) / "s.png")).convert("RGB")
        else:
            img = TikTokPoster(serial).d.screenshot()
        img.thumbnail((720, 1000))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
    try:
        png = worker.device_op(serial, "chụp màn hình", op)
    except DeviceBusy as e:
        raise HTTPException(409, f"Thiết bị đang bận: {e}")
    return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})


@app.get("/api/thumb/{name}")
def thumb(name: str, rk: str = ""):
    """Ảnh bìa nhỏ của video (khung hình ở giây 0.5), tạo bằng ffmpeg và lưu cache.
    name = "gdrive:<id>": ảnh bìa của video Google Drive (rk = resourcekey của link, nếu có)."""
    if drive.is_drive(name):
        return _drive_thumb(drive.drive_id(name), rk)
    src = db.MEDIA_DIR / Path(name).name
    if not src.is_file():
        raise HTTPException(404, "Không có video")
    out = db.THUMB_DIR / (src.stem + ".jpg")
    if not out.exists():
        db.THUMB_DIR.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", "0.5", "-i", str(src),
                            "-frames:v", "1", "-vf", "scale=270:-2", "-q:v", "4", str(out)],
                           capture_output=True)
        if r.returncode != 0 or not out.exists():
            raise HTTPException(500, "Không tạo được ảnh bìa")
    return FileResponse(out, headers={"Cache-Control": "max-age=86400"})


def _drive_thumb(file_id: str, rk: str):
    if not drive.valid_id(file_id):
        raise HTTPException(404, "Mã file Drive không hợp lệ")
    out = db.THUMB_DIR / f"gdrive_{file_id}.jpg"
    if not out.exists():
        db.THUMB_DIR.mkdir(parents=True, exist_ok=True)
        p = db.row("SELECT video_meta FROM posts WHERE video_path = ? AND video_meta != '' LIMIT 1",
                   drive.PREFIX + file_id)
        meta = json.loads(p["video_meta"]) if p else None
        try:
            meta = meta or drive.cached_meta(drive.DriveRef(file_id, "file", rk))
            drive.thumbnail(meta, out)
        except drive.DriveError as e:
            raise HTTPException(404, str(e))
    return FileResponse(out, headers={"Cache-Control": "max-age=86400"})


# ---------------- Google Drive ----------------
@app.get("/api/drive/status")
def drive_status():
    return drive.status()


class DriveResolve(BaseModel):
    links: str


@app.get("/api/drive/folders")
def drive_folders(parent: str = "", rk: str = ""):
    """Hộp chọn thư mục Drive của tài khoản: không có parent = thư mục được chia sẻ cho tài khoản dịch vụ."""
    if parent and not drive.valid_id(parent):
        raise HTTPException(400, "Mã thư mục không hợp lệ")
    try:
        return drive.list_folders(drive.DriveRef(parent, "folder", rk) if parent else None)
    except drive.DriveError as e:
        raise HTTPException(400, str(e)) from None


@app.post("/api/drive/resolve")
def drive_resolve(body: DriveResolve):
    """Link Drive (file / thư mục, nhiều link một lúc) -> thông tin từng video để chọn tạo bài. Không tải video."""
    refs, bad = drive.parse_links(body.links)
    if not refs and not bad:
        raise HTTPException(400, "Chưa dán link Google Drive nào")
    errors = [{"link": b, "error": "Không phải link Google Drive"} for b in bad]
    files: list[dict] = []
    folders = []
    for ref in [r for r in refs if r.kind == "folder"]:
        try:
            name, items = drive.list_folder(ref)
            folders.append({"id": ref.id, "name": name, "count": len(items),
                            "dirs": len({m["dir"] for m in items if m.get("dir")})})
            files += [{**m, "folder": name} for m in items]
        except drive.DriveError as e:
            errors.append({"link": ref.id, "error": str(e)})

    def meta(ref):
        try:
            return drive.file_meta(ref)
        except drive.DriveError as e:
            return {"error": str(e), "link": ref.id}
    with ThreadPoolExecutor(4) as pool:
        for m in pool.map(meta, [r for r in refs if r.kind == "file"]):
            (errors if "error" in m else files).append(m)
    unique = {f["id"]: f for f in reversed(files)}     # cùng video ở link file và link thư mục: giữ bản đầu
    used = _drive_post_counts()
    return {"files": [{**unique[i], "posts": used.get(i, 0)} for i in dict.fromkeys(f["id"] for f in files)],
            "errors": errors, "folders": folders}


def _drive_post_counts() -> dict[str, int]:
    """Mã file Drive -> số bài (trừ bài đã huỷ) đã tạo từ video đó."""
    return {drive.drive_id(r["video_path"]): r["n"] for r in db.rows(
        "SELECT video_path, COUNT(*) n FROM posts WHERE video_path LIKE ? AND status != 'canceled' "
        "GROUP BY video_path", drive.PREFIX + "%")}


# ---------------- tài khoản ----------------
@app.get("/api/accounts")
def list_accounts(deleted: bool = False):
    """Tài khoản đang dùng; deleted=1 thêm cả tài khoản đã xoá (giao diện cần tên của chúng cho bài cũ)."""
    accs = db.rows(
        "SELECT a.*, d.name device_name, d.model device_model FROM accounts a "
        "JOIN devices d ON d.serial = a.device_serial "
        + ("" if deleted else "WHERE a.deleted_at IS NULL ") + "ORDER BY a.device_serial, CASE a.platform WHEN 'tiktok' THEN 0 WHEN 'lite' THEN 1 WHEN 'studio' THEN 2 WHEN 'tiktok_island' THEN 3 WHEN 'lite_island' THEN 4 WHEN 'studio_island' THEN 5 WHEN 'tiktok_xspace' THEN 6 WHEN 'lite_xspace' THEN 7 WHEN 'studio_xspace' THEN 8 WHEN 'tiktok_mod' THEN 9 WHEN 'facebook' THEN 10 WHEN 'youtube' THEN 11 WHEN 'ios_tiktok' THEN 12 WHEN 'youtube_web' THEN 13 WHEN 'instagram_web' THEN 14 ELSE 15 END, a.username")
    today = datetime.now().date().isoformat()
    for a in accs:
        a["posted_today"] = db.row(
            "SELECT COUNT(*) n FROM posts WHERE account_id = ? AND action = 'post' "
            "AND status IN ('verified','posted','unverified') AND substr(finished_at,1,10) = ?",
            a["id"], today)["n"]
        a["scheduled"] = db.row(
            "SELECT COUNT(*) n FROM posts WHERE account_id = ? AND status = 'scheduled'", a["id"])["n"]
        a["watermark"] = watermarks.settings(a)
        if a["platform"] in BROWSER_APPS:
            a["web"] = web_accounts.status(a)      # đã đăng nhập trong Chrome của kênh chưa
        if a["platform"] in xposts.SOURCE_APPS:
            a["xpost"] = xposts.config(a)          # sao chép sang kênh khác
        else:
            a.pop("xpost", None)
        if a["platform"] in SOUND_APPS:
            a["sounds"] = sounds.info(a)           # nhạc Yêu thích / Gần đây + nhạc mặc định của kênh
        else:
            a.pop("sounds", None)
        a.pop("sound_default", None)
    return accs


NOTES_MAX = 20_000      # ghi chú tài khoản: đủ cho vài trăm link


class AccountPatch(BaseModel):
    label: str | None = None
    daily_limit: int | None = None
    min_gap_min: int | None = None
    jitter_min: int | None = None
    active: bool | None = None
    hashtags: str | None = None     # hashtag kênh, nối vào caption bài từ link
    drive_folder: str | None = None  # link thư mục Google Drive riêng của kênh ('' = bỏ)
    notes: str | None = None        # ghi chú nhiều dòng của kênh


@app.patch("/api/accounts/{account_id}")
def patch_account(account_id: int, body: AccountPatch):
    fields = body.model_dump(exclude_none=True)
    out: dict = {"ok": True}
    if "active" in fields:
        fields["active"] = int(fields["active"])
    if "hashtags" in fields:
        fields["hashtags"] = krillin_jobs.normalize_hashtags(fields["hashtags"])
        if (n := len(find_tags(fields["hashtags"]))) > MAX_HASHTAGS:
            raise HTTPException(400, f"Hashtag kênh tối đa {MAX_HASHTAGS} (đang có {n}) — TikTok không đăng bài quá "
                                     f"{MAX_HASHTAGS} hashtag")
    if "drive_folder" in fields:
        fields["drive_folder"], out["drive"] = _account_folder(fields["drive_folder"])
        out["drive_folder"] = fields["drive_folder"]
    if "notes" in fields:
        fields["notes"] = "\n".join(line.rstrip() for line in fields["notes"].strip().splitlines())
        if len(fields["notes"]) > NOTES_MAX:
            raise HTTPException(400, f"Ghi chú dài quá {NOTES_MAX} ký tự")
    for k in ("daily_limit", "min_gap_min", "jitter_min"):
        if k in fields and fields[k] < 0:
            raise HTTPException(400, f"{k} phải >= 0")
    db.update("accounts", "id", account_id, **fields)
    return out


@app.delete("/api/accounts/{account_id}")
def delete_account(account_id: int):
    """Xoá tài khoản khỏi Gami (lỗi, không còn trên máy…). Chỉ đánh dấu xoá chứ không xoá dòng: bài đã chạy giữ
    nguyên lịch sử và tên tài khoản. Bài chưa chạy (nháp, hẹn giờ, lỗi, huỷ) thành nháp chưa chọn tài khoản để gán kênh
    khác; việc Từ link chưa xong thì tạo bài không tài khoản. Đồng bộ thấy lại tài khoản trên máy thì nó hiện lại."""
    now = db.now()
    with db.connect() as c:
        a = c.execute("SELECT * FROM accounts WHERE id = ? AND deleted_at IS NULL", (account_id,)).fetchone()
        if not a:
            raise HTTPException(404, "Không có tài khoản này")
        if c.execute("SELECT 1 FROM posts WHERE account_id = ? AND status = 'running'", (account_id,)).fetchone():
            raise HTTPException(409, "Tài khoản đang chạy bài — chờ chạy xong rồi xoá")
        if c.execute("SELECT 1 FROM view_jobs WHERE account_id = ? AND status = 'running'", (account_id,)).fetchone():
            raise HTTPException(409, "Đang quét video 0 lượt xem của tài khoản — chờ xong rồi xoá")
        staged = [r[0] for r in c.execute("SELECT id FROM posts WHERE account_id = ? AND stage_file != ''",
                                          (account_id,))]
        moved = c.execute(
            "UPDATE posts SET account_id = NULL, updated_at = ?, "
            "status = CASE status WHEN 'scheduled' THEN 'draft' ELSE status END, "
            "run_at = CASE status WHEN 'scheduled' THEN NULL ELSE run_at END, "
            "scheduled_at = CASE status WHEN 'scheduled' THEN NULL ELSE scheduled_at END "
            f"WHERE account_id = ? AND status IN ({','.join('?' * len(db.EDITABLE))})",
            (now, account_id, *sorted(db.EDITABLE))).rowcount
        jobs = c.execute("UPDATE link_jobs SET account_id = NULL, updated_at = ? WHERE account_id = ? "
                         "AND status NOT IN ('done', 'failed', 'canceled')", (now, account_id)).rowcount
        kept = c.execute("SELECT COUNT(*) FROM posts WHERE account_id = ?", (account_id,)).fetchone()[0]
        c.execute("UPDATE accounts SET deleted_at = ? WHERE id = ?", (now, account_id))
    hub_stage.changed(*staged)      # bài không còn kênh: xoá file trên hub
    log.info("Đã xoá tài khoản #%s %s (%s): %s bài chuyển về nháp, %s bài giữ lịch sử, %s việc Từ link",
             account_id, a["username"], a["platform"], moved, kept, jobs)
    return {"ok": True, "moved": moved, "kept": kept, "jobs": jobs}


def _account_folder(text: str) -> tuple[str, dict | None]:
    """Ô "Thư mục Drive" của tài khoản -> (link thư mục chuẩn, kết quả đọc thử thư mục).
    Chưa đọc được (chưa chia sẻ cho tài khoản dịch vụ…) vẫn lưu, chỉ báo lỗi để người dùng sửa sau."""
    if not text.strip():
        return "", None
    ref = drive.parse_folder(text)
    if not ref:
        raise HTTPException(400, "Không phải link thư mục Google Drive (dạng drive.google.com/drive/folders/…)")
    try:
        name, items = drive.list_folder(ref)
        check = {"name": name, "count": len(items), "error": ""}
    except drive.DriveError as e:
        check = {"name": "", "count": 0, "error": str(e)}
    return drive.folder_link(ref), check


# ---------------- bài đăng ----------------
def _account(account_id: int | None) -> dict | None:
    if account_id is None:
        return None
    a = db.row("SELECT * FROM accounts WHERE id = ?", account_id)
    if not a:
        raise HTTPException(400, "Tài khoản không tồn tại")
    if a["deleted_at"]:
        raise HTTPException(400, f"Tài khoản {a['username']} đã bị xoá khỏi Gami — chọn tài khoản khác")
    return a


def _check_action(account: dict | None, action: str, ai_label: bool = False, sound: str = "") -> None:
    """Lưu nháp trong app, nhãn AI và chọn nhạc chỉ có ở các app hỗ trợ (TikTok, Lite, Studio…)."""
    sounds.check_app(account, sound)
    if action == "tiktok_draft" and account and account["platform"] not in DRAFT_APPS:
        raise HTTPException(400, f"{APPS[account['platform']].name} không hỗ trợ lưu nháp trong app, hãy chọn Đăng")
    if ai_label and account and account["platform"] not in AI_LABEL_APPS:
        raise HTTPException(400, f"Chưa hỗ trợ bật nhãn AI trên {APPS[account['platform']].name} — tắt nhãn AI "
                                 "của bài để đăng")


def _check_tags(account: dict | None, caption: str) -> None:
    """TikTok không đăng caption quá MAX_HASHTAGS hashtag: bài như vậy không được vào hàng chờ (worker cũng chặn).
    Nháp thì vẫn lưu được."""
    if account and account["platform"] in TIKTOK_APPS and (why := tags_over(caption)):
        raise HTTPException(400, f"{why}. Bớt hashtag trước khi đăng hoặc hẹn giờ.")


def _schedule_fields(account: dict, scheduled_at: str | None) -> dict:
    """scheduled_at=None -> đăng ngay (bỏ qua giới hạn); có giờ -> cộng độ lệch ngẫu nhiên."""
    if scheduled_at is None:
        return dict(status="scheduled", scheduled_at=None, run_at=db.now(), jitter_min=0,
                    attempts=0, last_error="")
    at = datetime.fromisoformat(scheduled_at)
    jitter = round(random.uniform(-account["jitter_min"], account["jitter_min"]), 1)
    run_at = max(at + timedelta(minutes=jitter), datetime.now())
    return dict(status="scheduled", scheduled_at=at.isoformat(timespec="minutes"),
                run_at=run_at.isoformat(timespec="seconds"), jitter_min=jitter, attempts=0, last_error="")


@app.get("/api/posts")
def list_posts(status: str | None = None, account_id: int | None = None):
    sql = ("SELECT p.*, a.username, a.platform, a.label account_label, a.device_serial, "
           "ra.device_serial run_serial, ra.platform run_platform FROM posts p "
           "LEFT JOIN accounts a ON a.id = p.account_id LEFT JOIN accounts ra ON ra.id = p.run_account_id WHERE 1 = 1")
    args: list = []
    if status:
        sql += f" AND p.status IN ({','.join('?' * len(status.split(',')))})"
        args += status.split(",")
    if account_id:
        sql += " AND p.account_id = ?"
        args.append(account_id)
    sql += " ORDER BY COALESCE(p.run_at, p.updated_at) DESC, p.id DESC LIMIT 500"
    posts = db.rows(sql, *args)
    for p in posts:
        p["waiting"] = worker.waiting.get(p["id"], "") if p["status"] == "scheduled" else ""
    return posts


@app.post("/api/posts")
async def create_posts(
    files: list[UploadFile] = File(...),
    caption: str = Form(""),
    visibility: str = Form("public"),
    action: str = Form("post"),
    ai_label: bool = Form(False),
    account_id: int | None = Form(None),
    when: str = Form("draft"),                 # draft | now | schedule
    scheduled_at: str | None = Form(None),
    spacing_min: int = Form(0),                # nhiều video: mỗi bài sau cách bài trước N phút
    sound: str = Form(""),                     # '' theo kênh | 'original' | JSON nhạc chọn (gami/app/sounds.py)
):
    sound = sounds.post_value(sound)
    account = _check_new(visibility, action, ai_label, account_id, when, scheduled_at, [caption], sound)
    created = []
    for i, f in enumerate(files):
        ext = Path(f.filename or "").suffix.lower()
        if ext not in VIDEO_EXT:
            raise HTTPException(400, f"{f.filename}: chỉ nhận {', '.join(sorted(VIDEO_EXT))}")
        dest = db.MEDIA_DIR / f"{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:8]}{ext}"
        with dest.open("wb") as out:
            shutil.copyfileobj(f.file, out)
        created.append(_insert_post(dict(video_path=str(dest), video_name=f.filename or dest.name),
                                    account, caption, visibility, action, ai_label, when, scheduled_at,
                                    spacing_min * i, sound))
    hub_stage.changed(*created)     # máy ở hub: đẩy sẵn video lên hub ngay
    return {"created": created}


def _check_new(visibility: str, action: str, ai_label: bool, account_id: int | None, when: str,
               scheduled_at: str | None, captions: list[str] = (), sound: str = "") -> dict | None:
    if visibility not in ("public", "friends", "private"):
        raise HTTPException(400, "visibility không hợp lệ")
    if action not in ("post", "tiktok_draft"):
        raise HTTPException(400, "action không hợp lệ")
    if when not in ("draft", "now", "schedule"):
        raise HTTPException(400, "when không hợp lệ")
    account = _account(account_id)
    _check_action(account, action, ai_label, sound)
    if when != "draft" and account is None:
        raise HTTPException(400, "Cần chọn tài khoản để đăng hoặc lên lịch")
    if when == "schedule" and not scheduled_at:
        raise HTTPException(400, "Cần chọn giờ hẹn")
    if when != "draft":
        for c in captions:
            _check_tags(account, c)
    return account


def _insert_post(video: dict, account: dict | None, caption: str, visibility: str, action: str, ai_label: bool,
                 when: str, scheduled_at: str | None, offset_min: int = 0, sound: str = "") -> int:
    fields = dict(account_id=account["id"] if account else None, **video, caption=caption, visibility=visibility,
                  action=action, ai_label=int(ai_label), status="draft", sound=sound)
    if when == "now":
        fields.update(_schedule_fields(account, None))
    elif when == "schedule":
        at = datetime.fromisoformat(scheduled_at) + timedelta(minutes=offset_min)
        fields.update(_schedule_fields(account, at.isoformat()))
    cols = ", ".join(list(fields) + ["created_at", "updated_at"])
    marks = ", ".join("?" * (len(fields) + 2))
    return db.execute(f"INSERT INTO posts({cols}) VALUES ({marks})", *fields.values(), db.now(), db.now())


class DriveFile(BaseModel):
    id: str
    resource_key: str = ""
    caption: str | None = None      # caption riêng của video này (None = dùng caption chung)
    dir: str = ""                   # thư mục con chứa video (đọc cả thư mục con), ghép vào tên hiển thị của bài


class DrivePosts(BaseModel):
    files: list[DriveFile]
    caption: str = ""
    visibility: str = "public"
    action: str = "post"
    ai_label: bool = False
    account_id: int | None = None
    when: str = "draft"                 # draft | now | schedule
    scheduled_at: str | None = None
    spacing_min: int = 0
    sound: dict | str | None = None     # None/'' theo kênh | 'original' | nhạc chọn


@app.post("/api/posts/drive")
def create_drive_posts(body: DrivePosts):
    """Tạo bài từ video Google Drive: chỉ lưu tham chiếu, video được tải lúc chạy bài (gami/drive.py)."""
    if not body.files:
        raise HTTPException(400, "Chưa chọn video Drive nào")
    sound = sounds.post_value(body.sound)
    account = _check_new(body.visibility, body.action, body.ai_label, body.account_id, body.when, body.scheduled_at,
                         [body.caption if f.caption is None else f.caption for f in body.files], sound)
    metas = []
    for f in body.files:
        if not drive.valid_id(f.id):
            raise HTTPException(400, f"Mã file Drive không hợp lệ: {f.id}")
        try:
            metas.append(drive.cached_meta(drive.DriveRef(f.id, "file", f.resource_key)))
        except drive.DriveError as e:
            raise HTTPException(400, str(e))
    created = []
    for i, (f, meta) in enumerate(zip(body.files, metas)):
        # nhiều thư mục con có file trùng tên (HC-01.mp4): tên bài kèm thư mục con để phân biệt
        where = (f.dir or meta.get("dir") or "").strip()[:200]
        meta = {**meta, "dir": where}
        video = dict(video_path=drive.PREFIX + meta["id"], video_name=f"{where}/{meta['name']}" if where else meta["name"],
                     video_meta=json.dumps(meta, ensure_ascii=False))
        created.append(_insert_post(video, account, body.caption if f.caption is None else f.caption,
                                    body.visibility, body.action, body.ai_label, body.when, body.scheduled_at,
                                    max(0, body.spacing_min) * i, sound))
    hub_stage.changed(*created)
    return {"created": created}


class PostPatch(BaseModel):
    caption: str | None = None
    visibility: str | None = None
    action: str | None = None
    ai_label: bool | None = None
    account_id: int | None = None
    sound: dict | str | None = None     # '' theo kênh | 'original' | nhạc chọn; None = không đổi


def _editable(post_id: int) -> dict:
    p = db.row("SELECT * FROM posts WHERE id = ?", post_id)
    if not p:
        raise HTTPException(404, "Không có bài này")
    if p["status"] not in db.EDITABLE:
        raise HTTPException(409, f"Bài đang ở trạng thái '{p['status']}', không sửa được")
    return p


def _check_patch(p: dict, fields: dict) -> None:
    krillin_jobs.check_post_patch(p, fields)    # bài từ link: đổi kênh thì đổi hashtag kênh
    if fields.get("visibility", p["visibility"]) not in ("public", "friends", "private"):
        raise HTTPException(400, "visibility không hợp lệ")
    if fields.get("action", p["action"]) not in ("post", "tiktok_draft"):
        raise HTTPException(400, "action không hợp lệ")
    account = _account(fields.get("account_id", p["account_id"]))
    # nhãn AI chỉ xét khi bật / đổi kênh: bài sao chép sang kênh chưa hỗ trợ nhãn AI vẫn sửa caption, tắt nhãn được
    ai = bool(fields.get("ai_label", p["ai_label"])) if {"ai_label", "account_id"} & set(fields) else False
    if "sound" in fields:
        fields["sound"] = sounds.post_value(fields["sound"])
    sound = fields.get("sound", p["sound"]) if {"sound", "account_id"} & set(fields) else ""
    _check_action(account, fields.get("action", p["action"]), ai, sound)
    if p["status"] == "scheduled":
        _check_tags(account, fields.get("caption", p["caption"]))


def _apply_patch(p: dict, fields: dict) -> None:
    if "ai_label" in fields:
        fields["ai_label"] = int(fields["ai_label"])
    if fields:
        db.update_post(p["id"], **fields)
    # Đổi tài khoản của bài đã lên lịch -> tính lại độ lệch theo tài khoản mới.
    if p["status"] == "scheduled" and "account_id" in fields and p["scheduled_at"]:
        db.update_post(p["id"], **_schedule_fields(_account(fields["account_id"]), p["scheduled_at"]))


@app.patch("/api/posts/{post_id}")
def patch_post(post_id: int, body: PostPatch):
    p = _editable(post_id)
    fields = body.model_dump(exclude_none=True)
    _check_patch(p, fields)
    _apply_patch(p, fields)
    hub_stage.changed(post_id)      # đổi kênh (máy khác / hub khác): đẩy lại
    return {"ok": True}


class BulkPatch(BaseModel):
    ids: list[int]
    visibility: str | None = None
    action: str | None = None
    ai_label: bool | None = None
    account_id: int | None = None
    sound: dict | str | None = None     # '' theo kênh | 'original' | nhạc chọn; None = không đổi
    when: str = "keep"                  # keep | now | schedule
    scheduled_at: str | None = None     # when=schedule: giờ của bài đầu tiên
    spacing_min: int = 0                # bài sau cách bài trước N phút


@app.post("/api/posts/bulk")
def bulk_patch_posts(body: BulkPatch):
    """Sửa nhanh nhiều bài một lần. Bài nào không hợp lệ thì giữ nguyên và báo lỗi, các bài khác vẫn được sửa."""
    if not body.ids:
        raise HTTPException(400, "Chưa chọn bài nào")
    if body.when not in ("keep", "now", "schedule"):
        raise HTTPException(400, "when không hợp lệ")
    at = None
    if body.when == "schedule":
        try:
            at = datetime.fromisoformat(body.scheduled_at or "")
        except ValueError:
            raise HTTPException(400, "Cần chọn giờ hẹn") from None
    if body.account_id is not None:
        _account(body.account_id)
    base = body.model_dump(include={"visibility", "action", "ai_label", "account_id", "sound"}, exclude_none=True)
    if "sound" in base:
        base["sound"] = sounds.post_value(base["sound"])     # sai thì báo một lần, không báo từng bài
    updated, errors = [], []
    for post_id in dict.fromkeys(body.ids):
        try:
            p = _editable(post_id)
            fields = dict(base)
            _check_patch(p, fields)
            account = _account(fields.get("account_id", p["account_id"]))
            if body.when != "keep" and account is None:
                raise HTTPException(400, "Bài chưa chọn tài khoản")
            if body.when != "keep":
                _check_tags(account, fields.get("caption", p["caption"]))
                _check_action(account, fields.get("action", p["action"]), bool(fields.get("ai_label", p["ai_label"])),
                              fields.get("sound", p["sound"]))
            _apply_patch(p, fields)
            if body.when == "now":
                db.update_post(post_id, **_schedule_fields(account, None))
            elif at is not None:
                slot = at + timedelta(minutes=max(0, body.spacing_min) * len(updated))
                db.update_post(post_id, **_schedule_fields(account, slot.isoformat()))
            updated.append(post_id)
        except HTTPException as e:
            errors.append({"id": post_id, "error": e.detail})
    hub_stage.changed(*updated)
    return {"updated": updated, "errors": errors}


class ScheduleBody(BaseModel):
    scheduled_at: str | None = None    # None = đăng ngay


@app.post("/api/posts/{post_id}/schedule")
def schedule_post(post_id: int, body: ScheduleBody):
    p = _editable(post_id)
    account = _account(p["account_id"])
    if account is None:
        raise HTTPException(400, "Bài chưa chọn tài khoản")
    _check_tags(account, p["caption"])
    _check_action(account, p["action"], bool(p["ai_label"]), p["sound"])
    db.update_post(post_id, **_schedule_fields(account, body.scheduled_at))
    hub_stage.changed(post_id)      # chưa có trên hub (vd. lần trước lỗi): đẩy lại
    return {"ok": True}


@app.post("/api/posts/{post_id}/unschedule")
def unschedule_post(post_id: int):
    """Đưa bài về nháp: bỏ lịch, hoặc khôi phục bài đã huỷ / bị lỗi."""
    p = _editable(post_id)
    if p["status"] == "draft":
        raise HTTPException(409, "Bài đã là nháp")
    db.update_post(post_id, status="draft", run_at=None, scheduled_at=None)
    hub_stage.changed(post_id)
    return {"ok": True}


@app.post("/api/posts/{post_id}/cancel")
def cancel_post(post_id: int):
    _editable(post_id)
    db.update_post(post_id, status="canceled", run_at=None)
    hub_stage.changed(post_id)      # xoá file trên hub
    return {"ok": True}


@app.post("/api/posts/{post_id}/duplicate")
def duplicate_post(post_id: int):
    p = db.row("SELECT * FROM posts WHERE id = ?", post_id)
    if not p:
        raise HTTPException(404, "Không có bài này")
    # bài của tài khoản đã xoá: bản sao là nháp chưa chọn tài khoản
    live = p["account_id"] and db.row("SELECT 1 FROM accounts WHERE id = ? AND deleted_at IS NULL", p["account_id"])
    pid = db.execute(
        "INSERT INTO posts(account_id, video_path, video_name, video_meta, caption, visibility, action, ai_label, "
        "sound, source, link_job_id, status, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?)",
        p["account_id"] if live else None, p["video_path"], p["video_name"], p["video_meta"], p["caption"],
        p["visibility"], p["action"], p["ai_label"], p["sound"], p["source"], p["link_job_id"], db.now(), db.now())
    hub_stage.changed(pid)
    return {"id": pid}


@app.post("/api/posts/{post_id}/resolve")
def resolve_post(post_id: int, body: dict):
    """Người dùng đã kiểm tra tay bài 'unverified': ok=true -> verified, ok=false -> failed."""
    p = db.row("SELECT * FROM posts WHERE id = ?", post_id)
    if not p or p["status"] != "unverified":
        raise HTTPException(409, "Chỉ dùng cho bài 'unverified'")
    ok = bool(body.get("ok"))
    web_check.cancel_pending(post_id)
    db.update_post(post_id, status="verified" if ok else "failed",
                   result_detail=f"Kiểm tra tay: {'bài đã lên' if ok else 'bài không lên'}"
                                 + (f" (ghi nhận lúc chạy: {p['result_detail']})" if p["result_detail"] else ""))
    return {"ok": True}


@app.delete("/api/posts/{post_id}")
def delete_post(post_id: int):
    p = db.row("SELECT * FROM posts WHERE id = ?", post_id)
    if not p:
        raise HTTPException(404, "Không có bài này")
    if p["status"] == "running":
        raise HTTPException(409, "Bài đang chạy")
    db.execute("DELETE FROM posts WHERE id = ?", post_id)
    hub_stage.forget(p)
    # Chỉ xoá file video khi không còn bài nào dùng (bài nhân bản dùng chung file).
    if not db.row("SELECT 1 FROM posts WHERE video_path = ?", p["video_path"]):
        path = Path(p["video_path"])
        if path.parent.resolve() == db.MEDIA_DIR.resolve():
            path.unlink(missing_ok=True)
    return {"ok": True}
