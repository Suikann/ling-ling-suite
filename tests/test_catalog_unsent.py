# -*- coding: utf-8 -*-
"""
還沒送到 Google 的：要寫哪幾格、送的時候人又改了、回應沒收到
"""
import itertools
import os
import random
import sys
import unittest
from dataclasses import replace
from types import MappingProxyType

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_conflicts import Conflict
from core.catalog_constants import CHANGED_ON_SHEET, SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PIECES
from core.catalog_merge import Merged, merged
from core.catalog_models import DriveFile
from core.catalog_reconcile import reconciled
from core.catalog_renames import given_names
from core.catalog_same_moves import same_moves
from core.catalog_scores import SeenContent
from core.catalog_shared_scores import renumbered
from core.catalog_state import CatalogState
from core.catalog_steps import Spot
from core.catalog_undo import step_between
from core.catalog_unsent import acknowledged, outgoing, settled, unsent_places, without_unseen, written
from core.catalog_unsent_scores import held_parts, wanted_uploads, with_changes, with_merged, with_uploaded, without_ours
from core.file_owners import one_owner_each
from tests.test_catalog_merge import content, whole


def pieces(rows: dict) -> dict:
    """曲目 → 有填的欄"""
    return {row_id: {key: value for key, value in row.items() if value and key != "id"} for row_id, row in rows[SHEET_PIECES].items()}


class TestSending(unittest.TestCase):
    """送一次"""

    def test_only_what_changed_here_is_written(self):
        old = content(p1={"title": "一"}, p2={"title": "二"}, p3={"title": "三"})
        here = content(p1={"title": "一", "notes": "這裡"}, p2={"title": "二"}, p9={"title": "新的"})
        there = content(p1={"title": "壹"}, p2={"title": "二"}, p3={"title": "三"})
        both = merged(old, here, there)
        out = outgoing(both, there)
        self.assertEqual((out.cells, list(out.added[SHEET_PIECES]), out.removed), (
            {SHEET_PIECES: {"p1": {"notes": "這裡"}}}, ["p9"], {SHEET_PIECES: {"p3"}},
        ))
        done = settled(here, here, both, out, old, there)
        self.assertEqual(pieces(written(there, out)), {"p1": {"title": "壹", "notes": "這裡"}, "p2": {"title": "二"}, "p9": {"title": "新的"}})
        self.assertEqual((pieces(done.rows), unsent_places(done.base, done.rows)), (pieces(written(there, out)), set()))

    def test_a_cell_changed_on_both_sides_is_not_written(self):
        old, here, there = (content(p1={"title": title}) for title in ("春", "夏", "秋"))
        both = merged(old, here, there)
        self.assertTrue(outgoing(both, there).is_empty)
        self.assertEqual(unsent_places(both.base, both.rows, both.conflicts), set())
        self.assertEqual(unsent_places(both.base, both.rows), {(SHEET_PIECES, "p1")})

    def test_a_score_whose_content_is_not_there_yet_is_held_back(self):
        old = {"drive_file_id": "f1", "file_name": "甲.pdf", "md5": "m1"}
        before, here = content(SHEET_PARTS, t1=old), content(SHEET_PARTS, t1={**old, "md5": "m2", "notes": "換過"})
        both = merged(before, here, before)
        self.assertEqual(outgoing(both, before, {"t1"}).cells, {SHEET_PARTS: {"t1": {"notes": "換過"}}})
        self.assertEqual(outgoing(both, before).cells, {SHEET_PARTS: {"t1": {"notes": "換過", "md5": "m2"}}})

    def test_a_row_known_only_by_the_cells_that_were_sent_still_says_which_one_it_is(self):
        there = {"p1": {"title": "望春風", "notes": "適合迎新", "changed_by": "別台"}}
        known = acknowledged(content(), {SHEET_PIECES: {"p1": {"notes": "適合迎新"}}}, content(**there))
        self.assertEqual({key: value for key, value in known[SHEET_PIECES]["p1"].items() if value}, {"id": "p1", "notes": "適合迎新"})

    def test_a_row_deleted_on_both_sides_after_only_part_of_it_was_sent_is_still_counted(self):
        sent = {SHEET_MOVEMENTS: {"m1": {"sort_order": "2"}}}
        self.assertEqual(len(unsent_places(content(), content(), sent=sent)), 1)

    def test_the_places_are_counted_the_way_a_person_would(self):
        here = {
            **content(p1={"title": "望春風", "composer_id": "c1"}),
            SHEET_COMPOSERS: content(SHEET_COMPOSERS, c1={"name": "鄧雨賢"})[SHEET_COMPOSERS],
            SHEET_EDITIONS: content(SHEET_EDITIONS, e1={"piece_id": "p1"})[SHEET_EDITIONS],
            SHEET_PARTS: content(SHEET_PARTS, t1={"edition_id": "e1"}, t2={"edition_id": "e1"})[SHEET_PARTS],
        }
        self.assertEqual(unsent_places(content(), here), {(SHEET_PIECES, "p1"), (SHEET_PARTS, "t1"), (SHEET_PARTS, "t2")})


