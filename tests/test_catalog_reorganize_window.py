# -*- coding: utf-8 -*-
"""
整理譜庫畫面的接線測試

譜庫視窗工具列的「整理譜庫…」經譜庫服務對假 Google：取消勾選的資料夾不送出、改過的名稱照改過的送出、
還沒登記的資料夾選了移到「雜項」就送出、登記時曲名沒填不能整理、取消勾選的樂章不搬，
篩選「混在一起的樂章」只留有樂章要分的卡片。規則在 tests/test_catalog_reorganize.py 測，
這裡不重測。不測畫面。
"""
import os
import sys
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PySide6.QtWidgets import QDialog, QLabel, QListWidget, QMessageBox, QPushButton

from core.catalog_constants import SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PIECES
from core.locale import t
from tests.test_catalog_service import add_row
from tests.test_catalog_window import WritesTestCase
from tests.test_main_window import wait_until
from ui.catalog_reorganize_dialog import FILTER_MOVEMENTS, MISC, REGISTER, ReorganizeDialog


class ReorganizeWindowTestCase(WritesTestCase):
    """譜庫視窗測試的骨架，加上根目錄裡兩首已登記曲目的舊資料夾"""

    def setUp(self):
        super().setUp()
        self.moon = self.google.drive.add_folder("花好月圓", self.root)
        self.joy = self.google.drive.add_folder("喜洋洋", self.root)
        for number, folder in ((2, self.moon), (3, self.joy)):
            add_row(self.google, SHEET_PIECES, id=f"p{number}", title=self.google.drive.file(folder).name)
            add_row(self.google, SHEET_EDITIONS, id=f"e{number}", piece_id=f"p{number}", drive_folder_id=folder)
        self.unmarked = next(f.id for f in self.google.drive.children(self.scores) if f.name == "未標記")

    def press_reorganize(self, window, review=None):
        """按工具列的「整理譜庫…」，對照表開著時以 review(dialog) 操作後按「整理」"""
        def exec_dialog(dialog):
            """操作對照表後確認"""
            (review or (lambda d: None))(dialog)
            dialog.accept()
            return QDialog.Accepted
        with mock.patch.object(ReorganizeDialog, "exec", exec_dialog), \
                mock.patch.object(QMessageBox, "information") as informed:
            self.button(window, t("reorganize.button")).click()
            wait_until(lambda: informed.called or not self.bar(window).isHidden())
            self.idle()


class TestReorganize(ReorganizeWindowTestCase):
    """工具列的入口接上計畫、對照表與整理"""

    def test_unchecked_folders_are_not_sent_and_edited_names_are(self):
        window = self.open_settled()

        def review(dialog: ReorganizeDialog):
            """取消「喜洋洋」，把「花好月圓」改名"""
            dialog.checks[self.joy].setChecked(False)
            dialog.names[self.moon].setText("花好月圓 迎新")
        self.press_reorganize(window, review)
        self.assertEqual(self.google.drive.file(self.joy).parents, (self.root,))
        moon = self.google.drive.file(self.moon)
        self.assertEqual((moon.name, moon.parents), ("花好月圓 迎新", (self.scores,)))

    def test_a_folder_chosen_for_misc_is_moved_there(self):
        window = self.open_settled()

        def review(dialog: ReorganizeDialog):
            """「未標記」移到「雜項」"""
            dialog.loose_choices[self.unmarked].button(MISC).setChecked(True)
        self.press_reorganize(window, review)
        misc = self.google.drive.file(self.google.drive.file(self.unmarked).parents[0])
        self.assertEqual((misc.name, misc.parents), ("Misc", (self.root,)))


class TestReviewDialog(ReorganizeWindowTestCase):
    """對照表：登記為曲目時曲名沒填不能整理"""

    def test_registering_without_a_title_blocks_reorganizing(self):
        from services.catalog_service import CatalogService
        plan = CatalogService(self.google.sheets, self.google.drive, sleep=lambda s: None).reorganize_plan(self.root)
        dialog = ReorganizeDialog(plan)
        self.addCleanup(dialog.deleteLater)
        button = next(b for b in dialog.findChildren(QPushButton) if b.text() == t("reorganize.confirm"))
        self.assertTrue(button.isEnabled())
        dialog.loose_choices[self.unmarked].button(REGISTER).setChecked(True)
        dialog.register_fields[self.unmarked][0].setText("")
        self.assertFalse(button.isEnabled())
        self.assertNotIn(self.unmarked, dialog.choices().misc)


class TestMixedMovements(ReorganizeWindowTestCase):
    """「花好月圓」兩個樂章的總譜混在版本資料夾裡：取消勾選的樂章不搬，摘要算出分出幾個樂章資料夾"""

    def setUp(self):
        super().setUp()
        self.scores_of = {}
        for number, name in (("1", "引子"), ("2", "主題")):
            add_row(self.google, SHEET_MOVEMENTS, id=f"m{number}", piece_id="p2", movement_number=number, name=name,
                    sort_order=number)
            file_id = self.google.drive.add_file("總譜.pdf", self.moon, f"score {number}".encode())
            add_row(self.google, SHEET_PARTS, id=f"pt{number}", edition_id="e2", movement_id=f"m{number}",
                    is_score="TRUE", drive_file_id=file_id, file_name="總譜.pdf")
            self.scores_of[number] = file_id

    def dialog(self) -> ReorganizeDialog:
        """照目前的假 Google 開出對照表"""
        from services.catalog_service import CatalogService
        plan = CatalogService(self.google.sheets, self.google.drive, sleep=lambda s: None).reorganize_plan(self.root)
        dialog = ReorganizeDialog(plan)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_an_unchecked_movement_is_not_moved(self):
        window = self.open_settled()

        def review(dialog: ReorganizeDialog):
            """不分第二樂章"""
            dialog.movement_checks[("e2", "m2")].setChecked(False)
        self.press_reorganize(window, review)
        first = self.google.drive.file(self.google.drive.file(self.scores_of["1"]).parents[0])
        self.assertEqual((first.name, first.parents), ("1 引子", (self.moon,)))
        self.assertEqual(self.google.drive.file(self.scores_of["2"]).parents, (self.moon,))

    def test_the_summary_and_the_mixed_movements_filter(self):
        dialog = self.dialog()

        def says(text: str) -> bool:
            """對照表上有一行字寫著 text"""
            return any(text in label.text() for label in dialog.findChildren(QLabel))
        self.assertTrue(says(t("reorganize.summary.movements", count=2, files=2)))
        dialog.movement_checks[("e2", "m1")].setChecked(False)
        self.assertTrue(says(t("reorganize.summary.movements", count=1, files=1)))
        dialog.findChild(QListWidget).setCurrentRow(FILTER_MOVEMENTS)
        self.assertEqual(len(dialog.visible_cards()), 1)
