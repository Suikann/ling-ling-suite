# -*- coding: utf-8 -*-
"""
新的主視窗：曲目清單怎麼找、怎麼排、怎麼收起來（offscreen）

譜庫的內容直接放好（tests/stocked_catalog.py），樂章現在還匯不進來；用滑鼠與鍵盤操作，看畫面上的字。
"""
import os
import sys
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from PySide6.QtCore import QPointF, QPoint, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel, QLineEdit, QWidget

from core.catalog_import import PieceImport, VoiceImport
from core.locale import get_locale, t
from core.piece_search import PieceOrder
from tests.app_window_case import AppWindowTestCase
from tests.catalog_core_case import score_folder
from tests.page_layout import layout_problems, out_of_keyboard_reach
from tests.stocked_catalog import Stocked, StockedMovement, stock
from ui.app import look
from ui.app.parts import Choice
from ui.app.rows import DrawnList
from ui.app.window import Place

SEASONS = Stocked("四季", "彭修文", movements=(
    StockedMovement("1", "春之晨", ("梆笛", "二胡")), StockedMovement("2", "夏之夜——太平山下不夜城", ("新笛", "琵琶"), ("琵琶",)),
    StockedMovement("3", "秋之歌", ("高胡",)), StockedMovement("4", "冬之雪", ("揚琴",)),
))
PIECES = (
    Stocked("望春風", "鄧雨賢", ("梆笛", "揚琴"), ("揚琴",)), Stocked("幻想曲《秦・兵馬俑》", "彭修文", ("曲笛",)), SEASONS,
    Stocked("月兒高"), Stocked("四季", "盧亮輝", ("二胡",)),
)

MANY_VOICES = tuple(f"聲部{number}" for number in range(25))


class PieceListTestCase(AppWindowTestCase):
    """放好幾首曲目的主視窗"""

    PIECES = PIECES

    def setUp(self):
        super().setUp()
        stock(self.catalog, *self.PIECES)

    def search_field(self, window: QWidget) -> QLineEdit:
        """找曲目的欄位"""
        return next(each for each in window.findChildren(QLineEdit) if each.accessibleName() == "找曲目" and each.isVisible())

    def search(self, window: QWidget, words: str):
        """把找曲目的欄位換成這些字；空字串是清掉"""
        field = self.search_field(window)
        field.setFocus()
        field.selectAll()
        if words:
            self.type_words(field, words)
        else:
            QTest.keyClick(field, Qt.Key_Backspace)
        self.app.processEvents()

    def titles(self, window: QWidget) -> list:
        """清單上每一列的第一行"""
        return [row[0] for row in self.rows_of(window, "曲目")]

    def chosen(self, window: QWidget) -> list:
        """清單上亮著的那一列的第一行"""
        drawn = self.drawn_list(window, "曲目")
        return [drawn.texts_in(row)[0].words for row in range(drawn.count()) if drawn.state_of(row).chosen]


