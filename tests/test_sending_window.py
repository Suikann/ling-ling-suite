# -*- coding: utf-8 -*-
"""
新的主視窗把改動送到 Google：不必按儲存，最左欄看得到傳完了沒有，傳不上去的是哪幾份、為什麼，還沒傳完就關時會說
"""
import os
import sys
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from PySide6.QtWidgets import QApplication, QLineEdit

from core.catalog_constants import SHEET_PIECES
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_rows import numbered_records
from core.catalog_status import CatalogStatus, StatusKind
from core.locale import set_locale
from services.catalog_sending import QUIET_SECONDS
from tests.catalog_core_case import score_folder
from tests.page_layout import layout_problems, out_of_keyboard_reach
from tests.test_catalog_core_sending import failing_upload
from tests.test_google_window import GoogleWindowTestCase
from ui.app.leaving import Leaving
from ui.app.window import AppWindow, Place


def refused(*_given, **_named):
    """這個帳號只能看，寫不進去"""
    raise CatalogError(CatalogErrorKind.NO_PERMISSION, "403")


class SendingWindowTestCase(GoogleWindowTestCase):
    """選好譜庫、都傳完了的視窗"""

    def setUp(self):
        super().setUp()
        self.window = self.signed_in_window()
        self.catalogs.core.mark_seen()  # 那個譜庫本來就有一格看不懂的，上方不必再說
        self.click(self.window, "譜庫")

    def import_song(self, window: AppWindow = None, title: str = "將進酒"):
        """從選單匯入一首兩個聲部的，放進譜庫，還沒過停手的時間"""
        window = window or self.window
        self.picker.chosen_folder = score_folder(self.outside, title, f"01-{title}-梆笛.pdf", f"02-{title}-二胡.pdf")
        self.choose_import(window, "選資料夾…")
        self.wait_for(lambda: self.button_there(window, "匯入譜庫"), "匯入頁")
        self.click(window, "匯入譜庫")
        self.wait_for(lambda: self.is_there(window, f"匯入了「{title}」"), "匯入完")

    def wait(self, seconds: float = 60):
        """過幾秒，畫面跟上"""
        self.jobs.advance(seconds)
        self.app.processEvents()

    def drive_files(self) -> list:
        """Drive 上那首有哪些檔"""
        return sorted(file.name for file in self.google.drive.everything() if "將進酒" in file.name)

    def sheet_has(self, words: str) -> bool:
        """試算表的曲目總覽上看得到"""
        return words in str(self.google.spreadsheets[self.released.spreadsheet].rows("曲目總覽"))


class TestSending(SendingWindowTestCase):
    """匯入之後什麼都不按"""

    ALL = ["01-將進酒-梆笛.pdf", "02-將進酒-二胡.pdf", "將進酒"]

    def test_an_import_goes_to_google_by_itself(self):
        self.import_song()
        panel = self.open_panel(self.window, "上傳中")
        self.assertIn("正在傳到 Google，還有 3 處", self.words_on(panel))
        self.wait(QUIET_SECONDS)
        self.wait(QUIET_SECONDS)
        self.assertIn("譜庫都傳到 Google 了", self.words_on(panel))
        self.assertTrue(self.button_there(self.window, "已上傳"))
        self.assertEqual((self.drive_files(), self.sheet_has("將進酒")), (self.ALL, True))

    def test_without_a_network_it_waits_and_then_sends(self):
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=500)
        self.import_song()
        self.wait()
        panel = self.open_panel(self.window, "離線")
        self.assertIn("沒有網路，有 3 處改動先存在這台電腦，連上就自動傳", self.words_on(panel))
        self.google.stop_failing()
        self.wait()
        self.assertTrue(self.button_there(self.window, "已上傳"))
        self.assertEqual(self.drive_files(), self.ALL)

    def test_an_expired_sign_in_is_said_and_everything_goes_after_signing_in(self):
        self.google.fail_next(CatalogErrorKind.SIGN_IN)
        self.import_song()
        self.wait()
        self.assertTrue(self.is_there(self.window, "Google 登入過期了，改的先存在這台電腦"))
        panel = self.open_panel(self.window, "登入過期")
        self.assertIn("Google 登入過期了，有 3 處改動先存在這台電腦", self.words_on(panel))
        self.assertEqual(self.drive_files(), [])
        self.click(panel, "重新登入")
        self.wait_for(lambda: self.is_there(self.window, "登入了，正在傳"), "登入好")
        self.wait()
        self.assertFalse(self.is_there(self.window, "過期"))
        self.assertTrue(self.button_there(self.window, "已上傳"))
        self.assertEqual((self.drive_files(), self.sheet_has("將進酒")), (self.ALL, True))


    def test_a_new_catalog_is_filled_by_what_is_imported(self):
        self.window._choose_library()
        self.wait_for(lambda: self.window._libraries.card._finding is None, "找完")
        name = next(
            field for field in self.window.findChildren(QLineEdit) if field.accessibleName() == "新譜庫的名稱" and field.isVisible())
        self.type_words(name, "測試用譜庫")
        self.click(self.window, "開一個新的")
        self.wait_for(lambda: self.is_there(self.window, "開好「測試用譜庫」"), "開好新的譜庫")
        self.wait()
        self.import_song()
        self.wait()
        self.assertTrue(self.button_there(self.window, "已上傳"))
        self.assertEqual(self.drive_files(), self.ALL)
        self.assertIn("將進酒", str(self.google.spreadsheets[self.catalogs.spreadsheet_id].rows("曲目總覽")))
        self.assertFalse(self.sheet_has("將進酒"), "不是放進原本的那一個")


