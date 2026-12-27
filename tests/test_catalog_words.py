# -*- coding: utf-8 -*-
"""
譜庫的一列、一格寫成人看得懂的：每一欄都叫得出名稱，值不寫代碼與編號；時間寫今天、昨天
"""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import (
    CLUB_SETTING_FILE_NAMES, CORE_SHEETS, FILLED_COLUMNS, SHEET_CLUB_SETTINGS, SHEET_COMPOSERS, SHEET_CONCERTS, SHEET_DURATIONS,
    SHEET_EDITIONS, SHEET_HEADERS, SHEET_LOANS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PERFORMANCES, SHEET_PIECES,
)
from core.catalog_elsewhere import Clash
from core.catalog_words import UNITS, CatalogWords, field_words, is_known_field, orders_apart
from core.constants import LOCALE_ZH_TW
from core.day_and_time import day_and_time, written_day
from core.locale import Phrase, get_keys, get_locale, set_locale

# 人看不懂、也不是人打的：編號與平台用的，列出來時寫「其他資料」
INTERNAL = {
    "id", "piece_id", "source_folder_id", "huaxia_piece_id", "huaxia_parts", "published", "huaxia_folder_id", "huaxia_event_ids",
    "performance_id", "鍵", "is_score", "is_combined", "orchestra_type", "edition_id", "movement_id",
}


class TestWords(unittest.TestCase):
    """欄與值"""

    def setUp(self):
        self.addCleanup(set_locale, get_locale())
        set_locale("zh_TW")
        rows = {sheet: {} for sheet in CORE_SHEETS}

        def add(sheet: str, row_id: str, **values: str) -> dict:
            """放一列"""
            rows[sheet][row_id] = {**dict.fromkeys(SHEET_HEADERS[sheet], ""), "id": row_id, **values}
            return rows[sheet][row_id]
        self.piece = add(SHEET_PIECES, "p1", title="四季", composer_id="c1", active_edition_id="e1")
        add(SHEET_COMPOSERS, "c1", name="盧亮輝")
        self.edition = add(SHEET_EDITIONS, "e1", piece_id="p1", publisher="社團製譜", not_for_loan="TRUE")
        add(SHEET_MOVEMENTS, "m1", piece_id="p1", movement_number="2", name="夏")
        self.part = add(
            SHEET_PARTS, "t1", edition_id="e1", movement_id="m1", instrument_name="梆笛", headcount_min="2", headcount_max="4", md5="x",
        )
        self.score = add(SHEET_PARTS, "t2", edition_id="e1", is_score="TRUE")
        self.duration = add(SHEET_DURATIONS, "d1", piece_id="p1", movement_id="m1", seconds="510")
        add(SHEET_CONCERTS, "k1", date="2026-12-11")
        self.performance = add(SHEET_PERFORMANCES, "f1", piece_id="p1", concert_id="k1", status="performed")
        self.loan = add(SHEET_LOANS, "l1", edition_id="e1", borrower="臺大國樂團")
        self.rows = rows
        self.words = CatalogWords(rows, LOCALE_ZH_TW)

    def written(self, words) -> str:
        """寫出來的字"""
        return words.text if isinstance(words, Phrase) else words

    def test_every_column_people_change_has_a_name_in_every_language(self):
        for sheet in CORE_SHEETS:
            for key in SHEET_HEADERS[sheet]:
                self.assertTrue(
                    is_known_field(sheet, key) or key in INTERNAL or key in FILLED_COLUMNS[sheet], f"{sheet} 的 {key} 沒有登記叫什麼",
                )
                for locale in ("zh_TW", "en"):
                    self.assertIn(field_words(sheet, key).key, get_keys(locale))

    def test_every_kind_of_row_can_be_said_to_be_added_deleted_or_gone(self):
        for unit in {*UNITS.values(), "rows"}:
            keys = [f"elsewhere.wiped.{unit}", *(f"elsewhere.{how}.{unit}{end}" for how in ("added", "deleted") for end in ("", ".unnamed"))]
            for locale in ("zh_TW", "en"):
                self.assertLessEqual({key for key in keys if unit != "pieces" or "wiped" in key}, get_keys(locale))

    def test_every_sentence_put_together_from_parts_is_there(self):
        """以 f-string 組出的鍵，tests/test_locale.py 掃不到"""
        keys = {
            *(f"elsewhere.notice.{clash.value}" for clash in Clash),
            *(f"elsewhere.count.{unit}" for unit in ("editions", "movements", "voices", "scores", "performances")),
            *(f"elsewhere.{key}{end}" for key in ("remove.piece", "remove.edition", "whole.goes", "whole.goes_there", "whole.comes")
              for end in ("", ".with")),
            *(f"elsewhere.renamed.{unit}" for unit in ("voices", "movements", "editions")),
            *(f"elsewhere.{kind}{end}" for kind in ("piece_added", "piece_deleted") for end in ("", ".many")),
            *(f"elsewhere.said.back.{how}" for how in ("cell", "owned", "name", "added", "deleted", "piece_added", "piece_deleted")),
            *(f"elsewhere.said.back.many.{how}" for how in ("cell", "added", "deleted", "piece_added", "piece_deleted")),
        }
        for locale in ("zh_TW", "en"):
            self.assertLessEqual(keys, get_keys(locale))

    def test_values_are_written_for_people(self):
        for sheet, row, keys, expected in (
            (SHEET_PIECES, self.piece, ("composer_id",), "盧亮輝"), (SHEET_PIECES, self.piece, ("active_edition_id",), "唯一的版本"),
            (SHEET_PIECES, self.piece, ("genre",), "空白"), (SHEET_EDITIONS, self.edition, ("not_for_loan",), "是"),
            (SHEET_PARTS, self.part, ("headcount_min", "headcount_max", "headcount_open_ended"), "2-4"),
            (SHEET_PARTS, self.part, ("md5",), "有譜"), (SHEET_PARTS, self.score, ("md5",), "沒有譜"),
            (SHEET_PARTS, self.part, ("movement_id",), "Ⅱ 夏"), (SHEET_DURATIONS, self.duration, ("seconds",), "8:30"),
            (SHEET_PERFORMANCES, self.performance, ("status",), "已演出"), (SHEET_PERFORMANCES, self.performance, ("concert_id",), "2026/12/11"),
        ):
            with self.subTest(sheet=sheet, keys=keys):
                self.assertEqual(self.written(self.words.value(sheet, row, keys)), expected)

    def test_a_setting_says_which_one_it_is(self):
        row = {"鍵": CLUB_SETTING_FILE_NAMES, "值": "{序號}-{聲部}"}
        self.assertEqual(self.written(self.words.name(SHEET_CLUB_SETTINGS, row)), "檔名格式")
        self.assertEqual(self.written(self.words.value(SHEET_CLUB_SETTINGS, row, ("值",))), "{序號}-{聲部}")

    def test_a_row_says_which_one_it_is(self):
        for sheet, row, expected in (
            (SHEET_PARTS, self.part, "Ⅱ 夏 梆笛"), (SHEET_PARTS, self.score, "總譜"),
            (SHEET_PARTS, {**self.score, "is_score": "", "is_combined": "TRUE"}, "合併譜"), (SHEET_EDITIONS, self.edition, ""),
            (SHEET_DURATIONS, self.duration, "Ⅱ 夏"), (SHEET_PERFORMANCES, self.performance, "2026/12/11"),
            (SHEET_LOANS, self.loan, "臺大國樂團"),
        ):
            with self.subTest(sheet=sheet):
                self.assertEqual(self.written(self.words.name(sheet, row)), expected)
                self.assertEqual(self.words.title(self.words.piece_of(sheet, row)), "四季")

    def test_the_edition_is_said_when_there_are_two(self):
        self.rows[SHEET_EDITIONS]["e2"] = {**self.edition, "id": "e2", "edition_label": "校訂版"}
        words = CatalogWords(self.rows, LOCALE_ZH_TW)
        self.assertEqual(self.written(words.name(SHEET_PARTS, {**self.part, "edition_id": "e2"})), "校訂版 Ⅱ 夏 梆笛")


