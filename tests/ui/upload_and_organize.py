"""Set collection and tags for a finished upload batch from the upload tray.
Uploads two throwaway documents and permanently deletes them."""
from playwright.sync_api import sync_playwright

from harness import BASE, check, finish, login, out, results, stamp

NAMES = [f"整批設定測試 A {stamp}", f"整批設定測試 B {stamp}"]

def pick(pg, field_id, option):
    pg.locator(f".p-dialog #{field_id}").locator("xpath=ancestor::*[contains(@class,'p-select') or contains(@class,'p-multiselect')][1]").click()
    pg.locator(".p-select-overlay, .p-multiselect-overlay").get_by_role("option", name=option, exact=True).first.click()
    pg.keyboard.press("Escape") if "tags" in field_id else None

with sync_playwright() as p:
    b = p.chromium.launch()
    c, pg, headers = login(b, "admin")
    categories = c.request.get(f"{BASE}/api/categories/").json(); tags = c.request.get(f"{BASE}/api/tags/").json()
    ui_collection = next(x for x in categories if x["name"] == "UI 測試"); ui_tag = next(x for x in tags if x["name"] == "UI 測試標籤")
    ids = []
    try:
        pg.goto(f"{BASE}/app/library/"); pg.wait_for_load_state("networkidle")
        held = []
        pg.route("**/api/documents/", lambda route: held.append(route) if route.request.method == "POST" else route.continue_())
        with pg.expect_file_chooser() as chooser:
            pg.locator(".upload-button").click()
        chooser.value.set_files([{"name": f"{n}.md", "mimeType": "text/markdown", "buffer": f"# {n}\n".encode()} for n in NAMES])
        pg.locator(".tray").wait_for(); pg.wait_for_timeout(300)
        check("no organize button while uploading", lambda: pg.locator(".tray .organize").count() == 0)
        pg.unroute("**/api/documents/")
        for route in held: route.continue_()
        pg.locator(".tray .organize").wait_for(timeout=10000)
        # The first file was held; the queue sends the second after it.
        pg.locator(".tray .organize", has_text="（2 份）").wait_for(timeout=10000)
        check("button shows the batch size", lambda: pg.locator(".tray .organize").inner_text().strip() == "設定集合與標籤（2 份）")
        listing = c.request.get(f"{BASE}/api/documents/", params={"q": f"整批設定測試"}).json()["results"]
        by_title = {d["title"]: d["id"] for d in listing}
        # The list is ordered by last update, not upload order: map by title.
        ids = [by_title[n] for n in NAMES if n in by_title]
        check("two documents created, uncategorised, no tags", lambda: len(ids) == 2 and all(d["category"] is None and not d["tags"] for d in listing if d["id"] in ids))

        pg.locator(".tray .organize").click()
        dialog = pg.locator(".p-dialog", has_text="設定集合與標籤"); dialog.wait_for()
        check("dialog lists the batch", lambda: all(n in dialog.inner_text() for n in NAMES) and "2 份文件" in dialog.inner_text())
        check("apply disabled until something changes", lambda: dialog.get_by_role("button", name="套用").is_disabled())
        check("link to taxonomy page", lambda: dialog.get_by_role("link", name="集合與標籤").count() == 1)
        pick(pg, "organize-category", "UI 測試")
        pick(pg, "organize-tags", "UI 測試標籤")
        pg.screenshot(path=str(out / "organize-dialog-1440.png"))
        dialog.get_by_role("button", name="套用").click()
        pg.locator(".p-toast-message", has_text="已更新 2 份文件").wait_for(timeout=8000)
        docs = [c.request.get(f"{BASE}/api/documents/{i}/").json() for i in ids]
        check("collection and tag applied to both", lambda: all(d["category"] == ui_collection["id"] and [t["id"] for t in d["tags"]] == [ui_tag["id"]] for d in docs), lambda: str([(d["category"], d["tags"]) for d in docs]))
        targets = pg.locator(".tray .target").all_inner_texts()
        check("tray shows the new destination", lambda: targets and all("UI 測試" in t for t in targets), lambda: str(targets))
        activity = c.request.get(f"{BASE}/api/documents/{ids[0]}/activity/").json()
        rows = activity.get("results", activity)
        check("one activity entry with both changes", lambda: sum(1 for r in rows if r["action"] == "metadata") == 1)

        # Back to uncategorised: tags stay
        pg.locator(".tray .organize").click(); dialog.wait_for()
        pick(pg, "organize-category", "未分類")
        dialog.get_by_role("button", name="套用").click()
        pg.locator(".p-toast-message", has_text="已更新 2 份文件").nth(0).wait_for(timeout=8000); pg.wait_for_timeout(500)
        docs = [c.request.get(f"{BASE}/api/documents/{i}/").json() for i in ids]
        check("collection only: tags kept", lambda: all(d["category"] is None and [t["id"] for t in d["tags"]] == [ui_tag["id"]] for d in docs))

        # A trashed document: nothing changes, and the dialog explains
        c.request.delete(f"{BASE}/api/documents/{ids[1]}/", headers=headers)
        pg.locator(".tray .organize").click(); dialog.wait_for()
        pick(pg, "organize-category", "UI 測試")
        dialog.get_by_role("button", name="套用").click(); pg.wait_for_timeout(800)
        check("trashed document: message, nothing changed",
              lambda: "移入回收桶" in dialog.inner_text() and c.request.get(f"{BASE}/api/documents/{ids[0]}/").json()["category"] is None, lambda: dialog.inner_text())
        dialog.get_by_role("button", name="取消").click()

        # The new-version dialog still works
        pg.goto(f"{BASE}/app/library/?q={NAMES[0]}"); pg.wait_for_load_state("networkidle")
        pg.get_by_role("button", name=f"{NAMES[0]} 的更多操作").click()
        pg.get_by_role("menuitem", name="新增版本").click()
        version = pg.locator(".p-dialog", has_text="新增版本"); version.wait_for()
        check("new-version dialog has no collection or tag fields", lambda: "集合" not in version.inner_text() and "標籤" not in version.inner_text())
        with pg.expect_file_chooser() as chooser:
            version.get_by_role("button", name="選擇檔案").click()
        chooser.value.set_files({"name": "v2.md", "mimeType": "text/markdown", "buffer": f"# {NAMES[0]}\n\nv2\n".encode()})
        version.get_by_role("button", name="建立新版本").click()
        pg.locator(".p-toast-message", has_text="已建立新版本").wait_for(timeout=8000)
        check("new version created", lambda: c.request.get(f"{BASE}/api/documents/{ids[0]}/").json()["current_version"]["number"] == 2)
        c.close()

        # Phone width, dark: tray and dialog fit
        c2, pg2, _ = login(b, "admin", 500, 900, dark=True)
        pg2.goto(f"{BASE}/app/library/"); pg2.wait_for_load_state("networkidle")
        with pg2.expect_file_chooser() as chooser:
            pg2.locator(".upload-button").click()
        name = f"整批設定測試 C {stamp}"
        chooser.value.set_files({"name": f"{name}.md", "mimeType": "text/markdown", "buffer": f"# {name}\n".encode()})
        pg2.locator(".tray .organize").wait_for(timeout=10000)
        ids += [d["id"] for d in c2.request.get(f"{BASE}/api/documents/", params={"q": name}).json()["results"] if d["title"] == name]
        pg2.locator(".tray .organize").click(); pg2.locator(".p-dialog", has_text="設定集合與標籤").wait_for(); pg2.wait_for_timeout(300)
        check("500 dark: no overflow with dialog open", lambda: pg2.evaluate("document.documentElement.scrollWidth") <= 500)
        pg2.screenshot(path=str(out / "organize-500-dark.png"))
        c2.close()
    finally:
        c3, pg3, h = login(b, "admin")
        trash = {d["id"]: d["title"] for d in c3.request.get(f"{BASE}/api/trash/").json()["results"]}
        for i in ids:
            if i not in trash: c3.request.delete(f"{BASE}/api/documents/{i}/", headers=h)
        trash = {d["id"]: d["title"] for d in c3.request.get(f"{BASE}/api/trash/").json()["results"]}
        gone = [c3.request.post(f"{BASE}/api/trash/{i}/delete/", headers=h, data={"title": trash[i], "confirm": True}).status in (200, 204) for i in ids if i in trash]
        check("throwaway documents permanently deleted", lambda: ids and all(gone) and len(gone) == len(ids))
        c3.close()
    b.close()
finish(expected=("400", "Failed to load resource"))
