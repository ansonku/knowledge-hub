"""Admins permanently delete single versions from the version timeline.
Creates a throwaway document with three versions and permanently deletes it."""
from playwright.sync_api import sync_playwright

from harness import BASE, check, finish, login, out, results, stamp

TITLE = f"刪除版本測試 {stamp}"
def entry(pg, number):
    return pg.locator(".timeline li", has=pg.locator(".number", has_text=f"v{number}"))

with sync_playwright() as p:
    b = p.chromium.launch()
    c, pg, h = login(b, "admin")
    doc = c.request.post(f"{BASE}/api/documents/", headers=h, multipart={
        "file": {"name": "p8b.md", "mimeType": "text/markdown", "buffer": b"# v1\n"}, "title": TITLE}).json()
    for text in ("# v2\n", "# v3\n"):
        doc = c.request.post(f"{BASE}/api/documents/{doc['id']}/markdown/", headers=h, multipart={
            "file": {"name": "p8b.md", "mimeType": "text/markdown", "buffer": text.encode()}, "base_version": doc["current_version"]["id"]}).json()
    doc_id = doc["id"]
    versions = {v["number"]: v["id"] for v in c.request.get(f"{BASE}/api/documents/{doc_id}/versions/").json()["results"]}
    try:
        pg.goto(f"{BASE}/app/docs/{doc_id}/?panel=versions"); pg.locator(".timeline li").first.wait_for(); pg.wait_for_timeout(300)
        check("admin sees a delete action on every version", lambda: pg.locator(".timeline .action.danger").count() == 3)

        entry(pg, 3).locator(".action.danger").click()
        dialog = pg.locator(".p-dialog", has_text="永久刪除 v3"); dialog.wait_for()
        check("current version: explained, no confirm field", lambda: "目前版本" in dialog.inner_text() and dialog.locator("#delete-confirm").count() == 0)
        dialog.get_by_role("button", name="知道了").click()

        c.request.post(f"{BASE}/api/documents/{doc_id}/publication/", headers=h, data={"version": versions[2], "title": TITLE})
        pg.reload(); pg.locator(".timeline li").first.wait_for(); pg.wait_for_timeout(300)
        entry(pg, 2).locator(".action.danger").click()
        dialog = pg.locator(".p-dialog", has_text="永久刪除 v2"); dialog.wait_for()
        check("published version: explained", lambda: "公開中" in dialog.inner_text() and dialog.locator("#delete-confirm").count() == 0)
        dialog.get_by_role("button", name="知道了").click()
        c.request.delete(f"{BASE}/api/documents/{doc_id}/publication/", headers=h)

        pg.goto(f"{BASE}/app/docs/{doc_id}/?version={versions[1]}&panel=versions"); pg.locator(".timeline li").first.wait_for(); pg.wait_for_timeout(300)
        entry(pg, 1).locator(".action.danger").click()
        dialog = pg.locator(".p-dialog", has_text="永久刪除 v1"); dialog.wait_for()
        confirm = dialog.get_by_role("button", name="永久刪除 v1")
        check("confirm disabled until the number is typed", lambda: confirm.is_disabled())
        dialog.locator("#delete-confirm").fill("v2")
        check("wrong number keeps it disabled", lambda: confirm.is_disabled())
        dialog.locator("#delete-reason").fill("上傳錯檔案")
        dialog.locator("#delete-confirm").fill("V1")
        check("matching number (any case) enables it", lambda: confirm.is_enabled())
        check("consequences explained", lambda: all(t in dialog.inner_text() for t in ("無法復原", "24 小時", "備份")))
        pg.screenshot(path=str(out / "versions-delete-1440.png"))
        confirm.click()
        pg.locator(".p-toast-message", has_text="已永久刪除 v1").wait_for(timeout=8000); pg.wait_for_timeout(500)
        check("viewing the deleted version: back to current", "version=" not in pg.url, pg.url)
        gone = pg.locator(".timeline li.deleted")
        check("timeline shows where v1 was", lambda: gone.count() == 1 and "v1" in gone.inner_text() and "上傳錯檔案" in gone.inner_text() and "已刪除" in gone.inner_text(), lambda: gone.inner_text() if gone.count() else "")
        check("remaining versions", lambda: [t.strip() for t in pg.locator(".timeline li:not(.deleted) .number").all_inner_texts()] == ["v3", "v2"])
        check("file gone", lambda: c.request.get(f"{BASE}/api/documents/{doc_id}/versions/{versions[1]}/download/").status == 404)

        pg.goto(f"{BASE}/app/docs/{doc_id}/?version={versions[1]}"); pg.wait_for_timeout(1200)
        check("old link explains the version was deleted", lambda: "可能已被 Admin 刪除" in pg.locator("main").inner_text())
        pg.goto(f"{BASE}/app/docs/{doc_id}/compare/?from={versions[1]}&to={versions[3]}"); pg.wait_for_timeout(1500)
        check("compare link explains it too", lambda: "可能已被 Admin 刪除" in pg.locator("main").inner_text())
        pg.goto(f"{BASE}/app/docs/{doc_id}/"); pg.get_by_role("tab", name="活動").click(); pg.wait_for_timeout(1000)
        check("activity tab records it", lambda: "永久刪除了 v1" in pg.locator(".inspector").inner_text())
        pg.goto(f"{BASE}/app/admin/audit/"); pg.wait_for_load_state("networkidle")
        row = pg.locator("tr", has_text="永久刪除了 v1").first
        check("audit log lists it with the reason", lambda: row.count() == 1 and "上傳錯檔案" in row.inner_text())
        c.close()

        ce, pge, _ = login(b, "editor")
        pge.goto(f"{BASE}/app/docs/{doc_id}/?panel=versions"); pge.locator(".timeline li").first.wait_for(); pge.wait_for_timeout(300)
        check("editor: no delete action", lambda: pge.locator(".timeline .action.danger").count() == 0 and pge.locator(".timeline li.deleted").count() == 1)
        ce.close()

        cd, pgd, _ = login(b, "admin", 500, 900, True)
        pgd.goto(f"{BASE}/app/docs/{doc_id}/?panel=versions"); pgd.locator(".timeline li").first.wait_for(); pgd.wait_for_timeout(300)
        entry(pgd, 2).locator(".action.danger").click(); pgd.locator(".p-dialog", has_text="永久刪除 v2").wait_for(); pgd.wait_for_timeout(300)
        check("500 dark: no overflow", lambda: pgd.evaluate("document.documentElement.scrollWidth") <= 500)
        pgd.screenshot(path=str(out / "versions-delete-500-dark.png"))
        cd.close()
    finally:
        c2, _, h2 = login(b, "admin")
        c2.request.delete(f"{BASE}/api/documents/{doc_id}/", headers=h2)
        r = c2.request.post(f"{BASE}/api/trash/{doc_id}/delete/", headers=h2, data={"title": TITLE, "confirm": True})
        check("throwaway document permanently deleted", r.status in (200, 204), lambda: r.text())
        c2.close(); b.close()
finish(expected=("Failed to load resource",))