class TestSearch(PieceListTestCase):
    """打字找"""

    def test_punctuation_and_order_do_not_matter(self):
        window = self.open_window()
        self.search(window, "秦兵馬俑幻想曲")
        self.assertEqual(self.rows_of(window, "曲目"), [["幻想曲《秦・兵馬俑》", "彭修文"]])

    def test_pieces_of_the_same_name_are_all_listed_with_their_composers(self):
        window = self.open_window()
        self.search(window, "四季")
        self.assertEqual(self.rows_of(window, "曲目"), [["四季", "彭修文　4 個樂章", "缺 1"], ["四季", "盧亮輝"]])

    def test_a_movement_is_written_out_and_opens_that_movement(self):
        window = self.open_window()
        self.search(window, "太平山")
        self.assertEqual(self.rows_of(window, "曲目"), [["四季 Ⅱ 夏之夜——太平山下不夜城", "彭修文", "缺 1"]])
        self.search(window, "冬之雪")
        self.assertEqual(self.rows_of(window, "曲目"), [["四季 Ⅳ 冬之雪", "彭修文"]], "缺的是夏之夜，不是這一個")
        self.search(window, "太平山")
        self.click_words(window, "曲目", "四季 Ⅱ 夏之夜——太平山下不夜城")
        self.assertIn("Ⅱ 夏之夜——太平山下不夜城", self.words_on(window))
        self.assertEqual(self.rows_of(window, "樂器表"), [
            ["總", "總譜"], ["吹管　1"], ["1", "新笛"], ["彈撥　1"], ["2", "琵琶", "缺"],
        ])
        self.search(window, "冬之雪")
        self.assertEqual(self.chosen(window), [], "開著的是夏之夜，不是這一個")
        self.click_words(window, "曲目", "四季 Ⅳ 冬之雪")
        self.assertEqual(self.rows_of(window, "樂器表"), [["總", "總譜"], ["彈撥　1"], ["1", "揚琴"]])

    def test_the_movement_stays_open_when_the_search_is_cleared(self):
        window = self.open_window()
        self.search(window, "太平山")
        self.click_words(window, "曲目", "四季 Ⅱ 夏之夜——太平山下不夜城")
        self.search(window, "")
        self.assertEqual(self.chosen(window), ["四季"])
        self.click_words(window, "曲目", "彭修文　4 個樂章")
        self.assertIn("Ⅱ 夏之夜——太平山下不夜城", self.words_on(window))
        self.click_words(window, "曲目", "月兒高")
        self.click_words(window, "曲目", "彭修文　4 個樂章")
        self.assertIn("Ⅰ 春之晨", self.words_on(window))

    def test_the_movement_that_is_open_is_lit_even_when_nobody_picked_it(self):
        """點一首分樂章的，打開的是第一個有樂器表的樂章；找到那個樂章時亮著的就是它"""
        window = self.open_window()
        self.click_words(window, "曲目", "彭修文　4 個樂章")
        self.assertIn("Ⅰ 春之晨", self.words_on(window))
        self.search(window, "之")
        self.assertEqual(self.chosen(window), ["四季 Ⅰ 春之晨"])

    def test_it_says_so_when_there_is_no_such_piece(self):
        window = self.open_window()
        self.search(window, "將軍令")
        self.assertEqual(self.rows_of(window, "曲目"), [])
        self.assertIn("沒有這首", self.words_on(window))
        self.search(window, "")
        self.assertEqual(len(self.titles(window)), 5)
        self.assertNotIn("沒有這首", self.words_on(window))

    def test_enter_opens_the_first_one_found(self):
        window = self.open_window()
        self.activate(window)
        self.search(window, "望春")
        QTest.keyClick(self.search_field(window), Qt.Key_Return)
        self.assertEqual(self.chosen(window), ["望春風"])
        self.assertIn("鄧雨賢　2 個聲部　缺 1", self.words_on(window))

    def test_down_goes_from_the_search_to_the_list(self):
        window = self.open_window()
        self.activate(window)
        self.search(window, "四季")
        QTest.keyClick(self.search_field(window), Qt.Key_Down)
        pieces = self.drawn_list(window, "曲目")
        self.assertIs(QApplication.focusWidget(), pieces)
        self.assertEqual(pieces.outlined_row(), 0, "看得出走到哪裡")
        QTest.keyClick(pieces, Qt.Key_Down)
        self.assertEqual(pieces.outlined_row(), 1)
        QTest.keyClick(pieces, Qt.Key_Return)
        self.assertIn("盧亮輝　1 個聲部", self.words_on(window))

    def test_punctuation_alone_finds_everything(self):
        window = self.open_window()
        self.search(window, "《")
        self.assertEqual(len(self.titles(window)), 5)


