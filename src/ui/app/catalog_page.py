# -*- coding: utf-8 -*-
"""
譜庫那一頁：左邊曲目清單一直在；右邊是打開的那一首（樂器表與看譜）、它的曲目資訊，或匯入頁

每一塊各在自己的檔：ui/app/piece_list.py、voice_list.py、score_pane.py、info_page.py。這裡只管打開的是哪一首的哪個樂章、哪個版本、每一欄多寬，
與把人選的檔交給譜庫核心。讀寫都經 CatalogCore；會久一點的（讀檔、抄檔）在背景做，做完回到主執行緒。

譜庫還是空的時候整頁換成怎麼開始（welcome_page.py），放進第一首、或正在匯入第一首時換回來。

匯入頁改到一半去看別首時，那一首留在清單最前面，按「匯入譜庫」或「取消」才離開；關掉泠靈就不留了。一起放進來好幾首時每一首、
每一個樂章都在清單上，放好一首接著看下一首；同一套的樂章一起放好、一起取消。
"""
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Sequence, TYPE_CHECKING, Tuple, Union
from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLineEdit, QStackedWidget, QWidget
from core.catalog_cuts import CutDraft
from core.catalog_import import PieceExists, PieceImport, Placed
from core.catalog_scores import ScorePlace
from core.catalog_status import CatalogStatus
from core.catalog_steps import Area, Spot
from core.catalog_take_back import ThrownEntry
from core.catalog_trouble import TroubleKind
from core.catalog_view import SheetPlace, VoiceEntry
from core.constants import CLOSE_WAIT_SECONDS, PDF_EXTENSION
from core.disk_words import why_not_stored
from core.import_draft import ImportBatch, ImportDraft, more_of
from core.locale import Phrase, phrase
from core.movement_guess import MovementName
from core.old_library import OldPiece
from core.piece_info import InfoField
from core.piece_search import PieceSearch
from core.voice_edits import NotThere
from services.catalog_core import CatalogCore
from services.import_reader import ReadScores, RefusedArchive
from services.page_drawer import PageDrawer
from services.squeezer import Squeezer
from services.score_actions import Fetched
from services.watch import Stopped, Watch
from ui.app import look
from ui.app.arrival_desk import ArrivalDesk, arrival_words
from ui.app.cut_page import CutPage
from ui.app.file_picker import FilePicker
from ui.app.import_page import ImportOrder, ImportPage
from ui.app.info_page import InfoPage
from ui.app.landing import DropSpot
from ui.app.library_card import LibraryCard
from ui.app.long_work import LongWork
from ui.app.messages import Notice
from ui.app.other_piece_desk import OtherPieceDesk
from ui.app.parts import Page, PushButton, Text, Words, beside, column
from ui.app.piece_list import PieceKey, PieceList
from ui.app.piece_menu import PieceMenu
from ui.app.score_pane import ScorePane
from ui.app.score_tools import ScoreTools
from ui.app.seen import Sight
from ui.app.sheet_editor import SheetEditor
from ui.app.status_panel import about
from ui.app.twin_desk import TwinDesk
from ui.app.voice_list import VoiceList
from ui.app.voice_rows import voice_words
from ui.app.welcome_page import WelcomePage
from ui.background_task import BackgroundTask

if TYPE_CHECKING:
    from ui.app.window import AppWindow

# 上方提示的鍵：沒匯入的原因、用不了的壓縮檔、讀好了而人在做別的、匯入到一半要關視窗
_FAILED = "import.failed"
_REFUSED = "import.refused"
_READ = "import.read"
_CLOSING = "import.closing"
# 上次沒匯入完的，最多寫幾首的名稱
_MOST_TITLES = 5
# 沒切好的原因
_NOT_CUT = "cut.failed"


def _unfinished_words(titles: Sequence[str]) -> Phrase:
    """上次關閉時沒匯入完的是哪幾首"""
    if len(titles) == 1:
        return phrase("import.unfinished", title=titles[0])
    if len(titles) > _MOST_TITLES:
        return phrase("import.unfinished.many", count=len(titles))
    return phrase("import.unfinished.several", count=len(titles), titles=tuple(phrase("import.voice.named", name=title) for title in titles))


class _Closing(Enum):
    """匯入到一半，人要關視窗沒有"""
    NO = "no"
    ASKED = "asked"          # 按了關閉，問過要不要等
    WHEN_DONE = "when_done"  # 選了做完再關


class _Browsing(QWidget):
    """曲目清單與它右邊的；切譜時換掉的那一整塊"""

    def __init__(self, fit: Callable[[], Any]):
        """
        Args:
            fit: 寬度變了，重算每一欄多寬
        """
        super().__init__()
        self._fit = fit

    def resizeEvent(self, event):
        """重算每一欄多寬"""
        super().resizeEvent(event)
        self._fit()