class TestChangedWhileSending(unittest.TestCase):
    """送的時候人還在改"""

    def after(self, old: dict, sent: dict, there: dict, now: dict):
        """送出 sent 之後，這台電腦已經是 now"""
        both = merged(old, sent, there)
        return settled(sent, now, both, outgoing(both, there), old, there)

    def test_what_was_typed_meanwhile_stays_and_goes_next_time(self):
        done = self.after(content(p1={"title": "春"}), content(p1={"title": "夏"}), content(p1={"title": "春"}), content(p1={"title": "秋"}))
        self.assertEqual((pieces(done.rows), pieces(done.base), done.conflicts), ({"p1": {"title": "秋"}}, {"p1": {"title": "夏"}}, ()))

    def test_a_cell_that_also_changed_there_is_asked_about(self):
        done = self.after(content(p1={"title": "春"}), content(p1={"title": "春", "notes": "這裡"}), content(p1={"title": "冬"}), content(
            p1={"title": "秋", "notes": "這裡"},
        ))
        self.assertEqual((pieces(done.rows)["p1"]["title"], pieces(done.base)["p1"]["title"]), ("秋", "春"))
        self.assertEqual([each.keys for each in done.conflicts], [("title",)])

    def test_a_row_deleted_there_and_changed_here_meanwhile_is_asked_about(self):
        done = self.after(content(p1={"title": "春"}), content(p1={"title": "春"}), content(), content(p1={"title": "秋"}))
        self.assertEqual((pieces(done.rows), pieces(done.base)), ({"p1": {"title": "秋"}}, {"p1": {"title": "春"}}))
        self.assertEqual([each.keys for each in done.conflicts], [()])

    def test_a_row_put_back_meanwhile_that_is_different_there_is_asked_about_until_it_is_settled(self):
        """送的時候這台沒有那一列，送到一半復原放了回來；別台也放回來、又改過：下次照樣要人選，不會無聲蓋掉別台的"""
        def side(**part: str) -> dict:
            """「望春風」兩個樂章，有給的話連同一個聲部"""
            return whole(
                pieces={"p1": {"title": "望春風"}}, editions={"e1": {"piece_id": "p1"}},
                movements={"m1": {"piece_id": "p1"}, "m2": {"piece_id": "p1"}},
                parts={"t1": {"edition_id": "e1", "movement_id": "m1", "instrument_name": "梆笛", **part}} if part else {},
            )
        for keys, mine, theirs in (
            (("movement_id",), {"movement_id": "m1"}, {"movement_id": "m2"}),
            (("notes",), {"notes": "這台寫的"}, {"notes": "別台寫的"}),
            (("headcount_min", "headcount_max", "headcount_open_ended"), {"headcount_min": "1"}, {"headcount_min": "2"}),
            (("drive_file_id", "file_name", "md5"), {"md5": "這台的"}, {"md5": "別台的", "drive_file_id": "f1", "file_name": "梆笛.pdf"}),
        ):
            with self.subTest(keys=keys):
                there = side(**theirs)
                found = reconciled(side(), {}, side(), there)
                done = settled(found.rows, side(**mine), found.both, outgoing(found.both, found.remote), found.base, found.remote)
                for _time in range(3):  # 之後讀幾次都還在問
                    self.assertEqual([each.keys for each in done.conflicts], [keys])
                    self.assertTrue(outgoing(done, there).is_empty)
                    done = reconciled(done.rows, {}, done.base, there, done.conflicts).both


