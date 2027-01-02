# -*- coding: utf-8 -*-
"""
新的主視窗：在樂器表上改，復原與重做（offscreen）

用滑鼠、鍵盤、選單與拖動操作，看畫面上的字；譜庫在臨時資料夾。
"""
import os
import sys
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QContextMenuEvent, QKeyEvent, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QMenu, QWidget

from core.catalog_import import PieceImport, VoiceImport
from core.catalog_scores import ScorePlace
from core.catalog_steps import Spot
from core.constants import LOCALE_EN, OrchestraType
from core.instrument_edits import InstrumentField
from core.locale import get_locale, t
from core.models import Headcount
from services.catalog_core import Travelled
from services.file_service import FileService
from tests.app_window_case import AppWindowTestCase
from tests.failing_writes import FailingWrites
from tests.page_layout import layout_problems, out_of_keyboard_reach
from tests.stocked_catalog import Stocked, StockedMovement, stock
from tests.synthetic_pdfs import numbered_pdf
from ui.app.catalog_page import CatalogPage
from ui.app import look
from ui.app.messages import Toast
from ui.app.parts import Choice
from ui.app.rows import RowState
from ui.app.window import Place

CONTROL, SHIFT = Qt.ControlModifier, Qt.ShiftModifier


class SheetTestCase(AppWindowTestCase):
    """打開一首有樂器表的曲目"""

    def setUp(self):
        super().setUp()
        self.catalogs = None  # 主視窗打開之後才有

    def piece(self, title: str, *voices: str, lacking=()) -> str:
        """譜庫裡新增一首；一個聲部一份譜，lacking 是缺譜的

        Returns:
            曲目的編號
        """
        def path(voice: str) -> str:
            """這個聲部的譜"""
            place = os.path.join(self.outside, f"{title}-{voice}.pdf")
            numbered_pdf(place, f"{len(title)}{len(os.listdir(self.outside))}")
            return place
        core = self.catalogs.core if self.catalogs else self.open_core()
        return core.import_piece(PieceImport(title, "", "", tuple(
            VoiceImport(voice, "" if voice in lacking else path(voice)) for voice in voices
        )))

    def opened(self, *voices: str, lacking=()):
        """打開主視窗，看著這一首「望春風」"""
        self.piece("望春風", *voices, lacking=lacking)
        window = self.open_window()
        self.activate(window)
        return window

    def sheet(self, window) -> str:
        """樂器表照畫面：「吹管 梆笛 曲笛｜拉弦 高胡」；收起來的一段後面寫（收）"""
        drawn, parts = self.drawn_list(window, t("library.sheet")), []
        for row in range(1, drawn.count()):
            texts = [text for text in drawn.texts_in(row)]
            if drawn.line(row).heading:
                parts.append(texts[1].words.split("　")[0] + ("（收）" if texts[0].icon == "right" else ""))
            else:
                parts[-1] += f" {texts[1].words}"
        return "｜".join(parts)

    def row_words(self, window, voice: str) -> list:
        """一個聲部那一列寫的字，不含編號與名稱"""
        return next(row[2:] for row in self.rows_of(window, "樂器表") if voice in row)

    def chosen(self, window) -> str:
        """選到的聲部"""
        drawn = self.drawn_list(window, t("library.sheet"))
        return next((drawn.line(row).data.name for row in range(drawn.count()) if drawn.state_of(row).chosen), "")

    def editor(self, window) -> QLineEdit:
        """列上打開的欄位"""
        found = [each for each in window.findChildren(QLineEdit) if each.property("inline") and each.isVisible()]
        self.assertEqual(len(found), 1, "應該剛好有一格在改")
        return found[0]

    def adder(self, window) -> QLineEdit:
        """「新增聲部」的欄位"""
        return next(each for each in window.findChildren(QLineEdit) if each.accessibleName() == "新增聲部")

    def type_in(self, window, words: str, key=Qt.Key_Return):
        """在列上打開的欄位打字，按一個鍵收好"""
        editor = self.editor(window)
        editor.selectAll()
        QTest.keyClick(editor, Qt.Key_Delete)
        self.type_words(editor, words)
        self.press(editor, key)

    def press(self, field: QLineEdit, *keys):
        """在欄位按幾個鍵；建議打開著時由它先收到，跟真的鍵盤一樣"""
        for key in keys:
            QTest.keyClick(QApplication.activePopupWidget() or field, key)
        self.settle()

    def settle(self):
        """等欄位收好、清單重寫"""
        for _time in range(3):
            self.app.processEvents()

    def edit(self, window, voice: str, words: str, cell: str = ""):
        """點一個聲部選起來，再點一格改成 words；cell 是點那一列的哪一段字，省略時是名稱"""
        self.click_words(window, "樂器表", voice)
        self.click_words(window, "樂器表", voice, cell)
        self.type_in(window, words)

    def place_of(self, window, words: str) -> QPoint:
        """一段字，或叫這個的圖示，在樂器表的哪裡"""
        return self.place_in(self.drawn_list(window, "樂器表"), words)

    def told(self, window) -> str:
        """下方那句話；沒有時是空字串"""
        toast = window.findChild(Toast)
        return " ".join(words for words in self.words_on(toast)) if toast.isVisible() else ""

    def menu(self, window, voice: str) -> list:
        """用鍵盤的選單鍵打開一個聲部的選單，回傳每一項"""
        if self.chosen(window) != voice:
            self.click_words(window, "樂器表", voice)
        drawn = self.drawn_list(window, "樂器表")
        self.app.sendEvent(drawn, QContextMenuEvent(QContextMenuEvent.Keyboard, QPoint(), drawn.mapToGlobal(QPoint())))
        return [action.text() for action in QApplication.activePopupWidget().actions() if action.text()]

    def pick_with_keys(self, words: str):
        """在打開的選單用鍵盤走到一項，按 Enter；剛打開的選單有時不理滑鼠"""
        menu = QApplication.activePopupWidget()
        self.assertIsInstance(menu, QMenu)
        for _step in menu.actions():
            QTest.keyClick(menu, Qt.Key_Down)
            if menu.activeAction() and menu.activeAction().text() == words:
                break
        self.assertEqual(menu.activeAction().text(), words)
        QTest.keyClick(menu, Qt.Key_Return)
        self.settle()

    def part_id(self, window, voice: str) -> str:
        """打開的這一首的一個聲部：分譜的編號"""
        return next(each.part_id for each in window._catalog._voices.piece.voices if each.name == voice)

    def pick_section(self, section: str):
        """在打開的選單選「換到聲部組」裡的一組"""
        self.pick_with_keys("換到聲部組")
        self.sections = [action.text() for action in QApplication.activePopupWidget().actions()]
        QTest.keyClick(QApplication.activePopupWidget(), Qt.Key_Up)  # 打開時停在第一項，先退一步
        self.pick_with_keys(section)


