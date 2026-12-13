# NAS 部署操作說明

NAS 上只放 `compose.yaml`、`start.sh` 和 `.env` 三個檔案。程式以 Docker image 的形式由 GitHub Actions 建好、放在 GHCR，NAS 下載後執行，不需要原始碼也不需要 git。設計與決定見 [M7 NAS 部署計畫](NAS_DEPLOYMENT.md)。

需要：x86-64（amd64）或 ARM64（aarch64）的 Linux 主機、Docker、Docker Compose v2.24.4 以上、`curl`，以及 `sudo`。同一個 `main` 或 `sha-…` 標籤同時包含兩種架構，Docker 會自動下載對應的版本；ARM64 版是 2026-12-12 才開始發布，更早的 `sha-…` 只有 amd64。

本文件不寫任何實際主機的位址或路徑。下面的 `<資料夾>` 換成你在 NAS 上選的資料夾，例如 `/path/to/knowledge-hub`。

## 資料夾內容

```
<資料夾>/
├── compose.yaml   服務設定（從 repo 下載）：db、backend、backup、messenger、ai、faces、nginx
├── start.sh       安裝、更新、狀態、備份、還原與重設（從 repo 下載）
├── .env           設定與密鑰（600），start.sh 第一次執行時產生
├── postgres/      資料庫
├── documents/     文件、圖片、影片（結構見 ARCHITECTURE.md 的 File storage）
├── backups/
│   ├── pre-deploy-*.sql.gz   更新前的資料庫匯出（保留 10 份）
│   ├── deploy-history.log    部署與還原紀錄
│   └── site/                 網站備份（見〈備份與還原〉）
├── state/         backup 服務與網站共用的狀態：維護中的旗標、上一次還原或重設的結果
└── documents.before-restore-*/、documents.before-reset-*/   用指令還原或重設時保留的舊檔案（確認後可以刪除）
```

人臉辨識的模型不在這個資料夾，而是在 Docker 的 volume `ai_models` 裡（見〈人臉辨識〉）。

`documents/` 和 `postgres/` 要一起備份，只有其中一個無法還原；用〈備份與還原〉的方式備份，不要直接複製這兩個資料夾。它們只有容器裡的使用者能讀，用 NAS 的檔案管理員打不開是正常的。

## 首次安裝

1. **GitHub**：第一次發布 image 後，到 GitHub 個人頁的 Packages，把 `knowledge-hub-backend`、`knowledge-hub-nginx` 與 `knowledge-hub-ai` 都改成 Public（Package settings → Change visibility）。只要做一次。可以在沒有登入 GHCR 的主機上執行 `docker pull ghcr.io/<帳號>/knowledge-hub-ai:main`，確認不需要登入就能下載。本 repo 的三個套件都已經公開。

2. **下載兩個檔案**到 NAS 的資料夾：

   ```
   cd <資料夾>
   curl -fsSLO https://raw.githubusercontent.com/ansonku/knowledge-hub/main/deploy/nas/compose.yaml
   curl -fsSLO https://raw.githubusercontent.com/ansonku/knowledge-hub/main/deploy/nas/start.sh
   chmod +x start.sh
   ```

3. **第一次執行**：

   ```
   sudo ./start.sh
   ```

   它會建立 `postgres/`、`documents/`、`backups/` 並設好權限，詢問公開網址（例如 `https://hub.example.org`）後產生 `.env`，密鑰都在 NAS 上產生；接著下載 image、啟動並做健康檢查。

4. **保存 `MFA_ENCRYPTION_KEY`**：把 `.env` 裡這一行另外存到安全的地方（例如密碼管理器）。遺失它，所有人的雙因素驗證都要重設。

5. **Cloudflare Tunnel**：在 Cloudflare 後台的 tunnel 新增公開主機名稱，服務指向 `http://localhost:18080`（`.env` 的 `HUB_PORT`）。cloudflared 要能連到 NAS 的 127.0.0.1：主機上的服務，或用 `host` 網路的容器都可以。

6. **首次設定精靈**：用公開網址開啟網站，建立管理員。精靈在啟動後開放一小時；超過時間要輸入設定碼，用這個指令查看：

   ```
   sudo docker compose exec backend cat /var/lib/knowledge-hub/documents/setup-code.txt
   ```

   完成後建議在管理中心把影片上限設為 100 MB（Cloudflare 免費方案單一請求的上限）。

7. **SMTP 與 Google 登入**（可以之後再做）：編輯 `.env` 填入 SMTP 與 Google OAuth，再執行一次 `sudo ./start.sh`。沒有 SMTP 時邀請信不會寄出。Google 登入要在 Google Cloud Console 加上 `https://<公開網址>/accounts/google/login/callback/` 作為 redirect URI。

`.env` 的 `HUB_SUBNET` 不能和 NAS 上其他 Docker 網路重疊；可以用 `sudo docker network inspect $(sudo docker network ls -q) --format '{{.Name}} {{range .IPAM.Config}}{{.Subnet}}{{end}}'` 查看已用的網段。

