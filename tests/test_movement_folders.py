# -*- coding: utf-8 -*-
"""
每個樂章的子資料夾記在哪裡、兩台都改過時怎麼合、以前的版本沒有記的怎麼認（core/movement_folders.py）
"""
import json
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
from core.drive_name_keys import movement_key
from core.movement_folder_steps import with_kept_folders, with_left_over, with_told_apart
from core.movement_folders import COLUMN, DROPPED, MovementFolder, as_cell, merged_cell, movement_folders, told_apart, without_drive_folder


def cell(**folders: str) -> str:
    """樂章 → 資料夾的 ID，後面接「?」的還沒整理好，再後面是沒有算數的那一個"""
    return as_cell(movement_folders({COLUMN: json.dumps(folders)}))


class TestCell(unittest.TestCase):
    """記在一格裡"""

    def test_what_is_written_reads_back(self):
        folders = {
            "m2": MovementFolder("B"), "m1": MovementFolder("A", True), "m3": MovementFolder("", True),
            "m4": MovementFolder("C", True, ("D", "E")), "m5": MovementFolder("", True, ("F",)),
        }
        self.assertEqual(movement_folders({COLUMN: as_cell(folders)}), folders)

    def test_what_was_written_before_there_could_be_two_is_read(self):
        self.assertEqual(movement_folders({COLUMN: '{"m1": "A", "m2": "B?", "m3": "?"}'}), {
            "m1": MovementFolder("A"), "m2": MovementFolder("B", True), "m3": MovementFolder("", True),
        })

    def test_the_order_does_not_matter(self):
        self.assertEqual(cell(a="1", b="2"), cell(b="2", a="1"))
        self.assertEqual(cell(a="1?2,3"), cell(a="1?3,2"))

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
        """沒有算數的那一個也寫著：哪一台都搬得了"""
        merged = merged_cell("", cell(a="mine"), cell(a="theirs"))
        self.assertEqual(merged, cell(a="theirs?mine"))
        self.assertEqual(movement_folders({COLUMN: merged}), {"a": MovementFolder("theirs", True, ("mine",))})
        self.assertEqual(merged_cell("", cell(a="third"), merged), cell(a="theirs?mine,third"))
        self.assertEqual(merged_cell("", cell(a="theirs?other"), merged), cell(a="theirs?mine,other"))
        self.assertEqual(merged_cell(merged, cell(a="theirs"), merged), cell(a="theirs"), "搬好了")

    def test_a_folder_both_took_for_different_movements_goes_to_the_one_on_google(self):
        """另一個樂章的之後另外找地方，不會兩個樂章放在同一個資料夾"""
        self.assertEqual(merged_cell("", cell(a="1"), cell(b="1")), cell(a="?", b="1"))
        self.assertEqual(merged_cell("", cell(b="1", c="2"), cell(a="1", c="2")), cell(a="1", b="?", c="2"))
        self.assertEqual(merged_cell("", cell(a="1", b="2"), cell(a="2")), cell(a="2?1", b="?"))

    def test_what_is_not_settled_on_either_side_stays_so(self):
        self.assertEqual(merged_cell("", cell(a="?"), cell(a="1")), cell(a="1?"))
        self.assertEqual(merged_cell(cell(a="1"), cell(a="1?", b="2"), cell(b="3")), cell(a="1?", b="3?2"))


