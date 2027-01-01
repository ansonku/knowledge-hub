"""系統狀態: how many documents of each kind, pictures and videos; each kind opens the document list with only that kind.
Switches notebooks and link books on (and leaves them on). Its documents are deleted at the end."""
import sys

from playwright.sync_api import sync_playwright

from harness import BASE, check, finish, login, out, stamp

sys.path.insert(0, "/samples")
from pdf_samples import sample

NAMES = {"md": "Markdown 文章", "html": "HTML", "pdf": "PDF", "gallery": "相簿", "mistakes": "錯題本", "links": "連結本"}

with sync_playwright() as p:
    b = p.chromium.launch()
    c, pg, headers = login(b, "admin")
    r = c.request

    def switch(what, on):
        assert r.put(f"{BASE}/api/admin/{what}/", data={"enabled": on}, headers=headers).ok

    def upload(name, data, kind="text/plain"):
        answer = r.post(f"{BASE}/api/documents/", headers=headers, multipart={"file": {"name": name, "mimeType": kind, "buffer": data}})
        assert answer.status == 201, answer.text()
        return answer.json()["id"]

    def content():
        return r.get(f"{BASE}/api/admin/system/").json()["content"]

    def tile(kind):
        return pg.locator(".kind", has=pg.locator("strong", has_text=NAMES[kind]))

    def overflow(page):
        return page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")

    switch("mistakes", True); switch("linkbooks", True)
    before = content()
    made = {}
    try:
        for kind in ("md", "gallery"):
            made[kind] = upload(f"統計 {kind} {stamp}.md", f"# {kind} {stamp}".encode())
        assert r.patch(f"{BASE}/api/documents/{made['gallery']}/", data={"presentation": "gallery"}, headers=headers).ok
        made["html"] = upload(f"統計 html {stamp}.html", f"<p>{stamp}</p>".encode(), "text/html")
        made["pdf"] = upload(f"統計 pdf {stamp}.pdf", sample([f"stats {stamp}"]), "application/pdf")
        made["mistakes"] = r.post(f"{BASE}/api/mistakes/books/", data={"title": f"統計 mistakes {stamp}"}, headers=headers).json()["id"]
        made["links"] = r.post(f"{BASE}/api/linkbooks/", data={"title": f"統計 links {stamp}"}, headers=headers).json()["id"]
        document = r.get(f"{BASE}/api/documents/{made['md']}/").json()
        assert r.post(f"{BASE}/api/documents/{made['md']}/publication/", headers=headers,
                      data={"version": document["current_version"]["id"], "title": document["title"]}).ok
        now = content()
        check("each kind has one more", all(now["kinds"][k]["documents"] == before["kinds"][k]["documents"] + 1 for k in NAMES), now["kinds"])
        check("kinds add up to the total", sum(k["documents"] for k in now["kinds"].values()) == now["documents"])

        # ---- The page
        pg.goto(f"{BASE}/app/admin/system/")
        for kind in NAMES:
            check(f"{kind}: the number", lambda: tile(kind).locator(".kind-count").inner_text().replace(",", "") == str(now["kinds"][kind]["documents"]))
        check("published, where a kind can be", lambda: f"{now['kinds']['md']['published']} 份已公開" in tile("md").inner_text())
        check("who reads the others", lambda: "只給成員看" in tile("pdf").inner_text() and "只給管理員看" in tile("links").inner_text())
        totals = pg.locator(".totals")
        check("pictures and videos", lambda: f"{now['images']}\n圖片" in totals.inner_text() and f"{now['videos']}\n影片" in totals.inner_text(), totals.inner_text)
        pg.screenshot(path=str(out / "content-stats-1440.png"), full_page=True)

        # ---- Each tile opens the list with that kind only
        for kind, name in NAMES.items():
            pg.goto(f"{BASE}/app/admin/system/")
            tile(kind).click()
            pg.wait_for_url(f"**/app/library/?kind={kind}")
            check(f"{kind}: the filter shows it", lambda: name in pg.locator(".facet").first.inner_text())
            check(f"{kind}: as many as the tile said", lambda: f"{now['kinds'][kind]['documents']} 份文件" in pg.locator("main").inner_text())
            pg.goto(f"{BASE}/app/library/?kind={kind}&q={stamp}")
            check(f"{kind}: only that one", lambda: pg.locator("tbody tr").count() == 1 and f"統計 {kind} {stamp}" in pg.locator("tbody").inner_text())
        pg.goto(f"{BASE}/app/library/?format=pdf&q={stamp}")
        check("an old bookmark still works", lambda: pg.locator("tbody tr").count() == 1 and f"統計 pdf {stamp}" in pg.locator("tbody").inner_text())
        pg.get_by_role("button", name="清除篩選").click()
        check("cleared", lambda: "format" not in pg.url and "q=" not in pg.url)
        pg.locator(".facet").first.click()
        check("all six to choose from", lambda: pg.locator(".p-select-option").all_inner_texts() == list(NAMES.values()), lambda: pg.locator(".p-select-option").all_inner_texts())
        pg.locator(".p-select-option", has_text="相簿").click()
        check("chosen in the list", lambda: pg.url.endswith("?kind=gallery"))

        # ---- Others
        ce, editor, _ = login(b, "editor")
        editor.goto(f"{BASE}/app/library/")
        editor.locator(".facet").first.click()
        check("editor: no link books", lambda: editor.locator(".p-select-option").all_inner_texts() == [n for k, n in NAMES.items() if k != "links"])
        cp, phone, _ = login(b, "admin", w=390, h=844, dark=True)
        phone.goto(f"{BASE}/app/admin/system/")
        check("phone: all there", lambda: phone.locator(".kind").count() == 6)
        check("phone: nothing sticks out", lambda: overflow(phone) <= 0, lambda: overflow(phone))
        phone.screenshot(path=str(out / "content-stats-390-dark.png"), full_page=True)
        cw, tablet, _ = login(b, "admin", w=820, h=1100)
        tablet.goto(f"{BASE}/app/admin/system/"); tablet.locator(".kind").first.wait_for()
        check("tablet: nothing sticks out", lambda: overflow(tablet) <= 0, lambda: overflow(tablet))
        tablet.screenshot(path=str(out / "content-stats-820.png"), full_page=True)

        # ---- Switched off: still counted, but there is no list to open
        switch("mistakes", False)
        pg.goto(f"{BASE}/app/admin/system/")
        check("off: says so and opens nothing", lambda: "功能已關閉" in tile("mistakes").inner_text() and tile("mistakes").get_attribute("href") is None)
    finally:
        switch("mistakes", True)
        gone = [r.delete(f"{BASE}/api/documents/{pk}/", headers=headers).ok
                and r.post(f"{BASE}/api/trash/{pk}/delete/", data={"title": f"統計 {kind} {stamp}", "confirm": True}, headers=headers).ok
                for kind, pk in made.items()]
        check("cleaned up", all(gone), gone)
finish()