class TestEditingInPlace(SheetTestCase):
    """點名稱或人數就能改"""

    def test_the_first_click_only_picks(self):
        window = self.opened("梆笛", "高胡")
        self.click_words(window, "樂器表", "高胡")
        self.assertEqual(self.chosen(window), "高胡")
        self.assertFalse([each for each in window.findChildren(QLineEdit) if each.property("inline")])
        self.click_words(window, "樂器表", "高胡")
        self.assertEqual(self.editor(window).text(), "高胡")
        self.assertEqual(self.editor(window).selectedText(), "高胡")

    def test_a_name_typed_again_is_kept_and_can_be_undone(self):
        window = self.opened("梆笛", "高胡")
        self.edit(window, "高胡", "二胡 I")
        self.assertEqual(self.sheet(window), "吹管 梆笛｜拉弦 二胡 I")
        self.assertEqual(self.told(window), "")
        QTest.keyClick(QApplication.focusWidget(), Qt.Key_Z, CONTROL)
        self.assertEqual((self.sheet(window), self.told(window)), ("吹管 梆笛｜拉弦 高胡", "復原了"))
        QTest.keyClick(QApplication.focusWidget(), Qt.Key_Z, CONTROL | SHIFT)
        self.assertEqual((self.sheet(window), self.told(window)), ("吹管 梆笛｜拉弦 二胡 I", "重做了"))
        QTest.keyClick(QApplication.focusWidget(), Qt.Key_Z, CONTROL)
        QTest.keyClick(QApplication.focusWidget(), Qt.Key_Y, CONTROL)
        self.assertEqual(self.sheet(window), "吹管 梆笛｜拉弦 二胡 I")

    def test_a_cell_opened_and_left_alone_never_takes_back_what_another_changed(self):
        window = self.opened("梆笛", "高胡")
        core = self.catalogs.core
        part = next(voice.part_id for voice in core.view.piece(core.view.pieces[0].id).voices if voice.name == "高胡")
        for cell, change, shown in (
            ("高胡", lambda: core.rename_voice(part, "二胡"), "二胡"), ("人數", lambda: core.set_headcount(part, Headcount(2)), "2 人"),
        ):
            with self.subTest(cell=cell):
                self.click_words(window, "樂器表", "高胡" if cell == "高胡" else "二胡")
                self.click_words(window, "樂器表", "高胡" if cell == "高胡" else "二胡", cell)
                self.editor(window)
                change()
                self.settle()
                self.click_words(window, "樂器表", "梆笛")
                self.settle()
                self.assertIn(shown, [words for row in self.rows_of(window, "樂器表") for words in row])

    def test_escape_and_an_empty_name_change_nothing(self):
        window = self.opened("梆笛")
        turns = self.catalogs.core.turns
        self.click_words(window, "樂器表", "梆笛")
        for words, key in (("曲笛", Qt.Key_Escape), ("  ", Qt.Key_Return)):
            QTest.keyClick(self.drawn_list(window, "樂器表"), Qt.Key_F2)
            self.type_in(window, words, key)
            self.assertEqual(self.sheet(window), "吹管 梆笛")
        self.assertEqual(self.catalogs.core.turns, turns)

    def test_headcounts_can_be_typed_even_when_the_score_is_missing(self):
        window = self.opened("梆笛", "高胡", lacking=("高胡",))
        self.click_words(window, "樂器表", "高胡")
        self.assertEqual(self.row_words(window, "高胡"), ["缺", "人數"])
        self.click_words(window, "樂器表", "高胡", "人數")
        self.type_in(window, "1-2")
        self.assertEqual(self.row_words(window, "高胡"), ["缺", "1–2 人"])
        for typed, shown in (("2 以上", "2↑ 人"), ("0-1", "0–1 人"), ("", "人數")):
            self.click_words(window, "樂器表", "高胡", self.row_words(window, "高胡")[1])
            self.type_in(window, typed)
            self.assertEqual(self.row_words(window, "高胡"), ["缺", shown])

    def test_a_headcount_that_makes_no_sense_is_not_taken(self):
        window = self.opened("梆笛")
        self.click_words(window, "樂器表", "梆笛")
        self.click_words(window, "樂器表", "梆笛", "人數")
        self.type_in(window, "兩個")
        self.assertEqual(self.told(window), "看不懂「兩個」，人數寫 2、1-2、2↑ 或 0-1")
        self.assertEqual(self.editor(window).text(), "兩個")
        self.type_in(window, "2")
        self.assertEqual(self.row_words(window, "梆笛"), ["2 人"])

    def test_tab_goes_on_to_the_next_voice(self):
        window = self.opened("梆笛", "高胡", "二胡")
        self.click_words(window, "樂器表", "梆笛")
        self.click_words(window, "樂器表", "梆笛", "人數")
        self.type_in(window, "2", Qt.Key_Tab)
        self.type_in(window, "3", Qt.Key_Tab)
        self.type_in(window, "4-8", Qt.Key_Tab)
        self.assertEqual([self.row_words(window, voice)[:1] for voice in ("梆笛", "高胡", "二胡")], [["2 人"], ["3 人"], ["4–8 人"]])
        self.assertEqual(self.chosen(window), "二胡")

    def test_what_others_change_waits_until_the_words_are_typed(self):
        """打到一半時背後收進別的改動：打的字還在，收好之後兩個都看得到"""
        window = self.opened("梆笛", "高胡")
        core = self.catalogs.core
        voices = core.view.piece(core.view.pieces[0].id).voices
        self.click_words(window, "樂器表", "高胡")
        self.click_words(window, "樂器表", "高胡")
        self.type_words(self.editor(window), "二")
        core.rename_voice(voices[0].part_id, "曲笛")
        self.settle()
        self.type_words(self.editor(window), "胡")
        self.press(self.editor(window), Qt.Key_Return)
        self.assertEqual(self.sheet(window), "吹管 曲笛｜拉弦 二胡")

    def test_clicking_another_voice_keeps_the_words_and_goes_there(self):
        for cell, words, shown in (("", "二胡", "二胡"), ("人數", "3", "3 人")):
            with self.subTest(cell=cell):
                self.setUp()
                window = self.opened("梆笛", "高胡", "琵琶")
                self.click_words(window, "樂器表", "高胡")
                self.click_words(window, "樂器表", "高胡", cell)
                editor = self.editor(window)
                editor.selectAll()
                self.type_words(editor, words)
                if editor.completer():
                    editor.completer().popup().hide()
                self.click_words(window, "樂器表", "琵琶")
                self.settle()
                self.assertTrue(any(shown in row for row in self.rows_of(window, "樂器表")))
                self.assertEqual(self.chosen(window), "琵琶")
                self.assertIn("琵琶", self.words_on(window))  # 看譜那邊也是

    def test_the_words_are_taken_even_when_the_field_never_had_the_focus(self):
        """視窗不是作用中的時候打開的欄位收不到焦點離開；換到別列時照樣收下，背後換過的內容也換上"""
        window = self.opened("梆笛", "高胡", "二胡")
        another = QWidget()
        self.addCleanup(another.deleteLater)
        another.show()
        self.activate(another)
        self.click_words(window, "樂器表", "高胡")
        self.click_words(window, "樂器表", "高胡")
        self.editor(window).setText("中胡")
        core = self.catalogs.core
        core.rename_voice(core.view.piece(core.view.pieces[0].id).voices[0].part_id, "曲笛")
        self.settle()
        self.assertEqual(self.sheet(window), "吹管 梆笛｜拉弦 高胡 二胡")
        self.click_words(window, "樂器表", "二胡")
        self.settle()
        self.assertEqual((self.sheet(window), self.chosen(window)), ("吹管 曲笛｜拉弦 中胡 二胡", "二胡"))

    def test_another_piece_opened_meanwhile_keeps_the_words(self):
        """打到一半時背後打開了別首（例如匯入完了）：打的收下，看不懂的人數說一聲"""
        for cell, words, told in (("", "二胡", ""), ("人數", "3", ""), ("人數", "兩個", "看不懂「兩個」，人數寫 2、1-2、2↑ 或 0-1")):
            with self.subTest(cell=cell, words=words):
                self.setUp()
                self.piece("四季", "琵琶")
                window = self.opened("梆笛", "曲笛", "高胡")
                self.click_words(window, "曲目", "望春風")
                self.click_words(window, "樂器表", "高胡")
                self.click_words(window, "樂器表", "高胡", cell)
                editor = self.editor(window)
                editor.selectAll()
                self.type_words(editor, words)
                core = self.catalogs.core
                pieces = {entry.title: entry.id for entry in core.view.pieces}
                window.findChild(CatalogPage).open_piece(pieces["四季"])
                self.settle()
                self.assertEqual((self.sheet(window), self.told(window)), ("彈撥 琵琶", told))
                last = core.view.piece(pieces["望春風"]).voices[-1]
                expected = ("二胡", "") if not cell else ("高胡", "" if told else "3")
                self.assertEqual((last.name, last.headcount.text()), expected)

    def test_a_voice_that_moved_away_by_its_new_name_is_still_in_sight(self):
        window = self.opened("口白", *(f"二胡 {number}" for number in range(1, 40)), "大提琴")
        self.edit(window, "口白", "低音提琴")
        drawn = self.drawn_list(window, "樂器表")
        self.assertEqual(self.chosen(window), "低音提琴")
        self.assertTrue(drawn.viewport().rect().contains(self.place_of(window, "低音提琴")))
        self.click_words(window, "樂器表", "二胡 V")
        self.click_words(window, "樂器表", "二胡 V")
        self.type_words(self.editor(window), "梆笛")
        self.editor(window).completer().popup().hide()
        self.click_words(window, "樂器表", "二胡 VI")  # 人已經去看別列，不拉走
        self.settle()
        self.assertEqual(self.chosen(window), "二胡 VI")
        self.assertTrue(drawn.viewport().rect().contains(self.place_of(window, "二胡 VI")))

    def test_undo_below_never_undoes_something_else(self):
        """下方那句話說刪除了聲部，人接著在改名稱，再按它的「復原」：聲部放回來，打的名稱也留著，自己算一步"""
        window = self.opened("梆笛", "高胡", "二胡")
        self.click_words(window, "樂器表", "高胡")
        QTest.keyClick(self.drawn_list(window, "樂器表"), Qt.Key_Delete)
        button = self.button(window.findChild(Toast), "復原")
        self.click_words(window, "樂器表", "二胡")
        self.type_words(self.editor(window), "中胡")
        self.editor(window).completer().popup().hide()
        QTest.mouseClick(button, Qt.LeftButton)
        self.settle()
        self.assertEqual((self.sheet(window), self.told(window)), ("吹管 梆笛｜拉弦 高胡 中胡", "復原了"))
        self.click(window, "復原")
        self.assertEqual(self.sheet(window), "吹管 梆笛｜拉弦 高胡 二胡")

    def test_undo_while_typing_does_not_lose_the_words(self):
        window = self.opened("梆笛", "高胡")
        self.click_words(window, "樂器表", "高胡")
        self.click_words(window, "樂器表", "高胡")
        self.type_words(self.editor(window), "二胡")
        self.editor(window).completer().popup().hide()
        self.click(window, "復原")
        self.settle()
        self.assertEqual((self.sheet(window), self.told(window)), ("吹管 梆笛｜拉弦 高胡", "復原了"))
        self.click(window.findChild(Toast), "重做")
        self.assertEqual(self.sheet(window), "吹管 梆笛｜拉弦 二胡")

    def test_a_voice_gone_meanwhile_is_told(self):
        window = self.opened("梆笛", "高胡")
        core = self.catalogs.core
        self.click_words(window, "樂器表", "高胡")
        self.click_words(window, "樂器表", "高胡")
        core.remove_voice(core.view.piece(core.view.pieces[0].id).voices[1].part_id)
        self.type_in(window, "二胡")
        self.assertEqual(self.told(window), "這個聲部已經被別台電腦刪掉了")
        self.assertEqual((self.sheet(window), self.chosen(window)), ("吹管 梆笛", "梆笛"))
        self.assertIn("梆笛", self.words_on(window))  # 看譜那邊也跟著

    def test_a_movement_is_edited_on_its_own(self):
        stock(self.catalog, Stocked("春天", movements=(
            StockedMovement("I", "杜鵑花開", ("梆笛", "高胡"), ("梆笛", "高胡")), StockedMovement("IV", "水鄉綠野", ("揚琴",)),
        )))
        window = self.open_window()
        self.activate(window)
        self.edit(window, "高胡", "二胡")
        self.adder(window).setFocus()
        self.type_words(self.adder(window), "琵琶")
        self.press(self.adder(window), Qt.Key_Return)
        core = self.catalogs.core
        first, fourth = core.view.pieces[0].movements
        sheets = [[voice.name for voice in core.view.piece(core.view.pieces[0].id, each.id).voices] for each in (first, fourth)]
        self.assertEqual(sheets, [["梆笛", "琵琶", "二胡"], ["揚琴"]])
        window.findChild(CatalogPage).open_piece(core.view.pieces[0].id, fourth.id)
        self.assertEqual(self.chosen(window), "")  # 換一個樂章從總譜看起
        self.click(window, "復原")
        self.assertEqual((self.sheet(window), self.chosen(window)), ("吹管 梆笛｜拉弦 二胡", ""))

    def test_a_change_that_cannot_be_written_is_told(self):
        self.files = FailingWrites()
        window = self.opened("梆笛")
        self.files.block(os.path.join(self.catalog, "catalog.json"))
        self.edit(window, "梆笛", "曲笛")
        self.assertTrue(any(words.startswith("沒有存到這台電腦：") for words in self.words_on(window)))
        self.assertEqual(self.sheet(window), "吹管 梆笛")
        self.files.unblock()
        self.edit(window, "梆笛", "曲笛")
        self.assertFalse(any(words.startswith("沒有存到這台電腦：") for words in self.words_on(window)))
        self.assertEqual(self.sheet(window), "吹管 曲笛")


