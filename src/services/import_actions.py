# -*- coding: utf-8 -*-
"""
譜庫核心的匯入：CatalogCore 的一部分，分開放才看得完

讀檔與解開壓縮檔在 services/import_reader.py，跟譜庫裡同名的要不要問在 core/catalog_namesakes.py（經 CatalogView.question），
改哪幾列在 core/catalog_import.py。

使用範例：
    read = core.read_batches(["/home/me/四季.zip"])
    batch, = read.batches
    asked = core.view.question(batch.drafts[0].wanted, batch.drafts[0].about.choice)
    placed, = core.import_pieces([batch.chosen(asked.answer)])          # 整套一次放好，算一步
    core.keep_unpacked([])                                              # 沒有還沒匯入的了
    core.create_piece("彝族舞曲", "王惠然")                              # 還沒有譜的
"""
from dataclasses import replace
from types import MappingProxyType
from typing import TYPE_CHECKING, Collection, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from core.catalog_constants import SHEET_PIECES
from core.catalog_edits import SheetEdits
from core.catalog_import import PieceExists, PieceImport, Placed, create_piece, place_import
from core.catalog_namesakes import Answer, Choice, Question, Way, in_rows
from core.catalog_steps import Spot
from core.catalog_twins import (
    Difference, DifferencePlace, Twin, Undecided, differences, next_question, open_twins, plain_answer, settle_twin,
)
from core.disk_words import is_full
from core.import_draft import ImportDraft
from core.instrument_book import book_of
from core.old_library import Known, known_contents
from core.score_edits import OnHuaXia
from core.voice_edits import NotThere
from services.import_reader import ImportReader, ReadScores
from services.local_catalog import Importing
from services.old_library import OldReading
from services.watch import Watch

if TYPE_CHECKING:
    from services.catalog_core import CatalogCore


class FileChanged(OSError):
    """讀過之後檔案換過了，不是人看到的那一份"""


