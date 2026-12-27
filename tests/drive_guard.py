# -*- coding: utf-8 -*-
"""
守著人自己的檔：每一個會動到 Drive 的請求，都要緊接在「問過它現在在哪裡、是泠靈的」之後

譜庫核心的測試都經它連到假 Drive（tests/catalog_core_case.py、tests/fake_account.py），所以新加的操作不必另外登記：沒有問就動手、問到是人自己的
還動手，那個測試就失敗。讀（取一個檔、列資料夾）不算動；中間隔著別的請求（讀寫試算表、下載、動過另一個），之前問到的就不算數。

人在 Drive 上做的（FakeDrive 的 move、trash…）不經這裡。

使用範例：
    acts = Acts()
    drive = GuardedDrive(google, root, acts)
    CatalogService(drive.sheets(sheets), drive, ...)
    self.assertEqual(acts.wrong, [])
"""
import inspect
import os
import sys
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Mapping, Set, Tuple

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import CLUB_SETTING_SCORES_FOLDER, SHEET_CLUB_SETTINGS, SHEET_EDITIONS
from core.catalog_errors import CatalogError
from core.catalog_models import DriveFile
from core.catalog_rows import numbered_records
from tests.fake_google_catalog import FakeDrive, FakeGoogle

# 只是看：記下看到什麼在哪裡
READS = ("get_file", "list_files")
# 動到一個檔或資料夾的（引數 file_id）；另外有 add_parent 的是搬進那裡
ACTS = ("update_content", "rename_or_move", "move_to_trash", "take_out_of_trash", "keep_revision")
# 放東西進一個資料夾的（引數 parent）
PUTS = ("upload", "create_folder", "copy")
# 兩種都不是，隔著它們的，之前問到的不算數
OTHERS = ("download", "download_revision", "list_revisions", "generate_ids")


@dataclass
class Acts:
    """泠靈動過 Drive 的每一次

    Attributes:
        wrong: 不該動卻動了的，沒有先問就動的
        starts: 每一次動手之前，緊接著的那幾個問是從第幾個請求開始的
        late: 問過之後、動手之前的空檔裡才被人搬走的：擋不住，動到的是哪幾個
        meanwhile: 第幾個請求之前，人做什麼；跟 FakeGoogle.before_request 不同的是，剛好落在空檔裡時會記進 late
    """
    wrong: List[str] = field(default_factory=list)
    starts: List[int] = field(default_factory=list)
    late: Set[str] = field(default_factory=set)
    meanwhile: Dict[int, Callable[[], None]] = field(default_factory=dict)