## 更新

先切換到安裝時的資料夾，再執行：

```
cd <資料夾>
sudo ./start.sh
```

在別的資料夾執行時，`start.sh` 會停止並顯示網站的資料夾，不會變更任何東西（`status` 和 `stop` 不受限制）。要把網站搬到另一個資料夾，先在原本的資料夾執行 `sudo ./start.sh stop`，搬移整個資料夾（包含 `.env`）後再執行 `sudo ./start.sh`。

每次執行的順序：

1. 有備份或刪除正在進行時，先等它完成（更新會重新啟動 `backup` 服務）。
2. 資料庫在執行時，先匯出到 `backups/pre-deploy-<時間>.sql.gz`。
3. 下載 `HUB_VERSION` 指定的 image（預設 `main`，也就是最新版）。下載失敗時目前的服務不會變動。
4. 啟動並做健康檢查。成功就把版本記到 `backups/deploy-history.log`；失敗就印出日誌，以及上一次成功的版本與回滾方式。

資料庫遷移在 backend 啟動時自動套用。

可以在 Dockge 裡看這個 stack 的狀態和日誌，但更新請用 `start.sh`，因為 Dockge 的更新按鈕不會先匯出資料庫。

`compose.yaml` 和 `start.sh` 本身很少變動；有變動時 PR 說明會註明，重新下載（〈首次安裝〉步驟 2）即可。

**`start.sh` 說明架構不符（2026-12-12）**：image 沒有這台主機的架構時，`start.sh` 會直接說明，不再提示去檢查套件是否公開。重新下載 `start.sh` 才會有，不下載也能照常更新；`compose.yaml` 沒有變動。

**更新到含自動備份的版本（M7b B1，2026-12-13）時**：`compose.yaml`、`start.sh` 與 `.env` 都沒有變動，直接執行 `sudo ./start.sh`。更新後自動備份是關閉的，照〈自動備份〉開啟。

**更新到含留言的版本（L1–L5，2026-12-13）時**：`compose.yaml`、`start.sh` 與 `.env` 都沒有變動，直接執行 `sudo ./start.sh`。更新後留言是關閉的，要用時照〈留言〉開啟。「公開站有新留言」的 Telegram 通知預設是開的，開放留言後才會有訊息。

**更新到含人臉辨識的版本（AI 服務 F1–F5，2026-12-09）時**：`compose.yaml` 多了 `ai` 與 `faces` 兩個服務和 `ai_models` volume，所以這一次要先重新下載 `compose.yaml`，再執行 `sudo ./start.sh`。`start.sh` 沒有變動。更新後人臉辨識是關閉的，要用時照〈人臉辨識〉開啟。

**`start.sh` 加上資料夾檢查（2026-12-07）**：重新下載 `start.sh` 才會有這個檢查，`compose.yaml` 沒有變動。下載前先切換到安裝時的資料夾。

**更新到含 Telegram 通知的版本（C1、C3）時**：`compose.yaml` 多了 `messenger` 服務（掛載 `documents/`），backend 多了 `TELEGRAM_BOT_TOKEN`，所以這一次要先重新下載 `compose.yaml`，再執行 `sudo ./start.sh`。`start.sh` 沒有變動。之後照〈Telegram 通知〉設定。

**更新到含重設與網頁還原的版本（M7c）時**：`compose.yaml` 的 backend 多了 `state/` 的唯讀掛載、`start.sh` 多了 `reset` 並會建立 `state/`，所以這一次也要先重新下載兩個檔案，再執行 `sudo ./start.sh`。

**更新到含備份功能的版本（M7a）時**：`compose.yaml` 多了 `backup` 服務、`start.sh` 多了備份指令，所以這一次要先重新下載兩個檔案，再執行 `sudo ./start.sh`。它會把 `backups/` 的權限改成 711、建立 `backups/site/`。

## 回滾

1. `sudo ./start.sh status` 或 `deploy-history.log` 找到上一個成功版本的 `revision`。
2. 把 `.env` 的 `HUB_VERSION` 改成 `sha-<revision>`，例如 `HUB_VERSION=sha-0123456789ab`。
3. `sudo ./start.sh`。

`HUB_VERSION` 固定在某個 `sha-…` 時，之後的 `start.sh` 不會自動換版；要恢復跟隨最新版就改回 `main`。

如果新版本帶有資料庫遷移，換回舊程式不會還原資料庫，舊程式遇到新的資料表結構可能出錯。需要時用更新前的匯出還原資料庫：`sudo ./start.sh backup-restore backups/pre-deploy-<時間>.sql.gz`（見〈備份與還原〉）。還原會覆蓋匯出之後新增的資料，還原前會先自動備份目前的狀態。

## 其他指令

