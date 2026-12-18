# -*- coding: utf-8 -*-
"""
整理譜庫的計畫：把已經在譜庫裡的舊資料夾整理成資料夾規則的樣子，改動前列出「現在、整理後」的對照

計畫是純資料，由譜庫服務（CatalogService.reorganize_plan）讀完譜庫目錄與 Drive 後以 reorganize_plan 算出，
確認之前不動 Drive；畫面只負責顯示與勾選，交回 ReorganizeChoices，譜庫服務照它執行（CatalogService.reorganize）。

規則：
- 已登記的曲目資料夾（版本記的 Drive 資料夾）：曲目只有一個版本時搬進「樂譜」、改成 piece_folder_name；
  有兩個以上版本時收進「樂譜」裡同一個曲目資料夾，各改成 edition_folder_name（曲目資料夾怎麼認與新建版本的
  CatalogService._edition_folder 共用 piece_folder_of）。還沒有曲目資料夾時在「樂譜」裡新建（名稱同 piece_folder_name）；
  「樂譜」裡已有同名、沒登記、裡面什麼都沒有的資料夾時沿用它（上次建好曲目資料夾、還沒搬進任何版本就中斷了）；
  裡面有東西的同名資料夾是人建的，不沿用，照樣列為還沒登記的資料夾。
- 已經在該在的資料夾裡、名稱也照規則的不列。已經在該在的資料夾裡、名稱是人取的照樣列出，預設不勾：
  不勾就不改，下次整理一樣列出、一樣不勾，所以自訂的名稱不會被改回來，不必另外記。
- 還沒登記的資料夾：根目錄與「樂譜」裡，不是任何版本的資料夾、也不在任何版本資料夾上層的資料夾，
  預設不動，可以登記為曲目（搬進「樂譜」、照規則改名）或移到「雜項」。「雜項」本身與裡面的東西不列。
- 混在一起的樂章：版本資料夾裡（不在任何樂章資料夾裡的）登記到樂章的檔，搬進那個樂章的樂章資料夾
  （movement_folder_name），原本的分譜、聲部組子資料夾保留在樂章資料夾底下。位置與存入同一個算法
  （core/deposit.py 的 placed_folders、tree_by_key），所以分開之後重新存入時跳過。沒登記的檔不猜樂章，
  留在原處並列出（版本資料夾有樂章要分時才列）。登記到整首的檔本來就放在版本資料夾，不動也不列。
- 只搬移與改名，檔案與資料夾的 ID 不變。計畫從 Drive 現況算出，所以中途失敗或取消後重新算出的計畫只剩還沒做的。

一首曲目一張卡片（PieceCard），要動的資料夾各一列（FolderStep），混在一起的樂章各一列（MovementSplit），
沒登記樂章的檔每個版本資料夾一列（UnsortedFiles）；還沒登記的資料夾各一張（LooseFolder）。

使用範例：
    from core.catalog_reorganize import ReorganizeChoices, reorganize_summary
    plan = catalog.reorganize_plan(root_folder_id)
    choices = plan.default_choices()                      # 預設勾選的資料夾照規則的名稱，沒登記的都不動
    summary = reorganize_summary(plan, choices)           # 搬移、改名、分出樂章資料夾、登記、移到「雜項」各幾個
"""
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Collection, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from core.catalog_display import edition_folder_name, piece_folder_name, piece_text
from core.catalog_models import Composer, DriveFile, Edition, Movement, Part, Piece, sort_order_key
from core.deposit import folder_key, movement_folder_name, placed_folders, tree_by_key

# 路徑裡的譜庫根資料夾（畫面寫成「（根目錄）」）
ROOT_MARK = ""
# 往上找資料夾所在路徑時最多走幾層
MAX_PATH_DEPTH = 20


class FolderTarget(Enum):
    """資料夾整理後的上層"""
    SCORES = "scores"               # 「樂譜」
    PIECE_FOLDER = "piece_folder"   # 曲目資料夾（PieceCard.piece_folder_id，空字串時新建）


