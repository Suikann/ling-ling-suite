# -*- coding: utf-8 -*-
"""
PROTOTYPE（拋棄式，只留在 prototype/catalog-sheet-pages 分支，不進 develop）

回答「原型：三頁在 Google 試算表上的版面」（#175，案卷 #156）：曲目總覽、編制與分譜、演出三頁
在真的 Google 試算表上要長什麼樣子，以及 Google 怎麼處理連結、人打的字、選單、警告與排序。
資料全是假的。所有東西都另外建在 Drive 的「泠靈原型（可刪）」資料夾，不讀也不寫正式的譜庫；
登入也另存一筆，不用泠靈存著的登入。

    python src/prototype_catalog_sheet.py login    # 開瀏覽器，由你選帳號
    python src/prototype_catalog_sheet.py build    # 建三個版面方向與一份試打用的試算表，印出網址
    python src/prototype_catalog_sheet.py rebuild B  # 只重建一個方向（A、B、C、試打、試打二）
    python src/prototype_catalog_sheet.py probe    # 以 API 試每一項，印出結果
    python src/prototype_catalog_sheet.py probe-rows  # 同上，試排序、插入與複製
    python src/prototype_catalog_sheet.py probe-table # 同上，試方向 C 的內建表格
    python src/prototype_catalog_sheet.py check    # 在瀏覽器試打之後，讀回來看 Google 存成什麼
    python src/prototype_catalog_sheet.py check-table # 讀回第二輪試打（內建表格）
    python src/prototype_catalog_sheet.py links    # 再印一次網址
    python src/prototype_catalog_sheet.py clean    # 整個資料夾丟進垃圾桶，刪掉這筆登入
"""
import io
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.catalog_constants import SHEET_HEADERS, SHEET_HEADER_NAMES_ZH  # noqa: E402
from services.google_auth_service import GoogleAuthService  # noqa: E402
from services.secure_storage import SecureStorage  # noqa: E402

ROOT_NAME = "泠靈原型（可刪）"
STATE = os.path.expanduser("~/.cache/lingling-prototype-catalog-sheet.json")
FOLDER_URL = "https://drive.google.com/drive/folders/{}"
FILE_URL = "https://drive.google.com/file/d/{}/view"
SHEET_URL = "https://docs.google.com/spreadsheets/d/{}/edit"
GRID_ROWS = 200

# --- 假資料 -----------------------------------------------------------------------


@dataclass
class Place:
    """整首或一個樂章的編制：voices 是「聲部|人數|有沒有分譜」"""
    voices: str
    movement: str = ""
    score: bool = True


@dataclass
class Ed:
    places: List[Place] = field(default_factory=list)
    label: str = ""
    notes: str = ""


@dataclass
class P:
    title: str
    composer: str = ""
    arranger: str = ""
    distinction: str = ""
    genre: str = ""
    level: str = ""
    duration: str = ""
    notes: str = ""
    editions: List[Ed] = field(default_factory=lambda: [Ed()])


FULL = ("梆笛|1|v 曲笛|2|v 笙|2|v 嗩吶|2|v 揚琴|1|v 柳琴|2|v 琵琶|2|v 中阮|2|x 古箏|0-1|v 打擊|3-4|v "
        "高胡|4|v 二胡I|6-8|v 二胡II|6-8|v 中胡|4|v 大提琴|4|x 低音提琴|2↑|v")
ALL = FULL.replace("|x", "|v")
SILK = "曲笛|1|v 笙|1|v 揚琴|1|v 琵琶|1|v 二胡|1|v 三弦|0-1|x"
ORCH = "Flute|2|v Oboe|2|v Clarinet|2|v Horn|4|v Trumpet|3|x Violin_I|8-12|v Violin_II|8-10|v Viola|6|v Cello|6|v Contrabass|2↑|v"

PIECES = [
    P("花好月圓", "黃貽鈞", "彭修文", "", "合奏", "3", "4:30", "適合迎新", [Ed([Place(FULL)], "", "有弓法")]),
    P("花好月圓", "黃貽鈞", "林假名", "", "絲竹", "2", "3:50", "", [Ed([Place(SILK)])]),
    P("展覽會之畫", "穆索斯基", "拉威爾", "", "合奏", "5", "32:10", "", [
        Ed([Place(ORCH.replace("|x", "|v"), "1 侏儒"), Place(ORCH, "2 古堡", score=False)], "甲出版社版"),
        Ed([Place(ORCH.replace("Trumpet|3|x ", ""), "1 侏儒")], "乙出版社版", "向外校借，學期末歸還"),
    ]),
    P("展覽會之畫", "穆索斯基", "", "", "", "", "", "鋼琴原作"),
    P("春日序曲", "李假名", "", "", "合奏", "4", "5:05", "", [Ed([Place(ALL)])]),
    P("夜行船", "王虛構", "", "", "", "", "", "", [Ed([], "", "有弓法")]),
    P("山村組曲", "陳示範", "", "", "組曲", "4", "14:20", "可只演第一樂章", [
        Ed([Place(ALL, "1 晨霧"), Place(FULL, "2 市集"), Place(SILK, "3 歸途")])]),
    P("望月", "", "", "", "獨奏", "3", "", "作曲者待查", [Ed([Place("二胡|1|v 揚琴|1|v")])]),
    P("望月", "", "", "簡易版", "獨奏", "1", "3:10", "", [Ed([Place("二胡|1|v")])]),
    P("龍舟競渡", "張範例", "", "", "合奏", "5", "9:40", "", [Ed([Place(ALL)])]),
    P("採茶小調", "", "不詳", "", "絲竹", "2", "2:55", "", [Ed([Place(SILK.replace("|x", "|v"))])]),
    P("秋水", "王虛構", "", "", "彈撥", "3", "6:15", "", [Ed([Place("揚琴|1|v 柳琴|2|v 琵琶|3|v 中阮|2|v 大阮|1|v 古箏|1|x")])]),
    P("鐵騎", "張範例", "", "", "合奏", "", "12:30", "", [Ed([Place(FULL)])]),
    P("牧歌", "陳示範", "", "", "", "", "", "", [Ed()]),
]
COMPOSERS = ["黃貽鈞", "穆索斯基", "李假名", "王虛構", "陳示範", "張範例"]
# 日期、曲目（PIECES 的位置）、版本位置、場地、指揮、團體、狀態、節目序、備註
SHOWS = [
    ("2027-06-05", 4, 0, "大禮堂", "", "國樂社", "已規劃", "1", ""),
    ("2027-06-05", 6, 0, "大禮堂", "", "國樂社", "已規劃", "2", "只演第一樂章"),
    ("2026-12-11", 0, 0, "藝文中心", "周指揮", "國樂社", "已演出", "1", "安可再演一次"),
    ("2026-12-11", 2, 0, "藝文中心", "周指揮", "聯合樂團", "已演出", "2", ""),
    ("2026-12-11", 9, 0, "藝文中心", "周指揮", "國樂社", "已演出", "3", ""),
    ("2026-06-06", 7, 0, "活動中心", "吳指揮", "國樂社", "已演出", "1", ""),
    ("2026-06-06", 0, 0, "活動中心", "吳指揮", "國樂社", "已取消", "2", "下雨取消"),
    ("2025-12-12", 11, 0, "大禮堂", "吳指揮", "彈撥組", "已演出", "1", ""),
]
STATUSES = ["已規劃", "排練中", "已演出", "已取消"]


