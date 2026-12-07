# 通訊模組計畫（Telegram）

狀態（2026-12-07）：C1 與 C3 已上線（PR #36）。NAS 正式站已確認測試通知、相簿上傳與公開文章通知；陌生帳號只得到一次「不對外開放」這項決定不在正式站測試（由後端測試涵蓋）。C4 之後再細化。C2 不做。

## 目標

- 網站出問題或發生重要的事時，用 Telegram **私訊已綁定的管理員**，不必打開管理中心才知道。
- 之後用同一個 bot 上傳相片到相簿（C3），以及從管理中心發訊息給管理員、在 Telegram 查狀態和搜尋（C4）。
- 不設定 SMTP 也能運作。email 之後可以當成另一種管道加上，這次不做。

## 範圍與階段

| 階段 | 內容 | 狀態 |
|---|---|---|
| C1 | 通訊模組、`messenger` 服務、Bot token 設定、管理員綁定、通知開關、系統／安全／內容／成員事件的通知 | 這份文件 |
| C2 | 成員綁定、重設密碼連結改用 Telegram | **不做**（2026-12-01 決定） |
| C3 | 傳相片給 bot，加到相簿 | 見〈C3：用 Telegram 上傳相片到相簿〉，和 C1 一起開 PR |
| C4 | 管理中心發訊息給管理員；`/status`、`/search` 指令 | C1 之後，見〈C4 概要〉 |

## 做法

### 架構

```
網站各處（backend、backup 服務）
  └─ messaging.notify(事件, …) ── 依開關與去重 ──→ Outbox（資料表）
                                                    │
messenger 服務（新）                                 ↓
  ├─ 送出：讀 Outbox → Telegram sendMessage（失敗重試）
  ├─ 接收：Telegram getUpdates（long polling）→ /start 綁定、陌生人、（C3、C4 的指令與相片）
  ├─ 定期檢查：硬碟空間、backup 服務是否回應
  └─ 心跳：MessengerState.seen_at
```

- **管道介面**：`messaging/channels/telegram.py` 只負責和 Telegram API 溝通（`getMe`、`getUpdates`、`sendMessage`）。其他程式只透過 `messaging.notify()` 和 Outbox，不直接呼叫 Telegram，之後要加 email 或其他管道時不用改呼叫的地方。
- **網站不直接連 Telegram**：backend 處理請求時只寫 Outbox；Telegram 連不上，網頁操作照常完成。唯一的例外是「更換 token」時，backend 會呼叫一次 `getMe` 確認 token 可用。
- **Long polling，不用 webhook**：不必對外多開端點，NAS 只需要能連出到 `api.telegram.org`（HTTPS）。

### 新的 `messenger` 服務

- 和 backend 同一個 image，指令 `python manage.py messenger`，uid 999。不掛載 Docker、不碰 `backups/`。C3 要寫入圖片與版本，所以和 backend 一樣掛載 `documents/`。
- 環境變數：資料庫連線、`DJANGO_SECRET_KEY`、`MFA_ENCRYPTION_KEY`（解 token）、`PUBLIC_ORIGIN`（訊息裡的連結）、選填的 `TELEGRAM_BOT_TOKEN`。
- 開發用 `compose.yaml` 與 `deploy/nas/compose.yaml` 都加上這個服務。**更新到含 C1 的版本時，NAS 要重新下載 `compose.yaml`**。
- 沒有設定 token 時，服務照常執行，只更新心跳並每分鐘重新讀取設定；管理中心顯示「尚未設定 Bot token」。
- 一個 token 同一時間只能有一個 long polling。服務啟動時用資料庫的 advisory lock 確保只有一個執行個體在接收；開發站和正式站要用**不同的 bot**（DEPLOY.md 會寫清楚）。

### Bot token

- **在管理中心填入**，存在資料庫，用 `users.security.mfa_cipher()`（`MFA_ENCRYPTION_KEY`）加密。
- **只能寫入**：API 只回傳末 4 碼與 bot 的名稱，不回傳 token。更換或移除前要重新驗證身分（`backups.api.confirm_identity`：雙因素驗證碼，沒有雙因素時輸入密碼），寫進稽核紀錄。
- 儲存前用 `getMe` 確認 token 可用，並記下 bot 的使用者名稱（綁定連結要用）。
- **同一個 bot 換 token**（在 BotFather `/revoke` 之後）：綁定保留。**換成另一個 bot**：新的 bot 不能私訊還沒對它按過「開始」的人，所以舊的綁定全部解除（寫進稽核紀錄），管理中心提示要重新綁定。
- **`.env` 優先**：`TELEGRAM_BOT_TOKEN` 有值時以它為準，管理中心顯示「由 .env 設定」，不能修改。
- **還原到別台主機**：token 跟著資料庫進入備份，但別台主機的 `MFA_ENCRYPTION_KEY` 不同，解不開。這時 messenger 不接收也不送出，管理中心顯示「Bot token 無法解密，請重新填入」，不會去搶原主機的 bot。綁定紀錄保留，換上新 token 後如果是同一個 bot 就能繼續用；換了不同的 bot，管理員要重新綁定。

