# -*- coding: utf-8 -*-
"""
判斷不了的改動由人選的測試：對假 Google 驗證每一種情況都列得出來、每個選擇的結果，選之前與先不處理時什麼都不改，
選好到寫入之間又變了的重新列出，以及失敗或回應沒收到後以同樣的選擇再送一次結果相同
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.catalog_constants import (
    SHEET_DURATIONS, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_OVERVIEW, SHEET_PARTS, SHEET_PARTS_PAGE, SHEET_PERFORMANCES,
    SHEET_PERFORMANCES_PAGE, SHEET_PIECES,
)
from core.catalog_decisions import Picked, UndecidedChange, UndecidedKind
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_take_in_report import AddedKind
from core.catalog_pages import PAGES
from core.constants import OrchestraType
from core.locale import get_locale, set_locale
from services.catalog_service import CatalogService
from test_catalog_link import records
from test_catalog_overview_page import COLUMNS
from test_catalog_service import add_row
from test_catalog_take_in import FOLDER_URL
from test_catalog_take_in_rows import NewRowsTestCase

DRIVE_KEPT = "Drive 上的檔不動。"


def pick(change: UndecidedChange, choice: str, **fields: str) -> Picked:
    """選按鈕上寫著 choice 的那個，欄位（名稱的一部分 → 填的字）填好"""
    texts = [each.text.text for each in change.choices]
    index = texts.index(choice)
    values = {}
    for name, text in fields.items():
        entry = next(entry for entry in change.choices[index].fields if entry.label.text == name)
        values[entry.key] = text
    assert change.choices[index].filled(values), (texts, fields)
    return Picked(change, index, tuple(values.items()))


class DecisionTestCase(NewRowsTestCase):
    """花好月圓（一個版本）與山村組曲（甲版、乙版），打開後列出判斷不了的"""

    def setUp(self):
        super().setUp()
        self.addCleanup(set_locale, get_locale())
        set_locale("zh_TW")

    def listed(self) -> list:
        """打開譜庫，交回判斷不了的每一處"""
        opened = self.catalog.open_with(lambda: None)
        self.assertEqual((opened.error, opened.folder_error), (None, None))
        return list(opened.undecided)

    def only(self) -> UndecidedChange:
        """打開譜庫，判斷不了的只有一處"""
        changes = self.listed()
        self.assertEqual(len(changes), 1, changes)
        return changes[0]

    def settle(self, *decisions: Picked) -> list:
        """套用選的，交回還判斷不了的；之後再打開一次，列出的相同、沒有別的要寫"""
        report = self.catalog.settle(decisions)
        writes = len(self.google.sheets.writes)
        self.assertEqual([change.situation for change in self.listed()], [change.situation for change in report.undecided])
        self.assertEqual(len(self.google.sheets.writes), writes)
        return list(report.undecided)

    def everything(self) -> tuple:
        """譜庫目錄每張工作表與 Drive 的全部內容"""
        return {title: self.google.sheets.rows(title) for title in self.google.sheets.tabs()}, self.google.drive.everything()

    def remove(self, *row_ids: str) -> None:
        """人在曲目總覽刪掉這幾列"""
        for row_id in row_ids:
            self.google.sheets.remove_row(SHEET_OVERVIEW, int(self.cell(row_id, "曲名")[1:]))

    def register(self) -> None:
        """山村組曲的甲版有總譜與兩個聲部，其中一個登記了檔案；兩個樂章；甲版與花好月圓各演過"""
        for movement in ("m1", "m2"):
            add_row(self.google, SHEET_MOVEMENTS, id=movement, piece_id="p2", name=movement)
        add_row(self.google, SHEET_PARTS, id="s2", edition_id="e2", is_score="TRUE", drive_file_id="f0")
        add_row(self.google, SHEET_PARTS, id="t1", edition_id="e2", instrument_name="琵琶", drive_file_id="f1")
        add_row(self.google, SHEET_PARTS, id="t2", edition_id="e2", instrument_name="中阮")
        add_row(self.google, SHEET_PARTS, id="t3", edition_id="e3", instrument_name="琵琶")
        add_row(self.google, SHEET_PERFORMANCES, id="f1", piece_id="p2", edition_id="e2", performance_date="2026-05-20")
        add_row(self.google, SHEET_PERFORMANCES, id="f2", piece_id="p2", edition_id="e3", performance_date="2026-12-11")
        add_row(self.google, SHEET_PERFORMANCES, id="f3", piece_id="p1", edition_id="e1", performance_date="2026-12-11")
        self.open()


class TestEmptiedRowMeanwhileChanged(DecisionTestCase):
    """整列清空、還沒選之前，譜庫那邊又改了"""

    def test_the_row_stays_empty_and_is_still_the_same_question(self):
        for column in range(len(COLUMNS)):
            if COLUMNS[column] != "編號":
                self.google.sheets.set_cell(SHEET_OVERVIEW, f"{chr(ord('A') + column)}2", "")
        self.assertEqual(self.only().kind, UndecidedKind.EMPTIED)
        self.catalog.update_piece("p1", {"arranger": "彭修文"})
        change = self.only()
        self.assertEqual((change.kind, self.google.sheets.rows(SHEET_OVERVIEW)[1]), (UndecidedKind.EMPTIED, ["", "e1"]))
        self.assertEqual(self.settle(pick(change, "放回")), [])
        self.assertEqual((self.shown("e1")["曲名"], self.shown("e1")["編曲"]), ("花好月圓", "彭修文"))


class TestMissingRow(DecisionTestCase):
    """少了一列：放回或從譜庫移除，選之前什麼都不改"""

    def test_nothing_changes_before_the_choice_and_it_is_listed_every_time(self):
        self.register()
        self.remove("e2")
        before = self.everything()
        for _ in range(2):
            change = self.only()
            self.assertEqual((change.spot.title, change.spot.record, change.kind), ("山村組曲", "甲版", UndecidedKind.MISSING))
            self.assertEqual([choice.text.text for choice in change.choices], ["放回", "從譜庫移除"])
        self.assertEqual(self.everything(), before)

    def test_put_back_brings_the_same_row_next_to_the_other_edition(self):
        before = self.page()
        self.remove("e2")
        self.assertEqual(self.settle(pick(self.only(), "放回")), [])
        self.assertEqual(sorted(self.page(), key=lambda row: row["編號"]), before)
        self.assertEqual([row["編號"] for row in self.page()][0], "e1")
        self.assertEqual(self.google.sheets.link(SHEET_OVERVIEW, self.cell("e2", "樂譜")), FOLDER_URL.format(self.first_folder))

    def test_a_row_put_back_shows_what_the_catalog_has_now(self):
        self.remove("e1")
        self.catalog.update_piece("p1", {"notes": "適合迎新"})
        self.assertEqual(self.settle(pick(self.only(), "放回")), [])
        self.assertEqual((self.shown("e1")["曲名"], self.shown("e1")["備註"]), ("花好月圓", "適合迎新"))

    def test_removing_one_of_two_editions_leaves_the_piece_and_the_other_edition(self):
        self.register()
        self.google.sheets.append_by_another_computer(SHEET_DURATIONS, ["d2", "e2", "", "600"])
        self.google.sheets.append_by_another_computer(SHEET_DURATIONS, ["d3", "e3", "", "500"])
        self.google.sheets.append_by_another_computer(SHEET_DURATIONS, ["d4", "e2", "m1", "90"])
        self.open()
        self.assertEqual(self.shown("e3")["時長"], "10:00")
        other = self.record(SHEET_EDITIONS, "e3"), self.shown("e3"), self.google.drive.everything()
        self.remove("e2")
        change = self.only()
        self.assertEqual(
            [note.text for note in change.choices[1].note],
            ["一起移除：2 個聲部、2 份譜的登記。", "1 場演出留著，不再寫版本。", DRIVE_KEPT],
        )
        self.assertEqual(self.settle(pick(change, "從譜庫移除")), [])
        self.assertEqual((self.record(SHEET_EDITIONS, "e3"), self.shown("e3"), self.google.drive.everything()), other)
        piece = self.record(SHEET_PIECES, "p2")
        self.assertEqual((piece["title"], piece["active_edition_id"]), ("山村組曲", "e3"))
        self.assertEqual([record["id"] for record in records(self.google, SHEET_EDITIONS)], ["e1", "e3"])
        self.assertEqual([record["id"] for record in records(self.google, SHEET_PARTS)], ["t3"])
        self.assertEqual([record["id"] for record in records(self.google, SHEET_MOVEMENTS)], ["m1", "m2"])
        self.assertEqual([(record["id"], record["edition_id"]) for record in records(self.google, SHEET_PERFORMANCES)],
                         [("f1", ""), ("f2", "e3"), ("f3", "e1")])
        self.assertEqual(self.catalog.piece_detail("p2").duration_seconds, 600)
        self.assertEqual(self.catalog.read_place("e3", "m1", self.orchestra_type()).duration_seconds, 90)
        # 另外兩頁也沒有這個版本了
        self.assertEqual([row[1] for row in self.google.sheets.rows(SHEET_PARTS_PAGE)[1:]], ["score:e3:", "t3"])
        self.assertEqual(sorted(row[4] if len(row) > 4 else "" for row in self.google.sheets.rows(SHEET_PERFORMANCES_PAGE)[1:]),
                         ["", "", "乙版"])

    @staticmethod
    def orchestra_type() -> OrchestraType:
        """讀編制時給的樂團類型"""
        return OrchestraType.CHINESE

    def test_removing_the_last_edition_removes_the_piece(self):
        self.register()
        self.remove("e1")
        drive = self.google.drive.everything()
        change = self.only()
        self.assertEqual([note.text for note in change.choices[1].note], ["一起移除：1 場演出。", DRIVE_KEPT])
        self.assertEqual(self.settle(pick(change, "從譜庫移除")), [])
        self.assertEqual([record["id"] for record in records(self.google, SHEET_PIECES)], ["p2"])
        self.assertEqual([record["id"] for record in records(self.google, SHEET_PERFORMANCES)], ["f1", "f2"])
        self.assertEqual((self.column("編號"), self.google.drive.everything()), (["e2", "e3"], drive))

    def test_removing_every_edition_at_once_removes_the_piece_and_says_so_first(self):
        self.register()
        self.remove("e2", "e3")
        changes = self.listed()
        for change in changes:
            self.assertIn("這首的版本都移除時，曲目與 2 個樂章、2 場演出一起移除。", [note.text for note in change.choices[1].note])
        self.assertEqual(self.settle(*(pick(change, "從譜庫移除") for change in changes)), [])
        self.assertEqual([record["id"] for record in records(self.google, SHEET_PIECES)], ["p1"])
        for sheet in (SHEET_MOVEMENTS, SHEET_PARTS):
            self.assertEqual(records(self.google, sheet), [])

    def test_a_piece_without_an_edition_can_be_removed_too(self):
        add_row(self.google, SHEET_PIECES, id="p3", title="將軍令")
        self.open()
        self.remove("p3")
        change = self.only()
        self.assertEqual([note.text for note in change.choices[1].note], [DRIVE_KEPT])
        self.assertEqual(self.settle(pick(change, "從譜庫移除")), [])
        self.assertEqual([record["id"] for record in records(self.google, SHEET_PIECES)], ["p1", "p2"])

    def test_an_emptied_row_can_be_put_back_or_removed(self):
        for choice, left in (("放回", ["p1", "p2"]), ("從譜庫移除", ["p2"])):
            with self.subTest(choice=choice):
                self.setUp()
                before = self.shown("e1")
                for column in COLUMNS:
                    if column != "編號":
                        self.type("e1", column, "")
                change = self.only()
                self.assertEqual((change.kind, change.choices[0].puts_back), (UndecidedKind.EMPTIED, True))
                self.assertEqual(self.settle(pick(change, choice)), [])
                self.assertEqual([record["id"] for record in records(self.google, SHEET_PIECES)], left)
                self.assertEqual([row for row in self.page() if row["編號"] == "e1"], [before] if len(left) == 2 else [])

    def test_a_removed_piece_makes_room_for_the_row_typed_again(self):
        self.remove("e1")
        self.add(曲名="花好月圓", 作曲家="黃貽鈞")
        gone = next(change for change in self.listed() if change.kind is UndecidedKind.MISSING)
        self.assertEqual(self.settle(pick(gone, "從譜庫移除")), [])
        self.assertNotEqual(self.piece("花好月圓")["id"], "p1")
        self.assertEqual(len(self.rows_of("花好月圓")), 1)

    def test_the_last_row_of_the_page_can_be_removed_and_the_next_one_fills_in(self):
        self.catalog.delete_piece("p2")
        self.remove("e1")
        self.google.sheets.type_row(SHEET_OVERVIEW, [""])
        self.assertEqual(self.settle(pick(self.only(), "從譜庫移除")), [])
        self.assertEqual(records(self.google, SHEET_PIECES), [])
        self.add(曲名="步步高")
        self.open()
        self.assertEqual(self.column("曲名")[-1], "步步高")


class TestWholePage(DecisionTestCase):
    """整頁不見時直接重建，不問"""

    PAGES = (SHEET_OVERVIEW, SHEET_PERFORMANCES_PAGE, SHEET_PARTS_PAGE)

    def test_a_deleted_page_comes_back_with_the_same_rows(self):
        for title in self.PAGES:
            with self.subTest(page=title):
                self.setUp()
                self.register()
                before = self.google.sheets.rows(title)
                self.google.sheets.delete_tab(title)
                self.assertEqual(self.listed(), [])
                self.assertEqual(self.google.sheets.rows(title), before)
                self.assertEqual(self.google.sheets.visible_tabs()[:5], [page.title for page in PAGES])

    def test_a_page_with_everything_cleared_is_filled_again(self):
        for title in self.PAGES:
            with self.subTest(page=title):
                self.setUp()
                self.register()
                before = self.google.sheets.rows(title)
                for row in self.google.sheets._tabs[title]:
                    row[:] = [""] * len(row)
                self.assertEqual(self.listed(), [])
                self.assertEqual(self.google.sheets.rows(title), before)


class TestIndistinct(DecisionTestCase):
    """跟既有曲目分不出來"""

    def twin(self) -> UndecidedChange:
        """加一列跟花好月圓完全相同的，難度不同"""
        self.add(曲名="花好月圓", 作曲家="黃貽鈞", 難度="2", 版本備註="鉛筆弓法")
        return self.only()

    def test_a_new_row_is_compared_with_the_existing_piece(self):
        change = self.twin()
        self.assertEqual(change.reason.text, "新增的列跟已有的曲目分不出來。")
        self.assertEqual([head.text for head in change.comparison.heads], ["新增的列", "已有的"])
        self.assertEqual(change.comparison.rows, (
            ("曲名", ("花好月圓", "花好月圓")), ("作曲家", ("黃貽鈞", "黃貽鈞")), ("編曲", ("", "")), ("區別", ("", "")),
            ("版本", ("", "")), ("難度", ("2", "3")), ("時長", ("", "4:30")),
        ))
        self.assertEqual([choice.text.text for choice in change.choices], ["是另一首曲目", "是同一首的另一個版本", "不要這一列"])

    def test_it_is_another_piece(self):
        self.assertEqual(self.settle(pick(self.twin(), "是另一首曲目", 區別="簡易版")), [])
        found = [record for record in records(self.google, SHEET_PIECES) if record["title"] == "花好月圓"]
        self.assertEqual([(record["distinction"], record["difficulty_level"]) for record in found], [("", "3"), ("簡易版", "2")])
        self.assertEqual([row["區別"] for row in self.rows_of("花好月圓")], ["", "簡易版"])
        self.assertEqual(self.reports[-1].added[0].kind if self.reports[-1].added else self.reports[-2].added[0].kind, AddedKind.PIECE)

    def test_it_is_another_edition_and_the_original_gets_its_name(self):
        rest = self.settle(pick(self.twin(), "是同一首的另一個版本", 新的版本名稱="簡易版", 原本的版本名稱="原版"))
        # 填的難度跟曲目的不同，接著問用哪一個
        self.assertEqual([(change.spot.title, change.spot.column, change.kind) for change in rest],
                         [("花好月圓", "難度", UndecidedKind.BOTH_CHANGED)])
        editions = {edition["edition_label"]: edition for edition in self.editions("花好月圓")}
        self.assertEqual((set(editions), editions["原版"]["id"], editions["簡易版"]["notes"]), ({"原版", "簡易版"}, "e1", "鉛筆弓法"))
        self.assertEqual({self.folder_name(edition["drive_folder_id"]) for edition in editions.values()}, {"原版", "簡易版"})
        self.assertEqual(self.settle(pick(rest[0], "用譜庫目錄的「2」")), [])
        self.assertEqual(self.piece("花好月圓")["difficulty_level"], "2")
        self.assertEqual([row["難度"] for row in self.rows_of("花好月圓")], ["2", "2"])

    def test_the_original_is_named_even_when_its_row_is_gone(self):
        self.remove("e1")
        self.add(曲名="花好月圓", 作曲家="黃貽鈞")
        twin = next(change for change in self.listed() if change.kind is UndecidedKind.INDISTINCT)
        rest = self.settle(pick(twin, "是同一首的另一個版本", 新的版本名稱="簡易版", 原本的版本名稱="原版"))
        self.assertEqual([change.kind for change in rest], [UndecidedKind.MISSING])
        self.assertEqual({edition["edition_label"] for edition in self.editions("花好月圓")}, {"原版", "簡易版"})
        self.assertEqual(self.settle(pick(rest[0], "放回")), [])
        self.assertEqual({row["版本"] for row in self.rows_of("花好月圓")}, {"原版", "簡易版"})

    def test_a_piece_whose_editions_have_names_asks_only_for_the_new_one(self):
        self.add(曲名="山村組曲")
        change = self.only()
        self.assertEqual([entry.label.text for entry in change.choices[1].fields], ["新的版本名稱"])
        self.assertEqual(self.settle(pick(change, "是同一首的另一個版本", 新的版本名稱="丙版")), [])
        self.assertEqual(len(self.editions("山村組曲")), 3)

    def test_the_row_is_not_wanted(self):
        before = self.page()
        self.assertEqual(self.settle(pick(self.twin(), "不要這一列")), [])
        self.assertEqual((self.page(), len(records(self.google, SHEET_PIECES))), (before, 2))

    def renamed(self) -> UndecidedChange:
        """山村組曲改成跟花好月圓分不出來"""
        self.type("e2", "曲名", "花好月圓")
        self.type("e2", "作曲家", "黃貽鈞")
        return self.only()

    def test_an_edited_row_is_compared_with_the_other_piece(self):
        change = self.renamed()
        self.assertEqual(change.reason.text, "改完跟另一首「花好月圓」分不出來。")
        self.assertEqual(change.comparison.rows[0], ("曲名", ("花好月圓", "花好月圓")))
        self.assertEqual([choice.text.text for choice in change.choices], ["改回原本的值", "改寫區別"])

    def test_an_edited_row_goes_back_to_what_it_was(self):
        before = self.page()
        self.assertEqual(self.settle(pick(self.renamed(), "改回原本的值")), [])
        self.assertEqual((self.page(), self.record(SHEET_PIECES, "p2")["title"]), (before, "山村組曲"))

    def test_an_edited_row_keeps_the_edit_with_another_distinction(self):
        self.assertEqual(self.settle(pick(self.renamed(), "改寫區別", 區別="簡易版")), [])
        piece = self.record(SHEET_PIECES, "p2")
        self.assertEqual((piece["title"], piece["composer_id"], piece["distinction"]), ("花好月圓", "c1", "簡易版"))
        self.assertEqual({row["區別"] for row in self.rows_of("花好月圓")}, {"", "簡易版"})

    def test_a_single_edit_says_what_it_goes_back_to(self):
        self.catalog.update_piece("p2", {"title": "花好月圓", "composer_id": "c1", "distinction": "簡易版"})
        self.type("e2", "區別", "")
        change = self.only()
        self.assertEqual(change.choices[0].text.text, "改回「簡易版」")
        self.assertEqual(self.settle(pick(change, "改回「簡易版」")), [])
        self.assertEqual({self.shown(row)["區別"] for row in ("e2", "e3")}, {"簡易版"})


class TestEditionName(DecisionTestCase):
    """曲目的版本缺名稱或同名"""

    def test_the_original_edition_has_no_name_yet(self):
        self.add(曲名="花好月圓", 作曲家="黃貽鈞", 版本="上海版")
        change = self.only()
        self.assertEqual((change.kind, change.reason.text), (UndecidedKind.UNNAMED_EDITION, "新增了「上海版」，原本的版本還沒有名稱。"))
        self.assertEqual(self.settle(pick(change, "替原本的版本取名", 原本的版本名稱="原版")), [])
        self.assertEqual([edition["edition_label"] for edition in self.editions("花好月圓")], ["原版", "上海版"])

    def test_a_new_edition_with_a_name_in_use(self):
        self.add(曲名="山村組曲", 版本="甲版")
        change = self.only()
        self.assertEqual(change.reason.text, "已經有「甲版」，新增的列也叫「甲版」。")
        # 填的仍然同名時再列出，寫的是現在的字
        again = self.settle(pick(change, "改新增的版本名稱", 版本名稱="乙版"))
        self.assertEqual([each.reason.text for each in again], ["已經有「乙版」，新增的列也叫「乙版」。"])
        self.assertEqual(self.settle(pick(again[0], "改新增的版本名稱", 版本名稱="丙版")), [])
        self.assertEqual([edition["edition_label"] for edition in self.editions("山村組曲")], ["甲版", "乙版", "丙版"])

    def test_an_edition_renamed_to_one_in_use_or_to_nothing(self):
        for typed, reason in (("甲版", "這首有另一個版本也叫「甲版」。"), ("", "版本名稱清空了。有兩個以上版本時，每個都要有名稱。")):
            for choice, fields, name in (("改回「乙版」", {}, "乙版"), ("改寫版本名稱", {"版本名稱": "丙版"}, "丙版")):
                with self.subTest(typed=typed, choice=choice):
                    self.setUp()
                    self.type("e3", "版本", typed)
                    change = self.only()
                    self.assertEqual((change.spot.record, change.reason.text), ("乙版", reason))
                    self.assertEqual(self.settle(pick(change, choice, **fields)), [])
                    self.assertEqual((self.record(SHEET_EDITIONS, "e3")["edition_label"], self.shown("e3")["版本"]), (name, name))


class TestFolderLink(DecisionTestCase):
    """資料夾連結讀不到，或是別的版本的"""

    def test_the_reason_tells_unreadable_from_in_use(self):
        self.paste_folder("e1", "nowhere")
        self.assertTrue(self.only().reason.text.startswith("讀不到貼上的資料夾"))
        self.paste_folder("e1", self.first_folder)
        self.assertEqual(self.only().reason.text, "貼的是「山村組曲　甲版」的資料夾。")

    def test_the_original_folder_is_used_again(self):
        self.paste_folder("e1", "nowhere")
        self.assertEqual(self.settle(pick(self.only(), "用原本的資料夾")), [])
        self.assertEqual(self.record(SHEET_EDITIONS, "e1")["drive_folder_id"], self.moon_folder)
        self.assertEqual((self.shown("e1")["樂譜"], self.google.sheets.link(SHEET_OVERVIEW, self.cell("e1", "樂譜"))),
                         ("開啟資料夾", FOLDER_URL.format(self.moon_folder)))

    def test_an_edition_that_had_no_folder_goes_back_to_none(self):
        self.google.sheets.append_by_another_computer(SHEET_PIECES, ["p3", "", "將軍令"])
        self.google.sheets.append_by_another_computer(SHEET_EDITIONS, ["e4", "p3"])
        self.open()
        self.paste_folder("e4", "nowhere")
        self.assertEqual(self.settle(pick(self.only(), "清空連結")), [])
        self.assertEqual((self.shown("e4")["樂譜"], self.record(SHEET_EDITIONS, "e4")["drive_folder_id"]), ("", ""))

    def test_another_link_replaces_it(self):
        folder = self.google.drive.add_folder("舊譜", self.root)
        self.paste_folder("e1", "nowhere")
        change = self.only()
        entry = change.choices[1].fields[0]
        self.assertEqual([entry.accepts(text) for text in ("", "舊譜", FOLDER_URL.format(folder))], [False, False, True])
        self.assertEqual(self.settle(pick(change, "換一個連結", 連結=FOLDER_URL.format(folder))), [])
        self.assertEqual(self.record(SHEET_EDITIONS, "e1")["drive_folder_id"], folder)

    def new_row(self) -> UndecidedChange:
        """新增的列貼了甲版的資料夾"""
        self.add(曲名="步步高")
        url = FOLDER_URL.format(self.first_folder)
        self.google.sheets.type_link(SHEET_OVERVIEW, self.google.sheets.cell_of(SHEET_OVERVIEW, "樂譜", len(self.google.sheets.rows(SHEET_OVERVIEW))), url, url)
        return self.only()

    def test_a_new_row_gets_a_folder_from_the_program(self):
        change = self.new_row()
        self.assertEqual([choice.text.text for choice in change.choices], ["由泠靈建立資料夾", "換一個連結", "不要這一列"])
        self.assertEqual(self.settle(pick(change, "由泠靈建立資料夾")), [])
        self.assertEqual(self.folder_name(self.editions("步步高")[0]["drive_folder_id"]), "步步高")

    def test_a_new_row_gets_another_link(self):
        folder = self.google.drive.add_folder("步步高舊譜", self.root)
        self.assertEqual(self.settle(pick(self.new_row(), "換一個連結", 連結=FOLDER_URL.format(folder))), [])
        self.assertEqual(self.editions("步步高")[0]["drive_folder_id"], folder)


class TestDifferentValues(DecisionTestCase):
    """同一格兩邊不同，或同一首的兩列不同"""

    def both(self) -> UndecidedChange:
        """難度在譜庫目錄改成 4、舊版泠靈改成 5"""
        self.google.sheets.set_cell(SHEET_PIECES, "J2", "5")
        self.type("e1", "難度", "4")
        return self.only()

    def test_both_sides_are_shown_with_what_it_was(self):
        change = self.both()
        self.assertEqual([head.text for head in change.comparison.heads], ["原本", "譜庫目錄", "泠靈"])
        self.assertEqual(change.comparison.rows, (("難度", ("3", "4", "5")),))
        self.assertEqual([choice.text.text for choice in change.choices], ["用譜庫目錄的「4」", "用泠靈的「5」"])

    def test_either_side_can_be_used(self):
        for choice, level in (("用譜庫目錄的「4」", "4"), ("用泠靈的「5」", "5")):
            with self.subTest(choice=choice):
                self.setUp()
                self.assertEqual(self.settle(pick(self.both(), choice)), [])
                self.assertEqual((self.record(SHEET_PIECES, "p1")["difficulty_level"], self.shown("e1")["難度"]), (level, level))

    def test_a_folder_changed_on_both_sides(self):
        mine, theirs = (self.google.drive.add_folder(name, self.root) for name in ("我的", "別人的"))
        self.catalog.update_edition("e1", {"notes": "一"})
        self.google.sheets.set_cell(SHEET_EDITIONS, "G2", theirs)
        self.paste_folder("e1", mine)
        self.assertEqual(self.settle(pick(self.only(), self.only().choices[0].text.text)), [])
        self.assertEqual(self.record(SHEET_EDITIONS, "e1")["drive_folder_id"], mine)
        self.assertEqual(self.shown("e1")["樂譜"], "開啟資料夾")

    def test_the_same_value_written_in_two_ways_is_not_asked(self):
        self.google.sheets.set_cell(SHEET_DURATIONS, "D2", "300")
        self.type("e1", "時長", "5")
        self.assertEqual(self.listed(), [])
        self.assertEqual(self.shown("e1")["時長"], "5:00")

    def test_two_rows_of_a_piece(self):
        self.type("e2", "備註", "迎新用")
        self.type("e3", "備註", "速度偏快")
        change = self.only()
        self.assertEqual((change.spot.title, change.spot.record, change.spot.column), ("山村組曲", "", "備註"))
        self.assertEqual([head.text for head in change.comparison.heads], ["原本", "甲版", "乙版"])
        self.assertEqual([choice.text.text for choice in change.choices], ["用「甲版」那一列的", "用「乙版」那一列的"])
        self.assertEqual(self.settle(pick(change, "用「乙版」那一列的")), [])
        self.assertEqual((self.record(SHEET_PIECES, "p2")["notes"], self.shown("e2")["備註"]), ("速度偏快", "速度偏快"))

    def test_two_new_rows_of_a_piece_are_one_question_that_can_be_answered_at_once(self):
        self.add(曲名="步步高", 版本="甲版", 難度="3")
        self.add(曲名="步步高", 版本="乙版", 難度="4")
        change = self.only()
        self.assertEqual(change.kind, UndecidedKind.ROWS_DIFFER)
        self.assertEqual(self.settle(pick(change, "用「乙版」那一列的")), [])
        self.assertEqual((self.piece("步步高")["difficulty_level"], [row["難度"] for row in self.rows_of("步步高")]), ("4", ["4", "4"]))


class TestApplying(DecisionTestCase):
    """先不處理、寫入前又變了、失敗後再送一次"""

    def test_the_rest_is_taken_in_and_what_was_not_chosen_is_listed_again(self):
        self.remove("e1")
        self.type("e2", "備註", "一")
        self.type("e3", "備註", "二")
        self.type("e3", "難度", "5")
        gone = next(change for change in self.listed() if change.kind is UndecidedKind.MISSING)
        self.assertEqual(self.record(SHEET_PIECES, "p2")["difficulty_level"], "5")
        self.type("e3", "曲種", "合奏")
        rest = self.settle(pick(gone, "放回"))
        self.assertEqual([change.kind for change in rest], [UndecidedKind.ROWS_DIFFER])
        self.assertEqual(self.record(SHEET_PIECES, "p2")["genre"], "合奏")

    def test_an_ordinary_write_tells_nothing_about_them_and_leaves_them(self):
        self.remove("e1")
        self.listed()
        self.reports.clear()
        self.catalog.update_piece("p2", {"notes": "一"})
        self.assertEqual((self.reports, self.column("編號")), ([], ["e2", "e3"]))
        self.only()

    def test_a_save_goes_through_with_a_clash_against_a_piece_added_by_hand(self):
        self.google.sheets.append_by_another_computer(SHEET_PIECES, ["", "", "步步高"])
        self.type("e2", "曲名", "步步高")
        self.catalog.update_piece("p1", {"notes": "一"})
        self.assertEqual(self.record(SHEET_PIECES, "p1")["notes"], "一")
        self.assertEqual(self.only().kind, UndecidedKind.INDISTINCT)

    def assert_not_applied(self, decision: Picked) -> None:
        """寫入前又變了：沒有照做，重新列出，說有一處"""
        report = self.catalog.settle([decision])
        self.assertEqual((len(report.undecided), report.relisted), (1, 1))
        self.assertNotEqual(report.undecided[0].situation, decision.change.situation)

    def test_a_page_changed_meanwhile(self):
        self.add(曲名="花好月圓", 作曲家="黃貽鈞")
        decision = pick(self.only(), "不要這一列")
        self.google.sheets.set_cell(SHEET_OVERVIEW, self.google.sheets.cell_of(SHEET_OVERVIEW, "備註", 5), "還要補字")
        self.assert_not_applied(decision)
        self.assertEqual(len(self.page()), 4)

    def test_a_catalog_changed_meanwhile(self):
        self.remove("e2")
        decision = pick(self.only(), "從譜庫移除")
        add_row(self.google, SHEET_PARTS, id="t1", edition_id="e2", instrument_name="琵琶")
        self.assert_not_applied(decision)
        self.assertEqual(self.record(SHEET_EDITIONS, "e2")["edition_label"], "甲版")

    def test_a_row_that_only_moved_is_still_the_same(self):
        self.add(曲名="花好月圓", 作曲家="黃貽鈞")
        decision = pick(self.only(), "不要這一列")
        self.google.sheets.sort_rows(SHEET_OVERVIEW, 0, reverse=True)
        self.assertEqual(self.settle(decision), [])
        self.assertEqual(sorted(self.column("編號")), ["e1", "e2", "e3"])

    def test_one_that_is_already_solved_does_nothing(self):
        self.remove("e1")
        decision = pick(self.only(), "從譜庫移除")
        CatalogService(self.google.sheets, self.google.drive).settle([Picked(decision.change, 0)])
        report = self.catalog.settle([decision])
        self.assertEqual((report.undecided, report.relisted, len(records(self.google, SHEET_PIECES))), ((), 0, 2))

    def test_the_choices_do_not_depend_on_the_language_of_the_window(self):
        self.remove("e1")
        change = self.only()
        set_locale("en")
        self.assertEqual(change.choices[0].text.text, "Put it back")
        self.assertEqual(self.settle(Picked(change, 0)), [])

    def test_rows_without_a_name_are_still_the_same_ones_in_another_language(self):
        for row in ("3", "4"):
            self.google.sheets.set_cell(SHEET_EDITIONS, f"D{row}", "")
        self.open()
        self.type("e2", "難度", "4")
        self.type("e3", "難度", "5")
        change = self.only()
        self.assertEqual(change.choices[1].text.text, "用「未命名版本」那一列的")
        set_locale("en")
        self.assertEqual(self.settle(Picked(change, 1)), [])
        self.assertEqual(self.record(SHEET_PIECES, "p2")["difficulty_level"], "5")

    def test_a_failure_or_a_lost_response_at_any_step_ends_the_same_when_sent_again(self):
        reached = 0
        for applied in (False, True):
            for step in range(1, 40):
                with self.subTest(applied=applied, step=step):
                    self.setUp()
                    self.remove("e2")
                    self.add(曲名="花好月圓", 作曲家="黃貽鈞")
                    gone, twin = sorted(self.listed(), key=lambda change: change.kind is not UndecidedKind.MISSING)
                    decisions = [
                        pick(gone, "從譜庫移除"), pick(twin, "是同一首的另一個版本", 新的版本名稱="簡易版", 原本的版本名稱="原版"),
                    ]
                    start = self.google.requests
                    self.google.fail_at(start + step, CatalogErrorKind.OFFLINE, applied=applied)
                    try:
                        self.catalog.settle(decisions)
                    except CatalogError:
                        pass
                    if self.google.requests - start < step:
                        break
                    reached += 1
                    self.assertEqual(self.catalog.settle(decisions).undecided, ())
                    self.assertEqual(self.listed(), [])
                    self.assertEqual([record["title"] for record in records(self.google, SHEET_PIECES)], ["花好月圓", "山村組曲"])
                    self.assertEqual([edition["edition_label"] for edition in self.editions("花好月圓")], ["原版", "簡易版"])
                    self.assertEqual([edition["edition_label"] for edition in self.editions("山村組曲")], ["乙版"])
                    self.assertEqual({row["樂譜"] for row in self.page()}, {"開啟資料夾"})
                    self.assertEqual(len(self.google.drive.files_named("簡易版")), 1)
        self.assertGreater(reached, 10)

    def test_the_requests_do_not_grow_with_the_number_of_choices(self):
        counts = []
        for size in (1, 60):
            self.setUp()
            for n in range(size):
                add_row(self.google, SHEET_PIECES, id=f"x{n}", title=f"曲{n}")
                add_row(self.google, SHEET_EDITIONS, id=f"y{n}", piece_id=f"x{n}")
            self.open()
            self.remove(*(f"y{n}" for n in range(size)))
            decisions = [Picked(change, n % 2) for n, change in enumerate(self.listed())]
            before = self.google.requests
            self.catalog.settle(decisions)
            counts.append(self.google.requests - before)
        self.assertEqual(counts, [3, 3])


if __name__ == "__main__":
    unittest.main()