class FolderNote(Enum):
    """列在資料夾下面的一行說明"""
    TO_SCORES = "to_scores"                                          # 搬進「樂譜」，照規則改名
    INTO_PIECE_FOLDER = "into_piece_folder"                          # 版本收進同一個曲目資料夾，各用版本名稱
    NAMED_BY_HAND = "named_by_hand"                                  # 已在「樂譜」裡，名稱是人取的
    NAMED_BY_HAND_IN_PIECE_FOLDER = "named_by_hand_in_piece_folder"  # 已在曲目資料夾裡，名稱是人取的


@dataclass(frozen=True)
class FolderStep:
    """計畫裡一個要搬移或改名的已登記資料夾

    Attributes:
        folder_id: 資料夾的 Drive ID
        edition_id: 它是哪個版本的資料夾；曲目資料夾本身為空字串
        path: 現在的完整路徑，由外而內的名稱，最後一個是它自己；在譜庫根資料夾底下時第一個是 ROOT_MARK
        parents: 現在所在的資料夾
        target: 整理後的上層
        name: 照規則的名稱（對照表裡可以改）
        checked: 預設勾不勾
        note: 說明
        files: 裡面（含各層子資料夾）有幾份 PDF
    """
    folder_id: str
    edition_id: str
    path: Tuple[str, ...]
    parents: Tuple[str, ...]
    target: FolderTarget
    name: str
    checked: bool
    note: FolderNote
    files: int = 0

    @property
    def current_name(self) -> str:
        """現在的名稱"""
        return self.path[-1]


@dataclass(frozen=True)
class MixedFile:
    """混在一起、要搬進樂章資料夾的一份檔

    Attributes:
        file_id: 檔案的 Drive ID
        name: 檔名（不改）
        parents: 現在所在的資料夾
        folders: 整理後在版本資料夾下的子資料夾（由外而內，樂章資料夾在最前面，接著原本的分譜、聲部組子資料夾）
    """
    file_id: str
    name: str
    parents: Tuple[str, ...]
    folders: Tuple[str, ...]


@dataclass(frozen=True)
class MovementSplit:
    """版本資料夾裡混在一起的一個樂章：依分譜登記把它的檔搬進樂章資料夾

    Attributes:
        edition_id: 版本 ID
        movement_id: 樂章 ID
        edition_folder_id: 版本資料夾的 Drive ID
        edition_path: 版本資料夾現在的完整路徑（同 FolderStep.path）
        name: 樂章資料夾名稱（movement_folder_name）
        files: 要搬的檔
        subfolders: 版本資料夾下已有的子資料夾：比對鍵（folder_key）→ Drive ID（同名的只認先列到的那個，同存入）
        checked: 預設勾不勾
    """
    edition_id: str
    movement_id: str
    edition_folder_id: str
    edition_path: Tuple[str, ...]
    name: str
    files: Tuple[MixedFile, ...]
    subfolders: Mapping[Tuple[str, ...], str] = field(default_factory=dict)
    checked: bool = True

    @property
    def key(self) -> Tuple[str, str]:
        """在 ReorganizeChoices.movements 裡認它的鍵：（版本 ID，樂章 ID）"""
        return self.edition_id, self.movement_id


@dataclass(frozen=True)
class UnsortedFiles:
    """有樂章要分的版本資料夾裡沒登記的檔：不猜樂章，留在原處

    Attributes:
        edition_id: 版本 ID
        edition_folder_id: 版本資料夾的 Drive ID
        edition_path: 版本資料夾現在的完整路徑（同 FolderStep.path）
        names: 檔名，依列出的順序
    """
    edition_id: str
    edition_folder_id: str
    edition_path: Tuple[str, ...]
    names: Tuple[str, ...]


