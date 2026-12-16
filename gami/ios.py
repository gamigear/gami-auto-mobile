"""Đăng video lên app TikTok trên iPhone đã jailbreak (thử trên iPhone 6s, iOS 15.8.4, Dopamine roothide).

Ba đường điều khiển, qua cáp USB (pymobiledevice3):
- WebDriverAgent (cài bằng TrollStore, chạy qua `dvt xcuitest`): đọc cây giao diện, gõ chữ, bấm.
  WDA TREO khi màn hình đang phát video (feed, trình chỉnh sửa, xem video) vì XCTest chờ app rảnh,
  nên chỉ dùng WDA ở app Tệp, bảng chia sẻ, màn Đăng và trang hồ sơ.
- AutoTouch (tweak jailbreak, Web Server cổng 8080): bấm ở tầng hệ thống, dùng ở màn có video.
- DVT screenshot + OCR (Vision của macOS): đọc màn có video.

Luồng: đẩy video vào Documents của app 3uTools -> mở bằng URL `shareddocuments://` (xem trước
trong app Tệp) -> Chia sẻ -> TikTok -> Video -> Tiếp -> mô tả, quyền xem, nhãn AI -> Đăng/Nháp/dừng.
Hộp thoại xin quyền (Ảnh…) luôn được bấm "Từ chối".
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

from . import hub
from .tiktok import (APPS, T, PostJob, PostResult, StepError, caption_matches, human_pause, ocr_boxes, ocr_fold,
                     ocr_fuzzy_in, ocr_has, ocr_same)

log = logging.getLogger("gami.tiktok.ios")

PMD3 = os.environ.get("GAMI_PMD3") or shutil.which("pymobiledevice3") or str(Path("~/.local/bin/pymobiledevice3").expanduser())
DDI_DIR = Path(os.environ.get("GAMI_DDI_DIR", "~/Developer/ddi")).expanduser()   # <DDI_DIR>/15.8/DeveloperDiskImage.dmg(.signature)
WDA_BUNDLE = "com.facebook.WebDriverAgentRunner.xctrunner"
WDA_PORT = 8100
AT_BUNDLE = "me.autotouch.AutoTouch.ios8"
AT_PORT = 18080                 # cổng trên Mac, chuyển tới 8080 (Web Server của AutoTouch) trên iPhone
DOCS_APP = "notes.3u"           # app có thư mục Documents hiện trong Tệp (3uTools), nơi đặt video
FILES_APP = "com.apple.DocumentsApp"
LOG_DIR = Path("logs")

# Nút từ chối trên hộp thoại xin quyền của iOS (không bao giờ bấm Cho phép/OK).
DENY = ["Từ chối", "Không cho phép", "Don't Allow"]

# Chữ chỉ có trên màn soạn bài (trình chỉnh sửa, màn Đăng) — kể cả khi bàn phím che mất nửa dưới màn Đăng.
COMPOSER = T["caption_hint"] + T["visibility_row"] + T["more_options"] + T["next"] + [
    "Sửa ảnh bìa", "Edit cover", "Nhắc đến", "Thêm âm thanh", "Add sound"]
# Đầu trang hồ sơ của mình (khi trang cuộn xuống thì dòng @username bị che).
PROFILE_HEAD = ["Follower", "Đã follow", "Following"]


def pmd3(*args: str, timeout: float = 60, check: bool = True) -> str:
    try:
        r = subprocess.run([PMD3, *args], capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise StepError(f"Không thấy pymobiledevice3 ({PMD3}) — cài bằng `uv tool install pymobiledevice3`")
    except subprocess.TimeoutExpired:
        raise StepError(f"pymobiledevice3 {' '.join(args[:3])} quá {timeout:.0f}s")
    out = re.sub(r"\x1b\[[0-9;]*m", "", r.stdout)
    if check and r.returncode != 0:
        err = re.sub(r"\x1b\[[0-9;]*m", "", r.stderr).strip().splitlines()
        raise StepError(f"pymobiledevice3 {' '.join(args[:3])} lỗi: {err[-1] if err else r.returncode}")
    return out


_devs_cache: tuple[float, dict] = (0.0, {})


def ios_devices(fresh: bool = False) -> dict[str, dict]:
    """iPhone/iPad đang cắm USB: {udid: {state, model, name, ios}} (cùng dạng với adb_devices).
    Giao diện hỏi trạng thái liên tục nên kết quả được nhớ 8 giây (fresh=True để hỏi lại ngay)."""
    global _devs_cache
    if not fresh and time.time() - _devs_cache[0] < 8:
        return _devs_cache[1]
    if not Path(PMD3).exists() and not shutil.which(PMD3):
        return {}
    def listed(*extra: str) -> list[dict] | None:
        try:
            return json.loads(pmd3("usbmux", "list", *extra, timeout=15) or "[]")
        except (StepError, json.JSONDecodeError):
            return None

    def usb(items: list[dict] | None, hub_name: str = "") -> dict[str, dict]:
        return {d["UniqueDeviceID"]: {"state": "device", "model": d.get("ProductType", ""), "name": d.get("DeviceName", ""),
                                      "ios": d.get("ProductVersion", ""), "hub": hub_name}
                for d in items or [] if d.get("ConnectionType") == "USB"}

    # Hỏi usbmuxd của Mac và của các hub song song (mỗi lần gọi pymobiledevice3 tốn ~1 giây khởi động).
    remote = [h for h in hub.hubs() if h.usbmux and hub.port_open(h.usbmux)]
    with ThreadPoolExecutor(max_workers=1 + len(remote)) as ex:
        local = ex.submit(listed)
        jobs = [(h, ex.submit(listed, "--usbmux", h.usbmux)) for h in remote]
    devs = {}
    for h in hub.hubs():
        items = next((j.result() for hh, j in jobs if hh is h), None)
        # usbmuxd của laptop chỉ chạy khi đang cắm iPhone -> không có socket thì báo "chưa có iPhone"
        hub.set_status(h.name, "usbmux", "ok" if items is not None else
                       "chưa có iPhone (usbmuxd chưa chạy)" if h in remote else "mất kết nối")
        found = usb(items, h.name)
        hub.set_ios_routes(h, found)
        devs.update(found)
    devs.update(usb(local.result()))
    _devs_cache = (time.time(), devs)
    return devs


def _http(url: str, body=None, method: str | None = None, timeout: float = 30, headers=None) -> dict:
    data = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method or ("POST" if data is not None else "GET"),
                                 headers=headers or {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


class WDA:
    """Client tối giản cho WebDriverAgent. Toạ độ theo point (375x667 trên iPhone 6s)."""

    def __init__(self, port: int = WDA_PORT):
        self.base = f"http://127.0.0.1:{port}"
        self.sid = ""

    def ready(self) -> bool:
        try:
            return bool(_http(self.base + "/status", timeout=3)["value"].get("ready"))
        except Exception:
            return False

    def req(self, method: str, path: str, body=None, timeout: float = 30):
        try:
            return _http(self.base + path.replace("{sid}", self.sid), body, method, timeout)["value"]
        except urllib.error.HTTPError as e:
            raise StepError(f"WDA {path.split('/')[-1]} lỗi HTTP {e.code}")
        except (urllib.error.URLError, socket.timeout, TimeoutError) as e:
            raise StepError(f"WDA không phản hồi ({path.split('/')[-1]}): {e}")

    def new_session(self) -> None:
        self.sid = _http(self.base + "/session", {"capabilities": {"alwaysMatch": {}}}, timeout=30)["sessionId"]
        self.req("POST", "/session/{sid}/appium/settings",
                 {"settings": {"waitForIdleTimeout": 0, "animationCoolOffTimeout": 0}})

    def launch(self, bundle: str) -> None:
        self.req("POST", "/session/{sid}/wda/apps/launch", {"bundleId": bundle}, timeout=40)

    def source(self) -> dict:
        return self.req("GET", "/session/{sid}/source?format=json", timeout=40)

    def nodes(self, label: str | None = None, types=("Button", "StaticText", "Cell", "Other"),
              exact: bool = True, src: dict | None = None) -> list[dict]:
        out = []

        def walk(n):
            lab = n.get("label") or ""
            if n.get("type") in types and (label is None or (lab == label if exact else label in lab)):
                out.append(n)
            for c in n.get("children") or []:
                walk(c)
        walk(src if src is not None else self.source())
        return out

    def wait_node(self, labels: list[str], types=("Button", "StaticText", "Cell", "Other"),
                  exact: bool = True, timeout: float = 20) -> dict:
        end = time.time() + timeout
        while True:
            src = self.source()
            for lab in labels:
                hits = self.nodes(lab, types, exact, src)
                if hits:
                    return hits[-1]
            if time.time() > end:
                raise StepError(f"Không thấy {labels[0]!r} trên màn hình (WDA)")
            time.sleep(1.5)

    def tap(self, x: float, y: float) -> None:
        self.req("POST", "/session/{sid}/wda/tap", {"x": x, "y": y})

    def tap_node(self, n: dict) -> None:
        r = n["rect"]
        self.tap(r["x"] + r["width"] / 2, r["y"] + r["height"] / 2)

    def drag(self, x1, y1, x2, y2, duration: float = 0.3) -> None:
        self.req("POST", "/session/{sid}/wda/dragfromtoforduration",
                 {"fromX": x1, "fromY": y1, "toX": x2, "toY": y2, "duration": duration})

    def keys(self, text: str) -> None:
        self.req("POST", "/session/{sid}/wda/keys", {"value": list(text), "frequency": 30}, timeout=120)

    def press_home(self) -> None:
        self.req("POST", "/session/{sid}/wda/pressButton", {"name": "home"})

    def window(self) -> tuple[float, float]:
        v = self.req("GET", "/session/{sid}/window/size")
        return v["width"], v["height"]


class AutoTouch:
    """Chạy lệnh Lua qua Web Server của AutoTouch. Toạ độ theo pixel màn hình (750x1334 trên iPhone 6s)."""

    def __init__(self, port: int = AT_PORT):
        self.base = f"http://127.0.0.1:{port}"

    def info(self) -> dict | None:
        try:
            return _http(self.base + "/deviceInfo", timeout=5)
        except Exception:
            return None

    def run(self, lua: str, wait: float = 0.6) -> None:
        name = "gami_cmd.lua"
        bnd = uuid.uuid4().hex
        body = (f"--{bnd}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\n"
                f"Content-Type: text/plain\r\n\r\n{lua}\r\n--{bnd}--\r\n").encode()
        up = _http(f"{self.base}/file/upload?path=%2F{name}", body, "POST", 10,
                   {"Content-Type": f"multipart/form-data; boundary={bnd}"})
        play = _http(f"{self.base}/control/start_playing?path=%2F{name}", timeout=10)
        if up.get("status") != "success" or play.get("status") != "success":
            raise StepError(f"AutoTouch không chạy được lệnh: {up} {play}")
        time.sleep(wait)

    def tap(self, x: int, y: int, wait: float = 1.2) -> None:
        self.run(f"touchDown(2,{int(x)},{int(y)}); usleep({70000}); touchUp(2,{int(x)},{int(y)})", wait)

    def open_url(self, url: str, wait: float = 3.0) -> None:
        self.run(f'openURL("{url}")', wait)

    def app_run(self, bundle: str, wait: float = 4.0) -> None:
        self.run(f'appRun("{bundle}")', wait)


class IOSDevice:
    """Hạ tầng trên Mac cho 1 iPhone: DDI, WDA, cổng chuyển tiếp, ảnh màn hình, file."""

    def __init__(self, udid: str | None = None):
        devs = ios_devices(fresh=True)
        if not devs or (udid and udid not in devs):     # usbmuxd đôi khi trả danh sách rỗng chốc lát
            time.sleep(3)
            devs = ios_devices(fresh=True)
        if udid is None:
            if len(devs) != 1:
                raise StepError(f"Cần đúng 1 iPhone cắm USB (đang có {len(devs)}) — chỉ rõ UDID bằng -s")
            udid = next(iter(devs))
        elif udid not in devs:
            raise StepError(f"iPhone {udid} chưa cắm USB")
        self.udid = udid
        self.ios = devs[udid]["ios"]
        self.wda = WDA()
        self.at = AutoTouch()
        self._container = ""

    def pmd(self, *args: str, timeout: float = 60, check: bool = True) -> str:
        return pmd3(*args, "--udid", self.udid, *hub.usbmux_args(self.udid), timeout=timeout, check=check)

    # ---------- tiến trình nền (WDA, chuyển cổng) ----------
    def _spawn(self, name: str, *args: str) -> None:
        LOG_DIR.mkdir(exist_ok=True)
        out = open(LOG_DIR / f"ios-{name}.log", "a")
        subprocess.Popen([PMD3, *args, *hub.usbmux_args(self.udid)], stdout=out, stderr=out,
                         stdin=subprocess.DEVNULL, start_new_session=True)

    @staticmethod
    def _running(pattern: str) -> bool:
        return subprocess.run(["pgrep", "-f", pattern], capture_output=True).returncode == 0

    def ensure_forward(self, local: int, remote: int) -> None:
        # forward không kèm --serial bám vào iPhone USB đầu tiên → sai máy khi cắm nhiều iPhone
        if self._running(f"usbmux forward --serial {self.udid} {local} {remote}"):
            return
        subprocess.run(["pkill", "-f", f"usbmux forward.* {local} "], capture_output=True)
        self._spawn(f"forward-{local}", "usbmux", "forward", "--serial", self.udid, str(local), str(remote))
        time.sleep(1.5)

    def ensure_ddi(self) -> None:
        if "BackingImage" in self.pmd("mounter", "list", timeout=20):
            return
        ver = ".".join(self.ios.split(".")[:2])
        d = DDI_DIR / ver
        dmg, sig = d / "DeveloperDiskImage.dmg", d / "DeveloperDiskImage.dmg.signature"
        if not dmg.exists():
            raise StepError(f"Chưa có Developer Disk Image iOS {ver} ở {d}")
        self.pmd("mounter", "mount-developer", str(dmg), str(sig), timeout=120)
        log.info("Đã mount Developer Disk Image %s", ver)

    def start_wda(self) -> None:
        """Khởi động lại WDA cho mỗi lượt đăng: lệnh treo ở lượt trước (màn có video) làm kẹt WDA."""
        self.ensure_forward(WDA_PORT, 8100)
        for attempt in range(3):
            subprocess.run(["pkill", "-f", f"dvt xcuitest.*{WDA_BUNDLE}"], capture_output=True)
            self.pmd("developer", "dvt", "pkill", "WebDriverAgentRunner-Runner", check=False, timeout=20)
            time.sleep(2)
            self._spawn("wda", "developer", "dvt", "xcuitest", "--udid", self.udid, WDA_BUNDLE)
            end = time.time() + 60
            while time.time() < end:
                time.sleep(3)
                if self.wda.ready():
                    self.wda.new_session()
                    log.info("WDA sẵn sàng")
                    return
            log.warning("WDA chưa lên (lần %d), thử lại", attempt + 1)
        raise StepError("Không khởi động được WebDriverAgent — xem logs/ios-wda.log")

    def ensure_autotouch(self) -> None:
        self.ensure_forward(AT_PORT, 8080)
        if self.at.info():
            return
        self.pmd("developer", "dvt", "launch", AT_BUNDLE, check=False, timeout=30)
        time.sleep(4)
        if not self.at.info():
            self._toggle_web_server()
        if not self.at.info():
            raise StepError("AutoTouch không phản hồi — kiểm tra jailbreak Dopamine đã bật "
                            "và Web Server trong AutoTouch đang bật")

    def _toggle_web_server(self) -> None:
        """Web Server của AutoTouch hay chết sau khi usbmuxd/iPhone khởi động lại dù công tắc vẫn bật:
        tắt rồi bật lại công tắc trong Settings của AutoTouch (đang mở ở trước, không có video nên WDA chạy được)."""
        log.info("AutoTouch Web Server không trả lời, bật lại công tắc")
        try:
            self.wda.tap_node(self.wda.wait_node(["Settings"], types=("Button",), timeout=10))
            time.sleep(1.5)
            for _ in range(2):
                self.wda.tap_node(self.wda.wait_node(["Web Server"], types=("Switch",), timeout=10))
                time.sleep(2.5)
        except StepError as e:
            log.warning("Không bật lại được Web Server: %s", e)

    def wake(self) -> None:
        """Màn hình tắt thì AutoTouch không mở được app và ảnh chụp đen; /wda/unlock không giúp vì WDA vẫn báo
        "không khoá" (máy không đặt mật mã). Home lần 1 bật màn khoá ("Nhấn home để mở"), lần 2 vào màn hình chính.
        Màn đang sáng thì 2 lần Home chỉ đưa về màn hình chính — vô hại ở đầu mỗi lượt."""
        for _ in range(2):
            self.wda.press_home()
            time.sleep(1.2)

    def prepare(self) -> None:
        self.ensure_ddi()
        self.start_wda()
        self.wake()
        self.ensure_autotouch()

    # ---------- màn hình ----------
    def screenshot(self, path: Path) -> Path:
        self.pmd("developer", "dvt", "screenshot", str(path), timeout=30)
        return path

    # ---------- file ----------
    def container(self) -> str:
        if not self._container:
            info = json.loads(self.pmd("apps", "query", DOCS_APP, timeout=30))
            self._container = next(iter(info.values()))["Container"]
        return self._container

    def push_doc(self, local: Path, name: str) -> str:
        self.pmd("apps", "push", "--documents", DOCS_APP, str(local), f"/Documents/{name}", timeout=300)
        return f"{self.container()}/Documents/{name}"

    def rm_doc(self, name: str) -> None:
        self.pmd("apps", "rm", "--documents", DOCS_APP, f"/Documents/{name}", check=False, timeout=30)


class IOSTikTokPoster:
    """Cùng giao diện với TikTokPoster (run / snapshot / pressed_publish / list_accounts) cho worker và CLI."""

    APP = "ios_tiktok"

    def __init__(self, serial: str | None = None, debug_dir: Path = Path("debug")):
        self.dev = IOSDevice(serial)
        self.serial = self.dev.udid
        self.app = APPS[self.APP]
        self.pkg = self.app.package
        self.wda, self.at = self.dev.wda, self.dev.at
        self.debug_dir = debug_dir
        self.debug_dir.mkdir(parents=True, exist_ok=True)
        self.pressed_publish = False
        self._prepared = False
        self._shot = self.debug_dir / f"_ios_{self.serial[:8]}.png"

    def prepare(self) -> None:
        if not self._prepared:
            self.dev.prepare()
            self._prepared = True

    # ---------- màn hình: ảnh + OCR (dùng được cả khi đang phát video) ----------
    def ocr(self) -> list[tuple[int, int, int, int, str]]:
        return ocr_boxes(self.dev.screenshot(self._shot))

    def find_text(self, cands: list[str], timeout: float = 20, region=None, boxes=None):
        """Box OCR đầu tiên chứa một trong các chữ (so không dấu, chịu lỗi đọc — ocr_fuzzy_in).
        region = (y_min, y_max) theo pixel."""
        want = [c for c in cands if ocr_fold(c)]
        end = time.time() + timeout
        while True:
            for b in (boxes if boxes is not None else self.ocr()):
                y, _, _, h, text = b
                if region and not (region[0] <= y + h / 2 <= region[1]):
                    continue
                got = ocr_fold(text)
                if any(ocr_fuzzy_in(got, c) for c in want):
                    return b
            if boxes is not None or time.time() > end:
                return None
            time.sleep(1.5)

    def tap_box(self, b) -> None:
        y, x, w, h, _ = b
        self.at.tap(x + w / 2, y + h / 2)

    def deny_alerts(self, boxes) -> bool:
        """Hộp thoại xin quyền của iOS ("… muốn truy cập/thêm vào Ảnh"): bấm Từ chối."""
        asks = [b for b in boxes if ocr_has(b[4], "muốn") or ocr_has(b[4], "Would Like")]
        if not asks:
            return False
        deny = next((b for b in boxes if any(ocr_same(b[4], s) for s in DENY)), None)
        if deny is None:
            return False
        log.info("Từ chối hộp thoại xin quyền: %s", " ".join(b[4] for b in asks)[:80])
        self.tap_box(deny)
        return True

    def snapshot(self, tag: str) -> Path:
        path = self.debug_dir / f"{time.strftime('%Y%m%d_%H%M%S')}_{tag}.png"
        try:
            img = Image.open(self.dev.screenshot(path))
            img.thumbnail((700, 900))
            img.save(path)
        except Exception as e:
            log.debug("Không chụp được màn hình iPhone: %s", e)
        return path

    # ---------- các bước ----------
    def open_profile(self) -> None:
        self.at.app_run(self.pkg)
        self.abandon()          # TikTok mở lại đúng màn soạn bài dở của lần lỗi trước -> huỷ trước đã
        for _ in range(3):
            b = self.find_text(T["nav_profile"], timeout=10, region=(1220, 1334))
            if b is None:
                raise StepError("Không thấy tab Hồ sơ của TikTok")
            self.tap_box(b)
            time.sleep(2.5)
            boxes = self.ocr()
            if self.deny_alerts(boxes):
                continue
            if any(t[4].startswith("@") for t in boxes) or \
                    self.find_text(PROFILE_HEAD, timeout=0, region=(0, 700), boxes=boxes):
                return
        raise StepError("Không mở được trang hồ sơ TikTok")

    def current_account(self) -> str:
        self.prepare()
        self.open_profile()
        hits = [n for n in self.wda.nodes(types=("Other", "StaticText")) if (n.get("label") or "").startswith("@")]
        if not hits:
            raise StepError("Không đọc được @username trên hồ sơ")
        return hits[0]["label"].lstrip("@").strip()

    def list_accounts(self) -> tuple[list[str], str]:
        current = self.current_account()
        return [current], current

    def ensure_app(self) -> None:
        self.prepare()

    def share_to_tiktok(self, path: str) -> None:
        self.at.open_url("shareddocuments://" + path)
        for _ in range(3):
            share = self.wda.wait_node(["Chia sẻ", "Share", "Hủy", "Cancel"], types=("Button",), timeout=20)
            if share["label"] in ("Chia sẻ", "Share"):
                break
            self.wda.tap_node(share)    # bản xem trước còn kẹt ở chế độ Cắt ngắn từ lần trước -> thoát ra
            time.sleep(1.5)
        else:
            raise StepError("Không thấy nút Chia sẻ trong app Tệp")
        self.wda.tap_node(share)
        time.sleep(2)
        w, _ = self.wda.window()
        for _ in range(5):
            cell = next((n for n in self.wda.nodes("TikTok", types=("Cell",))), None)
            if cell and 0 <= cell["rect"]["x"] and cell["rect"]["x"] + cell["rect"]["width"] <= w:
                self.wda.tap_node(cell)
                break
            # Hàng app trong bảng chia sẻ: kéo sang trái tới khi thấy TikTok.
            row = next((n for n in self.wda.nodes(types=("Cell",)) if n.get("label") in ("AirDrop", "Mail")), None)
            y = (row["rect"]["y"] + 50) if row else 445
            self.wda.drag(w * 0.8, y, w * 0.15, y)
            time.sleep(1)
        else:
            raise StepError("Không thấy TikTok trong bảng Chia sẻ")
        video = self.wda.wait_node(["Video"], types=("Button",), timeout=20)
        self.wda.tap_node(video)
        log.info("Đã chia sẻ video sang TikTok")

    def editor_next(self) -> None:
        # Trình chỉnh sửa đang phát video -> chỉ dùng OCR + AutoTouch, không gọi WDA.
        b = self.find_text(T["next"], timeout=40, region=(1150, 1334))
        if b is None:
            raise StepError("Không thấy nút Tiếp trong trình chỉnh sửa TikTok")
        human_pause(1.5, 2.5)
        self.tap_box(b)
        if self.find_text(T["caption_hint"] + T["visibility_row"], timeout=20) is None:
            raise StepError("Không tới được màn Đăng sau khi bấm Tiếp")
        log.info("Đã bấm Tiếp")

    def set_caption(self, caption: str) -> None:
        tvs = self.wda.nodes(types=("TextView",))
        if not tvs:
            raise StepError("Không thấy ô mô tả")
        self.wda.tap_node(tvs[0])
        time.sleep(1)
        # Dấu cách cuối đóng danh sách gợi ý hashtag (caption so khớp bỏ qua khoảng trắng thừa).
        self.wda.keys(caption + " ")
        time.sleep(1)
        self.close_keyboard()
        log.info("Đã điền mô tả")

    def close_keyboard(self) -> None:
        """Chạm giữa lớp phủ "Double tap to finish editing" (từ dưới các nút Hashtag tới mép trên bàn phím).
        Mép trên lớp phủ đổi theo bố cục (~y=304 trên iPhone 6s) nên không chạm một toạ độ cố định."""
        for _ in range(3):
            src = self.wda.source()
            kb = self.wda.nodes(types=("Keyboard",), src=src)
            if not kb:
                return
            r = kb[0]["rect"]
            over = [n for n in self.wda.nodes(types=("Button",), src=src)
                    if n["rect"]["y"] < r["y"] <= n["rect"]["y"] + n["rect"]["height"] and n["rect"]["width"] >= r["width"]]
            top = over[0]["rect"]["y"] if over else r["y"] - 120
            self.wda.tap(r["x"] + r["width"] / 2, (top + r["y"]) / 2)
            time.sleep(1.5)
        raise StepError("Không đóng được bàn phím sau khi điền mô tả")

    def check_caption(self, caption: str) -> None:
        tvs = self.wda.nodes(types=("TextView",))
        shown = (tvs[0].get("value") or "") if tvs else ""
        if not caption_matches(shown, caption):
            raise StepError(f"Mô tả trên màn Đăng không khớp: {shown[:60]!r}")

    def set_visibility(self, visibility: str) -> None:
        for _ in range(3):
            row = self.find_text(T["visibility_row"], timeout=10)
            if row is None:
                raise StepError("Không thấy dòng quyền xem trên màn Đăng")
            self.tap_box(row)       # chạm lúc bàn phím còn đang đóng có thể không ăn -> chờ bảng rồi thử lại
            if self.find_text(T["vis_sheet"], timeout=6):
                break
        else:
            raise StepError("Không mở được bảng quyền xem")
        opt = self.wda.wait_node([t + "." for t in T[f"vis_{visibility}"]] + T[f"vis_{visibility}"],
                                 types=("Other", "Button", "Cell", "StaticText"), timeout=15)
        self.wda.tap_node(opt)
        time.sleep(2)
        want = {"public": ["Ai cũng có thể xem", "Everyone can view"],
                "friends": ["Bạn bè có thể xem", "Friends can view"],
                "private": ["Chỉ bạn có thể xem", "Chỉ mình bạn có thể xem", "Only you can view"]}[visibility]
        if self.find_text(want, timeout=8) is None:
            raise StepError(f"Chưa đặt được quyền xem {visibility}")

    def _switch_on(self, y_center: int) -> bool:
        img = Image.open(self._shot).convert("RGB")
        # công tắc (x≈590..690): bật = nền xanh ngọc + núm trắng bên phải, tắt = nền xám + núm trắng bên trái
        for x in range(590, min(img.width, 692), 6):
            r, g, b = img.getpixel((x, int(y_center)))
            if g > 150 and b > 150 and r < 120:
                return True
        return False

    def set_ai_label(self) -> None:
        more = self.find_text(T["more_options"], timeout=3, region=(0, 1180))
        if more is None:
            # Dòng này nằm sát/dưới thanh Nháp–Đăng (có thêm dòng "Thêm liên kết") -> cuộn màn Đăng lên.
            self.wda.drag(187, 520, 187, 260, duration=0.4)
            time.sleep(1.5)
            more = self.find_text(T["more_options"], timeout=8, region=(0, 1180))
        if more is None:
            raise StepError("Không thấy Tùy chọn khác")
        self.tap_box(more)
        row = self.find_text(T["ai_label"], timeout=4, region=(0, 1250))
        for _ in range(3):
            if row is not None:
                break
            # Bảng "Tùy chọn khác" dài hơn màn hình: cuộn trong bảng tới dòng nhãn AI.
            self.wda.drag(187, 560, 187, 330, duration=0.4)
            time.sleep(1.5)
            row = self.find_text(T["ai_label"], timeout=0, region=(0, 1250))
        if row is None:
            raise StepError("Không thấy công tắc Nội dung do AI tạo")
        y = row[0] + row[3] / 2
        if not self._switch_on(y):
            self.at.tap(640, y, wait=2)
            boxes = self.ocr()
            ok = self.find_text(["Bật", "Turn on"], timeout=0, region=(1000, 1250), boxes=boxes)
            if ok:          # lần đầu: màn giới thiệu nhãn AI
                self.tap_box(ok)
                time.sleep(2)
            row = self.find_text(T["ai_label"], timeout=10)
            if row is None or not self._switch_on(row[0] + row[3] / 2):
                raise StepError("Chưa bật được nhãn Nội dung do AI tạo")
        back = [n for n in self.wda.nodes("Quay lại", types=("Button",)) if n["rect"]["x"] > 250]
        if back:
            self.wda.tap_node(back[-1])
        else:
            self.at.tap(694, 484)
        time.sleep(1.5)
        log.info("Đã bật nhãn Nội dung do AI tạo")

    def wait_left_composer(self, job: PostJob) -> None:
        end = time.time() + 60
        while time.time() < end:
            time.sleep(3)
            boxes = self.ocr()
            if self.deny_alerts(boxes):
                continue
            if not self.find_text(T["caption_hint"] + T["visibility_row"] + T["more_options"], timeout=0, boxes=boxes):
                return
        raise StepError(f"Vẫn ở màn Đăng sau 60s, xem {self.snapshot(job.mode + '_stuck')}")

    def profile_tab(self, visibility: str | None, timeout: float = 15) -> dict:
        """Nút tab trên hồ sơ. Tìm theo name (ổn định) rồi mới tới nhãn: nhãn tab Bài đăng có kèm số bài ("Bài đăng 784")
        nên so đúng từng chữ là trượt (01/11/2026). Không so chuỗi con: ô video có caption chứa "Bài đăng" sẽ khớp nhầm."""
        name, label = (("profile_tab_private", "Riêng tư") if visibility == "private"
                       else ("profile_tab_public_post", "Bài đăng"))
        end = time.time() + timeout
        while True:
            buttons = self.wda.nodes(types=("Button",))
            hit = next((n for n in buttons if n.get("name") == name), None) or \
                next((n for n in buttons if re.fullmatch(rf"{label}( [\d.,]+\s*[KkMN]?)?", n.get("label") or "")), None)
            if hit is not None:
                return hit
            if time.time() > end:
                raise StepError(f"Không thấy tab {label!r} trên hồ sơ (WDA)")
            time.sleep(1.5)

    def verify_post(self, caption: str, visibility: str | None, timeout: float = 240) -> tuple[bool, str, Path]:
        tab = "Riêng tư" if visibility == "private" else "Bài đăng"
        end = time.time() + timeout
        seen: list[str] = []
        while True:
            boxes = self.ocr()
            self.deny_alerts(boxes)
            uploading = any(re.fullmatch(r"\d{1,3}%", b[4].strip()) for b in boxes if b[0] < 300)
            if not uploading:
                self.open_profile()
                self.wda.tap_node(self.profile_tab(visibility))
                time.sleep(2.5)
                tiles = [n for n in self.wda.nodes(types=("Button",)) if n["rect"]["y"] > 260
                         and n["rect"]["height"] > 100 and n.get("label")]
                seen = [n["label"][:60] for n in tiles[:6]]
                for n in tiles:
                    # nhãn ô: "<caption> . Video. 0 lượt xem."
                    shown = re.sub(r"\s*\.\s*(Video|Ảnh|Photos?)\.\s.*$", "", n["label"])
                    if caption_matches(shown, caption):
                        return True, f"thấy ở tab {tab}: {n['label'][:80]!r}", self.snapshot("verified")
            if time.time() > end:
                return False, f"sau {timeout:.0f}s không thấy; ô đầu tab {tab}: {seen}", self.snapshot("unverified")
            log.info("Chưa thấy bài (có thể đang upload), thử lại sau 15s")
            time.sleep(15)

    def run(self, job: PostJob) -> PostResult:
        self.pressed_publish = False
        self.prepare()
        if job.account and job.check_account:
            cur = self.current_account()
            if cur.lower() != job.account.lstrip("@").lower():
                raise StepError(f"TikTok trên iPhone đang dùng @{cur}, cần @{job.account} "
                                "(chưa hỗ trợ chuyển tài khoản trên iOS)")
            log.info("TikTok đang dùng sẵn tài khoản @%s", cur)
        else:
            if job.account:
                log.info("TikTok trên iPhone chỉ có tài khoản @%s: bỏ qua bước kiểm tra tài khoản", job.account)
            self.at.app_run(self.pkg)
            self.abandon()      # open_profile đã làm việc này khi có tài khoản

        if job.device_video:    # hub đã tải từ Google Drive và đẩy sẵn vào Documents
            name = job.device_video
            path = f"{self.dev.container()}/Documents/{name}"
            log.info("Video đã có sẵn trên iPhone: %s", name)
        else:
            name = f"gami_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}{job.video.suffix.lower()}"
            path = self.dev.push_doc(job.video, name)
            log.info("Đã đẩy video lên iPhone: %s", name)
        keep = False
        try:
            res = self._compose(job, name, path)
            keep = job.mode == "stop"      # còn đang ở màn Đăng nên giữ file
            return res
        except StepError:
            if not self.pressed_publish:
                self.abandon()
            raise
        finally:
            if job.cleanup and not keep:
                self.dev.rm_doc(name)

    def go_home(self) -> None:
        """Về màn hình chính sau lượt đăng (worker gọi). Bấm Home qua WDA; lượt này chưa có phiên WDA (lỗi trước khi
        chuẩn bị xong) thì chưa mở app nào, không làm gì."""
        if self.wda.sid:
            self.wda.press_home()

    def abandon(self) -> None:
        """Lỗi trước khi bấm Đăng: thoát màn soạn bài (quay lại -> "Hủy bỏ") để lần sau bắt đầu sạch.
        Huỷ xong vẫn soát lại: bên dưới có thể còn một màn soạn dở khác (chia sẻ mới chồng lên bài cũ)."""
        try:
            for _ in range(10):
                boxes = self.ocr()
                cancel = self.find_text(["Hủy bỏ", "Discard"], timeout=0, boxes=boxes)
                if cancel:
                    self.tap_box(cancel)
                    log.info("Đã huỷ bài đang soạn trong TikTok")
                    time.sleep(2)
                    continue
                if not self.find_text(COMPOSER, timeout=0, boxes=boxes):
                    return
                # nút quay lại góc trên trái (màn Đăng, trình chỉnh sửa); nếu đang mở sheet thì chạm vùng tối để đóng
                self.at.tap(44, 84, wait=2.5)
        except Exception as e:
            log.debug("Không thoát được màn soạn bài: %s", e)

    def _compose(self, job: PostJob, name: str, path: str) -> PostResult:
        self.share_to_tiktok(path)
        self.editor_next()
        self.set_caption(job.caption)
        if job.visibility:
            self.set_visibility(job.visibility)
            log.info("Đã đặt quyền xem: %s", job.visibility)
        if job.ai_label:
            self.set_ai_label()

        if job.mode == "stop":
            shot = self.snapshot("ready")
            log.info("Dừng trước khi đăng. Ảnh màn hình: %s", shot)
            return PostResult("ready", shot, name)

        self.check_caption(job.caption)
        label = "Đăng" if job.mode == "post" else "Nháp"
        btn = [n for n in self.wda.nodes(label, types=("Button",)) if n["rect"]["y"] > 500]
        if not btn:
            raise StepError(f"Không thấy nút {label}")
        human_pause()
        self.pressed_publish = True
        self.wda.tap_node(btn[-1])
        log.info("Đã bấm %s", label)
        self.wait_left_composer(job)
        shot = self.snapshot(job.mode + "_done")
        log.info("TikTok đã nhận lệnh. Ảnh màn hình: %s", shot)

        if job.mode == "draft":
            return PostResult("drafted", shot, name)
        if not job.verify:
            return PostResult("posted", shot, name)
        ok, detail, shot = self.verify_post(job.caption, job.visibility)
        if ok:
            log.info("Đã xác nhận bài trên hồ sơ: %s", detail)
            return PostResult("verified", shot, name, detail)
        log.warning("Chưa thấy bài trên hồ sơ: %s", detail)
        return PostResult("unverified", shot, name, detail)
