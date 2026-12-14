"""Document title in the info tab: rename (Enter, blur, Esc, empty), no new version, the published-title hint
for admins and editors, publishing after a rename, viewers read only."""
from playwright.sync_api import sync_playwright

from harness import BASE, check, finish, login, out, stamp


def open_info(pg, doc):
    pg.goto(f"{BASE}/app/docs/{doc}/"); pg.locator("#doc-inspector [role=tab]").first.wait_for(timeout=15000)
    pg.get_by_role("tab", name="資訊").click(); pg.locator(".title-field").wait_for(); pg.wait_for_timeout(300)
T1, T2, T3, T4 = (f"標題測試 {k} {stamp}" for k in ("一", "二", "三", "四"))
with sync_playwright() as p:
    b = p.chromium.launch()
    a, pa, ha = login(b, "admin")
    doc = a.request.post(f"{BASE}/api/documents/new/", headers=ha, data={"title": T1}).json()["id"]
    api = lambda: a.request.get(f"{BASE}/api/documents/{doc}/").json()
    try:
        # ---- Editor, not published ----
        c, pg, h = login(b, "editor")
        open_info(pg, doc)
        field = pg.locator("#info-title")
        check("field shows the title", lambda: field.input_value() == T1)
        field.fill(T2); field.press("Enter"); pg.wait_for_timeout(700)
        d = api()
        check("Enter saves the title", d["title"] == T2, d["title"])
        check("no new version", d["current_version"]["number"] == 1)
        check("heading follows", lambda: pg.locator(".head h1").inner_text() == T2)
        check("not published: no hint", lambda: pg.locator(".title-behind").count() == 0)
        field.fill(T3); field.press("Escape"); pg.wait_for_timeout(400)
        check("Esc puts the title back", lambda: field.input_value() == T2 and api()["title"] == T2)
        field.fill("   "); field.press("Enter"); pg.wait_for_timeout(400)
        check("empty is not saved", lambda: field.input_value() == T2 and api()["title"] == T2)
        field.fill(f"  {T3}  "); pg.locator("#info-category").click(); pg.keyboard.press("Escape"); pg.wait_for_timeout(700)
        check("leaving the field saves, trimmed", lambda: api()["title"] == T3, lambda: api()["title"])
        activity = a.request.get(f"{BASE}/api/documents/{doc}/activity/").json() if a.request.get(f"{BASE}/api/documents/{doc}/activity/").ok else None

        # ---- Published: admin sees the old title and can publish again ----
        version = api()["current_version"]["id"]
        check("published", a.request.post(f"{BASE}/api/documents/{doc}/publication/", headers=ha, data={"version": version, "title": T3}).status == 200)
        open_info(pa, doc)
        check("admin, same title: no hint", lambda: pa.locator(".title-behind").count() == 0)
        af = pa.locator("#info-title"); af.fill(T4); af.press("Enter"); pa.wait_for_timeout(900)
        hint = pa.locator(".title-behind")
        check("admin: hint names the old title", lambda: hint.count() == 1 and T3 in hint.inner_text(), lambda: hint.inner_text() if hint.count() else "")
        check("status chip says the title is behind", lambda: "標題待更新" in pa.locator(".chip.status").inner_text(), lambda: pa.locator(".chip.status").inner_text())
        pa.screenshot(path=str(out / "title-admin-hint.png"))
        pa.get_by_role("button", name="重新發布…").click(); pa.wait_for_timeout(500)
        check("重新發布 opens the publish tab", lambda: pa.get_by_role("tab", name="發布").get_attribute("aria-selected") == "true")
        card = pa.locator(".publish .card").first.inner_text()
        check("publish tab explains the old title", "公開標題待更新" in card and T3 in card and T4 in card, card)
        pa.screenshot(path=str(out / "title-publish-tab.png"))
        pa.get_by_role("button", name="發布 v1…").click()
        dlg = pa.get_by_role("alertdialog")
        check("confirm names the new title", lambda: T4 in dlg.inner_text())
        dlg.get_by_role("button", name="發布 v1").click(); pa.wait_for_timeout(900)
        public = a.request.get(f"{BASE}/api/documents/{doc}/publication/").json()["publication"]
        check("publishing after a rename works", public and public["title"] == T4, public)
        pa.get_by_role("tab", name="資訊").click(); pa.wait_for_timeout(400)
        check("after publishing: hint gone", lambda: pa.locator(".title-behind").count() == 0)
        check("status chip back to public", lambda: "標題待更新" not in pa.locator(".chip.status").inner_text())

        # ---- Editor on a published document: generic hint, no publish button, 稍後 hides it ----
        open_info(pg, doc)
        check("editor: no hint before renaming", lambda: pg.locator(".title-behind").count() == 0)
        field = pg.locator("#info-title"); field.fill(T1); field.press("Enter"); pg.wait_for_timeout(800)
        hint = pg.locator(".title-behind")
        check("editor: hint after renaming", lambda: hint.count() == 1 and "管理員" in hint.inner_text())
        check("editor: no publish button", lambda: pg.get_by_role("button", name="重新發布…").count() == 0)
        pg.screenshot(path=str(out / "title-editor-hint.png"))
        pg.get_by_role("button", name="稍後").click(); pg.wait_for_timeout(300)
        check("稍後 hides the hint", lambda: pg.locator(".title-behind").count() == 0)

        # ---- Viewer: read only ----
        v, pv, hv = login(b, "viewer")
        pv.goto(f"{BASE}/app/docs/{doc}/"); pv.locator("#doc-inspector [role=tab]").first.wait_for(timeout=15000)
        pv.get_by_role("tab", name="資訊").click(); pv.wait_for_timeout(400)
        check("viewer: title as text, no field", lambda: pv.locator("#info-title").count() == 0 and T1 in pv.locator(".title-field").inner_text())

        # ---- Phone, dark ----
        d, pd, hd = login(b, "admin", 420, 900, dark=True)
        pd.goto(f"{BASE}/app/docs/{doc}/"); pd.locator(".head h1").wait_for(timeout=15000)
        pd.get_by_role("button", name="資訊面板", exact=True).click(); pd.locator("#doc-inspector [role=tab]").first.wait_for()
        pd.get_by_role("tab", name="資訊").click(); pd.locator(".title-field").wait_for(); pd.wait_for_timeout(400)
        check("phone: title field in the panel", lambda: pd.locator("#info-title").is_visible())
        check("phone: fits", lambda: pd.evaluate("document.documentElement.scrollWidth") <= 420)
        pd.screenshot(path=str(out / "title-420-dark.png"), full_page=True)
    finally:
        a.request.delete(f"{BASE}/api/documents/{doc}/publication/", headers=ha)
        title = api()["title"]
        a.request.delete(f"{BASE}/api/documents/{doc}/", headers=ha)
        r = a.request.post(f"{BASE}/api/trash/{doc}/delete/", headers=ha, data={"title": title, "confirm": True})
        check("cleanup", r.ok, r.status)
finish(expected=("403",))
