# -*- coding: utf-8 -*-
"""
新的主視窗接 Google 上的譜庫：登入、選一個或開一個新的、譜在背後下載、離線照樣打得開；Google 與瀏覽器是替身
"""
import itertools
import os
import shutil
import sys
import unittest
from datetime import datetime
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QLineEdit, QWidget

from core.catalog_columns import SheetTrouble, SheetTroubleKind
from core.catalog_errors import CatalogErrorKind
from core.catalog_scores import ScorePlace
from core.catalog_status import CatalogStatus, LackingScore, StatusKind, Why
from core.constants import LOCALE_EN, LOCALE_ZH_TW
from core.locale import set_locale
from core.piece_info import InfoField
from tests.app_window_case import AppWindowTestCase
from tests.catalog_core_case import score_folder
from tests.page_layout import layout_problems, out_of_keyboard_reach, panel_problems, wider_letters
from tests.released_catalog import add_released_catalog
from ui.app.parts import ShortText
from ui.app.status_panel import StatusPanel
from ui.app.window import AppWindow, Place


class GoogleWindowTestCase(AppWindowTestCase):
    """帳號看得到現有版本的泠靈建的那個譜庫"""

    def setUp(self):
        super().setUp()
        self.google = self.account.google
        self.released = add_released_catalog(self.google)

    def sign_in(self, window: AppWindow):
        """在設定登入 Google，到選譜庫那一頁，等它找完"""
        self.click(window, "設定")
        self.click(window, "登入")
        self.wait_for(lambda: self.is_there(window, "換一個譜庫"), "選譜庫那一頁")
        self.wait_for(lambda: self.button_there(window, "打開"), "找到譜庫")

    def signed_in_window(self) -> AppWindow:
        """登入、選好那個譜庫、譜都下載完的視窗"""
        window = self.open_window()
        self.sign_in(window)
        self.click(window, "打開")
        self.finish_jobs()
        return window

    def finish_jobs(self):
        """背後的事都做完，畫面跟上"""
        self.jobs.finish()
        self.app.processEvents()

    def is_there(self, window: QWidget, words: str) -> bool:
        """畫面上看得到這段字"""
        return any(words in text for text in self.words_on(window))

    def button_there(self, window: QWidget, words: str) -> bool:
        """畫面上有寫著這幾個字的按鈕"""
        self.app.processEvents()
        return any(button.text() == words and button.isVisible() for button in window.findChildren(QAbstractButton))

    def open_panel(self, window: AppWindow, words: str) -> StatusPanel:
        """按最左欄的狀態，打開小面板"""
        self.click(window, words)
        panel = window.findChild(StatusPanel)
        self.assertTrue(panel.isVisible())
        return panel


