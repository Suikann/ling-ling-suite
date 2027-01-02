# -*- coding: utf-8 -*-
"""
譜庫核心把這台電腦改的送到 Google：不必按儲存、沒網路也能改，每一種失敗、當掉與兩台電腦同時改之後，兩邊一致、沒有重複
"""
import hashlib
import itertools
import os
import shutil
import sys
import tempfile
import unittest
from dataclasses import replace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_columns import SheetTroubleKind
from core.catalog_constants import (
    CORE_SHEETS, SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_OVERVIEW, SHEET_PARTS, SHEET_PIECES, STAMPS,
)
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_state import CatalogState, packed, unpacked
from core.catalog_status import StatusKind, Why
from services.catalog_sending import LONGEST_SECONDS, QUIET_SECONDS
from services.file_service import FileService
from services.local_catalog import LocalCatalog
from tests.catalog_core_case import GoogleCoreTestCase, add_places, read_as_one, score_folder
from tests.failing_writes import Crash, CrashingWrites, FailingWrites
from tests.stocked_catalog import Stocked, StockedMovement, stock
from tests.synthetic_pdfs import numbered_pdf

# 每一種會中斷一個請求的原因
FAILURES = (CatalogErrorKind.OFFLINE, CatalogErrorKind.SIGN_IN, CatalogErrorKind.RATE_LIMITED, CatalogErrorKind.OTHER)


class SendingTestCase(GoogleCoreTestCase):
    """已經選了譜庫、讀好了的電腦"""

    def spring_wind(self) -> str:
        """使用者的電腦上的一首《將進酒》：總譜、梆笛、二胡"""
        return self.folder("將進酒", "00-將進酒-總譜.pdf", "01-將進酒-梆笛.pdf", "02-將進酒-二胡.pdf")

    def drive_files(self, title: str = "將進酒") -> list:
        """Drive 上檔名有這首的檔在哪裡、是什麼內容，連同資料夾"""
        return sorted(
            (self.drive_path(file.id), file.md5) for file in self.google.drive.everything()
            if title in file.name and not self.google.drive.is_trashed(file.id)
        )

    def times_uploaded(self, title: str = "將進酒") -> set:
        """Drive 上這首的每一份各傳過幾次內容，不重複地列"""
        return {len(self.google.drive.revisions(file.id)) for file in self.google.drive.everything() if title in file.name and file.md5}

    def what_google_has(self) -> dict:
        """譜庫目錄每張工作表的每一列，不含編號、Drive 的 ID 與什麼時候改的；依內容排

        寫了內容指紋的都跟 Drive 上的一樣；舊的泠靈沒有寫，換了又改回來的才會寫上，所以不列。
        """
        for row in self.rows_of(SHEET_PARTS):
            if row["md5"] and row["drive_file_id"]:
                self.assertEqual(self.google.drive.file(row["drive_file_id"]).md5, row["md5"])
        hidden = {
            "id", "piece_id", "edition_id", "active_edition_id", "composer_id", "concert_id", "drive_file_id", "drive_folder_id", "movement_folders", "md5",
            *STAMPS,
        }
        return {sheet: sorted(
            tuple((key, value) for key, value in row.items() if value and key not in hidden) for row in self.rows_of(sheet)
        ) for sheet in CORE_SHEETS}


class TestImportReachesGoogle(SendingTestCase):
    """匯入之後什麼都不按"""

    def test_an_import_ends_up_in_the_sheets_and_on_drive(self):
        core = self.started()
        piece_id = self.import_into(core, self.spring_wind())
        self.jobs.advance(30)
        self.assertEqual((core.status.kind, core.status.unsent), (StatusKind.COMPLETE, 0))
        self.assertEqual([path for path, _md5 in self.drive_files()], [
            "樂譜/將進酒", "樂譜/將進酒/00-將進酒-總譜.pdf", "樂譜/將進酒/01-將進酒-梆笛.pdf", "樂譜/將進酒/02-將進酒-二胡.pdf",
        ])
        parts = [row for row in self.rows_of(SHEET_PARTS) if row["file_name"].endswith(("將進酒-總譜.pdf", "將進酒-梆笛.pdf", "將進酒-二胡.pdf"))]
        self.assertEqual([(row["instrument_name"], self.google.drive.file(row["drive_file_id"]).md5 == row["md5"]) for row in parts], [
            ("", True), ("梆笛", True), ("二胡", True),
        ])
        edition = self.row_of(SHEET_EDITIONS, piece_id=piece_id)
        self.assertEqual(self.drive_path(edition["drive_folder_id"]), "樂譜/將進酒")
        self.assertIn("將進酒", [cell for row in self.sheets.rows(SHEET_OVERVIEW)[1:] for cell in row[:2]])
        self.assert_same_as_google(core)

    def test_the_folder_and_the_names_say_who_wrote_it_and_number_every_voice(self):
        core = self.started()
        folder = self.folder("將進酒", "01-將進酒-梆笛.pdf", "02-將進酒-高胡.pdf", "03-將進酒-二胡.pdf")
        chosen = read_as_one(core, [folder]).chosen()
        voices = tuple(replace(voice, path="") if voice.name == "高胡" else voice for voice in chosen.voices)
        core.import_piece(replace(chosen, composer="王甫建", voices=voices))
        self.jobs.advance(30)
        self.assertEqual([path for path, _md5 in self.drive_files()], ["樂譜/將進酒（王甫建）", *(
            f"樂譜/將進酒（王甫建）/{name}" for name in ("01-將進酒-梆笛.pdf", "03-將進酒-二胡.pdf")
        )])

    def test_the_rows_do_not_wait_for_the_files(self):
        core = self.started()
        self.google.drive.fail_upload(1, CatalogErrorKind.OTHER)
        self.import_into(core, self.spring_wind())
        self.jobs.advance(QUIET_SECONDS - 0.1)
        self.assertNotIn("將進酒", str(self.sheets.rows(SHEET_PIECES)))
        self.jobs.advance(0.1)
        self.assertIn("將進酒", str(self.sheets.rows(SHEET_PIECES)))

    def test_another_computer_gets_the_piece_and_its_scores(self):
        here, there = self.started("甲"), self.started("乙")
        self.import_into(here, self.spring_wind())
        self.jobs.advance(30)
        there.look()
        self.jobs.advance(30)
        self.assertEqual(self.shown(there), self.shown(here))
        self.assertNotIn(None, [data for (title, _voice), data in self.everything(there).items() if title == "將進酒"])
        self.assertEqual((there.status.kind, there.status.unsent), (StatusKind.COMPLETE, 0))

    def test_movements_and_a_second_edition_get_their_own_folders(self):
        folder = os.path.join(self.temporary, "這台", "catalogs", "google")
        stock(folder, Stocked("水鄉", "盧亮輝", movements=(StockedMovement("1", "晨", ("梆笛",)), StockedMovement("2", "", ("二胡",)))))
        self.give_every_part_a_file(folder)
        core = self.started()
        self.assertEqual([path for path, _md5 in self.drive_files("水鄉") + self.drive_files("晨")], [
            "樂譜/水鄉（盧亮輝）", "樂譜/水鄉（盧亮輝）/Ⅱ/00-水鄉 Ⅱ-總譜.pdf", "樂譜/水鄉（盧亮輝）/Ⅱ/01-水鄉 Ⅱ-二胡.pdf",
            "樂譜/水鄉（盧亮輝）/Ⅰ 晨", "樂譜/水鄉（盧亮輝）/Ⅰ 晨/00-晨-總譜.pdf", "樂譜/水鄉（盧亮輝）/Ⅰ 晨/01-晨-梆笛.pdf",
        ])
        self.assertIs(core.status.kind, StatusKind.COMPLETE)

    def give_every_part_a_file(self, folder: str):
        """stock 寫的譜庫只記著內容，替每一份補上真的檔"""
        store, files = LocalCatalog(folder, FileService()), FileService()
        state = unpacked(files.read_json(os.path.join(folder, "catalog.json")))
        parts = {}
        for number, (part_id, row) in enumerate(state.rows[SHEET_PARTS].items()):
            path = numbered_pdf(os.path.join(self.outside, f"{number}.pdf"), f"part {number}")
            parts[part_id] = {**row, "md5": store.keep(path).md5}
        store.save(CatalogState(state.locale, {**state.rows, SHEET_PARTS: parts}))


