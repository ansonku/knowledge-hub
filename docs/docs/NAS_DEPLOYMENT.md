# M7 NAS 部署計畫

狀態：計畫已確認（2026-11-30），在 `m7-nas-deploy` 分支開發。每個子階段完成後回報、確認後再 commit。備份（M7a 手動、M7b 排程）另外排在部署之後。

本文件只寫通用的做法。實際主機的位址、路徑、版本與其他服務屬於部署者自己的環境資訊，不放進 repo：主機位址寫在部署者的 `~/.ssh/config`，路徑與密鑰只放在主機上的 `.env`。

## 目標

把知識中心部署到 NAS（UGOS Pro，Debian 12），透過主機上既有的 cloudflared，以 `https://hub.sharegram.cc` 對外服務。之後每次更新只要在開發機執行一行指令。

## 已確定的做法

- **從開發機推送**。NAS 不需要 git，也不需要放 GitHub 權杖。`scripts/deploy.sh` 在開發機用 `git archive` 打包**已 commit 的版本**，傳到 NAS，再用 ssh 在 NAS 上建置並啟動。工作區有未 commit 的變更時拒絕部署。
- **compose 疊加**。`compose.prod.yaml` 疊在 `compose.yaml` 上（`-f compose.yaml -f compose.prod.yaml`），只覆寫正式環境不同的部分，開發與正式共用核心設定（規格 v2.1 的要求）。`compose.prod.yaml` 用 `!override` 換掉 volume、用 `!reset` 移除具名 volume，需要 Compose v2.24.4 以上；M7.1 已在 v2.26 確認能解析 `compose.yaml` 的 volume `subpath` 與這兩個標記。
- **在 NAS 上建置映像檔**。不需要 registry。現有映像檔支援 amd64 與 arm64。
- **cloudflared 沿用 NAS 上既有的**，不新增第二個。它可能是主機服務，也可能是 Docker 容器，部署前要先確認（見 M7.0）。cloudflared 能連到主機的 127.0.0.1 時（主機服務，或用 `host` 網路的容器），Cloudflare 後台把網域指到 `http://localhost:18080`。

## NAS 目錄配置

根目錄由 `.env` 的 `HUB_DATA_DIR` 決定，例如 UGOS Pro 慣用的 `/volume1/docker/<應用名稱>`：

```
${HUB_DATA_DIR}/
├── .env                 權限 600，正式環境的密鑰與設定，不進 git、部署不會覆蓋
├── releases/<commit>/   每次部署解開的程式碼，保留最近 3 版
├── current -> releases/<commit>
├── postgres/            資料庫（bind mount，postgres 容器自己 chown 成 UID 70）
├── documents/           文件、圖片、影片（擁有者 UID 999、群組 GID 2101）
└── backups/             部署前的資料庫匯出，之後 M7a 備份也放這裡
```

根目錄權限 755，資料子目錄 750。compose 專案名稱固定為 `knowledge-hub`（`-p`），所以不論從哪個 `releases/` 目錄啟動，都是同一組容器與資料。

## 子階段

| 子階段 | 內容 |
|---|---|
| M7.0 NAS 現場確認 | 只讀不改。在 NAS 上確認：CPU 架構、Docker 與 Compose 版本、`sudo docker` 是否可用、資料目錄的剩餘空間、18080 埠是否空著、`openssl`／`curl`／`tar` 是否可用、cloudflared 是主機服務還是容器，以及它的網路模式（只用 `systemctl is-active` 和 `docker inspect --format` 讀網路欄位；**不用** `ps`、`systemctl status` 或不加 `--format` 的 `docker inspect`，它們會印出 tunnel 權杖）。結果記在部署者自己的筆記，不進 repo。 |
| M7.1 正式環境設定 | • `compose.prod.yaml`：三個服務改用 `${HUB_DATA_DIR}` 底下的 bind mount（nginx 只掛 `documents/videos` 唯讀）；`restart: unless-stopped`；日誌輪替（json-file，10 MB × 3）；埠維持只綁 `127.0.0.1:18080`；專案的 Docker 網段固定下來<br>• 真實 IP：cloudflared 經 Docker 的埠轉發連進 nginx，nginx 看到的來源是專案網路的閘道。nginx 用 realip 模組，只信任來自 127.0.0.1 與這個閘道的 `CF-Connecting-IP`，`X-Hub-Client-IP` 因此變成訪客真實 IP；登入限速、稽核紀錄、首次設定與熱門文章都靠它<br>• `scripts/nas-init.sh`（在 NAS 上執行）：建立目錄並設好擁有者與權限；`.env` 不存在時才產生（`POSTGRES_PASSWORD`、`DJANGO_SECRET_KEY`、`MFA_ENCRYPTION_KEY` 用 `openssl` 產生，密鑰不離開 NAS），已存在就不動<br>• `.env.prod.example`：列出正式環境要填的項目（`HUB_DATA_DIR`、`PUBLIC_ORIGIN`、`DJANGO_ALLOWED_HOSTS`、SMTP、Google OAuth、`LOCAL_HTML_PREVIEW=false`） |
| M7.2 部署腳本與文件 | • `scripts/deploy.sh [commit]`（開發機）：檢查工作區乾淨 → `git archive` 透過 ssh 解開到 `releases/<commit>/`（已存在就不傳）→ 在 NAS 上以 sudo 執行該版本的 `scripts/nas-release.sh activate`<br>• `scripts/nas-release.sh`（NAS）：資料庫在執行時先 `pg_dump` 到 `backups/pre-deploy-<時間>-<commit>.sql.gz`（保留 10 份）→ `docker compose up -d --build --wait` → 呼叫 `/api/health` → 成功才切換 `current`（原本的變成 `previous`，都是相對連結），失敗就印出日誌並自動改回原本的版本；保留最新 3 版加上 `current` 與 `previous`<br>• `scripts/deploy.sh --rollback [--yes]`：切回 `previous`，回滾前也先匯出。目前版本比上一版多了資料庫遷移時，列出遷移並要求加 `--yes` 確認，因為回滾程式不會還原資料庫<br>• `scripts/deploy.sh --init <origin>`：首次安裝時傳送程式並執行 `nas-init.sh`；`--status` 查看版本與服務狀態<br>• NAS 上的根目錄（`KM_NAS_DIR`，必填、沒有預設值）從環境變數或開發機上 repo 外的 `~/.config/km-deploy.env` 讀取。NAS 對外 IP 會變，所以 ssh 位址不寫在設定裡：沒有設 `KM_NAS` 時，腳本詢問 `ssh://帳號@IP:埠` 並帶入上次連線成功的位址（記在 `~/.local/state/km-deploy/last-nas`），只輸入新 IP 時沿用帳號與埠。repo 裡不寫 IP 與實際路徑。同一次執行共用一條 ssh 連線（ControlMaster），只問一次 ssh 密碼<br>• `docs/docs/DEPLOY.md`：首次安裝、日常更新、回滾、驗收與注意事項 |
| M7.3 首次上線與驗收 | 在 NAS 上實際執行 `nas-init.sh` 與第一次部署，走首次設定精靈建立管理員、把影片上限改為 100 MB，在 Cloudflare 後台設定路由，然後逐項驗收（見下）。 |

