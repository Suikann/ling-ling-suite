# -*- coding: utf-8 -*-
"""
清譜檔：只清沒有任何地方用到的，讀不懂譜庫時一個都不清

每一個可能提到譜檔的地方各試一次。CatalogState 多了一欄時 test_every_place_is_tried 會擋下，要決定它提不提得到譜檔。
"""
import json
import os
import sys
import unittest
from dataclasses import fields, replace
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.catalog_conflicts import Conflict
from core.catalog_constants import KEPT_DAYS, SHEET_HEADERS, SHEET_PARTS
from core.catalog_cuts import Cut
from core.catalog_state import FORMAT, CatalogState, packed, unpacked
from core.catalog_steps import STEPS_KEPT, RowChange, Spot, Step
from core.catalog_taken import Taken
from core.catalog_thrown import Thrown
from core.catalog_trouble import TroubleKind
from core.cutting import Cutting
from core.locale import LOCALE_ZH_TW
from services.catalog_core import CatalogCore
from services.file_service import FileService
from services.local_catalog import LocalCatalog
from tests.catalog_core_case import CoreTestCase
from tests.failing_writes import CrashingWrites, Crash, FailingWrites
from tests.synthetic_pdfs import file_digest, numbered_pdf
from tests.test_catalog_thrown import ThrownCase

NOW = datetime(2026, 12, 27, 9, 0, tzinfo=timezone(timedelta(hours=8)))


def part(md5: str) -> dict:
    """一列分譜"""
    return {**dict.fromkeys(SHEET_HEADERS[SHEET_PARTS], ""), "id": "aaaaaaaaaaaaaaaa", "md5": md5}


def step(md5: str, is_before: bool) -> Step:
    """刪掉或加上一列分譜的一步"""
    sides = (part(md5), None) if is_before else (None, part(md5))
    return Step(Spot(), (RowChange(SHEET_PARTS, "aaaaaaaaaaaaaaaa", *sides),))


def thrown(md5: str, at: datetime) -> Thrown:
    """刪掉的一個聲部"""
    return Thrown("m", at.isoformat(), SHEET_PARTS, "aaaaaaaaaaaaaaaa", step(md5, True))


def cut_of(source: str, result: str, at: datetime) -> Cut:
    """把 source 切過一次，那個聲部得到 result"""
    return Cut(source, "e1", "", at.isoformat(), Cutting.whole(2), ("t1",), {"t1": result})


# CatalogState 的每一欄 → 提到一份譜的幾種寫法
MENTIONS = {
    "rows": [lambda state, md5: replace(state, rows={**state.rows, SHEET_PARTS: {"aaaaaaaaaaaaaaaa": part(md5)}})],
    "steps": [
        lambda state, md5: replace(state, steps=(step(md5, True),)), lambda state, md5: replace(state, steps=(step(md5, False),)),
    ],
    "undone": [
        lambda state, md5: replace(state, undone=(step(md5, True),)), lambda state, md5: replace(state, undone=(step(md5, False),)),
    ],
    "thrown": [lambda state, md5: replace(state, thrown=(thrown(md5, NOW - timedelta(days=KEPT_DAYS - 1)),))],
    # 切過的合併譜：之後改切法、從切出來的哪一份再切都要它
    "cuts": [
        lambda state, md5: replace(state, cuts=(cut_of(md5, "", NOW - timedelta(days=KEPT_DAYS - 1)),)),
        lambda state, md5: replace(state, cuts=(cut_of("", md5, NOW - timedelta(days=KEPT_DAYS - 1)),)),
    ],
    "conflicts": [lambda state, md5: replace(state, conflicts=(
        Conflict(SHEET_PARTS, ("aaaaaaaaaaaaaaaa",), ("md5",), (), {SHEET_PARTS: {"aaaaaaaaaaaaaaaa": part(md5)}}),
    ))],
    # 在試算表上改的、別台電腦改的：後面那種只記到關掉為止，不存下來
    "taken": [
        lambda state, md5: replace(state, taken=Taken(on_sheet=step(md5, True))),
        lambda state, md5: replace(state, taken=Taken(on_computer=step(md5, True))),
    ],
    "sent": [lambda state, md5: replace(state, sent={SHEET_PARTS: {"aaaaaaaaaaaaaaaa": {"md5": md5}}})],
    "known_on_drive": [lambda state, md5: replace(state, known_on_drive={"aaaaaaaaaaaaaaaa": [md5]})],
}
# 裡面不會有譜檔的
OTHERS = {
    "cleaned", "ages", "locale", "name", "base", "uploads", "folders", "drive_bin", "seen", "tabs", "discarded", "left_on_drive", "named", "renaming",
    "waiting", "twins", "passed", "publishing", "brought",
}


