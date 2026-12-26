# -*- coding: utf-8 -*-
"""
樂器在總譜上的先後與聲部組的測試；例子取自 docs/notes/ui-needs.md
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.constants import OrchestraType
from core.score_order import placement, section_of

CHINESE = OrchestraType.CHINESE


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


if __name__ == "__main__":
    unittest.main()
