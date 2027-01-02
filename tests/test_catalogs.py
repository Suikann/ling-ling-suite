# -*- coding: utf-8 -*-
"""
這台電腦上的譜庫：登入 Google、找出有哪些譜庫、換一個、開一個新的，每個譜庫各放各的
"""
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime
from typing import Optional

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_status import StatusKind
from core.catalog_trouble import CatalogClosed
from core.constants import LOCALE_ZH_TW
from core.loans import given_from
from services.activity_log import ActivityLog
from services.catalogs import Catalogs
from services.file_service import FileService
from services.google_auth_service import LoginFailed, LoginFailure, LoginReason
from services.handover import Handover
from services.preferences_service import PreferencesService
from tests.catalog_core_case import read_as_one, score_folder
from tests.failing_writes import FailingWrites
from tests.fake_account import FakeAccount
from tests.manual_jobs import ManualJobs
from tests.released_catalog import add_released_catalog


class CatalogsTestCase(unittest.TestCase):
    """一台電腦與一個譜庫帳號；Google 上有現有版本的泠靈建的那個譜庫"""

    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.account = FakeAccount(self.folder)
        self.addCleanup(self.account.assert_nothing_of_theirs_was_touched)
        self.addCleanup(self.account.browser.finish)
        self.google = self.account.google
        self.released = add_released_catalog(self.google)
        self.files = FailingWrites()
        self.catalogs = self.open()

    def open(self, now: Optional[datetime] = None) -> Catalogs:
        """打開程式；再呼叫一次就是關掉再開。now 是那時候幾點，省略時是平常的"""
        self.jobs = ManualJobs(now) if now else ManualJobs()
        preferences = PreferencesService(os.path.join(self.folder, "preferences.json"), self.files)
        preferences.load()
        self.catalogs = Catalogs(
            os.path.join(self.folder, "catalogs"), self.files, preferences, LOCALE_ZH_TW,
            self.account.sign_in_with(preferences), self.jobs, ActivityLog(folder=os.path.join(self.folder, "logs")),
        )
        self.catalogs.start()
        self.jobs.finish()
        return self.catalogs

    def found(self) -> list:
        """這個帳號看得到的譜庫"""
        found = []
        self.catalogs.find(found.append)
        return found

    def use_released(self) -> None:
        """登入，選現有版本的泠靈建的那個譜庫，全部抄完"""
        self.catalogs.sign_in()
        self.catalogs.use(self.found()[0])
        self.jobs.finish()

    def titles(self) -> list:
        """現在用的譜庫有哪些曲目"""
        return [entry.title for entry in self.catalogs.core.view.pieces]

    def import_piece(self, title: str) -> None:
        """匯入一首到現在用的譜庫"""
        folder = score_folder(os.path.join(self.folder, "使用者的檔案"), title, f"01-{title}-梆笛.pdf")
        core = self.catalogs.core
        core.import_piece(read_as_one(core, [folder]).chosen())


class TestSignIn(CatalogsTestCase):
    """登入與登出"""

    def test_nothing_touches_the_secure_storage_before_the_first_sign_in(self):
        self.assertEqual((self.catalogs.status.kind, self.catalogs.signed_in), (StatusKind.SIGNED_OUT, False))
        self.assertEqual((self.account.keyring.calls, self.google.requests), ([], 0))

    def test_after_signing_in_a_catalog_is_still_to_be_chosen_also_after_reopening(self):
        told = []
        self.catalogs.subscribe(lambda: told.append(self.catalogs.status.kind))
        self.assertIsNone(self.catalogs.sign_in())
        self.assertEqual((told[-1], self.catalogs.signed_in), (StatusKind.UNCHOSEN, True))
        self.open()
        self.assertEqual((self.catalogs.status.kind, self.catalogs.signed_in), (StatusKind.UNCHOSEN, True))

    def test_a_sign_in_that_does_not_finish_changes_nothing(self):
        self.account.browser.deny()
        with self.assertRaises(LoginFailed) as raised:
            self.catalogs.sign_in()
        self.assertIs(raised.exception.failure, LoginFailure.DENIED)
        self.assertIs(self.catalogs.status.kind, StatusKind.SIGNED_OUT)

    def test_a_computer_that_cannot_remember_the_sign_in_says_so(self):
        self.account.keyring.viable = False
        self.assertIs(self.catalogs.sign_in(), LoginReason.NO_SECURE_STORAGE)

    def test_signing_out_keeps_the_catalog_and_stops_reading(self):
        self.use_released()
        titles = self.titles()
        self.catalogs.sign_out()
        requests = self.google.requests
        self.assertEqual((self.catalogs.status.kind, self.catalogs.signed_in), (StatusKind.SIGNED_OUT, False))
        self.jobs.advance(600)
        self.assertEqual((self.google.requests, self.titles()), (requests, titles))
        self.open()
        self.assertEqual((self.catalogs.status.kind, self.titles()), (StatusKind.SIGNED_OUT, titles))
        self.assertEqual(self.google.requests, requests)

    def test_a_sign_in_google_no_longer_accepts_is_expired_until_signing_in_again(self):
        self.use_released()
        self.account.endpoint.reject()
        self.open()
        self.assertEqual((self.catalogs.status.kind, self.catalogs.signed_in), (StatusKind.EXPIRED, False))
        self.catalogs.sign_in()
        self.jobs.finish()
        self.assertEqual((self.catalogs.status.kind, self.catalogs.signed_in), (StatusKind.COMPLETE, True))

    def test_without_a_network_the_catalog_opens_and_waits(self):
        self.use_released()
        titles = self.titles()
        self.account.endpoint.go_offline()
        self.open()
        self.assertEqual((self.catalogs.status.kind, self.catalogs.signed_in), (StatusKind.OFFLINE, True))
        self.assertEqual(self.titles(), titles)
        self.account.endpoint.grant("access-3")
        self.jobs.advance(60)
        self.assertIs(self.catalogs.status.kind, StatusKind.COMPLETE)


