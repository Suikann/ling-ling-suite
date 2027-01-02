# -*- coding: utf-8 -*-
"""
假 HuaXia：記憶體裡的 Supabase，取代 HuaXia 用戶端的 HTTP session

照 requests.Session 的 request 介面（方法、網址、params、json、headers）收請求，回傳有 status_code、json() 的回應，
注入給 HuaXiaClient；不連網。實作泠靈用到的 Supabase 端點：

- Auth：authorize（由開瀏覽器的替身呼叫 authorize 取得授權碼）、PKCE 兌換、續期與輪替
  （續期權杖只能用一次，重用用過的會撤銷整個 session）、logout 的 scope=local 與 global
  （sign_out_everywhere 扮演在 HuaXia 網頁按了登出全部）。
- PostgREST：資料表的讀取（select 欄位、eq 與 in 篩選、order、limit 與 offset），各表的讀取權限照 HuaXia 的 RLS
  寫在 _READ_POLICIES。一次最多回傳 max_rows 列（同 Supabase 的 max_rows，預設 1000），多的要分頁讀。
  撤回與收回用的刪除（DELETE，要有篩選）只有幹部刪得到 scores 與 piece_parts，刪聲部連帶刪掉它的排人與樂譜。
  撤回取消歸分部用的修改（PATCH，要有篩選）只有幹部改得到 piece_parts，其他人改不到任何列、不報錯。
- 曲目資料夾（piece_folders、piece_folder_items，欄位照 HuaXia 的 schema）：社內成員讀得到，只有幹部新增與修改得到。新增（POST）
  可以帶 on_conflict 與 Prefer 的 resolution：merge-duplicates 改掉已有的那一列，ignore-duplicates 不動它，都沒有時
  重複的回 409、23505。add_folder、put_in_folder 扮演幹部在網頁上建資料夾、放進別的曲目，remove_piece、remove_folder 是刪掉。
- 排人（part_assignments，欄位照 HuaXia 的 schema：id、part_id、user_id 或 ringer_id）：以 assign 加入，
  讀取權限簡化成 is_insider（不實作 in_part）。聲部的小老師與備註以 configure_part 設定；練習回報（practice_reports）
  以 add_practice_report 加入，讀取權限照 can_see_report 簡化成自己的與 is_staff，刪聲部時它的 part_id 設成 null。
- rpc：is_officer（帳號啟用且有 admin 或 officer）；發譜函式與它的版本查詢預設不存在（同 HuaXia 合併 #117 之前），
  以 install_publish_function 裝上指定的版本。發譜函式照 docs/huaxia/LINGLING.md：以呼叫者身分執行（不是幹部時
  新增被 RLS 擋下、修改與刪除找不到可以動的列），匿名不能呼叫；任何一步不成就丟出文件裡的錯誤代碼，資料表回到呼叫前。
- 曲目（pieces）與聲部（piece_parts）：以 add_piece、add_part 加入，讀取權限照 HuaXia 的 RLS 簡化成 is_insider
  （不實作 in_piece 的排人判斷）；聲部組沒給時照 HuaXia 的觸發器以 guess_section 依名稱補上。發譜函式（介面版本 3 起）的
  update_parts 給了 sort 才改現有聲部的順序。
- 分部（piece_parts.parent_id）：add_part 給 parent_id 加入，或由發譜函式（介面版本 2 起）的 absorb 收成分部；
  set_parent 扮演幹部在網頁的聲部表單設定所屬聲部（替排了人的聲部加第一個分部時把人移到那個分部）。
  照 HuaXia 的觸發器，任何寫入（加入的輔助函式與發譜函式）都擋下只分兩層、同一首曲目、樂譜不登記到分部、
  有分部的聲部不排人以外的寫法（23514），分部的聲部組跟著所屬聲部；刪聲部（REST 與 remove_part）連分部一起刪。
- 樂譜（scores）、學期（semesters）與場次（events）：以 add_score、add_semester、add_event 加入，曲目掛上場次
  （event_pieces）以 attach_piece 加入；樂譜的讀取權限
  簡化成 is_staff（幹部或老師，不實作排到聲部的人），場次照 can_see_event 簡化成幹部全看得到、其他社內成員看得到
  不是只給幹部的場次，event_pieces 照它的場次，學期是 is_active。rename_score 扮演幹部在網頁上改了樂譜名稱。
- Storage（bucket scores）：put_object 放檔；列出（POST /storage/v1/object/list/scores）回傳某個資料夾底下一層的
  檔與子資料夾，讀取權限簡化成 is_staff；上傳（POST /storage/v1/object/scores/<路徑>）不覆寫，已有檔時同舊版 Storage
  回 400、本體 statusCode 409；刪除（DELETE /storage/v1/object/scores，本體 prefixes）略過沒有的檔。上傳與刪除只有幹部做得到。

擴充（之後的工單）：新資料表加進 tables 與 _READ_POLICIES；寫入在 _rest 裡依方法分派（POST、PATCH、DELETE）；
新的 rpc 函式加進 functions（名稱對應以（使用者 ID，參數）求值的函式）；Storage 的請求在 _storage 依路徑分派。
每個請求都記在 requests，可以設成連不上（go_offline）、讓某幾個請求斷線（drop_requests，例如第 1 段的某次上傳）、
讓某首曲目的切換失敗（fail_switch）、讓 Storage 的某些檔刪不掉（refuse_storage_deletes，同 RLS 擋下時回 200 與
不含它們的清單），或讓續期卡住直到放行（hold_refreshes）。

使用範例：
    from tests.fake_huaxia import FakeHuaXia
    huaxia = FakeHuaXia()
    huaxia.add_account("officer_amy", roles=("officer",))
    huaxia.sign_in_as("officer_amy")
    browser = CallbackBrowser(provider=huaxia.authorize)
    client = HuaXiaClient(session=huaxia)
"""
import base64
import copy
import datetime
import hashlib
import itertools
import re
import threading
import uuid
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple
from urllib.parse import parse_qs, urlsplit

import requests

from services.huaxia_client import PUBLISH_FUNCTION, PUBLISH_VERSION_FUNCTION

# 假 HuaXia 發的 access token 有效秒數（Supabase 預設 3600）
TOKEN_LIFETIME = 3600
# Supabase 對 loopback IP 的回呼網址直接放行；其他網址會被導回 HuaXia 首頁
_LOOPBACK_PREFIX = "http://127.0.0.1:"


def _now() -> datetime.datetime:
    """現在的 UTC 時間（帶時區）"""
    return datetime.datetime.now(datetime.timezone.utc)


def _s256(verifier: str) -> str:
    """PKCE 的 S256 challenge：BASE64URL(SHA256(verifier))，不補 ="""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


class _Response:
    """requests.Response 的替身：狀態碼與 JSON 內容"""

    def __init__(self, status_code: int, payload: Any = None):
        """以狀態碼與 JSON 內容建立回應；payload 為 None 時沒有內容（例如 204）"""
        self.status_code = status_code
        self._payload = payload

    @property
    def ok(self) -> bool:
        """狀態碼小於 400"""
        return self.status_code < 400

    @property
    def text(self) -> str:
        """回應內容的文字"""
        import json
        return "" if self._payload is None else json.dumps(self._payload, ensure_ascii=False)

    def json(self) -> Any:
        """回應內容；沒有內容時丟 ValueError（同 requests）"""
        if self._payload is None:
            raise ValueError("No content")
        return self._payload


class _FunctionError(Exception):
    """資料庫函式丟出的錯誤：PostgREST 回的 HTTP 狀態碼與錯誤代碼（SQLSTATE）"""

    def __init__(self, status: int, code: str, message: str):
        """以 HTTP 狀態碼、錯誤代碼與訊息建立"""
        super().__init__(message)
        self.status = status
        self.code = code


def _auth_error(status: int, error_code: str, msg: str) -> _Response:
    """Supabase Auth 的錯誤回應格式"""
    return _Response(status, {"code": status, "error_code": error_code, "msg": msg})