@dataclass(frozen=True)
class PieceCard:
    """一首曲目要整理的資料夾

    Attributes:
        piece_id: 曲目 ID
        title: 曲目的顯示文字（piece_text）
        folders: 要搬移或改名的資料夾；曲目資料夾本身有要改的時排第一
        piece_folder_id: 兩個以上版本時已有的曲目資料夾；還沒有時為空字串（要收進它時在「樂譜」裡新建）
        piece_folder_name: 曲目資料夾照規則的名稱，也是新建時的名稱
        piece_folder_path: 已有的曲目資料夾現在的完整路徑（同 FolderStep.path）；還沒有時為空
        movements: 混在一起的樂章，依版本、樂章的順序
        unsorted: 有樂章要分的版本資料夾裡沒登記的檔，每個版本資料夾一列（沒有時不列）
    """
    piece_id: str
    title: str
    folders: Tuple[FolderStep, ...]
    piece_folder_id: str = ""
    piece_folder_name: str = ""
    piece_folder_path: Tuple[str, ...] = ()
    movements: Tuple[MovementSplit, ...] = ()
    unsorted: Tuple[UnsortedFiles, ...] = ()


@dataclass(frozen=True)
class LooseFolder:
    """根目錄或「樂譜」裡還沒登記的資料夾

    Attributes:
        folder_id: 資料夾的 Drive ID
        path: 現在的完整路徑（同 FolderStep.path）
        parents: 現在所在的資料夾
        files: 裡面（含各層子資料夾）有幾份 PDF
    """
    folder_id: str
    path: Tuple[str, ...]
    parents: Tuple[str, ...]
    files: int = 0

    @property
    def name(self) -> str:
        """現在的名稱"""
        return self.path[-1]


@dataclass(frozen=True)
class NewPiece:
    """把還沒登記的資料夾登記成的曲目：曲名、作曲家（全名或簡稱）、編曲者與區別"""
    title: str
    composer: str = ""
    arranger: str = ""
    distinction: str = ""


@dataclass(frozen=True)
class ReorganizeChoices:
    """對照表上勾選與填寫的結果

    Attributes:
        names: 勾了的已登記資料夾（Drive ID）→ 整理後的名稱；沒勾的不在裡面
        register: 要登記為曲目的還沒登記的資料夾（Drive ID）→ 曲目
        misc: 要移到「雜項」的還沒登記的資料夾（Drive ID）
        movements: 勾了的混在一起的樂章（MovementSplit.key）
    """
    names: Mapping[str, str] = field(default_factory=dict)
    register: Mapping[str, NewPiece] = field(default_factory=dict)
    misc: Tuple[str, ...] = ()
    movements: Tuple[Tuple[str, str], ...] = ()


@dataclass(frozen=True)
class ReorganizePlan:
    """整理譜庫的計畫

    Attributes:
        root_folder_id: 譜庫根資料夾的 Drive ID
        scores_folder_id: 「樂譜」的 Drive ID；還沒有時為空字串（整理時建立）
        scores_folder_name: 「樂譜」現在的名稱；還沒有時是照譜庫目錄語言取的名稱
        locale: 譜庫目錄的語言（新取的資料夾名稱照它）
        cards: 有資料夾要整理的曲目
        loose: 還沒登記的資料夾
        pieces: 譜庫裡全部的曲目（登記為曲目時判斷分不分得出來）
        composers: 作曲家工作表的全部作曲家
    """
    root_folder_id: str
    scores_folder_id: str
    scores_folder_name: str
    locale: str
    cards: Tuple[PieceCard, ...] = ()
    loose: Tuple[LooseFolder, ...] = ()
    pieces: Tuple[Piece, ...] = ()
    composers: Tuple[Composer, ...] = ()

    def default_choices(self) -> ReorganizeChoices:
        """預設的選擇：預設勾的資料夾照規則的名稱、預設勾的樂章，還沒登記的都不動"""
        return ReorganizeChoices(
            names={step.folder_id: step.name for card in self.cards for step in card.folders if step.checked},
            movements=tuple(split.key for card in self.cards for split in card.movements if split.checked),
        )

    def new_piece_folder_name(self, piece: NewPiece) -> str:
        """還沒登記的資料夾登記成 piece 後的資料夾名稱（作曲家以全名或簡稱對到已有的作曲家，對不到時照寫的）"""
        composer = piece.composer.strip()
        known = next((c for c in self.composers if composer and composer in (c.name.strip(), c.name_short.strip())), None)
        composers = [known] if known is not None else [Composer(id="new", name=composer)] if composer else []
        return piece_folder_name(
            Piece(title=piece.title, composer_id=composers[0].id if composers else "", arranger=piece.arranger,
                  distinction=piece.distinction),
            composers, self.locale,
        )


