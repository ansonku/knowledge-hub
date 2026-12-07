# Knowledge Hub 開發進度與交接

截至 2026-12-01，M0 至 M6、整站介面改版（P1–P27）、M7 部署、M7a 手動備份與還原、M7c 重設網站與網頁還原、備份匯出與匯入都已合併到 `main`（`2ec5ccb`，PR #34），並已在 NAS 上驗收。下一步是 M7b 排程備份與異地備份。 [部署計畫](docs/NAS_DEPLOYMENT.md) · [部署操作說明](docs/DEPLOY.md) · [備份計畫](docs/BACKUP_PLAN.md) · [重設與還原計畫](docs/RESET_RESTORE_PLAN.md)

## 目前進度（2026-12-01）

- **M7 部署方式**（PR #24）：GitHub Actions 在 `main` 測試通過後建置 backend 與 nginx 的 image 並推到 GHCR（`main` 與 `sha-<commit>`，已公開）。NAS 上只放 `deploy/nas/compose.yaml`、`start.sh` 與 `.env`；`sudo ./start.sh` 負責首次安裝、更新前匯出資料庫、下載、啟動、健康檢查與部署紀錄，回滾是把 `HUB_VERSION` 改成較早的 `sha-…`。nginx 在 cloudflared 後面取得訪客的真實 IP。CI 用剛發布的 image 實際跑一次安裝與更新。同時修好了 P24 之後一直失敗的 `smoke.sh`。
- **P26 HTML 靜態閱讀版**（PR #25）：無法執行 HTML 的地方，工作區改顯示去掉腳本的靜態版，與公開頁相同。
- **P27 在正式站執行 HTML**（PR #26）：HTML 的上傳與新增版本只限 Admin；網站總開關（預設關閉）加上每份文件的「靜態版／互動版」（預設靜態版）；公開頁與閱讀入口按下「執行互動內容」才執行。安全關卡 `security/html-run/run.sh` 以 TLS 前端與 Chromium、Firefox 跑惡意 HTML，181/181 通過，CI 每次都跑；威脅模型與殘餘風險見 [ARCHITECTURE.md](docs/ARCHITECTURE.md)。全站加上 `X-Frame-Options: SAMEORIGIN`。
- **M7.3 首次上線**（已完成，2026-12-01）：NAS 上以 `start.sh` 部署 `e0c02c9`，三個服務都正常。已完成 Cloudflare tunnel 路由、首次設定精靈、管理員開啟雙因素驗證、網站設定（影片上限 100 MB、HTML 執行開關）與上線驗收清單（[部署操作說明](docs/DEPLOY.md#上線驗收)）。
- **M7a 手動備份與還原**（已完成，2026-12-01，PR #28、#29）：新增 `backup` 服務（與 backend 同一個 image，uid 999，不碰 Docker），以 `pg_dump` 加上 `documents/` 的硬連結快照備份到 `backups/site/`（`full` 保留 7 份、`pre-restore` 3 份）。管理中心「系統 › 維護與備份」可以立即備份、看清單、刪除與複製還原指令；`start.sh` 新增 `backup`、`backup-list`、`backup-delete`、`backup-restore`（還原前自動備份、可只還原資料庫、失敗時說明怎麼回到還原前）。CI 在 NAS 模擬中實際備份、還原再反悔。NAS 上已更新到 `b548a1c`，以指令與管理中心各備份一次、稽核紀錄有記錄。操作見 [DEPLOY.md〈備份與還原〉](docs/DEPLOY.md#備份與還原)。
- **M7c 重設網站與網頁還原**（已完成，2026-12-01，PR #31）：`start.sh reset` 與管理中心「危險操作 › 重設網站」（輸入網站名稱、重新驗證身分；空間夠時先備份成 `pre-reset`，不夠時要明確確認）；備份清單的「還原」由 backup 服務在網站上直接執行，期間全站進入維護模式，失敗或中途重啟都會自動用 `pre-restore` 換回；首次設定精靈可以「從備份還原」（設定碼，或管理中心重設後的一次性通行證），還原後接手一位管理員並設定新密碼；雙因素密鑰不符時自動清除驗證器。新增 `state/` 資料夾（backup 服務寫、網站唯讀）。NAS 已更新並確認按鈕與對話框（正式站未實際重設或還原；重設與還原在隔離環境與 CI 演練）。操作見 [DEPLOY.md〈重設網站〉](docs/DEPLOY.md#重設網站)。
- **備份匯出與匯入**（已完成，2026-12-01，PR #33、#34）：`start.sh backup-export <名稱> <資料夾>` 把一份備份打包成 `.tar` 與 `.sha256`（檢查完整性與空間、打包後核對檔案數）；`backup-import <檔案>` 核對 SHA-256、拒絕不是匯出格式的 tar（`..`、連結、多個資料夾）、完整性檢查後放進 `backups/site/`。匯入的備份標示「匯入」、不算在保留份數裡也不自動刪除。管理中心的「還原指令」改成「指令」，列出還原與匯出；首次設定精靈說明怎麼放入其他主機的備份。CI 在 NAS 模擬中匯出、刪除、匯入再還原。NAS 已更新並以 `backup-export` 匯出一份、`sha256sum -c` 驗證通過（正式站未匯入或還原）。PR #34 修正「指令」對話框在名稱較長時超出寬度。操作見 [DEPLOY.md〈把備份放到 NAS 以外的地方〉](docs/DEPLOY.md#把備份放到-nas-以外的地方)。
- **Telegram 通知與相片上傳（通訊模組 C1、C3）**（已上線，PR #36）：新的 `messenger` 服務（和 backend 同一個 image，long polling，不對外開埠）把網站排入的訊息私訊給已綁定的管理員，失敗會重試。管理中心新增「系統 › 通知」：Bot token（加密、只能寫入，`.env` 優先）、管理員用一次性連結或 QR code 綁定自己的 Telegram、11 種事件的開關（備份失敗、硬碟空間、backup 服務停止回應、新管理員、關閉雙因素、登入連續失敗、新文件、公開文章上下線等）、測試通知與最近的訊息。陌生人只收到一次「不對外開放」，傳來的內容一律不保存。不使用 SMTP。計畫見 [通訊模組計畫](docs/MESSAGING_PLAN.md)，操作見 [DEPLOY.md〈Telegram 通知〉](docs/DEPLOY.md#telegram-通知)。C3：已綁定的管理員傳相片給 bot，加到相簿最後面成為新版本（一次多張合併成一個版本），用 `/album` 選擇、搜尋或建立相簿，管理中心可設定預設相簿與新相簿的集合；只收相片、每張 20 MB、每天 200 張。開發站已用實際的 bot 驗收通知與上傳；NAS 正式站已確認測試通知、相簿上傳與公開文章通知（2026-12-07）；陌生帳號的回應未在正式站測試（由後端測試涵蓋）。之後是 C4（發訊息給管理員、`/status`、`/search`）。
- **P28 集合拖拉排序**（已上線，2026-12-07，PR #38）：「管理 › 集合與標籤」可以拖拉集合，調整同一層的順序或放進另一個集合，附復原與鍵盤操作；觸控裝置用「編輯」改上層。順序全站共用，工作區、閱讀入口與公開站一致；新集合排在同一層最後。同時修正工作區的集合與標籤清單沒有固定順序的問題。計畫與實作紀錄見 [UI_REDESIGN.md](docs/UI_REDESIGN.md) 10.28 與第 13 節。
- **`start.sh` 資料夾檢查**（已完成，2026-12-07，PR #39）：Knowledge Hub 已經在另一個資料夾安裝時，`start.sh` 停止並顯示網站的資料夾，避免在錯的資料夾執行後，網站改用空的資料庫。操作見 [DEPLOY.md〈更新〉](docs/DEPLOY.md#更新)。
- **P29 封面完整顯示與自訂範圍**（已完成，待合併，`p29-cover-fit`）：卡片封面改成 4:3。預設「自動」，會裁掉太多的圖片顯示整張並加模糊背景；作者也可以在「資訊」分頁用「自訂範圍」拖拉選取要顯示的區域，比例固定 4:3，原圖不變。一個遷移。計畫與實作紀錄見 [UI_REDESIGN.md](docs/UI_REDESIGN.md) 10.29 與第 13 節。
- **之後**：M7b 排程備份與異地備份；授權方式與贊助連結；清理開發站的示範資料與測試帳號；UI 測試腳本搬進 repo；Passkey（延後）；獨立網域的預覽站（只有安全關卡失敗時才需要）。

## 已完成

- **M0 基礎架構**（`fc043e8`）。Docker Compose、Django、Vue、PostgreSQL、Nginx、健康檢查與 CI。
- **M1 帳號與權限**（`905fb57`）。帳號邀請與啟用、密碼登入、角色權限、Google 綁定、TOTP 與復原碼。個人設定與帳號管理採用 PrimeVue Aura。實際 SMTP 寄達與 Google 回呼需使用正式設定驗證。
- **M2 文件管理**（`57b9b38`）。分類與標籤、Markdown／HTML 格式篩選、逐檔批次上傳、指定文件新增版本與下載。舊版檔案保留。Viewer 可閱讀與下載。
- **M3 閱讀、編輯與預覽**（`7ec53a5`）。三種閱讀版型、Monaco 編輯與分割預覽、Mermaid、KaTeX、語法高亮及唯讀任務清單。儲存 Markdown 會新增版本，過期草稿會收到版本衝突提示。本機 30 項後端測試通過，Firefox 已驗證 Markdown 閱讀與分割預覽呈現一致，以及 HTML 沙箱在嵌入和直接開啟時的隔離行為。

HTML 可能引用外部 HTTPS 資源，原本的設計是保留「開啟 HTML 預覽」按鈕，讓使用者選擇何時載入。新介面 `/app/` 改成開啟文件時自動載入，並提供「自動載入」開關，各瀏覽器分別記住設定，關閉後回到按鈕模式（2026-11-24）。可執行預覽目前限本機 HTTP，公開環境的已登入成員可依權限下載附件。對外啟用前仍須完成跨瀏覽器的完整隔離驗收。

## 恢復本機開發

從專案根目錄執行 `docker compose up --build --wait`，然後登入，會進入工作區 `/app/`。開發帳號存在 PostgreSQL 的 `postgres_data`，文件原始檔存在 `document_data`。換電腦後，GitHub 可取得程式碼，原有帳號與文件則需要這兩個資料卷的備份。 [本機工作區](http://localhost:18080/app/) · [環境設定](../README.md)

## M4 版本歷史與還原

文件頁已有版本清單、舊版閱讀與原始檔下載、Monaco 雙版比較，以及 Admin 和 Editor 的還原功能。還原會建立新版本，記錄操作者、還原來源、原先的目前版本和新版本。相同基準的併發還原只接受一筆。33 項後端測試通過，儲存檢查已核對本機版本檔案。 [里程碑計畫](docs/IMPLEMENTATION_PLAN.md#m4--version-history)


## M5 搜尋與回收桶

知識總覽可依標題、分類、標籤及目前版本正文搜尋。中文支援連續字串搜尋，HTML 索引會略過腳本與樣式。回收桶可還原文件與全部版本。永久刪除僅限 Admin，需輸入完整標題，並保留稽核及可重試的清理工作。37 項後端測試通過。 [M4 驗收](https://github.com/ansonku/knowledge-hub/actions/runs/45165226728)


## M6 文章公開與未登入閱讀

既有與新文章預設 Private。Admin 可確認指定版本後發布，首頁與 `/library/` 共用知識總覽，訪客可搜尋與閱讀公開文章。後續內部更新維持未發布狀態，直到 Admin 發布新版。下架或移入回收桶會讓舊公開網址回傳 404。從回收桶還原後維持 Private。公開 HTML 採靜態閱讀版。39 項 Django 測試已通過。Firefox 已驗證 Admin 發布 v2 後，訪客可在無痕視窗從首頁閱讀，且下架後舊網址及 API 立即回傳 404。首頁改版後已再驗證兩個入口的公開搜尋，以及 Visitor、Viewer 與 Admin 的介面。 [M6 實作計畫](docs/IMPLEMENTATION_PLAN.md#m6--article-publication-and-anonymous-reading)

## 整站介面改版

知識總覽以搜尋為主，窄螢幕可展開格式與標籤篩選，並移除已套用的條件。登入後保留「公開／私人」狀態標籤。公開與會員閱讀頁共用樣式，Markdown 標準版的目錄可在窄螢幕收合。登入、個人設定、帳號管理、版本歷史與回收桶共用頁首及主要操作樣式。

39 項 Django 測試通過。Firefox 已在 500、768、1280 px 驗證文章清單、篩選、目錄、鍵盤導覽與角色權限，並確認 OBMF 公開文章的 MMIO SVG 和 GPIO 50 欄圖在窄螢幕可讀。 [介面改版提交](https://github.com/ansonku/knowledge-hub/commit/a239409)

## 介面改版（P1–P5 完成，待合併）

P3 公開知識站、P4 個人設定、成員管理、集合與標籤、稽核紀錄、系統狀態都已完成，舊介面已移除，`/` 依登入狀態導向 `/app/` 或 `/articles/`。P5 完成站台名稱與集合色標、貼邊三欄的公開入口網站（多層集合）、登入頁改版、成員閱讀入口 `/read/`，以及匿名、不記身分的公開熱門文章。後端 80 項測試通過，各頁面以 Playwright 驗證。`ui-redesign` 分支待開 PR 合回 `main`。

以下為早期紀錄：工作區、公開知識站與管理主控台分開設計，在 `ui-redesign` 分支以 `/app/` 路由與現有介面並存開發。P1 已完成：設計 token 與自帶字型、三欄工作區框架、文件清單、文件頁與 Inspector（資訊、版本時間軸與還原、Admin 公開狀態與落後版本），以及可分享的版本比較頁。舊介面與後端未變更。P2 也已完成（首頁、指令面板、上傳匣、批次操作、收藏與最近閱讀、活動紀錄、回收桶、深色模式），後端新增 3 個 model 與 8 項測試，並以 Playwright 完成驗證；P1 已於 2026-11-24 以三種寬度與四種角色完成自動截圖驗證並修正發現的版面問題。討論結論、實作紀錄與分期見 [UI 改版規劃](docs/UI_REDESIGN.md)。

NAS 部署與安全強化順延為 M7，於介面改版完成後進行。 [M7 實作計畫](docs/IMPLEMENTATION_PLAN.md#m7--nas-deployment-and-hardening)
