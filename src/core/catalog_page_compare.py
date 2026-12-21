# -*- coding: utf-8 -*-
"""
給人看的頁跟譜庫三方比對：頁上的每一格是人改的、譜庫改的，還是兩邊都改了

泠靈把寫進頁的內容記在「頁面紀錄」（PageRecord，頁上一列一筆，只記人改得了的欄）。讀到頁時每一格比三個值：
頁上的、上次寫的、譜庫現在的（compare_cell）：

- 只有譜庫不同：泠靈（或舊版泠靈）改的，把頁更新
- 只有頁不同：人改的，還沒收進；不蓋掉
- 兩邊改成不同的值，或沒有紀錄可以比：判斷不了；不蓋掉

算出來的欄不比，一律改回譜庫的值。列以編號認，不看在第幾列，人排序過照樣對得到；編號重複（複製一列來改）時，
跟上次寫的內容最像的是原本那筆，其餘跟編號空白的一樣是人新增的列（PageReading.added）。有紀錄而頁上沒有的是人刪掉的
（PageReading.missing）。新增的與刪掉的列都原樣留著，不補回、也不寫進去。

PageReading.changes 算出要讓頁跟譜庫一致的改動，只有變了的格子；新的一列插在同一首曲目的列旁邊，不重排既有的列。
這裡只吃資料、回傳資料，對每一頁（core/catalog_pages.py 的 Page）都一樣。

使用範例：
    from core.catalog_page_compare import PageReading
    reading = PageReading(OVERVIEW, grid, records)    # 頁上讀到的列（含欄名列）與這一頁的頁面紀錄
    changes = reading.changes(OVERVIEW.rows(content))
    if changes.touches_page: ...                       # 要改的格子、插入、新增與刪掉的列，與更新後的頁面紀錄
"""
import json
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Mapping, Optional, Sequence, Set, Tuple, Union

from core.catalog_pages import ID_COLUMN, LinkedText, Page, PageColumn, PageRow, drive_id_of

# 寫進頁的一格：連結欄是 LinkedText，其餘是文字
PageCell = Union[str, LinkedText]


class CellChange(Enum):
    """一格的三方比對結果"""
    NONE = "none"          # 頁跟譜庫相同
    CATALOG = "catalog"    # 只有譜庫不同：更新頁
    PAGE = "page"          # 只有頁不同：人改的
    BOTH = "both"          # 兩邊改成不同的值，或不知道上次寫的是什麼


def compare_cell(column: PageColumn, page: LinkedText, last: Optional[LinkedText], catalog: LinkedText) -> CellChange:
    """比對一格

    連結欄指到同一個 Drive 檔案或資料夾就算相同：人貼上同一個網址，或換成智慧型方塊，都不是改動。

    Args:
        column: 哪一欄
        page: 頁上的內容
        last: 上次寫進頁的內容；不知道時為 None
        catalog: 譜庫現在的內容
    """
    shown, written, wanted = (_identity(column, cell) if cell is not None else None for cell in (page, last, catalog))
    if shown == wanted:
        return CellChange.NONE
    if shown == written:
        return CellChange.CATALOG
    return CellChange.PAGE if written == wanted else CellChange.BOTH


def _identity(column: PageColumn, cell: LinkedText) -> str:
    """比對用的值：連結欄是 Drive ID，不是 Drive 的連結時是網址，都沒有時同其他欄是文字"""
    return (drive_id_of(cell) or cell.url or cell.text) if column.linked else cell.text


@dataclass(frozen=True)
class PageRecord:
    """上次寫進頁上一列的內容

    Attributes:
        id: 那一列的編號
        piece_id: 那一列屬於哪首曲目（那筆資料已經不在譜庫時也查得到）
        cells: 欄的鍵 → 上次寫的內容，只有人改得了的欄；不知道上次寫什麼的為 None
    """
    id: str
    piece_id: str = ""
    cells: Mapping[str, Optional[LinkedText]] = field(default_factory=dict)

    def content(self) -> str:
        """寫進頁面紀錄的 JSON：空白的欄不寫，連結是（文字，網址），不知道的是 null"""
        values = {
            key: None if cell is None else [cell.text, cell.url] if cell.url else cell.text
            for key, cell in self.cells.items() if cell is None or cell != LinkedText()
        }
        return json.dumps(values, ensure_ascii=False, separators=(",", ":"))

    @classmethod
    def parse(cls, page: Page, record_id: str, piece_id: str, content: str) -> "PageRecord":
        """讀回一筆頁面紀錄；內容看不懂時每一欄都當成不知道，不會因此蓋掉人改的內容"""
        editable = [column.key for column in page.columns if not column.computed and column.key != ID_COLUMN]
        try:
            values = json.loads(content)
            cells = {key: _parsed_cell(values.get(key, "")) for key in editable}
        except (ValueError, TypeError, AttributeError):
            cells = dict.fromkeys(editable)
        return cls(record_id, piece_id, cells)


