# -*- coding: utf-8 -*-
"""
收進（人在曲目總覽上新增的列登記成曲目或版本）的測試：對假 Google 驗證哪些列是新曲目、哪些是新版本，分不出來的留在頁上，
資料夾沿用貼上的或由泠靈建立，以及每一步失敗或回應沒收到後重新打開，不多出曲目、作曲家或資料夾
"""
import os
import sys
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.catalog_constants import (
    SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_INSTRUMENTATION_LOG, SHEET_OVERVIEW, SHEET_PAGE_RECORD, SHEET_PARTS, SHEET_PIECES,
)
from core.catalog_decisions import UndecidedKind
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_models import EditionFields
from core.catalog_sync import WriteSource, place_writes
from core.catalog_folder_todo import FOLDERS_PAGE
from core.catalog_take_in_report import AddedKind, TakenNote
from core.constants import OrchestraType
from core.models import Project
from services.catalog_service import (
    CatalogService, PendingEdition, PendingEditionFolder, PendingPlace, PendingRegistration,
)
from test_catalog_link import records
from test_catalog_overview_page import COLUMNS
from test_catalog_service import add_row
from test_catalog_take_in import FOLDER_URL, TakeInTestCase


class NewRowsTestCase(TakeInTestCase):
    """花好月圓與山村組曲（兩個版本）之外，人在表格下面加列"""

    def add(self, **cells: str) -> None:
        """人在表格下面第一個空白列打一列（欄名對值），編號空白"""
        self.google.sheets.type_row(SHEET_OVERVIEW, [cells.get(column, "") for column in COLUMNS])

    def copy(self, row_id: str, **cells: str) -> list:
        """人複製編號是 row_id 的那一列、貼在最後，改其中幾格；回傳那一列"""
        number = int(self.cell(row_id, "曲名")[1:])
        self.google.sheets.copy_row(SHEET_OVERVIEW, number)
        last = len(self.google.sheets.rows(SHEET_OVERVIEW))
        for column, value in cells.items():
            self.google.sheets.set_cell(SHEET_OVERVIEW, f"{chr(ord('A') + COLUMNS.index(column))}{last}", value)
        return self.google.sheets.rows(SHEET_OVERVIEW)[-1]

    def piece(self, title: str) -> dict:
        """曲目工作表裡叫 title 的那一首（只有一首）"""
        found = [record for record in records(self.google, SHEET_PIECES) if record["title"] == title]
        self.assertEqual(len(found), 1)
        return found[0]

    def editions(self, title: str) -> list:
        """叫 title 的那一首的各個版本"""
        piece_id = self.piece(title)["id"]
        return [record for record in records(self.google, SHEET_EDITIONS) if record["piece_id"] == piece_id]

    def rows_of(self, title: str) -> list:
        """頁上叫 title 的每一列"""
        return [row for row in self.page() if row["曲名"] == title]


