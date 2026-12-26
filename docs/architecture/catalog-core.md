# Catalog Core

譜庫核心是新視窗（規格 #155）讀寫譜庫的唯一入口，沒有畫面：`services/catalog_core.py` 的 `CatalogCore`。每台電腦留一整份譜庫（[ADR 0009](../adr/0009-local-mirror-then-background-sync.md)），改動先寫進這台電腦。目前只存在這台電腦，還不接 Google。

舊畫面不經過它：它們仍以專案檔加 `CatalogService` 直接讀寫 Google（見 [project.md](project.md)）。

## 對外的樣子

| 要做的事 | 入口 |
|---|---|
| 打開 | `CatalogCore(folder, files, locale)`；啟動時由 `main.launch` 建一個，交給主視窗 |
| 讀 | `view`：某一刻的 `CatalogView`（`core/catalog_view.py`），交出來就不會變，改了之後是另一份。`view.pieces` 是清單（連同每首的樂章），`view.piece(id, movement_id)` 是打開的一首或它的一個樂章 |
| 一份譜在這台電腦的哪裡 | `score_path(md5)`；不在這台電腦上時為空字串。只能讀 |
| 改 | 每個操作一個方法，回來時已經寫進這台電腦。做不成就丟出例外，譜庫維持原本的樣子 |
| 知道改了 | `subscribe(listener)`：改了之後呼叫，在做這件事的執行緒；畫面自己轉回主執行緒 |
| 打開時出了什麼事 | `trouble`（`core/catalog_trouble.py` 的 `Trouble`）；`read_only` 時 `view` 是空的，每個改的操作都丟出 `CatalogReadOnly` |
| 上次匯入到一半就關掉或當掉 | `unfinished`：沒有放進來的那一首的曲名，只有那之後第一次打開說得出來 |

`CatalogCore` 可以在背景執行緒呼叫，改動一次一個。畫面不碰檔案、試算表與 Drive，也拿不到內部的列。

## 內容的形狀

`core/catalog_state.py` 的 `CatalogState`：工作表 → 編號 → 欄位鍵 → 文字，就是譜庫目錄裡程式用的工作表（`NUMBERED_SHEETS`），保留列的先後，值全是文字。以 `tables()` 換成工作表的列之後，吃列的規則（`CatalogContent`、`EditionVoices`、`add_editions`、`composer_named` 等）直接能用，不另寫一套；跟 Google 上那份比對時也是同一個形狀。社團設定還不在裡面：它是「鍵、值」兩欄，沒有 `id`，要放進來得另外決定以什麼當編號。

- 編號在這台電腦抽，16 碼十六進位：離線時沒有別台的編號可以對照。直接寫試算表的舊流程抽 8 碼，兩種都認（`core/catalog_numbering.py` 的 `looks_generated`）
- 一份譜是分譜那一列的 `md5`（內容的 MD5，跟 Drive 的 `md5Checksum` 同一種寫法）。換一份譜就是換一個值，譜檔不必搬。有 `md5` 而沒有 `drive_file_id` 的是還沒上傳，不是缺譜；一列有沒有譜只看 `core/catalog_voices.py` 的 `has_file`
- `drive_file_id`、`file_name`、`drive_folder_id` 由上傳填，人的操作不寫。登記 Drive 檔的三欄（檔案 ID、檔名、`md5`）一律以 `core/catalog_register.py` 的 `file_cells` 一起寫

## 改

每個操作是一個 `plan(edits)`：看著現在的內容，把改動放進 `SheetEdits`（`core/catalog_edits.py`），經 `CatalogCore._change` 一次套用、一次寫下、通知一次；改完跟原本一樣時不寫也不通知。`_change` 是唯一會換掉內容的地方。規則寫成吃 `SheetEdits` 的函式放在 `core/`，寫進這台電腦與收進試算表的共用一份。

加一個操作：在 `core/` 寫規則，`CatalogCore` 加一個方法呼叫 `_change`；要放譜檔的先以 `LocalCatalog.keep` 抄進來，再在 plan 裡寫 `md5`；沒做成時把這次新抄的刪掉（`_discard_unused`，譜庫有用到的留著），磁碟滿了也才還寫得進別的改動。

## 這台電腦上的檔

位置見 [data-storage.md](data-storage.md)，讀寫只在 `services/local_catalog.py` 的 `LocalCatalog`：

```
<本機資料目錄>/catalogs/<譜庫>/
  catalog.json             整份內容
  files/<前兩碼>/<md5>.pdf  譜檔，檔名就是內容的 MD5
  incoming/                抄到一半的，與正在匯入哪一首（importing.json）；打開譜庫時清掉
```

