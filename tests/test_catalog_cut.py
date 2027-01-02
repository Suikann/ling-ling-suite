# -*- coding: utf-8 -*-
"""
切譜的測試：從譜庫核心切一份合併譜，看每個聲部拿到的譜、改切法、取消、復原、過期、送到 Google
"""
import hashlib
import json
import os
import shutil
import sys
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import pymupdf

from core.catalog_constants import KEPT_DAYS, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS
from core.catalog_cuts import add_combined
from core.catalog_errors import CatalogErrorKind
from core.catalog_import import PieceImport
from core.catalog_rows import numbered_records
from core.catalog_status import StatusKind
from core.catalog_trouble import TroubleKind
from core.cutting import SCORE_VOICE
from core.import_draft import FileKind
from core.locale import LOCALE_ZH_TW
from core.models import Headcount
from core.piece_info import InfoField
from core.voice_edits import NotThere
from services.catalog_core import CatalogCore
from services.file_service import FileService
from tests.catalog_core_case import CoreTestCase, GoogleCoreTestCase, read_as_one
from tests.failing_writes import Crash, CrashingWrites, FailingWrites
from tests.stocked_catalog import Stocked, StockedMovement, stock
from tests.synthetic_pdfs import file_digest, numbered_pdf, shared_pdf

VOICES = ("梆笛", "高音笙", "柳琴", "高胡", "二胡")


class CutCase(CoreTestCase):
    """一首「望春風」：有總譜、五個聲部、一份 8 頁的合併譜「P 1」到「P 8」"""

    title = "望春風"

    def with_combined(self, core: CatalogCore, pages: int = 8, voices=VOICES):
        """匯入、打好樂器表，回傳打開的那一首"""
        folder = os.path.join(self.outside, self.title)
        os.makedirs(folder, exist_ok=True)
        numbered_pdf(os.path.join(folder, f"{self.title}-總譜.pdf"), "S", pages=2)
        self.combined_path = numbered_pdf(os.path.join(folder, f"{self.title}-分譜.pdf"), "P", pages=pages)
        piece_id = self.import_into(core, folder)
        core.use_preset(piece_id, "", voices)
        return core.view.piece(piece_id)

    def open_at(self, when: datetime) -> CatalogCore:
        """那一刻打開"""
        return CatalogCore(self.catalog, FileService(), LOCALE_ZH_TW, now=lambda: when)

    def cut(self, core: CatalogCore, part_id: str, *starts: int, pages: int = 8, **chosen: str):
        """從一列打開切法，在這幾頁（從 1 起算）切開；chosen 是 p5="高胡" 這種指定"""
        draft = core.cuts.open(part_id, pages)
        names = {voice.name: voice.part_id for voice in core.cuts.voices(draft)}
        cutting = draft.cutting
        for page in starts:
            cutting = cutting.toggled(page - 1)
        for page, name in chosen.items():
            cutting = cutting.with_voice(int(page[1:]) - 1, names.get(name, name))
        return replace(draft, cutting=cutting, voices=tuple(names.values()))

    def pages(self, core: CatalogCore, piece_id: str) -> dict:
        """每個聲部的譜寫著哪幾頁；缺譜的是空字串，總譜是「總譜」"""
        piece, found = core.view.piece(piece_id), {}
        for row in (piece.score, *piece.voices):
            text = ""
            if row.md5:
                with pymupdf.open(core.score_path(row.md5)) as doc:
                    text = " ".join(page.get_text().split()[-1] for page in doc)
            found[row.name or "總譜"] = text
        return found


class TestWhichOneIsCombined(CoreTestCase):
    """匯入時頁數多又只有一兩份的，先當成合併譜"""

    def kinds(self, name: str, **pages: int) -> dict:
        """一個資料夾裡這幾份檔（檔名=頁數）先當成什麼"""
        folder = os.path.join(self.outside, name)
        os.makedirs(folder)
        for file, count in pages.items():
            numbered_pdf(os.path.join(folder, file + ".pdf"), "K", pages=count)
        self.draft = read_as_one(self.open(), [folder])
        return {file.name[:-len(".pdf")]: file.kind for file in self.draft.files}

    def test_one_or_two_long_ones_without_an_instrument_are_combined(self):
        self.assertEqual(self.kinds("a", 望春風總譜=12, 望春風分譜=31), {"望春風總譜": FileKind.SCORE, "望春風分譜": FileKind.COMBINED})
        self.assertEqual(self.kinds("b", 望春風=9), {"望春風": FileKind.COMBINED})
        self.assertEqual(self.kinds("c", 望春風管樂分譜=6, 望春風弦樂分譜=5), {
            "望春風管樂分譜": FileKind.COMBINED, "望春風弦樂分譜": FileKind.COMBINED,
        })
        self.assertEqual(len(self.draft.chosen().combined), 2)

    def test_a_long_part_of_one_instrument_and_short_ones_are_parts(self):
        self.assertEqual(self.kinds("d", 望春風_高胡=12), {"望春風_高胡": FileKind.PART})
        self.assertEqual(self.kinds("e", 望春風=8), {"望春風": FileKind.PART})
        self.assertEqual(set(self.kinds("f", 甲=20, 乙=20, 丙=20).values()), {FileKind.PART})

    def test_an_instrument_followed_by_the_word_part_is_one_part(self):
        """「梆笛分譜」是梆笛的分譜，不是連在一起的"""
        for name, voice in (
            ("望春風-梆笛分譜", "梆笛"), ("望春風-大提琴分譜", "大提琴"), ("望春風-定音鼓分譜", "定音鼓"), ("望春風-司鼓分譜", "司鼓"),
            ("望春風-梆笛 分譜", "梆笛"), ("Dance - Violin I part", "小提琴 I"),
        ):
            with self.subTest(name=name):
                self.assertEqual(self.kinds(name, **{name: 12}), {name: FileKind.PART})
                self.assertEqual([file.voice for file in self.draft.files], [voice])
                self.assertIn(self.draft.title, ("望春風", "Dance"))
        self.assertEqual(self.kinds("連在一起", 望春風梆笛分譜=4), {"望春風梆笛分譜": FileKind.PART})
        self.assertEqual(self.kinds("英文", **{"Dance - Cello part": 3}), {"Dance - Cello part": FileKind.PART})  # 單數的一份
        self.assertEqual(self.kinds("英文的一整套", **{"Dance - Parts": 6}), {"Dance - Parts": FileKind.COMBINED})

    def test_an_instrument_in_brackets_is_one_part_too(self):
        for name in ("望春風(梆笛分譜)", "望春風（梆笛分譜）", "望春風 (梆笛 分譜)", "望春風(梆笛)分譜", "望春風（梆笛）分譜", "01-望春風【梆笛分譜】"):
            with self.subTest(name=name):
                self.assertEqual(self.kinds(name, **{name: 2}), {name: FileKind.PART})
                self.assertEqual((self.draft.title, [file.voice for file in self.draft.files]), ("望春風", ["梆笛"]))
        for name in ("望春風(分譜)", "望春風（弦樂分譜）", "二胡協奏曲(分譜)"):
            with self.subTest(name=name):
                self.assertEqual(self.kinds(name, **{name: 2}), {name: FileKind.COMBINED})

    def test_the_combined_pdf_can_be_added_after_the_score(self):
        self.kinds("g", 望春風總譜=3)
        path = numbered_pdf(os.path.join(self.outside, "望春風分譜.pdf"), "K", pages=20)
        self.draft.add(read_as_one(self.open(), [path]))
        self.assertEqual([file.kind for file in self.draft.files], [FileKind.SCORE, FileKind.COMBINED])


