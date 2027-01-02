# -*- coding: utf-8 -*-
"""
搬舊的譜庫進來：一個資料夾裡的每一首，哪些可以直接放、哪些要人看一下（為什麼）、哪些已經在譜庫裡（規格 #155 的〈匯入〉）

每一首怎麼猜、跟譜庫同名的怎麼問，跟匯入一首是同一套（core/import_draft.py、core/catalog_namesakes.py），這裡只多了一次看很多首才有的：

    - 已經在譜庫裡：看檔案內容（MD5），不看放在哪裡、叫什麼。匯入時人說不要的檔記在 Known.passed，不會讓整首又冒出來
    - 只有幾份在譜庫裡的、跟資料夾裡別首同名的、檔案一樣的，都要人看：先勾好的一次就放進去，寧可多看一首，不默默放錯
    - 先勾好的只有確定不會放錯、不會少的：是哪一首、是不是一套（core/old_plans.py）與每一份是什麼（core/old_doubts.py）有一樣說不準就要人看
    - 曲名差一點的只提示（Verdict.alike、near），照樣是另一首；像是另一個版本的（「望春風(修訂)」）要人看

OldLibrary 是清單本身：讀到一首 add 一首，勾了哪幾首、改到一半的都在上面；譜庫改了之後 verdicts 重新看一次。只有一條執行緒可以用。

使用範例：
    library = OldLibrary(planned(folder_batches(files, "u")))
    library.add(OldPiece(library.plans[0], batch))
    [(each.piece.title, each.section, each.reason) for each in library.verdicts(view, known)]
    # [("望春風", Section.LOOK, Reason.SAME_TITLE), ("月夜", Section.READY, None)]
    library.chosen(view, known)                          # 勾著的、可以直接放的
"""
from collections import Counter
from dataclasses import dataclass, replace
from enum import Enum
from typing import Collection, Dict, FrozenSet, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

from core.catalog_constants import SHEET_EDITIONS, SHEET_PARTS, SHEET_PIECES
from core.catalog_display import text_key
from core.catalog_import import PieceImport
from core.catalog_namesakes import Answer, Asks, Choice, Lacks, Question, Wanted
from core.catalog_state import CatalogState
from core.catalog_view import CatalogView
from core.folder_roles import is_occasion, split_version
from core.import_draft import DraftFile, FileKind, ImportBatch, ImportDraft
from core.import_folders import is_merged
from core.import_guess import folder_title
from core.instrument_book import InstrumentBook, book_of
from core.old_doubts import (
    doubtful_files, is_kind_unsure, is_odd_title, is_strange, leave_out_copies, strange_folder, title_or_voice, titles_in,
    versions_in,
)
from core.old_plans import Plan, instrument_of, title_key

# 一首的檔比這個多時，只有一份在譜庫裡的多半是每一首都放著的封面、說明，不算放過一部分
_FEW = 2


class Section(Enum):
    """清單的哪一段，依先後"""
    READY = "ready"    # 認得出來的
    LOOK = "look"      # 要看一下的
    PLACED = "placed"  # 已經在譜庫裡的


class Reason(Enum):
    """為什麼要看一下；一首有好幾個原因時只說最前面的那一個"""
    NOT_PLACED = "not_placed"      # 剛剛匯入時沒有放進去
    SAME_TITLE = "same_title"      # 譜庫已經有同名的
    SEVERAL = "several"            # 譜庫同名的不只一首
    GONE = "gone"                  # 選過的那一首已經不在譜庫裡
    COPY = "copy"                  # 檔案跟資料夾裡的另一首一樣：那一首放好，這一首就算在譜庫裡
    EDITIONS = "editions"          # 這個資料夾裡同一首有好幾個版本
    SAME_HERE = "same_here"        # 這個資料夾裡還有別首同名
    PARTLY = "partly"              # 有幾份已經在譜庫裡，其他的沒有
    NEAR = "near"                  # 像是譜庫裡那一首的另一個版本
    SUITE = "suite"                # 不確定是不是同一套的樂章
    TITLES = "titles"              # 檔名寫著不只一首的曲名
    BROKEN = "broken"              # 有打不開的
    SAME_VOICE = "same_voice"      # 有兩份是同一個聲部
    VERSIONS = "versions"          # 看起來是同一個聲部的不同版本
    UNSURE = "unsure"              # 有認不出聲部的
    SAME_MOVEMENT = "same_movement"  # 一套裡有兩個一樣的樂章
    KIND = "kind"                  # 看不出是總譜還是分譜
    NO_TITLE = "no_title"          # 曲名被清掉了
    ODD_TITLE = "odd_title"        # 看起來不是曲名
    MAYBE_VOICE = "maybe_voice"    # 說不準是曲名還是聲部
    FOLDER = "folder"              # 樂章裡面還有看不出是什麼的資料夾
    ROUND = "round"                # 資料夾裡還有別首
    INSIDE = "inside"              # 放在別首的資料夾裡
    TOP = "top"                    # 曲名是從選的那個資料夾來的


