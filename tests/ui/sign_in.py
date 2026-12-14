"""Signing in and out, what each role sees and may do, and the trash with its typed confirmation."""
from playwright.sync_api import sync_playwright

from harness import BASE, check, creds, finish, login, out, stamp, visit

TITLE = f"權限測試 {stamp}"

with sync_playwright() as p:
    b = p.chromium.launch()
    # ---- A visitor ----
    visitor, page = visit(b)
    page.goto(f"{BASE}/app/library/")
    check("a visitor is sent to the sign-in page", lambda: "/accounts/login/" in page.url, lambda: page.url)
    page.fill("input[name=login]", creds["viewer"][0])
    page.fill("input[name=password]", "not-the-password")
    page.click("button.login-action")
    check("a wrong password is refused", lambda: page.locator(".login-errors, .errorlist").count() >= 1)
    for path in ("/api/documents/", "/api/users/", "/api/trash/"):
        check(f"a visitor may not read {path}", visitor.request.get(BASE + path).status in (401, 403))
    check("the public site is open", visitor.request.get(f"{BASE}/api/public/articles/").ok)
    visitor.close()

    admin, admin_page, admin_headers = login(b, "admin")
    editor, editor_page, editor_headers = login(b, "editor")
    viewer, viewer_page, viewer_headers = login(b, "viewer")
    doc = editor.request.post(f"{BASE}/api/documents/new/", headers=editor_headers, data={"title": TITLE}).json()["id"]
    deleted = False
    try:
        # ---- What a viewer sees ----
        viewer_page.goto(f"{BASE}/app/docs/{doc}/")
        check("viewer reads the document", lambda: viewer_page.locator(".head h1").inner_text() == TITLE)
        check("viewer has no edit button", lambda: viewer_page.get_by_role("button", name="編輯", exact=True).count() == 0)
        viewer_page.goto(f"{BASE}/app/library/")
        viewer_page.locator(".doc-title", has_text=TITLE).wait_for()
        check("viewer cannot select documents", viewer_page.locator("tbody .check").count() == 0)
        viewer_page.goto(f"{BASE}/app/trash/")
        check("viewer is kept out of the trash", lambda: viewer_page.get_by_text("回收桶只開放給 Editor 與 Admin。").is_visible())

        # ---- What the server refuses, whatever the page shows ----
        version = editor.request.get(f"{BASE}/api/documents/{doc}/").json()["current_version"]["id"]
        publication = {"version": version, "title": TITLE}
        for who, context, headers in (("viewer", viewer, viewer_headers), ("editor", editor, editor_headers)):
            check(f"{who} cannot publish", context.request.post(
                f"{BASE}/api/documents/{doc}/publication/", headers=headers, data=publication).status == 403)
            check(f"{who} cannot list members", context.request.get(f"{BASE}/api/users/").status == 403)
        check("viewer cannot create", viewer.request.post(
            f"{BASE}/api/documents/new/", headers=viewer_headers, data={"title": "x"}).status == 403)
        check("viewer cannot delete", viewer.request.delete(f"{BASE}/api/documents/{doc}/", headers=viewer_headers).status == 403)
        check("a request without the CSRF token is refused", editor.request.delete(f"{BASE}/api/documents/{doc}/").status == 403)

        # ---- The trash ----
        editor_page.goto(f"{BASE}/app/library/")
        row = editor_page.locator("tbody tr", has_text=TITLE)
        row.get_by_label("的更多操作").click()
        editor_page.get_by_role("menuitem", name="移入回收桶").click()
        editor_page.get_by_role("alertdialog").get_by_role("button", name="移入回收桶").click()
        check("an editor moves it to the trash", lambda: admin.request.get(f"{BASE}/api/documents/{doc}/").status == 404)
        check("it leaves the list", lambda: row.count() == 0)
        admin_page.goto(f"{BASE}/app/trash/")
        row = admin_page.locator("tbody tr", has_text=TITLE)
        check("the trash says who moved it", lambda: "UI 測試 editor" in row.locator(".cell-by").inner_text())
        row.locator("button.row-menu").click()
        admin_page.locator(".p-menu .danger-item").click()
        confirm = admin_page.locator(".p-dialog")
        check("permanent delete waits for the title", lambda: confirm.locator("button[type=submit]").is_disabled())
        admin_page.screenshot(path=str(out / "trash-confirm.png"))
        confirm.locator("input[type=text], input:not([type])").first.fill(TITLE)
        if confirm.locator("input[type=checkbox]").count():
            confirm.locator("input[type=checkbox]").check()
        confirm.locator("button[type=submit]").click()
        check("deleted for good", lambda: row.count() == 0 and TITLE not in admin.request.get(f"{BASE}/api/trash/").text())
        deleted = True

        # ---- Signing out ----
        viewer_page.goto(f"{BASE}/app/")
        viewer_page.locator("button.account").click()
        viewer_page.get_by_role("menuitem", name="登出").click()
        viewer_page.wait_for_url("**/accounts/logout/**")
        viewer_page.locator("form button[type=submit]").first.click()
        check("signed out", lambda: viewer.request.get(f"{BASE}/api/documents/").status in (401, 403))
    finally:
        if not deleted:
            admin.request.delete(f"{BASE}/api/documents/{doc}/", headers=admin_headers)
            admin.request.post(f"{BASE}/api/trash/{doc}/delete/", headers=admin_headers, data={"title": TITLE, "confirm": True})
    b.close()
finish(expected=("403", "404"))
