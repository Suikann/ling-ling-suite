# -*- coding: utf-8 -*-
"""
兩台電腦都離線加了同一首：只有一台問，照匯入的規則選了之後兩台都一樣，用到它的演出與時長跟著走
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import (
    SHEET_CONCERT_HEADCOUNTS, SHEET_DURATIONS, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PERFORMANCES, SHEET_PIECES,
)
from core.catalog_namesakes import Asks, Choice, Wanted, Way
from core.catalog_twins import Undecided
from core.instrument_edits import InstrumentField
from core.models import Headcount
from services.catalog_core import CatalogCore
from tests.catalog_core_case import GoogleCoreTestCase, read_as_one

TITLE = "陽關三疊"


class TwinCase(GoogleCoreTestCase):
    """甲、乙各自離線匯入「陽關三疊」，甲先送出"""

    def setUp(self):
        super().setUp()
        self.first, self.second = self.started("甲"), self.started("乙")
        self.theirs = self.imported_on(self.first, "甲的", f"{TITLE}-總譜.pdf", f"{TITLE}-琵琶.pdf")

    def imported_on(self, core: CatalogCore, folder: str, *files: str) -> str:
        """在一台上匯入，還沒送出"""
        return self.import_into(core, self.folder(folder, *files))

    def meet(self) -> None:
        """甲先送出，乙才讀到，之後都送完"""
        self.first.send_now()
        self.jobs.advance(1)
        for _time in range(3):
            for core in (self.first, self.second):
                core.start()
                self.jobs.advance(60)

    def settle(self, choice: Choice, composer: str = "", arranger: str = ""):
        """在乙選好"""
        twin, = self.second.twins
        asked = self.second.view.question(twin.wanted(composer or twin.composer, arranger), choice)
        placed = self.second.settle_twin(twin.piece_id, asked.answer, composer, arranger)
        self.meet()
        return placed

    def edition(self) -> str:
        """甲那一首的版本"""
        return self.first.view.piece(self.theirs).edition_id

    def titles(self) -> list:
        """兩台都看得到的同名的，連同作曲家；兩台要一樣"""
        found = [sorted((each.title, each.composer) for each in core.view.pieces if each.title == TITLE) for core in (self.first, self.second)]
        self.assertEqual(*found)
        self.assert_same_as_google(self.second)
        return found[0]


class TestTwins(TwinCase):
    """問了、照選的放好"""

    def test_only_the_later_one_asks(self):
        mine = self.imported_on(self.second, "乙的", f"{TITLE}-琵琶.pdf", f"{TITLE}-古箏.pdf")
        self.assertEqual(self.second.twins, ())
        self.meet()
        self.assertEqual(self.first.twins, ())
        twin, = self.second.twins
        self.assertEqual((twin.piece_id, twin.title, [voice.name for voice in twin.suite[0].voices]), (mine, TITLE, ["琵琶", "古箏"]))
        asked = self.second.view.question(Wanted(TITLE, itself=mine))
        self.assertEqual((asked.asks, [each.piece.id for each in asked.pieces], asked.answer), (Asks.WAY, [self.theirs], None))
        self.assertEqual([each.piece_id for each in self.computer("乙").twins], [mine], "關掉再開還會問")

    def test_the_same_piece_with_corrected_scores(self):
        mine = self.imported_on(self.second, "乙的", f"{TITLE}-琵琶.pdf", f"{TITLE}-古箏.pdf")
        piece = self.second.view.piece(mine)
        self.second.set_headcount(piece.voices[1].part_id, Headcount(2))
        lute = piece.voices[0].md5
        self.second._change(lambda edits: edits.add(SHEET_PERFORMANCES, {"piece_id": mine, "edition_id": piece.edition_id}))
        self.second._change(lambda edits: edits.add(SHEET_DURATIONS, {"piece_id": mine, "seconds": "300"}))
        self.meet()
        self.settle(Choice(way=Way.REPLACE, edition_id=self.edition()))
        self.assertEqual(self.titles(), [(TITLE, "")])
        self.assertEqual(self.second.twins, ())
        shown = self.first.view.piece(self.theirs)
        self.assertEqual([(voice.name, voice.headcount) for voice in shown.voices], [("琵琶", Headcount()), ("古箏", Headcount(2))])
        self.assertEqual(shown.voices[0].md5, lute)
        rows = self.kept(self.first).rows
        self.assertEqual([(each["piece_id"], each["edition_id"]) for each in rows[SHEET_PERFORMANCES].values() if each["piece_id"] == self.theirs],
                         [(self.theirs, self.edition())])
        self.assertEqual([each["seconds"] for each in rows[SHEET_DURATIONS].values() if each["piece_id"] == self.theirs], ["300"])
        self.assert_trash_is_right()
        self.second.undo()
        self.meet()
        self.assertEqual(self.titles(), [(TITLE, "")] * 2)
        self.assertEqual([each.piece_id for each in self.second.twins], [mine], "復原之後再問一次")

    def test_another_edition(self):
        self.imported_on(self.second, "乙的", f"{TITLE}-琵琶.pdf")
        self.meet()
        placed = self.settle(Choice(way=Way.EDITION, name="乙打的", old_name="甲打的"))
        self.assertEqual((placed.piece_id, self.titles()), (self.theirs, [(TITLE, "")]))
        labels = [each["edition_label"] for each in self.kept(self.first).rows[SHEET_EDITIONS].values() if each["piece_id"] == self.theirs]
        self.assertEqual(sorted(labels), ["乙打的", "甲打的"])

    def test_mine_has_two_editions(self):
        """自己的那一首有兩個版本也問，一個版本一個版本答，不會無聲留成兩首"""
        mine = self.imported_on(self.second, "乙的", f"{TITLE}-琵琶.pdf")
        draft = read_as_one(self.second, [self.folder("乙的大字版", f"{TITLE}-琵琶.pdf")])
        choice = Choice(way=Way.EDITION, name="大字版", old_name="手抄本")
        self.second.import_pieces([[draft.chosen(self.second.view.question(draft.wanted, choice).answer)]])
        own = {row["md5"] for row in self.kept(self.second).rows[SHEET_PARTS].values() if row["md5"]}
        self.meet()
        twin, = self.second.twins
        self.assertEqual((twin.piece_id, [each.name for each in twin.editions]), (mine, ["手抄本", "大字版"]))
        first = self.second.twin_question(twin, Choice(way=Way.EDITION, name="手抄本", old_name="甲打的")).answer
        second = self.second.twin_question(twin, Choice(way=Way.EDITION, name="大字版"), answers=[first]).answer
        self.second.settle_twin(mine, first, others=[second])
        self.meet()
        self.assertEqual((self.titles(), self.second.twins), ([(TITLE, "")], ()))
        rows = self.kept(self.first).rows
        labels = [each["edition_label"] for each in rows[SHEET_EDITIONS].values() if each["piece_id"] == self.theirs]
        self.assertEqual(sorted(labels), sorted(["甲打的", "手抄本", "大字版"]))
        self.assertLessEqual(own, {row["md5"] for row in rows[SHEET_PARTS].values()})

    def test_only_the_same_title(self):
        mine = self.imported_on(self.second, "乙的", f"{TITLE}-琵琶.pdf")
        parts = [row_id for row_id, row in self.kept(self.second).rows[SHEET_PARTS].items()]
        self.meet()
        self.settle(Choice(way=Way.NAMESAKE), composer="黎英海")
        self.assertEqual(self.titles(), [(TITLE, ""), (TITLE, "黎英海")])
        self.assertEqual((self.second.twins, self.computer("乙").twins), ((), ()), "選過就不再問")
        self.assertIn(mine, self.kept(self.first).rows[SHEET_PIECES])
        self.assertLessEqual(set(parts), set(self.kept(self.second).rows[SHEET_PARTS]), "只改了作曲家")

    def test_movements_go_to_their_own_place(self):
        """兩台都匯入整套，樂章不一樣多"""
        for core, seasons in ((self.first, ("正月", "二月")), (self.second, ("二月", "三月"))):
            folder = self.folder(f"{core is self.first}/十二月", *(f"{each}/琵琶.pdf" for each in seasons))
            batch, = core.read_batches([folder]).batches
            core.import_pieces([batch.chosen()])
        self.meet()
        twin, = self.second.twins
        asked = self.second.view.question(Wanted(twin.title, itself=twin.piece_id))
        answer = self.second.view.question(
            Wanted(twin.title, itself=twin.piece_id), Choice(way=Way.REPLACE, edition_id=asked.pieces[0].editions[0].id)).answer
        self.second.settle_twin(twin.piece_id, answer)
        self.meet()
        for core in (self.first, self.second):
            entry, = [each for each in core.view.pieces if each.title == "十二月"]
            self.assertEqual([each.name for each in entry.movements], ["正月", "二月", "三月"])
            self.assertEqual([len(core.view.piece(entry.id, each.id).voices) for each in entry.movements], [1, 1, 1])

    def test_different_composers_are_still_asked_about(self):
        """一台寫了作曲家、一台沒寫，還是要問；其中一首刪掉就不問了"""
        mine = self.imported_on(self.second, "乙的", f"{TITLE}-琵琶.pdf")
        self.edit(self.second, SHEET_PIECES, mine, arranger="某人")
        self.meet()
        self.assertEqual(len(self.second.twins), 1)
        self.first.remove_piece(self.theirs)
        self.meet()
        self.assertEqual(self.second.twins, ())


class TestNothingIsLost(TwinCase):
    """合成一首時，自己那首填過的都還在"""

    PIECE = {
        "notes": "借自市立國樂團", "genre": "國樂合奏", "difficulty_level": "3", "opus": "Op. 5", "instrumentation": "笛二、笙一",
        "distinction": "", "title_short": "三疊",
    }
    EDITION = {"publisher": "人民音樂", "year": "1985", "notes": "影印的", "not_for_loan": "TRUE", "catalog_number": "A-12"}

    def mine_filled(self, **more: str) -> str:
        """乙那一首每一欄都填了"""
        mine = self.imported_on(self.second, "乙的", f"{TITLE}-琵琶.pdf", f"{TITLE}-古箏.pdf")
        piece = self.second.view.piece(mine)
        self.edit(self.second, SHEET_PIECES, mine, **{**self.PIECE, **more})
        self.edit(self.second, SHEET_EDITIONS, piece.edition_id, **self.EDITION)
        for voice, notes in zip(piece.voices, ("第三頁缺一角", "要調弦")):
            self.edit(self.second, SHEET_PARTS, voice.part_id, notes=notes)
        return mine

    def row(self, sheet: str, row_id: str) -> dict:
        """甲那一台收到之後的一列"""
        return self.kept(self.first).rows[sheet][row_id]

    def assert_filled(self, sheet: str, row_id: str, expected: dict) -> None:
        """這一列的這幾欄"""
        row = self.row(sheet, row_id)
        self.assertEqual({key: row[key] for key in expected}, expected)

    def notes_of_parts(self) -> dict:
        """留著的那一首，每個聲部的備註"""
        return {voice.name: self.row(SHEET_PARTS, voice.part_id)["notes"] for voice in self.first.view.piece(self.theirs).voices}

    def test_what_the_other_one_leaves_blank_is_filled_in(self):
        self.mine_filled()
        self.meet()
        self.settle(Choice(way=Way.REPLACE, edition_id=self.edition()))
        self.assert_filled(SHEET_PIECES, self.theirs, self.PIECE)
        self.assert_filled(SHEET_EDITIONS, self.edition(), self.EDITION)
        self.assertEqual(self.notes_of_parts(), {"琵琶": "第三頁缺一角", "古箏": "要調弦"})

    def test_another_edition_brings_its_own_columns(self):
        self.mine_filled()
        self.meet()
        placed = self.settle(Choice(way=Way.EDITION, name="乙打的", old_name="甲打的"))
        self.assert_filled(SHEET_EDITIONS, placed.edition_id, {**self.EDITION, "edition_label": "乙打的"})
        self.assert_filled(SHEET_EDITIONS, self.edition(), {"publisher": "", "not_for_loan": "", "edition_label": "甲打的"})
        self.assert_filled(SHEET_PIECES, self.theirs, self.PIECE)

    def test_what_differs_has_to_be_chosen(self):
        """兩邊都填了而不同的，沒選就不放；各選各的；不可外借有一邊標了就留著"""
        mine = self.mine_filled()
        theirs = self.first.view.piece(self.theirs)
        self.edit(self.first, SHEET_PIECES, self.theirs, notes="張老師給的", genre="絲竹", opus="op. 5")
        self.edit(self.first, SHEET_EDITIONS, theirs.edition_id, year="1990")
        self.edit(self.first, SHEET_PARTS, theirs.voices[0].part_id, notes="鉛筆改過")
        self.first.set_headcount(theirs.voices[0].part_id, Headcount(1))
        self.second.set_headcount(self.second.view.piece(mine).voices[0].part_id, Headcount(2))
        for core, piece_id, seconds in ((self.first, self.theirs, "300"), (self.second, mine, "290")):
            core._change(lambda edits: edits.add(SHEET_DURATIONS, {"piece_id": piece_id, "seconds": seconds}))
        self.meet()
        twin, = self.second.twins
        answer = self.second.view.question(twin.wanted("", ""), Choice(way=Way.REPLACE, edition_id=self.edition())).answer
        found = self.second.twin_differences(twin.piece_id, answer)
        self.assertEqual([(each.sheet, each.keys[0]) for each in found], [
            (SHEET_PIECES, "genre"), (SHEET_PIECES, "notes"), (SHEET_EDITIONS, "year"), (SHEET_PARTS, "notes"), (SHEET_PARTS, "headcount_min"),
            (SHEET_DURATIONS, "seconds"),
        ])
        self.assertEqual((found[1].mine["notes"], found[1].theirs["notes"]), ("借自市立國樂團", "張老師給的"))
        before = self.shown(self.second)
        with self.assertRaises(Undecided):
            self.second.settle_twin(twin.piece_id, answer, picks={found[0].place: True})
        self.assertEqual(self.shown(self.second), before, "沒選完的什麼都沒改")
        self.second.settle_twin(twin.piece_id, answer, picks={
            each.place: each.keys[0] in ("genre", "headcount_min", "seconds") for each in found
        })
        self.meet()
        self.assert_filled(SHEET_PIECES, self.theirs, {"notes": "張老師給的", "genre": "國樂合奏", "opus": "op. 5", "difficulty_level": "3"})
        self.assert_filled(SHEET_EDITIONS, self.edition(), {"year": "1990", "publisher": "人民音樂", "not_for_loan": "TRUE"})
        self.assertEqual(self.notes_of_parts(), {"琵琶": "鉛筆改過", "古箏": "要調弦"})
        self.assertEqual(self.first.view.piece(self.theirs).voices[0].headcount, Headcount(2))
        self.assertEqual([row["seconds"] for row in self.kept(self.first).rows[SHEET_DURATIONS].values() if row["piece_id"] == self.theirs], ["290"])
        self.second.undo()
        self.meet()
        self.assertEqual(self.shown(self.second), before)
        self.assert_same_as_google(self.second)

    def test_the_other_ones_scores_are_kept(self):
        """「用別台的譜」：兩邊都有的留別台的，別台沒有的補上"""
        self.imported_on(self.second, "乙的", f"{TITLE}-琵琶.pdf", f"{TITLE}-古箏.pdf")
        self.meet()
        before = self.first.view.piece(self.theirs)
        self.settle(Choice(way=Way.KEEP, edition_id=self.edition()))
        shown = self.first.view.piece(self.theirs)
        self.assertEqual((shown.score.md5, shown.voices[0].md5), (before.score.md5, before.voices[0].md5))
        self.assertEqual([(voice.name, voice.missing) for voice in shown.voices], [("琵琶", False), ("古箏", False)])

    def test_headcounts_of_a_concert_follow(self):
        """乙已經把它排進一場、改了那一場的人數"""
        mine = self.imported_on(self.second, "乙的", f"{TITLE}-琵琶.pdf")
        lute = self.second.view.piece(mine).voices[0].part_id

        def plan(edits):
            """一場演出，琵琶兩個人"""
            performance = edits.add(SHEET_PERFORMANCES, {"piece_id": mine})
            edits.add(SHEET_CONCERT_HEADCOUNTS, {"performance_id": performance, "part_id": lute, "headcount_min": "2"})
        self.second._change(plan)
        self.meet()
        self.settle(Choice(way=Way.REPLACE, edition_id=self.edition()))
        theirs = self.first.view.piece(self.theirs).voices[0].part_id
        self.assertEqual([row["part_id"] for row in self.kept(self.first).rows[SHEET_CONCERT_HEADCOUNTS].values()], [theirs])

    def test_movements_bring_their_columns(self):
        for core, notes in ((self.first, ""), (self.second, "反覆不奏")):
            batch, = core.read_batches([self.folder(f"{core is self.first}/十二月", "正月/琵琶.pdf", "二月/琵琶.pdf")]).batches
            piece_id = core.import_pieces([batch.chosen()])[0].piece_id
            movement = core.view.piece(piece_id).places[1].id
            self.edit(core, SHEET_MOVEMENTS, movement, notes=notes, tempo_marking="慢板" if notes else "")
        self.meet()
        twin, = self.second.twins
        other, = self.second.view.question(twin.wanted("", "")).pieces
        answer = self.second.view.question(twin.wanted("", ""), Choice(way=Way.REPLACE, edition_id=other.editions[0].id)).answer
        self.second.settle_twin(twin.piece_id, answer)
        self.meet()
        rows = [row for row in self.kept(self.first).rows[SHEET_MOVEMENTS].values() if row["name"] in ("正月", "二月")]
        self.assertEqual([(row["name"], row["notes"], row["tempo_marking"]) for row in rows], [("正月", "", ""), ("二月", "反覆不奏", "慢板")])


class TestNothingToAsk(TwinCase):
    """不必問的不問"""

    def setUp(self):
        super(TwinCase, self).setUp()
        self.first, self.second = self.started("甲"), self.started("乙")

    def test_both_were_added_before_their_scores_by_different_composers(self):
        """兩首不同的：不提示，也不併"""
        self.first.create_piece(TITLE, "黎英海")
        self.second.create_piece(TITLE, "王震亞")
        self.meet()
        self.assertEqual((self.first.twins, self.second.twins), ((), ()))
        self.assertEqual(self.titles(), [(TITLE, "王震亞"), (TITLE, "黎英海")])

    def test_mine_has_no_scores_yet(self):
        """自己先建了一首、別台那首有譜：直接併進去，填過的帶過去，不能復原成兩首"""
        self.theirs = self.imported_on(self.first, "甲的", f"{TITLE}-琵琶.pdf")
        mine = self.second.create_piece(TITLE, "黎英海")
        self.edit(self.second, SHEET_PIECES, mine, notes="下半年要演")
        self.meet()
        self.assertEqual((self.second.twins, self.titles()), ((), [(TITLE, "黎英海")]))
        self.assertEqual(self.kept(self.first).rows[SHEET_PIECES][self.theirs]["notes"], "下半年要演")
        self.assertEqual(self.second.joined_into(mine), self.theirs)

    def test_theirs_has_no_scores_yet(self):
        self.theirs = self.first.create_piece(TITLE)
        self.imported_on(self.second, "乙的", f"{TITLE}-琵琶.pdf")
        self.meet()
        self.assertEqual((self.second.twins, self.titles()), ((), [(TITLE, "")]))
        self.assertEqual([voice.missing for voice in self.first.view.piece(self.theirs).voices], [False])

    def test_the_very_same_files(self):
        folder = self.folder("同一份", f"{TITLE}-總譜.pdf", f"{TITLE}-琵琶.pdf")
        self.theirs = self.import_into(self.first, folder)
        self.import_into(self.second, folder)
        self.meet()
        self.assertEqual((self.second.twins, self.titles()), ((), [(TITLE, "")]))
        self.assert_trash_is_right()
        self.second.undo()  # 復原匯入：自己那一首已經不在，不會把別台加的刪掉
        self.meet()
        self.assertEqual(self.titles(), [(TITLE, "")])

    def test_the_very_same_files_heard_as_the_same_instrument(self):
        """一台先說了「小笛」是梆笛才匯入，兩台存的寫法不同：是同一個聲部，不必問，也不會多一列"""
        folder = self.folder("同一份", f"{TITLE}-小笛.pdf", f"{TITLE}-琵琶.pdf")
        self.theirs = self.import_into(self.first, folder)
        self.second.set_instrument(self.second.view.book.instrument_of("梆笛"), InstrumentField.ALIASES, "小笛")
        self.import_into(self.second, folder)
        self.meet()
        self.assertEqual((self.second.twins, self.titles()), ((), [(TITLE, "")]))
        self.assertEqual([voice.name for voice in self.first.view.piece(self.theirs).voices], ["梆笛", "琵琶"])

    def test_the_very_same_files_with_different_notes_are_asked_about(self):
        folder = self.folder("同一份", f"{TITLE}-琵琶.pdf")
        self.theirs, mine = self.import_into(self.first, folder), self.import_into(self.second, folder)
        self.edit(self.first, SHEET_PIECES, self.theirs, notes="甲寫的")
        self.edit(self.second, SHEET_PIECES, mine, notes="乙寫的")
        self.meet()
        self.assertEqual([each.piece_id for each in self.second.twins], [mine])


if __name__ == "__main__":
    unittest.main()