```
sudo ./start.sh status   # HUB_VERSION、目前的 commit、服務狀態、最近 5 次部署
sudo ./start.sh stop     # 停止服務；資料留在資料夾裡
sudo ./start.sh backup                  # 建立備份
sudo ./start.sh backup-list             # 列出備份
sudo ./start.sh backup-delete <名稱>    # 刪除備份
sudo ./start.sh backup-restore <名稱>   # 還原
sudo ./start.sh backup-export <名稱> <資料夾>   # 把一份備份打包到 NAS 以外
sudo ./start.sh backup-import <檔案.tar>        # 放回匯出的備份
sudo ./start.sh reset                   # 重設網站，回到首次設定
```

備份與還原見下一章，重設見〈重設網站〉。

## 備份與還原

每份備份包含資料庫和所有文件、圖片、影片，放在 `backups/site/<名稱>/`。檔案用硬連結做快照：沒有變動的檔案不另外占空間，只有之後從網站刪掉的檔案會因為備份還連著而繼續占用。備份由 `backup` 服務執行，管理中心「系統 › 維護與備份」的「立即備份」和下面的指令用的是同一段程式。設計見 [M7a 備份計畫](BACKUP_PLAN.md)。

- 名稱：`full-<時間>`（管理中心或指令建立，保留最近 7 份；自動備份也用這個名稱，份數另外設定）、`pre-restore-<時間>`（還原前自動建立）、`pre-reset-<時間>`（重設前自動建立），後兩種各自另外保留最近 3 份。時間是 NAS 的當地時間。用 `backup-import` 匯入的備份不算在這些份數裡，也不會自動刪除。
- **不包含 `.env`**，請另外保存（見〈首次安裝〉步驟 4）。
- 備份時網站照常運作，不停機。
- 還原可以在管理中心按「還原」（見〈從管理中心還原〉），也可以用指令；網站打不開時只能用指令。

以下的指令都在部署資料夾裡執行。

### 建立備份

```sh
sudo ./start.sh backup
```

- 和管理中心的「立即備份」是同一段程式，結果一樣會出現在管理中心的清單裡（建立方式是「指令」）。
- 畫面逐步顯示進度，完成時印出備份名稱、檔案數、資料庫大小和刪除可釋出的空間。
- 已有備份在進行時，等它完成再開始，不會同時跑兩份。
- 服務沒有在執行（例如 `stop` 之後）時會先提示用 `sudo ./start.sh` 啟動，不會自己啟動網站。

### 自動備份

管理中心「系統 › 維護與備份」的「自動備份」可以選每天、每週或每月，以及時間（主機的時鐘）。預設關閉。

- 內容和最新一份備份相同時會略過，頁面顯示「已檢查」。登入、瀏覽次數和稽核紀錄不算變動。
- 主機當時沒開機，會在下次啟動後補做一次。失敗時一小時後再試，最多三次。
- 保留份數可以選 1–30 份，預設 3 份；手動備份另外計算，保留最近 7 份。
- 已綁定 Telegram 的管理員會收到備份失敗，以及太久沒有成功備份的通知。
- **備份仍然在同一台主機上**，硬碟壞了會一起遺失；另外照〈把備份放到 NAS 以外的地方〉存一份。

### 列出備份

```sh
sudo ./start.sh backup-list
```

印出像這樣的表格（最新的在上面），以及合計占用與磁碟剩餘：

```
名稱                           建立方式     版本       資料庫    檔案               刪除可釋出
full-20261201-153012           管理中心     e0c02c9    4.2 MB    1284 個，2.3 GB    18 MB
full-20261201-091544           指令         e0c02c9    4.1 MB    1279 個，2.3 GB    6 MB
pre-restore-20261130-210233    還原前自動   5696fcf    3.8 MB    1251 個，2.2 GB    2.2 GB

更新前的資料庫匯出：backups/pre-deploy-*.sql.gz 共 10 份，最新 20261130-183501
還原前保留的檔案：documents.before-restore-20261130-210233/
```

### 刪除備份

也可以在管理中心刪除（要輸入完整名稱）。

```sh
sudo ./start.sh backup-delete full-20261201-091544
```

- 顯示刪除可釋出的空間，要求再輸入一次備份名稱確認；名稱不對就不刪。
- 進行中的備份不能刪。
- 不能用這個指令刪 `pre-deploy-*.sql.gz`；那些由 `start.sh` 自動保留 10 份。

### 從管理中心還原

在「系統 › 維護與備份」的備份清單按「還原」：輸入備份名稱、重新驗證身分（有雙因素的輸入驗證碼，沒有的輸入密碼），然後由 `backup` 服務在網站上直接執行，不停容器：

1. 檢查備份是否完整、是否比目前的程式新（太新會停下來，什麼都不動）。
2. 網站進入維護模式：所有人看到維護頁，API 回 503。
3. 建立 `pre-restore-<時間>`，再重建資料庫、匯入備份、換回檔案、套用資料庫遷移。
4. 清掉所有登入，結束維護。按下的人登入後，備份區塊最上方會顯示結果。

任何一步失敗，都會自動用剛做的 `pre-restore` 換回原狀，並在結果寫明原因；`backup` 服務在中途重新啟動時也一樣。這台主機的雙因素密鑰解不開備份裡的驗證器時（例如備份來自另一台主機），會清掉所有人的驗證器並在結果說明。

