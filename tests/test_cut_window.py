# -*- coding: utf-8 -*-
"""
切譜那一頁的測試：從主視窗匯入一份合併譜，用滑鼠與鍵盤切開、改名、丟掉、收下
"""
import os
import sys
import threading
import time
import unittest
from dataclasses import replace
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import pymupdf
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QContextMenuEvent, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QLineEdit, QMenu, QWidget

from core.catalog_constants import SHEET_PARTS
from core.catalog_shared_scores import renumbered
from core.catalog_view import CatalogView
from core.constants import LOCALE_EN, LOCALE_ZH_TW
from core.locale import set_locale, t
from core.voice_edits import NotThere
from services.pdf_service import OpenedPdf, PageCutter
from tests.app_window_case import AppWindowTestCase
from tests.catalog_core_case import read_as_one
from tests.page_layout import layout_problems, out_of_keyboard_reach
from tests.synthetic_pdfs import HeadedPage, encrypted_pdf, headed_pdf, numbered_pdf
from ui.app.cut_sheet import CutSheet
from ui.app.rows import RowState
from ui.app.score_pane import ScorePane
from ui.app.window import AppWindow, Place

SHEET = "樂器表"
VOICES = ("梆笛", "高音笙", "古箏", "高胡", "二胡", "中胡")


class CutWindowCase(AppWindowTestCase):
    """打開有一份合併譜的「望春風」，按「切譜」"""

    def window_with_combined(self, pages: int = 8, voices=VOICES, path: str = "", title: str = "望春風") -> AppWindow:
        """匯入好、打好樂器表的主視窗，選到合併譜"""
        folder = os.path.join(self.outside, title)
        os.makedirs(folder, exist_ok=True)
        path = path or numbered_pdf(os.path.join(folder, f"{title}-分譜.pdf"), "P", pages=pages)
        core = self.open_core()
        self.piece = core.import_piece(read_as_one(core, [path]).chosen())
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

    def adder(self, window: AppWindow) -> QLineEdit:
        """左邊最下面新增聲部的欄位"""
        return next(each for each in window.findChildren(QLineEdit) if each.accessibleName() == "切譜時新增聲部")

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

    def voice(self, name: str) -> str:
        """樂器表上這個聲部的編號"""
        return next(each.part_id for each in self.catalogs.core.view.piece(self.piece).voices if each.name == name)

    def put_score(self, voice: str, path: str):
        """別處替這個聲部放了一份譜"""
        core, part_id = self.catalogs.core, self.voice(voice)
        md5 = core._store.keep(path).md5

        def plan(edits):
            """那一列的內容"""
            number = next(n for n, row in enumerate(edits.tables[SHEET_PARTS], start=1) if row and row[0] == part_id)
            edits.set(SHEET_PARTS, number, "md5", md5)
        core._change(plan)

    def accept(self, window: AppWindow, count: int):
        """按「切好 N 份」，等它做完：上一次切好的那句話可能還在，所以也要等切譜那一頁收起來"""
        self.click(window, f"切好 {count} 份")
        sheet = window.findChild(CutSheet)
        self.wait_for(lambda: not sheet.isVisible() and f"切好 {count} 份" in self.words_on(window), "切好")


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
        self.assertEqual(self.given(window), {"梆笛": "1", "高音笙": "2–3", "古箏": "4", "高胡": "5", "二胡": "6–7", "中胡": "8"})
        self.press_page(sheet, 4)  # 接回再切開，正在切的就是它
        self.press_page(sheet, 4)
        self.click_words(window, SHEET, "高胡")
        self.assertEqual(self.given(window), {"梆笛": "1", "高音笙": "2–3", "高胡": "4", "二胡": "5", "中胡": "6–7", "古箏": "8"})
        self.accept(window, 6)
        self.assertEqual(self.contents(), {"梆笛": "1", "高音笙": "2 3", "古箏": "8", "高胡": "4", "二胡": "5", "中胡": "6 7"})
        self.assertEqual([row[1] for row in self.rows_of(window, SHEET) if len(row) > 1][:3], ["總譜", "梆笛", "高音笙"])
        self.assertEqual(self.catalogs.core.view.piece(self.piece).combined, ())

    def test_voices_are_written_in_the_language_of_the_library(self):
        """聲部名稱選了英文：切譜時也寫英文，切好的是同一個聲部"""
        window = self.window_with_combined()
        self.catalogs.core.set_voice_language(LOCALE_EN)
        sheet = self.cutting(window)
        self.press_page(sheet, 3)
        self.assertEqual(self.given(window), {"Bangdi": "1–2", "Soprano Sheng": "3–8"})
        self.accept(window, 2)
        self.catalogs.core.set_voice_language(LOCALE_ZH_TW)
        self.assertEqual({voice: pages for voice, pages in self.contents().items() if pages}, {"梆笛": "1 2", "高音笙": "3 4 5 6 7 8"})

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
        self.assertEqual(self.given(window), {"梆笛": "1–2", "高音笙": "3–8"})
        self.point_at_row(window, "高音笙")
        self.click_words(window, SHEET, "高音笙", "這份裡沒有")
        self.leave_row(window)
        self.assertEqual(self.given(window), {"梆笛": "1–2", "高音笙": "這份裡沒有", "古箏": "3–8"})
        self.point_at_row(window, "高音笙")
        self.click_words(window, SHEET, "高音笙", "這份裡有")
        self.leave_row(window)
        self.assertEqual(self.given(window), {"梆笛": "1–2", "高音笙": "3–8"})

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
        field = self.adder(window)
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
        self.assertEqual(self.given(window), {"梆笛": "1–2", "高音笙": "3–4", "古箏": "5–8"})
        self.assertEqual(self.drawn_list(window, SHEET).chosen(), self.catalogs.core.view.piece(self.piece).voices[2].part_id)
        self.press_page(sheet, 6)
        self.accept(window, 4)
        self.assertEqual(self.contents(), {"梆笛": "1 2", "高音笙": "3 4", "古箏": "5", "高胡": "6 7 8", "二胡": "", "中胡": ""})
        self.assertEqual(self.catalogs.core.view.piece(self.piece).voices[0].md5, kept)

    def test_a_pdf_that_cannot_be_opened_says_why(self):
        window = self.window_with_combined()
        path = self.catalogs.core.cuts.source_path(self.catalogs.core.view.piece(self.piece).combined[0].part_id)
        encrypted_pdf(path, 72)
        self.click(window, "切譜")
        self.wait_for(lambda: "「望春風-分譜.pdf」打不開" in self.words_on(window), "原因")
        self.assertIn("要密碼才打得開", self.words_on(window))
        self.click(window, "取消")


