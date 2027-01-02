# -*- coding: utf-8 -*-
"""
假 Google：記憶體裡的一份或好幾份譜庫目錄加 Drive

google.sheets 是第一份試算表，還沒有 Drive 上的檔時，第一次建立的就是它；之後建立的與 load_catalog 放進來的是別份，以 ID 打開
（opened）。沒有這個 ID、或在 Drive 上看不到的試算表，讀寫都找不到。

實作試算表關口與 Drive 關口（services/catalog_ports.py），注入給譜庫服務。每次呼叫計為一次請求（requests），
可以設定在第 N 次請求時丟出某類錯誤（fail_at，可選擇在請求已經生效之後才丟出，扮演回應沒收到），
或在第 N 次請求之前讓「另一台電腦」改動譜庫（before_request）。每次寫入多格送出的內容依序記在 sheets.writes；
試算表與 Drive 的請求另外分開計數（sheets_requests、drive_requests）。

試算表照 Google 的行為：每張工作表有固定的欄數，寫到外面的失敗；給人看的頁有表格，新增的列加進表格，寫入文字會洗掉原本的連結；讀取時每列結尾的空格與結尾的空列不回傳；batchUpdate 全成或全不成；
範圍的工作表不存在時整個請求失敗。Drive 解析查詢字串裡的字串值（反斜線跳脫），沒跳脫好的查詢會失敗，條件以 and 連接、括號裡可以 or，別人分享的（add_folder／add_file 的 shared）以 sharedWithMe 查得到；根資料夾照 Drive 有別名 root，
請求裡的 root 都當成根資料夾，回應的 parents 與取根資料夾得到的是它真正的 ID（ROOT）；檔案的每次內容是一個版本，
以預先要到的 ID 建檔或複製重送時回 409（已經存在），複製、丟進垃圾桶與試算表寫入可以排定第 N 次失敗（fail_copy、fail_trash、fail_write）；可以讓某個檔下載時內容壞掉（corrupt_downloads）；
舊版本可以設成永久保留（keepForever），也可以扮演 Drive 清掉了某個舊版本（purge_revision）。

使用範例：
    from fake_google_catalog import FakeGoogle
    google = FakeGoogle()
    google.sheets.create_tab("曲目", [SHEET_HEADERS["曲目"], ["p1", "", "春江花月夜"]])
    folder = google.drive.add_folder("春江花月夜")
    google.fail_at(2, CatalogErrorKind.OFFLINE)
    catalog = CatalogService(google.sheets, google.drive, sleep=lambda seconds: None)
"""
import hashlib
import itertools
import os
import re
import sys
from dataclasses import dataclass, field, replace
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import DRIVE_FOLDER_MIME, DRIVE_PDF_MIME, DRIVE_SPREADSHEET_MIME
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_layout import LayoutChange, SheetState
from core.catalog_models import DriveFile, DriveListing, DriveRevision
from core.catalog_pages import LinkedText, NotedText
from services.catalog_ports import ColumnMove, NewPage, SheetWrite

# 假 Drive 的根資料夾（我的雲端硬碟）真正的 ID；照 Drive，請求裡也能寫成別名 ROOT_ALIAS，回應裡一律是真正的 ID
ROOT = "my-drive-root"
ROOT_ALIAS = "root"
# 以 ROOT 或 ROOT_ALIAS 取根資料夾時回應的名稱
ROOT_NAME = "我的雲端硬碟"
# 新的工作表有幾欄（Google 的預設）
_COLUMNS = 26


def _real_id(file_id: str) -> str:
    """請求裡的 ID：根資料夾的別名換成真正的 ID，其餘原樣"""
    return ROOT if file_id == ROOT_ALIAS else file_id


@dataclass
class _Failure:
    """排定在某次請求丟出的錯誤"""

    kind: CatalogErrorKind
    message: str
    applied: bool


class FakeGoogle:
    """記憶體裡的試算表加 Drive：請求計數、排定的錯誤與另一台電腦的改動"""

    def __init__(self):
        """從沒有請求、沒有排定錯誤的狀態開始，建出共用請求計數的試算表與 Drive"""
        self.requests = 0
        self._by_port = {"sheets": 0, "drive": 0}
        self._failures: Dict[int, _Failure] = {}
        self._changes: Dict[int, List[Callable[[], None]]] = {}
        self.sheets = FakeSheets(self)
        self.drive = FakeDrive(self)
        # 試算表在 Drive 上的 ID → 內容
        self.spreadsheets: Dict[str, "FakeSheets"] = {}

    def add_spreadsheet(self, name: str, parent: str = ROOT) -> str:
        """放一份空的試算表，回傳 ID；內容以 spreadsheets[ID] 直接改"""
        file_id = self.drive.add_file(name, parent, b"", DRIVE_SPREADSHEET_MIME)
        self.spreadsheets[file_id] = FakeSheets(self, file_id)
        return file_id

    def fail_at(self, number: int, kind: CatalogErrorKind, message: str = "", applied: bool = False) -> None:
        """第 number 次請求丟出 kind 類的錯誤

        Args:
            number: 第幾次請求（從 1 起算）
            kind: 錯誤類別
            message: 原始訊息；省略時為類別名稱
            applied: True 時請求照常生效之後才丟出（扮演 Google 做完了、回應卻沒收到）
        """
        self._failures[number] = _Failure(kind, message or f"fake {kind.value}", applied)

    def fail_next(self, kind: CatalogErrorKind, times: int = 1) -> None:
        """接下來的 times 次請求都丟出 kind 類的錯誤"""
        for number in range(self.requests + 1, self.requests + times + 1):
            self.fail_at(number, kind)

    def stop_failing(self) -> None:
        """排定的錯誤都不算了，之後的請求照常"""
        self._failures.clear()

    def before_request(self, number: int, change: Callable[[], None]) -> None:
        """第 number 次請求之前，讓另一台電腦做 change（不算這邊的請求）"""
        self._changes.setdefault(number, []).append(change)

    @property
    def sheets_requests(self) -> int:
        """試算表關口的請求數"""
        return self._by_port["sheets"]

    @property
    def drive_requests(self) -> int:
        """Drive 關口的請求數"""
        return self._by_port["drive"]

    def request(self, handle: Callable[[], object], port: str = "drive") -> object:
        """執行一次請求：先套用另一台電腦的改動，再依排定的錯誤丟出或執行 handle

        Args:
            handle: 請求的內容
            port: 哪個關口的請求（"sheets" 或 "drive"），分別計數
        """
        self.requests += 1
        self._by_port[port] += 1
        for change in self._changes.pop(self.requests, []):
            change()
        failure = self._failures.pop(self.requests, None)
        if failure is not None and not failure.applied:
            raise CatalogError(failure.kind, failure.message)
        result = handle()
        if failure is not None:
            raise CatalogError(failure.kind, failure.message)
        return result


def _column_index(letters: str) -> int:
    """欄位字母轉成從 0 起算的欄號（A → 0、AA → 26）"""
    index = 0
    for letter in letters:
        index = index * 26 + ord(letter) - ord("A") + 1
    return index - 1


_CELL = re.compile(r"^([A-Z]*)(\d*)$")


class _Linked(str):
    """假試算表裡帶連結、公式或紅底的一格：看起來是文字，另外記著網址、是不是公式與底色；列移動時跟著走"""

    url = ""
    formula = False
    marked = False


