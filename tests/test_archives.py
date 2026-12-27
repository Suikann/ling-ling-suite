# -*- coding: utf-8 -*-
"""
壓縮檔的測試：等於資料夾，寫不到別的地方，同名的不互相蓋掉，中文檔名讀得對，用不了的講得出是哪一份、為什麼
"""
import hashlib
import os
import stat
import struct
import sys
import unittest
import zipfile
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.constants import CompressionProblem
from services.archives import ArchiveProblem, Archives, UnusableArchive
from services.file_service import FileService
from services.watch import Stopped, Watch
from tests.catalog_core_case import CoreTestCase
from tests.failing_writes import FailingWrites
from tests.synthetic_pdfs import numbered_pdf

# 大陸來的檔名：總譜/春江花月夜、分譜/揚琴，都是簡體
SIMPLIFIED = ["\u603b\u8c31/春江花月夜.pdf", "分\u8c31/\u626c琴.pdf"]


class ArchiveCase(CoreTestCase):
    """在使用者的電腦上放壓縮檔"""

    def setUp(self):
        super().setUp()
        self.unpacked = os.path.join(self.temporary, "unpacked")

    def pdf(self, words: str) -> bytes:
        """一頁、寫著 words 的 PDF"""
        with open(numbered_pdf(os.path.join(self.temporary, "頁.pdf"), words), "rb") as f:
            return f.read()

    def archive(self, name: str, *entries, encoding: str = "") -> str:
        """壓一份

        Args:
            name: 檔名
            entries: 裡面的檔：名稱（內容是寫著它的 PDF），或（名稱或 ZipInfo，內容）
            encoding: 檔名用什麼編碼寫、而且不標；省略時照規矩標 UTF-8
        """
        path, names = os.path.join(self.outside, name), {}
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for number, entry in enumerate(entries):
                inside, content = entry if isinstance(entry, tuple) else (entry, self.pdf(f"{number}"))
                if encoding:  # 先以一樣長的英文寫，再換掉那幾個位元組：zipfile 自己一定會標 UTF-8
                    raw = inside.encode(encoding)
                    stand_in = f"{number:03}".ljust(len(raw), "x").encode("ascii")
                    names[stand_in], inside = raw, stand_in.decode("ascii")
                archive.writestr(inside, content)
        with open(path, "rb") as f:
            data = f.read()
        for stand_in, raw in names.items():
            data = data.replace(stand_in, raw)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def unpack(self, path: str, **limits):
        """解開"""
        return Archives(FileService(), self.unpacked, **limits).unpack(path)

    def problem(self, path: str, **limits) -> ArchiveProblem:
        """為什麼用不了；解到一半的都沒有留下"""
        with self.assertRaises(UnusableArchive) as caught:
            self.unpack(path, **limits)
        self.assertEqual(os.listdir(self.unpacked) if os.path.isdir(self.unpacked) else [], [])
        return caught.exception.problem


