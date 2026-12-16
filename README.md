# Gami auto mobile — TikTok, TikTok Lite, TikTok Studio, Facebook, YouTube

Đăng video lên TikTok / Facebook (thước phim) / YouTube (Shorts) từ Mac, chạy trên máy Android thật (Galaxy Z Fold3) qua adb + uiautomator2.
TikTok trên iPhone (jailbreak) chạy qua WebDriverAgent + AutoTouch — xem [iPhone](#iphone-tiktok-ios).

Luồng: `adb push` video vào `DCIM/GamiAuto` → quét media → share intent vào app (giống CapCut/Thư viện
chia sẻ sang) → **Video** → **Tiếp** → dán mô tả → chọn quyền xem → **Nháp** / **Đăng** / dừng lại.
Facebook và YouTube không dùng share intent mà đi bằng nút tạo trong app (xem dưới).

| App (`--app`) | Package | Share vào | Kiểm tra sau khi đăng | Định danh tài khoản |
|---|---|---|---|---|
| `tiktok` | `com.ss.android.ugc.trill` | `…share.SystemShareActivity` | Hồ sơ → tab Video / Video riêng tư → mở 3 ô đầu, đọc `id/desc` | `@username` |
| `lite` | `com.zhiliaoapp.musically.go` | `…creativetool.sysshare.ToolsSystemShareActivity` | Tab **Tôi** → tab đầu (công khai) / tab cuối có ổ khoá (riêng tư) → mở 3 ô đầu, đọc `id/desc` | `@username` |
| `facebook` | `com.facebook.katana` | không share; Trang cá nhân → **Tạo** → **Thước phim** → chọn video theo giờ quay + thời lượng | Trang cá nhân → tab Reels → mô tả của thước phim đầu | tên trang cá nhân (Nguyễn Văn A, Trang…) |
| `youtube` | `com.google.android.youtube` | không share; **Tạo** → *Chọn từ thư viện* (bộ chọn ảnh của hệ thống) → Shorts | Bạn → *Video của bạn* → tab Shorts/Video, chip theo quyền xem → so tiêu đề | `@handle` kênh |
| `studio` | `com.ss.android.tt.creator` | `…share.SystemShareActivity` | Tab **Quản lý** → chụp màn hình → OCR (Vision của macOS, `tools/ocr`) → so dòng đầu caption + giờ đăng của 3 thẻ đầu | tên hiển thị (Studio không hiện @username) |

App ở **hồ sơ chính (user 0)**, và bản nhân bản trong hồ sơ **Island** (`tiktok_island`, `lite_island`,
`studio_island`: cùng package, mở bằng `am start --user N`, video gửi qua URI `content://0@media/…` ở cả `-d` lẫn STREAM).
Hồ sơ Island được nhận theo tên: đúng "Island", hoặc hồ sơ duy nhất có tên chứa chữ đó (vd "GamiIsland").
Dual App / Secure Folder chưa hỗ trợ. Chi tiết: `docs/island-tiktok-apps.md`.

**TikTok (mod)** (`tiktok_mod`, package `com.zhiliaoapp.musically`): TikTok bản quốc tế đã vá bằng ReVanced, cài tay
(đã thử trên S20 Ultra, bản 43.6.2). Giao diện như TikTok nên đi cùng đường với `tiktok` (share intent, hồ sơ, chuyển
tài khoản). Chưa bật chọn nhạc và ẩn video 0 view cho app này (chưa thử trên bản mod). App mod không tự cập nhật qua
Play, và dùng app đã sửa đổi trái điều khoản TikTok — tài khoản dễ bị hạn chế hơn.

Khác biệt cần biết:

- **Lite**: bảng "Chia sẻ lên TikTok" không có trong cây giao diện → script tìm chữ "Video" bằng OCR rồi chạm;
  đôi khi Lite vào thẳng editor. Popup gợi ý follow / "Nhận thông báo" chỉ được đóng bằng back, không bấm đồng ý.
- **Studio**: danh sách bài là React Native, không có text → kiểm tra bằng OCR. Trình chuyển tài khoản nằm ở
  Quản lý → ảnh đại diện → Cài đặt → *Chuyển đổi tài khoản*.
- **Facebook**: share intent vào Facebook đăng không lên (thanh "Đang đăng" chạy rồi biến mất) nên dùng
  trình tạo thước phim trong app. Video được nhận theo dòng "quay vào ngày …, HH:MM, 00:06" (script `touch` file
  sau khi push để video mới nằm đầu thư viện). Quyền xem: `public` = Công khai, `friends` = Bạn bè,
  `private` = Chỉ mình tôi (nằm trong *Xem tất cả*); ô "Đặt làm đối tượng mặc định" luôn được bỏ chọn.
  Facebook chỉ tải lên khi app đang mở, nên script ở lại Bảng feed tới khi hết thanh "Đang tải thước phim lên…".
  Máy có Dual App nên Facebook hiện bộ chọn "Cá nhân/Công việc"; script chỉ dùng app chính.
- **YouTube**: app không có quyền đọc video nên share intent làm app đóng → dùng bộ chọn ảnh của hệ thống (không
  cần cấp quyền; hộp xin quyền được đóng bằng back). Caption → tiêu đề (dòng đầu, ≤100 ký tự); caption dài hoặc
  nhiều dòng thì cả caption vào phần mô tả. Màn chi tiết là Compose không có cây giao diện → đọc/chạm bằng OCR.
  Quyền xem: `public` = Công khai, `friends` = **Không công khai**, `private` = Riêng tư; luôn chọn
  "Không, nội dung này không dành cho trẻ em". YouTube **không có lưu nháp** (`--mode draft` báo lỗi).
- Bài **chỉ mình bạn**: TikTok/Studio có thể hỏi "Xác nhận rằng chỉ có bạn nhìn thấy…" — script bấm *Xác nhận*
  chỉ khi lệnh đăng là `private`.
- Caption được **dán từ clipboard** (ghi đè clipboard của máy), kèm 1 dấu cách cuối để đóng hashtag đang gõ.
  Không dùng `set_text`: Studio hiển thị chữ nhưng không ghi nhận, bài lên không có mô tả. Ngay trước khi bấm
  Đăng script đọc lại ô mô tả; sai (vd. app tự đổi hashtag theo gợi ý) thì dừng, không đăng.

## Cài đặt

```bash
uv venv -p 3.14 .venv && uv pip install -p .venv -r requirements.txt
```

Máy cần: cắm USB, bật USB debugging, màn hình đã mở khoá, app đã đăng nhập ở hồ sơ chính (user 0) và
đã được cấp quyền **Ảnh và video → Cho phép tất cả** (thiếu quyền thì Android hiện hộp thoại xin quyền —
script không tự bấm, sẽ dừng với lỗi nói rõ app nào đang xin quyền).

OCR cần macOS + Xcode Command Line Tools; `tools/ocr` tự biên dịch từ `tools/ocr.swift` ở lần chạy đầu.

## iPhone (TikTok iOS)

`--app ios_tiktok` (`gami/ios.py`) đăng bằng app **TikTok** (`com.ss.iphone.ugc.Ame`) trên iPhone cắm USB. Đã chạy
trên iPhone 6s, iOS 15.8.4, jailbreak Dopamine (roothide), giao diện tiếng Việt.

Cần có trên iPhone:

- **WebDriverAgent** cài qua TrollStore (`com.facebook.WebDriverAgentRunner.xctrunner`).
- **AutoTouch** 8.5 (cần jailbreak), bật *Settings → Web Server*.
- App **3uTools** (`notes.3u`): thư mục Documents của nó hiện trong app Tệp — video được đẩy vào đây.
- TikTok đã đăng nhập sẵn (chưa hỗ trợ chuyển tài khoản trên iOS: tài khoản khác với bài → dừng, báo lỗi).

Cần có trên Mac: `pymobiledevice3` (`uv tool install pymobiledevice3`; đường dẫn khác thì đặt `GAMI_PMD3`) và
Developer Disk Image của đúng bản iOS ở `~/Developer/ddi/<x.y>/DeveloperDiskImage.dmg(.signature)` (đổi bằng `GAMI_DDI_DIR`).

Luồng: mount DDI nếu thiếu → khởi động lại WDA (`dvt xcuitest`, cổng 8100) → kiểm tra AutoTouch (cổng 8080 → 18080
trên Mac) → đẩy video vào Documents của 3uTools → mở bằng `shareddocuments://` (Quick Look, không tự phát)
→ **Chia sẻ** → **TikTok** → **Video** → **Tiếp** → gõ mô tả → quyền xem → *Tùy chọn khác* → nhãn AI → **Đăng**/**Nháp**
→ hồ sơ → tab *Bài đăng* / *Riêng tư*, so caption của các ô.

- WDA treo mọi lệnh khi màn hình đang phát video (feed, trình chỉnh sửa). Ở các màn đó script chạm bằng AutoTouch
  và đọc màn hình bằng ảnh chụp (DVT) + OCR; WDA chỉ dùng ở app Tệp, bảng chia sẻ, màn Đăng và hồ sơ.
- Hộp thoại "TikTok muốn truy cập Ảnh" luôn được bấm **Từ chối** — bài vẫn đăng được.
- Web Server của AutoTouch hay chết sau khi iPhone/usbmuxd khởi động lại dù công tắc vẫn bật: script mở AutoTouch
  và tắt/bật lại công tắc. Jailbreak tắt (sau khi khởi động lại máy) thì AutoTouch không chạy — bật lại trong
  Dopamine bằng tay.
- Lỗi trước khi bấm Đăng: script quay lại → *Hủy bỏ* bài đang soạn. File tạm trong Documents được xoá sau mỗi lượt
  (trừ `--mode stop` thành công).
- Cắm nhiều iPhone: chỉ rõ UDID bằng `-s` (xem `pymobiledevice3 usbmux list`).

```bash
.venv/bin/python -m gami --app ios_tiktok -s <UDID> post video.mp4 --caption "..." --visibility private --ai-label --mode stop
```

Trong app web, iPhone hiện ở *Thiết bị* như máy Android (khoá theo UDID): *Đồng bộ tài khoản* đọc @username trên
hồ sơ TikTok, *Xem màn hình* chụp qua DVT; bộ chạy lịch chạy bài `ios_tiktok` khi iPhone đang cắm USB.

## App quản lý (web)

```bash
.venv/bin/python -m gami.app          # mở http://127.0.0.1:8700
```

| Mục | Làm gì |
|---|---|
| **Tổng quan** | Thiết bị (kết nối / đang chạy bài nào), số bài theo trạng thái, bài cần xem lại, bài sắp chạy |
| **Bài đăng** | Lọc theo trạng thái / tài khoản. Sửa, Lên lịch / Đổi giờ, Chạy ngay, Về nháp, Nhân bản, Xoá, xem ảnh màn hình kết quả |
| **Tạo bài** | Chọn 1 hoặc nhiều video từ máy hoặc **Google Drive** (nhiều video = nhiều bài cùng caption), tài khoản, quyền xem; *Đăng bài* hoặc *Lưu vào Nháp TikTok*; *Lưu nháp trong app* / *Hẹn giờ* (kèm "cách nhau N phút") / *Chạy ngay* |
| **Từ link** | Dán link Douyin → KrillinAI dịch & lồng tiếng → Gami tạo bài; tắt lồng tiếng thì chỉ chuyển khung 9:16; dán link trang user để clone nhiều video (xem mục bên dưới) |
| **Tài khoản** | Nhãn, *hashtag kênh*, *thư mục Drive* riêng, **ghi chú** (user Douyin lấy video clone, link chưa chuyển — nút *Đưa sang Từ link* điền sẵn các link Douyin trong ghi chú), số bài/ngày, giãn cách tối thiểu, độ lệch giờ ±, bật/tắt; xem số bài hôm nay và số bài đang chờ; **Xoá** tài khoản lỗi / không còn trên máy. Xem dạng *Thẻ* hoặc *Danh sách* (mỗi kênh một hàng, bấm để mở cài đặt) |
| **Thiết bị** | Đồng bộ tài khoản, xem màn hình máy, **Điều khiển** (cửa sổ scrcpy trên Mac), đặt tên, chọn proxy cho máy Android |
| **Proxy** | Dán danh sách proxy, kiểm tra IP ra ngoài / quốc gia / nhà mạng (xem mục *Proxy cho máy Android*); gán cho máy ở trang Thiết bị, cho từng tài khoản ở trang Tài khoản |

**Nhiều tài khoản / nhiều app:** **Đồng bộ tài khoản** đọc trình *Chuyển đổi tài khoản* của từng app đã cài
(TikTok, TikTok Lite, Studio) trên máy (~1 phút). Mỗi cặp (app, tài khoản) là 1 dòng riêng với giới hạn riêng —
cùng một tài khoản TikTok đăng nhập ở cả TikTok và Lite sẽ thành 2 dòng, giới hạn bài/ngày **không** cộng gộp.

**Xoá tài khoản** (nút *Xoá* trên thẻ tài khoản): tài khoản biến khỏi trang Tài khoản và các ô chọn kênh. Bài đã chạy vẫn
giữ trong lịch sử, kèm tên tài khoản (*· đã xoá*). Bài chưa chạy (nháp, hẹn giờ, lỗi, huỷ) thành nháp *chưa chọn tài khoản*
để gán kênh khác, việc *Từ link* chưa xong sẽ tạo bài không tài khoản. Không xoá được khi tài khoản đang chạy bài hoặc đang
quét video 0 view. Tài khoản còn đăng nhập trên máy thì lần **Đồng bộ** sau sẽ hiện lại: chỉ muốn ngừng đăng thì tắt công tắc.
Thêm tài khoản = đăng nhập trong app trên máy, rồi bấm **Đồng bộ tài khoản**. Không ngồi cạnh máy thì bấm **Điều khiển**
ở trang Thiết bị: Gami mở cửa sổ scrcpy trên màn hình Mac để tự đăng nhập / cấp quyền (máy ở hub: Gami mở thêm đường hầm
SSH cổng 27190+ và dùng bản nhẹ 1200px, 3 Mbps, tắt màn hình thật; xem `gami/app/remote.py`). Cần `brew install scrcpy`.
Trước mỗi bài, bộ chạy mở đúng app, chuyển sang đúng tài khoản và kiểm tra lại trước khi đăng. App trên máy chỉ đăng
nhập đúng một tài khoản (theo lần **Đồng bộ** gần nhất) thì bỏ bước này, đăng thẳng (nhanh hơn 15–45 s mỗi bài; log ghi
"chỉ có tài khoản … bỏ qua bước kiểm tra tài khoản"). Đăng nhập thêm tài khoản trên máy thì bấm Đồng bộ lại, để Gami biết
app đã có nhiều tài khoản và kiểm tra lại trước mỗi bài.

**Bộ chạy lịch** (chạy nền trong app, 10 giây/lần):

- Mỗi thiết bị chạy 1 bài một lúc; nhiều thiết bị chạy song song.
- Bài *hẹn giờ*: giờ chạy = giờ hẹn ± độ lệch ngẫu nhiên của tài khoản; chờ nếu đã đủ bài/ngày
  hoặc chưa đủ giãn cách (lý do chờ hiện ngay dưới trạng thái). Bài *Chạy ngay* bỏ qua hai giới hạn này.
- Lỗi **trước** khi bấm Đăng: tự thử lại sau 10 phút, tối đa 3 lần rồi chuyển *Lỗi*.
- Lỗi **sau** khi bấm Đăng, hoặc không thấy bài trên hồ sơ: chuyển *Chưa xác nhận*, **không** tự thử lại
  (tránh đăng trùng). Xem tay rồi bấm *Đã lên ✓* / *Không lên*.
- Tắt app khi đang chạy bài → lần mở sau bài đó thành *Chưa xác nhận*.

Dữ liệu: `data/gami.db` (SQLite), video tải lên ở `data/media/` (video Google Drive không lưu ở đây), log ở `logs/gami.log`,
ảnh màn hình ở `debug/`. Xoá bài trong app không xoá bài đã đăng trên TikTok.

App chỉ nghe ở `127.0.0.1`, không có đăng nhập — đừng mở ra mạng ngoài (`--host 0.0.0.0`) nếu chưa thêm xác thực.

## Dòng lệnh

### Đăng 1 video

```bash
# Dừng ở màn hình Đăng để kiểm tra (mặc định)
.venv/bin/python -m gami post samples/test.mp4 --caption "Mô tả #hashtag"

# Lưu nháp
.venv/bin/python -m gami post video.mp4 --caption "..." --mode draft

# Đăng thật, chỉ mình bạn xem
.venv/bin/python -m gami post video.mp4 --caption-file caption.txt --visibility private --mode post
```

`--visibility`: `public` | `friends` | `private` (bỏ trống = giữ mặc định của app).
`--ai-label`: bật công tắc **"Nội dung do AI tạo"** (màn Đăng → *Tùy chọn khác* → *Cài đặt nâng cao*) trước khi
đăng; lần đầu TikTok hiện bảng giải thích, script bấm *Đã hiểu*. Chỉ có cho các app TikTok (đã thử trên Lite);
Facebook/YouTube chưa hỗ trợ → script dừng trước khi đăng. Trong app web: công tắc *Gắn nhãn "Nội dung do AI tạo"*
ở bước *Đăng lên* và trong ngăn chi tiết bài (cột `posts.ai_label`; JSONL: `"ai_label": true`).
Chọn app: `--app tiktok|lite|studio|facebook|youtube|ios_tiktok` đặt **trước** lệnh con, vd. `python -m gami --app studio post …`.
Nhiều máy: thêm `-s <serial>` (xem `adb devices`; iPhone: UDID).

#### Kiểm tra sau khi đăng

Với `--mode post`, sau khi bấm Đăng script tự kiểm tra theo bảng ở đầu trang (TikTok/Lite: hồ sơ, mở 3 ô đầu,
so `id/desc`; Studio: OCR tab Quản lý, chỉ nhận thẻ đăng trong 10 phút gần đây). Chưa thấy thì 15s thử lại,
tối đa 180s (upload chạy nền).

- Thấy bài → trạng thái `verified`, xoá bản video tạm trong `DCIM/GamiAuto` trên máy (giữ lại: `--keep-remote`).
- Không thấy → `unverified`, giữ file trên máy, thoát mã 2 — cần xem tay.
- Bỏ bước này: `--no-verify` (trạng thái `posted`).

Mã thoát: 0 = ok, 1 = lỗi trước khi bấm Đăng, 2 = đã bấm Đăng nhưng chưa xác nhận được (kể cả lỗi sau khi bấm).

#### Log

- `logs/gami.log`: log chi tiết mọi lần chạy.
- `logs/posts.jsonl`: mỗi lượt 1 dòng — `time, app, video, caption, visibility, mode, status, detail, screenshot`.
  `status`: `ready` | `drafted` | `posted` | `verified` | `unverified` | `error`.
- `debug/`: ảnh màn hình + cây giao diện (`*_ready`, `*_done`, `*_verified`, `*_unverified`, `*_error`).

### Đăng theo lịch (file JSONL)

File JSONL, mỗi dòng 1 bài (xem `queue/tiktok.example.jsonl`):

```json
{"id": "2026-10-23-a", "video": "videos/a.mp4", "caption": "...", "at": "2026-10-23 19:30", "visibility": "public", "mode": "post"}
```

```bash
.venv/bin/python -m gami queue queue/tiktok.jsonl --daily-limit 3 --min-gap 120 --jitter 20
```

- Giờ đăng thực tế = `at` ± `jitter` phút (ngẫu nhiên, cố định cho từng bài).
- Tối đa `daily-limit` bài/ngày, cách nhau ít nhất `min-gap` phút, mỗi vòng 1 bài.
- Trạng thái lưu ở `queue/tiktok.state.json` nên chạy lại không đăng trùng; lỗi 3 lần thì bỏ qua bài đó.
  Mỗi bài có `status` (done khi đã bấm Đăng) và `result` (`verified`/`unverified`/…), `detail`, `screenshot`.
  Bài `unverified` vẫn tính là done để không đăng trùng — lọc `result` để xem tay.
- Thêm `"verify": false` vào 1 dòng để bỏ bước kiểm tra cho bài đó.
- `--once` chạy 1 vòng rồi thoát, để gọi từ cron/launchd mỗi vài phút thay vì để tiến trình chạy liên tục.

## Từ link: Douyin → KrillinAI → bài đăng

Trang **Từ link** trong app web: dán 1 hoặc nhiều link Douyin (dán cả đoạn chia sẻ cũng được, tối đa 20 link). Mỗi link thành 1 bài:

1. Gami gửi link sang dashboard **KrillinAI** (`http://127.0.0.1:8888`, repo `krillin-vietsub`). Krillin tải video,
   nhận dạng lời tiếng Trung, dịch sang tiếng Việt và lồng tiếng. Mặc định: giọng *Ngọc Huyền*, dịch *Chất lượng cao*,
   profile LLM đầu tiên đã lưu trên dashboard. Krillin **không** gắn phụ đề vào video (`embed_subtitles: false`).
2. Krillin xong → Gami tải `video_hoan_chinh.mp4` và file phụ đề tiếng Việt, đưa video về khung dọc **1080×1920**
   (video ngang/vuông: *Nền mờ* mặc định, hoặc *Cắt giữa* / *Giữ nguyên*; âm thanh giữ nguyên bản phối của Krillin).
3. Gami tạo bài với nhãn **“Nội dung do AI tạo” bật sẵn** (tắt được khi sửa từng bài). Caption = phụ đề
   tiếng Việt đã dịch + **hashtag kênh** (đặt ở trang *Tài khoản* hoặc ngay trên trang *Từ link*). Đổi kênh của bài
   thì khối hashtag cuối caption đổi theo, trừ khi bạn đã tự sửa caption.
   **Tối đa 4 hashtag** cả caption (TikTok không đăng bài quá số đó; hằng số `MAX_HASHTAGS` ở `gami/hashtags.py`):
   hashtag kênh giữ trước, hashtag gợi ý chỉ lấp chỗ còn trống, bỏ trùng không phân biệt hoa thường. Hashtag kênh quá 4
   thì Gami không lưu. Ô sửa caption / ô tạo bài của kênh TikTok báo đỏ và không cho lưu khi caption quá 4 hashtag.
   Bài TikTok quá 4 hashtag (bất kể nguồn) không vào được hàng chờ: API từ chối khi tạo bài đăng ngay / hẹn giờ, sửa
   bài đang hẹn, *Chạy ngay* / *Đổi giờ*; bài cũ đã ở hàng chờ thì worker chuyển sang *Lỗi* trước khi mở máy, không tính
   lượt chạy. Nháp vẫn lưu được.
4. Bài vào **nháp**, **đăng khi xong** (chạy ngay) hoặc **hẹn giờ** tuỳ lựa chọn. Không chọn kênh = nháp chung.
   Chỉ kênh gắn được nhãn AI mới hiện (TikTok, TikTok Lite, TikTok Studio, TikTok iOS). Quyền xem mặc định *Chỉ mình tôi*;
   chọn *Công khai* kèm đăng khi xong / hẹn giờ thì app hỏi lại trước khi gửi.

**Cổng chất lượng:** chỉ tự lên lịch khi Krillin báo *đạt*. Krillin báo *chưa đạt* (vẫn có video) → bài luôn nằm ở
nháp kèm cảnh báo; xem lại video (sửa câu dịch trên dashboard Krillin rồi bấm *Tải lại video từ Krillin* nếu cần)
trước khi lên lịch. Nguồn dưới 1080p (Douyin thường 720p): mặc định tự bấm *Tiếp tục với nguồn thấp*; tắt công tắc
thì việc dừng ở *Chờ xác nhận nguồn* với nút *Tiếp tục* / *Bỏ qua*.

**Tắt tiếng gốc:** công tắc *Tắt tiếng gốc* ở bước 2, dưới *Loại video* (chỉ có khi bật lồng tiếng, mặc định tắt; API:
`"mute_original": true`). Bật thì Gami gửi Krillin `audio_mix` mode `replace`: video ra **chỉ còn giọng lồng tiếng
Việt**, bỏ cả nhạc nền lẫn giọng Trung. Hợp với video nói liên tục, khi giọng Trung còn lẫn dưới giọng Việt. *Loại video*
vẫn quyết định mức rút gọn lời Việt cho khớp nhịp. Tắt (mặc định) thì trộn như cũ: bản HQ giữ nhạc nền và giọng Trung
nhỏ theo *Loại video*, bản *Nhanh* trộn nguyên âm thanh gốc dưới giọng Việt. Việc bật tuỳ chọn này hiện *tắt tiếng gốc*
trong danh sách việc và chi tiết bài. Chỉ có hiệu lực lúc gửi sang Krillin: *Tải lại video từ Krillin* không đổi bản phối.

**Tắt lồng tiếng:** công tắc *Dịch & lồng tiếng Việt* ở bước 2 (mặc định bật; API: `"dub": false`). Khi tắt, Gami
**không gọi Krillin**: không tách giọng, không dịch, không TTS, nên việc vẫn chạy khi Krillin tắt. Gami tự tải video gốc:
- link Douyin: chạy bộ tải Chromium ẩn danh của Krillin (`douyin_source_downloader.py`) như một script độc lập, không cần
  dashboard :8888 (yt-dlp bị Douyin chặn vì đòi cookie);
- trang khác: tải bằng yt-dlp.

Sau đó Gami làm bước *Video ngang → khung dọc 9:16* (*Nền mờ* / *Cắt giữa* / *Giữ nguyên*). Video dọc sẵn vẫn là khung
dọc, chỉ đưa về 1080×1920. Tiếng gốc giữ nguyên. Bài tạo ra:
- có `source = "link"`, hiện *Không lồng tiếng* trong danh sách việc và trong chi tiết bài;
- caption điền sẵn **gợi ý tiếng Việt** viết từ mô tả gốc của video (xem dưới), không có SRT;
- nhãn AI **tắt sẵn** (video gốc, không có giọng hay bản dịch do AI tạo; bật được khi sửa từng bài);
- không qua cổng chất lượng: chọn *Đăng khi xong* / *Hẹn giờ* thì bài lên lịch ngay khi video xong.

**Caption gợi ý (không lồng tiếng):** song song với lúc tải video, Gami đọc mô tả gốc (Douyin: mở trang video bằng Chrome
ẩn danh, chặn tải video, đọc `<title>`, khoảng 35 giây; trang khác: yt-dlp) rồi nhờ Claude qua shim Krillin
(`ai.krillin.claude-shim`, :20140) viết lại thành caption TikTok tiếng Việt ngắn, giữ ý, không bịa thêm. Hashtag gốc
được dịch sang hashtag Việt không dấu (vd. `#武侠` → `#kiemhiep`), đặt trước hashtag kênh, chỉ lấp chỗ hashtag kênh còn trống (tổng tối đa 4), bỏ trùng; @nhắc
tên, dòng nhạc và quảng cáo nền tảng bị bỏ. Không lấy được mô tả hoặc Claude lỗi thì bài vẫn tạo, caption chỉ có hashtag
kênh, lý do hiện trong chi tiết bài. Chi tiết bài có mục *Mô tả gốc* và nút **Tạo lại gợi ý** (`POST
/api/link-jobs/<id>/suggest`, `{"account_id": …, "refetch": false}`): viết lại vào ô caption, bấm *Lưu thay đổi*
mới lưu vào bài. Douyin đôi khi chặn phiên ẩn danh — bấm lại là thử phiên mới.

Trạng thái: *Chờ tải video* → *Đang tạo bài* (tải video gốc, chuyển khung) → *Đã tạo bài*. Lỗi tải tự thử lại 3 lần. File
tải hỏng (chuyển khung báo lỗi) bị xoá để lần sau tải lại. Xong thì video gốc bị xoá, chỉ giữ bản 9:16 trong `data/media/`.

**Logo watermark:** mỗi kênh TikTok có ô *Logo watermark* trên thẻ ở trang *Tài khoản* (hoặc nút *Chỉnh* dưới ô
hashtag trên trang *Từ link*). Tải ảnh logo lên (PNG nền trong suốt là đẹp nhất; JPG/WebP cũng được; viền trong suốt
thừa được cắt bỏ), chọn vị trí (trên / giữa / dưới × trái / phải), độ đậm, cỡ (rộng theo % khung) và xem trước trên
khung hình thật của kênh. Logo được gắn vào video bài Từ link (lồng tiếng hay không) **lúc chạy bài**, theo kênh thực sự
đăng: video trong `data/media/` giữ nguyên, bản có logo nằm ở `data/watermark-tmp/` và bị xoá khi chạy xong. Vì vậy bài
tạo khi chưa chọn kênh hoặc đổi kênh sau vẫn mang đúng logo, và đổi logo / vị trí áp cho cả bài chưa chạy. Bài tải
lên từ máy và bài Google Drive không gắn logo. Mất file logo hoặc ffmpeg lỗi thì bài thử lại như lỗi trước khi bấm Đăng,
không đăng khi thiếu logo. Gắn logo mã hoá lại hình (libx264 CRF 18, video 1 phút mất vài giây); tiếng giữ nguyên.
Logo lưu ở `data/watermarks/`.

**Phụ đề cho CapCut:** mỗi việc xong có nút **SRT** (cả trong chi tiết bài) để tải `phu_de_tieng_viet.srt` — làm
vietsub trong CapCut, Gami không burn phụ đề.

**Link đã làm rồi:** dán link xong, mỗi link hiện ngay *đã làm · bài #…* (video đã lồng tiếng — gửi lại sẽ tạo thêm
bài, app hỏi lại trước khi gửi; nút *Bỏ khỏi ô* xoá các link đó), *đang làm* hoặc *trùng link trên* (bỏ qua), *lần
trước lỗi*. Gami so theo **mã video** chứ không theo chữ của link: link rút gọn `v.douyin.com/…` / `xhslink.com/…`
được mở 1 lần để đọc chuyển hướng (không tải trang), nên link rút gọn và link đầy đủ (`douyin.com/video/<id>`,
`xiaohongshu.com/explore/<id>`…) của cùng video vẫn nhận ra nhau. Không mở được link rút gọn (mất mạng) thì tạm so
theo đúng link, lần kiểm tra sau mở lại.

**Clone trang user Douyin:** dán link trang user (`douyin.com/user/…`, hoặc link rút gọn mở ra trang user) vào ô link
→ hiện khung *Trang user Douyin*: chọn số video (mặc định 20, tối đa 100) rồi bấm *Lấy danh sách video*. Gami đọc trang
user bằng Chrome ẩn (đọc API danh sách mà chính trang Douyin gọi, cuộn trang để lấy trang kế; không tải video), hiện ảnh
bìa + mô tả, chọn sẵn N video mới nhất chưa làm. Bấm *Gửi* → mỗi video thành 1 việc với tuỳ chọn của form (lồng tiếng,
kênh, giờ đăng), mô tả gốc lưu sẵn cho caption gợi ý. Video đã làm hoặc đang làm (cùng mã video) không chọn được và
server cũng bỏ qua, nên clone lại cùng user chỉ ra video mới. Bài ảnh (图文) bỏ qua. Douyin chỉ trả danh sách video cho
phiên **đã đăng nhập**: lần đầu bấm *Đăng nhập Douyin* → Gami mở 1 cửa sổ Chrome riêng (hồ sơ `data/douyin-chrome`,
không dùng chung Chrome của bạn) để quét QR bằng app Douyin, đăng nhập xong cửa sổ tự đóng. Nên dùng tài khoản Douyin
phụ. Douyin đòi captcha / phiên hết hạn thì bấm *Đăng nhập lại* và tự xử lý trong cửa sổ đó. Thỉnh thoảng Douyin chặn
tạm danh sách video (403 *Sign Invalid*): Gami tự đóng Chrome ẩn rồi mở lại, chờ giãn dần, tối đa 3 lần (khung báo
*Douyin đang chặn tạm…*). Vẫn bị chặn thì đợi vài phút rồi bấm lại.

Trạng thái việc: *Chờ gửi Krillin* → *Krillin đang làm* (tiến độ sao từ Krillin) → [*Chờ xác nhận nguồn*] →
*Đang tạo bài* → *Đã tạo bài* / *Lỗi* / *Đã huỷ*. Krillin chưa chạy thì việc chờ ở *Chờ gửi* và tự gửi khi Krillin
bật lại (mở Docker Desktop, bật container Krillin). Lỗi khi tải / chuyển khung tự thử lại 3 lần; *Thử lại* trên việc
lỗi chạy tiếp từ bước hỏng (Krillin giữ tiến độ). Tình trạng Krillin hiện ở thanh bên và thẻ trên *Tổng quan*.

| Biến môi trường | Mặc định | Ý nghĩa |
|---|---|---|
| `GAMI_KRILLIN_URL` | `http://127.0.0.1:8888` | Địa chỉ dashboard Krillin |
| `GAMI_KRILLIN_LLM_PROFILE` | `claude-code` | `profile_id` LLM trên dashboard Krillin dùng để dịch; không có profile đó hoặc đặt rỗng = profile đầu tiên |
| `GAMI_KRILLIN_POLL_SEC` | `15` | Chu kỳ hỏi tiến độ Krillin (giây) |
| `GAMI_NO_KRILLIN=1` | — | Tắt luồng nền "Từ link" (vẫn xem được danh sách việc) |
| `GAMI_DOUYIN_DOWNLOADER` | `~/krillin-vietsub/douyin_source_downloader.py` | Bộ tải Douyin của Krillin, dùng khi tắt lồng tiếng |
| `CHROMIUM_PATH` | `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome` | Chrome cho bộ tải Douyin và đọc trang user Douyin |
| `GAMI_DOUYIN_PROFILE` | `<GAMI_DATA_DIR>/douyin-chrome` | Hồ sơ Chrome đã đăng nhập Douyin, dùng để đọc danh sách video trang user |
| `GAMI_XHS_PROFILE` | `<GAMI_DATA_DIR>/xhs-chrome` | Hồ sơ Chrome đã đăng nhập rednote: đọc trang user, trang bài và tải video XHS |
| `GAMI_YTDLP` | `yt-dlp` trong `PATH` | yt-dlp cho link không phải Douyin khi tắt lồng tiếng |
| `GAMI_CAPTION_SUGGEST` | `1` | `0` = không viết caption gợi ý cho bài không lồng tiếng (caption chỉ có hashtag kênh) |
| `GAMI_CAPTION_LLM_URL` | `http://127.0.0.1:20140/v1/chat/completions` | API kiểu OpenAI để viết caption gợi ý (mặc định shim Claude của Krillin) |
| `GAMI_CAPTION_LLM_MODEL` | `claude-sonnet-5-5` | Model gửi kèm khi gọi API trên |

File của việc (video gốc từ Krillin, SRT) ở `data/link_jobs/<id>/`; video đã chuyển khung ở `data/media/`.
Bài lồng tiếng không dùng mô tả gốc (caption từ phụ đề dịch); bài không lồng tiếng lưu mô tả gốc ở `link_jobs.source_caption`.

### Theo dõi kênh Douyin / Xiaohongshu (rednote)

Trang *Theo dõi kênh* (`gami/app/follows.py`, `static/follow.js`): dán link trang user Douyin (`douyin.com/user/…`,
`v.douyin.com/…`) hoặc Xiaohongshu / rednote (`xiaohongshu.com/user/profile/…`, `rednote.com/user/profile/…`,
`xhslink.com/…`) để Gami **mỗi ngày tự quét
video mới** của user đó và kéo về thành **bài nháp** qua đúng luồng "Từ link" ở trên (tải, lồng tiếng nếu bật, chuyển
khung 9:16, caption gợi ý từ mô tả gốc + hashtag kênh, tối đa 4 hashtag). Không bao giờ tự hẹn giờ hay tự đăng.

- Mỗi kênh có: kênh Gami nhận bài (để trống = nháp chung), bật/tắt lồng tiếng (+ loại video), kiểu khung, ai được xem,
  bật/tắt theo dõi, *Tối đa / lần* (số video mới nhất kéo về mỗi lần quét, mặc định 5), *Giờ quét* mỗi ngày (mặc định
  06:00, giờ máy Mac). Lúc thêm kênh chọn *Lần đầu lấy luôn* N video mới nhất đang có (0 = chỉ ghi mốc). Sửa thẳng trên
  thẻ kênh, lưu ngay.
- Video mới = đăng sau mốc lần quét trước (giờ đăng của video mới nhất đã thấy). Gami đọc trang user tới khi gặp video cũ
  hơn mốc. Video quá *Tối đa / lần* được ghi lại với nhãn *Bỏ qua · quá số mỗi lần*, bấm *Kéo về* trong *Video đã thấy*
  nếu muốn. Mọi video đã thấy được nhớ (bảng `follow_videos`, kể cả sau khi bỏ theo dõi kênh), video đã có việc "Từ link"
  đang chạy / đã xong (kể cả dán tay) bị bỏ qua, nên không bao giờ tạo bài trùng.
- Không dồn việc nặng: video mới xếp hàng, mỗi lần chỉ đưa 1 video sang "Từ link" và chỉ khi không còn việc "Từ link"
  nào đang chạy và hàng chờ Krillin trống — việc dán tay luôn được làm trước.
- *Quét ngay* trên từng kênh, *Quét tất cả ngay* trên đầu trang. Quét lần lượt từng kênh, dùng chung hồ sơ Chrome
  `data/douyin-chrome` với clone trang user (đang mở cửa sổ đăng nhập / đang đọc trang user thì chờ). Kênh lỗi (mạng,
  captcha, bị chặn) hiện lỗi đỏ trên thẻ kênh và số đỏ ở thanh bên, tự thử lại sau 60 phút (tối đa 3 lần mỗi ngày), không
  ảnh hưởng kênh khác hay bộ chạy lịch. Chưa đăng nhập / phiên Douyin hết hạn: bấm *Đăng nhập Douyin*, đăng nhập xong
  các kênh đang chờ được quét lại ngay.
- **Xiaohongshu (rednote)** (`gami/xhs_user.py`, `gami/app/xhs_users.py`): từ Việt Nam xiaohongshu.com chuyển sang
  rednote.com; khách chưa đăng nhập chỉ thấy trang đầu với mã bài bị xoá trắng, trang kế trả -101, trang bài trả 404 —
  nên phải bấm *Đăng nhập rednote* trên trang Theo dõi kênh: Gami mở cửa sổ Chrome riêng (hồ sơ `data/xhs-chrome`, đổi bằng
  `GAMI_XHS_PROFILE`) ở rednote.com, tự bấm "Đăng nhập" cho hiện mã QR, quét bằng app 小红书 (☰ → 扫一扫); thấy tài khoản
  thật thì cửa sổ tự đóng. Nên dùng tài khoản phụ. Sau đó Chrome headless dùng lại hồ sơ đó để đọc trang user (trang đầu
  trong `__INITIAL_STATE__`, trang kế qua API `user_posted`). rednote báo phiên hết (-101 / khách) thì kênh hiện
  *Chưa đăng nhập rednote*, đăng nhập lại xong quét lại ngay. Chỉ kéo bài **video** (bài ảnh bỏ qua); mã video
  `xhs:<mã bài>`. Hồ sơ rednote có khoá riêng: đang bận thì kênh rednote chờ, kênh Douyin vẫn quét.
- Video bài XHS (cả việc dán tay "Từ link" lẫn theo dõi kênh) do **Gami tự tải** bằng hồ sơ đã đăng nhập: mở trang bài
  (link phải kèm `xsec_token`, link trong danh sách bài có sẵn; link rút gọn `xhslink.com` được mở ra trước), lấy luồng
  video h264 rồi tải thẳng từ CDN. Tắt lồng tiếng: tải ở bước hoàn tất như Douyin. Bật lồng tiếng: tải xong đẩy file lên
  Krillin (`POST /api/uploads`, batch kiểu `upload`) vì yt-dlp của Krillin không có cookie rednote. Mô tả gốc (tiêu đề +
  mô tả bài) dùng cho caption gợi ý. Link trang user XHS dán vào "Từ link" không thành việc (báo sang Theo dõi kênh).

| Biến môi trường | Mặc định | Ý nghĩa |
|---|---|---|
| `GAMI_FOLLOW` | `1` | `0` = không tự quét (vẫn quản lý được danh sách) |
| `GAMI_FOLLOW_AT` | `06:00` | Giờ quét mặc định cho kênh mới thêm |

## Sao chép kênh TikTok sang Facebook / YouTube Shorts / Instagram

Kênh TikTok đã có tương tác thì đăng lại bài tốt ở nền tảng khác (`gami/app/xposts.py`, `gami/xpost.py`,
`static/xpost.js`). Trên thẻ kênh TikTok ở trang *Tài khoản*, bấm *Sao chép sang kênh khác*, chọn kênh đích.

- Mỗi ngày lúc 07:30 Gami đọc trang TikTok công khai của kênh, khớp video với bài đã đăng qua Gami (giờ đăng + caption),
  lưu lượt xem / thích, rồi bài đạt ngưỡng (mặc định ≥ 500 lượt xem, đăng được ≥ 24 giờ, không quá 60 ngày) thành
  **bài nháp** ở từng kênh đích. Không bao giờ tự hẹn giờ hay tự đăng. Chỉ bài đăng qua Gami (video gốc không logo
  TikTok); bài riêng tư trên TikTok không có lượt xem công khai, sao chép tay được. *Quét ngay* để đọc lại ngay.
- Mỗi bài TikTok chỉ chép sang mỗi kênh đích 1 lần (bảng `xposts`), kể cả khi bản sao chép bị xoá; tick bài rồi *Sao chép
  lại* để tạo lại. Tick bài + *Sao chép bài đã chọn* để chép tay, bỏ qua ngưỡng.
- Caption chuyển cho từng nền tảng: bỏ @nhắc tên và hashtag kiểu TikTok (#fyp, #xuhuong…), kênh đích có *Hashtag kênh*
  thì thay hashtag kênh nguồn bằng hashtag kênh đích, giới hạn số hashtag; YouTube có dòng đầu làm tiêu đề (≤ 100 ký tự). Video quá dài bị bỏ qua
  (Facebook Reels 90 giây, Shorts / Reels Instagram 3 phút).
- **Facebook**: đăng bằng app Facebook trên máy như cũ (fanpage: đồng bộ app ở trang Thiết bị). Facebook chưa gắn được nhãn
  AI tự động: bản sao chép của bài có nhãn AI giữ nhãn và không hẹn giờ được tới khi bạn tắt nhãn AI của bài.
- **YouTube Shorts / Instagram Reels**: đăng bằng **Chrome trên Mac** (`gami/web_post.py`), không cần app trên máy. *Thêm
  kênh YouTube / Instagram* ở trang Tài khoản, rồi bấm *Đăng nhập* trên thẻ kênh: Gami mở cửa sổ Chrome riêng của kênh
  (`data/web-chrome/<id>`), **bạn tự đăng nhập** trong đó — Gami không thấy, không lưu mật khẩu. Lúc đăng, Gami kiểm tra
  trang đang ở đúng kênh đã đăng nhập (mã kênh YouTube / mã người dùng Instagram) rồi mới đăng.
- Mỗi kênh web chọn được **proxy riêng** (danh sách ở trang Proxy, HTTP hoặc SOCKS5 có mật khẩu): Chrome ra mạng qua proxy
  cục bộ `gami/local_proxy.py`; proxy lỗi hoặc vẫn ra IP nhà thì Gami không mở Chrome. Không chọn = mạng của Mac. Nút *IP*
  trên thẻ kênh cho xem IP ra ngoài.
- Nhãn AI: YouTube trả lời "Nội dung bị thay đổi / tạo bằng AI", Instagram bật công tắc "Nhãn AI"; không tìm thấy chỗ gắn
  nhãn thì dừng trước khi đăng. YouTube *Riêng tư / Không công khai / Công khai* như chọn trong bài; Instagram chỉ đăng
  công khai.

| Biến môi trường | Mặc định | Ý nghĩa |
|---|---|---|
| `GAMI_XPOST` | `1` (`0` khi `GAMI_NO_WORKER=1`) | `0` = không tự quét hằng ngày |
| `GAMI_XPOST_AT` | `07:30` | Giờ quét hằng ngày |
| `GAMI_WEB_HEADFUL` | — | `1` = hiện cửa sổ Chrome lúc đăng YouTube / Instagram (để xem / gỡ lỗi) |

## Video từ Google Drive

Bài tạo từ Drive chỉ lưu **tham chiếu** (mã file, tên, dung lượng, thời lượng); video không nằm trên Mac.
Đến giờ chạy bài mới tải, xong là xoá.

**Tạo bài → Lấy từ Google Drive:** dán một hay nhiều link (mỗi dòng một link; link file hoặc link thư mục) →
**Kiểm tra link** → tick video cần dùng → **Thêm video**. Gami đọc tên, dung lượng, thời lượng, khung hình và ảnh bìa
mà không tải cả video (ffprobe đọc vài trăm KB qua HTTP). Video ngang / dài hơn 10 phút được đánh dấu như video tải lên.
Video đã có bài (trừ bài đã huỷ) hiện *"đã có N bài"* và không được chọn sẵn.
Link thư mục đọc **cả thư mục con** (mọi cấp, tối đa 1000 thư mục). Tên video kèm thư mục con, vd.
`HC-01-cong-chung-3d/HC-01.mp4`, và tên bài cũng vậy: nhiều thư mục con có file trùng tên thì vẫn phân biệt được.
Drive chỉ cho hỏi từng thư mục một, nên Gami hỏi 16 thư mục song song: thư mục 230 thư mục con mất khoảng 10–15 giây.

**Thư mục riêng cho từng tài khoản:** trang **Tài khoản** → ô **Thư mục Drive** → bấm **Chọn** để duyệt thư mục
(bắt đầu từ các thư mục đã chia sẻ cho tài khoản dịch vụ, bấm để vào thư mục con, rồi *Chọn thư mục này*), hoặc dán link /
mã thư mục rồi Enter. Thư mục đã gán cho kênh khác được ghi rõ trong hộp chọn. Gami đọc thử ngay và báo tên thư mục + số
video, hoặc lỗi (thường là chưa chia sẻ thư mục cho tài khoản dịch vụ). Từ đó, hộp *Lấy từ Google Drive* ở Tạo bài tự mở
thư mục của tài khoản đang chọn. Xoá trắng ô để bỏ. Gọn nhất: chia sẻ **một thư mục mẹ** (vd. "Gami", mỗi kênh một thư
mục con) cho tài khoản dịch vụ — thư mục con tự được chia sẻ theo.

**Lúc chạy bài** (`gami/drive.py`, `staged`):

| Máy | Ai tải | Ghi chú |
|---|---|---|
| Android ở hub | Hub (`ssh <hub> python3 -`) tải từ Drive rồi `adb push` thẳng vào máy | Mac không tải byte nào. File tạm trên hub ở `~/.cache/gami-drive/`, xoá ngay sau khi đẩy |
| iPhone ở hub | Hub, đẩy vào Documents bằng `pymobiledevice3` **cài trên hub** | Hub chưa có `pymobiledevice3` → Mac tải rồi đẩy như cũ (qua usbmux) |
| Cắm thẳng vào Mac | Mac, vào `data/drive-tmp/` | Xoá khi chạy xong (cả khi lỗi); file sót quá 1 ngày tự dọn |
| Hub không SSH được | Mac, như dòng trên | Ghi cảnh báo vào log |

Lỗi tải (link sai, chưa chia sẻ, Google chặn vì vượt hạn mức tải, đứt mạng, sai dung lượng / md5) đều xảy ra
**trước** khi bấm Đăng → bài tự thử lại sau 10 phút như lỗi thường. Tiến độ tải hiện ở dòng trạng thái của bài.

**Quyền đọc Drive** (Gami tự chọn):

- *Không cấu hình gì*: dùng được file chia sẻ **"Bất kỳ ai có đường liên kết"**. Không duyệt được thư mục — dán link từng video.
- *Tài khoản dịch vụ (service account)*: đọc được file **riêng tư** đã chia sẻ cho nó và duyệt cả thư mục.
  1. [Google Cloud Console](https://console.cloud.google.com/) → chọn/tạo project → *APIs & Services → Library* → bật **Google Drive API**.
  2. *IAM & Admin → Service Accounts → Create service account* (không cần gán vai trò) → tab *Keys → Add key → JSON*.
     Tổ chức Google Workspace mặc định chặn tạo khoá (`iam.disableServiceAccountKeyCreation`): dùng
     project của một tài khoản Gmail cá nhân (không thuộc tổ chức).
  3. Lưu file khoá thành `data/google-drive-sa.json` (`data/` không vào git), `chmod 600 data/google-drive-sa.json`.
     Hoặc để chỗ khác và đặt biến môi trường `GAMI_DRIVE_SA_FILE`.
  4. Trên Drive, **chia sẻ thư mục video** cho email `…@….iam.gserviceaccount.com` của tài khoản đó, quyền *Người xem*.
  5. `.venv/bin/pip install -r requirements.txt` (thêm `google-auth`) rồi khởi động lại app.

  Gami chỉ xin quyền `drive.readonly`. Khoá JSON chỉ ở trên Mac; hub chỉ nhận **access token sống ~1 giờ**, gửi qua
  stdin của ssh (không hiện trên dòng lệnh của hub). File tài khoản dịch vụ không thấy thì Gami vẫn thử đường công khai.

**Hub:** `data/hubs.json` có thêm 2 khoá tuỳ chọn: `"ssh"` — host để `ssh <host>` (mặc định = `name`, `""` = không cho
hub tải, Mac tải thay) và `"pmd3"` — đường dẫn `pymobiledevice3` trên hub (mặc định tìm trong `PATH` và
`~/.local/bin`). Hub cần `python3` ≥ 3.8 và `adb` (dùng chung adb server của dịch vụ `gami-adb`; script không bao giờ tự
bật adb server mới). `ssh <hub>` phải chạy được không cần mật khẩu (`BatchMode`), giống đường hầm `com.gami.hub-<tên hub>`.

### Đẩy sẵn video lên hub

Bài **nháp / hẹn giờ** của tài khoản trên máy ở hub được đẩy sẵn video lên ổ của hub, vào `~/.cache/gami-stage/` trên
laptop — **ngay khi bài được tạo** (tải lên, Google Drive, "Từ link" xong, nhân bản) hoặc sửa (đổi kênh, lên lịch, tải
lại video từ Krillin, đổi logo watermark), không đợi tới giờ đăng (`gami/app/hub_stage.py`). Không quét định kỳ: các chỗ
đó báo cho một luồng nền làm lần lượt; lúc app khởi động xét lại một lượt (bài tạo lúc app tắt, lần đẩy dở, file sót trên
hub). Lúc chạy bài, hub chỉ còn chép file từ ổ của nó vào máy qua USB.

| Video | Đẩy sẵn thế nào |
|---|---|
| File trên Mac | Mac gửi qua `ssh <hub>`, hub ghi `.part` rồi đổi tên, so md5 với file trên Mac |
| Bài "Từ link" của kênh bật watermark | Mac gắn logo trước rồi mới gửi (đăng đúng bản có logo) |
| Google Drive | Hub tự tải về ổ của nó (`drive_fetch.py`, `stage_to`), không đi qua Mac |

- Nhãn ở dòng bài: **Sẵn trên hub** · **Đang đẩy lên hub N%** · **Chưa đẩy được lên hub** (rê chuột xem lý do; sửa
  hoặc lên lịch bài thì đẩy lại). Ngăn chi tiết của bài có dòng "Video trên hub".
- Mỗi bản đẩy sẵn gắn với mã của video + logo + cài đặt logo. Sửa video / logo hay chuyển kênh sang máy khác thì đẩy lại;
  lúc chạy bài mà mã không khớp, hub mất file hoặc chép vào máy lỗi thì **chuyển video như cũ** (bảng ở trên), bài vẫn
  đăng bình thường.
- Bài hẹn giờ đã tới giờ / quá giờ (đang chờ giãn cách, máy đang rớt USB) cũng đẩy sẵn; máy rớt USB thì đẩy lên hub
  lần cuối thấy máy, cắm lại là chạy ngay. Worker chạy bài giữa lúc đang đẩy thì chuyển video như cũ, lượt đẩy tự dừng.
  Hub đang chạy bài thì đợi chạy xong mới đẩy (để điều khiển máy qua đường hầm không bị chậm).
- Bài iPhone chỉ đẩy sẵn khi hub có `pymobiledevice3` (hỏi hub 30 phút/lần); chưa có thì đi đường Mac như cũ.
- Bài đã xong / lỗi hẳn / huỷ / xoá / bỏ tài khoản thì xoá file trên hub ngay. File sót (app tắt giữa chừng) được dọn
  lúc app khởi động.
- Biến môi trường: `GAMI_HUB_STAGE=0` tắt hẳn (mặc định bật, nhưng tắt khi `GAMI_NO_WORKER=1`; đặt `GAMI_HUB_STAGE=1` để
  bật riêng), `GAMI_STAGE_MAX_GB` — tổng dung lượng video đẩy sẵn tối đa trên mỗi hub (mặc định 30).

## Proxy cho máy Android

Mỗi máy Android dùng **1 proxy cố định** trong danh sách; toàn bộ mạng của máy đi qua proxy bằng app
**sing-box** (VPN trên máy, `io.nekohasekai.sfa`, cài ở hồ sơ chính).

1. Trang **Proxy**: dán danh sách, mỗi dòng 1 proxy, chữ sau dấu cách đầu tiên là nhãn. Dạng nhận được:
   `host:port`, `host:port:user:pass`, `user:pass:host:port`, `user:pass@host:port`, `socks5://…`, `http://…`.
   Dòng không ghi kiểu thì theo ô *Kiểu mặc định* (socks5 / http). Bấm **Kiểm tra** để xem IP ra ngoài,
   quốc gia, nhà mạng (kiểm tra từ Mac). Mật khẩu proxy không trả ra API/giao diện.
2. Trang **Thiết bị**: chọn proxy trong ô *Proxy* của máy. Máy đang cắm thì Gami nạp ngay (~10–15 giây):
   cấp quyền VPN cho sing-box, nhập hồ sơ Remote **"Gami"** (sing-box tải cấu hình từ Gami qua `adb reverse tcp:8700`),
   bật VPN rồi hỏi IP máy thấy. Chọn *Không dùng proxy* → tắt VPN sing-box, máy về mạng thường.
3. **Trước mỗi bài và lúc đồng bộ tài khoản**, Gami kiểm tra máy có đang ra mạng qua đúng proxy không
   (VPN là sing-box và IP máy khớp IP proxy). Không khớp thì nạp lại; vẫn không được → bài lỗi, tự thử lại như lỗi
   thường (10 phút, tối đa 3 lần). Không bao giờ đăng bằng mạng nhà khi máy đã gán proxy.
4. **Proxy riêng cho tài khoản** (ô *Proxy* trên thẻ tài khoản, trang **Tài khoản**): việc của tài khoản đó (đăng bài,
   đọc nhạc, quét video 0 view) ra mạng qua proxy riêng thay cho proxy của máy. Chọn *Theo proxy của máy* để bỏ.
   Gán xong không nạp ngay (máy có thể đang làm việc cho tài khoản khác): Gami nạp trước việc kế tiếp của tài khoản;
   muốn nạp và xem IP ngay thì bấm **Kiểm tra** cạnh ô proxy (`POST /api/accounts/<id>/proxy/check`).
   Máy chỉ có 1 VPN nên mỗi lần đổi sang tài khoản dùng proxy khác, Gami nạp lại sing-box (thêm ~15 giây cho bài đó).
   Tài khoản không có proxy riêng dùng proxy của máy; máy cũng không có thì Gami **tắt VPN** đã nạp trước đó, để tài
   khoản không đi nhờ IP của tài khoản khác. Đồng bộ tài khoản luôn chạy bằng proxy của máy (hoặc không proxy). Bài chạy
   trên máy khác có cùng kênh dùng proxy riêng của tài khoản trên máy đó nếu có, không thì proxy của tài khoản gốc.
   Không gán được cho app ở hồ sơ Island, kênh Chrome (có ô proxy riêng) và iPhone. App khác chạy nền trên máy cũng ra
   mạng bằng proxy đang nạp.

**Máy ở hub** (vd. máy cắm ở laptop): `adb reverse` của hub trỏ về chính hub chứ không về Mac, nên lúc
nạp cấu hình Gami mở thêm đường hầm `ssh -R 127.0.0.1:<28700+>:127.0.0.1:8700 <hub>` (máy → hub → Gami trên Mac), nạp xong
thì đóng. Cần khai báo `ssh` của hub trong `hubs.json`; cổng 287xx trên hub đang bận thì thử 288xx, 289xx.

Cấu hình sing-box chặn rò rỉ: mọi kết nối TCP đi qua proxy (`strict_route`), DNS phân giải qua proxy (DoH),
**chặn UDP** (QUIC tự lùi về TCP) và IPv6. Proxy chết thì máy mất mạng chứ không lộ IP nhà. Proxy xoay IP vẫn được
nhận nếu IP máy khác IP mạng nhà. "IP mạng nhà" gồm IP của Mac **và** IP riêng của máy: mỗi lần thấy máy không có VPN
(trước khi nạp proxy, sau khi tắt proxy) Gami ghi IP ra ngoài của máy vào `devices.direct_ip` — máy ở hub (vd máy cắm
ở laptop) nằm ở mạng khác Mac, nên chỉ so với IP của Mac thì không nhận ra máy ra mạng thẳng.

Android chỉ chạy **1 VPN một lúc**. Máy không có wifi/4G riêng đi mạng qua Mac bằng gnirehtet (cũng là VPN), nên
LaunchAgent `com.gami.gnirehtet` chỉ bật gnirehtet cho các serial trong `GNIREHTET_SERIALS`
(script `tools/gnirehtet-autorun.sh`, bản chạy thật ở `~/Library/Application Support/gami/`). Máy dùng gnirehtet
thì không gán proxy được: máy đang có VPN của app khác thì Gami báo lỗi, không giành VPN.

## Giới hạn hiện tại

- Selector dựa trên chữ hiển thị (TikTok làm rối resource-id). Đã chạy được với TikTok 47.0.3, TikTok Lite và
  TikTok Studio 44.6.3, giao diện tiếng Việt; có sẵn chữ tiếng Anh nhưng chưa thử. App cập nhật giao diện thì có
  thể phải sửa bảng `T` trong `gami/tiktok.py`.
- Đã đăng thật (private, 23/10/2026) và xác nhận được trên cả 3 app: TikTok ~20s, Lite ~35s, Studio ~55s
  (Studio cần vài lần làm mới tab Quản lý). Lite: đăng riêng tư kèm nhãn AI, bài hiện
  "Nhà sáng tạo đã gắn nhãn do AI tạo" (23/10/2026).
- iPhone (24/10/2026): đăng thật riêng tư kèm nhãn AI từ CLI và từ bộ chạy lịch, xác nhận ở tab
  *Riêng tư* (~4 phút cả upload).
- YouTube: đã đăng thật Short riêng tư và xác nhận ở *Video của bạn* → Shorts (Riêng tư), ~1,5 phút.
- Facebook (23/10/2026, bản 583): đăng thật thước phim **công khai** lên một Trang và xác nhận được ở tab
  Reels (~5 phút). Trang chỉ có đối tượng *Công khai* (không có Bạn bè / Chỉ mình tôi) — chọn quyền khác thì script
  dừng trước khi đăng. Trên trang cá nhân, thước phim bấm đăng xong vẫn không lên (phía Facebook);
  video test kiểu thanh màu bị Facebook báo "Lỗi khi tải lên" → bài báo **Lỗi**. Facebook chưa bật "Lưu nháp app".
- Facebook mở trình tạo thước phim từ nút **Tạo (+)** trên thanh đầu Bảng feed (Trang không có nút Tạo dưới ảnh bìa).
- Hồ sơ chính và Island. adb không ghi được bộ nhớ của Island nên video luôn đẩy vào hồ sơ chính rồi chia sẻ
  sang; trước khi bấm Tiếp/Đăng Gami kiểm tra app ở trước đúng package **và** đúng hồ sơ. Máy (hoặc tài khoản) có
  gán proxy thì app Island bị từ chối (VPN sing-box chỉ phủ hồ sơ chính). Dual App / Secure Folder chưa hỗ trợ.
- Proxy: máy ở hub nạp cấu hình qua đường hầm `ssh -R` (cần `ssh` của hub trong `hubs.json`). Máy khởi động
  lại hoặc VPN bị tắt thì app ngoài Gami có thể ra mạng nhà cho tới lần kiểm tra sau; muốn chặn hẳn thì tự bật
  *VPN luôn bật* + *Chặn kết nối không qua VPN* cho sing-box trong Cài đặt Android.
- Lite: hàng tab hồ sơ không có nhãn, nhận theo vị trí (tab đầu / tab cuối). Lưới hồ sơ Lite không tự hiện bài
  vừa đăng — bước kiểm tra kéo xuống làm mới tab trước khi mở ô. Bấm lại tab video đang chọn thì Lite mở menu
  sắp xếp: script chọn *Mới nhất* để đóng menu (back sẽ rời hồ sơ). Studio: ảnh đại diện nhận theo
  hình dạng (ô vuông nhỏ ngoài cùng bên phải thanh đầu tab Quản lý); OCR có thể đọc sai dấu nên so caption bỏ dấu,
  cho phép lệch ~15%.
- Studio định danh tài khoản bằng tên hiển thị: đổi tên hiển thị thì phải đồng bộ lại (thành tài khoản mới trong app).
- Chuyển tài khoản mới thử với 1 tài khoản mỗi app (máy hiện mỗi app đăng nhập 1). Cần thử lại khi đã đăng nhập thêm.
- Kiểm tra dựa trên caption: hai bài trùng caption thì không phân biệt được bài mới với bài cũ.
- Bài ghim (pinned) chiếm các ô đầu lưới; ghim từ 3 bài trở lên thì cần tăng `check_first` trong `verify_post`.
- Script dùng selector theo chữ nên không phụ thuộc xoay màn hình, nhưng nên để máy cố định (dọc, mở màn hình trong)
  khi chạy hàng đợi — máy Fold gập/xoay giữa chừng có thể làm TikTok dựng lại màn hình.

## Giữ độ tin cậy cho tài khoản

- Tài khoản mới (0 follower) nên dùng tay bình thường vài ngày trước khi đăng tự động; giữ số bài/ngày thấp.
- Một mạng ổn định (wifi nhà / 4G của máy), không đổi proxy liên tục.
- Nội dung gốc, không đăng trùng một video nhiều lần.
- Thỉnh thoảng mở app xem, trả lời bình luận bằng tay — tài khoản chỉ đăng mà không có tương tác trông rất máy móc.

## Giấy phép

Mã nguồn theo [MIT](LICENSE). Font trong `gami/fonts/` theo SIL Open Font License (các file `OFL-*.txt` đi kèm).
