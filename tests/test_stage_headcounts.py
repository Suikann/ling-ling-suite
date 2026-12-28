# -*- coding: utf-8 -*-
"""
這場人數（core/stage_headcounts.py）：沿用、改了、不用，與試算表上怎麼寫
"""
import os
import sys
import unittest
from dataclasses import replace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.constants import LOCALE_EN, LOCALE_ZH_TW
from core.instrument_book import InstrumentBook
from core.models import Headcount
from core.stage_headcounts import StageVoice, headcounts_text, needed, read_headcounts, typed_stage_headcount

BOOK = InstrumentBook()


def voice(part_id: str, name: str, written=Headcount(1), chosen=None, movement: str = "") -> StageVoice:
    """一個聲部"""
    return StageVoice(part_id, name, written, chosen, movement)


class TestOneVoice(unittest.TestCase):
    """一個聲部這場幾個人：四種分得出來"""

    def test_not_set_uses_what_the_score_asks_for(self):
        plain = voice("t1", "二胡 I", Headcount(6, 8))
        self.assertEqual((plain.now, plain.is_changed, plain.is_unused), (Headcount(6, 8), False, False))
        unknown = voice("t1", "二胡 I", Headcount())
        self.assertEqual((unknown.now, unknown.is_changed, unknown.is_unused), (Headcount(), False, False))

    def test_zero_is_not_used_this_time(self):
        unused = voice("t1", "梆笛", Headcount(2), Headcount(0))
        self.assertEqual((unused.now, unused.is_changed, unused.is_unused), (Headcount(0), True, True))

    def test_maybe_nobody_is_not_the_same_as_unused(self):
        optional = voice("t1", "梆笛", Headcount(2), Headcount(0, 1))
        self.assertEqual((optional.is_changed, optional.is_unused), (True, False))

    def test_set_to_what_the_score_now_asks_for_is_not_a_change(self):
        self.assertFalse(voice("t1", "梆笛", Headcount(2), Headcount(2)).is_changed)

    def test_people_needed_leaves_out_the_unused(self):
        voices = [voice("a", "梆笛", Headcount(2), Headcount(0)), voice("b", "二胡", Headcount(6), Headcount(8)),
                  voice("c", "琵琶", Headcount(2)), voice("d", "鑼", Headcount())]
        self.assertEqual(needed([voices]).text(), "10")
        self.assertEqual(needed([[*voices, voice("e", "合唱", Headcount(4), None)]]).text(), "14")

    def test_the_same_people_play_every_movement(self):
        """每個聲部取各樂章最多的；同一個樂章裡同名的是不同的人"""
        first = [voice("a", "梆笛", Headcount(2)), voice("b", "二胡", Headcount(6), Headcount(0))]
        second = [voice("c", "梆笛", Headcount(1)), voice("d", "二胡", Headcount(4)), voice("e", "二胡", Headcount(3))]
        self.assertEqual(needed([first, second]).text(), "9")
        whole = [replace(each, movement="Ⅰ") for each in first] + [replace(each, movement="Ⅱ") for each in second]
        self.assertEqual(needed([whole]).text(), "9")


