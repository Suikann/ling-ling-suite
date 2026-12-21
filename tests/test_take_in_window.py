# -*- coding: utf-8 -*-
"""
收進的提示列與「查看」的接線測試（offscreen）

譜庫視窗與主視窗在收進人在譜庫目錄上改的內容之後，頂端的提示列寫出幾處、「查看」列出原值與新值；打開專案時先收進再
更新快照，存檔時不會用舊的值蓋掉剛收進的。收不收得進的規則在 tests/test_catalog_take_in.py，這裡不重測，也不測畫面。
"""
import os
import sys
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox, QPushButton, QTableWidget, QTextEdit

from core.catalog_constants import SHEET_OVERVIEW, SHEET_PIECES
from core.catalog_errors import CatalogErrorKind
from core.catalog_take_in import AddedKind, AddedRow, BlockedPage, PageSpot, TakeInReport, TakenCell, UnreadCell
from core.locale import t
from core.models import Headcount
from services.catalog_service import CatalogService
from test_catalog_link import records
from test_catalog_overview_page import COLUMNS
from test_catalog_refresh_window import RefreshWindowTestCase
from test_catalog_window import WritesTestCase, wait_until
from tests.test_main_window import answering_prompts, opening
from ui.catalog_error_bar import CatalogErrorBar
from ui.take_in_bar import TakeInBar, TakeInDialog, notice_text


def type_on_page(google, column: str, value: str) -> None:
    """人在曲目總覽第一首的一欄打字"""
    google.sheets.set_cell(SHEET_OVERVIEW, f"{chr(ord('A') + COLUMNS.index(column))}2", value)


def viewed(bar: TakeInBar) -> list:
    """按提示列的「查看」，回傳對照表每一列的文字"""
    tables = []

    def read(dialog: TakeInDialog) -> int:
        """記下對照表的內容就關掉"""
        table = dialog.findChild(QTableWidget)
        tables.append([
            [table.item(row, column).text() for column in range(table.columnCount())] for row in range(table.rowCount())
        ])
        return 0
    with mock.patch.object(TakeInDialog, "exec", read):
        bar.view_button.click()
    return tables[0]


class TestNotice(unittest.TestCase):
    """提示列的句子：各算各的，沒有的不寫"""

    SPOT = PageSpot(SHEET_OVERVIEW, "e1", "level", "p1", "花好月圓", "", "難度")

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_new_pieces_new_editions_edits_and_unreadable_cells_are_counted_separately(self):
        report = TakeInReport(
            taken=(TakenCell(self.SPOT, "3", "4"),) * 7,
            added=(AddedRow(self.SPOT, AddedKind.PIECE),) * 3 + (AddedRow(self.SPOT, AddedKind.EDITION),),
            unread=(UnreadCell(self.SPOT, "四", "3"),) * 2,
        )
        self.assertEqual(notice_text(report), "已從譜庫目錄收進 3 首新曲目、1 個新版本、7 處修改。2 格看不懂，沒有收。")
        self.assertEqual(notice_text(TakeInReport(taken=report.taken[:1])), "已從譜庫目錄收進 1 處修改。")
        self.assertEqual(notice_text(TakeInReport(unread=report.unread[:1])), "1 格看不懂，沒有收。")

    def test_a_page_with_moved_columns_says_which_and_why(self):
        report = TakeInReport(blocked=(BlockedPage(SHEET_OVERVIEW, "作曲家", "D", "C"),))
        self.assertEqual(notice_text(report), "「曲目總覽」沒有收也沒有更新：「作曲家」在 D 欄，請移回 C 欄。")

    def test_what_is_taken_in_before_closing_adds_up_and_closing_starts_over(self):
        bar = TakeInBar(lambda: None)
        bar.show_report(TakeInReport(unread=(UnreadCell(self.SPOT, "四", "3"),)))
        bar.show_report(TakeInReport(taken=(TakenCell(self.SPOT, "3", "4"),)))
        self.assertEqual(bar.message.text(), "已從譜庫目錄收進 1 處修改。")
        bar.close_button.click()
        self.assertTrue(bar.isHidden())
        bar.show_report(TakeInReport(taken=(TakenCell(self.SPOT, "4", "5"),)))
        self.assertEqual(bar.message.text(), "已從譜庫目錄收進 1 處修改。")


