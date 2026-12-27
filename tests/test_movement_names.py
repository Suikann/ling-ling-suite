# -*- coding: utf-8 -*-
"""
樂章寫成什麼（core/movement_names.py）
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.movement_names import in_number_order, movement_numeral, movement_title, movement_words, program_line


class TestMovementNames(unittest.TestCase):
    """「春天 Ⅳ 水鄉綠野」"""

    def test_every_way_of_writing_the_number_becomes_the_same(self):
        for words in ("4", "IV", "iv", "Ⅳ", "四", "第四樂章", " 第 4 樂章 ", "４"):
            with self.subTest(words=words):
                self.assertEqual(movement_numeral(words), "Ⅳ")
        self.assertEqual([movement_numeral(words) for words in ("1", "十", "12", "第十一樂章")], ["Ⅰ", "Ⅹ", "Ⅻ", "Ⅺ"])

    def test_after_the_twelfth_it_is_written_in_digits(self):
        for words in ("13", "１３", "XIII", "十三", "第十三樂章", "13.", "013"):
            with self.subTest(words=words):
                self.assertEqual(movement_numeral(words), "13")
        self.assertEqual([movement_numeral(words) for words in ("二十", "二十一", "XXIV", "04", "4.", "IV.")], ["20", "21", "24", "Ⅳ", "Ⅳ", "Ⅳ"])

    def test_the_order_of_their_numbers(self):
        self.assertEqual(in_number_order(["Ⅲ", "13", "Ⅰ"], str), ["Ⅰ", "Ⅲ", "13"])
        self.assertEqual(in_number_order(["Ⅲ", "", "Ⅰ"], str), ["Ⅲ", "", "Ⅰ"])

    def test_what_is_not_a_number_stays_as_written(self):
        for words in ("", "尾聲", "0", "Mix", "十面埋伏", "VIX", "一二"):
            self.assertEqual(movement_numeral(words), words)

    def test_the_piece_comes_first(self):
        self.assertEqual(movement_title("春天", "Ⅳ", "水鄉綠野"), "春天 Ⅳ 水鄉綠野")
        self.assertEqual(movement_title("春天", "", "水鄉綠野"), "春天 水鄉綠野")
        self.assertEqual(movement_title("春天", "Ⅳ", ""), "春天 Ⅳ")

    def test_what_people_write_in_the_spreadsheet_is_the_same_movement(self):
        for words in ("4 水鄉綠野", "IV\u3000水鄉綠野", "第四樂章 水鄉綠野", "Ⅳ 水鄉綠野"):
            with self.subTest(words=words):
                self.assertEqual(movement_words(words), "Ⅳ 水鄉綠野")
        self.assertEqual((movement_words("尾聲"), movement_words("")), ("尾聲", ""))

    def test_the_program_puts_the_whole_suite_first(self):
        suite = [("Ⅰ", "杜鵑花開"), ("Ⅲ", "採茶對歌"), ("Ⅳ", "水鄉綠野")]
        self.assertEqual(program_line("春天", "組曲", suite), "《春天》組曲 Ⅰ、Ⅲ、Ⅳ")
        self.assertEqual(program_line("春天", "", suite), "《春天》 Ⅰ、Ⅲ、Ⅳ")

    def test_a_movement_without_a_number_is_listed_by_name(self):
        self.assertEqual(program_line("春天", "組曲", [("Ⅰ", "杜鵑花開"), ("", "尾聲")]), "《春天》組曲 Ⅰ、尾聲")

    def test_a_single_movement_is_named_in_full(self):
        self.assertEqual(program_line("春天", "組曲", [("Ⅳ", "水鄉綠野")]), "春天 Ⅳ 水鄉綠野")

    def test_a_piece_without_movements(self):
        self.assertEqual(program_line("望春風", "", []), "《望春風》")
        self.assertEqual(program_line("四季", "套曲", []), "《四季》套曲")

    def test_a_title_that_has_its_own_marks_keeps_them(self):
        self.assertEqual(program_line("幻想曲《秦・兵馬俑》", "", []), "幻想曲《秦・兵馬俑》")


if __name__ == "__main__":
    unittest.main()
