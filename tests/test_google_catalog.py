# -*- coding: utf-8 -*-
"""
譜庫通事的測試

Google 程式庫丟出的真的例外物件轉成六種錯誤類別；關口的呼叫轉成的 Google API 請求（以 googleapiclient 的
HttpMockSequence 代替網路）；拿不到憑證時依登入服務回報的原因分類。
"""
import json
import os
import shutil
import socket
import sys
import tempfile
import unittest
from dataclasses import replace
from urllib.parse import parse_qs, urlparse

import httplib2
from google.auth import exceptions as auth_exceptions
from googleapiclient.errors import HttpError
from googleapiclient.http import HttpMockSequence

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import DRIVE_FOLDER_MIME
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_layout import LayoutChange, SheetState
from core.catalog_pages import OVERVIEW, PARTS_PAGE, PERFORMANCES_PAGE, LinkedText, Page
from services.catalog_ports import ColumnMove, NewPage, NewSheet, PageMenus, SheetWrite
from services.catalog_service import CatalogService
from services.google_auth_service import GoogleAuthService
from services.google_catalog import (
    GoogleDrive, GoogleSheets, catalog_error_from, open_google_catalog, open_google_drive,
)
from services.secure_storage import SecureStorage
from services.sheet_requests import mark_requests, write_marks
from tests.fake_browser import CallbackBrowser
from tests.fake_google import FakeTokenEndpoint, write_client_secrets
from tests.memory_keyring import MemoryKeyring