class FakeHuaXia:
    """記憶體裡的 HuaXia（Supabase）；可從多個執行緒同時送請求"""

    def __init__(self):
        """建立沒有帳號的假 HuaXia；新的 Discord 帳號第一次登入時自動建立待核准的帳號（同 HuaXia 的觸發器）"""
        self._lock = threading.RLock()
        self._counter = itertools.count(1)
        self.expires_in = TOKEN_LIFETIME
        self.offline = False
        self.max_rows = 1000
        self.requests: List[Dict[str, Any]] = []
        self.tables: Dict[str, List[Dict[str, Any]]] = {
            "profiles": [], "user_roles": [], "pieces": [], "piece_parts": [], "scores": [], "semesters": [],
            "events": [], "event_pieces": [], "part_assignments": [], "practice_reports": [],
            "piece_folders": [], "piece_folder_items": [],
        }
        # Storage bucket scores 裡的檔：路徑對應內容
        self.objects: Dict[str, bytes] = {}
        self._stored_at: Dict[str, datetime.datetime] = {}  # 隔了一陣子的檔是什麼時候傳的；沒有的是剛剛
        # 又傳了一次已經有的檔
        self.repeated_uploads: List[str] = []
        self.functions: Dict[str, Callable[[Optional[str], dict], Any]] = {"is_officer": self._is_officer}
        # Discord 帳號名稱對應 HuaXia 的使用者 ID；使用者 ID 對應 auth.users 的那筆
        self._identities: Dict[str, str] = {}
        self._users: Dict[str, Dict[str, Any]] = {}
        self._signing_in = ""
        # 授權碼對應（code_challenge，使用者 ID）；兌換一次就刪
        self._codes: Dict[str, Tuple[str, str]] = {}
        # session ID 對應使用者 ID；續期權杖對應（session ID，是否用過）；access token 對應（session ID，使用者 ID）
        self._sessions: Dict[str, str] = {}
        self._refresh_tokens: Dict[str, List[Any]] = {}
        self._access_tokens: Dict[str, Tuple[str, str]] = {}
        self._refresh_gate: Optional[threading.Event] = None
        # 排定斷線的請求：[方法, 路徑, 還要放過幾個, 還要斷幾個, HuaXia 收到了沒有]
        self._drops: List[List[Any]] = []
        # 照做、回應卻看不懂的路徑
        self._garbled: List[str] = []
        # 某個路徑的下一個請求之前、之後做的事
        self._beforehand: List[Tuple[str, Callable[[], Any]]] = []
        self._afterwards: List[Tuple[str, Callable[[], Any]]] = []
        # 切換會失敗的曲目編號對應（HTTP 狀態碼，錯誤代碼）
        self._switch_failures: Dict[str, Tuple[int, str]] = {}
        # Storage 刪不掉的路徑（同 RLS 擋下：照樣回 200，只是不在刪掉的清單裡）
        self._kept_objects: set = set()

    # --- 測試設定 ---

    def add_account(
        self, discord_name: str, status: str = "active", roles: Iterable[str] = ("officer",),
        created_at: Optional[datetime.datetime] = None, metadata: Optional[Dict[str, Any]] = None,
    ) -> str:
        """加入一個以 Discord 登入的帳號，回傳使用者 ID

        Args:
            discord_name: Discord 帳號名稱
            status: profiles.status（pending、active、inactive）
            roles: user_roles 裡的身分組
            created_at: 帳號建立時間；省略時為一年前
            metadata: Auth 回應裡 user 的 user_metadata；省略時照 Discord 的欄位以 discord_name 填
        """
        with self._lock:
            user_id = str(uuid.uuid4())
            created = created_at or _now() - datetime.timedelta(days=365)
            self._identities[discord_name] = user_id
            self._users[user_id] = {"discord_name": discord_name, "created_at": created, "metadata": metadata}
            self.tables["profiles"].append({
                "id": user_id, "display_name": discord_name, "status": status, "created_at": created.isoformat(),
            })
            for role in roles:
                self.tables["user_roles"].append({"user_id": user_id, "role": role})
            return user_id

    def add_piece(
        self, title: str, composer: str = "", duration_min: Optional[float] = None, ensemble: str = "tutti",
        archived: bool = False,
    ) -> str:
        """加入一首曲目（pieces 的一列，欄位照 HuaXia 的 schema），回傳曲目編號"""
        with self._lock:
            piece_id = str(uuid.uuid4())
            self.tables["pieces"].append({
                "id": piece_id, "title": title, "composer": composer, "duration_min": duration_min, "notes": "",
                "archived": archived, "ensemble": ensemble, "created_at": _now().isoformat(),
            })
            return piece_id

    def add_part(
        self, piece_id: str, name: str, needed: str = "1", needed_min: int = 1, section: Optional[str] = None,
        sort: int = 0, parent_id: Optional[str] = None,
    ) -> str:
        """在曲目上加入一個聲部（piece_parts 的一列），回傳聲部編號；聲部組沒給時照觸發器以 guess_section 補上。
        給了 parent_id 是那個聲部的分部，聲部組跟著所屬聲部；違反分部的規則時不加，丟 _FunctionError（23514）"""
        with self._lock:
            part_id = str(uuid.uuid4())
            self._insert("piece_parts", {
                "id": part_id, "piece_id": piece_id, "name": name, "needed": needed, "needed_min": needed_min,
                "sort": sort, "tutor_id": None, "note": "", "section": section or guess_section(name),
                "parent_id": parent_id,
            })
            return part_id

    def remove_part(self, part_id: str) -> None:
        """刪掉一個聲部（幹部在網頁上刪了它），連它的分部、排的人與樂譜一起刪（on delete cascade）"""
        with self._lock:
            gone = {row["id"] for row in self.tables["piece_parts"] if part_id in (row["id"], row.get("parent_id"))}
            self.tables["piece_parts"] = [row for row in self.tables["piece_parts"] if row["id"] not in gone]
            self._drop_children(gone)

    def set_parent(self, part_id: str, parent_id: Optional[str]) -> None:
        """幹部在網頁的聲部表單設定所屬聲部（parent_id 為 None 是移出來、變回獨立聲部）。替排了人的聲部加第一個分部時，
        照網頁的確認把人移到那個分部；違反分部的規則時不改，丟 _FunctionError（23514）"""
        with self._lock:
            before = copy.deepcopy(self.tables)
            if parent_id is not None and not any(row.get("parent_id") == parent_id for row in self.tables["piece_parts"]):
                for assignment in self.tables["part_assignments"]:
                    if assignment["part_id"] == parent_id:
                        assignment["part_id"] = part_id
            for row in self.tables["piece_parts"]:
                if row["id"] == part_id:
                    row["parent_id"] = parent_id
            try:
                self._settle_divisi()
            except _FunctionError:
                self.tables = before
                raise

    def configure_part(self, part_id: str, tutor_id: Optional[str] = None, note: Optional[str] = None) -> None:
        """在網頁上設定一個聲部的小老師（tutor_id）或備註（note）；沒給的不改"""
        with self._lock:
            for row in self.tables["piece_parts"]:
                if row["id"] == part_id:
                    if tutor_id is not None:
                        row["tutor_id"] = tutor_id
                    if note is not None:
                        row["note"] = note

    def add_practice_report(self, user_id: str, piece_id: str, part_id: Optional[str], title: str = "練習") -> str:
        """一位團員交了一份練習回報（practice_reports 的一列），回傳回報編號"""
        with self._lock:
            report_id = str(uuid.uuid4())
            self.tables["practice_reports"].append({
                "id": report_id, "user_id": user_id, "piece_id": piece_id, "part_id": part_id, "title": title,
                "url": "", "note": "", "created_at": _now().isoformat(),
            })
            return report_id

    def rename_part(self, part_id: str, name: str) -> None:
        """改一個聲部的名稱（幹部在網頁上改了它）"""
        with self._lock:
            for row in self.tables["piece_parts"]:
                if row["id"] == part_id:
                    row["name"] = name

    def add_score(
        self, piece_id: str, part_id: Optional[str], file_path: str, title: str = "",
        section: Optional[str] = None, created_by: Optional[str] = None,
    ) -> str:
        """在曲目上登記一份樂譜（scores 的一列），回傳樂譜編號；part_id 為 None 是總譜（section 不為 None 是舊的分組樂譜）。
        登記到分部時不加，丟 _FunctionError（23514）"""
        with self._lock:
            score_id = str(uuid.uuid4())
            self._insert("scores", {
                "id": score_id, "piece_id": piece_id, "part_id": part_id, "title": title, "file_path": file_path,
                "audio_url": "", "section": section, "created_by": created_by, "created_at": _now().isoformat(),
            })
            return score_id

    def rename_score(self, score_id: str, title: str) -> None:
        """改一份樂譜的名稱（幹部在網頁上改了它）"""
        with self._lock:
            for row in self.tables["scores"]:
                if row["id"] == score_id:
                    row["title"] = title

    def add_semester(self, name: str, is_current: bool = False) -> str:
        """加入一個學期（semesters 的一列），回傳學期編號；設成本學期時其他學期不再是本學期（同 HuaXia 的唯一索引）"""
        with self._lock:
            semester_id = str(uuid.uuid4())
            if is_current:
                for row in self.tables["semesters"]:
                    row["is_current"] = False
            today = _now().date()
            self.tables["semesters"].append({
                "id": semester_id, "name": name, "starts_on": today.isoformat(), "ends_on": today.isoformat(),
                "is_current": is_current, "created_at": _now().isoformat(),
            })
            return semester_id

    def add_event(
        self, semester_id: Optional[str], title: str, starts_at: datetime.datetime, ends_at: datetime.datetime,
        kinds: Iterable[str] = ("concert",), location: str = "", audience: str = "insiders",
    ) -> str:
        """加入一個場次（events 的一列），回傳場次編號；kind 照觸發器取 kinds 的第一個"""
        with self._lock:
            event_id = str(uuid.uuid4())
            kinds = list(kinds)
            self.tables["events"].append({
                "id": event_id, "semester_id": semester_id, "kind": kinds[0], "kinds": kinds, "title": title,
                "starts_at": starts_at.isoformat(), "ends_at": ends_at.isoformat(), "location": location, "note": "",
                "audience": audience, "counts_attendance": True,
            })
            return event_id

    def attach_piece(self, event_id: str, piece_id: str) -> None:
        """把曲目掛上場次（event_pieces 的一列，幹部在網頁上掛的）"""
        with self._lock:
            self.tables["event_pieces"].append({"event_id": event_id, "piece_id": piece_id})

    def assign(self, part_id: str, user_id: Optional[str] = None, ringer_id: Optional[str] = None) -> str:
        """把一位團員（或槍手）排進聲部（part_assignments 的一列，幹部在網頁上排的），回傳排人的編號；
        排進有分部的聲部時不加，丟 _FunctionError（23514）"""
        assert user_id or ringer_id, "part_assignments 要有 user_id 或 ringer_id"
        with self._lock:
            assignment_id = str(uuid.uuid4())
            self._insert("part_assignments", {
                "id": assignment_id, "part_id": part_id, "user_id": user_id, "ringer_id": ringer_id, "guest_name": None,
            })
            return assignment_id

    def add_folder(self, name: str, sort: int = 0, folder_id: str = "") -> str:
        """幹部在網頁上建一個曲目資料夾，回傳編號"""
        with self._lock:
            folder = {**_NEW_ROWS["piece_folders"](), "name": name, "sort": sort}
            folder["id"] = folder_id or folder["id"]
            self.tables["piece_folders"].append(folder)
            return folder["id"]

    def put_in_folder(self, folder_id: str, piece_id: str, sort: int = 0) -> None:
        """幹部在網頁上把一首放進資料夾"""
        with self._lock:
            self.tables["piece_folder_items"].append({"folder_id": folder_id, "piece_id": piece_id, "sort": sort})

    def folder(self, name: str) -> List[str]:
        """叫這個名稱的資料夾裡有哪幾首（曲名），同網頁照 sort 排、0 的排最後；沒有或有兩個同名的時 AssertionError"""
        with self._lock:
            found = [row["id"] for row in self.tables["piece_folders"] if row["name"] == name]
            assert len(found) == 1, (name, [row["name"] for row in self.tables["piece_folders"]])
            titles = {row["id"]: row["title"] for row in self.tables["pieces"]}
            items = [row for row in self.tables["piece_folder_items"] if row["folder_id"] == found[0]]
            return [titles[row["piece_id"]] for row in sorted(items, key=lambda row: row["sort"] or float("inf"))]

    def archive(self, table: str, row_id: str, archived: bool = True) -> None:
        """幹部在網頁上封存一首曲目（pieces）或一個資料夾（piece_folders），或取消封存；平常都不顯示"""
        with self._lock:
            next(row for row in self.tables[table] if row["id"] == row_id).update(archived=archived)

    def remove_piece(self, piece_id: str) -> None:
        """幹部在網頁上刪掉一首，連同它的聲部、排人、樂譜登記、場次與資料夾裡的（on delete cascade）；Storage 的檔不動"""
        with self._lock:
            parts = {row["id"] for row in self.tables["piece_parts"] if row["piece_id"] == piece_id}
            self.tables["part_assignments"] = [row for row in self.tables["part_assignments"] if row["part_id"] not in parts]
            for table in ("piece_parts", "scores", "event_pieces", "piece_folder_items"):
                self.tables[table] = [row for row in self.tables[table] if row["piece_id"] != piece_id]
            self.tables["pieces"] = [row for row in self.tables["pieces"] if row["id"] != piece_id]

    def remove_folder(self, folder_id: str) -> None:
        """幹部在網頁上刪掉一個資料夾；曲目還在"""
        with self._lock:
            self.tables["piece_folder_items"] = [r for r in self.tables["piece_folder_items"] if r["folder_id"] != folder_id]
            self.tables["piece_folders"] = [row for row in self.tables["piece_folders"] if row["id"] != folder_id]

    def put_object(self, path: str, content: bytes = b"pdf") -> None:
        """在 Storage 的 bucket scores 放一個檔"""
        with self._lock:
            self.objects[path] = content

    def age_objects(self, days: int) -> None:
        """現在 Storage 裡的每個檔都當作幾天前傳的"""
        with self._lock:
            self._stored_at = dict.fromkeys(self.objects, _now() - datetime.timedelta(days=days))

    def install_publish_function(self, version: Optional[int]) -> None:
        """裝上 HuaXia 的發譜函式與它的版本查詢，介面版本是 version；None 為沒有發譜函式（呼叫時回 PGRST202）"""
        with self._lock:
            if version is None:
                self.functions.pop(PUBLISH_VERSION_FUNCTION, None)
                self.functions.pop(PUBLISH_FUNCTION, None)
            else:
                self.functions[PUBLISH_VERSION_FUNCTION] = lambda user_id, _args: self._publish_version(user_id, version)
                self.functions[PUBLISH_FUNCTION] = lambda user_id, args: self._publish_atomically(
                    user_id, args.get("payload") or {}, version,
                )

    def sign_in_as(self, discord_name: str) -> None:
        """之後在瀏覽器登入的是這個 Discord 帳號"""
        self._signing_in = discord_name

    def set_status(self, discord_name: str, status: str) -> None:
        """改這個 Discord 帳號在 HuaXia 的帳號狀態"""
        with self._lock:
            user_id = self._identities[discord_name]
            for row in self.tables["profiles"]:
                if row["id"] == user_id:
                    row["status"] = status

    def remove_roles(self, discord_name: str) -> None:
        """拿掉這個 Discord 帳號在 HuaXia 的所有身分組"""
        with self._lock:
            user_id = self._identities[discord_name]
            self.tables["user_roles"] = [r for r in self.tables["user_roles"] if r["user_id"] != user_id]

    def add_roles(self, discord_name: str, *roles: str) -> None:
        """給這個 Discord 帳號幾個身分組"""
        with self._lock:
            for role in roles:
                self.tables["user_roles"].append({"user_id": self._identities[discord_name], "role": role})

    def sign_out_everywhere(self, discord_name: str) -> None:
        """在 HuaXia 網頁登出全部（global）：這個帳號所有 session 的續期權杖都作廢"""
        with self._lock:
            self._end_sessions(lambda session_user: session_user == self._identities[discord_name])

    def go_offline(self) -> None:
        """之後的請求都連不上"""
        self.offline = True

    def after(self, path: str, action: Callable[[], Any]) -> None:
        """下一個這個路徑的請求做完、回應之前做一件事：別人剛好在這時候改了什麼，或這台電腦的磁碟剛好滿了

        Args:
            path: 路徑，同 drop_requests
            action: 做什麼
        """
        self._afterwards.append((path.rstrip("/"), action))

    def before(self, path: str, action: Callable[[], Any]) -> None:
        """下一個這個路徑的請求收到之前做一件事；參數同 after"""
        self._beforehand.append((path.rstrip("/"), action))

    def _do_once(self, planned: List[Tuple[str, Callable[[], Any]]], path: str) -> None:
        """做一次排好的事"""
        found = next((each for each in planned if path == each[0] or path.startswith(each[0] + "/")), None)
        if found is not None:
            planned.remove(found)
            found[1]()

    def drop_requests(self, method: str, path: str, skip: int = 0, times: int = 1, applied: bool = False) -> None:
        """排定斷線：方法相同、路徑是 path 或在它底下的請求，放過前 skip 個，接著 times 個連不上（丟 ConnectionError），
        之後的照常

        Args:
            method: HTTP 方法（GET、POST、DELETE…）；"*" 是每一種
            path: 路徑，空字串是全部，例如 "/storage/v1/object/scores"（DELETE 是刪除，POST 它底下的是上傳）、
                "/rest/v1/rpc/lingling_publish"（切換）
            skip: 先放過幾個
            times: 斷幾個
            applied: HuaXia 收到、也做了，只是回應沒有回來；預設是沒收到
        """
        with self._lock:
            self._drops.append([method.upper(), path.rstrip("/"), skip, times, applied])

    def garble(self, path: str) -> None:
        """這個路徑的下一個請求照做，回來的是 200，內容卻不是 JSON"""
        with self._lock:
            self._garbled.append(path)

    def expire_access_tokens(self) -> None:
        """發出去的 access token 都過期了（電腦睡著時，泠靈以為還有效）；續期權杖照舊"""
        with self._lock:
            self._access_tokens.clear()

    def fail_switch(self, piece_id: str, status: int = 404, code: str = "PT404") -> None:
        """之後這首曲目的切換（發譜函式）都失敗，丟出這個錯誤代碼，資料表不變（例如幹部剛在網頁上刪了聲部）"""
        with self._lock:
            self._switch_failures[piece_id] = (status, code)

    def stop_meddling(self) -> None:
        """排定的斷線（drop_requests）、請求前後要做的事（before、after）都不算了"""
        with self._lock:
            for planned in (self._drops, self._beforehand, self._afterwards):
                planned.clear()

    def allow_switch(self, piece_id: str) -> None:
        """這首曲目的切換又做得成了"""
        with self._lock:
            self._switch_failures.pop(piece_id, None)

    def refuse_storage_deletes(self, *paths: str) -> None:
        """之後刪 Storage 的這幾個檔都刪不掉（扮演 Storage 的 RLS 擋下）：回應照樣是 200，只是不在刪掉的清單裡"""
        with self._lock:
            self._kept_objects.update(paths)

    def hold_refreshes(self) -> threading.Event:
        """之後的續期請求收到後先卡住，直到回傳的 Event 被 set 才回應"""
        self._refresh_gate = threading.Event()
        return self._refresh_gate

    # --- 查詢收到的請求 ---

    def refreshes(self) -> List[str]:
        """各次續期送出的續期權杖"""
        return [r["json"]["refresh_token"] for r in self._token_requests("refresh_token")]

    def logouts(self) -> List[str]:
        """各次登出請求的 scope"""
        return [r["params"].get("scope", "global") for r in self.requests if r["path"] == "/auth/v1/logout"]

    def live_sessions(self, discord_name: str) -> int:
        """這個帳號還有效（續期權杖還能用）的 session 數"""
        with self._lock:
            user_id = self._identities.get(discord_name)
            return sum(1 for session_user in self._sessions.values() if session_user == user_id)

    def _token_requests(self, grant_type: str) -> List[Dict[str, Any]]:
        """這種 grant_type 的權杖請求"""
        return [
            r for r in self.requests
            if r["path"] == "/auth/v1/token" and r["params"].get("grant_type") == grant_type
        ]

    # --- 瀏覽器那一端 ---

    def authorize(self, url: str) -> Dict[str, str]:
        """瀏覽器開了授權網址、在 Discord 同意之後，Supabase 帶回本機回呼的參數

        記下 code_challenge，發一個綁定目前登入的 Discord 帳號的授權碼；這個 Discord 帳號在 HuaXia 還沒有帳號時，
        像 HuaXia 的觸發器一樣建立一個待核准、沒有身分組的帳號。

        Args:
            url: 泠靈開的授權網址

        Returns:
            回呼的 query 參數（code）
        """
        query = {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}
        assert urlsplit(url).path == "/auth/v1/authorize", url
        assert query["provider"] == "discord", query
        assert query["code_challenge_method"].lower() == "s256", query
        assert query["redirect_to"].startswith(_LOOPBACK_PREFIX), query
        with self._lock:
            user_id = self._identities.get(self._signing_in)
            if user_id is None:
                user_id = self.add_account(self._signing_in, status="pending", roles=(), created_at=_now())
            code = f"code-{next(self._counter)}"
            self._codes[code] = (query["code_challenge"], user_id)
        return {"code": code}

    # --- requests.Session 介面 ---

    def request(self, method: str, url: str, params=None, json=None, headers=None, timeout=None, **kwargs):
        """收下一個請求，依端點回應；連不上時丟 requests.ConnectionError"""
        parts = urlsplit(url)
        query = {key: values[0] for key, values in parse_qs(parts.query).items()}
        query.update(params or {})
        record = {
            "method": method.upper(), "path": parts.path, "params": query, "json": json, "headers": headers or {},
            "data": kwargs.get("data"),
        }
        with self._lock:
            self.requests.append(record)
            dropped = self._dropped(record)
            if dropped and dropped[4] and not self.offline:
                self._route(record)
        if self.offline or dropped:
            raise requests.ConnectionError("Failed to establish a new connection")
        if not record["headers"].get("apikey"):
            return _Response(401, {"message": "No API key found in request"})
        if record["path"] == "/auth/v1/token" and query.get("grant_type") == "refresh_token" and self._refresh_gate:
            self._refresh_gate.wait(10)
        self._do_once(self._beforehand, record["path"])
        with self._lock:
            response = self._route(record)
        self._do_once(self._afterwards, record["path"])
        if record["path"] in self._garbled:
            self._garbled.remove(record["path"])
            return _Response(200)
        return response

    def _dropped(self, record: Dict[str, Any]) -> Optional[List[Any]]:
        """這個請求排定要斷線的那一項（drop_requests），用掉一次；沒有排定時為 None"""
        for drop in self._drops:
            method, path, skip, times, _applied = drop
            under = record["path"] == path or record["path"].startswith(path + "/")
            if method not in ("*", record["method"]) or not under or times <= 0:
                continue
            if skip > 0:
                drop[2] -= 1
                return None
            drop[3] -= 1
            return drop
        return None

    def _route(self, record: Dict[str, Any]) -> _Response:
        """依路徑分派到 Auth、rpc 或 PostgREST"""
        path = record["path"]
        if path == "/auth/v1/token":
            return self._token(record["params"].get("grant_type"), record["json"] or {})
        if path == "/auth/v1/logout":
            return self._logout(record)
        if self._has_unknown_token(record):
            if path.startswith("/storage/v1/"):  # Storage 自己的格式
                return _Response(400, {"statusCode": "403", "error": "Unauthorized", "message": '"exp" claim timestamp check failed'})
            return _Response(401, {"code": "PGRST301", "message": "JWT expired", "details": None, "hint": None})
        if path.startswith("/rest/v1/rpc/"):
            return self._rpc(path[len("/rest/v1/rpc/"):], record)
        if path.startswith("/rest/v1/"):
            return self._rest(path[len("/rest/v1/"):], record)
        if path.startswith("/storage/v1/"):
            return self._storage(path[len("/storage/v1/"):], record)
        return _Response(404, {"message": "Not found"})

    # --- Auth ---

    def _token(self, grant_type: str, body: dict) -> _Response:
        """POST /auth/v1/token：PKCE 兌換或續期"""
        if grant_type == "pkce":
            entry = self._codes.pop(body.get("auth_code"), None)
            if entry is None:
                return _auth_error(404, "flow_state_not_found", "invalid flow state, no valid flow state found")
            challenge, user_id = entry
            if _s256(body.get("code_verifier", "")) != challenge:
                return _auth_error(
                    400, "bad_code_verifier", "code challenge does not match previously saved code verifier",
                )
            session_id = str(uuid.uuid4())
            self._sessions[session_id] = user_id
            return self._issue(session_id)
        if grant_type == "refresh_token":
            entry = self._refresh_tokens.get(body.get("refresh_token"))
            if entry is None:
                return _auth_error(400, "refresh_token_not_found", "Invalid Refresh Token: Refresh Token Not Found")
            session_id, used = entry
            if used:
                # 重用用過的續期權杖視為竊用：撤銷整個 session
                self._end_sessions(lambda _user: False, session_id)
                return _auth_error(400, "refresh_token_already_used", "Invalid Refresh Token: Already Used")
            entry[1] = True
            return self._issue(session_id)
        return _auth_error(400, "unsupported_grant_type", "unsupported_grant_type")

    def _issue(self, session_id: str) -> _Response:
        """為 session 發新的 access token 與續期權杖"""
        user_id = self._sessions[session_id]
        n = next(self._counter)
        access, refresh = f"access-{n}", f"refresh-{n}"
        self._access_tokens[access] = (session_id, user_id)
        self._refresh_tokens[refresh] = [session_id, False]
        user = self._users[user_id]
        name = user["discord_name"]
        return _Response(200, {
            "access_token": access, "token_type": "bearer", "expires_in": self.expires_in,
            "refresh_token": refresh,
            "user": {
                "id": user_id, "aud": "authenticated", "role": "authenticated",
                "created_at": user["created_at"].isoformat(),
                "app_metadata": {"provider": "discord", "providers": ["discord"]},
                "user_metadata": user.get("metadata") if user.get("metadata") is not None else {
                    "full_name": name, "name": f"{name}#0", "custom_claims": {"global_name": name.title()},
                },
            },
        })

    def _logout(self, record: Dict[str, Any]) -> _Response:
        """POST /auth/v1/logout：local 只結束這個 session，global 結束這個帳號的所有 session"""
        bearer = self._bearer(record)
        if bearer is None:
            return _auth_error(401, "no_authorization", "This endpoint requires a valid Bearer token")
        session_id, user_id = bearer
        scope = record["params"].get("scope", "global")
        if scope == "local":
            self._end_sessions(lambda _user: False, session_id)
        else:
            self._end_sessions(lambda session_user: session_user == user_id)
        return _Response(204)

    def _end_sessions(self, matches: Callable[[str], bool], session_id: Optional[str] = None) -> None:
        """結束 session_id 那個 session 與 matches 判定為真的帳號的所有 session：續期權杖全部作廢"""
        ended = {sid for sid, user in self._sessions.items() if sid == session_id or matches(user)}
        for sid in ended:
            del self._sessions[sid]
        self._refresh_tokens = {t: e for t, e in self._refresh_tokens.items() if e[0] not in ended}

    def _bearer(self, record: Dict[str, Any]) -> Optional[Tuple[str, str]]:
        """請求帶的 access token 對應的（session ID，使用者 ID）；沒帶或不認得時為 None"""
        authorization = record["headers"].get("Authorization", "")
        if not authorization.startswith("Bearer "):
            return None
        return self._access_tokens.get(authorization[len("Bearer "):])

    def _caller(self, record: Dict[str, Any]) -> Optional[str]:
        """呼叫者的使用者 ID（PostgREST 的 auth.uid()）；匿名時為 None"""
        bearer = self._bearer(record)
        return bearer[1] if bearer else None

    def _has_unknown_token(self, record: Dict[str, Any]) -> bool:
        """帶了 access token，卻過期或不認得：整個請求不收，不是當成匿名"""
        return record["headers"].get("Authorization", "").startswith("Bearer ") and self._bearer(record) is None

    # --- rpc 與 PostgREST ---

    def _rpc(self, name: str, record: Dict[str, Any]) -> _Response:
        """POST /rest/v1/rpc/<name>：呼叫 functions 裡的函式，回傳它的值"""
        function = self.functions.get(name)
        if function is None:
            return _Response(404, {"code": "PGRST202", "message": f"Could not find the function public.{name}"})
        try:
            return _Response(200, function(self._caller(record), record["json"] or {}))
        except _FunctionError as e:
            return _Response(e.status, {"code": e.code, "message": str(e), "details": None, "hint": None})

    def _publish_version(self, user_id: Optional[str], version: int) -> int:
        """HuaXia 的 lingling_publish_version：只給登入的人呼叫，回報介面版本"""
        self._signed_in(user_id, PUBLISH_VERSION_FUNCTION)
        return version

    def _publish_atomically(self, user_id: Optional[str], payload: Dict[str, Any], version: int) -> Dict[str, Any]:
        """HuaXia 的 lingling_publish（介面版本 version）：失敗時（_FunctionError）資料表回到呼叫前，同一個交易"""
        self._signed_in(user_id, PUBLISH_FUNCTION)
        before = {table: copy.deepcopy(rows) for table, rows in self.tables.items()}
        try:
            return self._publish(user_id, payload, version)
        except _FunctionError:
            self.tables = before
            raise

    def _publish(self, user_id: Optional[str], payload: Dict[str, Any], version: int) -> Dict[str, Any]:
        """照 docs/huaxia/LINGLING.md 切換一首曲目；不符規則時丟 _FunctionError（錯誤代碼照文件）"""
        if payload.get("version") != version:
            raise _FunctionError(409, "PT409", f"泠靈的發譜介面版本 {payload.get('version')} 與 HuaXia 的 {version} 不符")
        piece_id = payload.get("piece_id")
        if not piece_id:
            raise _FunctionError(400, "22023", "缺少 piece_id")
        # 以呼叫者身分執行：RLS 只讓幹部寫，不是幹部時新增被擋下、修改與刪除找不到可以動的列
        officer = self._is_officer(user_id, {})
        new_piece = payload.get("new_piece")
        piece_created = False
        if isinstance(new_piece, dict):
            _check_insert(officer, "pieces")
        if isinstance(new_piece, dict) and not any(p["id"] == piece_id for p in self.tables["pieces"]):
            self.tables["pieces"].append({
                "id": piece_id, "title": new_piece["title"], "composer": new_piece.get("composer") or "",
                "duration_min": new_piece.get("duration_min"), "notes": "", "archived": False,
                "ensemble": new_piece.get("ensemble") or "tutti", "created_at": _now().isoformat(),
            })
            piece_created = True
        if piece_id in self._switch_failures:
            status, code = self._switch_failures[piece_id]
            raise _FunctionError(status, code, f"排定失敗的切換：{piece_id}")
        if not any(p["id"] == piece_id for p in self.tables["pieces"]):
            raise _FunctionError(404, "PT404", f"找不到曲目 {piece_id}")
        created, new_parts = [], {}
        for part in payload.get("create_parts") or []:
            if part["name"] in new_parts:
                raise _FunctionError(400, "22023", f"同一次發譜新建了兩個「{part['name']}」聲部")
            _check_insert(officer, "piece_parts")
            part_id = self.add_part(
                piece_id, part["name"], _given(part, "needed", "1"), _given(part, "needed_min", 1),
                part.get("section") or None, _given(part, "sort", 0),
            )
            new_parts[part["name"]] = part_id
            created.append({"id": part_id, "name": part["name"], "absorbed": []})
        for change in payload.get("update_parts") or []:
            row = self._piece_part(piece_id, change.get("id")) if officer else None
            if row is None:
                raise _FunctionError(404, "PT404", f"找不到這首曲目的聲部 {change.get('id')}（可能已被刪除，或沒有權限）")
            if change.get("needed") is not None:
                row["needed"] = change["needed"]
            if change.get("needed_min") is not None:
                row["needed_min"] = change["needed_min"]
            if change.get("section") is not None:
                row["section"] = change["section"] or guess_section(row["name"])
            if change.get("sort") is not None:
                row["sort"] = change["sort"]
            self._settle_divisi()
        own_path = f"lingling/{re.escape(piece_id)}/[0-9a-f]{{64}}-[0-9a-z]{{1,32}}\\.pdf"
        requested = set(payload.get("remove_scores") or [])
        # 只撤這首曲目泠靈發的；指到別人放的或別首曲目的就整個不做，已經不在的略過
        foreign = next((
            row["id"] for row in self.tables["scores"]
            if row["id"] in requested and (row["piece_id"] != piece_id or not re.fullmatch(own_path, row["file_path"] or ""))
        ), None)
        if foreign is not None:
            raise _FunctionError(400, "22023", f"不能撤掉這筆樂譜登記（不是這首曲目泠靈發的）：{foreign}")
        removing = requested if officer else set()
        removed = [
            {"id": row["id"], "part_id": row["part_id"], "file_path": row["file_path"]}
            for row in self.tables["scores"] if row["piece_id"] == piece_id and row["id"] in removing
        ]
        gone = {row["id"] for row in removed}
        self.tables["scores"] = [row for row in self.tables["scores"] if row["id"] not in gone]
        # 收分部排在撤掉登記之後：被收的聲部上泠靈發的舊登記放進同一次的 remove_scores 就能先撤掉
        for part, made in zip(payload.get("create_parts") or [], created):
            for absorbed_id in part.get("absorb") or []:
                row = self._piece_part(piece_id, absorbed_id) if officer else None
                if row is None:
                    raise _FunctionError(404, "PT404", f"找不到這首曲目的聲部 {absorbed_id}（可能已被刪除，或沒有權限）")
                if row.get("parent_id") is not None:
                    raise _FunctionError(400, "23514", f"已經是分部，不能再收：{row['name']}")
                if any(score["part_id"] == absorbed_id for score in self.tables["scores"]):
                    raise _FunctionError(400, "23514", f"還有樂譜登記的聲部不能收成分部：{row['name']}")
                row["parent_id"] = made["id"]
                self._settle_divisi()
                made["absorbed"].append(absorbed_id)
        added = []
        for score in payload.get("add_scores") or []:
            if score.get("new_part") is not None and score.get("part_id") is not None:
                raise _FunctionError(400, "22023", "樂譜只能指定 part_id 或 new_part 其中一個")
            if score.get("new_part") is not None and score["new_part"] not in new_parts:
                raise _FunctionError(400, "22023", f"這次沒有新建「{score['new_part']}」聲部")
            part_id = new_parts[score["new_part"]] if score.get("new_part") is not None else score.get("part_id")
            if part_id is not None and self._piece_part(piece_id, part_id) is None:
                raise _FunctionError(404, "PT404", f"找不到這首曲目的聲部 {part_id}")
            if part_id is not None and self._piece_part(piece_id, part_id).get("parent_id") is not None:
                raise _FunctionError(400, "23514", f"樂譜不能登記到分部：{part_id}")
            path = score.get("file_path") or ""
            if not re.fullmatch(own_path, path):
                raise _FunctionError(400, "22023", f"不是泠靈的樂譜路徑：{path}")
            if path not in self.objects:
                raise _FunctionError(404, "PT404", f"檔案還沒傳到 Storage：{path}")
            if any(row["file_path"] == path for row in self.tables["scores"]):
                raise _FunctionError(409, "23505", f"已有樂譜登記這個檔：{path}")
            _check_insert(officer, "scores")
            score_id = self.add_score(piece_id, part_id, score["file_path"], score.get("title") or "", created_by=user_id)
            added.append({"id": score_id, "part_id": part_id, "file_path": score["file_path"]})
        attached = []
        for event_id in payload.get("attach_events") or []:
            if not any(event["id"] == event_id for event in self.tables["events"]):
                raise _FunctionError(409, "23503", 'insert or update on table "event_pieces" violates foreign key constraint')
            link = {"event_id": event_id, "piece_id": piece_id}
            _check_insert(officer, "event_pieces")
            if link not in self.tables["event_pieces"]:
                self.tables["event_pieces"].append(link)
                attached.append(event_id)
        return {
            "version": payload.get("version"), "piece_id": piece_id, "piece_created": piece_created,
            "created_parts": created, "added_scores": added, "removed_scores": removed, "attached_events": attached,
        }

    @staticmethod
    def _signed_in(user_id: Optional[str], function: str) -> bool:
        """只授權給登入的人的資料庫函式：匿名呼叫時丟 _FunctionError（PostgREST 回 401、42501）"""
        if user_id is None:
            raise _FunctionError(401, "42501", f"permission denied for function {function}")
        return True

    def _insert(self, table: str, row: Dict[str, Any]) -> None:
        """新增一列；違反分部的規則、聲部組不是那五組時不加，丟 _FunctionError（同 HuaXia 的觸發器與 check，23514）"""
        self.tables[table].append(row)
        try:
            self._settle_divisi()
        except _FunctionError:
            self.tables[table].remove(row)
            raise

    def _settle_divisi(self) -> None:
        """聲部組的 check，與 HuaXia 的觸發器 piece_parts_tree、scores_divisi、part_assignments_divisi：分部的聲部組改成所屬聲部的；
        違反分部的規則時丟 _FunctionError（PostgREST 回 400、23514）"""
        parts = {row["id"]: row for row in self.tables["piece_parts"]}
        parents = {row.get("parent_id") for row in parts.values()} - {None}
        for row in parts.values():
            parent = parts.get(row.get("parent_id"))
            if row.get("parent_id") is None:
                continue
            if parent is None or parent is row or parent.get("parent_id") is not None:
                raise _FunctionError(400, "23514", f"分部只分兩層：{row['name']}")
            if parent["piece_id"] != row["piece_id"]:
                raise _FunctionError(400, "23514", f"分部與所屬聲部要在同一首曲目：{row['name']}")
            if row["id"] in parents:
                raise _FunctionError(400, "23514", f"有分部的聲部不能再是分部：{row['name']}")
            row["section"] = parent["section"]
        sectioned = (*self.tables["piece_parts"], *self.tables["scores"])
        wrong = next((row for row in sectioned if row["section"] not in (None, *_SECTIONS)), None)
        if wrong is not None:
            raise _FunctionError(400, "23514", f"沒有這個聲部組：{wrong['section']}")
        for score in self.tables["scores"]:
            if parts.get(score["part_id"], {}).get("parent_id") is not None:
                raise _FunctionError(400, "23514", f"樂譜不能登記到分部：{score['file_path']}")
        for assignment in self.tables["part_assignments"]:
            if assignment["part_id"] in parents:
                raise _FunctionError(400, "23514", f"有分部的聲部不能排人：{assignment['part_id']}")

    def _piece_part(self, piece_id: str, part_id: Optional[str]) -> Optional[Dict[str, Any]]:
        """這首曲目上編號為 part_id 的聲部；沒有時為 None"""
        return next((
            row for row in self.tables["piece_parts"] if row["id"] == part_id and row["piece_id"] == piece_id
        ), None)

    def _is_officer(self, user_id: Optional[str], _args: dict) -> bool:
        """HuaXia 的 is_officer()：帳號啟用且有 admin 或 officer"""
        if user_id is None:
            return False
        active = any(p["id"] == user_id and p["status"] == "active" for p in self.tables["profiles"])
        return active and any(
            r["user_id"] == user_id and r["role"] in ("admin", "officer") for r in self.tables["user_roles"]
        )

    def _rest(self, table: str, record: Dict[str, Any]) -> _Response:
        """/rest/v1/<table>：讀取（GET）照 RLS 只回呼叫者看得到的列，依 order 排序、照 offset 與 limit
        取一段，一次最多 max_rows 列；修改（PATCH）見 _patch，刪除（DELETE）見 _delete"""
        if table not in self.tables:
            return _Response(404, {"code": "PGRST205", "message": f"Could not find the table public.{table}"})
        if record["method"] == "DELETE":
            return self._delete(table, record)
        if record["method"] == "PATCH":
            return self._patch(table, record)
        if record["method"] == "POST" and table in _INSERT_TABLES:
            return self._post(table, record)
        if record["method"] != "GET":
            return _Response(405, {"message": "Method not supported by the fake"})
        caller = self._caller(record)
        params = dict(record["params"])
        columns = [c.strip() for c in params.pop("select", "*").split(",")]
        order = params.pop("order", "")
        problem = _unreadable(table, [*columns, *(each.partition(".")[0] for each in order.split(","))], {
            column: value for column, value in params.items() if column not in ("offset", "limit")
        })
        if problem is not None:
            return problem
        offset = int(params.pop("offset", 0))
        limit = min(int(params.pop("limit", self.max_rows)), self.max_rows)
        rows = [
            row for row in self.tables[table]
            if _READ_POLICIES[table](self, caller, row) and all(_matches(row, k, v) for k, v in params.items())
        ]
        for column in reversed([c for c in order.split(",") if c]):
            name, _, direction = column.partition(".")
            rows.sort(key=lambda row: (row.get(name) is None, "" if row.get(name) is None else row[name]), reverse=direction == "desc")
        rows = rows[offset:offset + limit]
        if columns != ["*"]:
            rows = [{c: row.get(c) for c in columns} for row in rows]
        return _Response(200, rows)

    def _patch(self, table: str, record: Dict[str, Any]) -> _Response:
        """PATCH /rest/v1/<table>：把符合篩選的列改成本體的值，照 HuaXia 的 RLS 只有幹部改得到 piece_parts
        （part_write；其他人改不到任何列，不算錯）；沒有篩選時同 Supabase 的 safeupdate 拒絕。改完違反分部的規則時
        整個不改（23514）。帶 Prefer: return=representation 時回傳改到的列"""
        params = dict(record["params"])
        columns = [c.strip() for c in params.pop("select", "*").split(",")]
        if not params:
            return _Response(400, {"code": "21000", "message": "UPDATE requires a WHERE clause"})
        problem = _unreadable(table, [*columns, *(record["json"] or {})], params)
        if problem is not None:
            return problem
        allowed = table in _UPDATE_TABLES and self._is_officer(self._caller(record), {})
        changed = [
            row for row in self.tables[table] if allowed and all(_matches(row, k, v) for k, v in params.items())
        ]
        before = copy.deepcopy(self.tables)
        for row in changed:
            row.update(record["json"] or {})
        try:
            self._settle_divisi()
        except _FunctionError as e:
            self.tables = before
            return _Response(e.status, {"code": e.code, "message": str(e)})
        if "return=representation" not in record["headers"].get("Prefer", ""):
            return _Response(204)
        return _Response(200, [row if columns == ["*"] else {c: row.get(c) for c in columns} for row in changed])

    def _post(self, table: str, record: Dict[str, Any]) -> _Response:
        """POST /rest/v1/<table>：新增本體的一列或好幾列，全成或全不成；照 HuaXia 的 RLS 只有幹部新增得到（42501）。
        指到的資料夾、曲目不在時 23503，已經有的照 Prefer 的 resolution"""
        prefer, params = record["headers"].get("Prefer", ""), record["params"]
        given = record["json"] if isinstance(record["json"], list) else [record["json"] or {}]
        if not self._is_officer(self._caller(record), {}):
            return _Response(403, {"code": "42501", "message": f'new row violates row-level security policy for table "{table}"'})
        keys = _INSERT_TABLES[table]
        if "resolution=" in prefer:
            assert params.get("on_conflict", ",".join(keys)) == ",".join(keys), params
        before, written = copy.deepcopy(self.tables), []
        for row in given:
            known = next((each for each in self.tables[table] if all(each[key] == row.get(key) for key in keys)), None)
            if known is not None and "resolution=merge-duplicates" in prefer:
                known.update(row)
                written.append(known)
                continue
            if known is not None and "resolution=ignore-duplicates" in prefer:
                continue
            problem = (
                (409, "23505", "duplicate key value") if known is not None else
                (400, "23514", "name") if table == "piece_folders" and not (row.get("name") or "").strip() else
                (409, "23503", "foreign key") if any(
                    not any(each["id"] == row.get(column) for each in self.tables[parent])
                    for column, parent in _PARENTS.get(table, ())
                ) else None
            )
            if problem is not None:
                self.tables = before
                return _Response(problem[0], {"code": problem[1], "message": problem[2]})
            new = {**_NEW_ROWS[table](), **row}
            self.tables[table].append(new)
            written.append(new)
        if "return=representation" not in prefer:
            return _Response(201)
        columns = [c.strip() for c in params.get("select", "*").split(",")]
        return _Response(201, [row if columns == ["*"] else {c: row.get(c) for c in columns} for row in written])

    def _delete(self, table: str, record: Dict[str, Any]) -> _Response:
        """DELETE /rest/v1/<table>：刪掉符合篩選的列，照 HuaXia 的 RLS 只有幹部刪得到 scores 與 piece_parts
        （score_write、part_write；其他人刪不到任何列，不算錯）；沒有篩選時同 Supabase 的 safeupdate 拒絕。
        刪聲部連帶刪掉它的分部、兩者的排人與樂譜（on delete cascade）。帶 Prefer: return=representation 時回傳
        直接刪掉的列"""
        params = dict(record["params"])
        columns = [c.strip() for c in params.pop("select", "*").split(",")]
        if not params:
            return _Response(400, {"code": "21000", "message": "DELETE requires a WHERE clause"})
        allowed = table in _DELETE_TABLES and self._is_officer(self._caller(record), {})
        doomed = [
            row for row in self.tables[table] if allowed and all(_matches(row, k, v) for k, v in params.items())
        ]
        # 刪聲部連它的分部一起刪（on delete cascade，回傳的只有直接刪掉的列）
        doomed_ids = {row["id"] for row in doomed} if table == "piece_parts" else set()
        cascaded = [row for row in self.tables[table] if row.get("parent_id") in doomed_ids]
        gone = {id(row) for row in doomed + cascaded}
        self.tables[table] = [row for row in self.tables[table] if id(row) not in gone]
        if table == "piece_parts":
            self._drop_children({row["id"] for row in doomed + cascaded})
        if "return=representation" not in record["headers"].get("Prefer", ""):
            return _Response(204)
        return _Response(200, [row if columns == ["*"] else {c: row.get(c) for c in columns} for row in doomed])

    def _drop_children(self, part_ids: Set[str]) -> None:
        """這幾個聲部刪掉了：排的人與樂譜跟著刪（on delete cascade），練習紀錄留著、不再指著聲部（on delete set null）"""
        for child in ("part_assignments", "scores"):
            self.tables[child] = [row for row in self.tables[child] if row.get("part_id") not in part_ids]
        for report in self.tables["practice_reports"]:
            if report["part_id"] in part_ids:
                report["part_id"] = None

    def _storage(self, path: str, record: Dict[str, Any]) -> _Response:
        """/storage/v1/...：bucket scores 的列出某個資料夾底下一層、上傳（不覆寫）與刪除（照 Supabase 的回應格式）"""
        caller = self._caller(record)
        method = record["method"]
        if path == "object/list/scores" and method == "POST":
            return self._list_objects(caller, record["json"] or {})
        if path.startswith("object/scores/") and method == "POST":
            return self._upload_object(caller, path[len("object/scores/"):], record)
        if path == "object/scores" and method == "DELETE":
            # scores_delete：只有幹部刪得到；刪不到的不算錯，只是不在回傳的清單裡
            names = (record["json"] or {}).get("prefixes") or []
            gone = [
                name for name in names if name in self.objects and name not in self._kept_objects
            ] if self._is_officer(caller, {}) else []
            for name in gone:
                del self.objects[name]
                self._stored_at.pop(name, None)
            return _Response(200, [{"name": name, "bucket_id": "scores"} for name in gone])
        return _Response(405, {"message": "Storage request not supported by the fake"})

    def _upload_object(self, caller: Optional[str], name: str, record: Dict[str, Any]) -> _Response:
        """上傳一個檔，不覆寫（x-upsert: false）：已經有檔時同舊版 Storage 回 400、本體 statusCode 409；
        只有幹部上傳得到（scores_write）"""
        if caller is None or not self._is_officer(caller, {}):
            return _Response(403, {
                "statusCode": "403", "error": "Unauthorized",
                "message": "new row violates row-level security policy",
            })
        if name in self.objects:
            self.repeated_uploads.append(name)
            return _Response(400, {"statusCode": "409", "error": "Duplicate", "message": "The resource already exists"})
        self.objects[name] = bytes(record["data"] or b"")
        return _Response(200, {"Key": f"scores/{name}", "Id": str(uuid.uuid4())})

    def _list_objects(self, caller: Optional[str], body: Dict[str, Any]) -> _Response:
        """列出 bucket scores 某個資料夾底下一層的檔與子資料夾；讀取權限簡化成 is_staff"""
        if not self._is_staff(caller):
            return _Response(200, [])
        prefix = body.get("prefix", "").strip("/")
        folder = f"{prefix}/" if prefix else ""
        files: Dict[str, int] = {}
        folders = set()
        for name, content in self.objects.items():
            if not name.startswith(folder):
                continue
            rest = name[len(folder):]
            if "/" in rest:
                folders.add(rest.split("/", 1)[0])
            else:
                files[rest] = len(content)
        entries = [{"name": name, "id": None, "metadata": None} for name in sorted(folders)]
        entries += [
            {
                "name": name, "id": str(uuid.uuid5(uuid.NAMESPACE_URL, folder + name)), "metadata": {"size": size},
                "created_at": self._stored_at.get(folder + name, _now()).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            }
            for name, size in sorted(files.items())
        ]
        offset = int(body.get("offset", 0))
        return _Response(200, entries[offset:offset + int(body.get("limit", 100))])

    def _is_staff(self, user_id: Optional[str]) -> bool:
        """HuaXia 的 is_staff()：幹部或老師"""
        return self._is_officer(user_id, {}) or (self._is_active(user_id) and any(
            r["user_id"] == user_id and r["role"] == "teacher" for r in self.tables["user_roles"]
        ))

    def _can_see_event(self, user_id: Optional[str], row: Dict[str, Any]) -> bool:
        """HuaXia 的 can_see_event 簡化：幹部全看得到，其他社內成員看得到不是只給幹部的（不實作排人判斷）"""
        if self._is_officer(user_id, {}):
            return True
        return row["audience"] != "officers" and self._is_insider(user_id)

    def _is_active(self, user_id: Optional[str]) -> bool:
        """HuaXia 的 is_active()"""
        return any(p["id"] == user_id and p["status"] == "active" for p in self.tables["profiles"])

    def _is_insider(self, user_id: Optional[str]) -> bool:
        """HuaXia 的 is_insider()：帳號啟用，且身分組是社內的（admin、officer、leader、member、newbie、teacher、alumni）"""
        return self._is_active(user_id) and any(
            r["user_id"] == user_id and r["role"] in _INSIDER_ROLES for r in self.tables["user_roles"]
        )