class TestNewPiece(NewRowsTestCase):
    """不跟既有曲目相同的一列是新曲目"""

    def test_a_row_with_only_a_title_becomes_a_piece_with_an_edition_and_a_folder(self):
        self.add(曲名="步步高")
        self.open()
        piece, edition = self.piece("步步高"), self.editions("步步高")[0]
        self.assertEqual(piece["active_edition_id"], edition["id"])
        folder = self.google.drive.file(edition["drive_folder_id"])
        self.assertEqual((folder.name, folder.parents), ("步步高", (self.scores,)))
        row = self.shown(edition["id"])
        self.assertEqual((row["曲名"], row["缺譜"], row["樂譜"]), ("步步高", "還沒登記編制", "開啟資料夾"))
        self.assertEqual(self.google.sheets.link(SHEET_OVERVIEW, self.cell(edition["id"], "樂譜")), FOLDER_URL.format(folder.id))
        writes = len(self.google.sheets.writes)
        self.open()
        self.assertEqual((len(self.google.sheets.writes), len(records(self.google, SHEET_PIECES))), (writes, 3))

    def test_the_other_columns_are_taken_in_and_listed(self):
        self.add(**{"曲名": " 步步高 ", "作曲家": "呂文成", "編曲": "彭修文", "區別": "簡易版", "版本": "甲版", "曲種": "合奏",
                    "難度": "3", "時長": "3.5", "備註": "迎新", "版本備註": "有弓法"})
        self.open()
        piece, edition = self.piece("步步高"), self.editions("步步高")[0]
        composer = self.record(SHEET_COMPOSERS, piece["composer_id"])
        self.assertEqual(
            (composer["name"], piece["arranger"], piece["distinction"], piece["genre"], piece["difficulty_level"], piece["notes"]),
            ("呂文成", "彭修文", "簡易版", "合奏", "3", "迎新"),
        )
        self.assertEqual((edition["edition_label"], edition["notes"]), ("甲版", "有弓法"))
        self.assertEqual(self.catalog.piece_detail(piece["id"]).duration_seconds, 210)
        self.assertEqual((self.shown(edition["id"])["曲名"], self.shown(edition["id"])["時長"]), ("步步高", "3:30"))
        added = self.reports[0].added[0]
        self.assertEqual((added.spot.title, added.kind, len(self.reports[0].taken)), ("步步高", AddedKind.PIECE, 0))
        self.assertEqual(added.fields, (
            ("作曲家", "呂文成"), ("編曲", "彭修文"), ("區別", "簡易版"), ("版本", "甲版"), ("曲種", "合奏"), ("難度", "3"),
            ("時長", "3:30"), ("備註", "迎新"), ("版本備註", "有弓法"),
        ))
        self.assertEqual(added.notes, (TakenNote.COMPOSER_ADDED, TakenNote.FOLDER_CREATED))
        log = records(self.google, SHEET_INSTRUMENTATION_LOG)
        self.assertEqual([(row["source"], row["edition_id"], row["new_value"]) for row in log],
                         [(WriteSource.SPREADSHEET.value, edition["id"], "210")])

    def test_a_copied_row_with_another_title_is_a_new_piece_and_the_original_does_not_change(self):
        before = self.record(SHEET_PIECES, "p1"), self.record(SHEET_EDITIONS, "e1")
        copy = self.copy("e1", 曲名="將軍令")
        self.google.sheets.sort_rows(SHEET_OVERVIEW, 0)
        self.assertLess(self.google.sheets.rows(SHEET_OVERVIEW).index(copy), int(self.cell("e2", "曲名")[1:]))
        self.open()
        self.assertEqual((self.record(SHEET_PIECES, "p1"), self.record(SHEET_EDITIONS, "e1")), before)
        piece, edition = self.piece("將軍令"), self.editions("將軍令")[0]
        self.assertEqual((piece["composer_id"], piece["difficulty_level"]), ("c1", "3"))
        # 跟著複製過來的資料夾是原本那首的，另外建一個
        self.assertEqual(self.folder_name(edition["drive_folder_id"]), "將軍令（黃貽鈞）")
        self.assertEqual(self.rows_of("將軍令")[0]["樂譜"], "開啟資料夾")
        self.assertEqual([row["編號"] for row in self.rows_of("花好月圓")], ["e1"])

    def test_a_copy_put_above_the_original_is_still_the_new_one(self):
        copy = self.copy("e1", 曲名="將軍令")
        tab = self.google.sheets._tabs[SHEET_OVERVIEW]
        tab.insert(1, tab.pop())
        self.open()
        self.assertEqual((self.record(SHEET_PIECES, "p1")["title"], len(self.editions("將軍令")), copy[1]), ("花好月圓", 1, "e1"))

    def test_an_id_made_up_by_a_person_is_a_new_row_too(self):
        self.add(曲名="步步高", 編號="25")
        self.open()
        self.assertEqual(self.shown(self.editions("步步高")[0]["id"])["曲名"], "步步高")

    def test_the_red_background_that_came_with_a_copied_row_goes_away(self):
        self.type("e1", "時長", "六分半")
        self.open()
        self.copy("e1", 曲名="將軍令", 時長="5:00")
        self.open()
        new = self.editions("將軍令")[0]["id"]
        self.assertEqual([self.google.sheets.is_marked(SHEET_OVERVIEW, self.cell(row, "時長")) for row in ("e1", new)], [True, False])

    def test_an_unreadable_value_is_marked_and_the_rest_of_the_row_is_taken_in(self):
        self.add(曲名="步步高", 時長="三分半")
        self.open()
        new = self.editions("步步高")[0]["id"]
        self.assertTrue(self.google.sheets.is_marked(SHEET_OVERVIEW, self.cell(new, "時長")))
        self.assertEqual([(cell.spot.title, cell.typed) for cell in self.reports[0].unread], [("步步高", "三分半")])
        self.type(new, "時長", "3:30")
        self.open()
        self.assertEqual(self.shown(new)["時長"], "3:30")
        self.assertEqual(self.taken(), [("步步高", "時長", "", "3:30")])
        self.assertFalse(self.google.sheets.is_marked(SHEET_OVERVIEW, self.cell(new, "時長")))

    def test_rows_that_cannot_be_told_what_they_are_stay_and_are_listed_only_on_open(self):
        self.add(作曲家="呂文成")
        self.add(曲名="步步高", 樂譜="櫃子第二層")
        page = self.page()
        self.catalog.update_piece("p1", {"genre": "合奏"})
        self.assertEqual(self.reports, [])
        self.open()
        self.assertEqual(len(records(self.google, SHEET_PIECES)), 2)
        self.assertEqual(self.page()[-2:], page[-2:])
        self.assertEqual([(cell.spot.title, cell.spot.column, cell.typed) for cell in self.reports[-1].unread],
                         [("第 5 列", "曲名", ""), ("步步高", "樂譜", "櫃子第二層")])
        writes = len(self.google.sheets.writes)
        self.open()
        self.assertEqual(len(self.google.sheets.writes), writes)

    def test_a_row_emptied_by_a_person_is_nothing(self):
        self.google.sheets.type_row(SHEET_OVERVIEW, ["", "e1"])
        self.open()
        self.assertEqual((self.reports, len(records(self.google, SHEET_PIECES))), ([], 2))

    def test_a_new_composer_in_several_rows_is_added_once(self):
        self.add(曲名="步步高", 作曲家="呂文成")
        self.add(曲名="平湖秋月", 作曲家=" 呂文成 ")
        self.type("e2", "作曲家", "呂文成")
        self.open()
        self.assertEqual([record["name"] for record in records(self.google, SHEET_COMPOSERS)], ["黃貽鈞", "呂文成"])
        self.assertEqual({self.piece(title)["composer_id"] for title in ("步步高", "平湖秋月", "山村組曲")},
                         {records(self.google, SHEET_COMPOSERS)[1]["id"]})

    def test_the_sheet_requests_do_not_grow_with_the_number_of_rows(self):
        counts = []
        for size in (1, 60):
            self.setUp()
            for n in range(size):
                self.add(曲名=f"曲{n}", 作曲家=f"作曲家{n}")
            before = self.google.sheets_requests
            self.open()
            self.assertEqual(len(self.reports[0].added), size)
            counts.append(self.google.sheets_requests - before)
        self.assertEqual(counts[0], counts[1])


