# -*- coding: utf-8 -*-
"""
工作表的一列屬於哪一列、用到哪一列（core/catalog_owners.py）：每一個指著別張工作表的欄都要登記
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import (
    NUMBERED_SHEETS, SHEET_DURATIONS, SHEET_EDITIONS, SHEET_HEADERS, SHEET_PARTS, SHEET_PIECES,
)
from core.catalog_owners import owner_of, registered_columns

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


if __name__ == "__main__":
    unittest.main()
