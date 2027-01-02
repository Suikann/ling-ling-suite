# -*- coding: utf-8 -*-
"""
新視窗的「別處改的」：上方提示、選一個、去改、改回去、看過了，從畫面上操作（#212）
"""
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QCursor, QEnterEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QScrollArea, QWidget

from core.catalog_constants import (
    SHEET_OVERVIEW, SHEET_PARTS, SHEET_PARTS_PAGE, SHEET_PERFORMANCES, SHEET_PERFORMANCES_PAGE, SHEET_PIECES,
)
from core.catalog_errors import CatalogErrorKind
from core.catalog_rows import numbered_records
from core.piece_info import InfoField
from core.preset_sheets import PRESET_SHEETS
from core.score_edits import remove_row
from services.catalog_core import CatalogCore
from services.google_link import Remote
from tests.page_layout import layout_problems, out_of_keyboard_reach, panel_problems, wider_letters
from tests.synthetic_pdfs import numbered_pdf
from tests.test_google_window import GoogleWindowTestCase
from ui.app import look
from ui.app.parts import Field, PushButton, ShortText
from ui.app.status_panel import StatusPanel
from ui.app.window import AppWindow, Place


class ElsewhereWindowTestCase(GoogleWindowTestCase):
    """登入好、選好譜庫的視窗；另一台電腦連著同一個譜庫，時間由同一個時鐘撥"""

    def start(self) -> AppWindow:
        """打開，原本就有的那一格看不懂的先看過；視窗是作用中的，按過的按鈕才真的有焦點，不看當下哪個視窗搶到。滑鼠先移到角落，不看上一個測試
        停在哪裡"""
        self.window = self.signed_in_window()
        self.activate(self.window)
        self.point_at(QPoint(1, 1))
        self.core.mark_seen()
        self.app.processEvents()
        return self.window

    @property
    def core(self) -> CatalogCore:
        """這台電腦的譜庫"""
        return self.catalogs.core

    @property
    def sheets(self):
        """Google 上的譜庫目錄"""
        return self.google.spreadsheets[self.released.spreadsheet]

    def other_computer(self) -> CatalogCore:
        """另一台電腦，讀完、抄完"""
        core = CatalogCore(
            os.path.join(os.path.dirname(self.catalog), "..", "那台"), self.files, "zh_TW",
            Remote(self.connect, self.jobs), device="那台",
        )
        core.start()
        self.pass_time(60)
        return core

    def connect(self):
        """另一台電腦接上同一個譜庫"""
        from services.catalog_service import CatalogService
        return CatalogService(self.sheets.connected(), self.google.drive, sleep=self.jobs.sleep, root_folder_id=self.released.root)

    def pass_time(self, seconds: float = 70) -> None:
        """過一會兒，畫面跟上"""
        self.jobs.advance(seconds)
        self.app.processEvents()

    def piece(self, title: str) -> str:
        """一首的編號"""
        return next(entry.id for entry in self.core.view.pieces if entry.title == title)

    def edit(self, core: CatalogCore, title: str, **values: str) -> None:
        """在一台電腦上改一首的幾格：改曲目資訊的操作之後才有，先直接經它們都會走的那一個入口"""
        piece = self.piece(title)

        def plan(edits):
            """找到那一列"""
            number = next(n for n, record in numbered_records(edits.tables[SHEET_PIECES], SHEET_PIECES) if record["id"] == piece)
            for key, value in values.items():
                edits.set(SHEET_PIECES, number, key, value)
        core._change(plan)

    # --- 人在試算表上做的 ---

    def number(self, title: str, page: str = SHEET_OVERVIEW, *texts: str) -> int:
        """頁上一首（連同這幾個字）在第幾列"""
        return next(
            n for n, row in enumerate(self.sheets.rows(page), start=1)
            if any(title in cell for cell in row) and all(text in row for text in texts)
        )

    def type(self, title: str, column: str, value: str, page: str = SHEET_OVERVIEW, *texts: str) -> None:
        """在頁上一首的一格打字"""
        self.sheets.set_cell(page, self.sheets.cell_of(page, column, self.number(title, page, *texts)), value)
        self.sheets.touch()

    def remove_row(self, title: str, page: str = SHEET_OVERVIEW, *texts: str) -> None:
        """在頁上刪掉一列"""
        self.sheets.remove_row(page, self.number(title, page, *texts))
        self.sheets.touch()

    def wipe(self, sheet: str) -> None:
        """刪掉整張程式用的工作表，舊版泠靈補了一張空白的"""
        header = self.sheets.rows(sheet)[0]
        self.sheets.delete_tab(sheet)
        self.sheets.create_tab(sheet, [header])
        self.sheets.touch()

    # --- 看與按 ---

    def see(self, *words: str) -> None:
        """畫面上看得到這幾段字"""
        shown = self.words_on(self.window)
        for each in words:
            self.assertTrue(any(each in text for text in shown), f"看不到「{each}」：{shown}")

    def not_see(self, *words: str) -> None:
        """畫面上看不到這幾段字"""
        shown = self.words_on(self.window)
        for each in words:
            self.assertFalse(any(each in text for text in shown), f"還看得到「{each}」：{shown}")

    def press(self, words: str, number: int = 0) -> None:
        """看清楚了，按寫著這幾個字的第 number 顆按鈕"""
        self.pass_time(1)
        found = [b for b in self.window.findChildren(PushButton) if b.text() == words and b.isVisible()]
        self.assertGreater(len(found), number, f"沒有「{words}」")
        QTest.mouseClick(found[number], Qt.LeftButton)
        self.app.processEvents()

    # --- 滑鼠真的按在一個地方，不管那裡現在是哪一顆 ---

    def button_beside(self, words: str, *beside: str) -> PushButton:
        """寫著這幾個字、同一列看得到 beside 那幾段字的按鈕"""
        for button in self.window._elsewhere.findChildren(PushButton):
            if button.isVisible() and button.text() == words:
                row = self.words_in_row(button)
                if all(any(each in text for text in row) for each in beside):
                    return button
        raise AssertionError(f"{beside} 那一列沒有「{words}」")

    def words_in_row(self, button: PushButton) -> list:
        """跟這顆按鈕同一排的字"""
        y = self.place_of(button).y()
        labels = [each for each in self.window._elsewhere.findChildren(QLabel) if each.isVisible()]
        return [
            each.text() for each in labels
            if each.mapTo(self.window, QPoint(0, 0)).y() <= y <= each.mapTo(self.window, QPoint(0, each.height())).y()
        ]

    def place_of(self, widget: QWidget) -> QPoint:
        """正中間在視窗的哪裡"""
        return widget.mapTo(self.window, widget.rect().center())

    def point_at(self, place: QPoint) -> None:
        """滑鼠移到視窗的這個地方，系統的游標也真的在那裡。只送給視窗的話，游標還在同一個行程上一個測試最後的地方：滑鼠底下的那一顆藏起來時，
        Qt 問的是游標在哪裡，會以為滑鼠已經不在清單上"""
        QCursor.setPos(self.window.mapToGlobal(place))
        QTest.mouseMove(self.window.windowHandle(), place)

    def hit(self, place: QPoint) -> None:
        """在視窗的這個地方按一下，中間過得了事件"""
        handle = self.window.windowHandle()
        self.point_at(place)
        QTest.mousePress(handle, Qt.LeftButton, Qt.NoModifier, place)
        QTest.qWait(1)
        QTest.mouseRelease(handle, Qt.LeftButton, Qt.NoModifier, place)
        QTest.qWait(1)

    def key(self, key: Qt.Key) -> None:
        """按一下鍵盤"""
        QTest.keyClick(self.window.windowHandle(), key)
        QTest.qWait(1)

    def look_aside(self) -> None:
        """滑鼠與焦點都離開清單，做好、留在原地的那幾列收走"""
        self.window._elsewhere._done.setFocus()
        self.point_at(QPoint(20, 400))
        QTest.qWait(20)

    def look_now(self) -> None:
        """背後馬上看別處有沒有改，時鐘沒有走"""
        self.core.look()
        self.finish_jobs()

    def leave_on_drive(self, title: str) -> str:
        """放上總譜、剛傳到 Drive 人就換掉它，這台接著復原、又放了一份：說不出是哪一份的，留在 Drive 上。回傳檔名"""
        piece, parts = self.core.view.piece(self.piece(title)), self.core._state.rows[SHEET_PARTS]
        paths = [numbered_pdf(os.path.join(self.outside, f"{name}.pdf"), name) for name in ("first", "theirs", "again")]
        part_id = self.core.put_score(piece.id, "", "", paths[0])
        self.assertNotIn(part_id, parts)
        self.jobs.finish()
        file_id = self.core._state.rows[SHEET_PARTS][part_id]["drive_file_id"]
        with open(paths[1], "rb") as f:
            self.google.drive.set_content(file_id, f.read())
        self.core.undo()
        self.core.put_score(piece.id, "", "", paths[2])
        self.pass_time(30)
        return self.google.drive.file(file_id).name

    def clash(self, there: CatalogCore, *titles: str) -> None:
        """兩台電腦把這幾首的備註改成不同的"""
        for title in titles:
            self.edit(there, title, notes=f"那台打的{title}")
        self.pass_time(10)
        for title in titles:
            self.edit(self.core, title, notes=f"這台打的{title}")
        self.pass_time(10)

    def notes(self) -> dict:
        """這台電腦上每一首的備註"""
        rows = [record for _n, record in numbered_records(self.core._state.tables()[SHEET_PIECES], SHEET_PIECES)]
        return {row["title"]: row["notes"] for row in rows}

    def go_elsewhere(self) -> None:
        """到「別處改的」，看清楚了；滑鼠與鍵盤都在這個視窗"""
        self.pass_time()
        self.activate(self.window)
        aside = QPointF(20, 400)
        QApplication.sendEvent(self.window.windowHandle(), QEnterEvent(aside, aside, aside))  # 離螢幕的視窗不會自己說滑鼠進來了
        self.window._open_elsewhere()
        self.pass_time(1)


