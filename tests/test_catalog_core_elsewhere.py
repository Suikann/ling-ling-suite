# -*- coding: utf-8 -*-
"""
別處改的：試算表上改的、別台電腦改的收進來，改到同一格與判斷不了的讓人選（#212、ADR 0007、ADR 0009）
"""
import itertools
import os
import sys
import unittest
from dataclasses import replace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import (
    SHEET_CLUB_SETTINGS, SHEET_COMPOSERS, SHEET_DURATIONS, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_OVERVIEW, SHEET_PAGE_RECORD, SHEET_PARTS,
    SHEET_CONCERTS, SHEET_PARTS_PAGE, SHEET_PERFORMANCES, SHEET_PERFORMANCES_PAGE, SHEET_PIECES,
)
from core.catalog_elsewhere import Clash
from core.catalog_errors import CatalogErrorKind
from core.catalog_status import StatusKind
from core.concerts import Pick
from core.locale import Phrase, set_locale
from core.models import Headcount
from core.piece_info import InfoField
from core.score_edits import OnHuaXia
from core.score_moves import planned_moves
from services.catalog_core import Choosing
from services.catalog_sending import QUIET_SECONDS
from services.google_link import Remote
from tests.catalog_core_case import GoogleCoreTestCase
from tests.synthetic_pdfs import numbered_pdf