class TestLettingGo(PieceListTestCase):
    """按下到放開之間清單重寫了（別台電腦加了一首、匯入完了）：放開時還是按的那一首才打開"""

    def test_another_piece_that_came_up_to_it_is_not_opened(self):
        window = self.open_window()
        pieces = self.drawn_list(window, "曲目")
        self.assertEqual(self.titles(window)[:2], ["幻想曲《秦・兵馬俑》", "月兒高"])
        self.hold(pieces, self.place_in(pieces, "月兒高"), lambda: self.do_something("一枝花"))
        self.assertEqual(self.titles(window)[1], "幻想曲《秦・兵馬俑》")
        self.assertEqual(self.chosen(window), ["幻想曲《秦・兵馬俑》"])

    def test_the_second_of_two_clicks_does_not_open_what_came_up_in_between(self):
        window = self.open_window()
        pieces = self.drawn_list(window, "曲目")
        place = self.place_in(pieces, "月兒高")
        QTest.mouseClick(pieces.viewport(), Qt.LeftButton, pos=place)
        self.do_something("一枝花")
        self.click_again(pieces, place)
        self.assertEqual(self.chosen(window), ["月兒高"])

    def test_the_same_piece_is_opened(self):
        window = self.open_window()
        pieces = self.drawn_list(window, "曲目")
        self.hold(pieces, self.place_in(pieces, "月兒高"), lambda: self.do_something("鷓鴣飛"))
        self.assertEqual(self.chosen(window), ["月兒高"])


class TestSecondLine(PieceListTestCase):
    """第二行放不放得下"""

    PIECES = (SEASONS, Stocked("四季", "名字很長的作曲家與另一位編曲者", movements=SEASONS.movements))

    def test_how_many_movements_is_written_whole_or_left_out(self):
        window = self.open_window()
        window.go(Place.SETTINGS)
        self.choose(window, "介面語言", "en")
        window.go(Place.CATALOG)
        window.resize(900, 700)
        self.app.processEvents()
        pieces = self.drawn_list(window, "Pieces")
        self.assertEqual(self.rows_of(window, "Pieces"), [
            ["四季", "名字很長的作曲家與另一位編曲者", "Missing 1"], ["四季", "彭修文\u20034 movements", "Missing 1"],
        ])
        about = pieces.texts_in(1)[-1]
        self.assertFalse(about.is_cut(pieces.font()), about.words)


class TestOrder(PieceListTestCase):
    """怎麼排、只看缺譜的"""

    def order(self, window: QWidget, order: PieceOrder):
        """換一種排法"""
        self.choose(window, "排序", order)

    def test_the_list_can_be_ordered_three_ways(self):
        window = self.open_window()
        self.assertEqual(self.rows_of(window, "曲目"), [
            ["幻想曲《秦・兵馬俑》", "彭修文"], ["月兒高", "作曲家未填"], ["四季", "彭修文　4 個樂章", "缺 1"], ["四季", "盧亮輝"],
            ["望春風", "鄧雨賢", "缺 1"],
        ])
        self.order(window, PieceOrder.COMPOSER)
        self.assertEqual([row[1] for row in self.rows_of(window, "曲目")], [
            "彭修文", "彭修文　4 個樂章", "鄧雨賢", "盧亮輝", "作曲家未填",
        ])
        self.order(window, PieceOrder.ADDED)
        self.assertEqual(self.titles(window), ["四季", "月兒高", "四季", "幻想曲《秦・兵馬俑》", "望春風"])

    def test_every_choice_can_be_read_in_the_menu(self):
        """打開的選單寫得下最長的那一項，左緣跟欄位同一條線"""
        window = self.open_window()
        order = next(each for each in window.findChildren(Choice) if each.accessibleName() == "排序")
        order.showPopup()
        self.app.processEvents()
        menu = order.view()
        for row in range(order.count()):
            place = menu.visualRect(order.model().index(row, 0))
            words = menu.fontMetrics().horizontalAdvance(order.itemText(row)) + 2 * (look.INSET - 4)
            self.assertLessEqual(words, place.width(), order.itemText(row))
        self.assertEqual(menu.window().x(), self.search_field(window).mapToGlobal(QPoint(0, 0)).x())
        order.hidePopup()

    def test_only_the_pieces_with_scores_missing(self):
        window = self.open_window()
        self.click(window, "缺譜的")
        self.assertEqual(self.rows_of(window, "曲目"), [["四季", "彭修文　4 個樂章", "缺 1"], ["望春風", "鄧雨賢", "缺 1"]])
        self.search(window, "盧亮輝")
        self.assertIn("缺譜的裡沒有這首", self.words_on(window))
        self.click(window, "缺譜的")
        self.assertEqual(self.rows_of(window, "曲目"), [["四季", "盧亮輝"]])
        self.click(window, "缺譜的")
        self.search(window, "冬之雪")
        self.assertEqual(self.rows_of(window, "曲目"), [], "這個樂章不缺")
        self.search(window, "")
        self.click(window, "缺譜的")
        self.assertEqual(len(self.titles(window)), 5)

    def test_it_says_so_when_nothing_is_missing(self):
        stock(self.catalog, Stocked("望春風", "鄧雨賢", ("梆笛",)))
        window = self.open_window()
        self.click(window, "缺譜的")
        self.assertEqual(self.rows_of(window, "曲目"), [])
        self.assertIn("沒有缺譜的", self.words_on(window))

    def test_the_switch_and_the_order_work_with_the_keyboard(self):
        window = self.open_window()
        self.activate(window)
        switch = self.button(window, "缺譜的")
        for key, on in ((Qt.Key_Return, True), (Qt.Key_Space, False)):
            QTest.keyClick(switch, key)
            self.assertEqual(switch.isChecked(), on)

    def test_the_first_piece_in_the_list_is_open(self):
        window = self.open_window()
        self.assertEqual(self.chosen(window), ["幻想曲《秦・兵馬俑》"])
        self.assertIn("彭修文　1 個聲部", self.words_on(window))


