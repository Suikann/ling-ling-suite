# -*- coding: utf-8 -*-
"""
譜庫瀏覽器視窗

上半部是譜庫目錄的曲目清單（每首一列：顯示文字、作曲、編曲、編制、時長、難度、上次演出，空白的格子看得出空白），
工具列的搜尋框以曲名、作曲家、編曲者篩選；選到的曲目在下半部顯示頁籤（曲目資訊、編制與分譜、演出紀錄、樂章、版本管理）。
「樂譜」裡還沒登記的資料夾寫在清單上方的提示列，按「列出」展開成清單頂端的琥珀色列，可以標記為曲目、移入檔案；
工具列的「開啟譜庫目錄」在瀏覽器打開試算表，「新增資料夾」在「樂譜」裡建資料夾。清單與還沒登記的資料夾由譜庫服務的總覽一次讀出（overview），
編制的寫法與搜尋的比對在 core/catalog_list.py。
曲目資訊可以改編曲者與區別；改到跟另一首曲目分不出來（同名、作曲家與編曲者都相同）時區別欄標紅框、不送出。
曲目資訊的時長是整首的（各版本共用），寫成「分:秒」，看不懂時標紅框、不送出；有改才寫。
曲目寫成曲目的顯示文字（core/catalog_display.py 的 piece_text，同名時加上區別），版本寫成版本的顯示文字（edition_text）。
選到還沒登記的資料夾時，下方面板填曲名、作曲家、編曲者（分不出來時要填區別）與版本的出版社、年份後按「標記為曲目」，
沿用原本的資料夾；琥珀色列上的「標記為曲目」選到那個資料夾、游標移到曲名欄。
「版本管理」頁籤的「新增版本」開小對話框（ui/edition_fields.py 的 NewEditionDialog，跟連線對話框的新建版本是同一組欄位），
經譜庫服務的同一個新建操作建出版本與它的 Drive 資料夾；曲目有兩個以上版本時，儲存不能把版本名稱清空或改成同名，
名稱欄標紅框、不送出。
讀寫（曲目清單、作曲家、版本、資料夾與版本資料夾的檔，以及曲目、作曲家、版本、樂章、演出紀錄的增刪改、
建資料夾、搬檔與 Drive 重新命名，以及全社團聲部組對照的編輯）都經譜庫服務（services/catalog_service.py）在背景執行；
讀不到時頂端顯示錯誤提示列（ui/catalog_error_bar.py）並寫進紀錄檔，內容區寫「讀不到」，不顯示成空清單；
寫不進去時提示列以「寫不進譜庫」開頭，按「重試」以同一批資料重送（新增的列不會重複）。
版本頁的「下載…」勾選幾份檔或整個版本，下載到自選的資料夾（ui/catalog_download_dialog.py 挑選，
services/download_service.py 下載並核對 MD5）：在背景執行，狀態列顯示進度與取消，一次一件，下載到一半失敗時
提示列寫出已完成幾份、按「重試」補齊。
版本頁的「存入紀錄…」列出動到這個版本的每次存入與撤銷存入（ui/deposit_revert_dialog.py），選一次存入按「撤銷存入…」，
在等待中讀出撤銷的預覽、開預覽對話框；按「撤銷存入」後交給主視窗（DepositReverter）在背景撤銷、鎖住專案，
結束時中途失敗的在這個視窗頂端的提示列寫出已撤掉幾份、按「重試」再開一次預覽，沒撤銷的群組列出原因，版本頁重新讀取。
工具列的「發譜紀錄」（有 HuaXia 登入服務時）在下方面板列出每次發譜、撤回、收回與不收回（ui/publish_retract_dialog.py），
選一次發譜按「撤回…」：沒登入 HuaXia 時先登入，在等待中讀出撤回的預覽（services/retract_service.py）、開預覽對話框，
按「撤回」後在等待中撤回、寫一列「撤回」，寫出結果並重新讀取列表。按「收回…」同樣先登入，在等待中讀出收回的預覽
（services/recall_service.py）、開收回對話框（ui/publish_recall_dialog.py），按「收回」或「勾選的不收回」後在等待中
收回或寫「不收回」，寫出結果並重新讀取列表。
工具列的「舊譜批次登記…」選一個公演資料夾，確認對照表後複製進譜庫並登記（ui/bulk_register_dialog.py）。
工具列的「整理譜庫…」列出舊資料夾整理前後的對照，確認後才搬移、改名、登記或移到「雜項」（ui/catalog_reorganize_dialog.py）。
工具列的「聲部組對照」在下方面板開聲部組對照的編輯器（ui/section_map_editor.py），按儲存才寫入，
寫入走存檔寫回的同一套比對，被別人改過時開衝突畫面（ui/catalog_conflict_dialog.py）選邊。
收進了人在譜庫目錄上改的、改到正在顯示的曲目時重新讀取它，只換有變的頁籤，打了還沒儲存的字留著（ui/form_fields.py）。
讀到總覽（連上譜庫）後另在背景讀社團設定，把啟用的發譜平台記在偏好設定（services/club_settings_service.py），
讀完由社團設定服務通知主視窗；這一項讀不到時沿用記住的結果，不顯示提示列。
"""
import functools
import threading
from typing import Any, Callable, Dict, List, Mapping, Optional, Protocol, Sequence, Tuple
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QSplitter, QStackedWidget,
    QTreeWidget, QTreeWidgetItem, QLabel, QLineEdit, QPushButton,
    QToolBar, QStatusBar, QMessageBox, QComboBox, QFormLayout,
    QGroupBox, QTabWidget, QTableWidget, QTableWidgetItem,
    QTextEdit, QDialog, QDialogButtonBox, QFileDialog, QInputDialog,
    QListWidget, QAbstractItemView, QHeaderView, QFrame, QScrollArea,
)
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor
from core.constants import (
    CATALOG_ROOT_FOLDER_ID_KEY, CATALOG_SPREADSHEET_ID_KEY, DEFAULT_ORCHESTRA_TYPE, INVALID_FIELD_STYLE,
    INVALID_TEXT_STYLE, MUTED_TEXT_COLOR, WARNING_COLORS, OrchestraType,
)
from core.locale import t
from core.catalog_constants import (
    PerformanceStatus, SHEET_COMPOSERS, SHEET_MOVEMENTS, SHEET_PERFORMANCES, SHEET_PIECES,
)
from core.catalog_decisions import Picked, UndecidedChange
from core.catalog_display import (
    composer_label, composer_named, edition_names, edition_text, indistinct_piece, piece_text,
)
from core.catalog_download import DownloadItem, folder_items
from core.catalog_errors import CatalogError, CatalogFailure
from core.catalog_list import instrumentation_by_section, instrumentation_text, listing_matches
from core.catalog_models import (
    CatalogOverview, Composer, DepositLogEntry, DriveFile, FolderPdf, OpenedCatalog, Piece, Edition, PieceDetail,
    PieceListing,
)
from core.deposit_revert import Deposit, RevertChoice, RevertPreview, deposits
from core.models import format_duration, parse_duration
from core.publish_log import PublishAction, PublishLogEntry, publish_entries
from core.catalog_numbering import require_numbered
from core.catalog_performances import stored_performance_date
from core.catalog_sync import Decision, SyncField, SyncItem, SyncOutcome
from core.catalog_take_in_report import TakeInReport
from core.voice_suggestions import VoiceCandidates
from services.activity_log import ActivityLog
from services.catalog_folder_service import PendingRootFolder
from services.catalog_service import (
    CatalogService, FolderRenames, PendingEdition, PendingEditionFolder, PendingPlace, PendingRows,
)
from services.club_settings_service import ClubSettingsService
from services.deposit_revert_service import RevertOutcome
from services.download_service import DownloadOutcome, DownloadService
from services.external_opener import ExternalOpener
from services.google_auth_service import GoogleAuthService
from services.huaxia_auth_service import HuaXiaAuthService
from services.recall_reminder import RecallReminder
from services.recall_service import RecallResult, RecallService
from services.retract_service import RetractResult, RetractService
from services.google_catalog import open_google_catalog
from services.preferences_service import PreferencesService
from ui.catalog_error_bar import CatalogErrorBar
from ui.background_task import BackgroundTask, TaskSlot, TaskTexts
from ui.catalog_tasks import CatalogTasks, catalog_work, wait_for_catalog
from ui.decide_bar import DecideBar
from ui.edition_fields import EditionFieldsWidget, NewEditionDialog
from ui.edition_page import EditionPagePanel
from ui.form_fields import Focus, FormFields
from ui.huaxia_prompts import ensure_signed_in, not_officer_text
from ui.section_map_editor import SectionMapEditor
from ui.take_in_bar import TakeInBar, log_failures
from ui.widgets import not_downloaded_text, open_spreadsheet


# 曲目清單的欄（字串鍵），依顯示的順序
_LIST_COLUMNS = (
    "catalog.list.title", "catalog.list.composer", "catalog.list.arranger", "catalog.list.instrumentation",
    "catalog.list.duration", "catalog.list.difficulty", "catalog.list.last_performed",
)
# 還沒登記的資料夾：提示列的底色與文字（琥珀色）
_UNREGISTERED_FG, _UNREGISTERED_BG = WARNING_COLORS
# 上方清單與下方面板一開始的高度比例是 3：2，一份的像素
_SPLIT_UNIT = 120


def _cell(text: str, color: str = "", bold: bool = False, dim: bool = False, tip: str = "") -> QTableWidgetItem:
    """曲目清單的一格（不能編輯）：color 是文字顏色，dim 為沒有值的灰字，tip 是滑鼠停留時的說明"""
    item = QTableWidgetItem(text)
    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
    if dim or color:
        item.setForeground(QColor(color or MUTED_TEXT_COLOR))
    if bold:
        font = item.font()
        font.setBold(True)
        item.setFont(font)
    if tip:
        item.setToolTip(tip)
    return item


def _edited(original: object, values: Mapping[str, str]) -> Dict[str, str]:
    """跟讀到的不同的欄位：沒改的不送，讀取之後別人改過、或剛從譜庫目錄收進的值才不會被舊的值蓋掉

    Args:
        original: 讀到的曲目、版本或演出
        values: 畫面上的每個欄位（去掉前後空白）
    """
    return {name: value for name, value in values.items() if value != getattr(original, name).strip()}


class DepositReverter(Protocol):
    """撤銷存入的一方（主視窗）：以開著的專案讀預覽，鎖住專案在背景執行撤銷，結束時把指紋交回專案"""

    def revert_reader(self, deposit_id: str, paths: Sequence[str]) -> Callable[[CatalogService], RevertPreview]:
        """主執行緒記下開著的專案（群組、本機已清除的檔、樂團類型），交回在背景以譜庫服務讀預覽的函式"""

    def revert_deposit(
        self, preview: RevertPreview, choices: Sequence[RevertChoice], done: Callable[[RevertOutcome], None],
    ) -> bool:
        """在背景撤銷選了的群組，結束時以結果呼叫 done；已有背景工作在跑時不做，回傳 False"""


