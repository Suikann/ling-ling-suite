# -*- coding: utf-8 -*-
"""
人在 Drive 上把譜、資料夾搬走之後，泠靈的每一種操作都不動它們

人自己的檔與資料夾：內容、名稱、在哪裡、在不在垃圾桶都不變，裡面也不會多出東西。譜庫照樣做得完，要放新的譜時在譜庫裡另外建資料夾。

操作是 tests/test_catalog_undo.py 的 CHANGES（漏了哪一個公開的方法，那裡會擋），加上這裡的 MORE。每一種都在人搬走之後做一次、復原、重做；搬的時候
有：上次打開之後、這一輪看過之後、正要動手之前。正要動手的那幾個問之後才搬的擋不住，不試。每一個請求之前有沒有先問，另外由
tests/drive_guard.py 在每個測試裡守著。

平常只試一部分（每一種操作 × 搬的時候都有）；全部的試一次要幾分鐘：
    python tests/test_catalog_people_move.py [只試哪幾種操作…]
"""
import inspect
import itertools
import os
import sys
import traceback
import unittest
from concurrent.futures import ProcessPoolExecutor
from typing import Callable, Dict, List, Mapping, NamedTuple, Sequence, Set, Tuple

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.catalog_constants import SHEET_EDITIONS, SHEET_HEADERS, SHEET_OVERVIEW, SHEET_PARTS
from core.catalog_status import StatusKind
from core.movement_folders import COLUMN, MovementFolder, as_cell, movement_folders
from core.score_moves import movable, planned_moves
from services.catalog_ports import DrivePort
from tests.catalog_core_case import GoogleCoreTestCase
from tests.drive_guard import ACTS, OTHERS, PUTS, READS
from tests.test_catalog_undo import CHANGES, EveryChange, new_score, rows_of, suite

FILES, MOVEMENTS, EDITIONS, PIECES = "檔", "樂章資料夾", "版本資料夾", "曲目資料夾"
LEVELS = (FILES, MOVEMENTS, EDITIONS, PIECES)
MINE, MISC, THROWN = "搬到自己的資料夾", "搬到雜項", "搬走又丟掉"
FATES = (MINE, MISC, THROWN)
BEFORE, SAME_TURN, JUST_BEFORE = "上次打開之後", "這一輪看過之後", "正要動手之前"
WHENS = (BEFORE, SAME_TURN, JUST_BEFORE)


def _dropped_then_another(core, piece, empty, folder) -> None:
    """刪掉一份譜，送完了，再放別的"""
    for title, movement, part in _first_ones(core, piece):
        core.drop_score(part)
    folder.settle()
    for title, movement, part in _first_ones(core, piece):
        core.put_score(title, movement, part, new_score(folder))


def _first_ones(core, piece) -> List[Tuple[str, str, str]]:
    """「春江花月夜」的第一個聲部，與「春天」每個樂章的第一個：（曲目，樂章，分譜）"""
    rows, song = core._state.rows, suite(core)
    editions = rows_of(core, SHEET_EDITIONS, song.id)
    return [(piece.id, "", piece.voices[0].part_id), *(
        (song.id, row["movement_id"], row["id"]) for row in rows[SHEET_PARTS].values() if row["edition_id"] in editions and row["movement_id"]
    )]


def _new_voices(core, piece, empty, folder) -> None:
    """整首、每個樂章都加一個聲部，放上譜：是新的檔"""
    for title, movement, _part in _first_ones(core, piece):
        core.put_score(title, movement, core.add_voice(title, movement, "中胡"), new_score(folder))


def _typed(column: str, text: str) -> Callable:
    """人在曲目總覽打了每一首的一格"""
    def change(core, piece, empty, folder) -> None:
        """打字，泠靈看到"""
        sheets = folder.case.sheets
        for number, row in enumerate(sheets.rows(SHEET_OVERVIEW)[1:], start=2):
            if any(row):
                sheets.set_cell(SHEET_OVERVIEW, sheets.cell_of(SHEET_OVERVIEW, column, number), f"{text}{number}")
        sheets.touch()
        core.look()
    return change


def _edition_on_page(core, piece, empty, folder) -> None:
    """人在曲目總覽加了兩列：只有一個版本的、已經有兩個版本的，各多一個版本"""
    for title in ("春江花月夜", "春天"):
        folder.case.sheets.type_cells(SHEET_OVERVIEW, 曲名=title, 版本="頁上加的")
    folder.case.sheets.touch()
    core.look()


