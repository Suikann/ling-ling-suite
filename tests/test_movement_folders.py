# -*- coding: utf-8 -*-
"""
每個樂章的子資料夾記在哪裡、兩台都改過時怎麼合、以前的版本沒有記的怎麼認（core/movement_folders.py）
"""
import os
import sys
import unittest
from dataclasses import replace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_conflicts import Conflict
from core.catalog_constants import CORE_SHEETS, SHEET_EDITIONS, SHEET_HEADERS, SHEET_MOVEMENTS, SHEET_PARTS
from core.catalog_drive_bin import FOLDER, with_emptied
from core.catalog_models import DriveFile
from core.catalog_state import CatalogState
from core.catalog_trees import without_gone_movements
from core.constants import LOCALE_ZH_TW
from core.movement_folder_steps import with_kept_folders
from core.movement_folders import COLUMN, MovementFolder, as_cell, merged_cell, movement_folders, told_apart


def cell(**folders: str) -> str:
    """樂章 → 資料夾的 ID，後面接「?」的還沒整理好"""
    return as_cell({key: MovementFolder(value.rstrip("?"), value.endswith("?")) for key, value in folders.items()})


class TestCell(unittest.TestCase):
    """記在一格裡"""

    def test_what_is_written_reads_back(self):
        folders = {"m2": MovementFolder("B"), "m1": MovementFolder("A", True), "m3": MovementFolder("", True)}
        self.assertEqual(movement_folders({COLUMN: as_cell(folders)}), folders)

    def test_the_order_does_not_matter(self):
        self.assertEqual(cell(a="1", b="2"), cell(b="2", a="1"))

    def test_nothing_is_an_empty_cell(self):
        self.assertEqual(cell(), "")
        self.assertEqual(as_cell({"m1": MovementFolder("")}), "")

    def test_what_somebody_typed_there_is_no_folder(self):
        for text in ("我的資料夾", "[1]", '{"m1": 3}', "{"):
            with self.subTest(text=text):
                self.assertEqual(movement_folders({COLUMN: text}), {})


class TestMerged(unittest.TestCase):
    """兩邊都改過同一格"""

    def test_each_movement_on_its_own(self):
        self.assertEqual(merged_cell("", cell(a="1"), cell(b="2")), cell(a="1", b="2"))
        self.assertEqual(merged_cell(cell(a="1"), cell(a="1", b="2"), cell(a="1", c="3")), cell(a="1", b="2", c="3"))

    def test_only_one_side_changed(self):
        self.assertEqual(merged_cell(cell(a="1"), cell(a="1"), ""), "")
        self.assertEqual(merged_cell(cell(a="1"), "", cell(a="1")), "")
        self.assertEqual(merged_cell(cell(a="1?"), cell(a="1", b="2"), cell(a="1?", c="3")), cell(a="1", b="2", c="3"))

    def test_both_made_a_folder_and_the_scores_in_the_other_one_are_moved(self):
        self.assertEqual(merged_cell("", cell(a="mine"), cell(a="theirs")), cell(a="theirs?"))

    def test_what_is_not_settled_on_either_side_stays_so(self):
        self.assertEqual(merged_cell("", cell(a="?"), cell(a="1")), cell(a="1?"))
        self.assertEqual(merged_cell(cell(a="1"), cell(a="1?", b="2"), cell(b="3")), cell(a="1?", b="3?"))


