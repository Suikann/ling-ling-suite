# -*- coding: utf-8 -*-
"""
CatalogService.send：送出去的同時從給人看的頁收進了什麼、哪些判斷不了、哪一列是在試算表上改的（#212）
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import SHEET_OVERVIEW, SHEET_PIECES
from core.catalog_decisions import Picked, UndecidedKind
from core.catalog_rows import read_records
from services.catalog_writer import ByCore
from tests.catalog_core_case import GoogleCoreTestCase

STAMP = {"changed_at": "2026-12-27T14:02:00+08:00", "changed_by": "試算表"}


class TestSend(GoogleCoreTestCase):
    """送一次"""

    def setUp(self):
        super().setUp()
        self.service = self.connect()
        self.service.read_whole()

    def number(self, title: str) -> int:
        """曲目總覽裡一首在第幾列"""
        return next(n for n, row in enumerate(self.sheets.rows(SHEET_OVERVIEW), start=1) if title in row)

    def test_only_what_was_typed_on_the_page_is_stamped(self):
        self.sheets.set_cell(SHEET_OVERVIEW, self.sheets.cell_of(SHEET_OVERVIEW, "備註", self.number("望春風")), "人打的")
        seen = {}
        self.service.send(lambda batch: seen.update(rows=read_records(batch.tables[SHEET_PIECES], SHEET_PIECES)), by_core=ByCore(STAMP))
        stamped = [row["title"] for row in self.rows_of(SHEET_PIECES) if row["changed_by"] == "試算表"]
        self.assertEqual(stamped, ["望春風"])
        self.assertEqual([row["title"] for row in seen["rows"] if row["changed_at"] == STAMP["changed_at"]], ["望春風"])

    def test_a_row_deleted_on_the_page_is_asked_about_before_anything_is_written(self):
        self.sheets.remove_row(SHEET_OVERVIEW, self.number("望春風"))
        writes = len(self.sheets.writes)
        _value, report = self.service.send(lambda batch: None)
        self.assertEqual([(each.kind, each.spot.title) for each in report.undecided], [(UndecidedKind.MISSING, "望春風")])
        self.assertEqual(len(self.sheets.writes), writes)
        self.assertEqual(len([row for row in self.rows_of(SHEET_PIECES) if row["title"] == "望春風"]), 1)
        _value, report = self.service.send(lambda batch: None, decisions=[Picked(report.undecided[0], 0)])
        self.assertEqual(report.undecided, ())
        self.assertTrue(self.number("望春風"))


if __name__ == "__main__":
    unittest.main()