def _parsed_cell(value: object) -> Optional[LinkedText]:
    """頁面紀錄 JSON 裡的一格"""
    if value is None:
        return None
    return LinkedText(*value) if isinstance(value, list) else LinkedText(str(value))


@dataclass(frozen=True)
class ShownRow:
    """頁上讀到的一列：從 1 起算的列號、編號（可能空白）與每一欄的內容"""
    number: int
    id: str
    cells: Mapping[str, LinkedText]


@dataclass
class PageChanges:
    """讓頁跟譜庫一致要做的改動，列號都以讀到的為準

    Attributes:
        cells: 要改的格子：（列號，從 0 起算的欄號，內容）
        inserts: 要插入的列：（插在第幾列之後，新的幾列）
        appends: 接在表格最後的新列
        deletes: 要刪掉的列號（那筆已經不在譜庫）
        records: 改完之後這一頁的全部頁面紀錄
    """
    cells: List[Tuple[int, int, PageCell]] = field(default_factory=list)
    inserts: List[Tuple[int, List[List[PageCell]]]] = field(default_factory=list)
    appends: List[List[PageCell]] = field(default_factory=list)
    deletes: List[int] = field(default_factory=list)
    records: List[PageRecord] = field(default_factory=list)


class PageReading:
    """讀到的一頁：每一筆在哪一列、上次寫的是什麼，以及人新增與刪掉的列"""

    def __init__(self, page: Page, grid: Sequence[Sequence[LinkedText]], records: Sequence[PageRecord]):
        """
        Args:
            page: 哪一頁
            grid: 頁上讀到的列（含欄名列）；剛要建立的頁為空
            records: 這一頁的頁面紀錄
        """
        self._page = page
        self._records = {record.id: record for record in reversed(records)}
        self._last_row = max(len(grid), 1)
        shown = [row for row in (self._shown(number, cells) for number, cells in enumerate(grid[1:], start=2))
                 if any(cell != LinkedText() for cell in row.cells.values())]
        candidates: Dict[str, List[ShownRow]] = {}
        for row in shown:
            if row.id:
                candidates.setdefault(row.id, []).append(row)
        # 編號 → 原本的那一列
        self.rows: Dict[str, ShownRow] = {
            row_id: max(rows, key=self._likeness) for row_id, rows in candidates.items()
        }
        originals = {row.number for row in self.rows.values()}
        # 人新增的列：編號空白，或跟原本那列重複
        self.added: List[ShownRow] = [row for row in shown if row.number not in originals]
        # 人刪掉的列
        self.missing: List[PageRecord] = [record for record in self._records.values() if record.id not in self.rows]

    def _shown(self, number: int, cells: Sequence[LinkedText]) -> ShownRow:
        """頁上的一列，缺的格子當成空白；不是連結欄的只看文字（人打的網址會自動帶連結）"""
        by_key = {}
        for index, column in enumerate(self._page.columns):
            cell = cells[index] if index < len(cells) else LinkedText()
            by_key[column.key] = cell if column.linked else LinkedText(cell.text)
        return ShownRow(number, by_key[ID_COLUMN].text.strip(), by_key)

    def _likeness(self, row: ShownRow) -> int:
        """跟上次寫的內容有幾格相同；編號重複時用來認出原本那一列"""
        record = self._records.get(row.id)
        if record is None:
            return 0
        return sum(
            record.cells.get(column.key) is not None
            and _identity(column, row.cells[column.key]) == _identity(column, record.cells[column.key])
            for column in self._page.columns
        )

    def changes(self, wanted: Sequence[PageRow]) -> PageChanges:
        """算出讓頁跟譜庫一致的改動；人改過、還沒收進的格子與人新增、刪掉的列不動

        Args:
            wanted: 頁上應該有的每一列（Page.rows）
        """
        changes = PageChanges()
        shown_for = self._shown_for(wanted)
        kept = {shown.number for shown in shown_for.values() if shown is not None}
        fresh: Set[str] = set()
        for row in wanted:
            shown = shown_for[row.id]
            if shown is None and row.id in self._records:
                changes.records.append(self._records[row.id])
                continue
            if shown is None:
                fresh.add(row.id)
                changes.records.append(self._record(row, {
                    column.key: row.cells[column.key] for column in self._editable()
                }))
            else:
                self._update(changes, shown, row)
        changes.deletes = sorted(
            row.number for row_id, row in self.rows.items() if row.number not in kept and row_id in self._records
        )
        self._place_new_rows(changes, wanted, shown_for, fresh)
        self._keep_one_row(changes)
        return changes

    def _editable(self) -> List[PageColumn]:
        """人改得了的欄"""
        return [column for column in self._page.columns if not column.computed and column.key != ID_COLUMN]

    @staticmethod
    def _record(row: PageRow, cells: Mapping[str, Optional[LinkedText]]) -> PageRecord:
        """寫好之後這一列的頁面紀錄"""
        return PageRecord(row.id, row.piece_id, dict(cells))

    def _shown_for(self, wanted: Sequence[PageRow]) -> Dict[str, Optional[ShownRow]]:
        """應該有的每一列（編號）現在是頁上的哪一列；還沒有時為 None

        還沒有版本的曲目以曲目編號占一列：有了第一個版本，或刪掉最後一個版本時，同一列換成另一個編號，人改過的格子才不會不見。
        """
        ids = {row.id for row in wanted}
        former: Dict[str, ShownRow] = {}
        for record in self._records.values():
            if record.id not in ids and record.id in self.rows:
                former.setdefault(record.piece_id, self.rows[record.id])
        found: Dict[str, Optional[ShownRow]] = {}
        for row in wanted:
            found[row.id] = self.rows.get(row.id)
            old = former.get(row.piece_id)
            if (
                found[row.id] is None and row.id not in self._records and old is not None
                and row.piece_id in (row.id, old.id)
            ):
                found[row.id] = former.pop(row.piece_id)
        return found

    def _update(self, changes: PageChanges, shown: ShownRow, row: PageRow) -> None:
        """既有的一列：算出要改的格子與改完之後的頁面紀錄"""
        record = self._records.get(shown.id)
        last = dict(record.cells) if record else dict.fromkeys(column.key for column in self._editable())
        for index, column in enumerate(self._page.columns):
            if column.key == ID_COLUMN:
                if shown.id != row.id:
                    changes.cells.append((shown.number, index, row.id))
                continue
            page_cell, catalog_cell = shown.cells[column.key], row.cells[column.key]
            if column.computed:
                write = page_cell != catalog_cell
            else:
                change = compare_cell(column, page_cell, last.get(column.key), catalog_cell)
                # 相同時只在譜庫那邊的寫法變了才改（例如欄位語言改了，連結的文字跟著改），人換成的智慧型方塊不動
                write = change is CellChange.CATALOG or (
                    change is CellChange.NONE and page_cell != catalog_cell and last.get(column.key) != catalog_cell
                )
                if write or change is CellChange.NONE:
                    last[column.key] = catalog_cell
            if write:
                changes.cells.append((shown.number, index, _written(column, catalog_cell)))
        changes.records.append(self._record(row, last))

    def _place_new_rows(
        self, changes: PageChanges, wanted: Sequence[PageRow], shown_for: Mapping[str, Optional[ShownRow]], fresh: Set[str],
    ) -> None:
        """新的每一列放在哪裡：同一首曲目排在它前面的那一列之後，沒有時在排在它後面的那一列之前，都沒有時（或這一頁
        不照曲目排）接在最後"""
        inserts: Dict[int, List[List[PageCell]]] = {}
        numbers: Dict[str, List[Tuple[int, int]]] = {}
        for order, row in enumerate(wanted):
            shown = shown_for[row.id]
            if shown is not None:
                numbers.setdefault(row.piece_id, []).append((order, shown.number))
        for order, row in enumerate(wanted):
            if row.id not in fresh:
                continue
            siblings = numbers.get(row.piece_id, []) if self._page.by_piece else []
            before = [number for other, number in siblings if other < order]
            after = before[-1] if before else siblings[0][1] - 1 if siblings else self._last_row
            cells = [_written(column, row.cells[column.key]) if column.key != ID_COLUMN else row.id
                     for column in self._page.columns]
            if after >= self._last_row:
                changes.appends.append(cells)
            else:
                inserts.setdefault(after, []).append(cells)
        changes.inserts = sorted(inserts.items())

    def _keep_one_row(self, changes: PageChanges) -> None:
        """要刪掉表格僅有的幾列時留下一列、清成空白：表格不能一列資料都沒有，之後新增的列會先填進它"""
        rows = {row.number for row in (*self.rows.values(), *self.added)}
        if changes.deletes and not rows - set(changes.deletes) and not changes.inserts:
            number = changes.deletes.pop(0)
            changes.cells += [
                (number, index, _written(column, LinkedText())) for index, column in enumerate(self._page.columns)
            ]


def _written(column: PageColumn, cell: LinkedText) -> PageCell:
    """寫進頁的一格：連結欄的文字與連結一定一起寫，只寫文字會洗掉連結"""
    return cell if column.linked else cell.text