def voices_of(place: Place) -> List[Tuple[str, str, bool]]:
    return [(v.split("|")[0].replace("_", " "), v.split("|")[1], v.endswith("|v")) for v in place.voices.split()]


def piece_label(piece: P) -> str:
    """跟泠靈畫面上相同的寫法：同名時才加編曲者或作曲家與區別"""
    if sum(other.title == piece.title for other in PIECES) == 1:
        return piece.title
    details = [f"{piece.arranger} 編曲" if piece.arranger else piece.composer, piece.distinction]
    details = [d for d in details if d]
    return f"{piece.title}（{'，'.join(details)}）" if details else piece.title


def lineup_text(ed: Ed) -> str:
    seen: Dict[str, str] = {}
    for place in ed.places:
        for name, count, _ in voices_of(place):
            seen.setdefault(name, name if count == "1" else f"{name}×{count}")
    return "、".join(seen.values())


def missing_text(ed: Ed) -> str:
    if not ed.places:
        return "還沒登記編制"
    lost = []
    for place in ed.places:
        where = f"{place.movement}：" if place.movement else ""
        if not place.score:
            lost.append(f"{where}總譜")
        lost += [f"{where}{n}{'（可有可無）' if c.startswith('0') else ''}" for n, c, ok in voices_of(place) if not ok]
    return f"缺 {len(lost)}：{'、'.join(lost)}" if lost else "齊全"


def last_show(piece: P) -> str:
    return max((s[0] for s in SHOWS if PIECES[s[1]] is piece and s[6] == "已演出"), default="")


# --- 欄 -------------------------------------------------------------------------


@dataclass
class Col:
    key: str
    name: str
    width: int
    note: str = ""          # 格式說明：方向 A 放在欄名的附註，方向 B 寫在欄名下一行
    computed: bool = False  # 泠靈算好的，設編輯警告
    menu: str = ""          # 選單來源
    need: bool = False      # 空白時淡黃底
    center: bool = False
    band: str = ""          # 方向 B 的分區


OVERVIEW = {c.key: c for c in [
    Col("id", "編號", 60),
    Col("title", "曲名", 150, "必填", band="曲目"),
    Col("composer", "作曲家", 90, "可直接填新的名稱", menu="composer", need=True, band="曲目"),
    Col("arranger", "編曲", 80, "原創作品留空", band="曲目"),
    Col("distinction", "區別", 80, "同名時才需要", band="曲目"),
    Col("label", "版本", 100, "只有一個版本時留空", band="版本"),
    Col("genre", "曲種", 70, need=True, band="曲目"),
    Col("level", "難度", 60, need=True, center=True, band="曲目"),
    Col("duration", "時長", 70, "分:秒，例如 12:30；只寫 12 是 12 分鐘", need=True, center=True, band="曲目"),
    Col("lineup", "編制", 300, computed=True, band="泠靈算好的，不用填"),
    Col("missing", "缺譜", 190, computed=True, band="泠靈算好的，不用填"),
    Col("folder", "樂譜", 90, "貼上 Drive 資料夾的連結", band="版本"),
    Col("last", "上次演出", 90, computed=True, center=True, band="泠靈算好的，不用填"),
    Col("notes", "備註", 150, band="曲目"),
    Col("ednotes", "版本備註", 150, band="版本"),
]}
PARTS = {c.key: c for c in [
    Col("id", "編號", 60),
    Col("piece", "曲名", 190, menu="piece"),
    Col("label", "版本", 100, "只有一個版本時留空"),
    Col("movement", "樂章", 90, "整首的留空"),
    Col("voice", "聲部", 110),
    Col("count", "人數", 70, "6、6-8、2↑，可有可無寫 0-1", center=True),
    Col("file", "分譜", 100, "貼上 Drive 檔案的連結"),
    Col("notes", "備註", 200),
]}
PLAYS = {c.key: c for c in [
    Col("id", "編號", 60),
    Col("date", "日期", 100, "年-月-日，例如 2026-12-11", center=True),
    Col("piece", "曲名", 190, menu="piece"),
    Col("label", "版本", 100, "只有一個版本時留空"),
    Col("venue", "場地", 110),
    Col("conductor", "指揮", 80),
    Col("ensemble", "團體", 90),
    Col("status", "狀態", 80, menu="status", center=True),
    Col("order", "節目序", 70, center=True),
    Col("notes", "備註", 200),
]}
ORDER_A = ["id", "title", "composer", "arranger", "distinction", "label", "genre", "level", "duration", "lineup",
           "missing", "folder", "last", "notes", "ednotes"]
# 方向 B：編號藏在第二欄（框選看得到的欄來排序時會一起動），選曲要看的放前面，照來源分區
ORDER_B = ["title", "id", "composer", "arranger", "distinction", "genre", "level", "duration", "notes",
           "label", "folder", "ednotes", "missing", "lineup", "last"]
PARTS_B = ["piece", "id", "label", "movement", "voice", "count", "file", "notes"]
PLAYS_B = ["date", "id", "piece", "label", "order", "status", "venue", "conductor", "ensemble", "notes"]


def overview_rows(state) -> List[dict]:
    rows = []
    for pi, piece in enumerate(PIECES):
        for ei, ed in enumerate(piece.editions):
            rows.append({
                "id": f"e{pi + 1}-{ei + 1}", "title": piece.title, "composer": piece.composer, "arranger": piece.arranger,
                "distinction": piece.distinction, "label": ed.label, "genre": piece.genre, "level": piece.level,
                "duration": piece.duration, "lineup": lineup_text(ed), "missing": missing_text(ed),
                "folder": ("開啟資料夾", FOLDER_URL.format(state["folders"][f"{pi}-{ei}"])),
                "last": last_show(piece), "notes": piece.notes, "ednotes": ed.notes,
            })
    return rows


def parts_rows(state) -> List[dict]:
    rows = []
    for pi, piece in enumerate(PIECES):
        for ei, ed in enumerate(piece.editions):
            for place in ed.places:
                for name, count, ok in [("總譜", "", place.score)] + voices_of(place):
                    link = FILE_URL.format(state["files"]["score" if name == "總譜" else "part"])
                    rows.append({
                        "id": f"p{len(rows) + 1}", "piece": piece_label(piece), "label": ed.label,
                        "movement": place.movement, "voice": name, "count": count,
                        "file": ("開啟總譜" if name == "總譜" else "開啟分譜", link) if ok else "", "notes": "",
                    })
    return rows


def play_rows(_state) -> List[dict]:
    keys = ["venue", "conductor", "ensemble", "status", "order", "notes"]
    return [
        {"id": f"s{i + 1}", "date": show[0], "piece": piece_label(PIECES[show[1]]),
         "label": PIECES[show[1]].editions[show[2]].label, **dict(zip(keys, show[3:]))}
        for i, show in enumerate(SHOWS)
    ]


# --- 顏色 -----------------------------------------------------------------------


def rgb(text: str) -> dict:
    return {k: int(text[i:i + 2], 16) / 255 for k, i in (("red", 1), ("green", 3), ("blue", 5))}


