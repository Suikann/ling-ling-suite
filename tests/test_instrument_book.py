# -*- coding: utf-8 -*-
"""
聲部名稱統一寫全名（core/instrument_book.py）：需求文件 docs/notes/ui-needs.md 第 21 項的每一個寫法與例外
"""
import itertools
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.constants import LOCALE_EN, LOCALE_ZH_TW, OrchestraType
from core.instrument_book import InstrumentBook
from core.instrument_table import KNOWN_INSTRUMENTS

BOOK = InstrumentBook()
ENGLISH = InstrumentBook(language=LOCALE_EN)


def row(name_zh="", **cells):
    """樂器對照的一列"""
    return {"id": name_zh, "name_zh": name_zh, "name_en": "", "aliases": "", "section_chinese": "", "section_western": "",
            "sort_order": "", "stored_name": "", **cells}


class TestFullNames(unittest.TestCase):
    """譜上的寫法換成全名"""

    def assert_full(self, *pairs):
        """每一個寫法各換成什麼；換好的再換一次還是一樣"""
        for typed, full in pairs:
            with self.subTest(typed=typed):
                self.assertEqual(BOOK.full(typed), full)
                self.assertEqual(BOOK.full(full), full)

    def test_every_way_in_the_table(self):
        self.assert_full(
            ("CELLO", "大提琴"), ("Violoncello", "大提琴"), ("BASS", "低音提琴"), ("Contrabass", "低音提琴"),
            ("低音大提琴", "低音提琴"), ("高嗩", "高音嗩吶"), ("中嗩", "中音嗩吶"), ("高笙", "高音笙"), ("中笙", "中音笙"),
            ("低笙", "低音笙"), ("倍革胡", "倍革胡"), ("低革胡", "倍革胡"), ("TIMP", "定音鼓"), ("箏", "古箏"), ("擊樂", "擊樂"),
            ("打擊", "擊樂"),
        )

    def test_every_pinyin_abbreviation(self):
        self.assert_full(
            ("b.di", "梆笛"), ("q.di", "曲笛"), ("x.di", "新笛"), ("s.sheng", "高音笙"), ("a.sheng", "中音笙"), ("b.sheng", "低音笙"),
            ("s.suona", "高音嗩吶"), ("a.suona", "中音嗩吶"), ("y.qin", "揚琴"), ("l.qin", "柳琴"), ("z.ruan", "中阮"), ("d.ruan", "大阮"),
            ("g.hu", "高胡"), ("z.hu", "中胡"), ("erhu", "二胡"), ("pipa", "琵琶"), ("zheng", "古箏"), ("gehu", "革胡"), ("perc", "擊樂"),
            ("B.DI 1", "梆笛 I"), ("ｂ．ｄｉ", "梆笛"), ("b.di2", "梆笛 II"), ("Perc. 1", "擊樂 I"),
        )

    def test_the_number_at_the_end_is_roman(self):
        self.assert_full(
            ("二胡一", "二胡 I"), ("二胡1", "二胡 I"), ("二胡Ⅰ", "二胡 I"), ("二胡 I", "二胡 I"), ("二胡 (2)", "二胡 II"), ("二胡-3", "二胡 III"),
            ("高嗩十", "高音嗩吶 X"), ("CELLO 2", "大提琴 II"), ("二胡 12", "二胡 12"),
        )

    def test_the_families_have_their_own_names(self):
        """譜上只寫「笙」「嗩吶」的，與管子、京胡：各有英文，也認得回來"""
        for name, english in (("笙", "Sheng"), ("嗩吶", "Suona"), ("管子", "Guanzi"), ("京胡", "Jinghu")):
            with self.subTest(name=name):
                self.assertEqual((ENGLISH.writer(())(f"{name} I"), BOOK.full(f"{english} 1")), (f"{english} I", f"{name} I"))

    def test_two_parts_printed_together(self):
        self.assert_full(
            ("新笛 I、II", "新笛 I、II"), ("新笛Ⅰ、Ⅱ", "新笛 I、II"), ("新笛1、2", "新笛 I、II"), ("新笛一、二", "新笛 I、II"),
            ("x.di 1,2", "新笛 I、II"), ("新笛 1&2", "新笛 I、II"), ("新笛 1-2", "新笛 I、II"), ("新笛 I II", "新笛 I、II"),
            ("高嗩（1、2）", "高音嗩吶 I、II"), ("二胡 1、2、3", "二胡 I、II、III"),
        )

    def test_two_parts_joined_by_any_mark(self):
        self.assert_full(
            ("新笛Ⅰ,Ⅱ", "新笛 I、II"), ("新笛 I/II", "新笛 I、II"), ("新笛 I&II", "新笛 I、II"), ("新笛 I+II", "新笛 I、II"),
            ("新笛 I & II", "新笛 I、II"), ("新笛1/2", "新笛 I、II"), ("新笛ⅠⅡ", "新笛 I、II"), ("新笛 ⅠⅡ", "新笛 I、II"),
            ("CELLOⅠ", "大提琴 I"), ("CelloⅡ", "大提琴 II"), ("擊樂 1-4", "擊樂 I、II、III、IV"), ("Perc. 1~3", "擊樂 I、II、III"),
        )

    def test_a_chinese_number_counts_only_after_an_instrument(self):
        self.assert_full(
            ("竹笛一", "竹笛 I"), ("笙一", "笙 I"), ("嗩吶二", "嗩吶 II"), ("小鼓一", "小鼓 I"), ("京胡一", "京胡 I"),
            ("萬一", "萬一"), ("笛聲一", "笛聲一"), ("合唱一", "合唱一"), ("三弦一", "三弦 I"),
        )

    def test_numbers_that_are_not_understood_stay_as_typed(self):
        """編號不能少，也不能變成另一個"""
        self.assert_full(
            ("擊樂 1-1、1-2", "擊樂 1-1、1-2"), ("擊樂 1-12", "擊樂 1-12"), ("擊樂 3~1", "擊樂 3~1"), ("擊樂1-1", "擊樂 1-1"),
            ("擊樂 1-2-3", "擊樂 1-2-3"), ("新笛 ⅡⅠ", "新笛 ⅡⅠ"), ("擊樂 1至4", "擊樂 1至4"), ("高嗩#1", "高嗩#1"), ("高嗩1和2", "高嗩1和2"),
            ("高嗩第1部", "高嗩第1部"), ("排鼓#1", "排鼓#1"), ("排鼓 1至4", "排鼓 1至4"), ("排鼓 1-1、1-2", "排鼓 1-1、1-2"), ("排鼓第1", "排鼓第1"),
        )
        self.assertEqual(ENGLISH.writer([])("擊樂 1-12"), "Percussion 1-12")
        self.assertEqual(ENGLISH.full("Percussion 1-12"), "擊樂 1-12")

    def test_a_part_split_among_desks_is_not_two_parts(self):
        """同一批裡有 1-1、2-1 這種寫法時，1-2 是第一部的第二份，照原樣，寫出來也一樣；只看同一種樂器的，沒有的還是兩部"""
        typed = ["perc 1-1", "擊樂1-2", "擊樂 2-1", "擊樂 2-2", "新笛 1-2", "排鼓 1-1", "排鼓 1-2"]
        stored = ["擊樂 1-1", "擊樂 1-2", "擊樂 2-1", "擊樂 2-2", "新笛 I、II", "排鼓 1-1", "排鼓 1-2"]
        self.assertEqual([BOOK.full(name, typed) for name in typed], stored)
        self.assertEqual([BOOK.full(name, stored) for name in stored], stored)
        self.assertEqual([BOOK.writer(stored)(name) for name in stored], stored)
        self.assertEqual([ENGLISH.writer(stored)(name) for name in stored][:5], [
            "Percussion 1-1", "Percussion 1-2", "Percussion 2-1", "Percussion 2-2", "Xindi I, II",
        ])
        self.assertEqual(ENGLISH.full("Percussion 1-2", stored), "擊樂 1-2")
        self.assertEqual(BOOK.full("擊樂 1-2", ["擊樂 1-2", "擊樂 1-12", "擊樂 3~1", "新笛 1-1"]), "擊樂 I、II")
        self.assert_full(("擊樂 1-2、1-3", "擊樂 1-2、1-3"), ("擊樂 1-2、3-4", "擊樂 I、II、III、IV"), ("擊樂 2-1", "擊樂 2-1"))

    def test_keys_are_told_only_where_they_are_unusual(self):
        """次中音、低音本來就只有加鍵的，中音平常不標；高音以傳統的為常態"""
        self.assert_full(
            ("次中嗩", "次中音嗩吶"), ("加鍵次中音嗩吶", "次中音嗩吶"), ("加鍵次中嗩 1", "次中音嗩吶 I"), ("加鍵低音嗩吶", "低音嗩吶"),
            ("加鍵低嗩", "低音嗩吶"), ("加鍵中音嗩吶", "中音嗩吶"), ("加鍵中嗩 2", "中音嗩吶 II"), ("傳統高音嗩吶", "高音嗩吶"),
            ("加鍵高音嗩吶", "加鍵高音嗩吶"), ("加鍵高嗩 1", "加鍵高音嗩吶 I"), ("傳統中嗩", "傳統中音嗩吶"),
        )

    def test_both_kinds_are_told_where_the_traditional_alto_suona_appears(self):
        """那一首有傳統中音嗩吶時，「傳統」與「加鍵」都標出來"""
        plain, both = ["高音嗩吶", "中音嗩吶 I"], ["中音嗩吶 I", "傳統中音嗩吶", "低音嗩吶"]
        self.assertEqual([BOOK.writer(plain)(name) for name in plain], plain)
        self.assertEqual([BOOK.writer(both)(name) for name in both], ["加鍵中音嗩吶 I", "傳統中音嗩吶", "低音嗩吶"])
        self.assertEqual(
            [ENGLISH.writer(both)(name) for name in both], ["Keyed Alto Suona I", "Traditional Alto Suona", "Bass Suona"],
        )

    def test_what_is_written_as_the_score_has_it(self):
        self.assert_full(*((name, name) for name in (
            "革胡", "加鍵高音嗩吶", "揚琴（線譜）", "揚琴（簡譜）", "竹笛 I 兼口笛", "高笛", "中笛", "低笛", "高笛 I",
        )), ("竹笛Ⅰ 兼口笛", "竹笛 I 兼口笛"), ("揚琴(線譜)", "揚琴（線譜）"), ("y.qin（簡譜）2", "揚琴（簡譜）II"))

    def test_what_is_not_known_stays(self):
        self.assert_full(*((name, name) for name in (
            "口白", "口白（國語）", "01", "Ocarina 2", "Clarinet in A 1", "Flute 2/Piccolo", "萬一", "大鑼、小鑼", "Drum Set", "Foo（1）",
        )), ("排鼓2", "排鼓 II"), (" 口白 ", "口白"), ("", ""))

    def test_the_instruments_of_a_western_orchestra(self):
        self.assert_full(
            ("Horn in F 2", "法國號 II"), ("Clarinet in Bb 1", "單簧管 I"), ("Trumpet in Bb 3", "小號 III"), ("String Bass", "低音提琴"),
            ("Violin I", "小提琴 I"), ("Bass Clarinet", "低音單簧管"), ("Percussion 1", "擊樂 I"),
        )


