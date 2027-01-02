# -*- coding: utf-8 -*-
"""
沒登入時整理的併進譜庫，亂做一通：換譜庫、選同名的、復原、重做、當掉、斷線、磁碟寫不進去、另一台同時在改

每一步之後都核對：沒登入時整理的每一首，不是還原封不動在來源那一份裡，就是剛好在一個譜庫裡，每一份譜的內容都找得到；沒有一首放了
兩次。最後都選好、送完，兩台跟 Google 一樣。

    python tests/test_arrivals_random.py 0 1000
"""
import os
import random
import sys
import traceback
import unittest
from typing import Dict, List, Mapping, Set

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.catalog_arrivals import Source
from core.catalog_constants import (
    CORE_SHEETS, SHEET_CONCERT_HEADCOUNTS, SHEET_CONCERTS, SHEET_EDITIONS, SHEET_HEADERS, SHEET_INSTRUMENTS, SHEET_LOANS, SHEET_PARTS,
    SHEET_PERFORMANCES, SHEET_PIECES, SHEET_PUBLISH_LOG,
)
from core.catalog_errors import CatalogErrorKind
from core.catalog_models import sort_order_key
from core.catalog_namesakes import Answer, Choice, Way
from core.catalog_rows import core_records
from core.catalog_state import CatalogState
from core.catalog_twins import Twin, Undecided
from core.constants import LOCALE_ZH_TW, OrchestraType
from core.instrument_edits import BadName, InstrumentField, NoInstrument
from core.models import Headcount
from core.piece_info import InfoField
from core.publish_contents import LastPublished, SentVoice
from core.publish_state import Finished, Started, parts_cell, parts_of
from core.score_edits import OnHuaXia
from core.voice_edits import NotThere
from services.catalog_core import CatalogCore
from services.catalogs import Catalogs
from services.file_service import FileService
from services.local_catalog import LocalCatalog
from services.preferences_service import PreferencesService
from tests.catalog_core_case import read_as_one, score_folder
from tests.failing_writes import Crash, CrashingWrites, FailingWrites
from tests.random_rounds import Stuck, run_rounds, time_limit
from tests.synthetic_pdfs import numbered_pdf
from tests.test_arrivals import ArrivalsTestCase, Locked, Unreadable

ROUNDS, STEPS = 12, 25
# 兩邊各自加的樂器與寫法，一邊的寫法可以是另一邊的樂器
VOICES = ("大嗩", "竹笛", "大竹笛", "口風琴", "高音嗩吶", "二胡")
# 沒登入時整理的裡面，跟譜庫一開始就有的、另一台會加的同名的
TITLES = ("望春風", "花好月圓", "將軍令", "兩台都有", "將進酒", "夜來香")
# 紀錄與場次：曲目併進別首、刪掉了也照樣在
_ALWAYS_THERE = (SHEET_LOANS, SHEET_PERFORMANCES, SHEET_CONCERT_HEADCOUNTS, SHEET_CONCERTS)


