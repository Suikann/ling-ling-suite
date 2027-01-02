# -*- coding: utf-8 -*-
"""
新視窗跟人說話的兩個地方：上方的提示（NoticeBar）與下方的一句話（Toast）

上方放需要人決定的、沒做成的事，處理完由放的人收走，人也可以先不理；下方說做完了什麼，過一下自己消失。
每一頁經主視窗的 set_notice 與 say 使用，不自己建。
"""
from dataclasses import dataclass
from functools import partial
from itertools import zip_longest
from typing import Any, Callable, Dict, Optional, Set, Tuple
from PySide6.QtCore import QEvent, QTimer, Qt, Signal
from PySide6.QtWidgets import QFrame, QWidget
from core.catalog_words import names_listed
from core.locale import phrase
from services.catalog_core import Travelled
from ui.app import look
from ui.app.parts import PushButton, ShortText, Words, beside, column, panel, row
from ui.app.voice_rows import score_name

# 下方那句話留多久（毫秒）：只是說一聲的，與有「復原」可以按的
_TOLD = 2000
_UNDOABLE = 5000


@dataclass(frozen=True)
class Notice:
    """一件要人決定、或沒做成的事

    Attributes:
        words: 出了什麼事；輕重要從字裡看得出來，不能只靠底色
        actions: 可以怎麼辦：（按鈕上的字，按了做什麼）
        urgent: 不處理會出事的，底色再醒目一點
        dismissed: 人按了「先不理」之後做什麼
        rank: 排在第幾個，小的在上面；一樣的照放上去的先後
    """
    words: Words
    actions: Tuple[Tuple[Words, Callable[[], Any]], ...] = ()
    urgent: bool = False
    dismissed: Callable[[], Any] = lambda: None
    rank: int = 50


def left_words(done: Travelled) -> Words:
    """復原、重做、改回去時沒有動的：別台電腦改過的有幾處，放不回原本那裡的譜還在哪一首；都改回去了是空字串"""
    titles = dict.fromkeys(place.title for place in done.stayed)
    return beside(phrase("window.undo.left", count=done.skipped) if done.skipped else "", *(
        phrase("window.undo.stayed", title=title, names=names_listed(
            [score_name(place) for place in done.stayed if place.title == title], more="elsewhere.scores_more",
        )) for title in titles
    ))


class NoticeBar(QWidget):
    """上方的提示，一件事一條；沒有事時不佔位置"""

    def __init__(self):
        """一開始沒有事"""
        super().__init__()
        self._dismissed: Set[str] = set()
        self._lines: Dict[str, QFrame] = {}
        self._stack = column()
        self.setLayout(self._stack)
        self.hide()

    def set_notice(self, key: str, notice: Optional[Notice]):
        """放上、換掉或收走一件事

        人按過「先不理」的，內容換了也不再出現；事情解決（收走）之後又發生，才再提示。

        Args:
            key: 哪一件事，例如 "google.expired"
            notice: 要放的；None 是解決了，收走
        """
        if notice is None:
            self._dismissed.discard(key)
        old = self._lines.get(key)
        if old:
            self._stack.removeWidget(old)
            old.hide()
            old.deleteLater()
        if notice is not None and key not in self._dismissed:
            line = self._lines[key] = self._line(key, notice)  # 換掉的留在原本的先後
            line.setProperty("rank", notice.rank)
            self._lines = dict(sorted(self._lines.items(), key=lambda each: each[1].property("rank")))
            self._stack.insertWidget(list(self._lines).index(key), line)
            line.show()
        else:
            self._lines.pop(key, None)
        self.setVisible(bool(self._lines))
        self._even()

    def retell(self, key: str, words: Words):
        """只換一條的字，按鈕留在原地；沒有這一條（人先不理了）時不做"""
        line = self._lines.get(key)
        if line is not None:
            line.findChild(ShortText).set_words(words)

    def event(self, event) -> bool:
        """按鈕的字長變了（換語言、換字型），重新排成一樣寬"""
        handled = super().event(event)
        if event.type() in (QEvent.LanguageChange, QEvent.LayoutRequest):
            self._even()
        return handled

    def _even(self):
        """上下相疊的按鈕一樣寬：每一條從右邊數來的同一顆，都照最寬的那顆"""
        rows = [reversed(line.findChildren(PushButton)) for line in self._lines.values()]
        for stacked in zip_longest(*rows):
            buttons = [button for button in stacked if button is not None]
            for button in buttons:
                button.ensurePolished()
            widest = max(button.sizeHint().width() for button in buttons)
            for button in buttons:
                button.setMinimumWidth(widest)

    def _line(self, key: str, notice: Notice) -> QFrame:
        """一條：左邊是出了什麼事，右邊是可以怎麼辦與「先不理」"""
        buttons = [PushButton(words, action) for words, action in notice.actions]
        dismiss = PushButton(phrase("window.notice.dismiss"), lambda: self._dismiss(key, notice))
        words = ShortText(notice.words)
        layout = row(words, *buttons, dismiss, margin=look.PAD)
        layout.setStretchFactor(words, 1)
        line = panel("urgent" if notice.urgent else "notice", layout)
        line.setFixedHeight(look.NOTICE_HEIGHT)
        return line

    def _dismiss(self, key: str, notice: Notice):
        """這次先不理"""
        self.set_notice(key, None)
        self._dismissed.add(key)
        notice.dismissed()


