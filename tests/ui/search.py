"""Search result snippets, highlights and the 最相關 order (library, command palette, public site, reading portal)."""
import time
from urllib.parse import quote

from playwright.sync_api import sync_playwright

from harness import BASE, check, finish, login, out, stamp, visit


def write(c, h, doc, body):
    base = c.request.get(f"{BASE}/api/documents/{doc}/").json()["current_version"]["id"]
    r = c.request.post(f"{BASE}/api/documents/{doc}/markdown/", headers=h, multipart={"file": {"name": "a.md", "mimeType": "text/markdown", "buffer": body.encode()}, "base_version": base})
    assert r.status == 201, r.text()

token = f"晶片{stamp}"
titles = {"body": f"內文命中 {stamp}", "title": f"{token} 指南", "tag": f"標籤命中 {stamp}"}
row_titles = lambda pg: [t.strip() for t in pg.locator("tbody .doc-title").all_inner_texts()]
with sync_playwright() as p:
    b = p.chromium.launch()
    a, pa, ha = login(b, "admin")
    ids = {}
    tag_id = None
    try:
        for key in ("body", "title", "tag"):
            ids[key] = a.request.post(f"{BASE}/api/documents/new/", headers=ha, data={"title": titles[key]}).json()["id"]
            time.sleep(1.1)  # distinct update times for the time orders
        write(a, ha, ids["body"], f"# {titles['body']}\n\n" + "前面的段落。" * 30 + f"這一段提到 **{token}** 的設定。" + "後面的段落。" * 30 + "\n")
        write(a, ha, ids["title"], f"# {titles['title']}\n\n說明。\n")
        write(a, ha, ids["tag"], f"# {titles['tag']}\n\n說明。\n")
        tag_id = a.request.post(f"{BASE}/api/tags/", headers=ha, data={"name": token}).json()["id"]
        a.request.patch(f"{BASE}/api/documents/{ids['tag']}/", headers=ha, data={"tags": [tag_id]})
        version = a.request.get(f"{BASE}/api/documents/{ids['body']}/").json()["current_version"]["id"]
        a.request.post(f"{BASE}/api/documents/{ids['body']}/publication/", headers=ha, data={"version": version, "title": titles["body"]})

        # ---- Library ----
        c, pg, h = login(b, "editor")
        pg.goto(f"{BASE}/app/library/"); pg.locator("#library-search").wait_for()
        check("search box explains several words", lambda: "空白" in pg.locator("#library-search").get_attribute("placeholder"))
        pg.locator("#library-search").fill(token); pg.wait_for_function(f"location.search.includes('q=')"); pg.wait_for_timeout(1200)
        check("most relevant first: title, tag, body", lambda: row_titles(pg) == [titles["title"], titles["tag"], titles["body"]], lambda: row_titles(pg))
        check("the order menu shows 最相關", lambda: "最相關" in pg.get_by_label("排序方式").inner_text())
        body_row = pg.locator("tbody tr", has_text=titles["body"])
        snippet = body_row.locator(".doc-snippet")
        check("a body match shows its snippet with the word marked", lambda: snippet.count() == 1 and snippet.locator("mark.search-hit").inner_text() == token
              and "**" not in snippet.inner_text() and snippet.inner_text().startswith("…"), lambda: snippet.inner_text() if snippet.count() else "none")
        check("a title match is marked in the title", lambda: pg.locator("tbody tr", has_text=titles["title"]).locator(".doc-title mark").inner_text() == token)
        check("a tag-only match says so", lambda: pg.locator("tbody tr", has_text=titles["tag"]).locator(".doc-fields").inner_text() == "符合：標籤")
        href = pg.locator("tbody tr", has_text=titles["body"]).locator(".doc-title").get_attribute("href")
        check("result links carry the words (hl)", lambda: f"hl={quote(token)}" in href or f"hl={token}" in href, href)
        pg.screenshot(path=str(out / "search-library.png"))
        pg.get_by_label("排序方式").click(); pg.locator(".p-select-option", has_text="最近更新").click(); pg.wait_for_timeout(1200)
        check("最近更新 can be chosen while searching", lambda: row_titles(pg) == [titles["tag"], titles["title"], titles["body"]]
              and "ordering=-updated_at" in pg.url, lambda: (row_titles(pg), pg.url))
        pg.get_by_label("排序方式").click(); pg.locator(".p-select-option", has_text="最相關").click(); pg.wait_for_timeout(1200)
        check("back to 最相關 (no ordering in the address)", lambda: "ordering" not in pg.url and row_titles(pg)[0] == titles["title"])
        pg.locator("#library-search").fill(""); pg.wait_for_timeout(1200)
        pg.get_by_label("排序方式").click(); pg.wait_for_timeout(300)
        options = pg.locator(".p-select-option").all_inner_texts()
        check("without words 最相關 is gone and 最近更新 is used", lambda: "最相關" not in options and "最近更新" in pg.get_by_label("排序方式").inner_text(), options)
        pg.keyboard.press("Escape")

        # ---- Command palette ----
        pg.keyboard.press("Control+k"); pg.locator(".palette input, [role=dialog] input").first.fill(token); pg.wait_for_timeout(1200)
        option = pg.locator("[role=option]", has_text=titles["body"])
        check("palette: the result shows a snippet with the word marked", lambda: option.locator(".snippet mark.search-hit").count() == 1, lambda: option.inner_text() if option.count() else "none")
        check("palette: a tag-only match says so", lambda: pg.locator("[role=option]", has_text=titles["tag"]).locator(".snippet").inner_text() == "符合：標籤")
        pg.screenshot(path=str(out / "search-palette.png"))
        option.click(); pg.wait_for_url(f"**/app/docs/{ids['body']}/**")
        check("palette: opening keeps the words (hl)", "hl=" in pg.url, pg.url)

        # ---- Phone, dark ----
        d, pd, _ = login(b, "editor", 500, 860, dark=True)
        pd.goto(f"{BASE}/app/library/?q={quote(token)}"); pd.wait_for_timeout(1500)
        check("500px: snippet shown, no sideways scrolling", lambda: pd.locator(".doc-snippet mark").count() >= 1 and pd.evaluate("document.documentElement.scrollWidth") <= 500)
        pd.screenshot(path=str(out / "search-library-500-dark.png"))
        d.close()

        # ---- Reading portal ----
        pg.goto(f"{BASE}/read/?q={quote(token)}"); pg.locator(".card").first.wait_for(timeout=15000); pg.wait_for_timeout(600)
        cards = [t.strip() for t in pg.locator(".card .card-title").all_inner_texts()]
        check("portal: most relevant first", cards == [titles["title"], titles["tag"], titles["body"]], cards)
        snip = pg.locator(".card", has_text=titles["body"]).locator(".card-excerpt")
        check("portal: the card shows the matching piece, marked", lambda: snip.count() == 1 and snip.locator("mark").inner_text() == token)
        check("portal: cards link with the words", lambda: "hl=" in pg.locator(".card", has_text=titles["body"]).get_attribute("href"))
        c.close()

        # ---- Public site ----
        v, pv = visit(b)
        pv.goto(f"{BASE}/articles/?q={quote(token)}"); pv.locator(".card").first.wait_for(timeout=15000); pv.wait_for_timeout(600)
        cards = [t.strip() for t in pv.locator(".card .card-title").all_inner_texts()]
        check("public: only the published article", cards == [titles["body"]], cards)
        snip = pv.locator(".card-excerpt")
        check("public: snippet from the published text, marked", lambda: snip.count() == 1 and snip.locator("mark").inner_text() == token and "前面的段落" in snip.inner_text())
        pv.screenshot(path=str(out / "search-public.png"))
        v.close()
    finally:
        for key, doc in ids.items():
            a.request.delete(f"{BASE}/api/documents/{doc}/publication/", headers=ha)
            a.request.delete(f"{BASE}/api/documents/{doc}/", headers=ha)
            r = a.request.post(f"{BASE}/api/trash/{doc}/delete/", headers=ha, data={"title": titles[key], "confirm": True})
            check(f"throwaway document {key} permanently deleted", r.status in (200, 204), r.status)
        if tag_id:
            check("throwaway tag deleted", a.request.delete(f"{BASE}/api/tags/{tag_id}/", headers=ha).status == 204)
    b.close()
finish(expected=("403",))
