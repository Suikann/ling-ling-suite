# -*- coding: utf-8 -*-
"""
別處改的：試算表上改的、別台電腦改的收進來，改到同一格與判斷不了的讓人選（#212、ADR 0007、ADR 0009）
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import (
    SHEET_EDITIONS, SHEET_OVERVIEW, SHEET_PARTS, SHEET_PARTS_PAGE, SHEET_PERFORMANCES, SHEET_PERFORMANCES_PAGE, SHEET_PIECES,
)
from core.catalog_errors import CatalogErrorKind
from core.catalog_status import StatusKind
from core.locale import Phrase, set_locale, written
from core.models import Headcount
from core.score_edits import OnHuaXia
from services.google_link import Remote
from tests.catalog_core_case import GoogleCoreTestCase


def said(words) -> str:
    """照中文寫出來"""
    return words.text if isinstance(words, Phrase) else words or ""


class ElsewhereTestCase(GoogleCoreTestCase):
    """這台電腦打開那個譜庫，讀完、抄完"""

    def setUp(self):
        super().setUp()
        set_locale("zh_TW")
        self.here = self.started()
        self.here.mark_seen()  # 那個譜庫本來就有一格看不懂的

    def computer(self, name: str = "這台", files=None):
        """同 GoogleCoreTestCase，看別處有沒有改時先問試算表什麼時候改過"""
        return self.opened(name, files, Remote(self.connect, self.jobs, spreadsheet_id=self.released.spreadsheet))

    # --- 人在試算表上做的 ---

    def number(self, title: str, page: str = SHEET_OVERVIEW, *texts: str) -> int:
        """頁上一首（連同這幾個字）在第幾列"""
        return next(
            n for n, row in enumerate(self.sheets.rows(page), start=1)
            if any(title in cell for cell in row) and all(text in row for text in texts)
        )

    def type(self, title: str, column: str, value: str, page: str = SHEET_OVERVIEW, *texts: str) -> None:
        """人在頁上一首的一格打字，過一會兒之後泠靈去看"""
        self.sheets.set_cell(page, self.sheets.cell_of(page, column, self.number(title, page, *texts)), value)
        self.touch()

    def touch(self) -> None:
        """試算表改過了：Drive 上的修改時間跟著變"""
        self.sheets.touch()

    def shown_on_page(self, title: str, column: str, page: str = SHEET_OVERVIEW, *texts: str) -> str:
        """頁上那一格現在寫什麼"""
        number = self.number(title, page, *texts)
        cell = self.sheets.cell_of(page, column, number)
        row = self.sheets.rows(page)[number - 1]
        index = ord(cell[0]) - ord("A")
        return str(row[index]) if index < len(row) else ""

    # --- 看 ---

    def look(self, core=None) -> None:
        """泠靈去看別處有沒有改，看完、也送完"""
        (core or self.here).look()
        self.jobs.advance(60)

    def piece(self, title: str, core=None) -> str:
        """一首的編號"""
        return next(entry.id for entry in (core or self.here).view.pieces if entry.title == title)

    def taken(self, core=None) -> list:
        """在試算表上改的，已經收進來的每一項"""
        return [self.line(each) for each in (core or self.here).elsewhere.on_sheet]

    @staticmethod
    def line(item) -> tuple:
        """一項寫成的樣子"""
        return tuple(said(each) for each in (item.title, item.what, item.before, item.after))

    def here_row(self, sheet: str, row_id: str, core=None) -> dict:
        """這台電腦上的一列"""
        return self.kept(core or self.here).rows[sheet].get(row_id)


class TestTakenIn(ElsewhereTestCase):
    """已經收進來的"""

    def test_the_first_reading_is_not_said_to_be_changed_elsewhere(self):
        self.assertEqual((self.taken(), self.here.elsewhere.on_computer), ([], ()))

    def test_what_was_typed_is_said_with_what_it_was(self):
        self.type("望春風", "難度", "中等")
        self.look()
        self.assertEqual(self.taken(), [("望春風", "難度", "空白", "中等")])
        self.assertEqual(self.here_row(SHEET_PIECES, self.piece("望春風"))["difficulty_level"], "中等")
        self.assertTrue(self.here.elsewhere.is_new)

    def test_it_can_be_changed_back_and_that_goes_to_google_too(self):
        self.type("望春風", "難度", "中等")
        self.look()
        self.here.put_back(self.here.elsewhere.on_sheet[0])
        self.assertEqual(self.taken(), [])
        self.jobs.advance(30)
        self.assertEqual(self.row_of(SHEET_PIECES, title="望春風")["difficulty_level"], "")
        self.assertEqual(self.shown_on_page("望春風", "難度"), "")
        self.here.undo()
        self.assertEqual(self.taken(), [("望春風", "難度", "空白", "中等")])
        self.jobs.advance(30)
        self.assertEqual(self.shown_on_page("望春風", "難度"), "中等")
        self.assertEqual(self.here.status.kind, StatusKind.COMPLETE)

    def test_it_is_still_said_after_closing_until_it_was_seen(self):
        self.type("望春風", "難度", "中等")
        self.look()
        self.here.stop()
        again = self.computer()
        self.assertEqual(self.taken(again), [("望春風", "難度", "空白", "中等")])
        again.mark_seen()
        self.assertEqual((self.taken(again), again.elsewhere.is_new), ([], False))
        self.assertEqual(self.taken(self.computer()), [])


class TestTwoComputers(ElsewhereTestCase):
    """兩台電腦改到同一格"""

    def setUp(self):
        super().setUp()
        self.there = self.started("那台")
        self.there.mark_seen()
        self.id = self.piece("望春風")

    def both_change(self, **cells: str) -> None:
        """那台先改、送完，這台還沒看就也改了同一格"""
        for key, value in cells.items():
            self.edit(self.there, SHEET_PIECES, self.id, **{key: f"那台的{value}"})
        self.jobs.advance(30)
        for key, value in cells.items():
            self.edit(self.here, SHEET_PIECES, self.id, **{key: f"這台的{value}"})
        self.jobs.advance(30)

    def asked(self, core=None) -> list:
        """要選的每一處：曲名、哪一格、兩邊各是誰、什麼值、按鈕"""
        return [
            (said(each.title), said(each.what), [(said(side.who), said(side.value), said(side.button)) for side in each.options])
            for each in (core or self.here).elsewhere.to_choose
        ]

    def test_different_cells_both_count_and_nobody_is_asked(self):
        self.edit(self.there, SHEET_PIECES, self.id, genre="獨奏曲")
        self.jobs.advance(30)
        self.edit(self.here, SHEET_PIECES, self.id, notes="這台打的")
        self.jobs.advance(30)
        self.look(self.there)
        for core in (self.here, self.there):
            row = self.here_row(SHEET_PIECES, self.id, core)
            self.assertEqual((row["genre"], row["notes"]), ("獨奏曲", "這台打的"))
            self.assertEqual(core.elsewhere.to_choose, ())
            self.assertFalse(core.elsewhere.is_new)
        self.assertEqual([self.line(each) for each in self.here.elsewhere.on_computer], [("望春風", "曲種", "空白", "獨奏曲")])

    def test_both_sides_are_listed_with_who_and_when_and_neither_is_gone(self):
        self.both_change(notes="備註")
        self.assertEqual(self.asked(), [("望春風", "備註", [
            ("這台電腦", "這台的備註", "留著這個"), ("另一台電腦", "那台的備註", "改用這個"),
        ])])
        times = [side.at for side in self.here.elsewhere.to_choose[0].options]
        self.assertEqual([time[:16] for time in times], ["2026-12-11T19:32", "2026-12-11T19:32"])
        self.assertLess(times[1], times[0])
        self.assertEqual(self.here_row(SHEET_PIECES, self.id)["notes"], "這台的備註")
        self.assertEqual(self.row_of(SHEET_PIECES, id=self.id)["notes"], "那台的備註")
        self.assertEqual((self.here.status.kind, self.here.status.to_choose), (StatusKind.UNDECIDED, 1))

    def test_who_and_when_stay_those_of_the_cell_when_another_cell_changes_later(self):
        self.both_change(notes="備註")
        first = self.here.elsewhere.to_choose[0]
        self.here.mark_seen()
        self.jobs.advance(600)
        self.type("望春風", "難度", "中等")
        self.look()
        self.assertEqual(self.here.elsewhere.to_choose[0].options, first.options)
        self.assertEqual(self.here.elsewhere.new_to_choose, (), "同一處不再說一次")

    def test_whichever_is_chosen_is_the_same_everywhere(self):
        for option, kept in ((0, "這台的備註"), (1, "那台的備註")):
            with self.subTest(kept=kept):
                self.both_change(notes="備註")
                self.assertTrue(self.here.choose(self.here.elsewhere.to_choose[0], option))
                self.assertEqual(self.asked(), [])
                self.assertEqual(self.here_row(SHEET_PIECES, self.id)["notes"], kept)
                self.jobs.advance(30)
                self.look(self.there)
                self.assertEqual(self.row_of(SHEET_PIECES, id=self.id)["notes"], kept)
                self.assertEqual(self.here_row(SHEET_PIECES, self.id, self.there)["notes"], kept)
                self.assertEqual((self.here.status.kind, self.here.status.unsent), (StatusKind.COMPLETE, 0))
                self.edit(self.here, SHEET_PIECES, self.id, notes="")
                self.jobs.advance(30)
                self.look(self.there)

    def test_undoing_a_choice_asks_again_even_after_it_was_sent(self):
        for option in (0, 1):
            for wait in (0, 30):
                with self.subTest(option=option, wait=wait):
                    self.both_change(notes=f"備註{option}{wait}")
                    asked = self.asked()
                    self.here.choose(self.here.elsewhere.to_choose[0], option)
                    chosen = self.here_row(SHEET_PIECES, self.id)["notes"]
                    self.jobs.advance(wait)
                    self.here.undo()
                    self.assertEqual(self.asked(), asked)
                    self.jobs.advance(30)
                    self.assertEqual(self.asked(), asked)
                    self.assertEqual(self.here_row(SHEET_PIECES, self.id)["notes"], f"這台的備註{option}{wait}")
                    self.here.stop()
                    self.here = self.started()
                    self.assertEqual(self.asked(), asked)
                    self.here.redo()
                    self.assertEqual(self.asked(), [])
                    self.assertEqual(self.here_row(SHEET_PIECES, self.id)["notes"], chosen)
                    self.here.undo()
                    self.here.choose(self.here.elsewhere.to_choose[0], 1 - option)
                    self.jobs.advance(30)
                    other = self.row_of(SHEET_PIECES, id=self.id)["notes"]
                    self.assertEqual({chosen, other}, {f"這台的備註{option}{wait}", f"那台的備註{option}{wait}"})
                    self.look(self.there)
                    self.assertEqual(self.here_row(SHEET_PIECES, self.id, self.there)["notes"], other)
                    self.assertEqual(self.here.status.kind, StatusKind.COMPLETE)

    def test_undoing_the_change_that_clashed_counts_at_once(self):
        self.both_change(notes="備註")
        self.here.undo()
        self.assertEqual((self.asked(), self.here.status.to_choose), ([], 0))
        self.jobs.advance(30)
        self.assertEqual(self.here_row(SHEET_PIECES, self.id)["notes"], "那台的備註")
        self.assertEqual(self.here.status.kind, StatusKind.COMPLETE)

    def test_seen_ones_are_not_said_again_and_stay_until_chosen(self):
        self.both_change(notes="備註")
        self.assertTrue(self.here.elsewhere.is_new)
        self.here.mark_seen()
        self.assertFalse(self.here.elsewhere.is_new)
        self.look()
        self.here.stop()
        self.here = self.started()
        self.assertFalse(self.here.elsewhere.is_new)
        self.assertEqual((len(self.asked()), self.here.status.to_choose), (1, 1))
        self.edit(self.there, SHEET_PIECES, self.id, notes="那台又改了")
        self.jobs.advance(30)
        self.look()
        self.assertTrue(self.here.elsewhere.is_new, "別處又改了，跟看過的不是同一回事")

    def test_a_piece_deleted_there_and_changed_here_is_one_question(self):
        self.remove(self.there, *((sheet, row["id"]) for sheet, row in reversed(self.whole_piece(self.there, self.id))))
        self.jobs.advance(30)
        self.edit(self.here, SHEET_PIECES, self.id, notes="這台打的")
        self.jobs.advance(30)
        self.assertEqual([(title, what, [side[1] for side in sides]) for title, what, sides in self.asked()], [
            ("望春風", "整首", ["還在", "刪掉了"]),
        ])
        voices = len(self.here.view.piece(self.id).voices)
        self.here.choose(self.here.elsewhere.to_choose[0], 1)
        self.assertIsNone(self.here.view.piece(self.id))
        self.here.undo()
        self.assertEqual(len(self.here.view.piece(self.id).voices), voices)
        self.here.choose(self.here.elsewhere.to_choose[0], 0)
        self.jobs.advance(30)
        self.look(self.there)
        self.assertEqual(len(self.there.view.piece(self.id).voices), voices)
        self.assertEqual(self.here_row(SHEET_PIECES, self.id, self.there)["notes"], "這台打的")
        self.assert_same_as_google(self.here)

    def test_an_order_both_changed_is_one_question_with_the_voices_in_order(self):
        titled = [f"0{number}-月兒高-{voice}.pdf" for number, voice in enumerate(("梆笛", "曲笛", "新笛"), start=1)]
        piece = self.import_into(self.here, self.folder("月兒高", *titled))
        self.jobs.advance(60)
        self.look(self.there)
        first, _second, last = self.here.view.piece(piece).voices
        self.there.move_voice(last.part_id, "", last.section)
        self.jobs.advance(30)
        self.here.move_voice(first.part_id, last.part_id, last.section)
        self.jobs.advance(30)
        self.assertEqual([(title, what, [side[1] for side in sides]) for title, what, sides in self.asked()], [
            ("月兒高", "樂器表的順序", ["曲笛、新笛、梆笛", "新笛、梆笛、曲笛"]),
        ])
        self.here.choose(self.here.elsewhere.to_choose[0], 1)
        self.assertEqual([row.name for row in self.here.view.piece(piece).voices], ["新笛", "梆笛", "曲笛"])
        self.here.undo()
        self.here.choose(self.here.elsewhere.to_choose[0], 0)
        self.jobs.advance(30)
        self.look(self.there)
        self.assertEqual([row.name for row in self.there.view.piece(piece).voices], ["曲笛", "新笛", "梆笛"])
        self.assertEqual(self.here.status.kind, StatusKind.COMPLETE)


class TestLookingNowAndThen(ElsewhereTestCase):
    """多久看一次別處有沒有改（decisions 第 11 條）"""

    def setUp(self):
        super().setUp()
        self.here.watch()
        self.jobs.advance(1)  # 打開之後已經過了一分鐘，馬上看一次

    def requests_in(self, seconds: float) -> int:
        """過這麼久，問了 Google 幾次"""
        before = self.google.requests
        self.jobs.advance(seconds)
        return self.google.requests - before

    def test_it_looks_once_a_minute_with_one_request(self):
        self.assertEqual(self.requests_in(58), 0)
        self.assertEqual(self.requests_in(1), 1)
        self.jobs.advance(660)  # 打開時寫過，十分鐘後整份再讀一次
        self.assertEqual(self.requests_in(600), 10)

    def test_what_changed_comes_in_by_itself(self):
        self.type("望春風", "難度", "中等")
        self.jobs.advance(60)
        self.assertEqual(self.taken(), [("望春風", "難度", "空白", "中等")])

    def test_coming_back_to_the_window_looks_at_once_but_not_every_time(self):
        self.jobs.advance(20)
        self.type("望春風", "難度", "中等")
        self.here.look_if_due()
        self.jobs.finish()
        self.assertEqual(self.taken(), [("望春風", "難度", "空白", "中等")])
        requests = self.google.requests
        for _time in range(20):
            self.here.look_if_due()
            self.jobs.finish()
        self.assertEqual(self.google.requests, requests)

    def test_being_connected_again_looks_at_once(self):
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=50)
        self.jobs.advance(60)
        self.assertEqual(self.here.status.kind, StatusKind.OFFLINE)
        self.type("望春風", "難度", "中等")
        self.google.stop_failing()
        self.jobs.advance(30)
        self.assertEqual(self.taken(), [("望春風", "難度", "空白", "中等")])

    def test_a_download_that_was_cut_off_looks_again_too(self):
        self.here.stop()
        there = self.started("那台")
        self.import_into(there, self.folder("月兒高", "01-月兒高-柳琴.pdf"))
        self.jobs.advance(120)
        there.stop()
        self.here = self.computer()
        self.here.start()
        self.until(self.here, StatusKind.DOWNLOADING)
        self.google.fail_next(CatalogErrorKind.OFFLINE)
        self.type("望春風", "難度", "中等")
        self.jobs.advance(5)
        self.assertEqual(self.taken(), [("望春風", "難度", "空白", "中等")])

    def test_what_this_computer_sent_is_not_read_again(self):
        self.edit(self.here, SHEET_PIECES, self.piece("望春風"), notes="這台打的")
        self.jobs.advance(10)
        reads = self.google.sheets_requests
        self.jobs.advance(300)
        self.assertEqual(self.google.sheets_requests, reads)

    def test_what_was_typed_while_it_was_sending_is_seen_within_ten_minutes(self):
        """讀與寫之間人在網頁上打的，送出的那一次沒有讀到，修改時間卻已經算進去了"""
        self.edit(self.here, SHEET_PIECES, self.piece("望春風"), notes="這台打的")
        changes = iter([lambda: self.type("花好月圓", "難度", "中等", SHEET_OVERVIEW, "人民音樂版")])
        self.sheets.before_each_write(lambda: next(changes, lambda: None)())
        self.jobs.advance(10)
        self.assertEqual(self.taken(), [])
        self.jobs.advance(11 * 60)
        self.assertEqual([each[:2] for each in self.taken()], [("花好月圓", "難度")])

    def test_an_hour_of_changes_stays_far_below_the_limit(self):
        """每分鐘讀 60 次、寫 60 次；一直改的時候大約各 12 次、6 次，加上別台電腦也一樣"""
        there = self.started("那台")
        there.watch()
        most = 0
        for number in range(60):
            before = self.google.sheets_requests
            for core, key in ((self.here, "notes"), (there, "genre")):
                self.edit(core, SHEET_PIECES, self.piece("望春風"), **{key: f"{number}"})
            for _part in range(6):
                self.jobs.advance(10)
                self.edit(self.here, SHEET_PIECES, self.piece("花好月圓"), notes=f"{number}-{_part}")
            most = max(most, self.google.sheets_requests - before)
        self.assertLess(most, 60)

    def test_stopping_stops_looking(self):
        self.here.stop()
        self.assertEqual(self.requests_in(600), 0)


class TestAwayForDays(ElsewhereTestCase):
    """好幾天沒開的電腦再打開"""

    def test_what_both_changed_meanwhile_is_there(self):
        there = self.started("那台")
        moon, spring = self.piece("花好月圓"), self.piece("望春風")
        self.here.stop()
        away = self.computer()                       # 打開了，沒有連上
        self.edit(away, SHEET_PIECES, spring, notes="這台離線打的")
        mine = self.import_into(away, self.folder("平湖秋月", "01-平湖秋月-梆笛.pdf"))
        away.stop()
        self.edit(there, SHEET_PIECES, moon, genre="合奏曲")
        theirs = self.import_into(there, self.folder("月兒高", "01-月兒高-琵琶.pdf"))
        self.jobs.advance(3 * 24 * 60 * 60)
        self.type("望春風", "難度", "中等")
        self.jobs.advance(4 * 24 * 60 * 60)
        self.here = self.started()
        self.look(there)
        for core in (self.here, there):
            self.assertEqual({entry.title for entry in core.view.pieces} & {"平湖秋月", "月兒高"}, {"平湖秋月", "月兒高"})
            row = self.here_row(SHEET_PIECES, spring, core)
            self.assertEqual((row["notes"], row["difficulty_level"]), ("這台離線打的", "中等"))
            self.assertEqual(self.here_row(SHEET_PIECES, moon, core)["genre"], "合奏曲")
            for piece in (mine, theirs):
                self.assertTrue(all(row.md5 and core.score_path(row.md5) for row in core.view.piece(piece).voices))
            self.assertEqual((core.status.kind, core.elsewhere.to_choose), (StatusKind.COMPLETE, ()))
            self.assert_same_as_google(core)
        self.assertEqual(self.taken(), [("望春風", "難度", "空白", "中等")])
        self.assertEqual(sorted(self.line(each)[:2] for each in self.here.elsewhere.on_computer), [
            ("月兒高", "新增了這一首"), ("花好月圓", "曲種"),
        ])


class TestRowsOnThePages(ElsewhereTestCase):
    """在試算表上刪掉、清空、加一列"""

    def asked(self) -> list:
        """要選的每一處：曲名、哪一格、怎麼了、有哪些選擇"""
        return [
            (said(each.title), said(each.what), said(each.why), [said(side.button) for side in each.options])
            for each in self.here.elsewhere.to_choose
        ]

    def remove_row(self, title: str, page: str = SHEET_OVERVIEW, *texts: str) -> None:
        """人在頁上刪掉一列"""
        self.sheets.remove_row(page, self.number(title, page, *texts))
        self.touch()

    def test_a_deleted_row_is_not_deleted_from_the_library(self):
        piece = self.piece("望春風")
        self.remove_row("望春風")
        self.look()
        self.assertEqual(self.asked(), [("望春風", "", "試算表的「曲目總覽」少了這一列", ["放回", "從譜庫移除"])])
        self.assertIsNotNone(self.here.view.piece(piece))
        self.assertTrue(self.row_of(SHEET_PIECES, title="望春風"))
        self.assertEqual((self.here.status.kind, self.here.status.to_choose), (StatusKind.UNDECIDED, 1))

    def test_putting_it_back_writes_the_row_again(self):
        self.remove_row("望春風")
        self.look()
        self.here.choose(self.here.elsewhere.to_choose[0], 0)
        self.assertEqual(self.asked(), [])
        self.jobs.advance(5)
        self.assertTrue(self.number("望春風"))
        self.look()
        self.assertEqual((self.asked(), self.here.status.kind), ([], StatusKind.COMPLETE))

    def test_removing_it_can_be_undone(self):
        piece = self.piece("望春風")
        self.remove_row("望春風")
        self.look()
        self.assertTrue(self.here.choose(self.here.elsewhere.to_choose[0], 1))
        self.assertIsNone(self.here.view.piece(piece))
        self.assertEqual(self.asked(), [])
        self.jobs.advance(30)
        self.assertEqual([row for row in self.rows_of(SHEET_PIECES) if row["title"] == "望春風"], [])
        self.here.undo()
        self.jobs.advance(30)
        self.assertIsNotNone(self.here.view.piece(piece))
        self.assertTrue(self.number("望春風"))
        self.assertEqual((self.asked(), self.here.status.kind), ([], StatusKind.COMPLETE))
        self.assert_same_as_google(self.here)

    def test_removing_it_keeps_the_performances_and_throws_its_files_away(self):
        """跟「刪除這首」一樣：演出是紀錄，留著並記下曲名；Drive 上的檔進垃圾桶"""
        piece = self.piece("望春風")
        edition = next(row["id"] for row in self.rows_of(SHEET_EDITIONS) if row["piece_id"] == piece)
        files = {row["drive_file_id"] for row in self.rows_of(SHEET_PARTS) if row["edition_id"] == edition} - {""}
        performance = self.here._change(lambda edits: edits.add(SHEET_PERFORMANCES, {"piece_id": piece, "edition_id": edition}))
        self.jobs.advance(30)
        self.remove_row("望春風")
        self.look()
        item = self.here.elsewhere.to_choose[0]
        told = written(item.options[1].value)
        self.assertIn("演出的紀錄留著", told)
        self.assertIn("垃圾桶", told)
        self.assertNotIn("Drive 上的檔不動", told)
        self.assertTrue(self.here.choose(item, 1))
        self.jobs.advance(60)
        self.assertEqual(self.row_of(SHEET_PERFORMANCES, id=performance)["piece_title"], "望春風")
        self.assertTrue(files)
        self.assertTrue(all(self.google.drive.is_trashed(file_id) for file_id in files))
        self.assertEqual([entry.name for entry in self.here.thrown], ["望春風"])

    def test_one_still_on_huaxia_is_not_removed(self):
        piece = self.piece("望春風")
        self.here._change(lambda edits: edits.add(SHEET_PERFORMANCES, {
            "piece_id": piece, "performance_date": "2026/12/20", "huaxia_piece_id": "9f2c",
        }))
        self.jobs.advance(30)
        self.remove_row("望春風")
        self.look()
        with self.assertRaises(OnHuaXia):
            self.here.choose(self.here.elsewhere.to_choose[0], 1)
        self.assertIsNotNone(self.here.view.piece(piece))
        self.assertEqual(len(self.asked()), 1, "還在等人選")

    def test_a_voice_with_a_score_is_asked_about_too_uploaded_or_not(self):
        piece = self.import_into(self.here, self.folder("月兒高", "01-月兒高-柳琴.pdf", "02-月兒高-古箏.pdf"))
        self.google.drive.fail_upload(1, CatalogErrorKind.OTHER)
        self.jobs.advance(120)
        for voice in ("柳琴", "古箏"):
            with self.subTest(voice=voice):
                self.remove_row("月兒高", SHEET_PARTS_PAGE, voice)
                self.look()
                self.assertEqual([each[:2] for each in self.asked()], [("月兒高", voice)])
                self.here.choose(self.here.elsewhere.to_choose[0], 1)
                self.assertNotIn(voice, [row.name for row in self.here.view.piece(piece).voices])
                self.jobs.advance(30)
                self.assertNotIn(voice, [row["instrument_name"] for row in self.rows_of(SHEET_PARTS)])
                self.assertEqual(self.asked(), [])
                self.here.undo()
                self.jobs.advance(60)
                self.assertIn(voice, [row.name for row in self.here.view.piece(piece).voices])
                self.assertTrue(self.number("月兒高", SHEET_PARTS_PAGE, voice))

    def test_an_added_piece_is_one_line_and_can_be_changed_back(self):
        self.sheets.type_cells(SHEET_OVERVIEW, 曲名="月兒高", 作曲家="佚名", 難度="困難")
        self.touch()
        self.look()
        self.assertEqual(self.taken(), [("月兒高", "新增了這一首", "", "")])
        self.here.put_back(self.here.elsewhere.on_sheet[0])
        self.jobs.advance(30)
        self.assertNotIn("月兒高", [entry.title for entry in self.here.view.pieces])
        self.assertEqual([row for row in self.rows_of(SHEET_PIECES) if row["title"] == "月兒高"], [])
        self.assertEqual((self.taken(), self.here.status.kind), ([], StatusKind.COMPLETE))


    def test_two_rows_of_one_piece_typed_differently_show_both_values(self):
        self.type("花好月圓", "難度", "中等", SHEET_OVERVIEW, "人民音樂版")
        self.type("花好月圓", "難度", "困難", SHEET_OVERVIEW, "社團製譜")
        self.look()
        item = self.here.elsewhere.to_choose[0]
        self.assertEqual((said(item.title), item.what), ("花好月圓", "難度"))
        self.assertEqual([(said(side.who), said(side.value)) for side in item.options], [("人民音樂版", "中等"), ("社團製譜", "困難")])
        self.here.choose(item, 1)
        self.jobs.advance(5)
        self.assertEqual(self.taken(), [("花好月圓", "難度", "3", "困難")])
        self.assertEqual(self.shown_on_page("花好月圓", "難度", SHEET_OVERVIEW, "人民音樂版"), "困難")


class TestNotUnderstood(ElsewhereTestCase):
    """看不懂、沒有收進來的"""

    def unread(self) -> list:
        """每一格：曲名、哪一格、打了什麼、現在的"""
        return [(said(each.title), said(each.what), each.typed, each.kept) for each in self.here.elsewhere.new_unread]

    def test_it_stays_where_it_was_typed_and_the_library_keeps_its_own(self):
        self.type("望春風", "時長", "十來分鐘")
        self.look()
        self.assertEqual(self.unread(), [("望春風", "時長", "十來分鐘", "")])
        self.assertEqual(self.shown_on_page("望春風", "時長"), "十來分鐘")
        self.assertEqual(self.taken(), [])
        self.here.mark_seen()
        self.look()
        self.assertEqual((self.unread(), self.here.elsewhere.is_new), ([], False))
        self.assertIn("十來分鐘", [each.typed for each in self.here.elsewhere.unread])

    def test_typing_it_again_here_takes_it_in(self):
        self.type("望春風", "時長", "十來分鐘")
        self.look()
        self.here.retype(self.here.elsewhere.new_unread[0], "10:30")
        self.assertEqual(self.unread(), [])
        self.jobs.advance(30)
        self.assertEqual(self.shown_on_page("望春風", "時長"), "10:30")
        self.assertEqual(self.taken(), [("望春風", "時長", "空白", "10:30")])
        self.assertEqual((self.unread(), self.here.status.kind), ([], StatusKind.COMPLETE))

    def test_it_works_on_every_page(self):
        for page, column, texts, typed, text, shown in (
            (SHEET_PARTS_PAGE, "人數", ("梆笛",), "兩三個", "2-3", "2-3"), (SHEET_PERFORMANCES_PAGE, "日期", (), "下個月", "2026-12-11", "2026"),
        ):
            with self.subTest(page=page):
                self.type("望春風", column, typed, page, *texts)
                self.look()
                item = next(each for each in self.here.elsewhere.new_unread if each.typed == typed)
                self.here.retype(item, text)
                self.jobs.advance(30)
                self.assertNotIn(typed, [each.typed for each in self.here.elsewhere.unread])
                self.assertIn(shown, self.shown_on_page("望春風", column, page, *texts))
                self.assertEqual(self.here.status.kind, StatusKind.COMPLETE)

    def test_typing_something_else_not_understood_is_listed_again(self):
        self.type("望春風", "時長", "十來分鐘")
        self.look()
        self.here.retype(self.here.elsewhere.new_unread[0], "很久")
        self.jobs.advance(30)
        self.assertEqual(self.unread(), [("望春風", "時長", "很久", "")])

    def test_changing_that_cell_in_the_program_replaces_what_was_typed(self):
        self.type("望春風", "人數", "兩三個", SHEET_PARTS_PAGE, "梆笛")
        self.look()
        self.assertEqual(self.unread(), [("望春風", "梆笛的人數", "兩三個", "")])
        part = next(row for row in self.here.view.piece(self.piece("望春風")).voices if row.name == "梆笛")
        self.here.set_headcount(part.part_id, Headcount(2, 3))
        self.jobs.advance(30)
        self.assertEqual(self.unread(), [])
        self.assertEqual(self.shown_on_page("望春風", "人數", SHEET_PARTS_PAGE, "梆笛"), "2-3")


class TestTypedOnWhatIsGone(ElsewhereTestCase):
    """打在這台電腦已經刪掉、還沒送出去的那一筆上：頁上接著就沒有了，要說得出來"""

    def test_it_is_said_until_it_was_seen_even_when_the_answer_was_lost(self):
        for applied in (None, True):
            with self.subTest(applied=applied):
                piece = self.import_into(self.here, self.folder(f"月兒高{applied}", "01-月兒高-柳琴.pdf"))
                title = self.here.view.piece(piece).title
                self.jobs.advance(120)
                self.here.mark_seen()
                self.type(title, "時長", "很久很久")
                self.remove(self.here, *((sheet, row["id"]) for sheet, row in reversed(self.whole_piece(self.here, piece))))
                if applied:
                    self.google.fail_at(self.google.requests + 3, CatalogErrorKind.OFFLINE, applied=True)
                self.jobs.advance(60)
                self.here.stop()
                self.here = self.started()
                said_gone = [(each.title, each.typed) for each in self.here.elsewhere.unread if each.source is None]
                self.assertEqual(said_gone, [(title, "很久很久")])
                self.assertTrue(self.here.elsewhere.is_new)
                self.here.mark_seen()
                self.assertFalse([each for each in self.here.elsewhere.unread if each.source is None])


class TestHowItIsListed(ElsewhereTestCase):
    """收進來的照人想的一件事列一項，不是一列一項"""

    def setUp(self):
        super().setUp()
        self.there = self.started("那台")
        titled = [f"{number:02}-月兒高-{voice}.pdf" for number, voice in enumerate(
            ("梆笛", "曲笛", "新笛", "柳琴", "琵琶", "中阮", "二胡", "中胡"), start=1,
        )]
        self.moon = self.import_into(self.here, self.folder("月兒高", *titled))
        self.jobs.advance(120)
        self.look(self.there)
        self.there.mark_seen()

    def listed(self) -> list:
        """別台電腦改的每一項"""
        self.jobs.advance(30)
        self.look()
        return [self.line(each) for each in self.here.elsewhere.on_computer]

    def voices(self, core=None) -> list:
        """月兒高的樂器表"""
        return list((core or self.here).view.piece(self.moon).voices)

    def put_back_everything(self) -> None:
        """全部改回去，兩台跟 Google 又一樣"""
        while self.here.elsewhere.on_computer:
            self.assertTrue(self.here.put_back(self.here.elsewhere.on_computer[0]).is_changed)
        self.jobs.advance(60)
        self.look(self.there)
        self.assertEqual(self.here.status.kind, StatusKind.COMPLETE)
        self.assert_same_as_google(self.here)
        self.assert_same_as_google(self.there)

    def test_a_whole_piece_is_one_line_added_or_deleted(self):
        self.import_into(self.there, self.folder("平湖秋月", "01-平湖秋月-高胡.pdf", "02-平湖秋月-揚琴.pdf"))
        spring = self.piece("望春風")
        self.remove(self.there, *((sheet, row["id"]) for sheet, row in reversed(self.whole_piece(self.there, spring))))
        self.assertEqual(sorted(self.listed()), [("平湖秋月", "新增了這一首", "", ""), ("望春風", "刪掉了這一首", "", "")])
        self.put_back_everything()
        self.assertEqual({entry.title for entry in self.here.view.pieces} & {"平湖秋月", "望春風"}, {"望春風"})
        self.assertTrue(all(row.md5 and self.here.score_path(row.md5) for row in self.here.view.piece(spring).voices))

    def test_voices_added_and_deleted_are_one_line_each(self):
        before, first_four = [row.name for row in self.voices()], self.voices(self.there)[:4]
        for name in ("高音笙", "中音笙"):
            self.there.add_voice(self.moon, "", name)
        for row in first_four:
            self.there.remove_voice(row.part_id)
        self.assertEqual(sorted(self.listed()), [
            ("月兒高", "刪掉了聲部 梆笛、曲笛、新笛等 4 個", "", ""), ("月兒高", "新增了聲部 高音笙、中音笙", "", ""),
        ])
        self.put_back_everything()
        self.assertEqual([row.name for row in self.voices()], before)

    def test_a_new_order_is_one_line_with_both_orders(self):
        before = [row.name for row in self.voices()]
        first, _second, third = self.voices(self.there)[:3]
        self.there.move_voice(third.part_id, "", first.section)
        after = [row.name for row in self.voices(self.there)]
        self.assertEqual(self.listed(), [("月兒高", "樂器表的順序", "、".join(before), "、".join(after))])
        self.put_back_everything()
        self.assertEqual([row.name for row in self.voices()], before)

    def test_one_voice_says_which_and_many_become_one_line_that_opens(self):
        first = self.voices(self.there)[0]
        self.there.set_headcount(first.part_id, Headcount(2, 4))
        self.there.rename_voice(first.part_id, "高音梆笛")
        self.assertEqual(sorted(self.listed()), [
            ("月兒高", "高音梆笛的人數", "空白", "2-4"), ("月兒高", "高音梆笛的聲部", "梆笛", "高音梆笛"),
        ])
        for number, row in enumerate(self.voices(self.there)):
            self.there.set_headcount(row.part_id, Headcount(number + 1))
        lines = dict((line[1], line[2:]) for line in self.listed())
        self.assertEqual(lines["8 處的人數"], ("", ""))
        item = next(each for each in self.here.elsewhere.on_computer if each.parts)
        self.assertEqual([self.line(each)[1:] for each in item.parts][:2], [("高音梆笛的人數", "空白", "1"), ("曲笛的人數", "空白", "2")])
        self.here.put_back(item.parts[1])
        self.assertEqual(self.here.view.piece(self.moon).voices[1].headcount, Headcount())
        self.put_back_everything()

    def test_the_same_cell_of_many_pieces_is_one_line(self):
        titles = ("望春風", "四季", "將軍令", "月兒高")
        for title in titles:
            self.type(title, "難度", "中等")
        self.type("花好月圓", "難度", "中等", SHEET_OVERVIEW, "人民音樂版")
        self.look()
        self.assertEqual(self.taken(), [("5 首", "難度", "不一樣的", "中等")])
        item = self.here.elsewhere.on_sheet[0]
        self.assertEqual({said(each.title) for each in item.parts}, {*titles, "花好月圓"})
        self.assertEqual(self.here.elsewhere.changed_on_sheet, 5)
        before = {said(each.title): said(each.before).replace("空白", "") for each in item.parts}
        self.here.put_back(item)
        self.jobs.advance(30)
        rows = {row["title"]: row["difficulty_level"] for row in self.rows_of(SHEET_PIECES)}
        self.assertEqual({title: rows[title] for title in before}, before)
        self.here.undo()
        self.assertEqual(self.taken(), [("5 首", "難度", "不一樣的", "中等")])

    def test_a_performance_typed_in_the_spreadsheet(self):
        number = next(n for n, row in enumerate(self.sheets.rows(SHEET_PERFORMANCES_PAGE), start=1) if "望春風" in "".join(row))
        self.sheets.set_cell(SHEET_PERFORMANCES_PAGE, self.sheets.cell_of(SHEET_PERFORMANCES_PAGE, "場地", number), "中山堂")
        self.sheets.touch()
        self.look()
        (title, what, _before, after), = self.taken()
        self.assertEqual((title, after), ("望春風", "中山堂"))
        self.assertTrue(what.endswith("的場地"), what)

    def test_changed_again_later_is_left_alone(self):
        self.edit(self.there, SHEET_PIECES, self.moon, genre="合奏曲", notes="那台打的")
        self.listed()
        item = next(each for each in self.here.elsewhere.on_computer if said(each.what) == "曲種")
        self.edit(self.here, SHEET_PIECES, self.moon, genre="獨奏曲")
        self.assertFalse(self.here.put_back(item).is_changed)
        self.assertEqual([line[1] for line in self.listed()], ["備註"])


class TestAWholeSheetGone(ElsewhereTestCase):
    """有人刪掉整張程式用的工作表，舊版泠靈打開時補了一張空白的"""

    def wipe(self, sheet: str) -> int:
        """刪掉整張，補上空白的；回傳原本有幾列"""
        rows = len(self.rows_of(sheet))
        header = self.sheets.rows(sheet)[0]
        self.sheets.delete_tab(sheet)
        self.sheets.create_tab(sheet, [header])
        self.touch()
        return rows

    def asked(self) -> list:
        """要選的每一處"""
        return [(said(each.what), [said(side.button) for side in each.options]) for each in self.here.elsewhere.to_choose]

    def test_nothing_is_merged_until_chosen_whether_reading_or_sending(self):
        for reads in (True, False):
            with self.subTest(reads=reads):
                before = self.kept(self.here).rows[SHEET_PERFORMANCES]
                count = self.wipe(SHEET_PERFORMANCES)
                if not reads:
                    self.edit(self.here, SHEET_PIECES, self.piece("望春風"), notes="還沒看就送")
                self.look()
                self.assertEqual(self.asked(), [(f"一次少了 {count} 筆演出", ["放回去", "照 Google 的"])])
                self.assertEqual(self.kept(self.here).rows[SHEET_PERFORMANCES].keys(), before.keys())
                self.assertEqual((self.here.status.kind, self.rows_of(SHEET_PERFORMANCES)), (StatusKind.UNDECIDED, []))
                requests = self.google.requests
                self.jobs.advance(600)
                self.assertEqual(self.google.requests, requests, "等人選的時候不會一直送")
                self.here.choose(self.here.elsewhere.to_choose[0], 0)
                self.jobs.advance(60)
                self.assertEqual({row["id"] for row in self.rows_of(SHEET_PERFORMANCES)}, set(before))
                self.assertEqual((self.asked(), self.here.status.kind), ([], StatusKind.COMPLETE))
                self.assertEqual(self.row_of(SHEET_PIECES, title="望春風")["notes"], "" if reads else "還沒看就送")

    def test_putting_it_back_can_be_undone_before_and_after_it_was_sent(self):
        for wait in (0, 60):
            with self.subTest(wait=wait):
                before = self.kept(self.here).rows[SHEET_PERFORMANCES]
                self.wipe(SHEET_PERFORMANCES)
                self.look()
                asked = self.asked()
                self.here.choose(self.here.elsewhere.to_choose[0], 0)
                self.jobs.advance(wait)
                self.here.undo()
                self.assertEqual(self.asked(), asked)
                self.edit(self.here, SHEET_PIECES, self.piece("望春風"), notes=f"再問一次的時候打的{wait}")
                self.jobs.advance(60)
                self.assertEqual((self.asked(), len(self.rows_of(SHEET_PERFORMANCES))), (asked, len(before) if wait else 0))
                self.assertEqual(self.row_of(SHEET_PIECES, title="望春風")["notes"], f"再問一次的時候打的{wait}", "別的照樣送")
                self.here.choose(self.here.elsewhere.to_choose[0], 1)
                self.jobs.advance(60)
                self.assertEqual((self.rows_of(SHEET_PERFORMANCES), self.asked()), ([], []))
                self.here.undo()
                self.here.choose(self.here.elsewhere.to_choose[0], 0)
                self.jobs.advance(60)
                self.assertEqual({row["id"] for row in self.rows_of(SHEET_PERFORMANCES)}, set(before))
                self.assertEqual(self.here.status.kind, StatusKind.COMPLETE)

    def test_a_piece_deleted_while_it_asks_again_is_gone_with_everything_under_it(self):
        spring = self.piece("望春風")
        self.wipe(SHEET_EDITIONS)
        self.look()
        self.here.choose(self.here.elsewhere.to_choose[0], 0)
        self.jobs.advance(60)
        self.here.undo()
        (before, _buttons), = self.asked()
        whole = self.whole_piece(self.here, spring)
        self.remove(self.here, *((sheet, row["id"]) for sheet, row in reversed(whole)))
        self.jobs.advance(60)
        for sheet, row in whole:
            self.assertNotIn(row["id"], [each["id"] for each in self.rows_of(sheet)], sheet)
        (after, _buttons), = self.asked()
        self.assertEqual((before, after), ("一次少了 5 個版本", "一次少了 4 個版本"))

    def test_another_computer_that_puts_it_back_first_does_not_take_back_what_this_one_sent(self):
        there, spring, moon = self.started("那台"), self.piece("望春風"), self.piece("花好月圓")
        self.edit(self.here, SHEET_PIECES, spring, genre="這台送過的")
        self.edit(self.here, SHEET_PIECES, moon, notes="這台送過的")
        self.jobs.advance(10)
        self.wipe(SHEET_PIECES)
        self.edit(there, SHEET_PIECES, moon, notes="那台還沒送的")
        self.look(there)
        self.look()
        self.assertEqual((len(self.asked()), len(there.elsewhere.to_choose)), (1, 1))
        there.choose(there.elsewhere.to_choose[0], 0)
        self.jobs.advance(30)
        self.look()
        self.assertEqual([said(each.what) for each in self.here.elsewhere.to_choose], ["備註"], "分不出哪一邊新的才問")
        self.here.choose(self.here.elsewhere.to_choose[0], 1)
        self.jobs.advance(30)
        self.look(there)
        for core in (self.here, there):
            rows = self.kept(core).rows[SHEET_PIECES]
            self.assertEqual((rows[spring]["genre"], rows[moon]["notes"]), ("這台送過的", "那台還沒送的"))
            self.assert_same_as_google(core)

    def test_following_google_can_be_undone(self):
        before = self.kept(self.here).rows
        self.wipe(SHEET_PIECES)
        self.look()
        self.here.choose(self.here.elsewhere.to_choose[0], 1)
        self.assertEqual(self.here.view.pieces, ())
        self.jobs.advance(60)
        self.assertEqual((self.here.status.kind, self.rows_of(SHEET_PARTS)), (StatusKind.COMPLETE, []))
        self.here.undo()
        self.assertEqual(self.kept(self.here).rows[SHEET_PARTS].keys(), before[SHEET_PARTS].keys())
        self.assertEqual(len(self.asked()), 1)
        self.here.choose(self.here.elsewhere.to_choose[0], 0)
        self.jobs.advance(60)
        self.assertEqual({row["id"] for row in self.rows_of(SHEET_PIECES)}, set(before[SHEET_PIECES]))
        self.assertEqual({row["id"] for row in self.rows_of(SHEET_PARTS)}, set(before[SHEET_PARTS]))
        self.assertEqual(self.here.status.kind, StatusKind.COMPLETE)

    def test_many_rows_gone_at_once_are_asked_about_and_a_whole_piece_is_not(self):
        titled = [f"{number:02}-月兒高-{voice}.pdf" for number, voice in enumerate(
            (f"{name}{part}" for name in ("琵琶", "中阮", "二胡", "高胡", "中胡", "大提琴", "梆笛", "曲笛") for part in ("一", "二", "三")), start=1,
        )]
        there = self.started("那台")
        piece = self.import_into(there, self.folder("月兒高", *titled))
        self.jobs.advance(120)
        self.look()
        self.sheets._tabs[SHEET_PARTS] = [
            row for row in self.sheets._tabs[SHEET_PARTS] if "月兒高" not in "".join(map(str, row))
        ]
        self.touch()
        self.look()
        self.assertEqual([what for what, _buttons in self.asked()], [f"一次少了 {len(titled)} 個聲部"])
        self.here.choose(self.here.elsewhere.to_choose[0], 0)
        self.jobs.advance(60)
        self.remove(there, *((sheet, row["id"]) for sheet, row in reversed(self.whole_piece(there, piece))))
        self.jobs.advance(60)
        self.look()
        self.assertEqual(self.asked(), [])
        self.assertIsNone(self.here.view.piece(piece))


if __name__ == "__main__":
    unittest.main()
