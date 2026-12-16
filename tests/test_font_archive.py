"""Kiểm thử lấy font từ file nén tải lên ở form vietsub (gami/font_archive.py, POST /api/subs/fonts).

Chạy: .venv/bin/python -m unittest tests.test_font_archive -v
Zip có mật khẩu cần /usr/bin/zip; .7z cần bsdtar (tạo) + unar/lsar (đọc); .7z có mật khẩu cần 7zz — thiếu thì bỏ qua.
"""

import io
import os
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

os.environ.setdefault("GAMI_DATA_DIR", tempfile.mkdtemp(prefix="gami-test-"))
os.environ.setdefault("GAMI_NO_WORKER", "1")

from fastapi import HTTPException, UploadFile  # noqa: E402

from gami import font_archive as FA, subfonts, subtitles as S  # noqa: E402
from gami.app import db, link_subs  # noqa: E402

PANGOLIN = subfonts.BUNDLED_DIR / "Pangolin" / "Pangolin-Regular.ttf"
ITIM = subfonts.BUNDLED_DIR / "Itim" / "Itim-Regular.ttf"
UNAR = bool(FA._tool("unar") and FA._tool("lsar"))
SEVENZ = shutil.which("7zz") or shutil.which("7z")


def make_zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


def tool_pack(tmp: Path, name: str, files: dict[str, bytes], cmd) -> bytes:
    """Tạo file nén bằng công cụ ngoài: cmd(đường dẫn file nén, [tên file]) chạy trong thư mục chứa các file."""
    src = tmp / "src"
    for rel, data in files.items():
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        (src / rel).write_bytes(data)
    out = tmp / name
    subprocess.run(cmd(str(out), list(files)), cwd=src, check=True, capture_output=True)
    return out.read_bytes()


class UnzipTest(unittest.TestCase):
    def test_fonts_only_skip_junk_prefer_ttf(self):
        font = PANGOLIN.read_bytes()
        data = make_zip({
            "Pangolin VH/": b"",
            "Pangolin VH/Pangolin.ttf": font,
            "Pangolin VH/Pangolin.otf": b"otf-same-name",
            "Pangolin VH/._Pangolin.ttf": b"appledouble",
            "__MACOSX/Pangolin VH/._Itim.ttf": b"appledouble",
            "Pangolin VH/.DS_Store": b"x",
            "Pangolin VH/Tải thêm font.url": b"[InternetShortcut]",
            "Pangolin VH/Pangolin.woff2": b"woff",
            "Pangolin VH/sub/Itim.OTF": b"itim",
        })
        self.assertEqual(FA.unpack("Pangolin VH.zip", data), [("Pangolin.ttf", font), ("Itim.OTF", b"itim")])

    def test_no_fonts_or_broken(self):
        with self.assertRaisesRegex(subfonts.FontError, "Không có file font"):
            FA.unpack("x.zip", make_zip({"a.url": b"x", "._b.ttf": b"y"}))
        with self.assertRaisesRegex(subfonts.FontError, "hỏng"):
            FA.unpack("x.zip", b"PK\x03\x04 not really")

    def test_limits(self):
        with mock.patch.object(FA, "MAX_FONTS", 1), self.assertRaisesRegex(subfonts.FontError, "tối đa 1 font"):
            FA.unpack("x.zip", make_zip({"a.ttf": b"1", "b.ttf": b"2"}))
        with mock.patch.object(FA, "MAX_UPLOAD", 3), self.assertRaisesRegex(subfonts.FontError, "a.ttf: file font quá lớn"):
            FA.unpack("x.zip", make_zip({"a.ttf": b"1234"}))
        with mock.patch.object(FA, "MAX_UNPACKED", 5), self.assertRaisesRegex(subfonts.FontError, "sau khi giải nén"):
            FA.unpack("x.zip", make_zip({"a.ttf": b"123", "b.ttf": b"456"}))
        with mock.patch.object(FA, "MAX_ARCHIVE", 10), self.assertRaisesRegex(subfonts.FontError, "File nén quá lớn"):
            FA.unpack("x.zip", make_zip({"a.ttf": b"123"}))

    def test_utf8_name_without_flag(self):
        """Zip tạo trên macOS: tên UTF-8 nhưng không bật cờ UTF-8 → zipfile đọc thành cp437."""
        raw = "Phông chữ/Đẹp.ttf".encode()
        data = make_zip({"X" * len(raw): b"f"}).replace(b"X" * len(raw), raw)
        self.assertEqual(FA.unpack("x.zip", data), [("Đẹp.ttf", b"f")])

    @unittest.skipUnless(shutil.which("zip"), "cần lệnh zip")
    def test_zipcrypto_password(self):
        font = PANGOLIN.read_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            data = tool_pack(Path(tmp), "x.zip", {"VH/Pangolin.ttf": font, "VH/doc.url": b"u"},
                             lambda out, names: ["zip", "-q", "-P", "fontviet", out, *names])
        with self.assertRaises(FA.NeedPassword) as e:
            FA.unpack("x.zip", data)
        self.assertFalse(e.exception.wrong)
        with self.assertRaises(FA.NeedPassword) as e:
            FA.unpack("x.zip", data, "sai")
        self.assertTrue(e.exception.wrong)
        self.assertEqual(FA.unpack("x.zip", data, "fontviet"), [("Pangolin.ttf", font)])

    def test_unar_timeout(self):
        with mock.patch.object(FA, "_unar_run", side_effect=subprocess.TimeoutExpired("unar", 120)), \
                self.assertRaisesRegex(subfonts.FontError, "quá lâu"):
            FA.unpack("x.rar", b"Rar!")

    def test_no_unar_tool(self):
        with mock.patch.object(FA, "_tool", return_value=None), self.assertRaisesRegex(subfonts.FontError, "brew install unar"):
            FA.unpack("x.rar", b"Rar!")


