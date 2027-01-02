# -*- coding: utf-8 -*-
"""
復原與重做的測試：每一種改動都復原得回來、重做得回去，一模一樣，也都送到 Google

加了新的操作就在 CHANGES 加一行，底下每一個測試都會跟著跑；忘了加會被 test_every_operation_is_here 擋下。
"""
import inspect
import itertools
import json
import os
import random
import shutil
import sys
import threading
import unittest
from contextlib import contextmanager, nullcontext
from dataclasses import replace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import pymupdf

from core.catalog_constants import (
    CORE_SHEETS, SHEET_COMPOSERS, SHEET_DURATIONS, SHEET_EDITIONS, SHEET_HEADERS, SHEET_INSTRUMENTS, SHEET_MOVEMENTS, SHEET_PARTS,
    SHEET_PERFORMANCES, SHEET_PIECES,
)
from core.catalog_import import PieceImport, VoiceImport
from core.catalog_namesakes import Answer, Choice, Way
from core.catalog_taken_items import TakenItem
from core.catalog_trouble import CatalogClosed
from core.catalog_errors import CatalogErrorKind
from core.catalog_rows import numbered_records, read_records
from core.catalog_state import unpacked
from core.catalog_steps import STEPS_KEPT, RowChange, Spot, Step
from core.catalog_undo import joined, step_between, steps_removing
from core.concert_view import ConcertView
from core.constants import OrchestraType
from core.cutting import SCORE_VOICE
from core.import_draft import FileKind
from core.instrument_edits import InstrumentField
from core.loans import given_from
from core.models import Headcount
from core.old_library import OldLibrary
from core.piece_info import InfoField
from core.preset_sheets import PRESET_SHEETS
from core.score_moves import copied_sheet, movable, planned_moves
from core.score_turns import TURN_LEFT, TURN_RIGHT
from services.catalog_core import CatalogCore
from services.handover import Handover
from services.old_library import Found
from services.watch import Watch
from tests.catalog_core_case import CoreTestCase, GoogleCoreTestCase, add_places, files_in, read_as_one
from tests.failing_writes import FailingWrites
from tests.random_rounds import time_limit
from tests.synthetic_pdfs import numbered_pdf


def cut(core: CatalogCore, row, *voices: str) -> None:
    """從一列切：第 1 頁給第一個聲部，第 2 頁起給第二個……；前一件事已經把那一列切掉、刪掉時換一列還有譜的"""
    piece = next(core.view.piece(entry.id) for entry in core.view.pieces if entry.title in ("春江花月夜", "春江"))
    part_id = next(each.part_id for each in (row, *piece.combined, *piece.voices) if core.cuts.source_path(each.part_id))
    voices = [voice for voice in voices if voice in {SCORE_VOICE, *(each.part_id for each in piece.voices)}]
    with pymupdf.open(core.cuts.source_path(part_id)) as doc:
        draft = core.cuts.open(part_id, doc.page_count)
    cutting = draft.cutting
    for page, voice in enumerate(voices[:cutting.page_count]):
        cutting = (cutting.toggled(page) if page and page not in cutting.starts else cutting).with_voice(page, voice)
    core.take_cut(replace(draft, cutting=cutting))


def cut_twice(core: CatalogCore, piece, empty, folder) -> None:
    """切好之後改切法，算兩步裡的最後一步"""
    with core.one_step():
        cut(core, piece.combined[0], piece.voices[0].part_id, piece.voices[1].part_id, piece.voices[2].part_id)
        cut(core, piece.voices[1], piece.voices[0].part_id, piece.voices[4].part_id, SCORE_VOICE)


def import_again(core: CatalogCore, folder, title: str, choice: Choice, *files: str) -> None:
    """再匯入一次譜庫裡的一首，照選的放"""
    batch, = core.read_batches([folder(f"新的{title}", *files)]).batches
    batch.drafts[0].title = title
    core.import_pieces([batch.chosen(core.view.question(batch.drafts[0].wanted, choice).answer)])


def move_in(core: CatalogCore, folder) -> None:
    """搬一個舊的譜庫進來：一首有說不要的檔、一首是一套，還有一首讀不到"""
    old = folder("舊譜庫", "十五的月亮/梆笛.pdf", "十五的月亮/二胡.pdf", "江南組曲/第一樂章/總譜.pdf", "江南組曲/第二樂章/梆笛.pdf")
    library = OldLibrary()
    reading = core.read_old(old)
    reading.read(Watch(), lambda step: library.plan(step.plans) if isinstance(step, Found) else library.add(step))
    reading.close()
    library.pieces[0].batch.drafts[0].files[0].kind = FileKind.SKIP
    chosen = library.verdicts(core.view, core.known)
    gone = PieceImport("讀不到的", "", os.path.join(old, "沒有這一份.pdf"), ())
    core.import_each(
        [[gone], *(suite for each in chosen for suite in each.suites)], passed=[md5 for each in chosen for md5 in each.piece.left_out],
    )


def settle_twin(core: CatalogCore, way: Way) -> None:
    """把後來加的那一首「陽關三疊」照選的放好；前一件事已經放好時，再加一首"""
    first, *others = [entry.id for entry in core.view.pieces if entry.title == "陽關三疊"]
    if not others:
        others = [core._change(lambda edits: _twin_of(edits, first))]
    core.settle_twin(others[-1], Answer(way, first, core.view.piece(first).edition_id, "乙打的", "甲打的"), "黎英海", "某人")


def _twin_of(edits, piece_id: str) -> str:
    """別台也加的同名的一首：同樣的譜，多一個缺譜的聲部"""
    parts = read_records(edits.tables[SHEET_PARTS], SHEET_PARTS)
    editions = {each["id"] for each in read_records(edits.tables[SHEET_EDITIONS], SHEET_EDITIONS) if each["piece_id"] == piece_id}
    md5 = next(part["md5"] for part in parts if part["edition_id"] in editions and part["md5"])
    twin = edits.add(SHEET_PIECES, {"title": "陽關三疊"})
    edition = edits.add(SHEET_EDITIONS, {"piece_id": twin})
    for number, (name, content) in enumerate((("古箏", md5), ("琵琶", "")), start=1):
        edits.add(SHEET_PARTS, {"edition_id": edition, "instrument_name": name, "md5": content, "sort_order": str(number)})
    return twin