# 為什麼要看一下：（原因，幾份，哪一首、哪個聲部）
_Why = Tuple[Reason, int, str]


class Known(NamedTuple):
    """譜庫裡有過哪些內容

    Attributes:
        contents: 內容的 MD5 → 哪一首（曲目的編號）；連同換掉了、切開了的，那個聲部、那個版本還在就算
        passed: 匯入時人說不要的檔的內容
        voices: 樂器表上有過哪些聲部，不分第幾部（core/old_plans.py 的 instrument_of）
    """
    contents: Mapping[str, str] = {}
    passed: FrozenSet[str] = frozenset()
    voices: FrozenSet[str] = frozenset()


def known_contents(state: CatalogState) -> Known:
    """譜庫現在有過哪些內容；刪掉的曲目、聲部不算，要能再放一次"""
    parts, editions = state.rows[SHEET_PARTS], state.rows[SHEET_EDITIONS]
    pieces = {edition_id: row["piece_id"] for edition_id, row in editions.items() if row["piece_id"] in state.rows[SHEET_PIECES]}
    found = {cut.source: pieces[cut.edition_id] for cut in state.cuts if cut.edition_id in pieces}
    for thrown in state.thrown:
        part = parts.get(thrown.row_id) if thrown.sheet == SHEET_PARTS else None
        if part is not None and thrown.score is not None and part["edition_id"] in pieces:
            found[thrown.score["md5"]] = pieces[part["edition_id"]]
    found.update({part["md5"].strip(): pieces[part["edition_id"]] for part in parts.values() if part["edition_id"] in pieces})
    found.pop("", None)
    names, book = {part["instrument_name"].strip() for part in parts.values()}, book_of(state.rows, state.locale)
    return Known(found, state.passed, frozenset(instrument_of(book.full(name)) for name in names))