class TestFromTheNotice(ElsewhereWindowTestCase):
    """從上方提示進去，做完離開"""

    def test_what_was_typed_in_the_spreadsheet_can_be_changed_back(self):
        self.start()
        self.type("望春風", "難度", "中等")
        self.pass_time()
        self.see("有人在 Google 試算表上改了 1 處")
        self.press("看改了什麼")
        self.see("別處改的", "在 Google 試算表上改的，已經收進來", "望春風", "難度　空白 → 中等")
        self.not_see("有人在 Google 試算表上改了 1 處")
        self.assertTrue(self.button(self.window, "譜庫").isChecked())
        self.press("改回去")
        self.see("「望春風」的難度改回去了", "別處沒有改什麼" if self.core.elsewhere.is_empty else "看不懂，沒有收進來")
        self.assertTrue(self.button_beside("改回去了", "難度　空白 → 中等"), "還看著的時候留在原地")
        self.look_aside()
        self.not_see("難度　空白 → 中等")
        self.press("復原", 0)
        self.see("難度　空白 → 中等")
        self.press("改回去")
        self.pass_time()
        row = self.sheets.rows(SHEET_OVERVIEW)[self.number("望春風") - 1]
        self.assertNotIn("中等", row)

    def test_done_puts_the_notice_away_and_leaves_what_is_not_chosen(self):
        self.start()
        there = self.other_computer()
        self.edit(there, "望春風", notes="那台打的")
        self.pass_time(10)
        self.edit(self.core, "望春風", notes="這台打的")
        self.pass_time()
        self.see("兩台電腦改到同一格，要選一個")
        self.press("看改了什麼")
        self.see("兩邊改得不一樣，選一個", "備註", "這台電腦，", "另一台電腦，", "這台打的", "那台打的", "現在用的")
        self.press("看過了")
        self.not_see("兩台電腦改到同一格，要選一個", "別處改的")
        self.pass_time(600)
        self.not_see("兩台電腦改到同一格，要選一個")
        panel = self.open_panel(self.window, "有要選的")
        self.assertIn("還有 1 處要選", self.words_on(panel))
        self.click(panel, "去選")
        self.press("改用這個")
        self.see("「望春風」改用別處的")
        self.pass_time()
        self.assertTrue(self.button_there(self.window, "已上傳"))
        self.press("看過了")
        self.assertEqual(self.core.elsewhere.to_choose, ())

    def test_leaving_without_done_says_it_again_and_dismissing_waits_for_something_new(self):
        self.start()
        self.type("望春風", "難度", "中等")
        self.pass_time()
        self.press("看改了什麼")
        self.click(self.window, "設定")
        self.see("有人在 Google 試算表上改了 1 處")
        self.press("先不理")
        self.not_see("有人在 Google 試算表上改了")
        self.click(self.window, "譜庫")
        self.pass_time(300)
        self.not_see("有人在 Google 試算表上改了")
        self.type("望春風", "曲種", "獨奏曲")
        self.pass_time()
        self.see("有人在 Google 試算表上改了 2 處")

    def test_a_sign_in_that_expired_is_said_above_it(self):
        self.start()
        self.type("望春風", "難度", "中等")
        self.pass_time()
        self.google.fail_next(CatalogErrorKind.SIGN_IN, times=50)
        self.pass_time()
        shown = sorted(
            (each for each in self.window.findChildren(QLabel) if each.isVisible() and ("過期" in each.text() or "試算表上改了" in each.text())),
            key=lambda each: each.mapToGlobal(each.rect().topLeft()).y(),
        )
        self.assertEqual([each.text() for each in shown], ["Google 登入過期了，改的先存在這台電腦", "有人在 Google 試算表上改了 1 處"])


    def test_the_notice_says_where_it_was_changed(self):
        self.start()
        self.type("花好月圓", "難度", "中等", SHEET_OVERVIEW, "人民音樂版")
        self.type("花好月圓", "難度", "困難", SHEET_OVERVIEW, "社團製譜")
        self.pass_time()
        self.see("試算表上有幾列填得不一樣，要選一個")
        self.not_see("兩台電腦")
        self.press("看改了什麼")
        self.see("譜庫現在的", "3", "人民音樂版", "社團製譜")
        self.press("選這個")
        self.see("「花好月圓」照選的改了")
        self.press("看過了")
        self.edit(self.core, "望春風", difficulty_level="困難")
        self.type("望春風", "難度", "中等")
        self.pass_time()
        self.see("試算表跟這台電腦改到同一格，要選一個")

    def test_what_was_undone_after_it_was_seen_is_shown(self):
        self.start()
        self.type("望春風", "難度", "中等")
        self.go_elsewhere()
        self.press("改回去")
        self.press("看過了")
        self.not_see("別處改的")
        self.window.undo()
        self.app.processEvents()
        self.see("別處改的", "剛復原的，現在又是這樣", "望春風", "難度　空白 → 中等")
        self.press("改回去")
        self.see("「望春風」的難度改回去了")

    def test_a_put_back_row_is_said_and_undo_does_not_pretend_to_undo_it(self):
        self.start()
        self.edit(self.core, "四季", notes="更早打的")
        self.remove_row("望春風")
        self.go_elsewhere()
        self.press("放回")
        self.see("「望春風」放回試算表了")
        self.window.undo()
        self.app.processEvents()
        self.see("剛剛做的那件事不能復原")
        self.assertEqual(self.notes()["四季"], "更早打的")
        self.press("復原更早的")
        self.assertEqual(self.notes()["四季"], "")
        self.window.redo()
        self.window.undo()
        self.assertEqual(self.notes()["四季"], "", "說過一次就照常")


