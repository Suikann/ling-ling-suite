# -*- coding: utf-8 -*-
"""
三方比對的規則：Google 上的、這台電腦的與上次讀到的合在一起
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import NUMBERED_SHEETS, SHEET_HEADERS, SHEET_PARTS, SHEET_PIECES
from core.catalog_merge import merged, without_base


def content(sheet: str = SHEET_PIECES, **rows: dict) -> dict:
    """一份內容：sheet 有這幾列（編號 → 有填的欄），其他工作表都是空的"""
    return {
        name: {row_id: {**dict.fromkeys(SHEET_HEADERS[sheet], ""), "id": row_id, **row} for row_id, row in rows.items()}
        if name == sheet else {} for name in NUMBERED_SHEETS
    }


class TestMerged(unittest.TestCase):
    """一格一格比"""

    def titles(self, rows: dict) -> list:
        """曲目的曲名與備註，依先後"""
        return [(row["title"], row["notes"]) for row in rows[SHEET_PIECES].values()]

    def test_what_changed_on_google_comes_in_and_what_changed_here_stays(self):
        both = merged(
            content(p1={"title": "望春風"}), content(p1={"title": "望春風", "notes": "適合迎新"}), content(p1={"title": "望春風（新）"}),
        )
        self.assertEqual(self.titles(both.rows), [("望春風（新）", "適合迎新")])
        self.assertEqual(self.titles(both.base), [("望春風（新）", "")])

    def test_the_same_cell_changed_on_both_sides_stays_different_from_what_was_read(self):
        both = merged(content(p1={"title": "春"}), content(p1={"title": "夏"}), content(p1={"title": "秋"}))
        self.assertEqual((self.titles(both.rows), self.titles(both.base)), ([("夏", "")], [("春", "")]))
        again = merged(both.base, both.rows, content(p1={"title": "秋"}))
        self.assertEqual((again.rows, again.base), (both.rows, both.base))

    def test_the_same_change_on_both_sides_is_settled(self):
        both = merged(content(p1={"title": "春"}), content(p1={"title": "夏"}), content(p1={"title": "夏"}))
        self.assertEqual((self.titles(both.rows), self.titles(both.base)), ([("夏", "")], [("夏", "")]))

    def test_rows_added_on_either_side_are_there_and_google_decides_the_order(self):
        old = content(p1={"title": "一"}, p2={"title": "二"})
        both = merged(
            old, content(p1={"title": "一"}, p2={"title": "二"}, p9={"title": "這裡加的"}),
            content(p2={"title": "二"}, p3={"title": "那邊加的"}, p1={"title": "一"}),
        )
        self.assertEqual([title for title, _ in self.titles(both.rows)], ["二", "那邊加的", "一", "這裡加的"])
        self.assertEqual([title for title, _ in self.titles(both.base)], ["二", "那邊加的", "一"])

    def test_a_row_removed_on_one_side_goes_unless_the_other_side_changed_it(self):
        old, gone = content(p1={"title": "一"}), content()
        changed = content(p1={"title": "一", "notes": "改過"})
        self.assertEqual(self.titles(merged(old, old, gone).rows), [])
        self.assertEqual(self.titles(merged(old, gone, old).rows), [])
        kept = merged(old, changed, gone)
        self.assertEqual((self.titles(kept.rows), self.titles(kept.base)), ([("一", "改過")], [("一", "")]))
        still_gone = merged(old, gone, changed)
        self.assertEqual((self.titles(still_gone.rows), self.titles(still_gone.base)), ([], [("一", "")]))

    def test_a_headcount_and_a_registered_file_are_never_put_together_from_two_sides(self):
        old = {"headcount_min": "6", "headcount_max": "8", "drive_file_id": "f1", "md5": "m1"}
        both = merged(
            content(SHEET_PARTS, t1=old), content(SHEET_PARTS, t1={**old, "headcount_max": "10", "md5": "m2"}),
            content(SHEET_PARTS, t1={**old, "headcount_min": "4", "drive_file_id": "f9", "md5": "m9"}),
        )
        row = both.rows[SHEET_PARTS]["t1"]
        self.assertEqual((row["headcount_min"], row["headcount_max"]), ("6", "10"))
        self.assertEqual((row["drive_file_id"], row["md5"]), ("f1", "m2"))
        self.assertEqual({key: both.base[SHEET_PARTS]["t1"][key] for key in old}, old)

    def test_a_row_sent_without_an_answer_and_changed_there_since_keeps_both_changes(self):
        both = merged(
            content(), content(p1={"title": "望春風", "genre": "合奏"}), content(p1={"title": "望春風", "notes": "那邊補的"}),
        )
        self.assertEqual((self.titles(both.rows), both.rows[SHEET_PIECES]["p1"]["genre"]), ([("望春風", "那邊補的")], "合奏"))
        self.assertEqual((self.titles(both.base), both.base[SHEET_PIECES]["p1"]["genre"]), ([("望春風", "那邊補的")], ""))

    def test_without_what_was_read_last_time_google_wins_and_rows_only_here_are_kept(self):
        local, remote = content(p1={"title": "舊的"}, p9={"title": "只有這裡"}), content(p1={"title": "新的"})
        both = merged(without_base(local, remote), local, remote)
        self.assertEqual([title for title, _ in self.titles(both.rows)], ["新的", "只有這裡"])
        self.assertEqual([title for title, _ in self.titles(both.base)], ["新的"])


if __name__ == "__main__":
    unittest.main()
