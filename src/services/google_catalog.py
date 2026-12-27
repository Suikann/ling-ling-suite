# -*- coding: utf-8 -*-
"""
譜庫的通事：接 Google 的試算表與 Drive

很薄，只做兩件事：把關口（services/catalog_ports.py）的呼叫轉成 Google API 請求，
把 Google 丟出的例外轉成六種錯誤類別（CatalogError）。全程式只有這裡匯入 googleapiclient，
而且是在第一次用到時才匯入：只匯入譜庫服務與關口的模組不會載入 Google 程式庫。

同一個通事物件可能被幾個背景執行緒同時使用，而 httplib2 不能多執行緒共用，所以每個通事一次只送一個請求。

使用範例：
    from services.google_catalog import open_google_catalog, catalog_error_from
    catalog = open_google_catalog(auth, spreadsheet_id)   # 拿不到憑證時丟出 CatalogError（要在背景執行緒呼叫）
    setup = open_google_drive(auth)                       # 還沒有譜庫目錄時（譜庫設定）
    error = catalog_error_from(exception)                 # CatalogError，kind 為六種類別之一
"""
import copy
import io
import itertools
import json
import re
import threading
import time
import uuid
from typing import TYPE_CHECKING, Any, Callable, Collection, Dict, List, Mapping, Optional, Sequence

from core.catalog_constants import DRIVE_FOLDER_MIME, DRIVE_PDF_MIME
from core.catalog_errors import CatalogError, CatalogErrorKind, exception_message
from core.constants import CATALOG_SPREADSHEET_ID_KEY
from core.catalog_layout import SheetState
from core.catalog_models import DriveFile, DriveListing, DriveRevision
from core.catalog_pages import LinkedText
from services.catalog_ports import SheetCell, SheetsPort, SheetWrite
from services.catalog_service import CatalogService
from services.google_auth_service import GoogleAuthService, LoginReason
from services.sheet_requests import (
    LAYOUT_MARK_ID, LAYOUT_MARK_NAME, SHEET_WARNING, PlacedCells, WriteMarks, add_page_request, add_sheet_requests, column_requests,
    is_plain, layout_mark, layout_requests, mark_requests, menu_requests, page_requests, rename_request, room_requests, wider_request,
    write_marks, write_requests,
)

if TYPE_CHECKING:
    from google.oauth2.credentials import Credentials

# 403 裡算「達到用量上限」的 reason（去掉底線、轉小寫後比對；Sheets 寫成 RATE_LIMIT_EXCEEDED）
_USAGE_LIMIT_REASONS = {"ratelimitexceeded", "userratelimitexceeded", "quotaexceeded", "dailylimitexceeded"}
# 403 裡雲端硬碟的空間用完了的 reason（比對法同上）
_NO_SPACE_REASONS = {"storagequotaexceeded"}
# HTTP 狀態碼對應的類別；403 另看 reason，其餘狀態碼為其他
_STATUS_KINDS = {
    401: CatalogErrorKind.SIGN_IN,
    403: CatalogErrorKind.NO_PERMISSION,
    404: CatalogErrorKind.NOT_FOUND,
    409: CatalogErrorKind.EXISTS,
    429: CatalogErrorKind.RATE_LIMITED,
}
# Drive 列出檔案時一頁最多幾筆（API 上限 1000）
_DRIVE_PAGE_SIZE = 1000
_DRIVE_ONE_FILE_FIELDS = "id, name, mimeType, parents, md5Checksum, headRevisionId, trashed, modifiedTime"
# 比這大的檔改用 resumable 上傳（分段送出，斷線時不必整份重送）；一段的大小要是 256 KB 的倍數
_RESUMABLE_THRESHOLD = 5 * 1024 * 1024
_RESUMABLE_CHUNK_SIZE = 5 * 1024 * 1024
_DRIVE_FILE_FIELDS = f"nextPageToken, files({_DRIVE_ONE_FILE_FIELDS})"
# 列出版本時一頁最多幾個（API 上限 1000；Drive 最多留最近 100 個版本，一頁就列完）
_REVISION_PAGE_SIZE = 1000
# 譜庫服務寫入的一格範圍：「'工作表'!欄列」（工作表名裡的單引號寫成兩個）
_CELL_RANGE = re.compile(r"'((?:[^']|'')*)'!([A-Z]+)([0-9]+)")
# 範圍裡的工作表名稱
_RANGE_SHEET = re.compile(r"'((?:[^']|'')*)'")
# 讀連同連結的內容時要的欄位（_cell_link）
_LINKED_FIELDS = (
    "sheets(properties.title,data.rowData.values(formattedValue,userEnteredValue.formulaValue,hyperlink,"
    "textFormatRuns.format.link.uri,chipRuns.chip.richLinkProperties.uri))"
)
# 列出工作表時要的欄位
_SHEET_FIELDS = (
    "sheets(properties(sheetId,title,hidden,gridProperties(columnCount)),tables(tableId,name,range),"
    "protectedRanges(range,description)),namedRanges(namedRangeId,name)"
)
# 具名範圍的哪一欄以什麼開頭時，是換過版面的記號（services/sheet_requests.py 的 layout_mark）
_LAYOUT_MARKS = (("namedRangeId", LAYOUT_MARK_ID), ("name", LAYOUT_MARK_NAME))


