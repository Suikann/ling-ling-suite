# -*- coding: utf-8 -*-
"""
舊譜批次登記的測試：對假 Google 驗證公演資料夾列成的計畫（曲名、認出的聲部、認不出的檔）、照計畫複製進「樂譜」並登記，
原檔不動、取消勾選的不動、沒分享時說明，以及回應沒收到、中途失敗或取消後再按一次只補缺的
"""
import hashlib
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.bulk_register import FileRole, mark_twins, replacement, song_clash, song_edition_names
from core.catalog_constants import (
    SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_HEADERS, SHEET_MOVEMENTS, SHEET_OVERVIEW, SHEET_PARTS, SHEET_PIECES,
)
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_models import EditionFields
from core.constants import LOCALE_ZH_TW, OrchestraType
from core.deposit import DepositAction, DepositSource, GroupSources, plan_group
from fake_google_catalog import FakeGoogle
from services.catalog_service import CatalogService, PendingBulkRegister
from test_catalog_folders import SCORES_KEY, catalog_in
from test_catalog_link import records
from test_catalog_service import add_row
from tests.registered_files import wrong_contents


class BulkTestCase(unittest.TestCase):
    """假 Google 裡有中文標題的空譜庫目錄、譜庫根資料夾，與別人分享給譜庫帳號的公演資料夾（兩首曲目）"""

    def setUp(self):
        self.google = FakeGoogle()
        catalog_in(self.google, LOCALE_ZH_TW)
        self.root = self.google.drive.add_folder("譜庫")
        self.concert = self.google.drive.add_folder("113-1公演樂譜")
        self.moon = self.google.drive.add_folder("《花好月圓》", self.concert)
        for name in ("花好月圓 總譜.pdf", "花好月圓 梆笛.pdf", "花好月圓 二胡I.pdf", "花好月圓 練習.pdf"):
            self.google.drive.add_file(name, self.moon, content=name.encode())
        self.google.drive.add_file("花好月圓.sib", self.moon, mime_type="application/octet-stream")
        self.general = self.google.drive.add_folder("將軍令", self.concert)
        for name in ("將軍令-琵琶.pdf", "將軍令-大鼓.pdf"):
            self.google.drive.add_file(name, self.general, content=name.encode())
        self.catalog = self.another_computer()

    def another_computer(self) -> CatalogService:
        """接同一個假 Google 的另一個譜庫服務（程式重開、換一台電腦）"""
        return CatalogService(self.google.sheets, self.google.drive, sleep=lambda seconds: None)

    def plan(self, catalog: CatalogService = None):
        """讀公演資料夾的計畫"""
        return (catalog or self.catalog).bulk_register_plan(self.concert)

    @staticmethod
    def song(plan, title: str):
        """計畫裡曲名是 title 的曲目"""
        return next(song for song in plan.songs if song.title == title)

    def register(self, plan, catalog: CatalogService = None, pending: PendingBulkRegister = None):
        """照計畫登記，回傳用的 pending（失敗時以它重送）"""
        pending = pending or PendingBulkRegister(plan, self.root)
        (catalog or self.catalog).bulk_register(pending)
        return pending

    def scores(self) -> str:
        """社團設定記的「樂譜」"""
        rows = self.google.sheets.rows("社團設定")
        return next(row[1] for row in rows[1:] if row[0] == SCORES_KEY)

    def names_in(self, folder_id: str) -> list:
        """資料夾裡各項的名稱，依名稱排序"""
        return sorted(f.name for f in self.google.drive.children(folder_id))

    def piece_folder(self, title: str) -> str:
        """曲名是 title 的曲目的版本記的資料夾"""
        piece = next(row for row in records(self.google, SHEET_PIECES) if row["title"] == title)
        edition = next(row for row in records(self.google, SHEET_EDITIONS) if row["piece_id"] == piece["id"])
        return edition["drive_folder_id"]


class TestPlan(BulkTestCase):
    """先算出計畫（只讀）：每個子資料夾一首曲目，曲名、編制與認不出的檔"""

    def test_each_subfolder_is_a_song_titled_after_the_folder_without_book_title_marks(self):
        plan = self.plan()
        self.assertEqual(plan.folder.name, "113-1公演樂譜")
        self.assertEqual(sorted(song.title for song in plan.songs), ["將軍令", "花好月圓"])
        self.assertTrue(all(song.selected for song in plan.songs))

    def test_parts_are_recognised_from_file_names_and_the_rest_is_listed(self):
        song = self.song(self.plan(), "花好月圓")
        recognised = {f.file.name: (f.role, f.voice) for f in song.recognised}
        self.assertEqual(recognised, {
            "花好月圓 總譜.pdf": (FileRole.SCORE, ""),
            "花好月圓 梆笛.pdf": (FileRole.VOICE, "梆笛"),
            "花好月圓 二胡I.pdf": (FileRole.VOICE, "二胡I"),
        })
        self.assertEqual([f.file.name for f in song.unrecognised], ["花好月圓 練習.pdf"])
        self.assertEqual(song.others, ["花好月圓.sib"])

    def test_a_voice_the_catalog_already_uses_is_recognised(self):
        add_row(self.google, SHEET_PARTS, id="x1", edition_id="e9", instrument_name="鐘琴")
        self.google.drive.add_file("將軍令-鐘琴.pdf", self.general)
        song = self.song(self.plan(), "將軍令")
        self.assertIn("鐘琴", [f.voice for f in song.recognised])

    def test_planning_changes_nothing(self):
        self.plan()
        self.assertEqual(self.google.sheets.writes, [])
        self.assertEqual(self.names_in(self.root), [])

    def test_a_folder_not_shared_with_the_catalog_account_says_to_share_it_first(self):
        with self.assertRaises(CatalogError) as caught:
            self.catalog.bulk_register_plan("folder-not-shared")
        self.assertIs(caught.exception.kind, CatalogErrorKind.NOT_SHARED)


