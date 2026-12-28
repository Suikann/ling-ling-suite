# -*- coding: utf-8 -*-
"""
新的主視窗測試共用的：真的打開主視窗，用滑鼠、鍵盤與選單操作，讀畫面上的字

系統的深淺色與選檔視窗換成替身；偏好與譜庫寫到臨時資料夾，關掉再開時還在。

使用範例：
    class TestSomething(AppWindowTestCase):
        def test_x(self):
            window = self.open_window()
            self.choose_import(window, "選資料夾…")
            self.assertEqual(self.rows_of(window, "曲目"), [["望春風", "作曲家未填"]])
"""
import os
import shutil
import sys
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, Qt, Signal
from PySide6.QtGui import QInputMethodEvent, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel, QMenu, QWidget

from core.catalog_import import PieceImport
from core.locale import get_locale, set_locale
from services.catalog_core import CatalogCore
from services.catalogs import Catalogs
from services.file_service import FileService
from services.preferences_service import PreferencesService
from tests.fake_account import FakeAccount
from tests.fake_officer import FakeOfficer
from tests.manual_jobs import ManualJobs
from ui.app.parts import Choice
from ui.app.rows import DrawnList
from ui.app.window import AppWindow

DESKTOP = QRect(0, 0, 1920, 1080)
# 等背景的事最多等幾秒。Windows 的測試機上，一個行程第一次登入光是載入 Google 的程式庫就常超過五秒
PATIENCE = 30


class FakeSystem(QObject):
    """替身的系統深淺色：測試直接切換"""

    changed = Signal()

    def __init__(self, dark: bool = False):
        """
        Args:
            dark: 系統一開始是不是暗色
        """
        super().__init__()
        self.dark = dark

    def is_dark(self) -> bool:
        """系統現在是不是暗色"""
        return self.dark

    def follow(self, mode):
        """標題列跟著選的外觀；替身沒有標題列"""

    def switch(self, dark: bool):
        """使用者在系統設定切換深淺色"""
        self.dark = dark
        self.changed.emit()


class FakePicker:
    """替身的選檔視窗：交出測試先放好的，沒放時等於按取消"""

    def __init__(self):
        """一開始什麼都沒選"""
        self.files, self.chosen_folder, self.chosen_score = [], "", ""
        self.export_to, self.while_choosing = "", lambda: None

    def scores(self, _parent) -> list:
        """選到的檔"""
        return self.files

    def score(self, _parent) -> str:
        """選到的一份譜"""
        return self.chosen_score

    def folder(self, _parent) -> str:
        """選到的資料夾"""
        return self.chosen_folder

    def old_library(self, _parent) -> str:
        """選到的舊的譜庫"""
        return self.chosen_folder

    def export_folder(self, _parent, _start) -> str:
        """匯出到哪個資料夾；選的時候背後可能有事（while_choosing）"""
        self.while_choosing()
        return self.export_to


class FakeOpener:
    """替身的檔案總管：記下打開了哪些資料夾"""

    def __init__(self):
        """打得開"""
        self.opened, self.works = [], True

    def open(self, target: str) -> bool:
        """打開一個資料夾"""
        self.opened.append(target)
        return self.works


