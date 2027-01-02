# -*- coding: utf-8 -*-
"""
沒登入時整理的那一份併進接上的譜庫：什麼時候放、抄譜檔、同名的選好之後放；規則在 core/catalog_arrivals.py

來源（services/local_only.py）只讀，放好之後也留著，所以放到一半怎樣都不會少：

    - 讀到譜庫裡有什麼之後，不必問的自己放進去（ArrivalMover）：先把要用的譜檔抄過去，再把列與放過哪些（CatalogState.brought）一次
      寫進譜庫。中途當掉、關掉、換到別的譜庫、寫不進去時譜庫都沒有變，下次從頭來過；寫好了才當掉的，下次看得出放過了
    - 只自己放一次。人復原了的、同名要問的都等人（CatalogCore.arrivals），不會又自己放回來
    - 每一件都放好、送到 Google 了，過了 30 天（core/catalog_expiry.py）才清掉來源，放進來的那一步也不能再復原了

使用範例：
    core = CatalogCore(folder, files, locale, remote, arriving=Arriving(LocalOnly(local, files), home))
    core.start()
    core.take_arrived()                       # 自己放進來了多少
    [twin.title for twin in core.twins]       # 同名、要問人的也在裡面
    core.bring_waiting()                      # 人拿回去過的，再放一次
"""
import threading
from dataclasses import dataclass, replace
from typing import (
    TYPE_CHECKING, Any, Callable, ContextManager, Dict, Hashable, List, Mapping, NamedTuple, Optional, Protocol, Sequence, Set, Tuple,
)

from core.arrival_steps import INSTRUMENT, THE_REST
from core.catalog_arrivals import (
    Plan, Source, VoiceNames, first_plan, left, named_rows, reached_google, settled_plan, still_there, with_piece,
)
from core.catalog_constants import SHEET_PARTS
from core.catalog_cuts import CutDraft
from core.catalog_drive_bin import left_to_throw
from core.catalog_edits import SheetEdits
from core.catalog_import import Placed
from core.catalog_namesakes import in_rows, question
from core.catalog_rows import Rows
from core.catalog_state import CatalogState
from core.catalog_steps import Spot
from core.catalog_strange_files import known_contents
from core.catalog_thrown import Thrown
from core.catalog_twins import Twin, arriving_twin
from core.catalog_view import CatalogView
from core.disk_words import is_full
from core.locale import phrase
from services.google_link import GoogleLink, Halt, Turn
from services.jobs import Lane
from services.local_catalog import LocalCatalog
from services.local_only import Home, LocalOnly
from services.watch import Progress, Watch

if TYPE_CHECKING:
    from services.catalog_core import CatalogCore


class Arriving(NamedTuple):
    """要併進來的那一份，與這個譜庫是哪一個

    Attributes:
        local: 那一份
        home: 這個譜庫
        others_done: 也放進了別的譜庫時，那幾個都放好、滿 30 天了：來源才能清
        others: 放在哪裡的紀錄不見了時，從譜庫自己的內容看出來也放著的那幾個（譜庫目錄的 ID）
    """
    local: LocalOnly
    home: Home
    others_done: Callable[[], bool] = lambda: True
    others: Tuple[str, ...] = ()


class Counted(NamedTuple):
    """幾首曲目、幾場演出，與有沒有其他的（THE_REST：改過的樂器、社團設定、刪掉的曲目……）"""
    pieces: int = 0
    concerts: int = 0
    others: bool = False


class Arrived(NamedTuple):
    """自己放進來了多少

    Attributes:
        count: 幾首、幾場
        is_last: 它是最近的一步，從那句話復原得了；之後又改了別的、人那時已經在改而排在他改的下面、譜庫本來就都有而沒有改到什麼的不是
    """
    count: Counted
    is_last: bool