HEADER_BG, HEADER_FG = rgb("#33415c"), rgb("#ffffff")
YELLOW, RED = rgb("#fff4c2"), rgb("#f8c9c4")
GRAY_BG, GRAY_FG = rgb("#f1f3f4"), rgb("#5f6368")
FADE = rgb("#b4b8bd")
BANDS = {"曲目": rgb("#33415c"), "版本": rgb("#2f5d50"), "泠靈算好的，不用填": rgb("#6b6f76")}


# --- 組請求 ---------------------------------------------------------------------


def letter(index: int) -> str:
    return chr(ord("A") + index)


def cell(value) -> dict:
    """一格的內容：純文字；(文字, 網址) 是整格帶連結的文字，不是公式"""
    if isinstance(value, tuple):
        text, url = value
        return {"userEnteredValue": {"stringValue": text}, "textFormatRuns": [{"format": {"link": {"uri": url}}}]}
    return {"userEnteredValue": {"stringValue": value}} if value else {}


def grid(sheet: int, r0=0, r1=None, c0=0, c1=None) -> dict:
    full = {"sheetId": sheet, "startRowIndex": r0, "endRowIndex": r1, "startColumnIndex": c0, "endColumnIndex": c1}
    return {k: v for k, v in full.items() if v is not None}


def put(sheet: int, row: int, col: int, rows: List[List]) -> dict:
    return {"updateCells": {"start": {"sheetId": sheet, "rowIndex": row, "columnIndex": col},
                            "rows": [{"values": [cell(v) for v in r]} for r in rows],
                            "fields": "userEnteredValue,textFormatRuns"}}


def style(rng: dict, fmt: dict, fields: str) -> dict:
    return {"repeatCell": {"range": rng, "cell": {"userEnteredFormat": fmt},
                           "fields": ",".join(f"userEnteredFormat.{f}" for f in fields.split(","))}}


def rule(rng: dict, formula: str, fmt: dict) -> dict:
    return {"addConditionalFormatRule": {"index": 0, "rule": {
        "ranges": [rng], "booleanRule": {"condition": {"type": "CUSTOM_FORMULA",
                                                       "values": [{"userEnteredValue": formula}]}, "format": fmt}}}}


def warn(rng: dict, text: str) -> dict:
    return {"addProtectedRange": {"protectedRange": {"range": rng, "description": text, "warningOnly": True}}}


def menu_rule(menu: str, direction: str) -> dict:
    """選單：作曲家取隱藏的作曲家表；曲名在 A 取曲目總覽的曲名欄（同名的分不出來），在 B、C 取隱藏的選單表"""
    if menu == "status":
        condition = {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": s} for s in STATUSES]}
    else:
        source = "='作曲家'!$B$2:$B" if menu == "composer" else (
            "='曲目總覽'!$B$2:$B" if direction == "A" else "='選單'!$A$2:$A")
        condition = {"type": "ONE_OF_RANGE", "values": [{"userEnteredValue": source}]}
    return {"condition": condition, "strict": False, "showCustomUi": True}


def page(sheet: int, cols: List[Col], rows: List[dict], direction: str, key: str) -> List[dict]:
    """一頁的全部請求；key 是主要的那一欄（有內容才算一列資料）"""
    n = len(cols)
    head = 2 if direction == "B" and any(c.band for c in cols) else 1
    key_col = letter(next(i for i, c in enumerate(cols) if c.key == key))
    first = head + 1
    out: List[dict] = []
    # 所有人會打字的格子都是純文字，包含還沒有內容的列
    out.append(style(grid(sheet, head, None, 0, n), {
        "numberFormat": {"type": "TEXT", "pattern": "@"}, "verticalAlignment": "MIDDLE" if direction != "B" else "TOP",
        "wrapStrategy": "WRAP" if direction in "BC" else "CLIP",
        "textFormat": {"fontSize": 10},
    }, "numberFormat,verticalAlignment,wrapStrategy,textFormat.fontSize"))
    names = [c.name for c in cols]
    if direction == "B":
        names = [f"{c.name}\n{c.note}" if c.note else c.name for c in cols]
    out.append(put(sheet, head - 1, 0, [names]))
    out.append(style(grid(sheet, 0, head, 0, n), {
        "backgroundColor": HEADER_BG, "horizontalAlignment": "CENTER", "verticalAlignment": "MIDDLE",
        "wrapStrategy": "WRAP", "textFormat": {"bold": True, "foregroundColor": HEADER_FG, "fontSize": 10},
    }, "backgroundColor,horizontalAlignment,verticalAlignment,wrapStrategy,textFormat"))
    if direction == "B":
        for i, c in enumerate(cols):
            if c.note:
                out.append({"updateCells": {
                    "start": {"sheetId": sheet, "rowIndex": head - 1, "columnIndex": i},
                    "rows": [{"values": [{"textFormatRuns": [
                        {"format": {"bold": True}},
                        {"startIndex": len(c.name), "format": {"bold": False, "fontSize": 8}}]}]}],
                    "fields": "textFormatRuns"}})
    else:
        for i, c in enumerate(cols):
            note = "泠靈算好的，不在這裡改" if c.computed else c.note
            if note:
                out.append({"updateCells": {"start": {"sheetId": sheet, "rowIndex": 0, "columnIndex": i},
                                            "rows": [{"values": [{"note": note}]}], "fields": "note"}})
    if head == 2:
        start = 0
        while start < n:
            band = cols[start].band or cols[start - 1].band if start else cols[start].band
            end = start + 1
            while end < n and (cols[end].band or band) == band:
                end += 1
            # 不合併儲存格：凍結的欄切過合併的儲存格時 Google 會拒絕
            out += [put(sheet, 0, start, [[band]]),
                    style(grid(sheet, 0, 1, start, end), {"wrapStrategy": "OVERFLOW_CELL", "horizontalAlignment": "LEFT"},
                          "wrapStrategy,horizontalAlignment"),
                    style(grid(sheet, 0, 2, start, end), {"backgroundColor": BANDS[band]}, "backgroundColor")]
            start = end
    out.append(put(sheet, head, 0, [[row[c.key] for c in cols] for row in rows]))
    for i, c in enumerate(cols):
        rng = grid(sheet, head, None, i, i + 1)
        size = {"pixelSize": c.width, "hiddenByUser": c.key == "id"}
        out.append({"updateDimensionProperties": {
            "range": {"sheetId": sheet, "dimension": "COLUMNS", "startIndex": i, "endIndex": i + 1},
            "properties": size, "fields": "pixelSize,hiddenByUser"}})
        if c.center:
            out.append(style(rng, {"horizontalAlignment": "CENTER"}, "horizontalAlignment"))
        if c.computed:
            out.append(style(rng, {"backgroundColor": GRAY_BG, "textFormat": {"foregroundColor": GRAY_FG}},
                             "backgroundColor,textFormat.foregroundColor"))
            # C 不設：整欄的編輯警告在排序與插入列時也會跳出（第二輪試打，2026-12-21）
            if direction != "C":
                out.append(warn(rng, "泠靈算好的，在這裡改會被改回來"))
        if c.menu and direction != "C":
            out.append({"setDataValidation": {"range": rng, "rule": menu_rule(c.menu, direction)}})
        if c.need:
            here = f"{letter(i)}{first}"
            out.append(rule(rng, f"=AND(LEN(${key_col}{first})>0,LEN(TRIM({here}))=0)", {"backgroundColor": YELLOW}))
        if c.key == "missing":
            here = f"${letter(i)}{first}"
            out.append(rule(rng, f'=LEFT({here},1)="缺"', {"textFormat": {"bold": True, "foregroundColor": rgb("#b45309")}}))
    out.append(warn(grid(sheet, 0, head, 0, n), "欄名"))
    if direction == "B" and key in ("piece", "date"):
        # 跟上一列相同的曲名、版本、樂章（或日期、場地）變淡；換了曲目（或場次）的那一列上方有一條線
        for i, c in enumerate(cols):
            if c.key in ("piece", "label", "movement") and key == "piece" or c.key in ("date", "venue", "conductor") and key == "date":
                me = letter(i)
                same = f"AND({me}{first}={me}{first - 1},${key_col}{first}=${key_col}{first - 1})"
                out.append(rule(grid(sheet, head, None, i, i + 1), f"={same}", {"textFormat": {"foregroundColor": FADE}}))
        edge = f"=AND(LEN(${key_col}{first})>0,${key_col}{first}<>${key_col}{first - 1})"
        out.append(rule(grid(sheet, head, None, 0, n), edge, {"backgroundColor": rgb("#eaf1f8")}))
    frozen = {"frozenRowCount": head, "frozenColumnCount": 2 if cols[0].key == "id" or cols[1].key == "id" else 1}
    out.append({"updateSheetProperties": {"properties": {"sheetId": sheet, "gridProperties": frozen},
                                          "fields": "gridProperties(frozenRowCount,frozenColumnCount)"}})
    if direction == "C":
        columns = []
        for i, c in enumerate(cols):
            # 不指定欄型：TEXT 欄不能設選單，DROPDOWN 欄只收固定清單、不能取自別張工作表
            column = {"columnIndex": i, "columnName": c.name}
            if c.menu == "status":
                condition = {k: v for k, v in menu_rule("status", "C").items() if k == "condition"}
                column.update(columnType="DROPDOWN", dataValidationRule=condition)
            columns.append(column)
        out.append({"addTable": {"table": {
            "name": {"title": "曲目總覽", "piece": "編制與分譜", "date": "演出"}[key],
            "range": grid(sheet, 0, len(rows) + 1, 0, n), "columnProperties": columns,
            "rowsProperties": {"headerColorStyle": {"rgbColor": HEADER_BG},
                               "firstBandColorStyle": {"rgbColor": rgb("#ffffff")},
                               "secondBandColorStyle": {"rgbColor": rgb("#f3f6fa")}}}}})
        out += [{"setDataValidation": {"range": grid(sheet, head, None, i, i + 1), "rule": menu_rule(c.menu, direction)}}
                for i, c in enumerate(cols) if c.menu and c.menu != "status"]
    else:
        out.append({"setBasicFilter": {"filter": {"range": grid(sheet, head - 1, None, 0, n)}}})
    return out


# --- Google ---------------------------------------------------------------------


def auth() -> GoogleAuthService:
    common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], capture_output=True,
                            text=True, check=True, cwd=os.path.dirname(os.path.abspath(__file__))).stdout.strip()
    return GoogleAuthService(storage=SecureStorage("ling-ling-suite-prototype-catalog-sheet"),
                             client_secrets_path=os.path.join(os.path.dirname(common), "client_secret.json"))


