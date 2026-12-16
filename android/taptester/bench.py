#!/usr/bin/env python3
"""Chạy thử hiệu ứng TikTok "Thử thách thơm lâu gấp bội" (Hygiene) nhiều lần với Tap Tester và so sánh điểm.

Mỗi lần chạy: đặt điểm tap + cấu hình qua adb broadcast, bấm quay 15s, Tap Tester tap trong 15s,
đồng thời screenrecord màn hình máy để đọc điểm bằng OCR (macOS Vision, tools/ocr). Quay xong thì
huỷ clip (không lưu, không đăng) và quay lại camera.

Yêu cầu: TikTok đang ở camera với hiệu ứng đã chọn, dịch vụ Tap Tester đang bật, không chạy Gami.

    python3 bench.py <tên-loạt>          # chạy loạt cấu hình trong PLANS
"""
import csv
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

SERIAL = os.environ.get("TAPTESTER_SERIAL", "")       # serial trong `adb devices`
DISPLAY = os.environ.get("TAPTESTER_DISPLAY", "")     # mã màn hình: adb shell dumpsys SurfaceFlinger --display-id
OCR = Path(__file__).resolve().parents[2] / "tools" / "ocr"
OUT = Path("/tmp/taptester/bench")

# Toạ độ thật trên màn trong của Fold 3 (1768x2208), camera TikTok với hiệu ứng.
REC_BTN = (884, 1856)
DUR_BTN = {"15s": (997, 1696), "60s": (881, 1696)}
BACK_BTN = (61, 171)
DONE_BTN = (1425, 1870)  # nút ✓ khi đã quay một đoạn
DEL_SEG_BTN = (1315, 1870)
LEFT_BAG = (685, 1354)
RIGHT_BAG = (1077, 1354)

# Video phân tích ghi ở nửa độ phân giải; vùng cắt để OCR (toạ độ khung 884x1104).
REC_SIZE = "884x1104"
CROP = (120, 150, 600, 700)  # x, y, w, h


def sh(cmd, check=True):
    return subprocess.run(cmd, shell=isinstance(cmd, str), capture_output=True, text=True, check=check).stdout


def adb(*args, check=True):
    return sh(["adb", "-s", SERIAL, *args], check=check)


def ctl(cmd, **extra):
    args = ["am", "broadcast", "-a", "vn.gami.taptester.CONTROL", "--es", "cmd", cmd]
    for k, v in extra.items():
        args += (["--es", k, v] if isinstance(v, str) else ["--ei", k, str(v)])
    out = adb("shell", " ".join(f"'{a}'" if ";" in a else a for a in args))
    m = re.search(r'data="([^"]*)"', out)
    return dict(kv.split("=", 1) for kv in m.group(1).split() if "=" in kv) if m else {}


def tap(xy):
    adb("shell", "input", "tap", str(xy[0]), str(xy[1]))


def screenshot(path):
    with open(path, "wb") as f:
        subprocess.run(["adb", "-s", SERIAL, "exec-out", "screencap", "-p", "-d", DISPLAY], stdout=f, check=True)


def ocr(path):
    rows = []
    for ln in sh([str(OCR), str(path)]).splitlines():
        p = ln.split("\t", 4)
        if len(p) == 5:
            y, x, w, h = (int(float(v)) for v in p[:4])
            rows.append((x, y, w, h, p[4]))
    return rows


def find_text(path, pattern):
    for x, y, w, h, t in ocr(path):
        if re.search(pattern, t, re.I):
            return x + w // 2, y + h // 2
    return None


def thermal_status():
    """Mức nhiệt Android (0 = bình thường, 1 = nhẹ, 2 = vừa, 3 = nặng...). Từ 2 trở lên máy bị bóp hiệu năng."""
    m = re.search(r"Thermal Status: (\d+)", adb("shell", "dumpsys thermalservice"))
    return int(m.group(1)) if m else -1


def lock_rotation():
    """Người dùng muốn máy luôn tắt tự xoay, khoá dọc (toạ độ trong script cũng tính theo màn dọc)."""
    adb("shell", "settings put system accelerometer_rotation 0; settings put system user_rotation 0")