class TestWaiting(PieceListTestCase):
    """還沒匯入的也在清單上"""

    def import_folder(self, window: QWidget, title: str):
        """從選單匯入一個資料夾，停在匯入頁"""
        self.picker.chosen_folder = score_folder(self.outside, title, f"{title}-梆笛.pdf")
        self.click(window, "匯入")
        self.pick_from_menu("選資料夾…")
        self.wait_for(lambda: title in self.titles(window) and "作曲" in self.words_on(window), "匯入頁")

    def accept(self, window: QWidget, title: str):
        """按「匯入譜庫」，等它放好"""
        self.click(window, "匯入譜庫")
        self.wait_for(lambda: f"匯入了「{title}」" in self.words_on(window), "匯入完")

    def test_what_was_just_put_in_can_be_seen(self):
        """正在找別首時放進來的、匯入好的：對不上就清掉打的字"""
        window = self.open_window()
        self.search(window, "四季")
        self.import_folder(window, "豐收鑼鼓")
        self.assertEqual((self.search_field(window).text(), self.chosen(window)), ("", ["豐收鑼鼓"]))
        self.search(window, "望春風")
        self.accept(window, "豐收鑼鼓")
        self.assertEqual((self.search_field(window).text(), self.chosen(window)), ("", ["豐收鑼鼓"]))

    def test_words_that_fit_what_was_just_put_in_stay(self):
        window = self.open_window()
        self.search(window, "鑼鼓")
        self.import_folder(window, "豐收鑼鼓")
        self.accept(window, "豐收鑼鼓")
        self.assertEqual((self.search_field(window).text(), self.titles(window)), ("鑼鼓", ["豐收鑼鼓"]))

    def test_a_complete_piece_just_imported_is_not_hidden_by_the_switch(self):
        window = self.open_window()
        self.click(window, "缺譜的")
        self.picker.chosen_folder = score_folder(self.outside, "將軍令", "將軍令-總譜.pdf", "將軍令-梆笛.pdf")
        self.click(window, "匯入")
        self.pick_from_menu("選資料夾…")
        self.wait_for(lambda: "作曲" in self.words_on(window), "匯入頁")
        self.assertTrue(self.button(window, "缺譜的").isChecked())
        self.search(window, "軍令")
        self.accept(window, "將軍令")
        self.assertEqual(self.chosen(window), ["將軍令"])
        self.assertFalse(self.button(window, "缺譜的").isChecked())
        self.assertEqual(self.search_field(window).text(), "軍令", "擋住它的不是打的字")

    def test_it_stays_on_top_whatever_the_order(self):
        window = self.open_window()
        self.import_folder(window, "豐收鑼鼓")
        for order in PieceOrder:
            self.choose(window, "排序", order)
            self.assertEqual(self.titles(window)[0], "豐收鑼鼓")
        self.click(window, "缺譜的")
        self.assertEqual(self.titles(window), ["豐收鑼鼓", "四季", "望春風"], "還沒進譜庫的不會因此不見")

    def test_searching_looks_at_it_too(self):
        window = self.open_window()
        self.import_folder(window, "豐收鑼鼓")
        self.search(window, "鑼鼓豐收")
        self.assertEqual(self.rows_of(window, "曲目"), [["豐收鑼鼓", "還沒匯入"]])
        self.assertEqual(self.chosen(window), ["豐收鑼鼓"])
        self.search(window, "望春風")
        self.assertEqual(self.titles(window), ["望春風"])
        self.search(window, "")
        self.assertEqual(self.chosen(window), ["豐收鑼鼓"])