class OldPiece:
    """讀好的一首，或一整套

    Attributes:
        plan: 從名稱知道的
        batch: 要放的，人在匯入頁改的就是它；放好了的、說不要的樂章不在裡面
        drafts: 讀到的每一個樂章，不管放好了沒有
        failure: 剛剛匯入時為什麼沒有放進去；沒有這回事時為 None
    """

    def __init__(self, plan: Plan, batch: ImportBatch):
        """
        Args:
            plan: 從名稱知道的
            batch: 打開來看過、猜好的
        """
        self.plan, self.batch, self.drafts = plan, batch, tuple(batch.drafts)
        self.failure: Optional[Exception] = None
        self._aside: Tuple[ImportDraft, ...] = ()  # 人說不要的樂章
        self._missing: Tuple[ImportDraft, ...] = ()  # 之前讀到、這次讀不到的樂章，連同少了人改過的檔的；_missing_aside 是其中說了不要的
        self._missing_aside: Tuple[ImportDraft, ...] = ()
        if plan.version:  # 曲名後面連著的版本拿掉，選「另一個版本」時名稱先填好
            for about in {id(draft.about): draft.about for draft in self.drafts}.values():
                about.title, about.form, about.choice = plan.wanted.title, plan.wanted.form, Choice(name=plan.version)
        for draft in self.drafts:
            leave_out_copies(draft)
        self._readable = {id(draft): {file.file.content for file in draft.files if file.file.content} for draft in self.drafts}

    @property
    def key(self) -> str:
        """認得出是哪一首"""
        return self.plan.key

    @property
    def title(self) -> str:
        """曲名，照人改過的，連著體裁：「湖畔組曲」；清掉了是空字串"""
        about = (self.batch.drafts or self.drafts)[0].about
        return about.title.strip() + about.form if about.title.strip() else ""

    @property
    def wanted(self) -> Wanted:
        """是哪一首，跟譜庫裡的、別的資料夾的比"""
        return (self.batch.drafts or self.drafts)[0].wanted

    @property
    def contents(self) -> Set[str]:
        """打得開的每一份的內容；說不要的樂章不算"""
        return set().union(*(self._readable[id(draft)] for draft in self.drafts if draft not in self._aside))

    @property
    def files(self) -> List[DraftFile]:
        """要放的每一份檔"""
        return [file for draft in self.batch.drafts for file in draft.files]

    @property
    def seen(self) -> Dict[str, str]:
        """讀的時候每一份的內容：檔在哪裡 → MD5；匯入時換過了的不放"""
        return {file.file.path: file.file.content for file in self.files if file.file.content}

    @property
    def left_out(self) -> FrozenSet[str]:
        """人說不要的檔的內容：放好之後記下，下次才認得出這一首放過了"""
        skipped = {
            file.file.content for draft in self.drafts for file in draft.files if file.kind is FileKind.SKIP or draft in self._aside
        }
        used = {file.file.content for file in self.files if file.kind is not FileKind.SKIP}
        return frozenset(skipped - used - {""})

    def is_placed(self, known: Known) -> bool:
        """每一份都在譜庫裡，或人說過不要"""
        return _is_known(self.contents, known)

    def put_aside(self, drafts: Collection[ImportDraft]) -> None:
        """人說不要這幾個樂章"""
        self._aside = tuple(draft for draft in self.drafts if draft in self._aside or draft in drafts)

    def take_back(self, drafts: Collection[ImportDraft]) -> None:
        """說了不要的又拿回來"""
        self._aside = tuple(draft for draft in self._aside if draft not in drafts)

    def adopt(self, old: "OldPiece") -> None:
        """同一個資料夾又讀了一次：之前改過的、說過不要的都照舊；這次讀不到的樂章與檔記著，之後讀到了再照舊"""
        before = (*(draft for draft in old._missing if draft not in old.drafts), *old.drafts)
        aside = {id(draft) for draft in (*old._aside, *old._missing_aside)}
        found = {id(past): draft for past, draft in self.batch.adopt(old.batch, self.drafts, before)}
        latest = {id(found[id(past)]): past for past in before if id(past) in found}  # 對到同一個的，後面的才是上一次的
        self._aside = tuple(draft for draft in self.drafts if id(draft) in latest and id(latest[id(draft)]) in aside)
        here = {file.file.key for draft in self.drafts for file in draft.files}
        self._missing = tuple(past for past in before if id(past) not in found or any(
            file.is_decided and file.file.key not in here for file in past.files))
        self._missing_aside = tuple(past for past in self._missing if id(past) in aside)

    def forget_choices(self) -> None:
        """換了一個譜庫：選過跟哪一首同名的不算了，版本叫什麼留著"""
        for draft in (*self.drafts, *self._missing):
            choice = draft.about.choice
            draft.about.choice = Choice(name=choice.name, old_name=choice.old_name)

    def gather(self, known: Known) -> None:
        """從匯入頁回來、復原之後：放好了的拿掉，還沒放的（連同復原掉的）都在 batch 裡。一整套的不拆開"""
        left = [draft for draft in self.drafts if draft not in self._aside]
        if not self.batch.is_suite:
            left = [draft for draft in left if not _is_known(self._readable[id(draft)], known)] or left
        self.batch.drafts = left