class TestNoAnswer(unittest.TestCase):
    """寫進去了，回應沒收到"""

    def test_what_arrived_is_ours_even_when_it_was_changed_again_here(self):
        old, sent = content(p1={"title": "春"}), content(p1={"title": "夏"}, p9={"title": "新的"})
        out = outgoing(merged(old, sent, old), old)
        there = written(old, out)
        now = content(p1={"title": "秋"}, p9={"title": "又改了"})
        both = merged(acknowledged(old, out.sent, there), now, there)
        self.assertEqual((both.conflicts, pieces(both.rows)), ((), pieces(now)))
        self.assertEqual(outgoing(both, there).cells, {SHEET_PIECES: {"p1": {"title": "秋"}, "p9": {"title": "又改了"}}})

    def test_what_did_not_arrive_is_still_to_send(self):
        old, here = content(p1={"title": "春"}), content(p1={"title": "夏"}, p9={"title": "新的"})
        out = outgoing(merged(old, here, old), old)
        self.assertEqual(acknowledged(old, out.sent, old), old)

    def test_what_someone_changed_after_it_arrived_comes_in(self):
        old, here = content(), content(p9={"title": "新的"})
        out = outgoing(merged(old, here, old), old)
        there = content(p9={"title": "那邊改的"})
        both = merged(acknowledged(old, out.sent, there), here, there)
        self.assertEqual((pieces(both.rows), both.conflicts), ({"p9": {"title": "那邊改的"}}, ()))

    def test_two_folders_of_a_movement_written_down_as_one_stay_so(self):
        """兩台各替同一個樂章建了資料夾，記成一個、另一個的要搬過來：再讀到自己寫的那一格時，不會蓋回這台原本的那一個。版本那一列
        上次同步時就有的、還沒有的（兩台都放回來的）都是"""
        def side(cell: str) -> dict:
            """「望春風」的一個版本，樂章資料夾那一格這樣寫"""
            return whole(
                pieces={"p1": {"title": "望春風"}}, movements={"m1": {"piece_id": "p1"}},
                editions={"e1": {"piece_id": "p1", "drive_folder_id": "home", "movement_folders": cell}},
            )
        mine, there = side('{"m1": "這台建的"}'), side('{"m1": "別台建的"}')
        without = {**side(""), SHEET_EDITIONS: {}}
        for base in (side(""), side('{"m1": "以前的"}'), without):
            with self.subTest(base=base[SHEET_EDITIONS]):
                found = reconciled(mine, {}, base, there)
                out = outgoing(found.both, found.remote)
                after = written(there, out)
                self.assertEqual(after[SHEET_EDITIONS]["e1"]["movement_folders"], '{"m1": "別台建的?這台建的"}')
                again = reconciled(found.rows, out.sent, found.base, after)
                self.assertEqual((again.both.rows, again.both.conflicts), (after, ()))
                self.assertTrue(outgoing(again.both, again.remote).is_empty)

    def test_an_edition_named_and_then_deleted_on_both_sides_is_still_counted(self):
        """補上版本名稱、沒收到回應，那個版本兩邊都刪掉了：只剩送過的那一欄，不知道是哪一首的"""
        sent = {SHEET_EDITIONS: {"e1": {"edition_label": "手抄譜"}}}
        self.assertEqual(len(unsent_places(content(), content(), sent=sent)), 1)


class TestOnDrive(unittest.TestCase):
    """讀到 Drive 上的內容是這台電腦剛換上去的"""

    def test_it_is_not_taken_for_someone_else_even_before_the_row_is_known_to_be_there(self):
        """放回去的那一列寫進去了、回應沒收到，這時換了譜又復原：base 裡還沒有這一列"""
        state = replace(CatalogState.empty("zh_TW"), known_on_drive={"t1": ["新的"]})
        seen = {"t1": SeenContent("f1", "原本的", "新的"), "t2": SeenContent("f2", "原本的", "別人換的")}
        found = without_ours(seen, state, content(), frozenset())
        self.assertEqual((found["t1"].drive, found["t2"].drive), ("原本的", "別人換的"))


