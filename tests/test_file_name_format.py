# -*- coding: utf-8 -*-
"""
檔名格式：一份譜叫什麼（core/file_name_format.py）
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.constants import LOCALE_EN, LOCALE_ZH_TW
from core.file_name_format import DEFAULT_FORMAT, FileNaming, FormatProblem, format_in, format_problem, name_file

_GREEN = FileNaming(number="01", title="水鄉綠野", movement="Ⅳ", voice="梆笛 曲笛", composer="顧冠仁")


class TestNameFile(unittest.TestCase):
    """「01-水鄉綠野-梆笛 曲笛.pdf」"""

    def test_the_default_is_number_title_voice(self):
        self.assertEqual(DEFAULT_FORMAT, "{序號}-{曲名}-{聲部}")
        self.assertEqual(name_file(DEFAULT_FORMAT, _GREEN), "01-水鄉綠野-梆笛 曲笛.pdf")

    def test_every_part_can_be_used_in_either_language(self):
        self.assertEqual(name_file("{作曲家}_{樂章} {曲名}_{聲部}", _GREEN), "顧冠仁_Ⅳ 水鄉綠野_梆笛 曲笛.pdf")
        self.assertEqual(name_file("{Number} {Title} {Movement} {Voice} {Composer}", _GREEN), "01 水鄉綠野 Ⅳ 梆笛 曲笛 顧冠仁.pdf")

    def test_what_is_empty_goes_with_its_separator(self):
        whole = FileNaming(number="02", title="望春風", voice="曲笛")
        self.assertEqual(name_file("{序號}-{作曲家}-{樂章}-{曲名}-{聲部}", whole), "02-望春風-曲笛.pdf")

    def test_what_a_file_cannot_be_called_is_replaced(self):
        self.assertEqual(name_file(DEFAULT_FORMAT, FileNaming(number="01", title="a/b", voice="c:d")), "01-a_b-c_d.pdf")

    def test_what_has_no_number_is_told_apart_by_its_voice(self):
        """還沒切的合併譜沒有序號：格式裡只有序號時一樣要有名稱，兩份不同名"""
        first, second = (FileNaming(title="春天", voice=f"合併譜 {number}", composer="顧冠仁") for number in (1, 2))
        for template in ("{序號}", "{序號}-{曲名}", "[{Number}] {Title}", "{作曲家}-{序號}", "{聲部}", DEFAULT_FORMAT, "{序號}.pdf"):
            with self.subTest(template=template):
                names = [name_file(template, each) for each in (first, second)]
                self.assertEqual(["合併譜 1" in names[0], "合併譜 2" in names[1]], [True, True])
        self.assertEqual(name_file("{序號}-{曲名}", first), "合併譜 1-春天.pdf")
        self.assertEqual(name_file(DEFAULT_FORMAT, first), "春天-合併譜 1.pdf")

    def test_a_typed_extension_is_not_doubled(self):
        self.assertEqual(name_file("{序號}-{聲部}.pdf", _GREEN), "01-梆笛 曲笛.pdf")


class TestFormatProblem(unittest.TestCase):
    """用不了的格式"""

    def test_a_usable_format(self):
        for template in (DEFAULT_FORMAT, "{聲部}", "{序號}", "{Part} - {Title}"):
            with self.subTest(template=template):
                self.assertIsNone(format_problem(template))

    def test_files_of_one_piece_must_not_share_a_name(self):
        for template in ("", "  ", "{曲名}", "譜"):
            with self.subTest(template=template):
                self.assertEqual(format_problem(template), FormatProblem.SAME_NAMES)

    def test_a_part_that_does_not_exist(self):
        self.assertEqual(format_problem("{序號}-{調性}-{聲部}"), FormatProblem.UNKNOWN_PART)


class TestFormatIn(unittest.TestCase):
    """換成另一個語言的寫法"""

    def test_the_parts_are_written_in_the_language(self):
        self.assertEqual(format_in(DEFAULT_FORMAT, LOCALE_EN), "{Number}-{Title}-{Voice}")
        self.assertEqual(format_in("{Number}-{Movement} {Composer}-{聲部}", LOCALE_ZH_TW), "{序號}-{樂章} {作曲家}-{聲部}")
        for older in ("{Number}-{Part}", "{Number}-{Instrument}"):  # 以前的寫法，換成現在的
            self.assertEqual(format_in(older, LOCALE_EN), "{Number}-{Voice}")

    def test_what_is_not_a_part_stays(self):
        self.assertEqual(format_in("{調性} 譜", LOCALE_EN), "{調性} 譜")


if __name__ == "__main__":
    unittest.main()