### 用指令還原整個網站

```sh
sudo ./start.sh backup-restore full-20261201-153012
```

會依序：

1. **檢查備份**：`manifest.json` 存在、`db.sql.gz` 的 SHA-256 相符且 gzip 完整、`documents/` 的檔案數和 manifest 一致。有問題就停止，什麼都不動。
2. **檢查版本**：比對備份裡的資料庫遷移和目前程式的遷移。
   - 備份比目前**舊**：可以，網站啟動時會自動升級資料庫。
   - 備份比目前**新**（備份裡有目前程式不認得的遷移）：停止，並說明先把 `.env` 的 `HUB_VERSION` 改成備份的 `sha-<commit>`，執行 `sudo ./start.sh`，再還原。
3. **確認**：列出備份的時間、建立者、程式版本，以及「備份之後新增的文件、成員和設定都會消失，所有人要重新登入」，要求輸入完整的備份名稱。
4. **先備份目前的狀態**：建立 `pre-restore-<時間>`。這一步失敗（例如磁碟不足）就停止。
5. **停止網站**：停掉 `nginx`、`backend`、`backup`，資料庫繼續執行。
6. **還原資料庫**：刪掉並重建資料庫，再匯入 `db.sql.gz`（`psql -v ON_ERROR_STOP=1`，出錯就停）。
7. **換回檔案**：目前的 `documents/` 改名成 `documents.before-restore-<時間>/`（不刪除），再從備份用硬連結建立新的 `documents/`，權限照 `start.sh` 的設定。
8. **啟動與檢查**：啟動所有服務、做健康檢查，執行 `check_document_storage`，印出缺少的檔案與多出的檔案數量，並記一行到 `backups/deploy-history.log`。

- 要還原的那份備份不會因為這次新建的 `pre-restore` 而被保留規則刪掉（還原 `pre-restore-*` 時也安全）。
- 服務沒有在執行時（例如上次還原失敗後），會先自動啟動再開始。
- 確認的名稱從標準輸入讀，所以腳本也能用：`echo full-20261201-153012 | sudo ./start.sh backup-restore full-20261201-153012`。`backup-delete` 相同。

任何一步失敗，畫面都會印出目前停在哪裡，以及怎麼回到還原前：

```sh
sudo ./start.sh backup-restore pre-restore-<時間>
```

失敗時如果檔案已經換到一半，`documents/` 會自動換回還原前的檔案；資料庫則用上面的指令還原。網站停著也沒關係，這個指令會先啟動它。實測：匯入的資料庫有錯時，網站停在「還原資料庫」這一步，執行上面的指令會先啟動網站，再完整換回還原前的狀態。

還原成功、確認網站正常之後，可以刪掉保留的舊檔案（它多半是硬連結，占的空間通常不大）：

```sh
sudo rm -rf documents.before-restore-<時間>
```

### 只還原資料庫（回滾用）

```sh
sudo ./start.sh backup-restore backups/pre-deploy-20261130-183501.sql.gz
```

- 給「更新後想回到更新前」的情況，搭配把 `HUB_VERSION` 改回上一版（見〈回滾〉）。
- 一樣會先建立 `pre-restore-<時間>`、要求確認，但只換資料庫，`documents/` 不動。之後新增的檔案會變成「沒有資料庫紀錄的檔案」，`check_document_storage` 會列出來，可以用 `--quarantine` 移到隔離區。

### 把備份放到 NAS 以外的地方

備份和網站在同一顆硬碟上，硬碟壞了會一起遺失。把一份備份打包到 USB、另一顆硬碟或其他掛載點：

```sh
sudo ./start.sh backup-export full-20261201-153012 /mnt/usb
```

- 先檢查備份是否完整、目的地空間夠不夠；目的資料夾必須已經存在，而且不能在 `backups/` 裡面。
- 產生 `knowledge-hub-full-20261201-153012.tar` 和 `knowledge-hub-full-20261201-153012.tar.sha256`。大小約等於當時的資料庫加上所有檔案。打包完會再讀一次確認檔案數，失敗時不留下不完整的檔案。
- 用 `.tar`，不壓縮：資料庫匯出已經壓縮過，圖片和影片本身也是壓縮格式。
- 檔案權限 600、擁有者 root。裡面有密碼雜湊和加密過的雙因素密鑰，請放在安全的地方。
- 打包期間管理中心不能同時備份或刪除。
- 管理中心備份清單的「指令」可以複製這行指令。
- `.env` 另外保存，不要和 tar 放在一起。
- 不要直接用 NAS 的備份或同步工具複製整個 `backups/site/`：多數工具不認得硬連結，每份快照都會變成完整的一份，大小乘上份數。
- 之後要核對檔案是否完整：在檔案所在的資料夾執行 `sha256sum -c knowledge-hub-full-20261201-153012.tar.sha256`。

### 放回匯出的備份

