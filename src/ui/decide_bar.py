# -*- coding: utf-8 -*-
"""
判斷不了的改動：琥珀色提示列與一次看一處的畫面

打開譜庫（譜庫視窗、連著譜庫的專案）時，收進判斷不了的改動在頂端一條琥珀色提示列寫出幾處，不自動跳出畫面。按「處理…」
才開 DecideDialog：左邊是清單，右邊一次一處，寫出怎麼了、並排比較，每個選擇一顆按鈕；沒選的就是先不處理，按「套用」只
處理選好的。按「之後再說」收起，之後列出的還是同樣那幾處時不再出現，按「重新整理」或下次打開才再列出。

畫面只照 core/catalog_decisions.py 的 UndecidedChange 寫，不認得個別的種類；選好的交給 apply，由譜庫服務的 settle 處理。

使用範例：
    from ui.decide_bar import DecideBar
    bar = DecideBar(lambda decisions: ...)       # 選好了，照著寫進譜庫
    bar.show_changes(opened.undecided)           # 打開譜庫時判斷不了的全部；None 是不知道，照原樣
"""
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from PySide6.QtCore import QRect, QSize, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QFormLayout, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPushButton, QScrollArea, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from core.catalog_decisions import KIND_TITLES, Choice, ChoiceField, Comparison, PageSpot, Picked, UndecidedChange
from core.constants import ALERT_COLORS, MUTED_TEXT_COLOR, SUCCESS_COLORS, WARNING_BANNER_STYLE, WARNING_COLORS
from core.locale import t

# 選了不必填的，停一下看得到選了什麼才跳到下一處（毫秒）
_STEP_DELAY = 250
# 左邊清單的寬度，扣掉邊距與捲軸之後文字的寬度，與每一處的文字上下留多少（像素）
_LIST_WIDTH = 330
_TEXT_WIDTH = 280
_TEXT_MARGIN = 20


class DecideBar(QFrame):
    """譜庫目錄有幾處改動要由人決定的提示列；沒有時隱藏"""

    def __init__(self, apply: Callable[[List[Picked]], None], parent: Optional[QWidget] = None):
        """建立隱藏的提示列

        Args:
            apply: 在畫面上按了「套用」時，以選好的呼叫
            parent: 父元件
        """
        super().__init__(parent)
        self._apply = apply
        # 還要決定的，與按了「之後再說」時的那幾處
        self.changes: Tuple[UndecidedChange, ...] = ()
        self._postponed: List[tuple] = []
        self._relisted = 0
        self.setObjectName("decideBar")
        self.setStyleSheet(
            f"#decideBar {{ {WARNING_BANNER_STYLE} }} #decideBar QLabel {{ {WARNING_BANNER_STYLE} padding: 0; }}"
        )
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.message = QLabel()
        self.message.setWordWrap(True)
        row.addWidget(self.message, stretch=1)
        self.open_button = QPushButton(t("decide.open"))
        self.open_button.clicked.connect(self._open)
        row.addWidget(self.open_button)
        self.later_button = QPushButton(t("decide.later"))
        self.later_button.clicked.connect(self._postpone)
        row.addWidget(self.later_button)
        self.hide()

    def show_changes(self, changes: Optional[Sequence[UndecidedChange]], relisted: int = 0) -> None:
        """寫出現在還有幾處要決定；都沒有，或都是剛才說之後再說的那幾處時隱藏

        Args:
            changes: 判斷不了的全部；None 是不知道（寫不進去），照原樣
            relisted: 其中幾處是選好了、寫入前又變了，沒有套用的
        """
        if changes is None:
            return
        same = [change.situation for change in changes] == [change.situation for change in self.changes]
        self._relisted = relisted or (self._relisted if same else 0)
        self.changes = tuple(changes)
        self._refresh()

    def remind(self) -> None:
        """按過「之後再說」的也再列出（人按了「重新整理」）"""
        self._postponed = []

    def take_over(self, other: "DecideBar") -> None:
        """換掉另一條提示列（換了介面語言、重建畫面）時，接著它寫"""
        self.changes, self._postponed, self._relisted = other.changes, other._postponed, other._relisted
        self._refresh()

    def _refresh(self) -> None:
        """照現在還要決定的寫"""
        sentences = [t("decide.bar", count=len(self.changes))]
        if self._relisted:
            sentences.append(t("decide.relisted", count=self._relisted))
        self.message.setText(t("take_in.sentence_separator").join(sentences))
        self.setVisible(any(change.situation not in self._postponed for change in self.changes))

    def _open(self) -> None:
        """按了「處理…」：開畫面，按「套用」時交出選好的"""
        dialog = DecideDialog(self.changes, self.window())
        accepted = dialog.exec() == QDialog.Accepted
        decisions = dialog.decisions()
        dialog.deleteLater()
        if accepted and decisions:
            self._apply(decisions)

    def _postpone(self) -> None:
        """按了「之後再說」：收起"""
        self._postponed = [change.situation for change in self.changes]
        self.hide()