class TestNewEdition(NewRowsTestCase):
    """曲名、作曲家、編曲與區別都跟既有曲目相同、版本名稱不同的是新版本"""

    def test_a_row_with_a_new_edition_name_is_a_second_edition(self):
        self.type("e1", "版本", "原版")
        self.add(曲名="花好月圓", 作曲家="黃貽鈞", 版本="簡易版", 版本備註="沒有高音笙")
        self.open()
        first, second = self.editions("花好月圓")
        self.assertEqual((first["edition_label"], second["edition_label"], second["notes"]), ("原版", "簡易版", "沒有高音笙"))
        self.assertEqual(self.record(SHEET_PIECES, "p1")["active_edition_id"], "e1")
        # 兩個版本收進同一個曲目資料夾，同新建版本
        folders = [self.google.drive.file(edition["drive_folder_id"]) for edition in (first, second)]
        self.assertEqual([folder.name for folder in folders], ["原版", "簡易版"])
        self.assertEqual(folders[0].parents, folders[1].parents)
        parent = self.google.drive.file(folders[0].parents[0])
        self.assertEqual((parent.name, parent.parents), ("花好月圓（黃貽鈞）", (self.scores,)))
        row = self.shown(second["id"])
        self.assertEqual((row["難度"], row["時長"]), ("3", "4:30"))
        self.assertEqual([(added.kind, added.spot.title, added.spot.record, added.fields) for added in self.reports[0].added],
                         [(AddedKind.EDITION, "花好月圓", "簡易版", (("版本", "簡易版"), ("版本備註", "沒有高音笙")))])

    def test_two_rows_added_together_are_two_editions_of_one_new_piece(self):
        for label, level in (("甲版", ""), ("乙版", "4")):
            self.add(曲名="步步高", 作曲家="呂文成", 版本=label, 難度=level)
        self.open()
        editions = self.editions("步步高")
        self.assertEqual([edition["edition_label"] for edition in editions], ["甲版", "乙版"])
        self.assertEqual((self.piece("步步高")["difficulty_level"], self.piece("步步高")["active_edition_id"]), ("4", editions[0]["id"]))
        self.assertEqual([row["難度"] for row in self.rows_of("步步高")], ["4", "4"])
        folders = [self.google.drive.file(edition["drive_folder_id"]) for edition in editions]
        self.assertEqual([folder.name for folder in folders], ["甲版", "乙版"])
        self.assertEqual(folders[0].parents, folders[1].parents)
        self.assertEqual([folder.name for folder in self.google.drive.children(self.scores)],
                         ["花好月圓（黃貽鈞）", "山村組曲", "步步高（呂文成）"])
        self.assertEqual([added.kind for added in self.reports[0].added], [AddedKind.PIECE, AddedKind.EDITION])

    def test_rows_that_cannot_be_told_apart_stay_on_the_page(self):
        cases = (
            (dict(曲名="花好月圓", 作曲家="黃貽鈞"), UndecidedKind.INDISTINCT),
            (dict(曲名="山村組曲", 版本=" 甲版"), UndecidedKind.EDITION_NAME),
            (dict(曲名="花好月圓", 作曲家="黃貽鈞", 版本="簡易版"), UndecidedKind.UNNAMED_EDITION),
        )
        for cells, kind in cases:
            with self.subTest(kind=kind):
                self.setUp()
                self.add(**cells)
                before = self.page(), self.google.drive.everything(), records(self.google, SHEET_EDITIONS)
                self.open()
                self.assertEqual((self.page(), self.google.drive.everything(), records(self.google, SHEET_EDITIONS)), before)
                self.assertEqual(self.undecided(), [(cells["曲名"], kind)])

    def test_the_same_new_piece_twice_without_edition_names_is_taken_in_once(self):
        for _ in range(2):
            self.add(曲名="步步高")
        self.open()
        self.assertEqual((len(self.editions("步步高")), self.undecided()), (1, [("步步高", UndecidedKind.INDISTINCT)]))
        self.open()
        self.assertEqual(len(self.editions("步步高")), 1)

    def test_the_named_row_wins_no_matter_which_comes_first(self):
        for labels in (("", "乙版"), ("乙版", "")):
            with self.subTest(labels=labels):
                self.setUp()
                for label in labels:
                    self.add(曲名="步步高", 版本=label)
                self.open()
                self.assertEqual([edition["edition_label"] for edition in self.editions("步步高")], ["乙版"])

    def test_an_edition_of_a_piece_that_has_none_becomes_its_first(self):
        add_row(self.google, SHEET_PIECES, id="p3", title="將軍令", genre="合奏")
        self.open()
        self.add(曲名="將軍令", 版本="甲版")
        self.open()
        edition = self.editions("將軍令")[0]
        self.assertEqual(self.piece("將軍令")["active_edition_id"], edition["id"])
        self.assertEqual([(row["編號"], row["曲種"]) for row in self.rows_of("將軍令")], [(edition["id"], "合奏")])

    def test_the_row_of_a_piece_without_editions_is_taken_in_together_with_its_first_edition(self):
        add_row(self.google, SHEET_PIECES, id="p3", title="將軍令")
        self.open()
        self.reports.clear()
        self.type("p3", "難度", "4")
        self.add(曲名="將軍令", 版本="甲版")
        self.open()
        edition = self.editions("將軍令")[0]
        self.assertEqual(self.piece("將軍令")["difficulty_level"], "4")
        self.assertEqual([(row["編號"], row["版本"], row["難度"]) for row in self.rows_of("將軍令")], [(edition["id"], "甲版", "4")])
        self.assertEqual(self.taken(), [("將軍令", "難度", "", "4")])
        writes = len(self.google.sheets.writes)
        self.open()
        self.assertEqual(len(self.google.sheets.writes), writes)

    def test_a_field_of_the_piece_fills_a_blank_but_does_not_replace_a_value(self):
        self.add(曲名="山村組曲", 版本="丙版", 難度="5", 備註="迎新")
        self.type("e2", "備註", "速度偏快")
        self.open()
        new = self.editions("山村組曲")[2]["id"]
        self.assertEqual((self.record(SHEET_PIECES, "p2")["difficulty_level"], self.record(SHEET_PIECES, "p2")["notes"]),
                         ("5", "速度偏快"))
        self.assertEqual((self.shown("e2")["難度"], self.shown(new)["備註"]), ("5", "迎新"))
        self.assertEqual(self.taken(), [("山村組曲", "備註", "", "速度偏快"), ("山村組曲", "難度", "", "5")])
        for _ in range(2):
            self.assertEqual(self.undecided(), [("山村組曲", UndecidedKind.BOTH_CHANGED)])
            self.open()
        self.assertEqual(self.record(SHEET_PIECES, "p2")["notes"], "速度偏快")

    def test_what_was_only_copied_does_not_argue_with_a_change_to_the_original(self):
        self.type("e2", "難度", "3")
        self.open()
        self.copy("e2", 版本="丙版")
        self.type("e3", "難度", "4")
        self.open()
        self.assertEqual([row["難度"] for row in self.rows_of("山村組曲")], ["4"] * 3)
        self.assertEqual(self.reports[-1].undecided, ())


