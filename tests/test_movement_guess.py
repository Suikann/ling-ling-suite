# -*- coding: utf-8 -*-
"""
從資料夾名稱認出樂章的測試：第幾樂章、幾月、春夏秋冬、宮商角徵羽，與哪些只是剛好長得像
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.movement_guess import MovementName, are_movements, matching_movements, movement_from, movement_order


class TestMovementFrom(unittest.TestCase):
    """一個名稱"""

    def test_every_way_to_write_it(self):
        """編號、名稱、第幾個"""
        for words, number, name, place in (
            ("第三樂章", "Ⅲ", "", 3), ("第3樂章 秋之歌", "Ⅲ", "秋之歌", 3), ("第十二樂章", "Ⅻ", "", 12), ("第三章", "Ⅲ", "", 3),
            ("III. 採茶對歌", "Ⅲ", "採茶對歌", 3), ("Ⅳ 水鄉綠野", "Ⅳ", "水鄉綠野", 4), ("Ⅳ水鄉綠野", "Ⅳ", "水鄉綠野", 4),
            ("Movement 2", "Ⅱ", "", 2), ("mvt. IV", "Ⅳ", "", 4), ("IV", "Ⅳ", "", 4),
            ("正月", "Ⅰ", "正月", 1), ("三月", "Ⅲ", "三月", 3), ("3月", "Ⅲ", "3月", 3), ("冬月", "Ⅺ", "冬月", 11), ("臘月", "Ⅻ", "臘月", 12),
            ("春", "Ⅰ", "春", 1), ("夏之夜——太平山下不夜城", "Ⅱ", "夏之夜——太平山下不夜城", 2), ("冬之雪", "Ⅳ", "冬之雪", 4),
            ("宮", "Ⅰ", "宮", 1), ("徵調", "Ⅳ", "徵調", 4), ("羽", "Ⅴ", "羽", 5),
            ("4 水鄉綠野", "Ⅳ", "水鄉綠野", 4), ("04-水鄉綠野", "Ⅳ", "水鄉綠野", 4), ("四、水鄉綠野", "Ⅳ", "水鄉綠野", 4), ("2", "Ⅱ", "", 2),
            ("水鄉綠野", "", "水鄉綠野", None), ("一江春水", "", "一江春水", None), ("春江花月夜", "", "春江花月夜", None),
            ("十三月", "", "十三月", None), ("", "", "", None),
        ):
            with self.subTest(words):
                self.assertEqual(movement_from(words), MovementName(number, name, place))

    def test_written_out_and_read_back(self):
        """畫面上寫的那一格再讀進來，是同一個樂章"""
        for words in ("第三樂章 秋之歌", "水鄉綠野", "第二樂章", "春之晨", "三月"):
            movement = movement_from(words)
            again = movement_from(movement.text)
            self.assertEqual((again.number, again.name, again.place), (movement.number, movement.name, movement.place), words)


class TestAreMovements(unittest.TestCase):
    """一起放的幾個資料夾"""

    def test_a_suite(self):
        """看得出是同一套"""
        for names in (
            ("春", "夏", "秋", "冬"), ("春之晨", "夏之夜——太平山下不夜城", "秋之歌", "冬之雪"), ("夏", "冬"), ("宮", "商", "角", "徵", "羽"),
            ("第一樂章", "第二樂章"), ("第二樂章",), ("I. 杜鵑花開", "II. 水鄉綠野"), ("Ⅳ 水鄉綠野",), ("正月", "二月", "臘月"),
            ("序曲", "春", "夏", "秋", "冬", "尾聲"),
        ):
            self.assertTrue(are_movements(names), names)

    def test_separate_pieces(self):
        """各自一首"""
        for names in (
            ("春江花月夜", "秋湖月夜"), ("春", "望春風"), ("春",), ("三月",), ("01 望春風", "02 花好月圓"), ("望春風", "月兒高"),
            ("第一樂章", "第一樂章 舊的"), ("序曲",), (),
        ):
            self.assertFalse(are_movements(names), names)


class TestOrderAndMatching(unittest.TestCase):
    """先後，與譜庫裡是哪一個"""

    def test_order(self):
        """照第幾個排，序曲在前、尾聲在後"""
        names = ["尾聲", "臘月", "十月", "序曲", "二月", "正月", "插曲"]
        order = movement_order([movement_from(name) for name in names])
        self.assertEqual([names[place] for place in order], ["序曲", "正月", "二月", "十月", "臘月", "插曲", "尾聲"])

    def test_which_one_in_the_catalog(self):
        """「春」就是「Ⅰ 春之晨」；名稱說的是別的事時，編號一樣也不是"""
        known = [movement_from(name) for name in ("Ⅰ 春之晨", "Ⅱ 夏之夜", "秋之歌", "Ⅳ")]
        for words, place in (("春", 0), ("第二樂章", 1), ("秋之歌", 2), ("Ⅲ 秋之歌", 2), ("冬之雪", 3), ("Ⅰ 杜鵑花開", None), ("尾聲", None)):
            self.assertEqual(matching_movements([movement_from(words)], known), [place], words)

    def test_one_is_taken_once(self):
        """兩個都像同一個時，後面的那一個算新的"""
        known = [movement_from("Ⅰ 春之晨")]
        self.assertEqual(matching_movements([movement_from("第一樂章"), movement_from("春之晨")], known), [None, 0])


if __name__ == "__main__":
    unittest.main()
