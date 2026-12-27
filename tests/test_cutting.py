# -*- coding: utf-8 -*-
"""
切法的規則：點某頁切開，名稱照樂器表往下帶（core/cutting.py）
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_cuts import combined_labels
from core.cutting import SCORE_VOICE, Cutting, packed_cutting, unpacked_cutting

# 「望春風」的樂器表
SHEET = (
    "梆笛", "曲笛", "高音笙", "中音笙", "低音笙", "揚琴（線譜）", "揚琴（簡譜）", "柳琴", "琵琶", "中阮", "大阮", "古箏", "擊樂",
    "高胡", "二胡", "中胡", "大提琴", "低音提琴",
)


def cut_at(pages: int, *starts: int) -> Cutting:
    """一份 pages 頁的合併譜，在這幾頁切開（從 0 起算）"""
    cutting = Cutting.whole(pages)
    for page in starts:
        cutting = cutting.toggled(page)
    return cutting


def voices_of(cutting: Cutting, voices=SHEET) -> list:
    """每一份是哪個聲部"""
    return [segment.voice for segment in cutting.segments(voices)]


class TestCuttingPages(unittest.TestCase):
    """切開、接回、丟掉"""

    def test_a_cut_starts_a_new_score_at_that_page(self):
        cutting = cut_at(5, 2, 3)
        self.assertEqual([segment.pages for segment in cutting.segments(SHEET)], [(0, 1), (2,), (3, 4)])
        self.assertEqual(voices_of(cutting), ["梆笛", "曲笛", "高音笙"])

    def test_the_same_page_again_joins_it_back(self):
        self.assertEqual(cut_at(5, 2, 3).toggled(2), cut_at(5, 3))

    def test_the_first_page_is_always_a_start(self):
        self.assertEqual(cut_at(5, 0), Cutting.whole(5))

    def test_a_page_thrown_away_is_in_no_score_until_taken_back(self):
        cutting = cut_at(4, 2).with_dropped(1)
        self.assertEqual([segment.pages for segment in cutting.segments(SHEET)], [(0,), (2, 3)])
        self.assertEqual(cutting.with_dropped(1), cut_at(4, 2))

    def test_a_cover_thrown_away_takes_no_name(self):
        cutting = cut_at(4, 1, 2).with_dropped(0)
        self.assertEqual(voices_of(cutting), ["", "梆笛", "曲笛"])
        self.assertIsNone(cutting.nameless(SHEET))


class TestNames(unittest.TestCase):
    """名稱往下帶"""

    def test_a_real_order_needs_one_rename_for_each_turn(self):
        # 一份真的合併譜：笙之後接高胡、二胡、中胡，再來才是箏，然後回到揚琴，最後是擊樂。轉折在低音笙到高胡、中胡到古箏、
        # 古箏到揚琴、大阮到大提琴四處；最後的擊樂只剩它，不必改
        order = (*SHEET[:5], "高胡", "二胡", "中胡", "古箏", *SHEET[5:11], "大提琴", "低音提琴", "擊樂")
        cutting, renamed = Cutting.whole(2 * len(order)), 0
        for place, voice in enumerate(order):
            cutting = cutting.toggled(2 * place) if place else cutting
            if voices_of(cutting)[place] != voice:
                cutting, renamed = cutting.with_voice(2 * place, voice), renamed + 1
        self.assertEqual(voices_of(cutting), list(order))
        self.assertLessEqual(renamed, 4)

    def test_after_a_chosen_one_the_names_go_on_from_there(self):
        self.assertEqual(voices_of(cut_at(6, 1, 2, 3, 4).with_voice(2, "高胡")), ["梆笛", "曲笛", "高胡", "二胡", "中胡"])

    def test_at_the_end_of_the_sheet_the_ones_left_over_come_next(self):
        self.assertEqual(voices_of(cut_at(3, 1, 2).with_voice(0, "低音提琴")), ["低音提琴", "梆笛", "曲笛"])

    def test_a_chosen_name_is_never_changed_by_what_happens_around_it(self):
        cutting = cut_at(9, 3, 6).with_voice(3, "琵琶")
        changed = cutting.toggled(1).toggled(7).with_dropped(4).with_absent("曲笛").with_voice(6, "梆笛")
        self.assertEqual(next(each.voice for each in changed.segments(SHEET) if each.start == 3), "琵琶")
        self.assertEqual(voices_of(changed).count("琵琶"), 1)

    def test_a_voice_marked_as_not_in_here_is_passed_over(self):
        cutting = cut_at(4, 1, 2, 3).with_absent("曲笛").with_absent("中音笙")
        self.assertEqual(voices_of(cutting), ["梆笛", "高音笙", "低音笙", "揚琴（線譜）"])
        self.assertEqual(voices_of(cutting.with_absent("曲笛")), ["梆笛", "曲笛", "高音笙", "低音笙"])

    def test_choosing_a_voice_marked_as_not_in_here_takes_the_mark_off(self):
        cutting = cut_at(2, 1).with_absent("曲笛").with_voice(1, "曲笛")
        self.assertEqual((voices_of(cutting), cutting.absent), (["梆笛", "曲笛"], frozenset()))

    def test_marking_a_chosen_voice_as_not_in_here_lets_it_go(self):
        self.assertEqual(voices_of(cut_at(3, 1, 2).with_voice(1, "琵琶").with_absent("琵琶")), ["梆笛", "曲笛", "高音笙"])

    def test_a_voice_given_to_another_score_leaves_the_first(self):
        cutting = cut_at(3, 1, 2).with_voice(0, "琵琶").with_voice(2, "琵琶")
        self.assertEqual(voices_of(cutting), ["梆笛", "曲笛", "琵琶"])

    def test_not_wanted_is_a_choice_and_the_names_go_on(self):
        cutting = cut_at(3, 1, 2).with_voice(1, "")
        self.assertEqual(voices_of(cutting), ["梆笛", "", "曲笛"])
        self.assertIsNone(cutting.nameless(SHEET))
        self.assertEqual(cutting.kept(SHEET), {"梆笛": (0,), "曲笛": (2,)})

    def test_with_no_voice_left_it_asks_for_one(self):
        cutting = cut_at(3, 1, 2)
        self.assertEqual(voices_of(cutting, ("梆笛", "曲笛")), ["梆笛", "曲笛", ""])
        self.assertEqual(cutting.nameless(("梆笛", "曲笛")).start, 2)

    def test_the_score_is_only_there_when_chosen(self):
        cutting = cut_at(3, 1, 2).with_voice(0, SCORE_VOICE)
        self.assertEqual(voices_of(cutting), [SCORE_VOICE, "梆笛", "曲笛"])

    def test_a_chosen_voice_no_longer_on_the_sheet_is_asked_for_again(self):
        """不另外帶一個名稱上去：人不會發現那幾頁換了人"""
        cutting = cut_at(3, 1, 2).with_voice(1, "嗩吶")
        self.assertEqual(voices_of(cutting), ["梆笛", "", "曲笛"])
        self.assertEqual(cutting.nameless(SHEET).start, 1)

    def test_every_name_can_be_pinned_down_for_another_sheet(self):
        cutting = cut_at(3, 1, 2).with_voice(1, "高胡")
        pinned = cutting.pinned(SHEET)
        self.assertEqual(voices_of(pinned, tuple(reversed(SHEET))), ["梆笛", "高胡", "二胡"])


class TestTellingApart(unittest.TestCase):
    """好幾份合併譜各寫什麼"""

    def test_the_file_name_without_the_title_or_a_number(self):
        for names, expected in (
            (("望春風-分譜.pdf",), [""]), (("望春風-管樂分譜.pdf", "望春風 弦樂分譜.PDF"), ["管樂分譜", "弦樂分譜"]),
            (("上.pdf", "下.pdf"), ["上", "下"]), (("望春風-管樂.pdf", "缺第 3 頁，等管理員補印"), ["1", "2"]), (("望春風.pdf", "望春風-弦樂.pdf"), ["1", "2"]), (("", ""), ["1", "2"]),
        ):
            with self.subTest(names=names):
                self.assertEqual(combined_labels("望春風", names), expected)


class TestPacked(unittest.TestCase):
    """存成檔案的樣子"""

    def test_it_comes_back_the_same(self):
        cutting = cut_at(9, 2, 5).with_voice(2, "高胡").with_voice(5, "").with_dropped(3).with_absent("曲笛")
        self.assertEqual(unpacked_cutting(packed_cutting(cutting)), cutting)

    def test_who_marked_a_voice_as_not_here_is_kept_and_may_be_unknown(self):
        cutting = Cutting.whole(9, ["梆笛", "曲笛"]).with_absent("高胡").with_absent("曲笛").with_absent("曲笛")
        self.assertEqual((cutting.absent, cutting.scored), ({"梆笛", "曲笛", "高胡"}, {"梆笛"}))
        self.assertEqual(unpacked_cutting(packed_cutting(cutting)), cutting)
        older = {key: value for key, value in packed_cutting(cutting).items() if key != "scored"}
        self.assertEqual((unpacked_cutting(older).absent, unpacked_cutting(older).scored), (cutting.absent, set()))

    def test_what_cannot_be_read_is_refused(self):
        good = packed_cutting(cut_at(3, 1))
        for broken in (None, {}, {**good, "starts": [0, 7]}, {**good, "starts": [1]}, {**good, "chosen": {"x": "a"}},
                       {**good, "chosen": {"2": "a"}}, {**good, "pages": "3"}, {**good, "dropped": [-1]}, {**good, "absent": [1]},
                       {**good, "scored": [1]}):
            with self.subTest(broken=broken), self.assertRaises(ValueError):
                unpacked_cutting(broken)


if __name__ == "__main__":
    unittest.main()
