# -*- coding: utf-8 -*-
"""
改樂器表的規則：新增、改名、改人數、刪除、換位置、換聲部組、放上預設的

一處（一個版本的整首或一個樂章）的樂器表依聲部組一段一段排。這裡的每個操作都不讓同一組多出一段：新增的、改名之後
換了組的、換組的，接到那一組的最後。人自己拖出來的順序照人的。

聲部的名稱先換成全名才存（core/instrument_book.py）。聲部組跟著樂器走、全社團共用（core/instrument_edits.py）：換一個二胡，每一首的二胡都換；這一處的二胡一起移過去，
別首只換聲部組，順序不動，跟那一首的總譜才對得上。

使用範例：
    part_id = add_voice(edits, "p1", "", "二胡 II", beside="t3")
    set_headcount(edits, part_id, typed_headcount("2-4"))
    move_voice(edits, part_id, follows="t9", section="低音")
"""
from dataclasses import fields
from typing import Collection, Dict, List, Sequence, Set, Tuple

from core.catalog_constants import SHEET_EDITIONS, SHEET_HEADERS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PIECES
from core.catalog_edits import SheetEdits
from core.catalog_models import Edition, Movement, Part, Piece
from core.catalog_register import active_edition, add_editions
from core.catalog_rows import read_models
from core.catalog_voices import headcount_cells, named_parts
from core.constants import OrchestraType
from core.instrument_edits import book_in, choose_section
from core.models import Headcount
from core.score_order import section_names

Rows = List[Tuple[int, Part]]  # 分譜的列號與列


def may_go_to(section: str, target: str) -> bool:
    """在 section 的聲部能不能放進 target 那一段；已經有聲部組的不能放進「未設定」（都以空字串表示未設定）"""
    return bool(target) or not section


class NotThere(Exception):
    """要改的曲目或聲部已經不在譜庫，例如剛被別台電腦刪掉"""


# --- 每一種改動 ---

def add_voice(
    edits: SheetEdits, piece_id: str, movement_id: str, name: str, beside: str = "", part_id: str = "", edition_id: str = "",
) -> str:
    """新增一個聲部，還沒有譜

    Args:
        edits: 這次改動
        piece_id: 哪一首；沒有版本時一起新增
        movement_id: 哪個樂章；整首的樂器表為空字串
        name: 聲部名稱
        beside: 接在哪個聲部後面（分譜的編號）；不同組時接在同一組的最後
        part_id: 先抽好的編號；省略時新抽一個
        edition_id: 加在哪個版本；省略時是使用中的

    Returns:
        分譜的編號

    Raises:
        NotThere: 曲目或樂章已經不在
        ValueError: 名稱空白
    """
    edition_id = edition_to_edit(edits, piece_id, movement_id, edition_id)
    name = _named(edits, name, _voices_beside(edits, edition_id))
    part_id = edits.add(SHEET_PARTS, {
        "id": part_id, "edition_id": edition_id, "movement_id": movement_id, "instrument_name": name,
    })
    edits.show_changes()
    _Sheet(edits, edition_id, movement_id).gather({part_id}, beside)
    return part_id


def place_voice(edits: SheetEdits, edition_id: str, movement_id: str, part_id: str) -> None:
    """剛加的聲部（已經 show_changes）排進它的聲部組最後；還沒有那一組時依總譜的先後"""
    _Sheet(edits, edition_id, movement_id).gather({part_id})


def rename_voice(edits: SheetEdits, part_id: str, name: str) -> None:
    """改一個聲部的名稱；換了聲部組而且會多出一段時，移到那一組的最後

    Raises:
        NotThere: 聲部已經不在
        ValueError: 名稱空白
    """
    row, part = part_row(edits, part_id)
    beside = _voices_beside(edits, part.edition_id, but=part_id)
    name, before = _named(edits, name, beside), _Sheet(edits, part.edition_id, part.movement_id).section_of(part)
    if name == book_in(edits).full(part.instrument_name, beside):
        return
    edits.set(SHEET_PARTS, row, "instrument_name", name)
    edits.show_changes()
    sheet = _Sheet(edits, part.edition_id, part.movement_id)
    if sheet.section_of(part_row(edits, part_id)[1]) != before:
        sheet.settle({part_id})


