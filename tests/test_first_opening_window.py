# -*- coding: utf-8 -*-
"""
主視窗：第一次打開怎麼開始，與沒登入時整理的接上譜庫之後併進去；Google 與瀏覽器是替身
"""
import os
import sys
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QLineEdit

from core.catalog_constants import SHEET_PIECES
from core.catalog_errors import CatalogErrorKind
from core.catalog_import import PieceImport, VoiceImport
from core.catalog_namesakes import Choice, Way
from core.constants import OrchestraType
from core.locale import t
from core.piece_info import InfoField
from services.file_service import FileService
from tests.catalog_core_case import read_as_one, score_folder
from tests.failing_writes import FailingWrites, SlowCopies
from tests.page_layout import layout_problems, out_of_keyboard_reach
from tests.synthetic_pdfs import numbered_pdf
from tests.test_arrivals import Unreadable
from tests.test_cut_window import CutWindowCase
from tests.test_google_window import GoogleWindowTestCase
from ui.app.parts import ShortText
from ui.app.window import AppWindow, Place

QUESTION = "譜庫已經有同名的"


class TestWithoutSigningIn(CutWindowCase):
    """全新安裝、不登入"""

    def test_everything_from_importing_to_cutting(self):
        """選一份合併譜、匯入、放上樂器表、切成兩份，關掉再開都在，沒有碰過 Google"""
        window = self.open_window()
        self.assertIn("譜庫還是空的", self.words_on(window))
        self.assertTrue(self.button(window, "沒登入").isVisible())
        self.picker.files = [numbered_pdf(os.path.join(self.outside, "望春風.pdf"), "P", pages=12)]
        self.choose_import(window, "選檔案…")
        self.wait_for(lambda: "合併譜還沒切" in " ".join(self.words_on(window)), "匯入頁")
        self.assertNotIn("譜庫還是空的", self.words_on(window))
        self.click(window, "匯入譜庫")
        self.wait_for(lambda: "匯入了「望春風」" in self.words_on(window), "放進譜庫")
        self.piece = self.catalogs.core.view.pieces[0].id
        adding = next(each for each in window.findChildren(QLineEdit) if each.accessibleName() == "新增聲部" and each.isVisible())
        for voice in ("梆笛", "二胡"):
            self.type_words(adding, voice)
            QTest.keyClick(adding, Qt.Key_Return)
        self.click_words(window, "樂器表", "合併譜")
        sheet = self.cutting(window)
        self.press_page(sheet, 7)
        self.accept(window, 2)
        expected = {"梆笛": "1 2 3 4 5 6", "二胡": "7 8 9 10 11 12"}
        self.assertEqual(self.contents(), expected)
        window.close()
        window = self.open_window()
        self.assertEqual((self.contents(), self.account.google.requests), (expected, 0))
        self.assertTrue(self.button(window, "沒登入").isVisible())


class TestWelcome(GoogleWindowTestCase):
    """譜庫還是空的"""

    def test_each_way_to_begin(self):
        window = self.open_window()
        self.assertEqual([words for words in self.words_on(window) if words in (
            "放第一份譜進來", "搬舊的譜庫進來", "用 Google 上的譜庫")], ["放第一份譜進來", "搬舊的譜庫進來", "用 Google 上的譜庫"])
        self.choose_import(window, "還沒有譜，先建曲目")
        self.assertIn("先建曲目", self.words_on(window))
        self.click(window, "取消")
        self.assertIn("譜庫還是空的", self.words_on(window))
        self.assertTrue(self.button(window, "選檔案…").hasFocus(), "鍵盤接得下去")
        self.picker.chosen_folder = score_folder(self.outside, "舊譜庫", "將進酒/梆笛.pdf", "夜來香/二胡.pdf")
        self.press_card(window, "搬舊的譜庫進來")
        self.wait_for(lambda: self.rows_of(window, "舊的譜庫裡的每一首")[:1] == [["認得出來的　2 首"]], "讀好舊的譜庫")
        self.click(window, "譜庫")
        self.assertTrue(self.button_there(window, "回到清單"))
        self.click(window, "回到清單")
        self.click(window, "匯入 2 首")
        self.wait_for(lambda: self.is_there(window, "匯入了 2 首"), "匯入")
        self.click(window, "關閉")
        self.assertEqual([row[0] for row in self.rows_of(window, "曲目")], ["夜來香", "將進酒"])

    def press_card(self, window: AppWindow, title: str):
        """按一張卡片的第一顆按鈕；兩張卡片上都有「選資料夾…」"""
        welcome = window._catalog.welcome
        cards = {"放第一份譜進來": 0, "搬舊的譜庫進來": -1}
        buttons = [each for each in welcome.findChildren(QAbstractButton) if each.text() == "選資料夾…"]
        QTest.mouseClick(buttons[cards[title]], Qt.LeftButton)
        self.app.processEvents()

    def test_signing_in_and_choosing_on_the_same_page(self):
        """登入了還沒選的時候寫「沒選譜庫」，不寫「已上傳」；在同一頁就選得了"""
        window = self.open_window()
        self.click(window, "登入 Google")
        self.wait_for(lambda: self.button_there(window, "打開"), "找到譜庫")
        self.assertTrue(self.is_there(window, "登入了，選一個譜庫"))
        self.assertIn("譜庫還是空的", self.words_on(window))
        self.assertTrue(self.button_there(window, "沒選譜庫"))
        for words in ("已上傳", "沒登入"):
            self.assertFalse(self.button_there(window, words))
        self.click(window, "打開")
        self.finish_jobs()
        self.assertEqual(len(self.rows_of(window, "曲目")), 4)
        self.assertTrue(self.button_there(window, "已上傳"))

    def test_a_new_catalog_made_there_is_the_one_in_use(self):
        window = self.open_window()
        self.click(window, "登入 Google")
        self.wait_for(lambda: self.button_there(window, "打開"), "找到譜庫")
        name = next(each for each in window.findChildren(QLineEdit) if each.accessibleName() == "新譜庫的名稱" and each.isVisible())
        self.type_words(name, "測試用譜庫")
        self.click(window, "開一個新的")
        self.wait_for(lambda: self.is_there(window, "開好「測試用譜庫」"), "開好")
        self.finish_jobs()
        self.wait_for(lambda: self.is_there(window, "現在這個"), "這一頁說用的是它")
        self.assertIn("譜庫還是空的", self.words_on(window))

    def test_a_catalog_not_read_yet_is_not_called_empty(self):
        window = self.open_window()
        self.click(window, "登入 Google")
        self.wait_for(lambda: self.button_there(window, "打開"), "找到譜庫")
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=1000)
        self.click(window, "打開")
        self.finish_jobs()
        self.assertNotIn("譜庫還是空的", self.words_on(window))
        self.assertTrue(self.button_there(window, "離線"))

    def test_no_performance_yet_says_how_to_begin(self):
        window = self.open_window()
        self.click(window, "演出")
        self.assertIn("還沒有演出", self.words_on(window))
        buttons = [each for each in window.findChildren(QAbstractButton) if each.text() == "新演出" and each.isVisible()]
        QTest.mouseClick(buttons[-1], Qt.LeftButton)
        self.app.processEvents()
        self.assertNotIn("還沒有演出", self.words_on(window))
        self.assertEqual(len(self.catalogs.core.view.concerts.entries), 1)

    def test_the_page_is_tidy_and_the_keyboard_reaches_it(self):
        window = self.open_window()
        for language in ("zh_TW", "en"):
            window._choose_language(language)
            for is_signed_in in (False, True):
                if is_signed_in and not self.catalogs.signed_in:
                    self.click(window, t("google.sign_in.google"))
                    self.wait_for(lambda: self.button_there(window, t("google.page.open")), "找到譜庫")
                    self.wait_for(lambda: window._catalog.library._finding is None, "找完")
                with self.subTest(language=language, is_signed_in=is_signed_in):
                    self.assertEqual(layout_problems(window.centralWidget()), [])
                    self.assertEqual(out_of_keyboard_reach(window), [])


