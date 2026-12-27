# -*- coding: utf-8 -*-
"""
樂器表亂做一通：打字改到一半、拖、按著 Alt 移、慢慢按、收合、換字型、換語言、換一首、復原，別的執行緒同時在改同一份譜庫

每一步之後看：沒有例外也沒有當掉；刪掉的、換位置的、開選單的就是按下去的那個聲部，不是後來補到那裡的；手上沒有事的時候，
畫面上的每一列跟譜庫裡的一樣。每一輪的先後由編號決定，失敗的那一輪以同一個編號重來。

平常只跑 ROUNDS 輪；改了清單（ui/app/rows.py、voice_rows.py）之後在本機多跑一些，當掉時看得到當在哪裡：

    python -X faulthandler tests/test_voice_list_random.py 0 200
"""
import gc
import os
import random
import sys
import threading
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit

from core.locale import set_locale, t
from core.models import Headcount
from core.voice_edits import NotThere
from tests.stocked_catalog import Stocked, stock
from tests.test_voice_list import SheetTestCase
from ui.app.catalog_page import CatalogPage
from ui.app.voice_rows import SCORE, VoiceRows

# 跑幾輪（第 0 輪起），一輪幾步
ROUNDS, STEPS = 6, 70
VOICES = ("梆笛", "曲笛", "新笛", "琵琶", "柳琴", "高胡", "二胡 I", "二胡 II", "中胡", "大提琴", "口白")
TYPED = ("新笛", "中胡", "3", "1-", "兩個", " ")
KEYS = (
    Qt.Key_Up, Qt.Key_Down, Qt.Key_Left, Qt.Key_Right, Qt.Key_Home, Qt.Key_End, Qt.Key_Return, Qt.Key_F2, Qt.Key_Delete, Qt.Key_Escape,
)