class TestCleaning(CoreTestCase):
    """打開譜庫時清掉用不到的"""

    def setUp(self):
        super().setUp()
        self.store = LocalCatalog(self.catalog, FileService())

    def kept(self, name: str) -> str:
        """放一份譜進這台電腦的譜庫，還沒有任何地方提到"""
        return self.store.keep(numbered_pdf(os.path.join(self.outside, f"{name}.pdf"), name)).md5

    def opened(self, now: datetime = NOW, files=None) -> CatalogCore:
        """打開譜庫，那時是 now"""
        return CatalogCore(self.catalog, files or FileService(), LOCALE_ZH_TW, now=lambda: now)

    def is_here(self, md5: str) -> bool:
        """那份譜還在不在這台電腦上"""
        return LocalCatalog(self.catalog, FileService()).score_path(md5) != ""

    def test_what_nothing_mentions_is_cleaned(self):
        loose = self.kept("loose")
        self.store.save(CatalogState.empty(LOCALE_ZH_TW))
        self.opened()
        self.assertFalse(self.is_here(loose))

    def test_every_place_is_tried(self):
        self.assertEqual({each.name for each in fields(CatalogState)}, {*MENTIONS, *OTHERS})

    def test_anything_mentioned_anywhere_stays(self):
        for name, ways in MENTIONS.items():
            for number, mention in enumerate(ways):
                with self.subTest(name=name, number=number):
                    used, loose = self.kept(f"{name}{number}"), self.kept("loose")
                    state = mention(CatalogState.empty(LOCALE_ZH_TW), used)
                    self.store.save(state)
                    self.store.clean(state, None)  # 開著的時候
                    self.assertEqual((self.is_here(used), self.is_here(loose)), (True, False))
                    if unpacked(packed(state)) == state:
                        self.opened()
                        self.assertTrue(self.is_here(used), "關掉再開")

    def test_what_google_had_at_the_last_sync_stays(self):
        used, loose = self.kept("used"), self.kept("loose")
        empty = CatalogState.empty(LOCALE_ZH_TW)
        self.store.save_read(empty, {**empty.rows, SHEET_PARTS: {"aaaaaaaaaaaaaaaa": part(used)}})
        self.opened()
        self.assertEqual((self.is_here(used), self.is_here(loose)), (True, False))

    def test_nothing_is_cleaned_when_the_last_sync_cannot_be_read(self):
        loose = self.kept("loose")
        empty = CatalogState.empty(LOCALE_ZH_TW)
        base = self.store.save_read(empty, empty.rows).base
        with open(os.path.join(self.catalog, base), "w", encoding="utf-8") as f:
            f.write("{")
        self.opened()
        self.assertTrue(self.is_here(loose))

    def test_nothing_is_cleaned_when_the_catalog_cannot_be_understood(self):
        content = os.path.join(self.catalog, "catalog.json")
        newer = json.dumps({**packed(CatalogState.empty(LOCALE_ZH_TW)), "format": FORMAT + 1})
        for text, trouble in ((None, None), ("{", TroubleKind.SET_ASIDE), (newer, TroubleKind.NEWER)):
            with self.subTest(trouble=trouble):
                self.setUp()
                content, loose = os.path.join(self.catalog, "catalog.json"), self.kept("loose")
                if text is not None:
                    with open(content, "w", encoding="utf-8") as f:
                        f.write(text)
                core = self.opened()
                self.assertEqual(core.trouble and core.trouble.kind, trouble)
                self.assertTrue(self.is_here(loose))

    def test_nothing_is_cleaned_while_the_one_that_was_not_understood_is_kept(self):
        """讀不懂的改名留著，之後又寫了新的：救得回來之前，它提到的譜都要在"""
        loose = self.kept("loose")
        with open(os.path.join(self.catalog, "catalog.json"), "w", encoding="utf-8") as f:
            f.write("{")
        self.import_into(self.opened(), self.folder("望春風", "01-望春風-梆笛.pdf"))
        self.assertIsNone(self.opened().trouble)
        self.opened(NOW + timedelta(days=400))
        self.assertTrue(self.is_here(loose))

    def test_what_an_import_left_behind_when_it_crashed(self):
        self.import_into(self.opened(), self.folder("望春風", "01-望春風-梆笛.pdf"))
        folder, cleaned = self.folder("將軍令", "01-將軍令-梆笛.pdf", "02-將軍令-二胡.pdf"), 0
        for number in range(1, 30):
            core = self.opened(files=CrashingWrites(number))
            try:
                self.import_into(core, folder)
            except Crash:
                left = self.scores()
                if len(self.opened().view.pieces) == 2:  # 寫好了才當掉
                    break
                self.assertEqual(len(self.scores()), 1)
                cleaned += len(left) > 1
                continue
            break
        self.assertGreater(cleaned, 1)
        self.assertEqual(len(self.scores()), 3)

    def scores(self) -> list:
        """這台電腦上的每一份譜檔"""
        return [name for _folder, _folders, names in os.walk(os.path.join(self.catalog, "files")) for name in names]

    def test_nothing_is_cleaned_while_an_import_is_going_on(self):
        """抄進來了、還沒寫進譜庫時，另一個執行緒改了別的，剛好也到了該清的時候"""
        now = [NOW]
        core = CatalogCore(self.catalog, FileService(), LOCALE_ZH_TW, now=lambda: now[0])
        piece_id = self.import_into(core, self.folder("望春風", "01-望春風-梆笛.pdf"))
        voice, keep = core.view.piece(piece_id).voices[0].part_id, core._store.keep

        def keep_and_rename(path):
            """抄一份，再改一個名稱"""
            kept = keep(path)
            now[0] += timedelta(days=2)
            core.rename_voice(voice, f"聲部 {now[0].day}")
            return kept
        core._store.keep = keep_and_rename
        piece = self.imported(core, self.folder("將軍令", "01-將軍令-梆笛.pdf", "02-將軍令-二胡.pdf"))
        self.assertTrue(all(core.score_path(each.md5) for each in piece.voices))

    def test_it_is_cleaned_after_thirty_days(self):
        for days, is_here in ((KEPT_DAYS - 1, True), (KEPT_DAYS, False)):
            with self.subTest(days=days):
                self.setUp()
                old = self.kept("old")
                self.store.save(replace(CatalogState.empty(LOCALE_ZH_TW), thrown=(thrown(old, NOW),)))
                for day in (10, 20, days):
                    self.assertTrue(self.is_here(old))
                    self.opened(NOW + timedelta(days=day))
                self.assertEqual(self.is_here(old), is_here)

    def test_a_catalog_open_for_weeks_is_cleaned_too(self):
        now = [NOW]
        old = self.kept("old")
        self.store.save(replace(CatalogState.empty(LOCALE_ZH_TW), thrown=(thrown(old, NOW),)))
        core = CatalogCore(self.catalog, FileService(), LOCALE_ZH_TW, now=lambda: now[0])
        for _week in range(4):
            now[0] += timedelta(days=7)
            core.look_if_due()  # 切回視窗，什麼都沒改
        now[0] += timedelta(days=2)
        self.import_into(core, self.folder("望春風", "01-望春風-梆笛.pdf"))
        self.assertTrue(self.is_here(old), "正在匯入時不清")
        core.add_voice(core.view.pieces[0].id, "", "二胡")
        self.assertFalse(self.is_here(old))

    def test_nothing_is_cleaned_when_the_catalog_cannot_be_written(self):
        old = self.kept("old")
        self.store.save(replace(CatalogState.empty(LOCALE_ZH_TW), thrown=(thrown(old, NOW),)))
        self.opened(NOW + timedelta(days=KEPT_DAYS))
        self.opened(NOW + timedelta(days=KEPT_DAYS + 1), FailingWrites(os.path.join(self.catalog, "catalog.json")))
        self.assertTrue(self.is_here(old))

    def test_the_user_files_are_never_touched(self):
        folder = self.folder("望春風", "00-望春風-總譜.pdf", "01-望春風-梆笛.pdf")
        paths = [os.path.join(folder, name) for name in sorted(os.listdir(folder))]
        paths.append(numbered_pdf(os.path.join(self.outside, "new.pdf"), "new"))
        for path in paths:
            os.utime(path, (1_600_000_000, 1_600_000_000))
        before = [(file_digest(path), os.stat(path).st_mtime_ns) for path in paths]
        core = self.opened()
        piece = self.imported(core, folder)
        core.put_score(piece.id, "", piece.voices[0].part_id, paths[-1])
        core.drop_score(piece.score.part_id)
        core.remove_piece(piece.id)
        for days in (0, 1):
            self.opened(NOW + timedelta(days=KEPT_DAYS * 2 + days))
        self.assertEqual([(file_digest(path), os.stat(path).st_mtime_ns) for path in paths], before)


