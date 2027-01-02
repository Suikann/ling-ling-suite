# -*- coding: utf-8 -*-
"""
兩台電腦亂做一通：改、匯入、換譜、刪、一次做好幾件、復原、重做、關掉、當掉，請求隨時失敗或沒收到回應

    - 各做各的：兩台不改同一處。做過的一件都不能不見，刪掉的不能回來，最後兩台跟 Google 一模一樣
    - 一直插隊：同「各做各的」，而且每一台寫進試算表之前，常常剛好有另一台改了東西、整個送完。頁上的列號已經不是讀到時的了
    - 有人在試算表上改：加列、刪列、打看不懂的值、刪掉整張工作表；要選的隨便選，收進來的隨便改回去。沒有人改掉過的值不能不見
    - 改到同一處：沒有看過別台的就改掉的，兩邊的都要說得出來；跟 Google 不同的就是要人選的那幾處，沒有上面的列不能留在譜庫
    - 改到同一項：兩台一直改同一場的同一套，指揮與獨奏一項只問一次，選了哪一邊每個樂章都照它，復原也是一次

一半的時候譜庫裡先有以前的版本建的一首（Round.build_from_before）：樂章都有資料夾，沒有記是哪一個，兩台都是第一次打開。

每一輪的先後由編號決定，失敗的那一輪以同一個編號重來。平常只跑 ROUNDS 輪；改了送出、上傳或合併的規則之後在本機多跑一些：

    python tests/test_catalog_core_random.py 0 3000

加一種做法：在 Computer 加一個方法，列進 Computer.ACTIONS。
"""
import hashlib
import itertools
import os
import random
import sys
import traceback
import unittest
from collections import Counter
from dataclasses import replace
from types import MappingProxyType
from typing import Callable, Dict, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.catalog_conflicts import Conflict, sides_of_item, undecided, undecided_rows
from core.catalog_constants import (
    CORE_SHEETS, GONE_TITLES, ITEM_COLUMNS, REGISTER, SHEET_CONCERT_HEADCOUNTS, SHEET_CONCERTS, SHEET_DURATIONS, SHEET_EDITIONS,
    SHEET_INSTRUMENTS, SHEET_INSTRUMENTS_PAGE, SHEET_LOANS, SHEET_LOANS_PAGE, SHEET_MOVEMENTS, SHEET_OVERVIEW, SHEET_PARTS,
    SHEET_PERFORMANCES, SHEET_PERFORMANCES_PAGE, SHEET_PIECES, STAMPS,
)
from core.catalog_drive_names import DriveNames
from core.catalog_errors import CatalogErrorKind
from core.catalog_item_credits import items_in
from core.catalog_models import is_true
from core.catalog_namesakes import Answer, Choice, Wanted, Way
from core.catalog_owners import OWNED_SHEETS, owners_of
from core.catalog_rows import Rows, numbered_records
from core.catalog_shared_scores import shared_scores
from core.catalog_status import StatusKind
from core.catalog_take_back import ThrownEntry
from core.catalog_take_in_report import UnreadCell
from core.catalog_twins import Twin
from core.concert_view import ConcertView, ProgramRow
from core.concerts import Pick
from core.constants import LOCALE_EN, LOCALE_ZH_TW, OrchestraType
from core.drive_name_keys import file_key, movement_key, piece_key
from core.instrument_edits import BadName, InstrumentField
from core.loans import given_from
from core.models import Headcount
from core.movement_folders import MovementFolder, live_folders, movement_folders
from core.movement_names import movement_numeral, movement_place
from core.old_library import OldLibrary
from core.piece_edits import BadInfo
from core.piece_info import InfoField
from core.score_moves import copied_sheet, movable, planned_moves
from core.score_turns import TURN_LEFT, TURN_RIGHT
from core.voice_edits import NotThere
from services.catalog_core import CatalogCore, Choosing
from services.catalog_sending import QUIET_SECONDS
from services.catalog_service import CatalogService
from services.google_link import Remote
from services.handover import Handover
from services.old_library import Found
from services.pdf_service import turned_pdf
from services.score_actions import ScoreNotHere
from services.watch import Watch
from tests.catalog_core_case import GoogleCoreTestCase, add_places, read_as_one, score_folder
from tests.failing_writes import Crash, CrashingWrites
from tests.fake_google_catalog import ROOT
from tests.random_cuts import RandomCuts, written_on
from tests.random_rounds import Stuck, run_rounds, time_limit
from tests.synthetic_pdfs import numbered_pdf

# 跑幾輪（第 0 輪起），一輪幾步
ROUNDS, STEPS = 8, 45
# 泠靈自己填的（刪掉的曲目那時叫什麼、刪掉使用中的版本之後換成哪一個也是），與整份一起算的順序：不是人寫的
FILLED = {sheet: frozenset({
    *STAMPS, "drive_file_id", "file_name", "drive_folder_id", "movement_folders", "sort_order", "program_order", "active_edition_id",
    *GONE_TITLES.get(sheet, ()),
}) for sheet in CORE_SHEETS}
CONDUCTORS = ("顧老師", "客席指揮", "學生指揮")
FAILURES = (CatalogErrorKind.OFFLINE, CatalogErrorKind.OTHER, CatalogErrorKind.RATE_LIMITED)


class Changed(NamedTuple):
    """一列改之前與之後；沒有那一列時為 None"""
    sheet: str
    row_id: str
    before: Optional[Mapping[str, str]]
    after: Optional[Mapping[str, str]]


