# -*- coding: utf-8 -*-
"""
一台電腦亂改、一次做好幾件、復原、重做、關掉再開、寫不進去：每復原一步都要回到那一步之前的樣子，一列一格都一樣

對照的是自己記的一串：每做一步就把存在這台電腦上的整份內容記下來。每一輪的先後由編號決定，失敗的那一輪以同一個編號重來。
平常只跑 ROUNDS 輪；改了復原的規則之後在本機多跑一些：

    python tests/test_catalog_undo_random.py 0 1000

加了新的操作：在 ACTIONS 加一行。兩台電腦的亂數測試在 tests/test_catalog_undo.py 的 TestAtRandom。
"""
import hashlib
import json
import os
import random
import sys
import unittest
from dataclasses import replace
from typing import List, Sequence

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.catalog_constants import SHEET_EDITIONS, SHEET_LOANS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PIECES
from core.catalog_import import PieceImport, VoiceImport
from core.catalog_namesakes import Answer, Asks, Choice, Wanted, Way
from core.catalog_state import unpacked
from core.catalog_steps import RowChange
from core.catalog_taken_items import TakenItem
from core.constants import LOCALE_EN, LOCALE_ZH_TW, OrchestraType
from core.instrument_edits import BadName, InstrumentField
from core.loans import given_from
from core.models import Headcount
from core.movement_guess import movement_from
from core.piece_edits import BadInfo
from core.piece_info import InfoField
from core.preset_sheets import PRESET_SHEETS
from core.score_moves import copied_sheet, movable, planned_moves
from core.score_turns import TURN_LEFT, TURN_RIGHT
from services.catalog_core import CatalogCore
from services.handover import Handover
from services.pdf_service import turned_pdf
from tests.catalog_core_case import CoreTestCase, add_places
from tests.failing_writes import FailingWrites
from tests.random_cuts import RandomCuts
from tests.random_rounds import Stuck, run_rounds, time_limit
from tests.synthetic_pdfs import numbered_pdf

# 跑幾輪（第 0 輪起），一輪幾步
ROUNDS, STEPS = 25, 60
VOICES = (
    "二胡 I", "二胡 II", "二胡", "高胡", "梆笛", "口白", "木魚", "大提琴", "小提琴", "長笛", "新笛 I、II", "新笛", "揚琴（線譜）", "揚琴",
    "Violoncello", "擊樂 I", "擊樂 II", "高嗩1", "中嗩", "傳統中嗩", "賽洛 2",
)
# 樂器的名稱與寫法：能用的、已經有的、不能用的
INSTRUMENT_WORDS = ("南胡", "二胡", "Er-hu", "Cello", "賽洛、CELLO", "高嗩、二胡", "口白、木魚", "", "二胡 I", "Narrator")
FORMATS = ("{序號}-{曲名}-{聲部}", "{序號}-{聲部}", "{曲名} {樂章} {聲部}")
BORROWERS = ("某某高中國樂社", "某某大學國樂社", "校友團")
HEADCOUNTS = (Headcount(), Headcount(2), Headcount(1, 3), Headcount(2, None, True), Headcount(0, 1))