class TestAdding(SheetTestCase):
    """在下面打字按 Enter 連續新增"""

    def add(self, window, *names: str):
        """一個一個打，按 Enter"""
        self.adder(window).setFocus()
        for name in names:
            self.type_words(self.adder(window), name)
            self.press(self.adder(window), Qt.Key_Return)

    def test_one_after_another_without_leaving_the_field(self):
        window = self.opened("梆笛", "高胡")
        self.add(window, "二胡 I", "二胡 II", "揚琴")
        self.assertEqual(self.sheet(window), "吹管 梆笛｜彈撥 揚琴｜拉弦 高胡 二胡 I 二胡 II")
        self.assertEqual((self.chosen(window), self.adder(window).text(), self.adder(window).hasFocus()), ("揚琴", "", True))
        self.assertEqual(self.row_words(window, "揚琴"), ["缺", "人數"])

    def test_the_library_is_undone_when_the_field_is_empty(self):
        """欄位裡有字時 Ctrl+Z 是欄位自己的；空的時候才是譜庫的"""
        window = self.opened("梆笛")
        self.add(window, "高胡")
        self.type_words(self.adder(window), "二胡")
        QTest.keyClick(self.adder(window), Qt.Key_Z, CONTROL)
        self.assertEqual((self.sheet(window), self.adder(window).text()), ("吹管 梆笛｜拉弦 高胡", ""))
        self.adder(window).setText("")
        QTest.keyClick(self.adder(window), Qt.Key_Z, CONTROL)
        self.assertEqual(self.sheet(window), "吹管 梆笛")

    def test_suggestions_come_while_typing(self):
        self.piece("春江花月夜", "中音嗩吶")
        window = self.opened("梆笛")
        self.click_words(window, "曲目", "望春風")
        self.adder(window).setFocus()
        self.type_words(self.adder(window), "中音")
        popup = self.adder(window).completer().popup()
        self.assertTrue(popup.isVisible())
        shown = [popup.model().index(row, 0).data() for row in range(popup.model().rowCount())]
        self.assertEqual(shown[:2], ["中音嗩吶", "中音笙"])  # 這個譜庫用過的在前面
        self.press(self.adder(window), Qt.Key_Down)  # 停在開頭就對的第一個
        self.assertEqual(self.adder(window).text(), "中音嗩吶")
        self.press(self.adder(window), Qt.Key_Return)
        self.assertEqual(self.sheet(window), "吹管 梆笛 中音嗩吶")
        self.assertEqual(self.adder(window).text(), "")

    def test_renaming_has_suggestions_too(self):
        window = self.opened("梆笛")
        self.click_words(window, "樂器表", "梆笛")
        self.click_words(window, "樂器表", "梆笛")
        self.type_words(self.editor(window), "曲")
        self.press(self.editor(window), Qt.Key_Down, Qt.Key_Return)
        self.assertEqual(self.sheet(window), "吹管 曲笛")

    def test_what_the_piece_already_has_is_suggested_last(self):
        self.piece("春江花月夜", "二胡 I", "二胡 II")
        window = self.opened("二胡 I", "高胡")
        self.click_words(window, "曲目", "望春風")
        self.adder(window).setFocus()
        self.type_words(self.adder(window), "二胡")
        model = self.adder(window).completer().popup().model()
        shown = [model.index(row, 0).data() for row in range(model.rowCount())]
        self.assertEqual((shown[0], shown[-1]), ("二胡 II", "二胡 I"))

    def test_the_same_name_twice_is_marked(self):
        window = self.opened("二胡 I", "高胡")
        self.add(window, "二胡1")
        self.assertEqual(
            [line for line in self.rows_of(window, "樂器表") if "重名" in line],
            [["1", "二胡 I", "重名"], ["3", "二胡 I", "重名", "缺", "人數"]],
        )

    def test_a_piece_without_voices_can_start_from_a_preset(self):
        window = self.opened()
        self.click(window, "用預設的")
        menu = QApplication.activePopupWidget()
        self.assertEqual([action.text() for action in menu.actions()], [
            "國樂合奏　24 個聲部", "絲竹　9 個聲部", "管弦樂團　25 個聲部", "管樂團　30 個聲部", "弦樂團　5 個聲部",
        ])
        self.pick_from_menu("弦樂團　5 個聲部")
        self.assertEqual(self.sheet(window), "弦樂 小提琴 I 小提琴 II 中提琴 大提琴 低音提琴")
        self.assertEqual(self.told(window), "放上 5 個聲部")
        self.assertFalse([b for b in window.findChildren(type(self.button(window, "匯入"))) if b.text() == "用預設的" and b.isVisible()])
        self.click(window.findChild(Toast), "復原")
        self.assertEqual(self.sheet(window), "")
        self.button(window, "用預設的")


class TestRemoving(SheetTestCase):
    """垃圾桶、鍵盤與選單都刪得掉"""

    def test_the_trash_takes_the_score_along_and_undo_brings_both_back(self):
        window = self.opened("梆笛", "高胡", "二胡")
        before = [voice.md5 for voice in self.voices()]
        self.click_words(window, "樂器表", "梆笛")
        drawn = self.drawn_list(window, "樂器表")
        trash = QPoint(self.place_of(window, "刪除聲部").x(), self.place_of(window, "高胡").y())  # 每一列的垃圾桶上下對齊
        QTest.mouseMove(drawn.viewport(), trash)
        QTest.mouseClick(drawn.viewport(), Qt.LeftButton, pos=trash)
        self.settle()
        self.assertEqual((self.sheet(window), self.told(window)), ("吹管 梆笛｜拉弦 二胡", "刪除了聲部「高胡」和它的譜"))
        self.assertEqual(self.chosen(window), "梆笛")
        self.click(window.findChild(Toast), "復原")
        self.assertEqual(self.sheet(window), "吹管 梆笛｜拉弦 高胡 二胡")
        self.assertEqual([voice.md5 for voice in self.voices()], before)
        self.assertEqual(self.chosen(window), "高胡")

    def voices(self):
        """「望春風」的樂器表"""
        view = self.catalogs.core.view
        return view.piece(view.pieces[0].id).voices

    def test_pressing_the_trash_twice_quickly_removes_one(self):
        window = self.opened("梆笛", "高胡", "二胡", "中胡")
        self.click_words(window, "樂器表", "高胡")
        drawn = self.drawn_list(window, "樂器表")
        row = next(row for row in range(drawn.count()) if any(text.words == "高胡" for text in drawn.texts_in(row)))
        trash = next(text.box.center().toPoint() for text in drawn.texts_in(row) if text.icon == "trash")
        QTest.mouseClick(drawn.viewport(), Qt.LeftButton, pos=trash)
        QTest.mouseDClick(drawn.viewport(), Qt.LeftButton, pos=trash)
        self.settle()
        self.assertEqual(self.sheet(window), "吹管 梆笛｜拉弦 二胡 中胡")

    def test_delete_goes_on_to_the_next_one(self):
        window = self.opened("梆笛", "高胡", "二胡", lacking=("高胡",))
        self.click_words(window, "樂器表", "高胡")
        drawn = self.drawn_list(window, "樂器表")
        QTest.keyClick(drawn, Qt.Key_Delete)
        self.assertEqual((self.told(window), self.chosen(window)), ("刪除了聲部「高胡」", "二胡"))
        self.assertIn("二胡", self.words_on(window))
        QTest.keyClick(drawn, Qt.Key_Backspace)
        QTest.keyClick(drawn, Qt.Key_Delete)
        self.assertEqual((self.sheet(window), self.chosen(window)), ("", ""))

    def test_holding_delete_down_removes_one(self):
        window = self.opened("梆笛", "高胡", "二胡")
        self.click_words(window, "樂器表", "梆笛")
        drawn = self.drawn_list(window, "樂器表")
        for repeated in (False, True, True):
            self.app.sendEvent(drawn, QKeyEvent(QEvent.KeyPress, Qt.Key_Delete, Qt.NoModifier, "", repeated))
        self.assertEqual(self.sheet(window), "拉弦 高胡 二胡")

    def test_the_menu_says_when_the_score_goes_too(self):
        window = self.opened("梆笛", "高胡", lacking=("高胡",))
        self.assertEqual(self.menu(window, "梆笛"), [
            "改名稱", "改人數", "換到聲部組", "往上移\tAlt+↑", "往下移\tAlt+↓", "刪除聲部和它的譜",
        ])
        self.pick_with_keys("刪除聲部和它的譜")
        self.assertEqual(self.sheet(window), "拉弦 高胡")
        self.assertEqual(self.menu(window, "高胡")[-1], "刪除聲部")
        self.pick_with_keys("改人數")
        self.type_in(window, "5人")
        self.assertEqual(self.row_words(window, "高胡"), ["缺", "5 人"])


