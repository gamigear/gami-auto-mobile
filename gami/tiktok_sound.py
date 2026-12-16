"""Nhạc thay âm gốc trong màn chỉnh sửa của TikTok / TikTok Studio (Android), và đọc danh sách nhạc
"Yêu thích" / "Gần đây" của tài khoản.

Màn chỉnh sửa (sau khi chia sẻ video vào app, trước khi bấm "Tiếp"), khảo sát trên TikTok com.ss.android.ugc.trill
ở Fold3 ngày 05/11/2026:
- Chữ "Thêm âm thanh" ở đầu màn (id tv_top_text) mở bảng nhạc (cửa sổ riêng, desc "Trang tính dưới cùng").
- Bảng nhạc có tab Hot · Gợi ý · Yêu thích · Gần đây; mỗi dòng có `title`, `tv_author` ("Tác giả · ‎Bài đăng của 401")
  và `tv_music_duration_and_post` (" · 2:19"). Yêu thích trống thì ghi "Chưa có mục yêu thích nào".
- MỞ BẢNG LÀ TIKTOK TỰ GẮN BÀI ĐẦU CỦA "GỢI Ý" (bài đó vào luôn "Gần đây"). Vì vậy chỉ mở bảng khi bài có chọn nhạc,
  và sau khi đóng bảng luôn đọc lại tên nhạc ở đầu màn: phải đúng bài đã chọn, không thì không đăng.
- "Âm lượng" ở chân bảng mở 2 thanh trượt (Gốc ở trên, Âm thanh ở dưới), thang 0–200, 100 = như cũ; chạm vào rãnh
  là đặt giá trị; "Xong" quay về bảng.

TikTok Studio (com.ss.android.tt.creator, Fold3 07/11/2026) có bảng nhạc giống hệt, nhưng id bị làm rối và đổi theo
bản app: chữ đầu màn là `q2i` (cạnh ảnh desc "Nhạc" trong cùng khung), tác giả `pi7`, thời lượng `pt7`; chỉ `title`
còn giữ tên. Vì vậy dòng nhạc nhận theo cấu trúc (tên `title` + chữ thời lượng "· 0:31" trong cùng khung), chữ đầu màn
nhận theo ảnh "Nhạc". Gần đây trống ở Studio ghi "Âm thanh bạn sử dụng gần đây sẽ xuất hiện tại đây".
Mọi thao tác ở đây đọc cây giao diện (dump) rồi chạm theo toạ độ, để test được bằng màn hình giả.
"""

from __future__ import annotations

import logging
import re
import time
import unicodedata
from dataclasses import dataclass

from lxml import etree

from .tiktok import StepError, human_pause

log = logging.getLogger("gami.tiktok_sound")

# App có bảng "Thêm âm thanh" ở màn chỉnh sửa (Lite và iPhone chưa làm).
SOUND_APPS = {"tiktok", "studio", "tiktok_island", "studio_island", "tiktok_xspace", "studio_xspace"}

TABS = ("favorites", "recent")
TAB_TEXT = {"favorites": ["Yêu thích", "Favorites"], "recent": ["Gần đây", "Recent", "Recently used"]}
TAB_NAME = {"favorites": "Yêu thích", "recent": "Gần đây"}
ADD_SOUND = ["Thêm âm thanh", "Add sound"]
NEXT = ["Tiếp", "Next"]
VOLUME = ["Âm lượng", "Volume"]
DONE = ["Xong", "Done"]
EMPTY_PREFIX = ("Chưa có", "No ", "Âm thanh bạn sử dụng gần đây", "Sounds you")   # "Chưa có mục yêu thích nào"
SHEET_DESC = ["Trang tính dưới cùng", "Bottom sheet"]
MUSIC_ICON = ["Nhạc", "Music"]          # ảnh nốt nhạc cạnh chữ "Thêm âm thanh" / tên nhạc ở đầu màn chỉnh sửa
DURATION_RE = re.compile(r"^(?:·\s*)?\d+:\d{2}\b")   # " · 2:19" (đã clean: "· 2:19")