class ArrivingWindowTestCase(GoogleWindowTestCase):
    """沒登入時整理了幾首，接上現有版本的泠靈建的那個譜庫"""

    def add_local(self, title: str, *files: str, folder: str = "") -> str:
        """沒登入時匯入一首"""
        core = self.open_core()
        path = score_folder(self.outside, folder or title, *(files or (f"01-{title}-梆笛.pdf",)))
        return core.import_piece(read_as_one(core, [path]).chosen())

    def connected(self) -> AppWindow:
        """登入、選那個譜庫，背後的事都做完"""
        window = self.open_window()
        window._choose_library()
        window._sign_in.start()
        self.wait_for(lambda: self.button_there(window, "打開"), "找到譜庫")
        self.click(window, "打開")
        self.finish_jobs()
        self.catalogs.core.mark_seen()  # 那個譜庫裡有一格看不懂的，跟這裡無關
        self.app.processEvents()
        return window

    def hide_toast(self, window: AppWindow):
        """下方那句話說完了"""
        window._toast.hide()
        self.app.processEvents()

    def titles(self) -> list:
        """譜庫裡的曲目"""
        return [entry.title for entry in self.catalogs.core.view.pieces]


class TestArriving(ArrivingWindowTestCase):
    """不必問的自己放進去"""

    def test_what_was_only_here_goes_in_and_says_so(self):
        self.add_local("將進酒")
        window = self.connected()
        self.assertIn("將進酒", self.titles())
        self.hide_toast(window)
        self.wait_for(lambda: self.is_there(window, "這台電腦上的 1 首放進來了"), "說放進來多少")
        self.click(window._toast, "復原")
        self.assertNotIn("將進酒", self.titles())
        self.assertIn("這台電腦上的 1 首還沒放進這個譜庫", self.words_on(window))
        self.click(window, "先不理")
        window._open_status()
        self.assertIn("這台電腦上的 1 首還沒放進這個譜庫", self.words_on(window._panel))
        self.click(window._panel, "放進來")
        self.wait_for(lambda: "將進酒" in self.titles(), "再放一次")
        self.assertFalse(self.is_there(window, "還沒放進這個譜庫"))

    def test_instruments_and_deleted_pieces_are_told_as_well(self):
        """沒有曲目直接放的：改過的樂器與刪掉的曲目放進來、拿回去了都說，從上方或狀態那一塊再放"""
        self.add_local("望春風", "01-望春風-曲笛.pdf")
        core = self.open_core()
        gone = core.import_piece(PieceImport("夜深沉", "", "", (VoiceImport("口風琴", ""),)))
        core.set_instrument_section(core.view.piece(gone).voices[0].instrument_id, OrchestraType.CHINESE, "低音")
        core.remove_piece(gone)
        window = self.connected()
        self.hide_toast(window)
        self.wait_for(lambda: self.is_there(window, "這台電腦上改過的樂器、刪掉的曲目等放進來了"), "說放進來什麼")
        self.click(window._toast, "復原")
        self.assertEqual(self.catalogs.core.thrown, ())
        told = "這台電腦上改過的樂器、刪掉的曲目等還沒放進這個譜庫"
        self.assertIn(told, self.words_on(window))
        self.assertTrue(self.is_there(window, "「望春風」跟譜庫裡的同名"), "要選的那一首另外說")
        for each in [each for each in window.findChildren(QAbstractButton) if each.text() == "先不理" and each.isVisible()]:
            QTest.mouseClick(each, Qt.LeftButton)
        self.app.processEvents()
        self.assertFalse(self.is_there(window, "還沒放進這個譜庫"))
        window._open_status()
        self.assertIn(told, self.words_on(window._panel))
        self.click(window._panel, "放進來")
        self.wait_for(lambda: [entry.name for entry in self.catalogs.core.thrown] == ["夜深沉"], "再放一次")
        self.assertFalse(self.is_there(window, "還沒放進這個譜庫"))

    def test_the_undo_in_the_message_only_undoes_that(self):
        """說放進來之後人又改了別的：那句話不附復原"""
        self.add_local("將進酒")
        window = self.connected()
        self.catalogs.core.set_info("b0000002", "", "", InfoField.NOTES, "下半年要演")
        self.hide_toast(window)
        self.wait_for(lambda: self.is_there(window, "放進來了"), "說放進來多少")
        self.assertFalse(self.button_there(window._toast, "復原"))

    def test_changing_to_the_other_catalog_and_back(self):
        """設定裡換到另一個再換回來：各有各的，還沒送的也在"""
        self.add_local("將進酒")
        window = self.connected()
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=10 ** 6)
        self.catalogs.core.create_piece("還沒送的")
        self.google.stop_failing()
        other = self.catalogs.create("第二個譜庫")
        window._use_library(other, False)
        self.finish_jobs()
        self.assertIn("譜庫還是空的", self.words_on(window))
        self.click(window, "設定")
        self.click(window, "換一個")
        self.wait_for(lambda: self.button_there(window, "打開"), "找到譜庫")
        self.click(window, "打開")
        self.finish_jobs()
        self.assertIn("還沒送的", self.titles())
        self.jobs.advance(60)
        rows = self.google.spreadsheets[self.released.spreadsheet].rows("曲目")
        self.assertIn("還沒送的", [row[2] for row in rows])

    def test_what_could_not_be_written_says_why_and_can_be_tried_again(self):
        self.add_local("將進酒")
        self.files = FailingWrites()
        window = self.open_window()
        window._choose_library()
        window._sign_in.start()
        self.wait_for(lambda: self.button_there(window, "打開"), "找到譜庫")
        self.click(window, "打開")
        self.jobs.step()  # 讀好了，還沒放
        with mock.patch.object(FileService, "copy_counting_md5", side_effect=OSError(28, "No space left on device")):
            self.finish_jobs()
        self.assertTrue(self.is_there(window, "這台電腦上的還沒放進譜庫：磁碟滿了"), self.words_on(window))
        self.check_told_after_dismissing(window, "這台電腦上的還沒放進譜庫：磁碟滿了")
        self.click(window._panel, "再試一次")
        self.wait_for(lambda: "將進酒" in self.titles(), "再放一次")
        self.assertFalse(self.is_there(window, "還沒放進譜庫"))

    def check_told_after_dismissing(self, window: AppWindow, reason: str):
        """沒放成的按了「先不理」：最左欄不說已上傳，狀態那一塊還說得出原因；停在打開著的那一塊"""
        self.catalogs.core.mark_seen()  # 那個譜庫裡有一格看不懂的，跟這裡無關
        self.app.processEvents()
        self.click(window, "先不理")
        self.assertFalse(self.is_there(window, reason))
        self.assertTrue(self.button_there(window, "沒放進來"))
        window._open_status()
        self.app.processEvents()
        self.assertIn("沒登入時整理的沒有都放進來，其他的都傳到 Google 了", self.words_on(window._panel))
        self.assertIn(reason, self.words_on(window._panel))

    def test_what_could_not_be_read_is_still_told_after_it_was_dismissed(self):
        """有一首的譜檔讀不到：其他的放進來了也不說都好了，讀得到之後從狀態那一塊再試"""
        bad = self.add_local("將進酒")
        core = self.open_core()
        self.files = Unreadable(core.score_path(core.view.piece(bad).voices[0].md5))
        self.add_local("夜來香")
        window = self.connected()
        self.jobs.advance(60)
        self.app.processEvents()
        self.check_told_after_dismissing(window, "「將進酒」的檔讀不到，沒有放進譜庫")
        self.files.heal()
        self.click(window._panel, "再試一次")
        self.wait_for(lambda: "將進酒" in self.titles(), "再放一次")
        self.jobs.advance(60)
        self.app.processEvents()
        self.assertTrue(self.button_there(window, "已上傳"))

    def test_a_notice_that_was_dismissed_or_is_being_pressed_stays_when_another_one_changes(self):
        """兩條提示各管各的：一條變了，按過「先不理」的另一條不會又跳出來，按著的按鈕也不會被換掉"""
        bad = self.add_local("將進酒")
        core = self.open_core()
        path = core.score_path(core.view.piece(bad).voices[0].md5)
        self.files = Unreadable(path)
        self.add_local("夜來香")
        window = self.connected()
        self.hide_toast(window)
        unreadable = "「將進酒」的檔讀不到"
        self.click(window, "先不理")
        self.assertFalse(self.is_there(window, unreadable))
        self.catalogs.core.undo()
        self.app.processEvents()
        self.assertTrue(self.is_there(window, "還沒放進這個譜庫"))
        self.assertFalse(self.is_there(window, unreadable), "那一條沒有變")
        button = self.button(window, "放進來")
        self.files.heal()
        self.catalogs.core.start()  # 又讀得到了，自己放進來
        self.finish_jobs()
        self.assertEqual(self.catalogs.core.arrivals.unreadable, ())
        self.assertIs(self.button(window, "放進來"), button)

    def test_an_empty_catalog_waiting_for_them_is_not_called_empty(self):
        """選了新開的譜庫，抄到一半：說會放進來幾首，不說譜庫還是空的"""
        self.add_local("將進酒")
        window = self.open_window()
        window._choose_library()
        window._sign_in.start()
        self.wait_for(lambda: self.button_there(window, "打開"), "找到譜庫")
        window._use_library(self.catalogs.create("第二個譜庫"), True)
        self.jobs.step()
        self.app.processEvents()
        self.assertNotIn("譜庫還是空的", self.words_on(window))
        self.assertTrue(self.is_there(window, "這台電腦上的 1 首會放進來"))
        self.finish_jobs()
        self.assertEqual(self.titles(), ["將進酒"])


