# -*- coding: utf-8 -*-
"""
PROTOTYPE（拋棄式，只留在 prototype/take-in-screens 分支，不進 develop）

回答工單 #176（案卷 #156）：把譜庫目錄上改的內容收進譜庫之後，提示與「查看」長什麼樣子；判斷不了的改動用什麼畫面讓人選。
兩個畫面各三個結構不同的變體，嵌在真的譜庫視窗與主視窗裡（接測試用的假 Google）。
資料全是假的，選了什麼只在畫面上反映，不連網路、不寫入任何地方。

    python src/ui/prototype_take_in.py
    python src/ui/prototype_take_in.py --screen=decide --variant=B --data=one --host=main
    python src/ui/prototype_take_in.py --shots=<資料夾>    # 截圖後結束

底部黃色切換列不屬於被評估的設計：選畫面、換變體（箭頭或鍵盤左右鍵）、換所在視窗、換資料的多寡。
"""
import argparse
import os
import sys
import tempfile

_SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_ROOT = os.path.dirname(_SRC)
for _p in (_ROOT, os.path.join(_ROOT, "tests"), _SRC):
    sys.path.insert(0, _p)
# 使用者資料目錄導到暫存目錄；測試模組匯入時會把平台設成 offscreen，匯入後還原
_data_dir = tempfile.mkdtemp(prefix="lingling-prototype-")
os.environ["XDG_CONFIG_HOME"] = os.environ["APPDATA"] = _data_dir
_platform = os.environ.get("QT_QPA_PLATFORM")

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QAbstractSpinBox, QApplication, QButtonGroup, QComboBox, QFrame, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QPushButton, QRadioButton, QScrollArea, QStackedWidget,
    QStyleFactory, QTabWidget, QTableWidget, QTableWidgetItem, QTextEdit, QVBoxLayout, QWidget,
)

from core.catalog_constants import (
    SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PERFORMANCES, SHEET_PIECES,
)
from tests.test_catalog_service import add_row
from tests.test_catalog_window import CatalogWindowTestCase
from tests.test_catalog_write_back_window import WriteBackWindowTestCase

if _platform is None:
    os.environ.pop("QT_QPA_PLATFORM", None)
else:
    os.environ["QT_QPA_PLATFORM"] = _platform

AMBER_FG, AMBER_BG = "#f2c14e", "#5b4613"
BLUE_FG, BLUE_BG = "#8fb8ff", "#253c63"
RED_FG, RED_BG = "#ff8a8a", "#5a2129"
GREEN_FG, GREEN_BG = "#7ddc9a", "#1d4a2f"
GRAY = "#8a8fa3"
BLANK = "（空白）"

# --- 假資料：收進了什麼 ----------------------------------------------------------

OVERVIEW, PARTS, SHOWS = "曲目總覽", "編制與分譜", "演出"

# 新曲目、新版本：曲目、種類、內容、資料夾
NEW_ROWS = [
    ("步步高", "新曲目", {"作曲家": "呂文成", "曲種": "合奏", "難度": "3", "時長": "3:20"}, "資料夾由泠靈建立"),
    ("金蛇狂舞", "新曲目", {"作曲家": "聶耳", "曲種": "合奏", "難度": "2"}, "沿用貼上的資料夾"),
    ("漁舟唱晚", "新曲目", {"曲種": "古箏獨奏"}, "資料夾由泠靈建立"),
    ("春江花月夜", "新版本", {"版本": "簡易版"}, "資料夾由泠靈建立"),
]
# 修改：頁、曲目、哪一筆、欄、原值、新值、連帶的事
CHANGES = [
    (OVERVIEW, "花好月圓", "", "時長", "", "4:30", ""),
    (OVERVIEW, "花好月圓", "", "備註", "適合迎新", "適合迎新。第二段反覆可省，去年弦樂反映 B 段換把太趕，建議慢練後再合", ""),
    (OVERVIEW, "春江花月夜", "", "曲名", "春江花月亱", "春江花月夜", "Drive 資料夾一起改名"),
    (OVERVIEW, "彩雲追月", "", "作曲家", "", "任光", "新增作曲家"),
    (PARTS, "瑤族舞曲", "二胡 I", "人數", "6", "6-8", ""),
    (PARTS, "瑤族舞曲", "中阮", "聲部", "", "中阮", "新增聲部"),
    (SHOWS, "春江花月夜", "2026-12-11", "狀態", "已規劃", "已演出", ""),
]
# 看不懂：頁、曲目、哪一筆、欄、打的字、沿用、格式
UNREAD = [
    (OVERVIEW, "十面埋伏", "", "時長", "六分半", "5:50", "寫成 6:30"),
    (PARTS, "瑤族舞曲", "中胡", "人數", "六人", "4-6", "寫成 6 或 6-8"),
]
MANY_TITLES = ["賽馬", "江河水", "二泉映月", "陽關三疊", "梅花三弄", "平湖秋月", "漢宮秋月", "雨打芭蕉", "旱天雷", "喜洋洋",
               "行街", "三六", "歡樂歌", "中花六板", "慢三六", "雲慶", "四合如意", "霓裳曲", "月兒高", "塞上曲"]


def taken(data):
    """依資料的多寡：新的列、修改、看不懂"""
    if data == "one":
        return [], CHANGES[:1], []
    if data == "many":
        filled = [(OVERVIEW, title, "", field, "", value, "")
                  for i, title in enumerate(MANY_TITLES)
                  for field, value in (("曲種", "合奏"), ("難度", str(1 + i % 5)), ("時長", f"{3 + i % 9}:{(i * 10) % 60:02d}"))]
        return NEW_ROWS, CHANGES + filled, UNREAD
    return NEW_ROWS, CHANGES, UNREAD


def taken_text(data):
    """提示的一句話"""
    new, changes, unread = taken(data)
    parts = []
    for kind, unit in (("新曲目", "首"), ("新版本", "個")):
        count = sum(row[1] == kind for row in new)
        if count:
            parts.append(f"{count} {unit}{kind}")
    if changes:
        parts.append(f"{len(changes)} 處修改")
    text = "已從譜庫目錄收進 " + "、".join(parts) + "。"
    return text + (f"{len(unread)} 格看不懂，沒有收。" if unread else "")


# --- 假資料：判斷不了的改動 --------------------------------------------------------


def opt(text, *inputs, note="", danger=False):
    """一個選擇；inputs 每個是（欄名, 提示字 或 選項清單）"""
    return dict(text=text, inputs=inputs, note=note, danger=danger)