class CatalogPage(QWidget):
    """譜庫"""

    folded = Signal(bool)  # 人收起（True）或打開（False）曲目清單
    wanted = Signal()      # 從別頁的上方提示要到這一頁來
    moved_back = Signal(object, object)  # 搬舊的譜庫時單獨看的那一首看完了：OldPiece，放到哪裡（Placed；沒有放時是空的）
    can_import_changed = Signal()
    exporting = Signal(str, str, str)  # 按了「匯出」：曲目、版本，與正在看的那一列（分譜的編號）
    cut_changed = Signal()  # 打開、離開了切譜，或改了切法：可不可以復原可能不一樣了
    _changed = Signal()  # 譜庫改了；譜庫核心在做這件事的執行緒通知，經它回到主執行緒

    def __init__(
        self, core: CatalogCore, window: "AppWindow", picker: FilePicker, drawer: PageDrawer, squeezer: Squeezer, folded: bool,
        library: LibraryCard, move_in: Callable[[], Any], batches: Sequence[ImportBatch] = (), source_path: str = "",
    ):
        """
        Args:
            core: 譜庫核心
            window: 主視窗；要跟人說的話經它的 say 與 set_notice
            picker: 系統的選檔視窗
            drawer: 畫譜的行程
            squeezer: 在背後壓縮的
            folded: 曲目清單一開始是不是收著
            library: 譜庫還是空的時候，「用 Google 上的譜庫」那張卡片
            move_in: 按了「搬舊的譜庫進來」做什麼
            batches: 換譜庫之前改到一半、還沒匯入的，接著改
            source_path: 沒登入時整理的那一份讀不出來時，檔案在哪裡（Catalogs.unreadable_source）
        """
        super().__init__()
        self._core, self._window, self._picker = core, window, picker
        self._piece: Optional[PieceKey] = None             # 打開的是哪一首、哪個樂章
        self._edition = ""                                 # 哪個版本；還沒選過的是使用中的
        self._task: Optional[LongWork] = None
        self._cutting: Optional[BackgroundTask] = None     # 正在收下切好的
        self._cutting_title = ""                           # 收下的是哪一首
        self._batches: List[ImportBatch] = list(batches)   # 改到一半、還沒匯入的，依放進來的先後
        self._put_away: Tuple[ImportDraft, ...] = ()       # 剛剛取消的，還按得到「復原」
        self._told_read: Tuple[ImportDraft, ...] = ()      # 上方說讀好了的
        self._importing: Tuple[ImportDraft, ...] = ()      # 正在放進譜庫的那幾首
        self._moving: List[OldPiece] = []                  # 搬舊的譜庫時單獨看的；放好或回去之前也在 _batches
        self._reasons: Dict[int, Callable[[], Words]] = {}  # 其中的哪一首（id）→ 還為什麼要看一下
        self._closing = _Closing.NO
        self._pieces = PieceList(self._choose_files, self._choose_folder, self._add_blank, folded)
        self._pieces.opened.connect(self._open)
        self._pieces.folded.connect(self.folded)
        self._unfold = PushButton(phrase("score.show"), lambda: self._fold(False), icon_name="panel")
        self._unfold.setFocusPolicy(Qt.TabFocus)  # 同「收起譜」
        self._unfold.hide()
        sight = Sight(core, window.say)
        about_piece = self._about = PushButton(phrase("info.title"), self.open_info, icon_name="info")
        about_piece.setFocusPolicy(Qt.TabFocus)
        self._voices = VoiceList(
            lambda: core.view.suggested_voices(self._voices.piece), lambda name: core.view.book.ways_of(name),
            core.cuts.is_started, sight, about_piece, self._unfold,
        )
        self._voices.places.chosen.connect(self._change_place)
        self._score = ScorePane(
            core.score_path, drawer, lambda: self._fold(True), core.cuts.is_started,
            lambda voice, also: sight.of_rows(self._voices.piece, voice, also=also),
        )
        self._score.cutting.connect(self._open_cut)
        self._cut = CutPage(core, drawer)
        self._cut.accepted.connect(self._take_cut)
        self._cut.cancelled.connect(self._cancel_cut)
        self._cut.vanished.connect(self._lose_cut)
        self._cut.told.connect(window.say)
        self._cut.changed.connect(self.cut_changed)
        self._voices.picked.connect(lambda _voice: self._show_score())
        def can_move() -> bool:
            """打開的這一首的譜有沒有別首可以移去"""
            return self._other.can_move(self._voices.piece)
        editor = SheetEditor(core, window, self._voices, self._score, sight, can_move, self._open_move)
        self._piece_menu = PieceMenu(core, window, editor, sight, lambda: self._voices.piece)
        self._info = InfoPage(core, window, editor, self._piece_menu.button)
        self._info.done.connect(self._leave_info)
        self._info.moved.connect(lambda movement_id: self.open_piece(self._piece.piece_id, movement_id, self._edition))
        self._other = OtherPieceDesk(core, window, editor, self._show_place, self.leave_other_piece)
        self._voices.copying.connect(self._open_copy)
        self._tools = ScoreTools(
            core, window, picker, self._score, self._voices, editor, sight, self._work_on_score, drawer, squeezer, can_move,
            self._open_move,
        )
        self._tools.exporting.connect(self.exporting)
        self._import = ImportPage(lambda: core.view)
        self._import.accepted.connect(self._import_order)
        self._import.cancelled.connect(self._cancel_draft)
        self._import.left_out.connect(lambda: self._cancel([self._import.draft]))
        self._import.retitled.connect(self._list_pieces)
        self._import.told.connect(window.say)
        self._twins = TwinDesk(core, window, self._come_to, self._come_back_from_twin, self._tell_failure, self._work_on_score)
        self._arrivals = ArrivalDesk(core, window, source_path, self._bring_waiting)
        self.library = library
        self.welcome = WelcomePage(self._choose_files, self._choose_folder, self._add_blank, move_in, library)
        self._empty, self._why_empty = Page(phrase("window.catalog")), Text("", "muted")
        self._empty.add(self._why_empty)
        self._arrange()
        self._changed.connect(self.refresh)
        self._stop_listening = core.subscribe(self._changed.emit)
        window.set_notice("library.trouble", Notice(self._trouble(), urgent=True) if core.trouble else None)
        window.set_notice("import.unfinished", Notice(_unfinished_words(core.unfinished), urgent=True) if core.unfinished else None)
        self.refresh()
        self.show_status(core.status)

    # --- 打開哪一首 ---

    def refresh(self):
        """照現在的譜庫重寫每一欄；打開的那一首不在了就打開曲名筆畫最少的那一首"""
        view = self._core.view
        if self._piece is None or view.piece(self._piece.piece_id) is None:
            joined = self._core.joined_into(self._piece.piece_id) if self._piece else ""  # 併進別台加的那一首了
            first = next(iter(PieceSearch(view.pieces).found()), None)
            found = joined if view.piece(joined) else first.piece.id if first else ""
            self._piece, self._edition = PieceKey(found) if found else None, ""
            if self._on_info_page():
                self._show_opened()  # 正在看的那一首不見了：不在別首的資訊頁上，免得改到別首
        self._write_piece()
        self._follow_book()
        if not self._on_import_page() and not self._twins.refresh():
            self._show_piece()
        self._list_pieces()
        self._show_busy()
        self._cut.refresh()
        if self.is_picking_other and not self._other.page.refresh():
            self.leave_other_piece()
        self._tools.refresh()
        self._twins.tell()

    def open_piece(self, piece_id: str, movement_id: str = "", edition_id: str = ""):
        """打開一首；正在匯入頁時離開它，改到一半的留在清單上。在曲目資訊頁時換成那一首的資訊

        Args:
            piece_id: 曲目的編號
            movement_id: 打開哪個樂章；省略時照 CatalogView.piece
            edition_id: 打開哪個版本；省略時是使用中的
        """
        info = self._core.view.info(piece_id, movement_id, edition_id)
        stays = info is not None and (info.piece_id, info.movement_id, info.edition_id) == self._info.place
        if not stays and not self.may_leave_info():
            self._pieces.show_open(self._piece)
            return
        self.leave_cut()
        self.leave_other_piece()
        self._piece, self._edition = PieceKey(piece_id, movement_id), edition_id
        self._write_piece()
        self._show_piece()
        self._pieces.show_open(self._piece)
        self._show_busy()
        self._twins.tell()

    def open_score(self, place: ScorePlace):
        """打開一份譜所在的那一首，選到它"""
        if not self.may_leave_info():
            return
        self._show_opened()
        self.open_piece(place.piece_id, place.movement_id, self._core.view.edition_of(place.part_id))
        self._voices.pick(place.part_id)

    def open_info(self, field: Optional[InfoField] = None):
        """打開這一首的曲目資訊

        Args:
            field: 焦點放到哪一欄；省略時不放在欄位上，免得一打字就改到
        """
        if self._piece is None:
            return
        self._right.setCurrentWidget(self._info_page)
        self._write_piece()
        self._list_pieces()
        self._show_busy()
        if field is not None:
            self._info.pick(field)
        else:
            self._info.focus_done()

    def _leave_info(self):
        """按了「完成」：回到樂器表與看譜"""
        self._show_opened()
        self._about.setFocus()

    def focus_voices(self):
        """焦點放回樂器表：從匯出回來，鍵盤才接得下去"""
        self._voices.focus_list()

    def _change_place(self, movement_id: str, edition_id: str):
        """在曲名下面換了樂章或版本；換版本時留在同一個樂章。選單開著時背後刪掉了的，說一聲，不悄悄打開別的"""
        piece = self._core.view.piece(self._piece.piece_id, movement_id, edition_id)
        self.open_piece(self._piece.piece_id, movement_id, edition_id)
        has_movement = piece is not None and (not movement_id or any(each.id == movement_id for each in piece.places))
        if not has_movement or all(each.id != edition_id for each in piece.all_editions):
            self._window.say(phrase("thrown.gone"))

    def may_leave_info(self) -> bool:
        """在曲目資訊、要到別的地方了：打到一半的先存好；寫不進這台電腦的還在欄位裡，留在那裡，回傳 False"""
        return not self._on_info_page() or self._info.may_leave()

    def save_typed(self) -> bool:
        """曲目資訊裡打到一半的先存好；沒存成的已經說了，回傳 False"""
        return self._info.save()

    def look_at_old(self, entry: ThrownEntry):
        """到那個聲部看它以前的一份，看過才換回去；看譜收著時打開"""
        if not self.may_leave_info():
            return
        if self._score.is_old:
            self._score.leave_old()
        if self._score.isHidden():
            self._fold(False)
        self._show_opened()
        self.open_piece(entry.piece_id, entry.movement_id, self._core.view.edition_of(entry.part_id))
        self._voices.pick(entry.part_id)
        self._pieces.reveal()
        if self._voices.voice().part_id == entry.part_id:
            self._tools.look_at(entry)
        else:
            self._window.say(phrase("thrown.gone"))  # 不看成選到的那一個的

    def bring(self, entry: ThrownEntry, done: Callable[[Fetched], Any]):
        """讓一件換掉或刪掉的內容都在這台電腦上（ScoreTools.bring）"""
        self._tools.bring(entry, done)

    def spot_at(self, place: QPoint, paths: Sequence[str]) -> Optional[DropSpot]:
        """拖著一份 PDF 到缺譜的看譜區：放下就補上；其他的當成匯入，是 None

        Args:
            place: 滑鼠在螢幕的哪裡
            paths: 拖著什麼
        """
        is_one = len(paths) == 1 and paths[0].lower().endswith(PDF_EXTENSION)
        return self._tools.spot_at(place) if is_one and self.isVisible() and not self._on_import_page() else None

    def come_back(self, spot: Spot):
        """復原之後到改的那一首、那一列；那一首已經不在時留在現在這一首，匯入頁改到一半的留在清單上

        Args:
            spot: 改在哪裡
        """
        self.leave_cut()
        self.leave_other_piece()
        if self._core.view.piece(spot.piece_id) is None:
            self._show_piece()
        elif spot.area is Area.INFO:
            self.open_piece(spot.piece_id, spot.movement_id, spot.edition_id)
            self.open_info()
        else:
            self._show_opened()
            self.open_piece(spot.piece_id, spot.movement_id, spot.edition_id)
            self._voices.pick(spot.part_id)
        self._list_pieces()
        self._pieces.reveal()

    def show_status(self, status: CatalogStatus):
        """跟 Google 上的那一份之間有進展：正在看的那一份抄下來了就換上；還沒讀到過這個譜庫時說為什麼，不說成沒有曲目

        Args:
            status: 現在怎麼樣（Catalogs.status）
        """
        self._show_score()
        self._why_empty.set_words(
            self._trouble() if self._read_only() else beside(about(status) if status.never_read else "", self._coming_words()),
        )
        self._show_whole()
        self._twins.tell()
        self._arrivals.tell()

    def _coming_words(self) -> Words:
        """譜庫還是空的、沒登入時整理的正要放進來：說有幾首；沒有時為空字串"""
        later = self._core.arrivals.later
        return arrival_words("arrivals.later", later) if any(later) else ""

    def _show_whole(self):
        """整頁是曲目清單與它右邊的；譜庫還是空的、也沒有改到一半的匯入時，換成怎麼開始。正在切譜、挑另一首時不動"""
        is_known = not (self._core.status.never_read or self._read_only() or any(self._core.arrivals.later))
        if not self.is_cutting and not self.is_picking_other:
            self._all.setCurrentWidget(self.welcome if is_known and self._piece is None and not self._batches else self._browsing)

    def _open(self, key: Union[PieceKey, ImportDraft]):
        """點了清單的一列：譜庫的一首，或還沒匯入的一首；點的就是打開的那一首時，留在原本那個樂章"""
        if isinstance(key, ImportDraft):
            self._open_draft(key)
        elif not key.movement_id and self._piece and key.piece_id == self._piece.piece_id:
            self.open_piece(*self._piece, self._edition)
        else:
            self.open_piece(*key)

    def _list_pieces(self):
        """重寫曲目清單"""
        opened = self._import.draft if self._on_import_page() else self._piece
        self._pieces.show_pieces(self._core.view, self._drafts, opened)
        self._show_whole()

    def _write_piece(self):
        """把打開的那一首寫上樂器表與看譜，記下打開的是哪個樂章；它的譜還沒抄下來的先抄"""
        piece = self._core.view.piece(*self._piece, self._edition) if self._piece else None
        if piece is not None:
            self._piece, self._edition = PieceKey(piece.id, piece.movement.id if piece.movement else ""), piece.edition_id
            self._core.fetch_first(piece.id)
            self._voices.show_piece(piece, not piece.voices and self._other.can_copy(piece))
            self._show_score()
            if self._on_info_page():
                self._info.show_piece(self._core.view, *self._piece, self._edition)

    def _show_score(self):
        """看譜換成樂器表選到的那一列"""
        if self._voices.piece is not None:
            self._score.show_voice(self._voices.voice(), self._voices.piece.sections)

    def _show_piece(self):
        """右邊換成打開的那一首，在曲目資訊頁時留著；譜庫是空的時候說一聲"""
        if not (self._piece and self._on_info_page()):
            self._show_opened()

    def _show_opened(self):
        """右邊換成打開的那一首的樂器表與看譜；譜庫是空的時候說一聲"""
        self._right.setCurrentWidget(self._opened if self._piece else self._empty_page)

    def _on_info_page(self) -> bool:
        """右邊是曲目資訊"""
        return self._right.currentWidget() is self._info_page

    # --- 匯入 ---

    def can_import(self) -> bool:
        """現在能不能放檔案進來：譜庫改得了，也沒有正在讀或正在匯入的"""
        return not self._read_only() and self._task is None

    def take(self, paths: List[str]):
        """讀進選好或拖進來的檔案與資料夾：在匯入頁時，是正在改的那一首的就併進去（core/import_draft.py 的 more_of）；其他的另開一批

        Args:
            paths: 檔案與資料夾
        """
        if paths and self.can_import():
            joined = self._import.draft if self._on_import_page() and not self._import.draft.is_blank else None
            self._work(
                lambda watch: self._core.read_batches(paths, watch), lambda found, is_free: self._show_read(found, is_free, joined),
                "import.reading.at",
            )

    @property
    def _drafts(self) -> List[ImportDraft]:
        """還沒匯入的每一首，依放進來的先後"""
        return [draft for batch in self._batches for draft in batch.drafts]

    def _choose_files(self):
        """「選檔案…」"""
        self.take(self._picker.scores(self._window))

    def _choose_folder(self):
        """「選資料夾…」"""
        folder = self._picker.folder(self._window)
        self.take([folder] if folder else [])

    def _add_blank(self):
        """「還沒有譜，先建曲目」；已經有一列空著的就回到那一列"""
        blank = next((draft for draft in self._drafts if draft.is_blank and not draft.title.strip()), None)
        if blank is None:
            blank = ImportDraft("", ())
            self._batches.append(ImportBatch("", [blank], [MovementName()], False))
        self._open_draft(blank)
        self._pieces.reveal()

    def _show_read(self, found: ReadScores, is_free: bool, joined: Optional[ImportDraft]):
        """讀好了：打開匯入頁看第一首；人這段時間去做別的時不換頁，在上方說。略過幾個、哪幾份壓縮檔用不了也說

        Args:
            found: 讀好的
            is_free: 人沒有去做別的
            joined: 放進來的時候正在改的那一首；不在匯入頁時為 None
        """
        self._show_refused(found.refused)
        more = more_of(joined, found.batches, found.is_loose) if joined in self._drafts else None
        if more is not None:
            self._join(joined, more, found.skipped, is_free)
            return
        if not found.batches:
            if not found.refused:
                self._window.say(phrase("import.nothing"))
            return
        self._batches += found.batches
        first, *others = [draft for batch in found.batches for draft in batch.drafts]
        if is_free:
            self._open_draft(first)
            self._pieces.reveal()
        else:
            self._list_pieces()
            self._tell_read((first, *others))
        if found.skipped:
            self._window.say(phrase("import.skipped", count=found.skipped))

    def _tell_read(self, drafts: Sequence[ImportDraft]):
        """在上方說哪幾首讀好了，按了才過去"""
        self._told_read = tuple(drafts)
        words = phrase("import.read", title=drafts[0].full_title) if len(drafts) == 1 else phrase("import.read.several", count=len(drafts))
        self._window.set_notice(_READ, None)  # 上一次的先不理了，這是新的
        self._window.set_notice(_READ, Notice(words, ((phrase("import.read.open"), self._open_read),)))

    def _open_read(self):
        """按了「去看」"""
        draft = next((each for each in self._told_read if each in self._drafts), None)
        if draft is not None:
            self.wanted.emit()
            self._open_draft(draft)
            self._pieces.reveal()

    def _check_told_read(self):
        """讀好了的看過了一首，或都不在了：收走提示"""
        is_seen = self._on_import_page() and self._import.draft in self._told_read
        if self._told_read and (is_seen or not set(map(id, self._told_read)) & set(map(id, self._drafts))):
            self._told_read = ()
            self._window.set_notice(_READ, None)

    def _join(self, joined: ImportDraft, more: ImportDraft, skipped_count: int, is_free: bool):
        """讀好了：併進正在改的那一首；人去看別首了就不拉回來

        Args:
            joined: 併進哪一首
            more: 剛讀進來的
            skipped_count: 略過幾個
            is_free: 人沒有去做別的
        """
        if is_free:
            self._open_draft(joined)
            self._pieces.reveal()
        is_here = self._on_import_page() and self._import.draft is joined
        added = self._import.add(more) if is_here else joined.add(more)
        self._list_pieces()
        skipped = phrase("import.skipped", count=skipped_count) if skipped_count else ""
        self._window.say(beside(phrase("import.added", count=added), skipped) if added else phrase("import.added.none"))

    def _show_refused(self, refused: Sequence[RefusedArchive]):
        """在上方說哪幾份壓縮檔用不了、為什麼"""
        words = beside(*(phrase(f"import.refused.{each.problem.value}", name=each.name) for each in refused))
        self._window.set_notice(_REFUSED, Notice(words, urgent=True) if refused else None)

    def _open_draft(self, draft: ImportDraft, is_after_work: bool = False):
        """打開匯入頁；已經在改這一首時留在原本的地方

        Args:
            draft: 看哪一首
            is_after_work: 上一首放好了接著看的，不是人按的：人正在別的地方打字時不搶走游標
        """
        if not self.may_leave_info():
            self._list_pieces()
            return
        self.leave_cut()
        self.leave_other_piece()
        self._follow_book()
        if not self._on_import_page() or self._import.draft is not draft:
            focused = QApplication.focusWidget()
            is_typing = isinstance(focused, QLineEdit) and focused.isVisible() and not self._import.isAncestorOf(focused)
            batch = self._batch_of(draft)
            self._import.show_draft(batch, draft, not is_typing or not is_after_work)
            piece = self._moving_with(batch)
            self._import.set_from_list(self._reasons.get(id(piece)) if piece is not None else None)
            self._right.setCurrentWidget(self._importing_page)
            self._twins.tell()
        self._list_pieces()
        self._show_busy()
        self._check_told_read()

    def _follow_book(self):
        """還沒匯入的每一首照現在的樂器對照寫聲部名稱；讀檔的時候、取消之後換了的也是"""
        if any([draft.follow(self._core.view.book) for draft in self._drafts]):
            self._import.rewrite()

    def _batch_of(self, draft: ImportDraft) -> ImportBatch:
        """跟這一首一起放進來的"""
        return next(batch for batch in self._batches if draft in batch.drafts)

    def _on_import_page(self) -> bool:
        """右邊是匯入頁"""
        return self._right.currentWidget() is self._importing_page

    def _cancel_draft(self):
        """按了「取消」：不匯入這一首，同一套時是整套；搬舊的譜庫時單獨看的，改到一半的留著、回到那張清單"""
        batch, draft = self._import.batch, self._import.draft
        piece = self._moving_with(batch)
        if piece is not None:
            self._move_back(piece, ())
            return
        self._cancel(batch.drafts if batch.is_suite else [draft])

    def _cancel(self, drafts: Sequence[ImportDraft]):
        """不匯入這幾首，下方附「復原」；一起放進來的還有別首時接著看，不然回到打開的那一首"""
        batch, gone = self._import.batch, tuple(drafts)
        before, place, title = tuple(batch.drafts), self._batches.index(batch), gone[0].title.strip()
        if len(gone) == 1 and batch.is_suite:
            title = gone[0].full_title
        self._window.set_notice(_FAILED, None)
        self._window.set_notice(_REFUSED, None)
        moving = self._moving_with(batch)
        if moving is not None:
            moving.put_aside(gone)
        self._drop(gone, gone)
        if batch.drafts:
            self._open_draft(batch.drafts[min(before.index(gone[0]), len(batch.drafts) - 1)])
        else:
            self._show_piece()
            self._list_pieces()
            self._show_busy()
            self._focus_opened()
        if title or not gone[0].is_blank:
            self._window.say(
                phrase("import.cancelled", title=title) if title else phrase("import.cancelled.untitled"),
                undo=lambda: self._bring_back(batch, before, gone, place),
            )

    def _focus_opened(self):
        """鍵盤到樂器表；譜庫還是空的時候到怎麼開始的第一顆按鈕"""
        if self._all.currentWidget() is self.welcome:
            self.welcome.focus_first()
        else:
            self._voices.focus_list()

    def _bring_back(self, batch: ImportBatch, before: Sequence[ImportDraft], gone: Sequence[ImportDraft], place: int):
        """復原「取消」：改到一半的樣子都還在

        Args:
            batch: 那一批
            before: 取消之前的每一首
            gone: 取消的是哪幾首
            place: 那一批原本在第幾個
        """
        if gone != self._put_away:
            return  # 解開的壓縮檔已經刪掉了
        batch.put_back(gone, before)
        moving = self._moving_with(batch)
        if moving is not None:
            moving.take_back(gone)
        if batch not in self._batches:
            self._batches.insert(place, batch)
        self._put_away = ()
        self._open_draft(gone[0])
        self._window.say(phrase("window.undone"))

    def _drop(self, drafts: Sequence[ImportDraft], put_away: Tuple[ImportDraft, ...] = ()):
        """這幾首匯入好了，或不要了；為它們解開的壓縮檔也刪掉

        Args:
            drafts: 哪幾首
            put_away: 還可能要拿回來的，解開的先留著
        """
        for draft in list(drafts):
            self._batch_of(draft).remove(draft)
        self._batches = [batch for batch in self._batches if batch.drafts]
        self._put_away = put_away
        self.clear_unpacked()
        self._check_told_read()

    def clear_unpacked(self):
        """刪掉用不到的解開的壓縮檔；正在讀的還沒有人說用不用得到，讀完再看"""
        if self._task is None:
            self._core.keep_unpacked([*self._drafts, *self._put_away])

    def _import_order(self, order: ImportOrder):
        """按了「匯入譜庫」：抄進譜庫，做完看一起放進來的下一首，沒有時打開放好的那一首；人已經去看別首時不拉回來。已經有事在做時不做"""
        if self._task is not None:
            return
        self._importing, batch, turns = order.drafts, self._import.batch, self._core.turns
        title, is_blank = order.drafts[0].title.strip(), order.drafts[0].is_blank
        is_suite, count = batch.is_suite, len([draft for draft in order.drafts if draft.movement.strip()])
        moving = self._moving_with(batch)
        passed, seen = (moving.left_out, moving.seen) if moving is not None else ((), {})

        def done(placed: Tuple[Placed, ...]):
            """放好了"""
            is_here = self._on_import_page() and self._import.draft in order.drafts
            self._drop(order.drafts)
            if not is_here:
                self._list_pieces()
            elif batch.drafts:
                self._open_draft(batch.drafts[0], is_after_work=True)
            elif moving is not None:
                self._move_back(moving, placed)
            else:
                self.open_piece(placed[0].piece_id, next(filter(None, placed[0].movement_ids), ""), placed[0].edition_id)
                combined = self._voices.piece.combined
                if combined:  # 還沒切的，接著就是切它
                    self._voices.pick(combined[0].part_id)
                self._list_pieces()
                self._pieces.reveal()
                self._voices.focus_list()
            if self._core.turns == turns:
                self._window.say(phrase("import.done.same"))
                return
            self._window.say(
                phrase("import.blank.done", title=title) if is_blank
                else phrase("import.done.several", count=len(placed)) if len(placed) > 1
                else phrase("import.done.suite", title=title, count=count) if is_suite else phrase("import.done", title=title),
                undoable=True,
            )
        if is_blank:
            wanted = order.drafts[0].wanted
            self._work(
                lambda _watch: (Placed(self._core.create_piece(wanted.title, wanted.composer, wanted.arranger), "", ()),),
                lambda placed, _is_free: done(placed),
            )
        else:
            self._work(
                lambda watch: self._core.import_pieces(order.suites, watch, passed, seen), lambda placed, _is_free: done(placed), "import.importing.at",
            )

    # --- 搬舊的譜庫（ui/app/old_library_page.py） ---

    def look_into(self, piece: OldPiece, reason: Callable[[], Words]):
        """單獨看搬進來的一首：跟平常匯入一首一樣改、一樣放，看完回到那張清單（moved_back）

        Args:
            piece: 哪一首
            reason: 現在還為什麼要看一下，匯入頁自己看不出來的那幾種
        """
        if piece not in self._moving:
            self._moving.append(piece)
        self._reasons[id(piece)] = reason
        if piece.batch not in self._batches:
            self._batches.append(piece.batch)
        self._show_piece()  # 離開匯入頁再進來，才會重新寫這一首
        self._open_draft(piece.batch.drafts[0])
        self._pieces.reveal()

    def give_back(self):
        """人自己回到那張清單了：單獨看的那幾首不再留在曲目清單上，改到一半的都在；正在放進去的等它做完"""
        for piece in [each for each in self._moving if not set(self._importing) & set(each.batch.drafts)]:
            self._take_out(piece)

    @property
    def importing(self) -> Tuple[ImportDraft, ...]:
        """正在放進譜庫的那幾首"""
        return self._importing

    def import_old(
        self, pieces: Sequence[OldPiece], suites: Sequence[Sequence[PieceImport]],
        done: Callable[[Sequence[Union[Placed, Exception]]], Any],
    ):
        """把舊的譜庫裡勾著的一次放進去；已經有事在做時不做

        Args:
            pieces: 哪幾首
            suites: 要放什麼（Verdict.suites）
            done: 做成之後以每一首放到哪裡、或為什麼沒有放呼叫（CatalogCore.import_each）
        """
        if not self.can_import() or not suites:
            return
        self._importing = tuple(draft for piece in pieces for draft in piece.batch.drafts)
        passed = [content for piece in pieces for content in piece.left_out]
        seen = {path: content for piece in pieces for path, content in piece.seen.items()}
        self._work(
            lambda watch: self._core.import_each(suites, watch, passed, seen), lambda found, _is_free: done(found), "import.importing.at",
        )

    def _moving_with(self, batch: ImportBatch) -> Optional[OldPiece]:
        """這一批是搬舊的譜庫時單獨看的哪一首；不是時為 None"""
        return next((piece for piece in self._moving if piece.batch is batch), None)

    def _move_back(self, piece: OldPiece, placed: Sequence[Placed]):
        """看完了，回到那張清單"""
        self._take_out(piece)
        self._window.set_notice(_FAILED, None)
        self.moved_back.emit(piece, placed)

    def _take_out(self, piece: OldPiece):
        """不再留在曲目清單上"""
        self._moving.remove(piece)
        self._reasons.pop(id(piece), None)
        self._batches = [batch for batch in self._batches if batch is not piece.batch]
        if self._on_import_page() and self._import.batch is piece.batch:
            self._show_piece()
        self._list_pieces()
        self._show_busy()

    # --- 別台電腦也加了同一首（ui/app/twin_desk.py） ---

    def open_twin(self):
        """打開來選是哪一種；沒有要選的時候不做"""
        self._twins.open()

    def _come_to(self, piece_id: str, movement_id: str, edition_id: str) -> bool:
        """從別頁或上方的提示打開一首，曲目是空字串時只到這一頁來；打的字寫不進這台電腦時留在曲目資訊，回傳 False"""
        self.wanted.emit()
        if not self.may_leave_info():
            return False
        if piece_id:
            self.open_piece(piece_id, movement_id, edition_id)
        else:
            self.leave_cut()
            self.leave_other_piece()
        self._list_pieces()
        return True

    def _come_back_from_twin(self):
        """選好了，或之後再選：回到打開的那一首"""
        self._show_piece()
        self._voices.focus_list()

    @property
    def arrivals(self) -> ArrivalDesk:
        """沒登入時整理的併進來，跟人說的"""
        return self._arrivals

    def _bring_waiting(self, work: Callable[[Watch], Any]) -> bool:
        """在背景把沒登入時整理的再放一次；正在讀檔或匯入時回傳 False，什麼都不做。沒放成的原因由 ArrivalDesk 說"""
        if not self.can_import():
            return False
        self._work(work, lambda _done, _is_free: None, failed=lambda _error: self._arrivals.tell())
        return True

    def _tell_failure(self, error: Exception):
        """在上方說沒做成的原因"""
        self._window.set_notice(_FAILED, Notice(self._failure(error), urgent=True))

    # --- 挑另一首 ---

    @property
    def is_picking_other(self) -> bool:
        """正在挑另一首：把譜移過去，或抄它的樂器表"""
        return self._all.currentWidget() is self._other.page

    def _open_move(self, part_id: str):
        """選了「移到別首…」：整頁換成挑另一首，先只勾這一份"""
        self._all.setCurrentWidget(self._other.page)
        self._other.page.start_move(self._voices.piece.place, part_id)

    def _open_copy(self):
        """按了「從別首複製」"""
        self._all.setCurrentWidget(self._other.page)
        self._other.page.start_copy(self._voices.piece.place)

    def leave_other_piece(self):
        """離開挑另一首，回到樂器表與看譜，焦點放回樂器表"""
        if self.is_picking_other:
            self._all.setCurrentWidget(self._browsing)
            self._show_whole()
            self._write_piece()
            self._voices.focus_list()

    def _show_place(self, place: SheetPlace, part_id: str):
        """打開一處，選到一列"""
        self._show_opened()
        self.open_piece(*place)
        self._voices.pick(part_id)
        self._pieces.reveal()

    # --- 切譜 ---

    @property
    def is_cutting(self) -> bool:
        """正在切譜那一頁"""
        return self._all.currentWidget() is self._cut

    @property
    def cut(self) -> CutPage:
        """切譜那一頁"""
        return self._cut

    def _open_cut(self, voice: VoiceEntry):
        """按了「切譜」：整頁換成切譜；前一次切好的還在收下時先說一聲，不打開"""
        if self._cutting is not None:
            self._window.say(phrase("cut.busy", title=self._cutting_title))
            return
        own = self._core.cuts.source_path(voice.part_id) == self._core.score_path(voice.md5) and not voice.is_combined
        name = voice_words(voice) if own else self._core.cuts.source_name(voice.part_id) or phrase("library.combined")
        self._all.setCurrentWidget(self._cut)
        self._cut.open(voice.part_id, self._voices.piece.full_title, name)
        self.cut_changed.emit()

    def leave_cut(self):
        """離開切譜，回到樂器表與看譜；改到一半的記著，再按「切譜」接著改"""
        if self.is_cutting:
            self._cut.leave()
            self._all.setCurrentWidget(self._browsing)
            self._show_whole()
            self._write_piece()
            self.cut_changed.emit()

    def _cancel_cut(self, draft: Optional[CutDraft]):
        """按了「取消」：焦點放回樂器表，鍵盤才接得下去；丟掉的切法還拿得回來

        Args:
            draft: 丟掉的切法；沒有改過時為 None
        """
        self.leave_cut()
        self._voices.focus_list()
        if draft is not None:
            self._window.say(phrase("cut.cancelled"), undo=lambda: self._resume_cut(draft))

    def _resume_cut(self, draft: CutDraft):
        """「取消」之後按了「復原」：接著改剛剛丟掉的切法"""
        self.leave_cut()  # 又打開來切了的先記下，再換成拿回來的
        draft = self._core.cuts.current(draft)
        if draft is None:
            self._window.say(phrase("cut.gone"))
            return
        self._core.cuts.keep(draft)
        self.open_piece(draft.piece_id, draft.movement_id, self._core.view.edition_of(draft.part_id))
        self._voices.pick(draft.part_id)
        self._open_cut(self._voices.voice())

    def _lose_cut(self):
        """要切的已經不在了，例如別台電腦切好了"""
        self.leave_cut()
        self._window.say(phrase("cut.gone"))

    def _take_cut(self, draft: CutDraft):
        """按了「切好」：在背後切出檔案、改譜庫，做完選到第一份；人已經去看別的時不拉回來，沒切好照樣說"""
        title = self._cutting_title = self._cut.title
        def take() -> Tuple[int, int]:
            """在背後收下；連同做完時改過幾次，之後又改了別的才認得出來"""
            return self._core.take_cut(draft), self._core.turns
        task = self._cutting = BackgroundTask(lambda _should_cancel, _report: take(), self)
        self._cut.set_busy(True)

        def settle(notice: Optional[Notice]):
            """做完了；沒做成的在上方說原因，切法都還在"""
            self._cutting = None
            task.deleteLater()
            self._window.set_notice(_NOT_CUT, notice)

        def finished(result: Tuple[int, int]):
            """切好了"""
            count, turns = result
            settle(None)
            if self.is_cutting:
                first = next(iter(draft.cutting.kept([voice.part_id for voice in self._cut.voices_there()])))
                self.open_piece(draft.piece_id, draft.movement_id, self._core.view.edition_of(first))
                self._voices.pick(first)
                self._voices.focus_list()
            else:
                self._write_piece()  # 按鈕與那一列不再寫切到一半
            self._cut.set_busy(False)
            self._window.say(phrase("cut.done", count=count), undoable=self._core.turns == turns)

        def failed(_message: str):
            """沒切好：要切的或分到頁的聲部不在了，或檔案、磁碟的問題"""
            error = task.error
            why = why_not_stored(error) if isinstance(error, OSError) else str(error)
            settle(None if isinstance(error, NotThere) else Notice(phrase("cut.failed", title=title, error=why), urgent=True))
            self._cut.set_busy(False)
            if self.is_cutting:
                self._cut.refresh()
            if isinstance(error, NotThere):
                is_there = self._core.cuts.current(draft) is not None
                self._window.say(phrase("cut.voice_gone", title=title) if is_there else phrase("cut.gone"))
        task.finished.connect(finished)
        task.failed.connect(failed)
        task.start()

    # --- 背景的事 ---

    def _work_on_score(self, work: Callable[[], Any], done: Callable[[Any], Any], failed: Callable[[Exception], Any]) -> bool:
        """在背景換一份譜；正在讀別的檔時回傳 False，什麼都不做"""
        if not self.can_import():
            return False
        self._work(lambda _watch: work(), lambda result, _is_free: done(result), failed=failed)
        return True

    def _work(
        self, work: Callable[[Watch], Any], done: Callable[[Any, bool], Any], words: str = "",
        failed: Optional[Callable[[Exception], Any]] = None,
    ):
        """在背景做一件事，一次一件；沒做成時在上方說原因，做成了就收走

        Args:
            work: 要做的事
            done: 做成之後呼叫：（它的回傳值，人這段時間沒有去做別的）
            words: 做得久時在上方說做到第幾份的字串鍵；省略時不說，也停不下來
            failed: 沒做成時以原因呼叫；省略時是匯入的，由這裡說
        """
        task = self._task = LongWork(work, self._window, words, self)

        def settle(notice: Optional[Notice]) -> bool:
            """做完了，可以做下一件

            Returns:
                人選了「做完再關」
            """
            closing, self._closing = self._closing, _Closing.NO
            self._task, self._importing = None, ()
            task.end()
            task.deleteLater()
            self._window.set_notice(_CLOSING, None)
            if failed is None:
                self._window.set_notice(_FAILED, notice)
            self._show_busy()
            return closing is _Closing.WHEN_DONE

        def finished(result: Any):
            """做成了"""
            close = settle(None)
            done(result, not task.was_busy)
            self.clear_unpacked()
            if close:
                self._window.close_when_sent()

        def stopped(_message: str):
            """沒做成；人自己停下來的說一聲就好"""
            error = task.error
            is_told = failed is None and not isinstance(error, Stopped)
            settle(Notice(self._failure(error), urgent=True) if is_told else None)
            self.clear_unpacked()
            if failed is not None:
                failed(error)
            elif not is_told:
                self._window.say(phrase("import.stopped"))
        task.finished.connect(finished)
        task.failed.connect(stopped)
        task.start()
        self._show_busy()

    def _failure(self, error: Exception) -> Phrase:
        """沒匯入的原因"""
        if isinstance(error, (PieceExists, NotThere)):  # 選好之後譜庫變了，匯入頁會重新問
            return phrase("import.changed", title=self._importing[0].title.strip())
        return phrase("import.failed", error=why_not_stored(error) if isinstance(error, OSError) else str(error))

    def _show_busy(self):
        """「匯入」與匯入頁現在按得下去什麼"""
        reading = self._task is not None and not self._importing
        self._pieces.set_import(self.can_import(), reading)
        self.welcome.set_state(self.can_import())
        self._import.set_state(self._import.draft in self._importing, self._task is not None)
        self.can_import_changed.emit()

    # --- 換譜庫、關閉視窗 ---

    def may_switch(self) -> bool:
        """現在能不能換另一個譜庫：正在讀檔、匯入或切譜時先不換"""
        return self._task is None and self._cutting is None

    def save_turned(self) -> bool:
        """轉到一半的譜先存好，匯出的才是轉好的；存不下來時是 False，在上方說了"""
        return self._tools.save_turned()

    def is_turned_safe(self) -> bool:
        """轉到一半的譜先存好；現在換譜庫會弄丟時是 False，在上方說了"""
        return self._tools.is_turned_safe()

    def leave(self) -> List[ImportBatch]:
        """要換成另一個譜庫的頁了：不再聽原本的譜庫，交出還沒匯入的"""
        self.stop()
        self._twins.stop()
        self._arrivals.stop()
        self._window.set_notice(_READ, None)
        return [batch for batch in self._batches if self._moving_with(batch) is None]  # 舊的譜庫會重新讀一次

    def may_close(self) -> bool:
        """視窗現在能不能關：正在匯入時先留著，寫出來讓人選；再按一次關閉就直接關。系統要關機時不擋。打到一半的先存好"""
        self._info.save()
        if not self._tools.may_close():
            return False
        if not self._importing or self._closing is not _Closing.NO or QGuiApplication.instance().isSavingSession():
            return True
        self._closing = _Closing.ASKED
        self._window.set_notice(_CLOSING, Notice(self._closing_words("import.closing"), (
            (phrase("import.closing.wait"), self._close_when_done), (phrase("import.closing.now"), self._window.close),
        ), urgent=True))
        return False

    def _closing_words(self, key: str) -> Phrase:
        """關視窗時還沒匯入完的是哪一首；一次放好幾首時寫幾首

        Args:
            key: 只有一首時的字串鍵；好幾首的是它加上 .several
        """
        titles = {id(draft.about): draft.title.strip() for draft in self._importing}
        return phrase(key, title=next(iter(titles.values()))) if len(titles) == 1 else phrase(f"{key}.several", count=len(titles))

    def _close_when_done(self):
        """選了「做完再關」"""
        self._closing = _Closing.WHEN_DONE
        self._window.set_notice(_CLOSING, Notice(
            self._closing_words("import.closing.waiting"),
            ((phrase("import.closing.now"), self._window.close),),
        ))

    def stop(self):
        """視窗關了：讀到一半的等它停下；匯入到一半的是人選了不等，下次打開會說哪一首沒放進來

        切到一半的記下來，下次接著改；正在收下的等它做完，等不到時切法也還在。
        """
        self._tools.stop()
        self._stop_listening()
        self.library.stop()
        self.leave_cut()
        if self._cutting is not None:
            self._cutting.wait(CLOSE_WAIT_SECONDS)
            self._cutting.abandon()
        if self._task is not None:
            if not self._importing:
                self._task.cancel()
                self._task.wait(CLOSE_WAIT_SECONDS)
            self._task.abandon()

    # --- 譜庫打不開 ---

    def _read_only(self) -> bool:
        """這次不能改譜庫"""
        return self._core.trouble is not None and self._core.trouble.read_only

    def _trouble(self) -> Phrase:
        """打開譜庫時出了什麼事；有事時才呼叫"""
        trouble = self._core.trouble
        return {
            TroubleKind.SET_ASIDE: phrase("library.trouble.set_aside", path=trouble.path),
            TroubleKind.NEWER: phrase("library.trouble.newer"),
            TroubleKind.UNREADABLE: phrase("library.trouble.unreadable", error=trouble.error),
        }[trouble.kind]

    # --- 版面 ---

    def _fold(self, folded: bool):
        """收起譜，樂器表撐滿；或再打開。焦點在收起來的那一塊時，到換它回來的那顆按鈕

        Args:
            folded: 收起來
        """
        focused = QApplication.focusWidget()
        moving = focused is self._unfold or (focused is not None and self._score.isAncestorOf(focused))
        self._score.setVisible(not folded)
        self._unfold.setVisible(folded)
        self._pieces.stretch_neighbor(folded)
        if moving and folded:
            self._unfold.setFocus()
        elif moving:
            self._score.focus_fold()

    def _arrange(self):
        """曲目清單在左；右邊是樂器表與看譜、匯入頁，或還沒有曲目。清單收著時，緊鄰它的上面多一排「曲目清單」"""
        self._opened, sides = QWidget(), QHBoxLayout()
        sides.setContentsMargins(0, 0, 0, 0)
        sides.setSpacing(0)
        sides.addWidget(self._pieces.beside(self._voices, "base", (look.SHEET_WIDTH, look.SHEET_NARROW)))
        sides.addWidget(self._score, 1)
        self._opened.setLayout(sides)
        self._right = QStackedWidget()
        self._importing_page = self._pieces.beside(self._import, "list")
        self._info_page = self._pieces.beside(self._info, "list")
        self._empty_page = self._pieces.beside(self._empty, "list")
        twin_page = self._pieces.beside(self._twins.page, "list")
        for page in (self._empty_page, self._opened, self._importing_page, self._info_page, twin_page):
            self._right.addWidget(page)
        self._twins.put_in(self._right, twin_page)
        self._browsing, both = _Browsing(self._pieces.fit), QHBoxLayout()
        both.setContentsMargins(0, 0, 0, 0)
        both.setSpacing(0)
        both.addWidget(self._pieces)
        both.addWidget(self._right, 1)
        self._browsing.setLayout(both)
        self._all = QStackedWidget()  # 切譜、挑另一首時只留那一頁，譜庫還是空的時候只有怎麼開始
        for page in (self._browsing, self._cut, self._other.page, self.welcome):
            self._all.addWidget(page)
        whole = column()
        whole.addWidget(self._all)
        self.setLayout(whole)