class TestPastedFolder(NewRowsTestCase):
    """貼了資料夾連結的沿用那個資料夾，不多建、不搬動"""

    def add_with_folder(self, folder_id: str, **cells: str) -> None:
        """加一列並在樂譜欄貼上資料夾的網址"""
        self.add(**cells)
        url = FOLDER_URL.format(folder_id)
        self.google.sheets.type_link(SHEET_OVERVIEW, self.google.sheets.cell_of(SHEET_OVERVIEW, "樂譜", len(self.google.sheets.rows(SHEET_OVERVIEW))), url, url)

    def test_the_pasted_folder_is_used(self):
        folder = self.google.drive.add_folder("步步高舊譜", self.root)
        before = self.google.drive.everything()
        self.add_with_folder(folder, 曲名="步步高")
        self.open()
        self.assertEqual(self.editions("步步高")[0]["drive_folder_id"], folder)
        self.assertEqual(self.google.drive.everything(), before)
        self.assertEqual(self.rows_of("步步高")[0]["樂譜"], "開啟資料夾")
        self.assertEqual(self.reports[0].added[0].notes, (TakenNote.FOLDER_LINKED,))

    def test_a_folder_that_cannot_be_used_leaves_the_row(self):
        for folder in ("nowhere", self.moon_folder):
            with self.subTest(folder=folder):
                self.setUp()
                self.add_with_folder(folder, 曲名="步步高")
                self.open()
                self.assertEqual(self.undecided(), [("步步高", UndecidedKind.FOLDER)])
                self.assertEqual(len(records(self.google, SHEET_PIECES)), 2)

    def test_two_new_rows_cannot_share_a_folder(self):
        folder = self.google.drive.add_folder("舊譜", self.root)
        for title in ("步步高", "將軍令"):
            self.add_with_folder(folder, 曲名=title)
        self.open()
        self.assertEqual((self.editions("步步高")[0]["drive_folder_id"], self.undecided()),
                         (folder, [("將軍令", UndecidedKind.FOLDER)]))