class TestUnpacking(ArchiveCase):
    """解得開的"""

    def test_folders_inside_are_kept(self):
        path = self.archive("四季.zip", "春/梆笛.pdf", "夏/梆笛.pdf", ("說明.txt", b"x"), ("__MACOSX/春/._梆笛.pdf", b"x"), (".DS_Store", b"x"))
        before = hashlib.md5(FileService().read_bytes(path)).hexdigest(), os.stat(path).st_mtime_ns
        found = self.unpack(path)
        self.assertEqual([(file.folders, os.path.basename(file.path)) for file in found.files], [
            (("四季", "春"), "梆笛.pdf"), (("四季", "夏"), "梆笛.pdf"),
        ])
        self.assertEqual(found.skipped, 1)
        contents = [FileService().read_bytes(file.path) for file in found.files]
        self.assertNotEqual(*contents)
        self.assertEqual((hashlib.md5(FileService().read_bytes(path)).hexdigest(), os.stat(path).st_mtime_ns), before, "使用者的檔只讀")

    def test_nothing_is_written_anywhere_else(self):
        """往上一層、絕對路徑、磁碟代號、反斜線都只當成放在哪個資料夾"""
        link = zipfile.ZipInfo("連結.pdf")
        link.create_system, link.external_attr = 3, (stat.S_IFLNK | 0o777) << 16
        found = self.unpack(self.archive(
            "壞心.zip", "../../逃.pdf", "/etc/逃.pdf", "C:\\Windows\\逃.pdf", "..\\..\\逃.pdf", "a/../../逃.pdf", (link, b"/etc/passwd"),
            "CON\x01:?.pdf",
        ))
        self.assertEqual([file.folders[1:] for file in found.files], [(), ("etc",), ("Windows",), (), ("a",), ()])
        for file in found.files:
            self.assertTrue(os.path.realpath(file.path).startswith(os.path.realpath(self.unpacked) + os.sep), file.path)
            self.assertTrue(os.path.isfile(file.path) and not os.path.islink(file.path))
        self.assertEqual(found.skipped, 1, "連結不解開")
        everything = [name for _folder, _inside, names in os.walk(self.temporary) for name in names]
        self.assertEqual(len([name for name in everything if "逃" in name]), 5)

    def test_same_names_do_not_overwrite_each_other(self):
        found = self.unpack(self.archive("重複.zip", ("梆笛.pdf", self.pdf("A")), ("梆笛.pdf", self.pdf("B")), ("梆笛.PDF", self.pdf("C"))))
        self.assertEqual(len({FileService().read_bytes(file.path) for file in found.files}), 3)
        self.assertEqual(len({file.origin for file in found.files}), 3)

    def test_names_without_an_encoding_mark(self):
        """Windows 舊的工具壓的是 Big5，有的工具寫 UTF-8 卻不標，大陸來的是 GBK；「功」「許」的 Big5 第二個位元組是反斜線"""
        names = ["許功蓋/01-春江花月夜-總譜.pdf", "許功蓋/02-春江花月夜-梆笛.pdf"]
        for encoding in ("cp950", "utf-8", "gb18030"):
            with self.subTest(encoding):
                written = names if encoding != "gb18030" else SIMPLIFIED
                found = self.unpack(self.archive(f"{encoding}.zip", *written, encoding=encoding))
                self.assertEqual(["/".join((*file.folders[1:], os.path.basename(file.path))) for file in found.files], written)
        for encoding, name in (("cp950", "梆笛.pdf"), ("cp950", "高胡一.pdf"), ("gb18030", SIMPLIFIED[1].split("/")[1])):
            with self.subTest(encoding, name=name):
                file, = self.unpack(self.archive("短.zip", name, encoding=encoding)).files
                self.assertEqual(os.path.basename(file.path), name, "只有一個很短的檔名也讀得對")

    def test_a_name_written_in_unicode_is_used(self):
        """Info-ZIP 另外寫著 Unicode 檔名（0x7075）：照它，不猜；改過名而對不上的不算"""
        for name, raw in (("二胡.pdf", "二胡".encode("gb18030") + b".pdf"), ("春の海.pdf", "春の海".encode("shift_jis") + b".pdf")):
            for is_right in (True, False):
                stand_in = b"x" * (len(raw) - 4) + b".pdf"
                entry = zipfile.ZipInfo(stand_in.decode("ascii"))
                value = struct.pack("<BL", 1, zlib.crc32(raw) if is_right else 1) + name.encode("utf-8")
                entry.extra = struct.pack("<HH", 0x7075, len(value)) + value
                path = self.archive("新的工具.zip", (entry, self.pdf("A")))
                with open(path, "rb") as f:
                    data = f.read().replace(stand_in, raw)
                with open(path, "wb") as f:
                    f.write(data)
                file, = self.unpack(path).files
                with self.subTest(name=name, is_right=is_right):
                    (self.assertEqual if is_right else self.assertNotEqual)(os.path.basename(file.path), name if is_right else "春の海.pdf")

    def test_what_is_being_read_is_not_thrown_away(self):
        """正在解開的那一份還沒有人說用得到：這時取消別首，不會刪掉它；停下來的收拾乾淨"""
        core, path = self.open(), self.archive("四季.zip", *(f"春/四季-二胡 {number}.pdf" for number in range(1, 4)))
        batch, = core.read_batches([path], Watch(report=lambda _progress: core.keep_unpacked([]))).batches
        self.assertEqual([file.file.defect for file in batch.drafts[0].files], [None] * 3)
        self.assertTrue(all(os.path.isfile(file.file.path) for file in batch.drafts[0].files))
        core.keep_unpacked(batch.drafts)
        told = []
        with self.assertRaises(Stopped):
            core.read_batches([path], Watch(lambda: len(told) == 6, told.append))
        self.assertEqual(len(os.listdir(self.unpacked)), 1, "停下來的那一次解開的都刪掉了")

    def test_very_long_names_fit(self):
        file, = self.unpack(self.archive("長.zip", "望" * 300 + ".pdf")).files
        self.assertLessEqual(len(os.path.basename(file.path).encode("utf-8")), 255)

    def test_one_damaged_score_is_listed_and_the_rest_is_kept(self):
        """壞掉的那一份照樣列出來，寫打不開"""
        path = self.archive("望春風.zip", ("望春風-梆笛.pdf", self.pdf("A") * 3), "望春風-高胡.pdf")
        with open(path, "r+b") as f:
            f.seek(200)
            f.write(b"\xff" * 40)
        core = self.open()
        batch, = core.read_batches([path]).batches
        self.assertEqual([(file.voice, file.file.defect) for file in batch.drafts[0].files], [
            ("梆笛", CompressionProblem.UNREADABLE), ("高胡", None),
        ])