class Toast(QFrame):
    """下方的一句話；做的事改得回來時附「復原」，剛復原的附「重做」，另外可以附一顆跟譜庫改到哪裡無關的（打開資料夾）"""

    gone = Signal()  # 收起來了，可以說下一句

    def __init__(self, parent: QWidget):
        """
        Args:
            parent: 主視窗；放在它的下方正中間
        """
        super().__init__(parent)
        self.setProperty("ground", "toast")
        self._held: Optional[Callable[[], Any]] = None  # 按下按鈕的那一刻，那一顆做的是什麼
        self._said: Words = ""
        self._words = ShortText("")
        self._lasting, self._button = PushButton("", self._press, kind="toast"), PushButton("", self._press, kind="toast")
        self._actions: Dict[PushButton, Optional[Callable[[], Any]]] = {self._lasting: None, self._button: None}
        for button in self._actions:
            button.setFocusPolicy(Qt.TabFocus)  # 按它不算離開正在打字的欄位
            button.pressed.connect(partial(self._hold, button))
        inside = row(self._words, self._lasting, self._button, margin=look.PAD)
        inside.setContentsMargins(look.PAD, look.GAP, look.PAD, look.GAP)
        self.setLayout(inside)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._leave)
        self.hide()

    def say(
        self, words: Words, button: Words = "", action: Optional[Callable[[], Any]] = None,
        lasting: Optional[Tuple[Words, Callable[[], Any]]] = None,
    ):
        """說一句話，換掉上一句

        Args:
            words: 做了什麼
            button: 附的按鈕叫什麼：「復原」或「重做」
            action: 按了做什麼；不附按鈕時是 None
            lasting: 另外附一顆跟譜庫改到哪裡無關的：（叫什麼，按了做什麼），又改了別的也不收起來；例如打開資料夾
        """
        self._said = words
        self._words.set_words(words)
        for each, (name, pressed) in ((self._button, (button, action)), (self._lasting, lasting or ("", None))):
            self._actions[each] = pressed
            each.set_words(name)
            each.setVisible(pressed is not None)
        self.center()
        self.show()
        self.raise_()
        self._timer.start(_UNDOABLE if self._has_button else _TOLD)

    @property
    def _has_button(self) -> bool:
        """這一句附著按鈕"""
        return any(action is not None for action in self._actions.values())

    @property
    def is_offering(self) -> bool:
        """正說著一句，附著按鈕"""
        return self.isVisible() and self._has_button

    def unsay(self, words: Words):
        """說的還是這一句時收起來"""
        if words and self._said == words:
            self.hide()

    def outdate(self):
        """又改了別的：「復原」指的已經不是這句話說的那件事，收起來；另外附著別的按鈕時只收那一顆"""
        if self._actions[self._button] is None:
            return
        self._actions[self._button] = None
        if self._has_button:
            self._button.hide()
            self.center()
        else:
            self.hide()

    def event(self, event) -> bool:
        """裡面的字變長變短（換一句、換語言）之後重新置中"""
        handled = super().event(event)
        if event.type() == QEvent.LayoutRequest:
            self.center()
        return handled

    def hideEvent(self, event):
        """收起來了"""
        super().hideEvent(event)
        if not event.spontaneous():
            self.gone.emit()

    def center(self):
        """放到視窗下方正中間；視窗換大小之後由主視窗呼叫"""
        room = self.parentWidget().size()
        self.ensurePolished()
        self.resize(min(self.sizeHint().width(), room.width() - 2 * look.PAD), self.sizeHint().height())
        self.move((room.width() - self.width()) // 2, room.height() - look.TOAST_BOTTOM - self.height())

    @property
    def _is_on_button(self) -> bool:
        """用鍵盤選到它的按鈕了"""
        return any(button.hasFocus() for button in self._actions)

    def _hold(self, button: PushButton):
        """按下去了：放開之前換了一句話，做的還是人按的那一件"""
        self._held = self._actions[button]

    def _press(self):
        """收起這句話，做按鈕說的那件事；用鍵盤按的，焦點先交給主視窗，不會掉進哪個欄位、接著打的字改到它"""
        if self._is_on_button:
            self.parentWidget().setFocus()
        self.hide()
        self._held()

    def _leave(self):
        """時間到了收起來；人正停在上面或用鍵盤選到按鈕時多留一輪"""
        if self.underMouse() or self._is_on_button:
            self._timer.start(_UNDOABLE)
        else:
            self.hide()
