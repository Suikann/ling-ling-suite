# -*- coding: utf-8 -*-
"""
沒登入時整理的曲目，接上譜庫之後併進去：不會少一首也不會多一首，同名的問過才動，來源那一份在都放好之前一直都在
"""
import itertools
import os
import sys
import unittest
from dataclasses import replace
from datetime import timedelta
from typing import Callable, Dict, List, Mapping, Tuple

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import (
    SHEET_COMPOSERS, SHEET_CONCERT_HEADCOUNTS, SHEET_CONCERTS, SHEET_EDITIONS, SHEET_LOANS, SHEET_PERFORMANCES, SHEET_PIECES,
)
from core.catalog_errors import CatalogErrorKind
from core.catalog_import import PieceExists, PieceImport, Placed, VoiceImport
from core.catalog_namesakes import Asks, Choice, Lacks, Way
from core.catalog_status import StatusKind, Why
from core.catalog_view import PieceView
from core.constants import CATALOG_ROOT_FOLDER_ID_KEY, CATALOG_SPREADSHEET_ID_KEY, LOCALE_ZH_TW
from core.file_name_format import DEFAULT_FORMAT
from core.models import Headcount
from core.piece_info import InfoField
from core.score_turns import TURN_LEFT
from core.voice_edits import NotThere
from services.catalog_arrivals import Arrivals, Counted
from services.catalog_core import CatalogCore
from services.catalogs import Catalogs
from services.file_service import FileService
from services.local_only import LocalOnly
from services.preferences_service import PreferencesService
from tests.catalog_core_case import add_places, read_as_one, score_folder
from tests.failing_writes import Crash, CrashingWrites, FailingWrites, FullDisk
from tests.synthetic_pdfs import numbered_pdf
from tests.test_catalogs import CatalogsTestCase

RELEASED = ["花好月圓", "望春風", "四季", "將軍令"]


class OnCopy(FailingWrites):
    """抄到第幾份譜時做一件事"""

    def __init__(self, number: int, action: Callable[[], None]):
        """
        Args:
            number: 第幾份，從 1 起算
            action: 做什麼
        """
        super().__init__()
        self._left, self._action = number, action

    def copy_counting_md5(self, source, target) -> str:
        """數到了就做，再照常抄"""
        self._left -= 1
        if not self._left:
            self._action()
        return super().copy_counting_md5(source, target)


class Unreadable(FailingWrites):
    """有一份檔讀不到"""

    def __init__(self, path: str):
        """
        Args:
            path: 讀不到的那一份
        """
        super().__init__()
        self._path = path

    def heal(self) -> None:
        """又讀得到了"""
        self._path = ""

    def _check(self, source) -> None:
        """要讀的是那一份時拋出 OSError"""
        if source == self._path:
            raise PermissionError(13, "Permission denied", source)

    def copy_counting_md5(self, source, target) -> str:
        """抄一份檔"""
        self._check(source)
        return super().copy_counting_md5(source, target)

    def md5(self, source) -> str:
        """讀一份檔"""
        self._check(source)
        return super().md5(source)


class Locked(FailingWrites):
    """有一份 JSON 被別的程式佔用：讀不到、刪不掉"""

    def __init__(self, path: str):
        """
        Args:
            path: 佔用的那一份
        """
        super().__init__()
        self._path = path

    def _check(self, path) -> None:
        """是那一份時拋出 OSError"""
        if path == self._path:
            raise PermissionError(13, "in use", path)

    def read_json(self, path):
        """讀一份 JSON"""
        self._check(path)
        return super().read_json(path)

    def remove_file(self, path) -> None:
        """刪一份檔"""
        self._check(path)
        super().remove_file(path)


class ArrivalsTestCase(CatalogsTestCase):
    """這台電腦上沒登入時整理了幾首，Google 上有現有版本的泠靈建的那個譜庫"""

    @property
    def local(self) -> str:
        """沒登入時用的那一份在哪裡"""
        return os.path.join(self.folder, "catalogs", "local")

    @property
    def core(self) -> CatalogCore:
        """現在用的譜庫"""
        return self.catalogs.core

    def everything_in(self, folder: str) -> dict:
        """一個資料夾裡的每個檔：內容與修改時間"""
        found = {}
        for parent, _inside, names in os.walk(folder):
            for name in names:
                path = os.path.join(parent, name)
                with open(path, "rb") as f:
                    found[os.path.relpath(path, folder)] = f.read(), os.stat(path).st_mtime_ns
        return found

    def reopen(self, files: FileService = None) -> None:
        """關掉再開，背後的事都做完

        Args:
            files: 檔案服務；省略時是寫得進去的
        """
        self.catalogs.close(1)
        self.files = files or FailingWrites()
        self.open()
        self.jobs.advance(60)

    def pass_days(self, days: int) -> None:
        """過幾天，每天開一次"""
        for _day in range(days):
            now = self.jobs.now() + timedelta(days=1)
            self.catalogs.close(1)
            self.open(now)
            self.jobs.finish()

    def contents(self) -> Dict[str, List[bytes]]:
        """譜庫裡每一首的每一份譜（總譜與聲部，缺譜的不算），在這台電腦上的內容；同名的加在一起"""
        found: Dict[str, List[bytes]] = {}
        for entry in self.core.view.pieces:
            for place in self.core.view.piece(entry.id).places or (None,):
                piece = self.core.view.piece(entry.id, place.id if place else "")
                for row in (piece.score, *piece.voices, *piece.combined):
                    if row.md5:
                        with open(self.core.score_path(row.md5), "rb") as f:
                            found.setdefault(entry.title, []).append(f.read())
        return found

    def rows_of(self, sheet: str) -> Mapping[str, Mapping[str, str]]:
        """這台電腦上的譜庫的一張工作表"""
        return self.core.view.rows[sheet]

    def on_google(self) -> List[str]:
        """Google 上的譜庫目錄裡有哪些曲目"""
        self.jobs.advance(60)
        return [row[2] for row in self.google.spreadsheets[self.catalogs.spreadsheet_id].rows(SHEET_PIECES)[1:] if any(row)]


class TestPlacing(ArrivalsTestCase):
    """沒有同名的直接放進去"""

    def test_what_was_only_here_goes_into_the_chosen_catalog_and_to_google(self):
        self.import_piece("將進酒")
        self.import_piece("夜來香")
        scores, before = self.contents(), self.everything_in(self.local)
        self.use_released()
        self.assertEqual(self.titles(), [*RELEASED, "將進酒", "夜來香"])
        self.assertEqual({title: self.contents()[title] for title in scores}, scores)
        self.assertEqual(self.on_google(), [*RELEASED, "將進酒", "夜來香"])
        self.assertEqual(len(self.google.drive.files_named("01-將進酒-梆笛.pdf")), 1)
        after = self.everything_in(self.local)
        self.assertEqual({name: after.get(name) for name in before}, before, "來源那一份沒有動過")
        arrived = self.core.take_arrived()
        self.assertEqual((arrived.count, arrived.is_last), (Counted(2, 0), True))
        self.assertIsNone(self.core.take_arrived(), "只說一次")

    def test_it_is_done_once(self):
        self.import_piece("將進酒")
        self.use_released()
        for _time in range(2):
            self.reopen()
            self.assertEqual(self.titles(), [*RELEASED, "將進酒"])
            self.assertIsNone(self.core.take_arrived())
        self.core.remove_piece(next(entry.id for entry in self.core.view.pieces if entry.title == "將進酒"))
        self.reopen()
        self.assertEqual(self.titles(), RELEASED, "放好之後刪掉的，不會又放回來")
        self.assertEqual(self.on_google(), RELEASED)

    def test_a_new_catalog_gets_everything(self):
        self.import_piece("將進酒")
        self.catalogs.sign_in()
        self.catalogs.use(self.catalogs.create("第二個譜庫"))
        self.assertEqual((self.titles(), self.core.arrivals.later), ([], Counted(1, 0)), "讀到譜庫之前先不放")
        self.jobs.finish()
        self.assertEqual((self.titles(), self.core.arrivals.later), (["將進酒"], Counted()))

    def test_nothing_is_brought_before_the_catalog_was_read(self):
        """譜庫裡有什麼都不知道的時候，看不出有沒有同名的"""
        self.import_piece("將進酒")
        self.catalogs.sign_in()
        found = self.found()[0]
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=1000)
        self.catalogs.use(found)
        self.jobs.advance(120)
        self.core.bring_waiting()
        self.assertEqual((self.titles(), self.catalogs.status.kind), ([], StatusKind.OFFLINE))
        self.google.stop_failing()
        self.reopen()
        self.assertEqual(self.titles(), [*RELEASED, "將進酒"])

    def test_a_catalog_read_before_is_enough_without_a_network(self):
        """讀到過的譜庫沒網路時也放：之後才冒出來的同名照兩台都加了的問"""
        self.use_released()
        self.import_piece("將進酒")
        os.rename(os.path.join(self.folder, "catalogs", self.released.spreadsheet), os.path.join(self.folder, "elsewhere"))
        os.remove(os.path.join(self.folder, "preferences.json"))
        self.reopen()
        self.import_piece("夜來香")
        self.catalogs.close(1)
        os.rename(os.path.join(self.folder, "elsewhere"), os.path.join(self.folder, "catalogs", self.released.spreadsheet))
        self.catalogs.sign_in()
        found = self.found()[0]
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=1000)
        self.open()
        self.catalogs.use(found)
        self.jobs.finish()
        self.assertEqual(self.titles(), [*RELEASED, "將進酒", "夜來香"])


