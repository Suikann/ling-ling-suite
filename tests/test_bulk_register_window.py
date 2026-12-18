# -*- coding: utf-8 -*-
"""
舊譜批次登記畫面的接線測試

譜庫視窗工具列的「舊譜批次登記…」經譜庫服務對假 Google：在資料夾瀏覽器的「與我共用」選公演資料夾或貼上網址就讀那個
資料夾的計畫、取消勾選的卡片不送出、沒分享的公演資料夾在提示列說明、對照表裡曲名沒填時不能登記。規則在 tests/test_bulk_register.py 測，這裡不重測。不測畫面。
"""
import os
import sys
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PySide6.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QLabel, QLineEdit, QMessageBox, QPushButton, QTreeWidget,
)

from core.catalog_constants import SHEET_EDITIONS, SHEET_PARTS, SHEET_PIECES
from core.locale import t
from services.catalog_service import CatalogService
from tests.test_catalog_window import WritesTestCase
from tests.test_main_window import wait_until
from ui.bulk_register_dialog import BulkRegisterDialog
from ui.drive_folder_browser import DriveFolderBrowser


class BulkWindowTestCase(WritesTestCase):
    """譜庫視窗測試的骨架，加上別人分享給譜庫帳號的公演資料夾（兩首曲目；在別人的雲端硬碟裡，只在「與我共用」看得到）"""

    def setUp(self):
        super().setUp()
        self.concert = self.google.drive.add_folder("113-1公演樂譜", "someone-elses-folder", shared=True)
        moon = self.google.drive.add_folder("《花好月圓》", self.concert)
        self.google.drive.add_file("花好月圓 總譜.pdf", moon, content="花好月圓 總譜.pdf".encode())
        self.google.drive.add_file("花好月圓 梆笛.pdf", moon, content="花好月圓 梆笛.pdf".encode())
        general = self.google.drive.add_folder("將軍令", self.concert)
        self.google.drive.add_file("將軍令-琵琶.pdf", general, content="將軍令-琵琶.pdf".encode())

    def press_register_old_scores(self, window, folder_text: str = "", review=None, pick=None):
        """按工具列的「舊譜批次登記…」：在資料夾瀏覽器以 pick(browser) 選資料夾（省略時在貼上欄填 folder_text）後按確定；
        對照表開著時以 review(dialog) 操作後按「登記」。回傳讀計畫的公演資料夾 ID"""
        def exec_browser(browser):
            """選好資料夾後按確定"""
            (pick or (lambda b: b.findChild(QLineEdit).setText(folder_text)))(browser)
            browser.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
            return browser.result()

        def exec_dialog(dialog):
            """操作對照表後確認"""
            (review or (lambda d: None))(dialog)
            dialog.accept()
            return QDialog.Accepted
        planned = []
        original = CatalogService.bulk_register_plan
        patches = (
            mock.patch.object(DriveFolderBrowser, "exec", exec_browser),
            mock.patch.object(BulkRegisterDialog, "exec", exec_dialog),
            mock.patch.object(QMessageBox, "information"),
            mock.patch.object(
                CatalogService, "bulk_register_plan",
                lambda catalog, folder_id: planned.append(folder_id) or original(catalog, folder_id),
            ),
        )
        with patches[0], patches[1], patches[2] as informed, patches[3]:
            self.button(window, t("bulk.button")).click()
            wait_until(lambda: informed.called or not self.bar(window).isHidden())
            self.idle()
        return planned

    @staticmethod
    def pick_shared(name: str):
        """資料夾瀏覽器裡展開「與我共用」、選名稱是 name 的資料夾的操作"""
        def pick(browser):
            """等「與我共用」列出來後選它底下的 name"""
            tree = browser.findChild(QTreeWidget)
            shared = next(
                tree.topLevelItem(i) for i in range(tree.topLevelItemCount())
                if tree.topLevelItem(i).text(0) == t("catalog.settings.shared_with_me")
            )
            shared.setExpanded(True)
            wait_until(lambda: any(shared.child(i).text(0) == name for i in range(shared.childCount())))
            tree.setCurrentItem(next(shared.child(i) for i in range(shared.childCount()) if shared.child(i).text(0) == name))
        return pick


class TestRegisterOldScores(BulkWindowTestCase):
    """工具列的入口接上資料夾瀏覽器、計畫、對照表與登記"""

    def test_choosing_a_folder_shared_with_the_catalog_account_plans_that_folder(self):
        window = self.open_settled()
        planned = self.press_register_old_scores(window, pick=self.pick_shared("113-1公演樂譜"))
        self.assertEqual(planned, [self.concert])
        self.assertIn("花好月圓", [row["title"] for row in self.rows(SHEET_PIECES)])

    def test_a_pasted_link_plans_the_folder_it_points_to(self):
        window = self.open_settled()
        planned = self.press_register_old_scores(window, f"https://drive.google.com/drive/folders/{self.concert}")
        self.assertEqual(planned, [self.concert])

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