# 兩邊都放了總譜、要選一份時，兩邊各寫什麼
BOTH_SCORES = ["這台電腦放的譜", "別處放的譜"]
# 移除時，譜的檔會怎樣
TRASHED = "檔案進 Drive 垃圾桶，留 30 天"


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


    def test_what_came_in_after_it_was_shown_is_not_seen(self):
        self.type("望春風", "難度", "中等")
        self.look()
        shown = self.here.elsewhere
        self.type("望春風", "曲種", "獨奏曲")
        self.type("四季", "時長", "很久很久")
        self.look()
        self.here.mark_seen(shown)
        self.assertEqual(self.taken(), [("望春風", "曲種", "空白", "獨奏曲")])
        self.assertEqual([each.typed for each in self.here.elsewhere.new_unread], ["很久很久"])
        self.assertTrue(self.here.elsewhere.is_new)

    def test_what_is_said_after_changing_back_names_the_cell(self):
        self.type("四季", "難度", "中等")
        self.type("望春風", "人數", "2-3", SHEET_PARTS_PAGE, "梆笛")
        self.sheets.type_cells(SHEET_OVERVIEW, 曲名="月兒高", 作曲家="佚名")
        self.touch()
        self.look()
        self.assertEqual({said(each.back) for each in self.here.elsewhere.on_sheet}, {
            "「四季」的難度改回去了", "「望春風」梆笛的人數改回去了", "「月兒高」拿掉了",
        })

    def test_undoing_a_change_back_after_it_was_seen_shows_what_is_back(self):
        self.type("望春風", "難度", "中等")
        self.look()
        self.here.put_back(self.here.elsewhere.on_sheet[0])
        self.assertEqual(self.here.elsewhere.new_undone, ())
        self.here.mark_seen()
        self.here.undo()
        self.assertEqual(self.taken(), [])
        self.assertEqual([self.line(each) for each in self.here.elsewhere.new_undone], [("望春風", "難度", "空白", "中等")])
        self.assertFalse(self.here.elsewhere.is_new, "自己剛復原的不必在上方提示")
        for _time in range(3):
            self.here.mark_seen()
            self.assertEqual(self.here.elsewhere.new_undone, ())
        self.here.redo()
        self.here.undo()
        self.edit(self.here, SHEET_PIECES, self.piece("望春風"), notes="又改了別的")
        self.assertEqual(self.here.elsewhere.undone, ())

    def test_undoing_while_it_is_still_listed_does_not_list_it_twice(self):
        self.type("望春風", "難度", "中等")
        self.look()
        self.here.put_back(self.here.elsewhere.on_sheet[0])
        self.here.undo()
        self.assertEqual((len(self.taken()), self.here.elsewhere.undone), (1, ()))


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
                self.assertIs(self.here.choose(self.here.elsewhere.to_choose[0], option), Choosing.DONE)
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

    def test_the_library_says_which_side_is_in_use_and_where_the_clash_comes_from(self):
        self.both_change(notes="備註")
        item = self.here.elsewhere.to_choose[0]
        self.assertEqual(([side.is_in_use for side in item.options], item.clash), ([True, False], Clash.COMPUTERS))
        self.here.choose(item, 1)
        self.jobs.advance(30)
        self.here.stop()
        self.type("望春風", "難度", "中等")
        self.look(self.there)
        self.edit(self.here, SHEET_PIECES, self.id, difficulty_level="困難")
        self.here.start()
        self.jobs.advance(30)
        item = self.here.elsewhere.to_choose[0]
        self.assertEqual((item.clash, said(item.options[1].who)), (Clash.SHEET, "Google 試算表"))

    def test_when_the_row_was_changed_in_the_spreadsheet_too_it_does_not_guess_who(self):
        self.here.stop()
        self.edit(self.there, SHEET_PIECES, self.id, genre="那台的")
        self.jobs.advance(30)
        self.type("望春風", "難度", "頁上的")
        self.look(self.there)
        self.edit(self.here, SHEET_PIECES, self.id, genre="這台的")
        self.here.start()
        self.jobs.advance(30)
        self.assertEqual([sides[1][:2] for _title, _what, sides in self.asked()], [("別處", "那台的")])
        self.assertIs(self.here.elsewhere.to_choose[0].clash, Clash.SOMEWHERE)
        self.here.stop()
        again = self.started()
        self.assertEqual(said(again.elsewhere.to_choose[0].options[1].who), "別處")

    def test_the_place_stays_the_same_when_the_other_side_changes_again(self):
        self.both_change(notes="備註")
        first = self.here.elsewhere.to_choose[0]
        self.edit(self.there, SHEET_PIECES, self.id, notes="那台又改了")
        self.jobs.advance(30)
        self.look()
        second = self.here.elsewhere.to_choose[0]
        self.assertEqual(first.place, second.place)
        self.assertNotEqual(first.key, second.key)

    def test_a_piece_deleted_here_and_changed_there_says_what_changed_and_what_choosing_does(self):
        self.edit(self.there, SHEET_PIECES, self.id, notes="那台打的", genre="獨奏曲")
        self.jobs.advance(30)
        self.remove(self.here, *((sheet, row["id"]) for sheet, row in reversed(self.whole_piece(self.here, self.id))))
        self.jobs.advance(30)
        self.assertEqual([[side[1] for side in sides] for _title, _what, sides in self.asked()], [
            ["刪掉了", "還在，曲種改成「獨奏曲」、備註改成「那台打的」"],
        ])
        self.assertEqual([[said(note) for note in side.notes] for side in self.here.elsewhere.to_choose[0].options], [
            ["Google 上的也拿掉，連同 2 個聲部、3 份譜"], ["拿回這台電腦，連同 2 個聲部、3 份譜"],
        ])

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
            ("望春風", "整首", ["還在，備註改成「這台打的」", "刪掉了"]),
        ])
        self.assertEqual([[said(note) for note in side.notes] for side in self.here.elsewhere.to_choose[0].options], [
            ["留著，也傳到 Google"], ["這台電腦的也拿掉，連同 2 個聲部、3 份譜"],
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

    def edition_deleted_here_and_made_a_movement_there(self) -> tuple:
        """這台刪了一個版本，那台把整首改成一個樂章，等這台選；（版本，那個樂章，版本裡的分譜）"""
        edition_id, = (row["id"] for row in self.rows_of(SHEET_EDITIONS) if row["piece_id"] == self.id)
        part_ids = {row["id"] for row in self.rows_of(SHEET_PARTS) if row["edition_id"] == edition_id}
        self.here._change(lambda edits: edits.add(SHEET_EDITIONS, {"piece_id": self.id, "edition_label": "手抄譜"}))
        self.jobs.advance(30)
        self.look(self.there)
        self.there.set_info(self.id, "", edition_id, InfoField.MOVEMENT, "水鄉綠野")
        self.there.send_now()
        self.here.remove_edition(edition_id)
        self.jobs.advance(30)
        self.look()
        movement, = self.here.view.piece(self.id).places
        return edition_id, movement.id, part_ids

    def check_everywhere(self, movement_id: str, part_ids: set, has_movement: bool) -> None:
        """都送完、都看過之後，兩台與 Google 都一樣：分譜都在，在那個樂章裡或算整首的"""
        for _again in range(2):
            self.jobs.advance(60)
            self.look(self.there)
            self.look()
        for core in (self.here, self.there):
            rows = self.kept(core).rows
            self.assertEqual(movement_id in rows[SHEET_MOVEMENTS], has_movement)
            self.assertLessEqual(part_ids, rows[SHEET_PARTS].keys(), "分譜不見了")
            self.assertEqual({rows[SHEET_PARTS][each]["movement_id"] for each in part_ids}, {movement_id if has_movement else ""})
            self.assertEqual((core.status.kind, core.elsewhere.to_choose), (StatusKind.COMPLETE, ()))
            self.assert_same_as_google(core)

    def test_an_edition_taken_from_there_comes_with_the_movement_deleted_here(self):
        """還沒選版本，這台又把那台改成的樂章刪掉、改回整首，再選用那台的版本：聲部還在那個樂章裡，不會默默移出來。選之前又比對過
        沒有都一樣，只問一處，寫著會拿回什麼"""
        for wait, removes in itertools.product((0, 60), (True, False)):
            with self.subTest(wait=wait, removes=removes):
                self.doCleanups()
                self.setUp()
                _edition_id, movement_id, part_ids = self.edition_deleted_here_and_made_a_movement_there()
                if removes:
                    self.here.remove_movement(movement_id)
                else:
                    self.here.set_info(self.id, movement_id, "", InfoField.MOVEMENT, "")
                self.jobs.advance(wait)
                item, = self.here.elsewhere.to_choose
                self.assertEqual([said(note) for note in item.options[1].notes], ["拿回這台電腦，連同 1 個樂章、2 個聲部、3 份譜"])
                self.here.choose(item, 1)
                self.assertEqual(self.asked(), [])
                self.check_everywhere(movement_id, part_ids, has_movement=True)
                self.here.undo()
                self.assertNotIn(movement_id, self.kept(self.here).rows[SHEET_MOVEMENTS], "一步復原")

    def test_an_edition_and_its_movement_both_deleted_here_go_together(self):
        """版本與樂章都是這台刪的，選了照樣刪掉：兩個都從 Google 上刪掉，不會又問一次"""
        edition_id, movement_id, part_ids = self.edition_deleted_here_and_made_a_movement_there()
        self.here.remove_movement(movement_id)
        self.jobs.advance(60)
        item, = self.here.elsewhere.to_choose
        self.assertEqual([said(note) for note in item.options[0].notes], ["Google 上的也拿掉，連同 1 個樂章、2 個聲部、3 份譜"])
        self.here.choose(item, 0)
        for _again in range(2):
            self.jobs.advance(60)
            self.look()
            self.look(self.there)
        for core in (self.here, self.there):
            rows = self.kept(core).rows
            gone = {SHEET_EDITIONS: {edition_id}, SHEET_MOVEMENTS: {movement_id}, SHEET_PARTS: part_ids}
            self.assertEqual({sheet: ids & rows[sheet].keys() for sheet, ids in gone.items()}, dict.fromkeys(gone, set()))
            self.assertEqual((core.status.kind, core.elsewhere.to_choose), (StatusKind.COMPLETE, ()))
            self.assert_same_as_google(core)

    def test_what_was_asked_about_and_then_deleted_here_too_is_no_longer_asked(self):
        """那台刪了版本與樂章、這台改過裡面的聲部，還沒選，這台自己也刪掉那個版本：兩邊都沒有了，不再問，頁也開得起來"""
        edition_id = self.here.view.piece(self.id).edition_id
        self.here._change(lambda edits: edits.add(SHEET_EDITIONS, {"piece_id": self.id, "edition_label": "手抄譜"}))
        self.here.set_info(self.id, "", edition_id, InfoField.MOVEMENT, "水鄉綠野")
        self.jobs.advance(30)
        self.look(self.there)
        movement_id = self.there.view.piece(self.id).places[0].id
        part_id = next(row["id"] for row in self.rows_of(SHEET_PARTS) if row["movement_id"] == movement_id and row["instrument_name"])
        self.there.remove_edition(edition_id)
        self.there.remove_movement(movement_id)
        self.there.send_now()
        self.here.set_headcount(part_id, Headcount(3))
        self.jobs.advance(30)
        self.look()
        self.assertEqual(len(self.here.elsewhere.to_choose), 1)
        self.here.remove_edition(edition_id)
        self.assertEqual(self.asked(), [])
        for _again in range(2):
            self.jobs.advance(60)
            self.look(self.there)
            self.look()
        for core in (self.here, self.there):
            rows = self.kept(core).rows
            self.assertEqual((edition_id in rows[SHEET_EDITIONS], movement_id in rows[SHEET_MOVEMENTS], part_id in rows[SHEET_PARTS]), (False,) * 3)
            self.assertEqual((core.status.kind, core.elsewhere.to_choose), (StatusKind.COMPLETE, ()))
            self.assert_same_as_google(core)

    def test_a_movement_made_whole_again_while_a_voice_in_it_changed_there_asks_nothing(self):
        """一台把唯一的樂章改回整首，另一台改了裡面一個聲部：聲部已經移出那個樂章，兩邊改的是不同的事，不問，兩個都留著"""
        for here_first in (True, False):
            with self.subTest(here_first=here_first):
                self.doCleanups()
                self.setUp()
                self.here.set_info(self.id, "", self.here.view.piece(self.id).edition_id, InfoField.MOVEMENT, "水鄉綠野")
                self.jobs.advance(30)
                self.look(self.there)
                movement, = self.here.view.piece(self.id).places
                part_ids = {row["id"] for row in self.rows_of(SHEET_PARTS) if row["movement_id"] == movement.id}
                part_id = self.there.view.piece(self.id).voices[0].part_id
                self.there.set_headcount(part_id, Headcount(3))
                self.here.set_info(self.id, movement.id, "", InfoField.MOVEMENT, "")
                for core in (self.here, self.there) if here_first else (self.there, self.here):
                    core.send_now()
                    self.jobs.advance(30)
                    self.assertEqual((self.asked(self.here), self.asked(self.there)), ([], []))
                self.check_everywhere(movement.id, part_ids, has_movement=False)
                for core in (self.here, self.there):
                    self.assertEqual(self.here_row(SHEET_PARTS, part_id, core)["headcount_min"], "3")

    def test_a_piece_kept_here_says_what_the_other_computer_left_on_drive(self):
        """這台匯入的一首，那台把兩份譜對調、又刪掉整首；這台還沒看到就換了別的聲部的譜，選了留著：放回去的那兩份，試算表寫的跟 Drive 上
        對調過的一樣"""
        piece = self.import_into(self.here, self.folder("將進酒", "01-將進酒-梆笛.pdf", "02-將進酒-琵琶.pdf", "03-將進酒-二胡.pdf"))
        self.jobs.advance(60)
        self.look(self.there)
        first, second, third = self.here.view.piece(piece).voices
        self.there.swap_scores(first.part_id, second.part_id)
        self.jobs.advance(60)
        self.there.remove_piece(piece)
        self.jobs.advance(60)
        self.replace_score(self.here, third.part_id, numbered_pdf(os.path.join(self.outside, "新的.pdf"), "新的"))
        self.look()  # 匯入之後還沒有再送過，就先讀到了
        self.here.choose(self.here.elsewhere.to_choose[0], 0)
        for core in (self.here, self.there) * 2:
            self.look(core)
            self.jobs.advance(60)
        rows = {row["id"]: row for row in self.rows_of(SHEET_PARTS)}
        for part, content in ((first, second.md5), (second, first.md5)):
            self.assertEqual(self.google.drive.file(rows[part.part_id]["drive_file_id"]).md5, content)
            self.assertEqual(rows[part.part_id]["md5"], content)
        for core in (self.here, self.there):
            self.assertEqual((core.status.kind, core.elsewhere.to_choose), (StatusKind.COMPLETE, ()))
            self.assert_same_as_google(core)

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
        item = self.here.elsewhere.to_choose[0]
        self.assertIs(self.here.choose(item, 1), Choosing.DONE)
        self.assertIs(self.here.choose(item, 1), Choosing.GONE, "已經移除了，拿著舊的那一處再選不會又做一次")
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
        self.assertEqual([said(note) for note in item.options[1].notes], ["2 筆演出紀錄留著", TRASHED])
        self.assertIs(self.here.choose(item, 1), Choosing.DONE)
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
    def removal(self) -> tuple:
        """第一處要選的，「從譜庫移除」會怎樣、另外要知道的，做好之後說什麼"""
        option = self.here.elsewhere.to_choose[0].options[1]
        return said(option.value), [said(note) for note in option.notes], said(option.told)

    def test_before_removing_it_says_what_goes_and_afterwards_what_went(self):
        for title, page, texts, expected in (
            ("望春風", SHEET_OVERVIEW, (), (
                "拿掉整首，連同 2 個聲部、3 份譜", ["1 筆演出紀錄留著", TRASHED], "「望春風」從譜庫移除了",
            )),
            ("花好月圓", SHEET_OVERVIEW, ("人民音樂版",), (
                "只拿掉這個版本，連同 4 個聲部、4 份譜", ["用過這個版本的 1 筆演出紀錄留著", TRASHED],
                "「花好月圓」的「人民音樂版」從譜庫移除了",
            )),
            ("望春風", SHEET_PARTS_PAGE, ("梆笛",), (
                "只拿掉這個聲部，連同它的譜", [TRASHED], "「望春風」的梆笛從譜庫移除了",
            )),
            ("望春風", SHEET_PERFORMANCES_PAGE, (), ("只拿掉這一筆演出紀錄", [], "「望春風」在 2026/6/1 的演出紀錄移除了")),
        ):
            with self.subTest(title=title, page=page):
                self.remove_row(title, page, *texts)
                self.look()
                self.assertEqual(self.removal(), expected)
                self.assertEqual(said(self.here.elsewhere.to_choose[0].options[0].value), "放回試算表，譜庫不變")
                self.here.choose(self.here.elsewhere.to_choose[0], 0)
                self.jobs.advance(30)
                self.assertEqual(self.asked(), [])

    def test_a_voice_without_a_score_says_so(self):
        self.here.add_voice(self.piece("望春風"), "", "高音笙")
        self.jobs.advance(30)
        self.remove_row("望春風", SHEET_PARTS_PAGE, "高音笙")
        self.look()
        self.assertEqual(self.removal(), ("只拿掉這個聲部，它沒有譜", [], "「望春風」的高音笙從譜庫移除了"))

    def test_what_was_chosen_offline_is_done_even_after_closing(self):
        self.remove_row("望春風")
        self.type("四季", "時長", "十來分鐘")
        self.look()
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=9999)
        self.assertIs(self.here.choose(self.here.elsewhere.to_choose[0], 0), Choosing.WAITING)
        self.here.retype(next(each for each in self.here.elsewhere.unread if each.title == "四季"), "10:00")
        self.jobs.advance(60)
        self.assertEqual(self.here.status.unsent, 2)
        self.here.stop()
        self.here = self.computer()
        self.assertEqual(self.here.status.unsent, 2, "還沒連上就看得出來有沒送的")
        self.google.stop_failing()
        self.here.start()
        self.jobs.advance(60)
        self.assertTrue(self.number("望春風"))
        self.assertEqual(self.shown_on_page("四季", "時長"), "10:00")
        self.assertEqual((self.asked(), self.here.status.kind, self.here.status.unsent), ([], StatusKind.COMPLETE, 0))

    def test_a_choice_that_cannot_be_stored_is_not_made(self):
        self.remove_row("望春風")
        self.look()
        self.here._store.save = lambda _state: (_ for _ in ()).throw(OSError("full"))
        with self.assertRaises(OSError):
            self.here.choose(self.here.elsewhere.to_choose[0], 0)
        self.assertEqual((len(self.asked()), self.here.status.unsent), (1, 0))

    def test_what_changed_before_it_was_sent_is_asked_again(self):
        self.type("花好月圓", "難度", "中等", SHEET_OVERVIEW, "人民音樂版")
        self.type("花好月圓", "難度", "困難", SHEET_OVERVIEW, "社團製譜")
        self.look()
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=9999)
        self.here.choose(self.here.elsewhere.to_choose[0], 1)
        self.here.stop()
        self.google.stop_failing()
        self.type("花好月圓", "難度", "簡單", SHEET_OVERVIEW, "社團製譜")
        self.here = self.started()
        self.jobs.advance(60)
        item, = self.here.elsewhere.to_choose
        self.assertEqual([said(side.value) for side in item.options], ["中等", "簡單"])
        self.assertEqual((self.here.status.kind, self.here.status.unsent), (StatusKind.UNDECIDED, 0))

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
        self.assertEqual((said(item.now), [side.is_in_use for side in item.options]), ("3", [False, False]))
        self.assertIs(item.clash, Clash.ROWS)
        self.here.choose(item, 1)
        self.jobs.advance(5)
        self.assertEqual(self.taken(), [("花好月圓", "難度", "3", "困難")])
        self.assertEqual(self.shown_on_page("花好月圓", "難度", SHEET_OVERVIEW, "人民音樂版"), "困難")

    def test_a_cell_changed_on_the_page_and_in_the_library_says_which_one_is_in_use(self):
        """舊版泠靈改了譜庫、頁還沒跟上，有人又在頁上改了同一格"""
        number = next(number for number, row in enumerate(self.sheets.rows(SHEET_PIECES), start=1) if "花好月圓" in row)
        self.sheets.set_cell(SHEET_PIECES, self.sheets.cell_of(SHEET_PIECES, "難度", number), "困難")
        self.type("花好月圓", "難度", "中等", SHEET_OVERVIEW, "人民音樂版")
        self.look()
        item = self.here.elsewhere.to_choose[0]
        self.assertEqual([(said(side.value), side.is_in_use) for side in item.options], [("中等", False), ("困難", True)])
        self.assertEqual((item.now, item.clash), (None, Clash.SHEET))
        self.assertEqual(self.here_row(SHEET_PIECES, item.piece_id)["difficulty_level"], "困難")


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
            (SHEET_PERFORMANCES_PAGE, "這場人數", (), "梆笛 很多", "梆笛 不用", "梆笛 不用"),
            (SHEET_PERFORMANCES_PAGE, "節目序", (), "壓軸", "3", "3"),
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

    def typed_while_unsent(self, looks_first: bool) -> str:
        """這台改了梆笛的人數還沒送，有人在頁上同一格打了看不懂的；回傳那個聲部。looks_first 是離線時改的，連上先讀過一次才送，
        不然送的那一次才看到"""
        part = next(row for row in self.here.view.piece(self.piece("望春風")).voices if row.name == "梆笛")
        if looks_first:
            self.google.fail_next(CatalogErrorKind.OFFLINE, times=9999)
        self.here.set_headcount(part.part_id, Headcount(2, 3))
        self.jobs.advance(30 if looks_first else 1)
        self.type("望春風", "人數", "兩三個", SHEET_PARTS_PAGE, "梆笛")
        self.google.stop_failing()
        if looks_first:
            self.here.start()
            while not self.unread():
                self.jobs.step()
            self.assertEqual(self.unread()[0][3], "", "還沒送")
            self.edit(self.here, SHEET_PIECES, self.piece("望春風"), opus="列出來之後改了別的")
        self.jobs.advance(60)
        return part.part_id

    def test_a_change_made_before_it_was_seen_does_not_replace_it(self):
        """打的字留在頁上、列出來，不會無聲被蓋掉；這台改的照樣進譜庫。看到之後再改的才換掉它"""
        for looks_first in (False, True):
            with self.subTest(looks_first=looks_first):
                self.doCleanups()
                self.setUp()
                part_id = self.typed_while_unsent(looks_first)
                self.assertEqual(self.unread(), [("望春風", "梆笛的人數", "兩三個", "2-3")])
                self.assertEqual(self.shown_on_page("望春風", "人數", SHEET_PARTS_PAGE, "梆笛"), "兩三個")
                self.assertEqual(self.row_of(SHEET_PARTS, id=part_id)["headcount_max"], "3")
                self.assertEqual(self.here.status.kind, StatusKind.COMPLETE)
                self.edit(self.here, SHEET_PIECES, self.piece("望春風"), notes="改了別的")
                self.jobs.advance(30)
                self.assertEqual(self.shown_on_page("望春風", "人數", SHEET_PARTS_PAGE, "梆笛"), "兩三個", "改的是別的格")
                self.here.set_headcount(part_id, Headcount(4))
                self.jobs.advance(30)
                self.assertEqual((self.unread(), self.shown_on_page("望春風", "人數", SHEET_PARTS_PAGE, "梆笛")), ([], "4"))

    def test_a_total_that_changed_with_the_other_computer_does_not_replace_it(self):
        """總覽的時長是樂章加起來的：這台改了一個樂章還沒送，讀到看不懂的字之後，又收進那台改的另一個樂章。這台的人沒有再改過，
        打的字還在"""
        piece, there = self.piece("四季"), self.started("那台")
        first, second = [row["id"] for row in self.rows_of(SHEET_MOVEMENTS) if row["piece_id"] == piece][:2]
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=9999)
        self.here.set_info(piece, first, "", InfoField.DURATION, "3:00")
        self.jobs.advance(30)
        self.google.stop_failing()
        self.type("四季", "時長", "很久很久")
        there.start()
        self.jobs.finish()
        self.here.start()
        while not self.unread():
            self.jobs.step()
        there.set_info(piece, second, "", InfoField.DURATION, "4:00")
        there.send_now()
        while not any(row["movement_id"] == second for row in self.rows_of(SHEET_DURATIONS)):
            self.jobs.step_newest()
        self.here.start()
        while not any(row["movement_id"] == second for row in self.kept(self.here).rows[SHEET_DURATIONS].values()):
            self.jobs.step()
        self.assertFalse(any(row["movement_id"] == first for row in self.rows_of(SHEET_DURATIONS)), "這台的還沒送")
        self.jobs.advance(60)
        self.look()
        self.assertEqual(self.shown_on_page("四季", "時長"), "很久很久")
        self.assertIn("很久很久", [each.typed for each in self.here.elsewhere.unread])

    def test_typing_it_again_after_seeing_what_the_library_has_is_taken_in(self):
        """列出來時寫著「現在還是 2-3」，在泠靈裡重打的就照重打的；有人直接在頁上改的沒有看過 2-3，兩邊都改過，由人選"""
        for is_retyped in (True, False):
            with self.subTest(is_retyped=is_retyped):
                self.doCleanups()
                self.setUp()
                part_id = self.typed_while_unsent(False)
                if is_retyped:
                    self.here.retype(self.here.elsewhere.new_unread[0], "5")
                else:
                    self.type("望春風", "人數", "5", SHEET_PARTS_PAGE, "梆笛")
                self.look()
                self.assertEqual(self.unread(), [])
                asked = [[said(side.value) for side in each.options] for each in self.here.elsewhere.to_choose]
                self.assertEqual(asked, [] if is_retyped else [["5", "2-3"]])
                self.assertEqual(self.here_row(SHEET_PARTS, part_id)["headcount_min"], "5" if is_retyped else "2")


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

    def test_a_move_is_one_line(self):
        """移到別首、給缺譜的聲部、對調：一項，寫得出去了哪裡"""
        spring = self.piece("望春風")
        source, target = (self.there.view.piece(piece_id).place for piece_id in (self.moon, spring))

        def moved(count: int) -> None:
            """把前面幾份移到「望春風」"""
            before, after = self.there.view.at(source), self.there.view.at(target)
            part_ids = [row.part_id for row in before.voices[:count]]
            self.there.move_scores(source, target, planned_moves(before, after, part_ids, self.there.view.book))
        moved(1)
        self.assertEqual(self.listed(), [("月兒高", "譜移到「望春風」：梆笛", "", "")])
        self.put_back_everything()
        moved(4)
        self.assertEqual(self.listed(), [("月兒高", "譜移到「望春風」：梆笛、曲笛、新笛等 4 份", "", "")])
        item, = self.here.elsewhere.on_computer
        self.assertEqual(said(item.back), "「月兒高」的譜移回來了")
        self.put_back_everything()
        first, second, third = (row.part_id for row in self.voices(self.there)[:3])
        self.there.swap_scores(first, second)
        self.assertEqual(self.listed(), [("月兒高", "梆笛、曲笛的譜對調了", "", "")])
        self.assertEqual(said(self.here.elsewhere.on_computer[0].back), "「月兒高」的譜放回原本的聲部了")
        self.put_back_everything()
        self.there.drop_score(third)
        self.listed()
        self.here.mark_seen()
        self.there.swap_scores(first, third)
        self.assertEqual(self.listed(), [("月兒高", "梆笛的譜給了新笛", "", "")])
        self.put_back_everything()

    def test_a_voice_changed_besides_its_score_is_a_line_of_its_own(self):
        """移走又改了人數、刪掉了聲部：移動與別的各一項"""
        spring, (first, second) = self.piece("望春風"), self.voices(self.there)[:2]
        source, target = (self.there.view.piece(piece_id).place for piece_id in (self.moon, spring))
        plan = planned_moves(self.there.view.at(source), self.there.view.at(target), [first.part_id, second.part_id], self.there.view.book)
        self.there.move_scores(source, target, plan)
        self.there.set_headcount(first.part_id, Headcount(2, 4))
        self.there.remove_voice(second.part_id)
        self.assertEqual(sorted(self.listed()), [
            ("月兒高", "刪掉了聲部 曲笛", "", ""), ("月兒高", "梆笛的人數", "空白", "2-4"), ("月兒高", "譜移到「望春風」：梆笛、曲笛", "", ""),
        ])
        self.put_back_everything()

    def test_a_new_order_is_one_line_with_both_orders(self):
        before = [row.name for row in self.voices()]
        first, _second, third = self.voices(self.there)[:3]
        self.there.move_voice(third.part_id, "", first.section)
        after = [row.name for row in self.voices(self.there)]
        self.assertEqual(self.listed(), [("月兒高", "樂器表的順序", "梆笛、曲笛、新笛、柳琴、…", "新笛、梆笛、曲笛、柳琴、…")])
        self.assertEqual((before[:4], after[:4]), (["梆笛", "曲笛", "新笛", "柳琴"], ["新笛", "梆笛", "曲笛", "柳琴"]))
        self.put_back_everything()
        self.assertEqual([row.name for row in self.voices()], before)

    def test_one_voice_says_which_and_many_become_one_line_that_opens(self):
        first = self.voices(self.there)[0]
        self.there.set_headcount(first.part_id, Headcount(2, 4))
        self.there.rename_voice(first.part_id, "高音梆笛")
        self.assertEqual(sorted(self.listed()), [
            ("月兒高", "聲部改名", "梆笛", "高音梆笛"), ("月兒高", "高音梆笛的人數", "空白", "2-4"),
        ])
        for number, row in enumerate(self.voices(self.there)):
            self.there.set_headcount(row.part_id, Headcount(number + 1))
        lines = dict((line[1], line[2:]) for line in self.listed())
        self.assertEqual(lines["高音梆笛、曲笛、新笛等 8 處的人數"], ("", ""))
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
        self.assertEqual(self.taken(), [("花好月圓、望春風、四季等", "5 首的難度", "各不相同", "中等")])
        item = self.here.elsewhere.on_sheet[0]
        self.assertEqual({said(each.title) for each in item.parts}, {*titles, "花好月圓"})
        self.assertEqual(self.here.elsewhere.changed_to_tell, 5)
        before = {said(each.title): said(each.before).replace("空白", "") for each in item.parts}
        self.here.put_back(item)
        self.jobs.advance(30)
        rows = {row["title"]: row["difficulty_level"] for row in self.rows_of(SHEET_PIECES)}
        self.assertEqual({title: rows[title] for title in before}, before)
        self.here.undo()
        self.assertEqual(self.taken(), [("花好月圓、望春風、四季等", "5 首的難度", "各不相同", "中等")])

    def test_the_same_cell_cleared_is_not_mixed_with_changed(self):
        titles = [f"民歌{number:02}" for number in range(11)]
        for title in titles:
            self.sheets.type_cells(SHEET_OVERVIEW, 曲名=title, 備註="借給學弟妹前先問老師")
        self.touch()
        self.look()
        self.here.mark_seen()
        for number, title in enumerate(titles):
            self.type(title, "備註", "" if number < 6 else f"第 {number} 冊")
        self.look()
        self.assertEqual(self.taken(), [
            ("民歌00、民歌01、民歌02等", "6 首的備註", "借給學弟妹前先問老師", "空白"),
            ("民歌06、民歌07、民歌08等", "5 首的備註", "", ""),
        ])
        first = self.here.elsewhere.on_sheet[0]
        self.here.put_back(first.parts[0])
        self.assertEqual([each.key for each in self.here.elsewhere.on_sheet][0], first.key, "少一項之後還是同一項，拆開來看的不會收起來")
        self.assertEqual(said(self.here.elsewhere.on_sheet[0].back), "5 首的備註改回去了")

    def test_many_pieces_and_many_instruments_added_are_one_line_each(self):
        for number in range(6):
            self.import_into(self.there, self.folder(f"民歌{number}", f"01-民歌{number}-梆笛.pdf"))
        for number in range(5):
            self.there.add_voice(self.piece(f"民歌{number}", self.there), "", "高音笙")
        self.jobs.advance(60)
        self.look()
        self.here.mark_seen()
        for number in range(6):
            piece = self.piece(f"民歌{number}", self.there)
            self.there.add_voice(piece, "", "中音笙")
        for name in ("梆笛", "高音笙", "中音笙", "柳琴", "琵琶"):
            self.there.set_section(next(
                row.part_id for title in ("月兒高", "民歌0") for row in self.there.view.piece(self.piece(title, self.there)).voices
                if row.name == name
            ), "打擊")
        lines = [line[:2] for line in self.listed()]
        self.assertIn(("民歌0、民歌1、民歌2等", "6 首新增了聲部"), lines)
        self.assertIn(("梆笛、高音笙、中音笙等", "5 種樂器的國樂團聲部組"), lines)

    def test_the_headcount_of_a_concert_changed_on_both_computers(self):
        there = self.started("那台")
        piece = next(piece.id for piece in self.here.view.pieces if piece.title == "望春風")
        row = self.here.view.concerts.played(piece)[0].performance_id
        flute, gaohu = self.here.view.concerts.stage(row).voices
        there.set_stage_headcount(row, flute.part_id, Headcount(0))
        there.set_stage_headcount(row, gaohu.part_id, Headcount(5))
        self.jobs.advance(30)
        self.here.set_stage_headcount(row, flute.part_id, Headcount(3))
        self.jobs.advance(30)
        item, = self.here.elsewhere.to_choose
        self.assertEqual((said(item.title), said(item.what)), ("望春風", "2026/6/1 梆笛的這場人數"))
        self.assertEqual([said(side.value) for side in item.options], ["3", "不用"])
        self.here.choose(item, 1)
        self.jobs.advance(30)
        for core in (self.here, there):
            self.look(core)
            self.assertEqual([voice.now for voice in core.view.concerts.stage(row).voices], [Headcount(0), Headcount(5)])

    def test_keeping_a_piece_of_a_concert_deleted_since_brings_the_concert_back(self):
        there = self.started("那台")
        piece = next(piece.id for piece in self.here.view.pieces if piece.title == "望春風")
        concert, row = (lambda played: (played.concert.id, played.performance_id))(self.here.view.concerts.played(piece)[0])
        there.set_credits(row, soloist="高胡獨奏")
        self.jobs.advance(30)
        self.here.remove_from_program([row])
        self.jobs.advance(30)
        item, = self.here.elsewhere.to_choose
        self.here.remove_concert(concert)
        self.jobs.advance(30)
        item, = self.here.elsewhere.to_choose  # 整場都刪掉了，換成問那一場留不留
        self.assertEqual([said(side.value) for side in item.options], ["刪掉了", "還在，2026/6/1的獨奏改成「高胡獨奏」"])
        self.here.choose(item, 1)
        self.jobs.advance(30)
        self.look(there)
        for core in (self.here, there):
            self.assertEqual([each.soloist for each in core.view.concerts.concert(concert).rows], ["高胡獨奏"])

    def test_a_piece_deleted_here_while_there_it_was_put_on_a_program(self):
        """另一台不知道它已經刪掉了：曲目單上照樣寫得出叫什麼，兩台都說得出來"""
        there = self.started("那台")
        there.mark_seen()
        piece = self.piece("花好月圓")
        concert = self.here.add_concert("夏季公演", "2027-07-17", "中山堂")
        self.look()
        self.look(there)
        self.here.mark_seen()
        there.mark_seen()
        self.here.remove_piece(piece)
        there.add_to_program(concert, [(piece, "")])
        for core in (self.here, there, self.here, there):
            self.look(core)
        for core in (self.here, there):
            self.assertEqual([row.full_title for row in core.view.concerts.concert(concert).rows], ["花好月圓"])
            self.assert_same_as_google(core)
        self.assertIn("花好月圓", str([self.line(each) for each in self.here.elsewhere.on_computer]))
        self.assertIn("花好月圓", str([self.line(each) for each in there.elsewhere.on_computer]))

    def test_a_program_put_in_another_order_is_one_line_that_can_be_changed_back(self):
        there, concert, rows = self.a_program()
        there.move_in_program([rows[1]], "")
        self.look(there)
        self.look()
        item, = self.here.elsewhere.on_computer
        self.assertEqual(self.line(item), ("夏季公演", "曲目單的順序", "望春風、花好月圓", "花好月圓、望春風"))
        self.here.put_back(item)
        self.assertEqual([row.id for row in self.here.view.concerts.concert(concert).rows], list(rows))
        self.assertEqual(self.here.elsewhere.on_computer, ())

    def test_a_concert_with_its_whole_program_is_one_line(self):
        there, concert, rows = self.a_program()
        voice = there.view.concerts.stage(rows[0]).voices[0].part_id
        there.set_stage_headcount(rows[0], voice, Headcount(0))
        self.look(there)
        self.look()
        self.here.mark_seen()
        before = self.kept(self.here).rows[SHEET_PERFORMANCES]
        there.remove_concert(concert)
        self.look(there)
        self.look()
        item, = self.here.elsewhere.on_computer
        self.assertEqual(self.line(item)[1], "刪掉了演出 夏季公演")
        self.here.put_back(item)
        self.assertEqual([row.id for row in self.here.view.concerts.concert(concert).rows], list(rows))
        self.assertTrue(self.here.view.concerts.stage(rows[0]).voices[0].is_unused)
        self.assertEqual(self.kept(self.here).rows[SHEET_PERFORMANCES].keys(), before.keys())
        self.look()
        self.look(there)
        there.mark_seen()
        self.here.add_to_program(self.here.add_concert("冬季公演", "2027-12-18"), [(self.piece("望春風"), "")])
        self.look()
        self.look(there)
        self.assertEqual([self.line(each)[1] for each in there.elsewhere.on_computer], ["新增了演出 冬季公演"])

    def a_program(self) -> tuple:
        """兩台都有的一場「夏季公演」，排了兩首：（那台，場次，曲目單的每一列）"""
        there = self.started("那台")
        concert = self.here.add_concert("夏季公演", "2027-07-17", "中山堂")
        rows = self.here.add_to_program(concert, [(self.piece("望春風"), ""), (self.piece("花好月圓"), "")])
        self.look()
        self.look(there)
        self.here.mark_seen()
        there.mark_seen()
        return there, concert, rows

    def test_a_performance_typed_in_the_spreadsheet(self):
        number = next(n for n, row in enumerate(self.sheets.rows(SHEET_PERFORMANCES_PAGE), start=1) if "望春風" in "".join(row))
        self.sheets.set_cell(SHEET_PERFORMANCES_PAGE, self.sheets.cell_of(SHEET_PERFORMANCES_PAGE, "場地", number), "中山堂")
        self.sheets.touch()
        self.look()
        (title, what, _before, after), = self.taken()
        self.assertEqual((title, what, after), ("2026/6/1", "場地", "中山堂"))

    def test_changed_again_later_is_left_alone(self):
        self.edit(self.there, SHEET_PIECES, self.moon, genre="合奏曲", notes="那台打的")
        self.listed()
        item = next(each for each in self.here.elsewhere.on_computer if said(each.what) == "曲種")
        self.edit(self.here, SHEET_PIECES, self.moon, genre="獨奏曲")
        self.assertFalse(self.here.put_back(item).is_changed)
        self.assertEqual([line[1] for line in self.listed()], ["備註"])


