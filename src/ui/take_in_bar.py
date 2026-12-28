# -*- coding: utf-8 -*-
"""
收進的提示列與「查看」

泠靈把人在譜庫目錄上改的收進譜庫之後（core/catalog_take_in_report.py 的 TakeInReport），譜庫視窗與主視窗頂端一條藍色提示列
寫出收進幾首新曲目、幾個新版本、幾個新聲部、幾處修改，幾格看不懂、幾列不能刪而放回了、幾處沒有地方收、哪一頁的欄位被移動過或收進時出錯；沒有的不寫，都沒有時隱藏。
關掉之前又收進的接在一起。按「查看」開對照表，一處一列，分成沒有收的頁、看不懂、沒有地方收、放回、新增、修改幾段；按「關閉」就沒有了，不另外留紀錄。
判斷不了的改動不在這裡，另有一條提示列（ui/decide_bar.py）。

使用範例：
    from ui.take_in_bar import TakeInBar
    bar = TakeInBar(open_spreadsheet)
    catalog.watch_take_in(signal.emit)      # 在背景執行緒通知，經訊號轉回主執行緒
    signal.connect(bar.show_report)
"""
from typing import Callable, List, Optional, Sequence

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QFrame, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from core.catalog_decisions import PageSpot
from core.catalog_take_in_report import AddedKind, AddedRow, BlockedPage, TakeInReport, TakenNote
from core.constants import ALERT_COLORS, INFO_BANNER_STYLE, INFO_COLORS, MUTED_TEXT_COLOR, SUCCESS_COLORS
from core.locale import t
from core.log_entry import LogEntry
from services.activity_log import ActivityLog

# 「查看」的欄（字串鍵）
_COLUMNS = ("take_in.column.page", "take_in.column.record", "take_in.column.field", "take_in.column.old", "take_in.column.new")
_NOTE_KEYS = {
    TakenNote.FOLDER_RENAMED: "take_in.note.folder_renamed", TakenNote.COMPOSER_ADDED: "take_in.note.composer_added",
    TakenNote.FOLDER_LINKED: "take_in.note.folder_linked", TakenNote.FOLDER_CREATED: "take_in.note.folder_created",
    TakenNote.FOLDER_PENDING: "take_in.note.folder_pending",
}
# 新增的一列是什麼：（「查看」裡的名稱，提示列裡算幾個的寫法），依提示列的先後
_ADDED_KEYS = {
    AddedKind.PIECE: ("take_in.added.piece", "take_in.count.pieces"),
    AddedKind.EDITION: ("take_in.added.edition", "take_in.count.editions"),
    AddedKind.VOICE: ("take_in.added.voice", "take_in.count.voices"),
    AddedKind.SCORE: ("take_in.added.score", "take_in.count.scores"),
    AddedKind.PERFORMANCE: ("take_in.added.performance", "take_in.count.performances"),
    AddedKind.INSTRUMENT: ("take_in.added.instrument", "take_in.count.instruments"),
    AddedKind.LOAN: ("take_in.added.loan", "take_in.count.loans"),
}


def notice_text(report: TakeInReport) -> str:
    """提示列的句子；沒有要說的時為空字串"""
    counts = (
        *((key, sum(row.kind is kind for row in report.added)) for kind, (_, key) in _ADDED_KEYS.items()),
        ("take_in.count.edits", len(report.taken)),
    )
    taken = [t(key, count=count) for key, count in counts if count]
    sentences = [t("take_in.taken", items=t("take_in.separator").join(taken))] if taken else []
    if report.unread:
        sentences.append(t("take_in.unread", count=len(report.unread)))
    if report.discarded:
        sentences.append(t("take_in.discarded", count=len(report.discarded)))
    if report.restored:
        sentences.append(t("take_in.restored", count=len(report.restored)))
    sentences += [t("take_in.blocked", page=blocked.page, reason=_blocked_reason(blocked)) for blocked in report.blocked]
    sentences += [t("take_in.failed", page=failed.page) for failed in report.failed]
    return t("take_in.sentence_separator").join(sentences)


