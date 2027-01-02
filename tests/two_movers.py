# -*- coding: utf-8 -*-
"""
測試用：兩台電腦同時動同一批譜，一台把譜移到別首，另一台換、刪、補、改回去；最後核對每一份譜

三首：「春江花月夜」裡的譜其實是「將進酒」的；將進酒的二胡 2 缺譜，沒有琵琶；「雨夜花」剛建好。每一份譜的內容都不同，看得出哪一份
跑到哪裡去了。

使用範例：
    class TestX(TwoMovers, unittest.TestCase):
        def test_x(self):
            self.begin()
            self.move(self.here, self.source, self.target, "琵琶")
            self.sync()
            self.here.undo()
            self.sync()
            self.check()
"""
import os
import random
import sys
from typing import Dict, List, Mapping, Optional, Set, Tuple

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import CORE_SHEETS, SHEET_EDITIONS, SHEET_PARTS, STAMPS
from core.catalog_drive_names import DriveNames
from core.catalog_rows import Row
from core.catalog_status import StatusKind
from core.catalog_view import SheetPlace, VoiceEntry
from core.constants import LOCALE_ZH_TW
from core.drive_name_keys import file_key
from core.score_moves import MovePlan, movable, planned_moves
from services.catalog_core import CatalogCore, Travelled
from tests.catalog_core_case import GoogleCoreTestCase
from tests.synthetic_pdfs import numbered_pdf

SOURCE, TARGET = ("梆笛", "琵琶", "二胡 I", "二胡 II"), ("梆笛", "二胡 I", "二胡 II", "大提琴")


