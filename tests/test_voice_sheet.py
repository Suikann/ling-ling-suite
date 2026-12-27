# -*- coding: utf-8 -*-
"""
改樂器表的測試：經譜庫核心新增、改名、改人數、刪除、換位置、換聲部組、放上預設的，看樂器表變成什麼樣子
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import SHEET_INSTRUMENTS, SHEET_PIECES, SHEET_SECTIONS
from core.catalog_import import PieceImport, VoiceImport
from core.catalog_view import PieceView
from core.models import Headcount
from core.preset_sheets import PRESET_SHEETS
from core.voice_edits import NotThere, typed_headcount
from tests.catalog_core_case import CoreTestCase
from tests.synthetic_pdfs import numbered_pdf

PRESETS = {preset.key: preset.voices for preset in PRESET_SHEETS}


class SheetTestCase(CoreTestCase):
    """一首有樂器表的曲目"""

    def setUp(self):
        super().setUp()
        self.core = self.open()

    def piece(self, title: str, *voices: str, scores: bool = False) -> str:
        """新增一首，回傳它的編號

        Args:
            title: 曲名
            voices: 樂器表
            scores: 每個聲部都有一份譜
        """
        def path(voice: str) -> str:
            """這個聲部的譜"""
            place = os.path.join(self.outside, f"{title}-{voice}.pdf")
            numbered_pdf(place, f"{title}{voice}")
            return place
        return self.core.import_piece(PieceImport(
            title, "", "", tuple(VoiceImport(voice, path(voice) if scores else "") for voice in voices),
        ))

    def opened(self, piece_id: str) -> PieceView:
        """打開一首"""
        return self.core.view.piece(piece_id)

    def part(self, piece_id: str, name: str) -> str:
        """一個聲部的編號"""
        return next(voice.part_id for voice in self.opened(piece_id).voices if voice.name == name)

    def sheet(self, piece_id: str) -> str:
        """樂器表照畫面分段：「吹管 梆笛 曲笛｜拉弦 高胡」；未設定的寫 ?"""
        parts, section = [], None
        for voice in self.opened(piece_id).voices:
            if voice.section != section:
                section = voice.section
                parts.append(section or "?")
            parts[-1] += f" {voice.name}"
        return "｜".join(parts)


class TestAdding(SheetTestCase):
    """新增聲部"""

    def test_a_new_voice_joins_its_section(self):
        for name, beside, expected in (
            ("中胡", "", "吹管 梆笛 曲笛｜彈撥 琵琶｜拉弦 高胡 二胡 中胡｜低音 大提琴"),
            ("中胡", "梆笛", "吹管 梆笛 曲笛｜彈撥 琵琶｜拉弦 高胡 二胡 中胡｜低音 大提琴"),
            ("中胡", "高胡", "吹管 梆笛 曲笛｜彈撥 琵琶｜拉弦 高胡 中胡 二胡｜低音 大提琴"),
            ("擊樂", "梆笛", "吹管 梆笛 曲笛｜彈撥 琵琶｜打擊 擊樂｜拉弦 高胡 二胡｜低音 大提琴"),
            ("神秘樂器", "梆笛", "吹管 梆笛 曲笛｜彈撥 琵琶｜拉弦 高胡 二胡｜低音 大提琴｜? 神秘樂器"),
        ):
            with self.subTest(name=name, beside=beside):
                self.setUp()
                piece = self.piece("望春風", "梆笛", "曲笛", "琵琶", "高胡", "二胡", "大提琴")
                part_id = self.core.add_voice(piece, "", name, self.part(piece, beside) if beside else "")
                self.assertEqual(self.sheet(piece), expected)
                self.assertEqual(self.part(piece, name), part_id)

    def test_one_after_another(self):
        piece, last = self.piece("望春風"), ""
        for name in ("二胡 I", "二胡 II", "梆笛", "揚琴", "二胡 III"):
            last = self.core.add_voice(piece, "", name, last)
        self.assertEqual(self.sheet(piece), "吹管 梆笛｜彈撥 揚琴｜拉弦 二胡 I 二胡 II 二胡 III")

    def test_two_of_the_same_name_are_both_marked(self):
        piece = self.piece("望春風", "二胡 I", "高胡")
        self.core.add_voice(piece, "", "二胡1")
        self.assertEqual([voice.repeated for voice in self.opened(piece).voices], [True, False, True])

    def test_a_piece_someone_only_wrote_the_title_of(self):
        """在試算表上加的曲目可能還沒有版本，新增聲部時一起補上"""
        piece = self.core._change(lambda edits: edits.add(SHEET_PIECES, {"title": "望春風"}))
        self.core.add_voice(piece, "", "二胡")
        self.core.add_voice(piece, "", "梆笛")
        self.assertEqual(self.sheet(piece), "吹管 梆笛｜拉弦 二胡")

    def test_a_voice_has_to_have_a_name(self):
        piece = self.piece("望春風", "梆笛")
        for change in (lambda: self.core.add_voice(piece, "", "  "), lambda: self.core.rename_voice(self.part(piece, "梆笛"), " ")):
            self.assertRaises(ValueError, change)
        self.assertEqual(self.sheet(piece), "吹管 梆笛")

    def test_a_piece_that_is_gone(self):
        with self.assertRaises(NotThere):
            self.core.add_voice("沒有這首", "", "二胡")


class TestChanging(SheetTestCase):
    """改名、改人數、刪除"""

    def test_a_name_that_changes_section_joins_the_new_one(self):
        piece = self.piece("望春風", "梆笛", "琵琶", "高胡", "神秘樂器")
        self.core.rename_voice(self.part(piece, "神秘樂器"), "柳琴")
        self.assertEqual(self.sheet(piece), "吹管 梆笛｜彈撥 琵琶 柳琴｜拉弦 高胡")

    def test_a_name_in_the_same_section_stays_where_it_is(self):
        piece = self.piece("望春風", "二胡", "高胡", "中胡")
        self.core.rename_voice(self.part(piece, "二胡"), "板胡")
        self.assertEqual(self.sheet(piece), "拉弦 板胡 高胡 中胡")

    def test_headcounts_are_read_the_ways_people_write_them(self):
        for words, headcount in (
            ("2", Headcount(2)), ("1-2", Headcount(1, 2)), ("1–2 人", Headcount(1, 2)), ("２～４", Headcount(2, 4)),
            ("2↑", Headcount(2, None, True)), ("2 以上", Headcount(2, None, True)), ("0-1", Headcount(0, 1)),
            ("0 以上", Headcount(0, None, True)), ("5人", Headcount(5)), (" ", Headcount()),
            ("2人以上", Headcount(2, None, True)), ("2 人以上", Headcount(2, None, True)), ("2人↑", Headcount(2, None, True)),
            ("1人-2人", Headcount(1, 2)),
        ):
            with self.subTest(words=words):
                self.assertEqual(typed_headcount(words), headcount)
        for words in ("兩個", "3-1", "0", "-1", "1000", "人"):
            with self.subTest(words=words):
                self.assertRaises(ValueError, typed_headcount, words)

    def test_a_headcount_is_kept(self):
        piece = self.piece("望春風", "梆笛")
        for headcount in (Headcount(1, 2), Headcount(2, None, True), Headcount(0, 1), Headcount()):
            self.core.set_headcount(self.part(piece, "梆笛"), headcount)
            self.assertEqual(self.open().view.piece(piece).voices[0].headcount, headcount)

    def test_removing_a_voice_keeps_the_others_in_order(self):
        piece = self.piece("望春風", "梆笛", "琵琶", "高胡")
        self.core.remove_voice(self.part(piece, "琵琶"))
        self.assertEqual(self.sheet(piece), "吹管 梆笛｜拉弦 高胡")
        with self.assertRaises(NotThere):
            self.core.remove_voice("已經不在")


class TestMoving(SheetTestCase):
    """換位置、換聲部組"""

    def test_scores_go_with_their_voices(self):
        piece = self.piece("望春風", "梆笛", "琵琶", "高胡", "二胡", scores=True)
        scores = {voice.name: voice.md5 for voice in self.opened(piece).voices}
        self.assertEqual(self.core.move_voice(self.part(piece, "二胡"), self.part(piece, "琵琶"), "拉弦"), 0)
        self.assertEqual(self.sheet(piece), "吹管 梆笛｜彈撥 琵琶｜拉弦 二胡 高胡")
        self.core.move_voice(self.part(piece, "二胡"), "", "吹管")
        self.assertEqual(self.sheet(piece), "吹管 二胡 梆笛｜彈撥 琵琶｜拉弦 高胡")
        self.assertEqual({voice.name: voice.md5 for voice in self.opened(piece).voices}, scores)

    def test_crossing_into_another_section_takes_the_instrument_in_every_piece(self):
        piece = self.piece("望春風", "梆笛", "高胡", "二胡 I", "二胡 II", "大提琴")
        other = self.piece("春江花月夜", "梆笛", "二胡", "中胡", "大提琴")
        self.piece("月夜", "中胡")
        self.assertEqual(self.core.move_voice(self.part(piece, "二胡 I"), self.part(piece, "大提琴"), "低音"), 2)
        self.assertEqual(self.sheet(piece), "吹管 梆笛｜拉弦 高胡｜低音 大提琴 二胡 I 二胡 II")
        self.assertEqual(self.sheet(other), "吹管 梆笛｜低音 二胡｜拉弦 中胡｜低音 大提琴")
        self.assertEqual(self.sheet(self.piece("新的一首", "高胡", "二胡 III")), "拉弦 高胡｜低音 二胡 III")

    def test_just_past_the_line_changes_the_section_but_not_the_order(self):
        piece = self.piece("望春風", "高胡", "二胡", "大提琴")
        self.assertEqual(self.core.move_voice(self.part(piece, "二胡"), self.part(piece, "高胡"), "低音"), 1)
        self.assertEqual(self.sheet(piece), "拉弦 高胡｜低音 二胡 大提琴")

    def test_a_section_chosen_from_a_menu(self):
        piece = self.piece("望春風", "梆笛", "木魚", "擊樂", "高胡", "二胡", "中胡", "大提琴")
        self.assertEqual(self.sheet(piece), "吹管 梆笛｜? 木魚｜打擊 擊樂｜拉弦 高胡 二胡 中胡｜低音 大提琴")
        self.core.set_section(self.part(piece, "木魚"), "打擊")
        self.assertEqual(self.sheet(piece), "吹管 梆笛｜打擊 木魚 擊樂｜拉弦 高胡 二胡 中胡｜低音 大提琴")
        self.core.set_section(self.part(piece, "高胡"), "低音")
        self.assertEqual(self.sheet(piece), "吹管 梆笛｜打擊 木魚 擊樂｜拉弦 二胡 中胡｜低音 大提琴 高胡")
        self.assertEqual(self.sheet(piece), self.shown_again(piece))

    def shown_again(self, piece: str) -> str:
        """關掉再開之後的樂器表"""
        self.core = self.open()
        return self.sheet(piece)

    def test_each_kind_of_orchestra_has_its_own_section(self):
        chinese = self.piece("望春風", "二胡", "大提琴")
        western = self.piece("四季", "小提琴", "大提琴")
        self.assertEqual(self.core.set_section(self.part(chinese, "大提琴"), "拉弦"), 1)
        self.assertEqual((self.sheet(chinese), self.sheet(western)), ("拉弦 二胡 大提琴", "弦樂 小提琴 大提琴"))

    def test_parts_printed_together_and_notations_are_the_same_instrument(self):
        """「新笛 I、II」是新笛，「揚琴（簡譜）」是揚琴：換一個，全部一起換，樂器對照只有一列"""
        for voices, instrument in (
            (("新笛 I、II", "新笛 III", "新笛"), "新笛"), (("揚琴（線譜）", "揚琴（簡譜）", "揚琴"), "揚琴"),
            (("口白 I、II", "口白（國語）", "口白 III"), "口白"),
        ):
            for moved in voices:
                with self.subTest(moved=moved):
                    self.setUp()
                    pieces = [self.piece(f"第{number}首", voice, "二胡") for number, voice in enumerate(voices, start=1)]
                    here = pieces[voices.index(moved)]
                    self.assertEqual(self.core.set_section(self.part(here, moved), "低音"), 3)
                    self.assertEqual([self.opened(piece).voices[0].section for piece in pieces if piece != here], ["低音"] * 2)
                    rows = self.core._state.rows[SHEET_INSTRUMENTS].values()
                    self.assertEqual([(row["stored_name"], row["section_chinese"]) for row in rows], [(instrument, "低音")])

    def test_other_ways_to_write_an_instrument_are_counted_too(self):
        pieces = [self.piece("望春風", "大提琴", "二胡"), self.piece("四季", "賽洛 I", "二胡"), self.piece("月夜", "倍革胡", "二胡")]
        self.core._change(lambda edits: edits.add(SHEET_INSTRUMENTS, {"name_zh": "大提琴", "aliases": "賽洛、CELLO"}))
        self.assertEqual(self.core.set_section(self.part(pieces[1], "大提琴 I"), "拉弦"), 2)
        self.assertEqual(self.sheet(pieces[0]), "拉弦 大提琴 二胡")
        self.core.set_section(self.part(pieces[2], "倍革胡"), "拉弦")
        self.assertEqual(self.sheet(pieces[2]), "拉弦 倍革胡 二胡")
        self.assertEqual(len(self.core._state.rows[SHEET_INSTRUMENTS]), 2)

    def test_drums_are_not_all_one_instrument(self):
        piece = self.piece("望春風", "定音鼓", "大鼓", "二胡")
        self.core.set_section(self.part(piece, "大鼓"), "低音")
        self.assertEqual(self.sheet(piece), "打擊 定音鼓｜拉弦 二胡｜低音 大鼓")

    def test_nothing_that_has_a_section_goes_among_the_unset(self):
        piece = self.piece("望春風", "高胡", "二胡", "口白")
        self.assertEqual(self.core.move_voice(self.part(piece, "高胡"), self.part(piece, "口白"), ""), 0)
        self.assertEqual(self.sheet(piece), "拉弦 高胡 二胡｜? 口白")

    def test_sections_chosen_in_the_old_window_are_kept(self):
        """舊的聲部組對照照用，存著「其他」的也是人選的"""
        piece = self.piece("望春風", "二胡", "口白")
        self.core._change(lambda edits: edits.add(SHEET_SECTIONS, {
            "orchestra_type": "chinese", "instrument": "口白", "section": "其他",
        }))
        self.assertEqual(self.sheet(piece), "拉弦 二胡｜其他 口白")
        self.core.set_section(self.part(piece, "口白"), "打擊")
        self.assertEqual(self.sheet(piece), "打擊 口白｜拉弦 二胡")


class TestPresets(SheetTestCase):
    """還沒有樂器表時用預設的"""

    def test_the_five_of_them(self):
        expected = {
            "chinese": (24, ["吹管", "彈撥", "打擊", "拉弦", "低音"]), "sizhu": (9, ["吹管", "彈撥", "拉弦"]),
            "orchestra": (25, ["木管", "銅管", "打擊", "弦樂"]), "band": (30, ["木管", "銅管", "弦樂", "打擊"]), "strings": (5, ["弦樂"]),
        }
        self.assertEqual(list(PRESETS), list(expected))
        for key, (count, sections) in expected.items():
            with self.subTest(key=key):
                self.setUp()
                piece = self.piece("望春風")
                self.assertEqual(self.core.use_preset(piece, "", PRESETS[key]), count)
                self.assertEqual([voice.name for voice in self.opened(piece).voices], list(PRESETS[key]))
                self.assertEqual([each.split()[0] for each in self.sheet(piece).split("｜")], sections)

    def test_a_western_piece_offers_the_western_sections(self):
        piece = self.piece("望春風")
        self.core.use_preset(piece, "", PRESETS["orchestra"])
        self.assertEqual(self.opened(piece).sections, ("木管", "銅管", "打擊", "鍵盤", "弦樂"))
        self.assertEqual(self.opened(self.piece("春江花月夜", "二胡")).sections, ("吹管", "彈撥", "打擊", "拉弦", "低音"))

    def test_a_sheet_that_is_there_is_left_alone(self):
        piece = self.piece("望春風", "梆笛")
        self.assertEqual(self.core.use_preset(piece, "", PRESETS["strings"]), 0)
        self.assertEqual(self.sheet(piece), "吹管 梆笛")


class TestSuggestions(SheetTestCase):
    """打字時的建議"""

    def test_what_the_library_uses_most_comes_first(self):
        self.piece("望春風", "二胡 II", "口白")
        self.piece("春江花月夜", "口白")
        names = self.core.view.voice_names
        self.assertEqual(names[:2], ("口白", "二胡 II"))
        self.assertIn("箜篌", names)
        self.assertIn("法國號 IV", names)
        self.assertEqual(len(set(names)), len(names))


if __name__ == "__main__":
    unittest.main()
