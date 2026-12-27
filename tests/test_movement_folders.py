# -*- coding: utf-8 -*-
"""
每個樂章的子資料夾記在哪裡、兩台都改過時怎麼合、以前的版本沒有記的怎麼認（core/movement_folders.py）
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_models import DriveFile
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


if __name__ == "__main__":
    unittest.main()
