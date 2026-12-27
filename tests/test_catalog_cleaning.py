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
from core.catalog_constants import SHEET_HEADERS, SHEET_PARTS
from core.catalog_cuts import CUT_DAYS, Cut
from core.catalog_state import FORMAT, CatalogState, packed, unpacked
from core.catalog_steps import RowChange, Spot, Step
from core.catalog_taken import Taken
from core.catalog_thrown import KEPT_DAYS, Thrown
from core.catalog_trouble import TroubleKind
from core.cutting import Cutting
from core.locale import LOCALE_ZH_TW
from services.catalog_core import CatalogCore
from services.file_service import FileService
from services.local_catalog import LocalCatalog
from tests.catalog_core_case import CoreTestCase
from tests.failing_writes import CrashingWrites, Crash, FailingWrites
from tests.synthetic_pdfs import file_digest, numbered_pdf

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
        lambda state, md5: replace(state, cuts=(cut_of(md5, "", NOW - timedelta(days=CUT_DAYS - 1)),)),
        lambda state, md5: replace(state, cuts=(cut_of("", md5, NOW - timedelta(days=CUT_DAYS - 1)),)),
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
OTHERS = {"locale", "name", "base", "uploads", "folders", "drive_bin", "seen", "tabs", "discarded", "named", "renaming"}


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
                self.opened(NOW + timedelta(days=days))
                self.assertEqual(self.is_here(old), is_here)

    def test_a_catalog_open_for_weeks_is_cleaned_too(self):
        now = [NOW]
        old = self.kept("old")
        self.store.save(replace(CatalogState.empty(LOCALE_ZH_TW), thrown=(thrown(old, NOW),)))
        core = CatalogCore(self.catalog, FileService(), LOCALE_ZH_TW, now=lambda: now[0])
        now[0] += timedelta(days=KEPT_DAYS)
        self.import_into(core, self.folder("望春風", "01-望春風-梆笛.pdf"))
        self.assertTrue(self.is_here(old), "正在匯入時不清")
        core.add_voice(core.view.pieces[0].id, "", "二胡")
        self.assertFalse(self.is_here(old))

    def test_nothing_is_cleaned_when_the_catalog_cannot_be_written(self):
        old = self.kept("old")
        self.store.save(replace(CatalogState.empty(LOCALE_ZH_TW), thrown=(thrown(old, NOW),)))
        self.opened(NOW + timedelta(days=KEPT_DAYS), FailingWrites(os.path.join(self.catalog, "catalog.json")))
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
        self.opened(NOW + timedelta(days=KEPT_DAYS * 2))
        self.assertEqual([(file_digest(path), os.stat(path).st_mtime_ns) for path in paths], before)


if __name__ == "__main__":
    unittest.main()
