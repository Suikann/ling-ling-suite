# -*- coding: utf-8 -*-
"""
收進（人在曲目總覽上改的格子讀進譜庫）的測試：對假 Google 驗證收得進的欄、走跟泠靈裡編輯相同的規則、看不懂的值與
判斷不了的改動怎麼留在頁上、資料夾跟著改名，以及失敗或回應沒收到後重試只收一次
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.catalog_constants import (
    SHEET_COMPOSERS, SHEET_DURATIONS, SHEET_EDITIONS, SHEET_INSTRUMENTATION_LOG, SHEET_MOVEMENTS, SHEET_OVERVIEW,
    SHEET_PAGE_RECORD, SHEET_PARTS_PAGE, SHEET_PIECES,
)
from core.catalog_decisions import UndecidedKind
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_models import EditionFields
from core.catalog_sync import WriteSource, place_writes
from core.catalog_folder_todo import RENAMES_PAGE
from core.catalog_take_in_report import TakenNote
from core.constants import OrchestraType
from core.models import Project
from services.catalog_service import CatalogService, PendingEdition, PendingPlace
from test_catalog_link import records
from test_catalog_overview_page import COLUMNS, OverviewPageTestCase
from test_catalog_service import add_row

FOLDER_URL = "https://drive.google.com/drive/folders/{}"


class TakeInTestCase(OverviewPageTestCase):
    """打開過一次、已經有曲目總覽的譜庫：花好月圓（黃貽鈞作曲，資料夾在「樂譜」裡）與山村組曲（兩個版本）"""

    def setUp(self):
        super().setUp()
        self.root = self.google.drive.add_folder("譜庫")
        self.scores = self.catalog.scores_folder(self.root)
        self.moon_folder = self.google.drive.add_folder("花好月圓（黃貽鈞）", self.scores)
        add_row(self.google, SHEET_PIECES, id="p1", composer_id="c1", title="花好月圓", difficulty_level="3",
                active_edition_id="e1")
        add_row(self.google, SHEET_EDITIONS, id="e1", piece_id="p1", drive_folder_id=self.moon_folder)
        add_row(self.google, SHEET_DURATIONS, id="d1", piece_id="p1", edition_id="e1", seconds="270")
        self.village_folder = self.google.drive.add_folder("山村組曲", self.scores)
        self.first_folder = self.google.drive.add_folder("甲版", self.village_folder)
        self.second_folder = self.google.drive.add_folder("乙版", self.village_folder)
        add_row(self.google, SHEET_PIECES, id="p2", title="山村組曲", active_edition_id="e2")
        add_row(self.google, SHEET_EDITIONS, id="e2", piece_id="p2", edition_label="甲版", drive_folder_id=self.first_folder)
        add_row(self.google, SHEET_EDITIONS, id="e3", piece_id="p2", edition_label="乙版", drive_folder_id=self.second_folder)
        self.reports = []
        self.catalog.watch_take_in(self.reports.append)
        self.open()
        self.reports.clear()

    def open(self) -> None:
        """打開譜庫，沒有寫不進去的"""
        opened = self.catalog.open_with(lambda: None)
        self.assertEqual((opened.error, opened.folder_error), (None, None))

    def type(self, row_id: str, column: str, value: str) -> None:
        """人在編號是 row_id 的那一列的一欄打字"""
        self.google.sheets.set_cell(SHEET_OVERVIEW, self.cell(row_id, column), value)

    def cell(self, row_id: str, column: str) -> str:
        """編號是 row_id 的那一列的一欄現在的位置（例如「H2」）"""
        number = next(n for n, row in enumerate(self.page(), start=2) if row["編號"] == row_id)
        return f"{chr(ord('A') + COLUMNS.index(column))}{number}"

    def paste_folder(self, row_id: str, folder_id: str) -> None:
        """人在樂譜欄貼上資料夾的網址"""
        url = FOLDER_URL.format(folder_id)
        self.google.sheets.type_link(SHEET_OVERVIEW, self.cell(row_id, "樂譜"), url, url)

    def shown(self, row_id: str) -> dict:
        """頁上編號是 row_id 的那一列"""
        return next(row for row in self.page() if row["編號"] == row_id)

    def record(self, sheet: str, record_id: str) -> dict:
        """程式用的工作表裡的一筆"""
        return next(record for record in records(self.google, sheet) if record["id"] == record_id)

    def taken(self) -> list:
        """通知過的每一處修改：（哪一筆，欄，原值，新值）"""
        return [(cell.spot.title, cell.spot.column, cell.old, cell.new) for report in self.reports for cell in report.taken]


    def undecided(self) -> list:
        """最近一次通知裡判斷不了的：（哪一筆，種類）"""
        return [(change.spot.title, change.kind) for change in self.reports[-1].undecided]

    def folder_name(self, folder_id: str) -> str:
        """Drive 上資料夾現在的名稱"""
        return self.google.drive.file(folder_id).name

    def reopened(self) -> None:
        """關掉泠靈再開：之前記在記憶體裡的都沒有了"""
        self.catalog = CatalogService(self.google.sheets, self.google.drive)
        self.reports = []
        self.catalog.watch_take_in(self.reports.append)


class TestTakenOnOpen(TakeInTestCase):
    """打開譜庫時收進人改過的格子"""

    def test_a_changed_difficulty_is_taken_in_and_reported(self):
        self.type("e1", "難度", "4")
        self.open()
        self.assertEqual(self.record(SHEET_PIECES, "p1")["difficulty_level"], "4")
        self.assertEqual(self.taken(), [("花好月圓", "難度", "3", "4")])

    def test_the_other_fields_of_a_piece_and_an_edition_are_taken_in(self):
        for column, value in (("編曲", " 彭修文 "), ("曲種", "合奏"), ("備註", "適合迎新")):
            self.type("e1", column, value)
        self.type("e3", "版本", "丙版")
        self.type("e3", "版本備註", "有弓法")
        self.open()
        piece, edition = self.record(SHEET_PIECES, "p1"), self.record(SHEET_EDITIONS, "e3")
        self.assertEqual((piece["arranger"], piece["genre"], piece["notes"]), ("彭修文", "合奏", "適合迎新"))
        self.assertEqual((edition["edition_label"], edition["notes"]), ("丙版", "有弓法"))
        self.assertEqual(self.shown("e1")["編曲"], "彭修文")
        spots = {(cell.spot.title, cell.spot.record, cell.spot.column) for cell in self.reports[0].taken}
        self.assertIn(("山村組曲", "丙版", "版本備註"), spots)

    def test_a_new_value_shows_in_the_catalog_window(self):
        self.type("e1", "曲名", "花好月圓夜")
        opened = self.catalog.open_with(lambda: self.catalog.overview(self.root))
        self.assertEqual([listing.text for listing in opened.value.listings], ["花好月圓夜", "山村組曲"])

    def test_nothing_is_written_when_nobody_changed_anything_or_after_taking_in(self):
        self.type("e1", "難度", "4")
        self.open()
        writes = len(self.google.sheets.writes)
        self.reports.clear()
        self.open()
        self.assertEqual((len(self.google.sheets.writes), self.reports), (writes, []))

    def test_a_field_of_the_piece_changed_in_one_row_changes_the_other_row_too(self):
        self.type("e3", "難度", "5")
        self.type("e3", "作曲家", "鮑元愷")
        self.open()
        self.assertEqual([(row["難度"], row["作曲家"]) for row in self.page() if row["曲名"] == "山村組曲"], [("5", "鮑元愷")] * 2)
        self.assertEqual(sorted(cell[1] for cell in self.taken()), ["作曲家", "難度"])

    def test_the_same_change_in_both_rows_counts_once(self):
        for row in ("e2", "e3"):
            self.type(row, "備註", "第二樂章可省")
        self.open()
        self.assertEqual(self.taken(), [("山村組曲", "備註", "", "第二樂章可省")])

    def test_a_sorted_page_gives_the_same_result(self):
        self.type("e1", "曲名", "花好月圓夜")
        self.type("e3", "難度", "5")
        self.google.sheets.sort_rows(SHEET_OVERVIEW, COLUMNS.index("版本"), reverse=True)
        order = [row["編號"] for row in self.page()]
        self.assertNotEqual(order, ["e1", "e2", "e3"])
        self.open()
        self.assertEqual((self.record(SHEET_PIECES, "p1")["title"], self.record(SHEET_PIECES, "p2")["difficulty_level"]),
                         ("花好月圓夜", "5"))
        self.assertEqual([row["編號"] for row in self.page()], order)

    def test_what_an_older_version_wrote_is_not_replaced_by_the_old_value_on_the_page(self):
        self.google.sheets.set_cell(SHEET_PIECES, "J2", "5")
        self.type("e1", "備註", "適合迎新")
        self.open()
        self.assertEqual((self.shown("e1")["難度"], self.record(SHEET_PIECES, "p1")["difficulty_level"]), ("5", "5"))
        self.assertEqual(self.taken(), [("花好月圓", "備註", "", "適合迎新")])

    def test_a_composer_added_by_hand_gets_its_id_before_taking_in(self):
        self.google.sheets.append_by_another_computer(SHEET_COMPOSERS, ["", "任光"])
        self.type("e1", "作曲家", "任光")
        self.catalog.update_piece("p2", {"notes": "先寫別的"})
        self.open()
        composers = [record["id"] for record in records(self.google, SHEET_COMPOSERS) if record["name"] == "任光"]
        self.assertEqual(composers, [self.record(SHEET_PIECES, "p1")["composer_id"]])

    def test_the_requests_do_not_grow_with_the_number_of_changes(self):
        counts = []
        for size in (1, 100):
            self.setUp()
            for n in range(size):
                add_row(self.google, SHEET_PIECES, id=f"x{n}", title=f"曲{n}")
                add_row(self.google, SHEET_EDITIONS, id=f"y{n}", piece_id=f"x{n}")
            self.open()
            for row in range(5, 5 + size):
                self.google.sheets.set_cell(SHEET_OVERVIEW, self.google.sheets.cell_of(SHEET_OVERVIEW, "作曲家", row), f"作曲家{row}")
                self.google.sheets.set_cell(SHEET_OVERVIEW, self.google.sheets.cell_of(SHEET_OVERVIEW, "時長", row), "12")
            before = self.google.requests
            self.open()
            self.assertEqual(len(self.reports[-1].taken), 2 * size)
            counts.append(self.google.requests - before)
        # 列出工作表、讀取、寫入各一次
        self.assertEqual(counts, [3, 3])


class TestComposer(TakeInTestCase):
    """作曲家填名稱：對到既有的，沒有就新增一位"""

    def test_a_new_name_adds_one_composer_and_says_so(self):
        self.type("e1", "作曲家", "任光")
        self.type("e2", "作曲家", "任光")
        self.open()
        added = [record for record in records(self.google, SHEET_COMPOSERS) if record["name"] == "任光"]
        self.assertEqual(len(added), 1)
        self.assertEqual({self.record(SHEET_PIECES, piece)["composer_id"] for piece in ("p1", "p2")}, {added[0]["id"]})
        self.assertTrue(all(TakenNote.COMPOSER_ADDED in cell.notes for cell in self.reports[0].taken))

    def test_a_short_name_finds_the_composer_and_the_page_shows_the_full_name(self):
        add_row(self.google, SHEET_COMPOSERS, id="c2", name="彼得·伊里奇·柴可夫斯基", name_short="柴可夫斯基")
        self.type("e1", "作曲家", "柴可夫斯基")
        self.open()
        self.assertEqual((self.record(SHEET_PIECES, "p1")["composer_id"], self.shown("e1")["作曲家"]),
                         ("c2", "彼得·伊里奇·柴可夫斯基"))

    def test_an_emptied_composer_is_taken_off_the_piece(self):
        self.type("e1", "作曲家", "")
        self.open()
        self.assertEqual(self.record(SHEET_PIECES, "p1")["composer_id"], "")
        self.assertEqual(self.taken(), [("花好月圓", "作曲家", "黃貽鈞", "")])


class TestDuration(TakeInTestCase):
    """時長：12:30 或 12；顯示的是加總時，人沒改就不當成填了整首的值"""

    def seconds(self) -> list:
        """時長工作表每一列的秒數"""
        return [record["seconds"] for record in records(self.google, SHEET_DURATIONS)]

    def test_minutes_alone_and_minutes_with_seconds(self):
        self.type("e1", "時長", "12")
        self.type("e3", "時長", "6:05")
        self.open()
        self.assertEqual(self.seconds(), ["720", "365"])
        self.assertEqual((self.shown("e1")["時長"], self.shown("e2")["時長"]), ("12:00", "6:05"))

    def test_the_change_is_logged_as_made_in_the_spreadsheet(self):
        self.type("e1", "時長", "5")
        self.open()
        log = records(self.google, SHEET_INSTRUMENTATION_LOG)
        self.assertEqual([(row["source"], row["edition_id"], row["old_value"], row["new_value"]) for row in log],
                         [(WriteSource.SPREADSHEET.value, "e1", "270", "300")])

    def test_another_way_to_write_the_same_duration_is_not_a_change(self):
        self.type("e1", "時長", "4.5")
        self.open()
        self.assertEqual((self.shown("e1")["時長"], self.reports, self.seconds()), ("4:30", [], ["270"]))

    def test_the_sum_of_the_movements_is_not_taken_for_a_value_of_the_whole_piece(self):
        for movement, seconds in (("m1", "150"), ("m2", "120")):
            add_row(self.google, SHEET_MOVEMENTS, id=movement, piece_id="p2", name=movement)
            add_row(self.google, SHEET_DURATIONS, id=f"d-{movement}", piece_id="p2", movement_id=movement, seconds=seconds)
        self.open()
        self.assertEqual(self.shown("e2")["時長"], "4:30")
        self.type("e2", "備註", "有兩個樂章")
        self.type("e3", "時長", "")
        self.open()
        self.assertEqual((self.shown("e2")["時長"], self.shown("e3")["時長"], self.seconds()), ("4:30", "4:30", ["270", "150", "120"]))
        self.type("e2", "時長", "5:00")
        self.open()
        self.assertEqual(self.seconds(), ["270", "150", "120", "300"])

    def test_an_emptied_duration_is_cleared(self):
        self.type("e1", "時長", "")
        self.open()
        self.assertEqual((self.seconds(), self.taken()), ([""], [("花好月圓", "時長", "4:30", "")]))

    def test_the_first_duration_creates_the_sheets_an_old_catalog_does_not_have(self):
        for sheet in (SHEET_DURATIONS, SHEET_INSTRUMENTATION_LOG):
            self.google.sheets.delete_tab(sheet)
        self.type("e2", "時長", "8")
        self.open()
        self.assertEqual((self.seconds(), self.shown("e3")["時長"]), (["480"], "8:00"))


class TestScoreFolder(TakeInTestCase):
    """樂譜：貼上的連結換成那個版本的資料夾；讀不到或是別的版本的留著"""

    def test_a_pasted_folder_is_used_without_moving_or_creating_anything(self):
        folder = self.google.drive.add_folder("舊譜", self.root)
        before = self.google.drive.everything()
        self.paste_folder("e1", folder)
        self.open()
        self.assertEqual(self.record(SHEET_EDITIONS, "e1")["drive_folder_id"], folder)
        self.assertEqual((self.shown("e1")["樂譜"], self.google.sheets.link(SHEET_OVERVIEW, self.cell("e1", "樂譜"))),
                         ("開啟資料夾", FOLDER_URL.format(folder)))
        self.assertEqual(self.taken(), [("花好月圓", "樂譜", FOLDER_URL.format(self.moon_folder), FOLDER_URL.format(folder))])
        self.assertEqual(self.google.drive.everything(), before)

    def test_a_folder_that_cannot_be_read_or_belongs_to_another_edition_is_left_on_the_page(self):
        trashed = self.google.drive.add_folder("丟掉的")
        self.google.drive.trash(trashed)
        file = self.google.drive.add_file("總譜.pdf")
        for folder in ("nowhere", trashed, file, self.first_folder):
            with self.subTest(folder=folder):
                self.paste_folder("e1", folder)
                self.type("e1", "難度", f"難度 {folder}")
                self.open()
                self.assertEqual(self.record(SHEET_EDITIONS, "e1")["drive_folder_id"], self.moon_folder)
                self.assertEqual(self.google.sheets.link(SHEET_OVERVIEW, self.cell("e1", "樂譜")), FOLDER_URL.format(folder))
                self.assertEqual(self.undecided(), [("花好月圓", UndecidedKind.FOLDER)])
                self.assertEqual(self.record(SHEET_PIECES, "p1")["difficulty_level"], f"難度 {folder}")

    def test_the_first_folder_of_a_piece_without_an_edition_gives_it_one(self):
        add_row(self.google, SHEET_PIECES, id="p3", title="將軍令")
        self.open()
        folder = self.google.drive.add_folder("將軍令舊譜", self.root)
        self.paste_folder("p3", folder)
        self.open()
        edition = next(record for record in records(self.google, SHEET_EDITIONS) if record["piece_id"] == "p3")
        self.assertEqual((edition["drive_folder_id"], self.record(SHEET_PIECES, "p3")["active_edition_id"]), (folder, edition["id"]))
        self.assertEqual((self.shown(edition["id"])["曲名"], len(self.taken())), ("將軍令", 1))

    def test_no_network_while_looking_at_the_folder_takes_nothing_in_and_the_next_open_does(self):
        self.paste_folder("e1", self.google.drive.add_folder("舊譜"))
        # 列出工作表、讀取之後看貼上的資料夾
        self.google.fail_at(self.google.requests + 3, CatalogErrorKind.OFFLINE)
        opened = self.catalog.open_with(lambda: "讀到了")
        self.assertEqual((opened.value, opened.error.kind, self.reports), ("讀到了", CatalogErrorKind.OFFLINE, []))
        self.open()
        self.assertEqual(len(self.reports[0].taken), 1)


class TestSameRulesAsInTheProgram(TakeInTestCase):
    """收進走跟泠靈裡編輯相同的規則；不合的判斷不了，原樣留著"""

    def test_a_piece_that_would_not_be_told_apart_is_left(self):
        self.type("e2", "曲名", "花好月圓")
        self.type("e2", "作曲家", "黃貽鈞")
        self.type("e2", "難度", "2")
        self.open()
        self.assertEqual((self.record(SHEET_PIECES, "p2")["title"], self.shown("e2")["曲名"], self.shown("e3")["曲名"]),
                         ("山村組曲", "花好月圓", "山村組曲"))
        self.assertEqual(self.undecided(), [("山村組曲", UndecidedKind.INDISTINCT)])
        self.assertEqual(self.taken(), [("山村組曲", "難度", "", "2")])

    def test_two_pieces_can_trade_names(self):
        self.type("e1", "曲名", "山村組曲")
        self.type("e1", "作曲家", "")
        self.type("e2", "曲名", "花好月圓")
        self.open()
        self.assertEqual([self.record(SHEET_PIECES, piece)["title"] for piece in ("p1", "p2")], ["山村組曲", "花好月圓"])

    def test_two_pieces_changed_to_the_same_are_both_left(self):
        self.type("e1", "作曲家", "")
        for row in ("e1", "e2"):
            self.type(row, "曲名", "無題")
        self.open()
        self.assertEqual([self.record(SHEET_PIECES, piece)["title"] for piece in ("p1", "p2")], ["花好月圓", "山村組曲"])

    def test_an_edition_name_that_is_missing_or_used_twice_is_left(self):
        for name in ("", " 甲版"):
            with self.subTest(name=name):
                self.type("e3", "版本", name)
                self.open()
                self.assertEqual((self.record(SHEET_EDITIONS, "e3")["edition_label"], self.shown("e3")["版本"]), ("乙版", name))
                self.assertEqual(self.undecided(), [("山村組曲", UndecidedKind.EDITION_NAME)])

    def test_a_cell_changed_on_both_sides_is_left(self):
        self.google.sheets.set_cell(SHEET_PIECES, "J2", "5")
        self.type("e1", "難度", "4")
        self.open()
        self.assertEqual((self.record(SHEET_PIECES, "p1")["difficulty_level"], self.shown("e1")["難度"]), ("5", "4"))
        self.assertEqual((self.undecided(), self.taken()), ([("花好月圓", UndecidedKind.BOTH_CHANGED)], []))

    def test_two_rows_of_a_piece_changed_differently_are_left(self):
        self.type("e2", "備註", "迎新用")
        self.type("e3", "備註", "速度偏快")
        self.open()
        self.assertEqual((self.record(SHEET_PIECES, "p2")["notes"], self.shown("e2")["備註"], self.shown("e3")["備註"]),
                         ("", "迎新用", "速度偏快"))
        self.assertEqual(self.undecided(), [("山村組曲", UndecidedKind.ROWS_DIFFER)])

    def test_a_row_whose_cells_were_all_emptied_does_not_empty_the_piece(self):
        number = self.cell("e1", "曲名")[1:]
        for index in range(len(COLUMNS)):
            if COLUMNS[index] != "編號":
                self.google.sheets.set_cell(SHEET_OVERVIEW, f"{chr(ord('A') + index)}{number}", "")
        self.open()
        piece = self.record(SHEET_PIECES, "p1")
        self.assertEqual((piece["title"], piece["difficulty_level"], piece["composer_id"]), ("花好月圓", "3", "c1"))
        self.assertEqual(self.undecided(), [("花好月圓", UndecidedKind.EMPTIED)])

    def test_deleted_rows_are_left(self):
        self.google.sheets.remove_row(SHEET_OVERVIEW, 2)
        self.type("e2", "難度", "2")
        self.open()
        self.assertEqual([record["title"] for record in records(self.google, SHEET_PIECES)], ["花好月圓", "山村組曲"])
        self.assertEqual(self.column("曲名"), ["山村組曲", "山村組曲"])


class TestUnreadable(TakeInTestCase):
    """看不懂的值不收，留著原字、標紅底，沿用原本的值；改好後恢復底色"""

    def marked(self, row_id: str, column: str) -> bool:
        """一格標了紅底沒有"""
        return self.google.sheets.is_marked(SHEET_OVERVIEW, self.cell(row_id, column))

    def unread(self) -> list:
        """最近一次通知裡看不懂的：（哪一筆，欄，打的字，沿用的值）"""
        return [(cell.spot.title, cell.spot.column, cell.typed, cell.kept) for cell in self.reports[-1].unread]

    def test_an_unreadable_duration_stays_marked_while_other_things_are_written(self):
        self.type("e1", "時長", "六分半")
        self.open()
        self.assertEqual((self.shown("e1")["時長"], self.marked("e1", "時長")), ("六分半", True))
        self.assertEqual(self.unread(), [("花好月圓", "時長", "六分半", "4:30")])
        self.assertIn("12:30", self.reports[-1].unread[0].hint)
        self.catalog.update_piece("p1", {"notes": "改別的欄"})
        self.catalog.set_piece_duration("p1", 300, "me@example.com")
        self.assertEqual((self.shown("e1")["時長"], self.shown("e1")["備註"]), ("六分半", "改別的欄"))
        self.type("e1", "時長", "5:00")
        self.open()
        self.assertEqual((self.shown("e1")["時長"], self.marked("e1", "時長")), ("5:00", False))

    def test_fixing_it_takes_the_value_in(self):
        self.type("e1", "時長", "六分半")
        self.open()
        self.type("e1", "時長", "6:30")
        self.open()
        self.assertEqual((self.catalog.piece_detail("p1").duration_seconds, self.marked("e1", "時長")), (390, False))
        self.assertEqual(self.taken(), [("花好月圓", "時長", "4:30", "6:30")])

    def test_it_is_listed_on_every_open_but_marked_once(self):
        self.type("e1", "時長", "六分半")
        self.open()
        writes = len(self.google.sheets.writes)
        self.open()
        self.assertEqual((len(self.google.sheets.writes), len(self.reports), self.unread()),
                         (writes, 2, [("花好月圓", "時長", "六分半", "4:30")]))

    def test_other_writes_tell_about_it_only_the_first_time(self):
        self.type("e1", "時長", "六分半")
        self.catalog.update_piece("p2", {"notes": "一"})
        self.assertEqual((len(self.reports), self.marked("e1", "時長")), (1, True))
        self.catalog.update_piece("p2", {"notes": "二"})
        self.assertEqual(len(self.reports), 1)

    def test_a_write_that_changes_nothing_else_still_marks_it(self):
        self.type("e1", "時長", "六分半")
        self.catalog.set_piece_duration("p1", 270, "me@example.com")
        self.assertTrue(self.marked("e1", "時長"))

    def test_a_blank_title_a_link_to_somewhere_else_and_a_formula_are_not_understood(self):
        self.type("e1", "曲名", "")
        self.type("e2", "樂譜", "櫃子第二層")
        self.google.sheets.type_formula(SHEET_OVERVIEW, self.cell("e3", "難度"), "4")
        self.open()
        self.assertEqual([(cell.spot.row_id, cell.spot.column, cell.formula) for cell in self.reports[-1].unread],
                         [("e1", "曲名", False), ("e2", "樂譜", False), ("e3", "難度", True)])
        self.assertEqual((self.record(SHEET_PIECES, "p1")["title"], self.record(SHEET_PIECES, "p2")["difficulty_level"]),
                         ("花好月圓", ""))

    def test_the_mark_follows_the_row_when_the_page_is_sorted(self):
        self.type("e1", "時長", "六分半")
        self.open()
        self.google.sheets.sort_rows(SHEET_OVERVIEW, 0, reverse=True)
        self.assertNotEqual(self.cell("e1", "時長"), "I4")
        self.type("e1", "時長", "4:30")
        self.open()
        self.assertEqual([self.marked(row, "時長") for row in ("e1", "e2", "e3")], [False] * 3)

    def test_the_blank_row_left_by_the_last_piece_is_not_marked(self):
        self.catalog.delete_piece("p2")
        self.type("e1", "時長", "六分半")
        self.open()
        self.assertTrue(self.google.sheets.is_marked(SHEET_OVERVIEW, self.google.sheets.cell_of(SHEET_OVERVIEW, "時長", 2)))
        self.catalog.delete_piece("p1")
        self.assertFalse(self.google.sheets.is_marked(SHEET_OVERVIEW, self.google.sheets.cell_of(SHEET_OVERVIEW, "時長", 2)))


class TestFolderNames(TakeInTestCase):
    """泠靈取名的資料夾跟著改名，人取的名稱不動；中途失敗後接著改"""

    def test_a_new_title_renames_the_folder_and_says_so(self):
        self.type("e1", "曲名", "花好月圓夜")
        self.type("e1", "難度", "4")
        self.open()
        self.assertEqual(self.folder_name(self.moon_folder), "花好月圓夜（黃貽鈞）")
        self.assertEqual([(cell.spot.column, cell.notes) for cell in self.reports[0].taken],
                         [("曲名", (TakenNote.FOLDER_RENAMED,)), ("難度", ())])

    def test_a_folder_named_by_a_person_is_left(self):
        self.google.drive.rename_or_move(self.moon_folder, "我的花好月圓")
        self.type("e1", "曲名", "花好月圓夜")
        self.open()
        self.assertEqual((self.folder_name(self.moon_folder), self.reports[0].taken[0].notes), ("我的花好月圓", ()))

    def test_the_piece_folder_and_the_edition_folder(self):
        self.type("e2", "作曲家", "鮑元愷")
        self.type("e2", "版本", "人民音樂版")
        self.open()
        self.assertEqual([self.folder_name(folder) for folder in (self.village_folder, self.first_folder, self.second_folder)],
                         ["山村組曲（鮑元愷）", "人民音樂版", "乙版"])

    def test_a_failure_at_any_step_is_made_up_for_by_opening_again(self):
        reached = 0
        for applied in (False, True):
            for step in range(1, 20):
                with self.subTest(applied=applied, step=step):
                    self.setUp()
                    self.type("e1", "曲名", "花好月圓夜")
                    self.type("e1", "作曲家", "任光")
                    start = self.google.requests
                    self.google.fail_at(start + step, CatalogErrorKind.OFFLINE, applied=applied)
                    try:
                        self.catalog.open_with(lambda: None)
                    except CatalogError:
                        pass
                    if self.google.requests - start < step:
                        break
                    reached += 1
                    self.reopened()
                    self.open()
                    self.assertEqual(self.folder_name(self.moon_folder), "花好月圓夜（任光）")
                    self.assertEqual([record["name"] for record in records(self.google, SHEET_COMPOSERS)], ["黃貽鈞", "任光"])
                    self.assertNotIn(RENAMES_PAGE, [row[1] for row in self.google.sheets.rows(SHEET_PAGE_RECORD)])
                    writes = len(self.google.sheets.writes)
                    self.open()
                    self.assertEqual(len(self.google.sheets.writes), writes)
        # 讀、寫、改名與刪掉記下的那筆都失敗過
        self.assertGreater(reached, 15)

    def test_a_folder_that_cannot_be_renamed_does_not_hold_up_the_others(self):
        self.type("e1", "曲名", "花好月圓夜")
        self.type("e2", "曲名", "山村")
        self.google.fail_at(self.google.requests + 4, CatalogErrorKind.NO_PERMISSION)
        self.assertIs(self.catalog.open_with(lambda: None).folder_error.kind, CatalogErrorKind.NO_PERMISSION)
        self.assertEqual((self.folder_name(self.moon_folder), self.folder_name(self.village_folder)), ("花好月圓（黃貽鈞）", "山村"))
        self.open()
        self.assertEqual(self.folder_name(self.moon_folder), "花好月圓夜（黃貽鈞）")

    def test_a_folder_that_was_not_renamed_yet_gets_the_latest_name(self):
        self.type("e1", "曲名", "花好月圓夜")
        # 列出工作表、讀取、寫入之後改名
        self.google.fail_at(self.google.requests + 4, CatalogErrorKind.OFFLINE)
        opened = self.catalog.open_with(lambda: None)
        self.assertEqual((opened.error, opened.folder_error.kind), (None, CatalogErrorKind.OFFLINE))
        self.assertEqual(self.folder_name(self.moon_folder), "花好月圓（黃貽鈞）")
        self.assertEqual(self.taken(), [("花好月圓夜", "曲名", "花好月圓", "花好月圓夜")])
        self.type("e1", "曲名", "月圓")
        self.open()
        self.assertEqual(self.folder_name(self.moon_folder), "月圓（黃貽鈞）")


class TestBeforeEveryWrite(TakeInTestCase):
    """泠靈每次寫入譜庫之前先收進，寫入看到的是收進之後的內容"""

    def test_a_write_takes_in_what_was_changed_on_the_page(self):
        self.type("e2", "難度", "5")
        self.catalog.update_piece("p1", {"notes": "適合迎新"})
        self.assertEqual((self.record(SHEET_PIECES, "p2")["difficulty_level"], self.record(SHEET_PIECES, "p1")["notes"]),
                         ("5", "適合迎新"))
        self.assertEqual(self.taken(), [("山村組曲", "難度", "", "5")])

    def test_the_program_changing_the_same_cell_leaves_it_undecided(self):
        self.type("e1", "難度", "4")
        self.catalog.update_piece("p1", {"difficulty_level": "5"})
        self.assertEqual((self.record(SHEET_PIECES, "p1")["difficulty_level"], self.shown("e1")["難度"], self.taken()),
                         ("5", "4", []))
        self.open()
        self.assertEqual(self.undecided(), [("花好月圓", UndecidedKind.BOTH_CHANGED)])

    def test_a_write_to_a_row_that_was_just_added_by_taking_in(self):
        self.type("e2", "時長", "8")
        self.catalog.set_piece_duration("p2", 600, "me@example.com")
        durations = [(record["piece_id"], record["seconds"]) for record in records(self.google, SHEET_DURATIONS)]
        self.assertEqual(durations, [("p1", "270"), ("p2", "600")])

    def test_deleting_a_piece_deletes_the_edition_that_was_just_taken_in_too(self):
        add_row(self.google, SHEET_PIECES, id="p3", title="將軍令")
        self.open()
        self.paste_folder("p3", self.google.drive.add_folder("將軍令舊譜"))
        self.catalog.delete_piece("p3")
        self.assertEqual([record["id"] for record in records(self.google, SHEET_EDITIONS)], ["e1", "e2", "e3"])
        self.assertEqual((self.column("曲名"), self.taken()), (["花好月圓", "山村組曲", "山村組曲"], []))

    def test_a_refused_write_takes_nothing_in_and_the_next_one_does(self):
        self.type("e2", "難度", "5")
        with self.assertRaises(CatalogError):
            self.catalog.update_piece("nope", {"notes": "x"})
        self.assertEqual((self.record(SHEET_PIECES, "p2")["difficulty_level"], self.reports), ("", []))
        self.open()
        self.assertEqual(self.taken(), [("山村組曲", "難度", "", "5")])

    def test_a_failed_write_and_a_lost_response_take_it_in_once(self):
        for applied in (False, True):
            with self.subTest(applied=applied):
                self.setUp()
                self.type("e1", "作曲家", "任光")
                self.google.sheets.fail_write(1, CatalogErrorKind.OFFLINE, applied=applied)
                with self.assertRaises(CatalogError):
                    self.catalog.update_piece("p1", {"notes": "一"})
                self.reopened()
                self.catalog.update_piece("p1", {"notes": "一"})
                self.assertEqual([record["name"] for record in records(self.google, SHEET_COMPOSERS)], ["黃貽鈞", "任光"])
                self.assertEqual(self.folder_name(self.moon_folder), "花好月圓（任光）")

    def test_the_usage_limit_starts_over_and_takes_it_in_once(self):
        self.type("e1", "作曲家", "任光")
        self.google.sheets.fail_write(1, CatalogErrorKind.RATE_LIMITED)
        self.catalog.update_piece("p1", {"notes": "一"})
        self.assertEqual([record["name"] for record in records(self.google, SHEET_COMPOSERS)], ["黃貽鈞", "任光"])
        self.assertEqual(len(self.taken()), 1)

    def test_a_new_piece_is_compared_with_the_names_typed_on_the_page(self):
        self.type("e2", "曲名", "將軍令")
        with self.assertRaises(CatalogError) as raised:
            self.catalog.create_place(PendingPlace("將軍令", root_folder_id=self.root), OrchestraType.CHINESE)
        self.assertIs(raised.exception.kind, CatalogErrorKind.INDISTINCT)

    def test_a_new_composer_typed_on_the_page_and_in_the_window_is_added_once(self):
        self.type("e1", "作曲家", "任光")
        rows = self.catalog.new_rows(SHEET_COMPOSERS, [{"name": " 任光"}])
        self.google.sheets.fail_write(1, CatalogErrorKind.OFFLINE, applied=True)
        with self.assertRaises(CatalogError):
            self.catalog.add_rows(rows)
        ids = self.catalog.add_rows(rows)
        self.assertEqual([r["id"] for r in records(self.google, SHEET_COMPOSERS) if r["name"] == "任光"], ids)
        self.assertEqual(self.record(SHEET_PIECES, "p1")["composer_id"], ids[0])

    def test_a_new_edition_is_compared_with_the_names_typed_on_the_page(self):
        self.type("e3", "版本", "丙版")
        with self.assertRaises(CatalogError) as raised:
            self.catalog.create_edition(PendingEdition("p2", EditionFields("丙版"), {}, self.root))
        self.assertIs(raised.exception.kind, CatalogErrorKind.EDITION_NAME)

    def test_saving_a_project_compares_with_what_was_taken_in(self):
        project = Project()
        group = project.add_group("花好月圓", "總譜")
        project.link_group(group, self.catalog.read_place("e1", "", OrchestraType.CHINESE))
        project.set_duration(group, 360)
        self.type("e1", "時長", "5:00")
        outcome = self.catalog.sync_instrumentation(
            place_writes(project), OrchestraType.CHINESE, "me@example.com", WriteSource.SAVE, {},
        )
        self.assertEqual((outcome.written, len(outcome.conflicts)), (False, 1))
        self.assertEqual(self.catalog.piece_detail("p1").duration_seconds, 300)


class TestMovedColumns(TakeInTestCase):
    """欄被移動、插入或刪掉的頁不收也不寫，說明是哪一頁、哪一欄；譜庫其他部分照常"""

    def assert_untouched(self, column: str, found: str, expected: str) -> None:
        """打開與寫入都不動這一頁，通知說明哪一欄不在自己的位置"""
        page = self.google.sheets.rows(SHEET_OVERVIEW)
        pieces = records(self.google, SHEET_PIECES)
        self.open()
        self.assertEqual(records(self.google, SHEET_PIECES), pieces)
        blocked = self.reports[-1].blocked[0]
        self.assertEqual((blocked.page, blocked.column, blocked.found, blocked.expected), (SHEET_OVERVIEW, column, found, expected))
        self.catalog.update_piece("p1", {"notes": "照常寫入"})
        self.catalog.set_header_locale("en")
        self.assertEqual(self.record(SHEET_PIECES, "p1")["notes"], "照常寫入")
        self.assertEqual(self.google.sheets.rows(SHEET_OVERVIEW), page)
        self.assertEqual(self.google.sheets.rows(SHEET_PARTS_PAGE)[0][0], "Title")

    def test_an_inserted_column(self):
        self.google.sheets.insert_column(SHEET_OVERVIEW, 2, "樂譜櫃")
        self.assert_untouched("作曲家", "D", "C")

    def test_a_column_name_in_the_other_language_counts_too(self):
        self.google.sheets.set_cell(SHEET_OVERVIEW, self.google.sheets.cell_of(SHEET_OVERVIEW, "曲種", 1), "Difficulty")
        self.assert_untouched("Difficulty", "K", "L")

    def test_the_last_column_removed(self):
        self.type("e1", "版本備註", "有弓法")
        self.open()
        self.google.sheets.remove_column(SHEET_OVERVIEW, COLUMNS.index("版本備註"))
        self.assert_untouched("版本備註", "", "S")
        self.assertEqual(self.record(SHEET_EDITIONS, "e1")["notes"], "有弓法")

    def test_putting_it_back_brings_everything_up_to_date(self):
        self.google.sheets.insert_column(SHEET_OVERVIEW, 2)
        self.google.sheets.set_cell(SHEET_OVERVIEW, self.google.sheets.cell_of(SHEET_OVERVIEW, "難度", 2), "4")
        self.catalog.update_piece("p1", {"notes": "期間寫的"})
        self.google.sheets.remove_column(SHEET_OVERVIEW, 2)
        self.open()
        self.assertEqual((self.record(SHEET_PIECES, "p1")["difficulty_level"], self.shown("e1")["備註"]), ("4", "期間寫的"))

    def test_a_column_renamed_to_something_unknown_still_works_by_its_place(self):
        self.google.sheets.set_cell(SHEET_OVERVIEW, self.google.sheets.cell_of(SHEET_OVERVIEW, "難度", 2), "4")
        self.google.sheets.set_cell(SHEET_OVERVIEW, self.google.sheets.cell_of(SHEET_OVERVIEW, "難度", 1), "幾級")
        self.open()
        self.assertEqual(self.record(SHEET_PIECES, "p1")["difficulty_level"], "4")


if __name__ == '__main__':
    unittest.main()
