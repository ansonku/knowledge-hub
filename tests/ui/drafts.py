"""Markdown drafts kept in the browser — autosave, restore, discard, outdated warning, expiry, sign-out."""
import json
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from harness import BASE, check, finish, login, out, results


def text(pg):
    pg.wait_for_timeout(200)
    return pg.evaluate("""() => [...document.querySelectorAll('.md-editor .view-line')]
      .sort((a, b) => parseFloat(a.style.top) - parseFloat(b.style.top)).map(l => l.textContent.replace(/\\u00a0/g, ' ')).join('\\n')""")
banner = lambda pg: pg.locator(".draft-banner")
def stored(pg, key): return pg.evaluate("k => localStorage.getItem(k)", key)
def type_in(pg, words):
    pg.locator(".md-editor .view-lines").click(position={"x": 40, "y": 10}); pg.keyboard.press("Control+End"); pg.keyboard.type(words)

with sync_playwright() as p:
    b = p.chromium.launch()
    c, pg, h = login(b, "editor", accept_downloads=True)
    me = c.request.get(f"{BASE}/api/auth/me").json()["id"]
    title = f"草稿 {int(time.time())}"
    doc = c.request.post(f"{BASE}/api/documents/new/", headers=h, data={"title": title}).json()["id"]
    key = f"knowledge-hub.draft.{me}.{doc}"
    a = None
    try:
        # ---- Autosave ----
        pg.goto(f"{BASE}/app/docs/{doc}/?mode=split"); pg.locator(".md-editor .view-line").first.wait_for(); pg.wait_for_timeout(500)
        type_in(pg, "\n草稿第一段")
        pg.wait_for_timeout(1600)
        draft = json.loads(stored(pg, key) or "{}")
        check("autosaved a moment after typing", lambda: "草稿第一段" in draft.get("text", "") and draft.get("baseNumber") == 1, draft)
        check("editor bar says the draft is kept", lambda: pg.locator(".draft-note").inner_text().startswith("草稿已暫存"))

        # ---- Reload: offer to restore ----
        pg.reload(); pg.locator(".draft-banner").wait_for(timeout=10000)
        check("reload offers the draft", lambda: "尚未儲存的草稿" in banner(pg).inner_text() and "outdated" not in (banner(pg).get_attribute("class") or ""))
        pg.screenshot(path=str(out / "draft-banner.png"))
        with pg.expect_download() as download:
            banner(pg).get_by_role("button", name="下載草稿").click()
        saved = Path(download.value.path()).read_text(encoding="utf-8")
        check("download gives the draft as .md", lambda: download.value.suggested_filename.endswith("（草稿）.md") and "草稿第一段" in saved, download.value.suggested_filename)
        banner(pg).get_by_role("button", name="恢復草稿").click(); pg.locator(".md-editor .view-line").first.wait_for(); pg.wait_for_timeout(500)
        check("restore: draft text, unsaved, split preview", lambda: "草稿第一段" in text(pg) and pg.locator(".draft-state.dirty").count() == 1
              and pg.locator(".preview").count() == 1 and banner(pg).count() == 0)
        pg.reload(); pg.locator(".draft-banner").wait_for(timeout=10000)
        check("draft stays until saved or dropped", lambda: banner(pg).count() == 1)

        # ---- Drop ----
        banner(pg).get_by_role("button", name="捨棄草稿").click(); pg.wait_for_timeout(300)
        check("drop removes it", lambda: banner(pg).count() == 0 and stored(pg, key) is None)
        pg.reload(); pg.wait_for_timeout(1500)
        check("no offer after dropping", lambda: banner(pg).count() == 0)

        # ---- Save and discard remove it ----
        pg.get_by_role("button", name="分割預覽", exact=True).click(); pg.locator(".md-editor .view-line").first.wait_for(); pg.wait_for_timeout(400)
        type_in(pg, "\n要儲存的內容"); pg.wait_for_timeout(1500)
        check("draft written before saving", lambda: stored(pg, key) is not None)
        pg.locator("#version-note").fill("存檔"); pg.keyboard.press("Enter"); pg.get_by_text("已儲存為 v2").wait_for(timeout=15000)
        check("saving removes the draft", lambda: stored(pg, key) is None)
        type_in(pg, "\n要捨棄的內容"); pg.wait_for_timeout(1500)
        pg.get_by_role("button", name="捨棄變更").click(); pg.get_by_role("button", name="捨棄變更").last.click(); pg.wait_for_timeout(500)
        check("discarding changes removes the draft", lambda: stored(pg, key) is None)

        # ---- Outdated: someone saved a newer version meanwhile ----
        pg.get_by_role("button", name="分割預覽", exact=True).click(); pg.locator(".md-editor .view-line").first.wait_for(); pg.wait_for_timeout(400)
        type_in(pg, "\n較舊的草稿"); pg.wait_for_timeout(1500)
        base = c.request.get(f"{BASE}/api/documents/{doc}/").json()["current_version"]["id"]
        r = c.request.post(f"{BASE}/api/documents/{doc}/markdown/", headers=h, multipart={"file": {"name": "a.md", "mimeType": "text/markdown", "buffer": f"# {title}\n\n別人存的 v3\n".encode()}, "base_version": base})
        check("someone else saved v3", r.status == 201, r.status)
        pg.evaluate("() => { window.onbeforeunload = null }"); pg.on("dialog", lambda d: d.accept())
        pg.goto(f"{BASE}/app/docs/{doc}/"); pg.locator(".draft-banner").wait_for(timeout=10000)
        t = banner(pg).inner_text()
        check("outdated draft: warning with version numbers", lambda: "outdated" in (banner(pg).get_attribute("class") or "") and "v2" in t and "v3" in t and "v4" in t, t)
        pg.screenshot(path=str(out / "draft-banner-outdated.png"))
        banner(pg).get_by_role("button", name="捨棄草稿").click()

        # ---- Same text as saved: nothing to offer ----
        current = c.request.get(f"{BASE}/api/documents/{doc}/download/").text()
        version = c.request.get(f"{BASE}/api/documents/{doc}/").json()["current_version"]
        pg.evaluate("([k, v]) => localStorage.setItem(k, v)", [key, json.dumps({"text": current, "baseId": version["id"], "baseNumber": version["number"], "savedAt": int(time.time() * 1000)})])
        pg.reload(); pg.wait_for_timeout(1500)
        check("draft equal to the saved text: no offer, removed", lambda: banner(pg).count() == 0 and stored(pg, key) is None)

        # ---- A tab that is only reading never removes a draft kept by another tab ----
        pg.evaluate("([k, v]) => localStorage.setItem(k, v)", [key, json.dumps({"text": current + "\n另一個分頁的草稿\n", "baseId": version["id"], "baseNumber": version["number"], "savedAt": int(time.time() * 1000)})])
        pg.goto(f"{BASE}/app/library/"); pg.wait_for_timeout(800)
        check("leaving a reading tab keeps another tab's draft", lambda: stored(pg, key) is not None)
        pg.evaluate("k => localStorage.removeItem(k)", key)
        pg.goto(f"{BASE}/app/docs/{doc}/"); pg.wait_for_timeout(1200)

        # ---- Missing pictures ----
        pg.evaluate("([k, v]) => localStorage.setItem(k, v)", [key, json.dumps({"text": current + "\n![舊圖](/api/images/00000000-0000-0000-0000-000000000000/)\n", "baseId": version["id"], "baseNumber": version["number"], "savedAt": int(time.time() * 1000)})])
        pg.reload(); pg.locator(".draft-banner").wait_for(timeout=10000); pg.wait_for_timeout(800)
        check("pictures removed since are pointed out", lambda: "1 張圖片已被清除" in banner(pg).inner_text(), lambda: banner(pg).inner_text())

        # ---- Expiry ----
        pg.evaluate("([k, v]) => localStorage.setItem(k, v)", [key, json.dumps({"text": "過期", "baseId": version["id"], "baseNumber": version["number"], "savedAt": int((time.time() - 4 * 86400) * 1000)})])
        pg.reload(); pg.wait_for_timeout(1500)
        check("drafts older than 3 days are dropped", lambda: banner(pg).count() == 0 and stored(pg, key) is None)

        # ---- Other accounts and readers ----
        pg.evaluate("([k, v]) => localStorage.setItem(k, v)", [key, json.dumps({"text": "editor 的草稿", "baseId": version["id"], "baseNumber": version["number"], "savedAt": int(time.time() * 1000)})])
        a, pa, ha = login(b, "admin")
        admin_id = a.request.get(f"{BASE}/api/auth/me").json()["id"]
        pa.goto(f"{BASE}/app/docs/{doc}/"); pa.wait_for_timeout(1500)
        pa.evaluate("([k, v]) => localStorage.setItem(k, v)", [key, json.dumps({"text": "editor 的草稿", "baseId": version["id"], "baseNumber": version["number"], "savedAt": int(time.time() * 1000)})])
        pa.reload(); pa.wait_for_timeout(1500)
        check("another account never sees it", lambda: pa.locator(".draft-banner").count() == 0)
        first = c.request.get(f"{BASE}/api/documents/{doc}/versions/").json()["results"][-1]["id"]
        pg.goto(f"{BASE}/app/docs/{doc}/?version={first}"); pg.wait_for_timeout(1500)
        check("not offered on an old version", lambda: banner(pg).count() == 0)

        # ---- Storage blocked / too large ----
        bc, bp, _ = login(b, "editor", init="Storage.prototype.setItem = function () { throw new DOMException('blocked', 'QuotaExceededError') }")
        bp.goto(f"{BASE}/app/docs/{doc}/?mode=split"); bp.locator(".md-editor .view-line").first.wait_for(); bp.wait_for_timeout(400)
        type_in(bp, "\n無法暫存"); bp.wait_for_timeout(1500)
        check("blocked storage: editing goes on and says so", lambda: bp.locator(".draft-note").inner_text() == "瀏覽器無法暫存草稿" and "無法暫存" in text(bp))
        bp.context.grant_permissions(["clipboard-read", "clipboard-write"])
        bp.evaluate("() => navigator.clipboard.writeText('中'.repeat(750000))")
        bp.locator(".md-editor .view-lines").click(position={"x": 40, "y": 10}); bp.keyboard.press("Control+End"); bp.keyboard.press("Control+V"); bp.wait_for_timeout(3000)
        check("over 2 MB: not kept, reason shown", lambda: bp.locator(".draft-note").inner_text() == "文件太大，無法暫存草稿", lambda: bp.locator(".draft-note").inner_text())
        bp.evaluate("() => { window.onbeforeunload = null }"); bc.close()

        # ---- Phone, dark ----
        d, pd, _ = login(b, "editor", 420, 860, dark=True)
        pd.evaluate("([k, v]) => localStorage.setItem(k, v)", [key, json.dumps({"text": "手機草稿", "baseId": "old", "baseNumber": 1, "savedAt": int(time.time() * 1000)})])
        pd.goto(f"{BASE}/app/docs/{doc}/"); pd.locator(".draft-banner").wait_for(timeout=10000); pd.wait_for_timeout(300)
        check("phone: banner fits", lambda: pd.evaluate("document.documentElement.scrollWidth") <= 420)
        pd.screenshot(path=str(out / "draft-banner-420-dark.png"))
        d.close()

        # ---- Sign-out removes this account's drafts ----
        pg.goto(f"{BASE}/app/docs/{doc}/"); pg.wait_for_timeout(1000)
        other = f"knowledge-hub.draft.{admin_id}.{doc}"
        pg.evaluate("([k, v, o]) => { localStorage.setItem(k, v); localStorage.setItem(o, v) }", [key, json.dumps({"text": "登出前", "baseId": "x", "baseNumber": 1, "savedAt": int(time.time() * 1000)}), other])
        pg.locator("button.account").click(); pg.get_by_role("menuitem", name="登出").click(); pg.wait_for_url("**/accounts/logout/**", timeout=10000)
        check("signing out removes this account's drafts only", lambda: stored(pg, key) is None and stored(pg, other) is not None)
        pg.evaluate("k => localStorage.removeItem(k)", other)
    finally:
        c.request.delete(f"{BASE}/api/documents/{doc}/", headers=h)
        if a is None:
            a, pa, ha = login(b, "admin")
        r = a.request.post(f"{BASE}/api/trash/{doc}/delete/", headers=ha, data={"title": title, "confirm": True})
        check("throwaway document permanently deleted", r.status in (200, 204), r.status)
    b.close()
finish(expected=("QuotaExceededError",))
