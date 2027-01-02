# -*- coding: utf-8 -*-
"""
版本與樂章都刪掉過的那幾份譜：隨便照什麼先後拿回來、復原，都不會少

亂做一通的那一支：隨便改幾十次之後，把「刪掉和換掉的」隨便照什麼先後一件一件拿回來，直到清單空了，不見過的每一列、每一份譜都要出現過。
跑很多輪：python tests/test_catalog_left_out.py 0 3000
"""
import os
import random
import sys
import unittest
from typing import Set, Tuple

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.catalog_constants import SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS
from core.catalog_left_out import THINGS
from core.catalog_rows import Rows
from core.catalog_state import CatalogState
from core.catalog_steps import Spot
from core.catalog_take_back import brought_back, found_thrown, thrown_entries, with_new
from core.catalog_undo import step_between
from core.piece_info import InfoField
from tests.catalog_core_case import CoreTestCase, GoogleCoreTestCase, add_places
from tests.failing_writes import FailingWrites
from tests.random_cuts import RandomCuts
from tests.random_rounds import Stuck, run_rounds, time_limit
from tests.synthetic_pdfs import numbered_pdf
from tests.test_catalog_thrown import ThrownCase
from tests.test_catalog_undo_random import _NEEDS_NO_VOICE, ACTIONS, Round, Turn

# 平常跑幾輪、一輪改幾次、改幾次看一次、每次照幾種先後拿
ROUNDS, CHANGES, LOOK_EVERY, ORDERS = 10, 40, 8, 3


class PlacesCase(ThrownCase):
    """「將進酒」有兩個版本、兩個樂章，每一處各有一份不同的譜"""

    def with_places(self):
        """加上第二個版本與兩個樂章，每一份內容都不同"""
        self.piece = self.piece_in(self.core)
        self.core._change(lambda edits: add_places(edits, self.piece.id))
        rows = self.core._state.rows
        self.movement, *_rest = [row_id for row_id, row in rows[SHEET_MOVEMENTS].items() if row["piece_id"] == self.piece.id]
        editions = [row_id for row_id, row in rows[SHEET_EDITIONS].items() if row["piece_id"] == self.piece.id]
        self.edition = editions[-1]
        for part_id, part in rows[SHEET_PARTS].items():
            if part["movement_id"] and part["edition_id"] in editions:
                self.core.put_score(self.piece.id, part["movement_id"], part_id, self.new_score(part_id))
        self.before = self.contents()

    def contents(self, core=None) -> dict:
        """每一份分譜的內容"""
        return {row_id: part["md5"] for row_id, part in (core or self.core)._state.rows[SHEET_PARTS].items()}

    def whole(self, core=None) -> list:
        """清單上刪掉的，換掉的不算；新的在前"""
        return [entry for entry in (core or self.core).thrown if not entry.is_replaced]

    def take_all_back(self, core=None, last_first: bool = True):
        """清單上的一件一件拿回來，直到都沒有"""
        core = core or self.core
        for _number in range(20):
            whole = self.whole(core)
            if not whole:
                return
            core.take_back(whole[0 if last_first else -1].mark)
        self.fail("一直拿不完")


class TestHere(PlacesCase, CoreTestCase):
    """一台電腦"""

    def setUp(self):
        super().setUp()
        self.core = self.open()
        self.with_places()

    def remove(self, *names: str):
        """依先後刪掉那個版本（e）、那個樂章（m）"""
        for name in names:
            self.core.remove_edition(self.edition) if name == "e" else self.core.remove_movement(self.movement)

    def test_any_order_brings_everything_back(self):
        for names in ("em", "me"):
            for last_first in (True, False):
                with self.subTest(names=names, last_first=last_first):
                    self.remove(*names)
                    self.assertEqual(len(self.whole()), 2)
                    self.take_all_back(last_first=last_first)
                    self.assertEqual(self.contents(), self.before)

    def test_what_comes_back_with_it_is_asked_from_google_too(self):
        """等著它的那一份也要先抄回來：拿回樂章時一起要"""
        self.remove("e", "m")
        self.core.take_back(self.whole()[1].mark)  # 先拿回版本
        entry, = self.whole()
        lacking = {md5 for part_id, md5 in self.before.items() if part_id not in self.contents()}
        self.assertEqual({score.md5 for score in entry.scores}, lacking)
        self.assertEqual(len(lacking), 2)

    def test_removing_the_same_one_again_keeps_what_was_left_out(self):
        self.remove("e", "m")
        self.core.take_back(self.whole()[1].mark)  # 版本回來了，少了那個樂章的那一份
        self.remove("e")
        for last_first in (True, False):
            with self.subTest(last_first=last_first):
                self.take_all_back(last_first=last_first)
                self.assertEqual(self.contents(), self.before)
                self.remove("e", "m")

    def test_a_voice_removed_on_its_own_is_its_own_entry(self):
        """樂章裡先刪一個聲部、再刪樂章：拿回樂章時那個聲部還是刪掉的，另外拿"""
        part_id = next(
            row_id for row_id, part in self.core._state.rows[SHEET_PARTS].items() if part["movement_id"] == self.movement
        )
        self.core.remove_voice(part_id)
        self.remove("m")
        self.core.take_back(self.whole()[0].mark)
        self.assertNotIn(part_id, self.contents())
        self.take_all_back()
        self.assertEqual(self.contents(), self.before)

    def test_undoing_step_by_step_is_exact(self):
        """拿回來跟著回來的那幾列也是那一步的：復原、重做照樣一步一步"""
        self.remove("e", "m")
        steps = [self.contents()]
        for number in (1, 0):
            self.core.take_back(self.whole()[number].mark)
            steps.append(self.contents())
        for expected in reversed(steps[:-1]):
            self.core.undo()
            self.assertEqual(self.contents(), expected)
        for expected in steps[1:]:
            self.core.redo()
            self.assertEqual(self.contents(), expected)