class TestTwoLanguages(unittest.TestCase):
    """中英文只換顯示，存的是同一個"""

    def test_written_in_english(self):
        for name, english in (
            ("梆笛", "Bangdi"), ("二胡 I", "Erhu I"), ("新笛 I、II", "Xindi I, II"), ("揚琴（線譜）", "Yangqin (線譜)"),
            ("大提琴", "Cello"), ("高笛 I", "高笛 I"), ("口白", "口白"), ("竹笛 I 兼口笛", "竹笛 I 兼口笛"),
        ):
            with self.subTest(name=name):
                self.assertEqual(ENGLISH.writer([name])(name), english)

    def test_back_to_chinese_without_a_character_changed(self):
        """每一種樂器、每一種編號：寫成英文再打回來，存的一字不差"""
        for known, number, note in itertools.product(KNOWN_INSTRUMENTS, ("", " I", " X", " I、II"), ("", "（線譜）")):
            name = f"{known.name}{number}{note}"
            with self.subTest(name=name):
                self.assertEqual(ENGLISH.full(ENGLISH.writer([name])(name)), name)
                self.assertEqual(BOOK.full(name), name)

    def test_one_way_of_writing_belongs_to_one_instrument(self):
        ways = [
            BOOK.key_of(way) for known in KNOWN_INSTRUMENTS
            for way in (known.name, known.english, *known.aliases, *known.unlisted) if way
        ]
        self.assertEqual(sorted(way for way in set(ways) if ways.count(way) > 1), [])