class TestRegister(BulkTestCase):
    """確認後複製進「樂譜」裡的曲目資料夾並登記；原檔與公演資料夾不動"""

    def test_songs_are_copied_into_their_own_folders_in_the_scores_folder(self):
        plan = self.plan()
        self.song(plan, "花好月圓").arranger = "彭修文"
        self.register(plan)
        self.assertEqual(self.names_in(self.scores()), ["將軍令", "花好月圓（彭修文 編曲）"])
        folder = self.piece_folder("花好月圓")
        self.assertEqual(self.google.drive.file(folder).parents, (self.scores(),))
        self.assertEqual(self.names_in(folder), [
            "花好月圓 二胡I.pdf", "花好月圓 梆笛.pdf", "花好月圓 練習.pdf", "花好月圓 總譜.pdf",
        ])
        copy = next(f for f in self.google.drive.children(folder) if f.name == "花好月圓 梆笛.pdf")
        self.assertEqual(self.google.drive.content(copy.id), "花好月圓 梆笛.pdf".encode())

    def test_the_registered_songs_are_on_the_overview_page(self):
        self.catalog.open_with(lambda: None).error
        self.register(self.plan())
        header, *rows = self.google.sheets.rows(SHEET_OVERVIEW)
        rows = [dict(zip(header, row)) for row in rows]
        # 曲名、編制、缺譜與樂譜的連結
        self.assertEqual(
            {row["曲名"]: (row["編制"], row["缺譜"]) for row in rows},
            {"花好月圓": ("二胡 I、梆笛", "齊全"), "將軍令": ("大鼓、琵琶", "缺 1：總譜")},
        )
        links = {
            row["曲名"]: self.google.sheets.link(SHEET_OVERVIEW, self.google.sheets.cell_of(SHEET_OVERVIEW, "樂譜", number))
            for number, row in enumerate(rows, start=2)
        }
        self.assertTrue(links["花好月圓"].endswith("/" + self.piece_folder("花好月圓")))
        # 頁已經跟譜庫一致：再打開一次沒有東西可寫
        writes = len(self.google.sheets.writes)
        self.catalog.open_with(lambda: None).error
        self.assertEqual(len(self.google.sheets.writes), writes)

    def test_the_originals_and_the_concert_folder_stay_as_they_were(self):
        before = {f.id: (f.name, f.parents, f.md5) for f in self.google.drive.children(self.moon)}
        self.register(self.plan())
        after = {f.id: (f.name, f.parents, f.md5) for f in self.google.drive.children(self.moon)}
        self.assertEqual(after, before)
        self.assertEqual(self.names_in(self.concert), ["《花好月圓》", "將軍令"])

    def test_each_song_is_registered_with_its_recognised_parts_and_no_headcount(self):
        plan = self.plan()
        song = self.song(plan, "花好月圓")
        song.composer, song.arranger = "古曲", "彭修文"
        self.register(plan)
        piece = next(row for row in records(self.google, SHEET_PIECES) if row["title"] == "花好月圓")
        composer = next(row for row in records(self.google, SHEET_COMPOSERS) if row["id"] == piece["composer_id"])
        self.assertEqual((composer["name"], piece["arranger"]), ("古曲", "彭修文"))
        edition = next(row for row in records(self.google, SHEET_EDITIONS) if row["id"] == piece["active_edition_id"])
        self.assertEqual(edition["piece_id"], piece["id"])
        self.assertEqual(edition["source_folder_id"], self.moon)
        parts = [row for row in records(self.google, SHEET_PARTS) if row["edition_id"] == edition["id"]]
        copies = {f.name: f.id for f in self.google.drive.children(edition["drive_folder_id"])}
        self.assertEqual(
            sorted((p["instrument_name"], p["is_score"], p["file_name"], p["drive_file_id"]) for p in parts), sorted([
                ("", "TRUE", "花好月圓 總譜.pdf", copies["花好月圓 總譜.pdf"]),
                ("梆笛", "", "花好月圓 梆笛.pdf", copies["花好月圓 梆笛.pdf"]),
                ("二胡I", "", "花好月圓 二胡I.pdf", copies["花好月圓 二胡I.pdf"]),
            ]),
        )
        self.assertTrue(all(p["headcount_min"] == "" and p["headcount_max"] == "" for p in parts))
        self.assertEqual(wrong_contents(self.google), [])

    def test_unchecked_songs_are_neither_registered_nor_copied(self):
        plan = self.plan()
        self.song(plan, "將軍令").selected = False
        self.register(plan)
        self.assertEqual([row["title"] for row in records(self.google, SHEET_PIECES)], ["花好月圓"])
        self.assertEqual(self.names_in(self.scores()), ["花好月圓"])
        self.assertEqual(self.google.drive.files_named("將軍令-琵琶.pdf")[0].parents, (self.general,))

    def test_files_in_subfolders_keep_their_subfolders(self):
        parts = self.google.drive.add_folder("分譜", self.general)
        self.google.drive.add_file("將軍令-嗩吶.pdf", parts)
        self.register(self.plan())
        folder = self.piece_folder("將軍令")
        self.assertEqual(self.names_in(folder), ["分譜", "將軍令-大鼓.pdf", "將軍令-琵琶.pdf"])
        inner = next(f for f in self.google.drive.children(folder) if f.name == "分譜")
        self.assertEqual(self.names_in(inner.id), ["將軍令-嗩吶.pdf"])

    def test_an_existing_composer_is_reused_by_full_or_short_name(self):
        add_row(self.google, SHEET_COMPOSERS, id="c1", name="彭修文", name_short="彭")
        plan = self.plan()
        self.song(plan, "花好月圓").composer = "彭"
        self.song(plan, "將軍令").composer = "彭修文"
        self.register(plan)
        self.assertEqual(len(records(self.google, SHEET_COMPOSERS)), 1)
        self.assertEqual({row["composer_id"] for row in records(self.google, SHEET_PIECES)}, {"c1"})

    def test_a_song_indistinct_from_one_in_the_catalog_writes_nothing(self):
        add_row(self.google, SHEET_PIECES, id="p1", title="將軍令")
        plan = self.plan()
        self.song(plan, "將軍令").selected = True
        with self.assertRaises(CatalogError) as caught:
            self.register(plan)
        self.assertIs(caught.exception.kind, CatalogErrorKind.INDISTINCT)
        self.assertEqual(len(records(self.google, SHEET_PIECES)), 1)
        self.assertEqual(self.google.drive.files_named("將軍令-琵琶.pdf")[0].parents, (self.general,))

    def test_an_old_catalog_without_the_source_column_gets_its_header(self):
        self.google.sheets.create_tab(SHEET_EDITIONS, [self.google.sheets.rows(SHEET_EDITIONS)[0][:8]])
        self.register(self.plan())
        self.assertEqual(self.google.sheets.rows(SHEET_EDITIONS)[0][8], "複製來源資料夾 ID")


