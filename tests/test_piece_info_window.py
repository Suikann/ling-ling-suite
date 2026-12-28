# -*- coding: utf-8 -*-
"""
曲目資訊那一頁、曲名下面的樂章與版本選單、設定的檔名格式：從主視窗操作（ui/app/info_page.py、place_menus.py、naming_card.py）
"""
import os
import sys
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QFocusEvent, QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from core.catalog_constants import SHEET_MOVEMENTS, SHEET_PIECES
from core.catalog_rows import numbered_records
from core.catalog_scores import ScorePlace
from core.catalog_steps import Area, Spot
from core.constants import LOCALE_EN, LOCALE_ZH_TW
from core.locale import set_locale, t
from core.piece_info import InfoField
from tests.catalog_core_case import add_places
from tests.page_layout import layout_problems, out_of_keyboard_reach
from tests.saving_fields import SavingFieldCase
from tests.stocked_catalog import Stocked, StockedMovement, stock
from ui.app.parts import Choice, Field
from ui.app.window import Place

SPRING = Stocked("春天", "顧冠仁", movements=(
    StockedMovement("1", "杜鵑花開", ("梆笛", "二胡")), StockedMovement("4", "水鄉綠野", ("梆笛 曲笛", "二胡"), lacking=("二胡",)),
))
WIND = Stocked("望春風", "鄧雨賢", ("梆笛", "二胡"))


class InfoWindowTestCase(SavingFieldCase):
    """「春天」兩個樂章，「望春風」沒有分樂章；打開「春天」"""

    def setUp(self):
        super().setUp()
        stock(self.catalog, SPRING, WIND)
        self.window = self.open_window()
        self.core = self.catalogs.core
        self.pick_piece("春天")

    def pick_piece(self, title: str):
        """點左邊清單的一首"""
        self.click_words(self.window, "曲目", title)

    def field(self, name: str) -> Field:
        """畫面上叫這個名稱的欄位"""
        return next(field for field in self.window.findChildren(Field) if field.accessibleName() == name and field.isVisible())

    def write(self, name: str, words: str):
        """把一欄換成這幾個字，按 Enter"""
        field = self.field(name)
        field.setFocus()
        field.selectAll()
        self.type_words(field, words) if words else QTest.keyClick(field, Qt.Key_Delete)
        QTest.keyClick(field, Qt.Key_Return)
        QTest.qWait(1)

    def elsewhere(self, title: str, **values: str):
        """背後別的地方改了一首的曲目那一列"""
        def plan(edits):
            """找到那一首，改"""
            number = next(number for number, row in numbered_records(edits.tables[SHEET_PIECES], SHEET_PIECES) if row["title"] == title)
            for key, value in values.items():
                edits.set(SHEET_PIECES, number, key, value)
        self.core._change(plan)
        QTest.qWait(1)

    def title_of(self, piece_id: str) -> str:
        """譜庫裡那一首現在叫什麼"""
        return self.core.view.piece(piece_id).title


