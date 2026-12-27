# -*- coding: utf-8 -*-
"""
兩台電腦亂做一通：改、匯入、換譜、刪、改回去、關掉、當掉，請求隨時失敗或沒收到回應

    - 各做各的：兩台不改同一處。做過的一件都不能不見，刪掉的不能回來，最後兩台跟 Google 一模一樣
    - 改到同一處：沒有看過別台的就改掉的，兩邊的都要說得出來；跟 Google 不同的就是要人選的那幾處，沒有上面的列不能留在譜庫

每一輪的先後由編號決定，失敗的那一輪以同一個編號重來。平常只跑 ROUNDS 輪；改了送出、上傳或合併的規則之後在本機多跑一些：

    python tests/test_catalog_core_random.py 0 3000

加一種做法：在 Computer 加一個方法，列進 Computer.ACTIONS。
"""
import os
import random
import sys
import traceback
import unittest
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from typing import Callable, Dict, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.catalog_conflicts import undecided
from core.catalog_constants import NUMBERED_SHEETS, SHEET_EDITIONS, SHEET_PARTS, SHEET_PIECES, STAMPS
from core.catalog_errors import CatalogErrorKind
from core.catalog_rows import Rows, numbered_records
from core.catalog_status import StatusKind
from core.catalog_trees import above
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

    def __init__(self, case: "Round", name: str, columns: Sequence[str], is_mine: Callable[[int], bool], shares: bool = False):
        """
        Args:
            case: 這一輪
            name: 哪一台
            columns: 只在這一台改曲目的哪幾欄，才不會兩台改到同一格
            is_mine: 原本就在譜庫裡的分譜，第幾份只在這一台換譜與刪除
            shares: 兩台會改到同一處：每一首都刪得掉
        """
        self._shares = shares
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
        return [part_id for part_id, row in self.rows[SHEET_PARTS].items() if part_id in self._parts and row["md5"]]

    # --- 人做的 ---

    def edit(self, step: int) -> None:
        """改一首的一格"""
        pieces, key = [piece for piece in self.rows[SHEET_PIECES] if piece in self._pieces], self._chance.choice(self._columns)
        if pieces:
            piece = self._chance.choice(pieces)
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
        mine = {rows[SHEET_EDITIONS][rows[SHEET_PARTS][part_id]["edition_id"]]["piece_id"] for part_id in self.scores}
        pieces = [piece_id for piece_id in rows[SHEET_PIECES] if self._shares or piece_id in mine and piece_id not in self._pieces]
        if pieces:
            whole = self._case.whole_piece(self.core, self._chance.choice(pieces))
            self._remove(*((sheet, row["id"]) for sheet, row in reversed(whole)))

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
        try:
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
        if self._shares:
            return
        rows = self.rows
        for (sheet, row_id, key), value in self.expected.items():
            now = rows[sheet].get(row_id)
            self._case.assertIsNotNone(now, f"{when}：{self.name}的一列不見了 {sheet} {row_id}")
            self._case.assertEqual(now[key], value, f"{when}：{self.name}的 {sheet} {row_id} {key}")
        for sheet, row_id in self.removed:
            self._case.assertNotIn(row_id, rows[sheet], f"{when}：{self.name}刪掉的又回來了 {sheet}")

    def _do(self, action: Callable[[], object], keep: bool = True) -> List[Changed]:
        """做一件事，記下改了什麼，做到一半當掉的也記；keep 是之後改得回去"""
        before, crash = self.rows, None
        try:
            action()
        except Crash as error:
            crash = error
        after = self.rows
        changes = [
            Changed(sheet, row_id, before[sheet].get(row_id), after[sheet].get(row_id))
            for sheet in NUMBERED_SHEETS for row_id in dict.fromkeys((*before[sheet], *after[sheet]))
            if before[sheet].get(row_id) != after[sheet].get(row_id)
        ]
        self._case.live.note(changes, is_new=keep)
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
        if crash is not None:
            raise crash
        return changes

    def _remove(self, *targets: Tuple[str, str]) -> None:
        """刪掉這幾列（工作表，編號）"""
        self._do(lambda: self._case.remove(self.core, *targets))

    def _put_back(self, edits, changes: Sequence[Changed]) -> None:
        """把 changes 改回去；別台把上面的整首刪掉了的，沒有地方放，不放回去"""
        rows = self.rows
        there = {(sheet, row_id) for sheet, found in rows.items() for row_id in found} | {each[:2] for each in changes}
        for sheet, row_id, before, after in changes:
            number, now = _numbers(edits, sheet).get(row_id), rows[sheet].get(row_id)
            if before is None:
                if number is not None:
                    edits.delete(sheet, number)
            elif after is None:
                if number is None and all(each in there for each in above(sheet, before)):
                    edits.add(sheet, before)
            elif now is not None:
                for key in before:
                    if key not in FILLED and before[key] != after[key] and now[key] == after[key]:
                        edits.set(sheet, number, key, before[key])