# 「春江花月夜」樂器表的先後：0 曲笛、1 琵琶、2 二胡 I、3 二胡 II、4 大提琴、5 低音提琴，另有一份 4 頁的合併譜；「空的」只有總譜。
# folder 建一個放著譜的資料夾
CHANGES = {
    "import_piece": lambda core, piece, empty, folder: core.import_piece(
        read_as_one(core, [folder("秦兵馬俑", "00-秦兵馬俑-總譜.pdf", "01-秦兵馬俑-梆笛.pdf", "02-秦兵馬俑-高胡.pdf")]).chosen()),
    "import_pieces": lambda core, piece, empty, folder: core.import_pieces([core.read_batches([folder(
        "十二月組曲", "二月/梆笛.pdf", "正月/梆笛.pdf", "正月/總譜.pdf", "十二月-總譜.pdf")]).batches[0].chosen()]),
    "import_pieces 換成修正過的": lambda core, piece, empty, folder: import_again(
        core, folder, "春江花月夜", Choice(way=Way.REPLACE, edition_id=piece.edition_id), "總譜.pdf", "琵琶.pdf", "中胡.pdf"),
    "import_pieces 整套換": lambda core, piece, empty, folder: import_again(
        core, folder, "春天", Choice(way=Way.REPLACE, edition_id=rows_of(core, SHEET_EDITIONS, suite(core).id)[-1]),
        "第二樂章/梆笛.pdf", "第三樂章/梆笛.pdf", "第一樂章/二胡.pdf"),
    "import_pieces 另一個版本": lambda core, piece, empty, folder: import_again(
        core, folder, "春江花月夜", Choice(way=Way.EDITION, name="社團打的", old_name="手抄譜"), "總譜.pdf", "琵琶.pdf"),
    "import_pieces 先建好的": lambda core, piece, empty, folder: import_again(core, folder, "十面埋伏", Choice(), "總譜.pdf", "琵琶.pdf"),
    "import_each": lambda core, piece, empty, folder: move_in(core, folder),
    "settle_twin": lambda core, piece, empty, folder: settle_twin(core, Way.REPLACE),
    "settle_twin 另一個版本": lambda core, piece, empty, folder: settle_twin(core, Way.EDITION),
    "settle_twin 只是同名": lambda core, piece, empty, folder: settle_twin(core, Way.NAMESAKE),
    "create_piece": lambda core, piece, empty, folder: core.create_piece("彝族舞曲", "王惠然"),
    "add_voice": lambda core, piece, empty, folder: core.add_voice(piece.id, "", "中胡", piece.voices[0].part_id),
    "rename_voice": lambda core, piece, empty, folder: core.rename_voice(piece.voices[0].part_id, "神秘樂器"),
    "set_headcount": lambda core, piece, empty, folder: core.set_headcount(piece.voices[1].part_id, Headcount(1, 2)),
    "remove_voice": lambda core, piece, empty, folder: core.remove_voice(piece.voices[5].part_id),
    "move_voice": lambda core, piece, empty, folder: core.move_voice(piece.voices[3].part_id, piece.voices[1].part_id, "拉弦"),
    "move_voice 換組": lambda core, piece, empty, folder: core.move_voice(piece.voices[2].part_id, piece.voices[4].part_id, "低音"),
    "set_section": lambda core, piece, empty, folder: core.set_section(piece.voices[4].part_id, "拉弦"),
    "use_preset": lambda core, piece, empty, folder: core.use_preset(empty.id, "", PRESET_SHEETS[0].voices),
    **{f"set_info {name}": lambda core, piece, empty, folder, field=field, text=text: core.set_info(
        piece.id, "", piece.edition_id, field, text) for name, field, text in (
            ("曲名", InfoField.TITLE, "春江"), ("體裁", InfoField.FORM, "組曲"), ("作曲", InfoField.COMPOSER, "彭修文"),
            ("編曲", InfoField.ARRANGER, "秦鵬章"), ("曲種", InfoField.GENRE, "國樂合奏"), ("難度", InfoField.LEVEL, "難"),
            ("備註", InfoField.NOTES, "定弦低半音"), ("時長", InfoField.DURATION, "12.5"), ("出版社", InfoField.PUBLISHER, "社團製譜"),
            ("年份", InfoField.YEAR, "1985"), ("成為樂章", InfoField.NUMBER, "4"),
    )},
    "set_info 樂章的": lambda core, piece, empty, folder: core.set_info(
        suite(core).id, rows_of(core, SHEET_MOVEMENTS, suite(core).id)[-1], suite(core).edition_id, InfoField.NUMBER, "1"),
    "set_info 版本的": lambda core, piece, empty, folder: core.set_info(
        suite(core).id, "", rows_of(core, SHEET_EDITIONS, suite(core).id)[-1], InfoField.EDITION, "新的版本名稱"),
    "set_file_format": lambda core, piece, empty, folder: core.set_file_format("{序號}-{聲部}-{曲名}"),
    "set_voice_language": lambda core, piece, empty, folder: core.set_voice_language("en"),
    **{f"set_instrument {name}": lambda core, piece, empty, folder, instrument=instrument, field=field, text=text: core.set_instrument(
        core.view.book.instrument_of(instrument), field, text) for name, instrument, field, text in (
            ("全名", "二胡", InstrumentField.NAME, "南胡"), ("英文", "二胡", InstrumentField.ENGLISH, "Er-hu"),
            ("譜上的寫法", "琵琶", InstrumentField.ALIASES, "批把、二胡琴"),
    )},
    "set_instrument_section": lambda core, piece, empty, folder: core.set_instrument_section(
        core.view.book.instrument_of("大提琴"), OrchestraType.CHINESE, "拉弦"),
    "put_back": lambda core, piece, empty, folder: core.put_back(TakenItem("", piece.id, "", "", changes=(RowChange(
        SHEET_PARTS, piece.voices[2].part_id, {"instrument_name": "柳琴"}, {"instrument_name": piece.voices[2].name},
    ),))),
    "take_cut": lambda core, piece, empty, folder: cut(
        core, piece.combined[0], piece.voices[1].part_id, piece.voices[3].part_id),
    "take_cut 再切一次": cut_twice,
    "put_score": lambda core, piece, empty, folder: core.put_score(piece.id, "", piece.voices[0].part_id, new_score(folder)),
    "put_score 補上缺的": lambda core, piece, empty, folder: core.put_score(
        suite(core).id, "", next(voice for voice in suite(core).voices if voice.missing).part_id, new_score(folder)),
    "swap_scores": lambda core, piece, empty, folder: core.swap_scores(piece.voices[0].part_id, piece.voices[3].part_id),
    "swap_scores 給缺的": lambda core, piece, empty, folder: core.swap_scores(*(voice.part_id for voice in suite(core).voices[:2])),
    "use_compressed": lambda core, piece, empty, folder: compressed(core, piece.voices[5], folder),
    "rotating": lambda core, piece, empty, folder: turned(core, piece.voices[2], (TURN_LEFT, TURN_LEFT)),
    "rotating 合併譜": lambda core, piece, empty, folder: turned(core, piece.combined[0], (TURN_RIGHT,)),
    "move_scores": lambda core, piece, empty, folder: move_some(core, piece.id, suite(core).place),
    "move_scores 到沒有樂器表的": lambda core, piece, empty, folder: move_some(core, suite(core).id, core.view.piece(empty.id).place),
    "copy_sheet": lambda core, piece, empty, folder: copy_to_new(core, piece.id),
    "drop_score": lambda core, piece, empty, folder: core.drop_score(piece.voices[4].part_id),
    "remove_piece": lambda core, piece, empty, folder: core.remove_piece(suite(core).id),
    "remove_edition": lambda core, piece, empty, folder: core.remove_edition(rows_of(core, SHEET_EDITIONS, suite(core).id)[1]),
    "remove_movement": lambda core, piece, empty, folder: core.remove_movement(rows_of(core, SHEET_MOVEMENTS, suite(core).id)[0]),
    # 開始之前刪掉的「板胡」
    "add_concert": lambda core, piece, empty, folder: core.add_concert("夏季公演 高雄場", "2027-07-24", "音樂廳"),
    "set_concert": lambda core, piece, empty, folder: core.set_concert(concert(core).entry.id, name="", date="2027-07-18"),
    "remove_concert": lambda core, piece, empty, folder: core.remove_concert(concert(core, "校內").entry.id),
    "add_to_program": lambda core, piece, empty, folder: core.add_to_program(concert(core).entry.id, [(empty.id, "")]),
    "move_in_program": lambda core, piece, empty, folder: core.move_in_program(concert(core).items[-1].ids, ""),
    "remove_from_program": lambda core, piece, empty, folder: core.remove_from_program([concert(core).rows[1].id]),
    "set_credits": lambda core, piece, empty, folder: core.set_credits(concert(core).rows[-1].id, conductor="學生指揮", soloist="二胡獨奏"),
    "set_stage_headcount": lambda core, piece, empty, folder: core.set_stage_headcount(
        concert(core).rows[0].id, piece.voices[1].part_id, Headcount(0)),
    "set_stage_headcount 回到沿用": lambda core, piece, empty, folder: core.set_stage_headcount(
        concert(core).rows[0].id, piece.voices[0].part_id, None),
    "take_back": lambda core, piece, empty, folder: core.take_back(next(each.mark for each in core.thrown if each.name in ("板胡", "Banhu"))),
    "set_not_for_loan": lambda core, piece, empty, folder: core.set_not_for_loan(piece.id, piece.edition_id, True),
    "set_not_for_loan 拿掉": lambda core, piece, empty, folder: core.set_not_for_loan(
        suite(core).id, rows_of(core, SHEET_EDITIONS, suite(core).id)[-1], False),
    "lend": lambda core, piece, empty, folder: core.lend(empty.id, empty.edition_id, "某某大學國樂社", "2024-03-08", "18 份"),
    "remove_loan": lambda core, piece, empty, folder: core.remove_loan(core.view.loans.of(piece.edition_id)[0].id),
    "record_given": lambda core, piece, empty, folder: Handover(core).give("校友團", list(given_from(
        core.view, [with_score(core, piece.voices[0]).part_id, empty.score.part_id]).values())),
}


