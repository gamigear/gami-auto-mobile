# Nghiên cứu: dùng các app TikTok trong Island (user 10)

02/11/2026. Nghiên cứu sáng 02/11; cùng ngày đã làm mã (xem "Đã làm" ở cuối).

## Hiện trạng máy

Máy thử: Galaxy Z Fold3, Android 15, cắm ở hub. Máy có 4 hồ sơ:

| Hồ sơ | TikTok `com.ss.android.ugc.trill` | Studio `com.ss.android.tt.creator` | Lite `com.zhiliaoapp.musically.go` |
|---|---|---|---|
| 0 – Chủ sở hữu (Gami đang dùng) | ✅ 47.5.3 | ✅ 44.6.3 | ✅ 47.5.2 |
| 10 – Island (hồ sơ công việc, `com.oasisfeng.island`) | ✅ cùng bản, đang dừng | ✅ cùng bản, vừa chạy | ⚠️ `enabled=4` (tắt tới khi dùng) |
| 95 – Dual App (Samsung) | – | – | – |
| 150 – Secure Folder | – | – | – |

"Các app còn lại" là 3 bản nhân bản trong Island. Cùng package với bản ở hồ sơ chính, dữ liệu và tài khoản riêng.
Island không đặt hạn chế chép/dán giữa hai hồ sơ (chỉ có `no_wallpaper`).

## Những gì đã đo được

| Việc Gami cần | Hồ sơ chính hiện làm | Với Island | Kết luận |
|---|---|---|---|
| Đẩy video lên máy | `adb push` vào `/sdcard/DCIM/GamiAuto` | adb **không đọc/ghi được** `/storage/emulated/10` (Permission denied); `mMediaSharedWithParent=false` | Không đẩy thẳng được, phải đi đường khác (dưới) |
| Mở màn chia sẻ | `am start -n pkg/SystemShareActivity` + URI MediaStore | `resolve-activity --user 10` thấy đúng `SystemShareActivity`; shell mở được activity ở user khác bằng `am start --user 10` | Được về lý thuyết, **chưa thử** |
| Mở app | `d.app_start(pkg)` → uiautomator2 gọi `monkey` | monkey không có `--user` | Phải đổi sang `am start --user N -n pkg/activity` |
| Đọc/bấm giao diện | uiautomator2 | Cửa sổ app công việc nằm cùng màn hình, trợ năng (UiAutomation) thấy được như TalkBack | Được, **chưa thử** |
| Dán caption | clipboard của u2 (hồ sơ 0) → dán | Android tự chép clipboard sang hồ sơ công việc khi không có hạn chế | Được, **chưa thử** |
| Biết app nào đang ở trước | `app_current()` chỉ trả package | Hai hồ sơ cùng package → không phân biệt được | Phải đọc `dumpsys activity activities` (`topResumedActivity … u10 …`) |
| Proxy sing-box | VPN ở hồ sơ 0 | VPN của Android tính theo từng hồ sơ: VPN ở hồ sơ 0 không phủ app trong Island | Máy có gán proxy thì app Island đi mạng thường; cần chặn hoặc chạy VPN riêng trong Island (sing-box đã có sẵn ở user 10) |

**Đưa video vào app Island:** cách chuẩn của Android (bảng chia sẻ có tab "Công việc" cũng làm vậy) là gửi URI
có kèm số hồ sơ: vẫn đẩy file vào hồ sơ 0 như bây giờ, lấy URI MediaStore, rồi
`am start --user 10 -a android.intent.action.SEND --eu android.intent.extra.STREAM content://0@media/external/video/media/<id> --grant-read-uri-permission -n <pkg>/<SystemShareActivity>`.
Shell có quyền tương tác giữa các user nên cấp được quyền đọc URI. Rủi ro: TikTok có thể không đọc được URI dạng
`0@media`. Dự phòng: tạo bản ghi MediaStore trong user 10 bằng `content insert --user 10` rồi ghi dữ liệu bằng
`content write --user 10` từ file tạm ở `/data/local/tmp` (chưa thử, MediaProvider có thể từ chối shell).

## Phát hiện phụ: Gami đang bật lại tự xoay

`ensure_app()` / `go_home()` trong `gami/tiktok.py` gọi `d.app_start(pkg)` không kèm activity → uiautomator2
mở app bằng `monkey` → khi thoát, monkey bật `accelerometer_rotation=1`. Lịch sử cài đặt trên Fold3 ghi lại đúng
lúc đồng bộ tài khoản (01/11 23:55:40) và bài #57 (23:57:40). 02/11 đã tắt lại tự xoay. Sửa: mở app bằng
`am start -n pkg/<activity lấy từ resolve-activity>` — cũng là bước đầu tiên để mở app theo hồ sơ.

## Phương án đề xuất

Thêm 3 "app" mới cho Android: **TikTok (Island)**, **Studio (Island)**, **Lite (Island)** — `AppSpec` thêm trường
`user` (mặc định 0). Tài khoản lưu như hiện tại theo `(máy, app, username)` nên tài khoản Island tách riêng.

1. Mở app không dùng monkey, theo hồ sơ: `launch()` = `resolve-activity --user N` + `am start --user N -n`;
   `force-stop --user N`. Sửa luôn lỗi bật tự xoay cho mọi app.
2. `open_share`: `--user N`, URI `content://0@media/...` khi N ≠ 0.
3. Kiểm tra app ở trước theo cả package lẫn hồ sơ (đọc `topResumedActivity`) trước mỗi bước quan trọng và **bắt
   buộc trước khi bấm Đăng** — tránh đăng nhầm vào tài khoản của bản app ở hồ sơ kia.