class Computer:
    """一台電腦，與人在上面做過、不能不見的"""

    # 做法 → 多常做；沒有寫在這裡的（背後往下做、過一會兒、請求失敗）由 Round 做
    ACTIONS = {
        "edit": 4, "add_piece": 1, "replace_score": 2, "add_voice": 1, "move_voice": 1, "remove_voice": 1, "remove_piece": 1,
        "remove_edition": 1, "remove_movement": 1, "swap_scores": 1, "drop_score": 1, "fill_missing": 1, "take_cut": 2, "take_back": 3,
        "import_again": 2, "move_in": 1, "add_the_same": 1, "settle_twin": 2, "create_piece": 1, "rotate": 2, "compress": 1,
        "move_scores": 3, "copy_sheet": 1,
        "several": 2, "undo": 4, "redo": 2, "change_mind": 1, "reopen": 1, "crash": 1, "look": 1, "set_info": 3, "set_format": 1,
        "add_movements": 1, "renumber": 3, "whole_or_movement": 2,
        "add_concert": 1, "set_concert": 1, "remove_concert": 0.5, "add_to_program": 2, "move_in_program": 1,
        "remove_from_program": 0.5, "set_credits": 1, "set_stage_headcount": 2,
        "set_language": 0.5, "set_instrument": 2, "set_instrument_section": 1, "same_name": 1,
        "set_not_for_loan": 1, "lend": 1, "remove_loan": 0.5, "export_to_somebody": 1,
    }

    def __init__(self, case: "Round", name: str, columns: Sequence[str], is_mine: Callable[[int], bool], shares: bool = False):
        """
        Args:
            case: 這一輪
            name: 哪一台
            columns: 只在這一台改曲目的哪幾欄，才不會兩台改到同一格
            is_mine: 原本就在譜庫裡的分譜，第幾份只在這一台換譜與刪除
            shares: 兩台會改到同一處：每一首都刪得掉
        """
        self.shares = shares
        self._case, self.name, self._columns, self._chance = case, name, columns, case.chance
        self._cuts = RandomCuts(case.chance)
        self.core = case.started(name)
        self._pieces = [entry.id for entry in self.core.view.pieces]
        self._parts = {part_id for number, part_id in enumerate(self.rows[SHEET_PARTS]) if is_mine(number)}
        self.expected: Dict[Tuple[str, str, str], str] = {}  # 人在這一台寫的最後一次
        self.removed: Set[Tuple[str, str]] = set()
        self._concerts: Set[str] = set()  # 這一台開的那幾場
        self._turning: Optional[Tuple[str, str, str]] = None  # 轉到一半的：哪一份、原本的內容、存好會是什麼
        self.only_concert = ""            # 只動這一場

    @property
    def rows(self) -> Rows:
        """這台電腦上的全部內容"""
        return self._case.kept(self.core).rows

    @property
    def scores(self) -> List[str]:
        """只在這一台動的分譜裡，現在有譜的"""
        rows = self.rows[SHEET_PARTS]
        return [part_id for part_id in self._mine if rows[part_id]["md5"]]

    @property
    def _mine(self) -> List[str]:
        """只在這一台動的分譜"""
        return [part_id for part_id in self.rows[SHEET_PARTS] if part_id in self._parts]

    # --- 人做的 ---

    def edit(self, step: int) -> None:
        """改一首的一格"""
        pieces, key = [piece for piece in self.rows[SHEET_PIECES] if piece in self._pieces], self._chance.choice(self._columns)
        if pieces:
            piece = self._chance.choice(pieces)
            self._do(lambda: self._case.edit(self.core, SHEET_PIECES, piece, **{key: f"{self.name}{step}"}))

    def add_piece(self, step: int) -> None:
        """匯入一首；有的再加上第二個版本與兩個樂章"""
        title = f"{self.name}第{step}首"
        folder = score_folder(self._case.outside, title, f"01-{title}-梆笛.pdf", f"02-{title}-二胡.pdf")
        chosen = read_as_one(self.core, [folder]).chosen()
        if self._chance.random() < 0.7:
            whole = numbered_pdf(os.path.join(folder, "全.pdf"), f"{len(self._parts)} {step}", pages=4)
            chosen = replace(chosen, combined=(whole,))
        changes = self._do(lambda: self.core.import_piece(chosen))
        if self._chance.random() < 0.5:
            piece_id = next(each.row_id for each in changes if each.sheet == SHEET_PIECES)
            changes += self._do(lambda: self.core._change(lambda edits: add_places(edits, piece_id)))
        self._parts.update(each.row_id for each in changes if each.sheet == SHEET_PARTS)

    def set_info(self, step: int) -> None:
        """改自己匯入的一首的曲目資訊，Drive 上的名稱要跟著改；兩台會改到同一處時是任何一首"""
        pieces = [piece_id for piece_id in self.rows[SHEET_PIECES] if self.shares or piece_id in self._own_pieces]
        if not pieces:
            return
        piece = self.core.view.piece(self._chance.choice(pieces))
        place, edition = self._chance.choice(piece.places or (None,)), self._chance.choice(piece.all_editions or (None,))
        field, text = self._chance.choice((
            (InfoField.TITLE, f"{self.name}第{step}題"), (InfoField.TITLE, f"{self.name}第{step}題"), (InfoField.FORM, "組曲"),
            (InfoField.COMPOSER, f"{self.name}作曲{step % 3}"), (InfoField.ARRANGER, f"{self.name}編曲{step}"),
            (InfoField.NUMBER, str(self._chance.randint(1, 9))), (InfoField.MOVEMENT, f"{self.name}{step}段"),
            (InfoField.EDITION, f"{self.name}{step}版"), (InfoField.DURATION, f"{step + 1}"), (InfoField.YEAR, "1985"),
        ))
        try:
            self._do(lambda: self.core.set_info(piece.id, place.id if place else "", edition.id if edition else "", field, text))
        except BadInfo:
            pass

    def add_movements(self, _step: int) -> None:
        """自己匯入的一首多兩個只有編號的樂章，各有兩個聲部，一個有譜"""
        pieces = sorted(self._own_pieces)
        if not pieces:
            return
        piece = self.core.view.piece(self._chance.choice(pieces))
        numbers = [row["movement_number"] for row in self.rows[SHEET_MOVEMENTS].values() if row["piece_id"] == piece.id]
        first = 1 + max((movement_place(movement_numeral(number)) or 0 for number in numbers), default=0)
        score = next((voice.md5 for voice in piece.voices if voice.md5 and self.core.score_path(voice.md5)), "")

        def plan(edits):
            """兩個樂章"""
            for number in (first, first + 1):
                movement = edits.add(SHEET_MOVEMENTS, {"piece_id": piece.id, "movement_number": str(number), "sort_order": str(number)})
                for place, voice in enumerate(("梆笛", "二胡"), start=1):
                    edits.add(SHEET_PARTS, {
                        "edition_id": piece.edition_id, "movement_id": movement, "instrument_name": voice, "sort_order": str(place),
                        "md5": score if place == 1 else "",
                    })
        self._parts.update(each.row_id for each in self._do(lambda: self.core._change(plan)) if each.sheet == SHEET_PARTS)

    def renumber(self, step: int) -> None:
        """一首的樂章往後挪一個，或兩個對調：名稱都還在，卻是別的樂章的。多半馬上有一台在那一首補譜，另一台可能還不知道改了；改之前也常常
        剛補過"""
        pieces = sorted(self._own_pieces | ({*self._case.from_before} & self.rows[SHEET_PIECES].keys() if self.name == "甲" else set()))
        pieces = [self.core.view.piece(piece_id) for piece_id in (self.rows[SHEET_PIECES] if self.shares else pieces)]
        numbered = [(piece, [each for each in piece.places if movement_place(each.number)]) for piece in pieces]
        numbered = [(piece, places) for piece, places in numbered if len(places) > 1]
        if not numbered:
            return
        piece, places = self._chance.choice(numbered)
        first, last = places[0], places[-1]
        if self._chance.random() < 0.5:  # 改之前剛傳過：記著的是改之前的
            self.fill_movements(piece.id, step)
            self._case.jobs.advance(30)
            step += STEPS
        if self._chance.random() < 0.5:
            turns = [(each.id, str(movement_place(each.number) + 1)) for each in reversed(places)]
        else:
            turns = [(first.id, "99"), (last.id, first.number), (first.id, last.number)]
        for movement_id, number in turns:
            try:
                self._do(lambda: self.core.set_info(piece.id, movement_id, piece.edition_id, InfoField.NUMBER, number))
            except (BadInfo, NotThere):  # 等的時候別台刪掉了
                return
            if self._chance.random() < 0.3:
                self._case.jobs.advance(self._chance.choice((0.5, 3)))
        if self._chance.random() < 0.7:
            self._case.jobs.advance(self._chance.choice((0, 3, 12, 30)))
            is_anyones = self.shares or piece.id in self._case.from_before
            self._chance.choice(self._case.computers if is_anyones else [self]).fill_movements(piece.id, step)

    def fill_movements(self, piece_id: str, step: int) -> None:
        """一首的一兩個樂章補上一份譜：自己缺的，沒有時是新的一個聲部"""
        if piece_id not in self.rows[SHEET_PIECES]:
            return
        piece = self.core.view.piece(piece_id)
        for number, place in enumerate(self._chance.sample(piece.places, min(2, len(piece.places)))):
            rows = self.rows[SHEET_PARTS]
            missing = [
                part_id for part_id in self._mine if part_id not in self.scores
                and (rows[part_id]["edition_id"], rows[part_id]["movement_id"]) == (piece.edition_id, place.id)
            ]
            if not missing:
                try:
                    changes = self._do(lambda: self.core.add_voice(piece_id, place.id, f"琵琶{step}{number}"))
                except NotThere:  # 等的時候別台刪掉了
                    return
                missing = [each.row_id for each in changes if each.sheet == SHEET_PARTS and each.before is None]
                self._parts.update(missing)
            path = numbered_pdf(os.path.join(self._case.outside, f"{step}-{number}.pdf"), f"{self.name} {step} {number}")
            self._do(lambda: self._case.replace_score(self.core, missing[0], path))

    def whole_or_movement(self, step: int) -> None:
        """整首成為一個樂章，或唯一的樂章改回整首"""
        pieces = [self.core.view.piece(piece_id) for piece_id in (self.rows[SHEET_PIECES] if self.shares else sorted(self._own_pieces))]
        pieces = [piece for piece in pieces if len(piece.places) < 2 and piece.voices]
        if not pieces:
            return
        piece = self._chance.choice(pieces)
        place = piece.places[0] if piece.places else None
        turns = [(InfoField.MOVEMENT, ""), (InfoField.NUMBER, "")] if place else [(InfoField.MOVEMENT, f"{self.name}{step}段")]
        for field, text in turns:
            try:
                self._do(lambda: self.core.set_info(piece.id, place.id if place else "", piece.edition_id, field, text))
            except (BadInfo, NotThere):
                return

    def set_format(self, _step: int) -> None:
        """改檔名格式，整個譜庫的檔名都換；各做各的時候只有甲改"""
        if self.shares or self.name == "甲":
            template = self._chance.choice(("{序號}-{曲名}-{聲部}", "{曲名} {聲部} {序號}", "{序號} {聲部} {曲名} {樂章}"))
            self._do(lambda: self.core.set_file_format(template))

    def import_again(self, step: int) -> None:
        """再匯入一次自己加的一首，換成修正過的或當成另一個版本；兩台會改到同一處時是任何一首"""
        pieces = [entry for entry in self.core.view.pieces if self.shares or entry.id in self._own_pieces]
        if not pieces:
            return
        entry = self._chance.choice(pieces)
        folder = score_folder(self._case.outside, f"{self.name}再{step}", "總譜.pdf", "梆笛.pdf", "高胡.pdf")
        batch, = self.core.read_batches([folder]).batches
        batch.drafts[0].title, batch.drafts[0].movement = entry.title, self._chance.choice(("", "", "春雨"))
        asked = self.core.view.question(Wanted(entry.title), Choice(piece_id=entry.id))
        editions = [edition.id for one in asked.pieces if one.piece.id == entry.id for edition in one.editions]
        choices = [Choice(entry.id, Way.EDITION, "", f"{self.name}{step}版", f"{self.name}{step}舊版")]
        choices += [Choice(entry.id, Way.REPLACE, edition) for edition in editions]
        answer = self.core.view.question(Wanted(entry.title), self._chance.choice(choices)).answer
        if answer is not None:
            changes = self._do(lambda: self.core.import_pieces([batch.chosen(answer)]))
            self._parts.update(each.row_id for each in changes if each.sheet == SHEET_PARTS)

    def move_in(self, step: int) -> None:
        """搬一個舊的譜庫進來：好幾首一次放，有的後來讀不到；兩台會改到同一處時，有一首跟別台搬的同名"""
        same = f"兩台都有{self._chance.randint(1, 3)}" if self.shares else f"{self.name}{step}乙"
        folder = score_folder(
            self._case.outside, f"{self.name}舊{step}", f"{self.name}{step}甲/總譜.pdf", f"{self.name}{step}甲/梆笛.pdf", f"{same}/二胡.pdf",
            f"{self.name}{step}組曲/第一樂章/梆笛.pdf", f"{self.name}{step}組曲/第二樂章/梆笛.pdf",
        )
        library, reading = OldLibrary(), self.core.read_old(folder)
        reading.read(Watch(), lambda found: library.plan(found.plans) if isinstance(found, Found) else library.add(found))
        reading.close()
        chosen = library.chosen(library.verdicts(self.core.view, self.core.known))
        if self._chance.random() < 0.4:
            os.remove(os.path.join(folder, f"{self.name}{step}甲", "梆笛.pdf"))
        suites = [suite for each in chosen for suite in each.suites]
        changes = self._do(lambda: self.core.import_each(suites))
        self._parts.update(each.row_id for each in changes if each.sheet == SHEET_PARTS)

    def add_the_same(self, step: int) -> None:
        """加一首兩台都會加的，多半把各欄都填了；這台已經有同名的就不加。會改到同一處時，有時兩台放的檔也一樣，或還沒有譜"""
        title = f"兩台都有{self._chance.randint(1, 3)}"
        if self.core.view.is_taken(Wanted(title)):
            return
        kind = self._chance.random() if self.shares else 1
        if kind < 0.2:
            self._do(lambda: self.core.create_piece(title))
        else:
            folder = os.path.join(self._case.outside, f"{title}同一份")
            if kind > 0.5 or not os.path.isdir(folder):
                name = f"{title}同一份" if kind <= 0.5 else f"{self.name}{step}同"
                folder = score_folder(self._case.outside, name, f"{title}-琵琶.pdf", f"{title}-二胡.pdf")
            changes = self._do(lambda: self.core.import_piece(read_as_one(self.core, [folder]).chosen()))
            self._parts.update(each.row_id for each in changes if each.sheet == SHEET_PARTS)
        if self._chance.random() < 0.7:
            self._do(lambda: self.core._change(lambda edits: self._fill_in(edits, title)))

    def _fill_in(self, edits, title: str) -> None:
        """剛加的那一首各欄都填上值；兩台有時填得一樣"""
        piece_id = next(entry.id for entry in reversed(self.core.view.pieces) if entry.title == title)
        editions = [row["id"] for row in self.rows[SHEET_EDITIONS].values() if row["piece_id"] == piece_id]
        for sheet, keys, is_mine in (
            (SHEET_PIECES, ("notes", "genre", "opus", "instrumentation"), lambda row: row["id"] == piece_id),
            (SHEET_EDITIONS, ("publisher", "notes", "year", "not_for_loan"), lambda row: row["id"] in editions),
            (SHEET_PARTS, ("notes", "headcount_min"), lambda row: row["edition_id"] in editions),
        ):
            for number, row in numbered_records(edits.tables[sheet], sheet):
                for key in keys if is_mine(row) else ():
                    edits.set(sheet, number, key, self._chance.choice({
                        "not_for_loan": ("", "TRUE"), "headcount_min": ("", "1", "2"),
                    }.get(key, ("", "兩台一樣", f"{self.name}寫的{self._chance.randint(1, 9)}"))))
        edits.add(SHEET_DURATIONS, {"piece_id": piece_id, "seconds": self._chance.choice(("300", "310"))})

    def settle_twin(self, step: int) -> None:
        """別台也加了同名的，說是哪一種；各做各的時候只說只是同名，才不會動到別台加的"""
        if self.core.twins:
            twin = self._chance.choice(self.core.twins)
            one = self.core.view.question(twin.wanted(twin.composer, twin.arranger)).pieces[0]
            choices = [Choice(way=Way.NAMESAKE)]
            if self.shares:
                choices += [
                    Choice(one.piece.id, Way.REPLACE, one.active), Choice(one.piece.id, Way.EDITION, "", f"{step}版", f"{step}舊版"),
                    Choice(one.piece.id, Way.KEEP, one.active),
                ]
            arranger = f"{self.name}{step}"
            answer = self.core.view.question(twin.wanted("", arranger), self._chance.choice(choices)).answer
            if answer is not None and (self.shares or answer.way is Way.NAMESAKE):
                others = [] if answer.way is Way.NAMESAKE else self._settle_others(twin, answer, step)
                found = self.core.twin_differences(twin.piece_id, answer, others)
                picks = {each.place: self._chance.random() < 0.5 for each in found}
                mine, filled = self.rows[SHEET_PIECES][twin.piece_id], []
                changes = self._do(lambda: filled.append(
                    self.core.settle_twin(twin.piece_id, answer, arranger=arranger, picks=picks, others=others),
                ))
                self._parts.update(each.row_id for each in changes if each.sheet == SHEET_PARTS)
                self._check_nothing_lost(mine, filled[0].piece_id, {each.keys[0] for each in found if not picks[each.place]})

    def _settle_others(self, twin: Twin, first: Answer, step: int) -> List[Answer]:
        """自己的那一首還有別的版本：各放在哪裡"""
        answers = [first]
        for number in range(1, len(twin.editions)):
            asked = self.core.twin_question(twin, Choice(), answers=answers)
            free = [each.id for each in asked.pieces[0].editions if each.id not in asked.taken]
            choice = self._chance.choice([
                Choice(way=Way.EDITION, name=f"{self.name}{step}第{number}版", old_name=f"{step}原本的"),
                *(Choice(way=way, edition_id=edition) for edition in free for way in (Way.REPLACE, Way.KEEP)),
            ])
            answers.append(self.core.twin_question(twin, choice, answers=answers).answer)
        return answers[1:]

    def note_joined(self, changes: Sequence[Changed], is_mine: bool) -> None:
        """加了同一首的不必問就併成一首了：併掉的那一首跟刪掉的一樣，不能回來；留著的那一首補上的格不再是原本寫的

        Args:
            changes: 併的時候改了什麼
            is_mine: 併掉的是這一台加的
        """
        gone = {(change.sheet, change.row_id) for change in changes if change.after is None}
        filled = {
            (change.sheet, change.row_id, key) for change in changes if change.before and change.after
            for key, value in change.after.items() if change.before[key] != value
        }
        self.removed |= gone if is_mine else set()
        self.expected = {cell: value for cell, value in self.expected.items() if cell[:2] not in gone and cell not in filled}

    def note_same_row(self, names: Mapping[str, str]) -> None:
        """這幾列換了編號（原本的 → 換成的）"""
        self._parts |= {new for old, new in names.items() if old in self._parts}
        self.expected = {(sheet, names.get(row_id, row_id), key): value for (sheet, row_id, key), value in self.expected.items()}

    def _check_nothing_lost(self, mine: Mapping[str, str], piece_id: str, given_up: Set[str]) -> None:
        """自己那一首填過的都在放好的那一首，除非選了用別台的"""
        now = self.rows[SHEET_PIECES][piece_id]
        for key in ("notes", "genre", "opus", "instrumentation"):
            if mine[key].strip() and key not in given_up:
                self._case.assertEqual(now[key], mine[key], f"合成一首之後少了 {key}")

    def create_piece(self, step: int) -> None:
        """先建一首還沒有譜的"""
        self._do(lambda: self.core.create_piece(f"{self.name}先建{step}"))

    def set_language(self, _step: int) -> None:
        """聲部名稱寫中文或英文，整個譜庫的檔名都換；各做各的時候只有甲改"""
        if self.shares or self.name == "甲":
            language = self._chance.choice((LOCALE_ZH_TW, LOCALE_EN))
            self._do(lambda: self.core.set_voice_language(language))

    def set_instrument(self, step: int) -> None:
        """改一種樂器的全名、英文，或譜上的寫法；各做各的時候各改各的樂器，寫法裡留著原本的全名，才不會動到別人的聲部。
        名稱裡不寫「第」：check_drive 以它認出匯入的那幾首"""
        name, field = self._chance.choice(self._instruments), self._chance.choice(list(InstrumentField))
        text = {
            # 各做各的時候不取同一個名稱：那要人選
            InstrumentField.NAME: self._chance.choice((name, f"{self.name}{step}琴", *(("胡琴",) if self.shares else ()))),
            InstrumentField.ENGLISH: f"{self.name}{step}E",
            InstrumentField.ALIASES: f"{self.name}{step}種寫法" + (f"、{name}" if not self.shares or self._chance.random() < 0.7 else ""),
        }[field]
        try:
            self._do(lambda: self.core.set_instrument(self.core.view.book.instrument_of(name), field, text))
        except BadName:
            pass

    def same_name(self, step: int) -> None:
        """兩台還沒連上，各把一種樂器改成同一個名稱；各做各的時候不這樣做：那要人選"""
        if self.shares:
            for each, name in zip(self._case.computers, self._chance.sample(self._instruments, 2)):
                try:
                    each._do(lambda: each.core.set_instrument(each.core.view.book.instrument_of(name), InstrumentField.NAME, f"{step}胡琴"))
                except BadName:
                    pass

    def set_instrument_section(self, _step: int) -> None:
        """把一種樂器換到另一個聲部組"""
        name, section = self._chance.choice(self._instruments), self._chance.choice(("吹管", "彈撥", "打擊", "拉弦", "低音", "其他"))
        self._do(lambda: self.core.set_instrument_section(self.core.view.book.instrument_of(name), OrchestraType.CHINESE, section))

    @property
    def _instruments(self) -> Sequence[str]:
        """這一台改的樂器"""
        mine = {"甲": ("梆笛", "二胡", "中胡"), "乙": ("琵琶", "高胡", "革胡")}
        return ("梆笛", "二胡", "琵琶") if self.shares else mine[self.name]

    def replace_score(self, step: int) -> None:
        """換一份譜"""
        if self.scores:
            part_id = self._chance.choice(self.scores)
            path = numbered_pdf(os.path.join(self._case.outside, f"{step}.pdf"), f"{self.name} {step}")
            self._do(lambda: self._case.replace_score(self.core, part_id, path))

    def rotate(self, _step: int) -> None:
        """轉一份，按幾下；一半的時候還沒存就去做別的"""
        def press():
            """按一兩下"""
            for _time in range(self._chance.randint(1, 2)):
                self.core.rotating.turn(part_id, self.rows[SHEET_PARTS][part_id]["md5"], [0], self._chance.choice((TURN_LEFT, TURN_RIGHT)))
            if self._chance.random() < 0.5:
                self.core.rotating.save()
        here = [each for each in self.scores if self._is_real(self.rows[SHEET_PARTS][each]["md5"])]
        if here:
            part_id = self._chance.choice(here)
            self._do(press, is_new=False, may_unturn=True)

    def compress(self, step: int) -> None:
        """一份換成壓縮過的"""
        self._do(self.core.rotating.save, is_new=False)
        if self.scores:
            part_id = self._chance.choice(self.scores)
            path = numbered_pdf(os.path.join(self._case.outside, f"small{step}.pdf"), f"{self.name} small {step}")
            self._do(lambda: self.core.use_compressed(part_id, self.rows[SHEET_PARTS][part_id]["md5"], path))

    def _is_real(self, md5: str) -> bool:
        """在這台電腦上，也真的是 PDF；假的 Google 上本來就有的那幾份不是"""
        path = self.core.score_path(md5)
        return bool(path) and bool(written_on(path))

    def swap_scores(self, _step: int) -> None:
        """自己的兩份分譜對調，其中一份可能缺譜；還沒抄下來的不能對調"""
        if len(self._mine) > 1:
            pair = self._chance.sample(self._mine, 2)
            try:
                self._do(lambda: self.core.swap_scores(*pair), is_new=False)
            except ScoreNotHere:
                pass

    def move_scores(self, _step: int) -> None:
        """把一處的幾份譜（連同合併譜）移到別首、別的樂章或別的版本；各做各的時候只在自己匯入的幾首之間。離開那一份，轉到一半的就先存好"""
        self._do(self.core.rotating.save, is_new=False)
        pieces = [entry for entry in self.core.view.pieces if self.shares or entry.id in self._own_pieces]
        places = [each.place for entry in pieces for each in entry.places]
        here = [place for place in places if movable(self.core.view.at(place))]
        if not here or len(places) < 2:
            return
        source = self._chance.choice(here)
        target = self._chance.choice([place for place in places if place != source])
        view = self.core.view
        rows = [row.part_id for row in movable(view.at(source))]
        plan = planned_moves(view.at(source), view.at(target), self._chance.sample(rows, self._chance.randint(1, len(rows))), view.book)
        try:
            changes = self._do(lambda: self.core.move_scores(source, target, plan), is_new=False)
        except ScoreNotHere:
            return
        except NotThere:  # 別台刪了那個樂章、還沒選好留不留
            self._case.assertNotIn(target.movement_id, self.rows[SHEET_MOVEMENTS])
            return
        self._parts.update(each.row_id for each in changes if each.sheet == SHEET_PARTS)

    def copy_sheet(self, step: int) -> None:
        """先建一首，抄別首的樂器表"""
        pieces = [entry for entry in self.core.view.pieces if self.shares or entry.id in self._own_pieces]
        places = [each.place for entry in pieces for each in entry.places if each.voices]
        if places:
            source = self._chance.choice(places)
            self._do(lambda: self.core.create_piece(f"{self.name}抄{step}"))
            target = self.core.view.pieces[-1].places[0].place
            shown = copied_sheet(self.core.view.at(source))
            changes = self._do(lambda: self.core.copy_sheet(source, target, shown))
            self._parts.update(each.row_id for each in changes if each.sheet == SHEET_PARTS)

    def drop_score(self, _step: int) -> None:
        """刪掉一份譜，聲部留著"""
        if self.scores:
            part_id = self._chance.choice(self.scores)
            self._do(lambda: self.core.drop_score(part_id))

    def fill_missing(self, step: int) -> None:
        """補上一份缺的"""
        missing = [part_id for part_id in self._mine if part_id not in self.scores]
        if missing:
            path = numbered_pdf(os.path.join(self._case.outside, f"{step}.pdf"), f"{self.name} {step}")
            part_id = self._chance.choice(missing)
            self._do(lambda: self._case.replace_score(self.core, part_id, path))

    def take_back(self, _step: int) -> None:
        """把刪掉的、換掉的拿回來一件；各做各的時候只拿自己動過的"""
        entries = [
            entry for entry in self.core.thrown
            if self.shares or (entry.part_id in self._parts if entry.is_score else (entry.sheet, _row_of(entry)) in self.removed)
        ]
        if entries:
            entry, results = self._chance.choice(entries), []
            self.core.bring_scores(entry.scores, results.append)
            for _time in range(50):
                if results or not self._case.jobs.busy:
                    break
                self._case.jobs.step()
            if results and results[0].failed is None:
                self._do(lambda: self._take_back(entry.mark, results[0].lost), is_new=False)

    def _take_back(self, mark: str, lost) -> None:
        """拿回來；等的時候別台電腦已經拿回來了的不算"""
        try:
            self.core.take_back(mark, lost)
        except NotThere:
            pass

    def remove_voice(self, _step: int) -> None:
        """刪一個聲部，連同它的譜"""
        if self.scores:
            part_id = self._chance.choice(self.scores)
            self._do(lambda: self.core.remove_voice(part_id))

    def remove_piece(self, _step: int) -> None:
        """刪自己匯入的一整首"""
        rows = self.rows
        mine = {rows[SHEET_EDITIONS][rows[SHEET_PARTS][part_id]["edition_id"]]["piece_id"] for part_id in self.scores}
        pieces = [piece_id for piece_id in rows[SHEET_PIECES] if self.shares or piece_id in mine and piece_id not in self._pieces]
        if pieces:
            piece_id = self._chance.choice(pieces)
            self._do(lambda: self.core.remove_piece(piece_id))

    def remove_edition(self, _step: int) -> None:
        """刪掉一首的其中一個版本；只有一個版本的不刪"""
        editions = self._whole_ones(SHEET_EDITIONS)
        pieces = [row["piece_id"] for row in self.rows[SHEET_EDITIONS].values()]
        editions = [row_id for row_id in editions if pieces.count(self.rows[SHEET_EDITIONS][row_id]["piece_id"]) > 1]
        if editions:
            edition_id = self._chance.choice(editions)
            self._do(lambda: self.core.remove_edition(edition_id))

    def remove_movement(self, _step: int) -> None:
        """刪掉一個樂章"""
        movements = self._whole_ones(SHEET_MOVEMENTS)
        if movements:
            movement_id = self._chance.choice(movements)
            self._do(lambda: self.core.remove_movement(movement_id))

    def _whole_ones(self, sheet: str) -> List[str]:
        """版本或樂章裡，整首都只在這一台動的；兩台會改到同一處時是全部"""
        return [row_id for row_id, row in self.rows[sheet].items() if self.shares or row["piece_id"] in self._own_pieces]

    @property
    def _own_pieces(self) -> Set[str]:
        """這一台匯入的那幾首"""
        return {
            row["piece_id"] for row in self.rows[SHEET_EDITIONS].values() if row["piece_id"] not in self._pieces
            and any(part["edition_id"] == row["id"] and part_id in self._parts for part_id, part in self.rows[SHEET_PARTS].items())
        }

    def add_voice(self, _step: int) -> None:
        """在一份自己的分譜旁邊新增一個還沒有譜的聲部；常常打畫面上寫的那個名稱，別台可能正好把它改掉或復原"""
        if self.scores:
            part = self.rows[SHEET_PARTS][self._chance.choice(self.scores)]
            piece_id = self.rows[SHEET_EDITIONS][part["edition_id"]]["piece_id"]
            book, name = self.core.view.book, self._chance.choice(("中胡", *self._instruments))
            typed = f"{book.writer(())(name)} {self._chance.randint(1, 9)}"
            try:
                changes = self._do(lambda: self.core.add_voice(piece_id, part["movement_id"], typed, part["id"]))
                added = [change.row_id for change in changes if change.sheet == SHEET_PARTS and change.before is None]
                self._case.kinds.update(dict.fromkeys(added, book.instrument_of(name)))
            except NotThere:  # 別台刪了那個樂章、還沒選好留不留
                self._case.assertNotIn(part["movement_id"], self.rows[SHEET_MOVEMENTS])

    def move_voice(self, _step: int) -> None:
        """把自己的一個聲部移到最前面；兩台都改同一首的順序算改到同一格，各做各的時候只動自己匯入的"""
        parts = [part_id for part_id in self.scores if self.shares or self._piece_of(part_id) not in self._pieces]
        if parts:
            part_id = self._chance.choice(parts)
            voice = next((each for each in self.core.view.piece(self._piece_of(part_id)).voices if each.part_id == part_id), None)
            if voice is not None:  # 總譜不在樂器表裡
                self._do(lambda: self.core.move_voice(part_id, "", voice.section))

    def take_cut(self, _step: int) -> None:
        """切一份合併譜，或自己的一個聲部的譜；各做各的時候只動自己匯入的，切出來的才不會落到別台的聲部"""
        parts = [part_id for part_id in self.scores if self.shares or self._piece_of(part_id) not in self._pieces]
        if parts:
            combined = [part_id for part_id in parts if self.rows[SHEET_PARTS][part_id]["is_combined"]]
            part_id = self._chance.choice(combined or parts)
            changes = self._do(lambda: self._cuts.cut_somehow(self.core, part_id))
            self._parts.update(each.row_id for each in changes if each.sheet == SHEET_PARTS)

    # 演出：各做各的時候只動自己開的那幾場，用到的曲目哪一台的都有

    def _concert(self) -> Optional[ConcertView]:
        """隨便一場"""
        views = self.core.view.concerts
        if self.only_concert:
            return views.concert(self.only_concert)
        mine = [entry.id for entry in views.entries if self.shares or entry.id in self._concerts]
        return views.concert(self._chance.choice(mine)) if mine else None

    def _played(self) -> Optional[ProgramRow]:
        """隨便一場的隨便一列"""
        concert = self._concert()
        return self._chance.choice(concert.rows) if concert and concert.rows else None

    def add_concert(self, step: int) -> None:
        """開一場"""
        name = self._chance.choice(("", f"{self.name}第{step}場"))
        changes = self._do(lambda: self.core.add_concert(name, "2027-07-17", self._chance.choice(("中山堂", "音樂廳"))))
        self._concerts.update(each.row_id for each in changes if each.sheet == SHEET_CONCERTS)

    def set_concert(self, step: int) -> None:
        """改一場的名稱、日期或場地"""
        concert, (key, value) = self._concert(), self._chance.choice((
            ("name", f"{self.name}改名{step}"), ("date", f"2027-08-{step % 28 + 1:02d}"), ("venue", f"{self.name}場地{step}"),
        ))
        if concert:
            self._do(lambda: self.core.set_concert(concert.entry.id, **{key: value}))

    def remove_concert(self, _step: int) -> None:
        """刪掉一場"""
        concert = self._concert()
        if concert:
            self._do(lambda: self.core.remove_concert(concert.entry.id))

    def add_to_program(self, _step: int) -> None:
        """排進一首，或它的幾個樂章"""
        concert, pieces = self._concert(), self.core.view.pieces
        if concert and pieces:
            piece = self._chance.choice(pieces)
            picks = [(piece.id, each.id) for each in piece.movements] or [(piece.id, "")]
            self._do(lambda: self.core.add_to_program(concert.entry.id, picks))

    def _block(self, played: ProgramRow) -> Tuple[ConcertView, Sequence[str]]:
        """一列在哪一場，與要一起移、一起拿掉的：一整項或單一列"""
        concert = self.core.view.concerts.concert(self.core.view.concerts.stage(played.id).concert_id)
        return concert, concert.item_of(played.id).ids if self._chance.random() < 0.5 else (played.id,)

    def move_in_program(self, _step: int) -> None:
        """換先後"""
        played = self._played()
        if played:
            concert, block = self._block(played)
            follows = self._chance.choice(("", *(row.id for row in concert.rows if row.id not in block)))
            self._do(lambda: self.core.move_in_program(block, follows))

    def remove_from_program(self, _step: int) -> None:
        """從這場拿掉"""
        played = self._played()
        if played:
            block = self._block(played)[1]
            self._do(lambda: self.core.remove_from_program(block))

    def set_credits(self, step: int) -> None:
        """改指揮或獨奏"""
        played = self._played()
        if played:
            self._do(lambda: self.core.set_credits(played.id, **{self._chance.choice(("conductor", "soloist")): f"{self.name}{step}"}))

    def add_movement(self, _step: int) -> None:
        """同一套再排進一個樂章，有時候連同指揮"""
        concert, piece = self._concert(), self._chance.choice([each for each in self.core.view.pieces if len(each.movements) > 1])
        pick = Pick(piece.id, self._chance.choice(piece.movements).id, conductor=self._chance.choice(("", *CONDUCTORS)))
        self._do(lambda: self.core.add_to_program(concert.entry.id, [pick]))

    def set_conductor(self, _step: int) -> None:
        """改指揮，常常剛好跟旁邊那一項同一位"""
        played = self._played()
        if played:
            self._do(lambda: self.core.set_credits(played.id, conductor=self._chance.choice(("", *CONDUCTORS))))

    def choose_for_item(self, step: int) -> None:
        """選一項的指揮、獨奏：每個樂章都照選的那一邊；馬上復原是再問同一處，每一格都回到選之前，重做又是選好的樣子"""
        asked = [each for each in self.core.elsewhere.to_choose if isinstance(each.source, Conflict) and each.source.is_shared]
        if not asked:
            self.choose(step)
            return
        item, number, before = self._chance.choice(asked), self._chance.randint(0, 1), self.rows
        sides = [side[number] for side in sides_of_item(item.source, before).values()]
        self.core.choose(item, number)
        after = self.rows
        self._case.assertEqual([
            after[SHEET_PERFORMANCES][row_id][item.source.keys[0]] for row_id in item.source.row_ids if row_id in after[SHEET_PERFORMANCES]
        ], sides, f"{self.name}選了之後不是每個樂章都照那一邊")
        if self._chance.random() < 0.5:
            self.core.undo()
            self._case.assertEqual(without_stamps(self.rows), without_stamps(before), f"{self.name}復原之後跟選之前不同")
            self._case.assertIn((item.source.places, item.source.keys), [(each.places, each.keys) for each in self.conflicts])
            self.core.redo()
            self._case.assertEqual(without_stamps(self.rows), without_stamps(after), f"{self.name}重做之後跟選好的不同")

    @property
    def conflicts(self) -> Tuple[Conflict, ...]:
        """要人選的每一處"""
        return self._case.kept(self.core).conflicts

    def set_stage_headcount(self, step: int) -> None:
        """改這場人數，或回到沿用樂譜的"""
        played = self._played()
        voices = self.core.view.concerts.stage(played.id).voices if played else ()
        if voices:
            part_id, count = self._chance.choice(voices).part_id, self._chance.choice((None, Headcount(0), Headcount(step % 9 + 1)))
            self._do(lambda: self.core.set_stage_headcount(played.id, part_id, count))

    def _edition(self) -> Tuple[str, str]:
        """隨便一首的隨便一個版本；各做各的時候只有自己匯入的"""
        found = [
            (row["piece_id"], row_id) for row_id, row in self.rows[SHEET_EDITIONS].items()
            if self.shares or row["piece_id"] in self._own_pieces
        ]
        return self._chance.choice(found) if found else ("", "")

    def set_not_for_loan(self, _step: int) -> None:
        """標不可外借，或拿掉"""
        piece_id, edition_id = self._edition()
        if edition_id:
            self._do(lambda: self.core.set_not_for_loan(piece_id, edition_id, self._chance.random() < 0.6))

    def lend(self, step: int) -> None:
        """記一筆，兩台記在哪一首都行"""
        edition_id, row = self._chance.choice(list(self.rows[SHEET_EDITIONS].items()) or [("", {})])
        if edition_id and not is_true(row["not_for_loan"]):
            self._do(lambda: self.core.lend(row["piece_id"], edition_id, f"{self.name}借{step}", "2025-09-03", "總譜"))

    def remove_lent(self, _step: int) -> None:
        """刪掉借出過的版本；有時連同整首"""
        rows = self.rows
        lent = [row["edition_id"] for row in rows[SHEET_LOANS].values() if row["edition_id"] in rows[SHEET_EDITIONS]]
        if lent:
            edition_id = self._chance.choice(lent)
            piece_id = rows[SHEET_EDITIONS][edition_id]["piece_id"]
            is_only = sum(row["piece_id"] == piece_id for row in rows[SHEET_EDITIONS].values()) == 1
            if is_only or self._chance.random() < 0.3:
                self._do(lambda: self.core.remove_piece(piece_id))
            else:
                self._do(lambda: self.core.remove_edition(edition_id))

    def remove_loan(self, _step: int) -> None:
        """刪掉一筆；各做各的時候只刪自己記的"""
        found = [row_id for row_id, row in self.rows[SHEET_LOANS].items() if self.shares or row["borrower"].startswith(self.name)]
        if found:
            self._do(lambda: self.core.remove_loan(self._chance.choice(found)))

    def export_to_somebody(self, step: int) -> None:
        """匯出幾份給別團，分兩次寫完，中間可能做了別的、別台的收進來了"""
        given = list(given_from(self.core.view, [
            part_id for part_id, row in self.rows[SHEET_PARTS].items() if row["md5"] and self._chance.random() < 0.2
        ]).values())
        handover, middle = Handover(self.core), self._chance.randint(0, len(given))
        self._do(lambda: handover.give(f"{self.name}匯{step}", given[:middle]))
        for _time in range(self._chance.randint(0, 2)):
            getattr(self, self._chance.choice(("undo", "remove_loan", "remove_edition", "look", "set_info")))(step)
        self._do(lambda: handover.give(f"{self.name}匯{step}", given[middle:]))

    def several(self, step: int) -> None:
        """一次做好幾件，復原時算一步"""
        with self.core.one_step():
            for _time in range(self._chance.randint(2, 4)):
                getattr(self, self._chance.choice((
                    "edit", "replace_score", "add_voice", "remove_voice", "remove_piece", "take_cut", "drop_score", "swap_scores",
                    "add_concert", "remove_concert", "add_to_program", "move_in_program", "set_credits", "set_stage_headcount",
                    "move_scores",
                )))(step)

    def undo(self, _step: int) -> None:
        """復原一步"""
        self._do(self.core.undo, is_new=False, may_unturn=True)

    def redo(self, _step: int) -> None:
        """重做一步"""
        self._do(self.core.redo, is_new=False, may_unturn=True)

    def rest(self) -> None:
        """人停手了：轉到一半的存好"""
        self._do(self.core.rotating.save, is_new=False)

    def change_mind(self, step: int) -> None:
        """改了或刪了，寫進 Google 而回應沒收到，馬上又改回去"""
        self._chance.choice((self.edit, self.remove_voice))(step)
        self._case.sheets.fail_write(1, self._chance.choice(FAILURES), applied=True)
        self._case.jobs.advance(QUIET_SECONDS)
        self.undo(step)

    def choose(self, _step: int) -> Optional[Choosing]:
        """要人選的選一處：兩邊改到同一格的、在試算表上刪掉一列的、整張換過的；不要的那一邊人看過了。回傳做好了沒有"""
        asked = [
            (each, number) for each in self.core.elsewhere.to_choose for number, option in enumerate(each.options) if not option.fields
        ]
        if not asked:
            return None
        item, number = self._chance.choice(asked)
        done = []
        # 選過又復原的，那幾列可能已經放回 Google 上了：這時選照 Google 的，是人要拿掉它們
        follows = isinstance(item.source, Conflict) and item.source.is_wiped and number == 1 and not item.source.is_asked_again
        changes = self._do(lambda: done.append(self.core.choose(item, number)), is_new=False, follows=follows)
        if isinstance(item.source, Conflict):
            if number == 0:
                self._case.live.reject(item.source)
                if item.source.is_wiped:
                    self._case.brought_back.update(self._with_what_is_under(item.source))
                elif not item.source.keys:  # 這台早就刪了，選的是照樣刪掉：這台電腦上沒有變，別台剛放回去的要跟著拿掉
                    self._case.deleted.update(
                        (sheet, row_id) for sheet, row_id in item.source.places if row_id not in self.rows[sheet]
                    )
            elif item.source.is_wiped:
                self._case.live.forget_rows((*item.source.row_ids, *(each.row_id for each in changes if each.after is None)))
        elif item.is_between and item.source.spot.page == SHEET_INSTRUMENTS_PAGE:
            self._case.live.values.pop((SHEET_INSTRUMENTS, item.source.spot.row_id, _PAGE_COLUMNS[item.source.spot.key]), None)
        elif item.is_between and item.source.spot.page == SHEET_OVERVIEW:
            self._case.live.forget(self._case.piece_of_row(item.source.spot.row_id))
        elif item.is_between:
            self._case.live.forget_rows(self._case.concert_of_row(item.source.spot.row_id))
        return done[0]

    def _with_what_is_under(self, conflict: Conflict) -> Dict[Tuple[str, str], Mapping[str, str]]:
        """整張換過、選了放回去的那幾列，連同這台電腦上屬於它們的"""
        rows, found = self.rows, {(conflict.sheet, row_id) for row_id in conflict.row_ids}
        for sheet in OWNED_SHEETS:
            found |= {(sheet, row_id) for row_id, row in rows[sheet].items() if any(owner in found for owner in owners_of(sheet, row))}
        return {(sheet, row_id): rows[sheet][row_id] for sheet, row_id in found if row_id in rows[sheet]}

    def put_back(self, _step: int) -> None:
        """收進來的改回去一項"""
        taken = [*self.core.elsewhere.on_sheet, *self.core.elsewhere.on_computer]
        if taken:
            self._do(lambda: self.core.put_back(self._chance.choice(taken)), is_new=False)

    def retype(self, step: int) -> bool:
        """看不懂的重打一格：這次看得懂，或還是看不懂。回傳有沒有可以重打的"""
        unread = [each for each in self.core.elsewhere.unread if each.source and each.source.typed in self._case.nonsense.values()]
        if unread:
            item, text = self._chance.choice(unread), self._chance.choice((f"{step % 50 + 1}:30", f"看不懂{step}"))
            self._case.retyped(self, item, text)
            self.core.retype(item, text)
        return bool(unread)

    def answer_offline(self, step: int) -> None:
        """沒有網路的時候選一處、重打一格，關掉再開：選好、還沒送的都還在，連上才照做"""
        self._case.google.fail_next(CatalogErrorKind.OFFLINE, times=9999)
        self._case.jobs.advance(5)  # 正在做的都停下來了
        before = len(self._case.kept(self.core).waiting)
        chosen = [self.choose(step) is Choosing.WAITING, self.retype(step)].count(True)
        self._case.jobs.advance(5)
        self.core.stop()
        self.open_again("離線選好之後重開")
        self._case.assertGreaterEqual(len(self._case.kept(self.core).waiting), before + chosen, f"{self.name}離線選好的不見了")
        self._case.google.stop_failing()

    def seen(self, _step: int) -> None:
        """看過了"""
        self.core.mark_seen()

    def reopen(self, _step: int) -> None:
        """關掉再開"""
        self.core.stop()
        self.open_again("重開")

    def look(self, _step: int) -> None:
        """看別處有沒有改"""
        self.core.look()

    def crash(self, step: int) -> None:
        """改到一半、抄到一半或送到一半當掉；兩台都重開，排著的背景工作都不做了"""
        self.core.stop()
        try:
            self.core = self._case.computer(self.name, CrashingWrites(self._chance.randint(1, 12)))  # 打開時也會寫：清掉滿 30 天的
            self.core.start()
            self._case.jobs.advance(5)
            self.edit(step)
            self._case.jobs.advance(5)
        except Crash:
            pass
        self._case.power_off()

    # --- 記著與核對 ---

    def open_again(self, when: str) -> None:
        """打開譜庫，核對還沒連上 Google 時就都在，再開始讀"""
        self.core = self._case.computer(self.name)
        self.check(when)
        self.core.start()

    def check(self, when: str) -> None:
        """人在這一台做過的都還在，刪掉的沒有回來；兩台會改到同一處的，別台可能看過了才又改掉，不這樣看"""
        self._cuts.check(self.core)
        self.follow_turning()
        self._check_instruments(when)
        if self.shares:
            return
        rows = self.rows
        for (sheet, row_id, key), value in self.expected.items():
            now = rows[sheet].get(row_id)
            self._case.assertIsNotNone(now, f"{when}：{self.name}的一列不見了 {sheet} {row_id}")
            self._case.assertEqual(now[key], value, f"{when}：{self.name}的 {sheet} {row_id} {key}")
        for sheet, row_id in self.removed:
            self._case.assertNotIn(row_id, rows[sheet], f"{when}：{self.name}刪掉的又回來了 {sheet}")

    def follow_turning(self, may_unturn: bool = False) -> None:
        """轉到一半的在背後存好了（別台換了同一份、重開）：跟人自己存好一樣記下；再看現在轉到一半的是哪一份

        Args:
            may_unturn: 剛做的可能把按過的都復原掉、或轉回原本的樣子；不是的話要存過，之後又換掉的也在這台電腦上
        """
        waiting = self.core.rotating.waiting
        if self._turning is not None and waiting != self._turning[0]:
            part_id, source, turned = self._turning
            row = self.rows[SHEET_PARTS].get(part_id)
            self._case.assertTrue(may_unturn or self.core.score_path(turned), f"{self.name}轉的不見了 {part_id}")
            is_back = row is not None and row["md5"] == source  # 按過的都復原掉了，沒有存；或存好又換回來了
            if row is not None and not is_back:
                self._case.live.note([Changed(SHEET_PARTS, part_id, {**row, "md5": source}, {**row, "md5": turned})], is_new=False)
            if not is_back and self.expected.get((SHEET_PARTS, part_id, "md5")) == source:
                self.expected[(SHEET_PARTS, part_id, "md5")] = turned
        self._turning = None
        if waiting:
            md5 = self.rows[SHEET_PARTS][waiting]["md5"]
            with open(self.core.score_path(md5), "rb") as f:
                turned = hashlib.md5(turned_pdf(f.read(), self.core.rotating.angles(waiting))).hexdigest()
            self._turning = waiting, md5, turned

    def _check_instruments(self, when: str) -> None:
        """改名稱、復原、兩台取了一樣的名稱，都不會把一個聲部變成另一種樂器；寫出來的兩種分得開"""
        book, rows = self.core.view.book, self.rows
        for part_id, kind in self._case.kinds.items():
            if part_id in rows[SHEET_PARTS]:
                now = book.instrument_of(rows[SHEET_PARTS][part_id]["instrument_name"])
                self._case.assertEqual(now, kind, f"{when}：{self.name}的一個聲部變成另一種樂器 {part_id}")
        names = [entry.name for entry in book.listed(row["instrument_name"] for row in rows[SHEET_PARTS].values())]
        self._case.assertEqual(len(set(names)), len(names), f"{when}：{self.name}有兩種樂器寫得一樣 {sorted(names)}")

    def _piece_of(self, part_id: str) -> str:
        """一份分譜是哪一首的"""
        rows = self.rows
        return rows[SHEET_EDITIONS][rows[SHEET_PARTS][part_id]["edition_id"]]["piece_id"]

    def _do(self, action: Callable[[], object], is_new: bool = True, follows: bool = False, may_unturn: bool = False) -> List[Changed]:
        """做一件事，記下改了什麼，做到一半當掉的也記

        Args:
            action: 做什麼
            is_new: 人打的新的值，不是改回去的
            follows: 整張不見的選了照 Google 的：底下的跟著拿掉，不是人一個一個刪的
            may_unturn: 同 follow_turning
        """
        self.follow_turning()  # 開始一次做好幾件之前先存好的
        before, crash = self.rows, None
        unread = {each.typed for each in self.core.elsewhere.unread}
        try:
            action()
        except Crash as error:
            crash = error
        after = self.rows
        changes = [
            Changed(sheet, row_id, before[sheet].get(row_id), after[sheet].get(row_id))
            for sheet in CORE_SHEETS for row_id in dict.fromkeys((*before[sheet], *after[sheet]))
            if before[sheet].get(row_id) != after[sheet].get(row_id)
        ]
        self._case.live.note(changes, is_new=is_new)
        self._case.note_places(before, after, changes)
        self._case.forget_what_is_dropped(changes)
        self._case.note_what_goes_along(changes, unread)
        for change in changes:
            row = change.sheet, change.row_id
            if change.after is None:
                self._case.brought_back.pop(row, None)
                if not follows:
                    self._case.deleted.add(row)
                self.removed.add(row)
                self.expected = {cell: value for cell, value in self.expected.items() if cell[:2] != row}
                continue
            self.removed.discard(row)
            self.expected.update({
                (*row, key): value for key, value in change.after.items()
                if key not in FILLED[change.sheet] and (change.before is None or change.before[key] != value)
            })
        if crash is not None:
            raise crash
        self.follow_turning(may_unturn)  # 插隊的一次做好幾件，還沒核對就又去做別的
        return changes