def set_headcount(edits: SheetEdits, part_id: str, headcount: Headcount) -> None:
    """改一個聲部的人數（樂譜的要求）；空的是拿掉

    Raises:
        NotThere: 聲部已經不在
    """
    row, _part_there = part_row(edits, part_id)
    for column, value in headcount_cells(headcount).items():
        edits.set(SHEET_PARTS, row, column, value)


def remove_voice(edits: SheetEdits, part_id: str) -> None:
    """刪掉一個聲部，連同它的譜；譜檔留著，復原拿得回來

    Raises:
        NotThere: 聲部已經不在
    """
    edits.delete(SHEET_PARTS, part_row(edits, part_id)[0])


def move_voice(edits: SheetEdits, part_id: str, follows: str, section: str) -> int:
    """把一個聲部移到另一個聲部後面；到了別的聲部組時，那種樂器全部換到那一組，這一處的一起移過去

    Args:
        edits: 這次改動
        part_id: 移哪一個
        follows: 移到哪個聲部後面（分譜的編號）；最前面為空字串
        section: 移到哪個聲部組；空字串是「未設定」那一段，已經有聲部組的不能放（may_go_to），不動

    Returns:
        換了聲部組時，有幾首曲目的這種樂器一起換（連同這一首）；沒有換組時是 0

    Raises:
        NotThere: 聲部已經不在
    """
    _row, part = part_row(edits, part_id)
    sheet = _Sheet(edits, part.edition_id, part.movement_id)
    now = sheet.section_of(part)
    if not may_go_to(now, section):
        return 0
    if section == now:
        sheet.put({part_id}, follows)
        return 0
    sheet.put(sheet.same_instrument(part), follows)
    return choose_section(edits, sheet.instrument_of(part), sheet.orchestra, section)


def set_section(edits: SheetEdits, part_id: str, section: str) -> int:
    """把一個聲部的樂器換到另一個聲部組；會多出一段時，這一處的這種樂器移到那一組的最後

    Args:
        edits: 這次改動
        part_id: 哪個聲部
        section: 換到哪個聲部組（中文名稱）

    Returns:
        同 move_voice

    Raises:
        NotThere: 聲部已經不在
    """
    _row, part = part_row(edits, part_id)
    sheet = _Sheet(edits, part.edition_id, part.movement_id)
    if section == sheet.section_of(part):
        return 0
    pieces = choose_section(edits, sheet.instrument_of(part), sheet.orchestra, section)
    edits.show_changes()
    _Sheet(edits, part.edition_id, part.movement_id).settle(sheet.same_instrument(part))
    return pieces


def use_preset(edits: SheetEdits, piece_id: str, movement_id: str, voices: Sequence[str], edition_id: str = "") -> int:
    """還沒有樂器表時放上預設的一套；已經有聲部時不動

    Args:
        edits: 這次改動
        piece_id: 哪一首
        movement_id: 哪個樂章；整首的為空字串
        voices: 要放上的聲部，依樂器表的順序
        edition_id: 放在哪個版本；省略時是使用中的

    Returns:
        放上幾個聲部

    Raises:
        NotThere: 曲目或樂章已經不在
    """
    return put_sheet(edits, piece_id, movement_id, [(voice, Headcount()) for voice in voices], edition_id)


def put_sheet(
    edits: SheetEdits, piece_id: str, movement_id: str, voices: Sequence[Tuple[str, Headcount]], edition_id: str = "",
) -> int:
    """還沒有樂器表時放上一套，連同人數（從別首複製的）；已經有聲部時不動

    Args:
        edits: 這次改動
        piece_id: 哪一首
        movement_id: 哪個樂章；整首的為空字串
        voices: 要放上的聲部與人數，依樂器表的順序
        edition_id: 放在哪個版本；省略時是使用中的

    Returns:
        放上幾個聲部

    Raises:
        NotThere: 曲目或樂章已經不在
    """
    edition_id = edition_to_edit(edits, piece_id, movement_id, edition_id)
    if _Sheet(edits, edition_id, movement_id).parts:
        return 0
    book, names = book_in(edits), [voice for voice, _headcount in voices]
    for number, (voice, headcount) in enumerate(voices, start=1):
        edits.add(SHEET_PARTS, {
            "edition_id": edition_id, "movement_id": movement_id, "instrument_name": book.full(voice, names), "sort_order": str(number),
            **headcount_cells(headcount),
        })
    return len(voices)


