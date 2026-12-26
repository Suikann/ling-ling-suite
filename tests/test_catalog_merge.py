# -*- coding: utf-8 -*-
"""
三方比對的規則：Google 上的、這台電腦的與上次讀到的合在一起
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import (
    NUMBERED_SHEETS, SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_HEADERS, SHEET_PARTS, SHEET_PIECES,
)
from core.catalog_merge import merged, with_shared_composers, without_base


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

    def test_what_cannot_be_settled_is_told_apart_from_what_only_changed_here(self):
        both = merged(
            content(p1={"title": "春"}, p2={"title": "一"}), content(p1={"title": "夏", "notes": "這裡"}),
            content(p1={"title": "秋"}, p2={"title": "二"}),
        )
        self.assertEqual([(each.sheet, each.row_ids, each.keys) for each in both.conflicts], [
            (SHEET_PIECES, ("p1",), ("title",)), (SHEET_PIECES, ("p2",), ()),
        ])
        self.assertEqual(merged(content(), content(p1={"title": "夏"}), content()).conflicts, ())


class TestFilledByLingLing(unittest.TestCase):
    """泠靈自己填的欄不算誰改的"""

    def test_when_and_where_it_was_changed_does_not_make_two_rows_different(self):
        old = content(p1={"title": "望春風"})
        here = content(p1={"title": "望春風", "notes": "這裡", "changed_at": "2026-12-11T19:30:00+08:00", "changed_by": "a1"})
        there = content(p1={"title": "望春風", "genre": "合奏", "changed_at": "2026-12-11T19:31:00+08:00", "changed_by": "b2"})
        both = merged(old, here, there)
        self.assertEqual((both.rows[SHEET_PIECES]["p1"]["changed_by"], both.conflicts), ("a1", ()))
        # 送到了：兩邊只差在什麼時候、在哪裡改的，照 Google 的
        done = merged(both.rows, both.rows, {**both.rows, SHEET_PIECES: {
            "p1": {**both.rows[SHEET_PIECES]["p1"], "changed_by": "b2"},
        }})
        self.assertEqual((done.rows, done.conflicts), (done.base, ()))
        self.assertEqual(done.rows[SHEET_PIECES]["p1"]["changed_by"], "b2")

    def test_a_row_only_touched_by_lingling_does_not_keep_what_was_deleted_there(self):
        old = {"instrument_name": "梆笛", "md5": "m1"}
        both = merged(
            content(SHEET_PARTS, t1=old),
            content(SHEET_PARTS, t1={**old, "drive_file_id": "f1", "file_name": "01-望春風-梆笛.pdf", "changed_at": "剛剛"}),
            content(SHEET_PARTS),
        )
        self.assertEqual((both.rows[SHEET_PARTS], both.conflicts), ({}, ()))

    def test_a_score_uploaded_here_and_registered_there_keeps_the_one_on_google(self):
        old = {"instrument_name": "梆笛", "md5": "m1"}
        both = merged(
            content(SHEET_PARTS, t1=old), content(SHEET_PARTS, t1={**old, "drive_file_id": "f1", "file_name": "甲.pdf"}),
            content(SHEET_PARTS, t1={**old, "drive_file_id": "f2", "file_name": "乙.pdf"}),
        )
        self.assertEqual((both.rows, both.conflicts), (both.base, ()))
        self.assertEqual(both.rows[SHEET_PARTS]["t1"]["drive_file_id"], "f2")

    def test_a_score_replaced_here_goes_into_the_file_that_was_registered_there_meanwhile(self):
        old = {"instrument_name": "梆笛", "md5": "m1"}
        both = merged(
            content(SHEET_PARTS, t1=old), content(SHEET_PARTS, t1={**old, "md5": "m2"}),
            content(SHEET_PARTS, t1={**old, "drive_file_id": "f1", "file_name": "甲.pdf"}),
        )
        row = both.rows[SHEET_PARTS]["t1"]
        self.assertEqual((row["drive_file_id"], row["file_name"], row["md5"]), ("f1", "甲.pdf", "m2"))
        self.assertEqual((both.base[SHEET_PARTS]["t1"]["md5"], both.conflicts), ("m1", ()))

    def test_a_folder_made_on_both_sides_keeps_the_one_on_google(self):
        both = merged(*(content(SHEET_EDITIONS, e1={"drive_folder_id": folder}) for folder in ("", "here", "there")))
        self.assertEqual((both.rows[SHEET_EDITIONS]["e1"]["drive_folder_id"], both.conflicts), ("there", ()))


class TestOrder(unittest.TestCase):
    """樂器表的順序整份算一格"""

    def voices(self, *names: str) -> dict:
        """一份樂器表，依這個順序；每個聲部的編號就是它的名稱"""
        return content(SHEET_PARTS, **{
            name: {"edition_id": "e1", "instrument_name": name, "sort_order": str(number)}
            for number, name in enumerate(names, start=1)
        })

    def order(self, rows: dict) -> list:
        """聲部依排序欄排"""
        return [row["instrument_name"] for row in sorted(rows[SHEET_PARTS].values(), key=lambda row: int(row["sort_order"]))]

    def test_a_voice_added_on_each_side_is_not_a_conflict(self):
        both = merged(
            self.voices("梆笛", "二胡", "大提琴"), self.voices("梆笛", "高胡", "二胡", "大提琴"),
            self.voices("梆笛", "二胡", "中胡", "大提琴"),
        )
        self.assertEqual((self.order(both.rows), both.conflicts), (["梆笛", "高胡", "二胡", "中胡", "大提琴"], ()))
        self.assertEqual(self.order(both.base), ["梆笛", "二胡", "中胡", "大提琴"])

    def test_moving_on_one_side_and_adding_on_the_other_keeps_both(self):
        old, moved, added = self.voices("甲", "乙", "丙"), self.voices("丙", "甲", "乙"), self.voices("甲", "丁", "乙", "丙")
        for here, there in ((moved, added), (added, moved)):
            both = merged(old, here, there)
            self.assertEqual((self.order(both.rows), both.conflicts), (["丙", "甲", "丁", "乙"], ()))

    def test_two_different_orders_are_one_conflict_and_stay_one(self):
        old, here, there = self.voices("甲", "乙", "丙"), self.voices("乙", "甲", "丙"), self.voices("甲", "丙", "乙")
        both = merged(old, here, there)
        self.assertEqual((self.order(both.rows), self.order(both.base)), (["乙", "甲", "丙"], ["甲", "乙", "丙"]))
        self.assertEqual([(set(each.row_ids), each.keys) for each in both.conflicts], [({"甲", "乙", "丙"}, ("sort_order",))])
        self.assertEqual(merged(both.base, both.rows, there), both)
        self.assertEqual(merged(old, here, here).conflicts, ())


class TestSharedComposers(unittest.TestCase):
    """兩台都離線時加了同一位作曲家"""

    def test_a_composer_added_on_both_sides_becomes_the_one_on_google(self):
        here = {**content(SHEET_COMPOSERS, c1={"name": "鄧雨賢"}, c2={"name": "黃貽鈞"}), SHEET_PIECES: content(
            p1={"title": "望春風", "composer_id": "c1"}, p2={"title": "花好月圓", "composer_id": "c2"},
        )[SHEET_PIECES]}
        rows = with_shared_composers(content(), here, content(SHEET_COMPOSERS, c9={"name": "鄧雨賢", "name_short": "鄧"}))
        self.assertEqual(list(rows[SHEET_COMPOSERS]), ["c2", "c9"])
        self.assertEqual([row["composer_id"] for row in rows[SHEET_PIECES].values()], ["c9", "c2"])


if __name__ == "__main__":
    unittest.main()