class Google:
    def __init__(self):
        from googleapiclient.discovery import build
        creds = auth().get_credentials()
        if creds is None:
            sys.exit("還沒登入：先執行 login")
        options = {"credentials": creds, "cache_discovery": False, "static_discovery": True}
        self.sheets = build("sheets", "v4", **options).spreadsheets()
        self.drive = build("drive", "v3", **options)

    def batch(self, sid: str, requests: List[dict]) -> dict:
        return self.sheets.batchUpdate(spreadsheetId=sid, body={"requests": requests}).execute()

    def make(self, name: str, mime: str, parent: Optional[str] = None) -> str:
        body = {"name": name, "mimeType": mime, **({"parents": [parent]} if parent else {})}
        return self.drive.files().create(body=body, fields="id").execute()["id"]

    def typed(self, sid: str, rng: str, value: str) -> None:
        """像人在格子裡打字一樣送出（USER_ENTERED 由 Google 解讀）"""
        self.sheets.values().update(spreadsheetId=sid, range=rng, valueInputOption="USER_ENTERED",
                                    body={"values": [[value]]}).execute()

    def cells(self, sid: str, rng: str) -> List[List[dict]]:
        fields = ("sheets.data.rowData.values(formattedValue,userEnteredValue,hyperlink,textFormatRuns,chipRuns,"
                  "effectiveFormat(backgroundColor,numberFormat),userEnteredFormat(numberFormat,backgroundColor),dataValidation)")
        got = self.sheets.get(spreadsheetId=sid, ranges=[rng], includeGridData=True, fields=fields).execute()
        return [row.get("values", []) for row in got["sheets"][0]["data"][0].get("rowData", [])]


SHEET_MIME = "application/vnd.google-apps.spreadsheet"
DIR_MIME = "application/vnd.google-apps.folder"
HIDDEN = ["作曲家", "曲目", "版本", "樂章", "分譜", "演出紀錄", "時長", "編制寫入紀錄", "存入紀錄", "發譜紀錄"]


def load() -> dict:
    with open(STATE, encoding="utf-8") as f:
        return json.load(f)


def save(state: dict) -> None:
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)


