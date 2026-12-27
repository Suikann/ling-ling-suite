# -*- coding: utf-8 -*-
"""
切譜那一頁的測試：從主視窗匯入一份合併譜，用滑鼠與鍵盤切開、改名、丟掉、收下
"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import pymupdf
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QMenu

from core.locale import set_locale
from services.pdf_service import OpenedPdf
from tests.app_window_case import AppWindowTestCase
from tests.page_layout import layout_problems, out_of_keyboard_reach
from tests.synthetic_pdfs import HeadedPage, encrypted_pdf, headed_pdf, numbered_pdf
from ui.app.cut_sheet import CutSheet
from ui.app.window import AppWindow, Place

SHEET = "樂器表"
VOICES = ("梆笛", "高笙", "古箏", "高胡", "二胡", "中胡")


class CutWindowCase(AppWindowTestCase):
    """打開有一份合併譜的「望春風」，按「切譜」"""

    def window_with_combined(self, pages: int = 8, voices=VOICES, path: str = "", title: str = "望春風") -> AppWindow:
        """匯入好、打好樂器表的主視窗，選到合併譜"""
        folder = os.path.join(self.outside, title)
        os.makedirs(folder, exist_ok=True)
        path = path or numbered_pdf(os.path.join(folder, f"{title}-分譜.pdf"), "P", pages=pages)
        core = self.open_core()
        self.piece = core.import_piece(core.read_scores([path]).chosen())
        core.use_preset(self.piece, "", voices)
        window = self.open_window()
        self.activate(window)
        self.click_words(window, SHEET, "合併譜")
        return window

    def cutting(self, window: AppWindow) -> CutSheet:
        """按「切譜」，等到看得到每一頁"""
        self.click(window, "切譜")
        return self.opened(window)

    def opened(self, window: AppWindow) -> CutSheet:
        """切譜右邊的每一頁，等到打開"""
        sheet = window.findChild(CutSheet)
        self.wait_for(lambda: sheet._boxes, "合併譜打開")
        return sheet

    def press_page(self, sheet: CutSheet, page: int):
        """點第幾頁（從 1 起算）的中間；看不到時先捲過去"""
        if not sheet.viewport().rect().contains(sheet.page_box(page - 1).toAlignedRect()):
            sheet.go_to(page - 1)
        self.press(sheet, sheet.page_box(page - 1).center())

    def press(self, sheet: CutSheet, place: QPointF):
        """滑過去再點"""
        QTest.mouseMove(sheet.viewport(), place.toPoint())
        QTest.mouseClick(sheet.viewport(), Qt.LeftButton, pos=place.toPoint())
        self.app.processEvents()

    def name(self, sheet: CutSheet, page: int, voice: str):
        """點那一份的名稱，從選單選"""
        sheet.go_to(page - 1)
        self.app.processEvents()
        self.press(sheet, sheet.name_box(page - 1).topLeft() + QPointF(40, 10))
        menu = QApplication.activePopupWidget()
        self.assertIsInstance(menu, QMenu)
        self.pick_from_menu(next(each.text() for each in menu.actions() if each.text().split("　")[0] == voice))

    def given(self, window: AppWindow) -> dict:
        """左邊每個聲部分到哪幾頁；沒有的不列"""
        return {row[1]: row[2] for row in self.rows_of(window, SHEET) if len(row) > 2}

    def contents(self) -> dict:
        """譜庫裡每個聲部的譜寫著哪幾頁；缺譜的是空字串"""
        core, found = self.catalogs.core, {}
        for voice in core.view.piece(self.piece).voices:
            found[voice.name] = ""
            if voice.md5:
                with pymupdf.open(core.score_path(voice.md5)) as doc:
                    found[voice.name] = " ".join(page.get_text().split()[-1] for page in doc)
        return found

    def accept(self, window: AppWindow, count: int):
        """按「切好 N 份」，等它做完"""
        self.click(window, f"切好 {count} 份")
        self.wait_for(lambda: f"切好 {count} 份" in self.words_on(window), "切好")


class TestImporting(AppWindowTestCase):
    """匯入合併譜"""

    def test_the_only_long_one_is_taken_as_combined_and_splitting_is_what_to_do_next(self):
        folder = os.path.join(self.outside, "望春風")
        os.makedirs(folder)
        numbered_pdf(os.path.join(folder, "望春風-總譜.pdf"), "S", pages=12)
        numbered_pdf(os.path.join(folder, "望春風-分譜.pdf"), "P", pages=9)
        window = self.open_window()
        window._catalog.take([folder])
        self.wait_for(lambda: "匯入" in self.words_on(window), "匯入頁")
        self.assertIn("總譜　合併譜還沒切", self.words_on(window))
        self.assertEqual(self.rows_of(window, "譜"), [
            ["總", "總譜", "望春風-總譜.pdf　12 頁", "更改"], ["合", "合併譜", "望春風-分譜.pdf　9 頁", "更改"],
        ])
        self.click(window, "匯入譜庫")
        self.wait_for(lambda: "匯入了「望春風」" in self.words_on(window), "匯入")
        self.assertEqual(self.rows_of(window, SHEET), [["總", "總譜"], ["合", "合併譜", "還沒切"]])
        self.assertIn("合併譜", self.words_on(window))
        self.assertEqual(self.button(window, "切譜").property("kind"), "main")

    def test_a_file_can_be_changed_to_combined_and_back(self):
        folder = os.path.join(self.outside, "望春風")
        os.makedirs(folder)
        numbered_pdf(os.path.join(folder, "望春風-二胡.pdf"), "P", pages=3)
        window = self.open_window()
        window._catalog.take([folder])
        self.wait_for(lambda: "匯入" in self.words_on(window), "匯入頁")
        self.click_words(window, "譜", "二胡", "更改")
        self.pick_from_menu("合併譜")
        self.assertIn("沒有總譜　合併譜還沒切", self.words_on(window))
        self.click_words(window, "譜", "合併譜", "更改")
        self.pick_from_menu("分譜")
        self.assertIn("1 份分譜　沒有總譜", self.words_on(window))


class TestCutting(CutWindowCase):
    """用滑鼠切"""

    def test_a_real_order_is_cut_named_and_taken(self):
        """合併譜的順序是笛、笙、高胡、二胡、中胡，再來才是箏：兩個轉折，改兩次以內"""
        window = self.window_with_combined()
        sheet = self.cutting(window)
        for page in (2, 4, 5, 6, 8):
            self.press_page(sheet, page)
        self.assertEqual(self.given(window), {"梆笛": "1", "高笙": "2–3", "古箏": "4", "高胡": "5", "二胡": "6–7", "中胡": "8"})
        self.press_page(sheet, 4)  # 接回再切開，正在切的就是它
        self.press_page(sheet, 4)
        self.click_words(window, SHEET, "高胡")
        self.assertEqual(self.given(window), {"梆笛": "1", "高笙": "2–3", "高胡": "4", "二胡": "5", "中胡": "6–7", "古箏": "8"})
        self.accept(window, 6)
        self.assertEqual(self.contents(), {"梆笛": "1", "高笙": "2 3", "古箏": "8", "高胡": "4", "二胡": "5", "中胡": "6 7"})
        self.assertEqual([row[1] for row in self.rows_of(window, SHEET) if len(row) > 1][:3], ["總譜", "梆笛", "高笙"])
        self.assertEqual(self.catalogs.core.view.piece(self.piece).combined, ())

    def test_the_first_new_score_is_open_afterwards_and_one_press_undoes_it_all(self):
        window = self.window_with_combined()
        sheet = self.cutting(window)
        self.press_page(sheet, 3)
        self.accept(window, 2)
        self.assertIn("梆笛", self.words_on(window))
        self.assertIn(["3", "古箏", "缺"], [row[:3] for row in self.rows_of(window, SHEET)])
        self.click(window._toast, "復原")
        self.assertEqual(set(self.contents().values()), {""})
        self.assertIn(["合", "合併譜", "還沒切"], self.rows_of(window, SHEET))
        self.assertIn("合併譜", self.words_on(window))

    def test_the_page_pressed_stays_where_it_is(self):
        window = self.window_with_combined(pages=30)
        sheet = self.cutting(window)
        sheet.go_to(14)
        self.app.processEvents()
        for _time in range(2):  # 切開，再接回
            before = sheet.page_box(15).top()
            self.press(sheet, sheet.page_box(15).center())
            self.assertAlmostEqual(sheet.page_box(15).top(), before, delta=1)

    def test_a_voice_not_in_here_is_marked_and_passed_over(self):
        window = self.window_with_combined()
        sheet = self.cutting(window)
        self.press_page(sheet, 3)
        self.assertEqual(self.given(window), {"梆笛": "1–2", "高笙": "3–8"})
        self.point_at_row(window, "高笙")
        self.click_words(window, SHEET, "高笙", "這份裡沒有")
        self.leave_row(window)
        self.assertEqual(self.given(window), {"梆笛": "1–2", "高笙": "沒有", "古箏": "3–8"})
        self.point_at_row(window, "高笙")
        self.click_words(window, SHEET, "高笙", "這份裡有")
        self.leave_row(window)
        self.assertEqual(self.given(window), {"梆笛": "1–2", "高笙": "3–8"})

    def point_at_row(self, window: AppWindow, voice: str):
        """鍵盤走到那一列，看得到右邊的按鈕"""
        drawn = self.drawn_list(window, SHEET)
        drawn.setFocus(Qt.TabFocusReason)
        drawn.setProperty("tabbed", True)
        drawn.go_to(next(drawn.line(row).key for row in range(drawn.count()) if drawn.line(row).data.voice.name == voice))

    def leave_row(self, window: AppWindow):
        """不再指著哪一列"""
        self.drawn_list(window, SHEET).setProperty("tabbed", False)

    def test_a_page_thrown_away_can_be_taken_back(self):
        window = self.window_with_combined()
        sheet = self.cutting(window)
        self.press_page(sheet, 3)
        for expected in ("1", "1–2"):
            self.press(sheet, sheet.trash_box(1).center())
            self.assertEqual(self.given(window)["梆笛"], expected)
        self.press(sheet, sheet.trash_box(1).center())
        self.accept(window, 2)
        self.assertEqual(self.contents()["梆笛"], "1")

    def test_a_score_without_a_voice_is_not_taken(self):
        window = self.window_with_combined(voices=("梆笛",))
        sheet = self.cutting(window)
        self.press_page(sheet, 3)
        self.click(window, "切好 1 份")
        self.assertIn("第 3 頁還沒選聲部", self.words_on(window))
        self.name(sheet, 3, "不要")
        self.accept(window, 1)
        self.assertEqual(self.contents(), {"梆笛": "1 2"})

    def test_a_voice_typed_here_joins_the_sheet_when_taken(self):
        window = self.window_with_combined(voices=("梆笛",))
        sheet = self.cutting(window)
        self.press_page(sheet, 3)
        field = next(each for each in window.findChildren(QLineEdit) if each.accessibleName() == "切譜時新增聲部")
        self.type_words(field, "高胡")
        QTest.keyClick(field, Qt.Key_Return)
        self.assertEqual(self.given(window), {"梆笛": "1–2", "高胡": "3–8"})
        self.assertEqual(len(self.catalogs.core.view.piece(self.piece).voices), 1)
        self.accept(window, 2)
        self.assertEqual(self.contents(), {"梆笛": "1 2", "高胡": "3 4 5 6 7 8"})

    def test_cancelling_leaves_everything_as_it_was(self):
        window = self.window_with_combined()
        turns = self.catalogs.core.turns
        sheet = self.cutting(window)
        self.press_page(sheet, 3)
        self.name(sheet, 3, "二胡")
        self.click(window, "取消")
        self.assertIn(["合", "合併譜", "還沒切"], self.rows_of(window, SHEET))
        self.assertEqual((self.catalogs.core.turns, set(self.contents().values())), (turns, {""}))
        self.cutting(window)
        self.assertEqual(self.given(window), {"梆笛": "1–8"})

    def test_cutting_again_goes_on_from_the_last_cut(self):
        window = self.window_with_combined()
        sheet = self.cutting(window)
        for page in (3, 5):
            self.press_page(sheet, page)
        self.accept(window, 3)
        kept = self.catalogs.core.view.piece(self.piece).voices[0].md5
        self.click_words(window, SHEET, "古箏")
        self.assertEqual(self.button(window, "切譜").property("kind"), "plain")
        sheet = self.cutting(window)
        self.assertEqual(self.given(window), {"梆笛": "1–2", "高笙": "3–4", "古箏": "5–8"})
        self.assertEqual(self.drawn_list(window, SHEET).chosen(), self.catalogs.core.view.piece(self.piece).voices[2].part_id)
        self.press_page(sheet, 6)
        self.accept(window, 4)
        self.assertEqual(self.contents(), {"梆笛": "1 2", "高笙": "3 4", "古箏": "5", "高胡": "6 7 8", "二胡": "", "中胡": ""})
        self.assertEqual(self.catalogs.core.view.piece(self.piece).voices[0].md5, kept)

    def test_a_pdf_that_cannot_be_opened_says_why(self):
        window = self.window_with_combined()
        path = self.catalogs.core.cuts.source_path(self.catalogs.core.view.piece(self.piece).combined[0].part_id)
        encrypted_pdf(path, 72)
        self.click(window, "切譜")
        self.wait_for(lambda: "合併譜的譜打不開" in self.words_on(window) or "合併譜打不開" in self.words_on(window), "原因")
        self.assertIn("要密碼才打得開", self.words_on(window))
        self.click(window, "取消")


class TestStrips(CutWindowCase):
    """只看頁首，或看整頁"""

    def test_each_page_shows_its_first_staff_and_a_cover_does_not_confuse_it(self):
        path = headed_pdf(
            os.path.join(self.outside, "望春風-分譜.pdf"), HeadedPage(is_cover=True), HeadedPage(0.2), HeadedPage(0.4), HeadedPage(),
        )
        window = self.window_with_combined(path=path)
        sheet = self.cutting(window)
        self.wait_for(sheet.is_drawn, "畫好")
        image = sheet.viewport().grab().toImage()
        ratio = image.devicePixelRatio()
        dark = []
        for page in range(4):
            box = sheet.page_box(page)
            across = [box.left() + box.width() * part for part in (0.3, 0.4, 0.5, 0.6, 0.7)]
            rows = [y for y in range(int(box.top()) + 4, int(box.bottom()) - 4)
                    if sum(image.pixelColor(int(x * ratio), int(y * ratio)).lightness() < 170 for x in across) >= 4]
            dark.append([(y - box.top()) / box.height() for y in rows])
        for page in (1, 2):  # 五線譜在條子的下面那一段，上面看得到曲名
            self.assertGreaterEqual(len([each for each in dark[page] if each > 0.7]), 3, dark[page])
        self.assertEqual(dark[3], [])

    def test_what_is_on_screen_is_exactly_what_was_drawn(self):
        """一個像素對一個像素，不經縮放；四周的線與角落的頁碼不比"""
        path = headed_pdf(os.path.join(self.outside, "望春風-分譜.pdf"), HeadedPage(0.2), HeadedPage(0.3), HeadedPage(0.25))
        window = self.window_with_combined(path=path)
        sheet = self.cutting(window)
        self.wait_for(sheet.is_drawn, "畫好")
        image, score = sheet.viewport().grab().toImage().convertToFormat(QImage.Format_RGB888), OpenedPdf(path)
        self.addCleanup(score.close)
        for page in range(2):
            box = sheet.page_box(page)
            left, top, wide, tall = (round(each * image.devicePixelRatio()) for each in (box.left(), box.top(), box.width(), box.height()))
            drawn = score.draw_head(page, wide, tall)
            expected = QImage(drawn.pixels, wide, tall, 3 * wide, QImage.Format_RGB888)
            self.assertEqual(image.copy(left + 8, top + 8, wide - 60, tall - 40), expected.copy(8, 8, wide - 60, tall - 40))

    def test_the_whole_pages_stay_at_the_same_page(self):
        window = self.window_with_combined(pages=30)
        sheet = self.cutting(window)
        self.press_page(sheet, 17)
        tall = sheet.page_box(16).height()
        self.click(window, "看整頁")
        self.assertGreater(sheet.page_box(16).height() / sheet.page_box(16).width(), 1.3)
        self.assertTrue(sheet.viewport().rect().intersects(sheet.page_box(16).toAlignedRect()))
        self.wait_for(sheet.is_drawn, "畫好")
        self.click(window, "看整頁")
        self.assertEqual(sheet.page_box(16).height(), tall)


class TestKeyboard(CutWindowCase):
    """只用鍵盤"""

    def test_every_page_can_be_reached_cut_thrown_away_and_named(self):
        window = self.window_with_combined()
        button = self.button(window, "切譜")
        button.setFocus(Qt.TabFocusReason)
        QTest.keyClick(button, Qt.Key_Return)
        sheet = self.opened(window)
        self.assertIs(QApplication.focusWidget(), sheet)
        reached = [sheet.page]
        for _page in range(7):
            QTest.keyClick(sheet, Qt.Key_Down)
            reached.append(sheet.page)
            self.assertTrue(sheet.viewport().rect().contains(sheet.page_box(sheet.page).toAlignedRect()), sheet.page)
        self.assertEqual(reached, list(range(8)))
        QTest.keyClick(sheet, Qt.Key_Delete)
        for _page in range(5):
            QTest.keyClick(sheet, Qt.Key_Up)
        QTest.keyClick(sheet, Qt.Key_Space)
        self.assertEqual(self.given(window), {"梆笛": "1–2", "高笙": "3–7"})
        QTest.keyClick(sheet, Qt.Key_F2)
        self.pick_from_menu("二胡")
        self.assertEqual(self.given(window), {"梆笛": "1–2", "二胡": "3–7"})
        QTest.keyClick(sheet, Qt.Key_Return)
        self.assertEqual(self.given(window), {"梆笛": "1–7"})
        QTest.keyClick(sheet, Qt.Key_Return)
        drawn = self.drawn_list(window, SHEET)
        drawn.setFocus(Qt.TabFocusReason)
        QTest.keyClick(drawn, Qt.Key_Home)
        for key in (Qt.Key_Down, Qt.Key_Delete, Qt.Key_Down, Qt.Key_Down, Qt.Key_Return):
            QTest.keyClick(drawn, key)
        drawn.setProperty("tabbed", False)
        self.assertEqual(self.given(window), {"梆笛": "1–2", "高笙": "沒有", "高胡": "3–7"})
        accept = self.button(window, "切好 2 份")
        accept.setFocus(Qt.TabFocusReason)
        QTest.keyClick(accept, Qt.Key_Return)
        self.wait_for(lambda: "切好 2 份" in self.words_on(window), "切好")
        self.assertEqual({name: pages for name, pages in self.contents().items() if pages}, {"梆笛": "1 2", "高胡": "3 4 5 6 7"})

    def test_nothing_is_out_of_reach(self):
        for language in ("zh_TW", "en"):
            with self.subTest(language=language):
                self.setUp()
                window = self.window_with_combined()
                self.press_page(self.cutting(window), 3)
                set_locale(language)
                QApplication.sendEvent(window, type(self).language_change())
                self.assertEqual(out_of_keyboard_reach(window), [])

    @staticmethod
    def language_change():
        """換語言的通知"""
        from PySide6.QtCore import QEvent
        return QEvent(QEvent.LanguageChange)


class TestLeaving(CutWindowCase):
    """改到一半離開"""

    def test_going_elsewhere_and_back_goes_on_where_it_was(self):
        window = self.window_with_combined()
        sheet = self.cutting(window)
        self.press_page(sheet, 3)
        self.click(window, "演出")
        self.click(window, "譜庫")
        self.assertEqual(self.given(window), {"梆笛": "1–2", "高笙": "3–8"})
        self.click(window, "譜庫")  # 已經在譜庫：回到曲目與樂器表
        self.assertIn(["合", "合併譜", "切到一半"], self.rows_of(window, SHEET))
        self.click(window, "接著切")
        self.opened(window)
        self.assertEqual(self.given(window), {"梆笛": "1–2", "高笙": "3–8"})

    def test_closing_and_opening_again_goes_on_where_it_was(self):
        window = self.window_with_combined()
        self.press_page(self.cutting(window), 3)
        window.close()
        self.catalogs.close(5)
        window = self.open_window()
        self.activate(window)
        self.click_words(window, SHEET, "合併譜")
        self.click(window, "接著切")
        self.opened(window)
        self.assertEqual(self.given(window), {"梆笛": "1–2", "高笙": "3–8"})

    def test_looking_without_changing_is_not_half_done(self):
        window = self.window_with_combined()
        self.cutting(window)
        self.click(window, "譜庫")
        self.assertIn(["合", "合併譜", "還沒切"], self.rows_of(window, SHEET))

    def test_changes_from_elsewhere_reach_the_page(self):
        window = self.window_with_combined()
        self.press_page(self.cutting(window), 3)
        core = self.catalogs.core
        core.rename_voice(core.view.piece(self.piece).voices[0].part_id, "曲笛")
        self.app.processEvents()
        self.assertEqual(self.given(window), {"曲笛": "1–2", "高笙": "3–8"})
        added = core.add_voice(self.piece, "", "新笛", core.view.piece(self.piece).voices[0].part_id)
        self.app.processEvents()
        self.assertEqual(self.given(window), {"曲笛": "1–2", "高笙": "3–8"})  # 不會移一格
        core.remove_voice(added)
        core.undo()
        core.undo()
        core.undo()
        while core.view.piece(self.piece) is not None:
            core.undo()
        self.app.processEvents()
        self.assertIn("要切的譜已經不在了", self.words_on(window))
        self.assertFalse(window._catalog.is_cutting)


class TestUndoingHere(CutWindowCase):
    """在切譜這一頁按復原，是切法的上一下，不是譜庫的"""

    def test_undo_and_redo_go_back_and_forth_in_the_cut_only(self):
        window = self.window_with_combined()
        sheet = self.cutting(window)
        undo = self.button(window, "復原")
        self.assertFalse(undo.isEnabled())
        self.press_page(sheet, 3)
        self.name(sheet, 3, "二胡")
        self.click(window, "復原")
        self.assertEqual(self.given(window), {"梆笛": "1–2", "高笙": "3–8"})
        QTest.keyClick(sheet, Qt.Key_Z, Qt.ControlModifier)
        self.assertEqual(self.given(window), {"梆笛": "1–8"})
        self.assertFalse(undo.isEnabled())
        QTest.keyClick(sheet, Qt.Key_Z, Qt.ControlModifier)
        self.assertIn("沒有可以復原的", self.words_on(window))
        self.assertIsNotNone(self.catalogs.core.view.piece(self.piece))
        QTest.keyClick(sheet, Qt.Key_Z, Qt.ControlModifier | Qt.ShiftModifier)
        QTest.keyClick(sheet, Qt.Key_Y, Qt.ControlModifier)
        self.assertEqual(self.given(window), {"梆笛": "1–2", "二胡": "3–8"})


class TestLooks(CutWindowCase):
    """版面與快慢"""

    def test_nothing_is_cut_off_or_out_of_line(self):
        for language in ("zh_TW", "en"):
            with self.subTest(language=language):
                self.setUp()
                set_locale("zh_TW")
                window = self.window_with_combined(voices=(*VOICES, "揚琴（線譜）", "低音加鍵嗩吶"))
                self.press_page(self.cutting(window), 3)
                set_locale(language)
                QApplication.sendEvent(window, TestKeyboard.language_change())
                self.assertEqual(layout_problems(window.centralWidget()), [])

    def test_the_names_on_the_cards_are_written_in_full(self):
        window = self.window_with_combined(voices=("揚琴（線譜）", "低音加鍵嗩吶"))
        sheet = self.cutting(window)
        for page in (3, 4, 5):
            self.press_page(sheet, page)
        self.name(sheet, 4, "不要")
        for language in ("zh_TW", "en"):
            set_locale(language)
            lines = [sheet.name_lines(start) for start in (0, 2, 3, 4)]
            with self.subTest(language=language):
                self.assertEqual([line for name in lines for line in name if "…" in line], [])

    def test_a_hundred_pages_answer_at_once(self):
        window = self.window_with_combined(pages=100, voices=tuple(f"第{number}部" for number in range(1, 31)))
        sheet = self.cutting(window)
        for page in range(4, 100, 4):
            sheet.toggled.emit(page - 1)
        sheet.go_to(50)
        self.app.processEvents()
        taken = []
        for page in (53, 54, 55, 54, 53):
            start = time.perf_counter()
            self.press(sheet, sheet.page_box(page - 1).center())
            sheet.viewport().repaint()
            taken.append(time.perf_counter() - start)
        self.assertLess(min(taken), 0.25, taken)  # 平常約 15 毫秒；CI 開著 coverage 會慢好幾倍


if __name__ == "__main__":
    unittest.main()