class TestMenuLeftOpen(SheetTestCase):
    """選單開著的時候，那個聲部被別台電腦刪掉了"""

    def test_moving_one_that_went_into_a_folded_section_meanwhile(self):
        """選單開著時別台把它換到收起來的那一組：打開那一組，照樣移"""
        window = self.opened("梆笛", "琵琶", "高胡", "二胡")
        self.click_words(window, "樂器表", "拉弦　2")
        self.menu(window, "琵琶")
        core = self.catalogs.core
        core.rename_voice(core.view.piece(core.view.pieces[0].id).voices[1].part_id, "中胡")
        self.settle()
        self.assertEqual(self.sheet(window), "吹管 梆笛｜拉弦（收）")
        self.pick_with_keys("往下移\tAlt+↓")
        self.assertEqual(self.sheet(window), "吹管 梆笛｜拉弦 高胡 中胡 二胡")

    def test_every_item_says_it_is_gone(self):
        items = ("改名稱", "改人數", "往上移\tAlt+↑", "往下移\tAlt+↓", "刪除聲部和它的譜", None)
        for item in items:
            with self.subTest(item=item or "換到聲部組"):
                self.setUp()
                window = self.opened("梆笛", "曲笛", "琵琶")
                self.menu(window, "曲笛")
                core = self.catalogs.core
                core.remove_voice(core.view.piece(core.view.pieces[0].id).voices[1].part_id)
                self.settle()
                turns = core.turns
                self.pick_with_keys(item) if item else self.pick_section("拉弦")
                self.assertEqual(self.told(window), "這個聲部已經被別台電腦刪掉了")
                self.assertEqual((self.sheet(window), core.turns), ("吹管 梆笛｜彈撥 琵琶", turns))
                self.assertFalse([each for each in window.findChildren(QLineEdit) if each.property("inline")])


class TestLettingGo(SheetTestCase):
    """按下到放開之間清單重寫了：放開時還是按的那一列才算"""

    def held(self, window, place: QPoint, meanwhile=lambda: None, let_go: QPoint = None):
        """在樂器表上按下，等清單重寫，再放開（hold）"""
        self.hold(self.drawn_list(window, "樂器表"), place, meanwhile, let_go)

    def part(self, voice: str) -> str:
        """這個聲部的編號"""
        view = self.catalogs.core.view
        return next(each.part_id for each in view.piece(view.pieces[0].id).voices if each.name == voice)

    def trash_of(self, window, voice: str) -> QPoint:
        """這個聲部的垃圾桶在哪裡；沒有選到的那一列也算得出來"""
        return QPoint(self.place_of(window, "刪除聲部").x(), self.place_of(window, voice).y())

    def test_what_was_clicked_right_after_typing_is_what_was_seen(self):
        """曲笛改成中胡還沒收，就去點高胡、按它的垃圾桶：收好之後中胡會到那裡，做的還是高胡的"""
        window = self.opened("梆笛", "曲笛", "琵琶", "高胡", "大提琴")
        self.click_words(window, "樂器表", "曲笛")
        trash = self.trash_of(window, "高胡")
        self.click_words(window, "樂器表", "曲笛")
        self.editor(window).selectAll()
        self.type_words(self.editor(window), "中胡")
        self.editor(window).completer().popup().hide()
        self.held(window, trash)
        self.assertEqual(self.sheet(window), "吹管 梆笛｜彈撥 琵琶｜拉弦 中胡｜低音 大提琴")
        self.assertEqual(self.told(window), "刪除了聲部「高胡」和它的譜")
        self.click_words(window, "樂器表", "琵琶")
        place = self.place_of(window, "中胡")
        self.click_words(window, "樂器表", "琵琶")
        self.editor(window).selectAll()
        self.type_words(self.editor(window), "二胡 I")
        self.editor(window).completer().popup().hide()
        self.held(window, place)
        self.assertEqual((self.sheet(window), self.chosen(window)), ("吹管 梆笛｜拉弦 二胡 I 中胡｜低音 大提琴", "中胡"))

    def test_the_trash_never_takes_the_voice_that_came_up_to_it(self):
        window = self.opened("梆笛", "曲笛", "琵琶", "高胡", "大提琴")
        self.click_words(window, "樂器表", "高胡")
        self.held(window, self.trash_of(window, "高胡"), lambda: self.catalogs.core.rename_voice(self.part("曲笛"), "中胡"))
        self.assertEqual((self.sheet(window), self.told(window)), ("吹管 梆笛｜彈撥 琵琶｜拉弦 高胡 中胡｜低音 大提琴", ""))

    def test_the_trash_works_when_the_same_voice_is_still_there(self):
        window = self.opened("梆笛", "琵琶", "高胡")
        self.click_words(window, "樂器表", "琵琶")
        self.held(window, self.trash_of(window, "琵琶"), lambda: self.catalogs.core.rename_voice(self.part("高胡"), "二胡"))
        self.assertEqual((self.sheet(window), self.told(window)), ("吹管 梆笛｜拉弦 二胡", "刪除了聲部「琵琶」和它的譜"))

    def test_a_voice_is_not_a_heading_that_came_up_to_it(self):
        window = self.opened("梆笛", "琵琶", "柳琴", "高胡")
        place = self.place_of(window, "柳琴")
        self.held(window, place, lambda: self.catalogs.core.remove_voice(self.part("琵琶")))
        self.assertEqual(self.sheet(window), "吹管 梆笛｜彈撥 柳琴｜拉弦 高胡")

    def test_a_heading_is_not_another_section_that_came_up_to_it(self):
        """按著「彈撥」時上面少了一整段，拉弦到了同一個高度、也是第二段"""
        window = self.opened("梆笛", "琵琶", "高胡", "大提琴")
        self.click_words(window, "樂器表", "大提琴")
        self.held(window, self.place_of(window, "彈撥　1"), lambda: self.catalogs.core.remove_voice(self.part("梆笛")))
        self.assertEqual(self.sheet(window), "彈撥 琵琶｜拉弦 高胡｜低音 大提琴")
        self.held(window, self.place_of(window, "彈撥　1"), lambda: self.catalogs.core.rename_voice(self.part("高胡"), "二胡"))
        self.assertEqual(self.sheet(window), "彈撥（收）｜拉弦 二胡｜低音 大提琴")

    def test_dragging_never_picks_up_another_voice(self):
        window = self.opened("梆笛", "曲笛", "琵琶", "柳琴", "高胡", "大提琴")
        place = self.place_of(window, "琵琶")
        self.held(window, place, lambda: self.catalogs.core.remove_voice(self.part("梆笛")), place + QPoint(0, 90))
        self.assertEqual(self.sheet(window), "吹管 曲笛｜彈撥 琵琶 柳琴｜拉弦 高胡｜低音 大提琴")
        self.assertEqual(self.told(window), "")

    def test_the_last_voice_moved_up_and_nothing_is_there_any_more(self):
        window = self.opened("梆笛", "琵琶", "高胡")
        place = self.place_of(window, "高胡")
        for let_go in (place - QPoint(0, 60), None):
            with self.subTest(let_go=let_go):
                self.held(window, place, lambda: self.catalogs.core.remove_voice(self.part("琵琶")), let_go)
                self.assertEqual(self.sheet(window), "吹管 梆笛｜拉弦 高胡")
                self.click(window, "復原")

    def test_dragging_goes_on_when_the_same_voice_is_still_there(self):
        window = self.opened("梆笛", "曲笛", "新笛", "高胡")
        below = self.drawn_list(window, "樂器表").visualItemRect(self.drawn_list(window, "樂器表").item(4)).bottomLeft()
        place = self.place_of(window, "梆笛")
        self.held(
            window, place, lambda: self.catalogs.core.rename_voice(self.part("高胡"), "二胡"), QPoint(place.x(), below.y()),
        )
        self.assertEqual(self.sheet(window), "吹管 曲笛 新笛 梆笛｜拉弦 二胡")

    def test_the_second_of_two_clicks_does_nothing_to_another_row(self):
        """連按兩下之間上面少了一個聲部：第二下不選別的聲部、不收起別的一段；還是同一列時照舊是打開來改"""
        for words, lost, after in (
            ("琵琶", "曲笛", "吹管 梆笛｜彈撥 琵琶 柳琴｜拉弦 高胡"), ("柳琴", "琵琶", "吹管 梆笛 曲笛｜彈撥 柳琴｜拉弦 高胡"),
        ):
            with self.subTest(words=words):
                self.setUp()
                window = self.opened("梆笛", "曲笛", "琵琶", "柳琴", "高胡")
                drawn, place = self.drawn_list(window, "樂器表"), self.place_of(window, words)
                QTest.mouseClick(drawn.viewport(), Qt.LeftButton, pos=place)
                self.catalogs.core.remove_voice(self.part(lost))
                self.settle()
                self.click_again(drawn, place)
                self.assertEqual((self.sheet(window), self.chosen(window)), (after, words))
                self.assertFalse([each for each in window.findChildren(QLineEdit) if each.property("inline")])
        QTest.mouseClick(drawn.viewport(), Qt.LeftButton, pos=self.place_of(window, words))
        self.press(self.editor(window), Qt.Key_Escape)
        self.click_again(drawn, self.place_of(window, words))
        self.assertEqual(self.editor(window).text(), words)

    def test_a_menu_that_opens_on_letting_go_is_for_the_voice_pressed(self):
        """Windows 放開右鍵才開選單：那裡已經是別的聲部就不開"""
        window = self.opened("梆笛", "曲笛", "琵琶", "柳琴")
        drawn, place = self.drawn_list(window, "樂器表"), self.place_of(window, "琵琶")
        viewport = drawn.viewport()

        def ask():
            """放開右鍵，系統要開選單"""
            QTest.mouseRelease(viewport, Qt.RightButton, pos=place)
            self.app.sendEvent(viewport, QContextMenuEvent(QContextMenuEvent.Mouse, place, viewport.mapToGlobal(place)))
        QTest.mousePress(viewport, Qt.RightButton, pos=place)
        self.catalogs.core.remove_voice(self.part("曲笛"))
        self.settle()
        ask()
        self.assertIsNone(QApplication.activePopupWidget())
        self.assertEqual(self.chosen(window), "琵琶")
        QTest.mousePress(viewport, Qt.RightButton, pos=place)
        ask()
        self.pick_with_keys("刪除聲部和它的譜")
        self.assertEqual(self.sheet(window), "吹管 梆笛｜彈撥 琵琶")

    def test_a_click_is_not_lost_when_the_same_voice_is_still_there(self):
        window = self.opened("梆笛", "琵琶", "高胡")
        self.click_words(window, "樂器表", "琵琶")
        self.held(window, self.place_of(window, "琵琶"), lambda: self.catalogs.core.rename_voice(self.part("高胡"), "二胡"))
        self.assertEqual(self.editor(window).text(), "琵琶")


