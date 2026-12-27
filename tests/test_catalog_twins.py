# -*- coding: utf-8 -*-
"""
兩台電腦都離線加了同一首：只有一台問，照匯入的規則選了之後兩台都一樣，用到它的演出與時長跟著走
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import SHEET_DURATIONS, SHEET_EDITIONS, SHEET_PARTS, SHEET_PERFORMANCES, SHEET_PIECES
from core.catalog_namesakes import Asks, Choice, Wanted, Way
from core.models import Headcount
from services.catalog_core import CatalogCore
from tests.catalog_core_case import GoogleCoreTestCase

TITLE = "陽關三疊"


class TestTwins(GoogleCoreTestCase):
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
        asked = self.second.view.question(Wanted(twin.title, composer or twin.composer, arranger, twin.piece_id), choice)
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


if __name__ == "__main__":
    unittest.main()
