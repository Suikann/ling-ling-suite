# -*- coding: utf-8 -*-
"""
譜庫視窗曲目清單的測試：對假 Google 驗證總覽讀出的每首曲目（顯示文字、作曲家、編曲者、編制、上次演出）、
以曲名、作曲家、編曲者搜尋，「樂譜」裡還沒登記的資料夾，以及請求數不隨曲目數增加
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.catalog_constants import (
    SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PERFORMANCES, SHEET_PIECES, SHEET_SECTIONS,
)
from core.catalog_list import instrumentation_by_section, instrumentation_text, listing_matches
from core.constants import OrchestraType
from fake_google_catalog import FakeGoogle
from services.catalog_service import CatalogService
from test_catalog_service import add_row, empty_catalog


class PieceListTestCase(unittest.TestCase):
    """假 Google 裡有譜庫根資料夾、記在社團設定的「樂譜」與三位作曲家"""

    def setUp(self):
        self.google = FakeGoogle()
        empty_catalog(self.google)
        self.root = self.google.drive.add_folder("譜庫")
        self.catalog = CatalogService(self.google.sheets, self.google.drive, sleep=lambda seconds: None)
        self.scores = self.catalog.scores_folder(self.root)
        add_row(self.google, SHEET_COMPOSERS, id="c1", name="穆索斯基")
        add_row(self.google, SHEET_COMPOSERS, id="c2", name="Modest Mussorgsky", name_short="Mussorgsky")
        add_row(self.google, SHEET_COMPOSERS, id="c3", name="黃貽鈞")

    def piece(self, piece_id: str, title: str, **values: str) -> str:
        """加一首曲目與它使用中的版本（e-曲目 ID，資料夾建在「樂譜」裡），回傳版本資料夾的 ID"""
        folder = self.google.drive.add_folder(title, self.scores)
        add_row(self.google, SHEET_PIECES, id=piece_id, title=title, active_edition_id=f"e-{piece_id}", **values)
        add_row(self.google, SHEET_EDITIONS, id=f"e-{piece_id}", piece_id=piece_id, drive_folder_id=folder)
        return folder

    def voice(self, edition_id: str, name: str, order: str, movement_id: str = "", **values: str) -> None:
        """在一處的樂器表加一個聲部"""
        add_row(self.google, SHEET_PARTS, id=f"{edition_id}-{movement_id}-{name}", edition_id=edition_id,
                movement_id=movement_id, instrument_name=name, sort_order=order, **values)

    def listings(self, orchestra_type: OrchestraType = OrchestraType.CHINESE) -> dict:
        """總覽讀到的曲目清單：曲目 ID → 那一列"""
        overview = self.catalog.overview(self.root, orchestra_type)
        return {listing.piece.id: listing for listing in overview.listings}


class TestPieces(PieceListTestCase):
    """清單列出譜庫目錄裡的每首曲目，同名的以共用的顯示文字分開"""

    def test_every_piece_is_listed_with_its_display_text_composer_and_arranger(self):
        self.piece("p1", "展覽會之畫", composer_id="c1")
        self.piece("p2", "展覽會之畫", composer_id="c1", arranger="拉威爾")
        self.piece("p3", "花好月圓", composer_id="c3", arranger="彭修文")
        listings = self.catalog.overview(self.root).listings
        self.assertEqual(
            [(l.text, l.composer, l.piece.arranger) for l in listings],
            [("展覽會之畫（穆索斯基）", "穆索斯基", ""), ("展覽會之畫（拉威爾 編曲）", "穆索斯基", "拉威爾"),
             ("花好月圓", "黃貽鈞", "彭修文")],
        )

    def test_a_piece_without_an_edition_is_still_listed(self):
        add_row(self.google, SHEET_PIECES, id="p1", title="將軍令")
        self.assertEqual([l.text for l in self.catalog.overview(self.root).listings], ["將軍令"])


class TestSearch(PieceListTestCase):
    """搜尋比對曲名、作曲家（全名或簡稱）、編曲者與區別的任一段文字，不分大小寫"""

    def setUp(self):
        super().setUp()
        self.piece("p1", "展覽會之畫", composer_id="c1")
        self.piece("p2", "展覽會之畫", composer_id="c1", arranger="拉威爾")
        self.piece("p3", "花好月圓", composer_id="c3", arranger="彭修文", distinction="簡易版")
        self.piece("p4", "Night on Bald Mountain", composer_id="c2")

    def found(self, query: str) -> list:
        """搜尋 query 找到的曲目 ID"""
        return [l.piece.id for l in self.catalog.overview(self.root).listings if listing_matches(l, query)]

    def test_a_composer_finds_all_his_pieces_including_ones_arranged_by_others(self):
        self.assertEqual(self.found("穆索斯基"), ["p1", "p2"])

    def test_part_of_a_title_arranger_or_distinction_finds_the_piece(self):
        self.assertEqual(
            (self.found("覽會"), self.found("拉威"), self.found("彭修文"), self.found("簡易")),
            (["p1", "p2"], ["p2"], ["p3"], ["p3"]),
        )

    def test_the_composers_full_name_or_short_name_ignoring_case(self):
        self.assertEqual((self.found("modest"), self.found("MUSSORGSKY"), self.found("bald")), (["p4"], ["p4"], ["p4"]))

    def test_an_empty_query_finds_every_piece(self):
        self.assertEqual(self.found("  "), ["p1", "p2", "p3", "p4"])


class TestInstrumentation(PieceListTestCase):
    """每列的編制取自使用中的版本的樂器表：依樂器表順序列出聲部與人數，滑鼠停留時依聲部組分組"""

    def test_voices_follow_the_instrument_list_order_with_their_headcounts(self):
        self.piece("p1", "花好月圓")
        self.voice("e-p1", "琵琶", "2", headcount_min="2")
        self.voice("e-p1", "曲笛", "1", headcount_min="2")
        self.voice("e-p1", "二胡 I", "3", headcount_min="6", headcount_max="8")
        self.voice("e-p1", "揚琴", "4", headcount_min="1")
        self.voice("e-p1", "", "5", is_score="TRUE")
        self.voice("e-p1", "中胡", "6")
        self.assertEqual(instrumentation_text(self.listings()["p1"]), "曲笛×2、琵琶×2、二胡 I×6-8、揚琴、中胡")

    def test_the_active_edition_is_listed_not_another(self):
        self.piece("p1", "花好月圓")
        add_row(self.google, SHEET_EDITIONS, id="e-other", piece_id="p1")
        self.voice("e-other", "高胡", "1")
        self.voice("e-p1", "柳琴", "1")
        self.assertEqual(instrumentation_text(self.listings()["p1"]), "柳琴")

    def test_a_piece_split_into_movements_lists_every_voice_once_in_movement_order(self):
        self.piece("p1", "瑤族舞曲")
        add_row(self.google, SHEET_MOVEMENTS, id="m2", piece_id="p1", movement_number="2", sort_order="2")
        add_row(self.google, SHEET_MOVEMENTS, id="m1", piece_id="p1", movement_number="1", sort_order="1")
        self.voice("e-p1", "笙", "1", "m2")
        self.voice("e-p1", "二胡 I", "2", "m2", headcount_min="8")
        self.voice("e-p1", "曲笛", "1", "m1")
        self.voice("e-p1", "二胡 I", "2", "m1", headcount_min="6")
        self.assertEqual(instrumentation_text(self.listings()["p1"]), "曲笛、二胡 I×8、笙")

    def test_without_an_instrument_list_the_written_instrumentation_is_shown(self):
        self.piece("p1", "春江花月夜", instrumentation="絲竹樂隊")
        self.piece("p2", "將軍令")
        listings = self.listings()
        self.assertEqual((instrumentation_text(listings["p1"]), instrumentation_text(listings["p2"])), ("絲竹樂隊", ""))

    def test_the_full_instrumentation_is_grouped_by_section_in_instrument_list_order(self):
        self.piece("p1", "花好月圓")
        for order, name in enumerate(["曲笛", "笙", "琵琶", "大鼓", "二胡 I", "大提琴"], start=1):
            self.voice("e-p1", name, str(order), headcount_min="2" if name == "二胡 I" else "")
        add_row(self.google, SHEET_SECTIONS, id="s1", orchestra_type=OrchestraType.CHINESE.value,
                instrument="大提琴", section="拉弦")
        self.assertEqual(
            instrumentation_by_section(self.listings()["p1"]),
            "吹管｜曲笛 笙\n彈撥｜琵琶\n打擊｜大鼓\n拉弦｜二胡 I×2 大提琴",
        )


class TestLastPerformed(PieceListTestCase):
    """上次演出是演出紀錄裡狀態為已演出的最晚日期"""

    def test_the_latest_performed_date_is_shown_and_planned_ones_are_not(self):
        self.piece("p1", "花好月圓")
        self.piece("p2", "將軍令")
        add_row(self.google, SHEET_PERFORMANCES, id="r1", piece_id="p1", performance_date="2024-05-11", status="performed")
        add_row(self.google, SHEET_PERFORMANCES, id="r2", piece_id="p1", performance_date="2025-12-20", status="performed")
        add_row(self.google, SHEET_PERFORMANCES, id="r3", piece_id="p1", performance_date="2027-01-01", status="planned")
        add_row(self.google, SHEET_PERFORMANCES, id="r4", piece_id="p2", performance_date="2025-01-01", status="cancelled")
        listings = self.listings()
        self.assertEqual((listings["p1"].last_performed, listings["p2"].last_performed), ("2025-12-20", ""))


class TestUnregisteredFolders(PieceListTestCase):
    """「樂譜」裡沒有版本指向的資料夾列為還沒登記；「雜項」與已登記曲目的資料夾不算"""

    def test_folders_in_the_scores_folder_without_an_edition_are_listed(self):
        self.piece("p1", "花好月圓")
        self.google.drive.add_folder("江河水", self.scores)
        self.google.drive.add_folder("將軍令 舊版", self.scores)
        self.google.drive.add_file("散落.pdf", self.scores)
        self.google.drive.add_folder("根目錄的舊資料夾", self.root)
        overview = self.catalog.overview(self.root)
        self.assertEqual([f.name for f in overview.unregistered], ["將軍令 舊版", "江河水"])

    def test_the_misc_folder_is_never_listed_even_when_moved_into_the_scores_folder(self):
        misc = self.catalog.misc_folder(self.root)
        self.google.drive.rename_or_move(misc, add_parent=self.scores, remove_parents=[self.root])
        self.google.drive.add_folder("江河水", self.scores)
        self.assertEqual([f.name for f in self.catalog.overview(self.root).unregistered], ["江河水"])

    def test_a_piece_folder_holding_its_edition_folders_is_registered(self):
        piece_folder = self.google.drive.add_folder("展覽會之畫（拉威爾 編曲）", self.scores)
        first = self.google.drive.add_folder("甲出版社版", piece_folder)
        second = self.google.drive.add_folder("乙出版社版", piece_folder)
        add_row(self.google, SHEET_PIECES, id="p1", title="展覽會之畫", active_edition_id="e1")
        add_row(self.google, SHEET_EDITIONS, id="e1", piece_id="p1", drive_folder_id=first)
        add_row(self.google, SHEET_EDITIONS, id="e2", piece_id="p1", drive_folder_id=second)
        self.google.drive.add_folder("江河水", self.scores)
        self.assertEqual([f.name for f in self.catalog.overview(self.root).unregistered], ["江河水"])

    def test_nothing_is_listed_before_there_is_a_scores_folder(self):
        google = FakeGoogle()
        empty_catalog(google)
        root = google.drive.add_folder("譜庫")
        google.drive.add_folder("江河水", root)
        catalog = CatalogService(google.sheets, google.drive, sleep=lambda seconds: None)
        self.assertEqual(catalog.overview(root).unregistered, [])


class TestRequests(PieceListTestCase):
    """讀取清單的請求數不隨曲目數增加"""

    def fill(self, count: int) -> None:
        """加 count 首曲目，每首有版本、兩個聲部與一筆演出紀錄（版本資料夾都在「樂譜」外面）"""
        for n in range(count):
            add_row(self.google, SHEET_PIECES, id=f"x{n}", title=f"曲{n}", active_edition_id=f"y{n}")
            add_row(self.google, SHEET_EDITIONS, id=f"y{n}", piece_id=f"x{n}",
                    drive_folder_id=self.google.drive.add_folder(f"曲{n}", self.root))
            self.voice(f"y{n}", "琵琶", "1")
            self.voice(f"y{n}", "二胡 I", "2")
            add_row(self.google, SHEET_PERFORMANCES, id=f"r{n}", piece_id=f"x{n}", status="performed")

    def requests(self) -> int:
        """讀一次總覽的請求數"""
        self.google.requests = 0
        self.catalog.overview(self.root)
        return self.google.requests

    def test_reading_the_list_takes_the_same_requests_for_few_or_many_pieces(self):
        self.google.drive.add_folder("江河水", self.scores)
        self.fill(1)
        few = self.requests()
        self.fill(30)
        self.assertEqual(self.requests(), few)

    def test_the_list_and_unregistered_folders_take_four_requests(self):
        self.google.drive.add_folder("江河水", self.scores)
        self.fill(5)
        # 列出工作表名稱、讀試算表、列出「樂譜」、找還沒登記的資料夾裡有沒有版本資料夾
        self.assertEqual(self.requests(), 4)


if __name__ == "__main__":
    unittest.main()
