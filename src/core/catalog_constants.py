# -*- coding: utf-8 -*-
"""
譜庫常數定義

定義譜庫系統使用的常數、狀態列舉與試算表結構。
"""
import re
from enum import Enum

# 譜檔的內容：MD5，三十二碼小寫的十六進位
MD5 = re.compile(r"[0-9a-f]{32}")
# 換掉、刪掉、切過的留幾天，跟 Google 雲端硬碟的垃圾桶與舊版本一樣
KEPT_DAYS = 30


class PerformanceStatus(str, Enum):
    """演出狀態"""
    PLANNED = "planned"
    REHEARSING = "rehearsing"
    PERFORMED = "performed"
    CANCELLED = "cancelled"


PERFORMANCE_STATUS_LABELS = {
    PerformanceStatus.PLANNED: ("已規劃", "Planned"),
    PerformanceStatus.REHEARSING: ("排練中", "Rehearsing"),
    PerformanceStatus.PERFORMED: ("已演出", "Performed"),
    PerformanceStatus.CANCELLED: ("已取消", "Cancelled"),
}

SHEET_COMPOSERS = "作曲家"
SHEET_PIECES = "曲目"
SHEET_EDITIONS = "版本"
SHEET_MOVEMENTS = "樂章"
SHEET_PARTS = "分譜"
SHEET_PERFORMANCES = "演出紀錄"
# 社團設定：「鍵、值」兩欄，由譜務在試算表上手動填寫；「樂譜」「雜項」資料夾的 ID 由泠靈建立資料夾時寫入
SHEET_CLUB_SETTINGS = "社團設定"
# 時長：每首曲目的整首與每個樂章各一列，記秒數，各版本共用（core/catalog_durations.py）；樂章欄空白就是整首。
# 版本編號是從哪個版本寫的，給舊版泠靈讀
SHEET_DURATIONS = "時長"
# 聲部組對照：（樂團類型、樂器）→ 聲部組，全社團共用；樂團類型寫 OrchestraType 的值
SHEET_SECTIONS = "聲部組對照"
# 編制寫入紀錄：每次寫回譜庫的每一格改動一列，只新增、不修改；來源與欄位寫 WriteSource、SyncField 的值
SHEET_INSTRUMENTATION_LOG = "編制寫入紀錄"
# 存入紀錄：一次存入一個存入編號、每份檔一列，只新增、不修改；動作寫 DepositAction 的值，
# 版本 ID 是 Drive 檔案寫入後與被蓋掉的版本（headRevisionId；沒寫內容時兩者相同）。
# 撤銷存入也是一個新的存入編號、每份撤掉的檔一列：動作寫 RevertAction 的值，reverts 是被撤銷的那次存入編號。
# 存入時先寫「要做」的列（狀態欄見 DEPOSIT_PENDING），做完再寫做了的列
SHEET_DEPOSIT_LOG = "存入紀錄"
# 發譜紀錄：每次發譜一個發譜編號、每個群組一列，只新增、不修改；先寫「開始發譜」，結束後補「發譜結果」。
# 動作寫 core/publish_log.py 的 PublishAction 的值，清單與物件的欄寫 JSON（PublishRecord.cells）
SHEET_PUBLISH_LOG = "發譜紀錄"
# 頁面紀錄：泠靈上次寫進給人看的頁的內容，頁上每一列一列；讀到頁跟它不同就是人改過（core/catalog_page_compare.py）。
# 編號是頁上那一列的編號，內容是 JSON（只記人改得了的欄）。只由泠靈寫，建立時就隱藏
SHEET_PAGE_RECORD = "頁面紀錄"
# 選單：每首曲目的顯示文字，給人看的頁的曲名選單取自它（core/catalog_pages.py）。編號是曲目的編號，讀得出選的是哪一首。
# 只由泠靈寫，跟頁一起建立，建立時就隱藏
SHEET_MENU = "選單"
# 場次：一場演出一列；演出紀錄的每一列（一場裡的一首）以 concert_id 指到它
SHEET_CONCERTS = "場次"
# 這場人數：一場裡一首的一個聲部跟樂譜要求不同的才有一列
SHEET_CONCERT_HEADCOUNTS = "這場人數"
# 外借紀錄：一個版本借出一次一列
SHEET_LOANS = "外借紀錄"
# 樂器對照：一種樂器一列，中英文全名、譜上也會寫成什麼、國樂團與西樂團各歸哪個聲部組
SHEET_INSTRUMENTS = "樂器對照"
# 給人看、也給人改的頁（ADR 0007）；欄與內容在 core/catalog_pages.py，不在 SHEET_HEADERS 裡
SHEET_OVERVIEW = "曲目總覽"
SHEET_PARTS_PAGE = "編制與分譜"
SHEET_PERFORMANCES_PAGE = "演出"
SHEET_LOANS_PAGE = "外借"
SHEET_INSTRUMENTS_PAGE = "樂器"