class TestInfoPage(InfoWindowTestCase):
    """改了就存，看得到會變成什麼樣子"""

    def setUp(self):
        super().setUp()
        self.click(self.window, "曲目資訊")

    def test_it_shows_what_is_filled_in(self):
        shown = {name: self.field(name).text() for name in ("曲名", "第幾樂章", "樂章名稱", "作曲", "編曲", "版本名稱")}
        self.assertEqual(shown, {"曲名": "春天", "第幾樂章": "Ⅰ", "樂章名稱": "杜鵑花開", "作曲": "顧冠仁", "編曲": "", "版本名稱": ""})

    def test_typing_changes_the_preview_and_leaving_the_field_saves(self):
        self.field("體裁").setFocus()
        self.type_words(self.field("體裁"), "組曲")
        self.assertIn("《春天》組曲 Ⅰ、Ⅳ", self.words_on(self.window))
        self.assertEqual(self.core.view.info(self.core.view.pieces[0].id).values[InfoField.FORM], "")
        QTest.keyClick(self.field("體裁"), Qt.Key_Tab)
        QTest.qWait(1)
        self.assertEqual(self.core.view.info(self.core.view.pieces[0].id).values[InfoField.FORM], "組曲")

    def test_the_three_lines(self):
        words = self.words_on(self.window)
        for line in ("《春天》 Ⅰ、Ⅳ", "春天 Ⅰ 杜鵑花開", "01-杜鵑花開-梆笛.pdf"):
            self.assertIn(line, words)

    def test_the_title_changes_in_the_list_and_undo_comes_back_here(self):
        self.write("曲名", "四季")
        self.assertIn("四季", str(self.rows_of(self.window, "曲目")))
        self.click(self.window, "完成")
        self.window.undo()
        self.assertEqual(self.field("曲名").text(), "春天")

    def test_undo_keys_work_right_after_saving(self):
        self.activate(self.window)
        self.write("曲名", "四季")
        self.assertTrue(self.field("曲名").hasFocus())
        QTest.keyClick(self.field("曲名"), Qt.Key_Z, Qt.ControlModifier)
        QTest.qWait(1)
        self.assertEqual(self.field("曲名").text(), "春天")

    def test_what_cannot_be_is_told_and_goes_back(self):
        for name, words, told in (("曲名", "", "曲名不能空著"), ("第幾樂章", "尾聲", "看不懂第幾樂章：「尾聲」"), ("時長（分鐘）", "很久", "看不懂時長：「很久」")):
            with self.subTest(name=name):
                before = self.field(name).text()
                self.write(name, words)
                self.assertIn(told, self.words_on(self.window))
                self.assertEqual(self.field(name).text(), before)

    def test_the_number_is_written_the_same_way(self):
        self.write("第幾樂章", "第二樂章")
        self.assertEqual(self.field("第幾樂章").text(), "Ⅱ")

    def test_the_genre_from_the_menu_or_typed(self):
        field = self.field("曲種")
        QTest.mouseClick(field, Qt.LeftButton, pos=QPoint(field.width() - 12, field.height() // 2))
        self.pick_from_menu("絲竹")
        self.assertEqual((field.text(), self.core.view.info(self.core.view.pieces[0].id).values[InfoField.GENRE]), ("絲竹", "絲竹"))
        self.write("曲種", "吹打樂")
        field.setFocus()
        QTest.keyClick(field, Qt.Key_Down)
        self.assertEqual([action.text() for action in QApplication.activePopupWidget().actions()], ["國樂合奏", "協奏曲", "絲竹", "獨奏與重奏", "吹打樂"])
        QApplication.activePopupWidget().close()

    def test_a_whole_piece_becomes_a_movement_and_the_page_follows(self):
        self.pick_piece("望春風")
        self.write("第幾樂章", "2")
        self.assertEqual(self.field("第幾樂章").text(), "Ⅱ")
        self.write("樂章名稱", "尾聲")
        self.assertIn("望春風 Ⅱ 尾聲", self.words_on(self.window))
        self.assertEqual(self.core.view.pieces[1].movements[0].name, "尾聲")


class TestTheOneOnScreen(InfoWindowTestCase):
    """按到、打到的一定是看到的那一首；打到一半的字不會不見"""

    def setUp(self):
        super().setUp()
        self.click(self.window, "曲目資訊")
        self.spring, self.wind = (piece.id for piece in self.core.view.pieces)
        self.activate(self.window)

    def test_picking_another_piece_saves_what_was_typed_to_the_first(self):
        field = self.field("備註")
        field.setFocus()
        self.type_words(field, "定弦低半音")
        self.pick_piece("望春風")
        QTest.qWait(1)
        notes = [self.core.view.info(piece).values[InfoField.NOTES] for piece in (self.spring, self.wind)]
        self.assertEqual((notes, self.field("備註").text(), self.field("曲名").text()), (["定弦低半音", ""], "", "望春風"))

    def notes_of(self) -> list:
        """兩首的備註"""
        return [self.core.view.info(piece).values[InfoField.NOTES] for piece in (self.spring, self.wind)]

    def test_undo_with_words_not_saved_yet_takes_those_back_first(self):
        """打到一半按「復原」：最後做的是剛打的那幾個字，不是另一首的"""
        self.core.set_info(self.wind, "", self.core.view.piece(self.wind).edition_id, InfoField.TITLE, "雨夜花")
        field = self.field("備註")
        field.setFocus()
        self.type_words(field, "定弦低半音")
        self.click(self.window, "復原")
        self.assertEqual((self.title_of(self.wind), self.notes_of(), field.text()), ("雨夜花", ["", ""], ""))
        self.click(self.window, "重做")
        self.assertEqual(self.notes_of(), ["定弦低半音", ""])
        self.window.undo()
        self.window.undo()
        QTest.qWait(1)
        self.assertEqual((self.title_of(self.wind), self.notes_of()), ("望春風", ["", ""]))

    def test_redo_with_words_not_saved_yet_only_saves_them(self):
        """又打了別的就沒有可以重做的，跟平常一樣：不會跳到另一首，也不會說重做了"""
        self.core.set_info(self.wind, "", self.core.view.piece(self.wind).edition_id, InfoField.TITLE, "雨夜花")
        self.core.undo()
        field = self.field("備註")
        field.setFocus()
        self.type_words(field, "定弦低半音")
        QTest.keySequence(field, QKeySequence(QKeySequence.Redo))
        QTest.qWait(1)
        self.assertEqual((self.title_of(self.wind), self.notes_of()), ("望春風", ["定弦低半音", ""]))
        self.assertEqual((self.field("曲名").text(), field.text()), ("春天", "定弦低半音"))
        self.assertIn(t("window.redo.none"), self.words_on(self.window))
        self.assertTrue(self.core.can_undo)

    def test_the_button_beside_what_was_said_only_does_that_one_thing(self):
        self.write("體裁", "組曲")
        self.window.undo()
        QTest.qWait(1)
        field = self.field("備註")
        field.setFocus()
        self.type_words(field, "定弦低半音")
        QTest.mouseClick(self.button(self.window._toast, "重做"), Qt.LeftButton)
        QTest.qWait(1)
        self.assertEqual((self.core.view.info(self.spring).values[InfoField.FORM], self.notes_of()), ("組曲", ["", ""]))
        self.assertEqual((field.text(), field.hasFocus()), ("定弦低半音", True))

    def test_something_else_changed_between_pressing_and_letting_go(self):
        """按下的時候說的是哪一件，放開就只做那一件；做不到就說一聲"""
        self.write("體裁", "組曲")
        self.window.say("改了體裁", undoable=True)
        button = self.button(self.window._toast, "復原")
        QTest.mousePress(button, Qt.LeftButton)
        self.core.set_info(self.wind, "", "", InfoField.LEVEL, "難")
        self.window.say("改了難度", undoable=True)
        QTest.mouseRelease(button, Qt.LeftButton)
        QTest.qWait(1)
        self.assertEqual(self.core.view.info(self.spring).values[InfoField.FORM], "組曲")
        self.assertEqual(self.core.view.info(self.wind).values[InfoField.LEVEL], "難")
        self.assertIn(t("window.undo.passed"), self.words_on(self.window))

    def test_words_that_are_refused_stop_the_undo(self):
        self.write("體裁", "組曲")
        field = self.field("時長（分鐘）")
        field.setFocus()
        self.type_words(field, "很久")
        self.window.undo()
        QTest.qWait(1)
        self.assertEqual(self.core.view.info(self.spring).values[InfoField.FORM], "組曲")
        self.assertIn("看不懂時長：「很久」", self.words_on(self.window))

    def test_looking_at_another_program_is_not_leaving_the_field(self):
        field = self.field("備註")
        field.setFocus()
        self.type_words(field, "定弦")
        turns = self.core.turns
        QApplication.sendEvent(field, QFocusEvent(QEvent.FocusOut, Qt.ActiveWindowFocusReason))
        self.assertEqual((self.core.turns, field.text()), (turns, "定弦"))
        with patch.object(Field, "hasFocus", return_value=False):  # 視窗不在作用中時 Qt 這麼說
            self.elsewhere("春天", notes="別台寫的")
        self.assertEqual(field.text(), "定弦")

    def test_escape_puts_back_what_was_there(self):
        self.write("備註", "定弦低半音")
        turns, field = self.core.turns, self.field("備註")
        field.selectAll()
        self.type_words(field, "打錯了")
        QTest.keyClick(field, Qt.Key_Escape)
        self.assertEqual(field.text(), "定弦低半音")
        QTest.keyClick(field, Qt.Key_Tab)
        QTest.qWait(1)
        self.assertEqual((self.core.turns, field.text()), (turns, "定弦低半音"))

    def test_escape_also_puts_back_the_preview(self):
        field = self.field("體裁")
        field.setFocus()
        self.type_words(field, "組曲")
        self.assertIn("《春天》組曲 Ⅰ、Ⅳ", self.words_on(self.window))
        QTest.keyClick(field, Qt.Key_Escape)
        self.assertIn("《春天》 Ⅰ、Ⅳ", self.words_on(self.window))

    def test_what_cannot_be_stored_stays_in_the_field(self):
        field = self.field("備註")
        field.setFocus()
        self.type_words(field, "定弦低半音")
        with patch.object(self.core, "set_info", side_effect=OSError("disk full")):
            QTest.keyClick(field, Qt.Key_Tab)
            QTest.qWait(1)
        self.assertEqual((field.text(), self.notes_of()), ("定弦低半音", ["", ""]))
        field.setFocus()
        QTest.keyClick(field, Qt.Key_Return)
        QTest.qWait(1)
        self.assertEqual(self.notes_of(), ["定弦低半音", ""])

    def test_what_cannot_be_stored_keeps_the_page_open(self):
        """寫不進這台電腦：換到別首、按「完成」、換頁都留在這裡，字還在；關視窗時先說，再按一次就關"""
        field = self.field("備註")
        field.setFocus()
        self.type_words(field, "定弦低半音")
        with patch.object(self.core._store, "save", side_effect=OSError("disk full")):
            for name, leave in (
                ("換到別首", lambda: self.pick_piece("望春風")), ("完成", lambda: self.click(self.window, "完成")),
                ("換頁", lambda: self.click(self.window, "演出")), ("別處改的", self.window._open_elsewhere),
                ("看一份譜", lambda: self.window._catalog.open_score(ScorePlace(self.wind, "", "", "望春風", ""))),
            ):
                with self.subTest(name=name):
                    leave()
                    QTest.qWait(1)
                    self.assertTrue(field.isVisible())
                    self.assertEqual((field.text(), self.field("曲名").text(), field.hasFocus()), ("定弦低半音", "春天", True))
                    self.assertTrue(self.button(self.window, "譜庫").isChecked())
            self.assertFalse(self.window.close())
            self.assertIn(t("window.typed.closing"), self.words_on(self.window))
        QTest.keyClick(field, Qt.Key_Return)
        QTest.qWait(1)
        self.assertEqual(self.notes_of(), ["定弦低半音", ""])
        self.assertNotIn(t("window.typed.closing"), self.words_on(self.window))
        self.type_words(field, "，慢")
        with patch.object(self.core._store, "save", side_effect=OSError("disk full")):
            self.assertFalse(self.window.close())
            self.assertTrue(self.window.close())

    def test_without_a_change_the_field_shows_what_the_other_computer_wrote(self):
        """打到一半時別處改了這一欄，按 Esc 或刪回原本的再離開：換上現在的"""
        field = self.field("備註")
        for name, leave in (
            ("Esc", lambda: QTest.keyClick(field, Qt.Key_Escape)),
            ("刪回原本的", lambda: (field.selectAll(), QTest.keyClick(field, Qt.Key_Delete), QTest.keyClick(field, Qt.Key_Tab))),
        ):
            with self.subTest(name=name):
                self.write("備註", "")
                field.setFocus()
                self.type_words(field, "定弦")
                self.elsewhere("春天", notes=f"別台寫的{name}")
                turns = self.core.turns
                leave()
                QTest.qWait(1)
                self.assertEqual((field.text(), self.core.turns), (f"別台寫的{name}", turns))

    def test_a_long_one_shows_its_beginning_and_all_of_it_when_pointed_at(self):
        words = "定弦低半音，" * 30
        self.write("備註", words)
        field = self.field("備註")
        self.assertEqual(field.toolTip(), words)
        self.assertEqual(self.field("曲名").toolTip(), "")
        QTest.keyClick(field, Qt.Key_Tab)
        QTest.qWait(1)
        self.assertEqual(field.cursorPosition(), 0)

    def test_a_change_from_elsewhere_leaves_the_field_being_typed(self):
        field = self.field("備註")
        field.setFocus()
        self.type_words(field, "定弦")
        self.elsewhere("春天", notes="別台寫的", genre="國樂合奏")
        self.assertTrue(field.hasFocus())
        self.assertEqual((field.text(), self.field("曲種").text()), ("定弦", "國樂合奏"))
        self.type_words(field, "低半音")
        QTest.keyClick(field, Qt.Key_Return)
        self.assertEqual(self.core.view.info(self.spring).values[InfoField.NOTES], "定弦低半音")

    def test_a_piece_deleted_elsewhere_while_typing(self):
        field = self.field("備註")
        field.setFocus()
        self.type_words(field, "定弦低半音")
        self.core.remove_piece(self.spring)
        QTest.qWait(1)
        self.assertEqual(self.core.view.info(self.wind).values[InfoField.NOTES], "")
        self.assertFalse([each for each in self.window.findChildren(Field) if each.accessibleName() == "備註" and each.isVisible()])

    def test_a_genre_menu_opened_on_another_piece_changes_nothing(self):
        field = self.field("曲種")
        field.setFocus()
        QTest.keyClick(field, Qt.Key_Down)
        self.window._catalog.open_piece(self.wind)
        self.pick_from_menu("絲竹")
        self.assertEqual([self.core.view.info(piece).values[InfoField.GENRE] for piece in (self.spring, self.wind)], ["", ""])

    def test_delete_does_nothing_when_the_piece_changed_between_press_and_release(self):
        self.pick_piece("望春風")
        button = self.button(self.window, "刪除這首")
        QTest.mousePress(button, Qt.LeftButton)
        self.window._catalog.open_piece(self.spring)
        QTest.qWait(1)
        QTest.mouseRelease(button, Qt.LeftButton)
        QTest.qWait(1)
        self.assertIsNone(QApplication.activePopupWidget())
        self.assertEqual(len(self.core.view.pieces), 2)

    def test_closing_the_window_keeps_what_was_typed(self):
        field = self.field("備註")
        field.setFocus()
        self.type_words(field, "定弦低半音")
        self.window.close()
        self.assertEqual(self.open_core().view.info(self.spring).values[InfoField.NOTES], "定弦低半音")


class TestDelete(InfoWindowTestCase):
    """「刪除這首」在最下面"""

    def test_a_piece_with_one_part_is_deleted_at_once(self):
        self.pick_piece("望春風")
        self.click(self.window, "曲目資訊")
        self.click(self.window, "刪除這首")
        self.assertIn("刪除了「望春風」", self.words_on(self.window))
        self.assertEqual([piece.title for piece in self.core.view.pieces], ["春天"])
        self.window.undo()
        self.assertEqual(len(self.core.view.pieces), 2)

    def test_with_movements_it_says_which(self):
        self.click(self.window, "曲目資訊")
        self.click(self.window, "刪除這首")
        self.pick_from_menu("只刪除 Ⅰ 杜鵑花開")
        self.assertEqual([each.number for each in self.core.view.pieces[0].movements], ["Ⅳ"])
        self.assertEqual(self.field("第幾樂章").text(), "Ⅳ")


class TestSavingFields(InfoWindowTestCase):
    """改了就存的每一個欄位都一樣（tests/saving_fields.py）"""

    def test_every_field_of_the_info_page(self):
        self.click(self.window, "曲目資訊")
        texts = {InfoField.NUMBER: "Ⅱ", InfoField.DURATION: "12.5", InfoField.YEAR: "1985"}
        for name in InfoField:
            place = piece, movement, edition = self.window._catalog._info.place

            def show(place=place):
                """回到這一首的曲目資訊"""
                self.window._catalog.open_piece(*place)
                self.window._catalog.open_info()
            self.check_saving_field(
                self.window, t(f"info.field.{name.value}"), texts.get(name, "新打的字"),
                lambda name=name: self.core.view.info(piece, movement, edition).values[name], Spot(Area.INFO, *place[:2]), show,
            )

    def test_the_file_format(self):
        self.window.go(Place.SETTINGS)
        self.check_saving_field(
            self.window, "檔名", "{序號} {聲部}", lambda: self.core.view.file_format, Spot(Area.SETTINGS),
            lambda: self.window.go(Place.SETTINGS),
        )


class TestWhichIsShared(InfoWindowTestCase):
    """看得出哪些是整套共用的、哪些是這個樂章、哪些是這個版本"""

    def test_each_block_says_what_it_changes(self):
        self.click(self.window, "曲目資訊")
        self.assertTrue({"整套共用", "這個樂章", "版本"} <= set(self.words_on(self.window)))
        self.pick_piece("望春風")
        self.assertTrue({"曲目", "樂章", "版本"} <= set(self.words_on(self.window)))
        self.assertEqual(self.field("版本名稱").placeholderText(), "只有一個就空著")
        self.core._change(lambda edits: add_places(edits, self.core.view.pieces[1].id))
        QTest.qWait(1)
        self.assertTrue({"整套共用", "這個樂章", "這個版本"} <= set(self.words_on(self.window)))
        self.assertEqual(self.field("版本名稱").placeholderText(), "空著就用出版社")


class TestPlaces(InfoWindowTestCase):
    """曲名下面的選單"""

    def menu(self, name: str) -> Choice:
        """那個選單"""
        return next(choice for choice in self.window.findChildren(Choice) if choice.accessibleName() == name)

    def test_only_what_can_be_changed_has_a_menu(self):
        self.assertTrue(self.menu("樂章").isVisible())
        self.assertFalse(self.menu("版本").isVisible())
        self.pick_piece("望春風")
        self.assertFalse(self.menu("樂章").isVisible())

    def test_each_movement_says_what_is_missing(self):
        menu = self.menu("樂章")
        self.assertEqual([menu.itemText(index) for index in range(menu.count())], ["Ⅰ 杜鵑花開", "Ⅳ 水鄉綠野　缺 1"])
        self.assertEqual(self.words_on(self.window).count("春天"), 1)

    def test_an_edition_without_a_whole_sheet_opens_at_a_movement_and_says_nothing(self):
        """整首有自己的樂器表，另一個版本只有樂章的：換過去就在第一個樂章，不是不見了"""
        wind = self.core.view.pieces[1].id
        self.core._change(lambda edits: add_places(edits, wind))
        self.pick_piece("望春風")
        first, second = self.core.view.piece(wind).all_editions
        self.menu("版本").chosen.emit(second.id)
        QTest.qWait(1)
        self.assertEqual(self.window._catalog._edition, second.id)
        self.assertNotIn(t("thrown.gone"), self.words_on(self.window))
        self.menu("版本").chosen.emit(first.id)
        QTest.qWait(1)
        self.assertEqual(self.window._catalog._edition, first.id)
        self.assertNotIn(t("thrown.gone"), self.words_on(self.window))

    def test_choosing_a_movement_and_an_edition(self):
        self.core._change(lambda edits: add_places(edits, self.core.view.pieces[1].id))
        self.pick_piece("望春風")
        editions = self.menu("版本")
        self.assertEqual(editions.itemText(1), "手抄譜　缺 2")
        editions.setFocus()
        QTest.keyClick(editions, Qt.Key_Down)
        QTest.qWait(1)
        self.assertIn("梆笛", str(self.rows_of(self.window, "樂器表")))
        adder = self.field("新增聲部")
        self.type_words(adder, "二胡")
        QTest.keyClick(adder, Qt.Key_Return)
        piece = self.core.view.pieces[1]
        first, second = self.core.view.piece(piece.id).all_editions
        movement = self.core.view.piece(piece.id, "", second.id).movement.id
        self.assertEqual([voice.name for voice in self.core.view.piece(piece.id, movement, second.id).voices], ["梆笛", "二胡"])
        self.assertEqual([voice.name for voice in self.core.view.piece(piece.id, movement, first.id).voices], ["梆笛"])
        self.window.undo()
        self.assertEqual(self.menu("版本").value(), second.id)

    def test_a_score_is_shown_in_its_own_edition_even_from_the_info_page(self):
        self.core._change(lambda edits: add_places(edits, self.core.view.pieces[1].id))
        piece = self.core.view.pieces[1]
        second = self.core.view.piece(piece.id).all_editions[1].id
        voice = self.core.view.piece(piece.id, piece.movements[1].id, second).voices[0]
        self.click(self.window, "曲目資訊")
        self.window._catalog.open_score(ScorePlace(piece.id, piece.movements[1].id, voice.part_id, piece.title, voice.name))
        QTest.qWait(1)
        self.assertEqual((self.menu("樂章").value(), self.menu("版本").value()), (piece.movements[1].id, second))
        self.assertTrue(self.menu("版本").isVisible())

    def test_what_changes_while_the_list_is_open_waits(self):
        menu = self.menu("樂章")
        menu.showPopup()
        QTest.qWait(1)
        piece = self.core.view.pieces[0]
        self.core.remove_movement(piece.movements[0].id)
        QTest.qWait(1)
        self.assertEqual(menu.count(), 2)
        menu.hidePopup()
        QTest.qWait(10)
        self.assertFalse(menu.isVisible())

    def test_choosing_one_that_is_gone_is_told(self):
        menu, piece = self.menu("樂章"), self.core.view.pieces[0]
        self.core._change(lambda edits: edits.add(
            SHEET_MOVEMENTS, {"piece_id": piece.id, "movement_number": "Ⅴ", "name": "尾聲", "sort_order": "9"},
        ))
        QTest.qWait(1)
        menu.showPopup()
        QTest.qWait(1)
        self.core.remove_movement(piece.movements[1].id)
        QTest.qWait(1)
        box = menu.view().visualRect(menu.model().index(1, 0))
        QTest.mouseMove(menu.view().viewport(), box.center())
        QTest.mouseClick(menu.view().viewport(), Qt.LeftButton, pos=box.center())
        QTest.qWait(300)
        self.assertIn("已經不在這裡了", self.words_on(self.window))
        self.assertEqual([menu.itemText(index) for index in range(menu.count())][0], "Ⅰ 杜鵑花開")


class TestFileFormat(InfoWindowTestCase):
    """設定的檔名格式"""

    def setUp(self):
        super().setUp()
        self.window.go(Place.SETTINGS)
        self.activate(self.window)

    def test_the_example_follows_and_leaving_saves(self):
        self.assertIn("例：01-杜鵑花開-梆笛.pdf", self.words_on(self.window))
        field = self.field("檔名")
        field.setFocus()
        field.selectAll()
        self.type_words(field, "{序號}-")
        QTest.mouseClick(self.button(self.window, "聲部"), Qt.LeftButton)
        self.assertEqual((field.text(), field.hasFocus()), ("{序號}-{聲部}", True))
        self.assertIn("例：01-梆笛.pdf", self.words_on(self.window))
        self.assertEqual(self.core.view.file_format, "{序號}-{曲名}-{聲部}")
        self.window.go(Place.CATALOG)
        QTest.qWait(1)
        self.assertEqual(self.core.view.file_format, "{序號}-{聲部}")
        self.window.undo()
        self.assertEqual(field.text(), "{序號}-{曲名}-{聲部}")
        self.assertTrue(field.isVisible())

    def test_undo_belongs_to_the_library_once_it_is_saved(self):
        """跟曲目資訊的欄位一樣：打到一半是欄位自己的，存好了 Ctrl+Z 改回上一個"""
        self.write("檔名", "{序號} {聲部}")
        field = self.field("檔名")
        self.assertTrue(field.hasFocus())
        QTest.keySequence(field, QKeySequence(QKeySequence.Undo))
        QTest.qWait(1)
        self.assertEqual((self.core.view.file_format, field.text()), ("{序號}-{曲名}-{聲部}", "{序號}-{曲名}-{聲部}"))
        self.type_words(field, "x")
        QTest.keyClick(field, Qt.Key_Escape)
        self.assertEqual(field.text(), "{序號}-{曲名}-{聲部}")

    def test_the_cursor_stays_where_the_part_goes(self):
        field = self.field("檔名")
        field.setFocus()
        field.setCursorPosition(4)
        QTest.mouseClick(self.button(self.window, "樂章"), Qt.LeftButton)
        self.assertEqual(field.text(), "{序號}{樂章}-{曲名}-{聲部}")

    def test_looking_at_another_program_leaves_what_is_being_typed(self):
        field = self.field("檔名")
        field.setFocus()
        self.type_words(field, "譜")
        with patch.object(QApplication, "focusWidget", return_value=None):
            self.window._naming.refresh()
        self.assertEqual(field.text(), "譜{序號}-{曲名}-{聲部}")

    def test_what_cannot_be_stored_keeps_the_settings_open(self):
        field = self.field("檔名")
        field.setFocus()
        field.selectAll()
        self.type_words(field, "{聲部}")
        with patch.object(self.core._store, "save", side_effect=OSError("disk full")):
            self.click(self.window, "譜庫")
            self.assertTrue(field.isVisible())
            self.assertFalse(self.window.close())
        self.click(self.window, "譜庫")
        self.assertEqual((self.core.view.file_format, field.isVisible()), ("{聲部}", False))

    def test_one_that_cannot_be_used_goes_back(self):
        self.write("檔名", "{曲名}")
        self.assertIn("檔名要有序號或聲部，才不會同名", self.words_on(self.window))
        self.assertEqual(self.field("檔名").text(), "{序號}-{曲名}-{聲部}")

    def test_in_english_the_parts_are_in_english(self):
        set_locale(LOCALE_EN)
        self.addCleanup(set_locale, LOCALE_ZH_TW)
        window = self.open_window()
        window.go(Place.SETTINGS)
        field = next(field for field in window.findChildren(Field) if field.accessibleName() == "File names")
        self.assertEqual(field.text(), "{Number}-{Title}-{Voice}")

    def test_a_change_from_elsewhere_leaves_what_is_being_typed(self):
        field = self.field("檔名")
        field.setFocus()
        field.selectAll()
        self.type_words(field, "{聲部}")
        self.core.set_file_format("{序號}")
        QTest.qWait(1)
        self.assertEqual(field.text(), "{聲部}")
        QTest.keyClick(field, Qt.Key_Return)
        self.assertEqual(self.core.view.file_format, "{聲部}")


class TestLayout(InfoWindowTestCase):
    """對齊、放得下、鍵盤走得到"""

    def test_every_width_in_both_languages(self):
        for locale, piece in ((LOCALE_ZH_TW, "春天"), (LOCALE_EN, "春天")):
            set_locale(locale)
            for opens_info in (False, True):
                with self.subTest(locale=locale, opens_info=opens_info):
                    window = self.open_window()
                    core = self.catalogs.core
                    if len(core.view.piece(core.view.pieces[1].id).all_editions) < 2:
                        core._change(lambda edits: add_places(edits, core.view.pieces[1].id))
                    window._catalog.open_piece(core.view.pieces[1].id)
                    if opens_info:
                        window._catalog.open_info()
                    QTest.qWait(1)
                    self.assertEqual(layout_problems(window.centralWidget()), [])
                    self.assertEqual(out_of_keyboard_reach(window), [])
        set_locale(LOCALE_ZH_TW)


if __name__ == "__main__":
    unittest.main()
