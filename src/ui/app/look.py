# -*- coding: utf-8 -*-
"""
新視窗的外觀：顏色、對齊線、按鈕種類與尺寸

新視窗的每一頁都從這裡取，別處不寫色碼與尺寸。亮暗兩組顏色用同一套用途名稱；數值是維護者看過原型定案的
（docs/notes/ui-needs.md 的〈外觀〉），改之前先問。

現在用哪一組顏色全程式一份，跟介面語言（core.locale）一樣：dress 換上之後，樣式表管不到的（圖示、自己畫的元件）
在收到 QEvent.StyleChange 時以 colors() 重畫。

樣式表認的屬性：
    ground  底色：rail、side、base、canvas、notice、urgent、card、toast
    role    文字：title、strong、muted、caption
    kind    按鈕：plain、main、danger、rail、toast
    tabbed  用鍵盤移到這裡，畫外框（parts 的元件自己設）

使用範例：
    from ui.app import look
    look.dress(window, look.DARK)
    layout.setContentsMargins(look.PAD, 0, look.PAD, 0)
    painter.setPen(QColor(look.colors().muted))
"""
from dataclasses import dataclass
from typing import Dict, Tuple
from PySide6.QtWidgets import QWidget

# 對齊：每一欄左右各一條線，離邊緣 PAD，按鈕、欄位與選到的那列外緣都貼著它；框裡的字再內縮 INSET；按鈕之間 GAP；
# 每一欄第一排的高度 TOP，隔著欄看過去是一直線
PAD, INSET, GAP, TOP = 14, 10, 8, 60
# 一列控制項之間、一段與下一段之間
ROW_GAP, SECTION_GAP = 10, 12
# 按鈕與欄位的高度（含邊框），以及按鈕左右的留白（含邊框）
CONTROL_HEIGHT, BUTTON_PAD = 32, 14
# 字級：標題、內文、次要、最小
TITLE_SIZE, BODY_SIZE, SMALL_SIZE, CAPTION_SIZE = 18, 14, 13, 12
# 圓角：按鈕與欄位、卡片、最左欄的按鈕
CONTROL_RADIUS, CARD_RADIUS, RAIL_RADIUS = 7, 8, 12
# 最左欄：寬度、左右邊距、上下邊距、按鈕高
RAIL_WIDTH, RAIL_PAD, RAIL_TOP, RAIL_BUTTON_HEIGHT = 72, 8, 12, 58
# 圖示：最左欄的、按鈕與欄位裡的
RAIL_ICON, ICON = 20, 16
# 鍵盤移到時的外框；平常留著同樣寬的透明邊，出現時不會把東西推開
FOCUS_WIDTH = 2
# 選單至少多寬
CHOICE_WIDTH = 130
# 內容放得很寬時的上限（含左右的邊距）；上方一條提示的高度；下方那句話離視窗底多遠
CONTENT_WIDTH, NOTICE_HEIGHT, TOAST_BOTTOM = 820, 46, 52

_FONTS = '"Noto Sans CJK TC", "Microsoft JhengHei UI", "PingFang TC"'


@dataclass(frozen=True)
class Colors:
    """一組顏色，欄位名稱是用途"""
    rail: str            # 最左欄
    side: str            # 清單欄、標題列
    base: str            # 內容、卡片
    canvas: str          # 譜後面、頁面底
    line: str            # 分隔線
    text: str
    muted: str           # 次要文字、按不下去的文字
    accent: str          # 強調的底
    accent_hover: str
    on_accent: str       # 強調的底上面的字
    accent_text: str     # 強調色的文字、鍵盤外框
    selected: str        # 選到的底
    on_selected: str
    hover: str           # 滑過的底、按不下去的按鈕
    field: str           # 欄位凹下去的底
    button: str
    button_hover: str
    warn: str            # 警示文字
    warn_ground: str
    danger: str          # 會刪掉東西的按鈕
    on_danger: str
    toast: str           # 下方那句話，亮暗都是深底
    on_toast: str
    toast_action: str
    scrollbar: str


