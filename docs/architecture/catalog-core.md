# Catalog Core

譜庫核心是新視窗（規格 #155）讀寫譜庫的唯一入口，沒有畫面：`services/catalog_core.py` 的 `CatalogCore`。每台電腦留一整份譜庫（[ADR 0009](../adr/0009-local-mirror-then-background-sync.md)），改動先寫進這台電腦，再在背後送到 Google；Google 上的譜庫整份讀進來、把譜抄下來。

舊畫面不經過它：它們仍以專案檔加 `CatalogService` 直接讀寫 Google（見 [project.md](project.md)）。

## 哪個檔管什麼

規則是 `core/` 的純函式，吃內容、交出另一份；`services/` 決定什麼時候做、寫下與送出。

| 檔 | 管什麼 | 拿哪個鎖 | 在哪條執行緒 |
|---|---|---|---|
| `services/catalog_core.py` | 內容、base 與檢視；換內容、寫下、通知 | 自己的 `_lock` | 改的人那一條，與背後的每一條 |
| `services/google_link.py` | 第幾輪、停下來與再試、接好的服務 | 連線的 `lock` | 哪一條都行 |
| `services/catalog_mirror.py` | 讀譜庫目錄、抄譜 | 連線的 `lock` | 讀在 `Lane.CATALOG`，抄在 `Lane.SCORES` |
| `services/catalog_sending.py` | 把改動寫進譜庫目錄 | 連線的 `lock` | `Lane.CATALOG` |
| `services/catalog_uploads.py` | 建資料夾、把譜傳到 Drive | 連線的 `lock` | `Lane.SCORES` |
| `services/catalog_trash.py` | 刪掉的進 Drive 垃圾桶、拿回來的從垃圾桶拿回來 | 連線的 `lock` | `Lane.SCORES` |
| `services/score_queue.py` | 抄譜、傳譜與垃圾桶共用的一份一份做 | 連線的 `lock` | `Lane.SCORES` |
| `services/score_actions.py` | `CatalogCore` 的換譜、刪除與找回 | 核心的 `_lock` | 改的人那一條；向 Google 要以前的譜在 `Lane.SCORES` |
| `services/local_catalog.py` | 這台電腦上的檔 | 沒有：`catalog.json` 只在拿著核心的 `_lock` 時寫，譜檔先寫暫名再換上去 | 呼叫的那一條 |
| `services/catalog_writer.py` | 一個請求寫進試算表，帶寫入記號 | `_WRITING`：整個程式一次只有一個寫入，舊視窗的也算；別台的由寫入記號擋 | `Lane.CATALOG` |
| `core/catalog_reconcile.py`、`catalog_merge.py`、`catalog_trees.py`、`catalog_conflicts.py`、`catalog_lost.py`、`catalog_answers.py` | 跟 Google 上的合在一起、要人選的、選好之後 | 沒有，由核心拿著 `_lock` 時呼叫 | 同左 |
| `core/catalog_taken.py`、`catalog_elsewhere.py`、`catalog_words.py` | 收進了什麼；「別處改的」要列哪幾項、怎麼寫 | 同上 | 同左 |
| `core/catalog_unsent.py` | 要寫哪幾格、寫進去之後、還有幾處 | 同上 | 同上 |
| `core/catalog_unsent_scores.py`、`catalog_drive_names.py` | 要傳哪幾份、怎麼放、傳到哪裡了；放在哪裡、叫什麼 | 同上 | 同上 |
| `core/catalog_undo.py`、`catalog_steps.py` | 復原與重做：比出一步、改回去；一步存成什麼樣子 | 同上 | 改的人那一條 |
| `core/score_edits.py` | 換譜、對調、刪譜、刪曲目與版本與樂章的規則 | 由核心拿著 `_lock` 時呼叫 | 改的人那一條 |
| `core/catalog_take_back.py`、`catalog_thrown.py` | 換掉與刪掉的：記下哪幾件、列出來、拿回來；一件存成什麼樣子 | 同上 | 同上，與背後讀進來時 |
| `core/catalog_drive_bin.py` | 哪幾個 Drive 檔該在垃圾桶裡、哪幾個要拿回來 | 同上 | 同上 |
| `core/catalog_owners.py` | 一列屬於哪一列、用到哪一列；上面幾個都照它 | 不必 | 哪一條都行 |
| `services/cut_desk.py` | 切譜的工作檯（`CatalogCore.cuts`）：從哪一份切、切到一半的切法、切出檔案 | 切到一半的由自己的 `_lock` 管，其他的讀核心現在的內容 | 主執行緒；收下時在背景那一條 |
| `core/catalog_cuts.py`、`cutting.py` | 切譜：收下時改哪幾列、切過的留多久；切法與名稱怎麼往下帶 | 收下時由核心拿著 `_lock` 呼叫 | 改的人那一條 |
| `core/voice_edits.py`、`shared_sections.py`、`score_order.py`、`preset_sheets.py` | 改樂器表的規則、聲部組、總譜的先後、預設的編制 | 由核心拿著 `_lock` 時呼叫 | 改的人那一條 |

`Lane.CATALOG` 一次一件，所以讀與送不會同時；`Lane.SCORES` 一次三件，抄與傳混著排。

`status` 由 `CatalogCore._google_status` 每次現合：先看讀與抄的那一邊（離線、讀取中、讀不到這幾種直接是它），其他時候依序是有傳不上去的（`INCOMPLETE`）、還在送（`UPLOADING`）、還在抄（`DOWNLOADING`）或有抄不下來的（`INCOMPLETE`）、送不出去或譜庫目錄有問題（`NOT_UPDATED`）、只剩要人選的（`UNDECIDED`），都沒有才是 `COMPLETE`。沒登入、登入過期與沒選譜庫由 `Catalogs.status` 蓋上去。

## 對外的樣子