# 這一列什麼時候、在哪一台電腦改的，每張人會改的工作表最後都有；只由程式填
STAMPS = ("changed_at", "changed_by")
# 人在給人看的頁上改、由泠靈收進的，changed_by 寫這個；其他是那台電腦的代號（services/this_computer.py）
CHANGED_ON_SHEET = "試算表"
_CHANGED = [*STAMPS]
_CHANGED_ZH = {"changed_at": "改動時間", "changed_by": "在哪裡改的"}

# 社團設定的兩欄；中英文的標題列都這樣寫
CLUB_SETTING_KEY, CLUB_SETTING_VALUE = "鍵", "值"

# 新增的欄只加在後面，既有的譜庫打開時補上欄名（services/catalog_writer.py 的 _open_layout）
SHEET_HEADERS = {
    SHEET_COMPOSERS: [
        "id", "name", "name_short", "nationality", "era", "notes", *_CHANGED,
    ],
    SHEET_PIECES: [
        "id", "composer_id", "title", "title_short", "opus",
        "catalog_number", "genre", "instrumentation",
        "duration_minutes", "difficulty_level", "notes",
        "active_edition_id",
        # 編曲者（原創作品空白，可以寫「不詳」）、區別（同名、作曲家與編曲者都相同時的說明）、體裁（組曲、套曲，寫在書名號外面）
        "arranger", "distinction", "form", *_CHANGED,
    ],
    SHEET_EDITIONS: [
        "id", "piece_id", "publisher", "edition_label",
        "catalog_number", "year", "drive_folder_id", "notes",
        # 舊譜批次登記時複製來源的公演子資料夾（再登記同一個資料夾時接著補，不重複登記）、不可外借（是非欄）
        "source_folder_id", "not_for_loan", *_CHANGED,
        # 每個樂章的子資料夾是 Drive 上的哪一個（JSON，core/movement_folders.py）
        "movement_folders",
    ],
    SHEET_MOVEMENTS: [
        "id", "piece_id", "movement_number", "name",
        "tempo_marking", "key_signature", "sort_order", "notes", *_CHANGED,
    ],
    SHEET_PARTS: [
        "id", "edition_id", "movement_id", "instrument_name",
        "sort_order", "status", "drive_file_id", "file_name", "notes",
        # 人數（最少留空＝未填，最多留空＝等於最少）、是否「以上」、是否為總譜列、
        # 這份譜的內容（MD5，跟 Drive 的 md5Checksum 同一種寫法；有它而沒有 drive_file_id 的是還沒上傳，不是缺譜）、
        # 是否為還沒切的合併譜
        "headcount_min", "headcount_max", "headcount_open_ended", "is_score", "md5", "is_combined", *_CHANGED,
    ],
    SHEET_PERFORMANCES: [
        "id", "piece_id", "edition_id", "performance_date",
        "venue", "conductor", "ensemble", "status",
        "program_order", "notes",
        # 哪一場（場次的編號）、哪個樂章（整首的空白）、獨奏、這一場在 HuaXia 的曲目、聲部對到 HuaXia 的哪個聲部（JSON）、
        # 上次發譜時的內容（JSON，比對有沒有更動用）
        "concert_id", "movement_id", "soloist", "huaxia_piece_id", "huaxia_parts", "published", *_CHANGED,
        # 曲目、樂章從譜庫刪掉時叫什麼（還在的空白）：演出是紀錄，刪掉之後照這個寫
        "piece_title", "movement_title",
    ],
    SHEET_CLUB_SETTINGS: [CLUB_SETTING_KEY, CLUB_SETTING_VALUE],
    SHEET_DURATIONS: [
        "id", "edition_id", "movement_id", "seconds",
        # 曲目（舊的列空白，以版本找到曲目）
        "piece_id", *_CHANGED,
    ],
    SHEET_SECTIONS: ["id", "orchestra_type", "instrument", "section"],
    SHEET_INSTRUMENTATION_LOG: [
        "id", "time", "operator", "source", "edition_id", "movement_id", "voice", "field", "old_value", "new_value",
        "group",
        # 群組 ID（同名的群組分得開，群組改名後也認得出；舊的列空白，以群組名稱認）
        "group_id",
    ],
    SHEET_DEPOSIT_LOG: [
        "id", "deposit_id", "time", "operator", "edition_id", "movement_id", "group", "voice", "local_path",
        "drive_file_id", "action", "revision_after", "revision_before",
        # 撤銷存入的列記被撤銷的存入編號
        "reverts",
        # 群組 ID（同名的群組分得開，群組改名後也認得出；舊的列空白，以群組名稱認）
        "group_id",
        # 存入前先寫的「要做」列是 DEPOSIT_PENDING；做完寫的列（與舊的列）空白
        "state",
        # 登記的分譜列（聲部之後改了名稱也認得出；舊的列空白，以處與聲部名稱認）
        "part_id",
    ],
    SHEET_PUBLISH_LOG: [
        "id", "publish_id", "time", "operator", "action", "group_id", "group", "piece_id", "piece_title",
        "new_piece", "parts_created", "parts_updated", "files_uploaded", "scores_added", "scores_removed",
        "files_deleted", "events", "failure", "parts_deleted",
        # 哪一場發的（場次的編號；從專案檔發的空白）
        "concert_id",
    ],
    SHEET_PAGE_RECORD: ["id", "page", "piece_id", "content"],
    SHEET_MENU: ["id", "piece"],
    # 不收回是「這場不收回、不再提醒」；公演行程可以有幾個，以逗號分隔
    SHEET_CONCERTS: ["id", "name", "date", "venue", "keep", "huaxia_folder_id", "huaxia_event_ids", "notes", *_CHANGED],
    SHEET_CONCERT_HEADCOUNTS: [
        "id", "performance_id", "part_id", "headcount_min", "headcount_max", "headcount_open_ended", *_CHANGED,
    ],
    # 版本從譜庫刪掉時曲目、版本叫什麼，是哪一首（還在的空白）
    SHEET_LOANS: ["id", "edition_id", "date", "borrower", "items", "notes", *_CHANGED, "piece_title", "edition_title", "piece_id"],
    SHEET_INSTRUMENTS: [
        "id", "name_zh", "name_en", "aliases", "section_chinese", "section_western", "sort_order", *_CHANGED,
        # 聲部存的那個名稱，改全名也不變（core/instrument_book.py）；空著的欄照內建的
        "stored_name",
    ],
}

