# -*- coding: utf-8 -*-
"""
版面量測本身的測試：故意排壞的頁，每一種問題都量得出來；排好的不誤報
"""
import os
import sys
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from PySide6.QtCore import QRectF, Qt
from PySide6.QtWidgets import (
    QAbstractScrollArea, QApplication, QLayout, QLineEdit, QMainWindow, QSplitter, QStackedWidget, QVBoxLayout, QWidget,
)

from tests.page_layout import layout_problems, out_of_keyboard_reach
from ui.app import look
from ui.app.parts import Card, Choice, PushButton, ShortText, Switch, Text, band, column, panel, row
from ui.app.rows import Drawn, DrawnList, Line, RowPainter


def nothing():
    """按了沒事"""


class _Texts(RowPainter):
    """照給的寬度，由左到右寫幾段字：（字，從哪裡，多寬，截不截短）"""

    def height(self, _texts) -> int:
        """固定一樣高"""
        return 40

    def texts(self, texts, box, _state) -> list:
        """每一段字"""
        return [Drawn(words, QRectF(box.left() + left, box.top(), width, box.height()), short=short) for words, left, width, short in texts]


class TestLayoutProblems(unittest.TestCase):
    """排壞的地方量得出來"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def show(self, *lines) -> QWidget:
        """把幾列由上到下排成一頁，放進視窗打開

        Args:
            lines: 元件或一列（layout）
        """
        page, stack = QWidget(), column(look.GAP, (look.PAD,) * 4)
        for line in lines:
            stack.addWidget(line) if isinstance(line, QWidget) else stack.addLayout(line)
        stack.addStretch(1)
        page.setLayout(stack)
        window = QMainWindow()
        window.setCentralWidget(page)
        look.dress(window, look.LIGHT)
        window.show()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        return page

    def assert_found(self, page: QWidget, words: str):
        """每一種寬度都量得出這個問題"""
        found = layout_problems(page, (900, 1400))
        for width in ("900", "1400"):
            self.assertTrue([one for one in found if one.startswith(width) and words in one], found)

    def drawn(self, *texts) -> DrawnList:
        """只有一列的清單

        Args:
            texts: 那一列的每一段字（見 _Texts）
        """
        drawn = DrawnList("曲目", _Texts)
        drawn.fill([Line(1, texts, "一列")])
        return drawn

    def test_what_is_drawn_in_a_list_is_measured_too(self):
        self.assertEqual(layout_problems(self.show(self.drawn(("望春風", 0, 200, False), ("缺 1", 210, 60, False)))), [])
        self.assert_found(self.show(self.drawn(("神遊浯州醉金城", 0, 30, False))), "放不下")
        self.assertEqual(layout_problems(self.show(self.drawn(("神遊浯州醉金城", 0, 30, True)))), [])
        self.assert_found(self.show(self.drawn(("望春風", 0, 200, False), ("缺 1", 10, 60, False))), "疊在一起")
        self.assert_found(self.show(self.drawn(("望春風", -20, 200, False))), "超出這一列")

    def test_buttons_drawn_in_a_list_are_as_wide_as_each_other(self):
        class _Buttons(_Texts):
            """每一列右邊一顆按鈕：（字，多寬）"""

            def texts(self, data, box, _state) -> list:
                """右緣對齊"""
                words, width = data
                return [Drawn(words, QRectF(box.right() - width, box.top(), width, box.height()), ground="button")]
        for widths, is_even in (((90, 90), True), ((90, 70), False)):
            drawn = DrawnList("刪掉的", _Buttons)
            drawn.fill([Line(number, ("拿回來", width), "一列") for number, width in enumerate(widths)])
            page = self.show(drawn)
            self.assertEqual(layout_problems(page), []) if is_even else self.assert_found(page, "的按鈕不一樣寬")

    def test_a_tidy_page_has_no_problems(self):
        card = Card("介面")
        card.add_line("介面語言", Choice("介面語言", ((1, "繁體中文"), (2, "English")), 1))
        card.add_line("外觀", Choice("外觀", ((1, "亮色"),), 1))
        self.assertEqual(layout_problems(self.show(Text("設定", "title"), card, row(PushButton("匯入", nothing), None))), [])

    def test_left_edges_that_do_not_line_up(self):
        shifted = row(PushButton("匯出", nothing), None)
        shifted.setContentsMargins(3, 0, 0, 0)
        self.assert_found(self.show(Text("望春風"), shifted), "左緣不齊")

    def test_right_edges_that_almost_line_up(self):
        almost = row(None, PushButton("收起譜", nothing))
        almost.setContentsMargins(0, 0, 10, 0)
        choice = Choice("版本", ((1, "原版"),), 1)
        self.assert_found(self.show(choice, almost), "右緣差 10")

    def test_fields_and_cards_of_different_widths(self):
        """同一欄的同一種欄位、卡片，右緣差多少都算"""
        for difference in (13, 40):
            with self.subTest(difference=difference):
                short, long = Choice("甲", ((1, "甲"),), 1), Choice("乙", ((1, "乙"),), 1)
                short.setFixedWidth(200)
                long.setFixedWidth(200 + difference)
                self.assert_found(self.show(short, long), "右緣不齊")
                narrow, wide = Card("帳號"), Card("介面")
                narrow.setFixedWidth(400)
                wide.setFixedWidth(400 + difference)
                self.assert_found(self.show(narrow, wide), "右緣不齊")

    def test_a_short_choice_above_a_long_field_is_fine(self):
        choice, field = Choice("聲部名稱", ((1, "中文"),), 1), QLineEdit("{序號}-{曲名}-{聲部}")
        choice.setFixedWidth(130)
        self.assertEqual(layout_problems(self.show(choice, field)), [])

    def test_waits_until_the_page_has_settled(self):
        """選單的項目變動後過 20 毫秒，Qt 先把它縮成自己的寬度，下一輪才由版面撐回來；不能剛好量到中間"""
        card = Card("介面")
        card.add_line("介面語言", Choice("介面語言", ((1, "神遊浯州醉金城神遊浯州醉金城"),), 1))
        card.add_line("外觀", Choice("外觀", ((1, "亮色"),), 1))
        page = self.show(card)
        self.app.processEvents()
        time.sleep(0.05)
        self.assertEqual(layout_problems(page, (900,)), [])

    def test_columns_in_a_splitter_are_measured_too(self):
        shifted = row(PushButton("匯出", nothing), None)
        shifted.setContentsMargins(3, 0, 0, 0)
        inside = column(look.GAP, (look.PAD,) * 4)
        inside.addWidget(Text("望春風"))
        inside.addLayout(shifted)
        inside.addStretch(1)
        splitter = QSplitter()
        splitter.addWidget(panel("base", inside))
        splitter.addWidget(QWidget())
        self.assert_found(self.show(splitter), "左緣不齊")

    def test_buttons_floating_on_something_drawn_are_measured_but_not_against_it(self):
        """看譜：自己畫滿一整塊，貼到邊，右下角浮著按鈕"""
        for width, problem in ((None, ""), (10, "的字被截掉")):
            with self.subTest(width=width):
                canvas, button = QAbstractScrollArea(), PushButton("100%", nothing)
                canvas.setMinimumHeight(200)
                if width:
                    button.setFixedWidth(width)
                inside = row(button)
                inside.setSizeConstraint(QLayout.SetFixedSize)
                floating = panel("base", inside)
                floating.setParent(canvas)
                floating.move(40, 40)
                page = self.show(Text("望春風"), canvas)
                if problem:
                    self.assert_found(page, problem)
                else:
                    self.assertEqual(layout_problems(page), [])

    def test_pages_on_top_of_each_other_are_measured_one_at_a_time(self):
        """疊著的幾頁只看現在那一頁"""
        shifted = row(PushButton("匯出", nothing), None)
        shifted.setContentsMargins(3, 0, 0, 0)
        tidy, ragged = column(), column(look.GAP)
        tidy.addWidget(PushButton("匯入", nothing), 0, Qt.AlignLeft)
        ragged.addWidget(Text("望春風"))
        ragged.addLayout(shifted)
        pages = QStackedWidget()
        for inside in (tidy, ragged):
            inside.addStretch(1)
            pages.addWidget(panel("base", inside))
        page = self.show(Text("曲目"), pages)
        self.assertEqual(layout_problems(page), [])
        pages.setCurrentIndex(1)
        self.assert_found(page, "左緣不齊")

    def test_centered_buttons_of_different_widths(self):
        first, second = PushButton("匯出", nothing), PushButton("匯入一整個資料夾", nothing)
        first.setFixedWidth(100)
        second.setFixedWidth(180)
        self.assert_found(self.show(row(None, first, None), row(None, second, None)), "左邊差 40、右邊差 40")

    def test_a_field_whose_words_do_not_fit(self):
        for write in (QLineEdit.setText, QLineEdit.setPlaceholderText):
            with self.subTest(write=write.__name__):
                field = QLineEdit()
                write(field, "新增聲部，按 Enter 加下一個")
                field.setFixedWidth(60)
                self.assert_found(self.show(field), "的字被截掉")

    def test_stacked_buttons_of_different_widths(self):
        self.assert_found(
            self.show(row(None, PushButton("登出", nothing)), row(None, PushButton("換一個譜庫", nothing))), "右邊差 0",
        )

    def test_words_that_do_not_fit(self):
        button, label, choice = PushButton("匯入一整個資料夾", nothing), Text("神遊浯州醉金城"), Choice("甲", ((1, "神遊浯州醉金城"),), 1)
        for widget in (button, label, choice):
            widget.setFixedWidth(30)
        page = self.show(button, label, choice)
        self.assert_found(page, "PushButton「匯入一整個資料夾」的字被截掉")
        self.assert_found(page, "Text「神遊浯州醉金城」的字被截掉")
        self.assert_found(page, "Choice「神遊浯州醉金城」的字被截掉")

    def test_words_that_only_just_fit_are_a_problem(self):
        """別的電腦的字型寬一點就截字；留了兩成空間的才算放得下"""
        for spare, fits in ((0, False), (0.2, True)):
            with self.subTest(spare=spare):
                button = PushButton("Import into Catalog", nothing)
                page = self.show(button)
                button.setFixedWidth(round(button.sizeHint().width() * (1 + spare)))
                found = layout_problems(page, (900,))
                self.assertEqual(found == [], fits, found)
                self.assertTrue(all("Import into Catalog" in one and one.endswith("（寬字型）") for one in found), found)

    def test_measuring_leaves_the_fonts_as_they_were(self):
        page = self.show(PushButton("匯入", nothing))
        before = QApplication.font(), page.window().styleSheet()
        layout_problems(page, (900,))
        self.assertEqual((QApplication.font(), page.window().styleSheet()), before)

    def test_a_choice_without_a_ground_lines_up_by_its_words(self):
        for left, lined_up in ((look.INSET, True), (0, False)):
            title = row(Text("望春風"), None)
            title.setContentsMargins(left, 0, 0, 0)
            page = self.show(title, row(Choice("排序", ((1, "依曲名"),), 1, quiet=True), None))
            self.assertEqual(layout_problems(page, (900,)) == [], lined_up)

    def test_a_switch_is_not_a_button(self):
        """開關沒有底色，上面是按鈕時不必一樣寬"""
        self.assertEqual(layout_problems(self.show(
            row(None, PushButton("匯入", nothing)), row(None, Switch("只看缺譜的曲目", lambda _on: None)),
        )), [])

    def test_text_shortened_until_nothing_is_left_is_a_problem(self):
        for width in (0, 30):
            with self.subTest(width=width):
                name = ShortText("神遊浯州醉金城")
                name.setFixedWidth(width)
                self.assert_found(self.show(name), "看不到前 3 個字")

    def test_text_meant_to_be_shortened_is_not_a_problem(self):
        name = ShortText("神遊浯州醉金城")
        name.setFixedWidth(90)
        self.assertEqual(layout_problems(self.show(name)), [])

    def test_widgets_on_top_of_each_other(self):
        page = self.show(PushButton("切譜", nothing))
        stray = PushButton("匯出", nothing)
        stray.setParent(page)
        stray.move(look.PAD + 4, look.PAD + 4)
        stray.show()
        self.assert_found(page, "疊在一起")

    def test_widgets_that_stick_out(self):
        wide = PushButton("匯出", nothing)
        wide.setFixedWidth(500)
        holder = QWidget()
        holder.setFixedWidth(200)
        inside = QVBoxLayout(holder)
        inside.setSizeConstraint(QVBoxLayout.SetNoConstraint)
        inside.addWidget(wide)
        self.assert_found(self.show(holder), "超出")

    def test_a_painted_box_that_sticks_out_even_when_its_words_fit(self):
        """有底色或框的一塊超出去時看得出來，不管裡面的字放不放得下"""
        inside = row(Text("缺總譜"), None)
        box = panel("missing", inside)
        box.setFixedWidth(500)
        holder = QWidget()
        holder.setFixedWidth(200)
        around = QVBoxLayout(holder)
        around.setSizeConstraint(QVBoxLayout.SetNoConstraint)
        around.addWidget(box)
        self.assert_found(self.show(holder), "超出")

    def test_a_page_that_cannot_shrink_to_the_narrowest_width(self):
        stiff = QWidget()
        stiff.setFixedWidth(1000)
        self.assertIn("900：視窗縮不到這麼窄", layout_problems(self.show(stiff), (900,))[0])

    def test_buttons_the_keyboard_cannot_reach(self):
        lost = PushButton("匯出", nothing)
        lost.setFocusPolicy(Qt.ClickFocus)
        page = self.show(band(PushButton("匯入", nothing), lost, None))
        self.assertEqual(out_of_keyboard_reach(page.window()), ["PushButton「匯出」"])


if __name__ == "__main__":
    unittest.main()
