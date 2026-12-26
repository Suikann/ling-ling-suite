# -*- coding: utf-8 -*-
"""
收進（人在「演出」上改的格子、新增與刪掉的列）的測試：對假 Google 驗證收得進的欄、日期與狀態的寫法、曲名與版本怎麼對，
對不上的由人選，曲目總覽的「上次演出」跟著更新，以及每一步失敗或回應沒收到後重新打開，不多出演出也不掉改動
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.catalog_constants import SHEET_EDITIONS, SHEET_HEADERS, SHEET_PERFORMANCES, SHEET_PERFORMANCES_PAGE, SHEET_PIECES
from core.catalog_decisions import UndecidedKind
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_take_in_report import AddedKind
from test_catalog_decisions import DecisionTestCase, pick
from test_catalog_link import records
from test_catalog_other_pages import PERFORMANCES_COLUMNS
from test_catalog_service import add_row


class PerformancesTestCase(DecisionTestCase):
    """花好月圓演過一場（s1），山村組曲的甲版排了一場（s2），打開過一次"""

    def setUp(self):
        super().setUp()
        add_row(self.google, SHEET_PERFORMANCES, id="s1", piece_id="p1", edition_id="e1", performance_date="2026-05-20",
                venue="中山堂", conductor="周指揮", ensemble="國樂社", status="performed", program_order="1", notes="安可")
        add_row(self.google, SHEET_PERFORMANCES, id="s2", piece_id="p2", edition_id="e2", performance_date="2026-12-11",
                status="planned")
        self.open()
        self.reports.clear()

    def performances(self) -> list:
        """「演出」的每一列（欄名對值），依頁上的順序"""
        rows = self.google.sheets.rows(SHEET_PERFORMANCES_PAGE)
        self.assertEqual(rows[0], PERFORMANCES_COLUMNS)
        return [
            dict(zip(PERFORMANCES_COLUMNS, row + [""] * (len(PERFORMANCES_COLUMNS) - len(row)))) for row in rows[1:]
        ]

    def performance(self, row_id: str) -> dict:
        """「演出」上編號是 row_id 的那一列"""
        return next(row for row in self.performances() if row["編號"] == row_id)

    def performance_cell(self, row_id: str, column: str) -> str:
        """「演出」上編號是 row_id 的那一列的一欄的位置"""
        number = next(n for n, row in enumerate(self.performances(), start=2) if row["編號"] == row_id)
        return f"{chr(ord('A') + PERFORMANCES_COLUMNS.index(column))}{number}"

    def write(self, row_id: str, **cells: str) -> None:
        """人在「演出」上編號是 row_id 的那一列打字（欄名對值）"""
        for column, value in cells.items():
            self.google.sheets.set_cell(SHEET_PERFORMANCES_PAGE, self.performance_cell(row_id, column), value)

    def perform(self, **cells: str) -> None:
        """人在「演出」的表格下面打一列（欄名對值），編號空白"""
        self.google.sheets.type_row(SHEET_PERFORMANCES_PAGE, [cells.get(column, "") for column in PERFORMANCES_COLUMNS])

    def stored(self) -> list:
        """演出紀錄工作表的每一筆"""
        return records(self.google, SHEET_PERFORMANCES)

    def new(self) -> dict:
        """收進的那一筆新的演出（只有一筆）"""
        found = [record for record in self.stored() if record["id"] not in ("s1", "s2")]
        self.assertEqual(len(found), 1)
        return found[0]

    def is_red(self, row_id: str, column: str) -> bool:
        """「演出」上的一格是不是標了紅底"""
        return self.google.sheets.is_marked(SHEET_PERFORMANCES_PAGE, self.performance_cell(row_id, column))


class TestEditedCells(PerformancesTestCase):
    """改過的格子"""

    def test_every_plain_column_is_taken_in_and_reported(self):
        self.write("s1", 日期="2026/6/6", 場地=" 藝文中心 ", 指揮="", 演出團體="聯合樂團", 狀態="已取消", 節目序="2", 備註="改期")
        self.open()
        record = self.record(SHEET_PERFORMANCES, "s1")
        self.assertEqual(
            {name: record[name] for name in ("piece_id", "edition_id", "performance_date", "venue", "conductor", "ensemble",
                                             "status", "program_order", "notes")},
            {"piece_id": "p1", "edition_id": "e1", "performance_date": "2026-06-06", "venue": "藝文中心", "conductor": "",
             "ensemble": "聯合樂團", "status": "cancelled", "program_order": "2", "notes": "改期"},
        )
        self.assertEqual((self.performance("s1")["日期"], self.performance("s1")["場地"]), ("2026-06-06", "藝文中心"))
        self.assertEqual(self.taken()[:3], [
            ("花好月圓", "日期", "2026-05-20", "2026-06-06"), ("花好月圓", "場地", "中山堂", "藝文中心"),
            ("花好月圓", "指揮", "周指揮", ""),
        ])
        self.assertEqual({cell.spot.record for cell in self.reports[0].taken}, {"2026-06-06"})
        writes = len(self.google.sheets.writes)
        self.open()
        self.assertEqual(len(self.google.sheets.writes), writes)

    def test_last_performed_on_the_overview_follows(self):
        self.assertEqual((self.shown("e1")["上次演出"], self.shown("e2")["上次演出"]), ("2026-05-20", ""))
        self.write("s1", 日期="2026-06-06")
        self.write("s2", 狀態="已演出")
        self.open()
        self.assertEqual([self.shown(row)["上次演出"] for row in ("e1", "e2", "e3")], ["2026-06-06", "2026-12-11", "2026-12-11"])


class TestWrittenForms(PerformancesTestCase):
    """日期與狀態：常見的寫法存成同一種，看不懂的不猜、標紅底"""

    def test_common_ways_to_write_a_date_are_stored_in_one(self):
        cases = {
            "2026/12/24": "2026-12-24", "2026.12.24": "2026-12-24", "2026-1-5": "2026-01-05", "20261224": "2026-12-24",
            "2026年12月24日": "2026-12-24", "２０２６／１２／２４": "2026-12-24", " 2026 / 1 / 5 ": "2026-01-05",
            "115/12/24": "2026-12-24", "115年12月24日": "2026-12-24", "民國115年12月24日": "2026-12-24",
            "民國 99 年 1 月 5 日": "2010-01-05",
        }
        for typed, stored in cases.items():
            with self.subTest(typed=typed):
                self.write("s2", 日期=typed)
                self.open()
                self.assertEqual(self.record(SHEET_PERFORMANCES, "s2")["performance_date"], stored)
                self.assertEqual(self.performance("s2")["日期"], stored)
                self.write("s2", 日期="")
                self.open()
                self.assertEqual(self.record(SHEET_PERFORMANCES, "s2")["performance_date"], "")

    def test_a_date_that_is_ambiguous_or_not_a_date_stays_and_turns_red(self):
        for typed in ("12/11", "12/11/2026", "26/12/11", "99/12/11", "2026-02-30", "2026-12", "2026/12-11", "明年春天",
                      "2026-12-11~12", "2026-12-11 或 12-12", "0115/12/11"):
            with self.subTest(typed=typed):
                self.setUp()
                self.write("s1", 日期=typed, 場地="藝文中心")
                self.open()
                record = self.record(SHEET_PERFORMANCES, "s1")
                self.assertEqual((record["performance_date"], record["venue"]), ("2026-05-20", "藝文中心"))
                self.assertEqual((self.performance("s1")["日期"], self.is_red("s1", "日期")), (typed, True))
                self.assertEqual([(cell.spot.title, cell.spot.column, cell.typed, cell.kept, cell.hint)
                                  for cell in self.reports[0].unread],
                                 [("花好月圓", "日期", typed, "2026-05-20", "年-月-日，例如 2026-12-11")])
        # 泠靈寫別的欄時不蓋掉，改好之後恢復
        self.catalog.update_record(SHEET_PERFORMANCES, "s1", {"notes": "一"})
        self.assertEqual((self.performance("s1")["日期"], self.performance("s1")["備註"]), (typed, "一"))
        self.write("s1", 日期="2026-06-06")
        self.open()
        self.assertEqual((self.record(SHEET_PERFORMANCES, "s1")["performance_date"], self.is_red("s1", "日期")), ("2026-06-06", False))

    def test_a_status_can_be_written_in_chinese_or_english(self):
        cases = {
            "排練中": "rehearsing", "已演出": "performed", " performed ": "performed", "Rehearsing": "rehearsing",
            "Cancelled": "cancelled", "canceled": "cancelled", "已取消": "cancelled", "Planned": "planned", "": "planned",
        }
        labels = {"planned": "已規劃", "rehearsing": "排練中", "performed": "已演出", "cancelled": "已取消"}
        for typed, stored in cases.items():
            with self.subTest(typed=typed):
                self.setUp()
                self.write("s1", 狀態=typed)
                self.open()
                self.assertEqual(self.record(SHEET_PERFORMANCES, "s1")["status"], stored)
                self.assertEqual(self.performance("s1")["狀態"], labels[stored])

    def test_an_unknown_status_stays_and_turns_red(self):
        self.write("s1", 狀態="演")
        self.open()
        self.assertEqual((self.record(SHEET_PERFORMANCES, "s1")["status"], self.performance("s1")["狀態"]), ("performed", "演"))
        self.assertTrue(self.is_red("s1", "狀態"))
        self.assertEqual([(cell.typed, cell.kept, cell.hint) for cell in self.reports[0].unread],
                         [("演", "已演出", "已規劃、排練中、已演出、已取消")])

    def test_a_formula_or_an_emptied_title_is_not_taken_in(self):
        self.google.sheets.type_formula(SHEET_PERFORMANCES_PAGE, self.performance_cell("s1", "場地"), "藝文中心")
        self.write("s2", 曲名="")
        self.open()
        self.assertEqual((self.record(SHEET_PERFORMANCES, "s1")["venue"], self.record(SHEET_PERFORMANCES, "s2")["piece_id"]),
                         ("中山堂", "p2"))
        self.assertEqual((self.is_red("s1", "場地"), self.is_red("s2", "曲名")), (True, True))

    def test_a_value_the_program_stored_that_cannot_be_read_is_still_compared(self):
        # 在泠靈裡填的日期不檢查
        self.google.sheets.set_cell(SHEET_PERFORMANCES, "D2", "六月初")
        self.google.sheets.set_cell(SHEET_PERFORMANCES, "H2", "改期")
        self.write("s1", 日期="2026/6/6", 狀態="已取消")
        dates, status = self.listed()
        self.assertEqual([choice.text.text for choice in dates.choices], ["用譜庫目錄的「2026/6/6」", "用泠靈的「六月初」"])
        self.assertEqual((dates.spot.title, dates.spot.record, dates.kind), ("花好月圓", "六月初", UndecidedKind.BOTH_CHANGED))
        self.assertEqual(self.settle(pick(dates, "用譜庫目錄的「2026/6/6」"), pick(status, "用泠靈的「改期」")), [])
        record = self.record(SHEET_PERFORMANCES, "s1")
        self.assertEqual((record["performance_date"], record["status"], self.performance("s1")["狀態"]),
                         ("2026-06-06", "改期", "改期"))


class TestTitle(PerformancesTestCase):
    """曲名與版本對到哪一首、哪個版本"""

    def twins(self) -> None:
        """另一首花好月圓，彭修文編曲；選單上分得出來"""
        add_row(self.google, SHEET_PIECES, id="p3", title="花好月圓", arranger="彭修文")
        self.open()
        self.reports.clear()
        self.assertEqual(self.performance("s1")["曲名"], "花好月圓（黃貽鈞）")

    def piece_of(self, row_id: str) -> tuple:
        """一場演出的曲目與版本"""
        record = self.record(SHEET_PERFORMANCES, row_id)
        return record["piece_id"], record["edition_id"]

    def test_the_menu_text_tells_two_pieces_with_the_same_title_apart(self):
        self.twins()
        self.perform(日期="2026-12-24", 曲名="花好月圓（彭修文 編曲）")
        self.write("s2", 曲名=" 花好月圓（黃貽鈞） ", 版本="")
        self.open()
        self.assertEqual((self.new()["piece_id"], self.piece_of("s2")), ("p3", ("p1", "")))
        self.assertIn(("山村組曲", "曲名", "山村組曲", "花好月圓（黃貽鈞）"), self.taken())

    def test_the_menu_is_read_as_the_person_saw_it(self):
        # 選單上還是「花好月圓」，同時在曲目總覽把它改了名稱
        self.type("e1", "曲名", "花好月圓夜")
        self.perform(日期="2026-12-24", 曲名="花好月圓")
        self.open()
        self.assertEqual((self.new()["piece_id"], self.performances()[-1]["曲名"]), ("p1", "花好月圓夜"))

    def test_the_old_title_of_one_piece_and_the_new_title_of_another_is_asked(self):
        # 選單上的「花好月圓」改了名稱，同時加了一首叫這個曲名的：看不出說的是哪一首
        self.type("e1", "曲名", "花好月圓夜")
        self.add(曲名="花好月圓", 編曲="彭修文")
        self.perform(日期="2026-12-24", 曲名="花好月圓")
        before = len(self.stored())
        change = self.only()
        self.assertEqual((change.reason.text, change.choices[0].fields[0].options, len(self.stored())),
                         ("有 2 首可能是「花好月圓」。", ("花好月圓夜", "花好月圓（彭修文 編曲）"), before))
        self.assertEqual(self.settle(pick(change, "是這一首", 曲目="花好月圓夜")), [])
        self.assertEqual(self.new()["piece_id"], "p1")

    def test_the_bare_title_is_enough_when_only_one_piece_has_it(self):
        add_row(self.google, SHEET_PIECES, id="p3", title="將軍令")
        self.perform(曲名="將軍令")
        self.open()
        self.assertEqual(self.new()["piece_id"], "p3")

    def test_a_title_in_the_catalog_of_nobody_can_be_picked_from_the_menu(self):
        self.perform(日期="2026-12-24", 曲名="花好月園", 場地="藝文中心")
        before = self.everything()
        for _ in range(2):
            change = self.only()
        self.assertEqual(self.everything(), before)
        self.assertEqual((change.kind, change.spot.title, change.spot.record, change.spot.column, change.reason.text),
                         (UndecidedKind.UNKNOWN_PIECE, "花好月園", "2026-12-24", "曲名", "譜庫裡沒有「花好月園」。"))
        self.assertEqual([choice.text.text for choice in change.choices], ["是這一首", "不要這一列"])
        self.assertEqual(change.choices[0].fields[0].options, ("花好月圓", "山村組曲"))
        self.assertEqual(self.settle(pick(change, "是這一首", 曲目="花好月圓")), [])
        self.assertEqual((self.new()["piece_id"], self.new()["venue"], self.performances()[-1]["曲名"]),
                         ("p1", "藝文中心", "花好月圓"))

    def test_a_row_that_is_not_wanted_is_removed(self):
        self.perform(曲名="花好月園")
        self.assertEqual(self.settle(pick(self.only(), "不要這一列")), [])
        self.assertEqual((len(self.stored()), [row["編號"] for row in self.performances()]), (2, ["s1", "s2"]))

    def test_a_title_two_pieces_have_lists_only_those(self):
        self.twins()
        self.perform(日期="2026-12-24", 曲名="花好月圓")
        change = self.only()
        self.assertEqual((change.kind, change.reason.text), (UndecidedKind.UNKNOWN_PIECE, "譜庫裡有 2 首「花好月圓」。"))
        self.assertEqual(change.choices[0].fields[0].options, ("花好月圓（黃貽鈞）", "花好月圓（彭修文 編曲）"))
        self.assertEqual(self.settle(pick(change, "是這一首", 曲目="花好月圓（彭修文 編曲）")), [])
        self.assertEqual(self.new()["piece_id"], "p3")

    def test_a_bare_title_two_pieces_have_is_asked_even_when_one_of_them_is_listed_that_way(self):
        # 山村組曲沒有作曲家與編曲，選單上只寫曲名；同名的另一首帶編曲者
        add_row(self.google, SHEET_PIECES, id="p3", title="山村組曲", arranger="彭修文")
        self.open()
        for piece, option in (("p2", "山村組曲（沒寫作曲家）"), ("p3", "山村組曲（彭修文 編曲）")):
            with self.subTest(piece=piece):
                self.perform(日期="2026-12-24", 曲名="山村組曲", 版本="甲版" if piece == "p2" else "", 場地=piece)
                change = self.only()
                self.assertEqual((change.kind, change.reason.text), (UndecidedKind.UNKNOWN_PIECE, "譜庫裡有 2 首「山村組曲」。"))
                self.assertEqual(change.choices[0].fields[0].options, ("山村組曲（沒寫作曲家）", "山村組曲（彭修文 編曲）"))
                self.assertEqual(self.settle(pick(change, "是這一首", 曲目=option)), [])
                self.assertEqual(next(r for r in self.stored() if r["venue"] == piece)["piece_id"], piece)
        self.assertEqual([row["曲名"] for row in self.performances()][-2:], ["山村組曲", "山村組曲（彭修文 編曲）"])

    def test_a_title_that_becomes_shared_in_the_same_opening_is_asked(self):
        self.add(曲名="花好月圓", 作曲家="任光")
        self.perform(日期="2026-12-24", 曲名="花好月圓")
        change = self.only()
        self.assertEqual((change.kind, change.choices[0].fields[0].options),
                         (UndecidedKind.UNKNOWN_PIECE, ("花好月圓（黃貽鈞）", "花好月圓（任光）")))
        self.assertEqual(len(self.stored()), 2)

    def test_a_performance_moved_away_while_its_title_becomes_shared_is_not_a_clash(self):
        self.add(曲名="花好月圓", 作曲家="任光")
        self.write("s1", 曲名="山村組曲", 版本="乙版")
        self.assertEqual(self.listed(), [])
        self.assertEqual(self.piece_of("s1"), ("p2", "e3"))

    def test_a_title_changed_to_something_unknown_can_go_back_and_the_rest_is_taken_in(self):
        for choice, fields, piece in (("改回「花好月圓」", {}, "p1"), ("是這一首", {"曲目": "山村組曲"}, "p2")):
            with self.subTest(choice=choice):
                self.setUp()
                self.write("s1", 曲名="山村組取", 版本="", 場地="藝文中心")
                change = self.only()
                self.assertEqual([each.text.text for each in change.choices], ["是這一首", "改回「花好月圓」"])
                self.assertEqual(self.record(SHEET_PERFORMANCES, "s1")["venue"], "藝文中心")
                self.assertEqual(self.settle(pick(change, choice, **fields)), [])
                self.assertEqual(self.piece_of("s1")[0], piece)

    def test_two_pieces_nothing_tells_apart_are_not_offered(self):
        for number in ("3", "4"):
            add_row(self.google, SHEET_PIECES, id=f"p{number}", title="將軍令")
        self.open()
        self.perform(曲名="將軍令")
        self.assertEqual([choice.text.text for choice in self.only().choices], ["不要這一列"])

    def test_the_edition_is_found_by_its_name_and_may_be_blank(self):
        self.perform(日期="2026-12-24", 曲名="山村組曲", 版本=" 乙版 ")
        self.write("s2", 版本="")
        self.open()
        self.assertEqual((self.new()["edition_id"], self.piece_of("s2")), ("e3", ("p2", "")))
        self.assertEqual((self.performances()[-1]["版本"], self.performance("s2")["版本"]), ("乙版", ""))

    def test_an_edition_the_piece_does_not_have_is_asked_about_and_nothing_is_guessed(self):
        self.perform(日期="2026-12-24", 曲名="山村組曲", 版本="丙版")
        change = self.only()
        self.assertEqual(len(self.stored()), 2)
        self.assertEqual((change.kind, change.spot.column, change.reason.text),
                         (UndecidedKind.UNKNOWN_EDITION, "版本", "「山村組曲」沒有叫「丙版」的版本。"))
        self.assertEqual([choice.text.text for choice in change.choices], ["是這個版本", "版本留空", "不要這一列"])
        self.assertEqual(change.choices[0].fields[0].options, ("甲版", "乙版"))
        self.assertEqual(self.settle(pick(change, "是這個版本", 版本="乙版")), [])
        self.assertEqual(self.new()["edition_id"], "e3")

    def test_the_edition_can_be_left_blank_or_the_edit_undone(self):
        for choice, piece, edition, label in (("版本留空", "p1", "", ""), ("改回原本的值", "p2", "e2", "甲版")):
            with self.subTest(choice=choice):
                self.setUp()
                self.write("s2", 曲名="花好月圓")
                change = self.only()
                self.assertEqual([each.text.text for each in change.choices], ["版本留空", "改回原本的值"])
                self.assertEqual(self.piece_of("s2"), ("p2", "e2"))
                self.assertEqual(self.settle(pick(change, choice)), [])
                self.assertEqual((self.piece_of("s2"), self.performance("s2")["版本"]), ((piece, edition), label))

    def test_two_editions_with_the_same_name_are_not_offered(self):
        self.google.sheets.append_by_another_computer(SHEET_EDITIONS, ["e4", "p2", "", "乙版"])
        self.open()
        self.perform(曲名="山村組曲", 版本="乙版")
        change = self.only()
        self.assertEqual((change.reason.text, change.choices[0].fields[0].options), ("「山村組曲」有幾個版本都叫「乙版」。", ("甲版",)))

    def test_an_edition_renamed_on_the_overview_is_still_known_by_the_name_the_person_saw(self):
        self.type("e2", "版本", "原版")
        self.perform(日期="2026-12-24", 曲名="山村組曲", 版本="甲版")
        self.write("s2", 版本="乙版")
        self.assertEqual(self.listed(), [])
        self.assertEqual((self.new()["edition_id"], self.piece_of("s2")), ("e2", ("p2", "e3")))
        self.assertEqual(self.performances()[-1]["版本"], "原版")

    def test_a_piece_renamed_on_the_overview_does_not_argue_with_the_title_typed_here(self):
        self.type("e2", "曲名", "山村")
        self.write("s2", 曲名="花好月圓", 版本="")
        self.assertEqual(self.listed(), [])
        self.assertEqual(self.piece_of("s2"), ("p1", ""))

    def test_a_piece_changed_on_both_sides_is_asked_every_time(self):
        for choice, piece in (("用譜庫目錄的「將軍令」", "p3"), ("用泠靈的「花好月圓」", "p1")):
            with self.subTest(choice=choice):
                self.setUp()
                add_row(self.google, SHEET_PIECES, id="p3", title="將軍令")
                self.open()
                self.google.sheets.set_cell(SHEET_PERFORMANCES, "B3", "p1")
                self.google.sheets.set_cell(SHEET_PERFORMANCES, "C3", "")
                self.write("s2", 曲名="將軍令", 版本="")
                self.only()
                change = self.only()
                self.assertEqual(change.kind, UndecidedKind.BOTH_CHANGED)
                self.assertEqual(self.settle(pick(change, choice)), [])
                self.assertEqual(self.piece_of("s2"), (piece, ""))


class TestAddedRows(PerformancesTestCase):
    """新增的列：只有曲名必填"""

    def test_a_row_with_only_a_title_is_a_planned_performance(self):
        self.perform(曲名="山村組曲")
        self.open()
        record = self.new()
        self.assertEqual((record["piece_id"], record["edition_id"], record["performance_date"], record["status"]),
                         ("p2", "", "", "planned"))
        row = self.performance(record["id"])
        self.assertEqual((row["曲名"], row["狀態"]), ("山村組曲", "已規劃"))
        writes = len(self.google.sheets.writes)
        self.open()
        self.assertEqual((len(self.google.sheets.writes), len(self.stored())), (writes, 3))

    def test_a_performed_one_shows_in_the_window_and_on_the_overview(self):
        self.perform(**{"日期": "2026/12/24", "曲名": "花好月圓", "場地": "藝文中心", "指揮": "周指揮", "演出團體": "國樂社",
                        "狀態": "performed", "節目序": "3", "備註": "安可"})
        self.open()
        record = self.new()
        self.assertEqual(
            [record[name] for name in ("performance_date", "venue", "conductor", "ensemble", "status", "program_order", "notes")],
            ["2026-12-24", "藝文中心", "周指揮", "國樂社", "performed", "3", "安可"],
        )
        self.assertEqual([p.performance_date for p in self.catalog.piece_detail("p1").performances], ["2026-05-20", "2026-12-24"])
        self.assertEqual(self.catalog.overview(self.root).listings[0].last_performed, "2026-12-24")
        self.assertEqual(self.shown("e1")["上次演出"], "2026-12-24")
        added, = self.reports[0].added
        self.assertEqual((added.kind, added.spot.title, added.spot.record, added.spot.piece_id, added.spot.row_id),
                         (AddedKind.PERFORMANCE, "花好月圓", "2026-12-24", "p1", record["id"]))
        self.assertEqual(added.fields, (
            ("日期", "2026-12-24"), ("場地", "藝文中心"), ("指揮", "周指揮"), ("演出團體", "國樂社"), ("狀態", "已演出"), ("節目序", "3"),
            ("備註", "安可"),
        ))
        self.assertEqual((added.notes, self.reports[0].taken), ((), ()))

    def test_a_copied_row_is_another_performance_and_the_original_does_not_change(self):
        before = self.record(SHEET_PERFORMANCES, "s1")
        self.google.sheets.copy_row(SHEET_PERFORMANCES_PAGE, int(self.performance_cell("s1", "日期")[1:]))
        self.google.sheets.set_cell(SHEET_PERFORMANCES_PAGE, f"A{len(self.performances()) + 1}", "2027-05-20")
        self.google.sheets.sort_rows(SHEET_PERFORMANCES_PAGE, 0, reverse=True)
        self.open()
        self.assertEqual(self.record(SHEET_PERFORMANCES, "s1"), before)
        self.assertEqual((self.new()["performance_date"], self.new()["venue"]), ("2027-05-20", "中山堂"))
        self.assertEqual(sorted(row["日期"] for row in self.performances()), ["2026-05-20", "2026-12-11", "2027-05-20"])

    def test_an_unreadable_date_or_status_is_marked_and_the_rest_is_registered(self):
        self.perform(日期="春天", 曲名="花好月圓", 狀態="待定", 場地="藝文中心")
        self.open()
        record = self.new()
        self.assertEqual((record["performance_date"], record["venue"], record["status"]), ("", "藝文中心", "planned"))
        row = self.performance(record["id"])
        self.assertEqual((row["日期"], row["狀態"]), ("春天", "待定"))
        self.assertEqual((self.is_red(record["id"], "日期"), self.is_red(record["id"], "狀態")), (True, True))
        self.assertEqual([(cell.spot.title, cell.typed) for cell in self.reports[0].unread], [("花好月圓", "春天"), ("花好月圓", "待定")])
        self.write(record["id"], 日期="2027/3/14", 狀態="已演出")
        self.open()
        self.assertEqual((self.new()["performance_date"], self.new()["status"]), ("2027-03-14", "performed"))
        self.assertFalse(self.is_red(record["id"], "日期"))

    def test_a_row_without_a_title_stays_and_is_listed(self):
        self.perform(日期="2026-12-24")
        self.open()
        self.assertEqual((len(self.stored()), self.performances()[-1]["日期"]), (2, "2026-12-24"))
        self.assertEqual([(cell.spot.title, cell.spot.record, cell.spot.column, cell.hint) for cell in self.reports[0].unread],
                         [("第 4 列", "2026-12-24", "曲名", "必填")])

    def test_a_new_piece_and_its_performance_are_taken_in_together(self):
        self.add(曲名="步步高", 作曲家="呂文成", 版本="甲版")
        self.perform(日期="2026-12-24", 曲名="步步高", 版本="甲版", 狀態="已演出")
        self.assertEqual(self.listed(), [])
        piece, edition = self.piece("步步高"), self.editions("步步高")[0]
        self.assertEqual((self.new()["piece_id"], self.new()["edition_id"]), (piece["id"], edition["id"]))
        self.assertEqual(self.rows_of("步步高")[0]["上次演出"], "2026-12-24")
        self.assertEqual([added.kind for report in self.reports for added in report.added], [AddedKind.PIECE, AddedKind.PERFORMANCE])

    def test_a_performance_waits_for_the_piece_that_is_still_undecided(self):
        self.add(曲名="花好月圓", 作曲家="黃貽鈞")
        self.perform(日期="2026-12-24", 曲名="花好月圓（黃貽鈞，簡易版）")
        changes = {change.kind: change for change in self.listed()}
        self.assertEqual(set(changes), {UndecidedKind.INDISTINCT, UndecidedKind.UNKNOWN_PIECE})
        self.assertEqual(self.settle(pick(changes[UndecidedKind.INDISTINCT], "是另一首曲目", 區別="簡易版")), [])
        self.assertEqual(self.record(SHEET_PIECES, self.new()["piece_id"])["distinction"], "簡易版")

    def test_any_write_takes_it_in_first_even_without_the_sheet_of_performances(self):
        self.google.sheets.delete_tab(SHEET_PERFORMANCES)
        self.google.sheets.delete_tab(SHEET_PERFORMANCES_PAGE)
        self.open()
        self.google.sheets.delete_tab(SHEET_PERFORMANCES)
        self.perform(日期="2026-12-24", 曲名="花好月圓")
        self.catalog.update_piece("p1", {"genre": "合奏"})
        self.assertEqual([(record["piece_id"], record["performance_date"]) for record in self.stored()], [("p1", "2026-12-24")])

    def test_deleting_the_piece_deletes_the_performance_typed_on_the_page_too(self):
        self.perform(日期="2026-12-24", 曲名="花好月圓")
        self.catalog.delete_piece("p1")
        self.assertEqual(([record["id"] for record in self.stored()], [row["編號"] for row in self.performances()]), (["s2"], ["s2"]))
        self.assertEqual([report.added for report in self.reports], [])
        self.assertEqual(self.listed(), [])

    def test_the_requests_do_not_grow_with_the_number_of_rows(self):
        counts = []
        for size in (1, 60):
            self.setUp()
            for n in range(size):
                self.perform(日期=f"2027-01-{n % 28 + 1}", 曲名="花好月圓")
            before = self.google.requests
            self.open()
            self.assertEqual(len(self.stored()), size + 2)
            counts.append(self.google.requests - before)
        self.assertEqual(counts, [3, 3])

    def test_an_english_catalog_writes_its_own_labels(self):
        self.catalog.set_header_locale("en")
        self.google.sheets.type_cells(SHEET_PERFORMANCES_PAGE, Date="2026/12/24", Title="花好月圓", Status="已演出")
        self.open()
        row = self.google.sheets.rows(SHEET_PERFORMANCES_PAGE)[-1]
        self.assertEqual(
            (row[0], row[PERFORMANCES_COLUMNS.index("狀態")], self.new()["status"]), ("2026-12-24", "Performed", "performed"),
        )


class TestRemovedRows(PerformancesTestCase):
    """刪掉的列：放回或從譜庫移除"""

    def remove_performance(self, *row_ids: str) -> None:
        """人在「演出」刪掉這幾列"""
        for row_id in row_ids:
            self.google.sheets.remove_row(SHEET_PERFORMANCES_PAGE, int(self.performance_cell(row_id, "日期")[1:]))

    def test_nothing_changes_before_the_choice(self):
        self.remove_performance("s1")
        before = self.everything()
        change = self.only()
        self.assertEqual((change.kind, change.spot.title, change.spot.record), (UndecidedKind.MISSING, "花好月圓", "2026-05-20"))
        self.assertEqual([(choice.text.text, choice.note) for choice in change.choices], [("放回", ()), ("從譜庫移除", ())])
        self.assertEqual(self.everything(), before)

    def test_put_back_or_removed(self):
        for choice, ids, last in (("放回", ["s1", "s2"], "2026-05-20"), ("從譜庫移除", ["s2"], "")):
            with self.subTest(choice=choice):
                self.setUp()
                before = {row["編號"]: row for row in self.performances()}
                self.remove_performance("s1")
                self.assertEqual(self.settle(pick(self.only(), choice)), [])
                self.assertEqual([record["id"] for record in self.stored()], ids)
                self.assertEqual({row["編號"]: row for row in self.performances()}, {row_id: before[row_id] for row_id in ids})
                self.assertEqual((self.shown("e1")["上次演出"], self.record(SHEET_PIECES, "p1")["title"]), (last, "花好月圓"))

    def test_an_emptied_row_is_asked_about_too(self):
        for choice, ids in (("放回", ["s1", "s2"]), ("從譜庫移除", ["s2"])):
            with self.subTest(choice=choice):
                self.setUp()
                self.write("s1", **{column: "" for column in PERFORMANCES_COLUMNS if column != "編號"})
                change = self.only()
                self.assertEqual(change.kind, UndecidedKind.EMPTIED)
                self.assertEqual(self.settle(pick(change, choice)), [])
                self.assertEqual(([record["id"] for record in self.stored()], [row["編號"] for row in self.performances()]), (ids, ids))

    def test_two_performances_of_a_piece_are_told_apart_by_date(self):
        add_row(self.google, SHEET_PERFORMANCES, id="s3", piece_id="p1", performance_date="2026-10-10", status="performed")
        self.open()
        self.remove_performance("s1", "s3")
        changes = self.listed()
        self.assertEqual([change.spot.record for change in changes], ["2026-05-20", "2026-10-10"])
        self.assertEqual(self.settle(pick(changes[0], "從譜庫移除"), pick(changes[1], "放回")), [])
        self.assertEqual([record["id"] for record in self.stored()], ["s2", "s3"])


class TestFailures(PerformancesTestCase):
    """每一次請求各失敗一次（沒生效、生效了沒收到回應），重新打開之後結果相同"""

    def change_the_page(self) -> None:
        """新曲目與它的演出、既有曲目的演出、改過的格子各一處"""
        self.add(曲名="步步高", 作曲家="呂文成")
        self.perform(日期="2026/12/24", 曲名="步步高", 狀態="已演出")
        self.perform(日期="2027/3/14", 曲名="花好月圓")
        self.write("s2", 場地="藝文中心", 狀態="已演出")

    def assert_taken_in_once(self) -> None:
        """每一處都收進了一次"""
        titles = {record["id"]: record["title"] for record in records(self.google, SHEET_PIECES)}
        self.assertEqual(sorted(titles.values()), sorted(["花好月圓", "山村組曲", "步步高"]))
        wanted = [
            ("山村組曲", "2026-12-11", "藝文中心", "performed"), ("步步高", "2026-12-24", "", "performed"),
            ("花好月圓", "2026-05-20", "中山堂", "performed"), ("花好月圓", "2027-03-14", "", "planned"),
        ]
        self.assertEqual(sorted((titles[r["piece_id"]], r["performance_date"], r["venue"], r["status"]) for r in self.stored()),
                         sorted(wanted))
        self.assertEqual(sorted((row["曲名"], row["日期"], row["場地"]) for row in self.performances()),
                         sorted(row[:3] for row in wanted))
        self.assertEqual(sorted(row["編號"] for row in self.performances()), sorted(record["id"] for record in self.stored()))
        self.assertEqual({row["曲名"]: row["上次演出"] for row in self.page()},
                         {"花好月圓": "2026-05-20", "山村組曲": "2026-12-11", "步步高": "2026-12-24"})

    def fail_every_step(self, prepare, act, check) -> int:
        """act 的每一次請求各失敗一次，之後以新的譜庫服務打開；回傳失敗過幾次"""
        reached = 0
        for applied in (False, True):
            for step in range(1, 40):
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
                    check()
                    writes = len(self.google.sheets.writes)
                    self.open()
                    self.assertEqual(len(self.google.sheets.writes), writes)
        return reached

    def test_opening(self):
        self.assertGreater(self.fail_every_step(
            self.change_the_page, lambda: self.catalog.open_with(lambda: None), self.assert_taken_in_once,
        ), 10)

    def test_another_write(self):
        self.assertGreater(self.fail_every_step(
            self.change_the_page, lambda: self.catalog.update_piece("p2", {"genre": "合奏"}), self.assert_taken_in_once,
        ), 10)

    def test_the_choices_can_be_sent_again(self):
        def prepare() -> None:
            """曲名打錯的一列，與刪掉的一列"""
            self.perform(日期="2026-12-24", 曲名="花好月園")
            self.google.sheets.remove_row(SHEET_PERFORMANCES_PAGE, int(self.performance_cell("s2", "日期")[1:]))
            changes = {change.kind: change for change in self.listed()}
            self.picked = [
                pick(changes[UndecidedKind.UNKNOWN_PIECE], "是這一首", 曲目="花好月圓"),
                pick(changes[UndecidedKind.MISSING], "從譜庫移除"),
            ]

        def check() -> None:
            """再送一次同樣的選擇，結果是一筆新的、少一筆"""
            self.assertEqual(self.catalog.settle(self.picked).undecided, ())
            self.assertEqual([(record["piece_id"], record["performance_date"]) for record in self.stored()],
                             [("p1", "2026-05-20"), ("p1", "2026-12-24")])
        self.assertGreater(self.fail_every_step(prepare, lambda: self.catalog.settle(self.picked), check), 5)


class TestLanguageChangedBeforeTakingIn(PerformancesTestCase):
    """人改了、還沒收進時換了欄位語言：狀態、曲名與總譜的寫法跟著語言變，不算泠靈也改過"""

    def setUp(self):
        super().setUp()
        add_row(self.google, SHEET_PIECES, id="p3", title="花好月圓", arranger="彭修文")
        add_row(self.google, SHEET_EDITIONS, id="e9", piece_id="p3")
        add_row(self.google, SHEET_PERFORMANCES, id="s3", piece_id="p3", performance_date="2026-07-01", status="planned")
        self.open()

    def test_a_status_and_a_title_are_taken_in(self):
        self.write("s1", 狀態="已取消")
        self.write("s2", 曲名="花好月圓（彭修文 編曲）", 版本="")
        self.write("s3", 曲名="山村組曲")
        self.catalog.set_header_locale("en")
        self.assertEqual(self.listed(), [])
        self.assertEqual(self.record(SHEET_PERFORMANCES, "s1")["status"], "cancelled")
        self.assertEqual([self.record(SHEET_PERFORMANCES, row)["piece_id"] for row in ("s2", "s3")], ["p3", "p2"])
        rows = {row[1]: row for row in self.google.sheets.rows(SHEET_PERFORMANCES_PAGE)[1:]}
        self.assertEqual(
            (rows["s1"][PERFORMANCES_COLUMNS.index("狀態")], rows["s2"][PERFORMANCES_COLUMNS.index("曲名")]),
            ("Cancelled", "花好月圓 (arr. 彭修文)"),
        )
        writes = len(self.google.sheets.writes)
        self.open()
        self.assertEqual(len(self.google.sheets.writes), writes)

    def test_a_value_corrected_after_the_change_is_taken_in(self):
        self.write("s1", 狀態="改期")
        self.catalog.set_header_locale("en")
        self.assertEqual(self.listed(), [])
        self.google.sheets.set_cell(
            SHEET_PERFORMANCES_PAGE, self.google.sheets.cell_of(SHEET_PERFORMANCES_PAGE, "Status", 2), "Cancelled",
        )
        self.assertEqual(self.google.sheets.rows(SHEET_PERFORMANCES_PAGE)[1][1], "s1")
        self.assertEqual(self.listed(), [])
        self.assertEqual(self.record(SHEET_PERFORMANCES, "s1")["status"], "cancelled")

    def test_an_older_version_changing_the_language_is_no_edit_either(self):
        self.write("s1", 狀態="已取消")
        for column, header in enumerate(SHEET_HEADERS[SHEET_PIECES]):
            self.google.sheets.set_cell(SHEET_PIECES, f"{chr(ord('A') + column)}1", header)
        self.assertEqual(self.listed(), [])
        self.assertEqual(self.record(SHEET_PERFORMANCES, "s1")["status"], "cancelled")

    def test_a_status_written_in_the_other_language_is_the_same_status(self):
        self.write("s1", 狀態="Performed")
        self.assertEqual((self.listed(), self.taken()), ([], []))
        self.assertEqual(self.performance("s1")["狀態"], "已演出")


if __name__ == "__main__":
    unittest.main()
