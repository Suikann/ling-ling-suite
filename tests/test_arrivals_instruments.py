# -*- coding: utf-8 -*-
"""
沒登入時整理的併進譜庫，兩邊的樂器對照寫得不同：每一個聲部都還是原本那種樂器，譜庫原本的也是
"""
import os
import sys
import unittest
from dataclasses import replace
from typing import List, Tuple

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import SHEET_INSTRUMENTS, SHEET_PARTS
from core.catalog_import import PieceImport, VoiceImport
from core.catalog_namesakes import Choice, Way
from core.constants import OrchestraType
from core.instrument_book import InstrumentBook, InstrumentEntry
from core.instrument_edits import InstrumentField
from core.models import Headcount
from services.catalog_arrivals import Arrivals, Counted
from services.catalog_core import CatalogCore
from tests.synthetic_pdfs import numbered_pdf
from tests.test_arrivals import TwoComputersTestCase

NAME, ENGLISH, ALIASES = InstrumentField.NAME, InstrumentField.ENGLISH, InstrumentField.ALIASES
CHINESE = OrchestraType.CHINESE
SUONA = InstrumentBook().instrument_of("高音嗩吶")


class InstrumentsTestCase(TwoComputersTestCase):
    """self.core 是沒登入時整理的，use_released 之後是譜庫；self.there 是另一台，一直用那個譜庫"""

    def add(self, core: CatalogCore, title: str, *voices: str) -> str:
        """加一首，只有樂器表"""
        return core.import_piece(PieceImport(title, "", "", tuple(VoiceImport(voice, "") for voice in voices)))

    def add_scored(self, title: str, voice: str) -> str:
        """沒登入時加一首，一個聲部、有譜"""
        path = numbered_pdf(os.path.join(self.folder, f"{title}.pdf"), title, pages=1)
        return self.core.import_piece(PieceImport(title, "", "", (VoiceImport(voice, path),)))

    def entry(self, core: CatalogCore, voice: str) -> InstrumentEntry:
        """一個聲部是哪種樂器"""
        return core.view.book.entry_for(voice)

    def write(self, core: CatalogCore, voice: str, field: InstrumentField, text: str) -> None:
        """改一種樂器的一欄；每個字都要收"""
        self.assertEqual(core.set_instrument(self.entry(core, voice).id, field, text).refused, ())

    def group(self, core: CatalogCore, voice: str, section: str) -> None:
        """一種樂器在國樂團換聲部組"""
        core.set_instrument_section(self.entry(core, voice).id, CHINESE, section)

    def meet_there(self) -> None:
        """那一台改的都送上去，這一台接上譜庫、兩台都看得到"""
        self.jobs.advance(60)
        self.use_released()
        self.meet()

    def voices(self, core: CatalogCore, piece: str) -> List[Tuple[str, str]]:
        """一首的每個聲部與聲部組，照畫面寫的"""
        return [(voice.name, voice.section) for voice in core.view.piece(piece).voices]

    def stored(self, piece: str) -> List[str]:
        """一首的聲部存成什麼"""
        parts = [voice.part_id for voice in self.core.view.piece(piece).voices]
        return [self.rows_of(SHEET_PARTS)[part_id]["instrument_name"] for part_id in parts]