# 每一列各有編號、可能有人直接在上面加列的工作表：打開譜庫時替編號留空的列補上（services/catalog_opening.py）。
# 社團設定沒有編號；各種紀錄只由泠靈寫
NUMBERED_SHEETS = (
    SHEET_PIECES, SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PERFORMANCES, SHEET_DURATIONS,
    SHEET_SECTIONS, SHEET_CONCERTS, SHEET_CONCERT_HEADCOUNTS, SHEET_LOANS, SHEET_INSTRUMENTS,
)

# 譜庫核心整份留在這台電腦、跟 Google 上的合在一起的工作表（core/catalog_state.py）。社團設定以鍵當編號，只留 CORE_SETTINGS 的那幾列
CORE_SHEETS = (*NUMBERED_SHEETS, SHEET_CLUB_SETTINGS)

# 登記的檔：Drive 檔案 ID、檔名與內容（MD5），一律一起寫（core/catalog_register.py 的 file_cells）
REGISTER = ("drive_file_id", "file_name", "md5")

# 演出紀錄裡，曲目單的一項（同一套連著演的樂章）共用一個的：每一列都寫（core/concerts.py）
ITEM_COLUMNS = ("conductor", "soloist")

# 刪掉的曲目、樂章與版本那時叫什麼，記在留著的演出與外借上；外借只指著版本，另外記是哪一首（core/score_edits.py）
GONE_TITLES = {SHEET_PERFORMANCES: ("piece_title", "movement_title"), SHEET_LOANS: ("piece_title", "edition_title", "piece_id")}