class TestTheCreditsOfOneItem(ElsewhereTestCase):
    """同一套連著演的樂章是一項，指揮與獨奏一項各一個：兩台都改了時只問一次，選了哪一邊，每個樂章都照那一邊"""

    def setUp(self):
        super().setUp()
        suite = self.piece("四季")
        self.autumn = self.here._change(lambda edits: edits.add(SHEET_MOVEMENTS, {
            "piece_id": suite, "movement_number": "3", "name": "秋", "sort_order": "3",
        }))
        self.spring, self.summer = (
            row["id"] for row in self.kept(self.here).rows[SHEET_MOVEMENTS].values() if row["piece_id"] == suite and row["id"] != self.autumn
        )
        self.suite = suite
        self.concert = self.here.add_concert("夏季公演", "2027-07-17", "中山堂")
        self.look()
        self.there = self.started("那台")

    def program(self, *movements: str, **credits: str) -> tuple:
        """排進「夏季公演」、兩台都有了的一項：它的每一列"""
        rows = self.here.add_to_program(self.concert, [(self.suite, movement) for movement in movements])
        if credits:
            self.here.set_credits(rows[0], **credits)
        self.sync()
        for core in (self.here, self.there):
            core.mark_seen()
        return rows

    def sync(self) -> None:
        """兩台輪流看過、送完"""
        for core in (self.here, self.there, self.here, self.there):
            self.look(core)

    def credits(self, core, key: str = "conductor") -> list:
        """曲目單的每一項：有幾個樂章、這一項的指揮，與每一列各自存著的"""
        rows = self.kept(core).rows[SHEET_PERFORMANCES]
        return [
            (len(item.rows), getattr(item, key), *dict.fromkeys(rows[each][key] for each in item.ids))
            for item in core.view.concerts.concert(self.concert).items
        ]

    def both_change(self, rows: tuple, adds=None) -> None:
        """那台先改成學生指揮、送出去了，這台不知道，改成客席指揮；adds 是那時還加了「秋」的那一台"""
        for core, name in ((self.there, "學生指揮"), (self.here, "客席指揮")):
            if core is adds:
                core.add_to_program(self.concert, [(self.suite, self.autumn)])
            core.set_credits(rows[0], conductor=name)
            self.jobs.advance(60)

    def asked(self, core=None) -> list:
        """要選的每一處：哪一首、哪一格、兩邊各是什麼"""
        return [
            (said(item.title), said(item.what), *(said(side.value) for side in item.options)) for item in (core or self.here).elsewhere.to_choose
        ]

    ONE = [("四季", "夏季公演的指揮", "客席指揮", "學生指揮")]

    def test_it_is_asked_once_and_every_movement_follows(self):
        rows = self.program(self.spring, self.summer, self.autumn, conductor="顧老師")
        for number, name in enumerate(("客席指揮", "學生指揮")):
            with self.subTest(name):
                self.both_change(rows)
                self.assertEqual(self.asked(), self.ONE)
                self.assertEqual(self.credits(self.here), [(3, "客席指揮", "客席指揮")])
                item, = self.here.elsewhere.to_choose
                self.here.choose(item, number)
                self.assertEqual((self.credits(self.here), self.asked()), ([(3, name, name)], []))
                self.sync()
                for core in (self.here, self.there):
                    self.assertEqual((self.credits(core), self.asked(core)), ([(3, name, name)], []))
                    self.assert_same_as_google(core)
                self.here.set_credits(rows[0], conductor="顧老師")
                self.sync()

    def test_undoing_the_choice_asks_once_again_even_after_it_was_sent(self):
        rows = self.program(self.spring, self.summer, self.autumn)
        for is_sent in (False, True):
            with self.subTest(is_sent=is_sent):
                self.both_change(rows)
                self.here.choose(self.here.elsewhere.to_choose[0], 1)
                if is_sent:
                    self.sync()
                self.here.undo()
                for _again in range(2):
                    self.assertEqual((self.asked(), self.credits(self.here)), (self.ONE, [(3, "客席指揮", "客席指揮")]))
                    self.look()
                self.here.redo()
                self.assertEqual((self.asked(), self.credits(self.here)), ([], [(3, "學生指揮", "學生指揮")]))
                self.here.undo()
                self.here.choose(self.here.elsewhere.to_choose[0], 0)
                self.sync()
                self.assertEqual(self.credits(self.there), [(3, "客席指揮", "客席指揮")])
                self.here.set_credits(rows[0], conductor="")
                self.sync()

    def test_the_conductor_and_the_soloist_are_two_questions(self):
        rows = self.program(self.spring, self.summer)
        self.there.set_credits(rows[0], conductor="學生指揮", soloist="高胡獨奏")
        self.jobs.advance(60)
        self.here.set_credits(rows[0], conductor="客席指揮", soloist="二胡獨奏")
        self.jobs.advance(60)
        self.assertEqual(self.asked(), [*self.ONE, ("四季", "夏季公演的獨奏", "二胡獨奏", "高胡獨奏")])
        self.here.choose(self.here.elsewhere.to_choose[1], 1)
        self.assertEqual((self.asked(), self.credits(self.here, "soloist")), (self.ONE, [(2, "高胡獨奏", "高胡獨奏")]))

    def test_a_movement_only_one_computer_has_follows_too(self):
        """改的時候這台或那台又加了一個樂章：它也在這一項裡，選了哪一邊都跟著，不會拆成兩項；問了很久才選也是"""
        for adds, number, is_late in itertools.product((self.here, self.there), (0, 1), (False, True)):
            name = ("客席指揮", "學生指揮")[number]
            with self.subTest(adds="這台" if adds is self.here else "那台", name=name, is_late=is_late):
                rows = self.program(self.spring, self.summer, conductor="顧老師")
                self.both_change(rows, adds)
                if is_late:
                    self.sync()
                self.assertEqual((self.asked(), [item[:2] for item in self.credits(self.here)]), (self.ONE, [(3, "客席指揮")]))
                if is_late or adds is self.there:
                    self.assertEqual([item[:2] for item in self.credits(self.there)], [(3, "學生指揮")])
                self.here.choose(self.here.elsewhere.to_choose[0], number)
                self.sync()
                for core in (self.here, self.there):
                    self.assertEqual((self.credits(core), self.asked(core)), ([(3, name, name)], []))
                    self.assert_same_as_google(core)
                self.here.remove_from_program(self.here.view.concerts.concert(self.concert).items[0].ids)
                self.sync()

    def test_a_movement_added_after_it_was_asked_follows_too(self):
        rows = self.program(self.spring, self.summer)
        self.both_change(rows)
        self.here.add_to_program(self.concert, [(self.suite, self.autumn)])
        self.assertEqual((self.asked(), self.credits(self.here)), (self.ONE, [(3, "客席指揮", "客席指揮")]))
        self.here.choose(self.here.elsewhere.to_choose[0], 1)
        self.assertEqual(self.credits(self.here), [(3, "學生指揮", "學生指揮")])
        self.here.undo()
        self.assertEqual((self.asked(), self.credits(self.here)), (self.ONE, [(3, "客席指揮", "客席指揮")]))

    def test_the_next_item_with_a_conductor_of_its_own_is_left_alone(self):
        """緊接著的一項是別人指揮的、兩台都沒有動過：哪一邊剛好改成同一位、看起來連成一項，選的時候也不動它"""
        for theirs, number in itertools.product((True, False), (0, 1)):
            same = ("客席指揮", "學生指揮")[theirs]
            with self.subTest(theirs=theirs, number=number):
                rows = self.program(self.spring, self.summer, conductor="顧老師")
                last, = self.here.add_to_program(self.concert, [Pick(self.suite, self.autumn, conductor=same)])
                self.sync()
                self.both_change(rows)
                self.assertEqual(self.asked(), self.ONE)
                self.here.choose(self.here.elsewhere.to_choose[0], number)
                self.sync()
                for core in (self.here, self.there):
                    rows_now = self.kept(core).rows[SHEET_PERFORMANCES]
                    name = ("客席指揮", "學生指揮")[number]
                    self.assertEqual([rows_now[each]["conductor"] for each in (*rows, last)], [name, name, same])
                self.here.remove_from_program([*rows, last])
                self.sync()

    def test_one_item_there_is_two_says_both_and_each_movement_follows_its_own(self):
        rows = self.program(self.spring, self.summer, self.autumn, conductor="顧老師")
        aside, = self.there.add_to_program(self.concert, [(self.piece("望春風"), "")])
        self.there.move_in_program([rows[2]], aside)
        self.there.set_credits(rows[2], conductor="助理指揮")
        self.there.set_credits(rows[0], conductor="學生指揮")
        self.there.move_in_program([rows[2]], rows[1])
        self.there.remove_from_program([aside])
        self.jobs.advance(60)
        self.here.set_credits(rows[0], conductor="客席指揮")
        self.jobs.advance(60)
        self.assertEqual(self.asked(), [("四季", "夏季公演的指揮", "客席指揮", "學生指揮、助理指揮")])
        self.here.choose(self.here.elsewhere.to_choose[0], 1)
        self.assertEqual(self.credits(self.here), [(2, "學生指揮", "學生指揮"), (1, "助理指揮", "助理指揮")])

    def test_both_sides_read_the_same_once_an_encore_joins_in(self):
        """這台拿掉了「春」，那台不知道：又加演一次「春」（客席指揮），把原本那一項的指揮清空。在 Google 上加演的接進那一項，空著的都跟著
        是客席指揮，這台剛好也改成他：沒有什麼可以選，不問，加演的也不會變成空白"""
        rows = self.program(self.spring, self.summer, self.autumn, conductor="顧老師")
        self.here.remove_from_program([rows[0]])
        self.jobs.advance(60)
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=9999)
        encore, = self.there.add_to_program(self.concert, [Pick(self.suite, self.spring, conductor="客席指揮")])
        self.there.set_credits(rows[0], conductor="")
        self.here.set_credits(rows[1], conductor="客席指揮")
        self.google.stop_failing()
        self.look(self.there)
        self.look()
        self.assertEqual((self.asked(), self.credits(self.here)), ([], [(3, "客席指揮", "客席指揮")]))
        self.sync()
        item, = self.there.elsewhere.to_choose  # 原本的「春」一邊拿掉、一邊改過，留著它
        self.there.choose(item, 0)
        self.sync()
        for core in (self.here, self.there):
            self.assertEqual(self.asked(core), [])
            self.assertEqual(self.kept(core).rows[SHEET_PERFORMANCES][encore]["conductor"], "客席指揮")
            self.assert_same_as_google(core)

    def test_typing_the_same_as_there_settles_it(self):
        rows = self.program(self.spring, self.summer)
        self.here.add_to_program(self.concert, [(self.suite, self.autumn)])
        self.both_change(rows)
        self.here.set_credits(rows[0], conductor="學生指揮")
        self.assertEqual(self.asked(), [])
        self.sync()
        for core in (self.here, self.there):
            self.assertEqual((self.credits(core), self.asked(core)), ([(3, "學生指揮", "學生指揮")], []))

    def test_undoing_the_change_that_clashed_counts_at_once_with_a_movement_added_here_too(self):
        rows = self.program(self.spring, self.summer, conductor="顧老師")
        self.both_change(rows, self.here)
        self.assertEqual(self.asked(), self.ONE)
        self.here.undo()
        self.assertEqual((self.asked(), self.credits(self.here)), ([], [(3, "顧老師", "顧老師")]))
        self.sync()
        for core in (self.here, self.there):
            self.assertEqual((core.view.concerts.concert(self.concert).items[0].conductor, self.asked(core)), ("學生指揮", []))

    def test_a_movement_taken_out_while_it_was_asked_leaves_one_question_for_the_others(self):
        rows = self.program(self.spring, self.summer)
        self.both_change(rows, self.here)
        added = self.here.view.concerts.concert(self.concert).rows[-1].id
        self.here.move_in_program([added], "")
        self.look()
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=9999)
        self.here.remove_from_program([added])
        self.assertEqual((self.asked(), self.credits(self.here)), (self.ONE, [(2, "客席指揮", "客席指揮")]))
        self.here.choose(self.here.elsewhere.to_choose[0], 1)
        self.assertEqual((self.asked(), self.credits(self.here)), ([], [(2, "學生指揮", "學生指揮")]))
        self.google.stop_failing()

    def asked_apart(self, *moves) -> tuple:
        """春夏秋一項兩邊都改了，問了一處；這台把望春風插在春後面，再看一次就問成兩處。之後沒有網路，做 moves，再把望春風移到最後，又是一項"""
        rows = self.program(self.spring, self.summer, self.autumn, conductor="顧老師")
        self.both_change(rows)
        aside, = self.here.add_to_program(self.concert, [(self.piece("望春風"), "")])
        self.here.move_in_program([aside], rows[0])
        self.look()
        self.assertEqual(self.asked(), self.ONE * 2)
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=9999)
        for move in moves:
            move()
        self.here.move_in_program([aside], rows[2])
        return (*rows, aside)

    def start_over(self, rows: tuple) -> None:
        """有網路了，兩台都送完、選完，曲目單清空"""
        self.google.stop_failing()
        self.sync()
        while self.here.elsewhere.to_choose:
            self.here.choose(self.here.elsewhere.to_choose[0], 0)
        self.here.remove_from_program(rows)
        self.sync()

    def test_an_item_asked_apart_is_one_question_once_it_is_whole_again(self):
        """一項拆成兩處問，還沒再看 Google 就併回去：問一次，選了每個樂章都照那一邊，復原又是同一個問題"""
        for number, name in enumerate(("客席指揮", "學生指揮")):
            with self.subTest(name):
                rows = self.asked_apart()
                self.assertEqual((self.asked(), self.credits(self.here)[0]), (self.ONE, (3, "客席指揮", "客席指揮")))
                self.here.choose(self.here.elsewhere.to_choose[0], number)
                self.assertEqual((self.asked(), self.credits(self.here)[0]), ([], (3, name, name)))
                self.here.undo()
                self.assertEqual((self.asked(), self.credits(self.here)[0]), (self.ONE, (3, "客席指揮", "客席指揮")))
                self.here.redo()
                self.google.stop_failing()
                self.sync()
                for core in (self.here, self.there):
                    self.assertEqual((self.asked(core), self.credits(core)[0]), ([], (3, name, name)))
                    self.assert_same_as_google(core)
                self.start_over(rows)

    def test_choices_taken_back_before_it_is_whole_again_are_still_asked(self):
        """拆開時選了一處又復原，併回去再選、再復原：還是問，不會無聲蓋掉 Google 的"""
        for first, number in itertools.product((0, 1), (0, 1)):
            with self.subTest(first=first, number=number):
                rows = self.asked_apart(lambda: self.here.choose(self.here.elsewhere.to_choose[first], number), self.here.undo)
                self.assertEqual((self.asked(), self.credits(self.here)[0]), (self.ONE, (3, "客席指揮", "客席指揮")))
                self.here.choose(self.here.elsewhere.to_choose[0], 1)
                self.assertEqual((self.asked(), self.credits(self.here)[0]), ([], (3, "學生指揮", "學生指揮")))
                self.here.undo()
                self.google.stop_failing()
                for _again in range(2):
                    self.assertEqual((self.asked(), self.credits(self.here)[0]), (self.ONE, (3, "客席指揮", "客席指揮")))
                    self.assertEqual(self.credits(self.there)[0][:2], (3, "學生指揮"))
                    self.sync()
                self.here.choose(self.here.elsewhere.to_choose[0], 1)
                self.sync()
                for core in (self.here, self.there):
                    self.assertEqual((self.asked(core), self.credits(core)[0]), ([], (3, "學生指揮", "學生指揮")))
                    self.assert_same_as_google(core)
                self.start_over(rows)

    def test_undoing_back_to_when_it_was_apart_and_doing_it_again(self):
        """拆開、選一處，都復原：又是一項一處；再重做，選過的那一處不再問，另一處還在"""
        rows = self.program(self.spring, self.summer, self.autumn, conductor="顧老師")
        aside, = self.here.add_to_program(self.concert, [(self.piece("望春風"), "")])
        self.sync()
        self.both_change(rows)
        self.here.move_in_program([aside], rows[0])
        self.look()
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=9999)
        self.here.choose(self.here.elsewhere.to_choose[0], 1)
        whole, apart = [(3, "客席指揮"), (1, "")], [(1, "學生指揮"), (1, ""), (2, "客席指揮")]
        self.assertEqual((self.asked(), [item[:2] for item in self.credits(self.here)]), (self.ONE, apart))
        for _again in range(2):
            self.here.undo()
            self.here.undo()
            self.assertEqual((self.asked(), [item[:2] for item in self.credits(self.here)]), (self.ONE, whole))
            self.here.redo()
            self.here.redo()
            self.assertEqual((self.asked(), [item[:2] for item in self.credits(self.here)]), (self.ONE, apart))
        self.here.choose(self.here.elsewhere.to_choose[0], 1)
        self.google.stop_failing()
        self.sync()
        for core in (self.here, self.there):
            self.assertEqual((self.asked(core), {item[1] for item in self.credits(core)}), ([], {"學生指揮", ""}))
            self.assert_same_as_google(core)

    def test_what_was_typed_while_there_changed_it_is_asked_once(self):
        rows = self.program(self.spring, self.summer, self.autumn)
        seen = self.here.view
        self.there.set_credits(rows[0], conductor="學生指揮")
        self.look(self.there)
        self.look()
        self.here.set_credits(rows[0], conductor="客席指揮", seen=seen)
        for _again in range(2):
            self.assertEqual((self.asked(), self.credits(self.here)), (self.ONE, [(3, "客席指揮", "客席指揮")]))
            self.look()

    def test_what_came_in_is_one_line_changed_back_at_once(self):
        rows = self.program(self.spring, self.summer, self.autumn, conductor="顧老師")
        self.there.set_credits(rows[0], conductor="學生指揮")
        self.look(self.there)
        self.look()
        item, = self.here.elsewhere.on_computer
        self.assertEqual(self.line(item), ("四季", "夏季公演的指揮", "顧老師", "學生指揮"))
        self.here.put_back(item)
        self.assertEqual((self.credits(self.here), self.here.elsewhere.on_computer), ([(3, "顧老師", "顧老師")], ()))
        self.here.undo()
        self.assertEqual(self.credits(self.here), [(3, "學生指揮", "學生指揮")])

    def changed_while_added(self, changes, name: str, key: str = "conductor", first=None) -> tuple:
        """春夏一項是顧老師；changes 那一台把它改成 name，另一台不知道，加了秋，first 那一台先送。回傳（春夏那兩列，秋那一列）"""
        rows = self.program(self.spring, self.summer, **{key: "顧老師"})
        adds = self.there if changes is self.here else self.here
        changes.set_credits(rows[0], **{key: name})
        added, = adds.add_to_program(self.concert, [(self.suite, self.autumn)])
        self.look(first or changes)
        self.sync()
        return rows, added

    def assert_all(self, name: str, key: str = "conductor", count: int = 3) -> None:
        """兩台都是一項、每一列都寫著 name，沒有要選的，跟 Google 一模一樣"""
        for core in (self.here, self.there):
            self.assertEqual((self.credits(core, key), self.asked(core)), ([(count, name, name)], []))
            self.assert_same_as_google(core)

    def test_a_movement_added_meanwhile_follows_the_new_name(self):
        """一台換了、清掉指揮，另一台同時在那一項加樂章：沒有兩邊都改的格，不問，加的跟著改過的那一邊"""
        for key, name, changes, is_first in itertools.product(
            ("conductor", "soloist"), ("客席指揮", ""), (self.here, self.there), (True, False),
        ):
            with self.subTest(key=key, name=name, changes="這台" if changes is self.here else "那台", is_first=is_first):
                adds = self.there if changes is self.here else self.here
                rows, added = self.changed_while_added(changes, name, key, changes if is_first else adds)
                self.assert_all(name, key)
                self.here.remove_from_program([*rows, added])
                self.sync()

    def test_a_movement_added_meanwhile_goes_along_when_the_change_is_undone(self):
        for name in ("客席指揮", ""):
            with self.subTest(name=name):
                rows, added = self.changed_while_added(self.here, name)
                for step, expected in ((self.here.undo, "顧老師"), (self.here.redo, name), (self.here.undo, "顧老師")):
                    self.assertEqual(step().skipped, 0)
                    self.assertEqual(self.credits(self.here), [(3, expected, expected)])
                    self.sync()
                    self.assert_all(expected)
                self.here.remove_from_program([*rows, added])
                self.sync()

    def test_adding_it_can_still_be_undone_after_it_followed(self):
        self.changed_while_added(self.there, "客席指揮")
        for step, count in ((self.here.undo, 2), (self.here.redo, 3)):
            self.assertEqual(step().skipped, 0)
            self.sync()
            self.assert_all("客席指揮", count=count)

    def test_changing_back_what_came_in_takes_the_added_one_along(self):
        self.changed_while_added(self.there, "客席指揮")
        item, = self.here.elsewhere.on_computer
        self.assertEqual(self.line(item), ("四季", "夏季公演的指揮", "顧老師", "客席指揮"))
        self.here.put_back(item)
        self.sync()
        self.assert_all("顧老師")

    def test_a_movement_added_as_an_item_of_its_own_keeps_its_name(self):
        """加的時候就寫別人指揮的、排在別首後面的，不是那一項的：不跟著"""
        rows = self.program(self.spring, self.summer, conductor="顧老師")
        self.there.set_credits(rows[0], conductor="客席指揮")
        self.here.add_to_program(self.concert, [Pick(self.suite, self.autumn, conductor="學生指揮")])
        other, again = self.here.add_to_program(
            self.concert, [Pick(self.piece("望春風"), ""), Pick(self.suite, self.spring, conductor="顧老師")],
        )
        self.sync()
        for core in (self.here, self.there):
            self.assertEqual([item[:2] for item in self.credits(core)], [(2, "客席指揮"), (1, "學生指揮"), (1, ""), (1, "顧老師")])

    def test_a_movement_added_meanwhile_follows_what_was_typed_on_the_page(self):
        rows = self.program(self.spring, self.summer, conductor="顧老師")
        page = self.sheets.rows(SHEET_PERFORMANCES_PAGE)
        line = next(number for number, cells in enumerate(page, 1) if rows[0] in cells)
        self.sheets.set_cell(SHEET_PERFORMANCES_PAGE, self.sheets.cell_of(SHEET_PERFORMANCES_PAGE, "指揮", line), "客席指揮")
        self.sheets.touch()
        self.there.add_to_program(self.concert, [(self.suite, self.autumn)])
        self.sync()
        self.sync()
        self.assert_all("客席指揮")