class GuardedDrive:
    """接在假 Drive 前面的一層；一條連線一個"""

    def __init__(self, google: FakeGoogle, root: str, acts: Acts):
        """
        Args:
            google: 假 Google
            root: 譜庫的根資料夾
            acts: 動過的都記在這裡
        """
        self._google, self._drive, self._root, self._acts = google, google.drive, root, acts
        self._start = 0  # 緊接著的這幾個問是從第幾個請求開始的；還沒問時為 0
        self._seen: Dict[str, Tuple[str, ...]] = {}  # 緊接著的這幾個請求問到的：檔或資料夾 → 在哪裡

    def sheets(self, sheets) -> "WatchedSheets":
        """同一條連線的試算表：每次讀寫都算隔開"""
        return WatchedSheets(sheets, lambda: (self._let_people_act(), self.forget()))

    def _let_people_act(self) -> None:
        """要送下一個請求了：輪到人做的先做"""
        self._acts.meanwhile.pop(self._google.requests + 1, lambda: None)()

    def __getattr__(self, name: str):
        """關口的每個方法：讀的記下看到什麼，動的先核對"""
        real = getattr(self._drive, name)
        if name in READS:
            return lambda *args, **values: self._read(real, *args, **values)
        if name in (*ACTS, *PUTS, *OTHERS):
            return lambda *args, **values: self._act(name, real, *args, **values)
        return real

    def _read(self, real, /, *args, **values):
        """問一次，記下在哪裡"""
        self._let_people_act()
        self._start = self._start or self._google.requests + 1
        try:
            found = real(*args, **values)
        except CatalogError:
            self._seen[args[0]] = ()
            raise
        for file in [found] if isinstance(found, DriveFile) else found.files:
            self._seen[file.id] = tuple(file.parents)
        return found

    def _act(self, name: str, real, /, *args, **values):
        """要動了：核對之後照做，問過的就不再算數"""
        self._let_people_act()
        given = inspect.signature(getattr(FakeDrive, name)).bind(self._drive, *args, **values).arguments
        targets = [given["file_id"], given.get("add_parent", "")] if name in ACTS else [given["parent"]] if name in PUTS else []
        self._acts.starts.append(self._start or self._google.requests + 1)
        for target in filter(None, targets):
            if name in ("create_folder", "take_out_of_trash") and target == self._root:
                continue  # 建「樂譜」；整個譜庫被丟掉了
            why = self._why_not(target, self._seen)
            if why:
                self._acts.wrong.append(f"{name}：{self._called(target)}{why}")
            elif self._why_not(target, {item.id: tuple(item.parents) for item in self._drive._items.values()}):
                self._acts.late.add(target)
        try:
            return real(*args, **values)
        finally:
            self.forget()

    def forget(self) -> None:
        """之前問到的不算數了"""
        self._seen.clear()
        self._start = 0

    def _why_not(self, item_id: str, seen: Mapping[str, Tuple[str, ...]]) -> str:
        """照 seen（檔或資料夾 → 在哪裡），為什麼不能動；是泠靈的時是空字串"""
        scores = self._scores()
        for _level in range(20):
            if item_id in scores:
                return ""
            if item_id not in seen:
                return f"，沒有先問「{self._called(item_id)}」在哪裡"
            above = next(iter(seen[item_id]), "")
            if above == self._root:
                return "" if self._is_old_edition(item_id) else "是人自己的，在根資料夾"
            if not above:
                return "是人自己的"
            item_id = above
        return "是人自己的"

    def _called(self, item_id: str) -> str:
        """它叫什麼"""
        item = self._drive._items.get(item_id)
        return f"「{item.name}」（{item_id}）" if item is not None else item_id

    def _scores(self) -> Set[str]:
        """「樂譜」；記在社團設定"""
        found = set()
        for sheets in self._google.spreadsheets.values():
            if SHEET_CLUB_SETTINGS in sheets._tabs:
                found |= {row[1] for row in sheets.rows(SHEET_CLUB_SETTINGS) if row[:1] == [CLUB_SETTING_SCORES_FOLDER] and len(row) > 1}
        return found - {""} | {item.id for item in self._drive._items.values() if item.name == "樂譜" and item.id.startswith(("gen-", "released-"))}

    def _is_old_edition(self, folder_id: str) -> bool:
        """直接放在根資料夾的版本的資料夾：泠靈建的，或現在登記著的"""
        if folder_id.startswith(("gen-", "released-")):
            return self._drive.file(folder_id).name not in ("雜項", "樂譜")
        return any(
            record["drive_folder_id"] == folder_id for sheets in self._google.spreadsheets.values() if SHEET_EDITIONS in sheets._tabs
            for _number, record in numbered_records(sheets.rows(SHEET_EDITIONS), SHEET_EDITIONS)
        )


class WatchedSheets:
    """接在假試算表前面的一層：每呼叫一次就說一聲"""

    def __init__(self, sheets, called: Callable[[], None]):
        """
        Args:
            sheets: 試算表關口
            called: 每次呼叫之前做什麼
        """
        self._sheets, self._called = sheets, called

    def __getattr__(self, name: str):
        """照原本的做"""
        real = getattr(self._sheets, name)
        if not callable(real):
            return real

        def call(*args, **values):
            """先說一聲"""
            self._called()
            return real(*args, **values)
        return call
