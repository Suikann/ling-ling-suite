# -*- coding: utf-8 -*-
"""
Google Drive 資料夾瀏覽器

階層式列出 Drive 資料夾讓使用者挑一個：最上層是我的雲端硬碟（它本身也能選），展開時才經譜庫服務在背景列出子資料夾
（CatalogService.subfolders），讀不到時頂端顯示錯誤提示列（ui/catalog_error_bar.py），下次展開再讀。
選別人分享的資料夾時（shared_with_me，例如舊譜批次登記選公演資料夾）多一個最上層的「與我共用」，展開時列出別人分享給
譜庫帳號的資料夾（CatalogService.shared_folders），再往下照常列子資料夾；下方另有貼上網址或 ID 的欄位，填了就用它。
共用雲端硬碟不列。譜庫設定選譜庫資料夾與舊譜批次登記共用這一個。

使用範例：
    from ui.drive_folder_browser import DriveFolderBrowser, extract_folder_id
    browser = DriveFolderBrowser(connect, sign_in, log, parent, shared_with_me=True, hint="要先分享給譜庫帳號")
    if browser.exec() == QDialog.Accepted and browser.selected_id:
        folder_id = browser.selected_id
    extract_folder_id("https://drive.google.com/drive/folders/abc")  # "abc"
"""
import re
from typing import Callable, List

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QLabel, QLineEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
)

from core.catalog_constants import DRIVE_ROOT_ALIAS
from core.catalog_errors import CatalogError, CatalogFailure
from core.catalog_models import DriveFile
from core.catalog_pages import LinkedText, drive_id_of
from core.locale import t
from services.activity_log import ActivityLog
from services.catalog_service import CatalogService
from ui.catalog_error_bar import CatalogErrorBar
from ui.catalog_tasks import CatalogTasks

# 樹狀結構每一項另外記的：資料夾 ID（「與我共用」與說明列為空字串）、子資料夾是否已經讀過、是不是「與我共用」
_FOLDER_ID_ROLE = Qt.UserRole
_LOADED_ROLE = Qt.UserRole + 1
_SHARED_ROLE = Qt.UserRole + 2


def extract_folder_id(text: str) -> str:
    """從網址或純 ID 中擷取資料夾 ID；我的雲端硬碟的網址為根資料夾的別名"""
    text = text.strip()
    folder_id = drive_id_of(LinkedText(text if "://" in text else f"https://{text}"))
    if folder_id:
        return folder_id
    if re.search(r'/drive/(u/\d+/)?my-drive\b', text):
        return DRIVE_ROOT_ALIAS
    return text