class TestBackInTheWhole(ThrownCase, CoreTestCase):
    """唯一的樂章改回了整首：那個樂章不會回來了，之前從它刪掉的照樣拿得回來，放在整首"""

    def setUp(self):
        super().setUp()
        self.core = self.open()
        self.piece = self.piece_in(self.core)
        self.name_movement("春雨")
        self.before = {row_id: part["md5"] for row_id, part in self.parts().items()}

    def parts(self) -> dict:
        """每一份分譜"""
        return self.core._state.rows[SHEET_PARTS]

    def name_movement(self, name: str) -> None:
        """整首成為這個樂章；空字串是改回整首"""
        place = next(iter(self.core.view.piece(self.piece.id).places), None)
        self.core.set_info(self.piece.id, place.id if place else "", self.piece.edition_id, InfoField.MOVEMENT, name)

    def check_all_back(self) -> None:
        """清單上的都拿回來之後，一份都不少，都在整首"""
        for entry in self.core.thrown:
            self.core.take_back(entry.mark)
        self.assertEqual({row_id: part["md5"] for row_id, part in self.parts().items()}, self.before)
        self.assertEqual({part["movement_id"] for part in self.parts().values()}, {""})

    def test_a_voice_deleted_from_it(self):
        part_id = next(row_id for row_id, md5 in self.before.items() if md5)
        self.core.remove_voice(part_id)
        self.name_movement("")
        entry, = self.core.thrown
        self.assertEqual((entry.part_id, entry.movement_id), (part_id, ""))
        self.check_all_back()

    def test_an_edition_deleted_from_it(self):
        voices = [part["instrument_name"] for part in self.parts().values()]

        def add_edition(edits) -> None:
            """第二個版本，在同一個樂章"""
            edition = edits.add(SHEET_EDITIONS, {"piece_id": self.piece.id, "edition_label": "新編"})
            movement = self.core.view.piece(self.piece.id).places[0].id
            for number, voice in enumerate(voices, start=1):
                edits.add(SHEET_PARTS, {
                    "edition_id": edition, "movement_id": movement, "instrument_name": voice, "sort_order": str(number),
                    "md5": next(iter(self.before.values())),
                })
        self.core._change(add_edition)
        self.before = {row_id: part["md5"] for row_id, part in self.parts().items()}
        self.core.remove_edition(next(row_id for row_id, row in self.core._state.rows[SHEET_EDITIONS].items() if row["edition_label"] == "新編"))
        self.name_movement("")
        self.check_all_back()


class TestTwoComputers(PlacesCase, GoogleCoreTestCase):
    """兩台電腦各刪一個"""

    def setUp(self):
        super().setUp()
        self.core = self.started("甲")
        self.with_places()
        self.sync()
        self.other = self.started("乙")
        self.sync()

    def sync(self):
        """兩台都送出去、讀回來"""
        for _time in range(3):
            self.jobs.advance(60)
            for core in (self.core, getattr(self, "other", None)):
                if core is not None:
                    core.look()
        self.jobs.advance(60)

    def test_each_undoes_its_own(self):
        """同一首，甲刪樂章、乙刪版本，各自復原之後：交會的那一份不是回來了，就是兩台都列得出來"""
        for is_together in (False, True):
            with self.subTest(is_together=is_together):
                self.core.remove_movement(self.movement)
                if not is_together:
                    self.sync()
                self.other.remove_edition(self.edition)
                self.sync()
                self.core.undo()
                if not is_together:
                    self.sync()
                self.other.undo()
                self.sync()
                for core in (self.core, self.other):
                    self.assertEqual(self.contents(core), self.contents())
                if self.contents() != self.before:
                    self.assertTrue(all(self.whole(core) for core in (self.core, self.other)))
                    self.take_all_back(self.other)
                    self.sync()
                self.assertEqual(self.contents(), self.before)
                self.assertEqual(self.contents(self.other), self.before)
                self.assert_trash_is_right()


