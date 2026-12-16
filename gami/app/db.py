"""SQLite: thiết bị, tài khoản, bài đăng.

Giờ lưu dạng ISO local (giờ máy Mac), không có timezone.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

# GAMI_DATA_DIR: dùng thư mục dữ liệu khác (vd. thử giao diện với dữ liệu mẫu).
DATA_DIR = Path(os.environ.get("GAMI_DATA_DIR", "data"))
DB_PATH = DATA_DIR / "gami.db"
MEDIA_DIR = DATA_DIR / "media"
THUMB_DIR = DATA_DIR / "thumbs"

SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (
    serial      TEXT PRIMARY KEY,
    name        TEXT NOT NULL DEFAULT '',
    model       TEXT NOT NULL DEFAULT '',
    last_seen   TEXT
);
CREATE TABLE IF NOT EXISTS accounts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    device_serial TEXT NOT NULL REFERENCES devices(serial),
    platform      TEXT NOT NULL DEFAULT 'tiktok',
    username      TEXT NOT NULL,
    label         TEXT NOT NULL DEFAULT '',
    daily_limit   INTEGER NOT NULL DEFAULT 3,
    min_gap_min   INTEGER NOT NULL DEFAULT 120,
    jitter_min    INTEGER NOT NULL DEFAULT 15,
    active        INTEGER NOT NULL DEFAULT 1,
    on_device     INTEGER NOT NULL DEFAULT 1,   -- còn thấy trong trình chuyển tài khoản lần sync gần nhất
    created_at    TEXT NOT NULL,
    UNIQUE (device_serial, platform, username)
);
CREATE TABLE IF NOT EXISTS posts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id    INTEGER REFERENCES accounts(id),
    video_path    TEXT NOT NULL,                    -- file trong data/media, hoặc "gdrive:<file id>" (gami/drive.py)
    video_name    TEXT NOT NULL DEFAULT '',
    caption       TEXT NOT NULL DEFAULT '',
    visibility    TEXT NOT NULL DEFAULT 'public',   -- public | friends | private
    action        TEXT NOT NULL DEFAULT 'post',     -- post | tiktok_draft
    ai_label      INTEGER NOT NULL DEFAULT 0,       -- 1 = bật nhãn "Nội dung do AI tạo" khi đăng
    status        TEXT NOT NULL DEFAULT 'draft',
    scheduled_at  TEXT,          -- giờ người dùng hẹn
    run_at        TEXT,          -- giờ chạy thực tế = scheduled_at + jitter
    jitter_min    REAL NOT NULL DEFAULT 0,
    started_at    TEXT,
    finished_at   TEXT,
    attempts      INTEGER NOT NULL DEFAULT 0,
    result_detail TEXT NOT NULL DEFAULT '',
    last_error    TEXT NOT NULL DEFAULT '',
    screenshot    TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS posts_due ON posts(status, run_at);
-- Việc "từ link": KrillinAI tải + lồng tiếng (hoặc Gami tự tải video gốc khi tắt lồng tiếng), Gami chuyển khung 9:16 rồi tạo bài (gami/app/krillin_jobs.py)
CREATE TABLE IF NOT EXISTS link_jobs (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    url              TEXT NOT NULL,
    source_key       TEXT NOT NULL DEFAULT '',     -- mã video nguồn: douyin:<id> | xhs:<id> | url:<link> (krillin_jobs.link_keys)
    status           TEXT NOT NULL DEFAULT 'submitted',
    krillin_batch_id TEXT,
    krillin_item_id  TEXT,
    krillin_status   TEXT NOT NULL DEFAULT '',
    stage            TEXT NOT NULL DEFAULT '',
    progress         INTEGER NOT NULL DEFAULT 0,
    quality_status   TEXT NOT NULL DEFAULT '',
    quality_notes    TEXT NOT NULL DEFAULT '',     -- JSON: reason_codes + quality_warnings của Krillin
    options          TEXT NOT NULL DEFAULT '{}',   -- JSON: dub (false = không lồng tiếng), voice_id, voice, quality, frame, auto_low_source
    account_id       INTEGER REFERENCES accounts(id),
    visibility       TEXT NOT NULL DEFAULT 'private',
    action           TEXT NOT NULL DEFAULT 'post',
    post_when        TEXT NOT NULL DEFAULT 'draft',   -- draft | now | schedule
    scheduled_at     TEXT,
    video_path       TEXT NOT NULL DEFAULT '',
    srt_path         TEXT NOT NULL DEFAULT '',
    video_info       TEXT NOT NULL DEFAULT '',     -- JSON: kích thước nguồn/ra, kiểu khung
    caption          TEXT NOT NULL DEFAULT '',     -- caption chưa có hashtag kênh: phụ đề Việt / gợi ý từ mô tả gốc (không lồng tiếng)
    source_caption   TEXT NOT NULL DEFAULT '',     -- mô tả gốc của video trên Douyin… (không lồng tiếng, gami/source_caption.py)
    caption_error    TEXT NOT NULL DEFAULT '',     -- lý do chưa có caption gợi ý
    post_id          INTEGER,
    attempts         INTEGER NOT NULL DEFAULT 0,
    last_error       TEXT NOT NULL DEFAULT '',
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    finished_at      TEXT
);
-- Danh sách proxy; mỗi máy Android gán 1 proxy (devices.proxy_id), chạy bằng sing-box (gami/proxy.py)
CREATE TABLE IF NOT EXISTS proxies (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    scheme      TEXT NOT NULL DEFAULT 'socks5',   -- socks5 | http
    host        TEXT NOT NULL,
    port        INTEGER NOT NULL,
    username    TEXT NOT NULL DEFAULT '',
    password    TEXT NOT NULL DEFAULT '',
    label       TEXT NOT NULL DEFAULT '',
    check_ok    INTEGER,                          -- NULL chưa kiểm tra · 1 dùng được · 0 lỗi (kiểm tra từ Mac)
    check_ip    TEXT NOT NULL DEFAULT '',         -- IP ra ngoài qua proxy
    check_info  TEXT NOT NULL DEFAULT '',         -- quốc gia · nhà mạng
    check_error TEXT NOT NULL DEFAULT '',
    checked_at  TEXT,
    created_at  TEXT NOT NULL,
    UNIQUE (scheme, host, port, username)
);
-- Quét / ẩn video công khai 0 lượt xem của 1 tài khoản (gami/app/zero_views.py)
CREATE TABLE IF NOT EXISTS view_jobs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id  INTEGER NOT NULL REFERENCES accounts(id),
    kind        TEXT NOT NULL,                     -- scan (chỉ quét) | hide (quét + ẩn video đủ tuổi)
    status      TEXT NOT NULL DEFAULT 'running',   -- running | done | failed
    items       TEXT NOT NULL DEFAULT '[]',        -- JSON các video tìm được, kèm kết quả ẩn
    error       TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    finished_at TEXT
);
-- Theo dõi kênh: mỗi ngày quét video mới của user Douyin, kéo về thành bài nháp qua "Từ link" (gami/app/follows.py)
CREATE TABLE IF NOT EXISTS follows (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    platform    TEXT NOT NULL DEFAULT 'douyin',    -- douyin | xhs (Xiaohongshu / rednote)
    user_key    TEXT NOT NULL,                     -- sec_uid của user Douyin / user_id của user XHS
    url         TEXT NOT NULL DEFAULT '',          -- link người dùng dán
    nickname    TEXT NOT NULL DEFAULT '',
    avatar      TEXT NOT NULL DEFAULT '',
    video_count INTEGER NOT NULL DEFAULT 0,        -- số video user có (Douyin báo, lần quét gần nhất)
    account_id  INTEGER REFERENCES accounts(id),   -- kênh Gami nhận bài nháp (NULL = nháp chung)
    dub         INTEGER NOT NULL DEFAULT 0,        -- 1 = lồng tiếng qua KrillinAI
    options     TEXT NOT NULL DEFAULT '{}',        -- JSON: style, frame (như việc "Từ link")
    visibility  TEXT NOT NULL DEFAULT 'public',
    enabled     INTEGER NOT NULL DEFAULT 1,
    max_videos  INTEGER NOT NULL DEFAULT 5,        -- tối đa số video mới kéo về mỗi lần quét
    scan_at     TEXT NOT NULL DEFAULT '06:00',     -- giờ quét hằng ngày (HH:MM giờ máy Mac)
    backfill    INTEGER NOT NULL DEFAULT 0,        -- lần quét đầu: số video mới nhất hiện có kéo về luôn (0 = chỉ ghi mốc)
    since_time  INTEGER NOT NULL DEFAULT 0,        -- mốc: giờ đăng (unix) của video mới nhất đã thấy; 0 = chưa quét lần nào
    next_try_at TEXT,                              -- quét sớm hơn giờ hằng ngày: "Quét ngay", vừa thêm kênh, thử lại sau lỗi
    fails       INTEGER NOT NULL DEFAULT 0,        -- số lần quét lỗi liền nhau
    last_scan_at TEXT,
    last_status TEXT NOT NULL DEFAULT '',          -- '' | ok | error | need_login
    last_error  TEXT NOT NULL DEFAULT '',
    last_new    INTEGER NOT NULL DEFAULT 0,        -- số video mới lần quét gần nhất
    last_seen   INTEGER NOT NULL DEFAULT 0,        -- số video đã xem lần quét gần nhất
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    UNIQUE (platform, user_key)
);
-- Mọi video theo dõi kênh đã thấy (kể cả bỏ qua): nhớ mã video để không bao giờ kéo trùng, kể cả sau khi xoá kênh
CREATE TABLE IF NOT EXISTS follow_videos (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    follow_id   INTEGER NOT NULL,
    video_key   TEXT NOT NULL UNIQUE,              -- douyin:<aweme_id> / xhs:<note_id> (như link_jobs.source_key)
    url         TEXT NOT NULL,
    descr       TEXT NOT NULL DEFAULT '',          -- mô tả gốc (gợi ý caption khỏi mở lại trang video)
    create_time INTEGER NOT NULL DEFAULT 0,
    cover       TEXT NOT NULL DEFAULT '',
    duration    REAL NOT NULL DEFAULT 0,
    status      TEXT NOT NULL DEFAULT 'queued',    -- queued (chờ đưa sang Từ link) | job | skipped | canceled
    reason      TEXT NOT NULL DEFAULT '',          -- skipped: limit (quá số video mỗi lần quét) | taken (đã có việc Từ link)
    link_job_id INTEGER,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS follow_videos_follow ON follow_videos(follow_id, status);
-- Báo cáo cuối ngày: Claude kiểm tra bài "Cần kiểm tra" + gom bài treo / bài lỗi (gami/app/day_report.py)
CREATE TABLE IF NOT EXISTS day_reports (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    status      TEXT NOT NULL DEFAULT 'running',   -- running | done
    since       TEXT NOT NULL,                     -- gồm bài chạy xong sau mốc này (= until của báo cáo trước)
    until       TEXT NOT NULL,                     -- … tới mốc này (10 phút trước giờ chạy báo cáo)
    items       TEXT NOT NULL DEFAULT '[]',        -- JSON [{post_id, kind: found | unverified | failed, detail}]
    summary     TEXT NOT NULL DEFAULT '{}',        -- JSON số bài: posted, found, unverified, failed (lúc chạy: checking)
    created_at  TEXT NOT NULL,
    finished_at TEXT,
    seen_at     TEXT                               -- lúc người dùng mở báo cáo
);
-- Sao chép bài TikTok sang kênh khác (gami/app/xposts.py): bài nguồn nào đã chép sang kênh nào. Giữ cả khi bài sao chép
-- bị xoá / huỷ (post_id NULL hoặc bài huỷ) để lượt tự sao chép không tạo lại; người dùng vẫn chép lại tay được.
CREATE TABLE IF NOT EXISTS xposts (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    source_post_id    INTEGER NOT NULL REFERENCES posts(id),
    target_account_id INTEGER NOT NULL REFERENCES accounts(id),
    post_id           INTEGER,                         -- bài sao chép (NULL = đã xoá)
    how               TEXT NOT NULL DEFAULT 'auto',    -- auto (lượt quét theo ngưỡng) | manual
    created_at        TEXT NOT NULL,
    UNIQUE (source_post_id, target_account_id)
);
-- Lượt đọc lượt xem trên trang TikTok công khai của 1 kênh nguồn + tạo bài sao chép (gami/app/xposts.py)
CREATE TABLE IF NOT EXISTS xpost_scans (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id  INTEGER NOT NULL REFERENCES accounts(id),
    trigger     TEXT NOT NULL DEFAULT 'auto',      -- auto (hằng ngày) | manual (bấm Quét ngay)
    status      TEXT NOT NULL DEFAULT 'running',   -- running | done | failed
    summary     TEXT NOT NULL DEFAULT '{}',        -- JSON: videos, matched, created, skipped [...]
    error       TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    finished_at TEXT
);
"""