- `catalog.json` 整份先寫暫名再換上去（`FileService.write_text_atomic`），磁碟上只會是完整的舊版或新版
- 譜檔寫好就不再改，一樣的內容只放一份；同一份再放進來時順便核對，原本那份壞掉就換成好的。使用者的檔只讀一次：邊抄邊算 MD5，抄進 `incoming/`，再換到正式的位置
- 先放好譜檔，才寫提到它的 `catalog.json`。中途當掉時多出來的只是沒有人提到的譜檔，不影響譜庫；目前不清，要清的話得先確定讀得懂 `catalog.json`，而且只清 `CatalogState.scores` 沒有的
- 更新版的泠靈存的不打開、也不蓋掉，這次 `view` 是空的，也不能改：`format`（`core/catalog_state.py` 的 `FORMAT`）比自己新，或有不認得的鍵、工作表、欄。所以加欄、加鍵不必改 `FORMAT`，原本就有的東西改了意思才加一；加一個鍵時 `CatalogState` 加一欄，`packed`、`unpacked` 都要寫到它；改列的 `with_tables` 會留著其他欄
- 讀不懂的 `catalog.json` 改名成 `catalog-unreadable.json` 留著，從空的開始，寫了新的之前每次打開都說；檔案讀不到時什麼都不動，這次 `view` 是空的，也不能改

## 匯入一首

1. `read_scores(paths)`（`services/import_reader.py`）：資料夾連同每一層子資料夾、與散的 PDF，都當成同一首；問出每份的頁數與打不打得開，數出略過幾個不是 PDF 的（系統自己放的隱藏檔不算）。只讀
2. 從檔名猜（`core/import_guess.py`）：曲名是檔名共同的開頭，沒有才用資料夾名；共同的開頭只切在斷得開、後面看得出樂器的地方。規則與例子在模組 docstring 與 `tests/test_import_guess.py`
3. 交出 `ImportDraft`（`core/import_draft.py`），人在上面改：曲名、作曲、每份檔是總譜、哪個聲部或不要。有編號的照編號排，沒有的照總譜順序，改了名稱跟著重排
   - 檔名看不出聲部的，先拿剩下的字（例如「01」）當名稱並標出來，不擋匯入
   - 打不開的檔放不進去，但看得出是總譜或哪個聲部的留在樂器表上標缺，不會無聲地少一份；看不出來的先當成不要
   - 再放進來的檔以 `add` 併進同一首，改過的都留著；原本打不開的，換成打得開的那份
4. `import_piece(draft.chosen())`：先記下正在匯入哪一首，抄檔，再以 `core/catalog_import.py` 的 `add_import` 新增曲目、版本、總譜與聲部。譜庫已有同名、可能就是同一首的丟出 `PieceExists`

畫面是 `ui/app/import_page.py`（改 `ImportDraft`）與 `ui/app/catalog_page.py`（讀檔、抄檔在背景做，做完打開那一首；改到一半去看別首的留在曲目清單最前面；匯入到一半要關視窗時先問）。譜庫那一頁的三欄各在自己的檔：`piece_list.py`、`voice_list.py`、`score_pane.py`。

看譜那一欄照樂器表選到的那一列：`missing` 的寫缺譜；不缺而 `score_path` 是空字串的寫「這台電腦上還沒有」，之後譜檔放進來、核心通知一次就換成譜；其他的交給 `ScoreView` 打開，打不開時寫原因。同一列、同一個檔再通知一次時留在原本捲到的地方。

## 樂器表的順序與聲部組

`core/score_order.py`：國樂團依總譜是吹管、彈撥、打擊、拉弦、低音，西樂團是木管、銅管、打擊、鍵盤、弦樂；是哪一種看有哪些樂器（`orchestra_of`）。認不得的樂器沒有聲部組，畫面寫「未設定」。舊畫面的 `core/sections.py` 順序不同，認不得的歸「其他」。

## 找曲目與清單的排法

`core/piece_search.py` 的 `PieceSearch(view.pieces)`：`found(打的字, 怎麼排, 只看缺譜的)` 交出要列的每一列（`Found`：曲目，靠樂章找到的連同那個樂章）。只看 `view.pieces`，不碰譜庫核心，所以打字時不會重建檢視；譜庫改了才再建一次。比對與排序的規則在模組 docstring，例子在 `tests/test_piece_search.py`。

- 依筆畫排用 `core/strokes.py` 的 `stroke_key`：筆畫是全字庫的資料（`core/stroke_table.py`，寫明來源與授權），照台灣的寫法，不靠系統，Windows 與 Linux 排出來一樣
- 最近加入照 `view.pieces` 的先後倒過來：沒有另外記加入的時間
- 樂章的編號在試算表上怎麼寫都行，`MovementEntry.number` 一律是「Ⅳ」（`core/movement_names.py`）；找的時候要整個編號相同，打的字也經同一個 `movement_numeral`
- 靠樂章找到的那一列，缺幾份是那個樂章的（`Found.missing`），只看缺譜的也照它；整首的一列是全部樂章加起來

畫面是 `ui/app/piece_list.py`：還沒匯入的排在最前面，打字時也要對得上才列，只看缺譜的時候照列。點一列送出 `PieceKey`（曲目，靠樂章找到的連同樂章），由 `CatalogPage.open_piece` 打開。剛放進來、剛匯入好的那一首被打的字或「缺譜的」擋住時，擋住它的那一個清掉（`PieceList.reveal`）；人已經去看別首時不動。

## 缺幾份

一首缺幾份跟譜庫目錄的曲目總覽是同一份算法（`core/catalog_voices.py` 的 `PlaceParts.lacking`、`lacks_score`）：每個版本、每個樂章，沒有譜的聲部與總譜各算一份，重名的每一列都看，還沒有樂器表的不算。
