# -*- coding: utf-8 -*-
"""
旋轉的畫面：按了馬上看到、點下一份接著轉、離開才存成一份；背後換了內容、剛好存好、寫不進去時都不會轉錯
"""
import os
import sys
import threading
import unittest
from dataclasses import replace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import pymupdf
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton

from core.catalog_models import FoundCatalog
from core.locale import get_locale
from ui.app.cut_page import CutPage
from ui.app.score_pane import ScorePane
from ui.app.turn_sheet import TurnSheet
from ui.app.turning import SAVE_AFTER_SECONDS
from ui.app.voice_list import VoiceList
from ui.app.window import Place
from tests.catalog_core_case import read_as_one, score_folder
from tests.failing_writes import FailingWrites
from tests.page_layout import layout_problems, out_of_keyboard_reach
from tests.synthetic_pdfs import MarkedPage, marked_pdf, numbered_pdf
from tests.test_thrown_window import ThrownTestCase

RED, BLUE, GREEN = (1, 0, 0), (0, 0, 1), (0, 0.6, 0)
VOICES = ("梆笛", "高音笙", "二胡")


class TurningCase(ThrownTestCase):
    """打開「將進酒」：三個聲部各三頁，每頁最上面有一塊顏色；高音笙缺譜，另有一份四頁的合併譜"""

    def setUp(self):
        super().setUp()
        folder = score_folder(self.outside, "將進酒", *(f"0{n}-將進酒-{voice}.pdf" for n, voice in enumerate(VOICES, start=1)))
        for number, voice in enumerate(VOICES, start=1):
            marked_pdf(
                os.path.join(folder, f"0{number}-將進酒-{voice}.pdf"), *(MarkedPage(color, number) for color in (RED, BLUE, GREEN)),
            )
        combined = numbered_pdf(os.path.join(self.outside, "合併譜.pdf"), "ALL", pages=4)
        core = self.open_core()
        self.piece_id = core.import_piece(replace(read_as_one(core, [folder]).chosen(), combined=(combined,)))
        core.drop_score(core.view.piece(self.piece_id).voices[1].part_id)
        core.stop()
        self.files = FailingWrites()
        self.window = self.open_window()
        self.core = self.catalogs.core
        self.pane, self.voices = self.window.findChild(ScorePane), self.window.findChild(VoiceList)
        self.sheet = self.pane.findChild(TurnSheet) or self.window._catalog._tools._turning.sheet

    def start(self, voice: str = "梆笛"):
        """看一個聲部，打開旋轉"""
        self.look_at(voice)
        self.open_menu()
        self.pick_from_menu("旋轉")
        self.wait_until_turned()

    def wait_until_turned(self):
        """看得到的頁都照現在的方向畫好"""
        self.wait_for(self.sheet.is_drawn, "每一頁畫好")

    def page_buttons(self, number: int) -> list:
        """第幾頁（從 1 起算）下面的左轉與右轉"""
        cell = self.sheet._cells[number - 1]
        return sorted(cell.findChildren(QPushButton), key=lambda button: button.x())

    def press(self, number: int, right: bool = False):
        """按第幾頁的左轉，或右轉"""
        QTest.mouseClick(self.page_buttons(number)[int(right)], Qt.LeftButton)
        self.app.processEvents()

    def block_at(self, number: int) -> str:
        """第幾頁那塊顏色在紙的哪一邊；看的是畫面上真的畫出來的"""
        paper = self.sheet._cells[number - 1].paper
        wide, tall = (side / self.sheet.devicePixelRatioF() for side in paper._shown())
        image, middle = paper.grab().toImage(), QPoint(paper.width() // 2, paper.height() // 2)
        for side, across, down in (("上", 0, -1), ("下", 0, 1), ("左", -1, 0), ("右", 1, 0)):
            place = middle + QPoint(round(across * wide * 0.4), round(down * tall * 0.4))
            if QColor(image.pixel(place)).saturation() > 100:
                return side
        return ""

    def rotations(self, voice: str) -> list:
        """譜庫裡那一份每一頁轉了幾度"""
        with pymupdf.open(self.core.score_path(self.score_of(voice))) as doc:
            return [page.rotation for page in doc]


class TestTurning(TurningCase):
    """平常怎麼轉"""

    def test_a_press_shows_at_once_and_the_other_pages_stay(self):
        self.start()
        self.assertEqual([self.block_at(number) for number in (1, 2, 3)], ["上", "上", "上"])
        QTest.mouseClick(self.page_buttons(1)[0], Qt.LeftButton)
        self.assertEqual([self.block_at(number) for number in (1, 2, 3)], ["左", "上", "上"])  # 不等重畫，也不等存好
        self.press(2, right=True)
        self.press(3)
        self.press(3)
        self.assertEqual([self.block_at(number) for number in (1, 2, 3)], ["左", "右", "下"])
        self.wait_until_turned()
        self.assertEqual([self.block_at(number) for number in (1, 2, 3)], ["左", "右", "下"])
        self.assertEqual(self.rotations("梆笛"), [0, 0, 0])

    def test_left_is_left_right_is_right_and_the_number_is_between(self):
        self.start()
        for number, cell in enumerate(self.sheet._cells, start=1):
            left, right = self.page_buttons(number)
            self.assertEqual((left.text(), right.text()), ("左轉", "右轉"))
            self.assertEqual((left.accessibleName(), right.accessibleName()), (f"第 {number} 頁左轉", f"第 {number} 頁右轉"))
            self.assertIn(str(number), self.words_on(cell))
            self.assertGreater(left.y(), cell.paper.geometry().bottom())

    def test_the_whole_score_turns_together(self):
        self.start()
        QTest.mouseClick(self.whole("左轉"), Qt.LeftButton)
        self.assertEqual([self.block_at(number) for number in (1, 2, 3)], ["左", "左", "左"])

    def whole(self, words: str) -> QPushButton:
        """上面那一條整份一起轉的"""
        return next(
            button for button in self.pane.findChildren(QPushButton)
            if button.text() == words and button.accessibleName() == f"整份{words}"
        )

    def test_the_buttons_do_not_move_so_two_quick_presses_turn_the_same_page(self):
        self.window.resize(900, 700)
        self.start()
        button = self.page_buttons(1)[0]
        place = button.mapToGlobal(QPoint(5, 5))
        for _time in range(2):
            target = self.window.childAt(self.window.mapFromGlobal(place))
            self.assertIs(target, button)
            QTest.mouseClick(target, Qt.LeftButton)
        self.assertEqual([self.block_at(1), self.block_at(2)], ["下", "上"])

    def test_picking_the_next_voice_saves_this_one_once_and_goes_on(self):
        before = self.score_of("梆笛")
        self.start()
        for _time in range(3):
            self.press(1)
        self.press(2)
        self.click_words(self.window, "樂器表", "二胡")
        self.wait_until_turned()
        self.assertEqual(self.rotations("梆笛"), [90, 270, 0])
        self.assertEqual([entry.scores[0].md5 for entry in self.core.old_scores(self.part_id("梆笛"))], [before])
        self.press(3)
        self.assertEqual([self.block_at(number) for number in (1, 2, 3)], ["上", "上", "左"])
        self.click_words(self.window, "樂器表", "梆笛")
        self.wait_until_turned()
        self.assertEqual([self.block_at(number) for number in (1, 2, 3)], ["右", "左", "上"])
        self.assertEqual(self.rotations("二胡"), [0, 0, 270])

    def test_done_goes_back_to_reading_the_turned_one(self):
        self.start()
        self.assertEqual(self.pane.findChildren(QPushButton) and self.more().property("kind"), "lit")
        self.press(1)
        self.click(self.pane, "完成")
        self.wait_until_drawn()
        self.assertEqual(self.showing(), self.score_of("梆笛"))
        self.assertEqual((self.rotations("梆笛"), self.more().property("kind")), ([270, 0, 0], "plain"))
        self.assertFalse(self.sheet.isVisible())
        self.assertNotIn("完成", self.shown_buttons())
        self.assertIn("3 頁", self.on_pane())

    def more(self) -> QPushButton:
        """「更多」"""
        return next(button for button in self.pane.findChildren(QPushButton) if button.text() == "更多")

    def test_done_without_turning_changes_nothing(self):
        before = self.score_of("梆笛")
        self.start()
        self.press(1)
        self.press(1, right=True)
        self.click(self.pane, "完成")
        self.assertEqual((self.score_of("梆笛"), self.core.old_scores(self.part_id("梆笛"))), (before, ()))

    def test_undo_takes_back_one_press_and_redo_does_it_again(self):
        self.start()
        self.press(1)
        self.press(2)
        self.window.undo()
        self.assertEqual([self.block_at(number) for number in (1, 2)], ["左", "上"])
        self.window.redo()
        self.assertEqual([self.block_at(number) for number in (1, 2)], ["左", "左"])
        self.click(self.pane, "完成")
        self.window.undo()
        self.wait_until_drawn()
        self.assertEqual(self.rotations("梆笛"), [0, 0, 0])
        self.window.redo()
        self.assertEqual(self.rotations("梆笛"), [270, 270, 0])

    def test_a_voice_without_a_score_ends_it(self):
        self.start()
        self.press(1)
        self.click_words(self.window, "樂器表", "高音笙")
        self.app.processEvents()
        self.assertEqual(self.rotations("梆笛"), [270, 0, 0])
        self.assertIn("缺高音笙的譜", self.on_pane())
        self.assertNotIn("完成", self.shown_buttons())
        self.click_words(self.window, "樂器表", "二胡")
        self.wait_until_drawn()
        self.assertNotIn("完成", self.shown_buttons())

    def test_it_stays_where_the_person_scrolled_to_when_it_is_saved(self):
        self.window.resize(900, 620)
        self.start()
        bar = self.sheet.verticalScrollBar()
        bar.setValue(bar.maximum())
        self.press(3)
        cells = list(self.sheet._cells)
        self.window._catalog._tools.is_turned_safe()
        self.app.processEvents()
        self.assertEqual((bar.value(), self.sheet._cells, self.block_at(3)), (bar.maximum(), cells, "左"))
        self.assertEqual(self.rotations("梆笛"), [0, 0, 270])

    def test_old_scores_are_seen_after_what_was_turned_is_saved(self):
        self.start()
        self.press(1)
        self.click(self.pane, "完成")
        self.open_menu()
        self.pick_from_menu("旋轉")
        self.press(2)
        entry = self.core.old_scores(self.part_id("梆笛"))[0]
        self.window._catalog._tools.look_at(entry)
        self.app.processEvents()
        self.assertEqual(self.rotations("梆笛"), [270, 270, 0])
        self.assertEqual(self.shown_buttons(), ["看以前的", "取消", "換回以前的"])
        self.assertFalse(self.sheet.isVisible())


class TestLeaving(TurningCase):
    """離開、停手、關掉都會存好"""

    def test_going_to_another_page_or_closing_the_pane_saves(self):
        self.start()
        self.press(1)
        self.window.go(Place.SETTINGS)
        self.app.processEvents()
        self.assertEqual(self.rotations("梆笛"), [270, 0, 0])
        self.window.go(Place.CATALOG)
        self.wait_until_turned()
        self.press(1)  # 回來接著轉
        self.click(self.pane, "收起譜")
        self.assertEqual(self.rotations("梆笛"), [180, 0, 0])

    def test_a_rest_saves_and_the_page_does_not_change(self):
        self.start()
        self.press(1)
        rest = self.window._catalog._tools._turning._rest
        self.assertTrue(rest.isActive())
        self.assertEqual(rest.interval(), SAVE_AFTER_SECONDS * 1000)
        rest.timeout.emit()
        self.assertEqual((self.rotations("梆笛"), self.block_at(1)), ([270, 0, 0], "左"))
        self.press(1)
        self.assertEqual(self.block_at(1), "下")
        self.click(self.pane, "完成")
        self.assertEqual(self.rotations("梆笛"), [180, 0, 0])

    def test_closing_the_window_saves(self):
        self.start()
        self.press(1)
        self.window.close()
        self.assertFalse(os.path.exists(os.path.join(self.catalog, "rotating.json")))  # 關的時候就存好，不是下次打開才存
        core = self.open_core()
        with pymupdf.open(core.score_path(core.view.piece(self.piece_id).voices[0].md5)) as doc:
            self.assertEqual(doc[0].rotation, 270)

    def test_cutting_right_away_cuts_the_turned_one(self):
        self.look_at("合併譜")
        self.open_menu()
        self.pick_from_menu("旋轉")
        self.wait_until_turned()
        self.press(2)
        self.click(self.pane, "切譜")
        page = self.window.findChild(CutPage)
        self.wait_for(lambda: page._draft is not None, "打開切譜")
        combined, = self.core.view.piece(self.piece_id).combined
        with pymupdf.open(self.core.cuts.source_path(combined.part_id)) as doc:
            self.assertEqual([each.rotation for each in doc], [0, 270, 0, 0])
        self.assertIn("合併譜", " ".join(self.words_on(page)))

    def test_moving_right_away_moves_the_turned_one(self):
        """剛轉好就「移到別首」：移過去的是轉好的，不會說別處改過"""
        target = self.core.create_piece("望春風")
        self.start()
        self.press(2)
        self.open_menu()
        self.pick_from_menu("移到別首…")
        self.click_words(self.window, "曲目", "望春風")
        self.click(self.window, "移 1 份")
        self.wait_until_drawn()
        self.assertEqual(self.said(), "1 份移到「望春風」了")
        moved, = self.core.view.piece(target).voices
        with pymupdf.open(self.core.score_path(moved.md5)) as doc:
            self.assertEqual([each.rotation for each in doc], [0, 270, 0])


class TestChangedBehind(TurningCase):
    """背後換了內容、寫不進去"""

    def test_replaced_between_press_and_release_it_is_not_turned(self):
        self.start()
        button = self.page_buttons(1)[0]
        place = self.window.mapFromGlobal(button.mapToGlobal(button.rect().center()))
        QTest.mousePress(button, Qt.LeftButton)
        self.core.put_score(self.piece_id, "", self.part_id("梆笛"), self.new_score())
        self.wait_until_turned()  # 排的已經是新的那一份，同一個地方是它的左轉
        there = self.window.childAt(place)
        self.assertEqual(there.accessibleName(), "第 1 頁左轉")
        QTest.mouseRelease(there, Qt.LeftButton)
        self.app.processEvents()
        self.assertEqual((self.rotations("梆笛"), self.core.rotating.waiting), ([0, 0], ""))
        self.assertEqual(len(self.sheet.pages), 2)

    def test_the_whole_score_button_held_while_it_is_replaced(self):
        self.start()
        button = next(each for each in self.pane.findChildren(QPushButton) if each.accessibleName() == "整份右轉")
        self.hold_button(button, lambda: (
            self.core.put_score(self.piece_id, "", self.part_id("梆笛"), self.new_score()), self.app.processEvents(),
        ))
        self.assertEqual((self.rotations("梆笛"), self.said()), ([0, 0], "這份剛剛換過了，沒有動它"))

    def test_saved_between_press_and_release_it_still_turns(self):
        """剛好停手的時候又按下去：內容換了，看起來一樣，照樣轉"""
        self.start()
        self.press(1)
        self.hold_button(self.page_buttons(1)[0], self.window._catalog._tools.is_turned_safe)
        self.assertEqual(self.block_at(1), "下")
        self.click(self.pane, "完成")
        self.assertEqual(self.rotations("梆笛"), [180, 0, 0])

    def test_the_voice_deleted_behind_the_rest_goes_on(self):
        self.start()
        self.press(1)
        self.core.remove_voice(self.part_id("梆笛"))
        self.app.processEvents()
        self.assertEqual(self.core.rotating.waiting, "")

    def test_when_it_cannot_be_saved_it_says_so_and_nothing_is_lost(self):
        self.start()
        self.press(1)
        self.files.block(os.path.join(self.catalog, "catalog.json"))
        self.click(self.pane, "完成")
        self.assertIn("完成", self.shown_buttons())
        self.assertEqual(self.block_at(1), "左")
        self.assertEqual(self.notices(), ["「將進酒」的「梆笛」轉好的還沒存下來"])
        self.files.unblock()
        self.click(self.pane, "完成")
        self.assertEqual(self.rotations("梆笛"), [270, 0, 0])
        self.assertEqual(self.notices(), [])

    def notices(self) -> list:
        """上方說著轉好的怎麼了，不含系統給的原因"""
        found = [words for words in self.words_on(self.window) if "轉好的" in words or "轉不了" in words]
        return [words.split("：")[0] for words in found]

    def test_it_says_which_one_is_not_saved_yet_not_the_one_being_seen(self):
        self.start()
        self.press(1)
        self.files.block(os.path.join(self.catalog, "catalog.json"))
        self.look_at("二胡")
        self.wait_until_turned()
        self.assertEqual(self.notices(), ["「將進酒」的「梆笛」轉好的還沒存下來"])
        self.press(1)  # 梆笛的還沒存好，這一下沒有做
        self.assertEqual((self.notices(), self.block_at(1)), (["「將進酒」的「梆笛」轉好的還沒存下來"], "上"))
        self.files.unblock()
        self.press(1)
        self.assertEqual((self.notices(), self.rotations("梆笛"), self.block_at(1)), ([], [270, 0, 0], "左"))

    def block_everything(self):
        """磁碟滿了：什麼都寫不進去"""
        for name in ("catalog.json", "rotating.json"):
            self.files.block(os.path.join(self.catalog, name))

    def test_when_nothing_can_be_written_closing_asks_first(self):
        self.start()
        self.block_everything()
        self.press(1)
        self.assertEqual(self.notices(), ["「將進酒」的「梆笛」轉好的還沒存下來"])  # 一按就說，不等離開
        closing = ["「將進酒」的「梆笛」轉好的存不進這台電腦，關掉就不見了"]
        for _time in range(2):
            self.window.close()
            self.assertEqual((self.window.isVisible(), self.notices(), self.block_at(1)), (True, closing, "左"))
            self.click(self.window, "先不理")  # 不關了；下次要關再說一次
            self.app.processEvents()
            self.assertEqual(self.notices(), [])
        self.window.close()
        self.click(self.window, "現在關閉")
        self.assertFalse(self.window.isVisible())

    def test_once_it_can_be_written_again_closing_saves_it(self):
        self.start()
        self.block_everything()
        self.press(1)
        self.window.close()
        self.files.unblock()
        self.press(2)
        self.assertEqual(self.notices(), [])
        self.window.close()
        self.assertFalse(self.window.isVisible())
        self.assertEqual(self.reopened(), [270, 270, 0])

    def test_when_nothing_can_be_written_the_catalog_is_not_changed(self):
        """換譜庫也會弄丟時先不換：轉到一半的還在畫面上，上方說是哪一份；寫得進去再換，原本的譜庫就存好了"""
        self.start()
        self.block_everything()
        self.press(1)
        found = FoundCatalog("另一個", "", "另一個譜庫")
        self.window._libraries.card.opened.emit(found, False)
        self.app.processEvents()
        self.assertIs(self.catalogs.core, self.core)
        self.assertEqual((self.block_at(1), self.notices()), ("左", ["「將進酒」的「梆笛」轉好的還沒存下來"]))
        self.files.unblock()
        self.window._libraries.card.opened.emit(found, False)
        self.app.processEvents()
        self.assertIsNot(self.catalogs.core, self.core)
        self.assertEqual((self.notices(), self.reopened()), ([], [270, 0, 0]))

    def test_noted_down_but_not_saved_closing_goes_on_next_time(self):
        """譜庫寫不進去、按過的記得下來：關掉沒有關係，下次打開就存好"""
        self.start()
        self.files.block(os.path.join(self.catalog, "catalog.json"))
        self.press(1)
        self.window.close()
        self.assertFalse(self.window.isVisible())
        self.files.unblock()
        self.assertEqual(self.reopened(), [270, 0, 0])

    def reopened(self) -> list:
        """關掉再開，梆笛每一頁轉了幾度"""
        core = self.open_core()
        with pymupdf.open(core.score_path(core.view.piece(self.piece_id).voices[0].md5)) as doc:
            return [page.rotation for page in doc]

    def test_a_broken_file_saved_by_another_change_says_so_until_it_is_replaced(self):
        """轉到一半去改別的才發現檔案壞了：畫面回到原本的樣子，上方說是哪一份；換上好的才收走"""
        path = self.core.score_path(self.score_of("梆笛"))
        self.start()
        self.press(1)
        with open(path, "wb") as f:
            f.write(b"broken")
        self.core.rename_voice(self.part_id("二胡"), "高胡")
        self.app.processEvents()
        self.assertEqual((self.notices(), self.block_at(1)), (["「將進酒」的「梆笛」轉不了，檔案有問題"], "上"))
        self.core.rename_voice(self.part_id("高胡"), "二胡")
        self.app.processEvents()
        self.assertEqual(len(self.notices()), 1)
        self.core.put_score(self.piece_id, "", self.part_id("梆笛"), self.new_score())
        self.app.processEvents()
        self.assertEqual(self.notices(), [])

    def test_changes_behind_do_not_put_off_saving_after_a_rest(self):
        """停手 30 秒從最後一下算起，背後一直有人改也一樣"""
        self.start()
        self.press(1)
        rest = self.window._catalog._tools._turning._rest
        started = rest.timerId()
        self.pane.showing.emit(self.pane.voice, self.core.score_path(self.pane.voice.md5))  # 背後改了別的，看譜那一欄重寫
        self.assertEqual((rest.isActive(), rest.timerId()), (True, started))
        self.press(1)
        self.assertNotEqual(rest.timerId(), started)

    def test_a_broken_file_goes_back_to_reading(self):
        path = self.core.score_path(self.score_of("梆笛"))
        self.start()
        self.press(1)
        with open(path, "wb") as f:
            f.write(b"broken")
        self.click(self.pane, "完成")
        self.assertEqual((self.core.rotating.waiting, self.notices()), ("", ["「將進酒」的「梆笛」轉不了，檔案有問題"]))


    def test_a_file_put_in_behind_does_not_split_it_and_its_undo_is_not_offered(self):
        """按了換二胡的譜，還在抄的時候去轉梆笛：抄好了照樣轉，下方不附「復原」，復原的是剛剛轉的那一下"""
        go, keep = threading.Event(), self.core._store.keep
        self.core._store.keep = lambda path: (go.wait(10), keep(path))[1]
        self.look_at("二胡")
        tools, erhu = self.window._catalog._tools, self.score_of("二胡")
        tools._put(self.new_score(), self.pane.voice, (self.piece_id, "", ""))
        self.start()
        self.press(1)
        self.press(2)
        go.set()
        self.finish()
        self.assertNotEqual(self.score_of("二胡"), erhu)
        self.assertEqual((self.said(), self.core.old_scores(self.part_id("梆笛"))), ("換了「二胡」的譜", ()))
        self.assertNotIn("復原", [each.text() for each in self.window._toast.findChildren(QPushButton) if each.isVisible()])
        self.window.undo()
        self.assertEqual([self.block_at(number) for number in (1, 2)], ["左", "上"])


class TestLayout(TurningCase):
    """對齊、不截字；鍵盤碰得到"""

    def each_language(self):
        """每種語言，轉了一頁"""
        for language in ("zh_TW", "en"):
            self.window.go(Place.SETTINGS)
            self.choose(self.window, "介面語言" if get_locale() == "zh_TW" else "Language", language)
            self.window.go(Place.CATALOG)
            if language == "zh_TW":
                self.start()
                self.press(1)
            yield language

    def test_every_width_is_tidy(self):
        for language in self.each_language():
            with self.subTest(language=language):
                self.assertEqual(layout_problems(self.window.centralWidget()), [])

    def test_the_keyboard_reaches_everything(self):
        for language in self.each_language():
            with self.subTest(language=language):
                self.assertEqual(out_of_keyboard_reach(self.window), [])

    def test_done_is_as_wide_as_hide_score_above_it(self):
        self.start()
        for width in (900, 1000, 1240, 1400):
            self.window.resize(width, 800)
            self.app.processEvents()
            done, fold = (next(each for each in self.pane.findChildren(QPushButton) if each.text() == words) for words in ("完成", "收起譜"))
            with self.subTest(width=width):
                self.assertEqual(
                    (done.mapTo(self.pane, QPoint()).x(), done.width()), (fold.mapTo(self.pane, QPoint()).x(), fold.width()),
                )


if __name__ == "__main__":
    unittest.main()
