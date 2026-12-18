# -*- coding: utf-8 -*-
"""
PROTOTYPE（拋棄式，只留在 prototype/catalog-screens 分支，不進 develop）

回答「原型：曲目清單、新建版本畫面、整理譜庫對照表」（#160，案卷 #149）：
譜庫視窗左側改成曲目清單、新建第二個版本時怎麼要名稱、整理譜庫的「現在、整理後」對照表要長什麼樣子。
三個畫面，各有三個結構不同的變體；資料全是假的，按鈕不連 Drive、不寫入任何地方。

    python src/ui/prototype_catalog.py
    python src/ui/prototype_catalog.py --screen=edition --variant=B
    python src/ui/prototype_catalog.py --shots=<資料夾>    # 每個變體截一張圖後結束

底部黃色切換列：左邊選畫面，箭頭（或鍵盤左右鍵，焦點不在表格或輸入框時）換變體。
畫面裡的黃色控制項是原型用的模擬控制（例如「模擬：原本的版本已有名稱」），不屬於被評估的設計。
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFontDatabase
from PySide6.QtWidgets import (
    QAbstractItemView, QAbstractSpinBox, QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QFormLayout,
    QFrame, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow,
    QMenuBar, QPushButton, QRadioButton, QScrollArea, QSplitter, QStackedWidget, QStyleFactory, QTabWidget,
    QTableWidget, QTableWidgetItem, QTextEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

# --- 顏色（配合主程式的深色主題）--------------------------------------------

AMBER_BG, AMBER_FG = "#5b4613", "#f2c14e"     # 要確認、還沒登記
GRAY = "#7a7f93"                               # 不動、說明
GREEN_BG, GREEN_FG = "#1d4a2f", "#7ddc9a"      # 新建、搬進來
RED_BG, RED_FG = "#5a2129", "#ff8a8a"          # 必填沒填、錯誤
BLUE_BG, BLUE_FG = "#253c63", "#8fb8ff"        # 改名、搬移
PROTO = "background: #f5c518; color: #111; font-weight: bold; border: none; border-radius: 4px; padding: 4px 10px;"

# --- 假資料：曲目 ---------------------------------------------------------------

FULL = ("梆笛 曲笛*2 高音笙 中音笙 高音嗩吶 中音嗩吶 揚琴 柳琴 琵琶*2 中阮*2 大阮 古箏 打擊*3 "
        "高胡*3 二胡I*5 二胡II*5 中胡*4 大提琴*4 低音提琴*2")
FULL_BIG = FULL + " 定音鼓 排鼓"
CONCERTO = "二胡獨奏 " + FULL_BIG
ORCH = ("長笛*3 雙簧管*3 單簧管*3 低音管*3 法國號*4 小號*3 長號*3 低音號 定音鼓 打擊*4 豎琴*2 鋼片琴 "
        "小提琴I*8 小提琴II*7 中提琴*6 大提琴*5 低音提琴*4")
SIZHU = "簫 曲笛 笙 琵琶 揚琴 古箏 中阮 大阮 高胡 二胡I*3 二胡II*3 中胡*2 大提琴*2 低音提琴"
SMALL = "曲笛 笙 揚琴 琵琶 中阮 二胡I*3 二胡II*3 中胡 大提琴"
NO_HUQIN = "梆笛 曲笛*2 高音笙 中音笙 高音嗩吶 中音嗩吶 揚琴 柳琴 琵琶*2 中阮*2 大阮 古箏 打擊*4 定音鼓"

PIECES = [
    dict(title="花好月圓", composer="黃貽鈞", arranger="彭修文", genre="民樂合奏", dur="5", diff="中",
         last="112-2 春季公演", instr=FULL, editions=1),
    dict(title="展覽會之畫", composer="穆索斯基", arranger="", genre="鋼琴曲", dur="35", diff="",
         last="", instr="鋼琴", editions=1),
    dict(title="展覽會之畫", composer="穆索斯基", arranger="拉威爾", genre="管弦樂", dur="35", diff="難",
         last="", instr=ORCH, editions=2),
    dict(title="展覽會之畫", composer="穆索斯基", arranger="彭修文", genre="民樂合奏", dur="32", diff="難",
         last="111-1 秋季公演", instr=FULL_BIG, editions=1),
    dict(title="長城隨想", composer="劉文金", arranger="", genre="二胡協奏曲", dur="36", diff="難",
         last="113-1 秋季公演", instr=CONCERTO, editions=1),
    dict(title="春江花月夜", composer="古曲", arranger="秦鵬章", genre="絲竹", dur="8", diff="易",
         last="112-1 秋季公演", instr=SIZHU, editions=1),
    dict(title="茉莉花", composer="江蘇民歌", arranger="不詳", genre="民歌", dur="3", diff="易",
         last="113-1 迎新", instr=FULL, editions=1),
    dict(title="茉莉花", composer="江蘇民歌", arranger="不詳", distinction="簡易版", genre="民歌", dur="3",
         diff="易", last="", instr=SMALL, editions=1),
    dict(title="豫北敘事曲", composer="劉文金", arranger="", genre="二胡曲", dur="9", diff="中",
         last="110-2 春季公演", instr=CONCERTO, editions=1),
    dict(title="瑤族舞曲", composer="劉鐵山、茅沅", arranger="彭修文", genre="民樂合奏", dur="7", diff="中",
         last="113-1 秋季公演", instr=FULL, editions=1),
    dict(title="將軍令", composer="古曲", arranger="彭修文", genre="民樂合奏", dur="6", diff="中", last="",
         instr=NO_HUQIN, editions=1),
    dict(title="喜洋洋", composer="劉明源", arranger="", genre="民樂合奏", dur="4", diff="易",
         last="112-2 春季公演", instr=FULL, editions=1),
    dict(title="秦·兵馬俑幻想曲", composer="彭修文", arranger="", genre="民樂合奏", dur="18", diff="難", last="",
         instr=FULL_BIG, editions=1),
    dict(title="金蛇狂舞", composer="聶耳", arranger="彭修文", genre="民樂合奏", dur="3", diff="易",
         last="111-2 春季公演", instr=FULL, editions=1),
    dict(title="月兒高", composer="古曲", arranger="彭修文", genre="民樂合奏", dur="10", diff="中", last="",
         instr=FULL, editions=1),
]

# 「樂譜」裡還沒登記的資料夾
UNREGISTERED = [
    dict(name="江河水", files=["江河水_總譜.pdf", "江河水_二胡獨奏.pdf", "江河水_揚琴.pdf", "江河水_中阮.pdf"]),
    dict(name="將軍令 舊版", files=["將軍令_總譜.pdf", "將軍令_梆笛.pdf", "將軍令_嗩吶.pdf"]),
    dict(name="113-1 迎新 練習譜", files=["音階練習.pdf", "茉莉花_簡譜.pdf"]),
]


def voices(instr):
    out = []
    for tok in instr.split():
        name, _, n = tok.partition("*")
        out.append((name, int(n) if n else 1))
    return out


def section_of(voice):
    if any(k in voice for k in ("打擊", "定音鼓", "排鼓", "鑼", "鈸")):
        return "打"
    if any(k in voice for k in ("揚琴", "柳琴", "琵琶", "阮", "箏", "三弦", "豎琴", "鋼片琴", "鋼琴")):
        return "彈"
    if any(k in voice for k in ("胡", "提琴")):
        return "拉"
    return "吹"


def instr_flat(instr):
    return "、".join(f"{v}×{n}" if n > 1 else v for v, n in voices(instr))


def instr_grouped(instr):
    groups = {}
    for v, n in voices(instr):
        groups.setdefault(section_of(v), []).append(f"{v}×{n}" if n > 1 else v)
    return "　".join(f"{s}｜{' '.join(groups[s])}" for s in ("吹", "彈", "打", "拉") if s in groups)


def instr_total(instr):
    vs = voices(instr)
    return f"{len(vs)} 聲部・{sum(n for _, n in vs)} 人"


def same_title(p):
    return sum(1 for q in PIECES if q["title"] == p["title"]) > 1


def suffix(p):
    """區別用的括號內容：編曲者，沒有就作曲家，再加區別"""
    if p.get("distinction"):
        return p["distinction"]
    if p["arranger"] and p["arranger"] != "不詳":
        return f"{p['arranger']} 編曲"
    return p["composer"]


def piece_label(p):
    """曲目的顯示：只有一首叫這個名稱時只寫曲名"""
    return f"{p['title']}（{suffix(p)}）" if same_title(p) else p["title"]


def folder_name(p):
    return f"{p['title']}（{suffix(p)}）"


def matches(p, q):
    q = q.strip()
    if not q:
        return True
    return any(q in (p.get(k) or "") for k in ("title", "composer", "arranger", "distinction"))


# --- 小工具 -----------------------------------------------------------------


def label(text, bold=False, color=None, size=None, wrap=False, italic=False, bg=None):
    w = QLabel(text)
    css = []
    if bold:
        css.append("font-weight: bold;")
    if color:
        css.append(f"color: {color};")
    if size:
        css.append(f"font-size: {size}px;")
    if italic:
        css.append("font-style: italic;")
    if bg:
        css.append(f"background: {bg}; padding: 3px 8px; border-radius: 4px;")
    w.setStyleSheet(" ".join(css))
    w.setWordWrap(wrap)
    return w


def line(text="", width=None, placeholder=None):
    w = QLineEdit(text)
    if width:
        w.setFixedWidth(width)
    if placeholder:
        w.setPlaceholderText(placeholder)
    return w


def btn(text, danger=False, primary=False, slot=None, proto=False, small=False):
    w = QPushButton(text)
    if danger:
        w.setStyleSheet("background-color: #c0392b; color: white;")
    if primary:
        w.setStyleSheet("QPushButton { background-color: #4338CA; color: #eef2ff; font-weight: bold; }"
                        "QPushButton:disabled { background-color: #2e3040; color: #6e7282; }")
    if proto:
        w.setStyleSheet(PROTO)
    if small:
        w.setStyleSheet(w.styleSheet() + "padding: 2px 8px; min-height: 16px;")
    if slot:
        w.clicked.connect(slot)
    return w


def combo(items, index=0):
    w = QComboBox()
    w.addItems(items)
    w.setCurrentIndex(index)
    return w


def hbox(*items, margins=None):
    lay = QHBoxLayout()
    if margins is not None:
        lay.setContentsMargins(*margins)
    for w in items:
        if w is None:
            lay.addStretch()
        elif isinstance(w, str):
            lay.addWidget(QLabel(w))
        elif isinstance(w, QHBoxLayout):
            lay.addLayout(w)
        else:
            grow = isinstance(w, QLineEdit) and w.maximumWidth() > 10000
            lay.addWidget(w, 1 if grow else 0)
    return lay


GROWERS = (QTableWidget, QTreeWidget, QScrollArea, QSplitter, QStackedWidget, QTextEdit, QTabWidget, QListWidget)


def vbox_widget(*items, margins=(0, 0, 0, 0), spacing=6):
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(*margins)
    v.setSpacing(spacing)
    for it in items:
        if it is None:
            v.addStretch()
        elif isinstance(it, QHBoxLayout):
            v.addLayout(it)
        elif isinstance(it, str):
            v.addWidget(label(it, wrap=True))
        else:
            v.addWidget(it, 1 if isinstance(it, GROWERS) else 0)
    return w


def cell(text, fg=None, bold=False, tip=None, editable=False):
    it = QTableWidgetItem(str(text))
    if not editable:
        it.setFlags(it.flags() & ~Qt.ItemIsEditable)
    if fg:
        it.setForeground(QColor(fg))
    if bold:
        f = it.font()
        f.setBold(True)
        it.setFont(f)
    if tip:
        it.setToolTip(tip)
    return it


def table(headers, rows, stretch=None):
    tbl = QTableWidget(len(rows), len(headers))
    tbl.setHorizontalHeaderLabels(headers)
    tbl.verticalHeader().setVisible(False)
    tbl.verticalHeader().setDefaultSectionSize(30)
    for r, row in enumerate(rows):
        for c, v in enumerate(row):
            if v is None:
                continue
            if isinstance(v, QWidget):
                tbl.setCellWidget(r, c, v)
            else:
                tbl.setItem(r, c, v if isinstance(v, QTableWidgetItem) else cell(v))
    hdr = tbl.horizontalHeader()
    for c in range(len(headers)):
        hdr.setSectionResizeMode(c, QHeaderView.ResizeToContents)
    if stretch is not None:
        hdr.setSectionResizeMode(stretch, QHeaderView.Stretch)
    return tbl


def tree(headers):
    tw = QTreeWidget()
    tw.setHeaderLabels(headers)
    tw.setUniformRowHeights(False)
    tw.header().setSectionResizeMode(QHeaderView.ResizeToContents)
    tw.header().setStretchLastSection(True)
    return tw


def titem(parent, texts, fg=None, bold=False):
    it = QTreeWidgetItem(parent, [str(x) for x in texts])
    for c in range(len(texts)):
        if fg:
            it.setForeground(c, QColor(fg))
        if bold:
            f = it.font(c)
            f.setBold(True)
            it.setFont(c, f)
    return it


def put(tw, it, col, w):
    """把元件放進樹狀表的一格，列高跟著元件"""
    it.setSizeHint(col, QSize(-1, max(34, w.sizeHint().height() + 4)))
    tw.setItemWidget(it, col, w)


def banner(text, buttons=(), color=AMBER_FG, bg=AMBER_BG):
    frame = QFrame()
    frame.setObjectName("banner")
    frame.setStyleSheet(f"QFrame#banner {{ background: {bg}; border-radius: 5px; }}")
    lay = QHBoxLayout(frame)
    lay.setContentsMargins(10, 6, 10, 6)
    lay.addWidget(label(text, color=color, wrap=True), 1)
    for b in buttons:
        lay.addWidget(b)
    return frame


def scroll(widget):
    sa = QScrollArea()
    sa.setWidgetResizable(True)
    sa.setFrameShape(QFrame.NoFrame)
    sa.setWidget(widget)
    return sa


def framed(title, body, width=None, caption=None):
    """模擬一個視窗或對話框：標題列加內容"""
    frame = QFrame()
    frame.setObjectName("dlg")
    frame.setStyleSheet("QFrame#dlg { background: #16171e; border: 1px solid #4a4c63; border-radius: 8px; }")
    if width:
        frame.setFixedWidth(width)
    v = QVBoxLayout(frame)
    v.setContentsMargins(14, 10, 14, 12)
    if caption:
        v.addWidget(label(caption, color=GRAY, size=12))
    v.addWidget(label(title, bold=True, size=16))
    v.addWidget(body, 1)
    return frame


def menu_bar(*names):
    mb = QMenuBar()
    for name in names:
        mb.addMenu(name)
    return mb


def proto_check(text, slot, checked=False):
    b = btn(text, proto=True)
    b.setCheckable(True)
    b.setChecked(checked)
    b.toggled.connect(slot)
    return b


def required(w, ok):
    """必填欄位沒填時紅框"""
    w.setStyleSheet("" if ok else f"QLineEdit {{ border: 1px solid {RED_FG}; }}")


# ============================================================================
# 畫面一：譜庫視窗的曲目清單
# ============================================================================


def catalog_toolbar(search=None):
    items = [btn("新增曲目"), btn("重新整理"), btn("聲部組對照"), btn("發譜紀錄"), label("｜", color=GRAY),
             btn("整理譜庫"), btn("批次登記舊譜")]
    if search is not None:
        items += [label("｜", color=GRAY), search]
    return hbox(*items, None)


def piece_detail(p):
    """右側：曲目的頁籤（只做「曲目資訊」，看得出加了編曲者與區別）"""
    tabs = QTabWidget()
    form_w = QWidget()
    form = QFormLayout(form_w)
    form.addRow("曲名：", line(p["title"]))
    form.addRow("作曲家：", combo([p["composer"]]))
    form.addRow("編曲者：", line(p["arranger"], placeholder="原創作品留空；不知道時填「不詳」"))
    dist = line(p.get("distinction", ""), placeholder="同名又分不出來時填一句區別，例如「簡易版」")
    form.addRow("區別：", dist)
    form.addRow("曲種：", line(p["genre"]))
    instr = label(instr_flat(p["instr"]), wrap=True, color="#c9cbe0")
    form.addRow("編制：", instr)
    form.addRow("", label("編制在「編制與分譜」頁籤改", color=GRAY, size=12))
    form.addRow("時長（分鐘）：", line(p["dur"], width=80))
    form.addRow("難度：", line(p["diff"], width=80))
    form.addRow("上次演出：", label(p["last"] or "（沒有紀錄）", color=GRAY if not p["last"] else None))
    form.addRow("", hbox(btn("儲存"), btn("刪除曲目", danger=True), None))
    tabs.addTab(form_w, "曲目資訊")
    for name in ("編制與分譜", "演出紀錄", "樂章管理", "版本管理"):
        tabs.addTab(label(f"（{name}）", color=GRAY), name)
    head = label(piece_label(p), bold=True, size=16)
    return vbox_widget(head, tabs, margins=(4, 4, 4, 4))


def folder_detail(f):
    """右側：還沒登記的資料夾，標記為曲目"""
    box = QGroupBox("標記為曲目")
    form = QFormLayout(box)
    form.addRow("曲名：", line(f["name"]))
    form.addRow("作曲家：", combo([""]))
    form.addRow("編曲者：", line(placeholder="原創作品留空；不知道時填「不詳」"))
    form.addRow("", label("沿用這個資料夾，不另外建；譜庫目錄多一首曲目。", color=GRAY, size=12, wrap=True))
    form.addRow("", hbox(btn("標記為曲目", primary=True), None))
    files = table(["資料夾內的檔案"], [[n] for n in f["files"]], stretch=0)
    files.setMaximumHeight(30 + 30 * len(f["files"]) + 4)
    head = label(f"樂譜 › {f['name']}", bold=True, size=16)
    sub = label("還沒登記：這個資料夾在「樂譜」裡，譜庫目錄沒有它", color=AMBER_FG)
    return vbox_widget(head, sub, box, files, None, margins=(4, 4, 4, 4))


class CatalogWindowBase(QWidget):
    """譜庫視窗外框；左側清單由各變體決定，右側顯示選到的曲目或資料夾"""

    def __init__(self):
        super().__init__()
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        v.addWidget(menu_bar("檔案", "編輯", "說明"))
        body = QWidget()
        self.body = QVBoxLayout(body)
        self.body.setContentsMargins(6, 6, 6, 6)
        v.addWidget(body, 1)
        self.detail = QStackedWidget()
        self.detail.addWidget(label("從左側選擇曲目", color=GRAY))
        self.status = label("", color=GRAY)

    def show_piece(self, p):
        self._swap(piece_detail(p))

    def show_folder(self, f):
        self._swap(folder_detail(f))

    def _swap(self, w):
        while self.detail.count() > 1:
            old = self.detail.widget(1)
            self.detail.removeWidget(old)
            old.deleteLater()
        self.detail.addWidget(w)
        self.detail.setCurrentIndex(1)

    def search_box(self, width=260):
        s = line(placeholder="搜尋曲名、作曲家、編曲者")
        s.setFixedWidth(width)
        s.setClearButtonEnabled(True)
        return s

    def stats(self, shown):
        self.status.setText(f"曲目 {shown}/{len(PIECES)} 首　｜　「樂譜」裡還沒登記的資料夾 {len(UNREGISTERED)} 個")


class ListA(CatalogWindowBase):
    """A：四欄表格（曲名、作曲、編曲、編制），還沒登記的資料夾在清單下方另一區"""

    def __init__(self):
        super().__init__()
        self.search = self.search_box()
        self.search.textChanged.connect(self.refilter)
        self.body.addLayout(catalog_toolbar(self.search))
        split = QSplitter(Qt.Horizontal)
        self.tbl = table(["曲名", "作曲", "編曲", "編制"], [], stretch=3)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl.setWordWrap(False)
        self.tbl.currentCellChanged.connect(lambda r, *_: self._pick(r))
        self.unreg = QListWidget()
        for f in UNREGISTERED:
            QListWidgetItem(f"{f['name']}", self.unreg)
        self.unreg.setMaximumHeight(110)
        self.unreg.currentRowChanged.connect(lambda r: r >= 0 and self.show_folder(UNREGISTERED[r]))
        unreg_head = hbox(label(f"「樂譜」裡還沒登記的資料夾（{len(UNREGISTERED)}）", color=AMBER_FG, bold=True), None)
        left = vbox_widget(self.tbl, unreg_head, self.unreg)
        left.setMinimumWidth(620)
        split.addWidget(left)
        split.addWidget(self.detail)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        self.body.addWidget(split, 1)
        self.body.addWidget(self.status)
        self.rows = []
        self.refilter()
        self.tbl.selectRow(2)

    def refilter(self):
        q = self.search.text()
        self.rows = [p for p in PIECES if matches(p, q)]
        self.tbl.setRowCount(len(self.rows))
        for r, p in enumerate(self.rows):
            self.tbl.setItem(r, 0, cell(piece_label(p), bold=True))
            self.tbl.setItem(r, 1, cell(p["composer"]))
            self.tbl.setItem(r, 2, cell(p["arranger"] or "—", fg=GRAY if not p["arranger"] else None))
            self.tbl.setItem(r, 3, cell(instr_flat(p["instr"]), tip=instr_grouped(p["instr"])))
        self.stats(len(self.rows))

    def _pick(self, r):
        if 0 <= r < len(self.rows):
            self.unreg.clearSelection()
            self.show_piece(self.rows[r])


class PieceRow(QWidget):
    """B 的一列：曲名一行、作曲編曲一行、分組的編制一行"""

    def __init__(self, p):
        super().__init__()
        v = QVBoxLayout(self)
        v.setContentsMargins(8, 5, 8, 6)
        v.setSpacing(1)
        top = hbox(label(piece_label(p), bold=True), None, label(instr_total(p["instr"]), color=GRAY, size=12))
        v.addLayout(top)
        who = f"作曲 {p['composer']}" + (f"・編曲 {p['arranger']}" if p["arranger"] else "")
        if p["editions"] > 1:
            who += f"・{p['editions']} 個版本"
        v.addWidget(label(who, color="#b6b9cf", size=12))
        inst = label(instr_grouped(p["instr"]), color=GRAY, size=12, wrap=True)
        v.addWidget(inst)


class ListB(CatalogWindowBase):
    """B：兩行清單，「曲目」與「還沒登記」分兩頁；編制依吹、彈、打、拉分組"""

    def __init__(self):
        super().__init__()
        self.body.addLayout(catalog_toolbar())
        split = QSplitter(Qt.Horizontal)
        self.search = self.search_box(420)
        self.search.textChanged.connect(self.refilter)
        self.list = QListWidget()
        self.list.setSpacing(1)
        self.list.currentRowChanged.connect(self._pick)
        self.unreg = QListWidget()
        for f in UNREGISTERED:
            it = QListWidgetItem(f"{f['name']}\n{len(f['files'])} 份 PDF", self.unreg)
            it.setSizeHint(QSize(300, 48))
        self.unreg.currentRowChanged.connect(lambda r: r >= 0 and self.show_folder(UNREGISTERED[r]))
        unreg_page = vbox_widget(
            label("這些資料夾在「樂譜」裡，譜庫目錄沒有它們。選一個，在右邊標記為曲目。", color=GRAY, size=12, wrap=True),
            self.unreg, margins=(4, 6, 4, 4))
        self.tabs = QTabWidget()
        self.tabs.addTab(vbox_widget(self.search, self.list, margins=(4, 6, 4, 4)), f"曲目（{len(PIECES)}）")
        self.tabs.addTab(unreg_page, f"還沒登記（{len(UNREGISTERED)}）")
        self.tabs.tabBar().setTabTextColor(1, QColor(AMBER_FG))
        self.tabs.setMinimumWidth(460)
        split.addWidget(self.tabs)
        split.addWidget(self.detail)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 3)
        self.body.addWidget(split, 1)
        self.body.addWidget(self.status)
        self.rows = []
        self.refilter()
        self.list.setCurrentRow(2)

    def refilter(self):
        q = self.search.text()
        self.rows = [p for p in PIECES if matches(p, q)]
        self.list.clear()
        for p in self.rows:
            it = QListWidgetItem(self.list)
            w = PieceRow(p)
            w.setFixedWidth(400)
            it.setSizeHint(QSize(400, w.sizeHint().height() + 4))
            self.list.setItemWidget(it, w)
        self.stats(len(self.rows))

    def _pick(self, r):
        if 0 <= r < len(self.rows):
            self.show_piece(self.rows[r])


class ListC(CatalogWindowBase):
    """C：全寬目錄表（像譜庫目錄的第一頁），詳細在下方；還沒登記的資料夾用提示列展開成清單裡的灰列"""

    def __init__(self):
        super().__init__()
        self.search = self.search_box(360)
        self.search.textChanged.connect(self.refilter)
        self.body.addLayout(catalog_toolbar(self.search))
        self.show_unreg = False
        self.toggle = btn("列出", small=True, slot=self._toggle)
        self.body.addWidget(banner(f"「樂譜」裡有 {len(UNREGISTERED)} 個資料夾還沒登記，譜庫目錄裡查不到它們",
                                   [self.toggle]))
        split = QSplitter(Qt.Vertical)
        self.tbl = table(["曲名", "作曲", "編曲", "編制", "時長", "難度", "上次演出"], [], stretch=3)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl.setWordWrap(False)
        self.tbl.setSortingEnabled(False)
        self.tbl.currentCellChanged.connect(lambda r, *_: self._pick(r))
        split.addWidget(self.tbl)
        split.addWidget(self.detail)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        self.body.addWidget(split, 1)
        self.body.addWidget(self.status)
        self.rows = []
        self.refilter()
        self.tbl.selectRow(2)

    def _toggle(self):
        self.show_unreg = not self.show_unreg
        self.toggle.setText("收起" if self.show_unreg else "列出")
        self.refilter()

    def refilter(self):
        q = self.search.text()
        unreg = [("f", f) for f in UNREGISTERED if self.show_unreg and (not q or q in f["name"])]
        self.rows = unreg + [("p", p) for p in PIECES if matches(p, q)]
        self.tbl.setRowCount(len(self.rows))
        for r, (kind, x) in enumerate(self.rows):
            if kind == "f":
                self.tbl.setItem(r, 0, cell(f"{x['name']}", fg=AMBER_FG, bold=True))
                self.tbl.setItem(r, 1, cell("還沒登記", fg=AMBER_FG))
                b = btn("標記為曲目", small=True, slot=lambda _=False, f=x: self.show_folder(f))
                self.tbl.setCellWidget(r, 2, b)
                for c in range(3, 7):
                    self.tbl.setItem(r, c, cell(""))
                self.tbl.setItem(r, 3, cell(f"{len(x['files'])} 份 PDF", fg=GRAY))
                continue
            self.tbl.removeCellWidget(r, 2)
            p = x
            self.tbl.setItem(r, 0, cell(piece_label(p), bold=True))
            self.tbl.setItem(r, 1, cell(p["composer"]))
            self.tbl.setItem(r, 2, cell(p["arranger"] or "—", fg=GRAY if not p["arranger"] else None))
            self.tbl.setItem(r, 3, cell(instr_flat(p["instr"]), tip=instr_grouped(p["instr"])))
            self.tbl.setItem(r, 4, cell(p["dur"] and f"{p['dur']} 分" or "（空白）", fg=None if p["dur"] else GRAY))
            self.tbl.setItem(r, 5, cell(p["diff"] or "（空白）", fg=None if p["diff"] else GRAY))
            self.tbl.setItem(r, 6, cell(p["last"] or "—", fg=GRAY if not p["last"] else None))
        self.stats(sum(1 for k, _ in self.rows if k == "p"))

    def _pick(self, r):
        if 0 <= r < len(self.rows):
            kind, x = self.rows[r]
            (self.show_piece if kind == "p" else self.show_folder)(x)


# ============================================================================
# 畫面二：新建版本
# ============================================================================

RAVEL = next(p for p in PIECES if p["arranger"] == "拉威爾")
RAVEL_LABEL = "展覽會之畫（拉威爾 編曲）"
RAVEL_FOLDER = folder_name(RAVEL)


class EditionState:
    """新建第二個版本時要填的：原本那個的名稱（沒有時要補）與新版本的名稱、出版社、年份"""

    def __init__(self, named):
        self.old_name = "甲出版社版" if named else ""
        self.old_named = named
        self.old_pub, self.old_year = "", ""
        self.new_name, self.new_pub, self.new_year = "", "", ""

    def clash(self):
        """紅字只講同名；沒填的用紅框標"""
        return "兩個版本不能同名" if self.new_name.strip() and self.new_name.strip() == self.old_name.strip() else ""

    def problems(self):
        out = []
        if not self.new_name.strip():
            out.append("新版本要有名稱")
        if not self.old_name.strip():
            out.append("原本的版本要有名稱")
        if self.new_name.strip() and self.new_name.strip() == self.old_name.strip():
            out.append("兩個版本不能同名")
        return out

    def folder_preview(self):
        old = self.old_name.strip() or "（原本的版本名稱）"
        new = self.new_name.strip() or "（新版本名稱）"
        return (f"樂譜/\n  {RAVEL_FOLDER}/\n"
                f"    {old}/      ← 原本的譜收進這裡，連線與登記不變\n"
                f"    {new}/      ← 新版本")


class EditionPage(QWidget):
    """畫面二的外框：模擬開關＋各變體排出的連線對話框與譜庫視窗"""

    def __init__(self, build):
        super().__init__()
        self._build = build
        self._named = False
        v = QVBoxLayout(self)
        v.setContentsMargins(10, 8, 10, 8)
        top = QHBoxLayout()
        top.addWidget(proto_check("模擬：原本的版本已有名稱", self._toggle))
        top.addWidget(label("情境：群組「展覽會之畫」要連到拉威爾編曲的那首；這首在譜庫裡已有一個版本，"
                            "現在要新建第二個（例如換了出版社的譜）。必填欄位沒填時是紅框。", color=GRAY, wrap=True), 1)
        v.addLayout(top)
        self.holder = QVBoxLayout()
        v.addLayout(self.holder, 1)
        self._page = None
        self.rebuild()

    def _toggle(self, on):
        self._named = on
        self.rebuild()

    def rebuild(self):
        if self._page is not None:
            self.holder.removeWidget(self._page)
            self._page.hide()
            self._page.deleteLater()
        self._page = self._build(EditionState(self._named))
        self.holder.addWidget(self._page, 1)


def link_form(edition_items, edition_index=None, extra=None):
    """連線對話框上半部：曲目、版本、樂章三個選單"""
    form_w = QWidget()
    form = QFormLayout(form_w)
    form.setContentsMargins(0, 0, 0, 0)
    pc = combo([RAVEL_LABEL, "展覽會之畫（穆索斯基）", "展覽會之畫（彭修文 編曲）", "新建曲目「展覽會之畫」"])
    form.addRow("曲目：", pc)
    ec = combo(edition_items, len(edition_items) - 1 if edition_index is None else edition_index)
    form.addRow("版本：", ec)
    if extra is not None:
        form.addRow("", extra)
    form.addRow("樂章：", combo(["整首", "1 漫步", "2 侏儒", "新建樂章「1 漫步」"]))
    return form_w, ec


def old_edition_text(st):
    return st.old_name or "未命名版本"


def catalog_editions_tab(st, add_slot, table_mode=False):
    """譜庫視窗 › 版本管理頁籤（只有一個版本的現況）"""
    head = label(RAVEL_LABEL, bold=True, size=15)
    tabs = QTabWidget()
    body = QWidget()
    v = QVBoxLayout(body)
    v.addLayout(hbox(btn("新增版本", slot=add_slot), None))
    box = QGroupBox(old_edition_text(st) + "（使用中）")
    form = QFormLayout(box)
    name = line(st.old_name, placeholder="只有一個版本時可以不填")
    form.addRow("版本名稱：", name)
    form.addRow("出版社：", line())
    form.addRow("年份：", line(width=80))
    form.addRow("Drive 資料夾：", label(f"樂譜/{RAVEL_FOLDER}", color=GRAY))
    form.addRow("", hbox(btn("儲存"), None))
    v.addWidget(box)
    v.addStretch()
    for n in ("曲目資訊", "編制與分譜", "演出紀錄", "樂章管理"):
        tabs.addTab(label(f"（{n}）", color=GRAY), n)
    tabs.addTab(body, "版本管理")
    tabs.setCurrentIndex(4)
    return vbox_widget(menu_bar("檔案", "編輯", "說明"), head, tabs)


def popup(parent, title, widget, size=(560, 520)):
    dlg = QDialog(parent.window())
    dlg.setWindowTitle(title)
    lay = QVBoxLayout(dlg)
    lay.addWidget(widget)
    dlg.resize(*size)
    dlg.exec()


# --- A：選單下方展開 ---


def fields_a(st, on_change):
    """A 的欄位區：新版本一組，原本沒有名稱時再一組；連線對話框與譜庫視窗共用"""
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(0, 0, 0, 0)
    err = label("", color=RED_FG, size=12)
    new_box = QGroupBox("新版本")
    nf = QFormLayout(new_box)
    new_name = line(placeholder="例如：乙出版社版")
    nf.addRow("名稱（必填）：", new_name)
    new_pub = line()
    nf.addRow("出版社：", new_pub)
    nf.addRow("年份：", line(width=80))
    v.addWidget(new_box)
    old_name = None
    if not st.old_named:
        old_box = QGroupBox("原本的版本（還沒有名稱）")
        of = QFormLayout(old_box)
        of.addRow(label("這首要有兩個版本了，原本那個也要有名稱才分得出來。", color=AMBER_FG, size=12, wrap=True))
        old_name = line(placeholder="例如：甲出版社版")
        of.addRow("名稱（必填）：", old_name)
        of.addRow("出版社：", line())
        of.addRow("年份：", line(width=80))
        v.addWidget(old_box)
    v.addWidget(label("原本的譜會收進以版本名稱命名的子資料夾，連線與登記不變。", color=GRAY, size=12, wrap=True))
    v.addWidget(err)

    def changed():
        st.new_name = new_name.text()
        if old_name is not None:
            st.old_name = old_name.text()
            required(old_name, bool(old_name.text().strip()))
        required(new_name, bool(new_name.text().strip()))
        probs = st.problems()
        err.setText(st.clash())
        on_change(not probs)

    new_name.textChanged.connect(changed)
    if old_name is not None:
        old_name.textChanged.connect(changed)
    QTimer.singleShot(0, changed)
    return w


def edition_a(st):
    connect_btn = btn("連線", primary=True)
    fields = fields_a(st, connect_btn.setEnabled)
    form_w, ec = link_form([old_edition_text(st), "新建版本…"])
    ec.currentIndexChanged.connect(lambda i: fields.setVisible(i == ec.count() - 1))
    dlg_body = vbox_widget(form_w, fields, None, hbox(None, btn("取消"), connect_btn))
    left = framed("連到譜庫", dlg_body, width=520, caption="入口一：群組分頁的「連到譜庫」")

    def add():
        ok = btn("建立", primary=True)
        f = fields_a(EditionState(st.old_named), ok.setEnabled)
        popup(right, "新增版本", vbox_widget(label(RAVEL_LABEL, bold=True), f, None, hbox(None, btn("取消"), ok)))

    right = framed("譜庫管理", catalog_editions_tab(st, add),
                   caption="入口二：譜庫視窗 › 版本管理 › 新增版本（按下開出同一組欄位的小對話框）")
    page = QWidget()
    h = QHBoxLayout(page)
    h.addWidget(left, 0, Qt.AlignTop)
    h.addWidget(right, 1)
    return page


# --- B：版本表格＋資料夾預覽 ---


def fields_b(st, on_change, show_old_always=True):
    """B 的欄位區：每個版本一列（名稱、出版社、年份），下方即時預覽 Drive 資料夾"""
    rows = [("原本的版本", st.old_name, not st.old_named), ("新版本", "", True)]
    tbl = QTableWidget(2, 4)
    tbl.setHorizontalHeaderLabels(["", "名稱（必填）", "出版社", "年份"])
    tbl.verticalHeader().setVisible(False)
    tbl.verticalHeader().setDefaultSectionSize(36)
    edits = []
    for r, (who, name, editable) in enumerate(rows):
        tbl.setItem(r, 0, cell(who, bold=True, fg=GREEN_FG if r == 1 else None))
        e = line(name, placeholder="例如：乙出版社版" if r else "例如：甲出版社版")
        e.setReadOnly(not editable)
        if not editable:
            e.setStyleSheet("color: #b6b9cf; background: transparent; border: none;")
        tbl.setCellWidget(r, 1, e)
        tbl.setCellWidget(r, 2, line())
        tbl.setCellWidget(r, 3, line(width=70))
        edits.append((e, editable))
    hdr = tbl.horizontalHeader()
    hdr.setSectionResizeMode(0, QHeaderView.ResizeToContents)
    hdr.setSectionResizeMode(1, QHeaderView.Stretch)
    hdr.setSectionResizeMode(2, QHeaderView.Stretch)
    hdr.setSectionResizeMode(3, QHeaderView.Fixed)
    hdr.resizeSection(3, 80)
    tbl.setFixedHeight(32 + 36 * 2 + 4)
    preview_head = label("Drive 上會變成：", color=GRAY, size=12)
    preview = label("", color="#c9cbe0")
    preview.setStyleSheet("font-family: monospace; color: #c9cbe0; background: #101117; padding: 6px;"
                          " border-radius: 4px;")
    err = label("", color=RED_FG, size=12)

    def changed():
        st.old_name = edits[0][0].text()
        st.new_name = edits[1][0].text()
        for e, editable in edits:
            if editable:
                required(e, bool(e.text().strip()))
        preview.setText(st.folder_preview())
        probs = st.problems()
        err.setText(st.clash())
        on_change(not probs)

    for e, _ in edits:
        e.textChanged.connect(changed)
    QTimer.singleShot(0, changed)
    return vbox_widget(tbl, err, preview_head, preview)


def edition_b(st):
    connect_btn = btn("連線", primary=True)
    fields = fields_b(st, connect_btn.setEnabled)
    form_w, ec = link_form([old_edition_text(st), "新建版本…"])
    ec.currentIndexChanged.connect(lambda i: fields.setVisible(i == ec.count() - 1))
    hint = label("這首曲目已有一個版本；兩個版本都要有名稱。", color=AMBER_FG, size=12, wrap=True)
    dlg_body = vbox_widget(form_w, hint, fields, None, hbox(None, btn("取消"), connect_btn))
    left = framed("連到譜庫", dlg_body, width=600, caption="入口一：群組分頁的「連到譜庫」")

    # 譜庫視窗：版本管理頁籤本身就是同一張表，按「新增版本」多一列
    head = label(RAVEL_LABEL, bold=True, size=15)
    tabs = QTabWidget()
    holder = QWidget()
    hv = QVBoxLayout(holder)
    save_btn = btn("儲存", primary=True)
    table_slot = QVBoxLayout()
    only = QTableWidget(1, 5)
    only.setHorizontalHeaderLabels(["", "名稱", "出版社", "年份", "Drive 資料夾"])
    only.verticalHeader().setVisible(False)
    only.setItem(0, 0, cell("使用中", fg=GREEN_FG))
    only.setCellWidget(0, 1, line(st.old_name, placeholder="只有一個版本時可以不填"))
    only.setCellWidget(0, 2, line())
    only.setCellWidget(0, 3, line(width=70))
    only.setItem(0, 4, cell(f"樂譜/{RAVEL_FOLDER}", fg=GRAY))
    only.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
    only.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
    only.setFixedHeight(32 + 36 + 4)
    only.verticalHeader().setDefaultSectionSize(36)
    table_slot.addWidget(only)

    def add():
        only.hide()
        table_slot.addWidget(fields_b(EditionState(st.old_named), save_btn.setEnabled))
        add_btn.setEnabled(False)

    add_btn = btn("新增版本", slot=add)
    hv.addLayout(hbox(add_btn, None))
    hv.addLayout(table_slot)
    hv.addLayout(hbox(None, save_btn))
    hv.addStretch()
    for n in ("曲目資訊", "編制與分譜", "演出紀錄", "樂章管理"):
        tabs.addTab(label(f"（{n}）", color=GRAY), n)
    tabs.addTab(holder, "版本管理")
    tabs.setCurrentIndex(4)
    right = framed("譜庫管理", vbox_widget(menu_bar("檔案", "編輯", "說明"), head, tabs),
                   caption="入口二：譜庫視窗 › 版本管理（頁籤本身就是版本表，「新增版本」在表裡多一列）")
    page = QWidget()
    h = QHBoxLayout(page)
    h.addWidget(left, 0, Qt.AlignTop)
    h.addWidget(right, 1)
    return page


# --- C：另開對話框，兩張卡片並排 ---


def edition_card(title, st, which, accent):
    box = QFrame()
    box.setObjectName("card")
    box.setStyleSheet(f"QFrame#card {{ background: #1d1f29; border: 1px solid {accent}; border-radius: 6px; }}")
    v = QVBoxLayout(box)
    v.addWidget(label(title, bold=True, color=accent))
    form = QFormLayout()
    if which == "old" and st.old_named:
        name = line(st.old_name)
        name.setReadOnly(True)
        name.setStyleSheet("color: #b6b9cf; background: transparent; border: none;")
    else:
        name = line(placeholder="例如：甲出版社版" if which == "old" else "例如：乙出版社版")
    form.addRow("名稱（必填）：", name)
    form.addRow("出版社：", line())
    form.addRow("年份：", line(width=80))
    v.addLayout(form)
    if which == "old":
        v.addWidget(label(f"資料夾：樂譜/{RAVEL_FOLDER}\n→ 收進子資料夾，連線與登記不變", color=GRAY, size=12))
    else:
        v.addWidget(label(f"資料夾：在 樂譜/{RAVEL_FOLDER}/ 裡新建", color=GRAY, size=12))
    v.addStretch()
    return box, name


def new_edition_dialog_c(st, done_text="建立"):
    """C：選「新建版本…」或按「新增版本」都開這個對話框"""
    old_card, old_name = edition_card("原本的版本", st, "old", BLUE_FG)
    new_card, new_name = edition_card("新版本", st, "new", GREEN_FG)
    ok = btn(done_text, primary=True)
    err = label("", color=RED_FG, size=12)

    def changed():
        st.old_name = old_name.text()
        st.new_name = new_name.text()
        if not st.old_named:
            required(old_name, bool(old_name.text().strip()))
        required(new_name, bool(new_name.text().strip()))
        probs = st.problems()
        err.setText(st.clash())
        ok.setEnabled(not probs)

    old_name.textChanged.connect(changed)
    new_name.textChanged.connect(changed)
    QTimer.singleShot(0, changed)
    intro = ("這首曲目已有一個版本，還沒有名稱。兩個版本都要有名稱，才分得出來。" if not st.old_named
             else "這首曲目已有一個版本。新版本的名稱不能與它相同。")
    cards = QHBoxLayout()
    cards.addWidget(old_card)
    cards.addWidget(new_card)
    return vbox_widget(label(intro, wrap=True), cards, err, None, hbox(None, btn("取消"), ok))


def edition_c(st):
    form_w, ec = link_form([old_edition_text(st), "新建版本…"], edition_index=0)
    after = label("", color=GREEN_FG, size=12)
    dlg_body = vbox_widget(form_w, after, None, hbox(None, btn("取消"), btn("連線", primary=True)))
    left = framed("連到譜庫", dlg_body, width=460, caption="入口一：群組分頁的「連到譜庫」：選「新建版本…」就開右邊的對話框")

    def chose(i):
        if i == ec.count() - 1:
            st2 = EditionState(st.old_named)
            popup(left, "新建版本", new_edition_dialog_c(st2), size=(720, 360))
            if st2.new_name.strip():
                ec.blockSignals(True)
                ec.setItemText(i, f"{st2.new_name.strip()}（新建）")
                ec.blockSignals(False)
                after.setText(f"連線時建立版本「{st2.new_name.strip()}」")

    ec.currentIndexChanged.connect(chose)
    middle = framed("新建版本", new_edition_dialog_c(st), width=700,
                    caption=f"開出的對話框：{RAVEL_LABEL}")

    def add():
        popup(right, "新建版本", new_edition_dialog_c(EditionState(st.old_named)), size=(720, 360))

    right = framed("譜庫管理", catalog_editions_tab(st, add), caption="入口二：譜庫視窗 › 版本管理 › 新增版本（開同一個對話框）")
    page = QWidget()
    h = QHBoxLayout(page)
    col = QVBoxLayout()
    col.addWidget(left)
    col.addWidget(middle)
    col.addStretch()
    h.addLayout(col)
    h.addWidget(right, 1)
    return page


# ============================================================================
# 畫面三：整理譜庫的對照表
# ============================================================================

ROOT = "（根目錄）"
UNREG_CHOICES = ["不動", "登記為曲目", "移到「雜項」"]


def make_plan():
    """整理的計畫：搬移改名、分樂章、還沒登記的資料夾"""
    return [
        dict(id="hh", kind="move", piece="花好月圓（彭修文 編曲）", src=f"{ROOT}/花好月圓", dst_dir="樂譜",
             name="花好月圓（彭修文 編曲）", default="花好月圓（彭修文 編曲）", on=True, files=21,
             note="搬進「樂譜」，照規則改名"),
        dict(id="ravel1", kind="move", piece="展覽會之畫（拉威爾 編曲）", src=f"{ROOT}/展覽會之畫-拉威爾",
             dst_dir="樂譜/展覽會之畫（拉威爾 編曲）", name="甲出版社版", default="甲出版社版", on=True, files=36,
             note="兩個版本收進同一個曲目資料夾，各用版本名稱"),
        dict(id="ravel2", kind="move", piece="展覽會之畫（拉威爾 編曲）", src=f"{ROOT}/展覽會之畫 乙版",
             dst_dir="樂譜/展覽會之畫（拉威爾 編曲）", name="乙出版社版", default="乙出版社版", on=True, files=34,
             note="兩個版本收進同一個曲目資料夾，各用版本名稱"),
        dict(id="cc", kind="move", piece="長城隨想（劉文金）", src=f"{ROOT}/長城隨想", dst_dir="樂譜",
             name="長城隨想（劉文金）", default="長城隨想（劉文金）", on=True, files=95,
             note="搬進「樂譜」，照規則改名"),
        dict(id="cj", kind="move", piece="春江花月夜（秦鵬章 編曲）", src=f"{ROOT}/春江花月夜 秦鵬章", dst_dir="樂譜",
             name="春江花月夜（秦鵬章 編曲）", default="春江花月夜（秦鵬章 編曲）", on=True, files=15,
             note="搬進「樂譜」，照規則改名"),
        dict(id="ml", kind="rename", piece="茉莉花（簡易版）", src="樂譜/茉莉花 給新生", dst_dir="樂譜",
             name="茉莉花（簡易版）", default="茉莉花（簡易版）", on=False, files=10,
             note="已在「樂譜」裡，名稱是人取的：預設不改"),
        dict(id="cc1", kind="split", parent="cc", piece="長城隨想（劉文金）", name="1 關山行", files=22, on=True),
        dict(id="cc2", kind="split", parent="cc", piece="長城隨想（劉文金）", name="2 烽火操", files=24, on=True),
        dict(id="cc3", kind="split", parent="cc", piece="長城隨想（劉文金）", name="3 忠魂祭", files=22, on=True),
        dict(id="cc4", kind="split", parent="cc", piece="長城隨想（劉文金）", name="4 遙望篇", files=24, on=True),
        dict(id="ccx", kind="leftover", parent="cc", piece="長城隨想（劉文金）", files=3,
             names=["長城隨想_鑼鼓譜.pdf", "長城隨想_指揮筆記.pdf", "掃描0412.pdf"]),
        dict(id="u1", kind="unreg", src=f"{ROOT}/交接文件", name="交接文件", choice=0, files=6),
        dict(id="u2", kind="unreg", src=f"{ROOT}/112-2 練習譜", name="112-2 練習譜", choice=0, files=12),
        dict(id="u3", kind="unreg", src="樂譜/江河水", name="江河水", choice=0, files=4),
    ]


def by_id(plan, pid):
    return next(x for x in plan if x["id"] == pid)


def piece_path(plan, item):
    """分樂章的上層：曲目資料夾整理後（或沒勾時現在）的位置"""
    parent = by_id(plan, item["parent"])
    return f"{parent['dst_dir']}/{parent['name']}" if parent["on"] else parent["src"]


def after_path(plan, item):
    k = item["kind"]
    if k in ("move", "rename"):
        return f"{item['dst_dir']}/{item['name']}" if item["on"] else item["src"]
    if k == "split":
        return f"{piece_path(plan, item)}/{item['name']}" if item["on"] else piece_path(plan, item)
    if k == "leftover":
        return piece_path(plan, item)
    if k == "unreg":
        return [item["src"], f"樂譜/{item['name']}", f"雜項/{item['name']}"][item["choice"]]


def plan_summary(plan):
    moves = sum(1 for x in plan if x["kind"] in ("move", "rename") and x["on"] and x["src"].rsplit("/", 1)[0] != x["dst_dir"])
    renames = sum(1 for x in plan if x["kind"] in ("move", "rename") and x["on"]
                  and x["src"].rsplit("/", 1)[1] != x["name"])
    split_files = sum(x["files"] for x in plan if x["kind"] == "split" and x["on"])
    split_n = sum(1 for x in plan if x["kind"] == "split" and x["on"])
    reg = sum(1 for x in plan if x["kind"] == "unreg" and x["choice"] == 1)
    misc = sum(1 for x in plan if x["kind"] == "unreg" and x["choice"] == 2)
    parts = [f"搬移 {moves} 個資料夾", f"改名 {renames} 個", f"分出 {split_n} 個樂章資料夾（{split_files} 份）"]
    if reg:
        parts.append(f"登記 {reg} 首")
    if misc:
        parts.append(f"移到「雜項」{misc} 個")
    return "確認後會：" + "、".join(parts) + "。檔案的 ID 不變，連線與登記不斷；不改 PDF 檔名。"


def run_bar(plan_label):
    return hbox(plan_label, None, btn("取消"), btn("整理", primary=True))


def reorg_frame(body, caption):
    return framed("整理譜庫", body, caption=caption)


# --- A：一張表，依變動類型分三段 ---


class ReorgA(QWidget):
    def __init__(self):
        super().__init__()
        self.plan = make_plan()
        v = QVBoxLayout(self)
        v.setContentsMargins(10, 8, 10, 8)
        self.tw = tree(["", "現在", "整理後", "說明"])
        self.tw.header().setSectionResizeMode(2, QHeaderView.Interactive)
        self.tw.setColumnWidth(2, 470)
        self.summary = label("", wrap=True)
        self._building = True
        self._fill()
        self._building = False
        self.tw.itemChanged.connect(self._checked)
        body = vbox_widget(
            label("勾選的才會動。「整理後」的名稱可以改；已經在「樂譜」裡、名稱是人取的預設不勾。", color=GRAY, wrap=True),
            self.tw, self.summary, run_bar(QLabel("")))
        v.addWidget(reorg_frame(body, "譜庫視窗 › 整理譜庫：讀完譜庫目錄與 Drive 後開出（確認前不動 Drive）"))
        self._refresh()

    def _section(self, text, n):
        it = titem(self.tw, [f"{text}（{n}）"], bold=True)
        it.setFirstColumnSpanned(True)
        it.setExpanded(True)
        return it

    def _fill(self):
        self.after_labels = {}
        folders = [x for x in self.plan if x["kind"] in ("move", "rename")]
        sec = self._section("曲目資料夾：搬進「樂譜」、照規則改名", len(folders))
        for x in folders:
            it = titem(sec, ["", x["src"] + "/", "", x["note"]], fg=None)
            it.setForeground(3, QColor(GRAY))
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(0, Qt.Checked if x["on"] else Qt.Unchecked)
            it.setData(0, Qt.UserRole, x["id"])
            e = line(x["name"])
            e.textChanged.connect(lambda t, x=x: self._rename(x, t))
            reset = btn("還原", small=True, slot=lambda _=False, x=x, e=e: e.setText(x["default"]))
            w = QWidget()
            w.setLayout(hbox(label(x["dst_dir"] + "/", color=GRAY), e, reset, margins=(2, 0, 2, 0)))
            put(self.tw, it, 2, w)
        splits = [x for x in self.plan if x["kind"] in ("split", "leftover")]
        sec = self._section("混在一起的樂章：依分譜登記的樂章分進子資料夾", 1)
        head = titem(sec, ["", "長城隨想/ 裡 95 份 PDF，4 個樂章混在一起", "", "保留分譜、聲部組子資料夾"])
        head.setFirstColumnSpanned(False)
        head.setExpanded(True)
        for x in splits:
            if x["kind"] == "leftover":
                it = titem(head, ["", f"{x['files']} 份沒登記樂章", "", "不猜樂章，留在原處：" + "、".join(x["names"])],
                           fg=AMBER_FG)
                it.setData(0, Qt.UserRole, x["id"])
                continue
            it = titem(head, ["", f"第 {x['name']} 的 {x['files']} 份", "", "依分譜登記"])
            it.setForeground(3, QColor(GRAY))
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(0, Qt.Checked if x["on"] else Qt.Unchecked)
            it.setData(0, Qt.UserRole, x["id"])
        unreg = [x for x in self.plan if x["kind"] == "unreg"]
        sec = self._section("還沒登記的資料夾：逐個選，預設不動", len(unreg))
        for x in unreg:
            it = titem(sec, ["", x["src"] + "/", "", f"{x['files']} 份檔案"], fg=AMBER_FG)
            it.setForeground(3, QColor(GRAY))
            c = combo(UNREG_CHOICES, x["choice"])
            c.currentIndexChanged.connect(lambda i, x=x: self._choose(x, i))
            res = label("", color=GRAY)
            self.after_labels[x["id"]] = res
            w = QWidget()
            w.setLayout(hbox(c, res, None, margins=(2, 0, 2, 0)))
            put(self.tw, it, 2, w)
        # 分樂章的「整理後」用文字欄，跟著上層變
        self._split_items = {}
        for i in range(head.childCount()):
            ch = head.child(i)
            self._split_items[ch.data(0, Qt.UserRole)] = ch

    def _checked(self, it, col):
        if self._building or col != 0:
            return
        pid = it.data(0, Qt.UserRole)
        if pid:
            by_id(self.plan, pid)["on"] = it.checkState(0) == Qt.Checked
            self._refresh()

    def _rename(self, x, t):
        x["name"] = t
        self._refresh()

    def _choose(self, x, i):
        x["choice"] = i
        self._refresh()

    def _refresh(self):
        self._building = True
        for pid, it in self._split_items.items():
            x = by_id(self.plan, pid)
            it.setText(2, after_path(self.plan, x) + "/")
            on = x.get("on", True)
            it.setForeground(2, QColor(GREEN_FG if x["kind"] == "split" and on else GRAY))
        for pid, lab in self.after_labels.items():
            x = by_id(self.plan, pid)
            lab.setText("→ " + after_path(self.plan, x) + "/" if x["choice"] else "")
        self._building = False
        self.summary.setText(plan_summary(self.plan))


# --- B：現在／整理後兩棵樹 ---

NOW_TREE = [
    ("譜庫總表", "試算表", None),
    ("花好月圓/", "21 份", "hh"),
    ("展覽會之畫-拉威爾/", "36 份", "ravel1"),
    ("展覽會之畫 乙版/", "34 份", "ravel2"),
    ("長城隨想/", "95 份，4 個樂章混在一起", "cc"),
    ("春江花月夜 秦鵬章/", "15 份", "cj"),
    ("交接文件/", "6 份", "u1"),
    ("112-2 練習譜/", "12 份", "u2"),
    ("樂譜/", "", None),
]
NOW_IN_SCORES = [
    ("茉莉花 給新生/", "10 份", "ml"),
    ("瑤族舞曲（彭修文 編曲）/", "已符合規則", None),
    ("月兒高（彭修文 編曲）/", "已符合規則", None),
    ("江河水/", "4 份", "u3"),
]


class ReorgB(QWidget):
    def __init__(self):
        super().__init__()
        self.plan = make_plan()
        v = QVBoxLayout(self)
        v.setContentsMargins(10, 8, 10, 8)
        self.now = tree(["現在", "", "要不要動"])
        self.after = tree(["整理後", ""])
        self.after.itemDoubleClicked.connect(self._edit)
        self.after.itemChanged.connect(self._renamed)
        self.now.currentItemChanged.connect(lambda cur, _p: self._sync(cur, self.after))
        self.after.currentItemChanged.connect(lambda cur, _p: self._sync(cur, self.now))
        self._building = False
        self._fill_now()
        self.now.itemChanged.connect(self._checked)
        split = QSplitter(Qt.Horizontal)
        split.addWidget(vbox_widget(label("現在", bold=True), self.now))
        split.addWidget(vbox_widget(label("整理後", bold=True), self.after))
        self.summary = label("", wrap=True)
        legend = hbox(label("新位置", color=GREEN_FG), label("改名", color=BLUE_FG), label("不動", color=GRAY),
                      label("還沒登記", color=AMBER_FG), None,
                      label("點一邊的資料夾，另一邊會選到同一個；雙擊右邊的名稱可以改", color=GRAY, size=12))
        body = vbox_widget(legend, split, self.summary, run_bar(QLabel("")))
        v.addWidget(reorg_frame(body, "譜庫視窗 › 整理譜庫：左邊勾選要動的，右邊即時顯示整理後的樣子"))
        self._fill_after()

    def _fill_now(self):
        self._building = True
        self.now.clear()
        root = titem(self.now, ["譜庫資料夾（設定裡選的）", ""], bold=True)
        root.setExpanded(True)

        def add(parent, name, note, pid):
            x = by_id(self.plan, pid) if pid else None
            it = titem(parent, [name, note], fg=AMBER_FG if x and x["kind"] == "unreg" else (GRAY if not pid else None))
            it.setData(0, Qt.UserRole, pid)
            if x and x["kind"] in ("move", "rename"):
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(0, Qt.Checked if x["on"] else Qt.Unchecked)
            if x and x["kind"] == "unreg":
                c = combo(UNREG_CHOICES, x["choice"])
                c.currentIndexChanged.connect(lambda i, x=x: self._choose(x, i))
                put(self.now, it, 2, c)
            if pid == "cc":
                it.setExpanded(True)
                for s in self.plan:
                    if s.get("parent") == "cc":
                        if s["kind"] == "split":
                            ch = titem(it, [f"第 {s['name']} 的分譜", f"{s['files']} 份"])
                            ch.setFlags(ch.flags() | Qt.ItemIsUserCheckable)
                            ch.setCheckState(0, Qt.Checked if s["on"] else Qt.Unchecked)
                            ch.setData(0, Qt.UserRole, s["id"])
                        else:
                            ch = titem(it, ["沒登記樂章的檔", f"{s['files']} 份，留在原處"], fg=AMBER_FG)
                            ch.setToolTip(0, "、".join(s["names"]))
            return it

        for name, note, pid in NOW_TREE:
            it = add(root, name, note, pid)
            if name == "樂譜/":
                it.setExpanded(True)
                for n2, note2, pid2 in NOW_IN_SCORES:
                    add(it, n2, note2, pid2)
        self._building = False

    def _fill_after(self):
        self._building = True
        self.after.clear()
        nodes = {}
        root = titem(self.after, ["譜庫資料夾（設定裡選的）", ""], bold=True)
        root.setExpanded(True)
        nodes[""] = root

        def node(path, color=None, note="", pid=None, editable=False):
            parts = [p for p in path.replace(ROOT + "/", "").split("/") if p]
            key = ""
            parent = root
            for i, part in enumerate(parts):
                key = key + "/" + part
                if key not in nodes:
                    it = titem(parent, [part + "/", ""], fg=GRAY)
                    it.setExpanded(True)
                    nodes[key] = it
                parent = nodes[key]
            if color:
                parent.setForeground(0, QColor(color))
            if note:
                parent.setText(1, note)
                parent.setForeground(1, QColor(GRAY))
            if pid:
                parent.setData(0, Qt.UserRole, pid)
            if editable:
                parent.setFlags(parent.flags() | Qt.ItemIsEditable)
            return parent

        sheet = titem(root, ["譜庫總表", "試算表"], fg=GRAY)
        sheet.setData(0, Qt.UserRole, None)
        node("樂譜")
        node("雜項", note="第一次需要時建立" if not any(x["kind"] == "unreg" and x["choice"] == 2 for x in self.plan)
             else "新建", color=GRAY)
        for x in self.plan:
            k = x["kind"]
            if k in ("move", "rename"):
                path = after_path(self.plan, x)
                changed = x["on"]
                moved = changed and x["src"].rsplit("/", 1)[0] != x["dst_dir"]
                color = GREEN_FG if moved else (BLUE_FG if changed else None)
                it = node(path, color=color or "#e6e7f0", note=f"{x['files']} 份" + ("" if changed else "，不動"),
                          pid=x["id"], editable=changed)
                if changed:
                    it.setToolTip(0, f"現在：{x['src']}/")
            elif k == "split":
                if x["on"]:
                    node(after_path(self.plan, x), color=GREEN_FG, note=f"{x['files']} 份", pid=x["id"])
            elif k == "leftover":
                parent = node(after_path(self.plan, x))
                ch = titem(parent, [f"沒登記樂章的 {x['files']} 份", "留在原處"], fg=AMBER_FG)
                ch.setData(0, Qt.UserRole, x["id"])
            elif k == "unreg":
                color = [AMBER_FG, GREEN_FG, GREEN_FG][x["choice"]]
                note = [f"{x['files']} 份，還沒登記", "登記為曲目", "移到「雜項」"][x["choice"]]
                node(after_path(self.plan, x), color=color, note=note, pid=x["id"])
        node("樂譜/瑤族舞曲（彭修文 編曲）", note="已符合規則", color=GRAY)
        node("樂譜/月兒高（彭修文 編曲）", note="已符合規則", color=GRAY)
        self._building = False
        self.summary.setText(plan_summary(self.plan))

    def _sync(self, cur, other):
        if cur is None or self._building:
            return
        pid = cur.data(0, Qt.UserRole)
        if not pid:
            return
        for it in self._walk(other):
            if it.data(0, Qt.UserRole) == pid:
                other.blockSignals(True)
                other.setCurrentItem(it)
                other.scrollToItem(it)
                other.blockSignals(False)
                return

    def _walk(self, tw):
        out = []

        def rec(it):
            out.append(it)
            for i in range(it.childCount()):
                rec(it.child(i))
        for i in range(tw.topLevelItemCount()):
            rec(tw.topLevelItem(i))
        return out

    def _checked(self, it, col):
        if self._building or col != 0:
            return
        pid = it.data(0, Qt.UserRole)
        if pid:
            by_id(self.plan, pid)["on"] = it.checkState(0) == Qt.Checked
            QTimer.singleShot(0, self._fill_after)

    def _choose(self, x, i):
        x["choice"] = i
        QTimer.singleShot(0, self._fill_after)

    def _edit(self, it, col):
        if col == 0 and it.flags() & Qt.ItemIsEditable:
            it.setText(0, it.text(0).rstrip("/"))
            self.after.editItem(it, 0)

    def _renamed(self, it, col):
        if self._building or col != 0:
            return
        pid = it.data(0, Qt.UserRole)
        if pid:
            by_id(self.plan, pid)["name"] = it.text(0).rstrip("/")
            QTimer.singleShot(0, self._fill_after)


# --- C：每首曲目一張卡片，左邊篩選 ---


class ReorgC(QWidget):
    FILTERS = ["全部", "要搬移或改名", "混在一起的樂章", "還沒登記的資料夾", "預設不動的"]

    def __init__(self):
        super().__init__()
        self.plan = make_plan()
        v = QVBoxLayout(self)
        v.setContentsMargins(10, 8, 10, 8)
        self.filters = QListWidget()
        self.filters.setFixedWidth(200)
        for f in self.FILTERS:
            QListWidgetItem(f, self.filters)
        self.filters.currentRowChanged.connect(lambda _r: self._fill())
        self.cards = QWidget()
        self.cards_lay = QVBoxLayout(self.cards)
        self.summary = label("", wrap=True)
        split = QSplitter(Qt.Horizontal)
        split.addWidget(self.filters)
        split.addWidget(scroll(self.cards))
        split.setStretchFactor(1, 1)
        body = vbox_widget(split, self.summary, run_bar(QLabel("")))
        v.addWidget(reorg_frame(body, "譜庫視窗 › 整理譜庫：每首曲目（或每個還沒登記的資料夾）一張卡片"))
        self.filters.setCurrentRow(0)

    def _card(self, title, accent, on=None, on_slot=None):
        box = QFrame()
        box.setObjectName("card")
        box.setStyleSheet(f"QFrame#card {{ background: #1d1f29; border-left: 4px solid {accent}; border-radius: 4px; }}")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(12, 8, 12, 10)
        if on is None:
            lay.addWidget(label(title, bold=True))
        else:
            c = QCheckBox(title)
            c.setStyleSheet("font-weight: bold;")
            c.setChecked(on)
            c.toggled.connect(on_slot)
            lay.addWidget(c)
        return box, lay

    def _path_rows(self, lay, x):
        form = QFormLayout()
        form.addRow("現在：", label(x["src"] + "/", color=GRAY))
        e = line(x["name"])
        e.setEnabled(x["on"])
        e.textChanged.connect(lambda t, x=x: self._set(x, "name", t))
        form.addRow("整理後：", hbox(label(x["dst_dir"] + "/", color=GRAY), e, label(f"{x['files']} 份", color=GRAY)))
        lay.addLayout(form)
        lay.addWidget(label(x["note"], color=GRAY, size=12))

    def _fill(self):
        while self.cards_lay.count():
            it = self.cards_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        f = self.filters.currentRow()
        groups = {}
        for x in self.plan:
            if x["kind"] in ("move", "rename", "split", "leftover"):
                groups.setdefault(x["piece"], []).append(x)
        for piece, items in groups.items():
            folders = [x for x in items if x["kind"] in ("move", "rename")]
            splits = [x for x in items if x["kind"] in ("split", "leftover")]
            default_off = any(not x["on"] for x in folders)
            if f == 2 and not splits:
                continue
            if f == 3:
                continue
            if f == 4 and not default_off:
                continue
            if f == 1 and not folders:
                continue
            accent = GRAY if default_off else BLUE_FG
            box, lay = self._card(piece, accent)
            for x in folders:
                c = QCheckBox("整理這個資料夾" if len(folders) == 1 else f"整理「{x['src'].rsplit('/', 1)[1]}」")
                c.setChecked(x["on"])
                c.toggled.connect(lambda on, x=x: self._set(x, "on", on, refill=True))
                lay.addWidget(c)
                self._path_rows(lay, x)
            if splits:
                lay.addWidget(label("混在一起的樂章：依分譜登記的樂章分進子資料夾", bold=True, color=AMBER_FG))
                rows = []
                for s in splits:
                    if s["kind"] == "split":
                        c = QCheckBox(s["name"])
                        c.setChecked(s["on"])
                        c.toggled.connect(lambda on, s=s: self._set(s, "on", on))
                        rows.append([c, cell(f"{s['files']} 份"), cell(after_path(self.plan, s) + "/", fg=GREEN_FG)])
                    else:
                        rows.append([cell("沒登記樂章", fg=AMBER_FG), cell(f"{s['files']} 份"),
                                     cell("留在原處：" + "、".join(s["names"]), fg=AMBER_FG)])
                t = table(["樂章", "檔案", "整理後"], rows, stretch=2)
                t.setFixedHeight(32 + 30 * len(rows) + 4)
                lay.addWidget(t)
            self.cards_lay.addWidget(box)
        if f in (0, 3, 4):
            for x in self.plan:
                if x["kind"] != "unreg":
                    continue
                box, lay = self._card(f"{x['src']}/　還沒登記（{x['files']} 份）", AMBER_FG)
                row = QHBoxLayout()
                grp = QButtonGroup(box)
                for i, name in enumerate(UNREG_CHOICES):
                    rb = QRadioButton(name)
                    rb.setChecked(x["choice"] == i)
                    grp.addButton(rb, i)
                    row.addWidget(rb)
                row.addStretch()
                grp.idToggled.connect(lambda i, on, x=x: on and self._set(x, "choice", i, refill=True))
                lay.addLayout(row)
                if x["choice"] == 1:
                    form = QFormLayout()
                    form.addRow("曲名：", line(x["name"]))
                    form.addRow("作曲家：", line())
                    form.addRow("編曲者：", line(placeholder="原創作品留空；不知道時填「不詳」"))
                    lay.addLayout(form)
                if x["choice"]:
                    lay.addWidget(label("→ " + after_path(self.plan, x) + "/", color=GREEN_FG))
                self.cards_lay.addWidget(box)
        self.cards_lay.addStretch()
        self.summary.setText(plan_summary(self.plan))

    def _set(self, x, key, val, refill=False):
        x[key] = val
        if refill:
            QTimer.singleShot(0, self._fill)
        else:
            self.summary.setText(plan_summary(self.plan))


# ============================================================================
# 切換列
# ============================================================================

SCREENS = [
    ("list", "譜庫視窗的曲目清單",
     "譜庫視窗左側由 Drive 資料夾樹改成曲目清單；打「穆索斯基」或「彭修文」試搜尋。「樂譜」裡有 3 個資料夾還沒登記。", [
         ("A", "四欄表格，還沒登記的在清單下方另一區", ListA),
         ("B", "兩行清單，曲目與還沒登記分兩頁；編制依吹彈打拉分組", ListB),
         ("C", "全寬目錄表，詳細在下方；還沒登記的用提示列展開", ListC),
     ]),
    ("edition", "新建版本",
     "曲目已有一個版本，新建第二個：兩個都要有名稱，出版社與年份選填。連線對話框與譜庫視窗共用同一組欄位。", [
         ("A", "選單下方展開欄位；譜庫視窗開同樣欄位的小對話框", lambda: EditionPage(edition_a)),
         ("B", "版本表格＋Drive 資料夾即時預覽；譜庫視窗的頁籤就是這張表", lambda: EditionPage(edition_b)),
         ("C", "另開對話框，原本與新版本兩張卡片並排", lambda: EditionPage(edition_c)),
     ]),
    ("reorg", "整理譜庫的對照表",
     "根目錄散著 5 個曲目資料夾、2 個還沒登記的；長城隨想 4 個樂章混在一起；樂譜裡有一個人取名的「茉莉花 給新生」。", [
         ("A", "一張表，依變動類型分三段", ReorgA),
         ("B", "現在／整理後兩棵樹並排", ReorgB),
         ("C", "每首曲目一張卡片，左邊篩選", ReorgC),
     ]),
]


class SwitcherBar(QFrame):
    """浮在視窗底部的黃色切換列，明顯不屬於被評估的設計"""

    def __init__(self, host):
        super().__init__(host)
        self.setObjectName("protoBar")
        self.setStyleSheet(
            "QFrame#protoBar { background: #f5c518; border-radius: 16px; }"
            "QFrame#protoBar QLabel { color: #111; }"
            "QFrame#protoBar QPushButton { background: #111; color: #f5c518; border: none; border-radius: 12px;"
            " padding: 4px 14px; font-weight: bold; }"
            "QFrame#protoBar QComboBox { background: #fff7cc; color: #111; }"
        )
        v = QVBoxLayout(self)
        v.setContentsMargins(14, 6, 14, 6)
        v.setSpacing(2)
        row = QHBoxLayout()
        row.addWidget(label("PROTOTYPE", bold=True, color="#111"))
        self.screen_combo = QComboBox()
        self.screen_combo.addItems([s[1] for s in SCREENS])
        self.screen_combo.currentIndexChanged.connect(lambda i: host.show_variant(i, 0))
        row.addWidget(self.screen_combo)
        row.addWidget(btn("←", slot=lambda: host.step(-1)))
        self.variant_label = label("", bold=True, color="#111")
        row.addWidget(self.variant_label, 1)
        row.addWidget(btn("→", slot=lambda: host.step(1)))
        v.addLayout(row)
        self.scenario = label("", color="#333", size=12, wrap=True)
        v.addWidget(self.scenario)


class Host(QMainWindow):
    def __init__(self):
        super().__init__()
        holder = QWidget()
        self._lay = QVBoxLayout(holder)
        self._lay.setContentsMargins(0, 0, 0, 92)
        self.setCentralWidget(holder)
        self._page = None
        self._at = (0, 0)
        self.bar = SwitcherBar(self)

    def show_variant(self, si, vi):
        key, name, scenario, variants = SCREENS[si]
        vkey, vname, build = variants[vi]
        if self._page is not None:
            self._lay.removeWidget(self._page)
            self._page.hide()
            self._page.setParent(None)
            self._page.deleteLater()
        self._page = build()
        self._lay.addWidget(self._page)
        self._at = (si, vi)
        self.bar.screen_combo.blockSignals(True)
        self.bar.screen_combo.setCurrentIndex(si)
        self.bar.screen_combo.blockSignals(False)
        self.bar.variant_label.setText(f"{vkey}（{vname}）　{vi + 1}/{len(variants)}")
        self.bar.scenario.setText(f"情境：{scenario}　　--screen={key} --variant={vkey}")
        self.setWindowTitle(f"PROTOTYPE 譜庫的曲目、版本與整理 — {name} {vkey}")
        self._place_bar()

    def step(self, delta):
        si, vi = self._at
        n = len(SCREENS[si][3])
        self.show_variant(si, (vi + delta) % n)

    def _place_bar(self):
        w = min(self.width() - 32, 1100)
        self.bar.setFixedWidth(w)
        self.bar.adjustSize()
        self.bar.move((self.width() - w) // 2, self.height() - self.bar.height() - 10)
        self.bar.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_bar()


class ArrowKeys(QObject):
    """左右鍵換變體；焦點在輸入框、表格、下拉選單時不攔"""

    def __init__(self, host):
        super().__init__()
        self._host = host

    def eventFilter(self, obj, event):
        if event.type() != QEvent.KeyPress or event.key() not in (Qt.Key_Left, Qt.Key_Right) or event.modifiers():
            return False
        focus = QApplication.focusWidget()
        if isinstance(focus, (QLineEdit, QAbstractSpinBox, QTextEdit, QAbstractItemView, QComboBox)):
            return False
        if focus is not None and focus.window() is not self._host:
            return False
        self._host.step(-1 if event.key() == Qt.Key_Left else 1)
        return True


def main():
    parser = argparse.ArgumentParser(description="譜庫的曲目清單、新建版本與整理譜庫畫面的原型")
    parser.add_argument("--screen", default=SCREENS[0][0], choices=[s[0] for s in SCREENS])
    parser.add_argument("--variant", default="A")
    parser.add_argument("--shots", help="每個變體截一張圖存到這個資料夾後結束")
    parser.add_argument("--font", help="另外載入的字型檔（例如沒有中文字型的環境）")
    args = parser.parse_args()
    app = QApplication(sys.argv[:1])
    if args.font:
        QFontDatabase.addApplicationFont(args.font)
        families = QFontDatabase.applicationFontFamilies(0)
        if families:
            f = app.font()
            f.setFamily(families[0])
            app.setFont(f)
    font = app.font()
    font.setPixelSize(14)
    app.setFont(font)
    from main import _apply_dark_theme
    # 不用 main._AppStyle：PySide6 6.12 在 Python 3.11 以前會因它覆寫的 pixelMetric 崩潰（見 #60），原型用不到它
    app.setStyle(QStyleFactory.create("Fusion"))
    _apply_dark_theme(app)
    host = Host()
    host.resize(1500, 920)
    si = next(i for i, s in enumerate(SCREENS) if s[0] == args.screen)
    vi = max(0, next((i for i, v in enumerate(SCREENS[si][3]) if v[0] == args.variant.upper()), 0))
    host.show_variant(si, vi)
    host.show()
    if args.shots:
        os.makedirs(args.shots, exist_ok=True)
        for si, (key, _n, _s, variants) in enumerate(SCREENS):
            for vi, (vkey, *_rest) in enumerate(variants):
                host.show_variant(si, vi)
                for _ in range(5):
                    app.processEvents()
                host.grab().save(os.path.join(args.shots, f"{si + 1}-{key}-{vkey}.png"))
        os._exit(0)  # PySide6 6.12 在 Python 3.14 關閉時清理物件會崩潰，截完圖直接結束
    keys = ArrowKeys(host)
    app.installEventFilter(keys)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
