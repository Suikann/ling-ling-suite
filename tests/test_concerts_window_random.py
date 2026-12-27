# -*- coding: utf-8 -*-
"""
演出那一頁亂做一通：拖、慢慢按、打字改到一半、從譜庫挑、換一場、復原、換語言，背後同時有人在改同一場

每一步之後看：沒有例外；拿掉的、換先後的就是按下去的那一首，不是後來補到那裡的；手上沒有事的時候，場次清單、曲目單、這場人數與
每個欄位都跟譜庫裡的一樣。每一輪的先後由編號決定，失敗的那一輪以同一個編號重來。

平常只跑 ROUNDS 輪；改了這一頁或 ui/app/edited_rows.py 之後在本機多跑一些：

    python -X faulthandler tests/test_concerts_window_random.py 0 200
"""
import os
import random
import sys
import threading
import traceback
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from core.locale import set_locale
from core.models import Headcount
from core.voice_edits import NotThere
from tests.random_rounds import Stuck, time_limit
from tests.test_concerts_window import ConcertsWindowCase
from ui.app.program_rows import rows_in
from ui.app.rows import DrawnList
from ui.app.window import Place

# 跑幾輪（第 0 輪起），一輪幾步
ROUNDS, STEPS = 5, 60
KEYS = (Qt.Key_Up, Qt.Key_Down, Qt.Key_Home, Qt.Key_End, Qt.Key_Return, Qt.Key_Delete, Qt.Key_Escape)