class TestOnTheSheet(unittest.TestCase):
    """試算表上寫的這場人數"""

    def setUp(self):
        self.voices = [
            voice("t1", "梆笛"), voice("t2", "新笛 I、II", Headcount(2)), voice("t3", "二胡 I", Headcount(6)),
            voice("t4", "二胡 II", Headcount(6)), voice("t5", "二胡", Headcount(3)), voice("t6", "笛 1"), voice("t7", "笛", Headcount(2)),
        ]

    def reads(self, text: str):
        """看懂成（分譜，這場人數的寫法）"""
        return {part_id: count.stored_text() for part_id, count in read_headcounts(text, self.voices, BOOK).items()}

    def test_only_what_differs_is_written(self):
        voices = [voice("t1", "梆笛", Headcount(2), Headcount(0)), voice("t3", "二胡 I", Headcount(6), Headcount(8)),
                  voice("t4", "二胡 II", Headcount(6), Headcount(6)), voice("t5", "琵琶", Headcount(2))]
        self.assertEqual(headcounts_text(voices, LOCALE_ZH_TW), "梆笛 不用、二胡 I 8")
        self.assertEqual(headcounts_text(voices, LOCALE_EN), "梆笛 none, 二胡 I 8")
        self.assertEqual(headcounts_text(voices[2:], LOCALE_ZH_TW), "")

    def test_the_written_way_reads_back(self):
        self.assertEqual(self.reads("梆笛 不用、二胡 I 8"), {"t1": "0", "t3": "8"})
        self.assertEqual(self.reads("新笛 I、II 3、二胡 II 6-8、二胡 2↑"), {"t2": "3", "t4": "6-8", "t5": "2↑"})

    def test_other_ways_of_typing_it(self):
        for text in ("梆笛不用，二胡I 8", "梆笛 0,二胡 Ⅰ：8", "梆笛 none; 二胡 i 8 ", "梆笛＝不用\n二胡 I ８"):
            with self.subTest(text=text):
                self.assertEqual(self.reads(text), {"t1": "0", "t3": "8"})

    def test_a_name_ending_in_a_number_is_told_from_the_count(self):
        self.assertEqual(self.reads("笛 1 8"), {"t6": "8"})
        self.assertEqual(self.reads("笛 1"), {"t7": "1"})
        self.assertEqual(self.reads("笛 1、笛 1 2"), {"t7": "1", "t6": "2"})

    def test_the_same_as_the_score_is_not_set(self):
        self.assertEqual(self.reads("二胡 I 6、梆笛 2"), {"t1": "2"})
        self.assertEqual(self.reads(""), {})

    def test_a_voice_is_known_by_any_way_a_score_writes_it(self):
        """寫英文的譜庫打中文、縮寫、別的編號寫法，或反過來，都對得到同一個聲部"""
        english = [
            voice("a", "Bangdi"), voice("b", "Soprano Suona II"), voice("c", "Keyed Alto Suona"), voice("d", "Traditional Alto Suona"),
            voice("e", "Xindi I, II", Headcount(2)), voice("f", "擊樂 1-1"), voice("g", "口白"),
        ]
        chinese = [
            voice("a", "梆笛"), voice("b", "高音嗩吶 II"), voice("c", "加鍵中音嗩吶"), voice("d", "傳統中音嗩吶"),
            voice("e", "新笛 I、II", Headcount(2)), voice("f", "擊樂 1-1"), voice("g", "口白"),
        ]
        for text in (
            "梆笛 不用、高音嗩吶 II 3、中音嗩吶 2、傳統中音嗩吶 4、新笛 I、II 5、擊樂 1-1 2、口白 6",
            "Bangdi none, Soprano Suona II 3, Keyed Alto Suona 2, Traditional Alto Suona 4, Xindi I, II 5, 擊樂 1-1 2, 口白 6",
            "b.di 0; 高嗩2 3; Alto Suona：2; 傳統中音嗩吶 4; 新笛1、2 5; 擊樂1-1 2; 口白 6",
        ):
            for voices in (english, chinese):
                with self.subTest(text=text, voices=voices[0].name):
                    self.assertEqual(
                        {key: count.stored_text() for key, count in read_headcounts(text, voices, BOOK).items()},
                        {"a": "0", "b": "3", "c": "2", "d": "4", "e": "5", "f": "2", "g": "6"},
                    )

    def test_a_movement_may_be_said_with_another_way_of_writing_the_voice(self):
        voices = [voice("a", "Bangdi", movement="Ⅰ"), voice("b", "Bangdi", movement="Ⅱ")]
        self.assertEqual(read_headcounts("Ⅱ 梆笛 不用", voices, BOOK), {"b": Headcount(0)})
        self.assertEqual(read_headcounts("梆笛 3", voices, BOOK), {"a": Headcount(3), "b": Headcount(3)})

    def test_what_is_not_understood_is_refused_whole(self):
        for text in ("梆笛 很多", "嗩吶 2", "梆笛", "二胡 I 8 人左右", "梆笛 8-6", "梆笛 不用、梆笛 3"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.reads(text)

    def test_the_word_for_people_may_be_there(self):
        self.assertEqual(self.reads("梆笛 3人、二胡 I 8 人、二胡 II 6-8人、二胡 2 人以上"), {"t1": "3", "t3": "8", "t4": "6-8", "t5": "2↑"})
        self.assertEqual([typed_stage_headcount(text).stored_text() for text in ("8人", "6-8 人", "２人以上")], ["8", "6-8", "2↑"])

    def test_two_voices_of_the_same_name_are_told_apart(self):
        """只改了其中一個：寫得出是哪一個，之後改那一格也只改它；只寫名稱的是兩個都改"""
        voices = [voice("a", "笛", Headcount(2)), voice("b", "笛", Headcount(2), Headcount(3)), voice("c", "笛 1", Headcount(1))]
        for locale, text in ((LOCALE_ZH_TW, "笛（2） 3"), (LOCALE_EN, "笛 (2) 3")):
            self.assertEqual(headcounts_text(voices, locale), text)
            self.assertEqual({key: count.stored_text() for key, count in read_headcounts(text, voices, BOOK).items()}, {"b": "3"})
        self.assertEqual({key: count.stored_text() for key, count in read_headcounts("笛（1）5、笛(2)不用", voices, BOOK).items()}, {"a": "5", "b": "0"})
        self.assertEqual({key: count.stored_text() for key, count in read_headcounts("笛 4", voices, BOOK).items()}, {"a": "4", "b": "4"})

    def test_a_piece_played_whole_says_which_movement(self):
        voices = [voice("a", "梆笛", Headcount(1), Headcount(0), "Ⅰ"), voice("b", "梆笛", Headcount(1), None, "Ⅱ"),
                  voice("c", "二胡", Headcount(6), Headcount(8), "Ⅰ"), voice("d", "二胡", Headcount(6), Headcount(8), "Ⅱ"),
                  voice("e", "鑼", Headcount(1), Headcount(2), "Ⅱ")]
        text = headcounts_text(voices, LOCALE_ZH_TW)
        self.assertEqual(text, "Ⅰ 梆笛 不用、二胡 8、鑼 2")
        self.assertEqual({key: count.stored_text() for key, count in read_headcounts(text, voices, BOOK).items()},
                         {"a": "0", "c": "8", "d": "8", "e": "2"})


if __name__ == "__main__":
    unittest.main()