class TestTheSameInstrument(InstrumentsTestCase):
    """兩邊同一種樂器，寫法不同"""

    def test_a_built_in_one_written_differently(self):
        """全名、英文、別的寫法、聲部組都改得不同：是同一種，照譜庫的寫"""
        mine = self.add(self.core, "將進酒", "高音嗩吶 I", "高音嗩吶 II", "二胡")
        for field, text in ((NAME, "大嗩吶"), (ENGLISH, "Big Suona"), (ALIASES, "喇叭、高音嗩吶")):
            self.write(self.core, "高音嗩吶", field, text)
        self.group(self.core, "高音嗩吶", "低音")
        theirs = self.add(self.there.core, "百鳥朝鳳", "高音嗩吶")
        for field, text in ((NAME, "嗩吶（高）"), (ENGLISH, "High Suona"), (ALIASES, "海笛、高音嗩吶")):
            self.write(self.there.core, "高音嗩吶", field, text)
        self.group(self.there.core, "高音嗩吶", "彈撥")
        before = self.there.core.view.book.entry(SUONA)
        self.meet_there()
        self.assertEqual(self.voices(self.core, mine), [("嗩吶（高） I", "彈撥"), ("嗩吶（高） II", "彈撥"), ("二胡", "拉弦")])
        self.assertEqual(self.voices(self.core, theirs), [("嗩吶（高）", "彈撥")])
        for core in (self.core, self.there.core):
            self.assertEqual(core.view.book.entry(SUONA), before, "照譜庫的，一欄都沒有變")

    def test_ones_added_on_both_sides_under_the_same_name(self):
        """社團自己加的，兩邊加進來時叫的不同、編號不同，現在的全名一樣：是同一種，不會有兩種竹笛"""
        mine = self.add(self.core, "將進酒", "竹笛 I", "竹笛 II")
        self.group(self.core, "竹笛", "吹管")
        theirs = self.add(self.there.core, "百鳥朝鳳", "細竹笛")
        self.write(self.there.core, "細竹笛", NAME, "竹笛")
        self.meet_there()
        self.assertEqual(self.voices(self.core, mine), [("竹笛 I", "吹管"), ("竹笛 II", "吹管")])
        self.assertEqual(self.voices(self.core, theirs), [("竹笛", "吹管")], "譜庫沒有選聲部組，補上這邊選的")
        self.assertEqual(self.stored(mine), ["細竹笛 I", "細竹笛 II"])
        self.assertEqual({voice.instrument_id for voice in self.core.view.piece(mine).voices}, {self.entry(self.core, "細竹笛").id})

    def test_two_of_mine_do_not_become_one(self):
        """譜庫把竹笛改名成大竹笛，這邊竹笛與大竹笛是兩種：照編號，另一種還是另一種"""
        mine = self.add(self.core, "將進酒", "竹笛", "大竹笛")
        self.group(self.core, "竹笛", "吹管")
        self.group(self.core, "大竹笛", "低音")
        theirs = self.add(self.there.core, "百鳥朝鳳", "竹笛")
        self.write(self.there.core, "竹笛", NAME, "大竹笛")
        self.meet_there()
        self.assertEqual(self.voices(self.core, mine), [("大竹笛", "吹管"), ("另一種大竹笛", "低音")])
        self.assertEqual(self.voices(self.core, theirs), [("大竹笛", "吹管")])

    def test_one_the_catalog_uses_but_never_wrote_down(self):
        """譜庫有口風琴的聲部、沒有寫在樂器對照上：補聲部組與別的寫法，名稱照譜庫的，Drive 上的檔名才不會改"""
        mine = self.add(self.core, "將進酒", "口風琴")
        for field, text in ((NAME, "鍵盤口琴"), (ENGLISH, "Melodica"), (ALIASES, "口風琴、吹琴")):
            self.write(self.core, "口風琴", field, text)
        self.group(self.core, "鍵盤口琴", "吹管")
        theirs = self.add(self.there.core, "百鳥朝鳳", "口風琴 I", "口風琴 II")
        self.meet_there()
        self.assertEqual(self.voices(self.core, theirs), [("口風琴 I", "吹管"), ("口風琴 II", "吹管")])
        self.assertEqual(self.voices(self.core, mine), [("口風琴", "吹管")])
        self.assertEqual(self.entry(self.core, "吹琴").id, self.entry(self.core, "口風琴").id)
        self.assertEqual(self.entry(self.core, "口風琴").english, "")