| 要做的事 | 入口 |
|---|---|
| 用的是哪一個、登入、換一個、開新的 | `services/catalogs.py` 的 `Catalogs`；啟動時由 `main.launch` 建一個，交給主視窗。`core` 是現在用的那一個，換了之後是另一個 |
| 打開 | `CatalogCore(folder, files, locale, remote, device, now)`，由 `Catalogs` 建；`remote` 是 Google 那一邊，只在這台電腦的沒有；`device` 是這台電腦的代號（`services/this_computer.py`），改過的列記著 |
| 從 Google 讀進來 | `start()`；之後看別處有沒有改用 `look()`。做到哪裡是 `status`（`core/catalog_status.py`），變了以 `subscribe_status` 通知，在讓它變的那一條執行緒（改的人的、背後的），畫面自己轉回主執行緒。`fetch_first(piece_id)` 讓那一首的譜先抄 |
| 看別處有沒有改 | `watch()` 之後閒置時每分鐘看一次，切回視窗時 `look_if_due()` |
| 別處改的 | `elsewhere`（`core/catalog_elsewhere.py`）：要人選的、看不懂的、收進來的；`choose`、`retype`、`put_back`、`mark_seen` |
| 送到 Google | 不必做什麼，改了之後自己送；還有幾處是 `status.unsent`。要關閉、不等停手時用 `send_now()` |
| 讀 | `view`：某一刻的 `CatalogView`（`core/catalog_view.py`），交出來就不會變，改了之後是另一份。`view.pieces` 是清單（連同每首的樂章），`view.piece(id, movement_id)` 是打開的一首或它的一個樂章 |
| 一份譜在這台電腦的哪裡 | `score_path(md5)`；不在這台電腦上時為空字串。只能讀 |
| 改 | 每個操作一個方法，回來時已經寫進這台電腦。做不成就丟出例外，譜庫維持原本的樣子 |
| 復原與重做 | `undo()`、`redo()`，`can_undo`、`can_redo` 說有沒有；回傳改在哪裡（`Spot`）、有幾處別台電腦改過沒有動。一次做好幾件算一步：`with core.one_step():` |
| 找回換掉與刪掉的 | `thrown` 是 30 天內的全部，`old_scores(part_id)` 是一個聲部以前的譜；先以 `bring_scores` 讓內容都在這台電腦上，再 `take_back(mark)` |
| 知道改了 | `subscribe(listener)`：改了之後呼叫，在做這件事的執行緒；畫面自己轉回主執行緒 |
| 打開時出了什麼事 | `trouble`（`core/catalog_trouble.py` 的 `Trouble`）；`read_only` 時 `view` 是空的，每個改的操作都丟出 `CatalogReadOnly` |
| 上次匯入到一半就關掉或當掉 | `unfinished`：沒有放進來的那一首的曲名，只有那之後第一次打開說得出來 |

`CatalogCore` 可以在背景執行緒呼叫，改動一次一個。畫面不碰檔案、試算表與 Drive，也拿不到內部的列。

## 內容的形狀

`core/catalog_state.py` 的 `CatalogState`：工作表 → 編號 → 欄位鍵 → 文字，就是譜庫目錄裡程式用的工作表（`NUMBERED_SHEETS`），保留列的先後，值全是文字。以 `tables()` 換成工作表的列之後，吃列的規則（`CatalogContent`、`EditionVoices`、`add_editions`、`composer_named` 等）直接能用，不另寫一套；跟 Google 上那份比對時也是同一個形狀。社團設定還不在裡面：它是「鍵、值」兩欄，沒有 `id`，要放進來得另外決定以什麼當編號。

- `name` 是 Google 上的譜庫叫什麼，沒網路時設定頁也寫得出來；`base` 是上次同步時的樣子存在哪個檔；`steps`、`undone` 是復原與重做；`thrown` 與 `drive_bin` 見換掉與刪掉的；`uploads`、`folders`、`known_on_drive`、`sent` 見下面的送到 Google，`conflicts`、`tabs` 見兩邊改的合在一起，`taken`、`seen` 見別處改的
- 編號在這台電腦抽，16 碼十六進位：離線時沒有別台的編號可以對照。直接寫試算表的舊流程抽 8 碼，兩種都認（`core/catalog_numbering.py` 的 `looks_generated`）
- 一份譜是分譜那一列的 `md5`（內容的 MD5，跟 Drive 的 `md5Checksum` 同一種寫法）。換一份譜就是換一個值，譜檔不必搬。有 `md5` 而沒有 `drive_file_id` 的是還沒上傳，不是缺譜；一列有沒有譜只看 `core/catalog_voices.py` 的 `has_file`
- `drive_file_id`、`file_name`、`drive_folder_id` 由上傳填（`CatalogCore._fill`，不通知、不算人改的），人的操作不寫，復原時也不改回去；這種欄都列在 `core/catalog_constants.py` 的 `FILLED_COLUMNS`，加一欄要登記在那裡。`changed_at`、`changed_by` 由 `_change` 填：這一列什麼時候（帶時區）、在哪一台改的。登記 Drive 檔的三欄（`REGISTER`：檔案 ID、檔名、`md5`）在這裡分兩次寫：人放譜時寫 `md5`，傳好了才補上另外兩欄；直接寫試算表的舊流程一律以 `core/catalog_register.py` 的 `file_cells` 一起寫

## 改

每個操作是一個 `plan(edits)`：看著現在的內容，把改動放進 `SheetEdits`（`core/catalog_edits.py`），經 `CatalogCore._change` 一次套用、一次寫下、通知一次；改完跟原本一樣時不寫也不通知。大的譜庫改一格也不頓（三百首、每首二十五個聲部不到 50 毫秒，`tests/test_catalog_speed.py`）：沒有改到的列沿用原本的物件，`CatalogView` 沿用沒動到的曲目、`Writer` 沿用沒動到的列寫好的文字，都以「是不是同一個物件」認，所以換內容時不要把沒改的列另外抄一份。

會換掉內容的只有五處：`_change`（與它的內裡 `_apply`：直接交出改好的列，拿回來用它）、復原與重做的 `_travel`、泠靈自己填的 `_fill`、跟 Google 上的合好之後（與抄到新的內容時）的 `_keep_read`，與只記名稱的 `call_it`。前三處換了之後都經 `_look_over`，要抄的、要傳的、還有幾處沒送才跟得上。規則寫成吃 `SheetEdits` 的函式放在 `core/`，寫進這台電腦與收進試算表的共用一份。

加一個操作：在 `core/` 寫規則，`CatalogCore` 加一個方法呼叫 `_change`，以 `spot` 說改在哪裡，在 `tests/test_catalog_undo.py` 的 `CHANGES` 加一行；要放譜檔的先以 `LocalCatalog.keep` 抄進來，再在 plan 裡寫 `md5`；沒做成時把這次新抄的刪掉（`_discard_unused`，譜庫有用到的留著），磁碟滿了也才還寫得進別的改動。

## 復原與重做

譜庫與演出共用一串，存在 `catalog.json`，留最近 200 步（`STEPS_KEPT`），關掉再開還在。操作不必寫反過來怎麼做：