def remember(name: str, sid: str) -> None:
    """記下一份試算表的 ID；重讀後才寫，兩個指令同時跑也不會互相蓋掉"""
    import fcntl
    with open(STATE + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = load()
        state["books"][name] = sid
        save(state)


def book(g: Google, state: dict, direction: str, title: str) -> str:
    """一份完整的假譜庫目錄：三頁在最前面，社團設定與聲部組對照在後，程式用的工作表隱藏"""
    front = ["曲目總覽", "編制與分譜", "演出"]
    names = front + ["社團設定", "聲部組對照"] + HIDDEN + ["選單"]
    ids = {name: i + 1 for i, name in enumerate(names)}
    sid = g.sheets.create(fields="spreadsheetId", body={
        "properties": {"title": title, "locale": "zh_TW", "timeZone": "Asia/Taipei"},
        "sheets": [{"properties": {"sheetId": ids[n], "title": n, "hidden": n in HIDDEN + ["選單"],
                                   "gridProperties": {"rowCount": GRID_ROWS if n in front else 50, "columnCount": 16 if n in front else 20},
                                   **({"tabColor": rgb("#33415c")} if n in front else {})}} for n in names],
    }).execute()["spreadsheetId"]
    g.drive.files().update(fileId=sid, addParents=state["root"], removeParents="root", fields="id").execute()
    reqs: List[dict] = []
    for name in ["社團設定", "聲部組對照"] + HIDDEN:
        zh = SHEET_HEADER_NAMES_ZH.get(name, {})
        reqs.append(put(ids[name], 0, 0, [[zh.get(h, h) for h in SHEET_HEADERS[name]]]))
        if name in HIDDEN:
            reqs.append(warn({"sheetId": ids[name]}, "程式用的工作表，請改最前面三頁"))
    reqs.append(put(ids["作曲家"], 1, 0, [[f"c{i + 1}", c] for i, c in enumerate(COMPOSERS)]))
    reqs.append(put(ids["社團設定"], 1, 0, [["發譜平台", "華夏國樂社"]]))
    reqs.append(put(ids["選單"], 0, 0, [["曲目"]] + [[piece_label(p)] for p in PIECES]))
    # C：編號藏在主要那一欄後面，框選看得到的欄來排序時會一起動
    after = lambda cols: [k for k in cols if k != "id"][:1] + ["id"] + [k for k in cols if k != "id"][1:]  # noqa: E731
    pick = lambda cols, order: [cols[k] for k in (order or list(cols))]  # noqa: E731
    b = direction == "B"
    if direction == "C":
        reqs += page(ids["曲目總覽"], pick(OVERVIEW, after(ORDER_A)), overview_rows(state), direction, "title")
        reqs += page(ids["編制與分譜"], pick(PARTS, after(PARTS)), parts_rows(state), direction, "piece")
        reqs += page(ids["演出"], pick(PLAYS, after(PLAYS)), play_rows(state), direction, "date")
        g.batch(sid, reqs)
        return sid
    reqs += page(ids["曲目總覽"], pick(OVERVIEW, ORDER_B if b else ORDER_A), overview_rows(state), direction, "title")
    reqs += page(ids["編制與分譜"], pick(PARTS, PARTS_B if b else None), parts_rows(state), direction, "piece")
    reqs += page(ids["演出"], pick(PLAYS, PLAYS_B if b else None), play_rows(state), direction, "date")
    g.batch(sid, reqs)
    return sid


TRY_STEPS = [
    ("打 6-8", ""), ("打 12:30", ""), ("打 2026/12/11", ""), ("從選單挑一位作曲家", ""), ("打選單裡沒有的名字：新作曲家", ""),
    ("貼上右邊的連結，直接按 Enter", "folder"),
    ("貼上右邊的連結，跳出「換成智慧型方塊」時按 Tab", "folder"),
    ("貼上右邊的連結，按 Enter 之後再從滑鼠移上去的卡片換成方塊（沒有就跳過）", "file"),
    ("按 Ctrl+K，把右邊的連結插進來，文字寫「我的資料夾」", "folder"),
    ("在 Drive 開右邊的資料夾，從網址列複製網址貼上", "folder"),
]


def try_book(g: Google, state: dict) -> str:
    """試打用：第一頁逐格照做，第二頁排序、插入、複製"""
    sid = g.sheets.create(fields="spreadsheetId", body={
        "properties": {"title": "原型 試打（請照做）", "locale": "zh_TW", "timeZone": "Asia/Taipei"},
        "sheets": [{"properties": {"sheetId": 1, "title": "逐格試打"}}, {"properties": {"sheetId": 2, "title": "排序與插入"}},
                   {"properties": {"sheetId": 3, "title": "作曲家", "hidden": True}},
                   {"properties": {"sheetId": 4, "title": "排序範圍"}}],
    }).execute()["spreadsheetId"]
    g.drive.files().update(fileId=sid, addParents=state["root"], removeParents="root", fields="id").execute()
    urls = {"folder": FOLDER_URL.format(state["folders"]["0-0"]) + "?usp=drive_link", "file": FILE_URL.format(state["files"]["part"]), "": ""}
    reqs = [
        put(3, 0, 0, [["編號", "全名"]] + [[f"c{i + 1}", c] for i, c in enumerate(COMPOSERS)]),
        put(1, 0, 0, [["要做什麼", "在這一欄做", "要用的連結"]] + [[text, "", urls[u]] for text, u in TRY_STEPS]),
        style(grid(1, 0, None, 0, 3), {"numberFormat": {"type": "TEXT", "pattern": "@"}, "wrapStrategy": "WRAP"}, "numberFormat,wrapStrategy"),
        style(grid(1, 1, len(TRY_STEPS) + 1, 1, 2), {"backgroundColor": rgb("#e6f4ea")}, "backgroundColor"),
        {"setDataValidation": {"range": grid(1, 4, 6, 1, 2), "rule": menu_rule("composer", "A")}},
    ]
    for i, w in enumerate((330, 220, 420)):
        reqs.append({"updateDimensionProperties": {"range": {"sheetId": 1, "dimension": "COLUMNS", "startIndex": i, "endIndex": i + 1},
                                                   "properties": {"pixelSize": w}, "fields": "pixelSize"}})
    keys = ["id", "title", "composer", "level", "duration", "missing", "folder", "notes"]
    rows = overview_rows(state)
    left = [OVERVIEW[k] for k in keys]
    middle = [OVERVIEW[k] for k in ["title", "id"] + keys[2:]]
    for sheet, cols in ((2, left), (4, middle)):
        reqs += page(sheet, cols, rows, "D", "title")
    help_2 = ["照順序做：", "1. 用「難度」欄名旁的篩選鈕由 A 到 Z 排序", "2. 在第 5 列上方插入一列，曲名打「插入的」，時長打 12:30",
              "3. 整列複製第 3 列，插在最下面一列資料之後，曲名改成「複製的」", "4. 在缺譜欄任一格打字，看有沒有警告",
              "5. 最下面空白列的曲名打「加在最後」，時長打 6-8"]
    help_4 = ["1. 框選曲名到備註（不含欄名）的全部資料列", "2. 按「資料 > 排序範圍」，依曲名由 Z 到 A 排序"]
    reqs += [put(2, 1, 9, [[t] for t in help_2]), put(4, 1, 9, [[t] for t in help_4])]
    # 看不懂的值：固定的紅底，排序後要跟著那一格
    reqs += [put(2, 3, 4, [["三分多"]]), style(grid(2, 3, 4, 4, 5), {"backgroundColor": RED}, "backgroundColor")]
    g.batch(sid, reqs)
    return sid


TABLE_STEPS = [
    ("到「曲目總覽」頁，按欄名「曲名」旁的箭頭，由 A 到 Z 排序", "跳出警告？"),
    ("在第 6 列上方插入一列，曲名打「插入的」，時長打 12:30", "跳出警告？"),
    ("對第 3 列的列號按右鍵複製，貼到表格最後一列的下一列，曲名改成「複製的」", "跳出警告？"),
    ("在表格下面第一個空白列，曲名打「加在最後」，時長打 6-8", "跳出警告？"),
    ("「加在最後」那列的作曲家，從選單挑一位", "看得到選單？"),
    ("「插入的」那列的作曲家，打選單沒有的「新作曲家」", "填得進去？"),
    ("在任一格「缺譜」打字", "跳出警告？"),
    ("點任一格「開啟資料夾」", "開得起來？"),
    ("到「演出」頁，把一列的狀態改打「改期」", "填得進去？"),
]


def table_try_book(g: Google, state: dict) -> str:
    """第二輪試打：方向 C 的整份假譜庫目錄，最前面加一頁步驟"""
    sid = book(g, state, "C", "原型 試打第二輪（表格）")
    answer = {"condition": {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": v} for v in ("有／可以", "沒有／不行")]},
              "strict": False, "showCustomUi": True}
    n = len(TABLE_STEPS) + 1
    g.batch(sid, [
        {"addSheet": {"properties": {"sheetId": 99, "title": "步驟（從這裡開始）", "index": 0, "tabColor": rgb("#b45309"),
                                     "gridProperties": {"rowCount": n + 2, "columnCount": 4, "frozenRowCount": 1}}}},
        put(99, 0, 0, [["", "照順序做", "要回答的", "答案"]] + [[str(i), *step, ""] for i, step in enumerate(TABLE_STEPS, 1)]),
        style(grid(99, 0, 1, 0, 4), {"textFormat": {"bold": True}}, "textFormat"),
        style(grid(99, 1, n, 3, 4), {"backgroundColor": rgb("#e6f4ea")}, "backgroundColor"),
        style(grid(99, 0, n, 0, 4), {"wrapStrategy": "WRAP", "verticalAlignment": "MIDDLE"}, "wrapStrategy,verticalAlignment"),
        {"setDataValidation": {"range": grid(99, 1, n, 3, 4), "rule": answer}},
        *[{"updateDimensionProperties": {"range": {"sheetId": 99, "dimension": "COLUMNS", "startIndex": i, "endIndex": i + 1},
                                         "properties": {"pixelSize": w}, "fields": "pixelSize"}} for i, w in enumerate((40, 460, 120, 130))],
    ])
    return sid


def check_table() -> None:
    """讀回第二輪試打"""
    g, state = Google(), load()
    sid = state["books"]["試打二"]
    for (text, ask), row in zip(TABLE_STEPS, g.cells(sid, f"步驟（從這裡開始）!D2:D{len(TABLE_STEPS) + 1}") + [[]] * 20):
        print("-", text, "|", ask, (row[0].get("formattedValue") if row else None) or "（沒填）")
    got = g.sheets.get(spreadsheetId=sid, fields="sheets(properties.title,tables.range)").execute()["sheets"]
    print({s["properties"]["title"]: s["tables"][0]["range"]["endRowIndex"] for s in got if s.get("tables")})
    truth = {r["id"]: r for r in overview_rows(state)}
    for n, row in enumerate(g.cells(sid, "曲目總覽!A2:O40"), 2):
        v = [c.get("formattedValue", "") for c in row] + [""] * 15
        if any(v):
            base = truth.get(v[1])
            link = (row[11].get("hyperlink") if len(row) > 11 else None)
            state_ = "新的一列" if base is None else ("相符" if base["title"] == v[0] and base["folder"][1] == link else "不符")
            print(n, v[1] or "（空）", v[0], v[2], v[8], "缺譜:", v[10], state_, "選單" if len(row) > 2 and row[2].get("dataValidation") else "沒有選單",
                  (row[8].get("userEnteredValue") if len(row) > 8 else ""))
    print("狀態：", [r[0].get("formattedValue") if r else "" for r in g.cells(sid, "演出!H2:H12")])


def pdf(text: str) -> bytes:
    import pymupdf
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 90), text, fontsize=24)
    return doc.tobytes()