class ClockCase(ThrownCase, CoreTestCase):
    """調得動時鐘的譜庫：「將進酒」"""

    def setUp(self):
        super().setUp()
        self.now = [NOW]
        self.core = self.opened()
        self.piece = self.piece_in(self.core)
        self.md5 = self.piece.voices[0].md5

    def opened(self) -> CatalogCore:
        """關掉再開"""
        return CatalogCore(self.catalog, FileService(), LOCALE_ZH_TW, now=lambda: self.now[0])


class TestGoneAgain(ClockCase):
    """復原、重做又不見了的：30 天從這一次重新算"""

    def assert_kept_for_thirty_days(self, name: str):
        """從現在起 30 天都列得出來、拿得回來"""
        self.assertEqual([entry.name for entry in self.core.thrown], [name])
        gone = self.now[0]
        for days in (1, 14, 28, KEPT_DAYS - 1):
            self.now[0] = gone + timedelta(days=days)
            self.core = self.opened()
            self.assertEqual([entry.name for entry in self.core.thrown], [name], days)
        self.now[0] = gone + timedelta(days=KEPT_DAYS)
        self.core = self.opened()
        self.assertEqual(self.core.thrown, ())

    def test_redoing_a_deletion_later(self):
        for days in (KEPT_DAYS - 1, KEPT_DAYS + 5):
            with self.subTest(days=days):
                self.setUp()
                self.core.remove_voice(self.piece.voices[0].part_id)
                self.core.undo()
                self.now[0] += timedelta(days=days)
                self.core = self.opened()
                self.core.redo()
                self.assert_kept_for_thirty_days("梆笛")

    def test_undoing_the_taking_back(self):
        """刪掉、29 天後拿回來，過幾天、過很久又復原"""
        for days in (3, KEPT_DAYS + 5):
            with self.subTest(days=days):
                self.setUp()
                self.core.remove_piece(self.piece.id)
                self.now[0] += timedelta(days=KEPT_DAYS - 1)
                self.core.take_back(self.core.thrown[0].mark)
                for _time in range(2):
                    self.now[0] += timedelta(days=days / 2)
                    self.core = self.opened()
                self.core.undo()
                self.assert_kept_for_thirty_days("將進酒")

    def test_undoing_an_import_or_a_new_score_is_not_deleting(self):
        self.core.put_score(self.piece.id, "", self.piece.voices[0].part_id, self.new_score())
        while self.core.can_undo:
            self.core.undo()
        self.assertEqual((self.core.view.pieces, self.core.thrown), ((), ()))
        while self.core.can_redo:
            self.core.redo()
        self.assertEqual([(entry.name, entry.is_replaced) for entry in self.core.thrown], [("梆笛", True)])


