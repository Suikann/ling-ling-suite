# -*- coding: utf-8 -*-
"""
搬舊的譜庫進來：一個資料夾裡的每一首，哪些可以直接放、哪些要人看一下（為什麼）、哪些已經在譜庫裡（規格 #155 的〈匯入〉）

每一首怎麼猜、跟譜庫同名的怎麼問，跟匯入一首是同一套（core/import_draft.py、core/catalog_namesakes.py），這裡只多了一次看很多首才有的：

    - 已經在譜庫裡：看檔案內容（MD5），不看放在哪裡、叫什麼。匯入時人說不要的檔記在 Known.passed，不會讓整首又冒出來
    - 只有幾份在譜庫裡的、跟資料夾裡別首同名的、檔案一樣的，都要人看：先勾好的一次就放進去，寧可多看一首，不默默放錯
    - 曲名差一點的只提示（Verdict.alike），照樣是另一首

OldLibrary 是清單本身：讀到一首 add 一首，勾了哪幾首、改到一半的都在上面；譜庫改了之後 verdicts 重新看一次。只有一條執行緒可以用。

使用範例：
    library = OldLibrary(planned(folder_batches(files, "u")))
    library.add(OldPiece(library.plans[0], batch))
    [(each.piece.title, each.section, each.reason) for each in library.verdicts(view, known)]
    # [("望春風", Section.LOOK, Reason.SAME_TITLE), ("月夜", Section.READY, None)]
    library.chosen(view, known)                          # 勾著的、可以直接放的
"""
import os
import re
from collections import Counter
from dataclasses import dataclass
from enum import Enum
from typing import Collection, Dict, FrozenSet, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

from core.catalog_constants import SHEET_EDITIONS, SHEET_PARTS, SHEET_PIECES
from core.catalog_display import text_key
from core.catalog_import import PieceImport
from core.catalog_namesakes import Answer, Asks, Lacks, Question, Wanted, title_keys
from core.catalog_state import CatalogState
from core.catalog_view import CatalogView
from core.constants import OTHER_SECTION, OrchestraType
from core.import_draft import DraftFile, FileKind, ImportBatch, ImportDraft, ScoreFile
from core.import_folders import FolderBatch, name_order
from core.import_guess import Knows, holds_score, title_in_name
from core.instrument_book import InstrumentBook, book_of
from core.score_order import names_an_instrument
from core.sections import detect_section
from core.voice_names import voice_key
from core.voice_spelling import split_numbers

# 資料夾裡直接放著一首的檔，底下又有別的資料夾時，最多幾個還可能是同一首的（「望春風/舊版」）；再多就是放很多首的資料夾
_MOST_INSIDE = 3
# 一首的檔比這個多時，只有一份在譜庫裡的多半是每一首都放著的封面、說明，不算放過一部分
_FEW = 2
# 聲部名稱後面像是在說哪一版、不是哪個聲部的
_VERSION_WORDS = r"新|舊|修正|修改|修訂|修|改|訂正|更正|校正|定稿|版|備份|副本|複製|複本|copy|new|old|final"
_SAYS_VERSION = re.compile(rf"{_VERSION_WORDS}|v(?:er)?\.?\s*\d|\d", re.IGNORECASE)
_VERSION = re.compile(
    rf"[\s\-_]*(?:[（(][^（()）]*[）)]|(?:{_VERSION_WORDS})+|v(?:er)?\.?\s*\d+|\d{{3,}})\s*$", re.IGNORECASE,
)
# 同一個檔又下載、又複製了一次時，系統加在檔名最後的
_AGAIN = re.compile(r"[（(](\d+)[）)]\s*$")