### 綁定（只開放管理員）

1. 管理員在「系統 › 通知」按「綁定我的 Telegram」，重新驗證身分。
2. 網站產生一次性代碼（32 bytes 隨機值；資料庫只存雜湊），**10 分鐘有效、只能用一次**，顯示 `t.me/<bot>?start=<代碼>` 的按鈕與 QR code（後端用 `segno` 產生 SVG，不從外部載入）。
3. 管理員在 Telegram 按「開始」。messenger 收到 `/start <代碼>`：只接受**私訊**；代碼有效、對應的帳號仍是啟用中的管理員，才建立綁定。
4. 綁定記錄 Telegram 的使用者 ID、chat ID、顯示名稱與使用者名稱。一個網站帳號只綁一個 Telegram，一個 Telegram 也只綁一個網站帳號。改綁時舊的那個收到「已改綁到其他 Telegram」並解除。
5. 網頁上的對話框每 2 秒查一次狀態，綁定完成就顯示結果；bot 在 Telegram 回覆「綁定完成」。寫進稽核紀錄（`telegram_linked`）。
- 解除綁定：在網站按「解除綁定」（不用重新驗證，因為只會減少權限），或管理員帳號被停用、被改成非管理員時自動解除。寫進稽核紀錄（`telegram_unlinked`），bot 通知那個 Telegram 帳號。
- 管理員只能綁定和解除**自己的**綁定；清單上看得到其他管理員綁了誰，但不能替他們綁定。

### 陌生人與安全

- 每則收到的訊息都先看傳送者的 Telegram 使用者 ID（由 Telegram 填入，無法偽造）。沒有綁定的一律不處理：不下載任何檔案、不執行指令，也不把內容寫進資料庫。
- 陌生人第一次傳訊息（含 `/start`、無效或過期的代碼）回覆一次「這個 bot 不對外開放。」，之後同一個人 24 小時內不再回覆。回覆不透露網站網址、帳號名稱或代碼是否存在過。
- 只計數：`MessengerState` 記錄最近 24 小時忽略的則數，管理中心顯示。同一個陌生人每分鐘超過 20 則時，連計數也略過，避免被灌爆。
- 群組與頻道的訊息一律忽略；不支援群組（2026-12-01 決定）。DEPLOY.md 建議在 BotFather 關閉 `/setjoingroups`。
- 訊息只放標題、狀態與連結，不放文件內容、密碼、設定碼或代碼。點連結仍要登入網站。
- 綁定的帳號每次送訊息前重新檢查：帳號已停用或不再是管理員就不送，並解除綁定。

### 通知事件與開關

開關是**整個網站一份**，套用到所有已綁定的管理員（2026-12-01 決定）。預設：

| 分類 | 事件 | 預設 | 來源 |
|---|---|---|---|
| 系統 | 備份失敗 | 開 | backup 服務的工作失敗時（建立；刪除失敗不算） |
| 系統 | 硬碟剩餘空間不足 | 開 | messenger 每 10 分鐘檢查：剩餘空間低於 `UPLOAD_MIN_FREE_BYTES` 的兩倍 |
| 系統 | backup 服務停止回應 | 開 | messenger 每分鐘檢查 `BackupState.worker_seen_at`，超過兩分鐘沒回報（和管理中心的警示同一個標準） |
| 系統 | 備份完成 | 關 | backup 服務的建立工作完成時 |
| 系統 | 還原或重設網站完成 | 關 | `state/last-operation.json` 出現新的結果時（含失敗與自動換回） |
| 安全 | 有人被設成管理員 | 開 | `role_changed` 改成 Admin、`admin_bootstrapped`、`setup_takeover` |
| 安全 | 有人關閉了雙因素驗證 | 開 | 本人移除驗證器（allauth 的 `authenticator_removed`）、`mfa_admin_reset`、`mfa_command_reset` |
| 安全 | 登入連續失敗 | 開 | Django 的 `user_login_failed`：同一個帳號 10 分鐘內失敗 5 次（新增計數，不改登入流程） |
| 內容 | 有人新增了文件 | 關 | `create_markdown`、`add_upload` 建立新文件時 |
| 內容 | 公開文章上線或下線 | 關 | 公開文章發布、取消發布時 |
| 成員 | 新成員啟用了帳號 | 關 | `activated` |

