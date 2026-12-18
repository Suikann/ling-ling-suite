# -*- coding: utf-8 -*-
"""
整理譜庫的畫面

譜庫視窗工具列的「整理譜庫…」經 reorganize_catalog：在等待視窗裡讀出計畫（譜庫服務的 reorganize_plan，只讀），
開對照表 ReorganizeDialog，按「整理」後在等待視窗裡照選擇搬移、改名、登記與移到「雜項」（reorganize），寫出結果。
讀不到或寫不進去時譜庫視窗頂端顯示提示列，按「重試」以同一批接著做；重新開一次整理譜庫，算出的計畫只剩還沒做的。

對照表照原型選定的變體 C：左邊篩選，右邊一首曲目一張卡片（左邊色條：藍色會動、灰色有預設不動的、琥珀色還沒登記），
底部一句摘要加「取消」「整理」。每個資料夾一段：勾選框、「現在：」完整路徑、「整理後：」上層路徑加可改的名稱欄與份數、
一行說明。混在一起的樂章放在該曲目的卡片裡：小表格逐樂章一列（可勾的樂章、份數、整理後的路徑，跟著版本資料夾
勾不勾、改的名稱變），沒登記樂章的檔每個版本資料夾一列，寫明留在原處。還沒登記的資料夾各一張卡片：不動、登記為曲目（展開曲名、作曲家、編曲者、區別）、移到「雜項」，預設不動，
選後兩者時顯示整理後的位置。規則都在 core/catalog_reorganize.py，這裡只收集勾選與填寫（ReorganizeChoices）。

使用範例：
    from ui.catalog_reorganize_dialog import reorganize_catalog
    reorganize_catalog(window, error_bar, connect, root_folder_id, done=window.refresh)
"""
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QFrame, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QListWidget, QMessageBox, QPushButton, QRadioButton, QScrollArea, QSplitter,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from core.catalog_display import indistinct_piece
from core.catalog_reorganize import (
    ROOT_MARK, FolderNote, FolderStep, FolderTarget, LooseFolder, MovementSplit, NewPiece, PieceCard,
    ReorganizeChoices, ReorganizePlan, reorganize_summary,
)
from core.constants import INFO_COLORS, INVALID_FIELD_STYLE, MUTED_TEXT_COLOR, POSITIVE_TEXT_COLOR, WARNING_COLORS
from core.locale import t, t_in
from services.catalog_service import CatalogService, PendingReorganize
from ui.catalog_error_bar import CatalogErrorBar
from ui.catalog_tasks import wait_for_catalog

# 左邊的篩選，依順序
FILTER_ALL, FILTER_CHANGES, FILTER_MOVEMENTS, FILTER_LOOSE, FILTER_DEFAULT_OFF = range(5)
_FILTER_KEYS = (
    "reorganize.filter.all", "reorganize.filter.changes", "reorganize.filter.movements", "reorganize.filter.loose",
    "reorganize.filter.default_off",
)
# 混在一起的樂章的小表格：樂章、檔案、整理後
_MOVEMENT_COLUMNS = ("reorganize.movements.movement", "reorganize.movements.files", "reorganize.movements.after")
_ROW_HEIGHT = 30
# 還沒登記的資料夾的三個選擇（單選鈕的 ID）
KEEP, REGISTER, MISC = range(3)
_LOOSE_CHOICE_KEYS = ("reorganize.keep", "reorganize.register", "reorganize.misc")
_NOTE_KEYS = {
    FolderNote.TO_SCORES: "reorganize.note.to_scores",
    FolderNote.INTO_PIECE_FOLDER: "reorganize.note.into_piece_folder",
    FolderNote.NAMED_BY_HAND: "reorganize.note.named_by_hand",
    FolderNote.NAMED_BY_HAND_IN_PIECE_FOLDER: "reorganize.note.named_by_hand_in_piece_folder",
}