def with_score(core: CatalogCore, row):
    """樂器表的這一列現在的樣子；前一件事已經把它刪掉、拿掉譜時換一個還有譜的聲部"""
    piece = next(core.view.piece(entry.id) for entry in core.view.pieces if entry.title in ("春江花月夜", "春江"))
    rows = [each for each in (*piece.combined, *piece.voices) if each.has_score]
    return next((each for each in rows if each.part_id == row.part_id), rows[-1])


def turned(core: CatalogCore, row, angles) -> None:
    """轉一份的第一頁，一下一下按，再存好"""
    row = with_score(core, row)
    for angle in angles:
        core.rotating.turn(row.part_id, row.md5, [0], angle)
    core.rotating.save()


def compressed(core: CatalogCore, row, folder) -> None:
    """換成壓縮過的一份"""
    row = with_score(core, row)
    core.use_compressed(row.part_id, row.md5, new_score(folder))


def new_score(folder) -> str:
    """使用者電腦上另一份譜"""
    return os.path.join(folder("新的譜", "新的.pdf"), "新的.pdf")


def move_some(core: CatalogCore, piece_id: str, target) -> None:
    """把一首的總譜、合併譜與前兩個聲部移到另一處；前一件事已經移走、切掉的不算"""
    here = core.view.piece(piece_id)
    kept = {voice.part_id for voice in here.voices[2:]}
    part_ids = [row.part_id for row in movable(here) if row.part_id not in kept]
    core.move_scores(here.place, target, planned_moves(here, core.view.at(target), part_ids, core.view.book))


def copy_to_new(core: CatalogCore, piece_id: str) -> None:
    """先建一首，抄另一首的樂器表，算一步"""
    with core.one_step():
        here, new = core.view.piece(piece_id), core.create_piece("雨夜花")
        core.copy_sheet(here.place, core.view.piece(new).place, copied_sheet(here))


def suite(core: CatalogCore):
    """有兩個版本、兩個樂章的「春天」：整首的樂器表是梆笛（有譜）與高胡（缺譜）"""
    return next(core.view.piece(entry.id) for entry in core.view.pieces if entry.title == "春天")


def concert(core: CatalogCore, venue: str = "中山堂") -> ConcertView:
    """「夏季公演 臺北場」：春江花月夜（曲笛 3 人），與「春天」的兩個樂章；另一場在校內，只有春江花月夜"""
    return core.view.concerts.concert(next(each.id for each in core.view.concerts.entries if each.venue == venue))


def rows_of(core: CatalogCore, sheet: str, piece_id: str) -> list:
    """一首的版本或樂章的編號"""
    return [row_id for row_id, row in core._state.rows[sheet].items() if row["piece_id"] == piece_id]


class EveryChange:
    """每一種改動都從同樣的兩首開始"""

    def started_with_pieces(self, core: CatalogCore):
        """匯入兩首：有樂器表、也有一份合併譜的「春江花月夜」，與只有總譜的「空的」"""
        chosen = read_as_one(core, [self.folder(
            "春江花月夜", "00-春江花月夜-總譜.pdf", "01-春江花月夜-曲笛.pdf", "02-春江花月夜-琵琶.pdf", "03-春江花月夜-二胡 I.pdf",
            "04-春江花月夜-二胡 II.pdf", "05-春江花月夜-大提琴.pdf", "06-春江花月夜-低音提琴.pdf",
        )]).chosen()
        combined = numbered_pdf(os.path.join(self.outside, "合併譜.pdf"), "ALL", pages=4)
        piece_id = core.import_piece(replace(chosen, combined=(combined,)))
        piece = core.view.piece(piece_id)
        return piece, self.imported(core, self.folder("空的", "空的-總譜.pdf"))

    def started_with_everything(self, core: CatalogCore):
        """同上，再加一首先建好、還沒有譜的「十面埋伏」，兩首同名的「陽關三疊」，
        與有兩個版本、兩個樂章的「春天」（suite），它的「板胡」剛刪掉"""
        found = self.started_with_pieces(core)
        core.use_preset(core.create_piece("十面埋伏"), "", ("琵琶", "二胡"))
        first = self.import_into(core, self.folder("陽關三疊", "陽關三疊-琵琶.pdf"))
        core._change(lambda edits: _twin_of(edits, first))
        score = os.path.join(self.folder("春天", "01-春天-梆笛.pdf", "02-春天-板胡.pdf"), "%s")
        suite_id = core.import_piece(PieceImport("春天", "", "", (
            VoiceImport("梆笛", score % "01-春天-梆笛.pdf"), VoiceImport("高胡", ""), VoiceImport("板胡", score % "02-春天-板胡.pdf"),
        )))
        core._change(lambda edits: add_places(edits, suite_id))
        core.remove_voice(core.view.piece(suite_id).voices[2].part_id)
        concert_id = core.add_concert("夏季公演 臺北場", "2027-07-17", "中山堂")
        first, *_suite = core.add_to_program(
            concert_id, [(found[0].id, ""), *((suite_id, movement_id) for movement_id in rows_of(core, SHEET_MOVEMENTS, suite_id))],
        )
        core.set_stage_headcount(first, found[0].voices[0].part_id, Headcount(3))
        other, = core.add_to_program(core.add_concert("115-1 公演", "2026-12-12", "校內"), [(found[0].id, "")])
        core.set_stage_headcount(other, found[0].voices[1].part_id, Headcount(0))
        core.lend(found[0].id, found[0].edition_id, "某某高中國樂社", "2025-09-03", "總譜")
        core.set_not_for_loan(suite_id, rows_of(core, SHEET_EDITIONS, suite_id)[-1], True)
        return found

    def stored(self, folder: str) -> dict:
        """存在這台電腦上的每一列，依先後；什麼時候、在哪裡改的不比"""
        with open(os.path.join(folder, "catalog.json"), encoding="utf-8") as f:
            rows = unpacked(json.load(f)).rows
        return {sheet: [_plain(row) for row in found.values()] for sheet, found in rows.items()}


def _plain(row: dict) -> dict:
    """一列，不含什麼時候、在哪裡改的"""
    return {key: value for key, value in row.items() if key not in ("changed_at", "changed_by")}


