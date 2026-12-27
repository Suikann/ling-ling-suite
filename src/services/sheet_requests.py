# -*- coding: utf-8 -*-
"""
把一次寫入變成 Google 試算表的 batchUpdate 請求

只組請求、不送出，也不匯入 Google 的程式庫；送出由通事（services/google_catalog.py）負責。值一律是 stringValue，
不解讀成公式或數字。給人看的頁（core/catalog_pages.py）的呈現都在這裡：每一頁是一個內建的表格，隔行換色、標題列深藍底白字，
凍結標題列與主要那一欄，所有格子是純文字格式並自動換行。

Google 的規矩（#175 在真的試算表上試出來的）：
- 表格的欄不指定欄型：指定成文字的欄不能設選單，原有的選單也會消失。只有固定選項的欄（狀態）指定成 DROPDOWN，
  它只收固定的清單，選單以外的字照樣填得進去
- 取自別張工作表的選單在建立表格之後才設，對整欄設；插入與新增的列才都有
- 整張工作表的編輯警告是沒有列與欄界線的保護範圍，warningOnly 時不擋死，程式照樣寫得進去
- 排列工作表由前往後一張一張排：每張都是往前移，index 就是它最後的位置
- 連結是文字加 textFormatRuns，不用公式；只寫文字會洗掉連結，所以連結欄的文字與連結一起送
- 接在表格最後的列要指定 tableId，表格才會跟著變長；直接寫在表格下一列不會納入表格

還沒有在真的試算表上試過的：

- 在表格裡面插入一欄（insertDimension）之後表格會不會跟著變寬，文件沒有寫
  （https://developers.google.com/workspace/sheets/api/guides/tables 只說可以這樣加欄），所以不靠它：插好之後以 updateTable 把表格的
  範圍寫成新的寬度（文件寫著改範圍用它）
- 自己取的 namedRangeId 收不收：文件寫可以自己給，已經有同一個 ID 時是錯誤（.../reference/rest/v4/spreadsheets/request 的
  AddNamedRangeRequest），沒寫 ID 要長什麼樣子。整個請求裡有一項不對就全部不做（batchUpdate 的說明），所以它擋得住第二次插欄
- 刪掉已經不在的具名範圍是不是錯誤：文件沒寫。寫入記號（mark_requests）不靠它，只靠「同一個 ID 已經有了是錯誤」

使用範例：
    from services.sheet_requests import write_requests
    requests = write_requests(cells, inserts, deletes, appends, sheet_ids, table_ids)
    requests += page_requests(sheet_id, new_page)
"""
import re
from typing import Dict, List, Mapping, NamedTuple, Optional, Sequence, Tuple

from core.catalog_headers import column_letter
from core.catalog_layout import LayoutChange
from core.catalog_pages import PAGES, LinkedText, NotedText, PageColumn
from services.catalog_ports import (
    CellMark, ColumnMove, NewPage, NewSheet, PageMenus, RowAppend, RowDelete, RowInsert, SheetCell, sheet_range,
)

# 一格的位置：（工作表名稱，從 0 起算的列，從 0 起算的欄）與由它往右下填的內容
PlacedCells = Tuple[str, int, int, Sequence[Sequence[SheetCell]]]

# 給人看的頁一開始至少留幾列空白，直接在表格下面打字就有地方
_SPARE_ROWS = 200


def _rgb(text: str) -> Dict[str, float]:
    """「#33415c」寫成 Google 的顏色"""
    return {name: int(text[start:start + 2], 16) / 255 for name, start in (("red", 1), ("green", 3), ("blue", 5))}


