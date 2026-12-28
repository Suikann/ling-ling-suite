# -*- coding: utf-8 -*-
"""
兩邊的樂器對照亂寫一通，再把沒登入時整理的併進譜庫：沒有一個聲部變成別種樂器，兩邊原本的都是

只看規則（core/catalog_arrivals.py 的安排），不碰磁碟與 Google，所以跑得了很多輪：

    python tests/test_instrument_arrivals_random.py 0 5000
"""
import itertools
import os
import random
import sys
import traceback
import unittest
from collections import Counter
from dataclasses import replace
from typing import Any, Callable, Dict, List, Mapping, Set, Tuple

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.catalog_arrivals import Source, first_plan
from core.catalog_constants import CORE_SHEETS, SHEET_EDITIONS, SHEET_INSTRUMENTS, SHEET_PARTS, SHEET_PIECES
from core.catalog_cuts import CutDraft, NewVoice
from core.catalog_edits import SheetEdits
from core.catalog_rows import Rows
from core.catalog_state import CatalogState
from core.catalog_steps import RowChange, Spot, Step
from core.catalog_thrown import Thrown
from core.constants import LOCALE_ZH_TW, OrchestraType
from core.cutting import Cutting
from core.instrument_book import InstrumentBook, book_of
from core.instrument_edits import BadName, InstrumentField, NoInstrument, choose_section, set_words
from core.voice_names import bare_instrument_key, bare_instrument_name, voice_key
from core.voice_spelling import split_numbers
from services.catalog_writer import CatalogBatch
from tests.random_rounds import Stuck, run_rounds, time_limit

ROUNDS = 150
WORDS = ("大嗩", "竹笛", "大竹笛", "口風琴", "吹琴", "高嗩", "高音嗩吶", "低音嗩吶", "二胡", "Melodica", "Erhu", "另一種大嗩", "蘇格蘭風笛")
ENDINGS = ("", "", " I", " II", "2", " 1-1", " 1-2", " I（簡譜）", "（簡譜）", "、簫")
FIELDS = (InstrumentField.NAME, InstrumentField.ENGLISH, InstrumentField.ALIASES, InstrumentField.ALIASES)


class Side:
    """一邊：樂器對照、幾首曲目，與刪掉的、切到一半新增的聲部"""

    def __init__(self, chance: random.Random, name: str, pieces: int):
        """
        Args:
            chance: 這一輪的亂數
            name: 編號的開頭，兩邊不撞
            pieces: 有幾首
        """
        self._chance, self._name, self._numbers = chance, name, itertools.count(1)
        self.state, self.drafts = CatalogState.empty(LOCALE_ZH_TW), []
        for _time in range(chance.randint(0, 5)):
            self.write()
        for _time in range(pieces):
            self.add_piece()
        for _time in range(chance.randint(0, 4)):
            self.write()
        if pieces and chance.random() < 0.4:
            self.throw()
        if pieces and chance.random() < 0.4:
            part_id = next(iter(self.state.rows[SHEET_PARTS]), "")
            piece_id = next(iter(self.state.rows[SHEET_PIECES]))
            self.drafts = [CutDraft(piece_id, "", part_id, "", Cutting.whole(2), (NewVoice("d1", self.voice(), ""),))]

    def change(self, plan: Callable[[SheetEdits], Any]) -> None:
        """改一次"""
        rows, _result = changed(self.state.rows, plan)
        self.state = replace(self.state, rows=rows)

    def voice(self) -> str:
        """隨便一個聲部"""
        return self._chance.choice(WORDS) + self._chance.choice(ENDINGS)

    def write(self) -> None:
        """改一種樂器的一欄，或聲部組；不能用的名稱不收"""
        chance = self._chance
        kind = chance.choice([
            book_of(self.state.rows, LOCALE_ZH_TW).instrument_of(chance.choice(WORDS)), *self.state.rows[SHEET_INSTRUMENTS],
        ])
        try:
            if chance.random() < 0.3:
                self.change(lambda edits: choose_section(edits, kind, OrchestraType.CHINESE, chance.choice(("吹管", "低音", "彈撥"))))
            else:
                text = "、".join(chance.sample(WORDS, chance.choice((1, 1, 2, 3))))
                self.change(lambda edits: set_words(edits, kind, chance.choice(FIELDS), text))
        except (BadName, NoInstrument):
            pass

    def add_piece(self) -> None:
        """加一首：聲部多半統一寫過，以前的寫法照原樣"""
        piece_id = f"{self._name}{next(self._numbers)}"
        voices = [self.voice() for _time in range(self._chance.randint(1, 4))]
        if self._chance.random() < 0.6:
            book = book_of(self.state.rows, LOCALE_ZH_TW)
            voices = [book.full(voice, voices) for voice in voices]

        def add(edits: SheetEdits) -> None:
            """曲目、版本與樂器表"""
            edits.add(SHEET_PIECES, {"id": piece_id, "title": f"曲目{piece_id}"})
            edits.add(SHEET_EDITIONS, {"id": f"e{piece_id}", "piece_id": piece_id})
            for number, voice in enumerate(voices):
                edits.add(SHEET_PARTS, {
                    "id": f"t{piece_id}-{number}", "edition_id": f"e{piece_id}", "instrument_name": voice, "sort_order": str(number),
                })
        self.change(add)

    def throw(self) -> None:
        """刪掉一個聲部：那一列只剩在刪掉的清單裡"""
        parts = self.state.rows[SHEET_PARTS]
        part_id = self._chance.choice(list(parts))
        step = Step(Spot(), (RowChange(SHEET_PARTS, part_id, dict(parts[part_id]), None),))
        thrown = Thrown(f"丟{self._name}", "2026-12-28T10:00:00+08:00", SHEET_PARTS, part_id, step)
        left = {row_id: row for row_id, row in parts.items() if row_id != part_id}
        self.state = replace(self.state, rows={**self.state.rows, SHEET_PARTS: left}, thrown=(thrown,))

    @property
    def names(self) -> List[str]:
        """每一個聲部名稱，連同刪掉的、切到一半新增的"""
        return [*voices_in(self.state).values(), *(voice.name for draft in self.drafts for voice in draft.added)]


