# -*- coding: utf-8 -*-
"""
共用增強元件與 UI 輔助函式
"""
import os
import threading
from typing import Callable, List, Optional, Tuple
from PySide6.QtWidgets import QListWidget, QAbstractItemView, QFileDialog, QMessageBox, QWidget
from PySide6.QtGui import QPainter, QPen, QColor
from PySide6.QtCore import Qt, QRect, QObject, Signal
from core.catalog_constants import SPREADSHEET_URL
from core.constants import PDF_EXTENSION
from core.filename import ensure_extension
from core.locale import t
from core.models import Group, Project
from services.download_service import DownloadOutcome
from services.external_opener import ExternalOpener
from services.file_service import FileService


def not_downloaded_text(outcome: DownloadOutcome) -> str:
    """沒下載好的檔依原因列出；都下載好了時為空字串（下載回原位與一般下載共用）"""
    reasons = (
        ("download.reason.occupied", [item.target for item in outcome.occupied]),
        ("download.reason.mismatched", [item.target for item in outcome.mismatched]),
        ("download.reason.unavailable", list(outcome.unavailable)),
        ("download.reason.failed", [f"{item.target}（{reason}）" for item, reason in outcome.failed]),
    )
    parts = [t(key, files="\n".join(files)) for key, files in reasons if files]
    if not parts:
        return ""
    return "\n\n".join([t("download.not_done", count=len(outcome.not_done))] + parts)


def open_spreadsheet(parent: QWidget, opener: ExternalOpener, spreadsheet_id: str) -> None:
    """以瀏覽器開啟譜庫目錄（試算表），第一頁是曲目總覽；開不了時提示

    Args:
        parent: 提示的父元件
        opener: 以預設程式開啟網址
        spreadsheet_id: 現在設定的譜庫目錄的 ID
    """
    url = SPREADSHEET_URL.format(spreadsheet_id)
    if not opener.open(url):
        QMessageBox.warning(parent, t("dialog.error"), t("dialog.error.external_open_failed", target=url))


def ensure_file_exists(parent: QWidget, path: str, file_service: FileService) -> bool:
    """確認檔案存在；不存在時顯示「找不到檔案」錯誤訊息

    Args:
        parent: 錯誤訊息框的父元件
        path: 要確認的檔案路徑
        file_service: 檔案服務

    Returns:
        檔案存在時為 True
    """
    if file_service.file_exists(path):
        return True
    QMessageBox.critical(parent, t("dialog.error"), t("dialog.error.file_not_found", path=path))
    return False


def ask_save_path(
    parent: QWidget, title: str, suggested: str, filter_label: str, extension: str, file_service: FileService,
) -> str:
    """以存檔對話框詢問存放位置；沒打副檔名時補上

    對話框只確認過使用者打的檔名，補上副檔名後的檔名已有檔案時另外詢問是否取代。

    Args:
        parent: 對話框的父元件
        title: 對話框標題
        suggested: 預設的位置或檔名
        filter_label: 檔案類型的名稱，例如「PDF 檔案」
        extension: 副檔名，含開頭的點，例如 ".pdf"
        file_service: 檔案服務（確認補上副檔名後的檔名是否已有檔案）

    Returns:
        要存放的路徑；按取消或不取代已有的檔案時為空字串
    """
    typed, _ = QFileDialog.getSaveFileName(parent, title, suggested, f"{filter_label} (*{extension})")
    if not typed:
        return ""
    path = ensure_extension(typed, extension)
    if path == typed or not file_service.file_exists(path):
        return path
    answer = QMessageBox.question(
        parent, t("dialog.warning"), t("filedialog.replace", name=os.path.basename(path)),
    )
    return path if answer == QMessageBox.Yes else ""


def pdf_file_choices(
    project: Optional[Project], group: Optional[Group],
) -> List[Tuple[str, str, Optional[Group]]]:
    """分割與旋轉對話框的選檔清單（只列 PDF）

    Args:
        project: 目前專案，可為 None
        group: 要列出的群組（總譜在前、分譜在後）；None 表示只列未分組檔案

    Returns:
        （顯示名稱、檔案路徑、所屬群組）清單
    """
    if not project:
        return []
    return [
        (ref.file.display_name, ref.file.original_path, ref.group)
        for ref in project.file_refs()
        if ref.group is group and ref.file.original_path.lower().endswith(PDF_EXTENSION)
    ]