class TestScoreTakenOff(unittest.TestCase):
    """聲部留著、只拿掉譜（再切時這次不是它的）：原本的檔可能已經在 Drive 上，放回來時要接得上"""

    def state(self, uploads=None, known=None, **part: str) -> CatalogState:
        """「梆笛」一列，這幾格有填；版本 e1 也在"""
        rows = {
            **content(p1={"title": "望春風"}),
            SHEET_EDITIONS: content(SHEET_EDITIONS, e1={"piece_id": "p1"})[SHEET_EDITIONS],
            SHEET_PARTS: content(SHEET_PARTS, t1={"edition_id": "e1", "instrument_name": "梆笛", **part})[SHEET_PARTS],
        }
        return CatalogState("zh_TW", rows, uploads=uploads or {}, known_on_drive=known or {})

    def changed(self, before: CatalogState, **part: str) -> CatalogState:
        """人改成這樣之後"""
        return with_changes(before, self.state(**part).rows, None, lambda _md5: True)

    def test_the_file_it_had_is_remembered_and_found_again(self):
        off = self.changed(self.state(drive_file_id="f1", file_name="甲.pdf", md5="m1"))
        self.assertEqual((off.uploads, off.known_on_drive), ({"t1": "f1"}, {"t1": ["m1"]}))
        back = self.changed(off, md5="m1")
        upload, = wanted_uploads(back, None)
        self.assertEqual((upload.file_id, upload.md5), ("f1", "m1"))

    def test_another_content_replaces_the_one_in_that_file(self):
        """檔裡是拿掉之前的內容：認得出是這台電腦放的，換得掉"""
        upload, = wanted_uploads(self.changed(self.changed(self.state(drive_file_id="f1", md5="m1")), md5="m2"), None)
        self.assertEqual((upload.file_id, upload.replaces), ("f1", ("m1",)))

    def test_a_file_not_known_to_have_arrived_is_remembered_too(self):
        """跟 Drive 要過 ID、還沒收到傳好了的回應"""
        off = self.changed(self.state({"t1": "f1"}, md5="m1"))
        self.assertEqual((off.uploads, off.known_on_drive), ({"t1": "f1"}, {"t1": ["m1"]}))

    def test_without_a_file_there_is_nothing_to_remember(self):
        self.assertEqual(self.changed(self.state({"t1": ""}, md5="m1")).uploads, {})

    def test_nothing_is_sent_while_it_has_no_score(self):
        self.assertEqual(wanted_uploads(self.changed(self.state(drive_file_id="f1", md5="m1")), None), [])

    def test_a_score_that_arrives_after_it_was_taken_off_is_not_put_back(self):
        sending = self.state({"t1": "f1"}, md5="m1")
        upload, = wanted_uploads(sending, None)
        arrived = with_uploaded(self.changed(sending), upload, DriveFile("f1", "甲.pdf", md5="m1"))
        self.assertEqual(arrived.rows[SHEET_PARTS]["t1"]["drive_file_id"], "")
        self.assertEqual((arrived.uploads, arrived.known_on_drive), ({"t1": "f1"}, {"t1": ["m1"]}))

    def test_a_file_that_now_belongs_to_another_voice_is_not_used_again(self):
        """譜連同登記的檔給了「曲笛」（舊版登記、不知道內容的這樣換）：「梆笛」之後放上別的，不能寫進同一個檔"""
        def of(given: dict, taker: dict) -> dict:
            """「梆笛」與「曲笛」各是這樣"""
            rows = self.state(**given).rows
            added = content(SHEET_PARTS, t2={"edition_id": "e1", "instrument_name": "曲笛", **taker})[SHEET_PARTS]
            return {**rows, SHEET_PARTS: {**rows[SHEET_PARTS], **added}}

        def changed(before: CatalogState, given: dict, taker: dict) -> CatalogState:
            """人改成這樣之後"""
            return with_changes(before, of(given, taker), None, lambda _md5: True)
        score = {"drive_file_id": "f1", "md5": "m1"}
        before = CatalogState("zh_TW", of(score, {}))
        for name, state in (
            ("給出去", changed(before, {}, score)), ("先刪掉再給", changed(changed(before, {}, {}), {}, score)),
            ("一起放上別的", changed(before, {"md5": "m2"}, score)),
        ):
            with self.subTest(name=name):
                self.assertNotIn("f1", state.uploads.get("t1", ""))
                filled = changed(state, {"md5": "m2"}, score)
                self.assertEqual([each.file_id for each in wanted_uploads(filled, None) if each.place.part_id == "t1"], [""])
        sending = CatalogState("zh_TW", of({"drive_file_id": "f1", "md5": "m2"}, {}), uploads={"t1": "f1"})
        upload, = wanted_uploads(sending, None)
        arrived = with_uploaded(changed(sending, {"md5": "m3"}, {"drive_file_id": "f1", "md5": "m2"}), upload, DriveFile("f1", "甲.pdf", md5="m2"))
        self.assertEqual(arrived.rows[SHEET_PARTS]["t1"]["drive_file_id"], "", "傳到一半時給了別人")

    def test_a_score_taken_off_on_the_other_computer_is_found_again_too(self):
        before = self.state(drive_file_id="f1", md5="m1")
        off = with_merged(before, self.state().rows, self.state().rows, lambda _md5: False)
        self.assertEqual(off.uploads, {"t1": "f1"})
        back = with_merged(off, self.state(md5="m1").rows, self.state(md5="m1").rows, lambda _md5: False)
        self.assertEqual([upload.file_id for upload in wanted_uploads(back, None)], ["f1"])

    def test_one_redone_to_before_it_was_registered_is_connected_again(self):
        """放好、登記了之後復原，再重做：重做回來的是還沒登記的樣子，內容一樣，要接回那個檔"""
        now = self.state(drive_file_id="f1", md5="m1")
        again = with_changes(now, self.state(md5="m1").rows, now.rows, lambda _md5: True)
        self.assertEqual([upload.file_id for upload in wanted_uploads(again, now.rows)], ["f1"])

    def test_a_score_replaced_before_it_went_up_is_sent_when_the_other_computer_puts_it_back(self):
        """這台放了 m1、還沒傳就換成 m2 傳上去；別台把 m1 那時的一列放回來：只有這台有 m1，由這台傳"""
        now, there = self.state(drive_file_id="f1", md5="m2"), self.state(md5="m1", changed_by="甲").rows
        for device, is_here, expected in (("甲", True, [""]), ("乙", True, []), ("甲", False, [])):
            with self.subTest(device=device, is_here=is_here):
                back = with_merged(now, there, there, lambda _md5, is_here=is_here: is_here, device)
                self.assertEqual([upload.file_id for upload in wanted_uploads(back, there)], expected)


