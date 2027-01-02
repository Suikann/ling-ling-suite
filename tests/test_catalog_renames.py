# -*- coding: utf-8 -*-
"""
改了曲名、作曲、樂章、版本名稱、聲部順序或檔名格式之後，Drive 上的資料夾與檔名跟著改，連結不變（core/catalog_renames.py、
services/catalog_renames.py），從譜庫核心改
"""
import itertools
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import (
    CHANGED_ON_SHEET, CLUB_SETTING_VOICE_LANGUAGE, SHEET_CLUB_SETTINGS, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_OVERVIEW, SHEET_PARTS,
    SHEET_PARTS_PAGE, SHEET_PIECES,
)
from core.catalog_drive_names import DriveNames
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_status import StatusKind, Why
from core.constants import LOCALE_EN, LOCALE_ZH_TW
from core.drive_name_keys import file_key, movement_key
from core.movement_folders import movement_folders
from core.piece_info import InfoField
from services.catalog_core import CatalogCore
from services.catalog_sending import QUIET_SECONDS
from tests.catalog_core_case import GoogleCoreTestCase, add_places
from tests.failing_writes import Crash

FILES = ("00-春天-總譜.pdf", "01-春天-梆笛.pdf", "02-春天-二胡.pdf")


class RenamesTestCase(GoogleCoreTestCase):
    """一台電腦匯入「春天」（梆笛、二胡），傳好了"""

    def setUp(self):
        super().setUp()
        self.core = self.started()
        self.piece = self.import_into(self.core, self.folder("春天", *FILES))
        self.jobs.advance(60)
        self.edition = next(row["id"] for row in self.rows(SHEET_EDITIONS) if row["piece_id"] == self.piece)

    def rows(self, sheet: str) -> list:
        """這台電腦上一張工作表的每一列"""
        return list(self.kept(self.core).rows[sheet].values())

    def paths(self) -> dict:
        """這一首登記的每一份譜：Drive 檔的 ID → 在 Drive 上的哪裡"""
        editions = {row["id"] for row in self.rows(SHEET_EDITIONS) if row["piece_id"] == self.piece}
        return {
            row["drive_file_id"]: self.drive_path(row["drive_file_id"]) for row in self.rows(SHEET_PARTS)
            if row["edition_id"] in editions and row["drive_file_id"]
        }

    def names(self) -> list:
        """同上，只要在哪裡，依名稱"""
        return sorted(self.paths().values())

    def finish(self, core: CatalogCore = None) -> None:
        """等到全部做好"""
        self.jobs.advance(60)
        status = (core or self.core).status
        self.assertEqual((status.kind, status.unsent, status.not_sent), (StatusKind.COMPLETE, 0, ()))

    def with_places(self) -> dict:
        """再加上第二個版本與兩個樂章，每一處都有譜；回傳樂章的編號 → 名稱"""
        self.core._change(lambda edits: add_places(edits, self.piece))
        for row in self.rows(SHEET_PARTS):
            if not row["md5"] and row["edition_id"] in {each["id"] for each in self.rows(SHEET_EDITIONS) if each["piece_id"] == self.piece}:
                self.replace_score(self.core, row["id"], os.path.join(self.folder(row["id"], "a.pdf"), "a.pdf"))
        self.finish()
        return {row["id"]: row["name"] for row in self.rows(SHEET_MOVEMENTS) if row["piece_id"] == self.piece}

    def with_movements(self, *numbers: str) -> list:
        """這個版本裡再加上只有編號的樂章，各有梆笛與二胡，只有梆笛有譜；回傳樂章的編號，依先後"""
        def plan(edits):
            """每個樂章兩個聲部"""
            found = []
            for number in numbers:
                found.append(edits.add(SHEET_MOVEMENTS, {"piece_id": self.piece, "movement_number": number, "sort_order": number}))
                for place, voice in enumerate(("梆笛", "二胡"), start=1):
                    edits.add(SHEET_PARTS, {
                        "edition_id": self.edition, "movement_id": found[-1], "instrument_name": voice, "sort_order": str(place),
                    })
            return found
        movements = self.core._change(plan)
        for movement in movements:
            self.put_score(movement, "梆笛")
        self.finish()
        return movements

    def put_score(self, movement: str, voice: str, core: CatalogCore = None) -> None:
        """一個樂章的一個聲部放上譜，在 core 那一台；整首的樂章是空字串"""
        part = next(
            row["id"] for row in self.rows(SHEET_PARTS)
            if (row["edition_id"], row["movement_id"], row["instrument_name"]) == (self.edition, movement, voice)
        )
        self.replace_score(core or self.core, part, os.path.join(self.folder(part, "a.pdf"), "a.pdf"))

    def renumber(self, *numbers) -> None:
        """依序改樂章的編號：（樂章，第幾樂章）"""
        for movement, number in numbers:
            self.core.set_info(self.piece, movement, self.edition, InfoField.NUMBER, number)

    def power_off_after(self, *file_ids: str, opens: bool = True) -> list:
        """一在 Drive 上改好、搬好其中一個檔就斷電，之後的都沒有做、沒有記；再開

        Args:
            file_ids: 哪幾個 Drive 檔
            opens: 要不要再開

        Returns:
            那時候 Drive 上叫什麼（names）
        """
        def power_off(moved: str) -> None:
            """這台電腦停住了"""
            if moved in file_ids:
                self.google.drive.when_moved = lambda _file_id: None
                self.core.stop()
                raise Crash()
        self.google.drive.when_moved = power_off
        with self.assertRaises(Crash):
            self.jobs.advance(60)
        names = self.names()
        if opens:
            self.core = self.started()
        return names

    def assert_in_place(self, core: CatalogCore = None) -> None:
        """這一首的每一份都在自己的樂章的資料夾裡、叫現在該叫的；一個樂章一個資料夾，沒有空的、多出來的"""
        rows = self.kept(core or self.core).rows
        names = DriveNames().of(rows, LOCALE_ZH_TW)[self.piece]
        drive, editions = self.google.drive, {row["id"]: row for row in rows[SHEET_EDITIONS].values() if row["piece_id"] == self.piece}
        homes, used = {row["drive_folder_id"] for row in editions.values()}, {}
        for part in rows[SHEET_PARTS].values():
            if part["edition_id"] not in editions or not part["drive_file_id"]:
                continue
            file = drive.file(part["drive_file_id"])
            self.assertEqual(file.name, names[file_key(part["id"])])
            place = (part["edition_id"], part["movement_id"])
            self.assertEqual(used.setdefault(place, file.parents[0]), file.parents[0], f"{file.name} 不跟同一個樂章的在一起")
            if part["movement_id"]:
                self.assertEqual(drive.file(file.parents[0]).name, names[movement_key(*place)])
            else:
                self.assertEqual(file.parents[0], editions[place[0]]["drive_folder_id"])
        self.assertEqual(len(set(used.values())), len(used), "兩個樂章放在同一個資料夾")
        self.assertEqual([
            each.name for each in drive.everything()
            if each.is_folder and not drive.is_trashed(each.id) and homes & set(each.parents) and each.id not in used.values()
            and each.id not in homes
        ], [], "多出來的資料夾")


