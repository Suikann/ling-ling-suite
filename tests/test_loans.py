# -*- coding: utf-8 -*-
"""
譜庫核心的外借：標不可外借、記一筆借給誰、刪掉記錯的，匯出時順便記的（services/loan_actions.py）
"""
import os
import sys
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.catalog_constants import SHEET_EDITIONS, SHEET_LOANS, SHEET_MOVEMENTS, SHEET_PARTS
from core.catalog_steps import Area
from core.catalog_view import Lendable
from core.loans import BadLoan, EditionNotForLoan, given_from
from core.voice_edits import NotThere
from services.catalog_core import CatalogCore
from services.file_service import FileService
from services.handover import Handover
from tests.catalog_core_case import CoreTestCase, add_places
from tests.failing_writes import FailingWrites


class LoanCase(CoreTestCase):
    """「望春風」只有一個版本；「春天」有兩個版本（第一個沒有名稱、手抄譜），各有整首與兩個樂章"""

    def setUp(self):
        super().setUp()
        self.core = self.open()
        self.breeze = self.import_into(self.core, self.folder("望春風", "望春風-總譜.pdf", "望春風-梆笛.pdf"))
        self.spring = self.import_into(self.core, self.folder("春天", "春天-總譜.pdf", "春天-梆笛.pdf"))
        self.core._change(lambda edits: add_places(edits, self.spring))
        self.first, self.second = self.editions(self.spring)
        self.sole, = self.editions(self.breeze)

    def editions(self, piece_id: str) -> list:
        """一首的版本（編號）"""
        return [row_id for row_id, row in self.core._state.rows[SHEET_EDITIONS].items() if row["piece_id"] == piece_id]

    def loans(self, edition_id: str, core: CatalogCore = None) -> list:
        """一個版本借出過的：日期、借給誰、給了什麼"""
        return [(each.date, each.borrower, each.items) for each in (core or self.core).view.loans.of(edition_id)]

    def entry(self, piece_id: str):
        """曲目清單的一列"""
        return next(entry for entry in self.core.view.pieces if entry.id == piece_id)

    def parts(self, edition_id: str, movement: str = "") -> list:
        """一個版本在一個樂章有譜的每一份（分譜的編號）；movement 是樂章名稱，整首的是空字串"""
        rows = self.core.view.rows
        names = {row_id: row["name"] for row_id, row in rows[SHEET_MOVEMENTS].items()}
        return [
            row_id for row_id, row in rows[SHEET_PARTS].items()
            if row["edition_id"] == edition_id and names.get(row["movement_id"], "") == movement and row["md5"]
        ]

    def given(self, *part_ids: str) -> list:
        """寫好了的那幾份"""
        return list(given_from(self.core.view, part_ids).values())


class TestNotForLoan(LoanCase):
    """標不可外借：跟著版本"""

    def test_one_edition_may_be_closed_while_the_other_is_not(self):
        self.core.set_not_for_loan(self.spring, self.second, True)
        self.assertFalse(self.core.view.piece(self.spring, "", self.first).not_for_loan)
        self.assertTrue(self.core.view.piece(self.spring, "", self.second).not_for_loan)
        self.assertEqual([each.not_for_loan for each in self.core.view.piece(self.spring).all_editions], [False, True])
        self.assertEqual(self.entry(self.spring).lendable, Lendable.SOME)
        self.assertEqual(self.entry(self.breeze).lendable, Lendable.ALL)

    def test_every_movement_of_the_edition_is_closed_with_it(self):
        self.core.set_not_for_loan(self.spring, self.second, True)
        for movement in self.entry(self.spring).movements:
            self.assertTrue(self.core.view.piece(self.spring, movement.id, self.second).not_for_loan)

    def test_a_piece_whose_every_edition_is_closed(self):
        self.core.set_not_for_loan(self.breeze, self.sole, True)
        self.assertEqual(self.entry(self.breeze).lendable, Lendable.NONE)
        self.core.set_not_for_loan(self.breeze, self.sole, False)
        self.assertEqual(self.entry(self.breeze).lendable, Lendable.ALL)

    def test_a_piece_without_an_edition_gets_one(self):
        """在試算表上加的一首還沒有版本"""
        piece_id = self.core.create_piece("將軍令")
        self.core._change(lambda edits: [
            edits.delete(SHEET_EDITIONS, number) for number, row in enumerate(edits.tables[SHEET_EDITIONS][1:], start=2)
            if piece_id in row
        ])
        self.core.set_not_for_loan(piece_id, "", True)
        self.assertTrue(self.core.view.piece(piece_id).not_for_loan)

    def test_undo_says_where_and_works_after_reopening(self):
        self.core.set_not_for_loan(self.spring, self.second, True)
        again = self.open()
        travelled = again.undo()
        self.assertEqual(
            (travelled.spot.area, travelled.spot.piece_id, travelled.spot.edition_id), (Area.INFO, self.spring, self.second),
        )
        self.assertFalse(again.view.piece(self.spring, "", self.second).not_for_loan)

    def test_an_edition_deleted_meanwhile_is_not_marked(self):
        self.core.remove_edition(self.second)
        with self.assertRaises(NotThere):
            self.core.set_not_for_loan(self.spring, self.second, True)


