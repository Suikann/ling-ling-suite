# -*- coding: utf-8 -*-
"""
譜庫根目錄的測試：對假 Google 驗證「樂譜」與「雜項」以記在社團設定的 ID 認、第一次需要時建立，
新建曲目的資料夾平放在「樂譜」裡並照規則命名，「雜項」不出現在列出的資料夾裡
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.catalog_constants import SHEET_CLUB_SETTINGS, SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_HEADERS, SHEET_PIECES
from core.catalog_headers import header_row
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_models import DriveFile
from core.constants import LOCALE_EN, LOCALE_ZH_TW, OrchestraType
from core.locale import get_locale, set_locale
from fake_google_catalog import ROOT, FakeGoogle
from services.catalog_folder_service import PendingRootFolder
from services.catalog_service import CatalogService, PendingCatalog, PendingPlace
from test_catalog_link import records
from test_catalog_service import add_row

# 社團設定裡記「樂譜」與「雜項」資料夾 ID 的鍵
SCORES_KEY = "樂譜資料夾"
MISC_KEY = "雜項資料夾"


def catalog_in(google: FakeGoogle, locale: str) -> None:
    """在假 Google 建出只有標題列的譜庫目錄，標題列是 locale 的語言"""
    for sheet in SHEET_HEADERS:
        google.sheets.create_tab(sheet, [header_row(sheet, locale)])


class FoldersTestCase(unittest.TestCase):
    """假 Google 裡有譜庫根資料夾與只有中文標題列的譜庫目錄"""

    def setUp(self):
        self.google = FakeGoogle()
        catalog_in(self.google, LOCALE_ZH_TW)
        self.root = self.google.drive.add_folder("譜庫")
        self.catalog = self.another_computer()

    def another_computer(self) -> CatalogService:
        """接同一個假 Google 的另一個譜庫服務（換一台電腦或換人）"""
        return CatalogService(self.google.sheets, self.google.drive, sleep=lambda seconds: None)

    def settings(self) -> dict:
        """社團設定工作表的鍵與值"""
        return {row[0]: (row[1] if len(row) > 1 else "") for row in self.google.sheets.rows(SHEET_CLUB_SETTINGS)[1:]}

    def names_in(self, folder_id: str) -> list:
        """資料夾裡（不在垃圾桶的）各項的名稱，依名稱排序"""
        return sorted(f.name for f in self.google.drive.children(folder_id))

    def new_piece(self, catalog: CatalogService = None, **values: str) -> DriveFile:
        """在連線對話框新建一首曲目（整首），回傳新版本的 Drive 資料夾"""
        pending = PendingPlace(root_folder_id=self.root, **{"title": "將軍令", **values})
        place = (catalog or self.catalog).create_place(pending, OrchestraType.CHINESE)
        return self.edition_folder(place.edition_id)

    def edition_folder(self, edition_id: str) -> DriveFile:
        """版本記的 Drive 資料夾"""
        edition = next(row for row in records(self.google, SHEET_EDITIONS) if row["id"] == edition_id)
        return self.google.drive.file(edition["drive_folder_id"])


class TestScoresFolder(FoldersTestCase):
    """「樂譜」在第一次建曲目資料夾時建立，ID 記在社團設定，之後一律以 ID 認"""

    def test_the_first_piece_folder_creates_the_scores_folder_and_records_its_id(self):
        folder = self.new_piece()
        scores = self.settings()[SCORES_KEY]
        self.assertEqual(self.google.drive.file(scores).name, "樂譜")
        self.assertEqual(self.google.drive.file(scores).parents, (self.root,))
        self.assertEqual(folder.parents, (scores,))
        self.assertEqual(self.names_in(self.root), ["樂譜"])

    def test_another_computer_uses_the_recorded_scores_folder(self):
        self.new_piece()
        folder = self.new_piece(self.another_computer(), title="春江花月夜")
        self.assertEqual(self.names_in(self.root), ["樂譜"])
        self.assertEqual(folder.parents, (self.settings()[SCORES_KEY],))

    def test_a_renamed_and_moved_scores_folder_is_still_found_by_its_id(self):
        self.new_piece()
        scores = self.settings()[SCORES_KEY]
        elsewhere = self.google.drive.add_folder("別處", self.root)
        self.google.drive.rename_or_move(scores, name="舊譜", add_parent=elsewhere, remove_parents=[self.root])
        folder = self.new_piece(title="春江花月夜")
        self.assertEqual(folder.parents, (scores,))
        self.assertEqual(self.names_in(self.root), ["別處"])
        self.assertEqual(self.settings()[SCORES_KEY], scores)

    def test_a_deleted_scores_folder_is_created_again_and_recorded(self):
        self.new_piece()
        old = self.settings()[SCORES_KEY]
        self.google.drive.trash(old)
        folder = self.new_piece(title="春江花月夜")
        scores = self.settings()[SCORES_KEY]
        self.assertNotEqual(scores, old)
        self.assertEqual(folder.parents, (scores,))
        self.assertEqual(self.names_in(self.root), ["樂譜"])

    def test_an_old_catalog_without_the_club_settings_sheet_gets_one(self):
        self.google.sheets.delete_tab(SHEET_CLUB_SETTINGS)
        folder = self.new_piece()
        self.assertEqual(self.google.sheets.rows(SHEET_CLUB_SETTINGS), [["鍵", "值"], [SCORES_KEY, folder.parents[0]]])

    def test_other_settings_stay_and_a_stale_id_is_replaced_in_its_own_row(self):
        self.google.sheets.create_tab(SHEET_CLUB_SETTINGS, [
            ["鍵", "值"], ["發譜平台", "華夏國樂社"], [SCORES_KEY, "已經不在的資料夾"], ["備註", "x"],
        ])
        folder = self.new_piece()
        self.assertEqual(self.google.sheets.rows(SHEET_CLUB_SETTINGS), [
            ["鍵", "值"], ["發譜平台", "華夏國樂社"], [SCORES_KEY, folder.parents[0]], ["備註", "x"],
        ])

    def test_sending_again_after_any_lost_response_creates_no_second_folder(self):
        pending = PendingPlace(title="將軍令", composer="彭修文", root_folder_id=self.root)
        for number in range(1, 40):
            self.google.fail_at(self.google.requests + number, CatalogErrorKind.OFFLINE, applied=True)
            try:
                self.catalog.create_place(pending, OrchestraType.CHINESE)
                break
            except CatalogError:
                continue
        self.assertEqual(self.names_in(self.root), ["樂譜"])
        scores = self.settings()[SCORES_KEY]
        self.assertEqual(self.names_in(scores), ["將軍令（彭修文）"])
        self.assertEqual(len(self.google.sheets.rows(SHEET_CLUB_SETTINGS)), 2)


class TestPieceFolderName(FoldersTestCase):
    """新建曲目的資料夾：「曲名（編曲者 編曲）」，沒有編曲者時「曲名（作曲家）」，都沒有時只有曲名；區別加在括號裡"""

    def test_an_arranged_piece_is_named_with_its_arranger(self):
        folder = self.new_piece(title="花好月圓", composer="黃貽鈞", arranger="彭修文")
        self.assertEqual(folder.name, "花好月圓（彭修文 編曲）")

    def test_an_original_piece_is_named_with_its_composer_by_short_name(self):
        add_row(self.google, SHEET_COMPOSERS, id="c1", name="Modest Mussorgsky", name_short="穆索斯基")
        folder = self.new_piece(title="展覽會之畫", composer="Modest Mussorgsky")
        self.assertEqual(folder.name, "展覽會之畫（穆索斯基）")

    def test_without_composer_or_arranger_it_is_just_the_title(self):
        self.assertEqual(self.new_piece(title="將軍令").name, "將軍令")

    def test_a_distinction_goes_inside_the_parentheses(self):
        folder = self.new_piece(title="花好月圓", arranger="彭修文", distinction="簡易版")
        self.assertEqual(folder.name, "花好月圓（彭修文 編曲，簡易版）")
        self.assertEqual(self.new_piece(title="將軍令", distinction="簡易版").name, "將軍令（簡易版）")

    def test_a_new_edition_of_an_existing_piece_is_named_after_the_piece(self):
        add_row(self.google, SHEET_PIECES, id="p1", title="春江花月夜", arranger="秦鵬章")
        folder = self.new_piece(title="春江花月夜", piece_id="p1")
        self.assertEqual((folder.name, folder.parents), ("春江花月夜（秦鵬章 編曲）", (self.settings()[SCORES_KEY],)))


class TestCatalogLanguage(FoldersTestCase):
    """資料夾名稱照譜庫目錄的標題語言取，不看這台電腦的介面語言：每台電腦、每個人取的名稱都一樣"""

    def setUp(self):
        super().setUp()
        self.addCleanup(set_locale, get_locale())

    def test_an_english_interface_names_folders_of_a_chinese_catalog_in_chinese(self):
        set_locale(LOCALE_EN)
        folder = self.new_piece(title="花好月圓", arranger="彭修文")
        self.assertEqual(folder.name, "花好月圓（彭修文 編曲）")
        self.assertEqual(self.google.drive.file(folder.parents[0]).name, "樂譜")
        self.assertEqual(self.google.drive.file(self.catalog.misc_folder(self.root)).name, "雜項")

    def test_a_chinese_interface_names_folders_of_an_english_catalog_in_english(self):
        set_locale(LOCALE_ZH_TW)
        catalog_in(self.google, LOCALE_EN)
        folder = self.new_piece(title="花好月圓", arranger="彭修文")
        self.assertEqual(folder.name, "花好月圓 (arr. 彭修文)")
        self.assertEqual(self.google.drive.file(folder.parents[0]).name, "Scores")
        self.assertEqual(self.google.drive.file(self.catalog.misc_folder(self.root)).name, "Misc")

    def test_a_new_catalog_names_its_folders_in_the_language_of_its_headers(self):
        set_locale(LOCALE_ZH_TW)
        self.catalog.create_catalog(PendingCatalog("Catalog", self.root, LOCALE_EN))
        self.assertEqual(self.names_in(self.root), ["Catalog", "Misc", "Scores"])


class TestMiscFolder(FoldersTestCase):
    """「雜項」第一次需要時建立、以 ID 認；建好之後不出現在列出的資料夾裡"""

    def test_is_created_in_the_root_folder_once_and_recorded(self):
        misc = self.catalog.misc_folder(self.root)
        self.assertEqual(self.catalog.misc_folder(self.root), misc)
        self.assertEqual(self.another_computer().misc_folder(self.root), misc)
        self.assertEqual(self.settings()[MISC_KEY], misc)
        self.assertEqual(self.names_in(self.root), ["雜項"])

    def test_a_lost_response_does_not_create_a_second_one(self):
        pending = PendingRootFolder()
        self.google.drive.fail_create_folder(1, CatalogErrorKind.OFFLINE, applied=True)
        with self.assertRaises(CatalogError):
            self.catalog.misc_folder(self.root, pending)
        misc = self.catalog.misc_folder(self.root, pending)
        self.assertEqual(self.names_in(self.root), ["雜項"])
        self.assertEqual(self.settings()[MISC_KEY], misc)

    def test_the_overview_leaves_it_and_its_contents_out(self):
        misc = self.catalog.misc_folder(self.root)
        self.google.drive.add_file("交接.pdf", misc)
        self.google.drive.add_folder("整理到一半", misc)
        self.google.drive.add_folder("未標記", self.catalog.scores_folder(self.root))
        overview = self.another_computer().overview(self.root)
        self.assertEqual([f.name for f in overview.unregistered], ["未標記"])
        self.assertEqual(overview.misc_folder_id, misc)

    def test_listing_a_folder_leaves_it_out_wherever_it_was_moved(self):
        misc = self.catalog.misc_folder(self.root)
        scores = self.catalog.scores_folder(self.root)
        self.google.drive.rename_or_move(misc, add_parent=scores, remove_parents=[self.root])
        self.google.drive.add_folder("花好月圓", scores)
        catalog = self.another_computer()
        overview = catalog.overview(self.root)
        self.assertEqual(overview.scores_folder_id, scores)
        self.assertEqual([f.name for f in catalog.folder_contents(scores).folders], ["花好月圓"])

    def test_a_named_misc_folder_that_was_never_recorded_is_listed(self):
        self.google.drive.add_folder("雜項", self.catalog.scores_folder(self.root))
        overview = self.catalog.overview(self.root)
        self.assertEqual([f.name for f in overview.unregistered], ["雜項"])


class TestNewCatalog(unittest.TestCase):
    """譜庫設定新建譜庫時，根目錄一起建出譜庫目錄、「樂譜」與「雜項」，兩個資料夾的 ID 記在新譜庫目錄的社團設定"""

    def setUp(self):
        self.google = FakeGoogle()
        self.catalog = CatalogService(self.google.sheets, self.google.drive, sleep=lambda seconds: None)
        self.folder = self.google.drive.add_folder("譜庫")

    def settings(self) -> dict:
        """社團設定工作表的鍵與值"""
        return dict(self.google.sheets.rows(SHEET_CLUB_SETTINGS)[1:])

    def test_the_root_folder_has_the_catalog_the_scores_folder_and_the_misc_folder(self):
        spreadsheet_id = self.catalog.create_catalog(PendingCatalog("譜庫目錄", self.folder, LOCALE_ZH_TW))
        children = {f.name: f.id for f in self.google.drive.children(self.folder)}
        self.assertEqual(sorted(children), sorted(["譜庫目錄", "樂譜", "雜項"]))
        self.assertEqual(children["譜庫目錄"], spreadsheet_id)
        self.assertEqual(self.settings(), {SCORES_KEY: children["樂譜"], MISC_KEY: children["雜項"]})
        self.assertEqual(self.catalog.scores_folder(self.folder), children["樂譜"])

    def test_sending_again_after_a_failure_at_any_request_creates_nothing_twice(self):
        pending = PendingCatalog("譜庫目錄", self.folder, LOCALE_ZH_TW)
        for number in range(1, 20):
            self.google.fail_at(self.google.requests + number, CatalogErrorKind.OFFLINE)
            try:
                self.catalog.create_catalog(pending)
                break
            except CatalogError:
                continue
        self.assertEqual(sorted(f.name for f in self.google.drive.children(self.folder)), ["樂譜", "譜庫目錄", "雜項"])
        self.assertEqual(self.google.drive.children(ROOT), [self.google.drive.file(self.folder)])

    def test_lost_responses_when_creating_the_folders_do_not_create_second_ones(self):
        # 第 1 次建「樂譜」、重送時第 2 次取回它；第 3 次建「雜項」、重送時第 4 次取回它
        self.google.drive.fail_create_folder(1, CatalogErrorKind.OFFLINE, applied=True)
        self.google.drive.fail_create_folder(3, CatalogErrorKind.OFFLINE, applied=True)
        pending = PendingCatalog("譜庫目錄", self.folder, LOCALE_ZH_TW)
        for _ in range(2):
            with self.assertRaises(CatalogError):
                self.catalog.create_catalog(pending)
        self.catalog.create_catalog(pending)
        children = {f.name: f.id for f in self.google.drive.children(self.folder)}
        self.assertEqual(sorted(children), ["樂譜", "譜庫目錄", "雜項"])
        self.assertEqual(self.settings(), {SCORES_KEY: children["樂譜"], MISC_KEY: children["雜項"]})

if __name__ == "__main__":
    unittest.main()