MAX_SCROLLS = 12        # mỗi tab đọc tối đa ~12 lần cuộn (≈ 60–80 bài)
MAX_ITEMS = 100
VOL_TOLERANCE = 3       # chạm vào rãnh lệch 1–2 đơn vị (chạm 25% ra 48)


class SoundError(StepError):
    """Lỗi chọn nhạc mà thử lại cũng vậy (không thấy nhạc, TikTok tự gắn nhạc khác): báo ngay, không thử lại."""
    retry = False


@dataclass
class SoundRow:
    title: str
    author: str
    duration: str
    bounds: tuple[int, int, int, int]           # cả dòng
    title_bounds: tuple[int, int, int, int]     # chữ tên nhạc: chạm vào đây (đầu kia của dòng là nút Cắt / Yêu thích)

    @property
    def key(self) -> tuple[str, str, str]:
        """Cùng tên + tác giả vẫn có thể là 2 nhạc khác nhau (Studio 07/11: 2 bài "Chú Đại Bi" của LKT Media, 1:12 và
        0:59) nên phân biệt cả thời lượng."""
        return (*key(self.title, self.author), self.duration)

    def is_(self, want: dict, strict: bool = True) -> bool:
        """Có phải nhạc `want` không. strict: thời lượng cũng phải khớp (khi cả hai bên có thời lượng)."""
        if key(self.title, self.author) != key(want.get("title", ""), want.get("author", "")):
            return False
        return not strict or not self.duration or not want.get("duration") or self.duration == want["duration"]

    @property
    def center(self) -> tuple[int, int]:
        return _center(self.title_bounds)

    def as_dict(self) -> dict:
        return {"title": self.title, "author": self.author, "duration": self.duration}


def clean(text: str) -> str:
    """Bỏ ký tự vô hình (TikTok chèn U+200E trước "Bài đăng của…"), gộp khoảng trắng."""
    text = re.sub(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]", "", unicodedata.normalize("NFC", text or ""))
    return re.sub(r"\s+", " ", text).strip()


def key(title: str, author: str) -> tuple[str, str]:
    return clean(title).casefold(), clean(author).casefold()


def split_author(text: str) -> str:
    """'Lan Ngọc Diệp · ‎Bài đăng của 401' -> 'Lan Ngọc Diệp' (số bài đăng đổi theo ngày, không dùng để so).
    Studio thêm mũi tên sang trang tác giả: 'Camillia > · ‎Bài đăng của 12.7K' -> 'Camillia'."""
    return re.sub(r"\s*[>›]$", "", clean(re.split(r"\s+·\s+", clean(text), maxsplit=1)[0]))


def clean_duration(text: str) -> str:
    m = re.search(r"\d+:\d{2}", text or "")
    return m.group(0) if m else ""


def _bounds(s: str | None) -> tuple[int, int, int, int]:
    m = re.findall(r"-?\d+", s or "")
    return tuple(int(x) for x in m[:4]) if len(m) >= 4 else (0, 0, 0, 0)


def _center(b: tuple[int, int, int, int]) -> tuple[int, int]:
    return (b[0] + b[2]) // 2, (b[1] + b[3]) // 2


def _rid(n) -> str:
    return (n.get("resource-id") or "").rsplit("/", 1)[-1]


def _nodes(xml: str, pkg: str):
    root = etree.fromstring(xml.encode("utf-8"))
    return root, [n for n in root.iter("node") if n.get("package") == pkg]


def _is_duration(n) -> bool:
    return _rid(n).startswith("tv_music_duration") or bool(DURATION_RE.match(clean(n.get("text"))))