def open_google_catalog(
    auth: GoogleAuthService, spreadsheet_id: str, root_folder_id: str = "", sleep: Callable[[float], None] = time.sleep,
    guards_writes: bool = False,
) -> CatalogService:
    """以登入服務的憑證建立接 Google 的譜庫服務（會續期憑證，要在背景執行緒呼叫）

    Args:
        auth: Google 登入服務
        spreadsheet_id: 譜庫目錄的 ID
        root_folder_id: 譜庫根資料夾的 Drive ID（收進新的曲目而還沒有「樂譜」時建在這裡）；不收進的地方省略
        sleep: 達到用量上限時怎麼等
        guards_writes: 每次寫入都帶寫入記號（CatalogService）

    Returns:
        接上 Google 試算表與 Drive 的譜庫服務

    Raises:
        CatalogError: 沒設定試算表 ID 時為找不到；拿不到憑證時，連不上 Google 為斷網，其餘（沒登入、
            安全儲存沒解鎖、Google 不認這個權杖）為要重新登入
    """
    if not spreadsheet_id:
        raise CatalogError(CatalogErrorKind.NOT_FOUND, f"{CATALOG_SPREADSHEET_ID_KEY} is empty")
    credentials = _credentials(auth)
    return CatalogService(
        GoogleSheets(spreadsheet_id, credentials), GoogleDrive(credentials), sleep, root_folder_id=root_folder_id,
        guards_writes=guards_writes,
    )


def open_google_drive(
    auth: GoogleAuthService, sleep: Callable[[float], None] = time.sleep, guards_writes: bool = False,
) -> CatalogService:
    """還沒有譜庫目錄時，以登入服務的憑證建立接 Google 的譜庫服務（要在背景執行緒呼叫）

    譜庫設定以它瀏覽 Drive 資料夾、找資料夾裡的試算表、建立新的譜庫目錄；讀寫譜庫目錄的方法都丟出找不到。

    Args:
        auth: Google 登入服務
        sleep: 達到用量上限時怎麼等
        guards_writes: 同 open_google_catalog

    Returns:
        接上 Google Drive、還沒有連著譜庫目錄的譜庫服務

    Raises:
        CatalogError: 拿不到憑證時，連不上 Google 為斷網，其餘為要重新登入
    """
    credentials = _credentials(auth)
    return CatalogService(GoogleSheets("", credentials), GoogleDrive(credentials), sleep, guards_writes=guards_writes)