TITLES = {"A": "原型 A 照案卷欄序、一列一行", "B": "原型 B 分區、換行看得到全部", "C": "原型 C Google 內建的表格"}


def rebuild(name: str) -> None:
    """重建一個方向（或試打），舊的丟進垃圾桶"""
    g, state = Google(), load()
    old = state["books"].get(name)
    make = {"試打": try_book, "試打二": table_try_book}.get(name)
    sid = make(g, state) if make else book(g, state, name, TITLES[name])
    remember(name, sid)
    if old:
        g.drive.files().update(fileId=old, body={"trashed": True}, fields="id").execute()
    print(name, SHEET_URL.format(sid))


def build_all() -> None:
    from googleapiclient.http import MediaIoBaseUpload
    if os.path.exists(STATE):
        sys.exit("已經建過了：先執行 clean，或用 links 看網址")
    g = Google()
    state: dict = {"root": g.make(ROOT_NAME, DIR_MIME), "folders": {}, "files": {}, "books": {}}
    save(state)
    scores = g.make("假的樂譜", DIR_MIME, state["root"])
    for pi, piece in enumerate(PIECES):
        for ei, ed in enumerate(piece.editions):
            state["folders"][f"{pi}-{ei}"] = g.make(" ".join(filter(None, [piece_label(piece), ed.label])), DIR_MIME, scores)
    for key, text in (("score", "PROTOTYPE score"), ("part", "PROTOTYPE part")):
        media = MediaIoBaseUpload(io.BytesIO(pdf(text)), mimetype="application/pdf")
        body = {"name": f"{key}.pdf", "parents": [state["folders"]["0-0"]]}
        state["files"][key] = g.drive.files().create(body=body, media_body=media, fields="id").execute()["id"]
    save(state)
    for direction, title in TITLES.items():
        try:
            state["books"][direction] = book(g, state, direction, title)
        except Exception as e:
            print(f"方向 {direction} 沒建成：{e}")
        save(state)
    state["books"]["試打"] = try_book(g, state)
    save(state)
    links()


def links() -> None:
    state = load()
    print("資料夾", FOLDER_URL.format(state["root"]))
    for name, sid in state["books"].items():
        print(name, SHEET_URL.format(sid))


# --- 以 API 試 --------------------------------------------------------------------


def brief(c: dict) -> str:
    """一格讀回來的重點"""
    keep = {k: c[k] for k in ("formattedValue", "userEnteredValue", "hyperlink", "textFormatRuns", "chipRuns") if k in c}
    return json.dumps(keep, ensure_ascii=False)