def sheet_rows(xml: str, pkg: str) -> list[SoundRow]:
    """Các dòng nhạc đang thấy trong bảng nhạc, theo thứ tự trên xuống. Một dòng = khung nhỏ nhất chứa chữ tên nhạc
    (id `title`) và chữ thời lượng; tác giả là `tv_author` (TikTok) hoặc chữ còn lại trong dòng (Studio đổi id)."""
    _, nodes = _nodes(xml, pkg)
    out = []
    for t in nodes:
        if _rid(t) != "title" or not clean(t.get("text")):
            continue
        row = t.getparent()
        while row is not None and row.tag == "node" and not any(_is_duration(n) for n in row.iter("node")):
            row = row.getparent()
        if row is None or row.tag != "node":
            continue
        if sum(_rid(n) == "title" for n in row.iter("node")) != 1:   # tổ tiên chứa nhiều dòng: không phải một dòng
            continue
        texts = [n for n in row.iter("node") if n is not t and clean(n.get("text"))]
        dur = next((n for n in texts if _is_duration(n)), None)
        author = next((n for n in texts if _rid(n) == "tv_author"), None)
        if author is None:
            author = next((n for n in texts if n is not dur), None)
        out.append(SoundRow(clean(t.get("text")), split_author(author.get("text") if author is not None else ""),
                            clean_duration(dur.get("text") if dur is not None else ""), _bounds(row.get("bounds")),
                            _bounds(t.get("bounds"))))
    return out


def _text_node(nodes, labels, **attrs):
    for n in nodes:
        if clean(n.get("text")) in labels and all(n.get(k) == v for k, v in attrs.items()):
            return n
    return None


def _top_node(nodes):
    # không dùng `a or b`: phần tử lxml không có con bị coi là False
    n = next((n for n in nodes if _rid(n) == "tv_top_text"), None)
    if n is not None:
        return n
    n = _text_node(nodes, ADD_SOUND)
    if n is not None:
        return n
    # Studio (id rối): khi đã gắn nhạc, chữ là tên nhạc, nằm cùng khung với ảnh nốt nhạc ở đầu màn
    icons = sorted((n for n in nodes if clean(n.get("content-desc")) in MUSIC_ICON and n.getparent() is not None),
                   key=lambda n: _bounds(n.get("bounds"))[1])
    for icon in icons:
        n = next((c for c in icon.getparent() if c is not icon and c.tag == "node" and clean(c.get("text"))), None)
        if n is not None:
            return n
    return None


def top_sound(xml: str, pkg: str) -> str | None:
    """Chữ ở đầu màn chỉnh sửa: "Thêm âm thanh" (chưa gắn nhạc) hoặc tên nhạc đang gắn; None = không ở màn chỉnh sửa."""
    _, nodes = _nodes(xml, pkg)
    if not any(clean(n.get("text")) in NEXT for n in nodes):
        return None
    n = _top_node(nodes)
    return clean(n.get("text")) if n is not None else None


def sheet_open(xml: str, pkg: str) -> bool:
    _, nodes = _nodes(xml, pkg)
    labels = {clean(n.get("text")) for n in nodes}
    return any(t in labels for t in TAB_TEXT["favorites"]) and any(t in labels for t in TAB_TEXT["recent"])


def selected_tab(xml: str, pkg: str) -> str:
    _, nodes = _nodes(xml, pkg)
    n = next((n for n in nodes if n.get("selected") == "true" and clean(n.get("text"))), None)
    return clean(n.get("text")) if n is not None else ""


def sheet_empty(xml: str, pkg: str) -> bool:
    _, nodes = _nodes(xml, pkg)
    return any(clean(n.get("text")).startswith(EMPTY_PREFIX) for n in nodes)


def volume_bars(xml: str, pkg: str) -> list[tuple[tuple[int, int, int, int], float | None]]:
    """Các thanh âm lượng (bounds, giá trị 0–200) từ trên xuống: [Gốc, Âm thanh]."""
    _, nodes = _nodes(xml, pkg)
    out = []
    for n in nodes:
        if n.get("class") != "android.widget.SeekBar":
            continue
        try:
            val = float(n.get("text"))
        except (TypeError, ValueError):
            val = None
        out.append((_bounds(n.get("bounds")), val))
    return sorted(out, key=lambda x: (x[0][1], x[0][0]))


def matches(title: str, shown: str) -> bool:
    """Tên nhạc ở đầu màn chỉnh sửa có phải nhạc đã chọn không (TikTok có thể cắt tên dài kèm '…')."""
    want, got = clean(title).casefold(), re.sub(r"\s*(…|\.\.\.)$", "", clean(shown)).casefold()
    if not got:
        return False
    return got == want or (len(got) >= min(12, len(want)) and want.startswith(got))