class TestNamesGiven(unittest.TestCase):
    """這台在 Drive 上取過的檔名（core/catalog_renames.py 的 given_names）：之後登記的又成了別台寫的，才知道要回頭看"""

    def test_one_that_was_already_registered_counts_too(self):
        """移走又復原的，登記的檔名本來就是現在該叫的：改好了也算這台取的，不然別台同時改了它，Drive 上會留著舊的"""
        rows = content(SHEET_PARTS, t1={"drive_file_id": "f1", "file_name": "乙.pdf"}, t2={"drive_file_id": "f2", "file_name": "丙.pdf"})
        before = CatalogState("zh_TW", rows, renaming={"file/t1": ["甲.pdf"], "file/t9": ["丁.pdf"], "place/t2": ["d1"]})
        self.assertEqual(given_names(before, replace(before, renaming={})), {"file/t1": "乙.pdf"})
        self.assertEqual(given_names(before, before), {})
        uploaded = content(SHEET_PARTS, t1={"drive_file_id": "f1", "file_name": "乙.pdf"}, t2={"drive_file_id": "f2", "file_name": "戊.pdf"})
        self.assertEqual(given_names(before, replace(before, rows=uploaded)), {"file/t2": "戊.pdf"})


class TestHeldBack(unittest.TestCase):
    """登記的檔先不寫進試算表的是哪幾列（held_parts）"""

    def test_where_it_came_from_waits_only_when_others_can_still_see_it_there(self):
        """t2 要換成 m1、還沒傳好：原本放著 m1 的 t1 讓出來了就等它；檔裡換成別的、試算表沒有登記檔、內容還是 m1 的不等"""
        def held(there: dict, mine: dict, uploads: dict = {"t2": "f2"}, asked: bool = False) -> set:
            """試算表上的 t1 與這台的 t1；這台的是 None 時整列拿掉了"""
            sheet = content(SHEET_PARTS, t1={"edition_id": "e1", **there}, t2={"edition_id": "e2", "md5": "m2", "drive_file_id": "f2"})
            left = {"t1": {"edition_id": "e1", **mine}} if mine is not None else {}
            rows = {
                **content(SHEET_PARTS, **left, t2={"edition_id": "e2", "md5": "m1", "drive_file_id": "f2"}),
                SHEET_EDITIONS: content(SHEET_EDITIONS, **{each: {} for each in editions})[SHEET_EDITIONS],
            }
            conflicts = (Conflict(SHEET_PARTS, ("t2",), ("md5",), (), {}),) if asked else ()
            return held_parts(CatalogState("zh_TW", rows, uploads=uploads), sheet, conflicts)
        editions = ("e1", "e2")
        old = {"md5": "m1", "drive_file_id": "f1"}
        self.assertEqual(held(old, {}), {"t1", "t2"})
        for name, there, mine in (
            ("對調", old, {"md5": "m2", "drive_file_id": "f1"}), ("沒有登記檔", {"md5": "m1"}, {}),
            ("另外一列也是 m1", {"md5": "m1"}, {"md5": "m1", "drive_file_id": "f1"}), ("換了檔，內容一樣", old, {"md5": "m1", "drive_file_id": "f3"}),
        ):
            with self.subTest(name):
                self.assertEqual(held(there, mine), {"t2"})
        self.assertEqual(held(old, None), {"t1", "t2"}, "多出來的那一列復原時整列拿掉：先不刪")
        self.assertEqual((held(old, {}, uploads={}), held(old, {}, uploads={}, asked=True)), (set(), {"t1"}), "移去的那一列還在等人選")
        editions = ("e2",)
        self.assertEqual(held(old, None), {"t2"}, "整首都刪了的不等")
        editions = ("e1", "e2")
        self.assertEqual(held({**old, "movement_id": "m1"}, None), {"t2"}, "樂章一起刪了的不等")

    def test_a_row_held_back_is_not_removed_yet(self):
        """先不刪的那一列不寫、也不算還沒送的"""
        there = content(SHEET_PARTS, t1={"md5": "m1", "drive_file_id": "f1"})
        out = outgoing(Merged(content(), there), there, {"t1"})
        self.assertTrue(out.is_empty)
        self.assertEqual(unsent_places(there, content(), held={"t1"}), set())

    def test_a_moved_file_not_looked_at_yet_waits_together_with_where_it_came_from(self):
        """問過 Drive 之後才把 t1 的譜移到 t2：兩列下次一起寫；別的改動照寫"""
        there = content(SHEET_PARTS, t1={"md5": "m1", "drive_file_id": "f1"}, t3={"md5": "m3", "drive_file_id": "f3"})
        here = content(SHEET_PARTS, t1={"notes": "改了備註"}, t2={"md5": "m1", "drive_file_id": "f1"}, t3={})
        out = outgoing(Merged(here, there), there)
        seen = without_unseen(out, there, {"f3"})
        self.assertEqual((dict(seen.cells[SHEET_PARTS]), seen.added[SHEET_PARTS]), ({
            "t1": {"notes": "改了備註"}, "t3": {"md5": "", "drive_file_id": "", "file_name": ""},
        }, {}))
        self.assertEqual(without_unseen(out, there, {"f1", "f3"}), out)
        combined = {**here, SHEET_PARTS: {row_id: row for row_id, row in here[SHEET_PARTS].items() if row_id != "t1"}}
        self.assertEqual(without_unseen(outgoing(Merged(combined, there), there), there, {"f3"}).removed[SHEET_PARTS], frozenset())