class TestArrivingWhileWorking(ArrivingWindowTestCase):
    """選好譜庫、還沒放完的時候人已經在改：「復原」拿回去的是人剛做的那一件，不是背後放進來的"""

    def setUp(self):
        super().setUp()
        for title in ("將進酒", "夜來香"):
            self.add_local(title)
        self.window = self.open_window()
        self.window._choose_library()
        self.window._sign_in.start()
        self.wait_for(lambda: self.button_there(self.window, "打開"), "找到譜庫")
        self.click(self.window, "打開")
        while self.catalogs.core.status.never_read:  # 讀好了，還沒放
            self.jobs.step()
        self.app.processEvents()
        self.before = self.titles()

    def write_notes(self, words: str):
        """改望春風的備註"""
        self.catalogs.core.set_info("b0000002", "", "", InfoField.NOTES, words)
        self.window.say("改好了", undoable=True)
        self.app.processEvents()

    @property
    def notes(self) -> str:
        """望春風的備註"""
        return self.catalogs.core.view.rows[SHEET_PIECES]["b0000002"]["notes"]

    def arrive(self):
        """背後放進來了"""
        self.jobs.advance(5)
        self.finish_jobs()
        self.assertEqual(self.titles(), [*self.before, "將進酒", "夜來香"])

    def test_undo_takes_back_what_was_just_done(self):
        """放進來時下方還說著剛改的那件事：那句話的復原、最左欄的都是改回那一件；再按一次才輪到放進來的"""
        was = self.notes
        for undo in (lambda: self.click(self.window._toast, "復原"), self.window.undo):
            with self.subTest(undo=undo):
                self.write_notes("下半年要演")
                if self.titles() == self.before:
                    self.arrive()
                undo()
                self.app.processEvents()
                self.assertEqual((self.notes, self.titles()), (was, [*self.before, "將進酒", "夜來香"]))
        self.catalogs.core.redo()
        self.assertEqual(self.notes, "下半年要演")
        for _time in range(2):
            self.catalogs.core.undo()
        self.assertEqual(self.titles(), self.before)

    def test_it_arrives_while_the_button_is_held(self):
        """按著「復原」時才放進來"""
        was = self.notes
        self.write_notes("下半年要演")
        self.hold_button(self.window._undo_button, self.arrive)
        self.assertEqual((self.notes, self.titles()), (was, [*self.before, "將進酒", "夜來香"]))

    def test_what_arrived_is_told_before_it_is_taken_back(self):
        """這次打開之後沒有改過什麼：還沒說放進來了就按復原，先說；說了之後再按才拿回去"""
        self.hide_toast(self.window)
        self.window.say("別的事")
        self.arrive()
        self.assertNotIn("放進來了", "".join(self.words_on(self.window._toast)))
        self.window.undo()
        self.app.processEvents()
        self.assertIn("這台電腦上的 2 首放進來了", self.words_on(self.window._toast))
        self.assertEqual(self.titles(), [*self.before, "將進酒", "夜來香"])
        self.window.undo()
        self.assertEqual(self.titles(), self.before)

    def test_pressing_undo_twice_tells_before_taking_them_back(self):
        """人改了一件、背後放進來還沒說：連按兩次復原，第一次改回那一件，第二次先說放進來了；再按才拿回去"""
        was = self.notes
        self.write_notes("下半年要演")
        self.arrive()
        placed = [*self.before, "將進酒", "夜來香"]
        for notes, titles, told in ((was, placed, "復原了"), (was, placed, "這台電腦上的 2 首放進來了"), (was, self.before, "復原了")):
            QTest.mouseClick(self.window._undo_button, Qt.LeftButton)
            self.app.processEvents()
            self.assertEqual((self.notes, self.titles()), (notes, titles))
            self.assertIn(told, self.words_on(self.window._toast))

    def test_an_earlier_step_is_not_mistaken_for_it(self):
        """上次打開時改的還復原得了：按著「復原」時才放進來的，不會變成拿回放進來的"""
        self.write_notes("上次改的")
        self.window.close()
        self.window = self.open_window()
        self.hide_toast(self.window)
        self.hold_button(self.window._undo_button, self.arrive)
        self.assertEqual((self.notes, self.titles()), ("上次改的", [*self.before, "將進酒", "夜來香"]))


