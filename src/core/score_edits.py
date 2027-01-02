# -*- coding: utf-8 -*-
"""
換譜與刪除的規則：放上或換掉一份譜、跟別的聲部對調、刪掉一份譜、刪掉整首或其中一個版本、一個樂章

換一份譜只改內容（md5），登記的 Drive 檔不動：內容傳上去是同一個檔的新版本，連結不變。對調也是各換各的內容，所以檔名仍然是
那個聲部的。刪掉一份譜是把登記的三欄都清空，那一列留著，變成缺譜。

刪掉曲目時連同它的版本、樂章、樂器表與時長；演出與外借是紀錄，留著，記下刪掉時叫什麼。譜還在華夏上的不能刪。

使用範例：
    put_score(edits, "p1", "", "t3", md5)
    swap_scores(edits, "t3", "t4")
    remove_piece(edits, "p1")
"""
from typing import Callable, Collection, Dict, Mapping, Set

from core.catalog_constants import (
    REGISTER, SHEET_COMPOSERS, SHEET_CONCERTS, SHEET_EDITIONS, SHEET_LOANS, SHEET_MOVEMENTS, SHEET_OVERVIEW, SHEET_PARTS,
    SHEET_PARTS_PAGE, SHEET_PERFORMANCES, SHEET_PIECES,
)
from core.catalog_conflicts import Place
from core.catalog_display import movement_text, piece_texts
from core.catalog_edits import SheetEdits
from core.catalog_gone_titles import gone_edition
from core.catalog_models import Composer, Edition, Movement, Piece
from core.catalog_owners import OWNED_SHEETS, owners_of
from core.catalog_register import add_score
from core.catalog_removal import REMOVALS
from core.catalog_removal import remove_edition as remove_one_edition
from core.catalog_rows import numbered_records, read_models, read_records
from core.catalog_voices import has_file, score_part
from core.on_huaxia import OnHuaXia
from core.voice_edits import NotThere, edition_to_edit, part_row, parts_where, remove_voice


# --- 一份譜 ---

def put_score(edits: SheetEdits, piece_id: str, movement_id: str, part_id: str, md5: str, edition_id: str = "") -> str:
    """放上一份譜，或換掉原本的

    Args:
        edits: 這次改動
        piece_id: 哪一首
        movement_id: 哪個樂章；整首的為空字串
        part_id: 哪個聲部，或總譜那一列；還沒有總譜那一列時為空字串，放上的是總譜
        md5: 新的內容
        edition_id: 放上總譜時放在哪個版本；省略時是使用中的

    Returns:
        分譜的編號

    Raises:
        NotThere: 曲目、樂章或聲部已經不在
    """
    if not part_id:
        edition_id = edition_to_edit(edits, piece_id, movement_id, edition_id)
        score = score_part(parts_where(edits, edition_id=edition_id, movement_id=movement_id))
        if score is None:
            return add_score(edits, edition_id, movement_id, md5=md5)
        part_id = score[1].id  # 別台電腦剛加了那一列
    edits.set(SHEET_PARTS, part_row(edits, part_id)[0], "md5", md5)
    return part_id


def replace_score(edits: SheetEdits, part_id: str, source: str, md5: str) -> None:
    """把一份譜換成從它做出來的：轉好的、壓縮過的

    Args:
        edits: 這次改動
        part_id: 哪個聲部，或總譜、合併譜那一列
        source: 從哪一份內容做的
        md5: 做好的內容

    Raises:
        NotThere: 已經不在，或這段時間換過了
    """
    row, part = part_row(edits, part_id)
    if not source or part.md5 != source:
        raise NotThere(part_id)
    edits.set(SHEET_PARTS, row, "md5", md5)


