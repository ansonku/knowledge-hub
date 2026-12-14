"""Creating collections in a dialog over the current page."""
from playwright.sync_api import sync_playwright

from harness import BASE, check, finish, login, out, stamp


dialog = lambda pg: pg.locator(".p-dialog", has_text="集合")
plus = lambda pg: pg.locator(".sidebar button[aria-label=新增集合]")
active_row = lambda pg: pg.locator(".sidebar [aria-current=page]").inner_text().strip() if pg.locator(".sidebar [aria-current=page]").count() else None
def collection_id(pg):
    pg.wait_for_url("**/app/collections/*/"); return pg.url.rstrip("/").split("/")[-1]

top_name, child_name = f"集合 {stamp}", f"子集合 {stamp}"
created = []
with sync_playwright() as p:
    b = p.chromium.launch()
    c, pg, h = login(b, "editor")
    try:
        # ---- From the home page: a top-level collection ----
        pg.wait_for_load_state("networkidle")
        plus(pg).click(); dialog(pg).wait_for(); pg.wait_for_timeout(300)
        check("sidebar + opens a dialog without leaving the page", lambda: pg.url.endswith("/app/") and dialog(pg).locator(".p-dialog-title").inner_text() == "新增集合")
        check("the name field has the focus", lambda: pg.evaluate("document.activeElement?.id") == "collection-name")
        check("no current collection: starts at the top level", lambda: "建立在最上層" in dialog(pg).inner_text())
        pg.screenshot(path=str(out / "newcollection-dialog.png"))
        pg.keyboard.type(top_name); pg.keyboard.press("Enter")
        top = collection_id(pg); created.append(top)
        pg.locator("h1", has_text=top_name).wait_for(); pg.wait_for_timeout(400)
        check("Enter creates it and opens its page", lambda: dialog(pg).count() == 0 and pg.locator("h1").inner_text() == top_name)
        check("the sidebar marks the new collection", lambda: active_row(pg) and top_name in active_row(pg), lambda: active_row(pg))
        check("a toast confirms", lambda: pg.get_by_text("已新增集合").count() >= 1)

        # ---- From that collection: a sub-collection by default ----
        plus(pg).click(); dialog(pg).wait_for(); pg.wait_for_timeout(300)
        check("inside a collection: starts under it", lambda: f"建立在「{top_name}」底下" in dialog(pg).inner_text()
              and top_name in dialog(pg).locator("#collection-parent").inner_text(), lambda: dialog(pg).inner_text()[:120])
        pg.keyboard.type(child_name); pg.locator(".swatch.ui-col-green").click()
        dialog(pg).get_by_role("button", name="新增集合").click()
        pg.wait_for_url(lambda url: top not in url and "/collections/" in url); child = collection_id(pg); created.insert(0, child)
        pg.locator("h1", has_text=child_name).wait_for(); pg.wait_for_timeout(400)
        crumbs = pg.locator("nav.crumbs, .breadcrumb, nav[aria-label]").first.inner_text() if pg.locator("nav.crumbs, .breadcrumb").count() else ""
        check("the sub-collection opens, under its parent", lambda: c.request.get(f"{BASE}/api/categories/{child}/").json()["parent"] == top)
        check("the sidebar shows it under the parent and marks it", lambda: active_row(pg) and child_name in active_row(pg), lambda: active_row(pg))
        pg.screenshot(path=str(out / "newcollection-created.png"))

        # ---- Changing the parent, Esc, duplicates ----
        plus(pg).click(); dialog(pg).wait_for(); pg.wait_for_timeout(300)
        dialog(pg).locator(".p-select-clear-icon").click(); pg.wait_for_timeout(200)
        check("clearing the parent switches to the top level", lambda: "建立在最上層" in dialog(pg).inner_text())
        pg.locator("#collection-name").fill(top_name); dialog(pg).get_by_role("button", name="新增集合").click(); pg.wait_for_timeout(800)
        check("a duplicate name is refused inside the dialog", lambda: dialog(pg).count() == 1 and dialog(pg).locator(".p-message").count() == 1
              and child in pg.url, lambda: dialog(pg).inner_text()[-80:])
        pg.keyboard.press("Escape"); pg.wait_for_timeout(400)
        check("Esc closes it and stays on the page", lambda: dialog(pg).count() == 0 and child in pg.url)

        # ---- Editing from the collection page ----
        pg.goto(f"{BASE}/app/collections/{top}/"); pg.locator("h1", has_text=top_name).wait_for()
        pg.get_by_role("button", name="編輯集合").click(); dialog(pg).wait_for(); pg.wait_for_timeout(300)
        check("edit dialog prefilled", lambda: pg.input_value("#collection-name") == top_name and dialog(pg).locator(".p-dialog-title").inner_text() == "編輯集合")
        pg.locator("#collection-parent").click(); pg.wait_for_timeout(300)
        options = pg.locator(".p-select-option").all_inner_texts()
        check("cannot move under itself or its children", lambda: not any(top_name in o or child_name in o for o in options), [o for o in options if "P15" in o])
        pg.keyboard.press("Escape"); pg.wait_for_timeout(200)
        pg.fill("#collection-desc", "的說明"); dialog(pg).get_by_role("button", name="儲存").click()
        pg.get_by_text("已更新集合").wait_for(); pg.wait_for_timeout(300)
        check("saving updates the page in place", lambda: pg.locator(".description").inner_text() == "的說明" and top in pg.url)

        # ---- 集合與標籤: stays on the page and marks the new row ----
        pg.goto(f"{BASE}/app/admin/taxonomy/"); pg.locator(".node").first.wait_for()
        pg.get_by_role("button", name=f"在「{top_name}」下新增子集合").click(); dialog(pg).wait_for(); pg.wait_for_timeout(300)
        check("row + starts under that row", lambda: f"建立在「{top_name}」底下" in dialog(pg).inner_text())
        pg.keyboard.type(f"管理頁 {stamp}"); pg.keyboard.press("Enter"); pg.wait_for_timeout(600)
        fresh = pg.locator(".node.fresh")
        check("the admin page stays and marks the new row", lambda: pg.url.endswith("/app/admin/taxonomy/") and fresh.count() == 1
              and f"管理頁 {stamp}" in fresh.inner_text())
        created.insert(0, fresh.get_attribute("data-collection"))
        check("no drawer any more", lambda: pg.locator(".p-drawer").count() == 0)
        c.close()

        # ---- Phone, dark ----
        d, pd, _ = login(b, "editor", 500, 860, dark=True)
        pd.goto(f"{BASE}/app/collections/{top}/"); pd.locator("h1", has_text=top_name).wait_for()
        pd.get_by_role("button", name="開啟導覽").click(); pd.wait_for_timeout(400)
        plus(pd).click(); dialog(pd).wait_for(); pd.wait_for_timeout(400)
        box = dialog(pd).bounding_box()
        check("500px: the menu closes and the dialog fits", lambda: box["x"] >= 0 and box["x"] + box["width"] <= 500 and f"建立在「{top_name}」底下" in dialog(pd).inner_text(), box)
        pd.screenshot(path=str(out / "newcollection-500-dark.png"))
        d.close()
    finally:
        a, pa, ha = login(b, "admin")
        for cid in created:
            if cid:
                r = a.request.delete(f"{BASE}/api/categories/{cid}/", headers=ha)
                check(f"test collection removed ({r.status})", r.status == 204)
    b.close()
finish(expected=("400",))
