# -*- coding: utf-8 -*-
"""
主視窗：兩台電腦都離線加了同一首，上方說有兩首，選了是哪一種才放在一起
"""
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from core.locale import t
from tests.catalog_core_case import score_folder
from tests.page_layout import layout_problems, out_of_keyboard_reach
from tests.test_elsewhere_window import ElsewhereWindowTestCase
from ui.app.window import Place

TITLE = "陽關三疊"
QUESTION, NOTICE = "譜庫已經有同名的", f"別台電腦也加了「{TITLE}」，現在有兩首"


class TestTwins(ElsewhereWindowTestCase):
    """這台與那台都加了「陽關三疊」"""

    def meet(self):
        """兩台各加一首，那台先送出，這台才讀到"""
        self.start()
        self.other = self.other_computer()
        for core, name in ((self.other, "那台的"), (self.core, "這台的")):
            folder = score_folder(self.outside, name, f"{TITLE}-琵琶.pdf", *([f"{TITLE}-古箏.pdf"] if core is self.core else []))
            core.import_piece(core.read_scores([folder]).chosen())
        self.other.send_now()
        self.jobs.advance(1)
        self.pass_time()
        return self.window

    def same_titles(self) -> list:
        """清單上的這幾首"""
        return [row for row in self.rows_of(self.window, "曲目") if row[0] == TITLE]

    def test_it_asks_and_puts_them_together(self):
        window = self.meet()
        self.assertIn(NOTICE, self.words_on(window))
        self.assertEqual(len(self.same_titles()), 2)
        window.go(Place.SETTINGS)
        self.click(window, "選是哪一種")
        self.assertIn("兩首同名的", self.words_on(window))
        self.assertFalse(self.button(window, "好").isEnabled())
        self.assertEqual([row[0] for row in self.rows_of(window, QUESTION)], [
            f"就是沒寫作曲家的「{TITLE}」，換成修正過的譜", f"就是沒寫作曲家的「{TITLE}」，另一個版本", "不是，只是同名",
        ])
        self.click_words(window, QUESTION, f"就是沒寫作曲家的「{TITLE}」，換成修正過的譜")
        self.click(window, "好")
        self.assertIn("放在一起了", self.words_on(window))
        self.assertNotIn(NOTICE, self.words_on(window))
        self.assertEqual(len(self.same_titles()), 1)
        self.pass_time()
        self.other.start()
        self.pass_time()
        self.assertEqual([entry.title for entry in self.other.view.pieces].count(TITLE), 1)

    def test_cancelling_leaves_it_for_later(self):
        window = self.meet()
        self.click(window, "選是哪一種")
        self.click(window, "取消")
        self.assertNotIn("兩首同名的", self.words_on(window))
        self.assertIn(NOTICE, self.words_on(window))

    def test_it_is_settled_elsewhere_while_choosing(self):
        """選到一半，那一首在別台刪掉了：這一頁自己收起來"""
        window = self.meet()
        self.click(window, "選是哪一種")
        theirs = self.core._state.twins[self.core.twins[0].piece_id]
        self.other.start()
        self.pass_time()
        self.other.remove_piece(theirs)
        self.pass_time()
        self.core.start()
        self.pass_time()
        self.assertNotIn("兩首同名的", self.words_on(window))
        self.assertNotIn(NOTICE, self.words_on(window))

    def test_the_page_is_tidy_and_the_keyboard_reaches_it(self):
        window = self.meet()
        for language in ("zh_TW", "en"):
            window.go(Place.SETTINGS)
            if language == "en":
                self.choose(window, "介面語言", language)
            self.click(window, t("twin.look"))
            question = self.drawn_list(window, t("import.question"))
            for row in range(3):
                rect = question.visualItemRect(question.item(row))
                QTest.mouseClick(question.viewport(), Qt.LeftButton, pos=QPoint(60, rect.top() + 12))
                with self.subTest(language=language, row=row):
                    self.assertEqual(layout_problems(window.centralWidget()), [])
                    self.assertEqual(out_of_keyboard_reach(window), [])
            self.click(window, t("import.cancel"))


if __name__ == "__main__":
    unittest.main()
