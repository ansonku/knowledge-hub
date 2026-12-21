"""Many links at once: picking, whole groups, what a search leaves, moving to a group (also a new one), undo, states,
another book, when somebody else was faster, phone. Switches link books on (and leaves them on)."""
from playwright.sync_api import sync_playwright

from harness import BASE, check, finish, login, out, stamp


def overflow(pg):
    return pg.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")


def shot(pg, name, **options):
    pg.wait_for_timeout(400)  # dialogs and toasts slide in
    pg.screenshot(path=str(out / f"linkmany-{name}.png"), **options)


def section(pg, name):
    return pg.locator(".section", has=pg.get_by_role("heading", name=name, exact=True))


def titles(pg, name):
    return [text.split("（")[0].strip() for text in section(pg, name).locator(".title").all_inner_texts()]


def headings(pg):
    return pg.locator(".section h2").all_inner_texts()


def group_box(pg, name):
    return pg.get_by_role("checkbox", name=f"選取整組：{name}", exact=True)


def tick(pg, *names):
    for name in names:
        pg.get_by_role("checkbox", name=f"選取：{name}", exact=True).last.check()


def choose(pg, button, target, action, new=None):
    pg.locator(".bar").get_by_role("button", name=button).click()
    d = pg.locator(".p-dialog")
    d.get_by_role("radio", name=target).check()
    if new:
        d.locator("#many-new-group").fill(new)
        shot(pg, "dialog")
    d.get_by_role("button", name=action).click()
    d.wait_for(state="detached")