@dataclass(frozen=True)
class Arrivals:
    """沒登入時整理的，還有哪些不在這個譜庫裡；都放好了、本來就沒有的都是空的

    Attributes:
        later: 還沒放：讀到譜庫裡有什麼、抄好檔就會自己放
        asked: 譜庫有同名的，要人說是哪一種
        waiting: 人拿回去了的，再說一次才放（CatalogCore.bring_waiting）
        unreadable: 譜檔讀不到、沒有放進來的是哪幾首
        error: 寫不進這台電腦、沒有放成的原因；沒有時為 None
        progress: 正在抄第幾份譜；沒有在抄時為 None
    """
    later: Counted = Counted()
    asked: Tuple[Twin, ...] = ()
    waiting: Counted = Counted()
    unreadable: Tuple[str, ...] = ()
    error: Optional[OSError] = None
    progress: Optional[Progress] = None


class ArrivalKeeper(Protocol):
    """收下沒登入時整理的：譜庫核心"""

    @property
    def state(self) -> CatalogState:
        """譜庫現在的內容"""

    @property
    def synced(self) -> Tuple[CatalogState, Rows]:
        """現在的內容，與上次跟 Google 一樣時的那些列；兩個是同一刻的"""

    @property
    def view(self) -> CatalogView:
        """現在的內容給人看的樣子"""

    @property
    def drafts(self) -> Sequence[CutDraft]:
        """譜庫切到一半的"""

    def keep_draft(self, draft: CutDraft) -> None:
        """切到一半的帶過來"""

    def edit(self, rows: Rows, plan: Callable[[SheetEdits], Any]) -> Tuple[Rows, Any]:
        """在一份內容上做一次改動，不寫下（core/catalog_arrivals.py 的 Edit）"""

    def thrown_by(self, before: Rows, after: Rows) -> Sequence[Thrown]:
        """從一份內容到另一份，刪掉、換掉了哪幾件"""

    def holding(self) -> ContextManager[None]:
        """這一段裡抄進來的譜還沒有任何地方提到，先不清譜檔"""

    def discard_unused(self, scores: Sequence[str], turn: Optional[Turn] = None) -> None:
        """抄進來又沒有用到的譜檔刪掉；turn 是哪一輪，已經不算數的不刪"""

    def place(self, before: CatalogState, plan: Plan, turn: Optional[Turn], spot: Optional[Spot] = None) -> bool:
        """寫下放好之後的樣子；before 之後內容又變了的是 False，要重新看

        Args:
            before: 這個安排是照哪一份內容算的
            plan: 怎麼放
            turn: 哪一輪；人按了才放的為 None
            spot: 放在哪裡；省略時是第一首

        Raises:
            OSError: 寫不進這台電腦，維持原本的樣子
            Over: 這一輪不算數了
        """


class Over(Exception):
    """換到別的譜庫、關掉了：不做了"""