@dataclass(frozen=True)
class Verdict:
    """一首在清單的哪一段、為什麼

    Attributes:
        piece: 哪一首
        section: 哪一段
        reason: 為什麼要看一下；只有 LOOK 有
        count: 原因說的幾份、幾首
        name: 原因說的是哪一首、哪個聲部、放在哪裡
        place: 放在哪個資料夾：有別首同名時寫到分得出來的那一層；沒有同名、曲名就是資料夾名稱的是空字串
        alike: 譜庫裡曲名差一點、多半不是同一首的；沒有時為空字串
        near: 資料夾裡曲名差一點的另一首；沒有時為空字串
        answers: 跟譜庫同名的怎麼放（PieceImport.answer），一整套的只有一個，不是一套的每一首一個
    """
    piece: OldPiece
    section: Section
    reason: Optional[Reason] = None
    count: int = 0
    name: str = ""
    place: str = ""
    alike: str = ""
    near: str = ""
    answers: Tuple[Optional[Answer], ...] = (None,)

    @property
    def suites(self) -> List[List[PieceImport]]:
        """匯入要放什麼（CatalogCore.import_each）；可以直接放的才有意義"""
        batch = self.piece.batch
        if batch.is_suite:
            return [batch.chosen(self.answers[0])]
        return [[draft.chosen(answer)] for draft, answer in zip(batch.drafts, self.answers)]


@dataclass
class _Past:
    """之前讀到的一首，這次還沒讀到

    Attributes:
        piece: 那時的，改過的都在上面
        is_checked: 那時勾著
        is_taken: 這次讀到了，改過的交給新的那一首了
    """
    piece: OldPiece
    is_checked: bool
    is_taken: bool = False