class DriveFolderBrowser(QDialog):
    """階層式 Google Drive 資料夾瀏覽器：子資料夾經譜庫服務在背景列出，讀不到時頂端顯示提示列"""

    def __init__(
        self, connect: Callable[[], CatalogService], sign_in: Callable[[], bool], log: ActivityLog, parent=None,
        shared_with_me: bool = False, hint: str = "",
    ):
        """
        Args:
            connect: 在背景執行緒建立譜庫服務的函式
            sign_in: 提示列「重新登入 Google」時呼叫，回傳是否登入成功
            log: 紀錄檔，讀不到時寫進去
            parent: 父元件
            shared_with_me: 多列「與我共用」與貼上網址或 ID 的欄位（選別人分享給譜庫帳號的資料夾）
            hint: 樹狀結構上方的說明；空字串時不顯示
        """
        super().__init__(parent)
        self.setWindowTitle(t("catalog.settings.pick_folder"))
        self.setMinimumSize(500, 450)
        self.selected_id = ""
        self._connect = connect
        self._tasks = CatalogTasks(self)
        layout = QVBoxLayout(self)
        self._error_bar = CatalogErrorBar(log=log)
        self._error_bar.connect_remedies(sign_in)
        layout.addWidget(self._error_bar)
        if hint:
            label = QLabel(hint)
            label.setWordWrap(True)
            layout.addWidget(label)
        self._tree = QTreeWidget()
        self._tree.setHeaderHidden(True)
        self._tree.itemExpanded.connect(self._on_expand)
        self._tree.itemDoubleClicked.connect(self._on_double_click)
        self._tree.currentItemChanged.connect(self._on_select)
        layout.addWidget(self._tree)
        self._selected_label = QLabel("")
        self._selected_label.setStyleSheet("color: #7c6ddf; padding: 4px;")
        layout.addWidget(self._selected_label)
        self._paste = None
        if shared_with_me:
            self._paste = QLineEdit()
            self._paste.setPlaceholderText(t("catalog.settings.paste_folder"))
            layout.addWidget(self._paste)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._load_my_drive()
        if shared_with_me:
            node = _folder_node(t("catalog.settings.shared_with_me"), "")
            node.setData(0, _SHARED_ROLE, True)
            self._tree.addTopLevelItem(node)

    def done(self, result: int):
        """關閉瀏覽器：放棄還在跑的背景讀取"""
        self._tasks.abandon_all()
        super().done(result)

    def _load_my_drive(self):
        """在背景取我的雲端硬碟（根資料夾真正的 ID），放在最上層並展開，它本身也能選；讀不到時顯示提示列"""
        def found(root: DriveFile):
            """讀到了：展開時列出子資料夾"""
            node = _folder_node(t("catalog.settings.my_drive"), root.id)
            self._tree.insertTopLevelItem(0, node)
            node.setExpanded(True)

        def failed(error: CatalogError):
            """讀不到"""
            self._error_bar.show_failure(
                t("catalog.error.cannot_read"), CatalogFailure.from_error(error, t("catalog.action.read")),
                self._load_my_drive,
            )
        self._error_bar.clear()
        self._tasks.run(lambda: self._connect().my_drive(), found, failed)

    def _load_children(self, parent_node: QTreeWidgetItem, list_folders: Callable[[CatalogService], List[DriveFile]]):
        """在背景以 list_folders 列出 parent_node 底下的資料夾並加入樹狀結構；讀不到時顯示提示列，下次展開時再讀"""
        def listed(folders: List[DriveFile]):
            """讀到了"""
            parent_node.takeChildren()
            for folder in folders:
                parent_node.addChild(_folder_node(folder.name, folder.id))
            if not folders:
                empty = QTreeWidgetItem([t("catalog.settings.no_folders")])
                empty.setFlags(Qt.NoItemFlags)
                parent_node.addChild(empty)

        def failed(error: CatalogError):
            """讀不到"""
            parent_node.setData(0, _LOADED_ROLE, False)
            self._error_bar.show_failure(
                t("catalog.error.cannot_read"), CatalogFailure.from_error(error, t("catalog.action.read")),
                lambda: self._load_children(parent_node, list_folders),
            )
        self._error_bar.clear()
        self._tasks.run(lambda: list_folders(self._connect()), listed, failed)

    def _on_expand(self, item):
        """展開時在背景載入底下的資料夾：「與我共用」列出別人分享的資料夾，其餘列出子資料夾"""
        if item.data(0, _LOADED_ROLE):
            return
        item.setData(0, _LOADED_ROLE, True)
        folder_id = item.data(0, _FOLDER_ID_ROLE) or ""
        if item.data(0, _SHARED_ROLE):
            self._load_children(item, lambda catalog: catalog.shared_folders())
        elif folder_id:
            self._load_children(item, lambda catalog: catalog.subfolders(folder_id))

    def _on_select(self, current, previous):
        """選取變更時更新顯示"""
        if current and current.data(0, _FOLDER_ID_ROLE):
            self._selected_label.setText(current.text(0))

    def _on_double_click(self, item, column):
        """雙擊選取資料夾"""
        folder_id = item.data(0, _FOLDER_ID_ROLE) or ""
        if folder_id:
            self.selected_id = folder_id
            self.accept()

    def _on_accept(self):
        """確認選取：貼上欄填了就用它，否則用樹狀結構選的資料夾"""
        pasted = self._paste.text().strip() if self._paste is not None else ""
        current = self._tree.currentItem()
        if pasted:
            self.selected_id = extract_folder_id(pasted)
        elif current:
            self.selected_id = current.data(0, _FOLDER_ID_ROLE) or ""
        self.accept()


def _folder_node(name: str, folder_id: str) -> QTreeWidgetItem:
    """資料夾瀏覽器裡一個還沒展開過的資料夾：底下先放「載入中」，展開時才列出子資料夾"""
    node = QTreeWidgetItem([name])
    node.setData(0, _FOLDER_ID_ROLE, folder_id)
    node.setData(0, _LOADED_ROLE, False)
    node.addChild(QTreeWidgetItem([t("catalog.loading")]))
    return node