class TestTakingTheCut(CutCase):
    """收下"""

    def test_every_voice_gets_its_pages_and_the_combined_pdf_is_gone(self):
        core = self.open()
        piece = self.with_combined(core)
        original = file_digest(self.combined_path), os.stat(self.combined_path).st_mtime_ns
        combined, = piece.combined
        self.assertEqual(core.view.pieces[0].missing, 5)
        draft = self.cut(core, combined.part_id, 2, 4, 6, p4="高胡")
        self.assertEqual(core.take_cut(draft), 4)
        for again in (core, self.open()):  # 關掉再開也一樣
            self.assertEqual(self.pages(again, piece.id), {
                "總譜": "1 2", "梆笛": "1", "高音笙": "2 3", "柳琴": "", "高胡": "4 5", "二胡": "6 7 8",
            })
            self.assertEqual((again.view.piece(piece.id).combined, again.view.pieces[0].missing), ((), 1))
            self.assertTrue(again.view.piece(piece.id).voices[2].missing)
        self.assertEqual((file_digest(self.combined_path), os.stat(self.combined_path).st_mtime_ns), original)

    def test_pages_thrown_away_are_in_no_score(self):
        core = self.open()
        piece = self.with_combined(core)
        draft = self.cut(core, piece.combined[0].part_id, 2, 4)
        draft = replace(draft, cutting=draft.cutting.with_dropped(0).with_dropped(2))
        self.assertEqual(core.take_cut(draft), 2)
        self.assertEqual({name: pages for name, pages in self.pages(core, piece.id).items() if pages}, {
            "總譜": "1 2", "梆笛": "2", "高音笙": "4 5 6 7 8",
        })

    def test_the_score_can_come_out_of_the_combined_pdf_too(self):
        core = self.open()
        piece = self.with_combined(core)
        core.take_cut(self.cut(core, piece.combined[0].part_id, 4, p1=SCORE_VOICE))
        self.assertEqual(self.pages(core, piece.id)["總譜"], "1 2 3")
        self.assertEqual(self.pages(core, piece.id)["梆笛"], "4 5 6 7 8")

    def test_only_the_score_that_is_shown_is_touched_when_there_are_two(self):
        """以前的版本兩台各放一份總譜時會有兩列，看得到的是前面那一列：切它、不留總譜時，拿掉的是它，不是看不到的那一列。原本看不到的這時看得到了"""
        core = self.open()
        piece = self.with_combined(core)
        rows = core._state.rows
        first, = (row for row in rows[SHEET_PARTS].values() if row["is_score"])
        second = {**first, "id": "0123456789abcdef", "md5": piece.combined[0].md5}
        core._state = replace(core._state, rows={**rows, SHEET_PARTS: {**rows[SHEET_PARTS], second["id"]: second}})
        self.assertEqual(core.view.piece(piece.id).score.part_id, first["id"])
        core.take_cut(self.cut(core, first["id"], pages=2, p1=piece.voices[2].part_id))
        self.assertEqual([row["md5"] for row in core._state.rows[SHEET_PARTS].values() if row["is_score"]], [second["md5"]])
        self.assertEqual(core.view.piece(piece.id).score.md5, second["md5"])
        core.undo()
        self.assertEqual(core.view.piece(piece.id).score.md5, first["md5"])

    def test_a_voice_added_while_cutting_is_on_the_sheet_only_after_taking_it(self):
        core = self.open()
        piece = self.with_combined(core)
        draft = self.cut(core, piece.combined[0].part_id, 3)
        draft = core.cuts.with_new_voice(draft, " 中胡 ", piece.voices[-1].part_id)
        listed = core.cuts.voices(draft)
        self.assertEqual([(voice.number, voice.name) for voice in listed], [*enumerate(VOICES, start=1), (6, "中胡")])
        self.assertEqual(len(core.view.piece(piece.id).voices), 5)
        core.take_cut(replace(draft, cutting=draft.cutting.with_voice(2, listed[-1].part_id)))
        self.assertEqual(self.pages(core, piece.id)["中胡"], "3 4 5 6 7 8")
        core.undo()
        self.assertEqual([voice.name for voice in core.view.piece(piece.id).voices], list(VOICES))

    def test_two_combined_pdfs_are_cut_one_at_a_time(self):
        folder = os.path.join(self.outside, "二首")
        os.makedirs(folder)
        numbered_pdf(os.path.join(folder, "二首-管樂分譜.pdf"), "W", pages=3)
        numbered_pdf(os.path.join(folder, "二首-弦樂分譜.pdf"), "X", pages=2)
        core = self.open()
        piece_id = self.import_into(core, folder)
        core.use_preset(piece_id, "", ("梆笛", "高音笙", "高胡"))
        first, second = core.view.piece(piece_id).combined
        self.assertEqual((first.name, second.name), ("弦樂分譜", "管樂分譜"))
        self.assertEqual(core.cuts.source_name(first.part_id), "二首-弦樂分譜.pdf")
        core.take_cut(self.cut(core, first.part_id, 2, pages=core_pages(core, first.md5)))
        self.assertEqual(self.open().cuts.source_name(core.view.piece(piece_id).voices[0].part_id), "二首-弦樂分譜.pdf")
        self.assertEqual(core.view.piece(piece_id).combined[0].name, "")  # 只剩一份，不必寫是哪一份
        self.assertEqual([each.part_id for each in core.view.piece(piece_id).combined], [second.part_id])
        # 已經有譜的先當成不在這份裡，不會帶到它、換掉它的譜
        draft = core.cuts.open(second.part_id, core_pages(core, second.md5))
        voices = [voice.part_id for voice in core.cuts.voices(draft)]
        self.assertEqual([each.voice for each in draft.cutting.segments(voices)], [core.view.piece(piece_id).voices[2].part_id])

    def test_a_big_shared_pdf_gives_scores_of_a_sensible_size(self):
        core = self.open()
        folder = os.path.join(self.outside, "共用")
        os.makedirs(folder)
        path = shared_pdf(os.path.join(folder, "共用-分譜.pdf"), 10)
        piece_id = self.import_into(core, folder)
        core.use_preset(piece_id, "", VOICES)
        core.take_cut(self.cut(core, core.view.piece(piece_id).combined[0].part_id, 3, 5, 7, 9, pages=10))
        sizes = [os.path.getsize(core.score_path(voice.md5)) for voice in core.view.piece(piece_id).voices]
        self.assertLess(sum(sizes), os.path.getsize(path) * 1.3)


