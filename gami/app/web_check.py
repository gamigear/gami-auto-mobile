"""Claude kiểm tra bài đã lên chưa qua trình duyệt.

Bài "Cần kiểm tra" ('unverified': bấm Đăng xong không thấy bài trên hồ sơ trong app, hoặc lỗi sau khi bấm Đăng) được
Claude kiểm tra MỘT lần: trong báo cáo cuối ngày lúc 23:30 (gami/app/day_report.py), hoặc khi người dùng bấm
"Nhờ Claude kiểm tra". Chỉ bài TikTok công khai; bài Riêng tư / Bạn bè để kiểm tra tay (trang công khai không hiện).

- Gami chạy `claude -p` (Claude thật qua api.anthropic.com như shim Krillin, không qua 9router) với đúng 2 công cụ
  trình duyệt của Gami (gami/browser_mcp.py): đọc trang hồ sơ công khai tiktok.com/@kênh, mở trang video.
  Claude tìm video theo caption + giờ đăng rồi trả JSON (--json-schema).
- Gami chỉ nhận "đã thấy" khi link video có trong kết quả trình duyệt của chính lượt đó, video đăng sau lúc bắt đầu
  chạy bài và chưa gắn cho bài khác → bài thành 'verified' kèm link video.
- Không thấy / lỗi → bài giữ "Cần kiểm tra" kèm lý do; người dùng bấm "Nhờ Claude kiểm tra lại" để chạy lại.

posts.web_check_status: '' chưa kiểm tra · pending chờ tới web_check_at · running · found · not_found · error ·
skipped (không kiểm tra được, lý do ở web_check_detail).
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, HTTPException

from .. import tiktok_web
from . import db

log = logging.getLogger("gami.web_check")
router = APIRouter()

WEB_APPS = {"tiktok", "lite", "studio", "tiktok_island", "lite_island", "studio_island", "tiktok_xspace", "lite_xspace", "studio_xspace", "tiktok_mod", "ios_tiktok"}
MODEL = os.environ.get("GAMI_WEBCHECK_MODEL", "claude-sonnet-5-5")
TIMEOUT = int(os.environ.get("GAMI_WEBCHECK_TIMEOUT", "300"))
BUDGET_USD = os.environ.get("GAMI_WEBCHECK_BUDGET_USD", "0.5")
CLAUDE = os.environ.get("GAMI_CLAUDE_BIN") or shutil.which("claude") or "claude"
TICK_SEC = 15
CLOCK_SKEW_MIN = 5          # video đăng sớm hơn lúc bắt đầu chạy bài quá ngần ấy phút thì không phải bài này
REPO = Path(__file__).resolve().parents[2]
WORK_DIR = db.DATA_DIR / "web_check"
SERVER = "gami-browser"
TOOL_NAMES = [f"mcp__{SERVER}__tiktok_profile_videos", f"mcp__{SERVER}__tiktok_page"]
NOT_PUBLIC = {"private": "Bài để Riêng tư", "friends": "Bài để Bạn bè"}

SCHEMA = {
    "type": "object",
    "properties": {
        "found": {"type": "boolean", "description": "true khi chắc chắn thấy đúng video của bài trên trang hồ sơ"},
        "video_url": {"type": "string", "description": "link video, chép nguyên văn từ kết quả công cụ; '' nếu không thấy"},
        "profile_read": {"type": "boolean", "description": "đọc được danh sách video trên trang hồ sơ"},
        "reason": {"type": "string", "description": "1–2 câu tiếng Việt"},
    },
    "required": ["found", "video_url", "profile_read", "reason"],
    "additionalProperties": False,
}

SYSTEM = """Bạn là trợ lý kiểm tra của Gami (công cụ tự đăng video lên TikTok từ điện thoại). Nhiệm vụ: xác nhận một \
video vừa đăng đã hiện trên trang hồ sơ TikTok công khai của kênh hay chưa.