def run(b):
    c, pg, headers = login(b, "admin", ignore=("409",))
    c.request.put(f"{BASE}/api/admin/linkbooks/", data={"enabled": True}, headers=headers)
    names = (f"整理 {stamp}", f"另一本 {stamp}")
    book, other = (c.request.post(f"{BASE}/api/linkbooks/", data={"title": name}, headers=headers).json()["id"] for name in names)
    try:
        rows = [("甲一", "甲"), ("甲二", "甲"), ("乙一", "乙"), *((f"散 {index}", "") for index in range(1, 7))]
        for index, (title, group) in enumerate(rows):
            made = c.request.post(f"{BASE}/api/linkbooks/{book}/items/", headers=headers, data={
                "url": f"https://many.test/{stamp}/{index}", "title": title, "purpose": f"{title}的用途", "group": group, "starred": title == "乙一"})
            assert made.status == 201, made.text()
        pg.goto(f"{BASE}/app/docs/{book}/")
        pg.get_by_role("button", name="選取", exact=True).click()
        check("nothing to open or edit while picking", lambda: pg.locator(".section a, .section button").count() == 0)
        check("nothing to do yet", lambda: "點連結來選取" in pg.locator(".bar").inner_text() and pg.locator(".bar button").count() == 1)

        # --- picking
        pg.locator(".pick", has_text="散 6").click()
        check("a click anywhere in the row picks it", lambda: "已選 1 個" in pg.locator(".bar").inner_text())
        check("a group partly picked", lambda: group_box(pg, "未分組").evaluate("e => e.indeterminate"))
        group_box(pg, "乙").check()
        check("a starred link is picked in both places", lambda: group_box(pg, "加星號").is_checked() and "已選 2 個" in pg.locator(".bar").inner_text())
        pg.locator("#link-find").fill("甲")
        check("says how many are out of sight", lambda: "2 個現在看不到" in pg.locator(".bar").inner_text())
        pg.get_by_role("button", name="全選找到的 2 個").click()
        pg.locator("#link-find").fill("")
        check("picked through a search", lambda: "已選 4 個" in pg.locator(".bar").inner_text() and group_box(pg, "甲").is_checked())
        shot(pg, "picking")

        # --- a new group, and back
        choose(pg, "移到分組", "新的分組…", "移過去", new="收好的")
        check("moved, and the empty groups are gone", lambda: headings(pg) == ["加星號", "收好的", "未分組"] and len(titles(pg, "收好的")) == 4)
        check("ready for the next few", lambda: "點連結來選取" in pg.locator(".bar").inner_text())
        shot(pg, "moved")
        undo, bar = pg.locator(".undo"), pg.locator(".bar")
        check("the way back is not under the bar", lambda: undo.bounding_box()["y"] + undo.bounding_box()["height"] <= bar.bounding_box()["y"])
        undo.get_by_role("button", name="復原").click()
        check("back, groups in their places", lambda: headings(pg) == ["加星號", "甲", "乙", "未分組"] and titles(pg, "甲") == ["甲二", "甲一"])
        tick(pg, "散 1", "散 2")
        choose(pg, "移到分組", "甲", "移過去")
        check("to a group there is; the order by time stays", lambda: titles(pg, "甲") == ["散 2", "散 1", "甲二", "甲一"])

        # --- states
        tick(pg, "散 3", "散 4")
        choose(pg, "改狀態", "舊版", "改狀態")
        check("old ones step aside", lambda: titles(pg, "未分組") == ["散 6", "散 5"])
        pg.get_by_role("button", name="顯示 2 個舊版").click()
        group_box(pg, "舊版和打不開的").check()
        choose(pg, "改狀態", "使用中", "改狀態")
        check("and come back", lambda: titles(pg, "未分組") == ["散 6", "散 5", "散 4", "散 3"])

        # --- another book
        group_box(pg, "甲").check()
        choose(pg, "搬到另一本", names[1], "搬過去")
        there = lambda: c.request.get(f"{BASE}/api/linkbooks/{other}/").json()  # noqa: E731
        check("moved with their group", lambda: "甲" not in headings(pg) and len(there()["items"]) == 4 and [row["name"] for row in there()["groups"]] == ["甲"])
        pg.locator(".undo").get_by_role("button", name="復原").click()
        check("and back", lambda: headings(pg) == ["加星號", "甲", "乙", "未分組"] and there()["items"] == [])

        # --- removing
        pg.locator("#link-find").fill("散 3")
        tick(pg, "散 3")
        pg.locator("#link-find").fill("甲")
        group_box(pg, "甲").check()
        pg.locator(".bar").get_by_role("button", name="移除").click()
        d = pg.locator(".p-dialog")
        check("asks, and names them", lambda: "移除 3 個連結？" in d.inner_text() and "甲一" in d.inner_text() and "1 個現在看不到" in d.inner_text())
        shot(pg, "remove")
        d.get_by_role("button", name="取消").click()
        d.wait_for(state="detached")
        check("nothing went", lambda: titles(pg, "甲") == ["甲二", "甲一"])
        pg.locator(".bar").get_by_role("button", name="移除").click()
        d.get_by_role("button", name="移除", exact=True).click()
        d.wait_for(state="detached")
        pg.locator("#link-find").fill("")
        check("removed", lambda: titles(pg, "甲") == ["散 2", "散 1"] and titles(pg, "未分組") == ["散 6", "散 5", "散 4"])
        pg.locator(".undo").get_by_role("button", name="復原").click()
        check("all back, in their places", lambda: headings(pg) == ["加星號", "甲", "乙", "未分組"] and len(titles(pg, "甲")) == 4 and "散 3" in titles(pg, "未分組"))
        tick(pg, "散 3", "散 4")
        pg.locator(".bar").get_by_role("button", name="移除").click()
        d.get_by_role("button", name="移除", exact=True).click()
        d.wait_for(state="detached")
        pg.get_by_role("button", name="完成").click()
        pg.locator(".removed summary").click()
        pg.get_by_role("button", name="全部復原").click()
        check("all back later as well", lambda: pg.locator(".removed").count() == 0 and "散 4" in titles(pg, "未分組"))
        pg.get_by_role("button", name="選取", exact=True).click()

        group_box(pg, "甲").check()
        pg.locator(".bar").get_by_role("button", name="移除").click()
        d.get_by_role("button", name="移除", exact=True).click()
        d.wait_for(state="detached")
        check("a whole group goes", lambda: headings(pg) == ["加星號", "乙", "未分組"])
        pg.locator(".undo").get_by_role("button", name="復原").click()
        check("and comes back to its place", lambda: headings(pg) == ["加星號", "甲", "乙", "未分組"])

        # --- somebody else was faster
        tick(pg, "散 5", "散 6")
        gone = next(row for row in c.request.get(f"{BASE}/api/linkbooks/{book}/").json()["items"] if row["title"] == "散 5")
        c.request.delete(f"{BASE}/api/linkbooks/items/{gone['id']}/", headers=headers)
        pg.locator(".bar").get_by_role("button", name="移到分組").click()
        d = pg.locator(".p-dialog")
        d.get_by_role("radio", name="乙").check()
        d.get_by_role("button", name="移過去").click()
        check("says nothing was changed", lambda: "全部都還沒有改" in d.inner_text())
        d.get_by_role("button", name="取消").click()
        d.wait_for(state="detached")
        pg.get_by_role("button", name="完成").click()
        check("as before when done", lambda: pg.locator(".bar").count() == 0 and pg.get_by_role("button", name="加連結").is_visible() and pg.locator("a.title").count() > 0)
        shot(pg, "done")

        # --- phone, dark
        cp, phone, _ = login(b, "admin", w=390, h=844, dark=True)
        phone.goto(f"{BASE}/app/docs/{book}/")
        phone.locator("a.title").first.wait_for()
        shot(phone, "phone")
        phone.get_by_role("button", name="選取", exact=True).click()
        group_box(phone, "甲").check()
        check("phone: fits", lambda: overflow(phone) <= 0, lambda: overflow(phone))
        shot(phone, "phone-picking")
        choose(phone, "移到分組", "乙", "移過去")
        shot(phone, "phone-moved")
        box = lambda selector: phone.locator(selector).bounding_box()  # noqa: E731
        check("phone: the way back is not under the bar", lambda: box(".undo")["y"] + box(".undo")["height"] <= box(".bar")["y"])
        cp.close()
    finally:
        for document, title in zip((book, other), names):
            c.request.delete(f"{BASE}/api/documents/{document}/", headers=headers)
            done = c.request.post(f"{BASE}/api/trash/{document}/delete/", data={"title": title, "confirm": True}, headers=headers)
            check("cleaned up", done.status in (202, 204), done.status)


with sync_playwright() as p:
    browser = p.chromium.launch()
    try:
        run(browser)
    finally:
        browser.close()
finish()
