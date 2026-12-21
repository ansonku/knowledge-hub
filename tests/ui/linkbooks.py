"""Link books: the switch, a new book, adding, duplicates, editing, groups, stars, undo, finding, moving, phone, and
that an editor sees nothing. Switches link books on (and leaves them on). Its books are deleted at the end."""
from playwright.sync_api import sync_playwright

from harness import BASE, check, finish, login, out, stamp

SHORT = "https://claude.ai/artifact/JJZwu85foKMkyggSd5FtSe"
LONG = "https://claude.ai/code/artifact/8c1f4e2a-1234-4abc-9def-0123456789ab"


def overflow(pg):
    return pg.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")


def shot(pg, name, **options):
    pg.wait_for_timeout(400)  # dialogs and toasts slide in
    pg.screenshot(path=str(out / f"linkbooks-{name}.png"), **options)


def pick(pg, dialog, field, label):
    dialog.locator(f".p-select:has(#{field})").click()
    pg.get_by_role("option", name=label, exact=True).click()


def section(pg, name):
    return pg.locator(".section", has=pg.get_by_role("heading", name=name, exact=True))


def titles(pg, name):
    return [text.split("（")[0].strip() for text in section(pg, name).locator("a.title").all_inner_texts()]


def headings(pg):
    return pg.locator(".section h2").all_inner_texts()


def add(pg, url, title, purpose="", group=None, new_group=None, star=False):
    pg.get_by_role("button", name="加連結").click()
    d = pg.locator(".p-dialog", has_text="加連結")
    d.locator("#link-url").fill(url)
    d.locator("#link-title").fill(title)
    d.locator("#link-purpose").fill(purpose)
    if new_group:
        pick(pg, d, "link-group", "新的分組…")
        d.locator("#link-new-group").fill(new_group)
    elif group:
        pick(pg, d, "link-group", group)
    if star:
        d.locator("#link-starred").check()
    d.get_by_role("button", name="加進去").click()
    d.wait_for(state="detached")


def edit(pg, title):
    pg.get_by_role("button", name=f"編輯：{title}").last.click()
    d = pg.locator(".p-dialog", has_text="編輯連結")
    d.locator("#link-title").wait_for()
    return d