class TestFirstTime(GoogleWindowTestCase):
    """從沒登入到看得到譜庫裡的曲目，關掉再開沒有網路也打得開"""

    def test_signing_in_choosing_a_catalog_and_opening_it_again_without_a_network(self):
        window = self.open_window()
        self.assertTrue(self.button_there(window, "沒登入"))
        self.sign_in(window)
        self.assertTrue(self.button(window, "譜庫").isChecked())
        self.assertTrue(self.is_there(window, "華夏國樂社譜庫"))
        day = "12/1" if datetime.now().year == 2026 else "2026/12/1"  # 不是今年的連同年
        self.assertTrue(self.is_there(window, f"3 首　{day} 改過"))
        self.click(window, "打開")
        self.assertTrue(self.is_there(window, "打開了「華夏國樂社譜庫」"))
        self.assertTrue(self.is_there(window, "正在讀 Google 上的譜庫"))
        self.jobs.step()
        titles = [row[0] for row in self.rows_of(window, "曲目")]
        self.assertEqual(sorted(titles), sorted(["花好月圓", "望春風", "四季", "將軍令"]))
        panel = self.open_panel(window, "下載中")
        self.assertIn("正在把譜下載到這台電腦，還剩 10 份", self.words_on(panel))
        self.jobs.step()
        self.assertIn("正在把譜下載到這台電腦，還剩 9 份", self.words_on(panel))
        self.finish_jobs()
        self.assertIn("譜庫都傳到 Google 了", self.words_on(panel))
        panel.close()
        window.close()
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=100)
        again = self.open_window()
        self.finish_jobs()
        self.assertTrue(self.button_there(again, "離線"))
        self.assertEqual([row[0] for row in self.rows_of(again, "曲目")], titles)
        core = self.catalogs.core
        for entry in core.view.pieces:
            piece = core.view.piece(entry.id)
            for voice in (piece.score, *piece.voices):
                opens = voice.missing or not voice.md5 or os.path.isfile(core.score_path(voice.md5))
                self.assertTrue(opens, (piece.title, voice.name))
        self.click(again, "設定")
        self.assertTrue(self.is_there(again, "華夏國樂社譜庫"))

    def test_the_piece_that_is_clicked_is_downloaded_first(self):
        window = self.open_window()
        self.sign_in(window)
        self.click(window, "打開")
        self.jobs.step()
        self.app.processEvents()
        self.click_words(window, "曲目", "四季")
        self.jobs.step()
        self.assertEqual([self.google.drive.file(each).name for each in self.google.drive.downloaded], ["01-春-梆笛.pdf"])

    def test_a_score_is_shown_as_soon_as_it_comes_down(self):
        window = self.open_window()
        self.sign_in(window)
        self.click(window, "打開")
        self.jobs.step()
        self.app.processEvents()
        self.click_words(window, "曲目", "望春風")
        self.assertTrue(self.is_there(window, "這台電腦上還沒有總譜"), self.words_on(window))
        self.finish_jobs()
        self.assertFalse(self.is_there(window, "這台電腦上還沒有"), self.words_on(window))

    def test_starting_a_new_catalog(self):
        window = self.open_window()
        self.sign_in(window)
        self.assertFalse(self.button(window, "開一個新的").isEnabled())
        name = next(
            field for field in window.findChildren(QLineEdit) if field.accessibleName() == "新譜庫的名稱" and field.isVisible())
        self.type_words(name, "測試用譜庫")
        QTest.keyClick(name, Qt.Key_Return)
        self.wait_for(lambda: self.is_there(window, "開好「測試用譜庫」，匯入的會放進這裡"), "開好新的譜庫")
        self.finish_jobs()
        self.assertTrue(self.is_there(window, "譜庫還是空的"))
        self.assertTrue(self.button_there(window, "已上傳"))
        self.click(window, "設定")
        self.assertTrue(self.is_there(window, "測試用譜庫"))
        self.assertEqual(len(self.google.drive.files_named("測試用譜庫")), 1)

    def test_a_new_catalog_that_was_not_finished_goes_on_when_pressed_again(self):
        window = self.open_window()
        self.sign_in(window)
        name = next(
            field for field in window.findChildren(QLineEdit) if field.accessibleName() == "新譜庫的名稱" and field.isVisible())
        self.type_words(name, "測試用譜庫")
        self.google.fail_at(self.google.requests + 3, CatalogErrorKind.OFFLINE)
        self.click(window, "開一個新的")
        self.wait_for(lambda: self.is_there(window, "沒有開好：連不上 Google"), "說沒有開好")
        self.assertEqual(name.text(), "測試用譜庫")
        self.click(window, "開一個新的")
        self.wait_for(lambda: self.is_there(window, "開好「測試用譜庫」"), "開好新的譜庫")
        self.assertEqual(len(self.google.drive.files_named("測試用譜庫")), 1)

    def test_what_was_not_imported_yet_is_still_there_after_changing_the_catalog(self):
        window = self.open_window()
        self.picker.chosen_folder = score_folder(self.outside, "將進酒", "01-將進酒-梆笛.pdf", "02-將進酒-二胡.pdf")
        self.choose_import(window, "選資料夾…")
        self.wait_for(lambda: self.button_there(window, "匯入譜庫"), "匯入頁")
        self.sign_in(window)
        self.click(window, "打開")
        self.finish_jobs()
        self.assertIn(["將進酒", "還沒匯入"], self.rows_of(window, "曲目"))
        self.click_words(window, "曲目", "將進酒")
        self.click(window, "匯入譜庫")
        self.wait_for(lambda: "將進酒" in [entry.title for entry in self.catalogs.core.view.pieces], "放進選好的譜庫")