class TestNothingUnseenIsChosen(ElsewhereWindowTestCase):
    """連按、背後換了內容、焦點跳動，都不會做到人沒看過的選擇"""

    def test_a_double_click_on_a_choice_makes_one_choice(self):
        self.start()
        self.clash(self.other_computer(), "四季", "花好月圓", "望春風")
        self.go_elsewhere()
        first = self.core.elsewhere.to_choose[0].title
        place = self.place_of(self.button_beside("改用這個"))
        self.hit(place)
        self.hit(place)
        used = [title for title, notes in self.notes().items() if notes.startswith("那台打的")]
        self.assertEqual((used, len(self.core.elsewhere.to_choose)), ([first], 2))
        self.assertTrue(self.button_beside("選好了", first))

    def test_a_double_click_removes_one_piece(self):
        self.start()
        for title in ("四季", "望春風"):
            self.remove_row(title)
        self.go_elsewhere()
        before = len(self.core.view.pieces)
        place = self.place_of(self.button_beside("從譜庫移除"))
        for _time in range(3):
            self.hit(place)
        self.assertEqual((len(self.core.view.pieces), len(self.core.elsewhere.to_choose)), (before - 1, 1))

    def test_even_when_nothing_says_the_pointer_is_there(self):
        """觸控、視窗還沒到最前面時，看不出滑鼠在清單上：做好的那一列馬上收走，別列補上來，那一列也還按不得"""
        self.start()
        self.clash(self.other_computer(), "四季", "花好月圓", "望春風")
        self.pass_time()
        self.window._open_elsewhere()
        self.pass_time(1)
        place = self.place_of(self.button_beside("改用這個"))
        self.hit(place)
        self.hit(place)
        self.assertEqual(len(self.core.elsewhere.to_choose), 2)

    def test_a_double_press_changes_one_thing_back_by_mouse_and_by_keyboard(self):
        self.start()
        for title in ("四季", "花好月圓", "望春風"):
            self.type(title, "備註", f"表上打的{title}")
        self.go_elsewhere()
        place = self.place_of(self.button_beside("改回去"))
        self.hit(place)
        self.hit(place)
        self.assertEqual(len(self.core.elsewhere.on_sheet), 2)
        self.assertTrue(self.button_beside("改回去了"))
        self.button_beside("改回去").setFocus(Qt.TabFocusReason)
        self.pass_time(1)
        for key in (Qt.Key_Return, Qt.Key_Return, Qt.Key_Space):
            self.key(key)
        self.assertEqual(len(self.core.elsewhere.on_sheet), 1)

    def test_the_keyboard_goes_on_without_waiting_when_rows_only_move_up(self):
        """做好的那一列收走，下面的往上移：焦點跟著自己那一列，沒有人沒看過的，馬上按得下去"""
        self.start()
        self.clash(self.other_computer(), "四季", "花好月圓", "望春風")
        self.go_elsewhere()
        self.window._elsewhere._done.setFocus(Qt.TabFocusReason)
        self.key(Qt.Key_Tab)
        for left in (2, 1, 0):
            self.key(Qt.Key_Space)
            self.assertEqual(len(self.core.elsewhere.to_choose), left)
            self.key(Qt.Key_Tab)
            QTest.qWait(20)

    def test_leaving_right_after_a_choice_is_not_ignored(self):
        """選好、焦點到「看過了」：做好的那一列收走、下面的往上移，沒有新的，按了就算；滑鼠與鍵盤都是"""
        for by_mouse in (True, False):
            with self.subTest(by_mouse=by_mouse):
                self.doCleanups()
                self.setUp()
                self.start()
                self.type("望春風", "難度", "中等")
                self.clash(self.other_computer(), "四季")
                self.go_elsewhere()
                self.hit(self.place_of(self.button_beside("改用這個")))
                self.look_aside()
                self.assertFalse(self.button_there(self.window, "選好了"))
                if by_mouse:
                    self.hit(self.place_of(self.window._elsewhere._done))
                else:
                    self.key(Qt.Key_Space)
                self.assertFalse(self.window._elsewhere.isVisible())

    def test_a_double_click_on_the_first_button_does_not_press_what_replaces_it(self):
        self.start()
        self.type("四季", "時長", "很久很久")
        self.go_elsewhere()
        place = self.place_of(self.button_beside("去改", "很久很久"))
        self.hit(place)
        self.hit(place)
        self.assertEqual([each.text() for each in self.fields()], ["很久很久"], "連按兩下照樣是在改")

    def fields(self) -> list:
        """看得到的欄位"""
        return [each for each in self.window._elsewhere.findChildren(Field) if each.isVisible()]

    def test_the_focus_stays_with_its_row_when_something_comes_in_above(self):
        self.start()
        there = self.other_computer()
        self.type("望春風", "難度", "中等")
        self.go_elsewhere()
        button = self.button_beside("改回去", "難度")
        button.setFocus(Qt.TabFocusReason)
        self.clash(there, "四季")
        self.see("兩邊改得不一樣，選一個")
        self.assertIs(QApplication.focusWidget(), button)
        self.pass_time(1)
        self.key(Qt.Key_Space)
        self.assertEqual((len(self.core.elsewhere.to_choose), self.core.elsewhere.on_sheet), (1, ()))

    def test_what_just_came_in_or_moved_cannot_be_pressed_yet(self):
        self.start()
        there = self.other_computer()
        self.type("望春風", "備註", "表上打的")
        self.go_elsewhere()
        place = self.place_of(self.button_beside("改回去"))
        self.edit(there, "花好月圓", notes="那台")
        self.pass_time(10)
        self.edit(self.core, "花好月圓", notes="這台")
        self.look_now()
        self.see("兩邊改得不一樣，選一個")
        for button in ("改用這個", "改回去"):
            self.hit(self.place_of(self.button_beside(button)))
        self.hit(place)
        self.window._elsewhere._done.setFocus()
        self.key(Qt.Key_Space)
        self.see("別處改的")
        self.assertEqual((len(self.core.elsewhere.to_choose), len(self.core.elsewhere.on_sheet)), (1, 1))
        self.pass_time(1)
        self.hit(self.place_of(self.button_beside("改用這個")))
        self.assertEqual(self.core.elsewhere.to_choose, ())

    def test_a_row_that_goes_away_behind_the_pointer_stays_until_the_pointer_leaves(self):
        self.start()
        there = self.other_computer()
        self.clash(there, "四季", "花好月圓", "望春風")
        self.go_elsewhere()
        first, second = (each.title for each in self.core.elsewhere.to_choose[:2])
        place = self.place_of(self.button_beside("改用這個", f"那台打的{first}"))
        self.point_at(place)
        QTest.qWait(1)
        self.edit(there, first, notes=f"這台打的{first}")  # 那台改成一樣的，不必選了
        self.pass_time()
        self.assertTrue(self.button_beside("已經變了", f"這台打的{first}"))
        self.assertEqual([str(each.title) for each in self.core.elsewhere.to_choose][0], second)
        self.pass_time(1)
        self.hit(place)
        self.assertEqual(len(self.core.elsewhere.to_choose), 2)
        self.look_aside()
        self.assertFalse(self.button_there(self.window, "已經變了"))
        self.not_see(f"那台打的{first}")

    def test_what_came_in_when_leaving_is_not_seen(self):
        self.start()
        self.type("望春風", "難度", "中等")
        self.go_elsewhere()
        self.window.blockSignals(True)  # 收進了，畫面還沒收到通知
        self.type("四季", "難度", "簡單")
        self.look_now()
        self.window.blockSignals(False)
        self.press("看過了")
        self.see("有人在 Google 試算表上改了 1 處")
        self.press("看改了什麼")
        self.see("四季")
        self.not_see("空白 → 中等")

    def test_what_came_in_while_it_was_held_down_is_not_seen(self):
        """按著「看過了」的時候又收進一處，放開之後那一處還沒看過；滑鼠與空白鍵都是"""
        for by_mouse in (True, False):
            with self.subTest(by_mouse=by_mouse):
                self.doCleanups()
                self.setUp()
                self.start()
                self.type("望春風", "難度", "中等")
                self.go_elsewhere()
                handle, place = self.window.windowHandle(), self.place_of(self.window._elsewhere._done)
                self.window._elsewhere._done.setFocus()
                if by_mouse:
                    QTest.mousePress(handle, Qt.LeftButton, Qt.NoModifier, place)
                else:
                    QTest.keyPress(handle, Qt.Key_Space)
                self.type("四季", "難度", "簡單")
                self.look_now()
                QTest.qWait(1)
                if by_mouse:
                    QTest.mouseRelease(handle, Qt.LeftButton, Qt.NoModifier, place)
                else:
                    QTest.keyRelease(handle, Qt.Key_Space)
                QTest.qWait(1)
                self.see("有人在 Google 試算表上改了 1 處")
                self.press("看改了什麼")
                self.see("四季")
                self.not_see("空白 → 中等")