class TestLoans(LoanCase):
    """記一筆、刪掉一筆"""

    def test_the_newest_comes_first_and_the_undated_last(self):
        for date, borrower in (("2024-03-08", "甲團"), ("", "乙團"), ("2025-09-03", "丙團"), ("2025-09-03", "丁團")):
            self.core.lend(self.breeze, self.sole, borrower, date)
        self.assertEqual([each[1] for each in self.loans(self.sole)], ["丁團", "丙團", "甲團", "乙團"])
        self.assertEqual(self.loans(self.sole, self.open()), self.loans(self.sole))

    def test_the_same_thing_lent_twice_on_one_day_is_two_records(self):
        for _again in range(2):
            self.core.lend(self.breeze, self.sole, "甲團", "2025-09-03", "總譜")
        self.assertEqual(self.loans(self.sole), [("2025-09-03", "甲團", "總譜")] * 2)

    def test_a_record_belongs_to_one_edition(self):
        self.core.lend(self.spring, self.second, "甲團", "2025-09-03")
        self.assertEqual((len(self.loans(self.first)), len(self.loans(self.second))), (0, 1))

    def test_who_borrowed_before(self):
        for edition, borrower in ((self.sole, "甲團"), (self.second, "乙團"), (self.sole, " 甲團 ")):
            self.core.lend(self.spring if edition == self.second else self.breeze, edition, borrower, "2025-09-03")
        self.assertEqual(self.core.view.loans.borrowers, ("甲團", "乙團"))

    def test_nobody_named_is_not_recorded(self):
        with self.assertRaises(BadLoan):
            self.core.lend(self.breeze, self.sole, "  ", "2025-09-03")
        self.assertFalse(self.loans(self.sole))

    def test_an_edition_not_for_loan_takes_no_new_record_but_keeps_the_old(self):
        self.core.lend(self.breeze, self.sole, "甲團", "2025-09-03")
        self.core.set_not_for_loan(self.breeze, self.sole, True)
        with self.assertRaises(EditionNotForLoan):
            self.core.lend(self.breeze, self.sole, "乙團", "2025-09-04")
        self.assertEqual([each[1] for each in self.loans(self.sole)], ["甲團"])

    def test_deleting_one_and_taking_it_back(self):
        loan = self.core.lend(self.breeze, self.sole, "甲團", "2025-09-03", "總譜")
        self.core.remove_loan(loan)
        self.assertFalse(self.loans(self.sole))
        again = self.open()
        entry, = again.thrown
        self.assertEqual((entry.sheet, entry.name, entry.title, entry.piece_id), (SHEET_LOANS, "甲團", "望春風", self.breeze))
        again.take_back(entry.mark)
        self.assertEqual(self.loans(self.sole, again), [("2025-09-03", "甲團", "總譜")])
        self.assertFalse(again.thrown)
        with self.assertRaises(NotThere):
            self.core.remove_loan("沒有這一筆")

    def test_a_deleted_record_still_says_which_piece_after_the_piece_is_deleted(self):
        """先刪外借、再刪那一首：列出來的看得出是哪一首、哪個版本，兩首借給同一團的才分得開"""
        for piece_id, edition_id in ((self.breeze, self.sole), (self.spring, self.second)):
            self.core.remove_loan(self.core.lend(piece_id, edition_id, "甲團", "2025-09-03"))
            self.core.remove_piece(piece_id)
        listed = [(each.name, each.title, each.edition) for each in self.core.thrown if each.sheet == SHEET_LOANS]
        self.assertEqual(listed, [("甲團", "春天", "手抄譜"), ("甲團", "望春風", "")])
        self.core.take_back(next(each.mark for each in self.core.thrown if each.title == "望春風"))
        row, = self.core.view.rows[SHEET_LOANS].values()
        self.assertEqual((row["piece_title"], row["piece_id"]), ("望春風", self.breeze))

    def test_deleting_is_undone_after_reopening(self):
        loan = self.core.lend(self.breeze, self.sole, "甲團", "2025-09-03", "總譜")
        self.core.remove_loan(loan)
        again = self.open()
        travelled = again.undo()
        self.assertEqual((travelled.spot.area, travelled.spot.piece_id), (Area.INFO, self.breeze))
        self.assertEqual(self.loans(self.sole, again), [("2025-09-03", "甲團", "總譜")])

    def test_records_outlive_the_edition_and_the_piece(self):
        """刪掉的時候曲名記著，拿回來就接得上；改名之後照新的名稱找得到"""
        self.core.lend(self.spring, self.second, "甲團", "2025-09-03")
        self.core.remove_edition(self.second)
        row, = self.core.view.rows[SHEET_LOANS].values()
        self.assertEqual(row["piece_title"], "春天")
        self.core.undo()
        self.assertEqual([each[1] for each in self.loans(self.second)], ["甲團"])
        self.core.remove_piece(self.spring)
        self.core.remove_loan(row["id"])  # 曲目已經不在的也刪得掉、拿得回來
        entry = self.core.thrown[0]
        self.assertEqual((entry.name, entry.title, entry.piece_id), ("甲團", "春天", ""))
        self.core.take_back(entry.mark)
        self.assertEqual(len(self.core.view.rows[SHEET_LOANS]), 1)


