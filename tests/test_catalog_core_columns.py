# -*- coding: utf-8 -*-
"""
譜庫目錄少了工作表或欄、有一頁停了、寫不進去時，譜庫核心不把它當成人清空了，並說得出哪裡有問題；
與看別處有沒有改（look）
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_columns import SheetTrouble, SheetTroubleKind
from core.catalog_constants import (
    COLUMNS_BEFORE_LAYOUTS, NUMBERED_SHEETS, SHEET_CONCERTS, SHEET_DURATIONS, SHEET_LOANS, SHEET_OVERVIEW, SHEET_PERFORMANCES,
    SHEET_PIECES, SHEET_SECTIONS,
)
from core.catalog_errors import CatalogErrorKind
from core.catalog_status import StatusKind, Why
from core.constants import LOCALE_ZH_TW
from services.catalog_core import CatalogCore
from services.file_service import FileService
from services.google_link import RETRY_SECONDS, Remote
from tests.catalog_core_case import GoogleCoreTestCase


class Entries(list):
    """替身的紀錄檔：記下寫了哪幾筆"""

    def record(self, entry):
        """寫一筆"""
        self.append(entry)


class SheetCase(GoogleCoreTestCase):
    """讀過一次的電腦"""

    def setUp(self):
        super().setUp()
        self.log = Entries()

    def computer(self, name: str = "這台", files=None) -> CatalogCore:
        """同 GoogleCoreTestCase，連同紀錄檔與看別處有沒有改"""
        return CatalogCore(
            os.path.join(self.temporary, name, "catalogs", "google"), files or FileService(), LOCALE_ZH_TW,
            Remote(self.connect, self.jobs, self.log, self.released.spreadsheet),
        )

    def read(self, name: str = "這台") -> CatalogCore:
        """打開，全部讀完、抄完"""
        core = self.computer(name)
        core.start()
        self.jobs.finish()
        return core

    def rows(self, core: CatalogCore) -> dict:
        """這台電腦上全部的內容"""
        return core._state.rows

    def everything_on_google(self) -> dict:
        """每張工作表的每一格"""
        return {title: self.sheets.rows(title) for title in self.sheets.tabs()}

    def stays_out(self, core: CatalogCore, *troubles: SheetTrouble) -> None:
        """再讀一次：什麼都沒寫、這台電腦的照舊、說得出少了什麼"""
        kept, before = self.rows(core), self.everything_on_google()
        core.start()
        self.jobs.advance(120)
        self.assertEqual((core.status.kind, core.status.why), (StatusKind.UNREADABLE, Why.LACKING))
        self.assertEqual(core.status.troubles, troubles)
        self.assertEqual(self.rows(core), kept)
        self.assertEqual(self.everything_on_google(), before)


class TestSomethingIsMissing(SheetCase):
    """人刪掉了程式用的工作表或欄"""

    def test_a_sheet_somebody_deleted_does_not_empty_this_computer(self):
        core = self.read()
        filled = [sheet for sheet in NUMBERED_SHEETS if self.rows(core)[sheet]]
        self.assertTrue({SHEET_PERFORMANCES, SHEET_DURATIONS} <= set(filled), filled)
        for sheet in filled:
            with self.subTest(sheet=sheet):
                tabs = dict(self.sheets._tabs)
                self.sheets.delete_tab(sheet)
                self.stays_out(core, SheetTrouble(SheetTroubleKind.LACKS_SHEET, sheet))
                self.sheets._tabs = tabs  # 人從版本記錄找回來了
        core.start()
        self.jobs.finish()
        self.assertEqual((core.status.kind, core.status.troubles), (StatusKind.COMPLETE, ()))

    def test_a_column_somebody_deleted_does_not_empty_this_computer(self):
        core = self.read()
        for sheet, column in ((SHEET_PIECES, 2), (SHEET_PIECES, 0), (SHEET_PERFORMANCES, 3), (SHEET_DURATIONS, 4), (SHEET_SECTIONS, 3)):
            if not self.rows(core)[sheet]:
                continue
            with self.subTest(sheet=sheet, column=column):
                kept = [list(row) for row in self.sheets._tabs[sheet]]
                name = str(kept[0][column])
                self.sheets.remove_column(sheet, column)
                self.stays_out(core, SheetTrouble(SheetTroubleKind.LACKS_COLUMN, sheet, name))
                self.sheets._tabs[sheet] = kept
        core.start()
        self.jobs.finish()
        self.assertIs(core.status.kind, StatusKind.COMPLETE)

    def test_a_computer_that_never_read_it_sees_what_is_missing_from_what_the_catalog_says_about_itself(self):
        """這一版才加的工作表與欄，舊的譜庫本來就沒有；補過之後又不見了才是被人刪掉"""
        self.read()
        tabs = dict(self.sheets._tabs)
        self.sheets.delete_tab(SHEET_LOANS)
        new = self.computer("另一台")
        self.stays_out(new, SheetTrouble(SheetTroubleKind.LACKS_SHEET, SHEET_LOANS))
        self.assertTrue(new.status.never_read)
        self.sheets._tabs = tabs
        self.sheets.remove_column(SHEET_PIECES, len(self.sheets.rows(SHEET_PIECES)[0]) - 1)
        self.stays_out(new, SheetTrouble(SheetTroubleKind.LACKS_COLUMN, SHEET_PIECES, "在哪裡改的"))

    def test_a_catalog_too_old_to_have_a_sheet_gets_it(self):
        self.sheets.delete_tab(SHEET_DURATIONS)
        core = self.read()
        self.assertIs(core.status.kind, StatusKind.COMPLETE)
        self.assertIn(SHEET_DURATIONS, self.sheets.tabs())

    def test_a_sheet_whose_name_row_was_deleted_is_not_read(self):
        core = self.read()
        self.sheets.remove_row(SHEET_PIECES, 1)
        self.stays_out(core, SheetTrouble(SheetTroubleKind.LACKS_COLUMN, SHEET_PIECES, "編號"))


    def test_a_column_deleted_while_reading_does_not_empty_this_computer(self):
        """整理寫好了、內容還沒讀出來時才刪掉的，寫之前那一次核對看不出來"""
        self.read()
        self.google.requests = 0
        self.read()
        for number in range(1, self.google.requests + 1):
            with self.subTest(number=number):
                self.setUp()
                core = self.read()
                kept = self.rows(core)[SHEET_PIECES]
                self.google.before_request(self.google.requests + number, lambda: self.sheets.remove_column(SHEET_PIECES, 2))
                core.start()
                self.jobs.finish()
                self.assertEqual(self.rows(core)[SHEET_PIECES], kept)

    def test_a_column_somebody_renamed_goes_on(self):
        core = self.read()
        kept = self.rows(core)
        self.sheets.set_cell(SHEET_PIECES, "A1", "代號")
        self.sheets.set_cell(SHEET_PERFORMANCES, self.sheets.cell_of(SHEET_PERFORMANCES, "場地", 1), "在哪裡")
        core.start()
        self.jobs.finish()
        self.assertEqual((core.status.kind, self.rows(core)), (StatusKind.COMPLETE, kept))
        self.assertEqual(self.sheets.rows(SHEET_PIECES)[0][:3], ["代號", "作曲家編號", "曲名"])


class TestColumnsPeopleAdded(SheetCase):
    """人在程式用的工作表右邊自己加了欄"""

    def test_a_column_added_to_any_sheet_does_not_stop_the_catalog(self):
        for sheet in COLUMNS_BEFORE_LAYOUTS:
            with self.subTest(sheet=sheet):
                self.setUp()
                self.sheets.insert_column(sheet, len(self.sheets.rows(sheet)[0]), "館藏位置")
                self.sheets.set_cell(sheet, self.sheets.cell_of(sheet, "館藏位置", 2), "二樓櫃子")
                core = self.read()
                self.assertEqual((core.status.kind, core.status.troubles), (StatusKind.COMPLETE, ()))
                self.assertEqual(self.sheets.rows(sheet)[1][-1], "二樓櫃子")

    def test_their_words_stay_and_are_not_read_as_a_new_column(self):
        end = len(self.sheets.rows(SHEET_PIECES)[0])
        self.sheets.insert_column(SHEET_PIECES, end, "館藏位置")
        self.sheets.set_cell(SHEET_PIECES, self.sheets.cell_of(SHEET_PIECES, "館藏位置", 2), "二樓櫃子")
        core = self.read()
        self.assertIs(core.status.kind, StatusKind.COMPLETE)
        header, first = self.sheets.rows(SHEET_PIECES)[:2]
        self.assertEqual((header[-1], first[len(header) - 1]), ("館藏位置", "二樓櫃子"))
        self.assertEqual(header[end], "體裁")
        self.assertNotIn("二樓櫃子", [value for row in self.rows(core)[SHEET_PIECES].values() for value in row.values()])
        before = self.everything_on_google()
        self.read()
        self.assertEqual(self.everything_on_google(), before)

    def test_their_words_are_not_read_as_a_new_column_while_nothing_can_be_written(self):
        self.sheets.insert_column(SHEET_PIECES, len(self.sheets.rows(SHEET_PIECES)[0]), "館藏位置")
        self.sheets.set_cell(SHEET_PIECES, self.sheets.cell_of(SHEET_PIECES, "館藏位置", 2), "二樓櫃子")
        self.sheets.fail_write(1, CatalogErrorKind.NO_PERMISSION)
        core = self.computer()
        core.start()
        self.jobs.finish()
        self.assertNotIn("二樓櫃子", [value for row in self.rows(core)[SHEET_PIECES].values() for value in row.values()])

    def test_a_sheet_without_room_on_the_right_is_made_wider_first(self):
        for sheet in (SHEET_PIECES, SHEET_PERFORMANCES):
            self.sheets._widths[sheet] = len(self.sheets.rows(sheet)[0])  # 人把右邊空白的欄都刪掉了
        core = self.read()
        self.assertEqual((core.status.kind, core.status.troubles), (StatusKind.COMPLETE, ()))
        self.assertEqual(self.sheets.rows(SHEET_PIECES)[0][-1], "在哪裡改的")


class TestNotWritten(SheetCase):
    """讀得到，但有地方寫不進去或停了"""

    def test_an_account_that_can_only_look_is_told_so_and_everything_is_here(self):
        for number in range(1, 5):
            self.sheets.fail_write(number, CatalogErrorKind.NO_PERMISSION)
        core = self.computer()
        core.start()
        self.jobs.advance(120)
        self.assertEqual((core.status.kind, core.status.troubles), (
            StatusKind.NOT_UPDATED, (SheetTrouble(SheetTroubleKind.READ_ONLY),),
        ))
        self.assertTrue(self.rows(core)[SHEET_PIECES])
        self.assertTrue(any(entry.action == "補上編號與缺的頁" for entry in self.log), self.log)

    def test_a_write_that_fails_once_is_tried_again_and_no_longer_said(self):
        self.sheets.fail_write(1, CatalogErrorKind.OTHER)
        core = self.computer()
        core.start()
        self.jobs.finish()
        self.assertEqual((core.status.kind, core.status.troubles), (
            StatusKind.NOT_UPDATED, (SheetTrouble(SheetTroubleKind.UNWRITTEN),),
        ))
        self.jobs.advance(60)
        self.assertEqual((core.status.kind, core.status.troubles), (StatusKind.COMPLETE, ()))
        self.assertIn(SHEET_CONCERTS, self.sheets.tabs())

    def test_a_page_whose_columns_were_moved_is_said_with_where_they_are(self):
        core = self.read()
        rows = self.sheets._tabs[SHEET_OVERVIEW]
        for row in rows:
            row += [""] * (3 - len(row))
            row[0], row[2] = row[2], row[0]
        core.start()
        self.jobs.finish()
        self.assertEqual((core.status.kind, core.status.troubles), (
            StatusKind.NOT_UPDATED, (SheetTrouble(SheetTroubleKind.PAGE_MOVED, SHEET_OVERVIEW, "作曲家", "A", "C"),),
        ))


    def test_a_page_the_program_trips_over_is_said_and_written_down(self):
        with mock.patch("services.catalog_writer.take_in_page", side_effect=ZeroDivisionError("oops")):
            core = self.read()
        self.assertIs(core.status.kind, StatusKind.NOT_UPDATED)
        self.assertEqual({trouble.kind for trouble in core.status.troubles}, {SheetTroubleKind.PAGE_FAILED})
        self.assertTrue(any("ZeroDivisionError" in entry.message for entry in self.log), self.log)


class TestContentThatIsNotAnMd5(SheetCase):
    """內容指紋那一欄來自試算表，人改得到"""

    def test_never_points_outside_the_folder_of_the_catalog(self):
        core = self.read()
        for name in ("../../../secret", "catalog", "A" * 32, "a" * 31, ""):
            with self.subTest(name=name):
                path = os.path.join(self.temporary, "這台", "catalogs", "google", "files", name[:2], name + ".pdf")
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as f:
                    f.write(b"%PDF-1.4 secret")
                self.assertEqual(core.score_path(name), "")


class TestLooking(SheetCase):
    """看別處有沒有改"""

    def test_asks_once_and_reads_only_when_somebody_changed_it(self):
        core = self.read()
        kinds = []
        core.subscribe_status(lambda: kinds.append(core.status.kind))
        requests = self.google.requests
        core.look()
        self.jobs.finish()
        self.assertEqual(self.google.requests, requests + 1)
        self.sheets.append_by_another_computer(SHEET_PIECES, ["9999999a", "", "望鄉"])
        self.google.drive.change_at(self.released.spreadsheet, "2099-01-01T00:00:00Z")
        core.look()
        self.jobs.finish()
        self.assertIn("望鄉", [entry.title for entry in core.view.pieces])
        self.assertEqual(set(kinds), {StatusKind.COMPLETE})

    def test_a_look_that_lost_the_connection_is_made_again(self):
        core = self.read()
        self.sheets.append_by_another_computer(SHEET_PIECES, ["9999999a", "", "望鄉"])
        self.google.drive.change_at(self.released.spreadsheet, "2099-01-01T00:00:00Z")
        requests, kinds = self.google.requests, []
        self.google.fail_next(CatalogErrorKind.OFFLINE, 2)
        core.look()
        self.jobs.finish()
        core.subscribe_status(lambda: kinds.append(core.status.kind))
        self.assertIs(core.status.kind, StatusKind.OFFLINE)
        self.jobs.advance(RETRY_SECONDS[0])
        self.assertEqual((self.google.requests, core.status.kind), (requests + 2, StatusKind.OFFLINE))
        self.assertEqual(set(kinds), {StatusKind.OFFLINE})  # 還沒問到之前不說已下載
        self.jobs.advance(RETRY_SECONDS[1])
        self.assertIs(core.status.kind, StatusKind.COMPLETE)
        self.assertIn("望鄉", [entry.title for entry in core.view.pieces])

    def test_a_look_that_finds_nothing_new_starts_the_waiting_over(self):
        core = self.read()
        for _time in range(2):
            self.google.fail_next(CatalogErrorKind.OFFLINE)
            core.look()
            self.jobs.finish()
            self.jobs.advance(RETRY_SECONDS[0])  # 每一次都是第一次斷線，等一樣久
            self.assertIs(core.status.kind, StatusKind.COMPLETE)

    def test_scores_that_did_not_come_down_stay_listed(self):
        gone = next(file for file in self.google.drive.everything() if file.name.endswith(".pdf"))
        self.google.drive.corrupt_downloads(gone.id)
        core = self.read()
        lacking, fetched = core.status.lacking, len(self.google.drive.downloaded)
        self.assertEqual(len(lacking), 1)
        core.look()
        self.jobs.finish()
        self.assertEqual((core.status.lacking, len(self.google.drive.downloaded)), (lacking, fetched))

    def test_does_nothing_before_starting_or_while_offline(self):
        core = self.computer()
        core.look()
        self.jobs.finish()
        self.assertEqual(self.google.requests, 0)
        self.google.fail_at(1, CatalogErrorKind.OFFLINE)
        core.start()
        self.jobs.finish()
        core.look()
        self.jobs.finish()
        self.assertEqual((self.google.requests, core.status.kind), (1, StatusKind.OFFLINE))


if __name__ == "__main__":
    unittest.main()
