# -*- coding: utf-8 -*-
"""
譜庫核心的換譜（連同換成壓縮過的）、移到別首、抄樂器表、刪除與找回：CatalogCore 的一部分，分開放才看得完

規則在 core/score_edits.py（改什麼）、core/score_moves.py（移到別首）與 core/catalog_take_back.py（記下什麼、怎麼拿回來）；Drive 的垃圾桶由
services/catalog_trash.py 在背後跟上。

使用範例：
    core.put_score(piece.id, "", voice.part_id, "/home/me/二胡.pdf")
    core.drop_score(voice.part_id)
    entry = core.thrown[0]
    core.bring_scores(entry.scores, lambda fetched: core.take_back(entry.mark, fetched.lost))
"""
from dataclasses import dataclass, replace
from datetime import datetime
from typing import TYPE_CHECKING, Callable, Dict, List, Optional, Sequence, Tuple

from core.catalog_constants import SHEET_EDITIONS, SHEET_LOANS, SHEET_MOVEMENTS, SHEET_PARTS
from core.catalog_cuts import carried_cuts
from core.catalog_errors import CatalogErrorKind, as_catalog_error
from core.catalog_gone_titles import rows_thrown, with_gone_titles
from core.catalog_scores import ScorePlace
from core.catalog_state import CatalogState
from core.catalog_steps import Area, Spot
from core.catalog_take_back import OldScore, ThrownEntry, brought_back, found_thrown, thrown_entries
from core.catalog_view import SheetPlace
from core.import_draft import ScoreFile
from core.locale import phrase
from core.score_edits import drop_score, put_score, remove_edition, remove_movement, remove_piece, replace_score, swap_scores
from core.score_moves import CopiedSheet, MovePlan, copied_sheet, move_scores, planned_moves
from core.voice_edits import NotThere, put_sheet
from services.catalog_trash import fetched_content
from services.google_link import Halt, Turn
from services.import_reader import probed
from services.jobs import Lane
from services.local_catalog import Kept

if TYPE_CHECKING:
    from services.catalog_core import CatalogCore


class UnreadableScore(Exception):
    """這份 PDF 打不開，不放進譜庫

    Attributes:
        file: 是哪一份、為什麼
    """

    def __init__(self, file: ScoreFile):
        """
        Args:
            file: 打不開的檔
        """
        super().__init__(file.path)
        self.file = file


class ScoreNotHere(Exception):
    """這份譜還沒抄到這台電腦上，換過去之後就沒有內容可以傳"""


class NotAsShown(Exception):
    """譜庫剛剛改了，做下去會跟人看到的不一樣，所以沒有做"""


@dataclass(frozen=True)
class Fetched:
    """向 Google 要以前的譜的結果

    Attributes:
        lost: 這台電腦與 Google 上都沒有了的
        failed: 要到一半沒做成的原因（連不上、要重新登入…）；這時哪幾份沒有了還不知道
        not_stored: 要到了，寫不進這台電腦的原因（例如磁碟滿了）；寫得進去時為 None
    """
    lost: Tuple[OldScore, ...] = ()
    failed: Optional[CatalogErrorKind] = None
    not_stored: Optional[OSError] = None


