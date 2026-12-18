# -*- coding: utf-8 -*-
"""
新建版本時填的欄位（原型 #160 新建版本的 A）

連線對話框選「新建版本…」時展開在選單下方，譜庫視窗「新增版本」的小對話框（NewEditionDialog，按鈕是「建立」）
裡也是這一個元件，標記為曲目時也用它填唯一的版本的出版社與年份。只負責輸入；名稱規則與建資料夾都在譜庫服務的
新建操作（CatalogService.create_edition），畫面以同一條規則（core/catalog_display.py 的 edition_names）
決定能不能送出。

- 「新版本」一組：名稱、出版社、年份。曲目還沒有版本時不問名稱（只有一個版本時不必有名稱）。
- 曲目已有版本時名稱必填；原本的版本沒有名稱的，每個多一組「原本的版本（還沒有名稱）」，名稱必填，
  出版社與年份先填好原本的值。
- 必填沒填是紅框；紅字只用在兩個版本同名。

使用範例：
    fields = EditionFieldsWidget(targets.editions_of(piece.id))
    fields.changed.connect(update_confirm)
    if fields.ready():
        PendingPlace(..., edition=fields.fields(), named=fields.named())
    dialog = NewEditionDialog(piece_title, detail.editions, parent=window)
    if dialog.exec() == QDialog.Accepted:
        PendingEdition(piece_id, dialog.edition_fields.fields(), dialog.edition_fields.named(), root_folder_id)
"""
from typing import Dict, List, Sequence, Tuple

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget,
)

from core.catalog_display import NEW_EDITION, EditionNames, edition_names
from core.catalog_models import Edition, EditionFields
from core.constants import INVALID_FIELD_STYLE, INVALID_TEXT_STYLE
from core.locale import t

# 年份欄的寬度
_YEAR_WIDTH = 80


class _Group:
    """一組名稱、出版社、年份輸入欄"""

    def __init__(self, title: str, with_name: bool, edition: Edition = Edition(), hint: str = "", example: str = ""):
        """
        Args:
            title: 這一組的標題
            with_name: 是否問名稱（曲目還沒有版本時不問）
            edition: 原本的版本（出版社與年份先填好）；新版本為空的 Edition
            hint: 欄位上方的一句說明；不要時為空字串
            example: 名稱欄的提示文字
        """
        self.box = QGroupBox(title)
        form = QFormLayout(self.box)
        if hint:
            note = QLabel(hint)
            note.setWordWrap(True)
            form.addRow(note)
        self.name = QLineEdit()
        self.name.setPlaceholderText(example)
        if with_name:
            form.addRow(t("catalog.edition.name_required"), self.name)
        else:
            self.name.setParent(self.box)
            self.name.hide()
        self.publisher = QLineEdit(edition.publisher)
        form.addRow(t("catalog.edition.publisher"), self.publisher)
        self.year = QLineEdit(edition.year)
        self.year.setFixedWidth(_YEAR_WIDTH)
        form.addRow(t("catalog.edition.year"), self.year)

    def fields(self) -> EditionFields:
        """填好的名稱、出版社、年份"""
        return EditionFields(self.name.text(), self.publisher.text(), self.year.text())


class EditionFieldsWidget(QWidget):
    """新版本的欄位，加上原本沒有名稱的版本要補的名稱；任一欄改了就發出 changed"""

    changed = Signal()

    def __init__(self, editions: Sequence[Edition], parent=None):
        """
        Args:
            editions: 曲目已有的版本（新建曲目時為空）
            parent: 父元件
        """
        super().__init__(parent)
        self._editions = list(editions)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._new = _Group(
            t("catalog.edition.new"), bool(self._editions), example=t("catalog.edition.new_example"),
        )
        layout.addWidget(self._new.box)
        unnamed = [edition for edition in self._editions if not edition.edition_label.strip()]
        hint = t("catalog.edition.name_the_original" if len(self._editions) == 1 else "catalog.edition.name_the_others")
        self._originals: List[Tuple[str, _Group]] = []
        for edition in unnamed:
            group = _Group(
                t("catalog.edition.original"), True, edition, hint, t("catalog.edition.original_example"),
            )
            self._originals.append((edition.id, group))
            layout.addWidget(group.box)
        if len(self._editions) == 1:
            moved = QLabel(t("catalog.edition.moved_hint"))
            moved.setWordWrap(True)
            layout.addWidget(moved)
        self._same = QLabel(t("catalog.edition.same_name"))
        self._same.setStyleSheet(INVALID_TEXT_STYLE)
        layout.addWidget(self._same)
        for group in [self._new] + [group for _, group in self._originals]:
            for edit in (group.name, group.publisher, group.year):
                edit.textChanged.connect(self._on_changed)
        self._show_check()

    def fields(self) -> EditionFields:
        """新版本的名稱、出版社、年份（曲目還沒有版本時名稱是空字串）"""
        return self._new.fields()

    def named(self) -> Dict[str, EditionFields]:
        """原本沒有名稱的版本要補上的名稱、出版社、年份：版本 ID → 欄位"""
        return {edition_id: group.fields() for edition_id, group in self._originals}

    def ready(self) -> bool:
        """名稱都填了、沒有同名，可以送出"""
        return self._check().ok

    def _check(self) -> EditionNames:
        """以各版本的名稱檢查（core/catalog_display.py 的 edition_names）"""
        named = self.named()
        names = {e.id: (named[e.id].name if e.id in named else e.edition_label) for e in self._editions}
        names[NEW_EDITION] = self._new.name.text()
        return edition_names(names)

    def _on_changed(self, _text: str):
        """欄位改了：更新紅框與同名的紅字，再通知"""
        self._show_check()
        self.changed.emit()

    def _show_check(self):
        """必填沒填的名稱欄標紅框；兩個版本同名時顯示紅字"""
        check = self._check()
        for edition_id, edit in [(NEW_EDITION, self._new.name)] + [(i, g.name) for i, g in self._originals]:
            edit.setStyleSheet(INVALID_FIELD_STYLE if edition_id in check.missing else "")
        self._same.setVisible(check.same)


class NewEditionDialog(QDialog):
    """譜庫視窗「新增版本」的小對話框：曲目的顯示文字，加上同一組版本欄位，「建立」要等名稱都填好才能按"""

    def __init__(self, piece_title: str, editions: Sequence[Edition], parent=None):
        """
        Args:
            piece_title: 曲目的顯示文字
            editions: 曲目已有的版本
            parent: 父元件
        """
        super().__init__(parent)
        self.setWindowTitle(t("catalog.edition.add"))
        layout = QVBoxLayout(self)
        title = QLabel(piece_title)
        title.setStyleSheet("font-weight: bold;")
        layout.addWidget(title)
        self.edition_fields = EditionFieldsWidget(editions)
        layout.addWidget(self.edition_fields)
        layout.addStretch()
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        create = QPushButton(t("catalog.edition.create"))
        buttons.addButton(create, QDialogButtonBox.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.edition_fields.changed.connect(lambda: create.setEnabled(self.edition_fields.ready()))
        create.setEnabled(self.edition_fields.ready())
