# -*- coding: utf-8 -*-
"""
主視窗：兩台電腦都離線加了同一首，上方說有兩首，選了是哪一種才放在一起
"""
import os
import sys
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from core.locale import t
from core.piece_info import InfoField
from tests.catalog_core_case import read_as_one, score_folder
from tests.page_layout import layout_problems, out_of_keyboard_reach
from tests.test_elsewhere_window import ElsewhereWindowTestCase
from ui.app.parts import Field
from ui.app.window import Place

TITLE = "陽關三疊"
DIFFER = "兩邊寫的不一樣，留哪一個"
JOINED = f"「{TITLE}」跟別台加的併成一首了"
QUESTION, NOTICE = "譜庫已經有同名的", f"別台電腦也加了「{TITLE}」，現在有兩首"


class TestTwins(ElsewhereWindowTestCase):
    """這台與那台都加了「陽關三疊」"""

    def meet(self, **notes: str):
        """兩台各加一首，那台先送出，這台才讀到

        Args:
            notes: other 是那台寫的備註，core 是這台寫的
        """
        self.start()
        self.other = self.other_computer()
        for core, name in ((self.other, "那台的"), (self.core, "這台的")):
            folder = score_folder(self.outside, name, f"{TITLE}-琵琶.pdf", *([f"{TITLE}-古箏.pdf"] if core is self.core else []))
            piece_id = core.import_piece(read_as_one(core, [folder]).chosen())
            core.set_info(piece_id, "", "", InfoField.NOTES, notes.get("core" if core is self.core else "other", ""))
        self.other.send_now()
        self.jobs.advance(1)
        self.pass_time()
        return self.window

    def same_titles(self) -> list:
        """清單上的這幾首"""
        return [row for row in self.rows_of(self.window, "曲目") if row[0] == TITLE]

    def say_something(self) -> None:
        """下方說著別的一句，不會自己收起來：「併成一首了」要等測試收起它才說，不看電腦跑得多快"""
        self.window.say("正說著別的")
        self.window._toast._timer.stop()

    def test_it_asks_and_puts_them_together(self):
        window = self.meet()
        self.assertIn(NOTICE, self.words_on(window))
        self.assertEqual(len(self.same_titles()), 2)
        window.go(Place.SETTINGS)
        self.click(window, "選是哪一種")
        self.assertIn("兩首同名的", self.words_on(window))
        self.assertFalse(self.button(window, "好").isEnabled())
        self.assertEqual([row[0] for row in self.rows_of(window, QUESTION)], [
            "用這台電腦的譜", "用別台的譜", "兩個版本都留", "不是同一首",
        ])
        self.assertEqual([row[1] for row in self.rows_of(window, QUESTION)][:2], ["這台有 2 份，換 1 份，多 1 份", "別台有 1 份，這台多的 1 份也放進去"])
        self.click_words(window, QUESTION, "用這台電腦的譜")
        self.click(window, "好")
        self.assertIn("放在一起了", self.words_on(window))
        self.assertNotIn(NOTICE, self.words_on(window))
        self.assertEqual(len(self.same_titles()), 1)
        self.pass_time()
        self.other.start()
        self.pass_time()
        self.assertEqual([entry.title for entry in self.other.view.pieces].count(TITLE), 1)

    def test_what_was_typed_and_cannot_be_stored_stays_on_screen(self):
        """曲目資訊打的字寫不進這台電腦時，按上方的提示也不離開"""
        window = self.meet()
        self.click(window, "曲目資訊")
        field = next(each for each in window.findChildren(Field) if each.accessibleName() == "備註" and each.isVisible())
        field.setFocus()
        self.type_words(field, "定弦低半音")
        with patch.object(self.core._store, "save", side_effect=OSError("disk full")):
            self.click(window, "選是哪一種")
            self.assertEqual((field.isVisible(), field.text()), (True, "定弦低半音"))
        self.click(window, "選是哪一種")
        self.assertIn("兩首同名的", self.words_on(window))

    def test_what_differs_is_chosen_one_by_one(self):
        """兩邊都寫了備註而不同：選了留哪一個才能按「好」；選成不是同一首就不必選"""
        window = self.meet(core="下半年要演", other="張老師給的")
        self.click(window, "選是哪一種")
        self.assertNotIn("兩邊寫的不一樣，留哪一個", self.words_on(window))
        self.click_words(window, QUESTION, "用這台電腦的譜")
        self.assertFalse(self.button(window, "好").isEnabled())
        self.assertEqual(self.rows_of(window, DIFFER), [["下半年要演", "備註，這台寫的"], ["張老師給的", "備註，別台寫的"]])
        for way, is_asked in (("不是同一首", False), ("用別台的譜", True)):
            self.click_words(window, QUESTION, way)
            self.assertEqual("兩邊寫的不一樣，留哪一個" in self.words_on(window), is_asked, way)
        self.click_words(window, DIFFER, "下半年要演")
        self.click(window, "好")
        self.assertIn("放在一起了", self.words_on(window))
        piece = next(entry for entry in self.core.view.pieces if entry.title == TITLE)
        self.assertEqual(self.core._state.rows["曲目"][piece.id]["notes"], "下半年要演")

    def test_the_very_same_files_are_joined_without_asking(self):
        """兩台放的檔完全一樣：不問；這台正打開的那一首換成併好的"""
        self.start()
        self.other = self.other_computer()
        folder = score_folder(self.outside, "一樣的", f"{TITLE}-琵琶.pdf")
        for core in (self.other, self.core):
            mine = core.import_piece(read_as_one(core, [folder]).chosen())
        self.app.processEvents()
        self.click_words(self.window, "曲目", TITLE)
        self.say_something()
        self.other.send_now()
        self.jobs.advance(1)
        self.pass_time()
        self.assertNotIn(NOTICE, self.words_on(self.window))
        self.assertEqual(len(self.same_titles()), 1)
        self.assertIsNone(self.core.view.piece(mine))
        self.assertIn(TITLE, self.words_on(self.window))
        self.assertNotIn(JOINED, self.words_on(self.window))
        self.window._toast.hide()
        self.wait_for(lambda: JOINED in self.words_on(self.window), "說併了哪一首")

    def test_one_joined_without_asking_is_told(self):
        """那台先建好、寫了作曲家，這台放了譜、沒寫：直接併，說是哪一首；下方正說著別的時等它說完，只說一次"""
        self.start()
        self.other = self.other_computer()
        self.other.create_piece(TITLE, "黎英海")
        self.core.import_piece(read_as_one(self.core, [score_folder(self.outside, "這台的", f"{TITLE}-琵琶.pdf")]).chosen())
        self.say_something()
        self.other.send_now()
        self.jobs.advance(1)
        self.pass_time()
        self.assertEqual(self.same_titles(), [[TITLE, "黎英海", "缺 1"]])
        self.assertIn("正說著別的", self.words_on(self.window))
        self.assertNotIn(JOINED, self.words_on(self.window))
        self.window._toast.hide()
        self.wait_for(lambda: JOINED in self.words_on(self.window), "說併了哪一首")
        self.window._toast.hide()
        QTest.qWait(50)
        self.assertNotIn(JOINED, self.words_on(self.window))

    def test_cancelling_leaves_it_for_later(self):
        window = self.meet()
        self.click(window, "選是哪一種")
        self.click(window, "取消")
        self.assertNotIn("兩首同名的", self.words_on(window))
        self.assertIn(NOTICE, self.words_on(window))

    def test_after_dismissing_the_notice_the_status_leads_back(self):
        """上方的提示「先不理」之後，從最左欄的狀態那一塊回得去"""
        window = self.meet()
        self.click(window, "先不理")
        self.assertNotIn(NOTICE, self.words_on(window))
        window._open_status()
        self.assertIn("還有 1 首同名的要選", self.words_on(window._panel))
        self.click(window._panel, "選是哪一種")
        self.assertIn("兩首同名的", self.words_on(window))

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
        window = self.meet(core="下半年要演", other="張老師給的，第三頁缺一角，要跟市立國樂團借原稿來對過才能用" * 2)
        for language in ("zh_TW", "en"):
            window.go(Place.SETTINGS)
            if language == "en":
                self.choose(window, "介面語言", language)
            self.click(window, t("twin.look"))
            question = self.drawn_list(window, t("import.question"))
            for row in range(4):
                rect = question.visualItemRect(question.item(row))
                QTest.mouseClick(question.viewport(), Qt.LeftButton, pos=QPoint(60, rect.top() + 12))
                with self.subTest(language=language, row=row):
                    self.assertEqual(layout_problems(window.centralWidget()), [])
                    self.assertEqual(out_of_keyboard_reach(window), [])
            self.click(window, t("import.cancel"))


if __name__ == "__main__":
    unittest.main()
