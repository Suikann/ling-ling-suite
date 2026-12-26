# -*- coding: utf-8 -*-
"""
既有的頁換版面：頁的定義多了或少了欄時，譜庫裡已經有的那一頁怎麼跟上

一頁現在有哪些欄記在頁面紀錄工作表（「頁」欄是 LAYOUTS_PAGE，編號是頁的名稱，內容是欄的鍵）；沒有記的是還沒有這個紀錄的
泠靈建的，照 _ORIGINAL。讀到頁時跟現在的定義（core/catalog_pages.py）比，少的欄插進來、拿掉了的欄（Page.retired）刪掉，
其他欄、列的先後、人加在旁邊的東西都不動。

讀到的列先照換好之後的欄排好（PageLayout.moved），之後的比對、收進與要寫的格子都以它為準；插欄與刪欄（added、removed）跟
其他改動在同一個請求裡、排在最前面，所以只會整個換好或整個沒換，沒換成時下次再換。

使用範例：
    layout = page_layout(OVERVIEW, grid, record_rows, locale)
    if layout.blocked is None:
        reading = PageReading(layout.page, layout.moved(grid), layout.records)
"""
import json
from dataclasses import dataclass, replace
from typing import List, Mapping, Optional, Sequence, Set, Tuple

from core.catalog_constants import SHEET_OVERVIEW, SHEET_PARTS_PAGE, SHEET_PERFORMANCES_PAGE
from core.catalog_headers import column_letter, in_language
from core.catalog_page_compare import PageReading, PageRecord, cell_identity, editable_columns
from core.catalog_pages import LinkedText, Page, PageColumn
from core.catalog_take_in_report import BlockedPage

# 頁面紀錄工作表的「頁」欄裡，記著一頁有哪些欄的列（不是頁的名稱）
LAYOUTS_PAGE = "版面"

# 開始記版面之前的泠靈建的頁有哪些欄；是舊的譜庫的樣子，不隨頁的定義改
_ORIGINAL: Mapping[str, Tuple[str, ...]] = {
    SHEET_OVERVIEW: (
        "title", "id", "composer", "arranger", "distinction", "label", "genre", "level", "duration", "instrumentation", "missing",
        "folder", "last_performed", "notes", "edition_notes",
    ),
    SHEET_PERFORMANCES_PAGE: (
        "date", "id", "piece", "label", "venue", "conductor", "ensemble", "status", "order", "notes",
    ),
    SHEET_PARTS_PAGE: ("piece", "id", "label", "movement", "voice", "headcount", "file", "notes"),
}


@dataclass(frozen=True)
class PageLayout:
    """讀到的一頁要怎麼換成現在的版面

    Attributes:
        page: 換好之後的欄；拿掉的欄上還有人改了、沒收進的，這次先留著
        records: 這一頁的頁面紀錄
        removed: 要刪掉的欄，換之前的欄號（從 0 起算）
        added: 插進來的欄，換好之後的欄號
        blocked: 欄被人移動過、照位置讀不得的，是哪一欄；這一頁不收也不寫，也不換
    """
    page: Page
    records: Tuple[PageRecord, ...]
    removed: Tuple[int, ...] = ()
    added: Tuple[int, ...] = ()
    blocked: Optional[BlockedPage] = None

    @property
    def changes(self) -> bool:
        """要不要換"""
        return bool(self.removed or self.added)

    def moved(self, grid: Sequence[Sequence[LinkedText]]) -> List[List[LinkedText]]:
        """讀到的列照換好之後的欄排好：刪掉的欄拿掉，插進來的是空白；人加在右邊的跟著移"""
        rows = [[cell for index, cell in enumerate(row) if index not in self.removed] for row in grid]
        for index in self.added:
            for row in rows:
                if len(row) > index:
                    row.insert(index, LinkedText())
        return rows


def layout_content(page: Page) -> str:
    """一頁有哪些欄，寫進頁面紀錄內容欄的 JSON"""
    return keys_content([column.key for column in page.columns])


def keys_content(keys: Sequence[str]) -> str:
    """有哪些欄（鍵），寫進頁面紀錄內容欄的 JSON；程式用的工作表也這樣記（core/catalog_columns.py）"""
    return json.dumps(list(keys), separators=(",", ":"))


def page_layout(
    page: Page, grid: Sequence[Sequence[LinkedText]], record_rows: Sequence[Sequence[str]], locale: str,
) -> PageLayout:
    """讀到的一頁是什麼版面，要怎麼換成 page 的

    先照記著的版面認；欄名對不上時（例如人刪掉整頁之後，由不記版面的舊版泠靈重建）再試原本的與現在的。

    Args:
        page: 頁現在的定義
        grid: 頁上讀到的列（含欄名列）
        record_rows: 頁面紀錄工作表的列（編號、頁、曲目編號、內容）
        locale: 譜庫目錄的欄位語言
    """
    # 整頁連欄名都清空了，跟頁不見一樣直接補上，不逐列問
    is_blank = not any(cell != LinkedText() for row in grid for cell in row)
    known = replace(page, columns=(*page.columns, *page.retired))
    records = () if is_blank else tuple(
        PageRecord.parse(known, row[0], row[2], row[3]) for row in record_rows if row[1] == page.title
    )
    recorded = next((row[3] for row in record_rows if row[1] == LAYOUTS_PAGE and row[0] == page.title), None)
    shown = [_with_columns(page, keys) for keys in (read_keys(recorded), _ORIGINAL.get(page.title))]
    candidates = [each for each in (*shown, page) if each is not None]
    blocked = [misplaced_column(each, grid, records, locale) for each in candidates]
    if None not in blocked:
        return PageLayout(page, records, blocked=blocked[0])
    old = candidates[blocked.index(None)]
    return _moves(page, old, grid, records)