class TestOtherScores(CutCase):
    """已經有譜的聲部：不會默默換掉，要換的也一定換得到"""

    def with_parts(self, core: CatalogCore, *voices: str, **combined: int):
        """一首有這幾個聲部、都有自己的譜（寫著「O 1」），另有幾份合併譜（內容的字母=頁數）；回傳打開的那一首"""
        folder = os.path.join(self.outside, "春江花月夜")
        os.makedirs(folder)
        for number, voice in enumerate(voices, start=1):
            numbered_pdf(os.path.join(folder, f"{number:02}-春江花月夜-{voice}.pdf"), "O")
        chosen = read_as_one(core, [folder]).chosen() if voices else PieceImport("春江花月夜", "", "", ())
        piece_id = core.import_piece(replace(chosen, combined=tuple(
            numbered_pdf(os.path.join(folder, f"{letter}.pdf"), letter, pages=pages) for letter, pages in combined.items()
        )))
        return core.view.piece(piece_id)

    def scores(self, core: CatalogCore, piece_id: str) -> dict:
        """每個聲部的譜寫著什麼：「W1 W2」"""
        found = {}
        for voice in core.view.piece(piece_id).voices:
            found[voice.name] = ""
            if voice.md5:
                with pymupdf.open(core.score_path(voice.md5)) as doc:
                    found[voice.name] = " ".join("".join(page.get_text().split()) for page in doc)
        return found

    def replaced(self, core: CatalogCore, draft) -> set:
        """收下時會換掉哪幾個聲部別處來的譜"""
        return core.cuts.replaced(draft, [voice.part_id for voice in core.cuts.voices(draft)])

    def carried(self, core: CatalogCore, draft) -> list:
        """每一份帶到哪個聲部"""
        names = {voice.part_id: voice.name for voice in core.cuts.voices(draft)}
        return [names.get(each.voice, each.voice) for each in draft.cutting.segments(list(names))]

    def test_undone_and_cut_once_more_everyone_gets_their_pages(self):
        """高胡本來有譜，切的時候換成合併譜裡的；復原之後照上次再切，不能只剩原本那一份"""
        for others in ((), ("梆笛", "高音笙", "二胡")):  # 其他聲部缺譜；整套本來都有譜
            with self.subTest(others=others):
                self.setUp()
                core = self.open()
                piece = self.with_parts(core, "高胡", *others, P=6)
                for voice in {"梆笛", "高音笙", "二胡"} - set(others):
                    core.add_voice(piece.id, "", voice)
                combined, = piece.combined
                core.take_cut(self.cut(core, combined.part_id, 3, 5, pages=6, p1="高音笙", p3="高胡", p5="二胡"))
                first = self.scores(core, piece.id)
                self.assertEqual((first["高音笙"], first["高胡"], first["二胡"]), ("P1 P2", "P3 P4", "P5 P6"))
                core.undo()
                self.assertEqual(self.scores(core, piece.id)["高胡"], "O1")
                core.take_cut(core.cuts.open(combined.part_id, 6))
                self.assertEqual(self.scores(core, piece.id), first)

    def test_cutting_the_first_of_two_again_leaves_what_came_from_the_second(self):
        core = self.open()
        piece = self.with_parts(core, W=6, X=4)
        core.use_preset(piece.id, "", ("梆笛", "高音笙", "高胡", "二胡"))
        first, second = piece.combined
        core.take_cut(self.cut(core, first.part_id, 4, pages=6))
        core.take_cut(self.cut(core, second.part_id, 2, pages=4))
        before = self.scores(core, piece.id)
        self.assertEqual(before, {"梆笛": "W1 W2 W3", "高音笙": "W4 W5 W6", "高胡": "X1", "二胡": "X2 X3 X4"})
        draft = core.cuts.open(core.view.piece(piece.id).voices[0].part_id, 6)
        draft = replace(draft, cutting=draft.cutting.toggled(4))
        self.assertEqual(self.carried(core, draft), ["梆笛", "高音笙", ""])
        self.assertEqual(self.replaced(core, draft), set())
        core.take_cut(draft)
        self.assertEqual(self.scores(core, piece.id), {**before, "高音笙": "W4"})

    def test_when_the_first_fills_the_sheet_the_second_does_not_start_over(self):
        core = self.open()
        piece = self.with_parts(core, W=4, X=4)
        core.use_preset(piece.id, "", ("梆笛", "高音笙"))
        first, second = piece.combined
        core.take_cut(self.cut(core, first.part_id, 3, pages=4))
        draft = self.cut(core, second.part_id, 2, pages=4)
        self.assertEqual(self.carried(core, draft), ["", ""])

    def test_a_combined_pdf_put_in_later_is_a_whole_new_set(self):
        core = self.open_at(datetime(2026, 3, 1, tzinfo=timezone.utc))
        piece = self.with_parts(core, W=4)
        core.use_preset(piece.id, "", ("梆笛", "高音笙"))
        core.take_cut(self.cut(core, piece.combined[0].part_id, 3, pages=4))
        core = self.open_at(datetime(2026, 3, 9, tzinfo=timezone.utc))
        part = core.view.piece(piece.id).voices[0].part_id
        md5 = core._store.keep(numbered_pdf(os.path.join(self.outside, "修正.pdf"), "N", pages=4)).md5
        edition_id = core._state.rows[SHEET_PARTS][part]["edition_id"]
        core._change(lambda edits: add_combined(edits, edition_id, "", md5))
        draft = self.cut(core, core.view.piece(piece.id).combined[0].part_id, 2, pages=4)
        self.assertEqual(self.carried(core, draft), ["梆笛", "高音笙"])
        self.assertEqual(self.replaced(core, draft), {voice.part_id for voice in core.view.piece(piece.id).voices})

    def test_it_says_which_scores_it_would_replace(self):
        core = self.open()
        piece = self.with_parts(core, "高胡", P=6)
        core.add_voice(piece.id, "", "梆笛")
        voices = {voice.name: voice.part_id for voice in core.view.piece(piece.id).voices}
        draft = self.cut(core, piece.combined[0].part_id, 3, pages=6)
        self.assertEqual((self.carried(core, draft), self.replaced(core, draft)), (["梆笛", ""], set()))
        chosen = replace(draft, cutting=draft.cutting.with_voice(2, voices["高胡"]))
        self.assertEqual(self.replaced(core, chosen), {voices["高胡"]})
        core.take_cut(chosen)  # 換過之後就是切出來的，再切不算換掉別的
        again = core.cuts.open(voices["梆笛"], 6)
        self.assertEqual(self.replaced(core, replace(again, cutting=again.cutting.toggled(2).toggled(3))), set())