- `_change` 自己比出這次改了哪幾列、哪幾欄，前後各是什麼，記成一步（`core/catalog_undo.py` 的 `step_between`，形狀在 `core/catalog_steps.py`）。沒有改到東西就沒有這一步，所以拿起來又放回原處不算
- 只記操作改的：`_fill` 填的（檔案 ID、檔名、資料夾）與什麼時候、在哪裡改的不是一步。動到順序時，那一處每一列當時排在哪裡也記著
- 改回去（`reverted`）用跟收進別處改動同一套三方比對：這一步改完的樣子當 base、改之前的當這台電腦的、現在的當 Google 的。之後被別台電腦改過的那一格不動，算在 `skipped`；別台加的列、排的順序留著
- 復原掉的再比成一步放進 `undone`，記的是當下真的改掉的值，連同那時已經有的 Drive 檔 ID，重做時譜不必再傳。又改了別的，`undone` 就清掉；一次做好幾件、做完等於沒有改的（加了又刪）放回去
- 一次做好幾件（`one_step`）的那一步排在它開始的地方，別的執行緒這段時間改的各是一步、排在後面；還在做的時候復原不到它（`is_in_step`），不會只拿掉一半。以 `Step.mark` 認，只在記憶體
- 新增的列別台電腦已經用到（例如匯入的一首，別台填了人數）時，整首留著，不會只剩一半；拿回來的列主人已經不在了就不拿回來，用到的（曲目的作曲家）不在了就空著，都算在 `skipped`
- 復原也是一次改動：一樣寫下、通知、送到 Google
- 一步用到的譜檔算譜庫有用到（`CatalogState.scores`），刪掉聲部之後復原才拿得回譜

加欄或加工作表不必管復原；一列屬於另一張工作表的哪一列、用到哪一列，要登記在 `core/catalog_owners.py`（有測試會查）。`Spot` 要多記一種地方（哪一場、哪一首）時加一欄。

## 換掉與刪掉的，留 30 天

操作不必自己記：`_apply` 與 `_keep_read` 比出改了什麼之後，`core/catalog_take_back.py` 的 `with_new` 認出換掉、刪掉了哪幾件，記進 `CatalogState.thrown`。所以別台電腦刪掉、換掉的也有，30 天從這台電腦看到它不見的那天算。

- 一件是一列與它底下的：刪整首是一件，不是每個聲部一件。聲部還在、譜不在譜庫裡了的是一份譜；對調、搬到別處的還在譜庫裡，不算
- 記的是那一次的 `Step`，拿回來（`brought_back`）就是把它改回去，跟復原同一套規則：回到原本的樂章、聲部與順序，之後別的改動留著。一份譜放回那個聲部，現在有別的譜時只換內容，連結不變
- 又在譜庫裡的不列出來（`thrown_entries`），所以復原不必動它，重做之後又看得到；主人不在的也不列，先拿回那一首才看得到它的聲部
- 復原掉的匯入、放上的譜不算刪掉，沒有記
- 內容不在這台電腦上時（別台換的、還沒抄下來就刪掉的），`bring_scores` 向 Drive 要：垃圾桶裡的檔，或還在的檔的舊版本。都沒有的交給 `take_back` 的 `lost`，那幾個聲部回來時是缺譜
- 譜還在華夏上（演出那一列有 `huaxia_piece_id`）的曲目、版本、樂章不能刪，丟出 `OnHuaXia`。演出與外借留著，刪的時候把曲名寫進那一列的 `piece_title`、`movement_title`，給人看的頁之後照它寫；拿回來時跟著清掉

### Drive 的垃圾桶

人改了之後，不再登記的檔與版本的資料夾記進 `drive_bin`（`with_own_change`），在背後由 `DriveTrash` 一個一個看。該丟還是該拿回來不另外記，看它現在有沒有人登記，所以刪掉馬上復原、丟到一半又拿回來，最後都照譜庫的樣子。

- 在哪一台刪的由那一台丟，試算表上也刪掉了才丟，要人選的還沒選也不丟。別台剛登記、這台還沒看過就寫過去蓋掉的，也由寫的這一台丟（`with_overwritten`，寫之前就記下，知道寫進去了才丟）。別台刪掉、只有這台電腦傳過而試算表還不知道的檔由這台丟
- 動之前先看它現在怎樣，因為別台電腦、別的瀏覽器也會動垃圾桶：要丟的已經不在就算丟好；要拿回來的已經清掉時，這台電腦有內容就另外傳一個檔（連結會變），沒有的那個聲部是缺譜
- 版本的資料夾等裡面的譜都丟了、是空的才丟。人在裡面放了別的檔就留著
- 別台放回來的那一列不知道是哪個檔時，記得的那一台（`uploads` 裡刪掉的分譜，與 `thrown`）接回去，連結不變
- 正在傳的檔傳完才丟；還沒看過在不在垃圾桶裡的（`unseen_files`）看過才傳
- 丟過之後別台又登記了的（別台拿回來時，這台晚一步才丟）由這台拿回來
- 不再登記的檔裡是什麼內容，以那個檔記在 `known_on_drive`：試算表還登記著時讀得到它，拿回來時也要認得出是不是別處換過
- 沒有權限丟的（檔案是別人的）不再試，也不算沒傳完

## 這台電腦上的檔

位置見 [data-storage.md](data-storage.md)，讀寫只在 `services/local_catalog.py` 的 `LocalCatalog`：

```
<本機資料目錄>/catalogs/<譜庫>/
  catalog.json             整份內容
  base-<n>.json            上次同步時的樣子；沒接 Google 的沒有
  cutting.json             切到一半、還沒收下的切法
  files/<前兩碼>/<md5>.pdf  譜檔，檔名就是內容的 MD5
  incoming/                抄到一半的，與正在匯入哪一首（importing.json）；打開譜庫時清掉
```

- `catalog.json` 整份先寫暫名再換上去（`FileService.write_text_atomic`），磁碟上只會是完整的舊版或新版
- 譜檔寫好就不再改，一樣的內容只放一份；同一份再放進來時順便核對，原本那份壞掉就換成好的。使用者的檔只讀一次：邊抄邊算 MD5，抄進 `incoming/`，再換到正式的位置
- 先放好譜檔與新的 `base-<n>.json`，才寫提到它的 `catalog.json`，最後才刪舊的 base。中途當掉時多出來的只是沒有人提到的譜檔，打開譜庫時清掉
- 清譜檔（`CatalogCore._clean_up`，打開時與之後每天一次）：先拿掉滿 30 天的，寫下，再刪沒有任何地方提到的。提到的從整份 `catalog.json` 與 base 的文字裡找（`mentioned_scores`），不列舉是哪幾欄，之後多存一種東西也不會漏掉。讀不懂 `catalog.json`、還留著以前讀不懂的那一份、base 讀不出來、寫不進去、有譜正在抄進來時，一個都不清。`CatalogState` 加一欄時，在 `tests/test_catalog_cleaning.py` 說它提不提得到譜檔
- 更新版的泠靈存的不打開、也不蓋掉，這次 `view` 是空的，也不能改：`format`（`core/catalog_state.py` 的 `FORMAT`）比自己新，或有不認得的鍵、工作表、欄。所以加欄、加鍵不必改 `FORMAT`，原本就有的東西改了意思才加一；加一個鍵時 `CatalogState` 加一欄，`packed`、`unpacked` 都要寫到它；改列的 `with_tables` 會留著其他欄
- 讀不懂的 `catalog.json` 改名成 `catalog-unreadable.json` 留著，從空的開始，寫了新的之前每次打開都說；檔案讀不到時什麼都不動，這次 `view` 是空的，也不能改