def typed_headcount(words: str) -> Headcount:
    """人在樂器表打的人數：「2」「1-2」「2↑」「2 以上」，可有可無的「0-1」；寫了「人」也認（「2 人以上」），空白是拿掉

    Raises:
        ValueError: 看不懂；單獨的 0 也是，樂譜上沒有不要人的聲部
    """
    headcount = Headcount.parse(words.replace("人", ""))
    if words.strip() and not headcount.filled:
        raise ValueError(f"not a headcount: {words}")
    return headcount


# --- 一處的樂器表 ---

class _Sheet:
    """一處的樂器表：聲部依順序，與它們各在哪個聲部組"""

    def __init__(self, edits: SheetEdits, edition_id: str, movement_id: str):
        """
        Args:
            edits: 這次改動，已經放進來的要先 show_changes 才看得到
            edition_id: 哪個版本
            movement_id: 哪個樂章；整首的為空字串
        """
        self._edits = edits
        self.parts: Rows = named_parts(parts_where(edits, edition_id=edition_id, movement_id=movement_id))
        self._book = book_in(edits)
        self.orchestra: OrchestraType = self._book.orchestra_of(part.instrument_name for _row, part in self.parts)

    def section_of(self, part: Part) -> str:
        """這個聲部在哪個聲部組；未設定的是空字串"""
        return self._book.section_of(part.instrument_name, self.orchestra)

    def same_instrument(self, part: Part) -> Set[str]:
        """這一處跟它同一種樂器的聲部，連同它自己"""
        same = self.instrument_of(part)
        return {each.id for _row, each in self.parts if self.instrument_of(each) == same}

    def instrument_of(self, part: Part) -> str:
        """哪種樂器（樂器對照的編號）"""
        return self._book.instrument_of(part.instrument_name)

    def put(self, moving: Set[str], follows: str) -> None:
        """把幾個聲部移到一個聲部後面，照原本的先後

        Args:
            moving: 哪幾個
            follows: 移到哪個聲部後面；最前面為空字串，已經不在的當成最後面
        """
        ids = [part.id for _row, part in self.parts]
        above = ids.index(follows) + 1 if follows in ids else 0 if not follows else len(ids)
        self._place(moving, sum(part_id not in moving for part_id in ids[:above]))

    def settle(self, moving: Set[str]) -> None:
        """幾個聲部（同一種樂器）換了組：旁邊就是同一組，或還沒有那一組而先後對得上總譜的留在原處，其他的移過去（gather）

        Args:
            moving: 哪幾個
        """
        ids, sections = [part.id for _row, part in self.parts], [self.section_of(part) for _row, part in self.parts]
        first = next(place for place, part_id in enumerate(ids) if part_id in moving)
        last = first + len(moving)
        section, above, below = sections[first], sections[:first], sections[last:]
        is_beside = section in (*above[-1:], *below[:1])
        is_in_order = section not in above + below and all(self._rank(name) < self._rank(section) for name in above[-1:]) and all(
            self._rank(name) > self._rank(section) for name in below[:1]
        )
        if set(ids[first:last]) != moving or not (is_beside or is_in_order):
            self.gather(moving)

    def gather(self, moving: Set[str], beside: str = "") -> None:
        """把幾個聲部（同一組）放到同一組的最後；還沒有那一組時依總譜的先後插在兩組之間，未設定的在最後面

        Args:
            moving: 哪幾個
            beside: 它也在這一組時，改接在它後面
        """
        others = [part for _row, part in self.parts if part.id not in moving]
        section = next(self.section_of(part) for _row, part in self.parts if part.id in moving)
        sections = [self.section_of(part) for part in others]
        kin = [place for place, name in enumerate(sections, start=1) if name == section]
        if kin:
            self._place(moving, next((place for place in kin if others[place - 1].id == beside), kin[-1]))
        else:
            earlier = [place for place, name in enumerate(sections, start=1) if self._rank(name) < self._rank(section)]
            self._place(moving, earlier[-1] if earlier else 0)

    def _rank(self, section: str) -> int:
        """聲部組在總譜上是第幾個；未設定的與社團自己取的在最後"""
        names = section_names(self.orchestra)
        return names.index(section) if section in names else len(names)

    def _place(self, moving: Set[str], place: int) -> None:
        """把幾個聲部拿出來，放到其他聲部的第 place 個之後；排序欄寫得出這個順序時不重寫"""
        others = [pair for pair in self.parts if pair[1].id not in moving]
        order = [*others[:place], *(pair for pair in self.parts if pair[1].id in moving), *others[place:]]
        numbers = [part.sort_order.strip() for _row, part in order]
        if len(moving) == 1 and place == len(others) and not numbers[-1]:
            numbers[-1] = str(int(numbers[-2]) + 1) if place and numbers[-2].isdigit() else "1"
        if not all(number.isdigit() for number in numbers) or any(
            int(number) >= int(after) for number, after in zip(numbers, numbers[1:])
        ):
            numbers = [str(number) for number in range(1, len(order) + 1)]
        for (row, part), number in zip(order, numbers):
            if part.sort_order != number:
                self._edits.set(SHEET_PARTS, row, "sort_order", number)