def _score_in_new_edition(core, piece, empty, folder) -> None:
    """同上，再替新的版本放上譜：這時才建它的資料夾，原本只有一個版本的要搬進曲目資料夾"""
    before = set(core._state.rows[SHEET_EDITIONS])
    _edition_on_page(core, piece, empty, folder)
    folder.settle()
    for edition_id, row in list(core._state.rows[SHEET_EDITIONS].items()):
        if edition_id not in before:
            part_id = core.add_voice(row["piece_id"], "", "嗩吶", edition_id=edition_id)
            core.put_score(row["piece_id"], "", part_id, new_score(folder))


def _twin_movement_folders(core, piece, empty, folder) -> None:
    """試算表上寫了：每個樂章別台也建了一個資料夾，沒有算數，裡面的要搬過來（那一個 PeopleMove.prepare 先建好了）"""
    sheets, column = folder.case.sheets, list(SHEET_HEADERS[SHEET_EDITIONS]).index(COLUMN)
    for number, row in enumerate(sheets.rows(SHEET_EDITIONS)[1:], start=2):
        others = folder.case.twins.get(row[0], {})
        if others:
            known = movement_folders({COLUMN: row[column]})
            cell = as_cell({key: MovementFolder(each.folder_id, True, (others[key],)) for key, each in known.items() if key in others})
            sheets.set_cell(SHEET_EDITIONS, f"{chr(ord('A') + column)}{number}", cell)
    sheets.touch()
    core.look()


def _moved_to_new_piece(core, piece, empty, folder) -> None:
    """整首與每個樂章的譜都移到剛建好、還沒有資料夾的一首：檔要搬過去，那一首的資料夾這時才建"""
    target = core.create_piece("雨夜花")
    for entry in (piece, suite(core)):
        for place in [each.place for one in core.view.pieces if one.id == entry.id for each in one.places]:
            here, there = core.view.at(place), core.view.piece(target)
            rows = [row.part_id for row in movable(here)]
            if rows:
                core.move_scores(place, there.place, planned_moves(here, there, rows, core.view.book))


TWINS = "兩台各建了樂章的資料夾，收在一起"


# CatalogCore 一個方法做不到的：好幾件接著做，與人在試算表上改的。跟 CHANGES 一樣的引數；folder 另外有 settle、case
MORE = {
    "刪譜再放別的": _dropped_then_another,
    TWINS: _twin_movement_folders,
    "加聲部並放譜": _new_voices,
    "移到剛建好的一首": _moved_to_new_piece,
    "頁上改曲名": _typed("曲名", "頁上的曲名"),
    "頁上改版本": _typed("版本", "頁上的版本"),
    "頁上加一個版本": _edition_on_page,
    "頁上加一個版本，放上譜": _score_in_new_edition,
}
OPERATIONS: Mapping[str, Callable] = {**CHANGES, **MORE}


class _Folders:
    """建放著譜的資料夾（tests/catalog_core_case.py 的 folder），操作做到一半要等送完的也用它"""

    def __init__(self, case: "PeopleMove"):
        """
        Args:
            case: 哪一輪
        """
        self.case = case

    def __call__(self, name: str, *files: str) -> str:
        """一個放著譜的資料夾"""
        return self.case.folder(name, *files)

    def settle(self) -> None:
        """都送完"""
        self.case.settle()


# 全部的都試時同時跑幾個行程；平常一種操作試幾個「正要動手之前」
WORKERS, _POINTS = 8, 8


class Plan(NamedTuple):
    """一輪：做什麼，人搬走哪一層的全部、搬去哪裡、什麼時候；point 是正要做第幾次動手之前（從 0 起算），不是那種時候的是 -1"""
    operation: str
    level: str
    fate: str
    when: str
    point: int = -1


