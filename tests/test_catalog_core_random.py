# -*- coding: utf-8 -*-
"""
兩台電腦亂做一通：改、匯入、換譜、刪、改回去、關掉、當掉，請求隨時失敗或沒收到回應。做過的一件都不能不見，刪掉的不能回來

每一輪的先後由編號決定，失敗的那一輪以同一個編號重來。平常只跑 ROUNDS 輪；改了送出、上傳或合併的規則之後在本機多跑一些：

    python tests/test_catalog_core_random.py 0 3000

加一種做法：在 Computer 加一個方法，列進 Computer.ACTIONS。
"""
import os
import random
import shutil
import sys
import traceback
import unittest
from concurrent.futures import ProcessPoolExecutor
from typing import Callable, Dict, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.catalog_constants import NUMBERED_SHEETS, SHEET_EDITIONS, SHEET_PARTS, SHEET_PIECES
from core.catalog_errors import CatalogErrorKind
from core.catalog_merge import STAMPS
from core.catalog_rows import numbered_records
from core.catalog_state import Rows
from core.catalog_status import StatusKind
from tests.catalog_core_case import GoogleCoreTestCase, score_folder
from tests.failing_writes import Crash, CrashingWrites
from tests.synthetic_pdfs import numbered_pdf

# 跑幾輪（第 0 輪起），一輪幾步
ROUNDS, STEPS = 24, 45
# 泠靈自己填的，與整份一起算的順序：不是人寫的
FILLED = frozenset({*STAMPS, "drive_file_id", "file_name", "drive_folder_id", "sort_order"})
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
        "edit": 4, "add_piece": 1, "replace_score": 2, "remove_voice": 1, "remove_piece": 1, "undo": 3, "reopen": 1, "crash": 1,
        "look": 1,
    }

    def __init__(self, case: "Round", name: str, columns: Sequence[str], is_mine: Callable[[int], bool]):
        """
        Args:
            case: 這一輪
            name: 哪一台
            columns: 只在這一台改曲目的哪幾欄，才不會兩台改到同一格
            is_mine: 原本就在譜庫裡的分譜，第幾份只在這一台換譜與刪除
        """
        self._case, self.name, self._columns, self._chance = case, name, columns, case.chance
        self.core = case.started(name)
        self._pieces = [entry.id for entry in self.core.view.pieces]
        self._parts = {part_id for number, part_id in enumerate(self.rows[SHEET_PARTS]) if is_mine(number)}
        self.expected: Dict[Tuple[str, str, str], str] = {}  # 人在這一台寫的最後一次
        self.removed: Set[Tuple[str, str]] = set()
        self._done: List[List[Changed]] = []                 # 可以改回去的

    @property
    def rows(self) -> Rows:
        """這台電腦上的全部內容"""
        return self._case.kept(self.core).rows

    @property
    def scores(self) -> List[str]:
        """只在這一台動的分譜裡，現在有譜的"""
        parts = self.rows[SHEET_PARTS]
        return sorted(part_id for part_id in self._parts if parts.get(part_id, {}).get("md5"))

    # --- 人做的 ---

    def edit(self, step: int) -> None:
        """改一首的一格"""
        piece, key = self._chance.choice(self._pieces), self._chance.choice(self._columns)
        self._do(lambda: self._case.edit(self.core, SHEET_PIECES, piece, **{key: f"{self.name}{step}"}))

    def add_piece(self, step: int) -> None:
        """匯入一首"""
        title = f"{self.name}第{step}首"
        folder = score_folder(self._case.outside, title, f"01-{title}-梆笛.pdf", f"02-{title}-二胡.pdf")
        self._parts.update(each.row_id for each in self._do(lambda: self._case.import_into(self.core, folder)) if each.sheet == SHEET_PARTS)

    def replace_score(self, step: int) -> None:
        """換一份譜"""
        if self.scores:
            part_id = self._chance.choice(self.scores)
            path = numbered_pdf(os.path.join(self._case.outside, f"{step}.pdf"), f"{self.name} {step}")
            self._do(lambda: self._case.replace_score(self.core, part_id, path))

    def remove_voice(self, _step: int) -> None:
        """刪一個聲部"""
        if self.scores:
            self._remove((SHEET_PARTS, self._chance.choice(self.scores)))

    def remove_piece(self, _step: int) -> None:
        """刪自己匯入的一整首"""
        rows = self.rows
        pieces = sorted(piece_id for piece_id in rows[SHEET_PIECES] if piece_id not in self._pieces and any(
            rows[SHEET_EDITIONS][rows[SHEET_PARTS][part_id]["edition_id"]]["piece_id"] == piece_id
            for part_id in self._parts if part_id in rows[SHEET_PARTS]
        ))
        if pieces:
            piece = self._chance.choice(pieces)
            editions = [row_id for row_id, row in rows[SHEET_EDITIONS].items() if row["piece_id"] == piece]
            parts = [row_id for row_id, row in rows[SHEET_PARTS].items() if row["edition_id"] in editions]
            self._remove(*((SHEET_PARTS, part) for part in parts), *((SHEET_EDITIONS, each) for each in editions), (SHEET_PIECES, piece))

    def undo(self, _step: int) -> None:
        """改回上一次做的之前：刪掉的以原本的編號放回去，那之後又改過的格子不動；泠靈填的不改回去"""
        if self._done:
            changes = self._done.pop()
            self._do(lambda: self.core._change(lambda edits: self._put_back(edits, changes)), keep=False)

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
        self.core = self._case.computer(self.name, CrashingWrites(self._chance.randint(1, 12)))
        cell = SHEET_PIECES, self._chance.choice(self._pieces), self._chance.choice(self._columns)
        value = f"{self.name}{step}"
        try:
            self.core.start()
            self._case.jobs.advance(5)
            self._do(lambda: self._case.edit(self.core, *cell[:2], **{cell[2]: value}))
            self._case.jobs.advance(5)
        except Crash:
            pass
        if self.rows[SHEET_PIECES][cell[1]][cell[2]] == value:
            self.expected[cell] = value  # 寫下了才當掉
        self._case.power_off()

    # --- 記著與核對 ---

    def open_again(self, when: str) -> None:
        """打開譜庫，核對還沒連上 Google 時就都在，再開始讀"""
        self.core = self._case.computer(self.name)
        self.check(when)
        self.core.start()

    def check(self, when: str) -> None:
        """人在這一台做過的都還在，刪掉的沒有回來"""
        rows = self.rows
        for (sheet, row_id, key), value in self.expected.items():
            now = rows[sheet].get(row_id)
            self._case.assertIsNotNone(now, f"{when}：{self.name}的一列不見了 {sheet} {row_id}")
            self._case.assertEqual(now[key], value, f"{when}：{self.name}的 {sheet} {row_id} {key}")
        for sheet, row_id in self.removed:
            self._case.assertNotIn(row_id, rows[sheet], f"{when}：{self.name}刪掉的又回來了 {sheet}")

    def _do(self, action: Callable[[], object], keep: bool = True) -> List[Changed]:
        """做一件事，記下改了什麼；keep 是之後改得回去"""
        before = self.rows
        action()
        after = self.rows
        changes = [
            Changed(sheet, row_id, before[sheet].get(row_id), after[sheet].get(row_id))
            for sheet in NUMBERED_SHEETS for row_id in dict.fromkeys((*before[sheet], *after[sheet]))
            if before[sheet].get(row_id) != after[sheet].get(row_id)
        ]
        for change in changes:
            row = change.sheet, change.row_id
            if change.after is None:
                self.removed.add(row)
                self.expected = {cell: value for cell, value in self.expected.items() if cell[:2] != row}
                continue
            self.removed.discard(row)
            self.expected.update({
                (*row, key): value for key, value in change.after.items()
                if key not in FILLED and (change.before is None or change.before[key] != value)
            })
        if keep and changes:
            self._done.append(changes)
        return changes

    def _remove(self, *targets: Tuple[str, str]) -> None:
        """刪掉這幾列（工作表，編號）"""
        self._do(lambda: self._case.remove(self.core, *targets))

    def _put_back(self, edits, changes: Sequence[Changed]) -> None:
        """把 changes 改回去"""
        rows = self.rows
        for sheet, row_id, before, after in changes:
            number, now = _numbers(edits, sheet).get(row_id), rows[sheet].get(row_id)
            if before is None:
                if number is not None:
                    edits.delete(sheet, number)
            elif after is None:
                if number is None:
                    edits.add(sheet, before)
            elif now is not None:
                for key in before:
                    if key not in FILLED and before[key] != after[key] and now[key] == after[key]:
                        edits.set(sheet, number, key, before[key])


