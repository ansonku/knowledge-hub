"""The first-run wizard asks for the setup code, unless start.sh's link carries it or an admin just reset the site.

The throwaway site has its admin already, so what the server says about setup is made up here; the server's own side is
in backend/users/test_setup.py and backend/backups/test_setup_restore.py."""
from playwright.sync_api import sync_playwright

from harness import BASE, check, finish, out, watch

CODE = "ABCD-EFGH-JKLM"
ABOUT = {"version": "1", "developer": {"name": "Dev", "email": "dev@example.test", "github": "https://example.test"}, "copyright": "", "license": "",
         "support": {"github_sponsors": "", "buy_me_a_coffee": ""}, "terms_version": 1, "terms": [{"title": "1. 條款", "body": "內容"}]}
CHECKS = {"https": True, "origin": BASE, "database": True, "storage_writable": True, "disk": None, "smtp": False, "google_login": False, "mfa_key": True}


def wizard(browser, address="/setup/", passed=False, backups=0):
    """A browser at the wizard: (context, page, the codes it sent, the addresses it asked for)."""
    context = browser.new_context(viewport={"width": 1280, "height": 900})
    page = watch(context.new_page(), "visitor", ignore=["400 (Bad Request)"])  # a refused code
    sent, asked = [], []
    page.on("request", lambda request: asked.append(request.url))
    page.route("**/api/setup/", lambda route: route.fulfill(json={
        "required": True, "code_required": not passed, "permitted": False, "code_file": "/documents/setup-code.txt", "about": ABOUT, "checks": CHECKS,
        "restore": {"backups": backups, "worker_online": True, "permitted": False, "pass": passed, "reset_at": None}}))

    def verify(route):
        code = (route.request.post_data_json or {}).get("code")
        sent.append(code)
        if code == CODE.replace("-", "") or (passed and not code):
            route.fulfill(json={"permitted": True})
        else:
            route.fulfill(status=400, json={"code": ["設定碼不正確，還可以再試 4 次。"]})

    page.route("**/api/setup/verify", verify)
    page.route("**/api/setup/restore/verify", verify)
    page.route("**/api/setup/restore/backups", lambda route: route.fulfill(json={"backups": [], "worker_online": True, "revision": ""}))
    page.goto(BASE + address)
    page.get_by_role("heading", name="歡迎使用").wait_for()
    return context, page, sent, asked


def agree(page):
    page.get_by_role("button", name="下一步").click()
    page.locator("input[type=checkbox]").check()
    page.get_by_role("button", name="同意並繼續").click()


def heading(page, text):
    return lambda: page.get_by_role("heading", name=text, exact=True).is_visible()


with sync_playwright() as p:
    b = p.chromium.launch()

    # ---- Just the address ----
    c, pg, sent, _ = wizard(b)
    check("the first page says that a code is needed", lambda: "sudo ./start.sh code" in pg.locator(".window").inner_text())
    check("there is no countdown", "剩" not in pg.locator(".window").inner_text())
    agree(pg)
    check("without the link the code is asked for", heading(pg, "輸入設定碼"))
    check("nothing was tried without a code", sent == [], lambda: sent)
    pg.screenshot(path=str(out / "setup-code.png"))
    pg.get_by_label("設定碼第 1 碼").fill("A")
    check("an unfinished code cannot be sent", pg.get_by_role("button", name="驗證並繼續").is_disabled())
    pg.evaluate("""text => { const data = new DataTransfer(); data.setData('text', text)
        document.querySelector('.code-boxes').dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true })) }""", CODE.lower())
    pg.get_by_role("button", name="驗證並繼續").click()
    check("a pasted code goes on to the admin", heading(pg, "建立管理員帳號"))
    c.close()

    # ---- start.sh's link ----
    c, pg, sent, asked = wizard(b, f"/setup/#code={CODE}")
    check("the code leaves the address bar", lambda: pg.url == f"{BASE}/setup/", lambda: pg.url)
    check("the code is in no address the browser asks for", not any("ABCD" in url for url in asked))
    check("the first page does not ask for a code", pg.locator(".window").count() == 0)
    pg.screenshot(path=str(out / "setup-link.png"))
    agree(pg)
    check("the link goes straight to the admin", heading(pg, "建立管理員帳號"))
    check("with the link's code", sent == [CODE.replace("-", "")], lambda: sent)
    c.close()

    c, pg, sent, _ = wizard(b, "/setup/#code=ZZZZ-ZZZZ-ZZZZ")
    agree(pg)
    check("an old link leads to the code", heading(pg, "輸入設定碼"))
    check("and says why", lambda: pg.get_by_text("設定碼不正確").is_visible())
    pg.evaluate("code => { location.hash = `code=${code}` }", CODE)
    check("a new link in the same tab fills it in", lambda: pg.get_by_label("設定碼第 12 碼").input_value() == "M" and "#" not in pg.url)
    pg.get_by_role("button", name="驗證並繼續").click()
    check("and works", heading(pg, "建立管理員帳號"))
    c.close()

    # ---- After a reset in this browser, and restoring ----
    c, pg, sent, _ = wizard(b, passed=True, backups=2)
    check("after a reset the first page does not ask for a code", pg.locator(".window").count() == 0)
    agree(pg)
    check("the choice says that no code is needed", lambda: pg.get_by_text("不需要再輸入設定碼").is_visible())
    pg.screenshot(path=str(out / "setup-start.png"))
    pg.get_by_role("button", name="下一步").click()
    check("a new site needs no code after a reset", heading(pg, "建立管理員帳號"))
    c.close()

    c, pg, sent, _ = wizard(b, f"/setup/#code={CODE}", backups=2)
    agree(pg)
    pg.get_by_text("從備份還原", exact=True).click()
    pg.get_by_role("button", name="下一步").click()
    check("the link is enough for restoring too", lambda: sent == [CODE.replace("-", "")] and pg.get_by_label("設定碼第 1 碼").count() == 0, lambda: sent)
    c.close()

    c, pg, sent, _ = wizard(b, backups=2)
    agree(pg)
    pg.get_by_text("從備份還原", exact=True).click()
    pg.get_by_role("button", name="下一步").click()
    check("restoring without the link asks for the code", heading(pg, "輸入設定碼"))
    c.close()
    b.close()
finish()