class Round(ConcertsWindowCase):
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
        titles = ("神遊浯州醉金城", "春天", "望春風")
        self.window = self.open_page(("臺北場", "2027-07-17", "中山堂", titles), ("高雄場", "2027-07-24", "音樂廳", titles[1:]))
        self.activate(self.window)
        self.core, self.page = self.catalogs.core, self.window._concerts
        self.rows, self.stage = self.page._program, self.page._stage.rows
        self.rows.removing.connect(self.is_the_one)
        self.rows.moved.connect(lambda ids, _follows: self.is_the_one(ids))
        ways = [getattr(self, name) for name in sorted(dir(self)) if name.startswith("act_")]
        problems = []
        with mock.patch.object(sys, "excepthook", lambda _kind, error, trace: problems.append(f"{error!r} {traceback.extract_tb(trace)[-1]}")):
            for step in range(STEPS):
                way = self.chance.choice(ways)
                self.window.activateWindow()
                self.app.processEvents()
                way()
                QTest.qWait(1)
                self.assertFalse(problems, f"第 {step} 步 {way.__name__}：{problems}")
                self.see(f"第 {step} 步 {way.__name__}")
            for other in self.others:
                other.join()
            QTest.qWait(1)
            self.assertFalse(problems, f"做完之後：{problems}")

    # --- 看 ---

    def is_the_one(self, ids: list):
        """拿掉、換先後的就是人按下去的那一首"""
        self.assertIn(self.held, ids, f"動到別首了，手上拿著 {self.rows._carried}")

    def see(self, when: str):
        """畫得出來；手上沒有事、背後也沒有人在改時，每一塊都跟譜庫裡的一樣

        Args:
            when: 做完哪一步，不對時說
        """
        self.window.grab()
        if any(other.is_alive() for other in self.others) or self.rows.is_busy() or self.stage.is_busy():
            return
        self.app.processEvents()
        views = self.core.view.concerts
        shown = self.page._concerts.rows
        self.assertEqual([shown.line(row).key for row in range(shown.count())], [entry.id for entry in views.entries], when)
        concert = views.concert(self.page._concert_id)
        self.assertEqual(concert is None, not views.entries, when)
        if concert is None:
            return
        self.assertEqual([key.performance_id for key in self.keys() if not key.is_item], [row.id for row in concert.rows], when)
        focus = QApplication.focusWidget()
        for field, value in ((self.page._name, concert.entry.name), (self.page._venue, concert.entry.venue)):
            if field is not focus:
                self.assertEqual(field.text(), value, when)
        if self.stage.isVisible():
            stages = [views.stage(row_id) for row_id in rows_in(concert, self.page._chosen)]
            self.assertEqual(self.stage.cell_keys(), [(each.row.id, voice.part_id) for each in stages for voice in each.voices], when)

    def keys(self) -> list:
        """曲目單每一列的 key"""
        return [self.rows.line(row).key for row in range(self.rows.count())]

    # --- 手 ---

    def mouse(self, drawn: DrawnList, kind, place, held):
        """滑鼠的一個動作"""
        viewport = drawn.viewport()
        self.app.sendEvent(viewport, QMouseEvent(
            kind, QPointF(place), QPointF(viewport.mapToGlobal(place)), Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton,
            held, Qt.NoModifier,
        ))

    def any_place(self, drawn: DrawnList):
        """隨便一列的隨便一段字或圖示"""
        row = self.chance.randrange(drawn.count())
        drawn.scrollToItem(drawn.item(row))
        return self.chance.choice(drawn.texts_in(row)).box.center().toPoint()

    def press_and_let_go(self, drawn: DrawnList, moves: bool = False):
        """按下、背後可能有人在改、可能拖走、放開"""
        if not drawn.isVisible() or not drawn.count():
            return
        place = self.any_place(drawn)
        self.mouse(drawn, QEvent.MouseMove, place, Qt.NoButton)
        self.mouse(drawn, QEvent.MouseButtonPress, place, Qt.LeftButton)
        if drawn is self.rows:  # 按下去的那一刻是哪一列；打到一半的收好之後，清單可能已經不一樣了
            self.held = drawn._pressed.key.performance_id if drawn._pressed else None
        for _time in range(self.chance.randint(0, 2)):
            if self.chance.random() < 0.5:
                self.act_behind()
            if moves and drawn.count():
                place = self.any_place(drawn)
                self.mouse(drawn, QEvent.MouseMove, place, Qt.LeftButton)
            QTest.qWait(1)
        self.mouse(drawn, QEvent.MouseButtonRelease, place, Qt.NoButton)
        if self.chance.random() < 0.2:
            self.held = None
            self.mouse(drawn, QEvent.MouseButtonDblClick, place, Qt.LeftButton)
            self.mouse(drawn, QEvent.MouseButtonRelease, place, Qt.NoButton)

    # --- 人做的 ---

    def act_press_program(self):
        """在曲目單上慢慢按"""
        self.press_and_let_go(self.rows)

    def act_drag_program(self):
        """在曲目單上拖"""
        self.press_and_let_go(self.rows, moves=True)

    def act_open_concert(self):
        """換一場"""
        self.press_and_let_go(self.page._concerts.rows)

    def act_program_keys(self):
        """在曲目單上按鍵盤"""
        if not self.rows.isVisible() or not self.rows.count():
            return
        self.rows.setFocus()
        key, is_moving = self.chance.choice(KEYS), self.chance.random() < 0.4
        self.held = self.rows.current_key().performance_id if self.rows.current_key() else None
        if is_moving:
            for _time in range(self.chance.randint(1, 3)):  # 每一下連同放開 Alt：放下了，下一下可能已經是別列
                self.held = self.rows.current_key().performance_id if self.rows.current_key() else None
                QTest.keyClick(self.rows, self.chance.choice((Qt.Key_Up, Qt.Key_Down)), Qt.AltModifier)
            self.app.sendEvent(self.rows, QKeyEvent(QEvent.KeyRelease, Qt.Key_Alt, Qt.NoModifier))
        else:
            QTest.keyClick(self.rows, key)

    def act_people(self):
        """改這場人數，有的改到一半就放著"""
        if self.stage.isVisible() and self.stage.count():
            self.press_and_let_go(self.stage)
            editor = QApplication.focusWidget()
            if self.stage.is_editing() and editor is not None:
                QTest.keyClicks(editor, self.chance.choice(("0", "8", "6-8", "8-6", "")))
                if self.chance.random() < 0.7:
                    QTest.keyClick(editor, self.chance.choice((Qt.Key_Return, Qt.Key_Down, Qt.Key_Up, Qt.Key_Tab, Qt.Key_Escape)))

    def act_field(self):
        """在一個欄位裡打字，有的不按 Enter"""
        page = self.page
        field = self.chance.choice((page._name, page._venue, page._date, page._stage.conductor, page._stage.soloist))
        if field.isVisible():
            field.setFocus()
            field.selectAll()
            QTest.keyClicks(field, self.chance.choice(("20270729", "abc", "", "7/29")))
            if self.chance.random() < 0.6:
                QTest.keyClick(field, self.chance.choice((Qt.Key_Return, Qt.Key_Escape)))

    def act_disk_full(self):
        """寫不進這台電腦時打好一欄，去點別首、別場、別頁：回得到那一欄，字還在"""
        page = self.page
        field = self.chance.choice((page._name, page._venue, page._date, page._stage.conductor, page._stage.soloist))
        if not field.isVisible() or any(other.is_alive() for other in self.others):
            return
        page.save_typed()  # 之前打到一半的不在這裡看
        number = self.chance.randrange(1000)
        words = f"20{number % 50 + 31}/{number % 12 + 1:02d}/04" if field is page._date else f"stuck{number}"
        with mock.patch.object(self.core._store, "save", side_effect=OSError("disk full")):
            field.setFocus()
            field.selectAll()
            QTest.keyClicks(field, words)
            leave = self.chance.choice((self.rows, page._concerts.rows, None))
            if leave is None:
                self.window.go(self.chance.choice((Place.CATALOG, Place.SETTINGS)))
            elif leave.count():
                item = leave.item(self.chance.randrange(leave.count()))
                leave.scrollToItem(item)
                QTest.mouseClick(leave.viewport(), Qt.LeftButton, pos=leave.visualItemRect(item).center())
            for _time in range(5):  # 按完才存、存不進才回來，一件接著一件
                QTest.qWait(1)
            self.assertEqual((field.text(), field.isVisible()), (words, True), "存不進的字不見了")
        field.setFocus()
        QTest.keyClick(field, self.chance.choice((Qt.Key_Return, Qt.Key_Escape)))

    def act_pick(self):
        """從譜庫挑，加入或取消"""
        if not self.page._opened.isVisible():
            return
        self.page._start_picking()
        for _time in range(self.chance.randint(1, 3)):
            self.press_and_let_go(self.page._pick.rows)
        if self.page._pick.isVisible() and self.chance.random() < 0.7:
            self.page._pick._add() if self.chance.random() < 0.6 else self.page._pick.cancelled.emit()

    def act_new(self):
        """開一場"""
        if self.core.view.concerts.entries[3:] == ():
            self.page._create()

    def act_undo(self):
        """復原或重做"""
        self.chance.choice((self.window.undo, self.window.undo, self.window.redo))()

    def act_language(self):
        """換語言"""
        self.window._choose_language(self.chance.choice(("zh_TW", "en")))

    # --- 背後的人做的 ---

    def act_behind(self):
        """別人改了一次"""
        self.change(random.Random(self.chance.random()))

    def act_behind_in_another_thread(self):
        """同上，在別的執行緒"""
        if not any(other.is_alive() for other in self.others):
            other = threading.Thread(target=self.change, args=(random.Random(self.chance.random()),))
            self.others.append(other)
            other.start()

    def change(self, chance: random.Random):
        """隨便改一次；要改的已經不在就算了"""
        core, entries = self.core, self.core.view.concerts.entries
        concert = core.view.concerts.concert(chance.choice(entries).id) if entries else None
        if concert is None:
            core.add_concert("別人開的", "2027-09-01")
            return
        try:
            way = chance.randrange(8)
            row = chance.choice(concert.rows) if concert.rows else None
            if way == 0 or row is None:
                piece = chance.choice(core.view.pieces)
                core.add_to_program(concert.entry.id, [(piece.id, each.id) for each in piece.movements] or [(piece.id, "")])
            elif way == 1:
                core.remove_from_program([row.id])
            elif way == 2:
                core.move_in_program([row.id], chance.choice(("", concert.rows[0].id)) if row != concert.rows[0] else "")
            elif way == 3:
                core.set_credits(row.id, conductor=chance.choice(("", "客席指揮")))
            elif way == 4:
                key, values = chance.choice((("venue", ("音樂廳", "校內")), ("date", ("2028-01-01", "2026-01-01"))))
                core.set_concert(concert.entry.id, **{key: chance.choice(values)})
            elif way == 5 and len(entries) > 1:
                core.remove_concert(concert.entry.id)
            elif way == 6:
                core.remove_voice(chance.choice(core.view.piece(row.piece_id, row.movement_id).voices).part_id)
            else:
                voices = core.view.concerts.stage(row.id).voices
                core.set_stage_headcount(row.id, chance.choice(voices).part_id, chance.choice((None, Headcount(0), Headcount(5))))
        except (NotThere, IndexError, AttributeError):
            pass


def play(seed: int) -> None:
    """做一輪；不對時丟出 AssertionError，卡死時是 Stuck"""
    Round.setUpClass()
    case = Round()
    case.setUp()
    try:
        with time_limit(f"第 {seed} 輪"):
            case.go(seed)
    finally:
        case.doCleanups()
        set_locale("zh_TW")


class TestAtRandom(unittest.TestCase):
    """每一輪的先後由編號決定"""

    def test_whatever_is_done_nothing_else_is_touched(self):
        for seed in range(ROUNDS):
            with self.subTest(seed=seed):
                play(seed)


if __name__ == "__main__":
    first, last = (int(each) for each in sys.argv[1:3]) if len(sys.argv) > 2 else (0, ROUNDS)
    for number in range(first, last):
        try:
            play(number)
        except (AssertionError, Stuck) as error:
            print(f"第 {number} 輪：{str(error)[:1500]}", flush=True)
    print(f"跑了 {last - first} 輪")