# 不是名稱的：只有數字與符號，或掃描、相機、系統自己取的
_NOT_A_NAME = re.compile(r"[\W\d_]*(?:掃描|未命名|新增|文件|檔案|scan(?:ned)?|img|image|dsc|untitled|document|doc|file|page|p)?[\W\d_]*", re.IGNORECASE)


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
    SAME_HERE = "same_here"        # 這個資料夾裡還有別首同名
    PARTLY = "partly"              # 有幾份已經在譜庫裡，其他的沒有
    BROKEN = "broken"              # 有打不開的
    SAME_VOICE = "same_voice"      # 有兩份是同一個聲部
    VERSIONS = "versions"          # 看起來是同一個聲部的不同版本
    UNSURE = "unsure"              # 有認不出聲部的
    SAME_MOVEMENT = "same_movement"  # 一套裡有兩個一樣的樂章
    TITLES = "titles"              # 檔名寫著不只一首的曲名
    NO_TITLE = "no_title"          # 曲名被清掉了
    ROUND = "round"                # 資料夾裡還有別首
    INSIDE = "inside"              # 放在別首的資料夾裡


# 為什麼要看一下：（原因，幾份，哪一首、哪個聲部）
_Why = Tuple[Reason, int, str]


class Known(NamedTuple):
    """譜庫裡有過哪些內容

    Attributes:
        contents: 內容的 MD5 → 哪一首（曲目的編號）；連同換掉了、切開了的，那個聲部、那個版本還在就算
        passed: 匯入時人說不要的檔的內容
        voices: 樂器表上有過哪些聲部，不分第幾部（_instrument_of）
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
    return Known(found, state.passed, frozenset(_instrument_of(book.full(name)) for name in names))


@dataclass(frozen=True)
class Plan:
    """資料夾裡的一首，還沒打開來看：從資料夾與檔名就知道的

    Attributes:
        key: 認得出是哪一首；同一個資料夾裡每一首都不同
        batch: 有哪些檔；一整套的樂章在一起
        wanted: 是哪一首，從名稱猜的
        place: 放在哪一層層資料夾裡，從選的那一個算起
        beside: 資料夾裡還有別首（ROUND），或放在別首的資料夾裡（INSIDE）
        other: beside 說的那一首
        voices: 每個樂章的檔名寫的聲部，不分第幾部（_instrument_of）
    """
    key: str
    batch: FolderBatch
    wanted: Wanted
    place: Tuple[str, ...]
    beside: Optional[Reason] = None
    other: str = ""
    voices: Tuple[FrozenSet[str], ...] = ()


def planned(batches: Sequence[FolderBatch], book: Optional[InstrumentBook] = None) -> List[Plan]:
    """把資料夾裡找到的分成一首一首讀，照放在哪裡的先後；一整套的樂章算一首（ImportBatch 認的），其他的一個資料夾一首

    Args:
        batches: core/import_folders.py 的 folder_batches 分好的
        book: 譜庫的樂器對照；省略時是內建的
    """
    plans = []
    for batch in batches:
        rough = ImportBatch.read(batch, lambda file: ScoreFile(file.path, 1), book)
        singles = [FolderBatch(batch.title, (group,)) for group in batch.groups]
        for one, draft in [(batch, rough.drafts[0])] if rough.is_suite else zip(singles, rough.drafts):
            within = [file.within for group in one.groups for file in group.files]
            drafts = rough.drafts if rough.is_suite else [draft]
            plans.append(Plan(
                one.groups[0].files[0].origin or one.groups[0].files[0].path, one, draft.wanted, _common(within),
                voices=tuple(frozenset(_instrument_of(file.voice) for file in each.parts if file.certain) for each in drafts),
            ))
    plans.sort(key=lambda plan: [name_order(name) for name in plan.place])
    direct = {plan.place: plan for plan in plans if any(file.within == plan.place for group in plan.batch.groups for file in group.files)}

    def beside(plan: Plan) -> Tuple[Optional[Reason], str]:
        """跟哪一首的檔放在同一個資料夾裡；同名的另外說（SAME_HERE、COPY）"""
        if direct.get(plan.place) is plan:
            under = [
                each for each in plans if len(each.place) > len(plan.place) and each.place[:len(plan.place)] == plan.place
                and each.wanted.title != plan.wanted.title
            ]
            if under:
                return Reason.ROUND, under[0].wanted.title
        for level in range(len(plan.place) - 1, 1, -1):
            above = direct.get(plan.place[:level])
            if above is not None and above.wanted.title != plan.wanted.title and sum(each.place[:level] == above.place for each in plans) <= _MOST_INSIDE + 1:
                return Reason.INSIDE, above.wanted.title
        return None, ""
    return [Plan(plan.key, plan.batch, plan.wanted, plan.place, *beside(plan), plan.voices) for plan in plans]


class OldPiece:
    """讀好的一首，或一整套

    Attributes:
        plan: 從名稱知道的
        batch: 要放的，人在匯入頁改的就是它；放好了的、說不要的樂章不在裡面
        drafts: 讀到的每一個樂章，不管放好了沒有
        failure: 剛剛匯入時為什麼沒有放進去；沒有這回事時為 None
        is_seen: 人單獨看過；打不開而當成不要的，看過就不再提
    """

    def __init__(self, plan: Plan, batch: ImportBatch):
        """
        Args:
            plan: 從名稱知道的
            batch: 打開來看過、猜好的
        """
        self.plan, self.batch, self.drafts = plan, batch, tuple(batch.drafts)
        self.failure: Optional[Exception] = None
        self.is_seen = False
        self._aside: Tuple[ImportDraft, ...] = ()  # 人說不要的樂章
        for draft in self.drafts:
            _leave_out_copies(draft)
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
        place: 有別首同名時放在哪個資料夾，寫到分得出來的那一層；沒有同名的是空字串
        alike: 譜庫裡曲名差一點、多半不是同一首的；沒有時為空字串
        answers: 跟譜庫同名的怎麼放（PieceImport.answer），一整套的只有一個，不是一套的每一首一個
    """
    piece: OldPiece
    section: Section
    reason: Optional[Reason] = None
    count: int = 0
    name: str = ""
    place: str = ""
    alike: str = ""
    answers: Tuple[Optional[Answer], ...] = (None,)

    @property
    def suites(self) -> List[List[PieceImport]]:
        """匯入要放什麼（CatalogCore.import_each）；可以直接放的才有意義"""
        batch = self.piece.batch
        if batch.is_suite:
            return [batch.chosen(self.answers[0])]
        return [[draft.chosen(answer)] for draft, answer in zip(batch.drafts, self.answers)]


