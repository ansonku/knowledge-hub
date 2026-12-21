"""Create a mistake notebook, add photos (failure, retry, duplicate, HEIC), the notebook page, Viewer, phone.
Switches notebooks on (and leaves them on). Throwaway notebooks go to the trash and are deleted at the end."""
import base64
from pathlib import Path

from playwright.sync_api import sync_playwright

from harness import BASE, check, finish, login, out, results, stamp


def call(pg, method, url, data=None):
    return pg.evaluate("""async ([method, url, data]) => {
      const session = await (await fetch('/api/auth/me')).json().catch(() => ({}))
      const r = await fetch(url, {method, headers: {'Content-Type': 'application/json', 'X-CSRFToken': session.csrf_token}, body: data ? JSON.stringify(data) : undefined})
      return {status: r.status, body: await r.json().catch(() => null)} }""", [method, url, data])
def overflow(pg): return pg.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")

def photos(b):
    texts = ["已知二次函數 y = (x − 3)² − 4，求頂點坐標與對稱軸。", "求拋物線 y = x² − 5 與直線 y = 4 的兩個交點。", "若 x² + kx + 9 是完全平方式，求 k 的值。", "質量 2 kg 的木塊受到 10 N 的水平力，求加速度。", "She ____ (live) in Tainan since 2020."]
    c = b.new_context(); found = []
    for i, text in enumerate(texts):
        w, h = (900, 1200) if i == 3 else (1200, 800)
        pg = c.new_page(); pg.set_viewport_size({"width": w, "height": h})
        pg.set_content(f"<body style='margin:0;background:#f3f0e6;font:44px/1.8 serif;padding:70px'>{i + 1}. {text}<p style='font-size:20px'>{stamp}</p>")
        f = out / f"photo{i + 1}.jpg"; pg.screenshot(path=str(f), type="jpeg"); found.append(str(f)); pg.close()
    c.close(); return found

