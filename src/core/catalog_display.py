# -*- coding: utf-8 -*-
"""
曲目與版本的顯示文字，以及曲目資料夾的名稱

每個畫面顯示曲目時都經 piece_text，不自己組：只有一首叫這個名稱時寫曲名；同名時在括號裡加上編曲者
（「花好月圓（彭修文 編曲）」），沒有編曲者加作曲家（簡稱優先），再沒有就只寫區別；有區別時接在後面
（「花好月圓（彭修文 編曲，簡易版）」）。曲名比對時不看前後空白與大小寫。

同一首曲目是曲名、作曲家與編曲者都相同（GLOSSARY.md 的「曲目」）；都相同的兩首要靠區別分開，
indistinct_piece 找出跟要新建或改成的曲目分不出來的那首（新建與編輯時擋下，畫面送出前也以它判斷要不要填區別）。
編曲者寫「不詳」也只是一個值。

曲目資料夾的名稱也在這裡（piece_folder_name），括號裡的寫法跟顯示文字相同，只是不論有沒有同名一律加上：
「花好月圓（彭修文 編曲）」、原創作品「展覽會之畫（穆索斯基）」，都沒有時只有曲名。泠靈建、改名或整理曲目資料夾都經它。
資料夾名稱照譜庫目錄的語言（標題列的語言）取，不看介面語言，每台電腦、每個人取的名稱都一樣，比對「是不是泠靈取的名稱」才準。

使用範例：
    from core.catalog_display import indistinct_piece, piece_folder_name, piece_text
    label = piece_text(piece, targets.pieces, targets.composers)   # 「展覽會之畫（拉威爾 編曲）」
    clash = indistinct_piece("展覽會之畫", "穆索斯基", "拉威爾", "", pieces, composers)  # 分不出來的那首或 None
    name = piece_folder_name(piece, composers, LOCALE_ZH_TW)       # 「展覽會之畫（穆索斯基）」
"""
from typing import Optional, Sequence

from core.catalog_models import Composer, Piece
from core.locale import get_locale, t_in


def _key(text: str) -> str:
    """比對用的寫法：去掉前後空白、不分大小寫"""
    return text.strip().casefold()


def _composer(piece: Piece, composers: Sequence[Composer]) -> Optional[Composer]:
    """曲目的作曲家；沒填或作曲家工作表裡已經沒有時為 None"""
    if not piece.composer_id:
        return None
    return next((composer for composer in composers if composer.id == piece.composer_id), None)


def composer_name(piece: Piece, composers: Sequence[Composer]) -> str:
    """曲目的作曲家顯示的名稱：簡稱，沒有簡稱時全名；沒有作曲家時為空字串"""
    composer = _composer(piece, composers)
    return (composer.name_short.strip() or composer.name.strip()) if composer else ""


def piece_text(piece: Piece, pieces: Sequence[Piece], composers: Sequence[Composer]) -> str:
    """曲目的顯示文字：只有一首叫這個名稱時是曲名，同名時加上分得出來的說明

    Args:
        piece: 要顯示的曲目
        pieces: 譜庫裡全部的曲目（判斷有沒有同名的；可以不含 piece 本身）
        composers: 作曲家工作表的全部作曲家

    Returns:
        顯示文字
    """
    title = piece.title.strip()
    namesake = any(other.id != piece.id and _key(other.title) == _key(title) for other in pieces)
    return _with_details(piece, composers, get_locale()) if namesake else title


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


def _with_details(piece: Piece, composers: Sequence[Composer], locale: str) -> str:
    """曲名加上括號裡的編曲者（沒有時作曲家）與區別，括號與連接詞照 locale 的語言；兩者都沒有時只有曲名"""
    title = piece.title.strip()
    arranger = piece.arranger.strip()
    origin = t_in(locale, "catalog.piece.arranged_by", name=arranger) if arranger else composer_name(piece, composers)
    details = [text for text in (origin, piece.distinction.strip()) if text]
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
    wanted = (_key(title), _key(arranger), _key(distinction))
    for piece in pieces:
        if piece.id == exclude_id or (_key(piece.title), _key(piece.arranger), _key(piece.distinction)) != wanted:
            continue
        found = _composer(piece, composers)
        names = {_key(found.name), _key(found.name_short)} - {""} if found else set()
        if (_key(composer) in names) if names else not _key(composer):
            return piece
    return None