# 發譜填的：一場、一首在 HuaXia 上的是哪一個，與上次發的是什麼（core/publish_state.py）
ON_HUAXIA = {
    SHEET_PERFORMANCES: ("huaxia_piece_id", "huaxia_parts", "published"), SHEET_CONCERTS: ("huaxia_folder_id", "huaxia_event_ids"),
}

# 泠靈自己填的欄：人的操作不寫，改回去時也不動它；刪掉的曲名跟著刪的那一步，復原時一起清掉。加這種欄時登記在這裡；內容指紋
# （md5）是人放的譜，不算
FILLED_COLUMNS = {
    sheet: (
        *{SHEET_EDITIONS: ("drive_folder_id", "movement_folders"), SHEET_PARTS: REGISTER[:2], SHEET_INSTRUMENTS: ("stored_name",),
          **GONE_TITLES}.get(sheet, ()),
        *ON_HUAXIA.get(sheet, ()), *(column for column in SHEET_HEADERS[sheet] if column in STAMPS),
    ) for sheet in CORE_SHEETS
}

# 頁面紀錄開始記程式用的工作表有哪些欄之前，每張有幾欄；是舊的譜庫的樣子，不隨 SHEET_HEADERS 改。不在這裡的那時還沒有
COLUMNS_BEFORE_LAYOUTS = {
    SHEET_COMPOSERS: 6, SHEET_PIECES: 14, SHEET_EDITIONS: 9, SHEET_MOVEMENTS: 8, SHEET_PARTS: 13, SHEET_PERFORMANCES: 10,
    SHEET_DURATIONS: 5, SHEET_SECTIONS: 4, SHEET_PAGE_RECORD: 4, SHEET_MENU: 2,
}

