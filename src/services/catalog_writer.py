# -*- coding: utf-8 -*-
"""
譜庫資料寫入試算表的唯一出口

譜庫服務（services/catalog_service.py）的每一次寫入都經 CatalogWriter.write：寫入前一刻讀要用的工作表、
由呼叫端給的 plan 看著讀到的內容把改動放進 CatalogBatch、最後以一個請求送出，全成或全不成。
plan 可以在好幾張工作表改格子、清空列、刪列與新增列，缺的標題與欄自動一起補上；列號一律以讀到的為準。
每次寫入都要一起更新的內容（給人看的頁）加在 write 裡，各個 plan 不必知道。
還沒有編號的列讀到的暫時的編號（core/catalog_numbering.py）不寫進去：放進 batch 時丟出「這一列還沒有編號」。

不經這裡的只有兩種寫入：建立新的譜庫目錄，與整列改寫標題的語言（理由見 docs/architecture/modules.md）。

請求數固定，不隨列數增加：讀一次、寫一次；有 optional 的工作表時先列出工作表名稱一次，還沒建立而要寫的在寫入的同一個請求裡建立。
達到用量上限時從讀取整個重來，等待期間別人改過也會照新的內容寫，所以 plan 可能執行好幾次。

使用範例：
    from services.catalog_writer import IDS, WHOLE, CatalogBatch, CatalogWriter
    writer = CatalogWriter(sheets, call, new_id)

    def plan(batch: CatalogBatch) -> str:
        rows = batch.tables[SHEET_PIECES]                        # 剛讀到的，含標題列；第 i 個是第 i + 1 列
        batch.set(SHEET_PIECES, 2, "title", "春江花月夜")          # 改一格
        batch.delete(SHEET_EDITIONS, 5)                          # 刪一列
        return batch.add(SHEET_COMPOSERS, {"name": "黃貽鈞"})     # 新增一列，交回抽好的 ID
    composer_id = writer.write(plan, {SHEET_PIECES: WHOLE, SHEET_EDITIONS: IDS, SHEET_COMPOSERS: IDS})
"""
from typing import Callable, Dict, List, Mapping, Optional, Set, Tuple, TypeVar

from core.catalog_constants import SHEET_HEADERS, SHEET_PIECES
from core.catalog_headers import header_locale, header_row, tables_locale
from core.catalog_numbering import require_numbered
from core.constants import LOCALE_EN
from services.catalog_ports import CellWrite, NewSheet, RowDelete, SheetsPort, sheet_range

T = TypeVar("T")

# 要讀工作表的哪些欄：全部、只有 ID 欄（只要找列號或抽不撞號的 ID；紀錄表越來越長，不整張讀）、只有標題列。
# 也可以寫別的欄（從 A 欄起，例如 "A:B"）；只讀幾欄時標題列照樣整列讀
WHOLE = "A:ZZ"
IDS = "A:A"
HEADER = "1:1"

_ID_COLUMN = "id"


def _column_letter(index: int) -> str:
    """從 0 起算的欄號轉成欄位字母（0 → A、26 → AA）"""
    letters = ""
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        letters = chr(ord("A") + remainder) + letters
    return letters