def core_pages(core: CatalogCore, md5: str) -> int:
    """一份譜有幾頁"""
    with pymupdf.open(core.score_path(md5)) as doc:
        return doc.page_count


class TestOneStep(CutCase):
    """復原與取消"""

    def test_the_whole_cut_is_undone_and_redone_at_once(self):
        core = self.open()
        piece = self.with_combined(core)
        before = self.pages(core, piece.id)
        core.take_cut(self.cut(core, piece.combined[0].part_id, 2, 4, 6))
        after = self.pages(core, piece.id)
        self.assertEqual(core.undo().spot.part_id, piece.combined[0].part_id)
        self.assertEqual((self.pages(core, piece.id), core.view.piece(piece.id).combined), (before, piece.combined))
        core.redo()
        self.assertEqual((self.pages(core, piece.id), core.view.piece(piece.id).combined), (after, ()))

    def test_cancelling_leaves_nothing_behind(self):
        core = self.open()
        piece = self.with_combined(core)
        before = self.everything_stored()
        draft = core.cuts.with_new_voice(self.cut(core, piece.combined[0].part_id, 2, 4), "中胡", "")
        core.cuts.keep(draft)
        self.assertTrue(core.cuts.is_started(piece.combined[0].part_id))
        core.cuts.drop(draft)
        self.assertFalse(core.cuts.is_started(piece.combined[0].part_id))
        self.assertEqual(self.everything_stored(), before)
        self.assertEqual(self.open().cuts.open(piece.combined[0].part_id, 8).cutting, self.cut(core, piece.combined[0].part_id).cutting)

    def everything_stored(self) -> dict:
        """這台電腦上的內容與每一個譜檔；切到一半的切法另外看"""
        found = {}
        for folder, _folders, names in os.walk(self.catalog):
            for name in names:
                with open(os.path.join(folder, name), "rb") as f:
                    found[os.path.join(folder, name)] = f.read()
        found.pop(os.path.join(self.catalog, "cutting.json"), None)
        return found

    def test_a_cut_that_could_not_be_stored_changes_nothing(self):
        files = FailingWrites()
        core = self.open(files)
        piece = self.with_combined(core)
        before, draft = self.everything_stored(), self.cut(core, piece.combined[0].part_id, 2, 4)
        core.cuts.keep(draft)
        files.block(os.path.join(self.catalog, "catalog.json"))
        with self.assertRaises(OSError):
            core.take_cut(draft)
        files.unblock()
        self.assertEqual(self.everything_stored(), before)
        self.assertEqual(core.cuts.open(draft.part_id, 8), draft)
        self.assertEqual(core.take_cut(draft), 3)


    def test_a_voice_deleted_just_before_it_is_taken_stops_it(self):
        """高音笙剛在別處刪掉、畫面還不知道就按了切好：不能少切一份，也不能把它的頁給下一個聲部"""
        core = self.open()
        piece = self.with_combined(core)
        for chosen in ({}, {"p3": "高音笙"}):  # 照順序帶到的；人指定的
            with self.subTest(chosen=chosen):
                draft = self.cut(core, piece.combined[0].part_id, 3, 5, **chosen)
                core.remove_voice(piece.voices[1].part_id)
                before = self.pages(core, piece.id)
                with self.assertRaises(NotThere):
                    core.take_cut(draft)
                self.assertEqual((self.pages(core, piece.id), len(core.view.piece(piece.id).combined)), (before, 1))
                core.undo()

    def test_a_voice_put_in_just_before_it_is_taken_moves_nothing(self):
        core = self.open()
        piece = self.with_combined(core)
        draft = self.cut(core, piece.combined[0].part_id, 3, 5)
        core.add_voice(piece.id, "", "新笛", piece.voices[0].part_id)
        self.assertEqual(core.take_cut(draft), 3)
        self.assertEqual(self.pages(core, piece.id), {
            "總譜": "1 2", "梆笛": "1 2", "新笛": "", "高音笙": "3 4", "柳琴": "5 6 7 8", "高胡": "", "二胡": "",
        })

    def test_a_crash_at_any_moment_leaves_all_of_it_or_none(self):
        core = self.open()
        piece = self.with_combined(core)
        before, draft = self.pages(core, piece.id), self.cut(core, piece.combined[0].part_id, 2, 4)
        core.cuts.keep(draft)
        kept = os.path.join(self.temporary, "留著")
        shutil.copytree(self.catalog, kept)
        after, crashes = {**before, "梆笛": "1", "高音笙": "2 3", "柳琴": "4 5 6 7 8"}, 0
        for step in range(1, 100):
            shutil.rmtree(self.catalog)
            shutil.copytree(kept, self.catalog)
            files = CrashingWrites(step)
            try:
                self.open(files).take_cut(draft)
            except Crash:
                crashes += 1
            again = self.open()
            with self.subTest(step=step):
                if again.view.piece(piece.id).combined:
                    self.assertEqual(self.pages(again, piece.id), before)
                    self.assertEqual(again.cuts.open(draft.part_id, 8), draft)
                else:
                    self.assertEqual(self.pages(again, piece.id), after)
            if not files.crashed:
                break
        self.assertGreater(crashes, 5)


