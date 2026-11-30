# NAS 部署操作說明

在開發機執行 `scripts/deploy.sh`，把已 commit 的版本部署到 NAS。NAS 上不需要 git，只需要 Docker、Compose v2.24.4 以上、`sudo`、`openssl` 與 `curl`。設計與決定見 [M7 NAS 部署計畫](NAS_DEPLOYMENT.md)。

本文件不寫任何實際主機的位址或路徑。下面的 `<HUB_DATA_DIR>` 換成你在 NAS 上選的資料目錄，例如 UGOS Pro 的 `/volume1/docker/<應用名稱>`。

## NAS 上的目錄

```
<HUB_DATA_DIR>/
├── .env                 正式環境設定與密鑰（600），部署不會覆蓋
├── releases/<commit>/   每次部署的程式碼，保留最近 3 版，加上 current 和 previous
├── current -> releases/<commit>     正在執行的版本
├── previous -> releases/<commit>    上一個版本，回滾用
├── postgres/            資料庫
├── documents/           文件、圖片、影片
└── backups/             每次部署前的資料庫匯出 pre-deploy-*.sql.gz，保留 10 份
```

## 首次安裝

1. **NAS 的 ssh 位址**。不用事先設定：執行 `scripts/deploy.sh` 時，腳本會詢問 NAS 位址，格式是 `ssh://帳號@IP:埠`。連線成功後記在 `~/.local/state/km-deploy/last-nas`（在 repo 外面），下次直接按 Enter 沿用；NAS 對外 IP 變了，只要輸入新的 IP，帳號與埠沿用上次的。想固定位址也可以設 `KM_NAS`（`ssh://…` 或 `~/.ssh/config` 的別名），設了就不會詢問。

   建議改用 ssh 金鑰登入（`ssh-copy-id -p <埠> <帳號>@<IP>`）。用密碼也可以，腳本在同一次執行中共用一條連線，只會問一次 ssh 密碼。

2. **開發機的部署設定**。建立 `~/.config/km-deploy.env`（在 repo 外面，不會進 git）：

   ```
   KM_NAS_DIR=<HUB_DATA_DIR>
   ```

3. **在 NAS 上建立資料目錄**（空的資料夾即可，例如用 UGOS 的檔案管理員）。

4. **初始化**。在開發機執行，過程中會要求輸入 NAS 的 sudo 密碼：

   ```
   scripts/deploy.sh --init https://hub.example.org
   ```

   它會建立子目錄並設好擁有者，再從 `.env.prod.example` 產生 `.env`（資料庫密碼、`DJANGO_SECRET_KEY`、`MFA_ENCRYPTION_KEY` 在 NAS 上產生）。已經有 `.env` 時不會變更。

5. **填寫 `.env`**。在 NAS 上編輯 `<HUB_DATA_DIR>/.env`，填入 SMTP 與 Google OAuth。把 `MFA_ENCRYPTION_KEY` 另外存一份到安全的地方：遺失它，所有人的雙因素驗證都要重設。`HUB_SUBNET` 不能和 NAS 上其他 Docker 網路重疊（`sudo docker network inspect` 可以查看已用的網段）。

6. **第一次部署**：

   ```
   scripts/deploy.sh
   ```

   第一次會在 NAS 上建置映像檔，需要幾分鐘。

7. **Cloudflare Tunnel**。在 Cloudflare 後台的 tunnel 新增公開主機名稱，服務指向 `http://localhost:18080`（`HUB_PORT`）。cloudflared 要能連到 NAS 的 127.0.0.1：主機上的服務，或用 `host` 網路的容器都可以。

8. **首次設定精靈**。用公開網址開啟網站，依精靈建立管理員。建議接著在管理中心把影片上限設為 100 MB（Cloudflare 免費方案單一請求的上限）。

9. **Google 登入**。在 Google Cloud Console 的 OAuth 用戶端加上正式網址的 redirect URI。

## 日常更新

```
git switch main && git pull
scripts/deploy.sh            # 部署 HEAD
scripts/deploy.sh <commit>   # 或指定版本
```

部署的順序：

1. 檢查工作區乾淨。有未 commit 的變更就拒絕部署，因為部署的是 commit，不是工作區。
2. 用 `git archive` 打包，透過 ssh 解開到 `releases/<commit>/`。NAS 上已經有這一版時就不再傳送。
3. 資料庫在執行時，先匯出到 `backups/pre-deploy-<時間>-<commit>.sql.gz`。
4. `docker compose up -d --build --wait`，再呼叫 `http://127.0.0.1:<HUB_PORT>/api/health`。
5. 成功才把 `current` 指到新版本，原本的版本變成 `previous`。失敗就印出最近的日誌，自動改回原本的版本。

資料庫遷移在 backend 啟動時自動套用。

## 回滾

```
scripts/deploy.sh --rollback
```

切回 `previous` 並重新啟動，回滾前一樣會先匯出資料庫。

如果目前的版本比上一版多了資料庫遷移，腳本會列出這些遷移並停下來。回滾程式不會還原資料庫，舊程式遇到新的資料表結構可能出錯。確認後加上 `--yes` 再執行；需要時用 `backups/` 裡的匯出還原資料庫。還原會覆蓋部署之後新增的資料，還原前先確認。

## 查看狀態

```
scripts/deploy.sh --status
```

顯示 `current`、`previous`、NAS 上的版本、匯出份數與各服務的狀態。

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
- 測試這些腳本時可以用 `KM_SSH` 換掉 ssh、用 `KM_SUDO=` 拿掉 sudo，`KM_DEPLOY_CONFIG` 指定其他設定檔。