class OldLibrary:
    """搬舊的譜庫的那一張清單"""

    def __init__(self, plans: Sequence[Plan] = ()):
        """
        Args:
            plans: 找到的每一首（planned）；還不知道時是空的，之後以 plan 給
        """
        self.plan(plans)
        self.pieces: List[OldPiece] = []
        self._unchecked: Set[str] = set()
        self._checks_new = True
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
        if not self._checks_new:
            self._unchecked.add(piece.key)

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

    def check_all(self, on: bool) -> None:
        """全勾或全不勾，連同之後才讀到的"""
        self._checks_new = on
        self._unchecked = set() if on else {piece.key for piece in self.pieces}

    def chosen(self, verdicts: Sequence[Verdict]) -> List[Verdict]:
        """按「匯入」要放的：可以直接放、勾著的"""
        return [each for each in verdicts if each.section is Section.READY and self.is_checked(each.piece.key)]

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
            for key in title_keys(each.wanted.title, each.wanted.form):
                named.setdefault(key, []).append(each)
        copies = self._copies(placed)
        found = []
        for piece in self.pieces:
            wanted = piece.wanted
            alike_named = {each.key: each for key in title_keys(wanted.title, wanted.form) for each in named.get(key, ())}
            same = [other for other in alike_named.values() if other.key != piece.key and not _is_told_apart(wanted, other.wanted)]
            place = _place_words(piece.plan.place, [other.place for other in same])
            if piece.key in placed:
                found.append(Verdict(piece, Section.PLACED, place=place))
                continue
            batch = piece.batch
            answered = [self._ask(view, draft) for draft in (batch.drafts[:1] if batch.is_suite else batch.drafts)]
            asked = next((each for each, _alike in answered if each.answer is None and each.asks is not Asks.NOTHING), answered[0][0])
            answers, alike = tuple(each.answer for each, _alike in answered), answered[0][1]
            same = [other for other in same if other.key not in placed and copies.get(other.key) is not piece]
            reason = self._reason(piece, asked, same, place, known, titles, copies.get(piece.key))
            if reason is None:
                found.append(Verdict(piece, Section.READY, place=place, alike=alike, answers=answers))
            else:
                found.append(Verdict(piece, Section.LOOK, *reason, place, alike, answers))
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
        return [_Named(plan.key, read[plan.key].wanted if plan.key in read else plan.wanted, plan.place) for plan in self.plans]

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
            return Reason.SAME_HERE, len(same) + 1, place
        kept = [known.contents[content] for content in contents if content in known.contents]
        if len(kept) > 1 or kept and len(contents) <= _FEW:
            return Reason.PARTLY, len(kept), titles.get(Counter(kept).most_common(1)[0][0], "")
        own = self._why_itself(piece, known)
        if own is not None:
            return own
        if piece.failure is not None:  # 譜庫剛好變了；看得出是哪一種的上面說了
            return Reason.NOT_PLACED, 0, ""
        return (piece.plan.beside, 0, piece.plan.other) if piece.plan.beside else None

    def _why_itself(self, piece: OldPiece, known: Known) -> Optional[_Why]:
        """只看它自己的檔為什麼要看一下；看過而沒有改的不重看：一首讀好就重寫一次清單，每次都重看會頓"""
        batch, files = piece.batch, piece.files
        wording = tuple(draft.book.wording for draft in batch.drafts)
        now = known.voices, piece.is_seen, piece.title, batch.is_suite, tuple(draft.movement for draft in batch.drafts), wording, tuple(
            (id(file), id(file.file), file.kind, file.voice, file.certain) for file in files)
        before = self._own.get(id(piece))
        if before is None or before[0] != now:
            before = self._own[id(piece)] = now, self._look_itself(piece, known)
        return before[1]

    def _look_itself(self, piece: OldPiece, known: Known) -> Optional[_Why]:
        """_why_itself 的內裡"""
        files, drafts, batch = piece.files, piece.batch.drafts, piece.batch
        broken = sum(file.file.defect is not None and not (piece.is_seen and file.kind is FileKind.SKIP) for file in files)
        if broken:
            return Reason.BROKEN, broken, ""
        repeated = next((draft.written(file) for draft in drafts for file in draft.repeated), None)
        if repeated is not None:
            return Reason.SAME_VOICE, 2, repeated
        versions = next(filter(None, map(_with_versions, drafts)), None)
        if versions is not None:
            return Reason.VERSIONS, 0, versions
        unsure = sum(not file.certain or self._is_strange(file.voice, draft.book, known) for draft in drafts for file in draft.parts)
        if unsure:
            return Reason.UNSURE, unsure, ""
        if not piece.title:
            return Reason.NO_TITLE, 0, ""
        if batch.repeats_a_movement:
            return Reason.SAME_MOVEMENT, 0, ""
        others = {} if batch.is_suite else _titles_in(files, drafts[0].book.knows)
        return (Reason.TITLES, len(others), "") if len(others) > 1 else None

    def _is_strange(self, voice: str, book: InstrumentBook, known: Known) -> bool:
        """檔名寫了，但不像聲部的名稱：「0312」「scan001」；或不是認得的樂器、譜庫裡沒有，也只有這一處用到

        Args:
            voice: 聲部名稱
            book: 譜庫的樂器對照
            known: 譜庫裡有過哪些聲部
        """
        instrument = _instrument_of(voice)
        if _NOT_A_NAME.fullmatch(voice):
            return True
        if names_an_instrument(voice) or book.knows(voice) or any(detect_section(voice, each) != OTHER_SECTION for each in OrchestraType):
            return False
        return instrument not in known.voices and instrument not in self._common_voices