class Turn:
    """做一次隨便什麼：哪一個譜庫、哪一首、哪一列都由亂數挑"""

    def __init__(self, core: CatalogCore, chance: random.Random, number: int, outside: str, combined: Sequence[str], cuts: RandomCuts):
        """
        Args:
            core: 譜庫
            chance: 亂數
            number: 這一輪的第幾件，新的曲名用
            outside: 使用者放譜的資料夾
            combined: 匯入時可以一起放進去的合併譜
            cuts: 亂切用的
        """
        self.core, self.chance, self.number, self.outside, self.combined, self.cuts = core, chance, number, outside, combined, cuts
        pieces = core.view.pieces
        self.piece = core.view.piece(chance.choice(pieces).id) if pieces else None
        self.voice = chance.choice(self.piece.voices) if self.piece and self.piece.voices else None
        concerts = core.view.concerts.entries
        self.concert = core.view.concerts.concert(chance.choice(concerts).id) if concerts else None
        self.played = chance.choice(self.concert.rows) if self.concert and self.concert.rows else None

    def any_voice(self) -> str:
        """這一首的哪一個聲部，或哪個都不是"""
        return self.chance.choice(("", *(voice.part_id for voice in self.piece.voices)))

    def any_score(self) -> str:
        """使用者電腦上的一份譜；只有幾種內容，常常跟別的聲部一樣，偶爾就是合併譜那一份"""
        if self.chance.random() < 0.1:
            return self.chance.choice(self.combined)
        number = self.chance.randint(1, 8)
        path = os.path.join(self.outside, f"{number}.pdf")
        return path if os.path.exists(path) else numbered_pdf(path, os.path.basename(path), pages=1 + number % 3)

    def press(self) -> None:
        """隨便轉一份的幾頁，按一兩下，還沒存；沒有譜時不做"""
        rows = [row for row in (self.piece.score, *self.piece.combined, *self.piece.voices) if row.has_score]
        if rows:
            row = self.chance.choice(rows)
            pages = range(self.core.pages_of(row.md5))
            for _time in range(self.chance.randint(1, 3)):
                picked = pages if self.chance.random() < 0.3 else [self.chance.choice(pages)]
                self.core.rotating.turn(row.part_id, row.md5, picked, self.chance.choice((TURN_LEFT, TURN_RIGHT)))

    def rotate(self) -> None:
        """轉一份，存好"""
        self.core.rotating.save()
        self.press()
        self.core.rotating.save()

    def compress(self) -> None:
        """換成壓縮過的；轉到一半的先存好才壓縮，缺譜的沒有東西可以壓縮"""
        self.core.rotating.save()
        voice = next(each for each in self.core.view.piece(self.piece.id).voices if each.part_id == self.voice.part_id)
        if voice.has_score:
            self.core.use_compressed(voice.part_id, voice.md5, self.any_score())

    def remove_loan(self) -> None:
        """刪掉哪一筆外借，曲目已經不在的也是"""
        found = list(self.core.view.rows[SHEET_LOANS])
        if found:
            self.core.remove_loan(self.chance.choice(found))

    def export_to_somebody(self) -> None:
        """匯出幾份給別團"""
        Handover(self.core).give(self.chance.choice(BORROWERS), list(given_from(self.core.view, [
            part_id for part_id, row in self.core.view.rows[SHEET_PARTS].items() if row["md5"] and self.chance.random() < 0.3
        ]).values()))

    def set_info(self) -> None:
        """改曲目資訊的一欄；改不行的不算"""
        place = self.chance.choice(self.piece.places or (None,))
        edition = self.chance.choice(self.piece.all_editions)
        field = self.chance.choice(tuple(InfoField))
        text = self.chance.choice({
            InfoField.TITLE: ("春天", "四季", f"第 {self.number} 首"), InfoField.NUMBER: ("", "1", "二", "III", "第四樂章"),
            InfoField.MOVEMENT: ("", "水鄉綠野", "杜鵑花開"), InfoField.COMPOSER: ("", "顧冠仁", "盧亮輝", "彭修文"),
            InfoField.DURATION: ("", "3", "12.5", "8:20"),
        }.get(field, ("", "甲", "乙")))
        try:
            self.core.set_info(self.piece.id, place.id if place else "", edition.id, field, text)
        except BadInfo:
            pass

    def import_piece(self) -> None:
        """匯入一首；有的再加上第二個版本與兩個樂章，復原時算一步"""
        voices = tuple(
            VoiceImport(self.chance.choice(VOICES), self.any_score() if self.chance.random() < 0.5 else "")
            for _voice in range(self.chance.randint(0, 6))
        )
        with self.core.one_step():
            piece_id = self.core.import_piece(
                PieceImport(
                    f"第 {self.number} 首", self.chance.choice(("", "顧冠仁", "盧亮輝")), "", voices,
                    tuple(path for path in self.combined if self.chance.random() < 0.5),
                ),
            )
            if self.chance.random() < 0.4:
                self.core._change(lambda edits: add_places(edits, piece_id))

    def any_import(self, title: str, movements: Sequence[str]) -> List[PieceImport]:
        """要放進來的一首，或同一套的幾個樂章；有的聲部缺譜，有的重名"""
        return [PieceImport(
            title, "", self.any_score() if self.chance.random() < 0.4 else "", tuple(
                VoiceImport(self.chance.choice(VOICES), self.any_score() if self.chance.random() < 0.8 else "")
                for _voice in range(self.chance.randint(1, 5))
            ), movement=movement_from(movement) if movement else None,
        ) for movement in movements]

    def import_pieces(self) -> None:
        """匯入譜庫已經有的一首，照隨便選的放；有時候是一整套樂章，有時候是新的一套"""
        movements = self.chance.choice((("",), ("第一樂章",), ("春雨", "第三樂章"), ("", "水鄉綠野", "春", "夏")))
        title = self.piece.title if self.piece and self.chance.random() < 0.8 else f"第 {self.number} 首"
        suite = self.any_import(title, movements)
        find, choices = self.core.view.question, [Choice(), Choice(way=Way.EDITION, name=f"{self.number} 版", old_name=f"{self.number} 舊版")]
        choices += [Choice(way=Way.REPLACE, edition_id=edition.id) for each in find(Wanted(title)).pieces for edition in each.editions]
        if self.chance.random() < 0.2:
            choices = [Choice(way=Way.NAMESAKE)]
            suite = [replace(each, arranger=f"編曲 {self.number}") for each in suite]
        asked = find(Wanted(title, "", suite[0].arranger), self.chance.choice(choices))
        if asked.answer is None and asked.asks is not Asks.NOTHING:
            return  # 還沒選，畫面上按不下去
        self.core.import_pieces([[replace(each, answer=asked.answer) for each in suite]])

    def import_each(self) -> None:
        """搬舊的譜庫：一次好幾首，有的同名、有的是整套、有的讀不到、有的選好的版本已經不在；放得進去的算一步"""
        suites = []
        for number in range(self.chance.randint(1, 4)):
            kind, title = self.chance.random(), f"搬 {self.number}-{self.chance.choice((number, 0))}"
            suite = self.any_import(title, ("春", "夏") if kind < 0.2 else ("",))
            if kind > 0.8:
                suite[-1] = replace(suite[-1], voices=(*suite[-1].voices, VoiceImport("笛", os.path.join(self.outside, "不在.pdf"))))
            elif kind > 0.6 and self.piece:
                way = self.chance.choice((Way.REPLACE, Way.FILL, Way.EDITION))
                suite = [replace(each, title=self.piece.title, answer=Answer(way, self.piece.id, "gone")) for each in suite]
            suites.append(suite)
        self.core.import_each(suites, passed=("0" * 32,))

    def settle_twin(self) -> None:
        """別台也加了同名的一首，照隨便選的放好；另一首還沒有譜時直接放進去"""
        with self.core.one_step():
            twin = self.core._change(lambda edits: edits.add(SHEET_PIECES, {"title": self.piece.title, "notes": "兩台都寫了"}))
            edition = self.core._change(lambda edits: edits.add(SHEET_EDITIONS, {"piece_id": twin}))
            part = {"edition_id": edition, "instrument_name": self.chance.choice(VOICES), "sort_order": "1", "headcount_min": "3"}
            self.core._change(lambda edits: edits.add(SHEET_PARTS, part))
            self.core.put_score(twin, "", "", self.any_score())
            wanted = Wanted(self.piece.title, itself=twin)
            pieces = self.core.view.question(wanted).pieces
            one = self.chance.choice([each for each in pieces if each.piece.id != twin])
            asked = self.core.view.question(wanted, self.chance.choice((
                Choice(one.piece.id, Way.REPLACE, one.active), Choice(one.piece.id, Way.EDITION, "", f"{self.number} 版", f"{self.number} 舊版"),
                Choice(one.piece.id, Way.KEEP, one.active),
            )))
            answer = asked.answer or Answer(Way.NAMESAKE)
            picks = {each.place: self.chance.random() < 0.5 for each in self.core.twin_differences(twin, answer)}
            self.core.settle_twin(twin, answer, arranger=f"編曲 {self.number}", picks=picks)

    def any_picks(self) -> list:
        """從譜庫隨便挑：整首，或這一首的幾個樂章"""
        entry = next(piece for piece in self.core.view.pieces if piece.id == self.piece.id)
        movements = [(entry.id, each.id) for each in entry.movements]
        return self.chance.sample(movements, self.chance.randint(1, len(movements))) if movements else [(entry.id, "")]

    def any_block(self) -> tuple:
        """曲目單的一整項，或單一列"""
        return self.concert.item_of(self.played.id).ids if self.chance.random() < 0.5 else (self.played.id,)

    def any_row(self) -> str:
        """同一場的哪一列，或最前面"""
        return self.chance.choice(("", *(row.id for row in self.concert.rows)))

    def set_stage_headcount(self) -> None:
        """改一首在一場的一個聲部，或回到沿用樂譜的"""
        voices = self.core.view.concerts.stage(self.played.id).voices if self.played else ()
        if voices:
            count = self.chance.choice((None, Headcount(0), *HEADCOUNTS))
            self.core.set_stage_headcount(self.played.id, self.chance.choice(voices).part_id, count)

    def set_instrument(self) -> None:
        """改一種樂器的全名、英文，或譜上的寫法；不能用的當成沒有改"""
        field = self.chance.choice(list(InstrumentField))
        text = self.chance.choice(INSTRUMENT_WORDS)
        try:
            self.core.set_instrument(self.any_instrument(), field, text)
        except BadName:
            pass

    def any_instrument(self) -> str:
        """設定裡列出來的一種樂器（編號）"""
        listed = [entry.id for group in self.core.view.instruments for entry in group.entries]
        return self.chance.choice(listed or [self.core.view.book.instrument_of("二胡")])

    def move_scores(self) -> None:
        """把這一首一處的幾份譜，連同合併譜，移到隨便哪一處；離開那一份，轉到一半的就先存好"""
        self.core.rotating.save()
        view = self.core.view
        places = [each.place for entry in view.pieces for each in entry.places]
        here = [place for place in places if place.piece_id == self.piece.id and movable(view.at(place))]
        if here and len(places) > 1:
            source = self.chance.choice(here)
            target = self.chance.choice([place for place in places if place != source])
            rows = [row.part_id for row in movable(view.at(source))]
            plan = planned_moves(view.at(source), view.at(target), self.chance.sample(rows, self.chance.randint(1, len(rows))), view.book)
            self.core.move_scores(source, target, plan)

    def copy_sheet(self) -> None:
        """抄這一首的樂器表到一處還沒有的；都有了時先建一首，算一步"""
        with self.core.one_step():
            empty = [each.place for entry in self.core.view.pieces for each in entry.places if not each.voices]
            if not empty:
                piece_id = self.core.create_piece(f"第 {self.number} 首")
                empty = [each.place for entry in self.core.view.pieces for each in entry.places if entry.id == piece_id]
            self.core.copy_sheet(self.piece.place, self.chance.choice(empty), copied_sheet(self.piece))

    def remove_one_of(self, sheet: str, remove) -> None:
        """刪掉這一首的一個版本或樂章；只有一個版本時不刪"""
        found = [row_id for row_id, row in self.core._state.rows[sheet].items() if row["piece_id"] == self.piece.id]
        if len(found) > (sheet == SHEET_EDITIONS):
            remove(self.chance.choice(found))

    def any_section(self) -> str:
        """這種樂團的哪個聲部組，或未設定"""
        return self.chance.choice(("", *self.piece.sections, self.voice.section))