def skin_temp():
    """Nhiệt độ mặt lưng (cảm biến SKIN) mà Android dùng để bóp hiệu năng, °C."""
    m = re.search(r"Current temperatures from HAL:.*?mValue=([\d.]+), mType=3, mName=SKIN", adb("shell", "dumpsys thermalservice"),
                  re.S)
    return float(m.group(1)) if m else -1.0


def wait_cool(max_status=1, timeout=600, max_skin=None):
    """Chờ tới khi thermal status <= max_status (và mặt lưng <= max_skin °C nếu có)."""
    t0 = time.time()
    while True:
        st, sk = thermal_status(), skin_temp()
        if st <= max_status and not (max_skin and sk > max_skin):
            return
        if time.time() - t0 > timeout:
            raise RuntimeError(f"máy vẫn nóng (thermal status {st}, mặt lưng {sk}°C)")
        print(f"máy nóng (thermal status {st}, mặt lưng {sk}°C), chờ 30s", flush=True)
        time.sleep(30)


def bonus_caught(timeline):
    """Huy hiệu '15' cộng +15 một lần: có bước nhảy >= 15 điểm giữa hai lần đọc liền nhau."""
    return any(b[1] - a[1] >= 15 and b[0] - a[0] <= 0.6 for a, b in zip(timeline, timeline[1:]))


def back_to_camera(tag):
    """Từ màn chỉnh sửa sau khi quay: quay lại, xoá đoạn vừa quay, xác nhận huỷ."""
    ctl("hide")  # các điểm tap không che (và không chặn chạm vào) hộp thoại
    tap(BACK_BTN)
    time.sleep(2.5)
    tap(DEL_SEG_BTN)
    time.sleep(1.2)
    shot = OUT / f"{tag}_dlg.png"
    screenshot(shot)
    xy = find_text(shot, r"^H[uủ]y b[oỏ]$")
    if not xy:
        raise RuntimeError(f"không thấy hộp thoại huỷ clip, xem {shot}")
    tap(xy)
    time.sleep(1.5)
    screenshot(shot)
    if not find_text(shot, r"M[oọ]i hi[eệ]u [uứ]ng|Hi[eệ]u [uứ]ng y[eê]u th[ií]ch"):
        raise RuntimeError(f"chưa về camera, xem {shot}")
    shot.unlink()


TIKTOK = "com.ss.android.ugc.trill"
TIKTOK_LAUNCH = f"{TIKTOK}/com.ss.android.ugc.aweme.splash.SplashActivity"
CREATE_BTN = (881, 2033)  # nút "+" ở thanh dưới trang chủ
EFFECT_THUMBS = [(696, 1856), (1072, 1856)]  # chỗ ô hiệu ứng Hygiene hay nằm trong dải hiệu ứng


def effect_on_screen(path):
    return find_text(path, r"TH[OƠ]M L[AÂ]U G[AẤ]P B[OỘ]I") is not None


def open_effect(max_skin=None):
    """Tắt hẳn TikTok, chờ máy nguội, mở lại camera và chọn hiệu ứng Hygiene (đã có trong mục Yêu thích).

    Mở app bằng am start -n, không dùng monkey: monkey bật lại tự xoay màn hình khi thoát."""
    adb("shell", f"am force-stop {TIKTOK}; input keyevent KEYCODE_HOME")
    wait_cool(max_status=0, timeout=1200, max_skin=max_skin)
    adb("shell", f"am start -n {TIKTOK_LAUNCH}")
    time.sleep(7)
    tap(CREATE_BTN)
    time.sleep(4)
    shot = OUT / "open_effect.png"
    for xy in [None] + EFFECT_THUMBS:
        if xy:
            tap(xy)
            time.sleep(3.5)
        screenshot(shot)
        if effect_on_screen(shot):
            shot.unlink()
            return
    raise RuntimeError(f"không chọn được hiệu ứng, xem {shot}")