LIGHT = Colors(
    rail="#dfe2e7", side="#eff1f4", base="#ffffff", canvas="#f4f5f7", line="#dde0e5", text="#22262e", muted="#5a616d",
    accent="#5561e6", accent_hover="#4a55d3", on_accent="#ffffff", accent_text="#4450cf",
    selected="#d9dcf9", on_selected="#262c86", hover="#e4e7ec", field="#e9ebef", button="#dce0e7", button_hover="#cfd4dd",
    warn="#994a00", warn_ground="#fdeedb", danger="#bf413b", on_danger="#ffffff",
    toast="#14161b", on_toast="#ffffff", toast_action="#a9b2ff", scrollbar="rgba(90, 97, 109, 0.35)",
)
DARK = Colors(
    rail="#1a1b1f", side="#25262b", base="#2d2f35", canvas="#212227", line="#1d1e22", text="#e3e5ea", muted="#acb1bc",
    accent="#5a66e6", accent_hover="#4f5ad6", on_accent="#ffffff", accent_text="#a5aefc",
    selected="#40434d", on_selected="#ffffff", hover="#33353c", field="#1a1b1f", button="#3d4049", button_hover="#494d58",
    warn="#f0b132", warn_ground="#443a22", danger="#bf413b", on_danger="#ffffff",
    toast="#14161b", on_toast="#ffffff", toast_action="#a9b2ff", scrollbar="rgba(172, 177, 188, 0.35)",
)

# 哪種文字可以放在哪些底色上；要用沒列的搭配先加進來，測試會量它的對比
TEXT_ON: Dict[str, Tuple[str, ...]] = {
    "text": (
        "rail", "side", "base", "canvas", "field", "hover", "button", "button_hover", "selected", "warn_ground",
    ),
    "muted": ("rail", "side", "base", "canvas", "field", "hover", "button"),
    "accent_text": ("rail", "side", "base", "canvas", "field"),
    "on_accent": ("accent", "accent_hover"),
    "on_selected": ("selected",),
    "warn": ("rail", "side", "base", "canvas", "warn_ground"),
    "on_danger": ("danger",),
    "on_toast": ("toast",),
    "toast_action": ("toast",),
}

_current = LIGHT


def colors() -> Colors:
    """現在用的那組顏色"""
    return _current


def dress(window: QWidget, new: Colors) -> None:
    """整個視窗換上一組顏色，立即生效

    Args:
        window: 主視窗；樣式表一路傳到裡面每個元件與它們的選單
        new: LIGHT 或 DARK
    """
    global _current
    _current = new
    window.setStyleSheet(stylesheet(new))


