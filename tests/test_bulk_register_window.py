# -*- coding: utf-8 -*-
"""
舊譜批次登記畫面的接線測試

譜庫視窗工具列的「舊譜批次登記…」經譜庫服務對假 Google：取消勾選的卡片不送出、沒分享的公演資料夾在提示列說明、
對照表裡曲名沒填時不能登記。規則在 tests/test_bulk_register.py 測，這裡不重測。不測畫面。
"""
import os
import sys
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PySide6.QtWidgets import QApplication, QDialog, QInputDialog, QMessageBox, QPushButton

from core.catalog_constants import SHEET_PIECES
from core.locale import t
from services.catalog_service import CatalogService
from tests.test_catalog_window import WritesTestCase
from tests.test_main_window import wait_until
from ui.bulk_register_dialog import BulkRegisterDialog


class BulkWindowTestCase(WritesTestCase):
    """譜庫視窗測試的骨架，加上別人分享給譜庫帳號的公演資料夾（兩首曲目）"""

    def setUp(self):
        super().setUp()
        self.concert = self.google.drive.add_folder("113-1公演樂譜")
        moon = self.google.drive.add_folder("《花好月圓》", self.concert)
        self.google.drive.add_file("花好月圓 總譜.pdf", moon)
        self.google.drive.add_file("花好月圓 梆笛.pdf", moon)
        general = self.google.drive.add_folder("將軍令", self.concert)
        self.google.drive.add_file("將軍令-琵琶.pdf", general)

    def press_register_old_scores(self, window, folder_text: str, review=None):
        """按工具列的「舊譜批次登記…」，填 folder_text；對照表開著時以 review(dialog) 操作後按「登記」"""
        def exec_dialog(dialog):
            """操作對照表後確認"""
            (review or (lambda d: None))(dialog)
            dialog.accept()
            return QDialog.Accepted
        patches = (
            mock.patch.object(QInputDialog, "getText", return_value=(folder_text, True)),
            mock.patch.object(BulkRegisterDialog, "exec", exec_dialog),
            mock.patch.object(QMessageBox, "information"),
        )
        with patches[0], patches[1], patches[2] as informed:
            self.button(window, t("bulk.button")).click()
            wait_until(lambda: informed.called or not self.bar(window).isHidden())
            self.idle()


class TestRegisterOldScores(BulkWindowTestCase):
    """工具列的入口接上計畫、對照表與登記"""

    def test_unchecked_cards_are_not_registered(self):
        window = self.open_settled()

        def uncheck_general(dialog: BulkRegisterDialog):
            """取消「將軍令」那張卡片"""
            next(card for card in dialog.cards() if card.title() == "將軍令").setChecked(False)
        self.press_register_old_scores(window, self.concert, uncheck_general)
        titles = sorted(row["title"] for row in self.rows(SHEET_PIECES))
        self.assertEqual(titles, ["春江花月夜", "花好月圓"])

    def test_a_folder_not_shared_with_the_catalog_account_shows_why_in_the_bar(self):
        window = self.open_settled()
        self.press_register_old_scores(window, "https://drive.google.com/drive/folders/not-shared")
        self.assertIn(t("catalog.error.not_shared.title"), self.bar_text(window))


class TestReviewDialog(unittest.TestCase):
    """對照表：勾選的卡片沒填曲名時不能登記"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_a_checked_card_without_a_title_blocks_registering(self):
        from fake_google_catalog import FakeGoogle
        from test_catalog_service import empty_catalog
        google = FakeGoogle()
        empty_catalog(google)
        concert = google.drive.add_folder("113-1公演樂譜")
        google.drive.add_file("琵琶.pdf", google.drive.add_folder("將軍令", concert))
        dialog = BulkRegisterDialog(CatalogService(google.sheets, google.drive).bulk_register_plan(concert))
        self.addCleanup(dialog.deleteLater)
        button = next(b for b in dialog.findChildren(QPushButton) if b.text() == t("bulk.confirm"))
        self.assertTrue(button.isEnabled())
        dialog.cards()[0].title_edit.setText("")
        self.assertFalse(button.isEnabled())
        dialog.cards()[0].setChecked(False)
        self.assertFalse(button.isEnabled())


if __name__ == "__main__":
    unittest.main()
