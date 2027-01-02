# -*- coding: utf-8 -*-
"""
一個譜庫在這台電腦上的資料夾：內容（catalog.json）與譜檔

    catalog.json            整份內容（core/catalog_state.py），先寫暫名再換上去
    base-<n>.json           上次同步時的樣子，catalog.json 的 base 指到現在用的那一個；沒接 Google 的沒有
    files/<前兩碼>/<md5>.pdf  譜檔，檔名就是內容的 MD5；寫好就不再改，換一份譜是換一個檔名
    cutting.json            切到一半、還沒收下的切法（core/catalog_cuts.py 的 CutDraft）
    rotating.json           轉到一半、還沒存成一份新譜的（core/score_turns.py 的 TurnDraft）
    incoming/               抄到一半的，與正在匯入哪一首（importing.json）；打開譜庫時清掉

譜檔與 base 先放好，才寫提到它的 catalog.json：中途當掉時多出來的只是沒有人提到的檔，不會有提到了卻不在的。

只有 services/catalog_core.py 使用。

使用範例：
    store = LocalCatalog(os.path.join(LOCAL_CATALOGS_DIR, LOCAL_ONLY_CATALOG), FileService())
    opened = store.open(LOCALE_ZH_TW)
    kept = store.keep("/media/usb/望春風-二胡.pdf")     # kept.md5、kept.is_new
    store.save(state)
"""
import hashlib
import json
import os
import uuid
from dataclasses import dataclass, replace
from functools import cached_property
from typing import Iterator, NamedTuple, Optional, Sequence, Set, Tuple

from core.catalog_constants import MD5
from core.catalog_cuts import CutDraft, packed_draft, unpacked_draft
from core.catalog_rows import Rows, shared
from core.catalog_state import CatalogState, NewerCatalog, Writer, as_json, mentioned_scores, packed, unpacked
from core.catalog_trouble import CatalogClosed, Trouble, TroubleKind
from core.constants import PDF_EXTENSION
from core.filename import numbered
from core.score_turns import TurnDraft, packed_turns, unpacked_turns
from services.file_service import FileService

_CONTENT = "catalog.json"
# 讀不懂的 catalog.json 改成這個名字留著，不蓋掉
_SET_ASIDE = "catalog-unreadable.json"
_FILES = "files"
_INCOMING = "incoming"
_IMPORTING = "importing.json"
_CUTTING = "cutting.json"
_ROTATING = "rotating.json"
_BASE_PREFIX, _BASE_SUFFIX = "base-", ".json"


class Importing(NamedTuple):
    """正在匯入哪幾首

    Attributes:
        titles: 曲名
        scores: 要放進去的譜（內容的 MD5）；還在抄時是空的
    """
    titles: Tuple[str, ...]
    scores: Tuple[str, ...] = ()


class Kept(NamedTuple):
    """抄進來的一份譜：內容的 MD5，是不是這次才放進來的"""
    md5: str
    is_new: bool


@dataclass(frozen=True)
class OpenedLocal:
    """打開的結果

    Attributes:
        state: 內容
        trouble: 出了什麼事；沒事時為 None
        importing: 上次關掉或當掉時正在匯入的；沒有時為 None
        base: 上次同步時的樣子；還沒讀過，或那個檔讀不出來時為 None
        drafts: 切到一半的切法
        can_clean: 知道譜庫用到哪些譜檔，可以清沒有用到的；還沒有 catalog.json、讀不懂，或還留著讀不懂的那一份時不行
        turns: 轉到一半、還沒存的；沒有時為 None
    """
    state: CatalogState
    trouble: Optional[Trouble] = None
    importing: Optional[Importing] = None
    base: Optional[Rows] = None
    drafts: Tuple[CutDraft, ...] = ()
    can_clean: bool = False
    turns: Optional[TurnDraft] = None


class Peeked(NamedTuple):
    """只看不動時讀到的：內容與切到一半的切法"""
    state: CatalogState
    drafts: Tuple[CutDraft, ...]