def swap_scores(edits: SheetEdits, part_id: str, other_id: str) -> None:
    """兩個聲部的譜對調；其中一個缺譜時，是把譜給它

    Raises:
        NotThere: 有一個聲部已經不在
    """
    pair = part_row(edits, part_id), part_row(edits, other_id)
    # 不知道內容是什麼的（舊版泠靈登記、Drive 上又看不到的）只能連同登記的檔一起換
    is_unknown = any(has_file(part) and not part.md5 for _row, part in pair)
    for (row, part), (_other_row, other) in (pair, pair[::-1]):
        if is_unknown or not has_file(other):
            for column in REGISTER:
                edits.set(SHEET_PARTS, row, column, getattr(other, column))
        else:
            edits.set(SHEET_PARTS, row, "md5", other.md5)


def drop_score(edits: SheetEdits, part_id: str) -> None:
    """刪掉一份譜，聲部留著，變成缺譜

    Raises:
        NotThere: 聲部已經不在
    """
    row, _part = part_row(edits, part_id)
    for column in REGISTER:
        edits.set(SHEET_PARTS, row, column, "")


# --- 曲目、版本、樂章 ---

def remove_piece(edits: SheetEdits, piece_id: str) -> None:
    """刪掉一首，連同它的版本、樂章、樂器表與時長

    Raises:
        NotThere: 已經不在
        OnHuaXia: 譜還在華夏上
    """
    _check_there(edits, SHEET_PIECES, piece_id)
    _check_not_on_huaxia(edits, lambda each: each["piece_id"] == piece_id)
    _keep_titles(edits, piece_id, _ids(edits, SHEET_EDITIONS, piece_id), _ids(edits, SHEET_MOVEMENTS, piece_id))
    _delete_with_belongings(edits, (SHEET_PIECES, piece_id))


def remove_edition(edits: SheetEdits, edition_id: str) -> None:
    """刪掉一個版本與它的樂器表，曲目與其他版本留著；沒有別的版本時丟出 ValueError，要刪的是整首

    Raises:
        NotThere: 已經不在
        OnHuaXia: 譜還在華夏上
    """
    piece_id = _check_there(edits, SHEET_EDITIONS, edition_id)["piece_id"]
    if len(_ids(edits, SHEET_EDITIONS, piece_id)) < 2:
        raise ValueError(f"{edition_id} is the only edition")
    _check_not_on_huaxia(edits, lambda each: each["piece_id"] == piece_id and each["edition_id"] in ("", edition_id))
    _keep_titles(edits, piece_id, {edition_id}, ())
    remove_one_edition(edits, edition_id, by_core=True)


def remove_movement(edits: SheetEdits, movement_id: str) -> None:
    """刪掉一個樂章，連同每個版本在這個樂章的樂器表

    Raises:
        NotThere: 已經不在
        OnHuaXia: 譜還在華夏上
    """
    piece_id = _check_there(edits, SHEET_MOVEMENTS, movement_id)["piece_id"]
    _check_not_on_huaxia(edits, lambda each: each["piece_id"] == piece_id and each["movement_id"] in ("", movement_id))
    _keep_titles(edits, piece_id, (), {movement_id})
    _delete_with_belongings(edits, (SHEET_MOVEMENTS, movement_id))


def remove_row(edits: SheetEdits, page: str, row_id: str) -> None:
    """人在試算表上刪掉頁上的一列、選了「從譜庫移除」：跟在譜庫裡刪掉它一樣，之後都復原得回來

    Args:
        edits: 這次改動
        page: 哪一頁
        row_id: 那一列的編號

    Raises:
        NotThere: 已經不在
        OnHuaXia: 譜還在華夏上
    """
    if page == SHEET_PARTS_PAGE:
        remove_voice(edits, row_id)
    elif page != SHEET_OVERVIEW:
        REMOVALS[page].remove(edits, row_id)
    else:
        editions = {record["id"]: record["piece_id"] for record in read_records(edits.tables[SHEET_EDITIONS], SHEET_EDITIONS)}
        piece_id = editions.get(row_id, row_id)  # 還沒有版本的曲目，那一列的編號是曲目的
        if row_id in editions and list(editions.values()).count(piece_id) > 1:
            remove_edition(edits, row_id)
        else:
            remove_piece(edits, piece_id)


