# M7 NAS 部署計畫

狀態（2026-12-01）：M7.0–M7.2 已由 PR #24 合併（部署方式修訂為預先建好的映像檔）；M7.3 已完成，NAS 以 `start.sh` 部署 `main`（`e0c02c9`，含 P26、P27），Cloudflare 路由、首次設定與上線驗收都已完成，正式站上線。接下來是備份（M7a 手動、M7b 排程）。

本文件只寫通用的做法。實際主機的位址、路徑、版本與其他服務屬於部署者自己的環境資訊，不放進 repo；路徑與密鑰只放在 NAS 上的 `.env`。

## 目標

把知識中心部署到 NAS，透過主機上既有的 cloudflared，以 `https://hub.example.org` 對外服務。NAS 上只放一個 `compose.yaml`、一個 `.env` 和一個 `start.sh`：第一次執行 `start.sh` 就完成安裝，之後每次更新也只執行它。

## 做法：預先建好的映像檔

- **映像檔由 GitHub Actions 建置**。推到 `main` 且測試通過後，建好 backend 與 nginx 兩個映像檔，推到 GitHub Container Registry（GHCR）：
  - `ghcr.io/ansonku/knowledge-hub-backend`、`ghcr.io/ansonku/knowledge-hub-nginx`
  - 標籤：`main`（最新）與 `sha-<commit 前 12 碼>`（固定版本，回滾用）
  - 映像檔帶 `org.opencontainers.image.revision` 標籤，`start.sh` 用它顯示目前跑的是哪個 commit
  - repo 是公開的，映像檔也設為公開，NAS 不需要登入 GHCR。映像檔裡只有程式碼，沒有任何密鑰
  - 先只建 `linux/amd64`；2026-12-12 起也建 `linux/arm64`（給 ARM 的 VPS），兩種都用原生的 runner 建置，再合併成同一個標籤
- **NAS 上不放原始碼、也不建置**。NAS 只需要 Docker、Compose v2.24.4 以上與 `curl`，省下在 NAS 上建置前端所需的記憶體。
- **NAS 用獨立的 compose 檔**（`deploy/nas/compose.yaml`），用 `image:` 而不是 `build:`。開發環境的 `compose.yaml` 不變。兩份檔案的環境變數清單要保持一致，CI 會用 NAS 的 compose 檔實際啟動一次來檢查。
- **可以放進 Dockge**。`compose.yaml` 與 `.env` 就是一個標準的 stack，Dockge 可以用來看狀態和日誌。更新請用 `start.sh`，因為它會先匯出資料庫，Dockge 的更新按鈕不會。
- **cloudflared 沿用 NAS 上既有的**，不新增第二個。cloudflared 能連到主機的 127.0.0.1 時（主機服務，或用 `host` 網路的容器），Cloudflare 後台把網域指到 `http://localhost:18080`。

## NAS 目錄配置

所有東西放在同一個資料夾，例如 `/path/to/knowledge-hub`。compose 檔裡的路徑都是相對於這個資料夾：

```
<資料夾>/
├── compose.yaml   從 repo 的 deploy/nas/ 下載
├── start.sh       從 repo 的 deploy/nas/ 下載
├── .env           start.sh 第一次執行時產生（600），之後你填 SMTP 與 Google OAuth
├── postgres/      資料庫（uid 70，700）
├── documents/     文件、圖片、影片（uid 999、群組 2101，700；videos/ 為 750）
└── backups/       每次更新前的資料庫匯出與部署紀錄（root，700）
```

