# -*- coding: utf-8 -*-
"""
找曲目與曲目清單的排法（core/piece_search.py）
"""
import os
import sys
import unittest
from dataclasses import replace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_view import MovementEntry, PieceEntry, PlaceEntry, SheetPlace
from core.piece_search import PieceOrder, PieceSearch


def piece(title: str, composer: str = "", missing: int = 0, movements: tuple = (), composer_full: str = "") -> PieceEntry:
    """清單的一首；編號就是曲名加作曲家，樂章寫成（編號，名稱）或（編號，名稱，缺幾份）"""
    return PieceEntry(title + composer, title, composer, missing, composer_full or composer, tuple(
        MovementEntry(f"{composer}{number}", number, name, *lacking) for number, name, *lacking in movements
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

    def test_the_form_can_be_typed_after_the_title(self):
        suite = replace(piece("春天", "顧冠仁"), form="組曲")
        for words in ("春天組曲", "《春天》組曲", "組曲 春天", "春天"):
            with self.subTest(words=words):
                self.assertEqual([one.title for one in PieceSearch((suite, piece("春江花月夜"))).found(words)], ["春天"])

    def test_a_movement_is_found_by_its_name(self):
        self.assertEqual(self.found("太平山"), ["四季 Ⅱ 夏之夜——太平山下不夜城／彭修文"])
        self.assertEqual(self.found("水鄉綠野"), ["春天 Ⅳ 水鄉綠野／顧冠仁"])

    def test_a_movement_can_be_typed_together_with_its_piece_in_any_order(self):
        for words in ("四季夏之夜", "夏之夜 四季", "彭修文夏之夜", "四季 Ⅱ 夏之夜", "四季II夏之夜"):
            with self.subTest(words=words):
                self.assertEqual(self.found(words)[0], "四季 Ⅱ 夏之夜——太平山下不夜城／彭修文")
        self.assertEqual(self.found("盧亮輝 春"), ["四季 Ⅰ 春／盧亮輝"])

    def test_the_number_of_a_movement_has_to_be_the_whole_number(self):
        for words in ("四季 Ⅱ", "四季 2", "四季第二樂章", "II 四季"):
            with self.subTest(words=words):
                self.assertEqual(self.found(words), ["四季 Ⅱ 夏之夜——太平山下不夜城／彭修文", "四季 Ⅱ 夏／盧亮輝"])
        for words in ("春天 4", "春天第四樂章", "春天 iv", "春天 Ⅳ", "春天四", "水鄉綠野 4", "4 顧冠仁"):
            with self.subTest(words=words):
                self.assertEqual(self.found(words), ["春天 Ⅳ 水鄉綠野／顧冠仁"])
        self.assertEqual(self.found("春天 Ⅱ"), [], "春天沒有第二樂章")

    def test_a_number_alone_does_not_list_a_movement_of_every_piece(self):
        for words in ("Ⅳ", "4", "第四樂章", "Ⅰ 2"):
            with self.subTest(words=words):
                self.assertEqual(self.found(words), [])
        self.assertEqual(self.found("i"), ["The Planets Ⅳ Jupiter／霍爾斯特"], "名稱裡有的才算")
        self.assertEqual(self.found("v"), ["The Planets／霍爾斯特"], "Gustav 裡有")

    def test_a_movement_named_in_the_number_column_is_found_like_a_name(self):
        search = PieceSearch((piece("流水操", "彭修文", 0, (("尾聲", ""),)),))
        self.assertEqual([one.title for one in search.found("尾聲")], ["流水操 尾聲"])

    def test_two_ways_of_writing_taiwan_are_the_same(self):
        search = PieceSearch((piece("臺灣追想曲", "蘇文慶"), piece("台灣民謠")))
        for words in ("台灣", "臺灣"):
            self.assertEqual([one.title for one in search.found(words)], ["台灣民謠", "臺灣追想曲"], "排序還是照各自的筆畫")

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


class TestFoundPlaces(unittest.TestCase):
    """挑一處：每個樂章、每個版本各一列"""

    def setUp(self):
        seasons = piece("四季", "盧亮輝", movements=(("Ⅰ", "春", 0), ("Ⅱ", "夏", 0)))
        self.seasons = replace(seasons, places=tuple(
            PlaceEntry(SheetPlace(seasons.id, movement.id, edition), movement, name, 1)
            for movement in seasons.movements for edition, name in (("e1", "社團打的"), ("e2", ""))
        ))
        wind = piece("望春風", "鄧雨賢")
        self.wind = replace(wind, places=(PlaceEntry(SheetPlace(wind.id, "", "e3"), None, "", 0),))

    def found(self, words: str = "") -> list:
        """每一列的（曲名連同樂章，哪個版本）"""
        return [(one.title, one.at.place.edition_id) for one in PieceSearch((self.wind, self.seasons)).found_places(words)]

    def test_each_movement_and_edition_is_one_row(self):
        self.assertEqual(self.found(), [("四季 Ⅰ 春", "e1"), ("四季 Ⅰ 春", "e2"), ("四季 Ⅱ 夏", "e1"), ("四季 Ⅱ 夏", "e2"), ("望春風", "e3")])
        self.assertEqual(self.found("四季"), self.found()[:4])

    def test_found_by_its_movement_only_that_movement_is_listed(self):
        self.assertEqual(self.found("夏"), [("四季 Ⅱ 夏", "e1"), ("四季 Ⅱ 夏", "e2")])
        self.assertEqual(self.found("沒有這首"), [])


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

    def test_a_movement_is_missing_only_its_own_scores(self):
        search = PieceSearch((piece("四季", "彭修文", 3, (("Ⅰ", "春之晨", 0), ("Ⅱ", "夏之夜", 1), ("Ⅲ", "秋之夜", 2))),))
        self.assertEqual([(one.title, one.missing) for one in search.found("夜")], [("四季 Ⅱ 夏之夜", 1), ("四季 Ⅲ 秋之夜", 2)])
        self.assertEqual([one.missing for one in search.found("四季")], [3])
        self.assertEqual(search.found("春之晨", only_missing=True), [])
        self.assertEqual([one.title for one in search.found("之", only_missing=True)], ["四季 Ⅱ 夏之夜", "四季 Ⅲ 秋之夜"])


if __name__ == "__main__":
    unittest.main()