```sh
sudo ./start.sh backup-import /mnt/usb/knowledge-hub-full-20261201-153012.tar
```

- 旁邊有 `.sha256` 就先核對，不符就停止；沒有就提醒後繼續。
- 解開前檢查內容：只接受 `backup-export` 產生的格式（一個備份資料夾、只有一般檔案），同名的備份已經存在、空間不夠都會停止，什麼都不變更。
- 放進 `backups/site/` 後執行和還原前相同的完整性檢查，不完整就移除。比目前的程式新的備份會保留，但要先更新程式才能還原。
- 匯入的備份在清單上標示「匯入」，**不算在保留份數裡，也不會自動刪除**；不需要時在管理中心刪除，或 `sudo ./start.sh backup-delete <名稱>`。
- 匯入後就能用管理中心的「還原」、首次設定精靈的「從備份還原」或 `backup-restore` 還原。

### 在另一台主機（或重灌後）還原

1. 建立新的部署資料夾，放入 repo 的 `deploy/nas/compose.yaml`、`start.sh`，以及**原本的 `.env`**（權限 600）。
2. 執行 `sudo ./start.sh`，它會建立資料夾、以原本的設定啟動一個空的網站。
3. 放回備份：`sudo ./start.sh backup-import /某處/knowledge-hub-full-20261201-153012.tar`。
4. 二選一：
   - 打開網站，在首次設定精靈選「從備份還原」，輸入設定碼（`sudo docker compose exec backend cat /var/lib/knowledge-hub/documents/setup-code.txt`），選這份備份，最後接手一個管理員帳號。
   - 或執行 `sudo ./start.sh backup-restore full-20261201-153012`，之後用原本的帳號密碼登入。
5. 到 Cloudflare 後台確認路由指向這台主機。

沒有原本的 `.env` 也能還原：雙因素的密鑰不同時，還原會自動清掉所有人的驗證器，大家登入後重新設定；所有人也要重新登入。

## 重設網站

把網站回到剛安裝好的狀態，然後在首次設定精靈決定要「從備份還原」還是「建立新的網站」。

| 清掉 | 保留 |
|---|---|
| 帳號、文件與所有版本、圖片、影片、集合、標籤、公開文章、網站設定、稽核紀錄 | `backups/` 裡的所有備份與匯出、`.env`、程式版本 |

### 從管理中心重設

「系統 › 維護與備份」最下方的「危險操作 › 重設網站…」：輸入網站名稱、重新驗證身分。

- 空間足夠時先自動備份成 `pre-reset-<時間>`，再清空資料庫和檔案（網站在維護模式下進行，不停容器），然後開啟首次設定精靈。
- 磁碟空間不夠做這份備份時，對話框會先警告；要勾選「我了解這次重設沒有備份，無法反悔」才能重設，而且這次沒有 `pre-reset`。
- 按下的人會被登出、直接進到精靈；他的瀏覽器在 30 分鐘內選「從備份還原」不必再輸入設定碼（一次性通行證）。

### 用指令重設

```sh
sudo ./start.sh reset
```

1. 說明會清掉和保留什麼，檢查磁碟空間：夠就會先備份；不夠時警告，要輸入 `skip-backup` 才繼續。
2. 要求輸入網站網址（`.env` 的 `PUBLIC_ORIGIN` 的主機名稱，例如 `hub.example.org`）。
3. 備份成 `pre-reset-<時間>`，停止網站，清空資料庫，目前的 `documents/` 改名成 `documents.before-reset-<時間>/` 保留。
4. 啟動網站，印出**新的設定碼**、網址，以及重設前的備份名稱。
5. 失敗時會說明停在哪一步，以及用 `sudo ./start.sh backup-restore pre-reset-<時間>` 回到重設前。

### 重設之後：首次設定精靈

- **建立新的網站**：和第一次安裝一樣，建立管理員。備份都還在，之後可以在管理中心還原。
- **從備份還原**：
  1. 輸入設定碼（一小時內也要：還原會帶回所有帳號與文件）；剛在管理中心重設的瀏覽器可以略過。
  2. 選一份備份；剛才的 `pre-reset` 排在最上面，每份都顯示成員數、管理員數與文件數（M7c 之前的備份只顯示檔案數）。
  3. 還原，期間顯示進度；失敗時網站維持原狀並說明原因。
  4. **接手管理員**：選備份裡的一位管理員，設定新密碼；手邊沒有他的驗證器時可以一併重設雙因素。其他成員的密碼不變，但所有人都要重新登入。接手會寫進稽核紀錄。

## Telegram 通知

網站出問題（備份失敗、硬碟空間不足、backup 服務停止回應）或有安全事件時，`messenger` 服務用 Telegram 私訊已綁定的管理員。設計見 [通訊模組計畫](MESSAGING_PLAN.md)。

- NAS 只需要能連出到 `api.telegram.org`（HTTPS），不必對外開放任何埠。
- 訊息只放標題、狀態和連結；點連結仍要登入網站。
- 只有管理員能綁定，而且只能綁自己的帳號。不支援群組或頻道。

