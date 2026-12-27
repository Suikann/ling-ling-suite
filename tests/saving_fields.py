# -*- coding: utf-8 -*-
"""
改了就存的欄位（ui/app/parts.py 的 Field 給了 saves 的）都要這樣：每加一個就在它那一頁的測試裡呼叫 check_saving_field

    - 打到一半按下方那句話的「復原」「重做」：只動那句話說的那件事，打的字還在欄位裡，之後自己算一步
    - 換到別的程式不算離開；Esc 回到存好的；存好了 Ctrl+Z 改回上一個；寫不進這台電腦時打的字留著

使用範例：
    class TestMyFields(SavingFieldCase):
        def test_it_saves_like_the_others(self):
            self.check_saving_field(
                window, "備註", "定弦低半音", lambda: core.view.info(piece).values[InfoField.NOTES], Spot(Area.INFO, piece), show,
            )
"""
from typing import Any, Callable
from unittest.mock import patch

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QFocusEvent, QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from core.catalog_constants import SHEET_PIECES
from core.catalog_steps import Spot
from core.locale import t
from tests.app_window_case import AppWindowTestCase
from ui.app.parts import Field, PushButton
from ui.app.window import AppWindow


class SavingFieldCase(AppWindowTestCase):
    """改了就存的欄位共用的測試"""

    def check_saving_field(
        self, window: AppWindow, name: str, words: str, stored: Callable[[], str], spot: Spot, show: Callable[[], Any],
    ) -> None:
        """一個欄位跟其他改了就存的一樣

        Args:
            window: 停在有這個欄位的那一頁
            name: 欄位叫什麼（給螢幕閱讀器的）
            words: 打進去的字，收得下、存好之後就寫成這樣，跟現在的不同
            stored: 譜庫裡現在是什麼
            spot: 這一頁是哪裡：復原改在這裡的事，會留在這一頁
            show: 回到這一頁
        """
        self.activate(window)
        self._spot, self._show = spot, show
        for check in (
            self._told_undo, self._told_undo_elsewhere, self._told_redo, self._another_program, self._escape, self._undo_key,
            self._not_stored,
        ):
            with self.subTest(field=name, check=check.__name__):
                before = stored()
                self.assertNotEqual(before, words)
                field = next(each for each in window.findChildren(Field) if each.accessibleName() == name and each.isVisible())
                field.setFocus()
                field.selectAll()
                check(window, field, words, stored)
                self.assertEqual((field.text(), stored()), (before, before), "做完要回到原本的，下一項才從頭來")

    def _press_toast(self, window: AppWindow, button: str) -> None:
        """按下方那句話附的按鈕：按下、處理事件、放開分開送"""
        target = next(each for each in window._toast.findChildren(PushButton) if each.text() == t(button) and each.isVisible())
        QTest.mousePress(target, Qt.LeftButton)
        QTest.qWait(1)
        QTest.mouseRelease(target, Qt.LeftButton)
        QTest.qWait(1)

    def _do_something(self, window: AppWindow, spot: Spot) -> Callable[[], int]:
        """在 spot 做另一件改得回來的事，下方說出來；回傳那件事現在做了沒有（多了幾首）"""
        core = window._catalogs.core
        before = len(core.view.pieces)
        core._change(lambda edits: edits.add(SHEET_PIECES, {"title": "另一件事"}), lambda _piece_id: spot)
        window.say("加了一首", undoable=True)
        return lambda: len(core.view.pieces) - before

    def _told_undo(self, window: AppWindow, field: Field, words: str, stored: Callable[[], str]) -> None:
        """打到一半按「復原」：復原的是那句話說的事，打的字還在"""
        before, core, done = stored(), window._catalogs.core, self._do_something(window, self._spot)
        self.type_words(field, words)
        self._press_toast(window, "window.undo")
        self.assertEqual((done(), stored(), field.text(), field.hasFocus()), (0, before, words, True))
        QTest.keyClick(field, Qt.Key_Return)
        QTest.qWait(1)
        self.assertEqual(stored(), words)
        core.undo()
        QTest.qWait(1)

    def _told_undo_elsewhere(self, window: AppWindow, field: Field, words: str, stored: Callable[[], str]) -> None:
        """那件事在別的地方，復原時會過去：復原的還是它，打的字存成自己的一步，或還在欄位裡"""
        core, done = window._catalogs.core, self._do_something(window, Spot(piece_id=window._catalogs.core.view.pieces[-1].id))
        self.type_words(field, words)
        self._press_toast(window, "window.undo")
        self.assertEqual(done(), 0)
        self.assertIn(words, (stored(), field.text()))
        has_redo = any(each.text() == t("window.redo") and each.isVisible() for each in window._toast.findChildren(PushButton))
        self.assertEqual(has_redo and window._toast.isVisible(), core.can_redo, "附著的「重做」要真的有作用")
        self._show()
        QTest.qWait(1)
        if stored() == words:
            core.undo()
        elif field.is_changed:
            field.setFocus()
            QTest.keyClick(field, Qt.Key_Escape)
        QTest.qWait(1)

    def _told_redo(self, window: AppWindow, field: Field, words: str, stored: Callable[[], str]) -> None:
        """打到一半按「重做」：重做的是那句話說的事，打的字還在"""
        before, core, done = stored(), window._catalogs.core, self._do_something(window, self._spot)
        self._press_toast(window, "window.undo")
        field.setFocus()
        field.selectAll()
        self.type_words(field, words)
        self._press_toast(window, "window.redo")
        self.assertEqual((done(), stored(), field.text()), (1, before, words))
        QTest.keyClick(field, Qt.Key_Escape)
        core.undo()
        QTest.qWait(1)

    def _another_program(self, window: AppWindow, field: Field, words: str, stored: Callable[[], str]) -> None:
        """換到別的程式再回來，還沒存，字還在"""
        before = stored()
        self.type_words(field, words)
        QApplication.sendEvent(field, QFocusEvent(QEvent.FocusOut, Qt.ActiveWindowFocusReason))
        QTest.qWait(1)
        self.assertEqual((stored(), field.text()), (before, words))
        QTest.keyClick(field, Qt.Key_Escape)

    def _escape(self, window: AppWindow, field: Field, words: str, stored: Callable[[], str]) -> None:
        """Esc 回到存好的，離開時不再存"""
        core, before = window._catalogs.core, stored()
        turns = core.turns
        self.type_words(field, words)
        QTest.keyClick(field, Qt.Key_Escape)
        self.assertEqual(field.text(), before)
        QTest.keyClick(field, Qt.Key_Tab)
        QTest.qWait(1)
        self.assertEqual(core.turns, turns)

    def _undo_key(self, window: AppWindow, field: Field, words: str, stored: Callable[[], str]) -> None:
        """按 Enter 存好之後，Ctrl+Z 是譜庫的復原"""
        self.type_words(field, words)
        QTest.keyClick(field, Qt.Key_Return)
        QTest.qWait(1)
        self.assertEqual((stored(), field.text()), (words, words))
        QTest.keySequence(field, QKeySequence(QKeySequence.Undo))
        QTest.qWait(1)

    def _not_stored(self, window: AppWindow, field: Field, words: str, stored: Callable[[], str]) -> None:
        """寫不進這台電腦：打的字留著，可以再試"""
        core = window._catalogs.core
        self.type_words(field, words)
        with patch.object(core._store, "save", side_effect=OSError("disk full")):
            QTest.keyClick(field, Qt.Key_Return)
            QTest.qWait(1)
        self.assertEqual(field.text(), words)
        QTest.keyClick(field, Qt.Key_Return)
        QTest.qWait(1)
        self.assertEqual(stored(), words)
        core.undo()
        QTest.qWait(1)
