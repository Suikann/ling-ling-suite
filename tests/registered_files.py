# -*- coding: utf-8 -*-
"""
分譜工作表登記的三欄（Drive 檔案 ID、檔名、內容）對不對得上假 Drive 上的檔

使用範例：
    self.assertEqual(wrong_contents(self.google, "t1"), [])
"""
from core.catalog_constants import SHEET_HEADERS, SHEET_PARTS


def wrong_contents(google, *part_ids: str) -> list:
    """登記的內容（md5）跟 Drive 上那份不一樣的列；沒有登記檔時要是空的

    Args:
        google: 假 Google
        part_ids: 只看這幾列；省略時看全部

    Returns:
        （分譜編號，登記的，應該是的）；都對得上時是空的
    """
    found = []
    for cells in google.sheets.rows(SHEET_PARTS)[1:]:
        row = dict(zip(SHEET_HEADERS[SHEET_PARTS], [*cells, *[""] * len(SHEET_HEADERS[SHEET_PARTS])]))
        right = google.drive.file(row["drive_file_id"]).md5 if row["drive_file_id"] else ""
        if row["id"] and row["md5"] != right and (not part_ids or row["id"] in part_ids):
            found.append((row["id"], row["md5"], right))
    return found
