# -*- coding: utf-8 -*-
"""
曲目、版本與樂章的顯示文字，曲目資料夾與版本子資料夾的名稱，以及同一首曲目分不分得出來、版本名稱的檢查

每個畫面顯示曲目時都經 piece_text，不自己組：只有一首叫這個名稱時寫曲名；同名時在括號裡加上編曲者
（「花好月圓（彭修文 編曲）」），沒有編曲者加作曲家（簡稱優先），再沒有就只寫區別；有區別時接在後面
（「花好月圓（彭修文 編曲，簡易版）」）；編曲者相同、作曲家不同的兩首再加上作曲家
（「花好月圓（黃貽鈞，彭修文 編曲）」）。譜庫目錄的曲名選單用同一個寫法，照譜庫目錄的語言（piece_texts）。曲名比對時不看前後空白與大小寫（text_key，譜庫的名稱比對都經它）。

同一首曲目是曲名、作曲家與編曲者都相同（GLOSSARY.md 的「曲目」）；都相同的兩首要靠區別分開，
indistinct_piece 找出跟要新建或改成的曲目分不出來的那首（新建與編輯時擋下，畫面送出前也以它判斷要不要填區別）。
編曲者寫「不詳」也只是一個值。人填的作曲家名稱是哪一位經 composer_named（全名或簡稱），沒有才新增。

曲目資料夾的名稱也在這裡（piece_folder_name），括號裡的寫法跟顯示文字相同，只是不論有沒有同名一律加上：
「花好月圓（彭修文 編曲）」、原創作品「展覽會之畫（穆索斯基）」，都沒有時只有曲名。泠靈建、改名或整理曲目資料夾都經它。
資料夾名稱照譜庫目錄的語言（標題列的語言）取，不看介面語言，每台電腦、每個人取的名稱都一樣，比對「是不是泠靈取的名稱」才準。

每個畫面顯示版本時都經 edition_text：版本名稱（版本標籤欄），沒有就出版社，再沒有才是「未命名版本」
（曲目只有這一個版本時寫「唯一的版本」，畫面上不出現未命名版本）。
曲目只有一個版本時，連線的顯示（曲目 › 版本 › 樂章，place_text）略過版本：link_edition_text 是空字串。
同一首曲目有兩個以上版本時，每個都要有名稱、彼此不能同名（不看前後空白與大小寫）；edition_names 檢查，
新建版本與「版本管理」頁籤儲存時擋下，畫面送出前也以它判斷。樂章寫成「編號 名稱」（movement_text）。

使用範例：
    from core.catalog_display import edition_names, edition_text, indistinct_piece, piece_folder_name, piece_text
    label = piece_text(piece, targets.pieces, targets.composers)   # 「展覽會之畫（拉威爾 編曲）」
    clash = indistinct_piece("展覽會之畫", "穆索斯基", "拉威爾", "", pieces, composers)  # 分不出來的那首或 None
    name = piece_folder_name(piece, composers, LOCALE_ZH_TW)       # 「展覽會之畫（穆索斯基）」
    text = edition_text(edition, targets.editions)                  # 「甲出版社版」
    check = edition_names({"e1": "甲出版社版", NEW_EDITION: ""})   # check.missing == (NEW_EDITION,)
"""
from dataclasses import dataclass
from typing import Collection, Dict, List, Mapping, Optional, Sequence, Tuple

from core.catalog_models import Composer, Edition, EditionFields, Movement, Piece
from core.constants import LOCALE_EN, LOCALE_ZH_TW
from core.locale import get_locale, t, t_in
from core.movement_names import movement_numeral, movement_words

# edition_names 裡要新建、還沒有 ID 的那個版本
NEW_EDITION = ""


def text_key(text: str) -> str:
    """比對曲名、作曲家、編曲者、區別與版本名稱的寫法：去掉前後空白、不分大小寫（譜庫的名稱比對都經它）"""
    return text.strip().casefold()


def _composer(piece: Piece, composers: Sequence[Composer]) -> Optional[Composer]:
    """曲目的作曲家；沒填或作曲家工作表裡已經沒有時為 None"""
    if not piece.composer_id:
        return None
    return next((composer for composer in composers if composer.id == piece.composer_id), None)


def composer_label(composer: Optional[Composer]) -> str:
    """作曲家顯示的名稱：簡稱，沒有簡稱時全名；None 時為空字串"""
    return (composer.name_short.strip() or composer.name.strip()) if composer else ""


def composer_name(piece: Piece, composers: Sequence[Composer]) -> str:
    """曲目的作曲家顯示的名稱（composer_label）；沒有作曲家時為空字串"""
    return composer_label(_composer(piece, composers))


def composer_named(name: str, composers: Sequence[Composer]) -> Optional[Composer]:
    """名稱是 name 的作曲家：先找全名、再找簡稱相同的（不看前後空白與大小寫），有幾位時取第一位；沒有時為 None"""
    key = text_key(name)
    if not key:
        return None
    return next((c for c in composers if text_key(c.name) == key), None) or next(
        (c for c in composers if text_key(c.name_short) == key), None,
    )