class TestLookalikeCard(unittest.TestCase):
    """看起來跟譜庫裡的同一首的卡片：登記成另一個版本時名稱沒填不能登記；「有弓法」寫回計畫"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from fake_google_catalog import FakeGoogle
        from test_catalog_service import add_row, empty_catalog
        google = FakeGoogle()
        empty_catalog(google)
        add_row(google, SHEET_PIECES, id="p1", title="將軍令", active_edition_id="e1")
        add_row(google, SHEET_EDITIONS, id="e1", piece_id="p1", edition_label="乾淨")
        concert = google.drive.add_folder("113-1公演樂譜")
        google.drive.add_file("琵琶.pdf", google.drive.add_folder("將軍令", concert))
        self.plan = CatalogService(google.sheets, google.drive).bulk_register_plan(concert)
        self.dialog = BulkRegisterDialog(self.plan)
        self.addCleanup(self.dialog.deleteLater)
        self.card = self.dialog.cards()[0]
        self.button = next(b for b in self.dialog.findChildren(QPushButton) if b.text() == t("bulk.confirm"))

    def test_another_edition_needs_a_name_before_registering(self):
        self.assertFalse(self.card.isChecked())
        self.card.setChecked(True)
        self.card.keep_as.setCurrentIndex(self.card.keep_as.findData("p1"))
        self.assertEqual(self.plan.songs[0].edition_of, "p1")
        self.assertFalse(self.button.isEnabled())
        name = self.card.edition_fields.findChildren(QLineEdit)[0]
        name.setText("有弓法")
        self.assertEqual(self.plan.songs[0].edition.name, "有弓法")
        self.assertTrue(self.button.isEnabled())

    def test_the_bowings_box_marks_the_song(self):
        self.card.bowings_box.setChecked(True)
        self.assertTrue(self.plan.songs[0].bowings)



class TestReplaceCard(unittest.TestCase):
    """「收成」選取代某個版本的譜：寫回計畫、列出換掉的聲部，按「登記」先確認換掉的舊檔與本機專案的事"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from fake_google_catalog import FakeGoogle
        from test_catalog_service import add_row, empty_catalog
        google = FakeGoogle()
        empty_catalog(google)
        folder = google.drive.add_folder("將軍令")
        old = google.drive.add_file("舊琵琶.pdf", folder, content=b"old")
        add_row(google, SHEET_PIECES, id="p1", title="將軍令", active_edition_id="e1")
        add_row(google, SHEET_EDITIONS, id="e1", piece_id="p1", edition_label="乾淨", drive_folder_id=folder)
        add_row(google, SHEET_PARTS, id="r1", edition_id="e1", instrument_name="琵琶", drive_file_id=old)
        concert = google.drive.add_folder("113-1公演樂譜")
        song = google.drive.add_folder("將軍令", concert)
        google.drive.add_file("將軍令-琵琶.pdf", song, content=b"new")
        google.drive.add_file("將軍令-大鼓.pdf", song, content=b"drum")
        self.plan = CatalogService(google.sheets, google.drive).bulk_register_plan(concert)
        self.dialog = BulkRegisterDialog(self.plan)
        self.addCleanup(self.dialog.deleteLater)
        self.card = self.dialog.cards()[0]
        self.card.setChecked(True)
        texts = [self.card.keep_as.itemText(i) for i in range(self.card.keep_as.count())]
        self.card.keep_as.setCurrentIndex(texts.index(t("bulk.as_replace", piece="將軍令", edition="乾淨")))

    def test_choosing_to_replace_an_edition_marks_the_song_and_lists_the_swapped_parts(self):
        song = self.plan.songs[0]
        self.assertEqual((song.replaces, song.edition_of), ("e1", ""))
        self.assertFalse(self.card.title_edit.isEnabled())
        details = "\n".join(label.text() for label in self.card.findChildren(QLabel))
        self.assertIn(t("bulk.swapped", parts="琵琶"), details)
        self.assertIn(t("bulk.added", parts="大鼓"), details)

    def test_registering_asks_first_and_stays_open_when_declined(self):
        button = next(b for b in self.dialog.findChildren(QPushButton) if b.text() == t("bulk.confirm"))
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.No) as asked:
            button.click()
        self.assertIn(t("bulk.replace_confirm"), asked.call_args[0])
        self.assertNotEqual(self.dialog.result(), QDialog.Accepted)
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            button.click()
        self.assertEqual(self.dialog.result(), QDialog.Accepted)


if __name__ == "__main__":
    unittest.main()