Cách làm:
- Gọi tiktok_profile_videos với tên kênh để đọc danh sách video công khai (mới nhất trước). Cần xem kỹ một video thì \
gọi tiktok_page với link video đó.
- Đúng bài khi caption của video khớp caption đã đăng (TikTok có thể đổi khoảng trắng, xuống dòng, cắt bớt đoạn cuối) \
VÀ giờ đăng của video không sớm hơn lúc Gami bắt đầu chạy bài quá vài phút. Caption chỉ có hashtag hoặc trống thì dựa \
chủ yếu vào giờ đăng.
- Có nhiều video khớp thì chọn video có giờ đăng gần lúc chạy bài nhất, bỏ các link đã gắn cho bài khác.
- Chỉ trả found=true khi chắc chắn. video_url chép nguyên văn từ kết quả công cụ, không tự ghép link, không đoán.
- reason viết tiếng Việt, 1–2 câu: thấy thì nêu caption (rút gọn) và giờ đăng của video; không thấy thì nêu lý do cụ \
thể (vd. trang có N video, video mới nhất đăng lúc …, không video nào khớp; hoặc trang lỗi / bị chặn).
- Công cụ lỗi thì thử lại tối đa 1 lần. Không đọc được danh sách thì profile_read=false."""


class CheckError(RuntimeError):
    pass


def _post(post_id: int) -> dict | None:
    return db.row("SELECT p.*, a.username, a.platform, a.device_serial FROM posts p "
                  "LEFT JOIN accounts a ON a.id = p.account_id WHERE p.id = ?", post_id)


def _cas(post_id: int, expect: str, **fields) -> bool:
    """Đổi các cột của bài khi web_check_status vẫn là `expect`."""
    fields["updated_at"] = db.now()
    cols = ", ".join(f"{k} = ?" for k in fields)
    with db.connect() as c:
        return c.execute(f"UPDATE posts SET {cols} WHERE id = ? AND web_check_status = ?",
                         (*fields.values(), post_id, expect)).rowcount > 0


def not_checkable(p: dict) -> str | None:
    """Lý do bài không kiểm tra bằng trình duyệt được (None = được)."""
    if p.get("platform") not in WEB_APPS:
        return "Claude chỉ kiểm tra được bài TikTok"
    if p.get("action") != "post":
        return "Chỉ kiểm tra bài đăng"
    if p.get("visibility") in NOT_PUBLIC:
        return f"{NOT_PUBLIC[p['visibility']]}: trang hồ sơ công khai không hiện, cần kiểm tra tay trên máy"
    if not tiktok_web.username(p.get("username") or ""):
        return "Bài chưa gắn tài khoản"
    return None


def cancel_pending(post_id: int) -> None:
    """Người dùng đã tự đánh dấu bài: bỏ lượt kiểm tra đang chờ."""
    _cas(post_id, "pending", web_check_status="", web_check_at=None, web_check_detail="")


def check_now(post_id: int) -> str | None:
    """Báo cáo cuối ngày: kiểm tra ngay bài chưa kiểm tra lần nào (mỗi bài Claude chỉ tự kiểm tra 1 lần)."""
    if not _cas(post_id, "", web_check_status="pending", web_check_at=db.now(), web_check_detail=""):
        return None
    return check(post_id)


# ---------------------------------------------------------------- gọi Claude
def _cut(caption: str, limit: int = 800) -> str:
    return caption if len(caption) <= limit else f"{caption[:limit]}… (còn {len(caption) - limit} ký tự nữa)"


def _prompt(p: dict, taken: list[str]) -> str:
    name = tiktok_web.username(p["username"])
    tz = datetime.now().astimezone().strftime("%z")
    lines = [f"Kênh TikTok: @{name}", f"Trang hồ sơ: {tiktok_web.profile_url(name)}",
             f"Bài #{p['id']}: Gami bắt đầu chạy lúc {p.get('started_at') or '?'}, xong lúc {p.get('finished_at') or '?'} "
             f"(giờ máy Gami, UTC{tz[:3]}:{tz[3:]}, cùng múi với posted_at của công cụ).",
             "Caption đã đăng:", "<<<", _cut(p.get("caption") or "") or "(trống)", ">>>",
             "Link video đã gắn cho bài khác của kênh (không chọn lại): " + (", ".join(taken) if taken else "không có"),
             f"Ghi nhận trên điện thoại lúc chạy: {p.get('result_detail') or p.get('last_error') or 'không có'}",
             "", "Video của bài này đã hiện trên trang hồ sơ chưa?"]
    return "\n".join(lines)


def _env() -> dict:
    # Như shim Krillin (ai.krillin.claude-shim): ~/.claude/settings.json trỏ claude về 9router, nên ép api.anthropic.com
    # + model ID đầy đủ + --setting-sources "". Đăng nhập lấy từ Keychain (claude login), không có khoá trong code.
    return {**os.environ, "ANTHROPIC_BASE_URL": "https://api.anthropic.com", "ANTHROPIC_MODEL": MODEL,
            "ANTHROPIC_DEFAULT_SONNET_MODEL": MODEL, "ANTHROPIC_DEFAULT_HAIKU_MODEL": MODEL,
            "ANTHROPIC_DEFAULT_OPUS_MODEL": MODEL, "ANTHROPIC_FALLBACK_MODEL": ""}


def _killpg(proc: subprocess.Popen) -> None:
    """Dừng claude + máy chủ MCP (SIGTERM trước để máy chủ MCP kịp tắt Chrome)."""
    for sig, wait in ((signal.SIGTERM, 8), (signal.SIGKILL, 5)):
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            return
        try:
            proc.wait(timeout=wait)
            return
        except subprocess.TimeoutExpired:
            continue


def run_claude(prompt: str, browser_log: Path, cwd: Path) -> dict:
    """Chạy 1 lượt `claude -p` có công cụ trình duyệt → JSON của Claude (theo SCHEMA)."""
    mcp = {"mcpServers": {SERVER: {"command": os.environ.get("GAMI_PYTHON") or sys.executable,
                                   "args": ["-m", "gami.browser_mcp"], "cwd": str(REPO),
                                   "env": {"GAMI_BROWSER_LOG": str(browser_log), "PYTHONPATH": str(REPO)}}}}
    cmd = [CLAUDE, "-p", "--model", MODEL, "--output-format", "json", "--json-schema", json.dumps(SCHEMA),
           "--tools", "", "--strict-mcp-config", "--mcp-config", json.dumps(mcp), "--allowedTools", ",".join(TOOL_NAMES),
           "--no-session-persistence", "--disable-slash-commands", "--setting-sources", "",
           "--max-budget-usd", BUDGET_USD, "--system-prompt", SYSTEM]
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                cwd=cwd, env=_env(), start_new_session=True)
    except OSError as e:
        raise CheckError(f"Không chạy được Claude ({CLAUDE}): {e}") from None
    try:
        out, err = proc.communicate(prompt, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        _killpg(proc)
        raise CheckError(f"Claude kiểm tra quá {TIMEOUT // 60} phút") from None
    try:
        d = json.loads(out[out.index("{"):out.rindex("}") + 1])
    except ValueError:
        tail = (err or out or "").strip().splitlines()[-1:] or ["không có kết quả"]
        raise CheckError(f"Claude không trả kết quả (mã {proc.returncode}): {tail[0][:200]}") from None
    if d.get("is_error"):
        raise CheckError(f"Claude lỗi: {(d.get('result') or d.get('subtype') or d.get('api_error_status') or '?')!s:.200}")
    verdict = d.get("structured_output")
    if not isinstance(verdict, dict):
        try:
            verdict = json.loads(d.get("result") or "")
        except ValueError:
            verdict = None
    if not isinstance(verdict, dict) or "found" not in verdict:
        raise CheckError("Claude trả kết quả không đúng mẫu")
    log.info("Claude: %s turn, %.4f USD, %s", d.get("num_turns"), d.get("total_cost_usd") or 0, verdict)
    return verdict


def seen_videos(browser_log: Path) -> tuple[dict[str, dict], list[str]]:
    """Video công cụ trình duyệt đã trả cho Claude trong lượt này (theo mã video) + các lỗi công cụ."""
    seen, errors = {}, []
    try:
        lines = browser_log.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for ln in lines:
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if r.get("error"):
            errors.append(r["error"])
        for v in r.get("videos") or []:
            if isinstance(v, dict) and v.get("id"):
                seen.setdefault(str(v["id"]), v)
    return seen, errors


def judge(p: dict, verdict: dict, seen: dict[str, dict], errors: list[str],
          taken: dict[str, tuple[int, str]]) -> tuple[str, str, str]:
    """Kết luận của Claude + đối chiếu của Gami → (found | not_found | error, lý do, link video)."""
    reason = str(verdict.get("reason") or "").strip()
    if not verdict.get("found"):
        if not verdict.get("profile_read") or (not seen and errors):
            return "error", reason or (errors[-1] if errors else "Không đọc được trang hồ sơ"), ""
        return "not_found", reason or "Không thấy video khớp trên trang hồ sơ", ""
    url = str(verdict.get("video_url") or "")
    vid = tiktok_web.video_id(url)
    v = seen.get(vid)
    if not v:
        return "error", f"Claude báo thấy nhưng link {url or '(trống)'} không có trong trang đã đọc", ""
    if vid in taken:
        return "not_found", f"Video Claude chọn đã gắn cho bài #{taken[vid][0]}", ""
    if v.get("posted_at") and p.get("started_at"):
        earliest = datetime.fromisoformat(p["started_at"]) - timedelta(minutes=CLOCK_SKEW_MIN)
        if datetime.fromisoformat(v["posted_at"]) < earliest:
            return "not_found", (f"Video Claude chọn đăng lúc {v['posted_at'][:16].replace('T', ' ')}, trước lúc chạy bài "
                                 f"({p['started_at'][:16].replace('T', ' ')}) — không phải bài này"), ""
    return "found", reason or f"thấy video {v['url']}", v["url"]


def _taken(p: dict) -> dict[str, tuple[int, str]]:
    """Video của kênh đã gắn cho bài khác: {mã video: (id bài, link)}. Một kênh có thể nằm ở nhiều tài khoản Gami
    (TikTok, Studio, Island… cùng tên kênh)."""
    rows = db.rows("SELECT p.id, p.video_url FROM posts p JOIN accounts a ON a.id = p.account_id "
                   "WHERE p.video_url != '' AND p.id != ? AND lower(a.username) = lower(?)", p["id"], p["username"])
    return {vid: (r["id"], r["video_url"]) for r in rows if (vid := tiktok_web.video_id(r["video_url"]))}


def check(post_id: int) -> str | None:
    """Chạy lượt kiểm tra đang chờ của bài → trạng thái kết quả (None = không chạy)."""
    p = _post(post_id)
    if not p or p.get("web_check_status") != "pending":
        return None
    if p["status"] != "unverified":         # người dùng đã đánh dấu tay
        cancel_pending(post_id)
        return None
    why = not_checkable(p)
    if why:
        _cas(post_id, "pending", web_check_status="skipped", web_check_detail=why, web_check_at=db.now())
        return "skipped"
    if not _cas(post_id, "pending", web_check_status="running"):
        return None
    log.info("Bài #%s: Claude kiểm tra trang hồ sơ @%s", post_id, p["username"])
    taken = _taken(p)
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix=f"post-{post_id}-", dir=WORK_DIR) as tmp:
            blog = Path(tmp) / "browser.jsonl"
            verdict = run_claude(_prompt(p, sorted(url for _, url in taken.values())), blog, Path(tmp))
            seen, errors = seen_videos(blog)
        status, detail, url = judge(p, verdict, seen, errors, taken)
    except CheckError as e:
        status, detail, url = "error", str(e), ""
    except Exception as e:      # noqa: BLE001
        log.exception("Bài #%s: lỗi khi Claude kiểm tra", post_id)
        status, detail, url = "error", f"{type(e).__name__}: {e}", ""
    apply(p, status, detail, url)
    return status


def apply(p: dict, status: str, detail: str, url: str) -> None:
    now = db.now()
    log.info("Bài #%s: kiểm tra trên web → %s %s", p["id"], status, detail)
    if status == "found":
        old = p.get("result_detail") or p.get("last_error") or ""
        result = f"Claude kiểm tra trên web: bài đã lên — {detail}" + (f" (ghi nhận lúc chạy: {old[:200]})" if old else "")
        with db.connect() as c:
            if c.execute("UPDATE posts SET status = 'verified', video_url = ?, result_detail = ?, web_check_status = 'found', "
                         "web_check_detail = ?, web_check_at = ?, updated_at = ? WHERE id = ? AND status = 'unverified' "
                         "AND web_check_status = 'running'", (url, result, detail, now, now, p["id"])).rowcount:
                return
    # Không thấy / lỗi, hoặc người dùng đã đánh dấu tay trong lúc Claude kiểm tra: chỉ ghi kết quả lượt kiểm tra
    _cas(p["id"], "running", web_check_status=status, web_check_detail=detail, web_check_at=now,
         **({"video_url": url} if url else {}))


# ---------------------------------------------------------------- luồng nền
class Checker:
    def __init__(self):
        # Mặc định tắt khi GAMI_NO_WORKER=1 (thử giao diện / chạy test): đặt GAMI_WEBCHECK=1 để bật riêng.
        default = "0" if os.environ.get("GAMI_NO_WORKER") == "1" else "1"
        self.enabled = os.environ.get("GAMI_WEBCHECK", default) == "1"
        self.current: int | None = None
        self.hooks: list = []       # việc chạy mỗi vòng trong cùng luồng (báo cáo cuối ngày — gami/app/day_report.py)
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        # Lượt đang chạy khi app tắt chưa có kết quả: chạy lại
        db.execute("UPDATE posts SET web_check_status = 'pending' WHERE web_check_status = 'running'")
        if not self.enabled:
            log.warning("Kiểm tra bài bằng Claude đang tắt (GAMI_WEBCHECK)")
            return
        self._thread = threading.Thread(target=self._loop, name="web-check", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def wake(self) -> None:
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                log.exception("Lỗi vòng kiểm tra bài bằng Claude")
            self._wake.wait(TICK_SEC)
            self._wake.clear()

    def tick(self) -> None:
        for hook in self.hooks:
            if self._stop.is_set():
                return
            hook()
        for r in db.rows("SELECT id FROM posts WHERE web_check_status = 'pending' AND web_check_at <= ? "
                         "ORDER BY web_check_at", db.now()):
            if self._stop.is_set():
                return
            self.current = r["id"]
            try:
                check(r["id"])
            finally:
                self.current = None


checker = Checker()


# ---------------------------------------------------------------- API
@router.post("/api/posts/{post_id}/web-check")
def request_check(post_id: int):
    """Người dùng bấm "Nhờ Claude kiểm tra": chạy lượt kiểm tra ngay (bài 'unverified', TikTok, công khai)."""
    p = _post(post_id)
    if not p:
        raise HTTPException(404, "Không có bài này")
    if p["status"] != "unverified":
        raise HTTPException(409, "Chỉ dùng cho bài đang cần kiểm tra")
    if why := not_checkable(p):
        raise HTTPException(409, why)
    if p.get("web_check_status") == "running":
        raise HTTPException(409, "Claude đang kiểm tra bài này")
    if not checker.enabled:
        raise HTTPException(409, "Kiểm tra bằng Claude đang tắt (GAMI_WEBCHECK=0)")
    db.update_post(post_id, web_check_status="pending", web_check_at=db.now(), web_check_detail="")
    checker.wake()
    return {"ok": True}