class TestCatalogWindow(WritesTestCase):
    """譜庫視窗：打開與寫入時收進的都寫在頂端"""

    def setUp(self):
        super().setUp()
        CatalogService(self.google.sheets, self.google.drive).set_header_locale("zh_TW")
        self.window = self.open_settled()
        self.bar_shown = self.window.findChild(TakeInBar)

    def refresh(self) -> None:
        """按工具列的重新整理，等讀好"""
        self.button(self.window, t("catalog.toolbar.refresh")).click()
        self.idle()

    def test_opening_tells_how_many_and_view_lists_them(self):
        self.assertTrue(self.bar_shown.isHidden())
        type_on_page(self.google, "曲名", "春江")
        type_on_page(self.google, "時長", "六分半")
        self.refresh()
        self.assertEqual(self.list_names(self.window), ["春江"])
        self.assertFalse(self.bar_shown.isHidden())
        self.assertEqual(self.bar_shown.message.text(), "已從譜庫目錄收進 1 處修改。1 格看不懂，沒有收。")
        self.assertEqual(viewed(self.bar_shown), [
            ["看不懂，沒有收（1）", "", "", "", ""],
            ["曲目總覽", "春江花月夜", "時長", "（空白）", "六分半（分:秒，例如 12:30；只寫 12 是 12 分鐘）"],
            ["修改（1）", "", "", "", ""],
            ["曲目總覽", "春江", "曲名", "春江花月夜", "春江（Drive 資料夾一起改名）"],
        ])
        self.bar_shown.close_button.click()
        self.assertTrue(self.bar_shown.isHidden())

    def test_the_folder_that_was_not_renamed_is_told_and_retry_renames_it(self):
        type_on_page(self.google, "曲名", "春江")
        # 列出工作表、讀取、寫入之後改名
        self.google.fail_at(self.google.requests + 4, CatalogErrorKind.OFFLINE)
        self.refresh()
        self.assertTrue(self.bar_text(self.window).startswith(t("take_in.folder_not_renamed") + "｜連不上網路："))
        self.button(self.bar(self.window), "重試").click()
        self.idle()
        self.assertEqual(self.google.drive.file(self.piece_folder).name, "春江")
        self.assertTrue(self.bar(self.window).isHidden())

    def test_saving_a_form_read_earlier_does_not_put_back_what_was_just_taken_in(self):
        info = self.open_piece(self.window).widget(0)
        type_on_page(self.google, "備註", "適合迎新")
        next(e for e in info.findChildren(QLineEdit) if e.text() == "春江花月夜").setText("春江")
        self.button(info, t("catalog.save")).click()
        wait_until(lambda: records(self.google, SHEET_PIECES)[0]["title"] == "春江")
        self.idle()
        self.assertEqual(records(self.google, SHEET_PIECES)[0]["notes"], "適合迎新")
        self.assertFalse(self.bar_shown.isHidden())
        # 下方的欄位也換成收進之後的
        self.assertIn("適合迎新", [edit.toPlainText() for edit in self.window.findChildren(QTextEdit)])

    def test_saving_a_form_does_not_put_back_what_another_window_took_in_meanwhile(self):
        info = self.open_piece(self.window).widget(0)
        type_on_page(self.google, "備註", "適合迎新")
        CatalogService(self.google.sheets, self.google.drive).tidy_on_open()
        next(e for e in info.findChildren(QLineEdit) if e.text() == "春江花月夜").setText("春江")
        self.button(info, t("catalog.save")).click()
        wait_until(lambda: records(self.google, SHEET_PIECES)[0]["title"] == "春江")
        self.idle()
        self.assertEqual(records(self.google, SHEET_PIECES)[0]["notes"], "適合迎新")

    def test_view_opens_the_spreadsheet(self):
        opened = []
        dialog = TakeInDialog(TakeInReport(), lambda: opened.append(True))
        next(b for b in dialog.findChildren(QPushButton) if b.text() == t("catalog.toolbar.open_spreadsheet")).click()
        self.assertEqual(opened, [True])


class TestOpeningAProject(RefreshWindowTestCase):
    """打開連著譜庫的專案：先收進，再更新快照；離線照常開啟"""

    def setUp(self):
        super().setUp()
        self.connect().set_header_locale("zh_TW")
        whole = self.window.project.add_group("整首", "總譜")
        self.window.project.link_group(whole, self.connect().read_place("e1", "", self.window.project.orchestra_type))
        self.save()
        # 第一次打開補上曲目總覽
        self.reopen()

    def tearDown(self):
        """收尾時未同步的提醒按「是」"""
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            super().tearDown()

    def notice(self) -> TakeInBar:
        """主視窗頂端的提示列"""
        return self.window.findChild(TakeInBar)

    def test_the_project_gets_what_was_typed_in_the_spreadsheet(self):
        self.assertTrue(self.notice().isHidden())
        type_on_page(self.google, "時長", "8")
        self.reopen()
        self.assertEqual(self.window.project.groups[1].duration_seconds, 480)
        self.assertEqual(self.notice().message.text(), "已從譜庫目錄收進 1 處修改。")
        self.assertFalse(self.is_marked_unsaved())

    def test_without_a_network_the_project_opens_and_the_next_open_takes_it_in(self):
        type_on_page(self.google, "時長", "8")
        self.google.fail_next(CatalogErrorKind.OFFLINE)
        self.reopen()
        self.assertEqual((self.group.instruments, self.table().isEnabled()), (["二胡 I", "琵琶"], True))
        self.assertTrue(self.notice().isHidden())
        self.reopen()
        self.assertEqual(self.window.project.groups[1].duration_seconds, 480)

    def test_unsynced_changes_are_written_after_taking_in(self):
        self.window.project.set_headcount(self.group, 1, Headcount(3))
        self.google.fail_next(CatalogErrorKind.OFFLINE)
        self.save()
        type_on_page(self.google, "難度", "4")
        type_on_page(self.google, "時長", "8")
        with answering_prompts(QMessageBox.Yes), opening(self.path):
            self.trigger_menu(t("menu.file.open"))
        self.assertEqual(self.headcount_in_catalog("琵琶"), "3")
        self.assertEqual(records(self.google, SHEET_PIECES)[0]["difficulty_level"], "4")
        self.assertEqual(self.window.project.groups[1].duration_seconds, 480)
        self.assertEqual(self.notice().message.text(), "已從譜庫目錄收進 2 處修改。")

    def test_saving_tells_what_was_taken_in(self):
        type_on_page(self.google, "難度", "4")
        self.window.project.set_headcount(self.group, 1, Headcount(3))
        self.save()
        self.assertEqual(self.notice().message.text(), "已從譜庫目錄收進 1 處修改。")
        self.assertEqual(viewed(self.notice())[1], ["曲目總覽", "春江花月夜", "難度", "（空白）", "4"])
        self.assertTrue(self.window.findChild(CatalogErrorBar).isHidden())


if __name__ == "__main__":
    unittest.main()