def _styled(text: str, source: object, marked: bool) -> str:
    """跟 source 有同樣連結與公式、底色是 marked 的一格"""
    cell = _Linked(text)
    cell.url, cell.formula, cell.marked = getattr(source, "url", ""), getattr(source, "formula", False), marked
    return cell


def _stored(cell: object) -> str:
    """寫進假試算表的一格：連結記在格子上；只寫文字時沒有連結（同 Google：寫入新的值會洗掉原本的連結）"""
    if isinstance(cell, LinkedText):
        linked = _Linked(cell.text)
        linked.url = cell.url
        return linked
    return cell.text if isinstance(cell, NotedText) else str(cell)


def _parse_range(text: str) -> Tuple[str, int, int, Optional[int], Optional[int]]:
    """解析「'工作表'!A1:C3」，回傳（工作表、起始列、起始欄、結束列、結束欄），列與欄從 0 起算；沒寫的結束為 None；
    只有加了單引號的工作表名稱時是整張"""
    whole = re.match(r"^'((?:[^']|'')*)'$", text)
    if whole:
        return whole.group(1).replace("''", "'"), 0, 0, None, None
    match = re.match(r"^'((?:[^']|'')*)'!(.+)$", text) or re.match(r"^([^!']+)!(.+)$", text)
    if not match:
        raise CatalogError(CatalogErrorKind.OTHER, f"Unable to parse range: {text}")
    sheet = match.group(1).replace("''", "'")
    parts = match.group(2).split(":")
    start = _CELL.match(parts[0])
    end = _CELL.match(parts[-1])
    if not start or not end or len(parts) > 2:
        raise CatalogError(CatalogErrorKind.OTHER, f"Unable to parse range: {text}")
    start_row = int(start.group(2)) - 1 if start.group(2) else 0
    start_col = _column_index(start.group(1)) if start.group(1) else 0
    end_row = int(end.group(2)) - 1 if end.group(2) else None
    end_col = _column_index(end.group(1)) if end.group(1) else None
    if len(parts) == 1:
        end_row, end_col = start_row, start_col
    return sheet, start_row, start_col, end_row, end_col


def _trimmed(rows: List[List[str]]) -> List[List[str]]:
    """去掉每列結尾的空格與結尾的空列（Google 讀取時不回傳它們）"""
    result = []
    for row in rows:
        cells = list(row)
        while cells and cells[-1] == "":
            cells.pop()
        result.append(cells)
    while result and not result[-1]:
        result.pop()
    return result


