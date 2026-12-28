# -*- coding: utf-8 -*-
"""
從檔名猜曲名、總譜、聲部與編號的測試
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.import_guess import guess

SCORE = "總譜那一份"


class Unsure(str):
    """檔名看不出是哪個聲部，先拿剩下的字當名稱"""


FOLDER = "0312 掃描"


class TestGuess(unittest.TestCase):
    """一首的檔名猜出來的"""

    def assert_guessed(self, title: str, files: dict, folder: str = FOLDER):
        """檢查一組檔名

        Args:
            title: 應該猜出的曲名
            files: 檔名（不含副檔名）→ 應該猜出的聲部，總譜是 SCORE，看不出來的是 Unsure
            folder: 資料夾名稱
        """
        found = guess([f"{name}.pdf" for name in files], folder)
        self.assertEqual(found.title, title)
        self.assertEqual([SCORE if file.is_score else file.voice for file in found.files], list(files.values()))
        unsure = [not file.is_score and not file.certain for file in found.files]
        self.assertEqual(unsure, [isinstance(voice, Unsure) for voice in files.values()])

    def test_the_title_is_what_the_file_names_share(self):
        self.assert_guessed("望春風", {"00-望春風-總譜": SCORE, "01-望春風-梆笛": "梆笛", "03-望春風-高笙": "高笙"})
        self.assert_guessed("春江花月夜", {"春江花月夜 總譜": SCORE, "春江花月夜 二胡I": "二胡I", "春江花月夜 二胡II": "二胡II"})
        self.assert_guessed("春天 IV 水鄉綠野", {"春天 IV 水鄉綠野_揚琴": "揚琴", "春天 IV 水鄉綠野_柳琴": "柳琴"})
        self.assert_guessed("望春風", {"望春風.梆笛": "梆笛", "望春風.總譜": SCORE})
        self.assert_guessed("幻想曲《秦・兵馬俑》", {"幻想曲《秦・兵馬俑》-總譜": SCORE, "幻想曲《秦・兵馬俑》-高胡": "高胡"})
        self.assert_guessed("望春風", {"《望春風》梆笛": "梆笛", "《望春風》總譜": SCORE, "《望春風》二胡": "二胡"})
        self.assert_guessed("Spring", {"Spring - Full Score": SCORE, "Spring - Flute 1": "Flute 1", "Spring - Horn in F 2": "Horn in F 2"})

    def test_part_of_an_instrument_name_is_not_part_of_the_title(self):
        self.assert_guessed("望春風", {"望春風-高胡": "高胡", "望春風-高音笙": "高音笙"})
        self.assert_guessed("望春風", {"望春風高胡": "高胡", "望春風高音笙": "高音笙"})
        self.assert_guessed("望春風", {"望春風-二胡 I": "二胡 I", "望春風-二胡 II": "二胡 II"})
        self.assert_guessed("望春風", {"01望春風二胡1": "二胡1", "02望春風二胡2": "二胡2"})

    def test_a_shared_instrument_is_not_the_title(self):
        self.assert_guessed("望春風", {"二胡 I": "二胡 I", "二胡 II": "二胡 II"}, "望春風")
        self.assert_guessed("望春風", {"高音笙": "高音笙", "高音嗩吶": "高音嗩吶"}, "望春風")

    def test_a_kind_of_instrument_before_a_dash_or_bracket_is_part_of_the_voice(self):
        """「打擊-大鑼」「笛(梆笛)」整個是聲部；曲名照資料夾"""
        for some in (
            {"擊樂 定音鼓": "定音鼓", "擊樂 大鑼": "擊樂 大鑼"}, {"打擊-大鑼": "打擊-大鑼", "打擊-小鑼": "打擊-小鑼"},
            {"打擊組-大鑼": "打擊組-大鑼", "打擊組-定音鼓": "定音鼓"}, {"打擊樂-大鑼": "打擊樂-大鑼", "打擊樂-木魚": "打擊樂-木魚"},
            {"笛(梆笛)": "梆笛", "笛(曲笛)": "曲笛"}, {"笛-梆笛": "梆笛", "笛-新笛 1": "新笛 1"}, {"吹管-梆笛": "梆笛", "吹管-曲笛": "曲笛"},
            {"笙-高音笙": "高音笙", "笙-中音笙": "中音笙"}, {"嗩吶-高音": "嗩吶-高音", "嗩吶-中音": "嗩吶-中音"}, {"梆笛-曲笛": "梆笛-曲笛"},
            {"打擊1-大鑼": "打擊1-大鑼", "打擊2-定音鼓": "打擊2-定音鼓"}, {"打擊定音鼓": "定音鼓", "打擊大鑼": "打擊大鑼"},
            {"擊樂 定音鼓": "定音鼓"}, {"笛(梆笛)": "梆笛"}, {"打擊-大鑼": "打擊-大鑼"},
            {"Percussion-Timpani": "Timpani", "Percussion-Snare Drum": "Percussion-Snare Drum"}, {"Strings-Violin I": "Violin I", "Strings-Viola": "Viola"},
        ):
            for others in ({}, {"總譜": SCORE, "二胡 1": "二胡 1", "二胡 2": "二胡 2"}):
                with self.subTest(files=list(some), others=bool(others)):
                    self.assert_guessed("月夜", {**others, **some}, "月夜")

        found = {"總譜": SCORE, "梆笛": "梆笛", "胡琴-高胡": "胡琴-高胡", "胡琴-二胡": "胡琴-二胡"}
        self.assert_guessed("月夜", found, "月夜")

    def test_the_title_before_such_a_voice(self):
        self.assert_guessed("望春風", {"望春風-打擊-大鑼": "打擊-大鑼", "望春風-打擊-小鑼": "打擊-小鑼"})
        self.assert_guessed("望春風", {"望春風-總譜": SCORE, "望春風-笛(梆笛)": "梆笛", "望春風-笛(曲笛)": "曲笛"})
        self.assert_guessed("望春風", {"望春風-總譜": SCORE, "望春風-高胡": "高胡", "擊樂 定音鼓": "定音鼓", "擊樂 大鑼": "擊樂 大鑼"})

    def test_a_piece_named_like_an_instrument(self):
        """後面是別的樂器、資料夾也這樣寫的，是曲名"""
        self.assert_guessed("琵琶", {"琵琶-總譜": SCORE, "琵琶-梆笛": "梆笛", "琵琶-二胡": "二胡", "琵琶-揚琴": "揚琴"})
        self.assert_guessed("琵琶", {"琵琶-總譜": SCORE, "琵琶-揚琴": "揚琴"})
        self.assert_guessed("琵琶", {"琵琶-揚琴": "揚琴", "琵琶-柳琴": "柳琴"}, "琵琶")
        self.assert_guessed("琵琶", {"總譜": SCORE, "琵琶-梆笛": "梆笛", "琵琶-二胡": "二胡"})
        self.assert_guessed("二胡", {"二胡.總譜": SCORE, "二胡.梆笛": "梆笛"})
        self.assert_guessed("鑼鼓操", {"鑼鼓操-總譜": SCORE, "鑼鼓操-大鑼": "大鑼", "鑼鼓操-小鑼": "小鑼"})
        self.assert_guessed("鼓舞", {"鼓舞-大鑼": "大鑼", "鼓舞-小鑼": "小鑼"})

    def test_the_percussion_score_is_not_the_score(self):
        for names in (("擊樂總譜", "總譜", "梆笛"), ("打擊-總譜", "望春風-總譜", "望春風-梆笛")):
            with self.subTest(names=names):
                found = guess([f"{name}.pdf" for name in names], "望春風")
                self.assertEqual((found.title, [file.is_score for file in found.files]), ("望春風", [False, True, False]))
        self.assertEqual([file.is_score for file in guess(["擊樂總譜.pdf", "梆笛.pdf"], "望春風").files], [True, False])

    def test_without_a_shared_beginning_the_folder_names_the_piece(self):
        for folder, title in (
            ("望春風", "望春風"), ("03 望春風", "望春風"), ("《望春風》", "望春風"), ("望春風（總譜+分譜）", "望春風"), ("0312", "0312"),
            ("1812序曲", "1812序曲"),
        ):
            with self.subTest(folder=folder):
                self.assert_guessed(title, {"梆笛": "梆笛", "總譜": SCORE, "高胡": "高胡"}, folder)

    def test_files_named_only_by_their_voice_do_not_hide_the_title(self):
        self.assert_guessed("望春風", {"總譜": SCORE, "望春風-中胡": "中胡", "望春風-梆笛": "梆笛"})
        self.assert_guessed("望春風", {"總譜": SCORE, "望春風-中胡": "中胡", "二胡": "二胡"})
        self.assert_guessed("望春風", {"CELLO": "CELLO", "梆笛": "梆笛", "總譜": SCORE}, "望春風")
        self.assert_guessed("望春風", {"CELLO 1": "CELLO 1", "CELLO 2": "CELLO 2", "梆笛": "梆笛"}, "望春風")

    def test_a_title_may_look_like_an_instrument_or_a_number(self):
        self.assert_guessed("二胡協奏曲", {"二胡協奏曲-二胡": "二胡", "二胡協奏曲-揚琴": "揚琴"})
        self.assert_guessed("鳳陽花鼓", {"鳳陽花鼓-梆笛": "梆笛", "鳳陽花鼓-揚琴": "揚琴"})
        self.assert_guessed("1812序曲", {"1812序曲-Flute": "Flute", "1812序曲-Oboe": "Oboe"})
        self.assert_guessed("3月", {"3月-梆笛": "梆笛", "3月-曲笛": "曲笛"})
        self.assert_guessed("春", {"春-梆笛": "梆笛", "春-總譜": SCORE})
        self.assert_guessed("Beautiful Day", {"Beautiful Day-Flute": "Flute", "Beautiful Day-Oboe": "Oboe"})
        self.assert_guessed("Full Moon", {"Full Moon-Flute": "Flute", "Full Moon-Score": SCORE})

    def test_abbreviations_keep_their_dots(self):
        self.assert_guessed("望春風", {"b.di": "b.di", "q.di": "q.di"}, "望春風")
        self.assert_guessed("望春風", {"望春風-s.sheng": "s.sheng", "望春風-s.suona": "s.suona"})

    def test_brackets_and_dashes_are_not_part_of_a_name(self):
        for files in (
            {"望春風(總譜)": SCORE, "望春風(梆笛)": "梆笛", "望春風(二胡 I)": "二胡 I"},
            {"[望春風] 總譜": SCORE, "[望春風] 二胡": "二胡"},
            {"「望春風」總譜": SCORE, "「望春風」二胡": "二胡"},
            {"望春風 – 總譜": SCORE, "望春風 – 二胡": "二胡"},
            {"望春風—總譜": SCORE, "望春風—二胡": "二胡"},
        ):
            with self.subTest(files=list(files)):
                self.assert_guessed("望春風", files)

    def test_the_title_may_come_last(self):
        self.assert_guessed("望春風", {"01 梆笛-望春風": "梆笛", "02 高胡-望春風": "高胡", "總譜-望春風": SCORE}, "望春風")
        self.assert_guessed("望春風", {"二胡 I": "二胡 I", "高胡 I": "高胡 I"}, "望春風")

    def test_the_file_with_only_the_title_is_the_score(self):
        self.assert_guessed("望春風", {"望春風": SCORE, "望春風-梆笛": "梆笛", "望春風-高胡": "高胡"})

    def test_only_the_first_score_is_the_score(self):
        self.assert_guessed("望春風", {"望春風-總譜": SCORE, "望春風-總譜 簡譜": "總譜 簡譜", "望春風-高胡": "高胡"})

    def test_a_single_file(self):
        self.assert_guessed("望春風", {"望春風-梆笛": "梆笛"})
        self.assert_guessed("望春風", {"望春風總譜": SCORE})
        self.assert_guessed("望春風", {"梆笛": "梆笛"}, "望春風")
        self.assert_guessed("望春風", {"總譜": SCORE}, "望春風")
        self.assert_guessed("望春風", {"望春風": Unsure("望春風")})
        self.assert_guessed("望春風", {"03-望春風": Unsure("03")})

    def test_what_is_not_recognised_is_kept_as_written(self):
        self.assert_guessed("望春風", {"望春風-竹笛Ⅰ 兼口笛": "竹笛Ⅰ 兼口笛", "望春風-弦樂四": "弦樂四", "望春風-揚琴（線譜）": "揚琴（線譜）"})
        self.assert_guessed("望春風", {"望春風-梆笛分譜": "梆笛", "望春風-1": Unsure("1"), "望春風-2": Unsure("2")})

    def test_what_is_left_of_the_name_stands_in_for_an_unknown_voice(self):
        self.assert_guessed("望春風", {"01": Unsure("01"), "02": Unsure("02"), "梆笛": "梆笛"}, "望春風")
        self.assert_guessed("望春風", {"望春風 (1)": Unsure("(1)"), "望春風 (2)": Unsure("(2)")})
        self.assert_guessed("望春風", {"望春風-總譜": SCORE, "望春風-分譜": Unsure("分譜")})

    def test_the_place_in_the_program_is_not_part_of_the_title(self):
        """同一首的每份都帶著同一個節目編號；後面沒有分隔符號的不是編號"""
        self.assert_guessed("望春風", {"03-望春風-梆笛": "梆笛", "03-望春風-高胡": "高胡", "03-望春風-總譜": SCORE})
        self.assert_guessed("望春風", {"3. 望春風 01 梆笛": "梆笛", "3. 望春風 02 高胡": "高胡"})
        self.assert_guessed("3月", {"3月-梆笛": "梆笛", "3月-曲笛": "曲笛"})
        self.assertEqual([file.number for file in guess(["03-望春風-梆笛.pdf", "03-望春風-高胡.pdf"], FOLDER).files], [None, None])
        self.assertEqual(
            [file.number for file in guess(["3-望春風-1-梆笛.pdf", "3-望春風-2-高胡.pdf"], FOLDER).files], [(1, 0), (2, 0)],
        )

    def test_the_number_at_the_beginning(self):
        for names, numbers in (
            (("00-望春風-總譜", "01-望春風-梆笛", "13-2 望春風 擊樂"), [(0, 0), (1, 0), (13, 2)]),
            (("望春風-01-梆笛", "望春風-2.高胡"), [(1, 0), (2, 0)]),
            (("1梆笛", "10高胡"), [(1, 0), (10, 0)]),
            (("3月-梆笛", "3月-曲笛"), [None, None]),
            (("1st Violin", "2nd Violin"), [None, None]),
            (("梆笛", "二胡 2"), [None, None]),
        ):
            with self.subTest(names=names):
                self.assertEqual([file.number for file in guess([f"{name}.PDF" for name in names], FOLDER).files], numbers)


class TestScoreInItsOwnFolder(unittest.TestCase):
    """總譜單獨放在「總譜」資料夾"""

    def test_named_after_the_piece(self):
        """檔名只寫曲名的那一份是總譜，曲名從它來"""
        found = guess(["春江花月夜.pdf", "梆笛.pdf", "二胡 I.pdf"], "下載", scores=[0])
        self.assertEqual(found.title, "春江花月夜")
        self.assertEqual([(file.is_score, file.voice) for file in found.files], [(True, "總譜"), (False, "梆笛"), (False, "二胡 I")])

    def test_file_names_say_more(self):
        """檔名自己寫著總譜的照檔名"""
        found = guess(["封面.pdf", "望春風-總譜.pdf", "望春風-梆笛.pdf"], "下載", scores=[0, 1])
        self.assertEqual([file.is_score for file in found.files], [False, True, False])


if __name__ == "__main__":
    unittest.main()