class TestEveryChange(EveryChange, CoreTestCase):
    """不接 Google：復原、重做、關掉再開"""

    def test_every_operation_is_here(self):
        """CatalogCore 每個公開的方法，不是在 CHANGES，就是在下面這份不改譜庫內容的名單"""
        untouching = {
            "score_path", "subscribe", "subscribe_status", "start", "look", "look_if_due", "watch", "send_now", "fetch_first", "stop", "close",
            "call_it", "read_batches", "keep_unpacked", "undo", "redo", "one_step", "retype", "mark_seen",
            "choose",  # 要別台先改過才有得選，復原與重做在 tests/test_catalog_core_elsewhere.py
            "old_scores", "bring_scores", "pages_of", "thrown_entry", "take_relinked", "now", "twin_differences", "joined_into",
            "take_joined", "read_old", "supplied", "size_of", "is_current", "twin_question", "take_arrived",
            "bring_waiting", "take_arriving",  # 要有沒登入時整理的才有得放，復原與重做在 tests/test_arrivals.py
            # 發譜填的，不是人的操作，不成一步；在 tests/test_publish_desk.py
            "huaxia_piece", "huaxia_parts", "huaxia_place", "note_unfinished", "note_started", "note_finished", "note_found",
            "note_published", "note_folder",
        }
        methods = {name for name, _method in inspect.getmembers(CatalogCore, callable) if not name.startswith("_")}
        methods.add("rotating")  # 旋轉的工作檯，存好才改譜庫
        self.assertEqual(methods - untouching, {name.split()[0] for name in CHANGES})

    def test_undone_and_redone_it_is_exactly_the_same(self):
        for name, change in CHANGES.items():
            with self.subTest(name=name):
                self.setUp()
                core = self.open()
                piece, empty = self.started_with_everything(core)
                before, seen = self.stored(self.catalog), self.shown(core)
                change(core, piece, empty, self.folder)
                after, seen_after = self.stored(self.catalog), self.shown(core)
                self.assertNotEqual(after, before)
                for _time in range(2):
                    core = self.open()  # 關掉再開還復原得了
                    self.assertTrue(core.undo().is_changed)
                    self.assertEqual((self.stored(self.catalog), self.shown(core)), (before, seen))
                    core = self.open()
                    self.assertTrue(core.redo().is_changed)
                    self.assertEqual((self.stored(self.catalog), self.shown(core)), (after, seen_after))
                self.assertFalse(core.can_redo)

    def test_a_closed_catalog_writes_none_of_them(self):
        """換成別的譜庫、同一個又打開之後，還拿著上一個核心的人一件都寫不進去；匯出時順便記的不丟例外，自己說沒有記成"""
        old = self.open()
        piece, empty = self.started_with_everything(old)
        old.close()
        self.open().create_piece("新打開的才有")
        before = files_in(self.catalog)
        for name, change in CHANGES.items():
            with self.subTest(name=name):
                with nullcontext() if name.startswith("record_given") else self.assertRaises(CatalogClosed):
                    change(old, piece, empty, self.folder)
                self.assertEqual(files_in(self.catalog), before)

    def test_any_two_changes_can_be_one_step_first_quarter(self):
        self.check_pairs(0)

    def test_any_two_changes_can_be_one_step_second_quarter(self):
        self.check_pairs(1)

    def test_any_two_changes_can_be_one_step_third_quarter(self):
        self.check_pairs(2)

    def test_any_two_changes_can_be_one_step_last_quarter(self):
        self.check_pairs(3)

    @contextmanager
    def copied_from(self, start: str):
        """這台電腦的譜庫與使用者的檔案換成 start 的一份，做完就刪：兩千組都從頭匯入那幾首，Windows 的測試機上要一個小時

        Args:
            start: 準備好的那一份（temporary）
        """
        kept = self.temporary, self.catalog, self.outside
        self.temporary = start + "-copied"
        self.catalog, self.outside = (self.temporary + path[len(start):] for path in kept[1:])
        shutil.copytree(start, self.temporary)
        try:
            yield
        finally:
            shutil.rmtree(self.temporary, True)
            self.temporary, self.catalog, self.outside = kept

    def check_pairs(self, quarter: int):
        """任兩種改動併成一步；組合很多，分成四份讓不同的行程跑，每一組都會跑到

        Args:
            quarter: 第幾份（從 0 起算）
        """
        needs_suite = {name for name, change in CHANGES.items() if "suite" in change.__code__.co_names or name == "take_back"}
        piece, empty = self.started_with_everything(self.open())
        start, before = self.temporary, self.stored(self.catalog)
        for names in itertools.islice(itertools.permutations(CHANGES, 2), quarter, None, 4):
            if names[0] == "remove_piece" and names[1] in needs_suite:
                continue  # 「春天」刪掉了
            with self.subTest(names=names), self.copied_from(start):
                core = self.open()
                with core.one_step():
                    for name in names:
                        CHANGES[name](core, piece, empty, self.folder)
                after = self.stored(self.catalog)
                self.assertTrue(core.undo().is_changed)
                self.assertEqual(self.stored(self.catalog), before)
                core.redo()
                self.assertEqual(self.stored(self.catalog), after)


class TestSending(EveryChange, GoogleCoreTestCase):
    """接著 Google：改了、復原、重做都送出去，譜不重傳"""

    def test_each_time_google_gets_the_same(self):
        for name, change in CHANGES.items():
            with self.subTest(name=name):
                self.setUp()
                core = self.started()
                piece, empty = self.started_with_everything(core)
                self.jobs.advance(60)
                before = self.on_google()
                change(core, piece, empty, self.folder)
                self.jobs.advance(60)
                after, uploads = self.on_google(), self.scores_on_drive()
                self.assertNotEqual(after, before)
                for turn, expected in ((core.undo, before), (core.redo, after), (core.undo, before), (core.redo, after)):
                    self.assertEqual(turn().skipped, 0)
                    self.jobs.advance(60)
                    self.assertEqual(core.status.unsent, 0)
                    self.assertEqual(self.on_google(), expected)
                    self.assert_trash_is_right()
                self.assertEqual(self.scores_on_drive(), uploads)
                self.assertEqual(self.shown(self.started("另一台")), self.shown(core))

    def on_google(self) -> dict:
        """Google 上的譜庫目錄現在的每一列；列的先後 Google 自己排，不比。檔名是泠靈取的，樂章的子資料夾丟掉之後再要是
        另外建的，跟著改了沒有在 tests/test_catalog_renames.py。先建好的一首放過譜之後，資料夾建了就留著，也不比"""
        found = {sheet: {
            row_id: {key: value for key, value in _plain(row).items() if key not in ("file_name", "movement_folders")}
            for row_id, row in self.kept_on_google(sheet).items()
        } for sheet in CORE_SHEETS}
        blank = {row_id for row_id, row in self.kept_on_google(SHEET_PIECES).items() if row["title"] == "十面埋伏"}
        for row in found[SHEET_EDITIONS].values():
            if row["piece_id"] in blank:
                row.pop("drive_folder_id", None)
        return found

    def scores_on_drive(self) -> int:
        """Drive 上有幾份譜，連同垃圾桶裡的"""
        return sum(bool(file.md5) for file in self.google.drive.everything())


