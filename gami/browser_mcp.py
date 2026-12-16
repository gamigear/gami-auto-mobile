"""Máy chủ MCP (stdio) cho Claude kiểm tra bài đã lên: công cụ trình duyệt của Gami (gami/tiktok_web.py).

Gami chạy `claude -p --mcp-config …` (gami/app/web_check.py) và chỉ cho Claude dùng các công cụ ở đây: không Bash,
không sửa file, chỉ mở trang tiktok.com. Mỗi kết quả trả cho Claude được ghi thêm vào file GAMI_BROWSER_LOG
(JSON lines) để Gami đối chiếu link video Claude báo về.

Chạy: python -m gami.browser_mcp (cwd = thư mục repo). Giao thức: JSON-RPC 2.0, mỗi dòng một tin nhắn.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import sys

from . import tiktok_web

log = logging.getLogger("gami.browser_mcp")

PROTOCOL = "2025-06-18"
CAPTION_CUT = 300          # caption trong danh sách hồ sơ (bài lồng tiếng dài ~2000 ký tự): đủ để so, đỡ tốn token
TOOLS = [
    {"name": "tiktok_profile_videos",
     "description": "Mở trang hồ sơ công khai tiktok.com/@<username> bằng trình duyệt, trả danh sách video công khai "
                    f"mới nhất trước: url, caption (cắt còn {CAPTION_CUT} ký tự đầu, kèm caption_len), posted_at "
                    "(giờ máy Gami), views, pinned (video ghim). "
                    "Video Riêng tư / Bạn bè không có trên trang này. Mất khoảng 10–40 giây.",
     "inputSchema": {"type": "object", "properties": {
         "username": {"type": "string", "description": "tên kênh TikTok, không cần @"},
         "max_videos": {"type": "integer", "description": "số video cần đọc (mặc định 30, tối đa 60)"}},
         "required": ["username"]}},
    {"name": "tiktok_page",
     "description": "Mở một trang https://www.tiktok.com/… (thường là link video lấy từ tiktok_profile_videos) và trả "
                    "tiêu đề, chi tiết video nếu là trang video (caption đầy đủ, giờ đăng), chữ trên trang và các link video.",
     "inputSchema": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}},
]


def _log_result(tool: str, args: dict, result: dict | None, error: str = "") -> None:
    path = os.environ.get("GAMI_BROWSER_LOG")
    if not path:
        return
    videos = list((result or {}).get("videos") or [])
    if (result or {}).get("video"):
        videos.append(result["video"])
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps({"tool": tool, "args": args, "error": error, "videos": videos}, ensure_ascii=False) + "\n")


def _short(result: dict) -> dict:
    videos = []
    for v in result.get("videos") or []:
        cap = v.get("caption") or ""
        videos.append({**v, "caption": cap if len(cap) <= CAPTION_CUT else cap[:CAPTION_CUT] + "…", "caption_len": len(cap)})
    return {**result, "videos": videos}


def call_tool(name: str, args: dict) -> tuple[dict | str, bool]:
    """→ (kết quả, is_error)."""
    try:
        if name == "tiktok_profile_videos":
            result = tiktok_web.profile_videos(str(args.get("username") or ""), args.get("max_videos") or 30)
            _log_result(name, args, result)
            return _short(result), False
        if name != "tiktok_page":
            return f"Không có công cụ {name!r}", True
        result = tiktok_web.page(str(args.get("url") or ""))
    except tiktok_web.WebError as e:
        _log_result(name, args, None, str(e))
        return f"Lỗi: {e}", True
    except Exception as e:      # noqa: BLE001 — trả lỗi cho Claude, không làm sập máy chủ
        log.exception("Công cụ %s lỗi", name)
        _log_result(name, args, None, f"{type(e).__name__}: {e}")
        return f"Lỗi: {type(e).__name__}: {e}", True
    _log_result(name, args, result)
    return result, False


def handle(msg: dict) -> dict | None:
    """Một tin nhắn JSON-RPC → câu trả lời (None cho thông báo)."""
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if mid is None:
        return None             # notifications/initialized, notifications/cancelled…
    if method == "initialize":
        result = {"protocolVersion": params.get("protocolVersion") or PROTOCOL, "capabilities": {"tools": {}},
                  "serverInfo": {"name": "gami-browser", "version": "1"}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        out, err = call_tool(params.get("name") or "", params.get("arguments") or {})
        text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
        result = {"content": [{"type": "text", "text": text}], "isError": err}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Không hỗ trợ {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def main() -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(name)s %(message)s")
    # Gami dừng cả nhóm tiến trình bằng SIGTERM khi Claude quá giờ: thoát bằng SystemExit để khối finally của
    # tiktok_web tắt Chrome (Chrome chạy ở nhóm tiến trình riêng, không bị dừng theo).
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        reply = handle(msg) if isinstance(msg, dict) else None
        if reply is not None:
            sys.stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