class CatalogBatch:
    """一次寫入要送出的全部改動，連同寫入前一刻讀到的內容；由 CatalogWriter.write 建立後交給 plan

    第一次寫到一張工作表時，它的標題列缺的欄（工作表還沒建立，或舊的譜庫目錄還沒有後來加的欄）一起補上，
    沿用那張工作表已有標題的語言；還沒有標題列的用譜庫已有的語言，不混用。
    """

    def __init__(self, tables: Dict[str, List[List[str]]], absent: Set[str], locale: str, new_id: Callable[[], str]):
        """
        Args:
            tables: 寫入前一刻讀到的各工作表（含標題列），還沒建立的不在裡面
            absent: 可以寫、但還沒建立的工作表
            locale: 譜庫標題列的語言
            new_id: 抽一個 ID 的函式（可能撞號）
        """
        self.tables = tables
        self.locale = locale
        self._absent = absent
        self._new_id = new_id
        self._taken: Dict[Tuple[str, str], Set[str]] = {}
        self._cells: List[CellWrite] = []
        self._adds: Dict[str, List[List[str]]] = {}
        self._deletes: List[RowDelete] = []
        self._touched: Set[str] = set()

    def set(self, sheet: str, row: int, column: str, value: str) -> None:
        """改既有一列的一格

        Args:
            sheet: 工作表名稱
            row: 從 1 起算的列號（標題列是 1），以讀到的為準
            column: 欄位名稱（見 SHEET_HEADERS）
            value: 新值，一律當成純文字
        """
        self._touch(sheet)
        require_numbered(str(value))
        letter = _column_letter(SHEET_HEADERS[sheet].index(column))
        self._cells.append((sheet_range(sheet, f"{letter}{row}"), [[str(value)]]))

    def clear(self, sheet: str, row: int) -> None:
        """清空既有的一列（刪掉這筆紀錄但不刪列，其他列的列號不變）"""
        self._touch(sheet)
        self._cells.append((sheet_range(sheet, f"A{row}"), [[""] * len(SHEET_HEADERS[sheet])]))

    def delete(self, sheet: str, row: int) -> None:
        """刪掉既有的一列；同一次寫入的其他列號仍以讀到的為準，不必自己往上移"""
        self._check_read(sheet)
        self._deletes.append((sheet, row))

    def add(self, sheet: str, record: Mapping[str, str]) -> str:
        """新增一列，由 Google 接在寫入那一刻的最後一列之後（讀與寫之間別人新增的列不會被蓋掉）

        Args:
            sheet: 工作表名稱
            record: 欄位名稱對值，沒給的欄空白；id 沒給時新抽一個（先以 new_id 抽好的在這裡給）

        Returns:
            這一列的 ID；沒有 id 欄的工作表為空字串
        """
        self._touch(sheet)
        headers = SHEET_HEADERS[sheet]
        values = {header: str(record.get(header, "")) for header in headers}
        if _ID_COLUMN in headers and not values[_ID_COLUMN]:
            values[_ID_COLUMN] = self.new_id(sheet)
        require_numbered(*values.values())
        self._adds.setdefault(sheet, []).append([values[header] for header in headers])
        return values.get(_ID_COLUMN, "")

    def new_id(self, sheet: str, column: str = _ID_COLUMN) -> str:
        """抽一個在 sheet 的 column 欄沒用過、這次也沒抽過的 ID（column 要在讀到的欄裡）

        互相參照的新列先抽好 ID，再各自以 add 新增。
        """
        self._check_read(sheet)
        if (sheet, column) not in self._taken:
            index = SHEET_HEADERS[sheet].index(column)
            self._taken[(sheet, column)] = {row[index] for row in self.tables.get(sheet, [])[1:] if len(row) > index}
        taken = self._taken[(sheet, column)]
        candidate = self._new_id()
        while candidate in taken:
            candidate = self._new_id()
        taken.add(candidate)
        return candidate

    def _touch(self, sheet: str) -> None:
        """第一次寫到這張工作表時補上標題列缺的欄"""
        self._check_read(sheet)
        if sheet in self._touched:
            return
        self._touched.add(sheet)
        rows = self.tables.get(sheet, [])
        present = rows[0] if rows else []
        headers = header_row(sheet, header_locale(sheet, present) or self.locale)
        if len(present) < len(headers):
            start = len(present)
            self._cells.append((sheet_range(sheet, f"{_column_letter(start)}1"), [headers[start:]]))

    def _check_read(self, sheet: str) -> None:
        """只能寫這次讀過的工作表：沒讀就不知道列號、標題與用過的 ID"""
        if sheet not in self.tables and sheet not in self._absent:
            raise ValueError(f"sheet {sheet} was not read before writing")


