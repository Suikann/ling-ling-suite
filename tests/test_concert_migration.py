# -*- coding: utf-8 -*-
"""
既有的演出紀錄（一列一首、沒有場次）併成場次：現有版本建的譜庫，一列都不少，中斷可以重做，兩台電腦同時做也不重複
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import SHEET_CONCERTS, SHEET_HEADERS, SHEET_PERFORMANCES, SHEET_PERFORMANCES_PAGE
from core.catalog_errors import CatalogError, CatalogErrorKind
from services.catalog_core import CatalogCore
from tests.catalog_core_case import GoogleCoreTestCase
from tests.test_catalog_layout_upgrade import ReleasedCatalogCase

# 既有的譜庫再多幾筆：編號、曲目、日期、場地、節目序、狀態
_MORE = (
    ("9000000a", "b0000001", "2026-12-12", "校內", "2", "performed"), ("9000000b", "b0000002", "2026/12/12", " 校內 ", "1", "performed"),
    ("9000000c", "b0000003", "2026-12-12", "大安森林公園", "", "planned"), ("9000000d", "b0000001", "六月初", "", "", "planned"),
    ("9000000e", "b0000001", "", "", "", "planned"), ("9000000f", "b0000002", "", "", "", "cancelled"),
)


def add_more(sheets) -> None:
    """現有版本的泠靈寫的演出紀錄：只有原本的十欄"""
    for row_id, piece_id, date, venue, order, status in _MORE:
        sheets.type_row(SHEET_PERFORMANCES, [row_id, piece_id, "", date, venue, "周指揮", "國樂社", status, order, "備註"])


class TestPuttingRowsIntoConcerts(ReleasedCatalogCase):
    """打開一次就併好"""

    def setUp(self):
        super().setUp()
        add_more(self.sheets)
        self.before[SHEET_PERFORMANCES] = self.sheets.rows(SHEET_PERFORMANCES)

    def concerts(self) -> dict:
        """每一場的（名稱、日期、場地）→ 演的是哪幾筆"""
        named = {row["編號"]: (row["名稱"], row["日期"], row["場地"]) for row in self.records(SHEET_CONCERTS)}
        found = {}
        for row in self.records(SHEET_PERFORMANCES):
            found.setdefault(named[row["場次編號"]], []).append(row["編號"])
        self.assertEqual(len(named), len(found))
        return found

    def test_the_same_day_and_place_is_one_concert_without_a_name(self):
        self.assertIsNone(self.open().error)
        found = self.concerts()
        typed, = (rows for place, rows in found.items() if place[2] == "實驗劇場")  # 人在頁上加、這次才收進的那一筆
        self.assertEqual(found, {
            ("", "2001-01-01", "中山堂"): ["90000001"], ("", "2027-05-20", "大安森林公園"): ["90000002"],
            ("", "2026-12-12", "校內"): ["9000000a", "9000000b"], ("", "2026-12-12", "大安森林公園"): ["9000000c"],
            ("", "六月初", ""): ["9000000d"], ("", "", ""): ["9000000e", "9000000f"], ("", "2026-06-01", "實驗劇場"): typed,
        })

    def test_a_cancelled_one_says_so_in_its_notes(self):
        """場次沒有狀態；不寫的話日期一過就像演過了"""
        self.sheets.type_row(SHEET_PERFORMANCES, ["90000010", "b0000001", "", "2020-01-01", "校內", "", "", "cancelled", "", ""])
        self.open()
        notes = {(row["日期"], row["場地"]): row["備註"] for row in self.records(SHEET_CONCERTS)}
        self.assertEqual({place: words for place, words in notes.items() if words}, {
            ("2020-01-01", "校內"): "已取消", ("", ""): "已取消：望春風",
        })

    def test_not_one_row_and_not_one_cell_is_lost(self):
        self.open()
        header, *rows = self.before[SHEET_PERFORMANCES]
        after = {row["編號"]: row for row in self.records(SHEET_PERFORMANCES)}
        self.assertEqual(set(row[0] for row in rows) - set(after), set())
        for row in rows:
            kept = {name: value for name, value in zip(header, row) if row[0] != "90000002" or name not in ("狀態", "演出團體")}
            self.assertEqual({name: after[row[0]][name] for name in kept}, kept)
        page = {row["編號"]: row for row in self.records(SHEET_PERFORMANCES_PAGE)}
        self.assertEqual(set(page), set(after))
        self.assertEqual((page["9000000b"]["日期"], page["9000000d"]["日期"], page["9000000a"]["備註"]), ("2026-12-12", "六月初", "備註"))

    def test_opening_again_changes_nothing(self):
        self.open()
        writes = len(self.sheets.writes)
        self.open()
        self.assertEqual(len(self.sheets.writes), writes)

    def test_interrupted_anywhere_it_ends_up_the_same(self):
        self.open()
        done, requests = self.concerts(), self.google.requests
        for step in range(1, requests + 1):
            for applied in (False, True):
                with self.subTest(step=step, applied=applied):
                    self.setUp()
                    self.google.fail_at(step, CatalogErrorKind.OFFLINE, applied=applied)
                    try:
                        self.open()
                    except CatalogError:
                        pass  # 關掉再開
                    self.google.stop_failing()
                    self.open()
                    found = self.concerts()
                    self.assertEqual(sorted((place, len(rows)) for place, rows in found.items()),
                                     sorted((place, len(rows)) for place, rows in done.items()))


class TestTwoComputers(GoogleCoreTestCase):
    """新視窗：兩台電腦"""

    def setUp(self):
        super().setUp()
        add_more(self.sheets)

    def concerts(self, core: CatalogCore) -> list:
        """場次清單：（日期、場地、幾項）"""
        views = core.view.concerts
        return [(entry.date, entry.venue, len(views.concert(entry.id).items)) for entry in views.entries]

    def test_both_opening_it_at_once_make_the_same_concerts(self):
        here, there = self.computer("這台"), self.computer("那台")
        here.start()
        there.start()
        self.jobs.finish()
        self.assertEqual(self.concerts(here), self.concerts(there))
        self.assertEqual(self.concerts(here), [
            ("2027-05-20", "大安森林公園", 1), ("2026-12-12", "校內", 2), ("2026-12-12", "大安森林公園", 1), ("2026-06-01", "實驗劇場", 1),
            ("2001-01-01", "中山堂", 1), ("六月初", "", 1), ("", "", 2),
        ])
        self.assertEqual(len(self.sheets.rows(SHEET_CONCERTS)), 1 + 7)

    def typed_by_an_older_one(self, row_id: str, **cells: str) -> None:
        """還沒更新的那台在演出紀錄上改了一列：只認得原本的十欄"""
        rows = self.sheets.rows(SHEET_PERFORMANCES)
        number = next(n for n, row in enumerate(rows, start=1) if row[0] == row_id)
        for column, value in cells.items():
            place = chr(ord("A") + SHEET_HEADERS[SHEET_PERFORMANCES].index(column))
            self.sheets.set_cell(SHEET_PERFORMANCES, f"{place}{number}", value)

    def test_one_deleted_and_made_again_by_an_older_version_can_still_be_taken_back(self):
        """舊版加了同一天、同一個場地的一筆，那一場的編號算出來一樣；原本的曲目單照樣拿得回來"""
        here = self.started("這台")
        school = next(entry.id for entry in here.view.concerts.entries if entry.venue == "校內")
        here.remove_concert(school)
        self.jobs.advance(60)
        self.sheets.type_row(SHEET_PERFORMANCES, ["90000011", "b0000003", "", "2026-12-12", "校內", "", "", "planned", "", ""])
        self.sheets.touch()
        here.look()
        self.jobs.advance(60)
        self.assertEqual([row.id for row in here.view.concerts.concert(school).rows], ["90000011"])
        entry, = here.thrown
        here.take_back(entry.mark)
        self.assertEqual({row.id for row in here.view.concerts.concert(school).rows}, {"90000011", "9000000a", "9000000b"})
        self.assertEqual(here.thrown, ())

    def test_what_an_older_version_changes_comes_in(self):
        """舊版一列一筆：那一場的每一列都改了就是那一場改了，只改一列的移到別場；改到的那天那個場地已經有一場、兩場都沒有取過名稱的是同一場。
        兩台新的各收一次也一樣"""
        here, there = self.started("這台"), self.started("那台")
        for core in (here, there):
            core.mark_seen()
        school = next(entry.id for entry in here.view.concerts.entries if entry.venue == "校內")
        here.set_concert(school, name="期末公演")
        self.jobs.advance(60)
        for row_id in ("9000000a", "9000000b"):
            self.typed_by_an_older_one(row_id, performance_date="2026/12/13")
        self.typed_by_an_older_one("9000000e", performance_date="2027-03-01", venue="音樂廳")
        self.typed_by_an_older_one("90000001", performance_date="2026-12-12", venue="大安森林公園")
        for core in (here, there, here, there):
            core.look()
            self.jobs.advance(60)
        for core in (here, there):
            self.assertEqual(self.concerts(core), [
                ("2027-05-20", "大安森林公園", 1), ("2027-03-01", "音樂廳", 1), ("2026-12-13", "校內", 2),
                ("2026-12-12", "大安森林公園", 2), ("2026-06-01", "實驗劇場", 1), ("六月初", "", 1), ("", "", 1),
            ])
            self.assertEqual(core.view.concerts.concert(school).entry.name, "期末公演")
            self.assert_same_as_google(core)
        self.assertEqual([entry.date for entry in here.view.concerts.entries if entry.id == school], ["2026-12-13"])

    def moved_one_by_one(self, *row_ids: str, **cells: str) -> None:
        """舊版一首一首改成一樣的，每改一首，兩台新的都看過一次"""
        for row_id in row_ids:
            self.typed_by_an_older_one(row_id, **cells)
            self.look_at_both()

    def look_at_both(self) -> None:
        """兩台新的輪流看過、送完"""
        for core in (self.here, self.there, self.here, self.there):
            core.look()
            self.jobs.advance(60)

    def on(self, date: str) -> list:
        """那一天的每一場：（名稱、場地、曲目單的每一列），兩台一樣，沒有要選的"""
        found = []
        for core in (self.here, self.there):
            views = core.view.concerts
            found.append(sorted(
                (each.name, each.venue, {row.id for row in views.concert(each.id).rows}) for each in views.entries if each.date == date
            ))
            self.assertEqual(core.elsewhere.to_choose, ())
            self.assert_same_as_google(core)
        self.assertEqual(found[0], found[1])
        return found[0]

    def test_a_concert_an_older_version_moves_piece_by_piece_stays_one(self):
        """舊版只能一首一首改日期，中間新的各看過一次：最後還是一場，取過的名稱還在；改回去也是"""
        for name in ("", "期末公演"):
            with self.subTest(name=name):
                self.setUp()
                self.here, self.there = self.started("這台"), self.started("那台")
                school = next(entry.id for entry in self.here.view.concerts.entries if entry.venue == "校內")
                self.here.set_concert(school, name=name)
                self.look_at_both()
                for row_ids, date, before in (
                    (("9000000a", "9000000b"), "2026-12-13", "2026-12-12"), (("9000000b", "9000000a"), "2026-12-14", "2026-12-13"),
                ):
                    self.moved_one_by_one(*row_ids, performance_date=date)
                    self.assertEqual(self.on(date), [(name, "校內", {"9000000a", "9000000b"})])
                    self.assertNotIn("校內", [venue for _name, venue, _rows in self.on(before)])

    def test_a_named_one_without_an_order_stays_two_when_it_cannot_be_told(self):
        """取過名稱、節目序沒有填的：看不出先到的那一首是從它拆出去的，還是那天本來就有的另一場，維持兩場"""
        self.here, self.there = self.started("這台"), self.started("那台")
        school = next(entry.id for entry in self.here.view.concerts.entries if entry.venue == "校內")
        self.here.set_concert(school, name="期末公演")
        for row_id in ("9000000a", "9000000b"):
            self.typed_by_an_older_one(row_id, program_order="")
        self.look_at_both()
        self.moved_one_by_one("9000000a", "9000000b", performance_date="2026-12-13")
        self.assertEqual(self.on("2026-12-13"), [("", "校內", {"9000000a"}), ("期末公演", "校內", {"9000000b"})])

    def test_two_concerts_really_apart_never_become_one(self):
        """同一天、同一個場地的午場與晚場：各有各的曲目單、取過名稱的，舊版把整場改到那一天也還是兩場"""
        self.here, self.there = self.started("這台"), self.started("那台")
        pieces = [(piece.id, "") for piece in self.here.view.pieces if not piece.movements]
        evening = self.here.add_concert("晚場", "2026-12-13", "校內")
        ids = {*self.here.add_to_program(evening, pieces[:2])}
        school = next(entry.id for entry in self.here.view.concerts.entries if entry.venue == "校內" and entry.id != evening)
        for name in ("", "午場"):
            with self.subTest(name=name):
                self.here.set_concert(school, name=name, date="2026-12-12")
                self.look_at_both()
                for row_id in ("9000000a", "9000000b"):
                    self.typed_by_an_older_one(row_id, performance_date=f"2026-12-13{' ' * bool(name)}")
                self.look_at_both()
                self.assertEqual(self.on("2026-12-13"), sorted([(name, "校內", {"9000000a", "9000000b"}), ("晚場", "校內", ids)]))


if __name__ == "__main__":
    unittest.main()
