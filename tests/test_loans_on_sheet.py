# -*- coding: utf-8 -*-
"""
外借在試算表上：人在「外借」那一頁加一列、改一列、刪一列、打看不懂的，兩台電腦各記各的，曲目刪掉、改名之後
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.catalog_constants import SHEET_EDITIONS, SHEET_LOANS, SHEET_LOANS_PAGE, SHEET_OVERVIEW, SHEET_PERFORMANCES
from core.catalog_status import StatusKind
from core.piece_info import InfoField
from services.catalog_core import Choosing
from tests.test_catalog_core_elsewhere import ElsewhereTestCase, said


class SheetLoanCase(ElsewhereTestCase):
    """「望春風」只有一個版本，「花好月圓」有兩個"""

    def setUp(self):
        super().setUp()
        self.breeze = self.piece("望春風")
        self.sole = self.editions("望春風")[0]

    def editions(self, title: str) -> list:
        """一首的版本（編號），有名稱的照名稱"""
        piece_id = self.piece(title)
        return [row["id"] for row in self.here.view.rows[SHEET_EDITIONS].values() if row["piece_id"] == piece_id]

    def loans(self, edition_id: str = "", core=None) -> list:
        """一個版本借出過的：日期、借給誰、給了什麼、備註"""
        found = (core or self.here).view.loans.of(edition_id or self.sole)
        return [(each.date, each.borrower, each.items, each.notes) for each in found]

    def page(self) -> list:
        """外借頁上的每一列，不含編號：日期、曲名、版本、借給誰、給了什麼、備註"""
        rows = [(*row, *[""] * 7)[:7] for row in self.sheets.rows(SHEET_LOANS_PAGE)[1:]]
        return [[str(cell) for number, cell in enumerate(row) if number != 1] for row in rows]

    def add_row(self, *cells: str) -> None:
        """人在外借頁加一列：日期、曲名、版本、借給誰、給了什麼、備註"""
        self.sheets.type_row(SHEET_LOANS_PAGE, [cells[0], "", *cells[1:]])
        self.touch()

    def asked(self) -> list:
        """要選的每一處：曲名、哪一格、有哪些選擇"""
        return [(said(each.title), said(each.what), [said(side.button) for side in each.options]) for each in self.here.elsewhere.to_choose]

    def unread(self) -> list:
        """看不懂的每一格：曲名、哪一格、打了什麼、現在用的"""
        return [
            (said(each.title), said(each.what), each.typed, each.kept) for each in self.here.elsewhere.unread
            if each.source is not None and each.source.spot.page == SHEET_LOANS_PAGE
        ]

    def assert_settled(self) -> None:
        """都送完、收完，兩邊一樣"""
        self.jobs.advance(60)
        self.assertEqual((self.here.status.kind, self.here.status.unsent), (StatusKind.COMPLETE, 0))
        self.assert_same_as_google(self.here)


class TestTypedOnThePage(SheetLoanCase):
    """在外借頁上加、改、刪"""

    def test_what_is_recorded_here_is_on_the_page(self):
        self.here.lend(self.breeze, self.sole, "甲團", "2025-09-03", "18 份")
        self.jobs.advance(30)
        self.assertEqual(self.page(), [["2025-09-03", "望春風", "", "甲團", "18 份", ""]])

    def test_a_row_added_on_the_page_is_taken_in(self):
        self.add_row("2026/3/1", "望春風", "", "校友團", "整套", "影本")
        self.look()
        self.assertEqual(self.loans(), [("2026-03-01", "校友團", "整套", "影本")])
        self.assertEqual(self.page(), [["2026-03-01", "望春風", "", "校友團", "整套", "影本"]])
        self.assertIn(("望春風", "新增了外借 校友團"), [(title, what) for title, what, *_sides in self.taken()])
        self.assert_settled()
        self.look()
        self.assertEqual(len(self.loans()), 1)

    def test_a_row_for_one_of_two_editions(self):
        named, other = self.editions("花好月圓")
        label = self.here.view.rows[SHEET_EDITIONS][named]["edition_label"]
        self.add_row("2026/3/1", "花好月圓", label, "校友團")
        self.look()
        self.assertEqual((len(self.loans(named)), len(self.loans(other))), (1, 0))

    def test_which_edition_is_asked_when_not_written(self):
        self.add_row("2026/3/1", "花好月圓", "", "校友團")
        self.look()
        self.assertFalse(self.here.view.rows[SHEET_LOANS])
        asked, = self.here.elsewhere.to_choose
        self.assertEqual(said(asked.title), "花好月圓")
        named = next(self.here.view.rows[SHEET_EDITIONS][each]["edition_label"] for each in self.editions("花好月圓"))
        self.here.choose(asked, 0, {field.key: named for field in asked.options[0].fields})
        self.jobs.advance(60)
        self.assertEqual(sum(len(self.loans(each)) for each in self.editions("花好月圓")), 1)
        self.assertEqual(self.page()[0][:4], ["2026-03-01", "花好月圓", named, "校友團"])

    def test_changing_a_row_changes_the_record(self):
        self.here.lend(self.breeze, self.sole, "甲團", "2025-09-03", "18 份")
        self.jobs.advance(30)
        for column, typed in (("日期", "2025年9月4日"), ("借給誰", "乙團"), ("給了什麼", "總譜"), ("備註", "還沒謝謝人家")):
            self.type("望春風", column, typed, SHEET_LOANS_PAGE)
        self.look()
        self.assertEqual(self.loans(), [("2025-09-04", "乙團", "總譜", "還沒謝謝人家")])
        self.assert_settled()
        item = next(each for each in self.here.elsewhere.on_sheet if said(each.what).endswith("給了什麼"))
        self.here.put_back(item)
        self.assertEqual(self.loans()[0][2], "18 份")
        self.assert_settled()
        self.assertEqual(self.page()[0][4], "18 份")

    def test_changing_the_title_moves_it_to_the_other_piece(self):
        self.here.lend(self.breeze, self.sole, "甲團", "2025-09-03")
        self.jobs.advance(30)
        labels = {self.here.view.rows[SHEET_EDITIONS][each]["edition_label"]: each for each in self.editions("花好月圓")}
        label = next(filter(None, labels))
        self.type("甲團", "版本", label, SHEET_LOANS_PAGE)
        self.type("甲團", "曲名", "花好月圓", SHEET_LOANS_PAGE)
        self.look()
        self.assertEqual((self.loans(), [each[1] for each in self.loans(labels[label])]), ([], ["甲團"]))
        self.assert_settled()

    def test_a_deleted_row_is_asked_about(self):
        for answer, left in ((0, 1), (1, 0)):
            with self.subTest(answer=answer):
                self.here.lend(self.breeze, self.sole, f"團{answer}", "2025-09-03")
                self.jobs.advance(30)
                before = len(self.loans()) - 1
                self.sheets.remove_row(SHEET_LOANS_PAGE, self.number(f"團{answer}", SHEET_LOANS_PAGE))
                self.touch()
                self.look()
                self.assertEqual(self.asked(), [("望春風", "2025/9/3", ["放回", "從譜庫移除"])])
                told = self.here.choose(self.here.elsewhere.to_choose[0], answer)
                self.assertIs(told, Choosing.DONE if answer else Choosing.WAITING)  # 放回的要連上 Google 才做
                self.jobs.advance(30)
                self.assertEqual(len(self.loans()), before + left)
                self.assert_settled()
        self.here.undo()
        self.assertEqual(sorted(each[1] for each in self.loans()), ["團0", "團1"])
        self.assert_settled()

    def test_a_date_nobody_can_read_is_left_and_can_be_typed_again(self):
        self.here.lend(self.breeze, self.sole, "甲團", "2025-09-03")
        self.jobs.advance(30)
        self.type("望春風", "日期", "去年九月", SHEET_LOANS_PAGE)
        self.look()
        self.assertEqual(self.unread(), [("望春風", "2025/9/3的日期", "去年九月", "2025-09-03")])
        self.assertEqual(self.loans()[0][0], "2025-09-03")
        self.here.retype(self.here.elsewhere.unread[-1], "2025/9/5")
        self.jobs.advance(60)
        self.assertEqual((self.loans()[0][0], self.unread()), ("2025-09-05", []))
        self.assertEqual(self.page()[0][0], "2025-09-05")

    def test_an_added_row_with_an_unreadable_date_is_still_a_record(self):
        self.add_row("去年九月", "望春風", "", "校友團")
        self.look()
        self.assertEqual(self.loans(), [("", "校友團", "", "")])
        self.assertEqual([each[2] for each in self.unread()], ["去年九月"])

    def test_a_piece_that_is_not_there_is_asked_about(self):
        self.add_row("2026/3/1", "沒有這一首", "", "校友團")
        self.look()
        self.assertFalse(self.here.view.rows[SHEET_LOANS])
        self.assertEqual(len(self.asked()), 1)
        self.assertEqual(self.page(), [["2026/3/1", "沒有這一首", "", "校友團", "", ""]])

    def test_a_piece_without_an_edition_gets_one(self):
        self.sheets.type_cells(SHEET_OVERVIEW, 曲名="將軍令")
        self.add_row("2026/3/1", "將軍令", "", "校友團")
        self.look()
        edition, = self.editions("將軍令")
        self.assertEqual([each[1] for each in self.loans(edition)], ["校友團"])

    def test_marking_on_the_overview_is_taken_in(self):
        self.type("望春風", "不可外借", "V")
        self.look()
        self.assertTrue(self.here.view.piece(self.breeze).not_for_loan)
        self.assertIn(("望春風", "不可外借", "不是", "是"), self.taken())
        self.here.set_not_for_loan(self.breeze, self.sole, False)
        self.assert_settled()
        self.assertEqual(self.shown_on_page("望春風", "不可外借"), "")


class TestPieceGoesAndComes(SheetLoanCase):
    """曲目、版本刪掉、拿回來、改名"""

    def setUp(self):
        super().setUp()
        self.here.lend(self.breeze, self.sole, "甲團", "2025-09-03", "18 份")
        self.jobs.advance(30)

    def test_the_record_keeps_the_title_after_the_piece_is_deleted(self):
        self.here.remove_piece(self.breeze)
        self.assert_settled()
        self.assertEqual(self.page(), [["2025-09-03", "望春風", "", "甲團", "18 份", ""]])
        self.type("甲團", "備註", "後來沒演", SHEET_LOANS_PAGE)  # 曲目不在了，別的欄照樣收
        self.look()
        self.assertEqual([row["notes"] for row in self.here.view.rows[SHEET_LOANS].values()], ["後來沒演"])
        self.assertEqual([title for title, what, *_sides in self.taken() if "備註" in what], ["望春風"])
        self.here.take_back(next(each.mark for each in self.here.thrown if each.name == "望春風"))
        self.assert_settled()
        self.assertEqual(self.loans(), [("2025-09-03", "甲團", "18 份", "後來沒演")])

    def test_renaming_the_piece_renames_it_on_the_page(self):
        self.here.set_info(self.breeze, "", self.sole, InfoField.TITLE, "望春風新編")
        self.assert_settled()
        self.assertEqual(self.page()[0][1], "望春風新編")
        self.assertEqual(self.loans(), [("2025-09-03", "甲團", "18 份", "")])

    def test_a_title_typed_for_a_deleted_piece_points_it_at_another(self):
        self.here.remove_piece(self.breeze)
        self.jobs.advance(30)
        other = next(entry for entry in self.here.view.pieces if len(self.editions(entry.title)) == 1)
        self.type("甲團", "曲名", other.title, SHEET_LOANS_PAGE)
        self.look()
        self.assertEqual([each[1] for each in self.loans(self.editions(other.title)[0])], ["甲團"])


class TestTwoComputers(SheetLoanCase):
    """兩台電腦"""

    def setUp(self):
        super().setUp()
        self.there = self.started("另一台")

    def test_each_records_one_and_neither_is_lost(self):
        self.here.lend(self.breeze, self.sole, "甲團", "2025-09-03")
        self.there.lend(self.breeze, self.sole, "甲團", "2025-09-03")
        self.there.lend(self.breeze, self.sole, "乙團", "2025-09-04")
        for _again in range(2):
            for core in (self.here, self.there):
                self.look(core)
        for core in (self.here, self.there):
            self.assertEqual([each[1] for each in self.loans(core=core)], ["乙團", "甲團", "甲團"])
        self.assertEqual(len(self.page()), 3)
        self.assertEqual(self.asked(), [])

    def test_a_record_for_a_piece_deleted_there_keeps_its_title(self):
        self.there.remove_piece(self.breeze)
        self.here.lend(self.breeze, self.sole, "甲團", "2025-09-03")
        for _again in range(2):
            for core in (self.there, self.here):
                self.look(core)
        self.assertEqual([row["piece_title"] for row in self.rows_of(SHEET_LOANS)], ["望春風"])

    def test_choosing_that_the_piece_is_gone_keeps_its_title_on_the_records(self):
        """一台刪掉、另一台改了：選了照刪掉的，借出過、演過的還看得懂是哪一首"""
        self.there.remove_piece(self.breeze)
        self.jobs.advance(30)
        self.here.add_to_program(self.here.add_concert("夏季公演"), [(self.breeze, "")])
        self.here.lend(self.breeze, self.sole, "甲團", "2025-09-03")
        self.here.set_info(self.breeze, "", self.sole, InfoField.NOTES, "這台改的")
        self.jobs.advance(30)
        asked, = self.here.elsewhere.to_choose
        self.here.choose(asked, 1)
        self.assertIsNone(self.here.view.piece(self.breeze))
        rows = self.here.view.rows
        self.assertEqual([row["piece_title"] for row in rows[SHEET_LOANS].values()], ["望春風"])
        self.assertEqual({row["piece_title"] for row in rows[SHEET_PERFORMANCES].values() if row["piece_id"] == self.breeze}, {"望春風"})
        self.here.undo()
        self.assertEqual([row["piece_title"] for row in self.here.view.rows[SHEET_LOANS].values()], [""])


if __name__ == "__main__":
    unittest.main()