class TestWhereItBelongs(CutCase):
    """整首改成一個樂章、有第二個版本時，切譜的還是同一份"""

    def test_a_piece_that_became_a_movement_can_still_be_cut_again(self):
        core = self.open()
        piece = self.with_combined(core)
        core.take_cut(self.cut(core, piece.combined[0].part_id, 2, 4, 6))
        first, name = core.view.piece(piece.id).voices[0], core.cuts.source_path(piece.voices[0].part_id)
        movement = core.set_info(piece.id, "", piece.edition_id, InfoField.NUMBER, "4")
        self.assertEqual(core.cuts.source_path(first.part_id), name)
        draft = core.cuts.open(first.part_id, 8)
        self.assertEqual((draft.movement_id, len(draft.cutting.kept([voice.part_id for voice in piece.voices]))), (movement, 4))
        core.undo()
        self.assertEqual(core.cuts.source_path(first.part_id), name)

    def test_voices_that_end_up_in_two_movements_can_each_be_cut_again(self):
        """兩台各改成一個樂章，選好之後切出來的分在兩處：每一處都還認得當時的合併譜"""
        core = self.open()
        piece = self.with_combined(core)
        core.take_cut(self.cut(core, piece.combined[0].part_id, 2, 4, 6))
        voices = [voice.part_id for voice in core.view.piece(piece.id).voices if voice.md5]

        def plan(edits):
            """第一個聲部到另一個樂章去"""
            movements = [edits.add(SHEET_MOVEMENTS, {"piece_id": piece.id, "movement_number": number}) for number in "12"]
            for number, row in numbered_records(edits.tables[SHEET_PARTS], SHEET_PARTS):
                if row["edition_id"] == piece.edition_id:
                    edits.set(SHEET_PARTS, number, "movement_id", movements[row["id"] != voices[0]])
        source = core.cuts.source_path(voices[0])
        core._change(plan)
        self.assertEqual({core.cuts.source_path(voice) for voice in voices}, {source})

    def test_a_voice_deleted_before_it_became_a_movement_and_taken_back(self):
        """刪掉的那段時間整首改成了一個樂章：放回原本那一處，還認得當時的合併譜"""
        core = self.open()
        piece = self.with_combined(core)
        core.take_cut(self.cut(core, piece.combined[0].part_id, 2, 4, 6))
        voice = core.view.piece(piece.id).voices[0].part_id
        source = core.cuts.source_path(voice)
        core.remove_voice(voice)
        core.set_info(piece.id, "", piece.edition_id, InfoField.NUMBER, "4")
        core.take_back(core.thrown[0].mark)
        self.assertEqual(core.cuts.source_path(voice), source)

    def test_half_done_when_it_became_a_movement_the_new_voice_goes_there(self):
        core = self.open()
        piece = self.with_combined(core)
        draft = core.cuts.with_new_voice(self.cut(core, piece.combined[0].part_id, 2, 4, 6), "古箏", "")
        core.cuts.keep(draft)
        movement = core.set_info(piece.id, "", piece.edition_id, InfoField.NUMBER, "4")
        core.take_cut(draft)
        self.assertIn("古箏", [voice.name for voice in core.view.piece(piece.id, movement).voices])
        self.assertEqual(len(core.view.piece(piece.id).places), 1)

    def test_a_combined_pdf_of_the_second_edition_adds_voices_there(self):
        core = self.open()
        piece = self.with_combined(core)
        second = core._change(lambda edits: edits.add(SHEET_EDITIONS, {"piece_id": piece.id, "edition_label": "手抄譜"}))
        core._change(lambda edits: add_combined(edits, second, "", piece.combined[0].md5, "手抄.pdf"))
        core.use_preset(piece.id, "", VOICES, second)
        combined = core.view.piece(piece.id, "", second).combined[0]
        draft = core.cuts.with_new_voice(self.cut(core, combined.part_id, 2, 4, 6), "古箏", "")
        core.take_cut(draft)
        names = [[voice.name for voice in core.view.piece(piece.id, "", edition).voices] for edition in (piece.edition_id, second)]
        self.assertEqual(["古箏" in each for each in names], [False, True])


class TestMovedElsewhere(CutCase, GoogleCoreTestCase):
    """別台電腦把切過的那一首改成樂章"""

    title = "將進酒"

    def test_it_can_still_be_cut_again_here(self):
        core, other = self.started("甲"), self.started("乙")
        piece = self.with_combined(core)
        core.take_cut(self.cut(core, piece.combined[0].part_id, 2, 4, 6))
        self.jobs.advance(120)
        other.look()
        self.jobs.advance(60)
        path = core.cuts.source_path(piece.voices[0].part_id)
        self.assertNotEqual(path, core.score_path(core.view.piece(piece.id).voices[0].md5))
        other.set_info(piece.id, "", piece.edition_id, InfoField.NUMBER, "4")
        self.jobs.advance(60)
        core.set_info(piece.id, "", piece.edition_id, InfoField.NOTES, "也有要送的")
        self.jobs.advance(60)
        self.assertEqual(core.view.piece(piece.id).full_title, "將進酒 Ⅳ")
        self.assertEqual(core.cuts.source_path(piece.voices[0].part_id), path)


class TestHalfDone(CutCase):
    """改到一半"""

    def test_it_is_still_there_after_leaving_and_after_closing(self):
        core = self.open()
        piece = self.with_combined(core)
        draft = core.cuts.with_new_voice(self.cut(core, piece.combined[0].part_id, 2, 5, p5="二胡"), "中胡", "")
        core.cuts.keep(draft)
        for again in (core, self.open()):
            self.assertTrue(again.cuts.is_started(draft.part_id))
            self.assertEqual(again.cuts.open(draft.part_id, 8), draft)

    def test_the_names_stay_when_the_sheet_changes_meanwhile(self):
        """人看過的對應不會因為別處加了、刪了、搬了聲部就移一格；刪掉的那一個要重新選"""
        core = self.open()
        piece = self.with_combined(core)
        draft = self.cut(core, piece.combined[0].part_id, 2, 3, 4)
        core.cuts.keep(draft)
        core.add_voice(piece.id, "", "曲笛", piece.voices[0].part_id)
        core.move_voice(piece.voices[2].part_id, "", "彈撥")
        core.remove_voice(piece.voices[1].part_id)
        for again in (core, self.open()):
            for now in (again.cuts.current(draft), again.cuts.open(draft.part_id, 8)):
                voices = {voice.part_id: voice.name for voice in again.cuts.voices(now)}
                self.assertEqual([voices.get(each.voice, "") for each in now.cutting.segments(list(voices))], ["梆笛", "", "柳琴", "高胡"])

    def test_two_pieces_can_be_half_done_at_once(self):
        core = self.open()
        first = self.with_combined(core)
        numbered_pdf(os.path.join(self.folder("月夜"), "月夜-分譜.pdf"), "M", pages=4)
        second = self.imported(core, os.path.join(self.outside, "月夜"))
        drafts = [self.cut(core, first.combined[0].part_id, 2), self.cut(core, second.combined[0].part_id, 3, pages=4)]
        for draft in drafts:
            core.cuts.keep(draft)
        core = self.open()
        self.assertEqual([core.cuts.open(draft.part_id, draft.cutting.page_count) for draft in drafts], drafts)

    def test_it_goes_on_from_the_scores_when_the_pdf_was_cut_meanwhile(self):
        """切到一半，那份合併譜又經重做切好了：切法還在，從切出來的接著改"""
        core = self.open()
        piece = self.with_combined(core)
        core.take_cut(self.cut(core, piece.combined[0].part_id, 3))
        core.undo()
        draft = self.cut(core, piece.combined[0].part_id)
        draft = replace(draft, cutting=draft.cutting.toggled(4))
        core.cuts.keep(draft)
        core.redo()
        now = core.cuts.current(draft)
        self.assertEqual((now.part_id, now.cutting), (piece.voices[0].part_id, draft.cutting))
        self.assertEqual(core.take_cut(now), 3)
        self.assertEqual({name: pages for name, pages in self.pages(core, piece.id).items() if pages}, {
            "總譜": "1 2", "梆笛": "1 2", "高音笙": "3 4", "柳琴": "5 6 7 8",
        })

    def test_it_is_dropped_when_what_it_cuts_is_no_longer_there(self):
        core = self.open()
        piece = self.with_combined(core)
        draft = self.cut(core, piece.combined[0].part_id, 2)
        core.cuts.keep(draft)
        while core.view.piece(piece.id) is not None:
            core.undo()
        self.assertIsNone(core.cuts.current(draft))
        with self.assertRaises(NotThere):
            core.take_cut(draft)
        again = self.open()
        again.redo()
        self.assertFalse(again.cuts.is_started(piece.combined[0].part_id))

    def test_an_unreadable_file_of_drafts_does_not_stop_anything(self):
        core = self.open()
        piece = self.with_combined(core)
        for text in ("{", '[{"piece_id": 3}]', "7"):
            with open(os.path.join(self.catalog, "cutting.json"), "w", encoding="utf-8") as f:
                f.write(text)
            with self.subTest(text=text):
                self.assertFalse(self.open().cuts.is_started(piece.combined[0].part_id))


