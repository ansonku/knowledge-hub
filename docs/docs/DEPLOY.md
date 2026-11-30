# NAS 部署操作說明

NAS 上只放 `compose.yaml`、`start.sh` 和 `.env` 三個檔案。程式以 Docker image 的形式由 GitHub Actions 建好、放在 GHCR，NAS 下載後執行，不需要原始碼也不需要 git。設計與決定見 [M7 NAS 部署計畫](NAS_DEPLOYMENT.md)。

需要：Docker、Docker Compose v2.24.4 以上、`curl`，以及 `sudo`。

本文件不寫任何實際主機的位址或路徑。下面的 `<資料夾>` 換成你在 NAS 上選的資料夾，例如 UGOS Pro 的 `/volume1/docker/<應用名稱>`。

## 資料夾內容

```
<資料夾>/
├── compose.yaml   服務設定（從 repo 下載）
├── start.sh       安裝、更新、狀態（從 repo 下載）
├── .env           設定與密鑰（600），start.sh 第一次執行時產生
├── postgres/      資料庫
├── documents/     文件、圖片、影片（結構見 ARCHITECTURE.md 的 File storage）
└── backups/       更新前的資料庫匯出 pre-deploy-*.sql.gz（保留 10 份）與 deploy-history.log
```

`documents/` 和 `postgres/` 要一起備份；只有其中一個無法還原。這兩個資料夾只有容器裡的使用者能讀，用 NAS 的檔案管理員打不開是正常的。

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

1. 資料庫在執行時，先匯出到 `backups/pre-deploy-<時間>.sql.gz`。
2. 下載 `HUB_VERSION` 指定的 image（預設 `main`，也就是最新版）。下載失敗時目前的服務不會變動。
3. 啟動並做健康檢查。成功就把版本記到 `backups/deploy-history.log`；失敗就印出日誌，以及上一次成功的版本與回滾方式。

資料庫遷移在 backend 啟動時自動套用。

可以在 Dockge 裡看這個 stack 的狀態和日誌，但更新請用 `start.sh`，因為 Dockge 的更新按鈕不會先匯出資料庫。

`compose.yaml` 和 `start.sh` 本身很少變動；有變動時 PR 說明會註明，重新下載（步驟 2）即可。

## 回滾

1. `sudo ./start.sh status` 或 `deploy-history.log` 找到上一個成功版本的 `revision`。
2. 把 `.env` 的 `HUB_VERSION` 改成 `sha-<revision>`，例如 `HUB_VERSION=sha-0123456789ab`。
3. `sudo ./start.sh`。

`HUB_VERSION` 固定在某個 `sha-…` 時，之後的 `start.sh` 不會自動換版；要恢復跟隨最新版就改回 `main`。

如果新版本帶有資料庫遷移，換回舊程式不會還原資料庫，舊程式遇到新的資料表結構可能出錯。需要時用 `backups/` 裡的匯出還原資料庫；還原會覆蓋匯出之後新增的資料，還原前先確認。

## 其他指令

```
sudo ./start.sh status   # HUB_VERSION、目前的 commit、服務狀態、最近 5 次部署
sudo ./start.sh stop     # 停止服務；資料留在資料夾裡
```

## 上線驗收

- 從公開網址登入、登出；Google 登入回呼。
- 寄出邀請信並完成啟用（實際寄達）。
- 稽核紀錄顯示的是訪客的真實 IP，不是 Docker 閘道。
- Cookie 帶 `Secure`；HTML 文件顯示靜態版，可執行預覽為關閉。
- NAS 上 `ss -ltn` 只看到 `127.0.0.1:18080`，資料庫與 Django 沒有對外的埠。
- NAS 重新開機後服務自動恢復。
- Cloudflare 的快取規則若有自訂，要略過 `/articles/` 與 `/api/public/`。

## 注意

- 不要用 `ps`、`pgrep -a`、`systemctl status` 或不加 `--format` 的 `docker inspect` 查看 cloudflared，這些會印出 tunnel 權杖。
- `.env`、`backups/` 和 `postgres/` 含有密鑰或完整資料，不要複製到 repo 或分享出去。
- 服務執行中不要刪除或搬移 `postgres/`、`documents/`；Docker 會以 root 重新建立空的資料夾。
- 測試 `start.sh` 時：`HUB_PUBLIC_ORIGIN` 可以在第一次執行時直接提供公開網址（不詢問），`HUB_PORT`、`HUB_SUBNET`、`HUB_VERSION` 會寫進新產生的 `.env`，`KM_NO_PULL=1` 跳過下載、使用本機已有的 image。
