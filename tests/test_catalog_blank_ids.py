# -*- coding: utf-8 -*-
"""
手動加的列補上編號的測試：編號留空或跟前面重複的列、作曲家編號欄直接填名稱的曲目，對假 Google 驗證

打開譜庫視窗或連著譜庫的專案時先整理（CatalogService.open_with）再讀取，整理寫不進去時照樣讀得到，
沒有編號的列不能編輯，不會寫到別的列。
"""
import itertools
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.catalog_constants import (
    SHEET_COMPOSERS, SHEET_CONCERTS, SHEET_DURATIONS, SHEET_EDITIONS, SHEET_HEADERS, SHEET_INSTRUMENTATION_LOG, SHEET_MOVEMENTS,
    SHEET_PARTS, SHEET_PERFORMANCES, SHEET_PIECES, SHEET_SECTIONS,
)
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_models import DriveFile, EditionFields
from core.catalog_pages import PAGES
from core.constants import OrchestraType
from services.catalog_service import (
    CatalogService, PendingEdition, PendingEditionFolder, PendingPlace, PendingRegistration,
)
from test_catalog_service import CatalogTestCase, add_row


class BlankIdTestCase(CatalogTestCase):
    """編號依序抽成 n1、n2…的譜庫服務，「譜庫」是根資料夾"""

    def setUp(self):
        super().setUp()
        self.root = self.google.drive.add_folder("譜庫")
        numbers = itertools.count(1)
        self.catalog = CatalogService(
            self.google.sheets, self.google.drive, sleep=self.waits.append, new_id=lambda: f"n{next(numbers)}",
        )

    def records(self, sheet: str) -> list:
        """工作表目前每一列有內容的欄位（欄位名稱對值）"""
        return [
            {name: value for name, value in zip(SHEET_HEADERS[sheet], row) if value}
            for row in self.google.sheets.rows(sheet)[1:]
        ]

    def column(self, sheet: str, name: str) -> list:
        """工作表目前每一列某一欄的值"""
        return [record.get(name, "") for record in self.records(sheet)]


class TestBlankIds(BlankIdTestCase):
    """編號留空而有內容的列"""

    def test_two_pieces_without_ids_each_get_one_and_editing_the_second_leaves_the_first_alone(self):
        add_row(self.google, SHEET_PIECES, title="花好月圓")
        add_row(self.google, SHEET_PIECES, title="將軍令")
        self.catalog.open_with(lambda: None).error
        first, second = self.catalog.overview(self.root).pieces
        self.catalog.update_piece(second.id, {"notes": "適合迎新"})
        self.assertEqual(self.records(SHEET_PIECES), [
            {"id": "n1", "title": "花好月圓"}, {"id": "n2", "title": "將軍令", "notes": "適合迎新"},
        ])

    def test_every_sheet_people_add_rows_to_gets_ids_and_empty_rows_do_not(self):
        rows = {
            SHEET_PIECES: {"title": "花好月圓"}, SHEET_COMPOSERS: {"name": "黃貽鈞"}, SHEET_EDITIONS: {"publisher": "甲"},
            SHEET_MOVEMENTS: {"name": "慢板"}, SHEET_PARTS: {"instrument_name": "琵琶"},
            SHEET_PERFORMANCES: {"venue": "中山堂"}, SHEET_DURATIONS: {"piece_id": "p1", "seconds": "270"},
            SHEET_SECTIONS: {"instrument": "琵琶", "section": "彈撥"},
        }
        for sheet, values in rows.items():
            self.google.sheets.create_tab(sheet, [SHEET_HEADERS[sheet], ["", " "]])
            add_row(self.google, sheet, **values)
        self.catalog.open_with(lambda: None).error
        for sheet, values in rows.items():
            with self.subTest(sheet=sheet):
                blank, filled = self.google.sheets.rows(sheet)[1:]
                self.assertEqual("".join(blank).strip(), "")
                self.assertTrue(filled[0])
                self.assertEqual({k: v for k, v in self.records(sheet)[1].items() if k not in ("id", "concert_id")}, values)

    def test_logs_only_the_program_writes_are_left_alone(self):
        add_row(self.google, SHEET_INSTRUMENTATION_LOG, voice="琵琶")
        before = self.google.sheets.rows(SHEET_INSTRUMENTATION_LOG)
        self.catalog.open_with(lambda: None).error
        self.assertEqual(self.google.sheets.rows(SHEET_INSTRUMENTATION_LOG), before)

    def test_a_new_id_never_repeats_one_in_the_sheet(self):
        add_row(self.google, SHEET_PIECES, id="n1", title="花好月圓")
        add_row(self.google, SHEET_PIECES, title="將軍令")
        self.catalog.open_with(lambda: None).error
        self.assertEqual(self.column(SHEET_PIECES, "id"), ["n1", "n2"])

    def test_a_catalog_missing_the_newer_sheets_and_columns_gets_them_and_its_rows_get_ids(self):
        for sheet in (SHEET_DURATIONS, SHEET_SECTIONS, SHEET_PERFORMANCES):
            self.google.sheets.delete_tab(sheet)
        tabs, header = self.google.sheets.tabs(), SHEET_HEADERS[SHEET_PIECES]
        self.google.sheets.create_tab(SHEET_PIECES, [header[:12], ["", "", "花好月圓"]])
        self.catalog.open_with(lambda: None).error
        self.assertEqual(self.column(SHEET_PIECES, "id"), ["n1"])
        self.assertEqual(self.google.sheets.rows(SHEET_PIECES)[0], header)
        self.assertEqual(
            set(self.google.sheets.tabs()) - set(tabs),
            {*(page.title for page in PAGES), SHEET_DURATIONS, SHEET_SECTIONS, SHEET_PERFORMANCES},
        )
        self.assertEqual(self.google.sheets.is_hidden(SHEET_PERFORMANCES), True)