class TestToldApart(unittest.TestCase):
    """以前的版本沒有記：照名稱認一次"""

    def told(self, movements: dict, folders: dict, scores: dict = None, known: tuple = (), new: tuple = ()) -> dict:
        """movements 是樂章 → 取過的名稱；folders 是資料夾的 ID → 名稱；scores 是資料夾 → 裡面的譜各在哪個樂章"""
        files = {(folder, place): movement for folder, listed in (scores or {}).items() for place, movement in enumerate(listed)}
        return told_apart(
            movements, known, {f"{folder}-{place}": movement for (folder, place), movement in files.items() if movement},
            [DriveFile(folder_id, name) for folder_id, name in folders.items()],
            {folder_id: [DriveFile(f"{folder}-{place}", "") for folder, place in files if folder == folder_id] for folder_id in folders}, new,
        )

    def test_by_the_name_it_had(self):
        self.assertEqual(self.told({"a": ["Ⅰ"], "b": ["Ⅱ"]}, {"x": "Ⅱ", "y": "Ⅰ"}), {"a": "y", "b": "x"})

    def test_the_scores_inside_say_more_than_the_name(self):
        """編號往後挪了一個：「Ⅱ」是現在的第一個，也是以前的第二個"""
        self.assertEqual(
            self.told({"a": ["Ⅱ", "Ⅰ"], "b": ["Ⅲ", "Ⅱ"]}, {"x": "Ⅰ", "y": "Ⅱ"}, {"x": ["a"], "y": ["b", "b"]}), {"a": "x", "b": "y"},
        )

    def test_the_name_it_had_last_comes_first(self):
        self.assertEqual(self.told({"a": ["Ⅰ", "Ⅱ"], "b": ["Ⅱ", "Ⅲ"]}, {"x": "Ⅰ", "y": "Ⅱ"}), {"a": "x", "b": "y"})

    def test_a_folder_with_the_scores_of_another_movement_is_not_it(self):
        self.assertEqual(self.told({"a": ["Ⅱ"], "b": ["Ⅲ"]}, {"x": "Ⅱ"}, {"x": ["b"]}), {})

    def test_a_name_nobody_gave_is_not_it_even_with_its_scores_inside(self):
        self.assertEqual(self.told({"a": ["Ⅰ"]}, {"x": "我放的"}, {"x": ["a"]}), {})

    def test_the_same_name_twice_cannot_be_told(self):
        self.assertEqual(self.told({"a": ["Ⅰ"]}, {"x": "Ⅰ", "y": "Ⅰ"}), {})

    def test_a_new_movement_takes_only_an_empty_folder_of_that_name(self):
        """人自己建的、放了東西的同名資料夾不用"""
        for new, expected in (((), {"a": "x"}), (("a",), {})):
            self.assertEqual(self.told({"a": ["Ⅰ"]}, {"x": "Ⅰ"}, {"x": [None]}, new=new), expected)
        self.assertEqual(self.told({"a": ["Ⅰ"]}, {"x": "Ⅰ"}, new=("a",)), {"a": "x"})

    def test_what_is_known_already_is_left_out(self):
        self.assertEqual(self.told({"a": ["Ⅰ"]}, {"x": "Ⅰ"}, known=("x",)), {})


class TestAfterMerging(unittest.TestCase):
    """跟 Google 上的合好之後"""

    @staticmethod
    def state(cells: str = "", movements: tuple = ("m1",), home: str = "home", **part: str) -> CatalogState:
        """一首一個版本，資料夾是 home；樂章是 movements；一份分譜"""
        blank = {sheet: dict.fromkeys(SHEET_HEADERS[sheet], "") for sheet in CORE_SHEETS}
        rows = {
            **CatalogState.empty(LOCALE_ZH_TW).rows,
            SHEET_EDITIONS: {"e1": {**blank[SHEET_EDITIONS], "id": "e1", "piece_id": "p1", "drive_folder_id": home, COLUMN: cells}},
            SHEET_MOVEMENTS: {each: {**blank[SHEET_MOVEMENTS], "id": each, "piece_id": "p1"} for each in movements},
            SHEET_PARTS: {"t1": {**blank[SHEET_PARTS], "id": "t1", "edition_id": "e1", "movement_id": "m1", **part}},
        }
        return CatalogState(LOCALE_ZH_TW, rows)

    def cell_of(self, state: CatalogState) -> str:
        """那個版本記著的"""
        return state.rows[SHEET_EDITIONS]["e1"][COLUMN]

    def test_an_older_row_put_back_does_not_forget_the_folder(self):
        before = self.state(cell(m1="A", m2="B"), ("m1", "m2"))
        asked = (Conflict(SHEET_MOVEMENTS, ("m1",)),)
        for name, state, expected in (
            ("樂章還在的", self.state("", ("m1",)), cell(m1="A")), ("已經換了", self.state(cell(m1="C"), ("m1",)), cell(m1="C")),
            ("版本換了資料夾", self.state("", ("m1",), home="other"), ""),
            ("別台刪了、還沒選", replace(self.state("", ("m1",)), conflicts=asked), ""),
        ):
            with self.subTest(name=name):
                self.assertEqual(self.cell_of(with_kept_folders(before, state)), expected)

    def test_a_folder_nobody_uses_is_looked_at_again_once_it_is_emptied(self):
        state = replace(self.state(cell(m1="A")), drive_bin={f"{FOLDER}old": "2026-12-11T19:32:17+08:00"})
        self.assertEqual(with_emptied(state, ("old", "A", "home", "人建的")).drive_bin, {f"{FOLDER}old": ""})

    def test_a_part_of_a_movement_that_is_gone_belongs_to_the_whole_piece(self):
        gone = self.state(movements=())
        self.assertEqual(without_gone_movements(gone.rows, ())[SHEET_PARTS]["t1"]["movement_id"], "")
        asked = (Conflict(SHEET_MOVEMENTS, ("m1",)),)
        self.assertIs(without_gone_movements(gone.rows, asked), gone.rows, "留不留還沒選")
        there = self.state()
        self.assertIs(without_gone_movements(there.rows, ()), there.rows)


if __name__ == "__main__":
    unittest.main()