class ArrivalMover:
    """把那一份放進譜庫；是連線的一員（services/google_link.py 的 Member），讀到譜庫裡有什麼才開始"""

    def __init__(self, store: LocalCatalog, link: GoogleLink, keeper: ArrivalKeeper, arriving: Arriving, changed: Callable[[], None]):
        """
        Args:
            store: 這台電腦上的檔
            link: 跟 Google 之間的連線；另外呼叫它的 join 加進去
            keeper: 收下放好的：譜庫核心
            arriving: 要併進來的那一份
            changed: 抄到第幾份、沒做成了
        """
        self._store, self._link, self._keeper, self._changed = store, link, keeper, changed
        self.local, self._home, self._others_done, self._others = arriving
        self.source = self.local.source
        self._lock = threading.Lock()          # 底下幾項一起換；開始新的一輪時在連線的鎖裡面拿
        self._is_running = False
        self._skipped: Set[str] = set()        # 譜檔讀不到的那幾件，這次不放
        self._damaged: Set[str] = set()        # 內容跟檔名對不上、抄了也不是它的
        self._error: Optional[OSError] = None
        self._progress: Optional[Progress] = None
        self._arrived: Optional[Tuple[Tuple[str, ...], Counted]] = None  # 自己放進來、還沒說的：哪幾件，與算成幾首幾場
        self._twins: Dict[str, Twin] = {}      # 問過的每一首，聲部照譜庫的樂器對照寫；來源不會變，對照沒變就不必重算
        self._wording: Hashable = None         # _twins 是照哪一份對照算的
        self._noted: Mapping[str, str] = {}    # 記在來源那裡的是哪一份
        self._known: Optional[Tuple[CatalogView, tuple, Arrivals]] = None  # 上次算 standing 時的內容

    # --- 連線的一員 ---

    def begin(self) -> None:
        """新的一輪：沒放成的再試"""
        with self._lock:
            self._error, self._known = None, None
            self._skipped.clear()

    def resume(self) -> None:
        """停下來的可以再試了：跟 Google 沒有關係，不必做什麼"""

    def go_on(self) -> None:
        """還有沒看過要不要放的，而且知道譜庫裡有什麼：在背後放"""
        turn = self._link.turn
        is_known = turn.is_read or turn.halted in (Halt.OFFLINE, Halt.SIGN_IN) and bool(self._keeper.state.base)
        can_go = turn.is_current and is_known  # 先問好：拿著自己的鎖時不碰連線的
        with self._lock:
            if self._is_running or self._error or not can_go or not self._unseen():
                return
            self._is_running = True
        self._link.run(Lane.SCORES, self._work)

    def note_brought(self, base: Rows) -> None:
        """放過哪些、已經在 Google 上的，另外記在來源那裡。這台電腦上的內容壞了、重讀 Google 之後，刪掉的才不會又放一次，還沒送到的才會再放。
        核心的 _lock 拿著時呼叫；base 是上次同步時的樣子"""
        state = self._keeper.state
        if not state.brought or state.brought == self._noted:
            return
        reached = reached_google(state, base, self.source, self._noted or self.noted)
        if reached and reached != self._noted:
            self._noted = reached
            try:
                if not self.local.has_note:  # 記著的那個檔不見了、壞了：重新記
                    self.claim()
                self._store.check_open()
                self.local.note_brought(self._home.spreadsheet_id, reached)
            except OSError:
                pass  # 記不下也沒關係，下次打開再記

    @property
    def noted(self) -> Mapping[str, str]:
        """記在來源那裡的：放過哪些、已經在 Google 上的"""
        return self.local.brought_to(self._home.spreadsheet_id)

    def _unseen(self) -> List[str]:
        """還沒看過要不要放的每一件；看過的（要問的、人拿回去的）不再自己放"""
        brought = self._keeper.state.brought
        return [unit for unit in self.source.units if unit not in brought and unit not in self._skipped]

    def _work(self, turn: Turn) -> None:
        """自己放一次"""
        try:
            self._bring(self._unseen, turn)
        except OSError as error:
            if turn.is_current:
                turn.note(error, phrase("catalog.action.bring"))
        except Over:
            pass
        finally:
            with self._lock:
                self._is_running = False
        self._link.go_on()

    # --- 放進去 ---

    def bring_waiting(self, watch: Watch) -> None:
        """還沒放進來、不必問的都放，連同人拿回去過的、上次讀不到的

        Raises:
            OSError: 寫不進這台電腦，什麼都沒放
            Stopped: 人說要停
        """
        with self._lock:
            self._error = None
            self._skipped.clear()
        self._bring(lambda: [unit for unit in left(self._keeper.state, self.source) if unit not in self._skipped], None, watch)

    def _bring(self, wanted: Callable[[], List[str]], turn: Optional[Turn], watch: Watch = Watch()) -> None:
        """把這幾件放進去：先抄檔，內容沒有又變才寫下，變了就重新看一次

        Args:
            wanted: 現在要放哪幾件
            turn: 哪一輪；人按了才放的為 None
            watch: 抄到第幾份，人要不要停

        Raises:
            OSError: 寫不進這台電腦，什麼都沒放
            Stopped: 人說要停
            Over: 這一輪不算數了
        """
        new: List[str] = []
        with self._keeper.holding():
            try:
                while units := wanted():
                    before = self._keeper.state
                    plan = first_plan(before, self.source, self._keeper.edit, units, self._heard)
                    if not self._copy(plan, new, turn, watch):
                        continue
                    self._keep_drafts(plan)
                    if self._keeper.place(before, plan, turn):
                        return
            except Exception as error:
                self._keeper.discard_unused(new, turn)
                if isinstance(error, OSError):
                    with self._lock:
                        self._error = error
                raise
            finally:
                self._tell_progress(None)

    def settle(self, piece_id: str, settle: Callable[[SheetEdits], Placed]) -> Placed:
        """同名的一首，人說好是哪一種了：照選的放好

        Args:
            piece_id: 哪一首
            settle: 照選的放好（core/catalog_twins.py 的 settle_twin）

        Raises:
            NotThere, PieceExists, Undecided: 同 settle_twin
            OSError: 譜檔讀不到，或寫不進這台電腦；什麼都沒改
        """
        new: List[str] = []
        with self._keeper.holding():
            try:
                while True:
                    before, lost = self._keeper.state, self._lost_of(piece_id)
                    plan, placed = settled_plan(
                        before, self.source, self._keeper.edit, piece_id, settle, self._keeper.thrown_by, lost, self._heard,
                    )
                    self._copy(plan, new, None, Watch(), skips=False)
                    if lost != self._lost_of(piece_id):  # 抄的時候才知道壞了
                        continue
                    self._keep_drafts(plan)
                    if self._keeper.place(before, plan, None, spot=Spot(
                        piece_id=placed.piece_id, movement_id=next(iter(placed.movement_ids), ""),
                    )):
                        return placed
            except Exception:
                self._keeper.discard_unused(new)
                raise
            finally:
                self._tell_progress(None)

    def claim(self) -> None:
        """記下那一份是放進這個譜庫的；放、重做都在寫下之前先記，換到別的譜庫時才不會又放一份。核心的 _lock 拿著時呼叫：已經換成別的
        譜庫的不記，不會把後來那一個記的蓋掉

        Raises:
            OSError: 寫不進這台電腦，或已經換成別的譜庫（CatalogClosed）
        """
        self._store.check_open()
        self.local.claim(self._home, self._others)

    def _copy(self, plan: Plan, new: List[str], turn: Optional[Turn], watch: Watch, skips: bool = True) -> bool:
        """把要用的譜檔抄過來，已經有的不抄；壞掉、不見的那一份照樣放，跟在原本那裡一樣

        Args:
            plan: 怎麼放
            new: 這次才抄進來的加在裡面
            turn: 哪一輪；人按了才放的為 None
            watch: 抄到第幾份，人要不要停
            skips: 讀不到時那一件先不放；不跳過的丟出 OSError

        Returns:
            都在了；有跳過的要重新看怎麼放

        Raises:
            OSError: 寫不進這台電腦
            Over: 這一輪不算數了
        """
        store, missing = self._store, self.lacking(plan)
        for number, md5 in enumerate(missing, start=1):
            if turn is not None and not turn.is_current:
                raise Over
            watch.tell(number, len(missing))
            self._tell_progress(Progress(number, len(missing)))
            try:
                kept = store.keep(self.local.score_path(md5))
            except OSError as error:
                if not skips or is_full(error) or self.local.can_read(md5):
                    raise
                with self._lock:
                    self._skipped |= plan.needs[md5]
                return False
            if kept.md5 != md5:
                self._damaged.add(md5)
                self._keeper.discard_unused([kept.md5] if kept.is_new else [])
            elif kept.is_new:
                new.append(md5)
        return True

    def _lost_of(self, piece_id: str) -> Set[str]:
        """這一首的譜檔裡，這裡沒有、來源那邊也不見了或壞了的"""
        here = self._store.here
        contents = {row["md5"] for row in self.source.rows_of([piece_id]).get(SHEET_PARTS, {}).values()} - {""}
        return {md5 for md5 in contents if md5 not in here and (md5 in self._damaged or not self.local.has(md5))}

    def with_piece(self, state: CatalogState, piece_id: str) -> CatalogState:
        """試著放放看用的：譜庫的內容連同還沒放進來的這一首"""
        return with_piece(state, self.source, self._keeper.edit, piece_id, self._heard)

    def lacking(self, plan: Plan) -> List[str]:
        """放之前還要抄過來的譜檔"""
        here = self._store.here
        return [md5 for md5 in plan.needs if md5 not in here and md5 not in self._damaged and self.local.has(md5)]

    def _keep_drafts(self, plan: Plan) -> None:
        """切到一半的也帶過去；放進別首的不帶，那裡的樂器表不一樣。寫下內容之前先帶：之後才當掉的不會少，沒放成的打開時會拿掉"""
        for draft in plan.drafts:
            self._keeper.keep_draft(draft)

    @property
    def _heard(self) -> List[str]:
        """譜庫切到一半、新增的聲部名稱"""
        return [voice.name for draft in self._keeper.drafts for voice in draft.added]

    def note_arrived(self, plan: Plan, has_changed: bool) -> None:
        """記下自己放進來了多少，之後跟人說

        Args:
            plan: 怎麼放的
            has_changed: 改到了什麼；譜庫本來就都有的是 False，只有其他的時不必說
        """
        count = _count(plan.placed, self.source.pieces)
        if count.pieces or count.concerts or count.others and has_changed:
            self._arrived = tuple(plan.placed), count

    @property
    def _is_last(self) -> bool:
        """自己放進來、還沒說的那些，是現在最近的一步"""
        steps, found = self._keeper.state.steps, self._arrived
        if not steps or found is None:
            return False
        return {unit for unit, _into in steps[-1].brought if not unit.startswith(INSTRUMENT)} == {*found[0]}

    def _tell_progress(self, progress: Optional[Progress]) -> None:
        """抄到第幾份"""
        with self._lock:
            is_same, self._progress = self._progress == progress, progress
        if not is_same:
            self._changed()

    def discard(self) -> bool:
        """都放好、過了 30 天：來源那一份清掉

        Returns:
            清掉了。還有沒放的、還沒送到 Google 的、譜庫用到卻沒抄過來的（檔案壞了、不見了）、也放進了別的譜庫而那裡還沒好、刪不掉
            的時候是 False，留著
        """
        state, scores = self._keeper.state, self.source.scores
        parts = {part_id: row for part_id, row in state.rows[SHEET_PARTS].items() if row["md5"] in scores}
        lacks = {row["md5"] for row in parts.values()} - set(self._store.here)
        is_sent = self.noted == state.brought and all(
            row["drive_file_id"] and part_id not in state.uploads for part_id, row in parts.items()
        )
        if left(state, self.source) or lacks or not is_sent or not self._others_done() or not self.local.discard():
            return False
        self.source = Source(CatalogState.empty(""))
        return True

    # --- 現在怎麼樣 ---

    def take_arrived(self) -> Optional[Arrived]:
        """剛放進來了多少；拿過就不再給，還沒說就復原了的不說"""
        is_last, found, self._arrived = self._is_last, self._arrived, None
        brought = self._keeper.state.brought
        return Arrived(found[1], is_last) if found and all(brought.get(unit) for unit in found[0]) else None

    @property
    def is_untold(self) -> bool:
        """同 CatalogCore.is_arrival_untold"""
        return self._is_last

    @property
    def still_on_google(self) -> Tuple[str, ...]:
        """同 CatalogCore.still_on_google"""
        state, base = self._keeper.synced
        taken = [unit for unit in (*self.source.pieces, *self.source.concerts) if state.brought.get(unit) == ""]
        return tuple(self.source.name(unit) for unit in still_there(state, base, self.source, taken))

    @property
    def is_leaving(self) -> bool:
        """同 CatalogCore.is_taking_back"""
        if self.still_on_google:
            return True
        state = self._keeper.state
        left = left_to_throw(state) if "" in state.brought.values() else []
        contents = known_contents(state, [item.key for item in left if not item.is_folder])
        return any(item.is_folder or contents[item.key] & self.source.scores for item in left)

    @property
    def standing(self) -> Arrivals:
        """還有哪些不在譜庫裡"""
        with self._lock:
            state, view = self._keeper.state, self._keeper.view  # 只有傳檔的進展時 view 不換，不必重算
            now = state.brought, frozenset(self._skipped), self._error
            if self._known is None or self._known[0] is not view or self._known[1] != now:
                self._known = view, now, self._standing(state)
            return replace(self._known[2], progress=self._progress)

    def _standing(self, state: CatalogState) -> Arrivals:
        """standing 的內裡，不連同 progress；_lock 拿著時呼叫"""
        pieces = self.source.pieces
        remaining = [unit for unit in left(state, self.source) if unit not in self._skipped]
        unseen = [unit for unit in remaining if unit not in state.brought]
        seen = [unit for unit in remaining if unit in state.brought]
        find = in_rows(state.rows)
        asked = [unit for unit in seen if unit in pieces and question(find, self.source.wanted(unit)).pieces]
        names = VoiceNames(state, self.source, self._heard) if asked else None
        if names is not None and names.wording != self._wording:
            self._twins, self._wording = {}, names.wording
        for piece_id in asked:
            if piece_id not in self._twins:
                self._twins[piece_id] = arriving_twin(named_rows(self.source, names, piece_id), piece_id)
        return Arrivals(
            _count(unseen, pieces), tuple(self._twins[piece_id] for piece_id in asked),
            _count([unit for unit in seen if unit not in asked], pieces),
            tuple(self.source.title(unit) for unit in pieces if unit in self._skipped), self._error,
        )