class TestWhichFolder(RenamesTestCase):
    """樂章的資料夾以 ID 認，不以名稱：編號往後挪、名稱對調時不會放錯"""

    def test_numbers_that_move_along(self):
        first, second = self.with_movements("1", "2")
        folders = {path: self.google.drive.file(file_id).parents for file_id, path in self.paths().items()}
        self.renumber((second, "3"), (first, "2"))
        self.finish()
        self.assert_in_place()
        after = {path: self.google.drive.file(file_id).parents for file_id, path in self.paths().items()}
        self.assertEqual(after["樂譜/春天/Ⅱ/01-春天 Ⅱ-梆笛.pdf"], folders["樂譜/春天/Ⅰ/01-春天 Ⅰ-梆笛.pdf"])

    def test_two_that_change_places(self):
        first, second = self.with_movements("1", "2")
        self.core.set_info(self.piece, first, self.edition, InfoField.MOVEMENT, "暫時")
        self.renumber((first, ""), (second, "1"), (first, "2"))
        self.core.set_info(self.piece, first, self.edition, InfoField.MOVEMENT, "")
        self.finish()
        self.assert_in_place()

    def test_a_score_put_in_after_the_numbers_moved(self):
        """上一次傳的時候記著的資料夾，名稱給了別的樂章之後不能再用"""
        first, second = self.with_movements("1", "2")
        self.renumber((second, "3"))
        self.finish()
        self.renumber((first, "2"))
        self.finish()
        for movement in (first, second):
            self.put_score(movement, "二胡")
        self.finish()
        self.assert_in_place()

    def test_a_movement_twice_a_whole_piece_in_between(self):
        for voice in ("琵琶", "中阮"):
            movement = self.core.set_info(self.piece, "", self.edition, InfoField.MOVEMENT, "水鄉綠野")
            self.finish()
            self.core.add_voice(self.piece, movement, voice)
            self.put_score(movement, voice)
            self.finish()
            self.assert_in_place()
            self.core.set_info(self.piece, movement, self.edition, InfoField.MOVEMENT, "")
            self.finish()
            self.assert_in_place()

    def test_another_computer_knows_the_folder_too(self):
        """記在譜庫目錄上：別台、重開之後都認得，不看名稱"""
        first, second = self.with_movements("1", "2")
        other = self.started("另一台")
        for movement, number in ((second, "3"), (first, "2")):
            other.set_info(self.piece, movement, self.edition, InfoField.NUMBER, number)
        self.jobs.advance(60)
        self.finish(other)
        self.core.look()
        self.finish()
        for movement in (first, second):
            self.put_score(movement, "二胡")
        self.finish()
        self.assert_in_place()

    def test_a_library_from_before_is_told_apart_once(self):
        """以前的版本沒有記是哪個資料夾：第一次照裡面的譜與以前的名稱認，之後照 ID"""
        first, second = self.with_movements("1", "2")
        self.forget_folders()
        self.renumber((second, "3"), (first, "2"))
        self.finish()
        self.assert_in_place()
        self.assertTrue(all(row["movement_folders"] for row in self.rows(SHEET_EDITIONS) if row["piece_id"] == self.piece))

    def test_two_computers_open_a_library_from_before(self):
        """這台改了編號、Drive 上已經改名，另一台還不知道就補傳：放進同一個資料夾"""
        first, second = self.with_movements("1", "2")
        self.forget_folders()
        other = self.started("另一台")
        self.renumber((second, "3"), (first, "2"))
        self.finish()
        for movement in (first, second):
            self.put_score(movement, "二胡", other)
        self.jobs.advance(60)
        self.agree(self.core, other)
        self.assert_in_place()
        self.assertEqual(self.folders_ever_made(), 2)

    def test_a_movement_in_two_folders_ends_up_in_one(self):
        """同上，資料夾裡還有人放的檔，另一台分不清而另建了一個：譜都搬進同一個，人的那一份不動"""
        first, second = self.with_movements("1", "2")
        self.forget_folders()
        folder = self.google.drive.file(next(file_id for file_id, path in self.paths().items() if "/Ⅰ/" in path)).parents[0]
        mine = self.google.drive.add_file("指法.pdf", folder, b"%PDF-1.4 mine")
        other = self.started("另一台")
        self.renumber((second, "3"), (first, "2"))
        self.finish()
        self.put_score(first, "二胡", other)
        self.jobs.advance(60)
        self.agree(self.core, other)
        places = {self.google.drive.file(file_id).parents for file_id, path in self.paths().items() if "/Ⅱ/" in path}
        self.assertEqual((len(places), sum("/Ⅱ/" in path for path in self.names())), (1, 2))
        self.assertEqual((self.google.drive.file(mine).name, self.google.drive.file(mine).parents), ("指法.pdf", (folder,)))
        self.google.drive.trash(mine)
        for core in (self.core, other):
            core.start()
        self.agree(self.core, other)
        self.assert_in_place()

    def test_the_answer_lost_when_two_folders_become_one(self):
        """同上，寫進試算表說這兩個要合在一起的那一次，回應沒收到：再讀到時不會當成這台不要了，另一個裡面的還是搬過來"""
        for number in range(1, 5):
            with self.subTest(number=number):
                self.doCleanups()
                self.setUp()
                first, second = self.with_movements("1", "2")
                self.forget_folders()
                folder = self.google.drive.file(next(file_id for file_id, path in self.paths().items() if "/Ⅰ/" in path)).parents[0]
                mine = self.google.drive.add_file("指法.pdf", folder, b"%PDF-1.4 mine")
                other = self.started("另一台")
                self.renumber((second, "3"), (first, "2"))
                self.finish()
                self.put_score(first, "二胡", other)
                self.sheets.fail_write(number, CatalogErrorKind.OFFLINE, applied=True)
                self.jobs.advance(120)
                self.google.drive.trash(mine)
                for core in (self.core, other):
                    core.start()
                self.agree(self.core, other)
                self.assert_in_place()

    def test_a_folder_the_other_computer_took_for_another_movement(self):
        """兩台第一次打開以前的譜庫，把同一個資料夾認成不同樂章的：照試算表的，兩個樂章的譜還是各在自己的資料夾，名稱也對"""
        first, second = self.with_movements("1", "2")
        self.forget_folders()
        folder = self.google.drive.file(next(file_id for file_id, path in self.paths().items() if "/Ⅱ/" in path)).parents[0]
        self.put_score(second, "二胡")
        self.renumber((first, "4"))
        number = next(number for number, line in enumerate(self.sheets.rows(SHEET_EDITIONS), start=1) if line and line[0] == self.edition)
        while folder not in self.kept(self.core).rows[SHEET_EDITIONS][self.edition]["movement_folders"]:
            self.assertTrue(self.jobs.one_more())
        self.assertEqual(self.row_of(SHEET_EDITIONS, id=self.edition)["movement_folders"], "")
        cell = self.sheets.cell_of(SHEET_EDITIONS, "樂章資料夾 ID", number)
        self.sheets.set_cell(SHEET_EDITIONS, cell, json.dumps({first: folder}))
        self.sheets.touch()
        self.agree(self.core)
        self.assert_in_place()

    def test_folders_noted_there_while_this_computer_makes_another_home_are_not_passed_back_and_forth(self):
        """那台剛記下樂章的資料夾，這台還不知道；版本的資料夾被人搬走又丟掉，這台要放新的譜、換了一個：記著的跟著原本那個不算數，兩台不會一直
        一個拿掉、一個放回去"""
        first, _second = self.with_movements("1", "2")
        self.forget_folders()
        other = self.started("另一台")
        self.put_score(first, "二胡", other)
        self.finish(other)
        self.assertTrue(json.loads(self.row_of(SHEET_EDITIONS, id=self.edition)["movement_folders"]))
        drive, home = self.google.drive, self.row_of(SHEET_EDITIONS, id=self.edition)["drive_folder_id"]
        drive.move(home, drive.add_folder("我的"))
        drive.trash(home)
        part = self.core.add_voice(self.piece, "", "笙")
        self.core.put_score(self.piece, "", part, os.path.join(self.folder("笙的", "笙.pdf"), "笙.pdf"))
        for core in (self.core, other) * 3:
            core.look()
            self.jobs.advance(120)
        for core in (self.core, other):
            self.assert_same_as_google(core)
        self.assertNotIn(home, (self.row_of(SHEET_EDITIONS, id=self.edition)["drive_folder_id"], ""))
        times = self.google.sheets_requests
        for core in (self.core, other) * 2:
            core.start()
            self.jobs.advance(120)
        writes = self.google.sheets_requests - times
        for core in (self.core, other) * 2:
            core.start()
            self.jobs.advance(120)
        self.assertEqual(self.google.sheets_requests - times, 2 * writes)

    @staticmethod
    def fail_for_now() -> None:
        """Google 沒有照平常回應"""
        raise CatalogError(CatalogErrorKind.OTHER, "500")

    def test_a_movement_put_in_a_home_that_does_not_count_comes_over(self):
        """這台剛加的一首已經登記了資料夾，那台還不知道，把整首改成樂章、又放了別的聲部：那台自己建的版本資料夾不算數，在那裡面替樂章建的也是，
        譜都搬到登記的那一個，不會一個樂章分在兩個資料夾"""
        self.google.drive.create_folder = lambda *_given: self.fail_for_now()
        self.piece = self.import_into(self.core, self.folder("秋思", "01-秋思-梆笛.pdf"))
        self.jobs.advance(60)
        self.core.stop()
        del self.google.drive.create_folder
        self.assertEqual(self.row_of(SHEET_EDITIONS, piece_id=self.piece)["drive_folder_id"], "")
        self.edition = self.row_of(SHEET_EDITIONS, piece_id=self.piece)["id"]
        other = self.started("另一台")
        self.core = self.started()
        self.finish()
        self.assertTrue(self.row_of(SHEET_EDITIONS, id=self.edition)["drive_folder_id"])
        movement = other.set_info(self.piece, "", self.edition, InfoField.MOVEMENT, "秋夜")
        for voice in ("二胡", "笙"):
            part = other.add_voice(self.piece, movement, voice)
            other.put_score(self.piece, movement, part, os.path.join(self.folder(voice, "a.pdf"), "a.pdf"))
        self.jobs.advance(120)
        self.agree(self.core, other)
        self.assertEqual({os.path.dirname(path) for path in self.names()}, {"樂譜/秋思/秋夜"})
        self.assertEqual(len({self.google.drive.file(file_id).parents[0] for file_id in self.paths()}), 1)
        self.assert_in_place()
        homes = [each.id for each in self.google.drive.everything() if each.is_folder and each.name == "秋思" and not each.trashed]
        self.assertEqual(homes, [self.row_of(SHEET_EDITIONS, id=self.edition)["drive_folder_id"]], "沒有算數的那一個空了就丟")

    def test_two_folders_of_the_same_name_from_before_become_one(self):
        first, _second = self.with_movements("1", "2")
        self.put_score(first, "二胡")
        self.finish()
        moved = next(file_id for file_id, path in self.paths().items() if "/Ⅰ/" in path)
        self.google.drive.move(moved, self.google.drive.add_folder("Ⅰ", self.home))
        self.forget_folders()
        self.renumber((first, "4"))
        self.finish()
        self.assert_in_place()

    def drop_the_only_score(self) -> tuple:
        """以前的版本建的一個樂章，唯一的一份刪掉了，資料夾還沒認過。回傳樂章、那個聲部的分譜、它的資料夾"""
        movement, _second = self.with_movements("1", "2")
        self.forget_folders()
        part = next(row for row in self.rows(SHEET_PARTS) if row["movement_id"] == movement and row["instrument_name"] == "梆笛")
        folder = self.google.drive.file(part["drive_file_id"]).parents[0]
        self.core.drop_score(part["id"])
        self.finish()
        self.assertFalse(self.google.drive.children(folder))
        return movement, part["id"], folder

    def test_the_only_score_dropped_and_put_in_again(self):
        """空的資料夾跟著丟掉了；再放的都在同一個"""
        movement, _part, folder = self.drop_the_only_score()
        self.assertTrue(self.google.drive.is_trashed(folder))
        for voice in ("二胡", "梆笛"):
            self.put_score(movement, voice)
            self.finish()
            self.assert_in_place()

    def test_the_folder_taken_back_with_its_only_score_gets_the_new_name(self):
        """丟掉的那段時間改了編號：資料夾跟著譜拿回來，還叫以前的，認得它也要改得了名稱"""
        movement, part, folder = self.drop_the_only_score()
        self.renumber((movement, "5"))
        self.finish()
        self.core.take_back(next(entry for entry in self.core.thrown if entry.part_id == part).mark)
        self.finish()
        self.renumber((movement, "6"))
        self.finish()
        self.assert_in_place()
        self.assertEqual((self.google.drive.file(folder).name, self.folders_ever_made()), ("Ⅵ", 2))

    def test_a_score_taken_back_after_another_computer_made_a_folder(self):
        """後來才打開的那一台不記得刪過，分不清空的是不是人建的，另外建一個；拿回來的、再放一份的都放進同一個，原本的丟掉"""
        for name in ("拿回來", "再放一份"):
            with self.subTest(name=name):
                self.setUp()
                movement, part, folder = self.drop_the_only_score()
                other = self.started(f"後來才打開的{name}")
                self.put_score(movement, "二胡", other)
                self.jobs.advance(60)
                self.agree(self.core, other)
                self.assertEqual(self.folders_ever_made(), 3)
                if name == "拿回來":
                    self.core.take_back(next(entry for entry in self.core.thrown if entry.part_id == part).mark)
                else:
                    self.put_score(movement, "梆笛")
                self.jobs.advance(60)
                self.agree(self.core, other)
                self.assert_in_place()
                self.assertTrue(self.google.drive.is_trashed(folder))

    @property
    def home(self) -> str:
        """這個版本在 Drive 上的資料夾"""
        return next(row["drive_folder_id"] for row in self.rows(SHEET_EDITIONS) if row["id"] == self.edition)

    def agree(self, *cores: CatalogCore) -> None:
        """每一台都收進別台的、做完"""
        for core in (*cores, *cores):
            core.look()
            self.jobs.advance(60)
        for core in cores:
            self.finish(core)

    def folders_ever_made(self) -> int:
        """這個版本的資料夾裡建過幾個子資料夾，連同丟掉的"""
        return sum(each.is_folder and self.home in each.parents for each in self.google.drive.everything())

    def forget_folders(self) -> None:
        """像以前的版本建的：譜庫目錄上沒有記樂章的資料夾，這台電腦是第一次打開"""
        self.core.stop()
        lines = self.sheets.rows(SHEET_EDITIONS)
        for number, line in enumerate(lines, start=1):
            if number > 1 and any(line):
                self.sheets.set_cell(SHEET_EDITIONS, self.sheets.cell_of(SHEET_EDITIONS, "樂章資料夾 ID", number), "")
        self.sheets.touch()
        self.core = self.started("第一次打開的")
        self.finish()
        self.assertFalse(any(row["movement_folders"] for row in self.rows(SHEET_EDITIONS)))


