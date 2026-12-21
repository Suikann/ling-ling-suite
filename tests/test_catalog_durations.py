# -*- coding: utf-8 -*-
"""
曲目時長的測試：對假 Google 驗證一首曲目的時長只有一個值，專案與譜庫視窗（清單、曲目資訊）讀寫的是同一個

時長屬於曲目（ADR 0006）：整首一個、每個樂章也各一個，各版本共用。讀取的順序是整首的值、各樂章的加總、
曲目工作表原本的分鐘數；舊的列（沒有曲目編號）以版本找到曲目，兩個版本不同時取使用中的版本的。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.catalog_constants import (
    SHEET_DURATIONS, SHEET_EDITIONS, SHEET_HEADERS, SHEET_INSTRUMENTATION_LOG, SHEET_MOVEMENTS, SHEET_PIECES,
)
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_sync import Choice, Decision, WriteSource, place_writes
from core.constants import OrchestraType
from core.models import Project
from fake_google_catalog import FakeGoogle
from services.catalog_service import CatalogService
from test_catalog_link import records
from test_catalog_service import add_row, empty_catalog

OPERATOR = "score@example.com"


class DurationTestCase(unittest.TestCase):
    """譜庫有一首「瑤族舞曲」（p1）：兩個樂章（m1、m2）、兩個版本（e1 使用中、e2）"""

    def setUp(self):
        self.google = FakeGoogle()
        empty_catalog(self.google)
        self.root = self.google.drive.add_folder("譜庫")
        self.catalog = CatalogService(self.google.sheets, self.google.drive, sleep=lambda seconds: None)
        add_row(self.google, SHEET_PIECES, id="p1", title="瑤族舞曲", active_edition_id="e1")
        for edition in ("e1", "e2"):
            add_row(self.google, SHEET_EDITIONS, id=edition, piece_id="p1", edition_label=edition)
        for number in ("1", "2"):
            add_row(self.google, SHEET_MOVEMENTS, id=f"m{number}", piece_id="p1", movement_number=number)
        self.project = Project()

    def duration(self, edition: str, movement: str, seconds: str) -> None:
        """舊版泠靈寫的一列時長：只有版本與樂章，沒有曲目編號"""
        self.google.sheets.create_tab(
            SHEET_DURATIONS, self.google.sheets.rows(SHEET_DURATIONS) + [[f"d-{edition}-{movement}", edition, movement, seconds]],
        )

    def linked(self, edition: str, movement: str = ""):
        """專案裡連到這一處的新群組"""
        group = self.project.add_group(f"{edition}{movement}", "總譜")
        self.project.link_group(group, self.catalog.read_place(edition, movement, OrchestraType.CHINESE))
        return group

    def save(self, decisions=None):
        """專案存檔：把待寫入的改動寫回譜庫並交回專案，回傳結果"""
        outcome = self.catalog.sync_instrumentation(
            place_writes(self.project), self.project.orchestra_type, OPERATOR, WriteSource.SAVE, decisions or {},
        )
        if outcome.written:
            self.project.mark_catalog_synced(outcome)
        return outcome

    def at(self, edition: str, movement: str = ""):
        """群組連到這一處時讀到的時長"""
        return self.catalog.read_place(edition, movement, OrchestraType.CHINESE).duration_seconds

    def listed(self, piece: str = "p1"):
        """曲目清單上這首的時長"""
        return next(l for l in self.catalog.overview(self.root).listings if l.piece.id == piece).duration_seconds

    def shown(self, piece: str = "p1"):
        """曲目資訊上這首的時長"""
        return self.catalog.piece_detail(piece).duration_seconds


class TestOneValue(DurationTestCase):
    """專案、曲目清單與曲目資訊看到的是同一個值"""

    def test_a_duration_saved_from_a_project_shows_in_the_piece_list_and_detail(self):
        self.project.set_duration(self.linked("e1"), 270)
        self.assertTrue(self.save().written)
        self.assertEqual((self.listed(), self.shown()), (270, 270))

    def test_editions_share_the_duration_whichever_one_it_was_set_from(self):
        whole, other = self.linked("e1"), self.linked("e2", "m1")
        self.project.set_duration(whole, 270)
        self.project.set_duration(other, 100)
        self.save()
        self.assertEqual((self.at("e1"), self.at("e2")), (270, 270))
        self.assertEqual((self.at("e1", "m1"), self.at("e2", "m1")), (100, 100))
        self.assertEqual(
            [(r["piece_id"], r["movement_id"], r["seconds"]) for r in records(self.google, SHEET_DURATIONS)],
            [("p1", "", "270"), ("p1", "m1", "100")],
        )

    def test_a_group_on_the_other_edition_takes_the_new_value_when_its_project_opens(self):
        self.duration("e1", "", "270")
        other = self.linked("e2")
        self.assertEqual(other.duration_seconds, 270)
        another = Project()
        group = another.add_group("別台電腦", "總譜")
        another.link_group(group, self.catalog.read_place("e1", "", OrchestraType.CHINESE))
        another.set_duration(group, 300)
        self.catalog.sync_instrumentation(
            place_writes(another), another.orchestra_type, OPERATOR, WriteSource.SAVE, {},
        )
        self.project.refresh_catalog(other, self.catalog.read_places([("e2", "")], OrchestraType.CHINESE)[0])
        self.assertEqual(other.duration_seconds, 300)
        self.assertEqual(self.project.catalog_changes(other), [])


class TestOldRows(DurationTestCase):
    """舊版泠靈寫的列每個版本各一列、沒有曲目編號；舊的譜庫目錄也沒有那一欄"""

    def setUp(self):
        super().setUp()
        self.google.sheets.create_tab(SHEET_DURATIONS, [SHEET_HEADERS[SHEET_DURATIONS][:4]])
        self.duration("e2", "", "300")
        self.duration("e1", "", "270")

    def test_editions_that_disagree_take_the_active_editions_value(self):
        self.assertEqual((self.listed(), self.shown(), self.at("e1"), self.at("e2")), (270, 270, 270, 270))
        self.google.sheets.set_cell(SHEET_PIECES, "L2", "e2")
        self.assertEqual((self.listed(), self.shown(), self.at("e1"), self.at("e2")), (300, 300, 300, 300))

    def test_a_value_only_on_the_other_edition_is_the_pieces(self):
        self.google.sheets.set_cell(SHEET_DURATIONS, "D3", "")
        self.assertEqual((self.listed(), self.at("e1")), (300, 300))

    def test_saving_changes_every_old_row_so_no_old_value_comes_back(self):
        self.project.set_duration(self.linked("e2"), 285)
        self.save()
        self.assertEqual(self.google.sheets.rows(SHEET_DURATIONS), [
            SHEET_HEADERS[SHEET_DURATIONS], ["d-e2-", "e2", "", "285", "p1"], ["d-e1-", "e1", "", "285", "p1"],
        ])
        self.project.set_duration(self.project.groups[0], None)
        self.save()
        self.assertEqual((self.listed(), self.at("e1"), self.at("e2")), (None, None, None))

    def test_an_old_lingling_writing_the_active_editions_row_is_seen(self):
        self.project.set_duration(self.linked("e1"), 285)
        self.save()
        self.google.sheets.set_cell(SHEET_DURATIONS, "D3", "240")
        self.assertEqual((self.listed(), self.at("e2")), (240, 240))


class TestReadingOrder(DurationTestCase):
    """整首的值、每個樂章都填了的加總、曲目工作表原本的分鐘數，依序取第一個有的"""

    def setUp(self):
        super().setUp()
        self.google.sheets.set_cell(SHEET_PIECES, "I2", "7.5")

    def test_only_the_old_minutes(self):
        self.assertEqual((self.listed(), self.shown(), self.at("e1")), (450, 450, 450))
        self.assertIsNone(self.at("e1", "m1"))

    def test_movements_add_up_only_when_every_one_is_filled(self):
        self.duration("e1", "m1", "100")
        self.assertEqual(self.listed(), 450)
        self.duration("e2", "m2", "200")
        self.assertEqual((self.listed(), self.shown(), self.at("e1"), self.at("e2")), (300, 300, 300, 300))

    def test_a_missing_movement_without_old_minutes_leaves_the_whole_blank(self):
        self.google.sheets.set_cell(SHEET_PIECES, "I2", "")
        self.duration("e1", "m1", "100")
        self.assertEqual((self.listed(), self.at("e1")), (None, None))

    def test_the_wholes_own_value_comes_first(self):
        self.duration("e1", "m1", "100")
        self.duration("e1", "m2", "200")
        self.duration("e1", "", "320")
        self.assertEqual((self.listed(), self.at("e2")), (320, 320))

    def test_an_untouched_sum_is_not_saved_as_the_wholes_own_value(self):
        self.duration("e1", "m1", "100")
        self.duration("e1", "m2", "200")
        self.assertEqual(self.linked("e1").duration_seconds, 300)
        self.assertEqual(place_writes(self.project), [])

    def test_the_old_minutes_are_never_written_and_stay_out_once_cleared(self):
        group = self.linked("e1")
        self.project.set_duration(group, 480)
        self.save()
        self.assertEqual((self.listed(), records(self.google, SHEET_PIECES)[0]["duration_minutes"]), (480, "7.5"))
        self.project.set_duration(group, None)
        self.save()
        self.assertEqual((self.listed(), records(self.google, SHEET_PIECES)[0]["duration_minutes"]), (None, "7.5"))

    def test_old_minutes_that_are_not_a_number_count_as_blank(self):
        self.google.sheets.set_cell(SHEET_PIECES, "I2", "約七分")
        self.assertEqual((self.listed(), self.at("e1")), (None, None))


class TestGroupsSharingADuration(DurationTestCase):
    """同一個專案裡幾個群組連到同一首的不同版本或樂章：一次存檔之後都是同一個值"""

    def setUp(self):
        super().setUp()
        self.duration("e1", "", "270")
        self.first, self.second = self.linked("e1"), self.linked("e2")

    def log(self) -> list:
        """編制寫入紀錄裡時長的（版本、原值、新值）"""
        return [(r["edition_id"], r["old_value"], r["new_value"]) for r in records(self.google, SHEET_INSTRUMENTATION_LOG)]

    def test_a_group_left_alone_follows_the_value_the_other_group_saved(self):
        self.project.set_duration(self.first, 300)
        self.save()
        self.assertEqual(self.second.duration_seconds, 300)
        self.assertEqual(place_writes(self.project), [])

    def test_the_same_new_value_in_both_is_written_once(self):
        for group in (self.first, self.second):
            self.project.set_duration(group, 300)
        self.assertTrue(self.save().written)
        self.assertEqual(len(records(self.google, SHEET_DURATIONS)), 1)
        self.assertEqual(self.log(), [("e1", "270", "300")])

    def test_two_different_new_values_are_a_conflict_to_choose_from(self):
        self.project.set_duration(self.first, 300)
        self.project.set_duration(self.second, 330)
        outcome = self.save()
        self.assertFalse(outcome.written)
        self.assertEqual([(place.write.group_id, r.theirs) for place, r in outcome.conflicts], [(self.second.id, 300)])
        key = outcome.conflicts[0][1].item.key
        self.assertTrue(self.save({self.second.id: {key: Decision(Choice.MINE, 300)}}).written)
        self.assertEqual((self.at("e1"), self.first.duration_seconds, self.second.duration_seconds), (330, 330, 330))
        self.assertEqual(self.log(), [("e1", "270", "300"), ("e2", "300", "330")])
        sent = [cell for write in self.google.sheets.writes for cell, _ in write if SHEET_DURATIONS in cell]
        self.assertEqual(len(sent), len(set(sent)))

    def test_choosing_the_other_groups_value_keeps_it(self):
        self.project.set_duration(self.first, 300)
        self.project.set_duration(self.second, 330)
        key = self.save().conflicts[0][1].item.key
        self.save({self.second.id: {key: Decision(Choice.CATALOG, 300)}})
        self.assertEqual((self.at("e2"), self.first.duration_seconds, self.second.duration_seconds), (300, 300, 300))

    def test_two_new_values_for_a_duration_not_in_the_catalog_yet_add_one_row(self):
        first, second = self.linked("e1", "m1"), self.linked("e2", "m1")
        self.project.set_duration(first, 100)
        self.project.set_duration(second, 110)
        key = self.save().conflicts[0][1].item.key
        self.save({second.id: {key: Decision(Choice.MINE, 100)}})
        rows = [r["seconds"] for r in records(self.google, SHEET_DURATIONS) if r["movement_id"] == "m1"]
        self.assertEqual(rows, ["110"])


class TestSumsWithinAProject(DurationTestCase):
    """整首是加總時，專案裡連到整首的群組跟著樂章的時長走"""

    def setUp(self):
        super().setUp()
        self.duration("e1", "m1", "100")
        self.duration("e1", "m2", "200")
        self.whole, self.movement = self.linked("e1"), self.linked("e1", "m1")

    def test_saving_a_movement_updates_the_group_on_the_whole(self):
        self.project.set_duration(self.movement, 120)
        self.save()
        self.assertEqual((self.whole.duration_seconds, self.listed()), (320, 320))
        self.assertEqual(place_writes(self.project), [])

    def test_a_movement_and_the_whole_changed_together_do_not_conflict(self):
        self.project.set_duration(self.movement, 120)
        self.project.set_duration(self.whole, 330)
        self.assertTrue(self.save().written)
        self.assertEqual((self.at("e1", "m1"), self.at("e1")), (120, 330))

    def test_clearing_the_wholes_own_value_goes_back_to_the_sum(self):
        self.project.set_duration(self.whole, 330)
        self.save()
        self.project.set_duration(self.whole, None)
        self.save()
        self.assertEqual((self.whole.duration_seconds, self.listed()), (300, 300))
        self.assertEqual(place_writes(self.project), [])


class TestSettingFromThePieceDetail(DurationTestCase):
    """曲目資訊改整首的時長（CatalogService.set_piece_duration）"""

    def set(self, seconds, piece: str = "p1") -> None:
        """在曲目資訊改這首的時長"""
        self.catalog.set_piece_duration(piece, seconds, OPERATOR)

    def test_projects_linked_to_any_edition_update_when_they_open(self):
        self.duration("e1", "", "270")
        groups = [self.linked("e1"), self.linked("e2")]
        self.set(300)
        self.assertEqual((self.listed(), self.shown()), (300, 300))
        places = self.catalog.read_places([("e1", ""), ("e2", "")], OrchestraType.CHINESE)
        for group, place in zip(groups, places):
            self.project.refresh_catalog(group, place)
        self.assertEqual([group.duration_seconds for group in groups], [300, 300])

    def test_the_write_is_logged_as_made_in_the_catalog_window(self):
        self.duration("e1", "", "270")
        self.set(300)
        self.assertEqual(
            [(r["operator"], r["source"], r["edition_id"], r["movement_id"], r["field"], r["old_value"], r["new_value"])
             for r in records(self.google, SHEET_INSTRUMENTATION_LOG)],
            [(OPERATOR, "catalog_window", "e1", "", "duration", "270", "300")],
        )

    def test_a_catalog_without_the_duration_sheet_gets_one(self):
        self.google.sheets.delete_tab(SHEET_DURATIONS)
        self.assertEqual((self.listed(), self.shown()), (None, None))
        self.set(300)
        self.assertEqual(self.google.sheets.rows(SHEET_DURATIONS)[0], SHEET_HEADERS[SHEET_DURATIONS])
        self.assertEqual((self.listed(), self.at("e2")), (300, 300))

    def test_a_piece_without_an_edition_has_a_duration_that_its_first_edition_shares(self):
        add_row(self.google, SHEET_PIECES, id="p2", title="將軍令", duration_minutes="5")
        self.set(330, "p2")
        self.assertEqual((self.listed("p2"), self.shown("p2"), self.listed("p1")), (330, 330, None))
        add_row(self.google, SHEET_EDITIONS, id="e9", piece_id="p2")
        self.assertEqual(self.at("e9"), 330)

    def test_clearing_takes_away_the_value_and_the_old_minutes(self):
        self.google.sheets.set_cell(SHEET_PIECES, "I2", "5")
        self.set(None)
        self.assertEqual((self.listed(), self.shown()), (None, None))

    def test_sending_again_after_a_lost_response_writes_nothing_more(self):
        self.google.sheets.fail_write(1, CatalogErrorKind.OFFLINE, applied=True)
        with self.assertRaises(CatalogError):
            self.set(300)
        self.set(300)
        self.assertEqual(len(records(self.google, SHEET_DURATIONS)), 1)
        self.assertEqual(len(records(self.google, SHEET_INSTRUMENTATION_LOG)), 1)

    def test_a_piece_no_longer_in_the_catalog_is_gone(self):
        with self.assertRaises(CatalogError) as caught:
            self.set(300, "p9")
        self.assertEqual(caught.exception.kind, CatalogErrorKind.GONE)
        self.assertEqual(records(self.google, SHEET_DURATIONS), [])


if __name__ == "__main__":
    unittest.main()
