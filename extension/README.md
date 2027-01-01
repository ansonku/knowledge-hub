# 網頁剪藏（Chrome 擴充功能）

按一下圖示，把目前這一頁的文章和圖片收藏到 KM，去掉廣告。計畫見 [WEB_CLIPPER_PLAN.md](../docs/docs/WEB_CLIPPER_PLAN.md)。
KM 要先由管理員打開網頁剪藏；目前只有管理員能連接。

## 安裝

1. 在 Chrome 打開 `chrome://extensions`，開啟右上角的「開發人員模式」。
2. 按「載入未封裝項目」，選這個資料夾（`extension/`）。
3. 按工具列的拼圖圖示，把「Knowledge Hub 網頁剪藏」釘選起來。
4. 打開一篇文章，按圖示。第一次填 KM 網址，按「登入並連接」，再按 Chrome 視窗裡的「允許」，然後在 KM 的頁面登入。
   Chrome 的視窗跳出來時，小視窗可能會自己關掉，完成後再按一次圖示就好。

有多個 KM 網站時不用再裝一次：在小視窗上方的「收藏到」選單選「連接另一個網站」，之後用選單選要存到哪一站。

程式更新後，在 `chrome://extensions` 按這個擴充功能的重新載入圖示，再重新整理文章頁面。

## 檔案

| 檔案 | 用途 |
|---|---|
| `hub.js` | 記住登入過的 KM 網站、登入、呼叫 API |
| `background.js` | 在背景存圖片和文章，小視窗關掉也會繼續 |
| `capture.js` | 在網頁裡擷取正文，轉成 Markdown |
| `drawings.js` | 把直接畫在網頁裡的 SVG 和圖例變成圖片 |
| `sites.js` | 個別網站的規則 |
| `pictures.js` | 下載圖片，不送來源網址和 Cookie |
| `popup.*` | 小視窗 |
| `vendor/` | 沒有修改的套件：Readability 0.6.0、turndown 7.2.5、turndown-plugin-gfm 1.0.2、markdown-it 15.0.3 |

測試：`tests/clipper/run.sh`，需要 Docker。