class TestDuplicates(BulkTestCase):
    """同一份譜在譜庫裡只有一個位置：內容（MD5）跟譜庫裡或這次前面的相同的檔跳過"""

    def test_a_file_identical_to_one_in_the_scores_folder_is_skipped_and_marked_in_the_plan(self):
        old = self.google.drive.add_folder("花好月圓（舊）", self.catalog.scores_folder(self.root))
        self.google.drive.add_file("總譜.pdf", old, content="花好月圓 總譜.pdf".encode())
        plan = self.plan()
        song = self.song(plan, "花好月圓")
        self.assertEqual([f.file.name for f in song.twins], ["花好月圓 總譜.pdf"])
        self.assertTrue(song.selected)
        self.register(plan)
        self.assertEqual(len(self.google.drive.files_named("花好月圓 總譜.pdf")), 1)
        self.assertNotIn("花好月圓 總譜.pdf", self.names_in(self.piece_folder("花好月圓")))
        parts = records(self.google, SHEET_PARTS)
        self.assertNotIn("花好月圓 總譜.pdf", [p["file_name"] for p in parts])
        self.assertEqual(len(parts), 4)


    def test_a_file_identical_to_an_earlier_one_in_the_same_batch_is_copied_once(self):
        self.google.drive.add_file("將軍令-梆笛.pdf", self.general, content="花好月圓 梆笛.pdf".encode())
        plan = self.plan()
        self.assertEqual([f.file.name for f in self.song(plan, "將軍令").twins], ["將軍令-梆笛.pdf"])
        self.register(plan)
        self.assertEqual(self.google.drive.files_named("將軍令-梆笛.pdf")[0].parents, (self.general,))
        self.assertNotIn("將軍令-梆笛.pdf", self.names_in(self.piece_folder("將軍令")))
        self.assertIn("花好月圓 梆笛.pdf", self.names_in(self.piece_folder("花好月圓")))

    def test_an_unchecked_song_does_not_make_a_later_identical_file_skip(self):
        self.google.drive.add_file("將軍令-梆笛.pdf", self.general, content="花好月圓 梆笛.pdf".encode())
        plan = self.plan()
        self.song(plan, "花好月圓").selected = False
        self.register(plan)
        self.assertIn("將軍令-梆笛.pdf", self.names_in(self.piece_folder("將軍令")))

    def test_a_file_registered_in_an_edition_folder_outside_the_scores_folder_counts(self):
        add_row(self.google, SHEET_PIECES, id="p1", title="春江花月夜", active_edition_id="e1")
        old = self.google.drive.add_folder("春江花月夜", self.root)
        add_row(self.google, SHEET_EDITIONS, id="e1", piece_id="p1", drive_folder_id=old)
        self.google.drive.add_file("琵琶.pdf", old, content="將軍令-琵琶.pdf".encode())
        plan = self.plan()
        self.assertEqual([f.file.name for f in self.song(plan, "將軍令").twins], ["將軍令-琵琶.pdf"])

    def test_files_in_the_misc_folder_do_not_count(self):
        misc = self.catalog.misc_folder(self.root)
        self.catalog.scores_folder(self.root)
        self.google.drive.add_file("總譜.pdf", misc, content="花好月圓 總譜.pdf".encode())
        self.assertEqual(self.song(self.plan(), "花好月圓").twins, [])

    def test_the_catalog_is_listed_in_a_fixed_number_of_requests(self):
        scores = self.catalog.scores_folder(self.root)
        for i in range(5):
            inner = self.google.drive.add_folder("分譜", self.google.drive.add_folder(f"曲目{i}", scores))
            self.google.drive.add_file(f"{i}.pdf", inner, content=str(i).encode())
        before = self.google.requests
        self.plan()
        few = self.google.requests - before
        for i in range(5, 15):
            self.google.drive.add_file(f"{i}.pdf", self.google.drive.add_folder(f"曲目{i}", scores), content=str(i).encode())
        before = self.google.requests
        self.plan()
        self.assertEqual(self.google.requests - before, few)

    def test_a_song_whose_every_file_is_already_in_the_catalog_is_not_checked(self):
        old = self.google.drive.add_folder("將軍令", self.catalog.scores_folder(self.root))
        for name in ("將軍令-琵琶.pdf", "將軍令-大鼓.pdf"):
            self.google.drive.add_file(name, old, content=name.encode())
        plan = self.plan()
        song = self.song(plan, "將軍令")
        self.assertFalse(song.selected)
        self.assertTrue(song.identical)
        song.selected = True
        self.assertNotIn(song, plan.chosen)

    def test_after_an_interruption_a_copied_file_is_not_taken_for_a_duplicate(self):
        self.google.drive.fail_copy(3, CatalogErrorKind.OFFLINE)
        with self.assertRaises(CatalogError):
            self.register(self.plan())
        plan = self.plan(self.another_computer())
        self.assertEqual([song.twins for song in plan.songs], [[], []])
        self.register(plan, self.another_computer())
        self.assertEqual(len(self.google.drive.files_named("花好月圓 總譜.pdf")), 2)
        self.assertTrue(all(song.done for song in self.plan(self.another_computer()).songs))