def without_stamps(rows: Rows) -> dict:
    """每一格，除了什麼時候在哪裡改的"""
    return {sheet: {row_id: {**row, **dict.fromkeys(STAMPS)} for row_id, row in found.items()} for sheet, found in rows.items()}


def _row_of(entry: ThrownEntry) -> str:
    """刪掉的那一列"""
    return entry.loan_id or entry.part_id or entry.movement_id or entry.piece_id or entry.concert_id


# 「樂器」那一頁的欄 → 樂器對照的欄
_PAGE_COLUMNS = {
    "name": "name_zh", "english": "name_en", "aliases": "aliases", "chinese": "section_chinese", "western": "section_western",
}
_PAGE_NAMES = {"樂器": "name_zh", "英文": "name_en", "譜上也會寫成": "aliases", "國樂團聲部組": "section_chinese"}


class Live:
    """每一格現在該說得出來的值：沒有人看過它才改掉、也沒有連同它刪掉的"""

    def __init__(self):
        """還沒有人改"""
        self.values: Dict[Tuple[str, str, str], Set[str]] = {}
        self._written: Set[Tuple[str, str, str, Optional[str]]] = set()  # 寫過的、原本就有的每一個值

    def note(self, changes: Sequence[Changed], is_new: bool) -> None:
        """一台電腦改了這些

        Args:
            changes: 改之前是那一台看到的
            is_new: 人打的新的值；改回去的是別人可能早就看過、改掉了的。照樣再切一次、轉過去又轉回來，內容跟以前的一樣，也不算新的
        """
        for sheet, row_id, before, after in changes:
            for key in (before or after or {}).keys() - FILLED[sheet]:
                old, new = (row[key] if row is not None else None for row in (before, after))
                if old == new:
                    continue
                cell = self.values.setdefault((sheet, row_id, key), set())
                cell.discard(old)
                written = sheet, row_id, key, new
                if is_new and before is not None and new and written not in self._written:
                    cell.add(new)
                self._written |= {written, (sheet, row_id, key, old)}  # 原本就有的，之後又變回它也不算新的

    def note_same_row(self, names: Mapping[str, str]) -> None:
        """這幾列換了編號（原本的 → 換成的）：值還是那些"""
        for sheet, row_id, key in [cell for cell in self.values if cell[1] in names]:
            self.values.setdefault((sheet, names[row_id], key), set()).update(self.values.pop((sheet, row_id, key)))

    def reject(self, conflict: Conflict) -> None:
        """人看過 Google 上的，選了不要"""
        for sheet, row_id in conflict.places:
            theirs = conflict.their_row((sheet, row_id)) or {}
            for key in conflict.keys or theirs:
                self.values.get((sheet, row_id, key), set()).discard(theirs.get(key))

    def forget_rows(self, row_ids: Sequence[str]) -> None:
        """人選了這幾列都不要，還打在頁上的也是"""
        self.values = {cell: values for cell, values in self.values.items() if cell[1] not in row_ids}

    def forget(self, piece_id: str) -> None:
        """在試算表上幾個不同的值裡，人選了一個"""
        self.values.pop((SHEET_PIECES, piece_id, "difficulty_level"), None)