- **自己做的不通知**：內容與成員類的事件，做這件事的人就是收件的管理員時不送給他。頁面上有「自己做的也通知我」開關（預設關）。系統與安全類一律通知。
- **去重**：有狀態的事件（備份失敗、空間不足、服務停止回應）記在 `AlertState`：只在「發生」和「恢復」時各送一次，恢復的訊息標「已恢復」。登入連續失敗同一個帳號 1 小時內只送一次。
- **之後要加事件**：在 `messaging/events.py` 的事件表加一列（代碼、分類、名稱、說明、預設），再在來源處呼叫 `notify()`；管理中心的開關會自動出現。

### Outbox

- 每則要送的訊息一列：收件的綁定、事件代碼、內容、狀態（待送、已送出、失敗）、嘗試次數、下次嘗試時間、錯誤。
- 送出失敗依序在 1、5、30 分鐘、2 小時、6 小時後重試，5 次後標為失敗。遇到 Telegram 的 429 依它給的 `retry_after` 等待。收件人封鎖了 bot（403）時直接標失敗並在管理中心提示。
- 保留 30 天後自動刪除（messenger 每天清一次）。
- 「送出測試通知」也走 Outbox，只送給按的人，不受事件開關影響。

### 管理中心：系統 › 通知

新增「通知」分頁（只限 Admin；網站要求 Admin 開雙因素時，沒開的看不到），區塊：

1. **Telegram Bot**：狀態（未設定、已連線、無法解密、token 無效）、bot 名稱、末 4 碼、「更換…」「移除…」、messenger 服務狀態（最後回報、待送則數）、最近 24 小時忽略的陌生訊息數。
2. **管理員的 Telegram**：所有管理員與綁定狀態；自己那列有「綁定我的 Telegram」或「送出測試通知」「解除綁定…」。
3. **要通知的事件**：依分類列出開關，加上「自己做的也通知我」。修改寫進稽核紀錄（`notifications_updated`）。
4. **最近的訊息**：最近 20 則的時間、內容、事件、狀態。

- messenger 停止回應超過兩分鐘時，「系統狀態」出現警示，「通知」分頁標紅點（和 backup 服務相同的做法）。
- API：`GET /api/admin/messaging/`（整頁的資料）、`PUT /api/admin/messaging/token/`、`DELETE /api/admin/messaging/token/`（兩者都要 `confirm_identity`）、`POST /api/admin/messaging/link/`（重新驗證後產生代碼與 QR code）、`GET /api/admin/messaging/link/<id>/`（對話框查詢狀態）、`DELETE /api/admin/messaging/link/`（解除自己的綁定）、`PUT /api/admin/messaging/events/`、`POST /api/admin/messaging/test/`。

### 資料表（新的 `messaging` app）

| 資料表 | 內容 |
|---|---|
| `TelegramConfig`（一列） | 加密的 token、末 4 碼、bot 使用者名稱、更新時間與更新者 |
| `TelegramLink` | 網站帳號（一對一）、Telegram 使用者 ID（唯一）、chat ID、顯示名稱、使用者名稱、綁定時間 |
| `LinkCode` | 代碼雜湊、帳號、建立與到期時間、使用時間、使用的 Telegram 使用者 ID |
| `NotificationSettings`（一列） | 每個事件的開關（JSON，沒有的用預設）、「自己做的也通知我」 |
| `AlertState` | 有狀態事件的代碼、是否發生中、開始時間、最後通知時間 |
| `Outbox` | 見上 |
| `MessengerState`（一列） | 心跳、getUpdates 的 offset、最近 24 小時忽略則數、最後錯誤 |

## C3：用 Telegram 上傳相片到相簿

已綁定的管理員傳**相片**給 bot，相片加到相簿（呈現方式是「相簿」的 Markdown 文件）最後面，存成一個新版本。只支援相片，影片與其他檔案回覆「請從網站上傳」（2026-12-01 決定）。和 C1 一起開 PR（2026-12-01 決定）。

### 選相簿