class FakeSheets:
    """記憶體裡的一份試算表：實作試算表關口"""

    def __init__(self, google: FakeGoogle, spreadsheet_id: str = ""):
        """空的試算表

        Args:
            google: 計請求與排定錯誤的假 Google
            spreadsheet_id: 它在 Drive 上的 ID；還沒有檔時為空字串
        """
        self._google = google
        self._id = spreadsheet_id
        self._tabs: Dict[str, List[List[str]]] = {}
        # 每張工作表有幾欄；沒有記的是 _COLUMNS
        self._widths: Dict[str, int] = {}
        self._frozen: Dict[str, int] = {}
        self._hidden: Set[str] = set()
        # 選單取自的工作表被刪掉、還沒重設選單的頁
        self._lost_menus: Set[str] = set()
        # 整張設了編輯警告的工作表
        self._warned: Set[str] = set()
        # 給人看的頁：建立時的樣子，與表格現在到第幾列（含欄名列）
        self._pages: Dict[str, NewPage] = {}
        # 有表格的工作表 → 表格的名稱：整份試算表裡不能重複，工作表改名時不跟著變
        self._tables: Dict[str, str] = {}
        self._table_ends: Dict[str, int] = {}
        # 每次 write_cells 送出的（範圍，值），依送出順序；接在最後的新列記成（工作表的 A:A，那幾列）；
        # 刪掉的列記成（工作表的那一列，沒有值）；失敗的請求不記
        self.writes: List[List[Tuple[str, List[List[str]]]]] = []
        # 每次寫入（write_cells）生效之前，另一台電腦先做的改動
        self._before_writes: List[Callable[[], None]] = []
        # 第幾次 write_cells 要丟出的錯誤（fail_write）與已經送了幾次
        self._write_failures: Dict[int, Tuple[CatalogErrorKind, bool]] = {}
        self._writes_sent = 0
        # 照讀到的欄號插欄、刪欄過幾次（services/sheet_requests.py 的 layout_mark）
        self.layouts = 0
        # 帶著寫入記號寫過幾次（services/sheet_requests.py 的 mark_requests）
        self.marked = 0
        # 每張工作表的 ID，第一次列出來時才給：刪掉再建一張同名的，ID 不同
        self._sheet_ids: Dict[str, str] = {}
        self._ids_given = 0
        self._touches = 0

    # --- 測試直接操作（不算請求）---

    def touch(self) -> None:
        """改過了：Drive 上的修改時間跟著變。寫入時自己會變，直接操作的由測試呼叫"""
        if self._id in self._google.drive._items:
            self._touches += 1
            self._google.drive.change_at(self._id, f"2027-01-01T00:00:00.{self._touches:06d}Z")

    def create_tab(self, title: str, rows: Sequence[Sequence[str]] = ()) -> None:
        """建立一張工作表並放進 rows（第一列通常是標題列）；已有這張時換掉內容"""
        self._tabs[title] = [[str(value) for value in row] for row in rows]

    def delete_tab(self, title: str) -> None:
        """拿掉一張工作表（例如還沒有這張工作表的舊譜庫）"""
        self._tabs.pop(title)
        self._pages.pop(title, None)
        self._tables.pop(title, None)
        self._table_ends.pop(title, None)
        self._widths.pop(title, None)
        self._sheet_ids.pop(title, None)
        self._hidden.discard(title)
        self._warned.discard(title)
        self._lost_menus.discard(title)
        self._lost_menus.update(
            name for name, new_page in self._pages.items()
            if any(column.menu and column.menu[0] == title for column in new_page.page.columns)
        )

    def rename_tab(self, title: str, name: str) -> None:
        """人把工作表改名：內容、表格（名稱照舊）、格式與選單都跟著"""
        self._tabs = {name if tab == title else tab: rows for tab, rows in self._tabs.items()}
        for kept in (self._pages, self._table_ends, self._tables, self._widths, self._sheet_ids):
            if title in kept:
                kept[name] = kept.pop(title)
        for marked in (self._hidden, self._warned, self._lost_menus):
            if title in marked:
                marked.remove(title)
                marked.add(name)

    def rows(self, title: str) -> List[List[str]]:
        """工作表目前的內容（含標題列；去掉結尾的空格與空列）"""
        return _trimmed(self._tabs[title])

    def set_cell(self, title: str, cell: str, value: str) -> None:
        """改動一格（例如另一台電腦在網頁上改了它）"""
        _, row, col, _, _ = _parse_range(f"'{title}'!{cell}")
        self._put(self._tabs[title], row, col, value)

    def link(self, title: str, cell: str) -> str:
        """一格的連結；沒有時為空字串"""
        _, row, col, _, _ = _parse_range(f"'{title}'!{cell}")
        rows = self._tabs[title]
        return getattr(rows[row][col], "url", "") if row < len(rows) and col < len(rows[row]) else ""

    def type_link(self, title: str, cell: str, text: str, url: str) -> None:
        """人在一格放上連結（貼上網址、換成智慧型方塊或 Ctrl+K）"""
        _, row, col, _, _ = _parse_range(f"'{title}'!{cell}")
        self._put(self._tabs[title], row, col, _stored(LinkedText(text, url)))

    def type_formula(self, title: str, cell: str, shown: str) -> None:
        """人在一格打了公式，算出來顯示 shown"""
        _, row, col, _, _ = _parse_range(f"'{title}'!{cell}")
        formula = _Linked(shown)
        formula.formula = True
        self._put(self._tabs[title], row, col, formula)

    def is_marked(self, title: str, cell: str) -> bool:
        """一格標了紅底沒有"""
        _, row, col, _, _ = _parse_range(f"'{title}'!{cell}")
        rows = self._tabs[title]
        return row < len(rows) and col < len(rows[row]) and getattr(rows[row][col], "marked", False)

    def insert_column(self, title: str, column: int, name: str = "") -> None:
        """人在第 column 欄（從 0 起算）前面插入一欄，欄名是 name"""
        self._widths[title] = self._width(title) + 1
        for index, row in enumerate(self._tabs[title]):
            row += [""] * (column - len(row))
            row.insert(column, name if index == 0 else "")

    def remove_column(self, title: str, column: int) -> None:
        """人刪掉第 column 欄（從 0 起算）"""
        self._widths[title] = self._width(title) - 1
        for row in self._tabs[title]:
            del row[column:column + 1]

    def cell_of(self, title: str, name: str, row: int) -> str:
        """欄名是 name 的那一欄、第 row 列（從 1 起算）是哪一格，例如 "H2" """
        return f"{chr(ord('A') + [str(cell) for cell in self._tabs[title][0]].index(name))}{row}"

    def type_row(self, title: str, row: Sequence[str]) -> None:
        """人在表格下面第一個空白列打一列，表格自動納入它"""
        tab = self._tabs[title]
        tab[:] = _trimmed(tab) + [[str(value) for value in row]]
        self._table_ends[title] = max(self._table_ends.get(title, 0), len(tab))

    def type_cells(self, title: str, **cells: str) -> None:
        """同 type_row，只填這幾欄（欄名 → 內容）"""
        header = [str(name) for name in self._tabs[title][0]]
        assert set(cells) <= set(header), set(cells) - set(header)
        self.type_row(title, [cells.get(name, "") for name in header])

    def copy_row(self, title: str, number: int) -> None:
        """人複製第 number 列（從 1 起算）、貼在表格下面第一個空白列：編號、連結與底色都跟著"""
        tab = self._tabs[title]
        tab[:] = _trimmed(tab) + [list(tab[number - 1])]
        self._table_ends[title] = max(self._table_ends.get(title, 0), len(tab))

    def remove_row(self, title: str, number: int) -> None:
        """人刪掉第 number 列（從 1 起算）"""
        del self._tabs[title][number - 1]
        if title in self._table_ends:
            self._table_ends[title] -= 1

    def sort_rows(self, title: str, column: int, reverse: bool = False) -> None:
        """人依第 column 欄（從 0 起算）排序，標題列不動，連結跟著那一列"""
        tab = self._tabs[title]
        tab[1:] = sorted(tab[1:], key=lambda row: row[column] if column < len(row) else "", reverse=reverse)

    def page(self, title: str) -> NewPage:
        """一頁給人看的工作表建立時的樣子（欄的呈現、欄名的說明）"""
        return self._pages[title]

    def table_end(self, title: str) -> int:
        """一頁的表格現在到第幾列（從 1 起算，含欄名列）"""
        return self._table_ends[title]

    def append_by_another_computer(self, title: str, row: Sequence[str]) -> None:
        """另一台電腦在工作表最後一列有內容的列之後新增一列"""
        tab = self._tabs[title]
        tab[:] = _trimmed(tab) + [[str(value) for value in row]]

    def fail_write(self, number: int, kind: CatalogErrorKind, applied: bool = False) -> None:
        """從現在起第 number 次 write_cells（從 1 起算）丟出 kind 類的錯誤；applied 時照常寫入之後才丟出（回應沒收到）"""
        self._write_failures[self._writes_sent + number] = (kind, applied)

    def before_each_write(self, change: Callable[[], None]) -> None:
        """之後每次寫入生效之前，另一台電腦先做 change（例如在同一張紀錄表新增一列；不算這邊的請求）"""
        self._before_writes.append(change)

    def tabs(self) -> List[str]:
        """所有工作表的名稱"""
        return list(self._tabs)

    def frozen_rows(self, title: str) -> int:
        """工作表凍結了幾列"""
        return self._frozen.get(title, 0)

    def is_hidden(self, title: str) -> bool:
        """工作表是不是隱藏的"""
        return title in self._hidden

    def is_warned(self, title: str) -> bool:
        """改這張工作表會不會跳出編輯警告"""
        return title in self._warned

    def visible_tabs(self) -> List[str]:
        """人看得到的工作表的名稱，依先後"""
        return [title for title in self._tabs if title not in self._hidden]

    def show_tab(self, title: str) -> None:
        """人取消隱藏一張工作表"""
        self._hidden.discard(title)

    def move_tab(self, title: str, index: int) -> None:
        """把一張工作表排到第 index 張（從 0 起算）"""
        tabs = [(name, rows) for name, rows in self._tabs.items() if name != title]
        tabs.insert(index, (title, self._tabs[title]))
        self._tabs = dict(tabs)

    def menu(self, title: str, name: str) -> Optional[Tuple[str, str]]:
        """一頁叫 name 的那一欄的選單取自哪張工作表的哪一欄；那張工作表被刪掉、選單還沒重設時為 None"""
        new_page = self._pages[title]
        column = next(column for column, head in zip(new_page.page.columns, new_page.header) if head.text == name)
        return None if title in self._lost_menus else column.menu

    def choices(self, title: str, name: str) -> List[str]:
        """一頁叫 name 的那一欄的固定選項"""
        return next(list(column.choices) for column in self._pages[title].header if column.text == name)

    # --- 試算表關口 ---

    def read_ranges(self, ranges: Sequence[str]) -> List[List[List[str]]]:
        """讀多個範圍；任一工作表不存在時整個請求失敗"""
        return self._request(lambda: [self._read(text) for text in ranges])

    def read_linked(self, ranges: Sequence[str]) -> List[List[List[LinkedText]]]:
        """讀多個範圍連同每一格的連結；任一工作表不存在時整個請求失敗"""
        return self._request(lambda: [
            [[LinkedText(str(cell), getattr(cell, "url", ""), getattr(cell, "formula", False)) for cell in row]
             for row in self._read(text)] for text in ranges
        ])

    def opened(self, spreadsheet_id: str) -> "FakeSheets":
        """連著另一份試算表的關口；沒有那一份時，之後的請求都找不到"""
        return self._google.spreadsheets.get(spreadsheet_id) or FakeSheets(self._google, spreadsheet_id or "nothing")

    def connected(self) -> "ConnectedSheets":
        """一台電腦連著這份試算表的關口：各自記得上次讀到時換過幾次版面，兩台同時換時後到的那一台失敗"""
        return ConnectedSheets(self)

    def _request(self, handle: Callable[[], object]) -> object:
        """執行一次請求；這份試算表不在 Drive 上（或在垃圾桶裡刪掉了）時找不到"""
        def reach():
            """先看得到這份試算表"""
            if self._id and self._google.spreadsheets.get(self._id) is not self:
                raise CatalogError(CatalogErrorKind.NOT_FOUND, "Requested entity was not found.")
            return handle()
        return self._google.request(reach, "sheets")

    def _width(self, title: str) -> int:
        """工作表有幾欄；測試直接放進更寬的內容時照內容"""
        return self._widths.get(title, max(_COLUMNS, *(len(row) for row in self._tabs[title]), 0))

    def write_cells(self, write: SheetWrite, layouts: Optional[int] = None, marked: Optional[int] = None) -> None:
        """一次建立工作表（已有同名的時失敗）、改多個範圍、插入與刪掉列（列號都以送出前的為準），再把新列接在各工作表
        最後一列有內容的列之後（有表格的填進表格的第一個空白列，沒有空白列時表格變長），並重設選單、隱藏與排列工作表，
        全成或全不成

        Args:
            write: 要送出的改動
            layouts: 寫的這台電腦讀到時換過幾次版面（ConnectedSheets）；省略時不核對
            marked: 同上，讀到時帶著記號寫過幾次
        """
        self._writes_sent += 1
        if self._writes_sent in self._write_failures:
            kind, applied = self._write_failures.pop(self._writes_sent)
            self._google.fail_at(self._google.requests + 1, kind, applied=applied)

        def handle():
            """寫入；中途有一項不對時，做了的都不算"""
            self._another_computer_writes()
            before = {name: _copied(value) for name, value in vars(self).items() if isinstance(value, (dict, set))}
            try:
                if write.moves_columns and layouts is not None and layouts != self.layouts:
                    raise CatalogError(CatalogErrorKind.OTHER, "A named range with the given ID already exists.")
                if write.guarded and marked is not None and marked != self.marked:
                    raise CatalogError(CatalogErrorKind.OUTRUN, "No named range with the given ID exists.")
                apply()
                self.layouts += write.moves_columns
                self.marked += write.guarded
            except CatalogError:
                vars(self).update(before)
                raise
            self.touch()

        def apply():
            """先確認每張工作表都在，才逐格寫、由下往上刪列、接上新列"""
            for title, name in write.renames.items():
                if name in self._tabs:
                    raise CatalogError(CatalogErrorKind.OTHER, f"A sheet with the name \"{name}\" already exists.")
                self._tab(title)
                self.rename_tab(title, name)
            targets = [(_parse_range(text), values) for text, values in write.cells]
            created = [sheet.title for sheet in write.new_sheets] + [new_page.page.title for new_page in write.new_pages]
            for title in created:
                if title in self._tabs:
                    raise CatalogError(CatalogErrorKind.OTHER, f"A sheet with the name \"{title}\" already exists.")
            arranged = [*write.layout.hide, *write.layout.warn, *write.layout.order]
            arranged += [changed.page.title for changed in (*write.menus, *write.columns)]
            arranged += [sheet for sheet, *_ in (*write.rooms, *write.wider)]
            for sheet in [target[0] for target, _values in targets] + [
                change[0] for change in (*write.appends, *write.deletes, *write.inserts, *write.marks)
            ] + arranged:
                if sheet not in created:
                    self._tab(sheet)
            for move in write.columns:
                self._change_columns(move)
            for sheet, at, count in write.rooms:
                for _column in range(count):
                    self.insert_column(sheet, at)
            for sheet, count in write.wider:
                self._widths[sheet] = self._width(sheet) + count
            self._tabs.update({sheet.title: [] for sheet in write.new_sheets})
            for sheet in write.new_sheets:
                if sheet.hidden:
                    self._hidden.add(sheet.title)
                    self._warned.add(sheet.title)
            for (sheet, row, col, _, _), values in targets:
                for i, line in enumerate(values):
                    if col + len(line) > self._width(sheet):
                        raise CatalogError(CatalogErrorKind.OTHER, f"'{sheet}' exceeds grid limits: {self._width(sheet)} columns")
                    for j, value in enumerate(line):
                        self._put(self._tabs[sheet], row + i, col + j, _stored(value))
            for sheet, row, col, marked in write.marks:
                tab = self._tabs[sheet]
                self._put(tab, row - 1, col, tab[row - 1][col] if row <= len(tab) and col < len(tab[row - 1]) else "")
                tab[row - 1][col] = _styled(str(tab[row - 1][col]), tab[row - 1][col], marked)
            self._move_rows(write.deletes, write.inserts)
            for sheet, rows in write.appends:
                self._append(sheet, [[_stored(value) for value in row] for row in rows])
            for new_page in write.new_pages:
                self._add_page(new_page)
            for changed in write.menus:
                self._pages[changed.page.title] = replace(self._pages[changed.page.title], header=changed.header)
                self._lost_menus.discard(changed.page.title)
            self._arrange(write.layout)
            self.writes.append(
                [(text, [list(line) for line in values]) for text, values in write.cells]
                + [(f"'{sheet}'!{row}:{row}", []) for sheet, row in write.deletes]
                + [(f"'{sheet}'!{after}:{after}", [list(row) for row in rows]) for sheet, after, rows in write.inserts]
                + [(f"'{sheet}'!A:A", [list(row) for row in rows]) for sheet, rows in write.appends]
                + [(f"'{new_page.page.title}'!A1", [list(row) for row in new_page.rows]) for new_page in write.new_pages]
            )
        self._request(handle)

    def _change_columns(self, move: ColumnMove) -> None:
        """既有的一頁刪掉幾欄（由右往左）、插進幾欄（由左往右）：每一列的連結、底色與人加在旁邊的欄都跟著移

        照 Google，插在表格裡面的才成為表格的一欄，所以插在最後一欄之後的當成錯誤；表格的欄名要另外寫。
        """
        title = move.page.title
        last = len(move.page.columns) - 1
        if any(index >= last for index in move.added):
            raise CatalogError(CatalogErrorKind.OTHER, "a column inserted after the table does not join it")
        for index in sorted(move.removed, reverse=True):
            self.remove_column(title, index)
        for index in sorted(move.added):
            self.insert_column(title, index)
        self._pages[title] = replace(self._pages[title], page=move.page)

    def _arrange(self, layout: LayoutChange) -> None:
        """隱藏、設編輯警告與排列工作表；照 Google，不能把每一張都藏起來"""
        if set(self._tabs) <= self._hidden | set(layout.hide):
            raise CatalogError(CatalogErrorKind.OTHER, "You can't hide all the sheets in a document.")
        self._hidden.update(layout.hide)
        self._warned.update(layout.warn)
        for index, title in enumerate(layout.order):
            self.move_tab(title, index)

    def _move_rows(self, deletes: Sequence[Tuple[str, int]], inserts: Sequence[tuple]) -> None:
        """照 write_requests 的先後由下往上插入，再由下往上刪列，列號都以送出前的為準；表格跟著變短或變長

        照 Google，插在表格最後一列之後的不算在表格裡。
        """
        moves = [(after, sheet, rows) for sheet, after, rows in sorted(inserts, key=lambda insert: -insert[1])] + [
            (row - 1 + sum(len(rows) for name, after, rows in inserts if name == sheet and after < row), sheet, None)
            for sheet, row in sorted(set(deletes), key=lambda delete: -delete[1])
        ]
        for index, sheet, rows in moves:
            if sheet in self._table_ends and index < self._table_ends[sheet]:
                self._table_ends[sheet] += len(rows) if rows else -1
                if self._table_ends[sheet] < 2:
                    raise CatalogError(CatalogErrorKind.OTHER, "a table must keep at least one row of data")
            if rows is None:
                del self._tabs[sheet][index:index + 1]
            else:
                self._tabs[sheet][index:index] = [[_stored(value) for value in row] for row in rows]

    def _append(self, sheet: str, rows: List[List[str]]) -> None:
        """接上新列：沒有表格的接在最後一列有內容的列之後，有表格的從表格的第一個空白列填起，不夠時插入新的列"""
        tab = self._tabs[sheet]
        if sheet not in self._table_ends:
            tab[:] = _trimmed(tab) + rows
            return
        for row in rows:
            end = self._table_ends[sheet]
            tab += [[] for _ in range(end - len(tab))]
            blank = next((index for index in range(1, end) if not any(tab[index])), None)
            if blank is None:
                tab.insert(end, row)
                self._table_ends[sheet] += 1
            else:
                tab[blank] = row

    def _add_page(self, new_page: NewPage) -> None:
        """建立一頁給人看的工作表：排在指定的位置，表格至少有一列資料"""
        title = new_page.page.title
        if title in self._tables.values():
            raise CatalogError(CatalogErrorKind.OTHER, f"A table with the name \"{title}\" already exists.")
        self._tables[title] = title
        rows = [[_stored(cell) for cell in row] for row in (new_page.header, *new_page.rows)]
        tabs = list(self._tabs.items())
        tabs.insert(new_page.index, (title, rows))
        self._tabs = dict(tabs)
        self._widths[title] = len(new_page.page.columns) + 1
        self._pages[title] = new_page
        self._table_ends[title] = max(len(rows), 2)

    def sheet_titles(self) -> List[str]:
        """列出所有工作表的名稱"""
        return self._request(lambda: list(self._tabs))

    def sheet_states(self) -> List[SheetState]:
        """列出所有工作表，連同是不是隱藏的、設了編輯警告沒有、表格叫什麼"""
        return self._request(lambda: [
            SheetState(
                title, title in self._hidden, title in self._warned, self._tables.get(title, ""), self._width(title),
                self._sheet_id(title),
            )
            for title in self._tabs
        ])

    def _sheet_id(self, title: str) -> str:
        """一張工作表的 ID"""
        if title not in self._sheet_ids:
            self._ids_given += 1
            self._sheet_ids[title] = str(self._ids_given)
        return self._sheet_ids[title]

    def create_spreadsheet(self, title: str, sheets: Mapping[str, Sequence[Sequence[str]]]) -> str:
        """建立新的試算表（放在 Drive 的根資料夾）：每張工作表有一開始的列並凍結標題列；這個關口連著的那份不受影響"""
        def handle():
            """在 Drive 根資料夾放一個試算表檔，寫好它的工作表"""
            file_id = self._google.add_spreadsheet(title)
            if not self._google.sheets._id:
                self._google.spreadsheets[file_id] = self._google.sheets
                self._google.sheets._id = file_id
            created = self._google.spreadsheets[file_id]
            created._tabs = {name: [[str(value) for value in row] for row in rows] for name, rows in sheets.items()}
            created._frozen = {name: 1 for name in sheets}
            created._hidden, created._warned, created._pages = set(), set(), {}
            created._table_ends, created._tables, created._widths = {}, {}, {}
            return file_id
        return self._google.request(handle, "sheets")

    def _another_computer_writes(self) -> None:
        """寫入生效之前，套用另一台電腦的改動（before_each_write）"""
        for change in self._before_writes:
            change()

    def _tab(self, title: str) -> List[List[str]]:
        """取工作表；不存在時照 Google 回 400"""
        if title not in self._tabs:
            raise CatalogError(CatalogErrorKind.OTHER, f"Unable to parse range: '{title}'")
        return self._tabs[title]

    def _read(self, text: str) -> List[List[str]]:
        """讀一個範圍"""
        sheet, start_row, start_col, end_row, end_col = _parse_range(text)
        rows = self._tab(sheet)
        last_row = len(rows) - 1 if end_row is None else end_row
        selected = []
        for row in rows[start_row:last_row + 1]:
            stop = len(row) if end_col is None else end_col + 1
            selected.append(list(row[start_col:stop]))
        return _trimmed(selected)

    @staticmethod
    def _put(tab: List[List[str]], row: int, col: int, value: str) -> None:
        """寫一格，不足的列與欄補空字串；底色照舊（同 Google：打字與寫入值不改格式）"""
        while len(tab) <= row:
            tab.append([])
        line = tab[row]
        while len(line) <= col:
            line.append("")
        line[col] = _styled(value, value, True) if getattr(line[col], "marked", False) else value


