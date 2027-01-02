# 後端 API 參考

這份文件列出後端目前提供的所有 HTTP 端點，以及後端會呼叫的內部與外部服務。內容依程式碼整理（main `3cd2b0d`，2026-12-29）；文件和程式碼不一致時，以程式碼為準。

這些 API 只供本站前端使用，沒有版本號，也不保證對外相容。給外部程式使用的介面只有[連結本的 MCP 端點](#12-ai-工具連線oauth-與-mcp)和[網頁剪藏](#網頁剪藏)。

互動式參考頁在 `docs/docs/api/index.html`，用瀏覽器開啟即可；資料來源是同一個資料夾的 `openapi.yaml`（OpenAPI 3.1），修改後執行 `python3 docs/docs/api/build.py` 更新。

## 目錄

1. [共通規則](#1-共通規則)
2. [系統狀態與首次設定](#2-系統狀態與首次設定)
3. [帳號與成員](#3-帳號與成員)
4. [文件、版本與回收桶](#4-文件版本與回收桶)
5. [圖片、影片與 HTML 預覽](#5-圖片影片與-html-預覽)
6. [集合與標籤](#6-集合與標籤)
7. [公開站與會員閱讀](#7-公開站與會員閱讀)
8. [網站設定與管理中心](#8-網站設定與管理中心)
9. [備份、還原與重設](#9-備份還原與重設)
10. [留言](#10-留言)
11. [錯題本與連結本](#11-錯題本與連結本)
12. [AI 工具連線（OAuth 與 MCP）](#12-ai-工具連線oauth-與-mcp)
13. [人臉辨識](#13-人臉辨識)
14. [Telegram 通知](#14-telegram-通知)
15. [後端呼叫的服務](#15-後端呼叫的服務)
16. [附錄：共用物件](#16-附錄共用物件)

## 1. 共通規則

### 架構

瀏覽器 → Nginx → Django（Django REST Framework）。路由的起點是 `backend/hub/urls.py`，各模組的路由在自己的 `urls.py`。

除非另外註明，請求與回應都是 JSON，時間是 ISO 8601，文件、集合、標籤、圖片、影片與成員的 id 是 UUID。

路徑結尾的斜線要照本文件寫的送。少數端點沒有斜線，例如 `/api/auth/me`、`/api/setup/verify`。

### 登入與 CSRF

- 使用 Django session cookie。登入由 `/accounts/login/` 的表單頁處理，沒有 JSON 登入端點。
- 已登入的 `POST`、`PUT`、`PATCH`、`DELETE` 要帶 `X-CSRFToken`。值取自 `GET /api/auth/me` 的 `csrf_token`。
- MCP 端點不看 session，只接受 Bearer token。

### 權限

| 本文的寫法 | 意思 |
| --- | --- |
| 公開 | 不用登入 |
| 成員 | 任何使用中的帳號（Viewer、Editor、Admin） |
| 編輯 | Editor 或 Admin |
| 管理員 | Admin |

網站可以要求管理員開啟雙因素驗證。尚未開啟的管理員呼叫管理端點時，會收到 403 與 `{"detail": "…", "mfa_required": true}`。

未登入呼叫需要登入的端點時，回應是 **403**，不是 401。連結本是例外：對非管理員一律回 404，不透露它存在。

### 身分再確認

部分敏感操作要在請求內容附上本人的憑證，本文標為「**需再確認**」：

- 有開啟雙因素驗證：`{"code": "123456"}`，不接受復原碼。
- 沒有開啟：`{"password": "…"}`。
- 不正確時回 403 與 `{"detail": "…", "identity": true}`；試太多次回 429。

### 全站攔截

依序檢查，成立時不會進入端點：

| 情況 | 回應 |
| --- | --- |
| 正在還原或重設 | 503 `{"detail", "maintenance": true}` |
| `/api/` 收到跨站請求（`Sec-Fetch-Site: cross-site` 或 `Origin: null`） | 403 |
| 首次設定尚未完成 | 503 `{"detail", "setup_required": true}` |

`/api/health` 與 `/api/maintenance` 在維護和首次設定期間都能使用；`/api/setup/` 在首次設定期間能使用。

### 錯誤格式

```json
{"detail": "整體的錯誤訊息"}
{"title": ["這個欄位的錯誤訊息"]}
```

| 狀態碼 | 意思 |
| --- | --- |
| 400 | 輸入不正確 |
| 403 | 沒有權限、未登入、CSRF 不正確，或再確認失敗 |
| 404 | 不存在，或不能讓你知道它存在 |
| 405 | 不支援這個方法 |
| 409 | 衝突：內容重複、版本已更新、已有工作在進行 |
| 413 | 超過儲存空間上限、磁碟空間不足，或超過 Nginx 的請求上限 |
| 429 | 次數太多 |
| 503 | 維護中、首次設定未完成，或資料庫無法連線 |

例外：`PATCH /api/auth/me` 的欄位錯誤放在 `{"errors": {欄位: [{"message", "code"}]}}`。

### 分頁

各端點不完全相同。常見的是 `?page=`（從 1 開始），總數在 `count`；活動紀錄類只回 `has_more`；人臉辨識使用 `offset` 與 `limit`。各節會寫明每頁筆數。

### 上傳上限

單檔上限由管理員設定，後端每次請求只收一個檔案。

| 種類 | 可設定範圍 | 預設 |
| --- | --- | --- |
| Markdown | 1–50 MB | 50 MB |
| HTML | 1–100 MB | 50 MB |
| PDF | 1–100 MB | 50 MB |
| 圖片 | 1–30 MB | 10 MB |
| 影片 | 10–1024 MB | 200 MB |

另有兩道檢查：全站儲存空間上限（選填），以及磁碟至少要留 2 GB。Nginx 的請求上限是 `/api/documents/` 與 `/api/mistakes/` 101 MB、影片上傳 1025 MB，其他路徑沿用 Nginx 預設的 1 MB。

### 次數限制

| 對象 | 限制 |
| --- | --- |
| 圖片與錯題照片上傳 | 每位成員合計每小時 120 次 |
| 影片上傳 | 每位成員每小時 30 次 |
| 公開文章瀏覽回報 | 每個 IP 每小時 120 次 |
| 訪客執行 HTML | 每個 IP 每分鐘 20 次 |
| 設定碼輸入 | 每個 IP 錯 5 次後，鎖 10 分鐘 |
| 訪客留言 | 每個 IP 每 10 分鐘 30 次嘗試；成功則數另由管理員設定 |
| 成員留言 | 每位成員每分鐘 10 則 |
| MCP 工具 | 每個連線每小時寫入 120 次、讀取 600 次 |
| OAuth token 與撤銷 | 每個 IP 每分鐘合計 60 次 |
| OAuth 同意頁送出 | 每個 IP 每分鐘 20 次 |

## 2. 系統狀態與首次設定

原始碼：`hub/views.py`、`backups/maintenance.py`、`users/setup.py`、`backups/setup_restore.py`

| 方法與路徑 | 權限 | 用途 |
| --- | --- | --- |
| `GET /api/health` | 公開 | 健康檢查。正常 `{"status": "ok"}`；資料庫無法連線 503 `{"status": "unavailable"}` |
| `GET /api/maintenance` | 公開 | 還原或重設的進度 |
| `GET /api/setup/` | 公開 | 是否需要首次設定，以及環境檢查 |
| `POST /api/setup/verify` | 公開 | 取得 30 分鐘的設定許可 |
| `POST /api/setup/complete` | 需設定許可 | 建立第一位管理員並登入 |
| `POST /api/setup/restore/verify` | 公開 | 取得 30 分鐘的還原許可 |
| `GET /api/setup/restore/backups` | 需還原許可 | 可以還原的備份 |
| `POST /api/setup/restore` | 需還原許可 | 開始還原（202） |
| `GET`、`POST /api/setup/takeover` | 需接手 cookie | 還原後接手管理員帳號 |

**`GET /api/maintenance`**
沒有進行中的工作：`{"active": false, "finished_at"}`。
進行中：`{"active": true, "operation": "restore|reset", "title", "rolling_back", "steps": [{"label", "state": "done|now|todo"}]}`。

**`GET /api/setup/`**
不需要設定時回 `{"required": false}`；剛從精靈還原完會多 `takeover: true` 與 `about`。需要設定時回：

- `code_required`：還沒有許可時是 `true`；這個瀏覽器剛由管理員執行過重設時是 `false`
- `permitted`、`code_file`
- `checks`：`https`、`origin`、`database`、`storage_writable`、`disk`、`smtp`、`google_login`、`mfa_key`
- `restore`：`backups`（份數）、`worker_online`、`permitted`、`pass`、`reset_at`
- `about`：版本、開發者與條款

**`POST /api/setup/verify`**
內容 `{"code"}`。一定要設定碼，除非這個瀏覽器剛由管理員執行過重設（有一次性通行 cookie）。設定碼不正確回 400。成功回 `{"permitted": true}`；設定已完成回 410。

**`POST /api/setup/complete`**

```json
{
  "terms_version": 1,
  "admin": {"display_name": "…", "username": "…", "email": "…", "password": "…"},
  "site": {"name": "…", "tagline": "…", "storage_limit_gb": 100}
}
```

`site` 與裡面的欄位都是選填。成功回 201 `{"done": true, "next": "/app/admin/"}`，並開啟「管理員必須使用雙因素驗證」。許可過期回 403 與 `permit_expired: true`；設定已完成回 410。

**從精靈還原**

1. `restore/verify`：內容 `{"code"}`。設定碼與通行 cookie 的規則和 `verify` 相同；通行 cookie 只能用一次，兩邊合計。
2. `restore/backups`：回 `{"backups": […], "worker_online", "revision"}`。
3. `restore`：內容 `{"name"}`。回 202 `{"queued": true}`，並設定兩小時有效的 `hub_takeover` cookie。
4. `takeover`：`GET` 回 `{"admins", "backup", "finished_at", "mfa_cleared", "missing"}`；還原失敗則回 `{"failed": true, "error", "undone"}`。`POST` 的內容是 `{"user", "password", "reset_mfa"}`，設定新密碼，成功回 `{"done": true, "next"}`。

## 3. 帳號與成員

原始碼：`users/views.py`、`users/mfa.py`、`users/forms.py`

### JSON 端點

| 方法與路徑 | 權限 | 用途 |
| --- | --- | --- |
| `GET /api/auth/me` | 成員 | 目前帳號、CSRF token、雙因素狀態與上傳上限 |
| `PATCH /api/auth/me` | 成員 | 修改顯示名稱 `{"display_name"}` |
| `GET /api/users/` | 管理員 | 成員清單，每頁 25 筆 |
| `GET /api/users/<id>/` | 管理員 | 單一成員、可用操作與最近 25 筆稽核 |
| `GET`、`PUT /api/admin/security/` | 管理員 | 安全設定 |

**`GET /api/auth/me`**

```json
{
  "id": "…", "username": "…", "email": "…", "display_name": "…", "role": "admin",
  "csrf_token": "…",
  "mfa": {"enabled": true, "recovery_codes": 10, "required": false},
  "limits": {"markdown_bytes": 52428800, "html_bytes": 52428800, "pdf_bytes": 52428800, "image_bytes": 10485760, "video_bytes": 209715200, "batch": 20}
}
```

`mfa.recovery_codes` 是剩餘的復原碼數量，未開啟時是 `null`。`limits.batch` 供前端限制一次選取的檔案數。

**`GET /api/users/`**
查詢參數：`q`（帳號、Email、顯示名稱）、`role`（`admin`、`editor`、`viewer`）、`status`（`active`、`pending`、`disabled`）、`page`。
回應：`count`、`page`、`page_count`、`results`、`csrf_token`、`roles`、`notices`。`notices` 是成員管理表單留下的訊息，讀取後就清除。

**`GET /api/users/<id>/`**
回 `account`（含 `mfa_enabled`、`google_linked`、`is_self`）、`actions`、`audit`、`csrf_token`、`roles`、`notices`。

**`/api/admin/security/`**
`PUT` 可送 `require_admin_mfa`、`html_run_enabled`，至少一項。要求所有管理員開啟雙因素驗證之前，自己必須先開啟。
回應：`require_admin_mfa`、`admins`、`admins_without_mfa`、`html_run_available`、`html_run_enabled`。

### 表單頁（不是 JSON）

這些端點接受表單 POST，回傳 HTML 或重新導向。

| 路徑 | 用途 |
| --- | --- |
| `/accounts/` | 依登入狀態導向工作區或登入頁 |
| `/accounts/login/`、`/accounts/logout/`、`/accounts/password/…`、`/accounts/reauthenticate/` | 由 django-allauth 提供 |
| `POST /accounts/manage/` | 邀請成員：`username`、`email`、`display_name`、`role`（管理員，需重新驗證身分） |
| `POST /accounts/manage/<id>/` | 成員操作（管理員，需重新驗證身分），見下表 |
| `/accounts/activate/<id>/<token>/`、`/accounts/activate/<id>/` | 用邀請連結啟用帳號，24 小時有效 |
| `/accounts/password/reset/key/<uid>-<key>/` | 重設密碼，1 小時有效 |
| `POST /accounts/google/connect/` | 連結 Google 帳號（需重新驗證身分） |
| `/accounts/google/login/`、`/accounts/google/login/callback/` | Google 登入；未設定時 404 |
| `/accounts/2fa/` | 雙因素驗證總覽 |
| `/accounts/2fa/authenticate/`、`/accounts/2fa/trust/` | 登入時輸入驗證碼；可選擇 10 天內不再詢問 |
| `/accounts/2fa/totp/activate/`、`/accounts/2fa/totp/deactivate/` | 開啟、關閉驗證器 |
| `/accounts/2fa/recovery-codes/regenerate/` | 重新產生 10 組復原碼 |

成員操作的 `action`：

| 值 | 作用 | 另需欄位 |
| --- | --- | --- |
| `role` | 變更角色 | `role` |
| `disable`、`enable` | 停用、重新啟用 | |
| `resend` | 重寄啟用信 | |
| `password` | 寄送密碼重設信 | |
| `mfa` | 重設雙因素驗證 | `reason`、`verified` |

管理員不能對自己執行 `role`、`disable`、`mfa`，而且必須保留至少一位使用中的管理員。

刻意關閉（一律 404）：`/accounts/email/`、`/accounts/password/set/`、`/accounts/google/login/token/`。網站不開放自行註冊。

## 4. 文件、版本與回收桶

原始碼：`documents/views.py`、`documents/services.py`、`documents/trash.py`、`documents/links.py`

文件物件的欄位見[附錄](#16-附錄共用物件)。

| 方法與路徑 | 權限 | 用途 |
| --- | --- | --- |
| `GET /api/documents/` | 成員 | 清單與搜尋，每頁 25 筆 |
| `POST /api/documents/` | 編輯 | 上傳新文件（201） |
| `POST /api/documents/new/` | 編輯 | 建立空白 Markdown（201） |
| `POST /api/documents/bulk/` | 編輯 | 批次操作 |
| `GET /api/documents/<id>/` | 成員 | 單一文件 |
| `PATCH /api/documents/<id>/` | 編輯 | 修改資訊 |
| `DELETE /api/documents/<id>/` | 編輯 | 移入回收桶，並自動下架（204） |
| `GET /api/documents/<id>/download/` | 成員 | 下載目前版本 |
| `PUT /api/documents/<id>/html-mode/` | 管理員 | HTML 的顯示方式 |
| `PUT`、`DELETE /api/documents/<id>/favorite/` | 成員 | 加入、取消收藏（204） |
| `POST /api/documents/<id>/view/` | 成員 | 記錄最近閱讀，保留 50 份（204） |
| `GET /api/documents/<id>/pages/` | 成員 | PDF 裡有全部搜尋字的頁，`q` 必填，每次 20 頁 |
| `GET /api/documents/<id>/activity/` | 成員 | 這份文件的活動 |
| `GET /api/activity/` | 成員 | 全部活動 |
| `GET /api/me/recent/` | 成員 | 最近閱讀，`limit` 1–50，預設 10 |

### 清單與搜尋

`GET /api/documents/` 的查詢參數：

| 參數 | 說明 |
| --- | --- |
| `q` | 最多 240 字。以空白分詞，最多 10 個，全部都要符合 |
| `ordering` | `-updated_at`、`updated_at`、`title`、`-title`、`relevance`。有 `q` 時預設 `relevance`，否則 `-updated_at` |
| `category` | 集合 id，或 `uncategorized` |
| `category_scope` | `subtree`（預設，含子集合）或 `direct` |
| `kind` | 文件種類：`md`（Markdown 文章）、`html`、`pdf`、`gallery`（相簿）、`mistakes`（錯題本）、`links`（連結本）。每份文件只屬於一種 |
| `file_format` | 檔案格式：`md`、`html` 或 `pdf`。相簿、錯題本和連結本的檔案格式也是 `md` |
| `tag` | 標籤 id |
| `visibility` | `public`、`private`、`lagging`（公開版本落後） |
| `favorite` | `1` 或 `true` |
| `page` | 頁碼 |

回應：`count`、`page`、`page_size`、`ordering`、`results`、`limits`。每筆是文件物件加上 `is_public`、`is_favorite`、`published_version`；錯題本另有 `question_count`，連結本另有 `link_count`。有 `q` 時附 `matches: {"fields": ["title", "collection", "tags", "body"], "snippets": […]}`。

PDF 的 `matches` 另有 `pages`：每個片段在檔案裡的第幾頁，順序和 `snippets` 相同，第一個是最符合的頁；以及 `page_total`：同時有全部的字的頁數（只出現在標題、標籤或集合的字不算）。帶底線的字也會找到底線是畫上去的寫法，例如 `REG_A_LOCK` 找得到 `REG A LOCK`。閱讀入口的搜尋也一樣。

### 建立與修改

**`POST /api/documents/`**（`multipart/form-data`）

| 欄位 | 說明 |
| --- | --- |
| `file` | 必填，`.md`、`.html` 或 `.pdf`。HTML 和 PDF 只限管理員 |
| `title` | 選填，預設用檔名 |
| `category`、`tags` | 選填，id；`tags` 可重複 |
| `note` | 選填，版本備註，最多 500 字 |
| `force` | 內容與既有文件相同時，仍要儲存 |

內容重複且沒有 `force` 時回 409。非管理員上傳 HTML 回 403 與 `html_admin_only: true`，上傳 PDF 回 403 與 `pdf_admin_only: true`。

PDF 有密碼、已損壞，或在 30 秒內讀不完時回 400，說明在 `file`。沒有文字的 PDF（掃描檔）可以上傳，但搜尋不到內文。PDF 不能公開，`POST /api/documents/<id>/publication/` 會回 400。

**`POST /api/documents/new/`**：`{"title", "category", "tags"}`，只有 `title` 必填。

**`PATCH /api/documents/<id>/`**：以下欄位都是選填。

| 欄位 | 說明 |
| --- | --- |
| `title` | 最多 240 字 |
| `category` | 集合 id；`null` 表示未分類 |
| `tags` | 標籤 id 陣列，整組取代 |
| `presentation` | `article` 或 `gallery`，只有 Markdown 能改。`mistakes` 與 `links` 只能在建立時決定 |
| `gallery_layout` | `""`（跟隨網站）、`justified`、`grid`、`masonry`、`vertical`、`carousel` |
| `cover_image` | 這份文件自己的圖片 id；`null` 移除 |
| `cover_crop` | `{"x", "y", "width"}`，原圖像素；`null` 清除 |

`GET` 的回應除了文件物件，還有 `is_favorite`、`is_public`、`published_version`、`preview_available`、`html_run_site_enabled`、`comments_site_enabled`、`has_text`（PDF 沒有文字時是 `false`）。`PATCH` 只附 `preview_available`、`html_run_site_enabled`、`comments_site_enabled`。

**`POST /api/documents/bulk/`**：`{"ids": [1–100 個], "action", "category", "tags"}`，回 `{"count"}`。全部成功或全部不變。

| `action` | 作用 |
| --- | --- |
| `move` | 移到 `category`（`null` 為未分類） |
| `add_tags`、`remove_tags` | 加上或移除 `tags` |
| `organize` | 同時設定集合並加上標籤 |
| `trash` | 移入回收桶 |
| `withdraw` | 下架公開文章，只限管理員。`count` 是實際下架的數量 |

**`PUT /api/documents/<id>/html-mode/`**：`{"html_mode": "static|interactive"}`，只適用 HTML 文件。

**`GET /api/documents/<id>/download/`**：以附件下載，支援單一區段的 Range 和 `If-Range`。可帶 `?version=<id>` 確認仍是目前版本，不是則回 409。

### 活動紀錄

`/api/activity/` 可帶 `scope`：`all`（預設）、`mine`、`publish`。兩個活動端點每頁 20 筆，回 `{"page", "has_more", "results"}`。每筆有 `id`、`action`、`actor`、`version_number`、`detail`、`created_at`、`document`。

`action`：`created`、`uploaded`、`edited`、`restored_version`、`metadata`、`trashed`、`restored`、`published`、`withdrawn`、`featured`、`unfeatured`、`version_deleted`。

### 版本

以下路徑都接在 `/api/documents/<id>/` 之後。

| 方法與路徑 | 權限 | 用途 |
| --- | --- | --- |
| `GET versions/` | 成員 | 版本歷史，每頁 25 筆 |
| `POST versions/` | 編輯 | 上傳新版本（201） |
| `POST markdown/` | 編輯 | 儲存編輯器內容為新版本（201） |
| `GET versions/<vid>/` | 成員 | 單一版本的資訊 |
| `GET versions/<vid>/download/` | 成員 | 下載這個版本，支援單一區段的 Range |
| `GET versions/<vid>/reading/` | 成員 | HTML 版本的靜態閱讀內容 `{"body"}` |
| `POST versions/<vid>/restore/` | 編輯 | 以舊版內容建立新版本（201） |
| `POST versions/<vid>/delete/` | 管理員 | 永久刪除這個版本（204） |

- 版本歷史回 `current`、`count`、`page_size`、`results`，以及已刪除版本的 `deleted`（`number`、`deleted_at`、`deleted_by`、`reason`）。
- 上傳與儲存都用 `multipart/form-data`：`file`、`note`、`force`。`markdown/` 另外必填 `base_version`。
- PDF 版本有 `page_count`（頁數），其他格式是 `null`。
- 新版本必須維持原本的格式。內容與目前版本相同時回 409，可用 `force` 略過。
- `base_version` 不是目前版本時回 409，表示有人先存了新版本。
- 還原的內容是 `{"base_version", "note"}`。
- 刪除的內容是 `{"number", "reason"}`，`number` 必須等於該版本的版號。目前版本與公開中的版本不能刪除。

### 文件連結

| 方法與路徑 | 權限 | 用途 |
| --- | --- | --- |
| `GET /api/documents/<id>/links/` | 成員 | `incoming`（誰連到這裡）與 `outgoing`（這裡連到誰） |
| `GET /api/documents/resolve/?ids=a,b` | 成員 | 每個 id 的狀態：`ok`、`trashed`、`missing` |
| `GET /api/documents/incoming-links/?ids=a,b` | 成員 | 每份文件被幾份其他文件連結 |

`ids` 一次 1–200 個。`outgoing` 與 `resolve` 的 `ok` 項目附標題、格式、集合與更新時間。回收桶中文件的標題只給編輯看。

### 回收桶

| 方法與路徑 | 權限 | 用途 |
| --- | --- | --- |
| `GET /api/trash/` | 編輯 | 清單，每頁 25 筆 |
| `POST /api/trash/<id>/restore/` | 編輯 | 還原；維持私人 |
| `POST /api/trash/<id>/delete/` | 管理員 | 永久刪除 `{"title", "confirm": true}` |

永久刪除時，`title` 必須和文件標題完全相同。成功回 204；紀錄已刪除但檔案還沒清完時回 202，之後由維護工作重試。

## 5. 圖片、影片與 HTML 預覽

原始碼：`documents/images.py`、`documents/videos.py`、`documents/preview.py`、`documents/htmlrun.py`

### 圖片與影片

| 方法與路徑 | 權限 | 用途 |
| --- | --- | --- |
| `POST /api/documents/<id>/images/` | 編輯 | 上傳圖片，欄位 `file` |
| `POST /api/documents/<id>/videos/` | 編輯 | 上傳影片，欄位 `file`；只限 Markdown 文件 |
| `GET /api/documents/<id>/image-sizes/` | 成員 | `{圖片 id: [寬, 高]}` |
| `GET /api/documents/<id>/album-cover/` | 成員 | 相簿自動選用的封面 `{"image"}` |
| `GET /api/images/<id>/` | 依文件 | 原圖 |
| `GET /api/images/<id>/thumb/` | 依文件 | 寬 480 px 的 WebP 縮圖 |
| `GET /api/images/<id>/cover/` | 依文件 | 文件所選的封面範圍，最寬 640 px |
| `GET /api/videos/<id>/` | 依文件 | 影片，支援 Range |

- 圖片接受 PNG、JPEG、GIF、WebP，格式由檔案內容判斷，不收 SVG。上傳時重新編碼，EXIF 會移除，只留下拍攝時間。上限 4000 萬像素。
- 影片接受 MP4、WebM，不轉檔。由 Django 檢查權限後，交給 Nginx 傳送。
- 上傳回 `{"id", "url", "format", "size"}`，圖片另有 `width`、`height`。新檔回 201；同一份文件已有相同檔案時回 200 與原本的 id。
- 「依文件」：成員可讀取不在回收桶的文件；訪客只能讀取公開版本用到的圖片與影片，以及公開文章的封面。錯題本的照片永不公開。沒有權限與不存在都回 404。
- 沒有任何版本、封面或錯題使用的檔案，24 小時後會清除。

### HTML 預覽

執行 HTML 需要一次性票證：先 `POST` 取得網址，再於 sandbox iframe 開啟。

| 方法與路徑 | 權限 | 用途 |
| --- | --- | --- |
| `POST /api/documents/<id>/preview/` | 成員 | 目前版本；內容 `{"version": "<目前版本 id>"}` |
| `POST /api/documents/<id>/versions/<vid>/preview/` | 成員 | 指定版本 |
| `POST /api/read/articles/<id>/run/` | 成員 | 從會員閱讀頁執行目前版本 |
| `POST /api/public/articles/<id>/run/` | 公開 | 執行公開版本 |
| `GET /preview/<token>/` | 持有票證 | HTML 內容 |

取得票證回 201 `{"url": "/preview/…/"}`，60 秒有效、只能使用一次。網站開關與文件的 `html_mode` 都要允許執行，否則 404；本機開發可用 `LOCAL_HTML_PREVIEW` 開放成員預覽。預覽回應帶有限制嚴格的 CSP sandbox，不能連線或送出表單。安全設計見 [ARCHITECTURE.md](ARCHITECTURE.md)。

## 6. 集合與標籤

原始碼：`documents/views.py` 的 `CategoryViewSet`、`TagViewSet`

| 方法與路徑 | 權限 | 用途 |
| --- | --- | --- |
| `GET /api/categories/`、`GET /api/categories/<id>/` | 成員 | 全部集合（不分頁）、單一集合 |
| `POST /api/categories/` | 編輯 | 新增（201） |
| `PATCH`、`DELETE /api/categories/<id>/` | 編輯 | 修改、刪除 |
| `POST /api/categories/<id>/move/` | 編輯 | 移動並排序，回傳全部集合 |
| `GET /api/tags/`、`GET /api/tags/<id>/` | 成員 | 全部標籤（不分頁）、單一標籤 |
| `POST /api/tags/` | 編輯 | 新增 `{"name"}`（201） |
| `PATCH`、`DELETE /api/tags/<id>/` | 編輯 | 修改、刪除 |
| `POST /api/tags/merge/` | 管理員 | 合併標籤 |

- 集合：`id`、`name`、`parent`、`description`、`color`、`document_count`。`document_count` 只算直接放在裡面的文件。
- `color`：`blue`、`teal`、`green`、`amber`、`orange`、`red`、`purple`、`gray`。新增時不填會自動選。
- 同一層的集合名稱不能重複，標籤名稱全站不能重複，都不分大小寫。
- 集合裡還有文件（含回收桶）或子集合時不能刪除，回 400。
- 移動的內容是 `{"parent", "before"}`，兩者都必填：`parent` 為 `null` 表示最上層；`before` 是要排在誰前面，`null` 表示最後。
- 合併的內容是 `{"sources": [1–50 個], "target"}`，回 `{"target", "merged", "documents"}`。

## 7. 公開站與會員閱讀

原始碼：`documents/publication.py`、`documents/popularity.py`、`documents/featured.py`、`documents/reading.py`

### 公開站

| 方法與路徑 | 權限 | 用途 |
| --- | --- | --- |
| `GET /api/public/articles/` | 公開 | 文章清單與搜尋，每頁 20 筆 |
| `GET /api/public/articles/<id>/` | 公開 | 單篇文章 |
| `POST /api/public/articles/<id>/view/` | 公開 | 瀏覽數加一（204），不記錄是誰 |
| `GET /api/public/collections/` | 公開 | 有公開文章的集合樹 |
| `GET /api/public/nav/` | 公開 | 側邊導覽：集合樹與文章標題，最多 1000 篇 |
| `GET /api/public/featured/` | 公開 | 精選文章，最多 6 篇 |
| `GET /api/public/popular/` | 公開 | 近 30 天熱門文章，最多 3 篇；不足 3 篇有瀏覽時回空陣列 |

清單參數：`q`、`collection`（含子集合）、`kind`（`article` 或 `album`）、`page`。回 `results`、`page`、`pages`、`count`。

- **文章卡片**：`document_id`、`title`、`format`、`published_at`、`excerpt`、`reading_minutes`、`collection`、`path`；有封面時附 `cover`，搜尋時附 `matches`。
- **單篇文章**：`title`、`format`、`body`、`image_sizes`、`presentation`、`gallery_layout`、`linked_documents`、`published_at`、`reading_minutes`、`collection`、`path`、`siblings`、`interactive`。HTML 的 `body` 是去除腳本的靜態版。
- 訪客只看得到發布當時的內容，不包含作者、標籤、集合說明或瀏覽數。

### 公開頁面

| 路徑 | 用途 |
| --- | --- |
| `GET /` | 成員導向 `/app/`，訪客導向 `/articles/` |
| `GET /articles/`、`GET /articles/<id>/` | 前端頁面，由 Django 補上標題與社群分享的 meta 標籤 |
| `GET /maintenance/` | 維護中的進度頁（503）；沒有維護時導向 `/` |

### 發布管理

| 方法與路徑 | 權限 | 用途 |
| --- | --- | --- |
| `GET /api/documents/<id>/publication/` | 管理員 | 標題、全部版本與目前的公開狀態 |
| `POST /api/documents/<id>/publication/` | 管理員 | 發布或改發布 `{"version", "title"}` |
| `DELETE /api/documents/<id>/publication/` | 管理員 | 下架（204） |
| `GET /api/documents/<id>/public-views/` | 管理員 | 近 30 天每日瀏覽數 |
| `GET /api/admin/public-overview/` | 管理員 | 公開站總覽，`days` 為 7 或 30（預設） |
| `GET`、`PUT /api/admin/featured/` | 管理員 | 讀取、整組取代精選 `{"documents": [id]}` |

發布時 `title` 必須和文件目前的標題相同。錯題本與連結本不能公開。精選只能選公開中的文章，順序就是陣列的順序；文章下架後會自動移出精選。

### 會員閱讀

| 方法與路徑 | 權限 | 用途 |
| --- | --- | --- |
| `GET /api/read/nav/` | 成員 | 側邊導覽，最多 2000 篇 |
| `GET /api/read/articles/` | 成員 | 清單與搜尋，每頁 20 筆；參數同公開站 |
| `GET /api/read/articles/<id>/` | 成員 | 目前版本的內容 |

清單與文章都有 `page_count`。PDF 的 `reading_minutes` 是 `null`、`body` 是空字串；用 `version_id` 從 `/api/documents/<id>/versions/<version_id>/download/` 讀取檔案。

格式和公開站相近，但以 `updated_at` 取代 `published_at`，並多了 `public`（是否已公開）；單篇另有 `version_number`。錯題本的卡片附 `questions`（題數）。

## 8. 網站設定與管理中心

原始碼：`documents/views.py`、`documents/quota.py`、`documents/linkcheck.py`、`hub/`

### 網站設定

| 方法與路徑 | 權限 | 內容 |
| --- | --- | --- |
| `GET /api/site/` | 公開 | 名稱、標語、公告、相簿與用語設定 |
| `PATCH /api/site/` | 管理員 | `{"name", "tagline"}`，兩者都要送 |
| `PUT /api/site/notice/` | 管理員 | 公告：`enabled`、`text`、`link`、`level`（`info`、`warning`、`urgent`）、`starts_at`、`ends_at` |
| `PUT /api/site/gallery/` | 管理員 | `effect`（`center`、`zoom`、`fade`）、`speed`（`fast`、`normal`、`slow`）、`backdrop`（60–100）、`layout`、`member_download`、`respect_reduced_motion`、`interval`（3、5、8、12 秒，選填） |
| `PUT /api/site/cover/` | 管理員 | `{"ratio": "4:3|3:2|16:10"}` |
| `PUT /api/site/wording/` | 管理員 | `kind`（`auto`、`article`、`album`、`mixed`）、`eyebrow`（最多 20 字）、`eyebrow_hidden` |

每個端點都回傳完整的網站設定：`name`、`tagline`、`notice`、`gallery`、`cover_ratio`、`wording`；管理員另有 `notice_settings`。公告連結只接受 http(s) 網址或以 `/` 開頭的站內路徑。

### 管理中心

| 方法與路徑 | 權限 | 用途 |
| --- | --- | --- |
| `GET /api/admin/system/` | 管理員 | 系統狀態與警告。`content.kinds` 是各種類的文件數與已公開數；和 `images`、`videos` 一樣不含回收桶 |
| `POST /api/admin/system/maintenance/` | 管理員 | 立即執行維護；執行中回 409 |
| `GET`、`PUT /api/admin/storage/` | 管理員 | 儲存空間用量與上限 |
| `GET /api/admin/audit/` | 管理員 | 稽核紀錄，每頁 50 筆 |
| `GET /api/admin/broken-links/` | **編輯** | 失效連結檢查 |
| `GET /api/admin/about/` | 管理員 | 版本、條款與接受紀錄 |
| `GET /api/admin/getting-started/` | 管理員 | 新網站的待辦項目 |

- **系統狀態**：`generated_at`、`content`、`storage`、`members`、`jobs`、`config`、`maintenance`、`backup`、`messaging`、`faces`、`warnings`（每筆有 `level`、`key`、`text`）。
- **維護**：回 `started_at`、`finished_at`、`results`。步驟為 `deletions`、`index`、`images`、`videos`、`comments`、`storage`，某一步失敗不影響其他步驟。
- **儲存空間**：`PUT` 可送 `limit`（位元組，至少 1 GB，`null` 為不限）與 `file_limits`（`markdown`、`html`、`image`、`video`，單位 MB，`null` 回預設）。
- **稽核紀錄**參數：`category`（`account`、`signin`、`document`、`publish`、`trash`、`deletion`）、`actor`、`member`、`since`、`until`、`signins`、`page`（最多 200）。回 `page`、`has_more`、`results`。
- **失效連結**：回 `summary`、`documents`（每份的 `issues`）與 `storage`（舊版本才用到或未使用的媒體）。

## 9. 備份、還原與重設

原始碼：`backups/api.py`

網站本身不碰備份檔案，只把工作排進佇列，由 `backup` 服務執行。接受工作時回 **202**。一次只能有一個工作；已有工作在進行，或 `backup` 服務沒有回應時回 409。

| 方法與路徑 | 權限 | 用途 |
| --- | --- | --- |
| `GET /api/admin/backups/` | 管理員 | 備份清單、進度、排程與磁碟 |
| `POST /api/admin/backups/` | 管理員 | 立即備份 |
| `DELETE /api/admin/backups/<name>/` | 管理員 | 刪除備份 `{"confirm": "<完整名稱>"}` |
| `POST /api/admin/backups/<name>/restore` | 管理員，需再確認 | 還原 `{"confirm": "<完整名稱>"}` |
| `DELETE /api/admin/backups/failures/<job_id>/` | 管理員 | 從清單移除一筆失敗紀錄 |
| `PUT /api/admin/backups/schedule/` | 管理員 | 自動備份排程，可只送要改的欄位 |
| `GET /api/admin/site/` | 管理員 | 重設前需要的資訊 |
| `POST /api/admin/site/reset` | 管理員，需再確認 | 清空網站 `{"confirm": "<網站名稱>", "skip_backup"}` |

- **清單**：`backups`、`job`（進行中）、`last_job`、`failures`、`state`、`keep`、`revision`、`last_operation`、`schedule`。
- **工作**：`kind` 為 `create`、`delete`、`restore`、`reset`；`status` 為 `queued`、`running`、`done`、`failed`；`step` 為 `queued`、`dump`、`snapshot`、`finish`。
- **排程**：`enabled`、`every`（`day`、`week`、`month`）、`weekday`（0 是星期一）、`day`（1–28）、`time`（`HH:MM`，主機時區）、`keep`（1–30）。
- 減少 `keep` 會刪除舊的自動備份時，先回 409 與 `{"detail", "prune": [名稱]}`。確認後把同一份清單放進 `confirm_prune` 再送一次。
- **重設前資訊**：`site_name`、`mfa`、`space`（`free_bytes`、`need_bytes`、`enough`）、`worker_online`。
- 重設會先自動備份。空間不足時回 409，除非送出 `skip_backup: true`。

## 10. 留言

原始碼：`comments/api.py`、`comments/admin_api.py`。設計見 [COMMENTS_PLAN.md](COMMENTS_PLAN.md)。

### 公開

| 方法與路徑 | 權限 | 用途 |
| --- | --- | --- |
| `GET /api/public/articles/<id>/comments/` | 公開 | 留言串，每頁 20 串 |
| `POST /api/public/articles/<id>/comments/` | 公開 | 送出留言（201） |
| `POST /api/public/articles/<id>/comments/token/` | 公開 | 取得送出用的 token |
| `DELETE /api/public/comments/<id>/` | 留言者本人 | 收回自己的留言（204） |

**讀取**：全站關閉時只回 `{"enabled": false}`。否則回 `enabled`、`open`、`total`、`waiting`、`moderator`、`me`、`review`、`threads`、`more`。每則有 `id`、`name`、`badge`（`admin`、`member` 或空字串）、`color`、`created_at`、`text`、`reply_to`、`mine`、`pending`、`deleted`；最上層另有 `replies`。訪客只看得到已公開的留言與自己待審核的留言。

**送出**

```json
{"text": "…", "name": "暱稱", "reply_to": null, "token": "…"}
```

- 內文最多 500 字、暱稱最多 20 字。訪客最多放兩個網址，有網址的一律待審核。
- 訪客要先取得 `token`：取得後至少 3 秒才能送出，2 小時內有效，只能用一次。過期回 400 與 `code: "token_expired"`。
- 成員不需要 `name` 與 `token`。
- `subject` 是給機器人的陷阱欄位，正常送出時必須留空。
- 成功後訪客會得到 `hub_commenter` cookie，用來辨識自己的留言。
- 待審核的留言已滿時回 409。

### 管理

| 方法與路徑 | 權限 | 用途 |
| --- | --- | --- |
| `GET /api/admin/comments/` | 管理員 | 清單，每頁 50 筆；`tab` 為 `pending`（預設）、`approved`、`trusted`、`blocked` |
| `GET /api/admin/comments/summary/` | 管理員 | `{"pending"}` |
| `POST /api/admin/comments/actions/` | 管理員 | 批次處理 `{"action", "ids": [1–200 個]}` |
| `POST /api/admin/comments/undo/` | 管理員 | 復原 `{"undo"}`，10 分鐘內有效 |
| `POST /api/admin/comments/<id>/reply/` | 管理員 | 回覆 `{"text", "trust"}`，待審核的會一併核准（201） |
| `GET`、`PUT /api/admin/comments/settings/` | 管理員 | 留言設定，可只送要改的欄位 |
| `PUT /api/documents/<id>/comments-enabled/` | 管理員 | 單篇文章是否開放留言 `{"comments_enabled"}` |

- `action`：對留言用 `approve`、`approve_trust`、`delete`、`delete_block`；對訪客用 `untrust`、`unblock`，此時 `ids` 是訪客的數字 id。
- 批次處理回 `changed`、`skipped`、`visitors`、`undo`、`counts`。
- 設定：`enabled`、`review`（`first`、`every`、`none`）、`admin_name`（`name`、`site`）、`blocked_words`（一行一個，最多 200 個）、`per_10_minutes`（1–100）、`per_day`（1–1000）、`pending_limit`（10–5000）、`telegram_notify`。
- 刪除的留言保留 24 小時後清除內容。

## 11. 錯題本與連結本

兩者都是文件（`presentation` 為 `mistakes` 或 `links`），移入回收桶與修改標題使用[第 4 節](#4-文件版本與回收桶)的端點。網站關閉功能時，除了總覽與開關，端點都回 404。

### 錯題本

原始碼：`mistakes/api.py`。設計見 [MISTAKES_PLAN.md](MISTAKES_PLAN.md)。

| 方法與路徑 | 權限 | 用途 |
| --- | --- | --- |
| `GET /api/mistakes/` | 成員 | 是否開啟、錯誤原因選項與上限 |
| `GET /api/mistakes/find/` | 成員 | 跨錯題本找題目，每頁 24 題 |
| `POST /api/mistakes/books/` | 編輯 | 新增錯題本 `{"title", "category", "tags"}`（201） |
| `GET /api/mistakes/books/<id>/` | 成員 | 錯題本與全部題目；編輯另有 `removed` |
| `POST /api/mistakes/books/<id>/items/` | 編輯 | 新增題目（201） |
| `PUT /api/mistakes/books/<id>/order/` | 編輯 | 重新排序 `{"items": [全部題目 id]}`（204） |
| `GET /api/mistakes/items/<id>/` | 成員 | 單一題目 |
| `PATCH`、`DELETE /api/mistakes/items/<id>/` | 編輯 | 修改、移除 |
| `PUT /api/mistakes/items/<id>/learned/` | **成員** | 標示學會了 `{"learned"}` |
| `POST /api/mistakes/items/<id>/photo/` | 編輯 | 更換照片，欄位 `file` |
| `POST /api/mistakes/items/<id>/restore/` | 編輯 | 復原 24 小時內移除的題目 |
| `GET`、`PUT /api/admin/mistakes/` | 管理員 | 功能開關 `{"enabled"}` |

- **題目**：`id`、`document`、`number`、`image`、`rotation`、`stars`、`learned`、`reason`、`note`、`note_revision`、`created_at`、`updated_at`。
- 新增用 `multipart/form-data`：`file` 必填，`stars`（0–5）、`reason`、`note` 選填。
- `reason`：`concept`、`calculation`、`careless`、`misread`、`unknown`、`other`，或空字串。
- 修改可送 `stars`、`reason`、`note`、`rotation`（0、90、180、270）。改 `note` 時必須附 `note_revision`；別人先改過則回 409 與最新的 `item`。
- 照片在同一本裡重複，或排序時題目已有變動，回 409。
- 找題目的參數：`category`（id 或 `uncategorized`）、`stars`（至少幾顆）、`unlearned`、`reason`、`q`、`page`。
- 一本最多 500 題，筆記最多 5000 字。

### 連結本

原始碼：`linkbooks/api.py`。設計見 [LINK_BOOKS_PLAN.md](LINK_BOOKS_PLAN.md)。以下全部只限管理員，其他人收到 404（`/api/admin/linkbooks/` 則回 403）。

| 方法與路徑 | 用途 |
| --- | --- |
| `GET /api/linkbooks/` | 是否開啟、狀態選項與上限 |
| `POST /api/linkbooks/` | 新增連結本 `{"title", "category", "tags"}`（201） |
| `GET /api/linkbooks/shelf/` | 全部連結本與分組名稱 |
| `GET /api/linkbooks/search/` | 搜尋連結，最多回 20 筆；參數 `q`、`category` |
| `GET /api/linkbooks/<id>/` | 一本的 `document`、`groups`、`items`、`removed` |
| `PUT /api/linkbooks/<id>/groups/` | 分組改名與排序 `{"groups": [{"id", "name"}]}`，要送全部分組 |
| `POST /api/linkbooks/<id>/items/` | 新增連結（201） |
| `POST /api/linkbooks/<id>/check/` | 檢查網址但不儲存 `{"urls": [1–200 個]}` |
| `POST /api/linkbooks/<id>/import/` | 匯入 `{"items": [1–200 筆]}`，全部成功或全部不存（201） |
| `GET`、`PATCH`、`DELETE /api/linkbooks/items/<id>/` | 讀取、修改、移除 |
| `POST /api/linkbooks/items/<id>/restore/` | 復原 24 小時內移除的連結 |
| `POST /api/linkbooks/items/change/` | 批次改分組、狀態或所在的本 |
| `POST /api/linkbooks/items/remove/` | 批次移除 `{"ids"}` |
| `POST /api/linkbooks/items/restore/` | 批次復原 `{"ids"}`，回 `count` 與 `skipped` |
| `GET /api/linkbooks/connections/` | 自己的 AI 工具連線與連接指令 |
| `PATCH /api/linkbooks/connections/<id>/` | 修改 `name`、`books`、`default_book`；增加連結本時需再確認 |
| `DELETE /api/linkbooks/connections/<id>/` | 刪除連線，保留它登記的連結 |
| `POST /api/linkbooks/connections/<id>/stop/` | 停用連線 |
| `GET`、`PUT /api/admin/linkbooks/` | 功能開關 `{"enabled"}` |

- **連結**：`id`、`document`、`group`、`title`、`purpose`、`url`、`status`、`starred`、`created_at`、`updated_at`、`revision`、`connection`、`previous`（用過的網址）。
- 新增時 `url` 與 `title` 必填，`purpose`、`group`（分組名稱）、`status`、`starred` 選填。`status` 為 `active`、`old`、`broken`。
- 修改另可送 `document`（搬到另一本）與 `connection`。改標題、用途或網址時要附 `revision`；別人先改過則回 409 `code: "link_changed"` 與最新的 `item`。
- 同一個網址全站只能存一次。重複時回 409 `code: "duplicate_link"`，並附 `state`（`active`、`trashed`、`removed`）與既有的 `item`。
- `check` 的 `state`：`new`、`invalid`、`repeated`、`active`、`trashed`、`removed`、`previous`。
- `change` 的內容是 `{"items": [{"id", "group", "status", "document"}], "order": [分組名稱]}`，全部成功或全部不變。
- 一本最多 500 個連結。連線的 `state` 為 `active`、`expired`、`signed_out`，每人最多 10 個。

### 網頁剪藏

原始碼：`clipper/`，擴充功能在 `extension/`。設計見 [WEB_CLIPPER_PLAN.md](WEB_CLIPPER_PLAN.md)。

前六個端點只接受擴充功能的憑證（`Authorization: Bearer`，scope `clip`），不接受網站的登入；這個憑證也不能用在其他 API。登入流程與下一節相同，差別是登入頁為 `/identity/clip/authorize`、`client_id` 為 `chrome-clipper`。

| 方法與路徑 | 用途 |
| --- | --- |
| `GET /api/clipper/options/` | 站名、集合、標籤、上限與 `min_version` |
| `POST /api/clipper/check/` | 這個網址是否收藏過 `{"url"}` |
| `POST /api/clipper/drafts/` | 開始一次收藏（201） |
| `POST /api/clipper/drafts/<id>/images/` | 上傳一張圖片（欄位 `file`），回傳 `id`（201） |
| `POST /api/clipper/drafts/<id>/finish/` | 建立文件（201）；重送回 200 |
| `DELETE /api/clipper/drafts/<id>/` | 取消（204） |
| `GET /api/clipper/connections/` | 自己的連線 |
| `DELETE /api/clipper/connections/<id>/` | 刪除連線 |
| `POST /api/clipper/connections/<id>/stop/` | 停用連線 |
| `GET`、`PUT /api/admin/clipper/` | 功能開關 `{"enabled"}` |

- `finish` 的 `url`、`title`、`markdown` 必填，`category`、`tags`、`author`、`published_on`、`again` 選填。內文用 `clip-image:<圖片 id>` 標出圖片位置。
- 網址收藏過時回 409，附上 `clipped`（原本那篇），沒有存第二份；送 `again: true` 才會再存一份。
- 收藏的文章在 `GET /api/documents/<id>/` 多了 `clipped`：`url`、`site`、`author`、`published_on`、`clipped_at`。其他文件為 `null`。這些文章不能發布。

## 12. AI 工具連線（OAuth 與 MCP）

原始碼：`linkbooks/oauth.py`、`linkbooks/mcp.py`、`linkbooks/registering.py`。設計見 [LINK_CONNECT_PLAN.md](LINK_CONNECT_PLAN.md)。

### OAuth 2.1

| 方法與路徑 | 用途 |
| --- | --- |
| `GET /.well-known/oauth-protected-resource/api/connect/mcp` | 受保護資源的說明 |
| `GET /.well-known/oauth-authorization-server` | 授權伺服器的說明 |
| `GET`、`POST /identity/o/authorize` | 登入與同意頁（HTML，限管理員，需再確認） |
| `POST /identity/o/api/token` | 換取或更新 token |
| `POST /identity/o/api/revoke` | 撤銷 token |

- 只支援授權碼流程加 PKCE（S256），以及 refresh token。用戶端是公開型，沒有密鑰，也不開放自行註冊。
- 目前唯一的用戶端是 `claude-code`，回呼網址固定為 `http://localhost:47123/callback` 或 `http://127.0.0.1:47123/callback`。
- scope 是 `connect`。access token 1 小時有效，授權碼 5 分鐘有效。
- 連線在同意時選擇 30、90 或 365 天，更新 token 不會延長這個期限。

### MCP 端點

`POST /api/connect/mcp`，標頭 `Authorization: Bearer <access token>`。

- 格式是 JSON-RPC 2.0，一次一則訊息，不保存狀態。
- 協定版本：`2025-11-25`、`2025-06-18`、`2025-03-26`。
- 方法：`initialize`、`ping`、`tools/list`、`tools/call`。沒有 `id` 的通知回 202。
- token 無效時回 401，`WWW-Authenticate` 指向受保護資源的說明。

| 工具 | 參數（粗體必填） | 用途 |
| --- | --- | --- |
| `list_books` | 無 | 可用的連結本與分組 |
| `find_links` | `query`、`limit`（最多 50） | 找這個連線登記過的連結 |
| `register_link` | **`url`**、**`title`**、`purpose`、`book`、`group`、`updated_at` | 登記或更新 |
| `replace_link` | **`old_url`**、**`new_url`** | 更換網址 |
| `set_link_status` | **`url`**、**`status`** | 標示 `active`、`old`、`broken` |

工具只看得到連線勾選的連結本，以及這個連線自己登記的連結。人在網站上改過的標題與用途不會被覆寫。`group` 是分組名稱，不存在時自動新增；已經有分組的連結再登記時不會移動。工具執行失敗時，HTTP 仍是 200，結果中的 `isError` 為 `true`。

## 13. 人臉辨識

原始碼：`faces/api.py`、`faces/people_api.py`。設計見 [AI_SERVICE_PLAN.md](AI_SERVICE_PLAN.md)。全部只限管理員。

### 設定

| 方法與路徑 | 用途 |
| --- | --- |
| `GET /api/admin/faces/` | 設定、服務狀態、模型與處理進度 |
| `PUT /api/admin/faces/` | 修改設定，可只送要改的欄位；開啟時自動下載模型 |
| `DELETE /api/admin/faces/` | 刪除全部人臉資料並關閉功能（需再確認）；照片保留 |
| `POST /api/admin/faces/download/` | 重新下載模型 |
| `POST /api/admin/faces/reprocess/` | 重新處理 `{"scope": "all|failed"}`，預設 `failed` |

設定：`enabled`、`paused`、`threshold`（0.3–0.8）、`margin`（0–0.2）、`min_size`（20–400 px）。

### 人物與人臉

以下都接在 `/api/faces/` 之後。清單使用 `offset` 與 `limit`（預設 60，最多 200）。人物、人臉與工作的 id 是整數。

| 方法與路徑 | 用途 |
| --- | --- |
| `GET status/` | `enabled`、`has_data`、`pending`、`unnamed` |
| `GET people/` | 人物清單；`?hidden=1` 包含隱藏的 |
| `GET people/<id>/` | 單一人物 |
| `PATCH people/<id>/` | 修改 `name`、`hidden`、`cover`（人臉 id） |
| `DELETE people/<id>/` | 刪除人物，人臉回到未命名（204） |
| `POST people/<id>/merge/` | 合併到另一人 `{"into"}` |
| `GET people/<id>/photos/` | 這個人的照片；`?with=2,3` 只列同時有這些人的 |
| `GET people/<id>/faces/` | 待確認的人臉；`?state=confirmed` 為已確認 |
| `POST people/<id>/similar/` | 找相似的人臉 `{"threshold"}`（0.2–0.9），回 202 與工作 |
| `GET jobs/<id>/` | 工作進度：`pending`、`done`、`failed`，完成時附 `faces` |
| `GET unnamed/` | 未命名的人臉 |
| `GET together/?people=1,2` | 同時有這些人的照片，2–10 人 |
| `POST faces/` | 批次處理人臉 |
| `GET faces/<id>/crop/` | 單張人臉的小圖（WebP） |

`POST faces/` 的內容是 `{"action", "faces": [1–500 個], "person", "name"}`，回 `{"done"}`：

| `action` | 作用 | 另需欄位 |
| --- | --- | --- |
| `confirm`、`reject` | 是、不是這個人 | `person` |
| `name` | 命名；沒有這個人時會新增 | `person` 或 `name` |
| `unassign` | 移出，回到未命名 | |
| `ignore`、`unignore` | 忽略、取消忽略 | |

## 14. Telegram 通知

原始碼：`messaging/api.py`、`messaging/events.py`。設計見 [MESSAGING_PLAN.md](MESSAGING_PLAN.md)。全部只限管理員，路徑都接在 `/api/admin/messaging/` 之後。

| 方法與路徑 | 用途 |
| --- | --- |
| `GET`（根路徑） | Bot、服務、綁定、事件與最近 20 則訊息 |
| `PUT token/` | 設定 Bot token `{"token"}`（需再確認）；會先向 Telegram 驗證 |
| `DELETE token/` | 移除 Bot token（需再確認） |
| `POST link/` | 產生 10 分鐘有效的綁定連結與 QR code（需再確認，201） |
| `GET link/<id>/` | 綁定狀態：`waiting`、`linked`、`expired` |
| `DELETE link/` | 解除自己的綁定 |
| `PUT events/` | 通知開關 `{"events": {事件: true}, "include_own"}` |
| `POST test/` | 傳送測試通知給自己（201） |
| `PUT uploads/` | 照片上傳設定 `{"enabled", "default_album", "new_album_category"}` |

- token 只寫入、不讀出，頁面只顯示末四碼。由 `.env` 的 `TELEGRAM_BOT_TOKEN` 設定時，不能從網站修改。
- Bot 的 `state`：`ok`、`missing`、`undecryptable`、`invalid`、`offline`、`error`。
- 事件：`backup_failed`、`disk_low`、`backup_worker_down`、`backup_overdue`、`backup_done`、`site_operation_done`、`admin_added`、`mfa_disabled`、`login_failures`、`comment_new`、`document_created`、`publication_changed`、`member_activated`。

## 15. 後端呼叫的服務

### ai 服務（內部）

位址由 `AI_URL` 設定，預設 `http://ai:8000`。只在 Compose 內部網路提供，沒有驗證，不可對外開放。伺服器在 `ai/app/server.py`，用戶端在 `backend/faces/client.py`。

| 方法與路徑 | 用途 |
| --- | --- |
| `GET /health` | 狀態、模型是否已下載與載入、記憶體用量 |
| `GET /models` | 可用模型、授權與下載進度 |
| `POST /models/<name>/download` | 在背景下載模型（202） |
| `POST /face/analyze?model=<name>` | 分析一張圖片；內容是圖片本身，最多 20 MB、長邊 4096 px |

分析結果有 `model`、`width`、`height`、`faces`。每張臉有 `box`、`landmarks`（都是相對於圖片大小的比例）、`score`、`quality`（`size`、`blur`、`yaw`）與 `embedding`（512 個 float32，little-endian，Base64）。

錯誤格式是 `{"error"}`：`unknown_model` 404、`not_found` 404、`bad_size` 400 或 413、`model_missing` 409、`bad_image` 422。目前唯一的模型是 `buffalo_l`，從 InsightFace 的 GitHub 下載並核對 SHA-256；它的授權只限非商業研究用途。

### 外部服務

都是選用的；沒有設定時，不影響其他功能。

| 服務 | 用途 | 使用的 API | 設定 |
| --- | --- | --- | --- |
| Telegram Bot API（`api.telegram.org`） | 通知、綁定與照片上傳 | `getMe`、`getUpdates`、`sendMessage`、`editMessageText`、`answerCallbackQuery`、`getFile` 與檔案下載 | 管理中心或 `TELEGRAM_BOT_TOKEN` |
| Google OAuth 2.0／OpenID Connect | 用已連結的 Google 帳號登入 | 由 django-allauth 處理，使用 PKCE，不保存 token | `GOOGLE_CLIENT_ID`、`GOOGLE_CLIENT_SECRET` |
| SMTP | 邀請、密碼重設與帳號通知 | SMTP | `SMTP_HOST` 等 `SMTP_*` |
| GitHub Releases | 下載人臉模型 | HTTPS 下載，由 ai 服務執行 | 無 |

Telegram 使用長輪詢，沒有 webhook，所以不需要對外開放端點。收發訊息由 `messenger` 服務負責；網站只在設定 token 時呼叫 `getMe`。

## 16. 附錄：共用物件

### 文件

```json
{
  "id": "…", "title": "…", "format": "md",
  "category": "…", "category_name": "…",
  "tags": [{"id": "…", "name": "…"}],
  "current_version": {"…": "見下方"},
  "updated_at": "…",
  "presentation": "article", "gallery_layout": "",
  "cover_image": null, "html_mode": "static", "comments_enabled": true
}
```

- `format`：`md`、`html`
- `presentation`：`article`、`gallery`、`mistakes`、`links`
- `cover_image`：`null`，或 `{"id", "url", "thumb", "width", "height", "crop", "cropped"}`

### 版本

| 欄位 | 說明 |
| --- | --- |
| `id`、`number` | id 與版號。版號不會重複使用 |
| `filename`、`sha256`、`size` | 原始檔資訊 |
| `note` | 備註 |
| `source` | `create`、`upload`、`markdown_edit`、`restore` |
| `created_at`、`created_by`、`author` | 時間、成員 id 與顯示名稱 |
| `restored_from`、`restored_from_number` | 還原自哪個版本 |

### 集合樹節點

`/api/public/collections/` 的 `results`，以及兩個 `nav/` 端點的 `collections` 使用：`id`、`name`、`color`、`parent`、`depth`、`article_count`（直接包含）、`total_count`（含子集合）。