class TestCopiedRows(BlankIdTestCase):
    """複製一列來改、編號跟原本那列重複的列"""

    def setUp(self):
        super().setUp()
        add_row(self.google, SHEET_PIECES, id="p1", title="花好月圓", active_edition_id="e1")
        add_row(self.google, SHEET_EDITIONS, id="e1", piece_id="p1", publisher="甲", drive_folder_id="f1", source_folder_id="s1")
        add_row(self.google, SHEET_PARTS, id="t1", edition_id="e1", instrument_name="二胡 I", drive_file_id="d1", file_name="二胡 I.pdf")

    def test_the_later_row_is_a_new_piece_and_the_original_keeps_its_editions_and_parts(self):
        before = self.catalog.piece_detail("p1")
        add_row(self.google, SHEET_PIECES, id="p1", title="將軍令", active_edition_id="e1")
        self.catalog.open_with(lambda: None).error
        self.assertEqual(self.catalog.piece_detail("p1"), before)
        copy = self.catalog.piece_detail("n1")
        self.assertEqual((copy.piece.title, copy.editions), ("將軍令", []))

    def test_a_copied_edition_does_not_share_the_original_folder(self):
        add_row(self.google, SHEET_EDITIONS, id="e1", piece_id="p1", publisher="乙", drive_folder_id="f1", source_folder_id="s1")
        add_row(self.google, SHEET_EDITIONS, id="e1", piece_id="p1", publisher="丙", drive_folder_id="f3")
        self.catalog.open_with(lambda: None).error
        self.assertEqual(self.records(SHEET_EDITIONS), [
            {"id": "e1", "piece_id": "p1", "publisher": "甲", "drive_folder_id": "f1", "source_folder_id": "s1"},
            {"id": "n1", "piece_id": "p1", "publisher": "乙"},
            {"id": "n2", "piece_id": "p1", "publisher": "丙", "drive_folder_id": "f3"},
        ])

    def test_a_copied_part_does_not_share_the_original_file(self):
        add_row(self.google, SHEET_PARTS, id="t1", edition_id="e1", instrument_name="二胡 II", drive_file_id="d1", file_name="二胡 I.pdf")
        self.catalog.open_with(lambda: None).error
        self.assertEqual(self.records(SHEET_PARTS), [
            {"id": "t1", "edition_id": "e1", "instrument_name": "二胡 I", "drive_file_id": "d1", "file_name": "二胡 I.pdf"},
            {"id": "n1", "edition_id": "e1", "instrument_name": "二胡 II"},
        ])

    def test_a_copied_performance_or_concert_is_not_on_huaxia(self):
        """華夏上的譜與資料夾是原本那一筆的，複製出來的還沒發過"""
        for sheet, shared in (
            (SHEET_CONCERTS, {"huaxia_folder_id": "h1", "huaxia_event_ids": "e7"}),
            (SHEET_PERFORMANCES, {"huaxia_piece_id": "h2", "huaxia_parts": "{}", "published": "2026-12-20"}),
        ):
            with self.subTest(sheet=sheet):
                about = {"concert_id": "x1", "piece_id": "p1"} if sheet == SHEET_PERFORMANCES else {"name": "夏季公演"}
                add_row(self.google, sheet, id="x1", **about, **shared)
                add_row(self.google, sheet, id="x1", **about, **shared)
                self.catalog.open_with(lambda: None).error
                original, copy = self.records(sheet)
                self.assertEqual({key: original.get(key) for key in shared}, shared)
                self.assertEqual({key: copy.get(key, "") for key in shared}, dict.fromkeys(shared, ""))

    def test_a_duration_copied_for_another_edition_belongs_to_the_piece_of_that_edition(self):
        add_row(self.google, SHEET_PIECES, id="p2", title="將軍令")
        add_row(self.google, SHEET_EDITIONS, id="e2", piece_id="p2")
        add_row(self.google, SHEET_DURATIONS, id="d1", edition_id="e1", seconds="270", piece_id="p1")
        add_row(self.google, SHEET_DURATIONS, id="d1", edition_id="e2", seconds="180", piece_id="p1")
        self.catalog.open_with(lambda: None).error
        seconds = [listing.duration_seconds for listing in self.catalog.overview(self.root).listings]
        self.assertEqual(seconds, [270, 180])