4. Đồng bộ tài khoản: kiểm tra cài đặt bằng `pm list packages --user 10`; báo rõ khi Island đang tạm dừng (quiet
   mode) hoặc app bị Island đóng băng/tắt tới khi dùng (Lite) — việc mở/bật app trong Island để người dùng tự làm.
5. Proxy: máy có gán proxy thì từ chối bài của app Island cho tới khi làm VPN trong Island.
6. Giao diện: nhãn "(Island)" ở trang Thiết bị, Tài khoản, ô chọn tài khoản khi tạo bài.
7. Test đơn vị cho lệnh `am start`/URI theo hồ sơ và chốt kiểm tra hồ sơ trước khi Đăng.

Thử thật (cần người dùng đồng ý, có mở app trong Island):
- Đồng bộ tài khoản 3 app Island (biết app nào đã đăng nhập tài khoản nào).
- Một bài **riêng tư** cho mỗi app, xem đi được tới bước nào. Nếu TikTok không đọc được URI `0@media` thì làm
  cách dự phòng.

Ước lượng: mã + test ~nửa ngày; thử thật 3 app ~1 giờ nếu đường URI chéo hồ sơ chạy được.

## Cách khác (không cần Island)

- Thêm tài khoản vào chính các app ở hồ sơ 0: Gami đã chuyển tài khoản trong app được (`switch_account`). Không
  cần sửa gì, nhưng mỗi lúc chỉ một tài khoản đang mở trong app, đăng xen kẽ thì mỗi bài phải đổi tài khoản.
- Dual App (user 95) và Secure Folder (user 150) hiện không có TikTok; nếu cài vào thì cũng là một hồ sơ khác, gặp
  đúng các vấn đề như Island — không có lợi gì hơn.

## Đã làm 02/11/2026

- `AppSpec.profile` + 3 app mới `tiktok_island`, `lite_island`, `studio_island` (`gami/tiktok.py`), số user của
  hồ sơ đọc từ `pm list users` theo tên ("Island"); hồ sơ tạm dừng / không có → báo lỗi rõ.
- `launch()`: `resolve-activity --user N` + `am start --user N -f 0x10200000 -n …`; `force-stop --user N`. Bỏ hẳn
  `d.app_start(pkg)` (monkey) ở mọi app → hết bật lại tự xoay.
- `foreground()` đọc `topResumedActivity` (package + user); `ensure_app()` mở đúng bản app; `go_profile()` gọi
  `ensure_app()` mỗi vòng; `require_app()` chặn trước khi bấm **Tiếp** và **Đăng/Nháp**.
- `open_share()`: `am start --user N`, URI `content://0@media/...` khi N ≠ 0, và URI phải có **cả ở data (`-d`)**:
  `am start` chỉ cấp quyền đọc tạm (`--grant-read-uri-permission`) cho data, không cho extra STREAM. Thiếu `-d`
  thì app trong Island bị chặn (`resolveContentProvider: UID 1010343 requires ... INTERACT_ACROSS_USERS ... to
  access user 0`) và đóng màn chia sẻ ngay (bài #58 lần 1).
- `launch()` đặt tên activity trong ngoặc (`shlex.quote`): YouTube mở bằng `...Shell$HomeActivity`, không quote
  thì shell nuốt `$HomeActivity` → "Activity class does not exist".
- Đồng bộ tài khoản đọc cả app trong Island (chỉ app có cài trong hồ sơ đó); máy có gán proxy thì app Island báo
  lỗi riêng (`proxies.blocks_app`), bài đăng cũng bị từ chối như vậy.
- Máy rớt USB giữa lúc đồng bộ giờ báo "Mất kết nối adb" theo từng app thay vì lỗi 500.
- Giao diện: nhãn "TikTok (Island)"…, màu theo app gốc; ô app Island ở trang Thiết bị chỉ hiện khi máy có app đó.
- Test: `tests/test_island.py` (18 test); cả bộ 106 test đạt.

Thử thật 02/11/2026 (máy cắm ở hub): mỗi app trong Island đăng một bài **riêng tư**, đều được xác nhận.

| App | Nơi xác nhận | Thời gian |
|---|---|---|
| TikTok (Island) | tab Video riêng tư | 55 s |
| TikTok Studio (Island) | tab Quản lý | 59 s |
| TikTok Lite (Island) | tab riêng tư | 73 s |

- Đồng bộ tài khoản cả 8 app trong 168–179 s. Trang hồ sơ tải chậm thì báo "Không đọc được @username", kèm ảnh màn
  hình `no_handle`; mở lại là đọc được.
- Tự xoay vẫn tắt sau mọi lần chạy (`accelerometer_rotation` = 0).
- Lite (Island) mở lần đầu còn lớp hướng dẫn "Vuốt lên để xem thêm" chắn cả màn: `go_profile` (TikTok, Lite) tự vuốt
  tắt lớp này. Gặp màn "Đăng ký TikTok" thì báo "<app> chưa đăng nhập tài khoản nào", không bấm gì.
- Lite hỏi "Cho phép TikTok Lite truy cập vào ảnh và video…": Gami báo lỗi chứ không cấp quyền, người dùng tự cho phép
  rồi chạy lại.
- Điều khiển từ xa bằng `scrcpy` qua adb server của hub. Cổng USB sạc yếu làm máy rớt lúc chiếu màn; mở với
  `--max-size=1200 --video-bit-rate=3M --turn-screen-off` thì giữ được.
