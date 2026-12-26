# -*- coding: utf-8 -*-
"""
送到 Google 的路上不能無聲弄丟的：馬上改回去、回應沒收到、兩台同時送、有人在 Drive 上刪了東西

每一種都先有人這樣弄丟過（規格 #155 工單 #211 的審查）；亂做一通的在 tests/test_catalog_core_random.py。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import SHEET_PARTS, SHEET_PIECES
from core.catalog_errors import CatalogErrorKind
from core.catalog_status import StatusKind
from services.catalog_core import CatalogCore
from services.catalog_sending import QUIET_SECONDS
from tests.catalog_core_case import GoogleCoreTestCase
from tests.synthetic_pdfs import numbered_pdf

# 送一次的第幾個請求是寫入：列出工作表、讀、寫
WRITE = 3


class SafetyTestCase(GoogleCoreTestCase):
    """讀好了的電腦"""

    def piece(self, core: CatalogCore, title: str = "望春風") -> str:
        """一首曲目的編號"""
        return next(entry.id for entry in core.view.pieces if entry.title == title)

    def part(self, core: CatalogCore, voice: str = "梆笛", title: str = "望春風") -> dict:
        """一個聲部在這台電腦上的那一列"""
        voices = core.view.piece(self.piece(core, title)).voices
        return self.row(core, SHEET_PARTS, next(row.part_id for row in voices if row.name == voice))

    def row(self, core: CatalogCore, sheet: str, row_id: str) -> dict:
        """這台電腦上的一列；沒有時為 None"""
        return self.kept(core).rows[sheet].get(row_id)

    def there(self, sheet: str, row_id: str) -> dict:
        """Google 上的那一列；沒有時為 None"""
        return next((row for row in self.rows_of(sheet) if row["id"] == row_id), None)

    def new_score(self, core: CatalogCore, part: dict, text: str) -> str:
        """換一份譜，回傳新的內容"""
        return self.replace_score(core, part["id"], numbered_pdf(os.path.join(self.outside, f"{text}.pdf"), text))

    def reopened(self, core: CatalogCore) -> CatalogCore:
        """關掉再開，讀完送完"""
        core.stop()
        return self.started()

    def assert_sent(self, core: CatalogCore):
        """都傳好了，沒有要人選的"""
        status = core.status
        self.assertEqual((status.kind, status.unsent, status.conflicts, status.lacking), (StatusKind.COMPLETE, 0, 0, ()))


class TestReplacedAndPutBack(SafetyTestCase):
    """換了一份譜又馬上改回去：Drive 上要換回原本的那一份"""

    def test_before_the_sheet_knew(self):
        core = self.started()
        part = self.part(core)
        new = self.new_score(core, part, "新的")
        self.jobs.finish()
        self.assertEqual(self.google.drive.file(part["drive_file_id"]).md5, new, "已經到 Drive 了")
        self.edit(core, SHEET_PARTS, part["id"], md5=part["md5"])
        self.assertEqual(core.status.unsent, 1)
        self.jobs.advance(60)
        self.assertEqual(self.google.drive.file(part["drive_file_id"]).md5, part["md5"])
        self.assert_sent(core)
        self.assertEqual(self.part(self.started("別台"))["md5"], part["md5"])
        self.assertEqual(self.part(self.reopened(core))["md5"], part["md5"])

    def test_while_it_was_going_up(self):
        for applied in (True, False):
            with self.subTest(applied=applied):
                core = self.started()
                part = self.part(core)
                self.new_score(core, part, f"新的 {applied}")
                self.google.fail_at(self.google.requests + 2, CatalogErrorKind.OFFLINE, applied=applied)
                self.jobs.finish()
                self.edit(core, SHEET_PARTS, part["id"], md5=part["md5"])
                core = self.reopened(core)
                self.assertEqual(self.google.drive.file(part["drive_file_id"]).md5, part["md5"])
                self.assertEqual(self.part(core)["md5"], part["md5"])
                self.assert_sent(core)

    def test_while_the_catalog_was_being_read(self):
        core = self.started()
        part = self.part(core)
        self.new_score(core, part, "新的")
        self.jobs.finish()
        read, on_drive = self.google.drive.list_files, []

        def slow(*given):
            """列出 Drive 上的檔之後、合進來之前，改回去的那一份傳好了"""
            found = read(*given)
            del self.google.drive.list_files
            self.edit(core, SHEET_PARTS, part["id"], md5=part["md5"])
            self.jobs.finish()
            on_drive.append(self.google.drive.file(part["drive_file_id"]).md5)
            return found
        self.google.drive.list_files = slow
        self.sheets.set_cell(SHEET_PIECES, self.sheets.cell_of(SHEET_PIECES, "備註", 2), "別台改的")
        core.look()
        self.jobs.finish()
        self.assertEqual(on_drive, [part["md5"]])
        self.assertEqual(self.part(core)["md5"], part["md5"])
        self.jobs.advance(60)
        self.assert_sent(core)

    def test_a_replaced_score_whose_voice_is_deleted_is_deleted(self):
        core = self.started()
        part = self.part(core)
        self.new_score(core, part, "新的")
        self.jobs.finish()
        core.stop()
        core = self.computer()
        self.remove(core, (SHEET_PARTS, part["id"]))
        core.start()
        self.jobs.advance(60)
        self.assertIsNone(self.there(SHEET_PARTS, part["id"]))
        self.assert_sent(core)


class TestNoAnswer(SafetyTestCase):
    """寫進去了，回應沒收到，人又改回去"""

    def lose_the_answer(self, core: CatalogCore):
        """送一次，寫進去了但回應沒收到"""
        self.google.fail_at(self.google.requests + WRITE, CatalogErrorKind.OFFLINE, applied=True)
        self.jobs.advance(QUIET_SECONDS)
        self.assertIs(core.status.kind, StatusKind.OFFLINE)

    def test_a_deleted_row_that_is_put_back_is_there_again(self):
        for reopen in (False, True):
            with self.subTest(reopen=reopen):
                core = self.started()
                part = self.part(core)
                self.remove(core, (SHEET_PARTS, part["id"]))
                self.lose_the_answer(core)
                self.assertIsNone(self.there(SHEET_PARTS, part["id"]))
                self.put_back(core, (SHEET_PARTS, part))
                self.assertEqual(core.status.unsent, 1)
                core = self.reopened(core) if reopen else core
                self.jobs.advance(60)
                self.assertEqual(self.row(core, SHEET_PARTS, part["id"])["md5"], part["md5"])
                self.assertEqual(self.there(SHEET_PARTS, part["id"])["drive_file_id"], part["drive_file_id"])
                self.assert_sent(core)

    def test_a_whole_piece_deleted_before_a_crash_is_there_again(self):
        core = self.started()
        whole = self.whole_piece(core, self.piece(core))
        shown = self.shown(core)
        self.remove(core, *((sheet, row["id"]) for sheet, row in reversed(whole)))
        self.lose_the_answer(core)
        core.stop()
        core = self.computer()
        self.put_back(core, *whole)
        core.start()
        self.jobs.advance(60)
        self.assertCountEqual(self.shown(core), shown)
        self.assertCountEqual(self.shown(self.started("別台")), shown)
        self.assert_sent(core)

    def test_a_cell_put_back_is_put_back_on_google(self):
        core = self.started()
        piece = core.view.pieces[0].id
        before = self.row(core, SHEET_PIECES, piece)["notes"]
        self.edit(core, SHEET_PIECES, piece, notes="打錯")
        self.lose_the_answer(core)
        self.edit(core, SHEET_PIECES, piece, notes=before)
        self.assertEqual(core.status.unsent, 1)
        self.jobs.advance(60)
        self.assertEqual((self.there(SHEET_PIECES, piece)["notes"], self.row(core, SHEET_PIECES, piece)["notes"]), (before, before))
        self.assert_sent(core)

    def test_an_import_taken_back_is_gone_from_google(self):
        core = self.started()
        piece = self.import_into(core, self.folder("將進酒", "01-將進酒-梆笛.pdf"))
        self.sheets.fail_write(1, CatalogErrorKind.OFFLINE, applied=True)
        self.jobs.advance(QUIET_SECONDS)
        self.assertIsNotNone(self.there(SHEET_PIECES, piece))
        self.remove(core, *((sheet, row["id"]) for sheet, row in reversed(self.whole_piece(core, piece))))
        self.assertGreater(core.status.unsent, 0)
        self.jobs.advance(60)
        self.assertIsNone(self.there(SHEET_PIECES, piece))
        self.assert_sent(core)


class TestTwoAtOnce(SafetyTestCase):
    """兩台差不多同時送：一台整個送完，剛好在另一台讀到與寫入之間"""

    def between_reading_and_writing(self, core: CatalogCore, other: CatalogCore):
        """core 送一次，other 在它讀到與寫入之間送完"""
        def send_the_other():
            """另一台整個送完"""
            other.send_now()
            self.jobs.step()
        self.google.before_request(self.google.requests + WRITE, send_the_other)
        core.send_now()
        self.jobs.advance(60)
        for each in (core, other):
            each.start()
        self.jobs.advance(60)

    def test_deleting_does_not_move_what_the_other_writes(self):
        first, second = self.started("甲"), self.started("乙")
        parts = [row["id"] for row in self.rows_of(SHEET_PARTS)]
        pieces = [row["id"] for row in self.rows_of(SHEET_PIECES)]
        self.remove(first, (SHEET_PARTS, parts[3]))
        self.edit(first, SHEET_PARTS, parts[-1], notes="甲改的")
        self.remove(second, (SHEET_PARTS, parts[0]))
        self.edit(second, SHEET_PIECES, pieces[1], notes="乙改的")
        self.between_reading_and_writing(first, second)
        self.assertEqual([row["id"] for row in self.rows_of(SHEET_PARTS)], [each for each in parts if each not in (parts[0], parts[3])])
        self.assertEqual([self.there(SHEET_PARTS, parts[-1])["notes"], self.there(SHEET_PIECES, pieces[1])["notes"]], ["甲改的", "乙改的"])
        for core in (first, second):
            self.assert_sent(core)
            self.assertEqual(list(self.kept(core).rows[SHEET_PARTS]), [row["id"] for row in self.rows_of(SHEET_PARTS)])

    def test_the_emptied_rows_are_not_taken_for_new_ones(self):
        core = self.started()
        parts = self.rows_of(SHEET_PARTS)
        last = self.sheets.cell_of(SHEET_PARTS, "在哪裡改的", 3)
        beside = chr(ord(last[0]) + 1) + last[1:]  # 人自己加在右邊的一欄
        self.sheets.set_cell(SHEET_PARTS, beside, "人寫的")
        self.remove(core, (SHEET_PARTS, parts[1]["id"]), (SHEET_PARTS, parts[-1]["id"]))
        self.jobs.advance(60)
        left = [row["id"] for row in parts[2:-1]]
        for _again in range(2):  # 別台打開時整理一次，舊的譜庫目錄還會排序
            other = self.started("別台")
            self.assertEqual([row["id"] for row in self.rows_of(SHEET_PARTS)], [parts[0]["id"], *left])
            self.assertEqual(self.shown(other), self.shown(core))
            other.stop()
            self.sheets.sort_rows(SHEET_PARTS, 0)
        piece = self.import_into(core, self.folder("將進酒", "01-將進酒-梆笛.pdf"))
        self.jobs.advance(60)
        self.assertEqual(self.started("別台").view.piece(piece).title, "將進酒")

    def test_the_same_score_replaced_on_both_is_asked_about(self):
        first, second = self.started("甲"), self.started("乙")
        part = self.part(first)
        contents = {self.new_score(first, part, "甲的"), self.new_score(second, part, "乙的")}
        update = self.google.drive.update_content

        def slow(*given):
            """甲看過 Drive 上還是原本的、正在傳的時候，乙整個換完"""
            del self.google.drive.update_content
            second.send_now()
            self.jobs.finish()
            self.jobs.advance(QUIET_SECONDS)
            return update(*given)
        self.google.drive.update_content = slow
        self.jobs.step()
        self.jobs.advance(60)
        for _again in range(2):
            for core in (first, second):
                core.start()
            self.jobs.advance(60)
        self.assertEqual((first.status.conflicts, second.status.conflicts), (1, 0))
        there = self.there(SHEET_PARTS, part["id"])["md5"]
        self.assertEqual({there, self.row(first, SHEET_PARTS, part["id"])["md5"]}, contents, "兩份都還說得出來")


if __name__ == "__main__":
    unittest.main()