## 接 Google 上的譜庫

### 讀與抄

`services/catalog_mirror.py` 的 `CatalogMirror`，只由核心使用：

1. 讀譜庫目錄：`CatalogService.read_whole` 先核對標題列（見下面的少了工作表或欄），打開（整理、收進人改的、補上缺的欄與頁，見 [project.md](project.md) 的後來加的欄與頁）、讀出全部的列，並列出 Drive 上每份登記的檔現在的 MD5。請求數不隨曲目數增加
2. 核心把它跟這台電腦的合在一起（見下面），曲目這時就看得到
3. 在背後一份一份抄譜，同時三份；點到的那首排在最前面。抄下來先核對 MD5 才放好，所以中途斷線、關掉或當掉都只要抄剩下的

一份譜的內容以 Drive 的 `md5Checksum` 為準，不看分譜工作表的 `md5`：舊版泠靈換檔時不改那一欄，人也可能直接在 Drive 換掉檔案。讀目錄之後才換的，抄的時候認出來，照新的放。

| 沒做成 | 怎麼辦 |
|---|---|
| 連不上 Google | 全部停下來，過 3、10、30 秒（之後都是 30）再試，連上就接著做 |
| 要重新登入 | 全部停下來，登入之後由 `start` 接著做 |
| 達到用量上限 | 譜庫服務自己等著再試過了還不行，停一輪再接著做，不算出錯 |
| Google 沒有照平常回應、抄下來不一樣 | 先抄別的，一共試三次，還是不行就列進 `status.lacking` |
| 已經不在 Google 上、看不到 | 直接列進 `status.lacking` |
| 寫不進這台電腦 | 全部停下來（`FULL`），跟連不上一樣再試；手上抄好的那一份留著，寫得進去了才抄下一份 |
| 更新版的泠靈改過的譜庫 | 不讀也不寫，`status.why` 是 `NEWER` |
| 少了工作表或欄 | 不寫也不合併，`status.why` 是 `LACKING`，`status.troubles` 說是哪一張表、哪一欄 |
| 讀得到、寫不進去，或給人看的一頁停了 | 讀到的照用，過一會兒再試；譜都抄完之後是 `NOT_UPDATED`，`status.troubles` 說原因 |

送出與上傳碰到連不上、要登入、達到用量上限、寫不進這台電腦時也一樣停下來再試。沒做成的寫進紀錄檔，一直停在同一個原因時只寫第一次。

- `start` 從頭來過：狀態回到讀取中，列出來的那幾份再試一次。打開、重新登入、人按了「再試一次」時用
- `look` 只看別處有沒有改：問 Drive 一次譜庫目錄什麼時候改過，跟上次讀的時候不同才重讀；狀態不變，抄不下來的不重試；看到一半斷線的，跟別的一樣過一會兒再看，看完之前狀態是離線。`watch` 之後閒置（沒有讀也沒有送）每 `LOOK_SECONDS`（60）秒看一次，切回視窗時用 `look_if_due`：`LOOK_GAP_SECONDS`（10）秒內看過、送過的不再看；連不上又連上時也看一次
- 自己寫的不算別處改的：送完、讀完各再問一次修改時間記下來（`note_sent`），所以送完之後不會整份重讀。讀與寫之間人在網頁上打的，那個時間看不出來，所以最後一次寫過之後 `SURE_SECONDS`（十分鐘）整份再讀一次

還沒讀到過這個譜庫時 `status.never_read` 是 True：畫面不能說譜庫是空的，也不能說譜都在這台電腦上。

### 送到 Google

這台電腦改了就送，兩件事各走各的，試算表不等檔案傳完：

**譜庫目錄**：`services/catalog_sending.py` 的 `CatalogSending`。停手 3 秒送一次，一直改的話從第一個還沒送的算起最多 10 秒；一次讀 2 次、寫 1 次（`CatalogService.send`）：讀出現在的、收進人在頁上改的，核心一格一格比出要寫哪幾格（`_next_step`，規則在 `core/catalog_unsent.py`），寫好之後收下結果（`_sent`）。

- 兩邊改到同一格的不寫，`status.to_choose` 說有幾處；等人選的時候不會一直送
- 送出去之前先記下要寫什麼、刪哪幾列（`sent`）：回應沒收到、關掉或當掉之後，下次讀到 Google 上已經是那個值、那一列已經不在，就認得出是自己寫的，不當成別人改的。那一列最後是別台寫的不算：兩台可能都把同一首拿回來。被別台插隊、同一次裡重來的（`is_again`），前一次一定沒有寫進去，也不算。還有 `sent` 時算沒送完：人已經改回原樣的，Google 上可能是改回去之前的
- 兩台同時替同一種樂器選聲部組，加的是樂器對照的同一列（編號由名稱算）：後送的只補自己那幾欄。沒收到回應時，補的那幾欄認得出是自己寫的，別台填的照新的收；那時已經復原了的（正在送的時候復原也一樣），下次把那幾欄清掉（`taken_back`），別台填的留著
- 每一次寫入都照讀到的列號寫，所以帶著**寫入記號**（下一節）：讀與寫之間別台寫過，整個請求不生效，馬上重讀再寫；一直被搶先時隔 1、2、4、8 秒再試，還不行才算這次沒送成
- 程式用的工作表刪掉的列只清空，不刪列（`CatalogBatch.clear`）：舊版泠靈與舊視窗不帶記號，它們讀到的列號才還是對的。讀的時候略過空白列；空白列留在原位，不搬新的列進去（兩台可能挑到同一列），也不整理掉。試算表的上限是一千萬格，分譜一列十七格，刪過一萬份譜也只多出十七萬格
- 送的時候人又改的留著，下次再送；那一格 Google 上同時也改過的，算兩邊改到同一格
- 目錄這一輪讀過了才送。只能看的帳號送一次就停，等人按「再試一次」

**譜檔**：`services/catalog_uploads.py` 的 `ScoreUploads`，同時三份，跟抄譜同一條。放哪裡、叫什麼在 `core/catalog_drive_names.py`（ADR 0006），要傳什麼、傳到哪裡了在 `core/catalog_unsent_scores.py`：一首一個資料夾（`CatalogService.place_edition`，跟新建版本同一個規則），有樂章的一個樂章一個子資料夾，檔名是「序號-曲名-聲部」，缺譜的序號照佔。