class TestChoosingAnother(ArrivingWindowTestCase):
    """選錯了譜庫，按復原之後馬上換另一個"""

    TITLES = ("將進酒", "夜來香")

    def taken_back(self) -> AppWindow:
        """放進那個譜庫、傳上去了，剛按了「復原」；另外開了一個 self.other"""
        for title in self.TITLES:
            self.add_local(title)
        window = self.connected()
        self.jobs.advance(60)
        self.other = self.catalogs.create("第二個譜庫")
        self.hide_toast(window)
        self.wait_for(lambda: self.is_there(window, "放進來了"), "說放進來多少")
        self.click(window._toast, "復原")
        return window

    def on_google(self, spreadsheet_id: str) -> list:
        """Google 上的一個譜庫裡有哪幾首是沒登入時整理的"""
        rows = self.google.spreadsheets[spreadsheet_id].rows("曲目")[1:]
        return [row[2] for row in rows if any(row) and row[2] in self.TITLES]

    def in_drive(self, root: str) -> list:
        """一個譜庫的根資料夾底下，還沒丟進垃圾桶的 PDF 與曲目資料夾，只看沒登入時整理的那幾首"""
        items, found = self.google.drive._items, []
        for item in items.values():
            above = item
            while above.id != root and above.parents and above.parents[0] in items:
                above = items[above.parents[0]]
            if above.id == root and not item.trashed and any(title in item.name for title in self.TITLES):
                found.append(item.name)
        return sorted(found)

    def waiting_line(self, window: AppWindow) -> str:
        """上方等著換的那一句；沒有時是空字串"""
        return next((text for text in self.words_on(window._notices) if "就打開「第二個譜庫」" in text), "")

    def work_until(self, window: AppWindow, happened) -> None:
        """背後的事一件一件做，到 happened 為止"""
        for _time in range(3000):
            self.app.processEvents()
            if happened():
                return
            self.jobs.one_more()
        self.fail(f"等不到：{self.words_on(window)}")

    def test_they_leave_the_first_one_before_the_other_opens(self):
        """列、譜與空的資料夾都從原本的譜庫拿掉了才換，等的時候說還剩幾份"""
        window = self.taken_back()
        root = self.released.root
        self.assertEqual(len(self.in_drive(root)), 4, "兩首各一份譜、一個資料夾")
        window._use_library(self.other, False)
        self.app.processEvents()
        self.assertEqual(self.catalogs.spreadsheet_id, self.released.spreadsheet, "還沒拿掉")
        self.assertEqual(self.waiting_line(window), "正在從 Google 拿掉剛拿回去的，還剩 2 份，好了就打開「第二個譜庫」")
        for language in ("en", "zh_TW"):
            window._choose_language(language)
            self.assertEqual(layout_problems(window._notices), [])
            self.assertEqual(out_of_keyboard_reach(window), [])
        self.work_until(window, lambda: self.catalogs.spreadsheet_id == self.other.spreadsheet_id)
        self.assertEqual((self.on_google(self.released.spreadsheet), self.in_drive(root)), ([], []), "換過去的那一刻都拿掉了")
        self.assertEqual(self.waiting_line(window), "")
        self.assertIn("打開了「第二個譜庫」", self.words_on(window._toast))
        self.assertFalse(self.is_there(window, "還留著"))
        self.finish_jobs()
        self.jobs.advance(60)
        self.assertEqual(self.titles(), list(self.TITLES))
        self.assertEqual(self.on_google(self.other.spreadsheet_id), list(self.TITLES))

    def test_many_scores_are_counted_down_while_waiting(self):
        """很多份的時候，還剩幾份一直在變，按鈕留在原地"""
        for number in range(10):
            self.add_local(f"將進酒{number}")
        window = self.taken_back()
        window._use_library(self.other, False)
        self.app.processEvents()
        button, told = self.button(window, "現在就打開"), []

        def is_open() -> bool:
            """換過去了；順便記下每一刻寫什麼"""
            line = self.waiting_line(window)
            if line and line not in told[-1:]:
                told.append(line)
                self.assertIs(self.button(window, "現在就打開"), button)
            return self.catalogs.spreadsheet_id == self.other.spreadsheet_id
        self.work_until(window, is_open)
        counts = [int(line.partition("還剩 ")[2].partition(" 份")[0]) for line in told if "還剩" in line]
        self.assertEqual((counts[0], counts), (12, sorted(counts, reverse=True)))
        self.assertGreater(len(counts), 5)
        self.assertEqual(self.in_drive(self.released.root), [])

    def test_it_opens_after_what_the_person_is_doing(self):
        """拿完的那一刻正在匯入：上方寫做完就打開，做完自己換過去；等的時候按「現在就打開」也一樣"""
        for is_pressed in (False, True):
            with self.subTest(is_pressed=is_pressed):
                self.setUp()
                window = self.taken_back()
                window._use_library(self.other, False)
                with mock.patch.object(type(window._catalog), "may_switch", return_value=False):
                    if is_pressed:
                        self.click(window, "現在就打開")
                        self.assertIn("正在匯入，做完再換譜庫", self.words_on(window._toast))
                    else:
                        self.work_until(window, lambda: self.in_drive(self.released.root) == [])
                        self.jobs.advance(5)
                    self.app.processEvents()
                    self.assertEqual(self.waiting_line(window), "做完手上的，就打開「第二個譜庫」")
                    self.assertEqual(self.catalogs.spreadsheet_id, self.released.spreadsheet)
                self.wait_for(lambda: self.catalogs.spreadsheet_id == self.other.spreadsheet_id, "匯入完換過去")
                self.assertEqual(self.waiting_line(window), "")
                window.close()

    def test_what_kept_it_from_opening_leaves_the_notice(self):
        """打到一半的字存不下來：原因說了，換譜庫的那一條也還在，好了再按就換"""
        window = self.taken_back()
        window._use_library(self.other, False)
        with mock.patch.object(type(window._catalog), "may_leave_info", return_value=False):
            self.work_until(window, lambda: self.is_there(window, "還沒打開「第二個譜庫」"))
            self.jobs.advance(5)
            self.app.processEvents()
            self.assertEqual(self.catalogs.spreadsheet_id, self.released.spreadsheet)
        self.assertTrue(self.is_there(window, "還沒打開「第二個譜庫」"))
        self.click(window, "現在就打開")
        self.assertEqual(self.catalogs.spreadsheet_id, self.other.spreadsheet_id)
        self.assertFalse(self.is_there(window, "還沒打開"))

    def test_it_says_so_while_google_asks_to_wait(self):
        """丟到一半達到用量上限：還等著，說要過一會兒，接著丟完才換"""
        window = self.taken_back()
        window._use_library(self.other, False)
        self.work_until(window, lambda: self.on_google(self.released.spreadsheet) == [])
        self.google.fail_next(CatalogErrorKind.RATE_LIMITED, times=60)
        self.work_until(window, lambda: "Google 要過一會兒才能接著拿掉" in self.waiting_line(window))
        self.assertEqual(self.catalogs.spreadsheet_id, self.released.spreadsheet)
        self.google.stop_failing()
        self.work_until(window, lambda: self.catalogs.spreadsheet_id == self.other.spreadsheet_id)
        self.assertEqual(self.in_drive(self.released.root), [])

    def test_deleting_a_piece_by_hand_does_not_hold_up_the_change(self):
        """沒有拿回什麼、只是自己刪了一首：照舊馬上換，下次打開接著送"""
        window = self.connected()
        self.other = self.catalogs.create("第二個譜庫")
        self.catalogs.core.remove_piece("b0000002")
        window._use_library(self.other, False)
        self.assertEqual(self.catalogs.spreadsheet_id, self.other.spreadsheet_id)
        self.assertFalse(self.is_there(window, "還留著"))

    def test_what_matters_is_still_readable_in_a_narrow_window(self):
        """視窗最窄、曲名長、好幾首：看得到還留著幾份、什麼時候才會拿掉；截掉的是曲名"""
        for number in range(3):
            self.add_local(f"將進酒第{number}組曲幻想曲")
        window = self.taken_back()
        window.resize(900, 640)
        window._use_library(self.other, False)
        self.click(window, "現在就打開")
        for language, wanted in (("zh_TW", "還留著 5 份譜，下次打開才會拿掉"), ("en", "5 score(s) stay in “華夏國樂社譜庫” until you open it again")):
            with self.subTest(language=language):
                window._choose_language(language)
                self.app.processEvents()
                line = next(each for each in window._notices.findChildren(ShortText) if wanted in each.text())
                shown = line.fontMetrics().elidedText(line.text(), Qt.ElideRight, line.contentsRect().width())
                self.assertIn(wanted, shown)

    def open_first(self, window: AppWindow) -> None:
        """換回原本的那個譜庫"""
        found = []
        self.catalogs.find(found.append)
        window._use_library(next(each for each in found if each.spreadsheet_id == self.released.spreadsheet), False)

    def test_without_a_network_it_opens_and_says_what_is_left_behind(self):
        """斷線送不了：照樣換，說出原本那個還留著幾份、哪幾首；連上之後打開它就拿掉"""
        window = self.taken_back()
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=10 ** 6)
        window._use_library(self.other, False)
        self.jobs.advance(5)
        self.app.processEvents()
        self.assertEqual(self.catalogs.spreadsheet_id, self.other.spreadsheet_id)
        told = "「華夏國樂社譜庫」還留著 2 份譜，下次打開才會拿掉：「將進酒」、「夜來香」"
        self.assertIn(told, self.words_on(window))
        self.google.stop_failing()
        self.jobs.advance(120)
        self.app.processEvents()
        self.assertEqual(self.titles(), list(self.TITLES))
        self.assertEqual(self.on_google(self.released.spreadsheet), list(self.TITLES))
        self.open_first(window)
        self.assertNotIn(told, self.words_on(window))
        self.jobs.advance(60)
        self.assertEqual((self.on_google(self.released.spreadsheet), self.in_drive(self.released.root)), ([], []))

    def test_scores_left_in_drive_are_told_when_it_stops_halfway(self):
        """列已經拿掉、譜丟到一半：斷線、登入過期、按「現在就打開」都照換，說出 Drive 還留著幾份；再打開才丟完"""
        ways = {
            "斷線": lambda window: self.google.fail_next(CatalogErrorKind.OFFLINE, times=10 ** 6),
            "登入過期": lambda window: self.google.fail_next(CatalogErrorKind.SIGN_IN, times=10 ** 6),
            "現在就打開": lambda window: self.click(window, "現在就打開"),
        }
        for name, interrupt in ways.items():
            with self.subTest(way=name):
                self.setUp()
                window = self.taken_back()
                window._use_library(self.other, False)
                self.work_until(window, lambda: self.on_google(self.released.spreadsheet) == [])
                self.assertEqual(self.catalogs.spreadsheet_id, self.released.spreadsheet, "譜還沒丟完")
                interrupt(window)
                self.jobs.advance(5)
                self.app.processEvents()
                self.assertEqual(self.catalogs.spreadsheet_id, self.other.spreadsheet_id)
                left = len([each for each in self.in_drive(self.released.root) if each.endswith(".pdf")])
                self.assertGreater(left, 0)
                self.assertIn(f"「華夏國樂社譜庫」的 Drive 還留著 {left} 份譜，下次打開才會拿掉", self.words_on(window))
                self.google.stop_failing()
                self.catalogs.sign_in()
                self.open_first(window)
                self.jobs.advance(120)
                self.assertEqual(self.in_drive(self.released.root), [])
                window.close()

    def test_the_wait_can_be_skipped_or_given_up(self):
        window = self.taken_back()
        window._use_library(self.other, False)
        self.app.processEvents()
        line = next(
            each.parentWidget() for each in window.findChildren(QAbstractButton) if each.text() == "先不理" and self.is_there(
                each.parentWidget(), "就打開「第二個譜庫」",
            )
        )
        self.click(line, "先不理")
        self.jobs.advance(10)
        self.app.processEvents()
        self.assertEqual(self.catalogs.spreadsheet_id, self.released.spreadsheet, "不換了")
        self.catalogs.core.redo()
        self.jobs.advance(60)
        self.catalogs.core.undo()
        window._use_library(self.other, False)
        self.app.processEvents()
        self.click(window, "現在就打開")
        self.assertEqual(self.catalogs.spreadsheet_id, self.other.spreadsheet_id)
        self.assertTrue(self.is_there(window, "還留著 2 份譜，下次打開才會拿掉：「將進酒」、「夜來香」"), self.words_on(window))