class TestNotSent(SendingWindowTestCase):
    """有幾份傳不上去"""

    def test_a_broken_file_can_only_be_looked_at_and_the_other_can_be_sent_again(self):
        self.import_song()
        piece = next(entry.id for entry in self.catalogs.core.view.pieces if entry.title == "將進酒")
        broken, unlucky = self.catalogs.core.view.piece(piece).voices
        with open(self.catalogs.core.score_path(broken.md5), "wb") as f:
            f.write(b"broken")
        self.google.drive.upload = failing_upload(self.google.drive, unlucky.md5)
        self.wait()
        self.click(self.window, "演出")
        panel = self.open_panel(self.window, "沒傳完")
        for words in ("2 份沒傳上去，還在這台電腦", "將進酒", "梆笛", "檔案打不開，要換一個檔", "二胡", "Google 沒回應"):
            self.assertIn(words, self.words_on(panel))
        del self.google.drive.upload
        self.click(panel, "再傳一次")
        self.wait()
        self.assertTrue(self.is_there(self.window, "壞掉的那份要換一個檔"))
        self.assertEqual(self.drive_files(), ["02-將進酒-二胡.pdf", "將進酒"])
        panel = self.open_panel(self.window, "沒傳完")
        self.assertIn("1 份沒傳上去，還在這台電腦", self.words_on(panel))
        self.assertFalse(self.button_there(panel, "再傳一次"))
        self.click(panel, "看這份")
        self.assertTrue(self.button(self.window, "譜庫").isChecked())
        self.assertEqual((self.window._catalog._voices.voice().name, "將進酒" in self.words_on(self.window)), ("梆笛", True))

    def test_when_everything_went_the_second_time_it_says_so(self):
        self.google.drive.upload = failing_upload(self.google.drive, "")
        self.import_song()
        self.wait()
        del self.google.drive.upload
        self.click(self.open_panel(self.window, "沒傳完"), "再傳一次")
        self.wait()
        self.assertTrue(self.is_there(self.window, "都傳上去了"))
        self.assertTrue(self.button_there(self.window, "已上傳"))


    def test_what_was_not_downloaded_is_not_called_a_broken_file(self):
        self.google.drive.upload = failing_upload(self.google.drive, "")
        self.import_song()
        self.wait()
        del self.google.drive.upload
        file_id = next(file.id for file in self.google.drive.everything() if file.md5)
        self.google.drive.set_content(file_id, b"%PDF-1.4 theirs")
        self.google.drive.corrupt_downloads(file_id)
        sheets = self.google.spreadsheets[self.released.spreadsheet]
        sheets.write_cells = refused
        self.click(self.open_panel(self.window, "沒傳完"), "再傳一次")
        self.wait()
        self.assertFalse(self.is_there(self.window, "壞掉的那份要換一個檔"))
        self.assertFalse(self.is_there(self.window, "都傳上去了"))
        self.assertIn("下載下來是壞的", self.words_on(self.open_panel(self.window, "沒下載完")))


class TestBothChanged(SendingWindowTestCase):
    """別台電腦也改了同一格"""

    def test_it_says_so_and_there_is_nothing_to_try_again(self):
        core = self.catalogs.core
        sheets = self.google.spreadsheets[self.released.spreadsheet]
        numbers = {record["id"]: number for number, record in numbered_records(sheets.rows(SHEET_PIECES), SHEET_PIECES)}
        piece = core.view.pieces[0].id
        core._change(lambda edits: edits.set(SHEET_PIECES, numbers[piece], "notes", "這台改的"))
        sheets.set_cell(SHEET_PIECES, sheets.cell_of(SHEET_PIECES, "備註", numbers[piece]), "別台改的")
        self.wait()
        panel = self.open_panel(self.window, "有要選的")
        self.assertIn("還有 1 處要選", self.words_on(panel))
        self.assertFalse(self.button_there(panel, "再試一次"))
        panel.close()
        self.assertTrue(self.window.close(), "等也不會傳完，不用等")


