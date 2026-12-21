# -*- coding: utf-8 -*-
"""
資料夾跟著改名的測試：對假 Google 驗證改了曲目或版本的資料後，泠靈取名的曲目資料夾與版本子資料夾跟著改名
（名稱照改之前的資料取的才改），人取的名稱不動，資料夾 ID 不變；改名失敗時譜庫目錄照常存好
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.catalog_constants import SHEET_COMPOSERS, SHEET_PARTS, SHEET_PIECES
from core.catalog_errors import CatalogErrorKind
from core.constants import LOCALE_EN, OrchestraType
from core.locale import get_locale, set_locale
from test_catalog_edition_folders import PIECE_FOLDER, EditionFoldersTestCase
from test_catalog_link import records
from test_catalog_service import add_row


class TestPieceFolderFollows(EditionFoldersTestCase):
    """改了曲目的資料：只有一個版本時，版本資料夾就是曲目資料夾，照曲目的名稱規則跟著改名"""

    def renamed(self) -> str:
        """版本資料夾現在的名稱（確認仍是同一個資料夾）"""
        folder = self.edition_folder(self.first)
        self.assertEqual(folder.id, self.original.id)
        return folder.name

    def test_a_new_arranger_renames_the_piece_folder(self):
        self.catalog.update_piece(self.piece_id, {"arranger": "艾略特"})
        self.assertEqual(self.renamed(), "展覽會之畫（艾略特 編曲）")

    def test_a_new_title_renames_the_piece_folder(self):
        self.catalog.update_piece(self.piece_id, {"title": "圖畫展覽會"})
        self.assertEqual(self.renamed(), "圖畫展覽會（拉威爾 編曲）")

    def test_a_distinction_renames_the_piece_folder(self):
        self.catalog.update_piece(self.piece_id, {"distinction": "管樂版"})
        self.assertEqual(self.renamed(), "展覽會之畫（拉威爾 編曲，管樂版）")

    def test_a_new_composer_renames_the_folder_of_an_original_piece(self):
        self.catalog.update_piece(self.piece_id, {"arranger": ""})
        self.assertEqual(self.renamed(), "展覽會之畫（穆索斯基）")
        add_row(self.google, SHEET_COMPOSERS, id="c9", name="莫德斯特·穆索斯基", name_short="穆氏")
        self.catalog.update_piece(self.piece_id, {"composer_id": "c9"})
        self.assertEqual(self.renamed(), "展覽會之畫（穆氏）")

    def test_a_folder_renamed_by_hand_keeps_its_name(self):
        self.google.drive.rename_or_move(self.original.id, name="展覽會（團練用）")
        self.catalog.update_piece(self.piece_id, {"arranger": "艾略特"})
        self.assertEqual(self.renamed(), "展覽會（團練用）")

    def test_fields_outside_the_folder_name_touch_no_folder(self):
        before = self.google.drive_requests
        renames = self.catalog.update_piece(self.piece_id, {"notes": "第一樂章要加練", "genre": "組曲"})
        self.assertIsNone(renames.error)
        self.assertEqual(self.google.drive_requests, before)
        self.assertEqual(self.renamed(), PIECE_FOLDER)

    def test_links_and_registrations_stay(self):
        add_row(self.google, SHEET_PARTS, id="pt1", edition_id=self.first, instrument_name="琵琶",
                drive_file_id=self.score, file_name="總譜.pdf")
        before = self.catalog.edition_page(self.first, "", OrchestraType.CHINESE)
        self.catalog.update_piece(self.piece_id, {"arranger": "艾略特"})
        after = self.catalog.edition_page(self.first, "", OrchestraType.CHINESE)
        self.assertEqual(self.renamed(), "展覽會之畫（艾略特 編曲）")
        self.assertEqual(after.registrations, before.registrations)
        self.assertEqual(after.registration("琵琶").file_id, self.score)
        self.assertEqual(self.google.drive.file(self.score).parents, (self.original.id,))

    def test_the_folder_is_named_in_the_language_of_the_catalog(self):
        self.addCleanup(set_locale, get_locale())
        set_locale(LOCALE_EN)
        self.catalog.update_piece(self.piece_id, {"arranger": "艾略特"})
        self.assertEqual(self.renamed(), "展覽會之畫（艾略特 編曲）")


class TestPieceFolderOfSeveralEditions(EditionFoldersTestCase):
    """曲目有兩個以上版本：曲目資料夾跟著改名，裡面以版本名稱命名的子資料夾不動"""

    def setUp(self):
        super().setUp()
        self.second = self.catalog.create_edition(self.pending_second())
        self.piece = self.piece_folder()

    def test_the_piece_folder_is_renamed_and_the_edition_subfolders_stay(self):
        self.catalog.update_piece(self.piece_id, {"arranger": "艾略特"})
        folder = self.piece_folder()
        self.assertEqual((folder.id, folder.name), (self.piece.id, "展覽會之畫（艾略特 編曲）"))
        self.assertEqual(self.names_in(folder.id), ["乙出版社版", "甲出版社版"])
        self.assertEqual(self.edition_folder(self.first).id, self.original.id)

    def test_a_piece_folder_renamed_by_hand_keeps_its_name(self):
        self.google.drive.rename_or_move(self.piece.id, name="展覽會之畫（兩個版本）")
        self.catalog.update_piece(self.piece_id, {"arranger": "艾略特"})
        self.assertEqual(self.piece_folder().name, "展覽會之畫（兩個版本）")
        self.assertEqual(self.names_in(self.piece.id), ["乙出版社版", "甲出版社版"])


class TestEditionFolderFollows(EditionFoldersTestCase):
    """改了版本名稱：曲目有兩個以上版本時，以版本名稱命名的子資料夾跟著改名"""

    def setUp(self):
        super().setUp()
        self.second = self.catalog.create_edition(self.pending_second())

    def test_a_new_edition_name_renames_its_subfolder(self):
        self.catalog.update_edition(self.second, {"edition_label": "乙出版社修訂版"})
        folder = self.edition_folder(self.second)
        self.assertEqual(folder.name, "乙出版社修訂版")
        self.assertEqual(self.names_in(self.piece_folder().id), ["乙出版社修訂版", "甲出版社版"])
        self.assertEqual(self.piece_folder().name, PIECE_FOLDER)

    def test_the_first_edition_keeps_its_folder_id(self):
        self.catalog.update_edition(self.first, {"edition_label": "甲出版社初版"})
        folder = self.edition_folder(self.first)
        self.assertEqual((folder.id, folder.name), (self.original.id, "甲出版社初版"))
        self.assertEqual(self.google.drive.file(self.score).parents, (self.original.id,))

    def test_an_edition_subfolder_renamed_by_hand_keeps_its_name(self):
        self.google.drive.rename_or_move(self.original.id, name="甲版（手改）")
        self.catalog.update_edition(self.first, {"edition_label": "甲出版社初版"})
        self.assertEqual(self.edition_folder(self.first).name, "甲版（手改）")

    def test_other_fields_touch_no_folder(self):
        before = self.google.drive_requests
        self.catalog.update_edition(self.second, {"year": "1922", "notes": "附解說"})
        self.assertEqual(self.google.drive_requests, before)


class TestSoleEditionName(EditionFoldersTestCase):
    """曲目只有一個版本時，版本資料夾就是曲目資料夾：名稱照曲目取，改了版本名稱不改"""

    def test_naming_the_sole_edition_keeps_the_piece_folder_name(self):
        self.catalog.update_edition(self.first, {"edition_label": "甲出版社版"})
        self.assertEqual(self.edition_folder(self.first).name, PIECE_FOLDER)


class TestRenameFails(EditionFoldersTestCase):
    """改名請求失敗：譜庫目錄照樣存好，結果記著錯誤；以同一個結果再改一次就補上"""

    def test_the_piece_is_saved_and_the_error_is_reported(self):
        # 第 1 到 3 次請求列出工作表名稱、讀、寫譜庫目錄，之後是找資料夾（讀資料夾、社團設定）與改名
        for number in range(4, 8):
            with self.subTest(failed_request=number):
                self.setUp()
                self.google.fail_at(self.google.requests + number, CatalogErrorKind.OFFLINE)
                renames = self.catalog.update_piece(self.piece_id, {"arranger": "艾略特"})
                self.assertEqual(records(self.google, SHEET_PIECES)[0]["arranger"], "艾略特")
                self.assertEqual(renames.error.kind, CatalogErrorKind.OFFLINE)
                self.assertEqual(self.edition_folder(self.first).name, PIECE_FOLDER)
                self.assertIsNone(self.catalog.rename_folders(renames).error)
                self.assertEqual(self.edition_folder(self.first).name, "展覽會之畫（艾略特 編曲）")

    def test_the_edition_is_saved_and_the_error_is_reported(self):
        second = self.catalog.create_edition(self.pending_second())
        self.google.fail_at(self.google.requests + 5, CatalogErrorKind.OFFLINE)
        renames = self.catalog.update_edition(second, {"edition_label": "乙出版社修訂版"})
        self.assertEqual(self.editions()[second]["edition_label"], "乙出版社修訂版")
        self.assertEqual(renames.error.kind, CatalogErrorKind.OFFLINE)
        self.assertEqual(self.edition_folder(second).name, "乙出版社版")
        self.catalog.rename_folders(renames)
        self.assertEqual(self.edition_folder(second).name, "乙出版社修訂版")


if __name__ == "__main__":
    unittest.main()
