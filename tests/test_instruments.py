# -*- coding: utf-8 -*-
"""
樂器對照從譜庫核心改：全名、英文、譜上的寫法、聲部組、聲部名稱寫中文或英文，全部的曲目一起換
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import SHEET_INSTRUMENTS, SHEET_PARTS, SHEET_SECTIONS, STAMPS
from core.catalog_drive_names import DriveNames
from core.catalog_import import PieceImport, VoiceImport
from core.catalog_scores import score_place
from core.catalog_steps import Area, Spot
from core.constants import LOCALE_EN, LOCALE_ZH_TW, OrchestraType
from core.drive_name_keys import file_key
from core.instrument_book import PassedOver
from core.instrument_edits import BadName, InstrumentField, NameProblem
from core.voice_edits import add_voice
from services.catalog_core import CatalogCore
from services.file_service import FileService
from tests.catalog_core_case import CoreTestCase, read_as_one

CHINESE, WESTERN = OrchestraType.CHINESE, OrchestraType.WESTERN


class InstrumentTestCase(CoreTestCase):
    """幾首有樂器表的曲目"""

    def setUp(self):
        super().setUp()
        self.core = self.open()

    def piece(self, title: str, *voices: str) -> str:
        """匯入一首，都還沒有譜"""
        return self.core.import_piece(PieceImport(title, "", "", tuple(VoiceImport(voice, "") for voice in voices)))

    def old_voice(self, piece_id: str, name: str) -> None:
        """這一版之前就在譜庫裡的聲部，照當時打的存著"""
        edition = self.core.view.piece(piece_id).edition_id
        self.core._change(lambda edits: edits.add(SHEET_PARTS, {"edition_id": edition, "instrument_name": name, "sort_order": "99"}))

    def names(self, piece_id: str) -> list:
        """一首的聲部名稱"""
        return [voice.name for voice in self.core.view.piece(piece_id).voices]

    def stored(self) -> list:
        """存進譜庫的聲部名稱"""
        return [row["instrument_name"] for row in self.core._state.rows[SHEET_PARTS].values()]

    def listed(self) -> list:
        """設定的「樂器」：樂團、聲部組、樂器"""
        return [(group.orchestra, group.section, [entry.name for entry in group.entries]) for group in self.core.view.instruments]

    def entry(self, name: str):
        """設定裡列出來的一種樂器"""
        return next(entry for group in self.core.view.instruments for entry in group.entries if entry.name == name)

    def id(self, name: str) -> str:
        """哪種樂器"""
        return self.core.view.book.instrument_of(name)

    def set_words(self, name: str, field: InstrumentField, text: str) -> int:
        """改一種樂器的全名、英文或譜上的寫法；回傳有幾首跟著換"""
        return self.core.set_instrument(self.id(name), field, text).pieces

    def set_section(self, name: str, orchestra: OrchestraType, section: str) -> int:
        """改一種樂器的聲部組；回傳有幾首一起換"""
        return self.core.set_instrument_section(self.id(name), orchestra, section)

    def refused(self, name: str, field: InstrumentField, text: str) -> BadName:
        """改不成，而且什麼都沒有變"""
        before = self.core._state.rows
        with self.assertRaises(BadName) as caught:
            self.core.set_instrument(self.id(name), field, text)
        self.assertEqual(self.core._state.rows, before)
        return caught.exception


class TestNames(InstrumentTestCase):
    """改全名"""

    def test_every_piece_changes_and_it_can_be_undone(self):
        first, second = self.piece("望春風", "高嗩 1", "二胡"), self.piece("月夜", "高音嗩吶")
        self.piece("四季", "梆笛")
        self.assertEqual(self.set_words("高音嗩吶", InstrumentField.NAME, "大嗩吶"), 2)
        self.assertEqual((self.names(first), self.names(second)), (["大嗩吶 I", "二胡"], ["大嗩吶"]))
        self.assertEqual((self.core.view.piece(first).voices[0].section, self.entry("大嗩吶").english), ("吹管", "Soprano Suona"))
        self.assertEqual(self.core.undo().spot, Spot(Area.SETTINGS, instrument_id=self.id("高音嗩吶")))
        self.assertEqual((self.names(first), self.names(second)), (["高音嗩吶 I", "二胡"], ["高音嗩吶"]))
        self.assertEqual(self.core._state.rows[SHEET_INSTRUMENTS], {})

    def test_the_old_name_is_still_known_and_the_voices_are_not_rewritten(self):
        piece = self.piece("望春風", "二胡 I")
        self.set_words("二胡", InstrumentField.NAME, "南胡")
        self.assertEqual((self.stored(), self.entry("南胡").aliases), (["二胡 I"], ("二胡",)))
        self.core.add_voice(piece, "", "erhu 2")
        self.assertEqual(self.names(piece), ["南胡 I", "南胡 II"])
        self.set_words("南胡", InstrumentField.NAME, "二胡")
        self.assertEqual((self.names(piece), self.entry("二胡").aliases), (["二胡 I", "二胡 II"], ()))

    def test_the_name_that_is_stored_cannot_be_taken_out(self):
        """聲部存的就是它；從「譜上也會寫成」拿掉時說一聲，留著"""
        piece = self.piece("望春風", "二胡 I", "二胡 II")
        self.set_words("二胡", InstrumentField.NAME, "南胡")
        done = self.core.set_instrument(self.id("二胡"), InstrumentField.ALIASES, "奚琴")
        self.assertEqual([(error.problem, error.words) for error in done.refused], [(NameProblem.ORIGINAL, "二胡")])
        self.assertEqual((self.names(piece), self.entry("南胡").aliases), (["南胡 I", "南胡 II"], ("奚琴", "二胡")))

    def test_a_way_of_writing_that_is_taken_out_does_not_lose_the_voices(self):
        """以前存著「高嗩1」的，「高嗩」從「譜上也會寫成」拿掉之後還是同一種樂器"""
        piece = self.piece("望春風", "二胡")
        self.old_voice(piece, "高嗩1")
        self.assertEqual(self.set_words("高音嗩吶", InstrumentField.ALIASES, "s.suona"), 0)
        self.assertEqual((self.names(piece), self.stored()), (["二胡", "高音嗩吶 I"], ["二胡", "高音嗩吶 I"]))
        self.core.add_voice(piece, "", "高嗩 2")
        self.assertEqual(self.names(piece)[-1], "高嗩 II")

    def test_coming_back_keeps_what_was_added_meanwhile(self):
        """改全名之後加的聲部，復原之後還是同一種樂器；內建的、社團自己加的都是"""
        for name, renamed in (("二胡", "南胡"), ("排鼓", "中國排鼓")):
            with self.subTest(name=name):
                piece, instrument = self.piece(f"{name}曲", name), self.id(name)
                self.core.set_instrument(instrument, InstrumentField.NAME, renamed)
                self.core._change(lambda edits: add_voice(edits, piece, "", f"{renamed} 2"))
                self.assertEqual(self.names(piece), [renamed, f"{renamed} II"])
                self.core.set_instrument(instrument, InstrumentField.NAME, name)
                self.assertEqual(self.names(piece), [name, f"{name} II"])
                self.assertEqual({self.id(each) for each in self.stored()[-2:]}, {instrument})

    def test_only_what_changed_is_written(self):
        """跟內建的一樣的欄空著：兩台各改不同的欄才合得起來"""
        self.piece("望春風", "二胡")
        self.set_words("二胡", InstrumentField.NAME, "南胡")
        row, = self.core._state.rows[SHEET_INSTRUMENTS].values()
        filled = {key: value for key, value in row.items() if value and key not in ("id", "sort_order", *STAMPS)}
        self.assertEqual(filled, {"name_zh": "南胡", "stored_name": "二胡"})
        self.set_words("二胡", InstrumentField.NAME, "二胡")
        self.assertEqual(self.core._state.rows[SHEET_INSTRUMENTS][row["id"]]["name_zh"], "")

    def test_names_that_cannot_be_used(self):
        self.piece("望春風", "二胡", "高胡", "口白")
        for text, problem in (
            ("", NameProblem.BLANK), (" ", NameProblem.BLANK), ("二胡、南胡", NameProblem.UNCLEAR), ("二胡 I", NameProblem.UNCLEAR),
            ("高胡", NameProblem.THERE), ("g.hu", NameProblem.TAKEN), ("口白", NameProblem.THERE), ("二胡一", NameProblem.UNCLEAR),
            ("中胡", NameProblem.THERE), ("Zhonghu", NameProblem.THERE),
        ):
            with self.subTest(text=text):
                self.assertIs(self.refused("二胡", InstrumentField.NAME, text).problem, problem)
        self.assertEqual(self.refused("二胡", InstrumentField.NAME, "g.hu").owner, "高胡")

    def test_an_instrument_not_used_here_leaves_its_name_free(self):
        """內建的、譜庫沒有用到的不擋社團自己加的：竹笛改成笛子，就是那一種"""
        piece = self.piece("望春風", "竹笛 1")
        self.assertEqual(self.set_words("竹笛", InstrumentField.NAME, "笛子"), 1)
        self.assertEqual((self.names(piece), self.entry("笛子").english), (["笛子 I"], "Dizi"))


class TestOtherWays(InstrumentTestCase):
    """譜上也會寫成什麼"""

    def test_a_new_way_is_understood_everywhere(self):
        """以前打的也算；說出有幾首跟著換"""
        first, second = self.piece("望春風", "賽洛 1", "二胡"), self.piece("月夜", "大提琴")
        self.assertEqual(self.names(first), ["賽洛 I", "二胡"])
        self.assertEqual(self.set_words("大提琴", InstrumentField.ALIASES, "Violoncello、賽洛"), 1)
        self.assertEqual((self.names(first), self.names(second)), (["大提琴 I", "二胡"], ["大提琴"]))
        draft = read_as_one(self.core, [self.folder("四季", "四季-賽洛.pdf", "四季-二胡.pdf")])
        self.assertEqual([file.voice for file in draft.parts], ["二胡", "大提琴"])

    def test_what_they_typed_is_kept_tidy(self):
        self.piece("望春風", "大提琴")
        self.set_words("大提琴", InstrumentField.ALIASES, "賽洛, cello；賽 洛；Violoncello")
        self.assertEqual(self.entry("大提琴").aliases, ("賽洛", "Violoncello"))

    def test_a_way_belongs_to_one_instrument(self):
        self.piece("望春風", "大提琴", "低音提琴")
        done = self.core.set_instrument(self.id("大提琴"), InstrumentField.ALIASES, "Violoncello、BASS、低音提琴、賽洛 1、賽洛、賽洛一")
        self.assertEqual([(error.problem, error.words, error.owner) for error in done.refused], [
            (NameProblem.TAKEN, "BASS", "低音提琴"), (NameProblem.THERE, "低音提琴", "低音提琴"), (NameProblem.UNCLEAR, "賽洛 1", ""),
        ])
        self.assertEqual(self.entry("大提琴").aliases, ("Violoncello", "賽洛", "賽洛一"))

    def test_one_they_made_themselves_joins_the_other(self):
        """認不得的先設了聲部組，才發現就是大提琴"""
        piece = self.piece("望春風", "賽洛", "二胡")
        self.set_section("賽洛", CHINESE, "拉弦")
        self.set_words("賽洛", InstrumentField.ALIASES, "賽羅")
        self.assertEqual(self.set_words("大提琴", InstrumentField.ALIASES, "Violoncello、賽洛"), 1)
        self.assertEqual((self.names(piece), self.entry("大提琴").aliases), (["大提琴", "二胡"], ("Violoncello", "賽洛", "賽羅")))
        self.assertEqual(len(self.core._state.rows[SHEET_INSTRUMENTS]), 1)
        self.core.undo()
        self.assertEqual((self.names(piece), self.entry("賽洛").aliases), (["賽洛", "二胡"], ("賽羅",)))

    def test_only_the_name_changes_not_the_section(self):
        """聲部組是看名稱認出來的，或併進來的那一種在舊的對照上是別組：都留在原本的"""
        piece = self.piece("望春風", "京胡", "大提琴", "賽洛")
        self.core._change(lambda edits: edits.add(SHEET_SECTIONS, {
            "orchestra_type": "chinese", "instrument": "賽洛", "section": "吹管",
        }))
        self.set_words("京胡", InstrumentField.NAME, "夜鶯")
        self.set_words("大提琴", InstrumentField.ALIASES, "賽洛")
        self.assertEqual([(voice.name, voice.section) for voice in self.core.view.piece(piece).voices], [
            ("夜鶯", "拉弦"), ("大提琴", "低音"), ("大提琴", "低音"),
        ])


class TestLanguage(InstrumentTestCase):
    """聲部名稱寫中文或英文"""

    def test_percussion_split_among_desks(self):
        """「擊樂 1-1、1-2、2-1、2-2」四份：匯入、重打、加一個、換語言、換樂器對照之後都照原樣，檔名與狀態也是；新笛 1-2 還是兩部"""
        desks = ["擊樂 1-1", "擊樂 1-2", "擊樂 2-1", "擊樂 2-2"]
        draft = read_as_one(self.core, [self.folder("秋決", *(f"秋決-{name}.pdf" for name in (*desks, "新笛 1-2")))])
        self.assertEqual([draft.written(file) for file in draft.parts], ["新笛 I、II", *desks])
        self.core.set_instrument(self.id("二胡"), InstrumentField.ALIASES, "南胡")
        draft.follow(self.core.view.book)
        self.assertEqual([draft.written(file) for file in draft.parts], ["新笛 I、II", *desks])
        piece = self.core.import_piece(draft.chosen())
        self.assertEqual((self.names(piece), self.stored()), (["新笛 I、II", *desks], ["新笛 I、II", *desks]))
        voices = {voice.name: voice.part_id for voice in self.core.view.piece(piece).voices}
        self.core.rename_voice(voices["擊樂 1-2"], "擊樂 3-1")
        self.core.rename_voice(voices["擊樂 1-2"], "perc 1-2")
        added = self.core.add_voice(piece, "", "擊樂 1-3")
        self.assertEqual(self.core.view.piece(piece).voices[-1].part_id, added)
        self.assertEqual(sorted(self.names(piece)), sorted([*desks, "擊樂 1-3", "新笛 I、II"]))
        told = {score_place(self.core._state.rows, LOCALE_ZH_TW, part_id).voice for part_id in voices.values()}
        self.assertEqual(told, {*desks, "新笛 I、II"})
        names = DriveNames().of(self.core._state.rows, LOCALE_ZH_TW)[piece]
        self.assertIn("擊樂 1-2.pdf", names[file_key(voices["擊樂 1-2"])])
        self.core.set_voice_language(LOCALE_EN)
        self.assertIn("Percussion 1-2", self.names(piece))
        self.core.set_voice_language(LOCALE_ZH_TW)
        self.core.set_instrument(self.id("擊樂"), InstrumentField.NAME, "打擊樂器")
        self.assertIn("打擊樂器 1-2", self.names(piece))

    def test_only_what_is_shown_changes(self):
        names = ["梆笛", "新笛 I、II", "高笛", "高音嗩吶 I", "揚琴（線譜）", "竹笛 I 兼口笛", "口白"]
        piece = self.piece("望春風", *names)
        before = self.core._state.rows[SHEET_PARTS]
        self.core.set_voice_language(LOCALE_EN)
        self.assertEqual(self.names(piece), [
            "Bangdi", "Xindi I, II", "高笛", "Soprano Suona I", "Yangqin (線譜)", "竹笛 I 兼口笛", "口白",
        ])
        self.assertEqual(self.core._state.rows[SHEET_PARTS], before)
        self.core.set_voice_language(LOCALE_ZH_TW)
        self.assertEqual(self.names(piece), names)

    def test_names_typed_in_english_are_the_same_instruments(self):
        piece = self.piece("望春風", "二胡 I")
        self.core.set_voice_language(LOCALE_EN)
        self.core.add_voice(piece, "", "Erhu 2")
        self.core.rename_voice(self.core.view.piece(piece).voices[0].part_id, "Gaohu")
        self.assertEqual((self.names(piece), self.stored()), (["Gaohu", "Erhu II"], ["高胡", "二胡 II"]))

    def test_what_is_being_imported_is_written_the_same_way(self):
        """匯入頁先看到的，就是匯入之後的；改名稱時打哪一種語言都認"""
        self.core.set_voice_language(LOCALE_EN)
        folder = self.folder("月夜", "月夜-b.di.pdf", "月夜-中嗩.pdf", "月夜-傳統中嗩.pdf", "月夜-口白.pdf")
        draft = read_as_one(self.core, [folder])
        self.assertEqual([draft.written(file) for file in draft.parts], ["Bangdi", "Keyed Alto Suona", "Traditional Alto Suona", "口白"])
        draft.rename(draft.parts[3], "Erhu 1")
        written = sorted(draft.written(file) for file in draft.parts)
        piece = self.core.import_piece(draft.chosen())
        self.assertEqual(sorted(self.names(piece)), written)
        self.assertEqual(sorted(self.stored()), sorted(["梆笛", "中音嗩吶", "傳統中音嗩吶", "二胡 I"]))

    def test_their_own_english_name(self):
        piece = self.piece("望春風", "口白 I", "二胡")
        self.core.set_voice_language(LOCALE_EN)
        self.assertEqual(self.set_words("口白", InstrumentField.ENGLISH, "Narrator"), 1)
        self.set_words("二胡", InstrumentField.ENGLISH, "Er-hu")
        self.assertEqual(self.names(piece), ["Narrator I", "Er-hu"])
        self.set_words("二胡", InstrumentField.ENGLISH, "")
        self.assertEqual(self.names(piece), ["Narrator I", "Erhu"])
        self.assertIs(self.refused("口白", InstrumentField.ENGLISH, "Erhu").problem, NameProblem.THERE)

    def test_how_many_pieces_change_is_what_is_seen(self):
        """寫中文時改英文名、寫英文時改全名，沒有一首的名稱會變"""
        self.piece("望春風", "二胡")
        self.assertEqual(self.set_words("二胡", InstrumentField.ENGLISH, "Er-hu"), 0)
        self.core.set_voice_language(LOCALE_EN)
        self.assertEqual(self.set_words("二胡", InstrumentField.NAME, "南胡"), 0)
        self.assertEqual(self.set_words("二胡", InstrumentField.ENGLISH, "Nanhu"), 1)

    def test_a_library_in_english_starts_with_english(self):
        """沒有選過時跟譜庫目錄的欄位語言"""
        core = CatalogCore(os.path.join(self.temporary, "english"), FileService(), LOCALE_EN)
        piece = core.import_piece(PieceImport("望春風", "", "", (VoiceImport("二胡 1", ""),)))
        self.assertEqual([voice.name for voice in core.view.piece(piece).voices], ["Erhu I"])
        core.set_voice_language(LOCALE_ZH_TW)
        self.assertEqual([voice.name for voice in core.view.piece(piece).voices], ["二胡 I"])
        core.set_voice_language(LOCALE_EN)
        self.assertEqual([voice.name for voice in core.view.piece(piece).voices], ["Erhu I"])

    def test_saving_a_name_that_only_looks_different_changes_nothing(self):
        """以前存著「高嗩1」，畫面寫全名；沒有改就按 Enter 不算一步"""
        piece = self.piece("望春風", "二胡")
        self.old_voice(piece, "高嗩1")
        self.assertEqual(self.names(piece), ["二胡", "高音嗩吶 I"])
        steps = self.core.turns
        self.core.rename_voice(self.core.view.piece(piece).voices[1].part_id, "高音嗩吶 I")
        self.assertEqual((self.stored(), self.core.turns), (["二胡", "高嗩1"], steps))


class TestSections(InstrumentTestCase):
    """聲部組"""

    def test_every_piece_of_that_kind_of_orchestra_changes(self):
        first, second = self.piece("望春風", "二胡", "大提琴"), self.piece("月夜", "高胡", "CELLO 1")
        western = self.piece("四季", "小提琴", "大提琴")
        self.assertEqual(self.set_section("大提琴", CHINESE, "拉弦"), 2)
        self.assertEqual(
            [self.core.view.piece(piece).voices[1].section for piece in (first, second, western)], ["拉弦", "拉弦", "弦樂"],
        )
        self.assertEqual(self.set_section("大提琴", CHINESE, "拉弦"), 0)  # 再選同一個
        self.core.undo()
        self.assertEqual(self.core.view.piece(first).voices[1].section, "低音")

    def test_two_rows_of_one_instrument_in_the_old_table(self):
        """寫著全名的那一列為準；另一列寫得不同，說得出來，選過聲部組就不必再說"""
        self.piece("望春風", "二胡")

        def plan(edits):
            """舊視窗寫的"""
            for instrument, section in (("Erhu", "彈撥"), ("二胡", "低音"), ("erhu 1", "低音")):
                edits.add(SHEET_SECTIONS, {"orchestra_type": "chinese", "instrument": instrument, "section": section})
        self.core._change(plan)
        self.assertEqual(self.entry("二胡").section(CHINESE), "低音")
        self.assertEqual(self.core.view.book.passed_over, [PassedOver(self.id("二胡"), "Erhu", CHINESE, "彈撥")])
        self.set_section("二胡", CHINESE, "拉弦")
        self.assertEqual(self.core.view.book.passed_over, [])

    def test_they_are_listed_by_section_from_the_top_of_the_score(self):
        self.piece("望春風", "口白", "二胡 II", "二胡 I", "大提琴", "新笛 I、II", "梆笛", "竹笛 I 兼口笛", "揚琴（簡譜）", "竹笛")
        self.piece("四季", "大提琴", "小提琴", "長笛", "定音鼓")
        self.assertEqual(self.listed(), [
            (CHINESE, "吹管", ["梆笛", "新笛", "竹笛"]), (CHINESE, "彈撥", ["揚琴"]), (CHINESE, "拉弦", ["二胡"]),
            (CHINESE, "低音", ["大提琴"]), (CHINESE, "", ["口白"]),
            (WESTERN, "木管", ["長笛"]), (WESTERN, "打擊", ["定音鼓"]), (WESTERN, "弦樂", ["小提琴", "大提琴"]),
        ])

    def test_every_one_in_the_old_table_is_there(self):
        """舊的聲部組對照一項都不少，連同選過「其他」的、譜庫沒有用到的、名稱是兩樣樂器的"""
        old = [
            ("chinese", "二胡", "低音"), ("chinese", "口白", "其他"), ("chinese", "竹笛兼口笛", "吹管"), ("chinese", "打擊", "打擊"),
            ("western", "Horn in F", "木管"), ("western", "Kazoo", "木管"), ("chinese", "大提琴", "拉弦"), ("western", "大提琴", "低音"),
        ]

        def plan(edits):
            """舊視窗寫的"""
            for orchestra, instrument, section in old:
                edits.add(SHEET_SECTIONS, {"orchestra_type": orchestra, "instrument": instrument, "section": section})
        self.core._change(plan)
        found = {
            (entry.name, each.value): entry.section(each)
            for group in self.core.view.instruments for entry in group.entries for each in OrchestraType
        }
        for name, orchestra, section in (
            ("二胡", "chinese", "低音"), ("口白", "chinese", "其他"), ("竹笛兼口笛", "chinese", "吹管"), ("擊樂", "chinese", "打擊"),
            ("法國號", "western", "木管"), ("Kazoo", "western", "木管"), ("大提琴", "chinese", "拉弦"), ("大提琴", "western", "低音"),
        ):
            with self.subTest(name=name, orchestra=orchestra):
                self.assertEqual(found[name, orchestra], section)
        self.set_section("口白", CHINESE, "打擊")
        self.assertEqual(self.entry("口白").section(CHINESE), "打擊")
        self.assertEqual(len(self.core._state.rows[SHEET_SECTIONS]), len(old))


if __name__ == "__main__":
    unittest.main()