def piece_text(piece: Piece, pieces: Sequence[Piece], composers: Sequence[Composer], locale: str = "") -> str:
    """曲目的顯示文字：只有一首叫這個名稱時是曲名，同名時加上分得出來的說明

    Args:
        piece: 要顯示的曲目
        pieces: 譜庫裡全部的曲目（判斷有沒有同名的；可以不含 piece 本身）
        composers: 作曲家工作表的全部作曲家
        locale: 說明寫成哪個語言；省略時照介面語言

    Returns:
        顯示文字
    """
    locale = locale or get_locale()
    title = piece.title.strip()
    namesakes = [other for other in pieces if other.id != piece.id and text_key(other.title) == text_key(title)]
    if not namesakes:
        return title
    text = _with_details(piece, composers, locale)
    if any(text_key(_with_details(other, composers, locale)) == text_key(text) for other in namesakes):
        return _with_details(piece, composers, locale, both=True)
    return text


def piece_texts(pieces: Sequence[Piece], composers: Sequence[Composer], locale: str) -> Dict[str, str]:
    """每首曲目的顯示文字（piece_text，照 locale 的語言）：曲目編號 → 文字"""
    namesakes: Dict[str, List[Piece]] = {}
    for piece in pieces:
        namesakes.setdefault(text_key(piece.title), []).append(piece)
    return {piece.id: piece_text(piece, namesakes[text_key(piece.title)], composers, locale) for piece in pieces}


def piece_folder_name(piece: Piece, composers: Sequence[Composer], locale: str) -> str:
    """曲目資料夾的名稱：「曲名（編曲者 編曲）」，沒有編曲者時「曲名（作曲家）」，都沒有時只有曲名；有區別時加在括號裡

    Args:
        piece: 曲目
        composers: 作曲家工作表的全部作曲家（作曲家寫簡稱，沒有簡稱時全名）
        locale: 譜庫目錄的語言（標題列的語言），不是介面語言

    Returns:
        資料夾名稱
    """
    return _with_details(piece, composers, locale)


def edition_folder_name(edition: Edition, locale: str) -> str:
    """曲目有兩個以上版本時，曲目資料夾裡各版本的子資料夾名稱：版本名稱，沒有就出版社，都沒有時「未命名版本」

    Args:
        edition: 版本
        locale: 譜庫目錄的語言（標題列的語言），不是介面語言

    Returns:
        資料夾名稱
    """
    return edition.edition_label.strip() or edition.publisher.strip() or t_in(locale, "catalog.edition.unnamed")


def _with_details(piece: Piece, composers: Sequence[Composer], locale: str, both: bool = False) -> str:
    """曲名加上括號裡的編曲者（沒有時作曲家）與區別，括號與連接詞照 locale 的語言；兩者都沒有時只有曲名

    Args:
        piece: 曲目
        composers: 作曲家工作表的全部作曲家
        locale: 語言
        both: 作曲家（寫全名）與編曲者都寫
    """
    title = piece.title.strip()
    arranger = piece.arranger.strip()
    arranged = t_in(locale, "catalog.piece.arranged_by", name=arranger) if arranger else ""
    if both:
        composer = _composer(piece, composers)
        origins = [(composer.name.strip() or composer_label(composer)) if composer else "", arranged]
    else:
        origins = [arranged or composer_name(piece, composers)]
    details = [text for text in (*origins, piece.distinction.strip()) if text]
    if not details:
        return title
    separator = t_in(locale, "catalog.piece.detail_separator")
    return t_in(locale, "catalog.piece.display", title=title, detail=separator.join(details))


def indistinct_piece(
    title: str, composer: str, arranger: str, distinction: str, pieces: Sequence[Piece],
    composers: Sequence[Composer], exclude_id: str = "",
) -> Optional[Piece]:
    """譜庫裡跟這首分不出來的曲目：曲名、作曲家、編曲者與區別都相同（不看前後空白與大小寫）

    Args:
        title: 曲名
        composer: 作曲家的名稱（全名或簡稱都認）；沒有作曲家時為空字串
        arranger: 編曲者；原創作品為空字串
        distinction: 區別
        pieces: 譜庫裡全部的曲目
        composers: 作曲家工作表的全部作曲家
        exclude_id: 編輯時那首曲目本身的 ID，不跟自己比

    Returns:
        第一首分不出來的曲目；都分得出來時為 None
    """
    wanted = (text_key(title), text_key(arranger), text_key(distinction))
    for piece in pieces:
        if piece.id == exclude_id or wanted != (
            text_key(piece.title), text_key(piece.arranger), text_key(piece.distinction)
        ):
            continue
        found = _composer(piece, composers)
        names = {text_key(found.name), text_key(found.name_short)} - {""} if found else set()
        if (text_key(composer) in names) if names else not text_key(composer):
            return piece
    return None


def _sole(edition: Edition, editions: Sequence[Edition]) -> bool:
    """版本是不是它的曲目唯一的版本"""
    return not any(other.id != edition.id and other.piece_id == edition.piece_id for other in editions)