class TestOneStep(ClockCase):
    """一次做好幾件（匯入幾十首）的中間"""

    def test_what_can_be_redone_afterwards_is_not_cleaned(self):
        """復原掉一份譜，一次做好幾件、最後等於沒有改：還可以重做，內容不能在中間清掉"""
        self.core = self.opened()  # 剛開的譜庫第一次不清
        voice = self.core.add_voice(self.piece.id, "", "中胡")
        self.core.put_score(self.piece.id, "", voice, self.new_score())
        new = self.core.view.piece(self.piece.id).voices[-1].md5
        self.core.undo()
        with self.core.one_step():
            self.core.rename_voice(voice, "大胡")
            self.now[0] += timedelta(days=1, minutes=1)
            self.core.rename_voice(voice, "低胡")  # 剛好到了一天清一次的時候
            self.core.rename_voice(voice, "中胡")
        self.assertTrue(self.core.can_redo)
        self.core.redo()
        self.assertEqual(self.core.view.piece(self.piece.id).voices[-1].md5, new)
        self.assertTrue(self.core.score_path(new))


class TestWrongClock(ClockCase):
    """電腦的時鐘錯了一陣子：剛刪的不能清掉"""

    def remove_and_forget_steps(self):
        """刪掉一個聲部的譜，再做到復原的紀錄裡也沒有它：只剩「刪掉的」提到"""
        self.core.drop_score(self.piece.voices[0].part_id)
        for number in range(STEPS_KEPT + 1):
            self.core.rename_voice(self.piece.voices[1].part_id, f"聲部 {number % 7}")

    def assert_still_there(self):
        """這時候與隔天打開都列得出來，內容也在，拿得回來"""
        for days in (0, 1.1):
            self.now[0] += timedelta(days=days)
            self.core = self.opened()
            self.assertEqual((len(self.core.thrown), bool(self.core.score_path(self.md5))), (1, True), days)
        self.core.take_back(self.core.thrown[0].mark)
        self.assertTrue(self.core.score_path(self.md5))
        self.assertEqual(self.core.view.piece(self.piece.id).voices[0].md5, self.md5)

    def test_a_year_ahead_for_a_while(self):
        """快了一年時打開過、改過東西，調回來"""
        self.remove_and_forget_steps()
        self.now[0] = NOW + timedelta(days=365)
        for number in range(3):
            self.core = self.opened()
            self.core.add_voice(self.piece.id, "", f"加的{number}")
            self.now[0] += timedelta(minutes=5)
        self.now[0] = NOW + timedelta(minutes=30)
        self.assert_still_there()

    def test_a_year_ahead_for_days(self):
        """快了一年，隔天以上又開了一次，改過東西，才調回來"""
        self.remove_and_forget_steps()
        for days in (365, 366.1, 367.5):
            self.now[0] = NOW + timedelta(days=days)
            self.core = self.opened()
            self.core.add_voice(self.piece.id, "", f"加的{days}")
        self.now[0] = NOW + timedelta(days=3)
        self.assert_still_there()

    def test_a_year_behind_when_deleting(self):
        """慢了一年時刪的，調回來"""
        self.now[0] = NOW - timedelta(days=365)
        self.core = self.opened()
        self.remove_and_forget_steps()
        self.now[0] = NOW
        self.assert_still_there()

    def test_wrong_every_time_it_starts(self):
        """主機板的電池沒電：每次開機都從很久以前開始，過一會兒才對好"""
        self.remove_and_forget_steps()
        for days in range(20):
            for now in (NOW - timedelta(days=2000), NOW + timedelta(days=days)):
                self.now[0] = now
                self.opened()
        self.assert_still_there()

    def test_a_month_ahead_is_not_thirty_days(self):
        self.remove_and_forget_steps()
        self.now[0] = NOW + timedelta(days=KEPT_DAYS + 1)
        self.opened()
        self.now[0] = NOW
        self.assert_still_there()

    def test_going_back_again_still_cleans_later(self):
        """調回來之後照樣清得掉，不會一直留著"""
        self.remove_and_forget_steps()
        self.now[0] = NOW + timedelta(days=365)
        self.opened()
        for days in (1, 14, 28, KEPT_DAYS, KEPT_DAYS + 1):
            self.now[0] = NOW + timedelta(days=days)
            self.core = self.opened()
            self.assertEqual((bool(self.core.score_path(self.md5)), bool(self.core.thrown)), (days <= KEPT_DAYS,) * 2, days)

    def test_someone_who_rarely_opens_it_is_cleaned_too(self):
        """兩週、一個月開一次的"""
        for every, times in ((14, 3), (KEPT_DAYS, 3)):
            with self.subTest(every=every):
                self.setUp()
                self.remove_and_forget_steps()
                for number in range(1, times + 1):
                    self.now[0] = NOW + timedelta(days=every * number)
                    self.core = self.opened()
                    self.assertEqual(bool(self.core.score_path(self.md5)), number < times, number)


if __name__ == "__main__":
    unittest.main()
