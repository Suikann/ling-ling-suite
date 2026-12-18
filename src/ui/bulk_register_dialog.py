# -*- coding: utf-8 -*-
"""
舊譜批次登記的畫面

譜庫視窗工具列的「舊譜批次登記…」經 register_old_scores：問公演資料夾的網址或 ID，在等待視窗裡讀出計畫
（譜庫服務的 bulk_register_plan），開對照表 BulkRegisterDialog，按「登記」後在等待視窗裡照計畫複製並登記
（bulk_register，可以取消），寫出結果。讀不到或寫不進去時譜庫視窗頂端顯示提示列，按「重試」以同一批接著做。

對照表照整理譜庫原型 C 的卡片：每首曲目一張，勾選框是公演裡的資料夾名稱，可以改曲名（必填）、作曲家、編曲者、區別，
列出認出的聲部、認不出的檔（照樣複製、不登記）與不是 PDF 的檔（不複製）。上次登記到一半的寫出還要補幾份、欄位不能改；
做完的灰掉、不能勾。規則都在 core/bulk_register.py，這裡只把欄位寫回計畫、標出沒填與分不出來。

使用範例：
    from ui.bulk_register_dialog import register_old_scores
    register_old_scores(window, error_bar, connect, root_folder_id, done=window.refresh)
"""
import threading
from typing import Callable, List

from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QInputDialog, QLabel, QLineEdit, QMessageBox, QPushButton,
    QScrollArea, QVBoxLayout, QWidget,
)

from core.bulk_register import BulkPlan, BulkResult, BulkSong, FileRole, song_clash
from core.constants import INVALID_FIELD_STYLE
from core.locale import t
from services.catalog_service import CatalogService, PendingBulkRegister
from ui.catalog_error_bar import CatalogErrorBar
from ui.catalog_settings_dialog import extract_folder_id
from ui.catalog_tasks import wait_for_catalog


def register_old_scores(
    parent: QWidget, error_bar: CatalogErrorBar, connect: Callable[[], CatalogService], root_folder_id: str,
    done: Callable[[], None],
) -> None:
    """舊譜批次登記的整個流程：問公演資料夾、讀計畫、開對照表、照計畫登記並寫出結果

    Args:
        parent: 對話框的父元件（譜庫視窗）
        error_bar: 譜庫視窗頂端的提示列
        connect: 在背景執行緒取得譜庫服務的函式
        root_folder_id: 譜庫根資料夾的 Drive ID
        done: 登記了（含取消而停在中途）之後呼叫，例如重新讀取譜庫視窗
    """
    text, ok = QInputDialog.getText(parent, t("bulk.title"), t("bulk.folder_prompt"))
    if not ok or not text.strip():
        return
    _plan_and_register(parent, error_bar, connect, root_folder_id, extract_folder_id(text), done)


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
            card = _SongCard(song, self._update)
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

    def cards(self) -> List[QGroupBox]:
        """每首曲目的卡片，依計畫的順序"""
        return list(self._cards)

    def _update(self) -> None:
        """標出沒填曲名與分不出來的卡片，更新合計；有勾選的卡片不合時「登記」不能按"""
        problems = False
        for card in self._cards:
            problems |= card.mark(self._plan)
        chosen = self._plan.chosen
        self._summary.setText(t(
            "bulk.summary", songs=len(chosen), files=sum(len(song.remaining) for song in chosen),
        ))
        self._register_button.setEnabled(bool(chosen) and not problems)


class _SongCard(QGroupBox):
    """一首曲目的卡片：勾選框（資料夾名稱）、曲名、作曲家、編曲者、區別，與認出的聲部、認不出的檔"""

    def __init__(self, song: BulkSong, changed: Callable[[], None]):
        """
        Args:
            song: 計畫裡的一首（勾選與欄位改在它上面）
            changed: 勾選或欄位改了之後呼叫
        """
        super().__init__(song.folder.name)
        self._song = song
        self._changed = changed
        self.setCheckable(True)
        self.setChecked(song.selected and not song.done)
        self.setEnabled(not song.done)
        self.toggled.connect(self._toggle)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.title_edit = self._field(form, "catalog.piece.name", song.title, "title")
        self.composer_edit = self._field(form, "catalog.piece.composer", song.composer, "composer")
        self.arranger_edit = self._field(form, "catalog.piece.arranger", song.arranger, "arranger")
        self.distinction_edit = self._field(form, "catalog.piece.distinction", song.distinction, "distinction")
        self.distinction_edit.setPlaceholderText(t("catalog.piece.distinction_hint"))
        layout.addLayout(form)
        for line in self._lines(song):
            label = QLabel(line)
            label.setWordWrap(True)
            layout.addWidget(label)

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

    def _toggle(self, checked: bool) -> None:
        """勾選改了：寫回曲目"""
        self._song.selected = checked
        self._changed()

    @staticmethod
    def _lines(song: BulkSong) -> List[str]:
        """卡片下方的說明：做完或還要補幾份、認出的聲部、認不出的檔、不是 PDF 的檔"""
        separator = t("bulk.list_separator")
        lines = []
        if song.done:
            lines.append(t("bulk.done"))
        elif song.registered:
            lines.append(t("bulk.resume", files=len(song.remaining)))
        parts = [t("bulk.score")] if any(f.role is FileRole.SCORE for f in song.recognised) else []
        parts += [f.voice for f in song.recognised if f.role is FileRole.VOICE]
        lines.append(t("bulk.parts", parts=separator.join(parts) or t("bulk.none")))
        if song.unrecognised:
            lines.append(t("bulk.unrecognised", files=separator.join(f.file.name for f in song.unrecognised)))
        if song.others:
            lines.append(t("bulk.others", files=separator.join(song.others)))
        return lines

    def mark(self, plan: BulkPlan) -> bool:
        """勾選著時，曲名沒填就曲名欄紅框，分不出來就區別欄紅框

        Returns:
            這張卡片是否擋下登記
        """
        active = self.isChecked() and not self._song.done
        missing = active and not self._song.title.strip()
        clash = active and not missing and song_clash(plan, self._song)
        self.title_edit.setStyleSheet(INVALID_FIELD_STYLE if missing else "")
        self.distinction_edit.setStyleSheet(INVALID_FIELD_STYLE if clash else "")
        return missing or clash