class TestFolding(PieceListTestCase):
    """收起清單"""

    def resize(self, window: QWidget, width: int):
        """把視窗拉成這麼寬"""
        window.resize(width, 700)
        self.app.processEvents()

    def buttons(self, window: QWidget) -> list:
        """收起與打開清單的按鈕，現在看得到哪一顆"""
        self.app.processEvents()
        return [
            each.text() for each in window.findChildren(QAbstractButton)
            if each.text() in (t("window.list.fold"), t("library.list")) and each.isVisible()
        ]

    def is_listed(self, window: QWidget) -> bool:
        """清單看得到"""
        return any(
            each.accessibleName() == t("library.pieces") and each.isVisible() for each in window.findChildren(DrawnList)
        )

    def speak(self, window: QWidget, language: str):
        """在設定換介面語言，再回到譜庫"""
        window.go(Place.SETTINGS)
        self.choose(window, t("settings.language"), language)
        window.go(Place.CATALOG)

    def place_of(self, window: QWidget, words: str) -> QPoint:
        """按鈕在視窗的哪裡"""
        return self.button(window, words).mapTo(window, QPoint(0, 0))

    def test_it_is_there_all_the_time_in_a_wide_window(self):
        window = self.open_window()
        for width in (1400, 1260):
            self.resize(window, width)
            self.assertEqual(self.buttons(window), [])
        self.resize(window, 1259)
        self.assertEqual(self.buttons(window), ["收起清單"])
        self.assertTrue(self.is_listed(window), "拉窄不會自己收起來")

    def test_only_a_person_folds_and_opens_it(self):
        window = self.open_window()
        for folded in (True, False):
            self.resize(window, 1240)
            self.click(window, "收起清單" if folded else "曲目清單")
            for step in ("換到設定再回來", "拉窄", "拉寬再拉窄", "換語言"):
                with self.subTest(folded=folded, step=step):
                    if step == "換到設定再回來":
                        window.go(Place.SETTINGS)
                        window.go(Place.CATALOG)
                    elif step == "拉窄":
                        self.resize(window, 900)
                    elif step == "拉寬再拉窄":
                        self.resize(window, 1400)
                        self.assertEqual((self.is_listed(window), self.buttons(window)), (True, []))
                        self.resize(window, 1000)
                    elif step == "換語言":
                        self.speak(window, "en")
                        self.assertEqual(get_locale(), "en")
                    self.assertEqual(self.is_listed(window), not folded)
                    self.assertEqual(self.buttons(window), [t("library.list" if folded else "window.list.fold")])
            self.speak(window, "zh_TW")

    def test_picking_a_piece_leaves_it_open(self):
        window = self.open_window()
        self.resize(window, 900)
        self.click_words(window, "曲目", "望春風")
        self.assertTrue(self.is_listed(window))
        self.assertEqual(self.chosen(window), ["望春風"])
        self.assertEqual([row[1] for row in self.rows_of(window, "樂器表") if len(row) > 1], ["總譜", "梆笛", "揚琴"])

    def test_how_many_voices_is_left_out_first_when_it_is_narrow(self):
        """曲名下面那一行放不下時先不寫有幾個聲部；多寬放得下看字型，直接給它剛好的寬度"""
        window = self.open_window()
        self.click_words(window, "曲目", "望春風")
        whole, brief = "鄧雨賢　2 個聲部　缺 1", "鄧雨賢　缺 1"
        line = next(each for each in window.findChildren(QLabel) if each.text() in (whole, brief) and each.isVisible())
        needed = line.fontMetrics().horizontalAdvance(whole)
        for width, expected in ((needed, whole), (needed - 1, brief), (needed + 1, whole)):
            line.resize(width, line.height())
            self.assertEqual(line.text(), expected)

    def test_the_button_that_opens_it_is_in_the_same_place(self):
        window = self.open_window()
        self.activate(window)
        self.resize(window, 1240)
        place = self.place_of(window, "收起清單")
        self.click(window, "收起清單")
        self.assertEqual(self.place_of(window, "曲目清單"), place)
        self.assertIs(QApplication.focusWidget(), self.button(window, "曲目清單"))
        self.click(window, "曲目清單")
        self.assertEqual(self.place_of(window, "收起清單"), place)
        self.assertIs(QApplication.focusWidget(), self.button(window, "收起清單"))

    def test_opening_it_pushes_the_rest_aside(self):
        window = self.open_window()
        self.resize(window, 1240)
        sheet = self.drawn_list(window, "樂器表")
        opened = sheet.mapTo(window, QPoint(0, 0)).x()
        self.click(window, "收起清單")
        self.assertLess(sheet.mapTo(window, QPoint(0, 0)).x(), opened)

    def test_the_import_page_has_the_button_too(self):
        window = self.open_window()
        self.resize(window, 1000)
        place = self.place_of(window, "收起清單")
        self.picker.chosen_folder = score_folder(self.outside, "將軍令", "將軍令-梆笛.pdf")
        self.click(window, "匯入")
        self.pick_from_menu("選資料夾…")
        self.wait_for(lambda: "作曲" in self.words_on(window), "匯入頁")
        self.assertTrue(self.is_listed(window), "清單不會自己讓開")
        self.click(window, "收起清單")
        self.assertEqual(self.place_of(window, "曲目清單"), place)
        self.assertIn("作曲", self.words_on(window))
        self.click(window, "曲目清單")
        self.assertEqual(self.titles(window)[0], "將軍令")

    def test_it_is_still_folded_after_reopening(self):
        window = self.open_window()
        self.resize(window, 1000)
        self.click(window, "收起清單")
        window.close()
        window = self.open_window()
        self.resize(window, 1000)
        self.assertEqual(self.buttons(window), ["曲目清單"])

    def test_resizing_does_not_interrupt_typing(self):
        """搜尋換到另一排時，游標還在裡面"""
        window = self.open_window()
        self.activate(window)
        self.resize(window, 1400)
        self.search(window, "四")
        for width in (1000, 1400):
            self.resize(window, width)
            self.type_words(QApplication.focusWidget(), "季")
        self.assertEqual(self.search_field(window).text(), "四季季")


