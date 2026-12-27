# -*- coding: utf-8 -*-
"""
左邊的清單那一欄：譜庫的曲目、演出的場次都用它

視窗窄（低於 look.ROOMY）的時候，最上面有「收起清單」，收起來之後同一個位置是打開它的按鈕。收起與打開只有人按才會變：
選了一列、換頁、把視窗拉窄再拉寬都不動它。放不下的時候清單與它右邊那一欄變窄，按鈕只留字，不會自己收起來。

使用範例：
    class PieceList(SideList):
        def __init__(self): super().__init__(phrase("library.list"), self._import, (self._list,), self._search)
    pieces = PieceList()
    sheet = pieces.beside(voices, "base", (look.SHEET_WIDTH, look.SHEET_NARROW))  # 收著時上面多一排「曲目清單」
    line.addWidget(pieces); line.addWidget(sheet); line.addWidget(score, 1)
    pieces.fit()                                    # 那一頁的 resizeEvent 裡呼叫
    pieces.folded.connect(remember)                 # 人按了收起（True）或打開（False）
"""
import itertools
from functools import partial
from typing import List, Optional, Sequence, Tuple, Union
from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLayout, QWidget
from core.locale import phrase
from ui.app import look
from ui.app.parts import PushButton, SearchField, Words, column, panel, row

# 第一排的按鈕離上下緣多遠
_EDGE = (look.TOP - look.CONTROL_HEIGHT) // 2