class DecideDialog(QDialog):
    """一次看一處：左邊清單，右邊那一處怎麼了與有哪些選擇；只有一處時不顯示清單"""

    def __init__(self, changes: Sequence[UndecidedChange], parent: Optional[QWidget] = None):
        """
        Args:
            changes: 要決定的
            parent: 父元件
        """
        super().__init__(parent)
        self._changes = list(changes)
        # 第幾處 → 選了第幾個；沒選的不在裡面
        self._picked: Dict[int, int] = {}
        # （第幾處，第幾個選擇）→ 填的：欄位的鍵 → 字
        self._values: Dict[Tuple[int, int], Dict[str, str]] = {}
        self.setWindowTitle(t("decide.title"))
        self.resize(*((1000, 640) if len(self._changes) > 1 else (640, 420)))
        layout = QVBoxLayout(self)
        body = QHBoxLayout()
        self._list_pane = self._build_list()
        body.addWidget(self._list_pane)
        self._page = QScrollArea()
        self._page.setWidgetResizable(True)
        self._page.setFrameShape(QFrame.NoFrame)
        body.addWidget(self._page, stretch=1)
        layout.addLayout(body, stretch=1)
        layout.addLayout(self._build_footer())
        self._step_timer = QTimer(self)
        self._step_timer.setSingleShot(True)
        self._step_timer.setInterval(_STEP_DELAY)
        self._step_timer.timeout.connect(self._step)
        self._list.currentRowChanged.connect(self._show)
        self._refresh()
        self._list.setCurrentRow(0)

    def decisions(self) -> List[Picked]:
        """選好、填好的"""
        return [
            Picked(self._changes[index], choice, tuple(self._values.get((index, choice), {}).items()))
            for index, choice in sorted(self._picked.items()) if self._filled(index)
        ]

    # --- 畫面 ---

    def _build_list(self) -> QWidget:
        """左邊的清單；少了兩列以上時下面有「全部放回」"""
        pane = QWidget()
        pane.setFixedWidth(_LIST_WIDTH)
        pane.setVisible(len(self._changes) > 1)
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(0, 0, 0, 0)
        self._list = QListWidget()
        self._list.setWordWrap(True)
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        for _ in self._changes:
            self._list.addItem(QListWidgetItem())
        layout.addWidget(self._list, stretch=1)
        gone = [index for index, change in enumerate(self._changes) if any(choice.puts_back for choice in change.choices)]
        self.put_back_button = _button(t("decide.put_back_all", count=len(gone)), lambda: self._put_back(gone))
        self.put_back_button.setVisible(len(gone) > 1)
        layout.addWidget(self.put_back_button)
        return pane

    def _build_footer(self) -> QHBoxLayout:
        """底部：選好幾處，「先不處理」與「套用」"""
        footer = QHBoxLayout()
        self.count = QLabel()
        self.count.setStyleSheet(f"color: {MUTED_TEXT_COLOR};")
        footer.addWidget(self.count, stretch=1)
        footer.addWidget(_button(t("decide.leave"), self.reject))
        self.apply_button = _button(t("decide.apply"), self.accept)
        footer.addWidget(self.apply_button)
        return footer

    def _show(self, index: int) -> None:
        """右邊換成第 index 處"""
        self._step_timer.stop()
        if not 0 <= index < len(self._changes):
            return
        change = self._changes[index]
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 4, 4, 0)
        heading = _label(t("decide.heading", page=change.spot.page, kind=t(KIND_TITLES[change.kind])))
        heading.setStyleSheet(f"color: {MUTED_TEXT_COLOR};")
        layout.addWidget(heading)
        title = _label(spot_text(change.spot))
        title.setStyleSheet("font-size: 20px; font-weight: bold;")
        layout.addWidget(title)
        layout.addWidget(_label(change.reason.text))
        if change.comparison.rows:
            layout.addWidget(_comparison_table(change.comparison))
        layout.addSpacing(10)
        for number, choice in enumerate(change.choices):
            self._add_choice(layout, index, number, choice)
        layout.addStretch(1)
        self._page.setWidget(page)

    def _add_choice(self, layout: QVBoxLayout, index: int, number: int, choice: Choice) -> None:
        """一個選擇：按鈕、下面的說明，選了要填的展開欄位"""
        picked = self._picked.get(index) == number
        button = _button(("✓ " if picked else "") + choice.text.text, lambda: self._pick(index, number))
        style = ["text-align: left;", "padding: 9px 14px;"]
        if picked:
            style.append(f"border: 2px solid {SUCCESS_COLORS[0]};")
        if choice.danger:
            style.append(f"color: {ALERT_COLORS[0]};")
        button.setStyleSheet(f"QPushButton {{ {' '.join(style)} }}")
        layout.addWidget(button)
        if choice.note:
            note = _label(t("take_in.sentence_separator").join(each.text for each in choice.note))
            note.setStyleSheet(f"color: {(WARNING_COLORS[0] if choice.danger else MUTED_TEXT_COLOR)};")
            layout.addWidget(note)
        if not (picked and choice.fields):
            return
        form = QFormLayout()
        form.setContentsMargins(14, 0, 0, 0)
        edits = [self._field(index, number, entry) for entry in choice.fields]
        for entry, edit in zip(choice.fields, edits):
            form.addRow(entry.label.text, edit)
        layout.addLayout(form)
        if len(self._changes) > 1:
            following = QHBoxLayout()
            following.addStretch()
            following.addWidget(_button(t("decide.next"), self._step))
            layout.addLayout(following)
        edits[0].setFocus()

    def _field(self, index: int, number: int, entry: ChoiceField) -> QWidget:
        """要填的一個欄位：自己打字，或從選單挑"""
        values = self._values.setdefault((index, number), {})

        def typed(text: str) -> None:
            """記下填的"""
            values[entry.key] = text
            self._refresh()
        if entry.options:
            menu = QComboBox()
            menu.setPlaceholderText(entry.hint.text)
            menu.addItems(entry.options)
            menu.setCurrentIndex(menu.findText(values.get(entry.key, "")) if values.get(entry.key) else -1)
            menu.currentTextChanged.connect(typed)
            return menu
        edit = QLineEdit(values.get(entry.key, ""))
        edit.setPlaceholderText(entry.hint.text)
        edit.textChanged.connect(typed)
        edit.returnPressed.connect(lambda: self._step() if self._filled(index) else None)
        return edit

    # --- 選擇 ---

    def _pick(self, index: int, number: int) -> None:
        """按了一個選擇：再按一次取消；不必填的停一下跳到下一處"""
        if self._picked.get(index) == number:
            del self._picked[index]
        else:
            self._picked[index] = number
        self._refresh()
        # 按鈕自己還在處理點擊，等它做完才換掉整頁
        QTimer.singleShot(0, self, lambda: self._show_again(index))
        if index in self._picked and self._filled(index) and not self._changes[index].choices[number].fields:
            QTimer.singleShot(0, self, self._step_timer.start)

    def _show_again(self, index: int) -> None:
        """選擇變了：重寫右邊；這期間換到別處了就不動"""
        if self._list.currentRow() == index:
            self._show(index)

    def _put_back(self, gone: Sequence[int]) -> None:
        """按了「全部放回」：少的每一列都選放回"""
        for index in gone:
            choices = self._changes[index].choices
            self._picked[index] = next(number for number, choice in enumerate(choices) if choice.puts_back)
        self._refresh()
        self._show(self._list.currentRow())

    def _step(self) -> None:
        """跳到下一個還沒選的；都選了就留在原處"""
        left = [index for index in range(len(self._changes)) if index not in self._picked]
        if left:
            self._list.setCurrentRow(next((index for index in left if index > self._list.currentRow()), left[0]))

    def _filled(self, index: int) -> bool:
        """選了的那個，要填的都填好了沒有"""
        choice = self._picked[index]
        return self._changes[index].choices[choice].filled(self._values.get((index, choice), {}))

    def _refresh(self) -> None:
        """照現在選的更新清單、底部的處數與「套用」"""
        unfilled = [index for index in self._picked if not self._filled(index)]
        for index, change in enumerate(self._changes):
            state = change.choices[self._picked[index]].text.text if index in self._picked else t("decide.undecided")
            if index in unfilled:
                state = t("decide.unfilled", choice=state)
            text = spot_text(change.spot) + "\n" + t("decide.state", kind=t(KIND_TITLES[change.kind]), state=state)
            item = self._list.item(index)
            item.setText(text)
            # 中英文混排時 Qt 算的高度少幾個像素，第二行會被省略成「…」，所以自己算
            lines = self._list.fontMetrics().boundingRect(QRect(0, 0, _TEXT_WIDTH, 0), Qt.TextWordWrap, text)
            item.setSizeHint(QSize(0, lines.height() + _TEXT_MARGIN))
        ready, left = len(self._picked) - len(unfilled), len(self._changes) - len(self._picked)
        counts = [t("decide.count", count=ready)]
        counts += [t("decide.count.unfilled", count=len(unfilled))] if unfilled else []
        counts += [t("decide.count.left", count=left)] if left else []
        self.count.setText(t("decide.count.separator").join(counts))
        self.apply_button.setEnabled(bool(ready) and not unfilled)