class TestSteps(EveryChange, CoreTestCase):
    """一步一步"""

    def test_nothing_to_undo_at_first(self):
        core = self.open()
        self.assertFalse(core.can_undo or core.can_redo)
        self.assertIsNone(core.undo())
        self.assertIsNone(core.redo())

    def test_it_says_where_the_change_was(self):
        core = self.open()
        piece, empty = self.started_with_pieces(core)
        core.rename_voice(piece.voices[2].part_id, "板胡")
        core.use_preset(empty.id, "", PRESET_SHEETS[1].voices)
        self.assertEqual(core.undo().spot, Spot(piece_id=empty.id))
        self.assertEqual(core.undo().spot, Spot(piece_id=piece.id, part_id=piece.voices[2].part_id))
        self.assertEqual(core.undo().spot, Spot(piece_id=empty.id))
        self.assertEqual(core.redo().spot, Spot(piece_id=empty.id))

    def test_changing_nothing_is_not_a_step(self):
        core = self.open()
        piece, _empty = self.started_with_pieces(core)
        turns = core.turns
        core.move_voice(piece.voices[2].part_id, piece.voices[1].part_id, "拉弦")
        core.rename_voice(piece.voices[0].part_id, "曲笛")
        core.set_section(piece.voices[0].part_id, "吹管")
        core.set_headcount(piece.voices[0].part_id, Headcount())
        self.assertEqual(core.turns, turns)

    def test_a_new_change_drops_what_could_be_redone(self):
        core = self.open()
        piece, _empty = self.started_with_pieces(core)
        core.rename_voice(piece.voices[0].part_id, "梆笛")
        core.undo()
        self.assertTrue(core.can_redo)
        core.rename_voice(piece.voices[0].part_id, "新笛")
        self.assertFalse(core.can_redo)
        core.undo()
        self.assertEqual(core.view.piece(piece.id).voices[0].name, "曲笛")

    def test_the_last_two_hundred_are_kept(self):
        core = self.open()
        piece, _empty = self.started_with_pieces(core)
        for number in range(STEPS_KEPT + 5):
            core.set_headcount(piece.voices[0].part_id, Headcount(number + 1))
        while core.undo():
            pass
        self.assertEqual(core.view.piece(piece.id).voices[0].headcount, Headcount(5))

    def test_a_deleted_score_comes_back_from_this_computer(self):
        """刪掉的譜檔留在這台電腦：之後匯入失敗、清掉沒用到的檔也不會動到它"""
        core = self.open()
        folder = self.folder("春江花月夜", "00-春江花月夜-總譜.pdf", "01-春江花月夜-曲笛.pdf")
        piece = self.imported(core, folder)
        content = self.content(core, piece.voices[0])
        core.remove_voice(piece.voices[0].part_id)
        broken = CatalogCore(self.catalog, FailingWrites(os.path.join(self.catalog, "catalog.json")), "zh_TW")
        with self.assertRaises(OSError):
            broken.import_piece(PieceImport("另一首", "", os.path.join(folder, "01-春江花月夜-曲笛.pdf"), ()))
        core = self.open()
        core.undo()
        self.assertEqual(self.content(core, core.view.piece(piece.id).voices[0]), content)
        core.undo()  # 整首拿掉之後，還可以重做的也算有用到
        broken = CatalogCore(self.catalog, FailingWrites(os.path.join(self.catalog, "catalog.json")), "zh_TW")
        with self.assertRaises(OSError):
            broken.import_piece(PieceImport("另一首", "", os.path.join(folder, "01-春江花月夜-曲笛.pdf"), ()))
        core = self.open()
        self.assertIn(piece.voices[0].md5, core._state.scores())
        core.redo()
        self.assertEqual(self.content(core, core.view.piece(piece.id).voices[0]), content)

    def test_an_undo_that_cannot_be_written_changes_nothing(self):
        core = self.open()
        piece, _empty = self.started_with_pieces(core)
        core.rename_voice(piece.voices[0].part_id, "梆笛")
        broken = CatalogCore(self.catalog, FailingWrites(os.path.join(self.catalog, "catalog.json")), "zh_TW")
        with self.assertRaises(OSError):
            broken.undo()
        self.assertEqual(broken.view.piece(piece.id).voices[0].name, "梆笛")
        self.assertTrue(broken.can_undo)


class TestRemovingMany(unittest.TestCase):
    """一次刪掉好幾件，每一件各記一步"""

    def test_each_is_the_same_as_comparing_it_alone(self):
        """整份只看一遍，跟一件一件拿刪掉前後比出來的一樣：先後、接在哪一列後面、同一處別的列排在哪裡"""
        for seed in range(60):
            with self.subTest(seed=seed):
                chance = random.Random(seed)
                rows = {sheet: {} for sheet in CORE_SHEETS}
                for sheet, count, owner in (
                    (SHEET_PIECES, 6, {}), (SHEET_EDITIONS, 9, {"piece_id": 6}), (SHEET_MOVEMENTS, 9, {"piece_id": 6}),
                    (SHEET_PARTS, 40, {"edition_id": 9, "movement_id": 9}), (SHEET_PERFORMANCES, 9, {"concert_id": 3, "piece_id": 8}),  # 有的指著已經不在的曲目
                ):
                    order = {SHEET_PERFORMANCES: "program_order", SHEET_MOVEMENTS: "sort_order", SHEET_PARTS: "sort_order"}.get(sheet)
                    for number in chance.sample(range(count), count):
                        cells = {key: str(chance.randrange(each)) for key, each in owner.items()}
                        cells.update({order: str(chance.randrange(5))} if order else {})
                        rows[sheet][str(number)] = {**dict.fromkeys(SHEET_HEADERS[sheet], ""), "id": str(number), **cells}
                places = [(sheet, row_id) for sheet in rows for row_id in rows[sheet]]
                groups = [set(chance.sample(places, chance.randrange(1, 12))) for _group in range(5)]
                alone = [
                    step_between(rows, {
                        sheet: {row_id: row for row_id, row in found.items() if (sheet, row_id) not in group} for sheet, found in rows.items()
                    }, Spot()) for group in groups
                ]
                self.assertEqual(steps_removing(rows, groups), alone)