class TestAnotherInstrument(InstrumentsTestCase):
    """一邊的寫法，是另一邊別種樂器的名稱"""

    def test_mine_is_a_way_to_write_another_one_there(self):
        """譜庫說「大嗩」是高音嗩吶的寫法，這邊的大嗩是自己加的一種：還是另一種，譜庫的寫法不變"""
        mine = self.add(self.core, "將進酒", "大嗩 I", "大嗩 II", "二胡")
        self.group(self.core, "大嗩", "低音")
        theirs = self.add(self.there.core, "百鳥朝鳳", "高音嗩吶")
        self.write(self.there.core, "高音嗩吶", ALIASES, "高嗩、大嗩")
        self.meet_there()
        self.assertEqual(self.voices(self.core, mine), [("另一種大嗩 I", "低音"), ("另一種大嗩 II", "低音"), ("二胡", "拉弦")])
        self.assertEqual(self.voices(self.core, theirs), [("高音嗩吶", "吹管")])
        later = self.add(self.core, "夜深沉", "大嗩 I")
        self.assertEqual(self.voices(self.core, later), [("高音嗩吶 I", "吹管")], "之後匯入的照譜庫認")

    def test_an_original_name_is_better_than_another(self):
        """全名在譜庫是別種的，加進來時的名稱不是：寫原本的名稱"""
        mine = self.add(self.core, "將進酒", "竹筒嗩吶")
        self.write(self.core, "竹筒嗩吶", NAME, "大嗩")
        self.add(self.there.core, "百鳥朝鳳", "高音嗩吶")
        self.write(self.there.core, "高音嗩吶", ALIASES, "高嗩、大嗩")
        self.meet_there()
        self.assertEqual(self.voices(self.core, mine), [("竹筒嗩吶", "吹管")])

    def test_mine_writes_what_is_an_instrument_there(self):
        """這邊說「大嗩」是高音嗩吶的寫法，連同以前存的；譜庫的大嗩是自己加的一種：這邊的是高音嗩吶"""
        mine = self.add(self.core, "將進酒", "大嗩 II", "二胡")
        self.write(self.core, "高音嗩吶", ALIASES, "高嗩、大嗩")
        self.assertEqual(self.voices(self.core, mine), [("高音嗩吶 II", "吹管"), ("二胡", "拉弦")])
        theirs = self.add(self.there.core, "百鳥朝鳳", "大嗩")
        self.group(self.there.core, "大嗩", "低音")
        self.meet_there()
        self.assertEqual(self.voices(self.core, mine), [("高音嗩吶 II", "吹管"), ("二胡", "拉弦")])
        self.assertEqual(self.voices(self.core, theirs), [("大嗩", "低音")])

    def test_my_words_do_not_catch_a_voice_there(self):
        """這邊口風琴的全名、英文、別的寫法，譜庫的聲部正好這樣寫，沒有說是哪種樂器：不帶那幾個寫法"""
        mine = self.add(self.core, "將進酒", "口風琴")
        for field, text in ((NAME, "鍵盤口琴"), (ENGLISH, "Melodica"), (ALIASES, "口風琴、吹琴、小風琴")):
            self.write(self.core, "口風琴", field, text)
        theirs = self.add(self.there.core, "百鳥朝鳳", "鍵盤口琴", "Melodica 2", "吹琴（備用）")
        before = self.voices(self.there.core, theirs)
        kinds = [voice.instrument_id for voice in self.there.core.view.piece(theirs).voices]
        self.meet_there()
        self.assertEqual(self.voices(self.core, theirs), before)
        self.assertEqual([voice.instrument_id for voice in self.core.view.piece(theirs).voices], kinds)
        self.assertEqual(self.entry(self.core, "小風琴").id, self.core.view.piece(mine).voices[0].instrument_id)

    def test_my_words_do_not_catch_something_deleted_there(self):
        """譜庫刪掉的那一首有「吹琴」：拿回來還是吹琴，不會變成口風琴"""
        self.add(self.core, "將進酒", "口風琴")
        self.write(self.core, "口風琴", ALIASES, "吹琴、小風琴")
        self.catalogs.sign_in()
        self.catalogs.use(self.catalogs.create("第二個譜庫"))
        self.jobs.advance(60)
        self.core.undo()
        gone = self.add(self.core, "百鳥朝鳳", "吹琴")
        self.core.remove_piece(gone)
        self.core.bring_waiting()
        self.core.take_back(self.core.thrown[0].mark)
        self.assertEqual(self.voices(self.core, gone), [("吹琴", "")])
        self.assertEqual(self.entry(self.core, "小風琴").name, "口風琴")


class TestNamesNotKnownHere(InstrumentsTestCase):
    """沒登入時還不認得的名稱"""

    def test_the_catalog_tells_which_one_it_is(self):
        mine = self.add(self.core, "將進酒", "大嗩 2", "二胡")
        self.add(self.there.core, "百鳥朝鳳", "高音嗩吶")
        self.write(self.there.core, "高音嗩吶", ALIASES, "高嗩、大嗩")
        self.meet_there()
        self.assertEqual(self.voices(self.core, mine), [("高音嗩吶 II", "吹管"), ("二胡", "拉弦")])

    def test_two_voices_of_a_piece_do_not_become_the_same(self):
        """同一首已經有高音嗩吶 I：大嗩 I 不會變成第二個高音嗩吶 I"""
        mine = self.add(self.core, "將進酒", "高音嗩吶 I", "大嗩 I")
        self.add(self.there.core, "百鳥朝鳳", "高音嗩吶")
        self.write(self.there.core, "高音嗩吶", ALIASES, "高嗩、大嗩")
        self.meet_there()
        self.assertEqual([name for name, _section in self.voices(self.core, mine)], ["高音嗩吶 I", "另一種大嗩 I"])

    def test_a_deleted_voice_does_not_become_the_same_as_one_still_there(self):
        """大嗩 I 刪掉了，那一首還有高音嗩吶 I：拿回來也不會有兩個高音嗩吶 I"""
        mine = self.add(self.core, "將進酒", "高音嗩吶 I", "大嗩 I")
        self.core.remove_voice(self.core.view.piece(mine).voices[1].part_id)
        self.add(self.there.core, "百鳥朝鳳", "高音嗩吶")
        self.write(self.there.core, "高音嗩吶", ALIASES, "高嗩、大嗩")
        self.meet_there()
        self.core.take_back(self.core.thrown[0].mark)
        self.assertEqual([name for name, _section in self.voices(self.core, mine)], ["高音嗩吶 I", "另一種大嗩 I"])