def spot_text(spot: PageSpot) -> str:
    """一處是哪一筆：曲目、版本與欄"""
    text = spot.title
    for part in (spot.record, spot.column):
        text = t("take_in.record", title=text, record=part) if part else text
    return text


def _button(text: str, clicked: Callable[[], object]) -> QPushButton:
    """一顆按鈕；在欄位裡按 Enter 時不會按到它"""
    button = QPushButton(text)
    button.setAutoDefault(False)
    button.clicked.connect(lambda: clicked())
    return button


def _label(text: str) -> QLabel:
    """會換行的一段純文字（曲名裡有 < 也照寫）"""
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    return label


def _comparison_table(comparison: Comparison) -> QTableWidget:
    """並排比較：一欄一列，各邊不同的標色"""
    table = QTableWidget(len(comparison.rows), len(comparison.heads) + 1)
    table.setHorizontalHeaderLabels([t("decide.column"), *(head.text for head in comparison.heads)])
    table.verticalHeader().setVisible(False)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionMode(QAbstractItemView.NoSelection)
    table.setFocusPolicy(Qt.NoFocus)
    table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    header = table.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.Stretch)
    header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
    for row, (name, values) in enumerate(comparison.rows):
        table.setItem(row, 0, QTableWidgetItem(name))
        for column, value in enumerate(values, start=1):
            item = QTableWidgetItem(value or t("catalog.list.blank"))
            if len(set(values)) > 1:
                item.setForeground(QColor(WARNING_COLORS[0]))
            elif not value:
                item.setForeground(QColor(MUTED_TEXT_COLOR))
            table.setItem(row, column, item)

    def fit() -> None:
        """列高跟著內容，整張表都看得到，不另外捲動"""
        table.resizeRowsToContents()
        table.setFixedHeight(header.height() + table.verticalHeader().length() + 2 * table.frameWidth())
    header.sectionResized.connect(fit)
    fit()
    return table
