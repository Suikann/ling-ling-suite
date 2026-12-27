# -*- coding: utf-8 -*-
"""
演出頁與泠靈輪流亂改，每一步都跟另外算好的樣子比：打的那一格收進來就是打的，其他一格都沒變

兩台電腦互相插隊的在 tests/test_catalog_core_random.py；那裡只看打的字有沒有不見，這裡看每一格對不對：那一場的名稱、日期、場地，
曲目單的先後、樂章、指揮、獨奏、備註與這場人數，連同頁上寫的。該變成什麼由這個檔自己算，不用 core/concerts.py 的規則。

跑很多輪：python tests/test_concerts_sheet_random.py 0 3000
"""
import os
import random
import sys
import traceback
import unittest
from dataclasses import dataclass, field, replace
from typing import Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import (
    SHEET_CONCERT_HEADCOUNTS, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PERFORMANCES, SHEET_PERFORMANCES_PAGE, SHEET_PIECES,
)
from core.models import Headcount
from tests.catalog_core_case import GoogleCoreTestCase
from tests.random_rounds import Stuck, run_rounds, time_limit

ROUNDS, STEPS = 12, 30
NEW = "新的"
# 曲名 → 樂章；聲部都是這三個，樂譜上各幾個人（大鑼沒填）
PIECES = {"望春風": (), "將軍令": (), "春天": ("Ⅰ", "Ⅱ", "Ⅲ")}
SCORE = {"梆笛": "2", "二胡 I": "6", "大鑼": ""}
COUNTS = ("0", "3", "6-8", "2↑")
DAYS, HALLS = ("2027-07-17", "2027-07-18", "2027-09-01"), ("中山堂", "音樂廳", "")


@dataclass
class Row:
    """曲目單的一列；counts 只有跟樂譜不同的"""
    id: str
    title: str
    movement: str = ""
    conductor: str = ""
    soloist: str = ""
    notes: str = ""
    counts: Dict[str, str] = field(default_factory=dict)


@dataclass
class Concert:
    """一場"""
    id: str
    name: str
    date: str
    venue: str
    rows: List[Row] = field(default_factory=list)


def items(rows: List[Row]) -> List[List[Row]]:
    """一項一項：同一首連著演的樂章，沒有演兩次同一個、指揮與獨奏沒有寫不同的人"""
    found: List[List[Row]] = []
    for row in rows:
        together = found and row.movement and found[-1][0].movement and found[-1][0].title == row.title and (
            row.movement not in [each.movement for each in found[-1]]
        ) and all(len({getattr(each, key) for each in (*found[-1], row)} - {""}) <= 1 for key in ("conductor", "soloist"))
        found[-1].append(row) if together else found.append([row])
    return found


def shared(concert: Concert) -> None:
    """一項的指揮與獨奏，空白的補上"""
    for item in items(concert.rows):
        for key in ("conductor", "soloist"):
            value = next((getattr(each, key) for each in item if getattr(each, key)), "")
            for each in item:
                setattr(each, key, value)


def written(counts: Dict[str, str]) -> str:
    """頁上寫的這場人數，照樂器表的先後"""
    return "、".join(f"{voice} {'不用' if counts[voice] == '0' else counts[voice]}" for voice in SCORE if voice in counts)


