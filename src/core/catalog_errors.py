# -*- coding: utf-8 -*-
"""
譜庫的錯誤類別

譜庫讀寫失敗時，Google 回的失敗分成六類（斷網、要重新登入 Google、沒有權限、找不到、達到用量上限、其他），
另有一類「已經不在譜庫」：要改的紀錄在寫入前一刻已被另一台電腦刪掉，重送不會成功，處理按鈕是重新讀取；
以及「已經存在」：以預先向 Drive 要的檔案 ID 建檔，重送時 Drive 回 409，譜庫服務認得它是上一次建好的那份，不會到畫面上；
與「分不出來」：要新建或改成的曲目跟譜庫裡已有的一首同名，作曲家、編曲者與區別也都相同，重送不會成功；
以及「版本要有不同的名稱」：曲目有兩個以上版本時，要新建或改的版本沒有名稱或跟另一個同名，重送也不會成功；
以及「這一列還沒有編號」：人直接在工作表上加的列，打開譜庫時編號補不進去，補好之前不能編輯；
與「沒分享給譜庫帳號」：舊譜批次登記選的公演資料夾譜庫帳號看不到（Drive 回找不到），分享之後再試一次；
以及「更新版的泠靈改過」：譜庫目錄的格式比這一版新，寫進去會弄壞，更新之前不寫；「少了工作表或欄」：放回去之前不寫；
與「空間用完了」：Google 雲端硬碟滿了，清出空間之前傳不上去。
每類有自己的標題、怎麼辦與處理按鈕（CATALOG_ERROR_RULES）。Google 的例外由通事（services/google_catalog.py）
轉成 CatalogError；畫面上的提示列與紀錄檔都以 CatalogFailure 記下的同一份內容呈現（log_entry() 是紀錄檔的一筆，
detail_text() 是它的內容）。

使用範例：
    from core.catalog_errors import CatalogError, CatalogErrorKind, CatalogFailure, CATALOG_ERROR_RULES
    raise CatalogError(CatalogErrorKind.NOT_FOUND, "HttpError 404 ...")
    failure = CatalogFailure.from_error(error, action=t("catalog.action.read"))
    rule = CATALOG_ERROR_RULES[failure.kind]
    details = failure.detail_text()
    activity_log.record(failure.log_entry())
"""
import datetime
from dataclasses import dataclass, field
from enum import Enum

from core.locale import t
from core.log_entry import LogEntry, now


class CatalogErrorKind(Enum):
    """譜庫讀寫失敗的類別"""

    OFFLINE = "offline"              # 斷網：連不上 Google
    SIGN_IN = "sign_in"              # 要重新登入 Google：沒登入、權杖過期或被撤銷
    NO_PERMISSION = "no_permission"  # 沒有權限（403）
    NOT_FOUND = "not_found"          # 找不到：試算表或資料夾不存在，或存取被拒（Drive 回 404）
    RATE_LIMITED = "rate_limited"    # 達到用量上限（429 與用量類的 403）
    OTHER = "other"                  # 其他
    GONE = "gone"                    # 已經不在譜庫：要改的紀錄被另一台電腦刪了
    EXISTS = "exists"                # 已經存在（409）：以預先要的 ID 建檔重送時，那個 ID 已經有檔
    INDISTINCT = "indistinct"        # 分不出來：要新建或改成的曲目跟譜庫裡已有的同名，作曲家、編曲者與區別也都相同
    EDITION_NAME = "edition_name"    # 版本要有不同的名稱：曲目有兩個以上版本，新建或改的版本沒有名稱或同名
    UNNUMBERED = "unnumbered"        # 這一列還沒有編號：人在工作表上加的列，編號還沒補進去，不能編輯
    NOT_SHARED = "not_shared"        # 沒分享給譜庫帳號：舊譜批次登記選的公演資料夾，譜庫帳號看不到
    NEWER = "newer"                  # 更新版的泠靈改過的譜庫：格式比這一版新，不寫
    LACKING = "lacking"              # 譜庫目錄少了工作表或欄（core/catalog_columns.py）：不寫，讀到的也不用
    NO_SPACE = "no_space"            # Google 雲端硬碟的空間用完了，傳不上去
    OUTRUN = "outrun"                # 讀與寫之間別台電腦先寫了，什麼都沒寫；重讀再寫（CatalogService._call），一直被搶先才會丟出來


class CatalogRemedy(Enum):
    """提示列上的處理按鈕"""

    RETRY = "retry"                  # 重試
    SIGN_IN = "sign_in"              # 重新登入 Google
    OPEN_SETTINGS = "open_settings"  # 開啟譜庫設定
    RELOAD = "reload"                # 重新讀取（不重送寫入）


@dataclass(frozen=True)
class CatalogErrorRule:
    """一類錯誤的呈現：標題、怎麼辦與處理按鈕"""

    title_key: str
    advice_key: str
    remedy: CatalogRemedy