class TestInterrupted(ArrivalsTestCase):
    """做到一半停下來：重開之後接得下去，不會少一首也不會多一首"""

    def setUp(self):
        super().setUp()
        for title in ("將進酒", "夜來香"):
            self.import_piece(title)
        self.scores = self.contents()
        self.catalogs.sign_in()
        self.choice = self.found()[0]

    def assert_all_there_once(self) -> None:
        """譜庫原本的與這台電腦上的都在，各一首"""
        self.assertEqual(self.titles(), [*RELEASED, "將進酒", "夜來香"])
        self.assertEqual({title: self.contents()[title] for title in self.scores}, self.scores)
        self.assertEqual(self.on_google(), [*RELEASED, "將進酒", "夜來香"])
        for title in self.scores:
            self.assertEqual(len(self.google.drive.files_named(f"01-{title}-梆笛.pdf")), 1)

    def test_crashing_at_every_write(self):
        """從選了譜庫到放好、送到 Google，寫到這台電腦的每一步各當掉一次"""
        for number in itertools.count(1):
            with self.subTest(number=number):
                self.setUp()
                self.catalogs.close(1)
                files = self.files = CrashingWrites(number)
                self.open()
                try:
                    self.catalogs.use(self.choice)
                    self.jobs.advance(60)
                except Crash:
                    pass
                self.reopen()
                if not self.catalogs.spreadsheet_id:  # 選了哪一個還沒記下來：跟沒選過一樣
                    self.assertEqual(self.titles(), ["將進酒", "夜來香"])
                    self.catalogs.use(self.found()[0])
                    self.jobs.advance(60)
                self.assert_all_there_once()
            if not files.crashed:
                break
        self.assertGreater(number, 20)

    def test_a_full_disk_leaves_nothing_behind_and_goes_on_once_there_is_room(self):
        self.catalogs.close(1)
        size = sum(len(content) for each in self.scores.values() for content in each)
        disk = self.files = FullDisk(os.path.join(self.folder, "catalogs"), 10 ** 9)
        self.open()
        self.catalogs.use(self.choice)
        self.jobs.step()
        there = os.path.join(self.folder, "catalogs", self.released.spreadsheet)
        used = sum(os.path.getsize(os.path.join(parent, name)) for parent, _i, names in os.walk(os.path.dirname(there)) for name in names)
        disk.capacity = used + size // 2
        self.jobs.finish()
        self.assertEqual(self.titles(), RELEASED)
        self.assertIsInstance(self.core.arrivals.error, OSError)
        self.assertEqual(self.core.arrivals.later, Counted(2, 0))
        disk.capacity = 10 ** 9
        self.core.bring_waiting()
        self.assertIsNone(self.core.arrivals.error)
        self.assert_all_there_once()

    def test_changing_to_another_catalog_while_copying(self):
        """抄到一半換到別的譜庫：原本選的那個什麼都沒有多，放進後來選的那一個，只有一份"""
        self.catalogs.close(1)
        self.open()
        other = self.catalogs.create("第二個譜庫")
        self.catalogs.close(1)
        self.files = OnCopy(2, lambda: self.catalogs.use(other))
        self.open()
        self.catalogs.use(self.choice)
        self.jobs.advance(60)
        self.assertEqual((self.core.name, self.titles()), ("第二個譜庫", ["將進酒", "夜來香"]))
        self.assertEqual({title: self.contents()[title] for title in self.scores}, self.scores)
        self.catalogs.use(self.choice)
        self.jobs.advance(60)
        self.assertEqual((self.titles(), self.core.arrivals.later), (RELEASED, Counted()))

    def test_changing_away_and_back_while_copying(self):
        """抄到一半換走又馬上換回來：同一個資料夾由另一個譜庫核心打開，舊的不會再動它"""
        self.catalogs.close(1)
        self.open()
        other = self.catalogs.create("第二個譜庫")
        self.catalogs.close(1)

        def away_and_back() -> None:
            """換走，再換回來"""
            self.catalogs.use(other)
            self.catalogs.use(self.choice)
        self.files = OnCopy(2, away_and_back)
        self.open()
        self.catalogs.use(self.choice)
        self.jobs.advance(60)
        self.reopen()
        self.assert_all_there_once()

    def test_each_request_to_google_failing_once(self):
        """放進去之後送到 Google 的路上，每一個請求各斷線一次，沒生效與回應沒收到都是"""
        self.google.requests = 0
        self.catalogs.use(self.choice)
        self.jobs.advance(120)
        requests = self.google.requests
        self.assertGreater(requests, 10)
        for applied in (False, True):
            for number in range(1, requests + 1):
                with self.subTest(number=number, applied=applied):
                    self.setUp()
                    self.google.fail_at(number, CatalogErrorKind.OFFLINE, applied=applied)
                    self.catalogs.use(self.choice)
                    self.jobs.advance(300)
                    self.assert_all_there_once()


class NamesakesTestCase(ArrivalsTestCase):
    """這台電腦上也有一首「望春風」，跟譜庫裡的同名"""

    def import_files(self, title: str, *files: str, folder: str = "") -> str:
        """匯入一首，檔名自己取；回傳曲目的編號"""
        path = score_folder(os.path.join(self.folder, "使用者的檔案"), folder or title, *files)
        return self.core.import_piece(read_as_one(self.core, [path]).chosen())

    def add_mine(self) -> str:
        """梆笛跟譜庫裡的不同、多一份曲笛"""
        return self.import_files("望春風", "01-望春風-梆笛.pdf", "02-望春風-曲笛.pdf")

    def theirs(self) -> PieceView:
        """譜庫原本的那一首"""
        return self.core.view.piece("b0000002")

    def content(self, md5: str) -> bytes:
        """一份譜的內容"""
        with open(self.core.score_path(md5), "rb") as f:
            return f.read()

    def settle(self, choice: Choice, composer: str = "", arranger: str = "", picks=None) -> Placed:
        """第一首要問的，照這樣選"""
        twin = self.core.twins[0]
        asked = self.core.twin_question(twin, choice, composer or twin.composer, arranger)
        placed = self.core.settle_twin(twin.piece_id, asked.answer, composer, arranger, picks)
        self.jobs.advance(60)
        return placed


class TestNamesakes(NamesakesTestCase):
    """同名的問過才動"""

    def setUp(self):
        super().setUp()
        self.mine = self.add_mine()
        self.import_piece("將進酒")
        piece = self.core.view.piece(self.mine)
        self.own = {voice.name: self.content(voice.md5) for voice in piece.voices}
        self.use_released()
        self.jobs.advance(60)

    def shown(self) -> list:
        """譜庫裡看得到的每一首、每一份的內容"""
        return [
            (entry.title, entry.composer, [(voice.name, self.content(voice.md5) if voice.md5 else None) for voice in piece.voices])
            for entry in self.core.view.pieces for piece in [self.core.view.piece(entry.id)]
        ]

    def test_it_waits_for_an_answer_and_nothing_is_changed_until_then(self):
        self.assertEqual(self.titles(), [*RELEASED, "將進酒"])
        self.assertEqual(self.on_google(), [*RELEASED, "將進酒"], "Google 上也沒有多一首")
        for _time in range(2):
            twin, = self.core.twins
            self.assertEqual((twin.piece_id, twin.title, twin.is_arriving), (self.mine, "望春風", True))
            self.assertEqual([voice.name for voice in twin.suite[0].voices], ["梆笛", "曲笛"])
            self.assertIs(self.core.twin_question(twin, Choice()).asks, Asks.WAY)
            self.reopen()

    def test_replacing_keeps_both_sides(self):
        """換成這台電腦的：連結不變，譜庫原本的在「以前的譜」，這台沒有的留著"""
        before = {voice.name: self.content(voice.md5) for voice in self.theirs().voices}
        self.settle(Choice(way=Way.REPLACE, edition_id="e0000003"))
        self.assertEqual((self.core.twins, self.titles()), ((), [*RELEASED, "將進酒"]))
        now = {voice.name: self.content(voice.md5) for voice in self.theirs().voices}
        self.assertEqual(now, {"梆笛": self.own["梆笛"], "高胡": before["高胡"], "曲笛": self.own["曲笛"]})
        flute = next(voice for voice in self.theirs().voices if voice.name == "梆笛")
        self.assertEqual(self.google.drive.file("released-13").md5, flute.md5)
        old, = self.core.old_scores(flute.part_id)
        self.assertEqual(self.content(old.scores[0].md5), before["梆笛"])
        self.reopen()
        self.assertEqual((self.core.twins, self.on_google()), ((), [*RELEASED, "將進酒"]))

    def test_the_catalogs_own_scores_stay_and_mine_can_be_taken_back(self):
        """留著譜庫的：缺的才補，自己那一首跟刪掉的一樣，30 天內拿得回來"""
        before = {voice.name: self.content(voice.md5) for voice in self.theirs().voices}
        self.settle(Choice(way=Way.KEEP, edition_id="e0000003"))
        self.assertEqual({voice.name: self.content(voice.md5) for voice in self.theirs().voices}, {**before, "曲笛": self.own["曲笛"]})
        entry = next(each for each in self.core.thrown if each.piece_id == self.mine)
        self.core.take_back(entry.mark)
        back = self.core.view.piece(self.mine)
        self.assertEqual({voice.name: self.content(voice.md5) for voice in back.voices}, self.own)

    def test_another_edition(self):
        self.settle(Choice(way=Way.EDITION, name="這台的", old_name="譜庫的"))
        self.assertEqual([edition.name for edition in self.theirs().all_editions], ["譜庫的", "這台的"])
        mine = self.core.view.piece("b0000002", edition_id=self.theirs().all_editions[1].id)
        self.assertEqual({voice.name: self.content(voice.md5) for voice in mine.voices}, self.own)

    def test_only_the_same_title(self):
        self.settle(Choice(way=Way.NAMESAKE), composer="某人")
        self.assertEqual(self.titles(), [*RELEASED, "將進酒", "望春風"])
        self.assertEqual(self.core.view.piece(self.mine).composer, "某人")
        self.assertEqual({voice.name: self.content(voice.md5) for voice in self.core.view.piece(self.mine).voices}, self.own)
        self.assertEqual(self.on_google(), [*RELEASED, "將進酒", "望春風"])

    def test_undoing_an_answer_asks_again_and_redo_answers(self):
        for choice in (Choice(way=Way.REPLACE, edition_id="e0000003"), Choice(way=Way.KEEP, edition_id="e0000003")):
            before = self.shown()
            self.settle(choice)
            after = self.shown()
            self.core.undo()
            self.jobs.advance(60)
            self.assertEqual(self.shown(), before)
            self.reopen()
            self.assertEqual([each.piece_id for each in self.core.twins], [self.mine])
            self.core.redo()
            self.assertEqual((self.shown(), self.core.twins), (after, ()))
            self.core.undo()

    def test_the_question_stays_with_the_catalog_it_was_asked_in(self):
        """選到一半換到別的譜庫：要問的不會跟過去，換回來還在"""
        first, other = self.found()[0], self.catalogs.create("第二個譜庫")
        self.catalogs.use(other)
        self.jobs.advance(60)
        self.assertEqual((self.titles(), self.core.twins, self.core.arrivals.waiting), ([], (), Counted()))
        self.catalogs.use(first)
        self.jobs.advance(60)
        self.assertEqual([each.piece_id for each in self.core.twins], [self.mine])

    def test_an_answer_given_while_the_catalog_changed_is_asked_again(self):
        """按下去之前，那一首在別處刪掉了：什麼都不改，也不自己放"""
        twin = self.core.twins[0]
        answer = self.core.twin_question(twin, Choice(way=Way.REPLACE, edition_id="e0000003")).answer
        self.core.remove_piece("b0000002")
        with self.assertRaises(NotThere):
            self.core.settle_twin(twin.piece_id, answer)
        self.assertEqual((self.core.twins, self.core.arrivals.waiting), ((), Counted(1, 0)))
        self.core.bring_waiting()
        self.assertEqual(self.core.view.piece(self.mine).title, "望春風")

    def test_it_can_be_answered_without_a_network(self):
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=1000)
        self.settle(Choice(way=Way.REPLACE, edition_id="e0000003"))
        self.assertEqual(self.core.twins, ())
        self.google.stop_failing()
        self.jobs.advance(120)
        flute = next(voice for voice in self.theirs().voices if voice.name == "梆笛")
        self.assertEqual(self.google.drive.file("released-13").md5, flute.md5)

    def test_crashing_at_every_write_while_answering(self):
        choice = Choice(way=Way.REPLACE, edition_id="e0000003")
        for number in itertools.count(1):
            with self.subTest(number=number):
                self.setUp()
                before = self.shown()
                self.catalogs.close(1)
                files = self.files = CrashingWrites(10 ** 6)
                self.open()
                files._left = number
                try:
                    self.settle(choice)
                except Crash:
                    pass
                self.reopen()
                if self.core.twins:
                    self.assertEqual(self.shown(), before, "還沒寫好的跟沒選過一樣")
                    self.settle(choice)
                self.assertEqual({voice.name for voice in self.theirs().voices}, {"梆笛", "高胡", "曲笛"})
                now = {voice.name: self.content(voice.md5) for voice in self.theirs().voices}
                self.assertEqual({name: now[name] for name in self.own}, self.own)
                self.assertEqual(self.titles(), [*RELEASED, "將進酒"])
            if not files.crashed:
                break
        self.assertGreater(number, 10)