class TestFoldersPeopleMade(RenamesTestCase):
    """人自己建的資料夾、放到別處的檔不動"""

    def test_what_was_put_elsewhere_stays_there(self):
        folder = next(row["drive_folder_id"] for row in self.rows(SHEET_EDITIONS) if row["piece_id"] == self.piece)
        mine = next(file_id for file_id, path in self.paths().items() if "梆笛" in path)
        made = self.google.drive.add_folder("我放的", folder)
        self.google.drive.rename_or_move(mine, add_parent=made, remove_parents=[folder])
        movement = self.core.set_info(self.piece, "", self.edition, InfoField.MOVEMENT, "水鄉綠野")
        self.finish()
        self.assertEqual(self.google.drive.file(mine).parents, (made,))
        self.assertFalse(self.google.drive.is_trashed(made))
        self.assertIn("樂譜/春天/水鄉綠野/02-水鄉綠野-二胡.pdf", self.names())
        self.core.set_info(self.piece, movement, self.edition, InfoField.MOVEMENT, "")
        self.finish()
        self.assertEqual(self.google.drive.file(mine).parents, (made,))
        self.assertFalse(self.google.drive.is_trashed(made))

    def test_a_file_moved_out_of_the_library_is_theirs(self):
        """搬到譜庫外面的：改曲名、改成樂章都不動它"""
        mine, other = (next(file for file, path in self.paths().items() if voice in path) for voice in ("梆笛", "二胡"))
        for place in (self.google.drive.add_folder("我的譜"), self.google.drive.add_folder("雜項的", self.released.root)):
            self.google.drive.move(mine, place)
            name = self.google.drive.file(mine).name
            self.edit(self.core, SHEET_PIECES, self.piece, title=f"四季{place}")
            self.finish()
            self.assertEqual(self.google.drive.file(mine).name, name)
            self.assertIn(f"四季{place}", self.google.drive.file(other).name)
        self.core.set_info(self.piece, "", self.edition, InfoField.MOVEMENT, "水鄉綠野")
        self.finish()
        self.assertEqual((self.google.drive.file(mine).name, self.google.drive.file(mine).parents), (name, (place,)))

    def test_a_folder_of_theirs_registered_as_the_edition_is_left_alone(self):
        """人在試算表上貼了自己資料夾的連結：裡面的檔、資料夾的名稱都是人的"""
        made = self.google.drive.add_folder("我的春天")
        files = {file_id: self.google.drive.file(file_id).name for file_id in self.paths()}
        for file_id in files:
            self.google.drive.move(file_id, made)
        self.edit(self.core, SHEET_EDITIONS, self.edition, drive_folder_id=made)
        self.edit(self.core, SHEET_PIECES, self.piece, title="四季")
        self.finish()
        self.core.set_info(self.piece, "", self.edition, InfoField.MOVEMENT, "水鄉綠野")
        self.finish()
        self.assertEqual({file_id: self.google.drive.file(file_id).name for file_id in files}, files)
        self.assertEqual({self.google.drive.file(file_id).parents for file_id in files}, {(made,)})
        self.assertEqual(self.google.drive.file(made).name, "我的春天")

    def test_a_folder_of_the_same_name_with_other_things_in_it_is_not_used(self):
        folder = next(row["drive_folder_id"] for row in self.rows(SHEET_EDITIONS) if row["piece_id"] == self.piece)
        made = self.google.drive.add_folder("水鄉綠野", folder)
        self.google.drive.add_file("指法.pdf", made, b"%PDF-1.4 mine")
        movement = self.core.set_info(self.piece, "", self.edition, InfoField.MOVEMENT, "水鄉綠野")
        self.finish()
        self.assertEqual([file.name for file in self.google.drive.children(made)], ["指法.pdf"])
        self.assertEqual(self.names()[1], "樂譜/春天/水鄉綠野/01-水鄉綠野-梆笛.pdf")
        self.core.set_info(self.piece, movement, self.edition, InfoField.MOVEMENT, "")
        self.finish()
        self.assertFalse(self.google.drive.is_trashed(made))
        self.assertEqual(self.names()[1], "樂譜/春天/01-春天-梆笛.pdf")

    def test_an_empty_folder_of_the_same_name_is_not_used(self):
        """不改名也不丟：泠靈自己建的以記下的 ID 認，不看是不是空的"""
        home = next(row["drive_folder_id"] for row in self.rows(SHEET_EDITIONS) if row["piece_id"] == self.piece)
        made = self.google.drive.add_folder("水鄉綠野", home)
        movement = self.core.set_info(self.piece, "", self.edition, InfoField.MOVEMENT, "水鄉綠野")
        for name in ("水鄉綠野", "山歌", ""):
            self.core.set_info(self.piece, movement, self.edition, InfoField.MOVEMENT, name)
            self.finish()
            folder = self.google.drive.file(made)
            self.assertEqual((folder.name, folder.parents, folder.trashed), ("水鄉綠野", (home,), False))
            self.assertEqual(self.google.drive.children(made), [])
        self.assertEqual(self.names()[1], "樂譜/春天/01-春天-梆笛.pdf")

    def test_a_movement_folder_with_an_empty_folder_of_theirs_is_kept(self):
        movement = self.core.set_info(self.piece, "", self.edition, InfoField.MOVEMENT, "水鄉綠野")
        self.finish()
        folder = self.google.drive.file(next(iter(self.paths()))).parents[0]
        made = self.google.drive.add_folder("弓法", folder)
        self.core.set_info(self.piece, movement, self.edition, InfoField.MOVEMENT, "")
        self.finish()
        self.assertEqual([self.google.drive.is_trashed(each) for each in (folder, made)], [False, False])
        self.assertEqual(self.names()[1], "樂譜/春天/01-春天-梆笛.pdf")

    def paste_folder(self) -> str:
        """人在試算表上貼了自己資料夾的連結，名稱剛好跟泠靈取的一樣；回傳那個資料夾"""
        made = self.google.drive.add_folder("春天", self.google.drive.add_folder("我自己的"))
        self.google.drive.add_file("筆記.pdf", made, b"%PDF-1.4 mine")
        self.edit(self.core, SHEET_EDITIONS, self.edition, drive_folder_id=made)
        self.finish()
        return made

    def test_a_folder_of_theirs_keeps_its_name_when_the_title_changes_on_the_sheet(self):
        made = self.paste_folder()
        number = next(number for number, row in enumerate(self.sheets.rows(SHEET_OVERVIEW), start=1) if "春天" in row)
        self.sheets.set_cell(SHEET_OVERVIEW, self.sheets.cell_of(SHEET_OVERVIEW, "曲名", number), "四季")
        self.sheets.touch()
        self.core.look()
        self.finish()
        self.assertEqual(self.core.view.piece(self.piece).title, "四季")
        self.assertEqual(self.google.drive.file(made).name, "春天")

    def test_a_folder_of_theirs_stays_where_it_is_when_an_edition_is_added(self):
        """第二個版本有自己的曲目資料夾，不搬人的進來"""
        made = self.paste_folder()
        before = self.google.drive.file(made)
        self.with_places()
        after = self.google.drive.file(made)
        self.assertEqual((after.name, after.parents, after.trashed), (before.name, before.parents, False))
        added = next(row["drive_folder_id"] for row in self.rows(SHEET_EDITIONS) if row["piece_id"] == self.piece and row["id"] != self.edition)
        self.assertEqual(self.drive_path(added).split("/")[:2], ["樂譜", "春天"])

    def test_one_that_may_not_be_moved_does_not_hold_up_the_others(self):
        mine = next(file_id for file_id, path in self.paths().items() if "梆笛" in path)
        self.google.drive.locked.add(mine)
        self.core.set_info(self.piece, "", self.edition, InfoField.MOVEMENT, "水鄉綠野")
        for _time in range(3):
            self.jobs.advance(60)
        self.assertEqual(sum("/水鄉綠野/" in path for path in self.names()), 2)
        self.assertEqual({each.why for each in self.core.status.not_sent}, {Why.NOT_RENAMED})
        self.assertEqual(self.core.status.unsent, 0)
        self.google.drive.locked.clear()
        self.core.start()
        self.finish()
        self.assert_in_place()

    def test_a_movement_folder_somebody_put_a_file_in_is_kept(self):
        movement = self.core.set_info(self.piece, "", self.edition, InfoField.MOVEMENT, "水鄉綠野")
        self.finish()
        folder = self.google.drive.file(next(iter(self.paths()))).parents[0]
        put = self.google.drive.add_file("指法.pdf", folder, b"%PDF-1.4 mine")
        self.core.set_info(self.piece, movement, self.edition, InfoField.MOVEMENT, "")
        self.finish()
        self.assertFalse(self.google.drive.is_trashed(folder))
        self.assertEqual(self.names()[1], "樂譜/春天/01-春天-梆笛.pdf")
        self.google.drive.trash(put)
        self.core.start()
        self.finish()
        self.assertTrue(self.google.drive.is_trashed(folder), "人把自己的拿走了，空的就丟掉")