def same_sound(a: dict, b: dict) -> bool:
    if key(a.get("title", ""), a.get("author", "")) != key(b.get("title", ""), b.get("author", "")):
        return False
    return not a.get("duration") or not b.get("duration") or a["duration"] == b["duration"]


def describe(choice: dict) -> str:
    return f"“{choice['title']}”" + (f" – {choice['author']}" if choice.get("author") else "")


class Sheet:
    """Bảng nhạc trên màn chỉnh sửa của poster (TikTokPoster / StudioPoster)."""

    def __init__(self, poster, timeout: float = 10):
        self.p = poster
        self.d = poster.d
        self.pkg = poster.pkg
        self.timeout = timeout
        self.suggested = ""         # bài TikTok tự gắn khi mở bảng (dòng đầu của tab đang mở lúc đầu)

    # ---------- đọc màn hình ----------
    def xml(self) -> str:
        return self.d.dump_hierarchy(compressed=False)

    def _wait(self, cond, what: str, timeout: float | None = None) -> str:
        end = time.time() + (timeout or self.timeout)
        while True:
            xml = self.xml()
            if cond(xml):
                return xml
            if time.time() > end:
                shot = self.p.snapshot("sound_error")
                raise StepError(f"Chọn nhạc: không thấy {what}, xem {shot}")
            time.sleep(0.5)

    def tap(self, xy: tuple[int, int]) -> None:
        self.d.click(*xy)

    # ---------- mở / đóng ----------
    def open(self) -> None:
        xml = self.xml()
        if sheet_open(xml, self.pkg):
            return
        _, nodes = _nodes(xml, self.pkg)
        n = _top_node(nodes)
        if n is None:
            raise StepError("Chọn nhạc: không thấy nút \"Thêm âm thanh\" ở màn chỉnh sửa")
        self.tap(_center(_bounds(n.get("bounds"))))
        xml = self._wait(lambda x: sheet_open(x, self.pkg), "bảng nhạc")
        human_pause(1.5, 2.5)       # bảng tải danh sách + TikTok tự gắn bài gợi ý
        xml = self.xml()
        rows = sheet_rows(xml, self.pkg)
        if rows and selected_tab(xml, self.pkg) not in sum(TAB_TEXT.values(), []):
            self.suggested = rows[0].title
        log.info("Đã mở bảng nhạc (tab %s, gợi ý %r)", selected_tab(xml, self.pkg) or "?", self.suggested)

    def close(self) -> str:
        """Đóng bảng, trả về chữ ở đầu màn chỉnh sửa (tên nhạc đang gắn / "Thêm âm thanh")."""
        for _ in range(3):
            xml = self.xml()
            if (shown := top_sound(xml, self.pkg)) is not None and not sheet_open(xml, self.pkg):
                return shown
            self.d.press("back")
            human_pause(1.0, 1.5)
        xml = self._wait(lambda x: top_sound(x, self.pkg) is not None and not sheet_open(x, self.pkg),
                         "màn chỉnh sửa sau khi đóng bảng nhạc", timeout=5)
        return top_sound(xml, self.pkg)

    # ---------- tab ----------
    def open_tab(self, tab: str) -> str:
        _, nodes = _nodes(self.xml(), self.pkg)
        n = _text_node(nodes, TAB_TEXT[tab])
        if n is None:
            raise StepError(f"Chọn nhạc: không thấy tab {TAB_NAME[tab]} trong bảng nhạc")
        self.tap(_center(_bounds(n.get("bounds"))))
        xml = self._wait(lambda x: selected_tab(x, self.pkg) in TAB_TEXT[tab], f"tab {TAB_NAME[tab]}")
        # chờ danh sách tải; tab trống mà không có dòng "Chưa có…" thì coi là trống sau vài giây
        end = time.time() + 4
        while not (sheet_rows(xml, self.pkg) or sheet_empty(xml, self.pkg)) and time.time() < end:
            time.sleep(0.5)
            xml = self.xml()
        return xml

    def _scroll(self, rows: list[SoundRow]) -> None:
        # kéo chậm ~60% vùng đang thấy: không trôi quán tính qua mất dòng nào
        top, bottom = rows[0].bounds[1], rows[-1].bounds[3]
        x = (rows[0].bounds[0] + rows[0].bounds[2]) // 2
        self.d.swipe(x, int(top + (bottom - top) * 0.8), x, int(top + (bottom - top) * 0.2), 0.6)
        human_pause(0.8, 1.2)

    def scan(self, tab: str, want: dict | None = None, strict: bool = True):
        """Đọc dần danh sách của tab (cuộn xuống). want = nhạc cần tìm: trả về dòng đó khi thấy (toạ độ đang đúng),
        không có want thì đọc hết. strict = thời lượng cũng phải khớp. Trả về (dòng tìm được | None, danh sách đã đọc)."""
        xml = self.open_tab(tab)
        seen: dict[tuple[str, str, str], SoundRow] = {}
        for i in range(MAX_SCROLLS + 1):
            rows = sheet_rows(xml, self.pkg)
            new = [r for r in rows if r.key not in seen]
            for r in rows:
                seen.setdefault(r.key, r)
                if want is not None and r.is_(want, strict):
                    return r, list(seen.values())
            if not new or len(seen) >= MAX_ITEMS or i == MAX_SCROLLS:
                break
            self._scroll(rows)
            xml = self.xml()
        return None, list(seen.values())

    # ---------- âm lượng ----------
    def set_volume(self, orig: int, music: int) -> None:
        _, nodes = _nodes(self.xml(), self.pkg)
        n = _text_node(nodes, VOLUME)
        if n is None:
            raise StepError("Chọn nhạc: không thấy nút \"Âm lượng\" trong bảng nhạc")
        self.tap(_center(_bounds(n.get("bounds"))))
        xml = self._wait(lambda x: len(volume_bars(x, self.pkg)) >= 2, "2 thanh âm lượng (Gốc, Âm thanh)")
        bars = volume_bars(xml, self.pkg)
        if len(bars) != 2:
            raise StepError(f"Chọn nhạc: bảng âm lượng có {len(bars)} thanh trượt, cần đúng 2 (Gốc, Âm thanh)")
        for idx, (name, want) in enumerate((("Gốc", orig), ("Âm thanh", music))):
            got = self._set_bar(idx, want)
            log.info("Âm lượng %s: %s (muốn %s)", name, got, want)
        _, nodes = _nodes(self.xml(), self.pkg)
        n = _text_node(nodes, DONE)
        if n is None:
            raise StepError("Chọn nhạc: không thấy nút \"Xong\" ở bảng âm lượng")
        self.tap(_center(_bounds(n.get("bounds"))))
        self._wait(lambda x: sheet_open(x, self.pkg), "bảng nhạc sau khi đặt âm lượng")

    def _set_bar(self, idx: int, want: int) -> float:
        bounds, val = volume_bars(self.xml(), self.pkg)[idx]
        if val is not None and abs(val - want) <= VOL_TOLERANCE:
            return val
        l, t, r, b = bounds
        y = (t + b) // 2
        pad = round((r - l) * 0.019)            # rãnh thật hẹp hơn khung SeekBar (~x 56..2166 trên [14..2208])
        track = (r - l) - 2 * pad
        if want <= 0:
            x = l + 2
        elif want >= 200:
            x = r - 2
        else:
            x = l + pad + track * want / 200
        for _ in range(5):
            self.tap((int(round(x)), y))
            human_pause(0.4, 0.7)
            _, got = volume_bars(self.xml(), self.pkg)[idx]
            if got is None:
                raise StepError("Chọn nhạc: không đọc được giá trị thanh âm lượng")
            if abs(got - want) <= VOL_TOLERANCE or (want <= 0 and got <= 0) or (want >= 200 and got >= 200):
                return got
            x = min(r - 2, max(l + 2, x + (want - got) * track / 200))
        raise StepError(f"Chọn nhạc: không đặt được âm lượng về {want} (đang {got})")