class TestComposerNames(BlankIdTestCase):
    """作曲家編號欄直接填名稱的曲目"""

    def setUp(self):
        super().setUp()
        add_row(self.google, SHEET_COMPOSERS, id="c1", name="Modest Mussorgsky", name_short="穆索斯基")

    def listed(self) -> list:
        """曲目清單每一列的作曲"""
        return [listing.composer for listing in self.catalog.overview(self.root).listings]

    def test_a_name_becomes_the_id_of_the_composer_it_matches_in_full_or_short(self):
        for name in ("穆索斯基", " modest mussorgsky ", "c1"):
            add_row(self.google, SHEET_PIECES, title=f"展覽會之畫 {name}", composer_id=name)
        self.catalog.open_with(lambda: None).error
        self.assertEqual(self.column(SHEET_PIECES, "composer_id"), ["c1", "c1", "c1"])
        self.assertEqual(self.listed(), ["穆索斯基"] * 3)
        self.assertEqual(self.column(SHEET_COMPOSERS, "id"), ["c1"])

    def test_an_unknown_name_is_added_once_for_all_its_pieces(self):
        for title, name in (("花好月圓", "黃貽鈞"), ("良宵", "劉天華"), ("別首", " 黃貽鈞")):
            add_row(self.google, SHEET_PIECES, title=title, composer_id=name)
        self.catalog.open_with(lambda: None).error
        self.assertEqual(self.listed(), ["黃貽鈞", "劉天華", "黃貽鈞"])
        self.assertEqual(self.column(SHEET_COMPOSERS, "name"), ["Modest Mussorgsky", "黃貽鈞", "劉天華"])

    def test_a_name_matches_a_composer_added_by_hand_without_an_id(self):
        add_row(self.google, SHEET_COMPOSERS, name="黃貽鈞")
        add_row(self.google, SHEET_PIECES, title="花好月圓", composer_id="黃貽鈞")
        self.catalog.open_with(lambda: None).error
        self.assertEqual(self.listed(), ["黃貽鈞"])
        self.assertEqual(self.column(SHEET_COMPOSERS, "name"), ["Modest Mussorgsky", "黃貽鈞"])

    def test_the_id_of_a_composer_no_longer_in_the_catalog_is_not_taken_for_a_name(self):
        gone = ["3f9a0c1e", "3f9a0c1e77d24b10"]  # 直接寫試算表的抽 8 碼，譜庫核心抽 16 碼
        for composer_id in gone:
            add_row(self.google, SHEET_PIECES, id=f"p-{composer_id}", title="花好月圓", composer_id=composer_id)
        before = self.records(SHEET_COMPOSERS)
        self.catalog.open_with(lambda: None).error
        self.assertEqual(self.column(SHEET_PIECES, "composer_id"), gone)
        self.assertEqual(self.records(SHEET_COMPOSERS), before)