class ConnectedSheets:
    """一台電腦連著一份試算表的關口：內容在 FakeSheets，自己只記上次列出工作表時換過幾次版面、帶著記號寫過幾次"""

    def __init__(self, sheets: FakeSheets):
        """
        Args:
            sheets: 連著哪一份
        """
        self._sheets, self._layouts, self._marked = sheets, 0, 0

    def __getattr__(self, name: str):
        """其他的都是那一份試算表的"""
        return getattr(self._sheets, name)

    def sheet_states(self) -> List[SheetState]:
        """列出所有工作表，記下換過幾次版面、帶著記號寫過幾次"""
        states = self._sheets.sheet_states()
        self._layouts, self._marked = self._sheets.layouts, self._sheets.marked
        return states

    def sheet_titles(self) -> List[str]:
        """同 sheet_states，只要名稱"""
        return [sheet.title for sheet in self.sheet_states()]

    def opened(self, spreadsheet_id: str) -> "ConnectedSheets":
        """同一台電腦連著另一份"""
        return self._sheets.opened(spreadsheet_id).connected()

    def write_cells(self, write: SheetWrite) -> None:
        """寫入；讀到之後別台電腦換過版面時照舊的欄號插欄的、別台寫過時帶著記號的，整個失敗"""
        self._sheets.write_cells(write, self._layouts, self._marked)