class Round(GoogleCoreTestCase):
    """一輪：兩台電腦同一個譜庫"""

    always_cuts_in = False

    def computer(self, name: str = "這台", files=None) -> CatalogCore:
        """同 GoogleCoreTestCase，寫進試算表之前可能被另一台插隊"""
        def connect() -> CatalogService:
            """接上那個譜庫"""
            sheets = self.sheets.connected()
            write = sheets.write_cells

            def write_after_the_other(change) -> None:
                """讀過了、還沒寫"""
                self.let_the_other_in(name)
                write(change)
            sheets.write_cells = write_after_the_other
            return self.connect(sheets)
        core = self.opened(name, files, Remote(connect, self.jobs))
        merge = core._reconciled

        def merge_and_note(base, remote, tabs):
            """兩台各替同一處加了一列總譜的，這一台的換成同一列了"""
            names = shared_scores(base, core._state.rows, remote)
            found = merge(base, remote, tabs)
            if names:
                self.live.note_same_row(names)
                self.brought_back = {(sheet, names.get(row_id, row_id)): row for (sheet, row_id), row in self.brought_back.items()}
                for computer in getattr(self, "computers", ()):
                    computer.note_same_row(names)
            return found
        core._reconciled = merge_and_note
        join = core._join_plain_twins
        core._join_plain_twins = lambda: self.join_plain_twins(name, core, join)
        return core

    def join_plain_twins(self, name: str, core: CatalogCore, join: Callable[[], None]) -> None:
        """不必問就併成一首的（兩台放的檔一樣，或還沒有譜）：自己那一首填過的，都要在留著的那一首

        Args:
            name: 哪一台
            core: 它的譜庫核心
            join: 真的去併
        """
        before = core._state.rows
        join()
        after = core._state.rows
        gone = {sheet: [row for row_id, row in before[sheet].items() if row_id not in after[sheet]] for sheet in CORE_SHEETS}
        pieces = {row["id"]: core.joined_into(row["id"]) for row in gone[SHEET_PIECES]}
        editions = {row["id"]: pieces[row["piece_id"]] for row in gone[SHEET_EDITIONS]}
        for sheet, keys in (
            (SHEET_PIECES, ("notes", "genre", "opus", "instrumentation")), (SHEET_EDITIONS, ("publisher", "notes", "year", "not_for_loan")),
            (SHEET_PARTS, ("notes", "headcount_min", "md5")),
        ):
            for row in gone[sheet]:
                target = pieces[row["id"]] if sheet == SHEET_PIECES else editions[row["id" if sheet == SHEET_EDITIONS else "edition_id"]]
                kept = {each["id"] for each in after[SHEET_EDITIONS].values() if each["piece_id"] == target}
                there = [
                    each for each in after[sheet].values()
                    if target in (each["id"], each.get("piece_id")) or each.get("edition_id") in kept
                ]
                for key in keys:
                    self.assertTrue(not row[key] or row[key] in {each[key] for each in there}, f"併成一首之後少了 {sheet} {key}")
        changes = [
            Changed(sheet, row_id, before[sheet].get(row_id), after[sheet].get(row_id)) for sheet in CORE_SHEETS
            for row_id in dict.fromkeys((*before[sheet], *after[sheet])) if before[sheet].get(row_id) != after[sheet].get(row_id)
        ]
        self.note_places(before, after, changes)
        for computer in getattr(self, "computers", ()):
            computer.note_joined(changes, is_mine=computer.name == name)
        self.live.note(changes, is_new=False)

    def setUp(self):
        super().setUp()
        self.nonsense: Dict[str, str] = {}  # 頁上哪一列 → 人打在時長那一格、看不懂的
        self.has_wiped = False
        self.placed: Dict[str, str] = {}    # 人在 Drive 上搬到自己資料夾的檔 → 那個資料夾
        self.made: List[str] = []           # 人在 Drive 上建的資料夾
        self.dropped: Set[str] = set()      # 其中後來在泠靈裡拿掉過的
        self.called: Dict[str, str] = {}    # 人在 Drive 上自己取的名稱
        self.brought_back: Dict[Tuple[str, str], Mapping[str, str]] = {}  # 整張不見、有人選了放回去的每一列；之後有人不要的不算
        self.deleted: Set[Tuple[str, str]] = set()       # 有人刪過的每一列
        self.theirs: Dict[str, tuple] = {}  # 人上次動過 Drive 之後，譜庫外面有什麼
        self.moved_out: Dict[str, str] = {}  # 人整個搬到譜庫外面的 → 原本在哪裡
        self.stirred: Set[str] = set()      # 人搬過、丟過的，連同裡面的
        self.kinds: Dict[str, str] = {}     # 後來加的聲部 → 加的時候是哪種樂器
        self.said: Set[str] = set()         # 打在已經刪掉的那一筆上，泠靈說過沒有收的
        self.from_before: List[str] = []    # 以前的版本建的那一首
        self.old_folders: Set[str] = set()  # 兩台都還沒打開時就在的資料夾
        self.taken_off: Set[str] = set()    # 從譜庫拿掉過的檔
        self.belongs: Dict[str, Set[str]] = {}  # 人放過、移過的每一份內容 → 在哪幾首待過

    def go(self, seed: int, steps: int = STEPS, around: Mapping[str, float] = MappingProxyType({})) -> None:
        """亂做 steps 步，每一步之後都核對，再等到都送完

        Args:
            seed: 第幾輪：每一步做什麼由它決定
            steps: 做幾步
            around: 背後與別處發生的（do）
        """
        self.chance, self.live = random.Random(seed), Live()
        self.cuts, self.is_cutting_in, self.cut_ins = 0, True, itertools.count(1000)  # 兩台都打開之前不插隊
        self.build_from_before()
        self.computers = [
            Computer(self, "甲", ("notes", "genre"), lambda number: number % 2 == 0),
            Computer(self, "乙", ("opus", "instrumentation"), lambda number: number % 2 == 1),
        ]
        self.do(steps, around)
        self.sync()
        for each in self.computers:
            each.check("都送完了")
            self.check_the_same(each)
        if self.theirs:
            self.assert_theirs_unchanged(self.theirs)
        self.check_drive()
        self.check_the_loans()
        self.assert_trash_is_right(self.stirred)

    def go_moving_out(self, seed: int, steps: int = STEPS) -> None:
        """有人一直在 Drive 上把譜與資料夾搬走、丟掉、搬回來；人自己的一個都沒有動，譜庫照樣送得完"""
        self.go(seed, steps, {"step": 3, "wait": 3, "lose_request": 1, "cut_in": 1, "move_out": 3})

    def go_cutting_in(self, seed: int, steps: int = STEPS) -> None:
        """同 go，每次寫入之前有一半的時候被另一台插隊"""
        self.always_cuts_in = True
        self.go(seed, steps)

    def go_over_each_other(self, seed: int, steps: int = STEPS) -> None:
        """同上，兩台改同樣的幾格、換同一份譜、刪掉別台正在改的；沒有人選，最後看兩邊的是不是都還在

        Args:
            seed: 第幾輪
            steps: 做幾步
        """
        self.chance, self.live = random.Random(seed), Live()
        self.cuts, self.is_cutting_in, self.cut_ins = 0, True, itertools.count(1000)  # 兩台都打開之前不插隊
        self.build_from_before()
        self.computers = [Computer(self, name, ("notes", "genre"), lambda _number: True, shares=True) for name in ("甲", "乙")]
        self.do(steps)
        self.sync()
        google = {sheet: self.kept_on_google(sheet) for sheet in CORE_SHEETS}
        for row in google[SHEET_PARTS].values():  # 譜的內容以 Drive 上的為準，不看試算表怎麼寫
            if row["drive_file_id"]:
                row["md5"] = self.google.drive.file(row["drive_file_id"]).md5
            # 有內容的那一台刪掉了它、還在等人選的，選好才傳
            waits = any(row["id"] in undecided_rows(self.kept(each.core).conflicts, SHEET_PARTS, "md5") for each in self.computers)
            self.assertTrue(row["drive_file_id"] or not row["md5"] or waits, f"有譜卻一直沒有傳 {row['id']}")
        self.check_nothing_is_loose(google, "Google")
        self.check_every_score_is_where_it_was_put(google, "Google")
        for each in self.computers:
            self.check_nothing_is_loose(each.rows, each.name)
            self.check_every_score_is_where_it_was_put(each.rows, each.name)
            self.check_what_is_asked(each, google)
        everywhere = [google, *(each.rows for each in self.computers)]
        movements = {"", *(row_id for rows in everywhere for row_id in rows[SHEET_MOVEMENTS])}
        for (sheet, row_id, key), values in self.live.values.items():
            if key == "movement_id":  # 樂章不在了的算整首的
                values = values & movements
            found = {rows[sheet][row_id][key] for rows in everywhere if row_id in rows[sheet]}
            self.assertLessEqual(values, found, f"無聲不見了 {sheet} {row_id} {key}")

    def go_on_the_sheet(self, seed: int, steps: int = STEPS) -> None:
        """有人一直在試算表上改、加列、刪列、打看不懂的值，也刪掉過整張工作表；兩台都會改到同一處，要選的隨便選、收進來的隨便改回去。

        沒有人選過、改掉過的值不能不見，刪掉列不等於從譜庫刪除，看不懂的留在原處；都選完之後兩台跟 Google 一模一樣。

        Args:
            seed: 第幾輪
            steps: 做幾步
        """
        self.chance, self.live = random.Random(seed), Live()
        self.cuts, self.is_cutting_in, self.cut_ins = 0, True, itertools.count(1000)  # 兩台都打開之前不插隊
        self.build_from_before()
        self.computers = [Computer(self, name, ("notes", "genre"), lambda _number: True, shares=True) for name in ("甲", "乙")]
        if self.chance.random() < 0.5:  # 已經借出過幾次，其中一次的版本後來刪掉了
            for number in range(3):
                self.computers[0].lend(-number)
            self.jobs.advance(60)
            self.computers[0].remove_lent(0)
            self.jobs.advance(60)
        self.do(steps, {
            "step": 4, "wait": 4, "lose_request": 1, "type_on_page": 4, "type_instrument": 1, "type_nonsense": 1, "add_row": 1,
            "remove_row": 1, "wipe": 0.3, "cut_in": 1, "on_drive": 1, "type_on_concert": 3, "type_concert_nonsense": 1,
            "add_concert_row": 1, "remove_concert_row": 0.5,
            "type_on_loan": 3, "add_loan_row": 0.7, "remove_loan_row": 0.5,
        }, {"choose": 4, "put_back": 2, "retype": 1, "answer_offline": 1, "seen": 1, "look": 3})
        self.settle()
        for each in self.computers:
            self.check_the_same(each)
        for (sheet, row_id, key), values in self.live.values.items():
            row = self.computers[0].rows[sheet].get(row_id)
            if key == "movement_id":  # 樂章不在了的算整首的
                values = values & {"", *self.computers[0].rows[SHEET_MOVEMENTS]}
            self.assertLessEqual(values - self.said, {row[key]} if row else set(), f"無聲不見了 {sheet} {row_id} {key}")
        rows = self.computers[0].rows
        for (sheet, row_id), row in self.brought_back.items():
            has_place = all(owner_id in rows[name] for name, owner_id in owners_of(sheet, row))
            if has_place and (sheet, row_id) not in self.deleted:
                self.assertIn(row_id, rows[sheet], f"選了放回去的不見了 {sheet}")
        self.check_the_concert_page()
        self.check_the_loans()
        page = {row[1]: row for row in self.sheets.rows(SHEET_OVERVIEW)[1:] if len(row) > 1}
        for row_id, text in self.nonsense.items():
            if row_id in page and text not in self.said:
                self.assertIn(text, page[row_id], "看不懂的不在原處了")

    def go_over_one_item(self, seed: int, steps: int = STEPS) -> None:
        """兩台一直改同一場的同一套：指揮、加樂章、拿掉、換先後。每次收進來之後一項只問一次，選完兩台跟 Google 一模一樣

        Args:
            seed: 第幾輪
            steps: 做幾步
        """
        self.chance, self.live = random.Random(seed), Live()
        self.cuts, self.is_cutting_in, self.cut_ins = 0, True, itertools.count(1000)
        core = self.started("開演出的")
        suite = next(each for each in core.view.pieces if each.movements)
        for number, name in enumerate(("秋", "冬"), start=len(suite.movements) + 1):
            core._change(lambda edits: edits.add(SHEET_MOVEMENTS, {
                "piece_id": suite.id, "movement_number": str(number), "name": name, "sort_order": str(number),
            }))
        concert = core.add_concert("夏季公演", "2027-07-17", "中山堂")
        movements = next(each for each in core.view.pieces if each.id == suite.id).movements
        core.add_to_program(concert, [Pick(suite.id, each.id, conductor=self.chance.choice(CONDUCTORS[:2])) for each in movements[:3]])
        self.jobs.advance(120)
        core.stop()
        self.computers = [Computer(self, name, ("notes",), lambda _number: True, shares=True) for name in ("甲", "乙")]
        for each in self.computers:
            each.only_concert = concert
        self.jobs.advance(60)
        self.do(steps, {"step": 3, "wait": 3, "lose_request": 1, "look_now": 2}, actions={
            "set_conductor": 6, "set_credits": 1, "add_movement": 2, "move_in_program": 2, "remove_from_program": 1, "undo": 2, "redo": 1,
            "choose_for_item": 3, "put_back": 1, "reopen": 0.5,
        })
        self.settle()
        for each in self.computers:
            self.assert_same_as_google(each.core)

    def look_now(self, _step: int) -> None:
        """兩台都看過、送完"""
        for each in self.computers:
            each.core.start()
            self.jobs.advance(60)

    def check_items_are_asked_once(self) -> None:
        """曲目單的一項，指揮、獨奏各最多問一次：拆開又併回去的、選過又復原的也是。兩邊每個樂章都一樣的沒有什麼可以選，不問"""
        for computer in self.computers:
            asked = [each for each in computer.conflicts if each.is_shared]
            for each in asked:
                sides = sides_of_item(each, computer.rows).values()
                self.assertTrue(any(mine != theirs for mine, theirs in sides), f"{computer.name}問的兩邊一樣 {each.keys} {each.row_ids}")
            for item in items_in(computer.rows, {row["concert_id"] for row in computer.rows[SHEET_PERFORMANCES].values()}):
                for key in ITEM_COLUMNS:
                    here = [each for each in asked if each.keys == (key,) and not set(item).isdisjoint(each.row_ids)]
                    self.assertLessEqual(len(here), 1, f"{computer.name}的一項問了好幾次 {key} {item}")

    def build_from_before(self) -> None:
        """一半的時候，譜庫裡先有以前的版本建的一首，三個樂章各有兩個聲部、一份譜，版本工作表沒有記樂章的資料夾是哪一個"""
        if self.chance.random() < 0.5:
            self.build_one_from_before()
        self.old_folders = {each.id for each in self.google.drive.everything() if each.is_folder}

    def build_one_from_before(self) -> None:
        """以前的版本建的那一首"""
        core, title = self.started("以前的"), "以前第一首"
        self.from_before = [self.import_into(core, score_folder(self.outside, title, f"01-{title}-梆笛.pdf", f"02-{title}-二胡.pdf"))]
        piece = core.view.piece(self.from_before[0])

        def plan(edits) -> None:
            """三個只有編號的樂章"""
            for number in ("1", "2", "3"):
                movement = edits.add(SHEET_MOVEMENTS, {"piece_id": piece.id, "movement_number": number, "sort_order": number})
                for place, voice in enumerate(("梆笛", "二胡"), start=1):
                    edits.add(SHEET_PARTS, {
                        "edition_id": piece.edition_id, "movement_id": movement, "instrument_name": voice, "sort_order": str(place),
                        "md5": piece.voices[0].md5 if place == 1 else "",
                    })
        core._change(plan)
        self.jobs.advance(120)
        core.stop()
        for number, line in enumerate(self.sheets.rows(SHEET_EDITIONS), start=1):
            if number > 1 and any(line):
                self.sheets.set_cell(SHEET_EDITIONS, self.sheets.cell_of(SHEET_EDITIONS, "樂章資料夾 ID", number), "")
        self.sheets.touch()

    def hear(self) -> None:
        """記下泠靈說過「打了這個，那一筆已經刪掉了」的"""
        self.said |= {each.typed for one in self.computers for each in one.core.elsewhere.unread if each.source is None}

    def settle(self) -> None:
        """都讀過、要選的都選完、都送完"""
        for _round in range(30):
            self.sync()
            asking = [each for each in self.computers if each.core.elsewhere.to_choose]
            if not asking:
                self.sync()  # 等另一台選好才合得起來的，那時才送
                asking = [each for each in self.computers if each.core.elsewhere.to_choose]
            if not asking:
                return
            asking[0].choose(0)
        self.fail(f"選不完 {[each.core.elsewhere.to_choose for each in self.computers]}")

    def do(
        self, steps: int, around: Mapping[str, float] = MappingProxyType({}), more: Mapping[str, float] = MappingProxyType({}),
        actions: Mapping[str, float] = MappingProxyType(Computer.ACTIONS),
    ) -> None:
        """亂做 steps 步，每一步之後都核對，最後等兩分鐘

        Args:
            steps: 做幾步
            around: 背後與別處發生的 → 多常發生；省略時是沒有人在頁上改的那幾種
            more: 電腦上多做的
            actions: 電腦上平常做的
        """
        around = around or {"step": 3, "wait": 3, "lose_request": 2, "type": 1, "cut_in": 1, "on_drive": 1}
        self.is_cutting_in = False
        names, often = zip(*{**actions, **more, **around}.items())
        for step in range(steps):
            computer, (name,) = self.chance.choice(self.computers), self.chance.choices(names, often)
            getattr(self if name in around else computer, name)(step)
            self.hear()
            if name in ("on_drive", "move_out"):
                self.theirs = self.outside_library()
            if self.theirs:
                self.assert_theirs_unchanged(self.theirs)
            for each in self.computers:
                each.check(f"第 {step} 步 {computer.name} {name}")
                self.check_what_it_says(each)
            self.check_items_are_asked_once()
        self.google.stop_failing()
        self.cuts, self.always_cuts_in = 0, False
        for each in self.computers:
            each.rest()
        self.jobs.advance(120)
        for each in self.computers:
            each.check("等了兩分鐘")
            self.check_what_it_says(each)

    def sync(self) -> None:
        """兩台都再讀幾次、送完：看得到另一台後來送的，看到之後又接著傳的也要看得到。之後就安靜下來，不會一直問 Google"""
        for _again in range(4):
            for each in self.computers:
                each.core.start()
            self.jobs.advance(120)
            self.hear()
            for each in self.computers:
                each.follow_turning()  # 同步時才存好的
        requests = self.google.requests
        self.jobs.advance(3600)
        self.assertEqual(self.google.requests, requests, "沒有事了還一直送請求")

    # --- 背後與別處發生的 ---

    def step(self, _step: int) -> None:
        """背後做下一件"""
        if self.jobs.busy:
            self.jobs.step()

    def wait(self, _step: int) -> None:
        """過一會兒"""
        self.jobs.advance(self.chance.choice((0.5, 1, 3, 12)))

    def lose_request(self, _step: int) -> None:
        """接下來有一個請求失敗，或做到了但沒收到回應"""
        kind = self.chance.choice(FAILURES)
        self.google.fail_at(self.google.requests + self.chance.randint(1, 5), kind, applied=self.chance.random() < 0.6)

    def type(self, step: int) -> None:
        """人在試算表上改一首的難度"""
        self.sheets.set_cell(SHEET_PIECES, self.sheets.cell_of(SHEET_PIECES, "難度", self.chance.randint(2, 5)), str(step))

    def move_out(self, step: int) -> None:
        """有人把一份譜、一個樂章、版本或整首的資料夾搬到譜庫外面，有時候接著丟掉；或把以前搬走的搬回來、直接丟掉譜庫裡的"""
        drive, chance = self.google.drive, self.chance
        inside = sorted(
            (each for each in drive.everything() if self.is_in_library(each.id) and not each.trashed and each.name != "樂譜"),
            key=lambda each: each.id,
        )
        picked = [each for each in inside if each.is_folder == (chance.random() < 0.6)] or inside
        back = [item_id for item_id, home in self.moved_out.items() if self.is_in_library(home) and not self.is_in_library(item_id)]
        what = chance.random()
        if back and what < 0.2:
            item_id = chance.choice(back)
            drive.move(item_id, self.moved_out[item_id])
        elif picked:
            item = chance.choice(picked)
            self.stirred |= {item.id, *(each.id for each in inside if self.is_under(each.id, item.id))}
            if what < 0.4:
                drive.trash(item.id)
            else:
                self.moved_out[item.id] = item.parents[0]
                misc = next(each.id for each in drive.everything() if each.name == "雜項")
                drive.move(item.id, misc if chance.random() < 0.3 else drive.add_folder(f"我的{step}"))
                if chance.random() < 0.4:
                    drive.trash(item.id)

    def is_under(self, item_id: str, folder_id: str) -> bool:
        """在一個資料夾底下，不管隔幾層"""
        items = self.google.drive._items
        while item_id in items:
            item_id = next(iter(items[item_id].parents), "")
            if item_id == folder_id:
                return True
        return False

    def on_drive(self, step: int) -> None:
        """有人直接在 Drive 上建資料夾、把一份譜搬進去，或自己取檔名、資料夾名稱"""
        rows = {sheet: self.kept_on_google(sheet) for sheet in (SHEET_EDITIONS, SHEET_PARTS)}
        drive = self.google.drive
        parts = [
            (part["drive_file_id"], rows[SHEET_EDITIONS][part["edition_id"]]["drive_folder_id"]) for part in rows[SHEET_PARTS].values()
            if part["drive_file_id"] and part["edition_id"] in rows[SHEET_EDITIONS] and not drive.is_trashed(part["drive_file_id"])
        ]
        parts = [(file_id, home) for file_id, home in parts if home and not drive.is_trashed(home) and file_id not in self.placed]
        if not parts:
            return
        file_id, home = self.chance.choice(parts)
        if self.chance.random() < 0.5:
            is_theirs = self.chance.random() < 0.3  # 譜庫外面的，名稱也不改
            made = drive.add_folder(f"人建的{step}", ROOT if is_theirs else home)
            if is_theirs:
                self.called[file_id] = drive.file(file_id).name
            drive.move(file_id, made)
            self.placed[file_id] = made
            self.made.append(made)
        else:
            folder_id = drive.file(file_id).parents[0]
            renamed = folder_id if folder_id != home and self.chance.random() < 0.5 else file_id
            drive.call(renamed, f"人取的{step}")
            self.called[renamed] = f"人取的{step}"

    def forget_what_is_dropped(self, changes: Sequence[Changed]) -> None:
        """人在泠靈裡把自己搬走、取過名稱的那一份拿掉了：拿回來的還在那裡，再放上來的照泠靈的放，兩種都對"""
        for sheet, _row_id, before, after in changes:
            file_id = before["drive_file_id"] if sheet == SHEET_PARTS and before is not None else ""
            if file_id and file_id != (after or {}).get("drive_file_id"):
                self.taken_off.add(file_id)
                if file_id in {*self.placed, *self.called}:
                    self.dropped.add(file_id)

    def cut_in(self, _step: int) -> None:
        """下一次有一台要寫進試算表之前，另一台插隊"""
        self.cuts += 1

    def let_the_other_in(self, name: str) -> None:
        """name 那一台讀過了、要寫之前：輪到插隊時，另一台改一件事，整個送完；有時候是同一台的人又改了

        Args:
            name: 正要寫的
        """
        if self.is_cutting_in or not (self.cuts or self.always_cuts_in and self.chance.random() < 0.5):
            return
        self.is_cutting_in, self.cuts = True, max(self.cuts - 1, 0)
        who = self.chance.choice([*self.computers, next(each for each in self.computers if each.name != name)])
        action = self.chance.choice((
            "edit", "replace_score", "remove_voice", "remove_piece", "add_piece", "add_piece", "several", "undo", "redo",
        ))
        try:
            getattr(who, action)(next(self.cut_ins))
            queued = self.jobs.queued
            if who.name != name:
                who.core.send_now()
            if self.jobs.queued > queued:
                self.jobs.step_newest()
        finally:
            self.is_cutting_in = False

    # --- 人在給人看的頁上做的 ---

    def rows_on_page(self) -> Dict[int, str]:
        """曲目總覽裡泠靈寫過的每一列：第幾列 → 編號"""
        pieces = {row["id"] for row in self.rows_of(SHEET_PIECES)}
        known = {*pieces, *(row["id"] for row in self.rows_of(SHEET_EDITIONS) if row["piece_id"] in pieces)}
        return {
            number: row[1] for number, row in enumerate(self.sheets.rows(SHEET_OVERVIEW), start=1) if len(row) > 1 and row[1] in known
        }

    def piece_of_row(self, row_id: str) -> str:
        """曲目總覽的一列是哪一首"""
        everywhere = [self.rows_of(SHEET_EDITIONS), *(each.rows[SHEET_EDITIONS].values() for each in self.computers)]
        return next((row["piece_id"] for rows in everywhere for row in rows if row["id"] == row_id), row_id)

    def on_page(self, number: int, column: str, page: str = SHEET_OVERVIEW) -> str:
        """頁上的一格現在寫什麼"""
        name = self.sheets.cell_of(page, column, number)
        row = self.sheets.rows(page)[number - 1]
        index = ord(name[0]) - ord("A")
        return str(row[index]) if index < len(row) else ""

    def touch(self) -> None:
        """試算表改過了"""
        self.sheets.touch()

    def type_on_page(self, step: int) -> None:
        """在頁上改一首的難度"""
        rows = self.rows_on_page()
        if not rows:
            return
        number = self.chance.choice(list(rows))
        cell = self.live.values.setdefault((SHEET_PIECES, self.piece_of_row(rows[number]), "difficulty_level"), set())
        cell.discard(self.on_page(number, "難度"))
        cell.add(f"難{step}")
        self.sheets.set_cell(SHEET_OVERVIEW, self.sheets.cell_of(SHEET_OVERVIEW, "難度", number), f"難{step}")
        self.touch()

    def type_instrument(self, step: int) -> None:
        """在「樂器」那一頁一次改一種的好幾格，或打不能用的：別種樂器的寫法、沒有這個聲部組、空白的全名"""
        header, *rows = self.sheets.rows(SHEET_INSTRUMENTS_PAGE) or [[]]
        numbers = [number for number, row in enumerate(rows, start=2) if len(row) > 1 and row[1]]
        if numbers:
            number = self.chance.choice(numbers)
            row, live = [*rows[number - 2], *[""] * len(header)], self.live.values
            texts = {"樂器": f"頁{step}琴", "英文": f"頁{step}E", "譜上也會寫成": f"頁{step}種寫法", "國樂團聲部組": self.chance.choice(("彈撥", "拉弦"))}
            if self.chance.random() < 0.4:
                name, text = self.chance.choice((("譜上也會寫成", "革胡"), ("國樂團聲部組", "不知道"), ("樂器", "")))
                changed = {name: text}
            else:
                changed = {name: texts[name] for name in self.chance.sample(sorted(texts), self.chance.randint(1, len(texts)))}
            for name, text in changed.items():
                shown, column = row[header.index(name)], (SHEET_INSTRUMENTS, row[1], _PAGE_NAMES[name])
                live[column] = {value for value in live.get(column, ()) if value not in shown}  # 人看著它改掉的
                if name in ("樂器", "英文") and text == texts[name]:  # 別的寫法連同存的名稱一起寫、聲部組常常一樣，不逐字看
                    live[column].add(text)
                self.sheets.set_cell(SHEET_INSTRUMENTS_PAGE, self.sheets.cell_of(SHEET_INSTRUMENTS_PAGE, name, number), text)
            self.touch()

    def type_nonsense(self, step: int) -> None:
        """在頁上的時長打看不懂的；有哪一台改了那一首的時長、樂章還沒送到的時候不打，送到時那一格就換成新的"""
        rows, google = self.rows_on_page(), {sheet: self.kept_on_google(sheet) for sheet in (SHEET_DURATIONS, SHEET_MOVEMENTS)}
        number = self.chance.choice(list(rows)) if rows else 0
        piece_id = self.piece_of_row(rows[number]) if rows else ""

        def seen(each: Rows) -> list:
            """那一首的時長與樂章"""
            return [
                sorted((row["id"], row.get("seconds", ""), row.get("movement_id", "")) for row in each[sheet].values() if row["piece_id"] == piece_id)
                for sheet in google
            ]
        if rows and all(seen(each.rows) == seen(google) for each in self.computers):
            over = self.on_page(number, "時長")  # 那一列可能換過編號，打在上面的看文字認
            self.nonsense = {row_id: text for row_id, text in self.nonsense.items() if text != over}
            self.sheets.set_cell(SHEET_OVERVIEW, self.sheets.cell_of(SHEET_OVERVIEW, "時長", number), f"很久{step}")
            self.nonsense[rows[number]] = f"很久{step}"
            self.touch()

    def retyped(self, computer: Computer, item, text: str) -> None:
        """人在泠靈裡重打了：什麼時候送到、送到時那一格是不是又改過說不準，之後不核對它。看得懂的，換掉的是那一台看得到的時長"""
        row_id = item.source.spot.row_id
        self.nonsense.pop(row_id, None)
        for duration_id, row in computer.rows[SHEET_DURATIONS].items() if ":" in text else ():
            if row["piece_id"] == self.piece_of_row(row_id):
                self.live.values.get((SHEET_DURATIONS, duration_id, "seconds"), set()).discard(row["seconds"])

    def note_what_goes_along(self, changes: Sequence[Changed], unread: Set[str]) -> None:
        """有人刪掉那一首：頁上那一格看不懂的跟著不見。列出來之後在泠靈裡改了時長的（連同樂章的，整首是加起來的），換成新的；還沒列出來就改的不能蓋掉

        Args:
            changes: 改了什麼
            unread: 改的那一台當時列著的，看不懂的字
        """
        changed = {
            side["piece_id"] for change in changes for side in (change.before, change.after) if side
            and (change.sheet == SHEET_DURATIONS or change.sheet == SHEET_MOVEMENTS and None in (change.before, change.after))
        }
        gone = {change.row_id for change in changes if change.sheet in (SHEET_PIECES, SHEET_EDITIONS) and change.after is None}
        self.nonsense = {
            row_id: text for row_id, text in self.nonsense.items()
            if row_id not in gone and (piece_id := self.piece_of_row(row_id)) not in gone and not (piece_id in changed and text in unread)
        }

    def add_row(self, step: int) -> None:
        """在頁上加一首"""
        self.sheets.type_cells(SHEET_OVERVIEW, 曲名=f"頁上第{step}首", 難度="簡單")
        self.touch()

    def remove_row(self, _step: int) -> None:
        """在頁上刪掉一列：譜庫裡的還在；那一列還沒收進的字跟著不見"""
        rows = self.rows_on_page()
        if rows:
            number = self.chance.choice(list(rows))
            self._lose(number, rows[number])
            self.sheets.remove_row(SHEET_OVERVIEW, number)
            self.touch()

    # 演出頁：場地是那一場的（在哪一列改都是改那一場），備註是那一列的，這兩欄打的不能無聲不見

    def concert_rows(self) -> Dict[int, str]:
        """演出頁上泠靈寫過的每一列：第幾列 → 編號"""
        known = {row["id"] for row in self.rows_of(SHEET_PERFORMANCES)}
        rows = enumerate(self.sheets.rows(SHEET_PERFORMANCES_PAGE), start=1)
        return {number: row[1] for number, row in rows if len(row) > 1 and row[1] in known}

    def concert_of_row(self, row_id: str) -> List[str]:
        """演出頁的一列與它是哪一場"""
        everywhere = [{row["id"]: row for row in self.rows_of(SHEET_PERFORMANCES)}, *(each.rows[SHEET_PERFORMANCES] for each in self.computers)]
        return [row_id, *{rows[row_id]["concert_id"] for rows in everywhere if row_id in rows}]

    def _type_cell(self, number: int, column: str, text: str) -> None:
        """在演出頁打一格"""
        self.sheets.set_cell(SHEET_PERFORMANCES_PAGE, self.sheets.cell_of(SHEET_PERFORMANCES_PAGE, column, number), text)
        self.touch()

    def type_on_concert(self, step: int) -> None:
        """在演出頁改一格"""
        rows = self.concert_rows()
        if not rows:
            return
        number, column = self.chance.choice(list(rows)), self.chance.choice(
            ("備註", "備註", "場地", "指揮", "獨奏", "節目序", "日期", "演出名稱", "樂章", "這場人數"),
        )
        if column == "備註":
            cell = self.live.values.setdefault((SHEET_PERFORMANCES, rows[number], "notes"), set())
            cell.discard(self.on_page(number, column, SHEET_PERFORMANCES_PAGE))
            cell.add(f"註{step}")
        self._saw(rows[number], column)
        self._type_cell(number, column, {
            "節目序": str(step % 7), "日期": f"2027/9/{step % 28 + 1}", "樂章": "", "這場人數": self._counts_typed(rows[number]),
            "備註": f"註{step}",
        }.get(column, f"表{step}"))

    def _counts_typed(self, row_id: str) -> str:
        """看得懂的這場人數：那一首的兩個聲部；有時清空。打得對不對在 tests/test_concerts_sheet_random.py 看"""
        stage = self.computers[0].core.view.concerts.stage(row_id)
        names = list(dict.fromkeys(voice.name for voice in stage.voices)) if stage else []
        chosen = self.chance.sample(names, min(len(names), self.chance.randint(0, 2)))
        return "、".join(f"{name} {self.chance.choice(('不用', '3', '6-8'))}" for name in chosen)

    def _saw(self, row_id: str, column: str) -> None:
        """在演出頁改一格的人看過原本寫什麼：那一場的、那一項的、那一首的這場人數，換掉了不算無聲不見"""
        _row, *concerts = self.concert_of_row(row_id)
        everywhere = [{row["id"]: row for row in self.rows_of(SHEET_PERFORMANCES)}, *(each.rows[SHEET_PERFORMANCES] for each in self.computers)]
        program = {each for rows in everywhere for each, row in rows.items() if row["concert_id"] in concerts}
        counts = {
            each for one in self.computers for each, row in one.rows[SHEET_CONCERT_HEADCOUNTS].items() if row["performance_id"] == row_id
        }
        key = {"日期": "date", "場地": "venue", "演出名稱": "name", "指揮": "conductor", "獨奏": "soloist", "樂章": "movement_id"}.get(column)
        places = concerts if key in ("date", "venue", "name") else [row_id] if key == "movement_id" else program
        self.live.values = {
            (sheet, each, name): values for (sheet, each, name), values in self.live.values.items()
            if not (name == key and each in places or column in ("樂章", "這場人數") and each in counts)
        }

    def type_concert_nonsense(self, step: int) -> None:
        """在演出頁打看不懂的；哪天打對了就換掉，只看兩台都不因此停下來"""
        rows = self.concert_rows()
        if rows:
            column = self.chance.choice(("這場人數", "日期", "節目序", "樂章", "曲名"))
            self._type_cell(self.chance.choice(list(rows)), column, f"看不懂{step}")

    def add_concert_row(self, step: int) -> None:
        """在演出頁加一列"""
        titles = [row["title"] for row in self.rows_of(SHEET_PIECES)]
        if titles:
            self.sheets.type_cells(
                SHEET_PERFORMANCES_PAGE, 日期=self.chance.choice(("2027-07-17", "")), 曲名=self.chance.choice(titles),
                場地=self.chance.choice(("中山堂", "")), 備註=f"加{step}",
            )
            self.touch()

    def remove_concert_row(self, _step: int) -> None:
        """在演出頁刪掉一列：譜庫裡的還在，還沒收進的字跟著不見"""
        rows = self.concert_rows()
        if rows:
            number = self.chance.choice(list(rows))
            typed = self.on_page(number, "備註", SHEET_PERFORMANCES_PAGE)
            if typed != next(row["notes"] for row in self.rows_of(SHEET_PERFORMANCES) if row["id"] == rows[number]):
                self.live.values.get((SHEET_PERFORMANCES, rows[number], "notes"), set()).discard(typed)
            self.sheets.remove_row(SHEET_PERFORMANCES_PAGE, number)
            self.touch()

    def check_the_concert_page(self) -> None:
        """演出頁每一列的演出名稱、場地與指揮都跟譜庫一樣；打著看不懂的那一列只看這三欄"""
        concerts = {row["id"]: row for row in self.rows_of(SHEET_CONCERTS)}
        wanted = {
            row["id"]: (concerts[row["concert_id"]]["name"], concerts[row["concert_id"]]["venue"], row["conductor"])
            for row in self.rows_of(SHEET_PERFORMANCES)
        }
        self.assertEqual({
            row_id: tuple(self.on_page(number, column, SHEET_PERFORMANCES_PAGE) for column in ("演出名稱", "場地", "指揮"))
            for number, row_id in self.concert_rows().items()
        }, wanted)

    def loan_rows(self) -> Dict[int, str]:
        """外借頁上泠靈寫過的每一列：第幾列 → 編號"""
        known = {row["id"] for row in self.rows_of(SHEET_LOANS)}
        rows = enumerate(self.sheets.rows(SHEET_LOANS_PAGE), start=1)
        return {number: row[1] for number, row in rows if len(row) > 1 and row[1] in known}

    def type_on_loan(self, step: int) -> None:
        """在外借頁改一格，備註最常；日期有時看不懂，版本有時不是那一首的。那一首已經刪掉的常常改它的版本"""
        rows = self.loan_rows()
        if not rows:
            return
        labels = [*(row["edition_label"] for row in self.rows_of(SHEET_EDITIONS)), "沒有這一版"]
        editions = {row["id"] for row in self.rows_of(SHEET_EDITIONS)}
        gone = [row["id"] for row in self.rows_of(SHEET_LOANS) if row["edition_id"] not in editions]
        left = [number for number, row_id in rows.items() if row_id in gone]
        if left and self.chance.random() < 0.5:
            self._type_on_loan_page(self.chance.choice(left), "版本", self.chance.choice(labels))
            return
        number, (column, key, text) = self.chance.choice(list(rows)), self.chance.choice((
            *[("備註", "notes", f"借註{step}")] * 3, ("借給誰", "borrower", f"表借{step}"), ("給了什麼", "items", f"{step} 份"),
            ("日期", "date", f"2025/8/{step % 28 + 1}"), ("日期", "", f"看不懂{step}"),
            ("曲名", "", self.chance.choice([row["title"] for row in self.rows_of(SHEET_PIECES)] or [""])),
            ("版本", "", self.chance.choice(labels)),
        ))
        if key:
            values = self.live.values.setdefault((SHEET_LOANS, rows[number], key), set())
            values.discard(self.on_page(number, column, SHEET_LOANS_PAGE))
            values.discard(next(row[key] for row in self.rows_of(SHEET_LOANS) if row["id"] == rows[number]))
            if key == "notes":
                values.add(text)
        self._type_on_loan_page(number, column, text)

    def _type_on_loan_page(self, number: int, column: str, text: str) -> None:
        """在外借頁的一格打字"""
        self.sheets.set_cell(SHEET_LOANS_PAGE, self.sheets.cell_of(SHEET_LOANS_PAGE, column, number), text)
        self.touch()

    def add_loan_row(self, step: int) -> None:
        """在外借頁加一列；曲名有時對不到"""
        titles = [*(row["title"] for row in self.rows_of(SHEET_PIECES)), "沒有這一首"]
        self.sheets.type_cells(
            SHEET_LOANS_PAGE, 日期=self.chance.choice(("2025/9/3", "", f"看不懂{step}")), 曲名=self.chance.choice(titles), 借給誰=f"加借{step}",
        )
        self.touch()

    def remove_loan_row(self, _step: int) -> None:
        """在外借頁刪掉一列：譜庫裡的還在，還沒收進的字跟著不見"""
        rows = self.loan_rows()
        if rows:
            number = self.chance.choice(list(rows))
            typed = self.on_page(number, "備註", SHEET_LOANS_PAGE)
            if typed != next(row["notes"] for row in self.rows_of(SHEET_LOANS) if row["id"] == rows[number]):
                self.live.values.get((SHEET_LOANS, rows[number], "notes"), set()).discard(typed)
            self.sheets.remove_row(SHEET_LOANS_PAGE, number)
            self.touch()

    def check_the_loans(self) -> None:
        """外借頁每一列借給誰、給了什麼跟譜庫一樣；每一筆都看得懂是哪一首，沒有不屬於任何曲目的版本"""
        self.assertEqual([row["id"] for row in self.rows_of(SHEET_EDITIONS) if not row["piece_id"]], [])
        rows = {row["id"]: row for row in self.rows_of(SHEET_LOANS)}
        editions = {row["id"] for row in self.rows_of(SHEET_EDITIONS)}
        self.assertEqual({
            row_id: tuple(self.on_page(number, column, SHEET_LOANS_PAGE) for column in ("借給誰", "給了什麼"))
            for number, row_id in self.loan_rows().items()
        }, {row_id: (row["borrower"], row["items"]) for row_id, row in rows.items()})
        for row in rows.values():
            self.assertTrue(row["edition_id"] in editions or row["piece_title"], f"外借 {row['id']} 看不出是哪一首")
        cleared = [  # 人清掉的照人的空著，每一台都要說得出來（tests/test_loans_on_sheet.py）
            {item.source.spot.row_id for item in each.core.elsewhere.unread if isinstance(item.source, UnreadCell) and not item.typed}
            for each in self.computers
        ]
        for number, row_id in self.loan_rows().items():
            is_told = all(row_id in each for each in cleared)
            self.assertTrue(self.on_page(number, "曲名", SHEET_LOANS_PAGE) or is_told, f"外借頁的 {row_id} 沒有曲名")

    def _lose(self, number: int, row_id: str) -> None:
        """那一列還沒有收進程式用的工作表的字，跟著列不見是人自己做的"""
        piece_id, typed = self.piece_of_row(row_id), self.on_page(number, "難度")
        taken = next((row["difficulty_level"] for row in self.rows_of(SHEET_PIECES) if row["id"] == piece_id), "")
        if typed != taken:
            self.live.values.get((SHEET_PIECES, piece_id, "difficulty_level"), set()).discard(typed)
        self.nonsense.pop(row_id, None)

    def wipe(self, step: int) -> None:
        """刪掉整張程式用的工作表，舊版泠靈打開時補了一張空白的；還沒有電腦讀過的列救不回來，有這種列時不做。常常剛好有人在頁上打了字"""
        if self.chance.random() < 0.7:
            self.type_on_page(step)
        sheet = self.chance.choice((SHEET_PIECES, SHEET_EDITIONS, SHEET_PARTS, SHEET_DURATIONS, SHEET_CONCERTS))
        if {row["id"] for row in self.rows_of(sheet)} - {row_id for each in self.computers for row_id in each.rows[sheet]}:
            return
        here = [each.rows[sheet] for each in self.computers]
        for row in self.rows_of(sheet):  # 只有 Google 上有、還沒有電腦讀過的，是刪掉工作表的人弄丟的
            for key, value in row.items():
                if not any(value == rows.get(row["id"], {}).get(key) for rows in here):
                    self.live.values.get((sheet, row["id"], key), set()).discard(value)
        self.has_wiped = True
        header = self.sheets.rows(sheet)[0]
        self.sheets.delete_tab(sheet)
        self.sheets.create_tab(sheet, [header])
        self.touch()

    def power_off(self) -> None:
        """程式都結束了：排著的背景工作都不做；兩台重新打開"""
        for each in self.computers:
            each.core.stop()
        self.jobs.close()
        self.jobs.closed = False
        for each in self.computers:
            each.open_again("當掉後重開")

    # --- 核對 ---

    def check_what_it_says(self, computer: Computer) -> None:
        """狀態說都傳了，人做過的就真的都在 Google 上；兩台會改到同一處的，別台可能又改掉了，不這樣看"""
        if computer.shares or computer.core.status.kind is not StatusKind.COMPLETE:
            return
        google = {sheet: self.kept_on_google(sheet) for sheet in CORE_SHEETS}
        for (sheet, row_id, key), value in computer.expected.items():
            self.assertIn(row_id, google[sheet], f"{computer.name}說傳好了，Google 上沒有這一列 {sheet}")
            there = google[sheet][row_id][key]
            if key != "md5" or there:  # 舊的泠靈沒有寫內容指紋：Drive 上的在下面看
                self.assertEqual(there, value, f"{computer.name}說傳好了 {sheet} {row_id} {key}")
        for sheet, row_id in computer.removed:
            self.assertNotIn(row_id, google[sheet], f"{computer.name}說傳好了，刪掉的還在 Google 上 {sheet}")
        parts = computer.rows[SHEET_PARTS]
        for part_id in computer.scores:
            self.assertEqual(self.google.drive.file(parts[part_id]["drive_file_id"]).md5, parts[part_id]["md5"], f"{computer.name}說傳好了")

    def check_the_same(self, computer: Computer) -> None:
        """這台電腦的跟 Google 上的一模一樣，狀態也這麼說"""
        status = computer.core.status
        self.assertEqual((status.kind, status.unsent, status.to_choose), (StatusKind.COMPLETE, 0, 0), f"{computer.name} {status}")
        self.assert_same_as_google(computer.core)
        rows = computer.rows
        self.check_nothing_is_loose(rows, computer.name)
        self.check_every_score_is_where_it_was_put(rows, computer.name)
        self.check_the_page()
        if not self.stirred:
            self.check_names(computer)
        if not self.has_wiped:  # 整張工作表不見的那段時間，Google 上本來就有找不到主人的列
            self.check_nothing_is_loose(rows, computer.name)
        for part_id, row in rows[SHEET_PARTS].items():
            if row["md5"]:
                self.assertEqual(self.google.drive.file(row["drive_file_id"]).md5, row["md5"], f"{computer.name}的 {part_id} 在 Drive 上")

    def check_names(self, computer: Computer) -> None:
        """Drive 上的資料夾與檔名都是現在該叫的，每一份在自己的樂章的資料夾裡；人取的、人搬走的照人的。原本就在的檔與資料夾的名稱是舊的
        泠靈取的，不看"""
        rows, drive = computer.rows, self.google.drive
        names, places = DriveNames().of(rows, LOCALE_ZH_TW), {}
        for part_id, row in rows[SHEET_PARTS].items():
            file_id = row["drive_file_id"]
            if not file_id or file_id in self.dropped:
                continue
            edition, file = rows[SHEET_EDITIONS][row["edition_id"]], drive.file(file_id)
            wanted, where = names[edition["piece_id"]], f"{computer.name} {part_id} 在 {self.drive_path(file_id)}"
            if file_id in self.called:
                self.assertEqual(file.name, self.called[file_id], where)
            elif not file_id.startswith("released-"):
                self.assertEqual(file.name, wanted[file_key(part_id)], where)
            if file_id in self.placed:
                self.assertEqual(file.parents, (self.placed[file_id],), f"{where}：人搬走的")
                continue
            # 看的是哪個資料夾，不是名稱：兩個樂章的名稱對調過也要放對
            folder, spot = file.parents[0], (edition["id"], row["movement_id"])
            known = movement_folders(edition).get(row["movement_id"], MovementFolder(folder))
            is_unknown = file_id in self.taken_off or folder in self.called
            if folder != known.folder_id and folder in self.old_folders and is_unknown:
                continue  # 還沒認過以前的資料夾，人就改了它的名稱，或拿掉了裡面的譜：分不清是不是人建的，另外建了一個
            self.assertEqual(places.setdefault(spot, folder), folder, f"{where}，不跟同一個樂章的在一起")
            if edition["drive_folder_id"].startswith("released-"):
                continue
            self.assertEqual(self.drive_path(edition["drive_folder_id"]).split("/")[1], wanted[piece_key(edition["piece_id"])], where)
            if not row["movement_id"]:
                self.assertEqual(folder, edition["drive_folder_id"], where)
                continue
            # 刪掉又拿回來的樂章還沒記是哪個資料夾，下次用到時再認
            self.assertEqual(known, MovementFolder(folder), where)
            self.assertEqual(drive.file(folder).name, self.called.get(folder, wanted[movement_key(*spot)]), where)
        self.assertEqual(len(set(places.values())), len(places), f"{computer.name}：兩個樂章的放在同一個資料夾")
        for folder in self.made:
            self.assertFalse(drive.was_thrown(folder), "人建的資料夾丟掉了")
        homes, live = {edition["drive_folder_id"] for edition in rows[SHEET_EDITIONS].values()} - {""}, live_folders(rows)
        left = [
            self.drive_path(each.id) for each in drive.everything()
            if each.is_folder and not drive.is_trashed(each.id) and set(each.parents) & homes and each.id not in homes | live
            and each.id not in {*self.old_folders, *self.made} and not drive.children(each.id)
        ]  # 以前的版本沒有記的，第一次用到之前就空了時，分不清是不是人建的
        self.assertEqual(left, [], "樂章已經不在了的空資料夾留著")

    def check_nothing_is_loose(self, rows: Rows, where: str) -> None:
        """每個版本都有曲目，每份分譜都有版本，在的樂章也都還在（還沒選好留不留的不算）；一處只有一列總譜，多的那一列看不到"""
        spots = [(row["edition_id"], row["movement_id"]) for row in rows[SHEET_PARTS].values() if is_true(row["is_score"])]
        self.assertEqual([spot for spot, count in Counter(spots).items() if count > 1], [], f"{where}：同一處有兩列總譜")
        asked = {row_id for each in self.computers for row_id in undecided_rows(self.kept(each.core).conflicts, SHEET_MOVEMENTS, "")}
        for row_id, row in rows[SHEET_PARTS].items():
            self.assertIn(row["movement_id"], {"", *asked, *rows[SHEET_MOVEMENTS]}, f"{where}：分譜 {row_id} 的樂章不在了")
        for row_id, row in rows[SHEET_EDITIONS].items():
            self.assertIn(row["piece_id"], rows[SHEET_PIECES], f"{where}：版本 {row_id} 沒有曲目")
        for row_id, row in rows[SHEET_PARTS].items():
            self.assertIn(row["edition_id"], rows[SHEET_EDITIONS], f"{where}：分譜 {row_id} 沒有版本")
        for row_id, row in rows[SHEET_PERFORMANCES].items():
            self.assertIn(row["concert_id"], rows[SHEET_CONCERTS], f"{where}：曲目單的 {row_id} 沒有哪一場")
        for row_id, row in rows[SHEET_CONCERT_HEADCOUNTS].items():
            self.assertIn(row["performance_id"], rows[SHEET_PERFORMANCES], f"{where}：這場人數 {row_id} 沒有曲目單的哪一列")

    def check_what_is_asked(self, computer: Computer, google: Rows) -> None:
        """跟 Google 上不同的，都是要人選的；狀態也這麼說"""
        state, status = self.kept(computer.core), computer.core.status
        self.assertEqual(
            (status.kind, status.unsent, status.to_choose),
            (StatusKind.UNDECIDED if state.conflicts else StatusKind.COMPLETE, 0, len(state.conflicts)), f"{computer.name} {status}",
        )
        asked = undecided(state.conflicts)
        # 移到要人選的那一列的譜還沒傳上去：Google 上原本那一列還是它，別台才看得到
        waiting = {state.rows[SHEET_PARTS].get(row_id, {}).get("md5") for sheet, row_id, key in asked if key in ("md5", "")} - {None, ""}
        for sheet, rows in state.rows.items():
            for row_id in {*rows, *google[sheet]}:
                here, there = rows.get(row_id), google[sheet].get(row_id)
                if (sheet, row_id, "") in asked:
                    # 樂章一邊刪掉了、另一邊還在的，底下的連同它一起問：刪掉的那一邊算整首的
                    is_moved = here is not None and there is not None and here.get("movement_id") != there.get("movement_id")
                    self.assertTrue(here is None or there is None or is_moved, f"{computer.name} {sheet} {row_id} 沒有不同卻要人選")
                    continue
                self.assertTrue(here and there, f"{computer.name} {sheet} {row_id} 只有一邊有，也沒有問")
                waits = sheet == SHEET_PARTS and there["md5"] in waiting and here["md5"] != there["md5"]
                ignored = {*STAMPS, *(REGISTER if waits else ())}
                strange = {key for key in here if here[key] != there[key] and (sheet, row_id, key) not in asked} - ignored
                self.assertEqual(strange, set(), f"{computer.name} {sheet} {row_id} 跟 Google 不同，也沒有問")

    def note_places(self, before: Rows, after: Rows, changes: Sequence[Changed]) -> None:
        """人換了、移了哪幾份：改之前與之後在哪一首，記進 belongs

        Args:
            before: 改之前的全部內容
            after: 改之後的
            changes: 改了什麼
        """
        moved = {change.row_id for change in changes if change.sheet == SHEET_EDITIONS}  # 併成一首時整個版本換到那一首
        for rows, side in ((before, "before"), (after, "after")):
            found = [
                getattr(change, side) for change in changes
                if change.sheet == SHEET_PARTS and (change.before or {}).get("md5") != (change.after or {}).get("md5")
            ]
            found += [part for part in rows[SHEET_PARTS].values() if part["edition_id"] in moved] if moved else []
            for part in found:
                if part and part["md5"]:
                    self.belongs.setdefault(part["md5"], set()).add(rows[SHEET_EDITIONS].get(part["edition_id"], {}).get("piece_id", ""))

    def check_every_score_is_where_it_was_put(self, rows: Rows, where: str) -> None:
        """每一份的內容都是人在那一首放過的：別台換的、背後搬的不會跑到別首去

        Args:
            rows: 哪一份內容
            where: 是哪裡的，寫在錯誤裡
        """
        for part_id, part in rows[SHEET_PARTS].items():
            piece_id = rows[SHEET_EDITIONS].get(part["edition_id"], {}).get("piece_id", "")
            if part["md5"] in self.belongs:
                self.assertIn(piece_id, self.belongs[part["md5"]], f"{where}的 {part_id} 是別首的譜")

    def check_the_page(self) -> None:
        """曲目總覽上每首的備註，跟譜庫裡的一樣：沒有寫到別首去；每一頁的列也都還在表格裡"""
        self.assert_tables_are_whole()
        header, *lines = self.sheets.rows(SHEET_OVERVIEW)
        title, notes = header.index("曲名"), header.index("備註")
        shown = {(line[title], line[notes]) for line in ([*line, *[""] * len(header)] for line in lines) if line[title]}
        self.assertEqual(shown, {(row["title"], row["notes"]) for row in self.rows_of(SHEET_PIECES) if row["title"]})

    def check_drive(self) -> None:
        """Drive 上沒有重複的：同一個資料夾裡沒有同名的；不同版本、不同樂章的各在自己的資料夾。人搬走之後換了譜的，另外傳了一份，原本那個不再
        登記，人又搬回來時是人自己放的，不看"""
        registered = {row["drive_file_id"] for row in self.rows_of(SHEET_PARTS)}
        names = sorted(
            (file.parents[0], file.name) for file in self.google.drive.everything() if "第" in file.name and file.md5 and not file.trashed
            and (file.id in registered or file.id not in self.stirred)
        )
        self.assertEqual(names, sorted(set(names)))


