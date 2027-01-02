# -*- coding: utf-8 -*-
"""
兩台電腦亂做一通，都跟移譜有關：一台移到別首，另一台換、刪、補、對調、改回去，兩邊都會復原與重做，先後與隔多久都隨便

最後都送完、要選的都選了，用固定先後的那一套核對（tests/two_movers.py 的 check）：每一份都在人放過的那一首，人沒有換掉、刪掉的
至少有一處看得到，換掉、刪掉的拿得回來，一個檔只歸一列，Drive 上真的是它，狀態說傳好了就真的傳好了。

每一輪的先後由編號決定，失敗的那一輪以同一個編號重來。平常只跑 ROUNDS 輪；改了復原、合併或檔歸誰的規則之後在本機多跑一些：

    python tests/test_catalog_moved_random.py 0 3000

加一種做法：在 MovedRound 加一個 do_ 開頭的方法，列進 ACTIONS。
"""
import os
import random
import sys
import traceback
import unittest
from typing import Dict, List, Tuple

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.catalog_constants import SHEET_PARTS
from core.catalog_errors import CatalogErrorKind
from core.catalog_view import SheetPlace, VoiceEntry
from core.score_moves import movable
from core.voice_edits import NotThere
from services.catalog_core import CatalogCore
from services.score_actions import ScoreNotHere
from tests.random_rounds import Stuck, run_rounds, time_limit
from tests.two_movers import TwoMovers

# 跑幾輪（第 0 輪起），一輪做幾件
ROUNDS, STEPS = 12, (3, 12)