class TestNothingToAsk(NamesakesTestCase):
    """同名、但不必問的"""

    def test_the_catalogs_piece_has_no_scores_yet(self):
        """譜庫裡先建好、還沒有譜的「將軍令」：直接放進去"""
        self.import_files("將軍令", "01-將軍令-琵琶.pdf")
        self.use_released()
        self.assertEqual((self.titles(), self.core.twins), (RELEASED, ()))
        entry = next(each for each in self.core.view.pieces if each.title == "將軍令")
        self.assertEqual([voice.name for voice in self.core.view.piece(entry.id).voices if voice.md5], ["琵琶"])

    def test_mine_has_no_scores_yet(self):
        self.core.create_piece("望春風", "")
        self.use_released()
        self.assertEqual((self.titles(), self.core.twins), (RELEASED, ()))

    def test_the_very_same_files(self):
        """同一批檔在別台放進譜庫過：不會多一首，也不問"""
        folder = score_folder(os.path.join(self.folder, "使用者的檔案"), "將進酒", "01-將進酒-梆笛.pdf")
        self.core.import_piece(read_as_one(self.core, [folder]).chosen())
        there = PreferencesService(os.path.join(self.folder, "那一台.json"))
        other = Catalogs(
            os.path.join(self.folder, "那一台"), FileService(), there, LOCALE_ZH_TW, self.account.sign_in_with(there), self.jobs,
        )
        other.sign_in()
        found = []
        other.find(found.append)
        other.use(found[0])
        self.jobs.advance(60)
        other.core.import_piece(read_as_one(other.core, [folder]).chosen())
        self.jobs.advance(60)
        self.use_released()
        self.assertEqual((self.titles(), self.core.twins), ([*RELEASED, "將進酒"], ()))
        arrived = self.core.take_arrived()
        self.assertEqual((arrived.count, arrived.is_last), (Counted(1, 0), False), "什麼都沒改，沒有東西好復原")


class TestSeveralEditions(NamesakesTestCase):
    """這台電腦上的那一首有兩個版本：一個版本一個版本問，都答了才放"""

    def setUp(self):
        super().setUp()
        self.mine = self.import_files("望春風", "01-望春風-梆笛.pdf", folder="甲")
        path = score_folder(os.path.join(self.folder, "使用者的檔案"), "乙", "01-望春風-梆笛.pdf")
        draft = read_as_one(self.core, [path])
        answer = self.core.view.question(draft.wanted, Choice(way=Way.EDITION, name="大字版", old_name="手抄本")).answer
        self.core.import_pieces([[draft.chosen(answer)]])
        self.own = {
            edition.name: self.content(self.core.view.piece(self.mine, edition_id=edition.id).voices[0].md5)
            for edition in self.core.view.piece(self.mine).all_editions
        }
        self.core.set_info(self.mine, "", "", InfoField.NOTES, "老師給的")
        self.use_released()
        self.twin, = self.core.twins

    def editions(self) -> dict:
        """譜庫那一首的每個版本 → 梆笛的內容"""
        return {
            edition.name: self.content(self.core.view.piece("b0000002", edition_id=edition.id).voices[0].md5)
            for edition in self.theirs().all_editions
        }

    def test_it_is_asked_one_edition_after_another(self):
        self.assertEqual([edition.name for edition in self.twin.editions], ["手抄本", "大字版"])
        first = self.core.twin_question(self.twin, Choice(way=Way.REPLACE, edition_id="e0000003")).answer
        asked = self.core.twin_question(self.twin, Choice(way=Way.REPLACE, edition_id="e0000003"), answers=[first])
        self.assertEqual((asked.lacks, asked.taken), (Lacks.CHOICE, {"e0000003"}), "同一個版本不能再換一次，前面的會不見")
        with self.assertRaises(PieceExists):
            self.core.settle_twin(self.mine, first)
        second = self.core.twin_question(self.twin, Choice(way=Way.EDITION, name="大字版"), answers=[first]).answer
        self.core.settle_twin(self.mine, first, others=[second])
        self.assertEqual(self.editions(), {"手抄本": self.own["手抄本"], "大字版": self.own["大字版"]})
        self.assertEqual(self.rows_of(SHEET_PIECES)["b0000002"]["notes"], "老師給的")
        self.assertEqual((self.titles(), self.core.twins), (RELEASED, ()))
        self.core.undo()
        self.assertEqual([each.piece_id for each in self.core.twins], [self.mine])

    def test_every_edition_can_stay(self):
        theirs = self.content(self.theirs().voices[0].md5)
        first = self.core.twin_question(self.twin, Choice(way=Way.EDITION, name="手抄本", old_name="譜庫的")).answer
        same = self.core.twin_question(self.twin, Choice(way=Way.EDITION, name="手抄本"), answers=[first])
        self.assertIs(same.lacks, Lacks.SAME_NAME)
        second = self.core.twin_question(self.twin, Choice(way=Way.EDITION, name="大字版"), answers=[first]).answer
        self.core.settle_twin(self.mine, first, others=[second])
        self.assertEqual(self.editions(), {"譜庫的": theirs, **self.own})

    def test_only_the_same_title_brings_every_edition(self):
        answer = self.core.twin_question(self.twin, Choice(way=Way.NAMESAKE), "某人").answer
        self.core.settle_twin(self.mine, answer, "某人")
        self.assertEqual([edition.name for edition in self.core.view.piece(self.mine).all_editions], ["手抄本", "大字版"])

    def test_two_editions_into_the_same_one_is_refused(self):
        """選好之後不管怎麼送進來，都不會有一個版本無聲不見"""
        answer = self.core.twin_question(self.twin, Choice(way=Way.REPLACE, edition_id="e0000003")).answer
        before = self.editions()
        with self.assertRaises(PieceExists):
            self.core.settle_twin(self.mine, answer, others=[answer])
        self.assertEqual(self.editions(), before)