class TestCuttingAgain(CutCase):
    """切過的再打開"""

    def setUp(self):
        super().setUp()
        self.core = self.open()
        self.piece = self.with_combined(self.core)
        self.first = self.cut(self.core, self.piece.combined[0].part_id, 2, 4, 6, p4="高胡")
        self.core.take_cut(self.first)

    def row(self, name: str):
        """樂器表的一列"""
        return next(voice for voice in self.core.view.piece(self.piece.id).voices if voice.name == name)

    def test_any_of_the_scores_opens_the_cut_it_came_from(self):
        for core in (self.core, self.open()):
            for name in ("梆笛", "高音笙", "高胡", "二胡"):
                draft = core.cuts.open(self.row(name).part_id, 8)
                self.assertEqual((draft.cutting, draft.source), (self.first.cutting, self.first.source))
                self.assertEqual(core.cuts.source_path(self.row(name).part_id), core.score_path(self.first.source))

    def test_only_what_changed_is_cut_again(self):
        kept = {name: self.row(name).md5 for name in ("梆笛", "高音笙")}
        draft = self.core.cuts.open(self.row("高胡").part_id, 8)
        self.assertEqual(self.core.take_cut(replace(draft, cutting=draft.cutting.toggled(5).toggled(6))), 4)
        self.assertEqual(self.pages(self.core, self.piece.id), {
            "總譜": "1 2", "梆笛": "1", "高音笙": "2 3", "柳琴": "", "高胡": "4 5 6", "二胡": "7 8",
        })
        self.assertEqual({name: self.row(name).md5 for name in kept}, kept)

    def test_a_score_changed_since_stays_when_its_pages_did_not_change(self):
        corrected = self.core._store.keep(numbered_pdf(os.path.join(self.outside, "改過.pdf"), "corrected")).md5
        self.set_score("高音笙", corrected)
        draft = self.core.cuts.open(self.row("高胡").part_id, 8)
        # 高音笙那幾頁沒有放進去，不算在切好的份數裡
        self.assertEqual(self.core.take_cut(replace(draft, cutting=draft.cutting.toggled(5).toggled(6))), 3)
        self.assertEqual(self.row("高音笙").md5, corrected)

    def set_score(self, name: str, md5: str):
        """換一份譜；換譜的操作之後才有"""
        part_id = self.row(name).part_id

        def plan(edits):
            """找到那一列"""
            number = next(number for number, row in enumerate(edits.tables[SHEET_PARTS], start=1) if row and row[0] == part_id)
            edits.set(SHEET_PARTS, number, "md5", md5)
        self.core._change(plan)

    def test_a_voice_it_no_longer_goes_to_is_missing_again(self):
        draft = self.core.cuts.open(self.row("高胡").part_id, 8)
        cutting = draft.cutting.with_voice(3, self.row("柳琴").part_id).with_voice(5, "")
        self.core.take_cut(replace(draft, cutting=cutting))
        self.assertEqual(self.pages(self.core, self.piece.id), {
            "總譜": "1 2", "梆笛": "1", "高音笙": "2 3", "柳琴": "4 5", "高胡": "", "二胡": "",
        })

    def test_a_voice_replaced_since_keeps_its_own_score_and_opens_from_itself(self):
        corrected = self.core._store.keep(numbered_pdf(os.path.join(self.outside, "改過.pdf"), "corrected", pages=2)).md5
        self.set_score("二胡", corrected)
        draft = self.core.cuts.open(self.row("高胡").part_id, 8)
        self.core.take_cut(replace(draft, cutting=draft.cutting.with_voice(5, "")))
        self.assertEqual(self.row("二胡").md5, corrected)
        own = self.core.cuts.open(self.row("二胡").part_id, 2)
        self.assertEqual((own.source, own.cutting.chosen), (corrected, {0: self.row("二胡").part_id}))

    def test_a_voice_replaced_since_is_never_cleared_however_often_it_is_cut_again(self):
        """二胡換過譜之後，切別的地方兩次：換過的那一份不能被當成切出來的"""
        corrected = self.core._store.keep(numbered_pdf(os.path.join(self.outside, "改過.pdf"), "corrected", pages=2)).md5
        self.set_score("二胡", corrected)
        draft = self.core.cuts.open(self.row("高胡").part_id, 8)
        self.core.take_cut(replace(draft, cutting=draft.cutting.toggled(2)))
        draft = self.core.cuts.open(self.row("高胡").part_id, 8)
        self.core.take_cut(replace(draft, cutting=draft.cutting.with_voice(5, "")))
        self.assertEqual(self.row("二胡").md5, corrected)

    def test_half_done_from_a_voice_that_is_deleted_goes_on_from_the_others(self):
        draft = self.core.cuts.open(self.row("高胡").part_id, 8)
        draft = replace(draft, cutting=draft.cutting.toggled(2))
        self.core.cuts.keep(draft)
        self.core.remove_voice(draft.part_id)
        for core in (self.core, self.open()):
            now = core.cuts.current(draft)
            self.assertEqual((now.source, now.cutting.starts), (draft.source, draft.cutting.starts))
            self.assertTrue(core.cuts.is_started(self.row("梆笛").part_id))

    def test_undoing_the_second_cut_brings_back_the_first_one(self):
        draft = self.core.cuts.open(self.row("高胡").part_id, 8)
        again = draft.cutting.toggled(5).toggled(6)
        self.core.take_cut(replace(draft, cutting=again))
        self.assertEqual(self.core.cuts.open(self.row("梆笛").part_id, 8).cutting, again)
        self.core.undo()
        self.assertEqual(self.core.cuts.open(self.row("梆笛").part_id, 8).cutting, self.first.cutting)
        self.core.undo()
        self.assertEqual(self.core.cuts.open(self.piece.combined[0].part_id, 8).cutting.starts, again.starts)

    def test_the_names_are_as_they_were_even_when_the_sheet_changed(self):
        self.core.move_voice(self.row("二胡").part_id, "", "拉弦")
        self.core.remove_voice(self.row("柳琴").part_id)
        self.core.set_headcount(self.row("高音笙").part_id, Headcount(2))
        draft = self.core.cuts.open(self.row("高音笙").part_id, 8)
        names = {voice.part_id: voice.name for voice in self.core.cuts.voices(draft)}
        self.assertEqual([names[each.voice] for each in draft.cutting.segments(list(names))], ["梆笛", "高音笙", "高胡", "二胡"])

    def test_taking_it_unchanged_changes_nothing(self):
        turns = self.core.turns
        self.assertEqual(self.core.take_cut(self.core.cuts.open(self.row("梆笛").part_id, 8)), 4)
        self.assertEqual(self.core.turns, turns)