def _given(fields: Dict[str, Any], name: str, default: Any) -> Any:
    """切換內容裡這個欄位的值；省略或 null 時為 default（同 SQL 的 coalesce）"""
    value = fields.get(name)
    return default if value is None else value


def _check_insert(officer: bool, table: str) -> None:
    """HuaXia 的 RLS 對新增的檢查：只有幹部能新增，否則丟 _FunctionError（PostgREST 回 403、42501）"""
    if not officer:
        raise _FunctionError(403, "42501", f'new row violates row-level security policy for table "{table}"')


def _unreadable(table: str, columns: Iterable[str], filters: Dict[str, str]) -> Optional[_Response]:
    """PostgREST 不收的讀寫：沒有的欄位（42703），編號的欄位拿不是 UUID 的去比（22P02）；都沒有問題時為 None"""
    missing = next((each for each in (*columns, *filters) if each not in ("", "*") and each not in _COLUMNS[table]), None)
    if missing is not None:
        return _Response(400, {"code": "42703", "message": f"column {table}.{missing} does not exist"})
    for column, condition in filters.items():
        operator, _, value = condition.partition(".")
        for each in _in_values(value[1:-1]) if operator == "in" else [value]:
            if (column == "id" or column.endswith("_id")) and not _is_uuid(each):
                return _Response(400, {"code": "22P02", "message": f'invalid input syntax for type uuid: "{each}"'})
    return None


