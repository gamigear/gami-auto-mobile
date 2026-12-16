"""Bộ chạy lịch: mỗi vài giây tìm bài đến hạn và chạy trên đúng thiết bị.

- Mỗi thiết bị chạy tối đa 1 việc cùng lúc (khoá theo serial); các thiết bị khác chạy song song.
- Bài hẹn giờ tuân theo giới hạn của tài khoản (số bài/ngày, giãn cách tối thiểu).
  Bài "Đăng ngay" bỏ qua giới hạn — đó là lệnh trực tiếp của người dùng.
- Lỗi TRƯỚC khi bấm Đăng: thử lại sau 10 phút, tối đa 3 lần.
  Lỗi SAU khi bấm Đăng: chuyển "unverified", không tự thử lại để tránh đăng trùng.
- Bài "unverified": Claude kiểm tra trên trang hồ sơ web trong báo cáo cuối ngày (gami/app/day_report.py).
- Kênh đăng bằng Chrome trên Mac (thiết bị "web", gami/web_post.py) không cần máy; mỗi lúc một bài web.
- Một tài khoản TikTok đăng nhập ở nhiều máy / nhiều app là nhiều dòng tài khoản cùng "kênh" (channel_key). Máy của
  tài khoản trong bài chưa kết nối thì bài chạy trên máy khác đang kết nối có cùng kênh (pick_account), nếu app ở đó
  đăng ra y như vậy (fits_app). Mỗi kênh mỗi lúc một bài; giới hạn bài/ngày, giãn cách tính chung cả kênh.
- Bài xong (thành công hay lỗi, mọi app, Android lẫn iPhone) thì đưa máy về màn hình chính (Worker.go_home), trừ khi máy
  còn bài đến lượt chạy ngay (next_on_device): bài đó mở app ngay sau, về Home chỉ tốn thời gian.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import threading
import time
from datetime import datetime, timedelta

from .. import hashtags, hub
from ..posters import (AI_LABEL_APPS, APPS, IOS_APPS, SOUND_APPS, TIKTOK_APPS, PostJob, StepError, fit_caption,
                       ios_devices, make_poster)
from . import db, hub_stage, proxies, sounds, web_accounts

log = logging.getLogger("gami.worker")

TICK_SEC = 10
MAX_ATTEMPTS = 3
RETRY_AFTER_MIN = 10
DONE_POSTED = ("verified", "posted", "unverified")
IOS_LOCK = "iphone"     # khoá chung cho mọi iPhone, xem Worker.lock_key
NEXT_WITHIN_SEC = 60    # bài kế trên cùng máy đến hạn trong khoảng này thì không về màn hình chính (Worker.go_home)


class DeviceBusy(RuntimeError):
    pass


def is_ios_serial(serial: str) -> bool:
    """UDID iPhone: 40 ký tự hex (đời cũ) hoặc 00008xxx-xxxxxxxxxxxxxxxx (A12 trở đi). Serial Android không có dạng này."""
    return bool(re.fullmatch(r"[0-9a-fA-F]{40}|[0-9A-F]{8}-[0-9A-F]{16}", serial))


def adb_devices() -> dict[str, dict]:
    out = subprocess.run(["adb", "devices", "-l"], capture_output=True, text=True).stdout
    found = {}
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2:
            info = dict(p.split(":", 1) for p in parts[2:] if ":" in p)
            found[parts[0]] = {"state": parts[1], "model": info.get("model", "").replace("_", "-"), "hub": ""}
    return found


def channel_key(platform: str, username: str) -> str | None:
    """Kênh của một dòng tài khoản: cùng tài khoản TikTok đăng nhập ở nhiều máy / nhiều app (TikTok, Lite, Studio,
    Island, iPhone) là nhiều dòng trong Gami nhưng một kênh. None = không gom (Facebook, YouTube, kênh web)."""
    if platform not in TIKTOK_APPS:
        return None
    name = (username or "").strip().lstrip("@").casefold()
    return f"tiktok:{name}" if name else None


def app_name(platform: str) -> str:
    spec = APPS.get(platform)
    return spec.name if spec else platform


def cuts_caption(p: dict, platform: str) -> bool:
    """App `platform` đăng caption của bài p ngắn hơn app của bài (ô mô tả giới hạn ký tự, như TikTok Lite 150)."""
    caption = p.get("caption") or ""
    return fit_caption(caption, platform) != fit_caption(caption, p["platform"])


def fits_app(p: dict, platform: str) -> str | None:
    """Bài p chạy được bằng app `platform` (của tài khoản cùng kênh trên máy khác) không.
    None = được; không thì lý do (app đó không bật được nhãn AI / không chọn được nhạc). Caption dài quá ô mô tả của
    app đó (TikTok Lite) vẫn chạy: poster tự cắt cho vừa (TikTokPoster.fit_caption) và ghi chú vào kết quả —
    pick_account chỉ xếp app phải cắt caption sau app giữ nguyên caption."""
    own = p["platform"]
    if platform == own:
        return None
    name = app_name(platform)
    if p.get("ai_label") and platform not in AI_LABEL_APPS:
        return f"{name} chưa bật được nhãn AI"
    try:
        sound, _ = sounds.resolve(p)
    except Exception:       # noqa: BLE001 — nhạc của bài lỗi thì chạy ở đâu cũng lỗi như nhau
        sound = None
    if sound and platform not in SOUND_APPS:
        return f"{name} chưa chọn được nhạc"
    return None


def proxy_account(account_id: int, run_account_id: int | None) -> int:
    """Tài khoản quyết định proxy của bài: bài chạy trên máy khác có cùng kênh (run_account_id) thì dùng proxy riêng của
    tài khoản trên máy đó nếu có, không thì proxy của tài khoản gốc — một kênh nên ra mạng bằng cùng một IP."""
    if run_account_id and (db.row("SELECT proxy_id FROM accounts WHERE id = ?", run_account_id) or {}).get("proxy_id"):
        return run_account_id
    if run_account_id and not (db.row("SELECT proxy_id FROM accounts WHERE id = ?", account_id) or {}).get("proxy_id"):
        return run_account_id
    return account_id


def needs_account_check(serial: str, platform: str, username: str) -> bool:
    """Trước khi đăng có phải mở hồ sơ đọc / chuyển tài khoản không. Không cần khi app này trên máy này chỉ đăng nhập
    đúng một tài khoản và là tài khoản của bài (theo lần đồng bộ gần nhất: on_device). Có 2+ tài khoản, hoặc dữ liệu
    không khớp (chưa đồng bộ, tài khoản khác) thì vẫn kiểm tra như cũ.
    Đăng nhập thêm tài khoản trên máy thì phải đồng bộ lại, không thì Gami vẫn tưởng app chỉ có một tài khoản."""
    rows = db.rows("SELECT username FROM accounts WHERE device_serial = ? AND platform = ? AND on_device = 1 "
                   "AND deleted_at IS NULL", serial, platform)
    names = {(r["username"] or "").strip().lstrip("@").casefold() for r in rows}
    return names != {(username or "").strip().lstrip("@").casefold()}


def device_label(serial: str) -> str:
    d = db.row("SELECT name, model FROM devices WHERE serial = ?", serial) or {}
    return d.get("name") or d.get("model") or serial


def all_devices() -> dict[str, dict]:
    """Máy Android (adb) + iPhone (usbmux), cắm thẳng vào Mac hoặc ở hub (`hub` = tên hub, "" = Mac).
    Khoá là serial/UDID."""
    return {**hub.android_devices(), **adb_devices(), **ios_devices()}


class _Progress(logging.Handler):
    """Bắt log của poster trong luồng `post-<id>` -> bước đang làm của bài đó (hiện trên giao diện)."""

    def __init__(self, worker: "Worker"):
        super().__init__(logging.INFO)
        self.worker = worker

    def emit(self, record: logging.LogRecord) -> None:
        name = threading.current_thread().name
        if name.startswith("post-"):
            pid = int(name[5:])
            if pid in self.worker.progress:
                self.worker.progress[pid]["step"] = record.getMessage()
                self.worker.progress[pid]["at"] = db.now()


class Worker:
    def __init__(self):
        self.locks: dict[str, threading.Lock] = {}
        self.busy: dict[str, str] = {}          # serial -> mô tả việc đang chạy
        self.waiting: dict[int, str] = {}       # post_id -> lý do đang chờ
        self.progress: dict[int, dict] = {}     # post_id -> {step, at, started}
        self.channels: dict[str, int] = {}      # kênh TikTok (channel_key) -> bài đang chạy: mỗi kênh mỗi lúc một bài
        # GAMI_NO_WORKER=1: không chạy bài nào (thử giao diện với dữ liệu mẫu, không đụng tới máy).
        self.enabled = os.environ.get("GAMI_NO_WORKER") != "1"
        for name in ("gami.tiktok", "gami.proxy", "gami.drive", "gami.watermark", "gami.web_post"):
            logging.getLogger(name).addHandler(_Progress(self))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---------- vòng đời ----------
    def start(self) -> None:
        # Bài đang "running" khi app tắt: không biết đã bấm Đăng chưa -> để người xem tay.
        for p in db.rows("SELECT id FROM posts WHERE status = 'running'"):
            db.update_post(p["id"], status="unverified",
                           result_detail="App khởi động lại khi bài đang chạy — kiểm tra tay trong app")
        if not self.enabled:
            log.warning("GAMI_NO_WORKER=1: bộ chạy lịch tắt, không bài nào được chạy")
            return
        self._thread = threading.Thread(target=self._loop, name="scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                log.exception("Lỗi vòng lịch")
            self._stop.wait(TICK_SEC)

    # ---------- khoá thiết bị ----------
    @staticmethod
    def lock_key(serial: str) -> str:
        # Mọi iPhone dùng chung cổng WDA 8100 / AutoTouch 18080 trên Mac (chuyển tới iPhone nào thì điều khiển iPhone
        # đó) → mỗi lúc chỉ một iPhone được chạy, dù cắm ở Mac hay ở hub; chạy song song thì lệnh bấm sang nhầm máy.
        return IOS_LOCK if is_ios_serial(serial) else serial

    def lock(self, serial: str) -> threading.Lock:
        return self.locks.setdefault(self.lock_key(serial), threading.Lock())

    def busy_reason(self, serial: str) -> str:
        if serial in self.busy:
            return self.busy[serial]
        other = next((s for s in self.busy if self.lock_key(s) == self.lock_key(serial)), None)
        return f"iPhone khác đang chạy ({self.busy[other]})" if other else "đang bận"

    def device_op(self, serial: str, label: str, fn):
        """Chạy thao tác ngắn trên máy (đồng bộ tài khoản, chụp màn hình) khi máy rảnh."""
        lk = self.lock(serial)
        if not lk.acquire(blocking=False):
            raise DeviceBusy(self.busy_reason(serial))
        self.busy[serial] = label
        try:
            return fn()
        finally:
            self.busy.pop(serial, None)
            lk.release()

    # ---------- lịch ----------
    def limit_reason(self, post: dict, account_ids: list[int] | None = None) -> str | None:
        """Giới hạn số bài/ngày và giãn cách của tài khoản trong bài, đếm bài của mọi tài khoản trong `account_ids`
        (các dòng cùng kênh TikTok; mặc định chỉ tài khoản của bài)."""
        if post["scheduled_at"] is None:      # Đăng ngay
            return None
        if post["action"] != "post":
            return None
        ids = sorted(set(account_ids or []) | {post["account_id"]})
        in_ids = f"account_id IN ({','.join('?' * len(ids))})"
        today = datetime.now().date().isoformat()
        n_today = db.row(
            f"SELECT COUNT(*) n FROM posts WHERE {in_ids} AND action = 'post' "
            f"AND status IN {DONE_POSTED} AND substr(finished_at, 1, 10) = ?",
            *ids, today)["n"]
        if n_today >= post["daily_limit"]:
            return f"đủ {post['daily_limit']} bài hôm nay, chờ sang ngày"
        last = db.row(
            f"SELECT MAX(finished_at) t FROM posts WHERE {in_ids} AND action = 'post' "
            f"AND status IN {DONE_POSTED}", *ids)["t"]
        if last:
            free_at = datetime.fromisoformat(last) + timedelta(minutes=post["min_gap_min"])
            if free_at > datetime.now():
                return f"giãn cách {post['min_gap_min']} phút, chạy được từ {free_at:%H:%M}"
        return None

    def next_on_device(self, serial: str, done_id: int) -> int | None:
        """Bài kế tiếp sẽ chạy ngay trên máy `serial` sau bài `done_id` (id), không thì None: bài đang hẹn của tài khoản
        trên máy này, đến hạn trong NEXT_WITHIN_SEC giây, tài khoản đang bật, không bị giới hạn bài/ngày hay giãn cách
        chặn (limit_reason, đã tính bài vừa xong). Bài vừa lỗi hẹn thử lại sau RETRY_AFTER_MIN phút không tính."""
        soon = (datetime.now() + timedelta(seconds=NEXT_WITHIN_SEC)).isoformat(timespec="seconds")
        due = db.rows(
            "SELECT p.*, a.username, a.platform, a.daily_limit, a.min_gap_min FROM posts p "
            "JOIN accounts a ON a.id = p.account_id WHERE p.status = 'scheduled' AND p.run_at <= ? AND p.id != ? "
            "AND a.device_serial = ? AND a.active = 1 AND a.deleted_at IS NULL ORDER BY p.run_at",
            soon, done_id, serial)
        if not due:
            return None
        groups: dict[str, list[int]] = {}
        for a in db.rows("SELECT id, platform, username FROM accounts"):
            if key := channel_key(a["platform"], a["username"]):
                groups.setdefault(key, []).append(a["id"])
        for p in due:
            if p["platform"] in TIKTOK_APPS and hashtags.over_limit(p["caption"]):
                continue        # tick báo lỗi ngay, không mở máy
            if not self.limit_reason(p, groups.get(channel_key(p["platform"], p["username"]) or "", [])):
                return p["id"]
        return None

    def go_home(self, p: dict, serial: str, poster) -> None:
        """Sau lượt đăng (thành công hay lỗi): đưa máy về màn hình chính để app không đứng ở trước cả ngày — trừ khi
        máy còn bài chạy ngay sau (next_on_device). Gọi khi còn giữ khoá máy. Lỗi ở đây chỉ ghi log, không đổi kết
        quả bài. Kênh Chrome trên Mac (WEB_SERIAL) và lượt chưa tạo được poster thì bỏ qua."""
        if poster is None or serial == db.WEB_SERIAL or not callable(getattr(poster, "go_home", None)):
            return
        try:
            if (nxt := self.next_on_device(serial, p["id"])) is not None:
                log.info("Bài #%s xong, máy %s còn bài #%s chạy ngay: không về màn hình chính", p["id"], serial, nxt)
                return
            poster.go_home()
            log.info("Bài #%s xong: đã đưa máy %s về màn hình chính", p["id"], serial)
        except Exception as e:      # noqa: BLE001
            log.warning("Bài #%s: không đưa được máy %s về màn hình chính: %s", p["id"], serial, e)

    def busy_now(self, serial: str, started: set[str]) -> bool:
        return self.lock_key(serial) in started or self.lock(serial).locked()

    def pick_account(self, p: dict, devices: dict[str, dict], group: list[dict],
                     started: set[str]) -> tuple[dict | None, str]:
        """Tài khoản (dòng accounts) chạy bài p -> (dòng, "") hoặc (None, lý do chờ).
        Máy của tài khoản trong bài đang kết nối thì luôn dùng nó (bận thì chờ như cũ). Máy đó chưa kết nối thì lấy
        tài khoản cùng kênh (`group`) trên máy khác đang kết nối: đang bật, còn thấy trên máy ở lần đồng bộ gần nhất,
        app ở đó chạy được bài (fits_app); ưu tiên máy rảnh, rồi app giữ nguyên caption (TikTok Lite tự cắt caption
        cho vừa ô mô tả), rồi cùng app."""
        own = {"id": p["account_id"], "device_serial": p["device_serial"], "platform": p["platform"]}
        if own["device_serial"] == db.WEB_SERIAL or devices.get(own["device_serial"], {}).get("state") == "device":
            return own, ""
        others = [a for a in group
                  if a["id"] != own["id"] and a["active"] and a["on_device"] and not a["deleted_at"]
                  and a["device_serial"] not in (own["device_serial"], db.WEB_SERIAL)
                  and devices.get(a["device_serial"], {}).get("state") == "device"]
        ok, why = [], []
        for a in others:
            if r := fits_app(p, a["platform"]):
                why.append(r)
            else:
                ok.append(a)
        if not ok:
            return None, "thiết bị chưa kết nối" + (
                f" (máy khác có kênh này nhưng {'; '.join(dict.fromkeys(why))})" if why else "")
        ok.sort(key=lambda a: (self.busy_now(a["device_serial"], started), cuts_caption(p, a["platform"]),
                               a["platform"] != own["platform"], a["id"]))
        return ok[0], ""

    def tick(self) -> None:
        due = db.rows(
            "SELECT p.*, a.username, a.platform, a.device_serial, a.daily_limit, a.min_gap_min, a.active, "
            "a.sound_default FROM posts p JOIN accounts a ON a.id = p.account_id "
            "WHERE p.status = 'scheduled' AND p.run_at <= ? ORDER BY p.run_at", db.now())
        if not due:
            self.waiting.clear()
            return
        devices = all_devices()
        groups: dict[str, list[dict]] = {}
        for a in db.rows("SELECT id, device_serial, platform, username, active, on_device, deleted_at FROM accounts"):
            if key := channel_key(a["platform"], a["username"]):
                groups.setdefault(key, []).append(a)
        waiting = {}
        started: set[str] = set()
        for p in due:
            if p["platform"] in TIKTOK_APPS and (why := hashtags.over_limit(p["caption"])):
                # TikTok sẽ từ chối bài: báo lỗi ngay, không mở máy, không tính lượt chạy
                db.update_post(p["id"], status="failed", finished_at=db.now(),
                               last_error=f"{why}. Bớt hashtag rồi hẹn lại.")
                log.error("Bài #%s không chạy: %s", p["id"], why)
                hub_stage.changed(p["id"])      # xoá bản đẩy sẵn trên hub (sửa caption + hẹn lại thì đẩy lại)
                continue
            if not p["active"]:
                waiting[p["id"]] = "tài khoản đang tắt"
                continue
            channel = channel_key(p["platform"], p["username"])
            group = groups.get(channel, []) if channel else []
            account, why = self.pick_account(p, devices, group, started)
            if account is None:
                waiting[p["id"]] = why
                continue
            serial = account["device_serial"]
            other = account["id"] != p["account_id"]
            key = self.lock_key(serial)
            if key in started or self.lock(serial).locked():
                busy = ("thiết bị đang bận" if key == serial or serial in self.busy else "chờ iPhone khác chạy xong")
                waiting[p["id"]] = (f"máy của kênh chưa kết nối, máy {device_label(serial)} có cùng kênh "
                                    f"{busy.removeprefix('thiết bị ')}" if other else busy)
                continue
            if channel and (pid := self.channels.get(channel)) is not None:
                waiting[p["id"]] = f"kênh đang chạy bài #{pid}"
                continue
            reason = self.limit_reason(p, [a["id"] for a in group])
            if reason:
                waiting[p["id"]] = reason
                continue
            started.add(key)
            # p.* mang run_account_id của lần chạy trước: luôn đặt lại theo máy chạy lần này
            run = ({**p, "device_serial": serial, "platform": account["platform"], "run_account_id": account["id"],
                    "own_serial": p["device_serial"]} if other else {**p, "run_account_id": None})
            if channel:
                self.channels[channel] = p["id"]
            threading.Thread(target=self._run, args=(run, channel), name=f"post-{p['id']}", daemon=True).start()
        self.waiting = waiting

    def _run(self, p: dict, channel: str | None) -> None:
        try:
            self.run_post(p)
        finally:
            if channel and self.channels.get(channel) == p["id"]:
                del self.channels[channel]

    # ---------- chạy 1 bài ----------
    def run_post(self, p: dict) -> None:
        serial = p["device_serial"]
        lk = self.lock(serial)
        if not lk.acquire(blocking=False):
            return
        self.busy[serial] = f"bài #{p['id']} {APPS[p['platform']].name} · {p['username']}"
        self.progress[p["id"]] = {"step": "Bắt đầu", "at": db.now(), "started": db.now(), "serial": serial}
        attempts = p["attempts"] + 1
        other = p.get("run_account_id") if p.get("own_serial") else None     # chỉ tick (pick_account) đặt máy khác
        where = ""      # bài chạy trên máy khác có cùng kênh: ghi vào kết quả
        if other:
            where = (f"Chạy trên {device_label(serial)} ({app_name(p['platform'])}) vì máy của kênh "
                     f"({device_label(p['own_serial'])}) chưa kết nối"
                     + (" — nháp nằm trên máy đó" if p["action"] != "post" else ""))
        db.update_post(p["id"], status="running", started_at=db.now(), attempts=attempts, last_error="",
                       run_account_id=other)
        log.info("Chạy bài #%s trên %s %s/%s (lần %d)%s", p["id"], serial, p["platform"], p["username"], attempts,
                 f" — {where}" if where else "")
        poster = None
        try:
            sound, sound_note = sounds.resolve(p)       # nhạc riêng của bài / mặc định kênh; None = giữ âm gốc
            if serial == db.WEB_SERIAL:
                poster = web_accounts.poster_for(p)     # Chrome của kênh, proxy riêng của kênh (gami/web_post.py)
            else:
                if p["platform"] not in IOS_APPS:
                    acc_id = proxy_account(p["account_id"], other)
                    if why := proxies.blocks_app(serial, APPS[p["platform"]], acc_id):
                        raise StepError(why)
                    # proxy của tài khoản / của máy: không đi qua được proxy đó thì không đăng
                    proxies.ensure(serial, account_id=acc_id)
                poster = make_poster(serial, p["platform"])
            # Máy ở hub mà video đã đẩy sẵn lên hub: hub chép thẳng vào máy. Không thì như cũ — video Google Drive:
            # hub tải + đẩy vào máy, hoặc Mac tải về thư mục tạm; bài "Từ link" của tài khoản bật watermark: đăng
            # bản có logo (file tạm, xoá khi xong).
            with hub_stage.video_for(p, serial, ios=p["platform"] in IOS_APPS) as (video, on_device):
                job = PostJob(
                    video=video, caption=p["caption"], visibility=p["visibility"],
                    mode="post" if p["action"] == "post" else "draft", account=p["username"],
                    check_account=needs_account_check(serial, p["platform"], p["username"]),
                    ai_label=bool(p["ai_label"]), device_video=on_device, sound=sound,
                )
                result = poster.run(job)
            if sound:       # ghi chú của bước chọn nhạc (vd không thấy nhạc nên giữ âm gốc)
                sound_note = " · ".join(x for x in (sound_note, getattr(poster, "sound_note", "")) if x)
            detail = " · ".join(x for x in (where, sound_note, result.detail) if x)
            db.update_post(p["id"], status=result.status, finished_at=db.now(),
                           result_detail=detail, screenshot=str(result.screenshot),
                           **({"video_url": url} if (url := getattr(result, "url", "")) else {}))
            log.info("Bài #%s: %s %s", p["id"], result.status, result.detail)
        except Exception as e:
            shot = ""
            if poster is not None:
                try:
                    # poster đã chụp màn lỗi trước khi thoát màn soạn bài dở (e.screenshot) thì dùng ảnh đó
                    shot = str(getattr(e, "screenshot", None) or poster.snapshot("error"))
                except Exception:
                    pass
            err = f"{type(e).__name__}: {e}"
            log.error("Bài #%s lỗi: %s", p["id"], err)
            if poster is not None and poster.pressed_publish:
                db.update_post(p["id"], status="unverified", finished_at=db.now(), last_error=err, screenshot=shot,
                               result_detail=" · ".join(x for x in (where, "Lỗi sau khi đã bấm Đăng — kiểm tra tay") if x))
            elif attempts < MAX_ATTEMPTS and getattr(e, "retry", True):     # lỗi chọn nhạc: thử lại cũng vậy
                retry = (datetime.now() + timedelta(minutes=RETRY_AFTER_MIN)).isoformat(timespec="seconds")
                db.update_post(p["id"], status="scheduled", run_at=retry, last_error=err, screenshot=shot)
            else:
                db.update_post(p["id"], status="failed", finished_at=db.now(), last_error=err, screenshot=shot)
        finally:
            self.go_home(p, serial, poster)     # còn giữ khoá máy: bài kế không chen vào giữa
            self.progress.pop(p["id"], None)
            self.busy.pop(serial, None)
            lk.release()
            hub_stage.after_run(p["id"])        # bài xong thì xoá bản trên hub; hub rảnh thì đẩy tiếp bài đang đợi


worker = Worker()