class CatalogWriter:
    """譜庫資料的寫入出口：讀、規劃、一個請求送出"""

    def __init__(self, sheets: SheetsPort, call: Callable[[Callable[[], object]], object], new_id: Callable[[], str]):
        """
        Args:
            sheets: 試算表關口
            call: 執行一次寫入，達到用量上限時等一下再整個重來（CatalogService._call）
            new_id: 抽一個 ID 的函式（可能撞號）
        """
        self._sheets = sheets
        self._call = call
        self._new_id = new_id

    def write(
        self, plan: Callable[[CatalogBatch], T], reads: Mapping[str, str], optional: Optional[Mapping[str, str]] = None,
    ) -> T:
        """寫入前一刻讀 reads 與 optional，執行 plan，把它放進 batch 的改動以一個請求送出；沒有改動時不送

        Args:
            plan: 看著 batch.tables 決定要改什麼；達到用量上限時會重新執行，丟出例外時什麼都不寫
            reads: 要讀的工作表 → 要讀的欄（WHOLE、IDS、HEADER 或例如 "A:B"）；不存在時讀取失敗
            optional: 同上，但舊的譜庫目錄可能還沒有的工作表：不存在時不在 batch.tables 裡，寫到時才建立

        Returns:
            plan 的回傳值

        Raises:
            CatalogError: 讀不到或寫不進去，什麼都沒改
        """
        def attempt() -> T:
            """讀、規劃、送出各一次"""
            batch = self._read(reads, optional or {})
            result = plan(batch)
            self._send(batch)
            return result
        return self._call(attempt)

    def _read(self, reads: Mapping[str, str], optional: Mapping[str, str]) -> CatalogBatch:
        """以一個請求讀要用的工作表；有 optional 時先列出工作表名稱（讀不存在的工作表會讓整個請求失敗），
        並多讀曲目工作表的標題列，新建的工作表才沿用得到譜庫的語言"""
        wanted = {**reads, **optional}
        absent: Set[str] = set()
        reference: Dict[str, str] = {}
        if optional:
            titles = set(self._sheets.sheet_titles())
            absent = set(optional) - titles
            if SHEET_PIECES in titles and SHEET_PIECES not in wanted:
                reference = {SHEET_PIECES: HEADER}
        present = {sheet: columns for sheet, columns in wanted.items() if sheet not in absent}
        tables = self._read_tables({**present, **reference})
        locale = tables_locale(tables) or LOCALE_EN
        return CatalogBatch({sheet: tables[sheet] for sheet in present}, absent, locale, self._new_id)

    def _read_tables(self, columns: Mapping[str, str]) -> Dict[str, List[List[str]]]:
        """以一個請求讀各工作表；只讀幾欄的也讀整列標題，第 i 個一律是第 i + 1 列"""
        ranges: List[str] = []
        for sheet, cells in columns.items():
            ranges += [sheet_range(sheet, c) for c in ([cells] if cells in (WHOLE, HEADER) else [HEADER, cells])]
        if not ranges:
            return {}
        values = iter(self._sheets.read_ranges(ranges))
        tables = {}
        for sheet, cells in columns.items():
            rows = next(values)
            if cells not in (WHOLE, HEADER):
                below = next(values)[1:]
                rows = (rows or [[]]) + below if below else rows
            tables[sheet] = rows
        return tables

    def _send(self, batch: CatalogBatch) -> None:
        """送出 batch 的全部改動（一個請求），連同建立寫到而還沒有的工作表"""
        if not batch._cells and not batch._adds and not batch._deletes:
            return
        missing = sorted(batch._touched & batch._absent, key=list(SHEET_HEADERS).index)
        self._sheets.write_cells(
            batch._cells, list(batch._adds.items()), batch._deletes, [NewSheet(sheet) for sheet in missing],
        )