def _numbers(edits, sheet: str) -> Dict[str, int]:
    """一張工作表的編號 → 列號"""
    return {record["id"]: number for number, record in numbered_records(edits.tables[sheet], sheet)}


class Round(GoogleCoreTestCase):
    """一輪：兩台電腦同一個譜庫"""

    def go(self, seed: int, steps: int = STEPS) -> None:
        """亂做 steps 步，每一步之後都核對，再等到都送完

        Args:
            seed: 第幾輪：每一步做什麼由它決定
            steps: 做幾步
        """
        self.chance = random.Random(seed)
        self.computers = [
            Computer(self, "甲", ("notes", "genre"), lambda number: number % 2 == 0),
            Computer(self, "乙", ("opus", "instrumentation"), lambda number: number % 2 == 1),
        ]
        around = {"step": 3, "wait": 3, "lose_request": 2, "type": 1}
        names, often = zip(*{**Computer.ACTIONS, **around}.items())
        for step in range(steps):
            computer, (name,) = self.chance.choice(self.computers), self.chance.choices(names, often)
            getattr(self if name in around else computer, name)(step)
            for each in self.computers:
                each.check(f"第 {step} 步 {computer.name} {name}")
        self.google.stop_failing()
        self.jobs.advance(120)
        for each in self.computers:
            each.check("等了兩分鐘")
            self.check_what_it_says(each)
        for _again in range(2):  # 第二次看得到另一台後來送的
            for each in self.computers:
                each.core.start()
            self.jobs.advance(120)
        for each in self.computers:
            each.check("都送完了")
            self.check_the_same(each)
        self.check_drive()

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
        """狀態說都傳了，人做過的就真的都在 Google 上"""
        if computer.core.status.kind is not StatusKind.COMPLETE:
            return
        google = {sheet: {row["id"]: row for row in self.rows_of(sheet)} for sheet in NUMBERED_SHEETS}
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
        self.assertEqual((status.kind, status.unsent, status.conflicts, status.lacking), (StatusKind.COMPLETE, 0, 0, ()), computer.name)
        rows = computer.rows
        for sheet in NUMBERED_SHEETS:
            there, here = {row["id"]: row for row in self.rows_of(sheet)}, {row_id: dict(row) for row_id, row in rows[sheet].items()}
            for row in (*there.values(), *here.values()):
                if sheet == SHEET_PARTS and row["drive_file_id"].startswith("released-"):
                    row["md5"] = ""  # 舊的泠靈沒有寫內容指紋，以 Drive 的為準
            self.assertEqual(here, there, f"{computer.name} {sheet}")
        for part_id, row in rows[SHEET_PARTS].items():
            self.assertIn(row["edition_id"], rows[SHEET_EDITIONS], f"沒有版本的分譜 {part_id}")
            if row["md5"]:
                self.assertEqual(self.google.drive.file(row["drive_file_id"]).md5, row["md5"], f"{computer.name}的 {part_id} 在 Drive 上")

    def check_drive(self) -> None:
        """Drive 上沒有重複的"""
        names = sorted(file.name for file in self.google.drive.everything() if "第" in file.name and file.md5)
        self.assertEqual(names, sorted(set(names)))


class TestAtRandom(unittest.TestCase):
    """亂做很多輪"""

    def test_nothing_done_on_either_computer_is_ever_lost(self):
        for seed in range(ROUNDS):
            with self.subTest(seed=seed):
                self.assertEqual(played(seed), "")


def played(seed: int) -> str:
    """做一輪，回傳哪裡不對；都對時是空字串"""
    case = Round("go")
    try:
        case.setUp()
        case.go(seed)
    except Exception as error:
        place = traceback.extract_tb(error.__traceback__)[-1] if not isinstance(error, AssertionError) else ""
        return f"第 {seed} 輪 {type(error).__name__} {error} {place}"
    finally:
        case.doCleanups()
    return ""


if __name__ == "__main__":
    first, last = (int(each) for each in sys.argv[1:3])
    with ProcessPoolExecutor() as pool:
        wrong = [each for each in pool.map(played, range(first, last), chunksize=8) if each]
    for each in wrong:
        print(each)
    print(f"壞掉 {len(wrong)} / {last - first}")