class _Named(NamedTuple):
    """資料夾裡的一首：哪一首、叫什麼、放在哪裡"""
    key: str
    wanted: Wanted
    place: Tuple[str, ...]


def _is_known(contents: Set[str], known: Known) -> bool:
    """全部都在譜庫裡或說過不要，而且至少有一份在譜庫裡"""
    return any(content in known.contents for content in contents) and all(
        content in known.contents or content in known.passed for content in contents
    )


def _instrument_of(voice: str) -> str:
    """比對聲部用的寫法，不分第幾部：「新笛 I」與「新笛 II」一樣；voice 是存進譜庫的寫法"""
    return voice_key(voice)[0]


def _is_told_apart(one: Wanted, other: Wanted) -> bool:
    """同名的兩首分得出來：兩邊都寫了作曲家或編曲者，而且不同"""
    pairs = (text_key(one.composer), text_key(other.composer)), (text_key(one.arranger), text_key(other.arranger))
    return any(mine and theirs and mine != theirs for mine, theirs in pairs)


def _common(places: Sequence[Tuple[str, ...]]) -> Tuple[str, ...]:
    """都在哪一層資料夾底下"""
    return tuple(os.path.commonprefix(list(places)))


def _place_words(place: Tuple[str, ...], others: Sequence[Tuple[str, ...]]) -> str:
    """放在哪個資料夾，從最裡面那一層往外寫，寫到跟別首分得出來；沒有別首時為空字串"""
    if not others:
        return ""
    size = next((size for size in range(1, len(place)) if all(each[-size:] != place[-size:] for each in others)), len(place))
    return "/".join(place[-size:])