class TestOneOwnerEach(unittest.TestCase):
    """一個 Drive 檔只歸分譜的一列（core/file_owners.py）"""

    OLD = {"drive_file_id": "f1", "file_name": "甲.pdf", "md5": "m1", "edition_id": "e1"}
    NEW, NONE = {**OLD, "md5": "m2"}, {"edition_id": "e1"}
    OWN = {**OLD, "drive_file_id": "", "file_name": ""}  # 不登記它了，內容另外傳

    def settled(self, rows: dict, before: dict, sheet: dict, is_here: bool = True, undecided: set = frozenset()) -> dict:
        """換上 rows 之後，每一列登記的（檔，內容）；這台是「這台」"""
        found = one_owner_each(*(content(SHEET_PARTS, **side) for side in (rows, before, sheet)), lambda _md5: is_here, "這台", undecided)
        return {row_id: (row["drive_file_id"], row["md5"]) for row_id, row in found[SHEET_PARTS].items()}

    def test_the_file_goes_along_with_the_score(self):
        self.assertEqual(self.settled({"t1": self.NONE, "t2": self.OLD}, {"t1": self.OLD}, {"t1": self.OLD}), {"t1": ("", ""), "t2": ("f1", "m1")})

    def test_one_replaced_by_another_computer_stays_with_the_old_voice(self):
        """別台替原本那一列換了譜，或移過來之後內容又換過：檔裡的、試算表上寫的不是這一份"""
        for rows, sheet in (({"t2": self.OLD}, {"t1": self.NEW}), ({"t1": self.NONE, "t2": self.NEW}, {"t1": self.OLD})):
            self.assertEqual(self.settled(rows, {"t1": self.OLD}, sheet)["t2"], ("", rows["t2"]["md5"]))

    def test_one_that_may_still_go_back_is_not_waited_for(self):
        """原本那一列還沒選好：檔歸誰還不知道，移過去的那一份另外傳，不等人選"""
        self.assertEqual(self.settled({"t2": self.OLD}, {"t1": self.OLD}, {"t1": self.OLD}, undecided={"t1"})["t2"], ("", "m1"))

    def test_what_comes_back_does_not_take_it_from_where_it_is_now(self):
        """移過去、寫進試算表了，別台在那裡換了譜；這台復原，原本那一列另外傳"""
        now = {"t1": self.NONE, "t2": self.NEW}
        self.assertEqual(self.settled({"t1": self.OLD, "t2": self.NEW}, now, now), {"t1": ("", "m1"), "t2": ("f1", "m2")})

    def test_two_computers_each_moved_it(self):
        """別台的已經在試算表上：這台放的那一列讓出來"""
        rows = {"t2": self.OLD, "t3": self.OLD}
        self.assertEqual(self.settled(rows, {"t2": self.OLD}, {"t3": self.OLD}), {"t2": ("", "m1"), "t3": ("f1", "m1")})
        both = {"t2": {**self.OLD, "changed_by": "這台"}, "t3": {**self.OLD, "changed_by": "別台"}}
        self.assertEqual(self.settled(both, {"t2": self.OLD}, both), {"t2": ("", "m1"), "t3": ("f1", "m1")})

    def test_what_was_shared_stays_shared(self):
        """人在試算表上貼了同一個連結；刪掉又放回來的也是"""
        pasted = {row_id: {**self.OLD, "changed_by": CHANGED_ON_SHEET} for row_id in ("t1", "t2")}
        self.assertEqual(self.settled(pasted, {"t1": self.OLD}, pasted), dict.fromkeys(("t1", "t2"), ("f1", "m1")))
        both = {"t1": self.OLD, "t2": self.OLD}
        self.assertEqual(self.settled(both, {"t1": self.NONE, "t2": self.OLD}, {"t1": self.NONE, "t2": self.OLD}), dict.fromkeys(("t1", "t2"), ("f1", "m1")))

    def test_without_the_content_there_is_nothing_to_send(self):
        """內容不在這台：檔裡是同一份就先共用，不是的話放不回來，維持換之前的"""
        rows, now = {"t1": self.OLD, "t2": self.NEW}, {"t1": self.NONE, "t2": self.NEW}
        self.assertEqual(self.settled(rows, now, now, is_here=False), {"t1": ("", ""), "t2": ("f1", "m2")})
        self.assertEqual(self.settled({"t2": self.OLD, "t3": self.OLD}, {"t2": self.OLD}, {"t3": self.OLD}, is_here=False)["t2"], ("f1", "m1"))

    def test_a_file_given_up_is_not_taken_again(self):
        """讓出去的檔在試算表上還是別列的：不接回去，不然每合一次又放掉一次，停不下來"""
        rows = {
            **content(p1={"title": "望春風"}), SHEET_EDITIONS: content(SHEET_EDITIONS, e1={"piece_id": "p1"})[SHEET_EDITIONS],
            SHEET_PARTS: content(SHEET_PARTS, t1=self.NONE, t2=self.NEW)[SHEET_PARTS],
        }
        before = CatalogState("zh_TW", rows, uploads={"t2": "f1"}, known_on_drive={"t2": ["m1"]})
        after = {**rows, SHEET_PARTS: content(SHEET_PARTS, t1=self.NONE, t2={**self.OWN, "md5": "m2"})[SHEET_PARTS]}
        found = with_merged(before, after, content(SHEET_PARTS), lambda _md5: True, sheet=content(SHEET_PARTS, t1=self.OLD))
        self.assertEqual((found.uploads["t2"], found.known_on_drive.get("t2")), ("", None))