class ImportActions:
    """譜庫核心的匯入"""

    @property
    def reader(self: "CatalogCore") -> ImportReader:
        """讀使用者選的檔、資料夾與壓縮檔，還沒放進譜庫"""
        return ImportReader(self._files, self._archives, self.view.book)

    def read_batches(self: "CatalogCore", paths: Sequence[str], watch: Watch = Watch()) -> ReadScores:
        """讀進使用者選的，分成一首一首、一套一套

        Args:
            paths: 檔案、資料夾與壓縮檔
            watch: 讀到第幾份，人要不要停

        Raises:
            OSError: 有資料夾讀不到，或選的檔已經不在
            Stopped: 人說要停
        """
        return self.reader.read_all(paths, watch)

    def keep_unpacked(self: "CatalogCore", drafts: Collection[ImportDraft]) -> None:
        """刪掉已經用不到的解開的壓縮檔；正在讀的不動，讀好了而還沒收下的要由呼叫的人先等收下

        Args:
            drafts: 還沒匯入的
        """
        self._archives.keep_only([file.file.path for draft in drafts for file in draft.files])

    def read_old(self: "CatalogCore", folder: str) -> OldReading:
        """開始讀一整個舊的譜庫；讀的人不用了要 close，之後 keep_unpacked 才清得掉解開的壓縮檔"""
        return OldReading(self._files, self._archives, folder, self.view.book)

    @property
    def known(self: "CatalogCore") -> Known:
        """譜庫裡有過哪些內容，看得出一個檔是不是放過了；譜庫沒有變時是同一份"""
        state = self._state
        if self._known_of is None or self._known_of[0] is not state:
            self._known_of = state, known_contents(state)
        return self._known_of[1]

    def import_piece(self: "CatalogCore", chosen: PieceImport) -> str:
        """把一首連同譜放進譜庫，回傳曲目的編號；其他同 import_pieces"""
        return self.import_pieces([[chosen]])[0].piece_id

    def import_pieces(
        self: "CatalogCore", suites: Sequence[Sequence[PieceImport]], watch: Watch = Watch(), passed: Collection[str] = (),
        seen: Mapping[str, str] = MappingProxyType({}),
    ) -> Tuple[Placed, ...]:
        """把好幾首連同譜放進譜庫，算一步；使用者的檔只讀

        全部放好或全部沒放：沒做成時譜庫維持原本的樣子，這次抄進來的譜檔也刪掉，不佔空間。做到一半關掉或當掉的，下次打開由
        unfinished 說。

        Args:
            suites: 每一首要放什麼；同一套的樂章在同一個裡面
            watch: 抄到第幾份，人要不要停；停的時候一首都沒放
            passed: 搬舊的譜庫時，人說不要的檔的內容（OldPiece.left_out）
            seen: 讀的時候每個檔的內容（檔的位置 → MD5），之後換過的不放；沒有寫的不核對

        Returns:
            各放到哪裡了

        Raises:
            PieceExists: 譜庫已經有同名的一首，還沒問，或問過之後譜庫又變了
            NotThere: 選的那一首、那個版本已經不在
            CatalogReadOnly: 這次不能改譜庫
            OSError: 有檔讀不到、換過了（FileChanged），或寫不進這台電腦
            Stopped: 人說要停
        """
        return self._import(suites, watch, passed, seen, takes_what_it_can=False)

    def import_each(
        self: "CatalogCore", suites: Sequence[Sequence[PieceImport]], watch: Watch = Watch(), passed: Collection[str] = (),
        seen: Mapping[str, str] = MappingProxyType({}),
    ) -> Tuple[Union[Placed, Exception], ...]:
        """同 import_pieces，但一首放不進去不擋其他的；放得進去的算一步。磁碟放不下了，前面抄好的照樣放

        Returns:
            各放到哪裡了；沒有放的是為什麼：讀不到、換過了、放不下（OSError），選好之後譜庫又變了（PieceExists、NotThere）

        Raises:
            CatalogReadOnly, Stopped: 同 import_pieces
            OSError: 寫不進這台電腦，一首都沒放
        """
        return self._import(suites, watch, passed, seen, takes_what_it_can=True)

    def _import(
        self: "CatalogCore", suites: Sequence[Sequence[PieceImport]], watch: Watch, passed: Collection[str], seen: Mapping[str, str],
        takes_what_it_can: bool,
    ) -> Tuple[Union[Placed, Exception], ...]:
        """import_pieces 與 import_each 的內裡；takes_what_it_can 是放不進去的跳過"""
        self._check_writable()
        titles = tuple(suite[0].title for suite in suites)
        wanted = [list(dict.fromkeys(path for each in suite for path in each.paths)) for suite in suites]
        places = {path: place for place, path in enumerate(dict.fromkeys(path for paths in wanted for path in paths), start=1)}
        contents: Dict[str, str] = {}
        new: List[str] = []
        failed: Dict[int, Exception] = {}

        def keep(paths: Sequence[str]) -> None:
            """把一首的每一份抄進來"""
            for path in paths:
                watch.tell(places[path], len(places))
                if path in contents:
                    continue
                self._archives.unpack_these([path])
                try:
                    contents[path], is_new = self._store.keep(path)
                finally:
                    self._archives.put_away([path])
                if is_new:
                    new.append(contents[path])
                if contents[path] != seen.get(path, contents[path]):
                    raise FileChanged(path)

        def place(edits: SheetEdits) -> Tuple[Union[Placed, Exception], ...]:
            """放進每一首；丟出例外的那一首什麼都還沒改（place_import）"""
            found: List[Union[Placed, Exception]] = []
            for number, suite in enumerate(suites):
                try:
                    found.append(failed.get(number) or place_import(edits, suite, contents))
                except (PieceExists, NotThere) as error:
                    if not takes_what_it_can:
                        raise
                    found.append(error)
            return tuple(found)

        def spot(found: Sequence[Union[Placed, Exception]]) -> Spot:
            """第一首放在哪裡"""
            first = next((each for each in found if isinstance(each, Placed)), None)
            return Spot(piece_id=first.piece_id, movement_id=first.movement_ids[0]) if first else Spot()
        with self._holding(), self.one_step():
            try:
                self._store.begin_import(Importing(titles))
                for number, paths in enumerate(wanted):
                    before = len(new)
                    try:
                        keep(paths)
                    except OSError as error:
                        if not takes_what_it_can or is_full(error) and len(failed) == number:  # 一首都放不下
                            raise
                        failed[number] = error
                        if is_full(error):  # 放不下的那一首讓出來，前面的才寫得進譜庫
                            self._discard_unused(new[before:])
                            failed.update({later: error for later in range(number, len(suites))})
                            break
                self._store.begin_import(Importing(titles, tuple(contents.values())))
                found = self._change(place, spot, lambda state: replace(state, passed=state.passed | frozenset(passed)))
            except Exception:
                self._discard_unused(new)
                self._store.end_import()
                raise
            if any(isinstance(each, Exception) for each in found):
                self._discard_unused(new)
        self._store.end_import()
        return found

    def create_piece(self: "CatalogCore", title: str, composer: str = "", arranger: str = "") -> str:
        """先建一首還沒有譜的，回傳曲目的編號；之後匯入同名的會直接放進去

        Raises:
            PieceExists: 譜庫已經有同名、分不出來的一首
            ValueError: 沒有曲名
            CatalogReadOnly: 這次不能改譜庫
            OSError: 寫不進這台電腦
        """
        if not title.strip():
            raise ValueError("a piece needs a title")
        return self._change(
            lambda edits: create_piece(edits, title, composer, arranger), lambda piece_id: Spot(piece_id=piece_id),
        )

    # --- 兩台都離線加了同一首 ---

    @property
    def twins(self: "CatalogCore") -> Tuple[Twin, ...]:
        """跟譜庫裡的同名、還沒說是哪一種的：這台電腦加的、別台也加了的，與沒登入時整理的（Twin.is_arriving）"""
        return (*open_twins(self._state.twins, self._state.rows), *self.arrivals.asked)

    def twin_question(
        self: "CatalogCore", twin: Twin, choice: Choice, composer: str = "", arranger: str = "", answers: Sequence[Answer] = (),
    ) -> Question:
        """要問什麼、答了沒有

        Args:
            twin: 哪一首
            choice: 人選到哪裡了
            composer: 只是同名時的作曲家
            arranger: 只是同名時的編曲者
            answers: 自己的那一首有好幾個版本時，前面幾個怎麼放；問的是下一個

        Raises:
            NotThere, PieceExists: 同 settle_twin
        """
        if not answers:
            return self.view.question(twin.wanted(composer, arranger), choice)
        return next_question(self._twin_scratch(twin.piece_id), twin.piece_id, answers, choice)

    def twin_differences(
        self: "CatalogCore", piece_id: str, answer: Answer, others: Sequence[Answer] = (),
    ) -> Tuple[Difference, ...]:
        """照選的放成同一首時，兩邊都填了而不同的，要人選留哪一個（settle_twin 的 picks）；什麼都不改

        Raises:
            NotThere, PieceExists: 同 settle_twin
        """
        return differences(self._twin_scratch(piece_id), piece_id, answer, others)

    def _twin_scratch(self: "CatalogCore", piece_id: str) -> SheetEdits:
        """試著放放看用的；沒登入時整理的那一首也看得到"""
        return self._scratch(self._mover.with_piece(self._state, piece_id) if self._is_arriving(piece_id) else self._state)

    def _is_arriving(self: "CatalogCore", piece_id: str) -> bool:
        """沒登入時整理的，還沒放進譜庫"""
        return self._mover is not None and piece_id not in self._state.rows[SHEET_PIECES] and piece_id in self._mover.source.pieces

    def settle_twin(
        self: "CatalogCore", piece_id: str, answer: Answer, composer: str = "", arranger: str = "",
        picks: Optional[Mapping[DifferencePlace, bool]] = None, others: Sequence[Answer] = (),
    ) -> Placed:
        """說好是哪一種：就是同一首的，把自己的那一首放進另一首；只是同名的，寫上作曲家或編曲者（core/catalog_twins.py）

        沒登入時整理的那一首連同它的譜檔放進譜庫，會久一點，在背景呼叫。

        Args:
            piece_id: 自己的那一首（Twin.piece_id）
            answer: 是什麼關係；有好幾個版本時是第一個的
            composer: 只是同名時的作曲家
            arranger: 只是同名時的編曲者
            picks: 兩邊不同的各用不用自己的（twin_differences）
            others: 其他的版本各怎麼放，先後同 Twin.editions

        Raises:
            NotThere: 自己的那一首、選的那一首或版本已經不在
            PieceExists: 照選的放會分不出來，或有版本還沒說怎麼放
            Undecided: 有兩邊不同的沒有選
            CatalogReadOnly: 這次不能改譜庫
            OSError: 譜檔讀不到，或寫不進這台電腦
        """
        def settle(edits: SheetEdits) -> Placed:
            """照選的放好"""
            return settle_twin(edits, piece_id, answer, composer, arranger, picks, others)
        if self._is_arriving(piece_id):
            self._check_writable()
            return self._mover.settle(piece_id, settle)
        return self._change(
            settle, lambda placed: Spot(piece_id=placed.piece_id, movement_id=next(iter(placed.movement_ids), "")),
            lambda state: replace(state, twins={mine: other for mine, other in state.twins.items() if mine != piece_id})
            if answer.way is Way.NAMESAKE else state,  # 就是同一首的，自己那一首不在就不問了；復原之後再問
        )

    def joined_into(self: "CatalogCore", piece_id: str) -> str:
        """不必問、已經併進別台加的那一首的，現在是哪一首；沒有併過的為空字串。只記到關掉為止"""
        return self._joined_twins.get(piece_id, "")

    def take_joined(self: "CatalogCore") -> Tuple[str, ...]:
        """不必問、剛併進別台加的那一首的，現在是哪幾首，跟人說一聲；拿過就不再給"""
        with self._lock:
            found, self._joined_untold = tuple(self._joined_untold), []
        return found

    def _join_plain_twins(self: "CatalogCore") -> None:
        """別台也加了同一首、不必問就知道怎麼放的（core/catalog_twins.py 的 plain_answer），直接併成一首；_lock 拿著時呼叫

        不算人做的一步：復原不會又變成兩首。

        Raises:
            OSError: 寫不進這台電腦，維持原本的樣子
        """
        for piece_id, other in self._state.twins.items():
            answer = plain_answer(in_rows(self._state.rows), book_of(self._state.rows, self._state.locale), piece_id, other)
            if answer is None:
                continue
            batch = self._scratch(self._state)
            try:
                placed = settle_twin(batch, piece_id, answer)
            except (Undecided, PieceExists, NotThere, OnHuaXia):
                continue  # 有要人選的，留著問
            twins = {mine: each for mine, each in self._state.twins.items() if mine != piece_id}
            self._keep_changed(replace(self._changed_by(self._state, batch), twins=twins))
            self._joined_twins[piece_id] = placed.piece_id
            self._joined_untold.append(placed.piece_id)