class TestChoosing(CatalogsTestCase):
    """有哪些譜庫、選一個、開一個新的"""

    def test_lists_the_catalogs_and_nothing_else_the_last_changed_first(self):
        other = self.google.drive.add_folder("譜庫（舊的測試）")
        sheet = self.google.add_spreadsheet("譜庫目錄", other)
        for title in ("曲目", "作曲家", "版本", "樂章", "分譜"):
            self.google.spreadsheets[sheet].create_tab(title, [["編號"], ["p1"], ["p2"]] if title == "曲目" else [["編號"]])
        self.google.add_spreadsheet("社費收支")
        self.google.drive.change_at(self.released.spreadsheet, "2026-12-20T03:00:00.000Z")
        self.google.drive.change_at(sheet, "2026-09-14T03:00:00.000Z")
        self.catalogs.sign_in()
        self.assertEqual([(f.name, f.pieces, f.spreadsheet_id, f.root_folder_id) for f in self.found()], [
            ("華夏國樂社譜庫", 3, self.released.spreadsheet, self.released.root), ("譜庫（舊的測試）", 2, sheet, other),
        ])

    def test_a_catalog_right_in_my_drive_has_the_name_of_its_spreadsheet(self):
        self.google.drive._items[self.released.spreadsheet].parents = ["my-drive-root"]
        self.catalogs.sign_in()
        self.assertEqual([(f.name, f.root_folder_id) for f in self.found()], [("譜庫目錄", "my-drive-root")])

    def many_spreadsheets(self, count: int) -> None:
        """帳號裡另外有 count 份試算表，都比譜庫晚改過；試算表的讀取每分鐘最多 60 次"""
        for number in range(count):
            sheet = self.google.add_spreadsheet(f"社費收支 {number}")
            self.google.drive.change_at(sheet, f"2026-12-20T03:{number // 60:02}:{number % 60:02}.000Z")
        self.google.drive.change_at(self.released.spreadsheet, "2026-09-14T03:00:00.000Z")
        self.asked, plain = [], self.google.request

        def limited(handle, port="drive"):
            """這一分鐘已經讀了 60 次的，不給"""
            if port == "sheets":
                now = self.jobs.now()
                if sum((now - each).total_seconds() < 60 for each in self.asked) >= 60:
                    raise CatalogError(CatalogErrorKind.RATE_LIMITED, "Quota exceeded")
                self.asked.append(now)
            return plain(handle, port)
        self.google.request = limited

    def test_an_account_with_many_spreadsheets_waits_for_the_quota_and_goes_on_from_there(self):
        self.catalogs.sign_in()
        self.many_spreadsheets(200)
        self.assertEqual([found.spreadsheet_id for found in self.found()], [self.released.spreadsheet])
        self.assertEqual(len(self.asked), 202)  # 每一份只看一次，譜庫多數一次曲目
        self.assertEqual([found.pieces for found in self.found()], [3])  # 再找一次，沒有人改過的不重看
        self.assertEqual(len(self.asked), 202)
        self.google.drive.change_at(self.released.spreadsheet, "2026-12-21T03:00:00.000Z")
        self.found()
        self.assertEqual(len(self.asked), 204)

    def test_giving_up_while_waiting_for_the_quota_stops_and_the_next_time_goes_on(self):
        self.catalogs.sign_in()
        self.many_spreadsheets(100)
        waited = []

        def enough() -> bool:
            """等了 40 秒就不等了"""
            waited.append(self.jobs.now())
            return (waited[-1] - waited[0]).total_seconds() > 40
        found = []
        self.catalogs.find(found.append, enough)
        self.assertEqual((found, len(self.asked)), ([], 60))
        self.assertEqual(len(self.found()), 1)
        self.assertEqual(len(self.asked), 102)

    def test_a_quota_that_never_comes_back_is_an_error(self):
        self.catalogs.sign_in()
        self.google.fail_next(CatalogErrorKind.RATE_LIMITED, 1000)
        with self.assertRaises(CatalogError) as raised:
            self.found()
        self.assertIs(raised.exception.kind, CatalogErrorKind.RATE_LIMITED)

    def test_two_in_the_same_folder_can_be_told_apart(self):
        copy = self.google.add_spreadsheet("譜庫目錄 的副本", self.released.root)
        self.google.spreadsheets[copy]._tabs = self.google.spreadsheets[self.released.spreadsheet]._tabs
        self.catalogs.sign_in()
        self.assertEqual(sorted((found.name, found.file_name) for found in self.found()), [
            ("華夏國樂社譜庫", "譜庫目錄"), ("華夏國樂社譜庫", "譜庫目錄 的副本"),
        ])

    def test_a_catalog_left_half_made_is_not_listed(self):
        self.catalogs.sign_in()
        self.google.requests = 0
        self.catalogs.create("第二個譜庫")
        for number in range(1, self.google.requests + 1):
            with self.subTest(number=number):
                self.setUp()
                self.catalogs.sign_in()
                self.google.fail_at(number, CatalogErrorKind.OFFLINE, applied=True)
                with self.assertRaises(CatalogError):
                    self.catalogs.create("第二個譜庫")
                self.open()  # 沒有接著開，關掉了
                self.catalogs.sign_in()
                self.assertTrue({found.file_name for found in self.found()} <= {"譜庫目錄"})

    def test_looking_for_catalogs_while_signed_out_or_offline_is_an_error(self):
        with self.assertRaises(CatalogError) as raised:
            self.found()
        self.assertIs(raised.exception.kind, CatalogErrorKind.SIGN_IN)
        self.catalogs.sign_in()
        self.google.fail_next(CatalogErrorKind.OFFLINE)
        with self.assertRaises(CatalogError) as raised:
            self.found()
        self.assertIs(raised.exception.kind, CatalogErrorKind.OFFLINE)

    def test_the_chosen_catalog_is_there_right_away_and_after_reopening(self):
        self.catalogs.sign_in()
        self.assertIsNone(self.catalogs.use(self.found()[0]))
        self.assertEqual((self.catalogs.core.name, self.catalogs.status.kind), ("華夏國樂社譜庫", StatusKind.READING))
        self.jobs.finish()
        self.assertEqual(self.titles(), ["花好月圓", "望春風", "四季", "將軍令"])
        self.open()
        self.assertEqual((self.catalogs.core.name, self.titles()), ("華夏國樂社譜庫", ["花好月圓", "望春風", "四季", "將軍令"]))

    def test_each_catalog_keeps_its_own_changes_when_switching_back_and_forth(self):
        self.use_released()
        self.import_piece("將進酒")
        first = self.found()[0]
        new = self.catalogs.create("第二個譜庫")
        self.catalogs.use(new)
        self.jobs.finish()
        self.assertEqual((self.catalogs.core.name, self.titles()), ("第二個譜庫", []))
        self.import_piece("夜來香")
        self.catalogs.use(first)
        self.jobs.finish()
        self.assertEqual(self.titles(), ["花好月圓", "望春風", "四季", "將軍令", "將進酒"])
        self.catalogs.use(new)
        self.jobs.finish()
        self.assertEqual(self.titles(), ["夜來香"])

    def test_whoever_still_holds_the_one_before_writes_nothing_over_it(self):
        """換走又換回來：還拿著上一個核心的（匯出時順便記的、背後的）寫不進去，打開著的那一個改的都還在"""
        self.use_released()
        home, old = self.found()[0], self.catalogs.core
        piece = old.view.piece(next(entry.id for entry in old.view.pieces if entry.title == "望春風"))
        handover, given = Handover(old), list(given_from(old.view, [piece.voices[0].part_id]).values())
        self.catalogs.use(self.catalogs.create("第二個譜庫"))
        self.jobs.finish()
        self.catalogs.use(home)
        self.jobs.finish()
        self.import_piece("夜來香")
        self.assertFalse(handover.give("甲團", given))
        self.assertIsInstance(handover.error, CatalogClosed)
        for write in (
            lambda: old.create_piece("舊的"), lambda: old.lend(piece.id, piece.edition_id, "乙團"), lambda: old.remove_piece(piece.id),
        ):
            with self.assertRaises(CatalogClosed):
                write()
        old.cuts.keep(old.cuts.open(piece.score.part_id, 1))
        expected = ["花好月圓", "望春風", "四季", "將軍令", "夜來香"]
        self.assertEqual(self.titles(), expected)
        self.open()
        self.assertEqual((self.titles(), self.catalogs.core.view.loans.borrowers, self.catalogs.core.cuts.started), (expected, (), ()))

    def test_a_choice_that_cannot_be_remembered_still_works_this_time(self):
        self.catalogs.sign_in()
        self.files.block(os.path.join(self.folder, "preferences.json"))
        self.assertIsInstance(self.catalogs.use(self.found()[0]), OSError)
        self.jobs.finish()
        self.assertEqual(len(self.titles()), 4)

    def test_a_new_catalog_is_made_in_my_drive_whichever_request_fails(self):
        self.catalogs.sign_in()
        self.google.requests = 0
        self.catalogs.create("第二個譜庫")
        requests = self.google.requests
        for applied in (False, True):
            for number in range(1, requests + 1):
                with self.subTest(number=number, applied=applied):
                    self.setUp()
                    self.catalogs.sign_in()
                    self.google.fail_at(number, CatalogErrorKind.OFFLINE, applied=applied)
                    with self.assertRaises(CatalogError):
                        self.catalogs.create("第二個譜庫")
                    made = self.catalogs.create("第二個譜庫")
                    self.assertIn(("第二個譜庫", 0), [(f.name, f.pieces) for f in self.found()])
                    self.assertEqual(len(self.found()), 2)
                    self.assertEqual(self.google.drive.file(made.spreadsheet_id).name, "譜庫目錄")
                    names = sorted(file.name for file in self.google.drive.children(made.root_folder_id))
                    self.assertEqual(names, ["樂譜", "譜庫目錄", "雜項"])
                    self.assertEqual(len(self.google.drive.files_named("第二個譜庫")), 1)