class TestManyPieces(PieceListTestCase):
    """一百首、每首二十五個聲部"""

    PIECES = (
        *(Stocked(f"{name}之{number}", composer, MANY_VOICES) for number in range(25) for name, composer in (
            ("春江花月夜", "古曲"), ("將軍令", "古曲"), ("流水操", "彭修文"),
        )),
        *(Stocked(f"四季之{number}", "彭修文", movements=(
            StockedMovement("1", "春之晨", MANY_VOICES), StockedMovement("2", "夏之夜——太平山下不夜城", MANY_VOICES),
        )) for number in range(25)),
    )

    def quickest(self, window: QWidget, do, times: int = 3) -> float:
        """做一件事到畫面重畫好，最快幾秒；別的程式同時在跑，只看最快的一次"""
        spent, pieces = [], self.drawn_list(window, "曲目")
        for _time in range(times):
            started = time.thread_time()
            do()
            pieces.viewport().repaint()
            self.app.processEvents()
            spent.append(time.thread_time() - started)
        return min(spent)

    def test_the_list_follows_every_letter_within_a_tenth_of_a_second(self):
        window = self.open_window()
        self.assertEqual(len(self.titles(window)), 100)
        for words in ("太", "太平", "太平山", "太平", "太", "", "春", "春江", "夜江", "沒有"):
            with self.subTest(words=words):
                self.assertLess(self.quickest(window, lambda: self.search(window, words)), 0.1)

    def test_scrolling_does_not_stutter(self):
        window = self.open_window()
        pieces = self.drawn_list(window, "曲目")
        def scroll():
            """滾輪往下一格"""
            middle = QPointF(pieces.viewport().rect().center())
            self.app.sendEvent(pieces.viewport(), QWheelEvent(
                middle, pieces.viewport().mapToGlobal(middle), QPoint(), QPoint(0, -120), Qt.NoButton, Qt.NoModifier,
                Qt.NoScrollPhase, False,
            ))
        self.assertLess(self.quickest(window, scroll, times=20), 0.1)
        self.assertGreater(pieces.verticalScrollBar().value(), 0)

    def test_clearing_the_search_goes_back_to_the_open_piece(self):
        window = self.open_window()
        pieces = self.drawn_list(window, "曲目")
        self.search(window, "將軍令之24")
        self.click_words(window, "曲目", "將軍令之24")
        self.search(window, "春江")
        self.search(window, "")
        self.assertEqual(self.chosen(window), ["將軍令之24"])
        row = self.titles(window).index("將軍令之24")
        self.assertTrue(pieces.viewport().rect().contains(pieces.visualItemRect(pieces.item(row))))

    def test_the_likeliest_is_in_sight_after_scrolling_down(self):
        window = self.open_window()
        pieces = self.drawn_list(window, "曲目")
        self.search(window, "春")
        pieces.scrollToBottom()
        self.search(window, "春江")
        self.assertEqual(pieces.verticalScrollBar().value(), 0)

    def test_the_list_does_not_jump_when_the_catalog_changes(self):
        window = self.open_window()
        pieces = self.drawn_list(window, "曲目")
        pieces.verticalScrollBar().setValue(700)
        self.catalogs.core.import_piece(PieceImport("霓裳曲", "古曲", "", (VoiceImport("琵琶", ""),)))
        self.app.processEvents()
        self.assertIn("霓裳曲", self.titles(window))
        self.assertEqual(pieces.verticalScrollBar().value(), 700)