class CatalogWindow(QMainWindow):
    """譜庫管理主視窗"""

    # 譜庫服務在背景執行緒通知收進了什麼（TakeInReport）：經這個訊號轉回主執行緒才顯示
    _taken_in = Signal(object)
    # 判斷不了的改動現在有哪些（UndecidedChange 的序列）：主視窗的提示列跟著更新
    undecided_listed = Signal(object)

    def __init__(
        self, auth_service: GoogleAuthService,
        preferences: PreferencesService, parent=None,
        catalog_factory: Optional[Callable[[], CatalogService]] = None,
        log: Optional[ActivityLog] = None,
        huaxia_auth: Optional[HuaXiaAuthService] = None,
        voice_candidates: Optional[VoiceCandidates] = None,
        reverter: Optional[DepositReverter] = None,
        downloads: Optional[DownloadService] = None,
        orchestra_type: OrchestraType = DEFAULT_ORCHESTRA_TYPE,
        club_settings: Optional[ClubSettingsService] = None, opener: Optional[ExternalOpener] = None,
    ):
        """
        Args:
            auth_service: Google 登入服務
            preferences: 偏好設定（譜庫目錄 ID、根資料夾 ID；連上譜庫時記下社團設定的發譜平台）
            parent: 父元件
            catalog_factory: 在背景執行緒建立譜庫服務的函式，拿不到時丟出 CatalogError；
                省略時以登入服務的憑證接 Google（測試傳入接假 Google 的）
            log: 紀錄檔，讀寫失敗時寫進去；省略時以使用者資料目錄下的紀錄檔資料夾建立
            huaxia_auth: HuaXia 登入服務，交給譜庫設定的 HuaXia 登入區，也用在撤回與收回；省略時譜庫設定沒有 HuaXia 登入區，
                工具列沒有「發譜紀錄」
            voice_candidates: 聲部名稱自動完成的候選來源，讀到譜庫總覽時記下用過的聲部名稱；省略時不記
            reverter: 撤銷存入在背景執行的一方（主視窗）；省略時版本頁沒有「存入紀錄…」
            downloads: 下載服務（主視窗那一份）；省略時版本頁沒有「下載…」
            orchestra_type: 開著的專案的樂團類型：版本頁與聲部組對照一開始顯示這一套，可以切換
            club_settings: 社團設定服務（全程式一份，主視窗訂閱它的通知），也交給譜庫設定；省略時以偏好設定與紀錄檔建立
            opener: 以瀏覽器開啟譜庫目錄；省略時依目前的平台建立
        """
        super().__init__(parent)
        self._auth = auth_service
        self._huaxia_auth = huaxia_auth
        self._voice_candidates = voice_candidates
        self._prefs = preferences
        self._catalog_factory = catalog_factory or self._open_google_catalog
        self._catalog: Optional[CatalogService] = None
        self._catalog_lock = threading.Lock()
        self._log = log or ActivityLog()
        self._club_settings = club_settings or ClubSettingsService(preferences, self._log)
        # 讀到發譜紀錄、撤回與收回寫完時更新收回提醒的摘要
        self._reminder = RecallReminder(preferences, self._log)
        self._retracter = RetractService(huaxia_auth, self._log, self._reminder) if huaxia_auth is not None else None
        self._recaller = (
            RecallService(huaxia_auth, self._log, reminder=self._reminder) if huaxia_auth is not None else None
        )
        self._opener = opener or ExternalOpener()
        self._downloads = downloads
        self._reverter = reverter
        self._orchestra_type = orchestra_type
        self._pieces: List[Piece] = []
        # 曲目清單：每首曲目一列、「樂譜」裡還沒登記的資料夾、清單現在的列，與選著的那列的鍵（重新填清單時維持選著）
        self._listings: List[PieceListing] = []
        self._unregistered: List[DriveFile] = []
        self._rows: List[Tuple[str, Any]] = []
        self._selected_key: Optional[Tuple[str, str]] = None
        self._show_unregistered = False
        self._current_detail: Optional[PieceDetail] = None
        # 選到還沒登記的資料夾時，下方面板裡標記為曲目的欄位
        self._tag_form: Optional[_TagFolderForm] = None
        self._composers: List[Composer] = []
        self._tasks = CatalogTasks(self)
        # 讀社團設定另用一組：它不顯示載入中，也不讓其他讀取以為還有東西在跑
        self._club_tasks = CatalogTasks(self)
        # 收進了還沒反映在曲目清單上的（寫入時順便收進的；打開時收進的接著就讀清單）
        self._list_behind = False
        # 正在顯示的曲目的頁籤與每個頁籤裡人填的欄位（重新讀取時留著還沒儲存的字）；沒有顯示曲目時為 None 與空的
        self._tabs: Optional[QTabWidget] = None
        self._forms: List[FormFields] = []
        # 詳細面板每換一次內容就加一：背景讀取交回時內容已經換掉的，就不再填回
        self._detail_version = 0
        self.setWindowTitle(t("catalog.title"))
        self.resize(1200, 750)
        self._build_ui()
        # 一般下載（一次一件）：進度寫在狀態列，取消鈕在狀態列右邊
        self._downloading = TaskSlot(self, self._status_bar.showMessage, self._show_download_state)
        QTimer.singleShot(100, self._refresh_all)

    def closeEvent(self, event):
        """關閉視窗：下載進行中先問要不要取消（不取消就不關）；放棄還在跑的背景讀取，之後它們不再碰這個視窗"""
        if not self._downloading.confirm_close():
            event.ignore()
            return
        self._tasks.abandon_all()
        self._club_tasks.abandon_all()
        super().closeEvent(event)

    # --- 經譜庫服務的背景讀寫 ---

    def _open_google_catalog(self) -> CatalogService:
        """以登入服務的憑證接 Google（背景執行緒呼叫）"""
        return open_google_catalog(
            self._auth, self._prefs.get(CATALOG_SPREADSHEET_ID_KEY) or "", self._prefs.get(CATALOG_ROOT_FOLDER_ID_KEY) or "",
        )

    def _connected(self) -> CatalogService:
        """譜庫服務，第一次用到時才建立（背景執行緒呼叫，同時有幾件讀取也只建一次；拿不到時丟出 CatalogError）"""
        with self._catalog_lock:
            if self._catalog is None:
                self._catalog = self._catalog_factory()
                self._catalog.watch_take_in(self._taken_in.emit)
            return self._catalog

    def _read(
        self, read: Callable[[CatalogService], object], done: Callable[[object], None],
        unreadable: Callable[[], None], retry: Callable[[], None], piece_title: str = "",
    ):
        """在背景經譜庫服務讀取，完成時在主執行緒呼叫 done；失敗時呼叫 unreadable、顯示提示列並寫進紀錄檔

        Args:
            read: 以譜庫服務讀取的函式（背景執行緒呼叫）
            done: 讀到時以結果呼叫
            unreadable: 讀不到時呼叫，在內容區寫「讀不到」
            retry: 提示列按「重試」時呼叫
            piece_title: 讀的是哪首曲目，記進詳細資料與紀錄檔；不是讀某首曲目時為空字串
        """
        self.setCursor(QCursor(Qt.WaitCursor))
        self._status_bar.showMessage(t("catalog.loading"))

        def finished(result):
            """讀到了"""
            self._settle_loading()
            done(result)

        def failed(error: CatalogError):
            """讀不到：內容區寫讀不到，頂端顯示提示列"""
            self._settle_loading()
            unreadable()
            self._error_bar.show_failure(
                t("catalog.error.cannot_read"),
                CatalogFailure.from_error(error, t("catalog.action.read"), piece_title=piece_title), retry,
            )
        self._tasks.run(lambda: read(self._connected()), finished, failed)

    def _write(
        self, action: str, write: Callable[[CatalogService], object], done: Callable[[object], None],
        piece_title: str = "", file_name: Callable[[], str] = lambda: "",
    ):
        """在背景經譜庫服務寫入，完成時在主執行緒呼叫 done；失敗時顯示「寫不進譜庫」提示列並寫進紀錄檔

        按「重試」時以同一個 write 再寫一次，所以 write 要能重送：新增列用 _adding 或 _adding_prepared 準備，批次的搬檔、改名從失敗的那份接著做。

        Args:
            action: 寫入的動作（介面上的名稱），記進詳細資料與紀錄檔
            write: 以譜庫服務寫入的函式（背景執行緒呼叫）
            done: 寫好時以結果呼叫
            piece_title: 寫的是哪首曲目，記進詳細資料與紀錄檔
            file_name: 失敗時正在處理的檔名（失敗時才呼叫）
        """
        self.setCursor(QCursor(Qt.WaitCursor))
        self._status_bar.showMessage(t("catalog.saving"))

        def finished(result):
            """寫好了"""
            self._settle_loading()
            self._error_bar.clear()
            done(result)
            self._catch_up()

        def failed(error: CatalogError):
            """寫不進去：頂端顯示提示列"""
            self._settle_loading()
            self._error_bar.show_failure(
                t("catalog.error.cannot_write"),
                CatalogFailure.from_error(error, action, file_name=file_name(), piece_title=piece_title),
                lambda: self._write(action, write, done, piece_title, file_name),
            )
        self._tasks.run(lambda: write(self._connected()), finished, failed)

    @staticmethod
    def _adding(sheet: str, records: Sequence[Mapping[str, str]]) -> Callable[[CatalogService], List[str]]:
        """新增列的寫入：第一次送出時準備好這批列，重試時以同一批重送，不重複新增

        Args:
            sheet: 工作表名稱
            records: 每一列的欄位值，不含 id

        Returns:
            以譜庫服務新增、回傳各列 ID 的函式
        """
        return CatalogWindow._adding_prepared(lambda catalog: catalog.new_rows(sheet, records))

    @staticmethod
    def _adding_prepared(prepare: Callable[[CatalogService], PendingRows]) -> Callable[[CatalogService], List[str]]:
        """新增列的寫入：第一次送出時在背景以 prepare 準備這批列，重試時以同一批重送，不重複新增

        Args:
            prepare: 以譜庫服務準備這批列的函式（例如寫入前一刻才算編號的 new_movement）

        Returns:
            以譜庫服務新增、回傳各列 ID 的函式
        """
        pending: List[PendingRows] = []

        def add(catalog: CatalogService) -> List[str]:
            """送出這批列"""
            if not pending:
                pending.append(prepare(catalog))
            return catalog.add_rows(pending[0])
        return add

    def _settle_loading(self):
        """沒有背景讀寫在跑時恢復游標、清掉狀態列的載入中"""
        if not self._tasks.busy:
            self.unsetCursor()
            self._status_bar.clearMessage()

    def _sign_in_again(self) -> bool:
        """提示列的「重新登入 Google」：登入成功就在下次讀寫時以新的憑證重新連上譜庫

        Returns:
            是否登入成功
        """
        from ui.catalog_settings_dialog import sign_in_google
        if not sign_in_google(self, self._auth):
            return False
        self._forget_connection()
        return True

    def _open_settings(self) -> bool:
        """提示列的「開啟譜庫設定」：存了設定就在下次讀寫時重新連上譜庫

        Returns:
            是否存了設定
        """
        from ui.catalog_settings_dialog import CatalogSettingsDialog
        dialog = CatalogSettingsDialog(
            self._auth, self._prefs, self, log=self._log, huaxia_auth=self._huaxia_auth, club_settings=self._club_settings,
        )
        if dialog.exec() != QDialog.Accepted:
            return False
        self._forget_connection()
        return True

    def _reload(self):
        """提示列的「重新讀取」：重新讀取曲目清單與正在顯示的曲目（要改的紀錄已經不在譜庫時）"""
        detail, version = self._current_detail, self._detail_version

        def reread():
            """清單讀好（編號也補好）才讀曲目，讀到的才是補好之後的；這期間換了別的內容就不讀"""
            if detail is not None and version == self._detail_version:
                self._show_piece_detail(detail.piece.id)
        self._refresh_all(reread)

    def _forget_connection(self):
        """登入或設定改了：下次讀寫時重新建立譜庫服務"""
        with self._catalog_lock:
            self._catalog = None

    def _build_ui(self):
        """排出工具列（開啟譜庫目錄、新增資料夾、重新整理、聲部組對照、舊譜批次登記、發譜紀錄、搜尋）、錯誤提示列、還沒登記的資料夾的提示列、
        上方的曲目清單與下方的詳細面板、狀態列"""
        self._toolbar = QToolBar()
        self._toolbar.setMovable(False)
        self.addToolBar(self._toolbar)
        spreadsheet_btn = QPushButton(t("catalog.toolbar.open_spreadsheet"))
        spreadsheet_btn.clicked.connect(self._open_spreadsheet)
        self._toolbar.addWidget(spreadsheet_btn)
        new_folder_btn = QPushButton(t("catalog.toolbar.new_folder"))
        new_folder_btn.clicked.connect(self._create_subfolder)
        self._toolbar.addWidget(new_folder_btn)
        self._toolbar.addSeparator()
        refresh_btn = QPushButton(t("catalog.toolbar.refresh"))
        refresh_btn.clicked.connect(self._refresh)
        self._toolbar.addWidget(refresh_btn)
        section_map_btn = QPushButton(t("catalog.sections.title"))
        section_map_btn.clicked.connect(lambda: self._show_section_map(self._orchestra_type))
        self._toolbar.addWidget(section_map_btn)
        bulk_register_btn = QPushButton(t("bulk.button"))
        bulk_register_btn.clicked.connect(self._register_old_scores)
        self._toolbar.addWidget(bulk_register_btn)
        reorganize_btn = QPushButton(t("reorganize.button"))
        reorganize_btn.clicked.connect(self._reorganize)
        self._toolbar.addWidget(reorganize_btn)
        if self._retracter is not None:
            publish_log_btn = QPushButton(t("publish_log.button"))
            publish_log_btn.clicked.connect(self._show_publish_log)
            self._toolbar.addWidget(publish_log_btn)
        self._toolbar.addSeparator()
        self._search_entry = QLineEdit()
        self._search_entry.setPlaceholderText(t("catalog.toolbar.search"))
        self._search_entry.setFixedWidth(320)
        self._search_entry.setClearButtonEnabled(True)
        self._search_entry.textChanged.connect(self._fill_list)
        self._toolbar.addWidget(self._search_entry)
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(4, 4, 4, 4)
        self._error_bar = CatalogErrorBar(log=self._log)
        self._error_bar.connect_remedies(self._sign_in_again, self._open_settings, self._reload)
        layout.addWidget(self._error_bar)
        self._take_in_bar = TakeInBar(self._open_spreadsheet)
        self._taken_in.connect(self._show_taken_in)
        layout.addWidget(self._take_in_bar)
        self._decide_bar = DecideBar(self._settle)
        layout.addWidget(self._decide_bar)
        layout.addWidget(self._build_unregistered_bar())
        splitter = QSplitter(Qt.Vertical)
        self._list = QTableWidget(0, len(_LIST_COLUMNS))
        self._list.setObjectName("pieceList")
        self._list.setHorizontalHeaderLabels([t(key) for key in _LIST_COLUMNS])
        self._list.verticalHeader().setVisible(False)
        self._list.setSelectionBehavior(QAbstractItemView.SelectRows)
        self._list.setSelectionMode(QAbstractItemView.SingleSelection)
        self._list.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._list.setWordWrap(False)
        self._list.setTextElideMode(Qt.ElideRight)
        header = self._list.horizontalHeader()
        for column in range(len(_LIST_COLUMNS)):
            header.setSectionResizeMode(column, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(_LIST_COLUMNS.index("catalog.list.instrumentation"), QHeaderView.Stretch)
        self._list.currentCellChanged.connect(lambda row, *_: self._on_list_select(row))
        self._list_pane = QStackedWidget()
        self._list_pane.addWidget(self._list)
        self._list_pane.addWidget(self._unreadable_label())
        splitter.addWidget(self._list_pane)
        self._detail_area = QWidget()
        self._detail_layout = QVBoxLayout(self._detail_area)
        self._detail_layout.setContentsMargins(4, 4, 4, 4)
        self._detail_placeholder = QLabel(t("catalog.drive.select_hint"))
        self._detail_placeholder.setAlignment(Qt.AlignCenter)
        self._detail_placeholder.setStyleSheet("color: gray; font-size: 14px;")
        self._detail_layout.addWidget(self._detail_placeholder)
        # 下方面板放在捲動區裡：曲目的頁籤比面板高時捲動，不把上方的清單擠小
        detail_scroll = QScrollArea()
        detail_scroll.setWidgetResizable(True)
        detail_scroll.setFrameShape(QFrame.NoFrame)
        detail_scroll.setWidget(self._detail_area)
        splitter.addWidget(detail_scroll)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([3 * _SPLIT_UNIT, 2 * _SPLIT_UNIT])
        layout.addWidget(splitter, stretch=1)
        self._status_bar = QStatusBar()
        self.setStatusBar(self._status_bar)
        # 曲目數與還沒登記的資料夾數：一般的狀態列元件，載入中等暫時的訊息蓋過它，訊息清掉後又出現
        self._stats_label = QLabel()
        self._status_bar.addWidget(self._stats_label)
        self._download_cancel_btn = QPushButton(t("download.cancel"))
        self._download_cancel_btn.clicked.connect(lambda: self._downloading.cancel())
        self._download_cancel_btn.setVisible(False)
        self._status_bar.addPermanentWidget(self._download_cancel_btn)

    def _open_spreadsheet(self):
        """工具列的「開啟譜庫目錄」：以瀏覽器開啟現在設定的那份試算表，第一頁是曲目總覽；開不了時提示"""
        open_spreadsheet(self, self._opener, self._prefs.get(CATALOG_SPREADSHEET_ID_KEY) or "")

    def _show_taken_in(self, report: TakeInReport):
        """收進了人在譜庫目錄上改的：頂端提示列寫出來；下方顯示的曲目改了或多了版本時重新讀取，欄位裡才不是舊的值；
        曲目清單在這次寫入做完之後才重新讀取（_catch_up）"""
        log_failures(report, self._log)
        self._take_in_bar.show_report(report)
        changed = {item.spot.piece_id for item in (*report.taken, *report.added)} | {cell.moved_to for cell in report.taken} - {""}
        self._list_behind = self._list_behind or bool(changed)
        if self._tabs is not None and self._current_detail.piece.id in changed:
            self._reread_piece()

    def _settle(self, decisions: List[Picked]):
        """判斷不了的改動選好了：照著寫進譜庫，再重新讀取；失敗時按「重試」以同樣的選擇再送一次"""
        def settled(report: TakeInReport):
            """寫好了：提示列寫剩下幾處；下方顯示的曲目也可能改了或移除了"""
            self._list_undecided(report.undecided, report.relisted)
            self._refresh_all(lambda: self._reread_piece() if self._tabs is not None else None)
        self._write(t("decide.action"), lambda catalog: catalog.settle(decisions), settled)

    def _list_undecided(self, changes: Optional[Sequence[UndecidedChange]], relisted: int = 0):
        """判斷不了的改動寫在頂端的提示列，並告訴主視窗；參數同 DecideBar.show_changes"""
        self._decide_bar.show_changes(changes, relisted)
        if changes is not None:
            self.undecided_listed.emit(changes)

    def _catch_up(self):
        """寫入順便收進了、之後沒有重新讀取曲目清單時，在這裡讀：新的曲目與改過的名稱才看得到

        提示列正說明著失敗時先不讀（讀好會收起它），等下次寫入或重新讀取。
        """
        if self._list_behind and self._error_bar.isHidden():
            self._refresh_all()

    def _register_old_scores(self):
        """工具列的「舊譜批次登記…」：選公演資料夾、確認對照表後複製進譜庫並登記（ui/bulk_register_dialog.py），做完重新讀取"""
        from ui.bulk_register_dialog import register_old_scores
        register_old_scores(
            self, self._error_bar, self._connected, self._prefs.get(CATALOG_ROOT_FOLDER_ID_KEY) or "", self._refresh_all,
            self._sign_in_again, self._log,
        )

    def _reorganize(self):
        """工具列的「整理譜庫…」：讀計畫、確認對照表後搬移與改名（ui/catalog_reorganize_dialog.py），做完重新讀取"""
        from ui.catalog_reorganize_dialog import reorganize_catalog
        reorganize_catalog(
            self, self._error_bar, self._connected, self._prefs.get(CATALOG_ROOT_FOLDER_ID_KEY) or "", self._refresh_all,
        )

    def _build_unregistered_bar(self) -> QFrame:
        """曲目清單上方的提示列：「樂譜」裡有幾個資料夾還沒登記，按「列出」展開成清單頂端的琥珀色列（沒有時藏起）"""
        self._unregistered_bar = QFrame()
        self._unregistered_bar.setObjectName("unregisteredBar")
        self._unregistered_bar.setStyleSheet(
            f"QFrame#unregisteredBar {{ background: {_UNREGISTERED_BG}; border-radius: 5px; }}",
        )
        bar_layout = QHBoxLayout(self._unregistered_bar)
        bar_layout.setContentsMargins(10, 6, 10, 6)
        self._unregistered_text = QLabel()
        self._unregistered_text.setWordWrap(True)
        self._unregistered_text.setStyleSheet(f"color: {_UNREGISTERED_FG};")
        bar_layout.addWidget(self._unregistered_text, stretch=1)
        self._unregistered_toggle = QPushButton(t("catalog.list.show_unregistered"))
        self._unregistered_toggle.clicked.connect(self._toggle_unregistered)
        bar_layout.addWidget(self._unregistered_toggle)
        self._unregistered_bar.hide()
        return self._unregistered_bar

    @staticmethod
    def _unreadable_label() -> QLabel:
        """內容區的「讀不到」（灰字置中）"""
        label = QLabel(t("catalog.error.unreadable"))
        label.setAlignment(Qt.AlignCenter)
        label.setStyleSheet("color: gray; font-size: 14px;")
        return label

    def _refresh(self):
        """工具列的「重新整理」：重新讀取，說過之後再說的改動也再列出"""
        self._decide_bar.remind()
        self._refresh_all()

    def _refresh_all(self, then: Callable[[], None] = lambda: None):
        """經譜庫服務重新讀取曲目清單、作曲家與「樂譜」裡還沒登記的資料夾；用過的聲部名稱記進自動完成的候選來源

        讀取之前先補上手動加的列的編號與還沒有的、給人看的頁，並收進人在給人看的頁上改的（CatalogService.open_with）；
        寫不進去時清單照樣顯示，頂端提示列說明。

        Args:
            then: 讀到、填好之後呼叫（例如再顯示收起的提示列）
        """
        root_id = self._prefs.get(CATALOG_ROOT_FOLDER_ID_KEY) or ""
        self._list_behind = False

        def on_done(opened: OpenedCatalog[CatalogOverview]):
            """讀到了：填進曲目清單，收起提示列（編號補不進去時說明）"""
            overview = opened.value
            self._list_behind = False
            self._error_bar.clear()
            self._error_bar.show_unfilled(opened, self._refresh_all)
            self._list_undecided(opened.undecided)
            self._list_pane.setCurrentIndex(0)
            self._pieces = overview.pieces
            self._composers = overview.composers
            self._listings = overview.listings
            self._unregistered = overview.unregistered
            if self._voice_candidates is not None:
                self._voice_candidates.remember_catalog(overview.voice_names)
            self._unregistered_text.setText(t("catalog.list.unregistered", count=len(self._unregistered)))
            self._unregistered_bar.setVisible(bool(self._unregistered))
            self._fill_list()
            self._remember_club_settings()
            then()

        def unreadable():
            """讀不到：曲目清單換成「讀不到」"""
            self._listings, self._unregistered = [], []
            self._fill_list()
            self._unregistered_bar.hide()
            self._list_pane.setCurrentIndex(1)

        self._read(
            lambda catalog: catalog.open_with(lambda: catalog.overview(root_id, self._orchestra_type)), on_done, unreadable,
            lambda: self._refresh_all(),
        )

    def _remember_club_settings(self):
        """連上譜庫後在背景讀社團設定並記住；讀不到時沿用記住的結果、寫進紀錄檔，不另外顯示提示列（按下發譜時才說明原因）"""
        if self._club_tasks.busy:
            return
        # refresh 不丟出例外：讀不到時自己寫進紀錄檔，交回時沒有要顯示的
        self._club_tasks.run(lambda: self._club_settings.refresh(self._connected), lambda _: None, lambda _: None)

    # --- 曲目清單 ---

    def _toggle_unregistered(self):
        """提示列的「列出」「收起」：還沒登記的資料夾展開成清單頂端的列，或收起"""
        self._show_unregistered = not self._show_unregistered
        self._unregistered_toggle.setText(
            t("catalog.list.hide_unregistered" if self._show_unregistered else "catalog.list.show_unregistered"),
        )
        self._fill_list()

    def _fill_list(self, _text: str = ""):
        """依搜尋框重新填曲目清單：展開時還沒登記的資料夾排在頂端，接著符合搜尋的曲目；選著的那列還在就維持選著"""
        query = self._search_entry.text()
        folders = [
            folder for folder in self._unregistered
            if self._show_unregistered and query.strip().casefold() in folder.name.casefold()
        ]
        listings = [listing for listing in self._listings if listing_matches(listing, query)]
        self._rows = [("folder", folder) for folder in folders] + [("piece", listing) for listing in listings]
        self._list.blockSignals(True)
        self._list.clearContents()
        self._list.setRowCount(len(self._rows))
        for row, (kind, entry) in enumerate(self._rows):
            if kind == "folder":
                self._fill_folder_row(row, entry)
            else:
                self._fill_piece_row(row, entry)
        selected = next((row for row, key in enumerate(self._row_keys()) if key == self._selected_key), -1)
        if selected >= 0:
            self._list.setCurrentCell(selected, 0)
        else:
            self._list.setCurrentCell(-1, -1)
        self._list.blockSignals(False)
        self._stats_label.setText(t(
            "catalog.list.stats", shown=len(listings), total=len(self._listings), folders=len(self._unregistered),
        ))

    def _row_keys(self) -> List[Tuple[str, str]]:
        """清單每一列認得出的鍵：（"piece", 曲目 ID）或（"folder", 資料夾 ID）"""
        return [
            (kind, entry.id if kind == "folder" else entry.piece.id) for kind, entry in self._rows
        ]

    def _fill_folder_row(self, row: int, folder: DriveFile):
        """清單頂端還沒登記的資料夾那一列：琥珀色的名稱、「還沒登記」與「標記為曲目」按鈕"""
        self._list.setItem(row, 0, _cell(folder.name, color=_UNREGISTERED_FG, bold=True))
        self._list.setItem(row, 1, _cell(t("catalog.list.not_registered"), color=_UNREGISTERED_FG))
        tag_btn = QPushButton(t("catalog.drive.tag_as_piece"))
        tag_btn.clicked.connect(lambda _=False, f=folder: self._start_tagging(f.id))
        self._list.setCellWidget(row, 2, tag_btn)

    def _fill_piece_row(self, row: int, listing: PieceListing):
        """清單裡一首曲目的一列：顯示文字、作曲、編曲（沒有時「—」）、編制（滑鼠停留時依聲部組分行）、時長與難度
        （沒填時「（空白）」）、上次演出（沒有時「—」）"""
        piece = listing.piece
        duration = format_duration(listing.duration_seconds)
        cells = [
            _cell(listing.text, bold=True),
            _cell(listing.composer),
            _cell(piece.arranger.strip() or t("catalog.list.none"), dim=not piece.arranger.strip()),
            _cell(instrumentation_text(listing), tip=instrumentation_by_section(listing)),
            _cell(duration or t("catalog.list.blank"), dim=not duration),
            _cell(piece.difficulty_level.strip() or t("catalog.list.blank"), dim=not piece.difficulty_level.strip()),
            _cell(listing.last_performed or t("catalog.list.none"), dim=not listing.last_performed),
        ]
        for column, item in enumerate(cells):
            self._list.setItem(row, column, item)

    def _start_tagging(self, folder_id: str):
        """琥珀色列上的「標記為曲目」：選到那個資料夾（下方面板顯示標記的欄位），游標移到曲名欄"""
        row = self._row_keys().index(("folder", folder_id))
        if self._list.currentRow() != row:
            self._list.setCurrentCell(row, 0)
        if self._tag_form is not None:
            self._tag_form.focus_title()

    def _on_list_select(self, row: int):
        """選到清單的一列：曲目顯示它的頁籤，還沒登記的資料夾顯示標記與移入檔案的操作"""
        if not 0 <= row < len(self._rows):
            return
        kind, entry = self._rows[row]
        self._selected_key = self._row_keys()[row]
        if kind == "folder":
            self._show_folder_detail(entry.id, entry.name)
        else:
            self._show_piece_detail(entry.piece.id)

    # --- 清除下方面板 ---

    def _clear_detail(self):
        """清除下方面板內容；還在讀的詳細資料不再填回"""
        self._detail_version += 1
        self._tag_form = None
        self._tabs, self._forms = None, []
        while self._detail_layout.count():
            child = self._detail_layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()

    def _create_subfolder(self):
        """在「樂譜」裡建立資料夾（還沒有「樂譜」時先建），建好後列在還沒登記的資料夾裡，可以移入檔案、標記為曲目"""
        root_id = self._prefs.get(CATALOG_ROOT_FOLDER_ID_KEY) or ""
        if not root_id:
            return
        name, ok = QInputDialog.getText(
            self, t("catalog.toolbar.new_folder"),
            t("catalog.toolbar.new_folder_name"),
        )
        if not ok or not name.strip():
            return
        name = name.strip()
        # 重試時沿用同一組預先要到的 ID，回應沒收到而其實已建好時不建第二個
        scores = PendingRootFolder()
        folder_ids: List[str] = []

        def create(catalog: CatalogService) -> DriveFile:
            """取得「樂譜」，以預先要到的 ID 在裡面建資料夾"""
            parent_id = catalog.scores_folder(root_id, scores)
            if not folder_ids:
                folder_ids.append(catalog.drive_ids(1)[0])
            return catalog.create_folder(name, parent_id, folder_ids[0])

        def created(folder: DriveFile):
            """建好了：展開還沒登記的資料夾並選到它"""
            self._selected_key = ("folder", folder.id)
            if not self._show_unregistered:
                self._toggle_unregistered()
            self._refresh_all()
            self._show_folder_detail(folder.id, folder.name)
        self._write(t("catalog.toolbar.new_folder"), create, created, file_name=lambda: name)

    # --- 聲部組對照 ---

    def _show_section_map(self, orchestra_type: OrchestraType):
        """經譜庫服務讀全社團的聲部組對照，讀到後在下方面板顯示編輯器

        Args:
            orchestra_type: 一開始顯示哪一套（寫入後重新讀取時維持原本顯示的那套）
        """
        self._clear_detail()
        self._current_detail = None
        loading = QLabel(t("catalog.loading"))
        loading.setAlignment(Qt.AlignCenter)
        self._detail_layout.addWidget(loading)
        version = self._detail_version

        def on_done(entries):
            """讀到了：換成編輯器"""
            if version == self._detail_version:
                self._clear_detail()
                editor = SectionMapEditor(entries, orchestra_type)
                editor.save_requested.connect(
                    lambda: self._save_section_map(editor.changes(), editor.orchestra_type(), {}),
                )
                self._detail_layout.addWidget(editor)

        def unreadable():
            """讀不到：詳細面板寫「讀不到」"""
            if version == self._detail_version:
                self._clear_detail()
                self._detail_layout.addWidget(self._unreadable_label())

        self._read(
            lambda catalog: catalog.section_map(), on_done, unreadable, lambda: self._show_section_map(orchestra_type),
        )

    def _save_section_map(
        self, items: Dict[OrchestraType, List[SyncItem]], orchestra_type: OrchestraType,
        decisions: Dict[str, Dict[Tuple[SyncField, object], Decision]],
    ):
        """把編輯器改過的樂器寫進譜庫；被別人改過時開衝突畫面，選邊後帶著選擇再寫一次，寫好後重新讀取對照

        Args:
            items: 改過的樂器（SectionMapEditor.changes）
            orchestra_type: 編輯器正在顯示的樂團類型
            decisions: 先前在衝突畫面的選擇：樂團類型的值 → （SyncItem.key → Decision）
        """
        if not items:
            return
        operator = self._auth.account_email or ""
        version = self._detail_version

        def done(outcome: SyncOutcome):
            """寫好就重新讀取；有衝突就開衝突畫面"""
            if outcome.written:
                if version == self._detail_version:
                    self._show_section_map(orchestra_type)
                return
            from ui.catalog_conflict_dialog import CatalogConflictDialog
            dialog = CatalogConflictDialog(outcome, self, confirm_text=t("catalog.sections.confirm"))
            if dialog.exec() != QDialog.Accepted:
                return
            chosen = {key: dict(value) for key, value in decisions.items()}
            for group_id, picked in dialog.decisions().items():
                chosen.setdefault(group_id, {}).update(picked)
            self._save_section_map(items, orchestra_type, chosen)

        self._write(
            t("catalog.sections.title"), lambda catalog: catalog.sync_section_map(items, operator, decisions), done,
        )

    # --- 資料夾詳細 ---

    def _show_folder_detail(self, folder_id: str, folder_name: str):
        """顯示還沒登記的資料夾：標記為曲目的欄位、從其他位置移入檔案，並經譜庫服務在背景列出資料夾裡的 PDF"""
        self._clear_detail()
        title = QLabel(folder_name)
        title.setStyleSheet("font-size: 16px; font-weight: bold; padding: 4px;")
        self._detail_layout.addWidget(title)
        self._tag_form = _TagFolderForm(folder_name, self._pieces, self._composers)
        self._tag_form.tag_requested.connect(lambda form=self._tag_form: self._tag_folder_as_piece(folder_id, form))
        self._detail_layout.addWidget(self._tag_form)
        collect_row = QHBoxLayout()
        collect_btn = QPushButton(t("catalog.drive.collect_files"))
        collect_btn.clicked.connect(
            lambda: self._collect_files_to_folder(folder_id, folder_name),
        )
        collect_row.addWidget(collect_btn)
        collect_desc = QLabel(t("catalog.drive.collect_desc"))
        collect_desc.setStyleSheet("color: gray; font-size: 12px;")
        collect_desc.setWordWrap(True)
        collect_row.addWidget(collect_desc, stretch=1)
        self._detail_layout.addLayout(collect_row)
        files_area = QWidget()
        files_layout = QVBoxLayout(files_area)
        files_layout.setContentsMargins(0, 0, 0, 0)
        self._detail_layout.addWidget(files_area, stretch=1)
        version = self._detail_version

        def on_done(contents):
            """讀到了：列出資料夾裡的 PDF"""
            if version != self._detail_version:
                return
            pdfs = contents.pdfs
            if pdfs:
                files_label = QLabel(
                    t("catalog.drive.files_in_folder", count=len(pdfs)),
                )
                files_label.setStyleSheet("font-weight: bold; padding: 4px 0;")
                files_layout.addWidget(files_label)
                file_list = QListWidget()
                for pdf in pdfs:
                    file_list.addItem(pdf.name)
                    file_list.item(file_list.count() - 1).setToolTip(f"Drive ID: {pdf.id}")
                files_layout.addWidget(file_list, stretch=1)
            else:
                empty = QLabel(t("catalog.drive.folder_empty"))
                empty.setStyleSheet("color: gray; padding: 8px;")
                files_layout.addWidget(empty)
                files_layout.addStretch()

        def unreadable():
            """讀不到：檔案區寫「讀不到」"""
            if version == self._detail_version:
                files_layout.addWidget(self._unreadable_label(), stretch=1)

        self._read(
            lambda catalog: catalog.folder_contents(folder_id), on_done, unreadable,
            lambda: self._show_folder_detail(folder_id, folder_name),
        )

    def _tag_folder_as_piece(self, folder_id: str, form: "_TagFolderForm"):
        """照下方面板填的曲名、作曲家、編曲者與版本的欄位，把資料夾標記為一首曲目（沿用這個資料夾），寫好後顯示它"""
        # 重試時以同一個 pending 重送，不重複新增
        pending = form.pending(folder_id)

        def tagged(piece_id: str):
            """標記好了：清單選到這首，下方顯示它"""
            self._selected_key = ("piece", piece_id)
            self._refresh_all()
            self._show_piece_detail(piece_id)
        self._write(
            t("catalog.drive.tag_as_piece"), lambda catalog: catalog.tag_folder_as_piece(pending),
            tagged, piece_title=pending.title,
        )

    def _collect_files_to_folder(self, target_folder_id: str, folder_name: str):
        """從 Drive 其他位置挑檔案或資料夾搬進此資料夾；中途失敗時重試從失敗的那份接著搬"""
        root_id = self._prefs.get(CATALOG_ROOT_FOLDER_ID_KEY) or ""
        if not root_id:
            return
        dialog = _DriveFilePicker(
            self._connected, root_id, self, sign_in=self._sign_in_again, open_settings=self._open_settings,
            log=self._log,
        )
        if dialog.exec() != QDialog.Accepted or not dialog.selected_files:
            return
        pending = list(dialog.selected_files)
        total = len(pending)

        def moved(_result):
            """全部搬好了"""
            QMessageBox.information(
                self, t("catalog.drive.collect_files"), t("catalog.drive.collect_result", moved=total, total=total),
            )
            self._show_folder_detail(target_folder_id, folder_name)
        self._write(
            t("catalog.drive.collect_files"), lambda catalog: catalog.move_files(pending, target_folder_id), moved,
            file_name=lambda: pending[0].name if pending else "",
        )

    # --- 曲目詳細（含元資料頁籤） ---

    def _show_piece_detail(self, piece_id: str):
        """經譜庫服務讀取曲目完整資訊，讀到後顯示（版本頁另在背景讀它那一處）"""
        self._clear_detail()
        loading = QLabel(t("catalog.loading"))
        loading.setAlignment(Qt.AlignCenter)
        self._detail_layout.addWidget(loading)
        version = self._detail_version

        def on_done(detail: Optional[PieceDetail]):
            """讀到了：換成曲目的各頁籤"""
            if version == self._detail_version:
                self._show_piece_tabs(detail)

        def unreadable():
            """讀不到：詳細面板寫「讀不到」"""
            if version == self._detail_version:
                self._clear_detail()
                self._detail_layout.addWidget(self._unreadable_label())

        title = next((self._piece_text(piece) for piece in self._pieces if piece.id == piece_id), "")
        self._read(
            lambda catalog: catalog.piece_detail(piece_id), on_done, unreadable,
            lambda: self._show_piece_detail(piece_id), piece_title=title,
        )

    def _show_piece_tabs(self, detail: Optional[PieceDetail]):
        """顯示曲目的各頁籤；譜庫裡已經沒有這首曲目時回到選取提示"""
        self._clear_detail()
        if detail is None:
            self._current_detail = None
            hint = QLabel(t("catalog.drive.select_hint"))
            hint.setAlignment(Qt.AlignCenter)
            self._detail_layout.addWidget(hint)
            return
        self._current_detail = detail
        self._tabs = QTabWidget()
        self._forms = [FormFields() for _ in _TABS]
        for index, (title, build, _) in enumerate(_TABS):
            self._tabs.addTab(build(self, detail, self._forms[index]), t(title))
        self._detail_layout.addWidget(self._tabs)

    def _reread_piece(self):
        """重新讀取正在顯示的曲目，只換有變的頁籤：打了還沒儲存的字留著，其他欄位換成新的值；讀不到時照舊顯示"""
        version, piece = self._detail_version, self._current_detail.piece

        def on_done(detail: Optional[PieceDetail]):
            """讀到了；這期間換了別的內容就不填"""
            if version != self._detail_version:
                return
            if detail is None:
                self._show_piece_tabs(None)
            else:
                self._renew_tabs(detail)

        def again():
            """按了「重試」：還顯示著同一首才再讀"""
            if version == self._detail_version:
                self._reread_piece()
        self._read(
            lambda catalog: catalog.piece_detail(piece.id), on_done, lambda: None, again, piece_title=self._piece_text(piece),
        )

    def _renew_tabs(self, detail: PieceDetail):
        """把有變的頁籤換成 detail 的內容，人打的字與游標留在原處；版本頁有還沒儲存的改動時不換"""
        former, tabs, current = self._current_detail, self._tabs, self._tabs.currentIndex()
        self._current_detail = detail
        focus: Optional[Tuple[int, Focus]] = None
        for index, (title, build, content) in enumerate(_TABS):
            page = tabs.widget(index)
            if content(former) == content(detail) or (isinstance(page, EditionPagePanel) and page.unsaved_changes()):
                continue
            typed, cursor = self._forms[index].typed(), self._forms[index].focus()
            if cursor is not None:
                focus = index, cursor
            self._forms[index] = FormFields()
            tabs.removeTab(index)
            tabs.insertTab(index, build(self, detail, self._forms[index]), t(title))
            page.deleteLater()
            self._forms[index].type_again(typed)
        tabs.setCurrentIndex(current)
        if focus is not None:
            self._forms[focus[0]].focus_again(focus[1])

    # --- 曲目資訊頁籤 ---

    def _build_piece_info_tab(self, detail: PieceDetail, fields: FormFields) -> QWidget:
        """建立曲目資訊頁籤，人填的欄位記進 fields"""
        widget = QWidget()
        layout = QVBoxLayout(widget)
        form = QFormLayout()
        piece = detail.piece
        self._piece_title_edit = QLineEdit(piece.title)
        form.addRow(t("catalog.piece.name"), self._piece_title_edit)
        self._piece_short_edit = QLineEdit(piece.title_short)
        form.addRow(t("catalog.piece.name_short"), self._piece_short_edit)
        self._piece_composer_combo = QComboBox()
        self._piece_composer_combo.setEditable(True)
        self._piece_composer_combo.addItem("")
        composers = list(self._composers)
        if detail.composer is not None and all(c.id != detail.composer.id for c in composers):
            # 剛收進時新增的，曲目清單還沒重新讀取
            composers.append(detail.composer)
        for c in composers:
            self._piece_composer_combo.addItem(composer_label(c), c.id)
        idx = next(
            (i + 1 for i, c in enumerate(composers)
             if c.id == piece.composer_id), 0,
        )
        self._piece_composer_combo.setCurrentIndex(idx)
        form.addRow(t("catalog.piece.composer"), self._piece_composer_combo)
        self._piece_arranger_edit = QLineEdit(piece.arranger)
        form.addRow(t("catalog.piece.arranger"), self._piece_arranger_edit)
        self._piece_distinction_edit = QLineEdit(piece.distinction)
        self._piece_distinction_edit.setPlaceholderText(t("catalog.piece.distinction_hint"))
        form.addRow(t("catalog.piece.distinction"), self._piece_distinction_edit)
        self._piece_distinction_needed = QLabel(t("catalog.piece.distinction_needed"))
        self._piece_distinction_needed.setWordWrap(True)
        self._piece_distinction_needed.setStyleSheet(INVALID_TEXT_STYLE)
        self._piece_distinction_needed.hide()
        form.addRow("", self._piece_distinction_needed)
        self._piece_opus_edit = QLineEdit(piece.opus)
        form.addRow(t("catalog.piece.opus"), self._piece_opus_edit)
        self._piece_catalog_edit = QLineEdit(piece.catalog_number)
        form.addRow(t("catalog.piece.catalog_number"), self._piece_catalog_edit)
        self._piece_genre_edit = QLineEdit(piece.genre)
        form.addRow(t("catalog.piece.genre"), self._piece_genre_edit)
        self._piece_instrumentation_edit = QLineEdit(piece.instrumentation)
        form.addRow(t("catalog.piece.instrumentation"), self._piece_instrumentation_edit)
        self._piece_duration_edit = QLineEdit(format_duration(detail.duration_seconds))
        self._piece_duration_edit.setFixedWidth(80)
        form.addRow(t("catalog.piece.duration"), self._piece_duration_edit)
        self._piece_duration_unreadable = QLabel(t("catalog.piece.duration_format"))
        self._piece_duration_unreadable.setStyleSheet(INVALID_TEXT_STYLE)
        self._piece_duration_unreadable.hide()
        form.addRow("", self._piece_duration_unreadable)
        self._piece_difficulty_edit = QLineEdit(piece.difficulty_level)
        form.addRow(t("catalog.piece.difficulty"), self._piece_difficulty_edit)
        self._piece_notes_edit = QTextEdit(piece.notes)
        self._piece_notes_edit.setMaximumHeight(80)
        form.addRow(t("catalog.piece.notes"), self._piece_notes_edit)
        for key, field in (
            ("title", self._piece_title_edit), ("title_short", self._piece_short_edit),
            ("composer", self._piece_composer_combo), ("arranger", self._piece_arranger_edit),
            ("distinction", self._piece_distinction_edit), ("opus", self._piece_opus_edit),
            ("catalog_number", self._piece_catalog_edit), ("genre", self._piece_genre_edit),
            ("instrumentation", self._piece_instrumentation_edit), ("duration", self._piece_duration_edit),
            ("difficulty_level", self._piece_difficulty_edit), ("notes", self._piece_notes_edit),
        ):
            fields.add(key, field)
        layout.addLayout(form)
        btn_row = QHBoxLayout()
        save_btn = QPushButton(t("catalog.save"))
        save_btn.clicked.connect(lambda: self._save_piece(detail))
        btn_row.addWidget(save_btn)
        del_btn = QPushButton(t("catalog.piece.delete"))
        del_btn.setStyleSheet("background-color: #c0392b; color: white;")
        del_btn.clicked.connect(lambda: self._delete_piece(detail.piece))
        btn_row.addWidget(del_btn)
        btn_row.addStretch()
        layout.addLayout(btn_row)
        layout.addStretch()
        return widget

    def _save_piece(self, detail: PieceDetail):
        """儲存曲目變更（作曲家不存在時自動建立）；跟另一首分不出來時標出區別欄、時長看不懂時標出時長欄，不送出

        時長有改才寫：顯示的可能是各樂章的加總，也可能已被另一台電腦改過。
        """
        piece = detail.piece
        composer_text = self._piece_composer_combo.currentText().strip()
        clash = indistinct_piece(
            self._piece_title_edit.text(), composer_text, self._piece_arranger_edit.text(),
            self._piece_distinction_edit.text(), self._pieces, self._composers, exclude_id=piece.id,
        )
        self._piece_distinction_needed.setVisible(clash is not None)
        self._piece_distinction_edit.setStyleSheet(INVALID_FIELD_STYLE if clash else "")
        try:
            duration, readable = parse_duration(self._piece_duration_edit.text()), True
        except ValueError:
            duration, readable = None, False
        self._piece_duration_unreadable.setVisible(not readable)
        self._piece_duration_edit.setStyleSheet("" if readable else INVALID_FIELD_STYLE)
        if clash is not None or not readable:
            (self._piece_distinction_edit if clash is not None else self._piece_duration_edit).setFocus()
            return
        duration_edited = duration != detail.duration_seconds
        operator = self._auth.account_email or ""
        version = self._detail_version
        # 在選了的作曲家上改打別的名稱時，選單還停在原本那一位，不能拿它的編號
        chosen = self._piece_composer_combo.itemText(self._piece_composer_combo.currentIndex()).strip() == composer_text
        composer_id = (self._piece_composer_combo.currentData() or "") if chosen else ""
        if not composer_id and composer_text:
            known = composer_named(composer_text, self._composers)
            composer_id = known.id if known is not None else ""
        # 作曲家編號欄填的名稱還沒換成編號（補不進去）時選單是空白的：沒選別人就不動那一欄，名稱才不會被清掉
        untouched = not composer_text and bool(piece.composer_id) and not any(
            c.id == piece.composer_id for c in self._composers
        )
        add_composer = self._adding(SHEET_COMPOSERS, [{"name": composer_text}])
        values = {
            "title": self._piece_title_edit.text().strip(),
            "title_short": self._piece_short_edit.text().strip(),
            "opus": self._piece_opus_edit.text().strip(),
            "catalog_number": self._piece_catalog_edit.text().strip(),
            "genre": self._piece_genre_edit.text().strip(),
            "instrumentation": self._piece_instrumentation_edit.text().strip(),
            "difficulty_level": self._piece_difficulty_edit.text().strip(),
            "notes": self._piece_notes_edit.toPlainText().strip(),
            "arranger": self._piece_arranger_edit.text().strip(),
            "distinction": self._piece_distinction_edit.text().strip(),
        }

        def save(catalog: CatalogService):
            """新的作曲家先新增、改過的時長先寫，再寫曲目的欄位（分不出來時譜庫服務不寫）"""
            require_numbered(piece.id, composer_id)
            if duration_edited:
                catalog.set_piece_duration(piece.id, duration, operator)
            new_composer = add_composer(catalog)[0] if not composer_id and composer_text else composer_id
            composer = {} if untouched else {"composer_id": new_composer}
            return catalog.update_piece(piece.id, _edited(piece, {**values, **composer}))
        title = self._piece_text(piece)

        def saved(renames: FolderRenames):
            """存好了：重新讀取清單；改過時長時也重新讀取還顯示著的曲目（清空後可能變成各樂章的加總）"""
            self._refresh_all(lambda: self._report_renames(renames, title))
            if duration_edited and version == self._detail_version:
                self._show_piece_detail(piece.id)
        self._write(t("catalog.save"), save, saved, piece_title=title)

    def _report_renames(self, renames: FolderRenames, piece_title: str):
        """存好之後資料夾沒跟著改名時，頂端提示列告訴譜務；按「重試」只再改名，改好後重新讀取

        Args:
            renames: 譜庫服務存好時回傳的改名結果
            piece_title: 存的是哪首曲目，記進詳細資料與紀錄檔
        """
        if renames.error is None:
            return
        action = t("catalog.action.rename_folder")
        self._error_bar.show_failure(
            t("catalog.error.folder_not_renamed"),
            CatalogFailure.from_error(renames.error, action, piece_title=piece_title),
            lambda: self._write(
                action, lambda catalog: catalog.rename_folders(renames),
                lambda again: self._refresh_all(lambda: self._report_renames(again, piece_title)),
                piece_title=piece_title,
            ),
        )

    def _delete_piece(self, piece: Piece):
        """刪除曲目的元資料（不刪除 Drive 上的檔案）"""
        result = QMessageBox.question(
            self, t("catalog.piece.delete"),
            t("catalog.piece.confirm_delete", name=self._piece_text(piece)),
        )
        if result != QMessageBox.Yes:
            return

        def deleted(_result):
            """刪好了"""
            self._refresh_all()
            self._clear_detail()
        self._write(
            t("catalog.piece.delete"), lambda catalog: catalog.delete_piece(piece.id), deleted,
            piece_title=self._piece_text(piece),
        )

    # --- 版本頁籤 ---

    def _build_editions_tab(self, detail: PieceDetail, fields: FormFields) -> QWidget:
        """建立版本管理頁籤，人填的欄位記進 fields"""
        widget = QWidget()
        layout = QVBoxLayout(widget)
        btn_row = QHBoxLayout()
        add_btn = QPushButton(t("catalog.edition.add"))
        add_btn.clicked.connect(lambda: self._add_edition(detail))
        btn_row.addWidget(add_btn)
        btn_row.addStretch()
        layout.addLayout(btn_row)
        for edition in detail.editions:
            is_active = edition.id == detail.piece.active_edition_id
            group = QGroupBox(
                f"{edition_text(edition, detail.editions)}{t('catalog.edition.active') if is_active else ''}",
            )
            form = QFormLayout(group)
            label_edit = QLineEdit(edition.edition_label)
            form.addRow(t("catalog.edition.label"), label_edit)
            same_name = QLabel(t("catalog.edition.same_name"))
            same_name.setStyleSheet(INVALID_TEXT_STYLE)
            same_name.hide()
            form.addRow("", same_name)
            pub_edit = QLineEdit(edition.publisher)
            form.addRow(t("catalog.edition.publisher"), pub_edit)
            cat_edit = QLineEdit(edition.catalog_number)
            form.addRow(t("catalog.edition.catalog_number"), cat_edit)
            year_edit = QLineEdit(edition.year)
            year_edit.setFixedWidth(80)
            form.addRow(t("catalog.edition.year"), year_edit)
            folder_label = QLabel(edition.drive_folder_id or "")
            folder_label.setStyleSheet("color: gray;")
            form.addRow(t("catalog.edition.drive_folder"), folder_label)
            notes_edit = QLineEdit(edition.notes)
            form.addRow(t("catalog.edition.notes"), notes_edit)
            for key, field in (
                ("edition_label", label_edit), ("publisher", pub_edit), ("catalog_number", cat_edit), ("year", year_edit),
                ("notes", notes_edit),
            ):
                fields.add((edition.id, key), field)
            ed_btn_row = QHBoxLayout()
            save_btn = QPushButton(t("catalog.save"))
            save_btn.clicked.connect(
                lambda checked=False, e=edition, pw=pub_edit, lw=label_edit,
                cw=cat_edit, yw=year_edit, nw=notes_edit, sw=same_name:
                self._save_edition(e, detail.editions, pw, lw, cw, yw, nw, sw),
            )
            ed_btn_row.addWidget(save_btn)
            if not edition.drive_folder_id:
                folder_btn = QPushButton(t("catalog.edition.create_folder"))
                folder_btn.clicked.connect(lambda checked=False, e=edition: self._create_edition_folder(e))
                ed_btn_row.addWidget(folder_btn)
            if not is_active and len(detail.editions) > 1:
                active_btn = QPushButton(t("catalog.edition.set_active"))
                active_btn.clicked.connect(
                    lambda checked=False, eid=edition.id:
                    self._set_active_edition(detail.piece, eid),
                )
                ed_btn_row.addWidget(active_btn)
            ed_btn_row.addStretch()
            form.addRow("", ed_btn_row)
            layout.addWidget(group)
        layout.addStretch()
        return widget

    def _add_edition(self, detail: PieceDetail):
        """新增版本：開小對話框填版本的欄位，經譜庫服務的新建操作建出版本與它的 Drive 資料夾"""
        piece_id = detail.piece.id
        dialog = NewEditionDialog(self._piece_title(piece_id), detail.editions, self)
        if dialog.exec() != QDialog.Accepted:
            return
        # 重試時以同一個 pending 重送，不重複建資料夾與列
        pending = PendingEdition(
            piece_id, dialog.edition_fields.fields(), dialog.edition_fields.named(),
            root_folder_id=self._prefs.get(CATALOG_ROOT_FOLDER_ID_KEY) or "",
        )
        self._write(
            t("catalog.edition.add"), lambda catalog: catalog.create_edition(pending),
            lambda _edition_id: self._show_piece_detail(piece_id), piece_title=self._piece_title(piece_id),
        )

    def _create_edition_folder(self, edition: Edition):
        """建立資料夾：替沒有 Drive 資料夾的版本補建，跟新增版本同一套規則放在正確的位置"""
        # 重試時以同一個 pending 重送，不多出資料夾
        pending = PendingEditionFolder(edition.id, self._prefs.get(CATALOG_ROOT_FOLDER_ID_KEY) or "")
        self._write(
            t("catalog.edition.create_folder"), lambda catalog: catalog.create_edition_folder(pending),
            lambda _folder_id: self._show_piece_detail(edition.piece_id),
            piece_title=self._piece_title(edition.piece_id),
        )

    def _save_edition(
        self, original: Edition, editions: List[Edition], pub_w, label_w, cat_w, year_w, notes_w, same_w,
    ):
        """儲存版本變更；曲目有兩個以上版本時，名稱清空或跟另一個同名就標出名稱欄、不送出"""
        names = {e.id: e.edition_label for e in editions}
        names[original.id] = label_w.text()
        check = edition_names(names, [original.id])
        label_w.setStyleSheet("" if check.ok else INVALID_FIELD_STYLE)
        same_w.setVisible(check.same)
        if not check.ok:
            label_w.setFocus()
            return
        values = {
            "publisher": pub_w.text().strip(),
            "edition_label": label_w.text().strip(),
            "catalog_number": cat_w.text().strip(),
            "year": year_w.text().strip(),
            "notes": notes_w.text().strip(),
        }
        values = _edited(original, values)
        title = self._piece_title(original.piece_id)

        def saved(renames: FolderRenames):
            """存好了：重新顯示曲目；資料夾沒跟著改名時說明"""
            self._show_piece_detail(original.piece_id)
            self._report_renames(renames, title)
        self._write(
            t("catalog.save"), lambda catalog: catalog.update_edition(original.id, values), saved, piece_title=title,
        )

    def _set_active_edition(self, piece: Piece, edition_id: str):
        """設定使用中版本"""
        def done(_result):
            """設好了"""
            self._refresh_all()
            self._show_piece_detail(piece.id)
        self._write(
            t("catalog.edition.set_active"),
            lambda catalog: catalog.update_record(SHEET_PIECES, piece.id, {"active_edition_id": edition_id}),
            done, piece_title=self._piece_text(piece),
        )

    def _piece_title(self, piece_id: str) -> str:
        """曲目的顯示文字（記進詳細資料與紀錄檔）；不知道時為空字串"""
        if self._current_detail is not None and self._current_detail.piece.id == piece_id:
            return self._piece_text(self._current_detail.piece)
        return next((self._piece_text(piece) for piece in self._pieces if piece.id == piece_id), "")

    def _piece_text(self, piece: Piece) -> str:
        """曲目的顯示文字：同名時加上區別（照讀到總覽時的曲目與作曲家）"""
        return piece_text(piece, self._pieces, self._composers)

    # --- 樂章頁籤 ---

    def _build_movements_tab(self, detail: PieceDetail, fields: FormFields) -> QWidget:
        """建立樂章管理頁籤，人填的格子記進 fields"""
        widget = QWidget()
        layout = QVBoxLayout(widget)
        btn_row = QHBoxLayout()
        add_btn = QPushButton(t("catalog.movement.add"))
        add_btn.clicked.connect(lambda: self._add_movement(detail.piece.id))
        btn_row.addWidget(add_btn)
        btn_row.addStretch()
        layout.addLayout(btn_row)
        table = QTableWidget()
        table.setColumnCount(6)
        table.setHorizontalHeaderLabels([
            t("catalog.movement.number"), t("catalog.movement.name"),
            t("catalog.movement.tempo"), t("catalog.movement.key"),
            t("catalog.save"), t("catalog.movement.delete"),
        ])
        table.horizontalHeader().setStretchLastSection(True)
        table.setRowCount(len(detail.movements))
        for row, mov in enumerate(detail.movements):
            table.setItem(row, 0, QTableWidgetItem(mov.movement_number))
            table.setItem(row, 1, QTableWidgetItem(mov.name))
            table.setItem(row, 2, QTableWidgetItem(mov.tempo_marking))
            table.setItem(row, 3, QTableWidgetItem(mov.key_signature))
            for column in range(4):
                fields.add((mov.id, column), table.item(row, column))
            save_btn = QPushButton(t("catalog.save"))
            save_btn.clicked.connect(
                lambda checked=False, r=row, m=mov, tbl=table:
                self._save_movement(m, tbl, r, detail.piece.id),
            )
            table.setCellWidget(row, 4, save_btn)
            del_btn = QPushButton(t("catalog.movement.delete"))
            del_btn.setStyleSheet("color: #c0392b;")
            del_btn.clicked.connect(
                lambda checked=False, mid=mov.id:
                self._delete_movement(mid, detail.piece.id),
            )
            table.setCellWidget(row, 5, del_btn)
        table.resizeColumnsToContents()
        layout.addWidget(table)
        layout.addStretch()
        return widget

    def _add_movement(self, piece_id: str):
        """新增樂章，編號接在寫入前一刻讀到的這首曲目已有的樂章之後"""
        self._write(
            t("catalog.movement.add"), self._adding_prepared(lambda catalog: catalog.new_movement(piece_id)),
            lambda ids: self._show_piece_detail(piece_id), piece_title=self._piece_title(piece_id),
        )

    def _save_movement(self, original, table, row, piece_id):
        """儲存樂章變更"""
        values = {
            "movement_number": table.item(row, 0).text().strip(),
            "name": table.item(row, 1).text().strip(),
            "tempo_marking": table.item(row, 2).text().strip(),
            "key_signature": table.item(row, 3).text().strip(),
        }
        self._write(
            t("catalog.save"), lambda catalog: catalog.update_record(SHEET_MOVEMENTS, original.id, values),
            lambda _result: self._show_piece_detail(piece_id), piece_title=self._piece_title(piece_id),
        )

    def _delete_movement(self, movement_id: str, piece_id: str):
        """刪除樂章及其分譜"""
        result = QMessageBox.question(
            self, t("catalog.movement.delete"),
            t("catalog.movement.confirm_delete"),
        )
        if result != QMessageBox.Yes:
            return
        self._write(
            t("catalog.movement.delete"), lambda catalog: catalog.delete_movement(movement_id),
            lambda _result: self._show_piece_detail(piece_id), piece_title=self._piece_title(piece_id),
        )

    # --- 版本頁籤 ---

    def _build_parts_tab(self, detail: PieceDetail, fields: FormFields) -> QWidget:
        """建立版本頁（ui/edition_page.py）：編制表加沒登記的檔，按儲存才寫進譜庫；上方另有套用命名格式

        Args:
            detail: 曲目完整資訊
            fields: 用不到：還沒儲存的改動由版本頁自己記著（EditionPagePanel.unsaved_changes）
        """
        if not detail.editions:
            widget = QWidget()
            QVBoxLayout(widget).addWidget(QLabel(t("catalog.tree.no_items")))
            return widget
        version = self._detail_version
        page = EditionPagePanel(
            detail, self._read, self._write, lambda: self._auth.account_email or "",
            lambda: version == self._detail_version, self._voice_candidates, self._orchestra_type,
        )
        rename_btn = QPushButton(t("catalog.drive.apply_template"))
        rename_btn.clicked.connect(lambda: self._open_drive_rename(page.selected_edition(), detail))
        page.actions.addWidget(rename_btn)
        if self._downloads is not None:
            download_btn = QPushButton(t("catalog.download.button"))
            download_btn.clicked.connect(lambda: self._download_files(page.folder_pdfs(), self._piece_text(detail.piece)))
            page.actions.addWidget(download_btn)
        if self._reverter is not None:
            log_btn = QPushButton(t("deposit_log.button"))
            log_btn.clicked.connect(lambda: self._show_deposit_log(page, self._piece_text(detail.piece), version))
            page.actions.addWidget(log_btn)
        page.actions.addStretch()
        return page

    # --- 存入紀錄與撤銷存入 ---

    def _show_deposit_log(self, page, piece_title: str, version: int):
        """版本頁的「存入紀錄…」：讀存入紀錄，列出動到這個版本的存入；選一次按「撤銷存入…」就開撤銷的預覽

        Args:
            page: 版本頁（EditionPagePanel）
            piece_title: 曲名，讀不到時記進詳細資料與紀錄檔
            version: 建出版本頁時的詳細面板版本（頁面已換掉就不再開）
        """
        edition = page.selected_edition()
        if edition is None:
            return

        def done(entries: List[DepositLogEntry]):
            """讀到了：開存入紀錄，選了一次存入就接著撤銷"""
            if version != self._detail_version:
                return
            from ui.deposit_revert_dialog import DepositLogDialog
            dialog = DepositLogDialog(deposits(entries, edition.id), self)
            accepted = dialog.exec() == QDialog.Accepted
            chosen = dialog.chosen()
            dialog.deleteLater()
            if accepted and chosen is not None:
                self._revert_deposit(chosen, page, piece_title, version)

        self._read(
            lambda catalog: catalog.deposit_log(), done, lambda: None,
            lambda: self._show_deposit_log(page, piece_title, version), piece_title,
        )

    def _revert_deposit(self, deposit: Deposit, page, piece_title: str, version: int):
        """讀出撤銷那次存入的預覽、開預覽對話框，按「撤銷存入」後交給主視窗在背景撤銷

        Args:
            deposit: 要撤銷的那次存入
            page: 版本頁（撤銷後重新讀取）
            piece_title: 曲名，失敗時記進詳細資料與紀錄檔
            version: 建出版本頁時的詳細面板版本
        """
        read = self._reverter.revert_reader(deposit.deposit_id, [entry.local_path for entry in deposit.entries])

        def done(preview: RevertPreview):
            """讀到了：開預覽，勾了群組按下就交給主視窗"""
            from ui.deposit_revert_dialog import DepositRevertDialog
            dialog = DepositRevertDialog(preview, self)
            accepted = dialog.exec() == QDialog.Accepted
            choices = dialog.choices()
            dialog.deleteLater()
            if not accepted or not choices:
                return

            def finished(outcome: RevertOutcome):
                """主視窗的撤銷結束"""
                self._revert_finished(outcome, lambda: self._revert_deposit(deposit, page, piece_title, version))
                if version == self._detail_version:
                    page.reload()

            if not self._reverter.revert_deposit(preview, choices, finished):
                QMessageBox.information(self, t("revert.confirm"), t("revert.busy"))

        self._read(
            read, done, lambda: None, lambda: self._revert_deposit(deposit, page, piece_title, version), piece_title,
        )

    def _revert_finished(self, outcome: RevertOutcome, retry: Callable[[], None]):
        """撤銷存入結束（進度與完成幾份在主視窗的狀態列）：中途失敗時頂端提示列寫出已撤掉幾份、按「重試」再開一次預覽；
        沒撤銷的群組列出原因"""
        if outcome.error is not None:
            failure = CatalogFailure.from_error(outcome.error, t("revert.confirm"))
            self._error_bar.show_failure(t("revert.stopped", count=outcome.completed), failure, retry)
        else:
            self._error_bar.clear()
        if outcome.skipped:
            from ui.deposit_revert_dialog import skipped_text
            QMessageBox.warning(self, t("revert.confirm"), skipped_text(outcome))

    # --- 發譜紀錄、撤回與收回 ---

    def _show_publish_log(self):
        """經譜庫服務讀發譜紀錄（一併更新收回提醒的摘要），讀到後在下方面板列出每次發譜、撤回、收回與不收回；
        選一次發譜按「撤回…」就開撤回的預覽，按「收回…」就開收回的預覽"""
        from ui.publish_retract_dialog import PublishLogPanel
        self._clear_detail()
        self._current_detail = None
        loading = QLabel(t("catalog.loading"))
        loading.setAlignment(Qt.AlignCenter)
        self._detail_layout.addWidget(loading)
        version = self._detail_version

        def on_done(records):
            """讀到了：換成列表"""
            if version == self._detail_version:
                self._clear_detail()
                panel = PublishLogPanel(publish_entries(records))
                panel.retract_requested.connect(self._retract)
                panel.recall_requested.connect(self.recall)
                self._detail_layout.addWidget(panel)

        def unreadable():
            """讀不到：詳細面板寫「讀不到」"""
            if version == self._detail_version:
                self._clear_detail()
                self._detail_layout.addWidget(self._unreadable_label())

        self._read(self._reminder.read, on_done, unreadable, self._show_publish_log)

    def _retract(self, entry: PublishLogEntry):
        """撤回那次發譜：沒登入 HuaXia 時先登入，在等待中讀預覽、開預覽對話框，按「撤回」後在等待中撤回並寫出結果

        Args:
            entry: 發譜紀錄列表裡選的那次發譜
        """
        from ui.publish_retract_dialog import RetractDialog
        if not self._signed_in_huaxia("retract"):
            return
        retry = functools.partial(self._retract, entry)
        done, preview = self._while_waiting(
            "retract", t("retract.reading"), lambda: self._retracter.preview(entry), retry,
        )
        if not done:
            return
        dialog = RetractDialog(preview, self)
        accepted = dialog.exec() == QDialog.Accepted
        chosen = dialog.chosen()
        dialog.deleteLater()
        if not accepted or not chosen:
            return
        done, result = self._while_waiting(
            "retract", t("retract.running"), lambda: self._retracter.retract(entry, chosen, self._connected()), retry,
        )
        if done:
            self._retract_finished(result)

    def _signed_in_huaxia(self, action: str) -> bool:
        """撤回或收回前確認已登入 HuaXia（huaxia_prompts.ensure_signed_in）

        Args:
            action: 介面字串鍵的開頭（"retract" 或 "recall"）
        """
        return ensure_signed_in(self, self._huaxia_auth, t(f"{action}.title_short"), f"{action}.sign_in_first")

    def _while_waiting(
        self, action: str, message: str, work: Callable[[], object], retry: Callable[[], None],
        catalog_problem: str = "catalog.error.cannot_write",
    ) -> Tuple[bool, object]:
        """在等待視窗裡做撤回或收回的一步（catalog_tasks.wait_for_catalog）：連不上 HuaXia 時寫出原因，其他失敗
        顯示提示列

        Args:
            action: 介面字串鍵的開頭（"retract" 或 "recall"）：標題與連不上、失敗的說明
            message: 等待視窗的說明
            work: 在背景執行緒執行的那一步
            retry: 提示列按「重試」重來一次
            catalog_problem: 提示列開頭的介面字串鍵（這一步是讀譜庫時傳讀不到的）

        Returns:
            （成功與否，那一步的結果；失敗時為 None）
        """
        return wait_for_catalog(
            self, self._error_bar, t(f"{action}.title_short"), message, work, t(catalog_problem), retry,
            huaxia_action=action,
        )

    def _retract_finished(self, result: RetractResult):
        """撤回結束：寫出結果，重新讀取發譜紀錄（_show_removal_result）"""
        from ui.publish_retract_dialog import result_text
        self._show_removal_result("retract", result, result_text)

    def _show_removal_result(self, action: str, result, text: Callable[[Any], str]):
        """撤回或收回結束：不是幹部時寫出原因（什麼都沒做）；否則寫出結果（中途停下或紀錄寫不進譜庫時是警告），
        重新讀取發譜紀錄

        Args:
            action: 介面字串鍵的開頭（"retract" 或 "recall"）
            result: 撤回或收回的結果（RetractResult、RecallResult：not_officer、error、log_error）
            text: 結果的說明
        """
        title = t(f"{action}.title_short")
        if result.not_officer is not None:
            QMessageBox.warning(self, title, not_officer_text(result.not_officer))
            return
        if result.error is not None or result.log_error is not None:
            QMessageBox.warning(self, title, text(result))
        else:
            QMessageBox.information(self, title, text(result))
        self._show_publish_log()

    def recall(self):
        """收回：沒登入 HuaXia 時先登入，在等待中讀預覽、開收回對話框，按「收回」或「勾選的不收回」後在等待中執行並寫出結果

        發譜紀錄的「收回…」與主視窗收回提醒的「查看並收回」都從這裡開始。
        """
        from ui.publish_recall_dialog import RecallDialog
        if not self._signed_in_huaxia("recall"):
            return
        done, preview = self._while_waiting(
            "recall", t("recall.reading"), lambda: self._recaller.preview(self._connected()), self.recall,
            "catalog.error.cannot_read",
        )
        if not done:
            return
        dialog = RecallDialog(preview, self)
        accepted = dialog.exec() == QDialog.Accepted
        chosen, decision = dialog.chosen(), dialog.decision
        dialog.deleteLater()
        if not accepted or not chosen:
            return
        if decision is PublishAction.KEEP:
            done, _ = self._while_waiting(
                "recall", t("recall.keeping"), lambda: self._recaller.keep(chosen, self._connected()),
                self.recall,
            )
            if done:
                QMessageBox.information(self, t("recall.title_short"), t("recall.kept", count=len(chosen)))
                self._show_publish_log()
            return
        done, result = self._while_waiting(
            "recall", t("recall.running"), lambda: self._recaller.recall(chosen, self._connected()), self.recall,
        )
        if done:
            self._recall_finished(result)

    def _recall_finished(self, result: RecallResult):
        """收回結束：寫出結果，重新讀取發譜紀錄（_show_removal_result）"""
        from ui.publish_recall_dialog import result_text
        self._show_removal_result("recall", result, result_text)

    # --- 一般下載 ---

    def _download_files(self, pdfs: List[FolderPdf], piece_title: str):
        """版本頁的「下載…」：勾選要下載的檔或整個版本，選資料夾後在背景下載；已有一件下載在跑時不做

        Args:
            pdfs: 版本資料夾裡全部的 PDF
            piece_title: 曲名，記進紀錄檔
        """
        if self._downloading.busy:
            return
        if not pdfs:
            QMessageBox.information(self, t("download.title"), t("catalog.download.no_files"))
            return
        from ui.catalog_download_dialog import CatalogDownloadDialog
        dialog = CatalogDownloadDialog(pdfs, self)
        accepted = dialog.exec() == QDialog.Accepted
        chosen, whole = dialog.chosen(), dialog.whole()
        dialog.deleteLater()
        if not accepted:
            return
        folder = QFileDialog.getExistingDirectory(self, t("catalog.download.folder"))
        if folder:
            self._run_download(folder_items(chosen, folder, whole, piece_title), piece_title)

    @property
    def _download_task(self) -> Optional[BackgroundTask]:
        """進行中的一般下載；沒有時為 None"""
        return self._downloading.task

    def _run_download(self, items: List[DownloadItem], piece_title: str):
        """在背景下載到自選的資料夾（TaskSlot，與主視窗的長工作同一套），狀態列顯示進度與取消鈕

        Args:
            items: 要下載的檔與放的位置
            piece_title: 曲名，失敗時記進詳細資料與紀錄檔
        """
        service = self._downloads
        work = catalog_work(
            self._connected, lambda catalog, cancel, report: service.download(items, catalog, cancel, report),
            lambda error: DownloadOutcome(total=len(items), error=error),
        )
        self._downloading.run(
            work, TaskTexts.of("download"),
            lambda outcome, _cancelled: self._download_finished(
                outcome, lambda: self._run_download(items, piece_title), piece_title,
            ),
        )

    def _show_download_state(self):
        """依有沒有一般下載在跑，顯示取消鈕（要求取消後按不下去）"""
        self._download_cancel_btn.setVisible(self._downloading.busy)
        self._download_cancel_btn.setEnabled(self._downloading.busy and not self._downloading.cancel_requested)

    def _download_finished(self, outcome: DownloadOutcome, retry: Callable[[], None], piece_title: str):
        """一般下載結束：狀態列寫出完成幾份；中途失敗時頂端提示列寫出已完成幾份、按「重試」補齊；沒下載好的列出來"""
        if outcome.error is not None:
            failure = CatalogFailure.from_error(outcome.error, t("download.title"), piece_title=piece_title)
            self._error_bar.show_failure(t("download.stopped", count=outcome.completed), failure, retry)
            self._status_bar.clearMessage()
        else:
            key = "download.cancelled" if outcome.cancelled else "download.done"
            self._status_bar.showMessage(t(key, count=outcome.completed))
        text = not_downloaded_text(outcome)
        if text:
            QMessageBox.warning(self, t("download.title"), text)

    def _open_drive_rename(self, edition: Edition, detail: PieceDetail):
        """經譜庫服務讀版本資料夾的群組，再開啟 Drive 重新命名對話框；改好後重新顯示曲目"""
        if not edition.drive_folder_id:
            return
        from services.drive_rename_service import build_groups_from_drive
        from ui.drive_rename_dialog import DriveRenameDialog

        def opened(groups):
            """讀到群組了"""
            dialog = DriveRenameDialog(
                self._connected, groups, self, sign_in=self._sign_in_again, open_settings=self._open_settings,
                log=self._log,
            )
            if dialog.exec() == QDialog.Accepted:
                self._show_piece_detail(detail.piece.id)
        self._read(
            lambda catalog: build_groups_from_drive(catalog, edition.drive_folder_id, detail, detail.composer),
            opened, lambda: None, lambda: self._open_drive_rename(edition, detail), piece_title=self._piece_text(detail.piece),
        )

    # --- 演出紀錄頁籤 ---

    def _build_performances_tab(self, detail: PieceDetail, fields: FormFields) -> QWidget:
        """建立演出紀錄頁籤，人填的格子記進 fields"""
        widget = QWidget()
        layout = QVBoxLayout(widget)
        btn_row = QHBoxLayout()
        add_btn = QPushButton(t("catalog.performance.add"))
        add_btn.clicked.connect(
            lambda: self._add_performance(detail.piece.id),
        )
        btn_row.addWidget(add_btn)
        btn_row.addStretch()
        layout.addLayout(btn_row)
        table = QTableWidget()
        table.setColumnCount(8)
        table.setHorizontalHeaderLabels([
            t("catalog.performance.date"),
            t("catalog.performance.venue"),
            t("catalog.performance.conductor"),
            t("catalog.performance.ensemble"),
            t("catalog.performance.status"),
            t("catalog.performance.program_order"),
            t("catalog.save"),
            t("catalog.performance.delete"),
        ])
        table.horizontalHeader().setStretchLastSection(True)
        table.setRowCount(len(detail.performances))
        status_options = [
            PerformanceStatus.PLANNED.value,
            PerformanceStatus.REHEARSING.value,
            PerformanceStatus.PERFORMED.value,
            PerformanceStatus.CANCELLED.value,
        ]
        for row, perf in enumerate(detail.performances):
            table.setItem(row, 0, QTableWidgetItem(perf.performance_date))
            table.setItem(row, 1, QTableWidgetItem(perf.venue))
            table.setItem(row, 2, QTableWidgetItem(perf.conductor))
            table.setItem(row, 3, QTableWidgetItem(perf.ensemble))
            status_combo = QComboBox()
            for s in status_options:
                status_combo.addItem(
                    t(f"catalog.performance.status.{s}"), s,
                )
            if perf.status not in status_options:
                # 不認得的狀態照原樣顯示，沒改就不送
                status_combo.addItem(perf.status, perf.status)
            status_combo.setCurrentIndex(status_combo.findData(perf.status))
            table.setCellWidget(row, 4, status_combo)
            table.setItem(row, 5, QTableWidgetItem(perf.program_order))
            for column in range(6):
                fields.add((perf.id, column), status_combo if column == 4 else table.item(row, column))
            save_btn = QPushButton(t("catalog.save"))
            save_btn.clicked.connect(
                lambda checked=False, r=row, p=perf, tbl=table:
                self._save_performance(p, tbl, r, detail.piece.id),
            )
            table.setCellWidget(row, 6, save_btn)
            del_btn = QPushButton(t("catalog.performance.delete"))
            del_btn.setStyleSheet("color: #c0392b;")
            del_btn.clicked.connect(
                lambda checked=False, pid=perf.id:
                self._delete_performance(pid, detail.piece.id),
            )
            table.setCellWidget(row, 7, del_btn)
        table.resizeColumnsToContents()
        layout.addWidget(table)
        layout.addStretch()
        return widget

    def _add_performance(self, piece_id: str):
        """新增演出紀錄"""
        self._write(
            t("catalog.performance.add"),
            self._adding(SHEET_PERFORMANCES, [{"piece_id": piece_id, "status": PerformanceStatus.PLANNED.value}]),
            lambda ids: self._show_piece_detail(piece_id), piece_title=self._piece_title(piece_id),
        )

    def _save_performance(self, original, table, row, piece_id):
        """儲存一場演出改過的欄位"""
        values = _edited(original, {
            "performance_date": table.item(row, 0).text().strip(),
            "venue": table.item(row, 1).text().strip(),
            "conductor": table.item(row, 2).text().strip(),
            "ensemble": table.item(row, 3).text().strip(),
            "status": table.cellWidget(row, 4).currentData().strip(),
            "program_order": table.item(row, 5).text().strip(),
        })
        if "performance_date" in values:
            values["performance_date"] = stored_performance_date(values["performance_date"])
        if {"performance_date", "venue"} & set(values):
            # 換了日期或場地就是另一場：下次打開譜庫時再依日期與場地併成場次（core/concerts.py）
            values = {"performance_date": original.performance_date, "venue": original.venue, **values, "concert_id": ""}
        self._write(
            t("catalog.save"), lambda catalog: catalog.update_record(SHEET_PERFORMANCES, original.id, values),
            lambda _result: self._show_piece_detail(piece_id), piece_title=self._piece_title(piece_id),
        )

    def _delete_performance(self, performance_id: str, piece_id: str):
        """刪除演出紀錄"""
        result = QMessageBox.question(
            self, t("catalog.performance.delete"),
            t("catalog.performance.confirm_delete"),
        )
        if result != QMessageBox.Yes:
            return
        self._write(
            t("catalog.performance.delete"),
            lambda catalog: catalog.delete_record(SHEET_PERFORMANCES, performance_id),
            lambda _result: self._show_piece_detail(piece_id), piece_title=self._piece_title(piece_id),
        )


# 曲目的各頁籤：標題（字串鍵）、建立的方法，與它顯示曲目的哪些部分（沒變時重新讀取後不必換）
_PieceTab = Tuple[str, Callable[[CatalogWindow, PieceDetail, FormFields], QWidget], Callable[[PieceDetail], object]]
_TABS: Tuple[_PieceTab, ...] = (
    ("catalog.piece.title", CatalogWindow._build_piece_info_tab, lambda d: (d.piece, d.composer, d.duration_seconds)),
    ("catalog.part.title", CatalogWindow._build_parts_tab,
     lambda d: (d.piece.title, d.piece.active_edition_id, d.editions, d.movements, d.parts)),
    ("catalog.performance.title", CatalogWindow._build_performances_tab, lambda d: d.performances),
    ("catalog.movement.title", CatalogWindow._build_movements_tab, lambda d: d.movements),
    ("catalog.edition.title", CatalogWindow._build_editions_tab, lambda d: (d.editions, d.piece.active_edition_id)),
)


class _TagFolderForm(QGroupBox):
    """下方面板裡「標記為曲目」的欄位：曲名（預設是資料夾名稱）、作曲家、編曲者、區別，加上唯一的版本的出版社與年份

    跟譜庫裡已有的一首分不出來時區別欄標紅框並說明，不能標記；曲名沒填也不能。按「標記為曲目」時發出 tag_requested。
    """

    tag_requested = Signal()

    def __init__(self, folder_name: str, pieces: Sequence[Piece], composers: Sequence[Composer], parent=None):
        """
        Args:
            folder_name: 資料夾名稱（曲名的預設值）
            pieces: 譜庫裡全部的曲目（判斷分不分得出來）
            composers: 作曲家工作表的全部作曲家（作曲家選單的選項）
            parent: 父元件
        """
        super().__init__(t("catalog.drive.tag_as_piece"), parent)
        self.setObjectName("tagFolderForm")
        self._pieces = list(pieces)
        self._composers = list(composers)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self._title = QLineEdit(folder_name)
        form.addRow(t("catalog.piece.name"), self._title)
        self._composer = QComboBox()
        self._composer.setEditable(True)
        self._composer.addItem("")
        for composer in self._composers:
            self._composer.addItem(composer_label(composer))
        form.addRow(t("catalog.piece.composer"), self._composer)
        self._arranger = QLineEdit()
        form.addRow(t("catalog.piece.arranger"), self._arranger)
        self._distinction = QLineEdit()
        self._distinction.setPlaceholderText(t("catalog.piece.distinction_hint"))
        form.addRow(t("catalog.piece.distinction"), self._distinction)
        self._distinction_needed = QLabel(t("catalog.piece.distinction_needed"))
        self._distinction_needed.setWordWrap(True)
        self._distinction_needed.setStyleSheet(INVALID_TEXT_STYLE)
        form.addRow("", self._distinction_needed)
        layout.addLayout(form)
        self._edition_fields = EditionFieldsWidget([])
        layout.addWidget(self._edition_fields)
        hint = QLabel(t("catalog.list.tag_hint"))
        hint.setStyleSheet("color: gray; font-size: 12px;")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        buttons = QHBoxLayout()
        self._tag_button = QPushButton(t("catalog.drive.tag_as_piece"))
        self._tag_button.clicked.connect(lambda: self.tag_requested.emit())
        buttons.addWidget(self._tag_button)
        buttons.addStretch()
        layout.addLayout(buttons)
        for edit in (self._title, self._arranger, self._distinction):
            edit.textChanged.connect(self._update)
        self._composer.editTextChanged.connect(self._update)
        self._update()

    def focus_title(self):
        """游標移到曲名欄，全選預設的資料夾名稱"""
        self._title.setFocus()
        self._title.selectAll()

    def pending(self, folder_id: str) -> PendingPlace:
        """要送出的標記：新建曲目，版本沿用 folder_id 那個資料夾"""
        return PendingPlace(
            title=self._title.text().strip(), composer=self._composer.currentText().strip(),
            arranger=self._arranger.text(), distinction=self._distinction.text(),
            edition=self._edition_fields.fields(), folder_id=folder_id,
        )

    def _update(self, _text: str = ""):
        """曲名沒填或跟已有的一首分不出來時不能標記；分不出來時區別欄標紅框並說明"""
        clash = indistinct_piece(
            self._title.text(), self._composer.currentText(), self._arranger.text(), self._distinction.text(),
            self._pieces, self._composers,
        ) is not None
        self._distinction_needed.setVisible(clash)
        self._distinction.setStyleSheet(INVALID_FIELD_STYLE if clash else "")
        self._tag_button.setEnabled(bool(self._title.text().strip()) and not clash)


class _DriveFilePicker(QDialog):
    """從 Drive 中勾選資料夾或檔案的對話框：內容經譜庫服務在背景列出，讀不到時頂端顯示提示列"""

    def __init__(
        self, connect: Callable[[], CatalogService], root_folder_id: str, parent=None,
        sign_in: Optional[Callable[[], bool]] = None, open_settings: Optional[Callable[[], bool]] = None,
        log: Optional[ActivityLog] = None,
    ):
        """
        Args:
            connect: 在背景執行緒取得譜庫服務的函式
            root_folder_id: 從哪個資料夾開始列
            parent: 父元件
            sign_in: 提示列「重新登入 Google」時呼叫，回傳是否登入成功
            open_settings: 提示列「開啟譜庫設定」時呼叫，回傳是否改了設定
            log: 紀錄檔，讀不到時寫進去
        """
        super().__init__(parent)
        self.setWindowTitle(t("catalog.drive.collect_files"))
        self.setMinimumSize(550, 500)
        self.selected_files: List[DriveFile] = []
        self._connect = connect
        self._root_id = root_folder_id
        self._tasks = CatalogTasks(self)
        layout = QVBoxLayout(self)
        self._error_bar = CatalogErrorBar(log=log)
        self._error_bar.connect_remedies(sign_in, open_settings)
        layout.addWidget(self._error_bar)
        hint = QLabel(t("catalog.drive.collect_hint"))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self._tree = QTreeWidget()
        self._tree.setHeaderHidden(True)
        self._tree.itemExpanded.connect(self._on_expand)
        layout.addWidget(self._tree)
        self._selected_label = QLabel(
            t("catalog.drive.collect_selected", count=0),
        )
        layout.addWidget(self._selected_label)
        self._tree.itemChanged.connect(self._update_count)
        buttons = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel,
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._load_children(None, self._root_id)

    def done(self, result: int):
        """關閉對話框：放棄還在跑的背景讀取"""
        self._tasks.abandon_all()
        super().done(result)

    def _load_children(self, parent_node: Optional[QTreeWidgetItem], folder_id: str):
        """在背景載入資料夾內容（資料夾與 PDF 皆可勾選）；讀不到時顯示提示列，下次展開時再讀"""
        def listed(contents):
            """讀到了"""
            if parent_node is not None:
                parent_node.takeChildren()
            for folder in contents.folders:
                node = QTreeWidgetItem([folder.name])
                node.setData(0, Qt.UserRole, ("folder", folder))
                node.setData(0, Qt.UserRole + 1, False)
                node.setCheckState(0, Qt.Unchecked)
                node.addChild(QTreeWidgetItem([t("catalog.loading")]))
                self._add_node(parent_node, node)
            for pdf in contents.pdfs:
                node = QTreeWidgetItem([pdf.name])
                node.setData(0, Qt.UserRole, ("file", pdf))
                node.setCheckState(0, Qt.Unchecked)
                self._add_node(parent_node, node)

        def failed(error: CatalogError):
            """讀不到"""
            if parent_node is not None:
                parent_node.setData(0, Qt.UserRole + 1, False)
            self._error_bar.show_failure(
                t("catalog.error.cannot_read"), CatalogFailure.from_error(error, t("catalog.action.read")),
                lambda: self._load_children(parent_node, folder_id),
            )
        self._error_bar.clear()
        self._tasks.run(lambda: self._connect().folder_contents(folder_id), listed, failed)

    def _add_node(self, parent_node: Optional[QTreeWidgetItem], node: QTreeWidgetItem):
        """把項目加到樹狀結構的最上層或 parent_node 底下"""
        if parent_node is None:
            self._tree.addTopLevelItem(node)
        else:
            parent_node.addChild(node)

    def _on_expand(self, item):
        """展開資料夾時在背景載入"""
        if item.data(0, Qt.UserRole + 1):
            return
        item.setData(0, Qt.UserRole + 1, True)
        data = item.data(0, Qt.UserRole)
        if data and data[0] == "folder":
            self._load_children(item, data[1].id)

    def _update_count(self):
        """更新已勾選數量顯示"""
        count = len(self._collect_checked())
        self._selected_label.setText(
            t("catalog.drive.collect_selected", count=count),
        )

    def _collect_checked(self, parent=None) -> List[DriveFile]:
        """遞迴收集所有勾選的資料夾與檔案（勾選資料夾時不重複收集其子項）"""
        results = []
        if parent is None:
            for i in range(self._tree.topLevelItemCount()):
                results.extend(self._collect_checked(self._tree.topLevelItem(i)))
        else:
            data = parent.data(0, Qt.UserRole)
            if data and parent.checkState(0) == Qt.Checked:
                results.append(data[1])
                return results
            for i in range(parent.childCount()):
                results.extend(self._collect_checked(parent.child(i)))
        return results

    def _on_accept(self):
        """確認選取"""
        self.selected_files = self._collect_checked()
        self.accept()
