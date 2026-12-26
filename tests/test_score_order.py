# -*- coding: utf-8 -*-
"""
樂器在總譜上的先後與聲部組的測試；例子取自 docs/notes/ui-needs.md
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.constants import OrchestraType
from core.score_order import orchestra_of, placement, section_of

CHINESE, WESTERN = OrchestraType.CHINESE, OrchestraType.WESTERN


class TestScoreOrder(unittest.TestCase):
    """國樂團的樂器"""

    def test_another_name_for_an_instrument_stands_in_the_same_place(self):
        for other, name in (("低音大提琴", "低音提琴"), ("低革胡", "倍革胡")):
            with self.subTest(other=other):
                self.assertEqual(placement(other, CHINESE), placement(name, CHINESE))

    def test_the_double_bass_follows_the_cello(self):
        voices = ["低音大提琴 II", "革胡", "大提琴", "低音大提琴 I", "中胡"]
        self.assertEqual(
            sorted(voices, key=lambda voice: placement(voice, CHINESE)), ["中胡", "大提琴", "低音大提琴 I", "低音大提琴 II", "革胡"],
        )

    def test_an_instrument_that_is_not_known_has_no_section(self):
        self.assertEqual([section_of(voice, CHINESE) for voice in ("箜篌", "擊樂", "定音鼓", "口白")], ["彈撥", "打擊", "打擊", ""])


class TestWesternNames(unittest.TestCase):
    """西樂的樂器：中文、英文寫法一樣認得"""

    BAND = ["短笛", "長笛 I", "英國管", "低音單簧管", "低音管", "上低音薩克斯風", "小號 II", "上低音號", "低音號", "低音提琴", "定音鼓", "擊樂 I"]

    def test_a_chinese_name_is_the_same_instrument_as_the_english_one(self):
        for chinese, english in (
            ("長笛 II", "Flute 2"), ("低音單簧管", "Bass Clarinet"), ("法國號 IV", "Horn in F 4"), ("低音長號", "Bass Trombone"),
            ("上低音號", "Euphonium"), ("低音號", "Tuba"), ("擊樂", "Percussion"), ("小提琴 I", "Violin I"), ("低音提琴", "String Bass"),
        ):
            with self.subTest(chinese=chinese):
                self.assertEqual(placement(chinese, WESTERN), placement(english, WESTERN))
                self.assertEqual(section_of(chinese, WESTERN), section_of(english, WESTERN))

    def test_the_sections_of_a_band(self):
        self.assertEqual(
            [section_of(voice, WESTERN) for voice in self.BAND],
            ["木管"] * 6 + ["銅管"] * 3 + ["弦樂"] + ["打擊"] * 2,
        )
        self.assertEqual(section_of("鋼琴", WESTERN), "鍵盤")

    def test_which_kind_of_orchestra_it_is(self):
        for voices, orchestra in (
            (self.BAND, WESTERN), (["小提琴 I", "中提琴", "大提琴"], WESTERN), (["長笛", "豎琴"], WESTERN),
            (["梆笛", "小提琴"], CHINESE), (["短笛", "大提琴"], CHINESE), (["長笛", "二胡"], CHINESE), ([], CHINESE),
        ):
            with self.subTest(voices=voices):
                self.assertIs(orchestra_of(voices), orchestra)


if __name__ == "__main__":
    unittest.main()