_HEADER_BACKGROUND, _HEADER_TEXT = _rgb("#33415c"), _rgb("#ffffff")
_NEEDED_BACKGROUND = _rgb("#fff4c2")
_COMPUTED_BACKGROUND, _COMPUTED_TEXT = _rgb("#f1f3f4"), _rgb("#5f6368")
_ALERT_TEXT = _rgb("#b45309")
# 看不懂的值：固定的格子底色，不用條件格式（格式說不出看不看得懂）
_UNREADABLE_BACKGROUND = _rgb("#f4c7c3")
_FIRST_BAND, _SECOND_BAND = _rgb("#ffffff"), _rgb("#f3f6fa")
# 欄名列的編輯警告（Google 在有人改它時跳出，不擋死）
_HEADER_WARNING = "欄名"
# 程式用的工作表整張的編輯警告
SHEET_WARNING = "程式用的工作表，請改最前面給人看的幾頁"
# 換過幾次版面記成具名範圍，ID 與名稱都是它接著第幾次（layout_mark）；兩個都不能重複，複製出來的試算表只留著名稱
LAYOUT_MARK_ID, LAYOUT_MARK_NAME = "linglinglayout", "lingling_layout_"
# 寫入記號：這份試算表寫過幾次，也是具名範圍（mark_requests）。第 0 個一直留著，其他留最近幾個
_WRITE_MARK_ID, _WRITE_MARK_NAME = "linglingwrite", "lingling_write_"
_WRITE_MARK = re.compile(rf"(?:{_WRITE_MARK_ID}|{_WRITE_MARK_NAME})([0-9]+)(?:_([0-9a-f]+))?")
_KEPT_WRITE_MARKS = 10


class WriteMarks(NamedTuple):
    """讀到的寫入記號

    Attributes:
        number: 寫過幾次；還沒有記號時是 -1，只有第 0 個時是 0
        ids: 每一個是第幾次、具名範圍的 ID；第 0 個不算
        token: 最後那一次是哪一次寫入留的（每次寫入各抽一個）
    """
    number: int = -1
    ids: Tuple[Tuple[int, str], ...] = ()
    token: str = ""


def write_marks(named: Sequence[Mapping[str, str]]) -> WriteMarks:
    """從試算表的具名範圍（namedRangeId、name）認出寫入記號；複製出來的試算表 ID 會變，只看得出名稱"""
    found = WriteMarks()
    for each in named:
        match = _WRITE_MARK.fullmatch(each.get("name", "")) or _WRITE_MARK.fullmatch(each.get("namedRangeId", ""))
        if match:
            number = int(match.group(1))
            found = WriteMarks(
                max(found.number, number), (*found.ids, (number, each.get("namedRangeId", ""))) if number else found.ids,
                match.group(2) or "" if number >= found.number else found.token,
            )
    return found


def mark_requests(seen: WriteMarks, token: str, sheet_id: int) -> List[dict]:
    """這次寫入照 seen 那時讀到的做；之後別台電腦又寫過時，下一個 ID 已經有了，整個請求就都不生效

    別台寫過好幾次也擋得住，因為記號留最近十個：那個 ID 要別台又寫過十次才會空出來，一台最快十秒寫一次。
    還沒有記號的試算表另外加一個一直留著的第 0 個，兩台都當成第一次時只加得進去一次。

    Args:
        seen: 讀內容之前看到的記號
        token: 這次寫入抽的，之後看得出最後那個記號是不是自己留的
        sheet_id: 記在哪張工作表上，左上角那一格
    """
    number = seen.number + 1 or 1
    marks = [(f"{_WRITE_MARK_ID}{number}", f"{_WRITE_MARK_NAME}{number}_{token}")]
    if seen.number < 0:
        marks.insert(0, (f"{_WRITE_MARK_ID}0", f"{_WRITE_MARK_NAME}0"))
    old = [mark_id for each, mark_id in seen.ids if each <= number - _KEPT_WRITE_MARKS]
    return [{"deleteNamedRange": {"namedRangeId": mark_id}} for mark_id in old] + [
        {"addNamedRange": {"namedRange": {"namedRangeId": mark_id, "name": name, "range": _grid(sheet_id, 0, 1, 0, 1)}}}
        for mark_id, name in marks
    ]


def is_plain(rows: Sequence[Sequence[SheetCell]]) -> bool:
    """每一格都只是文字，沒有連結與說明"""
    return all(isinstance(cell, str) for row in rows for cell in row)


