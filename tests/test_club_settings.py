# -*- coding: utf-8 -*-
"""
整個譜庫一套的設定：檔名格式（core/club_settings.py），從譜庫核心改、在試算表上改
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import (
    CLUB_SETTING_FILE_NAMES, CLUB_SETTING_KEY, CLUB_SETTING_PUBLISHING_PLATFORM, CLUB_SETTING_SCORES_FOLDER, CLUB_SETTING_VALUE,
    SHEET_CLUB_SETTINGS,
)
from core.catalog_errors import CatalogErrorKind
from core.catalog_state import CatalogState
from core.catalog_steps import Area, Spot
from core.catalog_unsent import acknowledged, taken_back
from core.club_settings import BadFormat
from core.constants import LOCALE_ZH_TW
from core.file_name_format import DEFAULT_FORMAT, FormatProblem
from tests.catalog_core_case import CoreTestCase, GoogleCoreTestCase

SHORT = "{序號}-{聲部}"


class TestFileFormat(CoreTestCase):
    """只在這台電腦"""

    def test_it_starts_as_the_default_and_stays_changed(self):
        core = self.open()
        self.assertEqual(core.view.file_format, DEFAULT_FORMAT)
        core.set_file_format(SHORT)
        self.assertEqual((core.view.file_format, self.open().view.file_format), (SHORT, SHORT))

    def test_undoing_it_goes_back_to_the_settings(self):
        core = self.open()
        core.set_file_format("{Number}-{Part}")
        self.assertEqual(core.view.file_format, SHORT)
        self.assertEqual(core.undo().spot, Spot(Area.SETTINGS))
        self.assertEqual(core.view.file_format, DEFAULT_FORMAT)

    def test_a_format_that_would_give_everyone_the_same_name_is_refused(self):
        core = self.open()
        with self.assertRaises(BadFormat) as caught:
            core.set_file_format("{曲名}")
        self.assertIs(caught.exception.problem, FormatProblem.SAME_NAMES)
        self.assertFalse(core.can_undo)

    def test_the_default_again_is_not_a_change(self):
        core = self.open()
        core.set_file_format(DEFAULT_FORMAT)
        self.assertFalse(core.can_undo)


class TestOnGoogle(GoogleCoreTestCase):
    """接著 Google"""

    def settings(self) -> dict:
        """社團設定現在的每一列"""
        return {row[0]: row[1] for row in self.sheets.rows(SHEET_CLUB_SETTINGS)[1:] if any(row)}

    def write_setting(self, key: str, value: str) -> None:
        """人在試算表上改社團設定；還沒有那一列時加在最後"""
        rows = self.sheets.rows(SHEET_CLUB_SETTINGS)
        number = next((number for number, row in enumerate(rows, start=1) if row and row[0] == key), len(rows) + 1)
        self.sheets.set_cell(SHEET_CLUB_SETTINGS, f"A{number}", key)
        self.sheets.set_cell(SHEET_CLUB_SETTINGS, f"B{number}", value)
        self.sheets.touch()

    def test_the_other_computer_gets_it_and_the_other_settings_stay(self):
        core, other = self.started("甲"), self.started("乙")
        before = self.settings()
        core.set_file_format(SHORT)
        self.jobs.advance(60)
        self.assertEqual(self.settings(), {**before, CLUB_SETTING_FILE_NAMES: SHORT})
        other.look()
        self.jobs.advance(10)
        self.assertEqual(other.view.file_format, SHORT)

    def test_changed_on_the_sheet_it_is_taken_in_and_can_be_put_back(self):
        core = self.started()
        self.write_setting(CLUB_SETTING_FILE_NAMES, SHORT)
        core.look()
        self.jobs.advance(60)
        self.assertEqual(core.view.file_format, SHORT)
        (item,) = core.elsewhere.somewhere
        self.assertIn("setting.file_names", f"{item.title}{item.what}")
        core.put_back(item)
        self.jobs.advance(60)
        self.assertEqual(core.view.file_format, DEFAULT_FORMAT)
        self.assertNotIn(CLUB_SETTING_FILE_NAMES, self.settings())

    def test_changed_on_both_someone_has_to_choose(self):
        core, other = self.started("甲"), self.started("乙")
        core.set_file_format(SHORT)
        other.set_file_format("{聲部}")
        self.jobs.advance(60)
        waiting = next(each for each in (core, other) if each.elsewhere.to_choose)
        waiting.choose(waiting.elsewhere.to_choose[0], 1)
        self.jobs.advance(60)
        for each in (core, other):
            each.look()
        self.jobs.advance(60)
        self.assertEqual(core.view.file_format, other.view.file_format)
        self.assertEqual(self.settings()[CLUB_SETTING_FILE_NAMES], core.view.file_format)

    def test_what_has_to_be_chosen_is_not_listed_a_second_time(self):
        """打字時別台第一次設了檔名格式：要選的那一項，不再列在「在 Google 試算表上改的」；選好之後才列得出來"""
        core, other = self.started(), self.started("另一台")
        seen = core.view
        other.set_file_format("{聲部}")
        for each in (other, core):
            each.look()
            self.jobs.advance(60)
        self.assertEqual(len(core.elsewhere.on_sheet), 1)
        core.set_file_format(SHORT, seen)
        self.jobs.advance(60)
        self.assertEqual((len(core.elsewhere.to_choose), core.elsewhere.on_sheet), (1, ()))

    def test_undone_before_the_answer_came(self):
        for is_first in (True, False):
            with self.subTest(is_first=is_first):
                self.setUp()
                core = self.started()
                before = DEFAULT_FORMAT
                if not is_first:
                    core.set_file_format("{聲部}")
                    self.jobs.advance(60)
                    before = "{聲部}"
                core.set_file_format(SHORT)
                self.sheets.fail_write(1, CatalogErrorKind.OFFLINE, applied=True)
                self.jobs.advance(4)
                self.assertEqual(self.settings()[CLUB_SETTING_FILE_NAMES], SHORT)
                core.undo()
                self.jobs.advance(120)
                self.assertEqual((core.view.file_format, core.status.to_choose, core.status.unsent), (before, 0, 0))
                self.assertEqual(self.settings().get(CLUB_SETTING_FILE_NAMES, DEFAULT_FORMAT), before)

    def test_undone_while_it_is_being_sent_the_row_goes_away(self):
        """正在寫進去的時候復原：設定那一列要刪掉，不是留下空的一列"""
        empty = CatalogState.empty(LOCALE_ZH_TW).rows
        row = {CLUB_SETTING_FILE_NAMES: {CLUB_SETTING_KEY: CLUB_SETTING_FILE_NAMES, CLUB_SETTING_VALUE: SHORT}}
        there = {**empty, SHEET_CLUB_SETTINGS: row}
        self.assertEqual(taken_back(empty, empty, {SHEET_CLUB_SETTINGS: row}, there), empty)
        self.assertEqual(acknowledged(empty, {SHEET_CLUB_SETTINGS: row}, there)[SHEET_CLUB_SETTINGS], row)

    def test_the_settings_the_core_does_not_keep_are_never_touched(self):
        self.write_setting(CLUB_SETTING_PUBLISHING_PLATFORM, "華夏國樂社")
        core = self.started()
        before = self.settings()
        self.assertIn(CLUB_SETTING_SCORES_FOLDER, before)
        core.set_file_format(SHORT)
        self.jobs.advance(60)
        core.undo()
        self.jobs.advance(60)
        self.assertEqual(self.settings(), before)
        self.assertEqual((core.elsewhere.on_sheet, core.elsewhere.on_computer), ((), ()))


if __name__ == "__main__":
    unittest.main()