@unittest.skipUnless(UNAR, "cần unar / lsar (brew install unar)")
class UnarTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gami-fontpack-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    @unittest.skipUnless(shutil.which("bsdtar"), "cần bsdtar để tạo file .7z")
    def test_7z(self):
        font, itim = PANGOLIN.read_bytes(), ITIM.read_bytes()
        data = tool_pack(self.tmp, "x.7z", {"Bo font/Pangolin.ttf": font, "Bo font/Itim.otf": itim, "Bo font/._Itim.otf": b"x",
                                            "Bo font/Đọc.url": b"u"},
                         lambda out, names: ["bsdtar", "--format", "7zip", "-cf", out, *names])
        self.assertEqual(sorted(FA.unpack("Bộ font.7z", data)), [("Itim.otf", itim), ("Pangolin.ttf", font)])

    def test_garbage(self):
        with self.assertRaisesRegex(subfonts.FontError, "Không đọc được file .rar"):
            FA.unpack("x.rar", b"not an archive at all")

    @unittest.skipUnless(SEVENZ, "cần 7zz để tạo .7z có mật khẩu")
    def test_7z_password(self):
        font = PANGOLIN.read_bytes()
        data = tool_pack(self.tmp, "x.7z", {"VH/Pangolin.ttf": font},
                         lambda out, names: [SEVENZ, "a", "-pfontviet", out, *names])
        with self.assertRaises(FA.NeedPassword) as e:
            FA.unpack("x.7z", data)
        self.assertFalse(e.exception.wrong)
        with self.assertRaises(FA.NeedPassword) as e:
            FA.unpack("x.7z", data, "sai")
        self.assertTrue(e.exception.wrong)
        self.assertEqual(FA.unpack("x.7z", data, "fontviet"), [("Pangolin.ttf", font)])

    @unittest.skipUnless(SEVENZ, "cần 7zz để tạo .7z mã hoá cả tên file")
    def test_7z_encrypted_names(self):
        font = PANGOLIN.read_bytes()
        data = tool_pack(self.tmp, "x.7z", {"Pangolin.ttf": font},
                         lambda out, names: [SEVENZ, "a", "-pfontviet", "-mhe=on", out, *names])
        with self.assertRaises(FA.NeedPassword) as e:
            FA.unpack("x.7z", data)
        self.assertFalse(e.exception.wrong)
        with self.assertRaises(FA.NeedPassword) as e:
            FA.unpack("x.7z", data, "sai")
        self.assertTrue(e.exception.wrong)
        self.assertEqual(FA.unpack("x.7z", data, "fontviet"), [("Pangolin.ttf", font)])


class UploadArchiveApiTest(unittest.TestCase):
    """POST /api/subs/fonts với file nén: font bên trong được thêm; file nén có mật khẩu → báo để giao diện hỏi."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gami-subs-api-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        bundled = self.tmp / "bundled"
        bundled.mkdir()
        shutil.copy(subfonts.default_font().path, bundled)
        for p in (mock.patch.object(db, "DATA_DIR", self.tmp), mock.patch.object(subfonts, "BUNDLED_DIR", bundled),
                  mock.patch.object(S, "check_font", return_value="ok")):
            p.start()
            self.addCleanup(p.stop)

    @staticmethod
    def up(name, data):
        return UploadFile(file=io.BytesIO(data), filename=name)

    def test_zip_adds_fonts(self):
        data = make_zip({"VH/Pangolin.ttf": PANGOLIN.read_bytes(), "VH/Itim.ttf": ITIM.read_bytes(), "VH/hong.otf": b"xx"})
        r = link_subs.upload_fonts([self.up("Bo font.zip", data)])
        self.assertEqual(sorted(a["id"] for a in r["added"]), ["Itim", "Pangolin"])
        self.assertEqual([e["file"] for e in r["errors"]], ["Bo font.zip › hong.otf"])
        self.assertTrue((self.tmp / "fonts" / "Pangolin.ttf").is_file())

    def test_bad_archive_only_is_400(self):
        with self.assertRaises(HTTPException) as e:
            link_subs.upload_fonts([self.up("x.zip", make_zip({"a.url": b"x"}))])
        self.assertIn("x.zip: Không có file font", e.exception.detail)

    def test_password_needed_then_given(self):
        data = make_zip({"Pangolin.ttf": PANGOLIN.read_bytes()})
        with mock.patch.object(FA, "unpack", side_effect=FA.NeedPassword(False)):
            r = link_subs.upload_fonts([self.up("Gilroy.rar", data)])
        self.assertEqual((r["added"], r["errors"]), ([], [{"file": "Gilroy.rar", "error": "File nén có mật khẩu", "password": "need"}]))
        with mock.patch.object(FA, "unpack", side_effect=FA.NeedPassword(True)) as unpack:
            r = link_subs.upload_fonts([self.up("Gilroy.rar", data)], "sai")
        self.assertEqual(r["errors"][0]["password"], "wrong")
        self.assertEqual(unpack.call_args.args[2], "sai")
        with mock.patch.object(FA, "unpack", return_value=[("Pangolin.ttf", PANGOLIN.read_bytes())]):
            r = link_subs.upload_fonts([self.up("Gilroy.rar", data)], "dung")
        self.assertEqual(([a["id"] for a in r["added"]], r["errors"]), (["Pangolin"], []))


if __name__ == "__main__":
    unittest.main()