class TestLayout(PieceListTestCase):
    """各種寬度下對齊、不截字、不重疊；鍵盤碰得到每一個能按的"""

    def each_page(self):
        """每種語言：收著的譜庫頁、收著的匯入頁、靠樂章找到、找不到"""
        window = self.open_window()
        folder = score_folder(self.outside, "神遊浯州醉金城", "神遊浯州醉金城-梆笛.pdf")
        for language in ("zh_TW", "en"):
            window.go(Place.SETTINGS)
            self.choose(window, "介面語言" if get_locale() == "zh_TW" else "Language", language)
            window.go(Place.CATALOG)
            field = next(each for each in window.findChildren(QLineEdit) if each.accessibleName() == t("library.find"))
            for words in ("太平山", "霓裳", ""):
                field.clear()
                self.type_words(field, words)
                field.textEdited.emit(words)
                yield window, language, f"找「{words}」"
            self.turn(window, "window.list.fold")
            yield window, language, "收著"
            self.turn(window, "library.list")
            self.picker.chosen_folder = folder
            self.click(window, t("import.title"))
            self.pick_from_menu(t("import.folder"))
            self.wait_for(lambda: t("import.field.composer") in self.words_on(window), "匯入頁")
            self.turn(window, "window.list.fold")
            yield window, language, "收著的匯入頁"
            self.click(window, t("import.cancel"))
            self.turn(window, "library.list")

    def turn(self, window: QWidget, button: str):
        """在窄視窗按收起或打開清單的按鈕（字串的鍵）"""
        window.resize(1000, 700)
        self.app.processEvents()
        self.click(window, t(button))

    def test_every_page_is_tidy_at_every_width(self):
        for window, language, page in self.each_page():
            with self.subTest(language=language, page=page):
                self.assertEqual(layout_problems(window.centralWidget()), [])

    def test_the_keyboard_reaches_everything_that_can_be_pressed(self):
        for window, language, page in self.each_page():
            for width in (1000, 1400):
                window.resize(width, 700)
                with self.subTest(language=language, page=page, width=width):
                    self.assertEqual(out_of_keyboard_reach(window), [])


if __name__ == "__main__":
    unittest.main()