def save_draft(tag):
    """Từ màn chỉnh sửa: Tiếp -> Nháp. Chỉ bấm khi thấy đúng chữ 'Nháp', không bao giờ bấm 'Đăng'."""
    ctl("hide")
    shot = OUT / f"{tag}_draft.png"
    screenshot(shot)
    xy = find_text(shot, r"^Ti[eế]p$")
    if not xy:
        raise RuntimeError(f"không thấy nút Tiếp, xem {shot}")
    tap(xy)
    xy = None
    for _ in range(3):  # màn đăng bài xoay theo cảm biến (máy bật tự xoay) nên tìm nút theo chữ, không theo vị trí
        time.sleep(3.5)
        screenshot(shot)
        xy = next(((x + w // 2, y + h // 2) for x, y, w, h, t in ocr(shot)
                   if re.fullmatch(r"\W*Nh[aá]p", t.strip())), None)
        if xy:
            break
    if not xy:
        raise RuntimeError(f"không thấy nút Nháp, xem {shot}")
    tap(xy)
    time.sleep(4)
    screenshot(shot)
    if find_text(shot, r"^Ti[eế]p$") or find_text(shot, r"^\W*Nh[aá]p$"):
        raise RuntimeError(f"chưa lưu được nháp, xem {shot}")
    shot.unlink()


def analyse(video, fps=4):
    """Đọc điểm theo thời gian, điểm cuối (màn kết thúc) và vị trí huy hiệu '15' từ video phân tích."""
    fdir = video.with_suffix("")
    sh(f"rm -rf '{fdir}' && mkdir -p '{fdir}'")
    cx, cy, cw, ch = CROP
    sh(["ffmpeg", "-loglevel", "error", "-i", str(video), "-vf", f"fps={fps},crop={cw}:{ch}:{cx}:{cy}",
        str(fdir / "%04d.png")])
    timeline, finals, badges = [], [], []
    for f in sorted(fdir.glob("*.png")):
        t = (int(f.stem) - 0.5) / fps
        for x, y, w, h, txt in ocr(f):
            m = re.fullmatch(r"(\d{1,3})[.,]?", txt)
            if not m or h < 18:
                continue
            mx, my = cx + x + w / 2, cy + y + h / 2
            v = int(m.group(1))
            if 380 <= mx <= 510 and 630 <= my <= 730:
                finals.append((t, v))
            elif h < 30:
                continue
            elif 230 <= mx <= 430 and 240 <= my <= 400 and (not timeline or timeline[-1][1] <= v <= timeline[-1][1] + 30):
                timeline.append((t, v))
            elif v == 15:
                badges.append((round(t, 2), int(mx * 2), int(my * 2)))
    sh(f"rm -rf '{fdir}'")
    final = Counter(v for _, v in finals).most_common(1)[0][0] if finals else None
    return {
        "final": final,
        "max_ingame": max((v for _, v in timeline), default=None),
        "end_t": finals[0][0] if finals else None,
        "start_t": next((t for t, v in timeline if v > 0), None),
        "timeline": timeline,
        "badges": badges,
    }


def read_end_card(t0, start=12.3, end=15.2):
    """Chế độ capture="shot": chụp màn hình từ giây start (lúc game đã xong) để đọc điểm ở màn kết thúc,
    thay cho quay màn hình cả 15s. Trả về điểm đọc được nhiều nhất, None nếu không thấy."""
    finals, shot = [], OUT / "end_card.png"
    time.sleep(max(0.0, t0 + start - time.time()))
    while time.time() < t0 + end and len(finals) < 2:
        screenshot(shot)
        for x, y, w, h, txt in ocr(shot):
            m = re.fullmatch(r"(\d{1,3})[.,]?", txt)
            if m and h >= 36 and 760 <= x + w / 2 <= 1020 and 1260 <= y + h / 2 <= 1460:
                finals.append(int(m.group(1)))
    shot.unlink(missing_ok=True)  # ảnh có hình camera trước, không giữ lại
    return Counter(finals).most_common(1)[0][0] if finals else None


def run(tag, pts, rate=60000, press=1, mode=0, jitter=0, dur="15s", rec_limit=None, keep_min=None, need_bonus=True,
        capture="video"):
    """keep_min: nếu điểm cuối >= keep_min (và bắt được bonus, trừ khi need_bonus=False) thì không huỷ clip
    mà để nguyên ở màn chỉnh sửa.

    capture: "video" quay màn hình để đọc điểm theo thời gian và bonus; "shot" chỉ chụp màn kết thúc (15s),
    bớt tải cho máy lúc đang tap nhưng không biết có bắt được bonus không."""
    shot_mode = capture == "shot"
    assert not shot_mode or dur == "15s"
    OUT.mkdir(parents=True, exist_ok=True)
    lock_rotation()
    wait_cool()
    tap(DUR_BTN[dur])
    time.sleep(0.8)
    ctl("show")
    ctl("config", rate=rate, press=press, mode=mode, jitter=jitter, stopTaps=0,
        stopSec=15 if dur == "15s" else (rec_limit or 15))
    st = ctl("place", pts=";".join(f"{x},{y}" for x, y in pts))
    assert st.get("points") == str(len(pts)), st
    time.sleep(1.0)

    limit = rec_limit or 15
    video_dev = f"/data/local/tmp/{tag}.mp4"
    rec = None if shot_mode else subprocess.Popen(
        ["adb", "-s", SERIAL, "shell", "screenrecord", "--display-id", DISPLAY, "--size", REC_SIZE,
         "--bit-rate", "8M", "--time-limit", str(limit + 4), video_dev],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.0)
    t0 = time.time()
    adb("shell", f"input tap {REC_BTN[0]} {REC_BTN[1]}; am broadcast -a vn.gami.taptester.CONTROL --es cmd start >/dev/null")
    end_card = read_end_card(t0) if shot_mode else None
    time.sleep(max(0.0, t0 + limit + 1.5 - time.time()))
    st = ctl("status")
    if st.get("running") == "1":
        st = ctl("stop")
    if dur != "15s":
        tap(REC_BTN)  # dừng quay thủ công khi chọn 60s, rồi ✓ để sang màn chỉnh sửa
        time.sleep(1.5)
        tap(DONE_BTN)
        time.sleep(2.0)
    if shot_mode:
        res = {"final": end_card, "max_ingame": None, "end_t": None, "start_t": None, "timeline": [], "badges": []}
        bonus = None
    else:
        rec.wait(timeout=30)
        video = OUT / f"{tag}.mp4"
        adb("pull", video_dev, str(video))
        adb("shell", "rm", "-f", video_dev)
        res = analyse(video)
        video.unlink()  # video phân tích có hình camera trước, không giữ lại
        bonus = bonus_caught(res["timeline"])
    keep = bool(keep_min and res["final"] and res["final"] >= keep_min and (bonus or not need_bonus))
    row = {
        "tag": tag, "points": len(pts), "mode": "cung-luc" if mode else "lan-luot", "rate": rate, "press": press,
        "jitter": jitter, "capture": capture,
        "dur": dur, "taps": int(st.get("taps", 0)), "cancelled": int(st.get("cancelled", 0)),
        "elapsed_ms": int(st.get("elapsed", 0)), "final": res["final"], "max_ingame": res["max_ingame"],
        "game_s": round(res["end_t"] - res["start_t"], 2) if res["end_t"] and res["start_t"] else None,
        "badges": len(res["badges"]), "bonus": None if bonus is None else int(bonus), "kept": int(keep),
        "pts": ";".join(f"{x},{y}" for x, y in pts),
    }
    (OUT / f"{tag}.json").write_text(json.dumps({**row, "timeline": res["timeline"], "badge_path": res["badges"]}))
    rebuild_csv()
    print(json.dumps(row, ensure_ascii=False), flush=True)
    if not keep:
        back_to_camera(tag)  # sau khi đã ghi kết quả, để lỗi điều hướng không làm mất số liệu
    return row


FIELDS = ["tag", "points", "mode", "rate", "press", "jitter", "capture", "dur", "taps", "cancelled", "elapsed_ms", "final",
          "max_ingame", "game_s", "badges", "bonus", "kept", "pts"]


def rebuild_csv():
    """results.csv dựng lại từ các file .json của từng lần chạy, theo thứ tự thời gian."""
    runs = sorted((json.loads(p.read_text()) for p in OUT.glob("*.json")), key=lambda d: d["tag"].rsplit("_", 1)[-1])
    with open(OUT / "results.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        for d in runs:
            w.writerow({"jitter": 0, **d})


def grid(x0, y0, x1, y1, cols, rows):
    return [(int(x0 + (x1 - x0) * (c + 0.5) / cols), int(y0 + (y1 - y0) * (r + 0.5) / rows))
            for r in range(rows) for c in range(cols)]


BAGS2 = [LEFT_BAG, RIGHT_BAG]
FOUR = [(640, 1250), (730, 1460), (1030, 1250), (1120, 1460)]  # 2 điểm mỗi túi
BONUS = (1290, 1032)  # chỗ huy hiệu "15" hiện ra ở giây ~9

PLANS = {
    # Tốc độ tap (lượt/phút) với 2 điểm giữa 2 túi.
    "rate": [dict(tag=f"rate{r}", pts=BAGS2, rate=r) for r in (120, 240, 480, 960, 1920, 3840, 60000)],
    # 1 túi so với 2 túi, và phủ kín 2 túi.
    "points": [
        dict(tag="one_left", pts=[LEFT_BAG]),
        dict(tag="one_right", pts=[RIGHT_BAG]),
        dict(tag="bags4", pts=grid(497, 1077, 878, 1630, 1, 2) + grid(892, 1077, 1271, 1630, 1, 2)),
        dict(tag="bags12", pts=grid(497, 1077, 878, 1630, 2, 3) + grid(892, 1077, 1271, 1630, 2, 3)),
        dict(tag="bags20", pts=grid(497, 1077, 878, 1630, 2, 5) + grid(892, 1077, 1271, 1630, 2, 5)),
    ],
    # Quét kỹ quanh mức tốt nhất của loạt "rate".
    "rate2": [dict(tag=f"rate{r}", pts=BAGS2, rate=r) for r in (960, 1080, 1200, 1440, 1680)],
    # Chạm 2 túi trong cùng một cử chỉ (đa chạm); rate = số cử chỉ mỗi phút.
    "sim": [dict(tag=f"sim2_{r}", pts=BAGS2, mode=1, rate=r) for r in (240, 480, 720, 900, 1200)],
    "sim_fast": [dict(tag=f"sim2_{r}", pts=BAGS2, mode=1, rate=r) for r in (1500, 1800, 2400, 3600, 60000)],
    # Nhiều ngón trên mỗi túi trong cùng một cử chỉ.
    "sim_multi": [
        dict(tag="sim4_480", pts=FOUR, mode=1, rate=480),
        dict(tag="sim4_900", pts=FOUR, mode=1, rate=900),
        dict(tag="sim6_480", pts=grid(497, 1077, 878, 1630, 1, 3) + grid(892, 1077, 1271, 1630, 1, 3), mode=1, rate=480),
    ],
    # Cơ chế tính điểm: chạm ngoài túi, 1 túi, gõ lần lượt nhiều ngón, bonus, 4 ngón nhanh hơn, lặp lại.
    "probe": [
        dict(tag="sim2_offbag_480", pts=[(420, 800), (1350, 700)], mode=1, rate=480),
        dict(tag="sim2_leftonly_480", pts=[(640, 1250), (730, 1460)], mode=1, rate=480),
        dict(tag="seq4_960", pts=FOUR, rate=960),
        dict(tag="seq4_1440", pts=FOUR, rate=1440),
        dict(tag="sim2_bonus_480", pts=BAGS2 + [BONUS], mode=1, rate=480),
        dict(tag="sim4_1200", pts=FOUR, mode=1, rate=1200),
        dict(tag="sim4_max", pts=FOUR, mode=1, rate=60000),
        dict(tag="sim4_900", pts=FOUR, mode=1, rate=900),
        dict(tag="sim4_900", pts=FOUR, mode=1, rate=900),
    ],
    # Lặp lại các cấu hình kiểu người và bot 1-2 ngón để xem độ dao động.
    "repeat": [
        dict(tag="thumbs_12ps", pts=BAGS2, rate=720, press=60),
        dict(tag="h4_10ps", pts=FOUR, mode=1, rate=600, press=70, jitter=25),
        dict(tag="rate960", pts=BAGS2, rate=960),
        dict(tag="sim2_1200", pts=BAGS2, mode=1, rate=1200),
        dict(tag="thumbs_12ps", pts=BAGS2, rate=720, press=60),
        dict(tag="h4_10ps", pts=FOUR, mode=1, rate=600, press=70, jitter=25),
        dict(tag="rate960", pts=BAGS2, rate=960),
        dict(tag="h2_8ps", pts=BAGS2, mode=1, rate=480, press=70, jitter=25),
    ],
    # Mô phỏng tay người: mỗi lần giữ 70ms, các ngón lệch nhau 0-25ms; rate = số lần đập mỗi phút.
    "human": [
        dict(tag="h2_6ps", pts=BAGS2, mode=1, rate=360, press=70, jitter=25),
        dict(tag="h2_8ps", pts=BAGS2, mode=1, rate=480, press=70, jitter=25),
        dict(tag="h4_6ps", pts=FOUR, mode=1, rate=360, press=70, jitter=25),
        dict(tag="h4_8ps", pts=FOUR, mode=1, rate=480, press=70, jitter=25),
        dict(tag="h4_10ps", pts=FOUR, mode=1, rate=600, press=70, jitter=25),
        dict(tag="h4_8ps_j0", pts=FOUR, mode=1, rate=480, press=70, jitter=0),
        dict(tag="dur60_sim2_480", pts=BAGS2, mode=1, rate=480, dur="60s", rec_limit=28),
    ],
    # Độ nhạy theo độ lệch giữa các ngón, gõ 2 ngón cái xen kẽ, và bot mạnh nhất có bắt bonus.
    "final": [
        dict(tag="h4_8ps_j5", pts=FOUR, mode=1, rate=480, press=70, jitter=5),
        dict(tag="h4_8ps_j10", pts=FOUR, mode=1, rate=480, press=70, jitter=10),
        dict(tag="h4_8ps_j15", pts=FOUR, mode=1, rate=480, press=70, jitter=15),
        dict(tag="h4_8ps_j40", pts=FOUR, mode=1, rate=480, press=70, jitter=40),
        dict(tag="thumbs_12ps", pts=BAGS2, rate=720, press=60),
        dict(tag="botmax_900", pts=FOUR + [BONUS], mode=1, rate=900),
        dict(tag="botmax_900", pts=FOUR + [BONUS], mode=1, rate=900),
        dict(tag="botmax_1000", pts=FOUR + [BONUS], mode=1, rate=1000),
    ],
    # Bot mạnh nhất: 4 ngón đồng bộ (2 mỗi túi) + 1 điểm chờ huy hiệu "15".
    "botmax": [
        dict(tag="botmax_900", pts=FOUR + [BONUS], mode=1, rate=900, keep_min=240),
        dict(tag="botmax_900", pts=FOUR + [BONUS], mode=1, rate=900, keep_min=240),
        dict(tag="botmax_1000", pts=FOUR + [BONUS], mode=1, rate=1000, keep_min=240),
    ],
    # Đa chạm cùng lúc và thời gian giữ.
    "mode": [
        dict(tag="sim2_max", pts=BAGS2, mode=1),
        dict(tag="sim2_480", pts=BAGS2, mode=1, rate=480),
        dict(tag="press20", pts=BAGS2, press=20),
        dict(tag="press60", pts=BAGS2, press=60),
    ],
}


def cycle(cfgs, save_min=None, max_skin=None, stop_above=None):
    """Mỗi lần chạy: nguội máy, mở hiệu ứng, chạy, lưu nháp nếu đạt chuẩn hoặc huỷ clip.

    save_min: lưu nháp mọi clip có điểm >= save_min, không cần bonus (thay cho keep_min của từng cấu hình).
    stop_above: dừng sớm khi một clip đã lưu nháp có điểm > stop_above (phá kỷ lục)."""
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    for cfg in cfgs:
        open_effect(max_skin=max_skin)
        if save_min:
            cfg = dict(cfg, keep_min=save_min, need_bonus=False)
        row = run(**dict(cfg, tag=f"{cfg['tag']}_{time.strftime('%H%M%S')}"))
        if row["kept"]:
            save_draft(row["tag"])
            print(f"đã lưu nháp: {row['tag']} ({row['final']} điểm)", flush=True)
        rows.append(row)
        if stop_above is not None and row["kept"] and row["final"] > stop_above:
            print(f"phá kỷ lục {stop_above}: {row['final']} điểm, dừng", flush=True)
            break
    adb("shell", f"am force-stop {TIKTOK}; input keyevent KEYCODE_HOME")
    return rows


if __name__ == "__main__":
    plan = sys.argv[1] if len(sys.argv) > 1 else "rate"
    reps = int(sys.argv[2]) if len(sys.argv) > 2 else 1
    for rep in range(reps):
        for cfg in PLANS[plan]:
            cfg = dict(cfg, tag=f"{cfg['tag']}_r{rep + 1}_{time.strftime('%H%M%S')}")
            if run(**cfg)["kept"]:
                sys.exit("đã giữ clip ở màn chỉnh sửa, lưu nháp rồi chạy tiếp")
