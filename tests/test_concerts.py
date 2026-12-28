# -*- coding: utf-8 -*-
"""
演出（譜庫核心）：開一場、排曲目單、指揮與獨奏、這場人數
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import SHEET_CONCERT_HEADCOUNTS, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PERFORMANCES, SHEET_PIECES
from core.catalog_steps import Area
from core.concert_view import Gone
from core.concerts import Pick
from core.models import Headcount
from core.score_edits import OnHuaXia
from core.voice_edits import NotThere
from services.catalog_core import CatalogCore
from tests.catalog_core_case import CoreTestCase


class ConcertCase(CoreTestCase):
    """幾首可以排進演出的曲目：分樂章的「春天」、整首的「望春風」與「將軍令」"""

    def setUp(self):
        super().setUp()
        self.core = self.open()
        self.spring = self.a_suite(self.core)
        self.breeze = self.a_piece(self.core, "望春風")
        self.general = self.a_piece(self.core, "將軍令")

    def a_piece(self, core: CatalogCore, title: str) -> str:
        """一首整首的，有梆笛 2 人、二胡 I 6 人與沒填人數的大鑼"""
        piece_id = self.import_into(core, self.folder(
            title, f"00-{title}-總譜.pdf", f"01-{title}-梆笛.pdf", f"02-{title}-二胡 I.pdf", f"03-{title}-大鑼.pdf",
        ))
        voices = core.view.piece(piece_id).voices
        core.set_headcount(voices[0].part_id, Headcount(2))
        core.set_headcount(voices[1].part_id, Headcount(6))
        return piece_id

    def a_suite(self, core: CatalogCore) -> str:
        """《春天》組曲：Ⅰ 杜鵑花開、Ⅲ 苗嶺春早、Ⅳ 水鄉綠野，各有高胡 4 人"""
        piece_id = self.import_into(core, self.folder("春天", "春天-總譜.pdf"))

        def plan(edits):
            """沒有匯入樂章的畫面，直接放"""
            row = next(row for row, record in _numbered(edits, SHEET_PIECES) if record["id"] == piece_id)
            edits.set(SHEET_PIECES, row, "form", "組曲")
            for number, (written, name) in enumerate((("1", "杜鵑花開"), ("3", "苗嶺春早"), ("4", "水鄉綠野")), start=1):
                edits.add(SHEET_MOVEMENTS, {"piece_id": piece_id, "movement_number": written, "name": name, "sort_order": str(number)})
        core._change(plan)
        for movement in core.view.pieces[-1].movements:
            part_id = core.add_voice(piece_id, movement.id, "高胡")
            core.set_headcount(part_id, Headcount(4))
        return piece_id

    def movements(self) -> list:
        """「春天」每個樂章的編號"""
        entry = next(piece for piece in self.core.view.pieces if piece.id == self.spring)
        return [each.id for each in entry.movements]

    def a_concert(self, *picks, name: str = "夏季公演 臺北場") -> str:
        """開一場，排進 picks（曲目的編號，或曲目與樂章）"""
        concert_id = self.core.add_concert(name, "2027-07-17", "中山堂")
        if picks:
            self.core.add_to_program(concert_id, [pick if isinstance(pick, tuple) else (pick, "") for pick in picks])
        return concert_id

    def program(self, concert_id: str) -> list:
        """曲目單的一項一項"""
        return [item.text for item in self.core.view.concerts.concert(concert_id).items]

    def rows(self, concert_id: str) -> list:
        """曲目單每一列的編號"""
        return [row.id for row in self.core.view.concerts.concert(concert_id).rows]

    def counts(self, performance_id: str) -> list:
        """一首在這場的（聲部、這場人數、是不是改過）"""
        return [(voice.name, voice.now.stored_text(), voice.is_changed) for voice in self.core.view.concerts.stage(performance_id).voices]

    def edited(self, performance_id: str, **values: str) -> None:
        """直接改演出紀錄的一列：發譜會寫的那幾欄還沒有畫面"""
        def plan(edits):
            """改那一列"""
            row = next(row for row, record in _numbered(edits, SHEET_PERFORMANCES) if record["id"] == performance_id)
            for column, value in values.items():
                edits.set(SHEET_PERFORMANCES, row, column, value)
        self.core._change(plan)


def _numbered(edits, sheet: str) -> list:
    """一張工作表的（列號，那一列）"""
    from core.catalog_rows import numbered_records
    return numbered_records(edits.tables[sheet], sheet)


class TestConcerts(ConcertCase):
    """開一場與它的名稱、日期、場地"""

    def test_a_concert_needs_only_a_name_a_date_and_a_place(self):
        concert_id = self.a_concert()
        entry = self.core.view.concerts.concert(concert_id).entry
        self.assertEqual((entry.name, entry.date, entry.venue), ("夏季公演 臺北場", "2027-07-17", "中山堂"))
        self.assertEqual(self.open().view.concerts.entries, (entry,))

    def test_it_may_have_no_name_yet_and_take_one_back(self):
        concert_id = self.core.add_concert(date="2027-07-17")
        self.core.set_concert(concert_id, name="夏季公演")
        self.assertEqual(self.core.view.concerts.entries[0].name, "夏季公演")
        self.core.set_concert(concert_id, name="")
        self.assertEqual(self.core.view.concerts.entries[0].name, "")

    def test_the_latest_comes_first_and_the_undated_last(self):
        for date in ("2026-12-12", "六月初", "2027-07-17", ""):
            self.core.add_concert(date=date)
        self.assertEqual([entry.date for entry in self.core.view.concerts.entries], ["2027-07-17", "2026-12-12", "六月初", ""])

    def test_deleting_one_takes_its_program_and_undo_brings_all_back(self):
        kept, gone = self.a_concert(self.breeze, name="高雄場"), self.a_concert(self.breeze, self.general)
        flute = self.core.view.piece(self.breeze).voices[0].part_id
        self.core.set_stage_headcount(self.rows(gone)[0], flute, Headcount(0))
        before = self.counts(self.rows(gone)[0])
        self.core.remove_concert(gone)
        self.assertEqual([entry.name for entry in self.core.view.concerts.entries], ["高雄場"])
        self.assertIsNone(self.core.view.concerts.concert(gone))
        self.assertEqual(self.program(kept), ["《望春風》"])
        travelled = self.core.undo()
        self.assertEqual((travelled.spot.area, travelled.spot.concert_id), (Area.PERFORMANCES, gone))
        self.assertEqual(self.program(gone), ["《望春風》", "《將軍令》"])
        self.assertEqual(self.counts(self.rows(gone)[0]), before)

    def test_a_deleted_one_can_be_taken_back_within_thirty_days(self):
        gone = self.a_concert(self.breeze, self.general)
        self.core.set_credits(self.rows(gone)[0], conductor="客席指揮")
        self.core.remove_from_program(self.rows(gone)[1:])
        self.assertEqual(self.core.thrown, ())  # 從曲目單拿掉一首不算刪掉東西
        self.core.remove_concert(gone)
        self.core.set_headcount(self.core.view.piece(self.breeze).voices[0].part_id, Headcount(3))
        core = self.core = self.open()
        entry, = core.thrown
        self.assertEqual((entry.name, entry.title, entry.concert_id), ("夏季公演 臺北場", "2027-07-17", gone))
        core.take_back(entry.mark)
        self.assertEqual((self.program(gone), core.thrown), (["《望春風》"], ()))
        self.assertEqual(core.view.concerts.concert(gone).items[0].conductor, "客席指揮")
        self.assertEqual(core.undo().spot.concert_id, gone)

    def test_what_it_played_may_be_deleted_before_it_is_taken_back(self):
        """場次先刪掉、曲目與樂章與聲部也刪掉了，拿回來時照樣指著它們，寫得出叫什麼；它們也拿回來就跟原本一樣"""
        first, third, _fourth = self.movements()
        concert_id = self.a_concert(self.breeze, (self.spring, third), self.general)
        breeze, movement, general = self.rows(concert_id)
        voice = self.core.view.piece(self.general).voices[1].part_id
        self.core.set_stage_headcount(general, voice, Headcount(8))
        before = [(self.program(concert_id), [self.counts(row) for row in (breeze, movement, general)])]
        self.core.remove_concert(concert_id)
        for remove, gone in ((self.core.remove_piece, self.breeze), (self.core.remove_movement, third), (self.core.remove_voice, voice)):
            remove(gone)
        self.core.take_back(next(each.mark for each in self.core.thrown if each.concert_id == concert_id))
        self.assertEqual(self.program(concert_id), ["《望春風》", "春天 3 苗嶺春早", "《將軍令》"])
        for mark in [each.mark for each in self.core.thrown]:
            self.core.take_back(mark)
        self.assertEqual([(self.program(concert_id), [self.counts(row) for row in (breeze, movement, general)])], before)

    def test_one_with_scores_on_huaxia_stays(self):
        concert_id = self.a_concert(self.breeze)
        self.edited(self.rows(concert_id)[0], huaxia_piece_id="77")
        with self.assertRaises(OnHuaXia) as caught:
            self.core.remove_concert(concert_id)
        self.assertEqual(caught.exception.concerts, ["夏季公演 臺北場"])
        with self.assertRaises(OnHuaXia):
            self.core.remove_from_program(self.rows(concert_id))
        self.assertTrue(self.core.view.concerts.concert(concert_id).is_on_huaxia)


class TestProgram(ConcertCase):
    """曲目單"""

    def test_only_the_chosen_movements_are_played(self):
        first, third, fourth = self.movements()
        concert_id = self.a_concert(self.breeze, (self.spring, first), (self.spring, fourth))
        self.assertEqual(self.program(concert_id), ["《望春風》", "《春天》組曲 Ⅰ、Ⅳ"])
        row = self.core.view.concerts.concert(concert_id).rows[2]
        self.assertEqual((row.full_title, row.movement_text), ("春天 Ⅳ 水鄉綠野", "Ⅳ 水鄉綠野"))

    def test_an_item_moves_with_its_movements_and_a_movement_moves_alone(self):
        first, third, fourth = self.movements()
        concert_id = self.a_concert(self.breeze, *((self.spring, each) for each in (first, third, fourth)), self.general)
        breeze, one, three, four, general = self.rows(concert_id)
        self.core.move_in_program([one, three, four], "")
        self.assertEqual(self.program(concert_id), ["《春天》組曲 Ⅰ、Ⅲ、Ⅳ", "《望春風》", "《將軍令》"])
        self.core.move_in_program([three], general)
        self.assertEqual(self.program(concert_id), ["《春天》組曲 Ⅰ、Ⅳ", "《望春風》", "《將軍令》", "春天 Ⅲ 苗嶺春早"])
        self.core.move_in_program([three], four)
        self.assertEqual(self.program(concert_id), ["《春天》組曲 Ⅰ、Ⅳ、Ⅲ", "《望春風》", "《將軍令》"])
        for _time in range(3):
            travelled = self.core.undo()
        self.assertEqual((travelled.spot.concert_id, travelled.spot.performance_id), (concert_id, one))
        self.assertEqual(self.rows(concert_id), [breeze, one, three, four, general])

    def test_put_down_where_it_was_is_not_a_change(self):
        concert_id = self.a_concert(self.breeze, self.general)
        turns = self.core.turns
        self.core.move_in_program([self.rows(concert_id)[1]], self.rows(concert_id)[0])
        self.assertEqual(self.core.turns, turns)

    def test_an_item_has_one_conductor_and_one_soloist(self):
        first, third, fourth = self.movements()
        concert_id = self.a_concert((self.spring, first), (self.spring, third), self.breeze)
        one, three, breeze = self.rows(concert_id)
        self.core.set_credits(three, conductor="客席指揮")
        self.core.set_credits(one, soloist="二胡獨奏")
        items = self.core.view.concerts.concert(concert_id).items
        self.assertEqual([(item.conductor, item.soloist) for item in items], [("客席指揮", "二胡獨奏"), ("", "")])
        self.assertEqual([row.conductor for row in items[0].rows], ["客席指揮", "客席指揮"])
        added, = self.core.add_to_program(concert_id, [(self.spring, fourth)])
        self.assertEqual(self.core.view.concerts.stage(added).row.conductor, "")
        self.core.move_in_program([added], three)
        self.assertEqual(self.core.view.concerts.stage(added).row.conductor, "客席指揮")

    def test_dragging_past_never_takes_what_the_other_item_says(self):
        """中間的一首拖走、又拖回來：前後兩項暫時連起來，各自的指揮都還在"""
        first, third, fourth = self.movements()
        concert_id = self.a_concert((self.spring, first), (self.spring, third), self.breeze, (self.spring, fourth))
        one, three, breeze, four = self.rows(concert_id)
        self.core.set_credits(one, conductor="甲指揮")
        self.core.set_credits(four, conductor="乙指揮", soloist="高胡獨奏")
        before = self.credits(concert_id)
        self.core.move_in_program([breeze], four)
        self.assertEqual(self.credits(concert_id), [
            ("《春天》組曲 Ⅰ、Ⅲ", "甲指揮", ""), ("春天 Ⅳ 水鄉綠野", "乙指揮", "高胡獨奏"), ("《望春風》", "", ""),
        ])
        self.core.move_in_program([breeze], three)
        self.assertEqual(self.credits(concert_id), before)
        self.core.remove_from_program([breeze])
        self.core.set_credits(four, conductor="甲指揮")  # 改成同一位就連成一項，空白的補上
        self.assertEqual(self.credits(concert_id), [("《春天》組曲 Ⅰ、Ⅲ、Ⅳ", "甲指揮", "高胡獨奏")])
        self.assertEqual({row.soloist for row in self.core.view.concerts.concert(concert_id).rows}, {"高胡獨奏"})

    def credits(self, concert_id: str) -> list:
        """每一項的（寫法、指揮、獨奏）"""
        return [(item.text, item.conductor, item.soloist) for item in self.core.view.concerts.concert(concert_id).items]

    def test_a_row_without_an_edition_goes_with_the_ones_of_the_active_edition(self):
        """試算表上加的列可以不寫版本"""
        first, third, fourth = self.movements()
        concert_id = self.a_concert((self.spring, first), (self.spring, third))
        self.edited(self.rows(concert_id)[1], edition_id="")
        self.assertEqual(self.program(concert_id), ["《春天》組曲 Ⅰ、Ⅲ"])
        self.core.set_credits(self.rows(concert_id)[0], conductor="客席指揮")
        self.assertEqual({row.conductor for row in self.core.view.concerts.concert(concert_id).rows}, {"客席指揮"})

    def test_an_edition_can_be_chosen_and_what_is_gone_is_left_out(self):
        """從別場複製：演的版本照原本的，已經從譜庫刪掉的說得出是哪一首"""
        def plan(edits):
            """多一個版本，不是使用中的"""
            edits.add(SHEET_EDITIONS, {"id": "other", "piece_id": self.breeze, "edition_label": "社團製譜"})
        self.core._change(plan)
        concert_id = self.a_concert()
        self.core.remove_piece(self.general)
        added = self.core.add_to_program(concert_id, [
            Pick(self.breeze, edition_id="other"), Pick(self.general), Pick(self.breeze, edition_id="不在的"),
        ])
        self.assertEqual([bool(each) for each in added], [True, False, True])
        rows = self.core.view.concerts.concert(concert_id).rows
        active = self.core.view.concerts.stage(added[2]).row.edition_id
        self.assertEqual([row.edition_id for row in rows], ["other", active])
        self.assertNotIn(active, ("other", ""))

    def test_copied_with_its_conductors_two_items_stay_two(self):
        """同一套連著的兩項，指揮不同：一起加進別場照樣是兩項"""
        first, third, fourth = self.movements()
        there = self.a_concert()
        self.core.add_to_program(there, [
            Pick(self.spring, first, conductor="甲指揮"), Pick(self.spring, third, conductor="甲指揮"),
            Pick(self.spring, fourth, conductor="乙指揮", soloist="高胡獨奏"),
        ])
        self.assertEqual(self.credits(there), [("《春天》組曲 Ⅰ、Ⅲ", "甲指揮", ""), ("春天 Ⅳ 水鄉綠野", "乙指揮", "高胡獨奏")])

    def test_taking_one_off_leaves_the_library_alone(self):
        concert_id = self.a_concert(self.breeze, self.general)
        before = self.shown(self.core)
        self.core.remove_from_program(self.rows(concert_id)[:1])
        self.assertEqual(self.program(concert_id), ["《將軍令》"])
        self.assertEqual(self.shown(self.core), before)

    def test_the_program_as_text(self):
        concert_id = self.a_concert(*((self.spring, each) for each in self.movements()), self.breeze)
        self.assertEqual(self.core.view.concerts.concert(concert_id).program_text, "《春天》組曲 Ⅰ、Ⅲ、Ⅳ\n《望春風》")

    def test_what_is_no_longer_there_is_said(self):
        concert_id = self.a_concert(self.breeze)
        with self.assertRaises(NotThere):
            self.core.add_to_program("不在的", [(self.breeze, "")])
        with self.assertRaises(NotThere):
            self.core.move_in_program(self.rows(concert_id), "不在的")

    def test_a_piece_deleted_from_the_library_stays_on_the_program(self):
        concert_id = self.a_concert(self.breeze, self.general)
        self.core.remove_piece(self.breeze)
        self.assertEqual(self.program(concert_id), ["《望春風》", "《將軍令》"])
        self.assertEqual(self.core.view.concerts.stage(self.rows(concert_id)[0]).voices, ())

    def test_a_movement_or_edition_deleted_from_the_library_is_not_replaced_by_another(self):
        """那個樂章、那個版本刪掉之後：沒有聲部與人數，不拿別的樂章或使用中的版本頂上"""
        flowers, seedlings, _green = self.movements()
        old = self.core.view.piece(self.spring).edition_id
        self.core._change(lambda edits: edits.add(SHEET_EDITIONS, {"piece_id": self.spring, "edition_label": "手抄譜"}))
        concert_id = self.a_concert((self.spring, flowers), (self.spring, seedlings))
        stages = [self.core.view.concerts.stage(row) for row in self.rows(concert_id)]
        self.assertEqual([(len(stage.voices), stage.row.gone) for stage in stages], [(1, None), (1, None)])
        self.core.remove_movement(flowers)
        stages = [self.core.view.concerts.stage(row) for row in self.rows(concert_id)]
        self.assertEqual([(len(stage.voices), stage.row.gone) for stage in stages], [(0, Gone.MOVEMENT), (1, None)])
        new = next(each.id for each in self.core.view.piece(self.spring).all_editions if each.id != old)
        self.core.add_voice(self.spring, seedlings, "二胡", edition_id=new)
        self.core.remove_edition(old)
        stages = [self.core.view.concerts.stage(row) for row in self.rows(concert_id)]
        self.assertEqual([(len(stage.voices), stage.row.gone) for stage in stages], [(0, Gone.MOVEMENT), (0, Gone.EDITION)])

    def test_a_piece_knows_every_concert_it_was_in(self):
        taipei, kaohsiung = self.a_concert(self.breeze), self.a_concert(self.general, self.breeze, name="高雄場")
        self.core.set_concert(kaohsiung, date="2027-07-24")
        self.a_concert(self.general, name="沒有它的")
        self.assertEqual(
            [(each.concert.name, each.performance_id) for each in self.core.view.concerts.played(self.breeze)],
            [("高雄場", self.rows(kaohsiung)[1]), ("夏季公演 臺北場", self.rows(taipei)[0])],
        )


class TestStageHeadcounts(ConcertCase):
    """這場人數"""

    def test_each_concert_has_its_own_and_the_library_keeps_its_own(self):
        taipei, kaohsiung = self.a_concert(self.breeze), self.a_concert(self.breeze, name="高雄場")
        flute, erhu, _gong = self.core.view.piece(self.breeze).voices
        here, there = self.rows(taipei)[0], self.rows(kaohsiung)[0]
        self.core.set_stage_headcount(here, flute.part_id, Headcount(0))
        self.core.set_stage_headcount(here, erhu.part_id, Headcount(8))
        self.assertEqual(self.counts(here), [("梆笛", "0", True), ("二胡 I", "8", True), ("大鑼", "", False)])
        self.assertEqual(self.counts(there), [("梆笛", "2", False), ("二胡 I", "6", False), ("大鑼", "", False)])
        self.assertEqual([voice.headcount.text() for voice in self.core.view.piece(self.breeze).voices], ["2", "6", ""])
        self.core.set_headcount(erhu.part_id, Headcount(4))
        self.assertEqual((self.counts(here)[1], self.counts(there)[1]), (("二胡 I", "8", True), ("二胡 I", "4", False)))

    def test_emptied_or_the_same_as_the_score_it_follows_the_score_again(self):
        row = self.rows(self.a_concert(self.breeze))[0]
        erhu = self.core.view.piece(self.breeze).voices[1].part_id
        for again in (None, Headcount(), Headcount(6)):
            self.core.set_stage_headcount(row, erhu, Headcount(8))
            self.core.set_stage_headcount(row, erhu, again)
            self.assertEqual(self.counts(row)[1], ("二胡 I", "6", False))
        self.core.set_headcount(erhu, Headcount(5))
        self.assertEqual(self.counts(row)[1], ("二胡 I", "5", False))

    def test_changed_back_and_forth_in_one_step_it_undoes_exactly(self):
        row = self.rows(self.a_concert(self.breeze))[0]
        flute, erhu, _gong = (voice.part_id for voice in self.core.view.piece(self.breeze).voices)
        for part_id in (flute, erhu):
            self.core.set_stage_headcount(row, part_id, Headcount(7))
        before = list(self.core._state.rows[SHEET_CONCERT_HEADCOUNTS].values())
        with self.core.one_step():
            for part_id, count in ((flute, None), (flute, Headcount(9)), (erhu, None), (flute, None), (erhu, Headcount(0))):
                self.core.set_stage_headcount(row, part_id, count)
        self.assertEqual(self.counts(row)[:2], [("梆笛", "2", False), ("二胡 I", "0", True)])
        self.core.undo()
        kept = [{**each, "changed_at": "", "changed_by": ""} for each in self.core._state.rows[SHEET_CONCERT_HEADCOUNTS].values()]
        self.assertEqual(kept, [{**each, "changed_at": "", "changed_by": ""} for each in before])

    def test_a_voice_whose_headcount_says_zero_can_be_left_out(self):
        """樂譜人數存著單獨的 0：是沒填，不是不用"""
        voice = self.core.view.piece(self.breeze).voices[2].part_id
        self.core.set_headcount(voice, Headcount(0))
        row, = self.rows(self.a_concert(self.breeze))
        self.assertFalse(self.core.view.concerts.stage(row).voices[2].is_unused)
        self.core.set_stage_headcount(row, voice, Headcount(0))
        stage = self.core.view.concerts.stage(row).voices[2]
        self.assertEqual((stage.is_unused, stage.is_changed), (True, True))

    def test_a_voice_without_a_headcount_can_be_left_out(self):
        row = self.rows(self.a_concert(self.breeze))[0]
        gong = self.core.view.piece(self.breeze).voices[2].part_id
        self.core.set_stage_headcount(row, gong, Headcount(0))
        self.assertTrue(self.core.view.concerts.stage(row).voices[2].is_unused)

    def test_a_suite_played_whole_shows_every_movement(self):
        row = self.rows(self.a_concert(self.spring))[0]
        self.assertEqual([(voice.movement, voice.name) for voice in self.core.view.concerts.stage(row).voices],
                         [("Ⅰ", "高胡"), ("Ⅲ", "高胡"), ("Ⅳ", "高胡")])

    def test_every_change_goes_back_to_where_it_was(self):
        concert_id = self.a_concert(self.general, self.breeze)
        first, second = self.rows(concert_id)
        for change, performance_id in (
            (lambda: self.core.set_concert(concert_id, name="改名"), ""), (lambda: self.core.set_concert(concert_id, date="2027-07-18"), ""),
            (lambda: self.core.add_to_program(concert_id, [(self.spring, "")]), None),
            (lambda: self.core.move_in_program([second], ""), second), (lambda: self.core.set_credits(second, conductor="客席指揮"), second),
            (lambda: self.core.remove_from_program([first]), first), (lambda: self.core.remove_concert(concert_id), ""),
        ):
            change()
            for spot in (self.core.undo().spot, self.core.redo().spot, self.core.undo().spot):
                self.assertEqual((spot.area, spot.concert_id), (Area.PERFORMANCES, concert_id))
                self.assertEqual(spot.performance_id, spot.performance_id if performance_id is None else performance_id)
        self.assertEqual(self.program(concert_id), ["《將軍令》", "《望春風》"])

    def test_undo_goes_back_to_that_piece_in_that_concert(self):
        concert_id = self.a_concert(self.general, self.breeze)
        row, erhu = self.rows(concert_id)[1], self.core.view.piece(self.breeze).voices[1].part_id
        self.core.set_stage_headcount(row, erhu, Headcount(8))
        spot = self.core.undo().spot
        self.assertEqual((spot.concert_id, spot.performance_id, spot.part_id), (concert_id, row, erhu))


if __name__ == "__main__":
    unittest.main()
