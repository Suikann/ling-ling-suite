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

from core.catalog_constants import (
    SHEET_CONCERT_HEADCOUNTS, SHEET_CONCERTS, SHEET_EDITIONS, SHEET_HEADERS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PERFORMANCES,
    SHEET_PERFORMANCES_PAGE, SHEET_PIECES,
)
from core.catalog_decisions import UndecidedKind
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_performances import parse_performance_status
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
        """演出紀錄工作表的每一筆，日期、場地與演出名稱（concert）是那一場的"""
        concerts = {record["id"]: record for record in records(self.google, SHEET_CONCERTS)}
        return [
            {**record, "performance_date": concert["date"], "venue": concert["venue"], "concert": concert["name"]}
            for record in records(self.google, SHEET_PERFORMANCES) for concert in [concerts[record["concert_id"]]]
        ]

    def kept(self, row_id: str) -> dict:
        """譜庫裡編號是 row_id 的那一筆（同 stored）"""
        return next(record for record in self.stored() if record["id"] == row_id)

    def headcounts(self) -> list:
        """這場人數工作表有寫的每一筆：（演出紀錄, 分譜, 最少人數）"""
        rows = records(self.google, SHEET_CONCERT_HEADCOUNTS)
        return [(each["performance_id"], each["part_id"], each["headcount_min"]) for each in rows if each["headcount_min"]]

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
        self.write("s1", 日期="2026/6/6", 場地=" 藝文中心 ", 指揮="", 獨奏="二胡獨奏", 演出名稱="端午音樂會", 節目序="2", 備註="改期")
        self.open()
        record = self.kept("s1")
        self.assertEqual(
            {name: record[name] for name in ("piece_id", "edition_id", "performance_date", "venue", "conductor", "soloist",
                                             "concert", "program_order", "notes")},
            {"piece_id": "p1", "edition_id": "e1", "performance_date": "2026-06-06", "venue": "藝文中心", "conductor": "",
             "soloist": "二胡獨奏", "concert": "端午音樂會", "program_order": "2", "notes": "改期"},
        )
        self.assertEqual((self.performance("s1")["日期"], self.performance("s1")["場地"]), ("2026-06-06", "藝文中心"))
        self.assertEqual(self.taken()[:3], [
            ("花好月圓", "日期", "2026-05-20", "2026-06-06"), ("花好月圓", "演出名稱", "", "端午音樂會"),
            ("花好月圓", "場地", "中山堂", "藝文中心"),
        ])
        self.assertEqual({cell.spot.record for cell in self.reports[0].taken}, {"2026-06-06"})
        writes = len(self.google.sheets.writes)
        self.open()
        self.assertEqual(len(self.google.sheets.writes), writes)

    def test_last_performed_on_the_overview_follows(self):
        self.assertEqual((self.shown("e1")["上次演出"], self.shown("e2")["上次演出"]), ("2026-05-20", ""))
        self.write("s1", 日期="2026-06-06")
        self.open()
        self.assertEqual([self.shown(row)["上次演出"] for row in ("e1", "e2")], ["2026-06-06", ""])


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
                self.assertEqual(self.kept("s2")["performance_date"], stored)
                self.assertEqual(self.performance("s2")["日期"], stored)
                self.write("s2", 日期="")
                self.open()
                self.assertEqual(self.kept("s2")["performance_date"], "")

    def test_a_date_that_is_ambiguous_or_not_a_date_stays_and_turns_red(self):
        for typed in ("12/11", "12/11/2026", "26/12/11", "99/12/11", "2026-02-30", "2026-12", "2026/12-11", "明年春天",
                      "2026-12-11~12", "2026-12-11 或 12-12", "0115/12/11"):
            with self.subTest(typed=typed):
                self.setUp()
                self.write("s1", 日期=typed, 場地="藝文中心")
                self.open()
                record = self.kept("s1")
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
        self.assertEqual((self.kept("s1")["performance_date"], self.is_red("s1", "日期")), ("2026-06-06", False))

    def test_a_status_can_be_written_in_chinese_or_english(self):
        """演出頁已經沒有狀態這一欄；還沒換版面的舊譜庫，人在那一欄打的照樣收"""
        for typed, stored in {
            "排練中": "rehearsing", "已演出": "performed", " performed ": "performed", "Rehearsing": "rehearsing",
            "Cancelled": "cancelled", "canceled": "cancelled", "已取消": "cancelled", "Planned": "planned", "": "planned",
        }.items():
            with self.subTest(typed=typed):
                self.assertEqual(parse_performance_status(typed), stored)
        with self.assertRaises(ValueError):
            parse_performance_status("演")

    def test_a_formula_or_an_emptied_title_is_not_taken_in(self):
        self.google.sheets.type_formula(SHEET_PERFORMANCES_PAGE, self.performance_cell("s1", "場地"), "藝文中心")
        self.write("s2", 曲名="")
        self.open()
        self.assertEqual((self.kept("s1")["venue"], self.kept("s2")["piece_id"]),
                         ("中山堂", "p2"))
        self.assertEqual((self.is_red("s1", "場地"), self.is_red("s2", "曲名")), (True, True))

    def test_a_value_the_program_stored_that_cannot_be_read_is_still_compared(self):
        # 在泠靈裡填的日期不檢查
        self.google.sheets.set_cell(SHEET_CONCERTS, "C2", "六月初")
        self.write("s1", 日期="2026/6/6")
        dates, = self.listed()
        self.assertEqual([choice.text.text for choice in dates.choices], ["用譜庫目錄的「2026/6/6」", "用泠靈的「六月初」"])
        self.assertEqual((dates.spot.title, dates.spot.record, dates.kind), ("花好月圓", "六月初", UndecidedKind.BOTH_CHANGED))
        self.assertEqual(self.settle(pick(dates, "用譜庫目錄的「2026/6/6」")), [])
        self.assertEqual(self.kept("s1")["performance_date"], "2026-06-06")