@dataclass(frozen=True)
class ReorganizeSummary:
    """照選擇整理會做的事：搬移幾個資料夾、改名幾個、分出幾個樂章資料夾（共幾份）、登記幾首、移到「雜項」幾個"""
    moves: int = 0
    renames: int = 0
    registers: int = 0
    misc: int = 0
    movement_folders: int = 0
    movement_files: int = 0


@dataclass(frozen=True)
class DriveState:
    """算計畫要的 Drive 現況（譜庫服務讀好交給 reorganize_plan）

    Attributes:
        root_folder_id: 譜庫根資料夾的 Drive ID
        scores_folder_id: 「樂譜」的 Drive ID；還沒有或已經不在時為空字串
        scores_folder_name: 「樂譜」現在的名稱；還沒有時是照譜庫目錄語言取的名稱
        misc_folder_id: 「雜項」的 Drive ID；還沒有時為空字串
        root_folders: 根資料夾裡的資料夾（不在垃圾桶的）
        scores_folders: 「樂譜」裡的資料夾（不在垃圾桶的）
        folders: 讀到的資料夾（ID → 現在的樣子）：根資料夾與「樂譜」裡的、「樂譜」本身、各版本資料夾與它們的各層上層；
            已經不在或在垃圾桶裡的不在裡面
        edition_trees: 有檔登記到樂章的版本資料夾（Drive ID）→ 由外而內逐層列出的（在版本資料夾裡的路徑，資料夾 ID，PDF）
        empty_folders: same_named_folders 列出的資料夾裡，裡面什麼都沒有的（Drive ID）
    """
    root_folder_id: str
    scores_folder_id: str
    scores_folder_name: str
    misc_folder_id: str
    root_folders: Tuple[DriveFile, ...] = ()
    scores_folders: Tuple[DriveFile, ...] = ()
    folders: Mapping[str, DriveFile] = field(default_factory=dict)
    edition_trees: Mapping[str, Sequence[Tuple[Tuple[str, ...], str, Sequence[DriveFile]]]] = field(
        default_factory=dict,
    )
    empty_folders: Collection[str] = frozenset()


def piece_folder_of(
    edition_folders: Sequence[DriveFile], scores_folder_id: str, folders: Mapping[str, DriveFile],
    taken: Collection[str],
) -> str:
    """兩個以上版本的曲目的曲目資料夾：某個版本資料夾所在、本身就在「樂譜」裡的資料夾

    新建版本（CatalogService._edition_folder）與整理譜庫共用這個認法。上層本身是某個版本的資料夾時不算
    （那是放錯位置的別首曲目，不是曲目資料夾）。

    Args:
        edition_folders: 這首曲目各版本現在的資料夾
        scores_folder_id: 「樂譜」的 Drive ID
        folders: 讀到的資料夾（ID → 現在的樣子），至少含各版本資料夾的上層
        taken: 譜庫裡各版本記的資料夾 ID

    Returns:
        曲目資料夾的 Drive ID；沒有時為空字串
    """
    for folder in edition_folders:
        for parent in folder.parents:
            found = folders.get(parent)
            if found is not None and parent not in taken and scores_folder_id in found.parents:
                return parent
    return ""