class TestSameMove(unittest.TestCase):
    """兩台同時把同一份移到同一首：這台還沒送的那一列換成別台那一列的編號（core/catalog_same_moves.py）"""

    PART = {"edition_id": "e2", "instrument_name": "琵琶", "md5": "m1", "drive_file_id": "f1"}

    def test_which_rows_are_the_same(self):
        """內容、聲部、那首與檔都一樣，或別台的檔還沒登記；別的檔、別的聲部、已經送過的不算"""
        def same(there: dict, mine: dict = MappingProxyType({}), base: dict = MappingProxyType({})) -> dict:
            """這台加了 t8，別台加了 t9"""
            sides = ({**base}, {"t8": {**self.PART, **mine}, **base}, {"t9": {**self.PART, **there}, **base})
            return same_moves(*(content(SHEET_PARTS, **side) for side in sides))
        self.assertEqual(same({}), {"t8": "t9"})
        self.assertEqual(same({"drive_file_id": "", "headcount_min": "2"}), {"t8": "t9"})
        for name, there, mine in (
            ("另一個檔", {"drive_file_id": "f2"}, {}), ("別的內容", {"md5": "m2"}, {}), ("別的聲部", {"instrument_name": "柳琴"}, {}),
            ("別的版本", {"edition_id": "e3"}, {}), ("這台還沒有檔", {}, {"drive_file_id": ""}),
        ):
            with self.subTest(name):
                self.assertEqual(same(there, mine), {})
        self.assertEqual(same_moves(*(content(SHEET_PARTS, **side) for side in (
            {}, {"t7": self.PART, "t8": self.PART}, {"t9": self.PART},
        ))), {"t7": "t9"}, "一份只對一份")

    def test_the_row_is_renamed_wherever_it_is_kept(self):
        """復原、要傳的、檔裡是什麼…都換成新的編號"""
        before, after = (content(SHEET_PARTS, **side) for side in ({}, {"t8": self.PART}))
        step = step_between(before, after, Spot(part_id="t8"))
        state = CatalogState(
            "zh_TW", after, uploads={"t8": "f1"}, known_on_drive={"t8": ["m1"]}, steps=(step,), undone=(step,), named={"file/t8": "琵琶.pdf"},
        )
        found = renumbered(state, {"t8": "t9"})
        self.assertNotIn("t8", repr(found))
        self.assertEqual(renumbered(found, {"t9": "t8"}), state)


