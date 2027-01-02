# -*- coding: utf-8 -*-
"""
給人看的頁跟譜庫三方比對：頁上的每一格是人改的、譜庫改的，還是兩邊都改了

泠靈把寫進頁的內容記在「頁面紀錄」（PageRecord，頁上一列一筆，只記人改得了的欄）。讀到頁時每一格比三個值：
頁上的、上次寫的、譜庫現在的（compare_cell）：

- 只有譜庫不同：泠靈（或舊版泠靈）改的，把頁更新
- 只有頁不同：人改的，還沒收進；不蓋掉
- 兩邊改成不同的值，或沒有紀錄可以比：判斷不了；不蓋掉

算出來的欄不比，一律改回譜庫的值。列以編號認，不看在第幾列，人排序過照樣對得到；編號重複（複製一列來改）時，
認得出是哪一筆的欄（Page.identity）沒改的是原本那筆，都一樣時看其餘的欄哪一列改得少；其餘跟編號空白的一樣是人新增的列
（PageReading.added）。各改了不同的欄、分不出來的（PageReading.contested）等人選（choose_original），選之前那幾列原樣留著。
有紀錄而頁上沒有的是人刪掉的
（PageReading.missing_rows）。刪掉的列原樣留著，不補回，等人選（不能刪的由 restored 直接補回）；新增的列登記成一筆之後（RegisteredRow）就是那一筆的列，還沒登記的不寫進去。

人改的格子收不收、收進成什麼由 core/catalog_take_in.py 決定，結果交給 PageReading.changes：收進的當成上次寫的就是它，
頁跟著譜庫的寫法更新；看不懂的標紅底，頁面紀錄記著哪幾欄標了（PageRecord.marked），改好後恢復。
判斷不了的由人選了之後（core/catalog_decisions.py），以 type_in、settle、drop、put_back 改這份讀到的內容，之後的比對當成人
本來就在頁上這樣改的，補打的字也由 changes 寫回頁上。

PageReading.changes 算出要讓頁跟譜庫一致的改動，只有變了的格子；新的一列插在同一首曲目的列旁邊，不重排既有的列。
這裡只吃資料、回傳資料，對每一頁（core/catalog_pages.py 的 Page）都一樣。

使用範例：
    from core.catalog_page_compare import PageReading
    reading = PageReading(OVERVIEW, grid, records)    # 頁上讀到的列（含欄名列）與這一頁的頁面紀錄
    changes = reading.changes(OVERVIEW.rows(content))
    if changes.touches_page: ...                       # 要改的格子、插入、新增與刪掉的列，與更新後的頁面紀錄
"""
import json
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Collection, Dict, FrozenSet, List, Mapping, Optional, Sequence, Set, Tuple, Union

from core.catalog_pages import ID_COLUMN, LinkedText, Page, PageColumn, PageRow, drive_id_of

# 寫進頁的一格：連結欄是 LinkedText，其餘是文字
PageCell = Union[str, LinkedText]
# 頁上的一格：（列的編號，欄的鍵）
CellKey = Tuple[str, str]

# 頁面紀錄的 JSON 裡，標了紅底的欄（欄的鍵沒有這個寫法）
_MARKED = "#marked"


class CellChange(Enum):
    """一格的三方比對結果"""
    NONE = "none"          # 頁跟譜庫相同
    CATALOG = "catalog"    # 只有譜庫不同：更新頁
    PAGE = "page"          # 只有頁不同：人改的
    BOTH = "both"          # 兩邊改成不同的值，或不知道上次寫的是什麼


def compare_cell(column: PageColumn, page: LinkedText, last: Optional[LinkedText], row: PageRow) -> CellChange:
    """比對一格

    連結欄指到同一個 Drive 檔案或資料夾就算相同：人貼上同一個網址，或換成智慧型方塊，都不是改動。另一種欄位語言的寫法
    （PageRow.translated）也算相同：人改了、還沒收進時換了欄位語言，不是兩邊都改。

    譜庫裡寫的頁上看不到時（PageRow.unshown），人改的是頁上的那個，沒有看過譜庫的，算兩邊都改。

    Args:
        column: 哪一欄
        page: 頁上的內容
        last: 上次寫進頁的內容；不知道時為 None
        row: 譜庫現在的那一列
    """
    wanted = cell_identity(column, row.cells[column.key])
    shown, written = (None if cell is None else wanted if _means_row(column, cell, row) else cell_identity(column, cell)
                      for cell in (page, last))
    if shown == wanted:
        return CellChange.NONE
    if shown == written:
        return CellChange.CATALOG
    return CellChange.PAGE if written == cell_identity(column, row.in_catalog(column.key)) else CellChange.BOTH


