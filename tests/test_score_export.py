# -*- coding: utf-8 -*-
"""
匯出：把一份、一首或整場的譜寫到人選的資料夾，經譜庫核心（core/score_export.py、services/exporter.py、services/score_supply.py）
"""
import errno
import os
import shutil
import sys
import unittest
from dataclasses import replace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import pymupdf

from core.catalog_constants import SHEET_MOVEMENTS, SHEET_PARTS
from core.concert_view import Gone
from core.concerts import Pick
from core.models import Headcount
from core.piece_info import InfoField
from core.score_export import concert_export, piece_export
from services.exporter import Exporter, FolderProblem, NamesChanged, NotWritten
from tests.catalog_core_case import CoreTestCase, add_places
from tests.failing_writes import FullDisk, Meanwhile
from tests.synthetic_pdfs import numbered_pdf

SPRING = ("00-望春風-總譜.pdf", "01-望春風-梆笛.pdf", "02-望春風-曲笛.pdf")


class ExportTestCase(CoreTestCase):
    """譜庫裡有「望春風」，人選的資料夾是空的"""

    def setUp(self):
        super().setUp()
        self.target = os.path.join(self.temporary, "隨身碟")
        os.makedirs(self.target)
        self.open_with()

    def open_with(self, files=None):
        """關掉再以這個檔案服務打開；譜庫還是空的就匯入「望春風」"""
        self.core = self.open(files)
        if not self.core.view.pieces:
            self.import_into(self.core, self.folder("望春風", *SPRING))
        self.piece = self.core.view.piece(self.core.view.pieces[0].id)

    def there(self) -> dict:
        """選的資料夾裡有什麼，連同寫到一半的：從那裡算起的路徑 → 內容"""
        found = {}
        for folder, _inside, names in os.walk(self.target):
            for name in names:
                path = os.path.join(folder, name)
                with open(path, "rb") as f:
                    found[os.path.relpath(path, self.target).replace(os.sep, "/")] = f.read()
        return found

    def put_there(self, name: str, content: bytes = b"theirs") -> str:
        """人的資料夾裡本來就有的檔"""
        path = os.path.join(self.target, *name.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(content)
        return path

    def scores(self) -> list:
        """「望春風」要匯出的每一份"""
        return [score for item in piece_export(self.core.view, self.piece.id).items for score in item.scores]

    def export(self, scores=None, **given):
        """照看到的名稱匯出這幾份；省略時是「望春風」的每一份"""
        scores = self.scores() if scores is None else scores
        exporter = self.core.exporter
        return exporter.write(self.target, scores, exporter.look(self.target, scores), **given)

    def contents(self) -> list:
        """「望春風」每一份的內容：總譜在前"""
        return [self.content(self.core, voice) for voice in (self.piece.score, *self.piece.voices)]


class TestOnePiece(ExportTestCase):
    """一首的每一份"""

    def test_writes_what_was_chosen_under_the_library_names(self):
        items = piece_export(self.core.view, self.piece.id).items
        self.assertEqual([item.title for item in items], list(SPRING))
        before = self.shown(self.core)
        report = self.export([score for item in items[1:] for score in item.scores])
        self.assertEqual(self.there(), dict(zip(SPRING[1:], self.contents()[1:])))
        self.assertEqual((sorted(report.written.values()), report.failed), (sorted(SPRING[1:]), {}))
        self.assertEqual(self.shown(self.core), before)

    def test_follows_the_name_format(self):
        self.core.set_file_format("{曲名} {聲部}")
        self.export()
        self.assertEqual(sorted(self.there()), ["望春風 曲笛.pdf", "望春風 梆笛.pdf", "望春風 總譜.pdf"])

    def test_a_voice_without_a_score_is_listed_and_keeps_its_number(self):
        self.core.drop_score(self.piece.voices[0].part_id)
        items = piece_export(self.core.view, self.piece.id).items
        self.assertEqual([(item.title, len(item.scores), item.missing) for item in items], [
            ("00-望春風-總譜.pdf", 1, ()), ("梆笛", 0, ("梆笛",)), ("02-望春風-曲笛.pdf", 1, ()),
        ])

    def test_an_uncut_file_goes_out_as_it_is(self):
        whole = numbered_pdf(os.path.join(self.outside, "合併.pdf"), "whole", 9)
        draft = self.core.read_batches([whole]).batches[0].drafts[0]
        draft.title = "合併"
        piece_id = self.core.import_piece(draft.chosen())
        self.assertEqual(len(self.core.view.piece(piece_id).combined), 1)
        found = piece_export(self.core.view, piece_id)
        report = self.export([score for item in found.items for score in item.scores])
        with open(whole, "rb") as f:
            self.assertEqual(self.there(), {next(iter(report.written.values())): f.read()})

    def test_a_deleted_edition_is_not_replaced_by_the_one_in_use(self):
        self.core._change(lambda edits: add_places(edits, self.piece.id))
        for each in self.core.view.piece(self.piece.id).all_editions:
            self.assertIsNotNone(piece_export(self.core.view, self.piece.id, each.id))
        gone = next(each.id for each in self.core.view.piece(self.piece.id).all_editions if each.id != self.piece.edition_id)
        self.core.remove_edition(gone)
        self.assertIsNone(piece_export(self.core.view, self.piece.id, gone))

    def test_every_movement_of_the_edition(self):
        def split(edits):
            """第一份分到樂章裡"""
            edition = self.piece.edition_id
            for number, name in enumerate(("水鄉綠野", "春雨"), start=1):
                movement = edits.add(SHEET_MOVEMENTS, {"piece_id": self.piece.id, "movement_number": str(number), "name": name, "sort_order": str(number)})
                edits.add(SHEET_PARTS, {
                    "edition_id": edition, "movement_id": movement, "instrument_name": "梆笛", "sort_order": "1",
                    "md5": self.piece.voices[number - 1].md5,
                })
        self.core._change(split)
        found = piece_export(self.core.view, self.piece.id, self.piece.edition_id)
        self.assertEqual([(place.number, place.name) for place in found.places], [("", ""), ("Ⅰ", "水鄉綠野"), ("Ⅱ", "春雨")])
        names = [(item.title, [place.name for place in found.places if place.id == item.place]) for item in found.items if item.scores]
        self.assertEqual(names, [
            *((name, [""]) for name in SPRING), ("01-水鄉綠野-梆笛.pdf", ["水鄉綠野"]), ("01-春雨-梆笛.pdf", ["春雨"]),
        ])


class TestSameNames(ExportTestCase):
    """資料夾裡已經有同名的"""

    def test_says_the_other_name_first_and_leaves_theirs_alone(self):
        self.put_there(SPRING[1])
        self.put_there("01-望春風-梆笛 (2).pdf", b"also theirs")
        names = self.core.exporter.look(self.target, self.scores())
        self.assertEqual(list(names.values()), [SPRING[0], "01-望春風-梆笛 (3).pdf", SPRING[2]])
        self.export()
        score, first, second = self.contents()
        self.assertEqual(self.there(), {
            SPRING[0]: score, SPRING[1]: b"theirs", "01-望春風-梆笛 (2).pdf": b"also theirs", "01-望春風-梆笛 (3).pdf": first,
            SPRING[2]: second,
        })

    def test_names_that_differ_only_in_case_or_in_how_accents_are_written_are_the_same(self):
        self.core.set_info(self.piece.id, "", "", InfoField.TITLE, "Café Été")
        self.put_there("01-CAFE\u0301 E\u0301TE\u0301-梆笛.PDF")
        self.assertEqual(
            list(self.core.exporter.look(self.target, self.scores()).values()),
            ["00-Café Été-總譜.pdf", "01-Café Été-梆笛 (2).pdf", "02-Café Été-曲笛.pdf"],
        )

    def test_two_of_ours_with_the_same_name(self):
        self.core.set_file_format("{曲名}-{聲部}")
        self.core.rename_voice(self.piece.voices[1].part_id, "梆笛")
        names = ["望春風-總譜.pdf", "望春風-梆笛.pdf", "望春風-梆笛 (2).pdf"]
        self.assertEqual(list(self.core.exporter.look(self.target, self.scores()).values()), names)
        self.export()
        score, first, second = self.contents()
        self.assertEqual(self.there(), dict(zip(names, (score, first, second))))

    def test_nothing_is_written_when_the_folder_changed_since_it_was_looked_at(self):
        scores = self.scores()
        shown = self.core.exporter.look(self.target, scores)
        self.put_there(SPRING[2])
        with self.assertRaises(NamesChanged) as caught:
            self.core.exporter.write(self.target, scores, shown)
        self.assertEqual(self.there(), {SPRING[2]: b"theirs"})
        self.assertEqual(caught.exception.names[scores[2]], "02-望春風-曲笛 (2).pdf")
        self.assertEqual(len(self.core.exporter.write(self.target, scores[:2], shown).written), 2, "要寫的那兩份沒有變")

    def test_one_that_appears_at_the_last_moment_is_not_written_over(self):
        files = Meanwhile(copy_4=lambda _temporary: self.put_there(SPRING[0]))
        self.open_with(files)
        files.copied = 3
        report = self.export()
        self.assertEqual(report.written[self.scores()[0]], "00-望春風-總譜 (2).pdf")
        self.assertEqual({name: content for name, content in self.there().items() if "總譜" in name}, {
            SPRING[0]: b"theirs", "00-望春風-總譜 (2).pdf": self.contents()[0],
        })


class _WindowsDrive(Meanwhile):
    """一個空的磁碟，寫什麼都說找不到路徑"""

    def __init__(self):
        super().__init__(every=FileNotFoundError(errno.ENOENT, "The system cannot find the path specified"))

    def directory_exists(self, _path) -> bool:
        """資料夾在"""
        return True

    def create_directory(self, _path) -> None:
        """不真的建"""

    def list_entries(self, _directory) -> list:
        """裡面是空的"""
        return []


class TestCannotWrite(ExportTestCase):
    """寫不出去的時候說得出寫好了哪幾份"""

    def test_a_full_disk_stops_there(self):
        size = len(self.contents()[0])
        self.open_with(FullDisk(self.target, int(size * 2.5)))
        report = self.export()
        scores = self.scores()
        self.assertEqual((list(report.written), report.failed, report.halted.why), (scores[:2], {}, NotWritten.FULL))
        self.assertEqual(self.there(), dict(zip(SPRING[:2], self.contents()[:2])))
        self.core._files.capacity *= 10
        self.export(scores[2:])
        self.assertEqual(self.there(), dict(zip(SPRING, self.contents())))

    def test_a_folder_that_goes_away_stops_there(self):
        """隨身碟拔掉了：不在原本的地方另外建一個"""
        def unplug(_temporary):
            """第一份抄好、還沒換上去的時候"""
            shutil.rmtree(self.target)
        files = Meanwhile()
        self.open_with(files)
        files.happenings["copy_2"] = unplug
        files.copied = 0
        report = self.export()
        self.assertEqual((len(report.written), report.failed, report.halted.why), (1, {}, NotWritten.GONE))
        self.assertFalse(os.path.exists(self.target))
        with self.assertRaises(FolderProblem) as caught:
            self.core.exporter.look(self.target, self.scores())
        self.assertIs(caught.exception.failure.why, NotWritten.GONE)

    def test_a_folder_deleted_between_two_files_is_not_made_again(self):
        report = self.export(tell=lambda _written: shutil.rmtree(self.target))
        self.assertEqual((len(report.written), report.halted.why), (1, NotWritten.GONE))
        self.assertFalse(os.path.exists(self.target))

    def test_a_drive_that_stops_answering(self):
        self.open_with(files := Meanwhile())
        files.happenings["every"] = OSError(errno.EIO, "Input/output error")
        self.assertIs(self.export().halted.why, NotWritten.GONE)

    def test_one_that_cannot_be_written_does_not_stop_the_others(self):
        for error, why in (
            (PermissionError(errno.EACCES, "Permission denied"), NotWritten.NO_PERMISSION),
            (OSError(errno.EROFS, "Read-only file system"), NotWritten.NO_PERMISSION),
            (OSError(errno.ENAMETOOLONG, "File name too long"), NotWritten.TOO_LONG),
            (OSError(errno.EINVAL, "Invalid argument"), NotWritten.OTHER),
        ):
            with self.subTest(why=why):
                self.open_with(files := Meanwhile())
                files.happenings["copy_2"], files.copied = error, 0
                report = self.export()
                scores = self.scores()
                self.assertEqual((list(report.written), report.halted), ([scores[0], scores[2]], None))
                self.assertEqual({score: failure.why for score, failure in report.failed.items()}, {scores[1]: why})
                self.assertEqual([name for name in self.there() if name.startswith("~")], [])
            shutil.rmtree(self.target)
            os.makedirs(self.target)

    def test_a_path_windows_cannot_take(self):
        """路徑太長時 Windows 說的是找不到"""
        exporter = Exporter(_WindowsDrive(), self.core.supplied, platform="win32")
        scores = self.scores()[:1]
        for folder, why in (("D:\\" + "很長的資料夾名稱" * 31, NotWritten.TOO_LONG), ("D:\\", NotWritten.OTHER)):
            with self.subTest(why=why):
                report = exporter.write(folder, scores, exporter.look(folder, scores))
                self.assertEqual([failure.why for failure in report.failed.values()], [why])

    def test_a_name_too_long_for_any_folder(self):
        """檔名自己就太長時，換到近一點的資料夾也寫不出去：要改的是曲名。路徑太長的照舊"""
        self.core.set_info(self.piece.id, "", "", InfoField.TITLE, "春" * (90 if sys.platform.startswith("linux") else 300))
        scores = self.scores()
        self.assertEqual({failure.why for failure in self.export(scores).failed.values()}, {NotWritten.LONG_NAME})
        self.assertEqual(self.there(), {})
        concert_id = self.core.add_concert("夏季公演", "", "")
        self.core.add_to_program(concert_id, [Pick(self.piece.id)])
        report = self.export(concert_export(self.core.view, concert_id).items[0].scores)
        self.assertEqual({failure.why for failure in report.failed.values()}, {NotWritten.LONG_NAME}, "曲目的資料夾也是")

    def test_a_broken_file_in_the_library_is_not_handed_out(self):
        with open(self.core.score_path(self.piece.voices[0].md5), "wb") as f:
            f.write(b"broken")
        report = self.export()
        scores = self.scores()
        self.assertEqual({score: failure.why for score, failure in report.failed.items()}, {scores[1]: NotWritten.BROKEN})
        self.assertEqual(sorted(self.there()), [SPRING[0], SPRING[2]])

    def test_stopping_keeps_what_is_written(self):
        written = []
        report = self.export(should_stop=lambda: len(written) == 2, tell=written.append)
        self.assertEqual((report.is_stopped, report.halted, [each.name for each in written]), (True, None, list(SPRING[:2])))
        self.assertEqual(sorted(self.there()), sorted(SPRING[:2]))


class TestMeanwhile(ExportTestCase):
    """匯出中背後改了譜庫：寫出來的是人按下去時看到的那一份"""

    def test_replaced_renamed_and_deleted_while_writing(self):
        files = Meanwhile()
        self.open_with(files)
        contents, voices = self.contents(), self.piece.voices

        def change(_temporary):
            """第一份抄好的時候，後面兩份一份換掉、一份連聲部刪掉，曲名也改了"""
            files.happenings.clear()
            self.core.put_score(self.piece.id, "", voices[0].part_id, numbered_pdf(os.path.join(self.outside, "new.pdf"), "new"))
            self.core.remove_voice(voices[1].part_id)
            self.core.set_info(self.piece.id, "", "", InfoField.TITLE, "雨夜花")
        files.happenings["copy_1"], files.copied = change, 0
        self.export()
        self.assertEqual(self.there(), dict(zip(SPRING, contents)))


class TestCutScores(ExportTestCase):
    """切過的寫出來是切好的那幾頁"""

    def test_a_cut_voice_has_its_own_pages(self):
        whole = numbered_pdf(os.path.join(self.outside, "合併.pdf"), "whole", 9)
        draft = self.core.read_batches([whole]).batches[0].drafts[0]
        draft.title = "將進酒"
        piece_id = self.core.import_piece(draft.chosen())
        for name in ("梆笛", "曲笛"):
            self.core.add_voice(piece_id, "", name)
        cut = self.core.cuts.open(self.core.view.piece(piece_id).combined[0].part_id, 9)
        self.core.take_cut(replace(cut, cutting=cut.cutting.toggled(5)))
        found = piece_export(self.core.view, piece_id)
        self.export([score for item in found.items for score in item.scores])
        pages = {}
        for name in self.there():
            with pymupdf.open(os.path.join(self.target, name)) as document:
                pages[name] = [page.get_text().strip() for page in document]
        self.assertEqual(pages, {
            "01-將進酒-梆笛.pdf": [f"whole {number}" for number in range(1, 6)],
            "02-將進酒-曲笛.pdf": [f"whole {number}" for number in range(6, 10)],
        })


class TestWholeConcert(ExportTestCase):
    """整場：一首一個資料夾，樂章再分一層"""

    def setUp(self):
        super().setUp()
        for folder, title, form, movement in (
            ("春天一", "春天", "組曲", ("4", "水鄉綠野")), ("四季甲", "四季", "", None), ("四季乙", "四季", "", None),
        ):
            draft = self.core.read_batches([self.folder(folder, "00-總譜.pdf", "01-梆笛.pdf", "02-高胡.pdf")]).batches[0].drafts[0]
            draft.title = f"{title}{len(self.core.view.pieces)}"
            piece_id = self.core.import_piece(draft.chosen())
            self.core.set_info(piece_id, "", "", InfoField.COMPOSER, {"春天一": "顧冠仁", "四季甲": "彭修文", "四季乙": "盧亮輝"}[folder])
            self.core.set_info(piece_id, "", "", InfoField.TITLE, title)
            if form:
                self.core.set_info(piece_id, "", "", InfoField.FORM, form)
            if movement:
                self.core.set_info(piece_id, "", "", InfoField.NUMBER, movement[0])
                self.core.set_info(piece_id, self.core.view.piece(piece_id).movement.id, "", InfoField.MOVEMENT, movement[1])
        self.pieces = {(entry.title, entry.composer): entry for entry in self.core.view.pieces}

    def concert(self, name, *pieces) -> str:
        """開一場，依序演這幾首（曲名、作曲家）；有樂章的演它的第一個樂章"""
        concert_id = self.core.add_concert(name, "2027-07-17", "中山堂")
        entries = [self.pieces[each] for each in pieces]
        self.core.add_to_program(concert_id, [
            Pick(entry.id, entry.movements[0].id if entry.movements else "") for entry in entries
        ])
        return concert_id

    def write_concert(self, concert_id):
        """整場寫出去，回傳資料夾裡的路徑"""
        self.export([score for item in concert_export(self.core.view, concert_id).items for score in item.scores])
        return sorted(self.there())

    def test_one_folder_a_piece_and_one_more_for_a_movement(self):
        concert_id = self.concert("夏季公演 臺北場", ("望春風", ""), ("春天", "顧冠仁"))
        self.assertEqual([item.title for item in concert_export(self.core.view, concert_id).items], ["望春風", "春天 Ⅳ 水鄉綠野"])
        self.assertEqual(self.write_concert(concert_id), [
            "夏季公演 臺北場/春天組曲/Ⅳ 水鄉綠野/00-水鄉綠野-總譜.pdf", "夏季公演 臺北場/春天組曲/Ⅳ 水鄉綠野/01-水鄉綠野-梆笛.pdf",
            "夏季公演 臺北場/春天組曲/Ⅳ 水鄉綠野/02-水鄉綠野-高胡.pdf",
            *(f"夏季公演 臺北場/望春風/{name}" for name in SPRING),
        ])

    def test_a_whole_suite_has_a_folder_for_each_movement(self):
        concert_id = self.core.add_concert("夏季公演", "", "")
        self.core.add_to_program(concert_id, [Pick(self.pieces["春天", "顧冠仁"].id)])
        self.assertEqual({os.path.dirname(path) for path in self.write_concert(concert_id)}, {"夏季公演/春天組曲/Ⅳ 水鄉綠野"})

    def test_a_movement_played_again_after_the_whole_suite_is_written_once(self):
        suite = self.pieces["春天", "顧冠仁"]
        concert_id = self.core.add_concert("夏季公演", "", "")
        self.core.add_to_program(concert_id, [Pick(suite.id), Pick(suite.id, suite.movements[0].id)])
        self.assertEqual(len(concert_export(self.core.view, concert_id).items), 2)
        self.assertEqual(len(self.write_concert(concert_id)), 3)

    def test_voices_not_used_in_this_concert_stay_home(self):
        concert_id = self.concert("夏季公演", ("望春風", ""))
        other_id = self.concert("秋季公演", ("望春風", ""))
        row = self.core.view.concerts.concert(concert_id).rows[0]
        self.core.set_stage_headcount(row.id, self.piece.voices[0].part_id, Headcount(0))
        self.assertEqual(self.write_concert(concert_id), [f"夏季公演/望春風/{name}" for name in (SPRING[0], SPRING[2])])
        self.assertEqual(len(concert_export(self.core.view, other_id).items[0].scores), 3, "別場照樣用")

    def test_played_twice_goes_out_once_with_every_voice_either_uses(self):
        """安可再演一次：一列、一個資料夾，兩次都不用的才不匯出"""
        concert_id = self.concert("夏季公演", ("望春風", ""), ("四季", "彭修文"), ("望春風", ""))
        first, _other, again = self.core.view.concerts.concert(concert_id).rows
        voices = [voice.part_id for voice in self.piece.voices]
        self.core.set_stage_headcount(first.id, voices[0], Headcount(0))
        for part_id in voices:
            self.core.set_stage_headcount(again.id, part_id, Headcount(0))
        items = concert_export(self.core.view, concert_id).items
        self.assertEqual([(item.title, [score.name for score in item.scores]) for item in items[:1]], [("望春風", [SPRING[0], SPRING[2]])])
        self.assertEqual(len(items), 2)

    def test_two_pieces_of_the_same_name_do_not_mix(self):
        concert_id = self.concert("夏季公演", ("四季", "彭修文"), ("四季", "盧亮輝"))
        self.assertEqual({os.path.dirname(path) for path in self.write_concert(concert_id)}, {
            "夏季公演/四季（彭修文）", "夏季公演/四季（盧亮輝）",
        })

    def test_missing_and_deleted_ones_are_said(self):
        concert_id = self.concert("夏季公演", ("望春風", ""), ("四季", "彭修文"))
        self.core.drop_score(self.piece.voices[1].part_id)
        self.core.remove_piece(self.pieces["四季", "彭修文"].id)
        items = concert_export(self.core.view, concert_id).items
        self.assertEqual([(item.title, len(item.scores), item.missing, item.gone) for item in items], [
            ("望春風", 2, ("曲笛",), None), ("四季（彭修文）", 0, (), Gone.PIECE),
        ])
        self.assertIsNone(concert_export(self.core.view, "gone"))

    def test_a_deleted_movement_or_edition_is_said_and_no_other_goes_out(self):
        """演的樂章、版本刪掉了：列出來、寫不出去，不拿別的樂章或使用中的版本代替；別列照樣"""
        spring = self.pieces["春天", "顧冠仁"]
        self.core._change(lambda edits: add_places(edits, spring.id))
        editions = [each.id for each in self.core.view.piece(spring.id).all_editions]
        green, _first, rain = [each.id for each in self.core.view.piece(spring.id).places]
        concert_id = self.core.add_concert("夏季公演", "", "")
        self.core.add_to_program(concert_id, [
            Pick(spring.id, green), Pick(spring.id, rain, editions[0]), Pick(spring.id, rain, editions[1]),
        ])
        for remove, gone in (
            (lambda: None, [None, None, None]),
            (lambda: self.core.remove_movement(green), [Gone.MOVEMENT, None, None]),
            (lambda: self.core.remove_edition(editions[1]), [Gone.MOVEMENT, None, Gone.EDITION]),
        ):
            remove()
            items = concert_export(self.core.view, concert_id).items
            self.assertEqual([item.gone for item in items], gone)
            self.assertEqual([bool(item.scores) for item in items], [each is None for each in gone])
        self.assertEqual({score.part_id for score in items[1].scores}, {
            voice.part_id for voice in self.core.view.piece(spring.id, rain, editions[0]).voices
        })

    def test_folder_names_every_system_takes(self):
        self.core.set_info(self.piece.id, "", "", InfoField.TITLE, "Aux")
        concert_id = self.concert("夏季公演\n第 1. 場: 臺北/板橋.", ("春天", "顧冠仁"))
        self.core.add_to_program(concert_id, [Pick(self.piece.id)])
        self.assertEqual({path.split("/")[0] for path in self.write_concert(concert_id)}, {"夏季公演 第 1. 場_ 臺北_板橋"})
        self.assertIn("Aux_", os.listdir(os.path.join(self.target, "夏季公演 第 1. 場_ 臺北_板橋")))

    def test_a_concert_without_a_name_goes_by_its_date(self):
        self.assertEqual({path.split("/")[0] for path in self.write_concert(self.concert("", ("望春風", "")))}, {"2027-07-17"})

    def test_a_file_in_the_way_of_a_folder(self):
        self.put_there("夏季公演")
        concert_id = self.concert("夏季公演", ("望春風", ""))
        scores = concert_export(self.core.view, concert_id).items[0].scores
        report = self.export(scores)
        self.assertEqual({failure.why for failure in report.failed.values()}, {NotWritten.OTHER})
        self.assertEqual(self.there(), {"夏季公演": b"theirs"})


if __name__ == "__main__":
    unittest.main()