- 要傳哪幾份記在 `uploads`：分譜 → 要放在哪個 Drive 檔。人放了新的內容時由 `_change` 記下，內容到了 Drive、登記好才拿掉。別台電腦還沒傳上來的看起來也是「有內容、沒有 Drive 檔」，沒有這份紀錄會各傳一份
- 先跟 Drive 要好 ID、記進 `uploads` 與 `folders`，才建版本的資料夾與傳檔；以同一個 ID 再傳一次時 Drive 回已經存在，不會多出一份。樂章子資料夾的 ID 只在記憶體：建之前先看版本的資料夾裡有沒有同名的，有就用它。刪掉的分譜，不管是這台還是別台刪的，原本的檔記在 `uploads` 裡：放回來的那一列還不知道是哪個檔時接得上，不放回來時也說得出留在 Drive 上的是哪一個
- 放進去之前先看版本的資料夾在不在：在垃圾桶裡的拿回來（`CatalogService.revive`，上層的資料夾被丟掉時拿回那一個），不然放進去的 30 天後跟著清掉；刪掉了、拿不回來的重建一個
- 登記過的檔換內容是同一個檔的新版本，連結不變。先傳到 Drive、再寫進試算表，所以試算表上的內容指紋在 Drive 上一定找得到；還沒傳好之前那一格先不寫（`held_parts`）
- 登記的檔裡可能是哪些內容記在 `known_on_drive`：換之前的與這台電腦放過的，試算表也寫好了才拿掉。回應沒收到又換了一次、聲部刪掉了，都認得出 Drive 上的不是別處換的；裡面有別的內容時一定要傳，馬上又改回原本的也一樣
- 換了登記的檔時三欄一起寫：舊版泠靈沒有寫內容指紋，只寫檔時別台會以為沒有內容
- 登記的檔要怎麼放由 `putting` 決定：在垃圾桶裡的先拿回來；已經刪掉、拿不回來的拿掉登記，另外傳一個；是別處換的內容時不蓋掉（`Why.CHANGED`），重新讀過之後算兩邊改到同一格。還沒登記、以記著的 ID 傳時也一樣，檔裡是認不得的內容就另外傳一個
- 登記的檔換成別台另外傳的那一個時，這台電腦換上去的內容不在那裡面，再傳一次；登記不見了的（別台放回來的是舊的那一列），接回原本那個檔；內容換成別台還沒傳上來的，由那一台傳
- 要放回去的內容不在這台電腦上時（別台換的，還沒抄下來就又換掉、又改回去），從 Drive 那個檔的舊版本拿
- 這台電腦上的檔壞了（跟 MD5 對不上、讀不到）列成 `Why.BROKEN`，再傳也沒有用，換成同一份好的就會再傳；Google 沒有照平常回應的試三次。傳不上去的在 `status.not_sent`，跟抄不下來的（`status.lacking`）分開

兩台真的同時換同一份時，都看過 Drive 上還是原本的才傳，先傳的會被後傳的換掉。先寫進試算表的那一台算數，另一台比試算表時列成兩邊改到同一格；被換掉的那份在 Drive 上是舊版本，也還在換它的那台電腦上。

讀的時候 Drive 上的內容跟試算表寫的不同的，記在 `_on_drive`：舊版泠靈換檔不改試算表，送的時候也要當成 Drive 上的那個內容來比，才不會把好的蓋回舊的。

還有幾處（`status.unsent`）是人看的數法：一份譜一處，一首的其他資訊加起來一處；傳不上去的與要人選的不算。

### 寫入記號

新視窗每次寫入試算表（送出、打開時的整理與升級版面、開新譜庫、社團設定）都經 `CatalogWriter`，以 `CatalogService(guards_writes=True)` 打開它的寫入記號，不在各處另做：

- 記號是試算表裡的具名範圍，寫著第幾次寫入（`services/sheet_requests.py` 的 `mark_requests`）。讀內容之前先看它，寫的那個請求裡加上下一個；別台寫過時那個 ID 已經有了，整個請求就不生效。留最近十個，別台在讀與寫之間寫過好幾次也擋得住，只靠文件寫明的「ID 重複是錯誤」
- 沒成的時候再看一次記號（`GoogleSheets._is_outrun`），不從 Google 的錯誤訊息猜：變了是別台先寫了（`CatalogErrorKind.OUTRUN`，`CatalogService._call` 重讀再寫）；沒有變是 Google 不收，照一般的寫不進去說出來，不會改成不帶記號寫；最後那個是自己留的，是寫進去了、回應卻說出錯

擋不住的，都是剛好在讀與寫之間那一兩秒裡讓列移了位置，這次寫入就寫到別列去：

- 舊版泠靈與舊視窗：它們不帶記號，會在頁上插列、刪列，刪分譜時也真的刪程式用的工作表的列。反過來，它們讀與寫之間新視窗在頁上增減了列，它們也會寫錯頁上的列
- 人在瀏覽器裡插列、刪列、排序：不會動到記號

只改格子、不動列的不會：寫的是別格就都在，同一格是後寫的算。寫到別列之後讀到的樣子，跟人自己把兩列的值對調一樣，分不出來，所以不猜；從試算表的版本記錄找得回來。

### 連線與第幾輪

停下來的原因、隔多久再試、接好的服務在 `services/google_link.py` 的 `GoogleLink`，讀目錄、抄譜、送目錄與傳譜共用一個：做事的以 `join` 加進來，實作 `begin`、`resume`、`go_on`，每一件事以 `run` 排，做的時候拿到自己的那一輪（`Turn`）：以 `turn.service` 借接好的服務，失敗了交給 `turn.halts`，做成了呼叫 `turn.worked`。譜庫目錄這一輪讀到了記在 `turn.is_read`，要送的看 `can_send`；讀完時由讀的那一邊呼叫 `go_on`，等著送的才接著做。

抄譜與傳譜一份一份做的部分共用 `services/score_queue.py` 的 `ScoreQueue`：同時做幾份、哪幾份正在做、試幾次、做不成的。讀與送目錄都在 `Lane.CATALOG`，但一個是讀一次就好、一個要等停手，沒有合成一個。

每 `start` 一次是新的一輪，`stop` 之後哪一輪都不算。不算數的那一輪，還沒開始的不碰 Google，做到一半的做完不改狀態、不停住新的，也不寫下讀到的內容。`CatalogCore.stop` 等正在寫的寫完才回來，所以換到別的譜庫又馬上換回來、同一個資料夾由另一個核心打開時，舊的不會蓋掉新的。

鎖的先後固定是核心的 `_lock` 在外、連線的 `lock` 在內：拿著連線的鎖時不呼叫核心。要抄哪些譜（`want`）在核心的鎖裡算好就交出去，兩份譜同時換了內容時才不會留下舊的那一份。

### 少了工作表或欄

程式照欄的位置讀，少了的照讀會被當成人清空了，這台電腦的好複本就跟著不見。`core/catalog_columns.py` 的 `lacking_columns` 在寫之前與讀出來之後各核對一次每張工作表的標題列（中英文欄名都認得）：