def _credentials(auth: GoogleAuthService) -> "Credentials":
    """登入服務的憑證；拿不到時依原因丟出斷網或要重新登入"""
    credentials = auth.get_credentials()
    if credentials is None:
        reason = auth.status().reason
        kind = CatalogErrorKind.OFFLINE if reason is LoginReason.UNREACHABLE else CatalogErrorKind.SIGN_IN
        raise CatalogError(kind, f"no Google credentials: {reason.value if reason else 'not signed in'}")
    return credentials


class _Gateway:
    """通事的共用部分：建出 Google API 的用戶端，一次送一個請求，例外轉成 CatalogError"""

    def __init__(self, api: str, version: str, credentials: Optional["Credentials"], http: Any):
        """
        Args:
            api: API 名稱（"sheets"、"drive"）
            version: API 版本
            credentials: Google 憑證；給 http 時省略
            http: 代替網路的 httplib2.Http（測試用）；省略時以 credentials 建立
        """
        from googleapiclient.discovery import build
        options = {"http": http} if http is not None else {"credentials": credentials}
        self._api = build(api, version, cache_discovery=False, static_discovery=True, **options)
        self._lock = threading.Lock()

    def _execute(self, request) -> dict:
        """送出一個請求，回傳回應的 JSON 內容；失敗時丟出 CatalogError"""
        return self._send(request) or {}

    def _send(self, request) -> Any:
        """送出一個請求，回傳回應本身（JSON 內容，或下載的原始位元組）；失敗時丟出 CatalogError"""
        with self._lock:
            try:
                return request.execute()
            except Exception as e:
                raise catalog_error_from(e) from e


