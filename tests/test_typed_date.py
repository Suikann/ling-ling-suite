# -*- coding: utf-8 -*-
"""
人打的日期（core/typed_date.py）
"""
import os
import sys
import unittest
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.typed_date import day_of, slashed, typed_date

TODAY = date(2026, 12, 27)


def typing(text: str) -> str:
    """一個字一個字打進欄位，每打一個就補一次斜線"""
    field = ""
    for letter in text:
        field = slashed(field + letter)
    return field


class TestTypedDate(unittest.TestCase):
    """打進演出日期欄的字"""

    def test_every_way_of_writing_it_is_the_same_day(self):
        for words in (
            "20270729", "2027/7/29", "2027-07-29", "2027.7.29", "2027 7 29", "2027年7月29日", "116/7/29", "116/07/29", "1160729",
            "民國116年7月29日", "116年7月29日", "116 7 29", "７/２９", "7/29", "07/29", "0729", "7月29日", "7-29", " 7/29 ",
        ):
            with self.subTest(words=words):
                self.assertEqual(typed_date(words, TODAY), date(2027, 7, 29))

    def test_without_a_year_it_is_the_next_time_that_day_comes(self):
        self.assertEqual(typed_date("12/27", TODAY), date(2026, 12, 27))
        self.assertEqual(typed_date("12/28", TODAY), date(2026, 12, 28))
        self.assertEqual(typed_date("12/26", TODAY), date(2027, 12, 26))
        self.assertEqual(typed_date("2/29", TODAY), date(2028, 2, 29))

    def test_a_past_day_needs_its_year(self):
        self.assertEqual(typed_date("2026/7/29", TODAY), date(2026, 7, 29))
        self.assertEqual(typed_date("115/7/29", TODAY), date(2026, 7, 29))

    def test_without_a_year_what_was_lent_is_the_last_time_that_day_came(self):
        today = date(2026, 12, 28)
        for typed, day in (("9/3", date(2026, 9, 3)), ("12/29", date(2025, 12, 29)), ("1228", today), ("2/29", date(2024, 2, 29))):
            with self.subTest(typed=typed):
                self.assertEqual(typed_date(typed, today, looks_back=True), day)

    def test_what_is_not_a_day_is_not_guessed(self):
        for words in ("六月初", "2027/13/1", "2027/2/29", "13/40", "2/30", "7", "27/7/29", "2027/7", "七月二十九", "0", "116729"):
            with self.subTest(words=words), self.assertRaises(ValueError):
                typed_date(words, TODAY)

    def test_an_empty_field_has_no_day(self):
        self.assertIsNone(typed_date("  ", TODAY))


class TestSlashes(unittest.TestCase):
    """打字途中自己補上斜線"""

    def test_digits_alone_are_enough(self):
        self.assertEqual(typing("20270729"), "2027/07/29")
        self.assertEqual(typing("2027 7 29"), "2027/07/29")

    def test_the_slash_it_added_gives_way_to_the_word_for_year(self):
        for words in ("2027年7月29日", "116年7月29日", "民國116年7月29日"):
            with self.subTest(words=words):
                self.assertEqual(typing(words), words)
                self.assertEqual(typed_date(typing(words), TODAY), date(2027, 7, 29))
        self.assertEqual(typing("2027729"), "2027/07/29")
        self.assertEqual(typing("0729"), "07/29")
        self.assertEqual(typing("1160729"), "116/07/29")
        self.assertEqual(typing("1121229"), "112/12/29")

    def test_what_has_slashes_stays(self):
        for words in ("2027/7/29", "2027/07/29"):
            self.assertEqual(typing(words), "2027/07/29")
        self.assertEqual(typing("116/7/29"), "116/07/29")
        self.assertEqual(typing("7/29"), "7/29")
        self.assertEqual(typing("2027/12/5"), "2027/12/5")

    def test_other_words_are_left_alone(self):
        for words in ("六月初", "7月29日", "民國116年"):
            self.assertEqual(typing(words), words)

    def test_every_typed_result_reads_as_the_same_day(self):
        for words in ("20270729", "2027729", "116/7/29", "1160729", "7/29", "0729"):
            with self.subTest(words=words):
                self.assertEqual(typed_date(typing(words), TODAY), date(2027, 7, 29))


class TestDayOf(unittest.TestCase):
    """譜庫裡存著的日期"""

    def test_only_a_real_day_counts(self):
        self.assertEqual(day_of("2027-07-29"), date(2027, 7, 29))
        self.assertEqual(day_of("2027/7/29"), date(2027, 7, 29))
        self.assertIsNone(day_of("六月初"))
        self.assertIsNone(day_of(""))


if __name__ == "__main__":
    unittest.main()
