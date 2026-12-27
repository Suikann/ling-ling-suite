# CODING_STANDARDS.md

寫或改 `src/`、`tests/` 的程式碼時照這份做：動手前查「動手前」兩項，改完逐項核對「完成條件」，全部成立才算改完。

## 分層

`src/` 分三層，每件事放哪一層、怎麼跨層以這張表為準：

| 層 | 放什麼 | 界線 |
|----|--------|------|
| `ui/` | 使用者互動與顯示：讀取使用者的意圖，交給 `Project` 的編輯操作或 services，再顯示結果 | 判斷規則（能不能做、算出什麼、怎麼搬）放 `core/` 或 `services/`；檔案存取經過 services |
| `services/` | 碰磁碟與外部 API 的動作：搬移與重新命名、分割、PDF、匯入、專案檔、工作區、Google | 不匯入 `ui/` 與 PySide6；檔案系統操作經過建構時注入的 `FileService` |
| `core/` | 純邏輯與資料：資料模型、命名、偵測、路徑比對、常數、介面字串 | 不匯入 `ui/`、`services/` 與 PySide6（`tests/test_project.py` 驗證 `core.models`），不做檔案 I/O |

- **注入**：services 用到的 `FileService`、其他服務與檔案位置都由建構子傳入，預設值取自 `core/constants.py`。測試傳入替身（例如 `tests/failing_writes.py`）或臨時目錄，全域常數與私有成員維持原樣
- 可以直接呼叫作業系統檔案 API 與 PDF 程式庫的，只有 `services/file_service.py` 本身、PDF 內容的讀寫（`services/pdf_service.py`）與單一實例鎖（`services/instance_lock.py`）

## 常數與資料

- 跨模組共用的常數放 `core/constants.py`，譜庫的放 `core/catalog_constants.py`，以 `from core.constants import X` 匯入；只屬於一個模組（含它對外介面）的常數留在該模組頂端，例如 `core/naming.py` 的 `SCORE_SLOT` 與模組私用、`_` 開頭的常數
- 同一個值只定義一次
- 會增加的清單與對照寫成常數資料，程式從常數讀取，函式裡不另列一份：變數選單、命名與語言轉換都讀 `TEMPLATE_VARIABLES`；重新命名問題（`RenameProblem`）的阻擋與訊息都查 `RENAME_PROBLEM_RULES`

## 介面

新視窗（`src/ui/app/`，規格 #155）的每一頁都照這一節；舊畫面不必改，換上新視窗時一起刪掉。

- **外觀只從一處取**：顏色、對齊線、字級、按鈕種類與尺寸都在 `ui/app/look.py`，亮暗兩組同一套用途名稱；其他檔不寫色碼。數值是維護者看過原型定案的（[`docs/notes/ui-needs.md`](docs/notes/ui-needs.md) 的〈外觀〉），改之前先問
- **元件只用 `ui/app/parts.py`、`ui/app/rows.py` 與 `ui/app/side_list.py` 的**：文字、按鈕、欄位、選單、開關、卡片、標題列、空著時正中間寫為什麼（`EmptyPlace`）、一整頁（`Page`）在 `parts.py`；左邊收得起來的清單那一欄是 `side_list.py` 的 `SideList`；一列一件事的清單是 `rows.py` 的 `DrawnList`，每一列寫什麼、寫在哪裡以 `RowPainter.texts` 列出來，不另外自己畫，版面量測才量得到；每一列有好幾顆按鈕、欄位，而背後隨時會換內容的是 `kept_cards.py` 的 `KeptCards`，只換有變的那幾列；可以在列上直接改、拖動換位置的是 `edited_rows.py` 的 `EditedRows`；改了就存、記得寫的是誰的欄位是 `kept_field.py` 的 `KeptField`，日期用同一個檔的 `DateField`；譜一律用 `score_view.py` 的 `ScoreView` 看，只有切譜與旋轉要一次排很多頁，用 `cut_sheet.py` 的 `CutSheet` 與 `turn_sheet.py` 的 `TurnSheet`；要畫的頁都經 `PageDrawer`，貼上畫面的規則在 `drawn_pages.py`。介面文字給 `phrase("…")`，換語言時元件自己重寫；曲名這類資料給字串。缺的元件加在那裡，不在頁面裡另做一個
- **讀寫譜庫只經 `CatalogCore`**（[`docs/architecture/catalog-core.md`](docs/architecture/catalog-core.md)）：畫面拿 `view` 來畫，改了之後會收到通知再重畫
- **按到的一定要是人看到的那一份**：對譜庫內容做事的按鈕給 `watch`，選單給 `seen`，拖放給 `DropSpot.seen`，背後換過了由它們說一聲、不做（`ui/app/seen.py`）；動作自己不另外核對。清單與每一列以 `key` 認，不記第幾列
- **跟人說話經主視窗**：需要人決定的、沒做成的事用 `set_notice` 放在上方，解決了就收走；做完的事用 `say` 在下方說一句，改得回來的給 `undoable=True`，附「復原」。不另開對話框（系統的選檔視窗除外）

