"""Create a Markdown document without uploading, then write it in the editor.
Throwaway documents are permanently deleted at the end."""
from playwright.sync_api import sync_playwright

from harness import BASE, check, finish, login, out, stamp

created = []


def editor_text(pg):
    pg.wait_for_timeout(150)
    return pg.evaluate("""() => [...document.querySelectorAll('.md-editor .view-line')]
      .sort((a, b) => parseFloat(a.style.top) - parseFloat(b.style.top)).map(l => l.textContent.replace(/\\u00a0/g, ' ')).join('\\n')""")
def dialog(pg):
    d = pg.locator(".p-dialog", has_text="新增 Markdown 文件"); d.wait_for(); return d

with sync_playwright() as p:
    b = p.chromium.launch()
    c, pg, _ = login(b, "editor")
    collections = c.request.get(f"{BASE}/api/categories/").json()
    ui = next(x for x in collections if x["name"] == "UI 測試")
    try:
        # From the library
        pg.goto(f"{BASE}/app/library/"); pg.wait_for_load_state("networkidle")
        pg.get_by_role("button", name="新增 Markdown").click()
        d = dialog(pg)
        check("title field focused", lambda: pg.evaluate("document.activeElement?.id") == "new-markdown-title")
        check("create disabled without a title", lambda: d.get_by_role("button", name="建立").is_disabled())
        d.locator("#new-markdown-title").fill("   ")
        check("blank title still disabled", lambda: d.get_by_role("button", name="建立").is_disabled())
        title = f"新增測試 {stamp}"
        d.locator("#new-markdown-title").fill(title)
        pg.screenshot(path=str(out / "create-dialog-1440.png"))
        d.get_by_role("button", name="建立").click()
        pg.wait_for_url("**/app/docs/**"); pg.locator(".md-editor .monaco-editor").wait_for(timeout=15000); pg.wait_for_timeout(600)
        doc_id = pg.url.split("/app/docs/")[1].split("/")[0]; created.append((doc_id, title))
        check("opens in split preview", lambda: pg.locator(".mode.on").inner_text().strip() == "分割預覽" and pg.locator(".preview").count() == 1)
        check("mode query removed from the address", "mode=" not in pg.url, pg.url)
        check("v1 holds the title", lambda: editor_text(pg).startswith(f"# {title}"))
        status = pg.locator(".md-editor .status").inner_text()
        check("cursor below the title", "第 3 行" in status, status)
        pg.keyboard.insert_text("第一段內容。")
        check("typing lands below the title", lambda: editor_text(pg) == f"# {title}\n\n第一段內容。", lambda: editor_text(pg))
        pg.keyboard.press("Control+s"); pg.keyboard.press("Enter")
        pg.locator(".p-toast-message", has_text="已儲存為 v2").wait_for(timeout=8000)
        detail = c.request.get(f"{BASE}/api/documents/{doc_id}/").json()
        check("saved as v2, uncategorised", detail["current_version"]["number"] == 2 and detail["category"] is None)
        pg.locator(".mode", has_text="閱讀").click(); pg.wait_for_timeout(300)
        if pg.get_by_role("tab", name="版本").count() == 0:
            pg.locator("button[aria-controls='doc-inspector']").click()
        pg.get_by_role("tab", name="版本").click(); pg.wait_for_timeout(600)
        v1 = pg.locator(".timeline li", has=pg.locator(".number", has_text="v1"))
        check("v1 labelled 建立文件", lambda: "建立文件" in v1.inner_text(), lambda: v1.inner_text())
        pg.get_by_role("tab", name="活動").click(); pg.wait_for_timeout(600)
        check("activity says 新增了文件", lambda: "新增了文件" in pg.locator(".inspector").inner_text())

        # From a collection page: that collection is the default
        pg.goto(f"{BASE}/app/collections/{ui['id']}/"); pg.wait_for_load_state("networkidle")
        pg.get_by_role("button", name="新增 Markdown").click(); d = dialog(pg)
        check("collection page: collection preselected", lambda: "UI 測試" in d.locator(".p-select").first.inner_text())
        title2 = f"集合頁新增 {stamp}"
        d.locator("#new-markdown-title").fill(title2); d.get_by_role("button", name="建立").click()
        pg.wait_for_url("**/app/docs/**"); pg.locator(".md-editor .monaco-editor").wait_for(timeout=15000)
        doc2 = pg.url.split("/app/docs/")[1].split("/")[0]; created.append((doc2, title2))
        check("created in that collection", lambda: c.request.get(f"{BASE}/api/documents/{doc2}/").json()["category"] == ui["id"])

        # From the home page and the command palette
        pg.goto(f"{BASE}/app/"); pg.wait_for_load_state("networkidle")
        pg.get_by_role("button", name="新增 Markdown").click(); d = dialog(pg)
        check("home page entry", lambda: d.is_visible())
        d.get_by_role("button", name="取消").click(); pg.wait_for_timeout(300)
        pg.keyboard.press("Control+k"); pg.wait_for_timeout(300); pg.keyboard.insert_text("新增 Markdown"); pg.wait_for_timeout(500)
        pg.screenshot(path=str(out / "create-palette.png"))
        first = pg.locator(".palette .option").first.inner_text()
        check("palette: matching action ranks first", "新增 Markdown 文件" in first, first)
        pg.keyboard.press("Enter"); d = dialog(pg)
        check("command palette entry, uncategorised on home", lambda: d.is_visible() and "未分類" in d.locator(".p-select").first.inner_text())
        d.get_by_role("button", name="取消").click(); pg.wait_for_timeout(300)
        pg.keyboard.press("Control+k"); pg.wait_for_timeout(300); pg.keyboard.insert_text("上傳"); pg.wait_for_timeout(500)
        pg.keyboard.press("Enter"); pg.wait_for_timeout(400)
        check("palette: 上傳 + Enter runs the upload action", lambda: pg.url.rstrip("/").endswith("/app") and pg.locator(".palette").count() == 0)
        pg.keyboard.press("Escape")
        bg = pg.get_by_role("button", name="新增 Markdown").evaluate("e => getComputedStyle(e).backgroundColor")
        up = pg.get_by_role("button", name="上傳文件").evaluate("e => getComputedStyle(e).backgroundColor")
        check("create button is filled like upload", bg == up and bg not in ("rgba(0, 0, 0, 0)", "transparent"), bg)
        pg.screenshot(path=str(out / "create-home-buttons.png"))

        # Leaving right away keeps the document (v1 only) and needs no confirmation
        c.close()

        cv, pgv, _ = login(b, "viewer")
        pgv.goto(f"{BASE}/app/library/"); pgv.wait_for_load_state("networkidle")
        check("viewer: no entry in library", lambda: pgv.get_by_role("button", name="新增 Markdown").count() == 0)
        pgv.goto(f"{BASE}/app/docs/{doc_id}/?mode=split"); pgv.wait_for_load_state("networkidle"); pgv.wait_for_timeout(600)
        check("viewer: ?mode=split ignored", lambda: pgv.locator(".md-editor").count() == 0 and pgv.locator(".reading").count() == 1)
        cv.close()

        cd, pgd, _ = login(b, "editor", 500, 900, True)
        pgd.goto(f"{BASE}/app/library/"); pgd.wait_for_load_state("networkidle")
        check("500 dark: buttons fit", lambda: pgd.evaluate("document.documentElement.scrollWidth") <= 500)
        pgd.get_by_role("button", name="新增 Markdown").click(); dialog(pgd); pgd.wait_for_timeout(300)
        check("500 dark: dialog fits", lambda: pgd.evaluate("document.documentElement.scrollWidth") <= 500)
        pgd.screenshot(path=str(out / "create-500-dark.png"))
        cd.close()
    finally:
        ca, pga, h = login(b, "admin")
        ok = []
        for doc, title in created:
            ca.request.delete(f"{BASE}/api/documents/{doc}/", headers=h)
            ok.append(ca.request.post(f"{BASE}/api/trash/{doc}/delete/", headers=h, data={"title": title, "confirm": True}).status in (200, 204))
        check("throwaway documents permanently deleted", lambda: created and all(ok))
        ca.close(); b.close()
finish(expected=("Failed to load resource",))