def read_keys(content: Optional[str]) -> Optional[Tuple[str, ...]]:
    """記著的版面有哪些欄；沒有記或讀不懂時為 None"""
    try:
        keys = json.loads(content or "")
        return tuple(map(str, keys)) if isinstance(keys, list) else None
    except ValueError:
        return None


def _with_columns(page: Page, keys: Optional[Sequence[str]]) -> Optional[Page]:
    """欄是 keys 這幾個的同一頁；有不認得的欄（更新版的泠靈加的）時為 None"""
    columns = {column.key: column for column in (*page.columns, *page.retired)}
    if keys is None or not set(keys) <= set(columns):
        return None
    return replace(page, columns=tuple(columns[key] for key in keys))


def _moves(page: Page, old: Page, grid: Sequence[Sequence[LinkedText]], records: Sequence[PageRecord]) -> PageLayout:
    """從 old 換成 page：要刪的欄與要插的欄"""
    waiting = _waiting_columns(page, old, grid, records)
    wanted = {column.key for column in page.columns} | waiting
    removed = tuple(index for index, column in enumerate(old.columns) if column.key not in wanted)
    kept = [column for column in old.columns if column.key in wanted]
    # 還不能拿掉的，留在原本的位置：接在它左邊那一欄之後
    columns: List[PageColumn] = list(page.columns)
    for before, column in zip(kept, kept[1:]):
        if column.key in waiting:
            columns.insert(columns.index(before) + 1, column)
    has = {column.key for column in kept}
    added = tuple(index for index, column in enumerate(columns) if column.key not in has)
    # 剛插進來的欄是空白的，不是人清掉的：上次寫過的也當成空白，才不會照空白收進
    blank = {columns[index].key: LinkedText() for index in added}
    fresh = tuple(replace(record, cells={**record.cells, **blank}) for record in records)
    return PageLayout(replace(page, columns=tuple(columns)), fresh, removed, added)


def _waiting_columns(
    page: Page, old: Page, grid: Sequence[Sequence[LinkedText]], records: Sequence[PageRecord],
) -> Set[str]:
    """拿掉了的欄裡，還有人打的字沒收進的（鍵）：這次收進之後，下次才刪"""
    retired = {column.key for column in page.retired} & {column.key for column in old.columns}
    if not retired:
        return set()
    reading = PageReading(old, grid, records)
    waiting = set()
    for column in editable_columns(old):
        if column.key not in retired:
            continue
        for row in (*reading.rows.values(), *reading.added, *(each for rows in reading.contested.values() for each in rows)):
            record = reading.record_of(row.id)
            last = record.cells.get(column.key) if record else LinkedText()
            if last is None or cell_identity(column, row.cells[column.key]) != cell_identity(column, last):
                waiting.add(column.key)
    return waiting


def misplaced_column(
    page: Page, grid: Sequence[Sequence[LinkedText]], records: Sequence[PageRecord], locale: str,
) -> Optional[BlockedPage]:
    """頁上的欄被移動、插入或刪掉了沒有：照位置讀會讀成別的欄，整頁不收也不寫

    認得的欄名（中文或英文）出現在別的欄的位置就是移動過；改成不認得的字照舊依位置讀寫。一欄的欄名與內容都空了、
    上次卻寫過內容，是那一欄（通常是最後一欄）被刪掉，照空白收進會把那一欄全部清掉。

    Args:
        page: 哪一頁，欄照頁上現在該有的
        grid: 頁上讀到的列（含欄名列）
        records: 這一頁的頁面紀錄
        locale: 譜庫目錄的欄位語言

    Returns:
        哪一欄不在自己的位置；都在時為 None
    """
    places = {name: index for index, column in enumerate(page.columns) for name in column.names}
    header = [cell.text.strip() for cell in grid[0]] if grid else []
    for index, name in enumerate(header):
        if index >= len(page.columns) and name in places and header[places[name]] in page.columns[places[name]].names:
            continue  # 頁自己的那一欄好好的在原位，這是人另外加的，剛好同名
        if places.get(name, index) != index:
            return BlockedPage(page.title, name, column_letter(index), column_letter(places[name]))
    if not any(header):
        return None
    for index, column in enumerate(page.columns):
        if any(index < len(row) and row[index] != LinkedText() for row in grid):
            continue
        if any(record.cells.get(column.key) not in (None, LinkedText()) for record in records):
            return BlockedPage(page.title, in_language(column.names, locale), "", column_letter(index))
    return None