class TestNothingMovesAway(ElsewhereWindowTestCase):
    """做一項、背後收進別的，都只動有變的那幾列"""

    def many(self, count: int) -> None:
        """譜庫裡多了這麼多首，看過了"""
        for number in range(count):
            self.sheets.type_cells(SHEET_OVERVIEW, 曲名=f"民歌{number + 1:02}")
        self.sheets.touch()
        self.pass_time()
        self.core.mark_seen()

    def bar(self):
        """捲軸"""
        return self.window._elsewhere.findChild(QScrollArea).verticalScrollBar()

    def test_one_more_or_one_less_does_not_close_what_is_shown_one_by_one(self):
        self.start()
        self.many(8)
        for number in range(8):
            self.type(f"民歌{number + 1:02}", "備註", f"第 {number + 1} 冊")
        self.go_elsewhere()
        self.press("分開看")
        self.pass_time(1)
        self.hit(self.place_of(self.button_beside("改回去", "民歌03", "第 3 冊")))
        self.see("第 8 冊", "7 首的備註")
        self.type("望春風", "備註", "又一首")
        self.pass_time()
        self.see("第 8 冊", "又一首", "8 首的備註")
        self.press("收起來")
        self.not_see("第 8 冊")
        self.press("改回去")
        self.see("8 首的備註改回去了")
        notes = self.notes()
        self.assertEqual({notes[title] for title in ("望春風", *(f"民歌{number:02}" for number in range(1, 9)))}, {""})

    def test_a_group_shown_one_by_one_stays_together_down_to_the_last(self):
        """拆開之後一項一項改回去，少到不必併了也照樣是一組：下一列馬上按得下去、樣子不變，寫的幾首跟著少"""
        self.start()
        self.many(6)
        for number in range(6):
            self.type(f"民歌{number + 1:02}", "備註", f"第 {number + 1} 冊")
        self.go_elsewhere()
        self.press("分開看")
        self.pass_time(1)
        places = [self.place_of(self.button_beside("改回去", f"第 {number} 冊")) for number in range(1, 7)]
        title = self.title_beside("第 6 冊")
        for left, place in zip((5, 4, 3, 2), places):
            self.hit(place)  # 時鐘沒有走
            self.see(f"{left} 首的備註")
            self.not_see(f"{left + 1} 首的備註", "已經變了")
        self.assertIs(self.title_beside("第 6 冊"), title, "沒有重畫")

    def test_the_other_rows_stay_pressable_when_the_computer_is_busy(self):
        """電腦忙時，上一次的排版還沒輪到就又按了一下：別列沒有移位，下一列照樣馬上按得下去"""
        self.start()
        self.many(6)
        for number in range(6):
            self.type(f"民歌{number + 1:02}", "備註", f"第 {number + 1} 冊")
        self.go_elsewhere()
        self.press("分開看")
        self.pass_time(1)
        cards = self.window._elsewhere._cards
        for number in range(1, 5):
            button, *others = [self.button_beside("改回去", f"第 {each} 冊") for each in range(number, 7)]
            self.point_at(self.place_of(button))
            QTest.qWait(1)
            places = [self.place_of(each) for each in others]
            for each in (cards, *cards.findChildren(QWidget)):
                if each.layout() is not None:
                    each.layout().invalidate()  # 外面的先排進去等，裡面的排在後面
            QTest.mouseClick(button, Qt.LeftButton)  # 時鐘沒有走，中間也不處理別的
            self.assertEqual([self.place_of(each) for each in others], places)
            self.see(f"{6 - number} 首的備註")

    def test_a_group_that_got_small_is_listed_apart_the_next_time(self):
        self.start()
        self.many(6)
        for number in range(6):
            self.type(f"民歌{number + 1:02}", "備註", f"第 {number + 1} 冊")
        self.go_elsewhere()
        self.press("分開看")
        for number in (1, 2, 3):
            self.pass_time(1)
            self.hit(self.place_of(self.button_beside("改回去", f"第 {number} 冊")))
        self.see("3 首的備註")
        self.look_aside()
        self.window.go(Place.PERFORMANCES)
        self.window._open_elsewhere()
        self.app.processEvents()
        self.not_see("3 首的備註")
        self.see("第 4 冊", "第 5 冊", "第 6 冊")

    def test_changing_back_the_last_one_finishes_the_group_too(self):
        self.start()
        self.many(5)
        for number in range(5):
            self.type(f"民歌{number + 1:02}", "備註", f"第 {number + 1} 冊")
        self.go_elsewhere()
        self.press("分開看")
        self.pass_time(1)
        for place in [self.place_of(self.button_beside("改回去", f"第 {number} 冊")) for number in range(1, 6)]:
            self.hit(place)
        self.assertEqual(self.core.elsewhere.on_sheet, ())
        self.assertTrue(self.button_beside("改回去了", "1 首的備註"))
        self.not_see("已經變了")

    def title_beside(self, words: str) -> QLabel:
        """看得到 words 的那一排最左邊的字：曲名"""
        button = self.button_beside("改回去", words)
        y = self.place_of(button).y()
        labels = [
            each for each in self.window._elsewhere.findChildren(ShortText)
            if each.isVisible() and each.mapTo(self.window, QPoint(0, 0)).y() <= y <= each.mapTo(self.window, QPoint(0, each.height())).y()
        ]
        return min(labels, key=lambda each: self.place_of(each).x())

    def test_what_became_of_a_row_is_written_in_one_line_with_the_others(self):
        """併成一項的有兩顆按鈕，背後變了時寫在最右邊那一顆的位置，跟別列的「改回去了」對齊"""
        self.start()
        self.many(5)
        for number in range(5):
            self.type(f"民歌{number + 1:02}", "備註", f"第 {number + 1} 冊")
        self.type("望春風", "難度", "中等")
        self.go_elsewhere()
        self.hit(self.place_of(self.button_beside("改回去", "難度")))
        self.point_at(self.place_of(self.button_beside("分開看")))
        QTest.qWait(1)
        for number in range(5):
            self.type(f"民歌{number + 1:02}", "備註", "")
        self.look_now()
        QTest.qWait(1)  # 要收走的這時就收走了
        gone, done = self.button_beside("已經變了"), self.button_beside("改回去了")
        self.assertEqual(self.place_of(gone).x(), self.place_of(done).x())

    def test_the_other_rows_are_not_drawn_again_and_the_page_does_not_scroll(self):
        self.start()
        self.many(30)
        for number in range(30):
            self.type(f"民歌{number + 1:02}", "備註", f"第 {number + 1} 冊")
        self.go_elsewhere()
        self.press("分開看")
        self.bar().setValue(400)
        QTest.qWait(1)
        self.pass_time(1)
        others = [self.button_beside("改回去", f"民歌{number}") for number in (12, 16, 18)]
        places = [self.place_of(each) for each in others]
        self.hit(self.place_of(self.button_beside("改回去", "民歌14")))
        self.type("望春風", "難度", "中等")
        self.pass_time()
        self.assertTrue(all(each.isVisible() for each in others))
        self.assertEqual([self.place_of(each) for each in others], places)
        self.point_at(QPoint(20, 400))
        self.clash(self.other_computer(), "四季")  # 上面多出一張卡片
        self.see("兩邊改得不一樣，選一個")
        self.assertEqual([self.place_of(each) for each in others][1:], places[1:])

    def test_what_is_half_typed_is_still_there(self):
        self.start()
        self.type("四季", "樂譜", "https://drive.google.com/drive/folders/nobody-can-see-this-folder")
        self.type("望春風", "人數", "兩三個", SHEET_PARTS_PAGE, "梆笛")
        self.go_elsewhere()
        link, = [each for each in self.window._elsewhere.findChildren(Field) if each.isVisible()]
        self.type_words(link, "https://drive.google.com/drive/folders/1AbCd")
        self.pass_time(1)
        self.hit(self.place_of(self.button_beside("去改", "兩三個")))
        count, = [each for each in self.window._elsewhere.findChildren(Field) if each.isVisible() and each is not link]
        self.assertIs(QApplication.focusWidget(), count)
        self.type_words(count, "2-")

        def typed() -> set:
            """每個欄位現在的字"""
            return {each.text() for each in self.window._elsewhere.findChildren(Field) if each.isVisible()}
        expected = {"https://drive.google.com/drive/folders/1AbCd", "2-"}
        self.type("望春風", "難度", "中等")
        self.pass_time()
        self.see("難度　空白 → 中等")
        self.assertEqual(typed(), expected)
        self.assertIs(QApplication.focusWidget(), count, "背後收進別的，還在原本的欄位打字")
        self.press("改回去")
        self.see("「望春風」的難度改回去了", "改回去了")
        self.assertEqual(typed(), expected, "重打的時候做別的")
        self.click(self.window, "設定")
        self.window._open_elsewhere()
        self.app.processEvents()
        self.assertEqual(typed(), expected, "換頁再回來")
        self.press("看過了")
        self.window._open_elsewhere()
        self.app.processEvents()
        self.assertEqual(typed(), expected, "看過了再回來")
        before = {each for each in self.window._elsewhere.findChildren(Field) if each.isVisible()}
        self.type("四季", "樂譜", "https://drive.google.com/drive/folders/nobody-can-see-this-one-either")
        self.pass_time()
        self.assertEqual(typed(), expected, "那一格在試算表上又換了，整列重畫")
        self.assertNotEqual({each for each in self.window._elsewhere.findChildren(Field) if each.isVisible()}, before)
        for title in ("望春風", "四季"):
            self.type(title, "曲名", f"{title}（新編）")
        self.pass_time()
        self.see("望春風（新編）", "四季（新編）")
        self.assertEqual(typed(), expected, "曲目改了名稱")

    def test_the_focus_stays_after_enter_and_escape(self):
        """每一列都試：焦點跳到下一列的話，接著按空白鍵動到的是別首"""
        self.start()
        typed = {"花好月圓": "不太長", "望春風": "很長", "四季": "很久很久"}
        for title, text in typed.items():
            self.type(title, "時長", text)
        self.go_elsewhere()
        for text in typed.values():
            with self.subTest(text=text):
                self.button_beside("去改", text).setFocus(Qt.TabFocusReason)
                self.key(Qt.Key_Return)
                self.assertIsInstance(QApplication.focusWidget(), Field)
                self.key(Qt.Key_Escape)
                self.assertIs(QApplication.focusWidget(), self.button_beside("去改", text))
                self.pass_time(1)
        self.key(Qt.Key_Return)
        self.type_words(QApplication.focusWidget(), "還是很久")
        self.key(Qt.Key_Return)
        self.assertEqual(QApplication.focusWidget().text(), "改好了")
        self.pass_time(10)
        self.assertIs(QApplication.focusWidget(), self.button_beside("去改", "還是很久"), "還是看不懂的，在原地再改")
        for title, text in typed.items():
            with self.subTest(changed=title):
                self.button_beside("去改", "還是很久" if title == "四季" else text).setFocus(Qt.TabFocusReason)
                self.type(title, "時長", f"{title}又換了")
                self.pass_time()
                self.assertIs(QApplication.focusWidget(), self.button_beside("去改", f"{title}又換了"), "背後換了內容")

    def test_the_keyboard_walks_in_the_order_things_are_shown(self):
        self.start()
        there = self.other_computer()
        self.type("望春風", "難度", "中等")
        self.go_elsewhere()
        self.clash(there, "四季")
        self.window._elsewhere._done.setFocus(Qt.TabFocusReason)
        walked = []
        for _step in range(3):
            self.key(Qt.Key_Tab)
            walked.append(QApplication.focusWidget().text())
        self.assertEqual(walked, ["留著這個", "改用這個", "改回去"] if not self.core.elsewhere.unread else ["留著這個", "改用這個", "去改"])

    def test_the_title_is_there_however_long_the_change_is(self):
        self.start()
        long = "民族管弦樂組曲《太平山下不夜城與四季變奏的交響詩》第一樂章完整版"
        self.sheets.type_cells(SHEET_OVERVIEW, 曲名=long)
        self.pass_time()
        self.core.mark_seen()
        self.type("望春風", "備註", "借給學弟妹前先問老師，" * 12)
        self.type(long, "備註", "借給學弟妹前先問老師，" * 12)
        self.go_elsewhere()
        self.window.resize(900, 700)
        self.app.processEvents()
        titles = {
            title: next(
                each for each in self.window._elsewhere.findChildren(ShortText) if each.isVisible() and each.text() == title
                and abs(self.place_of(each).y() - self.place_of(self.button_beside("改回去", title)).y()) < each.height()
            ) for title in ("望春風", long)
        }
        self.assertGreaterEqual(titles["望春風"].width(), titles["望春風"].sizeHint().width())
        self.assertGreaterEqual(titles[long].width(), look.TITLE_LEAST)