class TestOtherScores(CutWindowCase):
    """已經有譜的聲部、好幾份合併譜"""

    def window_with_two(self) -> AppWindow:
        """有「管樂分譜」6 頁與「弦樂分譜」4 頁的「望春風」"""
        folder = os.path.join(self.outside, "望春風")
        os.makedirs(folder)
        numbered_pdf(os.path.join(folder, "望春風-管樂分譜.pdf"), "W", pages=6)
        numbered_pdf(os.path.join(folder, "望春風-弦樂分譜.pdf"), "X", pages=4)
        core = self.open_core()
        self.piece = core.import_piece(read_as_one(core, [folder]).chosen())
        core.use_preset(self.piece, "", ("梆笛", "高音笙", "高胡", "二胡"))
        window = self.open_window()
        self.activate(window)
        return window

    def test_two_combined_pdfs_can_be_told_apart_and_cut_without_touching_each_other(self):
        window = self.window_with_two()
        self.assertEqual([row for row in self.rows_of(window, SHEET) if row[0] == "合"], [
            ["合", "弦樂分譜", "還沒切"], ["合", "管樂分譜", "還沒切"],
        ])
        for which, page in (("管樂分譜", 4), ("合併譜", 3)):  # 只剩一份時不必寫是哪一份
            self.click_words(window, SHEET, which)
            self.assertIn("合併譜　管樂分譜" if page == 4 else "合併譜", self.words_on(window))
            sheet = self.cutting(window)
            self.assertIn("望春風-管樂分譜.pdf　6 頁" if page == 4 else "望春風-弦樂分譜.pdf　4 頁", self.words_on(window))
            self.press_page(sheet, page)
            self.accept(window, 2)
        before = self.contents()
        self.assertEqual(before, {"梆笛": "1 2 3", "高音笙": "4 5 6", "高胡": "1 2", "二胡": "3 4"})
        self.click_words(window, SHEET, "高音笙")
        sheet = self.cutting(window)
        self.press_page(sheet, 5)
        self.assertEqual(self.given(window), {"梆笛": "1–3", "高音笙": "4", "高胡": "已有譜", "二胡": "已有譜"})
        self.assertIn("選聲部", ["".join(sheet.name_lines(4))])
        self.click(window, "取消")
        self.assertEqual(self.contents(), before)

    def test_a_voice_with_a_score_is_not_the_same_as_one_marked_by_hand(self):
        """本來就有譜、泠靈先不帶到的寫「已有譜」；人標的寫「這份裡沒有」，離開再回來、關掉再開都一樣"""
        window = self.window_with_two()
        self.click_words(window, SHEET, "管樂分譜")
        self.press_page(self.cutting(window), 4)
        self.accept(window, 2)
        self.click_words(window, SHEET, "合併譜")
        self.cutting(window)
        self.mark(window, "高胡")
        expected = {"梆笛": "已有譜", "高音笙": "已有譜", "高胡": "這份裡沒有", "二胡": "1–4"}
        self.assertEqual(self.given(window), expected)
        self.click(window, "譜庫")
        self.click(window, "接著切")
        self.opened(window)
        self.assertEqual(self.given(window), expected)
        self.mark(window, "梆笛")  # 拿掉記號再標一次，就是人標的
        self.mark(window, "梆笛")
        self.assertEqual(self.given(window), {**expected, "梆笛": "這份裡沒有"})
        self.click(window, "譜庫")
        window.close()
        window = self.open_window()
        self.activate(window)
        self.click_words(window, SHEET, "合併譜")
        self.click(window, "接著切")
        self.opened(window)
        self.assertEqual(self.given(window), {**expected, "梆笛": "這份裡沒有"})
        set_locale("en")
        QApplication.sendEvent(window, TestKeyboard.language_change())
        self.assertEqual([row[2] for row in self.rows_of(window, t("library.sheet"))], ["Not here", "Has a score", "Not here", "1–4"])

    def test_a_score_changed_since_is_seen_to_stay(self):
        """高音笙切好之後換過譜：再切時留著換過的，左邊看得出 3–4 沒有放進去，份數也不算它"""
        window = self.window_with_combined()
        sheet = self.cutting(window)
        for page in (3, 5):
            self.press_page(sheet, page)
        self.accept(window, 3)
        window._toast.hide()
        self.put_score("高音笙", numbered_pdf(os.path.join(self.outside, "改過.pdf"), "N"))
        self.app.processEvents()
        self.click_words(window, SHEET, "梆笛")
        sheet = self.cutting(window)
        self.assertEqual(self.given(window), {"梆笛": "1–2", "高音笙": "留著現在的譜", "古箏": "5–8"})
        self.assertTrue(self.button(window, "切好 2 份").isEnabled())
        self.press_page(sheet, 4)  # 頁不一樣了，就會換掉
        self.assertEqual(self.given(window)["高音笙"], "換成 3")
        self.press_page(sheet, 4)
        self.press_page(sheet, 7)
        self.accept(window, 3)
        self.assertEqual({name: pages for name, pages in self.contents().items() if pages}, {
            "梆笛": "1 2", "高音笙": "1", "古箏": "5 6", "高胡": "7 8",
        })

    def mark(self, window: AppWindow, voice: str):
        """鍵盤走到那個聲部按 Delete：標成這份裡沒有，或拿掉記號"""
        drawn = self.drawn_list(window, SHEET)
        drawn.setFocus(Qt.TabFocusReason)
        drawn.go_to(next(drawn.line(row).key for row in range(drawn.count()) if drawn.line(row).data.voice.name == voice))
        QTest.keyClick(drawn, Qt.Key_Delete)
        window.findChild(CutSheet).setFocus()

    def test_what_someone_wrote_in_the_notes_is_not_a_file_name(self):
        """在試算表的備註寫了「缺第 3 頁，等管理員補印」：看得出是第幾份，那句話留在備註"""
        window = self.window_with_two()
        core, words = self.catalogs.core, "缺第 3 頁，等管理員補印"
        part_id = next(row.part_id for row in core.view.piece(self.piece).combined if row.name == "管樂分譜")

        def plan(edits):
            """那一列的備註"""
            number = next(n for n, row in enumerate(edits.tables[SHEET_PARTS], start=1) if row and row[0] == part_id)
            edits.set(SHEET_PARTS, number, "notes", words)
        core._change(plan)
        self.app.processEvents()
        names = [row[1] for row in self.rows_of(window, SHEET) if row[0] == "合"]
        self.assertEqual(sorted(names), ["1", "2"])
        self.click_words(window, SHEET, next(row.name for row in core.view.piece(self.piece).combined if row.part_id == part_id))
        self.cutting(window)
        self.assertIn("合併譜　6 頁", self.words_on(window))
        self.assertNotIn(words, "".join(self.words_on(window)))
        self.assertEqual(core._state.rows[SHEET_PARTS][part_id]["notes"], words)

    def test_what_would_be_replaced_is_written_before_it_is(self):
        window = self.window_with_two()
        self.click_words(window, SHEET, "管樂分譜")
        self.press_page(self.cutting(window), 4)
        self.accept(window, 2)
        self.click_words(window, SHEET, "合併譜")
        self.cutting(window)
        self.click_words(window, SHEET, "梆笛")
        self.assertEqual(self.given(window)["梆笛"], "換成 1–4")
        self.click(window, "切好 1 份，換掉 1 份")
        self.wait_for(lambda: "切好 1 份" in self.words_on(window), "切好")
        self.assertEqual(self.contents()["梆笛"], "1 2 3 4")