class TestFailures(NewRowsTestCase):
    """每一步失敗或回應沒收到後重新打開（記在記憶體裡的都沒有了），結果都一樣，不多出曲目、作曲家或資料夾"""

    def assert_registered_once(self) -> None:
        """步步高兩個版本、花好月圓多一個版本，各有自己的資料夾；沒有多的列、資料夾與待辦"""
        self.assertEqual([record["title"] for record in records(self.google, SHEET_PIECES)], ["花好月圓", "山村組曲", "步步高"])
        self.assertEqual([record["name"] for record in records(self.google, SHEET_COMPOSERS)], ["黃貽鈞", "呂文成"])
        self.assertEqual({title: sorted(edition["edition_label"] for edition in self.editions(title)) for title in ("步步高", "花好月圓")},
                         {"步步高": ["乙版", "甲版"], "花好月圓": ["原版", "簡易版"]})
        scores = {folder.name: folder.id for folder in self.google.drive.children(self.current_scores())}
        self.assertEqual(sorted(scores), sorted(["花好月圓（黃貽鈞）", "步步高（呂文成）", *self.others]))
        for title, name in (("步步高", "步步高（呂文成）"), ("花好月圓", "花好月圓（黃貽鈞）")):
            wanted = {edition["edition_label"]: edition["drive_folder_id"] for edition in self.editions(title)}
            self.assertEqual({folder.name: folder.id for folder in self.google.drive.children(scores[name])}, wanted)
        self.assertEqual({row["樂譜"] for row in self.page()}, {"開啟資料夾"})
        self.assertNotIn(FOLDERS_PAGE, [row[1] for row in self.google.sheets.rows(SHEET_PAGE_RECORD)])

    def current_scores(self) -> str:
        """「樂譜」；整個 Drive 只有一個"""
        found = self.google.drive.files_named("樂譜")
        self.assertEqual(len(found), 1)
        return found[0].id

    def fail_every_step(self, prepare, act) -> int:
        """act 的每一次請求各失敗一次（沒生效、生效了沒收到回應），之後以新的譜庫服務打開；回傳失敗過幾次"""
        reached = 0
        for applied in (False, True):
            for step in range(1, 80):
                with self.subTest(applied=applied, step=step):
                    self.setUp()
                    prepare()
                    start = self.google.requests
                    self.google.fail_at(start + step, CatalogErrorKind.OFFLINE, applied=applied)
                    try:
                        act()
                    except CatalogError:
                        pass
                    if self.google.requests - start < step:
                        break
                    reached += 1
                    self.reopened()
                    self.open()
                    self.assert_registered_once()
                    writes, requests = len(self.google.sheets.writes), self.google.drive_requests
                    self.open()
                    self.assertEqual((len(self.google.sheets.writes), self.google.drive_requests), (writes, requests))
        return reached

    def add_rows(self) -> None:
        """一首新曲目的兩個版本，與花好月圓的第二個版本"""
        self.others = ["山村組曲"]
        self.type("e1", "版本", "原版")
        self.add(曲名="步步高", 作曲家="呂文成", 版本="甲版")
        self.add(曲名="花好月圓", 作曲家="黃貽鈞", 版本="簡易版")
        self.add(曲名="步步高", 作曲家="呂文成", 版本="乙版")

    def test_opening(self):
        reached = self.fail_every_step(self.add_rows, lambda: self.catalog.open_with(lambda: None))
        self.assertGreater(reached, 30)

    def test_another_write(self):
        reached = self.fail_every_step(self.add_rows, lambda: self.catalog.update_piece("p2", {"genre": "合奏"}))
        self.assertGreater(reached, 30)

    def test_a_catalog_that_has_no_scores_folder_yet(self):
        def prepare() -> None:
            """「樂譜」丟進垃圾桶了，各版本的資料夾在別處"""
            self.add_rows()
            self.others = []
            other = self.google.drive.add_folder("舊的", self.root)
            for folder in (self.moon_folder, self.village_folder):
                self.google.drive._items[folder].parents = [other]
            self.google.drive.trash(self.scores)
            self.reopened()
        reached = self.fail_every_step(prepare, lambda: self.catalog.open_with(lambda: None))
        self.assertGreater(reached, 30)

    def reopened(self) -> None:
        super().reopened()
        self.catalog = CatalogService(self.google.sheets, self.google.drive, root_folder_id=self.root)
        self.catalog.watch_take_in(self.reports.append)

    def test_an_edition_typed_after_the_folder_was_made_but_not_recorded(self):
        self.others = ["山村組曲"]
        self.type("e1", "版本", "原版")
        self.add(曲名="花好月圓", 作曲家="黃貽鈞", 版本="簡易版")
        self.open()
        self.add(曲名="步步高", 作曲家="呂文成", 版本="甲版")
        self.google.drive.fail_create_folder(4, CatalogErrorKind.OFFLINE, applied=True)
        opened = self.catalog.open_with(lambda: None)
        self.assertEqual((opened.error, opened.folder_error.kind), (None, CatalogErrorKind.OFFLINE))
        self.assertEqual(self.reports[-1].added[0].notes[-1], TakenNote.FOLDER_PENDING)
        self.add(曲名="步步高", 作曲家="呂文成", 版本="乙版")
        self.reopened()
        self.open()
        self.assert_registered_once()

    def test_the_button_for_a_missing_folder_does_not_make_a_second_one(self):
        self.add(曲名="步步高")
        self.google.drive.fail_create_folder(2, CatalogErrorKind.OFFLINE, applied=True)
        self.assertIsNotNone(self.catalog.open_with(lambda: None).folder_error)
        edition = self.editions("步步高")[0]["id"]
        self.catalog.create_edition_folder(PendingEditionFolder(edition, self.root))
        self.assertEqual([folder.id for folder in self.google.drive.files_named("步步高")],
                         [self.record(SHEET_EDITIONS, edition)["drive_folder_id"]])

    def test_the_folder_of_a_deleted_piece_is_not_made(self):
        self.add(曲名="步步高")
        self.google.drive.fail_create_folder(2, CatalogErrorKind.OFFLINE)
        self.catalog.open_with(lambda: None)
        self.catalog.delete_piece(self.piece("步步高")["id"])
        self.open()
        self.assertEqual(self.google.drive.files_named("步步高"), [])
        self.assertNotIn(FOLDERS_PAGE, [row[1] for row in self.google.sheets.rows(SHEET_PAGE_RECORD)])

    def test_the_usage_limit_starts_over_and_registers_it_once(self):
        self.add(曲名="步步高", 作曲家="呂文成")
        self.google.sheets.fail_write(1, CatalogErrorKind.RATE_LIMITED)
        self.open()
        self.assertEqual((len(self.editions("步步高")), len(records(self.google, SHEET_COMPOSERS))), (1, 2))

    def test_two_windows_reading_at_the_same_time_register_it_once(self):
        self.add(曲名="步步高")
        other = CatalogService(self.google.sheets, self.google.drive)
        meanwhile = threading.Thread(target=other.open_with, args=(lambda: None,))

        def open_the_other() -> None:
            """這邊讀好、還沒寫的時候，另一個視窗也打開"""
            meanwhile.start()
            meanwhile.join(0.3)
        # 列出工作表、讀取之後
        self.google.before_request(self.google.requests + 3, open_the_other)
        self.open()
        meanwhile.join()
        self.assertEqual(len(self.editions("步步高")), 1)