class TestWhatFollows(RenamesTestCase):
    """改什麼，哪裡跟著改"""

    def test_the_title_changes_the_folder_and_every_file(self):
        before = self.paths()
        self.edit(self.core, SHEET_PIECES, self.piece, title="四季")
        self.finish()
        after = self.paths()
        self.assertEqual(set(after), set(before))
        self.assertEqual(sorted(after.values()), ["樂譜/四季/00-四季-總譜.pdf", "樂譜/四季/01-四季-梆笛.pdf", "樂譜/四季/02-四季-二胡.pdf"])
        self.assertEqual({row["file_name"] for row in self.rows_of(SHEET_PARTS) if row["drive_file_id"] in after}, {
            "00-四季-總譜.pdf", "01-四季-梆笛.pdf", "02-四季-二胡.pdf",
        })

    def test_undoing_it_changes_them_back(self):
        before = self.paths()
        self.edit(self.core, SHEET_PIECES, self.piece, title="四季")
        self.finish()
        self.core.undo()
        self.finish()
        self.assertEqual(self.paths(), before)
        self.core.redo()
        self.finish()
        self.assertIn("樂譜/四季/01-四季-梆笛.pdf", self.names())

    def test_the_arranger_only_changes_the_folder(self):
        self.edit(self.core, SHEET_PIECES, self.piece, arranger="彭修文")
        self.finish()
        self.assertEqual(self.names()[1], "樂譜/春天（彭修文 編曲）/01-春天-梆笛.pdf")

    def test_the_order_of_the_voices_changes_the_numbers(self):
        flute, erhu = (voice.part_id for voice in self.core.view.piece(self.piece).voices)
        self.core.move_voice(flute, erhu, self.core.view.piece(self.piece).voices[1].section)
        self.finish()
        self.assertEqual(self.names()[1:], ["樂譜/春天/01-春天-二胡.pdf", "樂譜/春天/02-春天-梆笛.pdf"])

    def test_the_name_of_a_voice(self):
        self.core.rename_voice(self.core.view.piece(self.piece).voices[0].part_id, "曲笛")
        self.finish()
        self.assertEqual(self.names()[1], "樂譜/春天/01-春天-曲笛.pdf")

    def test_the_format_changes_every_file_in_the_library(self):
        released = [row["drive_file_id"] for row in self.rows(SHEET_PARTS) if row["drive_file_id"] not in self.paths() and row["drive_file_id"]]
        self.core.set_file_format("{聲部} {序號}")
        self.finish()
        self.assertEqual(self.names(), ["樂譜/春天/二胡 02.pdf", "樂譜/春天/梆笛 01.pdf", "樂譜/春天/總譜 00.pdf"])
        self.assertTrue(released)
        for file_id in released:
            self.assertRegex(self.google.drive.file(file_id).name, r"^\S+.* \d\d\.pdf$")
        self.core.undo()
        self.finish()
        self.assertEqual(self.names()[1], "樂譜/春天/01-春天-梆笛.pdf")

    def test_every_combined_score_has_a_name_of_its_own_in_any_format(self):
        def plan(edits):
            """兩份還沒切的合併譜"""
            for voices in ("梆笛 曲笛", "二胡 中胡"):
                edits.add(SHEET_PARTS, {"edition_id": self.edition, "is_combined": "TRUE", "notes": voices, "md5": md5})
        md5 = self.rows(SHEET_PARTS)[-1]["md5"]
        self.core._change(plan)
        self.finish()
        for template in ("{序號}", "{序號}-{曲名}", "{聲部}"):
            with self.subTest(template=template):
                self.core.set_file_format(template)
                self.finish()
                self.assert_in_place()
                self.assertEqual(len(set(self.names())), 5)
                self.assertTrue(all(name.rsplit("/", 1)[1] != ".pdf" for name in self.names()))

    def test_movements_and_editions_have_folders_of_their_own(self):
        movements = self.with_places()
        movement = next(iter(movements))
        self.edit(self.core, SHEET_MOVEMENTS, movement, movement_number="Ⅳ", name="水鄉綠野")
        for row in self.rows(SHEET_EDITIONS):
            if row["piece_id"] == self.piece:
                self.edit(self.core, SHEET_EDITIONS, row["id"], edition_label=f"新{row['edition_label'] or '版'}")
        before = self.paths()
        self.finish()
        self.assertEqual(set(self.paths()), set(before))
        labels = {row["id"]: row["edition_label"] for row in self.rows(SHEET_EDITIONS)}
        for row in self.rows(SHEET_PARTS):
            if row["drive_file_id"] in before:
                path = self.paths()[row["drive_file_id"]].split("/")
                self.assertEqual(path[1], "春天")
                self.assertEqual(path[2], labels[row["edition_id"]])
                if row["movement_id"] == movement:
                    self.assertEqual(path[3], "Ⅳ 水鄉綠野")
                    self.assertIn("-水鄉綠野-", path[4])

    def test_a_whole_piece_that_becomes_a_movement_moves_into_its_folder(self):
        before = self.paths()
        movement = self.core.set_info(self.piece, "", self.edition, InfoField.MOVEMENT, "水鄉綠野")
        self.core.set_info(self.piece, movement, self.edition, InfoField.NUMBER, "4")
        self.finish()
        self.assertEqual(set(self.paths()), set(before))
        self.assertEqual(self.names()[1], "樂譜/春天/Ⅳ 水鄉綠野/01-水鄉綠野-梆笛.pdf")
        self.core.undo()
        self.core.undo()
        self.finish()
        self.assertEqual(self.paths(), before)
        self.assertEqual([file.name for file in self.google.drive.everything() if "水鄉" in file.name and not self.google.drive.is_trashed(file.id)], [])

    def test_a_format_that_cannot_be_used_moves_nothing(self):
        before = self.paths()
        self.core._change(lambda edits: edits.add("社團設定", {"鍵": "檔名格式", "值": "{曲名}"}))
        self.finish()
        self.assertEqual(self.paths(), before)


