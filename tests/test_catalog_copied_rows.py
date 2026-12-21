# -*- coding: utf-8 -*-
"""
複製一列來改、編號重複時，哪一列是原本那筆的測試：先看認得出是哪一筆的欄，再看其餘的欄；兩邊都改過、分不出來時由人選，
選之前那幾列都不收也不蓋掉。原本那筆的資料夾與登記的檔案不會跑到別的曲目或聲部上
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.catalog_constants import SHEET_EDITIONS, SHEET_OVERVIEW, SHEET_PARTS, SHEET_PARTS_PAGE, SHEET_PIECES
from core.catalog_decisions import UndecidedKind
from test_catalog_decisions import pick
from test_catalog_link import records
from test_catalog_service import add_row
from test_catalog_overview_page import COLUMNS
from test_catalog_take_in_voices import VoicesTestCase


class CopiedRowsTestCase(VoicesTestCase):
    """花好月圓（e1，登記了資料夾、總譜與曲笛）的列複製一份來改"""

    def last(self) -> int:
        """曲目總覽最後一列的列號"""
        return len(self.google.sheets.rows(SHEET_OVERVIEW))

    def type_at(self, number: int, **cells: str) -> None:
        """人在曲目總覽第 number 列打字（欄名對值）"""
        for column, value in cells.items():
            self.google.sheets.set_cell(SHEET_OVERVIEW, f"{chr(ord('A') + COLUMNS.index(column))}{number}", value)

    def assert_original_kept(self, title: str) -> None:
        """花好月圓還是 p1、名稱、資料夾與檔案都沒動；title 是另一首新曲目，資料夾是自己的"""
        self.assertEqual(self.record(SHEET_PIECES, "p1")["title"], "花好月圓")
        self.assertEqual(self.folder_name(self.moon_folder), "花好月圓（黃貽鈞）")
        self.assertEqual(self.record(SHEET_EDITIONS, "e1")["piece_id"], "p1")
        self.assertEqual(len(self.editions(title)), 1)
        self.assertNotIn(self.editions(title)[0]["drive_folder_id"], ("", self.moon_folder))
        self.assertEqual({row["曲名"] for row in self.voices_page()}, {"花好月圓", "山村組曲"})


class TestWhichRowIsTheOriginal(CopiedRowsTestCase):
    """看得出是哪一筆的欄沒改的那一列是原本的，不管它別的欄改了幾格、在第幾列"""

    def test_an_original_edited_in_other_columns_is_not_taken_for_the_copy(self):
        self.copy("e1", 曲名="步步高")
        self.type("e1", "難度", "4")
        self.type("e1", "曲種", "合奏")
        self.assertEqual(self.listed(), [])
        self.assert_original_kept("步步高")
        self.assertEqual(self.record(SHEET_PIECES, "p1")["difficulty_level"], "4")

    def test_a_copy_sorted_above_the_original_is_still_the_copy(self):
        self.copy("e1", 曲名="一步步高")
        self.type("e1", "難度", "4")
        self.google.sheets.sort_rows(SHEET_OVERVIEW, 0)
        self.assertEqual(self.google.sheets.rows(SHEET_OVERVIEW)[1][0], "一步步高")
        self.assertEqual(self.listed(), [])
        self.assert_original_kept("一步步高")
        self.assertEqual(self.record(SHEET_PIECES, "p1")["difficulty_level"], "4")

    def test_an_edited_voice_keeps_its_registered_file(self):
        number = int(self.voice_cell("t1", "聲部")[1:])
        self.google.sheets.copy_row(SHEET_PARTS_PAGE, number)
        last = len(self.google.sheets.rows(SHEET_PARTS_PAGE))
        self.google.sheets.set_cell(SHEET_PARTS_PAGE, f"E{last}", "新笛")
        self.google.sheets.set_cell(SHEET_PARTS_PAGE, f"F{number}", "3")
        self.google.sheets.set_cell(SHEET_PARTS_PAGE, f"H{number}", "有弓法")
        self.assertEqual(self.listed(), [])
        flute = self.record(SHEET_PARTS, "t1")
        self.assertEqual((flute["instrument_name"], flute["headcount_min"], flute["file_name"]), ("曲笛", "3", "曲笛.pdf"))
        new = next(part for part in records(self.google, SHEET_PARTS) if part["instrument_name"] == "新笛")
        self.assertEqual((new["headcount_min"], new["drive_file_id"]), ("2", ""))

    def test_an_untouched_copy_is_asked_about_as_a_new_row(self):
        self.copy("e1")
        self.assertEqual(self.only().kind, UndecidedKind.INDISTINCT)


class TestAskingWhichRowIsTheOriginal(CopiedRowsTestCase):
    """兩列認得出是哪一筆的欄都改了：由人選哪一列是原本的"""

    def setUp(self):
        super().setUp()
        self.copy("e1", 曲名="步步高")
        self.type("e1", "作曲家", "任光")

    def test_nothing_in_those_rows_is_taken_in_or_overwritten_before_the_choice(self):
        rows = [self.google.sheets.rows(SHEET_OVERVIEW)[index] for index in (1, self.last() - 1)]
        self.type("e2", "備註", "適合迎新")
        for _ in range(2):
            change = self.only()
            self.assertEqual((change.spot.title, change.kind), ("花好月圓", UndecidedKind.ORIGINAL))
            self.assertEqual([choice.text.text for choice in change.choices], ["第 2 列是原本的", "第 5 列是原本的"])
            self.assertEqual([head.text for head in change.comparison.heads], ["原本", "第 2 列", "第 5 列"])
            self.assertEqual(change.comparison.rows, (
                ("曲名", ("花好月圓", "花好月圓", "步步高")), ("作曲家", ("黃貽鈞", "任光", "黃貽鈞")),
            ))
            self.catalog.update_piece("p1", {"notes": "安可"})
            self.assertEqual([self.google.sheets.rows(SHEET_OVERVIEW)[index] for index in (1, self.last() - 1)], rows)
        self.assertEqual([record["title"] for record in records(self.google, SHEET_PIECES)], ["花好月圓", "山村組曲"])
        self.assertEqual(self.record(SHEET_PIECES, "p2")["notes"], "適合迎新")

    def test_the_chosen_row_is_the_original_and_the_other_is_new(self):
        self.assertEqual(self.settle(pick(self.only(), "第 2 列是原本的")), [])
        self.assertEqual(self.record(SHEET_PIECES, "p1")["title"], "花好月圓")
        self.assertEqual(self.shown("e1")["作曲家"], "任光")
        self.assertEqual(self.folder_name(self.moon_folder), "花好月圓（任光）")
        self.assertEqual(self.shown(self.editions("步步高")[0]["id"])["作曲家"], "黃貽鈞")

    def test_the_other_row_can_be_the_original(self):
        self.assertEqual(self.settle(pick(self.only(), "第 5 列是原本的")), [])
        self.assertEqual(self.record(SHEET_PIECES, "p1")["title"], "步步高")
        self.assertEqual(self.folder_name(self.moon_folder), "步步高（黃貽鈞）")
        self.assertEqual(self.shown(self.editions("花好月圓")[0]["id"])["作曲家"], "任光")

    def test_an_answered_question_is_not_asked_again_while_both_rows_are_still_unread(self):
        self.type("e1", "曲名", "")
        self.type_at(self.last(), 樂譜="在桌上")
        self.assertEqual(self.settle(pick(self.only(), "第 2 列是原本的")), [])
        self.assertEqual(self.record(SHEET_PIECES, "p1")["title"], "花好月圓")
        self.type("e1", "曲名", "花好月圓")
        self.type_at(self.last(), 樂譜="")
        self.assertEqual(self.listed(), [])
        self.assert_original_kept_but_composer()

    def assert_original_kept_but_composer(self) -> None:
        """花好月圓還是 p1，步步高另有一首"""
        self.assertEqual((self.record(SHEET_PIECES, "p1")["title"], len(self.editions("步步高"))), ("花好月圓", 1))

    def test_a_piece_deleted_meanwhile_does_not_keep_asking(self):
        self.catalog.delete_piece("p1")
        self.listed()
        writes = len(self.google.sheets.writes)
        self.assertEqual(self.listed(), [])
        self.assertEqual(len(self.google.sheets.writes), writes)

    def test_nothing_is_lost_when_another_new_row_takes_the_place_of_both(self):
        # 還沒有版本的曲目：兩列還分不出哪一列是原本的，另外加的一列登記成第一個版本
        add_row(self.google, SHEET_PIECES, id="p9", title="將軍令")
        self.settle(pick(self.only(), "第 2 列是原本的"))
        self.copy("p9", 時長="12")
        self.type("p9", "難度", "5")
        self.add(曲名="將軍令", 版本="甲版")
        self.reports.clear()
        self.listed()
        self.assertEqual([change.kind for change in self.listed()], [UndecidedKind.INDISTINCT] * 2)
        self.assertEqual([cell for report in self.reports for cell in report.discarded], [])
        self.assertEqual(sorted((row["難度"], row["時長"]) for row in self.rows_of("將軍令")), [("", ""), ("", "12"), ("5", "")])

    def test_the_question_stays_when_the_piece_gets_or_loses_its_edition_meanwhile(self):
        # 還沒有版本的曲目以曲目的編號占一列：編號換了，問的仍是同一件事
        rows = self.google.sheets.rows(SHEET_EDITIONS)
        self.google.sheets.remove_row(SHEET_EDITIONS, next(n for n, row in enumerate(rows, start=1) if row[0] == "e1"))
        self.assertEqual(self.only().kind, UndecidedKind.ORIGINAL)
        self.google.sheets.append_by_another_computer(SHEET_EDITIONS, ["e8", "p1"])
        change = self.only()
        self.assertEqual((change.kind, change.spot.title), (UndecidedKind.ORIGINAL, "花好月圓"))
        self.assertEqual([row["曲名"] for row in self.page()], ["花好月圓", "山村組曲", "山村組曲", "步步高"])
        self.assertEqual(self.settle(pick(change, "第 2 列是原本的")), [])
        self.assertEqual((self.shown("e8")["作曲家"], len(self.editions("步步高"))), ("任光", 1))


if __name__ == "__main__":
    unittest.main()