class TestEverythingElse(NamesakesTestCase):
    """曲目以外的：演出、這場人數、外借、樂器對照、社團設定、刪掉的、切過的、切到一半的"""

    def add_row(self, sheet: str, **values: str) -> str:
        """直接在這台電腦的譜庫加一列：還沒有畫面可以做的"""
        return self.core._change(lambda edits: edits.add(sheet, values))

    def program(self, concert_id: str) -> list:
        """一場的曲目單，依先後"""
        view = self.core.view.concerts.concert(concert_id)
        return [row.title for item in view.items for row in item.rows]

    def test_a_concert_keeps_its_program_headcounts_and_loans(self):
        first, mine, last = (self.import_files(title, f"01-{title}-梆笛.pdf") for title in ("將進酒", "望春風", "夜來香"))
        concert = self.core.add_concert("夏季公演", "2027-07-17", "中山堂")
        rows = self.core.add_to_program(concert, [(first, ""), (mine, ""), (last, "")])
        flute = self.core.view.piece(mine).voices[0].part_id
        self.core.set_stage_headcount(rows[1], flute, Headcount(0))
        self.core.set_credits(rows[1], conductor="王老師")
        loan = self.add_row(SHEET_LOANS, edition_id=self.core.view.piece(first).edition_id, date="2026-01-02", borrower="市立國樂團")
        self.use_released()
        self.assertEqual(self.program(concert), ["將進酒", "夜來香"], "要問的那一首選好才放")
        self.assertEqual(self.rows_of(SHEET_CONCERTS)[concert]["name"], "夏季公演")
        self.assertEqual(self.rows_of(SHEET_LOANS)[loan]["borrower"], "市立國樂團")
        self.assertEqual(self.core.take_arrived().count, Counted(2, 1))
        self.settle(Choice(way=Way.REPLACE, edition_id="e0000003"))
        self.assertEqual(self.program(concert), ["將進酒", "望春風", "夜來香"], "放回原本的先後")
        played = self.rows_of(SHEET_PERFORMANCES)[rows[1]]
        self.assertEqual((played["piece_id"], played["edition_id"], played["conductor"]), ("b0000002", "e0000003", "王老師"))
        headcount, = self.rows_of(SHEET_CONCERT_HEADCOUNTS).values()
        theirs = next(voice.part_id for voice in self.theirs().voices if voice.name == "梆笛")
        self.assertEqual((headcount["performance_id"], headcount["part_id"], headcount["headcount_min"]), (rows[1], theirs, "0"))
        self.core.undo()
        self.assertEqual(self.program(concert), ["將進酒", "夜來香"])
        self.core.undo()
        self.assertNotIn(concert, self.rows_of(SHEET_CONCERTS))
        self.assertNotIn(loan, self.rows_of(SHEET_LOANS))

    def test_loans_of_a_deleted_edition_come_with_the_piece(self):
        """版本刪掉了、那一首還在的：借出過的跟著那一首進來，同名的到選的那一首"""
        mine, other = self.add_mine(), self.import_files("將進酒", "01-將進酒-梆笛.pdf")
        for piece_id, borrower in ((mine, "甲團"), (other, "丙團")):
            self.core._change(lambda edits: add_places(edits, piece_id))
            second = next(row_id for row_id, row in self.rows_of(SHEET_EDITIONS).items() if (
                row["piece_id"], row["edition_label"],
            ) == (piece_id, "手抄譜"))
            self.core.lend(piece_id, second, borrower, "2025-09-03")
            self.core.remove_edition(second)
        self.use_released()
        self.settle(Choice(way=Way.REPLACE, edition_id="e0000003"))
        for _time in range(2):
            gone = {piece_id: [(each.borrower, each.edition) for each in self.core.view.loans.gone(piece_id)] for piece_id in (
                "b0000002", other,
            )}
            self.assertEqual(gone, {"b0000002": [("甲團", "手抄譜")], other: [("丙團", "手抄譜")]})
            self.reopen()

    def test_loans_follow_the_edition_that_was_chosen(self):
        """同名的那一首：借出過的與不可外借都到選的那個版本，兩邊記的都在，不會記兩次；沒有同名的，刪掉過的那一筆也拿得回來"""
        mine = self.add_mine()
        edition = self.core.view.piece(mine).edition_id
        self.core.lend(mine, edition, "甲團", "2025-09-03", "2 份")
        self.core.set_not_for_loan(mine, edition, True)
        other_id = self.import_files("將進酒", "01-將進酒-梆笛.pdf")
        other = self.core.view.piece(other_id)
        self.core.lend(other.id, other.edition_id, "丙團", "2025-09-05")
        self.core.remove_loan(self.core.lend(other.id, other.edition_id, "記錯的", "2025-09-04"))
        self.use_released()
        self.core.lend("b0000002", "e0000003", "乙團", "2026-01-01")
        self.settle(Choice(way=Way.REPLACE, edition_id="e0000003"))

        def lent(edition_id: str) -> list:
            """一個版本借給過誰"""
            return [each.borrower for each in self.core.view.loans.of(edition_id)]
        for _time in range(2):
            self.assertEqual((lent("e0000003"), lent(other.edition_id)), (["乙團", "甲團"], ["丙團"]))
            self.assertEqual(len(self.rows_of(SHEET_LOANS)), 3)
            self.assertTrue(self.theirs().not_for_loan)
            self.reopen()
        entry = next(each for each in self.core.thrown if each.loan_id)
        self.assertEqual((entry.name, entry.title), ("記錯的", "將進酒"))
        self.core.take_back(entry.mark)
        self.assertEqual(lent(other.edition_id), ["丙團", "記錯的"])

    def test_the_program_keeps_its_order_whichever_is_answered_first(self):
        titles = ("將進酒", "望春風", "花好月圓", "夜來香")
        pieces = [self.import_files(title, f"01-{title}-梆笛.pdf") for title in titles]
        concert = self.core.add_concert("夏季公演", "2027-07-17", "中山堂")
        self.core.add_to_program(concert, [(piece_id, "") for piece_id in pieces])
        self.use_released()
        self.core.add_to_program(concert, [("b0000003", "a0000001")])  # 還沒選好就又排了一首：先後重新編過
        for title in ("花好月圓", "望春風"):
            twin = next(each for each in self.core.twins if each.title == title)
            answer = self.core.twin_question(twin, Choice(way=Way.NAMESAKE), "某人").answer
            self.core.settle_twin(twin.piece_id, answer, "某人")
        self.assertEqual(self.program(concert), [*titles, "四季"])

    def test_the_program_keeps_its_order_when_the_rest_is_put_in_again(self):
        """拿回去之後只選好同名的那一首、又多排了一首，再把其他的放進來：沒登入時排的照原本的先後，後來加的在最後，號碼不重複"""
        titles = ("將進酒", "望春風", "夜來香")
        pieces = [self.import_files(title, f"01-{title}-梆笛.pdf") for title in titles]
        concert = self.core.add_concert("夏季公演", "2027-07-17", "中山堂")
        self.core.add_to_program(concert, [(piece_id, "") for piece_id in pieces])
        self.use_released()
        self.core.undo()
        self.settle(Choice(way=Way.REPLACE, edition_id="e0000003"))
        self.core.add_to_program(concert, [("b0000003", "a0000001")])
        self.core.bring_waiting()
        self.assertEqual(self.program(concert), [*titles, "四季"])
        orders = [row["program_order"] for row in self.rows_of(SHEET_PERFORMANCES).values() if row["concert_id"] == concert]
        self.assertEqual(sorted(orders), ["1", "2", "3", "4"])

    def test_a_concert_on_the_same_day_stays_its_own(self):
        """譜庫剛好也有同一天、同一個場地的：兩場都在，不自己併"""
        self.catalogs.sign_in()
        concert = self.core.add_concert("校內場", "2001-01-01", "中山堂")
        self.use_released()
        days = [row["name"] for row in self.rows_of(SHEET_CONCERTS).values() if row["date"] == "2001-01-01"]
        self.assertEqual(sorted(days), ["", "校內場"])
        self.assertIn(concert, self.rows_of(SHEET_CONCERTS))

    def test_a_concert_deleted_there_does_not_come_back_with_the_answer(self):
        mine = self.import_files("望春風", "01-望春風-梆笛.pdf")
        concert = self.core.add_concert("夏季公演", "2027-07-17", "中山堂")
        self.core.add_to_program(concert, [(mine, "")])
        self.use_released()
        self.core.remove_concert(concert)
        self.settle(Choice(way=Way.REPLACE, edition_id="e0000003"))
        self.assertNotIn(concert, self.rows_of(SHEET_CONCERTS))
        self.assertEqual([row for row in self.rows_of(SHEET_PERFORMANCES).values() if row["concert_id"] == concert], [])

    def test_composers_are_the_ones_already_there(self):
        self.core.create_piece("碧血丹心", "盧亮輝")
        self.core.create_piece("彝族舞曲", "王惠然")
        self.use_released()
        names = sorted(row["name"] for row in self.rows_of(SHEET_COMPOSERS).values())
        self.assertEqual(names, sorted(["黃貽鈞", "鄧雨賢", "盧亮輝", "王惠然"]))
        self.assertEqual([entry.composer for entry in self.core.view.pieces][-2:], ["盧亮輝", "王惠然"])

    def test_instruments_and_settings_follow_a_catalog_already_in_use(self):
        """譜庫已經有曲目：換了聲部組、檔名格式的話，大家的每一首都會跟著變，所以照譜庫的；認不得的樂器才補上"""
        piece = self.imported_voices("將進酒", "二胡", "口風琴")
        self.choose_sections(piece)
        self.core.set_file_format("{序號} {聲部}")
        self.use_released()
        self.assertEqual(self.sections(piece), {"二胡": "拉弦", "口風琴": "吹管"})
        self.assertEqual(self.core.view.file_format, DEFAULT_FORMAT)
        self.assertEqual(self.google.drive.file("released-13").name, "01-望春風-梆笛.pdf")

    def test_a_new_catalog_takes_the_instruments_and_the_settings(self):
        piece = self.imported_voices("將進酒", "二胡", "口風琴")
        self.choose_sections(piece)
        self.core.set_file_format("{序號} {聲部}")
        self.catalogs.sign_in()
        self.catalogs.use(self.catalogs.create("第二個譜庫"))
        self.jobs.advance(60)
        self.assertEqual(self.sections(piece), {"二胡": "低音", "口風琴": "吹管"})
        self.assertEqual(self.core.view.file_format, "{序號} {聲部}")

    def choose_sections(self, piece: str) -> None:
        """二胡換到低音，口風琴選吹管"""
        parts = {voice.name: voice.part_id for voice in self.core.view.piece(piece).voices}
        self.core.set_section(parts["二胡"], "低音")
        self.core.set_section(parts["口風琴"], "吹管")

    def sections(self, piece: str) -> Dict[str, str]:
        """聲部 → 聲部組"""
        return {voice.name: voice.section for voice in self.core.view.piece(piece).voices}

    def imported_voices(self, title: str, *voices: str) -> str:
        """匯入一首，聲部是這幾個"""
        return self.import_files(title, *(f"{number:02}-{title}-{voice}.pdf" for number, voice in enumerate(voices, start=1)))

    def test_what_was_deleted_and_replaced_can_still_be_taken_back(self):
        """刪掉的整首、聲部與換掉的譜都帶過去，過了幾天照算；拿回來的整首，作曲家換成譜庫裡的那一位"""
        piece = self.imported_voices("將進酒", "二胡", "梆笛")
        gone = self.core.create_piece("碧血丹心", "盧亮輝")
        self.core.remove_piece(gone)
        voices = {voice.name: voice for voice in self.core.view.piece(piece).voices}
        old = self.content(voices["二胡"].md5)
        new = score_folder(os.path.join(self.folder, "使用者的檔案"), "新的", "新的.pdf")
        self.core.put_score(piece, "", voices["二胡"].part_id, os.path.join(new, "新的.pdf"))
        self.core.remove_voice(voices["梆笛"].part_id)
        self.use_released()
        names = sorted((entry.name, entry.title, entry.is_score) for entry in self.core.thrown)
        self.assertEqual(names, sorted([("碧血丹心", "", False), ("梆笛", "將進酒", False), ("二胡", "將進酒", True)]))
        for entry in self.core.thrown:
            self.assertEqual([self.core.score_path(each.md5) != "" for each in entry.scores], [True] * len(entry.scores))
            self.core.take_back(entry.mark)
        self.assertEqual([entry.composer for entry in self.core.view.pieces if entry.title == "碧血丹心"], ["盧亮輝"])
        self.assertEqual(len([row for row in self.rows_of(SHEET_COMPOSERS).values() if row["name"] == "盧亮輝"]), 1)
        back = {voice.name: self.content(voice.md5) for voice in self.core.view.piece(piece).voices}
        self.assertEqual((back["二胡"], set(back)), (old, {"二胡", "梆笛"}))

    def test_what_came_along_leaves_again_when_it_is_undone(self):
        piece = self.imported_voices("將進酒", "二胡", "梆笛")
        self.core.remove_voice(self.core.view.piece(piece).voices[1].part_id)
        self.core.remove_piece(self.core.create_piece("碧血丹心", "盧亮輝"))
        self.use_released()
        self.assertEqual(len(self.core.thrown), 2)
        self.core.undo()
        self.assertEqual((self.titles(), self.core.thrown), (RELEASED, ()))
        self.core.redo()
        self.assertEqual((self.titles(), len(self.core.thrown)), ([*RELEASED, "將進酒"], 2))

    def test_a_combined_pdf_can_still_be_cut_again(self):
        """切好的還打得開來改切法，切到一半的接著切"""
        whole = [numbered_pdf(os.path.join(self.folder, f"{title}.pdf"), title, pages=4) for title in ("將進酒", "夜來香")]
        chosen = PieceImport("將進酒", "", "", (VoiceImport("二胡", ""), VoiceImport("梆笛", "")), combined=(whole[0],))
        cut, half = self.core.import_piece(chosen), self.core.import_piece(replace(chosen, title="夜來香", combined=(whole[1],)))
        for piece_id in (cut, half):
            draft = self.core.cuts.open(self.core.view.piece(piece_id).combined[0].part_id, 4)
            draft = replace(draft, cutting=draft.cutting.toggled(2))
            self.core.cuts.keep(draft)
            if piece_id == cut:
                self.core.take_cut(draft)
        voice = self.core.view.piece(cut).voices[0].part_id
        source = self.core.cuts.source_path(voice)
        with open(source, "rb") as f:
            before = f.read()
        self.use_released()
        with open(self.core.cuts.source_path(voice), "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(self.core.cuts.open(voice, 4).cutting.starts, {0, 2})
        combined = self.core.view.piece(half).combined[0].part_id
        self.assertTrue(self.core.cuts.is_started(combined))
        self.reopen()
        self.assertTrue(self.core.cuts.is_started(combined))
        self.assertEqual(self.core.cuts.open(combined, 4).cutting.starts, {0, 2})

    def test_undo_takes_the_whole_thing_back_not_the_earlier_steps(self):
        """沒登入時改過的那幾步不帶過去：復原是整個拿回去"""
        piece = self.core.create_piece("將進酒", "")
        self.core.set_info(piece, "", "", InfoField.NOTES, "下半年要演")
        self.use_released()
        self.core.undo()
        self.assertEqual((self.titles(), self.core.can_undo), (RELEASED, False))
        self.assertEqual(self.core.arrivals.waiting, Counted(1, 0))


class TestWrongCatalog(ArrivalsTestCase):
    """選錯了譜庫：拿回去、換另一個"""

    def setUp(self):
        super().setUp()
        for title in ("將進酒", "夜來香"):
            self.import_piece(title)
        self.scores = self.contents()
        self.catalogs.sign_in()
        self.choice, self.other = self.found()[0], self.catalogs.create("第二個譜庫")

    def use(self, found) -> None:
        """換到這個譜庫，背後的事都做完"""
        self.catalogs.use(found)
        self.jobs.advance(60)

    def test_undone_ones_wait_until_told_again(self):
        self.use(self.choice)
        self.core.undo()
        self.assertIsNone(self.core.take_arrived(), "還沒說就拿回去了")
        self.jobs.advance(60)
        self.assertEqual((self.titles(), self.core.arrivals.waiting), (RELEASED, Counted(2, 0)))
        self.assertEqual(self.on_google(), RELEASED)
        self.reopen()
        self.assertEqual((self.titles(), self.core.arrivals.waiting), (RELEASED, Counted(2, 0)), "不會又自己放")
        self.core.bring_waiting()
        self.assertEqual((self.titles(), self.core.arrivals.waiting), ([*RELEASED, "將進酒", "夜來香"], Counted()))
        self.assertEqual({title: self.contents()[title] for title in self.scores}, self.scores)

    def test_a_score_being_turned_is_stored_first(self):
        """正在轉一份譜的時候放進來：轉的先存好、各是一步，都還在"""
        self.use(self.choice)
        self.core.undo()
        self.import_piece("轉到一半的")
        entry = next(each for each in self.core.view.pieces if each.title == "轉到一半的")
        voice = self.core.view.piece(entry.id).voices[0]
        self.core.rotating.turn(voice.part_id, voice.md5, [0], TURN_LEFT)
        self.core.bring_waiting()
        self.assertEqual(self.titles(), [*RELEASED, "轉到一半的", "將進酒", "夜來香"])
        turned = self.core.view.piece(entry.id).voices[0].md5
        self.assertNotEqual(turned, voice.md5)
        self.core.undo()
        self.assertEqual((self.titles(), self.core.view.piece(entry.id).voices[0].md5), ([*RELEASED, "轉到一半的"], turned))
        self.core.undo()
        self.assertEqual(self.core.view.piece(entry.id).voices[0].md5, voice.md5)

    def test_the_other_catalog_gets_them_once_they_were_all_taken_back(self):
        self.use(self.choice)
        self.core.undo()
        self.use(self.other)
        self.assertEqual(self.titles(), ["將進酒", "夜來香"])
        self.assertEqual({title: self.contents()[title] for title in self.scores}, self.scores)
        self.use(self.choice)
        self.assertEqual((self.titles(), self.core.arrivals.waiting), (RELEASED, Counted()), "已經在另一個譜庫了")
        self.assertFalse(self.core.can_redo, "重做的話兩個譜庫都有")
        self.use(self.other)
        self.assertEqual((self.titles(), self.core.take_arrived()), (["將進酒", "夜來香"], None))

    def test_putting_them_back_with_redo_counts_like_any_other_way(self):
        """兩個譜庫都拿回去過，回第一個按重做：放在那裡了，第二個不會再放一份"""
        for found in (self.choice, self.other):
            self.use(found)
            self.core.undo()
            self.jobs.advance(60)
        self.use(self.choice)
        self.core.redo()
        self.jobs.advance(60)
        self.assertEqual(self.titles(), [*RELEASED, "將進酒", "夜來香"])
        self.use(self.other)
        self.core.bring_waiting()
        self.assertEqual(self.titles(), [])

    def test_it_tells_which_ones_are_still_on_google_after_they_were_taken_back(self):
        """拿回去了、刪除還沒送到 Google 的說得出是哪幾首；還沒傳上去就拿回去的沒有留下什麼"""
        self.use(self.choice)
        self.assertEqual(self.core.still_on_google, ())
        self.core.undo()
        self.assertEqual(self.core.still_on_google, ("將進酒", "夜來香"))
        self.reopen()
        self.assertEqual((self.core.still_on_google, self.on_google()), ((), RELEASED))
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=10 ** 6)
        self.core.bring_waiting()
        self.core.undo()
        self.assertEqual(self.core.still_on_google, ())

    def test_the_other_catalog_gets_nothing_while_they_are_in_the_first(self):
        self.use(self.choice)
        for _time in range(2):
            self.use(self.other)
            self.assertEqual((self.titles(), self.core.arrivals.later, self.core.arrivals.waiting), ([], Counted(), Counted()))
            self.reopen()

    def test_the_other_catalog_says_where_they_are_and_can_have_them_too(self):
        """沒按復原就換過去：說得出放在哪一個；人說也放進這裡才放，兩邊各有一份，之後各管各的"""
        mine = self.import_later("望春風")
        self.use(self.choice)
        self.assertIsNone(self.catalogs.kept_in)
        self.use(self.other)
        self.assertEqual((self.titles(), self.catalogs.kept_in), ([], "華夏國樂社譜庫"))
        self.catalogs.bring_here_too()
        self.jobs.advance(60)
        self.assertIsNone(self.catalogs.kept_in)
        self.assertEqual(self.titles(), ["將進酒", "夜來香", "望春風"])
        self.assertEqual(self.on_google(), ["將進酒", "夜來香", "望春風"])
        self.core.undo()
        self.reopen()
        self.assertEqual((self.titles(), self.core.arrivals.waiting, self.catalogs.kept_in), ([], Counted(3, 0), None))
        self.core.bring_waiting()
        self.use(self.choice)
        self.assertEqual((self.titles(), self.catalogs.kept_in), ([*RELEASED, "將進酒", "夜來香"], None))
        self.assertEqual([twin.piece_id for twin in self.core.twins], [mine], "這裡的照樣等人選")

    def test_what_was_kept_for_two_catalogs_goes_once_both_are_done(self):
        """兩個譜庫都要的：兩邊都放好、滿 30 天才清掉來源"""
        self.use(self.choice)
        self.use(self.other)
        self.catalogs.bring_here_too()
        self.jobs.advance(60)
        self.core.undo()
        self.jobs.advance(60)
        self.use(self.choice)
        self.pass_days(40)
        self.assertTrue(os.path.isfile(os.path.join(self.local, "catalog.json")), "另一個還在等")
        self.use(self.other)
        self.core.bring_waiting()
        self.assertEqual(self.titles(), ["將進酒", "夜來香"])
        self.jobs.advance(60)
        self.pass_days(33)
        self.assertFalse(os.path.exists(self.local))
        for found, titles in ((self.choice, [*RELEASED, "將進酒", "夜來香"]), (self.other, ["將進酒", "夜來香"])):
            self.use(found)
            self.assertEqual((self.titles(), self.core.arrivals, self.catalogs.kept_in), (titles, Arrivals(), None))

    def import_later(self, title: str) -> str:
        """還沒接上譜庫時再匯入一首"""
        core, chosen = self.core, [entry.id for entry in self.core.view.pieces]
        self.assertEqual(self.catalogs.spreadsheet_id, "")
        self.import_piece(title)
        return next(entry.id for entry in core.view.pieces if entry.id not in chosen)

    def test_unsent_changes_are_still_there_after_changing_away_and_back(self):
        """離線改的、還沒送出的，換走再換回來都還在，連上就送"""
        self.use(self.choice)
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=10 ** 6)
        self.jobs.advance(1)
        self.core.set_info("b0000002", "", "", InfoField.NOTES, "下半年要演")
        self.import_piece("還沒送的")
        self.use(self.other)
        self.import_piece("在另一個譜庫的")
        self.use(self.choice)
        self.assertEqual(self.titles(), [*RELEASED, "將進酒", "夜來香", "還沒送的"])
        self.assertGreater(self.catalogs.status.unsent, 0)
        self.google.stop_failing()
        self.jobs.advance(120)
        self.assertEqual(self.on_google(), [*RELEASED, "將進酒", "夜來香", "還沒送的"])
        row = next(row for row in self.google.spreadsheets[self.released.spreadsheet].rows(SHEET_PIECES) if row[0] == "b0000002")
        self.assertIn("下半年要演", row)
        self.use(self.other)
        self.assertEqual(self.on_google(), ["在另一個譜庫的"])

    def test_losing_the_preferences_opens_the_catalog_they_went_into(self):
        """偏好設定不見了：不會又打開已經放過的那一份，在那裡改的都不算數"""
        self.use(self.choice)
        self.catalogs.close(1)
        os.remove(os.path.join(self.folder, "preferences.json"))
        self.open()
        self.assertEqual((self.catalogs.spreadsheet_id, self.titles()), (self.released.spreadsheet, [*RELEASED, "將進酒", "夜來香"]))

    def test_a_choice_that_cannot_be_remembered_does_not_bring_them_twice(self):
        self.files.block(os.path.join(self.folder, "preferences.json"))
        self.use(self.choice)
        self.assertEqual(self.titles(), [*RELEASED, "將進酒", "夜來香"])
        self.reopen()
        self.assertEqual(self.titles(), [*RELEASED, "將進酒", "夜來香"])