class GoogleSheets(_Gateway):
    """試算表關口的通事：一份 Google 試算表"""

    def __init__(self, spreadsheet_id: str, credentials: Optional["Credentials"] = None, http: Any = None):
        """
        Args:
            spreadsheet_id: 譜庫目錄的 ID；還沒有譜庫目錄時為空字串，只能建立新的試算表
            credentials: Google 憑證
            http: 代替網路的 httplib2.Http（測試用）
        """
        super().__init__("sheets", "v4", credentials, http)
        self._spreadsheet_id = spreadsheet_id
        # 讀到或建立工作表時記下的 sheetId（spreadsheets.batchUpdate 以它指定工作表）
        self._sheet_ids: Dict[str, int] = {}
        # 給人看的頁的表格 ID（新增列要指定它，表格才會跟著變長）
        self._table_ids: Dict[str, str] = {}
        # 有表格的工作表 → 表格（tableId 與 range），換版面時照它算新的寬度
        self._tables: Dict[str, dict] = {}
        # 上次列出工作表時，這份試算表換過幾次版面（services/sheet_requests.py 的 layout_mark）
        self._layouts = 0
        # 上次列出工作表時的寫入記號（services/sheet_requests.py 的 mark_requests）
        self._marks = WriteMarks()

    def opened(self, spreadsheet_id: str) -> SheetsPort:
        """同一個登入、連著另一份試算表的通事；共用用戶端與鎖，記下的 sheetId 另外記"""
        other = copy.copy(self)
        other._spreadsheet_id, other._sheet_ids, other._table_ids, other._tables, other._layouts = spreadsheet_id, {}, {}, {}, 0
        other._marks = WriteMarks()
        return other

    def _bound_id(self) -> str:
        """連著的試算表 ID；沒有時不送請求，丟出找不到"""
        if not self._spreadsheet_id:
            raise CatalogError(CatalogErrorKind.NOT_FOUND, f"{CATALOG_SPREADSHEET_ID_KEY} is empty")
        return self._spreadsheet_id

    def read_ranges(self, ranges: Sequence[str]) -> List[List[List[str]]]:
        """讀多個範圍（values.batchGet）"""
        response = self._execute(self._api.spreadsheets().values().batchGet(
            spreadsheetId=self._bound_id(), ranges=list(ranges),
        ))
        return [
            [[str(value) for value in row] for row in value_range.get("values", [])]
            for value_range in response.get("valueRanges", [])
        ]

    def read_linked(self, ranges: Sequence[str]) -> List[List[List[LinkedText]]]:
        """讀多個範圍連同每一格的連結（spreadsheets.get，includeGridData）"""
        response = self._execute(self._api.spreadsheets().get(
            spreadsheetId=self._bound_id(), ranges=list(ranges), includeGridData=True, fields=_LINKED_FIELDS,
        ))
        # 回應依工作表分，每張工作表的 data 依它的範圍在請求裡的順序
        grids = {
            sheet.get("properties", {}).get("title", ""): iter(sheet.get("data", [])) for sheet in response.get("sheets", [])
        }
        return [
            _linked_rows(next(grids.get(_RANGE_SHEET.match(text).group(1).replace("''", "'"), iter(())), {})) for text in ranges
        ]

    def write_cells(self, write: SheetWrite) -> None:
        """一次寫入 write 的全部改動：只改純文字的格子、不帶寫入記號時是 values.batchUpdate（RAW）；其餘是一個 spreadsheets.batchUpdate
        （services/sheet_requests.py），新工作表的 sheetId 自己挑還沒用過的，後面的改動才指得到

        sheetId 與表格的 ID 取自之前讀到或建立的工作表；有沒見過的工作表時先讀一次。寫入失敗時忘掉記下的，
        工作表被人刪掉重建過時，重送就會讀到新的。
        """
        if write.only_cells and not write.guarded and all(is_plain(rows) for _, rows in write.cells):
            self._execute(self._api.spreadsheets().values().batchUpdate(
                spreadsheetId=self._bound_id(),
                body={"valueInputOption": "RAW", "data": [{"range": r, "values": v} for r, v in write.cells]},
            ))
            return
        cells, renames = [_placed_cells(text, rows) for text, rows in write.cells], write.renames
        created = [sheet.title for sheet in write.new_sheets] + [new_page.page.title for new_page in write.new_pages]
        touched = {sheet for sheet, *_ in (*cells, *write.appends, *write.deletes, *write.inserts, *write.marks)}
        touched |= {*write.layout.hide, *write.layout.warn, *write.layout.order}
        touched |= {changed.page.title for changed in (*write.menus, *write.columns)}
        touched |= {sheet for sheet, *_ in (*write.rooms, *write.wider)}
        now = {title: old for old, title in renames.items()}
        known = self._ids_of({now.get(title, title) for title in touched - set(created)} | set(renames))
        ids = {renames.get(title, title): sheet_id for title, sheet_id in known.items()}
        table_ids = {renames.get(title, title): table_id for title, table_id in self._table_ids.items()}
        unused = (number for number in itertools.count() if number not in self._sheet_ids.values())
        new_ids = dict(zip(created, unused))
        ids.update(new_ids)
        token = uuid.uuid4().hex[:8]
        requests: List[dict] = mark_requests(self._marks, token, min(self._sheet_ids.values())) if write.guarded else []
        requests += [rename_request(ids[title], title) for title in renames.values()]
        if write.moves_columns:
            first = write.columns[0].page.title if write.columns else write.rooms[0][0]
            requests.append(layout_mark(self._layouts + 1, ids[first]))
        tables = {renames.get(title, title): table for title, table in self._tables.items()}
        for move in write.columns:
            requests += column_requests(ids[move.page.title], move, tables.get(move.page.title))
        for sheet, at, count in write.rooms:
            requests += room_requests(ids[sheet], at, count)
        requests += [wider_request(ids[sheet], count) for sheet, count in write.wider]
        for sheet in write.new_sheets:
            requests += add_sheet_requests(ids[sheet.title], sheet)
        requests += [add_page_request(ids[new_page.page.title], new_page) for new_page in write.new_pages]
        requests += write_requests(cells, write.inserts, write.deletes, write.appends, ids, table_ids, write.marks)
        for new_page in write.new_pages:
            requests += page_requests(ids[new_page.page.title], new_page)
        for changed in write.menus:
            title = changed.page.title
            requests += menu_requests(ids[title], table_ids.get(title), changed)
        requests += layout_requests(write.layout, ids)
        try:
            self._execute(self._api.spreadsheets().batchUpdate(
                spreadsheetId=self._bound_id(), body={"requests": requests},
            ))
        except CatalogError as error:
            self._sheet_ids, self._table_ids, self._tables = {}, {}, {}
            if write.guarded and error.kind is CatalogErrorKind.OTHER and self._is_outrun(token):
                raise CatalogError(CatalogErrorKind.OUTRUN, str(error)) from error
            raise
        self._sheet_ids = {
            **{title: sheet_id for title, sheet_id in self._sheet_ids.items() if title not in renames}, **ids,
        }
        self._table_ids = table_ids
        self._layouts += write.moves_columns

    def _is_outrun(self, token: str) -> bool:
        """帶著寫入記號的請求沒成，是不是因為別台電腦先寫了：再看一次記號，不從 Google 的錯誤訊息猜

        記號沒有變的不是（例如 Google 不收自己取的 ID）；最後那個是自己留的也不是，那是寫進去了、回應卻說出錯。
        """
        response = self._execute(self._api.spreadsheets().get(
            spreadsheetId=self._bound_id(), fields="namedRanges(namedRangeId,name)",
        ))
        now = write_marks(response.get("namedRanges", []))
        return now != self._marks and now.token != token

    def _ids_of(self, sheets: Collection[str]) -> Dict[str, int]:
        """這幾張工作表的 sheetId；有沒記下的（或一張都還沒記下）時先讀一次，試算表裡沒有的丟出 CatalogError"""
        if not self._sheet_ids or not set(sheets) <= set(self._sheet_ids):
            layouts, marks = self._layouts, self._marks
            self.sheet_titles()
            self._layouts, self._marks = layouts, marks  # 要寫的是照先前讀到的算的：之後有人換過版面，這次就不能成
        missing = set(sheets) - set(self._sheet_ids)
        if missing:
            raise CatalogError(CatalogErrorKind.OTHER, f"no sheet named {sorted(missing)}")
        return {sheet: self._sheet_ids[sheet] for sheet in sheets}

    def sheet_titles(self) -> List[str]:
        """列出所有工作表的名稱（sheet_states）"""
        return [sheet.title for sheet in self.sheet_states()]

    def sheet_states(self) -> List[SheetState]:
        """列出所有工作表（spreadsheets.get，不取內容），記下 sheetId 與表格的 ID"""
        response = self._execute(self._api.spreadsheets().get(spreadsheetId=self._bound_id(), fields=_SHEET_FIELDS))
        properties = [sheet.get("properties", {}) for sheet in response.get("sheets", [])]
        self._sheet_ids = {p["title"]: p["sheetId"] for p in properties if "title" in p and "sheetId" in p}
        # 只認從第一列開始的表格，人在旁邊另外加的不算
        tables = {
            sheet["properties"]["title"]: table
            for sheet in response.get("sheets", []) for table in sheet.get("tables", [])
            if not table.get("range", {}).get("startRowIndex") and not table.get("range", {}).get("startColumnIndex")
        }
        self._table_ids = {title: table["tableId"] for title, table in tables.items()}
        self._tables = tables
        named = response.get("namedRanges", [])
        self._marks = write_marks(named)
        marks = ((each.get(field, ""), prefix) for each in named for field, prefix in _LAYOUT_MARKS)
        numbers = (mark.removeprefix(prefix) for mark, prefix in marks if mark.startswith(prefix))
        self._layouts = max((int(number) for number in numbers if number.isdigit()), default=0)
        return [
            SheetState(
                sheet.get("properties", {}).get("title", ""), bool(sheet.get("properties", {}).get("hidden", False)),
                any(_covers_sheet(protected) for protected in sheet.get("protectedRanges", [])),
                tables.get(sheet.get("properties", {}).get("title", ""), {}).get("name", ""),
                sheet.get("properties", {}).get("gridProperties", {}).get("columnCount", 0),
                str(sheet.get("properties", {}).get("sheetId", "")),
            )
            for sheet in response.get("sheets", [])
        ]

    def create_spreadsheet(self, title: str, sheets: Mapping[str, Sequence[Sequence[str]]]) -> str:
        """建立一份新的試算表（spreadsheets.create）：每張工作表寫好一開始的列並凍結標題列"""
        response = self._execute(self._api.spreadsheets().create(fields="spreadsheetId", body={
            "properties": {"title": title},
            "sheets": [
                {
                    "properties": {"title": name, "gridProperties": {"frozenRowCount": 1}},
                    "data": [{"startRow": 0, "startColumn": 0, "rowData": [
                        {"values": [{"userEnteredValue": {"stringValue": str(value)}} for value in row]}
                        for row in rows
                    ]}],
                }
                for name, rows in sheets.items()
            ],
        }))
        return response["spreadsheetId"]