def _copied(value):
    """一份內容的複本：改了原本的，它不會跟著變"""
    if isinstance(value, dict):
        return {key: _copied(each) for key, each in value.items()}
    if isinstance(value, list):
        return [_copied(each) for each in value]
    return set(value) if isinstance(value, set) else value


@dataclass
class _DriveItem:
    """假 Drive 上的一個檔案或資料夾；檔案的每次內容是一個版本（revisions，最後一個是目前的內容）"""

    id: str
    name: str
    mime_type: str
    parents: List[str]
    revisions: List[Tuple[str, bytes]] = field(default_factory=list)
    # 人（或泠靈）把它丟進垃圾桶了；上層資料夾被丟掉的看 trashed
    thrown_away: bool = False
    # 什麼時候改過（RFC 3339）
    modified: str = "2026-12-01T00:00:00.000Z"
    kept: set = field(default_factory=set)
    # 別人分享給這個帳號的（在「與我共用」裡）
    shared: bool = False
    # Drive 上全部的檔案與資料夾，看上層資料夾用
    others: Mapping[str, "_DriveItem"] = field(default_factory=dict, repr=False)

    @property
    def trashed(self) -> bool:
        """在垃圾桶裡：自己或上層的資料夾被丟掉了（files 的 trashed 兩種都算）"""
        return self.thrown_away or any(self.others[parent].trashed for parent in self.parents if parent in self.others)

    @property
    def content(self) -> bytes:
        """目前的內容"""
        return self.revisions[-1][1] if self.revisions else b""

    def as_file(self) -> DriveFile:
        """以關口回傳的形狀呈現"""
        if self.mime_type.startswith("application/vnd.google-apps."):
            return DriveFile(
                self.id, self.name, self.mime_type, tuple(self.parents), trashed=self.trashed, modified=self.modified,
            )
        return DriveFile(
            self.id, self.name, self.mime_type, tuple(self.parents), hashlib.md5(self.content).hexdigest(),
            self.revisions[-1][0] if self.revisions else "", self.trashed, self.modified,
        )