class TestBeforeEveryWrite(NewRowsTestCase):
    """泠靈每次寫入之前先收進新增的列，規劃時看得到"""

    def test_linking_to_a_new_piece_that_is_already_typed_on_the_page_is_refused(self):
        self.add(曲名="步步高")
        with self.assertRaises(CatalogError) as raised:
            self.catalog.create_place(PendingPlace("步步高", root_folder_id=self.root), OrchestraType.CHINESE)
        self.assertIs(raised.exception.kind, CatalogErrorKind.INDISTINCT)
        self.assertEqual((len(self.editions("步步高")), len(self.reports[0].added)), (1, 1))

    def test_a_new_edition_with_the_name_typed_on_the_page_is_refused(self):
        self.add(曲名="山村組曲", 版本="丙版")
        with self.assertRaises(CatalogError) as raised:
            self.catalog.create_edition(PendingEdition("p2", EditionFields("丙版"), {}, self.root))
        self.assertIs(raised.exception.kind, CatalogErrorKind.EDITION_NAME)

    def test_registering_a_deposited_file_takes_the_row_in_first(self):
        self.add(曲名="步步高")
        file = self.google.drive.file(self.google.drive.add_file("總譜.pdf", self.moon_folder))
        self.catalog.register_files(PendingRegistration("e1", "", {}, score=file))
        self.assertEqual(len(self.editions("步步高")), 1)
        self.assertEqual([part["edition_id"] for part in records(self.google, SHEET_PARTS)], ["e1"])

    def test_deleting_the_piece_deletes_the_edition_typed_on_the_page_too(self):
        self.add(曲名="花好月圓", 作曲家="黃貽鈞", 版本="簡易版")
        self.type("e1", "版本", "原版")
        self.catalog.delete_piece("p1")
        self.assertEqual([record["id"] for record in records(self.google, SHEET_EDITIONS)], ["e2", "e3"])
        self.assertEqual((self.column("曲名"), [report.added for report in self.reports]), (["山村組曲"] * 2, []))
        folders = self.google.drive.everything()
        self.open()
        self.assertEqual((self.column("曲名"), self.google.drive.everything()), (["山村組曲"] * 2, folders))


