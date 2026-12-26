# -*- coding: utf-8 -*-
"""
找曲目與曲目清單的排法（core/piece_search.py）
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_view import MovementEntry, PieceEntry
from core.piece_search import PieceOrder, PieceSearch


def piece(title: str, composer: str = "", missing: int = 0, movements: tuple = (), composer_full: str = "") -> PieceEntry:
    """清單的一首；編號就是曲名加作曲家"""
    return PieceEntry(title + composer, title, composer, missing, composer_full or composer, tuple(
        MovementEntry(f"{composer}{number}", number, name) for number, name in movements
    ))


PIECES = (
    piece("望春風", "鄧雨賢"),
    piece("幻想曲《秦・兵馬俑》", "彭修文", 2),
    piece("四季", "彭修文", 1, (
        ("Ⅰ", "春之晨"), ("Ⅱ", "夏之夜——太平山下不夜城"), ("Ⅲ", "秋之歌"), ("Ⅳ", "冬之雪"),
    )),
    piece("春天", "顧冠仁", 0, (("Ⅰ", "杜鵑花開"), ("Ⅲ", "江南雨後"), ("Ⅳ", "水鄉綠野"))),
    piece("四季", "盧亮輝", 0, (("Ⅰ", "春"), ("Ⅱ", "夏"), ("Ⅲ", "秋"), ("Ⅳ", "冬"))),
    piece("月兒高"),
    piece("十二月", "彭修文", 0, (("Ⅵ", "六月——白沙之夜"), ("Ⅺ", "冬月——風雪夜歸人"))),
    piece("The Planets", "霍爾斯特", 3, (("Ⅰ", "Mars"), ("Ⅳ", "Jupiter")), "Gustav Holst 霍爾斯特"),
)


class TestFound(unittest.TestCase):
    """打字找"""

    def found(self, words: str, **choices) -> list:
        """找到的每一列寫成什麼"""
        return [f"{one.title}／{one.piece.composer}" for one in PieceSearch(PIECES).found(words, **choices)]

    def test_punctuation_spaces_and_order_do_not_matter(self):
        for words in ("秦兵馬俑幻想曲", "幻想曲秦兵馬俑", "秦兵馬俑", "《秦・兵馬俑》", "秦 兵馬俑", "幻想曲 彭修文", "彭修文 幻想曲"):
            with self.subTest(words=words):
                self.assertEqual(self.found(words), ["幻想曲《秦・兵馬俑》／彭修文"])

    def test_pieces_of_the_same_name_are_all_listed(self):
        self.assertEqual(self.found("四季"), ["四季／彭修文", "四季／盧亮輝"])
        self.assertEqual(self.found("四季盧"), ["四季／盧亮輝"])

    def test_a_movement_is_found_by_its_name(self):
        self.assertEqual(self.found("太平山"), ["四季 Ⅱ 夏之夜——太平山下不夜城／彭修文"])
        self.assertEqual(self.found("水鄉綠野"), ["春天 Ⅳ 水鄉綠野／顧冠仁"])

    def test_a_movement_can_be_typed_together_with_its_piece_in_any_order(self):
        for words in ("四季夏之夜", "夏之夜 四季", "彭修文夏之夜", "四季 Ⅱ 夏之夜", "四季II夏之夜"):
            with self.subTest(words=words):
                self.assertEqual(self.found(words)[0], "四季 Ⅱ 夏之夜——太平山下不夜城／彭修文")
        self.assertEqual(self.found("盧亮輝 春"), ["四季 Ⅰ 春／盧亮輝"])
        self.assertEqual(self.found("春天 iv"), ["春天 Ⅳ 水鄉綠野／顧冠仁"])

    def test_every_movement_that_fits_is_listed(self):
        self.assertEqual(self.found("十二月夜"), ["十二月 Ⅵ 六月——白沙之夜／彭修文", "十二月 Ⅺ 冬月——風雪夜歸人／彭修文"])

    def test_a_piece_found_by_its_title_is_one_row(self):
        """曲名就對得上的，不必寫樂章，即使樂章也有那個字"""
        self.assertEqual(self.found("十二月"), ["十二月／彭修文"])

    def test_the_most_alike_come_first(self):
        """曲名開頭就是的、曲名裡有的、樂章才有的"""
        self.assertEqual(self.found("春"), [
            "春天／顧冠仁", "望春風／鄧雨賢", "四季 Ⅰ 春之晨／彭修文", "四季 Ⅰ 春／盧亮輝",
        ])

    def test_words_found_in_one_piece_come_before_scattered_ones(self):
        search = PieceSearch((piece("月兒高", "夜郎"), piece("春江花月夜", "古曲"), piece("花・月・夜")))
        self.assertEqual([one.title for one in search.found("月夜")], ["花・月・夜", "春江花月夜", "月兒高"])

    def test_foreign_words_are_whole(self):
        """英文不拆成一個一個字母"""
        for words in ("planets", "The planets", "holst", "mars planets", "ＰＬＡＮＥＴＳ"):
            with self.subTest(words=words):
                self.assertEqual([one.split("／")[0].split(" Ⅰ")[0] for one in self.found(words)], ["The Planets"])
        self.assertEqual(self.found("stenalp"), [])

    def test_what_is_not_there_is_not_found(self):
        self.assertEqual(self.found("將軍令"), [])

    def test_typing_nothing_but_punctuation_lists_everything(self):
        self.assertEqual(len(self.found("《")), len(PIECES))


class TestOrder(unittest.TestCase):
    """沒打字時怎麼排"""

    def listed(self, order: PieceOrder, **choices) -> list:
        """每一列的（曲名，作曲家）"""
        return [(one.title, one.piece.composer) for one in PieceSearch(PIECES).found(order=order, **choices)]

    def test_by_the_strokes_of_the_title(self):
        """十 2、幻 4、月 4、四 5、春 9、望 11；同名的照作曲家：彭 12、盧 16；英文在前"""
        self.assertEqual(self.listed(PieceOrder.TITLE), [
            ("The Planets", "霍爾斯特"), ("十二月", "彭修文"), ("幻想曲《秦・兵馬俑》", "彭修文"), ("月兒高", ""), ("四季", "彭修文"),
            ("四季", "盧亮輝"), ("春天", "顧冠仁"), ("望春風", "鄧雨賢"),
        ])

    def test_by_composer_with_the_unknown_ones_last(self):
        """彭 12、鄧 15（阝 3 畫）、盧 16、霍 16、顧 21"""
        self.assertEqual([composer for _title, composer in self.listed(PieceOrder.COMPOSER)], [
            "彭修文", "彭修文", "彭修文", "鄧雨賢", "盧亮輝", "霍爾斯特", "顧冠仁", "",
        ])
        self.assertEqual([title for title, _composer in self.listed(PieceOrder.COMPOSER)][:3], ["十二月", "幻想曲《秦・兵馬俑》", "四季"])

    def test_by_the_latest_added(self):
        self.assertEqual([title for title, _composer in self.listed(PieceOrder.ADDED)], [
            "The Planets", "十二月", "月兒高", "四季", "春天", "四季", "幻想曲《秦・兵馬俑》", "望春風",
        ])

    def test_only_the_ones_with_scores_missing(self):
        self.assertEqual([title for title, _composer in self.listed(PieceOrder.TITLE, only_missing=True)], [
            "The Planets", "幻想曲《秦・兵馬俑》", "四季",
        ])
        self.assertEqual([one.piece.composer for one in PieceSearch(PIECES).found("四季", only_missing=True)], ["彭修文"])


if __name__ == "__main__":
    unittest.main()