# Máy giả cho các kênh đăng bằng trình duyệt Chrome trên Mac (YouTube Studio, Instagram web — gami/web_post.py)
WEB_SERIAL = "web"

# Trạng thái bài:
#   draft       nháp trong app, chưa lên lịch
#   scheduled   chờ đến run_at
#   running     đang chạy trên máy
#   verified    đã đăng, đã thấy trên hồ sơ (trong app trên máy, hoặc Claude thấy trên trang web — gami/app/web_check.py)
#   posted      đã bấm Đăng, không kiểm tra
#   unverified  đã bấm Đăng nhưng không thấy trên hồ sơ — cần xem tay (Claude kiểm tra trên web trong báo cáo cuối ngày)
#   drafted     đã lưu vào Nháp của TikTok
#   failed      lỗi quá số lần thử
#   canceled    đã huỷ
EDITABLE = {"draft", "scheduled", "failed", "canceled"}

_lock = threading.Lock()


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def init() -> None:
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    THUMB_DIR.mkdir(parents=True, exist_ok=True)
    with connect() as c:
        c.executescript(SCHEMA)
        if "source_key" not in {r[1] for r in c.execute("PRAGMA table_info(link_jobs)")}:
            # DB tạo trước khi cảnh báo link đã xử lý; việc cũ được điền mã khi kiểm tra link lần đầu
            c.execute("ALTER TABLE link_jobs ADD COLUMN source_key TEXT NOT NULL DEFAULT ''")
        if "source_caption" not in {r[1] for r in c.execute("PRAGMA table_info(link_jobs)")}:
            # caption gợi ý từ mô tả gốc cho việc không lồng tiếng
            c.execute("ALTER TABLE link_jobs ADD COLUMN source_caption TEXT NOT NULL DEFAULT ''")
            c.execute("ALTER TABLE link_jobs ADD COLUMN caption_error TEXT NOT NULL DEFAULT ''")
        cols = {r[1] for r in c.execute("PRAGMA table_info(posts)")}
        if "ai_label" not in cols:   # DB tạo trước khi có nhãn AI
            c.execute("ALTER TABLE posts ADD COLUMN ai_label INTEGER NOT NULL DEFAULT 0")
        if "source" not in cols:     # 'upload' | 'krillin' (lồng tiếng từ link) | 'link' (từ link, không lồng tiếng); nhãn AI bật sẵn
            c.execute("ALTER TABLE posts ADD COLUMN source TEXT NOT NULL DEFAULT 'upload'")
            c.execute("ALTER TABLE posts ADD COLUMN link_job_id INTEGER")
        if "web_check_status" not in cols:
            # Claude kiểm tra bài đã lên qua trình duyệt (gami/app/web_check.py) + link video tìm được
            c.execute("ALTER TABLE posts ADD COLUMN web_check_status TEXT NOT NULL DEFAULT ''")
            c.execute("ALTER TABLE posts ADD COLUMN web_check_at TEXT")
            c.execute("ALTER TABLE posts ADD COLUMN web_check_detail TEXT NOT NULL DEFAULT ''")
            c.execute("ALTER TABLE posts ADD COLUMN video_url TEXT NOT NULL DEFAULT ''")
        if "stage_status" not in cols:
            # video đẩy sẵn lên ổ của hub trước giờ đăng (gami/app/hub_stage.py):
            # stage_status '' | uploading | ready | error, file <stage_file> trong thư mục đẩy sẵn của hub <stage_hub>
            c.execute("ALTER TABLE posts ADD COLUMN stage_status TEXT NOT NULL DEFAULT ''")
            c.execute("ALTER TABLE posts ADD COLUMN stage_hub TEXT NOT NULL DEFAULT ''")
            c.execute("ALTER TABLE posts ADD COLUMN stage_file TEXT NOT NULL DEFAULT ''")
            c.execute("ALTER TABLE posts ADD COLUMN stage_key TEXT NOT NULL DEFAULT ''")
            c.execute("ALTER TABLE posts ADD COLUMN stage_bytes INTEGER NOT NULL DEFAULT 0")
            c.execute("ALTER TABLE posts ADD COLUMN stage_detail TEXT NOT NULL DEFAULT ''")
            c.execute("ALTER TABLE posts ADD COLUMN stage_at TEXT")
        if "video_meta" not in cols:
            # JSON thông tin video Google Drive (tên, kích thước, md5, thời lượng…); '' = video là file trên Mac
            c.execute("ALTER TABLE posts ADD COLUMN video_meta TEXT NOT NULL DEFAULT ''")
        dev_cols = {r[1] for r in c.execute("PRAGMA table_info(devices)")}
        if "hub" not in dev_cols:
            # tên hub đang/lần cuối giữ máy ('' = cắm thẳng vào Mac), xem gami/hub.py
            c.execute("ALTER TABLE devices ADD COLUMN hub TEXT NOT NULL DEFAULT ''")
        if "proxy_id" not in dev_cols:
            # proxy gán cho máy và lần nạp/kiểm tra gần nhất trên máy (gami/app/proxies.py)
            c.execute("ALTER TABLE devices ADD COLUMN proxy_id INTEGER REFERENCES proxies(id)")
            c.execute("ALTER TABLE devices ADD COLUMN proxy_applied TEXT NOT NULL DEFAULT ''")  # mã cấu hình đang nạp
            c.execute("ALTER TABLE devices ADD COLUMN proxy_ip TEXT NOT NULL DEFAULT ''")       # IP máy thấy
            c.execute("ALTER TABLE devices ADD COLUMN proxy_error TEXT NOT NULL DEFAULT ''")
            c.execute("ALTER TABLE devices ADD COLUMN proxy_at TEXT")
        if "direct_ip" not in dev_cols:
            # IP ra ngoài của máy lúc không có VPN (mạng riêng của máy — máy ở hub khác mạng của Mac): để nhận ra máy
            # ra mạng thẳng thay vì qua proxy (gami/app/proxies.py)
            c.execute("ALTER TABLE devices ADD COLUMN direct_ip TEXT NOT NULL DEFAULT ''")
            c.execute("ALTER TABLE devices ADD COLUMN direct_ip_at TEXT")
        acc_cols = {r[1] for r in c.execute("PRAGMA table_info(accounts)")}
        if "hashtags" not in acc_cols:
            # hashtag riêng của kênh, nối vào cuối caption bài từ link
            c.execute("ALTER TABLE accounts ADD COLUMN hashtags TEXT NOT NULL DEFAULT ''")
        if "drive_folder" not in acc_cols:
            # link thư mục Google Drive riêng của kênh: hộp "Lấy từ Google Drive" mở sẵn thư mục này
            c.execute("ALTER TABLE accounts ADD COLUMN drive_folder TEXT NOT NULL DEFAULT ''")
        if "deleted_at" not in acc_cols:
            # lúc xoá tài khoản khỏi Gami (NULL = đang dùng). Giữ dòng để bài đã chạy vẫn còn tên tài khoản;
            # đồng bộ thấy lại tài khoản trên máy thì nó hiện lại
            c.execute("ALTER TABLE accounts ADD COLUMN deleted_at TEXT")
        if "watermark" not in acc_cols:
            # JSON logo watermark riêng của kênh, gắn vào video bài "Từ link" lúc chạy bài (gami/app/watermarks.py)
            c.execute("ALTER TABLE accounts ADD COLUMN watermark TEXT NOT NULL DEFAULT ''")
        if "notes" not in acc_cols:
            # ghi chú nhiều dòng của kênh (user Douyin lấy video clone, link chưa chuyển…), chỉ để người dùng đọc
            c.execute("ALTER TABLE accounts ADD COLUMN notes TEXT NOT NULL DEFAULT ''")
        if "xpost" not in acc_cols:
            # JSON sao chép sang kênh khác của kênh TikTok nguồn: kênh đích, ngưỡng, tự động (gami/app/xposts.py)
            c.execute("ALTER TABLE accounts ADD COLUMN xpost TEXT NOT NULL DEFAULT ''")
        if "proxy_id" not in acc_cols:
            # proxy riêng của kênh đăng bằng trình duyệt (máy "web"); máy Android dùng devices.proxy_id
            c.execute("ALTER TABLE accounts ADD COLUMN proxy_id INTEGER REFERENCES proxies(id)")
        if "stats" not in cols:
            # lượt xem / thích… của bài TikTok đọc trên trang công khai (JSON) + bài này sao chép từ bài nào
            c.execute("ALTER TABLE posts ADD COLUMN stats TEXT NOT NULL DEFAULT ''")
            c.execute("ALTER TABLE posts ADD COLUMN stats_at TEXT")
            c.execute("ALTER TABLE posts ADD COLUMN xpost_of INTEGER")
        if "run_account_id" not in cols:
            # lần chạy gần nhất dùng tài khoản cùng kênh TikTok trên máy khác (máy của kênh chưa kết nối,
            # gami/app/worker.py pick_account); NULL = chạy bằng tài khoản của bài
            c.execute("ALTER TABLE posts ADD COLUMN run_account_id INTEGER")
        if "sound" not in cols:
            # nhạc thay âm gốc (gami/app/sounds.py): '' = theo mặc định kênh, 'original' = giữ âm gốc, JSON = nhạc chọn
            c.execute("ALTER TABLE posts ADD COLUMN sound TEXT NOT NULL DEFAULT ''")
        if "sounds" not in acc_cols:
            # JSON danh sách nhạc "Gần đây" / "Yêu thích" đọc trên máy + nhạc mặc định của kênh ('' = giữ âm gốc)
            c.execute("ALTER TABLE accounts ADD COLUMN sounds TEXT NOT NULL DEFAULT ''")
            c.execute("ALTER TABLE accounts ADD COLUMN sound_default TEXT NOT NULL DEFAULT ''")
        c.execute("INSERT OR IGNORE INTO devices(serial, name, model) VALUES (?, 'Chrome trên Mac', 'Chrome')", (WEB_SERIAL,))


@contextmanager
def connect():
    with _lock:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()


def rows(sql: str, *args) -> list[dict]:
    with connect() as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


def row(sql: str, *args) -> dict | None:
    r = rows(sql, *args)
    return r[0] if r else None


def execute(sql: str, *args) -> int:
    with connect() as c:
        cur = c.execute(sql, args)
        return cur.lastrowid


def update(table: str, id_col: str, id_val, **fields) -> None:
    if not fields:
        return
    cols = ", ".join(f"{k} = ?" for k in fields)
    execute(f"UPDATE {table} SET {cols} WHERE {id_col} = ?", *fields.values(), id_val)


def update_post(post_id: int, **fields) -> None:
    update("posts", "id", post_id, updated_at=now(), **fields)
