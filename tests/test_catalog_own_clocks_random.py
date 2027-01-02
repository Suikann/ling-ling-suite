# -*- coding: utf-8 -*-
"""
好幾台電腦各走各的亂做一通：同一首放譜、復原、刪掉、改成樂章又改回整首，兩首之間移譜，一台做到一半別台已經讀到，還有人直接在 Drive
換掉檔案、刪掉試算表的一整張

跟 tests/test_catalog_core_random.py 不同的是每台各有自己的時鐘與背景工作（tests/catalog_core_case.py 的 OwnClocksCase），而且都擠在同一首上，
移譜的是兩首。最後都看完、選完之後：每一台、試算表與 Drive 一樣；一處只有一列總譜，一個 Drive 檔只歸一列；放過的譜、人換上去的都還找得到；
做完之後不會一直問 Google。

平常跑 ROUNDS 輪；改這一塊時多跑一些，一輪有時間上限，卡死的說得出是哪一輪（tests/random_rounds.py）：

    python tests/test_catalog_own_clocks_random.py 0 1000            # 每一種各 1000 輪
    python tests/test_catalog_own_clocks_random.py 285 286 on_drive  # 只跑那一輪，印出做了什麼
"""
import json
import os
import random
import sys
import traceback
import unittest
from collections import Counter
from typing import Collection, Dict, List, Mapping, Optional, Set, Tuple

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.catalog_conflicts import Conflict
from core.catalog_constants import SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PIECES
from core.catalog_errors import CatalogErrorKind
from core.catalog_models import is_true
from core.catalog_rows import Rows
from core.catalog_view import PieceView
from core.movement_folders import live_folders
from core.piece_edits import BadInfo
from core.piece_info import InfoField
from core.score_moves import movable, planned_moves
from core.voice_edits import NotThere
from services.catalog_core import CatalogCore
from services.score_actions import ScoreNotHere
from tests.catalog_core_case import OwnClocksCase
from tests.random_rounds import Stuck, run_rounds, time_limit

# 跑幾輪（第 0 輪起），一輪幾步
ROUNDS, STEPS = 8, 30
# 每一種都會做的：背景工作做到哪裡、關掉再開、請求失敗、選一處
_ALONG = {"look": 3, "finish": 4, "work_a_bit": 3, "wait": 4, "sync": 2, "lose_request": 1, "reopen": 1, "choose": 2}
# 怎麼玩：幾台電腦、做什麼各有多常
WAYS: Mapping[str, Tuple[int, Mapping[str, float]]] = {
    "same_place": (2, {**_ALONG, "put": 6, "undo": 3, "redo": 2, "take_back": 2, "drop": 1, "swap": 1, "remove_voice": 1, "whole_or_movement": 2}),
    "two": (2, {
        **_ALONG, "put": 4, "undo": 3, "redo": 2, "take_back": 2, "drop": 1, "swap": 1, "remove_voice": 1, "add_voice": 1,
        "remove_piece": 1, "whole_or_movement": 2, "set_title": 1,
    }),
    "three": (3, {
        **_ALONG, "put": 5, "undo": 3, "redo": 1, "take_back": 1.5, "drop": 1, "swap": 2, "remove_voice": 1, "remove_piece": 2,
        "whole_or_movement": 1, "set_title": 1,
    }),
    "on_drive": (2, {
        **_ALONG, "put": 5, "undo": 3, "redo": 2, "take_back": 2, "drop": 1, "swap": 1, "remove_voice": 1, "remove_piece": 0.7,
        "whole_or_movement": 2, "set_title": 1, "replace_on_drive": 2,
    }),
    "sheet_gone": (3, {
        **_ALONG, "choose": 4, "put": 4, "undo": 3, "redo": 1, "take_back": 2, "drop": 1, "swap": 1, "remove_voice": 1,
        "remove_piece": 0.5, "whole_or_movement": 1, "set_title": 1, "lose_sheet": 1.5,
    }),
    "moving": (3, {
        **_ALONG, "move": 6, "put": 3, "undo": 4, "redo": 2, "take_back": 1.5, "drop": 1, "swap": 1, "remove_voice": 1, "remove_piece": 1,
        "whole_or_movement": 1, "set_title": 0.5, "close_right_after": 3,
    }),
    "moving_on_drive": (3, {
        **_ALONG, "move": 5, "put": 3, "undo": 4, "redo": 2, "take_back": 1.5, "drop": 1, "swap": 1, "remove_voice": 1, "remove_piece": 0.7,
        "whole_or_movement": 1, "set_title": 0.5, "replace_on_drive": 2, "close_right_after": 2,
    }),
}
# 做完馬上關掉的是什麼；關著的時候別台做什麼
_JUST_DONE, _MEANWHILE = ("move", "move", "put", "swap", "take_back", "undo"), ("put", "put", "drop", "undo", "swap", "move", "remove_voice", "sync")