class TestChosenVoiceGone(SheetTestCase):
    """選到的聲部被別台刪掉，自己移到下一個：人以為還在原本那一個上面，第一次按鍵不動到別人的"""

    def gone(self, *voices: str):
        """打開一首，選到第二個聲部，別台把它刪掉"""
        window = self.opened(*voices)
        self.click_words(window, "樂器表", voices[1])
        core = self.catalogs.core
        core.remove_voice(core.view.piece(core.view.pieces[0].id).voices[1].part_id)
        self.settle()
        self.assertEqual(self.chosen(window), voices[2])
        return window

    def test_the_first_key_says_it_is_gone_and_the_next_one_works(self):
        for key, held, after in (
            (Qt.Key_Delete, Qt.NoModifier, "吹管 梆笛｜拉弦 中胡"), (Qt.Key_Backspace, Qt.NoModifier, "吹管 梆笛｜拉弦 中胡"),
            (Qt.Key_F2, Qt.NoModifier, ""), (Qt.Key_Down, Qt.AltModifier, "吹管 梆笛｜拉弦 中胡 二胡"),
        ):
            with self.subTest(key=key):
                self.setUp()
                window = self.gone("梆笛", "高胡", "二胡", "中胡")
                drawn = self.drawn_list(window, "樂器表")
                QTest.keyClick(drawn, key, held)
                self.app.sendEvent(drawn, QKeyEvent(QEvent.KeyRelease, Qt.Key_Alt, Qt.NoModifier))
                self.assertEqual((self.sheet(window), self.told(window)), ("吹管 梆笛｜拉弦 二胡 中胡", "這個聲部已經被別台電腦刪掉了"))
                self.assertFalse([each for each in window.findChildren(QLineEdit) if each.property("inline")])
                QTest.keyClick(drawn, key, held)
                self.app.sendEvent(drawn, QKeyEvent(QEvent.KeyRelease, Qt.Key_Alt, Qt.NoModifier))
                if after:
                    self.assertEqual(self.sheet(window), after)
                else:
                    self.assertEqual(self.editor(window).text(), "二胡")

    def test_the_menu_key_says_so_too(self):
        window = self.gone("梆笛", "高胡", "二胡", "中胡")
        drawn = self.drawn_list(window, "樂器表")
        asking = QContextMenuEvent(QContextMenuEvent.Keyboard, QPoint(), drawn.mapToGlobal(QPoint()))
        self.app.sendEvent(drawn, asking)
        self.assertIsNone(QApplication.activePopupWidget())
        self.assertEqual(self.told(window), "這個聲部已經被別台電腦刪掉了")
        self.menu(window, "二胡")
        self.pick_with_keys("刪除聲部和它的譜")
        self.assertEqual(self.sheet(window), "吹管 梆笛｜拉弦 中胡")

    def test_going_to_a_row_by_hand_is_enough(self):
        window = self.gone("梆笛", "高胡", "二胡", "中胡")
        drawn = self.drawn_list(window, "樂器表")
        QTest.keyClick(drawn, Qt.Key_Down)
        QTest.keyClick(drawn, Qt.Key_Delete)
        self.assertEqual(self.sheet(window), "吹管 梆笛｜拉弦 二胡")

    def test_what_was_removed_or_undone_here_is_not_blamed_on_others(self):
        window = self.opened("梆笛", "高胡", "二胡", "中胡")
        self.menu(window, "高胡")
        self.pick_with_keys("刪除聲部和它的譜")
        drawn = self.drawn_list(window, "樂器表")
        QTest.keyClick(drawn, Qt.Key_Delete)
        self.assertEqual(self.sheet(window), "吹管 梆笛｜拉弦 中胡")
        self.adder(window).setFocus()
        self.type_words(self.adder(window), "曲笛")
        self.press(self.adder(window), Qt.Key_Return)
        drawn.setFocus()
        self.activate(window)
        QTest.keyClick(drawn, Qt.Key_Z, CONTROL)
        self.assertEqual((self.sheet(window), self.chosen(window)), ("吹管 梆笛｜拉弦 中胡", "中胡"))
        QTest.keyClick(drawn, Qt.Key_Delete)
        self.assertEqual(self.sheet(window), "吹管 梆笛")

    def test_a_section_is_not_set_for_another_instrument(self):
        """看譜那一欄選著「聲部組」時也一樣"""
        window = self.gone("梆笛", "口白", "人聲")
        window.resize(1400, 800)
        self.settle()
        choice = next(each for each in window.findChildren(Choice) if each.accessibleName() == "聲部組" and each.isVisible())
        choice.setFocus()
        QTest.keyClick(choice, Qt.Key_Down)
        self.settle()
        self.assertEqual((self.sheet(window), self.told(window)), ("吹管 梆笛｜未設定 人聲", "這個聲部已經被別台電腦刪掉了"))
        self.assertEqual(choice.currentText(), "未設定")
        QTest.keyClick(choice, Qt.Key_Down)
        self.settle()
        self.assertEqual(self.sheet(window), "吹管 梆笛 人聲")


    def test_a_section_is_not_set_for_what_it_has_become(self):
        """選單開著時別處把那一列改成別種樂器：聲部組跟著樂器、全社團共用，不替另一種換組；只改了全名的還是同一種，照樣換"""
        window = self.opened("梆笛", "琵琶", "口白", "人聲")
        window.resize(1400, 800)
        self.settle()
        core = self.catalogs.core
        self.menu(window, "琵琶")
        core.rename_voice(self.part_id(window, "琵琶"), "三角鐵")
        self.settle()
        self.pick_section("拉弦")
        self.assertEqual(self.told(window), "這個聲部剛剛改成別種樂器，沒有動它")
        self.assertEqual(core.view.book.section_of("三角鐵", OrchestraType.CHINESE), "")
        self.menu(window, "梆笛")
        core.set_instrument(core.view.book.instrument_of("梆笛"), InstrumentField.NAME, "小笛")
        self.settle()
        self.pick_section("拉弦")
        self.assertEqual(core.view.book.section_of("梆笛", OrchestraType.CHINESE), "拉弦")

    def test_the_section_beside_the_score_is_for_what_was_seen(self):
        """看譜那一欄的選單開著時改成別種樂器也一樣"""
        window = self.opened("梆笛", "口白")
        window.resize(1400, 800)
        self.click_words(window, "樂器表", "口白")
        self.settle()
        core = self.catalogs.core
        choice = next(each for each in window.findChildren(Choice) if each.accessibleName() == "聲部組" and each.isVisible())
        choice.showPopup()
        self.settle()
        core.rename_voice(self.part_id(window, "口白"), "人聲")
        self.settle()
        choice.view().setCurrentIndex(choice.model().index(choice.findText("拉弦"), 0))
        QTest.keyClick(choice.view(), Qt.Key_Return)
        self.settle()
        self.assertEqual(self.told(window), "這個聲部剛剛改成別種樂器，沒有動它")
        self.assertEqual([core.view.book.section_of(name, OrchestraType.CHINESE) for name in ("口白", "人聲")], ["", ""])
        self.assertEqual(choice.currentText(), "未設定")