# 每一種改動；沒有曲目、沒有聲部時改成匯入、新增
ACTIONS = {
    "import_piece": lambda turn: turn.import_piece(),
    "import_pieces": lambda turn: turn.import_pieces(),
    "import_each": lambda turn: turn.import_each(),
    "settle_twin": lambda turn: turn.settle_twin(),
    "create_piece": lambda turn: turn.core.create_piece(f"第 {turn.number} 首", turn.chance.choice(("", "顧冠仁"))),
    "add_voice": lambda turn: turn.core.add_voice(turn.piece.id, "", turn.chance.choice(VOICES), turn.any_voice()),
    "use_preset": lambda turn: turn.core.use_preset(turn.piece.id, "", turn.chance.choice(PRESET_SHEETS).voices),
    "rename_voice": lambda turn: turn.core.rename_voice(turn.voice.part_id, turn.chance.choice(VOICES)),
    "set_headcount": lambda turn: turn.core.set_headcount(turn.voice.part_id, turn.chance.choice(HEADCOUNTS)),
    "remove_voice": lambda turn: turn.core.remove_voice(turn.voice.part_id),
    "move_voice": lambda turn: turn.core.move_voice(turn.voice.part_id, turn.any_voice(), turn.any_section()),
    "set_section": lambda turn: turn.core.set_section(turn.voice.part_id, turn.chance.choice(turn.piece.sections)),
    "set_info": lambda turn: turn.set_info(),
    "set_file_format": lambda turn: turn.core.set_file_format(turn.chance.choice(FORMATS)),
    "set_voice_language": lambda turn: turn.core.set_voice_language(turn.chance.choice((LOCALE_ZH_TW, LOCALE_EN))),
    "set_instrument": lambda turn: turn.set_instrument(),
    "set_instrument_section": lambda turn: turn.core.set_instrument_section(
        turn.any_instrument(), turn.chance.choice(list(OrchestraType)), turn.chance.choice(("吹管", "低音", "弦樂", "其他"))),
    "put_back": lambda turn: turn.core.put_back(TakenItem("", turn.piece.id, "", "", changes=(RowChange(
        SHEET_PARTS, turn.voice.part_id, {"instrument_name": turn.chance.choice(VOICES)}, {"instrument_name": turn.voice.name},
    ),))),
    "take_cut": lambda turn: turn.cuts.cut_somehow(turn.core, turn.chance.choice(
        [row.part_id for row in (*turn.piece.combined, *turn.piece.combined, *turn.piece.voices)])),
    "put_score": lambda turn: turn.core.put_score(
        turn.piece.id, "", turn.chance.choice((turn.piece.score, turn.voice)).part_id, turn.any_score()),
    "swap_scores": lambda turn: turn.core.swap_scores(turn.voice.part_id, turn.chance.choice(turn.piece.voices).part_id),
    "rotating": lambda turn: turn.rotate(),
    "use_compressed": lambda turn: turn.compress(),
    "move_scores": lambda turn: turn.move_scores(),
    "copy_sheet": lambda turn: turn.copy_sheet(),
    "drop_score": lambda turn: turn.core.drop_score(turn.voice.part_id),
    "remove_piece": lambda turn: turn.core.remove_piece(turn.piece.id),
    "remove_edition": lambda turn: turn.remove_one_of(SHEET_EDITIONS, turn.core.remove_edition),
    "remove_movement": lambda turn: turn.remove_one_of(SHEET_MOVEMENTS, turn.core.remove_movement),
    "take_back": lambda turn: turn.core.take_back(turn.chance.choice(turn.core.thrown).mark) if turn.core.thrown else None,
    "add_concert": lambda turn: turn.core.add_concert(turn.chance.choice(("", f"第 {turn.number} 場")), "2027-07-17", "中山堂"),
    "set_concert": lambda turn: turn.concert and turn.core.set_concert(turn.concert.entry.id, name=f"改名 {turn.number}", date="2027-07-18"),
    "remove_concert": lambda turn: turn.concert and turn.core.remove_concert(turn.concert.entry.id),
    "add_to_program": lambda turn: turn.concert and turn.core.add_to_program(turn.concert.entry.id, turn.any_picks()),
    "move_in_program": lambda turn: turn.played and turn.core.move_in_program(turn.any_block(), turn.any_row()),
    "remove_from_program": lambda turn: turn.played and turn.core.remove_from_program(turn.any_block()),
    "set_credits": lambda turn: turn.played and turn.core.set_credits(
        turn.played.id, **{turn.chance.choice(("conductor", "soloist")): turn.chance.choice(("", "客席指揮", "學生指揮"))}),
    "set_stage_headcount": lambda turn: turn.set_stage_headcount(),
    "set_not_for_loan": lambda turn: turn.core.set_not_for_loan(turn.piece.id, turn.piece.edition_id, turn.chance.random() < 0.6),
    "lend": lambda turn: turn.piece.not_for_loan or turn.core.lend(
        turn.piece.id, turn.piece.edition_id, turn.chance.choice(BORROWERS), turn.chance.choice(("", "2025-09-03", "2026-12-12")), "總譜"),
    "remove_loan": lambda turn: turn.remove_loan(),
    "record_given": lambda turn: turn.export_to_somebody(),
}
_CONCERTS = (
    "add_concert", "set_concert", "remove_concert", "add_to_program", "move_in_program", "remove_from_program", "set_credits",
    "set_stage_headcount",
)
_LOANS = ("set_not_for_loan", "lend", "remove_loan", "record_given")
_NEEDS_NO_VOICE = (
    *_CONCERTS, *_LOANS, "import_piece", "import_pieces", "import_each", "settle_twin", "create_piece", "add_voice", "use_preset",
    "remove_piece", "remove_edition", "remove_movement", "take_back", "set_file_format", "set_voice_language", "set_instrument",
    "set_instrument_section", "set_info", "move_scores",
)