def _count(units, pieces: Sequence[str]) -> Counted:
    """這幾件裡有幾首、幾場，有沒有其他的"""
    known = set(pieces)
    count = sum(unit in known for unit in units)
    return Counted(count, sum(unit != THE_REST for unit in units) - count, THE_REST in units)


class ArrivalActions:
    """譜庫核心的這一部分，分開放才看得完"""

    @property
    def arrivals(self: "CatalogCore") -> Arrivals:
        """沒登入時整理的，還有哪些不在這個譜庫裡"""
        return self._mover.standing if self._mover is not None else Arrivals()

    @property
    def is_arrival_untold(self: "CatalogCore") -> bool:
        """最近的那一步是自己放進來的，還沒跟人說（take_arrived）：人這時按「復原」說的是別件事"""
        return self._mover is not None and self._mover.is_untold

    @property
    def still_on_google(self: "CatalogCore") -> Tuple[str, ...]:
        """沒登入時整理的，從這個譜庫拿回去了、Google 上還留著的是哪幾首（哪幾場）：刪除還沒送到，或不知道送到了沒有"""
        return self._mover.still_on_google if self._mover is not None else ()

    @property
    def is_taking_back(self: "CatalogCore") -> bool:
        """沒登入時整理的，從這個譜庫拿回去了、還有沒從 Google 拿掉的：試算表的列、Drive 上的譜或空的資料夾；拿到哪裡了看 emptying"""
        return self._mover is not None and self._mover.is_leaving

    def take_arrived(self: "CatalogCore") -> Optional[Arrived]:
        """剛自己放進來了多少，跟人說一聲；拿過就不再給"""
        return self._mover.take_arrived() if self._mover is not None else None

    def bring_waiting(self: "CatalogCore", watch: Watch = Watch()) -> None:
        """人拿回去過的、上次沒放成的，再放一次；還沒讀到過這個譜庫時不做，看不出有沒有同名的

        Args:
            watch: 抄到第幾份，人要不要停

        Raises:
            CatalogReadOnly: 這次不能改譜庫
            OSError: 寫不進這台電腦，什麼都沒放
            Stopped: 人說要停
        """
        self._check_writable()
        if self._mover is not None and self._state.base:
            self._mover.bring_waiting(watch)