- **目前的相簿**：每個綁定記住自己目前的相簿；還沒選過時用管理中心設定的**預設相簿**。兩者都沒有（或那份文件已刪除、不再是相簿）時，bot 回覆「請先用 /album 選相簿」，相片不上傳。
- **`/album`**：bot 回覆一組按鈕：目前的相簿、最近更新的 6 本相簿、「搜尋…」、「新相簿…」。點一下就切換，bot 回覆「之後的相片會放進〈…〉」。
- **`/album 關鍵字`** 或按「搜尋…」後輸入關鍵字：用標題搜尋相簿，最多 8 個按鈕。
- **「新相簿…」**：bot 請你輸入名稱（5 分鐘內有效），在管理中心設定的集合建立一份新的 Markdown 文件、設成相簿模式，並切換過去。集合沒有設定時，第一次使用自動建立「Telegram 上傳」集合（2026-12-01 決定）。
- **新相簿的版面**：建立後 bot 接著用按鈕詢問版面（跟隨系統預設與五種版面）。選了就同時寫進文件的「相簿版面」設定與區塊開頭（例如 `:::gallery masonry`）；不選就跟隨系統預設。已經存在的相簿不在 Telegram 換版面，在網頁上改（2026-12-02 決定）。
- 只列出呈現方式是「相簿」、沒有在回收桶的 Markdown 文件。管理員本來就能編輯所有文件；之後若開放給其他角色，照網站的編輯權限過濾。

### 上傳

1. **收到相片**：以「相片」方式傳的取最大的尺寸；以「檔案」方式傳、而且是圖片（`image/*`）的照收，能保留原圖。檔案超過 20 MB（Bot API 的下載上限）直接回覆太大。
2. **一次傳多張**：Telegram 把同一組（同一個 `media_group_id`）拆成好幾則訊息。先把每張記成「待上傳」，同一組 3 秒內沒有新的相片才一起處理，合併成**一個版本**、只回覆一次。單張的直接處理。
3. **處理**：用 `getFile` 下載（只下載已綁定帳號傳來的檔案），每張走 `documents.images.add_image`：權限、儲存空間（P23）、圖片單檔上限、重新編碼，和網頁貼上圖片完全相同。再把 `![說明](/api/images/<id>/)` 一行一張加進文件**最後一個 `:::gallery` 區塊**的結尾（沒有區塊時在文件最後建立一個，開頭寫上文件的相簿版面），經由 `services.add_upload` 存成新版本（備註「Telegram 上傳 N 張」），活動紀錄與稽核照舊。一本相簿只有一個 bot 寫入的區塊，改回文章模式時仍以相簿顯示（2026-12-02 決定）。找區塊的規則和 `frontend/src/gallery.ts` 相同（程式碼區塊裡的不算、沒有結尾時延伸到文件最後）。
4. **說明文字**：相片的 caption 寫成那一張的 `![說明]`（去掉換行與方括號），燈箱裡會顯示。
5. **版本衝突**：存版本時以最新版本為準；剛好有人同時存了新版本，就讀最新的再加一次（最多重試 2 次）。網頁上依舊版本編輯的人存檔時，會看到既有的版本衝突提示。
6. **回覆**：「已加入 N 張到〈相簿〉」＋連結；有以「相片」方式傳送的，提醒「Telegram 已壓縮；要原圖請用檔案傳送」。有幾張失敗時列出原因（太大、格式不支援、空間不足），成功的照樣加入。
7. **上限**：每個綁定每天 200 張，超過時回覆並不下載。
- 「待上傳」的紀錄只存 Telegram 的檔案代號、說明與時間，處理完（成功或失敗）就刪除；超過 1 小時沒處理的也刪除。

### 管理中心

「系統 › 通知」新增「用 Telegram 上傳相片」區塊（和 mockup 相同）：

- 允許上傳（開關，預設開）。關閉時 bot 回覆「目前沒有開放上傳」。
- 預設相簿（下拉選單，列出所有相簿；可以不選）。
- 新相簿放在（下拉選單，列出所有集合；預設「自動建立『Telegram 上傳』」）。
- 說明：只收相片、相片模式會被壓縮、每張 20 MB、每天 200 張。
- 修改寫進稽核紀錄（`telegram_uploads_updated`）。API：`PUT /api/admin/messaging/uploads/`；整頁資料多回傳這三個設定、相簿與集合的清單。

### 服務與資料

- messenger 要寫入圖片與版本檔案，所以**掛載 `documents/`**（和 backend 相同的路徑與權限，uid 999、群組 2101）。兩份 compose 都改，NAS 更新時本來就要重新下載 `compose.yaml`。
- `getUpdates` 多收 `callback_query`（按鈕）；新增 `getFile`、檔案下載、`answerCallbackQuery`，以及帶按鈕與 `force_reply` 的 `sendMessage`。
- 資料表：`TelegramConfig` 加「允許上傳」「預設相簿」「新相簿放在」；`TelegramLink` 加「目前的相簿」「等待輸入（相簿名稱或搜尋）與期限」「今天的上傳數」；新增 `PendingPhoto`（綁定、組別、檔案代號、是否為檔案方式、說明、收到時間）。

