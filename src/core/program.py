# -*- coding: utf-8 -*-
"""
曲目單：一場演出依序演什麼，節目單上怎麼寫，怎麼換先後

譜庫裡一列記一首曲目，或它的一個樂章（演出紀錄工作表）。同一套連著演的樂章在曲目單上合成一項，「《春天》組曲 Ⅰ、Ⅲ、Ⅳ」；
合成一項只看先後、是不是同一套、指揮與獨奏是不是同一位，不另外存，所以拆開就變成兩項，連起來又是一項。

使用範例：
    items = items_of(program)
    [item_text(item) for item in items]                # ["《春天》組曲 Ⅰ、Ⅲ、Ⅳ", "《望春風》"]
    program_text(items)                                # 給做海報的人，一項一行
    moved_order(["a", "s1", "s3"], ["s1", "s3"], "")   # ["s1", "s3", "a"]
"""
from dataclasses import dataclass
from typing import List, Sequence, Tuple, TypeVar


@dataclass(frozen=True)
class Played:
    """曲目單的一列：一首曲目，或它的一個樂章

    Attributes:
        piece_id: 曲目的編號
        edition_id: 版本的編號
        movement_id: 樂章的編號；整首為空字串
        title: 曲名
        form: 體裁（組曲、套曲），寫在書名號外面；沒填時為空字串
        composer: 作曲家；沒填時為空字串
        number: 第幾樂章（「Ⅳ」）
        movement: 樂章名稱
        conductor: 指揮；沒填時為空字串
        soloist: 獨奏
    """
    piece_id: str
    edition_id: str
    movement_id: str
    title: str
    form: str = ""
    composer: str = ""
    number: str = ""
    movement: str = ""
    conductor: str = ""
    soloist: str = ""


T = TypeVar("T", bound=Played)


def items_of(program: Sequence[T]) -> List[Tuple[T, ...]]:
    """曲目單的一項一項，依先後：同一套（同一首、同一個版本）連著演的樂章是一項，其他一列一項；版本空白的先換成使用中的再來"""
    items: List[List[T]] = []
    for each in program:
        if items and _goes_with(items[-1], each):
            items[-1].append(each)
        else:
            items.append([each])
    return [tuple(item) for item in items]


def _goes_with(item: Sequence[Played], each: Played) -> bool:
    """接著的一列算不算在這一項：指揮或獨奏寫了不同的人是另一項，這一項已經有的樂章再演一次（安可）也是"""
    first = item[0]
    if not (first.movement_id and each.movement_id) or (first.piece_id, first.edition_id) != (each.piece_id, each.edition_id):
        return False
    return all(each.movement_id != other.movement_id for other in item) and all(
        not (theirs and mine) or theirs == mine
        for theirs, mine in ((conductor_of(item), each.conductor), (soloist_of(item), each.soloist))
    )


def conductor_of(item: Sequence[Played]) -> str:
    """一項的指揮；都沒填時為空字串"""
    return next((each.conductor for each in item if each.conductor), "")


def soloist_of(item: Sequence[Played]) -> str:
    """一項的獨奏；都沒填時為空字串"""
    return next((each.soloist for each in item if each.soloist), "")


def item_text(item: Sequence[Played]) -> str:
    """節目單上寫的一項：「《春天》組曲 Ⅰ、Ⅲ、Ⅳ」；沒有編號的樂章寫名稱，曲名自己有書名號的不再加"""
    first = item[0]
    title = first.title if "《" in first.title or not first.title else f"《{first.title}》"
    movements = "、".join(words for words in (each.number or each.movement for each in item) if words)
    return " ".join(words for words in (f"{title}{first.form}", movements) if words)


def program_text(items: Sequence[Sequence[Played]]) -> str:
    """整份曲目單的文字，一項一行：「顧冠仁：《春天》組曲 Ⅰ、Ⅲ、Ⅳ」；作曲家沒填的只寫曲名"""
    return "\n".join("：".join(words for words in (item[0].composer, item_text(item)) if words) for item in items)


def moved_order(order: Sequence[str], moving: Sequence[str], follows: str) -> List[str]:
    """把幾列移到另一列後面之後的先後

    Args:
        order: 現在的先後（演出紀錄的編號）
        moving: 移哪幾列，照原本的先後放在一起：一整項的每個樂章，或單一樂章
        follows: 接在哪一列後面；最前面為空字串。它自己也在移的，或已經不在的，不動
    """
    block = [each for each in order if each in moving]
    others = [each for each in order if each not in moving]
    if not block or follows and follows not in others:
        return list(order)
    place = others.index(follows) + 1 if follows else 0
    return [*others[:place], *block, *others[place:]]