def reorganize_catalog(
    parent: QWidget, error_bar: CatalogErrorBar, connect: Callable[[], CatalogService], root_folder_id: str,
    done: Callable[[], None],
) -> None:
    """整理譜庫的整個流程：讀計畫、開對照表、照選擇整理並寫出結果

    Args:
        parent: 對話框的父元件（譜庫視窗）
        error_bar: 譜庫視窗頂端的提示列
        connect: 在背景執行緒取得譜庫服務的函式
        root_folder_id: 譜庫根資料夾的 Drive ID
        done: 整理了（含失敗而停在中途）之後呼叫，例如重新讀取譜庫視窗
    """
    read, plan = wait_for_catalog(
        parent, error_bar, t("reorganize.title"), t("reorganize.reading"),
        lambda: connect().reorganize_plan(root_folder_id), t("catalog.error.cannot_read"),
        lambda: reorganize_catalog(parent, error_bar, connect, root_folder_id, done),
    )
    if not read:
        return
    if not plan.cards and not plan.loose:
        QMessageBox.information(parent, t("reorganize.title"), t("reorganize.empty"))
        return
    dialog = ReorganizeDialog(plan, parent)
    if dialog.exec() != QDialog.Accepted:
        return
    _reorganize(parent, error_bar, connect, PendingReorganize(plan, dialog.choices()), done)


def _reorganize(
    parent: QWidget, error_bar: CatalogErrorBar, connect: Callable[[], CatalogService], pending: PendingReorganize,
    done: Callable[[], None],
) -> None:
    """在等待視窗裡照選擇整理；失敗時提示列按「重試」以同一個 pending 接著做"""
    finished, _ = wait_for_catalog(
        parent, error_bar, t("reorganize.title"), t("reorganize.working"), lambda: connect().reorganize(pending),
        t("catalog.error.cannot_write"), lambda: _reorganize(parent, error_bar, connect, pending, done),
    )
    if finished:
        QMessageBox.information(parent, t("reorganize.title"), t("reorganize.done"))
    done()


def path_text(path: Sequence[str]) -> str:
    """路徑的寫法：名稱以「/」連接，譜庫根資料夾寫成「（根目錄）」"""
    return "/".join(t("reorganize.root") if name == ROOT_MARK else name for name in path)


