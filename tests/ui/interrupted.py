"""An answer that is cut off half way counts as a failure, not as an empty answer."""
from playwright.sync_api import sync_playwright

from harness import BASE, check, finish, login, out

LISTS = "**/api/categories/"
cut_off = lambda route: route.fulfill(status=200, content_type="application/json", body='[{"id": "')

with sync_playwright() as p:
    b = p.chromium.launch()
    c, pg, h = login(b, "admin")
    row = pg.locator(".sidebar", has_text="UI 測試")
    row.wait_for()
    pg.wait_for_load_state("networkidle")

    # ---- Opening the site ----
    pg.route(LISTS, cut_off)
    with pg.expect_response(LISTS):
        pg.goto(f"{BASE}/app/library/")
    check("opening the site says that it could not load", lambda: pg.get_by_text("無法載入工作區").is_visible())
    pg.screenshot(path=str(out / "interrupted.png"))
    pg.unroute(LISTS)
    pg.get_by_role("button", name="重新載入").click()
    check("trying again loads it", lambda: row.is_visible() and pg.locator("h1").count() == 1)
    pg.wait_for_load_state("networkidle")

    # ---- Saving a collection: the dialog stays open and says what happened ----
    pg.route(LISTS, lambda route: cut_off(route) if route.request.method == "GET" else route.fallback())
    pg.locator(".sidebar button[aria-label=新增集合]").click()
    pg.locator("#collection-name").fill("中斷測試")
    pg.keyboard.press("Enter")
    check("the dialog says that the answer was cut off", lambda: "沒有收到完整的回應" in pg.locator(".p-dialog").inner_text())
    check("the sidebar keeps its collections", lambda: row.is_visible())
    pg.unroute(LISTS)
    for one in c.request.get(f"{BASE}/api/categories/").json():
        if one["name"] == "中斷測試":
            c.request.delete(f"{BASE}/api/categories/{one['id']}/", headers=h)
    b.close()
finish()