def edition_text(edition: Edition, editions: Sequence[Edition], locale: str = "") -> str:
    """版本的顯示文字：版本名稱，沒有就出版社；都沒有時，曲目唯一的版本是「唯一的版本」，否則「未命名版本」

    Args:
        edition: 要顯示的版本
        editions: 譜庫裡全部的版本，或至少這首曲目的全部版本（數這首曲目有幾個）
        locale: 沒有名稱時寫成哪個語言；省略時照介面語言
    """
    named = edition.edition_label.strip() or edition.publisher.strip()
    if named:
        return named
    return t_in(locale or get_locale(), "catalog.edition.sole" if _sole(edition, editions) else "catalog.edition.unnamed")


def link_edition_text(edition: Edition, editions: Sequence[Edition], locale: str = "") -> str:
    """連線的顯示（曲目 › 版本 › 樂章）裡的版本：曲目只有一個版本時是空字串（略過版本），否則同 edition_text

    Args:
        edition: 連到的版本
        editions: 譜庫裡全部的版本，或至少這首曲目的全部版本
        locale: 同 edition_text
    """
    return "" if _sole(edition, editions) else edition_text(edition, editions, locale)


def place_text(piece_title: str, edition_label: str, movement_id: str, movement_name: str) -> str:
    """譜庫裡一處（連線）的顯示：曲目 › 版本 › 樂章；整首時寫整首，版本是空字串（曲目只有一個版本）時略過

    Args:
        piece_title: 曲目的顯示文字
        edition_label: 版本（link_edition_text）
        movement_id: 樂章 ID；整首為空字串
        movement_name: 樂章名稱
    """
    movement = movement_name if movement_id else t("catalog.link.whole")
    if not edition_label:
        return t("catalog.link.path_sole_edition", piece=piece_title, movement=movement)
    return t("catalog.link.path", piece=piece_title, edition=edition_label, movement=movement)


def movement_text(movement: Movement) -> str:
    """樂章的顯示文字：編號與名稱，都沒有時是樂章 ID"""
    return " ".join(part for part in (movement.movement_number.strip(), movement.name.strip()) if part) or movement.id


def movements_named(text: str, movements: Sequence[Movement]) -> List[str]:
    """人寫的是哪幾個樂章（編號）：先看頁上的寫法，再看名稱，再看編號（4、IV、Ⅳ、第四樂章都認）；對不到時是空的"""
    if not text_key(text):
        return []

    def numbered(words: str) -> str:
        """編號換成同一種寫法"""
        return text_key(movement_words(words))
    return next((found for found in (
        [movement.id for movement in movements if written(text) == written(name(movement))]
        for name, written in (
            (movement_text, text_key), (lambda movement: movement.name, text_key), (movement_text, numbered),
            (lambda movement: movement.movement_number, numbered), (lambda movement: movement.movement_number, movement_numeral),
        )
    ) if found), [])


def says_whole(text: str) -> bool:
    """人寫的是「整首」"""
    return text_key(text) in {text_key(t_in(each, "catalog.link.whole")) for each in (LOCALE_ZH_TW, LOCALE_EN)}


@dataclass(frozen=True)
class EditionNames:
    """一首曲目各版本名稱的檢查結果

    Attributes:
        missing: 沒有名稱、要補上的版本（新建的那個是 NEW_EDITION）
        same: 有沒有兩個版本同名
    """
    missing: Tuple[str, ...] = ()
    same: bool = False

    @property
    def ok(self) -> bool:
        """每個要有名稱的都有，也沒有同名"""
        return not self.missing and not self.same


def current_edition_names(editions: Sequence[Edition], named: Mapping[str, EditionFields]) -> Dict[str, str]:
    """各版本要拿去檢查的名稱（版本 ID → 名稱）：named 裡這次要補上的名稱優先，否則版本工作表的名稱

    新建版本、批次登記收成另一個版本與版本欄位的畫面都以它組出 edition_names 的 names，再加上新版本的名稱。
    """
    return {e.id: (named[e.id].name if e.id in named else e.edition_label) for e in editions}


def edition_names(names: Mapping[str, str], checked: Optional[Collection[str]] = None) -> EditionNames:
    """檢查一首曲目各版本的名稱：只有一個版本時不必有名稱；兩個以上時每個都要有，而且不能同名

    Args:
        names: 曲目的每個版本（ID；要新建的是 NEW_EDITION）→ 名稱，含沒改的
        checked: 只檢查這些版本（「版本管理」頁籤改一個版本時只看它，其他既有的未命名版本之後再補）；省略時全部

    Returns:
        檢查結果
    """
    if len(names) < 2:
        return EditionNames()
    checked = list(names) if checked is None else [key for key in names if key in checked]
    missing = tuple(key for key in checked if not names[key].strip())
    same = any(
        text_key(names[key])
        and any(other != key and text_key(name) == text_key(names[key]) for other, name in names.items())
        for key in checked
    )
    return EditionNames(missing, same)