class TestToldApart(unittest.TestCase):
    """以前的版本沒有記：照裡面的譜與名稱認一次"""

    def told(self, movements: dict, folders: dict, scores: dict, known: tuple = ()) -> dict:
        """movements 是樂章 → 取過的名稱；folders 是資料夾的 ID → 名稱；scores 是資料夾 → 裡面的譜各在哪個樂章，整首的是空字串，沒有登記的是
        None，後面接「 丟掉」的在垃圾桶裡。交出的是樂章 → 資料夾，後面寫著另外的那一個"""
        files = {f"{folder}-{place}": movement for folder, listed in scores.items() for place, movement in enumerate(listed)}
        found = told_apart(
            movements, known,
            {file_id: movement.removesuffix(" 丟掉") for file_id, movement in files.items() if movement not in (None, " 丟掉")},
            [DriveFile(folder_id, name) for folder_id, name in folders.items()],
            {folder_id: [
                DriveFile(file_id, "", trashed=(movement or "").endswith(" 丟掉")) for file_id, movement in files.items()
                if file_id.startswith(f"{folder_id}-")
            ] for folder_id in folders},
        )
        return json.loads(as_cell(found) or "{}")

    def test_the_name_it_had_and_a_score_of_it_inside(self):
        self.assertEqual(self.told({"a": ["Ⅰ"], "b": ["Ⅱ"]}, {"x": "Ⅱ", "y": "Ⅰ"}, {"x": ["b", None], "y": ["a"]}), {"a": "y", "b": "x"})

    def test_the_scores_inside_say_more_than_the_name(self):
        """編號往後挪了一個：「Ⅱ」是現在的第一個，也是以前的第二個"""
        self.assertEqual(
            self.told({"a": ["Ⅱ", "Ⅰ"], "b": ["Ⅲ", "Ⅱ"]}, {"x": "Ⅰ", "y": "Ⅱ"}, {"x": ["a"], "y": ["b", "b"]}), {"a": "x", "b": "y"},
        )

    def test_a_folder_with_the_scores_of_another_movement_is_not_it(self):
        self.assertEqual(self.told({"a": ["Ⅱ"]}, {"x": "Ⅱ"}, {"x": ["b"]}), {})

    def test_an_empty_folder_may_be_somebody_elses(self):
        self.assertEqual(self.told({"a": ["Ⅰ"]}, {"x": "Ⅰ"}, {}), {})
        self.assertEqual(self.told({"a": ["Ⅰ"]}, {"x": "Ⅰ"}, {"x": [None]}), {})

    def test_renamed_by_another_computer(self):
        """這台還不知道別台改了編號：名稱沒有取過，裡面就是這個樂章的譜"""
        moved = {"x": "Ⅱ", "y": "Ⅲ"}
        self.assertEqual(self.told({"a": ["Ⅰ"], "b": ["Ⅱ"]}, moved, {"x": ["a"], "y": ["b", "b"]}), {"a": "x", "b": "y"})
        for name, folders, scores in (
            ("還有別的東西", {"x": "Ⅱ"}, {"x": ["a", None]}), ("還有別的樂章的", {"x": "Ⅱ"}, {"x": ["a", "b"]}),
            ("分在兩個", {"x": "Ⅱ", "y": "Ⅲ"}, {"x": ["a"], "y": ["a"]}), ("人搬走的", {"x": "我放的"}, {"x": ["a"]}),
            ("人取的編號", {"x": "2 樓的譜"}, {"x": ["a"]}),
        ):
            with self.subTest(name=name):
                self.assertEqual(self.told({"a": ["Ⅰ"]}, folders, scores), {})

    def test_the_same_name_twice_become_one(self):
        """譜多的算數，另一個記著要搬過來"""
        self.assertEqual(self.told({"a": ["Ⅰ"]}, {"x": "Ⅰ", "y": "Ⅰ"}, {"x": ["a"], "y": ["a", "a"]}), {"a": "y?x"})

    def test_a_movement_that_is_gone_left_the_scores_of_the_whole_piece(self):
        """改回整首、還沒搬好：裡面的譜都算整首的了"""
        self.assertEqual(self.told({"a": ["Ⅰ"]}, {"x": "Ⅰ"}, {"x": ["", ""]}), {"a": "x"})
        self.assertEqual(self.told({"a": ["Ⅰ"]}, {"x": "Ⅰ"}, {"x": ["", None]}), {})
        self.assertEqual(self.told({"a": ["Ⅰ"]}, {"x": "Ⅰ", "y": "Ⅰ"}, {"x": [""], "y": [""]}), {})

    def test_a_folder_whose_scores_were_all_dropped(self):
        """這台電腦記得刪掉過的還認得，不記得的跟空的一樣"""
        for name, inside, expected in (
            ("知道是哪個樂章的", ["a 丟掉"], {"a": "x"}), ("聲部也刪掉了", [f"{DROPPED} 丟掉"], {"a": "x"}), ("不記得", [" 丟掉"], {}),
            ("別的樂章的", ["b 丟掉"], {}), ("還有人放的", [f"{DROPPED} 丟掉", None], {}),
        ):
            with self.subTest(name=name):
                self.assertEqual(self.told({"a": ["Ⅰ"]}, {"x": "Ⅰ"}, {"x": inside}), expected)

    def test_what_is_known_already_is_left_out(self):
        self.assertEqual(self.told({"a": ["Ⅰ"]}, {"x": "Ⅰ"}, {"x": ["a"]}, known=("x",)), {})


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

    def test_a_folder_that_was_going_to_be_made_is_not_forgotten(self):
        """要好了 ID、可能已經建好：樂章不在了，或已經有別的資料夾時記著，之後丟掉、搬過來"""
        for name, cells, movements, expected in (
            ("還沒有的照樣建", "", ("m1",), ""), ("樂章不在了", "", (), cell(m1="new")), ("別台建了", cell(m1="A"), ("m1",), cell(m1="A?new")),
            ("已經有兩個", cell(m1="A?B"), ("m1",), cell(m1="A?B,new")), ("就是這一個", cell(m1="new"), ("m1",), cell(m1="new")),
        ):
            with self.subTest(name=name):
                state = with_left_over(replace(self.state(cells, movements), folders={movement_key("e1", "m1"): "new"}))
                self.assertEqual((self.cell_of(state), len(state.folders)), (expected, 1 if name == "還沒有的照樣建" else 0))

    def test_what_was_told_apart_does_not_replace_what_is_known(self):
        found = {"m1": MovementFolder("A", True, ("B",))}
        for cells, expected in (("", "A?B"), (cell(m1="C"), "C"), (cell(m1="?"), "A?B"), (cell(m1="?D"), "A?B,D")):
            with self.subTest(cells=cells):
                self.assertEqual(self.cell_of(with_told_apart(self.state(cells), "e1", found)), cell(m1=expected))

    def test_the_other_folder_stays_known_when_the_first_one_is_lost(self):
        edition = self.state(cell(m1="A?B", m2="C")).rows[SHEET_EDITIONS]["e1"]
        self.assertEqual(without_drive_folder(edition, "A")[COLUMN], cell(m1="?B", m2="C"))
        self.assertEqual(without_drive_folder(edition, "C")[COLUMN], cell(m1="A?B"))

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