class TestLog(CatalogsTestCase):
    """紀錄檔：沒做成的寫下來，一直連不上時不會一直寫"""

    def test_what_could_not_be_done_is_written_down_once(self):
        by_name = {file.name: file.id for file in self.google.drive.everything()}
        self.google.drive.delete_forever(by_name["01-望春風-梆笛.pdf"])
        self.sheets = self.google.spreadsheets[self.released.spreadsheet]
        number = next(
            number for number, row in enumerate(self.sheets.rows("分譜"), start=1) if "01-望春風-梆笛.pdf" in row
        )
        self.catalogs.sign_in()
        self.catalogs.use(self.found()[0])
        self.jobs.step()
        self.sheets.set_cell("分譜", self.sheets.cell_of("分譜", "內容指紋", number), "0" * 32)
        self.jobs.finish()
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=100)
        self.catalogs.core.start()
        self.jobs.advance(300)
        self.google.stop_failing()
        self.jobs.advance(60)
        self.assertIs(self.catalogs.status.kind, StatusKind.INCOMPLETE)
        logs = os.path.join(self.folder, "logs")
        with open(os.path.join(logs, os.listdir(logs)[0]), encoding="utf-8") as f:
            entries = f.read().split("\n\n")
        self.assertEqual(len([entry for entry in entries if "讀取譜庫" in entry]), 1)
        self.assertEqual(len([entry for entry in entries if "望春風" in entry and "梆笛" in entry]), 1)


class TestClosing(CatalogsTestCase):
    """關掉程式"""

    def test_closing_stops_what_goes_on_behind(self):
        self.catalogs.sign_in()
        self.catalogs.use(self.found()[0])
        self.jobs.step()
        self.catalogs.close(1)
        self.assertTrue(self.jobs.closed)
        self.assertFalse(self.jobs.busy)


if __name__ == "__main__":
    unittest.main()