class TestHandover(LoanCase):
    """匯出時順便記的"""

    def setUp(self):
        super().setUp()
        self.at = datetime(2026, 12, 28, 23, 50).astimezone()
        self.core._now = lambda: self.at
        self.handover = Handover(self.core)

    def test_one_export_is_one_record_for_each_edition(self):
        self.handover.give("甲團", self.given(
            *self.parts(self.sole), *self.parts(self.second, "春雨"), *self.parts(self.second, "水鄉綠野"), *self.parts(self.first),
        ))
        self.assertEqual(self.loans(self.sole), [("2026-12-28", "甲團", "2 份")])
        self.assertEqual(self.loans(self.second), [("2026-12-28", "甲團", "Ⅰ 水鄉綠野　1 份、Ⅱ 春雨　1 份")])
        self.assertEqual(self.loans(self.first), [("2026-12-28", "甲團", "整首　2 份")])
        self.core.undo()  # 一次匯出是一步
        self.assertFalse(self.core.view.rows[SHEET_LOANS])

    def test_going_on_with_the_rest_is_the_same_record(self):
        score, flute = self.given(*self.parts(self.sole))
        self.handover.give("甲團", [score])
        self.assertEqual(self.loans(self.sole), [("2026-12-28", "甲團", "1 份")])
        self.at += timedelta(hours=1)
        self.handover.give("甲團", [score, flute])  # 總譜又寫了一次，還是那一份
        self.assertEqual(self.loans(self.sole), [("2026-12-28", "甲團", "2 份")])
        Handover(self.core).give("甲團", [score])  # 另一次匯出另外一筆
        self.assertEqual(self.loans(self.sole), [("2026-12-29", "甲團", "1 份"), ("2026-12-28", "甲團", "2 份")])

    def test_the_rest_for_somebody_else_is_another_record(self):
        score, flute = self.given(*self.parts(self.sole))
        self.handover.give("甲團", [score])
        self.handover.give("乙團", [flute])
        self.assertEqual(sorted(self.loans(self.sole)), [("2026-12-28", "乙團", "1 份"), ("2026-12-28", "甲團", "1 份")])

    def test_nobody_named_or_nothing_written_is_not_recorded(self):
        self.handover.give("  ", self.given(*self.parts(self.sole)))
        self.handover.give("甲團", [])
        self.assertFalse(self.core.view.rows[SHEET_LOANS])

    def test_a_record_deleted_in_between_is_written_again_in_full(self):
        score, flute = self.given(*self.parts(self.sole))
        self.handover.give("甲團", [score])
        self.core.undo()
        self.handover.give("甲團", [flute])
        self.assertEqual(self.loans(self.sole), [("2026-12-28", "甲團", "2 份")])

    def test_what_somebody_typed_over_is_left(self):
        score, flute = self.given(*self.parts(self.sole))
        self.handover.give("甲團", [score])
        self.core._change(lambda edits: edits.set(SHEET_LOANS, 2, "items", "總譜，影本"))
        self.handover.give("甲團", [flute])
        self.assertEqual(sorted(each[2] for each in self.loans(self.sole)), ["1 份", "總譜，影本"])

    def test_given_out_all_the_same_when_closed_or_deleted_meanwhile(self):
        """寫的時候別處標了不可外借、刪掉了：譜已經給出去了，照樣記，看得懂是哪一首"""
        closed, gone = self.given(*self.parts(self.sole)), self.given(*self.parts(self.second, "春雨"))
        self.core.set_not_for_loan(self.breeze, self.sole, True)
        self.core.remove_edition(self.second)
        self.handover.give("甲團", [*closed, *gone])
        self.assertEqual(self.loans(self.sole), [("2026-12-28", "甲團", "2 份")])
        row = next(row for row in self.core.view.rows[SHEET_LOANS].values() if row["edition_id"] == self.second)
        self.assertEqual((row["piece_title"], row["items"]), ("春天", "Ⅱ 春雨　1 份"))
        self.core.take_back(self.core.thrown[0].mark)
        self.assertEqual([each[1] for each in self.loans(self.second)], ["甲團"])

    def test_a_full_disk_keeps_it_for_the_next_time(self):
        files = FailingWrites()
        self.core = self.open(files)
        self.core._now = lambda: self.at
        handover = Handover(self.core)
        score, flute = self.given(*self.parts(self.sole))
        files.block(os.path.join(self.catalog, "catalog.json"))
        self.assertFalse(handover.give("甲團", [score]))
        self.assertIsInstance(handover.error, OSError)
        self.assertEqual(handover.owed, ("甲團",))
        files.unblock()
        self.assertTrue(handover.give("乙團", [flute]))
        self.assertEqual((sorted(each[1] for each in self.loans(self.sole)), handover.owed), (["乙團", "甲團"], ()))
        self.assertEqual(len(self.open(FileService()).view.rows[SHEET_LOANS]), 2)


if __name__ == "__main__":
    unittest.main()
