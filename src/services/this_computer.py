# -*- coding: utf-8 -*-
"""
這台電腦的代號：譜庫目錄每一列記著是哪一台改的，兩台改到同一格時才說得出是誰

第一次用時抽一個，記在不隨帳號漫遊的本機資料目錄，兩台電腦才不會拿到同一個。不用電腦的名稱：它常常是真名，而譜庫目錄全社團看得到。

使用範例：
    device = this_computer(LOCAL_DEVICE_PATH, FileService())     # "9f2c61d0"
"""
import re
import uuid

from services.file_service import FileService

_DEVICE_KEY = "device"
_CODE = re.compile(r"[0-9a-f]{8}")


def this_computer(path: str, files: FileService) -> str:
    """這台電腦的代號；記不下來時這次照用，下次打開是另一個

    Args:
        path: 記在哪個檔
        files: 檔案服務
    """
    try:
        code = files.read_json(path)[_DEVICE_KEY]
        if isinstance(code, str) and _CODE.fullmatch(code):
            return code
    except (OSError, ValueError, KeyError, TypeError):
        pass
    code = uuid.uuid4().hex[:8]
    try:
        files.write_json_atomic(path, {_DEVICE_KEY: code})
    except OSError:
        pass
    return code