def write_requests(
    cells: Sequence[PlacedCells], inserts: Sequence[RowInsert], deletes: Sequence[RowDelete], appends: Sequence[RowAppend],
    sheet_ids: Mapping[str, int], table_ids: Mapping[str, str], marks: Sequence[CellMark] = (),
) -> List[dict]:
    """改格子與底色、插入與刪掉列、接上新列，列號都以送出前的為準：先改格子，再由下往上插入、由下往上刪除，最後才接新列

    Args:
        cells: 要改的格子
        inserts: 要插入的列
        deletes: 要刪掉的列
        appends: 接在最後一列有內容的列之後的新列
        sheet_ids: 工作表名稱 → sheetId
        table_ids: 有表格的工作表名稱 → 表格的 ID
        marks: 要標紅底或恢復底色的格子
    """
    requests = [_put(sheet_ids[sheet], row, column, rows) for sheet, row, column, rows in cells]
    requests += [
        _background(_grid(sheet_ids[sheet], row - 1, row, column, column + 1), _UNREADABLE_BACKGROUND if wrong else None)
        for sheet, row, column, wrong in marks
    ]
    # 先插入再刪：下面的列先刪掉的話，插在表格最後一列之後的不算在表格裡
    for sheet, after, rows in sorted(inserts, key=lambda insert: (sheet_ids[insert[0]], -insert[1])):
        insert = _dimension("insertDimension", sheet_ids[sheet], after, len(rows))
        # 承上一列的格式；第一列資料的上面是欄名列，改承下一列的
        insert["insertDimension"]["inheritFromBefore"] = after > 1
        # 旁邊那一列標了紅底時不跟著紅
        width = _page_width(sheet)
        plain = [_background(_grid(sheet_ids[sheet], after, after + len(rows), 0, width), None)] if width else []
        requests += [insert, *plain, _put(sheet_ids[sheet], after, 0, rows)]
    for sheet, row in sorted(set(deletes), key=lambda delete: (sheet_ids[delete[0]], -delete[1])):
        above = sum(len(rows) for name, after, rows in inserts if name == sheet and after < row)
        requests.append(_dimension("deleteDimension", sheet_ids[sheet], row - 1 + above, 1))
    for sheet, rows in appends:
        table = {"tableId": table_ids[sheet]} if sheet in table_ids else {}
        fields, width = _fields(rows), _page_width(sheet)
        if width:
            # 表格往下長時 Google 把上一列的底色一起帶下來，上一列標了紅底時不能跟著紅：fields 有底色而格子沒寫就是清掉
            fields += ",userEnteredFormat.backgroundColor"
            rows = [[*row, *[""] * (width - len(row))] for row in rows]
        requests.append({"appendCells": {"sheetId": sheet_ids[sheet], **table, "rows": _row_data(rows), "fields": fields}})
    return requests


def _page_width(sheet: str) -> int:
    """一頁有幾欄；不是給人看的頁時為 0"""
    return next((len(page.columns) for page in PAGES if page.title == sheet), 0)


def _background(grid: dict, color: Optional[dict]) -> dict:
    """把一個範圍的底色改成 color；None 是清掉固定的底色，隔行換色與條件格式又看得到"""
    return _style(grid, {"backgroundColor": color} if color else {}, "backgroundColor")


def add_sheet_requests(sheet_id: int, new_sheet: NewSheet) -> List[dict]:
    """建立一張空的工作表，接在既有的後面；隱藏的一起設編輯警告"""
    if not new_sheet.hidden:
        return [{"addSheet": {"properties": {"sheetId": sheet_id, "title": new_sheet.title}}}]
    return [
        {"addSheet": {"properties": {"sheetId": sheet_id, "title": new_sheet.title, "hidden": True}}}, _warn_sheet(sheet_id),
    ]


def layout_requests(change: LayoutChange, sheet_ids: Mapping[str, int]) -> List[dict]:
    """隱藏工作表、整張設編輯警告，並把工作表依序排到最前面"""
    requests = [_sheet_properties(sheet_ids[sheet], hidden=True) for sheet in change.hide]
    requests += [_warn_sheet(sheet_ids[sheet]) for sheet in change.warn]
    return requests + [_sheet_properties(sheet_ids[sheet], index=index) for index, sheet in enumerate(change.order)]


def rename_request(sheet_id: int, title: str) -> dict:
    """把工作表改名"""
    return _sheet_properties(sheet_id, title=title)


def _sheet_properties(sheet_id: int, **properties: object) -> dict:
    """改一張工作表的幾項性質"""
    return {"updateSheetProperties": {
        "properties": {"sheetId": sheet_id, **properties}, "fields": ",".join(properties),
    }}


def _warn_sheet(sheet_id: int) -> dict:
    """整張工作表設編輯警告"""
    return {"addProtectedRange": {"protectedRange": {
        "range": {"sheetId": sheet_id}, "description": SHEET_WARNING, "warningOnly": True,
    }}}


def add_page_request(sheet_id: int, new_page: NewPage) -> dict:
    """建立一頁的工作表：排在指定的位置，標籤有顏色，留得下一開始的列與空白的列"""
    return {"addSheet": {"properties": {
        "sheetId": sheet_id, "title": new_page.page.title, "index": new_page.index, "tabColor": _HEADER_BACKGROUND,
        "gridProperties": {"rowCount": len(new_page.rows) + _SPARE_ROWS, "columnCount": len(new_page.page.columns) + 1},
    }}}


