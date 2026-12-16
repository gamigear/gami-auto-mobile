---
name: douyin
description: Lồng tiếng Việt video Douyin qua KrillinAI (hoặc không lồng tiếng, chỉ chuyển khung 9:16) rồi tạo bài nháp trong Gami. Dùng khi người dùng dán một hay nhiều link Douyin (v.douyin.com / douyin.com, cả đoạn chia sẻ "复制此链接…") — kể cả link trang user (douyin.com/user/…) để clone nhiều video của user đó — và muốn tải, dịch, lồng tiếng, chuyển khung, hoặc gọi /douyin.
---

# Douyin → KrillinAI → Gami

Gami đã có sẵn trọn quy trình ở `POST /api/link-jobs`: gửi link sang Krillin (tải, nhận dạng, dịch HQ bằng Claude,
lồng tiếng VieNeu, **không burn vietsub**), tự xác nhận nguồn thấp, chuyển khung 9:16, rồi tạo bài **có nhãn AI**.
Skill này chỉ gửi việc, chờ và báo kết quả. Không tự gọi thẳng Krillin, không tự tải/ghép video.

Chế độ **không lồng tiếng** (`"dub": false`): Gami không gọi Krillin. Gami tự tải video gốc (Douyin qua bộ tải Chromium của
Krillin, chạy được cả khi dashboard :8888 tắt), chuyển video ngang sang khung dọc 9:16 (video dọc giữ khung dọc), giữ
nguyên tiếng gốc và tạo bài nháp. Caption của bài là **gợi ý tiếng Việt viết lại từ mô tả gốc** (Claude qua shim :20140,
hashtag gốc dịch sang hashtag Việt không dấu) + hashtag kênh; không lấy được mô tả thì caption chỉ có hashtag kênh, việc
vẫn xong (lý do ở `caption_error`). Không có SRT, nhãn AI tắt sẵn.
Caption bài từ link (cả hai chế độ) không quá **4 hashtag** (`gami/hashtags.py` `MAX_HASHTAGS`, TikTok không đăng bài
quá số đó): hashtag kênh giữ trước, hashtag gợi ý chỉ lấp chỗ còn trống. Hashtag kênh quá 4 thì Gami không lưu.

## 1. Đọc yêu cầu

- Link: lấy mọi URL trong tin nhắn (dán nguyên đoạn chia sẻ cũng được, Gami tự lọc link). Tối đa 20 link/lần.
- Kênh: nếu người dùng nêu kênh ("Studio", "kenh.live77", "Kênh mẫu", "Lite"…), tra `GET http://127.0.0.1:8700/api/accounts`
  để lấy `id`. Chỉ nhận kênh TikTok (`tiktok`, `lite`, `studio`, `ios_tiktok`) vì video AI bắt buộc nhãn AI.
  Không nêu kênh → `account_id: null` (nháp chung). Nêu mơ hồ, khớp nhiều kênh → hỏi lại một câu.
- Lồng tiếng (`dub`): người dùng nói "không lồng tiếng", "không dịch", "tắt dịch", "giữ tiếng gốc", "chỉ chuyển khung" /
  "chỉ chuyển 9:16" → `"dub": false` (bỏ qua `voice_id`, `quality`, `style`, `auto_low_source`). Không nói → `"dub": true`.
- Loại video (`style`): người dùng nói "kể chuyện", "review", "tự sự", "một người kể" → `story` (giọng Trung nhỏ 15%,
  khớp nhịp tương đối, không rút gọn lời: nhanh và đỡ tốn token); "phong cảnh", "ít lời", "vlog cảnh" → `scenery`;
  không nói hoặc "đối thoại", "phim", "nhân vật" → `dialogue`. Nhiều link khác loại → gửi mỗi loại một lần POST.