# 各類錯誤的標題、怎麼辦與處理按鈕（spec #81「錯誤呈現」的六類，加上已經不在譜庫）
CATALOG_ERROR_RULES = {
    CatalogErrorKind.OFFLINE: CatalogErrorRule(
        "catalog.error.offline.title", "catalog.error.offline.advice", CatalogRemedy.RETRY),
    CatalogErrorKind.SIGN_IN: CatalogErrorRule(
        "catalog.error.sign_in.title", "catalog.error.sign_in.advice", CatalogRemedy.SIGN_IN),
    CatalogErrorKind.NO_PERMISSION: CatalogErrorRule(
        "catalog.error.no_permission.title", "catalog.error.no_permission.advice", CatalogRemedy.SIGN_IN),
    CatalogErrorKind.NOT_FOUND: CatalogErrorRule(
        "catalog.error.not_found.title", "catalog.error.not_found.advice", CatalogRemedy.OPEN_SETTINGS),
    CatalogErrorKind.RATE_LIMITED: CatalogErrorRule(
        "catalog.error.rate_limited.title", "catalog.error.rate_limited.advice", CatalogRemedy.RETRY),
    CatalogErrorKind.OTHER: CatalogErrorRule(
        "catalog.error.other.title", "catalog.error.other.advice", CatalogRemedy.RETRY),
    CatalogErrorKind.GONE: CatalogErrorRule(
        "catalog.error.gone.title", "catalog.error.gone.advice", CatalogRemedy.RELOAD),
    # 譜庫服務自己處理（重送時那個 ID 的檔就是上一次建好的），照理不會到畫面上；到了就當成其他
    CatalogErrorKind.EXISTS: CatalogErrorRule(
        "catalog.error.other.title", "catalog.error.other.advice", CatalogRemedy.RETRY),
    # 畫面送出前已先擋下；到了這裡是讀與寫之間別台電腦建了同一首，重送也一樣，所以重新讀取
    CatalogErrorKind.INDISTINCT: CatalogErrorRule(
        "catalog.error.indistinct.title", "catalog.error.indistinct.advice", CatalogRemedy.RELOAD),
    # 畫面送出前已先擋下；到了這裡是讀與寫之間別台電腦替同一首曲目建了版本或改了名稱，所以重新讀取
    CatalogErrorKind.EDITION_NAME: CatalogErrorRule(
        "catalog.error.edition_name.title", "catalog.error.edition_name.advice", CatalogRemedy.RELOAD),
    # 重新讀取時會再補一次編號（CatalogService.open_with）
    CatalogErrorKind.UNNUMBERED: CatalogErrorRule(
        "catalog.error.unnumbered.title", "catalog.error.unnumbered.advice", CatalogRemedy.RELOAD),
    # 舊譜批次登記選的公演資料夾看不到（沒分享給譜庫帳號，或網址填錯）：分享之後再試一次
    CatalogErrorKind.NOT_SHARED: CatalogErrorRule(
        "catalog.error.not_shared.title", "catalog.error.not_shared.advice", CatalogRemedy.RETRY),
    CatalogErrorKind.NEWER: CatalogErrorRule(
        "catalog.error.newer.title", "catalog.error.newer.advice", CatalogRemedy.RELOAD),
    CatalogErrorKind.LACKING: CatalogErrorRule(
        "catalog.error.lacking.title", "catalog.error.lacking.advice", CatalogRemedy.RELOAD),
    CatalogErrorKind.NO_SPACE: CatalogErrorRule(
        "catalog.error.no_space.title", "catalog.error.no_space.advice", CatalogRemedy.RETRY),
    CatalogErrorKind.OUTRUN: CatalogErrorRule(
        "catalog.error.outrun.title", "catalog.error.outrun.advice", CatalogRemedy.RETRY),
}

# 處理按鈕的介面字串
CATALOG_REMEDY_KEYS = {
    CatalogRemedy.RETRY: "catalog.error.retry",
    CatalogRemedy.SIGN_IN: "catalog.error.sign_in",
    CatalogRemedy.OPEN_SETTINGS: "catalog.error.open_settings",
    CatalogRemedy.RELOAD: "catalog.error.reload",
}


class CatalogError(Exception):
    """譜庫讀寫失敗：帶著類別與原始訊息"""

    def __init__(self, kind: CatalogErrorKind, message: str = ""):
        """
        Args:
            kind: 錯誤類別
            message: 原始訊息（Google 回的錯誤或例外內容），放進「詳細資料」與紀錄檔
        """
        super().__init__(message or kind.value)
        self.kind = kind
        self.message = message


def exception_message(error: BaseException) -> str:
    """例外寫進「詳細資料」的原始訊息：例外類別名稱加內容"""
    return f"{type(error).__name__}: {error}"


def as_catalog_error(error: BaseException) -> CatalogError:
    """把例外當成譜庫錯誤：CatalogError 照原樣，其他（程式的錯）歸為其他"""
    if isinstance(error, CatalogError):
        return error
    return CatalogError(CatalogErrorKind.OTHER, exception_message(error))


@dataclass(frozen=True)
class CatalogFailure:
    """一次譜庫讀寫失敗的紀錄：提示列的「詳細資料」與紀錄檔記的是同一份"""

    kind: CatalogErrorKind
    message: str
    action: str
    file_name: str = ""
    time: datetime.datetime = field(default_factory=now)
    piece_title: str = ""
    path: str = ""

    @classmethod
    def from_error(
        cls, error: CatalogError, action: str, file_name: str = "", piece_title: str = "", path: str = "",
    ) -> "CatalogFailure":
        """以譜庫錯誤建立失敗紀錄，時間為現在

        Args:
            error: 譜庫錯誤
            action: 失敗的動作（介面上的名稱，例如「讀取譜庫」）
            file_name: 正在處理的檔名，沒有時為空字串
            piece_title: 正在處理的曲名，沒有時為空字串
            path: 正在處理的本機路徑，沒有時為空字串

        Returns:
            失敗紀錄
        """
        return cls(error.kind, error.message, action, file_name, piece_title=piece_title, path=path)

    def log_entry(self) -> LogEntry:
        """紀錄檔的那一筆：錯誤類別寫這一類的標題"""
        return LogEntry(
            self.action, piece_title=self.piece_title, file_name=self.file_name, path=self.path,
            category=t(CATALOG_ERROR_RULES[self.kind].title_key), message=self.message, time=self.time,
        )

    def detail_text(self) -> str:
        """「詳細資料」的內容，與紀錄檔那一筆相同（格式見 LogEntry.text）"""
        return self.log_entry().text()