class FakeDrive:
    """記憶體裡的 Drive：實作 Drive 關口"""

    def __init__(self, google: FakeGoogle):
        """空的 Drive

        Args:
            google: 計請求與排定錯誤的假 Google
        """
        self._google = google
        self._items: Dict[str, _DriveItem] = {}
        self._ids = (f"drive-{n}" for n in itertools.count(1))
        self._generated = (f"gen-{n}" for n in itertools.count(1))
        self._revision_ids = (f"rev-{n}" for n in itertools.count(1))
        # generate_ids 發出、還沒用掉的 ID（以指定 ID 建檔只收這些，照 Drive 的規定）
        self._issued: set = set()
        # 第幾次上傳要丟出的錯誤（fail_upload）與已經上傳了幾次
        self._upload_failures: Dict[int, Tuple[CatalogErrorKind, bool]] = {}
        self._uploads = 0
        # 第幾次建資料夾要丟出的錯誤（fail_create_folder）與已經建了幾次
        self._folder_failures: Dict[int, Tuple[CatalogErrorKind, bool]] = {}
        self._folders_created = 0
        # 第幾次複製要丟出的錯誤（fail_copy）與已經複製了幾次
        self._copy_failures: Dict[int, Tuple[CatalogErrorKind, bool]] = {}
        self._copies = 0
        # 第幾次丟進垃圾桶要丟出的錯誤（fail_trash）與已經丟了幾次
        self._trash_failures: Dict[int, Tuple[CatalogErrorKind, bool]] = {}
        self.fail_renames: Optional[CatalogErrorKind] = None  # 改名一律這樣失敗
        self.fail_contents: Optional[CatalogErrorKind] = None  # 上傳、換內容一律這樣失敗
        self.locked: set = set()  # 別人的檔，只能看：改名、搬移都不讓
        self.when_moved: Callable[[str], None] = lambda _file_id: None  # 改好名稱、搬好一個之後先做這件事：在這時候斷電
        self._trashings = 0
        # 下載時內容壞掉的檔、下載舊版本時壞掉的檔（corrupt_downloads）
        self._corrupt, self._corrupt_revisions = set(), set()
        # 下載過的檔，依先後；失敗的不記
        self.downloaded: List[str] = []
        self.page_size = 100

    # --- 測試直接操作（不算請求）---

    def add_folder(self, name: str, parent: str = ROOT, shared: bool = False) -> str:
        """建立資料夾，回傳 ID；shared 時是別人分享給這個帳號的（在「與我共用」裡）"""
        item_id = self._add(name, DRIVE_FOLDER_MIME, parent, b"")
        self._items[item_id].shared = shared
        return item_id

    def add_file(
        self, name: str, parent: str = ROOT, content: bytes = b"%PDF", mime_type: str = DRIVE_PDF_MIME,
        shared: bool = False,
    ) -> str:
        """建立檔案（預設是 PDF），回傳 ID；shared 時是別人分享給這個帳號的（在「與我共用」裡）"""
        item_id = self._add(name, mime_type, parent, content)
        self._items[item_id].shared = shared
        return item_id

    def move(self, file_id: str, folder_id: str) -> None:
        """有人把檔案搬到另一個資料夾"""
        self._items[file_id].parents = [folder_id]

    def call(self, file_id: str, name: str) -> None:
        """有人替檔案或資料夾取了名稱"""
        self._items[file_id].name = name

    def trash(self, file_id: str) -> None:
        """把檔案或資料夾丟進垃圾桶；資料夾裡面的也跟著在垃圾桶裡"""
        self._items[file_id].thrown_away = True

    def change_at(self, file_id: str, modified: str) -> None:
        """檔案上次是在什麼時候改的（RFC 3339）"""
        self._items[file_id].modified = modified

    def move(self, file_id: str, folder_id: str) -> None:
        """有人把檔案搬到另一個資料夾"""
        self._items[file_id].parents = [folder_id]

    def is_trashed(self, file_id: str) -> bool:
        """檔案是否在垃圾桶裡"""
        return self._items[file_id].trashed

    def was_thrown(self, file_id: str) -> bool:
        """有人直接丟掉它；跟著上層的資料夾在垃圾桶裡的不算"""
        return self._items[file_id].thrown_away

    def file(self, file_id: str) -> DriveFile:
        """檔案目前的樣子"""
        return self._items[file_id].as_file()

    def children(self, folder_id: str) -> List[DriveFile]:
        """資料夾裡不在垃圾桶的檔案與資料夾"""
        folder_id = _real_id(folder_id)
        return [item.as_file() for item in self._items.values() if folder_id in item.parents and not item.trashed]

    def everything(self) -> List[DriveFile]:
        """Drive 上全部的檔案與資料夾，含垃圾桶裡的（比對前後有沒有改動用）"""
        return [item.as_file() for item in self._items.values()]

    def content(self, file_id: str) -> bytes:
        """檔案目前的內容"""
        return self._items[file_id].content

    def revisions(self, file_id: str) -> List[str]:
        """檔案各次內容的版本 ID，由舊到新"""
        return [revision for revision, _ in self._items[file_id].revisions]

    def purge_revision(self, file_id: str, revision_id: str) -> None:
        """Drive 清掉了檔案的一個舊版本（超過約 30 天或不在最近 100 個版本裡）"""
        item = self._items[file_id]
        item.revisions = [(revision, content) for revision, content in item.revisions if revision != revision_id]

    def kept_revisions(self, file_id: str) -> List[str]:
        """檔案設成永久保留的版本 ID，由舊到新"""
        item = self._items[file_id]
        return [revision for revision, _ in item.revisions if revision in item.kept]

    def set_content(self, file_id: str, content: bytes) -> None:
        """換掉檔案的內容（例如另一台電腦在 Drive 網頁上傳了新版本），成為新的版本"""
        self._items[file_id].revisions.append((next(self._revision_ids), content))

    def fail_upload(self, number: int, kind: CatalogErrorKind, applied: bool = False) -> None:
        """第 number 次上傳（upload，從 1 起算）丟出 kind 類的錯誤；applied 時照常上傳之後才丟出（回應沒收到）"""
        self._upload_failures[number] = (kind, applied)

    def mend_uploads(self) -> None:
        """排好的上傳失敗都不要了"""
        self._upload_failures.clear()

    def fail_create_folder(self, number: int, kind: CatalogErrorKind, applied: bool = False) -> None:
        """第 number 次建資料夾（create_folder，從 1 起算）丟出 kind 類的錯誤；applied 時照常建好之後才丟出（回應沒收到）"""
        self._folder_failures[number] = (kind, applied)

    def fail_copy(self, number: int, kind: CatalogErrorKind, applied: bool = False) -> None:
        """第 number 次複製（copy，從 1 起算）丟出 kind 類的錯誤；applied 時照常複製之後才丟出（回應沒收到）"""
        self._copy_failures[number] = (kind, applied)

    def fail_trash(self, number: int, kind: CatalogErrorKind, applied: bool = False) -> None:
        """第 number 次丟進垃圾桶（move_to_trash，從 1 起算）丟出 kind 類的錯誤；applied 時照常丟之後才丟出（回應沒收到）"""
        self._trash_failures[number] = (kind, applied)

    def corrupt_downloads(self, file_id: str, revisions: bool = False) -> None:
        """之後下載這個檔收到的內容跟它的 md5Checksum 不符（扮演傳輸途中壞掉）；revisions 時改成下載它的舊版本才壞"""
        (self._corrupt_revisions if revisions else self._corrupt).add(file_id)

    def mend_downloads(self) -> None:
        """之後下載的內容都是好的"""
        self._corrupt.clear()
        self._corrupt_revisions.clear()

    def delete_forever(self, file_id: str) -> None:
        """人從垃圾桶永久刪掉一個檔，之後找不到"""
        del self._items[file_id]

    def files_named(self, name: str) -> List[DriveFile]:
        """名稱是 name、不在垃圾桶的檔案（不分資料夾）"""
        return [item.as_file() for item in self._items.values() if item.name == name and not item.trashed]

    # --- Drive 關口 ---

    def list_files(self, query: str, page_token: str = "") -> DriveListing:
        """依查詢字串列出一頁檔案（依名稱排序）"""
        def handle():
            """篩選、依名稱排序後切出這一頁"""
            matches = _parse_query(query)
            found = sorted(
                (item for item in self._items.values() if matches(item)), key=lambda item: item.name,
            )
            start = int(page_token or 0)
            page = found[start:start + self.page_size]
            following = start + self.page_size
            next_token = str(following) if following < len(found) else ""
            return DriveListing([item.as_file() for item in page], next_token)
        return self._google.request(handle)

    def get_file(self, file_id: str) -> DriveFile:
        """取檔案的中繼資料；根資料夾（真正的 ID 或別名）回它真正的 ID，沒有這個檔時找不到"""
        def handle():
            """根資料夾不在檔案清單裡，另外回應"""
            if _real_id(file_id) == ROOT:
                return DriveFile(ROOT, ROOT_NAME, DRIVE_FOLDER_MIME)
            return self._item(file_id).as_file()
        return self._google.request(handle)

    def create_folder(self, name: str, parent: str, file_id: str = "") -> DriveFile:
        """在 parent 裡建立資料夾；給了 file_id 時以它為 ID（那個 ID 已有檔案時回 409）"""
        self._folders_created += 1
        if self._folders_created in self._folder_failures:
            kind, applied = self._folder_failures.pop(self._folders_created)
            self._google.fail_at(self._google.requests + 1, kind, applied=applied)

        def handle():
            """確認上層資料夾存在後建立"""
            if _real_id(parent) != ROOT:
                self._item(parent)
            return self._items[self._add(name, DRIVE_FOLDER_MIME, parent, b"", self._claim(file_id))].as_file()
        return self._google.request(handle)

    def generate_ids(self, count: int) -> List[str]:
        """發出 count 個之後可以拿來建檔的 ID；同 Drive，一次最多 1000 個"""
        def handle():
            """發 ID 並記下"""
            if not 1 <= count <= 1000:
                raise CatalogError(CatalogErrorKind.OTHER, f"generateIds count {count} is out of range")
            ids = [next(self._generated) for _ in range(count)]
            self._issued.update(ids)
            return ids
        return self._google.request(handle)

    def upload(self, file_id: str, name: str, parent: str, content: bytes) -> DriveFile:
        """以預先要到的 ID 上傳一個 PDF；那個 ID 已有檔案時回 409"""
        self._uploads += 1
        if self._uploads in self._upload_failures:
            kind, applied = self._upload_failures.pop(self._uploads)
            self._google.fail_at(self._google.requests + 1, kind, applied=applied)

        def handle():
            """確認上層資料夾存在後建立"""
            if self.fail_contents is not None:
                raise CatalogError(self.fail_contents, "cannot upload")
            if _real_id(parent) != ROOT:
                self._item(parent)
            return self._items[self._add(name, DRIVE_PDF_MIME, parent, content, self._claim(file_id))].as_file()
        return self._google.request(handle)

    def copy(self, source_id: str, file_id: str, name: str, parent: str) -> DriveFile:
        """以預先要到的 ID 把檔複製到 parent 裡（內容是原檔目前的內容，原檔不動）；那個 ID 已有檔案時回 409"""
        self._copies += 1
        if self._copies in self._copy_failures:
            kind, applied = self._copy_failures.pop(self._copies)
            self._google.fail_at(self._google.requests + 1, kind, applied=applied)

        def handle():
            """確認原檔與上層資料夾存在後建立複本"""
            source = self._item(source_id)
            if _real_id(parent) != ROOT:
                self._item(parent)
            return self._items[self._add(name, source.mime_type, parent, source.content, self._claim(file_id))].as_file()
        return self._google.request(handle)

    def update_content(
        self, file_id: str, content: bytes, name: str = "", add_parent: str = "", remove_parents: Sequence[str] = (),
    ) -> DriveFile:
        """換掉內容（新的版本），同時改名與搬移"""
        def handle():
            """確認檔案與目標資料夾存在後更新"""
            if self.fail_contents is not None:
                raise CatalogError(self.fail_contents, "cannot upload")
            item = self._item(file_id)
            if add_parent and _real_id(add_parent) != ROOT:
                self._item(add_parent)
            item.revisions.append((next(self._revision_ids), content))
            self._relocate(item, name, add_parent, remove_parents)
            return item.as_file()
        return self._google.request(handle)

    def rename_or_move(self, file_id: str, name: str = "", add_parent: str = "", remove_parents: Sequence[str] = ()) -> None:
        """改名、搬到 add_parent 並離開 remove_parents（一次請求）"""
        def handle():
            """確認檔案與目標資料夾存在後改名、搬移"""
            item = self._item(file_id)
            if name and self.fail_renames is not None:
                raise CatalogError(self.fail_renames, "cannot rename")
            if file_id in self.locked:
                raise CatalogError(CatalogErrorKind.NO_PERMISSION, "read only")
            if add_parent and _real_id(add_parent) != ROOT:
                self._item(add_parent)
            self._relocate(item, name, add_parent, remove_parents)
        self._google.request(handle)
        self.when_moved(file_id)

    def move_to_trash(self, file_id: str) -> None:
        """把檔案丟進垃圾桶；沒有這個檔時找不到"""
        self._trashings += 1
        if self._trashings in self._trash_failures:
            kind, applied = self._trash_failures.pop(self._trashings)
            self._google.fail_at(self._google.requests + 1, kind, applied=applied)

        def handle():
            """標成在垃圾桶裡"""
            self._item(file_id).thrown_away = True
        self._google.request(handle)

    def take_out_of_trash(self, file_id: str) -> None:
        """從垃圾桶拿回來；上層的資料夾還在垃圾桶裡時，它也還在"""
        def handle():
            """不再是被丟掉的"""
            self._item(file_id).thrown_away = False
        self._google.request(handle)

    def download(self, file_id: str) -> bytes:
        """下載檔案目前的內容；沒有這個檔時找不到"""
        def handle():
            """取內容；排定壞掉的檔多接一段"""
            content = self._item(file_id).content
            self.downloaded.append(file_id)
            return content + b" corrupted" if file_id in self._corrupt else content
        return self._google.request(handle)

    def list_revisions(self, file_id: str) -> List[DriveRevision]:
        """列出檔案還留著的版本，由舊到新；沒有這個檔時找不到"""
        def handle():
            """每個版本的 ID、MD5 與是否永久保留"""
            item = self._item(file_id)
            return [
                DriveRevision(revision, hashlib.md5(content).hexdigest(), revision in item.kept)
                for revision, content in item.revisions
            ]
        return self._google.request(handle)

    def keep_revision(self, file_id: str, revision_id: str, keep: bool) -> None:
        """設定版本要不要永久保留；版本已被清掉時找不到"""
        def handle():
            """記下或拿掉永久保留"""
            item = self._item(file_id)
            self._revision(item, revision_id)
            (item.kept.add if keep else item.kept.discard)(revision_id)
        self._google.request(handle)

    def download_revision(self, file_id: str, revision_id: str) -> bytes:
        """下載一個版本的內容；版本已被清掉時找不到，排定連舊版本都壞掉的多接一段"""
        return self._google.request(
            lambda: self._revision(self._item(file_id), revision_id) + (b" corrupted" if file_id in self._corrupt_revisions else b""),
        )

    @staticmethod
    def _revision(item: _DriveItem, revision_id: str) -> bytes:
        """取一個版本的內容；沒有時照 Drive 回 404"""
        for revision, content in item.revisions:
            if revision == revision_id:
                return content
        raise CatalogError(CatalogErrorKind.NOT_FOUND, f"Revision not found: {revision_id}.")

    @staticmethod
    def _relocate(item: _DriveItem, name: str, add_parent: str, remove_parents: Sequence[str]) -> None:
        """改名、加進 add_parent 並離開 remove_parents（根資料夾的別名換成真正的 ID）"""
        add_parent = _real_id(add_parent) if add_parent else ""
        remove_parents = [_real_id(parent) for parent in remove_parents]
        if name:
            item.name = name
        if add_parent or remove_parents:
            kept = [p for p in item.parents if p not in remove_parents]
            item.parents = kept + ([add_parent] if add_parent and add_parent not in kept else [])

    def _claim(self, file_id: str) -> str:
        """以指定 ID 建檔前的檢查：已有檔案時照 Drive 回 409，不是 generate_ids 發出的 ID 時回 400"""
        if not file_id:
            return ""
        if file_id in self._items:
            raise CatalogError(CatalogErrorKind.EXISTS, f"A file already exists with the provided ID: {file_id}.")
        if file_id not in self._issued:
            raise CatalogError(CatalogErrorKind.OTHER, f"The provided file ID is not usable: {file_id}.")
        self._issued.discard(file_id)
        return file_id

    def _item(self, file_id: str) -> _DriveItem:
        """取一個項目；沒有時照 Drive 回 404"""
        if file_id not in self._items:
            raise CatalogError(CatalogErrorKind.NOT_FOUND, f"File not found: {file_id}.")
        return self._items[file_id]

    def _add(self, name: str, mime_type: str, parent: str, content: bytes, item_id: str = "") -> str:
        """加一個項目（檔案有第一個版本），回傳 ID；沒給 ID 時自己編一個"""
        item_id = item_id or next(self._ids)
        revisions = [] if mime_type == DRIVE_FOLDER_MIME else [(next(self._revision_ids), content)]
        self._items[item_id] = _DriveItem(item_id, name, mime_type, [_real_id(parent)], revisions, others=self._items)
        return item_id