### 子階段（C3）

| 子階段 | 內容 |
|---|---|
| C3.1 後端 | 資料表；`/album`、搜尋、新相簿、按鈕；收相片、分組、下載、加入相簿、存版本、回覆；每日上限；Telegram API 新增的呼叫；後端測試（假的 Telegram，含多張一組、衝突重試、失敗的相片、太大、影片、陌生人的相片仍不下載） |
| C3.2 管理中心與上線 | 「用 Telegram 上傳相片」區塊與 API；兩份 compose 掛載 `documents/`；DEPLOY.md、PROGRESS.md；Playwright；開發站用開發用的 bot 實際傳相片 |

## C4 概要（之後細化）

- 管理中心「發訊息給管理員」：純文字、最多 1,000 字，私訊所有已綁定的管理員，寫進稽核紀錄；不支援群組或頻道（2026-12-01 決定）。
- 指令（只給已綁定的管理員，只讀不寫）：`/status`（版本、最近備份、硬碟空間、服務狀態、警示）、`/search 關鍵字`（沿用網站搜尋與權限，最多 5 篇連結）、`/help`。管理中心可以個別關閉。

## 子階段（C1）

| 子階段 | 內容 |
|---|---|
| C1.1 核心 | `messaging` app 與資料表；事件表；`notify()`（開關、自己做的不通知、去重、寫 Outbox）；token 加密與 `.env` 優先；綁定代碼的產生與驗證；後端測試 |
| C1.2 messenger 服務 | `manage.py messenger`：advisory lock、long polling、`/start` 綁定、陌生人處理與計數、送出 Outbox 與重試、定期檢查、心跳、清理；兩份 compose 加上服務；Telegram API 用假的伺服器測試 |
| C1.3 接上事件 | 備份失敗與完成、還原或重設完成、空間不足、backup 服務停止回應、設成管理員、關閉雙因素、登入連續失敗、新增文件、公開文章上下線、成員啟用；後端測試 |
| C1.4 管理中心 | 「系統 › 通知」分頁、token 對話框、綁定對話框（QR code、輪詢）、事件開關、測試通知、最近的訊息、系統狀態警示；API 只限 Admin；Playwright 截圖（三種寬度與深色模式） |
| C1.5 文件與上線 | DEPLOY.md 加〈Telegram 通知〉（建立 bot、BotFather 的建議設定、開發和正式用不同的 bot、重新下載 compose.yaml）；PROGRESS.md；NAS 上線驗收 |

## 驗證

- **後端測試**：token 只能寫入與加密、解不開時停用；`.env` 優先；代碼過期、重複使用、非私訊、非管理員都不能綁定；改綁與解除；陌生人不寫內容、只計數與限流；事件開關、自己做的不通知、去重與恢復；Outbox 重試、429、403；Admin 以外不能呼叫 API；稽核紀錄。
- **messenger**：以本機假的 Telegram API（記錄收到的請求、依腳本回傳 updates）跑完整流程，不連真的 Telegram。
- **開發站**：使用者用自己建立的**開發用 bot**（token 只填在開發機的 `.env` 或管理中心，不貼在對話裡）實際綁定、送測試通知、觸發一次備份失敗。
- **NAS**：建立正式用 bot、在管理中心填 token、綁定、送測試通知；確認陌生帳號傳訊息只得到一次「不對外開放」。

## 決定（2026-12-01）

1. **只用 Telegram，不設定 SMTP**；之後 email 可以當另一種管道加上。
2. **通訊模組獨立做**，不和 M7b 排程備份混在一起。
3. **綁定在網站帳號上，只開放管理員**；不做 C2。
4. **不支援群組或頻道**，所有訊息都私訊已綁定的管理員。
5. **Token 在管理中心填入**，加密、只能寫入；`.env` 有設定時優先。
6. 事件表與預設開關如〈通知事件與開關〉。
7. C3 只支援相片；相簿用 A（預設相簿）＋ B（`/album`），新相簿放在後台設定的集合（預設「Telegram 上傳」）。
8. C4 要做：發訊息給管理員、`/status`、`/search`。

## 不納入這次

- email、Discord、ntfy 等其他管道。
- 成員綁定與重設密碼改用 Telegram（C2）。
- 群組或頻道。
- 會改動網站的 Telegram 指令（例如觸發備份）。
- 每位管理員各自的通知偏好（現在是整個網站一份）。