class AppWindowTestCase(unittest.TestCase):
    """打開新的主視窗；偏好放在臨時資料夾，語言測完還原"""

    maxDiff = None  # 版面量測失敗時列得出全部問題

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.addCleanup(set_locale, get_locale())
        set_locale("zh_TW")
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        self.preferences_path = os.path.join(folder, "preferences.json")
        self.catalog = os.path.join(folder, "catalogs", "local")
        self.outside = os.path.join(folder, "使用者的檔案")
        os.makedirs(self.outside)
        self.system, self.picker, self.files, self.opener = FakeSystem(), FakePicker(), FileService(), FakeOpener()
        self.account = FakeAccount(folder)
        self.addCleanup(self.account.assert_nothing_of_theirs_was_touched)
        self.addCleanup(self.account.browser.finish)
        self.officer = FakeOfficer()
        self.addCleanup(self.officer.browser.finish)
        self.jobs = ManualJobs()
        self.squeezer = None  # 壓縮用別的上限時換掉；打開主視窗時交給它

    def open_window(self, area: QRect = DESKTOP, words_leave: bool = False) -> AppWindow:
        """像啟動程式那樣讀偏好、打開這台電腦上的譜庫與主視窗；用的譜庫是 self.catalogs，背景工作在
        self.jobs、由測試一步一步做

        Args:
            area: 螢幕上放得下視窗的範圍
            words_leave: 下方那句話照平常過一下自己收起來；平常留著，電腦忙的時候還沒看就過了兩秒
        """
        preferences = PreferencesService(self.preferences_path)
        preferences.load()
        self.jobs = ManualJobs()
        self.catalogs = Catalogs(
            os.path.dirname(self.catalog), self.files, preferences, get_locale(), self.account.sign_in_with(preferences),
            self.jobs, huaxia=self.officer.auth(),
        )
        window = AppWindow(preferences, self.catalogs, self.system, self.picker, self.squeezer, self.opener)
        self.addCleanup(window.deleteLater)
        self.addCleanup(lambda: window.close() or window.close())  # 還沒傳完的，再按一次就關
        if not words_leave:
            window._toast._timer.timeout.disconnect()
        window.open_centered(area)
        self.app.processEvents()
        return window

    def open_core(self) -> CatalogCore:
        """只在這台電腦的譜庫，以 self.files 讀寫；還沒選 Google 上的譜庫時，主視窗打開的也是它"""
        return CatalogCore(self.catalog, self.files, get_locale())

    def do_something(self, title: str = "薰風") -> None:
        """在打開的譜庫做一件可以復原的事：新增一首"""
        self.catalogs.core.import_piece(PieceImport(title, "", "", ()))
        self.app.processEvents()

    def activate(self, window: AppWindow):
        """切到這個視窗，等到它真的是作用中的（qWaitForWindowActive 在離螢幕時會提早回報）"""
        window.activateWindow()
        for _step in range(100):
            self.app.processEvents()
            if window.isActiveWindow():
                return
            QTest.qWait(20)
        self.fail("視窗沒有變成作用中")

    def button(self, window: QWidget, words: str) -> QAbstractButton:
        """畫面上寫著這幾個字的按鈕"""
        found = [b for b in window.findChildren(QAbstractButton) if b.text() == words and b.isVisible()]
        self.assertEqual(len(found), 1, f"「{words}」應該剛好一顆")
        return found[0]

    def click(self, window: QWidget, words: str):
        """用滑鼠按寫著這幾個字的按鈕"""
        QTest.mouseClick(self.button(window, words), Qt.LeftButton)
        self.app.processEvents()

    def choose(self, window: QWidget, name: str, value):
        """在設定頁用鍵盤把一項換成某個值

        Args:
            window: 主視窗，停在設定頁
            name: 那一項的名稱
            value: 要換成的值
        """
        choice = next(c for c in window.findChildren(Choice) if c.accessibleName() == name)
        for key in (Qt.Key_Up, Qt.Key_Down):
            for _step in range(choice.count()):
                if choice.value() == value:
                    break
                QTest.keyClick(choice, key)
        self.assertEqual(choice.value(), value)
        self.app.processEvents()

    def words_on(self, window: QWidget) -> list:
        """畫面上看得到的每一段文字，連同收著的選單"""
        self.app.processEvents()
        words = [label.text() for label in window.findChildren(QLabel) if label.isVisible()]
        return words + [choice.closed_words() for choice in window.findChildren(Choice) if choice.isVisible()]

    # --- 打字、等、選單、清單 ---

    def type_words(self, field: QWidget, words: str):
        """在欄位裡打字，像輸入法那樣一次送出（QTest 只打得出英文）；選取的字會被換掉"""
        event = QInputMethodEvent()
        event.setCommitString(words)
        self.app.sendEvent(field, event)
        self.app.processEvents()

    def wait_for(self, happened, what: str):
        """等背景的事做完；最多等 PATIENCE 秒，做得到的事不會因為電腦忙就算失敗

        Args:
            happened: 等到它回傳 True
            what: 在等什麼，等不到時說
        """
        until = time.monotonic() + PATIENCE
        while True:
            self.app.processEvents()
            if happened():
                return
            if time.monotonic() > until:
                self.fail(f"等不到{what}")
            QTest.qWait(10)

    def pick_from_menu(self, words: str):
        """在打開的選單裡選一項"""
        menu = QApplication.activePopupWidget()
        self.assertIsInstance(menu, QMenu)
        action = next((action for action in menu.actions() if action.text() == words), None)
        self.assertIsNotNone(action, [action.text() for action in menu.actions()])
        QTest.mouseClick(menu, Qt.LeftButton, pos=menu.actionGeometry(action).center())
        self.app.processEvents()

    def choose_import(self, window: AppWindow, words: str):
        """從「匯入」的選單選一項；譜庫還是空的時候沒有那個選單，按怎麼開始那一頁的同一顆按鈕"""
        welcome = window._catalog.welcome
        if welcome.isVisible():
            button = next(each for each in welcome.findChildren(QAbstractButton) if each.text() == words)
            QTest.mouseClick(button, Qt.LeftButton)
            self.app.processEvents()
        else:
            self.click(window, "匯入")
            self.pick_from_menu(words)

    def drawn_list(self, window: QWidget, name: str) -> DrawnList:
        """畫面上叫這個名稱的清單"""
        found = [each for each in window.findChildren(DrawnList) if each.accessibleName() == name and each.isVisible()]
        self.assertEqual(len(found), 1, f"「{name}」應該剛好一份")
        return found[0]

    def rows_of(self, window: QWidget, name: str) -> list:
        """清單每一列畫出來的字，由左到右、由上到下；圖示不算，用 click_words 按得到"""
        self.app.processEvents()
        drawn = self.drawn_list(window, name)
        return [
            [text.words for text in sorted(drawn.texts_in(row), key=lambda text: (text.box.left(), text.box.top())) if not text.icon]
            for row in range(drawn.count())
        ]

    def pieces_listed(self, window: AppWindow) -> list:
        """曲目清單的每一列；譜庫還是空的、整頁是怎麼開始的時候是空的"""
        return [] if window._catalog.welcome.isVisible() else self.rows_of(window, "曲目")

    def click_words(self, window: QWidget, name: str, row_with: str, words: str = ""):
        """點清單上的一段字

        Args:
            window: 主視窗
            name: 哪一份清單
            row_with: 哪一列：寫著這幾個字的第一列
            words: 點那一列的哪一段；省略時就是 row_with
        """
        QTest.qWait(0)  # 剛換上來的還沒排好位置：先排好，不然下面移滑鼠時才排，點到的是別的地方
        drawn = self.drawn_list(window, name)
        for row in range(drawn.count()):
            texts = drawn.texts_in(row)
            if any(text.words == row_with for text in texts):
                drawn.scrollToItem(drawn.item(row))
                place = next(text.box.center().toPoint() for text in drawn.texts_in(row) if text.words == (words or row_with))
                QTest.mouseMove(drawn.viewport(), place)
                QTest.mouseClick(drawn.viewport(), Qt.LeftButton, pos=place)
                self.app.processEvents()
                return
        self.fail(f"「{name}」裡沒有「{row_with}」")

    def place_in(self, drawn: DrawnList, words: str) -> QPoint:
        """一段字，或叫這個的圖示，在清單的哪裡；好幾列都有時是最上面的"""
        return next(
            text.box.center().toPoint() for row in range(drawn.count()) for text in drawn.texts_in(row) if text.words == words
        )

    def hold(self, drawn: DrawnList, place: QPoint, meanwhile=lambda: None, let_go: QPoint = None):
        """在清單上按下，等背後的事做完、清單重寫，再放開；click_words 是一口氣按放，看不出按著的時候換了內容

        Args:
            drawn: 清單
            place: 按在哪裡
            meanwhile: 按著的時候背後發生什麼
            let_go: 移到哪裡放開；省略時沒有移動
        """
        viewport = drawn.viewport()
        QTest.mouseMove(viewport, place)
        QTest.mousePress(viewport, Qt.LeftButton, pos=place)
        meanwhile()
        QTest.qWait(1)
        if let_go is not None:
            self.drag_to(drawn, let_go)
        QTest.mouseRelease(viewport, Qt.LeftButton, pos=let_go or place)
        QTest.qWait(1)

    def hold_button(self, button: QWidget, meanwhile):
        """按住一顆按鈕，等背後的事做完、畫面重寫，再放開

        Args:
            button: 按鈕
            meanwhile: 按著的時候背後發生什麼
        """
        QTest.mousePress(button, Qt.LeftButton)
        meanwhile()
        QTest.qWait(1)
        QTest.mouseRelease(button, Qt.LeftButton)
        QTest.qWait(1)

    def drag_to(self, drawn: DrawnList, place: QPoint):
        """左鍵按著移到清單的這裡；QTest 送不出按著的鍵"""
        there = QPointF(drawn.viewport().mapToGlobal(place))
        self.app.sendEvent(
            drawn.viewport(), QMouseEvent(QEvent.MouseMove, QPointF(place), there, Qt.NoButton, Qt.LeftButton, Qt.NoModifier),
        )
        self.app.processEvents()

    def click_again(self, drawn: DrawnList, place: QPoint):
        """連按兩下的第二下；第一下由測試先點，中間可以換掉清單的內容"""
        viewport = drawn.viewport()
        there = QPointF(viewport.mapToGlobal(place))
        self.app.sendEvent(viewport, QMouseEvent(
            QEvent.MouseButtonDblClick, QPointF(place), there, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier,
        ))
        QTest.mouseRelease(viewport, Qt.LeftButton, pos=place)
        QTest.qWait(1)