class TestWriting(BlankIdTestCase):
    """整理的寫入：一個請求、全成或全不成、重送不重複，沒有要整理的就不寫"""

    def fill(self, count: int = 1) -> None:
        """加 count 首沒有編號、作曲家填名稱的曲目，各有一個沒有編號的版本"""
        for n in range(count):
            add_row(self.google, SHEET_PIECES, title=f"曲{n}", composer_id=f"作曲家{n}")
            add_row(self.google, SHEET_EDITIONS, piece_id=f"p{n}")

    def contents(self) -> dict:
        """每張工作表目前的內容"""
        return {sheet: self.google.sheets.rows(sheet) for sheet in self.google.sheets.tabs()}

    def test_nothing_is_written_when_nothing_is_missing_or_a_second_time(self):
        self.fill()
        self.catalog.open_with(lambda: None).error
        self.assertEqual(len(self.google.sheets.writes), 1)
        self.catalog.open_with(lambda: None).error
        self.assertEqual(len(self.google.sheets.writes), 1)

    def test_a_failed_write_changes_nothing(self):
        self.fill()
        before = self.contents()
        self.google.sheets.fail_write(1, CatalogErrorKind.OFFLINE)
        self.assertEqual(self.catalog.open_with(lambda: None).error.kind, CatalogErrorKind.OFFLINE)
        self.assertEqual(self.contents(), before)

    def test_retrying_after_a_lost_response_adds_no_composer_and_keeps_the_ids(self):
        self.fill()
        self.google.sheets.fail_write(1, CatalogErrorKind.OFFLINE, applied=True)
        self.assertEqual(self.catalog.open_with(lambda: None).error.kind, CatalogErrorKind.OFFLINE)
        written = self.contents()
        self.catalog.open_with(lambda: None).error
        self.assertEqual(self.contents(), written)
        self.assertEqual(self.column(SHEET_COMPOSERS, "name"), ["作曲家0"])

    def test_the_request_count_does_not_grow_with_the_number_of_rows(self):
        self.fill(200)
        self.catalog.open_with(lambda: None).error
        # 列出工作表名稱、讀、寫各一次
        self.assertEqual(self.google.requests, 3)