class ThumbnailLoader(QObject):
    """在背景執行緒算繪 PDF 頁面（縮圖、比較畫面的頁面），完成時回到主執行緒通知

    只通知最近一次 load 的結果：換選其他檔案或頁面後，前一次晚到的結果或錯誤直接捨棄；
    cancel 之後也不再通知。對話框關閉時呼叫 close：除了不再通知，還等還在算繪的執行緒結束，
    算繪開著的 PDF 都關上之後才回傳，呼叫端接著刪掉那些檔才刪得掉（Windows 刪不掉開著的檔）。
    """

    _rendered = Signal(int, object)
    _failed = Signal(int, str)

    def __init__(self, render: Callable[..., object], on_ready: Callable[[object], None],
                 on_error: Callable[[str], None]):
        """建立縮圖載入器

        Args:
            render: 在背景執行緒呼叫的算繪函式，接收 load 的參數（例如 PDF 路徑）、回傳算繪結果（例如各頁縮圖）
            on_ready: 算繪完成時在主執行緒呼叫，參數為算繪結果
            on_error: 算繪失敗時在主執行緒呼叫，參數為錯誤訊息
        """
        super().__init__()
        self._render = render
        self._on_ready = on_ready
        self._on_error = on_error
        self._latest = 0
        self._threads: List[threading.Thread] = []
        self._rendered.connect(self._deliver_ready)
        self._failed.connect(self._deliver_error)

    def load(self, *args):
        """開始在背景以 args 呼叫算繪函式；先前還沒完成的載入作廢"""
        self._latest += 1
        thread = threading.Thread(target=self._run, args=(self._latest, args), daemon=True)
        self._threads = [running for running in self._threads if running.is_alive()] + [thread]
        thread.start()

    def cancel(self):
        """作廢還沒完成的載入"""
        self._latest += 1

    def close(self):
        """作廢還沒完成的載入，並等還在算繪的執行緒都結束才回傳"""
        self.cancel()
        for thread in self._threads:
            thread.join()
        self._threads = []

    def _run(self, ticket: int, args: tuple):
        """在背景執行緒算繪，結果或錯誤連同這次載入的序號送回主執行緒"""
        try:
            result = self._render(*args)
        except Exception as e:
            self._failed.emit(ticket, str(e))
            return
        self._rendered.emit(ticket, result)

    def _deliver_ready(self, ticket: int, result: object):
        """在主執行緒交回算繪結果；只交最近一次載入的"""
        if ticket == self._latest:
            self._on_ready(result)

    def _deliver_error(self, ticket: int, message: str):
        if ticket == self._latest:
            self._on_error(message)


class DragListWidget(QListWidget):
    """增強版清單元件：均勻間距 + 彩色拖拉指示線"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setSpacing(1)
        self.setUniformItemSizes(True)
        self._drop_color = QColor("#7c6ddf")

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.state() != QAbstractItemView.DraggingState:
            return
        drop_pos = self.dropIndicatorPosition()
        if drop_pos == QAbstractItemView.BelowItem:
            index = self.currentIndex()
            rect = self.visualRect(index)
            self._draw_indicator(rect.bottom() + 1)
        elif drop_pos == QAbstractItemView.AboveItem:
            index = self.currentIndex()
            rect = self.visualRect(index)
            self._draw_indicator(rect.top())
        elif drop_pos == QAbstractItemView.OnViewport:
            pass

    def _draw_indicator(self, y: int):
        painter = QPainter(self.viewport())
        pen = QPen(self._drop_color, 3, Qt.SolidLine)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        w = self.viewport().width()
        painter.drawLine(8, y, w - 8, y)
        painter.setBrush(self._drop_color)
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(4, y - 4, 8, 8)
        painter.drawEllipse(w - 12, y - 4, 8, 8)
        painter.end()

    def wheelEvent(self, event):
        super().wheelEvent(event)
        if self.state() == QAbstractItemView.DraggingState:
            self.viewport().update()