class TestLookalikes(BulkTestCase):
    """曲目看起來跟譜庫裡的相同、內容不同（例如標了弓法與乾淨的兩份）：列出來由譜務挑一份，或登記成不同版本"""

    def setUp(self):
        super().setUp()
        add_row(self.google, SHEET_PIECES, id="p1", title="花好月圓", arranger="彭修文", active_edition_id="e1")
        self.original = self.google.drive.add_folder("花好月圓（彭修文 編曲）", self.catalog.scores_folder(self.root))
        add_row(self.google, SHEET_EDITIONS, id="e1", piece_id="p1", drive_folder_id=self.original)
        self.clean = self.google.drive.add_file("花好月圓 總譜.pdf", self.original, content=b"clean score")

    def as_edition(self, plan, name: str = "有弓法", original: str = "乾淨"):
        """把「花好月圓」勾選、登記成 p1 的另一個版本，名稱 name；原本沒有名稱的 e1 補上 original"""
        song = self.song(plan, "花好月圓")
        song.selected = True
        song.edition_of = "p1"
        song.edition = EditionFields(name)
        song.named = {"e1": EditionFields(original)} if original else {}
        return song

    def new_edition(self) -> dict:
        """p1 另外那個版本的列"""
        return next(row for row in records(self.google, SHEET_EDITIONS) if row["piece_id"] == "p1" and row["id"] != "e1")

    def test_a_song_titled_like_a_catalog_piece_is_listed_and_not_checked(self):
        song = self.song(self.plan(), "花好月圓")
        self.assertEqual(song.alike, ["p1"])
        self.assertFalse(song.selected)
        self.assertTrue(self.song(self.plan(), "將軍令").selected)

    def test_a_song_sharing_a_file_with_a_catalog_piece_is_listed_whatever_its_title(self):
        self.google.drive.add_file("琵琶.pdf", self.original, content="將軍令-琵琶.pdf".encode())
        song = self.song(self.plan(), "將軍令")
        self.assertEqual(song.alike, ["p1"])
        self.assertFalse(song.selected)

    def test_picking_the_catalog_copy_leaves_the_catalog_as_it_was(self):
        self.register(self.plan())
        self.assertEqual([row["title"] for row in records(self.google, SHEET_PIECES)], ["花好月圓", "將軍令"])
        self.assertEqual(len(records(self.google, SHEET_EDITIONS)), 2)
        self.assertEqual(self.google.drive.files_named("花好月圓 梆笛.pdf")[0].parents, (self.moon,))

    def test_registered_as_another_edition_it_joins_the_piece_folder_beside_the_original(self):
        plan = self.plan()
        self.as_edition(plan)
        self.register(plan)
        self.assertEqual([row["title"] for row in records(self.google, SHEET_PIECES)], ["花好月圓", "將軍令"])
        edition = self.new_edition()
        self.assertEqual((edition["edition_label"], edition["source_folder_id"]), ("有弓法", self.moon))
        first = next(row for row in records(self.google, SHEET_EDITIONS) if row["id"] == "e1")
        self.assertEqual((first["edition_label"], first["drive_folder_id"]), ("乾淨", self.original))
        piece_folder = self.google.drive.file(self.original).parents[0]
        self.assertEqual(self.google.drive.file(piece_folder).parents, (self.scores(),))
        self.assertEqual(self.names_in(piece_folder), ["乾淨", "有弓法"])
        self.assertEqual(self.google.drive.file(edition["drive_folder_id"]).parents, (piece_folder,))
        self.assertEqual(self.names_in(self.original), ["花好月圓 總譜.pdf"])
        self.assertEqual(self.names_in(edition["drive_folder_id"]), [
            "花好月圓 二胡I.pdf", "花好月圓 梆笛.pdf", "花好月圓 練習.pdf", "花好月圓 總譜.pdf",
        ])
        parts = [row for row in records(self.google, SHEET_PARTS) if row["edition_id"] == edition["id"]]
        self.assertEqual(len(parts), 3)
        piece = next(row for row in records(self.google, SHEET_PIECES) if row["id"] == "p1")
        self.assertEqual(piece["active_edition_id"], "e1")

    def test_another_edition_needs_a_name(self):
        plan = self.plan()
        song = self.as_edition(plan, name="")
        self.assertFalse(song_edition_names(plan, song).ok)
        before = self.google.sheets.rows(SHEET_EDITIONS)
        with self.assertRaises(CatalogError) as caught:
            self.register(plan)
        self.assertIs(caught.exception.kind, CatalogErrorKind.EDITION_NAME)
        self.assertEqual(self.google.sheets.rows(SHEET_EDITIONS), before)
        self.assertEqual(records(self.google, SHEET_PIECES)[1:], [])

    def test_the_original_edition_without_a_name_needs_one_too(self):
        plan = self.plan()
        song = self.as_edition(plan, original="")
        self.assertFalse(song_edition_names(plan, song).ok)
        with self.assertRaises(CatalogError) as caught:
            self.register(plan)
        self.assertIs(caught.exception.kind, CatalogErrorKind.EDITION_NAME)

    def test_two_editions_cannot_share_a_name(self):
        plan = self.plan()
        song = self.as_edition(plan, name="乾淨", original="乾淨")
        self.assertTrue(song_edition_names(plan, song).same)
        with self.assertRaises(CatalogError):
            self.register(plan)

    def test_registered_as_another_edition_it_is_not_a_clash(self):
        plan = self.plan()
        song = self.as_edition(plan)
        song.title = ""
        self.assertFalse(song_clash(plan, song))

    def test_after_an_interruption_the_second_edition_still_lands_in_the_piece_folder(self):
        plan = self.plan()
        self.as_edition(plan)
        # 第 1 次建資料夾是 setUp 的「樂譜」，第 2 次是曲目資料夾，第 3 次是新版本的資料夾
        self.google.drive.fail_create_folder(3, CatalogErrorKind.OFFLINE)
        with self.assertRaises(CatalogError):
            self.register(plan)
        catalog = self.another_computer()
        replanned = self.plan(catalog)
        self.assertTrue(self.song(replanned, "花好月圓").registered)
        self.register(replanned, catalog)
        edition = self.new_edition()
        piece_folder = self.google.drive.file(self.original).parents[0]
        self.assertEqual(self.names_in(piece_folder), ["乾淨", "有弓法"])
        self.assertEqual(len(self.names_in(edition["drive_folder_id"])), 4)
        self.assertEqual(self.names_in(self.scores()), ["將軍令", "花好月圓（彭修文 編曲）"])

    def test_retrying_after_a_lost_piece_folder_response_makes_no_second_piece_folder(self):
        plan = self.plan()
        self.as_edition(plan)
        pending = PendingBulkRegister(plan, self.root)
        self.google.drive.fail_create_folder(2, CatalogErrorKind.OFFLINE, applied=True)
        with self.assertRaises(CatalogError):
            self.catalog.bulk_register(pending)
        self.catalog.bulk_register(pending)
        self.assertEqual(self.names_in(self.scores()), ["將軍令", "花好月圓（彭修文 編曲）"])
        piece_folder = self.google.drive.file(self.original).parents[0]
        self.assertEqual(self.names_in(piece_folder), ["乾淨", "有弓法"])
        self.assertEqual(len(records(self.google, SHEET_EDITIONS)), 3)

    def test_a_kept_copy_can_be_remarked_as_having_bowings(self):
        plan = self.plan()
        self.song(plan, "將軍令").bowings = True
        self.as_edition(plan).bowings = True
        self.register(plan)
        notes = {row["piece_id"]: row["notes"] for row in records(self.google, SHEET_EDITIONS) if row["id"] != "e1"}
        self.assertEqual(sorted(notes.values()), ["有弓法", "有弓法"])

    def test_without_the_remark_the_notes_stay_empty(self):
        self.register(self.plan())
        self.assertEqual({row["notes"] for row in records(self.google, SHEET_EDITIONS)}, {""})