class TestPutBackAtOnce(ElsewhereTestCase):
    """那台換了一份譜，已經到了 Drive、試算表還沒寫；這台看到之後馬上又換回原本的，那台才寫進試算表"""

    def test_the_last_one_chosen_stays(self):
        """這台的跟上次同步時一樣，看起來沒有改過；試算表上寫著那台的那一份，也不能無聲變回去"""
        for is_read_first in (True, False):
            with self.subTest(is_read_first=is_read_first):
                self.doCleanups()
                self.setUp()
                there = self.started("那台")
                part = next(row for row in self.here.view.piece(self.piece("望春風")).voices if row.name == "梆笛")
                file_id = self.row_of(SHEET_PARTS, id=part.part_id)["drive_file_id"]
                mine = self.replace_score(self.here, part.part_id, numbered_pdf(os.path.join(self.outside, "這台的.pdf"), "這台的"))
                self.jobs.advance(60)
                self.look(there)
                theirs = self.replace_score(there, part.part_id, numbered_pdf(os.path.join(self.outside, "那台的.pdf"), "那台的"))
                self.jobs.finish()
                self.assertEqual(self.google.drive.file(file_id).md5, theirs)
                self.assertEqual(self.row_of(SHEET_PARTS, id=part.part_id)["md5"], mine)
                self.here.start()
                self.jobs.finish()
                self.assertEqual(self.here_row(SHEET_PARTS, part.part_id)["md5"], theirs)
                self.here.take_back(next(entry.mark for entry in self.here.thrown if mine in {score.md5 for score in entry.scores}))
                self.here.start()  # 這時再讀一次：試算表寫的還是這台的，看起來沒有改過
                self.jobs.step_newest()
                there.send_now()
                self.jobs.step_newest()
                self.assertEqual(self.row_of(SHEET_PARTS, id=part.part_id)["md5"], theirs)
                if is_read_first:  # 讀到那台寫的時候，這台的還沒傳上去
                    self.here.start()
                    self.jobs.step_newest()
                self.jobs.advance(120)
                for core in (there, self.here, there):
                    self.look(core)
                    self.jobs.advance(120)
                for core in (self.here, there):
                    self.assertEqual(self.here_row(SHEET_PARTS, part.part_id, core)["md5"], mine)
                    self.assert_same_as_google(core)
                self.assertEqual((self.google.drive.file(file_id).md5, self.row_of(SHEET_PARTS, id=part.part_id)["md5"]), (mine, mine))