def run(b):
    c, pg, headers = login(b, "admin")
    c.request.put(f"{BASE}/api/admin/linkbooks/", data={"enabled": False}, headers=headers)
    pg.reload()
    pg.get_by_role("button", name="新增 Markdown").wait_for()
    pg.wait_for_timeout(500)
    check("off: no button", lambda: pg.get_by_role("button", name="新增連結本").count() == 0)
    pg.goto(f"{BASE}/app/admin/site/")
    pg.locator("#linkbooks-enabled").click()
    check("the switch turns them on", lambda: c.request.get(f"{BASE}/api/admin/linkbooks/").json()["enabled"])
    pg.locator("#linkbooks").scroll_into_view_if_needed()
    shot(pg, "switch")

    # --- a new book, from a collection
    ui = next(x for x in c.request.get(f"{BASE}/api/categories/").json() if x["name"] == "UI 測試")
    pg.goto(f"{BASE}/app/collections/{ui['id']}/")
    pg.get_by_role("button", name="新增連結本").click()
    d = pg.locator(".p-dialog", has_text="新增連結本")
    d.wait_for()
    check("collection preselected", lambda: "UI 測試" in d.locator(".p-select").first.inner_text())
    check("warns about names", lambda: "所有成員都看得到" in d.inner_text())
    book_title = f"規格連結 {stamp}"
    d.locator("#new-link-book-title").fill(book_title)
    shot(pg, "new-book")
    d.get_by_role("button", name="建立").click()
    pg.get_by_role("button", name="加第一個連結").wait_for()
    book = pg.url.split("/docs/")[1].split("/")[0]
    check("says who sees it", lambda: "只有管理員看得到" in pg.locator(".meta").inner_text())
    check("no publishing, versions or editing", lambda: pg.get_by_role("button", name="發布管理").count() == 0
          and pg.get_by_role("tab", name="版本").count() == 0 and pg.get_by_role("button", name="編輯", exact=True).count() == 0)
    shot(pg, "empty")

    # --- adding
    pg.get_by_role("button", name="加第一個連結").click()
    d = pg.locator(".p-dialog", has_text="加連結")
    d.wait_for()
    pg.wait_for_timeout(400)
    check("address focused", lambda: pg.evaluate("document.activeElement?.id") == "link-url")
    check("says a link has no group yet", lambda: "未分組" in d.locator(".p-select").inner_text())
    d.locator("#link-url").fill("javascript:alert(1)")
    d.locator("#link-title").fill("測試報告")
    check("refuses other addresses", lambda: "http" in d.locator(".p-message").inner_text())
    d.locator("#link-url").fill(SHORT)
    d.locator("#link-purpose").fill("每次跑完測試都更新在這份")
    pick(pg, d, "link-group", "新的分組…")
    check("a new group waits for its name", lambda: d.get_by_role("button", name="加進去").is_disabled())
    d.locator("#link-new-group").fill("報告")
    d.locator("#link-starred").check()
    shot(pg, "add")
    d.get_by_role("button", name="加進去").click()
    d.wait_for(state="detached")
    check("starred and in its group", lambda: headings(pg) == ["加星號", "報告"] and titles(pg, "報告") == ["測試報告"])
    first = pg.locator("a.title").first
    check("opens apart", lambda: first.get_attribute("href") == SHORT and first.get_attribute("target") == "_blank" and "noreferrer" in first.get_attribute("rel"))
    add(pg, "https://example.test/tool", "產生器", "填好版本就產生內容", new_group="工具")
    add(pg, "https://example.test/spec", "規格書")
    add(pg, "https://example.test/report-2", "第二份報告", group="報告")
    check("groups in order, the rest last", lambda: headings(pg) == ["加星號", "報告", "工具", "未分組"])
    check("latest first", lambda: titles(pg, "報告") == ["第二份報告", "測試報告"])
    check("counts", lambda: "4 個使用中" in pg.locator(".meta").inner_text())

    # --- an address that is kept
    pg.get_by_role("button", name="加連結").click()
    d = pg.locator(".p-dialog", has_text="加連結")
    d.locator("#link-url").fill(LONG)
    d.locator("#link-url").press("Tab")
    check("the other address of a Claude document is known", lambda: "已經存過" in d.locator(".twin").inner_text() and "報告" in d.locator(".twin").inner_text())
    shot(pg, "duplicate")
    d.get_by_role("button", name="看原本那個").click()
    d.wait_for(state="detached")
    check("leads to the link", lambda: "測試報告" in pg.locator(".link.found").last.inner_text())

    # --- editing
    d = edit(pg, "測試報告")
    d.locator("#link-url").fill("https://example.test/report-new")
    d.get_by_role("button", name="儲存").click()
    d.wait_for(state="detached")
    d = edit(pg, "測試報告")
    check("the earlier address is kept", lambda: "claude.ai/artifact/JJZwu85f" in d.locator(".previous").inner_text())
    shot(pg, "edit")
    item = c.request.get(f"{BASE}/api/linkbooks/{book}/").json()["items"][0]
    c.request.patch(f"{BASE}/api/linkbooks/items/{item['id']}/", data={"purpose": "別人寫的", "revision": item["revision"]}, headers=headers)
    d.locator("#link-purpose").fill("我寫的")
    d.get_by_role("button", name="儲存").click()
    check("says when somebody else changed it", lambda: "別人寫的" in d.locator(".twin").inner_text())
    check("where it can be seen", lambda: (box := d.get_by_role("button", name="用我寫的").bounding_box())["y"] + box["height"] < 860)
    shot(pg, "conflict")
    d.get_by_role("button", name="用我寫的").click()
    d.wait_for(state="detached")
    check("mine is saved", lambda: "我寫的" in section(pg, "報告").inner_text())

    # --- stars, states, finding, sorting
    section(pg, "工具").get_by_role("button", name="星號：產生器").click()
    check("a star puts it on top as well", lambda: set(titles(pg, "加星號")) == {"測試報告", "產生器"} and titles(pg, "工具") == ["產生器"])
    d = edit(pg, "規格書")
    pick(pg, d, "link-status", "舊版")
    d.get_by_role("button", name="儲存").click()
    d.wait_for(state="detached")
    check("an old one steps aside", lambda: "未分組" not in headings(pg) and "3 個使用中" in pg.locator(".meta").inner_text())
    pg.get_by_role("button", name="顯示 1 個舊版").click()
    check("until asked for", lambda: titles(pg, "舊版和打不開的") == ["規格書"])
    pg.get_by_role("button", name="收起舊版").click()
    pg.locator("#link-find").fill("example 規格")
    check("finding looks at old ones too", lambda: headings(pg) == ["舊版和打不開的"])
    pg.locator("#link-find").fill("沒有這個")
    check("nothing found", lambda: "沒有符合" in pg.locator(".none").inner_text())
    pg.locator("#link-find").fill("")
    pick(pg, pg, "link-order", "標題")
    pg.reload()
    check("the order is remembered", lambda: "標題" in pg.locator(".order .p-select").inner_text())
    pick(pg, pg, "link-order", "最近更新")

    # --- groups
    pg.get_by_role("button", name="整理分組").click()
    d = pg.locator(".p-dialog", has_text="整理分組")
    d.get_by_role("button", name="工具 往上").click()
    d.locator("input").nth(0).fill("常用工具")
    shot(pg, "groups")
    d.get_by_role("button", name="儲存").click()
    d.wait_for(state="detached")
    check("renamed and moved", lambda: headings(pg) == ["加星號", "常用工具", "報告"])
    shot(pg, "book", full_page=True)
    def edges(target):
        return target.evaluate("e => { const r = e.getBoundingClientRect(); return [Math.round(r.left), Math.round(r.right)] }")
    for width in (1440, 1920, 2560):
        pg.set_viewport_size({"width": width, "height": 900})
        mine = edges(pg.locator(".section").first)
        lists = c.new_page()
        lists.set_viewport_size({"width": width, "height": 900})
        lists.goto(f"{BASE}/app/library/")
        lists.locator("table").wait_for()
        theirs = edges(lists.locator("table").locator(".."))
        lists.close()
        check(f"as wide as the lists at {width}", all(abs(a - b) <= 2 for a, b in zip(mine, theirs)), (mine, theirs))
        if width == 1920:
            shot(pg, "book-1920")
    pg.set_viewport_size({"width": 1440, "height": 900})
    pg.get_by_role("button", name="資訊面板").click()
    check("the panel opens when asked", lambda: pg.locator("#doc-inspector").is_visible())
    pg.reload()
    pg.locator(".section").first.wait_for()
    check("and stays closed otherwise", lambda: pg.locator("#doc-inspector").count() == 0)

    # --- removing and undo
    d = edit(pg, "第二份報告")
    d.get_by_role("button", name="移除連結").click()
    check("removed", lambda: titles(pg, "報告") == ["測試報告"])
    shot(pg, "removed")
    pg.locator(".undo").get_by_role("button", name="復原").click()
    check("back again", lambda: "第二份報告" in titles(pg, "報告"))

    # --- another book
    other = c.request.post(f"{BASE}/api/linkbooks/", data={"title": f"另一本 {stamp}"}, headers=headers).json()["id"]
    d = edit(pg, "第二份報告")
    d.locator(".p-select:has(#link-book)").click()
    pg.get_by_role("option", name=f"另一本 {stamp}").click()
    d.get_by_role("button", name="儲存").click()
    d.wait_for(state="detached")
    check("moved away", lambda: titles(pg, "報告") == ["測試報告"])
    pg.get_by_role("button", name="加連結").click()
    d = pg.locator(".p-dialog", has_text="加連結")
    d.locator("#link-url").fill("https://example.test/report-2/")
    d.locator("#link-url").press("Tab")
    d.get_by_role("button", name="看原本那個").click()
    pg.wait_for_url(f"**/docs/{other}/**")
    check("found in the other book, in a group of the same name", lambda: titles(pg, "報告") == ["第二份報告"] and pg.locator(".link.found").count() == 1)

    # --- many at once
    pg.goto(f"{BASE}/app/docs/{book}/")
    pg.get_by_role("button", name="一次加很多個").click()
    d = pg.locator(".p-dialog")
    d.locator("#import-text").fill("沒有網址的一行")
    d.get_by_role("button", name="下一步").click()
    check("asks for addresses", lambda: "沒有找到網址" in d.inner_text())
    lines = [f"批次 {i} https://example.test/many/{i}" for i in range(1, 66)]
    lines[1] = "- [批次 2](https://example.test/many/2) 第二個的用途"
    lines[2] = "| 批次 3 | https://example.test/many/3 |"
    d.locator("#import-text").fill("\n".join(["|---|---|", *lines, "https://example.test/many/no-title", "https://example.test/many/1/", "存過的 https://example.test/tool", "這行只有字"]))
    shot(pg, "import")
    d.get_by_role("button", name="下一步").click()
    d.get_by_text("66 個可以加入，2 個會略過，1 行不是網址，還有 1 個沒有標題").wait_for()
    check("waits for the missing title", lambda: d.get_by_role("button", name="加入 66 個").is_disabled())
    check("skipped ones say why", lambda: "和前面的一樣" in d.locator(".skipped").inner_text() and "已經存在" in d.locator(".skipped").inner_text() and "這行只有字" in d.locator(".skipped").inner_text())
    d.get_by_placeholder("請填標題").last.fill("補上的標題")
    pick(pg, d, "import-group", "新的分組…")
    d.locator("#import-new-group").fill("整批")
    check("the list of groups closes", lambda: pg.get_by_role("option").count() == 0)
    d.locator("li .p-select").nth(1).click()
    pg.get_by_role("option", name="報告", exact=True).click()
    shot(pg, "import-check")
    c.request.post(f"{BASE}/api/linkbooks/{other}/items/", data={"url": "https://example.test/many/5", "title": "搶先的"}, headers=headers)
    d.get_by_role("button", name="加入 66 個").click()
    d.get_by_role("button", name="加入 65 個").wait_for()
    check("all or nothing", lambda: "還沒有存" in d.inner_text() and len(c.request.get(f"{BASE}/api/linkbooks/{book}/").json()["items"]) == 3)
    d.get_by_role("button", name="加入 65 個").click()
    d.wait_for(state="detached")
    check("added in the order pasted", lambda: titles(pg, "整批") == [f"批次 {i}" for i in range(1, 66) if i not in (2, 5)] + ["補上的標題"])
    check("one went elsewhere, with its purpose", lambda: "批次 2" in titles(pg, "報告") and "第二個的用途" in section(pg, "報告").inner_text())

    # --- searching the whole site
    pg.keyboard.press("Control+k")
    pg.keyboard.type("產生器")
    option = pg.locator(".option", has_text="產生器").first
    option.wait_for()
    check("Ctrl+K lists links", lambda: book_title in option.inner_text())
    shot(pg, "palette")
    with c.expect_page() as opened:
        option.click()
    check("and opens them", opened.value.url.startswith("https://example.test/tool") or "chrome-error" in opened.value.url, opened.value.url)
    opened.value.close()
    pg.goto(f"{BASE}/app/library/?q=批次")
    found = pg.locator(".found")
    check("the document search shows links", lambda: "64 個" in found.inner_text() and found.locator("li").count() == 5)
    shot(pg, "search")
    found.get_by_role("button", name="再顯示").click()
    check("more of them", lambda: found.locator("li").count() == 20 and "多打幾個字" in found.inner_text())
    pg.goto(f"{BASE}/app/library/?q=產生器")
    pg.locator(".found p a").first.click()
    check("leads to the book", lambda: "產生器" in pg.locator(".link.found").last.inner_text())
    pg.goto(f"{BASE}/app/collections/uncategorized/?q=產生器")
    pg.locator(".empty-title").wait_for()
    check("a collection shows its own links only", lambda: pg.locator(".found").count() == 0)

    # --- lists
    pg.goto(f"{BASE}/app/library/?q={stamp}")
    row = pg.locator("tr", has_text=book_title)
    check("the list says what it is", lambda: row.locator(".format svg").count() == 1 and row.locator(".format").get_attribute("title") == "連結本"
          and "67 個" in row.inner_text())
    shot(pg, "library")
    pg.keyboard.press("Control+k")
    pg.keyboard.type("新增連結本")
    pg.wait_for_timeout(500)
    pg.keyboard.press("Enter")
    check("Ctrl+K makes one", lambda: pg.locator(".p-dialog", has_text="新增連結本").is_visible())

    # --- an editor
    ce, editor, _ = login(b, "editor", ignore=("404",))
    editor.get_by_role("button", name="新增 Markdown").wait_for()
    editor.wait_for_timeout(500)
    check("editor: no button", lambda: editor.get_by_role("button", name="新增連結本").count() == 0)
    editor.goto(f"{BASE}/app/library/?q={stamp}")
    editor.wait_for_timeout(800)
    check("editor: not in the list", lambda: "規格連結" not in editor.locator("main").inner_text())
    editor.goto(f"{BASE}/app/library/?q=產生器")
    editor.locator(".empty-title").wait_for()
    check("editor: no links in the search", lambda: editor.locator(".found").count() == 0)
    editor.keyboard.press("Control+k")
    editor.keyboard.type("產生器")
    editor.wait_for_timeout(900)
    check("editor: nor with Ctrl+K", lambda: "找不到" in editor.locator(".palette .empty").inner_text())
    editor.keyboard.press("Escape")
    editor.goto(f"{BASE}/app/docs/{book}/")
    editor.locator(".state-title").wait_for()
    check("editor: not there", lambda: "規格連結" not in editor.content())

    # --- phone, dark
    cp, phone, _ = login(b, "admin", w=390, h=844, dark=True)
    phone.goto(f"{BASE}/app/docs/{book}/")
    phone.locator("a.title").first.wait_for()
    check("phone: fits", lambda: overflow(phone) <= 0, lambda: overflow(phone))
    shot(phone, "phone", full_page=True)
    phone.get_by_role("button", name="編輯：測試報告").last.click()
    phone.locator("#link-title").wait_for()
    check("phone: dialog fits", lambda: phone.evaluate("(d => d.scrollWidth - d.clientWidth)(document.querySelector('.p-dialog'))") <= 0)
    shot(phone, "phone-edit")
    phone.keyboard.press("Escape")
    phone.get_by_role("button", name="一次加很多個").click()
    phone.locator("#import-text").fill("手機 https://example.test/phone\nhttps://example.test/phone-2\n" + SHORT)
    phone.get_by_role("button", name="下一步").click()
    phone.get_by_role("button", name="加入 3 個").wait_for()
    check("phone: the import fits", lambda: phone.evaluate("(d => d.scrollWidth - d.clientWidth)(document.querySelector('.p-dialog'))") <= 0)
    check("phone: no group is written out", lambda: all("未分組" in text for text in phone.locator(".p-dialog .p-select").all_inner_texts()))
    shot(phone, "phone-import")
    tablet = cp.new_page()
    tablet.set_viewport_size({"width": 820, "height": 1100})
    tablet.goto(f"{BASE}/app/docs/{book}/")
    tablet.locator("a.title").first.wait_for()
    check("tablet: fits", lambda: overflow(tablet) <= 0)
    shot(tablet, "tablet")

    for document, title in ((book, book_title), (other, f"另一本 {stamp}")):
        c.request.delete(f"{BASE}/api/documents/{document}/", headers=headers)
        gone = c.request.post(f"{BASE}/api/trash/{document}/delete/", data={"title": title, "confirm": True}, headers=headers)
        check("cleaned up", gone.status in (202, 204), gone.status)


with sync_playwright() as p:
    browser = p.chromium.launch()
    run(browser)
    browser.close()
finish(expected=("409", "400", "ERR_NAME_NOT_RESOLVED"))
