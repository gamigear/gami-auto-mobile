"""Đăng video lên Facebook (Thước phim) và YouTube (Shorts / video) trên máy Android thật.

Dùng lại phần adb / đẩy video / chụp màn hình của TikTokPoster; chỉ khác phần giao diện.

Facebook (com.facebook.katana)
  Trang cá nhân -> Tạo -> Thước phim -> chọn video vừa đẩy lên trong thư viện -> Tiếp
  -> "Cài đặt thước phim": mô tả, đối tượng (không đổi "đối tượng mặc định") -> Chia sẻ ngay / Lưu nháp.

YouTube (com.google.android.youtube)
  YouTube không có quyền đọc ảnh/video nên share intent làm app crash. Thay vào đó:
  "Tạo" -> "Chọn từ thư viện" (bộ chọn ảnh của hệ thống, không cần cấp quyền) -> chọn đúng video
  -> cắt / chỉnh sửa -> "Thêm chi tiết": tiêu đề, chế độ hiển thị, đối tượng người xem -> tải lên.
  Màn "Thêm chi tiết" và danh sách chế độ hiển thị không có text trong cây giao diện -> đọc bằng OCR.
"""

from __future__ import annotations

import logging
import re
import shlex
import time
import unicodedata
from datetime import datetime
from pathlib import Path

from lxml import etree

from .tiktok import (PostJob, PostResult, StepError, TikTokPoster, _norm, fold, human_pause,
                     ocr_boxes, ocr_same, ocr_starts)

log = logging.getLogger("gami.tiktok")   # cùng logger để giao diện hiện bước đang làm


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s or "")


def loose_match(shown: str, caption: str, min_len: int = 12) -> bool:
    """Chữ hiển thị (có thể bị cắt, mất dấu cách, hashtag thành link) có khớp caption không."""
    a, b = fold(re.sub(r"(…|\.\.\.)\s*(xem thêm|thêm|more)?\s*$", "", nfc(shown), flags=re.I)), fold(nfc(caption))
    if not a or not b:
        return False
    return a == b or (len(a) >= min(min_len, len(b)) and (b.startswith(a) or a.startswith(b)))


class _Base(TikTokPoster):
    """Phần chung cho app không phải TikTok."""

    GUARD_TAPS = False      # nút "Nhật ký của bạn" / "Đăng" là của TikTok; Facebook / YouTube có luồng đăng riêng

    def deny_facebook_access(self) -> bool:
        # Hộp thoại "xem bạn bè Facebook" chỉ của TikTok; trong app Facebook chữ "Facebook" có khắp nơi và nút
        # "Không cho phép" có thể là hộp thoại xin quyền ảnh/video mà người dùng phải tự cho phép.
        return False

    def ocr_screen(self) -> list[tuple[int, int, int, int, str]]:
        path = self.debug_dir / "_ocr.png"
        self.d.screenshot().save(path)
        return ocr_boxes(path)

    def desc(self, label: str, **extra):
        """Phần tử có content-desc = label. YouTube để một số nhãn ở dạng Unicode tách dấu (NFD)."""
        el = self.d(description=label, **extra)
        if el.exists:
            return el
        alt = unicodedata.normalize("NFD", label)
        return self.d(description=alt, **extra) if alt != label else el

    def wait_any(self, checks: dict, timeout: float) -> str | None:
        """Chờ tới khi một trong các điều kiện đúng; trả về tên điều kiện."""
        end = time.time() + timeout
        while time.time() < end:
            for name, fn in checks.items():
                if fn():
                    return name
            time.sleep(0.6)
        return None

    def to_main(self, is_main, max_back: int = 6) -> None:
        """Về màn hình chính của app (bấm back cho tới khi `is_main()` đúng)."""
        for _ in range(max_back):
            self.ensure_app()
            if is_main():
                return
            self.check_permission_dialog_soft()
            self.d.press("back")
            human_pause(0.8, 1.3)
        if not is_main():
            raise StepError(f"Không về được màn hình chính của {self.app.name}")

    def _video_meta(self, remote: str, uri: str) -> tuple[datetime, int]:
        mtime = int(self.shell(f"stat -c %Y {shlex.quote(remote)}").strip())
        out = self.shell(f"content query --uri {shlex.quote(uri)} --projection duration")
        m = re.search(r"duration=(\d+)", out)
        dur = round(int(m.group(1)) / 1000) if m else -1
        return datetime.fromtimestamp(mtime), dur

    def check_permission_dialog_soft(self) -> bool:
        """Hộp thoại xin quyền: đóng bằng back (không bấm Cho phép / Từ chối)."""
        # app_current() đôi khi trả về app phía sau hộp thoại, nên dò theo phần tử trên màn hình.
        if self.d(resourceIdMatches=r".*permissioncontroller:id/permission_message$").exists:
            log.info("Đóng hộp thoại xin quyền bằng back (không cấp quyền)")
            self.d.press("back")
            human_pause(0.8, 1.2)
            return True
        return False


# ---------------------------------------------------------------------------
# Facebook
# ---------------------------------------------------------------------------

FB_AUDIENCE = {"public": "Công khai", "friends": "Bạn bè", "private": "Chỉ mình tôi"}


