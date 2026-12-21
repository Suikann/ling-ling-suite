# -*- coding: utf-8 -*-
"""
版本名稱的測試：對假 Google 驗證版本的顯示文字、新建版本的名稱規則與三個入口共用的新建操作
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.catalog_constants import DRIVE_FOLDER_MIME, SHEET_EDITIONS, SHEET_PIECES
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_models import EditionFields
from core.constants import OrchestraType
from fake_google_catalog import FakeGoogle
from services.catalog_service import CatalogService, PendingEdition, PendingPlace
from test_catalog_link import records
from test_catalog_service import add_row, empty_catalog


class EditionsTestCase(unittest.TestCase):
    """假 Google 裡有譜庫根資料夾與「展覽會之畫」一首曲目，還沒有版本"""

    def setUp(self):
        self.google = FakeGoogle()
        empty_catalog(self.google)
        self.root = self.google.drive.add_folder("譜庫")
        self.catalog = CatalogService(self.google.sheets, self.google.drive, sleep=lambda seconds: None)
        add_row(self.google, SHEET_PIECES, id="p1", title="展覽會之畫", active_edition_id="e1")

    def edition(self, edition_id: str, **values: str) -> None:
        """在版本工作表加「展覽會之畫」的一個版本"""
        add_row(self.google, SHEET_EDITIONS, id=edition_id, piece_id="p1", **values)

    def shown(self, edition_id: str) -> str:
        """群組連到那個版本時顯示的版本（read_place 讀到的）"""
        return self.catalog.read_place(edition_id, "", OrchestraType.CHINESE).edition_label


class TestEditionText(EditionsTestCase):
    """版本的顯示文字：名稱，沒有就出版社，再沒有才是未命名版本；曲目只有一個版本時連線的顯示略過版本"""

    def test_the_only_edition_of_a_piece_is_left_out_of_the_link(self):
        self.edition("e1", edition_label="甲出版社版", publisher="甲出版社")
        self.assertEqual(self.shown("e1"), "")

    def test_one_of_two_editions_shows_its_name(self):
        self.edition("e1", edition_label="甲出版社版", publisher="甲出版社")
        self.edition("e2", edition_label="乙出版社版")
        self.assertEqual(self.shown("e1"), "甲出版社版")

    def test_without_a_name_it_shows_the_publisher_then_unnamed(self):
        self.edition("e1", publisher="甲出版社")
        self.edition("e2")
        self.assertEqual((self.shown("e1"), self.shown("e2")), ("甲出版社", "未命名版本"))


class TestCreateEdition(EditionsTestCase):
    """新建版本：曲目已有版本時新版本要有名稱、不能同名，原本沒有名稱的一併補上；版本連同「樂譜」裡的 Drive 資料夾

    empty_catalog 建的是英文標題的譜庫目錄，所以「樂譜」叫 Scores。
    """

    def create(self, name: str = "", named=None, **fields: str) -> str:
        """替「展覽會之畫」新建一個版本，回傳版本 ID"""
        return self.catalog.create_edition(PendingEdition(
            "p1", EditionFields(name=name, **fields), named=named or {}, root_folder_id=self.root,
        ))

    def editions(self) -> dict:
        """版本工作表的每一列，依 ID"""
        return {r["id"]: r for r in records(self.google, SHEET_EDITIONS)}

    def assert_nothing_created(self, before: dict) -> None:
        """版本工作表沒有改動，也沒有建資料夾"""
        self.assertEqual(self.editions(), before)
        self.assertEqual(self.google.drive.children(self.root), [])

    def test_the_first_edition_needs_no_name_and_gets_a_folder_and_becomes_active(self):
        edition_id = self.create(publisher="甲出版社", year="1922")
        edition = self.editions()[edition_id]
        self.assertEqual((edition["edition_label"], edition["publisher"], edition["year"]), ("", "甲出版社", "1922"))
        folder = self.google.drive.file(edition["drive_folder_id"])
        scores = self.google.drive.file(folder.parents[0])
        self.assertEqual((folder.name, folder.mime_type), ("展覽會之畫", DRIVE_FOLDER_MIME))
        self.assertEqual((scores.name, scores.parents), ("Scores", (self.root,)))
        self.assertEqual(records(self.google, SHEET_PIECES)[0]["active_edition_id"], edition_id)

    def test_a_second_edition_without_a_name_is_not_created(self):
        self.edition("e1", edition_label="甲出版社版")
        before = self.editions()
        with self.assertRaises(CatalogError) as caught:
            self.create(publisher="乙出版社")
        self.assertEqual(caught.exception.kind, CatalogErrorKind.EDITION_NAME)
        self.assert_nothing_created(before)

    def test_a_second_edition_named_like_the_first_is_not_created(self):
        self.edition("e1", edition_label="甲出版社版")
        before = self.editions()
        with self.assertRaises(CatalogError) as caught:
            self.create(" 甲出版社版 ")
        self.assertEqual(caught.exception.kind, CatalogErrorKind.EDITION_NAME)
        self.assert_nothing_created(before)

    def test_an_unnamed_original_must_be_named_in_the_same_request(self):
        self.edition("e1", publisher="甲出版社")
        before = self.editions()
        with self.assertRaises(CatalogError):
            self.create("乙出版社版")
        self.assert_nothing_created(before)

    def test_naming_the_original_and_the_new_one_together(self):
        self.edition("e1", publisher="甲出版社")
        edition_id = self.create(
            "乙出版社版", named={"e1": EditionFields("甲出版社版", "甲出版社", "1922")}, publisher="乙出版社",
        )
        editions = self.editions()
        self.assertEqual(
            (editions["e1"]["edition_label"], editions["e1"]["publisher"], editions["e1"]["year"]),
            ("甲出版社版", "甲出版社", "1922"),
        )
        self.assertEqual((editions[edition_id]["edition_label"], editions[edition_id]["publisher"]),
                         ("乙出版社版", "乙出版社"))
        self.assertEqual(records(self.google, SHEET_PIECES)[0]["active_edition_id"], "e1")
        self.assertEqual((self.shown("e1"), self.shown(edition_id)), ("甲出版社版", "乙出版社版"))

    def test_the_original_and_the_new_one_cannot_get_the_same_name(self):
        self.edition("e1")
        before = self.editions()
        with self.assertRaises(CatalogError):
            self.create("甲出版社版", named={"e1": EditionFields("甲出版社版")})
        self.assert_nothing_created(before)

    def test_sending_again_after_any_failed_request_creates_nothing_twice(self):
        for number in range(1, 26):
            with self.subTest(failed_request=number):
                self.setUp()
                self.edition("e1")
                pending = PendingEdition(
                    "p1", EditionFields("乙出版社版"), named={"e1": EditionFields("甲出版社版")},
                    root_folder_id=self.root,
                )
                self.google.fail_at(number, CatalogErrorKind.OFFLINE, applied=True)
                try:
                    edition_id = self.catalog.create_edition(pending)
                except CatalogError:
                    edition_id = self.catalog.create_edition(pending)
                editions = self.editions()
                self.assertEqual(sorted(editions), sorted(["e1", edition_id]))
                self.assertEqual(editions["e1"]["edition_label"], "甲出版社版")
                self.assertEqual(len(self.google.drive.files_named("展覽會之畫")), 1)
                self.assertEqual(len(self.google.drive.files_named("Scores")), 1)

    def test_without_a_root_folder_nothing_is_created(self):
        with self.assertRaises(CatalogError) as caught:
            self.catalog.create_edition(PendingEdition("p1", EditionFields()))
        self.assertEqual(caught.exception.kind, CatalogErrorKind.NOT_FOUND)
        self.assertEqual(self.editions(), {})


class TestThreeEntries(EditionsTestCase):
    """連線對話框的新建版本、譜庫視窗的新增版本、標記為曲目走同一個新建操作，建出的版本一樣"""

    def setUp(self):
        super().setUp()
        self.edition("e1")
        self.named = {"e1": EditionFields("甲出版社版")}
        self.fields = EditionFields("乙出版社版", "乙出版社", "1999")

    def made(self, edition_id: str) -> tuple:
        """新版本的名稱、出版社、年份，以及它的資料夾在不在 Drive 上"""
        edition = {r["id"]: r for r in records(self.google, SHEET_EDITIONS)}[edition_id]
        folder = self.google.drive.file(edition["drive_folder_id"])
        return edition["edition_label"], edition["publisher"], edition["year"], folder.mime_type

    def test_linking_and_adding_create_the_same_edition(self):
        linked = self.catalog.create_place(
            PendingPlace(title="展覽會之畫", piece_id="p1", root_folder_id=self.root, edition=self.fields,
                         named=self.named), OrchestraType.CHINESE,
        ).edition_id
        expected = ("乙出版社版", "乙出版社", "1999", DRIVE_FOLDER_MIME)
        self.assertEqual(self.made(linked), expected)
        self.setUp()
        added = self.catalog.create_edition(PendingEdition("p1", self.fields, self.named, root_folder_id=self.root))
        self.assertEqual(self.made(added), expected)

    def test_tagging_a_folder_creates_the_same_edition_in_that_folder(self):
        folder = self.google.drive.add_folder("展覽會之畫（拉威爾 編曲）", self.root)
        piece_id = self.catalog.tag_folder_as_piece(PendingPlace(
            title="展覽會之畫", arranger="拉威爾", folder_id=folder, edition=EditionFields(publisher="乙出版社"),
        ))
        edition = next(r for r in records(self.google, SHEET_EDITIONS) if r["piece_id"] == piece_id)
        self.assertEqual((edition["edition_label"], edition["publisher"], edition["drive_folder_id"]),
                         ("", "乙出版社", folder))
        self.assertEqual(self.google.drive.children(self.root)[0].id, folder)
        self.assertEqual(len(self.google.drive.children(self.root)), 1)


class TestUpdateEdition(EditionsTestCase):
    """「版本管理」頁籤儲存：曲目有兩個以上版本時名稱不能清空、不能同名；只有一個版本時可以不填"""

    def test_the_name_of_one_of_two_editions_cannot_be_cleared(self):
        self.edition("e1", edition_label="甲出版社版")
        self.edition("e2", edition_label="乙出版社版")
        with self.assertRaises(CatalogError) as caught:
            self.catalog.update_edition("e1", {"edition_label": " ", "publisher": "甲出版社"})
        self.assertEqual(caught.exception.kind, CatalogErrorKind.EDITION_NAME)
        self.assertEqual(records(self.google, SHEET_EDITIONS)[0]["publisher"], "")

    def test_two_editions_cannot_share_a_name(self):
        self.edition("e1", edition_label="甲出版社版")
        self.edition("e2", edition_label="乙出版社版")
        with self.assertRaises(CatalogError):
            self.catalog.update_edition("e2", {"edition_label": "甲出版社版"})

    def test_an_unnamed_edition_gets_its_name_while_another_stays_unnamed(self):
        self.edition("e1")
        self.edition("e2")
        self.catalog.update_edition("e1", {"edition_label": "甲出版社版", "year": "1922"})
        self.assertEqual(records(self.google, SHEET_EDITIONS)[0]["edition_label"], "甲出版社版")

    def test_the_only_edition_can_go_without_a_name(self):
        self.edition("e1", edition_label="甲出版社版")
        self.catalog.update_edition("e1", {"edition_label": ""})
        self.assertEqual(records(self.google, SHEET_EDITIONS)[0]["edition_label"], "")

    def test_an_edition_no_longer_in_the_catalog_is_gone(self):
        with self.assertRaises(CatalogError) as caught:
            self.catalog.update_edition("e9", {"publisher": "甲出版社"})
        self.assertEqual(caught.exception.kind, CatalogErrorKind.GONE)


if __name__ == "__main__":
    unittest.main()
