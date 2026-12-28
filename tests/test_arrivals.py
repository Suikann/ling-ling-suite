# -*- coding: utf-8 -*-
"""
沒登入時整理的曲目，接上譜庫之後併進去：不會少一首也不會多一首，同名的問過才動，來源那一份在都放好之前一直都在
"""
import itertools
import os
import sys
import unittest
from typing import Callable, Dict, List, Mapping

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import SHEET_PIECES
from core.catalog_errors import CatalogErrorKind
from core.catalog_import import PieceExists, Placed
from core.catalog_namesakes import Asks, Choice, Lacks, Way
from core.catalog_status import StatusKind
from core.catalog_view import PieceView
from core.constants import LOCALE_ZH_TW
from core.piece_info import InfoField
from core.voice_edits import NotThere
from services.catalog_arrivals import Counted
from services.catalog_core import CatalogCore
from services.catalogs import Catalogs
from services.file_service import FileService
from services.preferences_service import PreferencesService
from tests.catalog_core_case import read_as_one, score_folder
from tests.failing_writes import Crash, CrashingWrites, FailingWrites, FullDisk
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
        self.assertEqual((arrived.count, arrived.turns), (Counted(2, 0), self.core.turns))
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
        self.assertEqual((arrived.count, arrived.turns), (Counted(1, 0), None), "什麼都沒改，沒有東西好復原")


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


if __name__ == "__main__":
    unittest.main()