def _numbers(edits, sheet: str) -> Dict[str, int]:
    """一張工作表的編號 → 列號"""
    return {record["id"]: number for number, record in numbered_records(edits.tables[sheet], sheet)}


class Live:
    """每一格現在該說得出來的值：沒有人看過它才改掉、也沒有連同它刪掉的"""

    def __init__(self):
        """還沒有人改"""
        self.values: Dict[Tuple[str, str, str], Set[str]] = {}

    def note(self, changes: Sequence[Changed], is_new: bool) -> None:
        """一台電腦改了這些

        Args:
            changes: 改之前是那一台看到的
            is_new: 人打的新的值；改回去的是別人可能早就看過、改掉了的
        """
        for sheet, row_id, before, after in changes:
            for key in (before or after or {}).keys() - FILLED:
                old, new = (row[key] if row is not None else None for row in (before, after))
                if old == new:
                    continue
                cell = self.values.setdefault((sheet, row_id, key), set())
                cell.discard(old)
                if is_new and before is not None and new:
                    cell.add(new)


class Round(GoogleCoreTestCase):
    """一輪：兩台電腦同一個譜庫"""

    def go(self, seed: int, steps: int = STEPS) -> None:
        """亂做 steps 步，每一步之後都核對，再等到都送完

        Args:
            seed: 第幾輪：每一步做什麼由它決定
            steps: 做幾步
        """
        self.chance, self.live = random.Random(seed), Live()
        self.computers = [
            Computer(self, "甲", ("notes", "genre"), lambda number: number % 2 == 0),
            Computer(self, "乙", ("opus", "instrumentation"), lambda number: number % 2 == 1),
        ]
        self.do(steps)
        for each in self.computers:
            each.check("等了兩分鐘")
            self.check_what_it_says(each)
        self.sync()
        for each in self.computers:
            each.check("都送完了")
            self.check_the_same(each)
        self.check_drive()

    def go_over_each_other(self, seed: int, steps: int = STEPS) -> None:
        """同上，兩台改同樣的幾格、換同一份譜、刪掉別台正在改的；沒有人選，最後看兩邊的是不是都還在

        Args:
            seed: 第幾輪
            steps: 做幾步
        """
        self.chance, self.live = random.Random(seed), Live()
        self.computers = [Computer(self, name, ("notes", "genre"), lambda _number: True, shares=True) for name in ("甲", "乙")]
        self.do(steps)
        self.sync()
        google = {sheet: {row["id"]: row for row in self.rows_of(sheet)} for sheet in NUMBERED_SHEETS}
        for row in google[SHEET_PARTS].values():  # 譜的內容以 Drive 上的為準，不看試算表怎麼寫
            if row["drive_file_id"]:
                row["md5"] = self.google.drive.file(row["drive_file_id"]).md5
        self.check_nothing_is_loose(google, "Google")
        for each in self.computers:
            self.check_nothing_is_loose(each.rows, each.name)
            self.check_what_is_asked(each, google)
        everywhere = [google, *(each.rows for each in self.computers)]
        for (sheet, row_id, key), values in self.live.values.items():
            found = {rows[sheet][row_id][key] for rows in everywhere if row_id in rows[sheet]}
            self.assertLessEqual(values, found, f"無聲不見了 {sheet} {row_id} {key}")

    def do(self, steps: int) -> None:
        """亂做 steps 步，每一步之後都核對，最後等兩分鐘"""
        around = {"step": 3, "wait": 3, "lose_request": 2, "type": 1}
        names, often = zip(*{**Computer.ACTIONS, **around}.items())
        for step in range(steps):
            computer, (name,) = self.chance.choice(self.computers), self.chance.choices(names, often)
            getattr(self if name in around else computer, name)(step)
            for each in self.computers:
                each.check(f"第 {step} 步 {computer.name} {name}")
        self.google.stop_failing()
        self.jobs.advance(120)

    def sync(self) -> None:
        """兩台都再讀一次、送完；第二次看得到另一台後來送的"""
        for _again in range(2):
            for each in self.computers:
                each.core.start()
            self.jobs.advance(120)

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
        self.assertEqual((status.kind, status.unsent, status.conflicts), (StatusKind.COMPLETE, 0, 0), f"{computer.name} {status}")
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

    def check_nothing_is_loose(self, rows: Rows, where: str) -> None:
        """每個版本都有曲目，每份分譜都有版本"""
        for row_id, row in rows[SHEET_EDITIONS].items():
            self.assertIn(row["piece_id"], rows[SHEET_PIECES], f"{where}：版本 {row_id} 沒有曲目")
        for row_id, row in rows[SHEET_PARTS].items():
            self.assertIn(row["edition_id"], rows[SHEET_EDITIONS], f"{where}：分譜 {row_id} 沒有版本")

    def check_what_is_asked(self, computer: Computer, google: Rows) -> None:
        """跟 Google 上不同的，都是要人選的；狀態也這麼說"""
        state, status = self.kept(computer.core), computer.core.status
        self.assertEqual(
            (status.kind, status.unsent, status.conflicts),
            (StatusKind.UNDECIDED if state.conflicts else StatusKind.COMPLETE, 0, len(state.conflicts)), f"{computer.name} {status}",
        )
        asked = undecided(state.conflicts)
        for sheet, rows in state.rows.items():
            for row_id in {*rows, *google[sheet]}:
                here, there = rows.get(row_id), google[sheet].get(row_id)
                if (sheet, row_id, "") in asked:
                    self.assertTrue(here is None or there is None, f"{computer.name} {sheet} {row_id} 沒有不同卻要人選")
                    continue
                self.assertTrue(here and there, f"{computer.name} {sheet} {row_id} 只有一邊有，也沒有問")
                strange = {key for key in here if here[key] != there[key] and (sheet, row_id, key) not in asked} - {*STAMPS}
                self.assertEqual(strange, set(), f"{computer.name} {sheet} {row_id} 跟 Google 不同，也沒有問")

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

    def test_what_both_changed_is_asked_about(self):
        for seed in range(ROUNDS):
            with self.subTest(seed=seed):
                self.assertEqual(played(seed, "go_over_each_other"), "")


def played(seed: int, how: str = "go") -> str:
    """做一輪，回傳哪裡不對；都對時是空字串"""
    case = Round(how)
    try:
        case.setUp()
        getattr(case, how)(seed)
    except Exception as error:
        place = traceback.extract_tb(error.__traceback__)[-1] if not isinstance(error, AssertionError) else ""
        return f"{how} 第 {seed} 輪 {type(error).__name__} {error} {place}"
    finally:
        case.doCleanups()
    return ""


if __name__ == "__main__":
    first, last = (int(each) for each in sys.argv[1:3])
    with ProcessPoolExecutor() as pool:
        for how in ("go", "go_over_each_other"):
            wrong = [each for each in pool.map(partial(played, how=how), range(first, last), chunksize=8) if each]
            print(*wrong, f"{how} 壞掉 {len(wrong)} / {last - first}", sep="\n")