def stylesheet(c: Colors) -> str:
    """一組顏色的樣式表"""
    inner = CONTROL_HEIGHT - 2 * FOCUS_WIDTH
    return f"""
    * {{ font-family: {_FONTS}; font-size: {BODY_SIZE}px; color: {c.text}; }}
    QToolTip {{ background: {c.side}; color: {c.text}; border: 1px solid {c.line}; padding: 4px 6px; }}

    QMainWindow, [ground="canvas"] {{ background: {c.canvas}; }}
    [ground="rail"] {{ background: {c.rail}; }}
    [ground="side"] {{ background: {c.side}; border-bottom: 1px solid {c.line}; }}
    [ground="base"] {{ background: {c.base}; }}
    [ground="card"] {{ background: {c.base}; border-radius: {CARD_RADIUS}px; }}
    [ground="notice"] {{ background: {c.field}; border-bottom: 1px solid {c.line}; }}
    [ground="urgent"] {{ background: {c.warn_ground}; border-bottom: 1px solid {c.line}; }}
    [ground="toast"] {{ background: {c.toast}; border-radius: {CARD_RADIUS}px; }}

    QLabel {{ background: transparent; }}
    QLabel[role="title"] {{ font-size: {TITLE_SIZE}px; font-weight: 600; }}
    QLabel[role="strong"] {{ font-weight: 600; }}
    QLabel[role="muted"] {{ color: {c.muted}; font-size: {SMALL_SIZE}px; }}
    QLabel[role="caption"] {{ color: {c.muted}; font-size: {CAPTION_SIZE}px; }}
    [ground="toast"] QLabel {{ background: {c.toast}; color: {c.on_toast}; }}

    QPushButton {{ background: {c.button}; color: {c.text}; border: {FOCUS_WIDTH}px solid {c.button};
        border-radius: {CONTROL_RADIUS}px; padding: 0 {BUTTON_PAD - FOCUS_WIDTH}px; min-height: {inner}px; max-height: {inner}px; }}
    QPushButton:hover {{ background: {c.button_hover}; border-color: {c.button_hover}; }}
    QPushButton:pressed {{ background: {c.selected}; border-color: {c.selected}; }}
    QPushButton:disabled {{ background: {c.hover}; color: {c.muted}; border-color: {c.hover}; }}
    QPushButton[kind="main"] {{ background: {c.accent}; color: {c.on_accent}; border-color: {c.accent}; font-weight: 600; }}
    QPushButton[kind="main"]:hover {{ background: {c.accent_hover}; border-color: {c.accent_hover}; }}
    QPushButton[kind="main"]:disabled {{ background: {c.field}; color: {c.muted}; border-color: {c.field}; }}
    QPushButton[kind="danger"] {{ background: {c.danger}; color: {c.on_danger}; border-color: {c.danger}; font-weight: 600; }}
    QPushButton[kind="danger"]:disabled {{ background: {c.field}; color: {c.muted}; border-color: {c.field}; }}
    QPushButton[kind="toast"] {{ background: {c.toast}; color: {c.toast_action}; border-color: {c.toast};
        padding: 0 {INSET - FOCUS_WIDTH}px; font-weight: 600; }}

    QToolButton[kind="rail"] {{ background: transparent; border: {FOCUS_WIDTH}px solid transparent;
        border-radius: {RAIL_RADIUS}px; padding: 4px 1px; font-size: {CAPTION_SIZE}px; }}
    QToolButton[kind="rail"]:hover {{ background: {c.side}; border-color: {c.side}; }}
    QToolButton[kind="rail"]:checked {{ background: {c.accent}; color: {c.on_accent}; border-color: {c.accent}; }}
    QToolButton[kind="rail"]:disabled {{ background: transparent; color: {c.muted}; border-color: transparent; }}

    QComboBox, QLineEdit {{ background: {c.field}; color: {c.text}; border: {FOCUS_WIDTH}px solid {c.field};
        border-radius: {CONTROL_RADIUS}px; padding: 0 {INSET - FOCUS_WIDTH}px; min-height: {inner}px; max-height: {inner}px; }}
    QLineEdit {{ placeholder-text-color: {c.muted}; selection-background-color: {c.accent}; selection-color: {c.on_accent}; }}
    QComboBox {{ combobox-popup: 0; padding-right: {ICON + INSET}px; }}
    QComboBox:hover {{ background: {c.hover}; border-color: {c.hover}; }}
    QComboBox::drop-down {{ border: none; width: {ICON + INSET}px; }}
    QComboBox::down-arrow {{ image: none; }}
    QComboBox QAbstractItemView {{ background: {c.base}; color: {c.text}; border: 1px solid {c.button}; outline: none;
        padding: 4px; selection-background-color: {c.selected}; selection-color: {c.on_selected}; }}
    QComboBox QAbstractItemView::item {{ min-height: {inner}px; padding: 0 {INSET - 4}px; }}

    QPushButton[tabbed="true"], QToolButton[tabbed="true"], QComboBox[tabbed="true"], QLineEdit[tabbed="true"] {{
        border-color: {c.accent_text}; }}
    QToolButton[kind="rail"][tabbed="true"]:checked, QPushButton[kind="main"][tabbed="true"],
    QPushButton[kind="danger"][tabbed="true"] {{ border-color: {c.text}; }}
    QPushButton[kind="toast"][tabbed="true"] {{ border-color: {c.on_toast}; }}

    QScrollArea {{ background: transparent; border: none; }}
    QScrollBar:vertical {{ background: transparent; width: 9px; margin: 2px; }}
    QScrollBar:horizontal {{ background: transparent; height: 9px; margin: 2px; }}
    QScrollBar::handle {{ background: {c.scrollbar}; border-radius: 2px; }}
    QScrollBar::handle:vertical {{ min-height: 36px; }}
    QScrollBar::handle:horizontal {{ min-width: 36px; }}
    QScrollBar::handle:hover {{ background: {c.muted}; }}
    QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
        background: transparent; width: 0; height: 0; }}
    """