class FacebookPoster(_Base):
    """Facebook: video thành Thước phim (Reel), tạo trong app: Trang cá nhân -> Tạo -> Thước phim ->
    chọn video trong thư viện -> Tiếp -> "Cài đặt thước phim" (mô tả, đối tượng) -> Chia sẻ ngay /
    Lưu làm bản nháp.

    Không dùng share intent: Facebook nhận bài qua share intent, hiện "Đang đăng..." rồi bỏ ngang
    (thước phim không lên, không có trong nhật ký hoạt động hay bản nháp).
    Tài khoản = trang cá nhân / Trang trong "công cụ chuyển trang cá nhân" (tên hiển thị, không có @)."""

    APP = "facebook"

    # ---------- tạo thước phim ----------
    def _caption_box(self):
        return self.d(className="android.widget.AutoCompleteTextView", packageName=self.pkg)

    def _audience_row(self):
        # trang cá nhân: "Ai có thể xem nội dung này?", Trang (Page): "Ai có thể xem thước phim này?"
        return self.d(descriptionMatches=r"^Ai có thể xem (nội dung|thước phim) này\?,.*",
                      className="android.widget.Button", packageName=self.pkg)

    def _button(self, label: str):
        return self.d(description=label, className="android.widget.Button", packageName=self.pkg)

    def open_reel_creator(self) -> None:
        # Nút "Tạo" (+) trên thanh đầu Bảng feed: có cả ở trang cá nhân lẫn Trang (Page).
        self.to_main(self._is_main, max_back=8)
        home = self.d(descriptionStartsWith="Trang chủ, Tab", packageName=self.pkg)
        if home.exists:
            home.click()
            human_pause(1.5, 2.5)
        create = self.d(descriptionStartsWith="Tạo, nhấn đúp", packageName=self.pkg)
        if not create.wait(timeout=6):
            # bản cũ: nút "Tạo" dưới ảnh bìa trang cá nhân (Trang không có nút này)
            self.go_profile()
            create = self._button("Tạo")
            for _ in range(8):
                if create.exists:
                    break
                w, h = self.d.window_size()
                self.d.swipe(w // 2, int(h * 0.3), w // 2, int(h * 0.8), 0.25)
            if not create.exists:
                raise StepError("Không thấy nút Tạo trên Bảng feed lẫn trang cá nhân")
        create.click()
        reel = self.d(description="Thước phim", packageName=self.pkg)
        if not reel.wait(timeout=8):
            raise StepError("Menu Tạo không có mục 'Thước phim'")
        reel.click()
        if not self.d(descriptionStartsWith="Bắt đầu thước phim", packageName=self.pkg).wait(timeout=15):
            raise StepError("Không mở được màn Tạo thước phim")
        human_pause(1.5, 2.5)

    def pick_video(self, remote: str, uri: str) -> None:
        """Ô trong thư viện: 'Tạo thước phim bằng Video, mục 1, quay vào ngày Th10 23, 2026 04:10, 00:06, …'.
        Chọn ô có đúng giờ đẩy file (đã touch) và đúng thời lượng."""
        taken, dur = self._video_meta(remote, uri)
        want = {taken.strftime("%H:%M"), datetime.fromtimestamp(taken.timestamp() + 60).strftime("%H:%M")}
        pat = re.compile(r"(\d{1,2}):(\d{2}),\s*(\d+):(\d{2})")
        end = time.time() + 20
        while time.time() < end:
            for el in self.d(descriptionStartsWith="Tạo thước phim bằng Video", packageName=self.pkg):
                m = pat.search(el.info.get("contentDescription") or "")
                if m and f"{int(m[1]):02d}:{m[2]}" in want and abs(int(m[3]) * 60 + int(m[4]) - dur) <= 1:
                    el.click()
                    log.info("Đã chọn video %s trong thư viện Facebook", taken.strftime("%H:%M"))
                    return
            time.sleep(1.0)
        raise StepError(f"Không thấy video vừa đẩy lên ({taken:%H:%M}, {dur}s) trong thư viện Facebook")

    def to_settings(self) -> None:
        """Trình chỉnh sửa -> Tiếp -> màn 'Cài đặt thước phim'."""
        end = time.time() + 60
        while time.time() < end:
            if self._caption_box().exists and self._button("Chia sẻ ngay").exists:
                return
            nxt = self._button("Tiếp")
            if nxt.exists:
                human_pause(1.0, 2.0)   # để video load xong
                nxt.click()
                log.info("Đã bấm Tiếp")
                human_pause(2.0, 3.0)
                continue
            self.dismiss_popups()
            time.sleep(1.0)
        raise StepError("Không tới được màn 'Cài đặt thước phim'")

    def set_visibility(self, visibility: str) -> None:
        want = FB_AUDIENCE[visibility]
        row = self._audience_row()
        if not row.wait(timeout=10):
            raise StepError("Không thấy hàng 'Ai có thể xem…' trong Cài đặt thước phim")
        if row.info.get("contentDescription", "").endswith(", " + want):
            log.info("Đối tượng đã là %s", want)
            return
        row.click()
        if not self._button("Xong").wait(timeout=10):
            raise StepError("Không mở được bảng chọn đối tượng")
        human_pause(0.6, 1.0)
        radio = self.d(descriptionStartsWith=want + ",", className="android.widget.RadioButton")
        if not radio.exists:
            more = self.d(description="Xem tất cả", className="android.widget.Button", packageName=self.pkg)
            if more.exists:
                more.click()
                human_pause(1.0, 1.5)
        if not radio.wait(timeout=6):
            have = [r.info.get("contentDescription", "").split(",")[0]
                    for r in self.d(className="android.widget.RadioButton", packageName=self.pkg)]
            self._button("Xong").click()
            raise StepError(f"Facebook không có đối tượng '{want}' cho tài khoản này (chỉ có: {', '.join(have) or '?'}). "
                            "Trang (Page) chỉ đăng được Công khai.")
        radio.click()
        human_pause(0.6, 1.0)
        if not radio.info.get("checked"):
            raise StepError(f"Chưa chọn được đối tượng '{want}'")
        # Không đổi đối tượng mặc định của tài khoản: chỉ áp dụng cho bài này.
        default = self.d(description="Đặt làm đối tượng mặc định.", className="android.widget.CompoundButton")
        if default.exists and default.info.get("checked"):
            default.click()
            human_pause(0.5, 0.8)
            if default.info.get("checked"):
                raise StepError("Không bỏ được tích 'Đặt làm đối tượng mặc định.'")
        self._button("Xong").click()
        human_pause(1.0, 1.5)
        shown = lambda: (row.info.get("contentDescription") or "") if row.exists else ""
        if not self.wait_any({"ok": lambda: shown().endswith(", " + want)}, 10):
            raise StepError(f"Đối tượng sau khi chọn là {shown()!r}, cần {want!r}")

    def set_caption(self, caption: str) -> None:
        box = self._caption_box()
        if not box.wait(timeout=15):
            raise StepError("Không thấy ô mô tả thước phim")
        box.click()
        human_pause(0.4, 0.9)
        self.d.clipboard = caption.rstrip() + " "
        self.d.jsonrpc.pasteClipboard()
        human_pause()
        self.d.press("back")  # ẩn bàn phím
        human_pause(0.5, 1.0)
        self.check_caption(caption)

    def check_caption(self, caption: str) -> None:
        box = self._caption_box()
        got = (box.get_text() if box.exists else "") or ""
        if _norm(got) != _norm(caption):
            raise StepError(f"Mô tả không khớp. Mong muốn {caption!r}, thực tế {got!r}")

    def wait_upload(self, timeout: float = 420) -> None:
        """Ở lại Bảng feed cho tới khi hết thanh 'Đang đăng...' (Facebook chỉ tải lên khi app đang mở)."""
        self.to_main(self._is_main, max_back=8)
        home = self.d(descriptionStartsWith="Trang chủ, Tab", packageName=self.pkg)
        if home.exists:
            home.click()
            human_pause(2.0, 3.0)
        banner = self.d(descriptionMatches=r"^Đang (đăng|tải).*", packageName=self.pkg)
        # Thẻ "Lỗi khi tải lên. Đang thử lại…" của các lần trước có thể vẫn còn trên feed -> chỉ tính thẻ mới.
        err = self.d(descriptionStartsWith="Lỗi khi tải lên", packageName=self.pkg)
        old_errors = err.count

        def check_error():
            if err.count > old_errors:
                shot = self.snapshot("fb_upload_error")
                raise StepError(f"Facebook báo lỗi khi tải lên ({err.info.get('contentDescription')!r}) — "
                                f"Facebook không nhận video này, xem {shot}")

        if banner.wait(timeout=15):
            log.info("Facebook đang tải thước phim lên…")
            end = time.time() + timeout
            while banner.exists and time.time() < end:
                check_error()
                time.sleep(5)
            if banner.exists:
                log.warning("Sau %ds Facebook vẫn đang tải lên", timeout)
        human_pause(3.0, 5.0)
        check_error()

    def run(self, job: PostJob) -> PostResult:
        self.pressed_publish = False
        if job.ai_label:
            raise StepError(f"Chưa hỗ trợ bật nhãn AI trên {self.app.name}")
        if job.account and job.check_account:
            self.switch_account(job.account)
        elif job.account:
            log.info("%s chỉ có tài khoản %s: bỏ qua bước kiểm tra tài khoản", self.app.name, job.account)

        remote = self.push_video(job.video, job.device_video)
        uri = self.media_uri(remote)
        self.open_reel_creator()
        log.info("Đã mở màn Tạo thước phim")
        self.pick_video(remote, uri)
        self.to_settings()
        human_pause(1.0, 2.0)

        self.set_caption(job.caption)
        log.info("Đã điền mô tả")
        if job.visibility:
            self.set_visibility(job.visibility)
            log.info("Đã đặt đối tượng: %s", FB_AUDIENCE[job.visibility])
        self.check_caption(job.caption)

        if job.mode == "stop":
            shot = self.snapshot("fb_ready")
            log.info("Dừng trước khi đăng. Ảnh màn hình: %s", shot)
            return PostResult("ready", shot, remote)

        btn = self._button("Chia sẻ ngay" if job.mode == "post" else "Lưu làm bản nháp")
        if not btn.exists:
            raise StepError("Không thấy nút " + ("Chia sẻ ngay" if job.mode == "post" else "Lưu làm bản nháp"))
        human_pause()
        self.pressed_publish = True
        btn.click()
        log.info("Đã bấm %s", "Chia sẻ ngay" if job.mode == "post" else "Lưu làm bản nháp")

        end = time.time() + 40
        while self._button("Chia sẻ ngay").exists:
            human_pause(1.0, 1.5)
            self.dismiss_popups()
            if time.time() > end:
                shot = self.snapshot("fb_stuck")
                raise StepError(f"Vẫn ở màn cài đặt thước phim sau 40s, xem {shot}")
        human_pause(1.5, 2.5)
        shot = self.snapshot(f"fb_{job.mode}_done")
        if job.mode == "draft":
            log.info("Đã lưu bản nháp thước phim")
            return PostResult("drafted", shot, remote)

        self.wait_upload()
        if not job.verify:
            return PostResult("posted", self.snapshot("fb_posted"), remote)
        ok, detail, shot = self.verify_post(job.caption, job.visibility)
        if ok:
            log.info("Đã xác nhận bài trên trang cá nhân: %s", detail)
            if job.cleanup:
                self.delete_remote(uri, remote)
            return PostResult("verified", shot, remote, detail)
        log.warning("Chưa thấy bài trên trang cá nhân: %s", detail)
        return PostResult("unverified", shot, remote, detail)

    # ---------- trang cá nhân ----------
    def _profile_tab(self):
        return self.d(descriptionStartsWith="Trang cá nhân, Tab", packageName=self.pkg)

    def _is_main(self) -> bool:
        # Màn soạn bài dở (vd. lần chạy "dừng trước khi đăng") hỏi "Bỏ thay đổi?" khi back: bỏ bài nháp đó.
        discard = self.d(text="BỎ", resourceIdMatches=r".*:id/button1$", packageName=self.pkg)
        if discard.exists:
            log.info("Bỏ bài đang soạn dở trong Facebook")
            discard.click()
            human_pause(1.0, 1.5)
        return self._profile_tab().exists

    def go_profile(self) -> None:
        self.to_main(self._is_main, max_back=8)
        self._profile_tab().click()
        human_pause(2.0, 3.0)
        if not self._switcher_btn().wait(timeout=10):
            # bấm tab đang mở thì Facebook cuộn lên đầu; bấm lần nữa cho chắc
            self._profile_tab().click()
            if not self._switcher_btn().wait(timeout=8):
                raise StepError("Không mở được trang cá nhân Facebook")

    def _switcher_btn(self):
        # Nhãn đổi theo bản Facebook / có thông báo chưa đọc hay không:
        # "Hãy mở công cụ chuyển trang cá nhân", "Mở công cụ chuyển trang cá nhân, thông báo chưa đọc".
        return self.d(descriptionMatches=r"^(Hãy m|M)ở công cụ chuyển trang cá nhân.*",
                      clickable=True, packageName=self.pkg)

    def current_account(self) -> str:
        self.go_profile()
        sw = self._switcher_btn().info["bounds"]
        mid = (sw["top"] + sw["bottom"]) // 2
        # Tên trang cá nhân: nút có chữ cùng hàng với nút chuyển trang cá nhân.
        for el in self.d(className="android.widget.Button", packageName=self.pkg):
            t = (el.info.get("text") or "").strip()
            b = el.info["bounds"]
            if t and b["top"] - 40 <= mid <= b["bottom"] + 40 and b["right"] < sw["left"]:
                return t
        raise StepError("Không đọc được tên trang cá nhân Facebook")

    def _switcher_rows(self) -> dict[str, tuple[int, int]]:
        root = etree.fromstring(self.d.dump_hierarchy(compressed=False).encode())
        rows: dict[str, tuple[int, int]] = {}
        for n in root.iter("node"):
            if n.get("package") != self.pkg or n.get("clickable") != "true":
                continue
            desc = (n.get("content-desc") or "").strip()
            if desc in ("Tạo Trang Facebook", "Tài khoản khác", "Thêm WhatsApp", "Đi đến Trung tâm tài khoản"):
                break   # hết danh sách trang cá nhân / Trang của tài khoản này
            if not desc or not n.get("class", "").endswith("ViewGroup"):
                continue
            name = next(((c.get("text") or "").strip() for c in n.iter("node") if (c.get("text") or "").strip()), "")
            if name:
                x1, y1, x2, y2 = map(int, re.findall(r"\d+", n.get("bounds")))
                rows.setdefault(name, ((x1 + x2) // 2, (y1 + y2) // 2))
        return rows

    def _open_switcher(self) -> dict[str, tuple[int, int]]:
        self.go_profile()
        self._switcher_btn().click()
        end = time.time() + 10
        while time.time() < end:
            rows = self._switcher_rows()
            if rows:
                return rows
            time.sleep(0.8)
        raise StepError("Không mở được công cụ chuyển trang cá nhân")

    def list_accounts(self) -> tuple[list[str], str]:
        current = self.current_account()
        rows = self._open_switcher()
        self.d.press("back")
        human_pause(0.6, 1.0)
        return list(rows), current

    def switch_account(self, name: str) -> None:
        if self.current_account() == name:
            log.info("Facebook đang dùng sẵn %s", name)
            return
        rows = self._open_switcher()
        if name not in rows:
            self.d.press("back")
            raise StepError(f"'{name}' không có trong công cụ chuyển trang cá nhân Facebook")
        self.d.click(*rows[name])
        log.info("Facebook chuyển sang %s", name)
        human_pause(6.0, 8.0)
        self.dismiss_popups()
        now = self.current_account()
        if now != name:
            raise StepError(f"Chuyển trang cá nhân thất bại: đang là {now!r}, cần {name!r}")

    # ---------- kiểm tra sau khi đăng ----------
    def _reels_tab(self):
        return self.d(descriptionStartsWith="Reels,", className="android.widget.TabWidget", packageName=self.pkg)

    def _find_caption_on_screen(self, caption: str) -> str | None:
        root = etree.fromstring(self.d.dump_hierarchy(compressed=False).encode())
        for n in root.iter("node"):
            if n.get("package") != self.pkg:
                continue
            for v in (n.get("text"), n.get("content-desc")):
                if v and loose_match(v, caption):
                    return v
        return None

    def _reel_tiles(self) -> list[tuple[int, int]]:
        """Ô thước phim trong tab Reels: phần tử bấm được, gần vuông-đứng, nằm dưới hàng tab."""
        tab = self._reels_tab()
        top = tab.info["bounds"]["bottom"] if tab.exists else 0
        root = etree.fromstring(self.d.dump_hierarchy(compressed=False).encode())
        tiles = []
        for n in root.iter("node"):
            if n.get("package") != self.pkg or n.get("clickable") != "true":
                continue
            # Ô "Tạo thước phim" đứng đầu lưới khi Trang/trang cá nhân đã có thước phim -> bỏ qua
            if any("Tạo thước phim" in (c.get("content-desc") or c.get("text") or "") for c in n.iter("node")):
                continue
            x1, y1, x2, y2 = map(int, re.findall(r"\d+", n.get("bounds")))
            w, h = x2 - x1, y2 - y1
            if y1 > top + 60 and 150 <= w <= 800 and h >= w * 1.2:
                tiles.append((y1, x1, (x1 + x2) // 2, (y1 + y2) // 2))
        return [(x, y) for _, _, x, y in sorted(tiles)]

    def verify_post(self, caption: str, visibility: str | None,
                    timeout: float = 240) -> tuple[bool, str, Path]:
        """Trang cá nhân -> tab Reels -> thước phim mới nhất có đúng mô tả."""
        end = time.time() + timeout
        seen = ""
        while True:
            self.go_profile()
            for _ in range(6):
                if self._reels_tab().exists:
                    break
                w, h = self.d.window_size()
                self.d.swipe(w // 2, int(h * 0.75), w // 2, int(h * 0.35), 0.4)
                human_pause(1.0, 1.5)
            if not self._reels_tab().exists:
                raise StepError("Không thấy tab Reels trên trang cá nhân")
            self._reels_tab().click()
            human_pause(2.5, 3.5)
            w, h = self.d.window_size()
            tab = self._reels_tab()
            tab_y = tab.info["bounds"]["top"] if tab.exists else 0
            if tab_y > h * 0.4:   # đưa lưới thước phim lên giữa màn hình
                self.d.swipe(w // 2, int(h * 0.8), w // 2, int(h * 0.8) - (tab_y - int(h * 0.15)), 0.5)
                human_pause(1.5, 2.0)
            hit = self._find_caption_on_screen(caption)
            if hit:
                return True, f"thấy ở tab Reels: {hit[:80]!r}", self.snapshot("fb_verified")
            tiles = self._reel_tiles()
            if tiles:
                self.d.click(*tiles[0])
                human_pause(3.0, 4.0)
                hit = self._find_caption_on_screen(caption)
                if hit:
                    shot = self.snapshot("fb_verified")
                    self.d.press("back")
                    return True, f"thước phim mới nhất có đúng mô tả: {hit[:80]!r}", shot
                seen = "ô đầu tab Reels không có mô tả khớp"
                self.d.press("back")
                human_pause(1.0, 1.5)
            else:
                seen = "tab Reels chưa có thước phim nào"
            if time.time() > end:
                break
            log.info("Chưa thấy thước phim (có thể đang tải lên), thử lại sau 20s")
            time.sleep(20)
        return False, f"sau {timeout:.0f}s: {seen}", self.snapshot("fb_unverified")


# ---------------------------------------------------------------------------
# YouTube
# ---------------------------------------------------------------------------

YT_VIS = {"public": "Công khai", "friends": "Không công khai", "private": "Riêng tư"}
YT_TITLE_MAX = 100
PICKER_RE = re.compile(r"(\d{1,2}):(\d{2})\s+(?:với|có)\s+thời lượng\s+(\d+):(\d{2})")


def yt_title(caption: str) -> tuple[str, str]:
    """(tiêu đề, mô tả). Tiêu đề tối đa 100 ký tự, 1 dòng; caption dài/nhiều dòng -> cả caption vào mô tả."""
    first = _norm(caption.splitlines()[0] if caption.strip() else "")
    if len(first) <= YT_TITLE_MAX and "\n" not in caption.strip():
        return first, ""
    title = first if len(first) <= YT_TITLE_MAX else first[:YT_TITLE_MAX - 1].rsplit(" ", 1)[0] + "…"
    return title, caption.strip()


class YouTubePoster(_Base):
    """YouTube: video dọc ngắn thành Shorts. Quyền xem: công khai / không công khai / riêng tư
    (lệnh "friends" = không công khai). Tài khoản = handle kênh (không có @)."""

    APP = "youtube"

    # ---------- màn hình chính ----------
    def _nav(self, label: str):
        return self.d(description=label, className="android.widget.Button", packageName=self.pkg)

    def _is_main(self) -> bool:
        # Video đang soạn dở (vd. lần chạy "dừng trước khi tải lên") hỏi bỏ thay đổi khi back: đồng ý bỏ.
        title = self.d(resourceIdMatches=r".*:id/alertTitle$", packageName=self.pkg)
        if title.exists and nfc(title.get_text()) in ("Hủy thay đổi?", "Bạn muốn xóa nội dung chỉnh sửa?"):
            log.info("Bỏ video đang soạn dở trong YouTube")
            self.d(resourceIdMatches=r".*:id/button1$", packageName=self.pkg).click()
            human_pause(1.0, 1.5)
        return self._nav("Tạo").exists and self._nav("Bạn").exists

    def go_main(self) -> None:
        self.to_main(self._is_main, max_back=10)

    # ---------- chọn video ----------
    def pick_from_gallery(self, remote: str, uri: str) -> None:
        self.go_main()
        self._nav("Tạo").click()
        human_pause(2.0, 3.0)
        gallery = self.d(resourceIdMatches=r".*:id/select_from_gallery_button$")
        end = time.time() + 20
        while not gallery.exists:
            if not self.check_permission_dialog_soft():
                self.dismiss_popups()
            if time.time() > end:
                raise StepError("Không thấy nút 'Chọn từ thư viện' của YouTube")
            time.sleep(0.8)
        gallery.click()
        log.info("Mở bộ chọn ảnh của hệ thống")

        taken, dur = self._video_meta(remote, uri)
        want = {taken.strftime("%H:%M"), datetime.fromtimestamp(taken.timestamp() + 60).strftime("%H:%M")}
        item = None
        end = time.time() + 20
        while item is None and time.time() < end:
            for el in self.d(descriptionStartsWith="Video được quay lúc"):
                m = PICKER_RE.search(el.info.get("contentDescription") or "")
                if m and f"{int(m[1]):02d}:{m[2]}" in want and abs(int(m[3]) * 60 + int(m[4]) - dur) <= 1:
                    item = el
                    break
            time.sleep(0.8)
        if item is None:
            raise StepError(f"Không thấy video vừa đẩy lên ({taken:%H:%M}, {dur}s) trong bộ chọn ảnh")
        item.click()
        human_pause(1.0, 1.5)
        done = self.d(text="Xong", packageName="com.google.android.photopicker")
        if done.wait(timeout=6):   # bộ chọn nhiều mục: phải bấm Xong
            done.click()
        log.info("Đã chọn video %s trong bộ chọn ảnh", taken.strftime("%H:%M"))

    # ---------- tới màn "Thêm chi tiết" ----------
    def _upload_btn(self):
        return self.d(resourceIdMatches=r".*:id/upload_bottom_button$")

    def to_details(self) -> None:
        end = time.time() + 90
        while time.time() < end:
            if self._upload_btn().exists:
                return
            for rid in ("shorts_trim_finish_trim_button", "shorts_post_bottom_button"):
                el = self.d(resourceIdMatches=rf".*:id/{rid}$")
                if el.exists and el.info.get("enabled", True):
                    human_pause(1.0, 2.0)   # để video load xong
                    el.click()
                    log.info("Bấm Tiếp theo (%s)", rid)
                    human_pause(2.0, 3.0)
                    break
            else:
                nxt = self.d(text="Tiếp", className="android.widget.Button", packageName=self.pkg)
                if nxt.exists:
                    nxt.click()
                    human_pause(2.0, 3.0)
                self.check_permission_dialog_soft()
                time.sleep(1.0)
        raise StepError("Không tới được màn 'Thêm chi tiết' của YouTube")

    # ---------- chi tiết ----------
    def _title_box(self):
        return self.d(className="android.widget.EditText", packageName=self.pkg)

    def set_title(self, title: str) -> None:
        box = self._title_box()
        if not box.wait(timeout=10):
            raise StepError("Không thấy ô tiêu đề")
        box.click()
        human_pause(0.4, 0.9)
        self.d.clipboard = title
        self.d.jsonrpc.pasteClipboard()
        human_pause()
        self.d.press("back")
        human_pause(0.5, 1.0)
        self.check_title(title)

    def check_title(self, title: str) -> None:
        got = self._title_box().get_text() if self._title_box().exists else ""
        if _norm(got or "") != _norm(title):
            raise StepError(f"Tiêu đề không khớp. Mong muốn {title!r}, thực tế {got!r}")

    def _ocr_value(self, label: str, boxes=None) -> tuple[str, tuple[int, int]] | None:
        """Giá trị (dòng ngay dưới nhãn) của một hàng trên màn 'Thêm chi tiết', kèm toạ độ để bấm."""
        boxes = boxes if boxes is not None else self.ocr_screen()
        for i, (y, x, w, h, t) in enumerate(boxes):
            if ocr_same(t, label):
                below = [b for b in boxes[i + 1:] if 0 < b[0] - y < h * 3 and abs(b[1] - x) < 40]
                if below:
                    by, bx, bw, bh, bt = below[0]
                    return bt.strip(), (bx + bw // 2, by + bh // 2)
        return None

    def _ocr_tap(self, label: str, exact: bool = True, timeout: float = 8) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            for y, x, w, h, t in self.ocr_screen():
                if ocr_same(t, label) if exact else ocr_starts(t, label):
                    self.d.click(x + w // 2, y + h // 2)
                    return True
            time.sleep(1.0)
        return False

    def _back_to_details(self) -> None:
        back = self.desc("Quay lại", packageName=self.pkg)
        if back.exists:
            back.click()
        else:
            self.d.press("back")
        if not self._upload_btn().wait(timeout=8):
            raise StepError("Không quay lại được màn 'Thêm chi tiết'")
        human_pause(0.8, 1.2)

    def set_visibility(self, visibility: str) -> None:
        want = YT_VIS[visibility]
        cur = self._ocr_value("Chế độ hiển thị")
        if cur is None:
            raise StepError("Không đọc được hàng 'Chế độ hiển thị' (OCR)")
        if ocr_same(cur[0], want):
            log.info("Chế độ hiển thị đã là %s", want)
            return
        self.d.click(*cur[1])
        human_pause(1.5, 2.0)
        if not self._ocr_tap(want):
            raise StepError(f"Không thấy lựa chọn '{want}' (OCR)")
        human_pause(1.0, 1.5)
        self._back_to_details()
        cur = self._ocr_value("Chế độ hiển thị")
        if cur is None or not ocr_same(cur[0], want):
            raise StepError(f"Chế độ hiển thị sau khi chọn là {cur and cur[0]!r}, cần {want!r}")

    def set_not_for_kids(self) -> None:
        """Đối tượng người xem: luôn 'Không, đây không phải nội dung dành cho trẻ em' (bắt buộc chọn)."""
        cur = self._ocr_value("Đối tượng người xem")
        if cur is not None and ocr_starts(cur[0], "Không, đây không phải"):
            return
        if cur is None:
            raise StepError("Không đọc được hàng 'Đối tượng người xem' (OCR)")
        self.d.click(*cur[1])
        human_pause(1.5, 2.0)
        if not self._ocr_tap("Không, đây không phải", exact=False):
            raise StepError("Không thấy lựa chọn 'Không, đây không phải nội dung dành cho trẻ em'")
        human_pause(1.0, 1.5)
        self._back_to_details()
        cur = self._ocr_value("Đối tượng người xem")
        if cur is None or not ocr_starts(cur[0], "Không, đây không phải"):
            raise StepError(f"Đối tượng người xem là {cur and cur[0]!r}")

    def set_description(self, text: str) -> None:
        if not self._ocr_value("Thêm nội dung mô tả"):
            more = self.desc("Hiện thêm", packageName=self.pkg)
            if more.exists:
                more.click()
                human_pause(1.0, 1.5)
        if not self._ocr_tap("Thêm nội dung mô tả"):
            raise StepError("Không thấy hàng 'Thêm nội dung mô tả'")
        box = self.d(className="android.widget.EditText", packageName=self.pkg)
        if not box.wait(timeout=8):
            raise StepError("Không thấy ô mô tả")
        box.click()
        self.d.clipboard = text
        self.d.jsonrpc.pasteClipboard()
        human_pause()
        got = box.get_text() or ""
        if _norm(got) != _norm(text):
            raise StepError(f"Mô tả không khớp: {got[:60]!r}")
        self.d.press("back")   # ẩn bàn phím
        human_pause(0.5, 0.8)
        self._back_to_details()

    def run(self, job: PostJob) -> PostResult:
        self.pressed_publish = False
        if job.ai_label:
            raise StepError(f"Chưa hỗ trợ bật nhãn AI trên {self.app.name}")
        if job.mode == "draft":
            raise StepError("YouTube không có lưu nháp khi đăng từ máy — chọn 'Đăng bài'")
        if job.account and job.check_account:
            self.switch_account(job.account)
        elif job.account:
            log.info("%s chỉ có tài khoản %s: bỏ qua bước kiểm tra tài khoản", self.app.name, job.account)
        title, description = yt_title(job.caption)
        if not title:
            raise StepError("YouTube cần tiêu đề: caption đang trống")

        remote = self.push_video(job.video, job.device_video)
        uri = self.media_uri(remote)
        self.pick_from_gallery(remote, uri)
        self.to_details()
        human_pause(1.0, 2.0)
        log.info("Tới màn Thêm chi tiết")

        self.set_title(title)
        log.info("Đã điền tiêu đề")
        if description:
            self.set_description(description)
            log.info("Đã điền mô tả")
        if job.visibility:
            self.set_visibility(job.visibility)
            log.info("Đã đặt chế độ hiển thị: %s", YT_VIS[job.visibility])
        self.set_not_for_kids()
        self.check_title(title)

        if job.mode == "stop":
            shot = self.snapshot("yt_ready")
            log.info("Dừng trước khi tải lên. Ảnh màn hình: %s", shot)
            return PostResult("ready", shot, remote)

        btn = self._upload_btn()
        label = btn.get_text()
        human_pause()
        self.pressed_publish = True
        btn.click()
        log.info("Đã bấm %s", label)
        if not self.wait_any({"gone": lambda: not self._upload_btn().exists}, 40):
            shot = self.snapshot("yt_stuck")
            raise StepError(f"Vẫn ở màn Thêm chi tiết sau 40s, xem {shot}")
        human_pause(2.0, 3.0)
        shot = self.snapshot("yt_done")
        log.info("YouTube đã nhận video, đang tải lên")

        if not job.verify:
            return PostResult("posted", shot, remote)
        ok, detail, shot = self.verify_post(title, job.visibility)
        if ok:
            log.info("Đã xác nhận trên kênh: %s", detail)
            if job.cleanup:
                self.delete_remote(uri, remote)
            return PostResult("verified", shot, remote, detail)
        log.warning("Chưa thấy video trên kênh: %s", detail)
        return PostResult("unverified", shot, remote, detail)

    # ---------- kiểm tra trên kênh ----------
    def open_your_videos(self) -> None:
        self.go_main()
        self._nav("Bạn").click()
        human_pause(2.0, 3.0)
        target = self.d(descriptionContains="Video của bạn", packageName=self.pkg)
        for _ in range(8):
            if target.exists:
                break
            w, h = self.d.window_size()
            self.d.swipe(w // 2, int(h * 0.75), w // 2, int(h * 0.3), 0.4)
            human_pause(1.0, 1.5)
        if not target.exists:
            raise StepError("Không thấy mục 'Video của bạn' trong tab Bạn")
        target.click()
        human_pause(3.0, 4.0)

    def verify_post(self, title: str, visibility: str | None,
                    timeout: float = 240) -> tuple[bool, str, Path]:
        """Kênh -> tab Shorts (rồi Video) -> lọc theo chế độ hiển thị -> ô đầu có đúng tiêu đề."""
        chip = YT_VIS.get(visibility or "", "Mới nhất")
        end = time.time() + timeout
        seen: list[str] = []
        while True:
            self.open_your_videos()
            for tab in ("Shorts", "Video"):
                t = self.d(description=tab, resourceIdMatches=r".*:id/tabs_bar_text_tab_view$")
                if not t.exists:
                    continue
                t.click()
                human_pause(2.0, 2.5)
                c = self.desc(chip, clickable=True, packageName=self.pkg)
                if c.exists:
                    c.click()
                    human_pause(2.0, 3.0)
                for el in self.d(className="android.view.ViewGroup", clickable=True, packageName=self.pkg):
                    d = nfc(el.info.get("contentDescription") or "")
                    if "lượt xem" not in d and "Đang" not in d:
                        continue
                    name = d.rsplit(",", 1)[0]
                    seen.append(name)
                    if loose_match(name, title, min_len=8):
                        return True, f"thấy ở tab {tab} ({chip}): {name!r}", self.snapshot("yt_verified")
            if time.time() > end:
                break
            log.info("Chưa thấy video trên kênh (có thể đang xử lý), thử lại sau 20s")
            time.sleep(20)
        return False, f"sau {timeout:.0f}s không thấy; các ô: {seen[-6:]}", self.snapshot("yt_unverified")

    # ---------- tài khoản ----------
    def _open_switcher(self) -> None:
        self.go_main()
        self._nav("Bạn").click()
        human_pause(2.0, 3.0)
        acc = self.desc("Tài khoản", packageName=self.pkg)
        if not acc.wait(timeout=10):
            raise StepError("Không thấy nút Tài khoản trong tab Bạn")
        acc.click()
        handle = self.d(resourceIdMatches=r".*:id/channel_handle$")
        sheet = self.d(resourceIdMatches=r".*:id/contextual_sheet_elements_recycler_view$", packageName=self.pkg)
        end = time.time() + 15
        while time.time() < end and not handle.exists:
            if sheet.exists:
                self._manage_from_sheet()
                break
            time.sleep(0.5)
        if not handle.wait(timeout=15):
            raise StepError("Không tải được danh sách tài khoản YouTube")
        human_pause(1.0, 1.5)

    @staticmethod
    def _sheet_manage_row(xml: str) -> tuple[int, int] | None:
        """Toạ độ hàng "Quản lý tài khoản" trong menu "Chuyển đổi tài khoản" kiểu mới (YouTube 21.50, Redmi
        Redmi Note 10S 13/12/2026). Menu không có chữ nào trong cây giao diện (chữ vẽ thành hình), nên đếm hàng:
        các hàng tài khoản, một vạch ngăn (không bấm được), rồi các hàng lệnh "Thêm tài khoản", "Thêm tài khoản trẻ em",
        "Quản lý tài khoản", "Bật chế độ ẩn danh". Lấy hàng lệnh áp chót; ít hơn 3 hàng lệnh thì không đoán (None)."""
        root = etree.fromstring(xml.encode())
        for rv in root.iter("node"):
            if not rv.get("resource-id", "").endswith(":id/contextual_sheet_elements_recycler_view"):
                continue
            rows = list(rv)
            sep = next((i for i, n in enumerate(rows) if i and n.get("clickable") != "true"
                        and any(r.get("clickable") == "true" for r in rows[:i])), None)
            if sep is None:
                return None
            actions = [n for n in rows[sep + 1:] if n.get("clickable") == "true"]
            if len(actions) < 3:
                return None
            x1, y1, x2, y2 = map(int, re.findall(r"\d+", actions[-2].get("bounds")))
            return (x1 + x2) // 2, (y1 + y2) // 2
        return None

    def _manage_from_sheet(self) -> None:
        """Từ menu tài khoản kiểu mới mở màn "Tài khoản" kiểu cũ (có handle kênh) qua hàng "Quản lý tài khoản"."""
        human_pause(1.0, 1.5)
        pos = self._sheet_manage_row(self.d.dump_hierarchy(compressed=False))
        if pos is None:
            self.d.press("back")
            raise StepError("Menu tài khoản YouTube kiểu mới: không nhận ra hàng Quản lý tài khoản")
        log.info("YouTube hiện menu tài khoản kiểu mới: mở Quản lý tài khoản để đọc handle kênh")
        self.d.click(*pos)
        if not self.d(resourceIdMatches=r".*:id/account_list$", packageName=self.pkg).wait(timeout=10):
            self.d.press("back")
            raise StepError("Bấm Quản lý tài khoản trong menu YouTube nhưng không mở ra danh sách kênh")

    def _switcher_rows(self) -> tuple[dict[str, tuple[int, int]], str]:
        """{handle: toạ độ}, handle đang chọn. Bỏ kênh đã xoá và tài khoản YouTube Kids."""
        root = etree.fromstring(self.d.dump_hierarchy(compressed=False).encode())
        rows: dict[str, tuple[int, int]] = {}
        current = ""
        for n in root.iter("node"):
            if n.get("package") != self.pkg or n.get("clickable") != "true":
                continue
            kids = {c.get("resource-id", "").rsplit("/", 1)[-1]: (c.get("text") or "").strip() for c in n.iter("node")}
            handle = kids.get("channel_handle", "")
            if not handle.startswith("@") or "Đã xoá kênh" in kids.get("byline", ""):
                continue
            x1, y1, x2, y2 = map(int, re.findall(r"\d+", n.get("bounds")))
            rows[handle[1:]] = ((x1 + x2) // 2, (y1 + y2) // 2)
            if nfc(n.get("content-desc") or "").startswith("Tài khoản đã chọn"):
                current = handle[1:]
        return rows, current

    def _close_switcher(self) -> None:
        self.d.press("back")
        human_pause(0.8, 1.2)

    def current_account(self) -> str:
        self._open_switcher()
        _, current = self._switcher_rows()
        self._close_switcher()
        if not current:
            raise StepError("Không đọc được kênh YouTube đang dùng")
        return current

    def list_accounts(self) -> tuple[list[str], str]:
        self._open_switcher()
        rows, current = self._switcher_rows()
        self._close_switcher()
        return list(rows), current

    def switch_account(self, handle: str) -> None:
        handle = handle.lstrip("@")
        self._open_switcher()
        rows, current = self._switcher_rows()
        if current == handle:
            self._close_switcher()
            log.info("YouTube đang dùng sẵn kênh @%s", handle)
            return
        if handle not in rows:
            self._close_switcher()
            raise StepError(f"Kênh @{handle} không có trong danh sách tài khoản YouTube trên máy")
        self.d.click(*rows[handle])
        log.info("YouTube chuyển sang kênh @%s", handle)
        human_pause(5.0, 7.0)
        now = self.current_account()
        if now != handle:
            raise StepError(f"Chuyển kênh thất bại: đang là @{now}, cần @{handle}")
