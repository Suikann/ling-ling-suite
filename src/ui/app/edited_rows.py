# -*- coding: utf-8 -*-
"""
人可以直接在上面改的清單：在原地把一格變成欄位，拿起一列換位置

樂器表（ui/app/voice_rows.py）、曲目單與這場人數（ui/app/program_rows.py、stage_rows.py）都是它。改到一半、拿著一列時背後可能
換了內容（別台電腦改的、復原），清單先不重寫，做完才換上：不然放下的地方、打的字都不對。改好一格直接去點別列時，也等那一下
按完才換上，按到的才是按下時看到的那一列。每一列以 key 認，不記第幾列。

子類別寫的：

    - write(chosen)：照現在的內容重寫每一列；is_there(key)：這一列還在不在
    - 在原地改：painter 用 EditedPainter，hand_over 收打好的，cell_keys 說依序有哪幾列改得了
    - 換位置：gaps_for 說拿起它之後放得下的每一處，block_of 說連同它一起走的是哪幾列，put 收放下的

使用範例：
    class VoiceRows(EditedRows): ...
    if self.is_busy():
        self.wait(chosen)       # 做完再重寫
    else:
        self.write(chosen)
"""
from typing import Any, Callable, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple, Type

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QValidator
from PySide6.QtWidgets import QAbstractItemDelegate, QApplication, QWidget

from ui.app import look
from ui.app.parts import Field, Words
from ui.app.rows import DrawnList, Press, RowPainter

# 拖到離上下緣這麼近時自己捲，每次捲多少、隔多久（毫秒）
_SCROLL_EDGE, _SCROLL_STEP, _SCROLL_EVERY = 24, 12, 30


# 刪掉選到的那一列的鍵
REMOVES = (Qt.Key_Delete, Qt.Key_Backspace)


class Gap(NamedTuple):
    """兩列之間：放在哪一列（key，最前面是空字串）後面，線畫在第幾列底下，算在哪一段（沒有分段的是空字串）"""
    follows: str
    row: int
    section: str = ""


class Understood(QValidator):
    """看得懂的才收；打到一半的不擋"""

    def __init__(self, parent: Field, read: Callable[[str], Any]):
        """
        Args:
            parent: 哪個欄位
            read: 看懂打的字；看不懂時丟出 ValueError
        """
        super().__init__(parent)
        self._read = read

    def validate(self, words: str, place: int):
        """看不看得懂"""
        try:
            self._read(words)
        except ValueError:
            return QValidator.Intermediate, words, place
        return QValidator.Acceptable, words, place


class EditedPainter(RowPainter):
    """畫每一列，並把一格變成欄位"""

    opened: Optional[Field] = None  # 最近打開的欄位
    # 按哪個鍵收好這一格之後，接著改下一個（1）、上一個（-1）；0 是不接著改
    moves: Mapping[Qt.Key, int] = {Qt.Key_Return: 0, Qt.Key_Enter: 0, Qt.Key_Tab: 1, Qt.Key_Backtab: -1}

    def field(self) -> Field:
        """改現在這一格的欄位，還沒有字；看不懂的擋在它的 validator"""
        raise NotImplementedError

    def cell_words(self, data: Any) -> str:
        """這一格現在的字"""
        raise NotImplementedError

    def cell_box(self, box: QRectF) -> QRectF:
        """欄位在一列的哪裡"""
        raise NotImplementedError

    def createEditor(self, parent: QWidget, _option, _index) -> Field:
        """欄位；看不懂的按 Enter 不會收"""
        editor = self.opened = self.field()
        editor.setProperty("inline", True)
        editor.setParent(parent)
        return editor

    def setEditorData(self, editor: Field, index):
        """填上現在的，全選"""
        words = self.cell_words(self.parent().line(index.row()).data)
        editor.setProperty("before", words)
        editor.setText(words)
        editor.selectAll()

    def setModelData(self, editor: Field, _model, index):
        """收好或點別處：交出打的；清單要換成別的時也走這裡，看不懂的不收。跟打開時一樣的不交：改到一半時別台可能改過這一格"""
        if not editor.hasAcceptableInput():
            self.parent().misread.emit(editor.text())
        elif editor.text() != editor.property("before"):
            self.parent().hand_over(self.parent().line(index.row()).key, editor.text())

    def updateEditorGeometry(self, editor: Field, option, _index):
        """欄位就在那一格的位置"""
        editor.setGeometry(self.cell_box(self.parent().box(option.rect)).toRect())

    def eventFilter(self, editor, event) -> bool:
        """收好這一格的鍵；看不懂的不收，說一聲"""
        if not isinstance(editor, Field):
            return super().eventFilter(editor, event)
        if event.type() == QEvent.KeyPress and event.key() in self.moves:
            self.finish(editor, self.moves[event.key()])
            return True
        if event.type() == QEvent.FocusOut and event.reason() != Qt.PopupFocusReason and not editor.hasAcceptableInput():
            self.parent().misread.emit(editor.text())
        return super().eventFilter(editor, event)

    def finish(self, editor: Field, step: int = 0):
        """收好一格

        Args:
            editor: 改的那一格
            step: 收好之後接著改下一個（1）或上一個（-1）的同一格；不接著改是 0
        """
        if not editor.hasAcceptableInput():
            self.parent().misread.emit(editor.text())
            return
        if step:
            self.parent().edit_next(step)
        self.commitData.emit(editor)
        self.closeEditor.emit(editor, QAbstractItemDelegate.NoHint)