def same_named_folders(
    drive: DriveState, locale: str, pieces: Sequence[Piece], composers: Sequence[Composer],
    editions: Sequence[Edition],
) -> List[str]:
    """「樂譜」裡沒登記、名稱與某首兩個以上版本的曲目的曲目資料夾名稱相同的資料夾

    可能是上次整理建好曲目資料夾、還沒搬進任何版本就中斷了留下的；譜庫服務查它們裡面有沒有東西，
    空的記進 DriveState.empty_folders，計畫才沿用（有東西的是人建的，不沿用）。
    """
    taken = {e.drive_folder_id for e in editions if e.drive_folder_id}
    counts: Dict[str, int] = {}
    for edition in editions:
        counts[edition.piece_id] = counts.get(edition.piece_id, 0) + 1
    names = {piece_folder_name(p, composers, locale) for p in pieces if counts.get(p.id, 0) >= 2}
    return [f.id for f in drive.scores_folders if f.name in names and f.id not in taken]


def folder_path(folder_id: str, root_folder_id: str, folders: Mapping[str, DriveFile]) -> Tuple[str, ...]:
    """資料夾現在的完整路徑：由外而內的名稱，最後一個是它自己；在譜庫根資料夾底下時第一個是 ROOT_MARK

    往上找到譜庫根資料夾為止，或找到 folders 裡沒有的上層（譜庫之外）為止。
    """
    path: List[str] = []
    current = folders.get(folder_id)
    while current is not None and len(path) < MAX_PATH_DEPTH:
        path.insert(0, current.name)
        parent = current.parents[0] if current.parents else ""
        if parent == root_folder_id:
            path.insert(0, ROOT_MARK)
            break
        current = folders.get(parent)
    return tuple(path)


def reorganize_plan(
    drive: DriveState, locale: str, pieces: Sequence[Piece], composers: Sequence[Composer],
    editions: Sequence[Edition], movements: Sequence[Movement] = (), parts: Sequence[Part] = (),
) -> ReorganizePlan:
    """照譜庫目錄與 Drive 現況算出整理的計畫（資料夾的份數都是 0，由譜庫服務以 with_file_counts 補上）

    Args:
        drive: Drive 現況
        locale: 譜庫目錄的語言（資料夾名稱照它取）
        pieces: 曲目工作表的全部曲目
        composers: 作曲家工作表的全部作曲家
        editions: 版本工作表的全部版本
        movements: 樂章工作表的全部樂章
        parts: 分譜工作表的全部分譜

    Returns:
        整理的計畫
    """
    taken = {e.drive_folder_id for e in editions if e.drive_folder_id}
    holders: Set[str] = set()
    for folder_id in taken:
        holders.update(_ancestors(folder_id, drive))
    registered = _registered_parts(parts)
    cards = []
    for piece in pieces:
        own = [e for e in editions if e.piece_id == piece.id]
        own_movements = sorted(
            (m for m in movements if m.piece_id == piece.id), key=lambda m: sort_order_key(m.sort_order),
        )
        card = _piece_card(piece, own, own_movements, registered, drive, taken, locale, pieces, composers)
        if card is not None:
            cards.append(card)
    skipped = taken | holders | {card.piece_folder_id for card in cards} | {
        drive.scores_folder_id, drive.misc_folder_id,
    }
    loose = [
        LooseFolder(f.id, folder_path(f.id, drive.root_folder_id, drive.folders), f.parents)
        for f in list(drive.root_folders) + list(drive.scores_folders) if f.id not in skipped
    ]
    return ReorganizePlan(
        drive.root_folder_id, drive.scores_folder_id, drive.scores_folder_name, locale, tuple(cards), tuple(loose),
        tuple(pieces), tuple(composers),
    )