class GoogleDrive(_Gateway):
    """Drive 關口的通事"""

    def __init__(self, credentials: Optional["Credentials"] = None, http: Any = None):
        """
        Args:
            credentials: Google 憑證
            http: 代替網路的 httplib2.Http（測試用）
        """
        super().__init__("drive", "v3", credentials, http)

    def list_files(self, query: str, page_token: str = "") -> DriveListing:
        """以查詢字串列出檔案的一頁（files.list，依名稱排序）"""
        response = self._execute(self._api.files().list(
            q=query, fields=_DRIVE_FILE_FIELDS, orderBy="name", pageSize=_DRIVE_PAGE_SIZE,
            pageToken=page_token or None,
        ))
        files = [_drive_file(item) for item in response.get("files", [])]
        return DriveListing(files, response.get("nextPageToken", ""))

    def get_file(self, file_id: str) -> DriveFile:
        """取一個檔案的中繼資料（files.get）"""
        return _drive_file(self._execute(self._api.files().get(fileId=file_id, fields=_DRIVE_ONE_FILE_FIELDS)))

    def create_folder(self, name: str, parent: str, file_id: str = "") -> DriveFile:
        """在 parent 裡建立資料夾（files.create）；給了 file_id 時以它為 ID"""
        body = {"name": name, "mimeType": DRIVE_FOLDER_MIME, "parents": [parent]}
        if file_id:
            body["id"] = file_id
        return _drive_file(self._execute(self._api.files().create(body=body, fields=_DRIVE_ONE_FILE_FIELDS)))

    def generate_ids(self, count: int) -> List[str]:
        """預先要 count 個檔案 ID（files.generateIds）"""
        response = self._execute(self._api.files().generateIds(count=count, space="drive", type="files"))
        return list(response.get("ids", []))

    def upload(self, file_id: str, name: str, parent: str, content: bytes) -> DriveFile:
        """以指定 ID 上傳 PDF（files.create）；大檔用 resumable 上傳"""
        return _drive_file(self._execute(self._api.files().create(
            body={"id": file_id, "name": name, "parents": [parent]}, media_body=_media(content),
            fields=_DRIVE_ONE_FILE_FIELDS,
        )))

    def copy(self, source_id: str, file_id: str, name: str, parent: str) -> DriveFile:
        """以指定 ID 把檔複製到 parent 裡（files.copy）"""
        return _drive_file(self._execute(self._api.files().copy(
            fileId=source_id, body={"id": file_id, "name": name, "parents": [parent]}, fields=_DRIVE_ONE_FILE_FIELDS,
        )))

    def update_content(
        self, file_id: str, content: bytes, name: str = "", add_parent: str = "", remove_parents: Sequence[str] = (),
    ) -> DriveFile:
        """換掉內容並改名、搬移（files.update）；大檔用 resumable 上傳"""
        return _drive_file(self._execute(self._api.files().update(
            fileId=file_id, body={"name": name} if name else {}, media_body=_media(content),
            addParents=add_parent or None, removeParents=",".join(remove_parents) or None,
            fields=_DRIVE_ONE_FILE_FIELDS,
        )))

    def rename_or_move(self, file_id: str, name: str = "", add_parent: str = "", remove_parents: Sequence[str] = ()) -> None:
        """改名與搬移（files.update）"""
        self._execute(self._api.files().update(
            fileId=file_id, body={"name": name} if name else {}, fields="id",
            addParents=add_parent or None, removeParents=",".join(remove_parents) or None,
        ))

    def move_to_trash(self, file_id: str) -> None:
        """丟進垃圾桶（files.update）"""
        self._execute(self._api.files().update(fileId=file_id, body={"trashed": True}, fields="id"))

    def take_out_of_trash(self, file_id: str) -> None:
        """從垃圾桶拿回來（files.update）"""
        self._execute(self._api.files().update(fileId=file_id, body={"trashed": False}, fields="id"))

    def download(self, file_id: str) -> bytes:
        """下載內容（files.get，alt=media），回傳原始位元組"""
        return self._send(self._api.files().get_media(fileId=file_id)) or b""

    def list_revisions(self, file_id: str) -> List[DriveRevision]:
        """列出 Drive 還留著的版本（revisions.list），由舊到新"""
        response = self._execute(self._api.revisions().list(
            fileId=file_id, fields="revisions(id,md5Checksum,keepForever)", pageSize=_REVISION_PAGE_SIZE,
        ))
        return [
            DriveRevision(item["id"], item.get("md5Checksum", ""), bool(item.get("keepForever", False)))
            for item in response.get("revisions", [])
        ]

    def keep_revision(self, file_id: str, revision_id: str, keep: bool) -> None:
        """設定版本的 keepForever（revisions.update）"""
        self._execute(self._api.revisions().update(
            fileId=file_id, revisionId=revision_id, body={"keepForever": keep}, fields="id",
        ))

    def download_revision(self, file_id: str, revision_id: str) -> bytes:
        """下載一個版本的內容（revisions.get，alt=media），回傳原始位元組"""
        return self._send(self._api.revisions().get_media(fileId=file_id, revisionId=revision_id)) or b""