class TestReplace(BulkTestCase):
    """收成「取代」譜庫裡一個版本的譜：同聲部的換成新收的複本（舊檔丟進垃圾桶），版本沒有的聲部新增，其餘不動"""

    def setUp(self):
        super().setUp()
        add_row(self.google, SHEET_PIECES, id="p1", title="花好月圓", arranger="彭修文", active_edition_id="e1")
        self.folder = self.google.drive.add_folder("花好月圓（彭修文 編曲）", self.catalog.scores_folder(self.root))
        add_row(self.google, SHEET_EDITIONS, id="e1", piece_id="p1", drive_folder_id=self.folder)
        add_row(self.google, SHEET_MOVEMENTS, id="m1", piece_id="p1", movement_number="1", name="春")
        self.old = {
            voice: self.google.drive.add_file(f"舊 {voice}.pdf", self.folder, content=f"old {voice}".encode())
            for voice in ("總譜", "梆笛", "琵琶", "二胡I")
        }
        add_row(self.google, SHEET_PARTS, id="r1", edition_id="e1", is_score="TRUE",
                drive_file_id=self.old["總譜"], file_name="舊 總譜.pdf")
        add_row(self.google, SHEET_PARTS, id="r2", edition_id="e1", instrument_name="梆笛", sort_order="1",
                drive_file_id=self.old["梆笛"], file_name="舊 梆笛.pdf")
        add_row(self.google, SHEET_PARTS, id="r3", edition_id="e1", instrument_name="琵琶", sort_order="2",
                drive_file_id=self.old["琵琶"], file_name="舊 琵琶.pdf")
        add_row(self.google, SHEET_PARTS, id="r4", edition_id="e1", movement_id="m1", instrument_name="二胡I",
                sort_order="1", drive_file_id=self.old["二胡I"], file_name="舊 二胡I.pdf")

    def replacing(self, plan, edition_id: str = "e1"):
        """把「花好月圓」勾選、收成取代 edition_id 的譜，「將軍令」不勾"""
        self.song(plan, "將軍令").selected = False
        song = self.song(plan, "花好月圓")
        song.selected = True
        song.replaces = edition_id
        mark_twins(plan)
        return song

    def part(self, row_id: str) -> dict:
        """分譜工作表 row_id 那一列"""
        return next(row for row in records(self.google, SHEET_PARTS) if row["id"] == row_id)

    def copy_in_folder(self, name: str) -> str:
        """版本資料夾裡名稱是 name 的檔的 ID"""
        return next(f.id for f in self.google.drive.children(self.folder) if f.name == name)

    def assert_replaced_once(self):
        """取代做完一次：總譜與梆笛換成複本、舊檔進垃圾桶，二胡I 整首新增一列，琵琶與樂章的列不動，每份只有一份複本"""
        for name in ("花好月圓 總譜.pdf", "花好月圓 梆笛.pdf", "花好月圓 二胡I.pdf", "花好月圓 練習.pdf"):
            self.assertEqual(len(self.google.drive.files_named(name)), 2, name)
        self.assertEqual(self.part("r1")["drive_file_id"], self.copy_in_folder("花好月圓 總譜.pdf"))
        self.assertEqual(self.part("r2")["drive_file_id"], self.copy_in_folder("花好月圓 梆笛.pdf"))
        self.assertEqual(self.part("r3")["drive_file_id"], self.old["琵琶"])
        self.assertEqual(self.part("r4")["drive_file_id"], self.old["二胡I"])
        added = [row for row in records(self.google, SHEET_PARTS) if row["id"] not in ("r1", "r2", "r3", "r4")]
        self.assertEqual(
            [(row["edition_id"], row["movement_id"], row["instrument_name"], row["drive_file_id"]) for row in added],
            [("e1", "", "二胡I", self.copy_in_folder("花好月圓 二胡I.pdf"))],
        )
        self.assertEqual(wrong_contents(self.google, "r1", "r2", *(row["id"] for row in added)), [])
        self.assertTrue(self.google.drive.is_trashed(self.old["總譜"]))
        self.assertTrue(self.google.drive.is_trashed(self.old["梆笛"]))
        self.assertFalse(self.google.drive.is_trashed(self.old["琵琶"]))
        self.assertFalse(self.google.drive.is_trashed(self.old["二胡I"]))
        copies = [f for f in self.google.drive.children(self.folder) if f.name.startswith("花好月圓")]
        self.assertFalse(any(self.google.drive.is_trashed(f.id) for f in copies))
        self.assertEqual(len(records(self.google, SHEET_PIECES)), 1)
        self.assertEqual(len(records(self.google, SHEET_EDITIONS)), 1)

    def assert_replaced_once_with_others(self):
        """這一批還登記了別的曲目時，取代的那首照樣只換 e1 的總譜與梆笛、新增二胡I"""
        self.assertTrue(self.google.drive.is_trashed(self.old["總譜"]))
        self.assertEqual(self.part("r1")["drive_file_id"], self.copy_in_folder("花好月圓 總譜.pdf"))
        self.assertEqual(self.part("r2")["drive_file_id"], self.copy_in_folder("花好月圓 梆笛.pdf"))
        added = [
            row for row in records(self.google, SHEET_PARTS)
            if row["edition_id"] == "e1" and row["id"] not in ("r1", "r2", "r3", "r4")
        ]
        self.assertEqual([row["instrument_name"] for row in added], ["二胡I"])

    def test_each_edition_of_the_lookalike_piece_can_be_replaced_and_the_plan_lists_what_changes(self):
        plan = self.plan()
        song = self.replacing(plan)
        change = replacement(plan, song)
        self.assertEqual(
            [(f.file.name, part.id) for f, part in change.swapped],
            [("花好月圓 總譜.pdf", "r1"), ("花好月圓 梆笛.pdf", "r2")],
        )
        self.assertEqual([f.file.name for f in change.added], ["花好月圓 二胡I.pdf"])
        self.assertEqual([part.id for part in change.kept], ["r3", "r4"])
        self.assertFalse(song_clash(plan, song))
        self.assertEqual([f.file.name for f in song.unrecognised], ["花好月圓 練習.pdf"])

    def test_matched_parts_point_to_fresh_copies_and_the_old_files_go_to_the_trash(self):
        before = {f.id: (f.name, f.parents, f.md5) for f in self.google.drive.children(self.moon)}
        plan = self.plan()
        self.replacing(plan)
        self.register(plan)
        self.assert_replaced_once()
        self.assertIn("花好月圓 練習.pdf", self.names_in(self.folder))
        self.assertNotIn("花好月圓 練習.pdf", [row["file_name"] for row in records(self.google, SHEET_PARTS)])
        after = {f.id: (f.name, f.parents, f.md5) for f in self.google.drive.children(self.moon)}
        self.assertEqual(after, before)

    def test_other_songs_in_the_same_batch_are_registered_as_usual(self):
        plan = self.plan()
        self.replacing(plan)
        self.song(plan, "將軍令").selected = True
        self.register(plan)
        self.assertEqual([row["title"] for row in records(self.google, SHEET_PIECES)], ["花好月圓", "將軍令"])
        self.assertEqual(len(records(self.google, SHEET_EDITIONS)), 2)
        self.assertEqual(self.names_in(self.piece_folder("將軍令")), ["將軍令-大鼓.pdf", "將軍令-琵琶.pdf"])
        self.assert_replaced_once_with_others()

    def test_an_old_file_still_registered_on_a_movement_row_is_not_trashed(self):
        add_row(self.google, SHEET_PARTS, id="r5", edition_id="e1", movement_id="m1", instrument_name="梆笛",
                sort_order="2", drive_file_id=self.old["梆笛"], file_name="舊 梆笛.pdf")
        plan = self.plan()
        self.replacing(plan)
        self.register(plan)
        self.assertEqual(self.part("r2")["drive_file_id"], self.copy_in_folder("花好月圓 梆笛.pdf"))
        self.assertEqual(self.part("r5")["drive_file_id"], self.old["梆笛"])
        self.assertFalse(self.google.drive.is_trashed(self.old["梆笛"]))
        self.assertTrue(self.google.drive.is_trashed(self.old["總譜"]))

    def test_files_in_batch_subfolders_keep_their_subfolders_in_the_edition_folder(self):
        inner = self.google.drive.add_folder("分譜", self.moon)
        self.google.drive.add_file("花好月圓 揚琴.pdf", inner, content=b"yangqin")
        plan = self.plan()
        self.replacing(plan)
        self.register(plan)
        folder = next(f.id for f in self.google.drive.children(self.folder) if f.name == "分譜")
        self.assertEqual(self.names_in(folder), ["花好月圓 揚琴.pdf"])
        row = next(row for row in records(self.google, SHEET_PARTS) if row["instrument_name"] == "揚琴")
        self.assertEqual(self.google.drive.file(row["drive_file_id"]).parents, (folder,))

    def test_a_batch_file_identical_to_the_registered_one_leaves_that_part_alone(self):
        self.google.drive.set_content(self.old["梆笛"], "花好月圓 梆笛.pdf".encode())
        plan = self.plan()
        self.replacing(plan)
        self.register(plan)
        self.assertEqual(self.part("r2")["drive_file_id"], self.old["梆笛"])
        self.assertFalse(self.google.drive.is_trashed(self.old["梆笛"]))
        self.assertEqual(len(self.google.drive.files_named("花好月圓 梆笛.pdf")), 1)

    def test_two_songs_cannot_replace_the_same_edition(self):
        other = self.google.drive.add_folder("花好月圓（另一份）", self.concert)
        self.google.drive.add_file("花好月圓 總譜.pdf", other, content=b"another score")
        plan = self.plan()
        self.replacing(plan)
        second = next(song for song in plan.songs if song.folder.id == other)
        second.selected, second.replaces = True, "e1"
        self.assertTrue(song_clash(plan, second))
        with self.assertRaises(CatalogError) as caught:
            self.register(plan)
        self.assertIs(caught.exception.kind, CatalogErrorKind.INDISTINCT)
        self.assertEqual(self.part("r1")["drive_file_id"], self.old["總譜"])

    def test_the_bowings_remark_goes_on_the_replaced_edition(self):
        plan = self.plan()
        self.replacing(plan).bowings = True
        self.register(plan)
        self.assertEqual(records(self.google, SHEET_EDITIONS)[0]["notes"], "有弓法")

    def test_a_clean_copy_replacing_a_marked_one_takes_the_remark_away(self):
        notes = chr(ord("A") + SHEET_HEADERS[SHEET_EDITIONS].index("notes"))
        self.google.sheets.set_cell(SHEET_EDITIONS, f"{notes}2", "有弓法")
        plan = self.plan()
        song = self.replacing(plan)
        song.bowings = False
        self.register(plan)
        self.assertEqual(records(self.google, SHEET_EDITIONS)[0]["notes"], "")

    def test_afterwards_the_edition_page_shows_the_copies_and_depositing_the_new_content_skips(self):
        plan = self.plan()
        self.replacing(plan)
        self.register(plan)
        page = self.catalog.edition_page("e1", "", OrchestraType.CHINESE)
        self.assertEqual(page.score.file_id, self.copy_in_folder("花好月圓 總譜.pdf"))
        self.assertEqual(page.registration("梆笛").file_id, self.copy_in_folder("花好月圓 梆笛.pdf"))
        self.assertEqual([pdf.file.name for pdf in page.unregistered], ["花好月圓 練習.pdf"])
        place = self.catalog.place_files([("e1", "")])[("e1", "")]

        def action(content: bytes):
            """本機的梆笛內容是 content 時，存入這份的動作"""
            source = DepositSource("梆笛", "/local/花好月圓 梆笛.pdf", (), "花好月圓 梆笛.pdf")
            local = {source.local_path: (hashlib.md5(content).hexdigest(), len(content))}
            return plan_group(GroupSources("g1", "花好月圓", "總譜", None, sources=[source]), local, place).items[0].action
        self.assertIs(action("花好月圓 梆笛.pdf".encode()), DepositAction.SKIP)
        self.assertIs(action("old 梆笛".encode()), DepositAction.UPDATE)

    def test_retrying_after_a_failed_copy_completes_once(self):
        for applied in (False, True):
            with self.subTest(applied=applied):
                self.setUp()
                plan = self.plan()
                self.replacing(plan)
                pending = PendingBulkRegister(plan, self.root)
                self.google.drive.fail_copy(2, CatalogErrorKind.OFFLINE, applied=applied)
                with self.assertRaises(CatalogError):
                    self.catalog.bulk_register(pending)
                self.assertEqual(self.part("r1")["drive_file_id"], self.old["總譜"])
                self.catalog.bulk_register(pending)
                self.assert_replaced_once()

    def test_retrying_after_a_failed_registration_write_completes_once(self):
        for applied in (False, True):
            with self.subTest(applied=applied):
                self.setUp()
                plan = self.plan()
                self.replacing(plan)
                pending = PendingBulkRegister(plan, self.root)
                self.google.sheets.fail_write(1, CatalogErrorKind.OFFLINE, applied=applied)
                with self.assertRaises(CatalogError):
                    self.catalog.bulk_register(pending)
                self.assertFalse(self.google.drive.is_trashed(self.old["總譜"]))
                self.catalog.bulk_register(pending)
                self.assert_replaced_once()

    def test_retrying_after_a_failed_trash_completes_once(self):
        for applied in (False, True):
            with self.subTest(applied=applied):
                self.setUp()
                plan = self.plan()
                self.replacing(plan)
                pending = PendingBulkRegister(plan, self.root)
                self.google.drive.fail_trash(2, CatalogErrorKind.OFFLINE, applied=applied)
                with self.assertRaises(CatalogError):
                    self.catalog.bulk_register(pending)
                self.catalog.bulk_register(pending)
                self.assert_replaced_once()

    def test_after_stopping_planning_again_and_replacing_again_completes_once(self):
        plan = self.plan()
        self.replacing(plan)
        asked = []
        result = self.catalog.bulk_register(
            PendingBulkRegister(plan, self.root), should_stop=lambda: asked.append(1) or len(asked) > 2,
        )
        self.assertTrue(result.stopped)
        self.assertEqual(self.part("r1")["drive_file_id"], self.old["總譜"])
        catalog = self.another_computer()
        replanned = self.plan(catalog)
        song = self.replacing(replanned)
        self.assertEqual(len(song.remaining), 2)
        self.register(replanned, catalog)
        self.assert_replaced_once()

    def test_after_a_failed_registration_and_a_restart_replacing_again_completes_once(self):
        plan = self.plan()
        self.replacing(plan)
        self.google.sheets.fail_write(1, CatalogErrorKind.OFFLINE)
        with self.assertRaises(CatalogError):
            self.register(plan)
        catalog = self.another_computer()
        replanned = self.plan(catalog)
        self.assertEqual(self.song(replanned, "花好月圓").alike, ["p1"])
        song = self.replacing(replanned)
        self.assertIn(song, replanned.chosen)
        self.assertEqual(song.remaining, [])
        self.register(replanned, catalog)
        self.assert_replaced_once()

    def test_a_finished_replacement_plans_nothing_more(self):
        plan = self.plan()
        self.replacing(plan)
        self.register(plan)
        song = self.song(self.plan(self.another_computer()), "花好月圓")
        self.assertTrue(song.identical)
        self.assertFalse(song.selected)