def run(b):
    shots = photos(b)
    heic = out / "IMG_0001.heic"; heic.write_bytes(b"x" * 100)
    ca, admin, _ = login(b, "admin")
    on = call(admin, "PUT", "/api/admin/mistakes/", {"enabled": False})
    check("admin can switch", on["status"] == 200, on)
    admin.reload(); admin.get_by_role("button", name="新增 Markdown").wait_for(); admin.wait_for_timeout(500)
    check("off: no button", lambda: admin.get_by_role("button", name="新增錯題本").count() == 0)
    call(admin, "PUT", "/api/admin/mistakes/", {"enabled": True})

    c, pg, _ = login(b, "editor")
    ui = next(x for x in c.request.get(f"{BASE}/api/categories/").json() if x["name"] == "UI 測試")
    pg.get_by_role("button", name="新增錯題本").wait_for(); pg.wait_for_timeout(400)
    pg.screenshot(path=str(out / "home.png"))
    pg.keyboard.press("Control+k"); pg.keyboard.type("錯題本"); pg.wait_for_timeout(500)
    pg.keyboard.press("Enter")
    d = pg.locator(".p-dialog", has_text="新增錯題本"); d.wait_for()
    check("Ctrl+K opens the dialog", True); d.get_by_role("button", name="取消").click(); d.wait_for(state="detached")

    pg.get_by_role("button", name="新增 Markdown").click(); pg.wait_for_timeout(700); check("markdown title focused", lambda: pg.evaluate("document.activeElement?.id") == "new-markdown-title"); pg.keyboard.press("Escape")
    pg.goto(f"{BASE}/app/collections/{ui['id']}/"); pg.get_by_role("button", name="新增錯題本").click()
    d = pg.locator(".p-dialog", has_text="新增錯題本"); d.wait_for(); pg.wait_for_timeout(400)
    check("collection preselected", lambda: "UI 測試" in d.locator(".p-select").first.inner_text(), lambda: d.locator(".p-select").first.inner_text())
    check("title focused", lambda: pg.evaluate("document.activeElement?.id") == "new-notebook-title")
    title = f"第二次段考錯題 {stamp}"
    d.locator("#new-notebook-title").fill(title); pg.screenshot(path=str(out / "dialog.png"))
    d.get_by_role("button", name="建立").click(); pg.wait_for_url("**/add-photos/")
    book = pg.url.split("/docs/")[1].split("/")[0]
    pg.locator(".zone").wait_for()
    check("nothing to save yet", lambda: pg.get_by_role("button", name="存成").count() == 0)

    # --- adding
    pg.set_input_files(".zone input", shots[:3] + [str(heic)])
    check("three cards", lambda: pg.locator(".shot").count() == 3)
    check("HEIC explained", lambda: "JPEG" in pg.locator(".refused").inner_text())
    pg.locator(".shot").nth(0).get_by_label("4 顆星").click()
    pg.locator(".shot").nth(0).locator("select").select_option("concept")
    pg.locator(".shot").nth(0).locator("textarea").fill("頂點的 x 是 +3，不是 −3。")
    star = pg.locator(".shot").nth(1).locator(".star"); star.nth(2).click(); star.nth(2).click()
    check("same star clears", lambda: pg.locator(".shot").nth(1).locator(".word").inner_text() == "還沒評")
    pg.screenshot(path=str(out / "add.png"), full_page=True)
    pg.get_by_label("第 3 題往前移").click()   # order is now 1, 3, 2
    # leaving asks
    asked = []; pg.once("dialog", lambda dlg: (asked.append(dlg.message), dlg.dismiss()))
    pg.locator(".actions").get_by_role("button", name="取消").click(); pg.wait_for_timeout(300)
    check("leaving asks first", lambda: asked and "3 張" in asked[0] and pg.url.endswith("/add-photos/"), asked)
    # second upload fails once
    seen = {"n": 0}
    def flaky(r):
        if r.request.method != "POST": return r.continue_()
        seen["n"] += 1
        return r.abort() if seen["n"] == 2 else r.continue_()
    pg.route("**/items/", flaky)
    pg.get_by_role("button", name="存成 3 題").click()
    pg.get_by_role("button", name="再試一次，存 1 題").wait_for(timeout=15000)
    check("others saved, one failed", lambda: pg.locator(".shot.saved").count() == 2 and pg.locator(".shot.failed").count() == 1)
    pg.screenshot(path=str(out / "add-failed.png"), full_page=True)
    pg.get_by_role("button", name="再試一次，存 1 題").click()
    pg.wait_for_url(f"**/docs/{book}/"); pg.locator(".card").nth(2).wait_for()
    pg.unroute("**/items/")
    data = c.request.get(f"{BASE}/api/mistakes/books/{book}/").json()["items"]
    check("order kept after the retry", lambda: pg.locator(".card").count() == 3 and data[0]["stars"] == 4 and data[0]["reason"] == "concept"
          and data[0]["created_at"] < data[2]["created_at"] < data[1]["created_at"], [(i["number"], i["created_at"]) for i in data])

    # --- the notebook
    pg.wait_for_timeout(600); pg.screenshot(path=str(out / "notebook.png"), full_page=True)
    check("no editor, publishing or versions", lambda: pg.get_by_role("button", name="編輯", exact=True).count() == 0
          and pg.get_by_role("button", name="發布管理").count() == 0 and pg.get_by_role("tab", name="版本").count() == 0)
    card = pg.locator(".card")
    card.nth(1).get_by_label("5 顆星").click(); card.nth(1).get_by_label("2 顆星").click(); card.nth(1).get_by_label("5 顆星").click()
    card.nth(1).locator("select").select_option("careless"); card.nth(1).get_by_label("學會了").check()
    card.nth(1).locator("textarea").fill("第一版筆記"); pg.wait_for_timeout(2000)
    row = c.request.get(f"{BASE}/api/mistakes/books/{book}/").json()["items"][1]
    check("stars, reason, learned, note saved by themselves", (row["stars"], row["reason"], row["learned"], row["note"]) == (5, "careless", True, "第一版筆記"), row)
    check("says saved", lambda: "已儲存" in card.nth(1).inner_text())
    # blur saves at once
    card.nth(2).locator("textarea").fill("離開欄位就存"); card.nth(2).locator("h2").click(); pg.keyboard.press("Tab"); pg.wait_for_timeout(500)
    card.nth(2).locator("textarea").blur(); pg.wait_for_timeout(400)
    check("blur saves", lambda: c.request.get(f"{BASE}/api/mistakes/books/{book}/").json()["items"][2]["note"] == "離開欄位就存")
    # conflict
    res = call(admin, "PATCH", f"/api/mistakes/items/{row['id']}/", {"note": "媽媽改的", "note_revision": row["note_revision"]})
    check("other member changed the note", res["status"] == 200, res)
    card.nth(1).locator("textarea").fill("我改的"); card.nth(1).locator("textarea").blur()
    card.nth(1).locator(".conflict").wait_for(); check("conflict shows theirs", lambda: "媽媽改的" in card.nth(1).locator(".conflict").inner_text())
    pg.screenshot(path=str(out / "conflict.png"))
    check("theirs kept meanwhile", lambda: c.request.get(f"{BASE}/api/mistakes/items/{row['id']}/").json()["note"] == "媽媽改的")
    card.nth(1).get_by_role("button", name="用我的").click(); pg.wait_for_timeout(600)
    check("mine after choosing", lambda: c.request.get(f"{BASE}/api/mistakes/items/{row['id']}/").json()["note"] == "我改的")
    # refused change is put back
    pg.route("**/mistakes/items/*/", lambda r: r.abort() if r.request.method == "PATCH" else r.continue_())
    card.nth(0).get_by_label("1 顆星").click(); pg.wait_for_timeout(500)
    check("refused star goes back", lambda: card.nth(0).locator(".word").inner_text() == "4 顆星" and "連線中斷" in pg.locator(".p-toast-message").last.inner_text()); pg.unroute("**/mistakes/items/*/")
    # filters
    pg.get_by_role("button", name="四星以上").click(); check("4+ filter", lambda: card.count() == 2, lambda: card.count())
    pg.get_by_role("button", name="還沒學會").click(); check("todo filter", lambda: card.count() == 2)
    card.nth(0).get_by_label("學會了").check(); pg.wait_for_timeout(300); check("ticked stays until the filter is picked again", lambda: card.count() == 2)
    card.nth(0).get_by_label("學會了").uncheck(); pg.get_by_role("button", name="全部", exact=True).click()
    # move, remove, undo
    first = c.request.get(f"{BASE}/api/mistakes/books/{book}/").json()["items"]
    check("edges cannot move", lambda: card.nth(0).get_by_label("往上移").is_disabled() and card.nth(2).get_by_label("往下移").is_disabled())
    pg.get_by_role("button", name="四星以上").click(); check("no moving while filtered", lambda: card.nth(0).get_by_label("往下移").is_disabled()); pg.get_by_role("button", name="全部", exact=True).click()
    arrow = pg.locator(f"#q-{first[0]['id']}").locator("xpath=../*[@class='tools']").get_by_label("往下移"); arrow.scroll_into_view_if_needed(); was = arrow.bounding_box()["y"]
    arrow.click(); pg.wait_for_timeout(600); check("stays under the pointer", lambda: abs(arrow.bounding_box()["y"] - was) < 3, lambda: (was, arrow.bounding_box()["y"]))
    now = c.request.get(f"{BASE}/api/mistakes/books/{book}/").json()["items"]
    check("moved down", [i["id"] for i in now] == [first[1]["id"], first[0]["id"], first[2]["id"]])
    pg.screenshot(path=str(out / "tools.png")); card.nth(1).get_by_label("移除第 2 題").click()
    pg.locator(".undo").wait_for(); pg.wait_for_timeout(400); check("removed, renumbered", lambda: card.count() == 2 and "第 2 題" in card.nth(1).inner_text())
    pg.screenshot(path=str(out / "undo.png"))
    pg.locator(".undo").get_by_role("button", name="復原").click(); pg.wait_for_timeout(900)
    check("undo puts it back in place", lambda: [i["id"] for i in c.request.get(f"{BASE}/api/mistakes/books/{book}/").json()["items"]] == [i["id"] for i in now] and card.count() == 3)
    # lightbox
    card.nth(0).locator(".photo").click(); pg.locator(".pswp--open").wait_for(); pg.wait_for_timeout(1000); pg.screenshot(path=str(out / "lightbox.png"))
    pg.keyboard.press("Escape"); pg.locator(".pswp").wait_for(state="detached")
    # dropping on the notebook; a duplicate
    b64 = base64.b64encode(Path(shots[0]).read_bytes()).decode()
    pg.evaluate("""b64 => { const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0)); const t = new DataTransfer(); t.items.add(new File([bytes], 'again.jpg', {type: 'image/jpeg'}))
      for (const type of ['dragenter', 'dragover', 'drop']) document.querySelector('.notebook').dispatchEvent(new DragEvent(type, {bubbles: true, cancelable: true, dataTransfer: t})) }""", b64)
    pg.wait_for_url("**/add-photos/"); pg.locator(".shot").wait_for()
    check("dropped photo carried over", lambda: pg.locator(".shot").count() == 1 and "第 4 題" in pg.locator(".shot").inner_text())
    check("no upload tray", lambda: pg.locator(".tray").count() == 0)
    pg.get_by_role("button", name="存成 1 題").click(); pg.locator(".shot.failed").wait_for()
    check("duplicate named", lambda: "已經是第" in pg.locator(".shot.failed").inner_text(), lambda: pg.locator(".shot.failed").inner_text())
    pg.get_by_label("移除第 4 題的照片").click(); pg.locator(".actions").get_by_role("button", name="取消").click(); pg.wait_for_url(f"**/docs/{book}/")
    # pasting: a real clipboard picture with a real Ctrl+V, then mixed text and picture
    c.grant_permissions(["clipboard-read", "clipboard-write"], origin=BASE)
    copy = """async extra => { const k = document.createElement('canvas'); k.width = 600; k.height = 400; const x = k.getContext('2d'); x.fillStyle = '#fff'; x.fillRect(0, 0, 600, 400); x.fillStyle = '#000'; x.font = '30px serif'; x.fillText(extra + Date.now(), 20, 60)
      const blob = await new Promise(r => k.toBlob(r, 'image/png')); await navigator.clipboard.write([new ClipboardItem({'image/png': blob, ...(extra === 'both' ? {'text/plain': new Blob(['一段文字'], {type: 'text/plain'})} : {})})]) }"""
    card.nth(0).wait_for(); pg.evaluate(copy, "shot"); pg.locator("h1").click(); pg.keyboard.press("Control+v")
    pg.wait_for_url("**/add-photos/"); pg.locator(".shot").wait_for(); check("paste on the notebook carried over", lambda: pg.locator(".shot").count() == 1)
    pg.evaluate(copy, "again"); pg.keyboard.press("Control+v"); pg.wait_for_timeout(400); check("paste on the add page", lambda: pg.locator(".shot").count() == 2)
    note = pg.locator(".shot").nth(0).locator("textarea"); note.click(); pg.keyboard.press("Control+v"); pg.wait_for_timeout(400)
    check("picture pasted from a note becomes a question", lambda: pg.locator(".shot").count() == 3 and note.input_value() == "")
    pg.evaluate(copy, "both"); note.click(); pg.keyboard.press("Control+v"); pg.wait_for_timeout(400)
    check("text wins inside a note", lambda: pg.locator(".shot").count() == 3 and note.input_value() == "一段文字", lambda: note.input_value())
    pg.screenshot(path=str(out / "paste.png"))
    pg.get_by_label("移除第 6 題的照片").click(); pg.get_by_label("移除第 5 題的照片").click()
    pg.get_by_role("button", name="存成 1 題").click(); pg.wait_for_url(f"**/docs/{book}/"); card.nth(3).wait_for()
    pasted = c.request.get(f"{BASE}/api/mistakes/books/{book}/").json()["items"]; check("pasted picture saved", lambda: len(pasted) == 4 and pasted[3]["note"] == "一段文字")
    call(pg, "DELETE", f"/api/mistakes/items/{pasted[3]['id']}/")
    # list
    pg.goto(f"{BASE}/app/collections/{ui['id']}/"); line = pg.locator("tr", has_text=title); line.wait_for()
    check("list badge and count", lambda: line.locator(".format svg").count() == 1 and line.locator(".format").get_attribute("title") == "錯題本" and "3 題" in line.inner_text(), lambda: line.inner_text())
    line.get_by_label("的更多操作").click(); pg.wait_for_timeout(300)
    menu = pg.locator(".p-menu").inner_text(); check("row menu fits", "加照片" in menu and "版本" not in menu and "下載" not in menu, menu)
    pg.screenshot(path=str(out / "list.png")); pg.keyboard.press("Escape")

    # --- Viewer
    cv, kid, _ = login(b, "viewer", 1280, 900)
    kid.goto(f"{BASE}/app/docs/{book}/"); kid.locator(".card").nth(2).wait_for(); kid.wait_for_timeout(500)
    k = kid.locator(".notebook")
    check("viewer: nothing to change but 學會了", lambda: k.locator("button.star, select, textarea, .tool, .add").count() == 0 and k.locator("input[type=checkbox]").count() == 3)
    k.locator("input[type=checkbox]").nth(2).check(); kid.wait_for_timeout(600)
    check("viewer ticks 學會了", lambda: c.request.get(f"{BASE}/api/mistakes/books/{book}/").json()["items"][2]["learned"])
    kid.screenshot(path=str(out / "viewer.png"), full_page=True)
    check("viewer has no new notebook button", kid.goto(f"{BASE}/app/") and (kid.wait_for_timeout(700) or kid.get_by_role("button", name="新增錯題本").count() == 0))
    kid.goto(f"{BASE}/app/docs/{book}/add-photos/"); kid.wait_for_url(f"**/docs/{book}/"); check("viewer sent back from add-photos", True)

    # --- phone, tablet, dark
    for name, w, h, dark in [("phone", 390, 844, False), ("phone-dark", 390, 844, True), ("tablet", 820, 1180, False), ("desktop-dark", 1440, 950, True)]:
        cp, p2, _ = login(b, "editor", w, h, dark, has_touch=w < 900)
        p2.goto(f"{BASE}/app/docs/{book}/"); p2.locator(".card").nth(2).wait_for(); p2.wait_for_timeout(700)
        check(f"{name}: notebook fits", lambda: overflow(p2) <= 0, lambda: overflow(p2)); p2.screenshot(path=str(out / f"{name}-notebook.png"), full_page=True)
        p2.goto(f"{BASE}/app/docs/{book}/add-photos/"); sel = ".picker:not(.main) input" if w < 640 else ".zone input"
        p2.locator(sel).wait_for(state="attached"); p2.set_input_files(sel, shots[3:]); p2.wait_for_timeout(500)
        check(f"{name}: add fits", lambda: overflow(p2) <= 0, lambda: overflow(p2)); p2.screenshot(path=str(out / f"{name}-add.png"), full_page=w >= 640)
        if name == "phone":
            p2.get_by_role("button", name="存成 2 題").click(); p2.wait_for_url(f"**/docs/{book}/"); p2.locator(".card").nth(4).wait_for()
            check("phone: two added at the end", lambda: p2.locator(".card").count() == 5)
            p2.goto(f"{BASE}/app/library/"); p2.wait_for_timeout(900); check("phone: library fits", lambda: overflow(p2) <= 0); p2.screenshot(path=str(out / "phone-library.png"))
        else:
            p2.on("dialog", lambda dlg: dlg.accept())
        cp.close()
    # an ordinary document still has its editor and tabs
    docs = [x for x in c.request.get(f"{BASE}/api/documents/").json()["results"] if x["format"] == "md" and x["presentation"] == "article"]
    if docs:
        pg.goto(f"{BASE}/app/docs/{docs[0]['id']}/"); pg.get_by_role("button", name="編輯", exact=True).first.wait_for()
        check("ordinary document unchanged", lambda: pg.get_by_role("tab", name="版本").count() == 1 and pg.locator(".modes").count() == 1)
    # trash and back
    call(pg, "DELETE", f"/api/documents/{book}/"); pg.goto(f"{BASE}/app/trash/"); t = pg.locator("tr", has_text=title); t.wait_for()
    check("trash badge", lambda: "錯題本" in t.inner_text()); pg.goto(f"{BASE}/app/docs/{book}/"); pg.locator(".state").wait_for(); check("trashed notebook not found", True)
    # only this run's notebook, for good
    gone = call(admin, "POST", f"/api/trash/{book}/delete/", {"title": title, "confirm": True}); check("test notebook deleted", gone["status"] in (200, 204), gone)

with sync_playwright() as p:
    b = p.chromium.launch()
    run(b)
# The test aborts an upload, makes a conflict and opens a trashed notebook.
finish(expected=("ERR_FAILED", "409", "404"))