class TestNotUnderstood(ElsewhereWindowTestCase):
    """看不懂的，直接去改"""

    def test_it_is_fixed_right_there(self):
        self.start()
        self.type("望春風", "時長", "十來分鐘")
        self.pass_time()
        self.see("Google 試算表上有 1 處看不懂，沒收進來")
        self.press("看改了什麼")
        self.see("看不懂，沒有收進來", "時長打了「十來分鐘」")
        index = [each.typed for each in self.core.elsewhere.unread].index("十來分鐘")
        self.press("去改", index)
        field = QApplication.focusWidget() if isinstance(QApplication.focusWidget(), Field) else next(
            each for each in self.window.findChildren(Field) if each.isVisible()
        )
        self.assertEqual(field.text(), "十來分鐘")
        self.type("四季", "備註", "背後又收進別的")
        self.pass_time()
        self.assertTrue(field.isVisible(), "正在打字，不能換掉")
        field.selectAll()
        self.type_words(field, "10:30")
        QTest.keyClick(field, Qt.Key_Return)
        self.pass_time(5)
        self.not_see("十來分鐘")
        self.see("時長　空白 → 10:30", "備註　空白 → 背後又收進別的")
        self.assertIn("10:30", self.sheets.rows(SHEET_OVERVIEW)[self.number("望春風") - 1])

    def test_escape_leaves_it_as_it_was(self):
        self.start()
        self.type("望春風", "時長", "十來分鐘")
        self.pass_time()
        self.press("看改了什麼")
        self.press("去改")
        field = next(each for each in self.window.findChildren(Field) if each.isVisible())
        self.assertTrue(self.button_beside("改好"), "還沒做的，不跟做好之後寫的「改好了」一樣")
        QTest.keyClick(field, Qt.Key_Escape)
        self.app.processEvents()
        self.see("時長打了「十來分鐘」")
        self.assertEqual([each for each in self.window.findChildren(Field) if each.isVisible()], [])


