# -*- coding: utf-8 -*-
"""
舊譜批次登記的畫面

譜庫視窗工具列的「舊譜批次登記…」經 register_old_scores：在 Drive 資料夾瀏覽器（ui/drive_folder_browser.py，多列
「與我共用」，也可以貼上網址或 ID）選公演資料夾，在等待視窗裡讀出計畫
（譜庫服務的 bulk_register_plan），開對照表 BulkRegisterDialog，按「登記」後在等待視窗裡照計畫複製並登記
（bulk_register，可以取消），寫出結果。讀不到或寫不進去時譜庫視窗頂端顯示提示列，按「重試」以同一批接著做。

對照表照整理譜庫原型 C 的卡片：每首曲目一張，勾選框是公演裡的資料夾名稱，可以改曲名（必填）、作曲家、編曲者、區別，
勾「有弓法」，列出認出的聲部、認不出的檔（照樣複製、不登記）、內容相同而跳過的檔與不是 PDF 的檔（不複製）。
看起來跟譜庫裡的同一首（曲名相同或有相同的檔）時預設不勾，多一個「收成」選單：新的曲目、那首的另一個版本
（展開新建版本同一組欄位，名稱必填），或取代那首某個版本的譜（列出換掉、新增與不動的聲部，按「登記」先確認：
換掉的舊檔丟進 Drive 垃圾桶，本機專案裡的舊檔存入時會蓋回譜庫）。上次登記到一半的寫出還要補幾份、欄位不能改；
做完的灰掉、不能勾。
規則都在 core/bulk_register.py，這裡只把欄位寫回計畫，勾選改了就重算要跳過的檔，標出沒填、分不出來與版本名稱不合。

使用範例：
    from ui.bulk_register_dialog import register_old_scores
    register_old_scores(window, error_bar, connect, root_folder_id, window.refresh, sign_in, log)
"""
import threading
from typing import Callable, List, Mapping, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QLabel, QLineEdit,
    QMessageBox, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from core.bulk_register import (
    BulkFile, BulkPlan, BulkResult, BulkSong, FileRole, bowings_marked, mark_twins, replacement, song_clash,
    song_edition_names,
)
from core.catalog_display import edition_text, movement_text, piece_text
from core.catalog_models import Movement, Part, is_true
from core.constants import INVALID_FIELD_STYLE
from core.locale import t
from services.activity_log import ActivityLog
from services.catalog_service import CatalogService, PendingBulkRegister
from ui.catalog_error_bar import CatalogErrorBar
from ui.catalog_tasks import wait_for_catalog
from ui.drive_folder_browser import DriveFolderBrowser
from ui.edition_fields import EditionFieldsWidget


def register_old_scores(
    parent: QWidget, error_bar: CatalogErrorBar, connect: Callable[[], CatalogService], root_folder_id: str,
    done: Callable[[], None], sign_in: Callable[[], bool], log: ActivityLog,
) -> None:
    """舊譜批次登記的整個流程：選公演資料夾、讀計畫、開對照表、照計畫登記並寫出結果

    Args:
        parent: 對話框的父元件（譜庫視窗）
        error_bar: 譜庫視窗頂端的提示列
        connect: 在背景執行緒取得譜庫服務的函式
        root_folder_id: 譜庫根資料夾的 Drive ID
        done: 登記了（含取消而停在中途）之後呼叫，例如重新讀取譜庫視窗
        sign_in: 資料夾瀏覽器的提示列「重新登入 Google」時呼叫，回傳是否登入成功
        log: 紀錄檔，資料夾瀏覽器讀不到時寫進去
    """
    browser = DriveFolderBrowser(connect, sign_in, log, parent, shared_with_me=True, hint=t("bulk.folder_prompt"))
    if browser.exec() != QDialog.Accepted or not browser.selected_id:
        return
    _plan_and_register(parent, error_bar, connect, root_folder_id, browser.selected_id, done)


def _plan_and_register(
    parent: QWidget, error_bar: CatalogErrorBar, connect: Callable[[], CatalogService], root_folder_id: str,
    folder_id: str, done: Callable[[], None],
) -> None:
    """讀公演資料夾的計畫，開對照表，確認後登記；讀不到時提示列按「重試」再讀一次"""
    read, plan = wait_for_catalog(
        parent, error_bar, t("bulk.title"), t("bulk.reading"), lambda: connect().bulk_register_plan(folder_id),
        t("catalog.error.cannot_read"),
        lambda: _plan_and_register(parent, error_bar, connect, root_folder_id, folder_id, done),
    )
    if not read:
        return
    if not plan.songs:
        QMessageBox.information(parent, t("bulk.title"), t("bulk.empty", folder=plan.folder.name))
        return
    dialog = BulkRegisterDialog(plan, parent)
    if dialog.exec() != QDialog.Accepted:
        return
    _register(parent, error_bar, connect, PendingBulkRegister(plan, root_folder_id), done)