- 該有的欄是譜庫目錄自己記著的（頁面紀錄的「版面」），加上這台電腦上次讀到有內容的。少了、或不在自己的位置就停，一格都不寫
- 這一版才加的工作表與欄，舊的譜庫本來就沒有，不算少
- 只有一欄的欄名改成不認得的字、後面的都還在原位時，是改了欄名，照常讀，人取的名稱留著。那一欄上次有內容、現在整欄是空的不算，照擋
- 分不出來的當成少了，例如最後一欄對不上時：可能是改了欄名，也可能是刪掉之後人加了自己的。人從試算表的版本記錄找回來之後，再讀一次就好

### 兩邊改的合在一起

讀進整份與送出之前都經 `core/catalog_reconcile.py` 的 `reconciled`：認出上次送的（`acknowledged`）、看有沒有工作表整張換過、併掉兩台都加了的作曲家，再三方比對。看了 Google 上的才決定能不能合的判斷也放在這裡。

`core/catalog_merge.py` 的 `merged` 一格一格比上次同步時的樣子（base）、這台電腦的與剛讀到的：這台電腦沒改過的照 Google 的；只有這台電腦改過的留著；兩邊改成不同的先留這台電腦的，base 那一格不往前，下次照樣比得出來。**還沒送到 Google 的改動就是內容跟 base 的差，不另外記**（`core/catalog_unsent.py`）。Drive 上的 MD5 先填進讀到的內容再比，所以不算這台電腦的改動。

一格通常是一欄，切法不同的：

- 人數的三欄一起算
- 登記的檔的三欄一起算，比的是內容（`md5`）。檔案 ID、檔名與版本的 `drive_folder_id` 是泠靈填的，兩邊都填了照 Google 的，不必問人
- 一處樂器表的順序整份算一格，樂章、一場的曲目單與樂器對照也是：兩邊各加一列時兩列都在，兩邊都重排、排得又不一樣才算改到同一格。這種工作表列在 `_ORDERED`，加順序欄要登記
- 改動時間與在哪裡改的不比：這台電腦的人改了、還沒送到的用自己的，其他照 Google
- 這台電腦新增、還沒送出去的作曲家，Google 上已經有同名的就換成那一位（`with_shared_composers`）；這台電腦正把那一位改成別的名稱時不算同名。一邊刪掉的作曲家，另一邊剛有曲目用他時放回去

**一邊刪掉整首、另一邊改了裡面的**（`core/catalog_trees.py`）：改過或新加的那一列，連同它上面、底下被刪掉的整個算一處。這台電腦的照這台電腦的（刪了就看不到，改了就整首都在），Google 上的一列都不動，沒有版本的分譜不會留在 Google 上。誰在誰底下列在 `core/catalog_owners.py`，復原與還有幾處沒送也照它；演出與外借是紀錄，不算在曲目底下。

**要人選的**在 `CatalogState.conflicts`，跟內容一起存，離線重開之後還說得出來。每一處（`core/catalog_conflicts.py` 的 `Conflict`）有哪張工作表、哪幾列、哪幾欄、跟著一起留的其他列，與 Google 上的那幾列（連同什麼時候、在哪裡改的）。人又把它改成跟 Google 上的一樣、把刪掉的放回去，或復原成上次同步時的樣子時就不算了，重新比一次。只剩要選的時候 `status.kind` 是 `UNDECIDED`，有幾處在 `status.to_choose`。

選好之後（`core/catalog_answers.py` 的 `answered`）：「留著這個」是 base 的那幾格換成 Google 上的，之後就會送；「改用這個」是這台電腦的也換成 Google 上的。選也是可以復原的一步（`Step.answers`）：復原是再問一次，Google 上可能已經是這台電腦的、比不出來，所以記著是選過的（`is_asked_again`），留到再選為止；別處又改過的就不再問。

**工作表整張換過**（`core/catalog_lost.py`）：有人刪掉整張程式用的工作表，舊版泠靈打開時會補一張空白的，照常合併就會把這台電腦的也清空。工作表的 ID 跟上次（`CatalogState.tabs`）不同而且列少了，或一次少掉 20 列以上、超過三分之一（上層的曲目或版本也不見的不算，那是刪了整首），就整份不合併也不送，列成要選的（`Conflict.is_wiped`；選過又復原的只是再問，不擋別的，見 `holds`）：「放回去」再送一次，「照 Google 的」連同它們底下的一起拿掉。別台電腦先放回去了的，跟這台電腦看過的不同時分不出哪一邊比較新，填得不同的由人選。

### 別處改的

`CatalogCore.elsewhere` 是某一刻的全部（`core/catalog_elsewhere.py`），畫面是 `ui/app/elsewhere_page.py`：

- **要人選的**：上面說的 `conflicts`，加上從給人看的頁收進時判斷不了的（[project.md](project.md) 的判斷不了的由人選）。後者只在記憶體：字還在頁上，下次讀又列得出來。讀與送都會收進，每次都列（`CatalogService.send` 的 `tidy`）
- 頁上的選了之後跟著下一次送出做（`Picked`，選了馬上送）；只有「從譜庫移除」直接在這台電腦上刪，復原得回來。舊視窗直接放回的有譜的聲部，這裡也由人選
- **看不懂的**：留在試算表上，譜庫沿用原本的。在泠靈裡重打（`retype`）是寫回那一格再收進一次；直接在泠靈裡改了那一欄，頁上也換成新的。打在已經刪掉的那一筆上的，頁上接著就沒有了，所以送出之前先記進 `CatalogState.discarded`，留到人看過
- **收進來的**：每次合好之後，這台電腦上跟原本不同的併進 `CatalogState.taken`（`core/catalog_taken.py`），在試算表上改的（`changed_by` 是「試算表」，收進時由寫入出口填）與別台電腦改的分開。同一格改了幾次，留最早的原本與最後的樣子。改回去跟復原同一套規則，也是可以復原的一步；改回去的、之後又改過的自然不列，復原了又回來。別台電腦改的只記到關掉為止，第一次讀到的不算
- 照人想的一件事列一項：加一首、刪一首、同一處加了幾個聲部、重排一次各是一項；同一種改動 5 項以上併成一項，拆得開
- **看過了**（`mark_seen`）：收進來的不再列；還沒選、還沒改的留著，記下是哪幾處（`seen`），別處又改了才再提示。別台電腦改的不提示

欄叫什麼、值怎麼寫在 `core/catalog_words.py`；加一欄給人改的要登記在 `_FIELDS`。

base 壞掉或不見時，兩邊都有的列照 Google 的，只有這台電腦有的留著（`without_base`）。

### 時鐘與背景工作

`services/jobs.py` 的 `Jobs`，由外面給：`now`、`later`（過幾秒做）、`run`（在背景做，`Lane.CATALOG` 一次一件、`Lane.SCORES` 一次三件）、`sleep`（關掉時馬上醒）。核心不直接用 `datetime.now`、`threading.Timer`、`time.sleep`。正式的是 `BackgroundJobs`，測試是 `tests/manual_jobs.py` 的 `ManualJobs`：同一個執行緒依序做，時間由測試往前撥。

