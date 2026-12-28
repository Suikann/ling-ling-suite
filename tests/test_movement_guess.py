# -*- coding: utf-8 -*-
"""
從資料夾名稱認出樂章的測試：第幾樂章、幾月、春夏秋冬、宮商角徵羽，與哪些只是剛好長得像
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.movement_guess import MovementName, matching_movements, movement_from, movement_order, names_a_part, suite_of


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
            ("第十三樂章", "13", "", 13), ("第二十一樂章 尾聲", "21", "尾聲", 21), ("XIV. 終曲", "14", "終曲", 14), ("第 XVIII 樂章", "18", "", 18),
            ("樂章一", "Ⅰ", "", 1), ("樂章十二 尾聲", "Ⅻ", "尾聲", 12), ("第一\u4e50章 春", "Ⅰ", "春", 1), ("\u4e50章二", "Ⅱ", "", 2),
            ("\u5bab", "Ⅰ", "\u5bab", 1), ("征", "Ⅳ", "征", 4), ("(一)春", "Ⅰ", "春", 1), ("（二）夏之夜", "Ⅱ", "夏之夜", 2),
            ("(四)水鄉綠野", "Ⅳ", "水鄉綠野", 4), ("1.春", "Ⅰ", "春", 1), ("01 第一樂章 春", "Ⅰ", "春", 1), ("3 春", "Ⅲ", "春", 3),
            ("四季 第一樂章", "Ⅰ", "四季", 1), ("四季第二樂章", "Ⅱ", "四季", 2), ("《四季》第三樂章 秋", "Ⅲ", "四季 秋", 3),
            ("四季（第一樂章）", "Ⅰ", "四季", 1), ("貝多芬第五交響曲第二樂章", "Ⅱ", "貝多芬第五交響曲", 2), ("（第一樂章）", "Ⅰ", "", 1), ("（四）", "Ⅳ", "", 4),
            ("四季（一）", "", "四季（一）", None), ("四季 一", "", "四季 一", None), ("Removement 2", "", "Removement 2", None),
        ):
            with self.subTest(words):
                self.assertEqual(movement_from(words), MovementName(number, name, place))

    def test_written_out_and_read_back(self):
        """畫面上寫的那一格再讀進來，是同一個樂章"""
        for words in ("第三樂章 秋之歌", "水鄉綠野", "第二樂章", "春之晨", "三月"):
            movement = movement_from(words)
            again = movement_from(movement.text)
            self.assertEqual((again.number, again.name, again.place), (movement.number, movement.name, movement.place), words)


class TestSuites(unittest.TestCase):
    """一起放的幾個資料夾"""

    def test_a_suite(self):
        """看得出是同一套"""
        for names in (
            ("春", "夏", "秋", "冬"), ("春之晨", "夏之夜——太平山下不夜城", "秋之歌", "冬之雪"), ("夏", "冬"), ("宮", "商", "角", "徵", "羽"),
            ("第一樂章", "第二樂章"), ("第二樂章",), ("I. 杜鵑花開", "II. 水鄉綠野"), ("Ⅳ 水鄉綠野",), ("正月", "二月", "臘月"),
            ("序曲", "春", "夏", "秋", "冬", "尾聲"), ("1.春", "2.夏", "3.秋", "4.冬"), ("(一)春", "(二)夏"), ("樂章一", "樂章二"),
            ("第一\u4e50章", "第二\u4e50章"), ("\u5bab", "商", "角", "征", "羽"), ("Movement 1", "Movement 2"), ("第十二樂章", "第十三樂章"),
        ):
            with self.subTest(names):
                found = suite_of(names, "四季")
                self.assertEqual((found.title, found.movements), ("四季", tuple(map(movement_from, names))))

    def test_the_title_in_front_is_taken_off(self):
        """每個資料夾都連著曲名：去掉再認，先後才對；中間沒有斷開、加了書名號或括號的也是"""
        for names, above, places in (
            (("四季-春", "四季-夏", "四季-冬"), "下載", [1, 2, 4]), (("四季-春", "四季-夏"), "四季", [1, 2]),
            (("四季 第一樂章", "四季 第二樂章"), "下載", [1, 2]), (("四季 第三樂章",), "下載", [3]), (("四季第三樂章",), "下載", [3]),
            (("四季_正月", "四季_二月"), "四季", [1, 2]), (("四季 I", "四季 II"), "四季", [1, 2]),
            (("四季第二樂章", "四季第三樂章", "四季第一樂章"), "四季", [2, 3, 1]), (("四季第一樂章", "四季第二樂章"), "下載", [1, 2]),
            (("《四季》第一樂章", "《四季》第二樂章"), "四季", [1, 2]), (("《四季》第一樂章", "《四季》第二樂章"), "下載", [1, 2]),
            (("四季(第一樂章)", "四季(第二樂章)"), "四季", [1, 2]), (("四季（第一樂章）", "四季（第二樂章）"), "下載", [1, 2]),
            (("四季（一）", "四季（三）", "四季（二）"), "四季", [1, 3, 2]), (("四季（一）", "四季（二）"), "下載", [1, 2]),
            (("《四季》（一）", "《四季》（二）"), "下載", [1, 2]), (("四季 一", "四季 二", "四季 三"), "四季", [1, 2, 3]),
            (("四季 一", "四季 二"), "下載", [1, 2]), (("四季一", "四季二"), "四季", [1, 2]), (("四季春", "四季夏"), "四季", [1, 2]),
            (("01 四季 第一樂章", "02 四季 第二樂章"), "下載", [1, 2]),
        ):
            with self.subTest(names, above=above):
                found = suite_of(names, above)
                self.assertIsNotNone(found)
                self.assertEqual((found.title, [movement.place for movement in found.movements]), ("四季", places))
                self.assertTrue(all("四季" not in movement.text for movement in found.movements), found)
        self.assertEqual([each.text for each in suite_of(("四季-春之晨（一）", "四季-夏"), "").movements], ["Ⅰ 春之晨（一）", "Ⅱ 夏"], "留下原本的寫法")

    def test_separate_pieces(self):
        """各自一首"""
        for names in (
            ("春江花月夜", "秋湖月夜"), ("春", "望春風"), ("春",), ("三月",), ("01 望春風", "02 花好月圓"), ("望春風", "月兒高"),
            ("第一樂章", "第一樂章 舊的"), ("序曲",), (), ("I Got Rhythm",), ("V. Monti Csardas",), ("I Got Rhythm", "V. Monti Csardas"),
            ("2 春", "1 夏"), ("總譜 春江", "總譜 秋湖"), ("望春風 1", "望春風 2"), ("望春風", "望春風 (2)"), ("望春風（一）", "月兒高（二）"),
            ("音樂會 二", "音樂會 三"), ("一", "二"), ("音樂會春江", "音樂會秋湖"),
        ):
            with self.subTest(names):
                self.assertIsNone(suite_of(names, "音樂會"))


class TestOrderAndMatching(unittest.TestCase):
    """先後，與譜庫裡是哪一個"""

    def test_only_a_part(self):
        """只說是第幾部分的，不是曲名"""
        for name in ("第一幕", "第2段", "第一部", "第三部分", "上集", "下", "（上）", "上半場", "後半", "01 第一幕", "第一幕 遊湖", "前奏", "尾聲", "Part 2", "Act I",
                     "\u4e0b\u534a\u573a", "\u5c3e\u58f0"):
            with self.subTest(name):
                self.assertTrue(names_a_part(name))
        for name in ("望春風", "上海灘", "下山虎", "第一樂章", "第九交響曲", "中花六板", "上樓", "Party 2", "前奏曲", "音樂會序曲", "甲團", "上集賢賓", ""):
            with self.subTest(name):
                self.assertFalse(names_a_part(name))
        movements = [movement_from(name) for name in ("尾聲", "下", "晨", "中", "上", "第一樂章")]
        self.assertEqual([movements[place].text for place in movement_order(movements)], ["Ⅰ", "上", "中", "下", "晨", "尾聲"])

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