class Round(GoogleCoreTestCase):
    """一輪：一台電腦與在試算表上改的人"""

    def setUp(self):
        super().setUp()
        self.core = self.started()
        self.core._change(self._plan)
        for concert in self.core.view.concerts.entries:
            self.core.remove_concert(concert.id)
        self.jobs.advance(60)
        self.pieces = {entry.title: entry for entry in self.core.view.pieces if entry.title in PIECES}

    @staticmethod
    def _plan(edits) -> None:
        """要演的幾首"""
        for number, (title, movements) in enumerate(PIECES.items()):
            piece, edition = f"q{number}", f"r{number}"
            for row in range(1, len(edits.tables[SHEET_PIECES])):
                if title in edits.tables[SHEET_PIECES][row]:
                    edits.set(SHEET_PIECES, row + 1, "title", f"原本的{title}")
            edits.add(SHEET_PIECES, {"id": piece, "title": title, "active_edition_id": edition})
            edits.add(SHEET_EDITIONS, {"id": edition, "piece_id": piece})
            for place, movement in enumerate(movements or ("",), start=1):
                if movement:
                    edits.add(SHEET_MOVEMENTS, {
                        "id": f"{piece}{place}", "piece_id": piece, "movement_number": str(place), "sort_order": str(place),
                    })
                for order, (voice, count) in enumerate(SCORE.items(), start=1):
                    edits.add(SHEET_PARTS, {
                        "edition_id": edition, "movement_id": f"{piece}{place}" if movement else "", "instrument_name": voice,
                        "sort_order": str(order), "headcount_min": count,
                    })

    # --- 現在的樣子 ---

    def now(self) -> List[Concert]:
        """泠靈裡的每一場"""
        views, kept = self.core.view.concerts, self.kept(self.core).rows
        return [Concert(entry.id, entry.name, entry.date, entry.venue, [
            Row(row.id, row.title, row.number, row.conductor, row.soloist, kept[SHEET_PERFORMANCES][row.id]["notes"], {
                voice.name: voice.chosen.stored_text() for voice in views.stage(row.id).voices if voice.is_changed
            }) for row in views.concert(entry.id).rows
        ]) for entry in views.entries]

    def page(self) -> Dict[str, Tuple[str, ...]]:
        """演出頁的每一列"""
        header, *lines = self.sheets.rows(SHEET_PERFORMANCES_PAGE)
        columns = [header.index(name) for name in (
            "編號", "演出名稱", "日期", "場地", "曲名", "樂章", "指揮", "獨奏", "備註", "這場人數",
        )]
        rows = [[str(line[place]) if place < len(line) else "" for place in columns] for line in lines]
        return {row[0]: tuple(row[1:]) for row in rows if any(row)}

    def number(self, row_id: str) -> int:
        """一列在頁上第幾列"""
        rows = self.sheets.rows(SHEET_PERFORMANCES_PAGE)
        return next(number for number, row in enumerate(rows, start=1) if len(row) > 1 and row[1] == row_id)

    # --- 做一步：回傳做完之後該是什麼樣子 ---

    def go(self, seed: int, steps: int = STEPS) -> None:
        """亂做 steps 步，每一步之後都比"""
        self.chance = random.Random(seed)
        self.add_concert(self.now(), 0)
        self.compare_after(self.add_rows, 1)
        for step in range(2, steps):
            act = self.chance.choice((
                self.add_concert, self.add_rows, self.move, self.take_off, self.credit, self.count, self.type_cells, self.type_cells,
                self.type_cells, self.type_cells, self.type_cells, self.type_cells, self.type_row, self.older_row, self.drop_concert,
            ))
            self.compare_after(act, step)

    def compare_after(self, act, step: int) -> None:
        """做一步，等收好、送好，再比"""
        before, self.told = self.now(), ""
        wanted = act(before, step)
        self.sheets.touch()
        for _time in range(2):
            self.core.look()
            self.jobs.advance(60)
        after, where = self.now(), f"第 {step} 步 {act.__name__}"
        self.assertEqual(self.core.elsewhere.to_choose, (), where)
        known = {row.id for concert in before for row in concert.rows}, {concert.id for concert in before}
        is_now, should_be = self.plain(after, *known), self.plain(wanted, *known)
        if is_now != should_be:
            self.fail("\n".join((f"{where} {self.told}", *(f"變成 {each}" for each in is_now if each not in should_be),
                                 *(f"該是 {each}" for each in should_be if each not in is_now))))
        self.assertEqual(self.page(), {
            row.id: (concert.name, concert.date, concert.venue, row.title, str("ⅠⅡⅢ".index(row.movement) + 1) if row.movement else "",
                     row.conductor, row.soloist, row.notes, written(row.counts))
            for concert in after for row in concert.rows
        }, f"{where}：頁上")
        rows = self.kept(self.core).rows
        self.assertLessEqual(
            {row["performance_id"] for row in rows[SHEET_CONCERT_HEADCOUNTS].values()}, rows[SHEET_PERFORMANCES].keys(), f"{where}：留著的人數",
        )
        self.assert_same_as_google(self.core)

    @staticmethod
    def plain(concerts: List[Concert], rows, entries) -> List[str]:
        """比得起來的樣子：這一步才有的，不看編號；還沒有曲目的也算"""
        return sorted(str(replace(
            concert, id=concert.id if concert.id in entries else NEW,
            rows=[
                replace(row, id=row.id if row.id in rows else NEW, counts=dict(sorted(row.counts.items()))) for row in concert.rows
            ],
        )) for concert in concerts)

    def some_row(self, concerts: List[Concert]) -> Optional[Tuple[Concert, Row]]:
        """隨便一列與它的那一場"""
        found = [(concert, row) for concert in concerts for row in concert.rows]
        return self.chance.choice(found) if found else None

    def block(self, concert: Concert, row: Row) -> List[Row]:
        """它自己，或連同那一整項"""
        item = next(item for item in items(concert.rows) if row in item)
        return item if self.chance.random() < 0.5 else [row]

    def add_concert(self, concerts: List[Concert], step: int) -> List[Concert]:
        """在泠靈開一場"""
        made = Concert(NEW, f"第{step}場", self.chance.choice(DAYS), self.chance.choice(HALLS))
        self.core.add_concert(made.name, made.date, made.venue)
        return [*concerts, made]

    def add_rows(self, concerts: List[Concert], _step: int) -> List[Concert]:
        """在泠靈加幾首"""
        if not concerts:
            return concerts
        concert = self.chance.choice(concerts)
        titles = self.chance.choices(list(PIECES), k=self.chance.randint(1, 3))
        picks = [(title, self.chance.choice(PIECES[title] or ("",))) for title in titles]
        concert.rows += [Row(NEW, *pick) for pick in picks]
        shared(concert)
        self.core.add_to_program(concert.id, [
            (self.pieces[title].id, next((each.id for each in self.pieces[title].movements if each.number == movement), ""))
            for title, movement in picks
        ])
        return concerts

    def move(self, concerts: List[Concert], _step: int) -> List[Concert]:
        """在泠靈換先後"""
        found = self.some_row(concerts)
        if found:
            concert, row = found
            block = self.block(concert, row)
            others = [each for each in concert.rows if each not in block]
            place = self.chance.randint(0, len(others))
            self.core.move_in_program([each.id for each in block], others[place - 1].id if place else "")
            concert.rows = [*others[:place], *block, *others[place:]]
            shared(concert)
        return concerts

    def take_off(self, concerts: List[Concert], _step: int) -> List[Concert]:
        """在泠靈從這場拿掉"""
        found = self.some_row(concerts)
        if found:
            concert, row = found
            block = self.block(concert, row)
            self.core.remove_from_program([each.id for each in block])
            concert.rows = [each for each in concert.rows if each not in block]
            shared(concert)
        return concerts

    def credit(self, concerts: List[Concert], step: int) -> List[Concert]:
        """在泠靈改指揮或獨奏"""
        found = self.some_row(concerts)
        if found:
            concert, row = found
            key, value = self.chance.choice(("conductor", "soloist")), self.chance.choice((f"人{step}", "甲指揮", ""))
            self.core.set_credits(row.id, **{key: value})
            self._credit(concert, row, key, value)
        return concerts

    @staticmethod
    def _credit(concert: Concert, row: Row, key: str, value: str) -> None:
        """一整項的都改；改完可能跟旁邊的連成一項"""
        for each in next(item for item in items(concert.rows) if row in item):
            setattr(each, key, value)
        shared(concert)

    def count(self, concerts: List[Concert], _step: int) -> List[Concert]:
        """在泠靈改這場人數"""
        found = self.some_row(concerts)
        if found:
            _concert, row = found
            voice, count = self.chance.choice(list(SCORE)), self.chance.choice((*COUNTS, ""))
            part = next(each.part_id for each in self.core.view.concerts.stage(row.id).voices if each.name == voice)
            self.core.set_stage_headcount(row.id, part, Headcount.parse(count) if count else None)
            row.counts = {key: value for key, value in {**row.counts, voice: count}.items() if value}
        return concerts

    def drop_concert(self, concerts: List[Concert], _step: int) -> List[Concert]:
        """在泠靈刪一場"""
        if len(concerts) < 3:
            return concerts
        gone = self.chance.choice(concerts)
        self.core.remove_concert(gone.id)
        return [concert for concert in concerts if concert is not gone]

    def type_cells(self, concerts: List[Concert], step: int) -> List[Concert]:
        """在演出頁打字：幾場各一格"""
        found = [concert for concert in concerts if concert.rows]
        for concert in self.chance.sample(found, min(len(found), self.chance.randint(1, 3))):
            row = self.chance.choice(concert.rows)
            column = self.chance.choice(
                ("演出名稱", "日期", "場地", "節目序", "指揮", "獨奏", "備註", "樂章", "這場人數", "這場人數"),
            )
            text = {
                "演出名稱": f"表{step}", "日期": self.chance.choice(DAYS), "場地": f"廳{step}", "節目序": str(self.chance.randint(0, 6)),
                "指揮": self.chance.choice((f"表{step}", "甲指揮", "")), "獨奏": f"獨{step}", "備註": f"註{step}",
                "樂章": self.chance.choice(PIECES[row.title] or ("",)), "這場人數": self._counts_typed(),
            }[column]
            self.sheets.set_cell(
                SHEET_PERFORMANCES_PAGE, self.sheets.cell_of(SHEET_PERFORMANCES_PAGE, column, self.number(row.id)), text,
            )
            self.told += f"｜{row.id[:4]} {column}「{text}」"
            self._typed(concert, row, column, text)
        return concerts

    def _counts_typed(self) -> str:
        """看得懂的這場人數，幾個聲部；有時清空"""
        voices = self.chance.sample(list(SCORE), self.chance.randint(0, 3))
        return "、".join(f"{voice} {self.chance.choice(COUNTS)}" for voice in voices)

    def _typed(self, concert: Concert, row: Row, column: str, text: str) -> None:
        """這一格收進之後"""
        if column in ("演出名稱", "日期", "場地"):
            setattr(concert, {"演出名稱": "name", "日期": "date", "場地": "venue"}[column], text)
        elif column in ("指揮", "獨奏"):
            self._credit(concert, row, "conductor" if column == "指揮" else "soloist", text)
        elif column == "備註":
            row.notes = text
        elif column == "這場人數":
            row.counts = dict(each.rsplit(" ", 1) for each in text.split("、") if each)
        elif column == "樂章":
            row.counts = row.counts if row.movement == text else {}  # 每個樂章各有樂器表
            row.movement = text
            shared(concert)
        elif column == "節目序":
            self._put_at(concert, row, int(text))

    def _put_at(self, concert: Concert, row: Row, number: int) -> None:
        """打的是第幾首：頁上寫的節目序跟它一樣的，往前移的在它前面，往後移的在它後面"""
        kept = self.kept(self.core).rows[SHEET_PERFORMANCES]
        orders = {each.id: int(kept[each.id]["program_order"]) for each in concert.rows}
        if number != orders[row.id]:
            others = [each for each in concert.rows if each is not row]
            is_later = number > orders[row.id]
            place = sum(orders[each.id] < number or is_later and orders[each.id] == number for each in others)
            concert.rows = [*others[:place], row, *others[place:]]
            shared(concert)

    def type_row(self, concerts: List[Concert], step: int) -> List[Concert]:
        """在演出頁加一列：寫了哪一場的名稱與日期，或新的一場"""
        title = self.chance.choice(list(PIECES))
        row = Row(NEW, title, self.chance.choice(PIECES[title] or ("",)), f"表{step}", "", f"加{step}")
        counts = self._counts_typed()
        row.counts = dict(each.rsplit(" ", 1) for each in counts.split("、") if each)
        joined = self.chance.choice([None, *(concert for concert in concerts if concert.name)])
        if joined is not None:
            same = [each for each in concerts if (each.name, each.date, each.venue) == (joined.name, joined.date, joined.venue)]
            joined = same[0] if len(same) == 1 else None
        concert = joined or Concert(NEW, f"表{step}場", "2027-10-10", "校內")
        self.sheets.type_cells(
            SHEET_PERFORMANCES_PAGE, 演出名稱=concert.name, 日期=concert.date, 場地=concert.venue, 曲名=title, 樂章=row.movement,
            指揮=row.conductor, 備註=row.notes, 這場人數=counts,
        )
        concert.rows.append(row)
        shared(concert)
        return concerts if joined else [*concerts, concert]

    def older_row(self, concerts: List[Concert], step: int) -> List[Concert]:
        """舊版泠靈加了一筆：沒有場次，同一天、同一個場地的放進那一場"""
        day, hall = self.chance.choice(DAYS), self.chance.choice(HALLS)
        there = [concert for concert in concerts if (concert.date, concert.venue) == (day, hall)]
        if len(there) > 1:
            return concerts
        self.sheets.type_row(SHEET_PERFORMANCES, [f"{step:08x}", "q0", "", day, hall, "舊指揮", "", "planned", str(1000000 * step), f"舊{step}"])
        row = Row(NEW, "望春風", "", "舊指揮", "", f"舊{step}")
        if there:
            there[0].rows.append(row)
            return concerts
        return [*concerts, Concert(NEW, "", day, hall, [row])]


class TestAtRandom(unittest.TestCase):
    """每一輪的先後由編號決定"""

    def test_what_is_typed_is_what_it_becomes_and_nothing_else_changes(self):
        for seed in range(ROUNDS):
            with self.subTest(seed=seed):
                self.assertEqual(played(seed), "")


def played(seed: int, how: str = "go") -> str:
    """做一輪，回傳哪裡不對；都對時是空字串"""
    case = Round(how)
    try:
        with time_limit(f"第 {seed} 輪"):
            case.setUp()
            getattr(case, how)(seed)
    except (Exception, Stuck) as error:
        place = traceback.extract_tb(error.__traceback__)[-1] if not isinstance(error, AssertionError) else ""
        return f"第 {seed} 輪 {type(error).__name__} {error} {place}"
    finally:
        case.doCleanups()
    return ""


if __name__ == "__main__":
    run_rounds(played, ("go",))