def item(kind, page, title, why, options, columns=(), rows=()):
    """一處判斷不了的改動；columns、rows 是並排比較的小表格"""
    return dict(kind=kind, page=page, title=title, why=why, options=options, columns=columns, rows=rows)


DROP = opt("不要這一列")
TITLES = ["花好月圓", "春江花月夜", "彩雲追月", "瑤族舞曲", "十面埋伏", "茉莉花", "將軍令"]
K_SAME, K_EDITION, K_LOST, K_LINK, K_CLASH, K_GONE = (
    "跟既有曲目分不出來", "版本名稱", "對不到曲目或樂章", "資料夾連結", "兩邊的值不同", "少了一列")
KINDS = [K_SAME, K_EDITION, K_LOST, K_LINK, K_CLASH, K_GONE]
PIECE_COLUMNS = ("", "曲名", "作曲家", "編曲", "區別", "版本", "難度", "時長")

ALL_ITEMS = [
    item(K_SAME, OVERVIEW, "彩雲追月", "新增的列跟已有的曲目分不出來。", [
        opt("是另一首曲目", ("區別", "例如：簡易版")),
        opt("是同一首的另一個版本", ("新的版本名稱", "例如：上海版"), ("原本的版本名稱", "例如：人民音樂版")),
        DROP], PIECE_COLUMNS, [
        ("新增的列", "彩雲追月", "任光", "彭修文", "", "", "2", "3:40"),
        ("已有的", "彩雲追月", "任光", "彭修文", "", "", "3", "4:00")]),
    item(K_SAME, OVERVIEW, "茉莉花", "「區別」清空後，跟另一首「茉莉花」分不出來。", [
        opt("改回「簡易版」"), opt("改寫區別", ("區別", "例如：獨唱伴奏"))], PIECE_COLUMNS, [
        ("改過的列", "茉莉花", "", "", "簡易版 → " + BLANK, "", "1", "2:30"),
        ("另一首", "茉莉花", "", "", "", "", "3", "4:10")]),
    item(K_EDITION, OVERVIEW, "十面埋伏", "新增了「上海版」，原本的版本還沒有名稱。", [
        opt("替原本的版本取名", ("原本的版本名稱", "例如：人民音樂版")), DROP]),
    item(K_EDITION, OVERVIEW, "瑤族舞曲", "已經有「人民音樂版」，新增的列也叫「人民音樂版」。", [
        opt("改新增的版本名稱", ("版本名稱", "例如：2024 重製")), DROP]),
    item(K_LOST, SHOWS, "花好月園", "2026-12-24 的演出，譜庫裡沒有「花好月園」。", [
        opt("是這一首", ("曲目", TITLES)), DROP]),
    item(K_LOST, SHOWS, "展覽會之畫", "2027-03-14 的演出，譜庫裡有兩首「展覽會之畫」。", [
        opt("是這一首", ("曲目", ["展覽會之畫（穆索斯基）", "展覽會之畫（拉威爾 編曲）"])), DROP]),
    item(K_LOST, PARTS, "瑤族舞曲", "新增的「高音嗩吶」寫在第四樂章，這首只有三個樂章。", [
        opt("放在這個樂章", ("樂章", ["第一樂章", "第二樂章", "第三樂章"])), DROP]),
    item(K_LINK, OVERVIEW, "將軍令", "讀不到新的資料夾連結：沒有分享給譜庫帳號，或已經刪除。", [
        opt("用原本的資料夾"), opt("換一個連結", ("連結", "貼上 Drive 資料夾的連結"))]),
    item(K_LINK, OVERVIEW, "夜深沉", "新增的列貼的是「瑤族舞曲」人民音樂版的資料夾。", [
        opt("由泠靈建立資料夾"), opt("換一個連結", ("連結", "貼上 Drive 資料夾的連結")), DROP]),
    item(K_CLASH, OVERVIEW, "花好月圓　難度", "譜庫目錄與泠靈都改過。", [
        opt("用譜庫目錄的「4」"), opt("用泠靈的「5」")], ("原本", "譜庫目錄", "泠靈"), [("3", "4", "5")]),
    item(K_CLASH, OVERVIEW, "瑤族舞曲　備註", "兩個版本的列改成不同的字，備註是整首共用的。", [
        opt("用「人民音樂版」那一列的"), opt("用「簡易版」那一列的")], ("原本", "人民音樂版", "簡易版"),
        [("", "第三樂章速度偏快，打擊要先分部練", "迎新用，只演第一樂章")]),
    item(K_GONE, OVERVIEW, "紫竹調", "這一列不見了。", [
        opt("放回"), opt("從譜庫移除", danger=True,
                       note="一起移除：14 個聲部、12 份分譜的登記、2 場演出。Drive 上的檔不動。")]),
    item(K_GONE, PARTS, "瑤族舞曲　高胡", "這一列不見了。登記了檔案，只能放回。", [opt("放回")]),
    item(K_GONE, SHOWS, "花好月圓　2026-05-20", "這一列不見了。", [opt("放回"), opt("從譜庫移除", danger=True)]),
]
GONE_ITEMS = [
    item(K_GONE, OVERVIEW, title, "這一列不見了。", [
        opt("放回"), opt("從譜庫移除", danger=True,
                       note=f"一起移除：{8 + i} 個聲部、{6 + i} 份分譜的登記。Drive 上的檔不動。")])
    for i, title in enumerate(MANY_TITLES[:12])]


def undecided(data):
    """依資料的多寡：要由人決定的改動"""
    return {"one": [ALL_ITEMS[9]], "many": GONE_ITEMS}.get(data, ALL_ITEMS)


# --- 小工具 -------------------------------------------------------------------


def label(text, color=None, bold=False, size=None, wrap=False):
    """文字"""
    w = QLabel(text)
    w.setStyleSheet((f"color: {color};" if color else "") + ("font-weight: bold;" if bold else "")
                    + (f"font-size: {size}px;" if size else ""))
    w.setWordWrap(wrap)
    return w


def btn(text, slot=None, primary=False, name=None):
    """按鈕"""
    w = QPushButton(text)
    if primary:
        w.setStyleSheet("QPushButton { background: #4338CA; color: #eef2ff; font-weight: bold; }"
                        "QPushButton:disabled { background: #2e3040; color: #6e7282; }")
    if slot:
        w.clicked.connect(lambda: slot())
    w.setObjectName(name or "")
    return w


def row(*items, margins=(0, 0, 0, 0)):
    """水平排列；None 是撐開"""
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(*margins)
    for it in items:
        if it is None:
            lay.addStretch(1)
        else:
            lay.addWidget(it, 1 if isinstance(it, (QLineEdit, QComboBox)) or it.objectName() == "grow" else 0)
    return w