class TestSigningIn(GoogleWindowTestCase):
    """登入沒登入成、取消、過期、登出"""

    def test_a_refused_sign_in_says_why_and_can_be_tried_again(self):
        window = self.open_window()
        self.account.browser.deny()
        self.click(window, "設定")
        self.click(window, "登入")
        self.wait_for(lambda: self.is_there(window, "在瀏覽器按了不允許，沒有登入 Google"), "說沒登入成")
        self.assertTrue(self.button_there(window, "登入"))
        self.assertTrue(self.button_there(window, "重新登入"))

    def test_waiting_for_the_browser_can_be_called_off_from_any_page(self):
        window = self.open_window()
        self.account.browser.stay_silent()
        self.click(window, "設定")
        self.click(window, "登入")
        self.assertTrue(self.is_there(window, "在瀏覽器登入 Google"))
        self.click(window, "演出")
        self.assertTrue(self.is_there(window, "在瀏覽器登入 Google"))
        self.click(window, "取消")
        self.wait_for(lambda: not self.is_there(window, "在瀏覽器登入 Google"), "不等了")
        self.assertFalse(self.is_there(window, "沒有登入 Google"))

    def test_closing_the_window_stops_what_goes_on_behind(self):
        window = self.open_window()
        self.sign_in(window)
        self.click(window, "打開")
        self.assertTrue(self.jobs.busy)
        window.close()
        self.assertTrue(self.jobs.closed)

    def test_the_window_is_gone_before_anything_is_waited_for(self):
        window = self.signed_in_window()
        seen = []

        def wait(*_seconds):
            """等的時候還看得到視窗沒有"""
            seen.append(window.isVisible())
        with mock.patch.object(window._sign_in, "stop", wait), mock.patch.object(window._libraries.card, "stop", wait), \
                mock.patch.object(window._catalog, "stop", wait), mock.patch.object(self.catalogs, "close", wait):
            window.close()
        self.assertEqual(seen, [False] * 4)
        self.assertEqual(self.open_window().size(), window.size())

    def test_closing_while_waiting_for_the_browser_does_not_hang(self):
        window = self.open_window()
        self.account.browser.stay_silent()
        self.click(window, "設定")
        self.click(window, "登入")
        self.assertTrue(window.close())

    def test_an_expired_sign_in_is_said_at_the_top_until_signing_in_again(self):
        self.signed_in_window().close()
        self.account.endpoint.reject()
        window = self.open_window()
        self.finish_jobs()
        self.assertTrue(self.button_there(window, "登入過期"))
        self.assertTrue(self.is_there(window, "Google 登入過期了，改的先存在這台電腦"))
        self.assertEqual(len(self.rows_of(window, "曲目")), 4)
        self.click(window, "重新登入")
        self.wait_for(lambda: self.is_there(window, "登入了"), "登入好")
        self.finish_jobs()
        self.assertFalse(self.is_there(window, "過期"))
        self.assertTrue(self.button_there(window, "已上傳"))

    def test_signing_out_keeps_the_pieces(self):
        window = self.signed_in_window()
        self.click(window, "設定")
        self.click(window, "登出")
        self.wait_for(lambda: self.button_there(window, "登入"), "登出")
        self.assertTrue(self.button_there(window, "沒登入"))
        self.click(window, "譜庫")
        self.assertEqual(len(self.rows_of(window, "曲目")), 4)

    def test_signed_in_without_a_catalog_says_so_and_leads_to_choosing_one(self):
        window = self.open_window()
        self.sign_in(window)
        self.click(window, "取消")
        self.assertTrue(self.button(window, "設定").isChecked())
        panel = self.open_panel(window, "沒選譜庫")
        self.click(panel, "選譜庫")
        self.assertFalse(panel.isVisible())
        self.wait_for(lambda: self.button_there(window, "打開"), "選譜庫那一頁")

    def test_a_computer_that_cannot_remember_the_sign_in_says_so(self):
        self.account.keyring.viable = False
        window = self.open_window()
        self.sign_in(window)
        self.assertTrue(self.is_there(window, "這台電腦記不住登入，下次打開要再登入"))