class TestKeptInAnother(ArrivingWindowTestCase):
    """放進一個譜庫之後沒按復原，直接換到另一個：說得出東西在哪裡"""

    TOLD = "沒登入時整理的放在「華夏國樂社譜庫」了"

    def changed(self) -> AppWindow:
        """放進了一首，換到剛開的第二個譜庫"""
        self.add_local("將進酒")
        window = self.connected()
        self.other = self.catalogs.create("第二個譜庫")
        window._use_library(self.other, True)
        self.finish_jobs()
        return window

    def test_it_says_where_they_are_and_puts_them_here_too(self):
        window = self.changed()
        self.assertTrue(self.is_there(window, self.TOLD), self.words_on(window))
        self.click(window, "也放進這裡")
        self.assertFalse(self.is_there(window, self.TOLD))
        self.finish_jobs()
        self.wait_for(lambda: self.titles() == ["將進酒"], "放進來")
        self.hide_toast(window)
        self.wait_for(lambda: self.is_there(window, "這台電腦上的 1 首放進來了"), "說放進來多少")
        window._open_status()
        self.assertFalse(self.is_there(window._panel, self.TOLD))

    def test_after_it_was_dismissed_the_status_still_says_it(self):
        """按了「先不理」：狀態那一塊還有，譜庫有曲目之後打開時不再在上方說；換回去就不說了"""
        window = self.changed()
        self.click(window, "先不理")
        self.assertFalse(self.is_there(window, self.TOLD))
        window._open_status()
        self.assertTrue(self.is_there(window._panel, self.TOLD))
        window._panel.close()
        self.catalogs.core.create_piece("新開的第一首")
        window.close()
        window = self.open_window()
        self.finish_jobs()
        self.assertFalse(self.is_there(window, self.TOLD))
        window._open_status()
        self.click(window._panel, "也放進這裡")
        self.finish_jobs()
        self.assertEqual(self.titles(), ["新開的第一首", "將進酒"])
        found = []
        self.catalogs.find(found.append)
        window._use_library(next(each for each in found if each.spreadsheet_id == self.released.spreadsheet), False)
        self.finish_jobs()
        window._open_status()
        self.assertFalse(self.is_there(window, "沒登入時整理的放在"))
        self.assertFalse(self.is_there(window._panel, "沒登入時整理的放在"))

    def test_when_nothing_can_tell_it_asks_instead_of_putting_them_in_again(self):
        """記著放在哪裡的檔壞了，原本的譜庫在這台電腦上也讀不出來：不自己放，上方與狀態那一塊都說，人按了才放"""
        window = self.changed()
        window.close()
        for path in (os.path.join("local", "home.json"), os.path.join(self.released.spreadsheet, "catalog.json")):
            with open(os.path.join(os.path.dirname(self.catalog), path), "w", encoding="utf-8") as f:
                f.write("{")
        window = self.open_window()
        self.finish_jobs()
        self.assertEqual(self.titles(), [])
        told = "看不出沒登入時整理的放過沒有，先沒有放進來"
        self.assertTrue(self.is_there(window, told), self.words_on(window))
        window._open_status()
        self.assertTrue(self.is_there(window._panel, told))
        window._panel.close()
        self.click(window, "放進這裡")
        self.finish_jobs()
        self.assertEqual(self.titles(), ["將進酒"])
        self.assertFalse(self.is_there(window, told))

    def test_the_notice_is_tidy_and_the_keyboard_reaches_it(self):
        window = self.changed()
        for language in ("zh_TW", "en"):
            window._choose_language(language)
            with self.subTest(language=language):
                self.assertTrue(self.button_there(window, t("arrivals.here_too")))
                self.assertEqual(layout_problems(window.centralWidget()), [])
                self.assertEqual(out_of_keyboard_reach(window), [])