class TestMoving(SheetTestCase):
    """拖動與鍵盤都能換位置"""

    def drag(self, window, voice: str, below: str, let_go: bool = True):
        """按住一個聲部，拖到另一列底下放開

        Args:
            window: 主視窗
            voice: 拖哪個
            below: 拖到寫著這幾個字的那一列的下緣
            let_go: 放開
        """
        drawn = self.drawn_list(window, "樂器表")
        rows = {text.words: row for row in reversed(range(drawn.count())) for text in drawn.texts_in(row)}
        start = drawn.visualItemRect(drawn.item(rows[voice])).center()
        end = drawn.visualItemRect(drawn.item(rows[below])).bottomLeft() + QPoint(start.x(), 0)
        self.mouse(drawn, QEvent.MouseButtonPress, start, Qt.LeftButton)
        for step in range(1, 6):
            self.mouse(drawn, QEvent.MouseMove, start + (end - start) * step / 5, Qt.LeftButton)
        if let_go:
            self.mouse(drawn, QEvent.MouseButtonRelease, end, Qt.NoButton)
        self.settle()

    def mouse(self, drawn, kind, place: QPoint, held):
        """滑鼠的一個動作；拖著移動時 QTest 送不出按著的鍵"""
        button = Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton
        event = QMouseEvent(kind, QPointF(place), QPointF(drawn.viewport().mapToGlobal(place)), button, held, Qt.NoModifier)
        self.app.sendEvent(drawn.viewport(), event)

    def test_dragging_within_a_section_says_nothing(self):
        window = self.opened("梆笛", "曲笛", "新笛", "高胡")
        self.drag(window, "梆笛", "新笛")
        self.assertEqual((self.sheet(window), self.told(window)), ("吹管 曲笛 新笛 梆笛｜拉弦 高胡", ""))
        self.assertEqual(self.chosen(window), "梆笛")
        self.click(window, "復原")
        self.assertEqual(self.sheet(window), "吹管 梆笛 曲笛 新笛｜拉弦 高胡")

    def test_dragging_what_has_become_another_instrument_moves_nothing(self):
        """拖過界線會替那種樂器換組，全社團一起換：拖著的時候別處改成別種樂器就不動；改的是全名，還是同一種，照樣換"""
        window = self.opened("梆笛", "琵琶", "二胡")
        core = self.catalogs.core
        for change, told, section in (
            (lambda: core.set_instrument(core.view.book.instrument_of("琵琶"), InstrumentField.NAME, "批把"), "「批把」換到拉弦了", "拉弦"),
            (lambda: core.rename_voice(self.part_id(window, "琵琶"), "三角鐵"), "這個聲部剛剛改成別種樂器，沒有動它", "彈撥"),
        ):
            with self.subTest(told=told):
                self.drag(window, "琵琶", "二胡", let_go=False)
                change()
                self.settle()
                drawn = self.drawn_list(window, "樂器表")
                self.mouse(drawn, QEvent.MouseButtonRelease, drawn._pointer.toPoint(), Qt.NoButton)
                self.settle()
                self.assertEqual(self.told(window), told)
                self.assertEqual(core.view.book.section_of("琵琶", OrchestraType.CHINESE), section)
                self.assertEqual(core.view.book.section_of("三角鐵", OrchestraType.CHINESE), "")
                while [voice.name for voice in window._catalog._voices.piece.voices] != ["梆笛", "琵琶", "二胡"] or \
                        core.view.book.section_of("琵琶", OrchestraType.CHINESE) != "彈撥":
                    core.undo()
                    self.settle()

    def test_dragging_past_a_line_changes_the_section_and_says_how_many_pieces(self):
        self.piece("春江花月夜", "二胡", "琵琶")
        self.piece("四季", "二胡 II")
        window = self.opened("高胡", "二胡", "大提琴")
        self.click_words(window, "曲目", "望春風")
        self.drag(window, "二胡", "低音　1")
        self.assertEqual(self.sheet(window), "拉弦 高胡｜低音 二胡 大提琴")
        self.assertEqual(self.told(window), "「二胡」換到低音了，3 首曲目的二胡都一起換")
        self.click(window.findChild(Toast), "復原")
        self.assertEqual(self.sheet(window), "拉弦 高胡 二胡｜低音 大提琴")

    def test_putting_it_back_where_it_was_is_not_a_change(self):
        window = self.opened("梆笛", "曲笛", "高胡")
        turns = self.catalogs.core.turns
        for voice, below in (("曲笛", "曲笛"), ("曲笛", "梆笛"), ("梆笛", "吹管　2")):
            self.drag(window, voice, below)
        self.assertEqual((self.sheet(window), self.catalogs.core.turns), ("吹管 梆笛 曲笛｜拉弦 高胡", turns))

    def test_escape_while_dragging_puts_it_back(self):
        window = self.opened("梆笛", "曲笛", "高胡")
        self.drag(window, "梆笛", "高胡", let_go=False)
        drawn = self.drawn_list(window, "樂器表")
        end = drawn.visualItemRect(drawn.item(drawn.count() - 1)).bottomLeft() + QPoint(100, 0)
        QTest.keyClick(drawn, Qt.Key_Escape)
        self.mouse(drawn, QEvent.MouseMove, end, Qt.LeftButton)  # 滑鼠還按著，再移動不會又拿起來
        self.mouse(drawn, QEvent.MouseButtonRelease, end, Qt.NoButton)
        self.assertEqual(self.sheet(window), "吹管 梆笛 曲笛｜拉弦 高胡")

    def test_letting_go_outside_the_list_puts_it_back(self):
        window = self.opened("梆笛", "高胡", "二胡", "大提琴")
        drawn, start = self.drawn_list(window, "樂器表"), self.place_of(window, "二胡")
        turns = self.catalogs.core.turns
        for outside in (QPoint(drawn.width() + 200, start.y() + 90), QPoint(start.x(), -80), QPoint(-60, start.y())):
            with self.subTest(outside=outside):
                self.mouse(drawn, QEvent.MouseButtonPress, start, Qt.LeftButton)
                for place in (self.place_of(window, "大提琴"), outside):
                    self.mouse(drawn, QEvent.MouseMove, place, Qt.LeftButton)
                self.assertEqual(self.lines_drawn(drawn), 0)
                self.mouse(drawn, QEvent.MouseButtonRelease, outside, Qt.NoButton)
                self.settle()
                self.assertEqual((self.sheet(window), self.catalogs.core.turns), ("吹管 梆笛｜拉弦 高胡 二胡｜低音 大提琴", turns))

    def lines_drawn(self, drawn) -> int:
        """清單上看得到幾條「會放在這裡」的線"""
        picture, color = drawn.viewport().grab().toImage(), look.colors().accent_text
        return sum(picture.pixelColor(look.PAD + 30, y).name() == color for y in range(picture.height()) if
                   picture.pixelColor(drawn.width() - look.PAD - 30, y).name() == color)

    def test_nothing_known_can_be_dropped_among_the_unset(self):
        window = self.opened("高胡", "二胡", "口白")
        self.drag(window, "高胡", "口白")
        self.assertEqual(self.sheet(window), "拉弦 二胡 高胡｜未設定 口白")
        self.drag(window, "口白", "二胡")
        self.assertEqual(self.sheet(window), "拉弦 二胡 口白 高胡")
        self.assertEqual(self.told(window), "「口白」換到拉弦了")

    def test_dragging_to_the_edge_scrolls(self):
        window = self.opened(*(f"二胡 {number}" for number in range(1, 41)))
        drawn = self.drawn_list(window, "樂器表")
        bar, edge = drawn.verticalScrollBar(), QPoint(100, drawn.viewport().height() - 3)
        self.assertGreater(bar.maximum(), 0)
        self.mouse(drawn, QEvent.MouseButtonPress, self.place_of(window, "二胡 I"), Qt.LeftButton)
        for place in (edge - QPoint(0, 40), edge):
            self.mouse(drawn, QEvent.MouseMove, place, Qt.LeftButton)
        self.wait_for(lambda: bar.value() == bar.maximum(), "捲到最下面")
        self.mouse(drawn, QEvent.MouseButtonRelease, edge, Qt.NoButton)
        self.settle()
        self.assertTrue(self.sheet(window).endswith("二胡 40 二胡 I"))

    def hold_alt(self, window, *keys):
        """按著 Alt 按幾個鍵，再放開（QTest 每按一個鍵都會把 Alt 放開）"""
        drawn, down, up = self.drawn_list(window, "樂器表"), QEvent.KeyPress, QEvent.KeyRelease
        strokes = [(kind, key, Qt.AltModifier) for key in keys for kind in (down, up)]
        for stroke in ((down, Qt.Key_Alt, Qt.AltModifier), *strokes, (up, Qt.Key_Alt, Qt.NoModifier)):
            self.app.sendEvent(drawn, QKeyEvent(*stroke))
        self.settle()

    def test_the_keyboard_moves_it_and_letting_go_is_one_step(self):
        window = self.opened("梆笛", "曲笛", "琵琶", "高胡")
        self.click_words(window, "樂器表", "曲笛")
        self.hold_alt(window, Qt.Key_Up)
        self.assertEqual(self.sheet(window), "吹管 曲笛 梆笛｜彈撥 琵琶｜拉弦 高胡")
        self.hold_alt(window, *[Qt.Key_Down] * 4)  # 過了彈撥、經過琵琶、過了拉弦
        self.assertEqual(self.sheet(window), "吹管 梆笛｜彈撥 琵琶｜拉弦 曲笛 高胡")
        self.assertEqual(self.told(window), "「曲笛」換到拉弦了")
        QTest.keyClick(self.drawn_list(window, "樂器表"), Qt.Key_Z, CONTROL)
        self.assertEqual(self.sheet(window), "吹管 曲笛 梆笛｜彈撥 琵琶｜拉弦 高胡")

    def test_there_and_back_with_the_keyboard_is_not_a_change(self):
        window = self.opened("梆笛", "曲笛", "高胡")
        turns = self.catalogs.core.turns
        self.click_words(window, "樂器表", "曲笛")
        self.hold_alt(window, Qt.Key_Down, Qt.Key_Down, Qt.Key_Up, Qt.Key_Up)
        self.hold_alt(window, Qt.Key_Down, Qt.Key_Escape)
        self.assertEqual((self.sheet(window), self.catalogs.core.turns), ("吹管 梆笛 曲笛｜拉弦 高胡", turns))

    def alt(self, window, kind, key):
        """按著 Alt 時按下或放開一個鍵"""
        held = Qt.NoModifier if kind == QEvent.KeyRelease and key == Qt.Key_Alt else Qt.AltModifier
        self.app.sendEvent(self.drawn_list(window, "樂器表"), QKeyEvent(kind, key, held))
        self.settle()

    def test_other_keys_do_nothing_while_one_is_held(self):
        """按著 Alt 拿起一個聲部，不小心按到別的鍵：清單不變，放開還是放在看到的地方"""
        for key in (Qt.Key_Left, Qt.Key_Right, Qt.Key_F2, Qt.Key_Delete, Qt.Key_Return, Qt.Key_Home):
            with self.subTest(key=key):
                self.setUp()
                window = self.opened("梆笛", "琵琶", "高胡", "二胡")
                self.click_words(window, "樂器表", "二胡")
                self.alt(window, QEvent.KeyPress, Qt.Key_Up)
                line = self.lines_drawn(self.drawn_list(window, "樂器表"))
                self.assertGreater(line, 0)
                self.alt(window, QEvent.KeyPress, key)
                self.assertEqual(self.sheet(window), "吹管 梆笛｜彈撥 琵琶｜拉弦 高胡 二胡")
                self.assertEqual(self.lines_drawn(self.drawn_list(window, "樂器表")), line)
                self.alt(window, QEvent.KeyRelease, Qt.Key_Alt)
                self.assertEqual(self.sheet(window), "吹管 梆笛｜彈撥 琵琶｜拉弦 二胡 高胡")

    def fold_and_drag(self, window, below: str):
        """改了梆笛的人數、收起吹管，拖著二胡到 below 底下時按復原；還沒放開

        Returns:
            放開的地方
        """
        self.edit(window, "梆笛", "2", "人數")
        self.click_words(window, "樂器表", "吹管　2")
        self.click_words(window, "樂器表", "二胡")
        self.drag(window, "二胡", below, let_go=False)
        drawn = self.drawn_list(window, "樂器表")
        there = drawn.visualItemRect(drawn.item(next(
            row for row in range(drawn.count()) if any(text.words == below for text in drawn.texts_in(row))
        ))).bottomLeft() + QPoint(100, 0)
        QTest.keyClick(drawn, Qt.Key_Z, CONTROL)
        self.settle()
        self.assertEqual(self.told(window), "復原了")
        self.assertEqual(self.sheet(window), "吹管（收）｜彈撥 琵琶｜拉弦 高胡 二胡")  # 拿著的時候不動
        return there

    def test_undo_while_dragging_waits_and_the_voice_lands_where_it_was_shown(self):
        """復原的是收起來的那一段：拿著的時候不打開它，放在看到的那條線，不是同一個高度的別處"""
        window = self.opened("梆笛", "曲笛", "琵琶", "高胡", "二胡")
        there = self.fold_and_drag(window, "琵琶")
        drawn = self.drawn_list(window, "樂器表")
        self.mouse(drawn, QEvent.MouseMove, there, Qt.LeftButton)
        self.assertGreater(self.lines_drawn(drawn), 0)
        self.mouse(drawn, QEvent.MouseButtonRelease, there, Qt.NoButton)
        self.settle()
        self.assertEqual((self.sheet(window), self.chosen(window)), ("吹管 梆笛 曲笛｜彈撥 琵琶 二胡｜拉弦 高胡", "二胡"))

    def test_undo_while_dragging_takes_you_there_once_it_is_put_back(self):
        window = self.opened("梆笛", "曲笛", "琵琶", "高胡", "二胡")
        self.fold_and_drag(window, "琵琶")
        drawn = self.drawn_list(window, "樂器表")
        QTest.keyClick(drawn, Qt.Key_Escape)
        self.settle()
        self.assertEqual((self.sheet(window), self.chosen(window)), ("吹管 梆笛 曲笛｜彈撥 琵琶｜拉弦 高胡 二胡", "梆笛"))
        self.assertIn("梆笛", self.words_on(window))  # 看譜那邊也是

    def test_dragging_right_after_typing_goes_where_it_was_shown(self):
        """名稱打到一半就去拖別的聲部：打的收下，清單等放下才重寫；改了名稱的那一組不在了也一樣"""
        for typed, before, after in (
            ("曲笛", "吹管 梆笛 曲笛｜彈撥 琵琶 柳琴｜拉弦 高胡", "吹管 梆笛｜彈撥 柳琴 琵琶｜拉弦 高胡 中胡"),
            ("口白", "彈撥 琵琶 柳琴｜拉弦 高胡｜未設定 口白", "彈撥 柳琴 琵琶｜拉弦 高胡 中胡"),
            ("梆笛", "吹管 梆笛｜彈撥 琵琶 柳琴｜拉弦 高胡", "彈撥 柳琴 琵琶｜拉弦 高胡 中胡"),
        ):
            with self.subTest(typed=typed):
                self.setUp()
                window = self.opened(*(words for words in before.replace("｜", " ").split() if words[0] in "梆曲琵柳高口"))
                self.click_words(window, "樂器表", typed)
                self.click_words(window, "樂器表", typed)
                self.editor(window).selectAll()
                self.type_words(self.editor(window), "中胡")
                self.editor(window).completer().popup().hide()
                drawn = self.drawn_list(window, "樂器表")
                there = self.place_of(window, "柳琴") + QPoint(0, 16)
                QTest.mousePress(drawn.viewport(), Qt.LeftButton, pos=self.place_of(window, "琵琶"))  # 打字的欄位收起來了
                self.mouse(drawn, QEvent.MouseMove, there, Qt.LeftButton)
                self.settle()
                self.assertEqual(self.sheet(window), before)
                self.assertGreater(self.lines_drawn(drawn), 0)
                self.mouse(drawn, QEvent.MouseButtonRelease, there, Qt.NoButton)
                self.settle()
                self.assertEqual((self.sheet(window), self.chosen(window)), (after, "琵琶"))

    def test_another_piece_opened_while_dragging_lets_go(self):
        self.piece("四季", "二胡")
        window = self.opened("梆笛", "曲笛", "高胡")
        self.click_words(window, "曲目", "望春風")
        self.drag(window, "梆笛", "高胡", let_go=False)
        other = next(entry.id for entry in self.catalogs.core.view.pieces if entry.title == "四季")
        window.findChild(CatalogPage).open_piece(other)
        drawn, turns = self.drawn_list(window, "樂器表"), self.catalogs.core.turns
        self.assertEqual(self.lines_drawn(drawn), 0)
        self.mouse(drawn, QEvent.MouseMove, QPoint(100, 60), Qt.LeftButton)
        self.mouse(drawn, QEvent.MouseButtonRelease, QPoint(100, 60), Qt.NoButton)
        self.assertEqual((self.sheet(window), self.catalogs.core.turns), ("拉弦 二胡", turns))

    def test_the_menu_moves_it_too(self):
        window = self.opened("梆笛", "曲笛", "高胡")
        self.menu(window, "梆笛")
        self.pick_with_keys("往下移\tAlt+↓")
        self.assertEqual(self.sheet(window), "吹管 曲笛 梆笛｜拉弦 高胡")
        self.menu(window, "梆笛")
        self.pick_section("拉弦")
        self.assertEqual((self.sheet(window), self.sections), ("吹管 曲笛｜拉弦 梆笛 高胡", ["彈撥", "打擊", "拉弦", "低音"]))