### 建立 bot

1. 在 Telegram 找 **@BotFather**（名稱旁有藍色勾勾），傳 `/newbot`，依提示輸入顯示名稱與使用者名稱（要以 `bot` 結尾）。使用者名稱不必取得好猜，也不要寫在公開的地方。
2. BotFather 回傳的 **token** 等於 bot 的密碼。不要貼在對話、截圖或 repo 裡；外洩時在 BotFather 傳 `/revoke` 換一組。
3. 建議在 BotFather 用 `/setjoingroups` 關閉「可以被加入群組」；需要的話用 `/setdescription`、`/setuserpic` 設定說明與頭像。
4. **開發站和正式站要用不同的 bot**。同一個 token 同時只能有一個地方接收訊息，共用時兩邊會互相搶訊息，管理中心會顯示「另一個程式正在接收這個 bot 的訊息」。

### 設定 token

二選一：

- **在管理中心**（建議）：「系統 › 通知」的「設定 token…」，貼上 token 並重新驗證身分。網站會先向 Telegram 確認可用，再用 `MFA_ENCRYPTION_KEY` 加密存進資料庫；之後只顯示最後 4 碼，無法讀回。
- **在 `.env`**：加上 `TELEGRAM_BOT_TOKEN=<token>`，再執行 `sudo ./start.sh`。設定了它，管理中心就以它為準、不能修改。

token 跟著資料庫進入備份，但是加密的：把備份還原到 `MFA_ENCRYPTION_KEY` 不同的主機時解不開，那台主機的通知會停用，管理中心提示重新填入，不會去搶原主機的 bot。

### 綁定與測試

1. 「系統 › 通知」按「綁定我的 Telegram」，重新驗證身分。
2. 用手機掃描 QR code，或按「開啟 Telegram」，在 Telegram 按「開始」。連結 10 分鐘內有效、只能用一次。
3. 對話框顯示「已綁定」，bot 也會傳來「綁定完成」。按「送出測試通知」確認收得到。
4. 在同一頁選擇要通知的事件。預設會通知：備份失敗、硬碟空間不足、backup 服務停止回應、有人被設成管理員、有人關閉雙因素驗證、登入連續失敗。

建議在 Telegram 開啟兩步驟驗證（設定 › 隱私與安全）。Telegram 帳號被盜時，在網站按「解除綁定」即可，不必登入 Telegram。

### 用 Telegram 上傳相片到相簿

已綁定的管理員傳相片給 bot，相片會加到相簿（呈現方式是「相簿」的 Markdown 文件）最後面，存成一個新版本。

- **選相簿**：在 Telegram 傳 `/album`，點一本相簿；`/album 關鍵字` 用標題搜尋；按「新相簿…」再回覆名稱，會建立一本新相簿並切換過去，bot 接著詢問版面（跟隨系統預設、齊邊、方格、瀑布流、直列、輪播）。還沒選過時，用「系統 › 通知」設定的**預設相簿**。
- **一本相簿一個區塊**：相片加進文件裡最後一個 `:::gallery` 區塊；還沒有區塊時，在文件最後建立一個，之後的上傳都加進同一個區塊。所以就算把文件改回「文章」，這些相片仍以相簿顯示。
- **傳相片**：一次傳多張會合併成一個版本，bot 只回覆一次，附上相簿的連結。相片的說明文字會成為那張圖片的說明。
- **畫質**：以「相片」方式傳送會被 Telegram 壓縮；要原圖請用「檔案」方式傳送（手機上選「檔案」，再選圖片）。
- **限制**：只收相片（PNG、JPEG、GIF、WebP），影片請從網站上傳；每張 20 MB（Telegram 的限制），也套用網站的圖片上限與儲存空間；每人每天 200 張。
- **管理中心**：「系統 › 通知」的「用 Telegram 上傳相片」可以關閉上傳、設定預設相簿，以及「新相簿…」建立在哪個集合（預設在第一次使用時自動建立「Telegram 上傳」集合）。
- messenger 服務會寫入 `documents/`（和 backend 相同的使用者與權限），所以這個版本的 `compose.yaml` 多了這個掛載。

### 疑難排解

- **「messenger 服務沒有回應」**：`sudo docker compose ps` 確認 `messenger` 有在執行；`sudo docker compose logs --tail 50 messenger` 看原因。重新執行 `sudo ./start.sh` 會重新啟動它。
- **「Telegram 不接受這個 token」**：token 可能已被 `/revoke`，或複製不完整；在 BotFather 用 `/token` 取得目前的 token 再填一次。
- **收得到測試通知，但公開文章時沒有通知**：測試通知不受事件開關影響。在「要通知的事件」打開「公開文章上線或下線」（預設關）；自己公開的文章也要通知自己，再打開「自己做的也通知我」（預設關）。之前的操作不會補送。
- **訊息一直是「重試中」**：NAS 連不到 Telegram。失敗會在 1、5、30 分鐘、2 小時、6 小時後重試，之後標為失敗。
- **陌生人找到 bot**：只會收到一次「這個 bot 不對外開放」，傳的相片和文字都不會被下載或保存；管理中心只顯示則數。
- **相片傳了沒反應**：bot 會在最後一張之後約 3 秒才處理（等同一組的其他相片）；超過一分鐘仍沒有回覆，看 messenger 的日誌。回覆「還沒有選相簿」時先用 `/album` 選一本。