def _means_row(column: PageColumn, cell: LinkedText, row: PageRow) -> bool:
    """一格的內容是不是譜庫那一列的，兩種欄位語言的寫法都算"""
    return cell_identity(column, cell) in {
        cell_identity(column, text) for text in (row.cells[column.key], row.translated.get(column.key)) if text is not None
    }


def cell_identity(column: PageColumn, cell: LinkedText) -> str:
    """比對用的值：連結欄是 Drive ID，不是 Drive 的連結時是網址，都沒有時同其他欄是文字"""
    return (drive_id_of(cell) or cell.url or cell.text) if column.linked else cell.text


@dataclass(frozen=True)
class PageRecord:
    """上次寫進頁上一列的內容

    Attributes:
        id: 那一列的編號
        piece_id: 那一列屬於哪首曲目（那筆資料已經不在譜庫時也查得到）
        cells: 欄的鍵 → 上次寫的內容，只有人改得了的欄；不知道上次寫什麼的為 None
        marked: 標了紅底的欄（人填的值看不懂，還沒改好）
    """
    id: str
    piece_id: str = ""
    cells: Mapping[str, Optional[LinkedText]] = field(default_factory=dict)
    marked: FrozenSet[str] = frozenset()

    def content(self) -> str:
        """寫進頁面紀錄的 JSON：空白的欄不寫，連結是（文字，網址），不知道的是 null，標了紅底的欄另外列"""
        values: Dict[str, object] = {
            key: None if cell is None else [cell.text, cell.url] if cell.url else cell.text
            for key, cell in self.cells.items() if cell is None or cell != LinkedText()
        }
        if self.marked:
            values[_MARKED] = sorted(self.marked)
        return json.dumps(values, ensure_ascii=False, separators=(",", ":"))

    @classmethod
    def parse(cls, page: Page, record_id: str, piece_id: str, content: str) -> "PageRecord":
        """讀回一筆頁面紀錄；內容看不懂時每一欄都當成不知道，不會因此蓋掉人改的內容"""
        editable = [column.key for column in editable_columns(page)]
        marked: Sequence[str] = ()
        try:
            values = json.loads(content)
            cells = {key: _parsed_cell(values.get(key, "")) for key in editable}
            marked = [str(key) for key in values.get(_MARKED, ())]
        except (ValueError, TypeError, AttributeError):
            cells = dict.fromkeys(editable)
        return cls(record_id, piece_id, cells, frozenset(marked))


def editable_columns(page: Page) -> List[PageColumn]:
    """一頁裡人改得了的欄"""
    return [column for column in page.columns if not column.computed and column.key != ID_COLUMN]


def _parsed_cell(value: object) -> Optional[LinkedText]:
    """頁面紀錄 JSON 裡的一格"""
    if value is None:
        return None
    return LinkedText(*value) if isinstance(value, list) else LinkedText(str(value))


@dataclass(frozen=True)
class ShownRow:
    """頁上讀到的一列

    Attributes:
        number: 從 1 起算的列號
        id: 編號；人新增的列還沒有自己的編號，是 added_row_id 的暫時的編號，每一列都不同
        cells: 欄的鍵 → 內容
        copied: 人新增的列編號欄寫著的編號（複製一列來改時是原本那列的）；空白或不是新增的列時為空字串
    """
    number: int
    id: str
    cells: Mapping[str, LinkedText]
    copied: str = ""


# 人新增、還沒登記的列暫時的編號的開頭
_ADDED = "added:"
# 人選過不是原本那筆的複製的列，編號欄寫的開頭，後面是原本那筆的編號：下次不必再問
_COPY_OF = "copy:"


def added_row_id(number: int) -> str:
    """人新增、還沒登記的列暫時的編號（只在這一次比對裡用，不寫進頁）"""
    return f"{_ADDED}{number}"