class TestWhenItSends(SendingTestCase):
    """停手才送，一直改也不會一直等"""

    def setUp(self):
        super().setUp()
        self.core = self.started()
        self.piece = self.core.view.pieces[0].id
        self.edit(self.core, SHEET_PIECES, self.piece, notes="先送過一次")
        self.jobs.advance(30)
        self.requests = self.google.sheets_requests

    def sent(self) -> str:
        """Google 上那首的備註"""
        return self.row_of(SHEET_PIECES, id=self.piece)["notes"]

    def test_it_sends_once_a_moment_after_the_last_change(self):
        for number in range(3):
            self.edit(self.core, SHEET_PIECES, self.piece, notes=f"第 {number} 次")
            self.jobs.advance(QUIET_SECONDS - 1)
        self.assertEqual((self.sent(), self.google.sheets_requests), ("先送過一次", self.requests))
        self.assertEqual((self.core.status.kind, self.core.status.unsent), (StatusKind.UPLOADING, 1))
        self.jobs.advance(1)
        self.assertEqual((self.sent(), self.google.sheets_requests), ("第 2 次", self.requests + 3))
        self.assertEqual((self.core.status.kind, self.core.status.unsent), (StatusKind.COMPLETE, 0))
        self.jobs.advance(3600)
        self.assertEqual(self.google.sheets_requests, self.requests + 3)

    def test_changing_all_the_time_sends_every_ten_seconds(self):
        reads, times = self.google.sheets_requests, []
        for number in range(100):
            self.edit(self.core, SHEET_PIECES, self.piece, notes=f"第 {number} 次")
            before = self.sent()
            self.jobs.advance(0.6)
            if self.sent() != before:
                times.append(number)
        self.assertLessEqual(self.google.sheets_requests - reads, 60 // LONGEST_SECONDS * 3)
        self.assertEqual(len(times), 60 // LONGEST_SECONDS - 1)
        self.jobs.advance(QUIET_SECONDS)
        self.assertEqual(self.sent(), "第 99 次")

    def test_changing_back_sends_nothing(self):
        self.edit(self.core, SHEET_PIECES, self.piece, notes="打錯")
        self.edit(self.core, SHEET_PIECES, self.piece, notes="先送過一次")
        self.jobs.advance(60)
        self.assertEqual((self.google.sheets_requests, self.core.status.unsent), (self.requests, 0))

    def test_what_is_typed_while_it_is_sending_stays_and_goes_next(self):
        self.edit(self.core, SHEET_PIECES, self.piece, notes="先打的")
        writes = self.google.requests + 3
        self.google.before_request(writes, lambda: self.edit(self.core, SHEET_PIECES, self.piece, notes="送的時候打的"))
        self.jobs.advance(QUIET_SECONDS)
        self.assertEqual((self.sent(), self.kept(self.core).rows[SHEET_PIECES][self.piece]["notes"]), ("先打的", "送的時候打的"))
        self.jobs.advance(QUIET_SECONDS)
        self.assertEqual((self.sent(), self.core.status.to_choose), ("送的時候打的", 0))

    def test_it_says_when_and_where_it_was_changed(self):
        self.edit(self.core, SHEET_PIECES, self.piece, notes="改了")
        self.jobs.advance(QUIET_SECONDS)
        row = self.row_of(SHEET_PIECES, id=self.piece)
        self.assertEqual((row["changed_by"], row["changed_at"][:11], row["changed_at"][-6:]), ("這台", "2026-12-11T", "+08:00"))


class TestOffline(SendingTestCase):
    """沒網路、登入過期、關掉再開"""

    def test_what_was_done_offline_is_sent_once_connected(self):
        core = self.started()
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=500)
        self.import_into(core, self.spring_wind())
        self.jobs.advance(60)
        self.assertEqual((core.status.kind, core.status.unsent), (StatusKind.OFFLINE, 4))
        self.assertEqual(len([data for (title, _voice), data in self.everything(core).items() if title == "將進酒" and data]), 3)
        self.google.stop_failing()
        self.jobs.advance(60)
        self.assertEqual((core.status.kind, core.status.unsent, len(self.drive_files())), (StatusKind.COMPLETE, 0, 4))
        self.assert_same_as_google(core)

    def test_an_expired_sign_in_keeps_everything_and_sends_after_signing_in(self):
        core = self.started()
        self.google.fail_next(CatalogErrorKind.SIGN_IN)
        self.import_into(core, self.spring_wind())
        self.jobs.advance(60)
        self.assertEqual((core.status.kind, core.status.unsent), (StatusKind.EXPIRED, 4))
        self.assertEqual(self.drive_files(), [])
        core.start()
        self.jobs.advance(60)
        self.assertEqual((core.status.kind, core.status.unsent, len(self.drive_files())), (StatusKind.COMPLETE, 0, 4))

    def test_closing_before_it_is_sent_goes_on_the_next_time(self):
        core = self.started()
        self.import_into(core, self.spring_wind())
        self.jobs.step()
        core.stop()
        self.jobs.advance(60)
        self.assertEqual([path for path, _md5 in self.drive_files()], ["樂譜/將進酒"], "只來得及建資料夾")
        again = self.computer()
        self.assertEqual(again.status.unsent, 4)
        again.start()
        self.jobs.advance(60)
        self.assertEqual((again.status.kind, len(self.drive_files())), (StatusKind.COMPLETE, 4))
        self.assert_same_as_google(again)

    def test_a_catalog_from_before_there_was_sending_is_read_and_sent(self):
        core = self.started()
        core.stop()
        self.import_into(core, self.spring_wind())
        path = os.path.join(self.temporary, "這台", "catalogs", "google", "catalog.json")
        old = packed(self.kept(core))
        for key in ("uploads", "folders", "sent", "known_on_drive"):
            del old[key]
        core._files.write_json_atomic(path, old)
        again = self.started()
        self.assertEqual((again.status.kind, len(self.drive_files())), (StatusKind.COMPLETE, 4))

    def test_sending_does_not_wait_when_asked_to_hurry(self):
        core = self.started()
        self.import_into(core, self.spring_wind())
        core.send_now()
        self.jobs.finish()
        core.send_now()
        self.jobs.finish()
        self.assertEqual((core.status.kind, core.status.unsent), (StatusKind.COMPLETE, 0))


class OverAndOverTestCase(SendingTestCase):
    """同一件事從頭做很多次，每次都是同一份檔"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.given = tempfile.mkdtemp()
        cls.addClassCleanup(shutil.rmtree, cls.given, True)
        cls.song = score_folder(cls.given, "將進酒", "00-將進酒-總譜.pdf", "01-將進酒-梆笛.pdf", "02-將進酒-二胡.pdf")
        cls.scores = [numbered_pdf(os.path.join(cls.given, f"{text}.pdf"), text) for text in ("換上去的", "又換的")]

    def start_over(self):
        """這台電腦與 Google 都換成新的"""
        shutil.rmtree(self.temporary, ignore_errors=True)
        self.setUp()


class TestEveryFailure(OverAndOverTestCase):
    """每一個請求各失敗一次，每一種原因，沒生效與回應沒收到各一次"""

    def sent_import(self, fail=None, reopen: bool = False):
        """從頭來一次：匯入一首、改一格，送完

        Args:
            fail: 匯入之前對假 Google 做什麼
            reopen: 失敗之後關掉再開
        """
        self.start_over()
        core = self.started()
        before = self.google.requests
        if fail:
            fail(before)
        piece = core.view.pieces[0].id
        self.edit(core, SHEET_PIECES, piece, notes="一起送的")
        self.import_into(core, self.song)
        self.jobs.advance(5)
        self.edit(core, SHEET_PIECES, piece, notes="又改了")
        if reopen:
            core.stop()
            core = self.computer()
            core.start()
        for _wait in range(6):
            self.jobs.advance(60)
            if core.status.kind is StatusKind.EXPIRED:
                core.start()  # 人重新登入了
        return core, before

    def test_whichever_request_fails_both_sides_end_up_the_same(self):
        for reopen in (False, True):
            core, before = self.sent_import(reopen=reopen)
            requests = self.google.requests - before
            google, drive, shown = self.what_google_has(), self.drive_files(), self.shown(core)
            self.assertEqual(len(drive), 4)
            self.assertGreater(requests, 12)
            for kind in FAILURES:
                for applied in (False, True):
                    for number in range(1, requests + 1):
                        with self.subTest(kind=kind, applied=applied, number=number, reopen=reopen):
                            core, _before = self.sent_import(
                                lambda first: self.google.fail_at(first + number, kind, applied=applied), reopen,
                            )
                            self.assertEqual(self.google._failures, {}, "真的輪到這一次失敗了")
                            self.assertEqual((core.status.kind, core.status.unsent, core.status.to_choose), (StatusKind.COMPLETE, 0, 0))
                            self.assertEqual(self.drive_files(), drive)
                            self.assertEqual(self.times_uploaded(), {1}, "已傳的不重傳")
                            self.assertEqual(self.what_google_has(), google)
                            self.assertEqual(self.shown(core), shown)
                            self.assert_same_as_google(core)


    def taken_back(self, fail=None):
        """從頭來一次：換譜、刪聲部、改一格，送了又都改回去；再換一份、送到一半刪掉那個聲部

        Args:
            fail: 動手之前對假 Google 做什麼
        """
        self.start_over()
        core = self.started()
        before = self.google.requests
        if fail:
            fail(before)
        rows = self.kept(core).rows
        replaced, removed, dropped = (rows[SHEET_PARTS][part_id] for part_id in list(rows[SHEET_PARTS])[-3:])
        piece = core.view.pieces[0].id
        self.replace_score(core, replaced["id"], self.scores[0])
        self.remove(core, (SHEET_PARTS, removed["id"]))
        self.edit(core, SHEET_PIECES, piece, notes="打錯")
        self.jobs.advance(QUIET_SECONDS)
        self.edit(core, SHEET_PARTS, replaced["id"], md5=replaced["md5"])
        self.put_back(core, (SHEET_PARTS, removed))
        self.edit(core, SHEET_PIECES, piece, notes=rows[SHEET_PIECES][piece]["notes"])
        self.replace_score(core, dropped["id"], self.scores[1])
        self.jobs.finish()
        self.remove(core, (SHEET_PARTS, dropped["id"]))
        for _wait in range(6):
            self.jobs.advance(60)
            if core.status.kind is StatusKind.EXPIRED:
                core.start()  # 人重新登入了
        self.google.drive.trash(dropped["drive_file_id"])  # 刪掉的時候最後那一份傳了沒有都對，不比
        return core, before

    def test_a_request_that_did_nothing_what_was_put_back_is_back_and_what_was_deleted_is_gone(self):
        self.check_taken_back(applied=False)

    def test_a_request_without_an_answer_what_was_put_back_is_back_and_what_was_deleted_is_gone(self):
        self.check_taken_back(applied=True)

    def check_taken_back(self, applied: bool):
        """每一個請求各失敗一次；分成兩份讓不同的行程跑

        Args:
            applied: 生效了、只是回應沒收到；False 是沒生效
        """
        core, before = self.taken_back()
        requests, google, shown, scores = self.google.requests - before, self.what_google_has(), self.shown(core), self.drive_files("")
        self.assertGreater(requests, 12)
        for kind in FAILURES:
            for number in range(1, requests + 1):
                with self.subTest(kind=kind, number=number):
                    core, _before = self.taken_back(lambda first: self.google.fail_at(first + number, kind, applied=applied))
                    self.assertEqual((core.status.kind, core.status.unsent, core.status.to_choose), (StatusKind.COMPLETE, 0, 0))
                    self.assertEqual((self.what_google_has(), self.shown(core), self.drive_files("")), (google, shown, scores))
                    self.assert_same_as_google(core)


class TestEveryCrash(OverAndOverTestCase):
    """寫到第幾步當掉都一樣，再開就接著送"""

    def test_whichever_write_it_dies_in_it_goes_on_the_next_time(self):
        core = self.started()
        self.someone_else_types()
        self.import_into(core, self.song)
        self.jobs.advance(60)
        google, drive = self.what_google_has(), self.drive_files()
        steps = 0
        for step in range(1, 300):
            self.start_over()
            self.started().stop()
            files = CrashingWrites(step)
            with self.subTest(step=step):
                crashing = self.computer(files=files)
                try:
                    crashing.start()
                    self.jobs.advance(20)
                    self.someone_else_types()
                    self.import_into(crashing, self.song)
                    self.jobs.advance(60)
                except Crash:
                    steps += 1
                crashing.stop()
                self.jobs.close()
                self.jobs.closed = False  # 程式結束了：排著的都不做
                self.someone_else_types()
                again = self.started()
                if not any(entry.title == "將進酒" for entry in again.view.pieces):
                    self.import_into(again, self.song)
                    self.jobs.advance(60)
                self.assertEqual((again.status.kind, again.status.unsent, again.status.to_choose), (StatusKind.COMPLETE, 0, 0))
                self.assertEqual((self.drive_files(), self.what_google_has()), (drive, google))
                self.assert_same_as_google(again)
            if not files.crashed:
                break
        self.assertGreater(steps, 30)

    def test_whichever_write_it_dies_in_a_replaced_score_is_the_same_everywhere(self):
        steps = 0
        for step in range(1, 100):
            self.start_over()
            core = self.started()
            part = next(row for row in self.kept(core).rows[SHEET_PARTS].values() if row["drive_file_id"])
            core.stop()
            files, replaced = CrashingWrites(step), ""
            with self.subTest(step=step):
                crashing = self.computer(files=files)
                try:
                    crashing.start()
                    self.jobs.advance(20)
                    replaced = self.replace_score(crashing, part["id"], self.scores[0])
                    self.jobs.advance(60)
                except Crash:
                    steps += 1
                crashing.stop()
                self.jobs.close()
                self.jobs.closed = False
                again = self.started()
                here, file = self.kept(again).rows[SHEET_PARTS][part["id"]], self.google.drive.file(part["drive_file_id"])
                self.assertIn(here["md5"], (replaced,) if replaced else (part["md5"], file.md5), "換好了才當掉的一定還在")
                self.assertEqual((again.status.kind, again.status.unsent, again.status.to_choose), (StatusKind.COMPLETE, 0, 0))
                self.assertEqual((file.md5, here["drive_file_id"]), (here["md5"], part["drive_file_id"]))
                self.assertLessEqual(len(self.google.drive.revisions(file.id)), 2, "傳上去了的不重傳")
                self.assert_same_as_google(again)
            if not files.crashed:
                break
        self.assertGreater(steps, 8)

    def someone_else_types(self):
        """另一台電腦改了一首的備註"""
        self.sheets.set_cell(SHEET_PIECES, self.sheets.cell_of(SHEET_PIECES, "備註", 2), "別台改的")


def failing_upload(drive, md5: str, name: str = "upload"):
    """drive 的 upload（或 update_content）換成：傳這個內容時 Google 沒有照平常回應，其他的照常；md5 是空字串時每一份都失敗"""
    real = getattr(drive, name)

    def upload(*given):
        """看是哪一份"""
        content = next(each for each in given if isinstance(each, bytes))
        if md5 in ("", hashlib.md5(content).hexdigest()):
            raise CatalogError(CatalogErrorKind.OTHER, "500")
        return real(*given)
    return upload


class TestTwoComputers(SendingTestCase):
    """兩台電腦接同一個譜庫"""

    def setUp(self):
        super().setUp()
        self.here, self.there = self.started("甲"), self.started("乙")
        self.piece = self.here.view.pieces[0].id

    def notes(self, core, key: str = "notes") -> str:
        """那首在一台電腦上的一格"""
        return self.kept(core).rows[SHEET_PIECES][self.piece][key]

    def test_different_cells_of_the_same_row_both_count(self):
        self.edit(self.here, SHEET_PIECES, self.piece, notes="甲改的")
        self.edit(self.there, SHEET_PIECES, self.piece, genre="乙改的")
        self.jobs.advance(30)
        self.here.look()
        self.jobs.advance(30)
        for core in (self.here, self.there):
            self.assertEqual((self.notes(core), self.notes(core, "genre")), ("甲改的", "乙改的"))
            self.assertEqual((core.status.kind, core.status.unsent, core.status.to_choose), (StatusKind.COMPLETE, 0, 0))
            self.assert_same_as_google(core)

    def test_the_same_cell_is_not_overwritten_by_either(self):
        self.edit(self.here, SHEET_PIECES, self.piece, notes="甲改的")
        self.edit(self.there, SHEET_PIECES, self.piece, notes="乙改的", genre="合奏曲")
        self.jobs.advance(30)
        self.here.look()
        self.jobs.advance(30)
        self.assertEqual(self.row_of(SHEET_PIECES, id=self.piece)["notes"], "甲改的")
        self.assertEqual((self.notes(self.there), self.there.status.to_choose, self.there.status.unsent), ("乙改的", 1, 0))
        self.assertEqual((self.there.status.kind, self.there.status.can_retry), (StatusKind.UNDECIDED, False))
        self.assertEqual((self.notes(self.here), self.notes(self.here, "genre")), ("甲改的", "合奏曲"))
        requests = self.google.sheets_requests
        self.jobs.advance(3600)
        self.assertEqual(self.google.sheets_requests, requests, "等人選的時候不一直送")
        again = self.started("乙")
        self.assertEqual((self.notes(again), again.status.to_choose), ("乙改的", 1), "關掉再開照樣比得出來")

    def test_a_composer_both_added_offline_is_only_there_once(self):
        for core, title in ((self.here, "將進酒"), (self.there, "月兒高")):
            chosen = read_as_one(core, [self.folder(title, f"{title}-梆笛.pdf")]).chosen()
            core.import_piece(replace(chosen, composer="王甫建"))
        self.jobs.advance(60)
        self.here.look()
        self.jobs.advance(60)
        self.assertEqual([row["name"] for row in self.rows_of(SHEET_COMPOSERS)].count("王甫建"), 1)
        composer = self.row_of(SHEET_COMPOSERS, name="王甫建")["id"]
        self.assertEqual([row["title"] for row in self.rows_of(SHEET_PIECES) if row["composer_id"] == composer], ["將進酒", "月兒高"])
        for core in (self.here, self.there):
            self.assert_same_as_google(core)

    def test_a_score_someone_else_is_still_uploading_is_left_to_them(self):
        folder = self.spring_wind()
        self.import_into(self.there, folder)
        self.jobs.advance(60)
        self.google.drive.upload = failing_upload(self.google.drive, "")
        shutil.copy(os.path.join(folder, "01-將進酒-梆笛.pdf"), os.path.join(self.outside, "一樣的-梆笛.pdf"))
        self.import_into(self.here, os.path.join(self.outside, "一樣的-梆笛.pdf"))
        self.jobs.advance(60)
        self.here.stop()
        del self.google.drive.upload
        self.there.look()
        self.jobs.advance(60)
        self.assertIn("一樣的", [entry.title for entry in self.there.view.pieces])
        self.assertEqual([path for path, _md5 in self.drive_files("一樣的")], ["樂譜/一樣的"])
        self.assertEqual((self.there.status.kind, self.there.status.unsent), (StatusKind.COMPLETE, 0))
        self.here.start()
        self.jobs.advance(60)
        self.assertEqual(len(self.drive_files("一樣的")), 2)

    def test_going_back_to_a_score_that_never_got_here_is_finished_by_the_computer_that_has_it(self):
        """甲放了一份譜，試算表還沒寫是哪個檔，乙就換成別的；乙再復原，要的是甲那一份，它從來沒有抄到乙。甲開著就由它傳，沒有開的時候
        乙說得出缺哪一份"""
        for is_uploaded, has_seen in itertools.product((False, True), (False, True)):
            with self.subTest(is_uploaded=is_uploaded, has_seen=has_seen):
                self.doCleanups()
                self.setUp()
                part = self.here.add_voice(self.piece, "", "中胡")
                self.jobs.advance(30)
                self.there.look()
                self.jobs.advance(30)
                wanted = self.put_unregistered(part, is_uploaded)
                self.there.look()
                self.jobs.advance(30)
                self.replace_score(self.there, part, numbered_pdf(os.path.join(self.outside, "乙.pdf"), "乙"))
                self.jobs.advance(60)
                if has_seen:  # 甲照乙的，把自己傳的丟掉
                    self.here.start()
                    self.jobs.advance(60)
                    self.here.stop()
                self.there.undo()
                self.jobs.advance(60)
                status = self.there.status
                self.assertEqual((status.kind, status.unsent, status.can_retry), (StatusKind.INCOMPLETE, 0, False))
                self.assertEqual([(each.place.voice, each.why) for each in status.lacking], [("中胡", Why.NOT_ARRIVED)])
                self.there.start()  # 重開、再試一次都還是這樣說
                self.jobs.advance(60)
                self.assertEqual([(each.place.voice, each.why) for each in self.there.status.lacking], [("中胡", Why.NOT_ARRIVED)])
                self.here.start()
                self.jobs.advance(60)
                self.there.look()
                self.jobs.advance(60)
                row = self.row_of(SHEET_PARTS, id=part)
                self.assertEqual((row["md5"], self.google.drive.file(row["drive_file_id"]).md5), (wanted, wanted))
                for core in (self.here, self.there):
                    self.assertEqual((core.status.kind, core.status.unsent), (StatusKind.COMPLETE, 0))
                    self.assert_same_as_google(core)
                    self.assertTrue(core.score_path(wanted))
                self.assert_trash_is_right()

    def test_a_score_put_while_the_missing_one_was_looked_for_keeps_its_file(self):
        """同上，乙正在找那一份的時候人又放了一份新的：照樣換進登記的檔，不會因為找不到前一份就丟掉它"""
        part = self.here.add_voice(self.piece, "", "中胡")
        self.jobs.advance(30)
        self.put_unregistered(part, is_uploaded=False)
        self.there.look()
        self.jobs.advance(30)
        self.replace_score(self.there, part, numbered_pdf(os.path.join(self.outside, "乙.pdf"), "乙"))
        self.jobs.advance(60)
        file_id, look = self.row_of(SHEET_PARTS, id=part)["drive_file_id"], self.google.drive.list_revisions

        def put_another(*given):
            """看舊版本的時候"""
            del self.google.drive.list_revisions
            self.new = self.replace_score(self.there, part, numbered_pdf(os.path.join(self.outside, "新的.pdf"), "新的"))
            return look(*given)
        self.google.drive.list_revisions = put_another
        self.there.undo()
        self.jobs.advance(60)
        row = self.row_of(SHEET_PARTS, id=part)
        self.assertEqual((row["md5"], row["drive_file_id"], self.google.drive.file(file_id).md5), (self.new, file_id, self.new))
        self.assertEqual((self.there.status.kind, self.google.drive.is_trashed(file_id)), (StatusKind.COMPLETE, False))

    def put_unregistered(self, part_id: str, is_uploaded: bool) -> str:
        """甲放一份譜：試算表寫了內容、還沒寫是哪個檔就關掉；is_uploaded 時檔也已經傳到 Drive。回傳內容的 MD5"""
        self.google.drive.upload = failing_upload(self.google.drive, "")
        md5 = self.replace_score(self.here, part_id, numbered_pdf(os.path.join(self.outside, "甲.pdf"), "甲"))
        self.jobs.advance(60)
        del self.google.drive.upload
        if is_uploaded:
            self.here.start()
        while is_uploaded and all(file.md5 != md5 for file in self.google.drive.everything()):
            self.assertTrue(self.jobs.one_more())
        self.here.stop()
        row = self.row_of(SHEET_PARTS, id=part_id)
        self.assertEqual((row["md5"], row["drive_file_id"]), (md5, ""))
        return md5

    def test_what_a_person_typed_in_the_sheet_comes_in_with_the_next_change(self):
        number = next(n for n, row in enumerate(self.sheets.rows(SHEET_OVERVIEW), start=1) if "花好月圓" in row)
        self.sheets.set_cell(SHEET_OVERVIEW, self.sheets.cell_of(SHEET_OVERVIEW, "備註", number), "人在頁上打的")
        piece = next(entry.id for entry in self.here.view.pieces if entry.title == "花好月圓")
        requests = self.google.sheets_requests
        self.edit(self.here, SHEET_PIECES, piece, genre="輕音樂")
        self.jobs.advance(QUIET_SECONDS)
        self.assertEqual(self.google.sheets_requests, requests + 3)
        row = self.row_of(SHEET_PIECES, id=piece)
        self.assertEqual((row["notes"], row["genre"]), ("人在頁上打的", "輕音樂"))
        self.assertEqual(self.kept(self.here).rows[SHEET_PIECES][piece]["notes"], "人在頁上打的")

    def test_a_cell_typed_in_the_sheet_and_changed_here_is_not_overwritten(self):
        number = next(n for n, row in enumerate(self.sheets.rows(SHEET_OVERVIEW), start=1) if "花好月圓" in row)
        cell = self.sheets.cell_of(SHEET_OVERVIEW, "備註", number)
        self.sheets.set_cell(SHEET_OVERVIEW, cell, "人在頁上打的")
        piece = next(entry.id for entry in self.here.view.pieces if entry.title == "花好月圓")
        self.edit(self.here, SHEET_PIECES, piece, notes="泠靈裡打的")
        self.jobs.advance(30)
        self.assertEqual(self.here.status.to_choose, 1)
        self.assertEqual(self.kept(self.here).rows[SHEET_PIECES][piece]["notes"], "泠靈裡打的")
        self.assertEqual(self.sheets.rows(SHEET_OVERVIEW)[number - 1][ord(cell[0]) - ord("A")], "人在頁上打的")


class TestScores(SendingTestCase):
    """傳譜"""

    def setUp(self):
        super().setUp()
        self.core = self.started()

    def part(self, title: str = "望春風", voice: str = "梆笛"):
        """樂器表的一列"""
        piece = next(entry.id for entry in self.core.view.pieces if entry.title == title)
        return next(row for row in self.core.view.piece(piece).voices if row.name == voice)

    def test_an_edition_typed_on_the_page_has_one_folder(self):
        """人在頁上多加一個版本，收進時就建好、登記了資料夾：接著放上譜不會再建一個"""
        piece = self.import_into(self.core, self.folder("春天", "01-春天-梆笛.pdf"))
        self.core._change(lambda edits: add_places(edits, piece))
        self.jobs.advance(60)
        self.sheets.type_cells(SHEET_OVERVIEW, 曲名="春天", 版本="頁上加的")
        self.sheets.touch()
        self.core.look()
        self.jobs.advance(60)
        for asked in self.core.elsewhere.to_choose:
            self.core.choose(asked, 0, {field.key: "原本的" for field in asked.options[0].fields})
            self.jobs.advance(60)
        row = self.row_of(SHEET_EDITIONS, edition_label="頁上加的")
        part_id = self.core.add_voice(row["piece_id"], "", "嗩吶", edition_id=row["id"])
        self.core.put_score(row["piece_id"], "", part_id, numbered_pdf(os.path.join(self.outside, "嗩吶.pdf"), "嗩吶"))
        self.jobs.advance(60)
        folder, = self.google.drive.files_named("頁上加的")
        self.assertEqual(self.google.drive.file(self.row_of(SHEET_PARTS, id=part_id)["drive_file_id"]).parents, (folder.id,))
        self.assertEqual((folder.id, self.core.status.kind), (row["drive_folder_id"], StatusKind.COMPLETE))

    def test_a_replaced_score_is_a_new_version_of_the_same_file(self):
        part = self.part()
        before = self.row_of(SHEET_PARTS, id=part.part_id)
        md5 = self.replace_score(self.core, part.part_id, numbered_pdf(os.path.join(self.outside, "新.pdf"), "new"))
        self.jobs.advance(30)
        after = self.row_of(SHEET_PARTS, id=part.part_id)
        self.assertEqual((after["drive_file_id"], after["file_name"], after["md5"]), (before["drive_file_id"], before["file_name"], md5))
        self.assertEqual(self.google.drive.file(before["drive_file_id"]).md5, md5)
        self.assertEqual(len(self.google.drive.revisions(before["drive_file_id"])), 2)
        self.assertEqual((self.core.status.kind, self.core.status.unsent), (StatusKind.COMPLETE, 0))

    def test_a_replacement_that_arrived_before_closing_is_still_written_down(self):
        part = self.part()
        before = self.row_of(SHEET_PARTS, id=part.part_id)
        md5 = self.replace_score(self.core, part.part_id, numbered_pdf(os.path.join(self.outside, "新.pdf"), "new"))
        self.jobs.finish()
        self.assertEqual(self.google.drive.file(before["drive_file_id"]).md5, md5)
        self.core.stop()
        self.core = self.started()
        self.assertEqual(self.row_of(SHEET_PARTS, id=part.part_id)["md5"], md5)
        self.assertEqual(len(self.google.drive.revisions(before["drive_file_id"])), 2)
        self.assertEqual((self.core.status.kind, self.core.status.unsent), (StatusKind.COMPLETE, 0))

    def test_a_new_score_replaced_before_it_was_written_down_ends_as_the_last_one(self):
        piece = self.import_into(self.core, self.spring_wind())
        part = self.core.view.piece(piece).voices[0]
        self.jobs.finish()  # 檔傳好了，還沒到寫試算表的時候
        self.assertEqual(len(self.drive_files()), 4)
        last = self.replace_score(self.core, part.part_id, numbered_pdf(os.path.join(self.outside, "最後.pdf"), "last"))
        self.google.drive.update_content = failing_upload(self.google.drive, last, "update_content")
        self.jobs.advance(QUIET_SECONDS)
        row = self.row_of(SHEET_PARTS, id=part.part_id)
        self.assertEqual((row["drive_file_id"], row["md5"]), ("", last), "Drive 上還是舊的內容，不能說那個檔就是它")
        del self.google.drive.update_content
        self.core.start()
        self.jobs.advance(60)
        row = self.row_of(SHEET_PARTS, id=part.part_id)
        self.assertEqual((row["md5"], self.google.drive.file(row["drive_file_id"]).md5), (last, last))
        self.assertEqual((len(self.drive_files()), self.core.status.kind), (4, StatusKind.COMPLETE))

    def test_replacing_twice_is_not_taken_for_someone_else(self):
        part = self.part()
        file_id = self.row_of(SHEET_PARTS, id=part.part_id)["drive_file_id"]
        for reopen in (False, True):
            for applied in (False, True):
                with self.subTest(reopen=reopen, applied=applied):
                    for number in range(3):  # 換了，傳到一半沒收到回應，又換
                        self.google.fail_at(self.google.requests + 2, CatalogErrorKind.OFFLINE, applied=applied)
                        path = numbered_pdf(os.path.join(self.outside, f"{number}.pdf"), f"new {reopen} {applied} {number}")
                        md5 = self.replace_score(self.core, part.part_id, path)
                        self.jobs.finish()
                        if reopen:
                            self.core.stop()
                            self.core = self.computer()
                            self.core.start()
                            self.jobs.finish()
                    self.jobs.advance(60)
                    self.assertEqual((self.core.status.kind, self.core.status.to_choose), (StatusKind.COMPLETE, 0))
                    self.assertEqual((self.google.drive.file(file_id).md5, self.row_of(SHEET_PARTS, id=part.part_id)["md5"]), (md5, md5))

    def test_the_sheet_never_says_a_content_that_is_not_on_drive_yet(self):
        part = self.part()
        before = self.row_of(SHEET_PARTS, id=part.part_id)
        self.replace_score(self.core, part.part_id, numbered_pdf(os.path.join(self.outside, "新.pdf"), "new"))
        self.edit(self.core, SHEET_PARTS, part.part_id, notes="換過")
        os.remove(self.core.score_path(self.kept(self.core).rows[SHEET_PARTS][part.part_id]["md5"]))
        self.jobs.advance(60)
        after = self.row_of(SHEET_PARTS, id=part.part_id)
        self.assertEqual((after["md5"], after["notes"]), (before["md5"], "換過"))
        requests = self.google.requests
        self.jobs.advance(3600)
        self.assertEqual(self.google.requests, requests, "傳不了的不一直送")

    def test_put_back_over_there_before_the_sheet_knew_it(self):
        """換好的內容到了 Drive、試算表還沒寫，另一台看到就改回去：不管多快，兩台、Drive 與試算表寫的都是同一份"""
        times = 0
        for before, after in itertools.product(range(1, 14), (0, 2)):
            with self.subTest(before=before, after=after):
                self.setUp()
                part_id = self.imported(self.core, self.folder("春天", "01-春天-梆笛.pdf")).voices[0].part_id
                self.jobs.advance(120)
                there = self.started("另一台")
                self.jobs.advance(60)
                self.replace_score(self.core, part_id, numbered_pdf(os.path.join(self.outside, "新.pdf"), "new"))
                there.look()
                for _time in range(before):
                    self.jobs.one_more()
                items = there.elsewhere.on_computer
                for _time in range(after if items else 0):
                    self.jobs.one_more()
                for item in items:
                    there.put_back(item)
                    times += 1
                for _time in range(3):
                    for core in (self.core, there):
                        core.start()
                        core.look()
                    self.jobs.advance(150)
                row = self.row_of(SHEET_PARTS, id=part_id)
                wrote = {row["md5"], self.google.drive.file(row["drive_file_id"]).md5}
                self.assertEqual(wrote | {self.kept(core).rows[SHEET_PARTS][part_id]["md5"] for core in (self.core, there)}, {row["md5"]})
        self.assertGreater(times, 10, "都沒有遇到")

    def test_a_score_also_replaced_elsewhere_is_not_overwritten(self):
        part = self.part()
        file_id = self.row_of(SHEET_PARTS, id=part.part_id)["drive_file_id"]
        self.google.drive.set_content(file_id, b"%PDF-1.4 theirs")
        md5 = self.replace_score(self.core, part.part_id, numbered_pdf(os.path.join(self.outside, "新.pdf"), "new"))
        self.jobs.advance(60)
        self.assertEqual(self.google.drive.content(file_id), b"%PDF-1.4 theirs")
        self.assertEqual([each.why for each in self.core.status.not_sent], [Why.CHANGED])
        self.core.start()
        self.jobs.advance(60)
        self.assertEqual((self.google.drive.content(file_id), self.core.status.to_choose), (b"%PDF-1.4 theirs", 1))
        self.assertEqual(self.kept(self.core).rows[SHEET_PARTS][part.part_id]["md5"], md5)

    def test_a_score_replaced_again_while_it_is_going_up_ends_as_the_last_one(self):
        piece = self.import_into(self.core, self.spring_wind())
        part = self.core.view.piece(piece).voices[0]
        last = numbered_pdf(os.path.join(self.outside, "最後.pdf"), "last")
        done = []

        def replace_once():
            """第一份傳上去的時候又換了"""
            if not done:
                done.append(self.replace_score(self.core, part.part_id, last))
        upload = self.google.drive.upload

        def slow(*given):
            """傳的時候"""
            replace_once()
            return upload(*given)
        self.google.drive.upload = slow
        self.jobs.advance(60)
        row = self.row_of(SHEET_PARTS, id=part.part_id)
        self.assertEqual((row["md5"], self.google.drive.file(row["drive_file_id"]).md5), (done[0], done[0]))
        self.assertEqual((len(self.drive_files()), self.core.status.kind), (4, StatusKind.COMPLETE))

    def test_a_broken_file_is_told_apart_from_google_not_answering(self):
        piece = self.import_into(self.core, self.spring_wind())
        broken, unlucky = self.core.view.piece(piece).voices
        with open(self.core.score_path(broken.md5), "wb") as f:
            f.write(b"broken")
        self.google.drive.upload = failing_upload(self.google.drive, unlucky.md5)
        self.jobs.advance(60)
        status = self.core.status
        self.assertEqual((status.kind, status.unsent), (StatusKind.INCOMPLETE, 0))
        self.assertEqual([(each.place.title, each.place.voice, each.why) for each in status.not_sent], [
            ("將進酒", "梆笛", Why.BROKEN), ("將進酒", "二胡", Why.NO_ANSWER),
        ])
        self.assertTrue(status.can_retry)
        del self.google.drive.upload
        self.core.start()
        self.jobs.advance(60)
        self.assertEqual([each.why for each in self.core.status.not_sent], [Why.BROKEN])
        self.assertFalse(self.core.status.can_retry)
        self.assertEqual(len(self.drive_files()), 3)

    def test_a_folder_deleted_on_drive_is_made_again(self):
        for step in (1, 2):  # 資料夾剛建好就被刪掉；第一份傳好之後才被刪掉
            with self.subTest(step=step):
                title = f"將進酒 {step}"
                piece = self.import_into(self.core, self.folder(title, f"{title}-梆笛.pdf", f"{title}-二胡.pdf"))
                for _step in range(step):
                    self.jobs.step()
                edition = next(row for row in self.kept(self.core).rows[SHEET_EDITIONS].values() if row["piece_id"] == piece)
                self.google.drive.delete_forever(edition["drive_folder_id"])
                self.jobs.advance(60)
                self.assertEqual((self.core.status.kind, self.core.status.unsent), (StatusKind.COMPLETE, 0), self.core.status)
                folder = self.row_of(SHEET_EDITIONS, piece_id=piece)["drive_folder_id"]
                self.assertEqual(self.drive_path(folder), f"樂譜/{title}")
                self.assert_same_as_google(self.core)

    def test_no_room_on_drive_is_said(self):
        self.google.drive.fail_upload(1, CatalogErrorKind.NO_SPACE)
        self.import_into(self.core, self.spring_wind())
        self.jobs.advance(60)
        self.assertEqual([each.why for each in self.core.status.not_sent], [Why.NO_SPACE])
        self.assertTrue(self.core.status.can_retry)

    def test_a_catalog_that_lost_a_column_meanwhile_is_not_written(self):
        piece = self.core.view.pieces[0].id
        rows, writes = self.sheets.rows(SHEET_PIECES), len(self.sheets.writes)
        self.sheets.remove_column(SHEET_PIECES, 2)
        self.edit(self.core, SHEET_PIECES, piece, notes="改了")
        self.jobs.advance(60)
        self.assertEqual((self.core.status.kind, self.core.status.why, self.core.status.unsent), (StatusKind.UNREADABLE, Why.LACKING, 1))
        self.assertEqual((len(self.sheets.writes), len(self.core.view.pieces)), (writes, 4))
        requests = self.google.requests
        self.jobs.advance(3600)
        self.assertEqual(self.google.requests, requests)
        self.sheets.create_tab(SHEET_PIECES, rows)
        self.core.start()
        self.jobs.advance(60)
        self.assertEqual((self.core.status.kind, self.row_of(SHEET_PIECES, id=piece)["notes"]), (StatusKind.COMPLETE, "改了"))

    def test_a_full_disk_stops_everything_and_nothing_is_sent_twice(self):
        folder = os.path.join(self.temporary, "這台", "catalogs", "google")
        self.import_into(self.core, self.spring_wind())
        files = FailingWrites(os.path.join(folder, "catalog.json"))
        self.core.stop()
        self.core = self.computer(files=files)
        self.core.start()
        self.jobs.advance(60)
        self.assertIs(self.core.status.kind, StatusKind.FULL)
        self.assertEqual(self.drive_files(), [])
        files.unblock()
        self.jobs.advance(60)
        self.assertEqual((self.core.status.kind, self.core.status.unsent, len(self.drive_files())), (StatusKind.COMPLETE, 0, 4))
        self.assert_same_as_google(self.core)

    def test_a_catalog_that_cannot_be_written_is_asked_less_and_less(self):
        def refuse(*_given, **_named):
            """Google 一直沒有照平常回應"""
            raise CatalogError(CatalogErrorKind.OTHER, "500")
        self.sheets.write_cells = refuse
        self.edit(self.core, SHEET_PIECES, self.core.view.pieces[0].id, notes="改了")
        before = self.google.sheets_requests
        self.jobs.advance(600)
        self.assertLess(self.google.sheets_requests - before, 60, "隔 30 秒才再試，不是每停手一次就送一次")
        self.assertEqual((self.core.status.kind, self.core.status.unsent), (StatusKind.NOT_UPDATED, 1))

    def test_an_account_that_may_only_look_says_so_and_stops_asking(self):
        write = self.sheets.write_cells

        def refuse(*_given, **_named):
            """只能看"""
            raise CatalogError(CatalogErrorKind.NO_PERMISSION, "403")
        self.sheets.write_cells = refuse
        self.edit(self.core, SHEET_PIECES, self.core.view.pieces[0].id, notes="改了")
        self.jobs.advance(60)
        self.assertEqual((self.core.status.kind, self.core.status.unsent), (StatusKind.NOT_UPDATED, 1))
        self.assertEqual([each.kind for each in self.core.status.troubles], [SheetTroubleKind.READ_ONLY])
        requests = self.google.requests
        self.jobs.advance(3600)
        self.assertEqual(self.google.requests, requests)
        self.sheets.write_cells = write
        self.core.start()
        self.jobs.advance(60)
        self.assertEqual((self.core.status.kind, self.core.status.unsent), (StatusKind.COMPLETE, 0))


if __name__ == "__main__":
    unittest.main()
