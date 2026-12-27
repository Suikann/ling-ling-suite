# -*- coding: utf-8 -*-
"""
判斷不了的改動與人選的：哪一處、怎麼了、有哪些選擇，選了要做什麼

收進（core/catalog_take_in.py）判斷不了的一處是一個 UndecidedChange，不分是哪一頁、哪一種，畫面（ui/decide_bar.py）照它寫，
不認得個別的種類。每個選擇（Choice）寫成幾個步驟：把人本來該在頁上打的補打上去（Typed）、不要這一列（Dropped）、
放回（PutBack）、從譜庫移除（Removed）、編號重複的列裡哪一列是原本的（Original）。照做之後再走一次平常的收進，所以選完之後的檢查、資料夾與紀錄都跟人直接在
頁上改好一樣，仍不合的照樣再列出。

加一種：在 UndecidedKind 與 KIND_TITLES 各加一項，收那一頁時以 Turn.undecide（core/catalog_take_in_turn.py）交出 UndecidedChange，
選擇由上面的步驟組成。「從譜庫移除」每一頁移除的東西不同，在 core/catalog_removal.py 各有一個做法。

從列出到選好之間頁或譜庫可能又變了：寫入前重新比對，人看到的（situation）完全相同時才照做，不同的重新列出。
文字以 Phrase 帶著，顯示時才照介面語言寫，所以換了語言也比得出是不是同一處。

使用範例：
    from core.catalog_decisions import Picked, matched
    change = opened.undecided[0]
    [choice.text.text for choice in change.choices]       # ["放回", "從譜庫移除"]
    catalog.settle([Picked(change, 0)])                 # 選了放回
"""
import hashlib
from dataclasses import asdict, dataclass, field, replace
from enum import Enum
from typing import Any, Dict, Iterable, List, Mapping, Sequence, Tuple, Union

from core.catalog_page_compare import is_added_row
from core.catalog_pages import LinkedText, drive_id_of
from core.locale import Phrase


@dataclass(frozen=True)
class PageSpot:
    """頁上的一處：「查看」的頁、哪一筆與欄

    Attributes:
        page: 頁的名稱
        row_id: 頁上那一列的編號；人新增、還沒登記的列是暫時的編號（added_row_id）
        key: 欄的鍵；整列時為空字串
        piece_id: 屬於哪首曲目；還沒登記的列為空字串
        title: 曲目的顯示文字；還沒登記的列是填的曲名，沒填時寫第幾列
        record: 曲目裡的哪一筆（例如版本、聲部）；不必分時為空字串
        column: 欄名，照譜庫目錄的欄位語言（跟試算表上看到的一樣）；整列時為空字串
    """
    page: str
    row_id: str
    key: str
    piece_id: str
    title: str
    record: str = ""
    column: str = ""

    @property
    def cell(self) -> Tuple[str, str, str]:
        """哪一頁的哪一格（曲目改了名稱也認得）"""
        return self.page, self.row_id, self.key


# --- 哪一處、怎麼了 ---


class UndecidedKind(Enum):
    """判斷不了的種類"""
    INDISTINCT = "indistinct"        # 改完跟另一首曲目分不出來；新增的列跟既有曲目完全相同、又沒有版本名稱
    EDITION_NAME = "edition_name"    # 曲目有兩個以上版本，改完沒有名稱或同名；新增的版本跟既有的同名
    UNNAMED_EDITION = "unnamed_edition"    # 曲目要有第二個版本，原本的版本還沒有名稱
    UNKNOWN_PIECE = "unknown_piece"        # 填的曲名對不到曲目，或對到兩首以上
    UNKNOWN_EDITION = "unknown_edition"    # 填的版本不是那首曲目的、有幾個同名的，或一定要寫卻沒寫
    FOLDER = "folder"                # 資料夾連結讀不到，或已經是別的版本的資料夾
    BOTH_CHANGED = "both_changed"    # 同一格在頁上與譜庫改成不同的值（或不知道上次寫的是什麼）
    ROWS_DIFFER = "rows_differ"      # 同一首曲目的幾列改成不同的值
    MOVEMENT = "movement"            # 新增的列寫的樂章對不到，或版本分樂章卻沒寫
    VOICE = "voice"                  # 新增或改名的聲部，那一處已經有了
    FILE = "file"                    # 分譜連結讀不到，或不是 PDF
    CONCERT = "concert"              # 新增的演出對得上兩場以上
    ON_HUAXIA = "on_huaxia"          # 譜還在華夏上的一列換成別首、別的樂章
    MISSING = "missing"              # 少了一列
    EMPTIED = "emptied"              # 整列的內容都清掉了
    ORIGINAL = "original"            # 複製一列來改，兩列都改過，分不出哪一列是原本那筆