def apply_sound(poster, choice: dict) -> str:
    """Gắn nhạc `choice` (xem gami/app/sounds.py) ở màn chỉnh sửa, đặt âm lượng, kiểm tra lại tên nhạc trên màn.
    Trả về ghi chú cho bài ('' nếu đúng như chọn). Không thấy nhạc: SoundError, hoặc giữ âm gốc nếu bài cho phép."""
    s = Sheet(poster)
    s.open()
    order = [choice.get("tab") or "favorites"]
    order += [t for t in TABS if t not in order]
    row = None
    # lượt 2 (chỉ khi nhạc chọn có thời lượng): bỏ qua thời lượng, phòng TikTok đổi cách ghi thời lượng
    for strict in (True, False) if choice.get("duration") else (True,):
        for tab in order:
            row, _ = s.scan(tab, choice, strict)
            if row is not None:
                log.info("Thấy nhạc %s ở tab %s%s", describe(choice), TAB_NAME[tab],
                         "" if strict else f" (thời lượng {row.duration or '?'}, đã chọn {choice['duration']})")
                break
        if row is not None:
            break
    if row is None:
        shown = s.close()
        where = " / ".join(TAB_NAME[t] for t in order)
        if choice.get("fallback") != "original":
            raise SoundError(f"Không thấy nhạc {describe(choice)} trong {where} của tài khoản — chưa đăng. "
                             "Làm mới danh sách nhạc của kênh hoặc chọn nhạc khác")
        if shown not in ADD_SOUND:
            raise SoundError(f"Không thấy nhạc {describe(choice)} trong {where}; bài chọn giữ âm gốc nhưng TikTok đã tự "
                             f"gắn nhạc “{shown}” khi mở bảng nhạc — chưa đăng để tránh đăng sai nhạc")
        log.info("Không thấy nhạc %s, giữ âm gốc như bài đã chọn", describe(choice))
        return f"Không thấy nhạc {describe(choice)} trong {where} — đã giữ âm gốc"
    s.tap(row.center)
    human_pause(1.5, 2.5)
    orig, music = int(choice.get("orig", 100)), int(choice.get("music", 100))
    if (orig, music) != (100, 100):
        s.set_volume(orig, music)
    shown = s.close()
    if not matches(choice["title"], shown):
        raise SoundError(f"Đã chọn nhạc {describe(choice)} nhưng màn chỉnh sửa đang gắn “{shown}” — chưa đăng")
    log.info("Đã gắn nhạc %s (âm gốc %s, nhạc %s)", describe(choice), orig, music)
    return ""


