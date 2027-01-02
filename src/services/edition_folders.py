# -*- coding: utf-8 -*-
"""
版本在 Drive 上的資料夾：還沒有就建一個、登記在版本上

傳譜（services/catalog_uploads.py）與把譜搬到別首（services/catalog_renames.py）共用，兩邊同時要同一個時也只建一個：要用的 ID 先記在這台
電腦，再以它建；回應沒收到、關掉再開，以同一個 ID 再建一次時取建好的那一個。樂章的子資料夾在 services/movement_folders.py。

使用範例：
    folder_id = placed_edition_folder(turn, service, keeper, "e1")
"""
from functools import partial

from core.catalog_constants import SHEET_EDITIONS
from core.catalog_drive_names import piece_names
from core.catalog_renames import folder_names, with_names_tried, with_new_folders
from core.catalog_unsent_scores import folder_keys, with_folder, with_ids
from services.catalog_folder_service import EditionFolderIds
from services.catalog_service import CatalogService
from services.google_link import Turn
from services.movement_folders import UploadKeeper

# 「樂譜」要用的 ID 在 CatalogState.folders 的鍵；版本的是 core/catalog_unsent_scores.py 的 folder_keys
SCORES_FOLDER = "scores"


def placed_edition_folder(turn: Turn, service: CatalogService, keeper: UploadKeeper, edition_id: str) -> str:
    """一個版本登記的資料夾，還沒有時建一個；版本已經不在時是空字串

    Raises:
        CatalogError: 建不起來
    """
    edition = keeper.state.rows[SHEET_EDITIONS].get(edition_id)
    if edition is None or edition["drive_folder_id"]:
        return edition["drive_folder_id"] if edition is not None else ""
    lacking = [key for key in (SCORES_FOLDER, *folder_keys(edition_id)) if key not in keeper.state.folders]
    if lacking:
        keeper.change(partial(with_ids, files={}, folders=dict(zip(lacking, service.drive_ids(len(lacking))))), turn)
    if not {SCORES_FOLDER, *folder_keys(edition_id)} <= keeper.state.folders.keys():  # 另一邊剛建好，用過的 ID 收走了
        return keeper.state.rows[SHEET_EDITIONS].get(edition_id, {}).get("drive_folder_id", "")
    scores = service.scores_home(keeper.state.folders[SCORES_FOLDER])
    return made_edition_folder(turn, service, keeper, edition_id, scores)


def made_edition_folder(turn: Turn, service: CatalogService, keeper: UploadKeeper, edition_id: str, scores: str) -> str:
    """建一個版本的資料夾並記下，連同叫什麼；要用的 ID 都要好了，上一次其實建好了時取那一個

    Args:
        turn: 哪一輪
        service: 接好的服務
        keeper: 記著譜庫內容的
        edition_id: 哪個版本，還沒有資料夾
        scores: 「樂譜」的 Drive ID

    Raises:
        CatalogError: 建不起來
    """
    state = keeper.state
    own, piece = (state.folders[key] for key in folder_keys(edition_id))
    names = folder_names(piece_names(state.rows, state.locale, state.rows[SHEET_EDITIONS][edition_id]["piece_id"]))
    keeper.change(partial(with_names_tried, names=names), turn)
    folder_id = service.place_edition(scores, edition_id, state.tables(), state.locale, EditionFolderIds(piece=piece, edition=own))
    keeper.change(lambda now: with_new_folders(with_folder(now, edition_id=edition_id, folder_id=folder_id), names), turn)
    return folder_id