class Round(OwnClocksCase):
    """一輪"""

    def runTest(self):
        """由 play 跑"""

    def play(self, seed: int, how: str, skipped: Collection[int] = ()) -> None:
        """亂做 STEPS 步，接著每一台都看完、選完，核對

        每一步各用自己的亂數：拿掉幾步，其他的還是做一樣的事，找得出最少要哪幾步。

        Args:
            seed: 第幾輪
            how: 怎麼玩（WAYS）
            skipped: 哪幾步不做
        """
        count, weights = WAYS[how]
        self.chance, self.log = random.Random(f"{how}{seed}"), []
        self.put_contents: Dict[str, str] = {}  # 放過、沒有復原掉的內容 → 哪一份
        self.by_people: Dict[str, str] = {}     # 人直接在 Drive 換上去的內容 → 哪一份
        self.belongs: Dict[str, Set[str]] = {}  # 人在泠靈裡放在哪幾首過的每一份內容
        self.from_drive: Set[str] = set()       # 人直接在 Drive 換上去過的內容：檔跟著譜走，在哪一首說不準
        self.stirred: Set[str] = set()          # 人換過內容的 Drive 檔
        self.been_thrown: Set[str] = set()      # 進過 Drive 垃圾桶的檔
        self.number = 0
        names = ("甲", "乙", "丙")[:count]
        first = self.started(names[0])
        self.piece = self.import_into(first, self.folder("春江花月夜", "梆笛.pdf", "高胡.pdf"))
        if self.chance.random() < 0.5:
            first.set_info(self.piece, "", first.view.piece(self.piece).edition_id, InfoField.MOVEMENT, "甲段")
        self.pieces = [self.piece]
        if "move" in weights:
            self.pieces.append(self.import_into(first, self.folder("將進酒", "梆笛.pdf", "琵琶.pdf", "高胡.pdf")))
            first.drop_score(first.view.piece(self.pieces[1]).voices[2].part_id)
            self.put_contents.update((row["md5"], row["instrument_name"]) for row in self.kept(first).rows[SHEET_PARTS].values() if row["md5"])
        self.sync(first, seconds=120)
        self.cores = {names[0]: first, **{name: self.started(name) for name in names[1:]}}
        for step in range(STEPS):
            self.chance = random.Random(f"{how}{seed}.{step}")
            name, action = self.chance.choice(names), self.chance.choices([*weights], [*weights.values()])[0]
            if step in skipped:
                continue
            self.log.append(self.try_to(self.cores[name], action))
            self.been_thrown.update(each.id for each in self.google.drive.everything() if each.trashed)
        self.chance = random.Random(f"{how}{seed}.end")
        self.settle()
        self.check()

    def settle(self) -> None:
        """都連得上了：每一台看完、送完，要選的都選完"""
        self.google.stop_failing()
        for core in self.cores.values():
            core.start()
        for _time in range(3):
            self.sync(*self.cores.values(), seconds=120)
        for _time in range(40):
            asked = [core for core in self.cores.values() if core.elsewhere.to_choose]
            if not asked:
                break
            core = self.chance.choice(asked)
            self.log.append(f"最後 {self.name_of(core)} {self.choose(core)}")
            self.sync(core, *self.cores.values(), seconds=120)
        for core in self.cores.values():  # 傳不上去的再試一次
            core.start()
            self.later(core, 120)
        for _time in range(2):
            self.sync(*self.cores.values(), seconds=120)

    def name_of(self, core: CatalogCore) -> str:
        """是哪一台"""
        return self._names[core]

    # --- 在一台電腦上做的；交出寫進紀錄的字 ---

    def any_piece(self) -> str:
        """哪一首：只有移譜的有兩首"""
        return self.chance.choice(self.pieces) if len(self.pieces) > 1 else self.piece

    def spot(self, core: CatalogCore) -> Tuple[str, Optional[PieceView]]:
        """一首的一處：（哪個樂章，那一處的樂器表）；那一首不在時是 None"""
        piece_id = self.any_piece()
        piece = core.view.piece(piece_id)
        if piece is None:
            return "", None
        places = [place.id for place in piece.places] or [""]
        movement_id = self.chance.choice(places)
        return movement_id, core.view.piece(piece_id, movement_id) if movement_id else piece

    def voice(self, core: CatalogCore, has_score: bool = False, with_total: bool = False) -> str:
        """一處的一個聲部

        Args:
            core: 哪一台
            has_score: 要有譜的
            with_total: 連同總譜

        Raises:
            NotThere: 沒有這樣的
        """
        _movement_id, piece = self.spot(core)
        rows = [] if piece is None else [*((piece.score,) if with_total else ()), *piece.voices]
        found = [row.part_id for row in rows if row.part_id and (row.md5 or not has_score)]
        if not found:
            raise NotThere("")
        return self.chance.choice(found)

    def put(self, core: CatalogCore) -> str:
        """放上一份譜，或換掉：總譜或一個聲部"""
        movement_id, piece = self.spot(core)
        if piece is None:
            return ""
        part_id = self.chance.choice([piece.score.part_id, *(voice.part_id for voice in piece.voices)])
        self.number += 1
        label = f"{self.name_of(core)}{self.number}"
        part_id = core.put_score(piece.id, movement_id, part_id, self.score(label))
        md5 = self.contents(core)[part_id]
        self.put_contents[md5] = label
        return f"{label} {md5[:6]} 到 {part_id[:4]}"

    def contents(self, core: CatalogCore) -> Dict[str, str]:
        """分譜 → 內容"""
        return {part_id: row["md5"] for part_id, row in self.kept(core).rows[SHEET_PARTS].items()}

    def undo(self, core: CatalogCore) -> str:
        """復原；放上去的復原掉了就不必找得到"""
        before = {*self.contents(core).values()}
        done = core.undo()
        for md5 in before - {*self.contents(core).values()}:
            self.put_contents.pop(md5, None)
        return "" if done is None else f"{done.spot.part_id[:4]} {done.skipped}"

    def redo(self, core: CatalogCore) -> None:
        """重做"""
        core.redo()

    def take_back(self, core: CatalogCore) -> str:
        """拿回刪掉、換掉的一件"""
        if not core.thrown:
            return ""
        entry, told = self.chance.choice(core.thrown), []
        core.bring_scores(entry.scores, told.append)
        self.clock(core).finish()
        if not told or told[0].failed is not None:
            return "連不上"
        core.take_back(entry.mark, told[0].lost)
        return f"{entry.sheet} {entry.part_id[:4]}"

    def drop(self, core: CatalogCore) -> None:
        """拿掉一份譜"""
        core.drop_score(self.voice(core, has_score=True, with_total=True))

    def swap(self, core: CatalogCore) -> None:
        """兩個聲部的譜對調"""
        first, second = self.voice(core), self.voice(core)
        if first != second:
            core.swap_scores(first, second)

    def move(self, core: CatalogCore) -> str:
        """把一處的幾份譜移到另一首"""
        view = core.view
        places = [place.place for entry in view.pieces for place in entry.places]
        here = [place for place in places if movable(view.at(place))]
        if not here or len({place.piece_id for place in places}) < 2:
            return ""
        source = self.chance.choice(here)
        target = self.chance.choice([place for place in places if place.piece_id != source.piece_id])
        rows = [row.part_id for row in movable(view.at(source))]
        plan = planned_moves(view.at(source), view.at(target), self.chance.sample(rows, self.chance.randint(1, len(rows))), view.book)
        core.move_scores(source, target, plan)
        return " ".join(f"{move.part_id[:4]}→{move.target_id[:4] or '新的'} {move.md5[:6]}" for move in plan.moves)

    def remove_voice(self, core: CatalogCore) -> None:
        """刪掉一個聲部，或總譜那一列"""
        core.remove_voice(self.voice(core, with_total=True))

    def add_voice(self, core: CatalogCore) -> None:
        """加一個聲部"""
        movement_id, piece = self.spot(core)
        if piece is not None:
            core.add_voice(piece.id, movement_id, self.chance.choice(("中胡", "笙", "琵琶")))

    def remove_piece(self, core: CatalogCore) -> None:
        """刪掉整首"""
        core.remove_piece(self.any_piece())

    def whole_or_movement(self, core: CatalogCore) -> str:
        """整首改成一個樂章，或唯一的樂章改回整首"""
        _movement_id, piece = self.spot(core)
        places = core.view.piece(piece.id).places if piece is not None else ()
        if piece is None or len(places) > 1:
            return ""
        self.number += 1
        if not places:
            core.set_info(piece.id, "", piece.edition_id, InfoField.MOVEMENT, f"段{self.number}")
            return "改成樂章"
        for field in (InfoField.MOVEMENT, InfoField.NUMBER):
            core.set_info(piece.id, places[0].id, piece.edition_id, field, "")
        return "改回整首"

    def set_title(self, core: CatalogCore) -> None:
        """改曲名"""
        _movement_id, piece = self.spot(core)
        if piece is not None:
            self.number += 1
            core.set_info(piece.id, "", piece.edition_id, InfoField.TITLE, f"春江{self.number}")

    def choose(self, core: CatalogCore) -> str:
        """選一處"""
        options = [(item, number) for item in core.elsewhere.to_choose for number, each in enumerate(item.options) if not each.fields]
        if not options:
            return ""
        item, number = self.chance.choice(options)
        if number == 0 and isinstance(item.source, Conflict):  # 人看過了，說不要
            for row in item.source.theirs.get(SHEET_PARTS, {}).values():
                self.by_people.pop(row["md5"], None)
        before = self.kept(core).rows
        core.choose(item, number)
        self.note_places(before, self.kept(core).rows)
        return f"選 {item.key[:2]} 第 {number} 個"

    # --- 背景工作 ---

    def look(self, core: CatalogCore) -> None:
        """去看別處有沒有改，還沒做"""
        core.look()

    def finish(self, core: CatalogCore) -> None:
        """排著的都做完"""
        self.clock(core).finish()

    def work_a_bit(self, core: CatalogCore) -> None:
        """排著的只做幾件"""
        for _job in range(self.chance.randint(1, 6)):
            if self.clock(core).busy:
                self.clock(core).step()

    def wait(self, core: CatalogCore) -> None:
        """過一會兒：不到停手的時間、剛好到、更久"""
        self.later(core, self.chance.choice((0.5, 1, 3, 4, 12, 60)))

    def sync(self, *cores: CatalogCore, seconds: float = 60) -> None:
        """看完、送完"""
        super().sync(*cores, seconds=seconds)

    def lose_request(self, _core: CatalogCore) -> None:
        """之後的一個請求斷線：做了沒收到回應，或沒有做"""
        self.google.fail_at(
            self.google.requests + self.chance.randint(1, 6), CatalogErrorKind.OFFLINE, applied=self.chance.random() < 0.6,
        )

    def reopen(self, core: CatalogCore) -> None:
        """關掉再開"""
        self.cores[self.name_of(core)] = self.reopened(core)

    def close_right_after(self, core: CatalogCore) -> str:
        """做一件，到 Drive 了、試算表還沒寫就關掉；別台做了好幾件、過了很久才再打開"""
        name = self.name_of(core)
        told = [self.try_to(core, self.chance.choice(_JUST_DONE))]
        self.finish(core)
        core.stop()
        others = [each for each in self.cores.values() if each is not core]
        for _time in range(self.chance.randint(1, 5)):
            other = self.chance.choice(others)
            told.append(self.try_to(other, self.chance.choice(_MEANWHILE)))
            self.finish(other)
            self.later(other, self.chance.choice((1, 60)))
        self.cores[name] = self.reopened(core)
        return "；".join(told)

    def try_to(self, core: CatalogCore, action: str) -> str:
        """做一件，做不了的寫下為什麼；人在那一台做的，記下每一份放在哪一首"""
        name, before = self.name_of(core), self.kept(core).rows
        try:
            told = getattr(self, action)(core) or ""
        except (NotThere, ScoreNotHere, BadInfo) as error:
            told = type(error).__name__
        if action not in _ALONG and action not in ("close_right_after", "replace_on_drive", "lose_sheet"):
            self.note_places(before, self.kept(core).rows)
        return f"{name} {action} {told}"

    def note_places(self, before: Rows, after: Rows) -> None:
        """人放上、拿掉、移走、選了的每一份，在哪一首放過"""
        for part_id in {*before[SHEET_PARTS], *after[SHEET_PARTS]}:
            old, now = (rows[SHEET_PARTS].get(part_id) for rows in (before, after))
            if (old or {}).get("md5") == (now or {}).get("md5"):
                continue
            for rows, part in ((before, old), (after, now)):
                if part and part["md5"]:
                    self.belongs.setdefault(part["md5"], set()).add(rows[SHEET_EDITIONS][part["edition_id"]]["piece_id"])

    # --- 人在 Drive 上做的 ---

    def replace_on_drive(self, _core: CatalogCore) -> str:
        """人直接把一份譜換成另一份"""
        files = [
            each for each in self.google.drive.everything()
            if each.id.startswith("gen-") and each.md5 and not each.trashed and self.is_in_library(each.id)
        ]
        if not files:
            return ""
        file = self.chance.choice(files)
        self.number += 1
        with open(self.score(f"人{self.number}"), "rb") as f:
            self.google.drive.set_content(file.id, f.read())
        self.by_people.pop(file.md5, None)  # 人自己換掉的
        now = self.google.drive.file(file.id).md5
        self.by_people[now] = f"人{self.number}"
        self.from_drive.add(now)
        self.stirred.add(file.id)
        return f"{file.name} 換成 {now[:6]}"

    # --- 人在試算表上做的 ---

    def lose_sheet(self, _core: CatalogCore) -> str:
        """有人刪掉一張程式用的工作表，舊版泠靈打開時補了一張空白的；有一列哪一台都還沒讀到的先不刪，不然真的沒有了"""
        sheet = self.chance.choice((SHEET_PIECES, SHEET_EDITIONS, SHEET_PARTS, SHEET_MOVEMENTS))
        here = {row_id for core in self.cores.values() for row_id in self.kept(core).rows[sheet]}
        if {row["id"] for row in self.rows_of(sheet)} - here:
            return ""
        header = self.sheets.rows(sheet)[0]
        self.sheets.delete_tab(sheet)
        self.sheets.create_tab(sheet, [header])
        self.sheets.touch()
        return sheet

    # --- 核對 ---

    def check(self) -> None:
        """三邊一樣、都找得到、也停得下來"""
        for name, core in self.cores.items():
            status = core.status
            self.assertEqual((status.kind.name, status.unsent, status.to_choose), ("COMPLETE", 0, 0), f"{name} {status}")
            if not self.stirred:  # 人換過的，試算表寫的內容指紋可能是舊的
                self.assert_same_as_google(core)
            self.assertEqual(self.what_it_sees(core), self.what_it_sees(next(iter(self.cores.values()))), f"{name} 看到的不一樣")
            spots = Counter(
                (row["edition_id"], row["movement_id"]) for row in self.kept(core).rows[SHEET_PARTS].values() if is_true(row["is_score"])
            )
            self.assertEqual([spot for spot, count in spots.items() if count > 1], [], f"{name} 同一處有兩列總譜")
            files = Counter(row["drive_file_id"] for row in self.kept(core).rows[SHEET_PARTS].values() if row["drive_file_id"])
            self.assertEqual([file_id for file_id, count in files.items() if count > 1], [], f"{name} 有兩列登記同一個檔")
        rows = self.kept(next(iter(self.cores.values()))).rows
        for part_id, row in rows[SHEET_PARTS].items():
            if row["md5"] in self.from_drive:
                continue
            piece_id = rows[SHEET_EDITIONS][row["edition_id"]]["piece_id"]
            self.assertIn(piece_id, self.belongs.get(row["md5"], (piece_id,)), f"{part_id[:4]} {row['md5'][:6]} 是別首的譜")
        self.check_drive()
        self.check_nothing_is_lost()
        requests = self.google.requests
        for core in self.cores.values():
            self.later(core, 3600)
        self.assertEqual(self.google.requests, requests, "沒有在看，做完之後不該再問")

    def what_it_sees(self, core: CatalogCore) -> Dict[str, Tuple[str, ...]]:
        """一台的每份分譜：在哪一處、登記的檔、內容"""
        keys = ("edition_id", "movement_id", "drive_file_id", "md5")
        return {part_id: tuple(row[key] for key in keys) for part_id, row in self.kept(core).rows[SHEET_PARTS].items()}

    def check_drive(self) -> None:
        """Drive 上的內容與檔名跟登記的一樣，沒有人要的在垃圾桶裡，不留空的資料夾"""
        drive, seen = self.google.drive, next(iter(self.cores.values()))
        for part_id, row in self.kept(seen).rows[SHEET_PARTS].items():
            if row["drive_file_id"].startswith("gen-"):
                file = drive.file(row["drive_file_id"])
                self.assertEqual(file.md5, row["md5"], f"{part_id} 在 Drive 上")
                # 拿掉過又放回來的，別台剛改好、還沒寫進試算表的檔名沒有人知道是誰取的：照人取的留著，也不登記
                if file.id not in self.been_thrown:
                    self.assertEqual(file.name, row["file_name"], f"{part_id} 在 Drive 上")
            else:
                self.assertFalse(row["md5"] and not row["drive_file_id"], f"{part_id} 有內容，沒有檔")
        self.assert_trash_is_right(self.stirred)
        registered = {row["drive_folder_id"] for row in self.rows_of(SHEET_EDITIONS)} | live_folders(self.kept(seen).rows)
        for core in self.cores.values():  # 建好了、沒收到回應，那份譜就拿掉了的：那一台記著，下次放譜時用它
            registered |= {*self.kept(core).folders.values()}
        for folder in drive.everything():
            if folder.id.startswith("gen-") and not folder.md5 and not folder.trashed and self.drive_path(folder.id).startswith("樂譜/"):
                self.assertTrue(drive.children(folder.id) or folder.id in registered, f"空的資料夾 {self.drive_path(folder.id)}")

    def check_nothing_is_lost(self) -> None:
        """放過、沒有復原掉的，人換上去的，都還在譜庫、在哪一台的紀錄裡；人換上去的留在 Drive 上也算"""
        now = {row["md5"] for row in self.rows_of(SHEET_PARTS)}
        kept: List[str] = [self.text_of(core) for core in self.cores.values()]
        on_drive = {each.md5 for each in self.google.drive.everything() if each.md5 and not each.trashed}
        for contents, still in ((self.put_contents, now), (self.by_people, now | on_drive)):
            for md5, label in contents.items():
                self.assertTrue(md5 in still or any(md5 in text for text in kept), f"{label} {md5[:6]} 哪裡都沒有了")

    def text_of(self, core: CatalogCore) -> str:
        """一台電腦存著的全部"""
        with open(os.path.join(self._folders[core], "catalog.json"), encoding="utf-8") as f:
            return json.dumps(json.load(f))


def played(seed: int, how: str) -> str:
    """做一輪，回傳哪裡不對；都對時是空字串"""
    case = Round()
    try:
        with time_limit(f"{how} 第 {seed} 輪"):
            case.setUp()
            case.play(seed, how)
    except (Exception, Stuck) as error:
        place = traceback.extract_tb(error.__traceback__)[-1] if not isinstance(error, AssertionError) else ""
        return f"{how} 第 {seed} 輪 {type(error).__name__} {error} {place}"
    finally:
        case.doCleanups()
        if os.environ.get("SHOW_ROUND"):
            print(*getattr(case, "log", ()), sep="\n", file=sys.stderr)
    return ""


class TestOwnClocksAtRandom(unittest.TestCase):
    """亂做很多輪"""

    def test_everyone_ends_with_the_same_and_nothing_is_lost(self):
        for how in WAYS:
            for seed in range(ROUNDS):
                with self.subTest(how=how, seed=seed):
                    self.assertEqual(played(seed, how), "")


if __name__ == "__main__":
    run_rounds(played, tuple(WAYS))