class OldLibrary:
    """搬舊的譜庫的那一張清單"""

    def __init__(self, plans: Sequence[Plan] = (), before: Optional["OldLibrary"] = None):
        """
        Args:
            plans: 找到的每一首（planned）；還不知道時是空的，之後以 plan 給
            before: 同一個資料夾上一次讀的：拿掉的勾、改過的都照舊，更早讀到、上一次讀不到的也是
        """
        self._pasts = [
            *(replace(past) for past in before._pasts if not past.is_taken),
            *(_Past(piece, before.is_checked(piece.key)) for piece in before.pieces),
        ] if before is not None else []
        self.plan(plans)
        self.pieces: List[OldPiece] = []
        self._unchecked: Set[str] = set()
        self._checks_new = before is None or before._checks_new
        self._own: Dict[int, Tuple[tuple, Optional[_Why]]] = {}  # 哪一首（id）→ 上次只看它自己時為什麼要看一下
        self._asked: Dict[int, Tuple[CatalogView, tuple, Question, str]] = {}  # 哪一首（id）→ 上次問譜庫的

    def plan(self, plans: Sequence[Plan]) -> None:
        """知道有哪幾首了，還沒打開來看"""
        self.plans: Tuple[Plan, ...] = tuple(plans)
        voices = Counter(voice for plan in self.plans for voices in plan.voices for voice in voices)
        self._common_voices = {voice for voice, count in voices.items() if count > 1}  # 不只一首、不只一個樂章用到的

    def add(self, piece: OldPiece) -> None:
        """讀好了一首"""
        self.pieces.append(piece)
        past = self._past_of(piece)
        if past is not None and not past.is_taken:
            piece.adopt(past.piece)
            past.is_taken = True
        if not (self._checks_new if past is None else past.is_checked):
            self._unchecked.add(piece.key)

    def _past_of(self, piece: OldPiece) -> Optional[_Past]:
        """之前讀到的哪一首；第一份檔換了的（多一份、少一份）看有沒有同一份檔。沒有時為 None"""
        found = next((past for past in self._pasts if past.piece.key == piece.key), None)
        if found is not None or not self._pasts:
            return found
        files = {file.file.key for draft in piece.drafts for file in draft.files}
        return next((
            past for past in reversed(self._pasts) if any(file.file.key in files for draft in past.piece.drafts for file in draft.files)
        ), None)

    def forget_choices(self) -> None:
        """換了一個譜庫（OldPiece.forget_choices），連同這次還沒讀到的"""
        for piece in (*self.pieces, *(past.piece for past in self._pasts)):
            piece.forget_choices()

    def follow(self, book: InstrumentBook) -> None:
        """每一首的聲部照現在的樂器對照認：讀好之後才改全名、多一個寫法、換語言的也算"""
        for piece in self.pieces:
            for draft in piece.drafts:
                draft.follow(book)

    def piece(self, key: str) -> Optional[OldPiece]:
        """哪一首；沒有時為 None"""
        return next((piece for piece in self.pieces if piece.key == key), None)

    # --- 勾選 ---

    def is_checked(self, key: str) -> bool:
        """這一首勾著；先勾好，人拿掉的才沒有"""
        return key not in self._unchecked

    def check(self, key: str, on: bool) -> None:
        """勾或不勾一首"""
        (self._unchecked.discard if on else self._unchecked.add)(key)

    def check_all(self, on: bool, going: Collection[str] = ()) -> None:
        """全勾或全不勾，連同之後才讀到的

        Args:
            on: 勾不勾
            going: 正在匯入的，不動
        """
        self._checks_new = on
        for past in self._pasts:  # 全勾不算拿掉過的，清單上看不到它
            past.is_checked = past.is_checked and on
        self._unchecked = {
            piece.key for piece in self.pieces if (piece.key in self._unchecked if piece.key in going else not on)
        }

    def chosen(self, verdicts: Sequence[Verdict]) -> List[Verdict]:
        """按「匯入」要放的：可以直接放、勾著的"""
        return [each for each in verdicts if each.section is Section.READY and self.is_checked(each.piece.key)]

    def name_editions(self, piece: OldPiece, known: Known) -> None:
        """單獨看一首之前，先填好選「另一個版本」時各叫什麼：照資料夾寫的；人打過的不動

        Args:
            piece: 要看哪一首
            known: 譜庫裡有過哪些內容，看得出同一首的哪一個版本已經放進去了
        """
        same = [other for other in self.pieces if other is not piece and title_key(other.title) == title_key(piece.title)]
        there = next((other for other in same if other.is_placed(known)), None)
        name = _label(piece, same)
        old_name = _label(there, [piece]) if there is not None else ""
        for about in {id(draft.about): draft.about for draft in piece.batch.drafts}.values():
            choice = about.choice
            about.choice = replace(choice, name=choice.name or name, old_name=choice.old_name or old_name)

    # --- 每一首在哪一段 ---

    def verdicts(self, view: CatalogView, known: Known) -> List[Verdict]:
        """每一首在哪一段、為什麼，照讀到的先後

        Args:
            view: 現在的譜庫
            known: 譜庫裡有過哪些內容
        """
        titles = {piece.id: piece.title.strip() for piece in view.pieces}
        placed = {piece.key for piece in self.pieces if piece.is_placed(known)}
        named: Dict[str, List[_Named]] = {}  # 曲名 → 資料夾裡的哪幾首
        for each in self._named():
            named.setdefault(title_key(each.wanted.title + each.wanted.form), []).append(each)
        copies = self._copies(placed)
        found = []
        for piece in self.pieces:
            wanted = piece.wanted
            same = [
                other for other in named.get(title_key(wanted.title + wanted.form), ())
                if other.key != piece.key and not _is_told_apart(wanted, other.wanted)
            ]
            place = _place_words(piece.plan, [other.place for other in same])
            if piece.key in placed:
                found.append(Verdict(piece, Section.PLACED, place=place))
                continue
            batch = piece.batch
            answered = [self._ask(view, draft) for draft in (batch.drafts[:1] if batch.is_suite else batch.drafts)]
            asked = next((each for each, _alike in answered if each.answer is None and each.asks is not Asks.NOTHING), answered[0][0])
            answers, alike = tuple(each.answer for each, _alike in answered), answered[0][1]
            same = [other for other in same if other.key not in placed and copies.get(other.key) is not piece]
            reason = self._reason(piece, asked, same, place, known, titles, copies.get(piece.key))
            near = piece.plan.near if title_key(piece.title) == title_key(piece.plan.title) else ""  # 人改過曲名的不算
            section = Section.READY if reason is None else Section.LOOK
            found.append(Verdict(piece, section, *(reason or (None, 0, "")), place, alike, near, answers))
        return found

    def _copies(self, placed: Collection[str]) -> Dict[str, OldPiece]:
        """檔案都在前面某一首裡的：哪一首 → 前面的那一首；備份、旁邊還放著的壓縮檔都是

        Args:
            placed: 已經在譜庫裡的，不必比
        """
        copies: Dict[str, OldPiece] = {}
        seen: Dict[str, List[OldPiece]] = {}  # 內容 → 前面哪幾首有
        for piece in self.pieces:
            if piece.key in placed:
                continue
            contents = piece.contents
            first = next((each for each in seen.get(next(iter(contents), ""), ()) if contents <= each.contents), None)
            if first is not None:
                copies[piece.key] = first
                continue
            for content in contents:
                seen.setdefault(content, []).append(piece)
        return copies

    def _named(self) -> List["_Named"]:
        """資料夾裡的每一首叫什麼、放在哪裡，連同還沒打開來看的：清單才不會讀到後面又變"""
        read = {piece.key: piece for piece in self.pieces}
        return [
            _Named(plan.key, read[plan.key].wanted if plan.key in read else plan.wanted, plan.place, plan.version) for plan in self.plans
        ]

    def _ask(self, view: CatalogView, draft: ImportDraft) -> Tuple[Question, str]:
        """問譜庫有沒有同名的，與差一點的叫什麼；譜庫與這一首都沒變就不重問"""
        now = draft.wanted, draft.about.choice
        before = self._asked.get(id(draft))
        if before is None or before[0] is not view or before[1] != now:
            asked = view.question(*now) if now[1].piece_id or view.titles.has(now[0]) else Question(Asks.NOTHING)
            is_other = asked.asks is Asks.NOTHING and not asked.pieces and view.titles.has_alike(now[0])
            alike = view.alike_pieces(now[0]) if is_other else ()
            before = self._asked[id(draft)] = view, now, asked, alike[0].piece.piece.title.strip() if alike else ""
        return before[2], before[3]

    def _reason(
        self, piece: OldPiece, asked: Question, same: Sequence["_Named"], place: str, known: Known, titles: Mapping[str, str],
        first: Optional[OldPiece],
    ) -> Optional[_Why]:
        """為什麼要看一下：（原因，幾份，哪一首、哪個聲部）；可以直接放時為 None

        Args:
            piece: 哪一首
            asked: 譜庫有沒有同名的
            same: 資料夾裡別的同名、還沒放好的
            place: 它放在哪個資料夾，寫到分得出來的那一層
            known: 譜庫裡有過哪些內容
            titles: 曲目的編號 → 曲名
            first: 檔案都在前面的這一首裡；沒有時為 None
        """
        if isinstance(piece.failure, OSError):
            return Reason.NOT_PLACED, 0, ""
        if asked.answer is None and asked.asks is not Asks.NOTHING:
            gone = asked.lacks is Lacks.GONE
            return (Reason.GONE if gone else Reason.SEVERAL if asked.asks is Asks.WHICH else Reason.SAME_TITLE), len(asked.pieces), ""
        contents = piece.contents
        if first is not None:
            return Reason.COPY, len(contents), first.title
        if same:
            has_versions = any(version and not is_occasion(version) for version in (piece.plan.version, *(other.version for other in same)))
            return Reason.EDITIONS if has_versions else Reason.SAME_HERE, len(same) + 1, place
        kept = [known.contents[content] for content in contents if content in known.contents]
        if len(kept) > 1 or kept and len(contents) <= _FEW:
            return Reason.PARTLY, len(kept), titles.get(Counter(kept).most_common(1)[0][0], "")
        base, version = split_version(piece.title)
        if version and asked.answer is None and any(title_key(title) == title_key(base) for title in titles.values()):
            return Reason.NEAR, 0, base
        own = self._why_itself(piece, known)
        if own is not None:
            return own
        if piece.failure is not None:  # 譜庫剛好變了；看得出是哪一種的上面說了
            return Reason.NOT_PLACED, 0, ""
        if piece.plan.beside is not None:
            return Reason(piece.plan.beside.value), 0, piece.plan.other
        is_top = piece.plan.is_from_top and title_key(piece.title) == title_key(piece.plan.title)
        return (Reason.TOP, 0, piece.title) if is_top else None

    def _why_itself(self, piece: OldPiece, known: Known) -> Optional[_Why]:
        """只看它自己的檔為什麼要看一下；看過而沒有改的不重看：一首讀好就重寫一次清單，每次都重看會頓"""
        batch, files = piece.batch, piece.files
        wording = tuple(draft.book.wording for draft in batch.drafts)
        now = known.voices, piece.title, batch.is_suite, batch.is_decided, tuple(draft.movement for draft in batch.drafts), wording, tuple(
            (id(file), id(file.file), file.kind, file.voice, file.certain, file.is_decided) for file in files)
        before = self._own.get(id(piece))
        if before is None or before[0] != now:
            before = self._own[id(piece)] = now, self._look_itself(piece, known)
        return before[1]

    def _look_itself(self, piece: OldPiece, known: Known) -> Optional[_Why]:
        """_why_itself 的內裡"""
        files, drafts, batch = piece.files, piece.batch.drafts, piece.batch
        if not piece.plan.is_sure and not (batch.is_decided and batch.is_suite):
            return Reason.SUITE, 0, ""
        several = max(titles_in(draft, batch) for draft in drafts)
        if several > 1:
            return Reason.TITLES, several, ""
        broken = doubtful_files(files)
        if broken:
            return Reason.BROKEN, broken, ""
        repeated = next((draft.written(file) for draft in drafts for file in draft.repeated), None)
        if repeated is not None:
            return Reason.SAME_VOICE, 2, repeated
        versions = next(filter(None, map(versions_in, drafts)), None)
        if versions is not None:
            return Reason.VERSIONS, 0, versions
        used = known.voices | self._common_voices
        unsure = sum(
            not file.certain or not file.is_decided and is_strange(file.voice, draft.book.knows, used, instrument_of(file.voice))
            for draft in drafts for file in draft.parts
        )
        if unsure:
            return Reason.UNSURE, unsure, ""
        if any(map(is_kind_unsure, files)):
            return Reason.KIND, sum(map(is_kind_unsure, files)), ""
        titles = [draft.title.strip() for draft in (drafts[:1] if batch.is_suite else drafts)]
        if not all(titles):
            return Reason.NO_TITLE, 0, ""
        if batch.repeats_a_movement:
            return Reason.SAME_MOVEMENT, 0, ""
        forms = [draft.about.form for draft in drafts]
        odd = next((title for title, form in zip(titles, forms) if is_odd_title(title + form)), None)  # 「音樂會組曲」的「音樂會」
        if odd is not None:
            return Reason.ODD_TITLE, 0, odd
        maybe = next(filter(None, (title_or_voice(draft, batch) for draft in drafts)), "")
        if maybe:
            return Reason.MAYBE_VOICE, 0, maybe
        folder = next(filter(None, map(strange_folder, drafts)), "")
        return (Reason.FOLDER, 0, folder) if folder else None