- Mặc định luôn: `dub: true`, `when: "draft"`, `visibility: "private"`, `quality: "high"`, `style: "dialogue"`, `frame: "blur"`,
  `auto_low_source: true`, `action: "post"`. Chỉ đổi `when` sang `now`/`schedule` hoặc `visibility` sang `public` khi người dùng nói rõ trong
  chính tin nhắn đó; đăng công khai phải hỏi xác nhận trước.

- Link **trang user** (`douyin.com/user/<sec_uid>`, hoặc link rút gọn mà `POST /api/link-jobs/check` trả `key` bắt đầu
  bằng `dyuser:`): không gửi thẳng vào `text` (Gami trả 400). Đọc danh sách video trước — xem mục 2b.

## 2. Kiểm tra dịch vụ rồi gửi

```bash
curl -s -m 10 http://127.0.0.1:8700/api/krillin/health
```

Gami không trả lời → Gami chạy bằng launchd: `launchctl kickstart -k gui/$(id -u)/com.gami.auto-mobile` (không chạy tay
ở cổng 8700). Krillin không sẵn sàng (`reachable`/`ok` false) → `launchctl kickstart -k gui/$(id -u)/ai.krillin.dashboard`,
xem `~/Library/Logs/krillin/watchdog.log`; vẫn hỏng thì báo người dùng, không gửi việc. Việc `"dub": false` không cần
Krillin: chỉ cần Gami trả lời là gửi được.

Gửi (dùng `python3`/`json.dumps` để dựng body, đừng tự nối chuỗi có ký tự Trung):

```bash
curl -s -m 30 -X POST http://127.0.0.1:8700/api/link-jobs -H 'Content-Type: application/json' \
  -d '{"text": "<các link>", "account_id": null, "when": "draft", "visibility": "private", "quality": "high", "style": "dialogue", "frame": "blur", "auto_low_source": true}'
```

Không lồng tiếng:

```bash
curl -s -m 30 -X POST http://127.0.0.1:8700/api/link-jobs -H 'Content-Type: application/json' \
  -d '{"text": "<các link>", "dub": false, "account_id": null, "when": "draft", "visibility": "private", "frame": "blur"}'
```

Kết quả `{"created": [id…], "skipped": [url…]}`. `skipped` = link đang chạy sẵn, báo lại cho người dùng.

## 2b. Link trang user Douyin

Douyin chỉ cho xem danh sách video khi đã đăng nhập: Gami dùng một hồ sơ Chrome riêng (`data/douyin-chrome`).

```bash
curl -s -m 10 http://127.0.0.1:8700/api/douyin/status        # login.logged_in
```

Chưa đăng nhập → `curl -s -X POST http://127.0.0.1:8700/api/douyin/login` mở cửa sổ Chrome; nhờ người dùng quét QR bằng
app Douyin (tự làm captcha nếu có), không tự nhập gì. Đợi `login.window` thành false rồi xem lại `logged_in`.

Đọc danh sách (chạy nền trong Gami, ~10 giây cho 100 video):

```bash
curl -s -X POST http://127.0.0.1:8700/api/douyin/user-scan -H 'Content-Type: application/json' -d '{"url": "<link user>", "limit": 20}'
curl -s http://127.0.0.1:8700/api/douyin/user-scan/<id>        # hỏi lại tới khi status != "running"
```

`limit` = số video mới nhất chưa làm cần lấy (mặc định 20, tối đa 100; người dùng nói số khác thì dùng số đó). Kết quả:
`videos` (mới nhất trước, mỗi video có `url`, `desc`, `taken` = đã làm / đang làm, `kind` = `video` | `images`), `pick` =
mã video chọn sẵn, `user.nickname`. `status: "failed"` + `need_login` → đăng nhập như trên rồi đọc lại.

Gửi các video đã chọn (giữ nguyên các tuỳ chọn ở mục 1; video đã làm / đang làm Gami tự bỏ qua, không bao giờ tạo lại):