### 用哪一個譜庫

`services/catalogs.py` 的 `Catalogs`：

- 選了哪一個記在偏好設定的 `CATALOG_SPREADSHEET_ID_KEY`、`CATALOG_ROOT_FOLDER_ID_KEY`，跟舊視窗同一組。還沒選時用只在這台電腦的那一個（`LOCAL_ONLY_CATALOG`），選了之後那一份留著不動
- `use(found)` 換一個：停下原本的、另外打開一個 `CatalogCore`，馬上就換好，內容在背後讀
- `find(report)` 找出這個帳號看得到的譜庫：列出全部的試算表，有譜庫目錄該有的工作表的才算；名稱是根資料夾的，試算表自己的名稱在 `file_name`，同一個資料夾有兩份時才分得出來。達到用量上限時等它重新計算（每分鐘一次），從停下的那一份接著看；看過而沒有人改過的，再找一次時不重看。開到一半留下的譜庫目錄（名稱後面還接著一串編號）不算
- `create(name)` 開一個新的（`CatalogService.create_library`）：我的雲端硬碟裡一個以它為名的資料夾，裡面是「樂譜」「雜項」與譜庫目錄。沒做完的以同一個名稱再呼叫一次就接著做，不會有兩個；只記在記憶體，做到一半關掉泠靈的要重開一個
- 登入、登出、取消與現在登不登入著都在 `GoogleSignIn`：真的登入是 `services/google_auth_service.py`，接上譜庫是 `open_google_catalog`。沒登入過、也沒有選譜庫時，啟動不讀系統的安全儲存
- `status` 在核心的狀態之上再分出沒登入、登入過期與沒選譜庫

畫面：設定的「帳號」（`ui/app/account_card.py`）、「換一個譜庫」（`ui/app/libraries_page.py`）與最左欄的狀態（`ui/app/status_panel.py`）。關視窗時還沒傳完的先留著、在上方說（`ui/app/leaving.py`），再按一次就關；下次打開接著傳。換了譜庫時主視窗另外建一個 `CatalogPage`，改到一半還沒匯入的帶過去；正在讀檔或匯入時不能換。

## 匯入一首

1. `read_scores(paths)`（`services/import_reader.py`）：資料夾連同每一層子資料夾、與散的 PDF，都當成同一首；問出每份的頁數與打不打得開，數出略過幾個不是 PDF 的（系統自己放的隱藏檔不算）。只讀
2. 從檔名猜（`core/import_guess.py`）：曲名是檔名共同的開頭，沒有才用資料夾名；共同的開頭只切在斷得開、後面看得出樂器的地方。規則與例子在模組 docstring 與 `tests/test_import_guess.py`
3. 交出 `ImportDraft`（`core/import_draft.py`），人在上面改：曲名、作曲、每份檔是總譜、哪個聲部或不要。有編號的照編號排，沒有的照總譜順序，改了名稱跟著重排
   - 檔名看不出聲部的，先拿剩下的字（例如「01」）當名稱並標出來，不擋匯入
   - 打不開的檔放不進去，但看得出是總譜或哪個聲部的留在樂器表上標缺，不會無聲地少一份；看不出來的先當成不要
   - 再放進來的檔以 `add` 併進同一首，改過的都留著；原本打不開的，換成打得開的那份
4. `import_piece(draft.chosen())`：先記下正在匯入哪一首，抄檔，再以 `core/catalog_import.py` 的 `add_import` 新增曲目、版本、總譜與聲部。譜庫已有同名、可能就是同一首的丟出 `PieceExists`

畫面是 `ui/app/import_page.py`（改 `ImportDraft`）與 `ui/app/catalog_page.py`（讀檔、抄檔在背景做，做完打開那一首；改到一半去看別首的留在曲目清單最前面；匯入到一半要關視窗時先問）。譜庫那一頁的三欄各在自己的檔：`piece_list.py`、`voice_list.py`（每一列在 `voice_rows.py`）、`score_pane.py`。

看譜那一欄照樂器表選到的那一列：`missing` 的寫缺譜；不缺而 `score_path` 是空字串的寫「這台電腦上還沒有」，之後譜檔放進來、核心通知一次就換成譜；其他的交給 `ScoreView` 打開，打不開時寫原因。同一列、同一個檔再通知一次時留在原本捲到的地方。缺譜的可以拖一份 PDF 進來補上（`CatalogPage.spot_at`），放上與換掉在背景做（`ui/app/score_tools.py`）。看以前的譜時（`show_old`）同一列再通知也不換掉，那一列的內容變了或換了一列才回到現在的。

頁數多又只有一兩份、看不出是哪種樂器的先當合併譜（`FileKind.COMBINED`）；檔名說它是分譜的兩頁以上就算，「梆笛分譜」「（梆笛分譜）」是梆笛的分譜，不算。

## 切譜

還沒切的合併譜是分譜工作表的一列，只標 `is_combined`，沒有聲部名稱也不是總譜：不算聲部、不算缺，跟其他譜一樣上傳（檔名「曲名-合併譜」），`view.piece` 的 `combined` 交出來。匯入時的檔名記在備註，只當顯示用（結尾是 .pdf 的才當檔名，人在備註寫的話不動、也不拿來當名稱）：一處有好幾份時以它分得出是哪一份（`combined_labels`），切過之後記在 `Cut.name`。

切法（`core/cutting.py` 的 `Cutting`）記在哪幾頁切開、人指定的聲部、不要的頁、這份裡沒有的聲部；改了交出另一份。名稱由 `segments` 照樂器表往下帶：從上一份的聲部接著往下找，跳過用過的與標了沒有的，到底再從頭找，人指定過的不動；整份都不要的（封面）不佔名稱。人指定過、後來不在樂器表上的那一份要重新選，不另外帶名稱上去。