class TestConcerts(PerformancesTestCase):
    """同一場的幾列：演出名稱、日期、場地是那一場的，指揮與獨奏是曲目單那一項的"""

    def setUp(self):
        super().setUp()
        for number, name in enumerate(("春曉", "農忙", "豐收"), start=1):
            add_row(self.google, SHEET_MOVEMENTS, id=f"m{number}", piece_id="p2", movement_number=str(number), name=name,
                    sort_order=str(number))
            add_row(self.google, SHEET_PARTS, id=f"g{number}", edition_id="e2", movement_id=f"m{number}", instrument_name="高胡",
                    headcount_min="4")
        for order, (row_id, movement) in enumerate((("s3", "m1"), ("s4", "m2"), ("s5", "m3")), start=2):
            add_row(self.google, SHEET_PERFORMANCES, id=row_id, piece_id="p2", edition_id="e2", movement_id=movement,
                    performance_date="2026-05-20", venue="中山堂", program_order=str(order))
        for part_id, name, count in (("t1", "梆笛", "2"), ("t2", "二胡 I", "6")):
            add_row(self.google, SHEET_PARTS, id=part_id, edition_id="e1", instrument_name=name, headcount_min=count,
                    sort_order=part_id[1:])
        self.open()
        self.reports.clear()

    def order(self) -> list:
        """5 月 20 日那一場依節目序的（編號, 節目序）"""
        rows = [row for row in self.stored() if row["performance_date"] == "2026-05-20"]
        return sorted(((row["id"], row["program_order"]) for row in rows), key=lambda pair: int(pair[1]))

    def test_rows_of_the_same_day_and_place_are_one_concert(self):
        self.assertEqual([row["concert_id"] for row in self.stored() if row["id"] != "s2"], [self.kept("s1")["concert_id"]] * 4)
        self.assertNotEqual(self.kept("s2")["concert_id"], self.kept("s1")["concert_id"])
        self.assertEqual([self.performance(row)["樂章"] for row in ("s1", "s3")], ["", "1 春曉"])

    def test_the_name_typed_on_one_row_is_the_name_of_the_concert(self):
        self.write("s3", 演出名稱="115-1 公演", 場地="大安森林公園")
        self.open()
        self.assertEqual({self.performance(row)["演出名稱"] for row in ("s1", "s3", "s4", "s5")}, {"115-1 公演"})
        self.assertEqual({self.kept(row)["venue"] for row in ("s1", "s3", "s4", "s5")}, {"大安森林公園"})
        self.assertEqual((self.performance("s2")["演出名稱"], self.performance("s2")["場地"]), ("", ""))

    def test_rows_changed_to_different_names_are_asked_about(self):
        self.write("s1", 演出名稱="春季公演")
        self.write("s3", 演出名稱="夏季公演")
        change = self.only()
        self.assertEqual((change.kind, change.spot.column), (UndecidedKind.ROWS_DIFFER, "演出名稱"))
        self.assertEqual(self.settle(change_with(change, "夏季公演")), [])
        self.assertEqual({self.performance(row)["演出名稱"] for row in ("s1", "s3", "s4", "s5")}, {"夏季公演"})

    def test_the_conductor_is_one_for_movements_played_together(self):
        self.write("s4", 指揮="客席指揮", 獨奏="高胡獨奏")
        self.open()
        self.assertEqual([self.kept(row)["conductor"] for row in ("s1", "s3", "s4", "s5")], ["周指揮", "客席指揮", "客席指揮", "客席指揮"])
        self.assertEqual({self.performance(row)["獨奏"] for row in ("s3", "s4", "s5")}, {"高胡獨奏"})

    def test_the_order_is_taken_in_and_ties_go_to_the_one_changed(self):
        self.write("s5", 節目序="1")
        self.open()
        self.assertEqual(self.order(), [("s5", "1"), ("s1", "2"), ("s3", "3"), ("s4", "4")])
        self.assertEqual([self.performance(row)["節目序"] for row in ("s5", "s1")], ["1", "2"])
        self.write("s5", 節目序="第一首")
        self.open()
        self.assertEqual((self.order()[0], self.is_red("s5", "節目序")), (("s5", "1"), True))

    def test_moved_later_it_goes_after_the_one_that_had_the_number(self):
        """1 到 4 的第 1 首改成 3，就要是第 3 首"""
        for typed, order in (("3", ["s3", "s4", "s1", "s5"]), ("4", ["s3", "s4", "s5", "s1"]), ("2", ["s3", "s1", "s4", "s5"])):
            with self.subTest(typed=typed):
                self.setUp()
                self.write("s1", 節目序=typed)
                self.open()
                self.assertEqual(self.order(), [(row, str(place)) for place, row in enumerate(order, start=1)])

    def test_the_conductor_typed_on_one_item_never_changes_the_next(self):
        """中間隔著一首時是兩項；那一首移走、連在一起了，各自的還在"""
        for cells in ({"s1": {"節目序": "2"}}, {"s3": {"指揮": "甲指揮"}, "s5": {"指揮": "乙指揮"}}, {"s1": {"節目序": "4"}}):
            for row, typed in cells.items():
                self.write(row, **typed)
            self.open()
        self.assertEqual([row for row, _place in self.order()], ["s3", "s4", "s5", "s1"])
        self.assertEqual([self.kept(row)["conductor"] for row in ("s3", "s4", "s5")], ["甲指揮", "乙指揮", "乙指揮"])

    def test_headcounts_are_taken_in_for_that_concert_only(self):
        self.write("s1", 這場人數="梆笛不用，二胡 I 8")
        self.open()
        self.assertEqual(self.headcounts(), [("s1", "t1", "0"), ("s1", "t2", "8")])
        self.assertEqual(self.performance("s1")["這場人數"], "梆笛 不用、二胡 I 8")
        self.assertEqual(self.record(SHEET_PARTS, "t1")["headcount_min"], "2")
        self.write("s1", 這場人數="二胡 I 8")
        self.open()
        self.assertEqual(self.headcounts(), [("s1", "t2", "8")])

    def test_headcounts_of_a_deleted_voice_are_still_there_when_it_comes_back(self):
        """頁上寫不出已經刪掉的聲部，改了別的聲部也不能把它的清掉"""
        add_row(self.google, SHEET_CONCERT_HEADCOUNTS, id="h9", performance_id="s1", part_id="刪掉的", headcount_min="3")
        self.write("s1", 這場人數="梆笛 不用")
        self.open()
        self.assertEqual(self.headcounts(), [("s1", "刪掉的", "3"), ("s1", "t1", "0")])

    def test_headcounts_that_cannot_be_read_stay_and_turn_red(self):
        self.write("s1", 這場人數="梆笛 不用、嗩吶 2")
        self.open()
        self.assertEqual((self.headcounts(), self.performance("s1")["這場人數"], self.is_red("s1", "這場人數")), ([], "梆笛 不用、嗩吶 2", True))
        self.assertEqual([(cell.spot.column, cell.typed) for cell in self.reports[0].unread], [("這場人數", "梆笛 不用、嗩吶 2")])

    def test_the_movement_can_be_changed_and_one_it_does_not_have_cannot(self):
        self.write("s3", 樂章="Ⅲ", 這場人數="高胡 6")
        self.write("s4", 樂章="尾聲")
        self.open()
        self.assertEqual((self.kept("s3")["movement_id"], self.kept("s4")["movement_id"]), ("m3", "m2"))
        self.assertEqual(self.headcounts(), [("s3", "g3", "6")])
        self.assertEqual((self.performance("s3")["樂章"], self.is_red("s4", "樂章")), ("3 豐收", True))
        self.write("s3", 樂章="豐收", 曲名="花好月圓", 版本="")
        self.write("s4", 樂章="")
        self.open()
        self.assertEqual((self.kept("s3")["piece_id"], self.kept("s4")["movement_id"], self.headcounts()), ("p1", "", []))

    def test_a_new_row_joins_the_concert_it_says(self):
        self.perform(日期="2026/5/20", 曲名="花好月圓", 這場人數="梆笛 不用")
        self.open()
        new = next(row for row in self.stored() if row["id"] not in ("s1", "s2", "s3", "s4", "s5"))
        self.assertEqual((new["concert_id"], new["program_order"]), (self.kept("s1")["concert_id"], "5"))
        self.assertEqual(self.headcounts(), [(new["id"], "t1", "0")])
        self.write("s1", 演出名稱="春季公演")
        self.open()
        self.perform(演出名稱="春季公演", 曲名="山村組曲", 版本="甲版", 樂章="第二樂章")
        self.open()
        self.assertEqual((self.stored()[-1]["concert_id"], self.stored()[-1]["movement_id"]), (new["concert_id"], "m2"))

    def test_a_new_row_of_a_day_with_two_concerts_is_asked_about(self):
        self.write("s1", 演出名稱="日場")
        self.open()
        add_row(self.google, SHEET_CONCERTS, id="c9", name="夜場", date="2026-05-20", venue="中山堂")
        self.perform(日期="2026/5/20", 曲名="花好月圓")
        change = self.only()
        self.assertEqual(change.kind, UndecidedKind.CONCERT)
        self.assertEqual([each.text.text for each in change.choices], [
            "排進 2026/05/20　日場　中山堂", "排進 2026/05/20　夜場　中山堂", "不要這一列",
        ])
        self.assertEqual(self.settle(pick(change, "排進 2026/05/20　夜場　中山堂")), [])
        self.assertEqual(self.stored()[-1]["concert_id"], "c9")

    def test_one_without_a_name_is_offered_too(self):
        """那一天有兩場、其中一場沒有取過名稱：照樣列出來，選了就排進那一場"""
        add_row(self.google, SHEET_CONCERTS, id="c9", name="夜場", date="2026-05-20", venue="中山堂")
        self.perform(日期="2026/5/20", 曲名="花好月圓")
        change = self.only()
        self.assertEqual([each.text.text for each in change.choices], [
            "排進 2026/05/20　中山堂", "排進 2026/05/20　夜場　中山堂", "不要這一列",
        ])
        self.assertEqual(self.settle(pick(change, "排進 2026/05/20　中山堂")), [])
        self.assertEqual(self.stored()[-1]["concert_id"], self.kept("s1")["concert_id"])

    def test_two_concerts_of_the_same_name_are_told_apart_by_the_day(self):
        self.write("s1", 演出名稱="春季公演")
        self.write("s2", 演出名稱="春季公演")
        self.open()
        self.perform(演出名稱="春季公演", 曲名="花好月圓", 備註="安可")
        change = self.only()
        first, second, _drop = [each.text.text for each in change.choices]
        self.assertTrue(first != second and "春季公演" in first and "春季公演" in second, (first, second))
        wanted = next(each for each in (first, second) if "2026/05/20" in each)
        self.assertEqual(self.settle(pick(change, wanted)), [])
        self.assertEqual((self.stored()[-1]["concert_id"], self.stored()[-1]["notes"]), (self.kept("s1")["concert_id"], "安可"))

    def test_a_concert_without_a_name_keeps_together_when_its_date_is_cleared_first(self):
        """人先清掉日期、過一會兒才打新的"""
        for typed in ("", "2026/6/1"):
            self.write("s3", 日期=typed)
            self.open()
            self.assertEqual({self.kept(row)["concert_id"] for row in ("s1", "s3", "s4", "s5")}, {self.kept("s1")["concert_id"]})
        self.assertEqual({self.performance(row)["日期"] for row in ("s1", "s3", "s4", "s5")}, {"2026-06-01"})
        self.write("s3", 日期="")
        self.open()
        self.perform(曲名="花好月圓")  # 還沒填的一列不會跑進清掉日期的那一場
        self.open()
        self.assertNotEqual(self.stored()[-1]["concert_id"], self.kept("s1")["concert_id"])

    def test_one_still_on_huaxia_is_not_turned_into_another_piece(self):
        """收回之後就照頁上打的收"""
        for column, typed, key, before, after in (("曲名", "花好月圓", "piece_id", "p2", "p1"), ("樂章", "Ⅲ", "movement_id", "m1", "m3")):
            with self.subTest(column=column):
                self.setUp()
                self.send("s3", "h1")
                self.write("s3", **{column: typed}, **({"版本": ""} if column == "曲名" else {}))
                change = self.only()
                self.assertEqual((change.kind, change.reason.text), (UndecidedKind.ON_HUAXIA, "先收回才能換成別首。"))
                self.assertEqual(self.kept("s3")[key], before)
                self.send("s3", "")
                self.assertEqual(self.listed(), [])
                self.assertEqual(self.kept("s3")[key], after)

    def send(self, row_id: str, piece: str) -> None:
        """譜在華夏上對到這一首；空字串是收回了"""
        rows = self.google.sheets.rows(SHEET_PERFORMANCES)
        number = next(n for n, row in enumerate(rows, start=1) if row[0] == row_id)
        column = SHEET_HEADERS[SHEET_PERFORMANCES].index("huaxia_piece_id")
        self.google.sheets.set_cell(SHEET_PERFORMANCES, f"{chr(ord('A') + column)}{number}", piece)

    def test_a_concert_whose_row_is_gone_can_be_filled_in_again(self):
        place = self.kept("s2")["concert_id"]
        number = next(n for n, row in enumerate(self.google.sheets.rows(SHEET_CONCERTS), start=1) if row[0] == place)
        self.google.sheets.remove_row(SHEET_CONCERTS, number)
        self.write("s2", 日期="2027-01-10", 場地="校內")
        self.open()
        self.assertEqual((self.kept("s2")["performance_date"], self.kept("s2")["venue"]), ("2027-01-10", "校內"))
        self.assertEqual((self.performance("s2")["日期"], self.reports[-1].failed), ("2027-01-10", ()))

    def test_rows_not_filled_in_yet_do_not_move_together(self):
        self.perform(曲名="花好月圓")
        self.perform(曲名="山村組曲", 版本="甲版")
        self.open()
        first, second = self.stored()[-2:]
        self.assertEqual(first["concert_id"], second["concert_id"])
        self.write(first["id"], 日期="2027-03-14", 演出名稱="春季公演")
        self.open()
        self.assertEqual((self.kept(first["id"])["performance_date"], self.kept(second["id"])["performance_date"]), ("2027-03-14", ""))
        self.write(second["id"], 演出名稱="春季公演")
        self.open()
        self.assertEqual(self.kept(second["id"])["concert_id"], self.kept(first["id"])["concert_id"])
        self.assertEqual(len(records(self.google, SHEET_CONCERTS)), 3)