def cell(text, fg=None, bg=None, bold=False, tip=None):
    """唯讀儲存格"""
    it = QTableWidgetItem(text)
    it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
    if fg:
        it.setForeground(QColor(fg))
    if bg:
        it.setBackground(QColor(bg))
    if bold:
        f = it.font()
        f.setBold(True)
        it.setFont(f)
    it.setToolTip(tip or (text if len(text) > 12 else ""))
    return it


def table(headers, stretch=()):
    """唯讀表格"""
    tbl = QTableWidget(0, len(headers))
    tbl.setHorizontalHeaderLabels(headers)
    tbl.verticalHeader().setVisible(False)
    tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
    tbl.setSelectionMode(QAbstractItemView.NoSelection)
    header = tbl.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.ResizeToContents)
    for c in stretch:
        header.setSectionResizeMode(c, QHeaderView.Stretch)
    return tbl


def add(tbl, cells):
    """加一列（字串或儲存格）"""
    r = tbl.rowCount()
    tbl.insertRow(r)
    for c, value in enumerate(cells):
        tbl.setItem(r, c, value if isinstance(value, QTableWidgetItem) else cell(value))
    return r


def band(tbl, text, fg, bg):
    """橫跨整列的分段標題"""
    r = add(tbl, [cell(text, fg, bg, bold=True)])
    tbl.setSpan(r, 0, 1, tbl.columnCount())


def fit(tbl, max_height=None):
    """列高依內容，表格高度剛好放下全部列"""
    tbl.resizeRowsToContents()
    height = tbl.horizontalHeader().sizeHint().height() + sum(tbl.rowHeight(r) for r in range(tbl.rowCount())) + 4
    tbl.setFixedHeight(min(height, max_height) if max_height else height)
    return tbl


def card(accent, *items):
    """左邊有色條的卡片（跟整理譜庫的對照表相同）"""
    frame = QFrame()
    frame.setObjectName("card")
    frame.setStyleSheet(f"QFrame#card {{ border-left: 4px solid {accent}; border-radius: 4px; background: #1e2029; }}")
    lay = QVBoxLayout(frame)
    lay.setContentsMargins(12, 8, 12, 10)
    for it in items:
        lay.addWidget(it)
    return frame


def scroller(*items):
    """直向捲動的內容"""
    content = QWidget()
    lay = QVBoxLayout(content)
    lay.setContentsMargins(0, 0, 8, 0)
    for it in items:
        lay.addWidget(it)
    lay.addStretch(1)
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.NoFrame)
    area.setWidget(content)
    return area


def bar(text, colors, *buttons):
    """視窗頂端的提示列（跟收回提醒、譜庫錯誤的提示列同一個樣子）"""
    fg, bg = colors
    frame = QFrame()
    frame.setObjectName("takeInBar")
    frame.setStyleSheet(f"QFrame#takeInBar {{ background: {bg}; border-radius: 5px; }}")
    lay = QVBoxLayout(frame)
    lay.setContentsMargins(10, 6, 10, 6)
    message = label(text, fg, wrap=True)
    message.setObjectName("grow")
    lay.addWidget(row(message, *buttons))
    return frame


# --- 舞台：真的視窗，加上蓋在上面的對話框與浮動提示 ----------------------------------------