class TestHomeLost(ArrivalsTestCase):
    """記著放在哪個譜庫的那個檔（home.json）不見了、壞了、被別的程式佔用：看得出放過的不再放一份，看不出來的先不放"""

    def setUp(self):
        super().setUp()
        for title in ("將進酒", "夜來香"):
            self.import_piece(title)
        self.catalogs.sign_in()
        self.choice, self.other = self.found()[0], self.catalogs.create("第二個譜庫")
        self.home = os.path.join(self.local, "home.json")
        self.use(self.choice)

    def use(self, found) -> None:
        """換到這個譜庫，背後的事都做完"""
        self.catalogs.use(found)
        self.jobs.advance(60)

    def garble(self, path: str) -> None:
        """一份 JSON 壞了"""
        with open(path, "w", encoding="utf-8") as f:
            f.write("{")

    def content_of(self, found) -> str:
        """一個譜庫在這台電腦上的內容"""
        return os.path.join(self.folder, "catalogs", found.spreadsheet_id, "catalog.json")

    def test_the_catalog_itself_tells_they_are_there(self):
        """三種都一樣：換到另一個時不再放，說得出放在哪裡；回去打開之後又記好了"""
        for name, lose in (("壞了", lambda: self.garble(self.home)), ("不見", lambda: os.remove(self.home)), ("佔用", lambda: None)):
            for is_closed in (False, True):
                with self.subTest(how=name, is_closed=is_closed):
                    self.setUp()
                    if is_closed:
                        self.catalogs.close(1)
                    lose()
                    files = Locked(self.home) if name == "佔用" else FailingWrites()
                    if is_closed or name == "佔用":
                        self.reopen(files)
                    self.use(self.other)
                    self.assertEqual((self.titles(), self.catalogs.kept_in), ([], "華夏國樂社譜庫"))
                    self.reopen()
                    self.assertEqual((self.titles(), self.catalogs.kept_in), ([], "華夏國樂社譜庫"))
                    self.use(self.choice)
                    self.reopen()
                    self.assertEqual(self.titles(), [*RELEASED, "將進酒", "夜來香"])
                    self.assertEqual(LocalOnly(self.local, FileService()).homes[0], self.choice.spreadsheet_id)

    def test_one_that_is_only_locked_is_not_written_over(self):
        """佔用著的讀不到：不當成空的整份重寫，要放的這次不放、說得出來；兩個譜庫都要的那件事才不會忘掉"""
        self.use(self.other)
        self.catalogs.bring_here_too()
        self.jobs.advance(60)
        self.reopen(Locked(self.home))
        self.core.undo()
        with self.assertRaises(PermissionError):
            self.core.bring_waiting()
        self.assertEqual((self.titles(), self.core.arrivals.waiting), ([], Counted(2, 0)))
        self.assertIsInstance(self.core.arrivals.error, PermissionError)
        self.use(self.choice)
        self.reopen()
        note = LocalOnly(self.local, FileService())
        self.assertEqual(note.homes, (self.choice.spreadsheet_id, self.other.spreadsheet_id))

    def test_it_asks_when_nothing_can_tell(self):
        """那個檔壞了，原本的譜庫在這台電腦上的內容也讀不出來：先不放，人說了才放"""
        self.catalogs.close(1)
        self.garble(self.home)
        self.files = Locked(self.content_of(self.choice))
        preferences = PreferencesService(os.path.join(self.folder, "preferences.json"), FileService())
        preferences.load()
        preferences.set(CATALOG_SPREADSHEET_ID_KEY, self.other.spreadsheet_id)
        preferences.set(CATALOG_ROOT_FOLDER_ID_KEY, self.other.root_folder_id)
        preferences.save()
        self.open()
        self.jobs.advance(60)
        self.assertEqual((self.titles(), self.catalogs.kept_in, self.catalogs.is_unsure), ([], None, True))
        self.reopen(self.files)
        self.assertEqual((self.titles(), self.catalogs.is_unsure), ([], True), "沒有選之前都不放")
        self.catalogs.bring_here_too()
        self.jobs.advance(60)
        self.assertEqual((self.titles(), self.catalogs.is_unsure), (["將進酒", "夜來香"], False))
        self.reopen()
        self.assertEqual((self.titles(), self.catalogs.is_unsure), (["將進酒", "夜來香"], False))

    def test_the_source_is_still_cleared_in_the_end(self):
        """不見之後重新記好：都放好、滿 30 天一樣清掉"""
        self.catalogs.close(1)
        os.remove(self.home)
        self.reopen()
        self.pass_days(33)
        self.assertFalse(os.path.exists(self.local))


