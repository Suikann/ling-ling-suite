# -*- coding: utf-8 -*-
"""
程式用的工作表的欄對不對（core/catalog_columns.py）：什麼算少了、什麼是舊的譜庫本來就沒有、什麼是人自己加的
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_columns import Room, SheetTroubleKind, lacking_columns, recorded_columns, room_for_columns, with_room
from core.catalog_constants import COLUMNS_BEFORE_LAYOUTS, NUMBERED_SHEETS, SHEET_CONCERTS, SHEET_HEADERS, SHEET_PIECES
from core.catalog_headers import header_locale, header_row
from core.catalog_page_layout import LAYOUTS_PAGE, keys_content
from core.constants import LOCALE_EN, LOCALE_ZH_TW
from tests.fake_google_catalog import FakeGoogle
from tests.released_catalog import add_released_catalog


class TestLacking(unittest.TestCase):
    """少了哪一欄"""

    def lacks(self, header: list, *rows: list, recorded=(), filled=()) -> list:
        """曲目的標題列是 header 時少了哪幾欄；其他工作表都好好的"""
        tables = {sheet: [header_row(sheet, LOCALE_ZH_TW)] for sheet in NUMBERED_SHEETS}
        tables[SHEET_PIECES] = [header, *rows]
        return [each.column for each in lacking_columns(tables, {SHEET_PIECES: recorded}, {SHEET_PIECES: filled}, LOCALE_ZH_TW)]

    def setUp(self):
        self.now = header_row(SHEET_PIECES, LOCALE_ZH_TW)
        self.before = self.now[:COLUMNS_BEFORE_LAYOUTS[SHEET_PIECES]]

    def test_everything_in_its_place_in_either_language_is_fine(self):
        mixed = [zh if index % 2 else en for index, (zh, en) in enumerate(zip(self.now, header_row(SHEET_PIECES, LOCALE_EN)))]
        for header in (self.now, header_row(SHEET_PIECES, LOCALE_EN), mixed, [*self.now, "備註", "館藏位置"]):
            with self.subTest(header=header):
                self.assertEqual(self.lacks(header, recorded=SHEET_HEADERS[SHEET_PIECES]), [])

    def test_columns_that_came_later_are_not_lacking_in_an_older_catalog(self):
        for header in (self.before, self.before[:12], [*self.before, "館藏位置"], [*self.before, "", "館藏位置"]):
            with self.subTest(header=header):
                self.assertEqual(self.lacks(header), [])

    def test_columns_that_were_there_before_are_lacking(self):
        self.assertEqual(self.lacks(self.before, recorded=["id", "form"]), ["體裁"])
        self.assertEqual(self.lacks(self.before, filled=["form"]), ["體裁"])
        self.assertEqual(self.lacks(self.before[:12], filled=["arranger"]), ["編曲者"])

    def test_a_column_deleted_moved_put_in_or_renamed_in_the_middle_is_lacking(self):
        without = [name for name in self.before if name != "曲名"]
        self.assertEqual(self.lacks(without), ["曲名"])
        self.assertEqual(self.lacks([*without, "曲名"]), ["曲名"])
        self.assertEqual(self.lacks([*self.before[:2], "我的欄", *self.before[2:]]), ["曲名"])
        self.assertEqual(self.lacks(["曲名" if name == "編號" else name for name in self.before]), ["編號"])
        # 最後一欄分不出是改了欄名，還是舊的譜庫沒有這一欄、人在那裡加了自己的
        self.assertEqual(self.lacks([*self.before[:12], "館藏位置"]), ["編曲者"])
        self.assertEqual(self.lacks([*self.now[:-1], "誰改的"], recorded=SHEET_HEADERS[SHEET_PIECES]), ["在哪裡改的"])

    def test_one_column_given_another_name_is_still_read(self):
        for header in (self.before, self.now):
            for index in range(len(header) - 1):
                renamed = [*header[:index], "我取的名稱", *header[index + 1:]]
                with self.subTest(name=header[index], columns=len(header)):
                    self.assertEqual(self.lacks(renamed, recorded=SHEET_HEADERS[SHEET_PIECES][:len(header)]), [])

    def test_the_language_is_known_when_the_first_column_was_renamed(self):
        for locale in (LOCALE_ZH_TW, LOCALE_EN):
            with self.subTest(locale=locale):
                self.assertEqual(header_locale(SHEET_PIECES, ["ID", *header_row(SHEET_PIECES, locale)[1:]]), locale)

    def test_a_column_that_only_looks_renamed_is_lacking(self):
        renamed = ["叫什麼" if name == "曲名" else name for name in self.now]
        recorded = SHEET_HEADERS[SHEET_PIECES]
        two = ["誰寫的" if name == "作曲家編號" else name for name in renamed]
        apart = ["難不難" if name == "難度" else name for name in renamed]
        cleared = ["" if name == "曲名" else name for name in self.now]
        for header, rows, lacks in (
            (two, [], "作曲家編號"), (apart, [], "難度"), (cleared, [], "曲名"),
            ([*renamed, "曲名"], [], "曲名"),            # 移到最右邊，原本的地方換成別的
            (renamed, [["b0000001", "", ""]], "曲名"),   # 上次有內容，現在整欄是空的
        ):
            with self.subTest(header=header, rows=rows):
                self.assertEqual(self.lacks(header, *rows, recorded=recorded, filled=["id", "title"]), [lacks])
        self.assertEqual(self.lacks(renamed, ["b0000001", "", "望春風"], recorded=recorded, filled=["id", "title"]), [])

    def test_a_sheet_without_its_name_row_is_lacking(self):
        self.assertEqual(self.lacks(["b0000001", "", "望春風"]), ["編號"])
        self.assertEqual(self.lacks([], ["b0000001", "", "望春風"]), ["編號"])
        self.assertEqual(self.lacks([]), [])  # 剛建好、什麼都還沒寫
        self.assertEqual(self.lacks([], filled=["id"]), ["編號"])

    def test_a_missing_sheet_counts_only_when_it_is_known_to_have_been_there(self):
        tables = {sheet: [header_row(sheet, LOCALE_ZH_TW)] for sheet in NUMBERED_SHEETS if sheet != SHEET_CONCERTS}
        self.assertEqual(lacking_columns(tables, {}, {}, LOCALE_ZH_TW), [])
        for recorded, filled in (({SHEET_CONCERTS: ["id"]}, {}), ({}, {SHEET_CONCERTS: ["id"]})):
            [trouble] = lacking_columns(tables, recorded, filled, LOCALE_ZH_TW)
            self.assertEqual((trouble.kind, trouble.sheet), (SheetTroubleKind.LACKS_SHEET, SHEET_CONCERTS))
        [trouble] = lacking_columns({SHEET_CONCERTS: tables[SHEET_PIECES][:0], **{
            sheet: rows for sheet, rows in tables.items() if sheet != SHEET_PIECES
        }}, {}, {}, LOCALE_ZH_TW)
        self.assertEqual((trouble.kind, trouble.sheet), (SheetTroubleKind.LACKS_SHEET, SHEET_PIECES))

    def test_what_the_catalog_says_about_itself_is_read_and_nonsense_is_skipped(self):
        rows = [
            ["編號", "頁", "曲目編號", "內容"], [SHEET_PIECES, LAYOUTS_PAGE, "", keys_content(["id", "title"])],
            ["b0000001", "曲目總覽", "b0000001", "{}"], [SHEET_CONCERTS, LAYOUTS_PAGE, "", "???"], [SHEET_CONCERTS],
        ]
        self.assertEqual(recorded_columns(rows), {SHEET_PIECES: ("id", "title")})


class TestReleasedCatalog(unittest.TestCase):
    """現有版本的泠靈真的建出來的譜庫目錄"""

    def setUp(self):
        google = FakeGoogle()
        released = add_released_catalog(google)
        self.sheets = google.spreadsheets[released.spreadsheet]
        self.tables = {title: self.sheets.rows(title) for title in self.sheets.tabs()}

    def test_knows_how_many_columns_every_sheet_had(self):
        for sheet, count in COLUMNS_BEFORE_LAYOUTS.items():
            with self.subTest(sheet=sheet):
                self.assertEqual(count, len(self.tables[sheet][0]))
        self.assertTrue({sheet for sheet in NUMBERED_SHEETS if sheet in self.tables} <= set(COLUMNS_BEFORE_LAYOUTS))

    def test_a_column_somebody_added_to_any_sheet_is_theirs(self):
        for sheet in COLUMNS_BEFORE_LAYOUTS:
            with self.subTest(sheet=sheet):
                count = len(self.tables[sheet][0])
                rows = [[*row, *[""] * (count - len(row)), "館藏位置"] for row in self.tables[sheet]]
                self.assertEqual(lacking_columns({**self.tables, sheet: rows}, {}, {}, LOCALE_ZH_TW), [])
                wanted = len(SHEET_HEADERS[sheet]) - count
                self.assertEqual(room_for_columns(sheet, rows), Room(count, wanted) if wanted else None)


class TestRoom(unittest.TestCase):
    """人自己在右邊加過欄時，新的欄插在它前面"""

    def test_makes_room_only_where_somebody_put_something(self):
        now = header_row(SHEET_PIECES, LOCALE_ZH_TW)
        count = COLUMNS_BEFORE_LAYOUTS[SHEET_PIECES]
        before, room = now[:count], Room(count, len(now) - count)
        blank = [""] * count
        for rows, expected in (
            ([before], None), ([now], None), ([[*now, "館藏位置"]], None), ([[*before, "館藏位置"]], room),
            ([before, [*blank, "二樓櫃子"]], room), ([before[1:]], None), ([], None),
        ):
            with self.subTest(rows=rows):
                self.assertEqual(room_for_columns(SHEET_PIECES, rows), expected)
        moved = with_room([[*before, "館藏位置"], ["b0000001"]], room)
        self.assertEqual((moved[0][:count], moved[0][len(now):], moved[1]), (before, ["館藏位置"], ["b0000001"]))


if __name__ == "__main__":
    unittest.main()