```bash
python3 - <<'PY'
import json, urllib.request
s = json.load(urllib.request.urlopen("http://127.0.0.1:8700/api/douyin/user-scan/<id>"))
vids = [{"url": v["url"], "desc": v["desc"]} for v in s["videos"] if v["id"] in s["pick"]]
body = {"videos": vids, "from_user": s["user"].get("nickname", ""), "dub": True, "account_id": None, "when": "draft",
        "visibility": "private", "quality": "high", "style": "dialogue", "frame": "blur", "auto_low_source": True}
req = urllib.request.Request("http://127.0.0.1:8700/api/link-jobs", json.dumps(body).encode(), {"Content-Type": "application/json"})
print(urllib.request.urlopen(req).read().decode())
PY
```

Nhiều video thì báo trước số lượng (Krillin làm lần lượt, mỗi video vài phút) trước khi gửi.

Người dùng muốn **theo dõi** user đó (tự lấy video mới mỗi ngày) thì không clone định kỳ bằng tay: thêm vào trang *Theo
dõi kênh* — `POST /api/follows` với `{"url": "<link user>", "account_id": null, "dub": false, "max_videos": 5,
"scan_at": "06:00", "backfill": 5}` (xem README, mục "Theo dõi kênh Douyin"). Video mới luôn thành bài nháp. Hỏi người
dùng trước về lồng tiếng / giờ quét nếu họ chưa nói. Xiaohongshu chưa theo dõi được.

## 3. Chờ

Chạy nền (mỗi video ~2–10 phút, Krillin làm lần lượt từng video):

```bash
python3 .claude/skills/douyin/wait_jobs.py <id> <id> ...
```

Dùng `run_in_background` và chờ thông báo xong, không tự hỏi vòng. Trong lúc chờ có thể trả lời người dùng việc khác.

## 4. Báo kết quả (tiếng Việt, ngắn)

Mỗi link một dòng: việc #, bài Gami #, loại video, thời lượng, và chất lượng.
- `dub: false` → ghi "Không lồng tiếng", kèm kích thước nguồn → ra (`video_info`), không nêu chất lượng Krillin.
- `quality: "completed"` → "Đạt". `needs_review` (thường gặp ở `story` khi giọng trễ quá 5 giây) → "Cần xem lại", không
  phải lỗi nặng.
- Khác → "Chưa đạt" kèm lý do tiếng Việt theo bảng nhãn trong `gami/app/static/link.js` (`LK_REASONS`), ví dụ
  `SEMANTIC_REVIEW_FAILED` = có câu dịch chưa được duyệt nghĩa, `NATURAL_SPEECH_EXCESSIVE_DELAY` = giọng Việt trễ quá 2 giây.
  Với `SEMANTIC_REVIEW_FAILED` / `GLOSSARY_VIOLATION`: đọc `master_translation.json` + `semantic_review.json` của batch
  trong `<thư mục krillin-vietsub>/tasks/studio/<krillin_batch>/items/*/` và nêu câu bị đánh dấu
  (tiếng Trung → bản dịch → ghi chú của reviewer), để người dùng quyết.
- `status: "failed"` → nêu `error`. Lỗi tải Douyin (cookie / quá hạn) thì thử lại một lần:
  `curl -s -X POST http://127.0.0.1:8700/api/link-jobs/<id>/retry`, rồi chờ tiếp.

Kết thúc bằng: bài đang ở dạng nháp, người dùng xem rồi tự lên lịch trong Gami; phụ đề SRT cho CapCut tải ở
`/api/link-jobs/<id>/srt` (việc không lồng tiếng không có SRT; caption là gợi ý từ mô tả gốc, người dùng sửa được, bấm *Tạo lại gợi ý* trong
chi tiết bài để viết lại).

## Không được

- Không đăng công khai, không lên lịch, không chạm điện thoại nếu người dùng không yêu cầu rõ.
- Không tắt nhãn AI của bài lồng tiếng, không bật burn vietsub. Bài không lồng tiếng để nhãn AI tắt như Gami đặt sẵn.
- Không sửa code Krillin/Gami trong skill này; lỗi lặp lại thì báo người dùng.