def log_failures(report: TakeInReport, log: ActivityLog) -> None:
    """收進時出錯的每一頁在紀錄檔寫一筆，內容跟「查看」寫的相同"""
    for failed in report.failed:
        log.record(LogEntry(t("take_in.action", page=failed.page), message=failed.message))


def _blocked_reason(blocked: BlockedPage) -> str:
    """一頁為什麼沒有收：哪一欄不在自己的位置"""
    if not blocked.found:
        return t("take_in.blocked.lost", column=blocked.column, expected=blocked.expected)
    return t("take_in.blocked.moved", column=blocked.column, found=blocked.found, expected=blocked.expected)


class TakeInBar(QFrame):
    """收進的提示列；沒有要說的時隱藏"""

    def __init__(self, open_spreadsheet: Callable[[], None], parent: Optional[QWidget] = None):
        """建立隱藏的提示列

        Args:
            open_spreadsheet: 「查看」裡按「開啟譜庫目錄」時呼叫
            parent: 父元件
        """
        super().__init__(parent)
        self._open_spreadsheet = open_spreadsheet
        # 現在寫著的；關掉後為空的
        self.report = TakeInReport()
        self.setObjectName("takeInBar")
        self.setStyleSheet(
            f"#takeInBar {{ {INFO_BANNER_STYLE} }} #takeInBar QLabel {{ {INFO_BANNER_STYLE} padding: 0; }}"
        )
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.message = QLabel()
        self.message.setWordWrap(True)
        row.addWidget(self.message, stretch=1)
        self.view_button = QPushButton(t("take_in.view"))
        self.view_button.clicked.connect(self._view)
        row.addWidget(self.view_button)
        self.close_button = QPushButton(t("take_in.close"))
        self.close_button.clicked.connect(self._dismiss)
        row.addWidget(self.close_button)
        self.hide()

    def show_report(self, report: TakeInReport) -> None:
        """寫出收進了什麼；還沒關掉時跟之前的接在一起"""
        self.report = self.report.followed_by(report)
        text = notice_text(self.report)
        self.message.setText(text)
        self.setVisible(bool(text))

    def _view(self) -> None:
        """按了「查看」：開對照表"""
        dialog = TakeInDialog(self.report, self._open_spreadsheet, self.window())
        dialog.exec()
        dialog.deleteLater()

    def _dismiss(self) -> None:
        """按了「關閉」：收起，內容不留"""
        self.report = TakeInReport()
        self.hide()