def _titles_in(files: Sequence[DraftFile], knows: Knows) -> Dict[str, str]:
    """檔名寫著哪幾個曲名；一個包含另一個的算同一個。knows 看一段字整個是不是一種樂器"""
    titles: Dict[str, str] = {}
    for title in sorted(filter(None, (title_in_name(file.name, knows) for file in files)), key=len):
        key = text_key(title)
        if not any(key in other or other in key for other in titles):
            titles[key] = title
    return titles


def _split_version(file: DraftFile) -> Tuple[str, str]:
    """聲部名稱拿掉後面說哪一版的，與拿掉的：「二胡（新）」是二胡與「（新）」。檔名最後的「(1)」是同一個檔又複製了一次，不是第一部"""
    voice, again = file.voice.strip(), _AGAIN.search(os.path.splitext(file.name)[0])
    if again and split_numbers(voice).numbers == (int(again[1]),):
        return split_numbers(voice).words.strip(), again[0]
    name = voice
    while (shorter := _VERSION.sub("", name).strip()) and shorter != name:
        name = shorter
    return name, voice[len(name):]


def _leave_out_copies(draft: ImportDraft) -> None:
    """同一個聲部有兩份、內容一模一樣的（資料夾旁邊還放著它的壓縮檔、「二胡 (1)」），只留一份，不必問人"""
    kept = {(draft.score.file.content, "")} if draft.score is not None else set()
    for file in draft.parts:
        what = file.file.content, "" if holds_score(file.voice) else voice_key(_split_version(file)[0])
        if file.file.content and what in kept:
            file.kind = FileKind.SKIP
        kept.add(what)


def _with_versions(draft: ImportDraft) -> Optional[str]:
    """哪個聲部看起來有不同的版本：「二胡」與「二胡（新）」；沒有時為 None。「揚琴（線譜）」與「揚琴（簡譜）」是兩個聲部"""
    if draft.score is not None and any(holds_score(file.voice) for file in draft.parts):
        return draft.score.voice
    groups: Dict[str, List[Tuple[str, str]]] = {}
    for file in draft.parts:
        name, rest = _split_version(file)
        groups.setdefault(voice_key(name), []).append((name, rest))
    return next((
        draft.write(group[0][0]) for group in groups.values()
        if len(group) > 1 and any(not rest or _SAYS_VERSION.search(rest) for _name, rest in group)
    ), None)