class TestRemovedWhileItBecameAMovement(ElsewhereTestCase):
    """這台刪掉一個聲部，那台剛把整首改成一個樂章"""

    def test_it_is_asked_about_instead_of_coming_back(self):
        """那個樂章是新的，不是正放回去的一列：刪掉的聲部不會跟著它無聲回來"""
        for keeps in (True, False):
            with self.subTest(keeps=keeps):
                self.doCleanups()
                self.setUp()
                piece = self.imported(self.here, self.folder("春江花月夜", "梆笛.pdf", "高胡.pdf"))
                self.jobs.advance(60)
                there = self.started("那台")
                there.set_info(piece.id, "", piece.edition_id, InfoField.MOVEMENT, "甲段")
                self.jobs.advance(60)
                self.here.remove_voice(piece.voices[0].part_id)
                self.look()
                asked, = self.here.elsewhere.to_choose
                self.assertEqual(said(asked.what), "甲段 梆笛")
                self.here.choose(asked, 0 if keeps else 1)
                self.jobs.advance(60)
                for core in (self.here, there):
                    self.look(core)
                    self.assertEqual([voice.name for voice in core.view.piece(piece.id).voices], ["高胡"] if keeps else ["梆笛", "高胡"])
                    self.assert_same_as_google(core)


class TestPutBackAsAWhole(ElsewhereTestCase):
    """那台刪掉整首又復原，這台在那之間把唯一的樂章改回了整首"""

    def setUp(self):
        super().setUp()
        self.piece = self.import_into(self.here, self.folder("春江花月夜", "梆笛.pdf", "高胡.pdf"))
        self.edition = self.here.view.piece(self.piece).edition_id
        self.here.set_info(self.piece, "", self.edition, InfoField.MOVEMENT, "甲段")
        self.jobs.advance(60)
        self.there = self.started("那台")
        movement = self.here.view.piece(self.piece).places[0].id
        self.there.remove_piece(self.piece)
        self.jobs.advance(60)
        self.here.set_info(self.piece, movement, self.edition, InfoField.MOVEMENT, "")
        self.look()

    def assert_it_is(self, movements: list) -> None:
        """每一台、試算表都是這樣，Drive 上也沒有留下空的子資料夾"""
        for core in (self.there, self.here, self.there):
            self.look(core)
            self.jobs.advance(120)
        for core in (self.here, self.there):
            self.assertEqual(core.status.kind, StatusKind.COMPLETE)
            self.assertEqual([place.name for place in core.view.piece(self.piece).places], movements)
            self.assertEqual([voice.name for voice in core.view.piece(self.piece).voices], ["梆笛", "高胡"])
            self.assert_same_as_google(core)
        self.assert_trash_is_right()
        folders = [self.drive_path(each.id) for each in self.google.drive.everything() if not each.md5 and not each.trashed]
        self.assertEqual(sorted(each for each in folders if "春江" in each), ["樂譜/春江花月夜", *(f"樂譜/春江花月夜/{name}" for name in movements)])

    def test_undoing_after_it_was_kept_asks_about_the_movement(self):
        """這台選了留著，那台才復原：整首還是一個樂章，問過才換，不無聲變回樂章"""
        for use_theirs in (True, False):
            with self.subTest(use_theirs=use_theirs):
                self.doCleanups()
                self.setUp()
                asked, = self.here.elsewhere.to_choose
                self.here.choose(asked, 0)
                self.jobs.advance(60)
                self.there.undo()
                self.look(self.there)
                asked, = self.there.elsewhere.to_choose
                self.assertEqual(said(asked.what), "甲段")
                self.there.choose(asked, 1 if use_theirs else 0)
                self.jobs.advance(60)
                self.assert_it_is([] if use_theirs else ["甲段"])

    def test_undoing_while_it_was_still_asked_leaves_no_empty_movement(self):
        """這台還沒選，那台就復原了：改回整首的照樣改，不多一個空的樂章與空的資料夾"""
        self.there.undo()
        self.jobs.advance(60)
        self.look()
        self.assertEqual(self.here.elsewhere.to_choose, ())
        self.assert_it_is([])