class TestAsking(ArrivingWindowTestCase):
    """同名的在畫面上選"""

    def ask(self) -> AppWindow:
        """兩首同名的，打開第一首來選"""
        self.add_local("望春風", "01-望春風-梆笛.pdf", "02-望春風-曲笛.pdf")
        self.add_local("花好月圓")
        window = self.connected()
        self.assertIn("這台電腦上有 2 首跟譜庫裡的同名，還沒放進來", self.words_on(window))
        self.jobs.advance(60)
        self.app.processEvents()
        self.assertTrue(self.button_there(window, "有要選的"))
        self.assertFalse(self.button_there(window, "已上傳"), "那兩首還沒有放進來")
        self.click(window, "選是哪一種")
        return window

    def test_one_after_another(self):
        window = self.ask()
        self.assertIn("跟譜庫同名的", self.words_on(window))
        self.assertEqual([row[0] for row in self.rows_of(window, QUESTION)], ["用這台電腦的譜", "用譜庫的譜", "兩個版本都留", "不是同一首"])
        self.assertEqual(self.rows_of(window, QUESTION)[1][1], "譜庫有 3 份，這台多的 1 份也放進去")
        self.assertFalse(self.button(window, "好").isEnabled())
        self.click_words(window, QUESTION, "用這台電腦的譜")
        self.click(window, "好")
        self.wait_for(lambda: self.is_there(window, "這台電腦上的「花好月圓」，跟譜庫裡的："), "接著問下一首")
        self.assertIn("放在一起了", self.words_on(window))
        self.assertFalse(self.button(window, "好").isEnabled())
        self.click_words(window, QUESTION, "不是同一首")
        composer = next(each for each in window.findChildren(QLineEdit) if each.accessibleName() == "作曲家" and each.isVisible())
        self.type_words(composer, "某人")
        self.click(window, "好")
        self.wait_for(lambda: self.is_there(window, "「花好月圓」留著兩首"), "都選好")
        self.assertNotIn("跟譜庫同名的", self.words_on(window))
        self.assertEqual(self.titles().count("花好月圓"), 2)
        self.assertFalse(self.is_there(window, "還沒放進來"))

    def test_undo_brings_the_question_back(self):
        window = self.ask()
        self.click_words(window, QUESTION, "用這台電腦的譜")
        self.click(window, "好")
        self.wait_for(lambda: self.is_there(window, "放在一起了"), "放好")
        self.click(window._toast, "復原")
        self.assertEqual(sorted(twin.title for twin in self.catalogs.core.twins), ["望春風", "花好月圓"])

    def test_going_elsewhere_while_it_is_being_put_in(self):
        """放到一半去設定：不拉回來；再按一次也不會放兩次，換不了譜庫"""
        window = self.ask()
        self.click_words(window, QUESTION, "用這台電腦的譜")
        slow = SlowCopies()
        store = self.catalogs.core._store
        with mock.patch.object(store, "_files", slow):
            self.click(window, "好")
            self.wait_for(slow.waiting.is_set, "開始抄")
            self.assertFalse(self.button(window, "好").isEnabled())
            self.assertFalse(self.button(window, "取消").isEnabled())
            self.assertFalse(window._catalog.may_switch())
            window.go(Place.SETTINGS)
            slow.release()
            self.wait_for(lambda: self.is_there(window, "放在一起了"), "放好")
        self.assertTrue(self.button(window, "設定").isChecked())
        self.assertEqual([twin.title for twin in self.catalogs.core.twins], ["花好月圓"])

    def test_the_catalog_changing_while_the_button_is_held(self):
        """按著「好」的時候，那一首在背後刪掉了：放開不算"""
        window = self.ask()
        self.click_words(window, QUESTION, "用這台電腦的譜")
        self.hold_button(self.button(window, "好"), lambda: self.catalogs.core.remove_piece("b0000002"))
        self.assertNotIn("放在一起了", self.words_on(window))
        self.assertEqual(self.titles().count("望春風"), 0)

    def test_several_editions_are_asked_one_by_one(self):
        mine = self.add_local("望春風", "01-望春風-梆笛.pdf", folder="甲")
        core = self.open_core()
        draft = read_as_one(core, [score_folder(self.outside, "乙", "01-望春風-梆笛.pdf")])
        answer = core.view.question(draft.wanted, Choice(way=Way.EDITION, name="大字版", old_name="手抄本")).answer
        core.import_pieces([[draft.chosen(answer)]])
        window = self.connected()
        self.assertIn("這台電腦上的「望春風」跟譜庫裡的同名，還沒放進來", self.words_on(window))
        self.click(window, "選是哪一種")
        self.assertTrue(self.is_there(window, "這台的「手抄本」，第 1 個版本，共 2 個"))
        self.click_words(window, QUESTION, "用這台電腦的譜")
        self.click(window, "下一個版本")
        self.assertTrue(self.is_there(window, "這台的「大字版」，第 2 個版本，共 2 個"))
        self.assertEqual([row[0] for row in self.rows_of(window, QUESTION)], ["兩個版本都留"], "前面換掉的不能再換一次")
        self.click_words(window, QUESTION, "兩個版本都留")
        self.assertTrue(self.button(window, "好").isEnabled(), "名稱照這台原本的填好了")
        self.click(window, "好")
        self.wait_for(lambda: self.is_there(window, "放在一起了"), "放好")
        self.assertEqual([each.name for each in self.catalogs.core.view.piece("b0000002").all_editions], ["手抄本", "大字版"])
        self.assertIsNone(self.catalogs.core.view.piece(mine))

    def test_the_page_is_tidy_and_the_keyboard_reaches_it(self):
        window = self.ask()
        for language in ("zh_TW", "en"):
            window._choose_language(language)
            question = self.drawn_list(window, t("import.question"))
            for row in range(4):
                rect = question.visualItemRect(question.item(row))
                QTest.mouseClick(question.viewport(), Qt.LeftButton, pos=QPoint(60, rect.top() + 12))
                with self.subTest(language=language, row=row):
                    self.assertEqual(layout_problems(window.centralWidget()), [])
                    self.assertEqual(out_of_keyboard_reach(window), [])


if __name__ == "__main__":
    unittest.main()