class EditedRows(DrawnList):
    """在原地改一格、拿起一列換位置；做到一半時背後換了內容，做完才換上"""

    misread = Signal(str)  # 打的看不懂，沒有收
    vanished = Signal()    # 人要改的那一列已經被別台刪掉，沒有做

    def __init__(self, name: Words, painter: Type[RowPainter], home: Any = None):
        """
        Args:
            name: 這份清單叫什麼（給螢幕閱讀器）
            painter: 怎麼畫每一列；要在原地改的是 EditedPainter
            home: 選到的不在了、也沒有別的可以選時到哪一列（key）
        """
        super().__init__(name, painter, follow=True)
        self.editing: Any = None                               # 現在改的是哪一格
        self._home = home
        self._is_astray = False                                # 見 is_meant
        self._is_refused = False                               # 按著不放的那個鍵剛剛沒有做（refuses）
        self._is_waiting = False                               # 改到一半時背後換了內容，做完要重寫
        self._waiting: Any = None                              # 那時選到的不在了就到這一列；清單空了是 None
        self._called: Any = ""                                 # 同樣改到一半時有人要帶到這一列（復原），做完再去
        self._next: Optional[Tuple[Any, Any]] = None           # 收好這一格之後接著改哪一格
        self._carried, self._gaps, self._gap = "", [], 0       # 拿起來的那一列、放得下的地方、現在在第幾個
        self._homes: Set[int] = set()                          # 其中放下去等於沒有動的
        self._start = 0                                        # 其中原本的那一處
        self._pointer = QPointF()
        self._scroller = QTimer(self)
        self._scroller.setInterval(_SCROLL_EVERY)
        self._scroller.timeout.connect(self._scroll)

    # --- 子類別寫的 ---

    def write(self, chosen: Any):
        """照現在的內容重寫每一列；開頭要叫 start_over

        Args:
            chosen: 選到哪一列（key）
        """
        raise NotImplementedError

    def is_there(self, key: Any) -> bool:
        """這一列還在，選得到"""
        raise NotImplementedError

    def hand_over(self, key: Any, words: str):
        """改好了一格，交出去"""

    def cell_keys(self) -> Sequence[Any]:
        """依序有哪幾列改得了，接著改下一個時用"""
        return ()

    def gaps_for(self, key: Any) -> List[Gap]:
        """拿起這一列之後放得下的每一處，由上到下"""
        return []

    def block_of(self, key: Any) -> Tuple[int, int]:
        """連同它一起走的是第幾列到第幾列"""
        return self._row_of(key), self._row_of(key)

    def put(self, key: Any, gap: Gap):
        """人把它放到別處了"""

    # --- 做到一半 ---

    def is_busy(self) -> bool:
        """人正拿著一列，或有一格正在改：做完之前清單不重寫，不然放下的地方、打的字都不對"""
        return bool(self._carried) or self.is_editing()

    def is_carrying(self) -> bool:
        """人正拿著一列"""
        return bool(self._carried)

    def is_editing(self) -> bool:
        """有一格正在改"""
        return self.state() == self.State.EditingState

    def wait(self, chosen: Any):
        """做完之後再重寫；選到的不在了就到 chosen"""
        self._is_waiting, self._waiting = True, chosen

    def start_over(self):
        """要重寫了：拿著的不算了，記的地方是重寫之前的"""
        self._let_go()
        self._is_waiting, self._waiting, self._called = False, None, ""

    def call(self, key: Any) -> bool:
        """帶人到這一列；做到一半時先記著，做完再去，回傳 False"""
        if self.is_busy():
            self._called = key
            return False
        return True

    def reveal(self, key: Any):
        """選到這一列；人正拿著一列或改到一半時，做完再去"""
        if self.call(key):
            self.choose(key if self.is_there(key) else self._home)

    def _catch_up(self):
        """改到一半時背後換過內容的，現在換上：有人要帶到哪一列就到那裡；沒有時留在人點的那一列，它不在了才到接著的一列"""
        if not self._is_waiting and not self._called:
            return
        before = self.chosen()
        wanted = [key for key in (self._called, before, self._waiting) if key]
        chosen = next((key for key in wanted if key == self._home or self.is_there(key)), self._home)
        self.write(chosen)
        self.reveal(chosen)  # 改了之後可能移到別的地方去了
        if chosen != before:
            self.picked.emit(chosen)

    # --- 選到的被別台刪掉了 ---

    def note_astray(self, is_same: bool):
        """換上新的內容之前叫：選到的那一列不在了的話，接著選到的不是人選的

        Args:
            is_same: 還是同一首、同一場；換到別處時選到的重新算
        """
        is_gone = self.chosen() not in (None, self._home) and not self.is_there(self.chosen())
        self._is_astray = is_same and (self._is_astray or is_gone)

    def is_meant(self) -> bool:
        """選到的是不是人選的那一列：原本的被別台刪掉、自己移到下一列時，第一次問不是，並說一聲（vanished）；看過了就算"""
        is_astray, self._is_astray = self._is_astray, False
        if is_astray:
            self.vanished.emit()
        return not is_astray

    def refuses(self, event, *keys: Qt.Key) -> bool:
        """刪掉、按著 Alt 換位置，與 keys 這幾個鍵：選到的剛被別台刪掉、自己移到下一列時不做；按著不放的接著也不做"""
        is_moving = event.modifiers() & Qt.AltModifier and event.key() in (Qt.Key_Up, Qt.Key_Down)
        if self.is_carrying() or not (is_moving or event.key() in (*REMOVES, *keys)):
            return False
        self._is_refused = event.isAutoRepeat() and self._is_refused or not self.is_meant()
        return self._is_refused

    def lose(self):
        """整份換成別的，不是人換的（打開的那一場被別台刪掉）：接著選到的也不是人選的"""
        self._is_astray = True

    def settle(self):
        """選到的那一列是這台電腦做了什麼才不見的，或已經說過了：接著的那一列就算人選的"""
        self._is_astray = False

    def pick(self, row: int):
        """人選了這一列"""
        self._is_astray = False
        super().pick(row)

    # --- 在列上改 ---

    def edit_cell(self, key: Any, cell: Any = None):
        """打開一格來改；那一列不在時不做"""
        if not self.is_busy():
            self.setFocus()  # 別的欄位打到一半的先收好：收了清單可能重寫
        self.reveal(key)
        if self.is_there(key) and not self.is_busy() and self.current_key() == key:
            self.editing = cell
            self.editItem(self.currentItem())

    def edit_next(self, step: int):
        """收好這一格之後，接著改下一個（step 是 1）或上一個（-1）的同一格；沒有了就不改"""
        keys = list(self.cell_keys())
        place = keys.index(self.chosen()) + step if self.chosen() in keys else -1
        self._next = (keys[place], self.editing) if 0 <= place < len(keys) else None

    def closeEditor(self, editor: QWidget, hint: QAbstractItemDelegate.EndEditHint):
        """一格收起來了，等欄位真的收好再接著做；Qt 換到別列時也直接叫這個，不經過 RowPainter 的 closeEditor"""
        super().closeEditor(editor, hint)
        QTimer.singleShot(0, self, self._close_edit)

    def _close_edit(self):
        """一格收起來了：背後換過內容的現在換上，要接著改的打開；一收好就去點、去拖別列的，放開才換"""
        if self.is_busy() or self._pressed is not None:
            return
        self._catch_up()
        if self._next is not None:
            (key, cell), self._next = self._next, None
            if self.is_there(key):
                self.pick(self._row_of(key)) if self._row_of(key) >= 0 else None
                self.edit_cell(key, cell)

    # --- 拿起來、放下 ---

    def nudge(self, key: Any, step: int):
        """往上（-1）或往下（1）移一格，跟按一下 Alt 加上下鍵一樣"""
        self.reveal(key)
        self.pick_up(key)
        self._step(step)
        self._put_down()

    def drag(self, event, pressed: Optional[Press], can: bool) -> bool:
        """按著移動：移得夠遠就拿起來

        Args:
            event: 滑鼠移動的事件
            pressed: 從哪裡按的；不是左鍵按在一列上時為 None
            can: 按的那一塊拖得動

        Returns:
            正按著左鍵：清單本來的不必做
        """
        if not event.buttons() & Qt.LeftButton:
            return False
        if pressed and can and not self._carried and self.is_there(pressed.key):
            far = (event.position() - pressed.place).manhattanLength() >= QApplication.startDragDistance()
            if far and self._is_at(pressed.key, pressed.place):
                self.pick_up(pressed.key)
                self.viewport().setCursor(Qt.ClosedHandCursor)
                self._scroller.start()
        if self._carried:
            self._pointer = event.position()
            self._aim()
        return True

    def drop(self) -> bool:
        """放開滑鼠：放下拖著的；沒有在拖時回傳 False"""
        if not self._carried:
            return False
        self._pressed = None
        self._put_down()
        return True

    def mouseReleaseEvent(self, event):
        """放開了：這一下做完，才換上按著的時候等著的"""
        super().mouseReleaseEvent(event)
        if self._is_waiting:
            self._close_edit()

    def carry_key(self, event, key: Any) -> bool:
        """按著 Alt 上下換位置；拿著的時候只認上下與 Esc（放回原處）

        Args:
            event: 按鍵的事件
            key: 鍵盤走到的那一列；拿不起來的為 None

        Returns:
            這個鍵做完了
        """
        is_moving = event.modifiers() & Qt.AltModifier and event.key() in (Qt.Key_Up, Qt.Key_Down)
        if self._carried and event.key() == Qt.Key_Escape:
            self._pressed = None  # 滑鼠還按著，再移動不能又拿起來
            self._drop_carried()
        elif key is not None and is_moving:
            if not self._carried:
                self.pick_up(key)
            self._step(1 if event.key() == Qt.Key_Down else -1)
            self.scrollToItem(self.item(max(self._gaps[self._gap].row, 0)))
            self.viewport().update()
        else:
            return bool(self._carried)
        return True

    def keyReleaseEvent(self, event):
        """放開 Alt：放下拿起來的"""
        if self._carried and event.key() == Qt.Key_Alt:
            self._put_down()
        else:
            super().keyReleaseEvent(event)

    def focusOutEvent(self, event):
        """焦點走了，拿起來的放回原處"""
        super().focusOutEvent(event)
        self._drop_carried()

    def pick_up(self, key: Any):
        """拿起清單上的一列：列出放得下的地方，一開始在原處"""
        self._next = None
        first, last = self.block_of(key)
        self._carried, self._gaps = key, self.gaps_for(key)
        # 它自己底下，與它上一列底下
        self._homes = {place for place, gap in enumerate(self._gaps) if first - 1 <= gap.row <= last}
        self._gap = self._start = max(self._homes)

    def _step(self, step: int):
        """鍵盤移一格：放下去等於沒有動的只停在原處那一個"""
        place = self._gap + step
        while place in self._homes and place != self._start:
            place += step
        if 0 <= place < len(self._gaps):
            self._gap = place

    def _is_away(self) -> bool:
        """滑鼠拖到清單外面了：這時放開是不移"""
        return self._scroller.isActive() and not QRectF(self.viewport().rect()).contains(self._pointer)

    def _aim(self):
        """拖著的放在離滑鼠最近的那一處"""
        def away(place: int) -> float:
            """這一處的線離滑鼠多遠"""
            return abs(self._line_of(self._gaps[place]) - self._pointer.y())
        self._gap = min(range(len(self._gaps)), key=away)
        self.viewport().update()

    def _line_of(self, gap: Gap) -> float:
        """一處的線畫在哪個高度；最前面的（第 -1 列）在第一列上緣"""
        if gap.row < 0:
            return self.visualItemRect(self.item(0)).top() + 0.5
        return self.visualItemRect(self.item(gap.row)).bottom() + 0.5

    def _scroll(self):
        """拖到上下緣時自己捲"""
        height, y = self.viewport().height(), self._pointer.y()
        step = -_SCROLL_STEP if y < _SCROLL_EDGE else _SCROLL_STEP if y > height - _SCROLL_EDGE else 0
        if step:
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() + step)
            self._aim()

    def _put_down(self):
        """放在現在那一處；就是原處、或拖到清單外面時沒有事"""
        key, gap, is_home = self._carried, self._gaps[self._gap], self._gap in self._homes or self._is_away()
        self._drop_carried()
        if not is_home and self.is_there(key):
            self.put(key, gap)

    def _let_go(self):
        """不拿了"""
        self._carried, self._gaps = "", []
        self._scroller.stop()
        self.viewport().setCursor(Qt.ArrowCursor)
        self.viewport().update()

    def _drop_carried(self):
        """不拿了；背後換過內容的現在換上"""
        self._let_go()
        if not self.is_editing():
            self._catch_up()

    def paintEvent(self, event):
        """每一列；拿著一列時畫出會放在哪裡"""
        super().paintEvent(event)
        if self._carried and self._gap not in self._homes and not self._is_away():
            y = self._line_of(self._gaps[self._gap])
            painter = QPainter(self.viewport())
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(QPen(QColor(look.colors().accent_text), look.FOCUS_WIDTH, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(look.PAD + 1, y), QPointF(self.width() - look.PAD - 1, y))
            painter.end()