class TestTwoComputersAtRandom(unittest.TestCase):
    """兩台電腦各自亂改、輪流送、回應有時候沒收到：不該有的事一件都沒有"""

    def test_nothing_is_ever_lost_without_being_asked_about(self):
        for seed in range(300):
            with self.subTest(seed=seed):
                self.run_once(random.Random(seed))

    def run_once(self, chance: random.Random):
        """各改各的列：一定都不衝突，最後兩邊跟 Google 都一樣，而且是每一格最後改的值"""
        google = content(p1={"title": "一"}, p2={"title": "二"})
        computers = [{"base": google, "rows": google, "sent": {}} for _ in range(2)]
        expected, texts = {}, itertools.count()

        def change(number: int):
            """第幾台改一格：同一格只有一台會改"""
            row_id, key = chance.choice(("p1", "p2")), ("notes", "genre")[number]
            each, value = computers[number], f"字{next(texts)}"
            rows = each["rows"][SHEET_PIECES]
            each["rows"] = {**each["rows"], SHEET_PIECES: {**rows, row_id: {**rows[row_id], key: value}}}
            expected[(row_id, key)] = value

        def send(number: int, answers: bool, quiet: bool = False):
            """第幾台送一次；送的時候人有時候又改了，quiet 時沒有"""
            nonlocal google
            each = computers[number]
            base = acknowledged(each["base"], each["sent"], google)
            before = each["rows"]
            both = merged(base, before, google)
            self.assertEqual(both.conflicts, ())
            out = outgoing(both, google)
            there, google = google, written(google, out)
            if not quiet and chance.random() < 0.4:
                change(number)
            if not answers:
                each.update(base=base, sent=out.sent)
                return
            done = settled(before, each["rows"], both, out, base, there)
            self.assertEqual(done.conflicts, ())
            each.update(base=done.base, rows=done.rows, sent={})
        for _step in range(12):
            number = chance.randrange(2)
            if chance.random() < 0.5:
                change(number)
            else:
                send(number, answers=chance.random() < 0.6)
        for number in (0, 1, 0, 1, 0, 1):
            send(number, answers=True, quiet=True)
        for each in computers:
            self.assertEqual(unsent_places(each["base"], each["rows"]), set())
        rows = [pieces(each["rows"]) for each in computers]
        self.assertEqual(rows, [pieces(google)] * 2)
        self.assertEqual({(row_id, key): rows[0][row_id][key] for row_id, key in expected}, expected)

    def test_nothing_is_written_over_a_value_this_computer_has_not_seen(self):
        for seed in range(400):
            with self.subTest(seed=seed):
                self.run_over_each_other(random.Random(seed))

    def run_over_each_other(self, chance: random.Random):
        """兩台改同樣的幾列：改一格、加一列、刪一列、重排；寫下去的每一格，寫之前 Google 上的都是這台電腦看過的"""
        voices = {name: {"edition_id": "e1", "instrument_name": name, "sort_order": str(number)} for number, name in enumerate("甲乙丙丁", 1)}
        google = content(SHEET_PARTS, **voices)
        computers = [{"base": google, "rows": google, "sent": {}} for _ in range(2)]
        names = itertools.count()

        def change(each: dict):
            """一台電腦上做一件事"""
            rows = dict(each["rows"][SHEET_PARTS])
            kind = chance.choice(("cell", "cell", "add", "remove", "move"))
            if kind == "add" or not rows:
                name = f"新{next(names)}"
                rows[name] = {**content(SHEET_PARTS, x={})[SHEET_PARTS]["x"], "id": name, "edition_id": "e1", "sort_order": str(len(rows) + 1)}
            elif kind == "cell":
                row_id = chance.choice(list(rows))
                rows[row_id] = {**rows[row_id], chance.choice(("notes", "status", "headcount_min")): f"字{next(names)}"}
            elif kind == "remove":
                del rows[chance.choice(list(rows))]
            else:
                order = list(rows)
                chance.shuffle(order)
                rows = {row_id: {**row, "sort_order": str(order.index(row_id) + 1)} for row_id, row in rows.items()}
            each["rows"] = {**each["rows"], SHEET_PARTS: rows}

        def send(each: dict, answers: bool):
            """一台電腦送一次；沒有人在改的話，送完就沒有剩的"""
            nonlocal google
            base = acknowledged(each["base"], each["sent"], google)
            before, both = each["rows"], merged(base, each["rows"], google)
            out = outgoing(both, google)
            for row_id, cells in out.cells.get(SHEET_PARTS, {}).items():
                for key in set(cells) - {"sort_order"}:
                    self.assertEqual(google[SHEET_PARTS][row_id][key], base[SHEET_PARTS][row_id][key])
            for row_id in out.removed.get(SHEET_PARTS, ()):
                theirs, seen = google[SHEET_PARTS][row_id], base[SHEET_PARTS][row_id]
                self.assertEqual({**theirs, "sort_order": ""}, {**seen, "sort_order": ""})
            there, google = google, written(google, out)
            if chance.random() < 0.3:
                change(each)
            if not answers:
                each.update(base=base, sent=out.sent)
                return
            done = settled(before, each["rows"], both, out, base, there)
            if each["rows"] is before:
                self.assertEqual(unsent_places(done.base, done.rows, done.conflicts), set())
            each.update(base=done.base, rows=done.rows, sent={})
        for _step in range(14):
            each = chance.choice(computers)
            if chance.random() < 0.5:
                change(each)
            else:
                send(each, answers=chance.random() < 0.7)


if __name__ == "__main__":
    unittest.main()