class TestSections(SheetTestCase):
    """聲部組收合，與還沒分組的樂器"""

    def test_a_section_folds_and_stays_folded_in_other_pieces(self):
        self.piece("春江花月夜", "曲笛", "琵琶")
        window = self.opened("梆笛", "高胡")
        self.click_words(window, "曲目", "望春風")
        self.click_words(window, "樂器表", "吹管　1")
        self.assertEqual(self.sheet(window), "吹管（收）｜拉弦 高胡")
        self.click_words(window, "曲目", "春江花月夜")
        self.assertEqual(self.sheet(window), "吹管（收）｜彈撥 琵琶")
        self.adder(window).setFocus()
        self.type_words(self.adder(window), "新笛")
        self.press(self.adder(window), Qt.Key_Return)
        self.assertEqual(self.sheet(window), "吹管 曲笛 新笛｜彈撥 琵琶")

    def test_the_keyboard_folds_and_unfolds(self):
        window = self.opened("梆笛", "曲笛", "高胡")
        self.click_words(window, "樂器表", "曲笛")
        drawn = self.drawn_list(window, "樂器表")
        QTest.keyClick(drawn, Qt.Key_Left)
        self.assertEqual((self.sheet(window), self.chosen(window)), ("吹管（收）｜拉弦 高胡", ""))
        self.assertIn("曲笛", self.words_on(window))  # 看的還是它
        QTest.keyClick(drawn, Qt.Key_Down)
        self.assertEqual(self.chosen(window), "高胡")
        QTest.keyClick(drawn, Qt.Key_Up)
        self.assertEqual(self.chosen(window), "高胡")  # 走到標題，還沒換
        QTest.keyClick(drawn, Qt.Key_Return)
        self.assertEqual((self.sheet(window), self.chosen(window)), ("吹管 梆笛 曲笛｜拉弦 高胡", "梆笛"))

    def test_a_section_in_two_places_unfolds_where_the_keyboard_is(self):
        """二胡換到低音之後，這一首的拉弦分成兩段：收起來再打開，走到的是按的那一段"""
        self.piece("春江花月夜", "二胡")
        window = self.opened("高胡", "二胡", "中胡", "琵琶")
        core = self.catalogs.core
        other = next(entry.id for entry in core.view.pieces if entry.title == "春江花月夜")
        core.set_section(core.view.piece(other).voices[0].part_id, "低音")
        self.click_words(window, "曲目", "望春風")
        self.assertEqual(self.sheet(window), "拉弦 高胡｜低音 二胡｜拉弦 中胡｜彈撥 琵琶")
        self.click_words(window, "樂器表", "中胡")
        drawn = self.drawn_list(window, "樂器表")
        QTest.keyClick(drawn, Qt.Key_Left)
        self.assertEqual(self.sheet(window), "拉弦（收）｜低音 二胡｜拉弦（收）｜彈撥 琵琶")
        QTest.keyClick(drawn, Qt.Key_Down)
        self.assertEqual(self.chosen(window), "琵琶")
        QTest.keyClick(drawn, Qt.Key_Up)
        QTest.keyClick(drawn, Qt.Key_Return)
        self.assertEqual((self.sheet(window), self.chosen(window)), ("拉弦 高胡｜低音 二胡｜拉弦 中胡｜彈撥 琵琶", "中胡"))

    def test_an_instrument_not_known_is_set_once_for_every_piece(self):
        self.piece("春江花月夜", "口白", "琵琶")
        window = self.opened("高胡", "口白")
        window.resize(1400, 800)
        self.click_words(window, "曲目", "望春風")
        self.assertEqual(self.sheet(window), "拉弦 高胡｜未設定 口白")
        self.assertNotIn("這種樂器還沒分組", self.words_on(window))
        self.click_words(window, "樂器表", "口白")
        self.assertIn("這種樂器還沒分組", self.words_on(window))
        choice = next(each for each in window.findChildren(Choice) if each.accessibleName() == "聲部組" and each.isVisible())
        self.assertEqual(
            [choice.itemText(row) for row in range(choice.count())], ["未設定", "吹管", "彈撥", "打擊", "拉弦", "低音"],
        )
        choice.setFocus()
        for _step in range(3):
            QTest.keyClick(choice, Qt.Key_Down)
            self.settle()
            if not choice.isVisible():
                break
        self.assertFalse(choice.isVisible())
        self.assertEqual(self.sheet(window), "吹管 口白｜拉弦 高胡")
        self.assertEqual(self.told(window), "「口白」換到吹管了，2 首曲目的口白都一起換")
        self.click_words(window, "曲目", "春江花月夜")
        self.click_words(window, "樂器表", "口白")
        self.assertNotIn("這種樂器還沒分組", self.words_on(window))

    def test_a_western_piece_has_western_sections(self):
        window = self.opened("長笛", "小提琴", "大提琴")
        self.assertEqual(self.sheet(window), "木管 長笛｜弦樂 小提琴 大提琴")
        self.menu(window, "長笛")
        self.pick_section("鍵盤")
        self.assertEqual(self.sections, ["銅管", "打擊", "鍵盤", "弦樂"])


