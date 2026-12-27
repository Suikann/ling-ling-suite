# -*- coding: utf-8 -*-
"""
曲目單（core/program.py）：連著演的樂章合成一項、節目單的寫法、換先後
"""
import os
import sys
import unittest
from dataclasses import replace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.program import Played, item_text, items_of, moved_order, program_text


def spring(number: str, name: str = "", edition: str = "e1") -> Played:
    """《春天》組曲的一個樂章"""
    return Played("spring", edition, f"m{number or name}", "春天", "組曲", "顧冠仁", number, name)


def whole(title: str, composer: str = "") -> Played:
    """整首的一首"""
    return Played(title, "e", "", title, "", composer)


class TestItems(unittest.TestCase):
    """一項一項"""

    def test_movements_played_in_a_row_are_one_item(self):
        program = [whole("神遊浯州醉金城"), spring("Ⅰ"), spring("Ⅲ"), spring("Ⅳ"), whole("望春風")]
        self.assertEqual([len(item) for item in items_of(program)], [1, 3, 1])

    def test_apart_they_are_items_of_their_own(self):
        program = [spring("Ⅰ"), whole("望春風"), spring("Ⅲ"), spring("Ⅳ")]
        self.assertEqual([len(item) for item in items_of(program)], [1, 1, 2])

    def test_another_edition_or_the_same_whole_piece_twice_stays_apart(self):
        self.assertEqual(len(items_of([spring("Ⅰ"), spring("Ⅱ", edition="e2")])), 2)
        self.assertEqual(len(items_of([whole("望春風"), whole("望春風")])), 2)
        self.assertEqual(len(items_of([whole("春天"), spring("Ⅰ")])), 2)

    def test_two_conductors_or_soloists_are_two_items_and_a_blank_goes_with_either(self):
        for column in ("conductor", "soloist"):
            with self.subTest(column=column):
                program = [replace(spring(number), **{column: name}) for number, name in (("Ⅰ", "王"), ("Ⅲ", ""), ("Ⅳ", "李"), ("Ⅴ", ""))]
                self.assertEqual([len(item) for item in items_of(program)], [2, 2])

    def test_a_movement_played_again_right_away_is_an_encore_of_its_own(self):
        program = [spring("Ⅰ"), spring("Ⅳ"), spring("Ⅳ")]
        self.assertEqual([len(item) for item in items_of(program)], [2, 1])

    def test_pieces_no_longer_in_the_library_stay_apart(self):
        gone = Played("", "", "", "")
        self.assertEqual(len(items_of([gone, gone])), 2)


class TestWriting(unittest.TestCase):
    """節目單的寫法"""

    def test_an_item_is_written_like_a_printed_program(self):
        self.assertEqual(item_text([spring("Ⅰ"), spring("Ⅲ"), spring("Ⅳ", "水鄉綠野")]), "《春天》組曲 Ⅰ、Ⅲ、Ⅳ")
        self.assertEqual(item_text([whole("望春風")]), "《望春風》")

    def test_a_movement_without_a_number_is_written_by_its_name(self):
        self.assertEqual(item_text([spring("Ⅰ"), spring("", "尾聲")]), "《春天》組曲 Ⅰ、尾聲")
        self.assertEqual(item_text([spring("", "")]), "《春天》組曲")

    def test_a_title_that_has_its_own_marks_keeps_them(self):
        self.assertEqual(item_text([whole("《四季》選曲")]), "《四季》選曲")

    def test_the_copied_program_has_one_line_an_item(self):
        program = [spring("Ⅰ"), spring("Ⅲ"), spring("Ⅳ"), whole("望春風", "鄧雨賢"), whole("泰芙努特")]
        self.assertEqual(program_text(items_of(program)), "顧冠仁：《春天》組曲 Ⅰ、Ⅲ、Ⅳ\n鄧雨賢：《望春風》\n《泰芙努特》")


class TestMoving(unittest.TestCase):
    """拖一整項與拖單一樂章"""

    ORDER = ("a", "s1", "s3", "s4", "b")

    def test_an_item_takes_its_movements_along(self):
        self.assertEqual(moved_order(self.ORDER, ("s1", "s3", "s4"), ""), ["s1", "s3", "s4", "a", "b"])
        self.assertEqual(moved_order(self.ORDER, ("s1", "s3", "s4"), "b"), ["a", "b", "s1", "s3", "s4"])

    def test_one_movement_goes_alone(self):
        self.assertEqual(moved_order(self.ORDER, ("s3",), ""), ["s3", "a", "s1", "s4", "b"])
        self.assertEqual(moved_order(self.ORDER, ("s4",), "a"), ["a", "s4", "s1", "s3", "b"])

    def test_dropped_on_itself_or_nowhere_it_stays(self):
        self.assertEqual(moved_order(self.ORDER, ("s1", "s3", "s4"), "s3"), list(self.ORDER))
        self.assertEqual(moved_order(self.ORDER, ("s3",), "gone"), list(self.ORDER))
        self.assertEqual(moved_order(self.ORDER, ("gone",), "a"), list(self.ORDER))


if __name__ == "__main__":
    unittest.main()