class TestClosing(SendingWindowTestCase):
    """還沒傳完就關"""

    LEFT = "還有 3 處沒傳到 Google，下次打開會接著傳"

    def test_it_says_what_is_left_and_the_next_time_goes_on(self):
        self.import_song()
        self.assertFalse(self.window.close())
        self.assertTrue(self.window.isVisible())
        self.assertTrue(self.is_there(self.window, self.LEFT))
        self.click(self.window, "現在關閉")
        self.assertFalse(self.window.isVisible())
        self.assertFalse(self.sheet_has("將進酒"))
        again = self.open_window()
        self.wait()
        self.assertTrue(self.button_there(again, "已上傳"))
        self.assertEqual((self.drive_files(), self.sheet_has("將進酒")), (TestSending.ALL, True))

    def test_closing_twice_closes(self):
        self.import_song()
        self.assertFalse(self.window.close())
        self.assertTrue(self.window.close())

    def test_it_closes_by_itself_once_everything_is_sent(self):
        self.import_song()
        self.window.close()
        self.click(self.window, "傳完再關")
        self.assertTrue(self.is_there(self.window, "還有 3 處，傳完就關"))
        self.assertFalse(self.button_there(self.window, "傳完再關"))
        self.jobs.finish()
        self.assertTrue(self.sheet_has("將進酒"), "不等停手就送")
        self.wait(QUIET_SECONDS)
        self.wait_for(lambda: not self.window.isVisible(), "自己關上")
        self.assertEqual((self.drive_files(), self.sheet_has("將進酒")), (TestSending.ALL, True))

    def test_going_on_working_instead_the_notice_goes_away_when_it_is_sent(self):
        self.import_song()
        self.window.close()
        self.wait()
        self.assertFalse(self.is_there(self.window, "沒傳到 Google"))
        self.assertTrue(self.window.isVisible())
        self.assertTrue(self.window.close())

    def test_choosing_to_stay_means_it_is_said_again_the_next_time(self):
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=5000)
        self.import_song()
        self.assertFalse(self.window.close())
        self.click(self.window, "先不理")
        self.wait(3600)
        self.assertFalse(self.is_there(self.window, "沒傳到 Google"), "按過先不理的，不會自己又跳出來")
        self.import_song(title="月兒高")
        self.assertFalse(self.window.close())
        self.assertTrue(self.is_there(self.window, "沒傳到 Google"))
        self.assertTrue(self.window.close())

    def test_the_last_one_arriving_while_it_is_looking_still_closes_it(self):
        seen = [CatalogStatus(StatusKind.UPLOADING, unsent=1), CatalogStatus(StatusKind.UPLOADING, unsent=1)]
        status = mock.PropertyMock(side_effect=lambda: seen.pop(0) if seen else CatalogStatus(StatusKind.COMPLETE))
        catalogs, closed = mock.Mock(spreadsheet_id="x"), []
        type(catalogs).status = status
        leaving = Leaving(catalogs, lambda _key, _notice: None, lambda: closed.append(True))
        leaving.wait()
        leaving.refresh()
        self.assertEqual(closed, [True])

    def test_without_a_network_there_is_nothing_to_wait_for(self):
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=500)
        self.import_song()
        self.wait()
        self.window.close()
        self.assertTrue(self.is_there(self.window, self.LEFT))
        self.assertFalse(self.button_there(self.window, "傳完再關"))
        self.click(self.window, "現在關閉")
        self.assertFalse(self.window.isVisible())

    def test_losing_the_network_while_waiting_leaves_it_open(self):
        self.import_song()
        self.window.close()
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=500)
        self.click(self.window, "傳完再關")
        self.wait()
        self.assertTrue(self.window.isVisible())
        self.assertTrue(self.is_there(self.window, self.LEFT))
        self.assertFalse(self.button_there(self.window, "傳完再關"))

    def test_shutting_down_the_computer_is_not_held_up(self):
        self.import_song()
        with mock.patch.object(QApplication, "isSavingSession", return_value=True):
            self.assertTrue(self.window.close())

    def test_everything_sent_or_only_on_this_computer_closes_at_once(self):
        self.assertTrue(self.window.close())
        os.remove(self.preferences_path)
        local = self.open_window()
        self.import_song(local, "月兒高")
        self.assertTrue(local.close())


class TestLayout(SendingWindowTestCase):
    """說還沒傳完的時候排得整齊"""

    def test_the_notice_is_tidy_and_within_reach_of_the_keyboard(self):
        self.google.fail_next(CatalogErrorKind.SIGN_IN)
        self.import_song()
        self.wait()
        self.window.close()
        for language in ("zh_TW", "en"):
            with self.subTest(language=language):
                self.window._choose_language(language)
                self.window._toast.hide()  # 匯入之後那句話附「復原」，要 5 秒才自己收走；這裡量的是上方的提示
                self.window.go(Place.SETTINGS)
                self.assertEqual(layout_problems(self.window.centralWidget()), [])
                self.assertEqual(out_of_keyboard_reach(self.window), [])
        set_locale("zh_TW")


if __name__ == "__main__":
    unittest.main()