class TestResend(BulkTestCase):
    """回應沒收到而重送時不產生第二份；中斷或取消後再按一次補齊，不產生重複的曲目與檔案"""

    def assert_complete_once(self):
        """兩首各登記一次，每份 PDF 在「樂譜」裡剛好一份複本"""
        self.assertEqual(sorted(row["title"] for row in records(self.google, SHEET_PIECES)), ["將軍令", "花好月圓"])
        self.assertEqual(len(records(self.google, SHEET_EDITIONS)), 2)
        self.assertEqual(len(records(self.google, SHEET_PARTS)), 5)
        self.assertEqual(self.names_in(self.scores()), ["將軍令", "花好月圓"])
        for name in ("花好月圓 總譜.pdf", "花好月圓 練習.pdf", "將軍令-大鼓.pdf"):
            self.assertEqual(len(self.google.drive.files_named(name)), 2, name)

    def test_retrying_with_the_same_pending_after_a_lost_copy_response_fills_in_the_rest(self):
        plan = self.plan()
        pending = PendingBulkRegister(plan, self.root)
        self.google.drive.fail_copy(2, CatalogErrorKind.OFFLINE, applied=True)
        with self.assertRaises(CatalogError):
            self.catalog.bulk_register(pending)
        self.catalog.bulk_register(pending)
        self.assert_complete_once()

    def test_retrying_after_the_registration_write_response_was_lost_adds_no_rows(self):
        plan = self.plan()
        pending = PendingBulkRegister(plan, self.root)
        # 登記是第一次寫入試算表：Google 做完了，回應卻沒收到
        self.google.sheets.fail_write(1, CatalogErrorKind.OFFLINE, applied=True)
        with self.assertRaises(CatalogError):
            self.catalog.bulk_register(pending)
        self.assertEqual(len(records(self.google, SHEET_PIECES)), 2)
        self.catalog.bulk_register(pending)
        self.assert_complete_once()

    def test_retrying_after_the_registration_write_failed_writes_it(self):
        plan = self.plan()
        pending = PendingBulkRegister(plan, self.root)
        self.google.sheets.fail_write(1, CatalogErrorKind.OFFLINE)
        with self.assertRaises(CatalogError):
            self.catalog.bulk_register(pending)
        self.assertEqual(records(self.google, SHEET_PIECES), [])
        self.assertEqual(self.google.drive.files_named("花好月圓 總譜.pdf")[0].parents, (self.moon,))
        self.catalog.bulk_register(pending)
        self.assert_complete_once()

    def test_a_folder_whose_response_was_lost_is_not_created_twice(self):
        plan = self.plan()
        pending = PendingBulkRegister(plan, self.root)
        self.google.drive.fail_create_folder(2, CatalogErrorKind.OFFLINE, applied=True)
        with self.assertRaises(CatalogError):
            self.catalog.bulk_register(pending)
        self.catalog.bulk_register(pending)
        self.assert_complete_once()

    def test_after_an_interruption_planning_again_resumes_and_finishes(self):
        self.google.drive.fail_copy(3, CatalogErrorKind.OFFLINE)
        with self.assertRaises(CatalogError):
            self.register(self.plan())
        catalog = self.another_computer()
        plan = self.plan(catalog)
        self.assertTrue(all(song.registered for song in plan.songs))
        self.register(plan, catalog)
        self.assert_complete_once()
        self.assertTrue(all(song.done for song in self.plan(catalog).songs))

    def test_after_stopping_pressing_again_resumes_and_finishes(self):
        plan = self.plan()
        result = self.catalog.bulk_register(PendingBulkRegister(plan, self.root), should_stop=lambda: True)
        self.assertTrue(result.stopped)
        self.assertEqual(result.copied, 0)
        replanned = self.plan(self.another_computer())
        self.assertEqual({song.title for song in replanned.chosen}, {"將軍令", "花好月圓"})
        result = self.another_computer().bulk_register(PendingBulkRegister(replanned, self.root))
        self.assertFalse(result.stopped)
        self.assertEqual(result.copied, 6)
        self.assert_complete_once()

    def test_a_finished_concert_folder_plans_nothing_to_do(self):
        self.register(self.plan())
        plan = self.plan(self.another_computer())
        self.assertEqual(plan.chosen, [])
        song = self.song(plan, "花好月圓")
        self.assertTrue(song.done)


if __name__ == "__main__":
    unittest.main()