class TestOneStep(EveryChange, CoreTestCase):
    """一次做好幾件算一步"""

    def setUp(self):
        super().setUp()
        self.core = self.open()

    def piece(self, title: str, *voices: str) -> str:
        """新增一首都缺譜的，回傳編號"""
        return self.core.import_piece(PieceImport(title, "", "", tuple(VoiceImport(voice, "") for voice in voices)))

    def parts(self, piece_id: str) -> list:
        """一首每個聲部的編號"""
        return [voice.part_id for voice in self.core.view.piece(piece_id).voices]

    def heads(self, piece_id: str) -> list:
        """一首每個聲部的人數"""
        return [voice.headcount.minimum for voice in self.core.view.piece(piece_id).voices]

    def test_a_step_like_an_earlier_one_is_not_mixed_up_with_it(self):
        piece = self.piece("望春風", "梆笛", "曲笛")
        first, second = self.parts(piece)
        self.core.set_headcount(first, Headcount(2))
        self.core.set_headcount(first, Headcount())
        with self.core.one_step():
            self.core.set_headcount(first, Headcount(2))
            self.core.set_headcount(second, Headcount(2))
        seen = [self.heads(piece)]
        for _time in range(3):
            self.core.undo()
            seen.append(self.heads(piece))
        self.assertEqual(seen, [[2, 2], [None, None], [2, None], [None, None]])

    def test_a_write_that_failed_half_way_does_not_split_it(self):
        piece = self.piece("望春風", "梆笛", "曲笛", "新笛")
        files = FailingWrites()
        self.core = self.open(files)
        first, second, third = self.parts(piece)
        with self.core.one_step():
            self.core.set_headcount(first, Headcount(2))
            files.block(os.path.join(self.catalog, "catalog.json"))
            with self.assertRaises(OSError):
                self.core.set_headcount(second, Headcount(2))
            files.unblock()
            self.core.set_headcount(third, Headcount(2))
        self.assertEqual(self.heads(piece), [2, None, 2])
        self.core.undo()
        self.assertEqual(self.heads(piece), [None, None, None])

    def test_putting_everything_back_leaves_no_step(self):
        piece = self.piece("望春風", "梆笛")
        with self.core.one_step():
            self.core.remove_voice(self.core.add_voice(piece, "", "二胡"))
        self.core.undo()
        self.assertEqual((self.core.view.pieces, self.core.can_undo), ((), False))

    def test_putting_everything_back_leaves_what_can_be_redone(self):
        """加了又刪、等於沒改：剛剛復原的還是可以重做；最後真的改了什麼才不行"""
        piece = self.piece("望春風", "梆笛")
        first = self.parts(piece)[0]
        self.core.set_headcount(first, Headcount(2))
        self.core.undo()
        with self.core.one_step():
            self.core.remove_voice(self.core.add_voice(piece, "", "二胡"))
            self.assertTrue(self.core.can_redo)
            self.core.remove_voice(self.core.add_voice(piece, "", "高胡"))
        self.core.redo()
        self.assertEqual(self.heads(piece), [2])
        self.core.undo()
        with self.core.one_step():
            self.core.remove_voice(self.core.add_voice(piece, "", "二胡"))
            self.core.rename_voice(first, "曲笛")
        self.assertFalse(self.core.can_redo)

    def test_what_someone_else_does_meanwhile_still_ends_what_can_be_redone(self):
        """背後加了又刪的時候，人在畫面上改了別的：剛剛復原的不能重做了；人自己復原的那一件可以"""
        for undone in (False, True):
            with self.subTest(undone=undone):
                self.setUp()
                piece = self.piece("望春風", "梆笛")
                first = self.parts(piece)[0]
                self.core.set_headcount(first, Headcount(2))
                self.core.undo()

                def by_hand():
                    """人改了名稱，也許馬上復原"""
                    self.core.rename_voice(first, "曲笛")
                    if undone:
                        self.core.undo()
                with self.core.one_step():
                    added = self.core.add_voice(piece, "", "二胡")
                    thread = threading.Thread(target=by_hand)
                    thread.start()
                    thread.join(10)
                    self.core.remove_voice(added)
                self.assertEqual(self.core.can_redo, undone)
                self.core.redo()
                voice = self.core.view.piece(piece).voices[0]
                self.assertEqual((voice.name, voice.headcount), ("曲笛", Headcount()))

    def test_rows_come_back_where_they_were_whatever_was_done_in_between(self):
        """一次做好幾件：刪掉、拿回來、整首刪掉又拿回來，中間還有先加又刪掉的；復原與重做的每一列連同先後都一模一樣"""
        def take_back(name: str):
            """把刪掉的一個拿回來"""
            self.core.take_back(next(entry.mark for entry in self.core.thrown if entry.name == name))
        ways = {
            "拿回來時前一列也不在了": lambda first, second: (
                remove(first, 1), remove(first, 0), take_back("曲笛"), take_back("梆笛"),
            ),
            "加了又刪掉的擋在中間": lambda first, second: (
                take_back("望春風"), remove(first, 1), remove(first, 1), remove(second, 0),
            ),
            "刪掉再拿回來兩次": lambda first, second: (
                remove(first, 2), self.core.remove_piece(first), take_back("望春風"), take_back("二胡"), remove(first, 0),
            ),
            "都放回原處": lambda first, second: (remove(first, 1), take_back("曲笛")),
        }

        def remove(piece_id: str, place: int):
            """刪掉現在的第幾個聲部"""
            self.core.remove_voice(self.parts(piece_id)[place])
        for name, act in ways.items():
            with self.subTest(name=name):
                self.setUp()
                first, second = self.piece("望春風", "梆笛", "曲笛", "二胡", "中胡"), self.piece("將進酒", "琵琶", "高胡")
                if name.startswith("加了"):
                    self.core.remove_piece(first)
                before = self.stored(self.catalog)
                with self.core.one_step():
                    act(first, second)
                after = self.stored(self.catalog)
                self.assertEqual(after == before, name == "都放回原處")
                if after == before:
                    continue
                for _time in range(2):
                    self.core = self.open()
                    self.assertTrue(self.core.undo().is_changed)
                    self.assertEqual(self.stored(self.catalog), before)
                    self.core = self.open()
                    self.assertTrue(self.core.redo().is_changed)
                    self.assertEqual(self.stored(self.catalog), after)

    def test_steps_that_follow_each_other_in_a_circle_can_still_be_joined(self):
        """刪掉、放回來、再刪掉之後，記著的「接在誰後面」可能繞一圈：不能一直找下去"""
        def gone(row_id: str, follows: str) -> RowChange:
            """刪掉的一個聲部"""
            return RowChange(SHEET_PARTS, row_id, {"id": row_id}, None, follows)
        first = Step(Spot(), (gone("a", "b"), gone("b", "a")))
        with time_limit("繞一圈", 10):
            both = joined(first, Step(Spot(), (gone("c", "a"),)))
        self.assertEqual({change.row_id for change in both.changes}, {"a", "b", "c"})

    def test_one_put_back_where_it_was_still_says_where_its_neighbour_goes(self):
        """一次做好幾件：後面的刪掉，前面那個刪掉又拿回來；復原後面的，兩個的順序不會對調"""
        piece = self.piece("望春風", "梆笛", "曲笛")
        before, (first, second) = self.stored(self.catalog), self.parts(piece)
        with self.core.one_step():
            self.core.remove_voice(second)
            self.core.remove_voice(first)
            self.core.take_back(self.core.thrown[0].mark)
        self.core.undo()
        self.assertEqual(self.stored(self.catalog), before)

    def test_neighbours_removed_together_come_back_in_order(self):
        """排序欄空白的舊資料照工作表的先後排"""
        for removed in ((1, 2), (2, 1), (0, 1, 2), (3, 1, 2)):
            with self.subTest(removed=removed):
                self.setUp()
                piece = self.piece("望春風", "梆笛", "曲笛", "二胡", "中胡")
                parts = self.parts(piece)

                def blank(edits):
                    """清掉排序欄"""
                    for row, record in numbered_records(edits.tables[SHEET_PARTS], SHEET_PARTS):
                        edits.set(SHEET_PARTS, row, "sort_order", "")
                self.core._change(blank)
                with self.core.one_step():
                    for place in removed:
                        self.core.remove_voice(parts[place])
                self.core.undo()
                self.assertEqual(self.parts(piece), parts)

    def test_what_someone_else_does_meanwhile_is_a_step_of_its_own(self):
        """背後匯入好幾首的時候人也在改：匯入的算一步，排在它開始的地方；還在做的時候復原不到它"""
        renamed, finished = threading.Event(), threading.Event()
        found, wrong = [], []

        def import_many():
            """在背後匯入兩首，中間等人改"""
            try:
                with self.core.one_step():
                    found.append(self.piece("望春風", "梆笛"))
                    finished.set()
                    renamed.wait(10)
                    found.append(self.piece("春天", "二胡"))
            except Exception as error:  # 執行緒裡的錯要在外面看得到
                wrong.append(error)
        before = self.piece("春江花月夜", "琵琶")
        thread = threading.Thread(target=import_many)
        thread.start()
        finished.wait(10)
        self.assertFalse(self.core.can_undo)
        self.assertIsNone(self.core.undo())
        self.core.rename_voice(self.parts(found[0])[0], "曲笛")
        self.assertTrue(self.core.can_undo)
        told = []
        self.core.subscribe_status(lambda: told.append(self.core.can_undo))
        self.core.undo()
        self.assertFalse(self.core.can_undo)
        self.core.redo()
        renamed.set()
        thread.join(10)
        self.assertEqual((wrong, told[-1]), ([], True))
        titles = lambda: [entry.title for entry in self.core.view.pieces]
        self.assertEqual(titles(), ["春江花月夜", "望春風", "春天"])
        self.core.undo()
        self.assertEqual((titles(), self.core.view.piece(found[0]).voices[0].name), (["春江花月夜", "望春風", "春天"], "梆笛"))
        self.assertEqual(self.core.undo().skipped, 0)
        self.assertEqual((titles(), self.core.view.pieces[0].id), (["春江花月夜"], before))