class TestStatus(GoogleWindowTestCase):
    """最左欄的狀態與小面板"""

    def test_what_did_not_come_down_is_listed_with_the_reason_and_can_be_looked_at(self):
        broken = next(file.id for file in self.google.drive.everything() if file.name == "01-望春風-梆笛.pdf")
        self.google.drive.corrupt_downloads(broken)
        window = self.signed_in_window()
        self.click(window, "演出")
        panel = self.open_panel(window, "沒下載完")
        for words in ("1 份沒下載下來", "望春風", "梆笛", "下載下來是壞的"):
            self.assertIn(words, self.words_on(panel))
        self.click(panel, "看這份")
        self.assertTrue(self.button(window, "譜庫").isChecked())
        self.assertEqual(window._catalog._voices.voice().name, "梆笛")
        self.google.drive.mend_downloads()
        panel = self.open_panel(window, "沒下載完")
        self.click(panel, "再試一次")
        self.finish_jobs()
        self.assertTrue(self.button_there(window, "已上傳"))

    def test_names_that_could_not_be_changed_are_told_apart_from_scores_not_sent(self):
        window = self.signed_in_window()
        core = window._catalogs.core
        piece = next(entry.id for entry in core.view.pieces if entry.title == "望春風")
        self.google.drive.fail_renames = CatalogErrorKind.NO_PERMISSION
        core.set_info(piece, "", core.view.piece(piece).edition_id, InfoField.TITLE, "雨夜花")
        self.jobs.advance(60)
        panel = self.open_panel(window, "名稱沒改")
        words = self.words_on(panel)
        for expected in ("譜都傳到 Google 了，有 1 首在那裡的名稱沒改到", "雨夜花", "梆笛", "Google 上的名稱沒改到"):
            self.assertIn(expected, words)
        self.assertNotIn(True, ["份沒傳上去" in each for each in words])
        self.google.drive.fail_renames = None
        self.click(panel, "再試一次")
        self.jobs.advance(60)
        self.assertTrue(self.button_there(window, "已上傳"))
        self.assertTrue(window.close())

    def test_a_reason_nobody_wrote_words_for_does_not_stop_the_window(self):
        window = self.signed_in_window()
        place = ScorePlace("", "", "", "望春風", "梆笛")
        status = CatalogStatus(StatusKind.INCOMPLETE, not_sent=(LackingScore(place, Why.GONE),), lacking=(LackingScore(place, Why.NOT_STORED),))
        with mock.patch.object(type(window._catalogs), "status", new_callable=mock.PropertyMock, return_value=status):
            window._show_status()
            panel = self.open_panel(window, "沒傳完")
            self.assertEqual(self.words_on(panel).count("沒做成，原因在紀錄檔"), 2)

    def test_every_state_and_every_reason_has_words(self):
        window = self.signed_in_window()
        place = ScorePlace("", "", "", "望春風", "梆笛")
        for locale in (LOCALE_ZH_TW, LOCALE_EN):
            set_locale(locale)
            self.addCleanup(set_locale, LOCALE_ZH_TW)
            cases = [
                *((StatusKind.INCOMPLETE, why, False, 0) for why in Why), *((StatusKind.UNREADABLE, why, False, 0) for why in Why),
                *itertools.product(StatusKind, (Why.NOT_RENAMED,), (False, True), (0, 2)),
            ]
            for kind, why, never_read, unsent in cases:
                failed = (LackingScore(place, why),)
                status = CatalogStatus(kind, 0, failed, failed, why, never_read=never_read, unsent=unsent)
                with self.subTest(status=status), mock.patch.object(
                    type(window._catalogs), "status", new_callable=mock.PropertyMock, return_value=status,
                ):
                    window._show_status()
                    window._panel.refresh()
                    self.assertFalse([each for each in self.words_on(window) if "status." in each])

    def test_a_score_of_a_movement_opens_that_movement(self):
        broken = next(file.id for file in self.google.drive.everything() if file.name == "01-夏-梆笛.pdf")
        self.google.drive.corrupt_downloads(broken)
        window = self.signed_in_window()
        panel = self.open_panel(window, "沒下載完")
        self.assertIn("四季 Ⅱ 夏", self.words_on(panel))
        self.click(panel, "看這份")
        self.assertIn("Ⅱ 夏", self.words_on(window))

    def test_the_keyboard_opens_the_panel_and_shows_where_it_is(self):
        window = self.open_window()
        self.activate(window)
        for _step in range(6):
            QTest.keyClick(QApplication.focusWidget() or window, Qt.Key_Tab)
            if QApplication.focusWidget() is window._status:
                break
        QTest.keyClick(window._status, Qt.Key_Return)
        panel = window.findChild(StatusPanel)
        self.assertTrue(panel.isVisible())
        self.assertTrue(self.button(panel, "登入").property("tabbed"))
        self.assertEqual(out_of_keyboard_reach(panel), [])
        QTest.keyClick(panel, Qt.Key_Escape)
        self.assertTrue(window._status.property("tabbed"))

    def test_a_catalog_that_was_never_read_is_not_said_to_be_empty(self):
        for kind, middle in (
            (CatalogErrorKind.OFFLINE, "沒有網路，連上才讀得到這個譜庫"),
            (CatalogErrorKind.SIGN_IN, "Google 登入過期了，重新登入才讀得到這個譜庫"),
            (CatalogErrorKind.NOT_FOUND, "這個譜庫已經不在 Google 上"),
        ):
            with self.subTest(kind=kind):
                self.setUp()
                window = self.open_window()
                self.sign_in(window)
                self.click(window, "打開")
                self.assertTrue(self.is_there(window, "正在讀 Google 上的譜庫"))
                self.google.fail_next(kind, 4)
                self.finish_jobs()
                self.assertTrue(self.is_there(window, middle), self.words_on(window))
                self.assertFalse(self.is_there(window, "還沒有曲目"))
                panel = window.findChild(StatusPanel)
                panel.open_beside(window._status)
                self.assertFalse(any("這台電腦上" in words for words in self.words_on(panel)), self.words_on(panel))
                panel.close()
                window.close()

    def test_a_page_that_stopped_is_said_with_the_reason(self):
        window = self.signed_in_window()
        for line in self.google.spreadsheets[self.released.spreadsheet]._tabs["曲目總覽"]:
            line[0], line[2] = line[2], line[0]
        self.catalogs.core.start()
        self.finish_jobs()
        panel = self.open_panel(window, "沒更新")
        self.assertIn("「曲目總覽」的「作曲家」欄從 C 移到了 A，移回去才會更新", self.words_on(panel))

    def test_two_catalogs_with_the_same_name_can_be_told_apart(self):
        copy = self.google.add_spreadsheet("譜庫目錄 的副本", self.released.root)
        self.google.spreadsheets[copy]._tabs = self.google.spreadsheets[self.released.spreadsheet]._tabs
        window = self.open_window()
        self.sign_in(window)
        self.wait_for(lambda: self.is_there(window, "譜庫目錄 的副本"), "第二個也找到")
        words = self.words_on(window)
        self.assertEqual((words.count("華夏國樂社譜庫"), words.count("譜庫目錄")), (2, 1))

    def test_escape_closes_the_panel_and_the_focus_goes_back(self):
        window = self.open_window()
        self.activate(window)
        panel = self.open_panel(window, "沒登入")
        self.assertIn("沒登入 Google，譜庫只在這台電腦", self.words_on(panel))
        QTest.keyClick(panel, Qt.Key_Escape)
        self.assertFalse(panel.isVisible())

    def test_a_list_of_catalogs_that_cannot_be_read_can_be_looked_for_again(self):
        window = self.open_window()
        self.sign_in(window)
        self.click(window, "取消")
        self.google.fail_next(CatalogErrorKind.OFFLINE)
        self.click(window, "選一個")
        self.wait_for(lambda: self.is_there(window, "連不上 Google"), "說連不上")
        self.click(window, "再找一次")
        self.wait_for(lambda: self.button_there(window, "打開"), "找到譜庫")