class ReorganizeDialog(QDialog):
    """整理譜庫的對照表：左邊篩選，右邊每首曲目（或每個還沒登記的資料夾）一張卡片，按「整理」確認"""

    def __init__(self, plan: ReorganizePlan, parent=None):
        """
        Args:
            plan: reorganize_plan 讀出的計畫
            parent: 父元件
        """
        super().__init__(parent)
        self.setWindowTitle(t("reorganize.title"))
        self.resize(900, 640)
        self._plan = plan
        # 已登記資料夾的勾選框與名稱欄、還沒登記的資料夾的選擇與登記欄位（Drive ID → 元件）
        self.checks: Dict[str, QCheckBox] = {}
        self.names: Dict[str, QLineEdit] = {}
        self.loose_choices: Dict[str, QButtonGroup] = {}
        self.register_fields: Dict[str, Tuple[QLineEdit, QLineEdit, QLineEdit, QLineEdit]] = {}
        # 混在一起的樂章的勾選框（MovementSplit.key → 元件）
        self.movement_checks: Dict[Tuple[str, str], QCheckBox] = {}
        self._targets: Dict[str, QLabel] = {}
        # 樂章表格裡整理後的路徑：（儲存格，卡片，樂章）
        self._movement_targets: List[Tuple[QTableWidgetItem, PieceCard, MovementSplit]] = []
        self._piece_cards: List[Tuple[QFrame, PieceCard]] = []
        self._loose_cards: List[Tuple[QFrame, LooseFolder]] = []
        layout = QVBoxLayout(self)
        self._filters = QListWidget()
        self._filters.setFixedWidth(200)
        self._filters.addItems([t(key) for key in _FILTER_KEYS])
        self._filters.currentRowChanged.connect(self._apply_filter)
        content = QWidget()
        cards = QVBoxLayout(content)
        for card in plan.cards:
            frame = self._piece_card(card)
            self._piece_cards.append((frame, card))
            cards.addWidget(frame)
        for folder in plan.loose:
            frame = self._loose_card(folder)
            self._loose_cards.append((frame, folder))
            cards.addWidget(frame)
        cards.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)
        split = QSplitter(Qt.Horizontal)
        split.addWidget(self._filters)
        split.addWidget(scroll)
        split.setStretchFactor(1, 1)
        layout.addWidget(split, stretch=1)
        self._summary = QLabel()
        self._summary.setWordWrap(True)
        layout.addWidget(self._summary)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self._confirm = QPushButton(t("reorganize.confirm"))
        buttons.addButton(self._confirm, QDialogButtonBox.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._filters.setCurrentRow(FILTER_ALL)
        self._update()

    def choices(self) -> ReorganizeChoices:
        """對照表上勾選與填寫的結果：勾了的資料夾與它的名稱（清空時照規則的名稱）、勾了的樂章，要登記與移到「雜項」的資料夾"""
        steps = {step.folder_id: step for card in self._plan.cards for step in card.folders}
        names = {
            folder_id: self.names[folder_id].text().strip() or steps[folder_id].name
            for folder_id, check in self.checks.items() if check.isChecked()
        }
        register = {}
        misc = []
        for folder_id, group in self.loose_choices.items():
            if group.checkedId() == REGISTER:
                register[folder_id] = self._new_piece(folder_id)
            elif group.checkedId() == MISC:
                misc.append(folder_id)
        movements = tuple(key for key, check in self.movement_checks.items() if check.isChecked())
        return ReorganizeChoices(names, register, tuple(misc), movements)

    def visible_cards(self) -> List[QFrame]:
        """目前篩選下顯示的卡片，依順序"""
        return [frame for frame, _ in self._piece_cards + self._loose_cards if not frame.isHidden()]

    def _frame(self, accent: str) -> Tuple[QFrame, QVBoxLayout]:
        """一張卡片：左邊 accent 色條"""
        frame = QFrame()
        frame.setObjectName("reorganizeCard")
        frame.setStyleSheet(f"QFrame#reorganizeCard {{ border-left: 4px solid {accent}; border-radius: 4px; }}")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(12, 8, 12, 10)
        return frame, layout

    def _piece_card(self, card: PieceCard) -> QFrame:
        """一首曲目的卡片：標題是曲目的顯示文字，每個要動的資料夾一段，混在一起的樂章一個小表格"""
        default_off = any(not step.checked for step in card.folders) or any(not s.checked for s in card.movements)
        frame, layout = self._frame(MUTED_TEXT_COLOR if default_off else INFO_COLORS[0])
        title = QLabel(card.title)
        title.setStyleSheet("font-weight: bold;")
        layout.addWidget(title)
        for step in card.folders:
            text = (t("reorganize.check_one") if len(card.folders) == 1
                    else t("reorganize.check_named", name=step.current_name))
            check = QCheckBox(text)
            check.setChecked(step.checked)
            self.checks[step.folder_id] = check
            layout.addWidget(check)
            form = QFormLayout()
            form.addRow(t("reorganize.now"), self._gray(path_text(step.path) + "/"))
            name = QLineEdit(step.name)
            name.setEnabled(step.checked)
            self.names[step.folder_id] = name
            check.toggled.connect(name.setEnabled)
            check.toggled.connect(self._update)
            name.textChanged.connect(self._update)
            row = QHBoxLayout()
            row.addWidget(self._gray(path_text(self._parent_path(card, step)) + "/"))
            row.addWidget(name, stretch=1)
            row.addWidget(self._gray(t("reorganize.files", count=step.files)))
            form.addRow(t("reorganize.after"), row)
            layout.addLayout(form)
            note = self._gray(t(_NOTE_KEYS[step.note]))
            note.setWordWrap(True)
            layout.addWidget(note)
        if card.movements or card.unsorted:
            layout.addWidget(self._movement_table(card))
        return frame

    def _movement_table(self, card: PieceCard) -> QWidget:
        """混在一起的樂章：標題一行，小表格逐樂章一列（可勾），沒登記樂章的檔每個版本資料夾一列"""
        box = QWidget()
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 4, 0, 0)
        title = QLabel(t("reorganize.movements.title"))
        title.setStyleSheet(f"font-weight: bold; color: {WARNING_COLORS[0]};")
        layout.addWidget(title)
        rows = len(card.movements) + len(card.unsorted)
        table = QTableWidget(rows, len(_MOVEMENT_COLUMNS))
        table.setObjectName("reorganizeMovements")
        table.setHorizontalHeaderLabels([t(key) for key in _MOVEMENT_COLUMNS])
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(_ROW_HEIGHT)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionMode(QAbstractItemView.NoSelection)
        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        for row, split in enumerate(card.movements):
            check = QCheckBox(split.name)
            check.setChecked(split.checked)
            check.toggled.connect(self._update)
            self.movement_checks[split.key] = check
            table.setCellWidget(row, 0, check)
            table.setItem(row, 1, QTableWidgetItem(t("reorganize.files", count=len(split.files))))
            target = QTableWidgetItem()
            target.setForeground(QColor(POSITIVE_TEXT_COLOR))
            table.setItem(row, 2, target)
            self._movement_targets.append((target, card, split))
        for row, unsorted in enumerate(card.unsorted, len(card.movements)):
            stay = t("reorganize.movements.stay", names=t("reorganize.separator").join(unsorted.names))
            for column, text in enumerate((t("reorganize.movements.unsorted"),
                                           t("reorganize.files", count=len(unsorted.names)), stay)):
                item = QTableWidgetItem(text)
                item.setForeground(QColor(WARNING_COLORS[0]))
                if column == 2:
                    item.setToolTip(path_text(unsorted.edition_path) + "/")
                table.setItem(row, column, item)
        table.setFixedHeight(header.sizeHint().height() + _ROW_HEIGHT * rows + 2 * table.frameWidth())
        layout.addWidget(table)
        return box

    def _loose_card(self, folder: LooseFolder) -> QFrame:
        """還沒登記的資料夾的卡片：不動、登記為曲目、移到「雜項」三選一，選登記時展開曲目欄位"""
        frame, layout = self._frame(WARNING_COLORS[0])
        title = QLabel(t("reorganize.loose_title", path=path_text(folder.path), count=folder.files))
        title.setStyleSheet("font-weight: bold;")
        layout.addWidget(title)
        row = QHBoxLayout()
        group = QButtonGroup(frame)
        for choice, key in enumerate(_LOOSE_CHOICE_KEYS):
            button = QRadioButton(t(key))
            button.setChecked(choice == KEEP)
            group.addButton(button, choice)
            row.addWidget(button)
        row.addStretch(1)
        layout.addLayout(row)
        self.loose_choices[folder.folder_id] = group
        fields = QWidget()
        form = QFormLayout(fields)
        form.setContentsMargins(0, 0, 0, 0)
        title_edit = QLineEdit(folder.name)
        composer = QLineEdit()
        arranger = QLineEdit()
        arranger.setPlaceholderText(t("reorganize.arranger_hint"))
        distinction = QLineEdit()
        distinction.setPlaceholderText(t("catalog.piece.distinction_hint"))
        for key, edit in (("catalog.piece.name", title_edit), ("catalog.piece.composer", composer),
                          ("catalog.piece.arranger", arranger), ("catalog.piece.distinction", distinction)):
            form.addRow(t(key), edit)
            edit.textChanged.connect(self._update)
        self.register_fields[folder.folder_id] = (title_edit, composer, arranger, distinction)
        fields.setVisible(False)
        layout.addWidget(fields)
        target = QLabel()
        target.setStyleSheet(f"color: {POSITIVE_TEXT_COLOR};")
        target.setVisible(False)
        self._targets[folder.folder_id] = target
        layout.addWidget(target)

        def chosen(choice: int, on: bool) -> None:
            """換了選擇：登記時展開欄位，登記或移到「雜項」時顯示整理後的位置"""
            if on:
                fields.setVisible(choice == REGISTER)
                target.setVisible(choice != KEEP)
                self._update()
        group.idToggled.connect(chosen)
        return frame

    @staticmethod
    def _gray(text: str) -> QLabel:
        """灰字"""
        label = QLabel(text)
        label.setStyleSheet(f"color: {MUTED_TEXT_COLOR};")
        return label

    def _scores_path(self) -> Tuple[str, ...]:
        """「樂譜」的路徑"""
        return ROOT_MARK, self._plan.scores_folder_name

    def _parent_path(self, card: PieceCard, step: FolderStep) -> Tuple[str, ...]:
        """資料夾整理後的上層路徑：「樂譜」，或曲目資料夾（還沒有時是要新建的那個）"""
        if step.target is FolderTarget.SCORES:
            return self._scores_path()
        return card.piece_folder_path or self._scores_path() + (card.piece_folder_name,)

    def _edition_path_after(self, card: PieceCard, split: MovementSplit) -> Tuple[str, ...]:
        """版本資料夾整理後的路徑：勾了時是整理後的上層加上（改過的）名稱，沒勾或不用動時是現在的路徑"""
        step: Optional[FolderStep] = next((s for s in card.folders if s.folder_id == split.edition_folder_id), None)
        if step is None or not self.checks[step.folder_id].isChecked():
            return split.edition_path
        return self._parent_path(card, step) + (self.names[step.folder_id].text().strip() or step.name,)

    def _new_piece(self, folder_id: str) -> NewPiece:
        """登記為曲目的欄位"""
        title, composer, arranger, distinction = (edit.text() for edit in self.register_fields[folder_id])
        return NewPiece(title.strip(), composer.strip(), arranger.strip(), distinction.strip())

    def _apply_filter(self, row: int) -> None:
        """依左邊的篩選顯示卡片"""
        for frame, card in self._piece_cards:
            checked = [step.checked for step in card.folders] + [split.checked for split in card.movements]
            frame.setVisible(
                row == FILTER_ALL or (row == FILTER_CHANGES and any(step.checked for step in card.folders))
                or (row == FILTER_MOVEMENTS and bool(card.movements or card.unsorted))
                or (row == FILTER_DEFAULT_OFF and not all(checked))
            )
        for frame, _ in self._loose_cards:
            frame.setVisible(row in (FILTER_ALL, FILTER_LOOSE, FILTER_DEFAULT_OFF))

    def _update(self, *_args) -> None:
        """更新還沒登記的資料夾與樂章整理後的位置、欄位紅框、底部的摘要；登記的欄位不合或沒有要做的事時「整理」不能按"""
        for target, card, split in self._movement_targets:
            after = self._edition_path_after(card, split)
            if self.movement_checks[split.key].isChecked():
                after += (split.name,)
            target.setText(path_text(after) + "/")
        problems = False
        for folder_id, group in self.loose_choices.items():
            choice = group.checkedId()
            title, _, _, distinction = self.register_fields[folder_id]
            piece = self._new_piece(folder_id)
            missing = choice == REGISTER and not piece.title
            clash = choice == REGISTER and not missing and indistinct_piece(
                piece.title, piece.composer, piece.arranger, piece.distinction, self._plan.pieces,
                self._plan.composers,
            ) is not None
            title.setStyleSheet(INVALID_FIELD_STYLE if missing else "")
            distinction.setStyleSheet(INVALID_FIELD_STYLE if clash else "")
            problems |= missing or clash
            if choice == REGISTER:
                path = self._scores_path() + (self._plan.new_piece_folder_name(piece),)
            else:
                path = (ROOT_MARK, t_in(self._plan.locale, "catalog.folder.misc"), self._loose_name(folder_id))
            self._targets[folder_id].setText(t("reorganize.moved_to", path=path_text(path)))
        choices = self.choices()
        summary = reorganize_summary(self._plan, choices)
        separator = t("reorganize.separator")
        parts = [
            t("reorganize.summary.moves", count=summary.moves), t("reorganize.summary.renames", count=summary.renames),
            t("reorganize.summary.movements", count=summary.movement_folders, files=summary.movement_files),
        ]
        if summary.registers:
            parts.append(t("reorganize.summary.registers", count=summary.registers))
        if summary.misc:
            parts.append(t("reorganize.summary.misc", count=summary.misc))
        self._summary.setText(t("reorganize.summary", parts=separator.join(parts)))
        nothing = not choices.names and not choices.register and not choices.misc and not choices.movements
        self._confirm.setEnabled(not problems and not nothing)

    def _loose_name(self, folder_id: str) -> str:
        """還沒登記的資料夾現在的名稱"""
        return next(folder.name for _, folder in self._loose_cards if folder.folder_id == folder_id)

