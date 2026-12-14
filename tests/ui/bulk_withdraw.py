"""Bulk withdraw in a collection: button per role, counts, select all, confirm, result, phone/dark."""
from playwright.sync_api import sync_playwright

from harness import BASE, check, finish, login, out, stamp

with sync_playwright() as p:
    b = p.chromium.launch()
    a, pg, h = login(b, "admin"); r = a.request
    cat = r.post(f"{BASE}/api/categories/", headers=h, data={"name": f"下架測試 {stamp}"}).json()["id"]
    docs = {}
    def publish(pk):
        d = r.get(f"{BASE}/api/documents/{pk}/").json()
        assert r.post(f"{BASE}/api/documents/{pk}/publication/", headers=h, data={"version": d["current_version"]["id"], "title": d["title"]}).ok
    public = lambda: [k for k, pk in docs.items() if r.get(f"{BASE}/api/public/articles/{pk}/").ok]
    url = f"{BASE}/app/collections/{cat}/"
    def open_list(page):
        page.goto(url); page.locator("tbody .check").first.wait_for(timeout=15000)
    button = lambda page: page.locator(".bulk-button", has_text="下架")
    try:
        for k in "甲乙丙丁":
            docs[k] = r.post(f"{BASE}/api/documents/new/", headers=h, data={"title": f"下架測試 {k} {stamp}", "category": cat}).json()["id"]
        for k in "甲乙丙": publish(docs[k])
        check("three public", lambda: len(public()) == 3)
        open_list(pg)
        pg.get_by_label(f"選取 下架測試 丁 {stamp}").check()
        check("private only: disabled", lambda: button(pg).is_disabled())
        pg.get_by_label(f"選取 下架測試 甲 {stamp}").check()
        check("counts public ones", lambda: button(pg).inner_text() == "下架（1）", lambda: button(pg).inner_text())
        pg.get_by_label("選取本頁所有文件").check()
        check("select all", lambda: button(pg).inner_text() == "下架（3）", lambda: button(pg).inner_text())
        button(pg).click(); dlg = pg.locator("[role=alertdialog]"); dlg.wait_for(); pg.wait_for_timeout(400)
        check("confirm text", lambda: "3 篇公開文章" in dlg.inner_text() and "另外 1 份沒有公開" in dlg.inner_text(), lambda: dlg.inner_text())
        pg.screenshot(path=str(out / "bulk-confirm.png"))
        dlg.get_by_role("button", name="取消").click(); pg.wait_for_timeout(400)
        check("cancel changes nothing", lambda: len(public()) == 3 and pg.locator(".bulk").count() == 1)
        button(pg).click(); dlg.wait_for(); dlg.get_by_role("button", name="下架 3 篇").click()
        pg.get_by_text("已下架 3 篇文章").wait_for(timeout=8000); pg.wait_for_timeout(600)
        check("none public", lambda: public() == [])
        check("list shows private", lambda: pg.locator(".status.private").count() == 4 and pg.locator(".bulk").count() == 0)
        check("documents kept", lambda: pg.locator("tbody tr").count() == 4)
        pg.screenshot(path=str(out / "bulk-done.png"))
        publish(docs["甲"]); check("can publish again", lambda: public() == ["甲"])
        c, pe, he = login(b, "editor"); open_list(pe); pe.get_by_label("選取本頁所有文件").check()
        check("editor: no button", lambda: pe.locator(".bulk").is_visible() and button(pe).count() == 0)
        check("editor: API refused", c.request.post(f"{BASE}/api/documents/bulk/", headers=he, data={"ids": [docs["甲"]], "action": "withdraw"}).status == 403 and public() == ["甲"])
        d, pd, hd = login(b, "admin", 420, 900, dark=True); open_list(pd); pd.locator("tbody .check").first.check(); pd.get_by_label(f"選取 下架測試 甲 {stamp}").check()
        check("phone: button visible, fits", lambda: button(pd).is_visible() and pd.evaluate("document.documentElement.scrollWidth") <= 420)
        pd.screenshot(path=str(out / "bulk-420-dark.png"))
    finally:
        for k, pk in docs.items():
            r.delete(f"{BASE}/api/documents/{pk}/", headers=h)
            check(f"cleanup {k}", r.post(f"{BASE}/api/trash/{pk}/delete/", headers=h, data={"title": f"下架測試 {k} {stamp}", "confirm": True}).ok)
        check("cleanup collection", r.delete(f"{BASE}/api/categories/{cat}/", headers=h).ok)
finish(expected=("404", "403"))