class TestBothPutAScore(ElsewhereTestCase):
    """還沒有總譜的一首，兩台都離線放上總譜：是同一處，算兩邊改到同一份"""

    def test_it_is_asked_about_and_only_one_is_kept(self):
        for keeps in (True, False):
            with self.subTest(keeps=keeps):
                self.doCleanups()
                self.setUp()
                there = self.started("那台")
                piece = next(each for each in map(self.here.view.piece, [entry.id for entry in self.here.view.pieces]) if not each.score.part_id)
                contents = {}
                for name, core in (("那台的", there), ("這台的", self.here)):  # 這台還沒讀到那台放的
                    path = numbered_pdf(os.path.join(self.outside, f"{name}.pdf"), name)
                    core.put_score(piece.id, "", "", path)
                    contents[name] = core.view.piece(piece.id).score.md5
                self.jobs.advance(120)
                self.look()
                item, = self.here.elsewhere.to_choose
                self.assertEqual((item.title, said(item.what)), (piece.title, "總譜的譜"))
                self.here.choose(item, 0 if keeps else 1)
                self.jobs.advance(120)
                for core in (there, self.here, there):
                    self.look(core)
                    self.jobs.advance(120)
                kept = contents["這台的" if keeps else "那台的"]
                for core in (self.here, there):
                    self.assertEqual(core.view.piece(piece.id).score.md5, kept)
                    self.assert_same_as_google(core)
                scores = [row for row in self.rows_of(SHEET_PARTS) if row["is_score"] and row["edition_id"] == piece.edition_id]
                self.assertEqual([self.google.drive.file(row["drive_file_id"]).md5 for row in scores], [kept])
                self.assert_trash_is_right()

    def scores_on_google(self, edition_id: str) -> list:
        """試算表上這個版本的每一列總譜，登記的檔在 Drive 上的內容"""
        rows = [row for row in self.rows_of(SHEET_PARTS) if row["is_score"] and row["edition_id"] == edition_id]
        return [self.google.drive.file(row["drive_file_id"]).md5 for row in rows]

    def without_score(self):
        """還沒有總譜的一首"""
        return next(each for each in map(self.here.view.piece, [entry.id for entry in self.here.view.pieces]) if not each.score.part_id)

    def put(self, core, piece, name: str) -> str:
        """放上總譜，或換掉看得到的那一份，回傳內容"""
        path = os.path.join(self.outside, f"{name}.pdf")
        core.put_score(
            piece.id, "", core.view.piece(piece.id).score.part_id, path if os.path.exists(path) else numbered_pdf(path, name),
        )
        return core.view.piece(piece.id).score.md5

    def all_settled(self, piece, kept: str, *cores) -> None:
        """每一台都看完、送完：只有一列總譜，每一台看到的都是它，Drive 也對"""
        for core in (*cores, *cores, *cores):
            self.look(core)
            self.jobs.advance(120)
        self.assertEqual(self.scores_on_google(piece.edition_id), [kept])
        for core in cores:
            self.assertEqual((core.view.piece(piece.id).score.md5, core.status.kind), (kept, StatusKind.COMPLETE))
            self.assert_same_as_google(core)
        self.assert_trash_is_right()

    def found_in_list(self, core) -> set:
        """「刪掉和換掉的」列得出來的內容"""
        return {score.md5 for entry in core.thrown for score in entry.scores}

    def test_redoing_after_another_computer_put_one_leaves_theirs(self):
        """放上總譜又復原，別台放了一份，這時重做：別台放的不動，這台的那一份在「以前的譜」，換得回來"""
        there, piece = self.started("那台"), self.without_score()
        mine = self.put(self.here, piece, "這台的")
        self.jobs.advance(60)
        self.here.undo()
        self.jobs.advance(60)
        self.look(there)
        theirs = self.put(there, piece, "那台的")
        self.jobs.advance(60)
        self.look()
        done = self.here.redo()
        self.assertEqual((done.skipped, done.is_changed), (1, False))
        self.all_settled(piece, theirs, self.here, there)
        entry, = self.here.old_scores(self.here.view.piece(piece.id).score.part_id)
        self.here.take_back(entry.mark)
        self.all_settled(piece, mine, self.here, there)
        self.assertIn(theirs, self.found_in_list(self.here))

    def test_one_put_again_while_another_computer_replaced_the_first(self):
        """放錯總譜、復原、放對的，別台同時換了錯的那一份：是同一份，兩邊的內容放在一起選；沒有選的還找得到"""
        for keeps, answers_at_once in itertools.product((True, False), (True, False)):
            with self.subTest(keeps=keeps, answers_at_once=answers_at_once):
                self.doCleanups()
                self.setUp()
                there, piece = self.started("那台"), self.without_score()
                self.put(self.here, piece, "放錯的")
                self.jobs.advance(60)
                self.look(there)
                self.here.undo()
                if answers_at_once:  # 先知道別台換過，還沒選就放對的，放好馬上選
                    theirs = self.put(there, piece, "那台的")
                    self.jobs.advance(60)
                    self.look()
                    mine = self.put(self.here, piece, "放對的")
                else:
                    mine = self.put(self.here, piece, "放對的")
                    theirs = self.put(there, piece, "那台的")
                    self.look(there)
                    self.look()
                item, = self.here.elsewhere.to_choose
                if not answers_at_once:
                    self.assertEqual([said(each.value) for each in item.options], BOTH_SCORES)
                self.here.choose(item, 0 if keeps else 1)
                self.jobs.advance(60)
                for item in self.here.elsewhere.to_choose:  # 選了「刪掉」之後，跟放對的那一份還是同一處
                    self.here.choose(item, 0 if keeps else 1)
                self.all_settled(piece, mine if keeps else theirs, self.here, there)
                if not keeps:
                    self.assertIn(mine, self.found_in_list(self.here))

    def test_one_replaced_while_another_computer_put_it_again_is_asked_about_once(self):
        """同上，先送的是刪掉又放的那一台：換了錯的那一份的這台看到那裡換了另一列，問的也是兩份譜，不是總譜要不要留"""
        for keeps in (True, False):
            with self.subTest(keeps=keeps):
                self.doCleanups()
                self.setUp()
                there, piece = self.started("那台"), self.without_score()
                self.put(there, piece, "放錯的")
                self.jobs.advance(60)
                self.look()
                mine = self.put(self.here, piece, "這台的")
                there.undo()
                theirs = self.put(there, piece, "放對的")
                self.look(there)
                self.look()
                asked = [(core, item) for core in (self.here, there) for item in core.elsewhere.to_choose]
                (core, item), = asked
                self.assertEqual([said(each.value) for each in item.options], BOTH_SCORES)
                is_here = core is self.here
                core.choose(item, 0 if keeps == is_here else 1)
                self.all_settled(piece, mine if keeps else theirs, self.here, there)

    def test_taking_back_a_deleted_one_replaces_the_one_put_since(self):
        piece = self.without_score()
        first = self.put(self.here, piece, "第一份")
        self.jobs.advance(60)
        self.here.remove_voice(self.here.view.piece(piece.id).score.part_id)
        self.jobs.advance(60)
        second = self.put(self.here, piece, "第二份")
        self.jobs.advance(60)
        self.here.take_back(next(entry.mark for entry in self.here.thrown if entry.scores[0].md5 == first))
        self.all_settled(piece, first, self.here)
        self.assertEqual(self.found_in_list(self.here), {second})
        self.here.undo()
        self.all_settled(piece, second, self.here)
        self.assertEqual(self.found_in_list(self.here), {first})

    def test_it_stays_one_step_when_read_in_the_middle(self):
        """一次做好幾件做到一半，讀到別台也放了總譜、換成同一列：還是一步，做的時候復原不到，復原一次全部改回去、重做一次全部回來"""
        piece = self.imported(self.here, self.folder("春江花月夜", "梆笛.pdf", "高胡.pdf"))
        self.jobs.advance(60)
        there, voice = self.started("那台"), piece.voices[0]
        theirs = self.put(there, piece, "那台的")
        self.jobs.advance(60)

        def seen() -> tuple:
            """總譜的內容與那個聲部的人數"""
            now = self.here.view.piece(piece.id)
            return now.score.md5, now.voices[0].headcount
        with self.here.one_step():
            mine = self.put(self.here, piece, "這台的")
            self.look()
            self.assertEqual((self.here.is_in_step, self.here.can_undo), (True, False))
            self.here.set_headcount(voice.part_id, Headcount(2, 3))
        self.assertFalse(self.here.is_in_step)
        self.here.undo()
        self.assertEqual((seen()[0] == mine, seen()[1]), (False, voice.headcount))
        self.here.redo()
        self.assertEqual(seen(), (mine, Headcount(2, 3)))
        self.look()
        item, = self.here.elsewhere.to_choose
        self.here.choose(item, 1)
        self.all_settled(piece, theirs, self.here, there)

    def test_one_being_cut_can_still_be_taken_when_it_becomes_the_same_one(self):
        """正在切剛放上的總譜，讀到別台也放了一份、換成同一列：切法還在，也收得下；選了用別台的才說要切的不在了"""
        for is_told in (True, False):  # 畫面知道換過了沒有
            with self.subTest(is_told=is_told):
                self.doCleanups()
                self.setUp()
                piece = self.imported(self.here, self.folder("春江花月夜", "梆笛.pdf", "高胡.pdf"))
                self.jobs.advance(60)
                there = self.started("那台")
                self.put(there, piece, "那台的")
                self.jobs.advance(60)
                mine = self.here.put_score(piece.id, "", "", numbered_pdf(os.path.join(self.outside, "這台的.pdf"), "這台的", pages=3))
                draft = self.here.cuts.open(mine, 3)
                draft = replace(draft, cutting=draft.cutting.toggled(1).with_voice(1, piece.voices[0].part_id))
                self.here.cuts.keep(draft)
                self.look()
                score = self.here.view.piece(piece.id).score
                self.assertNotEqual(score.part_id, mine)
                self.assertTrue(self.here.cuts.is_started(score.part_id))
                now = self.here.cuts.current(draft)
                self.assertEqual((now.part_id, now.cutting), (score.part_id, draft.cutting))
                self.assertGreater(self.here.take_cut(now if is_told else draft), 0)
                self.assertFalse(self.here.cuts.is_started(score.part_id))

    def test_both_written_before_either_was_read_leaves_one(self):
        """這台在唯一的樂章放總譜，那台還沒讀到就把樂章改回整首、放上整首的總譜，這台也改回整首：只留一列，另一份找得到"""
        piece_id = self.import_into(self.here, self.folder("春江花月夜", "梆笛.pdf", "高胡.pdf"))
        piece = self.here.view.piece(piece_id)
        self.here.set_info(piece_id, "", piece.edition_id, InfoField.MOVEMENT, "甲段")
        self.jobs.advance(60)
        there, movement_id = self.started("那台"), self.here.view.piece(piece_id).places[0].id
        self.here.put_score(piece_id, movement_id, "", numbered_pdf(os.path.join(self.outside, "樂章的.pdf"), "樂章的"))
        of_movement = self.here.view.piece(piece_id, movement_id).score.md5
        self.jobs.advance(60)
        there.set_info(piece_id, movement_id, piece.edition_id, InfoField.MOVEMENT, "")
        whole = self.put(there, piece, "整首的")
        self.look(there)
        self.here.set_info(piece_id, movement_id, piece.edition_id, InfoField.MOVEMENT, "")
        for core in (self.here, there, self.here):
            self.look(core)
            for item in core.elsewhere.to_choose:
                core.choose(item, 0)
                self.jobs.advance(60)
        kept, = self.scores_on_google(piece.edition_id)
        left = ({of_movement, whole} - {kept}).pop()
        self.all_settled(piece, kept, self.here, there)
        for core in (self.here, there):
            self.assertIn(left, self.found_in_list(core))
        # 拿掉那一列的這台算換掉的，在「以前的譜」；那台是從 Google 收進來的，只在「刪掉和換掉的」
        old = [core.old_scores(core.view.piece(piece.id).score.part_id) for core in (self.here, there)]
        self.assertEqual([[each.md5 for entry in entries for each in entry.scores] for entries in old], [[left], []])

    def test_what_this_computer_did_to_it_can_still_be_undone_and_taken_back(self):
        """換過一次、還沒讀到那台的：換掉的那一份拿得回來，復原也還是動這一份"""
        there = self.started("那台")
        piece = next(each for each in map(self.here.view.piece, [entry.id for entry in self.here.view.pieces]) if not each.score.part_id)
        there.put_score(piece.id, "", "", numbered_pdf(os.path.join(self.outside, "那台的.pdf"), "那台的"))
        paths = [numbered_pdf(os.path.join(self.outside, f"{name}.pdf"), name) for name in ("第一份", "第二份")]
        contents = []
        for path in paths:
            part_id = self.here.put_score(piece.id, "", self.here.view.piece(piece.id).score.part_id, path)
            contents.append(self.here.view.piece(piece.id).score.md5)
        self.jobs.advance(120)
        self.look()
        score = self.here.view.piece(piece.id).score
        self.assertEqual((score.md5, score.part_id == part_id), (contents[1], False))
        self.assertEqual([each.md5 for entry in self.here.old_scores(score.part_id) for each in entry.scores], contents[:1])
        self.here.undo()
        self.assertEqual(self.here.view.piece(piece.id).score.md5, contents[0])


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

    def test_a_row_that_belongs_to_nothing_is_put_back_with_the_rest(self):
        """隱藏的工作表上本來就有一列主人空著的（人貼的）：照收、照送，放回去時不能卡住，也不幫人刪"""
        for sheet in (SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_DURATIONS):
            with self.subTest(sheet=sheet):
                self.doCleanups()
                self.setUp()
                self.sheets.append_by_another_computer(sheet, ["0000000000000abc"])
                self.touch()
                self.look()
                self.assertIn("0000000000000abc", self.here.view.rows[sheet])
                self.wipe(sheet)
                self.look()
                for asked in self.here.elsewhere.to_choose:
                    self.here.choose(asked, 0)
                self.jobs.advance(60)
                self.here.create_piece("之後新增的")
                self.jobs.advance(60)
                self.assertEqual((self.here.status.kind, self.here.status.unsent), (StatusKind.COMPLETE, 0))
                self.assertIn("0000000000000abc", [row["id"] for row in self.rows_of(sheet)])
                self.row_of(SHEET_PIECES, title="之後新增的")

    def test_what_was_typed_on_a_row_whose_owner_went_with_the_sheet_is_said(self):
        """選了照 Google 的，跟著不見的列上剛好有人打了字：沒有地方收，要說出來"""
        for sheet, page, voice in ((SHEET_EDITIONS, SHEET_PARTS_PAGE, ("梆笛",)), (SHEET_CONCERTS, SHEET_PERFORMANCES_PAGE, ())):
            for is_late in (False, True):
                with self.subTest(sheet=sheet, is_late=is_late):
                    self.doCleanups()
                    self.setUp()
                    self.wipe(sheet)
                    self.look()
                    todo = [lambda: self.type("望春風", "備註", "練習用", page, *voice),
                            lambda: self.here.choose(self.here.elsewhere.to_choose[0], 1)]
                    for each in reversed(todo) if is_late else todo:
                        each()
                    for _time in range(2):
                        self.look()
                    self.assertIn("練習用", [each.typed for each in self.here.elsewhere.unread])
                    self.assertEqual(self.here.elsewhere.to_choose, ())

    def on_pages(self) -> dict:
        """給人看的每一頁現在的全部內容"""
        pages = (SHEET_OVERVIEW, SHEET_PARTS_PAGE, SHEET_PERFORMANCES_PAGE)
        return {page: [list(map(str, row)) for row in self.sheets.rows(page)] for page in pages}

    def type_everywhere(self) -> dict:
        """人在每一頁都打了字、加了一首，泠靈還沒收"""
        typed = {SHEET_OVERVIEW: "總覽打的字", SHEET_PARTS_PAGE: "聲部打的字", SHEET_PERFORMANCES_PAGE: "演出打的字"}
        for page, text in typed.items():
            self.type("望春風", "備註", text, page, *(("梆笛",) if page == SHEET_PARTS_PAGE else ()))
        self.sheets.type_cells(SHEET_OVERVIEW, 曲名="頁上新加的一首", 備註="新的")
        return typed

    def test_the_pages_are_left_alone_until_chosen_and_what_was_typed_is_taken_in_afterwards(self):
        for sheet in (SHEET_PIECES, SHEET_EDITIONS, SHEET_PARTS, SHEET_PERFORMANCES):
            for reads in (True, False):
                with self.subTest(sheet=sheet, reads=reads):
                    self.doCleanups()  # 每一種都從頭來
                    self.setUp()
                    typed = self.type_everywhere()
                    before = self.on_pages()
                    self.wipe(sheet)
                    if not reads:
                        self.edit(self.here, SHEET_PIECES, self.piece("四季"), genre="還沒看就送")
                    self.look()
                    self.assertEqual(self.on_pages(), before)
                    self.edit(self.here, SHEET_PIECES, self.piece("四季"), opus="等人選的時候改的")
                    self.jobs.advance(600)
                    self.assertEqual(self.on_pages(), before)
                    self.here.choose(self.here.elsewhere.to_choose[0], 0)
                    self.jobs.advance(60)
                    self.assertEqual((self.asked(), self.here.status.kind), ([], StatusKind.COMPLETE))
                    for page, text in typed.items():
                        self.assertIn(text, str(self.on_pages()[page]))
                    rows = self.kept(self.here).rows
                    self.assertEqual(rows[SHEET_PIECES][self.piece("望春風")]["notes"], "總覽打的字")
                    self.assertIn("演出打的字", [row["notes"] for row in rows[SHEET_PERFORMANCES].values()])
                    self.assertIn("聲部打的字", [row["notes"] for row in rows[SHEET_PARTS].values()])
                    self.assertIn("頁上新加的一首", [entry.title for entry in self.here.view.pieces])
                    self.jobs.advance(660)
                    self.look()  # 新加的那首的資料夾，是送完之後才建的
                    self.assert_same_as_google(self.here)
                    requests = self.google.requests
                    self.jobs.advance(3600)
                    self.assertEqual(self.google.requests, requests)

    def test_following_google_says_how_much_goes_from_this_computer(self):
        """選之前寫的，就是選了照 Google 的之後真的少掉的；譜庫會變成空的也寫出來"""
        for sheet, expected, notes in (
            (SHEET_PIECES, "這台電腦的也拿掉：{pieces} 首、{scores} 份譜", ["譜庫會變成空的"]),
            (SHEET_EDITIONS, "這台電腦的也拿掉：{editions} 個版本、{voices} 個聲部、{scores} 份譜", []),
            (SHEET_PARTS, "這台電腦的也拿掉：{voices} 個聲部、{scores} 份譜", []),
            (SHEET_PERFORMANCES, "這台電腦的也拿掉：{performances} 筆演出紀錄", []), (SHEET_COMPOSERS, "這台電腦的也拿掉", []),
        ):
            with self.subTest(sheet=sheet):
                self.doCleanups()
                self.setUp()
                before = self.kept(self.here).rows
                self.wipe(sheet)
                self.look()
                item, = self.here.elsewhere.to_choose
                follow = item.options[1]
                self.here.choose(item, 1)
                after = self.kept(self.here).rows
                gone = {name: [row for row_id, row in rows.items() if row_id not in after[name]] for name, rows in before.items()}
                self.assertEqual(said(follow.value), expected.format(
                    pieces=len(gone[SHEET_PIECES]), editions=len(gone[SHEET_EDITIONS]), performances=len(gone[SHEET_PERFORMANCES]),
                    voices=sum(not row["is_score"] for row in gone[SHEET_PARTS]), scores=sum(bool(row["md5"]) for row in gone[SHEET_PARTS]),
                ))
                self.assertEqual([said(note) for note in follow.notes], notes)
                self.assertEqual(not after[SHEET_PIECES], bool(notes))

    def test_the_pages_list_everything_again_even_when_an_older_version_emptied_them(self):
        """舊版泠靈照不見之後的樣子重寫過頁：放回去的那一次先不動頁，接著那一次除了頁沒有別的要寫，也要寫"""
        shown = self.sheets.rows(SHEET_OVERVIEW)
        self.wipe(SHEET_EDITIONS)
        for page in (SHEET_OVERVIEW, SHEET_PAGE_RECORD):
            for number in range(len(self.sheets.rows(page)), 1, -1):
                self.sheets.remove_row(page, number)
        self.look()
        self.here.choose(next(each for each in self.here.elsewhere.to_choose if "版本" in said(each.what)), 0)
        self.jobs.advance(30)
        self.assertEqual({row[1] for row in self.sheets.rows(SHEET_OVERVIEW)}, {row[1] for row in shown})

    def test_asking_again_leaves_the_pages_alone_too_and_does_not_keep_sending(self):
        self.wipe(SHEET_PIECES)
        self.look()
        before = self.on_pages()
        self.here.choose(self.here.elsewhere.to_choose[0], 0)
        self.here.undo()
        self.edit(self.here, SHEET_COMPOSERS, next(iter(self.kept(self.here).rows[SHEET_COMPOSERS])), nationality="臺灣")
        self.jobs.advance(60)
        self.assertEqual((len(self.asked()), self.on_pages()), (1, before))
        requests = self.google.requests
        self.jobs.advance(3600)
        self.assertEqual(self.google.requests, requests)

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

    def test_keeping_this_computers_score_after_the_other_put_its_own_back_sends_it(self):
        """整張分譜不見的時候那台換過譜、先放回去了：這台沒有換過，選「留著這個」也要把這台的傳上去"""
        there, spring = self.started("那台"), self.piece("望春風")
        part = next(row for row in self.here.view.piece(spring).voices if row.name == "梆笛")
        kept = part.md5
        self.wipe(SHEET_PARTS)
        self.look()
        other = self.replace_score(there, part.part_id, numbered_pdf(os.path.join(self.outside, "那台的.pdf"), "那台的"))
        self.look(there)
        there.choose(there.elsewhere.to_choose[0], 0)
        self.jobs.advance(60)
        self.look()
        item = next(each for each in self.here.elsewhere.to_choose if said(each.what) == "梆笛的譜")
        self.assertEqual([said(side.value) for side in item.options], ["這台電腦放的譜", "別處放的譜"])
        self.here.choose(item, 0)
        self.jobs.advance(120)
        file_id = self.row_of(SHEET_PARTS, id=part.part_id)["drive_file_id"]
        self.assertEqual((self.google.drive.file(file_id).md5, self.here_row(SHEET_PARTS, part.part_id)["md5"]), (kept, kept))
        self.look(there)
        self.assertEqual(self.here_row(SHEET_PARTS, part.part_id, there)["md5"], kept)
        self.assertNotEqual(kept, other)
        self.assert_same_as_google(self.here)

    def test_the_settings_gone_as_a_whole_are_asked_about_too(self):
        """社團設定沒有編號，以鍵認：說得出少了哪一項，放得回去"""
        self.here.set_file_format("{聲部} {序號}")
        self.jobs.advance(30)
        self.wipe(SHEET_CLUB_SETTINGS)
        self.look()
        item, = self.here.elsewhere.to_choose
        self.assertIn("檔名格式", said(item.why))
        self.here.choose(item, 0)
        self.jobs.advance(60)
        self.assertIn(["檔名格式", "{聲部} {序號}"], self.sheets.rows(SHEET_CLUB_SETTINGS))
        self.assertEqual(self.here.status.kind, StatusKind.COMPLETE)

    def fingerprints(self, part_id: str, *cores) -> list:
        """一份分譜的內容：試算表寫的、Drive 上真的，與每台電腦的"""
        row = self.row_of(SHEET_PARTS, id=part_id)
        return [row["md5"], self.google.drive.file(row["drive_file_id"]).md5, *(self.here_row(SHEET_PARTS, part_id, core)["md5"] for core in cores)]

    def test_the_sheet_says_what_is_on_drive_after_an_older_row_was_put_back(self):
        """那台換了譜、送完了，這台還沒讀到，分譜就整張不見；這台放回去的是舊的那一列：Drive 上是新的，試算表也要跟上"""
        there = self.started("那台")
        part_id = next(row for row in self.here.view.piece(self.piece("望春風")).voices if row.name == "梆笛").part_id
        self.replace_score(self.here, part_id, numbered_pdf(os.path.join(self.outside, "這台的.pdf"), "這台的"))
        self.jobs.advance(60)
        self.look(there)
        self.here.stop()
        new = self.replace_score(there, part_id, numbered_pdf(os.path.join(self.outside, "那台的.pdf"), "那台的"))
        self.jobs.advance(60)
        self.assertEqual(self.fingerprints(part_id, there), [new] * 3)
        self.wipe(SHEET_PARTS)
        self.here.start()
        self.jobs.advance(10)
        self.here.choose(self.here.elsewhere.to_choose[0], 0)
        for core in (self.here, there, self.here):  # 換掉它的那一台讀到了就改正，另一台再讀到
            self.look(core)
            self.jobs.advance(120)
        self.assertEqual(self.fingerprints(part_id, self.here, there), [new] * 4)
        requests = self.google.requests
        self.jobs.advance(600)
        self.assertEqual(self.google.requests, requests, "跟上了就不再送")

    def test_an_older_row_put_back_after_the_one_who_replaced_it_let_it_go(self):
        """同上，換過的那一台選了照 Google 的，不記得自己換過了：放回去的那一台寫之前先看 Drive 上是什麼，試算表一次就寫對"""
        there = self.started("那台")
        part_id = next(row for row in self.here.view.piece(self.piece("望春風")).voices if row.name == "梆笛").part_id
        self.here.stop()
        new = self.replace_score(there, part_id, numbered_pdf(os.path.join(self.outside, "那台的.pdf"), "那台的"))
        self.jobs.advance(60)
        self.wipe(SHEET_PARTS)
        self.here.start()
        self.jobs.advance(10)
        self.look(there)
        there.choose(there.elsewhere.to_choose[0], 1)
        self.jobs.advance(120)
        self.here.choose(self.here.elsewhere.to_choose[0], 0)
        self.jobs.advance(120)
        self.assertEqual(self.fingerprints(part_id, self.here), [new] * 3)
        for core in (there, self.here):
            self.look(core)
        self.assertEqual(self.fingerprints(part_id, self.here, there), [new] * 4)
        for core in (self.here, there):
            self.assert_same_as_google(core)

    def test_an_older_row_that_comes_back_along_with_its_piece_says_what_is_on_drive(self):
        """曲目或版本整張不見，那台剛換過譜、選了照 Google 的，底下的分譜跟著拿掉；這台還不知道換過，放回去時分譜跟著回來。送的時候才
        看到它們不見了的，寫之前也要先看 Drive 上是什麼"""
        for sheet, is_gone_first in itertools.product((SHEET_PIECES, SHEET_EDITIONS), (False, True)):
            with self.subTest(sheet=sheet, is_gone_first=is_gone_first):
                self.doCleanups()
                self.setUp()
                there = self.started("那台")
                part_id = next(row for row in self.here.view.piece(self.piece("望春風")).voices if row.name == "梆笛").part_id
                self.here.stop()
                new = self.replace_score(there, part_id, numbered_pdf(os.path.join(self.outside, "那台的.pdf"), "那台的"))
                self.jobs.advance(60)
                self.wipe(sheet)
                self.here.start()
                self.jobs.advance(10)
                self.look(there)
                there.choose(there.elsewhere.to_choose[0], 1)
                if is_gone_first:
                    self.jobs.advance(60)
                self.here.choose(self.here.elsewhere.to_choose[0], 0)
                self.jobs.advance(120)
                for core in (there, self.here):
                    self.look(core)
                self.assertEqual(self.fingerprints(part_id, self.here, there), [new] * 4)
                for core in (self.here, there):
                    self.assertEqual((core.status.kind, core.elsewhere.to_choose), (StatusKind.COMPLETE, ()))
                    self.assert_same_as_google(core)

    def test_two_editions_made_apart_are_both_called_by_the_new_title(self):
        """版本整張不見，這台選了照 Google 的、接著又放了譜，成了新的版本；那台把原本的放回去。兩個版本的資料夾各在「樂譜」底下，改曲名時
        兩個都跟著改；改到一半請求失敗的，接著改完"""
        for failing in (None, *range(1, 12)):
            with self.subTest(failing=failing):
                self.doCleanups()
                self.setUp()
                piece = self.import_into(self.here, self.folder("將進酒", "01-將進酒-梆笛.pdf"))
                self.jobs.advance(60)
                there = self.started("那台")
                self.wipe(SHEET_EDITIONS)
                self.look(there)
                self.look()
                self.here.choose(self.here.elsewhere.to_choose[0], 1)
                part = self.here.add_voice(piece, "", "笙")
                self.here.put_score(piece, "", part, numbered_pdf(os.path.join(self.outside, "笙.pdf"), "笙"))
                there.choose(there.elsewhere.to_choose[0], 0)
                self.jobs.advance(120)
                self.look()
                self.look(there)
                folders = [row["drive_folder_id"] for row in self.rows_of(SHEET_EDITIONS) if row["piece_id"] == piece]
                self.assertEqual([self.drive_path(each) for each in folders], ["樂譜/將進酒"] * 2)
                self.here.set_info(piece, "", self.here.view.piece(piece).edition_id, InfoField.TITLE, "將進酒（新編）")
                self.jobs.advance(QUIET_SECONDS)
                if failing is not None:
                    self.google.fail_at(self.google.requests + failing, CatalogErrorKind.OTHER)
                self.jobs.advance(120)
                self.assertEqual([self.drive_path(each) for each in folders], ["樂譜/將進酒（新編）"] * 2)

    def test_looking_at_many_files_in_the_trash_takes_two_requests(self):
        """要放回去的都在 Drive 垃圾桶裡時，不一個一個問"""
        service, files = self.connect(), [row["drive_file_id"] for row in self.rows_of(SHEET_PARTS) if row["drive_file_id"]]
        for file_id in files[1:]:
            self.google.drive.trash(file_id)
        before = self.google.requests
        found = service.files_now(files)
        self.assertEqual((found.keys(), self.google.requests - before), (set(files), 2))
        self.assertEqual([each for each, file in found.items() if not file.trashed], files[:1])

    def test_what_one_computer_puts_back_comes_back_whole_after_the_other_followed_google(self):
        """那台先選了照 Google 的，版本底下的聲部都從 Google 上刪了；這台選放回去，聲部與譜也要跟著回來，不是只剩空的版本"""
        there, before = self.started("那台"), self.kept(self.here).rows
        for is_there_first in (True, False):
            with self.subTest(is_there_first=is_there_first):
                self.wipe(SHEET_EDITIONS)
                self.look()
                self.look(there)
                if is_there_first:
                    there.choose(there.elsewhere.to_choose[0], 1)
                    self.jobs.advance(60)
                    self.assertEqual(self.rows_of(SHEET_PARTS), [])
                    self.here.choose(self.here.elsewhere.to_choose[0], 0)
                else:  # 那台選好了還沒送，這台先放回去
                    self.here.choose(self.here.elsewhere.to_choose[0], 0)
                    there.choose(there.elsewhere.to_choose[0], 1)
                self.jobs.advance(120)
                self.look(there)
                self.look()
                for sheet in (SHEET_EDITIONS, SHEET_PARTS):
                    for rows in (self.kept(self.here).rows[sheet], self.kept(there).rows[sheet]):
                        self.assertEqual(rows.keys(), before[sheet].keys(), sheet)
                    self.assertEqual({row["id"] for row in self.rows_of(sheet)}, set(before[sheet]), sheet)
                for core in (self.here, there):
                    self.assertEqual((core.status.kind, core.elsewhere.to_choose), (StatusKind.COMPLETE, ()))
                    self.assert_same_as_google(core)

    def test_what_is_under_an_edition_the_other_computer_left_there_comes_back_too(self):
        """曲目整張不見之前，這台剛改過一個版本、那台還沒看到：那台照 Google 的時留著那個版本，只刪了底下的聲部。這台放回去，聲部與譜一樣要
        跟著回來"""
        there, before = self.started("那台"), self.kept(self.here).rows
        spring = self.here.view.piece(self.piece("望春風"))
        there.stop()
        self.here.set_info(spring.id, "", spring.edition_id, InfoField.PUBLISHER, "樂韻")
        self.jobs.advance(30)
        self.wipe(SHEET_PIECES)
        there.start()
        self.jobs.advance(30)
        self.look()
        there.choose(there.elsewhere.to_choose[0], 1)
        self.jobs.advance(60)
        self.assertEqual([row["id"] for row in self.rows_of(SHEET_EDITIONS)], [spring.edition_id])
        self.assertEqual(self.rows_of(SHEET_PARTS), [])
        self.here.choose(self.here.elsewhere.to_choose[0], 0)
        self.jobs.advance(120)
        self.look(there)
        self.look()
        for sheet in (SHEET_PIECES, SHEET_EDITIONS, SHEET_PARTS):
            self.assertEqual({row["id"] for row in self.rows_of(sheet)}, set(before[sheet]), sheet)
        for core in (self.here, there):
            self.assertEqual((core.status.kind, core.elsewhere.to_choose), (StatusKind.COMPLETE, ()))
            self.assert_same_as_google(core)

    def test_a_movement_deleted_there_is_asked_about_when_the_editions_are_put_back_here(self):
        """那台刪了一個樂章，沒看到這台改過底下的聲部；接著版本整張不見，那台照 Google 的、這台放回去：樂章要不要留由這台的人選，
        選哪一邊都不留下沒有樂章的分譜，也不會無聲少一個聲部"""
        for keeps in (True, False):
            with self.subTest(keeps=keeps):
                self.doCleanups()
                self.setUp()
                there = self.started("那台")
                part_id, movement_id = next((row["id"], row["movement_id"]) for row in self.rows_of(SHEET_PARTS) if row["movement_id"])
                there.stop()
                self.here.set_headcount(part_id, Headcount(3))
                self.jobs.advance(30)
                there.remove_movement(movement_id)
                self.wipe(SHEET_EDITIONS)
                there.start()
                self.jobs.advance(30)
                there.choose(there.elsewhere.to_choose[0], 1)
                self.jobs.advance(60)
                self.look()
                self.here.choose(self.here.elsewhere.to_choose[0], 0)
                self.jobs.advance(60)
                item, = self.here.elsewhere.to_choose
                self.assertEqual([(said(side.who), said(side.value)) for side in item.options], [("這台電腦", "還在"), ("另一台電腦", "刪掉了")])
                self.assertIsNotNone(self.here_row(SHEET_PARTS, part_id), "選之前還在")
                self.here.choose(item, 0 if keeps else 1)
                for _again in range(2):
                    self.jobs.advance(120)
                    self.look(there)
                    self.look()
                for name, rows in (("這台", self.kept(self.here).rows), ("那台", self.kept(there).rows), ("Google", {
                    sheet: {row["id"]: row for row in self.rows_of(sheet)} for sheet in (SHEET_MOVEMENTS, SHEET_PARTS)
                })):
                    self.assertEqual((movement_id in rows[SHEET_MOVEMENTS], part_id in rows[SHEET_PARTS]), (keeps, keeps), name)
                for core in (self.here, there):
                    self.assertEqual((core.status.kind, core.elsewhere.to_choose), (StatusKind.COMPLETE, ()))
                    self.assert_same_as_google(core)

    def test_a_question_nobody_can_answer_any_more_goes_away(self):
        """這台刪了一個聲部、那台改了它，還沒選；接著版本整張不見、這台選了照 Google 的：那個聲部留著也沒有地方放，不再問"""
        there, spring = self.started("那台"), self.piece("望春風")
        part = next(row for row in self.here.view.piece(spring).voices if row.name == "梆笛")
        there.set_headcount(part.part_id, Headcount(3))
        self.jobs.advance(30)
        self.here.remove_voice(part.part_id)
        self.jobs.advance(30)
        self.assertEqual([said(each.what) for each in self.here.elsewhere.to_choose], ["梆笛"])
        self.wipe(SHEET_EDITIONS)
        self.look()
        self.here.choose(next(each for each in self.here.elsewhere.to_choose if not each.is_between and "版本" in said(each.what)), 1)
        self.assertEqual(self.here.elsewhere.to_choose, ())
        self.jobs.advance(60)
        self.look(there)
        there.choose(there.elsewhere.to_choose[0], 0)
        self.jobs.advance(120)
        self.look()
        self.assertEqual(self.here_row(SHEET_PARTS, part.part_id)["headcount_min"], "3", "版本回來了，那台改的也回來")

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

    def imported_there(self, count: int):
        """那台匯入 count 首，這台也收進來了；交出那台與每一首的編號"""
        there = self.started("那台")
        for number in range(count):
            self.import_into(there, self.folder(f"民歌{number:02}", f"01-民歌{number:02}-梆笛.pdf"))
        self.jobs.advance(120)
        self.look()
        self.here.mark_seen()
        return there, [entry.id for entry in there.view.pieces if entry.title.startswith("民歌")]

    def test_many_pieces_another_computer_deleted_on_purpose_are_not_asked_about(self):
        there, pieces = self.imported_there(24)
        for piece in pieces[:22]:
            self.remove(there, *((sheet, row["id"]) for sheet, row in reversed(self.whole_piece(there, piece))))
        self.jobs.advance(60)
        self.look()
        self.assertEqual(self.asked(), [])
        self.assertEqual(sum(entry.title.startswith("民歌") for entry in self.here.view.pieces), 2)
        item, = self.here.elsewhere.on_computer
        self.assertEqual(self.line(item)[:2], ("民歌00、民歌01、民歌02等", "刪掉了 22 首"))

    def test_many_rows_someone_deleted_in_a_hidden_sheet_are_asked_about_with_their_names(self):
        _there, pieces = self.imported_there(24)
        doomed = set(pieces[:22])
        before = self.sheets._tabs[SHEET_PIECES]
        self.sheets._tabs[SHEET_PIECES] = [row for row in before if not row or str(row[0]) not in doomed]
        self.touch()
        self.look()
        self.assertEqual([what for what, _buttons in self.asked()], ["一次少了 22 首曲目"])
        self.assertEqual(
            said(self.here.elsewhere.to_choose[0].why),
            "民歌00、民歌01、民歌02等。可能是別台電腦刪的，也可能是有人在試算表上刪的",
        )

    def test_an_older_version_restored_in_the_spreadsheet_is_asked_about(self):
        old = {sheet: [list(row) for row in rows] for sheet, rows in self.sheets._tabs.items()}
        self.edit(self.here, SHEET_PIECES, self.piece("四季"), notes="之後改的")
        self.jobs.advance(30)
        self.imported_there(24)
        self.sheets._tabs.update(old)
        self.touch()
        self.look()
        self.assertEqual([what for what, _buttons in self.asked()][:1], ["一次少了 24 首曲目"])


if __name__ == "__main__":
    unittest.main()