## 留言

公開的文章與相簿可以開放留言：訪客填暱稱就能留言，成員用自己的帳號。預設關閉。設計見 [留言模組計畫](COMMENTS_PLAN.md)。

### 開啟

1. 先確認網站拿得到訪客的真實 IP：「稽核紀錄」裡自己登入的 IP 應該是自己的對外 IP，不是 `172.…`。頻率限制以 IP 計算，拿不到時**所有訪客會共用同一份額度**，很快就沒有人能留言。`compose.yaml` 已經處理好 cloudflared；改用其他反向代理時，nginx 只認 `CF-Connecting-IP`，代理要把它設成訪客的 IP，並覆蓋掉訪客自己送來的值。
2. 管理中心「系統 › 網站設定」的「留言」打開「開放公開站留言」，選擇審核方式，按「儲存」。
3. 不想開放的文章或相簿，在它的「公開」分頁個別關閉；先前的留言仍會顯示。

### 選哪一種審核方式

| 網站的情況 | 建議 |
|---|---|
| 主要是家人、朋友、同事 | **第一次要審核**（預設）：核准一次，之後免審核 |
| 開放給陌生人 | **每則都要審核** |
| 不建議 | 不審核，直接公開：看到不適合的才刪除 |

含網址的訪客留言，不論哪一種都要審核。垃圾留言變多時，先在「防垃圾留言」加封鎖詞；同一個家或公司網路常有多人一起留言時，把「每 10 分鐘最多幾則」調高（預設 3）。

### 審核

- **網站**：「內容 › 留言」可以批次處理，也可以直接在文章下方處理；10 分鐘內能復原。
- **Telegram**：已綁定的管理員會收到通知，待審核的可以直接按「核准」或「刪除」。10 分鐘內超過 5 則時，其餘合併成一則。在網站設定的「留言」或「系統 › 通知」可以關閉。

### 隱私

- 訪客只留下暱稱與內容，不收 email。IP 只以加密後的值暫存來計算頻率，最多一天。
- 訪客的瀏覽器會存一個隨機代碼，用來認出「這是我的留言」；清除瀏覽資料或換瀏覽器後就不能再刪除自己的留言，也要重新審核。
- **Telegram 通知會附上留言內容**（最多 300 字），所以內容會經過 Telegram 的伺服器，也會在網站的訊息紀錄保留 30 天。不想這樣就關閉這個通知。
- 刪除的留言在 24 小時後真正清掉；先前的備份裡仍然有。

### 疑難排解

- **看不到留言區**：確認總開關已打開，而且文章已經公開；沒有公開的文件不顯示留言。
- **訪客看到「留言太頻繁了」**：同一個 IP 的額度用完了，過一陣子會恢復。每個人都遇到時，照〈開啟〉第 1 步檢查真實 IP。
- **訪客都不能留言**：待審核達到上限（預設 200）時會暫停接受，審核後自動恢復。
- **自己留言沒有收到通知**：自己做的預設不通知自己，見「系統 › 通知」的「自己做的也通知我」。
- **Telegram 的按鈕沒有反應**：看「系統 › 通知」的 `messenger` 是否正常；網站要求管理員使用雙因素驗證時，還沒開啟的人不能用按鈕審核。

## 人臉辨識

找出照片裡的臉，管理員標幾張、系統建議其他照片可能是誰，再由管理員確認。只有管理員看得到，不會出現在公開站；所有運算都在主機上，圖片和人臉資料不會送到外部。設計見 [AI 服務計畫](AI_SERVICE_PLAN.md)。

- `ai` 服務：只做運算（找臉、算特徵向量），不對外開埠、不連資料庫、不掛載 `documents/`。
- `faces` 服務：和 backend 同一個 image，唯讀掛載 `documents/`，把待處理的照片由新到舊送給 `ai` 服務、存下臉並建議是誰。

### 開啟

1. 管理中心「系統 › AI」按「開啟」。對話框會說明模型的來源與授權，確認後才開始下載。
2. `ai` 服務下載模型 InsightFace buffalo_l（約 290 MB），並檢查 SHA-256。模型只從程式裡寫死的網址下載，所以主機要能用 HTTPS 連出到 GitHub（`github.com`，以及它轉向的下載網址）。
3. 下載完成後開始處理既有的照片，進度、失敗與重試都在同一頁。之後新上傳的照片會自動排進去。
4. 到工作區側欄的「人物」命名和確認。

連不到 `ai` 服務時仍然會開啟，頁面會提示到主機上執行 `sudo ./start.sh`（多半是沒有重新下載 `compose.yaml`）。