def _body_style(sheet_id: int, first: int, end: int) -> dict:
    """從第 first 欄到 end 之前，欄名列以外的格式：人會打字的格子都是純文字，包含還沒有內容的列，「6-8」「12:30」才不會
    變成日期與時間"""
    return _style(_grid(sheet_id, 1, None, first, end), {
        "numberFormat": {"type": "TEXT", "pattern": "@"}, "verticalAlignment": "MIDDLE", "wrapStrategy": "WRAP",
        "textFormat": {"fontSize": 10},
    }, "numberFormat", "verticalAlignment", "wrapStrategy", "textFormat.fontSize")


def _header_style(sheet_id: int, first: int, end: int) -> dict:
    """從第 first 欄到 end 之前，欄名列的格式"""
    return _style(_grid(sheet_id, 0, 1, first, end), {
        "backgroundColor": _HEADER_BACKGROUND, "horizontalAlignment": "CENTER", "verticalAlignment": "MIDDLE",
        "wrapStrategy": "WRAP", "textFormat": {"bold": True, "foregroundColor": _HEADER_TEXT, "fontSize": 10},
    }, "backgroundColor", "horizontalAlignment", "verticalAlignment", "wrapStrategy", "textFormat")


def layout_mark(number: int, sheet_id: int) -> dict:
    """記下這份試算表第幾次換版面：另一台電腦也照同一次讀到的來換時，同一個 ID 已經有了，整個請求失敗

    Args:
        number: 第幾次；讀的時候有幾次，這次就是下一次
        sheet_id: 記在哪張工作表上，左上角那一格
    """
    return {"addNamedRange": {"namedRange": {
        "namedRangeId": f"{LAYOUT_MARK_ID}{number}", "name": f"{LAYOUT_MARK_NAME}{number}", "range": _grid(sheet_id, 0, 1, 0, 1),
    }}}


def room_requests(sheet_id: int, at: int, count: int) -> List[dict]:
    """程式用的工作表在第 at 欄之前插進 count 個空欄"""
    insert = _dimension("insertDimension", sheet_id, at, count, "COLUMNS")
    insert["insertDimension"]["inheritFromBefore"] = at > 0
    return [insert]


def wider_request(sheet_id: int, count: int) -> dict:
    """最右邊加 count 欄：寫到格線外面會失敗"""
    return {"appendDimension": {"sheetId": sheet_id, "dimension": "COLUMNS", "length": count}}


def column_requests(sheet_id: int, move: ColumnMove, table: Optional[Mapping[str, object]] = None) -> List[dict]:
    """既有的一頁換版面：由右往左刪掉幾欄，再由左往右插進幾欄並設好格式；插進來的先清掉從旁邊帶來的格式與選單

    Args:
        sheet_id: 頁的 sheetId
        move: 換掉哪幾欄
        table: 換之前的表格（tableId 與 range）；沒有表格時為 None
    """
    count = len(move.page.columns)
    requests = [_dimension("deleteDimension", sheet_id, index, 1, "COLUMNS") for index in sorted(move.removed, reverse=True)]
    for index in sorted(move.added):
        insert = _dimension("insertDimension", sheet_id, index, 1, "COLUMNS")
        insert["insertDimension"]["inheritFromBefore"] = True
        requests += [
            insert, _style(_grid(sheet_id, 1, None, index, index + 1), {}, "horizontalAlignment", "backgroundColor"),
            {"setDataValidation": {"range": _grid(sheet_id, 1, None, index, index + 1)}},
            _body_style(sheet_id, index, index + 1), _header_style(sheet_id, index, index + 1),
            *_column_requests(sheet_id, index, move.page.columns[index], count, hidden=False),
        ]
    if table is not None and "endColumnIndex" in table["range"]:
        area = {**table["range"], "sheetId": sheet_id}
        kept = area["endColumnIndex"] - sum(index < area["endColumnIndex"] for index in move.removed)
        # 人拉進表格裡的欄照樣算在裡面
        area["endColumnIndex"] = kept + len(move.added)
        requests.append({"updateTable": {"table": {"tableId": table["tableId"], "range": area}, "fields": "range"}})
    return requests