def _covers_sheet(protected: dict) -> bool:
    """一個保護範圍是不是整張工作表：泠靈設的編輯警告，或人自己對整張設的"""
    limits = {"startRowIndex", "endRowIndex", "startColumnIndex", "endColumnIndex"}
    whole = "range" in protected and not limits & set(protected["range"])
    return whole or protected.get("description") == SHEET_WARNING


def _placed_cells(text: str, rows: Sequence[Sequence[SheetCell]]) -> PlacedCells:
    """譜庫服務寫入的一格範圍（_CELL_RANGE）與內容，寫成工作表名稱、從 0 起算的列與欄、內容"""
    match = _CELL_RANGE.fullmatch(text)
    return match.group(1).replace("''", "'"), int(match.group(3)) - 1, _column_index(match.group(2)), rows


def _column_index(letters: str) -> int:
    """A1 表示法的欄字母轉成從 0 起算的欄號（A 為 0、Z 為 25、AA 為 26）"""
    index = 0
    for letter in letters:
        index = index * 26 + ord(letter) - ord("A") + 1
    return index - 1


def _linked_rows(grid: dict) -> List[List[LinkedText]]:
    """spreadsheets.get 的一個範圍寫成每列的文字與連結；每列結尾的空格與結尾的空列去掉，跟 values.batchGet 一樣"""
    rows: List[List[LinkedText]] = []
    for row in grid.get("rowData", []):
        cells = [
            LinkedText(cell.get("formattedValue", ""), _cell_link(cell), "formulaValue" in cell.get("userEnteredValue", {}))
            for cell in row.get("values", [])
        ]
        while cells and cells[-1] == LinkedText():
            cells.pop()
        rows.append(cells)
    while rows and not rows[-1]:
        rows.pop()
    return rows