class _Named(NamedTuple):
    """資料夾裡的一首：哪一首、叫什麼、放在哪裡、是哪一個版本"""
    key: str
    wanted: Wanted
    place: Tuple[str, ...]
    version: str


def _is_known(contents: Set[str], known: Known) -> bool:
    """全部都在譜庫裡或說過不要，而且至少有一份在譜庫裡"""
    return any(content in known.contents for content in contents) and all(
        content in known.contents or content in known.passed for content in contents
    )


def _is_told_apart(one: Wanted, other: Wanted) -> bool:
    """同名的兩首分得出來：兩邊都寫了作曲家或編曲者，而且不同"""
    pairs = (text_key(one.composer), text_key(other.composer)), (text_key(one.arranger), text_key(other.arranger))
    return any(mine and theirs and mine != theirs for mine, theirs in pairs)


def _label(piece: OldPiece, others: Sequence[OldPiece]) -> str:
    """跟同名的別首比，是哪一個版本：資料夾寫的版本，或兩邊不同的那一層（「2018公演/望春風」是「2018公演」）；看不出來時為空字串"""
    theirs = {name for other in others for name in other.plan.place}
    title = title_key(piece.plan.title)
    apart = [name for name in piece.plan.place if name not in theirs and title_key(folder_title(name) or name) != title]
    return piece.plan.version or (apart[-1] if apart and others else "")


def _place_words(plan: Plan, others: Sequence[Tuple[str, ...]]) -> str:
    """放在哪個資料夾：有別首同名時從最裡面那一層往外寫，寫到跟別首分得出來；沒有時，曲名不是資料夾名稱的才寫"""
    place = plan.place
    if others:
        size = next((size for size in range(1, len(place)) if all(each[-size:] != place[-size:] for each in others)), len(place))
        return "/".join(place[-max(size, 2 if plan.version and len(place) > 2 else 1):])
    title = title_key(plan.title)
    while len(place) > 1 and title_key(folder_title(place[-1]) or place[-1]) == title:
        place = place[:-1]
    return "/".join(name for name in place[1:] if not is_merged(name))