class TestWhatComesAlong(InstrumentsTestCase):
    """跟著曲目走的：刪掉的、切到一半的、這場人數、之後才選好的"""

    def setUp(self):
        """這邊的大嗩是自己加的一種；譜庫的「大嗩」是高音嗩吶"""
        super().setUp()
        self.add(self.there.core, "百鳥朝鳳", "高音嗩吶")
        self.write(self.there.core, "高音嗩吶", ALIASES, "高嗩、大嗩")

    def test_a_deleted_piece_and_a_deleted_voice(self):
        mine = self.add(self.core, "將進酒", "二胡", "大嗩 II")
        self.group(self.core, "大嗩", "低音")
        gone = self.add(self.core, "夜深沉", "大嗩")
        self.core.remove_voice(self.core.view.piece(mine).voices[1].part_id)
        self.core.remove_piece(gone)
        self.meet_there()
        self.assertEqual(sorted(entry.name for entry in self.core.thrown), sorted(["夜深沉", "另一種大嗩 II"]))
        for entry in self.core.thrown:
            self.core.take_back(entry.mark)
        self.assertEqual(self.voices(self.core, mine), [("二胡", "拉弦"), ("另一種大嗩 II", "低音")])
        self.assertEqual(self.voices(self.core, gone), [("另一種大嗩", "低音")])

    def test_a_voice_added_while_cutting(self):
        """切到一半、新增了大嗩 I，還沒收下：收下時是另一種大嗩"""
        whole = numbered_pdf(os.path.join(self.folder, "將進酒.pdf"), "將進酒", pages=4)
        mine = self.core.import_piece(PieceImport("將進酒", "", "", (VoiceImport("二胡", ""),), combined=(whole,)))
        self.group(self.core, "二胡", "拉弦")
        self.add(self.core, "夜深沉", "大嗩")
        self.group(self.core, "大嗩", "低音")
        combined = self.core.view.piece(mine).combined[0].part_id
        draft = self.core.cuts.open(combined, 4)
        draft = self.core.cuts.with_new_voice(replace(draft, cutting=draft.cutting.toggled(2)), "大嗩 I", "")
        self.core.cuts.keep(draft)
        self.meet_there()
        draft = self.core.cuts.open(combined, 4)
        self.assertEqual([voice.name for voice in self.core.cuts.voices(draft)], ["二胡", "另一種大嗩 I"])
        self.core.take_cut(draft)
        self.assertEqual(self.voices(self.core, mine), [("二胡", "拉弦"), ("另一種大嗩 I", "低音")])

    def test_the_headcount_of_a_concert(self):
        """大嗩這場用 3 位：還是那一個聲部的，不是高音嗩吶的"""
        mine = self.add(self.core, "將進酒", "高音嗩吶", "大嗩")
        self.group(self.core, "大嗩", "低音")
        concert = self.core.add_concert("夏季公演", "2027-07-17", "中山堂")
        row, = self.core.add_to_program(concert, [(mine, "")])
        self.core.set_stage_headcount(row, self.core.view.piece(mine).voices[1].part_id, Headcount(3))
        self.meet_there()
        program = next(each for item in self.core.view.concerts.concert(concert).items for each in item.rows)
        found = {voice.name: voice.chosen for voice in self.core.view.concerts.stage(program.id).voices}
        self.assertEqual((found["另一種大嗩"], found["高音嗩吶"]), (Headcount(3), None))

    def test_one_answered_later_is_still_the_same_instrument(self):
        """第一首放好（復原又重做過）之後，譜庫把另一種大嗩改了名、又併進二胡；之後才選好的那一首跟著第一首"""
        first = self.add(self.core, "將進酒", "大嗩 I")
        second = self.add_scored("望春風", "大嗩")
        self.group(self.core, "大嗩", "低音")
        self.meet_there()
        self.core.undo()
        self.core.redo()
        self.assertEqual([voice.name for voice in self.core.twins[0].suite[0].voices], ["另一種大嗩"])
        self.write(self.core, "另一種大嗩", NAME, "社團大嗩")
        self.write(self.core, "二胡", ALIASES, "社團大嗩")
        self.assertEqual(self.voices(self.core, first), [("二胡 I", "拉弦")])
        placed = self.settle(Choice(way=Way.NAMESAKE), composer="某人")
        self.assertEqual(placed.piece_id, second)
        self.assertEqual(self.voices(self.core, second), [("二胡", "拉弦")])

    def test_joining_a_piece_that_has_both(self):
        """併進同名的一首，那裡已經有高音嗩吶：大嗩另外一個聲部，不會放進高音嗩吶"""
        self.add_scored("望春風", "大嗩")
        self.group(self.core, "大嗩", "低音")
        self.there.core.add_voice("b0000002", "", "高音嗩吶")
        self.meet_there()
        self.settle(Choice(way=Way.KEEP, edition_id="e0000003"))
        voices = {voice.name: voice for voice in self.theirs().voices}
        self.assertTrue(voices["高音嗩吶"].missing)
        self.assertFalse(voices["另一種大嗩"].missing)

    def test_what_is_left_when_every_piece_is_asked_about(self):
        """整個拿回去之後，只剩要問的那一首：樂器對照與刪掉的也說得出還沒放進來，按了就放，不會沒有人管"""
        mine = self.add_scored("望春風", "梆笛")
        gone = self.add(self.core, "夜深沉", "口風琴")
        self.group(self.core, "口風琴", "低音")
        self.core.remove_piece(gone)
        self.meet_there()
        self.assertEqual([twin.piece_id for twin in self.core.twins], [mine])
        self.assertEqual(self.core.take_arrived().count, Counted(0, 0, True))
        self.core.undo()
        self.assertEqual((self.core.arrivals.waiting, self.core.thrown), (Counted(0, 0, True), ()))
        self.settle(Choice(way=Way.NAMESAKE), composer="某人")
        self.assertEqual(self.core.arrivals.waiting, Counted(0, 0, True), "選好那一首，其他的還是等人")
        self.core.bring_waiting()
        self.assertEqual((self.core.arrivals, [entry.name for entry in self.core.thrown]), (Arrivals(), ["夜深沉"]))
        self.core.take_back(self.core.thrown[0].mark)
        self.assertEqual(self.voices(self.core, gone), [("口風琴", "低音")])

    def test_undo_and_redo(self):
        mine = self.add(self.core, "將進酒", "二胡", "大嗩 II")
        self.group(self.core, "大嗩", "低音")
        self.core.remove_piece(self.add(self.core, "夜深沉", "大嗩"))
        self.meet_there()
        after, rows = self.voices(self.core, mine), self.instruments()
        thrown = [each.step for each in self.core._state.thrown]
        self.core.undo()
        self.assertEqual((self.core.view.piece(mine), len(self.instruments())), (None, len(rows) - 1))
        self.core.redo()
        self.assertEqual((self.voices(self.core, mine), self.instruments()), (after, rows))
        self.assertEqual([each.step for each in self.core._state.thrown], thrown)
        self.core.undo()
        self.core.bring_waiting()
        self.assertEqual((self.voices(self.core, mine), self.instruments()), (after, rows))

    def instruments(self) -> List[tuple]:
        """樂器對照的每一列，不看什麼時候改的"""
        return [tuple(row[key] for key in ("id", "stored_name", "section_chinese")) for row in self.rows_of(SHEET_INSTRUMENTS).values()]


class TestANewCatalog(InstrumentsTestCase):
    """譜庫還沒有曲目：樂器對照整份帶過去"""

    def test_everything_written_here_comes_along(self):
        mine = self.add(self.core, "將進酒", "高音嗩吶 I", "口風琴", "二胡")
        for voice, field, text in (
            ("高音嗩吶", NAME, "大嗩吶"), ("高音嗩吶", ALIASES, "高嗩、喇叭、高音嗩吶"), ("口風琴", ENGLISH, "Melodica"), ("口風琴", ALIASES, "吹琴"),
        ):
            self.write(self.core, voice, field, text)
        self.group(self.core, "二胡", "低音")
        self.group(self.core, "口風琴", "吹管")
        before, voices = self.told(), self.voices(self.core, mine)
        self.catalogs.sign_in()
        self.catalogs.use(self.catalogs.create("第二個譜庫"))
        self.jobs.advance(60)
        self.assertEqual((self.told(), self.voices(self.core, mine)), (before, voices))

    def told(self) -> List[InstrumentEntry]:
        """改過的每一種樂器現在的樣子"""
        return [self.entry(self.core, voice) for voice in ("高音嗩吶", "口風琴", "二胡")]


if __name__ == "__main__":
    unittest.main()