def http_error(status: int, message: str = "error", reason: str = "", rpc_reason: str = "") -> HttpError:
    """建出 Google API 回應狀態碼為 status 的 HttpError

    Args:
        status: HTTP 狀態碼
        message: 錯誤訊息
        reason: Drive 舊式錯誤清單（errors）裡的 reason
        rpc_reason: Sheets 新式錯誤詳情（details）裡的 reason
    """
    response = httplib2.Response({"status": status})
    response.reason = "reason"
    error = {"code": status, "message": message}
    if reason:
        error["errors"] = [{"reason": reason, "domain": "usageLimits", "message": message}]
    if rpc_reason:
        error["details"] = [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": rpc_reason}]
    return HttpError(response, json.dumps({"error": error}).encode(), uri="https://www.googleapis.com/x")

# 有固定選項的一欄：演出頁還沒有拿掉狀態的樣子
WITH_STATUS = replace(PERFORMANCES_PAGE, columns=(
    *PERFORMANCES_PAGE.columns[:-1], *PERFORMANCES_PAGE.retired, PERFORMANCES_PAGE.columns[-1],
))


class TestErrorKinds(unittest.TestCase):
    """Google 的例外依 spec 的表轉成錯誤類別"""

    def test_google_exceptions_map_to_the_six_kinds(self):
        cases = [
            (http_error(401, "Request had invalid authentication credentials."), CatalogErrorKind.SIGN_IN),
            (auth_exceptions.RefreshError("invalid_grant: Token has been expired or revoked."),
             CatalogErrorKind.SIGN_IN),
            (http_error(403, "The caller does not have permission"), CatalogErrorKind.NO_PERMISSION),
            (http_error(403, "Insufficient permissions", reason="insufficientFilePermissions"),
             CatalogErrorKind.NO_PERMISSION),
            (http_error(404, "Requested entity was not found."), CatalogErrorKind.NOT_FOUND),
            (http_error(409, "A file already exists with the provided ID."), CatalogErrorKind.EXISTS),
            (http_error(429, "Quota exceeded for quota metric 'Write requests'", rpc_reason="RATE_LIMIT_EXCEEDED"),
             CatalogErrorKind.RATE_LIMITED),
            (http_error(403, "Rate Limit Exceeded", reason="rateLimitExceeded"), CatalogErrorKind.RATE_LIMITED),
            (http_error(403, "User Rate Limit Exceeded", reason="userRateLimitExceeded"),
             CatalogErrorKind.RATE_LIMITED),
            (http_error(403, "Quota exceeded", reason="quotaExceeded"), CatalogErrorKind.RATE_LIMITED),
            (http_error(403, "The user's Drive storage quota has been exceeded.", reason="storageQuotaExceeded"),
             CatalogErrorKind.NO_SPACE),
            (http_error(403, "Daily Limit Exceeded", reason="dailyLimitExceeded"), CatalogErrorKind.RATE_LIMITED),
            (http_error(500, "Internal error encountered."), CatalogErrorKind.OTHER),
            (http_error(400, "Unable to parse range: '社團設定'!A:B"), CatalogErrorKind.OTHER),
            (httplib2.error.ServerNotFoundError("Unable to find the server at www.googleapis.com"),
             CatalogErrorKind.OFFLINE),
            (TimeoutError("timed out"), CatalogErrorKind.OFFLINE),
            (socket.timeout("timed out"), CatalogErrorKind.OFFLINE),
            (ConnectionRefusedError(111, "Connection refused"), CatalogErrorKind.OFFLINE),
            (ConnectionResetError(104, "Connection reset by peer"), CatalogErrorKind.OFFLINE),
            (auth_exceptions.TransportError("Failed to establish a new connection"), CatalogErrorKind.OFFLINE),
            (ValueError("unexpected"), CatalogErrorKind.OTHER),
        ]
        for error, kind in cases:
            with self.subTest(error=repr(error)):
                self.assertEqual(catalog_error_from(error).kind, kind)

    def test_the_original_message_is_kept_for_the_details(self):
        error = catalog_error_from(http_error(404, "Requested entity was not found."))
        self.assertIn("Requested entity was not found.", error.message)
        self.assertIn("404", error.message)


# 列出工作表時要的欄位
SHEET_FIELDS = (
    "sheets(properties(sheetId,title,hidden,gridProperties(columnCount)),tables(tableId,name,range),"
    "protectedRanges(range,description)),namedRanges(namedRangeId,name)"
)


def ok(payload: dict) -> tuple:
    """HttpMockSequence 的一個 200 回應"""
    return {"status": "200"}, json.dumps(payload)


def sent_body(http: HttpMockSequence, index: int) -> dict:
    """第 index 個請求送出的 JSON 內容"""
    return json.loads(http.request_sequence[index][2])


def sent_query(http: HttpMockSequence, index: int) -> dict:
    """第 index 個請求網址的 query 參數"""
    return parse_qs(urlparse(http.request_sequence[index][0]).query)


class TestNewPageRequests(unittest.TestCase):
    """建立給人看的一頁：工作表、內容、格式、選單與表格在同一個請求裡（#175 定案的版面，方向 C）"""

    def requests(self, rows: list, page: Page = OVERVIEW) -> list:
        """在只有「作曲家」的試算表建立一頁（預設是曲目總覽），回傳送出的請求"""
        http = HttpMockSequence([ok({"sheets": [{"properties": {"sheetId": 0, "title": "作曲家"}}]}), ok({})])
        GoogleSheets("sheet-1", http=http).write_cells(SheetWrite(
            [], new_pages=[NewPage(page, 0, page.header("zh_TW"), rows)], new_sheets=[NewSheet("頁面紀錄", hidden=True)],
        ))
        self.assertEqual(len(http.request_sequence), 2)
        return sent_body(http, 1)["requests"]

    def of_kind(self, requests: list, kind: str) -> list:
        """這一種請求的內容"""
        return [request[kind] for request in requests if kind in request]

    def body(self, column: int, end: int = 0) -> dict:
        """從第二列起、不限到哪一列的一欄（或幾欄）"""
        return {"sheetId": 2, "startRowIndex": 1, "startColumnIndex": column, "endColumnIndex": end or column + 1}

    def setUp(self):
        self.link = LinkedText("開啟資料夾", "https://drive.google.com/drive/folders/f1")
        cells = {
            "title": "花好月圓", "id": "e1", "composer": "黃貽鈞", "level": "3", "duration": "4:30", "instrumentation": "曲笛",
            "missing": "缺 1：中阮", "folder": self.link,
        }
        self.keys = [column.key for column in OVERVIEW.columns]
        self.row = [cells.get(key, "") for key in self.keys]
        self.sent = self.requests([self.row])

    def test_the_sheet_comes_first_in_the_spreadsheet(self):
        titles = [added["properties"]["title"] for added in self.of_kind(self.sent, "addSheet")]
        self.assertEqual(titles, ["頁面紀錄", "曲目總覽"])
        page = self.of_kind(self.sent, "addSheet")[1]["properties"]
        self.assertEqual((page["sheetId"], page["index"]), (2, 0))

    def test_header_names_carry_their_notes_and_links_go_with_their_text(self):
        header, rows = self.of_kind(self.sent, "updateCells")
        self.assertEqual(header["rows"][0]["values"][:2], [
            {"userEnteredValue": {"stringValue": "曲名"}, "note": "必填"}, {"userEnteredValue": {"stringValue": "編號"}},
        ])
        self.assertEqual((rows["start"]["rowIndex"], rows["fields"]), (1, "userEnteredValue,textFormatRuns"))
        self.assertEqual(rows["rows"][0]["values"][self.keys.index("folder")], {
            "userEnteredValue": {"stringValue": "開啟資料夾"},
            "textFormatRuns": [{"format": {"link": {"uri": self.link.url}}}],
        })

    def test_every_cell_is_plain_text_that_wraps_including_rows_added_later(self):
        look = next(r for r in self.of_kind(self.sent, "repeatCell") if r["range"] == self.body(0, len(self.keys)))
        self.assertEqual(look["cell"]["userEnteredFormat"]["numberFormat"], {"type": "TEXT", "pattern": "@"})
        self.assertEqual(look["cell"]["userEnteredFormat"]["wrapStrategy"], "WRAP")

    def test_the_id_column_is_hidden_behind_the_title_and_both_are_frozen(self):
        columns = self.of_kind(self.sent, "updateDimensionProperties")
        self.assertEqual([c["range"]["startIndex"] for c in columns if c["properties"]["hiddenByUser"]], [1])
        frozen = self.of_kind(self.sent, "updateSheetProperties")[0]["properties"]["gridProperties"]
        self.assertEqual(frozen, {"frozenRowCount": 1, "frozenColumnCount": 2})

    def rules(self, key: str) -> list:
        """一欄的條件格式（公式，格式），先看的在前"""
        column = self.keys.index(key)
        return [
            (rule["rule"]["booleanRule"]["condition"]["values"][0]["userEnteredValue"], rule["rule"]["booleanRule"]["format"])
            for rule in reversed(self.of_kind(self.sent, "addConditionalFormatRule"))
            if rule["rule"]["ranges"] == [self.body(column)] and rule["index"] == 0
        ]

    def test_blank_cells_to_fill_are_yellow(self):
        self.assertEqual([key for key in self.keys if self.rules(key)], [
            "title", "composer", "genre", "level", "duration", "instrumentation", "missing", "last_performed",
        ])
        (formula, look), = self.rules("composer")
        self.assertEqual(formula, "=AND(LEN($A2)>0,LEN(TRIM(C2))=0)")
        self.assertIn("backgroundColor", look)
        # 曲名必填：填了別的而它空白時標出來
        (required, title), = self.rules("title")
        self.assertEqual((required, title), ("=AND(LEN(TRIM(A2))=0,COUNTA($A2:$S2)>0)", look))

    def test_computed_columns_are_grey_by_rule_and_missing_parts_stand_out(self):
        # 固定的底色在表格變長時會被 Google 重設，之後加的列就不灰了
        fixed = [r["range"] for r in self.of_kind(self.sent, "repeatCell")
                 if "backgroundColor" in r["fields"] and r["range"]["startRowIndex"] > 0]
        self.assertEqual(fixed, [])
        grey = self.rules("instrumentation")[0]
        self.assertEqual((grey, self.rules("last_performed")), (("=LEN($A2)>0", grey[1]), [grey]))
        alert, behind = self.rules("missing")
        self.assertEqual((alert[0], behind), ('=OR(LEFT($O2,1)="缺",LEFT($O2,7)="Missing")', grey))
        self.assertTrue(alert[1]["textFormat"]["bold"])
        # 先成立的那一條也帶著灰底，不靠兩條一起套用
        self.assertEqual(alert[1]["backgroundColor"], grey[1]["backgroundColor"])

    def test_only_the_header_warns(self):
        protected = [p["protectedRange"] for p in self.of_kind(self.sent, "addProtectedRange")
                     if p["protectedRange"]["range"]["sheetId"] == 2]
        self.assertEqual(
            [(p["range"]["startRowIndex"], p["range"]["endRowIndex"], p["warningOnly"]) for p in protected], [(0, 1, True)],
        )

    def test_the_menu_is_set_after_the_table_whose_columns_have_no_type(self):
        self.assertEqual([list(request)[0] for request in self.sent[-2:]], ["addTable", "setDataValidation"])
        table = self.sent[-2]["addTable"]["table"]
        self.assertEqual((table["name"], table["range"]["endRowIndex"]), ("曲目總覽", 2))
        self.assertEqual(table["columnProperties"][0], {"columnIndex": 0, "columnName": "曲名"})
        self.assertEqual([c["columnName"] for c in table["columnProperties"] if "columnType" in c], ["不可外借"])
        menu = self.sent[-1]["setDataValidation"]
        self.assertEqual(menu["range"], self.body(2))
        self.assertEqual(menu["rule"], {
            "condition": {"type": "ONE_OF_RANGE", "values": [{"userEnteredValue": "='作曲家'!$B$2:$B"}]},
            "strict": False, "showCustomUi": True,
        })

    def test_the_piece_menu_comes_from_the_hidden_sheet_and_the_status_is_a_fixed_drop_down(self):
        sent = self.requests([["2026-12-11", "s1", "花好月圓"]], WITH_STATUS)
        columns = self.of_kind(sent, "addTable")[0]["table"]["columnProperties"]
        self.assertEqual([column["columnName"] for column in columns if "columnType" in column], ["狀態"])
        self.assertEqual(columns[12], {
            "columnIndex": 12, "columnName": "狀態", "columnType": "DROPDOWN", "dataValidationRule": {"condition": {
                "type": "ONE_OF_LIST",
                "values": [{"userEnteredValue": status} for status in ("已規劃", "排練中", "已演出", "已取消")],
            }},
        })
        menus = [(menu["range"]["startColumnIndex"], menu["rule"]["condition"]["values"], menu["rule"]["strict"])
                 for menu in self.of_kind(sent, "setDataValidation")]
        self.assertEqual(menus, [(3, [{"userEnteredValue": "='選單'!$B$2:$B"}], False)])

    def test_part_links_are_written_with_their_text(self):
        link = LinkedText("開啟分譜", "https://drive.google.com/file/d/f1/view")
        sent = self.requests([["花好月圓", "t1", "", "", "二胡", "6-8", link, ""]], PARTS_PAGE)
        cells = self.of_kind(sent, "updateCells")[1]["rows"][0]["values"]
        self.assertEqual(cells[5:7], [{"userEnteredValue": {"stringValue": "6-8"}}, {
            "userEnteredValue": {"stringValue": "開啟分譜"}, "textFormatRuns": [{"format": {"link": {"uri": link.url}}}],
        }])

    def test_without_pieces_the_table_has_one_blank_row(self):
        sent = self.requests([])
        self.assertEqual(self.of_kind(sent, "addTable")[0]["table"]["range"]["endRowIndex"], 2)
        self.assertEqual(len(self.of_kind(sent, "updateCells")), 1)


class TestSheetsRequests(unittest.TestCase):
    """試算表關口一次呼叫一次請求，值以 RAW 寫入"""

    def test_reads_several_ranges_in_one_batch_get(self):
        http = HttpMockSequence([ok({"valueRanges": [{"values": [["id"], ["p1"]]}, {}]})])
        values = GoogleSheets("sheet-1", http=http).read_ranges(["'曲目'!A:ZZ", "'版本'!A:ZZ"])
        self.assertEqual(values, [[["id"], ["p1"]], []])
        self.assertEqual(len(http.request_sequence), 1)
        self.assertIn("values:batchGet", http.request_sequence[0][0])
        self.assertEqual(sent_query(http, 0)["ranges"], ["'曲目'!A:ZZ", "'版本'!A:ZZ"])

    def test_writes_cells_as_raw_text(self):
        http = HttpMockSequence([ok({})])
        GoogleSheets("sheet-1", http=http).write_cells(SheetWrite([("'曲目'!C2", [["=1+1"]])]))
        self.assertIn("values:batchUpdate", http.request_sequence[0][0])
        self.assertEqual(sent_body(http, 0)["valueInputOption"], "RAW")
        self.assertEqual(sent_body(http, 0)["data"], [{"range": "'曲目'!C2", "values": [["=1+1"]]}])

    def test_cells_deleted_rows_and_new_rows_go_in_one_batch_update(self):
        http = HttpMockSequence([
            ok({"sheets": [
                {"properties": {"sheetId": 3, "title": "曲目"}}, {"properties": {"sheetId": 7, "title": "版本"}},
            ]}),
            ok({}),
        ])
        sheets = GoogleSheets("sheet-1", http=http)
        sheets.sheet_titles()
        sheets.write_cells(SheetWrite([("'曲目'!C9", [["新曲名"]])], [("版本", [["e1", "=SUM(A1)"]])], [("曲目", 3), ("版本", 2), ("曲目", 6)]))
        self.assertEqual(len(http.request_sequence), 2)
        requests = sent_body(http, 1)["requests"]
        # 列號都以送出前的為準：先改格子，再由下往上刪列，最後才接新列
        self.assertEqual([list(request)[0] for request in requests],
                         ["updateCells", "deleteDimension", "deleteDimension", "deleteDimension", "appendCells"])
        self.assertEqual(requests[0]["updateCells"]["start"], {"sheetId": 3, "rowIndex": 8, "columnIndex": 2})
        self.assertEqual([request["deleteDimension"]["range"] for request in requests[1:4]], [
            {"sheetId": 3, "dimension": "ROWS", "startIndex": 5, "endIndex": 6},
            {"sheetId": 3, "dimension": "ROWS", "startIndex": 2, "endIndex": 3},
            {"sheetId": 7, "dimension": "ROWS", "startIndex": 1, "endIndex": 2},
        ])
        self.assertEqual(requests[4]["appendCells"], {
            "sheetId": 7, "fields": "userEnteredValue",
            "rows": [{"values": [
                {"userEnteredValue": {"stringValue": "e1"}}, {"userEnteredValue": {"stringValue": "=SUM(A1)"}},
            ]}],
        })

    def test_cells_and_rows_appended_after_the_last_row_go_in_one_batch_update(self):
        http = HttpMockSequence([
            ok({"sheets": [
                {"properties": {"sheetId": 3, "title": "分譜"}}, {"properties": {"sheetId": 9, "title": "發譜紀錄"}},
            ]}),
            ok({}),
        ])
        sheets = GoogleSheets("sheet-1", http=http)
        sheets.sheet_titles()
        sheets.write_cells(SheetWrite(
            [("'分譜'!B5", [["=1+1", ""]]), ("'發譜紀錄'!A1", [["id", "publish_id"]])],
            [("發譜紀錄", [["r1", "p1"]])],
        ))
        self.assertEqual(len(http.request_sequence), 2)
        self.assertIn(":batchUpdate", http.request_sequence[1][0])
        self.assertEqual(sent_body(http, 1)["requests"], [
            {"updateCells": {
                "start": {"sheetId": 3, "rowIndex": 4, "columnIndex": 1},
                "rows": [{"values": [{"userEnteredValue": {"stringValue": "=1+1"}}, {}]}],
                "fields": "userEnteredValue",
            }},
            {"updateCells": {
                "start": {"sheetId": 9, "rowIndex": 0, "columnIndex": 0},
                "rows": [{"values": [
                    {"userEnteredValue": {"stringValue": "id"}}, {"userEnteredValue": {"stringValue": "publish_id"}},
                ]}],
                "fields": "userEnteredValue",
            }},
            {"appendCells": {
                "sheetId": 9,
                "rows": [{"values": [
                    {"userEnteredValue": {"stringValue": "r1"}}, {"userEnteredValue": {"stringValue": "p1"}},
                ]}],
                "fields": "userEnteredValue",
            }},
        ])

    def test_appending_to_a_sheet_whose_id_is_not_known_asks_for_the_ids_first(self):
        http = HttpMockSequence([ok({"sheets": [{"properties": {"sheetId": 4, "title": "存入紀錄"}}]}), ok({})])
        GoogleSheets("sheet-1", http=http).write_cells(SheetWrite([], [("存入紀錄", [["r1"]])]))
        self.assertEqual(sent_query(http, 0)["fields"], [SHEET_FIELDS])
        self.assertEqual(sent_body(http, 1)["requests"][0]["appendCells"]["sheetId"], 4)

    def test_writing_to_a_sheet_that_does_not_exist_is_a_catalog_error_and_writes_nothing(self):
        http = HttpMockSequence([ok({"sheets": [{"properties": {"sheetId": 4, "title": "曲目"}}]})])
        with self.assertRaises(CatalogError) as raised:
            GoogleSheets("sheet-1", http=http).write_cells(SheetWrite([], [("存入紀錄", [["r1"]])]))
        self.assertEqual(raised.exception.kind, CatalogErrorKind.OTHER)
        self.assertEqual(len(http.request_sequence), 1)

    def test_a_failed_write_asks_for_the_sheet_ids_again(self):
        # 有人在網頁上刪掉工作表再重建：sheetId 變了，重送時要用新的
        http = HttpMockSequence([
            ok({"sheets": [{"properties": {"sheetId": 4, "title": "曲目"}}]}),
            ({"status": "400"}, json.dumps({"error": {"code": 400, "message": "No grid with id: 4"}})),
            ok({"sheets": [{"properties": {"sheetId": 5, "title": "曲目"}}]}),
            ok({}),
        ])
        sheets = GoogleSheets("sheet-1", http=http)
        with self.assertRaises(CatalogError):
            sheets.write_cells(SheetWrite([], deletes=[("曲目", 2)]))
        sheets.write_cells(SheetWrite([], deletes=[("曲目", 2)]))
        self.assertEqual(sent_body(http, 3)["requests"][0]["deleteDimension"]["range"]["sheetId"], 5)

    def test_a_new_sheet_and_its_first_rows_go_in_one_batch_update(self):
        # sheetId 自己挑一個還沒用過的，同一個請求裡才指得到剛建的工作表
        http = HttpMockSequence([
            ok({"sheets": [
                {"properties": {"sheetId": 0, "title": "曲目"}}, {"properties": {"sheetId": 1, "title": "版本"}},
            ]}),
            ok({}), ok({}),
        ])
        sheets = GoogleSheets("sheet-1", http=http)
        sheets.write_cells(SheetWrite(
            [("'社團設定'!A1", [["鍵", "值"]])], [("社團設定", [["發譜平台", "華夏國樂社"]])],
            new_sheets=[NewSheet("社團設定"), NewSheet("頁面紀錄", hidden=True)],
        ))
        requests = sent_body(http, 1)["requests"]
        self.assertEqual(requests[:3], [
            {"addSheet": {"properties": {"sheetId": 2, "title": "社團設定"}}},
            {"addSheet": {"properties": {"sheetId": 3, "title": "頁面紀錄", "hidden": True}}},
            # 隱藏的整張設編輯警告：沒有列與欄的界線，不擋死
            {"addProtectedRange": {"protectedRange": {
                "range": {"sheetId": 3}, "description": "程式用的工作表，請改最前面給人看的幾頁", "warningOnly": True,
            }}},
        ])
        self.assertEqual([list(request)[0] for request in requests[3:]], ["updateCells", "appendCells"])
        self.assertEqual(requests[3]["updateCells"]["start"]["sheetId"], 2)
        self.assertEqual(requests[4]["appendCells"]["sheetId"], 2)
        # 建好之後記得它們的 sheetId，不必再問
        sheets.write_cells(SheetWrite([], [("頁面紀錄", [["r1"]])]))
        self.assertEqual(sent_body(http, 2)["requests"][0]["appendCells"]["sheetId"], 3)

    def test_sheets_are_hidden_warned_about_and_put_in_order_in_one_batch_update(self):
        titles = ["曲目", "聲部組對照", "社團設定", "時長"]
        http = HttpMockSequence([
            ok({"sheets": [{"properties": {"sheetId": number, "title": title}} for number, title in enumerate(titles)]}), ok({}),
        ])
        GoogleSheets("sheet-1", http=http).write_cells(SheetWrite(
            [], layout=LayoutChange(hide=("曲目", "時長"), warn=("曲目",), order=("社團設定", "聲部組對照")),
        ))
        self.assertEqual(len(http.request_sequence), 2)
        self.assertEqual(sent_body(http, 1)["requests"], [
            {"updateSheetProperties": {"properties": {"sheetId": 0, "hidden": True}, "fields": "hidden"}},
            {"updateSheetProperties": {"properties": {"sheetId": 3, "hidden": True}, "fields": "hidden"}},
            {"addProtectedRange": {"protectedRange": {
                "range": {"sheetId": 0}, "description": "程式用的工作表，請改最前面給人看的幾頁", "warningOnly": True,
            }}},
            # 一張一張往前移，index 就是最後的位置
            {"updateSheetProperties": {"properties": {"sheetId": 2, "index": 0}, "fields": "index"}},
            {"updateSheetProperties": {"properties": {"sheetId": 1, "index": 1}, "fields": "index"}},
        ])

    def test_reads_which_sheets_are_hidden_and_warned_about(self):
        whole, header = {"sheetId": 1}, {"sheetId": 2, "startRowIndex": 0, "endRowIndex": 1}
        http = HttpMockSequence([ok({"sheets": [
            {"properties": {"sheetId": 1, "title": "曲目", "hidden": True}, "protectedRanges": [{"range": whole}]},
            {"properties": {"sheetId": 2, "title": "演出"}, "protectedRanges": [{"range": header, "description": "欄名"}]},
            {"properties": {"sheetId": 3, "title": "時長"}},
        ]})])
        self.assertEqual(GoogleSheets("sheet-1", http=http).sheet_states(), [
            SheetState("曲目", hidden=True, warned=True, sheet_id="1"), SheetState("演出", sheet_id="2"), SheetState("時長", sheet_id="3"),
        ])
        self.assertEqual(len(http.request_sequence), 1)

    def test_a_renamed_page_is_known_by_its_table_and_renamed_before_it_is_written_to(self):
        table = {"tableId": "t-5", "name": "演出", "range": {"endRowIndex": 9}}
        http = HttpMockSequence([
            ok({"sheets": [{"properties": {"sheetId": 5, "title": "演出紀錄（115）"}, "tables": [table]}]}), ok({}), ok({}),
        ])
        sheets = GoogleSheets("sheet-1", http=http)
        self.assertEqual(sheets.sheet_states(), [SheetState("演出紀錄（115）", table="演出", sheet_id="5")])
        sheets.write_cells(SheetWrite([], [("演出", [["2026-12-11"]])], renames={"演出紀錄（115）": "演出"}))
        rename, append = sent_body(http, 1)["requests"]
        self.assertEqual(rename, {"updateSheetProperties": {"properties": {"sheetId": 5, "title": "演出"}, "fields": "title"}})
        self.assertEqual((append["appendCells"]["sheetId"], append["appendCells"]["tableId"]), (5, "t-5"))
        # 之後以新的名稱找得到，不必再問
        sheets.write_cells(SheetWrite([], [("演出", [["2026-12-12"]])]))
        self.assertEqual(sent_body(http, 2)["requests"][0]["appendCells"]["tableId"], "t-5")

    def test_the_menus_of_a_page_are_set_again(self):
        http = HttpMockSequence([
            ok({"sheets": [{"properties": {"sheetId": 5, "title": "演出"}, "tables": [{"tableId": "t-5", "range": {}}]}]}), ok({}),
        ])
        GoogleSheets("sheet-1", http=http).write_cells(SheetWrite([], menus=[PageMenus(WITH_STATUS, WITH_STATUS.header("en"))]))
        table, menu = sent_body(http, 1)["requests"]
        self.assertEqual((table["updateTable"]["table"]["tableId"], table["updateTable"]["fields"]), ("t-5", "columnProperties"))
        columns = table["updateTable"]["table"]["columnProperties"]
        self.assertEqual((len(columns), columns[0]), (14, {"columnIndex": 0, "columnName": "Date"}))
        self.assertEqual(columns[12]["dataValidationRule"]["condition"]["values"][0], {"userEnteredValue": "Planned"})
        self.assertEqual(menu["setDataValidation"]["range"]["startColumnIndex"], 3)

    def test_reads_links_with_the_text_in_one_spreadsheets_get(self):
        # 智慧型方塊、整格的連結、文字上的連結都讀得出網址；結尾的空格與空列去掉，跟 values.batchGet 一樣
        chip = {"formattedValue": "花好月圓", "chipRuns": [{"chip": {"richLinkProperties": {"uri": "https://chip"}}}]}
        run = {"formattedValue": "開啟資料夾", "textFormatRuns": [{"format": {"link": {"uri": "https://run"}}}]}
        http = HttpMockSequence([ok({"sheets": [
            {"properties": {"title": "曲目總覽"}, "data": [{"rowData": [
                {"values": [{"formattedValue": "曲名"}, {"formattedValue": "樂譜"}, {}]},
                {"values": [chip, {"formattedValue": "x", "hyperlink": "https://cell"}]}, {"values": [{}, run]},
                {}, {"values": [{}]},
            ]}]},
            {"properties": {"title": "時長"}, "data": [{"rowData": [{"values": [{"formattedValue": "id"}]}]}, {}]},
        ]})])
        time_header, time_ids, page = GoogleSheets("sheet-1", http=http).read_linked(["'時長'!1:1", "'時長'!A:A", "'曲目總覽'"])
        self.assertEqual((time_header, time_ids), ([[LinkedText("id")]], []))
        self.assertEqual(page, [
            [LinkedText("曲名"), LinkedText("樂譜")],
            [LinkedText("花好月圓", "https://chip"), LinkedText("x", "https://cell")],
            [LinkedText(), LinkedText("開啟資料夾", "https://run")],
        ])
        self.assertEqual(len(http.request_sequence), 1)
        self.assertEqual(sent_query(http, 0)["ranges"], ["'時長'!1:1", "'時長'!A:A", "'曲目總覽'"])
        self.assertEqual(sent_query(http, 0)["includeGridData"], ["true"])

    def test_reads_whether_a_cell_is_a_formula(self):
        http = HttpMockSequence([ok({"sheets": [{"properties": {"title": "曲目總覽"}, "data": [{"rowData": [{"values": [
            {"formattedValue": "4", "userEnteredValue": {"formulaValue": "=2+2"}}, {"formattedValue": "4"},
        ]}]}]}]})])
        self.assertEqual(GoogleSheets("sheet-1", http=http).read_linked(["'曲目總覽'"]),
                         [[[LinkedText("4", formula=True), LinkedText("4")]]])
        self.assertIn("userEnteredValue.formulaValue", sent_query(http, 0)["fields"][0])

    def test_a_page_gets_its_new_columns_before_anything_else_is_written_to_it(self):
        http = HttpMockSequence([
            ok({"sheets": [{"properties": {"sheetId": 5, "title": "曲目總覽"}, "tables": [{"tableId": "t-5", "range": {}}]}]}), ok({}),
        ])
        GoogleSheets("sheet-1", http=http).write_cells(SheetWrite(
            [("'曲目總覽'!H2", [["人民音樂"]])], columns=[ColumnMove(OVERVIEW, removed=(3, 9), added=(5, 7))],
            menus=[PageMenus(OVERVIEW, OVERVIEW.header("zh_TW"))],
        ))
        sent = sent_body(http, 1)["requests"]
        # 由右往左刪、由左往右插，插進來的才在要的位置
        moves = [
            (kind, request[kind]["range"]["dimension"], request[kind]["range"]["startIndex"])
            for request in sent for kind in ("deleteDimension", "insertDimension") if kind in request
        ]
        self.assertEqual(moves, [
            ("deleteDimension", "COLUMNS", 9), ("deleteDimension", "COLUMNS", 3), ("insertDimension", "COLUMNS", 5),
            ("insertDimension", "COLUMNS", 7),
        ])
        # 新的欄是純文字、有寬度，之後才寫內容，最後表格認得每一欄的名稱
        text = [r["repeatCell"]["range"] for r in sent if "numberFormat" in str(r.get("repeatCell", {}).get("fields"))]
        self.assertEqual([(r["startColumnIndex"], r["startRowIndex"]) for r in text], [(5, 1), (7, 1)])
        widths = [r["updateDimensionProperties"]["properties"]["pixelSize"] for r in sent if "updateDimensionProperties" in r]
        self.assertEqual(widths, [80, 110])
        kinds = [next(iter(request)) for request in sent]
        self.assertLess(max(i for i, kind in enumerate(kinds) if kind == "insertDimension"), kinds.index("updateCells"))
        table = sent[kinds.index("updateTable")]["updateTable"]
        self.assertEqual((table["table"]["tableId"], table["fields"]), ("t-5", "columnProperties"))
        self.assertEqual([c["columnName"] for c in table["table"]["columnProperties"]][5:9], ["體裁", "版本", "出版社", "年份"])

    def test_the_table_is_written_as_wide_as_its_columns_now_are(self):
        table = {"tableId": "t-5", "name": "曲目總覽", "range": {"endRowIndex": 6, "endColumnIndex": 16}}  # 0 不會回傳
        http = HttpMockSequence([ok({"sheets": [{"properties": {"sheetId": 5, "title": "曲目總覽"}, "tables": [table]}]}), ok({})])
        sheets = GoogleSheets("sheet-1", http=http)
        sheets.sheet_states()
        sheets.write_cells(SheetWrite(columns=[ColumnMove(OVERVIEW, removed=(3,), added=(5, 7, 8))]))
        sent = [request["updateTable"] for request in sent_body(http, 1)["requests"] if "updateTable" in request]
        self.assertEqual(sent, [{"fields": "range", "table": {
            "tableId": "t-5", "range": {"sheetId": 5, "endRowIndex": 6, "endColumnIndex": 18},
        }}])

    def test_moving_columns_marks_the_spreadsheet_so_that_the_same_move_cannot_be_made_twice(self):
        state = {"sheets": [{"properties": {"sheetId": 7, "title": "曲目"}}], "namedRanges": [
            {"namedRangeId": "linglinglayout2"}, {"namedRangeId": "linglinglayout1"}, {"namedRangeId": "someone-else"},
        ]}
        http = HttpMockSequence([ok(state), ok({}), ok({})])
        sheets = GoogleSheets("sheet-1", http=http)
        sheets.sheet_states()
        sheets.write_cells(SheetWrite(rooms=[("曲目", 14, 3)]))
        mark, room = sent_body(http, 1)["requests"]
        self.assertEqual(mark, {"addNamedRange": {"namedRange": {
            "namedRangeId": "linglinglayout3", "name": "lingling_layout_3",
            "range": {"sheetId": 7, "startRowIndex": 0, "endRowIndex": 1, "startColumnIndex": 0, "endColumnIndex": 1},
        }}})
        self.assertEqual(room["insertDimension"]["range"], {"sheetId": 7, "dimension": "COLUMNS", "startIndex": 14, "endIndex": 17})
        sheets.write_cells(SheetWrite([("'曲目'!A2", [["b1"]])], wider=[("曲目", 2)]))
        self.assertEqual([next(iter(request)) for request in sent_body(http, 2)["requests"]], ["appendDimension", "updateCells"])

    def test_a_copied_spreadsheet_goes_on_from_the_names_it_kept(self):
        """複製出來的試算表，具名範圍換了編號、名稱還在；名稱也不能重複"""
        state = {"sheets": [{"properties": {"sheetId": 7, "title": "曲目"}}], "namedRanges": [
            {"namedRangeId": "x1y2", "name": "lingling_layout_4"}, {"namedRangeId": "z3", "name": "lingling_layout_old"},
        ]}
        http = HttpMockSequence([ok(state), ok({})])
        sheets = GoogleSheets("sheet-1", http=http)
        sheets.sheet_states()
        sheets.write_cells(SheetWrite(rooms=[("曲目", 14, 3)]))
        mark = sent_body(http, 1)["requests"][0]["addNamedRange"]["namedRange"]
        self.assertEqual((mark["namedRangeId"], mark["name"]), ("linglinglayout5", "lingling_layout_5"))

    def test_asking_for_unknown_sheets_does_not_forget_what_was_read_before(self):
        """寫入前才又列一次工作表的，要寫的仍是照先前讀到的算的：之間有人換過版面就不能成"""
        def state(marks: int, *titles: str) -> dict:
            """換過幾次版面、有哪幾張工作表"""
            return {
                "sheets": [{"properties": {"sheetId": number, "title": title}} for number, title in enumerate(titles, 1)],
                "namedRanges": [{"namedRangeId": f"linglinglayout{number}"} for number in range(1, marks + 1)],
            }
        http = HttpMockSequence([ok(state(0, "曲目")), ok(state(1, "曲目", "版本")), ok({})])
        sheets = GoogleSheets("sheet-1", http=http)
        sheets.sheet_states()
        sheets.write_cells(SheetWrite(rooms=[("版本", 9, 2)]))
        self.assertEqual(sent_body(http, 2)["requests"][0]["addNamedRange"]["namedRange"]["namedRangeId"], "linglinglayout1")

    def guarded(self, *replies: tuple, named: tuple = ()) -> tuple:
        """讀到這幾個具名範圍之後，帶著寫入記號改一格

        Returns:
            假的網路，與丟出的錯誤；寫成了時為 None
        """
        state = {"sheets": [{"properties": {"sheetId": 7, "title": "曲目"}}, {"properties": {"sheetId": 3, "title": "版本"}}]}
        http = HttpMockSequence([ok({**state, "namedRanges": list(named)}), *replies])
        sheets = GoogleSheets("sheet-1", http=http)
        sheets.sheet_states()
        try:
            sheets.write_cells(SheetWrite([("'曲目'!A2", [["b1"]])], guarded=True))
        except CatalogError as error:
            return http, error
        return http, None

    def test_a_guarded_write_adds_the_next_mark_in_the_same_request(self):
        """別台寫過時，下一個 ID 已經有了：整個請求不生效"""
        named = (
            {"namedRangeId": "linglingwrite0", "name": "lingling_write_0"}, {"namedRangeId": "linglinglayout2"},
            {"namedRangeId": "linglingwrite7", "name": "lingling_write_7_0a1b2c3d"}, {"namedRangeId": "x", "name": "某人的"},
        )
        http, error = self.guarded(ok({}), named=named)
        self.assertIsNone(error)
        mark, cell = sent_body(http, 1)["requests"]
        added = mark["addNamedRange"]["namedRange"]
        self.assertEqual((added["namedRangeId"], added["range"]["sheetId"]), ("linglingwrite8", 3))
        self.assertRegex(added["name"], r"^lingling_write_8_[0-9a-f]{8}$")
        self.assertIn("updateCells", cell)

    def test_the_first_guarded_write_leaves_a_mark_that_stays(self):
        """第一次沒有可以刪的：兩台都當成第一次時，第 0 個只加得進去一次"""
        http, _error = self.guarded(ok({}))
        ids = [each["addNamedRange"]["namedRange"]["namedRangeId"] for each in sent_body(http, 1)["requests"][:2]]
        self.assertEqual(ids, ["linglingwrite0", "linglingwrite1"])

    def test_only_the_last_ten_marks_and_the_first_one_stay(self):
        """複製出來的試算表 ID 會變，照名稱認、照它現在的 ID 刪"""
        named = [{"namedRangeId": f"id{number}", "name": f"lingling_write_{number}_0a1b2c3d"} for number in range(3, 13)]
        http, _error = self.guarded(ok({}), named=({"namedRangeId": "a1", "name": "lingling_write_0"}, *named))
        gone, mark, _cell = sent_body(http, 1)["requests"]
        self.assertEqual((gone["deleteNamedRange"]["namedRangeId"], mark["addNamedRange"]["namedRange"]["namedRangeId"]), ("id3", "linglingwrite13"))

    def test_writes_in_between_are_seen_without_relying_on_what_a_missing_range_does(self):
        """文件只寫 ID 重複是錯誤，沒寫刪掉不存在的會怎樣：不管算不算錯誤，別台寫過一次到九次都擋得住，人刪過記號也是"""
        def send(ranges: dict, requests: list) -> bool:
            """照 requests 改，刪不存在的不算錯誤；ID 重複時整個不生效，回傳有沒有成"""
            now = dict(ranges)
            for request in requests:
                if "deleteNamedRange" in request:
                    now.pop(request["deleteNamedRange"]["namedRangeId"], None)
                elif request["addNamedRange"]["namedRange"]["namedRangeId"] in now:
                    return False
                else:
                    added = request["addNamedRange"]["namedRange"]
                    now[added["namedRangeId"]] = added
            ranges.clear()
            ranges.update(now)
            return True
        for before in (0, 1, 2, 30):
            for others in range(1, 10):
                for lost in (False, True):
                    with self.subTest(before=before, others=others, lost=lost):
                        ranges = {}
                        for _ in range(before):
                            self.assertTrue(send(ranges, mark_requests(write_marks(ranges.values()), "aa", 1)))
                        if lost and before:
                            ranges.popitem()  # 人刪掉最後那個記號
                        seen = write_marks(ranges.values())
                        for _ in range(others):
                            self.assertTrue(send(ranges, mark_requests(write_marks(ranges.values()), "bb", 1)))
                        self.assertFalse(send(ranges, mark_requests(seen, "cc", 1)))
                        self.assertLessEqual(len(ranges), 11)

    def test_a_refused_guarded_write_looks_at_the_marks_to_say_why(self):
        """不從錯誤訊息猜：記號變了才是別台先寫了；沒有變的是 Google 不收，要看得出來，不能當成重讀就好"""
        refused = {"status": "400"}, json.dumps({"error": {"code": 400, "message": "Invalid requests[0]: no"}})
        seen = {"namedRangeId": "linglingwrite7", "name": "lingling_write_7_0a1b2c3d"}
        others = {"namedRangeId": "linglingwrite8", "name": "lingling_write_8_99999999"}
        for name, now, kind in (("別台先寫了", others, CatalogErrorKind.OUTRUN), ("Google 不收", seen, CatalogErrorKind.OTHER)):
            with self.subTest(name):
                http, error = self.guarded(refused, ok({"namedRanges": [now]}), named=(seen,))
                self.assertEqual((error.kind, len(http.request_sequence)), (kind, 3))
                self.assertIn("Invalid requests[0]", str(error))

    def test_a_cell_is_marked_red_or_put_back_before_rows_move(self):
        http = HttpMockSequence([ok({"sheets": [{"properties": {"sheetId": 5, "title": "曲目總覽"}}]}), ok({})])
        GoogleSheets("sheet-1", http=http).write_cells(SheetWrite(
            [], deletes=[("曲目總覽", 2)], marks=[("曲目總覽", 3, 8, True), ("曲目總覽", 4, 7, False)],
        ))
        red, plain, moved = sent_body(http, 1)["requests"]
        cell = lambda row, column: {
            "sheetId": 5, "startRowIndex": row, "endRowIndex": row + 1, "startColumnIndex": column, "endColumnIndex": column + 1,
        }
        self.assertEqual((red["repeatCell"]["range"], plain["repeatCell"]["range"]), (cell(2, 8), cell(3, 7)))
        self.assertGreater(red["repeatCell"]["cell"]["userEnteredFormat"]["backgroundColor"]["red"], 0.9)
        # 沒有值的格式欄位是清掉，隔行換色與淡黃底又看得到
        self.assertEqual(plain["repeatCell"]["cell"], {"userEnteredFormat": {}})
        self.assertEqual([request["repeatCell"]["fields"] for request in (red, plain)], ["userEnteredFormat.backgroundColor"] * 2)
        self.assertIn("deleteDimension", moved)

    def test_inserted_rows_do_not_take_over_a_red_background(self):
        http = HttpMockSequence([ok({"sheets": [{"properties": {"sheetId": 5, "title": "曲目總覽"}}]}), ok({})])
        GoogleSheets("sheet-1", http=http).write_cells(SheetWrite([], inserts=[("曲目總覽", 3, [["甲"], ["乙"]])]))
        insert, *resets, _ = sent_body(http, 1)["requests"]
        self.assertIn("insertDimension", insert)
        ranges = [reset["repeatCell"]["range"] for reset in resets]
        self.assertEqual({(r["startRowIndex"], r["endRowIndex"]) for r in ranges}, {(3, 5)})
        self.assertEqual([(r["startColumnIndex"], r["endColumnIndex"]) for r in ranges], [(0, len(OVERVIEW.columns))])
        self.assertTrue(all(reset["repeatCell"]["cell"] == {"userEnteredFormat": {}} for reset in resets))

    def test_rows_added_to_a_page_do_not_take_over_a_red_background_either(self):
        http = HttpMockSequence([
            ok({"sheets": [
                {"properties": {"sheetId": 5, "title": "演出"}, "tables": [{"tableId": "t-5", "range": {"endRowIndex": 3}}]},
                {"properties": {"sheetId": 6, "title": "演出紀錄"}},
            ]}), ok({}),
        ])
        GoogleSheets("sheet-1", http=http).write_cells(SheetWrite([], [("演出", [["2026-12-11"]]), ("演出紀錄", [["s1"]])]))
        page, internal = [request["appendCells"] for request in sent_body(http, 1)["requests"]]
        # 表格往下長時 Google 把上一列的底色一起帶下來；fields 有底色而格子沒寫就是清掉，整列每一欄都要
        self.assertEqual(page["fields"], "userEnteredValue,userEnteredFormat.backgroundColor")
        self.assertEqual(page["rows"], [{"values": [{"userEnteredValue": {"stringValue": "2026-12-11"}}, *[{}] * 11]}])
        self.assertEqual((internal["fields"], len(internal["rows"][0]["values"])), ("userEnteredValue", 1))

    def test_page_rows_are_inserted_deleted_and_added_to_the_table_with_their_links(self):
        http = HttpMockSequence([
            ok({"sheets": [{
                "properties": {"sheetId": 5, "title": "曲目總覽"},
                "tables": [{"tableId": "other", "range": {"startRowIndex": 30}}, {"tableId": "t-5", "range": {"endRowIndex": 9}}],
            }]}),
            ok({}),
        ])
        link = LinkedText("開啟資料夾", "https://drive.google.com/drive/folders/f1")
        GoogleSheets("sheet-1", http=http).write_cells(SheetWrite(
            [("'曲目總覽'!L3", [[link]]), ("'曲目總覽'!L4", [[LinkedText()]]), ("'曲目總覽'!A5", [["=1+1"]])],
            [("曲目總覽", [["新的", link]])], [("曲目總覽", 7), ("曲目總覽", 4)],
            inserts=[("曲目總覽", 1, [["最上面"]]), ("曲目總覽", 6, [["甲", link], ["乙", LinkedText()]])],
        ))
        linked = {"userEnteredValue": {"stringValue": "開啟資料夾"},
                  "textFormatRuns": [{"format": {"link": {"uri": "https://drive.google.com/drive/folders/f1"}}}]}
        both = "userEnteredValue,textFormatRuns"
        rows = lambda start, end: {"sheetId": 5, "dimension": "ROWS", "startIndex": start, "endIndex": end}
        put = lambda row, column, cells, fields: {"updateCells": {
            "start": {"sheetId": 5, "rowIndex": row, "columnIndex": column}, "rows": [{"values": c} for c in cells], "fields": fields,
        }}
        text = lambda value: {"userEnteredValue": {"stringValue": value}}
        # 插入的列另外恢復底色，見 test_inserted_rows_do_not_take_over_a_red_background…
        requests = [request for request in sent_body(http, 1)["requests"] if "repeatCell" not in request]
        self.assertEqual(requests, [
            put(2, 11, [[linked]], both), put(3, 11, [[{}]], both), put(4, 0, [[text("=1+1")]], "userEnteredValue"),
            # 由下往上，列號才都以送出前的為準；先插入再刪，下面的列都刪掉時插進去的才還在表格裡
            {"insertDimension": {"range": rows(6, 8), "inheritFromBefore": True}},
            put(6, 0, [[text("甲"), linked], [text("乙"), {}]], both),
            {"insertDimension": {"range": rows(1, 2), "inheritFromBefore": False}},
            put(1, 0, [[text("最上面")]], "userEnteredValue"),
            {"deleteDimension": {"range": rows(9, 10)}},  # 原本的第 7 列，上面多了三列
            {"deleteDimension": {"range": rows(4, 5)}},
            {"appendCells": {"sheetId": 5, "tableId": "t-5", "rows": [{"values": [text("新的"), linked, *[{}] * 17]}],
                             "fields": both + ",userEnteredFormat.backgroundColor"}},
        ])

    def test_another_spreadsheet_with_the_same_login(self):
        http = HttpMockSequence([ok({"sheets": [{"properties": {"sheetId": 1, "title": "曲目"}}]})])
        self.assertEqual(GoogleSheets("", http=http).opened("new-1").sheet_titles(), ["曲目"])
        self.assertIn("/spreadsheets/new-1?", http.request_sequence[0][0])

    def test_lists_sheet_titles_with_one_spreadsheets_get(self):
        http = HttpMockSequence([ok({"sheets": [{"properties": {"title": "曲目"}}, {"properties": {"title": "社團設定"}}]})])
        titles = GoogleSheets("sheet-1", http=http).sheet_titles()
        self.assertEqual(titles, ["曲目", "社團設定"])
        self.assertEqual(len(http.request_sequence), 1)
        self.assertIn("/spreadsheets/sheet-1?", http.request_sequence[0][0])
        self.assertEqual(sent_query(http, 0)["fields"], [SHEET_FIELDS])

    def test_creates_a_spreadsheet_with_its_first_rows_and_header_rows_frozen_in_one_request(self):
        http = HttpMockSequence([ok({"spreadsheetId": "new-1"})])
        new_id = GoogleSheets("", http=http).create_spreadsheet(
            "譜庫目錄", {"曲目": [["id", "title"]], "社團設定": [["鍵", "值"], ["樂譜資料夾", "f1"]]},
        )
        self.assertEqual(new_id, "new-1")
        self.assertEqual(len(http.request_sequence), 1)
        body = sent_body(http, 0)
        self.assertEqual(body["properties"]["title"], "譜庫目錄")
        sheets = [
            (s["properties"]["title"], s["properties"]["gridProperties"]["frozenRowCount"],
             [[v["userEnteredValue"]["stringValue"] for v in row["values"]] for row in s["data"][0]["rowData"]])
            for s in body["sheets"]
        ]
        self.assertEqual(sheets, [
            ("曲目", 1, [["id", "title"]]), ("社團設定", 1, [["鍵", "值"], ["樂譜資料夾", "f1"]]),
        ])

    def test_without_a_spreadsheet_id_reading_is_not_found_without_a_request(self):
        http = HttpMockSequence([])
        with self.assertRaises(CatalogError) as raised:
            GoogleSheets("", http=http).read_ranges(["'曲目'!A:ZZ"])
        self.assertEqual(raised.exception.kind, CatalogErrorKind.NOT_FOUND)
        self.assertEqual(http.request_sequence, [])

    def test_without_a_spreadsheet_id_listing_sheet_titles_is_not_found_without_a_request(self):
        http = HttpMockSequence([])
        with self.assertRaises(CatalogError) as raised:
            GoogleSheets("", http=http).sheet_titles()
        self.assertEqual(raised.exception.kind, CatalogErrorKind.NOT_FOUND)
        self.assertEqual(http.request_sequence, [])

    def test_google_errors_become_catalog_errors(self):
        http = HttpMockSequence([({"status": "404"}, json.dumps({"error": {"code": 404, "message": "not found"}}))])
        with self.assertRaises(CatalogError) as raised:
            GoogleSheets("sheet-1", http=http).read_ranges(["'曲目'!A:ZZ"])
        self.assertEqual(raised.exception.kind, CatalogErrorKind.NOT_FOUND)


class TestDriveRequests(unittest.TestCase):
    """Drive 關口照呼叫端給的查詢字串列出一頁"""

    def test_lists_a_page_with_the_query_as_given(self):
        http = HttpMockSequence([ok({
            "nextPageToken": "next",
            "files": [{"id": "f1", "name": "a.pdf", "mimeType": "application/pdf", "parents": ["d1"],
                       "md5Checksum": "abc"}],
        })])
        query = "'d1' in parents and name = 'O\\'Neil.pdf' and trashed = false"
        listing = GoogleDrive(http=http).list_files(query, "token")
        self.assertEqual(sent_query(http, 0)["q"], [query])
        self.assertEqual(sent_query(http, 0)["pageToken"], ["token"])
        self.assertEqual(listing.next_page_token, "next")
        file = listing.files[0]
        self.assertEqual((file.id, file.name, file.mime_type, file.parents, file.md5),
                         ("f1", "a.pdf", "application/pdf", ("d1",), "abc"))


class TestDriveWriteRequests(unittest.TestCase):
    """Drive 關口的中繼資料、建資料夾、改名與搬移、丟進垃圾桶，各一次請求"""

    FILE = {"id": "f1", "name": "a.pdf", "mimeType": "application/pdf", "parents": ["d1"], "md5Checksum": "abc"}

    def test_gets_file_metadata(self):
        http = HttpMockSequence([ok(self.FILE)])
        file = GoogleDrive(http=http).get_file("f1")
        self.assertEqual((file.id, file.parents, file.md5), ("f1", ("d1",), "abc"))
        self.assertIn("/files/f1", http.request_sequence[0][0])

    def test_creates_a_folder_in_the_parent(self):
        http = HttpMockSequence([ok({"id": "d2", "name": "新", "mimeType": DRIVE_FOLDER_MIME, "parents": ["d1"]})])
        folder = GoogleDrive(http=http).create_folder("新", "d1")
        self.assertEqual(folder.id, "d2")
        self.assertEqual(sent_body(http, 0), {"name": "新", "mimeType": DRIVE_FOLDER_MIME, "parents": ["d1"]})

    def test_renames_and_moves_in_one_update(self):
        http = HttpMockSequence([ok(self.FILE), ok(self.FILE)])
        drive = GoogleDrive(http=http)
        drive.rename_or_move("f1", name="b.pdf")
        drive.rename_or_move("f1", add_parent="d2", remove_parents=["d1", "d3"])
        self.assertEqual(sent_body(http, 0), {"name": "b.pdf"})
        self.assertNotIn("addParents", sent_query(http, 0))
        self.assertEqual(sent_query(http, 1)["addParents"], ["d2"])
        self.assertEqual(sent_query(http, 1)["removeParents"], ["d1,d3"])
        self.assertEqual(len(http.request_sequence), 2)

    def test_moves_a_file_to_the_trash_in_one_update(self):
        http = HttpMockSequence([ok(self.FILE)])
        GoogleDrive(http=http).move_to_trash("f1")
        self.assertEqual(sent_body(http, 0), {"trashed": True})
        self.assertIn("/files/f1", http.request_sequence[0][0])
        self.assertEqual(http.request_sequence[0][1], "PATCH")

    def test_takes_a_file_out_of_the_trash_in_one_update(self):
        http = HttpMockSequence([ok(self.FILE)])
        GoogleDrive(http=http).take_out_of_trash("f1")
        self.assertEqual(sent_body(http, 0), {"trashed": False})
        self.assertIn("/files/f1", http.request_sequence[0][0])
        self.assertEqual(http.request_sequence[0][1], "PATCH")


class TestDriveUploads(unittest.TestCase):
    """存入用的 Drive 請求：預先要 ID、以指定 ID 上傳、換內容連同改名與搬移；大檔用 resumable 上傳"""

    FILE = {
        "id": "gen-1", "name": "琵琶.pdf", "mimeType": "application/pdf", "parents": ["d1"], "md5Checksum": "abc",
        "headRevisionId": "r2", "trashed": False,
    }

    def test_generates_ids_in_one_request(self):
        http = HttpMockSequence([ok({"ids": ["gen-1", "gen-2"]})])
        self.assertEqual(GoogleDrive(http=http).generate_ids(2), ["gen-1", "gen-2"])
        self.assertIn("/files/generateIds", http.request_sequence[0][0])
        self.assertEqual(sent_query(http, 0)["count"], ["2"])

    def test_copies_a_file_with_the_given_id_into_the_folder_in_one_request(self):
        http = HttpMockSequence([ok(self.FILE)])
        file = GoogleDrive(http=http).copy("src-1", "gen-1", "琵琶.pdf", "d1")
        self.assertEqual((file.id, file.parents, file.md5), ("gen-1", ("d1",), "abc"))
        self.assertIn("/files/src-1/copy", http.request_sequence[0][0])
        self.assertEqual(http.request_sequence[0][1], "POST")
        self.assertEqual(sent_body(http, 0), {"id": "gen-1", "name": "琵琶.pdf", "parents": ["d1"]})
        self.assertEqual(len(http.request_sequence), 1)

    def test_uploads_with_the_given_id_in_one_multipart_request(self):
        http = HttpMockSequence([ok(self.FILE)])
        file = GoogleDrive(http=http).upload("gen-1", "琵琶.pdf", "d1", b"%PDF small")
        self.assertEqual((file.id, file.md5, file.head_revision, file.trashed), ("gen-1", "abc", "r2", False))
        self.assertEqual(sent_query(http, 0)["uploadType"], ["multipart"])
        body = http.request_sequence[0][2]
        self.assertIn(b'"id": "gen-1"', body)
        self.assertIn(b"%PDF small", body)
        self.assertEqual(len(http.request_sequence), 1)

    def test_a_large_file_is_uploaded_resumably_in_chunks(self):
        content = b"x" * (6 * 1024 * 1024)
        http = HttpMockSequence([
            ({"status": "200", "location": "https://upload.example/session"}, ""),
            ({"status": "308", "range": f"bytes=0-{5 * 1024 * 1024 - 1}"}, ""),
            ok(self.FILE),
        ])
        file = GoogleDrive(http=http).upload("gen-1", "琵琶.pdf", "d1", content)
        self.assertEqual(file.id, "gen-1")
        self.assertEqual(sent_query(http, 0)["uploadType"], ["resumable"])
        self.assertEqual([request[0] for request in http.request_sequence[1:]], ["https://upload.example/session"] * 2)

    def test_updates_content_with_rename_and_move_in_one_request(self):
        http = HttpMockSequence([ok(self.FILE)])
        file = GoogleDrive(http=http).update_content("f1", b"%PDF new", name="b.pdf", add_parent="d2", remove_parents=["d1"])
        self.assertEqual(file.head_revision, "r2")
        self.assertIn("/upload/drive/v3/files/f1", http.request_sequence[0][0])
        self.assertEqual(sent_query(http, 0)["addParents"], ["d2"])
        self.assertEqual(sent_query(http, 0)["removeParents"], ["d1"])
        self.assertIn(b'"name": "b.pdf"', http.request_sequence[0][2])

    def test_creates_a_folder_with_a_given_id(self):
        http = HttpMockSequence([ok({"id": "gen-3", "name": "分譜", "mimeType": DRIVE_FOLDER_MIME, "parents": ["d1"]})])
        GoogleDrive(http=http).create_folder("分譜", "d1", "gen-3")
        self.assertEqual(sent_body(http, 0)["id"], "gen-3")


class TestDriveDownloads(unittest.TestCase):
    """下載一個檔的內容：一次 files.get（alt=media），回傳原始位元組；失敗時轉成錯誤類別"""

    def test_downloads_the_content_in_one_request(self):
        http = HttpMockSequence([({"status": "200"}, b"%PDF \x00\xff")])
        self.assertEqual(GoogleDrive(http=http).download("f1"), b"%PDF \x00\xff")
        self.assertIn("/files/f1", http.request_sequence[0][0])
        self.assertEqual(sent_query(http, 0)["alt"], ["media"])
        self.assertEqual(len(http.request_sequence), 1)

    def test_an_empty_file_downloads_as_empty_bytes(self):
        http = HttpMockSequence([({"status": "200"}, b"")])
        self.assertEqual(GoogleDrive(http=http).download("f1"), b"")

    def test_a_missing_file_is_not_found(self):
        http = HttpMockSequence([({"status": "404"}, json.dumps({"error": {"message": "File not found"}}))])
        with self.assertRaises(CatalogError) as raised:
            GoogleDrive(http=http).download("f1")
        self.assertIs(raised.exception.kind, CatalogErrorKind.NOT_FOUND)


class TestDriveRevisions(unittest.TestCase):
    """Drive 留著的版本：列出、設定永久保留與下載一個版本，各一次請求"""

    def test_lists_revisions_oldest_first_in_one_request(self):
        http = HttpMockSequence([ok({"revisions": [
            {"id": "r1", "md5Checksum": "aaa", "keepForever": True}, {"id": "r2", "md5Checksum": "bbb"},
        ]})])
        revisions = GoogleDrive(http=http).list_revisions("f1")
        self.assertEqual(
            [(r.id, r.md5, r.keep_forever) for r in revisions], [("r1", "aaa", True), ("r2", "bbb", False)],
        )
        self.assertIn("/files/f1/revisions", http.request_sequence[0][0])
        self.assertEqual(len(http.request_sequence), 1)

    def test_sets_keep_forever_on_one_revision(self):
        http = HttpMockSequence([ok({"id": "r1"})])
        GoogleDrive(http=http).keep_revision("f1", "r1", True)
        self.assertIn("/files/f1/revisions/r1", http.request_sequence[0][0])
        self.assertEqual(http.request_sequence[0][1], "PATCH")
        self.assertEqual(sent_body(http, 0), {"keepForever": True})

    def test_downloads_one_revision(self):
        http = HttpMockSequence([({"status": "200"}, b"%PDF old")])
        self.assertEqual(GoogleDrive(http=http).download_revision("f1", "r1"), b"%PDF old")
        self.assertIn("/files/f1/revisions/r1", http.request_sequence[0][0])
        self.assertEqual(sent_query(http, 0)["alt"], ["media"])

    def test_a_purged_revision_is_not_found(self):
        http = HttpMockSequence([({"status": "404"}, json.dumps({"error": {"message": "Revision not found"}}))])
        with self.assertRaises(CatalogError) as raised:
            GoogleDrive(http=http).download_revision("f1", "r1")
        self.assertIs(raised.exception.kind, CatalogErrorKind.NOT_FOUND)


class TestOpenGoogleCatalog(unittest.TestCase):
    """拿不到憑證或沒設定試算表時，依原因分類"""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.temp_dir, True)
        self.keyring = MemoryKeyring()
        self.endpoint = FakeTokenEndpoint()
        self.browser = CallbackBrowser()
        self.addCleanup(self.browser.finish)

    def auth(self) -> GoogleAuthService:
        """建立登入服務（每次都是新的，如同重開程式），替身與同一份安全儲存"""
        return GoogleAuthService(
            storage=SecureStorage("test-google", backend=self.keyring),
            request=self.endpoint,
            opener=self.browser,
            client_secrets_path=write_client_secrets(os.path.join(self.temp_dir, "client_secret.json")),
            legacy_token_path=os.path.join(self.temp_dir, "google_token.json"),
        )

    def kind_when_opening(self, spreadsheet_id: str = "sheet-1") -> CatalogErrorKind:
        """開啟譜庫時丟出的錯誤類別"""
        with self.assertRaises(CatalogError) as raised:
            open_google_catalog(self.auth(), spreadsheet_id)
        return raised.exception.kind

    def test_a_token_google_no_longer_accepts_means_signing_in_again(self):
        self.auth().authenticate()
        self.endpoint.reject()
        self.assertEqual(self.kind_when_opening(), CatalogErrorKind.SIGN_IN)

    def test_unreachable_google_is_offline(self):
        self.auth().authenticate()
        self.endpoint.go_offline()
        self.assertEqual(self.kind_when_opening(), CatalogErrorKind.OFFLINE)

    def test_never_signed_in_means_signing_in(self):
        self.assertEqual(self.kind_when_opening(), CatalogErrorKind.SIGN_IN)

    def test_no_spreadsheet_id_is_not_found(self):
        self.auth().authenticate()
        self.assertEqual(self.kind_when_opening(""), CatalogErrorKind.NOT_FOUND)

    def test_without_a_catalog_yet_opening_drive_still_asks_to_sign_in(self):
        with self.assertRaises(CatalogError) as raised:
            open_google_drive(self.auth())
        self.assertEqual(raised.exception.kind, CatalogErrorKind.SIGN_IN)

    def test_signed_in_opens_a_catalog_service_without_a_spreadsheet(self):
        self.auth().authenticate()
        self.endpoint.grant("access-2")
        catalog = open_google_drive(self.auth())
        with self.assertRaises(CatalogError) as raised:
            catalog.piece_detail("p1")
        self.assertEqual(raised.exception.kind, CatalogErrorKind.NOT_FOUND)

    def test_signed_in_opens_a_catalog_service(self):
        self.auth().authenticate()
        self.endpoint.grant("access-2")
        self.assertIsInstance(open_google_catalog(self.auth(), "sheet-1"), CatalogService)


if __name__ == '__main__':
    unittest.main()
