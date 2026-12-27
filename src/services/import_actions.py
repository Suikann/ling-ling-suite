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
from typing import TYPE_CHECKING, Collection, Dict, List, Mapping, Optional, Sequence, Tuple

from core.catalog_import import PieceExists, PieceImport, Placed, create_piece, place_import
from core.catalog_namesakes import Answer, Way, in_rows
from core.catalog_steps import Spot
from core.catalog_twins import Difference, DifferencePlace, Twin, Undecided, differences, open_twins, plain_answer, settle_twin
from core.import_draft import ImportDraft
from core.score_edits import OnHuaXia
from core.voice_edits import NotThere
from services.import_reader import ImportReader, ReadScores
from services.local_catalog import Importing
from services.watch import Watch

if TYPE_CHECKING:
    from services.catalog_core import CatalogCore


class ImportActions:
    """譜庫核心的匯入"""

    @property
    def reader(self: "CatalogCore") -> ImportReader:
        """讀使用者選的檔、資料夾與壓縮檔，還沒放進譜庫"""
        return ImportReader(self._files, self._archives)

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

    def import_piece(self: "CatalogCore", chosen: PieceImport) -> str:
        """把一首連同譜放進譜庫，回傳曲目的編號；其他同 import_pieces"""
        return self.import_pieces([[chosen]])[0].piece_id

    def import_pieces(
        self: "CatalogCore", suites: Sequence[Sequence[PieceImport]], watch: Watch = Watch(),
    ) -> Tuple[Placed, ...]:
        """把好幾首連同譜放進譜庫，算一步；使用者的檔只讀

        全部放好或全部沒放：沒做成時譜庫維持原本的樣子，這次抄進來的譜檔也刪掉，不佔空間。做到一半關掉或當掉的，下次打開由
        unfinished 說。

        Args:
            suites: 每一首要放什麼；同一套的樂章在同一個裡面
            watch: 抄到第幾份，人要不要停；停的時候一首都沒放

        Returns:
            各放到哪裡了

        Raises:
            PieceExists: 譜庫已經有同名的一首，還沒問，或問過之後譜庫又變了
            NotThere: 選的那一首、那個版本已經不在
            CatalogReadOnly: 這次不能改譜庫
            OSError: 有檔讀不到，或寫不進這台電腦
            Stopped: 人說要停
        """
        self._check_writable()
        titles = tuple(suite[0].title for suite in suites)
        paths = list(dict.fromkeys(path for suite in suites for each in suite for path in each.paths))
        contents: Dict[str, str] = {}
        new: List[str] = []
        with self._holding():
            try:
                self._store.begin_import(Importing(titles))
                for place, path in enumerate(paths, start=1):
                    watch.tell(place, len(paths))
                    contents[path], is_new = self._store.keep(path)
                    if is_new:
                        new.append(contents[path])
                self._store.begin_import(Importing(titles, tuple(contents.values())))
                placed = self._change(
                    lambda edits: tuple(place_import(edits, suite, contents) for suite in suites),
                    lambda placed: Spot(piece_id=placed[0].piece_id, movement_id=placed[0].movement_ids[0]),
                )
            except Exception:
                self._discard_unused(new)
                self._store.end_import()
                raise
        self._store.end_import()
        return placed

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
        """這台電腦加的、別台也加了同名的，還沒說是哪一種"""
        return tuple(open_twins(self._state.twins, self._state.rows))

    def twin_differences(self: "CatalogCore", piece_id: str, answer: Answer) -> Tuple[Difference, ...]:
        """照選的放成同一首時，兩邊都填了而不同的，要人選留哪一個（settle_twin 的 picks）；什麼都不改

        Raises:
            NotThere, PieceExists: 同 settle_twin
        """
        return differences(self._scratch(self._state), piece_id, answer)

    def settle_twin(
        self: "CatalogCore", piece_id: str, answer: Answer, composer: str = "", arranger: str = "",
        picks: Optional[Mapping[DifferencePlace, bool]] = None,
    ) -> Placed:
        """說好是哪一種：就是同一首的，把自己的那一首放進另一首；只是同名的，寫上作曲家或編曲者（core/catalog_twins.py）

        Args:
            piece_id: 自己的那一首（Twin.piece_id）
            answer: 是什麼關係
            composer: 只是同名時的作曲家
            arranger: 只是同名時的編曲者
            picks: 兩邊不同的各用不用自己的（twin_differences）

        Raises:
            NotThere: 自己的那一首、選的那一首或版本已經不在
            PieceExists: 照選的放會分不出來
            Undecided: 有兩邊不同的沒有選
            CatalogReadOnly: 這次不能改譜庫
            OSError: 寫不進這台電腦
        """
        return self._change(
            lambda edits: settle_twin(edits, piece_id, answer, composer, arranger, picks),
            lambda placed: Spot(piece_id=placed.piece_id, movement_id=next(iter(placed.movement_ids), "")),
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
            answer = plain_answer(in_rows(self._state.rows), piece_id, other)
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