# 種類 → 名稱（字串鍵）
KIND_TITLES: Dict[UndecidedKind, str] = {
    UndecidedKind.INDISTINCT: "decide.kind.indistinct",
    UndecidedKind.CONCERT: "decide.kind.concert",
    UndecidedKind.ON_HUAXIA: "decide.kind.on_huaxia",
    UndecidedKind.EDITION_NAME: "decide.kind.edition_name",
    UndecidedKind.UNNAMED_EDITION: "decide.kind.edition_name",
    UndecidedKind.UNKNOWN_PIECE: "decide.kind.unknown_piece",
    UndecidedKind.UNKNOWN_EDITION: "decide.kind.unknown_edition",
    UndecidedKind.FOLDER: "decide.kind.folder",
    UndecidedKind.BOTH_CHANGED: "decide.kind.values",
    UndecidedKind.ROWS_DIFFER: "decide.kind.values",
    UndecidedKind.MOVEMENT: "decide.kind.movement",
    UndecidedKind.VOICE: "decide.kind.voice",
    UndecidedKind.FILE: "decide.kind.file",
    UndecidedKind.MISSING: "decide.kind.missing",
    UndecidedKind.EMPTIED: "decide.kind.emptied",
    UndecidedKind.ORIGINAL: "decide.kind.original",
}


# --- 選了要做什麼 ---


@dataclass(frozen=True)
class Typed:
    """在一格打字：cell 是內容，給了 field 時是人在那個欄位填的"""
    row_id: str
    key: str
    cell: LinkedText = LinkedText()
    field: str = ""


@dataclass(frozen=True)
class Settled:
    """一格照頁上的：把譜庫現在的值（cell）當成上次寫的，頁上不同的就是人改的"""
    row_id: str
    key: str
    cell: LinkedText = LinkedText()


@dataclass(frozen=True)
class Dropped:
    """刪掉人新增、還沒登記的一列"""
    row_id: str


@dataclass(frozen=True)
class PutBack:
    """把頁上少了的一列放回"""
    row_id: str


@dataclass(frozen=True)
class Removed:
    """從譜庫移除頁上一列的那一筆（core/catalog_removal.py）"""
    row_id: str


@dataclass(frozen=True)
class Original:
    """編號重複的幾列裡，第 number 列是原本那筆，其餘是人新增的"""
    row_id: str
    number: int


Step = Union[Typed, Settled, Dropped, PutBack, Removed, Original]


@dataclass(frozen=True)
class ChoiceField:
    """選了之後要填的一個欄位

    Attributes:
        key: 欄位的鍵（Typed.field）
        label: 欄位的名稱
        hint: 還沒填時顯示的提示
        options: 只能從這幾個裡面挑；空的時自己打字
        link: 要填 Drive 的連結
    """
    key: str
    label: Phrase
    hint: Phrase
    options: Tuple[str, ...] = ()
    link: bool = False

    def accepts(self, text: str) -> bool:
        """填的算不算填好了"""
        if self.options:
            return text in self.options
        return bool(drive_id_of(LinkedText(text)) if self.link else text.strip())


@dataclass(frozen=True)
class Choice:
    """一個選擇

    Attributes:
        text: 按鈕上的字
        steps: 選了要做的，依先後
        fields: 要填的欄位；不必填時為空的
        note: 選了會連帶做的事，寫在按鈕下面
        danger: 會移除東西
    """
    text: Phrase
    steps: Tuple[Step, ...] = field(default=(), compare=False)
    fields: Tuple[ChoiceField, ...] = ()
    note: Tuple[Phrase, ...] = ()
    danger: bool = False

    @property
    def puts_back(self) -> bool:
        """是不是把頁上少了的一列放回"""
        return any(isinstance(step, PutBack) for step in self.steps)

    def filled(self, values: Mapping[str, str]) -> bool:
        """要填的都填好了沒有（values 是欄位的鍵 → 填的字）"""
        return all(entry.accepts(values.get(entry.key, "")) for entry in self.fields)


@dataclass(frozen=True)
class Comparison:
    """並排比較：heads 是要比的幾邊，rows 每一列是（欄名，各邊的值）"""
    heads: Tuple[Phrase, ...] = ()
    rows: Tuple[Tuple[str, Tuple[str, ...]], ...] = ()


