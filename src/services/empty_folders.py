# -*- coding: utf-8 -*-
"""
泠靈在 Drive 上建的資料夾空了沒有：版本的、樂章的子資料夾、曲目資料夾

人建的資料夾就算是空的也不丟，裡面有它的就不算空。Drive 的垃圾桶（services/catalog_trash.py）與搬到別的樂章之後
（services/catalog_renames.py）共用。

使用範例：
    if is_empty(service, state, folder_id):
        service.trash_file(folder_id)
"""
from core.catalog_drive_bin import own_folders
from core.catalog_drive_names import given_folder_names
from core.catalog_models import DriveFile
from core.catalog_state import CatalogState
from services.catalog_service import CatalogService


def is_made_here(state: CatalogState, folder: DriveFile) -> bool:
    """譜庫裡的這個資料夾是泠靈建的：登記過的，或名稱是泠靈取的"""
    return folder.id in own_folders(state) or folder.name in given_folder_names(state)


def is_empty(service: CatalogService, state: CatalogState, folder_id: str) -> bool:
    """資料夾裡什麼都沒有，或只有泠靈建的、也是空的子資料夾；垃圾桶裡的不算

    Raises:
        CatalogError: 讀不到
    """
    return all(
        each.is_folder and is_made_here(state, each) and is_empty(service, state, each.id)
        for each in service.contents_of([folder_id])[folder_id]
    )
