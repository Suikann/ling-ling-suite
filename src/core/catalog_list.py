# -*- coding: utf-8 -*-
"""
譜庫視窗曲目清單的編制寫法、上次演出與搜尋

清單的每一列（core/catalog_models.py 的 PieceListing）由譜庫服務讀總覽時組好；這裡決定怎麼寫出編制、哪天是上次演出與怎麼比對搜尋。
編制依樂器表的順序寫成「曲笛×2、琵琶、二胡 I×6-8」（人數沒填或是 1 時只寫聲部），沒有樂器表時寫曲目工作表的編制欄，
譜庫目錄的曲目總覽用同一個寫法（edition_instrumentation）；
完整的編制依聲部組分行（「吹管｜曲笛×2 笙」），聲部組依在樂器表裡第一次出現的順序。
搜尋比對曲名、顯示文字、作曲家（簡稱與全名）、編曲者與區別，不看前後空白與大小寫；空白的搜尋全部符合。

使用範例：
    from core.catalog_list import instrumentation_by_section, instrumentation_text, listing_matches
    rows = [listing for listing in overview.listings if listing_matches(listing, "穆索斯基")]
    cell = instrumentation_text(listing)           # 「曲笛×2、琵琶、二胡 I×6-8」
    tip = instrumentation_by_section(listing)      # 「吹管｜曲笛×2\\n彈撥｜琵琶\\n拉弦｜二胡 I×6-8」
"""
from datetime import date
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from core.catalog_constants import PerformanceStatus
from core.catalog_models import Performance, Piece, PieceListing
from core.locale import get_locale, t, t_in
from core.models import Headcount
from core.sections import section_label
from core.typed_date import day_of, has_passed


def voice_text(name: str, headcount: Headcount, locale: str) -> str:
    """一個聲部連同人數：「曲笛×2」；人數沒填或是 1 時只寫聲部名稱"""
    count = headcount.text()
    return name if count in ("", "1") else t_in(locale, "catalog.list.voice_count", voice=name, count=count)


def edition_instrumentation(piece: Piece, voices: Sequence[Tuple[str, Headcount]], locale: str) -> str:
    """一個版本的編制：依樂器表的順序列出聲部與人數；沒有樂器表時是曲目工作表的編制欄（也沒有時為空字串）

    Args:
        piece: 曲目
        voices: 版本的編制（core/catalog_voices.py 的 EditionVoices.listed）
        locale: 寫成哪個語言：曲目清單照介面語言，曲目總覽照譜庫目錄的語言
    """
    if not voices:
        return piece.instrumentation.strip()
    return t_in(locale, "catalog.list.voice_separator").join(voice_text(name, count, locale) for name, count in voices)


def instrumentation_text(listing: PieceListing) -> str:
    """清單一列的編制（edition_instrumentation，照介面語言）"""
    return edition_instrumentation(listing.piece, [(voice.name, voice.headcount) for voice in listing.voices], get_locale())


def instrumentation_by_section(listing: PieceListing) -> str:
    """完整的編制依聲部組分行（「吹管｜曲笛×2 笙」），聲部組依在樂器表裡第一次出現的順序；沒有樂器表時同 instrumentation_text"""
    if not listing.voices:
        return instrumentation_text(listing)
    groups: Dict[str, List[str]] = {}
    for voice in listing.voices:
        groups.setdefault(voice.section, []).append(voice_text(voice.name, voice.headcount, get_locale()))
    return "\n".join(
        t("catalog.list.section_line", section=section_label(section), voices=" ".join(voices))
        for section, voices in groups.items()
    )


def listing_matches(listing: PieceListing, query: str) -> bool:
    """清單的一列符不符合搜尋：曲名、顯示文字、作曲家（簡稱與全名）、編曲者或區別含有 query（不看前後空白與大小寫）"""
    wanted = query.strip().casefold()
    if not wanted:
        return True
    piece = listing.piece
    fields = (piece.title, listing.text, listing.composer, listing.composer_full, piece.arranger, piece.distinction)
    return any(wanted in text.casefold() for text in fields)


def last_performed(performances: Iterable[Performance], today: Optional[date] = None) -> Dict[str, str]:
    """每首曲目上次演出的日期（曲目 ID → 日期），最晚的那一場；沒有演出過的不在裡面

    Args:
        performances: 演出紀錄，日期已經是那一場的（core/catalog_performances.py 的 dated）
        today: 今天，日期過了就是演過；省略時只看狀態是已演出的（舊的視窗）。狀態是取消的不算
    """
    dates: Dict[str, str] = {}
    for performance in performances:
        written, status, day = performance.performance_date.strip(), performance.status.strip(), day_of(performance.performance_date)
        is_past = today is not None and has_passed(day, today) and status != PerformanceStatus.CANCELLED.value
        if written and (is_past or status == PerformanceStatus.PERFORMED.value):
            dates[performance.piece_id] = max(dates.get(performance.piece_id, ""), written)
    return dates