def _is_uuid(value: str) -> bool:
    """是不是 UUID"""
    try:
        return str(uuid.UUID(value)) == value.lower()
    except ValueError:
        return False


def _matches(row: Dict[str, Any], column: str, condition: str) -> bool:
    """PostgREST 的篩選（目前只支援 eq. 與 in.(…)）；是非值照 PostgREST 寫成 true、false"""
    operator, _, value = condition.partition(".")
    assert operator in ("eq", "in"), f"fake supports eq and in only: {column}={condition}"
    actual = row.get(column)
    text = str(actual).lower() if isinstance(actual, bool) else str(actual)
    if operator == "in":
        assert value.startswith("(") and value.endswith(")"), condition
        return text in _in_values(value[1:-1])
    return text == value


def _in_values(listed: str) -> List[str]:
    """PostgREST 的 in.(…) 括號裡的值：以逗號分隔，雙引號括起的值裡可以有逗號，反斜線跳脫下一個字"""
    values: List[str] = []
    current = ""
    quoted = escaped = False
    for char in listed:
        if escaped:
            current += char
            escaped = False
        elif quoted and char == "\\":
            escaped = True
        elif char == '"':
            quoted = not quoted
        elif char == "," and not quoted:
            values.append(current)
            current = ""
        else:
            current += char
    values.append(current)
    return values