class TestLeftOnDrive(ElsewhereWindowTestCase):
    """人在 Drive 換的譜，問不了要哪一份的"""

    def test_it_says_which_file_and_where_until_it_was_seen(self):
        self.start()
        name = self.leave_on_drive("四季")
        self.see("有人在 Drive 換了 1 份譜，沒收進來")
        self.press("看改了什麼")
        self.see("在 Drive 換的譜，沒有收進來", name, "留在 Drive 的「四季（盧亮輝）」")
        self.press("看過了")
        self.pass_time()
        self.not_see("在 Drive 換了")
        self.window._open_elsewhere()
        self.app.processEvents()
        self.not_see(name)


class TestDeletedRows(ElsewhereWindowTestCase):
    """在試算表上刪掉一列、一整張"""

    def test_one_on_a_program_still_on_huaxia_says_to_recall_it_first(self):
        self.start()
        piece = next(entry.id for entry in self.core.view.pieces if entry.title == "望春風")
        self.core.add_to_program(self.core.add_concert("夏季公演", "2027-07-17"), [(piece, "")])
        self.core._change(lambda edits: [
            edits.set(SHEET_PERFORMANCES, number, "huaxia_piece_id", "77")
            for number, row in numbered_records(edits.tables[SHEET_PERFORMANCES], SHEET_PERFORMANCES) if row["performance_date"] == ""
        ])
        self.pass_time()
        self.remove_row("望春風", SHEET_PERFORMANCES_PAGE, "夏季公演")
        self.pass_time()
        self.press("看改了什麼")
        self.press("從譜庫移除")
        self.see("還有譜在華夏上，先收回")
        self.assertEqual(len(self.core.view.concerts.played(piece)), 2)

    def test_a_deleted_row_is_put_back_or_removed(self):
        self.start()
        self.remove_row("望春風")
        self.pass_time()
        self.see("別處改的有 1 處要選")
        self.press("看改了什麼")
        self.see("要選一個", "望春風", "試算表的「曲目總覽」少了這一列", "Drive")
        self.press("從譜庫移除")
        self.see("「望春風」從譜庫移除了")
        self.assertNotIn("望春風", [entry.title for entry in self.core.view.pieces])
        self.press("復原")
        self.assertIn("望春風", [entry.title for entry in self.core.view.pieces])
        self.press("放回")
        self.pass_time(5)
        self.look_aside()
        self.not_see("試算表的「曲目總覽」少了這一列")
        self.assertTrue(self.number("望春風"))

    def test_a_piece_still_on_huaxia_is_not_removed_and_can_be_chosen_again(self):
        self.start()
        concert = self.core.add_concert("夏季公演", "2026-12-20")
        self.core.add_to_program(concert, [(self.piece("望春風"), "")])
        self.core._change(lambda edits: [
            edits.set(SHEET_PERFORMANCES, number, "huaxia_piece_id", "9f2c")
            for number, row in numbered_records(edits.tables[SHEET_PERFORMANCES], SHEET_PERFORMANCES) if row["concert_id"] == concert
        ])
        self.pass_time(10)
        self.remove_row("望春風")
        self.go_elsewhere()
        self.press("從譜庫移除")
        self.see("「夏季公演」用到這首，先從那場拿掉")
        self.assertIn("望春風", [entry.title for entry in self.core.view.pieces])
        self.press("放回")
        self.see("「望春風」放回試算表了")

    def test_a_whole_sheet_gone_is_put_back(self):
        self.start()
        self.wipe(SHEET_PERFORMANCES)
        self.pass_time()
        self.see("別處改的有 1 處要選")
        self.press("看改了什麼")
        self.see("Google 上的譜庫", "一次少了", "筆演出")
        self.press("放回去")
        self.pass_time(10)
        self.assertGreater(len(self.sheets.rows(SHEET_PERFORMANCES)), 1)
        self.assertTrue(self.button_there(self.window, "已上傳"))

    def test_without_a_network_it_says_the_choice_waits(self):
        self.start()
        self.remove_row("望春風")
        self.pass_time()
        self.press("看改了什麼")
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=500)
        self.pass_time()
        self.press("放回")
        self.see("選好了，連上 Google 就照做")
        self.google.stop_failing()
        self.pass_time(60)
        self.assertTrue(self.number("望春風"))


    def test_what_was_typed_again_offline_is_done_after_closing_and_opening(self):
        self.start()
        self.type("四季", "時長", "十來分鐘")
        self.go_elsewhere()
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=9999)
        self.pass_time()
        self.hit(self.place_of(self.button_beside("去改", "十來分鐘")))
        self.type_words(QApplication.focusWidget(), "10:00")
        self.key(Qt.Key_Return)
        self.see("改好了，連上 Google 就收進來")
        self.pass_time(5)
        self.window.close()
        self.press("現在關閉")
        self.assertFalse(self.window.isVisible())
        self.google.stop_failing()
        self.window = self.open_window()
        self.pass_time(120)
        self.assertIn("10:00", self.sheets.rows(SHEET_OVERVIEW)[self.number("四季") - 1])


