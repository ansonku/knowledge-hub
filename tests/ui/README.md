# UI 測試

用真的瀏覽器（Chromium）操作網站。每次都起一份用完即丟的網站：自己的空資料庫、隨機密碼、埠號 18096，不會碰到開發站。

```bash
tests/ui/run.sh                   # 全部，約 5 分鐘
tests/ui/run.sh search drafts     # 只跑幾支
```

需要 Docker（不用 `sudo`）。第一次會下載 Playwright 的映像檔。截圖放在最後一行印出的資料夾；失敗時會多存當時的畫面（`*-fail-*.png`）和 `backend.log`。

| 測試 | 內容 |
|---|---|
| `sign_in` | 登入、登出、三種角色能做的事、回收桶與永久刪除 |
| `create_markdown` | 新增 Markdown 文件並編輯 |
| `drafts` | 草稿自動保存、還原、捨棄、衝突 |
| `versions` | 刪除單一版本 |
| `document_title` | 改標題、已公開文章的標題提示、重新發布 |
| `upload_and_organize` | 上傳多個檔案並設定集合與標籤 |
| `new_collection` | 新增集合與子集合 |
| `interrupted` | 回應傳到一半中斷：說明無法載入、可以重試，不會當成空的內容 |
| `search` | 搜尋片段與標示、排序、指令面板、閱讀入口、公開站 |
| `bulk_withdraw` | 一次下架多篇公開文章 |
| `mistakes` | 錯題本：加照片、筆記、篩選、Viewer、手機 |
| `linkbooks` | 連結本：開關、加連結、重複、分組、星號、復原、搬到另一本、Editor 看不到、手機 |
| `clipper` | 網頁剪藏：真的擴充功能登入、收藏、重複、圖片下載不到、關掉視窗繼續存、停用後重新登入、總開關、登出 |
| `connections` | AI 工具連線：允許頁面、設定、停用、重新登入、刪除、上限、由哪個連線更新、稽核、手機 |
| `linkmany` | 一次整理很多個連結：選取、整組、搜尋後全選、移到分組、復原、改狀態、搬到另一本、移除、手機 |

## 寫新的測試

- 一支測試是一個普通的 Python 程式，共用的部分在 `harness.py`：`login()`、`visit()`、`check()`、`finish()`。`fixtures.py` 建立帳號和共用的集合、標籤。
- 檢查畫面或伺服器的狀態時，把條件寫成函式：`check("名稱", lambda: …)`。它會一直重試到成立，最多 8 秒，機器慢時才不會誤判。不要靠固定的等待時間。
- 會改變資料的動作（按鈕、`post`、`delete`）不要放進 `lambda`，重試時會重複執行。
- 自己建立的文件、集合最後要刪掉，標題加上 `stamp`。