def _cell_link(cell: dict) -> str:
    """一格的連結：智慧型方塊指到的網址、整格的連結、文字上的連結，依序取第一個有的；都沒有時為空字串"""
    links = [run.get("chip", {}).get("richLinkProperties", {}).get("uri") for run in cell.get("chipRuns", [])]
    links.append(cell.get("hyperlink"))
    links += [run.get("format", {}).get("link", {}).get("uri") for run in cell.get("textFormatRuns", [])]
    return next((link for link in links if link), "")


def _drive_file(item: dict) -> DriveFile:
    """Drive 回應裡的一個檔案"""
    return DriveFile(
        id=item["id"], name=item.get("name", ""), mime_type=item.get("mimeType", ""),
        parents=tuple(item.get("parents", [])), md5=item.get("md5Checksum", ""),
        head_revision=item.get("headRevisionId", ""), trashed=bool(item.get("trashed", False)),
        modified=item.get("modifiedTime", ""),
    )


def _media(content: bytes):
    """要上傳的 PDF 內容；大於 _RESUMABLE_THRESHOLD 時用 resumable 上傳"""
    from googleapiclient.http import MediaIoBaseUpload
    return MediaIoBaseUpload(
        io.BytesIO(content), mimetype=DRIVE_PDF_MIME, chunksize=_RESUMABLE_CHUNK_SIZE,
        resumable=len(content) > _RESUMABLE_THRESHOLD,
    )