class TestOtherComputers(EveryChange, GoogleCoreTestCase):
    """改了之後別台電腦也改過：只復原自己改的"""

    def setUp(self):
        super().setUp()
        self.mine = self.started("我的")
        self.piece, self.empty = self.started_with_pieces(self.mine)
        self.jobs.advance(60)
        self.theirs = self.started("別台")
        self.names_at_first = self.names(self.mine)

    def synced(self):
        """兩台都送完、看過"""
        for _time in range(2):
            self.jobs.advance(60)
            for core in (self.mine, self.theirs):
                core.look()
        self.jobs.advance(60)
        self.assertEqual(self.shown(self.mine), self.shown(self.theirs))

    def names(self, core: CatalogCore) -> list:
        """「春江花月夜」的樂器表"""
        return [voice.name for voice in core.view.piece(self.piece.id).voices]

    def test_a_cell_changed_elsewhere_is_left_and_told(self):
        part_id = self.piece.voices[0].part_id
        with self.mine.one_step():
            self.mine.rename_voice(part_id, "梆笛")
            self.mine.set_headcount(part_id, Headcount(2))
        self.synced()
        self.theirs.rename_voice(part_id, "新笛")
        self.synced()
        done = self.mine.undo()
        self.assertEqual((done.skipped, done.is_changed), (1, True))
        self.synced()
        voice = self.theirs.view.piece(self.piece.id).voices[0]
        self.assertEqual((voice.name, voice.headcount), ("新笛", Headcount()))

    def test_a_piece_others_have_worked_on_is_not_taken_away(self):
        self.theirs.set_headcount(self.piece.voices[1].part_id, Headcount(3))
        self.theirs.add_voice(self.piece.id, "", "中胡")
        self.synced()
        seen = self.shown(self.mine)
        self.mine.undo()  # 「空的」沒有人動過，拿得掉
        self.assertEqual([entry[0] for entry in self.shown(self.mine) if entry[0] == "空的"], [])
        self.mine.redo()
        self.mine.undo()
        done = self.mine.undo()
        self.assertFalse(done.is_changed)
        self.assertEqual(done.skipped, 1)  # 整首算一處
        self.assertEqual(self.shown(self.mine), [entry for entry in seen if entry[0] != "空的"])

    def test_a_voice_added_elsewhere_stays_where_it_was_put(self):
        self.mine.move_voice(self.piece.voices[4].part_id, "", "")  # 大提琴到最前面
        self.synced()
        self.theirs.add_voice(self.piece.id, "", "中胡", self.piece.voices[3].part_id)
        self.synced()
        self.assertEqual(self.mine.undo().skipped, 0)
        self.assertEqual(self.names(self.mine), ["曲笛", "琵琶", "二胡 I", "二胡 II", "中胡", "大提琴", "低音提琴"])

    def test_neighbours_deleted_on_both_come_back_where_they_were(self):
        """一台刪掉「曲笛」，另一台接著刪掉它旁邊的「琵琶」，兩台先後復原：順序跟原本一樣，也不必問人"""
        flute, lute = (voice.part_id for voice in self.piece.voices[:2])
        for first, second in ((flute, lute), (lute, flute)):
            for mine_first in (True, False):
                with self.subTest(first=first == flute, mine_first=mine_first):
                    self.theirs.remove_voice(first)
                    self.synced()
                    self.mine.remove_voice(second)
                    self.synced()
                    for core in (self.mine, self.theirs) if mine_first else (self.theirs, self.mine):
                        core.undo()
                        self.synced()
                    self.assertEqual(self.names(self.mine), self.names_at_first)
                    self.assertEqual([core.elsewhere.to_choose for core in (self.mine, self.theirs)], [(), ()])

    def test_both_add_a_voice_and_the_answer_never_comes(self):
        """兩台同時各加一個聲部：送的時候順便重排了別台剛加的，沒收到回應也不能把它當成自己刪掉的"""
        for lost in range(1, 6):
            with self.subTest(lost=lost):
                self.setUp()
                self.theirs.add_voice(self.piece.id, "", "中胡", self.piece.voices[3].part_id)
                self.jobs.advance(30)
                self.mine.add_voice(self.piece.id, "", "板胡", self.piece.voices[3].part_id)
                self.google.fail_at(self.google.requests + lost, CatalogErrorKind.OFFLINE, applied=True)
                self.jobs.advance(60)
                self.synced()
                self.assertEqual((self.mine.status.to_choose, self.theirs.status.to_choose), (0, 0))
                self.assertEqual(sorted(self.names(self.mine)), sorted((*self.names_at_first, "中胡", "板胡")))

    def both_choose_a_section(self) -> str:
        """兩台同時替大提琴選組，加的是樂器對照的同一列：別台選國樂的拉弦，已經送完；這台選西樂的鍵盤，還沒送

        Returns:
            這台的那一首西樂的編號
        """
        self.setUp()
        western = self.mine.import_piece(PieceImport("四重奏", "", "", (VoiceImport("小提琴", ""), VoiceImport("大提琴", ""))))
        self.synced()
        self.theirs.set_section(self.cello(self.theirs, self.piece.id).part_id, "拉弦")
        self.jobs.advance(30)
        self.mine.set_section(self.cello(self.mine, western).part_id, "鍵盤")
        return western

    def each_lost_answer(self):
        """這台送的時候每一個請求都可能沒有回應，有的其實寫進去了：（這台的那一首西樂，是哪一種）"""
        for lost, applied in itertools.product(range(1, 6), (True, False)):
            western = self.both_choose_a_section()
            self.google.fail_at(self.google.requests + lost, CatalogErrorKind.OFFLINE, applied=applied)
            self.jobs.advance(4)
            yield western, {"lost": lost, "applied": applied}

    def assert_sections(self, western: str, expected: str):
        """兩台都送完、看過之後：別台選的還在，西樂的是 expected，沒有要人選的"""
        self.synced()
        for core in (self.mine, self.theirs):
            sections = [self.cello(core, piece_id).section for piece_id in (self.piece.id, western)]
            self.assertEqual(sections, ["拉弦", expected])
            self.assertEqual((core.status.unsent, core.status.to_choose), (0, 0))

    def test_undoing_a_section_whose_answer_never_came_really_undoes_it(self):
        """馬上復原：這台的收回去，別台的留著，不會看起來復原了、過一會又跑回來"""
        for western, how in self.each_lost_answer():
            with self.subTest(**how):
                skipped = self.mine.undo().skipped
                self.assert_sections(western, "鍵盤" if skipped else "弦樂")  # 送完了、看過別台的才說有幾處沒有動
                self.mine.redo()
                self.assert_sections(western, "鍵盤")

    def test_choosing_another_section_when_the_answer_never_came_asks_nobody(self):
        """馬上又改選別的：Google 上的是自己寫的，不當成別人改的來問"""
        for western, how in self.each_lost_answer():
            with self.subTest(**how):
                self.mine.set_section(self.cello(self.mine, western).part_id, "打擊")
                self.assert_sections(western, "打擊")

    def test_undoing_a_section_while_it_is_being_sent_really_undoes_it(self):
        for number in range(1, 4):
            with self.subTest(number=number):
                western = self.both_choose_a_section()
                self.google.before_request(self.google.requests + number, self.mine.undo)
                self.jobs.advance(4)
                self.assert_sections(western, "弦樂")

    def cello(self, core: CatalogCore, piece_id: str):
        """一首的大提琴"""
        return next(voice for voice in core.view.piece(piece_id).voices if voice.name == "大提琴")

    def test_a_voice_removed_elsewhere_does_not_come_back_by_undoing_its_name(self):
        self.mine.rename_voice(self.piece.voices[0].part_id, "梆笛")
        self.synced()
        self.theirs.remove_voice(self.piece.voices[0].part_id)
        self.synced()
        done = self.mine.undo()
        self.assertEqual((done.skipped, done.is_changed), (1, False))
        self.assertEqual(self.names(self.mine), ["琵琶", "二胡 I", "二胡 II", "大提琴", "低音提琴"])

    def test_an_import_whose_composer_turned_out_to_be_shared_can_still_be_taken_back(self):
        """兩台都離線匯入同一位作曲家的曲目，送出去時併成一位；那不是別台改的，復原照樣拿得掉"""
        self.mine.import_piece(PieceImport("春天組曲", "顧冠仁", "", ()))
        self.theirs.import_piece(PieceImport("夏天組曲", "顧冠仁", "", ()))
        self.synced()
        self.synced()
        turned = [core.undo() for core in (self.theirs, self.mine)]
        self.assertEqual([(done.skipped, done.is_changed) for done in turned], [(0, True), (0, True)])
        self.synced()
        self.assertEqual({entry[0] for entry in self.shown(self.mine)} & {"春天組曲", "夏天組曲"}, set())
        self.mine.redo()
        self.assertEqual([entry[1] for entry in self.shown(self.mine) if entry[0] == "春天組曲"], ["顧冠仁"])

    def test_what_can_be_redone_follows_a_composer_found_to_be_shared_meanwhile(self):
        """加了又刪的那一步做到一半時，作曲家跟別台的併成一位：放回去的重做認得併好的那一位"""
        self.mine.import_piece(PieceImport("春天組曲", "顧冠仁", "", ()))
        self.mine.import_piece(PieceImport("秋天組曲", "顧冠仁", "", ()))
        self.mine.undo()
        self.theirs.import_piece(PieceImport("夏天組曲", "顧冠仁", "", ()))
        self.theirs.send_now()
        with self.mine.one_step():
            added = self.mine.add_voice(self.empty.id, "", "二胡")
            self.synced()
            self.mine.remove_voice(added)
        self.assertEqual(self.mine.redo().skipped, 0)
        self.assertEqual([entry[1] for entry in self.shown(self.mine) if entry[0] == "秋天組曲"], ["顧冠仁"])
        self.synced()
        self.assertEqual([row["name"] for row in self.rows_of(SHEET_COMPOSERS)].count("顧冠仁"), 1)

    def test_a_composer_gone_meanwhile_is_told(self):
        """重做回來的曲目用到的作曲家別台已經拿掉：不留下找不到人的編號，也不默默變空白"""
        theirs = self.theirs.import_piece(PieceImport("夏天組曲", "顧冠仁", "", ()))
        self.synced()
        mine = self.mine.import_piece(PieceImport("春天組曲", "顧冠仁", "", ()))
        self.synced()
        self.mine.undo()
        self.synced()
        self.theirs.undo()
        self.synced()
        self.assertIsNone(self.mine.view.piece(theirs))
        done = self.mine.redo()
        self.assertEqual((done.skipped, done.is_changed, self.mine.view.piece(mine).composer), (1, True, ""))
        self.synced()
        self.assertEqual(self.row_of(SHEET_PIECES, title="春天組曲")["composer_id"], "")

    def test_a_voice_whose_piece_or_movement_is_gone_does_not_come_back(self):
        for sheet in (SHEET_EDITIONS, SHEET_MOVEMENTS):
            with self.subTest(sheet=sheet):
                self.setUp()
                movement = self.mine._change(lambda edits: edits.add(SHEET_MOVEMENTS, {"piece_id": self.empty.id, "name": "水鄉綠野"}))
                part_id = self.mine.add_voice(self.empty.id, movement, "二胡")
                self.mine.remove_voice(part_id)
                self.synced()
                gone = movement if sheet == SHEET_MOVEMENTS else self.row_of(SHEET_EDITIONS, piece_id=self.empty.id)["id"]

                def remove(edits):
                    """別台電腦刪掉樂章或版本"""
                    edits.delete(sheet, next(row for row, record in numbered_records(edits.tables[sheet], sheet) if record["id"] == gone))
                self.theirs._change(remove)
                self.synced()
                done = self.mine.undo()
                self.assertEqual((done.skipped, done.is_changed), (1, False))
                self.synced()
                self.assertFalse([row for row in self.rows_of(SHEET_PARTS) if row["id"] == part_id])

    def test_a_duration_written_long_ago_comes_back_with_its_piece(self):
        """舊的時長列只寫版本，沒有曲目編號"""
        edition = self.row_of(SHEET_EDITIONS, piece_id=self.empty.id)["id"]
        self.mine._change(lambda edits: edits.add(SHEET_DURATIONS, {"edition_id": edition, "seconds": "270"}))
        self.assertEqual((self.mine.undo().is_changed, self.mine.redo().skipped), (True, 0))
        self.synced()
        self.assertEqual(self.row_of(SHEET_DURATIONS, edition_id=edition)["seconds"], "270")

        def remove(edits):
            """刪掉整首，連同它的時長"""
            for sheet, key, value in (
                (SHEET_DURATIONS, "edition_id", edition), (SHEET_PARTS, "edition_id", edition), (SHEET_EDITIONS, "id", edition),
                (SHEET_PIECES, "id", self.empty.id),
            ):
                for row, record in numbered_records(edits.tables[sheet], sheet):
                    if record[key] == value:
                        edits.delete(sheet, row)
        self.mine._change(remove)
        self.assertEqual(self.mine.undo().skipped, 0)
        self.synced()
        self.assertEqual(self.row_of(SHEET_DURATIONS, edition_id=edition)["seconds"], "270")

    def test_the_same_instrument_put_in_a_section_offline_on_both_is_one_instrument(self):
        for core in (self.mine, self.theirs):
            core.set_section(self.piece.voices[4].part_id, "拉弦")
        self.synced()
        self.assertEqual([row["stored_name"] for row in self.rows_of(SHEET_INSTRUMENTS)], ["大提琴"])