class TestComingBack(SheetTestCase):
    """在別的地方按復原，帶回改的那一頁、那一首、那個聲部"""

    def test_from_another_page_and_another_piece(self):
        self.piece("春江花月夜", "琵琶")
        window = self.opened("梆笛", "高胡")
        self.click_words(window, "曲目", "望春風")
        self.edit(window, "高胡", "二胡")
        self.click_words(window, "曲目", "春江花月夜")
        self.click(window, "設定")
        QTest.keyClick(window, Qt.Key_Z, CONTROL)
        self.settle()
        self.assertTrue(self.button(window, "譜庫").isChecked())
        self.assertEqual((self.sheet(window), self.chosen(window)), ("吹管 梆笛｜拉弦 高胡", "高胡"))
        self.click(window, "演出")
        self.click(window.findChild(Toast), "重做")
        self.assertEqual((self.sheet(window), self.chosen(window)), ("吹管 梆笛｜拉弦 二胡", "二胡"))

    def test_an_import_can_be_taken_back(self):
        self.piece("春江花月夜", "琵琶")
        window = self.opened("梆笛")
        self.click(window, "演出")
        self.click(window, "復原")
        self.assertEqual([row[0] for row in self.rows_of(window, "曲目")], ["春江花月夜"])
        self.assertEqual(self.sheet(window), "彈撥 琵琶")
        self.click(window, "演出")
        self.click(window.findChild(Toast), "重做")
        self.assertEqual(self.sheet(window), "吹管 梆笛")
        self.assertIn("望春風", self.words_on(window))

    def test_what_another_computer_changed_since_is_told(self):
        window = self.opened("梆笛")
        spot = Spot(piece_id=self.catalogs.core.view.pieces[0].id)
        stayed = tuple(ScorePlace("p9", "", f"t{number}", "將進酒", voice) for number, voice in enumerate(("", "梆笛", "琵琶", "二胡", "中胡")))
        for done, words in (
            (Travelled(spot, 2), "復原了　2 處別台電腦改過，沒有動"), (Travelled(spot, 1, is_changed=False), "別台電腦改過了，沒有動"),
            (Travelled(spot, stayed=stayed[2:3]), "復原了　譜還在「將進酒」：琵琶"),
            (Travelled(spot, is_changed=False, stayed=stayed), "別台電腦改過了，沒有動　譜還在「將進酒」：總譜、梆笛、琵琶等 5 份"),
        ):
            with mock.patch.object(self.catalogs.core, "undo", return_value=done):  # 真的兩台電腦在 test_catalog_undo.py
                window.undo()
            self.assertEqual(self.told(window), words)

    def test_what_is_still_being_done_cannot_be_undone_yet(self):
        window = self.opened("梆笛")
        with self.catalogs.core.one_step():
            self.piece("四季", "二胡")
            self.app.processEvents()
            self.assertFalse(self.button(window, "復原").isEnabled())
            QTest.keyClick(window, Qt.Key_Z, CONTROL)
            self.assertEqual(self.told(window), "還在做，做完才能復原")
        self.app.processEvents()
        self.click(window, "復原")
        self.assertEqual([row[0] for row in self.rows_of(window, "曲目")], ["望春風"])

    def test_still_there_after_closing(self):
        window = self.opened("梆笛")
        self.edit(window, "梆笛", "曲笛")
        window.close()
        window = self.open_window()
        self.click(window, "復原")
        self.assertEqual(self.sheet(window), "吹管 梆笛")

    def test_headcount_typed_in_the_window_is_in_the_catalog(self):
        window = self.opened("梆笛")
        self.click_words(window, "樂器表", "梆笛")
        self.click_words(window, "樂器表", "梆笛", "人數")
        self.type_in(window, "1-2")
        window.close()
        core = self.open_core()
        self.assertEqual(core.view.piece(core.view.pieces[0].id).voices[0].headcount, Headcount(1, 2))


class TestLayout(SheetTestCase):
    """各種寬度下對齊、不截字、不重疊；鍵盤碰得到每一個能按的"""

    def each_sheet(self):
        """每種語言：重名又缺譜的、人數很寬的、沒分組的、收起來的、沒有樂器表的"""
        self.files = FileService()
        long = self.piece("望春風", "竹笛 I 兼口笛與簫、壎，第二樂章起換新笛", "二胡 I", "二胡1", "口白", lacking=("二胡 I", "二胡1", "口白"))
        self.piece("空的")
        core = self.open_core()
        for voice in core.view.piece(long).voices[:2]:
            core.set_headcount(voice.part_id, Headcount(100, 120))
        window = self.open_window()
        for language in ("zh_TW", "en"):
            window.go(Place.SETTINGS)
            self.choose(window, "介面語言" if get_locale() == "zh_TW" else "Language", language)
            window.go(Place.CATALOG)
            self.click_words(window, t("library.pieces"), "望春風")
            for voice in ("二胡 I", "口白", "竹笛 I 兼口笛與簫、壎，第二樂章起換新笛"):
                self.click_words(window, t("library.sheet"), voice)
                if voice.startswith("竹笛"):
                    self.wait_for(lambda: t("score.pages", count=1) in self.words_on(window), "譜打開")
                yield window, language, voice
            drawn = self.drawn_list(window, t("library.sheet"))
            QTest.keyClick(drawn, Qt.Key_Left)
            yield window, language, "收起來"
            QTest.keyClick(drawn, Qt.Key_Right)
            self.click_words(window, t("library.pieces"), "空的")
            yield window, language, "空的"

    def test_long_names_keep_their_numbers(self):
        """英文名稱長，放不下時截前面的字：分得出第一部與第二部"""
        names = ("加鍵高音嗩吶 I", "加鍵高音嗩吶 II", "加鍵高音嗩吶 I、II", "二胡 I")
        self.piece("望春風", *names)
        window = self.open_window()
        self.catalogs.core.set_voice_language(LOCALE_EN)
        window.resize(900, 700)
        self.app.processEvents()
        drawn = self.drawn_list(window, "樂器表")
        shown = []
        for row in range(drawn.count()):
            if not drawn.line(row).heading:
                box = drawn.box(drawn.visualItemRect(drawn.item(row)))
                shown.append(next(
                    text.shown(drawn.font()) for text in drawn._painter.texts(drawn.line(row).data, box, RowState()) if text.short
                ))
        self.assertEqual(len(set(shown)), len(shown), shown)
        self.assertEqual([words.split("…")[-1] for words in shown[1:4]], [" I", " II", " I, II"])
        self.assertEqual(shown[4], "Erhu I")

    def test_marks_do_not_move_and_names_are_whole_at_every_width(self):
        """滑過、選到時標記留在原處；放不下時名稱優先，分得出 I 與 II"""
        for language in ("zh_TW", "en"):
            self.setUp()
            names = ("二胡 I", "二胡 I", "二胡 II", "二胡 III", "高音嗩吶 II")
            self.piece("望春風", *names, lacking=names[1:])
            window = self.open_window()
            window.go(Place.SETTINGS)
            self.choose(window, "介面語言" if get_locale() == "zh_TW" else "Language", language)
            window.go(Place.CATALOG)
            for width in (900, 1000, 1100, 1240, 1400):
                window.resize(width, 700)
                self.app.processEvents()
                drawn, painter = self.drawn_list(window, t("library.sheet")), self.drawn_list(window, t("library.sheet"))._painter
                for row in range(drawn.count()):
                    if drawn.line(row).heading:
                        continue
                    box = drawn.box(drawn.visualItemRect(drawn.item(row)))
                    states = [painter.texts(drawn.line(row).data, box, RowState(*each)) for each in (
                        (False, False), (False, True), (True, False),
                    )]
                    marks = [[(text.words, text.box) for text in texts if text.ground == "warn_ground"] for texts in states]
                    with self.subTest(language=language, width=width, row=row):
                        self.assertEqual(marks, [marks[0]] * 3)
                        self.assertFalse([text.words for texts in states for text in texts if text.is_cut(drawn.font())])

    def test_the_menu_of_presets_does_not_cover_its_button(self):
        window = self.opened()
        window.move(0, window.screen().availableGeometry().bottom() - window.height())
        self.app.processEvents()
        button = self.button(window, "用預設的")
        self.click(window, "用預設的")
        menu = QApplication.activePopupWidget()
        there = QRect(button.mapToGlobal(QPoint()), button.size())
        self.assertFalse(menu.geometry().intersects(there), (menu.geometry(), there))
        self.assertTrue(window.screen().availableGeometry().contains(menu.geometry()))
        menu.close()

    def test_it_is_tidy_at_every_width(self):
        for window, language, what in self.each_sheet():
            with self.subTest(language=language, what=what):
                self.assertEqual(layout_problems(window.centralWidget()), [])

    def test_the_keyboard_reaches_everything_that_can_be_pressed(self):
        for window, language, what in self.each_sheet():
            with self.subTest(language=language, what=what):
                self.assertEqual(out_of_keyboard_reach(window), [])


if __name__ == "__main__":
    unittest.main()