class Round(CoreTestCase):
    """一輪"""

    __test__ = False  # 由 play 一輪一輪做，不是一個測試

    def runTest(self):
        """unittest 要有這個才建得起來；真的做的是 go"""

    def go(self, seed: int):
        """亂做一輪，最後一路復原到底

        Args:
            seed: 這一輪的編號
        """
        chance, self.files, self.made = random.Random(seed), FailingWrites(), 0
        self.combined = [
            numbered_pdf(os.path.join(self.outside, f"合併譜{pages}.pdf"), f"ALL{pages}", pages=pages) for pages in (5, 3)
        ]
        self.cuts = RandomCuts(chance)
        core = self.open(self.files)
        past, here = [self.stored()], 0  # 每一步之後的樣子，現在在第幾個
        for _step in range(STEPS):
            roll, waiting, turned = chance.random(), core.rotating.waiting, self.turned(core)
            if roll < 0.5:
                if chance.random() < 0.3:
                    with core.one_step():
                        for _time in range(chance.randint(2, 5)):
                            self.do_something(core, chance)
                else:
                    self.do_something(core, chance)
                saved = waiting and not core.rotating.waiting
                now = [self.stored()] if self.stored() != (turned if saved else past[here]) else []
                new = [*([turned] if saved and turned != past[here] else []), *now]
                if new:
                    past, here = [*past[:here + 1], *new], here + len(new)
                    self.assertFalse(core.can_redo)
            elif roll < 0.92:
                is_undo = roll < 0.75
                if self.travel_presses(core, is_undo):
                    continue
                done, there = core.undo() if is_undo else core.redo(), here + (-1 if is_undo else 1)
                if not 0 <= there < len(past):
                    self.assertIsNone(done)
                    continue
                here = there
                self.assertIsNotNone(done)
                self.assertEqual((done.skipped, done.is_changed, self.stored()), (0, True, past[here]))
            else:
                core = self.open(self.files)  # 轉到一半的，打開時存好
                if turned != past[here]:
                    past, here = [*past[:here + 1], turned], here + 1
                self.assertEqual((self.stored(), core.rotating.waiting), (past[here], ""))
            self.cuts.check(core)
            if chance.random() < 0.15 and core.view.pieces and not core.rotating.waiting:
                Turn(core, chance, self.made, self.outside, self.combined, self.cuts).press()
        core.rotating.save()
        if self.stored() != past[here]:
            past, here = [*past[:here + 1], self.stored()], here + 1
        while here:
            here -= 1
            self.assertEqual((core.undo().skipped, self.stored()), (0, past[here]))
        self.assertFalse(core.can_undo)

    def turned(self, core: CatalogCore) -> dict:
        """轉到一半的現在存好的話，存著的會是什麼樣子；沒有轉到一半的時就是現在的"""
        rows, part_id = self.stored(), core.rotating.waiting
        for row in rows.get(SHEET_PARTS, ()):
            if part_id and row["id"] == part_id:
                with open(core.score_path(row["md5"]), "rb") as f:
                    row["md5"] = hashlib.md5(turned_pdf(f.read(), core.rotating.angles(part_id))).hexdigest()
        return rows

    def travel_presses(self, core: CatalogCore, is_undo: bool) -> bool:
        """最近做的是還沒存的旋轉時，復原或重做一下，核對只動了它

        Returns:
            是；不是時什麼都沒做
        """
        desk, before = core.rotating, self.stored()
        if is_undo and desk.can_undo or not is_undo and desk.can_redo:
            done = core.undo() if is_undo else core.redo()
            self.assertEqual((done.skipped, done.is_changed, self.stored()), (0, True, before))
            back, angles = (core.redo, core.undo) if is_undo else (core.undo, core.redo), desk.angles(done.spot.part_id)
            back[0]()
            back[1]()
            self.assertEqual(desk.angles(done.spot.part_id), angles)
            return True
        if not is_undo and desk.can_undo:
            self.assertFalse(core.can_redo)
            self.assertIsNone(core.redo())
            return True
        return False

    def do_something(self, core: CatalogCore, chance: random.Random):
        """隨便改一次；偶爾寫不進去，那一次就當沒有做"""
        self.made += 1
        turn = Turn(core, chance, self.made, self.outside, self.combined, self.cuts)
        names = [name for name in ACTIONS if turn.voice or turn.piece and name in _NEEDS_NO_VOICE] or ["import_piece"]
        if chance.random() < 0.08:
            self.files.block(os.path.join(self.catalog, "catalog.json"))
        try:
            ACTIONS[chance.choice(names)](turn)
        except OSError:
            pass
        finally:
            self.files.unblock()

    def stored(self) -> dict:
        """存在這台電腦上的每一列，依先後；什麼時候、在哪裡改的不比"""
        path = os.path.join(self.catalog, "catalog.json")
        if not os.path.exists(path):
            return {}
        with open(path, encoding="utf-8") as f:
            rows = unpacked(json.load(f)).rows
        return {
            sheet: [{key: value for key, value in row.items() if key not in ("changed_at", "changed_by")} for row in found.values()]
            for sheet, found in rows.items() if found
        }


def play(seed: int) -> None:
    """做一輪；不對時丟出 AssertionError"""
    case = Round()
    case.setUp()
    try:
        with time_limit(f"第 {seed} 輪"):
            case.go(seed)
    finally:
        case.doCleanups()


def played(seed: int, _how: str) -> str:
    """做一輪，回傳哪裡不對；都對時是空字串"""
    try:
        play(seed)
    except (Exception, Stuck) as error:
        return f"第 {seed} 輪 {type(error).__name__}：{str(error)[:1500]}"
    return ""


class TestAtRandom(unittest.TestCase):
    """平常跑的那幾輪"""

    def test_undo_always_goes_back_exactly_one_step(self):
        for seed in range(ROUNDS):
            with self.subTest(seed=seed):
                play(seed)

    def test_every_action_is_here(self):
        """譜庫核心的每一種改動都亂做得到；名單由 tests/test_catalog_undo.py 的 CHANGES 核對"""
        from tests.test_catalog_undo import CHANGES
        self.assertEqual(set(ACTIONS), {name.split()[0] for name in CHANGES})


if __name__ == "__main__":
    run_rounds(played, ("undo",))