def page_requests(sheet_id: int, new_page: NewPage) -> List[dict]:
    """剛建立的一頁的欄名、內容與格式，最後建表格、設選單"""
    columns = new_page.page.columns
    count = len(columns)
    requests = [
        _body_style(sheet_id, 0, count), _put(sheet_id, 0, 0, [new_page.header]), _header_style(sheet_id, 0, count),
    ]
    if new_page.rows:
        requests.append(_put(sheet_id, 1, 0, new_page.rows))
    for index, column in enumerate(columns):
        requests += _column_requests(sheet_id, index, column, count, hidden=index == 1)
    requests += [
        {"addProtectedRange": {"protectedRange": {
            "range": _grid(sheet_id, 0, 1, 0, count), "description": _HEADER_WARNING, "warningOnly": True,
        }}},
        {"updateSheetProperties": {
            "properties": {"sheetId": sheet_id, "gridProperties": {"frozenRowCount": 1, "frozenColumnCount": 2}},
            "fields": "gridProperties(frozenRowCount,frozenColumnCount)",
        }},
        {"addTable": {"table": {
            "name": new_page.page.title,
            # 表格至少要有一列資料；還沒有曲目時留一列空白
            "range": _grid(sheet_id, 0, max(len(new_page.rows), 1) + 1, 0, count),
            "columnProperties": _table_columns(new_page.header),
            "rowsProperties": {
                "headerColorStyle": {"rgbColor": _HEADER_BACKGROUND}, "firstBandColorStyle": {"rgbColor": _FIRST_BAND},
                "secondBandColorStyle": {"rgbColor": _SECOND_BAND},
            },
        }}},
    ]
    return requests + _source_menus(sheet_id, columns)


def menu_requests(sheet_id: int, table_id: Optional[str], menus: PageMenus) -> List[dict]:
    """重設已經有的一頁的選單；沒有表格時（被人拿掉）只設取自別張工作表的"""
    requests = [{"updateTable": {
        "table": {"tableId": table_id, "columnProperties": _table_columns(menus.header)}, "fields": "columnProperties",
    }}] if table_id else []
    return requests + _source_menus(sheet_id, menus.page.columns)


def _table_columns(header: Sequence[NotedText]) -> List[dict]:
    """表格各欄的名稱；有固定選項的欄是下拉選單"""
    return [
        {"columnIndex": index, "columnName": name.text, **({"columnType": "DROPDOWN", "dataValidationRule": {"condition": {
            "type": "ONE_OF_LIST", "values": [{"userEnteredValue": choice} for choice in name.choices],
        }}} if name.choices else {})}
        for index, name in enumerate(header)
    ]


def _source_menus(sheet_id: int, columns: Sequence[PageColumn]) -> List[dict]:
    """取自別張工作表的選單，對整欄設"""
    return [
        {"setDataValidation": {"range": _grid(sheet_id, 1, None, index, index + 1), "rule": {
            "condition": {"type": "ONE_OF_RANGE", "values": [{"userEnteredValue": _menu_source(*column.menu)}]},
            "strict": False, "showCustomUi": True,
        }}}
        for index, column in enumerate(columns) if column.menu
    ]


def _column_requests(sheet_id: int, index: int, column: PageColumn, count: int, hidden: bool) -> List[dict]:
    """一欄的寬度與呈現：置中、算出來的灰底灰字、空白時淡黃底、警示的橘色粗體

    底色都用條件格式：固定的底色在表格變長時會被 Google 重設，之後加的列就沒有了。

    Args:
        sheet_id: 頁的 sheetId
        index: 第幾欄（從 0 起算）
        column: 這一欄
        count: 這一頁有幾欄
        hidden: 是不是藏起來的
    """
    body = _grid(sheet_id, 1, None, index, index + 1)
    here, key = f"{column_letter(index)}2", "$A2"
    requests = [{"updateDimensionProperties": {
        "range": {"sheetId": sheet_id, "dimension": "COLUMNS", "startIndex": index, "endIndex": index + 1},
        "properties": {"pixelSize": column.width, "hiddenByUser": hidden}, "fields": "pixelSize,hiddenByUser",
    }}]
    if column.centered:
        requests.append(_style(body, {"horizontalAlignment": "CENTER"}, "horizontalAlignment"))
    if column.computed:
        # 不設編輯警告：整欄設了之後，在瀏覽器裡排序與插入列都會跳出警告
        requests.append(_rule(body, f"=LEN({key})>0", {
            "backgroundColor": _COMPUTED_BACKGROUND, "textFormat": {"foregroundColor": _COMPUTED_TEXT},
        }))
    if column.needed:
        # 只在主要那一欄有內容的列生效，填了立刻恢復
        requests.append(_rule(body, f"=AND(LEN({key})>0,LEN(TRIM({here}))=0)", {"backgroundColor": _NEEDED_BACKGROUND}))
    if column.required:
        last = column_letter(count - 1)
        requests.append(_rule(
            body, f"=AND(LEN(TRIM({here}))=0,COUNTA($A2:${last}2)>0)", {"backgroundColor": _NEEDED_BACKGROUND},
        ))
    if column.alerts:
        # 後加的規則先看；帶著灰底，不靠兩條規則一起套用
        plain = {"backgroundColor": _COMPUTED_BACKGROUND} if column.computed else {}
        starts = ",".join(f'LEFT(${here},{len(alert)})="{alert}"' for alert in column.alerts)
        requests.append(_rule(body, f"=OR({starts})", {**plain, "textFormat": {"bold": True, "foregroundColor": _ALERT_TEXT}}))
    return requests


