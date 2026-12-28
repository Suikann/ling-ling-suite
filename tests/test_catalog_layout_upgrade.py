# -*- coding: utf-8 -*-
"""
既有的譜庫補上後來加的欄與頁：以現有版本的泠靈建的譜庫（tests/released_catalog.py）打開，看原本的一列都沒有少、新的都在、
中斷了可以重跑；換版面的規則本身以自己做的頁直接測
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import (
    NUMBERED_SHEETS, SHEET_CONCERTS, SHEET_EDITIONS, SHEET_HEADER_NAMES_ZH, SHEET_HEADERS, SHEET_INSTRUMENTS, SHEET_INSTRUMENTS_PAGE,
    SHEET_LOANS, SHEET_LOANS_PAGE, SHEET_OVERVIEW, SHEET_PAGE_RECORD, SHEET_PARTS_PAGE, SHEET_PERFORMANCES, SHEET_PERFORMANCES_PAGE,
    SHEET_PIECES,
)
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_page_layout import _ORIGINAL, LAYOUTS_PAGE, page_layout
from core.catalog_pages import PAGES, LinkedText, Page, PageColumn
from core.constants import LOCALE_ZH_TW
from tests.fake_google_catalog import FakeGoogle
from tests.released_catalog import add_released_catalog
from services.catalog_service import CatalogService

# 曲目總覽換好之後的欄，依看到的順序
OVERVIEW_COLUMNS = [
    "曲名", "編號", "作曲家", "編曲", "區別", "體裁", "版本", "出版社", "年份", "不可外借", "曲種", "難度", "時長", "編制", "缺譜",
    "樂譜", "上次演出", "備註", "版本備註",
]
PERFORMANCE_COLUMNS = [
    "日期", "編號", "演出名稱", "曲名", "版本", "樂章", "場地", "指揮", "獨奏", "節目序", "這場人數", "備註",
]


class ReleasedCatalogCase(unittest.TestCase):
    """現有版本的泠靈建的譜庫，以現在的譜庫服務打開"""

    def setUp(self):
        self.google = FakeGoogle()
        self.released = add_released_catalog(self.google)
        self.sheets = self.google.spreadsheets[self.released.spreadsheet]
        self.before = {title: self.sheets.rows(title) for title in self.sheets.tabs()}
        self.new_ids = []

    def open(self):
        """打開譜庫（整理、收進、補上缺的）"""
        service = CatalogService(
            self.sheets, self.google.drive, sleep=lambda seconds: None, new_id=self.new_id, root_folder_id=self.released.root,
        )
        return service.open_with(lambda: None)

    def new_id(self) -> str:
        """抽一個編號，記下抽過哪些"""
        self.new_ids.append(f"77{len(self.new_ids):06x}")
        return self.new_ids[-1]

    def content(self) -> dict:
        """每一張工作表，頁面紀錄除外；抽出來的編號與跟 Drive 要的 ID 每次可能不同，都寫成「新的」"""
        def is_new(cell: str) -> bool:
            """這一格是抽出來或要來的編號"""
            return cell in self.new_ids or cell.startswith("gen-")
        return {
            title: [["新的" if is_new(cell) else cell for cell in row] for row in self.sheets.rows(title)]
            for title in self.sheets.tabs() if title != SHEET_PAGE_RECORD
        }

    def records(self, title: str) -> list:
        """一張工作表的每一列（欄名對值），依先後"""
        header, *rows = self.sheets.rows(title)
        return [dict(zip(header, row + [""] * (len(header) - len(row)))) for row in rows]


class TestReleasedCatalog(ReleasedCatalogCase):
    """打開一次"""

    def test_every_row_the_program_uses_is_still_there_with_what_it_had(self):
        self.assertIsNone(self.open().error)
        taken_in = {("四季", "難度"), ("四季", "狀態")}
        for sheet in NUMBERED_SHEETS:
            if sheet not in self.before:
                continue
            header, *rows = self.before[sheet]
            after = {row["編號"]: row for row in self.records(sheet)}
            for row in rows:
                for name, value in zip(header, row):
                    if sheet == SHEET_PERFORMANCES and row[0] == "90000002" and name in ("狀態", "演出團體"):
                        continue  # 人在頁上改的，下一個測試看
                    if sheet == SHEET_PIECES and row[0] == "b0000003" and name == "難度":
                        continue
                    self.assertEqual(after[row[0]][name], value, (sheet, row[0], name))

    def test_what_people_typed_on_the_pages_is_taken_in_or_left_where_it_was(self):
        self.open()
        pieces = {row["曲名"]: row for row in self.records(SHEET_PIECES)}
        self.assertEqual((pieces["四季"]["難度"], pieces["將軍令"]["備註"]), ("4", "還沒拿到譜"))
        concerts = {row["編號"]: row["場地"] for row in self.records(SHEET_CONCERTS)}
        performances = {concerts[row["場次編號"]]: row for row in self.records(SHEET_PERFORMANCES)}
        self.assertEqual((performances["大安森林公園"]["狀態"], performances["大安森林公園"]["演出團體"]), ("rehearsing", "校友團"))
        self.assertEqual(performances["實驗劇場"]["指揮"], "李老師")
        overview = {row["編號"]: row for row in self.records(SHEET_OVERVIEW)}
        self.assertEqual(overview["e0000003"]["時長"], "很長")
        rows = self.sheets.rows(SHEET_OVERVIEW)
        number = next(number for number, row in enumerate(rows, 1) if row[1] == "e0000003")
        self.assertTrue(self.sheets.is_marked(SHEET_OVERVIEW, self.sheets.cell_of(SHEET_OVERVIEW, "時長", number)))

    def test_the_pages_get_the_new_columns_filled_and_keep_the_order_of_their_rows(self):
        self.open()
        self.assertEqual(self.sheets.rows(SHEET_OVERVIEW)[0], OVERVIEW_COLUMNS)
        self.assertEqual(self.sheets.rows(SHEET_PERFORMANCES_PAGE)[0], PERFORMANCE_COLUMNS)
        self.assertEqual(self.sheets.rows(SHEET_PARTS_PAGE), self.before[SHEET_PARTS_PAGE])
        rows = self.records(SHEET_OVERVIEW)
        self.assertEqual([row["曲名"] for row in rows], ["四季", "將軍令", "望春風", "花好月圓", "花好月圓"])
        self.assertEqual([(row["版本"], row["出版社"], row["年份"]) for row in rows[3:]], [
            ("人民音樂版", "人民音樂", "1998"), ("社團製譜", "", ""),
        ])
        # 原本有的欄，除了收進與重新算出來的，一格都沒有變
        header, *before = self.before[SHEET_OVERVIEW]
        for old, new in zip(before[2:], rows[2:]):
            old = dict(zip(header, old + [""] * (len(header) - len(old))))
            self.assertEqual({name: new[name] for name in header}, old)

    def test_links_follow_their_column(self):
        self.open()
        rows = self.sheets.rows(SHEET_OVERVIEW)
        for number, row in enumerate(rows[1:], start=2):
            link = self.sheets.link(SHEET_OVERVIEW, self.sheets.cell_of(SHEET_OVERVIEW, "樂譜", number))
            self.assertEqual(bool(link), row[OVERVIEW_COLUMNS.index("樂譜")] == "開啟資料夾", row[0])

    def test_the_new_pages_and_sheets_are_there_and_only_the_pages_are_seen(self):
        self.open()
        self.assertEqual(self.sheets.visible_tabs(), [
            SHEET_OVERVIEW, SHEET_PERFORMANCES_PAGE, SHEET_LOANS_PAGE, SHEET_INSTRUMENTS_PAGE, SHEET_PARTS_PAGE, "社團設定",
            "聲部組對照",
        ])
        for sheet in NUMBERED_SHEETS:
            self.assertEqual(self.sheets.rows(sheet)[0], [SHEET_HEADER_NAMES_ZH[sheet][key] for key in SHEET_HEADERS[sheet]])

    def test_opening_again_changes_nothing(self):
        self.open()
        after, writes = {title: self.sheets.rows(title) for title in self.sheets.tabs()}, len(self.sheets.writes)
        self.assertIsNone(self.open().error)
        self.assertEqual({title: self.sheets.rows(title) for title in self.sheets.tabs()}, after)
        self.assertEqual(len(self.sheets.writes), writes)

    def test_whichever_request_fails_opening_again_ends_up_the_same(self):
        self.open()
        requests, done = self.google.requests, self.content()
        for applied in (False, True):
            for number in range(1, requests + 1):
                with self.subTest(number=number, applied=applied):
                    self.setUp()
                    self.google.fail_at(number, CatalogErrorKind.OFFLINE, applied=applied)
                    try:
                        self.open()
                    except CatalogError as error:
                        self.assertIs(error.kind, CatalogErrorKind.OFFLINE)
                    self.assertIsNone(self.open().error)
                    self.assertEqual(self.content(), done)

    def test_an_older_page_brought_back_by_an_older_version_is_filled_in_again(self):
        self.open()
        done = self.content()
        for index, name in reversed(list(enumerate(OVERVIEW_COLUMNS))):
            if name in ("體裁", "出版社", "年份", "不可外借"):
                self.sheets.remove_column(SHEET_OVERVIEW, index)
        self.assertIsNone(self.open().error)
        self.assertEqual(self.content(), done)


    def test_a_catalog_in_a_newer_format_is_not_written_to(self):
        self.sheets.append_by_another_computer("社團設定", ["譜庫格式", "2"])
        before = {title: self.sheets.rows(title) for title in self.sheets.tabs()}
        self.assertIs(self.open().error.kind, CatalogErrorKind.NEWER)
        self.assertEqual({title: self.sheets.rows(title) for title in self.sheets.tabs()}, before)


class TestTwoComputersAtOnce(ReleasedCatalogCase):
    """兩台電腦同時打開還沒換過版面的譜庫"""

    def service(self, sheets) -> CatalogService:
        """一台電腦的譜庫服務"""
        return CatalogService(
            sheets, self.google.drive, sleep=lambda seconds: None, new_id=self.new_id, root_folder_id=self.released.root,
        )

    def test_the_columns_are_put_in_once(self):
        self.open()
        done = self.content()
        for only_columns in (False, True):
            with self.subTest(only_columns=only_columns):
                self.setUp()
                if only_columns:  # 新的工作表都在了，只有頁被舊版的泠靈重建過
                    self.open()
                    for index, name in reversed(list(enumerate(OVERVIEW_COLUMNS))):
                        if name in ("體裁", "出版社", "年份", "不可外借"):
                            self.sheets.remove_column(SHEET_OVERVIEW, index)
                first, second = self.sheets.connected(), self.sheets.connected()
                raced = []

                def the_other_one_is_faster():
                    """另一台讀到的一樣，先寫完了"""
                    if not raced:
                        raced.append(True)
                        self.assertIsNone(self.service(second).open_with(lambda: None).error)
                self.sheets.before_each_write(the_other_one_is_faster)
                self.assertIs(self.service(first).open_with(lambda: None).error.kind, CatalogErrorKind.OTHER)
                self.assertEqual(self.content(), done)
                self.assertIsNone(self.service(first).open_with(lambda: None).error)
                self.assertEqual(self.content(), done)


class TestColumnsPeopleAddedThemselves(ReleasedCatalogCase):
    """人自己在頁的右邊加過跟新的欄同名的欄"""

    def test_their_words_stay_and_the_page_goes_on(self):
        for title, name, typed in ((SHEET_OVERVIEW, "出版社", "手抄"), (SHEET_PERFORMANCES_PAGE, "獨奏", "王小明")):
            with self.subTest(title=title):
                self.setUp()
                width = len(self.sheets.rows(title)[0])
                self.sheets.insert_column(title, width, name)
                self.sheets.set_cell(title, self.sheets.cell_of(title, name, 2), typed)
                for _again in range(3):
                    opened = self.open()
                    self.assertEqual((opened.error, opened.stopped), (None, ()))
                header, first = self.sheets.rows(title)[:2]
                own = len(header) - 1
                self.assertEqual((header.count(name), header[own], first[own]), (2, name, typed))
        self.setUp()
        self.sheets.insert_column(SHEET_OVERVIEW, len(self.sheets.rows(SHEET_OVERVIEW)[0]), "出版社")
        self.open()
        rows = self.sheets.rows(SHEET_OVERVIEW)
        number = next(number for number, row in enumerate(rows, 1) if row[1] == "e0000003")
        self.sheets.set_cell(SHEET_OVERVIEW, self.sheets.cell_of(SHEET_OVERVIEW, "出版社", number), "人民音樂")
        self.open()
        self.assertEqual(
            next(row["出版社"] for row in self.records(SHEET_EDITIONS) if row["編號"] == "e0000003"), "人民音樂",
        )

    def test_a_page_whose_own_column_moved_away_still_stops(self):
        self.open()
        for row in self.sheets._tabs[SHEET_OVERVIEW]:
            row += [""] * (len(OVERVIEW_COLUMNS) - len(row))
            row.append(row.pop(OVERVIEW_COLUMNS.index("出版社")))
        self.assertEqual([page.page for page in self.open().stopped], [SHEET_OVERVIEW])


class TestPeopleOnTheNewColumns(ReleasedCatalogCase):
    """人在新的欄上打字"""

    def test_form_publisher_year_and_not_for_loan_are_taken_in(self):
        self.open()
        rows = self.sheets.rows(SHEET_OVERVIEW)
        number = next(number for number, row in enumerate(rows, 1) if row[1] == "e0000003")
        for name, typed in (("體裁", "組曲"), ("出版社", "手抄"), ("年份", "2003"), ("不可外借", "V")):
            self.sheets.set_cell(SHEET_OVERVIEW, self.sheets.cell_of(SHEET_OVERVIEW, name, number), typed)
        self.assertIsNone(self.open().error)
        piece = next(row for row in self.records(SHEET_PIECES) if row["編號"] == "b0000002")
        edition = next(row for row in self.records(SHEET_EDITIONS) if row["編號"] == "e0000003")
        self.assertEqual(
            (piece["體裁"], edition["出版社"], edition["年份"], edition["不可外借"]), ("組曲", "手抄", "2003", "TRUE"),
        )
        self.assertEqual(self.sheets.rows(SHEET_OVERVIEW)[number - 1][OVERVIEW_COLUMNS.index("不可外借")], "是")

    def test_an_answer_that_is_neither_yes_nor_no_is_left_and_marked(self):
        self.open()
        cell = self.sheets.cell_of(SHEET_OVERVIEW, "不可外借", 2)
        self.sheets.set_cell(SHEET_OVERVIEW, cell, "問過再說")
        self.open()
        self.assertTrue(self.sheets.is_marked(SHEET_OVERVIEW, cell))
        self.assertEqual({row["不可外借"] for row in self.records(SHEET_EDITIONS)}, {""})

    def test_what_was_typed_on_the_new_pages_is_taken_in_or_kept(self):
        self.open()
        name = self.sheets.cell_of(SHEET_PERFORMANCES_PAGE, "演出名稱", 2)
        self.sheets.set_cell(SHEET_PERFORMANCES_PAGE, name, "歲末音樂會")
        self.sheets.type_cells(SHEET_PERFORMANCES_PAGE, 日期="2027-07-29", 演出名稱="夏夜", 曲名="望春風")
        self.sheets.type_row(SHEET_LOANS_PAGE, ["2026-03-01", "", "望春風", "", "校友團", "整套"])
        self.sheets.type_row(SHEET_INSTRUMENTS_PAGE, ["口白", "", "Narrator"])
        for _again in range(2):
            opened = self.open()
            self.assertEqual((opened.error, opened.undecided), (None, ()))
        self.assertEqual([row["演出名稱"] for row in self.records(SHEET_PERFORMANCES_PAGE)], ["歲末音樂會", "", "", "夏夜"])
        self.assertEqual([row["英文全名"] for row in self.records(SHEET_INSTRUMENTS)], ["Narrator"])
        date, loan_id, *rest = self.sheets.rows(SHEET_LOANS_PAGE)[1]
        self.assertEqual((date, rest[:4]), ("2026-03-01", ["望春風", "", "校友團", "整套"]))
        self.assertEqual([(row["編號"], row["借給誰"]) for row in self.records(SHEET_LOANS)], [(loan_id, "校友團")])
        self.assertEqual([row["名稱"] for row in self.records(SHEET_CONCERTS)], ["歲末音樂會", "", "", "夏夜"])


def row(*texts: str) -> list:
    """頁上的一列"""
    return [LinkedText(text) for text in texts]


class TestPageLayout(unittest.TestCase):
    """換版面的規則：一頁原本有曲名、編號、狀態、備註，現在拿掉狀態、加了獨奏"""

    def setUp(self):
        self.status, notes = PageColumn("status", ("狀態", "Status"), 100), PageColumn("notes", ("備註", "Notes"), 100)
        title, own_id = PageColumn("title", ("曲名", "Title"), 100), PageColumn("id", ("編號", "ID"), 60)
        self.page = Page(
            "演出", (title, own_id, PageColumn("soloist", ("獨奏", "Soloist"), 100), notes), lambda content: [], ("title",), "title",
            retired=(self.status,),
        )
        self.records = [
            ["演出", LAYOUTS_PAGE, "", '["title","id","status","notes"]'],
            ["p1", "演出", "x", '{"title":"望春風","status":"已規劃","notes":"安可"}'],
        ]
        self.header = row("曲名", "編號", "狀態", "備註")

    def layout(self, *rows: list, header: list = None):
        """讀到這幾列時怎麼換"""
        self.grid = [header or self.header, *rows]
        return page_layout(self.page, self.grid, self.records, LOCALE_ZH_TW)

    def test_a_retired_column_goes_and_a_new_one_comes_in_blank(self):
        layout = self.layout(row("望春風", "p1", "已規劃", "安可", "人加在右邊的"))
        self.assertEqual((layout.removed, layout.added), ((2,), (2,)))
        self.assertEqual([column.key for column in layout.page.columns], ["title", "id", "soloist", "notes"])
        self.assertEqual(layout.moved(self.grid)[1], row("望春風", "p1", "", "安可", "人加在右邊的"))

    def test_a_retired_column_stays_until_what_was_typed_there_is_taken_in(self):
        for typed in (row("望春風", "p1", "排練中", "安可"), row("夜來香", "", "已演出")):
            with self.subTest(typed=typed):
                layout = self.layout(typed)
                self.assertEqual([column.key for column in layout.page.columns], ["title", "id", "status", "soloist", "notes"])
                self.assertEqual((layout.removed, layout.added), ((), (3,)))
                self.assertEqual(layout.moved(self.grid)[1][2], typed[2])

    def test_a_page_already_in_the_new_layout_is_left_alone(self):
        self.records[0][3] = '["title","id","soloist","notes"]'
        layout = self.layout(row("望春風", "p1", "", "安可"), header=row("曲名", "編號", "獨奏", "備註"))
        self.assertFalse(layout.changes)

    def test_a_column_a_person_moved_stops_the_page(self):
        layout = self.layout(row("望春風", "p1", "安可", "已規劃"), header=row("曲名", "編號", "備註", "狀態"))
        self.assertEqual((layout.blocked.page, layout.blocked.column), ("演出", "備註"))
        self.assertFalse(layout.changes)

    def test_a_page_a_newer_version_added_a_column_to_is_not_touched(self):
        self.records[0][3] = '["title","id","soloist","encore","notes"]'
        layout = self.layout(row("望春風", "p1", "", "", "安可"), header=row("曲名", "編號", "獨奏", "安可曲", "備註"))
        self.assertIsNotNone(layout.blocked)


class TestPageDefinitions(unittest.TestCase):
    """頁的定義換得了版面：既有的欄先後不變，最後一欄還是最後一欄（插在表格裡面的欄，Google 才算進表格）"""

    def test_new_columns_go_between_the_ones_the_pages_already_had(self):
        for page in PAGES:
            keys = [column.key for column in page.columns]
            original = [key for key in _ORIGINAL.get(page.title, ()) if key in keys]
            with self.subTest(page=page.title):
                self.assertEqual([key for key in keys if key in original], original)
                self.assertTrue(not original or keys[-1] == original[-1])
                self.assertEqual(set(_ORIGINAL.get(page.title, ())) - set(keys), {column.key for column in page.retired})


if __name__ == "__main__":
    unittest.main()