class TestAPageThatStopped(ElsewhereWindowTestCase):
    """給人看的一頁停止收進"""

    def test_it_is_said_on_the_page_and_reached_from_the_panel(self):
        self.start()
        self.sheets.remove_column(SHEET_OVERVIEW, 3)
        self.sheets.touch()
        self.core.mark_seen()
        self.pass_time()
        panel = self.open_panel(self.window, "沒更新")
        self.click(panel, "看改了什麼")
        self.see("別處改的", "這幾頁停止更新", "「曲目總覽」的")


class TestComingBack(ElsewhereWindowTestCase):
    """切回視窗時看別處有沒有改"""

    def test_switching_back_looks_at_once(self):
        window = self.start()
        self.pass_time(20)
        other = QWidget()
        self.addCleanup(other.deleteLater)
        other.show()
        other.activateWindow()
        self.wait_for(lambda: not window.isActiveWindow(), "切到別的視窗")
        self.type("望春風", "難度", "中等")
        self.activate(window)
        self.finish_jobs()
        self.see("有人在 Google 試算表上改了 1 處")


class Scenes(ElsewhereWindowTestCase):
    """每一種樣子：版面量測與截圖共用"""

    __test__ = False

    def runTest(self):
        """不是測試，由 TestLayout 與截圖的腳本一個一個用"""

    def show_scene(self, name: str, width: int = 1400, language: str = "zh_TW") -> AppWindow:
        """打開，做出那個樣子，到「別處改的」（或停在看得到上方提示的譜庫）"""
        window = self.start()
        getattr(self, name)()
        if language != "zh_TW":
            window._choose_language(language)
        window.resize(width, 880)
        self.app.processEvents()
        return window

    def _open(self) -> None:
        """到那一頁"""
        self.pass_time()
        self.window._open_elsewhere()
        self.app.processEvents()

    def scene_notice(self):
        """上方提示：試算表上改了，有看不懂的"""
        self.type("望春風", "難度", "中等")
        self.type("四季", "時長", "十來分鐘")
        self.pass_time()

    def scene_notice_left(self):
        """上方提示：有人在 Drive 換了譜，沒收進來"""
        self.leave_on_drive("四季")

    def scene_choose(self):
        """要選的：兩台改到同一格、順序、整首"""
        there = self.other_computer()
        for title, key, mine, theirs in (
            ("望春風", "notes", "借給學弟妹前先問老師", "這一首借給校外之前要先問過老師，也要記在外借紀錄裡，不然之後找不到"),
            ("花好月圓", "difficulty_level", "中等", "困難"),
        ):
            self.edit(there, title, **{key: theirs})
            self.pass_time(10)
            self.edit(self.core, title, **{key: mine})
        self.type("望春風", "難度", "中等")
        self._open()

    def scene_pages(self):
        """要選的：試算表上刪掉一列、兩列填得不同、要填的，與整張不見的"""
        self.remove_row("望春風")
        self.type("花好月圓", "難度", "中等", SHEET_OVERVIEW, "人民音樂版")
        self.type("花好月圓", "難度", "困難", SHEET_OVERVIEW, "社團製譜")
        self.type("四季", "樂譜", "https://drive.google.com/drive/folders/nobody-can-see-this-folder")
        self._open()

    def scene_wiped(self):
        """整張工作表不見了"""
        self.wipe(SHEET_PARTS)
        self._open()

    def scene_not_understood(self):
        """看不懂的與收進來的"""
        self.type("望春風", "時長", "十來分鐘")
        self.type("望春風", "人數", "兩三個", SHEET_PARTS_PAGE, "梆笛")
        self.type("四季", "備註", "借給學弟妹前先問老師，上次有一份少了第三頁，補印之前先對過總譜再發下去")
        self.type("四季", "難度", "中等")
        self.sheets.type_cells(SHEET_OVERVIEW, 曲名="月兒高", 作曲家="佚名")
        self.sheets.touch()
        self._open()

    def scene_left(self):
        """留在 Drive 上、沒有收進來的，連同收進來的"""
        long = "四季裡最長的那一首一定要寫得很長才看得出來檔名放不放得下"
        piece = self.core.view.piece(self.piece("四季"))
        self.core.set_info(piece.id, "", piece.edition_id, InfoField.TITLE, long)
        self.pass_time()
        self.leave_on_drive(long)
        self.type("望春風", "難度", "中等")
        self._open()

    def scene_fixing(self):
        """正在重打一格"""
        self.scene_not_understood()
        self.press("去改")

    def scene_many(self):
        """一大批：另一台電腦加了很多首、每一首都改了同一格，拆開來看"""
        there = self.other_computer()
        for number in range(7):
            self.sheets.type_cells(SHEET_OVERVIEW, 曲名=f"民歌第 {number + 1} 首")
        self.sheets.touch()
        self.pass_time()
        self.core.mark_seen()
        for number in range(7):
            self.type(f"民歌第 {number + 1} 首", "難度", "簡單")
            self.type(f"民歌第 {number + 1} 首", "備註", f"第 {number + 1} 冊")
        self.edit(there, "望春風", genre="獨奏曲", opus="作品 12")
        self._open()
        self.press("分開看", 0)

    def scene_long(self):
        """曲名很長、改的內容很長，與併成一項而前三首的曲名都長的"""
        titles = [f"民族管弦樂組曲《太平山下不夜城與四季變奏的交響詩》第{number}樂章完整版本" for number in "一二三四五"]
        for title in titles:
            self.sheets.type_cells(SHEET_OVERVIEW, 曲名=title, 作曲家="佚名")
        self.sheets.touch()
        self.pass_time()
        self.core.mark_seen()
        for number, title in enumerate(titles):
            self.type(title, "備註", f"第 {number + 1} 冊")
        self.type(titles[0], "時長", "大概十分鐘左右，看當天的指揮決定要不要反覆")
        self.type("望春風", "備註", "借給學弟妹前先問老師，" * 12)
        self._open()

    def scene_order(self):
        """兩台都換過樂器表的順序，與一邊刪掉整首、另一邊改過"""
        there = self.other_computer()
        piece = self.piece("將軍令")
        there.use_preset(piece, "", PRESET_SHEETS[0].voices)
        self.pass_time()
        self.core.mark_seen()
        first, second, *_rest, before, _between, last = there.view.piece(piece).voices
        there.move_voice(last.part_id, before.part_id, last.section)
        self.core.move_voice(first.part_id, second.part_id, first.section)
        self.edit(there, "望春風", notes="借給學弟妹前先問老師")
        self.pass_time(10)
        spring = self.piece("望春風")
        self.core._change(lambda edits: remove_row(edits, SHEET_OVERVIEW, spring))
        self._open()

    def scene_done(self):
        """選好一處、改回去一項，還留在原地"""
        self.scene_choose()
        self.activate(self.window)
        self.press("改用這個")
        self.press("改回去")

    def scene_undone(self):
        """看過了之後又把改回去復原，連同停止更新的一頁"""
        self.type("望春風", "難度", "中等")
        self._open()
        self.press("改回去")
        self.press("看過了")
        self.window.undo()
        self.sheets.remove_column(SHEET_PERFORMANCES_PAGE, 2)
        self.sheets.touch()
        self._open()

    def scene_nothing(self):
        """什麼都沒有"""
        self._open()


