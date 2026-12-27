# -*- coding: utf-8 -*-
"""
一起放進來的資料夾各是哪一首的測試：總譜與分譜分開放、整套的樂章、好幾首、散的檔
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import SHEET_HEADERS, SHEET_INSTRUMENTS
from core.import_folders import FoundFile, folder_batches
from core.instrument_book import InstrumentBook
from core.score_order import is_instrument


def split(*paths: str, above: str = "下載") -> list:
    """每一批：（上一層的曲名，是不是一套，每一首的（曲名，樂章，裡面的檔））；檔寫成「併上來的資料夾/檔名」"""
    found = [FoundFile(f"/u/{path}", tuple(path.split("/")[:-1])) for path in paths]
    return [(batch.title, batch.are_movements, [
        (group.title, group.movement.text, ["/".join((*file.folders, os.path.basename(file.path))) for file in group.files])
        for group in batch.groups
    ]) for batch in folder_batches(found, above)]


class TestFolderBatches(unittest.TestCase):
    """分成一首一首"""

    def test_one_folder(self):
        """一個資料夾是一首；散的檔合成一首，曲名是它們所在的資料夾"""
        self.assertEqual(split("望春風/梆笛.pdf", "望春風/二胡.pdf"), [("下載", False, [("望春風", "望春風", ["梆笛.pdf", "二胡.pdf"])])])
        self.assertEqual(split("梆笛.pdf", "二胡.pdf", above="02 望春風"), [("望春風", False, [("望春風", "", ["梆笛.pdf", "二胡.pdf"])])])

    def test_score_and_parts_apart(self):
        """「總譜」「分譜」、聲部組與樂器的子資料夾併到上一層；寫著曲名的也是同一首"""
        for paths in (
            ("春江花月夜/總譜/春江花月夜.pdf", "春江花月夜/分譜/梆笛.pdf"), ("春江花月夜/Score/a.pdf", "春江花月夜/Parts/吹管/梆笛.pdf"),
            ("春江花月夜總譜/a.pdf", "春江花月夜分譜/梆笛.pdf"), ("春江花月夜/a.pdf", "春江花月夜/二胡/二胡 I.pdf"),
        ):
            batch, = folder_batches([FoundFile(f"/u/{path}", tuple(path.split("/")[:-1])) for path in paths], "下載")
            group, = batch.groups
            self.assertEqual((group.title, len(group.files)), ("春江花月夜", 2), paths)
        self.assertEqual(split("總譜/春江花月夜.pdf", "分譜/梆笛.pdf", above="春江花月夜"), [
            ("春江花月夜", False, [("春江花月夜", "", ["總譜/春江花月夜.pdf", "分譜/梆笛.pdf"])]),
        ])

    def test_folders_and_files_named_the_way_the_club_writes_an_instrument(self):
        """樂器對照多了「小笛」：資料夾叫這個的也併到上一層，「三月」裡面只寫著它的檔不是另一首"""
        paths = ("望春風/望春風-總譜.pdf", "望春風/小笛/a.pdf"), ("三月/望春風-二胡.pdf", "三月/望春風-小笛.pdf", "三月/月夜-小笛.pdf")
        book = InstrumentBook([{**dict.fromkeys(SHEET_HEADERS[SHEET_INSTRUMENTS], ""), "id": InstrumentBook.id_for("梆笛"), "aliases": "小笛"}])
        for knows, counts in ((is_instrument, ([1, 1], [3])), (book.knows, ([2], [2, 1]))):
            for files, count in zip(paths, counts):
                found = [FoundFile(f"/u/{path}", tuple(path.split("/")[:-1])) for path in files]
                groups = [group for batch in folder_batches(found, "下載", knows) for group in batch.groups]
                self.assertEqual([len(group.files) for group in groups], count, files)

    def test_which_are_in_the_score_folder(self):
        """放在「總譜」資料夾的是哪幾份；「總譜＋分譜」說不準"""
        for folder, scores in (("總譜", [0]), ("Full Score", [0]), ("總譜+分譜", []), ("分譜", [])):
            batch, = folder_batches([FoundFile("/u/a.pdf", ("望春風", folder)), FoundFile("/u/b.pdf", ("望春風",))], "")
            self.assertEqual(batch.groups[0].scores, scores, folder)

    def test_a_suite(self):
        """樂章的子資料夾是同一套，照先後；放在上一層的是整首的，除非檔名說是哪個樂章"""
        self.assertEqual(split(
            "四季/冬/梆笛.pdf", "四季/春/分譜/梆笛.pdf", "四季/夏/梆笛.pdf", "四季/秋/梆笛.pdf", "四季/四季-總譜.pdf", "四季/總譜/夏.pdf",
        ), [("四季", True, [
            ("四季", "", ["四季-總譜.pdf"]), ("春", "Ⅰ 春", ["分譜/梆笛.pdf"]), ("夏", "Ⅱ 夏", ["梆笛.pdf", "總譜/夏.pdf"]),
            ("秋", "Ⅲ 秋", ["梆笛.pdf"]), ("冬", "Ⅳ 冬", ["梆笛.pdf"]),
        ])])

    def test_movements_dropped_without_their_folder(self):
        """只拖樂章的資料夾：曲名是它們原本在的資料夾；只有一個時，寫著第幾樂章的才算"""
        self.assertEqual(split("第二樂章/梆笛.pdf", above="四季"), [("四季", True, [("第二樂章", "Ⅱ", ["梆笛.pdf"])])])
        self.assertEqual([batch[:2] for batch in split("春/梆笛.pdf", "夏/梆笛.pdf", above="四季")], [("四季", True)])
        self.assertEqual([batch[:2] for batch in split("春/梆笛.pdf", above="四季")], [("四季", False)])

    def test_several_pieces(self):
        """同一層的各是一首，裡面的一套另成一批；更深的也找得到"""
        self.assertEqual(split(
            "譜庫/01 望春風/梆笛.pdf", "譜庫/02 四季/春/梆笛.pdf", "譜庫/02 四季/夏/梆笛.pdf", "譜庫/舊的/月兒高/二胡.pdf", "散的.pdf",
        ), [
            ("下載", False, [("下載", "", ["散的.pdf"])]),
            ("譜庫", False, [("望春風", "Ⅰ 望春風", ["梆笛.pdf"])]),
            ("四季", True, [("春", "Ⅰ 春", ["梆笛.pdf"]), ("夏", "Ⅱ 夏", ["梆笛.pdf"])]),
            ("舊的", False, [("月兒高", "月兒高", ["二胡.pdf"])]),
        ])

    def test_folders_by_season_or_month_are_not_movements(self):
        """照月份分的演出譜：裡面好幾首的不合成一首，底下還有資料夾的也是"""
        self.assertEqual(split(
            "2024/三月/望春風/梆笛.pdf", "2024/三月/月兒高/琵琶.pdf", "2024/四月/將軍令/嗩吶.pdf",
        ), [
            ("三月", False, [("月兒高", "月兒高", ["琵琶.pdf"]), ("望春風", "望春風", ["梆笛.pdf"])]),
            ("四月", False, [("將軍令", "將軍令", ["嗩吶.pdf"])]),
        ])
        self.assertEqual(split(
            "2024/三月/望春風-梆笛.pdf", "2024/三月/望春風-二胡.pdf", "2024/三月/月兒高-琵琶.pdf", "2024/四月/將軍令-嗩吶.pdf",
        ), [("2024", False, [
            ("望春風", "", ["望春風-梆笛.pdf", "望春風-二胡.pdf"]), ("月兒高", "", ["月兒高-琵琶.pdf"]), ("四月", "Ⅳ 四月", ["將軍令-嗩吶.pdf"]),
        ])])

        self.assertEqual(split("三月/望春風-梆笛.pdf", "三月/月兒高-琵琶.pdf"), [
            ("下載", False, [("望春風", "", ["望春風-梆笛.pdf"]), ("月兒高", "", ["月兒高-琵琶.pdf"])]),
        ], "只放進一個月的也是")

    def test_a_suite_by_season_stays_together(self):
        """真的一套：檔名有的寫整套的曲名、有的寫樂章，或底下照聲部組、檔案種類再分一層，都還是一套"""
        for inside in (
            ("四季 總譜.pdf", "{}-梆笛.pdf"), ("四季{}-總譜.pdf", "{}-梆笛.pdf"), ("{}之晨 總譜.pdf", "{}-梆笛.pdf", "四季-二胡.pdf"),
            ("PDF/梆笛.pdf", "PDF/二胡.pdf"), ("吹管組/梆笛.pdf", "拉弦組/二胡.pdf"), ("吹管樂/梆笛.pdf", "彈撥聲部/琵琶.pdf"), ("樂譜/總譜.pdf", "分譜/梆笛.pdf"),
        ):
            with self.subTest(inside):
                (title, is_suite, groups), = split(*(f"四季/{season}/{name.format(season)}" for season in "春夏秋冬" for name in inside))
                self.assertEqual((title, is_suite, [movement for _title, movement, _files in groups]), ("四季", True, ["Ⅰ 春", "Ⅱ 夏", "Ⅲ 秋", "Ⅳ 冬"]))
                self.assertEqual({len(files) for _title, _movement, files in groups}, {len(inside)})
        self.assertEqual(split("四季/春/四季 總譜.pdf", "四季/春/春-梆笛.pdf"), [
            ("四季", False, [("春", "Ⅰ 春", ["四季 總譜.pdf", "春-梆笛.pdf"])]),
        ], "只放進一個樂章的也不拆開")

    def test_the_form_is_written_only_on_the_folder(self):
        """資料夾寫「四季組曲」，檔名與樂章的資料夾只寫「四季」：還是同一套，體裁也還在"""
        self.assertEqual(split(
            "四季組曲/春/四季 總譜.pdf", "四季組曲/春/春-梆笛.pdf", "四季組曲/夏/夏-梆笛.pdf", "四季組曲/四季-夏-總譜.pdf",
        ), [("四季組曲", True, [("春", "Ⅰ 春", ["四季 總譜.pdf", "春-梆笛.pdf"]), ("夏", "Ⅱ 夏", ["夏-梆笛.pdf", "四季-夏-總譜.pdf"])])])
        (title, _is_suite, groups), = split("四季組曲/四季第二樂章/梆笛.pdf", "四季組曲/四季第一樂章/梆笛.pdf")
        self.assertEqual((title, [movement for _title, movement, _files in groups]), ("四季組曲", ["Ⅰ", "Ⅱ"]))

    def test_a_piece_named_like_the_season_is_still_its_own(self):
        """照季節、月份分的演出譜：曲名剛好用那個字開頭的，不是那個樂章"""
        for folder, names in (("春", ("春江花月夜", "望春風")), ("三月", ("三月街", "望春風")), ("春季", ("春天的故事", "月兒高"))):
            with self.subTest(folder):
                (_title, is_suite, groups), = split(*(f"2024/{folder}/{name}-梆笛.pdf" for name in names), "2024/四月/將軍令-嗩吶.pdf")
                self.assertFalse(is_suite)
                self.assertEqual({title for title, _movement, _files in groups}, {*names, "四月"})

    def test_a_folder_that_only_says_what_kind_of_files_are_inside(self):
        """「PDF」「樂譜」這種名稱不是曲名"""
        self.assertEqual(split("望春風/PDF/梆笛.pdf", "望春風/總譜.pdf"), [("下載", False, [("望春風", "望春風", ["PDF/梆笛.pdf", "總譜.pdf"])])])

    def test_a_folder_is_one_piece_whatever_the_files_are_called(self):
        """不是照月份分的資料夾，檔名寫得不一致也是一首；寫著第幾樂章的也是"""
        self.assertEqual(split("望春風/望春風-梆笛.pdf", "望春風/春風-二胡.pdf"), [
            ("下載", False, [("望春風", "望春風", ["望春風-梆笛.pdf", "春風-二胡.pdf"])]),
        ])
        (_title, is_suite, groups), = split("四季/第一樂章/四季-梆笛.pdf", "四季/第一樂章/春-總譜.pdf", "四季/第二樂章/夏-梆笛.pdf")
        self.assertEqual((is_suite, len(groups)), (True, 2))

    def test_the_title_in_front_of_each_movement(self):
        """「四季-春」這種連著曲名的資料夾，與放在上一層的「四季-春-總譜.pdf」"""
        self.assertEqual(split(
            "四季/四季-春/梆笛.pdf", "四季/四季-夏/梆笛.pdf", "四季/四季-夏-總譜.pdf", "四季/四季-總譜.pdf",
        ), [("四季", True, [
            ("四季", "", ["四季-總譜.pdf"]), ("四季-春", "Ⅰ 春", ["梆笛.pdf"]), ("四季-夏", "Ⅱ 夏", ["梆笛.pdf", "四季-夏-總譜.pdf"]),
        ])])
        self.assertEqual(split(
            "四季/四季第二樂章/梆笛.pdf", "四季/四季第一樂章/梆笛.pdf", "四季/四季第二樂章-總譜.pdf", "四季/四季總譜.pdf",
        ), [("四季", True, [
            ("四季", "", ["四季總譜.pdf"]), ("四季第一樂章", "Ⅰ", ["梆笛.pdf"]), ("四季第二樂章", "Ⅱ", ["梆笛.pdf", "四季第二樂章-總譜.pdf"]),
        ])])

    def test_folders_are_in_order(self):
        """照名稱，數字照大小"""
        (_title, _suite, groups), = split(*(f"譜庫/{name}/梆笛.pdf" for name in ("10 月兒高", "2 望春風", "二泉映月", "1 將軍令")))
        self.assertEqual([title for title, _movement, _files in groups], ["將軍令", "望春風", "月兒高", "二泉映月"])


if __name__ == "__main__":
    unittest.main()