def _check_there(edits: SheetEdits, sheet: str, row_id: str) -> Dict[str, str]:
    """要刪的那一列

    Raises:
        NotThere: 已經不在
    """
    found = next((record for record in read_records(edits.tables[sheet], sheet) if record["id"] == row_id), None)
    if found is None:
        raise NotThere(row_id)
    return found


def _ids(edits: SheetEdits, sheet: str, piece_id: str) -> Set[str]:
    """一首的版本或樂章"""
    return {record["id"] for record in read_records(edits.tables[sheet], sheet) if record["piece_id"] == piece_id}


def _check_not_on_huaxia(edits: SheetEdits, uses: Callable[[Mapping[str, str]], bool]) -> None:
    """用到的演出有沒有譜還在華夏上的

    Args:
        edits: 這次改動
        uses: 一筆演出有沒有用到要刪的

    Raises:
        OnHuaXia: 有
    """
    names = {record["id"]: record["name"].strip() or record["date"].strip() for record in read_records(
        edits.tables[SHEET_CONCERTS], SHEET_CONCERTS,
    )}
    found = [
        names.get(record["concert_id"], "") or record["performance_date"].strip()
        for record in read_records(edits.tables[SHEET_PERFORMANCES], SHEET_PERFORMANCES)
        if record["huaxia_piece_id"].strip() and uses(record)
    ]
    if found:
        raise OnHuaXia(list(dict.fromkeys(found)))


def _keep_titles(edits: SheetEdits, piece_id: str, editions: Collection[str], movements: Collection[str]) -> None:
    """要刪了：用到的演出與外借記下現在叫什麼，頁上之後照著寫

    Args:
        edits: 這次改動
        piece_id: 哪一首
        editions: 要刪的版本
        movements: 要刪的樂章
    """
    pieces = read_models(edits.tables[SHEET_PIECES], SHEET_PIECES, Piece)
    composers = read_models(edits.tables[SHEET_COMPOSERS], SHEET_COMPOSERS, Composer)
    title = piece_texts(pieces, composers, edits.locale).get(piece_id, "")
    names = {
        each.id: movement_text(each) for each in read_models(edits.tables[SHEET_MOVEMENTS], SHEET_MOVEMENTS, Movement)
        if each.id in movements
    }
    is_whole = set(editions) == _ids(edits, SHEET_EDITIONS, piece_id)
    for row, record in numbered_records(edits.tables[SHEET_PERFORMANCES], SHEET_PERFORMANCES):
        if record["piece_id"] == piece_id:
            if is_whole:
                edits.set(SHEET_PERFORMANCES, row, "piece_title", title)
            if record["movement_id"] in names:
                edits.set(SHEET_PERFORMANCES, row, "movement_title", names[record["movement_id"]])
    labels = {each.id: each.edition_label.strip() for each in read_models(edits.tables[SHEET_EDITIONS], SHEET_EDITIONS, Edition)}
    for row, record in numbered_records(edits.tables[SHEET_LOANS], SHEET_LOANS):
        if record["edition_id"] in editions:
            for column, value in gone_edition(title, labels[record["edition_id"]], piece_id).items():
                edits.set(SHEET_LOANS, row, column, value)
        elif is_whole and record["piece_id"] == piece_id and record["edition_id"] not in labels:  # 版本更早就刪掉的：那之後曲目可能改過名稱
            edits.set(SHEET_LOANS, row, "piece_title", title)


def _delete_with_belongings(edits: SheetEdits, target: Place) -> None:
    """刪掉一列與屬於它的（core/catalog_owners.py）"""
    doomed = {target}
    for sheet in (target[0], *OWNED_SHEETS):  # 上層的在前
        for row, record in numbered_records(edits.tables[sheet], sheet):
            place = (sheet, record["id"])
            if place == target or doomed.intersection(owners_of(sheet, record)):
                doomed.add(place)
                edits.delete(sheet, row)