class ScoreActions:
    """譜庫核心的換譜、移到別首、抄樂器表、刪除與找回；丟得出 NotThere（已經不在）、CatalogReadOnly 與 OSError（寫不進這台電腦）"""

    def put_score(
        self: "CatalogCore", piece_id: str, movement_id: str, part_id: str, path: str, edition_id: str = "",
    ) -> str:
        """放上一份譜，或換掉原本的；使用者的檔只讀

        Args:
            piece_id: 哪一首
            movement_id: 哪個樂章；整首的為空字串
            part_id: 哪個聲部或總譜那一列；還沒有總譜那一列時為空字串，放上的是總譜
            path: 使用者的檔
            edition_id: 放上總譜時放在哪個版本；省略時是使用中的

        Returns:
            分譜的編號

        Raises:
            UnreadableScore: 打不開；原本的譜不動
        """
        self._check_writable()
        file = probed(path)
        if file.defect is not None:
            raise UnreadableScore(file)
        with self._holding(), self.one_step():
            kept = self._store.keep(path)
            try:
                return self._change(
                    lambda edits: put_score(edits, piece_id, movement_id, part_id, kept.md5, edition_id),
                    lambda placed: Spot(
                        piece_id=piece_id, movement_id=movement_id, part_id=placed, edition_id=self._told_edition(edition_id),
                    ),
                )
            except Exception:
                self._discard_unused([kept.md5] if kept.is_new else [])
                raise

    def use_compressed(self: "CatalogCore", part_id: str, source: str, path: str) -> None:
        """把一份譜換成壓縮過的；原本的在以前的譜

        Args:
            part_id: 分譜的編號
            source: 壓縮的是哪一份內容（MD5）
            path: 壓好的檔；抄進來，不搬走

        Raises:
            NotThere: 那一份已經不在，或這段時間換過了；譜維持現在的樣子
        """
        self._check_writable()
        with self._holding(), self.one_step():
            self._replace_content(part_id, source, self._store.keep(path))

    def _replace_content(self: "CatalogCore", part_id: str, source: str, kept: Kept) -> None:
        """換成從現在這一份做出來的（轉好的、壓縮過的），內容已經在這台電腦上；_holding 裡呼叫

        Args:
            part_id: 分譜的編號
            source: 從哪一份內容做的
            kept: 做好的內容；沒換成時，這次才放進來的刪掉
        """
        try:
            self._change(lambda edits: replace_score(edits, part_id, source, kept.md5), lambda _done: self._spot_of(part_id))
        except Exception:
            self._discard_unused([kept.md5] if kept.is_new else [])
            raise
        self._cuts.follow(source, kept.md5)

    def swap_scores(self: "CatalogCore", part_id: str, other_id: str) -> None:
        """兩個聲部的譜對調；其中一個缺譜時是把譜給它

        Raises:
            ScoreNotHere: 有一份還沒抄到這台電腦上，換過去之後就沒有內容可以傳
        """
        def plan(edits) -> None:
            """兩份都在才對調"""
            parts = [self._state.rows[SHEET_PARTS].get(each, {}) for each in (part_id, other_id)]
            if any(part.get("md5") and not self._has_score(part["md5"]) for part in parts):
                raise ScoreNotHere(part_id)
            swap_scores(edits, part_id, other_id)
        self._change(plan, lambda _done: self._spot_of(part_id))

    def move_scores(self: "CatalogCore", source: SheetPlace, target: SheetPlace, shown: MovePlan) -> Dict[str, str]:
        """把幾份譜移到別首，算一步；復原時回到原本那首（core/score_moves.py）

        Args:
            source: 移走的那一處
            target: 移去的那一處
            shown: 人看到的每一份會怎樣（planned_moves）

        Returns:
            原本的哪一列 → 到了那首的哪一列（分譜的編號）

        Raises:
            NotAsShown: 現在移過去會跟人看到的不一樣；哪一首已經不在、兩處是同一處也是
            ScoreNotHere: 有一份還沒抄到這台電腦上；引數是哪一份（分譜的編號）
        """
        def plan(edits) -> None:
            """跟看到的一樣才移"""
            here, there = self._view.at(source), self._view.at(target)
            part_ids = [move.part_id for move in shown.moves]
            if source == target or here is None or there is None or planned_moves(here, there, part_ids, self._view.book) != shown:
                raise NotAsShown(target.piece_id)
            for move in shown.moves:  # 補上的也要：別台還沒傳好的，移走之後那一台不再傳它
                if move.md5 and not self._has_score(move.md5):
                    raise ScoreNotHere(move.part_id)
            moved.update(move_scores(edits, shown, target))
        moved: Dict[str, str] = {}
        edition_id = self._told_edition(source.edition_id)
        self._change(
            plan, lambda _done: Spot(
                piece_id=source.piece_id, movement_id=source.movement_id, part_id=shown.moves[0].part_id, edition_id=edition_id,
            ),
            lambda state: replace(state, cuts=carried_cuts(state.cuts, self._state.rows, state.rows, moved)),
        )
        return moved

    def copy_sheet(self: "CatalogCore", source: SheetPlace, target: SheetPlace, shown: CopiedSheet) -> int:
        """還沒有樂器表的一處，抄別處的聲部與人數；譜不跟著，抄完兩處各自獨立

        Args:
            source: 抄哪一處的
            target: 放在哪一處
            shown: 人看到的會放上什麼（copied_sheet）

        Returns:
            放上幾個聲部

        Raises:
            NotAsShown: 那首剛剛改了，或這一處已經有樂器表了；哪一首已經不在也是
        """
        def plan(edits) -> int:
            """跟看到的一樣才抄"""
            there, here = self._view.at(source), self._view.at(target)
            if there is None or here is None or here.voices or copied_sheet(there) != shown:
                raise NotAsShown(source.piece_id)
            return put_sheet(edits, target.piece_id, target.movement_id, shown.voices, target.edition_id)
        return self._change(plan, lambda _count: Spot(
            piece_id=target.piece_id, movement_id=target.movement_id, edition_id=self._told_edition(target.edition_id),
        ))

    def drop_score(self: "CatalogCore", part_id: str) -> None:
        """刪掉一份譜，聲部留著，變成缺譜"""
        self._change(lambda edits: drop_score(edits, part_id), lambda _done: self._spot_of(part_id))

    def remove_piece(self: "CatalogCore", piece_id: str) -> None:
        """刪掉一首；演出與外借的紀錄留著。譜還在華夏上時丟出 OnHuaXia（core/score_edits.py），下面兩個也是"""
        self._change(lambda edits: remove_piece(edits, piece_id), lambda _done: Spot(piece_id=piece_id))

    def remove_edition(self: "CatalogCore", edition_id: str) -> None:
        """刪掉其中一個版本"""
        self._change(
            lambda edits: remove_edition(edits, edition_id),
            lambda _done: Spot(piece_id=self._state.rows[SHEET_EDITIONS][edition_id]["piece_id"]),
        )

    def remove_movement(self: "CatalogCore", movement_id: str) -> None:
        """刪掉其中一個樂章"""
        self._change(
            lambda edits: remove_movement(edits, movement_id),
            lambda _done: Spot(piece_id=self._state.rows[SHEET_MOVEMENTS][movement_id]["piece_id"], movement_id=movement_id),
        )

    def take_relinked(self: "CatalogCore") -> Tuple[ScorePlace, ...]:
        """換了譜、原本登記的檔不能動，所以另外傳了一個、連結換了的（ScoreUploads.take_relinked）；拿過就不再給"""
        return self._uploads.take_relinked() if self._uploads is not None else ()

    # --- 找回 ---

    @property
    def thrown(self: "CatalogCore") -> Tuple[ThrownEntry, ...]:
        """30 天內換掉與刪掉、還拿得回來的，新的在前"""
        state = self._state
        return thrown_entries(state.thrown, state.rows, state.locale)

    def thrown_entry(self: "CatalogCore", mark: str) -> Optional[ThrownEntry]:
        """這一件現在的樣子；已經拿回來了、過期了或放不回去時為 None"""
        return next((each for each in self.thrown if each.mark == mark), None)

    def now(self: "CatalogCore") -> datetime:
        """現在幾點，帶時區"""
        return self._now()

    def old_scores(self: "CatalogCore", part_id: str) -> Tuple[ThrownEntry, ...]:
        """一個聲部以前的譜，新的在前"""
        return tuple(entry for entry in self.thrown if entry.is_score and entry.part_id == part_id)

    def pages_of(self: "CatalogCore", md5: str) -> int:
        """一份譜有幾頁；不在這台電腦上、打不開時是 0"""
        if md5 not in self._page_counts:
            path = self._store.score_path(md5)
            if not path:
                return 0
            self._page_counts[md5] = probed(path).pages
        return self._page_counts[md5]

    def size_of(self: "CatalogCore", md5: str) -> int:
        """一份譜多大（位元組）；不在這台電腦上時是 0"""
        if md5 not in self._sizes:
            path = self._store.score_path(md5)
            if not path:
                return 0
            self._sizes[md5] = self._files.file_size(path)
        return self._sizes[md5]

    def is_current(self: "CatalogCore", part_id: str, md5: str) -> bool:
        """這份分譜還在，內容也還是這一份"""
        return bool(md5) and self._content_of(part_id) == md5

    def take_back(self: "CatalogCore", mark: str, lost: Sequence[OldScore] = ()) -> ThrownEntry:
        """拿回來，放回原本的地方；換掉的是換回去，現在那份留 30 天

        Args:
            mark: 哪一件（ThrownEntry.mark）
            lost: bring_scores 說已經沒有了的：那幾個聲部回來時是缺譜

        Returns:
            拿回來的是什麼

        Raises:
            NotThere: 已經拿回來了、過期了、放不回去，或只有一份譜而它已經沒有了
        """
        entry = self.thrown_entry(mark)
        if entry is None or entry.is_only_score and lost:
            raise NotThere(mark)

        def back(state: CatalogState) -> Tuple[CatalogState, ThrownEntry]:
            """改回去之後的內容"""
            thrown = found_thrown(state.thrown, state.rows, mark)
            rows = with_gone_titles(
                brought_back(thrown, state.rows, lost).rows, rows_thrown(state.thrown), state.locale,
            ) if thrown else state.rows
            if not thrown or thrown.score is None and thrown.row_id not in rows[thrown.sheet]:
                raise NotThere(mark)
            return replace(state, rows=rows), entry
        def spot(_done: ThrownEntry) -> Spot:
            """拿回來的在哪裡"""
            if entry.sheet == SHEET_LOANS:
                return self._at_edition(found_thrown(self._state.thrown, self._state.rows, mark).change.before["edition_id"])
            if entry.concert_id:
                return Spot(Area.PERFORMANCES, concert_id=entry.concert_id)
            return Spot(piece_id=entry.piece_id, movement_id=entry.movement_id, part_id=entry.part_id)
        return self._apply(back, spot)

    def bring_scores(self: "CatalogCore", scores: Sequence[OldScore], done: Callable[[Fetched], None]) -> None:
        """看以前的譜或拿回來之前，先讓內容都在這台電腦上：都在時馬上呼叫 done，不然在背後向 Google 要，要完在背後呼叫

        Args:
            scores: 哪幾份（ThrownEntry.scores）
            done: 收下結果；換了譜庫、重新登入時不會呼叫
        """
        wanted = [each for each in scores if each.md5 and not self._has_score(each.md5)]
        if not wanted:
            done(Fetched())
        elif self._link is None:
            done(Fetched(tuple(wanted)))
        elif not self._link.can_work:
            turn = self._link.turn  # 沒登入時還沒開始，登入過期時停著
            signed_in = turn.is_current and turn.halted is not Halt.SIGN_IN
            done(Fetched(failed=CatalogErrorKind.OFFLINE if signed_in else CatalogErrorKind.SIGN_IN))
        else:
            self._link.run(Lane.SCORES, lambda turn: done(self._bring(turn, wanted)))

    def _bring(self: "CatalogCore", turn: Turn, wanted: Sequence[OldScore]) -> Fetched:
        """一份一份向 Google 要；排隊的時候已經抄下來的不再要"""
        lost: List[OldScore] = []
        try:
            for each in wanted:
                if self._has_score(each.md5):
                    continue
                with turn.service() as service:
                    content = fetched_content(service, each.file_id, each.md5)
                if content is None:
                    lost.append(each)
                    continue
                try:
                    self._store.put(each.md5, content)
                except OSError as error:  # 是這台電腦的事，連線照常
                    turn.worked()
                    return Fetched(not_stored=error)
        except Exception as error:
            turn.note(error, phrase("catalog.action.fetch_score"))
            turn.halts(error)
            return Fetched(failed=as_catalog_error(error).kind)
        turn.worked()
        return Fetched(tuple(lost))