# HuaXia 的 guess_section(n)：依名稱猜聲部組，依序比對，都不符時為 None（省略其中的簡體寫法）
_SECTION_GUESSES = (
    ("吹管", "笛|笙|嗩吶|管子|簫|巴烏|葫蘆絲|dizi|sheng|suona|flute"),
    ("低音", "大提|低音提|倍大提|革胡|貝斯|cello|bass"),
    ("拉弦", "胡|erhu|gaohu|zhonghu"),
    ("彈撥", "琵琶|阮|柳琴|揚琴|箏|三弦|箜篌|pipa|ruan|liuqin|yangqin|guzheng"),
    ("打擊", "打擊|鼓|鑼|鈸|木魚|定音|鐘琴|鐵琴|木琴|鈴|梆子|板|perc|timp|drum"),
)


def guess_section(name: str) -> Optional[str]:
    """HuaXia 的 guess_section：piece_parts 的聲部組沒填時，觸發器依名稱補上的值"""
    return next((section for section, pattern in _SECTION_GUESSES if re.search(pattern, name, re.IGNORECASE)), None)


# 撤回與收回經 REST 刪除的資料表（HuaXia 的 RLS 讓幹部刪得到的：score_write、part_write）
_DELETE_TABLES = frozenset({"scores", "piece_parts"})
# 經 REST 修改的資料表（撤回時取消歸分部、資料夾改名；HuaXia 的 RLS 讓幹部改得到的：part_write、pfolder_write）
_UPDATE_TABLES = frozenset({"pieces", "piece_parts", "piece_folders"})
# HuaXia 的資料表各有哪些欄位（supabase/schema.sql 載進 Postgres 之後列出來的）
_COLUMNS = {table: frozenset(columns.split()) for table, columns in {
    "profiles": "id display_name real_name section instruments grade school bio officer_title avatar_url status created_at sections",
    "user_roles": "user_id role", "pieces": "id title composer duration_min notes archived created_at ensemble",
    "piece_parts": "id piece_id name needed needed_min sort tutor_id note section parent_id",
    "scores": "id piece_id part_id title file_path audio_url created_by created_at section",
    "semesters": "id name starts_on ends_on is_current created_at", "event_pieces": "event_id piece_id",
    "events": "id semester_id kind title starts_at ends_at location note section class_id audience calendar_key counts_attendance "
              "gcal_event_id created_by updated_at kinds sections",
    "part_assignments": "id part_id user_id ringer_id guest_name",
    "practice_reports": "id user_id piece_id part_id title url note created_at",
    "piece_folders": "id name sort created_at archived layouts", "piece_folder_items": "folder_id piece_id sort",
}.items()}
# 聲部組只能是這五組（piece_parts、scores 的 check）
_SECTIONS = ("吹管", "拉弦", "彈撥", "打擊", "低音")
# 經 REST 新增的資料表 → 主鍵（HuaXia 的 RLS 讓幹部新增得到的：pfolder_write、pfitem_write）
_INSERT_TABLES = {"piece_folders": ("id",), "piece_folder_items": ("folder_id", "piece_id")}
# 欄 → 指到哪張資料表
_PARENTS = {"piece_folder_items": (("folder_id", "piece_folders"), ("piece_id", "pieces"))}
# 新增時沒給的欄
_NEW_ROWS: Dict[str, Callable[[], Dict[str, Any]]] = {
    "piece_folders": lambda: {
        "id": str(uuid.uuid4()), "name": "", "sort": 0, "archived": False, "layouts": {}, "created_at": _now().isoformat(),
    },
    "piece_folder_items": lambda: {"sort": 0},
}