class TestAtRandom(EveryChange, GoogleCoreTestCase):
    """兩台電腦各改各的一首，亂改、亂復原與重做、關掉再開，請求隨時失敗；先後由編號決定，失敗了可以重來"""

    ROUNDS, STEPS = 25, 50

    def test_undoing_everything_goes_back_to_the_start(self):
        for seed in range(self.ROUNDS):
            with self.subTest(seed=seed):
                self.setUp()
                self.go_wild(random.Random(seed))

    def go_wild(self, chance: random.Random):
        """亂做一輪，送完，再把自己做的全部復原、再送完"""
        cores, pieces, starts = {}, {}, {}
        for name in ("甲", "乙"):
            cores[name] = self.started(name)
            voices = tuple(VoiceImport(voice, "") for voice in ("梆笛", "琵琶", "口白" if name == "甲" else "旁白", "高胡", "二胡", "大提琴"))
            pieces[name] = cores[name].import_piece(PieceImport(f"{name}的", "", "", voices))
            self.jobs.advance(30)
        for name, core in cores.items():
            core.start()
            self.jobs.advance(30)
            starts[name] = self.seen(core, pieces[name])
        depth = dict.fromkeys(cores, 0)
        for _step in range(self.STEPS):
            name = chance.choice(("甲", "乙"))
            core, roll = cores[name], chance.random()
            if roll < 0.45:
                turns = core.turns
                self.change(core, pieces[name], chance, "口白" if name == "甲" else "旁白")
                depth[name] += core.turns - turns
            elif roll < 0.65 and depth[name]:
                core.undo()
                depth[name] -= 1
            elif roll < 0.75 and core.redo():
                depth[name] += 1
            elif roll < 0.8:
                core.stop()
                cores[name] = self.computer(name)
                cores[name].start()
            else:
                self.jobs.advance(chance.choice((0.5, 3, 12)))
            if chance.random() < 0.2:
                self.google.fail_at(self.google.requests + chance.randint(1, 4), CatalogErrorKind.OFFLINE, applied=chance.random() < 0.5)
        self.google.stop_failing()
        self.settle(cores)
        for name, core in cores.items():
            for _time in range(depth[name]):
                self.assertEqual(core.undo().skipped, 0)
        self.settle(cores)
        for name in cores:
            for core in cores.values():
                self.assertEqual(self.seen(core, pieces[name]), starts[name])

    def change(self, core: CatalogCore, piece_id: str, chance: random.Random, unset: str):
        """隨便改一次自己那一首；換組的只有自己才有的樂器"""
        voices = core.view.piece(piece_id).voices
        voice = chance.choice(voices) if voices else None
        kind = chance.choice(("add", "rename", "headcount", "remove", "move", "section"))
        if voice is None or kind == "add":
            core.add_voice(piece_id, "", chance.choice(("中胡", "笙", "柳琴", "三弦")), voice.part_id if voice else "")
        elif kind == "rename":
            core.rename_voice(voice.part_id, chance.choice(("新笛", "中阮", "板胡")))
        elif kind == "headcount":
            core.set_headcount(voice.part_id, Headcount(chance.randint(1, 9)))
        elif kind == "remove" and len(voices) > 3:
            core.remove_voice(voice.part_id)
        elif kind == "move":
            core.move_voice(voice.part_id, chance.choice(("", *(each.part_id for each in voices))), voice.section)
        else:
            mine = next((each for each in voices if each.name == unset), None)
            if mine:
                core.set_section(mine.part_id, chance.choice(("打擊", "彈撥", "低音")))

    def settle(self, cores: dict):
        """兩台都送完，也看過另一台送的"""
        for _again in range(2):
            for core in cores.values():
                core.start()
            self.jobs.advance(120)
        for core in cores.values():
            self.assertEqual((core.status.unsent, core.status.to_choose), (0, 0))
        self.assertEqual(*({entry[0]: entry for entry in self.shown(core)} for core in cores.values()))

    def seen(self, core: CatalogCore, piece_id: str) -> list:
        """一首的樂器表"""
        return [(voice.part_id, voice.name, voice.section, voice.headcount) for voice in core.view.piece(piece_id).voices]


if __name__ == "__main__":
    unittest.main()
