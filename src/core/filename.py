# -*- coding: utf-8 -*-
"""
檔名清理與同名後綴

把使用者輸入或模板產生的字串整理成可安全寫入檔案系統的檔名；同名時加上「 (1)」「 (2)」…後綴。

使用範例：
    from core.filename import ensure_extension, ensure_pdf_extension, numbered, sanitize_filename
    sanitize_filename('Flute: 1')            # 'Flute_ 1'
    sanitize_filename('   ', fallback='Part')  # 'Part'
    ensure_pdf_extension('Flute')            # 'Flute.pdf'
    ensure_extension('winter', '.llproj')    # 'winter.llproj'
    numbered('/out/Flute.pdf', 1)            # '/out/Flute (1).pdf'
    portable_name('Op. 3 No. 1.')            # 'Op. 3 No. 1'
"""
import os
import re

from core.constants import FILENAME_ILLEGAL_CHARS, PDF_EXTENSION

# Windows 留給裝置用的名稱，後面有沒有副檔名都不能當檔名
_DEVICES = frozenset({"con", "prn", "aux", "nul", *(f"{port}{number}" for port in ("com", "lpt") for number in range(1, 10))})


def sanitize_filename(name: str, fallback: str = "") -> str:
    """把非法字元換成底線並去除頭尾空白

    Args:
        name: 原始名稱
        fallback: 清理後為空時改用的名稱，預設為空字串（不回退）

    Returns:
        清理後的檔名
    """
    for ch in FILENAME_ILLEGAL_CHARS:
        name = name.replace(ch, "_")
    return name.strip() or fallback


def portable_name(name: str, fallback: str = "_") -> str:
    """換成哪一種系統都收的檔名或資料夾名稱：寫到隨身碟的，常常拿去別台電腦打開

    同 sanitize_filename，另外拿掉試算表一格裡的換行這類控制字元與結尾的點，Windows 留給裝置用的（CON、AUX…）後面接底線。

    Args:
        name: 檔名或一層資料夾的名稱
        fallback: 改完什麼都不剩（只有空白與點）時叫什麼

    Returns:
        改好的名稱
    """
    name = sanitize_filename(re.sub(r"[\x00-\x1f\x7f]+", " ", name)).rstrip(". ")
    stem, dot, rest = name.partition(".")
    return f"{stem.rstrip()}_{dot}{rest}" if stem.strip().lower() in _DEVICES else name or fallback


def ensure_pdf_extension(name: str) -> str:
    """檔名沒有 .pdf 副檔名（不分大小寫）時補上"""
    return ensure_extension(name, PDF_EXTENSION)


def ensure_extension(name: str, extension: str) -> str:
    """檔名沒有指定的副檔名（不分大小寫）時補上

    Args:
        name: 檔名或路徑
        extension: 副檔名，含開頭的點，例如 ".llproj"

    Returns:
        以該副檔名結尾的檔名或路徑
    """
    if name.lower().endswith(extension.lower()):
        return name
    return name + extension


def numbered(path: str, count: int) -> str:
    """同名時的後綴：在副檔名前加上「 (count)」；重新命名的重複目標與從譜庫下載的同名檔共用

    Args:
        path: 檔名或路徑
        count: 第幾個同名的（從 1 起算）

    Returns:
        加了後綴的檔名或路徑
    """
    base, ext = os.path.splitext(path)
    return f"{base} ({count}){ext}"