class TestTheSource(NamesakesTestCase):
    """來源那一份：壞掉的檔、什麼時候清掉"""

    def scores_in(self, folder: str) -> Dict[str, str]:
        """一份譜庫的每個譜檔：內容的 MD5 → 在哪裡"""
        return {
            os.path.splitext(name)[0]: os.path.join(parent, name) for parent, _inside, names in os.walk(os.path.join(folder, "files"))
            for name in names
        }

    def test_a_score_that_cannot_be_read_does_not_hold_up_the_others(self):
        """一份譜檔讀不到：那一首先不放、說得出是哪一首，其他的照樣放；讀得到了再放一次"""
        bad = self.import_files("將進酒", "01-將進酒-梆笛.pdf")
        md5 = self.core.view.piece(bad).voices[0].md5
        self.import_piece("夜來香")
        files = self.files
        self.reopen(Unreadable(self.scores_in(self.local)[md5]))
        self.use_released()
        self.assertEqual(self.titles(), [*RELEASED, "夜來香"])
        self.assertEqual((self.core.arrivals.unreadable, self.core.arrivals.error), (("將進酒",), None))
        self.reopen(files)
        self.assertEqual((self.titles(), self.core.arrivals.unreadable), ([*RELEASED, "夜來香", "將進酒"], ()))

    def test_one_that_could_not_be_read_waits_with_the_concert_that_was_taken_back(self):
        """讀不到的那一首排在拿回去的那一場裡：讀得到之後跟著那一場等，不會自己放進來又少了曲目單那一列"""
        bad, good = (self.import_files(title, f"01-{title}-梆笛.pdf") for title in ("將進酒", "夜來香"))
        concert = self.core.add_concert("夏季公演", "2027-07-17", "中山堂")
        self.core.add_to_program(concert, [(bad, ""), (good, "")])
        files = self.files
        self.reopen(Unreadable(self.scores_in(self.local)[self.core.view.piece(bad).voices[0].md5]))
        self.use_released()
        self.core.undo()
        self.reopen(files)
        self.assertEqual((self.titles(), self.core.arrivals.later, self.core.arrivals.waiting), (RELEASED, Counted(), Counted(2, 1)))
        self.core.bring_waiting()
        program = [row.title for item in self.core.view.concerts.concert(concert).items for row in item.rows]
        self.assertEqual((program, self.core.arrivals.waiting), (["將進酒", "夜來香"], Counted()))

    def test_a_damaged_or_lost_score_is_told_like_any_other(self):
        """壞掉、不見的那一份跟在原本那裡一樣：那一首照放，狀態說得出是哪一份"""
        piece = self.import_files("將進酒", "01-將進酒-梆笛.pdf", "02-將進酒-高胡.pdf")
        damaged, lost = (voice.md5 for voice in self.core.view.piece(piece).voices)
        scores = self.scores_in(self.local)
        with open(scores[damaged], "wb") as f:
            f.write(b"%PDF-1.4 half")
        os.remove(scores[lost])
        self.use_released()
        self.jobs.advance(120)
        self.assertEqual(self.titles(), [*RELEASED, "將進酒"])
        found = sorted((each.place.voice, each.why) for each in self.catalogs.status.not_sent)
        self.assertEqual(found, [("梆笛", Why.BROKEN), ("高胡", Why.BROKEN)], "本來就在這台電腦上，不是別台還沒傳上來的")
        with open(self.scores_in(self.local)[damaged], "rb") as f:
            left = f.read()
        self.pass_days(35)
        with open(self.scores_in(self.local)[damaged], "rb") as f:
            self.assertEqual(f.read(), left, "沒抄過來的還在用，來源過了 30 天也不清")

    def test_a_damaged_score_does_not_replace_a_good_one(self):
        """同名的選了用這台電腦的譜，其中一份卻壞了：譜庫裡好的那一份留著"""
        mine = self.add_mine()
        voices = {voice.name: voice.md5 for voice in self.core.view.piece(mine).voices}
        with open(self.scores_in(self.local)[voices["梆笛"]], "wb") as f:
            f.write(b"%PDF-1.4 half")
        self.use_released()
        before = {voice.name: voice.md5 for voice in self.theirs().voices}
        self.settle(Choice(way=Way.REPLACE, edition_id="e0000003"))
        now = {voice.name: voice.md5 for voice in self.theirs().voices}
        self.assertEqual(now, {**before, "曲笛": voices["曲笛"]})

    def test_it_is_cleared_a_month_after_everything_was_placed(self):
        self.import_piece("將進酒")
        self.use_released()
        self.pass_days(29)
        self.assertTrue(os.path.isfile(os.path.join(self.local, "catalog.json")))
        self.assertTrue(self.core.can_undo)
        self.pass_days(3)
        self.assertFalse(os.path.exists(self.local))
        self.assertFalse(self.core.can_undo, "拿回去就沒有地方放了")
        self.assertEqual(self.titles(), [*RELEASED, "將進酒"])
        self.reopen()
        self.assertEqual((self.titles(), len(self.contents()["將進酒"])), ([*RELEASED, "將進酒"], 1))

    def test_it_stays_until_everything_reached_google(self):
        """放進來之後一直離線：來源是 Google 以外的另一份，過了 30 天也不清；傳上去了才清"""
        self.import_piece("將進酒")
        self.use_released()
        self.core.undo()
        self.jobs.advance(60)
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=10 ** 6)
        self.core.bring_waiting()
        self.pass_days(40)
        self.assertTrue(os.path.isfile(os.path.join(self.local, "catalog.json")))
        self.google.stop_failing()
        self.reopen()
        self.assertEqual(self.on_google(), [*RELEASED, "將進酒"])
        self.pass_days(2)
        self.assertFalse(os.path.exists(self.local))

    def delete(self, title: str) -> None:
        """從譜庫刪掉一首，也傳到 Google 了"""
        self.core.remove_piece(next(entry.id for entry in self.core.view.pieces if entry.title == title))
        self.jobs.advance(60)

    def test_one_time_that_it_cannot_be_read_does_not_bring_everything_again(self):
        """放好滿 30 天了，有一次打開時來源的內容被別的程式佔用：不當成已經清掉，刪掉的不會之後又放回來"""
        for title in ("將進酒", "夜來香"):
            self.import_piece(title)
        self.use_released()
        self.delete("將進酒")
        content = os.path.join(self.local, "catalog.json")
        self.pass_days(28)
        for _day in range(4):
            self.catalogs.close(1)
            self.files = Locked(content)
            self.open(self.jobs.now() + timedelta(days=1))
            self.jobs.finish()
        self.assertEqual(self.catalogs.unreadable_source, content)
        self.files = FailingWrites()
        self.pass_days(3)
        self.assertEqual(self.titles(), [*RELEASED, "夜來香"])
        self.assertEqual(self.on_google(), [*RELEASED, "夜來香"])
        self.assertFalse(os.path.exists(self.local), "讀得到了才清掉")

    def damage_the_catalog(self) -> None:
        """譜庫在這台電腦上的內容壞了；之後打開時改名留著、從 Google 重讀"""
        self.catalogs.close(1)
        with open(os.path.join(self.folder, "catalogs", self.catalogs.spreadsheet_id, "catalog.json"), "w", encoding="utf-8") as f:
            f.write("{")

    def test_it_knows_what_was_placed_after_the_catalog_on_this_computer_was_damaged(self):
        """重讀之後，刪掉的不會又放進來、問過的不再問；拿回去的還是等人"""
        for title in ("將進酒", "夜來香"):
            self.import_piece(title)
        mine = self.add_mine()
        self.use_released()
        self.settle(Choice(way=Way.EDITION, name="大字版", old_name="手抄本"))
        self.delete("將進酒")
        before = self.titles()
        self.damage_the_catalog()
        self.reopen()
        self.assertEqual((self.titles(), self.core.twins, self.core.arrivals), (before, (), Arrivals()))
        self.assertEqual(self.on_google(), before)
        self.assertNotIn(mine, self.rows_of(SHEET_PIECES))

    def test_what_had_not_reached_google_is_placed_again_after_the_damage(self):
        """放進來了、還沒傳到 Google 就壞了：重讀之後沒有的再放一次，換到別的譜庫也不會少"""
        self.import_piece("將進酒")
        self.catalogs.sign_in()
        self.catalogs.use(self.found()[0])
        while "將進酒" not in self.titles():
            self.jobs.step()
        self.damage_the_catalog()
        self.reopen()
        self.assertEqual(self.on_google(), [*RELEASED, "將進酒"])

    def test_it_stays_as_long_as_something_is_not_placed(self):
        self.add_mine()
        self.use_released()
        self.pass_days(90)
        self.assertEqual(len(self.core.twins), 1)
        self.settle(Choice(way=Way.NAMESAKE), composer="某人")
        self.pass_days(29)
        self.core.undo()
        self.pass_days(90)
        self.assertEqual(len(self.core.twins), 1, "又拿回去的，再問一次")

    def test_a_source_that_cannot_be_read_is_left_alone(self):
        """還有要問的，那一份卻讀不懂了：不動它、說得出在哪裡，選了的譜庫照常用"""
        self.add_mine()
        self.use_released()
        self.catalogs.close(1)
        path = os.path.join(self.local, "catalog.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write("{")
        before = self.everything_in(self.local)
        self.reopen()
        self.assertEqual((self.titles(), self.core.twins), (RELEASED, ()))
        self.assertEqual(self.catalogs.unreadable_source, path)
        self.assertEqual(self.everything_in(self.local), before)


class TwoComputersTestCase(NamesakesTestCase):
    """那個譜庫，另一台電腦已經在用"""

    def setUp(self):
        super().setUp()
        there = PreferencesService(os.path.join(self.folder, "那一台.json"))
        self.there = Catalogs(
            os.path.join(self.folder, "那一台"), FileService(), there, LOCALE_ZH_TW, self.account.sign_in_with(there), self.jobs,
            device="那一台",
        )
        self.there.sign_in()
        found = []
        self.there.find(found.append)
        self.there.use(found[0])
        self.jobs.advance(60)

    def import_there(self, title: str) -> str:
        """在那一台匯入一首"""
        folder = score_folder(os.path.join(self.folder, "使用者的檔案"), f"那一台的{title}", f"01-{title}-梆笛.pdf")
        return self.there.core.import_piece(read_as_one(self.there.core, [folder]).chosen())

    def add_two_in_a_concert(self) -> Tuple[str, List[str]]:
        """沒登入時整理了兩首，排進一場，都填了這場人數、借出過

        Returns:
            （哪一場，兩首的編號）
        """
        pieces = [self.import_files(title, f"01-{title}-梆笛.pdf") for title in ("將進酒", "夜來香")]
        concert = self.core.add_concert("夏季公演", "2027-07-17", "中山堂")
        for piece_id, row in zip(pieces, self.core.add_to_program(concert, [(piece_id, "") for piece_id in pieces])):
            piece = self.core.view.piece(piece_id)
            self.core.lend(piece_id, piece.edition_id, f"借{piece.title}", "2026-09-03", "1 份")
            self.core.set_stage_headcount(row, piece.voices[0].part_id, Headcount(3))
        return concert, pieces

    def along(self, core: CatalogCore, concert_id: str) -> Tuple[list, List[str], int]:
        """跟著曲目走的：（曲目單，借給過誰，填了幾個這場人數）"""
        rows = core.view.rows
        program = [row.title for item in core.view.concerts.concert(concert_id).items for row in item.rows]
        return program, sorted(row["borrower"] for row in rows[SHEET_LOANS].values()), len(rows[SHEET_CONCERT_HEADCOUNTS])

    def meet(self) -> None:
        """兩台都讀、都送完"""
        for _time in range(3):
            for core in (self.there.core, self.core):
                core.start()
                self.jobs.advance(60)


class TestDamagedWhileAsking(TwoComputersTestCase):
    """還有要人選的，譜庫在這台電腦上的內容就壞了"""

    def test_what_is_not_on_google_yet_is_placed_again(self):
        """那台剛好把併進去的那個版本刪了、還沒選：沒有送到 Google 的那一首不算放好，重讀之後再問一次，不會就這樣少了"""
        mine = self.add_mine()
        self.use_released()
        self.meet()
        self.there.core.add_voice("b0000002", "", "笙")
        self.there.core.remove_piece("b0000002")
        self.settle(Choice(way=Way.EDITION, name="大字版", old_name="手抄本"))
        self.meet()
        self.assertTrue(self.core.elsewhere.to_choose or self.there.core.elsewhere.to_choose)
        self.assertEqual(LocalOnly(self.local, FileService()).brought_to(self.catalogs.spreadsheet_id).get(mine), "")
        self.catalogs.close(1)
        with open(os.path.join(self.folder, "catalogs", self.catalogs.spreadsheet_id, "catalog.json"), "w", encoding="utf-8") as f:
            f.write("{")
        self.reopen()
        waiting = self.core.arrivals
        self.assertEqual(len(waiting.asked) + waiting.waiting.pieces, 1, "還等著放")

    def test_what_was_half_taken_back_is_not_called_placed(self):
        """拿回去的時候那台剛好改了那一場：曲目已經從 Google 拿掉、那一場還在問。壞了重讀之後還等著放，不會說放好了卻沒有"""
        concert, _pieces = self.add_two_in_a_concert()
        self.use_released()
        self.meet()
        self.there.core.set_concert(concert, venue="那台改的")
        self.there.core.send_now()
        self.jobs.advance(0)
        self.core.undo()
        self.meet()
        self.assertTrue(self.core.elsewhere.to_choose)
        self.assertEqual((self.titles(), self.on_google()), (RELEASED, RELEASED))
        self.catalogs.close(1)
        with open(os.path.join(self.folder, "catalogs", self.catalogs.spreadsheet_id, "catalog.json"), "w", encoding="utf-8") as f:
            f.write("{")
        self.reopen()
        self.assertEqual((self.titles(), self.core.arrivals.waiting.pieces), (RELEASED, 2))
        self.core.bring_waiting()
        self.assertEqual(self.along(self.core, concert), (["將進酒", "夜來香"], ["借夜來香", "借將進酒"], 2))


class TestTwoComputers(TwoComputersTestCase):
    """同一時間另一台電腦也在改那個譜庫"""

    def test_a_piece_added_there_in_the_meantime_is_asked_about(self):
        """這台讀過之後、送出之前，那台加了同名的：照兩台都加了的問，兩首都還在"""
        self.import_piece("將進酒")
        self.catalogs.sign_in()
        self.catalogs.use(self.found()[0])
        self.jobs.step()  # 讀好了，還沒送
        theirs = self.import_there("將進酒")
        self.there.core.send_now()
        self.jobs.advance(0)
        self.meet()
        twin, = self.core.twins
        self.assertFalse(twin.is_arriving)
        self.assertEqual(self.titles().count("將進酒"), 2)
        self.settle(Choice(way=Way.KEEP, edition_id=self.core.view.piece(theirs).edition_id))
        self.meet()
        for core in (self.core, self.there.core):
            self.assertEqual([entry.title for entry in core.view.pieces].count("將進酒"), 1)

    def test_both_bring_the_same_pieces(self):
        """兩台都有沒登入時整理的同一首：先放的那一台不問，後來的問過才放"""
        self.import_there("將進酒")
        self.jobs.advance(60)
        mine = self.import_files("將進酒", "01-將進酒-二胡.pdf")
        self.use_released()
        self.assertEqual([each.piece_id for each in self.core.twins], [mine])
        self.assertEqual(self.titles().count("將進酒"), 1)

    def test_the_piece_asked_about_is_deleted_there(self):
        mine = self.add_mine()
        self.use_released()
        self.there.core.remove_piece("b0000002")
        self.meet()
        self.assertEqual((self.core.twins, self.core.arrivals.waiting), ((), Counted(1, 0)))
        self.core.bring_waiting()
        self.meet()
        self.assertEqual(self.there.core.view.piece(mine).title, "望春風")

    def test_undoing_leaves_what_the_other_one_already_worked_on(self):
        """放進來之後那台填了備註：復原時那一首留著，不再算沒放，也不會又多一首"""
        self.import_piece("將進酒")
        self.import_piece("夜來香")
        self.use_released()
        self.meet()
        piece = next(entry.id for entry in self.there.core.view.pieces if entry.title == "將進酒")
        self.there.core.set_info(piece, "", "", InfoField.NOTES, "那台寫的")
        self.meet()
        self.core.undo()
        self.assertEqual((self.titles(), self.core.arrivals.waiting), ([*RELEASED, "將進酒"], Counted(1, 0)))
        self.core.bring_waiting()
        self.meet()
        for core in (self.core, self.there.core):
            self.assertEqual(sorted(entry.title for entry in core.view.pieces), sorted([*RELEASED, "將進酒", "夜來香"]))

    def test_a_piece_that_stays_keeps_its_loans_its_place_and_its_headcounts(self):
        """那台改過、復原時留著的那一首：外借、曲目單那一列與這場人數也留著；拿回去的另一首再放一次之後都齊"""
        concert, pieces = self.add_two_in_a_concert()
        whole = ["將進酒", "夜來香"], ["借夜來香", "借將進酒"], 2
        self.use_released()
        self.meet()
        self.there.core.set_info(pieces[0], "", "", InfoField.NOTES, "那台寫的")
        self.meet()
        self.assertEqual(self.core.undo().skipped, 1)
        self.assertEqual(self.core.arrivals.waiting, Counted(1, 0), "那一場還有將進酒，也留著")
        for core in (self.core, self.there.core):
            self.meet()
            self.assertEqual(self.along(core, concert), (["將進酒"], ["借將進酒"], 1))
        for again in (self.core.redo, self.core.undo, self.core.bring_waiting):
            again()
        self.meet()
        self.assertEqual(self.core.arrivals.waiting, Counted())
        for core in (self.core, self.there.core):
            self.assertEqual(self.along(core, concert), whole)

    def test_one_the_other_one_kept_is_not_put_into_a_second_catalog(self):
        """這台拿回去時那台剛好改過、選了留著：那一首還在這個譜庫，換到別的不會又放一份，少的外借與曲目單也補得回來"""
        other = self.catalogs.create("第二個譜庫") if self.catalogs.signed_in else None
        concert, pieces = self.add_two_in_a_concert()
        self.use_released()
        self.meet()
        self.there.core.set_info(pieces[0], "", "", InfoField.NOTES, "那台寫的")
        self.core.undo()
        self.jobs.advance(0)
        self.core.send_now()
        self.meet()
        for core in (self.core, self.there.core):
            for item in core.elsewhere.to_choose:
                number = next(number for number, each in enumerate(item.options) if each.value.key != "elsewhere.is_deleted")
                core.choose(item, number)
        self.meet()
        self.assertEqual(self.titles(), [*RELEASED, "將進酒"])
        home = self.found()[0]
        self.catalogs.use(other or self.catalogs.create("第二個譜庫"))
        self.jobs.advance(60)
        self.assertEqual(self.titles(), [])
        self.catalogs.use(home)
        self.jobs.advance(60)
        self.core.bring_waiting()
        self.meet()
        self.assertEqual(self.along(self.core, concert), (["將進酒", "夜來香"], ["借夜來香", "借將進酒"], 2))


if __name__ == "__main__":
    unittest.main()