def _menu_source(sheet: str, letter: str) -> str:
    """選單的來源：一張工作表的一欄，不含標題列"""
    return f"={sheet_range(sheet, f'${letter}$2:${letter}')}"


def _put(sheet_id: int, row: int, column: int, rows: Sequence[Sequence[SheetCell]]) -> dict:
    """從一格往右下填內容"""
    return {"updateCells": {
        "start": {"sheetId": sheet_id, "rowIndex": row, "columnIndex": column},
        "rows": _row_data(rows), "fields": _fields(rows),
    }}


def _row_data(rows: Sequence[Sequence[SheetCell]]) -> List[dict]:
    """列寫成 RowData；空白的格子留空"""
    return [{"values": [_cell_data(cell) for cell in row]} for row in rows]


def _cell_data(cell: SheetCell) -> dict:
    """一格的內容：文字是 stringValue，連結是整段文字的 textFormatRuns，說明是附註"""
    text = cell if isinstance(cell, str) else cell.text
    data: dict = {"userEnteredValue": {"stringValue": text}} if text else {}
    if isinstance(cell, LinkedText) and cell.url and text:
        data["textFormatRuns"] = [{"format": {"link": {"uri": cell.url}}}]
    if isinstance(cell, NotedText) and cell.note:
        data["note"] = cell.note
    return data


def _fields(rows: Sequence[Sequence[SheetCell]]) -> str:
    """這幾格要改的部分：有連結欄時連同連結（清成空白也要清掉連結），有說明時連同說明"""
    kinds = {type(cell) for row in rows for cell in row}
    return ",".join(
        ["userEnteredValue"] + (["textFormatRuns"] if LinkedText in kinds else []) + (["note"] if NotedText in kinds else [])
    )


def _dimension(kind: str, sheet_id: int, start: int, count: int, dimension: str = "ROWS") -> dict:
    """插入或刪掉 count 列（從 0 起算的 start 起）；dimension 是 COLUMNS 時是欄"""
    return {kind: {"range": {"sheetId": sheet_id, "dimension": dimension, "startIndex": start, "endIndex": start + count}}}


def _grid(sheet_id: int, first_row: int, end_row: Optional[int], first_column: int, end_column: int) -> dict:
    """一個範圍，從 0 起算、不含結束；end_row 為 None 時不限到哪一列（之後加的列也算）"""
    grid = {
        "sheetId": sheet_id, "startRowIndex": first_row, "startColumnIndex": first_column, "endColumnIndex": end_column,
    }
    return grid if end_row is None else {**grid, "endRowIndex": end_row}


def _style(grid: dict, look: dict, *fields: str) -> dict:
    """把一個範圍的格式改成 look，只動 fields"""
    return {"repeatCell": {
        "range": grid, "cell": {"userEnteredFormat": look}, "fields": ",".join(f"userEnteredFormat.{name}" for name in fields),
    }}


def _rule(grid: dict, formula: str, look: dict) -> dict:
    """條件格式：公式成立的格子換成 look"""
    return {"addConditionalFormatRule": {"index": 0, "rule": {"ranges": [grid], "booleanRule": {
        "condition": {"type": "CUSTOM_FORMULA", "values": [{"userEnteredValue": formula}]}, "format": look,
    }}}}
