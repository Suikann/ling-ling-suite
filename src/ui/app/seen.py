# -*- coding: utf-8 -*-
"""
還是人看到的那一份嗎：按下、打開選單、拖進來的那一刻記下看到什麼，要做的時候背後換過了就說一聲，不做

核對都在動手的那一處：按鈕（PushButton.watch）、選單（open_menu 的 seen）、拖放（DropSpot 的 seen）。選了才做的動作不必自己再看一次；
中間又要等人的（選檔），等到之後以 only 再包一次。

使用範例：
    sight = Sight(core, window.say)
    seen = sight.of_rows(piece, voice)
    open_menu(button, place, entries, seen)
    seen.only(put)(picker.score(window))
"""
from typing import TYPE_CHECKING, Any, Callable, Optional, Tuple

from core.catalog_view import PieceView, VoiceEntry
from core.locale import Phrase, phrase
from services.catalog_core import CatalogCore
from ui.app.voice_rows import place_of

if TYPE_CHECKING:
    from ui.app.parts import Words


class Seen:
    """人在某一刻看到的"""

    def __init__(self, was: Any, now: Callable[[], Any], changed: Callable[[Any], Any]):
        """
        Args:
            was: 看到的是什麼，比得出一不一樣的一個值
            now: 現在是什麼，寫法同 was
            changed: 換過了，說一聲；以 now 的結果呼叫
        """
        self._was, self._now, self._changed = was, now, changed

    def is_still(self) -> bool:
        """現在還是那樣；換過了也不說"""
        return self._now() == self._was

    def only(self, action: Callable[..., Any]) -> Callable[..., Any]:
        """包起來的動作：還是人看到的那樣才做，換過了說一聲，什麼都不做"""
        def checked(*given: Any) -> Any:
            """要做了"""
            now = self._now()
            if now == self._was:
                return action(*given)
            self._changed(now)
        return checked


class Sight:
    """人看到的跟譜庫現在的比：樂器表的幾列、打開的那一首，或打開的那一場"""

    def __init__(self, core: CatalogCore, say: Callable[["Words"], Any]):
        """
        Args:
            core: 譜庫核心；畫面可能晚一步才換上，所以比的是它現在的內容
            say: 在下方說一句話
        """
        self._core, self._say = core, say

    def of_rows(self, piece: PieceView, *rows: VoiceEntry, also: Callable[[], Any] = lambda: None) -> Seen:
        """樂器表的幾列：還在、名稱與譜都沒換

        Args:
            piece: 打開的那一首
            rows: 看到的是哪幾列
            also: 除了譜庫裡的，還看到什麼，例如正在看以前的哪一份
        """
        def now() -> Any:
            """譜庫現在的"""
            return tuple(self._facts(self._row_now(piece, row)) for row in rows), also()

        def changed(found: Any):
            """說是不在了，還是換過了"""
            gone = "library.voice.gone" if any(row.number for row in rows) else "thrown.gone"
            self._say(phrase(gone if None in found[0] else "score.changed"))
        return Seen((tuple(self._facts(row) for row in rows), also()), now, changed)

    def of_row_there(self, piece: PieceView, row: VoiceEntry) -> Seen:
        """樂器表的一列，只看還在不在：改名稱、改人數、移動的是這一列，別處改了它的名稱、換了譜也照樣做"""
        return Seen(True, lambda: self._row_now(piece, row) is not None, lambda _found: self._say(
            phrase("library.voice.gone" if row.number else "thrown.gone"),
        ))

    def of_instrument(self, piece: PieceView, row: VoiceEntry) -> Seen:
        """樂器表的一列，還是同一種樂器：聲部組跟著樂器、全社團共用，別處把它改成別種之後，換的會是另一種的聲部組"""
        def now() -> Optional[str]:
            """譜庫現在的；那一列不在時為 None"""
            found = self._row_now(piece, row)
            return found.instrument_id if found is not None else None
        return Seen(row.instrument_id, now, lambda found: self._say(
            phrase("library.voice.gone" if found is None else "library.section.other_instrument"),
        ))

    def of_piece(self, opened: Callable[[], PieceView]) -> Seen:
        """打開的那一首：打開的還是它，曲名、樂章與版本都沒變，也一樣有或沒有樂器表

        Args:
            opened: 現在打開的是哪一首
        """
        piece = opened()

        def now() -> Any:
            """譜庫現在的，與現在打開的是哪一處"""
            return self._piece_facts(self._core.view.piece(*place_of(piece))), place_of(opened())
        return Seen((self._piece_facts(piece), place_of(piece)), now, lambda found: self._say(_piece_words(found[0])))

    def of_concert(self, opened: Callable[[], Tuple[str, Any]], name: "Words", changed: str = "concerts.row.gone") -> Seen:
        """演出那一頁打開的那一場：還在、打開的還是它，看到的也沒變

        Args:
            opened: 現在打開的是哪一場（編號），與除了它還看到什麼，例如選到曲目單的哪一列
            name: 那一場叫什麼
            changed: 那一場還在、看到的變了時說什麼（字串鍵）
        """
        concert_id, was = opened()

        def now() -> Any:
            """譜庫現在的，與現在打開的"""
            return self._core.view.concerts.concert(concert_id) is not None, opened()

        def say(found: Any):
            """說那一場不在了，還是看到的變了"""
            is_other = not found[0] or found[1][0] != concert_id
            self._say(phrase("concerts.gone.named", name=name) if is_other else phrase(changed))
        return Seen((True, (concert_id, was)), now, say)

    def _row_now(self, piece: PieceView, row: VoiceEntry) -> Optional[VoiceEntry]:
        """這一列現在的樣子；已經不在時為 None。總譜那一列第一次放上時才有編號，以它是總譜來認"""
        now = self._core.view.piece(*place_of(piece))
        if now is None or place_of(now)[:2] != place_of(piece)[:2] or piece.edition_id not in ("", now.edition_id):
            return None
        if not row.number and not row.is_combined:
            return now.score
        return next((each for each in (*now.combined, *now.voices) if each.part_id == row.part_id), None)

    def _facts(self, row: Optional[VoiceEntry]) -> Optional[Tuple[Any, ...]]:
        """看得出一列有沒有換過的；不在時為 None。轉到一半的剛好存好，內容換了、看起來一樣，不算換過"""
        return (row.name, self._core.rotating.look(row.part_id, row.md5), row.has_score) if row is not None else None

    def _piece_facts(self, piece: Optional[PieceView]) -> Optional[Tuple[Any, ...]]:
        """看得出一首有沒有改過的；不在時為 None"""
        if piece is None:
            return None
        movements = next((each.movements for each in self._core.view.pieces if each.id == piece.id), ())
        return piece.title, movements, place_of(piece), piece.edition_id, piece.edition, piece.editions, bool(piece.voices)


def _piece_words(found: Optional[Tuple[Any, ...]]) -> Phrase:
    """那一首不在了，或改過了"""
    return phrase("thrown.gone" if found is None else "piece.changed")