def probe() -> None:
    g, state = Google(), load()
    sid = g.sheets.create(fields="spreadsheetId", body={
        "properties": {"title": "原型 API 試驗", "locale": "zh_TW"},
        "sheets": [{"properties": {"sheetId": 1, "title": "連結"}}, {"properties": {"sheetId": 2, "title": "打字"}}],
    }).execute()["spreadsheetId"]
    g.drive.files().update(fileId=sid, addParents=state["root"], removeParents="root", fields="id").execute()
    remember("API 試驗", sid)
    url, furl = FOLDER_URL.format(state["folders"]["0-0"]), FILE_URL.format(state["files"]["part"])

    print("\n== 1 連結的寫法")
    text = {"numberFormat": {"type": "TEXT", "pattern": "@"}}
    g.batch(sid, [style(grid(1, 0, None, 0, 3), text, "numberFormat")])
    forms = {
        "文字加連結（textFormatRuns）": cell(("開啟資料夾", url)),
        "整格的連結格式": {"userEnteredValue": {"stringValue": "開啟資料夾"}, "userEnteredFormat": {**text, "textFormat": {"link": {"uri": url}}}},
        "HYPERLINK 公式": {"userEnteredValue": {"formulaValue": f'=HYPERLINK("{url}","開啟資料夾")'}},
        "智慧型方塊（資料夾）": {"userEnteredValue": {"stringValue": "@"}, "chipRuns": [{"startIndex": 0, "chip": {"richLinkProperties": {"uri": url}}}]},
        "智慧型方塊（檔案）": {"userEnteredValue": {"stringValue": "@"}, "chipRuns": [{"startIndex": 0, "chip": {"richLinkProperties": {"uri": furl}}}]},
        "只有網址的純文字": {"userEnteredValue": {"stringValue": url}},
    }
    for row, (name, value) in enumerate(forms.items()):
        try:
            fields = ",".join(k for k in value if k != "userEnteredFormat")
            fields += ",userEnteredFormat.textFormat.link" if "userEnteredFormat" in value else ""
            g.batch(sid, [put(1, row, 1, [[name]]), {"updateCells": {
                "start": {"sheetId": 1, "rowIndex": row, "columnIndex": 0}, "rows": [{"values": [value]}], "fields": fields}}])
            print(name, "->", brief(g.cells(sid, f"連結!A{row + 1}")[0][0]))
        except Exception as e:
            print(name, "-> 失敗", str(e)[:300])
    plain = g.sheets.values().batchGet(spreadsheetId=sid, ranges=["連結!A1:A6"]).execute()["valueRanges"][0].get("values")
    print("values.batchGet 只讀到：", plain)
    g.sheets.values().update(spreadsheetId=sid, range="連結!A1", valueInputOption="RAW", body={"values": [["開啟資料夾"]]}).execute()
    print("values 寫入同樣的字之後：", brief(g.cells(sid, "連結!A1")[0][0]))
    g.typed(sid, "連結!A2", "https://example.com/new")
    print("在帶連結的格子上打別的網址之後：", brief(g.cells(sid, "連結!A2")[0][0]))
    g.typed(sid, "連結!A10", url)
    print("在純文字格子打網址之後：", brief(g.cells(sid, "連結!A10")[0][0]))

    print("\n== 2 純文字格式")
    g.batch(sid, [style(grid(2, 0, None, 0, 1), text, "numberFormat")])
    samples = ["6-8", "12:30", "12", "2026-12-11", "12/11", "007", "2↑", "=1+1", "+3", "1/2", "TRUE", "50%"]
    g.sheets.values().update(spreadsheetId=sid, range="打字!A1", valueInputOption="USER_ENTERED",
                             body={"values": [[v, v] for v in samples]}).execute()
    for value, row in zip(samples, g.cells(sid, f"打字!A1:B{len(samples)}")):
        print(f"{value!r:14} 純文字：{row[0].get('userEnteredValue')}  一般：{row[1].get('formattedValue')!r} {row[1].get('userEnteredValue')}")
    props = "sheets.properties(sheetId,gridProperties.rowCount)"
    count = lambda sheet: next(s["properties"]["gridProperties"]["rowCount"] for s in g.sheets.get(  # noqa: E731
        spreadsheetId=sid, fields=props).execute()["sheets"] if s["properties"]["sheetId"] == sheet)
    size = count(2)
    g.batch(sid, [
        {"insertDimension": {"range": {"sheetId": 2, "dimension": "ROWS", "startIndex": 3, "endIndex": 4}, "inheritFromBefore": True}},
        {"insertDimension": {"range": {"sheetId": 2, "dimension": "ROWS", "startIndex": 0, "endIndex": 1}, "inheritFromBefore": False}},
        {"appendDimension": {"sheetId": 2, "dimension": "ROWS", "length": 5}}])
    for name, row in (("中間插入一列（承上一列）", 5), ("最上面插入一列（承下一列）", 1), ("最後面加列", size + 5)):
        g.typed(sid, f"打字!A{row}", "6-8")
        print(name, "打 6-8 ->", g.cells(sid, f"打字!A{row}")[0][0].get("userEnteredValue"))
    g.sheets.values().append(spreadsheetId=sid, range="打字!A:A", valueInputOption="USER_ENTERED", insertDataOption="INSERT_ROWS",
                             body={"values": [["12:30"]]}).execute()
    last = g.sheets.values().get(spreadsheetId=sid, range="打字!A:A").execute()["values"][-1]
    print("values.append 新增一列 12:30 ->", last)


def probe_rows() -> None:
    """排序、插入、複製之後，編號、連結、底色與選單跟不跟著那一列"""
    g, state = Google(), load()
    sid = g.sheets.create(fields="spreadsheetId", body={
        "properties": {"title": "原型 API 試驗（列）", "locale": "zh_TW"},
        "sheets": [{"properties": {"sheetId": 3, "title": "列"}}, {"properties": {"sheetId": 4, "title": "作曲家"}}],
    }).execute()["spreadsheetId"]
    g.drive.files().update(fileId=sid, addParents=state["root"], removeParents="root", fields="id").execute()
    remember("API 試驗（列）", sid)
    print("\n== 3 排序、插入、複製（編號在 A 欄，隱藏）")
    cols = [OVERVIEW[k] for k in ORDER_A]
    g.batch(sid, page(3, cols, overview_rows(state), "D", "title"))
    total = len(overview_rows(state))
    at = {k: i for i, k in enumerate(ORDER_A)}
    g.batch(sid, [put(3, 1, at["duration"], [["三分多"]]),
                  style(grid(3, 1, 2, at["duration"], at["duration"] + 1), {"backgroundColor": RED}, "backgroundColor")])
    before = snapshot(g, sid, "列", total + 1, at)
    print("空白欄的底色：", [(r["title"], r["bg_level"]) for r in before.values() if r["level"] == ""][:3])
    print("看不懂的值的底色：", before["e1-1"]["bg_duration"])

    def sort(key: str, order: str = "ASCENDING") -> List[str]:
        g.batch(sid, [{"sortRange": {"range": grid(3, 1, total + 1, 0, len(cols)),
                                     "sortSpecs": [{"dimensionIndex": at[key], "sortOrder": order}]}}])
        return [r["duration" if key == "duration" else key] for r in snapshot(g, sid, "列", total + 1, at).values()]
    print("依難度排序：", sort("level"))
    after = snapshot(g, sid, "列", total + 1, at)
    print("排序後每個編號的內容、連結、底色都不變：", after == before, "順序變了：", list(after) != list(before))
    print("依時長排序（文字）：", sort("duration"))
    print("依曲名排序：", sort("title"))
    g.batch(sid, [
        {"insertDimension": {"range": {"sheetId": 3, "dimension": "ROWS", "startIndex": 4, "endIndex": 5}, "inheritFromBefore": True}}])
    new = g.cells(sid, "列!A5:O5")
    print("中間插入一列：", "編號", new[0][0].get("formattedValue") if new else None,
          "作曲家的選單", bool(g.cells(sid, "列!C5")[0][0].get("dataValidation")))
    total += 1
    g.batch(sid, [{"copyPaste": {"source": grid(3, 1, 2, 0, len(cols)), "destination": grid(3, total + 1, total + 2, 0, len(cols)),
                                 "pasteType": "PASTE_NORMAL"}}])
    total += 1
    ids = [r[0].get("formattedValue") if r else None for r in g.cells(sid, f"列!A2:A{total + 1}")]
    print("複製一列後的編號：", ids)
    got = g.sheets.get(spreadsheetId=sid, fields="sheets(properties(title),protectedRanges(range,warningOnly),conditionalFormats.ranges,basicFilter.range)").execute()
    sheet = next(s for s in got["sheets"] if s["properties"]["title"] == "列")
    print("警告：", [(r["range"], r.get("warningOnly")) for r in sheet["protectedRanges"]])
    print("條件格式的範圍：", [r["ranges"] for r in sheet["conditionalFormats"]])
    print("篩選的範圍：", sheet["basicFilter"])