class _Turn(Turn):
    """每一份放上去的譜內容都不同，少了哪一份才看得出來"""

    def any_score(self) -> str:
        """使用者電腦上的一份新的譜"""
        path = os.path.join(self.outside, f"only{self.number}-{self.chance.random()}.pdf")
        return numbered_pdf(path, path, pages=self.chance.randint(1, 3))


class ReachRound(Round):
    """一輪：隨便改，再看不見過的是不是都拿得回來"""

    def go(self, seed: int):
        """做一輪；少了就丟出 AssertionError"""
        chance = random.Random(seed)
        self.combined = [numbered_pdf(os.path.join(self.outside, f"合併譜{pages}.pdf"), f"ALL{pages}", pages=pages) for pages in (5, 3)]
        cuts, core = RandomCuts(chance), self.open(FailingWrites())
        ever: Set[Tuple[str, str]] = set()
        done = []
        for number in range(1, CHANGES + 1):
            turn = _Turn(core, chance, number, self.outside, self.combined, cuts)
            can = [name for name in ACTIONS if turn.voice or turn.piece and name in _NEEDS_NO_VOICE] or ["import_piece"]
            if turn.piece and (turn.piece.movement or turn.piece.editions > 1) and chance.random() < 0.4:
                can = ["remove_edition", "remove_movement", "take_back"]  # 兩個主人先後刪掉、拿回來的，平常很少湊到一起
            done.append(chance.choice(can))
            before = core._state.rows
            ACTIONS[done[-1]](turn)
            if done[-1] == "move_scores":  # 合併譜移到別首是換了一列，譜還在
                ever -= {(SHEET_PARTS, row_id) for row_id in before[SHEET_PARTS].keys() - core._state.rows[SHEET_PARTS].keys()}
            if done[-1] == "import_piece" and chance.random() < 0.6:  # 好幾個版本、好幾個樂章的才有兩個主人
                core._change(lambda edits: add_places(edits, chance.choice(core.view.pieces).id))
            ever |= _found(core._state.rows)
            ever -= _in_the_whole(before, core._state.rows)
            for _order in range(ORDERS if number % LOOK_EVERY == 0 else 0):
                left = ever - self.taken_out(core._state, core.now(), chance)
                self.assertEqual(left, set(), f"第 {seed} 輪第 {number} 次之後少了；最近做的：{done[-8:]}")

    def taken_out(self, state: CatalogState, now, chance: random.Random) -> Set[Tuple[str, str]]:
        """隨便照什麼先後，把清單上的一件一件拿回來；換掉的看過那份譜就不必再換一次，不然兩份換來換去。回傳出現過的"""
        rows, thrown, seen, used = state.rows, state.thrown, _found(state.rows), set()
        while entries := [
            entry for entry in thrown_entries(thrown, rows, state.locale)
            if entry.mark not in used and not (entry.is_replaced and ("譜", entry.scores[0].md5) in seen)
        ]:
            mark = chance.choice(entries).mark
            used.add(mark)
            after = brought_back(found_thrown(thrown, rows, mark), rows).rows
            step = step_between(rows, after, Spot())
            thrown = with_new(thrown, step, rows, after, now, lambda: f"again{len(used)}-{chance.random()}")
            rows, seen = after, seen | _found(after)
        return seen


def _found(rows: Rows) -> Set[Tuple[str, str]]:
    """一份內容裡的每一列與每一份譜"""
    return {(sheet, row_id) for sheet in THINGS for row_id in rows[sheet]} | {
        ("譜", part["md5"]) for part in rows[SHEET_PARTS].values() if part["md5"]
    }


def _in_the_whole(before: Rows, rows: Rows) -> Set[Tuple[str, str]]:
    """唯一的樂章改回了整首：樂章那一列不在了，樂器表與譜都還在，沒有刪掉什麼"""
    voices = {}
    for row_id, part in before[SHEET_PARTS].items():
        voices.setdefault(part["movement_id"], []).append(row_id)
    return {
        (SHEET_MOVEMENTS, movement_id) for movement_id in before[SHEET_MOVEMENTS].keys() - rows[SHEET_MOVEMENTS].keys()
        if movement_id in voices and all(row_id in rows[SHEET_PARTS] for row_id in voices[movement_id])
    }


def played(seed: int, _how: str) -> str:
    """做一輪，回傳哪裡不對；都對時是空字串"""
    case = ReachRound()
    case.setUp()
    try:
        with time_limit(f"第 {seed} 輪"):
            case.go(seed)
    except (Exception, Stuck) as error:
        return f"第 {seed} 輪 {type(error).__name__}：{str(error)[:1500]}"
    finally:
        case.doCleanups()
    return ""


class TestAtRandom(unittest.TestCase):
    """平常跑的那幾輪"""

    def test_everything_that_went_away_can_be_reached(self):
        for seed in range(ROUNDS):
            with self.subTest(seed=seed):
                self.assertEqual(played(seed, ""), "")


if __name__ == "__main__":
    run_rounds(played, ("reach",)) if len(sys.argv) > 1 else unittest.main()