class PeopleMove(EveryChange, GoogleCoreTestCase):
    """一輪：「春江花月夜」、「空的」，與有兩個版本、兩個樂章的「春天」，都傳好了"""

    def runTest(self):
        """只當成工具用"""

    def prepare(self, operation: str) -> None:
        """打開、匯入、送完，再替那一件準備好它要的"""
        self.setUp()
        self.core = self.started()
        self.given = self.started_with_everything(self.core)
        self.jobs.advance(60)
        self.mine = self.google.drive.add_folder("我的譜")
        drive = self.google.drive
        self.scores = next(each.id for each in drive.everything() if each.name == "樂譜")
        self.misc = next(each.id for each in drive.everything() if each.name == "雜項")
        self.theirs: Dict[str, tuple] = {}
        self.twins: Dict[str, Dict[str, str]] = {}  # 版本 → 樂章 → 沒有算數的那一個資料夾
        if operation == TWINS:
            self.make_twins()

    def play(self, plan: Plan) -> None:
        """做一輪"""
        self.prepare(plan.operation)
        if plan.when == JUST_BEFORE:
            self.acts.meanwhile[self.google.requests + plan.point] = lambda: self.move_away(plan)
        else:
            self.move_away(plan)
        if plan.when == BEFORE:
            self.core.stop()
            self.core = self.started()
        self.operate(plan.operation)
        for step in (lambda: None, self.core.undo, self.core.redo):
            step()
            self.settle()
            if self.acts.late:  # 請求的先後每次不完全一樣，剛好搬在問過之後的空檔：擋不住
                return
            self.check(plan)

    def make_twins(self) -> None:
        """每個樂章另外有一個同名的資料夾，它的譜在那一個裡；這台電腦還不知道"""
        drive, recorded = self.google.drive, {row["id"] for row in self.rows_of(SHEET_EDITIONS) if row[COLUMN]}
        for row in self.rows_of(SHEET_PARTS):
            if row["movement_id"] and row["drive_file_id"] and row["edition_id"] in recorded:
                folder = drive.file(drive.file(row["drive_file_id"]).parents[0])
                twins = self.twins.setdefault(row["edition_id"], {})
                if row["movement_id"] not in twins:
                    twins[row["movement_id"]] = drive.add_folder(folder.name, folder.parents[0])
                drive.move(row["drive_file_id"], twins[row["movement_id"]])

    def operate(self, operation: str) -> None:
        """做那一件"""
        OPERATIONS[operation](self.core, *self.given, _Folders(self))

    def settle(self) -> None:
        """都送完；在頁上打的要問原本那個版本叫什麼、是哪一首時，選第一個，要填的都填上"""
        self.jobs.advance(60)
        for _question in range(20):
            asked = self.core.elsewhere.to_choose
            if not asked:
                return
            self.core.choose(asked[0], 0, {field.key: "原本的" for field in asked[0].options[0].fields})
            self.jobs.advance(60)

    def points(self, operation: str) -> List[int]:
        """沒有人搬時做那一件、復原、重做，每一次動手之前的那幾個問是從第幾個請求開始的，從現在起算"""
        self.prepare(operation)
        start, before = self.google.requests, len(self.acts.starts)
        self.operate(operation)
        for step in (lambda: None, self.core.undo, self.core.redo):
            step()
            self.settle()
        return [each - start for each in self.acts.starts[before:]]

    # --- 人搬走 ---

    def move_away(self, plan: Plan) -> None:
        """人把那一層的全部搬走，記下那之後人自己的有什麼"""
        drive = self.google.drive
        for item_id in sorted(self.of_level(plan.level)):
            drive.move(item_id, self.misc if plan.fate == MISC else self.mine)
            if plan.fate == THROWN:
                drive.trash(item_id)
        self.theirs = self.outside_library()

    def of_level(self, level: str) -> Set[str]:
        """登記的檔，或樂章、版本、曲目的資料夾，還在譜庫裡的"""
        parts = [row for row in self.rows_of(SHEET_PARTS) if row["drive_file_id"]]
        drive, parent = self.google.drive, lambda file_id: self.google.drive.file(file_id).parents[0]
        if level == FILES:
            found = {row["drive_file_id"] for row in parts}
        elif level == MOVEMENTS:
            found = {parent(row["drive_file_id"]) for row in parts if row["movement_id"]}
        elif level == EDITIONS:
            found = {row["drive_folder_id"] for row in self.rows_of(SHEET_EDITIONS)} - {""}
        else:
            found = {each.id for each in drive.everything() if each.is_folder and each.parents == (self.scores,)}
        return {each for each in found if self.is_in_library(each)}

    # --- 核對 ---

    def check(self, plan: Plan) -> None:
        """人自己的都沒有變、也沒有多出東西；譜庫的都做完了"""
        if self.theirs:
            self.assert_theirs_unchanged(self.theirs)
        status = self.core.status
        self.assertEqual((status.kind, status.unsent, status.not_sent), (StatusKind.COMPLETE, 0, ()), status)
        self.assert_same_as_google(self.core)
        if plan.fate == THROWN:
            return  # 人自己丟掉的還登記著
        for row in self.core._state.rows[SHEET_PARTS].values():
            if row["md5"]:
                file = self.google.drive.file(row["drive_file_id"])
                self.assertEqual((file.md5, file.trashed), (row["md5"], False), row["instrument_name"])


