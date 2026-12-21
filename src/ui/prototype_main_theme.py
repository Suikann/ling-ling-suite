# -*- coding: utf-8 -*-
"""
PROTOTYPE（拋棄式，只留在 prototype/main-window-theme 分支，不進 develop）

回答 #191（案卷 #155）：主視窗與分割視窗的版面整理，加上兩個配色方向各自的暗色與亮色，共四種畫面；
主要流程（匯入、分割、編制、重新命名、存入、發譜）在主視窗的三種排法。資料全是假的，按鈕不動任何檔案。

    python src/ui/prototype_main_theme.py
    python src/ui/prototype_main_theme.py --theme=B-light --layout=2 --screen=split
    python src/ui/prototype_main_theme.py --theme=B-light --layout=3 --toolbar=rail
    python src/ui/prototype_main_theme.py --shots=<資料夾>    # 每種組合截一張圖後結束
    python src/ui/prototype_main_theme.py --check             # 印出四組配色的對比表（Markdown）後結束

底部黃色切換列不屬於被評估的設計：第一列選畫面、配色與排法；第二列選排法三的工具列（原版、分組按鈕、
圖示加文字、左側直欄、不要工具列），右邊兩個「模擬」切換新專案（編制表停用）與背景工作中。
新的四種工具列都不放「連結為樂章」（在「此群組 ▾」與「編輯」選單），匯入合成一顆分裂按鈕。
鍵盤左右鍵（焦點不在輸入框時）換配色，Shift 加左右鍵換排法。

四種畫面共用的結構整理：
- 主要動作（預覽並重新命名、發譜、執行分割）用強調色；刪除此群組、移除選取、刪除檔案是一般按鈕，
  「刪除此群組」收進分頁列右上角的「此群組 ▾」，不擺在群組名稱旁。排法三的工具列按鈕一律不上色。
- 表單排成格線：標籤一欄、欄位一欄，同列兩組時兩欄等寬。
- 按鈕三種高度：一般 32（輸入框、下拉選單、工具列按鈕同高）、視窗主要動作 36、行內小鈕 24；寬度依文字，不滿版。
  排法二的流程列按鈕兩行字，是唯一的例外。內距為了湊出這些高度與 2px 焦點框，不照間距級距。
- 字級 12／14／16／20；間距 2／4／8／12／16／24／32。
- 強調色只用在主要按鈕、焦點框與勾選；選取用帶色調的淺底配主要文字；進度條用次要文字色。
  主要按鈕的焦點框用強調色上的白色；勾選框的邊框一律是輸入框邊框色，落在交替列、選取與狀態底上都達 3:1。
- 編制表停用時中間寫「先建立群組並選取」；只靠顏色的狀態補上文字（猜的、譜庫已移除、移到第 N）。
- 分割視窗的輸出資料夾改成兩列，不截斷；按鈕用標準按鈕列，跟著平台慣例排。
"""
import argparse
import atexit
import os
import shutil
import sys
import tempfile

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QIcon, QAction, QActionGroup, QColor, QGuiApplication, QKeySequence, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox, QDialogButtonBox, QFrame, QGridLayout,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QMainWindow, QMenu, QProgressBar, QPushButton,
    QRadioButton, QScrollArea, QSizePolicy, QSplitter, QStackedWidget, QStyleFactory, QTableWidget, QTableWidgetItem,
    QTabWidget, QToolBar, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

# --- 主題色 -----------------------------------------------------------------
# 用途名稱四組相同；「狀態底」是編制表與譜庫視窗的列底色，上面放主要文字。

THEMES = {
    "A-dark": dict(
        window="#121620", panel="#181d29", raised="#212736", hover="#283043", alt_row="#1c2230",
        separator="#2b3345", button_border="#353e53", border="#7c88a4",
        text="#e2e7f0", text_secondary="#a2abbd", text_disabled="#737c90",
        accent="#2c66c2", accent_hover="#3270cc", on_accent="#ffffff", focus="#5e95e8", selection="#203556",
        danger="#f0716a", success="#4fc08d", warning="#e3b04b", info="#7eaef0",
        added="#173a2b", removed="#45202a", moved="#30264a", guessed="#41381a",
    ),
    "A-light": dict(
        window="#eef1f6", panel="#ffffff", raised="#f7f9fc", hover="#e6ebf3", alt_row="#f5f7fa",
        separator="#d9dfe8", button_border="#c4ccd9", border="#717c90",
        text="#18202e", text_secondary="#4f5a6e", text_disabled="#8d96a7",
        accent="#2660bd", accent_hover="#1f54a8", on_accent="#ffffff", focus="#2660bd", selection="#d8e5fa",
        danger="#c0352d", success="#1d7a4b", warning="#8a5d00", info="#2459a8",
        added="#dcf3e5", removed="#fbe1e0", moved="#ece3f8", guessed="#fbf0c9",
    ),
    "B-dark": dict(
        window="#151617", panel="#1c1d1f", raised="#252628", hover="#2e2f32", alt_row="#202123",
        separator="#323336", button_border="#3c3e41", border="#808388",
        text="#e5e6e7", text_secondary="#a6a8ac", text_disabled="#75787d",
        accent="#227588", accent_hover="#277f93", on_accent="#ffffff", focus="#5aaabb", selection="#1b383f",
        danger="#ef7a70", success="#5cbf8a", warning="#ddb055", info="#86ace0",
        added="#1a3427", removed="#43222a", moved="#2f2840", guessed="#3b3420",
    ),
    "B-light": dict(
        window="#f2f2f3", panel="#ffffff", raised="#f8f8f9", hover="#eaeaec", alt_row="#f6f6f7",
        separator="#dedfe1", button_border="#c9cacd", border="#76797e",
        text="#1b1c1e", text_secondary="#55585d", text_disabled="#9a9ca1",
        accent="#1d6878", accent_hover="#185a68", on_accent="#ffffff", focus="#1d6878", selection="#d6eaee",
        danger="#bd3a30", success="#237a4c", warning="#875c00", info="#2d5ea6",
        added="#dcf2e4", removed="#f9e0de", moved="#ebe4f5", guessed="#f7efcf",
    ),
}
# 正式程式另外寫死的狀態色收進用途：重複、缺少 → danger；有 → success；未同步 → warning；
# 待指派、譜庫清單變動 → info；沒有 → text_disabled；列底的新增、移除、移動、猜的 → 四個狀態底。
THEME_NAMES = {"A-dark": "甲 精修深藍・暗", "A-light": "甲 精修深藍・亮", "B-dark": "乙 灰加墨青・暗", "B-light": "乙 灰加墨青・亮"}
ROLE_NAMES = {
    "window": "視窗底", "panel": "面板底（清單、輸入框、分頁內容）", "raised": "凸起（按鈕、表頭、選單）", "hover": "懸停底",
    "alt_row": "交替列", "separator": "分隔線", "button_border": "按鈕邊框", "border": "輸入框邊框",
    "text": "主要文字", "text_secondary": "次要文字", "text_disabled": "停用文字",
    "accent": "強調色", "accent_hover": "強調色懸停", "on_accent": "強調色上的文字", "focus": "焦點框",
    "selection": "選取底", "danger": "危險", "success": "成功", "warning": "警告", "info": "說明（待指派、清單變動）",
    "added": "狀態底：新增", "removed": "狀態底：移除", "moved": "狀態底：移動", "guessed": "狀態底：猜的",
}
# （前景, 底色）；文字 4.5:1，元件 3:1，停用文字照 WCAG 不設門檻、只列出來
TEXT_PAIRS = [
    ("text", "window"), ("text", "panel"), ("text", "raised"), ("text", "hover"), ("text", "alt_row"),
    ("text", "selection"), ("text_secondary", "window"), ("text_secondary", "panel"), ("text_secondary", "raised"),
    ("text_secondary", "alt_row"), ("on_accent", "accent"), ("on_accent", "accent_hover"),
    ("danger", "window"), ("danger", "panel"), ("success", "window"), ("success", "panel"),
    ("warning", "window"), ("warning", "panel"), ("info", "window"), ("info", "panel"),
    ("text", "added"), ("text", "removed"), ("text", "moved"), ("text", "guessed"),
]
# 勾選框的邊框一律用 border，落在各種列底上；勾選狀態靠強調色上的白勾（同「強調色上的文字」那組）。
# 主要按鈕的焦點框也用強調色上的白色，所以同樣看那組。單選鈕的外圈是強調色，落在面板底與視窗底。
UI_PAIRS = [("border", bg) for bg in ("panel", "window", "alt_row", "selection", "added", "removed", "moved", "guessed")]
UI_PAIRS += [("focus", "panel"), ("focus", "window"), ("accent", "panel"), ("accent", "window")]
INFO_PAIRS = [("text_disabled", "panel"), ("text_disabled", "window"), ("separator", "panel"), ("button_border", "raised"),
              ("selection", "panel")]

