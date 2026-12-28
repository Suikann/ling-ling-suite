# -*- coding: utf-8 -*-
"""
三方比對的規則：Google 上的、這台電腦的與上次讀到的合在一起
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_answers import answered
from core.catalog_conflicts import Conflict
from core.catalog_constants import (
    CORE_SHEETS, SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_HEADERS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PERFORMANCES, SHEET_PIECES,
)
from core.catalog_merge import merged, without_base
from core.catalog_reconcile import reconciled, with_shared_composers
from core.catalog_taken import Taken, with_taken
from core.catalog_unsent import outgoing, written


def content(sheet: str = SHEET_PIECES, **rows: dict) -> dict:
    """一份內容：sheet 有這幾列（編號 → 有填的欄），其他工作表都是空的"""
    return {
        name: {row_id: {**dict.fromkeys(SHEET_HEADERS[sheet], ""), "id": row_id, **row} for row_id, row in rows.items()}
        if name == sheet else {} for name in CORE_SHEETS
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


def whole(**sheets: dict) -> dict:
    """一份內容：工作表（pieces、editions、movements、parts、composers）→ 編號 → 有填的欄"""
    names = {
        "pieces": SHEET_PIECES, "editions": SHEET_EDITIONS, "movements": SHEET_MOVEMENTS, "parts": SHEET_PARTS,
        "composers": SHEET_COMPOSERS,
    }
    found = content()
    for name, rows in sheets.items():
        found[names[name]] = content(names[name], **rows)[names[name]]
    return found


class TestDeletedAsAWhole(unittest.TestCase):
    """一邊刪掉整首，另一邊改了或加了裡面的東西"""

    SONG = {
        "pieces": {"p1": {"title": "望春風"}, "p2": {"title": "將軍令"}},
        "editions": {"e1": {"piece_id": "p1"}, "e2": {"piece_id": "p2"}},
        "parts": {
            "t1": {"edition_id": "e1", "instrument_name": "梆笛"}, "t2": {"edition_id": "e1", "instrument_name": "二胡"},
            "t9": {"edition_id": "e2", "instrument_name": "嗩吶"},
        },
    }
    PLACES = {(SHEET_PIECES, "p1"), (SHEET_EDITIONS, "e1"), (SHEET_PARTS, "t1"), (SHEET_PARTS, "t2")}

    def changed(self, **sheets: dict) -> dict:
        """原本的，加上這幾列；None 是刪掉"""
        return whole(**{name: {
            row_id: {**self.SONG[name].get(row_id, {}), **row}
            for row_id, row in {**self.SONG[name], **sheets.get(name, {})}.items() if row is not None
        } for name in self.SONG})

    def deleted(self, **sheets: dict) -> dict:
        """整首刪掉"""
        gone = {"pieces": {"p1": None}, "editions": {"e1": None}, "parts": {"t1": None, "t2": None}}
        return self.changed(**{name: {**rows, **sheets.get(name, {})} for name, rows in gone.items()})

    def ids(self, rows: dict) -> set:
        """有哪幾列"""
        return {(sheet, row_id) for sheet, found in rows.items() for row_id in found}

    def assert_kept_whole(self, both, there: dict, more: set = frozenset()):
        """算成一處，整首都還說得出來；送出去也不動 Google 上的"""
        conflict, = both.conflicts
        self.assertEqual((conflict.sheet, conflict.row_ids, set(conflict.places)), (SHEET_PIECES, ("p1",), self.PLACES | more))
        self.assertTrue(outgoing(both, there).is_empty)
        again = merged(both.base, both.rows, there)
        self.assertEqual((again.rows, again.base, again.conflicts), (both.rows, both.base, both.conflicts))

    def test_deleted_there_and_changed_here(self):
        for name, change, more in (
            ("改曲目", {"pieces": {"p1": {"notes": "這裡改的"}}}, set()), ("改一個聲部", {"parts": {"t2": {"notes": "這裡改的"}}}, set()),
            ("加一個聲部", {"parts": {"t3": {"edition_id": "e1"}}}, {(SHEET_PARTS, "t3")}),
        ):
            with self.subTest(name):
                old, here, there = whole(**self.SONG), self.changed(**change), self.deleted()
                both = merged(old, here, there)
                self.assertEqual(self.ids(both.rows), self.ids(here), "整首都留著")
                self.assert_kept_whole(both, there, more)
                self.assertEqual(both.conflicts[0].theirs, {})
                kept = merged(there, both.rows, there)  # 選「留著這個」：base 換成 Google 上的
                self.assertEqual(self.ids(written(there, outgoing(kept, there))), self.ids(here), "整首都救得回來")

    def test_deleted_here_and_changed_there(self):
        for name, change, more in (
            ("改曲目", {"pieces": {"p1": {"notes": "那邊改的"}}}, set()), ("換一份譜", {"parts": {"t1": {"md5": "新的"}}}, set()),
            ("加一個聲部", {"parts": {"t3": {"edition_id": "e1"}}}, {(SHEET_PARTS, "t3")}),
        ):
            with self.subTest(name):
                old, here, there = whole(**self.SONG), self.deleted(), self.changed(**change)
                both = merged(old, here, there)
                self.assertEqual(self.ids(both.rows), self.ids(here), "沒有版本的聲部不進來")
                self.assert_kept_whole(both, there, more)
                self.assertEqual(self.ids(both.conflicts[0].theirs), self.PLACES | more, "Google 上的整首都記著")

    def test_a_part_goes_with_its_deleted_edition_even_when_its_movement_stays(self):
        """分譜屬於版本，也屬於樂章：那邊刪了一個版本與一個樂章，這裡改了那個樂章在別的版本的分譜"""
        parts = {
            "t1": {"edition_id": "e1", "movement_id": "m1"}, "t2": {"edition_id": "e2", "movement_id": "m1"},
        }
        old = whole(
            pieces={"p1": {"title": "春天"}}, editions={"e1": {"piece_id": "p1"}, "e2": {"piece_id": "p1"}},
            movements={"m1": {"piece_id": "p1", "name": "水鄉綠野"}}, parts=parts,
        )
        here = {**old, SHEET_PARTS: whole(parts={**parts, "t2": {**parts["t2"], "notes": "這裡改的"}})[SHEET_PARTS]}
        there = whole(pieces={"p1": {"title": "春天"}}, editions={"e2": {"piece_id": "p1"}})
        for both in (merged(old, here, there), merged(old, there, here)):
            conflict, = both.conflicts
            self.assertEqual(set(conflict.places), {(SHEET_MOVEMENTS, "m1"), (SHEET_PARTS, "t2")})
        both = merged(old, here, there)
        self.assertEqual((set(both.rows[SHEET_EDITIONS]), set(both.rows[SHEET_PARTS])), ({"e2"}, {"t2"}), "沒有版本的分譜不留")

    def test_an_edition_and_a_movement_deleted_with_a_part_changed_under_both_are_one_question(self):
        """分開問的話，選了一處，另一處要問的理由就不見了"""
        parts = {"t1": {"edition_id": "e1", "movement_id": "m1"}, "t2": {"edition_id": "e2"}}
        song = {
            "pieces": {"p1": {"title": "春天"}}, "editions": {"e1": {"piece_id": "p1"}, "e2": {"piece_id": "p1"}},
            "movements": {"m1": {"piece_id": "p1", "name": "水鄉綠野"}}, "parts": parts,
        }
        old, changed = whole(**song), whole(**{**song, "parts": {**parts, "t1": {**parts["t1"], "notes": "改過的"}}})
        deleted = whole(**{**song, "editions": {"e2": {"piece_id": "p1"}}, "movements": {}, "parts": {"t2": parts["t2"]}})
        for here, there in ((deleted, changed), (changed, deleted)):
            conflict, = merged(old, here, there).conflicts
            self.assertEqual(conflict.row_ids, ("e1",))
            self.assertEqual(set(conflict.places), {(SHEET_EDITIONS, "e1"), (SHEET_MOVEMENTS, "m1"), (SHEET_PARTS, "t1")})

    def test_a_part_moved_out_of_the_deleted_movement_is_no_reason_to_keep_it(self):
        """一邊把樂章改回整首，另一邊改了裡面的分譜：不必問，兩邊改的都在"""
        parts = {"t1": {"edition_id": "e1", "movement_id": "m1"}}
        song = {"pieces": {"p1": {"title": "春天"}}, "editions": {"e1": {"piece_id": "p1"}}, "movements": {"m1": {"piece_id": "p1"}}}
        old, changed = whole(**song, parts=parts), whole(**song, parts={"t1": {**parts["t1"], "notes": "改過的"}})
        moved = whole(**{**song, "movements": {}}, parts={"t1": {"edition_id": "e1"}})
        for here, there in ((moved, changed), (changed, moved)):
            both = merged(old, here, there)
            part = both.rows[SHEET_PARTS]["t1"]
            self.assertEqual((both.conflicts, both.rows[SHEET_MOVEMENTS], part["movement_id"], part["notes"]), ((), {}, "", "改過的"))

    def test_a_part_put_in_different_movements_is_one_question_and_keeps_what_else_changed(self):
        """這裡把整首改成一個樂章；那邊看到之後改成另一個樂章、刪掉這一個，也改了那一份的備註：只問那個樂章留不留，選了哪一邊，備註都在"""
        song = {"pieces": {"p1": {"title": "春天"}}, "editions": {"e1": {"piece_id": "p1"}}}
        first, second = {"m1": {"piece_id": "p1", "name": "這裡的"}}, {"m2": {"piece_id": "p1", "name": "那邊的"}}
        part = {"edition_id": "e1", "md5": "原本的"}
        here = whole(**song, movements=first, parts={"t1": {**part, "movement_id": "m1", "status": "這裡改的"}})
        there = whole(**song, movements=second, parts={"t1": {**part, "movement_id": "m2", "notes": "那邊改的", "md5": "那邊換的"}})
        for base in (whole(**song, movements=first, parts={"t1": part}), whole(**song, movements=first)):
            both = merged(base, here, there)
            conflict, *others = [each for each in both.conflicts if "md5" not in each.keys]
            self.assertEqual((conflict.row_ids, conflict.keys, others), (("m1",), (), []))
            for use_theirs, movement in ((False, "m1"), (True, "m2")):
                with self.subTest(base=len(base[SHEET_PARTS]), use_theirs=use_theirs):
                    chosen = answered(conflict, use_theirs, both.rows, both.base)
                    again = merged(chosen.base, chosen.rows, there)
                    self.assertEqual([each for each in again.conflicts if "md5" not in each.keys], [])
                    now = again.rows[SHEET_PARTS]["t1"]
                    self.assertEqual((now["movement_id"], now["notes"], now["status"]), (movement, "那邊改的", "這裡改的"))
                    self.assertIn(movement, again.rows[SHEET_MOVEMENTS])
                    if base[SHEET_PARTS]:
                        self.assertEqual(now["md5"], "那邊換的")

    def test_what_is_taken_from_there_comes_with_what_it_belongs_to(self):
        """收下的那一列，它屬於的那一列在這之後被這台刪掉了：一起放回來。樂章兩邊都沒有了的，分譜照樣在"""
        song = {
            "pieces": {"p1": {"title": "春天"}}, "editions": {"e1": {"piece_id": "p1"}}, "movements": {"m1": {"piece_id": "p1"}},
            "parts": {"t1": {"edition_id": "e1", "movement_id": "m1"}},
        }
        there = whole(**song)
        part, edition = Conflict(SHEET_PARTS, ("t1",)).seen_in(there), Conflict(SHEET_EDITIONS, ("e1",), along=((SHEET_PARTS, "t1"),)).seen_in(there)
        for name, conflict, base, expected in (
            ("整首都刪了", part, there, self.ids(there)), ("樂章刪了", edition, there, self.ids(there)),
            ("樂章兩邊都沒有了", edition, whole(**{**song, "movements": {}}), self.ids(there) - {(SHEET_MOVEMENTS, "m1")}),
        ):
            with self.subTest(name):
                here = whole() if conflict is part else whole(pieces=song["pieces"])
                self.assertEqual(self.ids(answered(conflict, True, here, base).rows), expected)

    def test_what_has_nothing_to_do_with_it_is_deleted(self):
        old = whole(**self.SONG)
        here = self.changed(parts={"t1": {"notes": "這裡改的"}})
        both = merged(old, here, self.changed(parts={"t2": None, "t9": None}))
        self.assertEqual((set(both.rows[SHEET_PARTS]), both.conflicts), ({"t1"}, ()))
        both = merged(old, here, self.changed(parts={"t1": None, "t2": None}))
        self.assertEqual([conflict.places for conflict in both.conflicts], [((SHEET_PARTS, "t1"),)])
        self.assertEqual(set(both.rows[SHEET_PARTS]), {"t1", "t9"})
        self.assertEqual(merged(old, old, self.deleted()).conflicts, ())

    def test_a_part_goes_when_only_its_edition_was_deleted_there(self):
        """那邊刪了版本，底下的分譜卻還在 Google 上：這裡的版本跟著刪時，沒有改過的分譜也一起，不留下沒有版本的。樂章刪掉了的，
        還放得進整首，不拿掉"""
        song = {
            "pieces": {"p1": {"title": "四季"}}, "editions": {"e1": {"piece_id": "p1"}, "e2": {"piece_id": "p1"}},
            "movements": {"m1": {"piece_id": "p1", "name": "春"}},
            "parts": {"t1": {"edition_id": "e1"}, "t2": {"edition_id": "e2", "movement_id": "m1"}},
        }
        old, there = whole(**song), whole(**{**song, "editions": {"e2": {"piece_id": "p1"}}, "movements": {}})
        both = merged(old, old, there)
        self.assertEqual((both.conflicts, set(both.rows[SHEET_EDITIONS]), set(both.rows[SHEET_PARTS])), ((), {"e2"}, {"t2"}))
        self.assertEqual(outgoing(both, there).removed, {SHEET_PARTS: frozenset({"t1"})})

    def test_a_part_that_never_had_its_movement_is_left_alone(self):
        """舊的譜庫裡本來就找不到樂章的分譜：不是這次刪的，不動它"""
        old = whole(pieces={"p1": {"title": "四季"}}, editions={"e1": {"piece_id": "p1"}}, parts={"t1": {"edition_id": "e1", "movement_id": "m9"}})
        self.assertEqual(set(merged(old, old, old).rows[SHEET_PARTS]), {"t1"})

    def test_a_voice_whose_edition_is_gone_on_both_sides_waits_until_it_is_back(self):
        """版本整張不見、選了照 Google 的，同時別台改了其中一個聲部：收進來沒有地方放，刪掉的話別台把版本放回去就少了它"""
        voice, song = {"edition_id": "e1", "instrument_name": "梆笛"}, {"p1": {"title": "望春風"}}
        old = whole(pieces=song, parts={"t1": voice, "t2": voice, "t3": voice})
        remote = whole(pieces=song, parts={
            "t1": {**voice, "headcount_min": "2", "changed_by": "那台"}, "t2": voice, "t3": {**voice, "headcount_min": "3", "changed_by": "這台"},
        })
        found = reconciled(whole(pieces=song), {}, old, remote, device="這台")
        self.assertEqual((found.both.rows[SHEET_PARTS], found.both.conflicts), ({}, ()))
        self.assertEqual(
            outgoing(found.both, found.remote).removed, {SHEET_PARTS: frozenset({"t2", "t3"})}, "沒有人改過的、自己改的照樣跟著刪",
        )
        back = {**remote, **{SHEET_EDITIONS: whole(editions={"e1": {"piece_id": "p1"}})[SHEET_EDITIONS]}}
        again = reconciled(found.both.rows, {}, found.both.base, back).both.rows
        self.assertEqual(again[SHEET_PARTS]["t1"]["headcount_min"], "2")

    def test_a_voice_only_renamed_on_drive_goes_with_its_edition(self):
        """同上，別台只是改了它在 Drive 上的檔名，不是人改了它：版本都沒有了，沒有人會來收，跟著刪"""
        song, voice = {"p1": {"title": "望春風"}}, {"edition_id": "e1", "instrument_name": "梆笛", "changed_by": "以前的", "file_name": "01-春-梆笛.pdf"}
        old, remote = (whole(pieces=song, parts={"t1": {**voice, "file_name": name}}) for name in ("01-春-梆笛.pdf", "01-望春風-梆笛.pdf"))
        found = reconciled(whole(pieces=song), {}, old, remote, device="這台")
        self.assertEqual((found.both.rows[SHEET_PARTS], found.both.conflicts), ({}, ()))
        self.assertEqual(outgoing(found.both, found.remote).removed, {SHEET_PARTS: frozenset({"t1"})})

    def test_what_is_deleted_goes_even_when_a_movement_nobody_can_place_is_still_there(self):
        """兩邊都從譜庫移除了整首，別台剛改過的樂章還在 Google 上，由那一台收拾；它不是別台正放回去的，底下的聲部這台照樣刪，不管前一次
        寫進去了沒有"""
        song = {
            "pieces": {"p1": {"title": "望春風"}, "p2": {"title": "將軍令"}}, "editions": {"e1": {"piece_id": "p1"}},
            "parts": {"t1": {"edition_id": "e1", "movement_id": "m1", "md5": "舊的", "drive_file_id": "f1", "changed_by": "以前的"}},
        }
        old = whole(**song, movements={"m1": {"piece_id": "p1", "movement_number": "1"}})
        remote = whole(**{**song, "pieces": {"p2": song["pieces"]["p2"]}}, movements={
            "m1": {"piece_id": "p1", "movement_number": "2", "changed_by": "別台"},
        })
        rows, base = whole(pieces={"p2": song["pieces"]["p2"]}), old
        for time in range(3):
            with self.subTest(time=time):
                found = reconciled(rows, {}, base, remote, device="這台")
                out = outgoing(found.both, found.remote)
                self.assertEqual(out.removed, {SHEET_EDITIONS: {"e1"}, SHEET_PARTS: {"t1"}})
                rows, base = found.both.rows, found.both.base  # 沒有寫進去，再讀一次


class TestChosenAfterTheOwnerIsGone(unittest.TestCase):
    """還沒選之前，它屬於的那一列又被刪掉了：選了 Google 上的，不留下找不到主人的列"""

    THEIRS = whole(
        editions={"e1": {"piece_id": "p1"}}, parts={"t1": {"edition_id": "e1"}, "t2": {"edition_id": "e1"}},
    )
    ASKED = Conflict(SHEET_EDITIONS, ("e1",), along=((SHEET_PARTS, "t1"), (SHEET_PARTS, "t2"))).seen_in(THEIRS)

    def test_the_owner_known_from_the_last_sync_comes_back_too(self):
        base = whole(pieces={"p1": {"title": "望春風"}}, editions={"e1": {"piece_id": "p1"}})
        rows = answered(self.ASKED, True, whole(), base).rows
        self.assertEqual({sheet: set(found) for sheet, found in rows.items() if found},
                         {SHEET_PIECES: {"p1"}, SHEET_EDITIONS: {"e1"}, SHEET_PARTS: {"t1", "t2"}})

    def test_when_the_owner_is_nowhere_nothing_is_left_behind(self):
        rows = answered(self.ASKED, True, whole(), whole()).rows
        self.assertEqual({sheet for sheet, found in rows.items() if found}, set())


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

    def test_the_name_of_a_file_goes_with_that_file(self):
        """這台電腦換成新的檔，名稱剛好跟原本的一樣；Google 上原本那個檔被別台改了名稱"""
        old = {"instrument_name": "梆笛", "md5": "m1", "drive_file_id": "f1", "file_name": "01-春-梆笛.pdf"}
        both = merged(
            content(SHEET_PARTS, t1=old), content(SHEET_PARTS, t1={**old, "md5": "m2", "drive_file_id": "f2"}),
            content(SHEET_PARTS, t1={**old, "file_name": "春 梆笛 01.pdf"}),
        )
        row = both.rows[SHEET_PARTS]["t1"]
        self.assertEqual((row["drive_file_id"], row["file_name"], row["md5"]), ("f2", "01-春-梆笛.pdf", "m2"))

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

    def test_the_folders_of_the_movements_go_with_the_folder_of_the_edition(self):
        """原本的資料夾被人搬走、這台換了一個，別台同時記下原本那個裡面的樂章資料夾：那幾個不算數，不然兩台一個拿掉、一個放回去，一直改"""
        def side(folder: str, cell: str) -> dict:
            """一個版本"""
            return whole(pieces={"p1": {"title": "四季"}}, movements={"m1": {"piece_id": "p1"}},
                         editions={"e1": {"piece_id": "p1", "drive_folder_id": folder, "movement_folders": cell}})
        old, here, there = side("原本的", ""), side("新的", ""), side("原本的", '{"m1": "在原本的裡面"}')
        both = merged(old, here, there)
        self.assertEqual(both.rows, here)
        after = written(there, outgoing(both, there))
        self.assertEqual(after, here)
        self.assertEqual(merged(there, there, after).rows, here)

    def test_folders_in_the_home_that_does_not_count_are_to_be_moved_out_of(self):
        """兩台各替版本建了資料夾，照 Google 的：這台在自己那一個裡面替樂章建的不算數，記著裡面的要搬過來，不會當成在對的那一個裡面"""
        def side(folder: str, cell: str) -> dict:
            """一個版本"""
            return whole(pieces={"p1": {"title": "四季"}}, movements={"m1": {"piece_id": "p1"}},
                         editions={"e1": {"piece_id": "p1", "drive_folder_id": folder, "movement_folders": cell}})
        old, here = side("", ""), side("這台的", '{"m1": "這台的裡面"}')
        for theirs, wanted in (("", '{"m1": "?這台的裡面"}'), ('{"m1": "那台的裡面"}', '{"m1": "那台的裡面?這台的裡面"}')):
            with self.subTest(theirs=theirs):
                edition = merged(old, here, side("那台的", theirs)).rows[SHEET_EDITIONS]["e1"]
                self.assertEqual((edition["drive_folder_id"], edition["movement_folders"]), ("那台的", wanted))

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


class TestProgramOrder(unittest.TestCase):
    """一場的曲目單，順序也是整份算一格"""

    def program(self, *order: str, concert: str = "c1") -> dict:
        """這場的曲目，依先後"""
        return content(SHEET_PERFORMANCES, **{
            piece: {"concert_id": concert, "piece_id": piece, "program_order": str(number)} for number, piece in enumerate(order, start=1)
        })

    def order(self, rows: dict) -> list:
        """曲目單由上到下"""
        found = rows[SHEET_PERFORMANCES].values()
        return [row["piece_id"] for row in sorted(found, key=lambda row: int(row["program_order"]))]

    def test_one_moved_on_one_side_and_one_added_on_the_other_are_both_there(self):
        both = merged(self.program("春", "夏", "秋"), self.program("秋", "春", "夏"), self.program("春", "夏", "秋", "冬"))
        self.assertEqual((self.order(both.rows), both.conflicts), (["秋", "冬", "春", "夏"], ()))

    def test_two_different_orders_are_asked_about_once(self):
        there = self.program("夏", "春", "秋")
        both = merged(self.program("春", "夏", "秋"), self.program("秋", "春", "夏"), there)
        conflict, = both.conflicts
        self.assertEqual((conflict.sheet, conflict.keys, set(conflict.row_ids)), (SHEET_PERFORMANCES, ("program_order",), {"春", "夏", "秋"}))
        self.assertEqual((self.order(both.rows), self.order(conflict.theirs)), (["秋", "春", "夏"], ["夏", "春", "秋"]))

    def test_another_concert_or_none_has_nothing_to_do_with_it(self):
        old = self.program("春", "夏")
        other = self.program("冬", concert="c2")[SHEET_PERFORMANCES]
        loose = self.program("某", concert="")[SHEET_PERFORMANCES]
        there = self.program("夏", "春")
        there = {**there, SHEET_PERFORMANCES: {**there[SHEET_PERFORMANCES], **other, **loose}}
        both = merged(old, self.program("春", "夏"), there)
        self.assertEqual((both.rows, both.conflicts), (there, ()))


class TestSharedComposers(unittest.TestCase):
    """兩台都離線時加了同一位作曲家"""

    def test_a_composer_added_on_both_sides_becomes_the_one_on_google(self):
        here = {**content(SHEET_COMPOSERS, c1={"name": "鄧雨賢"}, c2={"name": "黃貽鈞"}), SHEET_PIECES: content(
            p1={"title": "望春風", "composer_id": "c1"}, p2={"title": "花好月圓", "composer_id": "c2"},
        )[SHEET_PIECES]}
        rows = with_shared_composers(content(), here, content(SHEET_COMPOSERS, c9={"name": "鄧雨賢", "name_short": "鄧"}))
        self.assertEqual(list(rows[SHEET_COMPOSERS]), ["c2", "c9"])
        self.assertEqual([row["composer_id"] for row in rows[SHEET_PIECES].values()], ["c9", "c2"])

    def test_renaming_one_and_adding_another_under_the_old_name_keeps_both(self):
        old = whole(composers={"c1": {"name": "王建民"}}, pieces={"p1": {"composer_id": "c1"}})
        here = whole(
            composers={"c1": {"name": "王建民（二胡）", "era": "1956"}, "c2": {"name": "王建民"}},
            pieces={"p1": {"composer_id": "c1"}, "p2": {"composer_id": "c2"}},
        )
        both = reconciled(here, {}, old, old).both
        self.assertEqual([(row["name"], row["era"]) for row in both.rows[SHEET_COMPOSERS].values()], [("王建民（二胡）", "1956"), ("王建民", "")])
        self.assertEqual([row["composer_id"] for row in both.rows[SHEET_PIECES].values()], ["c1", "c2"])

    def test_one_renamed_there_is_not_the_same_any_more(self):
        old = whole(composers={"c1": {"name": "王建民"}})
        here = whole(composers={"c1": {"name": "王建民"}, "c2": {"name": "王建民"}}, pieces={"p2": {"composer_id": "c2"}})
        there = whole(composers={"c1": {"name": "王建民（二胡）"}})
        both = reconciled(here, {}, old, there).both
        self.assertEqual([row["name"] for row in both.rows[SHEET_COMPOSERS].values()], ["王建民（二胡）", "王建民"])

    def test_one_deleted_while_a_new_piece_was_added_stays(self):
        old = whole(composers={"c1": {"name": "鄧雨賢"}})
        added, deleted = whole(composers={"c1": {"name": "鄧雨賢"}}, pieces={"p1": {"composer_id": "c1"}}), whole()
        for here, there in ((added, deleted), (deleted, added)):
            both = reconciled(here, {}, old, there).both
            google = written(there, outgoing(both, there))
            self.assertEqual((list(both.rows[SHEET_COMPOSERS]), list(google[SHEET_COMPOSERS]), both.conflicts), (["c1"], ["c1"], ()))


class TestTakenIn(unittest.TestCase):
    """收進了什麼"""

    def test_it_says_which_rows_and_what_was_there_before(self):
        old = content(p1={"title": "一"}, p2={"title": "二"}, p3={"title": "三"}, p4={"title": "四"})
        here = content(p1={"title": "一", "notes": "這裡"}, p2={"title": "二"}, p3={"title": "三"}, p4={"title": "四"})
        there = content(p1={"title": "壹"}, p2={"title": "二"}, p4={"title": "四", "changed_by": "別台"}, p5={"title": "五"})
        taken = with_taken(Taken(), here, reconciled(here, {}, old, there).both.rows, old, there)
        found = {each.row_id: each for each in taken.on_computer.changes}
        self.assertEqual(found.keys(), {"p1", "p3", "p5"})
        self.assertEqual((found["p1"].before, found["p1"].after), ({"title": "一"}, {"title": "壹"}))
        self.assertEqual((found["p3"].after, found["p5"].before), (None, None))


if __name__ == "__main__":
    unittest.main()