def probe_table() -> None:
    """方向 C：Google 內建表格的新增列、排序、插入、改欄名與警告"""
    g, state = Google(), load()
    sid = book(g, state, "C", "原型 API 試驗（表格）")
    remember("API 試驗（表格）", sid)
    names = ["曲目總覽", "編制與分譜", "演出"]
    n = len(overview_rows(state))
    order = ["title", "id"] + ORDER_A[2:]
    at = {k: i for i, k in enumerate(order)}

    def tables() -> dict:
        got = g.sheets.get(spreadsheetId=sid, fields="sheets(properties.title,tables)").execute()["sheets"]
        return {s["properties"]["title"]: s["tables"][0] for s in got if s.get("tables")}

    def end(name: str = "曲目總覽") -> int:
        return tables()[name]["range"]["endRowIndex"]

    def attempt(what: str, requests: List[dict]) -> None:
        try:
            g.batch(sid, requests)
            print(f"{what}：成功，表格到第 {end()} 列")
        except Exception as e:
            print(f"{what}：失敗 {str(e)[-260:]}")
    print("\n== 4 內建表格")
    for name in names:
        print(name, [(c["columnName"], c.get("columnType", "")) for c in tables()[name]["columnProperties"]][:4], "到第", end(name), "列")
    row = lambda text: [[text, "", "", "", "", "", "", "", "12:30"]]  # noqa: E731
    attempt("updateCells 寫在表格下一列", [put(1, n + 1, 0, row("緊接在下"))])
    table = tables()["曲目總覽"]["tableId"]
    attempt("appendCells 指定 tableId", [{"appendCells": {"sheetId": 1, "tableId": table, "fields": "userEnteredValue",
                                                      "rows": [{"values": [cell(v) for v in r]} for r in row("加進表格")]}}])
    attempt("在表格中間插入一列", [{"insertDimension": {"range": {"sheetId": 1, "dimension": "ROWS", "startIndex": 4, "endIndex": 5},
                                                "inheritFromBefore": True}}, put(1, 4, 0, row("插在中間"))])
    last = end()
    for r, c in enumerate(g.cells(sid, f"曲目總覽!A1:O{last + 1}"), 1):
        title = c[0].get("formattedValue", "") if c else ""
        if title in ("緊接在下", "加進表格", "插在中間"):
            d = c[at["duration"]]
            print("  第", r, "列", title, "時長", d.get("userEnteredValue"), "格式", d.get("effectiveFormat", {}).get("numberFormat"),
                  "空白難度底色", hexa(c[at["level"]]), "作曲家選單", bool(c[2].get("dataValidation")))
    before = snapshot(g, sid, "曲目總覽", last, at)
    attempt("sortRange 依難度排序", [{"sortRange": {"range": grid(1, 1, last, 0, len(ORDER_A)),
                                                "sortSpecs": [{"dimensionIndex": at["level"], "sortOrder": "ASCENDING"}]}}])
    after = snapshot(g, sid, "曲目總覽", last, at)
    plain = lambda rows: {i: {k: v for k, v in r.items() if not k.startswith("bg_")} for i, r in rows.items()}  # noqa: E731
    print("  編號、內容、連結仍對得起來（底色隔行換，不比）：", plain(after) == plain(before), "順序變了：", list(after) != list(before))
    attempt("刪掉一列", [{"deleteDimension": {"range": {"sheetId": 1, "dimension": "ROWS", "startIndex": 4, "endIndex": 5}}}])
    attempt("狀態打選單以外的字", [put(3, 1, 7, [["改期"]])])
    print("  狀態那格：", brief(g.cells(sid, "演出!H2")[0][0]))
    g.typed(sid, "曲目總覽!A1", "曲子")
    print("改了 A1 之後的欄名：", tables()["曲目總覽"]["columnProperties"][0]["columnName"])
    g.batch(sid, [put(1, 0, 0, [["曲名"]])])


def snapshot(g: Google, sid: str, sheet: str, last: int, at: Dict[str, int]) -> Dict[str, dict]:
    """每個編號的內容、連結與底色"""
    out = {}
    for row in g.cells(sid, f"{sheet}!A2:{letter(len(at) - 1)}{last}"):
        rid = row[at["id"]].get("formattedValue") if len(row) > at["id"] else None
        if not rid:
            continue
        get = lambda k: row[at[k]] if at[k] < len(row) else {}  # noqa: E731, B023
        out[rid] = {
            **{k: get(k).get("formattedValue", "") for k in at}, "link": get("folder").get("hyperlink"),
            "bg_level": hexa(get("level")), "bg_duration": hexa(get("duration"))}
    return out


def hexa(c: dict) -> str:
    bg = c.get("effectiveFormat", {}).get("backgroundColor", {})
    return "#" + "".join(f"{round(bg.get(k, 0) * 255):02x}" for k in ("red", "green", "blue"))


# --- 讀回人試打的結果 ---------------------------------------------------------------


def drive_id(c: dict) -> str:
    """一格裡的 Drive 連結：智慧型方塊、格子的連結、文字上的連結、純文字網址，依序找"""
    urls = [r["chip"]["richLinkProperties"]["uri"] for r in c.get("chipRuns", []) if r.get("chip", {}).get("richLinkProperties")]
    urls += [c.get("hyperlink", "")]
    urls += [r.get("format", {}).get("link", {}).get("uri", "") for r in c.get("textFormatRuns", [])]
    urls += [c.get("formattedValue", "")]
    for url in urls:
        found = re.search(r"(?:/folders/|/d/|[?&]id=)([\w-]{20,})", url)
        if found:
            return found.group(1)
    return ""


def check() -> None:
    g, state = Google(), load()
    sid = state["books"]["試打"]
    print("== 逐格試打")
    known = {v: k for k, v in state["folders"].items()} | {v: k for k, v in state["files"].items()}
    rows = g.cells(sid, f"逐格試打!B2:B{len(TRY_STEPS) + 1}")
    for i, (text, kind) in enumerate(TRY_STEPS):
        c = rows[i][0] if i < len(rows) and rows[i] else {}
        print(f"- {text}\n    {brief(c)}")
        if kind:
            print("    讀出的 Drive ID：", known.get(drive_id(c), drive_id(c) or "讀不出"))
    truth = {r["id"]: r["title"] for r in overview_rows(state)}
    for name, id_col, title_col in (("排序與插入", 0, 1), ("排序範圍", 1, 0)):
        print(f"\n== {name}")
        for n, row in enumerate(g.cells(sid, f"{name}!A2:H60"), 2):
            vals = [c.get("formattedValue", "") for c in row] + [""] * 8
            if any(vals):
                rid, title = vals[id_col], vals[title_col]
                mark = "" if truth.get(rid) == title else "  <-- 編號與曲名不同"
                kinds = "/".join(next(iter(c.get("userEnteredValue", {"-": 0}))) for c in row[:5])
                print(n, rid or "（空）", title, vals[3], vals[4], hexa(row[4]) if len(row) > 4 else "", kinds, mark)


def clean() -> None:
    g, state = Google(), load()
    g.drive.files().update(fileId=state["root"], body={"trashed": True}, fields="id").execute()
    auth().logout()
    os.remove(STATE)
    print("已把「泠靈原型（可刪）」丟進垃圾桶，並刪掉這筆登入")


def login() -> None:
    service = auth()
    service.authenticate()
    print("已登入：", service.account_email)


if __name__ == "__main__":
    commands = {"login": login, "build": build_all, "probe": probe, "probe-rows": probe_rows, "probe-table": probe_table, "check": check, "check-table": check_table, "links": links, "clean": clean}
    if len(sys.argv) == 3 and sys.argv[1] == "rebuild":
        rebuild(sys.argv[2])
        sys.exit()
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        sys.exit(__doc__)
    commands[sys.argv[1]]()
