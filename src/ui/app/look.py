# -*- coding: utf-8 -*-
"""
新視窗的外觀：顏色、對齊線、按鈕種類與尺寸

新視窗的每一頁都從這裡取，別處不寫色碼與尺寸。亮暗兩組顏色用同一套用途名稱；數值是維護者看過原型定案的
（docs/notes/ui-needs.md 的〈外觀〉），改之前先問。

現在用哪一組顏色全程式一份，跟介面語言（core.locale）一樣：dress 換上之後，樣式表管不到的（圖示、自己畫的元件）
在收到 QEvent.StyleChange 時以 colors() 重畫。

樣式表認的屬性：
    ground  底色：rail、list（整欄的清單）、side（底下有一條線的一排）、base、canvas、notice、urgent、card、toast、
            landing（檔案拖進來時蓋上的）、plate（它中間那句話的底）、missing（缺譜的位置，虛線框；拖著譜經過時 missing_lit，那一欄的其他地方 lit）、
            zoom（看譜右下角的放大縮小）、panel（浮出來的小面板）、suggestions（打字時的建議）
    role    文字：title、strong、muted、caption、warn
    kind    按鈕：plain、main、danger、lit（它做的事正開著）、rail、toast、zoom、done（按過、做好了，只剩字）
    quiet   選單：沒有底色，只有字與箭頭
    urgent  最左欄的按鈕：出了事，用警示的顏色
    tabbed  用鍵盤移到這裡，畫外框（focus_outline 設）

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
PAD = 14
INSET = 10
GAP = 8
TOP = 60
# 一列控制項之間、一段與下一段之間
ROW_GAP = 10
# 選單離打開它的按鈕多遠
MENU_GAP = 4
# 看譜上方那一排，聲部名稱至少留多寬
NAME_ROOM = 120
SECTION_GAP = 12
# 欄位上面的小標離欄位多遠
CAPTION_GAP = 6
# 一欄一欄填的一頁：小標那一列多高，比較兩份譜時寫的那句話也是；曲目資訊的預覽，名稱與內容之間
LABEL_HEIGHT = 24
PREVIEW_GAP = 18
# 按鈕與欄位的高度（含邊框），以及按鈕左右的留白（含邊框）
CONTROL_HEIGHT = 32
BUTTON_PAD = 14
# 字級：標題、內文、次要、說明、清單上的編號
TITLE_SIZE = 18
BODY_SIZE = 14
SMALL_SIZE = 13
CAPTION_SIZE = 12
BADGE_SIZE = 11
# 圓角：按鈕與欄位、卡片、最左欄的按鈕
CONTROL_RADIUS = 7
CARD_RADIUS = 8
RAIL_RADIUS = 12
# 最左欄：寬度、左右邊距、上下邊距、按鈕高
RAIL_WIDTH = 72
RAIL_PAD = 8
RAIL_TOP = 12
RAIL_BUTTON_HEIGHT = 58
# 最左欄按鈕左右的留白（含邊框）
RAIL_BUTTON_PAD = 3
# 圖示：最左欄的、按鈕與欄位裡的
RAIL_ICON = 20
ICON = 16
# 鍵盤移到時的外框；平常留著同樣寬的邊，出現時不會把東西推開
FOCUS_WIDTH = 2
# 卡片裡項目名稱那一欄、選單，至少多寬
NAME_WIDTH = 120
CHOICE_WIDTH = 130
# 縮得比字窄的選單，打開時至少多寬
CHOICE_LIST_WIDTH = 230
# 浮出來的小面板：左右的留白、外框、最窄與最寬多少；列出來的一份譜，聲部名稱最多留多寬
PANEL_PAD = 16
PANEL_EDGE = 1
PANEL_NARROW = 200
PANEL_WIDTH = 420
PANEL_VOICE_WIDTH = 140
# 上下兩行是同一件事的兩句話之間；清單上一個譜庫與下一個之間
NOTE_GAP = 4
LIBRARY_GAP = 6
# 填一個新名稱的欄位、清單上靠右的按鈕多寬
NEW_NAME_WIDTH = 240
LINE_BUTTON_WIDTH = 80
# 「別處改的」一邊是誰、什麼時候改的有多寬，兩邊的值才對得齊
WHO_WIDTH = 210
# 一列前面的曲名再擠也留這麼寬，後面的內容先縮；內容折行時至少這麼寬，曲名太長才不會把它擠成一條
TITLE_LEAST = 180
VALUE_LEAST = 200
# 內容放得很寬時的上限（含左右的邊距）
CONTENT_WIDTH = 820
# 元件不限寬：Qt 的 QWIDGETSIZE_MAX，PySide6 沒有這個名字
NO_LIMIT = 16777215
# 譜庫的三欄：清單、樂器表的寬度；看譜分不到 VIEW_ROOM 時前兩欄用窄的
LIST_WIDTH, LIST_NARROW = 256, 236
SHEET_WIDTH, SHEET_NARROW = 304, 260
VIEW_ROOM = 470
# 視窗到這麼寬，左邊的清單一直都在；再窄就由人決定要不要收起來
ROOMY = 1260
# 清單上面那幾排離下一排、離清單多遠
FILTER_GAP = 6
# 開關：軌道的寬與高、圓鈕的半徑，字離軌道多遠
SWITCH_WIDTH, SWITCH_HEIGHT = 36, 20
SWITCH_KNOB = 7
# 清單的列高：曲目、聲部、聲部組的標題，與一整頁的清單裡有兩行字的
PIECE_ROW = 50
VOICE_ROW = 36
HEADING_ROW = 32
TWO_LINE_ROW = 54
LINE_ROW = 40
# 清單上的編號方塊：邊長、圓角，與它後面的名稱離方塊左緣多遠
BADGE = 22
BADGE_RADIUS = 7
BADGE_ROOM = 34
# 「缺」這種標記的高度與左右的留白；清單上可以直接改的名稱，欄位的高度與圓角
PILL_HEIGHT = 20
PILL_PAD = 9
INLINE_FIELD_HEIGHT = 26
INLINE_FIELD_RADIUS = 6
INLINE_PAD = 8
# 單選的圓圈：直徑，與它在圖示裡的邊長（四周留白）；選了之後並排的兩個欄位，各最多多寬
OPTION = 18
OPTION_ICON = 24
PAIRED_FIELD = 200
# 勾選的方塊：邊長、圓角、沒勾時的外框在圖示裡的邊長（四周留白），與它後面的名稱離方塊左緣多遠
CHECK = 18
CHECK_RADIUS = 5
CHECK_ICON = 24
CHECK_ROOM = 30
# 演出的曲目單那一欄多寬、放不下時多寬；上面演出名稱那一塊的高，名稱與日期的欄位多寬
PROGRAM_WIDTH, PROGRAM_NARROW = 320, 260
CONCERT_TOP = 100
CONCERT_NAME_WIDTH, DATE_WIDTH = 440, 150
# 場次清單的列高，日期方塊的寬、高、圓角與裡面月份、日子的字級；日曆的一格
CONCERT_ROW = 58
DAY_BOX_WIDTH, DAY_BOX_HEIGHT, DAY_BOX_RADIUS = 38, 40, 9
DAY_MONTH_SIZE, DAY_SIZE = 10, 16
DAY_CELL = 38
# 一項裡面的樂章往右縮多少；指揮與獨奏的欄位多寬
MOVEMENT_INDENT = 34
CREDIT_WIDTH = 150
# 發譜頁選公演行程的欄位最多多寬
EVENT_WIDTH = 200
# 挑另一首時左邊那份清單多寬
PIECE_PICK_WIDTH = 320
# 從譜庫挑曲目時，找東西的欄位多寬；標題那一排至少要多寬才放得下它
PICK_SEARCH_WIDTH, PICK_ROOM = 220, 660
# 這場人數：列高、譜上人數與這場人數兩欄多寬、之間多遠；聲部名稱那一欄平常多寬（數字跟在旁邊），縮到不到多寬時「缺」寫到底下
STAGE_ROW = 38
WRITTEN_WIDTH, STAGE_WIDTH, STAGE_GAP = 70, 76, 14
STAGE_NAME_WIDTH, STAGE_NAME_LEAST = 200, 56
STAGE_FIELD_HEIGHT = 30
# 匯出：第二排（匯出到哪裡）多高、路徑最多寫多寬
TARGET_ROW = 48
PATH_WIDTH = 320
# 匯出時「借給」的欄位多寬，放不下時最窄縮到多少：英文的提示字在寬的字型也要放得下，路徑與備註先縮；左邊的備註最少看得到這麼寬
BORROWER_WIDTH, BORROWER_LEAST, LOAN_NOTE_LEAST = 190, 150, 90
# 清單上的垃圾桶：邊長
TRASH = 26
# 檔案拖進來時蓋上的框，圓角多大
LANDING_RADIUS = 12
# 看譜：紙離左右與上緣多遠、最寬多少、頁與頁之間，紙下面的影子散多開、往下偏多少
PAPER_MARGIN = 26
PAPER_WIDTH = 820
PAPER_GAP = 18
SHADOW_SPREAD, SHADOW_DROP = 8, 3
# 右下角的放大縮小：按鈕的寬（比例那顆固定，數字變長兩邊也不動）、四周與之間留多少、圓角
ZOOM_WIDTH, ZOOM_VALUE_WIDTH = 35, 56
ZOOM_PAD, ZOOM_GAP, ZOOM_RADIUS = 4, 2, 9
# 切譜：左邊樂器表多寬；一份一張卡片，最寬多寬、離左右與上面多遠、之間隔多少、裡面留多少、圓角、最少多高
CUT_SIDE = 264
CUT_CARD, CUT_EDGE, CUT_TOP, CUT_BETWEEN, CUT_PAD, CUT_RADIUS, CUT_SHORTEST = 1040, 24, 20, 16, 14, 10, 84
# 卡片左邊寫名稱的那一塊多寬、名稱的字級、編號方塊多大
CUT_NAME, CUT_NAME_SIZE, CUT_BADGE = 172, 16, 24
# 頁與頁隔多少、圓角；看整頁時一頁大約多寬、高是寬的幾倍
CUT_PAGE_GAP, CUT_PAGE_RADIUS, CUT_PAGE_WIDTH, CUT_PAGE_TALL = 8, 5, 210, 1.414
# 旋轉：一頁多寬、之間隔多少、紙最高是寬的幾倍
TURN_WIDTH, TURN_GAP, TURN_TALL = 230, 18, 1.42
# 滑過一頁時：剪線上的小標籤多高、圓角；右上角的垃圾桶多大、離邊多遠
CUT_TAG, CUT_TAG_RADIUS, CUT_TRASH = 26, 4, 30
# 一塊地方空著時，正中間寫為什麼的那一塊：放得下時多寬、至少多高；缺譜時虛線框的圓角
EMPTY_WIDTH, EMPTY_HEIGHT = 300, 140
MISSING_RADIUS = 5
# 上方一條提示的高度；下方那句話離視窗底多遠
NOTICE_HEIGHT = 46
TOAST_BOTTOM = 52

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
    landing: str         # 檔案拖進來時蓋上的，看得到底下
    paper: str           # 譜的紙
    ink: str             # 泠靈寫在紙上的字
    shadow: str          # 紙的影子的一層，一層一層疊起來
    veil: str            # 蓋在紙上，暗色時不刺眼；亮色時不蓋


LIGHT = Colors(
    rail="#dfe2e7", side="#eff1f4", base="#ffffff", canvas="#f4f5f7", line="#dde0e5", text="#22262e", muted="#5a616d",
    accent="#5561e6", accent_hover="#4a55d3", on_accent="#ffffff", accent_text="#4450cf",
    selected="#d9dcf9", on_selected="#262c86", hover="#e4e7ec", field="#e9ebef", button="#dce0e7", button_hover="#cfd4dd",
    warn="#994a00", warn_ground="#fdeedb", danger="#bf413b", on_danger="#ffffff",
    toast="#14161b", on_toast="#ffffff", toast_action="#a9b2ff", scrollbar="rgba(90, 97, 109, 0.35)",
    landing="rgba(85, 97, 230, 0.16)", paper="#ffffff", ink="#5a616d", shadow="#050f141e", veil="#00000000",
)
DARK = Colors(
    rail="#1a1b1f", side="#25262b", base="#2d2f35", canvas="#212227", line="#1d1e22", text="#e3e5ea", muted="#acb1bc",
    accent="#5a66e6", accent_hover="#4f5ad6", on_accent="#ffffff", accent_text="#a5aefc",
    selected="#40434d", on_selected="#ffffff", hover="#33353c", field="#1a1b1f", button="#3d4049", button_hover="#494d58",
    warn="#f0b132", warn_ground="#443a22", danger="#bf413b", on_danger="#ffffff",
    toast="#14161b", on_toast="#ffffff", toast_action="#a9b2ff", scrollbar="rgba(172, 177, 188, 0.35)",
    landing="rgba(90, 102, 230, 0.16)", paper="#ffffff", ink="#5a616d", shadow="#050f141e", veil="#14181a22",
)

# 哪種文字可以放在哪些底色上；要用沒列的搭配先加進來，測試會量它的對比
TEXT_ON: Dict[str, Tuple[str, ...]] = {
    "text": (
        "rail", "side", "base", "canvas", "field", "hover", "button", "button_hover", "selected", "warn_ground",
    ),
    "muted": ("rail", "side", "base", "canvas", "field", "hover", "button", "selected"),
    "accent_text": ("rail", "side", "base", "canvas", "field", "hover", "selected"),
    "on_accent": ("accent", "accent_hover"),
    "on_selected": ("selected", "field"),
    "warn": ("rail", "side", "base", "canvas", "warn_ground", "hover", "selected"),
    "on_danger": ("danger",),
    "on_toast": ("toast",),
    "toast_action": ("toast",),
    "ink": ("paper",),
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
    * {{ font-family: {_FONTS}; font-size: {BODY_SIZE}px; color: {c.text}; outline: none; }}
    QToolTip {{ background: {c.side}; color: {c.text}; border: 1px solid {c.line}; padding: 4px 6px; }}

    QMainWindow, [ground="canvas"] {{ background: {c.canvas}; }}
    [ground="rail"] {{ background: {c.rail}; }}
    [ground="list"] {{ background: {c.side}; }}
    [ground="side"] {{ background: {c.side}; border-bottom: 1px solid {c.line}; }}
    [ground="base"] {{ background: {c.base}; }}
    [ground="card"] {{ background: {c.base}; border-radius: {CARD_RADIUS}px; }}
    [ground="notice"] {{ background: {c.field}; border-bottom: 1px solid {c.line}; }}
    [ground="urgent"] {{ background: {c.warn_ground}; border-bottom: 1px solid {c.line}; }}
    [ground="toast"] {{ background: {c.toast}; border-radius: {CARD_RADIUS}px; }}

    [ground="landing"] {{ background: {c.landing}; border: 2px dashed {c.accent}; border-radius: {LANDING_RADIUS}px; }}
    [ground="plate"] {{ background: {c.base}; border-radius: {CARD_RADIUS}px; }}
    [ground="lit"] {{ background: {c.landing}; }}
    [ground="missing"] {{ border: 2px dashed {c.muted}; border-radius: {MISSING_RADIUS}px; }}
    [ground="missing_lit"] {{ background: {c.landing}; border: 2px dashed {c.accent}; border-radius: {MISSING_RADIUS}px; }}
    [ground="zoom"] {{ background: {c.button}; border-radius: {ZOOM_RADIUS}px; }}
    [ground="panel"] {{ background: {c.base}; border: 1px solid {c.button}; border-radius: {CARD_RADIUS}px; }}

    QLabel {{ background: transparent; }}
    QLabel[role="title"] {{ font-size: {TITLE_SIZE}px; font-weight: 600; }}
    QLabel[role="strong"] {{ font-weight: 600; }}
    QLabel[role="muted"] {{ color: {c.muted}; font-size: {SMALL_SIZE}px; }}
    QLabel[role="caption"] {{ color: {c.muted}; font-size: {CAPTION_SIZE}px; }}
    QLabel[role="warn"] {{ color: {c.warn}; font-size: {SMALL_SIZE}px; }}
    [ground="toast"] QLabel {{ background: {c.toast}; color: {c.on_toast}; }}

    QPushButton {{ background: {c.button}; color: {c.text}; border: {FOCUS_WIDTH}px solid {c.button};
        border-radius: {CONTROL_RADIUS}px; padding: 0 {BUTTON_PAD - FOCUS_WIDTH}px; min-height: {inner}px; max-height: {inner}px; }}
    QPushButton:hover {{ background: {c.button_hover}; border-color: {c.button_hover}; }}
    QPushButton:pressed {{ background: {c.selected}; border-color: {c.selected}; }}
    QPushButton:disabled {{ background: {c.hover}; color: {c.muted}; border-color: {c.hover}; }}
    QPushButton[kind="main"] {{ background: {c.accent}; color: {c.on_accent}; border-color: {c.accent}; font-weight: 600; }}
    QPushButton[kind="main"]:hover {{ background: {c.accent_hover}; border-color: {c.accent_hover}; }}
    QPushButton[kind="main"]:disabled {{ background: {c.field}; color: {c.muted}; border-color: {c.field}; }}
    QPushButton[kind="lit"] {{ background: {c.selected}; color: {c.on_selected}; border-color: {c.selected}; font-weight: 600; }}
    QPushButton[kind="opened"], QPushButton[kind="opened"]:hover {{ background: {c.selected}; color: {c.on_selected};
        border-color: {c.selected}; }}
    QPushButton[kind="danger"] {{ background: {c.danger}; color: {c.on_danger}; border-color: {c.danger}; font-weight: 600; }}
    QPushButton[kind="danger"]:disabled {{ background: {c.field}; color: {c.muted}; border-color: {c.field}; }}
    QPushButton[kind="done"], QPushButton[kind="done"]:hover, QPushButton[kind="done"]:pressed {{ background: transparent;
        color: {c.muted}; border-color: transparent; padding: 0; }}
    QPushButton[kind="toast"] {{ background: {c.toast}; color: {c.toast_action}; border-color: {c.toast};
        padding: 0 {INSET - FOCUS_WIDTH}px; font-weight: 600; }}

    QPushButton[kind="zoom"] {{ background: transparent; border-color: transparent; padding: 0; }}
    QPushButton[kind="zoom"]:hover {{ background: {c.button_hover}; border-color: {c.button_hover}; }}
    QPushButton[kind="zoom"]:pressed {{ background: {c.selected}; border-color: {c.selected}; }}

    QToolButton[kind="rail"] {{ background: transparent; border: {FOCUS_WIDTH}px solid transparent;
        border-radius: {RAIL_RADIUS}px; padding: 4px {RAIL_BUTTON_PAD - FOCUS_WIDTH}px; font-size: {CAPTION_SIZE}px; }}
    QToolButton[kind="rail"]:hover {{ background: {c.side}; border-color: {c.side}; }}
    QToolButton[kind="rail"][urgent="true"] {{ color: {c.warn}; }}
    QToolButton[kind="rail"]:checked {{ background: {c.accent}; color: {c.on_accent}; border-color: {c.accent}; }}
    QToolButton[kind="rail"]:disabled {{ background: transparent; color: {c.muted}; border-color: transparent; }}

    QComboBox {{ background: {c.field}; color: {c.text}; border: {FOCUS_WIDTH}px solid {c.field};
        border-radius: {CONTROL_RADIUS}px; padding: 0 {INSET - FOCUS_WIDTH}px; min-height: {inner}px; max-height: {inner}px; }}
    QComboBox {{ combobox-popup: 0; padding-right: {INSET}px; }}
    QComboBox:hover {{ background: {c.hover}; border-color: {c.hover}; }}
    QComboBox::drop-down {{ border: none; width: {ICON}px; }}
    QComboBox::down-arrow {{ image: none; }}
    QComboBox[quiet="true"] {{ background: transparent; border-color: transparent; color: {c.muted}; font-size: {SMALL_SIZE}px;
        padding-left: {INSET - FOCUS_WIDTH}px; }}
    QComboBox[quiet="true"]:hover {{ background: {c.hover}; border-color: {c.hover}; }}
    QComboBox QAbstractItemView {{ background: {c.base}; color: {c.text}; border: 1px solid {c.button}; outline: none;
        padding: 4px; selection-background-color: {c.selected}; selection-color: {c.on_selected}; }}
    QComboBox QAbstractItemView::item {{ min-height: {inner}px; padding: 0 {INSET - 4}px; }}

    QLineEdit {{ background: {c.field}; color: {c.text}; border: 1px solid {c.field}; border-radius: {CONTROL_RADIUS}px;
        padding: 0 {INSET - 1}px; min-height: {CONTROL_HEIGHT - 2}px; max-height: {CONTROL_HEIGHT - 2}px;
        placeholder-text-color: {c.muted}; selection-background-color: {c.accent}; selection-color: {c.on_accent}; }}
    QLineEdit:focus {{ border-color: {c.accent_text}; }}
    QLineEdit[role="title"] {{ font-size: {TITLE_SIZE}px; font-weight: 600; }}
    QLineEdit[inline="true"] {{ background: {c.base}; border-color: {c.accent_text}; border-radius: {INLINE_FIELD_RADIUS}px;
        padding: 0 {INLINE_PAD - 1}px; min-height: 0; }}

    QListView[ground="suggestions"] {{ background: {c.base}; color: {c.text}; border: 1px solid {c.button};
        selection-background-color: {c.selected}; selection-color: {c.on_selected}; }}
    QListView[ground="suggestions"]::item {{ min-height: {inner}px; padding: 0 {INSET - 1}px; }}

    QMenu {{ background: {c.base}; color: {c.text}; border: 1px solid {c.button}; border-radius: {CARD_RADIUS}px; padding: 5px; }}
    QMenu::item {{ padding: 6px 24px 6px 12px; border-radius: 5px; }}
    QMenu::item:selected {{ background: {c.selected}; color: {c.on_selected}; }}
    QMenu::separator {{ height: 1px; background: {c.button}; margin: 5px 8px; }}

    QPushButton[tabbed="true"], QToolButton[tabbed="true"], QComboBox[tabbed="true"] {{
        border-color: {c.accent_text}; }}
    QToolButton[kind="rail"][tabbed="true"]:checked, QPushButton[kind="main"][tabbed="true"],
    QPushButton[kind="danger"][tabbed="true"] {{ border-color: {c.text}; }}
    QPushButton[kind="toast"][tabbed="true"] {{ border-color: {c.on_toast}; }}

    QScrollArea, DrawnList {{ background: transparent; border: none; }}
    QAbstractScrollArea::corner {{ background: {c.canvas}; border: none; }}
    QScrollBar:vertical {{ background: transparent; width: 9px; margin: 2px; }}
    QScrollBar:horizontal {{ background: transparent; height: 9px; margin: 2px; }}
    QScrollBar::handle {{ background: {c.scrollbar}; border-radius: 2px; }}
    QScrollBar::handle:vertical {{ min-height: 36px; }}
    QScrollBar::handle:horizontal {{ min-width: 36px; }}
    QScrollBar::handle:hover {{ background: {c.muted}; }}
    QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
        background: transparent; width: 0; height: 0; }}
    """