class LocalCatalog:
    """一個譜庫在這台電腦上的資料夾"""

    def __init__(self, folder: str, files: FileService):
        """
        Args:
            folder: 這個譜庫的資料夾；還沒有時第一次寫入才建
            files: 檔案服務
        """
        self._files, self._writer = files, Writer()
        self._folder = folder
        self._content = os.path.join(folder, _CONTENT)
        self._cutting = os.path.join(folder, _CUTTING)
        self._rotating = os.path.join(folder, _ROTATING)
        self._scores = os.path.join(folder, _FILES)
        self._incoming = os.path.join(folder, _INCOMING)
        self._importing = os.path.join(self._incoming, _IMPORTING)
        self._is_closed = False

    def open(self, locale: str) -> OpenedLocal:
        """讀出內容，清掉上次寫到一半的；不能改的譜庫什麼都不動

        Args:
            locale: 還沒有內容時，新譜庫的欄位語言
        """
        state, trouble = self._read(locale)
        if trouble is not None and trouble.read_only:
            return OpenedLocal(state, trouble)
        importing = self._read_importing()
        self._files.discard_directory(self._incoming)
        self._files.remove_atomic_residue(self._content)
        self._remove_old_bases(state.base)
        base, can_clean = self._read_base(state.base), trouble is None and self._is_understood()
        self._writer.text(state)  # 先寫過一次，打開之後第一次改動也快
        return OpenedLocal(
            state, trouble, importing, None if base is None else shared(base, state.rows), self._read_drafts(), can_clean,
            self._read_turns(),
        )

    @property
    def content_path(self) -> str:
        """內容（catalog.json）在哪裡；還沒有時為空字串"""
        return self._content if self._files.file_exists(self._content) else ""

    def peek(self) -> Optional[Peeked]:
        """只看不動：不收拾寫到一半的，讀不懂也不改名。沒有內容、讀不出來，或是更新版存的時為 None"""
        try:
            return Peeked(unpacked(self._files.read_json(self._content)), self._read_drafts())
        except (OSError, ValueError, NewerCatalog):
            return None

    def close(self) -> None:
        """已經換成別的譜庫：之後什麼都不再寫、不再刪，寫的那幾個丟出 CatalogClosed。讀得到的照樣讀得到"""
        self._is_closed = True

    def check_open(self) -> None:
        """每一個會動到磁碟的先看過，跟著這個譜庫寫在別處的也是；已經關掉時丟出 CatalogClosed"""
        if self._is_closed:
            raise CatalogClosed(self._folder)

    def save(self, state: CatalogState) -> None:
        """寫下整份內容：磁碟上只會是完整的舊版或新版

        Raises:
            OSError: 寫不進去，原本的還在
        """
        self.check_open()
        self._files.write_text_atomic(self._content, self._writer.text(state))

    def save_read(self, state: CatalogState, base: Rows) -> CatalogState:
        """寫下讀到 Google 上的內容之後的樣子：先寫新的 base，再寫指到它的 catalog.json，最後才刪舊的

        Args:
            state: 這台電腦接下來的內容
            base: 上次同步時的樣子

        Returns:
            寫下的內容，base 指到剛寫的那個檔

        Raises:
            OSError: 寫不進去，原本的還在
        """
        self.check_open()
        saved = replace(state, base=f"{_BASE_PREFIX}{_base_number(state.base) + 1}{_BASE_SUFFIX}")
        self._files.write_text_atomic(os.path.join(self._folder, saved.base), as_json(packed(CatalogState(state.locale, base))))
        self.save(saved)
        self._remove_old_bases(saved.base)
        return saved

    def save_drafts(self, drafts: Sequence[CutDraft]) -> None:
        """記下切到一半的切法；寫不進去也不擋著切譜，關掉之後才會不見"""
        try:
            self.check_open()
            self._files.write_text_atomic(self._cutting, json.dumps([packed_draft(draft) for draft in drafts], ensure_ascii=False))
        except OSError:
            pass

    def _read_drafts(self) -> Tuple[CutDraft, ...]:
        """切到一半的切法；沒有，或讀不懂時是空的"""
        try:
            return tuple(unpacked_draft(each) for each in self._files.read_json(self._cutting))
        except (OSError, ValueError, TypeError):
            return ()

    def save_turns(self, draft: Optional[TurnDraft]) -> None:
        """記下轉到一半的，None 是沒有了

        Raises:
            OSError: 寫不進這台電腦，留著的是上次的
        """
        self.check_open()
        if packed_turns(draft) is not None:
            self._files.write_text_atomic(self._rotating, json.dumps(packed_turns(draft)))
        elif self._files.file_exists(self._rotating):
            self._files.remove_file(self._rotating)

    def _read_turns(self) -> Optional[TurnDraft]:
        """轉到一半、還沒存的；沒有，或讀不懂時為 None"""
        try:
            return unpacked_turns(self._files.read_json(self._rotating))
        except (OSError, ValueError, TypeError, KeyError):
            return None

    def begin_import(self, importing: Importing) -> None:
        """記下開始匯入哪幾首；匯入完（end_import）之前關掉或當掉，下次打開時交出來

        Raises:
            OSError: 寫不進去
        """
        self.check_open()
        self._files.write_text_atomic(self._importing, json.dumps(importing, ensure_ascii=False))

    def end_import(self) -> None:
        """匯入完了，或沒做成而收拾好了；刪不掉也沒關係，打開時會再看那一首在不在"""
        try:
            self.check_open()
            self._files.remove_file(self._importing)
        except OSError:
            pass

    def keep(self, source: str) -> Kept:
        """抄一份譜進來；一樣的內容已經有時不再放一份，原本那份壞掉時換成好的

        Args:
            source: 使用者的檔；只讀一次，不會被改動

        Returns:
            內容的 MD5，以 score_path 找得到；與是不是這次才放進來的

        Raises:
            OSError: 讀不到，或寫不進去
        """
        self.check_open()
        temporary = os.path.join(self._incoming, uuid.uuid4().hex)
        try:
            md5 = self._files.copy_counting_md5(source, temporary)
            is_new = not self.score_path(md5)
            if is_new or not self._is_intact(md5):
                self._files.put_in_place(temporary, self._place_of(md5))
            self.here.add(md5)  # 剛換回來的譜庫，上一個核心還在抄的那一份可能是列過資料夾之後才放好的
        finally:
            if self._files.file_exists(temporary):
                self._files.remove_file(temporary)
        return Kept(md5, is_new)

    def put(self, md5: str, content: bytes) -> None:
        """放好從 Google 抄下來、核對過的一份譜；已經有時不再放

        Raises:
            OSError: 寫不進去
        """
        self.check_open()
        if self.score_path(md5):
            return
        temporary = os.path.join(self._incoming, uuid.uuid4().hex)
        try:
            self._files.write_bytes(temporary, content)
            self._files.put_in_place(temporary, self._place_of(md5))
            self.here.add(md5)
        finally:
            if self._files.file_exists(temporary):
                self._files.remove_file(temporary)

    def read_score(self, md5: str) -> Optional[bytes]:
        """一份譜的內容；不在這台電腦上、讀不到，或跟檔名對不上（檔案壞了）時為 None"""
        try:
            content = self._files.read_bytes(self._place_of(md5))
        except (OSError, ValueError):
            return None
        return content if hashlib.md5(content).hexdigest() == md5 else None

    @cached_property
    def here(self) -> Set[str]:
        """這台電腦上有哪些譜檔（內容的 MD5），放進來、刪掉時跟著變；還沒有放譜檔的資料夾，或讀不到時當成沒有。只能讀

        第一次問時列一次資料夾，之後不碰磁碟：要確定檔還在時用 score_path。
        """
        try:
            paths = self._files.walk_files(self._scores)
        except OSError:
            return set()
        names = (os.path.splitext(os.path.basename(path)) for path in paths)
        return {md5 for md5, extension in names if extension == PDF_EXTENSION}

    def clean(self, state: CatalogState, base: Optional[Rows]) -> None:
        """清掉沒有任何地方提到的譜檔：匯入到一半當掉留下的、換掉與刪掉滿 30 天的。只在 OpenedLocal.can_clean 時呼叫

        Args:
            state: 剛寫下的內容；裡面任何地方提到的都留著，不管是哪一種
            base: 上次同步時的樣子，提到的也留著；記著有、卻讀不出來時一個都不清
        """
        if state.base and base is None:
            return
        used = state.scores() | mentioned_scores(as_json(packed(CatalogState(state.locale, base or {}))))
        for md5 in self.here - used:
            self.discard(md5)

    def discard(self, md5: str) -> None:
        """刪掉一份譜檔；沒有任何地方用到它時才能呼叫，刪不掉就留著"""
        try:
            self.check_open()
            self._files.remove_file(self._place_of(md5))
            self.here.discard(md5)
        except (OSError, ValueError):
            pass

    def score_path(self, md5: str) -> str:
        """這份內容的譜檔在哪裡；不在這台電腦上，或不是 MD5 時為空字串：它來自試算表，人改得到，不能指到這個資料夾外面"""
        if not MD5.fullmatch(md5):
            return ""
        path = self._place_of(md5)
        return path if self._files.file_exists(path) else ""

    def _is_intact(self, md5: str) -> bool:
        """這台電腦上的那份內容跟檔名對得上；讀不到時不算"""
        try:
            return self._files.md5(self._place_of(md5)) == md5
        except OSError:
            return False

    def _place_of(self, md5: str) -> str:
        """這份內容該放在哪裡

        Raises:
            ValueError: 不是 MD5
        """
        if not MD5.fullmatch(md5):
            raise ValueError(f"not an MD5: {md5!r}")
        return os.path.join(self._scores, md5[:2], md5 + PDF_EXTENSION)

    def _read(self, locale: str) -> Tuple[CatalogState, Optional[Trouble]]:
        """讀出內容與出了什麼事；讀不出來時內容是空的"""
        empty = CatalogState.empty(locale)
        try:
            return unpacked(self._files.read_json(self._content)), None
        except FileNotFoundError:
            # 上次改名留著之後還沒有寫過新的：照樣說，不然看起來像是整個譜庫不見了
            kept = [name for name in self._set_aside_names() if self._files.file_exists(name)]
            return empty, Trouble(TroubleKind.SET_ASIDE, kept[-1]) if kept else None
        except NewerCatalog as e:
            return empty, Trouble(TroubleKind.NEWER, self._content, str(e))
        except OSError as e:
            return empty, Trouble(TroubleKind.UNREADABLE, self._content, str(e))
        except ValueError as e:
            return empty, self._set_aside(str(e))

    def _read_base(self, name: str) -> Optional[Rows]:
        """上次同步時的樣子；沒有記在哪個檔，或讀不出來時為 None"""
        if not name:
            return None
        try:
            return unpacked(self._files.read_json(os.path.join(self._folder, name))).rows
        except (OSError, ValueError, NewerCatalog):
            return None

    def _remove_old_bases(self, kept: str) -> None:
        """刪掉沒有人指到的 base，連同寫到一半的；刪不掉就留著，下次再刪"""
        try:
            for path in self._files.list_entries(self._folder):
                if os.path.basename(path).startswith(_BASE_PREFIX) and os.path.basename(path) != kept:
                    self._files.remove_file(path)
        except OSError:
            pass

    def _read_importing(self) -> Optional[Importing]:
        """上次正在匯入哪幾首；沒有，或記的讀不懂時為 None"""
        try:
            titles, scores = self._files.read_json(self._importing)
            return Importing(tuple(map(str, titles)), tuple(map(str, scores)))
        except (OSError, ValueError, TypeError):
            return None

    def _is_understood(self) -> bool:
        """讀得到 catalog.json，也沒有以前讀不懂、改名留著的：那一份救回來時，它提到的譜也要在"""
        try:
            names = {os.path.basename(path) for path in self._files.list_entries(self._folder)}
        except OSError:
            return False
        return _CONTENT in names and not any(name.startswith(os.path.splitext(_SET_ASIDE)[0]) for name in names)

    def _set_aside(self, error: str) -> Trouble:
        """讀不懂的內容改名留著，之後才能寫新的；改不了名時不能寫"""
        *_taken, name = self._set_aside_names()
        try:
            self._files.put_in_place(self._content, name)
        except OSError as e:
            return Trouble(TroubleKind.UNREADABLE, self._content, str(e))
        return Trouble(TroubleKind.SET_ASIDE, name, error)

    def _set_aside_names(self) -> Iterator[str]:
        """改名留著的檔，由舊到新；最後一個是還沒有人用的名稱"""
        first = os.path.join(os.path.dirname(self._content), _SET_ASIDE)
        yield first
        name, count = first, 0
        while self._files.file_exists(name):
            count += 1
            name = numbered(first, count)
            yield name


def _base_number(name: str) -> int:
    """base-<n>.json 的 n；還沒有時是 0"""
    digits = name[len(_BASE_PREFIX):-len(_BASE_SUFFIX)]
    return int(digits) if digits.isdigit() else 0