def changed(rows: Rows, plan: Callable[[SheetEdits], Any]) -> Tuple[Rows, Any]:
    """在一份內容上做一次改動（core/catalog_arrivals.py 的 Edit）"""
    numbers = itertools.count(1)
    state = replace(CatalogState.empty(LOCALE_ZH_TW), rows=rows)
    batch = CatalogBatch(state.tables(), set(), LOCALE_ZH_TW, lambda: f"new{next(numbers)}")
    result = plan(batch)
    return state.with_tables({sheet: batch.result(sheet) for sheet in CORE_SHEETS}).rows, result


def voices_in(state: CatalogState) -> Dict[str, str]:
    """分譜的編號 → 聲部名稱，連同刪掉的"""
    found = {row_id: row["instrument_name"] for row_id, row in state.rows[SHEET_PARTS].items()}
    for thrown in state.thrown:
        found.update((change.row_id, (change.before or change.after)["instrument_name"]) for change in thrown.step.changes)
    return found


def ending(name: str) -> tuple:
    """編號與後面的括號"""
    head, _mark, note = name.partition("（簡譜")
    found = split_numbers(head)
    return found.numbers, found.unread, note


class Round(unittest.TestCase):
    """一輪"""

    def go(self, seed: int) -> None:
        """兩邊各寫各的，分兩次放進去，中間譜庫又改過"""
        chance = random.Random(seed)
        self.mine, self.theirs = Side(chance, "a", 4), Side(chance, "b", chance.choice((0, 2, 4)))
        self.source = Source(self.mine.state, self.mine.drafts)
        self.own = book_of(self.mine.state.rows, LOCALE_ZH_TW)
        first = [unit for unit in self.source.units if unit not in ("a3", "a4")]
        before = self.theirs.state
        is_new = not before.rows[SHEET_PIECES]
        self.theirs.state = self.placed(first)
        self.check(before, first, is_new)
        kinds, book = self.kinds_of(first), book_of(self.theirs.state.rows, LOCALE_ZH_TW)
        for _time in range(chance.randint(0, 3)):
            self.theirs.write()
        changed_there = book_of(self.theirs.state.rows, LOCALE_ZH_TW)
        kinds = {  # 譜庫自己把刪掉的聲部變成別種的不算
            kind: found for kind, found in kinds.items()
            if len({changed_there.instrument_of(name) for _part, name in found}) == 1
            and (changed_there.entry(kind) is not None or book.entry(kind) is None)
        }
        now, last = self.theirs.state, ["a3", "a4"]
        self.theirs.state = self.placed(last)
        self.check_theirs(now, is_new=False)
        later = self.kinds_of(last)
        book = book_of(self.theirs.state.rows, LOCALE_ZH_TW)
        for kind in kinds.keys() & later.keys():
            there = {book.instrument_of(name) for _part, name in (*kinds[kind], *later[kind])}
            self.assertEqual(len(there), 1, f"先放的與後放的成了兩種：{kinds[kind]} {later[kind]}")

    def placed(self, units: List[str]) -> CatalogState:
        """放進去之後的譜庫"""
        self.plan = first_plan(self.theirs.state, self.source, changed, units, self.theirs.names)
        return self.plan.state

    def kinds_of(self, units: List[str]) -> Dict[str, Set[Tuple[str, str]]]:
        """這幾件認得的每一種樂器（這邊的編號）→ 放進去之後的（分譜，名稱）"""
        there, found = voices_in(self.theirs.state), {}
        for row_id, name in voices_in(self.mine.state).items():
            if row_id in there and row_id.split("-")[0][1:] in units and self.own.entry_of(name):
                found.setdefault(self.own.instrument_of(name), set()).add((row_id, there[row_id]))
        return found

    # --- 核對 ---

    def check(self, before: CatalogState, units: List[str], is_new: bool) -> None:
        """放進去的每一個聲部都還是原本那種"""
        self.check_theirs(before, is_new)
        after, here = self.theirs.state, book_of(before.rows, LOCALE_ZH_TW)
        book, there = book_of(after.rows, LOCALE_ZH_TW), voices_in(after)
        used = {here.instrument_of(name) for name in (*voices_in(before).values(), *(self.drafted(self.theirs)))}
        mine = {self.own.instrument_of(name) for name in self.mine.names} | {row_id for row_id in self.mine.state.rows[SHEET_INSTRUMENTS]}
        kinds: Dict[str, Set[str]] = {}
        placed = [(name, there[row_id]) for row_id, name in voices_in(self.mine.state).items() if row_id in there]
        placed += zip(self.drafted(self.mine), (voice.name for draft in self.plan.drafts for voice in draft.added))
        self.assertTrue(placed)
        for name, now in placed:
            kind, found = self.own.instrument_of(name), book.instrument_of(now)
            kinds.setdefault(kind, set()).add(found)
            told = f"{name} → {now}"
            self.assertEqual(ending(self.own.full(name)), ending(book.full(now)), told)
            was, words = here.entry(found), self.own.entry_of(name)
            if found == kind or not (was or found in used):  # 編號一樣，或譜庫本來沒有的
                if words and not (here.entry(found) or found in used):
                    self.assertIn(book.entry_for(now).section(OrchestraType.CHINESE), (words.section(OrchestraType.CHINESE), "吹管"), told)
                    same = here.owner_of(words.name)
                    is_named = same is not None and here.key_of(same.name) == here.key_of(words.name)
                    self.assertFalse(is_named and same.id not in mine, f"{told}：譜庫已經有叫這個的")
                continue
            self.assertFalse(here.entry(kind) or kind in used, f"{told}：編號一樣的在，卻成了別種")
            if words:
                called = here.key_of(was.name if was else here.entry_for(now).name)
                self.assertIn(called, [here.key_of("另一種" * times + words.name) for times in range(3)], told)
            else:
                another = [here.id_for("另一種" * times + bare_instrument_name(name)) for times in range(1, 3)]
                self.assertIn(found, [here.instrument_of(name), *another], told)
        known = {kind: found for kind, found in kinds.items() if self.own.entry(kind)}
        self.assertEqual({kind: len(found) for kind, found in kinds.items() if len(found) > 1}, {}, "一種成了兩種")
        together = Counter(found for each in known.values() for found in each)
        self.assertEqual([found for found, count in together.items() if count > 1], [], "兩種成了一種")
        self.check_beside(book, there)

    @staticmethod
    def drafted(side: Side) -> List[str]:
        """切到一半新增的聲部"""
        return [voice.name for draft in side.drafts for voice in draft.added]

    def check_beside(self, book: InstrumentBook, there: Mapping[str, str]) -> None:
        """同一首裡，原本不同的聲部沒有變成同一個"""
        for piece_id in ("a1", "a2"):
            voices = [row_id for row_id in self.mine.state.rows[SHEET_PARTS] if row_id.startswith(f"t{piece_id}-")]
            before = {voice_key(self.own.full(self.mine.state.rows[SHEET_PARTS][row_id]["instrument_name"])) for row_id in voices}
            after = {voice_key(book.full(there[row_id])) for row_id in voices}
            self.assertEqual(len(after), len(before), f"{before} → {after}")

    def check_theirs(self, before: CatalogState, is_new: bool) -> None:
        """譜庫原本的聲部都還是那一種、寫的一樣；人寫過的每一格都沒有動"""
        here, book = (book_of(state.rows, LOCALE_ZH_TW) for state in (before, self.theirs.state))
        for name in (*voices_in(before).values(), *self.drafted(self.theirs)):
            self.assertEqual(book.instrument_of(name), here.instrument_of(name), f"譜庫的 {name} 成了別種")
            if not is_new:
                now, was = book.writer(())(name), here.writer(())(name)
                self.assertEqual((bare_instrument_key(now), ending(now)), (bare_instrument_key(was), ending(was)), "Drive 上的檔名會變")
        rows = self.theirs.state.rows[SHEET_INSTRUMENTS]
        for row_id, row in before.rows[SHEET_INSTRUMENTS].items():
            self.assertEqual({key: rows[row_id][key] for key, value in row.items() if value and "changed" not in key},
                             {key: value for key, value in row.items() if value and "changed" not in key})


class TestAnyTwoBooks(unittest.TestCase):
    """跑幾輪"""

    def test_no_voice_becomes_another_instrument(self):
        for seed in range(ROUNDS):
            with self.subTest(seed=seed):
                self.assertEqual(played(seed), "")


def played(seed: int, how: str = "go") -> str:
    """做一輪，回傳哪裡不對；都對時是空字串"""
    case = Round(how)
    try:
        with time_limit(f"{how} 第 {seed} 輪"):
            getattr(case, how)(seed)
    except (Exception, Stuck) as error:
        frames = traceback.extract_tb(error.__traceback__)
        place = " < ".join(f"{os.path.basename(each.filename)}:{each.lineno}" for each in reversed(frames[-6:]))
        return f"{how} 第 {seed} 輪 {type(error).__name__} {error} {place}"
    return ""


if __name__ == "__main__":
    run_rounds(played, ("go",))