## 驗證

- **開發機（M7.1、M7.2）**：用隔離的 compose 專案（`-p kmprodtest`，`HUB_PORT=18092`，`HUB_DATA_DIR` 指到暫存目錄）以 `compose.yaml + compose.prod.yaml` 啟動，確認 bind mount 權限、重新啟動後資料還在、帶 `CF-Connecting-IP` 時記錄的是該 IP、HTML 預覽為關閉；也用與 NAS 相同版本的 Compose 解析一次設定。`deploy.sh` 用替代的 ssh（`KM_SSH`，在本機執行指令）跑完整的初始化、部署、回滾與失敗恢復。跑完 `down -v` 並刪除暫存目錄。後端既有測試全部通過。
- **NAS（M7.3）**：
  - 從公開網域登入、登出；Google 登入回呼（要先在 Google Cloud Console 加上正式的 redirect URI）
  - 寄出邀請信並完成啟用（SMTP 實際寄達）
  - 稽核紀錄顯示的是訪客真實 IP，不是 Docker 閘道
  - 回應標頭：Cookie 帶 `Secure`、CSRF 正常、HTML 預覽回應不可執行
  - `ss -ltn` 確認 18080 只綁 127.0.0.1；資料庫與 Django 沒有對外埠
  - NAS 重新開機後服務自動恢復
  - 上傳 Markdown、HTML、圖片與一支 100 MB 以下的影片

## 決定（2026-11-30）

1. **HTML 預覽：正式站先關閉。** 程式已經內建：`PUBLIC_ORIGIN` 是 https 時，可執行預覽一律停用，HTML 文件改顯示靜態版、成員可下載原始檔，不需要額外開發。`.env` 仍明確寫 `LOCAL_HTML_PREVIEW=false`。獨立網域的預覽站之後另開階段。
2. **資料：不搬，NAS 從空的網站開始，走首次設定精靈。** 開發站的示範資料、分頁假資料與測試帳號都不會帶過去，M7.3 不需要等 M7a。
3. **影片上限：正式站設為 100 MB。** Cloudflare 免費方案單一請求最多 100 MB，預設的 200 MB 從公開網域上傳會失敗。首次設定完成後在管理中心調整，不改程式；之後需要大影片再做分段上傳。
4. **sudo：每次部署輸入一次 NAS 密碼**（`ssh -t` 加 `sudo -v`），不設定免密碼。免密碼的 `sudo docker` 等同 root。

## 部署前的外部設定

這些由部署者自己完成，帳號密碼不經過開發機或 repo：

- Cloudflare 後台：在 tunnel 新增 `hub.sharegram.cc → http://localhost:18080` 的路由。
- Google Cloud Console：加上正式的 OAuth redirect URI。
- NAS 的 `.env`：填入 SMTP 與 Google OAuth 的帳號密碼。

## 不納入這次

- 備份與還原（M7a）、排程備份（M7b）：部署完成後接著做。
- 獨立網域的可執行 HTML 預覽。
- 監控與告警（先靠 `restart: unless-stopped` 與健康檢查）。
- GitHub Actions 自動部署。