def catalog_error_from(error: BaseException) -> CatalogError:
    """把 Google 程式庫或傳輸層丟出的例外轉成譜庫錯誤

    401、續期被拒（invalid_grant）為要重新登入；403 為沒有權限，用量類的 403 與 429 為達到用量上限；
    404 為找不到；409 為已經存在（以預先要的 ID 建檔重送時）；連不上、逾時為斷網；其餘為其他。

    Args:
        error: 呼叫 Google 時丟出的例外

    Returns:
        帶類別與原始訊息的譜庫錯誤
    """
    if isinstance(error, CatalogError):
        return error
    return CatalogError(_kind_of(error), exception_message(error))


def _kind_of(error: BaseException) -> CatalogErrorKind:
    """例外的錯誤類別"""
    from google.auth import exceptions as auth_exceptions
    from googleapiclient.errors import HttpError
    import httplib2
    if isinstance(error, HttpError):
        status = error.resp.status
        reasons = _reasons(error.content) if status == 403 else set()
        if reasons & _USAGE_LIMIT_REASONS:
            return CatalogErrorKind.RATE_LIMITED
        if reasons & _NO_SPACE_REASONS:
            return CatalogErrorKind.NO_SPACE
        return _STATUS_KINDS.get(status, CatalogErrorKind.OTHER)
    if isinstance(error, auth_exceptions.RefreshError):
        # 可重試的續期失敗是權杖端點暫時出錯，不是權杖被拒
        return CatalogErrorKind.OTHER if error.retryable else CatalogErrorKind.SIGN_IN
    if isinstance(error, (auth_exceptions.TransportError, httplib2.ServerNotFoundError, OSError)):
        return CatalogErrorKind.OFFLINE
    return CatalogErrorKind.OTHER


def _reasons(content: bytes) -> set:
    """Google 錯誤回應裡所有的 reason（去掉底線、轉小寫）；不是 JSON 時為空集合"""
    try:
        error = json.loads(content.decode("utf-8"))["error"]
    except (ValueError, KeyError, TypeError, AttributeError):
        return set()
    entries = list(error.get("errors") or []) + list(error.get("details") or [])
    return {
        str(entry.get("reason", "")).replace("_", "").lower()
        for entry in entries if isinstance(entry, dict)
    }