# HuaXia 的 is_insider() 認的身分組
_INSIDER_ROLES = frozenset({"admin", "officer", "leader", "member", "newbie", "teacher", "alumni"})


# 各資料表的讀取權限，照 HuaXia schema.sql 的 RLS：（假 HuaXia，呼叫者的使用者 ID，列）→ 看不看得到
_READ_POLICIES: Dict[str, Callable[[FakeHuaXia, Optional[str], Dict[str, Any]], bool]] = {
    "profiles": lambda fake, caller, row: row["id"] == caller or fake._is_active(caller),
    "user_roles": lambda fake, caller, row: row["user_id"] == caller or fake._is_active(caller),
    "pieces": lambda fake, caller, row: fake._is_insider(caller),
    "piece_parts": lambda fake, caller, row: fake._is_insider(caller),
    "scores": lambda fake, caller, row: fake._is_staff(caller),
    "semesters": lambda fake, caller, row: fake._is_active(caller),
    "events": lambda fake, caller, row: fake._can_see_event(caller, row),
    "event_pieces": lambda fake, caller, row: any(
        event["id"] == row["event_id"] and fake._can_see_event(caller, event) for event in fake.tables["events"]
    ),
    "part_assignments": lambda fake, caller, row: fake._is_insider(caller),
    "piece_folders": lambda fake, caller, row: fake._is_insider(caller),
    "piece_folder_items": lambda fake, caller, row: fake._is_insider(caller),
    # can_see_report 簡化：自己的與幹部、老師（is_staff）看得到
    "practice_reports": lambda fake, caller, row: row["user_id"] == caller or fake._is_staff(caller),
}