**授權**：InsightFace 的程式碼是 MIT，但它的預訓練模型只限非商業研究用途，商業使用要另外向 InsightFace 取得授權。所以 repo 和 image 都不附模型，由管理員在開啟時下載。

### 資源

- **記憶體**：`ai` 服務上限 1.5 GB（`.env` 的 `AI_MEMORY_LIMIT`，預設 `1536m`）。開發站實測載入模型後約 450 MB、faces 服務約 110 MB。閒置 10 分鐘後卸載模型（`AI_IDLE_SECONDS`，預設 600），沒開啟人臉辨識時只占很少的記憶體。記憶體小的主機不建議開啟。
- **CPU**：ONNX Runtime 只用 CPU，4 個執行緒，會自動用上 AVX2／FMA；不使用內顯或 GPU。image 有 amd64 與 arm64 兩種。ARM 主機沒有 AVX2，ONNX Runtime 改用 ARM 的 NEON 指令。
- **處理速度**：（待正式站處理完一輪後補上每張照片的平均時間）
- **空間**：模型約 290 MB，放在 volume `ai_models`，不在部署資料夾，也不在備份裡；刪掉後重新開啟會再下載。臉的資料在資料庫、臉的小圖在 `documents/`，都跟著備份。

### 疑難排解

- 看兩個服務的狀態與記憶體：`sudo docker compose ps ai faces`、`sudo docker stats --no-stream`。
- 看日誌：`sudo docker compose logs --tail 50 ai`、`sudo docker compose logs --tail 50 faces`。
- 模型下載失敗：確認主機連得到 GitHub，再到「系統 › AI」重試。
- 不再使用：「系統 › AI」的「全部刪除」（要重新驗證身分）會刪掉所有臉與人物；之後重新開啟要從頭處理、重新命名。

## 上線驗收

- 從公開網址登入、登出；Google 登入回呼。
- 寄出邀請信並完成啟用（實際寄達）。
- 稽核紀錄顯示的是訪客的真實 IP，不是 Docker 閘道。
- Cookie 帶 `Secure`；HTML 文件顯示靜態版，可執行預覽為關閉。
- NAS 上 `ss -ltn` 只看到 `127.0.0.1:18080`，資料庫與 Django 沒有對外的埠。
- NAS 重新開機後服務自動恢復。
- Cloudflare 的快取規則若有自訂，要略過 `/articles/` 與 `/api/public/`。
- 在管理中心按「立即備份」完成一份，`sudo ./start.sh backup-list` 看得到它；稽核紀錄有「建立備份」。
- 匯出與匯入：`sudo ./start.sh backup-export <名稱> <NAS 上另一個資料夾>` 產生 tar 與 `.sha256`，`sha256sum -c` 通過；管理中心的「指令」對話框有還原與匯出兩組指令。（不要在正式站匯入或還原。）
- Telegram 通知：建立正式用的 bot、在「系統 › 通知」填 token、綁定、送出測試通知並在手機上收到；用另一個 Telegram 帳號傳訊息給 bot，只得到一次「這個 bot 不對外開放」。
- Telegram 上傳：用 `/album` 選或建立一本相簿，傳一張相片，確認相簿多了一個版本與這張圖片。
- 留言：打開總開關，用手機的行動網路（不登入）在一篇公開文章留言，看到「審核中」；在 Telegram 按「核准」後，重新整理看得到留言；再刪掉這則測試留言。不打算開放留言時略過。
- 人臉辨識：「系統 › AI」開啟後模型下載完成、兩個服務都顯示正常，處理進度有在前進；工作區側欄出現「人物」（只有管理員）。
- M7c：備份清單有「還原」按鈕、頁面最下方有「危險操作」；打開還原與重設對話框，確認要求名稱與重新驗證身分（不要在正式站送出）。`/maintenance/` 在沒有維護時會轉回首頁。

## 注意

- 不要用 `ps`、`pgrep -a`、`systemctl status` 或不加 `--format` 的 `docker inspect` 查看 cloudflared，這些會印出 tunnel 權杖。
- `.env`、`backups/`（含 `site/` 裡的每一份備份）和 `postgres/` 含有密鑰或完整資料，不要複製到 repo 或分享出去。
- 不要手動刪除 `state/` 裡的 `maintenance.json`：它表示還原或重設正在進行；`backup` 服務重新啟動時會自己處理中斷的操作並清掉它。
- 不要手動修改 `backups/site/` 裡的檔案：快照的檔案和網站的檔案是同一份（硬連結），在備份裡改內容，網站上的也會跟著變。
- 服務執行中不要刪除或搬移 `postgres/`、`documents/`；Docker 會以 root 重新建立空的資料夾。
- 測試 `start.sh` 時：`HUB_PUBLIC_ORIGIN` 可以在第一次執行時直接提供公開網址（不詢問），`HUB_PORT`、`HUB_SUBNET`、`HUB_VERSION` 會寫進新產生的 `.env`，`KM_NO_PULL=1` 跳過下載、使用本機已有的 image。
