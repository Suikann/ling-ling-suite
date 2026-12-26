# -*- coding: utf-8 -*-
"""
樂章寫成什麼（core/movement_names.py）
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.movement_names import movement_numeral, movement_title


class TestMovementNames(unittest.TestCase):
    """「春天 Ⅳ 水鄉綠野」"""

    def test_every_way_of_writing_the_number_becomes_the_same(self):
        for words in ("4", "IV", "iv", "Ⅳ", "四", "第四樂章", " 第 4 樂章 ", "４"):
            with self.subTest(words=words):
                self.assertEqual(movement_numeral(words), "Ⅳ")
        self.assertEqual([movement_numeral(words) for words in ("1", "十", "12", "第十一樂章")], ["Ⅰ", "Ⅹ", "Ⅻ", "Ⅺ"])

    def test_what_is_not_a_number_stays_as_written(self):
        for words in ("", "尾聲", "13", "0"):
            self.assertEqual(movement_numeral(words), words)

    def test_the_piece_comes_first(self):
        self.assertEqual(movement_title("春天", "Ⅳ", "水鄉綠野"), "春天 Ⅳ 水鄉綠野")
        self.assertEqual(movement_title("春天", "", "水鄉綠野"), "春天 水鄉綠野")
        self.assertEqual(movement_title("春天", "Ⅳ", ""), "春天 Ⅳ")


if __name__ == "__main__":
    unittest.main()