@dataclass(frozen=True)
class UndecidedChange:
    """判斷不了的一處：不收，原樣留在頁上，等人選

    Attributes:
        spot: 哪一處
        kind: 種類
        reason: 怎麼了
        choices: 有哪些選擇，依畫面上的先後
        comparison: 並排比較；沒有要比的時為空的
        basis: 判斷時看的、畫面上沒寫的內容：變了就不是同一回事
    """
    spot: PageSpot
    kind: UndecidedKind
    reason: Phrase
    choices: Tuple[Choice, ...] = ()
    comparison: Comparison = Comparison()
    basis: Tuple[str, ...] = ()

    @property
    def situation(self) -> tuple:
        """人看到的全部：相同才是同一回事。新增的列不看在第幾列，上面插了一列仍是它"""
        spot = replace(self.spot, row_id="") if is_added_row(self.spot.row_id) else self.spot
        return spot, self.kind, self.reason, self.choices, self.comparison, self.basis

    @property
    def mark(self) -> str:
        """situation 的短記號：存得下來，關掉再開也認得出是不是同一回事"""
        spot, kind, reason, choices, *others = self.situation
        told = (spot, kind.value, reason, [replace(choice, steps=()) for choice in choices], *others)
        return hashlib.md5(repr(told).encode("utf-8")).hexdigest()

    @property
    def place(self) -> Tuple[str, str]:
        """哪一頁的哪一筆，怎麼了不算；新增的列以填的曲名與哪一筆認"""
        spot = self.spot
        return spot.page, f"{spot.title}\n{spot.record}" if is_added_row(spot.row_id) else spot.row_id


# --- 人選的 ---


@dataclass(frozen=True)
class Picked:
    """人替一處選的

    Attributes:
        change: 列出來的那一處
        choice: 選了第幾個（從 0 起算）
        values: 填的：（欄位的鍵，字）
    """
    change: UndecidedChange
    choice: int
    values: Tuple[Tuple[str, str], ...] = ()

    @property
    def mark(self) -> str:
        """是哪一處"""
        return self.change.mark


@dataclass(frozen=True)
class Answered:
    """同 Picked，只記得是哪一處：跟著譜庫一起存，關掉再開還照做

    Attributes:
        mark: 是哪一處（UndecidedChange.mark）
        choice: 選了第幾個（從 0 起算）
        values: 填的：（欄位的鍵，字）
    """
    mark: str
    choice: int
    values: Tuple[Tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Retyped:
    """看不懂的一格，人在泠靈裡重打的；像人本來就在頁上這樣打的

    Attributes:
        spot: 哪一格
        typed: 頁上現在寫的：之後又有人改過就不照做
        text: 重打的
        kept: 重打的人看到譜庫現在是什麼（UnreadCell.kept）；之後譜庫又改過的，算兩邊都改
    """
    spot: PageSpot
    typed: str
    text: str
    kept: str = ""


# 人選的與重打的，跟著下一次寫入一起做（services/catalog_writer.py）
Pick = Union[Picked, Answered]
Decision = Union[Pick, Retyped]


def answers(decision: Decision, each: Any) -> bool:
    """人選的、重打的，是不是這一處

    Args:
        decision: 人選的或重打的
        each: 判斷不了的一處（UndecidedChange），或看不懂的一格（core/catalog_take_in_report.py 的 UnreadCell）
    """
    if isinstance(each, UndecidedChange):
        return not isinstance(decision, Retyped) and decision.mark == each.mark
    return isinstance(decision, Retyped) and decision.spot.cell == each.spot.cell and decision.typed == each.typed


def matched(
    undecided: Iterable[UndecidedChange], decisions: Sequence[Pick],
) -> Tuple[List[Tuple[UndecidedChange, Pick]], List[Pick]]:
    """重新比對出來的 undecided 裡，跟選的時候相同的照選的做；列號以重新讀到的為準

    Args:
        undecided: 寫入前一刻判斷不了的
        decisions: 人選的

    Returns:
        （重新比對出來的那一處與人選的，已經不是同一回事、沒有照做的）；兩列一模一樣時一列只用掉一個
    """
    waiting = list(decisions)
    chosen = []
    for change in undecided:
        mark = change.mark
        decision = next((each for each in waiting if each.mark == mark), None)
        if decision is not None:
            waiting.remove(decision)
            chosen.append((change, decision))
    return chosen, waiting


# --- 存成檔案 ---


def packed_decision(decision: Union[Answered, Retyped]) -> Dict[str, Any]:
    """換成可以存成 JSON 的樣子"""
    return asdict(decision)


def unpacked_decision(data: Any) -> Union[Answered, Retyped]:
    """packed_decision 的反方向

    Raises:
        ValueError: 內容壞了
    """
    try:
        if "mark" in data:
            return Answered(data["mark"], data["choice"], tuple((key, text) for key, text in data["values"]))
        return Retyped(PageSpot(**data["spot"]), data["typed"], data["text"], data["kept"])
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError(f"unreadable decision: {error}") from error