SECTION_COLORS = ("#3B82F6", "#10B981", "#F59E0B", "#EF4444", "#8B5CF6", "#EC4899", "#06B6D4", "#F97316")
PROTO_BG, PROTO_FG = "#f5c518", "#111111"


def _luminance(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    channels = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(a: str, b: str) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def contrast_rows(key):
    """[(前景用途, 底色用途, 比值, 門檻或 None)]"""
    t = THEMES[key]
    rows = [(a, b, contrast(t[a], t[b]), 4.5) for a, b in TEXT_PAIRS]
    rows += [(a, b, contrast(t[a], t[b]), 3.0) for a, b in UI_PAIRS]
    rows += [(a, b, contrast(t[a], t[b]), None) for a, b in INFO_PAIRS]
    return rows


def print_check():
    keys = list(THEMES)
    print("| 前景 | 底色 | 門檻 | " + " | ".join(THEME_NAMES[k] for k in keys) + " |")
    print("|---|---|---|" + "---|" * len(keys))
    for i, (a, b, _r, need) in enumerate(contrast_rows(keys[0])):
        cells = []
        for k in keys:
            r = contrast_rows(k)[i][2]
            cells.append(f"{r:.2f}" + ("" if need is None or r >= need else " 未達"))
        print(f"| {ROLE_NAMES[a]} | {ROLE_NAMES[b]} | {'—' if need is None else f'{need}:1'} | " + " | ".join(cells) + " |")
    print()
    print("| 用途 | " + " | ".join(THEME_NAMES[k] for k in keys) + " |")
    print("|---|" + "---|" * len(keys))
    for role in THEMES[keys[0]]:
        print(f"| {ROLE_NAMES[role]} `{role}` | " + " | ".join(f"`{THEMES[k][role]}`" for k in keys) + " |")


# --- 樣式表 -----------------------------------------------------------------

def _icons(t, folder):
    def write(name, svg):
        path = os.path.join(folder, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(svg)
        return path.replace("\\", "/")
    check = write("check.svg", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><path d="M3.5 8.5l3 3 6-6.5" '
                  f'stroke="{t["on_accent"]}" stroke-width="2.2" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg>')
    arrow = write("arrow.svg", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><path d="M4 6l4 4 4-4" '
                  f'stroke="{t["text_secondary"]}" stroke-width="1.8" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg>')
    return check, arrow


# 24×24 線條圖示（stroke 用主要文字色）
ICON_PATHS = {
    "import": "M6 3h8l4 4v14H6z M14 3v4h4 M12 10v7 M9 14l3 3 3-3",
    "split": "M4 4h7v16H4z M13 4h7v16h-7z",
    "rotate": "M20 12a8 8 0 1 1-2.3-5.6 M20 4v5h-5",
    "add_group": "M3 6h6l2 2h10v11H3z M12 11v6 M9 14h6",
    "deposit": "M3 6h18v4H3z M5 10v10h14V10 M12 18v-6 M9.5 14.5L12 12l2.5 2.5",
    "publish": "M3 11l18-8-7 18-3-7z M11 14l10-11",
}


def action_icon(key, t, folder):
    path = os.path.join(folder, f"icon_{key}.svg")
    with open(path, "w", encoding="utf-8") as f:
        f.write('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="' + ICON_PATHS[key] + f'" stroke="{t["text"]}" '
                'stroke-width="1.6" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg>')
    return QIcon(path)


def build_qss(t, folder):
    check, arrow = _icons(t, folder)
    return f"""
* {{ font-size: 14px; }}
QMainWindow, QDialog, #screen {{ background: {t['window']}; }}
QLabel {{ color: {t['text']}; padding: 0; }}
QLabel[role="title"] {{ font-size: 20px; font-weight: 600; }}
QLabel[role="heading"] {{ font-size: 16px; font-weight: 600; }}
QLabel[role="secondary"] {{ color: {t['text_secondary']}; }}
QLabel[role="caption"] {{ color: {t['text_secondary']}; font-size: 12px; }}
QLabel[role="success"] {{ color: {t['success']}; font-size: 12px; }}
QLabel[role="info"] {{ color: {t['info']}; font-size: 12px; }}
QLabel[role="warning"] {{ color: {t['warning']}; font-size: 12px; }}
QLabel[role="danger"] {{ color: {t['danger']}; font-size: 12px; }}
QLabel[role="empty"] {{ color: {t['text_secondary']}; font-size: 16px; }}

QMenuBar {{ background: {t['window']}; border-bottom: 1px solid {t['separator']}; padding: 2px 8px; color: {t['text']}; }}
QMenuBar::item {{ padding: 4px 12px; border-radius: 4px; }}
QMenuBar::item:selected {{ background: {t['hover']}; }}
QMenu {{ background: {t['raised']}; border: 1px solid {t['separator']}; padding: 4px; color: {t['text']}; }}
QMenu::item {{ padding: 4px 32px 4px 24px; border-radius: 4px; }}
QMenu::item:selected {{ background: {t['selection']}; color: {t['text']}; }}
QMenu::item:disabled {{ color: {t['text_disabled']}; }}
QMenu::separator {{ height: 1px; background: {t['separator']}; margin: 4px 8px; }}
QToolTip {{ background: {t['raised']}; color: {t['text']}; border: 1px solid {t['separator']}; padding: 4px 8px; }}

QToolBar {{ background: {t['window']}; border: none; border-bottom: 1px solid {t['separator']}; padding: 4px 12px; spacing: 4px; }}
QToolBar::separator {{ background: {t['separator']}; width: 1px; height: 1px; margin: 4px 8px; }}
QToolBar#plainBar QToolButton {{ padding: 4px 12px; min-height: 22px; max-height: 22px; border: 1px solid transparent; border-radius: 4px; color: {t['text']}; }}
QToolBar#plainBar QToolButton:hover {{ background: {t['hover']}; }}
QToolBar#plainBar QLabel {{ color: {t['text_secondary']}; font-size: 12px; padding: 0 4px 0 12px; }}
QToolBar#segBar {{ padding: 8px 16px; }}
QToolButton[seg] {{
    background: {t['raised']}; color: {t['text']}; border: 1px solid {t['button_border']}; border-radius: 0;
    padding: 4px 12px; min-height: 22px; max-height: 22px;
}}
QToolButton[seg]:hover {{ background: {t['hover']}; }}
QToolButton[seg]:disabled {{ color: {t['text_disabled']}; background: {t['window']}; border-color: {t['separator']}; }}
QToolButton[seg="only"] {{ border-radius: 4px; }}
QToolButton[seg="first"] {{ border-top-left-radius: 4px; border-bottom-left-radius: 4px; }}
QToolButton[seg="mid"] {{ border-left: none; }}
QToolButton[seg="last"] {{ border-left: none; border-top-right-radius: 4px; border-bottom-right-radius: 4px; }}
QToolButton[seg][popupMode="1"] {{ padding-right: 32px; }}
QToolButton::menu-button {{ border: none; border-left: 1px solid {t['button_border']}; width: 24px; }}
QToolButton::menu-arrow {{ image: url("{arrow}"); width: 12px; height: 12px; }}
QToolBar#iconBar, QToolBar#railBar {{ padding: 4px 12px; spacing: 2px; }}
QToolBar#railBar {{ border-bottom: none; border-right: 1px solid {t['separator']}; padding: 12px 4px; }}
QToolBar#iconBar QToolButton, QToolBar#railBar QToolButton {{
    color: {t['text']}; font-size: 12px; border: 1px solid transparent; border-radius: 4px; padding: 4px 8px; min-width: 48px;
}}
QToolBar#iconBar QToolButton:hover, QToolBar#railBar QToolButton:hover {{ background: {t['hover']}; }}
QToolBar#iconBar QToolButton:disabled, QToolBar#railBar QToolButton:disabled {{ color: {t['text_disabled']}; }}
QToolBar#iconBar QToolButton[popupMode="1"], QToolBar#railBar QToolButton[popupMode="1"] {{ padding-right: 24px; }}
QToolBar#railBar QToolButton {{ min-width: 56px; }}

QPushButton, QToolButton#more {{
    background: {t['raised']}; color: {t['text']}; border: 1px solid {t['button_border']};
    border-radius: 4px; padding: 4px 12px; min-height: 22px;
}}
QPushButton:hover, QToolButton#more:hover {{ background: {t['hover']}; }}
QPushButton:pressed {{ background: {t['separator']}; }}
QPushButton:focus {{ border: 2px solid {t['focus']}; padding: 3px 11px; }}
QToolButton#more:disabled {{ color: {t['text_disabled']}; background: {t['window']}; border-color: {t['separator']}; }}
QPushButton:disabled {{ color: {t['text_disabled']}; background: {t['window']}; border-color: {t['separator']}; }}
QPushButton[kind="primary"] {{ background: {t['accent']}; color: {t['on_accent']}; border: 1px solid {t['accent']}; font-weight: 600; }}
QPushButton[kind="primary"]:hover {{ background: {t['accent_hover']}; border-color: {t['accent_hover']}; }}
QPushButton[kind="primary"]:focus {{ border: 2px solid {t['on_accent']}; }}
QPushButton[kind="primary"]:disabled, QPushButton[kind="step"][primary="true"]:disabled {{
    background: {t['window']}; color: {t['text_disabled']}; border-color: {t['separator']};
}}
QPushButton[btnSize="large"] {{ padding: 6px 24px; }}
QPushButton[btnSize="large"]:focus {{ padding: 5px 23px; }}
QPushButton[btnSize="small"] {{ padding: 1px 8px; min-height: 20px; font-size: 12px; }}
QPushButton[btnSize="small"]:focus {{ padding: 0 7px; }}
QPushButton[kind="step"] {{ background: transparent; border: 1px solid transparent; text-align: left; padding: 4px 12px; }}
QPushButton[kind="step"]:hover {{ background: {t['hover']}; }}
QPushButton[kind="step"]:focus {{ border: 2px solid {t['focus']}; padding: 3px 11px; }}
QPushButton[kind="step"][primary="true"] {{ background: {t['accent']}; color: {t['on_accent']}; border-color: {t['accent']}; }}
QPushButton[kind="step"][primary="true"]:hover {{ background: {t['accent_hover']}; }}
QPushButton[kind="step"][primary="true"]:focus {{ border: 2px solid {t['on_accent']}; }}
QToolButton#more {{ padding-right: 24px; min-height: 22px; max-height: 22px; }}
QToolButton#more::menu-indicator {{ image: url("{arrow}"); subcontrol-position: right center; right: 8px; width: 12px; }}

QLineEdit, QComboBox {{
    background: {t['panel']}; color: {t['text']}; border: 1px solid {t['border']};
    border-radius: 4px; padding: 4px 8px; min-height: 22px; selection-background-color: {t['selection']};
    selection-color: {t['text']};
}}
QLineEdit:focus, QComboBox:focus {{ border: 2px solid {t['focus']}; padding: 3px 7px; }}
QComboBox:focus {{ padding-right: 31px; }}
QLineEdit:disabled, QComboBox:disabled {{ color: {t['text_disabled']}; background: {t['window']}; border-color: {t['separator']}; }}
QLineEdit[readOnly="true"] {{ background: {t['window']}; color: {t['text_secondary']}; }}
QComboBox {{ padding-right: 32px; combobox-popup: 0; }}
QComboBox::drop-down {{ border: none; width: 24px; subcontrol-position: right center; }}
QComboBox::down-arrow {{ image: url("{arrow}"); width: 14px; height: 14px; }}
QComboBox QAbstractItemView {{
    background: {t['raised']}; color: {t['text']}; border: 1px solid {t['separator']}; padding: 4px;
    selection-background-color: {t['selection']}; selection-color: {t['text']}; outline: none;
}}

QTabWidget::pane {{ border: 1px solid {t['separator']}; background: {t['panel']}; border-radius: 4px; top: -1px; }}
QTabBar::tab {{
    background: transparent; color: {t['text_secondary']}; padding: 8px 16px; margin-right: 2px;
    border: 1px solid transparent; border-bottom: none; border-top-left-radius: 4px; border-top-right-radius: 4px;
}}
QTabBar::tab:selected {{ background: {t['panel']}; color: {t['text']}; border-color: {t['separator']}; font-weight: 600; }}
QTabBar::tab:hover:!selected {{ background: {t['hover']}; color: {t['text']}; }}

QListWidget, QTreeWidget, QTableWidget {{
    background: {t['panel']}; color: {t['text']}; border: 1px solid {t['separator']}; border-radius: 4px;
    alternate-background-color: {t['alt_row']}; outline: none; gridline-color: {t['separator']};
    selection-background-color: {t['selection']}; selection-color: {t['text']};
}}
QListWidget::item, QTreeWidget::item {{ padding: 4px 8px; }}
QListWidget::item:selected, QTreeWidget::item:selected, QTableWidget::item:selected {{ background: {t['selection']}; color: {t['text']}; }}
QHeaderView::section {{
    background: {t['raised']}; color: {t['text_secondary']}; border: none; border-bottom: 1px solid {t['separator']};
    border-right: 1px solid {t['separator']}; padding: 4px 8px; font-size: 12px;
}}

QCheckBox, QRadioButton {{ color: {t['text']}; spacing: 8px; }}
QCheckBox::indicator, QRadioButton::indicator, QTableView::indicator {{ width: 16px; height: 16px; border: 1px solid {t['border']}; background: {t['panel']}; }}
QCheckBox::indicator, QTableView::indicator {{ border-radius: 4px; }}
QRadioButton::indicator {{ border-radius: 9px; }}
QCheckBox::indicator:checked, QTableView::indicator:checked {{ background: {t['accent']}; image: url("{check}"); }}
QRadioButton::indicator:checked {{ background: {t['on_accent']}; border: 5px solid {t['accent']}; width: 8px; height: 8px; }}
QCheckBox:disabled, QRadioButton:disabled {{ color: {t['text_disabled']}; }}

QProgressBar {{ background: {t['panel']}; border: 1px solid {t['border']}; border-radius: 4px; height: 8px; max-height: 8px; }}
QProgressBar::chunk {{ background: {t['text_secondary']}; border-radius: 3px; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ width: 8px; background: transparent; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {t['text_disabled']}; border-radius: 3px; min-height: 24px; }}
QScrollBar:horizontal {{ height: 8px; background: transparent; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {t['text_disabled']}; border-radius: 3px; min-width: 24px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QSplitter::handle {{ background: {t['window']}; }}
QSplitter::handle:hover {{ background: {t['separator']}; }}
QFrame[role="rule"] {{ background: {t['separator']}; max-height: 1px; min-height: 1px; border: none; }}
QFrame[role="card"] {{ background: {t['panel']}; border: 1px solid {t['separator']}; border-radius: 4px; }}

#protoBar {{ background: {PROTO_BG}; }}
#protoBar QLabel {{ color: {PROTO_FG}; font-weight: 600; font-size: 12px; padding: 0 4px; }}
#protoBar QPushButton {{
    background: #fff3b8; color: {PROTO_FG}; border: 1px solid #b8920a; border-radius: 4px;
    padding: 2px 8px; min-height: 20px; font-size: 12px; font-weight: normal;
}}
#protoBar QPushButton:checked {{ background: {PROTO_FG}; color: {PROTO_BG}; border-color: {PROTO_FG}; font-weight: 600; }}
#protoBar QPushButton:focus {{ padding: 2px 8px; border: 1px solid #b8920a; }}
"""


def build_palette(t):
    p = QPalette()
    for role, key in [(QPalette.Window, "window"), (QPalette.WindowText, "text"), (QPalette.Base, "panel"),
                      (QPalette.AlternateBase, "alt_row"), (QPalette.ToolTipBase, "raised"), (QPalette.ToolTipText, "text"),
                      (QPalette.Text, "text"), (QPalette.Button, "raised"), (QPalette.ButtonText, "text"),
                      (QPalette.Highlight, "selection"), (QPalette.HighlightedText, "text"),
                      (QPalette.PlaceholderText, "text_secondary"), (QPalette.Link, "info")]:
        p.setColor(role, QColor(t[key]))
    for role in (QPalette.Text, QPalette.ButtonText, QPalette.WindowText):
        p.setColor(QPalette.Disabled, role, QColor(t["text_disabled"]))
    return p


# --- 小工具 -----------------------------------------------------------------

def label(text, role=None):
    w = QLabel(text)
    if role:
        w.setProperty("role", role)
    return w


def button(text, kind=None, size=None, tip=None):
    b = QPushButton(text)
    if kind:
        b.setProperty("kind", kind)
    if size:
        b.setProperty("btnSize", size)  # 不用 size：那是 QWidget 內建屬性，寫字串會靜默失敗
    if tip:
        b.setToolTip(tip)
    return b


def rule():
    f = QFrame()
    f.setProperty("role", "rule")
    return f


def hbox(*items, spacing=8, margins=(0, 0, 0, 0)):
    lay = QHBoxLayout()
    lay.setSpacing(spacing)
    lay.setContentsMargins(*margins)
    for it in items:
        if it == "stretch":
            lay.addStretch(1)
        elif isinstance(it, int):
            lay.addSpacing(it)
        elif isinstance(it, QWidget):
            lay.addWidget(it)
        else:
            lay.addLayout(it)
    return lay


# --- 假資料 -----------------------------------------------------------------

PIECE = "春江花月夜"
# 聲部、最少、最多、以上、聲部組、狀態（None、guessed、removed、moved）
VOICES = [
    ("梆笛", "1", "1", False, "吹管", None), ("曲笛", "1", "2", False, "吹管", None), ("笙", "1", "2", False, "吹管", None),
    ("揚琴", "1", "1", False, "彈撥", None), ("琵琶", "2", "3", False, "彈撥", "guessed"),
    ("中阮", "1", "2", False, "彈撥", "moved"), ("大阮", "1", "1", False, "彈撥", "removed"),
    ("二胡 I", "4", "6", True, "拉弦", None), ("二胡 II", "4", "6", True, "拉弦", None), ("中胡", "2", "3", False, "拉弦", None),
    ("大提琴", "2", "2", False, "拉弦", None), ("低音提琴", "1", "1", False, "拉弦", None),
]
STATUS_TEXT = {"guessed": "（猜的）", "removed": "（譜庫已移除）", "moved": "（移到第 7）"}
UNGROUPED = ["茉莉花_總譜.pdf", "茉莉花_梆笛.pdf", "茉莉花_揚琴.pdf", "茉莉花_二胡.pdf", "演出順序.pdf"]

# 動作：(文字, 快捷鍵)
ACT = {
    "new": ("新增專案(&N)", "Ctrl+N"), "open": ("開啟專案(&O)…", "Ctrl+O"), "save": ("儲存(&S)", "Ctrl+S"),
    "save_as": ("另存新檔(&A)…", "Ctrl+Shift+S"), "undo": ("復原(&U)", "Ctrl+Z"), "redo": ("重做(&R)", "Ctrl+Y"),
    "import_files": ("匯入檔案(&F)…", "Ctrl+I"), "import_folder": ("匯入資料夾(&D)…", "Ctrl+Shift+I"),
    "add_group": ("新增群組(&G)", "Ctrl+G"), "link": ("連結為樂章(&M)…", None),
    "split": ("分割 PDF(&S)…", "Ctrl+D"), "rotate": ("旋轉 PDF(&T)…", "Ctrl+T"),
    "compress": ("壓縮 PDF(&C)…", None), "compress_folder": ("壓縮資料夾(&O)…", None),
    "workspace": ("開啟工作區(&W)", None), "cleanup": ("清理工作區(&L)…", None),
    "rename": ("預覽並重新命名(&R)…", "Ctrl+R"), "publish": ("發譜(&P)…", "Ctrl+P"),
    "catalog": ("開啟譜庫(&O)", "Ctrl+L"), "deposit": ("存入譜庫(&D)…", "Ctrl+Shift+L"),
    "clear": ("清除本機檔案(&C)…", None), "catalog_settings": ("譜庫設定(&S)…", None),
    "log": ("開啟紀錄資料夾(&L)", None), "about": ("關於泠靈小工具(&A)", None),
}


def plain(key):
    return ACT[key][0].split("(&")[0].rstrip("…")


def tip(key):
    text, shortcut = ACT[key]
    return f"{plain(key)}（{shortcut}）" if shortcut else plain(key)


# 背景工作中停用的動作：會動到檔案或專案的（照案卷〈背景執行〉）
BUSY_DISABLED = {"save", "save_as", "undo", "redo", "import_files", "import_folder", "add_group", "link", "split", "rotate",
                 "compress", "compress_folder", "rename", "publish", "deposit", "clear", "cleanup"}


# --- 主視窗 -----------------------------------------------------------------

class MainScreen(QMainWindow):
    """主視窗；layout 是 1、2、3 三種排法"""

    def __init__(self, proto, layout, theme, new_project, busy):
        super().__init__()
        self.setWindowFlags(Qt.Widget)
        self.proto, self.layout_key, self.t, self.new_project, self.busy = proto, layout, THEMES[theme], new_project, busy
        self._build_menus()
        central = QWidget()
        central.setObjectName("screen")
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        if layout == "2":
            root.addWidget(self._step_bar())
        self.toolbar = proto.toolbar if layout == "3" else None
        if self.toolbar == "plain":
            self.addToolBar(self._tool_bar())
        elif self.toolbar == "seg":
            self.addToolBar(self._seg_bar())
        elif self.toolbar == "icon":
            self.addToolBar(self._icon_bar(Qt.Horizontal))
        elif self.toolbar == "rail":
            self.addToolBar(Qt.LeftToolBarArea, self._icon_bar(Qt.Vertical))
        body = QVBoxLayout()
        body.setContentsMargins(16, 12, 16, 12)
        body.setSpacing(12)
        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(12)
        splitter.addWidget(self._instrumentation())
        splitter.addWidget(self._groups())
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([460, 700])
        body.addWidget(splitter, stretch=1)
        body.addLayout(self._naming_row())
        root.addLayout(body, stretch=1)
        root.addWidget(rule())
        root.addLayout(self._action_row())

    # 選單 -------------------------------------------------------------------

    def _act(self, menu, key):
        text, shortcut = ACT[key]
        a = QAction(text, self)
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
        a.triggered.connect(lambda: self.noop(key))
        a.setEnabled(not (self.busy and key in BUSY_DISABLED))
        menu.addAction(a)
        return a

    def _build_menus(self):
        mb = self.menuBar()
        m = mb.addMenu("檔案(&F)")
        for k in ("new", "open"):
            self._act(m, k)
        recent = m.addMenu("最近開啟(&R)")
        recent.addAction("2026 秋季公演.lingling")
        recent.addAction("2026 春季公演.lingling")
        m.addSeparator()
        for k in ("save", "save_as"):
            self._act(m, k)
        m = mb.addMenu("編輯(&E)")
        for k in ("undo", "redo"):
            self._act(m, k)
        m.addSeparator()
        for k in ("add_group", "link"):
            self._act(m, k)
        if self.layout_key == "2":
            # 排法二：一個「流程」選單照順序排六步
            m = mb.addMenu("流程(&W)")
            for k, n in (("import_files", 1), ("import_folder", 1), ("split", 2), ("add_group", 3), ("rename", 4),
                         ("deposit", 5), ("publish", 6)):
                a = self._act(m, k)
                a.setText(f"{n}  {a.text()}")
                if k in ("import_folder", "add_group", "rename", "deposit"):
                    m.addSeparator()
            m = mb.addMenu("譜庫(&L)")
            for k in ("catalog", "clear", "catalog_settings"):
                self._act(m, k)
            m = mb.addMenu("工具(&T)")
            for k in ("rotate", "compress", "compress_folder"):
                self._act(m, k)
            m.addSeparator()
            for k in ("workspace", "cleanup"):
                self._act(m, k)
        else:
            m = mb.addMenu("匯入(&I)")
            for k in ("import_files", "import_folder"):
                self._act(m, k)
            m = mb.addMenu("譜庫(&L)")
            for k in ("catalog", "deposit", "clear"):
                self._act(m, k)
            m.addSeparator()
            self._act(m, "catalog_settings")
            m = mb.addMenu("工具(&T)")
            for k in ("split", "rotate", "compress", "compress_folder"):
                self._act(m, k)
            m.addSeparator()
            for k in ("rename", "publish"):
                self._act(m, k)
            m.addSeparator()
            for k in ("workspace", "cleanup"):
                self._act(m, k)
        m = mb.addMenu("檢視(&V)")
        look = m.addMenu("外觀(&A)")
        group = QActionGroup(self)
        dark = self.proto.theme.endswith("dark")
        for text, mode, checked in (("跟隨系統(&S)", "system", False), ("亮色(&L)", "light", not dark), ("暗色(&D)", "dark", dark)):
            a = QAction(text, self, checkable=True)
            a.setChecked(checked)
            a.triggered.connect(lambda _=False, md=mode: self.proto.set_mode(md))
            group.addAction(a)
            look.addAction(a)
        lang = m.addMenu("語言(&G)")
        lang.addAction("繁體中文")
        lang.addAction("English")
        m = mb.addMenu("說明(&H)")
        for k in ("log", "about"):
            self._act(m, k)

    # 排法二：流程列 ---------------------------------------------------------

    def _step_bar(self):
        bar = QWidget()
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(16, 8, 16, 8)
        lay.setSpacing(4)
        # 第二行只寫專案裡查得到的事實，不假設程式追蹤存入與發譜的進度
        steps = [("1", "匯入", "未分組 5 份", "import_files"), ("2", "分割", "合訂譜拆成分譜", "split"),
                 ("3", "編制", "2 個群組", "add_group"), ("4", "重新命名", "11 份分譜", "rename"),
                 ("5", "存入", "存到譜庫", "deposit"), ("6", "發譜", "寄給團員", "publish")]
        for i, (n, name, state, key) in enumerate(steps):
            if i:
                lay.addWidget(label("›", "secondary"))
            b = button(f"{n}  {name}\n{state}", "step", tip=tip(key))
            if key in ("rename", "publish"):
                b.setProperty("primary", "true")
            b.setEnabled(not (self.busy and key in BUSY_DISABLED))
            b.clicked.connect(lambda _=False, k=key: self.noop(k))
            lay.addWidget(b, stretch=1)
        wrap = QWidget()
        w = QVBoxLayout(wrap)
        w.setContentsMargins(0, 0, 0, 0)
        w.setSpacing(0)
        w.addWidget(bar)
        w.addWidget(rule())
        return wrap

    # 排法三：工具列 ---------------------------------------------------------

    def _tool_bar(self):
        tb = QToolBar()
        tb.setObjectName("plainBar")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonTextOnly)
        sections = [("準備", ["import_files", "import_folder", "split", "rotate"]), ("編制", ["add_group", "link"]),
                    ("交付", ["deposit", "publish"])]
        for i, (title, keys) in enumerate(sections):
            if i:
                tb.addSeparator()
            tb.addWidget(QLabel(title))
            for k in keys:
                a = QAction(plain(k), self)
                a.setToolTip(tip(k))
                a.setEnabled(not (self.busy and k in BUSY_DISABLED))
                a.triggered.connect(lambda _=False, kk=k: self.noop(kk))
                tb.addAction(a)
        return tb

    def _import_menu(self, parent):
        menu = QMenu(parent)
        for k in ("import_files", "import_folder"):
            a = menu.addAction(plain(k) + "…")
            a.triggered.connect(lambda _=False, kk=k: self.noop(kk))
        return menu

    def _tool(self, key, text=None, icon=None, seg=None, menu=None):
        """工具列與就地放置共用的按鈕；menu 給了就是按本體做預設動作、按箭頭展開的分裂按鈕"""
        b = QToolButton()
        b.setText(text or plain(key))
        b.setToolTip(tip(key))
        if icon:
            b.setIcon(action_icon(icon, self.t, self.proto.icons))
        if seg:
            b.setProperty("seg", seg)
        if menu:
            b.setMenu(menu)
            b.setPopupMode(QToolButton.MenuButtonPopup)
            b.setProperty("popupMode", "1")
        b.setEnabled(not (self.busy and key in BUSY_DISABLED))
        b.clicked.connect(lambda _=False: self.noop(key))
        return b

    def _segments(self, groups):
        """groups：[[(key, 文字, menu)]]；同一組的按鈕相連"""
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        for group in groups:
            if group == "stretch":
                row.addStretch(1)
                continue
            seg = QHBoxLayout()
            seg.setSpacing(0)
            for i, (key, text, menu) in enumerate(group):
                pos = "only" if len(group) == 1 else "first" if i == 0 else "last" if i == len(group) - 1 else "mid"
                seg.addWidget(self._tool(key, text, seg=pos, menu=menu))
            row.addLayout(seg)
        return row

    # 工具列一：分組按鈕。連結為樂章不放（在「此群組 ▾」與「編輯」選單）
    def _seg_bar(self):
        tb = QToolBar()
        tb.setObjectName("segBar")
        tb.setMovable(False)
        holder = QWidget()
        holder.setLayout(self._segments([
            [("import_files", "匯入", self._import_menu(holder))],
            [("split", "分割 PDF", None), ("rotate", "旋轉 PDF", None)],
            [("add_group", "新增群組", None)],
            "stretch",
            [("deposit", "存入譜庫", None), ("publish", "發譜", None)],
        ]))
        holder.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tb.addWidget(holder)
        return tb

    # 工具列二、三：圖示加文字（橫的在選單下，直的在視窗左側）
    def _icon_bar(self, orientation):
        tb = QToolBar()
        tb.setObjectName("iconBar" if orientation == Qt.Horizontal else "railBar")
        tb.setMovable(False)
        tb.setOrientation(orientation)
        tb.setIconSize(QSize(20, 20))
        items = [("import_files", "匯入", "import", True), None, ("split", "分割", "split", False),
                 ("rotate", "旋轉", "rotate", False), None, ("add_group", "新增群組", "add_group", False), "stretch",
                 ("deposit", "存入譜庫", "deposit", False), ("publish", "發譜", "publish", False)]
        for item in items:
            if item is None:
                tb.addSeparator()
            elif item == "stretch":
                gap = QWidget()
                gap.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
                tb.addWidget(gap)
            else:
                key, text, icon, has_menu = item
                b = self._tool(key, text, icon=icon, menu=self._import_menu(tb) if has_menu else None)
                b.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
                tb.addWidget(b)
        return tb

    # 左：編制表 -------------------------------------------------------------

    def _instrumentation(self):
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        link = button("連到譜庫…")
        linked = label("譜庫：春江花月夜 › 秦鵬章 編", "caption")
        linked.setVisible(not self.new_project)
        lay.addLayout(hbox(label("編制表", "heading"), "stretch", linked, link))
        stack = QStackedWidget()
        lay.addWidget(stack, stretch=1)
        empty = QWidget()
        e = QVBoxLayout(empty)
        e.setContentsMargins(16, 16, 16, 16)
        e.setSpacing(12)
        e.addStretch(1)
        msg = label("先建立群組並選取", "empty")
        msg.setAlignment(Qt.AlignCenter)
        e.addWidget(msg)
        add = button("新增群組", tip=tip("add_group"))
        add.clicked.connect(lambda: self.say("原型：新增群組"))
        e.addLayout(hbox("stretch", add, "stretch"))
        e.addStretch(2)
        stack.addWidget(empty)
        stack.addWidget(self._instrumentation_body())
        stack.setCurrentIndex(0 if self.new_project else 1)
        link.setEnabled(not self.new_project and not self.busy)
        stack.setEnabled(not self.busy)
        return box

    def _instrumentation_body(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        mm, ss = QLineEdit("6"), QLineEdit("30")
        for f in (mm, ss):
            f.setFixedWidth(56)
            f.setAlignment(Qt.AlignRight)
        grid.addWidget(label("時長"), 0, 0)
        grid.addLayout(hbox(mm, label("分"), ss, label("秒"), "stretch"), 0, 1)
        preset, copy = QComboBox(), QComboBox()
        preset.addItems(["載入預設樂器表", "國樂團（標準）", "國樂團（小編制）", "絲竹室內樂"])
        copy.addItems(["從其他群組複製", "茉莉花"])
        grid.addWidget(label("樂器表"), 1, 0)
        grid.addLayout(hbox(preset, copy, "stretch"), 1, 1)
        grid.setColumnStretch(1, 1)
        lay.addLayout(grid)
        lay.addWidget(label("譜庫的聲部清單變了，變動寫在聲部名稱後。", "info"))
        table = QTableWidget(len(VOICES), 6)
        table.setHorizontalHeaderLabels(["本專案有", "聲部", "最少", "最多", "以上", "聲部組"])
        table.verticalHeader().setVisible(False)
        table.setAlternatingRowColors(True)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setShowGrid(False)
        table.verticalHeader().setDefaultSectionSize(32)
        h = table.horizontalHeader()
        for c in range(6):
            h.setSectionResizeMode(c, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.Stretch)
        for r, (name, lo, hi, plus, family, status) in enumerate(VOICES):
            cells = [QTableWidgetItem(), QTableWidgetItem(name + STATUS_TEXT.get(status, "")), QTableWidgetItem(lo),
                     QTableWidgetItem(hi), QTableWidgetItem(), QTableWidgetItem(family)]
            cells[0].setCheckState(Qt.Unchecked if status == "removed" else Qt.Checked)
            cells[4].setCheckState(Qt.Checked if plus else Qt.Unchecked)
            for c in (2, 3):
                cells[c].setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            for c, item in enumerate(cells):
                if status:
                    item.setBackground(QColor(self.t[status]))
                table.setItem(r, c, item)
        table.selectRow(7)
        lay.addWidget(table, stretch=1)
        entry = QLineEdit()
        entry.setPlaceholderText("輸入聲部名稱，按 Enter 新增")
        lay.addLayout(hbox(entry, button("新增")))
        lay.addLayout(hbox(button("從檔名擷取"), button("匯出樂器表…"), "stretch", button("移除選取")))
        return w

    # 右：群組 ---------------------------------------------------------------

    def _groups(self):
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        if self.layout_key != "3":
            add = button("+ 新增群組", tip=tip("add_group"))
            link = button("連結為樂章…")
            for b in (add, link):
                b.setEnabled(not self.busy)
            lay.addLayout(hbox(add, link, "stretch"))
        elif self.toolbar == "none":
            holder = QWidget()
            holder.setLayout(self._segments([[("import_files", "匯入", self._import_menu(holder))],
                                             [("add_group", "+ 新增群組", None)], "stretch"]))
            lay.addWidget(holder)
        tabs = QTabWidget()
        tabs.addTab(self._ungrouped_page(), f"未分組（{len(UNGROUPED)}）")
        if not self.new_project:
            tabs.addTab(self._group_page(), PIECE)
            tabs.addTab(QWidget(), "茉莉花")
            tabs.setCurrentIndex(1)
            tabs.setCornerWidget(self._group_menu(), Qt.TopRightCorner)
        for i in range(tabs.count()):
            tabs.widget(i).setEnabled(not self.busy)
        lay.addWidget(tabs, stretch=1)
        return box

    def _ungrouped_page(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(8)
        lay.addLayout(hbox(QCheckBox("全選"), "stretch", button("移到群組…"), button("以選取的建立群組", "primary" if self.new_project else None)))
        lst = QListWidget()
        lst.setAlternatingRowColors(True)
        lst.addItems(UNGROUPED)
        lay.addWidget(lst, stretch=1)
        lay.addWidget(label("從檔案總管拖進來也可以加入。", "caption"))
        return w

    def _group_menu(self):
        """目前群組的次要操作；刪除此群組收在這裡，不擺在群組名稱旁"""
        more = QToolButton()
        more.setObjectName("more")
        more.setText("此群組")
        more.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(more)
        menu.addAction("連結為樂章…")
        menu.addAction("從譜庫重新整理")
        menu.addSeparator()
        menu.addAction("刪除此群組…")
        more.setMenu(menu)
        more.setEnabled(not self.busy)
        return more

    def _group_page(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(12)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)

        def field(text="", width=None):
            f = QLineEdit(text)
            if width:
                f.setFixedWidth(width)
            return f
        grid.addWidget(label("群組名稱"), 0, 0)
        grid.addWidget(field(PIECE), 0, 1, 1, 3)
        grid.addWidget(label("曲名"), 1, 0)
        grid.addLayout(hbox(field(PIECE), button("自動偵測")), 1, 1)
        grid.addWidget(label("作曲家"), 1, 2)
        grid.addWidget(field("秦鵬章 編"), 1, 3)
        grid.addWidget(label("樂章"), 2, 0)
        num = field("", 56)
        num.setPlaceholderText("編號")
        name = field()
        name.setPlaceholderText("樂章名稱")
        grid.addLayout(hbox(num, name), 2, 1)
        grid.addWidget(label("曲種"), 2, 2)
        grid.addWidget(field("絲竹"), 2, 3)
        grid.addWidget(label("總譜"), 3, 0)
        score = label(f"{PIECE}_總譜.pdf")
        grid.addLayout(hbox(score, "stretch", button("從清單指定"), button("清除")), 3, 1)
        grid.addWidget(label("總譜命名為"), 3, 2)
        grid.addWidget(field("總譜"), 3, 3)
        lay.addLayout(grid)
        lay.addWidget(rule())
        lay.addLayout(hbox(label("檔案清單", "heading"), label("11 份", "caption"), "stretch",
                           label("聲部與檔案數相符：11", "success"), spacing=8))
        tree = QTreeWidget()
        tree.setHeaderLabels(["聲部", "檔案"])
        tree.setRootIsDecorated(False)
        tree.setAlternatingRowColors(True)
        tree.header().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        tree.addTopLevelItem(QTreeWidgetItem(["總譜", f"{PIECE}_總譜.pdf"]))
        for name_, *_ in VOICES:
            if name_ == "大阮":
                continue
            tree.addTopLevelItem(QTreeWidgetItem([name_, f"{PIECE}_{name_.replace(' ', '')}.pdf"]))
        tree.setCurrentItem(tree.topLevelItem(2))
        lay.addWidget(tree, stretch=1)
        if self.toolbar == "none":
            split, rotate = button("分割…", tip=tip("split")), button("旋轉…", tip=tip("rotate"))
            lay.addLayout(hbox(button("加入檔案…"), button("移到未分組"), split, rotate, "stretch", button("刪除檔案…")))
        else:
            lay.addLayout(hbox(button("加入檔案…"), button("移到未分組"), "stretch", button("刪除檔案…")))
        custom = QCheckBox("這個群組用自己的命名格式")
        fmt = QLineEdit("{序號}-{曲名}-{樂器}.pdf")
        fmt.setEnabled(False)
        custom.toggled.connect(fmt.setEnabled)
        lay.addLayout(hbox(custom, fmt))
        return w

    # 底部 -------------------------------------------------------------------

    def _naming_row(self):
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        combo = QComboBox()
        combo.addItems(["國樂團", "管弦樂團", "管樂團"])
        fmt = QLineEdit("{序號}-{曲名}-{樂器}.pdf")
        fmt.setToolTip("用「/」分段時會建立子資料夾")
        grid.addWidget(label("樂團類型"), 0, 0)
        grid.addWidget(combo, 0, 1)
        grid.addWidget(label("命名格式"), 0, 2)
        grid.addWidget(fmt, 0, 3)
        grid.addWidget(button("插入變數…"), 0, 4)
        grid.setColumnStretch(3, 1)
        return grid

    def _action_row(self):
        row = QHBoxLayout()
        row.setContentsMargins(16, 8, 16, 12)
        row.setSpacing(8)
        self.status = label("已載入「2026 秋季公演」", "secondary")
        row.addWidget(self.status, stretch=1)
        if self.busy:
            row.addWidget(label("壓縮中 4／11", "secondary"))
            bar = QProgressBar()
            bar.setRange(0, 11)
            bar.setValue(4)
            bar.setTextVisible(False)
            bar.setFixedWidth(160)
            row.addWidget(bar)
            row.addWidget(button("停止"))
        if self.layout_key == "1":
            pub = button("發譜…", "primary", "large", tip("publish"))
            pub.setEnabled(not self.busy)
            row.addWidget(pub)
        if self.toolbar == "none":
            for k in ("deposit", "publish"):
                b = button(plain(k) + "…", None, "large", tip(k))
                b.setEnabled(not self.busy)
                b.clicked.connect(lambda _=False, kk=k: self.noop(kk))
                row.addWidget(b)
        if self.layout_key in ("1", "3"):
            ren = button("預覽並重新命名…", "primary", "large", tip("rename"))
            ren.setEnabled(not self.busy and not self.new_project)
            ren.clicked.connect(lambda: self.say("原型：開啟預覽"))
            row.addWidget(ren)
        return row

    def say(self, text):
        self.status.setText(text)

    def noop(self, key):
        self.say(f"原型：「{plain(key)}」不做事")


# --- 分割視窗 ---------------------------------------------------------------

class SplitScreen(QWidget):
    """分割 PDF 視窗；點縮圖可加減分割點"""

    PAGES = 18

    def __init__(self, theme):
        super().__init__()
        self.setObjectName("screen")
        self.t = THEMES[theme]
        self.starts = {0, 3, 6, 9, 11, 14}
        self.names = ["梆笛", "曲笛", "笙", "揚琴", "琵琶", "中阮", "二胡 I", "二胡 II"]
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)
        root.addWidget(label("分割 PDF", "title"))
        group, file_ = QComboBox(), QComboBox()
        group.addItems([PIECE, "未分組", "茉莉花"])
        file_.addItems([f"{PIECE}_分譜合訂.pdf", f"{PIECE}_總譜.pdf"])
        top = QGridLayout()
        top.setHorizontalSpacing(12)
        top.addWidget(label("群組"), 0, 0)
        top.addWidget(group, 0, 1)
        top.addWidget(label("檔案"), 0, 2)
        top.addWidget(file_, 0, 3)
        top.addWidget(label(f"共 {self.PAGES} 頁", "secondary"), 0, 4)
        top.setColumnStretch(3, 1)
        root.addLayout(top)
        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(12)
        self.thumbs = QScrollArea()
        self.thumbs.setWidgetResizable(True)
        self.thumbs.setMinimumWidth(420)
        splitter.addWidget(self.thumbs)
        right = QWidget()
        right.setMinimumWidth(340)
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(8)
        clear = button("清除分割點", size="small")
        clear.clicked.connect(self._clear)
        rl.addLayout(hbox(label("分譜指派", "heading"), "stretch", clear))
        rl.addWidget(label("點縮圖設分割點；右鍵或雙擊放大。", "caption"))
        self.assign = QScrollArea()
        self.assign.setWidgetResizable(True)
        rl.addWidget(self.assign, stretch=1)
        rl.addWidget(rule())
        rl.addWidget(label("輸出到", "heading"))
        ws, custom = QRadioButton("工作區"), QRadioButton("指定資料夾")
        ws.setChecked(True)
        rl.addWidget(ws)
        path = label(f"~/泠靈/工作區/2026 秋季公演/{PIECE}", "caption")
        path.setContentsMargins(24, 0, 0, 0)
        path.setWordWrap(True)
        rl.addWidget(path)
        rl.addWidget(custom)
        folder = label("還沒選，存到合訂譜所在的資料夾：~/社團/2026 秋季公演/掃描檔/春江花月夜", "caption")
        folder.setWordWrap(True)
        browse = button("選擇資料夾…")
        folder.setEnabled(False)
        browse.setEnabled(False)
        custom.toggled.connect(folder.setEnabled)
        custom.toggled.connect(browse.setEnabled)
        folder.setContentsMargins(24, 0, 0, 0)
        rl.addWidget(folder)
        rl.addLayout(hbox(24, browse, "stretch"))
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 1)
        splitter.setSizes([700, 360])
        root.addWidget(splitter, stretch=1)
        box = QDialogButtonBox()
        box.setContentsMargins(0, 0, 0, 0)
        cancel = box.addButton(QDialogButtonBox.Cancel)
        cancel.setText("取消")
        cancel.setIcon(QIcon())
        run = box.addButton("執行分割", QDialogButtonBox.AcceptRole)
        run.setProperty("kind", "primary")
        root.addWidget(box)
        self._render()

    def _sections(self):
        s = sorted(self.starts)
        return [(a, (s[i + 1] if i + 1 < len(s) else self.PAGES) - 1) for i, a in enumerate(s)]

    def _clear(self):
        self.starts = {0}
        self._render()

    def _toggle(self, page):
        if page:
            self.starts ^= {page}
            self._render()

    def _page(self, n, color, start):
        pm = QPixmap(96, 132)
        pm.fill(QColor("#ffffff"))
        p = QPainter(pm)
        p.setPen(QPen(QColor("#9aa0a8"), 1))
        for sys_ in range(4):
            y0 = 20 + sys_ * 28
            for line in range(5):
                p.drawLine(QPointF(10, y0 + line * 3), QPointF(86, y0 + line * 3))
        p.setPen(QPen(QColor(color), 4))
        p.drawLine(QPointF(2, 0), QPointF(2, 132))
        if start:
            p.setPen(QPen(QColor(color), 3))
            p.drawRect(QRectF(1.5, 1.5, 93, 129))
        p.end()
        frame = QWidget()
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        img = QLabel()
        img.setPixmap(pm)
        img.setCursor(Qt.PointingHandCursor)
        img.mousePressEvent = lambda _e, pg=n: self._toggle(pg)
        lay.addWidget(img)
        cap = label(f"第 {n + 1} 頁", "caption")
        cap.setAlignment(Qt.AlignCenter)
        lay.addWidget(cap)
        return frame

    def _render(self):
        holder = QWidget()
        lay = QVBoxLayout(holder)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(16)
        for i, (a, b) in enumerate(self._sections()):
            color = SECTION_COLORS[i % len(SECTION_COLORS)]
            name = self.names[i] if i < len(self.names) else f"分譜 {i + 1}"
            lay.addWidget(label(f"{i + 1}  {name}　第 {a + 1}–{b + 1} 頁", "secondary"))
            grid = QGridLayout()
            grid.setHorizontalSpacing(12)
            grid.setVerticalSpacing(8)
            for j, pg in enumerate(range(a, b + 1)):
                grid.addWidget(self._page(pg, color, pg == a), j // 5, j % 5)
            grid.setColumnStretch(5, 1)
            lay.addLayout(grid)
        lay.addStretch(1)
        self.thumbs.setWidget(holder)
        rows = QWidget()
        rl = QGridLayout(rows)
        rl.setContentsMargins(0, 0, 8, 0)
        rl.setHorizontalSpacing(8)
        rl.setVerticalSpacing(8)
        for i, (a, b) in enumerate(self._sections()):
            dot = QLabel("●")
            dot.setStyleSheet(f"color: {SECTION_COLORS[i % len(SECTION_COLORS)]}; font-size: 16px;")
            entry = QLineEdit(self.names[i] if i < len(self.names) else "")
            entry.setPlaceholderText("分譜名稱")
            rl.addWidget(dot, i, 0)
            rl.addWidget(entry, i, 1)
            rl.addWidget(label(f"{a + 1}–{b + 1} 頁", "caption"), i, 2)
        rl.setColumnStretch(1, 1)
        rl.setRowStretch(len(self._sections()), 1)
        self.assign.setWidget(rows)


# --- 對比表 -----------------------------------------------------------------

class ContrastScreen(QWidget):
    def __init__(self, theme):
        super().__init__()
        self.setObjectName("screen")
        t = THEMES[theme]
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(12)
        lay.addWidget(label(f"對比表：{THEME_NAMES[theme]}", "title"))
        rows = contrast_rows(theme)
        fails = [r for r in rows if r[3] and r[2] < r[3]]
        lay.addWidget(label(f"文字 4.5:1；勾選框、單選鈕、輸入框邊框與焦點框 3:1；未達 {len(fails)} 組。最後幾列只列出、不設門檻。", "secondary"))
        table = QTableWidget(len(rows), 5)
        table.setHorizontalHeaderLabels(["前景", "底色", "範例", "對比", "門檻"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.verticalHeader().setDefaultSectionSize(32)
        h = table.horizontalHeader()
        for c in range(5):
            h.setSectionResizeMode(c, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(2, QHeaderView.Stretch)
        for r, (a, b, ratio, need) in enumerate(rows):
            sample = QTableWidgetItem("春江花月夜 Aa 123" if need != 3.0 else "▬▬▬ 邊框／焦點框")
            sample.setForeground(QColor(t[a]))
            sample.setBackground(QColor(t[b]))
            ok = need is None or ratio >= need
            for c, item in enumerate([QTableWidgetItem(f"{ROLE_NAMES[a]} {t[a]}"), QTableWidgetItem(f"{ROLE_NAMES[b]} {t[b]}"),
                                      sample, QTableWidgetItem(f"{ratio:.2f}:1" + ("" if ok else "  未達")),
                                      QTableWidgetItem("—" if need is None else f"{need}:1")]):
                table.setItem(r, c, item)
        lay.addWidget(table, stretch=1)


# --- 原型外框與切換列 -------------------------------------------------------

class Proto(QWidget):
    SCREENS = [("main", "主視窗"), ("split", "分割視窗"), ("contrast", "對比表")]
    LAYOUTS = [("1", "一 底部按鈕"), ("2", "二 流程列"), ("3", "三 工具列")]
    TOOLBARS = [("plain", "原版"), ("seg", "分組按鈕"), ("icon", "圖示加文字"), ("rail", "左側直欄"), ("none", "不要工具列")]

    def __init__(self, app, theme, layout, screen, toolbar="seg"):
        super().__init__()
        self.app = app
        self.toolbar = toolbar
        self.theme, self.layout_key, self.screen = theme, layout, screen
        self.new_project = False
        self.busy = False
        self.icons = tempfile.mkdtemp(prefix="prototype_main_theme_")
        atexit.register(shutil.rmtree, self.icons, True)
        self.setWindowTitle("泠靈小工具（原型：主視窗與分割視窗）")
        self.resize(1280, 880)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.holder = QVBoxLayout()
        root.addLayout(self.holder, stretch=1)
        root.addWidget(self._bar())
        self.content = None
        self.refresh()

    def _choice(self, lay, items, current, on_pick):
        group = QButtonGroup(self)
        buttons = {}
        for key, text in items:
            b = QPushButton(text)
            b.setCheckable(True)
            b.setFocusPolicy(Qt.NoFocus)
            b.setChecked(key == current)
            b.clicked.connect(lambda _=False, k=key: on_pick(k))
            group.addButton(b)
            lay.addWidget(b)
            buttons[key] = b
        return buttons

    def _bar(self):
        bar = QWidget()
        bar.setObjectName("protoBar")
        bar.setAttribute(Qt.WA_StyledBackground, True)
        rows = QVBoxLayout(bar)
        rows.setContentsMargins(12, 4, 12, 4)
        rows.setSpacing(4)
        lay = QHBoxLayout()
        lay.setSpacing(4)
        rows.addLayout(lay)
        lay.addWidget(QLabel("原型｜畫面"))
        self.screen_btns = self._choice(lay, self.SCREENS, self.screen, self.set_screen)
        lay.addWidget(QLabel("　配色"))
        self.theme_btns = self._choice(lay, [(k, THEME_NAMES[k]) for k in THEMES], self.theme, self.set_theme)
        lay.addWidget(QLabel("　排法"))
        self.layout_btns = self._choice(lay, self.LAYOUTS, self.layout_key, self.set_layout)
        lay.addStretch(1)
        lay = QHBoxLayout()
        lay.setSpacing(4)
        rows.addLayout(lay)
        lay.addWidget(QLabel("排法三的工具列"))
        self.toolbar_btns = self._choice(lay, self.TOOLBARS, self.toolbar, self.set_toolbar)
        lay.addStretch(1)
        for text, attr in (("模擬：新專案", "new_project"), ("模擬：背景工作中", "busy")):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setFocusPolicy(Qt.NoFocus)
            b.toggled.connect(lambda on, a=attr: self._simulate(a, on))
            lay.addWidget(b)
        return bar

    def _simulate(self, attr, on):
        setattr(self, attr, on)
        self.refresh()

    def set_screen(self, key):
        self.screen = key
        self.refresh()

    def set_theme(self, key):
        self.theme = key
        self.refresh()

    def set_toolbar(self, key):
        self.toolbar = key
        self.refresh()

    def set_layout(self, key):
        self.layout_key = key
        self.refresh()

    def set_mode(self, mode):
        if mode == "system":
            dark = QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
            mode = "dark" if dark else "light"
        self.set_theme(self.theme.split("-")[0] + "-" + mode)

    def refresh(self):
        t = THEMES[self.theme]
        self.app.setPalette(build_palette(t))
        self.app.setStyleSheet(build_qss(t, self.icons))
        for key, b in self.screen_btns.items():
            b.setChecked(key == self.screen)
        for key, b in self.theme_btns.items():
            b.setChecked(key == self.theme)
        for key, b in self.layout_btns.items():
            b.setChecked(key == self.layout_key)
            b.setEnabled(self.screen == "main")
        for key, b in self.toolbar_btns.items():
            b.setChecked(key == self.toolbar)
            b.setEnabled(self.screen == "main" and self.layout_key == "3")
        if self.content is not None:
            self.holder.removeWidget(self.content)
            self.content.deleteLater()
        if self.screen == "main":
            self.content = MainScreen(self, self.layout_key, self.theme, self.new_project, self.busy)
        elif self.screen == "split":
            self.content = SplitScreen(self.theme)
        else:
            self.content = ContrastScreen(self.theme)
        self.holder.addWidget(self.content)

    def cycle(self, items, current, step):
        keys = [k for k, _ in items]
        return keys[(keys.index(current) + step) % len(keys)]


class ArrowKeys(QObject):
    def __init__(self, proto):
        super().__init__()
        self.proto = proto

    def eventFilter(self, obj, event):
        if event.type() != QEvent.KeyPress or event.key() not in (Qt.Key_Left, Qt.Key_Right):
            return False
        focus = QApplication.focusWidget()
        if isinstance(focus, (QLineEdit, QComboBox, QTableWidget, QTreeWidget, QListWidget)):
            return False
        step = 1 if event.key() == Qt.Key_Right else -1
        p = self.proto
        if event.modifiers() & Qt.ShiftModifier:
            p.set_layout(p.cycle(Proto.LAYOUTS, p.layout_key, step))
        else:
            p.set_theme(p.cycle([(k, "") for k in THEMES], p.theme, step))
        return True


def shots(proto, folder):
    os.makedirs(folder, exist_ok=True)
    plan = []
    for theme in THEMES:
        for layout, _ in Proto.LAYOUTS:
            plan.append((f"main_{theme}_{layout}", dict(screen="main", theme=theme, layout_key=layout, new_project=False, busy=False)))
        for toolbar, _ in Proto.TOOLBARS:
            plan.append((f"main_{theme}_3{toolbar}", dict(screen="main", theme=theme, layout_key="3", toolbar=toolbar,
                                                          new_project=False, busy=False)))
        plan.append((f"main_{theme}_empty", dict(screen="main", theme=theme, layout_key="1", new_project=True, busy=False)))
        plan.append((f"main_{theme}_busy", dict(screen="main", theme=theme, layout_key="1", new_project=False, busy=True)))
        plan.append((f"split_{theme}", dict(screen="split", theme=theme)))
        plan.append((f"contrast_{theme}", dict(screen="contrast", theme=theme)))

    def step(i=0):
        if i == len(plan):
            QApplication.quit()
            return
        name, state = plan[i]
        for k, v in state.items():
            setattr(proto, k, v)
        proto.refresh()
        QTimer.singleShot(150, lambda: (proto.grab().save(os.path.join(folder, name + ".png")), step(i + 1)))
    QTimer.singleShot(200, step)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--theme", default="A-dark", choices=list(THEMES))
    parser.add_argument("--layout", default="1", choices=["1", "2", "3"])
    parser.add_argument("--screen", default="main", choices=["main", "split", "contrast"])
    parser.add_argument("--toolbar", default="seg", choices=[k for k, _ in Proto.TOOLBARS])
    parser.add_argument("--shots")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check:
        print_check()
        return
    app = QApplication(sys.argv)
    app.setStyle(QStyleFactory.create("Fusion"))
    proto = Proto(app, args.theme, args.layout, args.screen, args.toolbar)
    keys = ArrowKeys(proto)
    app.installEventFilter(keys)
    proto.show()
    if args.shots:
        shots(proto, args.shots)
    app.exec()


if __name__ == "__main__":
    main()
