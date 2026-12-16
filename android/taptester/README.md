# Tap Tester

App Android tự tap nhiều điểm trên màn hình (kể cả trong app khác) và đo tốc độ tap.

- **Bong bóng nổi** (TAP): ▶ chạy, ■ dừng, + / − thêm bớt điểm, ⚙ mở cài đặt, ✕ tắt. Bấm bong bóng để thu gọn, giữ và kéo để di chuyển.
- **Điểm tap**: các vòng tròn đánh số, kéo tới chỗ cần chạm. Chấm trắng ở giữa là đúng điểm chạm. Khi đang chạy, các điểm mờ đi và chạm xuyên xuống app bên dưới.
- **Cài đặt**: số điểm (1–20), tốc độ (lượt/phút), thời gian giữ mỗi lần chạm, chế độ *lần lượt* hoặc *cùng lúc (đa chạm)*, dừng sau N tap hoặc N giây.
- **Màn test cảm ứng**: đếm mọi lần chạm (tay hoặc tự động) và hiện tổng số tap, số tap trong 60 giây qua, tốc độ trung bình và tốc độ hiện tại.

Tap được thực hiện bằng `AccessibilityService.dispatchGesture()`, không cần root. Bong bóng là cửa sổ `TYPE_ACCESSIBILITY_OVERLAY` của chính dịch vụ, nên không cần quyền "Hiển thị trên ứng dụng khác".

## Build và cài

Không dùng Gradle; chỉ cần Android SDK (build-tools, platform) và JDK 17+.

```bash
./build.sh                       # -> build/TapTester.apk
./build.sh install <serial>      # build rồi cài lên máy qua adb
```

Sau khi cài: Cài đặt → Hỗ trợ → Ứng dụng đã cài đặt → **Tap Tester** → Bật.

## Điều khiển qua adb

Dịch vụ nhận lệnh broadcast, chỉ shell (adb) và hệ thống gửi được vì cần quyền `DUMP`. Mỗi lệnh trả về một dòng trạng thái trong `data="..."`.

```bash
B="adb shell am broadcast -a vn.gami.taptester.CONTROL"
$B --es cmd show                                   # hiện bong bóng (hide để tắt)
$B --es cmd config --ei rate 900 --ei press 1 --ei mode 1 --ei stopSec 15 --ei jitter 0
$B --es cmd place --es pts "640,1250;730,1460"      # tâm các điểm tap, pixel màn hình
$B --es cmd start                                  # stop / status
```

`mode` 0 là lần lượt, 1 là cùng lúc. `jitter` (ms) làm mỗi ngón trong chế độ cùng lúc chạm lệch ngẫu nhiên 0..jitter ms, để mô phỏng tay người.

`bench.py` dùng các lệnh này để chạy hàng loạt trên hiệu ứng TikTok "Thử thách thơm lâu gấp bội". Mỗi lần nó quay 15s, đọc điểm bằng OCR từ video quay màn hình, rồi huỷ clip. Kết quả ghi vào `/tmp/taptester/bench/results.csv`. Đặt `TAPTESTER_SERIAL` và `TAPTESTER_DISPLAY` trước khi chạy.

Máy nóng thì Android bóp hiệu năng và số lần chạm giảm mạnh. Vì vậy `bench.cycle()` làm từng lần theo thứ tự: tắt TikTok, chờ máy nguội (thermal status 0, và mặt lưng ≤ `max_skin` °C nếu đặt), mở lại hiệu ứng bằng `am start -n`, khoá xoay dọc (máy phải luôn tắt tự xoay), chạy. Lần nào đạt `keep_min` điểm và bắt được bonus, hoặc đạt `save_min` điểm (không cần bonus), thì được lưu vào bản nháp TikTok (Tiếp → Nháp, tìm nút theo chữ vì màn đăng bài xoay theo cảm biến; không bao giờ bấm Đăng). Các lần khác bị huỷ.

`run(capture="shot")` không quay màn hình cả 15s mà chỉ chụp màn kết thúc (từ giây 12.3) để đọc điểm cuối, nên không biết có bắt được bonus không. Bớt tải bộ mã hoá video giúp gửi được nhiều chạm hơn: ngày 29/10 đạt 1175–1250 tap/15s, 363, 382 và 405 điểm (kỷ lục; 1250 tap = đúng rate 1000, máy không bị bóp), so với tối đa 1105 tap / 342 điểm khi quay màn hình.

Đã thử gói 4 lượt chạm (cách nhau đúng nhịp) vào một cử chỉ để bớt chờ hệ thống: chậm hơn hẳn (480 tap/15s, 171 điểm, so với 900–1000 tap khi mỗi cử chỉ một lượt), nên bỏ.

## Lưu ý

- **Không chạy cùng lúc với Gami / uiautomator2.** Khi server uiautomator2 (`com.wetest.uia2`) giữ kết nối UiAutomation, Android tạm tắt mọi dịch vụ trợ năng, nên bong bóng sẽ biến mất. Khi server dừng thì dịch vụ tự bật lại.
- Gập/mở máy Fold làm đổi kích thước màn hình: app tự dừng nếu đang chạy và kéo các cửa sổ nổi về trong màn hình.
- Mỗi cử chỉ phải xong thì mới gửi cử chỉ kế tiếp, nên tốc độ tối đa bị giới hạn bởi thời gian giữ cộng độ trễ của hệ thống. Tốc độ thực tế hiện trên bong bóng.