class TestDeletingTheCombinedPdf(CutWindowCase):
    """匯入錯的合併譜拿得掉"""

    def test_it_goes_with_the_trash_the_key_and_the_menu_and_comes_back(self):
        window = self.window_with_combined()

        def trash():
            """選到的那一列的垃圾桶"""
            drawn = self.drawn_list(window, SHEET)
            texts = drawn.texts_in(1)
            place = next(text.box.center().toPoint() for text in texts if text.words == "刪除合併譜")
            QTest.mouseClick(drawn.viewport(), Qt.LeftButton, pos=place)

        def key():
            """Delete"""
            QTest.keyClick(self.drawn_list(window, SHEET), Qt.Key_Delete)

        def menu():
            """選單鍵"""
            drawn = self.drawn_list(window, SHEET)
            place = drawn.visualItemRect(drawn.item(1)).center()
            QApplication.sendEvent(drawn.viewport(), QContextMenuEvent(QContextMenuEvent.Mouse, place, drawn.viewport().mapToGlobal(place)))
            self.pick_from_menu("刪除合併譜")
        for way in (trash, key, menu):
            with self.subTest(way=way.__doc__):
                self.assertEqual(self.rows_of(window, SHEET)[1], ["合", "合併譜", "還沒切"])
                way()
                self.app.processEvents()
                self.assertIn("刪除了合併譜", self.words_on(window))
                self.assertNotIn(["合", "合併譜", "還沒切"], self.rows_of(window, SHEET))
                self.click(window._toast, "復原")
                self.click_words(window, SHEET, "合併譜")