class TestWhoseName(RenamesTestCase):
    """人取的名稱不動"""

    def test_a_name_given_on_drive_stays(self):
        mine, other = (next(file for file, path in self.paths().items() if voice in path) for voice in ("梆笛", "二胡"))
        self.google.drive.rename_or_move(mine, name="一號笛.pdf")
        self.edit(self.core, SHEET_PIECES, self.piece, title="四季")
        self.finish()
        self.assertEqual((self.paths()[mine], self.paths()[other]), ("樂譜/四季/一號笛.pdf", "樂譜/四季/02-四季-二胡.pdf"))

    def test_a_name_given_before_the_voice_was_deleted_is_still_known(self):
        """改好名稱、還沒寫進試算表就刪掉了那個聲部，又關掉再開：別台留著的那一列寫的是更早的名稱，一樣改得到"""
        part = self.core.view.piece(self.piece).voices[0].part_id
        mine = next(file_id for file_id, path in self.paths().items() if "梆笛" in path)
        row = next(line for line in self.sheets.rows(SHEET_PARTS) if line and line[0] == part)
        self.edit(self.core, SHEET_PIECES, self.piece, title="四季")
        while "四季" not in self.google.drive.file(mine).name or not self.kept(self.core).rows[SHEET_PARTS][part]["file_name"].startswith("01-四季"):
            self.assertTrue(self.jobs.one_more())
        self.core.remove_voice(part)
        self.core.stop()
        self.core = self.started()
        self.edit(self.core, SHEET_PIECES, self.piece, title="春光")
        self.finish()
        self.sheets.append_by_another_computer(SHEET_PARTS, row)
        self.sheets.touch()
        self.google.drive.take_out_of_trash(mine)
        self.core.look()
        self.finish()
        self.assertEqual(self.names()[1], "樂譜/春光/01-春光-梆笛.pdf")

    def test_a_name_given_on_drive_stays_after_the_score_is_replaced(self):
        mine = next(file_id for file_id, path in self.paths().items() if "梆笛" in path)
        self.google.drive.call(mine, "一號笛.pdf")
        self.put_score("", "梆笛")
        self.finish()
        self.edit(self.core, SHEET_PIECES, self.piece, title="四季")
        self.finish()
        self.assertEqual(self.paths()[mine], "樂譜/四季/一號笛.pdf")

    def test_what_was_done_on_drive_stays_when_a_score_is_dropped_and_taken_back(self):
        """譜拿掉、還沒收好的時候，人在 Drive 上取了名稱、搬進自己的資料夾：放回來之後照人的"""
        part = self.core.view.piece(self.piece).voices[0].part_id
        mine = next(file_id for file_id, path in self.paths().items() if "梆笛" in path)
        self.core.drop_score(part)
        folder = self.google.drive.file(mine).parents[0]
        self.google.drive.call(mine, "一號笛.pdf")
        for made in ("", self.google.drive.add_folder("我放的", folder)):
            if made:
                self.google.drive.move(mine, made)
            self.core.undo()
            self.finish()
            self.assertEqual((self.google.drive.file(mine).name, self.google.drive.file(mine).parents), ("一號笛.pdf", (made or folder,)))
            self.core.redo()
            self.finish()

    def test_a_file_pasted_on_the_sheet_keeps_its_name(self):
        other = self.started("另一台")
        part = self.core.view.piece(self.piece).voices[0].part_id
        mine = self.google.drive.add_file("一號笛.pdf", self.released.root, b"%PDF-1.4 pasted")
        row = next(number for number, line in enumerate(self.sheets.rows(SHEET_PARTS), start=1) if line and line[0] == part)
        for column, value in (("Drive 檔案 ID", mine), ("檔名", "一號笛.pdf"), ("在哪裡改的", CHANGED_ON_SHEET)):
            self.sheets.set_cell(SHEET_PARTS, self.sheets.cell_of(SHEET_PARTS, column, row), value)
        self.sheets.touch()
        for core in (self.core, other):
            core.look()
            self.jobs.advance(60)
        self.assertEqual(self.google.drive.file(mine).name, "一號笛.pdf")

    def test_two_computers_that_renamed_it_differently_agree_in_the_end(self):
        """兩台先後照不同的先後改了同一份，後寫的那一台又不是最後改 Drive 的那一台"""
        other = self.started("另一台")
        file_id = next(file for file, path in self.paths().items() if "二胡" in path)
        self.core.add_voice(self.piece, "", "曲笛", self.core.view.piece(self.piece).voices[0].part_id)
        self.jobs.advance(4)
        added = next(voice.part_id for voice in other.view.piece(self.piece).voices if voice.name == "二胡")
        other.rename_voice(added, "中胡")
        for _time in range(3):
            for core in (self.core, other):
                core.look()
            self.jobs.advance(60)
        self.assertEqual(self.drive_path(file_id), "樂譜/春天/03-春天-中胡.pdf")

    def agree_with(self, other: CatalogCore) -> None:
        """兩台都收進別台的、做完，每一份都叫現在該叫的"""
        for _time in range(2):
            for core in (self.core, other):
                core.look()
                self.jobs.advance(60)
        for core in (self.core, other):
            self.finish(core)
        self.assert_in_place()

    def test_the_last_to_rename_it_on_drive_did_not_know_it_was_changed_back(self):
        """這台剛收進別台改的名稱，正要去看 Drive 上叫什麼，那台又改了回去：這台把 Drive 上的改成了那台不要的"""
        other = self.started("另一台")
        self.edit(self.core, SHEET_PIECES, self.piece, title="四季")
        self.finish()
        other.look()
        self.finish(other)
        self.edit(other, SHEET_PIECES, self.piece, title="春光")
        self.finish(other)
        self.core.look()
        while self.core.view.piece(self.piece).title != "春光":
            self.assertTrue(self.jobs.one_more())
        self.edit(other, SHEET_PIECES, self.piece, title="四季")
        other.send_now()
        files = list(self.paths())
        while not all("四季" in self.google.drive.file(file_id).name for file_id in files):
            self.jobs.step_newest()  # 這台排著的那一件還沒輪到
        self.finish(other)  # 接著輪到這台的，與那台把檔名寫進試算表
        self.agree_with(other)
        self.assertEqual(self.names()[1], "樂譜/四季/01-四季-梆笛.pdf")

    def test_an_older_row_put_back_after_the_whole_sheet_was_gone(self):
        """這台改了聲部、Drive 上也改好名稱，那台還沒看到，分譜就整張不見；那台放回去的是更早的那一列，這台也說用它"""
        other = self.started("另一台")
        other.stop()
        voice = next(each.part_id for each in self.core.view.piece(self.piece).voices if each.name == "二胡")
        self.core.rename_voice(voice, "中胡")
        self.finish()
        self.core.stop()
        header = self.sheets.rows(SHEET_PARTS)[0]
        self.sheets.delete_tab(SHEET_PARTS)
        self.sheets.create_tab(SHEET_PARTS, [header])
        self.sheets.touch()
        self.core = self.started()
        other.start()
        self.jobs.advance(60)
        other.choose(other.elsewhere.to_choose[0], 0)
        self.jobs.advance(60)
        self.core.look()
        self.jobs.advance(60)
        while self.core.elsewhere.to_choose:
            self.core.choose(self.core.elsewhere.to_choose[0], 1)
            self.jobs.advance(60)
        self.agree_with(other)
        self.assertEqual(self.names()[2], "樂譜/春天/02-春天-二胡.pdf")

    def test_a_voice_taken_back_after_the_other_computer_renamed_it(self):
        """那台改了名稱（之後關掉再開）、這台還沒看到就刪掉了那個聲部；看到之後才拿回來的還是更早的那一列，Drive 上那個名稱也認得是泠靈取的"""
        other = self.started("另一台")
        voices = self.core.view.piece(self.piece).voices
        for name in ("新笛", "曲笛"):
            other.add_voice(self.piece, "", name, voices[0].part_id)
        self.finish(other)
        self.assertIn("樂譜/春天/04-春天-二胡.pdf", self.names())
        other.stop()
        other = self.started("另一台")
        self.core.remove_voice(voices[1].part_id)
        self.core.look()
        self.finish()
        self.core.take_back(self.core.thrown[0].mark)
        self.agree_with(other)

    def test_a_voice_taken_back_after_the_name_was_only_seen_while_sending(self):
        """那台改了名稱就關掉，這台沒有另外看過，送出刪掉的那一次才讀到，接著就拿回來：一樣認得；寫進去了、沒有收到回應的也是"""
        for name, is_lost in (("新笛", False), ("曲笛", True)):
            with self.subTest(is_lost=is_lost):
                other = self.started("另一台")
                first = self.core.view.piece(self.piece).voices[0]
                other.add_voice(self.piece, "", name, first.part_id)
                self.finish(other)
                other.stop()
                erhu = next(voice for voice in self.core.view.piece(self.piece).voices if voice.name == "二胡")
                self.core.remove_voice(erhu.part_id)
                if is_lost:
                    self.sheets.fail_write(1, CatalogErrorKind.OFFLINE, applied=True)
                self.core.send_now()
                self.jobs.advance(1)
                self.assertNotIn(erhu.part_id, self.kept_on_google(SHEET_PARTS))
                self.core.undo()
                self.finish()
                self.core.look()
                self.finish()
                self.assert_in_place()

    def test_a_folder_named_on_drive_stays(self):
        folder = next(row["drive_folder_id"] for row in self.rows(SHEET_EDITIONS) if row["piece_id"] == self.piece)
        self.google.drive.rename_or_move(folder, name="我的春天")
        self.edit(self.core, SHEET_PIECES, self.piece, title="四季")
        self.finish()
        self.assertEqual(self.names()[1], "樂譜/我的春天/01-四季-梆笛.pdf")

    def test_opening_an_older_library_renames_nothing(self):
        files = {file.id: file.name for file in self.google.drive.everything()}
        other = self.started("另一台")
        self.finish(other)
        self.assertEqual({file.id: file.name for file in self.google.drive.everything()}, files)

    def test_the_first_time_this_version_opens_it_renames_nothing(self):
        """以前的版本存的 catalog.json 沒有記過名稱：當成第一次看到"""
        self.google.drive.rename_or_move(next(iter(self.paths())), name="00-春天-總譜（社團）.pdf")
        lines = self.sheets.rows(SHEET_PARTS)
        row = next(number for number, line in enumerate(lines, start=1) if "00-春天-總譜.pdf" in line)
        self.sheets.set_cell(SHEET_PARTS, self.sheets.cell_of(SHEET_PARTS, "檔名", row), "00-春天-總譜（社團）.pdf")
        self.sheets.touch()
        self.core.look()
        self.jobs.advance(60)
        self.core.stop()
        path = os.path.join(self._folders[self.core], "catalog.json")
        with open(path, encoding="utf-8") as file:
            stored = json.load(file)
        del stored["named"], stored["renaming"]
        with open(path, "w", encoding="utf-8") as file:
            json.dump(stored, file, ensure_ascii=False)
        files = {file.id: file.name for file in self.google.drive.everything()}
        self.core = self.started()
        self.finish()
        self.assertEqual({file.id: file.name for file in self.google.drive.everything()}, files)
        self.edit(self.core, SHEET_PIECES, self.piece, title="四季")
        self.finish()
        self.assertIn("樂譜/四季/00-四季-總譜.pdf", self.names())

    def test_an_older_name_follows_once_the_piece_changes(self):
        part = next(row for row in self.rows(SHEET_PARTS) if row["drive_file_id"].startswith("released-") and row["instrument_name"])
        edition = self.kept(self.core).rows[SHEET_EDITIONS][part["edition_id"]]
        self.edit(self.core, SHEET_PIECES, edition["piece_id"], title="新的曲名")
        self.finish()
        self.assertIn("新的曲名", self.drive_path(part["drive_file_id"]))


class TestElsewhere(RenamesTestCase):
    """別台、試算表上改的"""

    def test_changed_on_the_sheet_and_put_back(self):
        before = self.paths()
        rows = self.sheets.rows(SHEET_OVERVIEW)
        number = next(number for number, row in enumerate(rows, start=1) if "春天" in row)
        self.sheets.set_cell(SHEET_OVERVIEW, self.sheets.cell_of(SHEET_OVERVIEW, "曲名", number), "四季")
        self.sheets.touch()
        self.core.look()
        self.finish()
        self.assertIn("樂譜/四季/01-四季-梆笛.pdf", self.names())
        self.core.put_back(self.core.elsewhere.on_sheet[0])
        self.finish()
        self.assertEqual(self.paths(), before)

    def test_the_other_computer_finds_nothing_left_to_do(self):
        other = self.started("另一台")
        self.edit(self.core, SHEET_PIECES, self.piece, title="四季")
        self.finish()
        names = self.names()
        other.look()
        self.finish(other)
        self.assertEqual(self.names(), names)
        self.assert_same_as_google(other)

    def test_both_change_the_title_and_the_names_follow_the_one_chosen(self):
        other = self.started("另一台")
        self.edit(self.core, SHEET_PIECES, self.piece, title="四季")
        self.edit(other, SHEET_PIECES, self.piece, title="春光")
        self.jobs.advance(60)
        waiting = next(core for core in (self.core, other) if core.elsewhere.to_choose)
        waiting.choose(waiting.elsewhere.to_choose[0], 0)
        for _time in range(2):
            for core in (self.core, other):
                core.look()
            self.jobs.advance(60)
        title = self.core.view.piece(self.piece).title
        self.assertEqual(title, other.view.piece(self.piece).title)
        self.assertEqual(self.names()[1], f"樂譜/{title}/01-{title}-梆笛.pdf")