SCENES = [name for name in dir(Scenes) if name.startswith("scene_")]


class TestLayout(unittest.TestCase):
    """各種樣子、各種寬度下對齊、不截字、不重疊；鍵盤碰得到每一個能按的"""

    def each_scene(self):
        """每一種樣子，中英文各一次"""
        for name in SCENES:
            for language in ("zh_TW", "en"):
                case = Scenes("runTest")
                Scenes.setUpClass()
                case.setUp()
                try:
                    yield name, language, case.show_scene(name, language=language)
                finally:
                    case.doCleanups()

    def test_it_is_tidy_at_every_width(self):
        for name, language, window in self.each_scene():
            with self.subTest(name=name, language=language):
                # 上方的提示只量它自己：底下是譜庫那一頁，按鈕本來就不跟它對齊
                self.assertEqual(layout_problems(window._notices if name.startswith("scene_notice") else window.centralWidget()), [])

    def test_every_line_starts_at_the_same_place(self):
        """曲名、哪一邊都從左邊開始；只寫曲名的那一排（少了一列的）也是"""
        for name, language, window in self.each_scene():
            with self.subTest(name=name, language=language):
                page = window._elsewhere
                first = {each.mapTo(page, QPoint(0, 0)).x(): each.text() for each in page.findChildren(ShortText) if each.isVisible()}
                self.assertLessEqual(len(first), 1, first)

    def test_the_keyboard_reaches_everything_that_can_be_pressed(self):
        for name, language, window in self.each_scene():
            with self.subTest(name=name, language=language):
                self.assertEqual(out_of_keyboard_reach(window), [])

    def test_the_way_back_is_in_the_panel(self):
        for name, language, window in self.each_scene():
            with self.subTest(name=name, language=language):
                panel = window.findChild(StatusPanel)
                self.assertEqual(self.measured(window, panel), [])
                with wider_letters(window):
                    self.assertEqual(self.measured(window, panel), [])

    @staticmethod
    def measured(window: AppWindow, panel: StatusPanel) -> list:
        """打開最左欄狀態的小面板，量它"""
        panel.open_beside(window._status)
        found = panel_problems(panel)
        QApplication.processEvents()
        panel.close()
        return found


if __name__ == "__main__":
    unittest.main()