class TestAboveTheScore(CutWindowCase):
    """看譜上方的「切譜」跟「更多」，與設定裡刪掉的"""

    def settings(self, window: AppWindow) -> list:
        """設定的「刪掉和換掉的」：是什麼、在哪裡、按鈕"""
        window.go(Place.SETTINGS)
        self.app.processEvents()
        return [row[1:] for row in self.rows_of(window, "刪掉和換掉的，留 30 天")]

    def test_a_combined_pdf_can_only_be_turned_or_deleted(self):
        """沒有聲部可以留著，也不跟別份換；歪的先轉好再切"""
        window = self.window_with_combined()
        self.click(window.findChild(ScorePane), "更多")
        menu = QApplication.activePopupWidget()
        self.assertEqual([action.text() for action in menu.actions()], ["旋轉", "", "刪除合併譜"])
        self.pick_from_menu("刪除合併譜")
        self.assertIn("刪除了合併譜", self.words_on(window))
        self.assertEqual(self.catalogs.core.view.piece(self.piece).combined, ())
        self.click(window._toast, "復原")
        self.assertEqual(len(self.catalogs.core.view.piece(self.piece).combined), 1)

    def test_one_cut_elsewhere_while_the_menu_is_open_is_left_alone(self):
        window, core = self.window_with_combined(), self.catalogs.core
        self.click(window.findChild(ScorePane), "更多")
        combined, = core.view.piece(self.piece).combined
        draft = core.cuts.open(combined.part_id, 8)
        core.take_cut(replace(draft, cutting=draft.cutting.toggled(4)))
        before = self.contents()
        self.app.processEvents()
        self.pick_from_menu("刪除合併譜")
        self.assertIn("已經不在這裡了", self.words_on(window))
        self.assertEqual(self.contents(), before)

    def test_after_cutting_the_combined_pdf_is_in_the_settings_and_comes_back(self):
        window = self.window_with_combined()
        self.press_page(self.cutting(window), 3)
        self.accept(window, 2)
        before = self.contents()
        self.assertEqual(self.settings(window), [["合併譜", "望春風", "拿回來"]])
        self.click_words(window, "刪掉和換掉的，留 30 天", "合併譜", "拿回來")
        self.wait_for(lambda: "「望春風」的合併譜拿回來了" in self.words_on(window), "拿回來")
        window.go(Place.CATALOG)
        self.assertEqual(self.rows_of(window, SHEET)[1], ["合", "合併譜", "還沒切"])
        self.assertEqual(self.contents(), before)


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
        self.assertEqual(self.given(window), {"梆笛": "1–2", "高音笙": "3–7"})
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
        self.assertEqual(self.given(window), {"梆笛": "1–2", "高音笙": "這份裡沒有", "高胡": "3–7"})
        accept = self.button(window, "切好 2 份")
        accept.setFocus(Qt.TabFocusReason)
        QTest.keyClick(accept, Qt.Key_Return)
        self.wait_for(lambda: "切好 2 份" in self.words_on(window), "切好")
        self.assertEqual({name: pages for name, pages in self.contents().items() if pages}, {"梆笛": "1 2", "高胡": "3 4 5 6 7"})

    def test_the_sheet_on_the_left_works_on_the_score_walked_to(self):
        """走到哪一份，左邊選聲部、新增聲部改的就是哪一份，兩邊都看得出來"""
        window = self.window_with_combined()
        sheet = self.cutting(window)
        for page in (3, 6):
            self.press_page(sheet, page)
        sheet.setFocus(Qt.TabFocusReason)
        QTest.keyClick(sheet, Qt.Key_Home)
        drawn = self.drawn_list(window, SHEET)
        voices = {voice.name: voice.part_id for voice in self.catalogs.core.view.piece(self.piece).voices}
        self.assertEqual(drawn.chosen(), voices["梆笛"])
        for _page in range(3):
            QTest.keyClick(sheet, Qt.Key_Down)
        self.assertEqual(drawn.chosen(), voices["高音笙"])
        self.click_words(window, SHEET, "二胡")
        self.assertEqual(self.given(window), {"梆笛": "1–2", "二胡": "3–5", "中胡": "6–8"})
        QTest.keyClick(sheet, Qt.Key_Home)
        self.type_words(self.adder(window), "嗩吶")
        QTest.keyClick(self.adder(window), Qt.Key_Return)
        self.assertEqual(self.given(window)["嗩吶"], "1–2")

    def test_adding_one_the_sheet_already_has_by_another_way_of_writing_it(self):
        """樂器表已經有的不多加一個，不管打的是縮寫、英文還是全名，樂器表寫哪種語言"""
        window = self.window_with_combined()
        sheet = self.cutting(window)
        self.press_page(sheet, 3)
        had = len(self.rows_of(window, SHEET))
        for language, typed, name in ((LOCALE_ZH_TW, "高笙", "高音笙"), (LOCALE_ZH_TW, "Erhu", "二胡"), (LOCALE_EN, "中胡", "Zhonghu")):
            with self.subTest(typed=typed):
                self.catalogs.core.set_voice_language(language)
                QTest.qWait(1)
                self.type_words(self.adder(window), typed)
                QTest.keyClick(self.adder(window), Qt.Key_Return)
                self.assertIn(name, self.given(window))
                self.assertEqual(len(self.rows_of(window, SHEET)), had)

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
        self.assertEqual(self.given(window), {"梆笛": "1–2", "高音笙": "3–8"})
        self.click(window, "譜庫")  # 已經在譜庫：回到曲目與樂器表
        self.assertIn(["合", "合併譜", "切到一半"], self.rows_of(window, SHEET))
        self.click(window, "接著切")
        self.opened(window)
        self.assertEqual(self.given(window), {"梆笛": "1–2", "高音笙": "3–8"})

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
        self.assertEqual(self.given(window), {"梆笛": "1–2", "高音笙": "3–8"})

    def test_a_score_that_became_the_same_one_as_elsewhere_is_still_being_cut(self):
        """切的是剛放上的總譜，別台也放了一份、換成同一列（編號換了）：畫面不收走，照樣切得好"""
        window, core = self.window_with_combined(), self.catalogs.core
        part_id = core.put_score(self.piece, "", "", numbered_pdf(os.path.join(self.outside, "總譜.pdf"), "S", pages=6))
        self.click_words(window, SHEET, "總譜")
        self.press_page(self.cutting(window), 3)
        before = self.given(window)
        with core._lock:
            state = renumbered(core._state, {part_id: "0123456789abcdef"})
            core._put_in_place(state, CatalogView(state, core._view))
        core._tell()
        QTest.qWait(50)
        self.assertEqual((window._catalog.is_cutting, self.given(window)), (True, before))
        self.click(window, f"切好 {len(before)} 份")
        self.wait_for(lambda: not window._catalog.is_cutting, "切好")
        self.assertNotIn("不在了", self.words_on(window))

    def test_a_cancelled_cut_can_be_taken_back(self):
        window = self.window_with_combined()
        self.press_page(self.cutting(window), 3)
        self.click(window, "取消")
        self.assertIn("取消了切譜", self.words_on(window))
        self.click(window._toast, "復原")
        self.opened(window)
        self.assertEqual(self.given(window), {"梆笛": "1–2", "高音笙": "3–8"})
        self.click(window, "取消")
        window._toast.hide()
        self.cutting(window)
        self.click(window, "取消")  # 沒有改過，沒有東西可以拿回來
        self.assertNotIn("取消了切譜", self.words_on(window))

    def test_leaving_while_it_is_being_taken_still_says_how_it_went(self):
        """按了切好就去看別的：沒切好要說，切好之前再按切譜也要說"""
        window = self.window_with_combined()
        self.press_page(self.cutting(window), 3)
        going, core = threading.Event(), self.catalogs.core
        for error in (OSError("磁碟滿了"), NotThere("p1"), None):
            going.clear()

            def take(draft, error=error, real=core.take_cut):
                """等人離開之後才做"""
                going.wait(10)
                if error is not None:
                    raise error
                return real(draft)
            with self.subTest(error=error), mock.patch.object(core, "take_cut", take):
                self.click(window, "切好 2 份")
                self.click(window, "譜庫")
                self.click(window, "接著切")
                self.assertIn("還在切「望春風」，好了再切", self.words_on(window))
                going.set()
                expected = {
                    OSError: "「望春風」沒有切好：磁碟滿了", NotThere: "「望春風」沒有切好：有聲部被別台電腦刪掉了",
                }.get(type(error), "切好 2 份")
                self.wait_for(lambda: expected in self.words_on(window), expected)
            if error is not None:
                self.click(window, "接著切")
                self.opened(window)
        self.assertEqual(self.contents()["高音笙"], "3 4 5 6 7 8")
        self.assertEqual(self.button(window, "切譜").text(), "切譜")

    def test_what_was_deleted_while_it_is_being_taken_is_what_it_says(self):
        """收下途中別處刪了一個聲部：合併譜還在，不能說要切的不在了；真的不在了才這樣說"""
        voice_gone, pdf_gone = "「望春風」沒有切好：有聲部被別台電腦刪掉了", "要切的譜已經不在了"
        for is_away in (False, True):
            for delete, expected, other in (
                (lambda: self.catalogs.core.remove_voice(self.voice("高音笙")), voice_gone, pdf_gone),
                (self.take_everything_back, pdf_gone, voice_gone),
            ):
                with self.subTest(expected=expected, is_away=is_away):
                    self.setUp()
                    window = self.window_with_combined()
                    self.press_page(self.cutting(window), 3)
                    cutter, going = PageCutter.cut, threading.Event()

                    def cut(cutter_self, pages, cutter=cutter, going=going):
                        """切第一份之前等別處刪好"""
                        going.wait(10)
                        return cutter(cutter_self, pages)
                    with mock.patch.object(PageCutter, "cut", cut):
                        self.click(window, "切好 2 份")
                        if is_away:
                            self.click(window, "譜庫")
                        delete()
                        going.set()
                        self.wait_for(lambda: expected in self.words_on(window), expected)
                    self.assertNotIn(other, self.words_on(window))
                    self.assertEqual(window._catalog.is_cutting, not is_away and expected == voice_gone)
                    if window._catalog.is_cutting:
                        sheet = window.findChild(CutSheet)
                        self.assertEqual("".join(sheet.name_lines(2)), "選聲部")
                        self.assertEqual(self.contents()["梆笛"], "")

    def test_a_menu_left_open_does_nothing_when_the_pdf_is_gone(self):
        window = self.window_with_combined()
        sheet = self.cutting(window)
        self.press(sheet, sheet.name_box(0).topLeft() + QPointF(40, 10))
        core = self.catalogs.core
        while core.view.piece(self.piece) is not None:
            core.undo()
        self.app.processEvents()
        with self.assertNoLogs():
            self.pick_from_menu("二胡")
        self.assertFalse(window._catalog.is_cutting)

    def test_whatever_is_pressed_just_after_the_pdf_is_gone_does_not_break(self):
        """在別處沒了，通知還沒到的那一下"""
        def press(way: str, window: AppWindow):
            """按一樣"""
            sheet = window.findChild(CutSheet)
            if way == "切開":
                QTest.mouseClick(sheet.viewport(), Qt.LeftButton, pos=sheet.page_box(1).center().toPoint())
            elif way == "新增聲部":
                self.adder(window).setText("嗩吶")
                QTest.keyClick(self.adder(window), Qt.Key_Return)
            elif way == "走過去":
                QTest.keyClick(sheet, Qt.Key_End)
            else:
                QTest.mouseClick(self.button(window, way), Qt.LeftButton)
        for way in ("切開", "新增聲部", "走過去", "復原", "取消", "切好 2 份"):
            with self.subTest(way=way):
                self.setUp()
                window = self.window_with_combined()
                self.press_page(self.cutting(window), 3)
                caught = []
                elsewhere = threading.Thread(target=self.take_everything_back)
                elsewhere.start()
                elsewhere.join()  # 在背後做的，通知排著，畫面還不知道
                with mock.patch.object(sys, "excepthook", lambda *error: caught.append(error)):
                    press(way, window)
                    self.wait_for(lambda: not window._catalog.is_cutting, "離開切譜")
                self.assertEqual(caught, [])

    def take_everything_back(self):
        """一路復原到這一首不在"""
        core = self.catalogs.core
        while core.view.piece(self.piece) is not None:
            core.undo()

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
        self.assertEqual(self.given(window), {"曲笛": "1–2", "高音笙": "3–8"})
        added = core.add_voice(self.piece, "", "新笛", core.view.piece(self.piece).voices[0].part_id)
        self.app.processEvents()
        self.assertEqual(self.given(window), {"曲笛": "1–2", "高音笙": "3–8"})  # 不會移一格
        core.remove_voice(added)
        core.undo()
        core.undo()
        core.undo()
        while core.view.piece(self.piece) is not None:
            core.undo()
        self.app.processEvents()
        self.assertIn("要切的譜已經不在了", self.words_on(window))
        self.assertFalse(window._catalog.is_cutting)