class Round(SheetTestCase):
    """一輪"""

    __test__ = False  # 由 play 一輪一輪做，不是一個測試

    def runTest(self):
        """unittest 要有這個才建得起來；真的做的是 go"""

    def go(self, seed: int):
        """亂做一輪

        Args:
            seed: 這一輪的編號
        """
        self.chance, self.held, self.others = random.Random(seed), None, []
        stock(self.catalog, Stocked("四季", voices=("揚琴", "笙", "二胡")), Stocked("望春風", voices=VOICES))  # 復原不會拿掉整首
        self.window = self.open_window()
        self.activate(self.window)
        self.core, self.rows = self.catalogs.core, self.window.findChild(VoiceRows)
        self.rows.removing.connect(self.is_the_one)
        self.rows.moved.connect(lambda voice, _follows, _section: self.is_the_one(voice.part_id))
        ways = [getattr(self, name) for name in sorted(dir(self)) if name.startswith("act_")]
        problems = []
        with mock.patch.object(sys, "excepthook", lambda _kind, error, _trace: problems.append(repr(error))):
            for step in range(STEPS):
                way = self.chance.choice(ways)
                if self.chance.random() < 0.8:
                    self.window.activateWindow()  # 選單收起來之後，離螢幕的視窗不會自己變回作用中
                    self.app.processEvents()
                way()
                self.settle()
                self.assertEqual(problems, [], f"第 {step} 步 {way.__name__}")
                self.see(f"第 {step} 步 {way.__name__}")
            for other in self.others:
                other.join()
            self.put_everything_down()
            self.assertEqual(problems, [])
            self.see("最後")

    # --- 看 ---

    def is_the_one(self, part_id: str):
        """刪掉、換位置的就是人按下去的那個聲部"""
        self.assertEqual(part_id, self.held, "動到別的聲部了")

    def see(self, when: str):
        """畫得出來；手上沒有事、背後也沒有人在改時，每一列跟譜庫裡的一樣，選到的那一列還在

        Args:
            when: 做完哪一步，不對時說
        """
        self.rows.grab()
        if any(other.is_alive() for other in self.others) or self.rows.state() == self.rows.State.EditingState:
            return
        self.settle()
        piece = self.core.view.piece(self.rows._piece.id)
        folded = {
            line.data.section for line in map(self.rows.line, range(self.rows.count())) if line.heading and line.data.is_folded
        }
        shown = [line.data.part_id for line in map(self.rows.line, range(1, self.rows.count())) if not line.heading]
        self.assertEqual(shown, [voice.part_id for voice in piece.voices if voice.section not in folded], when)
        self.assertIn(self.rows.chosen(), [SCORE, *(voice.part_id for voice in piece.voices)], when)

    # --- 手 ---

    def any_row(self) -> int:
        """隨便一列"""
        return self.chance.randrange(self.rows.count())

    def any_place(self) -> QPoint:
        """隨便一列的隨便一塊：名稱、垃圾桶、人數或空的地方"""
        row = self.any_row()
        self.rows.scrollToItem(self.rows.item(row))
        texts = self.rows.texts_in(row)
        return self.chance.choice(texts).box.center().toPoint()

    def key_at(self, place: QPoint):
        """這裡是哪一列"""
        item = self.rows.itemAt(place)
        return self.rows.line(self.rows.row(item)).key if item else None

    def mouse(self, kind, place: QPoint, held):
        """滑鼠的一個動作"""
        viewport, button = self.rows.viewport(), Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton
        self.app.sendEvent(
            viewport, QMouseEvent(kind, QPointF(place), QPointF(viewport.mapToGlobal(place)), button, held, Qt.NoModifier),
        )

    def meanwhile(self):
        """這時候背後可能改了什麼，畫面可能跟上了"""
        if self.chance.random() < 0.6:
            self.act_change_behind()
        if self.chance.random() < 0.6:
            self.app.processEvents()

    def open_field(self):
        """打開著的那一格；沒有時為 None"""
        found = [each for each in self.rows.viewport().findChildren(QLineEdit) if each.isVisible() and each.property("inline")]
        return found[0] if found else None

    def put_everything_down(self):
        """放開滑鼠與 Alt，打到一半的不要了，選單收起來"""
        while QApplication.activePopupWidget():
            QApplication.activePopupWidget().close()
        self.app.sendEvent(self.rows, QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
        if self.open_field():
            QTest.keyClick(self.open_field(), Qt.Key_Escape)
        self.settle()

    # --- 每一種做法 ---

    def act_change_behind(self):
        """別的執行緒改一次譜庫；有時不等它做完"""
        voices, chance = self.core.view.piece(self.rows._piece.id).voices, self.chance
        part_id = chance.choice(voices).part_id if voices else ""
        change = chance.choice((
            lambda: self.core.rename_voice(part_id, chance.choice(VOICES)),
            lambda: self.core.set_headcount(part_id, Headcount(chance.randint(1, 120))),
            lambda: self.core.remove_voice(part_id) if len(voices) > 5 else None,
            lambda: self.core.add_voice(self.rows._piece.id, "", chance.choice(VOICES), part_id),
            self.core.undo, self.core.redo,
        ))

        def run():
            """這個執行緒做的"""
            try:
                change()
            except NotThere:
                pass
        other = threading.Thread(target=run)
        other.start()
        if chance.random() < 0.8:
            other.join()
        else:
            self.others.append(other)

    def act_press_slowly(self):
        """按下、背後改了什麼、再放開；一半的時候中間拖了一段。上一步打到一半的那一格有時還開著"""
        if self.open_field() is None or self.chance.random() < 0.5:
            self.put_everything_down()
        place = self.any_place()
        self.held = self.key_at(place)
        QTest.mousePress(self.rows.viewport(), Qt.LeftButton, pos=place)
        self.meanwhile()
        if self.chance.random() < 0.5:
            for _move in range(3):
                place = QPoint(place.x(), self.chance.randrange(self.rows.viewport().height()))
                self.mouse(QEvent.MouseMove, place, Qt.LeftButton)
                self.meanwhile()
                self.rows.grab()
        self.mouse(QEvent.MouseButtonRelease, place, Qt.NoButton)

    def act_type_in_a_cell(self):
        """打開一格打字；收好、不要了、接著改下一格，或放著去做別的"""
        self.put_everything_down()
        voices = [row for row in range(self.rows.count()) if self.rows.voice(self.rows.line(row).key)]
        if not voices:
            return
        row = self.chance.choice(voices)
        for _click in range(2):
            self.rows.scrollToItem(self.rows.item(row))
            place = self.rows.texts_in(row)[self.chance.choice((1, -1))].box.center().toPoint()
            self.held = self.key_at(place)
            QTest.mouseClick(self.rows.viewport(), Qt.LeftButton, pos=place)
        self.meanwhile()
        if self.open_field():
            self.type_words(self.open_field(), self.chance.choice(TYPED))
            self.meanwhile()
        if self.open_field() and self.chance.random() < 0.7:
            QTest.keyClick(self.open_field(), self.chance.choice((Qt.Key_Return, Qt.Key_Escape, Qt.Key_Tab, Qt.Key_Backtab)))

    def act_hold_alt(self):
        """按著 Alt 上下移，中間背後改了什麼、按到別的鍵"""
        self.put_everything_down()
        for _press in range(self.chance.randint(1, 5)):
            key = self.chance.choice((Qt.Key_Up, Qt.Key_Down, Qt.Key_Down, *KEYS))
            if not self.rows._carried:
                self.held = self.rows.current_key()
                if key not in (Qt.Key_Up, Qt.Key_Down):
                    continue
            self.app.sendEvent(self.rows, QKeyEvent(QEvent.KeyPress, key, Qt.AltModifier))
            self.meanwhile()
            self.rows.grab()
        self.app.sendEvent(self.rows, QKeyEvent(QEvent.KeyRelease, Qt.Key_Alt, Qt.NoModifier))

    def act_press_keys(self):
        """鍵盤走一走、收合、刪掉"""
        for _press in range(3):
            self.held = self.rows.current_key()
            if self.open_field() is None:
                QTest.keyClick(self.rows, self.chance.choice(KEYS))

    def act_choose_from_the_menu(self):
        """右鍵打開選單，背後改了什麼，再選一項"""
        self.put_everything_down()
        self.held = self.rows.current_key()
        voice = self.rows.voice(self.held)
        if voice is None:
            return
        self.rows.menu_wanted.emit(self.held, QPoint(20, 20))
        self.meanwhile()
        menu = QApplication.activePopupWidget()
        self.chance.choice([action for action in menu.actions() if action.text() and not action.menu()]).trigger()
        menu.close()

    def act_undo(self):
        """復原或重做；拿著、打到一半時也按"""
        self.chance.choice((self.window.undo, self.window.redo))()

    def act_open_another_piece(self):
        """換一首"""
        self.window.findChild(CatalogPage).open_piece(self.chance.choice(self.core.view.pieces).id)

    def act_change_the_letters(self):
        """換字型，馬上又換回來；中間背後改了什麼。只換這個視窗的：QApplication 的連同前面測試留下的視窗一起換，很慢"""
        dressed = self.window.styleSheet()
        self.window.setStyleSheet(f"{dressed} * {{ font-size: {self.chance.choice((12, 16))}px; }}")
        self.app.processEvents()
        self.meanwhile()
        self.window.setStyleSheet(dressed)

    def act_change_the_language(self):
        """換介面語言"""
        set_locale(self.chance.choice(("zh_TW", "en")))
        self.app.sendEvent(self.window, QEvent(QEvent.LanguageChange))
        self.assertEqual(self.rows.accessibleName(), t("library.sheet"))

    def act_resize(self):
        """拉視窗"""
        self.window.setGeometry(QRect(0, 0, self.chance.randrange(900, 1400), self.chance.randrange(420, 900)))

    def act_clean_up(self):
        """Python 收一次不用的物件"""
        gc.collect()


def play(seed: int) -> None:
    """做一輪；不對時丟出 AssertionError"""
    Round.setUpClass()
    case = Round()
    case.setUp()
    try:
        case.go(seed)
    finally:
        case.doCleanups()


class TestAtRandom(unittest.TestCase):
    """平常跑的那幾輪"""

    def test_whatever_is_done_nothing_else_is_touched(self):
        for seed in range(ROUNDS):
            with self.subTest(seed=seed):
                play(seed)


if __name__ == "__main__":
    first, last = (int(each) for each in sys.argv[1:3]) if len(sys.argv) > 2 else (0, ROUNDS)
    for number in range(first, last):
        try:
            play(number)
        except AssertionError as error:
            print(f"第 {number} 輪：{str(error)[:1500]}")
    print(f"跑了 {last - first} 輪")
