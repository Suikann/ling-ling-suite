# -*- coding: utf-8 -*-
"""
依筆畫排曲名：筆畫數照台灣的寫法（《教育部重編國語辭典》查得到的），每個平台一樣
"""
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.strokes import stroke_key


class TestStrokeKey(unittest.TestCase):
    """由筆畫少的排到多的"""

    def assert_order(self, *titles: str):
        """不管原本怎麼排，都排成這個順序"""
        shuffled = list(titles)
        random.Random(1).shuffle(shuffled)
        self.assertEqual(sorted(shuffled, key=stroke_key), list(titles))

    def test_titles_go_from_few_strokes_to_many(self):
        """十 2、月 4、四 5、花 8、春 9、望 11、漁 14、臺 14（部首在後）、蘭 21"""
        self.assert_order("十面埋伏", "月兒高", "四季", "花好月圓", "春天", "望春風", "漁舟唱晚", "臺灣追想曲", "蘭花花")

    def test_strokes_are_counted_the_way_they_are_written_in_taiwan(self):
        """草字頭 4 畫、阝 3 畫：花 8、啊 11；依大陸的寫法花 7、啊 10，會排在足 7、海 10 前面"""
        self.assert_order("足", "花")
        self.assert_order("海", "啊")

    def test_the_same_first_character_is_ordered_by_the_next(self):
        self.assert_order("春天", "春江花月夜", "春華秋實")

    def test_characters_the_old_codes_left_out_have_a_place_too(self):
        """喆 12、堃 11，Big5 都沒有"""
        self.assert_order("春", "堃", "望", "喆", "蘭")

    def test_punctuation_does_not_count(self):
        self.assert_order("幻想曲《秦・兵馬俑》", "月兒高", "《四季》", "春天")
        self.assertEqual(stroke_key("《春天》 組曲"), stroke_key("春天組曲"))

    def test_letters_and_numbers_come_before_characters(self):
        self.assert_order("1812 Overture", "carmen", "Finlandia", "一枝花")

    def test_a_character_nobody_counted_goes_last(self):
        self.assert_order("蘭花花", "\U0002a6d6")


if __name__ == "__main__":
    unittest.main()