class TestLayout(GoogleWindowTestCase):
    """各種寬度下對齊、不截字、不重疊；鍵盤碰得到每一個能按的"""

    def each_page(self):
        """每種語言的設定、選譜庫那一頁（沒登入、找到幾個、找不到、連不上）"""
        for number, name in enumerate(("譜庫（舊的測試）", "一個名稱很長很長很長、長到一行放不下、要截短才放得進去的譜庫名稱")):
            folder = self.google.drive.add_folder(name)
            sheet = self.google.add_spreadsheet("譜庫目錄", folder)
            for title in ("曲目", "作曲家", "版本", "樂章", "分譜"):
                self.google.spreadsheets[sheet].create_tab(title, [["編號"]])
            self.google.drive.change_at(sheet, f"202{number + 4}-09-14T03:00:00.000Z")
        window = self.open_window()
        for language in ("zh_TW", "en"):
            window.go(Place.SETTINGS)
            if language == "en":
                self.choose(window, "介面語言", language)
            yield window, language, "沒登入的設定"
            window._choose_library()
            yield window, language, "沒登入時選譜庫"
            window._sign_in.start()
            self.wait_for(lambda: not window._sign_in.waiting, "登入好")
            self.wait_for(lambda: self.button_there(window, "打開" if language == "zh_TW" else "Open"), "找到譜庫")
            self.wait_for(lambda: window._libraries.card._finding is None, "找完")
            yield window, language, "選譜庫"
            self.google.fail_next(CatalogErrorKind.OFFLINE)
            window._libraries.card.find()
            self.wait_for(lambda: window._libraries.card._finding is None, "找不到")
            yield window, language, "連不上"
            window.go(Place.SETTINGS)
            yield window, language, "登入了的設定"
            window._sign_in.sign_out()
            self.wait_for(lambda: not self.catalogs.signed_in, "登出")

    def test_every_page_is_tidy_at_every_width(self):
        for window, language, page in self.each_page():
            with self.subTest(language=language, page=page):
                self.assertEqual(layout_problems(window.centralWidget()), [])

    def test_the_keyboard_reaches_everything_that_can_be_pressed(self):
        for window, language, page in self.each_page():
            with self.subTest(language=language, page=page):
                self.assertEqual(out_of_keyboard_reach(window), [])

    def test_the_panel_is_tidy_in_every_state(self):
        for name in ("00-望春風-總譜.pdf", "01-望春風-梆笛.pdf", "02-望春風-高胡.pdf"):
            self.google.drive.corrupt_downloads(next(f.id for f in self.google.drive.everything() if f.name == name))
        window = self.signed_in_window()
        panel = window.findChild(StatusPanel)
        for name, language in (("介面語言", "en"), ("Language", "zh_TW")):
            window.go(Place.SETTINGS)
            self.choose(window, name, language)  # 換了語言之後第一次打開，就要是對的
            self.each_status_is_tidy(window, panel, language)
            with wider_letters(window):
                self.each_status_is_tidy(window, panel, f"{language}（寬字型）")

    def each_status_is_tidy(self, window: AppWindow, panel: StatusPanel, how: str):
        """每一種狀態各打開一次小面板，量它；一打開就要是對的，不能等下一次重排

        Args:
            window: 主視窗
            panel: 小面板
            how: 哪一種語言與字型
        """
        for status in self.every_status():
            with self.subTest(how=how, status=status), mock.patch.object(
                type(self.catalogs), "status", new_callable=mock.PropertyMock, return_value=status,
            ):
                panel.open_beside(window._status)
                self.assertEqual(panel_problems(panel), [])
                self.app.processEvents()
                self.assertEqual(panel_problems(panel), [])
                panel.close()

    def every_status(self) -> list:
        """最左欄可能有的每一種狀態、每一種原因、每一種譜庫目錄的問題，與很長的曲名"""
        place = ScorePlace("b0000002", "", "a0000001", "望春風", "高胡")
        far = ScorePlace("b0000002", "", "a0000001", "幻想曲《很長的曲名》與一個更長的副標題，第二樂章慢板", "Contrabass Clarinet")
        scores = [LackingScore(where, why) for why in (Why.GONE, Why.NO_PERMISSION, Why.DAMAGED, Why.NO_ANSWER) for where in (place, far)]
        unsent = [LackingScore(where, why) for why in (
            Why.NO_PERMISSION, Why.NO_ANSWER, Why.BROKEN, Why.NO_SPACE, Why.NO_FOLDER, Why.CHANGED,
        ) for where in (place, far)]
        sheets = [SheetTrouble(kind, "編制與分譜", "作曲家編號", found, "C") for kind in SheetTroubleKind for found in ("", "K")]
        return [
            *(CatalogStatus(kind, never_read=never) for kind in StatusKind if kind is not StatusKind.UNREADABLE for never in (False, True)),
            *(CatalogStatus(StatusKind.UNREADABLE, why=why, never_read=never) for why in Why for never in (False, True)),
            CatalogStatus(StatusKind.OFFLINE, 1200), CatalogStatus(StatusKind.DOWNLOADING, 1200),
            *(CatalogStatus(StatusKind.INCOMPLETE, lacking=(score,)) for score in scores),
            CatalogStatus(StatusKind.INCOMPLETE, lacking=tuple(scores)),
            *(CatalogStatus(StatusKind.INCOMPLETE, not_sent=(score,)) for score in unsent),
            CatalogStatus(StatusKind.INCOMPLETE, lacking=tuple(scores), not_sent=tuple(unsent[:3]), unsent=12),
            *(CatalogStatus(kind, 1200, unsent=1200, to_choose=conflicts) for kind in StatusKind for conflicts in (0, 12)),
            *(CatalogStatus(StatusKind.NOT_UPDATED, troubles=(trouble,)) for trouble in sheets),
            CatalogStatus(StatusKind.UNREADABLE, why=Why.LACKING, troubles=tuple(sheets[:4])),
        ]

    def test_a_combined_pdf_that_was_not_sent_is_not_called_the_score(self):
        window = self.signed_in_window()
        panel, place = window.findChild(StatusPanel), ScorePlace("b0000002", "", "a0000001", "望春風", "", is_combined=True)
        status = CatalogStatus(StatusKind.INCOMPLETE, not_sent=(LackingScore(place, Why.NO_SPACE),))
        with mock.patch.object(type(self.catalogs), "status", new_callable=mock.PropertyMock, return_value=status):
            panel.open_beside(window._status)
            self.assertIn("合併譜", [label.text() for label in panel.findChildren(ShortText)])
            panel.close()

    def test_a_long_title_is_cut_before_the_name_of_the_voice(self):
        window = self.signed_in_window()
        panel = window.findChild(StatusPanel)
        status = CatalogStatus(StatusKind.INCOMPLETE, lacking=(LackingScore(ScorePlace(
            "b0000002", "", "a0000001", "幻想曲《很長的曲名》與一個更長的副標題" * 5, "高胡",
        ), Why.GONE),))
        with mock.patch.object(type(self.catalogs), "status", new_callable=mock.PropertyMock, return_value=status):
            panel.open_beside(window._status)
            shown = {label.text()[:2]: label for label in panel.findChildren(ShortText)}
            self.assertGreaterEqual(shown["高胡"].width(), shown["高胡"].sizeHint().width())
            self.assertLess(shown["幻想"].width(), shown["幻想"].sizeHint().width())
            panel.close()


if __name__ == "__main__":
    unittest.main()