class TestChangedMeanwhile(CutWindowCase):
    """按下與放開之間、連按兩下之間、鍵盤停著時，背後換了內容：不會動到別的"""

    def change(self, action):
        """在背後改，處理完通知"""
        thread = threading.Thread(target=action)
        thread.start()
        thread.join()
        QTest.qWait(30)

    def row_place(self, window: AppWindow, voice: str, words: str = ""):
        """左邊這個聲部的那一列（或列上的這幾個字）在清單的哪裡"""
        drawn = self.drawn_list(window, SHEET)
        row = next(row for row in range(drawn.count()) if drawn.line(row).data.voice.name == voice)
        if not words:
            return drawn.visualItemRect(drawn.item(row)).center() - QPoint(40, 0)
        QTest.mouseMove(drawn.viewport(), drawn.visualItemRect(drawn.item(row)).center())
        box = drawn._painter.texts(drawn.line(row).data, drawn.box(drawn.visualItemRect(drawn.item(row))), RowState(lit=True))[-1]
        self.assertEqual(box.words, words)
        return box.box.center().toPoint()

    def test_a_press_on_the_left_only_counts_for_the_voice_it_was_on(self):
        for words in ("", "這份裡沒有"):
            with self.subTest(words=words):
                self.setUp()
                window = self.window_with_combined()
                self.press_page(self.cutting(window), 3)
                before = self.given(window)
                drawn, place = self.drawn_list(window, SHEET), self.row_place(window, "古箏", words)
                gone = self.voice("梆笛") if words else self.voice("古箏")
                self.change(lambda: self.catalogs.core.add_voice(self.piece, "", "嗩吶", self.voice("梆笛")))
                before = self.given(window)
                QTest.mousePress(drawn.viewport(), Qt.LeftButton, pos=place)
                self.change(lambda: self.catalogs.core.remove_voice(gone))
                after = self.given(window)
                QTest.mouseRelease(drawn.viewport(), Qt.LeftButton, pos=place)
                QTest.qWait(30)
                self.assertEqual(self.given(window), after)

    def test_the_button_pressed_twice_marks_once(self):
        window = self.window_with_combined()
        self.press_page(self.cutting(window), 3)
        drawn, place = self.drawn_list(window, SHEET), self.row_place(window, "古箏", "這份裡沒有")
        self.press_twice(drawn.viewport(), place)
        QTest.mouseMove(drawn.viewport(), QPoint(5, drawn.viewport().height() - 5))
        QTest.qWait(30)
        marked = [drawn.line(row).data.voice.name for row in range(drawn.count()) if drawn.line(row).data.is_absent]
        self.assertEqual(marked, ["古箏"])

    def press_twice(self, viewport: QWidget, place: QPoint):
        """連按兩下：按、放，再一次連按的按、放"""
        QTest.mouseClick(viewport, Qt.LeftButton, pos=place)
        QTest.qWait(10)
        QTest.mouseDClick(viewport, Qt.LeftButton, pos=place)
        QTest.mouseRelease(viewport, Qt.LeftButton, pos=place)

    def test_a_page_pressed_twice_is_cut_once(self):
        window = self.window_with_combined()
        sheet = self.cutting(window)
        self.press_twice(sheet.viewport(), sheet.page_box(2).center().toPoint())
        QTest.qWait(30)
        self.assertEqual(self.given(window), {"梆笛": "1–2", "高音笙": "3–8"})

    def test_a_key_does_not_fall_on_the_next_voice(self):
        for key in (Qt.Key_Delete, Qt.Key_Return):
            with self.subTest(key=key):
                self.setUp()
                window = self.window_with_combined()
                self.press_page(self.cutting(window), 3)
                drawn = self.drawn_list(window, SHEET)
                drawn.setFocus(Qt.TabFocusReason)
                QTest.keyClick(drawn, Qt.Key_Home)
                for _step in range(3):
                    QTest.keyClick(drawn, Qt.Key_Down)
                self.assertEqual(drawn.current_key(), self.voice("高胡"))
                self.change(lambda: self.catalogs.core.remove_voice(self.voice("高胡")))
                before = [drawn.line(row).data for row in range(drawn.count())]
                QTest.keyClick(drawn, key)
                QTest.qWait(30)
                self.assertEqual([drawn.line(row).data for row in range(drawn.count())], before)
                self.assertIn("這個聲部已經被別台電腦刪掉了", self.words_on(window))

    def test_a_voice_deleted_while_the_menu_is_open_is_not_chosen(self):
        window = self.window_with_combined()
        sheet = self.cutting(window)
        self.press(sheet, sheet.name_box(0).topLeft() + QPointF(40, 10))
        self.change(lambda: self.catalogs.core.remove_voice(self.voice("二胡")))
        self.pick_from_menu("二胡")
        self.assertIn("這個聲部已經被別台電腦刪掉了", self.words_on(window))
        self.assertEqual(self.given(window), {"梆笛": "1–8"})

    def test_what_the_button_said_is_what_is_taken(self):
        """按下時寫「切好 2 份」，放開之前高音笙在別處有了譜：變成會換掉一份，這一下不算"""
        window = self.window_with_combined()
        self.press_page(self.cutting(window), 3)
        button = self.button(window, "切好 2 份")
        path = numbered_pdf(os.path.join(self.outside, "別處來的.pdf"), "O")
        QTest.mousePress(button, Qt.LeftButton)
        self.change(lambda: self.put_score("高音笙", path))
        self.assertEqual(button.text(), "切好 2 份，換掉 1 份")
        QTest.mouseRelease(button, Qt.LeftButton)
        QTest.qWait(50)
        self.assertTrue(window._catalog.is_cutting)
        self.assertEqual(self.contents()["高音笙"], "1")
        self.click(window, "切好 2 份，換掉 1 份")
        self.wait_for(lambda: "切好 2 份" in self.words_on(window), "切好")
        self.assertEqual(self.contents()["高音笙"], "3 4 5 6 7 8")

    def test_the_cut_button_only_opens_what_was_shown_when_pressed(self):
        window = self.window_with_combined()
        self.press_page(self.cutting(window), 3)
        self.accept(window, 2)
        self.click_words(window, SHEET, "梆笛")
        button = self.button(window, "切譜")
        QTest.mousePress(button, Qt.LeftButton)
        self.change(lambda: self.catalogs.core.remove_voice(self.voice("梆笛")))  # 接著看的是高音笙，也有譜
        self.assertTrue(button.isVisible())
        QTest.mouseRelease(button, Qt.LeftButton)
        QTest.qWait(30)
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
        self.assertEqual(self.given(window), {"梆笛": "1–2", "高音笙": "3–8"})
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

    def test_in_the_dark_the_page_number_is_on_the_same_paper(self):
        """頁碼底下墊的紙跟旁邊一樣暗，四個角是卡片的底"""
        path = headed_pdf(os.path.join(self.outside, "望春風-分譜.pdf"), HeadedPage(), HeadedPage())
        window = self.window_with_combined(path=path)
        self.system.switch(True)
        sheet = self.cutting(window)
        self.wait_for(sheet.is_drawn, "畫好")
        image, box = sheet.viewport().grab().toImage(), sheet.page_box(1)
        ratio = image.devicePixelRatio()

        def color(across: float, down: float) -> str:
            """離右下角這麼遠的地方是什麼顏色"""
            return image.pixelColor(int((box.right() - across) * ratio), int((box.bottom() - down) * ratio)).name()
        self.assertEqual({color(7, down) for down in (6, 40, 60)}, {color(60, 60)})
        self.assertEqual(image.pixelColor(int(box.left() * ratio), int(box.top() * ratio)).name(), color(box.width() + 8, 30))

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

    def test_the_buttons_above_the_score_fit_at_every_width(self):
        """「接著切」「更多」「收起譜」排在一起時最長"""
        for language in ("zh_TW", "en"):
            with self.subTest(language=language):
                self.setUp()
                set_locale("zh_TW")
                window = self.window_with_combined(voices=(*VOICES, "揚琴（線譜）"))
                self.press_page(self.cutting(window), 3)
                self.click(window, "譜庫")
                self.button(window, "接著切")
                set_locale(language)
                QApplication.sendEvent(window, TestKeyboard.language_change())
                self.assertEqual(layout_problems(window.centralWidget()), [])

    def test_when_there_is_no_room_cutting_is_in_the_menu(self):
        """很窄時「切譜」收進「更多」；還沒切的合併譜最該做的就是切，留著的是它"""
        window = self.window_with_combined()
        pane = window.findChild(ScorePane)

        def shown() -> list:
            """看譜上方的按鈕，由左到右"""
            self.app.processEvents()
            buttons = [each for each in pane._top.findChildren(QAbstractButton) if each.isVisible()]
            return [each.text() for each in sorted(buttons, key=lambda each: each.x())]
        self.assertEqual(shown(), ["切譜", "匯出", "更多", "收起譜"])
        pane.setFixedWidth(self.button(pane, "切譜").width() + self.button(pane, "收起譜").width() + 60)
        self.assertEqual(shown(), ["切譜", "收起譜"])
        self.press_page(self.cutting(window), 3)
        self.accept(window, 2)
        self.click_words(window, SHEET, "高音笙")
        self.assertEqual(shown(), ["更多", "收起譜"])
        self.click(pane, "更多")
        self.pick_from_menu("切譜")
        self.assertTrue(window._catalog.is_cutting)

    def test_the_combined_pdfs_fit_on_the_sheet(self):
        for language in ("zh_TW", "en"):
            with self.subTest(language=language):
                self.setUp()
                set_locale("zh_TW")
                window = TestOtherScores.window_with_two(self)
                self.click_words(window, SHEET, "管樂分譜")
                self.wait_for(lambda: "6 頁" in self.words_on(window), "打開")
                set_locale(language)
                QApplication.sendEvent(window, TestKeyboard.language_change())
                self.assertEqual(layout_problems(window.centralWidget()), [])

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