def _invalid_query(query: str) -> CatalogError:
    """查詢字串解析不了：Drive 回 400 Invalid Value"""
    return CatalogError(CatalogErrorKind.OTHER, f"Invalid Value: {query}")


def _tokens(query: str) -> List[Tuple[str, str]]:
    """把查詢字串切成（種類，內容）：字串值（"str"，已解開跳脫）或字詞（"word"）"""
    tokens = []
    i = 0
    while i < len(query):
        char = query[i]
        if char == " ":
            i += 1
        elif char in "()":
            tokens.append(("word", char))
            i += 1
        elif char == "'":
            value = []
            i += 1
            while True:
                if i >= len(query):
                    raise _invalid_query(query)
                if query[i] == "\\":
                    if i + 1 >= len(query) or query[i + 1] not in "\\'":
                        raise _invalid_query(query)
                    value.append(query[i + 1])
                    i += 2
                elif query[i] == "'":
                    i += 1
                    break
                else:
                    value.append(query[i])
                    i += 1
            tokens.append(("str", "".join(value)))
        else:
            end = i
            while end < len(query) and query[end] not in " '()":
                end += 1
            tokens.append(("word", query[i:end]))
            i = end
    return tokens


def _parse_query(query: str) -> Callable[[_DriveItem], bool]:
    """解析以 and 連接的條件：'<id>' in parents、name = '…'、mimeType = / != '…'、trashed = true / false、
    sharedWithMe = true / false，
    以及括號裡以 or 連接的這些條件（例如「('a' in parents or 'b' in parents) and trashed = false」）"""
    tokens = _tokens(query)
    matches, end = _parse_joined(tokens, 0, "and", query)
    if end != len(tokens):
        raise _invalid_query(query)
    return matches