class TestUsable(NewRowsTestCase):
    """新登記的曲目在連線對話框與譜庫視窗都看得到、連得上、存得進去"""

    def test_it_is_listed_linkable_and_has_a_folder_to_store_in(self):
        self.add(曲名="步步高")
        opened = self.catalog.open_with(self.catalog.link_targets)
        piece = next(piece for piece in opened.value.pieces if piece.title == "步步高")
        self.assertIn("步步高", [listing.text for listing in self.catalog.overview(self.root).listings])
        self.assertEqual(self.catalog.overview(self.root).unregistered, [])
        place = self.catalog.read_place(piece.active_edition_id, "", OrchestraType.CHINESE)
        project = Project()
        group = project.add_group("步步高", "總譜")
        project.set_instruments(group, ["曲笛"])
        project.link_group(group, place)
        outcome = self.catalog.sync_instrumentation(
            place_writes(project), OrchestraType.CHINESE, "me@example.com", WriteSource.SAVE, {},
        )
        self.assertTrue(outcome.written)
        self.assertEqual(self.rows_of("步步高")[0]["編制"], "曲笛")
        files = self.catalog.place_files([(piece.active_edition_id, "")])[(piece.active_edition_id, "")]
        self.assertEqual(self.folder_name(files.folder_id), "步步高")


if __name__ == "__main__":
    unittest.main()