class TestUnusable(ArchiveCase):
    """用不了的"""

    def test_damaged_whatever_it_was_packed_with(self):
        """bz2、LZMA 壓的壞了：說是哪一份，其他的照讀，不會丟出別的例外"""
        good = self.archive("月兒高.zip", "月兒高-琵琶.pdf")
        for kind in (zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA, zipfile.ZIP_DEFLATED):
            path = os.path.join(self.outside, "壞的.zip")
            with zipfile.ZipFile(path, "w", kind) as archive:
                archive.writestr("a.pdf", os.urandom(4000))
            with open(path, "r+b") as f:
                f.seek(60)
                f.write(b"\xff" * 2000)
            with self.subTest(kind=kind):
                found = self.open().read_batches([path, good])
                self.assertEqual([(each.name, each.problem) for each in found.refused], [("壞的.zip", ArchiveProblem.BROKEN)])
                self.assertEqual([draft.title for batch in found.batches for draft in batch.drafts], ["月兒高"])

    def test_a_password(self):
        path = self.archive("鎖著.zip", "梆笛.pdf")
        with open(path, "rb") as f:
            data = bytearray(f.read())
        for mark, place in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):  # 每一份的旗標
            start = data.index(mark) + place
            data[start:start + 2] = struct.pack("<H", struct.unpack("<H", data[start:start + 2])[0] | 1)
        with open(path, "wb") as f:
            f.write(data)
        self.assertEqual(self.problem(path), ArchiveProblem.ENCRYPTED)

    def test_broken(self):
        whole = FileService().read_bytes(self.archive("好的.zip", "梆笛.pdf"))
        for name, content in (("空的", b""), ("不是", b"%PDF-1.4"), ("截斷", whole[:-30]), ("半份", whole[:len(whole) // 2])):
            path = os.path.join(self.outside, f"{name}.zip")
            with open(path, "wb") as f:
                f.write(content)
            self.assertEqual(self.problem(path), ArchiveProblem.BROKEN, name)

    def test_no_pdf_inside(self):
        self.assertEqual(self.problem(self.archive("照片.zip", ("a.jpg", b"x"))), ArchiveProblem.EMPTY)
        self.assertEqual(self.problem(self.archive("沒有.zip")), ArchiveProblem.EMPTY)

    def test_too_big_or_too_many(self):
        """先看寫的大小，不解開就擋"""
        path = self.archive("大.zip", ("a.pdf", b"0" * 5000), ("b.pdf", b"0" * 5000))
        self.assertEqual(self.problem(path, most_bytes=9999), ArchiveProblem.TOO_BIG)
        self.assertEqual(self.problem(path, most_files=1), ArchiveProblem.TOO_BIG)
        self.assertEqual(len(self.unpack(path, most_bytes=10000, most_files=2).files), 2)

    def test_a_size_that_lies_does_not_get_through(self):
        """寫著很小、其實很大的，解到寫的大小就停，當成壞掉"""
        path = self.archive("騙人.zip", ("a.pdf", b"0" * 5_000_000))
        with open(path, "rb") as f:
            data = f.read()
        with open(path, "wb") as f:
            f.write(data.replace(struct.pack("<I", 5_000_000), struct.pack("<I", 10)))
        self.assertEqual(self.problem(path, most_bytes=1000), ArchiveProblem.BROKEN)


class TestReadingWithTheRest(ArchiveCase):
    """跟資料夾、散的檔一起讀進來"""

    def test_it_reads_like_the_folder_it_was(self):
        names = ("四季/春/四季-梆笛.pdf", "四季/春/四季-總譜.pdf", "四季/夏/四季-梆笛.pdf")
        core = self.open()
        packed, = core.read_batches([self.archive("下載.zip", *names)]).batches
        plain, = core.read_batches([os.path.join(self.folder("下載", *names), "四季")]).batches
        for batch in (packed, plain):
            self.assertEqual(batch.is_suite, True)
            self.assertEqual([(draft.full_title, [(file.voice, file.shown) for file in draft.files]) for draft in batch.drafts], [
                ("四季 Ⅰ 春", [("總譜", "四季-總譜.pdf"), ("梆笛", "四季-梆笛.pdf")]), ("四季 Ⅱ 夏", [("梆笛", "四季-梆笛.pdf")]),
            ])

    def test_folders_of_the_same_name_from_two_places_are_two_pieces(self):
        """從兩個地方各放一個「四季」（一個是壓縮檔）：不合成一首"""
        folder = self.folder("甲/四季", "春/梆笛.pdf", "夏/梆笛.pdf")
        packed = self.archive("四季.zip", "春/二胡.pdf", "夏/二胡.pdf")
        batches = self.open().read_batches([folder, packed]).batches
        self.assertEqual([(batch.drafts[0].title, [[file.voice for file in draft.files] for draft in batch.drafts]) for batch in batches], [
            ("四季", [["梆笛"], ["梆笛"]]), ("四季", [["二胡"], ["二胡"]]),
        ])

    def test_the_unusable_one_is_named_and_the_rest_is_read(self):
        bad = os.path.join(self.folder("望春風", "望春風-梆笛.pdf"), "秋.zip")
        with open(bad, "wb") as f:
            f.write(b"x")
        found = self.open().read_batches([os.path.dirname(bad), self.archive("月兒高.zip", "月兒高-琵琶.pdf", ("a.txt", b""))])
        self.assertEqual([(each.name, each.problem) for each in found.refused], [("秋.zip", ArchiveProblem.BROKEN)])
        self.assertEqual({draft.title for batch in found.batches for draft in batch.drafts}, {"望春風", "月兒高"})
        self.assertEqual(found.skipped, 1)

    def test_what_is_unpacked_is_thrown_away_after_the_import(self):
        core, path = self.open(), self.archive("望春風.zip", "望春風-梆笛.pdf")
        batches = [core.read_batches([path]).batches[0] for _time in range(2)]
        self.assertEqual(batches[0].drafts[0].add(batches[1].drafts[0]), 0, "同一份壓縮檔再放一次，不會多一份")
        core.import_pieces([batches[0].chosen()])
        self.assertEqual(len(os.listdir(self.unpacked)), 2)
        core.keep_unpacked(batches[1].drafts)
        self.assertEqual(len(os.listdir(self.unpacked)), 1)
        self.assertTrue(os.path.isfile(batches[1].drafts[0].files[0].file.path))
        core.keep_unpacked([])
        self.assertEqual(os.listdir(self.unpacked), [])
        self.assertIsNotNone(self.content(core, core.view.piece(core.view.pieces[0].id).voices[0]), "譜庫裡的還在")

    def test_no_room_on_this_computer(self):
        """寫不下時照實說，不留下一半"""
        class NoRoom(FailingWrites):
            """解壓縮時磁碟滿了"""
            def write_stream(self, path, source):
                """寫不進去"""
                raise OSError(28, "No space left on device")
        with self.assertRaises(OSError):
            self.open(NoRoom()).read_batches([self.archive("望春風.zip", "望春風-梆笛.pdf")])
        self.assertEqual(os.listdir(self.unpacked) if os.path.isdir(self.unpacked) else [], [])


if __name__ == "__main__":
    unittest.main()