class TestUnfilledIds(BlankIdTestCase):
    """補編號寫不進去：照樣讀得到，沒有編號的列不能編輯，不會寫到別的列"""

    def setUp(self):
        super().setUp()
        add_row(self.google, SHEET_PIECES, id="p1", title="良宵")
        add_row(self.google, SHEET_PIECES, title="花好月圓", duration_minutes="4")
        add_row(self.google, SHEET_PIECES, title="將軍令", duration_minutes="3")
        add_row(self.google, SHEET_PIECES, id="p1", title="月夜")
        add_row(self.google, SHEET_EDITIONS, id="e1", piece_id="p1", publisher="甲")
        add_row(self.google, SHEET_EDITIONS, piece_id="p1", publisher="乙")
        add_row(self.google, SHEET_MOVEMENTS, piece_id="p1", name="慢板")
        add_row(self.google, SHEET_PERFORMANCES, piece_id="p1", venue="中山堂")
        add_row(self.google, SHEET_PARTS, id="t1", edition_id="e1", instrument_name="琵琶")
        add_row(self.google, SHEET_COMPOSERS, name="黃貽鈞")
        self.google.sheets.fail_write(1, CatalogErrorKind.NO_PERMISSION)
        self.opened = self.catalog.open_with(lambda: self.catalog.overview(self.root))
        self.unnumbered = [piece for piece in self.opened.value.pieces if piece.id != "p1"]
        self.detail = self.catalog.piece_detail("p1")

    def test_the_catalog_is_read_and_the_failure_is_reported(self):
        self.assertEqual(self.opened.error.kind, CatalogErrorKind.NO_PERMISSION)
        self.assertEqual(
            [(listing.text, listing.duration_seconds) for listing in self.opened.value.listings],
            [("良宵", None), ("花好月圓", 240), ("將軍令", 180), ("月夜", None)],
        )
        self.assertEqual([self.catalog.piece_detail(p.id).piece.title for p in self.unnumbered], ["花好月圓", "將軍令", "月夜"])

    def test_rows_without_an_id_cannot_be_edited_deleted_or_referred_to(self):
        piece, copy = self.unnumbered[1].id, self.unnumbered[2].id
        edition, movement = self.detail.editions[1].id, self.detail.movements[0].id
        performance = self.detail.performances[0].id
        voice = {"琵琶": DriveFile("d1", "琵琶.pdf")}
        attempts = {
            "piece": lambda: self.catalog.update_piece(piece, {"notes": "x"}),
            "copied piece": lambda: self.catalog.update_piece(copy, {"notes": "x"}),
            "duration": lambda: self.catalog.set_piece_duration(piece, 100, "me"),
            "composer": lambda: self.catalog.create_place(
                PendingPlace("新曲", composer="黃貽鈞", root_folder_id=self.root), OrchestraType.CHINESE),
            "edition": lambda: self.catalog.update_edition(edition, {"notes": "x"}),
            "edition folder": lambda: self.catalog.create_edition_folder(PendingEditionFolder(edition, self.root)),
            "new edition": lambda: self.catalog.create_edition(PendingEdition(piece, EditionFields("新版"), {}, self.root)),
            "active edition": lambda: self.catalog.update_record(SHEET_PIECES, "p1", {"active_edition_id": edition}),
            "register": lambda: self.catalog.register_files(PendingRegistration(edition, "", voice, add_voices=True)),
            "place": lambda: self.catalog.read_place(edition, "", OrchestraType.CHINESE),
            "movement place": lambda: self.catalog.edition_page("e1", movement, OrchestraType.CHINESE),
            "performance": lambda: self.catalog.update_record(SHEET_PERFORMANCES, performance, {"venue": "x"}),
            "new performance": lambda: self.catalog.add_rows(
                self.catalog.new_rows(SHEET_PERFORMANCES, [{"piece_id": piece}])),
            "delete piece": lambda: self.catalog.delete_piece(piece),
            "delete movement": lambda: self.catalog.delete_movement(movement),
            "delete performance": lambda: self.catalog.delete_record(SHEET_PERFORMANCES, performance),
        }
        before = {sheet: self.google.sheets.rows(sheet) for sheet in self.google.sheets.tabs()}
        drive = self.google.drive.everything()
        for name, attempt in attempts.items():
            with self.subTest(name):
                with self.assertRaises(CatalogError) as raised:
                    attempt()
                self.assertEqual(raised.exception.kind, CatalogErrorKind.UNNUMBERED)
        self.assertEqual({sheet: self.google.sheets.rows(sheet) for sheet in self.google.sheets.tabs()}, before)
        self.assertEqual(self.google.drive.everything(), drive)

    def test_deleting_the_original_keeps_the_copied_row_even_when_the_response_is_lost(self):
        self.google.sheets.fail_write(1, CatalogErrorKind.OFFLINE, applied=True)
        with self.assertRaises(CatalogError):
            self.catalog.delete_piece("p1")
        self.catalog.delete_piece("p1")
        self.assertEqual(self.column(SHEET_PIECES, "title"), ["花好月圓", "將軍令", "月夜"])
        self.assertEqual(self.records(SHEET_EDITIONS) + self.records(SHEET_MOVEMENTS) + self.records(SHEET_PARTS), [])

    def test_a_catalog_that_cannot_be_read_is_an_error(self):
        self.google.fail_next(CatalogErrorKind.OFFLINE)
        with self.assertRaises(CatalogError) as raised:
            self.catalog.open_with(lambda: self.catalog.overview(self.root))
        self.assertEqual(raised.exception.kind, CatalogErrorKind.OFFLINE)


if __name__ == "__main__":
    unittest.main()