畫面怎麼排：

- 譜是主角：看譜上方只有一排按鈕。加功能先想放進哪裡，不是再加一顆
- 按鈕不描框，用淺一點的底色；欄位是凹下去的底色。不必每樣東西都裝進圓角框
- 每一欄左右各一條對齊線（`PAD`），按鈕、欄位與選到的那列外緣都貼著，框裡的字再內縮（`INSET`）；每一欄的第一排同高（`band`）；上下相疊的按鈕同寬；內容靠左
- 按鈕要有文字，清單上的垃圾桶與看譜右下角的加減號除外；要連續做的動作（例如放大縮小）不放進選單
- 文字與底色的對比至少 4.5:1：新的搭配先加進 `look.TEXT_ON`，測試會量。狀態不只靠顏色，要有字
- 每個能按的東西用鍵盤都按得到；外框只在用鍵盤移動時出現（`ui/app/focus_outline.py` 統一處理，元件不自己畫；`DrawnList` 走到的那一列、`Switch` 的軌道、`ScoreView` 與 `CutSheet` 例外，由元件自己畫）

每一頁要有這兩個測試，中英文各一次（寫法見 `tests/test_app_window.py` 的 `TestLayout`）：`tests/page_layout.py` 的 `layout_problems`（左右邊緣一致、相疊的按鈕同寬、900 到 1400 各寬度沒有截字與重疊）與 `out_of_keyboard_reach`（鍵盤到不了的）都是空的。版面會另外把字拉寬到 115% 再量一次（問題後面寫「（寬字型）」），剛好塞滿的一排在別台電腦會截字：放不下時先讓欄位縮、按鈕只留字（`PushButton.show_icon`）或換到下一排，用詞不要短到看不懂。剛拉到一個寬度的那一刻也量（問題前面寫「剛拉到時」）：照寬度換了排法，就以 `layout().activate()` 馬上排好；換排只換位置，不換上層元件。

## 格式與 docstring

- 換行用 LF（repo 沒有 .gitattributes 代為轉換）
- 函式與方法內，敘述之間最多空一行
- docstring 一律用繁體中文，格式照下例（方法與函式用 Google Style）：

```python
# -*- coding: utf-8 -*-
"""
模組標題

詳細描述（可選）。

使用範例：
    from xxx import xxx
    result = xxx.method()
"""


class ClassName:
    """類別簡短描述"""

    def method_name(self, param1: str, param2: int) -> Dict:
        """簡短描述

        Args:
            param1: 參數描述
            param2: 參數描述

        Returns:
            返回值描述
        """
```

- 複雜的方法與函式寫 `Args:`、`Returns:` 區塊；簡單的（例如 getter、setter）寫單行
- 模組 docstring 是該檔用途的唯一說明（`docs/architecture/modules.md` 不逐檔列出）

## 動手前

1. 找已有的入口：先看 [`docs/architecture/modules.md`](docs/architecture/modules.md) 的唯一入口，再以要做的事的關鍵字 `grep -rn` `src/core/`、`src/services/` 與 `core/constants.py`；已有的就沿用
2. 依「分層」表決定新程式碼放哪一層

## 完成條件

1. **測試**：`python -m pytest tests/ -v` 全數通過；新增或改變的行為有測試釘住
2. **分層**：以下三條指令都沒有輸出：
   - `grep -rln PySide6 src/core src/services`
   - `grep -rnE "^\s*(from|import) (ui|services)\b" src/core`
   - `grep -rnE "^\s*(from|import) ui\b" src/services`

   而且 `git diff HEAD -- src` 新增的行裡，直接碰檔案系統的呼叫（`open(`、`os.remove`、`os.rename`、`os.replace`、`os.makedirs`、`os.path.isfile`、`os.path.isdir`、`shutil.`）只落在「分層」列出的三個檔；`ui/` 新增的程式碼只讀取畫面、呼叫編輯操作或 services、顯示結果
3. **常數**：新常數照「常數與資料」放置；`grep -rnE "^_?<名稱>\s*=" src` 只有一筆定義
4. **唯一入口**：新程式碼經過 `modules.md` 列的唯一入口；以新函式的關鍵呼叫 `grep -rn` `src/`，沒有另一處做同一件事
5. **介面字串**：新的 `t("…")` 鍵在 `core/locale.py` 的 zh_TW 與 en 都有。`tests/test_locale.py` 只掃得到字面值的鍵，以 f-string 或變數組出的鍵要自己對照
6. **Docstring**：新增或改動的模組、類別、方法與函式都有照上方格式的 docstring；首行一句話說得完它做的事（說不完就拆）；模組的職責改了，模組 docstring 跟著改
7. **文件**：改了 `docs/architecture/*.md` 描述的行為，在同一個 commit 更新那份文件（哪份文件管哪些程式碼，見 `CLAUDE.md` 的 Reference docs）；新增或搬動唯一入口時更新 `modules.md`；用詞照 `GLOSSARY.md`
8. **換行**：`git diff HEAD --name-only | xargs grep -l $'\r'` 沒有輸出