class TakeInDialog(QDialog):
    """「查看」：收進的對照表，一處一列；沒有收的（欄位被移動過或出錯的頁、看不懂的值、那一筆已經不在譜庫的、不能刪的列）排在前面"""

    def __init__(self, report: TakeInReport, open_spreadsheet: Callable[[], None], parent: Optional[QWidget] = None):
        """
        Args:
            report: 收進的結果
            open_spreadsheet: 按「開啟譜庫目錄」時呼叫
            parent: 父元件
        """
        super().__init__(parent)
        self.setWindowTitle(t("take_in.title"))
        self.resize(900, 600)
        layout = QVBoxLayout(self)
        self._table = QTableWidget(0, len(_COLUMNS))
        self._table.setHorizontalHeaderLabels([t(key) for key in _COLUMNS])
        self._table.verticalHeader().setVisible(False)
        self._table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._table.setSelectionMode(QAbstractItemView.NoSelection)
        self._table.setWordWrap(True)
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        for column in (3, 4):
            header.setSectionResizeMode(column, QHeaderView.Stretch)
        # 欄寬變了之後列高跟著內容，長的備註才看得到全文
        header.sectionResized.connect(self._table.resizeRowsToContents)
        layout.addWidget(self._table, stretch=1)
        self._fill(report)
        buttons = QHBoxLayout()
        spreadsheet_button = QPushButton(t("catalog.toolbar.open_spreadsheet"))
        spreadsheet_button.clicked.connect(lambda: open_spreadsheet())
        buttons.addWidget(spreadsheet_button)
        buttons.addStretch()
        close_button = QPushButton(t("take_in.close"))
        close_button.setDefault(True)
        close_button.clicked.connect(self.accept)
        buttons.addWidget(close_button)
        layout.addLayout(buttons)

    def _fill(self, report: TakeInReport) -> None:
        """填進各段；沒有的段不寫"""
        red = ALERT_COLORS[0]
        self._band("take_in.band.blocked", len(report.blocked), ALERT_COLORS)
        for blocked in report.blocked:
            self._add([blocked.page, "", blocked.column, "", _blocked_reason(blocked)], new_color=red)
        self._band("take_in.band.failed", len(report.failed), ALERT_COLORS)
        for failed in report.failed:
            self._add([failed.page, "", "", "", failed.message], new_color=red)
        self._band("take_in.band.unread", len(report.unread), ALERT_COLORS)
        for cell in report.unread:
            hint = t("take_in.formula") if cell.formula else cell.hint
            typed = cell.typed or t("catalog.list.blank")
            self._add([
                *_place(cell.spot), t("take_in.kept", value=cell.kept) if cell.kept else t("catalog.list.blank"),
                t("take_in.typed", value=typed, hint=hint) if hint else typed,
            ], new_color=red)
        self._band("take_in.band.discarded", len(report.discarded), ALERT_COLORS)
        for lost in report.discarded:
            self._add([*_place(lost.spot), lost.old or t("catalog.list.blank"), lost.typed], new_color=red)
        self._band("take_in.band.restored", len(report.restored), ALERT_COLORS)
        for restored in report.restored:
            self._add([*_place(restored.spot), "", restored.reason.text], new_color=red)
        self._band("take_in.band.added", len(report.added), SUCCESS_COLORS)
        for row in report.added:
            page, record, _ = _place(row.spot)
            self._add([page, record, t(_ADDED_KEYS[row.kind][0]), "", _added_text(row)], new_color=SUCCESS_COLORS[0])
        self._band("take_in.band.edits", len(report.taken), INFO_COLORS)
        for cell in report.taken:
            notes = _notes_text(cell.notes)
            old, new = (value or t("catalog.list.blank") for value in (cell.old, cell.new))
            self._add(
                [*_place(cell.spot), old, t("take_in.noted", value=new, notes=notes) if notes else new], old_color=MUTED_TEXT_COLOR,
            )

    def _band(self, key: str, count: int, colors: Sequence[str]) -> None:
        """橫跨整列的分段標題，寫出幾處；沒有時不寫"""
        if not count:
            return
        row = self._add([t(key, count=count), "", "", "", ""])
        item = self._table.item(row, 0)
        item.setForeground(QColor(colors[0]))
        item.setBackground(QColor(colors[1]))
        font = item.font()
        font.setBold(True)
        item.setFont(font)
        self._table.setSpan(row, 0, 1, len(_COLUMNS))

    def _add(self, texts: List[str], old_color: str = "", new_color: str = "") -> int:
        """加一列，回傳是第幾列；原值與新值可以另給字色"""
        row = self._table.rowCount()
        self._table.insertRow(row)
        for column, text in enumerate(texts):
            item = QTableWidgetItem(text)
            item.setFlags(Qt.ItemIsEnabled)
            color = {3: old_color, 4: new_color}.get(column)
            if color:
                item.setForeground(QColor(color))
            self._table.setItem(row, column, item)
        return row


def _notes_text(notes: Sequence[TakenNote]) -> str:
    """連帶做的事，連成一句"""
    return t("take_in.separator").join(t(_NOTE_KEYS[note]) for note in notes)


def _added_text(row: AddedRow) -> str:
    """新增的一列填了哪些欄，連帶的事接在後面"""
    fields = t("take_in.separator").join(t("take_in.field", name=name, value=value) for name, value in row.fields)
    notes = _notes_text(row.notes)
    return t("take_in.added.noted", fields=fields, notes=notes) if fields and notes else fields or notes


def _place(spot: PageSpot) -> List[str]:
    """一處的頁、哪一筆與欄"""
    record = t("take_in.record", title=spot.title, record=spot.record) if spot.record else spot.title
    return [spot.page, record, spot.column]