class Round(ArrivalsTestCase):
    """一輪"""

    ACTIONS = {
        "change": 2, "settle": 5, "undo": 2, "redo": 1, "bring_waiting": 2, "reopen": 1, "crash": 3, "refuse_writes": 1,
        "lose_requests": 2, "wait": 4, "edit": 2, "edit_there": 2, "write_there": 1.5, "add_there": 1,
        "remove_there": 0.5, "remove": 0.5, "send_there": 2, "touch": 1, "touch_there": 1, "undo_after_there": 3, "remove_concert": 0.3,
        "hide_a_score": 0.7, "choose": 1.5, "damage": 0.5, "lock_the_source": 0.5,
        "here_too": 0.15, "lose_the_home": 0.7,
    }

    def go(self, seed: int, steps: int = STEPS) -> None:
        """整理幾首，接上譜庫，亂做 steps 步"""
        self.chance = random.Random(seed)
        self.build_local()
        self.source = Source(self.state_in("local"))
        self.units = [
            (sheet, unit, row_id) for unit in self.source.units for sheet, rows in self.source.rows_of([unit]).items() for row_id in rows
        ]
        self.removed: Set[str] = set()       # 放進譜庫之後，人從譜庫刪掉的曲目與場次
        self.has_chosen = False              # 兩台都改過的選過哪一種：發過的那一首，聲部可能選了照刪掉的
        self.is_shared = False               # 人說也放進第二個譜庫：兩個各有一份
        self.has_lost_home = False           # 記著放在哪個譜庫的那個檔不見過、壞過
        self.is_damaged = False              # 譜庫在這台電腦上的內容壞過：換掉、刪掉的清單跟著沒了
        there = PreferencesService(os.path.join(self.folder, "那一台.json"))
        self.catalogs.sign_in()
        self.choices = [self.found()[0], self.catalogs.create("第二個譜庫")]
        self.there = Catalogs(
            os.path.join(self.folder, "那一台"), FileService(), there, LOCALE_ZH_TW, self.account.sign_in_with(there), self.jobs,
            device="那一台",
        )
        self.there.sign_in()
        self.there.use(self.choices[0])
        self.jobs.advance(60)
        self.there.close(1)
        self.open()
        self.kept = self.everything_in(self.local)
        names, often = zip(*self.ACTIONS.items())
        self.do("change", 0)
        for step in range(1, steps):
            name, = self.chance.choices(names, often)
            self.do(name, step)
        self.finish()

    def do(self, name: str, step: int) -> None:
        """做一件，做完核對"""
        getattr(self, name)(step)
        self.check(f"第 {step} 步 {name}")

    # --- 沒登入時整理的 ---

    def build_local(self) -> None:
        """幾首曲目：有的缺譜、有的兩個版本、有的分樂章，還有一場演出與刪掉的"""
        pieces = []
        for title in self.chance.sample(TITLES, self.chance.randint(2, 5)):
            kind = self.chance.random()
            if kind < 0.15:
                pieces.append(self.core.create_piece(title, self.chance.choice(("", "某人"))))
                continue
            pieces.append(self.import_files(title, f"01-{title}-梆笛.pdf", f"02-{title}-二胡.pdf"))
            if kind < 0.4:
                path = score_folder(self.outside, f"{title}再", f"01-{title}-梆笛.pdf")
                draft = read_as_one(self.core, [path])
                answer = self.core.view.question(draft.wanted, Choice(way=Way.EDITION, name="大字版", old_name="手抄本")).answer
                self.core.import_pieces([[draft.chosen(answer)]])
            if self.chance.random() < 0.4:
                self.core.set_info(pieces[-1], "", "", InfoField.NOTES, f"{title}的備註")
        if self.chance.random() < 0.6:
            concert = self.core.add_concert("夏季公演", "2027-07-17", "中山堂")
            rows = self.core.add_to_program(concert, [(piece_id, "") for piece_id in pieces])
            voices = self.core.view.piece(pieces[0]).voices
            if voices:
                self.core.set_stage_headcount(rows[0], voices[0].part_id, Headcount(3))
            for row, piece_id in zip(rows, pieces):
                if self.chance.random() < 0.4:
                    self.publish(self.core, row, piece_id)
        if self.chance.random() < 0.4:
            self.core.remove_piece(self.import_files("碧血丹心", "01-碧血丹心-梆笛.pdf"))
        for _time in range(self.chance.randint(0, 4)):
            self.add_voice(self.core)
            self.write_instrument(self.core)
        for piece_id in pieces:
            edition_id = self.core.view.piece(piece_id).edition_id
            if self.chance.random() < 0.4:
                self.core.lend(piece_id, edition_id, f"借{piece_id}", "2025-09-03", "1 份")
            if self.chance.random() < 0.2:
                self.core.set_not_for_loan(piece_id, edition_id, True)

    def publish(self, core: CatalogCore, performance: str, piece_id: str) -> None:
        """一首發過了，只記在這台電腦"""
        piece = core.view.piece(piece_id)
        cell = LastPublished("2027-07-01T10:00:00+08:00", {voice.part_id: SentVoice(voice.name) for voice in piece.voices}).to_cell()
        row = {
            **dict.fromkeys(SHEET_HEADERS[SHEET_PUBLISH_LOG], ""), "id": f"log{performance}", "publish_id": "一次", "group_id": performance,
            "piece_id": f"華夏{performance}", "action": "start",
        }
        core.note_started(performance, Started(row, cell), f"華夏{performance}", piece.edition_id)
        core.note_finished(Finished(
            performance, ({**row, "id": f"done{performance}", "action": "result"},), True,
            parts_cell({voice.part_id: voice.name for voice in piece.voices}),
        ))

    def add_voice(self, core: CatalogCore) -> None:
        """一首多一個聲部，多半是樂器表沒有的樂器"""
        if core.view.pieces:
            piece_id = self.chance.choice(core.view.pieces).id
            place = next(iter(core.view.piece(piece_id).places), None)
            try:
                core.add_voice(piece_id, place.id if place else "", self.chance.choice(VOICES))
            except (NotThere, OnHuaXia):
                pass

    def write_instrument(self, core: CatalogCore) -> None:
        """改一種樂器的全名、別的寫法或聲部組；不能用的名稱不收"""
        entry = core.view.book.entry_for(self.chance.choice(VOICES))
        try:
            if self.chance.random() < 0.4:
                core.set_instrument_section(entry.id, OrchestraType.CHINESE, self.chance.choice(("吹管", "低音", "彈撥")))
            else:
                field = self.chance.choice((InstrumentField.NAME, InstrumentField.ALIASES))
                core.set_instrument(entry.id, field, self.chance.choice(VOICES))
        except (BadName, NoInstrument):
            pass

    @property
    def outside(self) -> str:
        """使用者的檔案"""
        return os.path.join(self.folder, "使用者的檔案")

    def import_files(self, title: str, *files: str) -> str:
        """匯入一首"""
        return self.core.import_piece(read_as_one(self.core, [score_folder(self.outside, title, *files)]).chosen())

    # --- 人與背後做的 ---

    def change(self, _step: int) -> None:
        """換到另一個譜庫，多半不等背後的事做完"""
        self.catalogs.use(self.chance.choice(self.choices))
        if self.chance.random() < 0.6:
            self.jobs.advance(self.chance.choice((0, 5, 60)))

    def here_too(self, _step: int) -> None:
        """已經放在另一個譜庫了，也放進現在這個"""
        if self.catalogs.kept_in is not None:
            self.is_shared = True
            self.catalogs.bring_here_too()

    def settle(self, step: int) -> None:
        """同名的選一種"""
        twins = self.core.twins
        if not twins:
            return
        twin = self.chance.choice(twins)
        answers = self.answers(twin, step)
        first, others = answers[0], answers[1:]
        whose = f"某人{step}" if first.way is Way.NAMESAKE else ""
        found = self.core.twin_differences(twin.piece_id, first, others)
        picks = {each.place: self.chance.random() < 0.5 for each in found}
        if found and self.chance.random() < 0.2:
            before = self.core.view.rows
            with self.assertRaises(Undecided):
                self.core.settle_twin(twin.piece_id, first, whose, others=others)
            self.assertIs(self.core.view.rows, before)
        self.core.settle_twin(twin.piece_id, first, whose, picks=picks, others=others)

    def answers(self, twin: Twin, step: int) -> List[Answer]:
        """自己的每一個版本怎麼放"""
        whose = f"某人{step}"
        one = self.chance.choice(self.core.twin_question(twin, Choice(), twin.composer, twin.arranger).pieces)
        ways = [Choice(piece_id="", way=Way.NAMESAKE), Choice(one.piece.id, Way.EDITION, "", f"這台{step}", f"原本{step}")]
        ways += [Choice(one.piece.id, way, each.id) for each in one.editions for way in (Way.REPLACE, Way.KEEP)]
        choice = self.chance.choice(ways)
        composer = whose if choice.way is Way.NAMESAKE else twin.composer
        answer = self.core.twin_question(twin, choice, composer, twin.arranger).answer
        if answer is None:  # 那一首還沒有版本、還沒有譜：只有是不是同一首可以選
            answer = self.core.twin_question(twin, Choice(one.piece.id, Way.FILL), twin.composer, twin.arranger).answer or \
                self.core.twin_question(twin, ways[0], whose).answer
        found = [answer]
        for number in range(1, 1 if answer.way is Way.NAMESAKE else len(twin.editions)):
            asked = self.core.twin_question(twin, Choice(), answers=found)
            free = [each.id for each in asked.pieces[0].editions if each.id not in asked.taken]
            choice = self.chance.choice([
                Choice(way=Way.EDITION, name=f"這台{step}第{number}版", old_name=f"原本{step}"),
                *(Choice(way=way, edition_id=edition) for edition in free for way in (Way.REPLACE, Way.KEEP)),
            ])
            found.append(self.core.twin_question(twin, choice, answers=found).answer)
        return found

    def undo(self, _step: int) -> None:
        """復原一步"""
        self.core.undo()

    def redo(self, _step: int) -> None:
        """重做一步"""
        self.core.redo()

    def bring_waiting(self, _step: int) -> None:
        """人拿回去的再放一次"""
        self.core.bring_waiting()

    def reopen(self, _step: int) -> None:
        """關掉再開"""
        self.open_again(FailingWrites())

    def open_again(self, files: FileService) -> None:
        """關掉再開，背後的事不等做完"""
        self.catalogs.close(1)
        self.files = files
        self.open()

    def crash(self, step: int) -> None:
        """做到一半當掉，再打開"""
        try:
            self.open_again(CrashingWrites(self.chance.randint(1, 25)))
            for name in self.chance.choices(("change", "settle", "undo", "bring_waiting", "wait", "edit"), k=3):
                getattr(self, name)(step)
        except Crash:
            pass
        self.reopen(step)

    def hide_a_score(self, step: int) -> None:
        """沒登入時整理的有一份譜檔一時讀不到，做幾件事之後又讀得到了"""
        scores = [name for name in self.kept if name.endswith(".pdf")]
        if scores:
            self.open_again(Unreadable(os.path.join(self.local, self.chance.choice(scores))))
            for name in self.chance.choices(("change", "undo", "wait"), k=2):
                getattr(self, name)(step)
            self.reopen(step)

    def damage(self, step: int) -> None:
        """譜庫在這台電腦上的內容壞了：打開時改名留著，從 Google 重讀"""
        content = os.path.join(self.folder, "catalogs", self.catalogs.spreadsheet_id, "catalog.json")
        if self.catalogs.spreadsheet_id and os.path.isfile(content):
            self.catalogs.close(1)
            with open(content, "w", encoding="utf-8") as f:
                f.write("{")
            self.is_damaged = True
            self.reopen(step)

    def lose_the_home(self, step: int) -> None:
        """記著放在哪個譜庫的那個檔壞了、不見了，或一時被別的程式佔用，做幾件事之後又讀得到了"""
        home = os.path.join(self.local, "home.json")
        if self.chance.random() < 0.4:
            self.open_again(Locked(home))
            for name in self.chance.choices(("change", "undo", "wait"), k=2):
                try:
                    getattr(self, name)(step)
                except OSError:
                    pass
            self.reopen(step)
        elif os.path.isfile(home):
            self.has_lost_home = True
            if self.chance.random() < 0.5:
                os.remove(home)
            else:
                with open(home, "w", encoding="utf-8") as f:
                    f.write("{")
            if self.chance.random() < 0.6:
                self.reopen(step)

    def lock_the_source(self, step: int) -> None:
        """打開時來源的內容被別的程式佔用，做幾件事之後又讀得到了"""
        self.open_again(Locked(os.path.join(self.local, "catalog.json")))
        for name in self.chance.choices(("change", "undo", "redo", "wait", "edit"), k=2):
            getattr(self, name)(step)
        self.reopen(step)

    def refuse_writes(self, step: int) -> None:
        """譜庫一時寫不進去：做什麼都沒做成，寫得進去之後照常"""
        if not self.catalogs.spreadsheet_id:
            return
        self.files.block(os.path.join(self.folder, "catalogs", self.catalogs.spreadsheet_id, "catalog.json"))
        for name in ("settle", "bring_waiting", "undo"):
            before = self.core.view.rows
            try:
                getattr(self, name)(step)
            except OSError:
                self.assertIs(self.core.view.rows, before)
        self.jobs.advance(5)
        self.files.unblock()

    def lose_requests(self, _step: int) -> None:
        """接下來幾個請求失敗，或做到了但沒收到回應"""
        kind = self.chance.choice((CatalogErrorKind.OFFLINE, CatalogErrorKind.OTHER, CatalogErrorKind.RATE_LIMITED))
        self.google.fail_at(self.chance.randint(1, 8), kind, applied=self.chance.random() < 0.5)

    def wait(self, _step: int) -> None:
        """過一會兒"""
        self.jobs.advance(self.chance.choice((1, 5, 30, 90)))

    def edit(self, step: int) -> None:
        """改譜庫裡的一首"""
        if self.core.view.pieces:
            piece = self.chance.choice(self.core.view.pieces)
            self.core.set_info(piece.id, "", "", InfoField.GENRE, f"這台{step}")

    def remove(self, _step: int) -> None:
        """從譜庫刪掉一首"""
        pieces = [each.id for each in self.core.view.pieces]
        if pieces:
            piece_id = self.chance.choice(pieces)
            try:
                self.core.remove_piece(piece_id)
                self.removed.add(piece_id)
            except OnHuaXia:
                pass

    @property
    def other(self) -> CatalogCore:
        """另一台電腦，一直用原本的那個譜庫"""
        return self.there.core

    def write_there(self, _step: int) -> None:
        """另一台加一個聲部、改樂器對照"""
        self.add_voice(self.other)
        self.write_instrument(self.other)

    def edit_there(self, step: int) -> None:
        """另一台改一首"""
        if self.other.view.pieces:
            piece = self.chance.choice(self.other.view.pieces)
            self.other.set_info(piece.id, "", "", InfoField.LEVEL, str(step))

    def touch(self, step: int) -> None:
        """動曲目以外的：一場的場地、指揮、這場人數，多排一首，或發其中一首"""
        self.touch_in(self.core, f"這台{step}")

    def touch_there(self, step: int) -> None:
        """同 touch，另一台做的"""
        self.touch_in(self.other, f"那台{step}")

    def touch_in(self, core: CatalogCore, said: str) -> None:
        """touch 的內裡

        Args:
            core: 在哪一台做
            said: 改成什麼
        """
        rows = core.view.rows
        played = [row for row in rows[SHEET_PERFORMANCES].values() if row["piece_id"] in rows[SHEET_PIECES] and row["concert_id"]]
        if not played or not (row := self.chance.choice(played))["edition_id"]:
            return
        kind, voices = self.chance.random(), core.view.piece(row["piece_id"], edition_id=row["edition_id"]).voices
        if kind < 0.2:
            core.set_concert(row["concert_id"], venue=said)
        elif kind < 0.4:
            core.set_credits(row["id"], conductor=said)
        elif kind < 0.6 and voices:
            core.set_stage_headcount(row["id"], voices[0].part_id, Headcount(5))
        elif kind < 0.8:
            core.add_to_program(row["concert_id"], [(self.chance.choice(core.view.pieces).id, "")])
        elif not row["huaxia_piece_id"]:
            self.publish(core, row["id"], row["piece_id"])

    def undo_after_there(self, step: int) -> None:
        """那台讀到了、動了幾處送出去，這台收到之後才復原幾步"""
        self.send_there(step)
        for name in self.chance.choices(("edit_there", "touch_there", "write_there"), k=self.chance.randint(1, 2)):
            getattr(self, name)(step)
        self.send_there(step)
        self.core.start()
        self.jobs.advance(30)
        self.check(f"第 {step} 步那台動過了")
        for _time in range(self.chance.randint(1, 3)):
            self.core.undo()

    def choose(self, _step: int) -> None:
        """兩台都改過的，哪一台選一種"""
        core = self.chance.choice((self.core, self.other))
        if core.elsewhere.to_choose:
            item, self.has_chosen = self.chance.choice(core.elsewhere.to_choose), True
            try:
                core.choose(item, self.chance.randrange(len(item.options)))
            except OnHuaXia:
                pass

    def remove_concert(self, _step: int) -> None:
        """哪一台刪掉一場"""
        core = self.chance.choice((self.core, self.other))
        concerts = sorted(core.view.rows[SHEET_CONCERTS])
        if concerts:
            concert_id = self.chance.choice(concerts)
            try:
                core.remove_concert(concert_id)
                self.removed.add(concert_id)
            except OnHuaXia:
                pass

    def add_there(self, step: int) -> None:
        """另一台加一首，可能跟沒登入時整理的同名"""
        title = self.chance.choice(TITLES)
        path = numbered_pdf(os.path.join(self.folder, f"那台{step}.pdf"), f"那台 {step}")
        draft = read_as_one(self.other, [path])
        draft.title = title
        if not self.other.view.is_taken(draft.wanted):
            self.other.import_piece(draft.chosen())

    def remove_there(self, _step: int) -> None:
        """另一台刪掉一首"""
        pieces = [each.id for each in self.other.view.pieces]
        if pieces:
            piece_id = self.chance.choice(pieces)
            try:
                self.other.remove_piece(piece_id)
                self.removed.add(piece_id)
            except OnHuaXia:
                pass

    def send_there(self, _step: int) -> None:
        """另一台讀一次、送出去"""
        self.there._jobs = self.jobs
        self.other.stop()
        self.there.close(0)
        self.jobs.closed = False
        self.there = Catalogs(
            os.path.join(self.folder, "那一台"), FileService(), self.there._preferences, LOCALE_ZH_TW, self.there._google, self.jobs,
            device="那一台",
        )
        self.there.start()
        self.jobs.advance(30)

    # --- 核對 ---

    def state_in(self, name: str) -> CatalogState:
        """一個譜庫存在磁碟上的內容；還沒有時是空的"""
        kept = LocalCatalog(os.path.join(self.folder, "catalogs", name), FileService()).peek()
        return kept.state if kept else CatalogState.empty(LOCALE_ZH_TW)

    def check(self, when: str) -> None:
        """每一首都在，剛好一次"""
        now = self.everything_in(self.local)
        self.assertEqual([name for name, kept in self.kept.items() if now.get(name) != kept], [], f"{when}：來源那一份變了")
        states = {found.spreadsheet_id: self.state_in(found.spreadsheet_id) for found in self.choices}
        for piece_id in self.source.pieces:
            title, homes = self.source.title(piece_id), [state for state in states.values() if state.brought.get(piece_id)]
            there = [state for state in states.values() if piece_id in state.rows[SHEET_PIECES]]
            # 兩份紀錄都壞了的看不出來：放過又還沒重讀的那一個，跟沒放過一樣
            if not self.is_shared and not (self.is_damaged and self.has_lost_home):
                self.assertLessEqual(len(homes), 1, f"{when}：{title}放進了兩個譜庫")
                # 內容壞掉時，還沒送出的刪除跟著沒了，Google 上的又讀回來；拿回去、換了譜庫之後，原本那裡也可能選了留著
                self.assertTrue(len(there) <= 1 or self.is_damaged or self.has_chosen, f"{when}：{title}在兩個譜庫裡")
            for home in homes:  # 沒有的還等著放；拿回去時別台選了留著的在譜庫裡，其他的等著補齊
                into, rows = home.brought[piece_id], home.rows[SHEET_PIECES]
                is_joined = title in {row["title"] for row in rows.values()}  # 之後跟別台加的併成一首了
                self.assertTrue(into in rows or into in self.removed or is_joined, f"{when}：{title}說放好了，譜庫裡卻沒有")
                self.check_scores(piece_id, home, when)
        self.check_rows(states, when)
        self.check_told(when)
        for name, state in states.items():
            for row_id, part in state.rows[SHEET_PARTS].items():
                if part["md5"] in self.source_contents and not part["drive_file_id"]:
                    path = os.path.join(self.folder, "catalogs", name, "files", part["md5"][:2], f"{part['md5']}.pdf")
                    self.assertTrue(os.path.isfile(path), f"{when}：有一份譜只有名字，檔不在 {row_id}")

    def check_rows(self, states: Mapping[str, CatalogState], when: str) -> None:
        """沒登入時整理的每一列，不是跟著它那一件在來源等著放，就是在放進去的那個譜庫裡：不會兩邊都沒有，也不會兩邊都有

        併進別首、之後又被刪掉或併掉的曲目，它的版本、樂章、分譜與時長另外看（check_scores）；外借、曲目單與這場人數怎樣都在，除非人刪掉
        那一場。
        """
        for sheet, unit, row_id in self.units:
            if self.concert_of(sheet, row_id) in self.removed:
                continue
            kept = {unit, self.concert_of(sheet, row_id)}
            for state in states.values():
                into, is_there, pieces = state.brought.get(unit), row_id in state.rows[sheet], state.rows[SHEET_PIECES]
                if into and (sheet in _ALWAYS_THERE or into == unit and unit in pieces):
                    self.assertTrue(is_there, f"{when}：{sheet} {row_id} 不在它那一件的譜庫裡 {self.source.state.rows[sheet][row_id]}")
                elif not into and not self.is_damaged and not kept & {*pieces, *state.rows[SHEET_CONCERTS]}:  # 有的是別台選了留著的
                    self.assertFalse(is_there, f"{when}：{sheet} {row_id} 還在譜庫裡，它那一件卻算還沒放")

    def concert_of(self, sheet: str, row_id: str) -> str:
        """沒登入時整理的一列在哪一場；不是場次、曲目單與這場人數的是空字串"""
        rows = self.source.state.rows
        if sheet == SHEET_CONCERT_HEADCOUNTS:
            sheet, row_id = SHEET_PERFORMANCES, rows[sheet][row_id]["performance_id"]
        return rows[sheet][row_id]["concert_id"] if sheet == SHEET_PERFORMANCES else row_id if sheet == SHEET_CONCERTS else ""

    def check_told(self, when: str) -> None:
        """看過了還沒放進來的，每一件都有地方說、按得到：不會沒有人管"""
        brought = self.core._state.brought
        waiting = {unit for unit in self.source.units if brought.get(unit) == ""}
        now = self.core.arrivals
        told = {twin.piece_id for twin in now.asked}
        if self.core._mover is not None and waiting - told and not now.unreadable:
            self.assertTrue(any(now.waiting), f"{when}：{waiting - told} 還沒放進來，沒有地方說")

    @property
    def source_contents(self) -> Set[str]:
        """沒登入時整理的每一份譜的內容"""
        return {row["md5"] for row in self.source.state.rows[SHEET_PARTS].values()} - {""}

    def check_scores(self, piece_id: str, state: CatalogState, when: str) -> None:
        """放進去的一首，每一份譜都找得到：在譜庫裡，或在復原、刪掉與換掉的清單裡"""
        own = {row["md5"] for row in self.source.rows_of([piece_id]).get(SHEET_PARTS, {}).values()} - {""}
        if not self.is_damaged:
            self.assertLessEqual(own, state.scores(), f"{when}：{self.source.title(piece_id)}的譜不見了")

    def finish(self) -> None:
        """都選完、放完、送完：兩邊跟 Google 一樣，沒有剩下的"""
        self.google.stop_failing()
        self.reopen(0)
        places: Dict[str, str] = {}
        for found in self.choices:
            self.catalogs.use(found)
            if self.catalogs.is_unsure:
                self.catalogs.bring_here_too()
            self.jobs.advance(200)
            for step in range(100, 140):
                if not self.core.twins and not any(self.core.arrivals.waiting):
                    break
                self.core.bring_waiting()
                while self.core.twins:
                    self.settle(step)
                    step += 100
                self.jobs.advance(100)
            self.send_there(0)
            self.core.start()
            self.jobs.advance(300)
            if self.core.twins:
                self.settle(999)
                self.jobs.advance(300)
            state = self.state_in(found.spreadsheet_id)
            places.update({unit: found.name for unit in self.source.units if state.brought.get(unit)})
            self.check_like_google(found.spreadsheet_id, state)
            self.check("都做完了")
        self.assertEqual(set(places), set(self.source.units), "還有沒放的")
        self.check_published()
        self.check_lent()
        self.check_program()

    def check_program(self) -> None:
        """每一場的曲目單，沒登入時排的照原本的先後"""
        for concert_id in set(self.source.concerts) - self.removed:
            for found in self.choices:
                rows = self.state_in(found.spreadsheet_id).rows[SHEET_PERFORMANCES]
                listed = [row_id for row_id in self.source.program_of(concert_id) if row_id in rows]
                orders = [sort_order_key(rows[row_id]["program_order"]) for row_id in listed]
                self.assertEqual(orders, sorted(orders), f"{found.name} 的曲目單先後亂了")
                self.assertEqual(len(orders), len(set(orders)), f"{found.name} 的曲目單有兩列同一個數字")

    def check_lent(self) -> None:
        """沒登入時借出過的：剛好在一個譜庫裡、一筆，說得出是哪一首"""
        for loan_id, loan in self.source.state.rows[SHEET_LOANS].items():
            homes = [rows for found in self.choices if loan_id in (rows := self.state_in(found.spreadsheet_id).rows)[SHEET_LOANS]]
            may_be_twice = self.is_shared or self.is_damaged and self.has_lost_home
            self.assertIn(len(homes), (1, 2) if may_be_twice else (1,), f"{loan['borrower']} 在 {len(homes)} 個譜庫裡")
            for rows in homes:
                lent = [row for row in rows[SHEET_LOANS].values() if row["borrower"] == loan["borrower"]]
                self.assertEqual(len(lent), 1, f"{loan['borrower']} 記了 {len(lent)} 次")
                # 內容壞掉時忘了還沒選的：那個版本還沒寫到 Google，外借先寫了
                self.assertTrue(lent[0]["edition_id"] in rows[SHEET_EDITIONS] or lent[0]["piece_title"] or self.is_damaged)

    def check_published(self) -> None:
        """沒登入時發過的：它在哪個譜庫，那裡的發譜紀錄就剛好一份，曲目單上那一列還說得出它在華夏上，聲部都是那一首現在的

        先放進另一個又整個拿回去的，那裡的發譜紀錄留著：真的發過，那張工作表只加不減。
        """
        for row in self.source.state.publishing.log:
            if self.concert_of(SHEET_PERFORMANCES, row["group_id"]) in self.removed:
                continue
            counts = {}
            for found in self.choices:
                sheet = self.google.spreadsheets[found.spreadsheet_id].rows(SHEET_PUBLISH_LOG)[1:]
                counts[found.spreadsheet_id] = [logged[0] for logged in sheet if any(logged)].count(row["id"])
            self.assertLessEqual(max(counts.values()), 1, f"發譜紀錄 {row['id']} 放了兩次")
            home, rows = next(
                (found.spreadsheet_id, state.rows) for found in self.choices
                if row["group_id"] in (state := self.state_in(found.spreadsheet_id)).rows[SHEET_PERFORMANCES]
            )
            self.assertEqual(counts[home], 1, f"發譜紀錄 {row['id']} 不在 Google 上")
            played = rows[SHEET_PERFORMANCES][row["group_id"]]
            self.assertEqual(played["huaxia_piece_id"], row["piece_id"])
            if played["piece_id"] in self.removed or self.has_chosen or self.is_damaged:
                continue  # 聲部可能跟著刪掉了；內容壞掉時，還沒選的也忘了
            for part_id in parts_of(played["huaxia_parts"]):
                self.assertEqual(rows[SHEET_EDITIONS][rows[SHEET_PARTS][part_id]["edition_id"]]["piece_id"], played["piece_id"])

    def check_like_google(self, spreadsheet_id: str, state: CatalogState) -> None:
        """這台電腦的跟 Google 上的一樣，而且曲目單上沒有指到不在的場次"""
        if self.core.elsewhere.to_choose:
            return  # 兩台改到同一格、還沒選的：有別的測試看
        sheets = self.google.spreadsheets[spreadsheet_id]
        for sheet in (SHEET_PIECES, SHEET_CONCERTS, SHEET_PERFORMANCES, SHEET_INSTRUMENTS, SHEET_LOANS):
            there: Mapping[str, tuple] = core_records(sheets.rows(sheet), sheet)
            self.assertEqual({row_id: dict(row) for row_id, row in state.rows[sheet].items()}, {
                row_id: record for row_id, (_number, record) in there.items()
            }, sheet)
        self.assertIn(SHEET_PARTS, CORE_SHEETS)
        for row in state.rows[SHEET_PERFORMANCES].values():
            self.assertTrue(not row["concert_id"] or row["concert_id"] in state.rows[SHEET_CONCERTS])


class TestAtRandom(unittest.TestCase):
    """跑幾輪"""

    def test_every_piece_is_somewhere_exactly_once(self):
        for seed in range(ROUNDS):
            with self.subTest(seed=seed):
                self.assertEqual(played(seed), "")


def played(seed: int, how: str = "go") -> str:
    """做一輪，回傳哪裡不對；都對時是空字串"""
    case = Round(how)
    try:
        with time_limit(f"{how} 第 {seed} 輪"):
            case.setUp()
            getattr(case, how)(seed)
    except (Exception, Stuck) as error:
        frames = traceback.extract_tb(error.__traceback__)
        place = " < ".join(f"{os.path.basename(each.filename)}:{each.lineno}" for each in reversed(frames[-6:]))
        return f"{how} 第 {seed} 輪 {type(error).__name__} {error} {place}"
    finally:
        case.doCleanups()
    return ""


if __name__ == "__main__":
    run_rounds(played, ("go",))