def is_added_row(row_id: str) -> bool:
    """是不是人新增、還沒登記的列暫時的編號"""
    return row_id.startswith(_ADDED)


@dataclass(frozen=True)
class RegisteredRow:
    """這次登記成一筆的、人新增的列

    Attributes:
        shown: 頁上讀到的那一列，編號換成登記好的那一筆的
        disputed: 填的值跟那一筆原本的值不同、還沒決定用哪個的欄：不當成上次寫的，下次仍判斷不了
    """
    shown: ShownRow
    disputed: FrozenSet[str] = frozenset()


def as_added(row: ShownRow) -> ShownRow:
    """把一列當成人新增的：編號換成暫時的，原本寫的記在 copied"""
    return replace(row, id=added_row_id(row.number), copied=row.id)


@dataclass(frozen=True)
class LostCell:
    """人改過、那一列卻要刪掉的一格：那一列的頁面紀錄（上次寫的內容）、哪一欄與人打的內容"""
    record: PageRecord
    column: PageColumn
    typed: LinkedText


@dataclass
class PageChanges:
    """讓頁跟譜庫一致要做的改動，列號都以讀到的為準

    Attributes:
        cells: 要改的格子：（列號，從 0 起算的欄號，內容）
        inserts: 要插入的列：（插在第幾列之後，新的幾列）
        appends: 接在表格最後的新列
        deletes: 要刪掉的列號（那筆已經不在譜庫）
        records: 改完之後這一頁的全部頁面紀錄
        marks: 要標紅底或恢復底色的格子：（列號，從 0 起算的欄號，要不要標）
        discarded: 要刪掉的列裡，人改過、沒有地方收的格子（那筆被舊版泠靈從譜庫刪掉了）
        settled: 收進之後譜庫還是那個值的格子；不在裡面的在同一次寫入裡又被改成別的值，人改的原樣留在頁上
    """
    cells: List[Tuple[int, int, PageCell]] = field(default_factory=list)
    inserts: List[Tuple[int, List[List[PageCell]]]] = field(default_factory=list)
    appends: List[List[PageCell]] = field(default_factory=list)
    deletes: List[int] = field(default_factory=list)
    records: List[PageRecord] = field(default_factory=list)
    marks: List[Tuple[int, int, bool]] = field(default_factory=list)
    discarded: List["LostCell"] = field(default_factory=list)
    settled: Set[CellKey] = field(default_factory=set)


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
            if row.id and not row.copied:
                candidates.setdefault(row.id, []).append(row)
        # 編號 → 原本的那一列
        self.rows: Dict[str, ShownRow] = {}
        # 編號 → 編號重複、分不出哪一列是原本的那幾列
        self.contested: Dict[str, List[ShownRow]] = {}
        for row_id, rows in candidates.items():
            original = self._original(rows)
            if original is None:
                self.contested[row_id] = rows
            else:
                self.rows[row_id] = original
        known = {row.number for rows in (self.rows.values(), *self.contested.values()) for row in rows}
        # 人新增的列：編號空白，或跟原本那列重複
        self.added: List[ShownRow] = [row if row.copied else as_added(row) for row in shown if row.number not in known]
        # 人選了之後替他打在頁上的：（列號，從 0 起算的欄號）→ 內容；不要的新增的列的列號
        self._typed: Dict[Tuple[int, int], LinkedText] = {}
        self._dropped: List[int] = []
        # 打在頁上少了的列的：（編號，欄的鍵）→ 內容；那一列不在頁上，只收進、不寫
        self._typed_missing: Dict[CellKey, LinkedText] = {}

    def _shown(self, number: int, cells: Sequence[LinkedText]) -> ShownRow:
        """頁上的一列，缺的格子當成空白；不是連結欄的只看文字與是不是公式（人打的網址會自動帶連結）"""
        by_key = {}
        for index, column in enumerate(self._page.columns):
            cell = cells[index] if index < len(cells) else LinkedText()
            by_key[column.key] = cell if column.linked else LinkedText(cell.text, formula=cell.formula)
        row_id = by_key[ID_COLUMN].text.strip()
        if row_id.startswith(_COPY_OF):
            return ShownRow(number, added_row_id(number), by_key, row_id[len(_COPY_OF):])
        return ShownRow(number, row_id, by_key)

    def _original(self, rows: Sequence[ShownRow]) -> Optional[ShownRow]:
        """編號重複的幾列裡，原本的那一列；分不出來時為 None。沒有頁面紀錄的不知道原本寫什麼，取最前面的"""
        if len(rows) == 1 or rows[0].id not in self._records:
            return rows[0]
        return next((
            row for row in rows
            if all(not self._differing(row, other) or self._outranks(row, other) for other in rows)
        ), None)

    def _differing(self, one: ShownRow, other: ShownRow) -> Set[str]:
        """兩列人改得了的欄裡，內容不同的（鍵）"""
        return {
            column.key for column in editable_columns(self._page)
            if cell_identity(column, one.cells[column.key]) != cell_identity(column, other.cells[column.key])
        }

    def _outranks(self, one: ShownRow, other: ShownRow) -> bool:
        """編號重複的兩列，one 是不是比 other 更像原本的那一列

        先看認得出是哪一筆的欄：兩列寫得不同的那幾欄，one 都沒改。one 也改了其中一欄時不是，不能只比改了幾格：
        把曲名改掉的是另一首，補上作曲家與編曲的還是原本那首。這幾欄兩列都寫得一樣時，才看其餘的欄哪一列改得少。
        """
        kept = self._unchanged(one)
        named = self._differing(one, other) & set(self._page.identity)
        return named <= kept if named else len(kept) > len(self._unchanged(other))

    def _unchanged(self, row: ShownRow) -> Set[str]:
        """跟上次寫的內容相同的欄（鍵）"""
        record = self._records[row.id]
        return {
            column.key for column in editable_columns(self._page)
            if record.cells.get(column.key) is not None
            and cell_identity(column, row.cells[column.key]) == cell_identity(column, record.cells[column.key])
        }

    def drop_contested(self, wanted: Sequence[PageRow]) -> None:
        """分不出來、頁上卻不該再有那一列的沒有什麼好分：那一筆已經不在譜庫的取最前面的當原本的，跟著刪掉；還沒有版本的曲目
        由另外加的一列登記成第一個版本的，這幾列都是人新增的"""
        pieces = {row.piece_id for row in wanted}
        for row_id in sorted(set(self.contested) - set(self.contested_for(wanted).values())):
            self.choose_original(row_id, None if row_id in pieces else self.contested[row_id][0].number)

    def choose_original(self, row_id: str, number: Optional[int]) -> None:
        """編號重複、分不出來的幾列裡，第 number 列是原本的（None 時都不是），其餘是人新增的；其餘的編號欄記下是複製的，下次不必再問"""
        rows = self.contested.pop(row_id)
        for row in rows:
            if row.number == number:
                self.rows[row_id] = row
            else:
                self.added.append(as_added(row))
                self._typed[(row.number, self._column(ID_COLUMN))] = LinkedText(f"{_COPY_OF}{row_id}")

    def record_of(self, row_id: str) -> Optional[PageRecord]:
        """頁上一列（ShownRow.id）的頁面紀錄；沒有時為 None"""
        return self._records.get(row_id)

    def type_in(self, row_id: str, key: str, cell: LinkedText) -> None:
        """替人在一格打字：之後讀到的就是它，changes 寫回頁上；頁上少了的列只收進"""
        shown = self.rows.get(row_id) or next((row for row in self.added if row.id == row_id), None)
        if shown is None:
            self._typed_missing[(row_id, key)] = cell
            return
        self._typed[(shown.number, self._column(key))] = cell
        typed = replace(shown, cells={**shown.cells, key: cell})
        if row_id in self.rows:
            self.rows[row_id] = typed
        else:
            self.added = [typed if row.id == row_id else row for row in self.added]

    def type_over(self, row_id: str, key: str, typed: str, cell: LinkedText, known: Optional[LinkedText] = None) -> None:
        """頁上那一格還寫著 typed 時，替人換成 cell；又有人改過、列已經不在的不動

        Args:
            row_id: 頁上一列（ShownRow.id）
            key: 欄的鍵
            typed: 換之前寫的
            cell: 換成什麼
            known: 換的人看過譜庫現在是這個，照他打的；沒有看過、譜庫也改過的為 None，算兩邊都改
        """
        shown = self.rows.get(row_id) or next((row for row in self.added if row.id == row_id), None)
        if shown is not None and shown.cells[key].displayed == typed:
            self.type_in(row_id, key, cell)
            if known is not None:
                self.settle(row_id, key, known)

    def _column(self, key: str) -> int:
        """鍵是 key 的欄是第幾欄（從 0 起算）"""
        return self._page.columns.index(self._page.column(key))

    def settle(self, row_id: str, key: str, cell: LinkedText) -> None:
        """一格照頁上的：上次寫的當成 cell（譜庫現在的值），頁上不同的就是人改的"""
        record = self._records.get(row_id) or PageRecord(row_id, cells=dict.fromkeys(c.key for c in editable_columns(self._page)))
        self._records[row_id] = replace(record, cells={**record.cells, key: cell})

    def drop(self, row_id: str) -> None:
        """不要人新增的一列：changes 把它刪掉"""
        self._dropped += [row.number for row in self.added if row.id == row_id]
        self.added = [row for row in self.added if row.id != row_id]

    def put_back(self, row_id: str) -> None:
        """放回頁上少了的一列：當成還沒寫過，changes 照譜庫的內容補上；還在頁上（只是清空）的不動"""
        if row_id not in self.rows:
            self._records.pop(row_id, None)

    def missing_rows(self, wanted: Sequence[PageRow]) -> List[PageRow]:
        """應該有的列裡，寫過、頁上卻沒有的：人刪掉的"""
        shown = self.shown_for(wanted)
        return [
            row for row in wanted
            if shown[row.id] is None and row.id in self._records and row.id not in self.contested_for(wanted)
        ]

    def typed_missing(self, row: PageRow) -> Optional[ShownRow]:
        """替人打了字、頁上卻少了的一列，沒打的格子照譜庫；沒有打字時為 None"""
        typed = {key: cell for (row_id, key), cell in self._typed_missing.items() if row_id == row.id}
        if not typed or row.id not in self._records:
            return None
        return ShownRow(0, row.id, {ID_COLUMN: LinkedText(row.id), **row.cells, **typed})

    def changes(
        self, wanted: Sequence[PageRow], taken: Optional[Mapping[CellKey, LinkedText]] = None,
        unreadable: Optional[Collection[CellKey]] = None, registered: Optional[Mapping[str, RegisteredRow]] = None,
        restored: Collection[str] = (),
    ) -> PageChanges:
        """算出讓頁跟譜庫一致的改動；人改過、還沒收進的格子，人刪掉的列與新增、還沒登記的列不動

        Args:
            wanted: 頁上應該有的每一列（Page.rows）
            taken: 這次收進的格子（編號是頁上讀到的）與收進之後譜庫的內容；沒有收進時省略
            unreadable: 看不懂、要標紅底的格子，不在裡面的恢復底色；沒有收進、不知道看不看得懂時為 None，底色不動
            registered: 這次登記的、人新增的列（登記好的編號 → 哪一列）；又不在 wanted 裡的（同一次寫入刪掉了那一筆）連列刪掉
            restored: 人刪掉、不必問就放回的列（編號）
        """
        changes = PageChanges()
        registered = registered or {}
        shown_for = {**self.shown_for(wanted), **{row.id: registered[row.id].shown for row in wanted if row.id in registered}}
        kept = {shown.number for shown in shown_for.values() if shown is not None}
        contested = {row_id: old_id for row_id, old_id in self.contested_for(wanted).items() if row_id not in registered}
        fresh: Set[str] = set()
        for row in wanted:
            shown = shown_for[row.id]
            if shown is None and row.id in contested:
                old_id = contested[row.id]
                changes.records.append(replace(self._records[old_id], id=row.id))
                if old_id != row.id:
                    changes.cells += [(each.number, self._column(ID_COLUMN), row.id) for each in self.contested[old_id]]
                continue
            if shown is None and row.id in self._records and row.id not in restored:
                changes.records.append(self._records[row.id])
                typed = {
                    column: (taken or {}).get((row.id, column.key)) for column in self._page.columns
                    if (row.id, column.key) in self._typed_missing
                }
                changes.settled |= {
                    (row.id, column.key) for column, cell in typed.items() if cell is not None and _means_row(column, cell, row)
                }
                continue
            if shown is None:
                fresh.add(row.id)
                changes.records.append(self._record(row, {
                    column.key: row.cells[column.key] for column in editable_columns(self._page)
                }))
            else:
                self._update(changes, shown, row, taken or {}, unreadable, registered.get(row.id))
        # 那一筆在這次寫入裡刪掉了，還分不出哪一列是它的：紀錄留著，下次收進時再處理
        changes.records += [self._records[row_id] for row_id in self.contested if row_id not in contested.values()]
        changes.deletes = sorted([
            *(row.number for row_id, row in self.rows.items() if row.number not in kept and row_id in self._records),
            *(row.shown.number for row in registered.values() if row.shown.number not in kept), *self._dropped,
        ])
        self._settle_replaced(changes, wanted, taken or {})
        self._list_discarded(changes, took_in=unreadable is not None)
        self._write_typed(changes)
        self._place_new_rows(changes, wanted, shown_for, fresh)
        self._keep_one_row(changes)
        return changes

    def _settle_replaced(self, changes: PageChanges, wanted: Sequence[PageRow], taken: Mapping[CellKey, LinkedText]) -> None:
        """還沒有版本的曲目的那一列，在人另外加的一列登記成第一個版本之後刪掉：它收進了的格子看那首曲目現在的列"""
        heirs = {row.piece_id: row for row in reversed(wanted)}
        columns = {column.key: column for column in self._page.columns}
        gone = {row_id for row_id, row in self.rows.items() if row.number in changes.deletes}
        changes.settled |= {
            (row_id, key) for (row_id, key), cell in taken.items() if row_id in gone and row_id in heirs
            and _means_row(columns[key], cell, heirs[row_id])
        }

    def _list_discarded(self, changes: PageChanges, took_in: bool) -> None:
        """要刪掉的列裡人改過、沒有收進的格子；這次沒有收進時沒有人會看到，那一列連同頁面紀錄先留著，下次收進時再刪"""
        for row in list(self.rows.values()):
            record = self._records.get(row.id)
            if record is None or row.number not in changes.deletes:
                continue
            lost = [
                LostCell(record, column, row.cells[column.key]) for column in editable_columns(self._page)
                if row.cells[column.key] != LinkedText() and (row.id, column.key) not in changes.settled
                and record.cells.get(column.key) is not None
                and cell_identity(column, row.cells[column.key]) != cell_identity(column, record.cells[column.key])
            ]
            if lost and not took_in:
                changes.deletes.remove(row.number)
                changes.records.append(record)
            elif lost:
                changes.discarded += lost

    def _write_typed(self, changes: PageChanges) -> None:
        """替人打的字寫回頁上；之後又改成譜庫的寫法的，與要刪掉的列不寫"""
        written = {(number, index) for number, index, _ in changes.cells}
        changes.cells += [
            (number, index, _written(self._page.columns[index], cell)) for (number, index), cell in self._typed.items()
            if (number, index) not in written and number not in changes.deletes
        ]

    @staticmethod
    def _record(
        row: PageRow, cells: Mapping[str, Optional[LinkedText]], marked: FrozenSet[str] = frozenset(),
    ) -> PageRecord:
        """寫好之後這一列的頁面紀錄"""
        return PageRecord(row.id, row.piece_id, dict(cells), marked)

    def shown_for(self, wanted: Sequence[PageRow]) -> Dict[str, Optional[ShownRow]]:
        """應該有的每一列（編號）現在是頁上的哪一列；還沒有時為 None

        還沒有版本的曲目以曲目編號占一列：有了第一個版本，或刪掉最後一個版本時，同一列換成另一個編號，人改過的格子才不會不見。
        """
        ids = self._ids_for(wanted, self.rows)
        return {row.id: self.rows.get(ids.get(row.id, row.id)) for row in wanted}

    def contested_for(self, wanted: Sequence[PageRow]) -> Dict[str, str]:
        """應該有的列裡，頁上分不出哪一列是它的（contested）：那一列的編號 → 頁上現在寫的編號，換編號的規則同 shown_for"""
        return self._ids_for(wanted, self.contested)

    def _ids_for(self, wanted: Sequence[PageRow], shown: Collection[str]) -> Dict[str, str]:
        """應該有的每一列（編號）→ 它在頁上的編號，只列在 shown 裡的"""
        ids = {row.id for row in wanted}
        former: Dict[str, str] = {}
        for record in self._records.values():
            if record.id not in ids and record.id in shown:
                former.setdefault(record.piece_id, record.id)
        found: Dict[str, str] = {}
        for row in wanted:
            old_id = former.get(row.piece_id)
            if row.id in shown:
                found[row.id] = row.id
            elif row.id not in self._records and old_id is not None and row.piece_id in (row.id, old_id):
                found[row.id] = former.pop(row.piece_id)
        return found

    def _update(
        self, changes: PageChanges, shown: ShownRow, row: PageRow, taken: Mapping[CellKey, LinkedText],
        unreadable: Optional[Collection[CellKey]], registered: Optional[RegisteredRow] = None,
    ) -> None:
        """既有的或剛登記的一列：算出要改的格子、要標或恢復的底色與改完之後的頁面紀錄

        剛登記的（registered）當成上次寫的就是譜庫的值：看不懂的留在頁上，改好之後才認得出是人改的；底色一律重設，
        複製來的紅底才不會留著。
        """
        record = self._records.get(shown.id)
        editable = [column.key for column in editable_columns(self._page)]
        if (
            registered is None and record is not None and all(shown.cells[key] == LinkedText() for key in editable)
            and any(cell not in (None, LinkedText()) for cell in record.cells.values())
            and not any((shown.id, key) in taken for key in editable)
        ):
            # 整列清空、還沒選放回或移除：整列不動，不然填回一格就不是清空的了
            changes.records.append(record)
            return
        if registered is not None:
            last = {key: None if key in registered.disputed else row.cells[key] for key in editable}
        else:
            last = dict(record.cells) if record else dict.fromkeys(editable)
        marked = record.marked if record else frozenset()
        if unreadable is not None:
            wrong = frozenset(key for row_id, key in unreadable if row_id == shown.id)
            changes.marks += [
                (shown.number, index, column.key in wrong) for index, column in enumerate(self._page.columns)
                if (column.key in wrong) != (column.key in marked) or (registered is not None and column.key in editable)
            ]
            marked = wrong
        for index, column in enumerate(self._page.columns):
            if column.key == ID_COLUMN:
                if shown.cells[ID_COLUMN].text.strip() != row.id:
                    changes.cells.append((shown.number, index, row.id))
                continue
            page_cell, catalog_cell = shown.cells[column.key], row.cells[column.key]
            if column.computed:
                write = page_cell != catalog_cell
            else:
                known = last.get(column.key)
                accepted = taken.get((shown.id, column.key))
                if accepted is not None and _means_row(column, accepted, row):
                    known = page_cell
                    changes.settled.add((shown.id, column.key))
                elif accepted is not None and registered is not None:
                    known = last[column.key] = None
                change = compare_cell(column, page_cell, known, row)
                # 相同時只在寫法不同（例如欄位語言改了）或譜庫那邊的連結文字變了才改，人換成的智慧型方塊不動
                write = change is CellChange.CATALOG or change is CellChange.NONE and (
                    cell_identity(column, page_cell) != cell_identity(column, catalog_cell)
                    or page_cell != catalog_cell and known != catalog_cell
                )
                if write or change is CellChange.NONE:
                    last[column.key] = catalog_cell
            if write:
                changes.cells.append((shown.number, index, _written(column, catalog_cell)))
        changes.records.append(self._record(row, last, marked))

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
        contested = [row for rows in self.contested.values() for row in rows]
        rows = {row.number for row in (*self.rows.values(), *self.added, *contested)}
        if changes.deletes and not rows - set(changes.deletes) and not changes.inserts:
            number = changes.deletes.pop(0)
            changes.cells += [
                (number, index, _written(column, LinkedText())) for index, column in enumerate(self._page.columns)
            ]
            marked = {key for row in self.rows.values() if row.number == number for key in self._records[row.id].marked}
            changes.marks += [
                (number, index, False) for index, column in enumerate(self._page.columns) if column.key in marked
            ]


def _written(column: PageColumn, cell: LinkedText) -> PageCell:
    """寫進頁的一格：連結欄的文字與連結一定一起寫，只寫文字會洗掉連結"""
    return cell if column.linked else cell.text