def _register(
    parent: QWidget, error_bar: CatalogErrorBar, connect: Callable[[], CatalogService], pending: PendingBulkRegister,
    done: Callable[[], None],
) -> None:
    """在等待視窗裡照計畫登記（可以取消），寫出結果；失敗時提示列按「重試」以同一個 pending 接著做"""
    stop = threading.Event()
    finished, result = wait_for_catalog(
        parent, error_bar, t("bulk.title"), t("bulk.copying"),
        lambda: connect().bulk_register(pending, should_stop=stop.is_set), t("catalog.error.cannot_write"),
        lambda: _register(parent, error_bar, connect, pending, done), stop=stop.set,
    )
    if finished:
        QMessageBox.information(parent, t("bulk.title"), result_text(result))
        done()


def result_text(result: BulkResult) -> str:
    """登記的結果：做完幾首、複製幾份；取消而停在中途時說明再按一次會接著做"""
    if result.stopped:
        return t("bulk.stopped", files=result.copied)
    return t("bulk.result", songs=result.songs, files=result.copied)


class BulkRegisterDialog(QDialog):
    """舊譜批次登記的對照表：每首曲目一張卡片，勾選、改欄位，按「登記」確認；改的內容直接寫回計畫"""

    def __init__(self, plan: BulkPlan, parent=None):
        """
        Args:
            plan: bulk_register_plan 讀出的計畫（勾選與欄位直接改在它上面）
            parent: 父元件
        """
        super().__init__(parent)
        self.setWindowTitle(t("bulk.title"))
        self.resize(640, 640)
        self._plan = plan
        self._cards: List[_SongCard] = []
        layout = QVBoxLayout(self)
        intro = QLabel(t("bulk.intro", folder=plan.folder.name))
        intro.setWordWrap(True)
        layout.addWidget(intro)
        content = QWidget()
        cards = QVBoxLayout(content)
        for song in plan.songs:
            card = _SongCard(song, plan, self._update)
            self._cards.append(card)
            cards.addWidget(card)
        cards.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)
        layout.addWidget(scroll, stretch=1)
        self._summary = QLabel()
        layout.addWidget(self._summary)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self._register_button = QPushButton(t("bulk.confirm"))
        buttons.addButton(self._register_button, QDialogButtonBox.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._update()

    def accept(self) -> None:
        """按「登記」：有取代版本的譜的曲目時先確認（換掉的舊檔進垃圾桶、本機專案的舊檔存入時會蓋回），選否就留著"""
        if any(song.replaces for song in self._plan.chosen):
            answer = QMessageBox.question(
                self, t("bulk.title"), t("bulk.replace_confirm"), QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
        super().accept()

    def cards(self) -> List[QGroupBox]:
        """每首曲目的卡片，依計畫的順序"""
        return list(self._cards)

    def _update(self) -> None:
        """依勾選與「收成」重算要跳過的檔，標出沒填曲名、分不出來與版本名稱不合的卡片，更新合計；有勾選的卡片不合時「登記」不能按"""
        mark_twins(self._plan)
        problems = False
        for card in self._cards:
            problems |= card.mark(self._plan)
        chosen = self._plan.chosen
        self._summary.setText(t(
            "bulk.summary", songs=len(chosen), files=sum(len(song.remaining) for song in chosen),
        ))
        self._register_button.setEnabled(bool(chosen) and not problems)


# 「收成」選單每一項另外帶的資料：取代哪個版本的譜（版本 ID；不是取代時為空字串）；項目本身的資料是另一個版本的曲目 ID
_REPLACES_ROLE = Qt.UserRole + 1


class _SongCard(QGroupBox):
    """一首曲目的卡片：勾選框（資料夾名稱）、曲名、作曲家、編曲者、區別、「有弓法」，與認出的聲部、認不出與跳過的檔；
    看起來跟譜庫裡的同一首時多一個「收成」選單，選另一個版本時展開版本欄位，選取代某個版本的譜時列出換掉、新增與不動的"""

    def __init__(self, song: BulkSong, plan: BulkPlan, changed: Callable[[], None]):
        """
        Args:
            song: 計畫裡的一首（勾選與欄位改在它上面）
            plan: 整份計畫（「收成」選單的曲目顯示文字與版本）
            changed: 勾選或欄位改了之後呼叫
        """
        super().__init__(song.folder.name)
        self._song = song
        self._plan = plan
        self._changed = changed
        self.setCheckable(True)
        self.setChecked(song.selected and not song.done)
        self.setEnabled(not song.done)
        self.toggled.connect(self._toggle)
        layout = QVBoxLayout(self)
        self.keep_as = QComboBox()
        self.edition_fields: Optional[EditionFieldsWidget] = None
        self._edition_slot = QVBoxLayout()
        if song.alike:
            self._add_keep_as(layout)
        form = QFormLayout()
        self.title_edit = self._field(form, "catalog.piece.name", song.title, "title")
        self.composer_edit = self._field(form, "catalog.piece.composer", song.composer, "composer")
        self.arranger_edit = self._field(form, "catalog.piece.arranger", song.arranger, "arranger")
        self.distinction_edit = self._field(form, "catalog.piece.distinction", song.distinction, "distinction")
        self.distinction_edit.setPlaceholderText(t("catalog.piece.distinction_hint"))
        layout.addLayout(form)
        layout.addLayout(self._edition_slot)
        self.bowings_box = QCheckBox(t("bulk.bowings"))
        self.bowings_box.setChecked(song.bowings)
        self.bowings_box.setEnabled(not song.registered)
        self.bowings_box.toggled.connect(self._set_bowings)
        layout.addWidget(self.bowings_box)
        self._details = QLabel()
        self._details.setWordWrap(True)
        layout.addWidget(self._details)

    def _add_keep_as(self, layout: QVBoxLayout) -> None:
        """看起來跟譜庫裡的同一首：說明與「收成」選單（新的曲目、其中一首的另一個版本，或取代它某個版本的譜；
        只列有 Drive 資料夾的版本）"""
        pieces = {piece.id: piece for piece in self._plan.pieces}
        texts = [piece_text(pieces[i], self._plan.pieces, self._plan.composers) for i in self._song.alike]
        alike = QLabel(t("bulk.alike", pieces=t("bulk.list_separator").join(texts)))
        alike.setWordWrap(True)
        layout.addWidget(alike)
        self.keep_as.addItem(t("bulk.as_new_piece"), "")
        for piece_id, text in zip(self._song.alike, texts):
            self.keep_as.addItem(t("bulk.as_edition", piece=text), piece_id)
            for edition in self._plan.editions:
                if edition.piece_id == piece_id and edition.drive_folder_id:
                    label = edition_text(edition, self._plan.editions)
                    self.keep_as.addItem(t("bulk.as_replace", piece=text, edition=label), "")
                    self.keep_as.setItemData(self.keep_as.count() - 1, edition.id, _REPLACES_ROLE)
        current = next((
            i for i in range(self.keep_as.count())
            if (self.keep_as.itemData(i) or "", self.keep_as.itemData(i, _REPLACES_ROLE) or "")
            == (self._song.edition_of, self._song.replaces)
        ), 0)
        self.keep_as.setCurrentIndex(current)
        self.keep_as.currentIndexChanged.connect(self._choose_target)
        row = QFormLayout()
        row.addRow(t("bulk.keep_as"), self.keep_as)
        layout.addLayout(row)

    def _choose_target(self, _index: int) -> None:
        """「收成」改了：寫回曲目，另一個版本時換上那首曲目的版本欄位；另一個版本與取代版本的譜時曲目的欄位不能改，
        取代時「有弓法」照那個版本現在的備註"""
        self._song.edition_of = self.keep_as.currentData() or ""
        self._song.replaces = self.keep_as.currentData(_REPLACES_ROLE) or ""
        if self._song.replaces:
            edition = next(e for e in self._plan.editions if e.id == self._song.replaces)
            self.bowings_box.setChecked(bowings_marked(edition.notes))
        if self.edition_fields is not None:
            self.edition_fields.deleteLater()
            self.edition_fields = None
        if self._song.edition_of:
            editions = [e for e in self._plan.editions if e.piece_id == self._song.edition_of]
            self.edition_fields = EditionFieldsWidget(editions)
            self.edition_fields.changed.connect(self._set_edition)
            self._edition_slot.addWidget(self.edition_fields)
        for edit in (self.title_edit, self.composer_edit, self.arranger_edit, self.distinction_edit):
            edit.setEnabled(not self._song.edition_of and not self._song.replaces)
        self._set_edition()

    def _set_edition(self) -> None:
        """版本欄位改了：寫回曲目"""
        if self.edition_fields is not None:
            self._song.edition = self.edition_fields.fields()
            self._song.named = self.edition_fields.named()
        self._changed()

    def _field(self, form: QFormLayout, label_key: str, value: str, attribute: str) -> QLineEdit:
        """表單的一欄：改了就寫回曲目的 attribute；上一次已登記的曲目不能改"""
        edit = QLineEdit(value)
        edit.setReadOnly(self._song.registered)
        edit.textChanged.connect(lambda text: self._set(attribute, text))
        form.addRow(t(label_key), edit)
        return edit

    def _set(self, attribute: str, text: str) -> None:
        """欄位改了：寫回曲目"""
        setattr(self._song, attribute, text)
        self._changed()

    def _set_bowings(self, checked: bool) -> None:
        """「有弓法」改了：寫回曲目"""
        self._song.bowings = checked
        self._changed()

    def _toggle(self, checked: bool) -> None:
        """勾選改了：寫回曲目"""
        self._song.selected = checked
        self._changed()

    @staticmethod
    def _lines(plan: BulkPlan, song: BulkSong) -> List[str]:
        """卡片下方的說明：做完、還要補幾份或整首跳過，認出的聲部（取代版本的譜時是換掉、新增與不動的，加上舊檔的提醒）、
        認不出的檔、跳過的檔、不是 PDF 的檔"""
        separator = t("bulk.list_separator")
        lines = []
        if song.done:
            lines.append(t("bulk.done"))
        elif song.registered:
            lines.append(t("bulk.resume", files=len(song.remaining)))
        elif song.identical:
            lines.append(t("bulk.identical"))
        if song.replaces:
            change = replacement(plan, song)
            movements = {m.id: m for m in plan.movements}
            for key, names in (
                ("bulk.swapped", [_file_text(f) for f, _ in change.swapped]),
                ("bulk.added", [_file_text(f) for f in change.added]),
                ("bulk.kept", [_part_text(p, movements) for p in change.kept]),
            ):
                lines.append(t(key, parts=separator.join(names) or t("bulk.none")))
            lines.append(t("bulk.replace_note"))
        else:
            parts = [t("bulk.score")] if any(f.role is FileRole.SCORE for f in song.recognised) else []
            parts += [f.voice for f in song.recognised if f.role is FileRole.VOICE]
            lines.append(t("bulk.parts", parts=separator.join(parts) or t("bulk.none")))
        if song.unrecognised:
            lines.append(t("bulk.unrecognised", files=separator.join(f.file.name for f in song.unrecognised)))
        if song.twins:
            lines.append(t("bulk.twins", files=separator.join(f.file.name for f in song.twins)))
        if song.others:
            lines.append(t("bulk.others", files=separator.join(song.others)))
        return lines

    def mark(self, plan: BulkPlan) -> bool:
        """更新說明（跳過哪些檔隨勾選而變）；勾選著時，曲名沒填就曲名欄紅框，分不出來就區別欄紅框，
        登記成另一個版本時名稱不合也擋下（紅框在版本欄位裡），取代的版本前面另一首也要取代時「收成」選單紅框

        Returns:
            這張卡片是否擋下登記
        """
        self._details.setText("\n".join(self._lines(plan, self._song)))
        active = self.isChecked() and not self._song.done and not self._song.identical
        as_edition = bool(self._song.edition_of)
        replacing = bool(self._song.replaces)
        missing = active and not as_edition and not replacing and not self._song.title.strip()
        clash = active and not missing and song_clash(plan, self._song)
        unnamed = active and as_edition and not song_edition_names(plan, self._song).ok
        self.title_edit.setStyleSheet(INVALID_FIELD_STYLE if missing else "")
        self.distinction_edit.setStyleSheet(INVALID_FIELD_STYLE if clash and not replacing else "")
        self.keep_as.setStyleSheet(INVALID_FIELD_STYLE if clash and replacing else "")
        return missing or clash or unnamed


def _file_text(file: BulkFile) -> str:
    """取代版本的譜時，一份要登記的檔在說明裡的寫法：總譜或聲部名稱"""
    return t("bulk.score") if file.role is FileRole.SCORE else file.voice


def _part_text(part: Part, movements: Mapping[str, Movement]) -> str:
    """取代版本的譜時，不動的一列在說明裡的寫法：總譜或聲部名稱，樂章的列加上樂章"""
    name = t("bulk.score") if is_true(part.is_score) else part.instrument_name
    if not part.movement_id:
        return name
    movement = movements.get(part.movement_id)
    return t("bulk.in_movement", voice=name, movement=movement_text(movement) if movement else part.movement_id)