# 標題列的中文欄名（英文標題列就是 SHEET_HEADERS 的欄位鍵）；程式照欄位位置讀寫，不看標題文字。
# 不在這裡的工作表（社團設定）兩種語言的標題列相同。見 core/catalog_headers.py
SHEET_HEADER_NAMES_ZH = {
    SHEET_COMPOSERS: {
        "id": "編號", "name": "全名", "name_short": "簡稱", "nationality": "國籍", "era": "時期", "notes": "備註",
        **_CHANGED_ZH,
    },
    SHEET_PIECES: {
        "id": "編號", "composer_id": "作曲家編號", "title": "曲名", "title_short": "簡稱", "opus": "作品號",
        "catalog_number": "目錄號", "genre": "曲種", "instrumentation": "編制",
        "duration_minutes": "時長（分鐘）", "difficulty_level": "難度", "notes": "備註",
        "active_edition_id": "使用中的版本編號", "arranger": "編曲者", "distinction": "區別", "form": "體裁",
        **_CHANGED_ZH,
    },
    SHEET_EDITIONS: {
        "id": "編號", "piece_id": "曲目編號", "publisher": "出版社", "edition_label": "版本標籤",
        "catalog_number": "出版目錄號", "year": "年份", "drive_folder_id": "Drive 資料夾 ID", "notes": "備註",
        "source_folder_id": "複製來源資料夾 ID", "not_for_loan": "不可外借", **_CHANGED_ZH,
        "movement_folders": "樂章資料夾 ID",
    },
    SHEET_MOVEMENTS: {
        "id": "編號", "piece_id": "曲目編號", "movement_number": "樂章序號", "name": "樂章名稱",
        "tempo_marking": "速度標記", "key_signature": "調性", "sort_order": "排序", "notes": "備註",
        **_CHANGED_ZH,
    },
    SHEET_PARTS: {
        "id": "編號", "edition_id": "版本編號", "movement_id": "樂章編號", "instrument_name": "聲部",
        "sort_order": "排序", "status": "狀態", "drive_file_id": "Drive 檔案 ID", "file_name": "檔名", "notes": "備註",
        "headcount_min": "最少人數", "headcount_max": "最多人數", "headcount_open_ended": "人數以上",
        "is_score": "總譜", "md5": "內容指紋", "is_combined": "合併譜", **_CHANGED_ZH,
    },
    SHEET_PERFORMANCES: {
        "id": "編號", "piece_id": "曲目編號", "edition_id": "版本編號", "performance_date": "演出日期",
        "venue": "場地", "conductor": "指揮", "ensemble": "演出團體", "status": "狀態",
        "program_order": "節目序", "notes": "備註", "concert_id": "場次編號", "movement_id": "樂章編號", "soloist": "獨奏",
        "huaxia_piece_id": "HuaXia 曲目編號", "huaxia_parts": "HuaXia 聲部配對", "published": "上次發的內容", **_CHANGED_ZH,
        "piece_title": "刪掉的曲名", "movement_title": "刪掉的樂章",
    },
    SHEET_DURATIONS: {
        "id": "編號", "edition_id": "版本編號", "movement_id": "樂章編號", "seconds": "秒數", "piece_id": "曲目編號",
        **_CHANGED_ZH,
    },
    SHEET_SECTIONS: {"id": "編號", "orchestra_type": "樂團類型", "instrument": "樂器", "section": "聲部組"},
    SHEET_INSTRUMENTATION_LOG: {
        "id": "編號", "time": "時間", "operator": "操作者", "source": "來源", "edition_id": "版本編號",
        "movement_id": "樂章編號", "voice": "聲部", "field": "項目", "old_value": "原值", "new_value": "新值",
        "group": "群組", "group_id": "群組編號",
    },
    SHEET_DEPOSIT_LOG: {
        "id": "編號", "deposit_id": "存入編號", "time": "時間", "operator": "操作者", "edition_id": "版本編號",
        "movement_id": "樂章編號", "group": "群組", "voice": "聲部", "local_path": "本機路徑",
        "drive_file_id": "Drive 檔案 ID", "action": "動作", "revision_after": "寫入後的 Drive 版本 ID",
        "revision_before": "寫入前的 Drive 版本 ID", "reverts": "撤銷的存入編號", "group_id": "群組編號",
        "state": "狀態", "part_id": "分譜編號",
    },
    SHEET_PUBLISH_LOG: {
        "id": "編號", "publish_id": "發譜編號", "time": "時間", "operator": "操作者", "action": "動作",
        "group_id": "群組編號", "group": "群組", "piece_id": "HuaXia 曲目編號", "piece_title": "曲名",
        "new_piece": "新建的曲目", "parts_created": "新建的聲部", "parts_updated": "覆寫的聲部",
        "files_uploaded": "上傳的檔案", "scores_added": "登記的樂譜", "scores_removed": "撤掉登記的樂譜",
        "files_deleted": "刪掉的檔案", "events": "掛上的公演", "failure": "失敗原因", "parts_deleted": "刪掉的聲部",
        "concert_id": "場次編號",
    },
    SHEET_PAGE_RECORD: {"id": "編號", "page": "頁", "piece_id": "曲目編號", "content": "內容"},
    SHEET_MENU: {"id": "編號", "piece": "曲目"},
    SHEET_CONCERTS: {
        "id": "編號", "name": "名稱", "date": "日期", "venue": "場地", "keep": "不收回", "huaxia_folder_id": "HuaXia 資料夾編號",
        "huaxia_event_ids": "公演行程編號", "notes": "備註", **_CHANGED_ZH,
    },
    SHEET_CONCERT_HEADCOUNTS: {
        "id": "編號", "performance_id": "演出紀錄編號", "part_id": "分譜編號", "headcount_min": "最少人數", "headcount_max": "最多人數",
        "headcount_open_ended": "人數以上", **_CHANGED_ZH,
    },
    SHEET_LOANS: {
        "id": "編號", "edition_id": "版本編號", "date": "日期", "borrower": "借給誰", "items": "給了什麼", "notes": "備註", **_CHANGED_ZH,
        "piece_title": "刪掉的曲名", "edition_title": "刪掉的版本", "piece_id": "曲目編號",
    },
    SHEET_INSTRUMENTS: {
        "id": "編號", "name_zh": "中文全名", "name_en": "英文全名", "aliases": "譜上也會寫成", "section_chinese": "國樂團聲部組",
        "section_western": "西樂團聲部組", "sort_order": "排序", **_CHANGED_ZH, "stored_name": "聲部存的名稱",
    },
}

