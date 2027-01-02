# -*- coding: utf-8 -*-
"""
工作表的一列屬於哪一列、用到哪一列（core/catalog_owners.py）：每一個指著別張工作表的欄都要登記
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import (
    NUMBERED_SHEETS, SHEET_DURATIONS, SHEET_EDITIONS, SHEET_HEADERS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PERFORMANCES, SHEET_PIECES,
)
from core.catalog_owners import owner_of, registered_columns
from core.catalog_state import CatalogState
from core.constants import LOCALE_ZH_TW
from services.catalog_writer import CatalogBatch

# 結尾是 _id、指的不是譜庫目錄裡的一列：Drive 與 HuaXia 的東西；使用中的版本是曲目挑的，版本屬於曲目
_ELSEWHERE = {
    "drive_file_id", "drive_folder_id", "source_folder_id", "huaxia_piece_id", "huaxia_folder_id", "active_edition_id",
}


class TestOwners(unittest.TestCase):
    """誰屬於誰只寫在一個地方"""

    def test_every_column_that_points_at_another_row_is_registered(self):
        for sheet in NUMBERED_SHEETS:
            with self.subTest(sheet=sheet):
                pointing = {key for key in SHEET_HEADERS[sheet] if key.endswith("_id")} - _ELSEWHERE
                self.assertEqual(registered_columns(sheet), pointing)

    def test_an_old_duration_belongs_to_the_edition(self):
        self.assertEqual(owner_of(SHEET_DURATIONS, {"piece_id": "p1", "edition_id": "e1", "movement_id": ""}), (SHEET_PIECES, "p1"))
        self.assertEqual(owner_of(SHEET_DURATIONS, {"piece_id": "", "edition_id": "e1", "movement_id": ""}), (SHEET_EDITIONS, "e1"))
        self.assertEqual(owner_of(SHEET_PARTS, {"edition_id": "e1", "movement_id": "m1"}), (SHEET_EDITIONS, "e1"))
        self.assertIsNone(owner_of(SHEET_PIECES, {"composer_id": "c1"}))

    def test_a_row_that_belongs_to_nothing_is_never_added(self):
        """主人空著的列人看不到也刪不掉：不管哪一條路，一次寫入都放不進去。演出紀錄的場次可以之後再補"""
        state = CatalogState.empty(LOCALE_ZH_TW)
        for sheet in (SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_DURATIONS):
            with self.subTest(sheet=sheet):
                batch = CatalogBatch(state.tables(), set(), state.locale, lambda: "new")
                with self.assertRaises(ValueError):
                    batch.add(sheet, {"notes": "沒有主人"})
                self.assertFalse(batch.changed)
        batch = CatalogBatch(state.tables(), set(), state.locale, lambda: "new")
        batch.add(SHEET_EDITIONS, {"piece_id": "p1"})
        batch.add(SHEET_PERFORMANCES, {"piece_id": "p1"})
        self.assertTrue(batch.changed)


if __name__ == "__main__":
    unittest.main()
