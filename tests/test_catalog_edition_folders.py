# -*- coding: utf-8 -*-
"""
版本資料夾的測試：對假 Google 驗證曲目有第二個版本時才分版本子資料夾（原本的資料夾改名搬進新的曲目資料夾，
檔案與登記不動），每一步重送只補缺的，以及沒有資料夾的版本照同一套規則補建
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.catalog_constants import SHEET_EDITIONS, SHEET_PIECES
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_models import DriveFile, EditionFields
from core.constants import OrchestraType
from services.catalog_service import PendingEdition, PendingEditionFolder, PendingPlace
from test_catalog_folders import SCORES_KEY, FoldersTestCase
from test_catalog_link import records
from test_catalog_service import add_row

# 「展覽會之畫」拉威爾編曲的曲目資料夾名稱
PIECE_FOLDER = "展覽會之畫（拉威爾 編曲）"


class EditionFoldersTestCase(FoldersTestCase):
    """中文標題的譜庫目錄裡，從連線對話框新建了「展覽會之畫」（拉威爾編曲），唯一的版本資料夾裡有一份總譜"""

    def setUp(self):
        super().setUp()
        pending = PendingPlace(title="展覽會之畫", composer="穆索斯基", arranger="拉威爾", root_folder_id=self.root)
        self.catalog.create_place(pending, OrchestraType.CHINESE)
        self.piece_id, self.first = pending.piece_id, pending.edition_id
        self.original = self.edition_folder(self.first)
        self.score = self.google.drive.add_file("總譜.pdf", self.original.id)

    def scores(self) -> str:
        """「樂譜」的 Drive ID"""
        return self.settings()[SCORES_KEY]

    def piece_folder(self) -> DriveFile:
        """「樂譜」裡唯一的資料夾"""
        children = self.google.drive.children(self.scores())
        self.assertEqual(len(children), 1)
        return children[0]

    def pending_second(self) -> PendingEdition:
        """新建第二個版本「乙出版社版」，原本的版本一併取名「甲出版社版」"""
        return PendingEdition(
            self.piece_id, EditionFields("乙出版社版"), named={self.first: EditionFields("甲出版社版")},
            root_folder_id=self.root,
        )

    def editions(self) -> dict:
        """版本工作表的每一列，依 ID"""
        return {r["id"]: r for r in records(self.google, SHEET_EDITIONS)}


class TestSecondEdition(EditionFoldersTestCase):
    """新建第二個版本：「樂譜」裡建一個新的曲目資料夾，原本的資料夾改名成版本名稱搬進去，新版本的資料夾也建在裡面"""

    def test_the_piece_folder_holding_both_editions_is_not_listed_as_unregistered(self):
        self.catalog.create_edition(self.pending_second())
        self.assertEqual(self.another_computer().overview(self.root).unregistered, [])

    def test_the_piece_folder_holds_both_editions_named_after_them(self):
        second = self.catalog.create_edition(self.pending_second())
        piece = self.piece_folder()
        self.assertEqual(piece.name, PIECE_FOLDER)
        self.assertEqual(self.names_in(piece.id), ["乙出版社版", "甲出版社版"])
        self.assertEqual(self.edition_folder(second).parents, (piece.id,))
        self.assertEqual(self.names_in(self.root), ["樂譜"])

    def test_the_first_edition_keeps_its_folder_and_files(self):
        self.catalog.create_edition(self.pending_second())
        folder = self.edition_folder(self.first)
        self.assertEqual((folder.id, folder.name, folder.parents),
                         (self.original.id, "甲出版社版", (self.piece_folder().id,)))
        self.assertEqual(self.google.drive.file(self.score).parents, (self.original.id,))

    def test_a_third_edition_only_adds_a_subfolder(self):
        self.catalog.create_edition(self.pending_second())
        piece = self.piece_folder()
        # 譜務在 Drive 上把第一個版本的資料夾改了名
        self.google.drive.rename_or_move(self.original.id, name="甲版（手改）")
        third = self.another_computer().create_edition(PendingEdition(
            self.piece_id, EditionFields("丙出版社版"), root_folder_id=self.root,
        ))
        self.assertEqual(self.piece_folder().id, piece.id)
        self.assertEqual(self.names_in(piece.id), ["丙出版社版", "乙出版社版", "甲版（手改）"])
        self.assertEqual(self.edition_folder(third).parents, (piece.id,))

    def test_sending_again_after_any_failed_request_adds_nothing_twice(self):
        for applied in (False, True):
            for number in range(1, 30):
                with self.subTest(failed_request=number, applied=applied):
                    self.setUp()
                    pending = self.pending_second()
                    self.google.fail_at(self.google.requests + number, CatalogErrorKind.OFFLINE, applied=applied)
                    try:
                        second = self.catalog.create_edition(pending)
                    except CatalogError:
                        second = self.catalog.create_edition(pending)
                    piece = self.piece_folder()
                    self.assertEqual(piece.name, PIECE_FOLDER)
                    self.assertEqual(self.names_in(piece.id), ["乙出版社版", "甲出版社版"])
                    self.assertEqual(sorted(self.editions()), sorted([self.first, second]))
                    self.assertEqual(self.edition_folder(self.first).id, self.original.id)
                    self.assertEqual(self.edition_folder(second).parents, (piece.id,))
                    self.assertEqual(self.names_in(self.root), ["樂譜"])

    def test_a_first_edition_folder_left_in_the_root_folder_is_gathered_too(self):
        old = self.google.drive.add_folder("春江花月夜", self.root)
        add_row(self.google, SHEET_PIECES, id="p9", title="春江花月夜", active_edition_id="e9")
        add_row(self.google, SHEET_EDITIONS, id="e9", piece_id="p9", drive_folder_id=old, edition_label="舊版")
        self.catalog.create_edition(PendingEdition("p9", EditionFields("新版"), root_folder_id=self.root))
        piece = next(f for f in self.google.drive.children(self.scores()) if f.name == "春江花月夜")
        self.assertEqual(self.names_in(piece.id), ["新版", "舊版"])
        self.assertEqual(self.google.drive.file(old).parents, (piece.id,))
        self.assertEqual(self.names_in(self.root), ["樂譜"])


class TestCreateEditionFolder(EditionFoldersTestCase):
    """補建資料夾：沒有 Drive 資料夾的版本照新建版本同一套規則建在正確的位置，版本記下那個資料夾"""

    def create_folder(self, edition_id: str, catalog=None) -> str:
        """替版本補建資料夾，回傳資料夾 ID"""
        return (catalog or self.catalog).create_edition_folder(PendingEditionFolder(edition_id, self.root))

    def test_the_only_edition_gets_the_piece_folder_in_scores(self):
        add_row(self.google, SHEET_PIECES, id="p9", title="花好月圓", arranger="彭修文", active_edition_id="e9")
        add_row(self.google, SHEET_EDITIONS, id="e9", piece_id="p9")
        folder_id = self.create_folder("e9")
        folder = self.google.drive.file(folder_id)
        self.assertEqual((folder.name, folder.parents), ("花好月圓（彭修文 編曲）", (self.scores(),)))
        self.assertEqual(self.editions()["e9"]["drive_folder_id"], folder_id)

    def test_an_edition_without_a_folder_next_to_one_with_the_piece_folder_splits_it_into_subfolders(self):
        self.catalog.update_edition(self.first, {"edition_label": "甲出版社版"})
        add_row(self.google, SHEET_EDITIONS, id="e2", piece_id=self.piece_id, edition_label="乙出版社版")
        folder_id = self.create_folder("e2")
        piece = self.piece_folder()
        self.assertEqual(piece.name, PIECE_FOLDER)
        self.assertEqual(self.names_in(piece.id), ["乙出版社版", "甲出版社版"])
        self.assertEqual(self.google.drive.file(folder_id).parents, (piece.id,))
        self.assertEqual(self.edition_folder(self.first).id, self.original.id)

    def test_a_first_edition_without_a_folder_follows_the_second_into_the_piece_folder(self):
        add_row(self.google, SHEET_PIECES, id="p9", title="春江花月夜", active_edition_id="e9")
        add_row(self.google, SHEET_EDITIONS, id="e9", piece_id="p9", edition_label="舊版")
        second = self.catalog.create_edition(PendingEdition("p9", EditionFields("新版"), root_folder_id=self.root))
        piece = self.google.drive.file(self.edition_folder(second).parents[0])
        self.assertEqual((piece.name, piece.parents), ("春江花月夜", (self.scores(),)))
        self.create_folder("e9", self.another_computer())
        self.assertEqual(self.names_in(piece.id), ["新版", "舊版"])
        self.assertEqual(self.edition_folder("e9").parents, (piece.id,))

    def test_sending_again_after_any_failed_request_creates_one_folder(self):
        for applied in (False, True):
            for number in range(1, 20):
                with self.subTest(failed_request=number, applied=applied):
                    self.setUp()
                    add_row(self.google, SHEET_EDITIONS, id="e2", piece_id=self.piece_id, edition_label="乙出版社版")
                    self.catalog.update_edition(self.first, {"edition_label": "甲出版社版"})
                    pending = PendingEditionFolder("e2", self.root)
                    self.google.fail_at(self.google.requests + number, CatalogErrorKind.OFFLINE, applied=applied)
                    try:
                        folder_id = self.catalog.create_edition_folder(pending)
                    except CatalogError:
                        folder_id = self.catalog.create_edition_folder(pending)
                    piece = self.piece_folder()
                    self.assertEqual(self.names_in(piece.id), ["乙出版社版", "甲出版社版"])
                    self.assertEqual(self.editions()["e2"]["drive_folder_id"], folder_id)

    def test_an_edition_that_already_has_a_folder_keeps_it(self):
        self.assertEqual(self.create_folder(self.first), self.original.id)
        self.assertEqual(self.names_in(self.scores()), [PIECE_FOLDER])

    def test_an_edition_no_longer_in_the_catalog_is_gone(self):
        with self.assertRaises(CatalogError) as caught:
            self.create_folder("e404")
        self.assertEqual(caught.exception.kind, CatalogErrorKind.GONE)


if __name__ == "__main__":
    unittest.main()
