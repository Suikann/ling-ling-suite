# -*- coding: utf-8 -*-
"""
曲目的編曲者與區別的測試：對假 Google 驗證舊譜庫目錄照常讀寫、同名曲目的顯示文字，以及分不出來的曲目建不出來
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.catalog_constants import SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_HEADERS, SHEET_PIECES
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_headers import header_row
from core.constants import LOCALE_ZH_TW, OrchestraType
from fake_google_catalog import FakeGoogle
from services.catalog_service import CatalogService, PendingPlace
from test_catalog_link import records
from test_catalog_service import add_row, empty_catalog

# 加編曲者與區別之前，曲目工作表的欄數
_OLD_PIECE_COLUMNS = 12


class PiecesTestCase(unittest.TestCase):
    """假 Google 裡有譜庫根資料夾與兩位作曲家"""

    def setUp(self):
        self.google = FakeGoogle()
        empty_catalog(self.google)
        self.root = self.google.drive.add_folder("譜庫")
        self.catalog = CatalogService(self.google.sheets, self.google.drive, sleep=lambda seconds: None)
        add_row(self.google, SHEET_COMPOSERS, id="c1", name="穆索斯基")
        add_row(self.google, SHEET_COMPOSERS, id="c2", name="劉天華", name_short="天華")

    def piece(self, piece_id: str, title: str, **values: str) -> None:
        """在曲目工作表加一首曲目，連同一個版本（e-曲目 ID），讀那處時用"""
        add_row(self.google, SHEET_PIECES, id=piece_id, title=title, active_edition_id=f"e-{piece_id}", **values)
        add_row(self.google, SHEET_EDITIONS, id=f"e-{piece_id}", piece_id=piece_id)

    def shown(self, piece_id: str) -> str:
        """群組連到那首曲目時顯示的曲目（read_place 讀到的）"""
        return self.catalog.read_place(f"e-{piece_id}", "", OrchestraType.CHINESE).piece_title

    def old_catalog(self, *rows: list) -> None:
        """把曲目工作表換成沒有編曲者與區別兩欄的舊表（中文標題列）"""
        header = header_row(SHEET_PIECES, LOCALE_ZH_TW)[:_OLD_PIECE_COLUMNS]
        self.google.sheets.create_tab(SHEET_PIECES, [header, *rows])


class TestOldCatalog(PiecesTestCase):
    """舊的譜庫目錄（曲目工作表沒有新欄位）照常讀寫：讀成空白，寫入時補上標題"""

    def test_pieces_without_the_columns_read_with_a_blank_arranger_and_distinction(self):
        self.old_catalog(["p1", "c1", "展覽會之畫", "", "", "", "", "", "", "", "", "e1"])
        piece = self.catalog.link_targets().pieces[0]
        self.assertEqual((piece.title, piece.arranger, piece.distinction, piece.active_edition_id),
                         ("展覽會之畫", "", "", "e1"))

    def test_creating_a_piece_adds_the_missing_headers_in_the_same_language(self):
        self.old_catalog(["p1", "c1", "展覽會之畫"])
        self.catalog.create_place(
            PendingPlace(title="春江花月夜", arranger="彭修文", root_folder_id=self.root), OrchestraType.CHINESE,
        )
        self.assertEqual(self.google.sheets.rows(SHEET_PIECES)[0], header_row(SHEET_PIECES, LOCALE_ZH_TW))
        self.assertEqual(self.google.sheets.rows(SHEET_PIECES)[0][_OLD_PIECE_COLUMNS:][:2], ["編曲者", "區別"])
        created = next(r for r in records(self.google, SHEET_PIECES) if r["title"] == "春江花月夜")
        self.assertEqual(created["arranger"], "彭修文")

    def test_editing_a_piece_adds_the_missing_headers(self):
        self.old_catalog(["p1", "c1", "展覽會之畫"])
        self.catalog.update_piece("p1", {"arranger": "拉威爾"})
        self.assertEqual(self.google.sheets.rows(SHEET_PIECES)[0], header_row(SHEET_PIECES, LOCALE_ZH_TW))
        self.assertEqual(records(self.google, SHEET_PIECES)[0]["arranger"], "拉威爾")

    def test_any_write_to_an_old_sheet_adds_the_missing_headers(self):
        self.old_catalog(["p1", "c1", "展覽會之畫"])
        self.catalog.update_record(SHEET_PIECES, "p1", {"genre": "管弦"})
        self.catalog.add_rows(self.catalog.new_rows(SHEET_PIECES, [{"title": "將軍令"}]))
        self.assertEqual(self.google.sheets.rows(SHEET_PIECES)[0], header_row(SHEET_PIECES, LOCALE_ZH_TW))
        self.assertEqual([r["title"] for r in records(self.google, SHEET_PIECES)], ["展覽會之畫", "將軍令"])

    def test_a_full_header_row_is_not_written_again(self):
        self.piece("p1", "展覽會之畫")
        writes = len(self.google.sheets.writes)
        self.catalog.update_piece("p1", {"arranger": "拉威爾"})
        self.assertEqual(len(self.google.sheets.writes), writes + 1)
        self.assertEqual([cell for cell, _ in self.google.sheets.writes[-1]], [f"'{SHEET_PIECES}'!M2"])


class TestPieceText(PiecesTestCase):
    """曲目的顯示文字：只有一首叫這個名稱時寫曲名，同名時加上編曲者，沒有編曲者加作曲家，再沒有加區別"""

    def test_a_title_only_one_piece_has_is_shown_alone(self):
        self.piece("p1", "春江花月夜", composer_id="c1", arranger="彭修文")
        self.assertEqual(self.shown("p1"), "春江花月夜")

    def test_namesakes_are_told_apart_by_arranger_then_composer_then_distinction(self):
        self.piece("p1", "展覽會之畫", composer_id="c1", arranger="拉威爾")
        self.piece("p2", "展覽會之畫", composer_id="c1")
        self.piece("p3", "展覽會之畫", distinction="鋼琴版")
        self.assertEqual(self.shown("p1"), "展覽會之畫（拉威爾 編曲）")
        self.assertEqual(self.shown("p2"), "展覽會之畫（穆索斯基）")
        self.assertEqual(self.shown("p3"), "展覽會之畫（鋼琴版）")

    def test_the_composer_is_written_by_the_short_name(self):
        self.piece("p1", "光明行", composer_id="c2")
        self.piece("p2", "光明行", arranger="彭修文")
        self.assertEqual(self.shown("p1"), "光明行（天華）")

    def test_a_distinction_is_added_after_the_arranger(self):
        self.piece("p1", "花好月圓", arranger="彭修文")
        self.piece("p2", "花好月圓", arranger="彭修文", distinction="簡易版")
        self.assertEqual(self.shown("p1"), "花好月圓（彭修文 編曲）")
        self.assertEqual(self.shown("p2"), "花好月圓（彭修文 編曲，簡易版）")

    def test_titles_differing_only_in_surrounding_spaces_are_namesakes(self):
        self.piece("p1", "花好月圓", arranger="彭修文")
        self.piece("p2", " 花好月圓 ", arranger="黃貽鈞")
        self.assertEqual(self.shown("p2"), "花好月圓（黃貽鈞 編曲）")


class TestNewPiece(PiecesTestCase):
    """新建曲目時填編曲者；同名、作曲家與編曲者都相同時，沒填區別建不出來"""

    def test_a_new_piece_keeps_its_arranger_and_distinction(self):
        self.catalog.create_place(
            PendingPlace(title="花好月圓", arranger="彭修文", distinction="簡易版", root_folder_id=self.root),
            OrchestraType.CHINESE,
        )
        piece = records(self.google, SHEET_PIECES)[0]
        self.assertEqual((piece["arranger"], piece["distinction"]), ("彭修文", "簡易版"))

    def test_the_arranger_can_be_unknown(self):
        self.catalog.create_place(
            PendingPlace(title="花好月圓", arranger="不詳", root_folder_id=self.root), OrchestraType.CHINESE,
        )
        self.assertEqual(records(self.google, SHEET_PIECES)[0]["arranger"], "不詳")

    def test_a_namesake_with_the_same_composer_and_arranger_needs_a_distinction(self):
        self.piece("p1", "展覽會之畫", composer_id="c1", arranger="拉威爾")
        before = len(self.google.drive.children(self.root))
        with self.assertRaises(CatalogError) as raised:
            self.catalog.create_place(
                PendingPlace(title=" 展覽會之畫", composer="穆索斯基", arranger="拉威爾", root_folder_id=self.root),
                OrchestraType.CHINESE,
            )
        self.assertEqual(raised.exception.kind, CatalogErrorKind.INDISTINCT)
        self.assertEqual([r["id"] for r in records(self.google, SHEET_PIECES)], ["p1"])
        self.assertEqual(len(records(self.google, SHEET_COMPOSERS)), 2)
        self.assertEqual(len(self.google.drive.children(self.root)), before)

    def test_a_distinction_lets_the_namesake_be_created(self):
        self.piece("p1", "展覽會之畫", composer_id="c1", arranger="拉威爾")
        place = self.catalog.create_place(
            PendingPlace(
                title="展覽會之畫", composer="穆索斯基", arranger="拉威爾", distinction="簡易版",
                root_folder_id=self.root,
            ),
            OrchestraType.CHINESE,
        )
        self.assertEqual(len(records(self.google, SHEET_PIECES)), 2)
        self.assertEqual(place.piece_title, "展覽會之畫（拉威爾 編曲，簡易版）")

    def test_a_different_arranger_or_composer_tells_namesakes_apart(self):
        self.piece("p1", "展覽會之畫", composer_id="c1", arranger="拉威爾")
        self.catalog.create_place(
            PendingPlace(title="展覽會之畫", composer="穆索斯基", arranger="彭修文", root_folder_id=self.root),
            OrchestraType.CHINESE,
        )
        self.catalog.create_place(
            PendingPlace(title="展覽會之畫", composer="穆索斯基", root_folder_id=self.root), OrchestraType.CHINESE,
        )
        self.assertEqual(len(records(self.google, SHEET_PIECES)), 3)

    def test_the_composer_is_matched_by_its_short_name_too(self):
        self.piece("p1", "光明行", composer_id="c2")
        with self.assertRaises(CatalogError) as raised:
            self.catalog.create_place(
                PendingPlace(title="光明行", composer="天華", root_folder_id=self.root), OrchestraType.CHINESE,
            )
        self.assertEqual(raised.exception.kind, CatalogErrorKind.INDISTINCT)


class TestEditPiece(PiecesTestCase):
    """譜庫視窗編輯曲目：改到跟另一首分不出來時不寫入"""

    def test_writes_the_arranger_and_distinction(self):
        self.piece("p1", "展覽會之畫", composer_id="c1")
        self.catalog.update_piece("p1", {"arranger": "不詳", "distinction": "管樂版"})
        piece = records(self.google, SHEET_PIECES)[0]
        self.assertEqual((piece["arranger"], piece["distinction"]), ("不詳", "管樂版"))

    def test_saving_a_piece_unchanged_is_not_a_clash_with_itself(self):
        self.piece("p1", "展覽會之畫", composer_id="c1", arranger="拉威爾")
        self.catalog.update_piece("p1", {"title": "展覽會之畫", "composer_id": "c1", "arranger": "拉威爾"})
        self.assertEqual(records(self.google, SHEET_PIECES)[0]["arranger"], "拉威爾")

    def test_clearing_the_distinction_of_a_namesake_is_refused(self):
        self.piece("p1", "花好月圓", arranger="彭修文")
        self.piece("p2", "花好月圓", arranger="彭修文", distinction="簡易版")
        with self.assertRaises(CatalogError) as raised:
            self.catalog.update_piece("p2", {"distinction": ""})
        self.assertEqual(raised.exception.kind, CatalogErrorKind.INDISTINCT)
        self.assertEqual(records(self.google, SHEET_PIECES)[1]["distinction"], "簡易版")

    def test_a_piece_no_longer_in_the_sheet_is_gone(self):
        with self.assertRaises(CatalogError) as raised:
            self.catalog.update_piece("gone", {"arranger": "拉威爾"})
        self.assertEqual(raised.exception.kind, CatalogErrorKind.GONE)


if __name__ == "__main__":
    unittest.main()