def change_with(change, value: str):
    """選寫著這個值的那一個"""
    side = next(name.text for name, cells in zip(change.comparison.heads, change.comparison.rows[0][1]) if cells == value)
    return pick(change, f"用「{side}」那一列的")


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
                self.assertEqual(self.kept("s1")["venue"], "藝文中心")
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
        self.assertEqual(row["曲名"], "山村組曲")
        writes = len(self.google.sheets.writes)
        self.open()
        self.assertEqual((len(self.google.sheets.writes), len(self.stored())), (writes, 3))

    def test_a_new_one_shows_in_the_window(self):
        self.perform(日期="2026/12/24", 曲名="花好月圓", 場地="藝文中心", 指揮="周指揮", 獨奏="二胡獨奏", 節目序="3", 備註="安可")
        self.open()
        record = self.new()
        self.assertEqual(
            [record[name] for name in ("performance_date", "venue", "conductor", "soloist", "status", "program_order", "notes")],
            ["2026-12-24", "藝文中心", "周指揮", "二胡獨奏", "planned", "3", "安可"],
        )
        self.assertEqual([p.performance_date for p in self.catalog.piece_detail("p1").performances], ["2026-05-20", "2026-12-24"])
        added, = self.reports[0].added
        self.assertEqual((added.kind, added.spot.title, added.spot.record, added.spot.piece_id, added.spot.row_id),
                         (AddedKind.PERFORMANCE, "花好月圓", "2026-12-24", "p1", record["id"]))
        self.assertEqual(added.fields, (
            ("日期", "2026-12-24"), ("場地", "藝文中心"), ("指揮", "周指揮"), ("獨奏", "二胡獨奏"), ("節目序", "3"), ("備註", "安可"),
        ))
        self.assertEqual((added.notes, self.reports[0].taken), ((), ()))

    def test_a_copied_row_is_another_performance_and_the_original_does_not_change(self):
        before = self.kept("s1")
        self.google.sheets.copy_row(SHEET_PERFORMANCES_PAGE, int(self.performance_cell("s1", "日期")[1:]))
        self.google.sheets.set_cell(SHEET_PERFORMANCES_PAGE, f"A{len(self.performances()) + 1}", "2027-05-20")
        self.google.sheets.sort_rows(SHEET_PERFORMANCES_PAGE, 0, reverse=True)
        self.open()
        self.assertEqual(self.kept("s1"), before)
        self.assertEqual((self.new()["performance_date"], self.new()["venue"]), ("2027-05-20", "中山堂"))
        self.assertEqual(sorted(row["日期"] for row in self.performances()), ["2026-05-20", "2026-12-11", "2027-05-20"])

    def test_an_unreadable_date_or_order_is_marked_and_the_rest_is_registered(self):
        self.perform(日期="春天", 曲名="花好月圓", 節目序="安可", 場地="藝文中心")
        self.open()
        record = self.new()
        self.assertEqual((record["performance_date"], record["venue"], record["status"]), ("", "藝文中心", "planned"))
        row = self.performance(record["id"])
        self.assertEqual((row["日期"], row["節目序"]), ("春天", "安可"))
        self.assertEqual((self.is_red(record["id"], "日期"), self.is_red(record["id"], "節目序")), (True, True))
        self.assertEqual([(cell.spot.title, cell.typed) for cell in self.reports[0].unread], [("花好月圓", "春天"), ("花好月圓", "安可")])
        self.write(record["id"], 日期="2027/3/14", 節目序="4")
        self.open()
        self.assertEqual((self.new()["performance_date"], self.new()["program_order"]), ("2027-03-14", "4"))
        self.assertFalse(self.is_red(record["id"], "日期"))

    def test_a_row_without_a_title_stays_and_is_listed(self):
        self.perform(日期="2026-12-24")
        self.open()
        self.assertEqual((len(self.stored()), self.performances()[-1]["日期"]), (2, "2026-12-24"))
        self.assertEqual([(cell.spot.title, cell.spot.record, cell.spot.column, cell.hint) for cell in self.reports[0].unread],
                         [("第 4 列", "2026-12-24", "曲名", "必填")])

    def test_a_new_piece_and_its_performance_are_taken_in_together(self):
        self.add(曲名="步步高", 作曲家="呂文成", 版本="甲版")
        self.perform(日期="2026-12-24", 曲名="步步高", 版本="甲版")
        self.assertEqual(self.listed(), [])
        piece, edition = self.piece("步步高"), self.editions("步步高")[0]
        self.assertEqual((self.new()["piece_id"], self.new()["edition_id"]), (piece["id"], edition["id"]))
        self.assertEqual(self.rows_of("步步高")[0]["上次演出"], "")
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
        add_row(self.google, SHEET_PARTS, id="t1", edition_id="e1", instrument_name="琵琶", headcount_min="2")
        self.catalog.set_header_locale("en")
        self.google.sheets.type_cells(SHEET_PERFORMANCES_PAGE, Date="2026/12/24", Title="花好月圓", **{"Players This Time": "琵琶 不用"})
        self.open()
        row = self.google.sheets.rows(SHEET_PERFORMANCES_PAGE)[-1]
        self.assertEqual((row[0], row[PERFORMANCES_COLUMNS.index("這場人數")]), ("2026-12-24", "Pipa none"))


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
        self.perform(日期="2026/12/24", 曲名="步步高")
        self.perform(日期="2027/3/14", 曲名="花好月圓")
        self.write("s2", 場地="藝文中心")

    def assert_taken_in_once(self) -> None:
        """每一處都收進了一次"""
        titles = {record["id"]: record["title"] for record in records(self.google, SHEET_PIECES)}
        self.assertEqual(sorted(titles.values()), sorted(["花好月圓", "山村組曲", "步步高"]))
        wanted = [
            ("山村組曲", "2026-12-11", "藝文中心"), ("步步高", "2026-12-24", ""),
            ("花好月圓", "2026-05-20", "中山堂"), ("花好月圓", "2027-03-14", ""),
        ]
        self.assertEqual(sorted((titles[r["piece_id"]], r["performance_date"], r["venue"]) for r in self.stored()),
                         sorted(wanted))
        self.assertEqual(sorted((row["曲名"], row["日期"], row["場地"]) for row in self.performances()),
                         sorted(row[:3] for row in wanted))
        self.assertEqual(sorted(row["編號"] for row in self.performances()), sorted(record["id"] for record in self.stored()))
        self.assertEqual({row["曲名"]: row["上次演出"] for row in self.page()},
                         {"花好月圓": "2026-05-20", "山村組曲": "", "步步高": ""})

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
    """人改了、還沒收進時換了欄位語言：這場人數、曲名與總譜的寫法跟著語言變，不算泠靈也改過"""

    def setUp(self):
        super().setUp()
        add_row(self.google, SHEET_PIECES, id="p3", title="花好月圓", arranger="彭修文")
        add_row(self.google, SHEET_EDITIONS, id="e9", piece_id="p3")
        add_row(self.google, SHEET_PERFORMANCES, id="s3", piece_id="p3", performance_date="2026-07-01", status="planned")
        add_row(self.google, SHEET_PARTS, id="t1", edition_id="e1", instrument_name="琵琶", headcount_min="2")
        self.open()

    def test_headcounts_and_a_title_are_taken_in(self):
        self.write("s1", 這場人數="琵琶 不用")
        self.write("s2", 曲名="花好月圓（彭修文 編曲）", 版本="")
        self.write("s3", 曲名="山村組曲")
        self.catalog.set_header_locale("en")
        self.assertEqual(self.listed(), [])
        self.assertEqual(self.headcounts(), [("s1", "t1", "0")])
        self.assertEqual([self.record(SHEET_PERFORMANCES, row)["piece_id"] for row in ("s2", "s3")], ["p3", "p2"])
        rows = {row[1]: row for row in self.google.sheets.rows(SHEET_PERFORMANCES_PAGE)[1:]}
        self.assertEqual(
            (rows["s1"][PERFORMANCES_COLUMNS.index("這場人數")], rows["s2"][PERFORMANCES_COLUMNS.index("曲名")]),
            ("Pipa none", "花好月圓 (arr. 彭修文)"),
        )
        writes = len(self.google.sheets.writes)
        self.open()
        self.assertEqual(len(self.google.sheets.writes), writes)

    def test_a_value_corrected_after_the_change_is_taken_in(self):
        self.write("s1", 這場人數="嗩吶 2")
        self.catalog.set_header_locale("en")
        self.assertEqual(self.listed(), [])
        self.google.sheets.set_cell(
            SHEET_PERFORMANCES_PAGE, self.google.sheets.cell_of(SHEET_PERFORMANCES_PAGE, "Players This Time", 2), "琵琶 none",
        )
        self.assertEqual(self.google.sheets.rows(SHEET_PERFORMANCES_PAGE)[1][1], "s1")
        self.assertEqual(self.listed(), [])
        self.assertEqual(self.headcounts(), [("s1", "t1", "0")])

    def test_an_older_version_changing_the_language_is_no_edit_either(self):
        self.write("s1", 這場人數="琵琶 不用")
        for column, header in enumerate(SHEET_HEADERS[SHEET_PIECES]):
            self.google.sheets.set_cell(SHEET_PIECES, f"{chr(ord('A') + column)}1", header)
        self.assertEqual(self.listed(), [])
        self.assertEqual(self.headcounts(), [("s1", "t1", "0")])

    def test_headcounts_written_in_the_other_language_are_the_same(self):
        self.write("s1", 這場人數="琵琶 不用")
        self.open()
        self.reports.clear()
        self.write("s1", 這場人數="琵琶 none")
        self.assertEqual((self.listed(), self.taken()), ([], []))
        self.assertEqual(self.performance("s1")["這場人數"], "琵琶 不用")


if __name__ == "__main__":
    unittest.main()