class TestDayAndTime(unittest.TestCase):
    """什麼時候"""

    def test_near_days_are_said_in_words_and_the_time_zone_is_this_computers(self):
        self.addCleanup(set_locale, get_locale())
        set_locale("zh_TW")
        now = datetime(2026, 1, 1, 0, 30, tzinfo=timezone(timedelta(hours=8)))
        for at, expected in (
            ("2025-12-31T16:05:00+00:00", "今天 00:05"), ("2025-12-31T14:02:00+08:00", "昨天 14:02"),
            ("2025-12-25T09:00:00+08:00", "2025/12/25 09:00"),
        ):
            self.assertEqual(day_and_time(at, now).text, expected)
        self.assertIsNone(day_and_time("", now))

    def test_a_day_is_always_written_the_same_way(self):
        for typed, expected in (("2026-06-01", "2026/6/1"), ("2026/06/01", "2026/6/1"), ("2026/12/11", "2026/12/11"), ("六月初", "六月初"), ("", "")):
            self.assertEqual(written_day(typed), expected)


class TestOrdersApart(unittest.TestCase):
    """兩個先後差在哪裡"""

    def test_what_is_the_same_on_both_sides_is_left_out(self):
        self.addCleanup(set_locale, get_locale())
        set_locale("zh_TW")
        for first, second, expected in (
            ("甲乙丙丁戊己", "乙甲丙丁戊己", ("甲、乙、丙、…", "乙、甲、丙、…")),
            ("甲乙丙丁戊己", "乙丙丁戊己甲", ("甲、乙、…", "…、己、甲")),
            ("甲乙丙丁戊己庚", "甲乙丙丁戊庚己", ("…、戊、己、庚", "…、戊、庚、己")),
            ("甲乙丙", "丙甲乙", ("甲、乙、丙", "丙、甲、乙")),
        ):
            with self.subTest(first=first, second=second):
                sides = orders_apart(*([(name, name) for name in side] for side in (first, second)))
                self.assertEqual(tuple(side.text for side in sides), expected)


if __name__ == "__main__":
    unittest.main()