class TestCuttingAVoice(CutCase):
    """從一個聲部自己的譜切"""

    def setUp(self):
        super().setUp()
        self.core = self.open()
        folder = self.folder("春江花月夜")
        numbered_pdf(os.path.join(folder, "01-春江花月夜-高胡.pdf"), "G", pages=1)
        numbered_pdf(os.path.join(folder, "02-春江花月夜-二胡.pdf"), "E", pages=4)
        numbered_pdf(os.path.join(folder, "03-春江花月夜-中胡.pdf"), "Z", pages=1)
        self.piece = self.imported(self.core, folder)
        self.core.add_voice(self.piece.id, "", "大提琴", self.piece.voices[-1].part_id)

    def test_the_first_pages_stay_with_it_and_the_rest_go_to_a_voice_without_a_score(self):
        voice = self.piece.voices[1]
        draft = self.cut(self.core, voice.part_id, 3, pages=4)
        self.assertEqual(self.core.take_cut(draft), 2)
        self.assertEqual(self.pages(self.core, self.piece.id), {"總譜": "", "高胡": "1", "二胡": "1 2", "中胡": "1", "大提琴": "3 4"})
        self.assertEqual(self.core.cuts.open(voice.part_id, 4).cutting, draft.cutting)

    def test_when_it_goes_to_another_voice_it_has_none_itself(self):
        self.core.take_cut(self.cut(self.core, self.piece.voices[1].part_id, p1="大提琴", pages=4))
        self.assertEqual(self.pages(self.core, self.piece.id), {"總譜": "", "高胡": "1", "二胡": "", "中胡": "1", "大提琴": "1 2 3 4"})

    def test_a_voice_without_a_score_cannot_be_cut(self):
        missing = self.core.view.piece(self.piece.id).voices[-1]
        self.assertEqual(self.core.cuts.source_path(missing.part_id), "")
        with self.assertRaises(NotThere):
            self.core.cuts.open(missing.part_id, 1)


class TestInOneMovement(CutCase):
    """樂章各切各的"""

    def test_a_cut_stays_in_its_own_movement(self):
        stock(self.catalog, Stocked("春天", movements=(
            StockedMovement("I", "杜鵑花開", ("梆笛", "高胡"), ("梆笛", "高胡")), StockedMovement("II", "水鄉綠野", ("梆笛", "高胡"), ("梆笛",)),
        )))
        core = self.open()
        entry, = core.view.pieces
        first, second = entry.movements
        part = core.view.piece(entry.id, first.id).voices[0].part_id
        md5 = core._store.keep(numbered_pdf(os.path.join(self.outside, "一.pdf"), "P", pages=4)).md5
        edition_id = core._state.rows[SHEET_PARTS][part]["edition_id"]
        core._change(lambda edits: add_combined(edits, edition_id, first.id, md5))
        before = core.view.piece(entry.id, second.id)
        combined, = core.view.piece(entry.id, first.id).combined
        self.assertEqual(before.combined, ())
        core.take_cut(self.cut(core, combined.part_id, 3, pages=4))
        self.assertEqual([voice.missing for voice in core.view.piece(entry.id, first.id).voices], [False, False])
        after = core.view.piece(entry.id, second.id)
        self.assertEqual((after.score, after.voices, after.combined), (before.score, before.voices, ()))
        self.assertEqual(core.undo().spot.movement_id, first.id)


class TestStored(CutCase):
    """存在這台電腦的樣子"""

    def test_what_a_newer_version_stored_is_not_opened(self):
        core = self.open()
        piece = self.with_combined(core)
        core.take_cut(self.cut(core, piece.combined[0].part_id, 2))
        path = os.path.join(self.catalog, "catalog.json")
        with open(path, encoding="utf-8") as f:
            stored = json.load(f)
        for place in (stored["cuts"][0], stored["cuts"][0]["cutting"]):
            place["strange"] = 1
            with open(path, "w", encoding="utf-8") as f:
                json.dump(stored, f)
            self.assertIs(self.open().trouble.kind, TroubleKind.NEWER)
            del place["strange"]


class TestThirtyDays(CutCase):
    """切法與合併譜只留 30 天"""

    def test_it_can_be_opened_for_thirty_days_and_then_starts_from_the_score_itself(self):
        start = datetime(2026, 3, 1, 9, 30, tzinfo=timezone(timedelta(hours=8)))
        core = self.open_at(start)
        piece = self.with_combined(core)
        combined, = piece.combined
        core.take_cut(self.cut(core, combined.part_id, 2, 4))
        voice = piece.voices[1].part_id
        for days in (10, 20, KEPT_DAYS - 1):
            self.assertEqual(self.open_at(start + timedelta(days=days)).cuts.open(voice, 8).source, combined.md5)
        late = self.open_at(start + timedelta(days=KEPT_DAYS))
        self.assertEqual(late.cuts.open(voice, 2).source, late.view.piece(piece.id).voices[1].md5)

    def test_only_until_then_the_combined_pdf_counts_as_used(self):
        start = datetime(2026, 3, 1, tzinfo=timezone.utc)
        core = self.open_at(start)
        piece = self.with_combined(core)
        core.take_cut(self.cut(core, piece.combined[0].part_id, 2, 4))
        for days, used in ((0, True), (10, True), (20, True), (KEPT_DAYS - 1, True), (KEPT_DAYS, False)):
            state = self.open_at(start + timedelta(days=days))._state
            with self.subTest(days=days):
                self.assertEqual(piece.combined[0].md5 in replace(state, steps=(), undone=()).scores(), used)