# --- 找到要改的 ---

def _voices_beside(edits: SheetEdits, edition_id: str, but: str = "") -> List[str]:
    """一個版本的每一個聲部存的名稱，but 是不算哪一個（分譜的編號）"""
    return [part.instrument_name for _row, part in parts_where(edits, edition_id=edition_id) if part.id != but]


def brought_name(edits: SheetEdits, part: Part, edition_id: str) -> str:
    """從別處帶過來的聲部，存進這個版本叫什麼"""
    return _named(edits, part.instrument_name, [*_voices_beside(edits, edition_id), *_voices_beside(edits, part.edition_id)])


def _named(edits: SheetEdits, name: str, beside: Sequence[str]) -> str:
    """打的聲部名稱換成存進譜庫的寫法（core/instrument_book.py 的 full）；beside 是同一個版本別的聲部

    Raises:
        ValueError: 空白
    """
    if not name.strip():
        raise ValueError("a voice needs a name")
    return book_in(edits).full(name, beside)


def parts_where(edits: SheetEdits, **wanted: str) -> Rows:
    """這幾欄是這些值的分譜列連同列號；整個譜庫的分譜有幾千列，只換成要的那幾列"""
    names = SHEET_HEADERS[SHEET_PARTS]
    cells, kept = [(names.index(key), value) for key, value in wanted.items()], {field.name for field in fields(Part)}
    return [
        (number, Part(**{name: value for name, value in zip(names, row) if name in kept}))
        for number, row in enumerate(edits.tables[SHEET_PARTS][1:], start=2)
        if row and all(row[place] == value for place, value in cells)
    ]


def part_row(edits: SheetEdits, part_id: str) -> Tuple[int, Part]:
    """分譜現在的列與列號"""
    return part_rows(edits, [part_id])[part_id]


def part_rows(edits: SheetEdits, part_ids: Collection[str]) -> Dict[str, Tuple[int, Part]]:
    """幾份分譜現在的列與列號，只看一遍；列號在這次改動裡不會變

    Raises:
        NotThere: 有一份已經不在
    """
    place, wanted = SHEET_HEADERS[SHEET_PARTS].index("id"), set(part_ids)
    numbers = {row[place]: number for number, row in enumerate(edits.tables[SHEET_PARTS], start=1) if row and row[place] in wanted}
    if wanted - numbers.keys():
        raise NotThere(min(wanted - numbers.keys()))
    names, kept = SHEET_HEADERS[SHEET_PARTS], {field.name for field in fields(Part)}
    return {
        part_id: (number, Part(**{name: value for name, value in zip(names, edits.tables[SHEET_PARTS][number - 1]) if name in kept}))
        for part_id, number in numbers.items()
    }


def edition_to_edit(edits: SheetEdits, piece_id: str, movement_id: str, edition_id: str = "") -> str:
    """要改哪個版本：給了就是它，沒有給時是曲目使用中的；一個版本都沒有時新增

    Raises:
        NotThere: 曲目、樂章或給的版本已經不在
    """
    piece = next((each for each in read_models(edits.tables[SHEET_PIECES], SHEET_PIECES, Piece) if each.id == piece_id), None)
    movements = {each.id for each in read_models(edits.tables[SHEET_MOVEMENTS], SHEET_MOVEMENTS, Movement)}
    if piece is None or movement_id and movement_id not in movements:
        raise NotThere(piece_id)
    editions = read_models(edits.tables[SHEET_EDITIONS], SHEET_EDITIONS, Edition)
    if edition_id and not any(each.id == edition_id for each in editions):
        raise NotThere(edition_id)
    edition = active_edition(piece, [each for each in editions if each.piece_id == piece_id])
    if edition is not None:
        return edition_id or edition.id
    edition_id = edits.new_id(SHEET_EDITIONS)
    add_editions(edits, [{"id": edition_id, "piece_id": piece_id}])
    return edition_id