def _ancestors(folder_id: str, drive: DriveState) -> List[str]:
    """資料夾的各層上層（讀到的），到譜庫根資料夾為止"""
    found: List[str] = []
    current = drive.folders.get(folder_id)
    while current is not None and current.parents and len(found) < MAX_PATH_DEPTH:
        parent = current.parents[0]
        if parent == drive.root_folder_id:
            break
        found.append(parent)
        current = drive.folders.get(parent)
    return found


def _registered_parts(parts: Sequence[Part]) -> Dict[str, Part]:
    """分譜登記的 Drive 檔案 ID → 那一列（同一份檔登記在好幾列時取第一列）"""
    found: Dict[str, Part] = {}
    for part in parts:
        file_id = part.drive_file_id.strip()
        if file_id and file_id not in found:
            found[file_id] = part
    return found


def _piece_card(
    piece: Piece, editions: Sequence[Edition], movements: Sequence[Movement], registered: Mapping[str, Part],
    drive: DriveState, taken: Set[str], locale: str, pieces: Sequence[Piece], composers: Sequence[Composer],
) -> Optional[PieceCard]:
    """一首曲目的卡片；沒有要整理的資料夾、也沒有混在一起的樂章時為 None"""
    special = {drive.root_folder_id, drive.scores_folder_id, drive.misc_folder_id} - {""}
    live: Dict[str, Tuple[Edition, DriveFile]] = {}
    for edition in editions:
        folder = drive.folders.get(edition.drive_folder_id)
        if folder is None or folder.id in special or folder.id in live or drive.misc_folder_id in folder.parents:
            continue
        live[folder.id] = (edition, folder)
    if not live:
        return None
    rule = piece_folder_name(piece, composers, locale)
    title = piece_text(piece, pieces, composers)
    scores = drive.scores_folder_id

    def path(folder_id: str) -> Tuple[str, ...]:
        """資料夾現在的完整路徑"""
        return folder_path(folder_id, drive.root_folder_id, drive.folders)
    splits: List[MovementSplit] = []
    unsorted: List[UnsortedFiles] = []
    for edition, folder in live.values():
        found, names = _mixed_movements(edition, folder.id, path(folder.id), movements, registered, drive)
        splits += found
        if found and names:
            unsorted.append(UnsortedFiles(edition.id, folder.id, path(folder.id), names))
    if len(editions) < 2:
        edition, folder = next(iter(live.values()))
        in_scores = bool(scores) and folder.parents == (scores,)
        steps: Tuple[FolderStep, ...] = ()
        if not in_scores or folder.name != rule:
            note = FolderNote.NAMED_BY_HAND if in_scores else FolderNote.TO_SCORES
            steps = (FolderStep(
                folder.id, edition.id, path(folder.id), folder.parents, FolderTarget.SCORES, rule, not in_scores, note,
            ),)
        if not steps and not splits:
            return None
        return PieceCard(piece.id, title, steps, piece_folder_name=rule, movements=tuple(splits),
                         unsorted=tuple(unsorted))
    piece_folder = piece_folder_of([f for _, f in live.values()], scores, drive.folders, taken)
    if not piece_folder and scores:
        piece_folder = next((
            f.id for f in drive.scores_folders if f.name == rule and f.id not in taken and f.id in drive.empty_folders
        ), "")
    folder_steps: List[FolderStep] = []
    if piece_folder and drive.folders[piece_folder].name != rule:
        found = drive.folders[piece_folder]
        folder_steps.append(FolderStep(
            piece_folder, "", path(piece_folder), found.parents, FolderTarget.SCORES, rule, False,
            FolderNote.NAMED_BY_HAND,
        ))
    for edition, folder in live.values():
        name = edition_folder_name(edition, locale)
        inside = bool(piece_folder) and folder.parents == (piece_folder,)
        if inside and folder.name == name:
            continue
        note = FolderNote.NAMED_BY_HAND_IN_PIECE_FOLDER if inside else FolderNote.INTO_PIECE_FOLDER
        folder_steps.append(FolderStep(
            folder.id, edition.id, path(folder.id), folder.parents, FolderTarget.PIECE_FOLDER, name, not inside, note,
        ))
    if not folder_steps and not splits:
        return None
    return PieceCard(
        piece.id, title, tuple(folder_steps), piece_folder, rule, path(piece_folder) if piece_folder else (),
        tuple(splits), tuple(unsorted),
    )