class TestOnGoogle(GoogleCoreTestCase, CutCase):
    """接上 Google 的譜庫"""

    title = "月夜"

    def test_the_combined_pdf_is_uploaded_and_the_cut_reaches_the_other_computer(self):
        core = self.started("甲")
        piece = self.with_combined(core)
        self.jobs.advance(120)
        combined = self.row_of(SHEET_PARTS, id=piece.combined[0].part_id)
        self.assertEqual(self.drive_path(combined["drive_file_id"]), "樂譜/月夜/月夜-合併譜.pdf")
        other = self.started("乙")
        self.assertEqual(self.content(other, other.view.piece(piece.id).combined[0]), self.content(core, piece.combined[0]))
        core.take_cut(self.cut(core, piece.combined[0].part_id, 2, 4, 6))
        self.jobs.advance(120)
        other.look()
        self.jobs.advance(120)
        self.assertEqual(self.pages(other, piece.id), self.pages(core, piece.id))
        self.assertEqual(other.view.piece(piece.id).combined, ())
        self.assertEqual([row for row in self.rows_of(SHEET_PARTS) if row["is_combined"]], [])
        # 切法只在切的那一台：別台從那一份自己切起
        self.assertEqual(other.cuts.open(piece.voices[0].part_id, 1).source, other.view.piece(piece.id).voices[0].md5)
        self.assert_same_as_google(core)

    def test_two_combined_pdfs_have_names_of_their_own_on_drive(self):
        """以匯入時的檔名分；上傳之前人在備註寫了別的話的，不拿那句話當檔名"""
        for words, expected in (("", ("弦樂分譜", "管樂分譜")), ("缺第 3 頁，等管理員補印", ("1", "2"))):
            with self.subTest(words=words):
                self.setUp()
                core = self.started("甲")
                folder = os.path.join(self.outside, "月夜")
                os.makedirs(folder)
                for name, letter in (("管樂分譜", "W"), ("弦樂分譜", "X")):
                    numbered_pdf(os.path.join(folder, f"月夜-{name}.pdf"), letter, pages=3)
                part_id = self.imported(core, folder).combined[0].part_id
                if words:
                    self.edit(core, SHEET_PARTS, part_id, notes=words)
                self.jobs.advance(60)
                names = [self.drive_path(row["drive_file_id"]) for row in self.rows_of(SHEET_PARTS) if row["is_combined"]]
                self.assertEqual(sorted(names), sorted(f"樂譜/月夜/月夜-合併譜 {each}.pdf" for each in expected))
                if words:
                    self.assertEqual(self.row_of(SHEET_PARTS, id=part_id)["notes"], words)

    def test_a_score_taken_away_while_being_sent_comes_back_as_the_same_file(self):
        """剛切好、傳到了但沒收到回應的時候又改切法，再復原：Drive 上不會多出一份"""
        for request in range(1, 12):
            self.setUp()
            core = self.started("甲")
            piece = self.with_combined(core, voices=("梆笛", "高音笙"))
            self.jobs.advance(60)
            core.take_cut(self.cut(core, piece.combined[0].part_id, 3))
            self.google.fail_at(self.google.requests + request, CatalogErrorKind.OFFLINE, applied=True)
            for _time in range(30):
                self.jobs.step() if self.jobs.busy else self.jobs.advance(1)
                if core.status.kind is StatusKind.OFFLINE or core.status.troubles:
                    break
            draft = core.cuts.open(piece.voices[0].part_id, 8)
            core.take_cut(replace(draft, cutting=draft.cutting.with_voice(2, "")))
            core.undo()
            self.jobs.advance(120)
            core.start()
            self.jobs.advance(120)
            names = [file.name for file in self.google.drive.everything() if file.md5 and "月夜" in file.name]
            with self.subTest(request=request):
                self.assertEqual(sorted(names), sorted(set(names)))
                self.assertEqual(core.status.unsent, 0)
                self.assertEqual(self.pages(self.started("乙"), piece.id), {"總譜": "1 2", "梆笛": "1 2", "高音笙": "3 4 5 6 7 8"})

    def test_a_voice_it_no_longer_goes_to_is_missing_on_google_too(self):
        core = self.started("甲")
        piece = self.with_combined(core, voices=("梆笛", "高音笙"))
        core.take_cut(self.cut(core, piece.combined[0].part_id, 3))
        self.jobs.advance(120)
        voice = piece.voices[1].part_id
        self.assertNotEqual(self.row_of(SHEET_PARTS, id=voice)["drive_file_id"], "")
        draft = core.cuts.open(voice, 8)
        core.take_cut(replace(draft, cutting=draft.cutting.with_voice(2, "")))
        self.assertTrue(core.view.piece(piece.id).voices[1].missing)  # 馬上就是，不等送到 Google
        self.jobs.advance(120)
        row = self.row_of(SHEET_PARTS, id=voice)
        self.assertEqual((row["drive_file_id"], row["file_name"], row["md5"]), ("", "", ""))
        self.assertTrue(self.started("乙").view.piece(piece.id).voices[1].missing)

    def test_cutting_again_sends_only_what_changed(self):
        core = self.started("甲")
        piece = self.with_combined(core)
        core.take_cut(self.cut(core, piece.combined[0].part_id, 2, 4, 6))
        self.jobs.advance(120)
        rows = {voice.part_id: self.row_of(SHEET_PARTS, id=voice.part_id) for voice in piece.voices}
        before = {part_id: self.google.drive.file(row["drive_file_id"]) for part_id, row in rows.items() if row["drive_file_id"]}
        draft = core.cuts.open(piece.voices[0].part_id, 8)
        core.take_cut(replace(draft, cutting=draft.cutting.toggled(5).toggled(6)))
        self.jobs.advance(120)
        after = {part_id: self.google.drive.file(file.id) for part_id, file in before.items()}
        self.assertEqual(
            [part_id for part_id in before if after[part_id].head_revision != before[part_id].head_revision],
            [voice.part_id for voice in piece.voices[2:4]],
        )
        for voice in core.view.piece(piece.id).voices[:4]:
            with open(core.score_path(voice.md5), "rb") as f:
                self.assertEqual(hashlib.md5(f.read()).hexdigest(), self.google.drive.file(rows[voice.part_id]["drive_file_id"]).md5)


if __name__ == "__main__":
    unittest.main()