`documents/` 底下的結構見 [ARCHITECTURE.md 的 File storage](ARCHITECTURE.md#file-storage)：`versions/` 放 Markdown 與 HTML 的每個版本，`images/` 放圖片與縮圖，`videos/` 放影片，檔名一律是 id。`documents/` 與 `postgres/` 要一起備份。

## start.sh

在 NAS 上以 `sudo ./start.sh` 執行，重複執行是安全的：

1. 檢查 Docker 與 Compose 版本。
2. 建立 `postgres/`、`documents/`、`documents/videos/`、`backups/`，設好擁有者與權限；已存在的不動。`start.sh` 必須以 root（sudo）執行。
3. 沒有 `.env` 時產生一份：資料庫密碼、`DJANGO_SECRET_KEY`、`MFA_ENCRYPTION_KEY` 用 `openssl` 產生（沒有 `openssl` 時用 `/dev/urandom`），並詢問公開網址（非互動執行時用 `HUB_PUBLIC_ORIGIN` 提供）。產生後提醒你另外保存 `MFA_ENCRYPTION_KEY`，以及之後可以補填 SMTP 與 Google OAuth。已經有 `.env` 就不動，只在缺少 `HUB_VERSION` 時補上 `HUB_VERSION=main`。
4. 資料庫在執行時，先 `pg_dump` 到 `backups/pre-deploy-<時間>.sql.gz`（保留 10 份）。
5. `docker compose pull`（失敗時停下來，目前的服務不變動，並提示版本不存在或 GHCR 套件尚未公開這兩個常見原因），然後 `up -d --wait`，再呼叫 `http://127.0.0.1:<HUB_PORT>/api/health`。
6. 成功後印出目前的版本（commit），並記一行到 `backups/deploy-history.log`（時間、`HUB_VERSION`、commit、映像檔 digest）。失敗就印出最近的日誌，並列出上一個成功的版本與回滾方式。

其他用法：`sudo ./start.sh status`（版本、服務狀態、最近幾次部署）、`sudo ./start.sh stop`。

**版本與回滾**：`.env` 的 `HUB_VERSION` 預設 `main`，每次 `start.sh` 都會拉最新版。回滾時把它改成 `deploy-history.log` 裡上一版的 `sha-…`，再執行 `start.sh`；要恢復跟隨最新版就改回 `main`。如果新版本帶有資料庫遷移，換回舊程式不會還原資料庫，需要的話用 `backups/` 的匯出還原（還原前先確認資料）。

**compose.yaml 本身的更新**：這個檔案很少變。變動時在 PR 說明裡註明，到 NAS 上重新下載即可。

## 真實 IP 與 HTML 預覽

- cloudflared 經 Docker 的埠轉發連進 nginx，nginx 看到的來源是專案網路的閘道。NAS 的 compose 檔把專案網段固定下來（`HUB_SUBNET`，預設 `172.31.250.0/24`，不能和其他 Docker 網路重疊）。
- nginx 映像檔內建一個啟動腳本：設定了 `HUB_REAL_IP_FROM` 才產生 realip 設定，只信任來自這個網段的 `CF-Connecting-IP`；沒設定（開發環境）就不啟用。`X-Hub-Client-IP` 因此是訪客的真實 IP，登入限速、稽核紀錄、首次設定與熱門文章都靠它。
- NAS 的 compose 檔強制 `LOCAL_HTML_PREVIEW=false`。另外程式在 `PUBLIC_ORIGIN` 是 https 時也一律停用可執行預覽。

## 子階段

| 子階段 | 內容 |
|---|---|
| M7.0 NAS 現場確認 | 已完成（2026-11-30）。結果記在部署者自己的筆記，不進 repo。 |
| M7.1 映像檔發布 | • nginx 映像檔加上 realip 啟動腳本（依 `HUB_REAL_IP_FROM` 決定是否啟用）<br>• 兩個映像檔加上 OCI 標籤（revision、source）<br>• CI：現有的測試 job 通過後，在 `main` 的 push 上建置並推送兩個映像檔到 GHCR（`main` 與 `sha-…` 標籤）；workflow 只在這個 job 拿 `packages: write` 權限 |
| M7.2 NAS 套件 | • `deploy/nas/compose.yaml`：三個服務用 GHCR 映像檔、相對路徑的 bind mount、`restart: unless-stopped`、日誌輪替（10 MB × 3）、只綁 `127.0.0.1:${HUB_PORT}`、固定網段、強制關閉 HTML 預覽<br>• `deploy/nas/start.sh`：見上<br>• CI：每次 push 比對兩份 compose 檔的 backend 環境變數清單；在 `main` 上用剛發布的映像檔，以 `deploy/nas/` 的檔案在空資料夾跑 `start.sh`（首次安裝與第二次更新），確認健康檢查、版本、部署前匯出與真實 IP<br>• `docs/docs/DEPLOY.md` 改寫成新的步驟<br>• 移除前一版做法的 `compose.prod.yaml`、`.env.prod.example`、`nginx/realip.conf.template`、`scripts/deploy.sh`、`scripts/nas-release.sh`、`scripts/nas-init.sh` |
| M7.3 首次上線與驗收 | 已完成（2026-12-01）。在 NAS 的資料夾下載 `compose.yaml` 與 `start.sh`，執行 `sudo ./start.sh`，在一小時內走完首次設定精靈建立管理員、把影片上限改為 100 MB，在 Cloudflare 後台設定路由，然後逐項驗收（見下）。 |

## 驗證

- **開發機（M7.1、M7.2）**：本機建置兩個映像檔並標成 GHCR 的名稱，在暫存資料夾用 `deploy/nas/` 的檔案跑 `start.sh`：首次安裝產生 `.env` 與目錄、健康檢查、帶 `CF-Connecting-IP` 時記錄的是該 IP、HTML 預覽為關閉、Cookie 帶 `Secure`；第二次執行時有部署前匯出、資料還在；改 `HUB_VERSION` 回滾。開發環境的 `compose.yaml` 不設 `HUB_REAL_IP_FROM`，確認 nginx 照常啟動。跑完刪除容器、映像檔與暫存資料夾。後端既有測試全部通過。
- **CI**：同上的首次安裝與更新流程，每次 `main` 的 push 都跑。
- **NAS（M7.3）**：
  - 從公開網域登入、登出；Google 登入回呼（要先在 Google Cloud Console 加上正式的 redirect URI）
  - 寄出邀請信並完成啟用（SMTP 實際寄達）
  - 稽核紀錄顯示的是訪客真實 IP，不是 Docker 閘道
  - 回應標頭：Cookie 帶 `Secure`、CSRF 正常、HTML 預覽回應不可執行
  - `ss -ltn` 確認 18080 只綁 127.0.0.1；資料庫與 Django 沒有對外埠
  - NAS 重新開機後服務自動恢復
  - 上傳 Markdown、HTML、圖片與一支 100 MB 以下的影片

## 決定（2026-11-30）

1. **HTML 預覽：正式站先關閉。** 程式已經內建：`PUBLIC_ORIGIN` 是 https 時，可執行預覽一律停用，HTML 文件改顯示靜態版、成員可下載原始檔。NAS 的 compose 檔也強制關閉。獨立網域的預覽站之後另開階段。（後來由 P27 取代：HTML 可在正式站以「靜態版／互動版」與網站總開關控制執行，通過安全關卡，見 [ARCHITECTURE.md](ARCHITECTURE.md)。）
2. **資料：不搬，NAS 從空的網站開始，走首次設定精靈。** 開發站的示範資料、分頁假資料與測試帳號都不會帶過去。
3. **影片上限：正式站設為 100 MB。** Cloudflare 免費方案單一請求最多 100 MB，預設的 200 MB 從公開網域上傳會失敗。首次設定完成後在管理中心調整，不改程式；之後需要大影片再做分段上傳。
4. **部署方式：預先建好的映像檔加上 NAS 上的 `start.sh`**（2026-11-30 修訂）。取代原本「從開發機用 `git archive` 推送、在 NAS 上建置」的做法（M7.1 `cab0d09`、M7.2 `e8b0dda`、`7588350`），因為 NAS 上要放的東西更少、不必在 NAS 上建置前端、可以用 Dockge 管理，日常更新也不需要從開發機連線。`sudo` 只在 NAS 上執行 `start.sh` 時輸入。

## 部署前的外部設定

這些由部署者自己完成，帳號密碼不經過開發機或 repo：

- GitHub：第一次發布映像檔後，把兩個 GHCR 套件設為公開（套件預設是私人的）。
- Cloudflare 後台：在 tunnel 新增 `hub.example.org → http://localhost:18080` 的路由。
- Google Cloud Console：加上正式的 OAuth redirect URI。
- NAS 的 `.env`：填入 SMTP 與 Google OAuth 的帳號密碼。

## 不納入這次

- 備份與還原（M7a）、排程備份（M7b）：部署完成後接著做，見 [BACKUP_PLAN.md](BACKUP_PLAN.md)。
- 獨立網域的可執行 HTML 預覽。
- 監控與告警（先靠 `restart: unless-stopped` 與健康檢查）。
- 自動更新（例如 Watchtower）：更新前要先匯出資料庫，所以維持手動執行 `start.sh`。
- 讓 backend 改用 NAS 上沒人用的 uid（目前 999 在部分主機上對應系統帳號，風險低，之後視需要處理）。