class TestTheTable(unittest.TestCase):
    """樂器對照上改的"""

    def test_a_renamed_instrument_is_renamed_everywhere(self):
        book = InstrumentBook([row("嗩吶（高）", id="1", aliases="高音嗩吶、高嗩")])
        self.assertEqual([book.writer([name])(name) for name in ("高音嗩吶 I", "高嗩", "嗩吶（高） 2")], [
            "嗩吶（高） I", "嗩吶（高）", "嗩吶（高） II",
        ])

    def test_another_way_of_writing_it(self):
        book = InstrumentBook([row("大提琴", aliases="賽洛、CELLO")])
        self.assertEqual([book.full(name) for name in ("賽洛 1", "cello 2", "大提琴")], ["大提琴 I", "大提琴 II", "大提琴"])

    def test_two_with_the_same_english_name_can_still_be_told_apart(self):
        """兩台電腦同時取了一樣的英文；或一台把竹笛改成笛子、另一台把笛子改成大笛"""
        for rows in (
            [row("口白", name_en="Voice"), row("人聲", name_en="Voice")],
            [
                row("笛子", id=BOOK.id_for("竹笛"), stored_name="竹笛"),
                row("大笛", id=BOOK.owner_of("笛子").id, stored_name="笛子", name_en="Big Di"),
            ],
        ):
            with self.subTest(rows=[each["name_zh"] for each in rows]):
                book, names = InstrumentBook(rows, language=LOCALE_EN), [f"{each['stored_name'] or each['name_zh']} I" for each in rows]
                written = [book.writer(names)(name) for name in names]
                self.assertEqual(len(set(written)), 2)
                self.assertEqual([book.full(words) for words in written], names)

    def test_what_is_stored_does_not_follow_the_name(self):
        """改了全名，存進譜庫的還是同一個；復原之後別台剛加的聲部才不會變成另一種"""
        for name, stored in (("二胡", ""), ("排鼓", "排鼓")):
            with self.subTest(name=name):
                renamed = InstrumentBook([row("新的名稱", id=BOOK.instrument_of(name), stored_name=stored)])
                self.assertEqual([renamed.full(words) for words in ("新的名稱 2", f"{name} 2")], [f"{name} II"] * 2)
                self.assertEqual(renamed.writer([])(f"{name} II"), "新的名稱 II")
                self.assertEqual(renamed.entry_of(name).aliases[-1], name)

    def test_other_ways_of_writing_a_part(self):
        self.assertEqual(BOOK.ways_of("高嗩 2"), ("高音嗩吶 II", "Soprano Suona II", "高嗩 II", "s.suona II"))
        self.assertEqual(BOOK.ways_of("口白"), ())

    def test_an_instrument_of_their_own(self):
        book = InstrumentBook([row("口白", name_en="Narrator", section_chinese="打擊")], language=LOCALE_EN)
        self.assertEqual(book.full("narrator 2"), "口白 II")
        self.assertEqual(book.writer([])("口白（國語）"), "Narrator (國語)")
        self.assertEqual(book.section_of("口白（國語）", OrchestraType.CHINESE), "打擊")

    def test_a_name_without_its_own_translation_uses_the_built_in_one(self):
        self.assertEqual(InstrumentBook([row("二胡", section_chinese="低音")], language=LOCALE_EN).writer([])("二胡"), "Erhu")
        self.assertEqual(InstrumentBook([row("", name_en="Ocarina")], language=LOCALE_ZH_TW).writer([])("ocarina 1"), "Ocarina I")


if __name__ == "__main__":
    unittest.main()
