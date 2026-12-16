"""Kiểm thử đọc tài khoản YouTube khi app hiện menu "Chuyển đổi tài khoản" kiểu mới (gami/social.py).

Chạy: .venv/bin/python -m unittest tests.test_youtube_accounts -v
Không đụng máy thật: cây giao diện dựng theo bản chụp thật trên Redmi Note 10S AB1CD2EFGHIJ34KL, YouTube 21.50.522
(13/12/2026): menu không có chữ, 4 hàng tài khoản, một vạch ngăn, 4 hàng lệnh.
"""

import os
import tempfile
import unittest

os.environ.setdefault("GAMI_DATA_DIR", tempfile.mkdtemp(prefix="gami-test-"))
os.environ.setdefault("GAMI_NO_WORKER", "1")

from gami.social import YouTubePoster  # noqa: E402

RV = "com.google.android.youtube:id/contextual_sheet_elements_recycler_view"


def row(y1, y2, clickable=True):
    c = "true" if clickable else "false"
    return (f'<node class="android.view.ViewGroup" package="com.google.android.youtube" clickable="{c}" '
            f'resource-id="" bounds="[33,{y1}][737,{y2}]" />')


def sheet(accounts: int, actions: int) -> str:
    rows = [row(258, 357, clickable=False)]                  # dòng tiêu đề "Chuyển đổi tài khoản"
    y = 357
    for _ in range(accounts):
        rows.append(row(y, y + 143))
        y += 143
    rows.append(row(y, y + 3, clickable=False))              # vạch ngăn
    y += 3
    for _ in range(actions):
        rows.append(row(y, y + 143))
        y += 143
    return ('<hierarchy><node class="android.widget.FrameLayout" package="com.google.android.youtube" '
            f'resource-id="" clickable="false" bounds="[0,0][1080,2400]"><node class="androidx.recyclerview.widget.'
            f'RecyclerView" package="com.google.android.youtube" clickable="false" resource-id="{RV}" '
            f'bounds="[33,258][737,{y}]">' + "".join(rows) + "</node></node></hierarchy>")


class SheetManageRowTest(unittest.TestCase):
    def test_redmi_real_layout(self):
        # Redmi: "Quản lý tài khoản" ở [33,1218][737,1361]
        self.assertEqual(YouTubePoster._sheet_manage_row(sheet(4, 4)), (385, 1289))

    def test_one_account(self):
        # 1 tài khoản: vạch ngăn ở 500, hàng lệnh từ 503; áp chót = hàng thứ 3
        self.assertEqual(YouTubePoster._sheet_manage_row(sheet(1, 4)), (385, 503 + 2 * 143 + 71))

    def test_never_picks_last_row(self):
        # hàng cuối là "Bật chế độ ẩn danh": không bao giờ bấm
        xml = sheet(2, 4)
        last_y = YouTubePoster._sheet_manage_row(xml)[1]
        self.assertLess(last_y, 357 + 2 * 143 + 3 + 3 * 143)

    def test_too_few_actions(self):
        self.assertIsNone(YouTubePoster._sheet_manage_row(sheet(2, 2)))

    def test_no_sheet(self):
        self.assertIsNone(YouTubePoster._sheet_manage_row(
            '<hierarchy><node class="x" package="p" clickable="false" resource-id="" bounds="[0,0][1,1]"/></hierarchy>'))


if __name__ == "__main__":
    unittest.main()