def played(plan: Plan) -> str:
    """做一輪，回傳哪裡不對；都對時是空字串"""
    case = PeopleMove()
    try:
        case.play(plan)
        case.assert_nothing_of_theirs_was_touched()
    except Exception as error:
        place = "" if isinstance(error, AssertionError) else traceback.extract_tb(error.__traceback__)[-1]
        return f"{'、'.join(map(str, plan))}：{type(error).__name__} {str(error)[:600]} {place}"
    finally:
        case.doCleanups()
    return ""


def points_of(operation: str) -> List[int]:
    """正要動手的有哪幾個時候"""
    case = PeopleMove()
    try:
        return sorted(set(case.points(operation)))
    finally:
        case.doCleanups()


def plans(operations: Sequence[str]) -> List[Plan]:
    """每一種搬法、每一個時候"""
    found = []
    for operation in operations:
        found += [Plan(operation, *each) for each in itertools.product(LEVELS, FATES, (BEFORE, SAME_TURN))]
        found += [Plan(operation, level, MINE, JUST_BEFORE, point) for level in LEVELS for point in points_of(operation)]
    return found


def some_plans(number: int, operation: str) -> List[Plan]:
    """平常試的：每一層各一種搬法，搬去哪裡、什麼時候輪著換；正要動手之前的每一層挑兩個時候，從頭到尾平均分"""
    found = [
        Plan(operation, level, FATES[(number + at) % len(FATES)], (BEFORE, SAME_TURN)[(number // 3 + at) % 2])
        for at, level in enumerate(LEVELS)
    ]
    points = points_of(operation)
    picked = [points[at * len(points) // _POINTS] for at in range(_POINTS)] if points else []
    return found + [
        Plan(operation, LEVELS[(number + at) % len(LEVELS)], MINE, JUST_BEFORE, point) for at, point in enumerate(picked)
    ]


class TestEveryOperation(unittest.TestCase):
    """每一種操作"""

    def check(self, part: int) -> None:
        """第 part 份（共八份，讓不同的行程跑）的操作"""
        for number, operation in list(enumerate(OPERATIONS))[part::8]:
            for plan in some_plans(number, operation):
                with self.subTest("、".join(map(str, plan))):
                    self.assertEqual(played(plan), "")

    def test_first_eighth(self):
        self.check(0)

    def test_second_eighth(self):
        self.check(1)

    def test_third_eighth(self):
        self.check(2)

    def test_fourth_eighth(self):
        self.check(3)

    def test_fifth_eighth(self):
        self.check(4)

    def test_sixth_eighth(self):
        self.check(5)

    def test_seventh_eighth(self):
        self.check(6)

    def test_last_eighth(self):
        self.check(7)


class TestGuard(GoogleCoreTestCase):
    """守著每一個請求的那一層（tests/drive_guard.py）自己"""

    def test_every_request_is_told_what_it_does(self):
        """Drive 關口的每個方法，不是讀、不是動，就是都不算：加一個要先說它是哪一種"""
        methods = {name for name, _method in inspect.getmembers(DrivePort, callable) if not name.startswith("_")}
        self.assertEqual(methods, {*READS, *ACTS, *PUTS, *OTHERS})

    def test_acting_without_asking_first_is_caught(self):
        drive = self.connect()._drive
        file = next(each for each in self.google.drive.everything() if each.md5)
        folder = file.parents[0]

        def asked(*item_ids: str) -> None:
            """問過這幾個"""
            for item_id in item_ids:
                drive.get_file(item_id)
        above = [folder, *self.google.drive.file(folder).parents]
        for name, before, is_right in (
            ("沒有問", lambda: None, False), ("只問了它", lambda: asked(file.id), False),
            ("每一層都問了", lambda: asked(file.id, *above), True),
            ("問過之後又做了別的", lambda: (asked(file.id, *above), drive.generate_ids(1)), False),
            ("人搬走了", lambda: (self.google.drive.move(folder, self.google.drive.add_folder("我的譜")), asked(file.id, *above)), False),
        ):
            with self.subTest(name):
                self.acts.wrong.clear()
                before()
                drive.rename_or_move(file.id, name="新的名稱")
                self.assertEqual(not self.acts.wrong, is_right)
        self.acts.wrong.clear()


if __name__ == "__main__":
    todo = plans(sys.argv[1:] or list(OPERATIONS))
    with ProcessPoolExecutor(WORKERS) as pool:
        wrong = [told for told in pool.map(played, todo, chunksize=8) if told]
    print(*wrong, sep="\n")
    print(f"共 {len(todo)} 輪，不對的 {len(wrong)} 輪")
    sys.exit(bool(wrong))