class Stage(QWidget):
    """放真的譜庫視窗或主視窗；變體把提示列插進它的頂端，對話框蓋在上面"""

    def __init__(self, windows):
        super().__init__()
        self._pages = QStackedWidget()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._pages)
        self._windows = windows
        for window in windows.values():
            window.setWindowFlags(Qt.Widget)
            self._pages.addWidget(window)
        self._bars = []
        self._scrim = None
        self._toast = None

    def reset(self, host):
        """清掉上一個變體，換到這個視窗"""
        self.close_dialog()
        self.clear_bars()
        self._pages.setCurrentWidget(self._windows[host])

    def clear_bars(self):
        """拿掉提示列與浮動提示"""
        for w in self._bars + ([self._toast] if self._toast else []):
            w.hide()
            w.setParent(None)
            w.deleteLater()
        self._bars, self._toast = [], None

    def add_bar(self, widget):
        """在視窗頂端插一條提示列"""
        self._pages.currentWidget().centralWidget().layout().insertWidget(len(self._bars), widget)
        self._bars.append(widget)
        widget.show()

    def drop_bar(self, widget):
        """關掉一條提示列"""
        self._bars.remove(widget)
        widget.hide()
        widget.deleteLater()

    def show_toast(self, widget):
        """右上角浮著的提示，不推擠畫面"""
        widget.setParent(self)
        self._toast = widget
        widget.show()
        self._place()

    def show_dialog(self, title, body, size):
        """蓋在視窗上的對話框（原型把它畫在同一個視窗裡，底部切換列才按得到）"""
        self.close_dialog()
        self._scrim = QFrame(self)
        self._scrim.setObjectName("scrim")
        self._scrim.setStyleSheet("QFrame#scrim { background: rgba(0, 0, 0, 130); }")
        frame = QFrame(self._scrim)
        frame.setObjectName("dialog")
        frame.setStyleSheet("QFrame#dialog { background: #16171e; border: 1px solid #5a5d72; border-radius: 6px; }")
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(1, 1, 1, 10)
        head = row(label(title, bold=True), None, btn("✕", self.close_dialog), margins=(12, 4, 4, 4))
        head.setStyleSheet("QPushButton { border: none; background: transparent; padding: 2px 8px; }")
        lay.addWidget(head)
        body.setContentsMargins(12, 0, 12, 0)
        lay.addWidget(body, 1)
        self._dialog, self._dialog_size = frame, size
        self._scrim.show()
        self._place()

    def close_dialog(self):
        """關掉對話框"""
        if self._scrim is not None:
            self._scrim.hide()
            self._scrim.deleteLater()
            self._scrim = None

    def _place(self):
        """對話框置中、浮動提示靠右上"""
        if self._toast is not None:
            self._toast.setFixedWidth(400)
            self._toast.adjustSize()
            self._toast.move(self.width() - 416, 60)
            self._toast.raise_()
        if self._scrim is not None:
            self._scrim.setGeometry(self.rect())
            w, h = min(self._dialog_size[0], self.width() - 40), min(self._dialog_size[1], self.height() - 30)
            self._dialog.setGeometry((self.width() - w) // 2, (self.height() - h) // 2, w, h)
            self._scrim.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place()


# --- 畫面一：收進後的提示與「查看」 ---------------------------------------------------


def where(page, title, record):
    """哪一筆，例如「瑤族舞曲　二胡 I」"""
    return title + (f"　{record}" if record else "")


def open_taken_table(stage, data):
    """收進內容的對照表：一處一列，看不懂的排最前面"""
    new, changes, unread = taken(data)
    tbl = table(["頁", "哪一筆", "欄", "原值", "新值"], stretch=(3, 4))
    tbl.setWordWrap(True)
    if unread:
        band(tbl, f"看不懂，沒有收（{len(unread)}）", RED_FG, RED_BG)
        for page, title, record, field, typed, kept, how in unread:
            add(tbl, [page, where(page, title, record), field, f"{kept}（沿用）", cell(f"{typed}　請{how}", RED_FG)])
    if new:
        band(tbl, f"新增（{len(new)}）", GREEN_FG, GREEN_BG)
        for title, kind, values, folder in new:
            text = "、".join(f"{k} {v}" for k, v in values.items())
            add(tbl, [OVERVIEW, title, kind, "", cell(f"{text}。{folder}", GREEN_FG)])
    if changes:
        band(tbl, f"修改（{len(changes)}）", BLUE_FG, BLUE_BG)
        for page, title, record, field, old, value, extra in changes:
            add(tbl, [page, where(page, title, record), field, cell(old or BLANK, GRAY),
                      value + (f"（{extra}）" if extra else "")])
    body = QWidget()
    lay = QVBoxLayout(body)
    lay.addWidget(tbl, 1)
    lay.addWidget(row(btn("開啟譜庫目錄"), None, btn("關閉", stage.close_dialog, primary=True)))
    stage.show_dialog("從譜庫目錄收進的內容", body, (900, 600))
    QTimer.singleShot(30, tbl.resizeRowsToContents)


def view_a(stage, data):
    """A：藍色提示列；「查看」是一處一列的對照表"""
    note = bar(taken_text(data), (BLUE_FG, BLUE_BG), btn("查看", lambda: open_taken_table(stage, data), name="view"),
               btn("關閉", lambda: stage.drop_bar(note)))
    stage.add_bar(note)


def view_b(stage, data):
    """B：提示列就地展開，依曲目分段，一處一句"""
    new, changes, unread = taken(data)
    pieces = {}
    for page, title, record, field, typed, kept, how in unread:
        pieces.setdefault(title, []).append(
            (0, f"<span style='color:{RED_FG}'>{record + ' ' if record else ''}{field}「{typed}」看不懂，請{how}。先沿用 {kept}。</span>"))
    for title, kind, values, folder in new:
        text = "、".join(f"{k} {v}" for k, v in values.items())
        pieces.setdefault(title, []).append((1, f"<span style='color:{GREEN_FG}'>{kind}</span>　{text}。{folder}。"))
    for page, title, record, field, old, value, extra in changes:
        pieces.setdefault(title, []).append(
            (2, f"{record + ' ' if record else ''}{field}　<span style='color:{GRAY}'>{old or BLANK}</span> → <b>{value}</b>"
                + (f"<span style='color:{GRAY}'>　{extra}</span>" if extra else "")))
    cards = []
    for title, lines in sorted(pieces.items(), key=lambda pair: min(kind for kind, _ in pair[1])):
        lines.sort(key=lambda pair: pair[0])
        accent = {0: RED_FG, 1: GREEN_FG, 2: BLUE_FG}[lines[0][0]]
        cards.append(card(accent, label(title, bold=True), *(label(text, wrap=True) for _, text in lines)))
    area = scroller(*cards)
    area.setFixedHeight(min(320, 70 * len(cards) + 10 * sum(len(p) for p in pieces.values())))
    area.hide()

    def toggle():
        area.setVisible(area.isHidden())
        view.setText("收起" if not area.isHidden() else "查看")
    view = btn("查看", toggle, name="view")
    note = bar(taken_text(data), (BLUE_FG, BLUE_BG), view, btn("關閉", lambda: stage.drop_bar(note)))
    note.layout().addWidget(area)
    stage.add_bar(note)


SHEET_COLUMNS = {
    OVERVIEW: ["曲名", "作曲家", "編曲", "區別", "版本", "曲種", "難度", "時長", "樂譜", "備註"],
    PARTS: ["曲名", "聲部", "人數", "分譜連結", "備註"],
    SHOWS: ["曲名", "日期", "場地", "指揮", "狀態"],
}


def view_c(stage, data):
    """C：右上角浮動提示；「查看」照三頁的欄位排，改過的格子直接標在原位"""
    def view():
        new, changes, unread = taken(data)
        tabs = QTabWidget()
        for page, columns in SHEET_COLUMNS.items():
            rows = {}
            for p, title, record, field, typed, kept, how in unread:
                if p == page:
                    rows.setdefault((title, record), {})[field] = cell(f"{typed}\n沿用 {kept}", RED_FG, RED_BG, tip=how)
            for title, kind, values, folder in new if page == OVERVIEW else []:
                cells = {k: cell(v, GREEN_FG, GREEN_BG) for k, v in values.items()}
                cells["樂譜"] = cell(folder, GREEN_FG, GREEN_BG)
                rows[(title, kind)] = cells
            for p, title, record, field, old, value, extra in changes:
                if p == page:
                    text = f"{old or BLANK}\n→ {value}" + (f"\n{extra}" if extra else "")
                    rows.setdefault((title, record), {})[field] = cell(text, BLUE_FG, BLUE_BG)
            if not rows:
                continue
            tbl = table(columns, stretch=(len(columns) - 1,))
            for (title, record), cells in rows.items():
                fresh = record in ("新曲目", "新版本")
                base = {"曲名": cell(f"{title}\n{record}", GREEN_FG, GREEN_BG, bold=True) if fresh else cell(title, bold=True)}
                if page != OVERVIEW:
                    base[columns[1]] = cell(record)
                add(tbl, [cells.get(c) or base.get(c) or "" for c in columns])
            QTimer.singleShot(30, tbl.resizeRowsToContents)
            count = sum(len(cells) if key[1] not in ("新曲目", "新版本") else 1 for key, cells in rows.items())
            tabs.addTab(tbl, f"{page}（{count}）")
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.addWidget(tabs, 1)
        legend = label(f"<span style='color:{GREEN_FG}'>■ 新增</span>　<span style='color:{BLUE_FG}'>■ 修改</span>　"
                       f"<span style='color:{RED_FG}'>■ 看不懂，沒有收</span>")
        lay.addWidget(row(legend, None, btn("開啟譜庫目錄"), btn("關閉", stage.close_dialog, primary=True)))
        stage.show_dialog("從譜庫目錄收進的內容", body, (1160, 600))

    toast = QFrame()
    toast.setObjectName("toast")
    toast.setStyleSheet(f"QFrame#toast {{ background: {BLUE_BG}; border: 1px solid {BLUE_FG}; border-radius: 8px; }}")
    lay = QVBoxLayout(toast)
    lay.addWidget(label(taken_text(data), BLUE_FG, wrap=True))
    lay.addWidget(row(None, btn("查看", view, name="view"), btn("關閉", stage.clear_bars)))
    stage.show_toast(toast)


# --- 畫面二：判斷不了的改動 --------------------------------------------------------


class Decisions:
    """目前選了什麼；選擇或填寫變了就通知畫面"""

    def __init__(self, items):
        self.items = items
        self.picks = {}
        self.values = {}
        self.listeners = []

    def pick(self, i, choice):
        """第 i 處選第 choice 個選擇；None 是先不處理"""
        if self.picks.get(i) != choice:
            self.picks[i] = choice
            self.changed()

    def changed(self):
        """通知畫面"""
        for listener in list(self.listeners):
            listener()

    def missing(self, i):
        """選了但還有欄位沒填"""
        choice = self.picks.get(i)
        return choice is not None and any(
            not self.values.get((i, choice, n), "").strip() for n in range(len(self.items[i]["options"][choice]["inputs"])))

    def chosen(self):
        """選好、填完的"""
        return [i for i in range(len(self.items)) if self.picks.get(i) is not None and not self.missing(i)]

    def state_text(self, i):
        """清單上的一句現況"""
        choice = self.picks.get(i)
        if choice is None:
            return "先不處理"
        return self.items[i]["options"][choice]["text"] + ("（還沒填）" if self.missing(i) else "")

    def inputs(self, i, choice):
        """這個選擇要填的欄位元件"""
        out = []
        for n, (name, hint) in enumerate(self.items[i]["options"][choice]["inputs"]):
            key = (i, choice, n)
            if isinstance(hint, str):
                field = QLineEdit(self.values.get(key, ""))
                field.setPlaceholderText(hint)

                def typed(text, key=key):
                    self.values[key] = text
                    self.changed()
                field.textChanged.connect(typed)
            else:
                field = QComboBox()
                field.addItems(hint)
                self.values.setdefault(key, hint[0])
                field.setCurrentText(self.values[key])

                def selected(text, key=key):
                    self.values[key] = text
                    self.changed()
                field.currentTextChanged.connect(selected)
            field.setMinimumWidth(200)
            out.append((name, field))
        return out


def compare_table(it):
    """並排比較的小表格；沒有要比的時為 None"""
    if not it["columns"]:
        return None
    tbl = table(list(it["columns"]), stretch=(len(it["columns"]) - 1,))
    for values in it["rows"]:
        add(tbl, [cell(v or BLANK, None if v else GRAY) for v in values])
    return fit(tbl)


def footer(stage, dec, done):
    """底部：選好幾處，加「先不處理」「套用」"""
    text = label("", GRAY)

    def update():
        ready, missing = len(dec.chosen()), sum(dec.missing(i) for i in range(len(dec.items)))
        rest = len(dec.items) - ready - missing
        text.setText(f"選好 {ready} 處" + (f"，{missing} 處還沒填完" if missing else "") + (f"，{rest} 處先不處理" if rest else ""))
        apply.setEnabled(bool(ready) and not missing)
    apply = btn("套用", lambda: done(dec), primary=True)
    dec.listeners.append(update)
    foot = row(text, None, btn("先不處理", stage.close_dialog), apply)
    update()
    return foot


def option_block(dec, i, buttons_layout, skip=True):
    """一處的選擇：單選鈕，選到要填的那個時展開欄位"""
    group = QButtonGroup(buttons_layout.parentWidget())
    options = dec.items[i]["options"]
    extras = []
    if skip:
        radio = QRadioButton("先不處理")
        radio.setChecked(dec.picks.get(i) is None)
        group.addButton(radio, 99)
        buttons_layout.addWidget(radio)
    for n, option in enumerate(options):
        radio = QRadioButton(option["text"])
        radio.setChecked(dec.picks.get(i) == n)
        if option["danger"]:
            radio.setStyleSheet(f"color: {RED_FG};")
        group.addButton(radio, n)
        fields = [w for name, field in dec.inputs(i, n) for w in (label(name, GRAY), field)]
        extra = row(*fields, None, margins=(28, 0, 0, 0)) if fields else None
        if option["note"]:
            extra = row(label(option["note"], AMBER_FG), None, margins=(28, 0, 0, 0))
        buttons_layout.addWidget(radio)
        if extra is not None:
            extra.setVisible(dec.picks.get(i) == n)
            buttons_layout.addWidget(extra)
            extras.append((n, extra))

    def toggled(n, on):
        if on:
            dec.pick(i, None if n == 99 else n)
            for m, extra in extras:
                extra.setVisible(m == n)
    group.idToggled.connect(toggled)
    return group


def decide_a(stage, data):
    """A：打開就跳出；依種類分段的卡片，全部攤開"""
    items = undecided(data)

    def open_dialog(items):
        dec = Decisions(items)
        blocks = []
        for kind in KINDS:
            of_kind = [i for i, it in enumerate(items) if it["kind"] == kind]
            if not of_kind:
                continue
            groups = {}
            head = [label(f"{kind}（{len(of_kind)}）", AMBER_FG, bold=True, size=15), None]
            if kind == K_GONE and len(of_kind) > 1:
                head.append(btn("全部放回", lambda groups=groups: [g.button(0).setChecked(True) for g in groups.values()]))
            blocks.append(row(*head, margins=(0, 8, 0, 0)))
            for i in of_kind:
                it = items[i]
                frame = card(AMBER_FG, row(label(it["title"], bold=True), label(it["page"], GRAY), None), label(it["why"], wrap=True))
                tbl = compare_table(it)
                if tbl is not None:
                    frame.layout().addWidget(tbl)
                choices = QWidget()
                lay = QVBoxLayout(choices)
                lay.setContentsMargins(0, 2, 0, 0)
                lay.setSpacing(3)
                groups[i] = option_block(dec, i, lay)
                frame.layout().addWidget(choices)
                blocks.append(frame)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.addWidget(scroller(*blocks), 1)
        lay.addWidget(footer(stage, dec, lambda d: applied(stage, d, open_dialog)))
        stage.show_dialog(f"譜庫目錄有 {len(items)} 處改動要由你決定", body, (900, 720 if len(items) > 1 else 390))
    open_dialog(items)


def decide_b(stage, data):
    """B：琥珀色提示列，按「處理…」才開；左邊清單、右邊一次看一處，選了自動跳下一處"""
    items = undecided(data)

    def open_dialog(items):
        dec = Decisions(items)
        names = QListWidget()
        names.setFixedWidth(330)
        names.setWordWrap(True)
        for it in items:
            QListWidgetItem("", names)
        right = QWidget()
        right_lay = QVBoxLayout(right)
        right_lay.setContentsMargins(16, 4, 4, 0)
        holder = {}

        def relabel():
            for i, it in enumerate(items):
                picked = dec.picks.get(i) is not None
                entry = names.item(i)
                entry.setText(f"{it['title']}\n{it['kind']}｜{dec.state_text(i)}")
                entry.setForeground(QColor(AMBER_FG if dec.missing(i) else GREEN_FG if picked else "#d8dae8"))

        def step():
            rest = [i for i in range(len(items)) if dec.picks.get(i) is None]
            later = [i for i in rest if i > names.currentRow()]
            if rest:
                names.setCurrentRow((later or rest)[0])

        def show(i):
            if i < 0:
                return
            if holder.get("page") is not None:
                holder["page"].hide()
                holder["page"].deleteLater()
            it = items[i]
            page = QWidget()
            lay = QVBoxLayout(page)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.addWidget(label(f"{it['page']}｜{it['kind']}", GRAY))
            lay.addWidget(label(it["title"], bold=True, size=20))
            lay.addWidget(label(it["why"], wrap=True))
            if it["columns"]:
                # 直向比較：一欄一列，不同的標色
                flip = it["columns"][0] == ""
                heads = ["欄"] + [r[0] for r in it["rows"]] if flip else list(it["columns"])
                tbl = table(heads, stretch=range(1, len(heads)) if flip else range(len(heads)))
                lines = [[c] + [r[n] for r in it["rows"]] for n, c in enumerate(it["columns"]) if n] if flip else it["rows"]
                for values in lines:
                    differs = flip and len(set(values[1:])) > 1
                    add(tbl, [cell(v or BLANK, AMBER_FG if differs and n else None if v else GRAY) for n, v in enumerate(values)])
                lay.addSpacing(6)
                lay.addWidget(fit(tbl))
            lay.addSpacing(10)
            for n, option in enumerate(it["options"]):
                fields = dec.inputs(i, n)
                on = dec.picks.get(i) == n
                button = btn(("✓ " if on else "") + option["text"])
                button.setStyleSheet("QPushButton { text-align: left; padding: 9px 14px; "
                                     + (f"border: 2px solid {GREEN_FG}; " if on else "")
                                     + (f"color: {RED_FG};" if option["danger"] else "") + " }")

                def choose(n=n, fields=fields):
                    dec.pick(i, None if dec.picks.get(i) == n else n)
                    show(i)
                    if dec.picks.get(i) is not None and not dec.items[i]["options"][n]["inputs"]:
                        QTimer.singleShot(250, step)
                button.clicked.connect(lambda _=False, choose=choose: choose())
                lay.addWidget(button)
                if option["note"]:
                    lay.addWidget(label(option["note"], AMBER_FG if option["danger"] else GRAY, wrap=True))
                if fields and on:
                    lay.addWidget(row(*(w for name, f in fields for w in (label(name, GRAY), f)), margins=(14, 0, 0, 0)))
                    lay.addWidget(row(None, btn("下一處", step)))
            lay.addStretch(1)
            holder["page"] = page
            area = right_lay
            area.addWidget(page)

        dec.listeners.append(relabel)
        relabel()
        names.currentRowChanged.connect(show)
        body = QWidget()
        lay = QVBoxLayout(body)
        gone = [i for i, it in enumerate(items) if it["kind"] == K_GONE]
        top = QWidget()
        top_lay = QHBoxLayout(top)
        top_lay.setContentsMargins(0, 0, 0, 0)
        left = QWidget()
        left_lay = QVBoxLayout(left)
        left_lay.setContentsMargins(0, 0, 0, 0)
        left_lay.addWidget(names, 1)
        if len(gone) > 1:
            def put_back():
                for i in gone:
                    dec.pick(i, 0)
                show(names.currentRow())
            left_lay.addWidget(btn(f"少的 {len(gone)} 列全部放回", put_back))
        if len(items) > 1:
            top_lay.addWidget(left)
        top_lay.addWidget(right, 1)
        lay.addWidget(top, 1)
        lay.addWidget(footer(stage, dec, lambda d: applied(stage, d, open_dialog)))
        stage.show_dialog("要由你決定的改動", body, (1000, 640) if len(items) > 1 else (640, 400))
        names.setCurrentRow(0)
        if len(items) == 1:
            show(0)
    decide_bar(stage, items, open_dialog)


def decide_c(stage, data):
    """C：跟收進的提示合成一條；一處一列的表格，在列上直接選（跟存檔衝突畫面同一個樣子）"""
    items = undecided(data)

    def open_dialog(items):
        dec = Decisions(items)
        tbl = table(["頁", "哪一筆", "怎麼了", "怎麼做", "要填的"], stretch=(2,))
        tbl.setWordWrap(True)
        combos = {}
        for i, it in enumerate(items):
            why = it["why"]
            if it["columns"]:
                if it["columns"][0]:
                    why += "\n" + "、".join(f"{c}「{v or '空白'}」" for c, v in zip(it["columns"], it["rows"][0]))
                else:
                    diffs = [(c, [r[n] for r in it["rows"]]) for n, c in enumerate(it["columns"]) if n]
                    why += "\n" + "、".join(f"{c} {'／'.join(v or '空白' for v in vs)}" for c, vs in diffs if len(set(vs)) > 1)
            r = add(tbl, [it["page"], cell(it["title"], bold=True), why, "", ""])
            combo = QComboBox()
            combo.addItems(["先不處理"] + [o["text"] for o in it["options"]])
            combo.setMinimumWidth(200)
            tbl.setCellWidget(r, 3, combo)
            combos[i] = combo

            def chosen(index, i=i, r=r):
                dec.pick(i, index - 1 if index else None)
                tbl.removeCellWidget(r, 4)
                if index:
                    option = items[i]["options"][index - 1]
                    parts = [f for _, f in dec.inputs(i, index - 1)]
                    for (name, _), f in zip(option["inputs"], parts):
                        if isinstance(f, QLineEdit):
                            f.setPlaceholderText(f"{name}，{f.placeholderText()}")
                    if option["note"]:
                        parts = [label(option["note"], AMBER_FG, wrap=True)]
                    if parts:
                        box = QWidget()
                        box_lay = QVBoxLayout(box)
                        box_lay.setContentsMargins(4, 2, 4, 2)
                        for part in parts:
                            box_lay.addWidget(part)
                        box.setMinimumWidth(280)
                        tbl.setCellWidget(r, 4, box)
                QTimer.singleShot(30, tbl.resizeRowsToContents)
            combo.currentIndexChanged.connect(chosen)
        tbl.setColumnWidth(4, 290)
        tbl.horizontalHeader().setSectionResizeMode(4, QHeaderView.Fixed)
        tbl.setColumnWidth(4, 290)
        body = QWidget()
        lay = QVBoxLayout(body)
        gone = [i for i, it in enumerate(items) if it["kind"] == K_GONE]
        if len(gone) > 1:
            lay.addWidget(row(None, btn(f"少的 {len(gone)} 列全部放回", lambda: [combos[i].setCurrentIndex(1) for i in gone])))
        lay.addWidget(tbl, 1)
        lay.addWidget(footer(stage, dec, lambda d: applied(stage, d, open_dialog)))
        stage.show_dialog("要由你決定的改動", body, (1160, 660) if len(items) > 1 else (1000, 240))
        QTimer.singleShot(30, tbl.resizeRowsToContents)
    note = bar(f"{taken_text('all')}另有 {len(items)} 處要由你決定。", (AMBER_FG, AMBER_BG),
               btn("查看", lambda: open_taken_table(stage, "all")), btn("處理…", lambda: open_dialog(items), name="view"), btn("關閉", lambda: stage.drop_bar(note)))
    stage.add_bar(note)


def decide_bar(stage, items, open_dialog):
    """琥珀色提示列：還有幾處要由你決定"""
    note = bar(f"譜庫目錄有 {len(items)} 處改動要由你決定。", (AMBER_FG, AMBER_BG),
               btn("處理…", lambda: open_dialog(items), name="view"), btn("之後再說", lambda: stage.drop_bar(note)))
    stage.add_bar(note)


def applied(stage, dec, open_dialog):
    """按了「套用」：關掉對話框，頂端寫出結果（原型列出選了什麼，方便核對）"""
    chosen = dec.chosen()
    stage.close_dialog()
    stage.clear_bars()
    text = "；".join(f"{dec.items[i]['title']}：{dec.state_text(i)}" for i in chosen[:4]) + ("…" if len(chosen) > 4 else "")
    done = bar(f"已處理 {len(chosen)} 處。（原型：{text}）", (BLUE_FG, BLUE_BG), btn("關閉", lambda: stage.drop_bar(done)))
    stage.add_bar(done)
    rest = [it for i, it in enumerate(dec.items) if i not in chosen]
    if rest:
        decide_bar(stage, rest, open_dialog)


# --- 真的視窗與假譜庫 -----------------------------------------------------------


def catalog_window():
    """真的譜庫視窗，接有十幾首曲目的假 Google"""
    case = CatalogWindowTestCase()
    case.setUp()
    google = case.google
    composers = {}
    data = [
        ("花好月圓", "黃貽鈞", "彭修文", "合奏", "4", ["曲笛", "琵琶", "二胡 I", "二胡 II", "中胡"]),
        ("彩雲追月", "任光", "彭修文", "合奏", "3", ["梆笛", "揚琴", "柳琴", "二胡 I", "大提琴"]),
        ("瑤族舞曲", "劉鐵山", "彭修文", "合奏", "4", ["曲笛", "笙", "中阮", "高胡", "二胡 I", "中胡"]),
        ("十面埋伏", "", "", "琵琶獨奏", "5", ["琵琶"]),
        ("茉莉花", "", "", "合奏", "3", ["曲笛", "二胡 I", "古箏"]),
        ("將軍令", "", "", "合奏", "3", ["高音嗩吶", "排鼓", "二胡 I"]),
        ("步步高", "呂文成", "", "合奏", "3", ["高胡", "揚琴", "二胡 I"]),
        ("金蛇狂舞", "聶耳", "", "合奏", "2", ["梆笛", "高音嗩吶", "二胡 I"]),
        ("漁舟唱晚", "", "", "古箏獨奏", "", ["古箏"]),
        ("展覽會之畫", "穆索斯基", "", "鋼琴獨奏", "5", []),
        ("展覽會之畫", "穆索斯基", "拉威爾", "管弦樂", "5", []),
    ]
    for n, (title, composer, arranger, genre, level, voices) in enumerate(data, 2):
        if composer and composer not in composers:
            composers[composer] = f"c{len(composers) + 1}"
            add_row(google, SHEET_COMPOSERS, id=composers[composer], name=composer)
        add_row(google, SHEET_PIECES, id=f"p{n}", composer_id=composers.get(composer, ""), title=title, genre=genre,
                difficulty_level=level, arranger=arranger, active_edition_id=f"e{n}")
        add_row(google, SHEET_EDITIONS, id=f"e{n}", piece_id=f"p{n}")
        for order, voice in enumerate(voices):
            add_row(google, SHEET_PARTS, id=f"pt{n}-{order}", edition_id=f"e{n}", instrument_name=voice,
                    sort_order=str(order), headcount_min="6" if "二胡" in voice else "2",
                    headcount_max="8" if "二胡" in voice else "")
    add_row(google, SHEET_PERFORMANCES, id="pf1", piece_id="p1", performance_date="2026-12-11", status="performed")
    return case, case.open_window()


def main_window():
    """真的主視窗，開著一個連到譜庫的專案"""
    case = WriteBackWindowTestCase()
    case.setUp()
    project = case.window.project
    project.add_files(case.create_files("二胡I.pdf", "琵琶.pdf"), case.group)
    for name in ("花好月圓", "瑤族舞曲"):
        group = project.add_group(name, "總譜")
        project.add_files(case.create_files(f"{name}_曲笛.pdf", f"{name}_琵琶.pdf", f"{name}_二胡.pdf"), group)
    return case, case.window


# --- 切換列 -------------------------------------------------------------------

SCREENS = [
    ("notice", "收進後的提示與「查看」", [
        ("A", "提示列，「查看」開對照表", view_a),
        ("B", "提示列就地展開，依曲目分段", view_b),
        ("C", "右上角浮動提示，「查看」照試算表的樣子", view_c)]),
    ("decide", "判斷不了的改動", [
        ("A", "打開就跳出，全部攤開的卡片", decide_a),
        ("B", "提示列按「處理…」，一次看一處", decide_b),
        ("C", "跟收進合成一條提示，一處一列的表格", decide_c)]),
]
HOSTS = [("catalog", "譜庫視窗"), ("main", "主視窗（打開專案時）")]
DATA = {"notice": [("all", "每種都有"), ("one", "只有一處"), ("many", "很多（67 處修改）")],
        "decide": [("all", "每種都有（14 處）"), ("one", "只有一處"), ("many", "手滑刪了 12 列")]}


class Host(QMainWindow):
    """上面是舞台，底部是黃色切換列"""

    def __init__(self, windows):
        super().__init__()
        holder = QWidget()
        lay = QVBoxLayout(holder)
        lay.setContentsMargins(0, 0, 0, 6)
        self.stage = Stage(windows)
        lay.addWidget(self.stage, 1)
        self.setCentralWidget(holder)
        strip = QFrame()
        strip.setObjectName("proto")
        strip.setStyleSheet(
            "QFrame#proto { background: #f5c518; border-radius: 14px; } QFrame#proto QLabel { color: #111; font-weight: bold; }"
            "QFrame#proto QPushButton { background: #111; color: #f5c518; border: none; font-weight: bold; }"
            "QFrame#proto QComboBox { background: #fff7cc; color: #111; }")
        bar_lay = QHBoxLayout(strip)
        bar_lay.setContentsMargins(14, 5, 14, 5)
        self.screen, self.host, self.data = QComboBox(), QComboBox(), QComboBox()
        self.screen.addItems([s[1] for s in SCREENS])
        self.host.addItems([h[1] for h in HOSTS])
        self.name = QLabel()
        bar_lay.addWidget(QLabel("原型"))
        bar_lay.addWidget(self.screen)
        bar_lay.addWidget(btn("←", lambda: self.step(-1)))
        bar_lay.addWidget(self.name, 1)
        bar_lay.addWidget(btn("→", lambda: self.step(1)))
        bar_lay.addWidget(self.host)
        bar_lay.addWidget(self.data)
        bar_lay.addWidget(btn("重來", self.render))
        lay.addWidget(row(strip, margins=(12, 0, 12, 0)))
        strip.parentWidget().layout().setStretch(0, 1)
        self._variant = 0
        self.screen.currentIndexChanged.connect(self._screen_changed)
        self.host.currentIndexChanged.connect(lambda _: self.render())
        self.data.currentIndexChanged.connect(lambda _: self.render())
        self._fill_data()

    def _fill_data(self):
        """資料的多寡依畫面而不同"""
        self.data.blockSignals(True)
        self.data.clear()
        self.data.addItems([d[1] for d in DATA[SCREENS[self.screen.currentIndex()][0]]])
        self.data.blockSignals(False)

    def _screen_changed(self, _index):
        """換畫面：從變體 A 開始"""
        self._variant = 0
        self._fill_data()
        self.render()

    def go(self, screen, variant, host, data):
        """直接到某個畫面、變體、視窗與資料"""
        self.screen.setCurrentIndex([s[0] for s in SCREENS].index(screen))
        variants = SCREENS[self.screen.currentIndex()][2]
        self._variant = [v[0] for v in variants].index(variant)
        self.host.setCurrentIndex([h[0] for h in HOSTS].index(host))
        self.data.setCurrentIndex([d[0] for d in DATA[screen]].index(data))
        self.render()

    def step(self, delta):
        """換變體"""
        self._variant = (self._variant + delta) % len(SCREENS[self.screen.currentIndex()][2])
        self.render()

    def render(self):
        """重畫目前的變體"""
        key, title, variants = SCREENS[self.screen.currentIndex()]
        letter, name, build = variants[self._variant]
        self.name.setText(f"{letter}　{name}")
        self.setWindowTitle(f"PROTOTYPE #176 — {title} {letter}")
        self.stage.reset(HOSTS[self.host.currentIndex()][0])
        build(self.stage, DATA[key][self.data.currentIndex()][0])


class ArrowKeys(QObject):
    """左右鍵換變體；焦點在輸入框、表格、選單、單選鈕時不攔"""

    def __init__(self, host):
        super().__init__()
        self._host = host

    def eventFilter(self, obj, event):
        if event.type() != QEvent.KeyPress or event.key() not in (Qt.Key_Left, Qt.Key_Right) or event.modifiers():
            return False
        focus = QApplication.focusWidget()
        if isinstance(focus, (QLineEdit, QAbstractSpinBox, QTextEdit, QAbstractItemView, QComboBox, QRadioButton)):
            return False
        self._host.step(-1 if event.key() == Qt.Key_Left else 1)
        return True


def shoot(app, host, folder):
    """每個變體的每種資料各截圖：先截提示，再按開"""
    os.makedirs(folder, exist_ok=True)

    def settle():
        for _ in range(8):
            app.processEvents()

    for screen, _, variants in SCREENS:
        for letter, _, _ in variants:
            for data, _ in DATA[screen]:
                for where_, _ in HOSTS if data == "all" else HOSTS[:1]:
                    host.go(screen, letter, where_, data)
                    settle()
                    name = f"{screen}-{letter}-{data}-{where_}"
                    host.grab().save(os.path.join(folder, f"{name}.png"))
                    opener = host.stage.findChild(QPushButton, "view")
                    if opener is not None:
                        opener.click()
                        settle()
                        host.grab().save(os.path.join(folder, f"{name}-open.png"))


def main():
    """開啟原型"""
    parser = argparse.ArgumentParser(description="收進後的提示、查看與判斷不了的改動的原型")
    parser.add_argument("--screen", default="notice", choices=[s[0] for s in SCREENS])
    parser.add_argument("--variant", default="A", choices=["A", "B", "C"])
    parser.add_argument("--host", default="catalog", choices=[h[0] for h in HOSTS])
    parser.add_argument("--data", default="all", choices=["all", "one", "many"])
    parser.add_argument("--shots", help="截圖存到這個資料夾後結束")
    args = parser.parse_args()
    app = QApplication(sys.argv[:1])
    from main import _apply_dark_theme
    # 不用 main._AppStyle：它覆寫的 pixelMetric 在這版 PySide6 會崩潰（見 #60），原型用不到
    app.setStyle(QStyleFactory.create("Fusion"))
    _apply_dark_theme(app)
    cases = {"catalog": catalog_window(), "main": main_window()}
    host = Host({key: window for key, (_, window) in cases.items()})
    host.resize(1400, 900)
    host.show()
    host.go(args.screen, args.variant, args.host, args.data)
    if args.shots:
        shoot(app, host, args.shots)
        os._exit(0)
    keys = ArrowKeys(host)
    app.installEventFilter(keys)
    app.exec()
    os._exit(0)  # 收掉測試骨架與 Qt 物件時會崩潰，直接結束


if __name__ == "__main__":
    main()
