# -*- coding: utf-8 -*-
"""
舊譜批次登記的測試：對假 Google 驗證公演資料夾列成的計畫（曲名、認出的聲部、認不出的檔）、照計畫複製進「樂譜」並登記，
原檔不動、取消勾選的不動、沒分享時說明，以及回應沒收到、中途失敗或取消後再按一次只補缺的
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.bulk_register import FileRole
from core.catalog_constants import (
    SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_HEADERS, SHEET_PARTS, SHEET_PIECES,
)
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.constants import LOCALE_ZH_TW
from fake_google_catalog import FakeGoogle
from services.catalog_service import CatalogService, PendingBulkRegister
from test_catalog_folders import SCORES_KEY, catalog_in
from test_catalog_link import records
from test_catalog_service import add_row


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
        with self.assertRaises(CatalogError) as caught:
            self.register(self.plan())
        self.assertIs(caught.exception.kind, CatalogErrorKind.INDISTINCT)
        self.assertEqual(len(records(self.google, SHEET_PIECES)), 1)
        self.assertEqual(self.google.drive.files_named("將軍令-琵琶.pdf")[0].parents, (self.general,))

    def test_an_old_catalog_without_the_source_column_gets_its_header(self):
        self.google.sheets.create_tab(SHEET_EDITIONS, [self.google.sheets.rows(SHEET_EDITIONS)[0][:8]])
        self.register(self.plan())
        self.assertEqual(self.google.sheets.rows(SHEET_EDITIONS)[0][-1], "複製來源資料夾 ID")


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
        # 要 ID、列出工作表名稱、讀，第 4 次是寫入登記
        self.google.fail_at(self.google.requests + 4, CatalogErrorKind.OFFLINE, applied=True)
        with self.assertRaises(CatalogError):
            self.catalog.bulk_register(pending)
        self.assertEqual(len(records(self.google, SHEET_PIECES)), 2)
        self.catalog.bulk_register(pending)
        self.assert_complete_once()

    def test_retrying_after_the_registration_write_failed_writes_it(self):
        plan = self.plan()
        pending = PendingBulkRegister(plan, self.root)
        self.google.fail_at(self.google.requests + 4, CatalogErrorKind.OFFLINE)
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