class TestInterrupted(RenamesTestCase):
    """中斷"""

    def test_every_request_fails_once(self):
        """改曲名又接著改回去之前、之後，每一個請求各失敗一次：沒生效與回應沒收到，做到一半關掉再開"""
        self.edit(self.core, SHEET_PIECES, self.piece, title="四季")
        start = self.google.requests
        self.finish()
        count = self.google.requests - start
        self.assertLess(count, 25)
        titles = itertools.cycle(("春天", "四季"))
        for number, applied, reopen in itertools.product(range(1, count + 1), (False, True), (False, True)):
            title = next(titles)
            with self.subTest(number=number, applied=applied, reopen=reopen):
                self.edit(self.core, SHEET_PIECES, self.piece, title=title)
                self.google.fail_at(self.google.requests + number, CatalogErrorKind.OFFLINE, applied=applied)
                self.jobs.advance(4)
                if reopen:
                    self.core.stop()
                    self.core = self.started()
                self.jobs.advance(120)
                self.finish()
                self.google.stop_failing()
                self.assertEqual(self.names()[1], f"樂譜/{title}/01-{title}-梆笛.pdf")

    def test_changed_again_when_the_answer_never_came(self):
        """改好了一份、沒收到回應就關掉，再開又改成別的：認得出那個名稱是自己取的"""
        self.edit(self.core, SHEET_PIECES, self.piece, title="四季")
        names = self.power_off_after(next(file_id for file_id, path in self.paths().items() if "梆笛" in path), opens=False)
        self.assertIn("樂譜/春天/01-四季-梆笛.pdf", names)  # 資料夾還沒改
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=1000)
        self.core = self.started()
        self.edit(self.core, SHEET_PIECES, self.piece, title="春光")
        self.google.stop_failing()
        self.jobs.advance(600)
        self.finish()
        self.assert_in_place()
        self.assertEqual(self.names()[1], "樂譜/春光/01-春光-梆笛.pdf")

    def test_a_folder_made_without_an_answer_before_the_title_changed(self):
        """建好了資料夾、沒收到回應，接著改了曲名、刪掉又復原：登記好之後跟著現在的曲名"""
        self.piece = self.import_into(self.core, self.folder("山歌", "01-山歌-梆笛.pdf"))
        made = self.google.drive.create_folder

        def lost(*args, **kwargs):
            """建好了，回應沒收到"""
            made(*args, **kwargs)
            self.google.drive.create_folder = made
            raise CatalogError(CatalogErrorKind.OFFLINE, "lost")
        self.google.drive.create_folder = lost
        while self.google.drive.create_folder is lost:
            self.assertTrue(self.jobs.one_more())
        self.core.set_info(self.piece, "", "", InfoField.TITLE, "水鄉")
        self.core.remove_piece(self.piece)
        self.core.undo()
        self.jobs.advance(120)
        self.finish()
        self.assertEqual(self.names(), ["樂譜/水鄉/01-水鄉-梆笛.pdf"])

    def test_what_cannot_be_renamed_is_told_and_does_not_keep_the_window_open(self):
        self.google.drive.fail_renames = CatalogErrorKind.NO_PERMISSION
        self.edit(self.core, SHEET_PIECES, self.piece, title="四季")
        self.jobs.advance(60)
        status = self.core.status
        self.assertEqual((status.unsent, {each.why for each in status.not_sent}), (0, {Why.NOT_RENAMED}))
        self.assertEqual({(each.place.title, each.place.voice) for each in status.not_sent}, {("四季", ""), ("四季", "梆笛"), ("四季", "二胡")})
        self.google.drive.fail_renames = None
        self.core.start()
        self.finish()
        self.assertEqual(self.names()[1], "樂譜/四季/01-四季-梆笛.pdf")

    def test_one_that_may_not_be_renamed_does_not_hold_up_the_others(self):
        mine = next(file_id for file_id, path in self.paths().items() if "梆笛" in path)
        self.google.drive.locked.add(mine)
        self.edit(self.core, SHEET_PIECES, self.piece, title="四季")
        for _time in range(3):
            self.jobs.advance(60)
        self.assertEqual(self.names(), ["樂譜/四季/00-四季-總譜.pdf", "樂譜/四季/01-春天-梆笛.pdf", "樂譜/四季/02-四季-二胡.pdf"])
        status = self.core.status
        self.assertEqual([(each.why, each.place.voice) for each in status.not_sent], [(Why.NOT_RENAMED, "梆笛")])
        self.assertEqual(status.unsent, 0)
        requests = self.google.requests
        self.jobs.advance(60)
        self.assertEqual(self.google.requests, requests)
        self.google.drive.locked.clear()
        self.core.start()
        self.finish()
        self.assertEqual(self.names()[1], "樂譜/四季/01-四季-梆笛.pdf")

    def test_a_score_going_up_is_renamed_afterwards(self):
        part = self.core.view.piece(self.piece).voices[0].part_id
        self.replace_score(self.core, part, os.path.join(self.folder("新的", "a.pdf"), "a.pdf"))
        self.edit(self.core, SHEET_PIECES, self.piece, title="四季")
        self.finish()
        self.assertEqual(self.names()[1], "樂譜/四季/01-四季-梆笛.pdf")


class TestMovedHalfWay(RenamesTestCase):
    """整首改成一個樂章、改回來，做到一半停住：不管是哪一台接著，最後都放對，樂章不在了的資料夾也丟掉"""

    def become(self, name: str, core: CatalogCore = None) -> str:
        """整首成為一個樂章，或唯一的樂章改名；空字串是改回整首。回傳樂章"""
        core = core or self.core
        places = core.view.piece(self.piece).places
        return core.set_info(self.piece, places[0].id if places else "", self.edition, InfoField.MOVEMENT, name)

    def test_a_voice_taken_back_after_the_piece_became_a_movement(self):
        """刪掉的那段時間整首改成了一個樂章：別台放回來的那一份也要搬過去"""
        other = self.started("另一台")
        part = self.core.view.piece(self.piece).voices[0].part_id
        row = next(line for line in self.sheets.rows(SHEET_PARTS) if line and line[0] == part)
        self.core.remove_voice(part)
        self.jobs.advance(60)
        movement = self.become("水鄉綠野")
        self.jobs.advance(60)
        row[self.sheets.rows(SHEET_PARTS)[0].index("樂章編號")] = movement
        self.sheets.append_by_another_computer(SHEET_PARTS, row)
        self.sheets.touch()
        for core in (self.core, other, self.core):
            core.look()
            self.jobs.advance(60)
        self.google.drive.take_out_of_trash(row[self.sheets.rows(SHEET_PARTS)[0].index("Drive 檔案 ID")])
        self.core.start()
        self.jobs.advance(60)
        self.finish()
        self.assert_in_place()

    def test_every_request_fails_once(self):
        """每一個請求各失敗一次：沒生效與回應沒收到，做到一半關掉再開"""
        self.become("水鄉綠野")
        start = self.google.requests
        self.finish()
        count = self.google.requests - start + 3
        names = itertools.cycle(("", "水鄉綠野"))
        for number, applied, reopen, _way in itertools.product(range(1, count + 1), (False, True), (False, True), range(2)):
            name = next(names)
            with self.subTest(number=number, applied=applied, reopen=reopen, name=name):
                self.become(name)
                self.google.fail_at(self.google.requests + number, CatalogErrorKind.OFFLINE, applied=applied)
                self.jobs.advance(4)
                if reopen:
                    self.core.stop()
                    self.core = self.started()
                self.jobs.advance(120)
                self.finish()
                self.google.stop_failing()
                self.assert_in_place()

    def test_the_other_computer_goes_on_when_this_one_never_comes_back(self):
        """這台寫進試算表之後就沒有再開：早就開著的、之後才第一次打開的都看得出來，接著搬"""
        for name, after, is_new in itertools.product(("水鄉綠野", ""), ("寫好", "搬了一份", "搬了其中一份"), (False, True)):
            with self.subTest(name=name, after=after, is_new=is_new):
                self.become("" if name else "水鄉綠野")
                self.finish()
                other = None if is_new else self.started(f"另一台{name}{after}")
                self.become(name)
                if other is not None:
                    other.stop()  # 看過之前的，這台搬的時候沒有開著
                files = list(self.paths())
                if after == "寫好":
                    self.stop_before_moving(name)
                else:
                    self.power_off_after(*(files if after == "搬了一份" else files[1:2]), opens=False)
                if other is None:
                    other = self.started(f"另一台{name}{after}新的")
                other.start()
                self.jobs.advance(120)
                self.finish(other)
                self.core = other
                self.assert_in_place()

    def stop_before_moving(self, name: str) -> None:
        """一寫進試算表就關掉，還沒動到 Drive"""
        while [row["name"] for row in self.rows_of(SHEET_MOVEMENTS) if row["piece_id"] == self.piece] != ([name] if name else []):
            self.assertTrue(self.jobs.one_more())
        self.core.stop()

    def test_both_at_once(self):
        """兩台都看到要搬，同時搬：只有一個資料夾"""
        other = self.started("另一台")
        for name in ("水鄉綠野", "", "山歌"):
            self.become(name)
            for _time in range(200):
                other.look()
                if not self.jobs.one_more():
                    break
                if self.jobs.busy:
                    self.jobs.step_newest()
            for core in (self.core, other, self.core):
                core.look()
                self.jobs.advance(60)
            self.finish()
            self.finish(other)
            self.assert_in_place()
            self.assert_same_as_google(self.core)
            self.assert_same_as_google(other)

    def test_put_in_the_folder_just_after_the_other_computer_gave_it_up(self):
        """這台把樂章改回整首、子資料夾收掉了，那台還沒看到、又放了一份進去：那一份由那台搬回版本的資料夾，子資料夾再丟一次"""
        movement = self.become("春雨")
        self.finish()
        other = self.started("另一台")
        voice = self.core.add_voice(self.piece, movement, "笙")
        self.finish()
        other.look()
        self.finish(other)
        self.core.set_info(self.piece, movement, self.edition, InfoField.MOVEMENT, "")
        self.finish()
        self.assertEqual({os.path.dirname(path) for path in self.names()}, {"樂譜/春天"})
        other.put_score(self.piece, movement, voice, os.path.join(self.folder("笙的", "笙.pdf"), "笙.pdf"))
        self.jobs.advance(60)
        for core in (self.core, other):
            core.look()
            self.finish(core)
        self.assertEqual(len(self.names()), 4)
        self.assert_in_place()

    def test_moved_into_the_folder_the_other_computer_just_gave_up(self):
        """同上，那台放進去的不是新的譜：拿掉一份又復原，照它知道的把那一份搬回子資料夾。看到之後一樣搬出來，空的再丟"""
        for steps in range(16):
            with self.subTest(steps=steps):
                self.doCleanups()
                self.setUp()
                movement = self.become("春雨")
                self.finish()
                other = self.started("另一台")
                part = next(row["id"] for row in self.rows(SHEET_PARTS) if row["movement_id"] == movement and row["md5"])
                self.core.set_info(self.piece, movement, self.edition, InfoField.MOVEMENT, "")
                self.jobs.advance(QUIET_SECONDS)
                for _step in range(steps):
                    self.jobs.one_more()
                other.drop_score(part)
                other.undo()
                self.jobs.advance(60)
                for core in (self.core, other) * 2:
                    core.look()
                    self.finish(core)
                self.assertEqual({os.path.dirname(path) for path in self.names()}, {"樂譜/春天"})
                self.assert_in_place()

    def test_changed_back_while_the_folder_was_being_made(self):
        """建好了資料夾、沒收到回應就改回整首：空的資料夾不留著"""
        self.become("水鄉綠野")
        made = self.google.drive.create_folder

        def lost(*args, **kwargs):
            """建好了，回應沒收到"""
            made(*args, **kwargs)
            self.google.drive.create_folder = made
            raise CatalogError(CatalogErrorKind.OFFLINE, "lost")
        self.google.drive.create_folder = lost
        while self.google.drive.create_folder is lost:
            self.assertTrue(self.jobs.one_more())
        self.become("")
        self.jobs.advance(120)
        self.finish()
        self.assert_in_place()

    def test_made_without_an_answer_while_the_other_computer_made_one_too(self):
        """建好了資料夾、沒收到回應，別台也建了一個：照別台的，這台那一個丟掉"""
        other = self.started("另一台")
        movement = self.become("水鄉綠野")
        made = self.google.drive.create_folder

        def lost(*args, **kwargs):
            """建好了，回應沒收到"""
            made(*args, **kwargs)
            self.google.drive.create_folder = made
            raise CatalogError(CatalogErrorKind.OFFLINE, "lost")
        self.google.drive.create_folder = lost
        while self.google.drive.create_folder is lost:
            self.assertTrue(self.jobs.one_more())
        self.core.stop()
        other.look()
        self.jobs.advance(60)
        self.assertTrue(movement_folders(self.rows_of(SHEET_EDITIONS)[-1])[movement].folder_id, "另一台建好了")
        self.core = self.started()
        self.finish()
        self.assertNotIn(movement_key(self.edition, movement), self.kept(self.core).folders)
        self.assert_in_place()

    def test_two_folders_made_at_the_same_time_become_one(self):
        """兩台各替同一個樂章建了一個：照先寫進試算表的，另一個裡面的搬過來"""
        first, second = self.with_movements("1", "2")
        other = self.started("另一台")
        self.core.stop()
        self.core = self.started()
        for core, voice in ((self.core, "二胡"), (other, "二胡")):
            movement = first if core is self.core else second
            part = next(voice_.part_id for voice_ in core.view.piece(self.piece, movement).voices if voice_.name == voice)
            self.replace_score(core, part, os.path.join(self.folder(f"{movement}{part}", "a.pdf"), "a.pdf"))
        self.jobs.advance(120)
        for core in (self.core, other, self.core):
            core.look()
            self.jobs.advance(60)
        self.assert_in_place()


