# NAS 部署操作說明

NAS 上只放 `compose.yaml`、`start.sh` 和 `.env` 三個檔案。程式以 Docker image 的形式由 GitHub Actions 建好、放在 GHCR，NAS 下載後執行，不需要原始碼也不需要 git。設計與決定見 [M7 NAS 部署計畫](NAS_DEPLOYMENT.md)。

需要：Docker、Docker Compose v2.24.4 以上、`curl`，以及 `sudo`。

本文件不寫任何實際主機的位址或路徑。下面的 `<資料夾>` 換成你在 NAS 上選的資料夾，例如 UGOS Pro 的 `/volume1/docker/<應用名稱>`。

## 資料夾內容

```
<資料夾>/
├── compose.yaml   服務設定（從 repo 下載）
├── start.sh       安裝、更新、狀態、備份與還原（從 repo 下載）
├── .env           設定與密鑰（600），start.sh 第一次執行時產生
├── postgres/      資料庫
├── documents/     文件、圖片、影片（結構見 ARCHITECTURE.md 的 File storage）
├── backups/
│   ├── pre-deploy-*.sql.gz   更新前的資料庫匯出（保留 10 份）
│   ├── deploy-history.log    部署與還原紀錄
│   └── site/                 網站備份（見〈備份與還原〉）
└── documents.before-restore-*/   還原時保留的舊檔案（確認後可以刪除）
```

`documents/` 和 `postgres/` 要一起備份，只有其中一個無法還原；用〈備份與還原〉的方式備份，不要直接複製這兩個資料夾。它們只有容器裡的使用者能讀，用 NAS 的檔案管理員打不開是正常的。

## 首次安裝

1. **GitHub**：第一次發布 image 後，到 GitHub 個人頁的 Packages，把 `knowledge-hub-backend` 與 `knowledge-hub-nginx` 都改成 Public（Package settings → Change visibility）。只要做一次。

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

```
sudo ./start.sh
```

每次執行的順序：

1. 有備份或刪除正在進行時，先等它完成（更新會重新啟動 `backup` 服務）。
2. 資料庫在執行時，先匯出到 `backups/pre-deploy-<時間>.sql.gz`。
3. 下載 `HUB_VERSION` 指定的 image（預設 `main`，也就是最新版）。下載失敗時目前的服務不會變動。
4. 啟動並做健康檢查。成功就把版本記到 `backups/deploy-history.log`；失敗就印出日誌，以及上一次成功的版本與回滾方式。

資料庫遷移在 backend 啟動時自動套用。

可以在 Dockge 裡看這個 stack 的狀態和日誌，但更新請用 `start.sh`，因為 Dockge 的更新按鈕不會先匯出資料庫。

`compose.yaml` 和 `start.sh` 本身很少變動；有變動時 PR 說明會註明，重新下載（〈首次安裝〉步驟 2）即可。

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
```

備份與還原的細節見下一章。

## 備份與還原

每份備份包含資料庫和所有文件、圖片、影片，放在 `backups/site/<名稱>/`。檔案用硬連結做快照：沒有變動的檔案不另外占空間，只有之後從網站刪掉的檔案會因為備份還連著而繼續占用。備份由 `backup` 服務執行，管理中心「系統 › 維護與備份」的「立即備份」和下面的指令用的是同一段程式。設計見 [M7a 備份計畫](BACKUP_PLAN.md)。

- 名稱：`full-<時間>`（管理中心或指令建立，保留最近 7 份）、`pre-restore-<時間>`（還原前自動建立，另外保留最近 3 份）。時間是 NAS 的當地時間。
- **不包含 `.env`**，請另外保存（見〈首次安裝〉步驟 4）。
- 備份時網站照常運作，不停機。
- 還原只能用指令，管理中心的「還原指令」按鈕只是幫你複製指令。

以下都在部署資料夾裡執行。

### 建立備份

```sh
sudo ./start.sh backup
```

- 和管理中心的「立即備份」是同一段程式，結果一樣會出現在管理中心的清單裡（建立方式是「指令」）。
- 畫面逐步顯示進度，完成時印出備份名稱、檔案數、資料庫大小和刪除可釋出的空間。
- 已有備份在進行時，等它完成再開始，不會同時跑兩份。
- 服務沒有在執行（例如 `stop` 之後）時會先提示用 `sudo ./start.sh` 啟動，不會自己啟動網站。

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

### 還原整個網站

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

備份和網站在同一顆硬碟上，硬碟壞了會一起遺失。之後會再做自動的異地備份；在那之前可以手動把一份備份打包複製出去：

```sh
sudo tar -C backups/site -cf /其他磁碟或掛載點/knowledge-hub-full-20261201-153012.tar full-20261201-153012
```

- 打包的是一份完整的備份，大小約等於當時的資料庫＋所有檔案。
- 不要直接用 NAS 的備份或同步工具複製整個 `backups/site/`：多數工具不認得硬連結，每份快照都會變成完整的一份，大小乘上份數。
- `.env` 另外保存，不要放進同一個壓縮檔。

### 在另一台主機（或重灌後）還原

1. 建立新的部署資料夾，放入 repo 的 `deploy/nas/compose.yaml`、`start.sh`，以及**原本的 `.env`**（權限 600）。
2. 執行 `sudo ./start.sh`，它會建立資料夾、以原本的設定啟動一個空的網站。
3. 把備份放進 `backups/site/`：
   ```sh
   sudo tar -C backups/site -xf /某處/knowledge-hub-full-20261201-153012.tar
   ```
4. 執行 `sudo ./start.sh backup-restore full-20261201-153012`。
5. 到 Cloudflare 後台確認路由指向這台主機。

沒有原本的 `.env` 也能還原，但所有人的雙因素驗證都要重設（`MFA_ENCRYPTION_KEY` 不同），所有人也要重新登入。

## 上線驗收

- 從公開網址登入、登出；Google 登入回呼。
- 寄出邀請信並完成啟用（實際寄達）。
- 稽核紀錄顯示的是訪客的真實 IP，不是 Docker 閘道。
- Cookie 帶 `Secure`；HTML 文件顯示靜態版，可執行預覽為關閉。
- NAS 上 `ss -ltn` 只看到 `127.0.0.1:18080`，資料庫與 Django 沒有對外的埠。
- NAS 重新開機後服務自動恢復。
- Cloudflare 的快取規則若有自訂，要略過 `/articles/` 與 `/api/public/`。
- 在管理中心按「立即備份」完成一份，`sudo ./start.sh backup-list` 看得到它；稽核紀錄有「建立備份」。

## 注意

- 不要用 `ps`、`pgrep -a`、`systemctl status` 或不加 `--format` 的 `docker inspect` 查看 cloudflared，這些會印出 tunnel 權杖。
- `.env`、`backups/`（含 `site/` 裡的每一份備份）和 `postgres/` 含有密鑰或完整資料，不要複製到 repo 或分享出去。
- 不要手動修改 `backups/site/` 裡的檔案：快照的檔案和網站的檔案是同一份（硬連結），在備份裡改內容，網站上的也會跟著變。
- 服務執行中不要刪除或搬移 `postgres/`、`documents/`；Docker 會以 root 重新建立空的資料夾。
- 測試 `start.sh` 時：`HUB_PUBLIC_ORIGIN` 可以在第一次執行時直接提供公開網址（不詢問），`HUB_PORT`、`HUB_SUBNET`、`HUB_VERSION` 會寫進新產生的 `.env`，`KM_NO_PULL=1` 跳過下載、使用本機已有的 image。
