# -*- coding: utf-8 -*-
"""
譜庫核心測試共用的：臨時資料夾裡的譜庫、放著譜的資料夾，與「關掉再開」

使用範例：
    class TestImport(CoreTestCase):
        def test_x(self):
            core = self.open()
            piece = self.import_into(core, self.folder("望春風", "01-望春風-梆笛.pdf"))
            self.assertEqual(self.open().view.piece(piece).title, "望春風")
"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from typing import Collection, Dict, List, Mapping, Optional, Sequence, Tuple

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import CORE_SHEETS, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PIECES
from core.catalog_pages import PAGES
from core.catalog_rows import core_records, numbered_records, read_records
from core.catalog_state import CatalogState, unpacked
from core.catalog_status import CatalogStatus, StatusKind
from core.catalog_view import PieceView
from core.constants import LOCALE_ZH_TW
from core.import_draft import ImportDraft
from services.catalog_core import CatalogCore
from services.google_link import Remote
from services.catalog_service import CatalogService
from services.file_service import FileService
from tests.drive_guard import Acts, GuardedDrive
from tests.fake_google_catalog import ROOT, ConnectedSheets, FakeGoogle
from tests.manual_jobs import ManualJobs
from tests.released_catalog import add_released_catalog
from tests.synthetic_pdfs import numbered_pdf


def score_folder(parent: str, name: str, *files: str) -> str:
    """建一個放著譜的資料夾

    Args:
        parent: 建在哪裡
        name: 資料夾名稱
        files: 檔名，可以帶子資料夾；PDF 每份一頁、內容都不同，其他的檔寫著自己的名稱

    Returns:
        資料夾的路徑
    """
    folder = os.path.join(parent, name)
    os.makedirs(folder, exist_ok=True)
    for number, file in enumerate(files, start=1):
        path = os.path.join(folder, *file.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if file.lower().endswith(".pdf"):
            numbered_pdf(path, f"{len(os.listdir(parent))}-{number}")
        else:
            with open(path, "w", encoding="utf-8") as f:
                f.write(file)
    return folder


def files_in(folder: str) -> Dict[str, bytes]:
    """一個資料夾裡每一個檔（相對的位置）的內容"""
    found = {}
    for place, _folders, names in os.walk(folder):
        for name in names:
            path = os.path.join(place, name)
            with open(path, "rb") as file:
                found[os.path.relpath(path, folder)] = file.read()
    return found


def read_as_one(core: CatalogCore, paths: Sequence[str]) -> ImportDraft:
    """把這些檔與資料夾讀成要匯入的一首，不管放在幾個資料夾裡"""
    drafts = [draft for batch in core.read_batches(paths).batches for draft in batch.drafts] or [ImportDraft("", ())]
    for each in drafts[1:]:
        drafts[0].add(each)
    return drafts[0]


def add_places(edits, piece_id: str) -> None:
    """替一首加上第二個版本與兩個樂章，各有自己的樂器表"""
    editions = [row for row in read_records(edits.tables[SHEET_EDITIONS], SHEET_EDITIONS) if row["piece_id"] == piece_id]
    contents = [row["md5"] for row in read_records(edits.tables[SHEET_PARTS], SHEET_PARTS) if row["edition_id"] == editions[0]["id"]]
    editions = [editions[0]["id"], edits.add(SHEET_EDITIONS, {"piece_id": piece_id, "edition_label": "手抄譜"})]
    for number, name in enumerate(("水鄉綠野", "春雨"), start=1):
        movement = edits.add(SHEET_MOVEMENTS, {"piece_id": piece_id, "movement_number": str(number), "name": name, "sort_order": str(number)})
        for edition in editions:
            edits.add(SHEET_PARTS, {
                "edition_id": edition, "movement_id": movement, "instrument_name": "梆笛", "sort_order": "1", "md5": next(iter(contents), ""),
            })


class CoreTestCase(unittest.TestCase):
    """一個空的譜庫，在臨時資料夾裡"""

    def setUp(self):
        self.temporary = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.temporary, True)
        self.catalog = os.path.join(self.temporary, "catalogs", "local")
        self.outside = os.path.join(self.temporary, "使用者的檔案")
        os.makedirs(self.outside)

    def open(self, files: Optional[FileService] = None) -> CatalogCore:
        """打開這台電腦上的譜庫；再呼叫一次就是關掉再開

        Args:
            files: 檔案服務；要模擬當掉或寫不進去時給替身
        """
        return CatalogCore(self.catalog, files or FileService(), LOCALE_ZH_TW)

    def folder(self, name: str, *files: str) -> str:
        """使用者的電腦上一個放著譜的資料夾（score_folder）"""
        return score_folder(self.outside, name, *files)

    def import_into(self, core: CatalogCore, *paths: str) -> str:
        """照泠靈猜的匯入，回傳曲目的編號"""
        return core.import_piece(read_as_one(core, paths).chosen())

    def imported(self, core: CatalogCore, *paths: str) -> PieceView:
        """照泠靈猜的匯入，回傳打開的那一首"""
        piece_id = self.import_into(core, *paths)
        return core.view.piece(piece_id)

    def shown(self, core: CatalogCore) -> list:
        """譜庫裡看得到的全部：每首的曲名、作曲家、缺幾份，與樂器表每一列的（序號、聲部、聲部組、譜的內容）"""
        found = []
        for entry in core.view.pieces:
            piece = core.view.piece(entry.id)
            rows = [(row.number, row.name, row.section, self.content(core, row)) for row in (piece.score, *piece.voices)]
            found.append((entry.title, entry.composer, entry.missing, rows))
        return found

    def content(self, core: CatalogCore, row) -> Optional[bytes]:
        """樂器表一列的譜在這台電腦上的內容；缺譜，或還沒有樂器表的曲目沒有總譜時為 None"""
        if row.missing or not row.md5:
            return None
        with open(core.score_path(row.md5), "rb") as f:
            return f.read()


class GoogleCoreTestCase(CoreTestCase):
    """接著假 Google 的譜庫：上面是現有版本的泠靈建的那一份（tests/released_catalog.py），背景工作由測試一步一步做"""

    catalog_locale = LOCALE_ZH_TW  # 譜庫目錄的欄位語言

    def setUp(self):
        super().setUp()
        self.google = FakeGoogle()
        self.released = add_released_catalog(self.google, locale=self.catalog_locale)
        self.sheets = self.google.spreadsheets[self.released.spreadsheet]
        self.jobs = ManualJobs()
        self.acts = Acts()  # 泠靈動過 Drive 的每一次
        self.addCleanup(self.assert_nothing_of_theirs_was_touched)
        self._folders: Dict[CatalogCore, str] = {}  # 哪個譜庫核心 → 它在那台電腦上的資料夾

    def connect(self, sheets: Optional[ConnectedSheets] = None) -> CatalogService:
        """這台電腦接上那個譜庫；一個背景工作一個。sheets 是要用的試算表關口，省略時是平常的"""
        drive = GuardedDrive(self.google, self.released.root, self.acts)
        return CatalogService(
            drive.sheets(sheets or self.sheets.connected()), drive, sleep=self.jobs.sleep, root_folder_id=self.released.root,
            guards_writes=True,
        ).count_past_concerts(lambda: self.jobs.now().date())

    def assert_nothing_of_theirs_was_touched(self) -> None:
        """每次動 Drive 之前都問過現在在哪裡，人自己的都沒有動；每個測試最後都看一次"""
        self.assertEqual(list(dict.fromkeys(self.acts.wrong)), [])

    def computer(self, name: str = "這台", files: Optional[FileService] = None) -> CatalogCore:
        """一台電腦打開那個譜庫，還沒開始讀；同一台再呼叫一次就是關掉再開

        Args:
            name: 哪一台
            files: 檔案服務；要模擬寫不進去時給替身
        """
        return self.opened(name, files, Remote(self.connect, self.jobs))

    def opened(self, name: str, files: Optional[FileService], remote: Remote) -> CatalogCore:
        """同 computer，Google 那一邊由 remote 決定"""
        folder = os.path.join(self.temporary, name, "catalogs", "google")
        core = CatalogCore(folder, files or FileService(), LOCALE_ZH_TW, remote, device=name)
        self._folders[core] = folder
        return core

    def kept(self, core: CatalogCore) -> CatalogState:
        """一台電腦存在磁碟上的整份內容，還沒存過的是空的；畫面看不到的欄（內容指紋、Drive 檔、什麼時候改的）從這裡看"""
        path = os.path.join(self._folders[core], "catalog.json")
        if not os.path.exists(path):
            return CatalogState.empty(LOCALE_ZH_TW)
        with open(path, encoding="utf-8") as f:
            return unpacked(json.load(f))

    def started(self, name: str = "這台", files: Optional[FileService] = None) -> CatalogCore:
        """一台電腦打開那個譜庫，讀完、抄完，也送完"""
        core = self.computer(name, files)
        core.start()
        self.jobs.advance(60)
        return core

    def edit(self, core: CatalogCore, sheet: str, row_id: str, **values: str) -> None:
        """在一台電腦上改一列的幾格：改名稱、人數這些操作由之後的工單加，先直接經它們都會走的那一個入口"""
        def plan(edits):
            """找到那一列，放進改動"""
            number = next(number for number, record in numbered_records(edits.tables[sheet], sheet) if record["id"] == row_id)
            for key, value in values.items():
                edits.set(sheet, number, key, value)
        core._change(plan)

    def remove(self, core: CatalogCore, *targets: Tuple[str, str]) -> None:
        """在一台電腦上刪掉任意幾列（工作表，編號），不經刪聲部、刪曲目的操作"""
        def plan(edits):
            """找到那幾列"""
            for sheet, row_id in targets:
                numbers = {record["id"]: number for number, record in numbered_records(edits.tables[sheet], sheet)}
                edits.delete(sheet, numbers[row_id])
        core._change(plan)

    def put_back(self, core: CatalogCore, *rows: Tuple[str, Mapping[str, str]]) -> None:
        """在一台電腦上把刪掉的幾列（工作表，那一列）以原本的編號放回去，不經復原"""
        def plan(edits):
            """照原樣加回去"""
            for sheet, row in rows:
                edits.add(sheet, row)
        core._change(plan)

    def whole_piece(self, core: CatalogCore, piece_id: str) -> List[Tuple[str, Mapping[str, str]]]:
        """一首曲目的全部：（工作表，那一列），曲目在前、分譜在後"""
        rows = self.kept(core).rows
        editions = [row for row in rows[SHEET_EDITIONS].values() if row["piece_id"] == piece_id]
        parts = [row for row in rows[SHEET_PARTS].values() if row["edition_id"] in [edition["id"] for edition in editions]]
        return [
            (SHEET_PIECES, rows[SHEET_PIECES][piece_id]), *((SHEET_EDITIONS, row) for row in editions),
            *((SHEET_MOVEMENTS, row) for row in rows[SHEET_MOVEMENTS].values() if row["piece_id"] == piece_id),
            *((SHEET_PARTS, row) for row in parts),
        ]

    def replace_score(self, core: CatalogCore, part_id: str, path: str) -> str:
        """在一台電腦上換一份譜，回傳新的內容（MD5）"""
        spot = core._spot_of(part_id)
        core.put_score(spot.piece_id, spot.movement_id, part_id, path)
        return self.kept(core).rows[SHEET_PARTS][part_id]["md5"]

    def row_of(self, sheet: str, **values: str) -> dict:
        """Google 上的譜庫目錄裡，這幾格是這些值的那一列"""
        return next(row for row in self.rows_of(sheet) if all(row[key] == value for key, value in values.items()))

    def rows_of(self, sheet: str) -> list:
        """Google 上的譜庫目錄裡一張工作表的每一列"""
        return read_records(self.sheets.rows(sheet), sheet)

    def kept_on_google(self, sheet: str) -> Dict[str, dict]:
        """Google 上的譜庫目錄裡，一張工作表由譜庫核心管的每一列：編號（社團設定是鍵）→ 那一列"""
        return {row_id: record for row_id, (_number, record) in core_records(self.sheets.rows(sheet), sheet).items()}

    def assert_same_as_google(self, core: CatalogCore) -> None:
        """這台電腦的內容跟 Google 上的一樣：每一列每一欄"""
        rows = self.kept(core).rows
        for sheet in CORE_SHEETS:
            there = self.kept_on_google(sheet)
            here = {row_id: dict(row) for row_id, row in rows[sheet].items()}
            for row in (*there.values(), *here.values()):
                if sheet == SHEET_PARTS and row["drive_file_id"].startswith("released-"):
                    row["md5"] = ""  # 舊的泠靈沒有寫內容指紋，以 Drive 的為準
            self.assertEqual(here, there, sheet)

    def assert_tables_are_whole(self) -> None:
        """給人看的每一頁，全部的列都在表格裡：表格外面的沒有選單與格式，之後刪列時也會刪不掉"""
        for page in PAGES:
            self.assertGreaterEqual(self.sheets.table_end(page.title), len(self.sheets.rows(page.title)), page.title)

    def assert_trash_is_right(self, stirred: Collection[str] = ()) -> None:
        """Drive 上的譜：登記在譜庫目錄的都不在垃圾桶裡，泠靈傳上去、沒有登記的都在；人搬到譜庫外面的是人自己的，不丟。stirred 是人直接在
        Drive 上丟掉、搬來搬去過的，不看"""
        registered = {row["drive_file_id"] for row in self.rows_of(SHEET_PARTS)} - {""}
        files = {file.id: file for file in self.google.drive.everything() if file.md5 and file.id not in stirred}
        self.assertEqual([file_id for file_id in sorted(registered & files.keys()) if files[file_id].trashed], [], "登記的在垃圾桶裡")
        stray = [
            file.name for file in files.values()
            if file.id not in registered and file.id.startswith("gen-") and not file.trashed
            and self.drive_path(file.id).startswith("樂譜/")
        ]
        self.assertEqual(stray, [], "刪掉的不在垃圾桶裡")

    def drive_path(self, file_id: str) -> str:
        """Drive 上一個檔在哪裡，從根資料夾底下算起：「樂譜/望春風/01-望春風-梆笛.pdf」；不在譜庫裡的從最上層算起"""
        names, file = [], self.google.drive.file(file_id)
        while file.id != self.released.root and file.parents:
            names.append(file.name)
            if file.parents[0] == ROOT:
                break
            file = self.google.drive.file(file.parents[0])
        return "/".join(reversed(names))

    def is_in_library(self, item_id: str) -> bool:
        """Drive 上的一個檔或資料夾在「樂譜」底下"""
        items = self.google.drive._items
        while item_id in items:
            if items[item_id].name == "樂譜" and items[item_id].parents == [self.released.root]:
                return True
            item_id = next(iter(items[item_id].parents), "")
        return False

    def outside_library(self) -> Dict[str, tuple]:
        """不在「樂譜」底下的每一個（人自己的）：名稱、在哪裡、內容、在不在垃圾桶、是不是直接丟掉的"""
        drive = self.google.drive
        return {
            each.id: (each.name, each.parents, each.md5, each.trashed, drive.was_thrown(each.id))
            for each in drive.everything() if not self.is_in_library(each.id)
        }

    def assert_theirs_unchanged(self, before: Mapping[str, tuple]) -> None:
        """人自己的都沒有變，也沒有多出東西；before 是人搬完那時候的 outside_library"""
        now = self.outside_library()
        for item_id, was in before.items():
            self.assertEqual(now.get(item_id, "進了譜庫"), was)
        self.assertEqual([now[each] for each in now.keys() - before.keys() if now[each][0] != "樂譜"], [], "放了東西進去")

    def everything(self, core: CatalogCore) -> dict:
        """每一首每一份譜在這台電腦上的內容：（曲名，版本以外看得到的聲部）→ 內容；缺譜的不列，還沒抄下來的是 None"""
        found = {}
        for entry in core.view.pieces:
            piece = core.view.piece(entry.id)
            for row in (piece.score, *piece.voices):
                if row.md5:
                    found[(piece.title, row.name)] = self.content(core, row) if core.score_path(row.md5) else None
        return found

    def until(self, core: CatalogCore, kind: StatusKind) -> CatalogStatus:
        """一直做到 status 是 kind 為止，做不到就失敗"""
        for _step in range(200):
            if core.status.kind is kind:
                return core.status
            if self.jobs.busy:
                self.jobs.step()
            else:
                self.jobs.advance(1)
        self.fail(f"一直是 {core.status}")


class OwnClocksCase(GoogleCoreTestCase):
    """每台電腦各有自己的時鐘與背景工作：一台做到一半，別台已經做完"""

    def setUp(self):
        super().setUp()
        self._clocks: Dict[str, ManualJobs] = {}  # 哪一台 → 它的背景工作
        self._names: Dict[CatalogCore, str] = {}

    def computer(self, name: str = "這台", files: Optional[FileService] = None) -> CatalogCore:
        """同 GoogleCoreTestCase，背景工作是自己的，看別處有沒有改時先問試算表什麼時候改過"""
        clock = self._clocks.setdefault(name, ManualJobs(max((each.now() for each in self._clocks.values()), default=self.jobs.now())))
        core = self.opened(name, files, Remote(self.connect, clock, spreadsheet_id=self.released.spreadsheet))
        self._names[core] = name
        return core

    def started(self, name: str = "這台", files: Optional[FileService] = None) -> CatalogCore:
        """同 GoogleCoreTestCase"""
        core = self.computer(name, files)
        core.start()
        self.later(core, 60)
        return core

    def reopened(self, core: CatalogCore) -> CatalogCore:
        """一台關掉再開，讀完、抄完；關掉時還沒做的都不做了"""
        name = self._names[core]
        core.stop()
        self._clocks[name] = ManualJobs(self._clocks[name].now())
        again = self.computer(name)
        again.start()
        self.clock(again).finish()
        return again

    def clock(self, core: CatalogCore) -> ManualJobs:
        """一台的時鐘與背景工作"""
        return self._clocks[self._names[core]]

    def later(self, core: CatalogCore, seconds: float) -> None:
        """過 seconds 秒，這段時間只有這一台做事；別台的時鐘不會落在它後面"""
        now = max(each.now() for each in self._clocks.values())
        clock = self.clock(core)
        clock.sleep(max((now - clock.now()).total_seconds(), 0))
        clock.advance(seconds)

    def sync(self, *cores: CatalogCore, seconds: float = 60) -> None:
        """每一台依序看別處有沒有改，看完、也送完"""
        for core in cores:
            core.look()
            self.later(core, seconds)

    def score(self, name: str) -> str:
        """使用者電腦上的一份譜"""
        path = os.path.join(self.outside, f"{name}.pdf")
        return path if os.path.exists(path) else numbered_pdf(path, name)