def read_lists(poster, sample, account: str | None = None) -> dict:
    """Đọc danh sách nhạc Yêu thích + Gần đây của tài khoản: chia sẻ video mẫu vào app để vào màn chỉnh sửa, mở bảng
    nhạc, đọc 2 tab, rồi tắt app (bỏ màn chỉnh sửa, không lưu nháp) và xoá video mẫu trên máy.
    Bài TikTok tự gắn khi mở bảng cũng vào "Gần đây": bỏ nó nếu nó đứng đầu Gần đây."""
    if account:
        poster.ensure_app()
        poster.switch_account(account)
    remote = poster.push_video(sample)
    uri = poster.media_uri(remote)
    try:
        poster.open_share(uri, "video/mp4")
        poster.pick_video_share()
        poster.find("next", timeout=30)
        human_pause(1.5, 2.5)
        poster.require_app("mở bảng nhạc")
        s = Sheet(poster)
        s.open()
        out = {}
        for tab in TABS:
            _, rows = s.scan(tab)
            out[tab] = [r.as_dict() for r in rows]
        if s.suggested and out["recent"] and key(out["recent"][0]["title"], "")[0] == key(s.suggested, "")[0]:
            out["recent"] = out["recent"][1:]
        return out
    finally:
        try:
            poster.shell(f"am force-stop --user {poster.user} {poster.pkg}")    # bỏ màn chỉnh sửa, không lưu nháp
        finally:
            poster.delete_remote(uri, remote)