class TwoMovers(GoogleCoreTestCase):
    """這台（here）與另一台（there），都接著同一個譜庫"""

    def begin(self) -> None:
        """放好三首，兩台都看到了，都還沒有可以復原的"""
        before = self.started("以前的")
        source, target = (self.imported(before, self.folder(
            title, f"00-{title}-總譜.pdf", *(f"0{number}-{title}-{voice}.pdf" for number, voice in enumerate(voices, 1)),
        )) for title, voices in (("春江花月夜", SOURCE), ("將進酒", TARGET)))
        before.drop_score(target.voices[2].part_id)
        piece_id = before.create_piece("雨夜花")
        self.source, self.target, self.third = source.place, target.place, before.view.piece(piece_id).place
        self.jobs.advance(120)
        before.stop()
        self.here, self.there = self.started("這台"), self.started("另一台")
        self.jobs.advance(60)
        self.labels: Dict[str, str] = {}         # 內容 → 是哪一份：「春江花月夜/琵琶」「新的 3」
        self.belongs: Dict[str, Set[str]] = {}   # 內容 → 可以在哪幾首
        self.taken_out: Set[str] = set()         # 人換掉、刪掉過的內容：不必還在樂器表上，在「刪掉的和換掉的」就好
        for place, title in ((self.source, "春江花月夜"), (self.target, "將進酒")):
            for row in movable(self.here.view.at(place)):
                self.labels[row.md5], self.belongs[row.md5] = f"{title}/{row.name or '總譜'}", {place.piece_id}
        self.originals, self.is_chosen = set(self.labels), False

    # --- 做 ---

    def row(self, core: CatalogCore, place: SheetPlace, voice: str) -> VoiceEntry:
        """一處的一個聲部"""
        return next(each for each in core.view.at(place).voices if each.name == voice)

    def move(self, core: CatalogCore, source: SheetPlace, target: SheetPlace, *voices: str) -> MovePlan:
        """把這幾個聲部（省略時是有譜的每一份）移到另一處"""
        before, after = core.view.at(source), core.view.at(target)
        plan = planned_moves(before, after, [row.part_id for row in movable(before) if not voices or row.name in voices], core.view.book)
        core.move_scores(source, target, plan)
        for each in plan.moves:
            self.belongs[each.md5].add(target.piece_id)
            self.taken_out.add(each.old)
        return plan

    def put(self, core: CatalogCore, place: SheetPlace, voice: str) -> str:
        """換成（補上）一份新的，回傳它的內容"""
        return self.put_on(core, place, self.row(core, place, voice))

    def put_on(self, core: CatalogCore, place: SheetPlace, row: VoiceEntry) -> str:
        """同 put，指定是哪一列"""
        number = len(self.labels)
        core.put_score(
            place.piece_id, place.movement_id, row.part_id, numbered_pdf(os.path.join(self.outside, f"新的{number}.pdf"), f"NEW{number}"),
            place.edition_id,
        )
        md5 = core._state.rows[SHEET_PARTS][row.part_id]["md5"]
        self.labels[md5], self.belongs[md5] = f"新的 {number}（{row.name}）", {place.piece_id}
        self.taken_out.add(row.md5)
        return md5

    def take_out(self, core: CatalogCore, place: SheetPlace, voice: str = "", keep_voice: bool = False) -> None:
        """刪掉一個聲部、只刪它的譜（keep_voice），或整首（voice 是空字串）"""
        piece = core.view.at(place)
        self.taken_out |= {row.md5 for row in movable(piece) if not voice or row.name == voice}
        if not voice:
            core.remove_piece(place.piece_id)
        else:
            (core.drop_score if keep_voice else core.remove_voice)(self.row(core, place, voice).part_id)

    def sync(self) -> None:
        """兩台都送完、看過，要人選的不選"""
        for _time in range(3):
            for core in (self.here, self.there):
                core.start()
                core.look()
            self.jobs.advance(150)

    def choose_all(self, chance: Optional[random.Random] = None) -> None:
        """要人選的都選好，直到沒有了

        Args:
            chance: 隨便選；省略時都選第一個
        """
        for _time in range(20):
            asked = [(core, item) for core in (self.here, self.there) for item in core.elsewhere.to_choose]
            if not asked:
                return
            core, item = asked[0]
            before = core._state.rows[SHEET_PARTS]
            core.choose(item, chance.randrange(len(item.options)) if chance is not None else 0)
            self.is_chosen, rows = True, core._state.rows
            for part_id, part in rows[SHEET_PARTS].items():  # 選了用哪一份，就是人放在那一首的
                if part["md5"] in self.belongs and part is not before.get(part_id):
                    self.belongs[part["md5"]].add(rows[SHEET_EDITIONS][part["edition_id"]]["piece_id"])
            self.sync()
        self.fail("選不完")

    def reopen(self) -> None:
        """兩台都關掉再開"""
        self.here.stop()
        self.there.stop()
        self.here, self.there = self.computer("這台"), self.computer("另一台")
        self.sync()

    # --- 看 ---

    @staticmethod
    def stayed(done: Travelled) -> List[Tuple[str, str]]:
        """復原、改回去之後說還留在那裡的每一份：（曲名，聲部）"""
        return [(place.title, place.voice) for place in done.stayed]

    def at(self, core: CatalogCore, place: SheetPlace, voice: str) -> str:
        """一處的一個聲部現在是哪一份；缺譜是「缺」，沒有這個聲部、沒有這首是空字串"""
        piece = core.view.at(place)
        rows = [row for row in piece.voices if row.name == voice] if piece is not None else []
        return "" if not rows else self.labels[rows[0].md5] if rows[0].md5 else "缺"

    def where(self, core: CatalogCore) -> Dict[str, List[Tuple[str, str]]]:
        """每一份在哪裡：內容 → （曲名，聲部）；一開始就在譜庫裡的不看"""
        rows = core._state.rows
        found: Dict[str, List[Tuple[str, str]]] = {}
        for part in rows[SHEET_PARTS].values():
            if part["md5"] in self.labels:
                edition = rows[SHEET_EDITIONS][part["edition_id"]]
                title = next(piece.title for piece in core.view.pieces if piece.id == edition["piece_id"])
                found.setdefault(part["md5"], []).append((title, part["instrument_name"]))
        return found

    def originals_at(self, core, label: str) -> list:
        """一份原本就有的現在在哪裡"""
        return next((places for md5, places in self.where(core).items() if self.labels[md5] == label), [])

    def check(self) -> None:
        """兩台都送完之後：狀態說的是真的，每一份都在對的那一首、至少有一處，一個檔只歸一列，Drive 上真的是它"""
        requests = self.google.requests
        self.jobs.advance(3600)
        self.assertEqual(self.google.requests, requests, "沒有事了還一直送請求")
        for core in (self.here, self.there):
            self.assertEqual((core.status.kind, core.status.unsent), (StatusKind.COMPLETE, 0), f"{core._device} {core.status}")
        self.check_both_see_the_same()
        rows, drive, owners, shared = self.here._state.rows, self.google.drive, {}, set()  # 檔 → 哪一處的哪一份；看過的
        names = DriveNames().of(rows, LOCALE_ZH_TW)
        for part_id, part in rows[SHEET_PARTS].items():
            if part["md5"] not in self.labels:
                continue
            piece_id, label = rows[SHEET_EDITIONS][part["edition_id"]]["piece_id"], self.labels[part["md5"]]
            where = f"「{label}」在 {part['instrument_name']}"
            self.assertIn(piece_id, self.belongs[part["md5"]], f"{where}：變成別首的")
            self.assertTrue(part["drive_file_id"], f"{where}：沒有傳")
            spot, file = (part["edition_id"], part["movement_id"], part["md5"]), drive.file(part["drive_file_id"])
            if owners.setdefault(part["drive_file_id"], spot) == spot and spot in shared:
                continue  # 刪掉又拿回來的，同一處已經有一模一樣的一份：共用一個檔，之後換掉其中一份會另外傳
            self.assertEqual(owners[part["drive_file_id"]], spot, f"{where}：跟別處的共用一個檔")
            shared.add(spot)
            self.assertEqual((self.labels.get(file.md5, file.md5), file.trashed), (label, False), f"{where}：Drive 上的內容，在不在垃圾桶")
            self.assertEqual(file.name, names[piece_id][file_key(part_id)], where)
            self.assertEqual(file.parents[0], rows[SHEET_EDITIONS][part["edition_id"]]["drive_folder_id"], f"{where}：資料夾")
        self.check_nothing_is_lost()

    def check_both_see_the_same(self) -> None:
        """兩台與試算表一模一樣"""
        for sheet in CORE_SHEETS:
            google = self.plain(self.kept_on_google(sheet))
            for core in (self.here, self.there):
                self.assertEqual(self.plain(core._state.rows[sheet]), google, f"{core._device} {sheet}")

    @staticmethod
    def plain(rows: Mapping[str, Row]) -> Dict[str, Dict[str, str]]:
        """一張工作表要比的幾格；什麼時候、在哪裡改的不比，舊的泠靈放的沒有內容指紋"""
        def kept(row: Row) -> Dict[str, str]:
            """一列"""
            is_old = row.get("drive_file_id", "").startswith("released-")
            return {key: value for key, value in row.items() if key not in STAMPS and not (is_old and key == "md5")}
        return {row_id: kept(row) for row_id, row in rows.items()}

    def check_nothing_is_lost(self) -> None:
        """人沒有換掉、刪掉的，一定還在樂器表上；換掉、刪掉過的，不在樂器表上時有一台記著，拿得回來。後來放上、又復原掉的不算"""
        shown, kept = self.where(self.here), {
            change.before["md5"] for core in (self.here, self.there) for thrown in core._state.thrown for change in thrown.step.changes
            if change.sheet == SHEET_PARTS and change.before and "md5" in change.before
        }  # 不看 core.thrown 列出來的：那一首也刪掉了的，把它拿回來才列
        for md5 in self.originals - shown.keys():
            label = self.labels[md5]
            self.assertTrue(md5 in self.taken_out or self.is_chosen, f"「{label}」沒有人刪，卻哪裡都沒有")
            self.assertIn(md5, kept, f"「{label}」不見了，也拿不回來")