class TestAtRandom(unittest.TestCase):
    """亂做很多輪"""

    def test_nothing_done_on_either_computer_is_ever_lost(self):
        for seed in range(ROUNDS):
            with self.subTest(seed=seed):
                self.assertEqual(played(seed), "")

    def test_writing_just_after_the_other_never_lands_on_the_wrong_row(self):
        for seed in range(ROUNDS):
            with self.subTest(seed=seed):
                self.assertEqual(played(seed, "go_cutting_in"), "")

    def test_what_people_move_out_of_the_library_is_never_touched(self):
        for seed in range(ROUNDS):
            with self.subTest(seed=seed):
                self.assertEqual(played(seed, "go_moving_out"), "")

    def test_what_both_changed_is_asked_about(self):
        for seed in range(ROUNDS):
            with self.subTest(seed=seed):
                self.assertEqual(played(seed, "go_over_each_other"), "")

    def test_what_both_changed_in_one_item_is_asked_once(self):
        for seed in range(ROUNDS):
            with self.subTest(seed=seed):
                self.assertEqual(played(seed, "go_over_one_item"), "")

    def test_what_people_change_in_the_spreadsheet(self):
        for seed in range(ROUNDS):
            with self.subTest(seed=seed):
                self.assertEqual(played(seed, "go_on_the_sheet"), "")


def played(seed: int, how: str = "go") -> str:
    """做一輪，回傳哪裡不對；都對時是空字串"""
    case = Round(how)
    try:
        with time_limit(f"{how} 第 {seed} 輪"):
            case.setUp()
            getattr(case, how)(seed)
    except (Exception, Stuck) as error:
        place = traceback.extract_tb(error.__traceback__)[-1] if not isinstance(error, AssertionError) else ""
        return f"{how} 第 {seed} 輪 {type(error).__name__} {error} {place}"
    finally:
        case.doCleanups()
    return ""


if __name__ == "__main__":
    run_rounds(played, ("go", "go_moving_out", "go_cutting_in", "go_over_each_other", "go_over_one_item", "go_on_the_sheet"))