def _mixed_movements(
    edition: Edition, folder_id: str, edition_path: Tuple[str, ...], movements: Sequence[Movement],
    registered: Mapping[str, Part], drive: DriveState,
) -> Tuple[List[MovementSplit], Tuple[str, ...]]:
    """版本資料夾裡混在一起的樂章，與沒登記的檔名

    只看不在任何樂章資料夾裡的 PDF：登記到這個版本某個樂章的搬進它的樂章資料夾（原本的子資料夾接在底下，
    同存入的 placed_folders）；登記到整首或別的版本的不動；沒登記的留在原處。
    """
    tree = drive.edition_trees.get(folder_id, ())
    if not tree or not movements:
        return [], ()
    folder_names = {movement.id: movement_folder_name(movement) for movement in movements}
    movement_keys = {folder_key((name,)) for name in folder_names.values()}
    subfolders, _ = tree_by_key(tree)
    files: Dict[str, List[MixedFile]] = {}
    names: List[str] = []
    for current, _, pdfs in tree:
        if current and folder_key(current[:1]) in movement_keys:
            continue
        for pdf in pdfs:
            part = registered.get(pdf.id)
            if part is None:
                names.append(pdf.name)
            elif part.edition_id == edition.id and part.movement_id in folder_names:
                files.setdefault(part.movement_id, []).append(MixedFile(
                    pdf.id, pdf.name, pdf.parents, placed_folders(folder_names[part.movement_id], current),
                ))
    splits = [
        MovementSplit(edition.id, movement.id, folder_id, edition_path, folder_names[movement.id],
                      tuple(files[movement.id]), subfolders)
        for movement in movements if movement.id in files
    ]
    return splits, tuple(names)


def with_file_counts(plan: ReorganizePlan, counts: Mapping[str, int]) -> ReorganizePlan:
    """把各資料夾的 PDF 份數（Drive ID → 份數）填進計畫"""
    cards = tuple(
        replace(card, folders=tuple(replace(step, files=counts.get(step.folder_id, 0)) for step in card.folders))
        for card in plan.cards
    )
    loose = tuple(replace(folder, files=counts.get(folder.folder_id, 0)) for folder in plan.loose)
    return replace(plan, cards=cards, loose=loose)


def reorganize_summary(plan: ReorganizePlan, choices: ReorganizeChoices) -> ReorganizeSummary:
    """照選擇整理會做的事：勾了的資料夾換上層的算搬移、換名稱的算改名（兩樣都有的各算一次），
    勾了的樂章各算一個樂章資料夾（份數合計），加上登記與移到「雜項」"""
    moves = renames = 0
    chosen = set(choices.movements)
    splits = [split for card in plan.cards for split in card.movements if split.key in chosen]
    for card in plan.cards:
        for step in card.folders:
            if step.folder_id not in choices.names:
                continue
            target = plan.scores_folder_id if step.target is FolderTarget.SCORES else card.piece_folder_id
            moves += not target or step.parents != (target,)
            renames += (choices.names[step.folder_id].strip() or step.name) != step.current_name
    loose = {folder.folder_id for folder in plan.loose}
    return ReorganizeSummary(
        moves, renames, sum(1 for folder_id in choices.register if folder_id in loose),
        sum(1 for folder_id in choices.misc if folder_id in loose), len(splits),
        sum(len(split.files) for split in splits),
    )