class TestTwoHomes(RenamesTestCase):
    """新的一首剛寫進試算表、還沒有登記資料夾，兩台同時放譜：各建了一個，最後只剩一個，譜都在裡面"""

    def step_until(self, is_done) -> None:
        """一件一件做，不等時間；做到那樣為止"""
        for _number in range(500):
            if is_done():
                return
            self.assertTrue(self.jobs.one_more())
        self.fail("一直做不到")

    def both_make_one(self, has_movement: bool) -> tuple:
        """甲匯入一首、傳好了還沒登記；乙看到那一首，也放一份：回傳兩個資料夾"""
        other = self.other = self.started("乙")
        self.piece = self.import_into(self.core, self.folder("將進酒", "01-將進酒-梆笛.pdf", "02-將進酒-二胡.pdf"))
        if has_movement:
            self.core.set_info(self.piece, "", "", InfoField.NUMBER, "1")
        home = lambda core: next(
            (row["drive_folder_id"] for row in self.kept(core).rows[SHEET_EDITIONS].values() if row["piece_id"] == self.piece), None,
        )
        self.core.send_now()
        while not any(row["piece_id"] == self.piece for row in self.rows_of(SHEET_EDITIONS)):
            self.jobs.step_newest()
        self.assertEqual(self.row_of(SHEET_EDITIONS, piece_id=self.piece)["drive_folder_id"], "")
        other.look()
        self.step_until(lambda: home(other) is not None)
        movement = next((row["id"] for row in self.rows(SHEET_MOVEMENTS) if row["piece_id"] == self.piece), "")
        part = other.add_voice(self.piece, movement, "笙")
        other.put_score(self.piece, movement, part, os.path.join(self.folder("笙的", "笙.pdf"), "笙.pdf"))
        self.step_until(lambda: home(self.core) and home(other))
        return home(self.core), home(other)

    def test_the_other_one_is_emptied_and_thrown_away(self):
        for has_movement in (False, True):
            for other_first in (False, True):
                with self.subTest(has_movement=has_movement, other_first=other_first):
                    self.doCleanups()
                    self.setUp()
                    made = self.both_make_one(has_movement)
                    self.assertNotEqual(*made)
                    if other_first:  # 乙先登記，沒有算數的是甲建的
                        self.other.send_now()
                        while not self.row_of(SHEET_EDITIONS, piece_id=self.piece)["drive_folder_id"]:
                            self.jobs.step_newest()
                    for _time in range(2):
                        self.finish()
                        self.core.look()
                        self.other.look()
                    self.finish()
                    self.assertEqual([self.google.drive.is_trashed(each) for each in made], [other_first, not other_first])
                    place = "樂譜/將進酒/Ⅰ" if has_movement else "樂譜/將進酒"
                    self.assertEqual({os.path.dirname(path) for path in self.names()}, {place})
                    self.assertEqual(len(self.names()), 3)
                    home = self.row_of(SHEET_EDITIONS, piece_id=self.piece)["drive_folder_id"]
                    self.assertEqual({self.is_under_home(file_id, home) for file_id in self.paths()}, {True})
                    self.assert_trash_is_right()

    def is_under_home(self, file_id: str, home: str) -> bool:
        """在登記的那個資料夾底下"""
        above = self.google.drive.file(file_id).parents[0]
        return home in (above, *self.google.drive.file(above).parents)


class TestAnOlderRowOfTheEdition(RenamesTestCase):
    """別台刪掉整首又放回來的，是還沒有登記資料夾時的那一列"""

    def test_the_folder_is_still_the_same_one(self):
        """這台改過、記著資料夾是哪一個：留著、寫回試算表，之後放的譜進同一個資料夾，不會另外建一個"""
        other = self.started("乙")
        piece = self.piece = self.import_into(self.core, self.folder("將進酒", "01-將進酒-梆笛.pdf", "02-將進酒-二胡.pdf"))
        self.core.send_now()
        while not any(row["piece_id"] == piece for row in self.rows_of(SHEET_EDITIONS)):
            self.jobs.step_newest()
        other.start()
        while not any(entry.id == piece for entry in other.view.pieces):
            self.jobs.step_newest()
        edition = self.edition = self.row_of(SHEET_EDITIONS, piece_id=piece)["id"]
        self.finish()
        home = self.home
        self.assertEqual(self.row_of(SHEET_EDITIONS, id=edition)["drive_folder_id"], home)
        self.assertEqual(self.kept(other).rows[SHEET_EDITIONS][edition]["drive_folder_id"], "", "那台還沒看到資料夾是哪一個")
        other.remove_piece(piece)
        self.core.set_info(piece, "", edition, InfoField.PUBLISHER, "樂韻")  # 還沒看到那台刪掉了
        self.jobs.advance(60)
        self.assertFalse(any(row["id"] == edition for row in self.rows_of(SHEET_EDITIONS)))
        self.assertEqual(len(self.core.elsewhere.to_choose), 1, "留不留由人選")
        other.undo()
        self.agree(other, self.core)
        self.assertEqual(self.core.elsewhere.to_choose, ())
        self.assertEqual(self.row_of(SHEET_EDITIONS, id=edition)["drive_folder_id"], home)
        other.look()
        self.finish(other)
        part = other.add_voice(piece, "", "笙")
        other.put_score(piece, "", part, os.path.join(self.folder("笙的", "笙.pdf"), "笙.pdf"))
        self.agree(other, self.core)
        self.assertEqual(self.home, home)
        self.assert_in_place()

    @property
    def home(self) -> str:
        """這個版本登記的資料夾"""
        return next(row["drive_folder_id"] for row in self.rows(SHEET_EDITIONS) if row["id"] == self.edition)

    def agree(self, *cores: CatalogCore) -> None:
        """每一台都收進別台的、做完"""
        for core in (*cores, *cores):
            core.look()
            self.jobs.advance(60)


class TestEnglishCatalog(GoogleCoreTestCase):
    """譜庫目錄的欄位是英文、沒有選過聲部名稱的語言：聲部寫英文，Drive 上的檔名維持原本的，那一首有改、或自己選了語言才跟著改"""

    catalog_locale = LOCALE_EN

    def setUp(self):
        super().setUp()
        self.files = self.on_drive()
        self.core = self.started()

    def on_drive(self) -> dict:
        """Drive 上原本就在的每一個檔與資料夾 → 現在叫什麼"""
        return {file.id: file.name for file in self.google.drive.everything() if file.id.startswith("released-")}

    def renamed(self) -> list:
        """等到全部做好；這段時間改了名的：（以前，現在），依以前的名稱"""
        self.jobs.advance(120)
        before, self.files = self.files, self.on_drive()
        return sorted((before[file_id], name) for file_id, name in self.files.items() if before[file_id] != name)

    def voices(self, core: CatalogCore) -> list:
        """每一首樂器表上寫的聲部"""
        return sorted({voice.name for entry in core.view.pieces for voice in core.view.piece(entry.id).voices})

    def test_opening_it_writes_english_names_and_renames_nothing(self):
        """第一次打開、重開、另一台打開都一樣；給人看的頁也寫英文"""
        english = ["Bangdi", "Erhu I", "Gaohu", "Pipa", "Qudi", "Zhongruan"]
        for core in (self.core, self.started("另一台")):
            self.assertEqual(self.voices(core), english)
            core.stop()
        self.assertEqual(self.voices(self.started()), english)
        self.assertEqual(self.renamed(), [])
        header, *lines = self.sheets.rows(SHEET_PARTS_PAGE)
        self.assertEqual(sorted({line[header.index("Voice")] for line in lines} - {"Score"}), english)

    def test_a_piece_that_changes_follows_and_the_others_stay(self):
        piece = next(entry.id for entry in self.core.view.pieces if entry.title == "望春風")
        self.edit(self.core, SHEET_PIECES, piece, title="河邊春夢")
        self.assertEqual(self.renamed(), [
            ("00-望春風-總譜.pdf", "00-河邊春夢-Score.pdf"), ("01-望春風-梆笛.pdf", "01-河邊春夢-Bangdi.pdf"),
            ("02-望春風-高胡.pdf", "02-河邊春夢-Gaohu.pdf"),
        ])

    def test_choosing_a_language_renames_every_score(self):
        """選中文：本來就是中文的不必改；再選英文，每一份都換。旁邊說的份數就是真的改了的"""
        other = self.started("另一台")
        count = self.core.view.files_in_another_language
        self.core.set_voice_language(LOCALE_ZH_TW)
        self.assertEqual(self.renamed(), [("01-花好月圓-曲笛（社團）.pdf", "01-花好月圓-曲笛.pdf")])  # 總譜本來就寫「總譜」
        self.assertEqual(count, 1)
        other.look()
        self.assertEqual(self.renamed(), [])
        for core in (other, self.core):
            count = core.view.files_in_another_language
            core.set_voice_language(LOCALE_EN if core is other else LOCALE_ZH_TW)
            self.assertEqual(len(self.renamed()), count)
            self.core.look()
            self.assertEqual(self.renamed(), [])
        self.assertEqual(count, 10)

    def test_undoing_the_first_choice_leaves_the_names(self):
        """第一次選中文，本來就是中文的不必改；復原之後又是沒有選過，不會變成整批換成英文。別台也一樣"""
        other = self.started("另一台")
        self.core.set_voice_language(LOCALE_ZH_TW)
        self.renamed()
        other.look()
        self.renamed()
        self.core.undo()
        self.assertEqual(self.renamed(), [("01-花好月圓-曲笛.pdf", "01-花好月圓-Qudi.pdf")])  # 剛才真的改過的那一份
        other.look()
        self.assertEqual(self.renamed(), [])

    def test_the_other_computer_goes_on_after_this_one_is_closed(self):
        """選好就關掉：試算表上看得出選了，另一台接著改完"""
        other = self.started("另一台")
        self.core.set_voice_language(LOCALE_ZH_TW)
        self.core.set_voice_language(LOCALE_EN)
        self.core.send_now()
        for _number in range(200):
            if any(row["鍵"] == CLUB_SETTING_VOICE_LANGUAGE for row in self.rows_of(SHEET_CLUB_SETTINGS)):
                break
            self.assertTrue(self.jobs.one_more())
        self.assertEqual(self.on_drive(), self.files, "寫進試算表之後才改")
        self.core.stop()
        other.look()
        self.assertEqual(len(self.renamed()), 10)

    def test_what_was_not_sent_yet_goes_on_the_next_time(self):
        """選好、還沒送出去就關掉：下次打開送出去之後改完"""
        self.core.set_voice_language(LOCALE_ZH_TW)
        self.core.set_voice_language(LOCALE_EN)
        self.core.stop()
        self.assertEqual(self.on_drive(), self.files)
        self.core = self.started()
        self.assertEqual(len(self.renamed()), 10)

    def test_choosing_again_right_away_renames_what_it_says(self):
        """選中文，還沒送出去就選回英文：旁邊說幾份會改名，就真的改幾份；沒有選過的那一台也不會改回去"""
        other = self.started("另一台")
        self.core.set_voice_language(LOCALE_ZH_TW)
        count = self.core.view.files_in_another_language
        self.core.set_voice_language(LOCALE_EN)
        renamed = self.renamed()
        self.assertEqual((len(renamed), count), (10, 10))
        self.assertIn(("00-望春風-總譜.pdf", "00-望春風-Score.pdf"), renamed)
        other.look()
        self.assertEqual(self.renamed(), [])
        self.core.stop()
        self.core = self.started()
        self.assertEqual(self.renamed(), [])


