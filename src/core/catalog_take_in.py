# -*- coding: utf-8 -*-
"""
收進：把人直接在給人看的頁上改的格子與新增的列讀進譜庫（GLOSSARY.md 的「收進」、ADR 0007）

寫入出口（services/catalog_writer.py）每次寫入前對每一頁呼叫 take_in_page：以三方比對（core/catalog_page_compare.py）
找出人改過的格子，走跟泠靈裡編輯相同的規則，把改動放進同一次寫入（SheetEdits），所以收進與頁的更新全成或全不成。
這裡只吃資料、回傳資料；貼上的連結是哪個檔案或資料夾由呼叫端查（look_up）。

結果加進 TakeIn（core/catalog_take_in_turn.py），要讓人看到的是 TakeInReport（core/catalog_take_in_report.py）。判斷不了的
（少了一列也是）由人選，形狀在 core/catalog_decisions.py；人選了之後 settle_decisions 照著改讀到的頁，再照平常收一次。

每一頁怎麼收在 _TAKERS：頁的名稱 → 收這一頁的函式，一頁一個模組。編制與分譜、演出在曲目總覽之後收，同一次新登記的曲目
也對得到。不收的原樣留在頁上，下次再看。

使用範例：
    from core.catalog_take_in import misplaced_column, take_in_page
    from core.catalog_take_in_turn import TakeIn
    found = TakeIn()
    blocked = misplaced_column(OVERVIEW, grid, records, locale)   # 欄位被移動過時不收也不寫這一頁
    take_in_page(OVERVIEW, reading, batch, look_up, found)
    changes = reading.changes(OVERVIEW.rows(content), found.accepted_on(OVERVIEW), found.unread_on(OVERVIEW))
"""
from typing import Callable, Dict, Iterable, List, Mapping, Optional, Sequence

from core.catalog_constants import SHEET_OVERVIEW, SHEET_PARTS_PAGE, SHEET_PERFORMANCES_PAGE
from core.catalog_decisions import Dropped, Original, Picked, PutBack, Removed, Settled, Typed, UndecidedChange, matched
from core.catalog_edits import SheetEdits
from core.catalog_headers import column_letter, in_language
from core.catalog_models import DriveFile
from core.catalog_page_compare import PageReading, PageRecord
from core.catalog_pages import LinkedText, Page
from core.catalog_removal import REMOVALS
from core.catalog_take_in_overview import take_overview
from core.catalog_take_in_performances import take_performances
from core.catalog_take_in_report import BlockedPage
from core.catalog_take_in_turn import TakeIn, Turn
from core.catalog_take_in_voices import take_voices


def misplaced_column(
    page: Page, grid: Sequence[Sequence[LinkedText]], records: Sequence[PageRecord], locale: str,
) -> Optional[BlockedPage]:
    """頁上的欄被移動、插入或刪掉了沒有：照位置讀會讀成別的欄，整頁不收也不寫

    認得的欄名（中文或英文）出現在別的欄的位置就是移動過；改成不認得的字照舊依位置讀寫。一欄的欄名與內容都空了、
    上次卻寫過內容，是那一欄（通常是最後一欄）被刪掉，照空白收進會把那一欄全部清掉。

    Args:
        page: 哪一頁
        grid: 頁上讀到的列（含欄名列）
        records: 這一頁的頁面紀錄
        locale: 譜庫目錄的欄位語言

    Returns:
        哪一欄不在自己的位置；都在時為 None
    """
    places = {name: index for index, column in enumerate(page.columns) for name in column.names}
    header = [cell.text.strip() for cell in grid[0]] if grid else []
    for index, name in enumerate(header):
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


def take_in_page(
    page: Page, reading: PageReading, edits: SheetEdits, look_up: Callable[[str], Optional[DriveFile]], found: TakeIn,
) -> None:
    """收進一頁上人改過的格子與新增的列：改動放進 edits（之後 edits.tables 就是收進之後的內容），結果加進 found

    Args:
        page: 哪一頁
        reading: 讀到的這一頁
        edits: 這次寫入；頁的內容要的工作表都讀了全部的欄
        look_up: 一個 Drive ID 是哪個檔案或資料夾；譜庫帳號讀不到或在垃圾桶裡時為 None
        found: 結果
    """
    turn = Turn(page, reading, edits, look_up, found)
    found.known[page.title] = {row.id for row in turn.before}
    turn.ask_about_originals()
    _TAKERS[page.title](turn)


def settle_decisions(
    readings: Mapping[str, PageReading], edits: SheetEdits, undecided: Iterable[UndecidedChange], decisions: Sequence[Picked],
) -> List[Picked]:
    """照人選的改讀到的頁（像是人本來就在頁上這樣改的）與譜庫，之後照平常收進；移除的先做，空出來的曲名才用得了

    Args:
        readings: 頁的名稱 → 讀到的那一頁
        edits: 這次寫入，還沒收進
        undecided: 以同一份內容試收一次，判斷不了的（core/catalog_decisions.py 的 matched）
        decisions: 人選的

    Returns:
        已經不是同一回事、沒有照做的
    """
    chosen, stale = matched(undecided, decisions)
    steps = [
        (change.spot.page, step, dict(decision.values)) for change, decision in chosen
        for step in change.choices[decision.choice].steps
    ]
    for page, step, _ in steps:
        if isinstance(step, Removed):
            REMOVALS[page].remove(edits, step.row_id)
            edits.show_changes()
    for page, step, values in steps:
        reading = readings[page]
        if isinstance(step, Typed):
            reading.type_in(step.row_id, step.key, LinkedText(values[step.field].strip()) if step.field else step.cell)
        elif isinstance(step, Settled):
            reading.settle(step.row_id, step.key, step.cell)
        elif isinstance(step, Dropped):
            reading.drop(step.row_id)
        elif isinstance(step, PutBack):
            reading.put_back(step.row_id)
        elif isinstance(step, Original):
            reading.choose_original(step.row_id, step.number)
    return stale


# 頁的名稱 → 收這一頁的函式
_TAKERS: Dict[str, Callable[[Turn], None]] = {
    SHEET_OVERVIEW: take_overview, SHEET_PARTS_PAGE: take_voices, SHEET_PERFORMANCES_PAGE: take_performances,
}