class SideList(QWidget):
    """左邊的清單那一欄"""

    folded = Signal(bool)  # 人按了收起（True）或打開（False）

    def __init__(
        self, name: Words, action: PushButton, contents: Sequence[Union[QWidget, QLayout]], search: Optional[SearchField] = None,
        folded: bool = False,
    ):
        """
        Args:
            name: 這份清單叫什麼，收起來之後寫在打開它的按鈕上
            action: 第一排的按鈕，例如「匯入」
            contents: 底下由上到下的內容，最後一個佔滿剩下的高度
            search: 找東西的欄位；沒有時為 None
            folded: 一開始是不是收著
        """
        super().__init__()
        self._name, self._action, self._search, self._is_folded = name, action, search, folded
        self._fold = PushButton(phrase("window.list.fold"), partial(self._turn, True), icon_name="back")
        self._doors: List[PushButton] = []
        self._neighbor: Optional[Tuple[QWidget, Tuple[int, int]]] = None
        self._is_roomy = self._is_stretched = False
        self._first, self._second = QHBoxLayout(), QHBoxLayout()
        self._first.setContentsMargins(look.PAD, _EDGE, look.PAD, _EDGE)
        inside = column()
        for line in (self._first, self._second):
            line.setSpacing(look.GAP)
            inside.addLayout(line)
        for content in contents:
            inside.addWidget(content) if isinstance(content, QWidget) else inside.addLayout(content)
        inside.setStretch(inside.count() - 1, 1)
        self._arrange(False)
        self._panel, whole = panel("list", inside), column()
        whole.addWidget(self._panel)
        self.setLayout(whole)

    def beside(self, page: QWidget, ground: str, widths: Optional[Tuple[int, int]] = None) -> QWidget:
        """包住緊鄰清單的那一欄或那一頁：清單收著時，上面多一排打開它的按鈕

        Args:
            page: 緊鄰清單的
            ground: 那一排的底色（樣式表的 ground），跟下面的一樣
            widths: 那一欄多寬、放不下時多寬；佔滿剩下的寬度時為 None

        Returns:
            放進版面的元件
        """
        door = PushButton(self._name, partial(self._turn, False), icon_name="open")
        self._doors.append(door)
        line = row(door, None)
        line.setContentsMargins(look.PAD, _EDGE, look.PAD, 0)
        above, whole, wrapped = panel(ground, line), column(), QWidget()
        whole.addWidget(above)
        whole.addWidget(page, 1)
        wrapped.setLayout(whole)
        if widths:
            self._neighbor = wrapped, widths
        return wrapped

    def set_neighbor(self, page: QWidget, widths: Tuple[int, int]):
        """緊鄰清單、寬度跟著清單變的那一欄；打開清單的按鈕不在它上面時用（演出的曲目單，上面還有一塊名稱與日期）

        Args:
            page: 那一欄
            widths: 多寬、放不下時多寬
        """
        self._neighbor = page, widths

    def fit(self):
        """照視窗多寬決定清單在不在、每一欄多寬；放著它的那一頁大小變了就呼叫"""
        roomy = self.window().width() >= look.ROOMY
        shown = roomy or not self._is_folded
        neighbor, (wide, slim) = self._neighbor or (None, (0, 0))
        narrow = shown and self.parentWidget().width() - look.LIST_WIDTH - wide < look.VIEW_ROOM
        self.setVisible(shown)
        self.setFixedWidth(look.LIST_NARROW if narrow else look.LIST_WIDTH)
        for door in self._doors:
            door.parentWidget().setVisible(not shown)
        if neighbor:
            neighbor.setFixedWidth(slim if narrow else wide)
            if self._is_stretched:
                neighbor.setMaximumWidth(self.parentWidget().maximumWidth())
        if roomy is not self._is_roomy:
            for before, after in itertools.pairwise(self._arrange(roomy)):
                self.setTabOrder(before, after)
        self.fit_inside(self.width() - 2 * look.PAD)
        for each in (self._panel, self, self.parentWidget(), *([neighbor.parentWidget()] if neighbor else [])):
            each.layout().activate()  # 馬上排好，不等下一輪：拖著視窗邊時才不會疊在一起

    def stretch_neighbor(self, stretched: bool):
        """緊鄰清單的那一欄要不要佔滿剩下的寬度：它右邊的收起來時要

        Args:
            stretched: 佔滿；不佔滿時照 beside 給的寬度
        """
        self._is_stretched = stretched
        self.fit()

    def fit_inside(self, room: int):
        """欄寬或字變了：第一排的按鈕放不下時只留字

        Args:
            room: 左右兩條對齊線之間多寬
        """
        buttons = (self._action,) if self._is_roomy else (self._fold, self._action)
        needed = sum(button.full_width() for button in buttons) + look.GAP * (len(buttons) - 1)
        for button in buttons:
            button.show_icon(needed <= room)

    def event(self, event) -> bool:
        """裡面的字變長變短（換語言、「讀取中」）時重新看放不放得下"""
        handled = super().event(event)
        if event.type() == QEvent.LayoutRequest:
            self.fit_inside(self.width() - 2 * look.PAD)
        return handled

    def _arrange(self, roomy: bool) -> List[QWidget]:
        """寬的時候搜尋跟按鈕同一排；窄的時候第一排是「收起清單」與按鈕，搜尋在第二排

        只換位置、不換上層元件，打字到一半拉視窗，游標還在欄位裡。

        Returns:
            這幾個按 Tab 的先後
        """
        self._is_roomy = roomy
        for line in (self._first, self._second):
            while line.count():
                line.takeAt(0)
        order = [self._action] if roomy else [self._fold, self._action]
        if not roomy:
            self._first.addWidget(self._fold)
        if self._search and roomy:
            self._first.addWidget(self._search, 1)
            order.insert(0, self._search)
        elif self._search:
            self._second.addWidget(self._search)
            order.append(self._search)
        if not roomy:
            self._first.addStretch(1)
        self._first.addWidget(self._action)
        if roomy and not self._search:
            self._first.addStretch(1)
        self._second.setContentsMargins(look.PAD, 0, look.PAD, look.GAP if self._second.count() else 0)
        self._fold.setVisible(not roomy)
        return order

    def _turn(self, folded: bool):
        """人按了收起或打開；焦點跟到同一個位置的那顆按鈕"""
        self._is_folded = folded
        self.fit()
        button = next((door for door in self._doors if door.isVisible()), None) if folded else self._fold
        if button:
            button.setFocus(Qt.OtherFocusReason)
        self.folded.emit(folded)
