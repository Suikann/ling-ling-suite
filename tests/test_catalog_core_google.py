# -*- coding: utf-8 -*-
"""
譜庫核心接假 Google：把 Google 上的譜庫整份抄到這台電腦，斷線、關掉、每一種失敗之後接著抄
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import SHEET_PARTS, SHEET_PIECES
from core.catalog_errors import CatalogErrorKind
from core.catalog_status import StatusKind, Why
from core.catalog_trouble import TroubleKind
from services.google_link import RETRY_SECONDS
from services.jobs import Lane
from tests.catalog_core_case import GoogleCoreTestCase
from tests.failing_writes import FailingWrites, FullDisk

# 譜庫裡登記了檔的有幾份
SCORES = 10


def content(name: str) -> bytes:
    """現有的譜庫裡，叫這個檔名的譜的內容"""
    return f"%PDF-1.4 {name}".encode()


class TestReadingAndDownloading(GoogleCoreTestCase):
    """讀進目錄，在背後抄譜"""

    def test_the_pieces_are_there_before_their_scores(self):
        core = self.computer()
        self.assertEqual([entry.title for entry in core.view.pieces], [])
        core.start()
        self.assertIs(core.status.kind, StatusKind.READING)
        self.jobs.step()
        self.assertEqual([(e.title, e.composer, e.missing) for e in core.view.pieces], [
            ("花好月圓", "黃貽鈞", 2), ("望春風", "鄧雨賢", 0), ("四季", "盧亮輝", 2), ("將軍令", "", 0),
        ])
        self.assertEqual((core.name, core.status.kind, core.status.remaining), ("華夏國樂社譜庫", StatusKind.DOWNLOADING, SCORES))
        self.assertEqual(self.google.drive.downloaded, [])

    def test_every_score_comes_down_and_the_count_goes_down_with_them(self):
        core, seen = self.computer(), []
        core.subscribe_status(lambda: seen.append(core.status.remaining))
        core.start()
        self.jobs.finish()
        self.assertEqual((core.status.kind, core.status.remaining), (StatusKind.COMPLETE, 0))
        self.assertEqual([left for left in dict.fromkeys(seen) if left], [*range(SCORES, 0, -1)])
        self.assertEqual(self.everything(core)[("望春風", "梆笛")], content("01-望春風-梆笛.pdf"))
        self.assertEqual(len(self.google.drive.downloaded), len(set(self.google.drive.downloaded)))

    def test_the_piece_that_was_opened_comes_first(self):
        core = self.computer()
        core.start()
        self.jobs.step()
        core.fetch_first(core.view.pieces[2].id)
        self.jobs.step()
        self.jobs.step()
        names = [self.google.drive.file(file_id).name for file_id in self.google.drive.downloaded]
        self.assertEqual(names, ["01-春-梆笛.pdf", "01-夏-梆笛.pdf"])
        self.jobs.finish()
        self.assertEqual(core.status.remaining, 0)

    def test_everything_opens_without_a_network_after_that(self):
        core = self.computer()
        core.start()
        self.jobs.finish()
        core.stop()
        shown = self.shown(core)
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=50)
        again = self.computer()
        again.start()
        self.jobs.finish()
        self.assertIs(again.status.kind, StatusKind.OFFLINE)
        self.assertEqual((self.shown(again), again.name), (shown, "華夏國樂社譜庫"))
        self.assertNotIn(None, self.everything(again).values())
        self.assertEqual(len(self.everything(again)), 8)

    def test_closing_half_way_continues_where_it_was(self):
        core = self.computer()
        core.start()
        for _step in range(5):
            self.jobs.step()
        core.stop()
        self.jobs.finish()
        half = list(self.google.drive.downloaded)
        self.assertEqual(len(half), 4)
        again = self.computer()
        self.assertEqual(again.status.remaining, SCORES - 4)
        self.assertEqual(len(again.view.pieces), 4)
        again.start()
        self.jobs.finish()
        self.assertIs(again.status.kind, StatusKind.COMPLETE)
        self.assertEqual(sorted(self.google.drive.downloaded), sorted(set(self.google.drive.downloaded)))

    def test_opening_again_with_nothing_new_writes_nothing_and_downloads_nothing(self):
        core = self.computer()
        core.start()
        self.jobs.finish()
        folder = os.path.join(self.temporary, "這台", "catalogs", "google")
        kept, writes = {name: os.stat(os.path.join(folder, name)).st_mtime_ns for name in os.listdir(folder)}, len(self.sheets.writes)
        kept.pop("incoming", None)
        self.google.drive.downloaded.clear()
        again = self.computer()
        again.start()
        self.jobs.finish()
        self.assertEqual({name: os.stat(os.path.join(folder, name)).st_mtime_ns for name in kept}, kept)
        self.assertEqual((self.google.drive.downloaded, len(self.sheets.writes)), ([], writes))

    def test_the_requests_do_not_grow_with_the_number_of_pieces(self):
        core = self.computer()
        core.start()
        self.jobs.step()
        few = self.google.requests
        for number in range(60):
            self.sheets.append_by_another_computer(SHEET_PIECES, [f"{number:016x}", "", f"曲{number}"])
        other = self.computer("另一台")
        before = self.google.requests
        other.start()
        self.jobs.step()
        while self.jobs.busy and len(other.view.pieces) == 0:
            self.jobs.step()
        self.assertLessEqual(self.google.requests - before, few + 3)
        self.assertEqual(len(other.view.pieces), 64)


class TestFailures(GoogleCoreTestCase):
    """每一種失敗之後"""

    def test_whichever_request_fails_it_ends_up_complete(self):
        core = self.computer()
        core.start()
        self.jobs.finish()
        requests, done, sheets = self.google.requests, self.everything(core), self.sheets_now()
        for kind in (CatalogErrorKind.OFFLINE, CatalogErrorKind.SIGN_IN, CatalogErrorKind.RATE_LIMITED, CatalogErrorKind.OTHER):
            for applied in (False, True):
                for number in range(1, requests + 1):
                    with self.subTest(kind=kind, applied=applied, number=number):
                        self.setUp()
                        self.google.fail_at(number, kind, applied=applied)
                        core = self.computer()
                        core.start()
                        for _wait in range(8):
                            self.jobs.advance(60)
                            if core.status.kind is StatusKind.EXPIRED:
                                core.start()  # 人重新登入了
                        self.assertEqual((core.status.kind, core.status.remaining), (StatusKind.COMPLETE, 0))
                        self.assertEqual(self.everything(core), done)
                        self.assertEqual(self.sheets_now(), sheets)
                        self.assertLessEqual(len(self.google.drive.downloaded), SCORES + 1)

    def sheets_now(self) -> dict:
        """譜庫目錄每張工作表有幾列"""
        return {title: len(self.sheets.rows(title)) for title in self.sheets.tabs()}

    def test_a_lost_connection_is_tried_again_by_itself_and_less_often(self):
        core = self.computer()
        core.start()
        for _step in range(3):
            self.jobs.step()
        done = len(self.google.drive.downloaded)
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=3)
        self.jobs.finish()
        self.assertEqual((core.status.kind, core.status.remaining), (StatusKind.OFFLINE, SCORES - done))
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=40)
        requests = self.google.requests
        self.jobs.advance(sum(RETRY_SECONDS) + RETRY_SECONDS[-1] * 2)
        self.assertLessEqual(self.google.requests - requests, 5 * 3)
        self.google.stop_failing()
        self.jobs.advance(RETRY_SECONDS[-1])
        self.assertEqual((core.status.kind, core.status.remaining), (StatusKind.COMPLETE, 0))

    def test_an_expired_sign_in_waits_and_goes_on_after_signing_in(self):
        core = self.computer()
        core.start()
        self.jobs.step()
        self.google.fail_next(CatalogErrorKind.SIGN_IN)
        self.jobs.step()
        self.assertIs(core.status.kind, StatusKind.EXPIRED)
        self.jobs.advance(3600)
        self.assertEqual(self.google.drive.downloaded, [])
        core.start()
        self.jobs.finish()
        self.assertIs(core.status.kind, StatusKind.COMPLETE)

    def test_a_damaged_download_is_not_kept_and_the_others_are(self):
        broken = next(file.id for file in self.google.drive.everything() if file.name == "01-望春風-梆笛.pdf")
        self.google.drive.corrupt_downloads(broken)
        core = self.computer()
        core.start()
        self.jobs.finish()
        lacking, = core.status.lacking
        self.assertEqual((core.status.kind, core.status.remaining, core.status.can_retry), (StatusKind.INCOMPLETE, 0, True))
        self.assertEqual((lacking.place.title, lacking.place.voice, lacking.why), ("望春風", "梆笛", Why.DAMAGED))
        self.assertIsNone(self.everything(core)[("望春風", "梆笛")])
        self.google.drive.mend_downloads()
        core.start()
        self.jobs.finish()
        self.assertIs(core.status.kind, StatusKind.COMPLETE)

    def test_a_file_that_is_gone_from_drive_is_said_and_one_in_the_trash_still_comes_down(self):
        by_name = {file.name: file.id for file in self.google.drive.everything()}
        self.google.drive.delete_forever(by_name["01-望春風-梆笛.pdf"])
        self.google.drive.trash(by_name["02-望春風-高胡.pdf"])
        core = self.computer()
        core.start()
        self.jobs.finish()
        lacking, = core.status.lacking
        self.assertEqual((lacking.place.voice, lacking.why, core.status.can_retry), ("梆笛", Why.GONE, False))
        self.assertEqual(self.everything(core)[("望春風", "高胡")], content("02-望春風-高胡.pdf"))

    def test_a_full_disk_is_said_and_what_was_there_is_kept(self):
        first = self.computer()
        first.start()
        self.jobs.step()
        first.stop()
        self.jobs.finish()
        kept = self.shown_titles(first)
        size = sum(
            os.path.getsize(os.path.join(folder, name)) for folder, _, names in os.walk(self.temporary) for name in names
        )
        files = FullDisk(self.temporary, size + 60)
        core = self.computer(files=files)
        core.start()
        self.jobs.finish()
        self.assertEqual((core.status.kind, core.status.lacking), (StatusKind.FULL, ()))
        self.assertEqual(self.shown_titles(core), kept)
        fetched = len(self.google.drive.downloaded)
        self.assertLess(fetched, SCORES)
        self.jobs.advance(300)  # 每隔一陣子再試，都先放手上那一份，不再抄了又丟掉
        self.assertEqual((core.status.kind, len(self.google.drive.downloaded)), (StatusKind.FULL, fetched))
        files.capacity += 10 ** 6
        self.jobs.advance(60)
        self.assertEqual((core.status.kind, core.status.remaining), (StatusKind.COMPLETE, 0))
        self.assertLess(len(self.google.drive.downloaded), SCORES + fetched)

    def shown_titles(self, core) -> list:
        """曲目清單上的曲名"""
        return [entry.title for entry in core.view.pieces]

    def test_a_catalog_that_cannot_be_written_down_keeps_what_was_there(self):
        files = FailingWrites()
        core = self.computer(files=files)
        files.block(os.path.join(self.temporary, "這台", "catalogs", "google", "catalog.json"))
        core.start()
        self.jobs.finish()
        self.assertEqual((core.status.kind, core.status.never_read), (StatusKind.FULL, True))
        self.assertEqual((self.shown_titles(core), self.google.drive.downloaded), ([], []))
        files.unblock()
        self.jobs.advance(60)
        self.assertEqual((core.status.kind, core.status.never_read), (StatusKind.COMPLETE, False))

    def test_a_catalog_a_newer_version_changed_is_not_read_or_written(self):
        self.sheets.append_by_another_computer("社團設定", ["譜庫格式", "2"])
        before = {title: self.sheets.rows(title) for title in self.sheets.tabs()}
        core = self.computer()
        core.start()
        self.jobs.finish()
        self.assertEqual((core.status.kind, core.status.why, core.status.can_retry), (StatusKind.UNREADABLE, Why.NEWER, False))
        self.assertEqual({title: self.sheets.rows(title) for title in self.sheets.tabs()}, before)
        self.assertEqual(self.shown_titles(core), [])

    def test_a_catalog_that_is_no_longer_there_is_said_and_the_copy_stays(self):
        core = self.computer()
        core.start()
        self.jobs.finish()
        shown = self.shown(core)
        self.google.spreadsheets.clear()
        again = self.computer()
        again.start()
        self.jobs.finish()
        self.assertEqual((again.status.kind, again.status.why), (StatusKind.UNREADABLE, Why.GONE))
        self.assertEqual(self.shown(again), shown)

    def test_a_sheet_that_disappeared_is_not_taken_for_an_empty_catalog(self):
        core = self.computer()
        core.start()
        self.jobs.finish()
        shown = self.shown(core)
        for sheet in (SHEET_PIECES, SHEET_PARTS):
            with self.subTest(sheet=sheet):
                kept = self.sheets.rows(sheet)
                self.sheets.delete_tab(sheet)
                core.start()
                self.jobs.finish()
                self.assertEqual((core.status.kind, core.status.why), (StatusKind.UNREADABLE, Why.LACKING))
                self.assertEqual(self.shown(core), shown)
                self.sheets.create_tab(sheet, kept)
        core.start()
        self.jobs.finish()
        self.assertEqual((core.status.kind, self.shown(core)), (StatusKind.COMPLETE, shown))

    def test_no_download_asks_to_sign_in_before_the_catalog_was_read(self):
        core = self.computer()
        core.start()
        self.jobs.step()
        core.stop()
        self.jobs.finish()
        again = self.computer()
        self.assertEqual(again.status.remaining, SCORES)
        again.start()
        self.google.fail_next(CatalogErrorKind.SIGN_IN)
        self.assertIs(self.jobs.step(), Lane.CATALOG)
        self.assertFalse(self.jobs.busy)
        self.assertIs(again.status.kind, StatusKind.EXPIRED)

    def test_a_copy_from_a_newer_version_is_left_alone(self):
        path = os.path.join(self.temporary, "這台", "catalogs", "google", "catalog.json")
        os.makedirs(os.path.dirname(path))
        with open(path, "w", encoding="utf-8") as f:
            f.write('{"format": 999}')
        core = self.computer()
        core.start()
        self.jobs.finish()
        self.assertEqual((core.trouble.kind, core.status.why), (TroubleKind.NEWER, Why.NEWER))
        self.assertEqual(self.google.requests, 0)


class TestBothSides(GoogleCoreTestCase):
    """這台電腦改的與 Google 上改的"""

    def started(self, name: str = "這台"):
        """一台電腦打開，全部抄完"""
        core = self.computer(name)
        core.start()
        self.jobs.finish()
        return core

    def test_what_is_imported_here_stays_and_what_changed_there_comes_in(self):
        core = self.started()
        self.import_into(core, self.folder("將進酒", "01-將進酒-梆笛.pdf", "02-將進酒-二胡.pdf"))
        rows = self.sheets.rows(SHEET_PIECES)
        number = next(number for number, row in enumerate(rows, start=1) if "望春風" in row)
        self.sheets.set_cell(SHEET_PIECES, self.sheets.cell_of(SHEET_PIECES, "備註", number), "適合迎新")
        self.sheets.append_by_another_computer(SHEET_PIECES, ["1234567890abcdef", "", "夜來香"])
        core.start()
        self.jobs.finish()
        for each in (core, self.computer()):
            titles = [entry.title for entry in each.view.pieces]
            self.assertEqual(titles, ["花好月圓", "望春風", "四季", "將軍令", "夜來香", "將進酒"])
            self.assertEqual(len([data for (title, _), data in self.everything(each).items() if title == "將進酒" and data]), 2)
        # 這張先只讀：匯入的還沒有送到 Google
        self.assertNotIn("將進酒", str(self.sheets.rows(SHEET_PIECES)))

    def test_a_piece_deleted_there_is_gone_here(self):
        core = self.started()
        number = next(number for number, row in enumerate(self.sheets.rows(SHEET_PIECES), start=1) if "四季" in row)
        self.sheets.remove_row(SHEET_PIECES, number)
        core.start()
        self.jobs.finish()
        self.assertNotIn("四季", [entry.title for entry in core.view.pieces])

    def test_a_file_replaced_on_drive_comes_down_even_when_the_sheet_does_not_say_so(self):
        core = self.started()
        by_name = {file.name: file.id for file in self.google.drive.everything()}
        number = next(
            number for number, row in enumerate(self.sheets.rows(SHEET_PARTS), start=1) if "01-望春風-梆笛.pdf" in row
        )
        self.sheets.set_cell(SHEET_PARTS, self.sheets.cell_of(SHEET_PARTS, "內容指紋", number), "0" * 32)
        self.google.drive.set_content(by_name["01-望春風-梆笛.pdf"], b"%PDF-1.4 corrected")
        core.start()
        self.jobs.finish()
        self.assertEqual(self.everything(core)[("望春風", "梆笛")], b"%PDF-1.4 corrected")

    def test_a_file_replaced_between_reading_and_downloading_comes_down_as_it_is_now(self):
        by_name = {file.name: file.id for file in self.google.drive.everything()}
        core = self.computer()
        core.start()
        self.jobs.step()
        self.google.drive.set_content(by_name["01-望春風-梆笛.pdf"], b"%PDF-1.4 corrected")
        self.jobs.finish()
        self.assertEqual((core.status.kind, self.everything(core)[("望春風", "梆笛")]), (StatusKind.COMPLETE, b"%PDF-1.4 corrected"))
        self.assertEqual(self.everything(self.computer())[("望春風", "梆笛")], b"%PDF-1.4 corrected")

    def test_without_the_record_of_what_was_read_nothing_here_is_lost(self):
        core = self.started()
        self.import_into(core, self.folder("將進酒", "01-將進酒-梆笛.pdf"))
        folder = os.path.join(self.temporary, "這台", "catalogs", "google")
        for name in os.listdir(folder):
            if name.startswith("base-"):
                os.remove(os.path.join(folder, name))
        self.sheets.set_cell(SHEET_PIECES, "C2", "花好月圓夜")
        again = self.started()
        self.assertEqual([entry.title for entry in again.view.pieces], ["花好月圓夜", "望春風", "四季", "將軍令", "將進酒"])

    def test_two_computers_end_up_with_the_same(self):
        self.assertEqual(self.shown(self.started("一台")), self.shown(self.started("另一台")))

    def test_only_one_record_of_what_was_read_is_kept(self):
        core = self.started()
        for title in ("花好月圓夜", "花好月圓"):
            self.sheets.set_cell(SHEET_PIECES, "C2", title)
            core.start()
            self.jobs.finish()
        folder = os.path.join(self.temporary, "這台", "catalogs", "google")
        self.assertEqual([name for name in os.listdir(folder) if name.startswith("base-")], ["base-3.json"])


if __name__ == "__main__":
    unittest.main()