class TestUndecided(RenamesTestCase):
    """還沒選好、還在垃圾桶裡的先等"""

    def test_while_the_order_is_undecided_nobody_renames_back_and_forth(self):
        other = self.started("另一台")
        flute, erhu = (voice.part_id for voice in self.core.view.piece(self.piece).voices)
        for core, name in ((self.core, "曲笛"), (other, "新笛")):
            core.rename_voice(flute, name)
        self.jobs.advance(60)
        for _time in range(3):
            for core in (self.core, other):
                core.start()
            self.jobs.advance(60)
        requests = self.google.requests
        self.jobs.advance(1800)
        self.assertEqual(self.google.requests, requests)
        waiting = next(core for core in (self.core, other) if core.elsewhere.to_choose)
        waiting.choose(waiting.elsewhere.to_choose[0], 0)
        for _time in range(2):
            self.jobs.advance(60)
            for core in (self.core, other):
                core.look()
        self.jobs.advance(60)
        name = self.core.view.piece(self.piece).voices[0].name
        self.assertEqual((name, self.names()[1]), (other.view.piece(self.piece).voices[0].name, f"樂譜/春天/01-春天-{name}.pdf"))

    def test_a_piece_taken_back_after_the_format_changed_gets_the_new_names(self):
        self.core.remove_piece(self.piece)
        self.finish()
        self.core.set_file_format("{聲部} {序號}")
        self.finish()
        self.core.take_back(self.core.thrown[0].mark)
        self.finish()
        self.assertEqual(self.names(), ["樂譜/春天/二胡 02.pdf", "樂譜/春天/梆笛 01.pdf", "樂譜/春天/總譜 00.pdf"])


class TestInTheBin(RenamesTestCase):
    """人把資料夾丟進 Drive 的垃圾桶：拿回來之後跟著現在的名稱"""

    def test_taken_out_by_putting_a_score_in(self):
        folder = next(row["drive_folder_id"] for row in self.rows(SHEET_EDITIONS) if row["piece_id"] == self.piece)
        self.google.drive.trash(folder)
        self.edit(self.core, SHEET_PIECES, self.piece, title="四季")
        self.finish()
        self.core.add_voice(self.piece, "", "琵琶")
        self.put_score("", "琵琶")
        self.finish()
        self.assertFalse(self.google.drive.is_trashed(folder))
        self.assert_in_place()
        self.assertEqual(self.names()[1], "樂譜/四季/01-四季-梆笛.pdf")

    def test_a_piece_made_a_movement_of_while_its_folder_is_thrown_away(self):
        folder = next(row["drive_folder_id"] for row in self.rows(SHEET_EDITIONS) if row["piece_id"] == self.piece)
        self.google.drive.trash(folder)
        movement = self.core.set_info(self.piece, "", self.edition, InfoField.MOVEMENT, "水鄉綠野")
        self.finish()
        self.core.add_voice(self.piece, movement, "琵琶")
        self.put_score(movement, "琵琶")
        self.finish()
        self.assert_in_place()

    def test_a_second_edition_added_just_before_the_piece_was_deleted_and_taken_back(self):
        """新的版本還沒有資料夾、曲名也改了，還沒做就刪掉整首：拿回來之後，原本的資料夾先拿回來，兩個版本才在同一個曲目資料夾裡"""
        self.edit(self.core, SHEET_PIECES, self.piece, title="四季")
        self.core._change(lambda edits: add_places(edits, self.piece))
        for row in self.rows(SHEET_PARTS):
            if not row["md5"] and row["edition_id"] in {each["id"] for each in self.rows(SHEET_EDITIONS) if each["piece_id"] == self.piece}:
                self.replace_score(self.core, row["id"], os.path.join(self.folder(row["id"], "a.pdf"), "a.pdf"))
        self.core.remove_piece(self.piece)
        self.finish()
        self.core.take_back(next(entry for entry in self.core.thrown if entry.piece_id == self.piece).mark)
        self.finish()
        self.assertEqual({tuple(path.split("/")[:2]) for path in self.names()}, {("樂譜", "四季")})
        self.assert_in_place()

    def test_an_older_row_put_back_does_not_leave_the_folder_of_a_movement(self):
        """整首刪掉時，樂章的子資料夾有的是跟著版本的進垃圾桶的。別台放回來的是還沒有譜、也沒有那個樂章時的那幾列：版本的資料夾拿回來，它也
        跟著回來，沒有人用了要再丟"""
        for number in range(1, 7):  # 哪一個資料夾先丟不一定
            with self.subTest(number=number):
                self.doCleanups()
                self.setUp()
                older = [
                    (sheet, line) for sheet, row_id in ((SHEET_PIECES, self.piece), (SHEET_EDITIONS, self.edition))
                    for line in self.sheets.rows(sheet) if line and line[0] == row_id
                ]
                self.with_movements("1")
                home = self.row_of(SHEET_EDITIONS, id=self.edition)["drive_folder_id"]
                self.core.remove_piece(self.piece)
                self.google.drive.fail_trash(number, CatalogErrorKind.OTHER)
                self.jobs.advance(120)
                self.assertTrue(self.google.drive.is_trashed(home))
                for sheet, line in older:
                    self.sheets.append_by_another_computer(sheet, line)
                self.sheets.touch()
                self.core.look()
                self.finish()
                self.assertFalse(self.google.drive.is_trashed(home))
                self.assert_in_place()

    def test_taken_out_on_drive_and_opened_again(self):
        folder = next(row["drive_folder_id"] for row in self.rows(SHEET_EDITIONS) if row["piece_id"] == self.piece)
        self.google.drive.trash(folder)
        self.edit(self.core, SHEET_PIECES, self.piece, title="四季")
        self.finish()
        requests = self.google.requests
        self.jobs.advance(60)
        self.assertEqual(self.google.requests, requests)
        self.google.drive.take_out_of_trash(folder)
        self.core.stop()
        self.core = self.started()
        self.finish()
        self.assertEqual(self.names()[1], "樂譜/四季/01-四季-梆笛.pdf")


class TestHowManyRequests(RenamesTestCase):
    """請求數"""

    def test_typing_several_fields_renames_once(self):
        start = self.google.drive_requests
        for title in ("四", "四季", "四季組曲"):
            self.edit(self.core, SHEET_PIECES, self.piece, title=title)
            self.jobs.advance(1)
        self.finish()
        self.assertLessEqual(self.google.drive_requests - start, 15)

    def test_the_whole_library_takes_a_few_requests_a_file_and_a_few_a_piece(self):
        """一份改名一個請求，改之前問它與上面每一層資料夾現在在哪裡；每首另外看幾個，聲部多的那首不會多看"""
        big = self.import_into(self.core, self.folder("大曲", *(f"{number:02}-大曲-二胡{number}.pdf" for number in range(1, 31))))
        self.finish()
        paths, start = [
            self.drive_path(row["drive_file_id"]) for row in self.rows_of(SHEET_PARTS) if row["drive_file_id"]
        ], self.google.drive_requests
        self.core.set_file_format("{聲部} {序號}")
        for _time in range(10):
            self.jobs.advance(60)
        self.finish()
        moved = sum(1 + path.count("/") for path in paths)  # 「樂譜/四季/01….pdf」：改名、問它、問「四季」
        self.assertLessEqual(self.google.drive_requests - start, moved + 4 * len(self.core.view.pieces) + 20)
        self.assertTrue(self.core.view.piece(big))

    def test_closed_half_way_through_the_library_it_goes_on(self):
        self.core.set_file_format("{聲部} {序號}")
        names = self.power_off_after(*self.paths())
        self.assertEqual(sum("-春天-" in name for name in names), 2)
        self.finish()
        self.assertEqual(self.names(), ["樂譜/春天/二胡 02.pdf", "樂譜/春天/梆笛 01.pdf", "樂譜/春天/總譜 00.pdf"])
        self.assertEqual(self.core.view.file_format, "{聲部} {序號}")

    def test_what_does_not_change_a_name_asks_drive_nothing_more(self):
        self.edit(self.core, SHEET_PIECES, self.piece, notes="先送一次")
        self.finish()
        start = self.google.drive_requests
        self.edit(self.core, SHEET_PIECES, self.piece, notes="再送一次")
        self.finish()
        self.assertLessEqual(self.google.drive_requests - start, 2)


if __name__ == "__main__":
    unittest.main()
