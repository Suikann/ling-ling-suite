# -*- coding: utf-8 -*-
"""
現有版本的泠靈建的譜庫：試算表與 Drive，放進假 Google

內容在 released_catalog.json，由 develop 的 25d72d0（還沒有新視窗的那一版）的程式碼對當時的假 Google 建出來的，不是手寫的（只把
Drive 的 ID 都改成 released- 開頭，不會跟測試裡新建的撞在一起）：
三首曲目（花好月圓有兩個版本、缺中阮，望春風，分樂章的四季）、兩場演出，程式用的工作表、給人看的三頁與頁面紀錄都是它寫的。
之後人在頁上改了還沒有人收：四季的難度、一場的狀態與演出團體、看不懂的時長（標了紅底）、加了一首《將軍令》與一場望春風，
曲目總覽依曲名排過。

英文欄位的那一份（released_catalog_english.json）是同一個譜庫，由同一版的「譜庫設定」換成英文之後的工作表；Drive 上的檔與資料夾沒有變。

使用範例：
    google = FakeGoogle()
    released = add_released_catalog(google)
    google.spreadsheets[released.spreadsheet].rows("曲目總覽")
    add_released_catalog(google, locale=LOCALE_EN)
"""
import json
import os
from typing import NamedTuple

from core.catalog_pages import PAGES
from core.constants import LOCALE_EN, LOCALE_ZH_TW
from tests.fake_google_catalog import ROOT, FakeGoogle, FakeSheets, _DriveItem, _Linked
from services.catalog_ports import NewPage


class ReleasedCatalog(NamedTuple):
    """放進去的譜庫：試算表與根資料夾的 Drive ID"""
    spreadsheet: str
    root: str


def _cell(stored: object) -> str:
    """存著的一格：文字，或連同連結與紅底"""
    if isinstance(stored, str):
        return stored
    cell = _Linked(stored["text"])
    cell.url, cell.marked = stored.get("url", ""), stored.get("marked", False)
    return cell


def _stored(name: str) -> dict:
    """跟這份檔放在一起的一份 JSON"""
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), name), encoding="utf-8") as f:
        return json.load(f)


def add_released_catalog(google: FakeGoogle, parent: str = ROOT, locale: str = LOCALE_ZH_TW) -> ReleasedCatalog:
    """把現有版本的泠靈建的譜庫放進假 Google

    Args:
        google: 假 Google；一份只能放一次
        parent: 根資料夾放在哪個資料夾裡
        locale: 譜庫目錄的欄位語言
    """
    stored = _stored("released_catalog.json")
    tabs = {**stored["tabs"], **(_stored("released_catalog_english.json")["tabs"] if locale == LOCALE_EN else {})}
    for item in stored["drive"]:
        revisions = [(f"{item['id']}-1", item["content"].encode())] if item["content"] else []
        parents = [parent] if item["id"] == stored["root"] else item["parents"]
        google.drive._items[item["id"]] = _DriveItem(
            item["id"], item["name"], item["mime_type"], parents, revisions, others=google.drive._items,
        )
    sheets = google.spreadsheets[stored["spreadsheet"]] = FakeSheets(google, stored["spreadsheet"])
    sheets._tabs = {title: [[_cell(cell) for cell in row] for row in rows] for title, rows in tabs.items()}
    sheets._hidden, sheets._warned = set(stored["hidden"]), set(stored["warned"])
    sheets._tables, sheets._table_ends = stored["tables"], stored["table_ends"]
    for index, page in enumerate(PAGES):
        if page.title in sheets._tabs:
            sheets._widths[page.title] = len(sheets._tabs[page.title][0]) + 1
            sheets._pages[page.title] = NewPage(page, index, (), ())
    return ReleasedCatalog(stored["spreadsheet"], stored["root"])