- 在樂器表的一列上切是切哪一份由 `origin_of` 決定：合併譜是它自己；切出來的是當時的合併譜，接著改當時的切法；後來換過檔的、過了 30 天的從它自己切起。樂器表之後改過順序的，照當時的名稱打開（`pinned`）
- 別處來的譜（不是這一份切出來的）打開時先標成不在這份裡（`first_cutting`），不會帶到它、換掉它，左邊寫「已有譜」（`Cutting.scored`）；人標的寫「這份裡沒有」；第一次切與再切都是。只有每個聲部都有譜、之後才放進來一份合併譜時當成整套要換，不先標；另一份合併譜在它放進來之後切好過的，是同一套的另一半，照樣標。收下會換掉別處來的譜時由 `replaced_voices` 說是哪幾個聲部
- 改到一半的（`CutDraft`）存在 `cutting.json`，離開那一頁、關掉再開都還在，取消或收下才拿掉；同一份合併譜只有一個。記著當時樂器表的聲部，別處改了樂器表時每一份都還是人看過的名稱（`on_sheet`）。要切的已經不在了（別台切好了）就不算數（`current` 是 None），下次打開時拿掉。切譜時新增的聲部也在裡面，收下才放進樂器表
- 收下（`CatalogCore.take_cut`）在背景做：先切出檔案（`services/pdf_service.py` 的 `PageCutter`）放進這台電腦，再一次改好：每個聲部換上自己的譜，上次切給它、這次不是它的變成缺譜，合併譜那一列刪掉。算一步，復原整個改回去。分到頁的聲部在別處刪掉了就整個不做（`NotThere`），畫面說有聲部被刪掉；名稱照人看過的，不會把那幾頁給下一個聲部
- 從切出來的再切時，頁跟上次一樣的那幾份不動：不重切、不重傳，切完又轉過、換過的也留著，這次的頁不放進去：由 `left_alone` 說是哪幾個聲部，那一列寫「留著現在的譜」，不算在切好的份數裡。合併譜還在樂器表上（還沒切，或切了又復原）時每一份都切出來：樂器表上的不是它切的
- `Cut.results` 記的是切出來的內容，不是聲部現在的譜：之後換過的不會被當成切出來的而清掉
- 切過的記在 `CatalogState.cuts`，只在這台電腦、不送到 Google，留 30 天（`CUT_DAYS`），打開時與下次切的時候拿掉過期的。合併譜的檔靠它算在 `CatalogState.scores` 裡；過期之後就不算，復原還拿得回來的除外
- 畫面是 `ui/app/cut_page.py`：整頁換成切譜，改到一半停手 0.4 秒、離開或關視窗時記下（`CutDesk.keep`）；去演出、設定再回來還在切，已經在譜庫時再按「譜庫」回到曲目與樂器表，那一列寫「切到一半」、按鈕寫「接著切」。在這一頁復原是切法的上一下，還沒收下的不在譜庫那一串裡；按「取消」丟掉的，下方那句話附「復原」拿得回來。收下會換掉別處來的譜時，那一列寫「換成 3–4」，按鈕寫換掉幾份
- 各頁共用一份資源的合併譜，切一頁原本仍是整份大小：`PageCutter` 把整份清一次，每一頁只留自己用到的，再從清好的切，畫出來逐點相同才用

## 樂器表的順序與聲部組

改樂器表的規則在 `core/voice_edits.py`：新增、改名、改人數、刪除、換位置、換聲部組、放上預設的（`core/preset_sheets.py`）。每一處的樂器表依聲部組分段，這些操作不讓同一組多出一段：新增的接在同一組的最後（選到的那一列也在這一組時接在它後面），沒有那一組時依總譜的先後插在兩組之間，未設定的在最後面；改名、換組之後會多出一段的，移到那一組的最後。人拖出來的位置照人的。

聲部組全社團共用、跟著樂器走（`core/shared_sections.py` 的 `SharedSections`）。同一種樂器不看後面的括號與結尾編號（「新笛 I、II」「揚琴（簡譜）」），內建的與「譜上也會寫成」的別的寫法也算（`instrument_of`）。先看樂器對照工作表（國樂團與西樂團各一欄），再看舊的聲部組對照，都沒有才照內建的。換組寫進樂器對照；還沒有那種樂器時加一列，編號由樂器名稱算出來，兩台電腦都離線時加的是同一列。換組時這一處的那種樂器一起移過去，別首只換聲部組、順序不動，才對得上那一首的總譜。

畫面在 `ui/app/voice_rows.py`（列上能做的）與 `ui/app/sheet_editor.py`（交給核心、說話）。正在打字、拿著一列（拖動、按著 Alt）時清單不重寫：背後收進別的改動、按了復原要帶到哪一列，都等人做完才換上、才過去；拿著的時候鍵盤只認上下與 Esc；只是按著還沒放開時照樣重寫，放開（或開始拖）時同一個位置已經是別列就什麼都不做，不會刪到別的聲部（`ui/app/rows.py` 的 `Press`，每一份清單都一樣），連按兩下的第二下、放開右鍵才開的選單也是；選到的聲部被別台刪掉、自己移到下一個時，第一次按鍵不做，說它已經不在了（`VoiceRows.is_meant`）；拖動與鍵盤（按著 Alt 用上下鍵，放開才算）都是放下時才改一次，所以經過別的聲部組不會換組。

內建的在 `core/score_order.py`：國樂團依總譜是吹管、彈撥、打擊、拉弦、低音，西樂團是木管、銅管、打擊、鍵盤、弦樂；是哪一種看有哪些樂器（`orchestra_of`），兩種樂團都有的（短笛、豎琴、大提琴）不算。西樂的樂器中英文名稱都認。認不得的樂器沒有聲部組，畫面寫「未設定」。舊畫面的 `core/sections.py` 順序不同，認不得的歸「其他」。

## 找曲目與清單的排法

`core/piece_search.py` 的 `PieceSearch(view.pieces)`：`found(打的字, 怎麼排, 只看缺譜的)` 交出要列的每一列（`Found`：曲目，靠樂章找到的連同那個樂章）。只看 `view.pieces`，不碰譜庫核心，所以打字時不會重建檢視；譜庫改了才再建一次。比對與排序的規則在模組 docstring，例子在 `tests/test_piece_search.py`。

- 依筆畫排用 `core/strokes.py` 的 `stroke_key`：筆畫是全字庫的資料（`core/stroke_table.py`，寫明來源與授權），照台灣的寫法，不靠系統，Windows 與 Linux 排出來一樣
- 最近加入照 `view.pieces` 的先後倒過來：沒有另外記加入的時間
- 樂章的編號在試算表上怎麼寫都行，`MovementEntry.number` 一律是「Ⅳ」（`core/movement_names.py`）；找的時候要整個編號相同，打的字也經同一個 `movement_numeral`
- 靠樂章找到的那一列，缺幾份是那個樂章的（`Found.missing`），只看缺譜的也照它；整首的一列是全部樂章加起來

畫面是 `ui/app/piece_list.py`：還沒匯入的排在最前面，打字時也要對得上才列，只看缺譜的時候照列。點一列送出 `PieceKey`（曲目，靠樂章找到的連同樂章），由 `CatalogPage.open_piece` 打開。剛放進來、剛匯入好的那一首被打的字或「缺譜的」擋住時，擋住它的那一個清掉（`PieceList.reveal`）；人已經去看別首時不動。

## 缺幾份

一首缺幾份跟譜庫目錄的曲目總覽是同一份算法（`core/catalog_voices.py` 的 `PlaceParts.lacking`、`lacks_score`）：每個版本、每個樂章，沒有譜的聲部與總譜各算一份，重名的每一列都看，還沒有樂器表的不算。