# 存入紀錄的狀態欄：動 Drive 之前先寫一列「要做」，做完再另寫一列（只新增、不修改）。
# 只有「要做」、沒有做完那列的檔，是中途停下或登記寫不進去的：撤銷時照 Drive 現況判斷那次做到了沒有
DEPOSIT_PENDING = "pending"

# 是非欄（是否「以上」、是否為總譜列）寫入時的「是」；讀取時這些寫法都算是，其餘（含空白）算否
CATALOG_TRUE = "TRUE"
CATALOG_TRUE_VALUES = frozenset({"TRUE", "1", "Y", "YES", "是"})


class PublishingPlatform(str, Enum):
    """社團用的發譜平台；值是記在偏好設定裡的寫法"""
    HUAXIA = "huaxia"


# 社團設定裡記發譜平台的鍵，以及值的寫法對應的平台（其他寫法都當成沒有）
CLUB_SETTING_PUBLISHING_PLATFORM = "發譜平台"
PUBLISHING_PLATFORM_NAMES = {
    "華夏國樂社": PublishingPlatform.HUAXIA,
}

# 社團設定裡記譜庫根目錄「樂譜」「雜項」兩個資料夾 Drive ID 的鍵：泠靈建立資料夾時寫入，
# 之後換電腦或換人都以這個 ID 認，資料夾被改名或搬移也一樣，不靠名稱
CLUB_SETTING_SCORES_FOLDER = "樂譜資料夾"
CLUB_SETTING_MISC_FOLDER = "雜項資料夾"
# 社團設定裡記譜庫目錄格式的鍵，沒有這一列的是 CATALOG_FORMAT 1。只加欄、加頁不必改；原本就有的東西改了意思時才加一並
# 寫進去，之後舊的泠靈看到比自己新的就不寫（CatalogErrorKind.NEWER）
CLUB_SETTING_FORMAT = "譜庫格式"
CATALOG_FORMAT = 1

# 社團設定裡記檔名格式的鍵（core/club_settings.py）；沒有這一列時是預設的
CLUB_SETTING_FILE_NAMES = "檔名格式"
# 社團設定裡記聲部名稱寫中文或英文的鍵；沒有這一列時跟譜庫目錄的欄位語言
CLUB_SETTING_VOICE_LANGUAGE = "聲部名稱"
# 譜庫核心管的設定：人在泠靈的設定頁改，也可以直接在試算表上改。其他的鍵由 CatalogService 讀寫，核心不碰
CORE_SETTINGS = (CLUB_SETTING_FILE_NAMES, CLUB_SETTING_VOICE_LANGUAGE)

# Drive 的資料夾與 PDF 的 mimeType
DRIVE_FOLDER_MIME = "application/vnd.google-apps.folder"
DRIVE_PDF_MIME = "application/pdf"
# Google 試算表在 Drive 上的 mimeType
DRIVE_SPREADSHEET_MIME = "application/vnd.google-apps.spreadsheet"
# 譜庫目錄在瀏覽器打開的網址（填試算表 ID）
SPREADSHEET_URL = "https://docs.google.com/spreadsheets/d/{}/edit"
# Drive 根資料夾（我的雲端硬碟）的別名：請求裡可以代替它的 ID，回應的 parents 卻是真正的 ID，所以不拿來存或比對
DRIVE_ROOT_ALIAS = "root"

GOOGLE_SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

CLIENT_SECRETS_FILE = "client_secret.json"