class MovedRound(TwoMovers):
    """一輪"""

    # 做法 → 多常做
    ACTIONS = {
        "move": 6, "put": 4, "drop": 2, "remove_voice": 2, "remove_piece": 1, "swap": 2, "undo": 5, "redo": 3, "put_back": 3,
        "take_back": 2, "seen": 1, "rename": 1, "reopen": 1, "lose_answer": 1, "wait": 6, "sync": 4, "story": 5,
    }
    # 要有一個聲部、一份譜才做得了的
    ON_ROWS, ON_SCORES = ("put", "drop", "remove_voice", "swap", "rename"), ("put", "drop", "swap")

    def go(self, seed: int) -> None:
        """做一輪

        Args:
            seed: 第幾輪：每一步做什麼由它決定
        """
        self.chance, self.done = random.Random(seed), []
        self.begin()
        for _step in range(self.chance.randint(*STEPS)):
            name = self.chance.choices(list(self.ACTIONS), list(self.ACTIONS.values()))[0]
            core = self.chance.choice((self.here, self.there))
            if self.places(core) and (name not in self.ON_ROWS or self.rows(core, name in self.ON_SCORES)):
                getattr(self, f"do_{name}")(core)
        self.google.stop_failing()
        self.sync()
        self.choose_all(self.chance)
        self.sync()
        self.check()

    def note(self, core: CatalogCore, *what: object) -> None:
        """記下做了什麼，失敗時印出來"""
        self.done.append(" ".join(map(str, (core._device, *what))))

    def places(self, core: CatalogCore) -> List[Tuple[str, SheetPlace]]:
        """那三首裡還在的"""
        named = (("春", self.source), ("將", self.target), ("雨", self.third))
        return [(name, place) for name, place in named if core.view.at(place) is not None]

    def rows(self, core: CatalogCore, has_score: bool) -> List[Tuple[str, SheetPlace, VoiceEntry]]:
        """每一個聲部，或有譜的那幾個：（哪一首，那一處，那一列）"""
        return [
            (name, place, row) for name, place in self.places(core) for row in core.view.at(place).voices if row.has_score or not has_score
        ]

    def some_row(self, core: CatalogCore, has_score: bool = True) -> Tuple[str, SheetPlace, VoiceEntry]:
        """隨便一首的一個聲部"""
        return self.chance.choice(self.rows(core, has_score))

    # --- 做法 ---

    def do_story(self, core: CatalogCore) -> None:
        """一台移走、給別的聲部，另一台動到其中一邊，再復原、重做、改回去；中間看到了多少不一定。各做各的很少剛好連在一起"""
        other = self.there if core is self.here else self.here
        before = self.where_rows(core)
        self.chance.choice((self.do_move, self.do_move, self.do_swap))(core)
        self.pass_some()
        touched = {part_id for part_id, md5 in self.where_rows(core).items() if before.get(part_id, "") != md5}
        touched |= before.keys() - self.where_rows(core).keys()
        rows = [each for each in self.rows(other, False) if each[2].part_id in touched]
        if rows:
            name, place, row = self.chance.choice(rows)
            how = self.chance.choice(("放", "刪聲部", "刪整首", "改名", "刪譜"))
            self.note(other, how, name, row.name)
            if how == "放":
                self.put_on(other, place, row)
            elif how == "改名":
                other.rename_voice(row.part_id, f"{row.name}{len(self.done)}")
            elif how == "刪整首":
                self.take_out(other, place)
            elif how == "刪聲部" or row.has_score:
                self.taken_out.add(row.md5)
                (other.remove_voice if how == "刪聲部" else other.drop_score)(row.part_id)
        self.pass_some()
        for _time in range(self.chance.choice((1, 1, 2, 3))):
            who, turn = self.chance.choice(((core, self.do_undo), (core, self.do_undo), (core, self.do_redo), (other, self.do_put_back)))
            turn(who)

    def pass_some(self) -> None:
        """多半兩台都看到了；有時只往下做幾件，或什麼都還沒做"""
        self.chance.choice((self.do_sync, self.do_sync, self.do_wait, lambda _core: None))(self.chance.choice((self.here, self.there)))

    @staticmethod
    def where_rows(core: CatalogCore) -> Dict[str, str]:
        """每一列現在是哪一份內容"""
        return {part_id: part["md5"] for part_id, part in core._state.rows[SHEET_PARTS].items()}

    def do_move(self, core: CatalogCore) -> None:
        """把一首的幾份移到另一首"""
        places = self.places(core)
        sources = [(name, place) for name, place in places if movable(core.view.at(place))]
        if not sources or len(places) < 2:
            return
        name, source = self.chance.choice(sources)
        other, target = self.chance.choice([each for each in places if each[1] != source])
        names = [row.name for row in movable(core.view.at(source))]
        voices = self.chance.sample(names, self.chance.choice((1, 1, 2, len(names))) if len(names) > 1 else 1)
        try:
            self.move(core, source, target, *voices)
        except ScoreNotHere:
            return
        self.note(core, f"{name}→{other}", *voices)

    def do_put(self, core: CatalogCore) -> None:
        """換一份，或補上缺的"""
        name, place, row = self.some_row(core, has_score=self.chance.random() < 0.6)
        md5 = self.put_on(core, place, row)
        self.note(core, "放", name, row.name, self.labels[md5])

    def do_drop(self, core: CatalogCore) -> None:
        """只刪掉譜"""
        name, _place, row = self.some_row(core)
        self.taken_out.add(row.md5)
        core.drop_score(row.part_id)
        self.note(core, "刪譜", name, row.name)

    def do_remove_voice(self, core: CatalogCore) -> None:
        """刪掉一個聲部"""
        name, _place, row = self.some_row(core, has_score=False)
        self.taken_out.add(row.md5)
        core.remove_voice(row.part_id)
        self.note(core, "刪聲部", name, row.name)

    def do_remove_piece(self, core: CatalogCore) -> None:
        """刪掉整首"""
        name, place = self.chance.choice(self.places(core))
        self.take_out(core, place)
        self.note(core, "刪整首", name)

    def do_swap(self, core: CatalogCore) -> None:
        """同一首裡對調，或給缺譜的聲部"""
        if not self.rows(core, True):
            return
        name, place, row = self.some_row(core)
        others = [each for each in core.view.at(place).voices if each.part_id != row.part_id]
        if others:
            other = self.chance.choice(others)
            try:
                core.swap_scores(row.part_id, other.part_id)
            except ScoreNotHere:
                return
            self.note(core, "對調", name, row.name, other.name)

    def do_undo(self, core: CatalogCore) -> None:
        """復原"""
        done = core.undo()
        self.note(core, "復原", done and (done.is_changed, done.skipped))

    def do_redo(self, core: CatalogCore) -> None:
        """重做"""
        done = core.redo()
        self.note(core, "重做", done and (done.is_changed, done.skipped))

    def do_put_back(self, core: CatalogCore) -> None:
        """「別處改的」改回去一項"""
        items = core.elsewhere.on_computer
        if items:
            item = self.chance.choice(items)
            done = core.put_back(item)
            self.note(core, "改回去", item.title, getattr(item.what, "text", item.what), done.is_changed, done.skipped)

    def do_take_back(self, core: CatalogCore) -> None:
        """「刪掉的和換掉的」拿回來一件"""
        if not core.thrown:
            return
        entry, found = self.chance.choice(core.thrown), []
        core.bring_scores(entry.scores, found.append)
        while not found and self.jobs.busy:
            self.jobs.step()
        if found and found[0].failed is None:
            now = next((row for _name, place in self.places(core) for row in movable(core.view.at(place)) if row.part_id == entry.part_id), None)
            try:
                core.take_back(entry.mark, found[0].lost)
            except NotThere:
                return
            if now is not None:
                self.taken_out.add(now.md5)
            self.note(core, "拿回來", entry.title, entry.name)

    def do_seen(self, core: CatalogCore) -> None:
        """看過了"""
        core.mark_seen()
        self.note(core, "看過了")

    def do_rename(self, core: CatalogCore) -> None:
        """一個聲部改名"""
        name, _place, row = self.some_row(core, has_score=False)
        words = f"{row.name}{len(self.done)}"
        core.rename_voice(row.part_id, words)
        self.note(core, "改名", name, row.name, words)

    def do_reopen(self, core: CatalogCore) -> None:
        """關掉再開"""
        core.stop()
        again = self.computer(core._device)
        again.start()
        if core is self.here:
            self.here = again
        else:
            self.there = again
        self.note(core, "重開")

    def do_lose_answer(self, core: CatalogCore) -> None:
        """接下來有一個請求沒有回應，做了或沒做"""
        number, is_done = self.google.requests + self.chance.randint(1, 6), self.chance.random() < 0.5
        self.google.fail_at(number, CatalogErrorKind.OFFLINE, applied=is_done)
        self.note(core, "沒收到回應", is_done)

    def do_wait(self, core: CatalogCore) -> None:
        """背後往下做幾件"""
        core.look()
        count = self.chance.choice((1, 2, 3, 5, 8, 13, 21, 40))
        for _time in range(count):
            self.jobs.one_more()
        self.note(core, "等", count)

    def do_sync(self, core: CatalogCore) -> None:
        """都送完"""
        self.google.stop_failing()
        self.sync()
        self.note(core, "都送完")


class TestAtRandom(unittest.TestCase):
    """平常只跑幾輪，由編號決定，每次都一樣"""

    def test_every_score_is_somewhere_and_where_it_was_put(self):
        for seed in range(ROUNDS):
            with self.subTest(seed=seed):
                self.assertEqual(played(seed), "")


def played(seed: int, how: str = "go") -> str:
    """做一輪，回傳哪裡不對與做了什麼；都對時是空字串"""
    case = MovedRound(how)
    try:
        with time_limit(f"{how} 第 {seed} 輪"):
            case.setUp()
            getattr(case, how)(seed)
    except (Exception, Stuck) as error:
        place = traceback.extract_tb(error.__traceback__)[-1] if not isinstance(error, AssertionError) else ""
        told = "\n   ".join(getattr(case, "done", ()))
        return f"{how} 第 {seed} 輪 {type(error).__name__} {error} {place}\n   {told}"
    finally:
        case.doCleanups()
    return ""


if __name__ == "__main__":
    run_rounds(played, ("go",))