def _parse_joined(
    tokens: List[Tuple[str, str]], i: int, joiner: str, query: str,
) -> Tuple[Callable[[_DriveItem], bool], int]:
    """從第 i 個字詞起解析以 joiner（and 或 or）連接的條件，回傳（比對函式，解析到的下一個位置）"""
    conditions = []
    while True:
        condition, i = _parse_condition(tokens, i, query)
        conditions.append(condition)
        if i < len(tokens) and tokens[i] == ("word", joiner):
            i += 1
            continue
        combine = all if joiner == "and" else any
        return (lambda item: combine(c(item) for c in conditions)), i


def _parse_condition(tokens: List[Tuple[str, str]], i: int, query: str) -> Tuple[Callable[[_DriveItem], bool], int]:
    """從第 i 個字詞起解析一個條件（或括號裡以 or 連接的條件），回傳（比對函式，下一個位置）"""
    if i < len(tokens) and tokens[i] == ("word", "("):
        group, i = _parse_joined(tokens, i + 1, "or", query)
        if i >= len(tokens) or tokens[i] != ("word", ")"):
            raise _invalid_query(query)
        return group, i + 1
    clause = tokens[i:i + 3]
    kinds = [kind for kind, _ in clause]
    values = [value for _, value in clause]
    if kinds == ["str", "word", "word"] and values[1:] == ["in", "parents"]:
        parent = _real_id(values[0])
        return (lambda item: parent in item.parents), i + 3
    if kinds == ["word", "word", "str"] and values[0] in ("name", "mimeType") and values[1] in ("=", "!="):
        attribute = "name" if values[0] == "name" else "mime_type"
        expected, equal = values[2], values[1] == "="
        return (lambda item: (getattr(item, attribute) == expected) == equal), i + 3
    if kinds == ["word", "word", "word"] and values[:2] == ["trashed", "="] and values[2] in ("true", "false"):
        wanted = values[2] == "true"
        return (lambda item: item.trashed == wanted), i + 3
    if kinds == ["word", "word", "word"] and values[:2] == ["sharedWithMe", "="] and values[2] in ("true", "false"):
        wanted = values[2] == "true"
        return (lambda item: item.shared == wanted), i + 3
    raise _invalid_query(query)
