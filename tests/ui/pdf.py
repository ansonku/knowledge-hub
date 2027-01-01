"""PDF documents: upload (admins only, locked and damaged files), the reader (pages, zoom, contents, search, links, full
window), versions, a scan, publishing refused, the reading portal, and a phone. Files come from pdf_samples.py."""
import sys

from playwright.sync_api import sync_playwright

from harness import BASE, check, finish, login, out, stamp

sys.path.insert(0, "/samples")
from pdf_samples import sample

TITLE = f"PDF 測試 {stamp}"
PAGES = [f"Page {n} of the manual {stamp}" for n in range(1, 41)]
PAGES[30:] = [f"Page {n} pressure valve" for n in range(31, 41)]
PAGES[24] = f"REG A LOCK watchdog timer {stamp}"
PAGES[29] = "watchdog again"
BOOK = sample(PAGES, bookmarks=[("Introduction", 1), ("Registers", 25), ("Appendix", 40)], link="https://example.com/manual")


def pdf(name, data):
    return {"name": name, "mimeType": "application/pdf", "buffer": data}


def choose(pg, files):
    with pg.expect_file_chooser() as chooser:
        pg.locator(".upload-button").click()
    chooser.value.set_files(files)


def page_number(pg):
    return pg.get_by_label("頁碼").input_value()


def drawn(pg, number):
    """Page `number` is drawn: its canvas has something darker than paper on it."""
    return pg.evaluate("""number => {
        const canvas = document.querySelector(`.pdfViewer .page[data-page-number="${number}"] canvas`)
        if (!canvas || !canvas.width) return false
        const copy = document.createElement('canvas'); copy.width = canvas.width; copy.height = canvas.height
        const context = copy.getContext('2d'); context.drawImage(canvas, 0, 0)
        const { data } = context.getImageData(0, 0, copy.width, Math.ceil(copy.height / 6))
        for (let i = 0; i < data.length; i += 4) if (data[i + 3] && data[i] < 120) return true
        return false
    }""", number)


with sync_playwright() as p:
    b = p.chromium.launch()
    c, pg, headers = login(b, "admin")
    requests = []
    pg.on("response", lambda r: "/download/" in r.url and requests.append((r.status, r.request.headers.get("range", ""))))

    # ---- Upload
    pg.goto(f"{BASE}/app/library/"); pg.wait_for_load_state("networkidle")
    choose(pg, [pdf(f"{TITLE}.pdf", BOOK), pdf("locked.pdf", sample(["x"], password="abc")), pdf("broken.pdf", b"not a pdf at all"),
                pdf(f"{TITLE} 掃描.pdf", sample(["", ""])), pdf(f"{TITLE} 中文.PDF", sample(["看門狗計時器", "第二頁"]))])
    tray = pg.locator(".tray")
    check("locked file: says why", lambda: "這個 PDF 有密碼" in tray.inner_text())
    check("damaged file: says why", lambda: "不是有效的 PDF" in tray.inner_text())
    rows = lambda: {d["title"]: d for d in c.request.get(f"{BASE}/api/documents/", params={"q": TITLE, "file_format": "pdf"}).json()["results"]}
    check("the good ones are added", lambda: set(rows()) == {TITLE, f"{TITLE} 掃描", f"{TITLE} 中文"}, lambda: str(list(rows())))
    found = rows()
    book, scan, chinese = found[TITLE]["id"], found[f"{TITLE} 掃描"]["id"], found[f"{TITLE} 中文"]["id"]
    pg.goto(f"{BASE}/app/library/?q={TITLE}"); pg.wait_for_load_state("networkidle")
    check("list shows the PDF badge", lambda: pg.locator(".format.pdf").first.inner_text() == "PDF")

    # ---- Reading
    requests.clear()
    pg.goto(f"{BASE}/app/docs/{book}/")
    check("first page is drawn", lambda: drawn(pg, 1))
    check("page count", lambda: pg.locator(".pages .total").inner_text() == "/ 40" and "40 頁" in pg.locator(".head .meta").inner_text())
    check("later pages wait", lambda: not drawn(pg, 30))
    check("text can be selected", lambda: PAGES[0] in pg.locator('.page[data-page-number="1"] .textLayer').inner_text())
    link = pg.locator(".annotationLayer a[href^='https://example.com/']")
    check("links open elsewhere", lambda: link.get_attribute("target") == "_blank" and "noopener" in link.get_attribute("rel"))
    pg.screenshot(path=str(out / "pdf-read-1440.png"))
    pg.get_by_label("頁碼").fill("30"); pg.get_by_label("頁碼").press("Enter")
    check("go to a page", lambda: page_number(pg) == "30" and drawn(pg, 30))
    pg.get_by_label("頁碼").fill("999"); pg.get_by_label("頁碼").press("Enter")
    check("past the end: the last page", lambda: page_number(pg) == "40")
    pg.get_by_label("頁碼").fill("abc"); pg.get_by_label("頁碼").press("Enter")
    check("not a number: nothing moves", lambda: page_number(pg) == "40")
    width = lambda: pg.locator('.page[data-page-number="40"]').bounding_box()["width"]
    fitted = width()
    pg.get_by_role("button", name="放大").click()
    layers = lambda: pg.evaluate("""() => ['canvas', '.textLayer'].map(part =>
        Math.round(document.querySelector(`.page[data-page-number="40"] ${part}`).getBoundingClientRect().width))""")
    check("the text lies exactly over the picture", lambda: layers()[1] and abs(layers()[0] - layers()[1]) <= 1, lambda: str(layers()))
    check("zoom in", lambda: width() > fitted * 1.05)
    pg.get_by_role("button", name="符合寬度").click()
    check("fit the width again", lambda: abs(width() - fitted) < 2)
    pg.get_by_role("button", name="目錄", exact=True).last.click()
    pg.get_by_role("navigation", name="PDF 目錄").get_by_role("button", name="Registers").click()
    check("contents lead to the page", lambda: page_number(pg) == "25" and drawn(pg, 25))
    check("the page still fits beside the contents", lambda: pg.evaluate(
        "() => { const s = document.querySelector('.pdf .scroller'); return s.scrollWidth <= s.clientWidth + 1 }"))
    pg.screenshot(path=str(out / "pdf-contents-1440.png"))
    pg.get_by_role("button", name="目錄", exact=True).last.click()
    check("closing the contents widens the page again", lambda: abs(pg.locator('.page[data-page-number="25"]').bounding_box()["width"] - fitted) < 2)

    # ---- Search inside
    box, count = pg.get_by_label("在文件中搜尋"), pg.locator(".find .count")
    pg.get_by_label("頁碼").fill("1"); pg.get_by_label("頁碼").press("Enter")
    box.fill("WATCHDOG")
    check("finds every match", lambda: count.inner_text() == "1 / 2" and page_number(pg) == "25")
    box.press("Enter")
    check("next match", lambda: count.inner_text() == "2 / 2" and page_number(pg) == "30")
    box.press("Shift+Enter")
    check("previous match", lambda: count.inner_text() == "1 / 2" and page_number(pg) == "25")
    check("the match is marked", lambda: pg.locator(".textLayer .highlight.selected").inner_text().lower() == "watchdog")
    box.fill("REG_A_LOCK")
    check("underscores drawn as lines are found", lambda: count.inner_text() == "1 / 1" and page_number(pg) == "25")
    pg.screenshot(path=str(out / "pdf-find-1440.png"))
    box.fill("nothing like this")
    check("no match says so", lambda: count.inner_text() == "找不到")
    box.fill("")
    check("clearing removes the marks", lambda: pg.locator(".textLayer .highlight").count() == 0 and count.count() == 0)
    pg.locator(".pdf .scroller").focus(); pg.keyboard.press("Control+f")
    check("Ctrl+F searches the document", lambda: box.evaluate("e => e === document.activeElement"))

    # ---- From a search of the site
    word = f"watchdog {stamp}"
    pg.goto(f"{BASE}/app/library/?q={word}")
    row = pg.locator("tr", has=pg.get_by_role("link", name=TITLE, exact=True))
    check("the result names its pages", lambda: row.locator(".doc-page").all_inner_texts()[0] == "第 25 頁", lambda: str(row.locator(".doc-page").all_inner_texts()))
    check("and marks the words", lambda: row.locator(".found mark").first.inner_text().lower() == "watchdog")
    pg.screenshot(path=str(out / "pdf-results-1440.png"))
    check("one page has both words: nothing to open", lambda: row.locator(".more").count() == 0)
    pg.goto(f"{BASE}/app/library/?q=valve pressure")
    expand = row.get_by_role("button", name="符合的頁")
    check("says how many pages", lambda: "共 10 頁符合" in expand.inner_text() and row.locator(".doc-page").count() == 2)
    expand.click()
    check("opens every page in order", lambda: row.locator(".doc-page").all_inner_texts() == [f"第 {n} 頁" for n in range(31, 41)])
    pg.screenshot(path=str(out / "pdf-pages-1440.png"))
    expand.click()
    check("and closes", lambda: row.locator(".doc-page").count() == 2)
    pg.goto(f"{BASE}/app/library/?q=page")
    expand.click()
    check("twenty at a time", lambda: row.locator(".doc-page").count() == 20)
    row.get_by_role("button", name="再顯示").click()
    check("then the rest", lambda: row.locator(".doc-page").count() == 38 and row.get_by_role("button", name="再顯示").count() == 0, lambda: str(row.locator(".doc-page").count()))
    pg.goto(f"{BASE}/app/library/?q={word}")
    row.locator(".doc-page").first.click()
    check("the page opens", lambda: page_number(pg) == "25" and drawn(pg, 25) and "page=25" in pg.url)
    check("its words are marked", lambda: {m.lower() for m in pg.locator('.page[data-page-number="25"] .highlight').all_inner_texts()} == {"watchdog", str(stamp)})
    check("the toolbar stays in sight", lambda: pg.locator(".pdf .bar").bounding_box()["y"] > 56)
    pg.goto(f"{BASE}/app/library/?q=REG_A_LOCK")
    check("a name with drawn underscores", lambda: row.locator(".doc-page").all_inner_texts() == ["第 25 頁"] and row.locator(".found mark").inner_text() == "REG A LOCK")
    pg.keyboard.press("Control+k")
    pg.get_by_role("combobox", name="").last.fill("REG_A_LOCK")
    option = pg.get_by_role("option").filter(has_text="第 25 頁")
    check("the palette names the page", lambda: TITLE in option.inner_text())
    option.click()
    check("and opens it", lambda: page_number(pg) == "25" and count.inner_text() == "1 / 1")
    pg.goto(f"{BASE}/read/?q=REG_A_LOCK")
    card = pg.locator("a.card", has_text=TITLE)
    check("the portal's card names the page", lambda: "第 25 頁" in card.inner_text() and "page=25" in card.get_attribute("href"))
    card.click()
    check("and leads there", lambda: page_number(pg) == "25" and pg.locator(".textLayer .highlight.selected").count() == 1)
    pg.goto(f"{BASE}/app/library/?q=測試"); row.get_by_role("link", name=TITLE, exact=True).click()
    check("found by its title: opens at the start", lambda: box.is_enabled() and page_number(pg) == "1" and box.input_value() == "" and "hl=" not in pg.url)

    # ---- Full window
    pg.get_by_label("頁碼").fill("25"); pg.get_by_label("頁碼").press("Enter")
    pg.get_by_role("button", name="全畫面", exact=True).click()
    check("fills the window", lambda: pg.locator(".pdf").bounding_box() == {"x": 0, "y": 0, "width": 1440, "height": 900})
    check("on the same page", lambda: page_number(pg) == "25" and drawn(pg, 25))
    pg.screenshot(path=str(out / "pdf-full-1440.png"))
    pg.keyboard.press("Escape")
    check("Esc ends it", lambda: pg.locator(".pdf").bounding_box()["width"] < 1300)

    # ---- An address with a page; the download; versions
    pg.goto(f"{BASE}/app/docs/{book}/?page=33")
    check("?page= opens there", lambda: page_number(pg) == "33" and drawn(pg, 33))
    whole = c.request.get(f"{BASE}/api/documents/{book}/download/")
    check("download is the same file", whole.body() == BOOK and "attachment" in whole.headers["content-disposition"])
    part = c.request.get(f"{BASE}/api/documents/{book}/download/", headers={"Range": "bytes=5-14"})
    check("nginx passes parts on", part.status == 206 and part.body() == BOOK[5:15] and part.headers["content-range"] == f"bytes 5-14/{len(BOOK)}")
    pg.get_by_role("button", name="更多操作").click(); pg.get_by_role("menuitem", name="上傳新版本").click()
    dialog = pg.locator(".p-dialog", has_text="新增版本")
    with pg.expect_file_chooser() as chooser:
        dialog.get_by_role("button", name="選擇檔案").click()
    check("only PDFs are offered", chooser.value.element.get_attribute("accept") == ".pdf")
    chooser.value.set_files([pdf("new.pdf", sample(["Edition two"]))])
    dialog.get_by_role("button", name="建立新版本").click(); dialog.wait_for(state="hidden")
    check("the new version shows", lambda: pg.locator(".pages .total").inner_text() == "/ 1" and drawn(pg, 1))
    pg.goto(f"{BASE}/app/docs/{book}/?panel=versions")
    check("no comparing PDFs", lambda: pg.locator(".timeline .entry").count() == 2 and pg.locator(".timeline input[type=checkbox]").count() == 0)
    pg.locator(".timeline").get_by_role("link", name="v1", exact=True).click()
    check("the old version opens", lambda: pg.locator(".pages .total").inner_text() == "/ 40" and drawn(pg, 1))

    # ---- A scan, Chinese, publishing
    pg.goto(f"{BASE}/app/docs/{scan}/?panel=publish")
    check("a scan says it cannot be searched", lambda: pg.get_by_text("這份 PDF 沒有文字").is_visible())
    check("publishing explains itself", lambda: pg.get_by_text("PDF 文件不能公開。登入的成員都看得到。").is_visible())
    pg.goto(f"{BASE}/app/docs/{chinese}/")
    check("Chinese is drawn", lambda: drawn(pg, 1))
    pg.get_by_label("在文件中搜尋").fill("計時器")
    check("Chinese can be found", lambda: count.inner_text() == "1 / 1")
    pg.screenshot(path=str(out / "pdf-chinese-1440.png"))

    # ---- The page limit setting
    pg.goto(f"{BASE}/app/admin/system/"); pg.wait_for_load_state("networkidle")
    check("the limit can be set", lambda: pg.get_by_text("PDF 文件").first.is_visible())

    # ---- A dark page, an editor, a reader on a phone
    dark, dpg, _ = login(b, "admin", dark=True)
    dpg.goto(f"{BASE}/app/docs/{chinese}/")
    check("dark: drawn", lambda: drawn(dpg, 1))
    dpg.screenshot(path=str(out / "pdf-dark-1440.png"))
    ec, epg, _ = login(b, "editor")
    epg.goto(f"{BASE}/app/library/"); epg.wait_for_load_state("networkidle")
    choose(epg, [pdf("mine.pdf", BOOK)])
    check("editors cannot add PDFs", lambda: "PDF 文件只限管理員上傳。" in epg.locator(".tray").inner_text())
    vc, vpg, _ = login(b, "viewer", w=390, h=844, has_touch=True, is_mobile=True, device_scale_factor=2)
    vpg.goto(f"{BASE}/read/{book}/")
    check("phone, reading portal: drawn", lambda: drawn(vpg, 1))
    check("phone: page count instead of minutes", lambda: "1 頁" in vpg.locator(".band .meta").inner_text() and "分鐘" not in vpg.locator(".band .meta").inner_text())
    check("phone: the tools fit on two lines", lambda: vpg.locator(".pdf .bar").bounding_box()["height"] < 110)
    check("phone: nothing sticks out", lambda: vpg.evaluate("document.documentElement.scrollWidth <= innerWidth"))
    vpg.goto(f"{BASE}/app/docs/{book}/?version={c.request.get(f'{BASE}/api/documents/{book}/versions/').json()['results'][1]['id']}&page=25")
    check("phone, workspace: opens at the page", lambda: page_number(vpg) == "25" and drawn(vpg, 25))
    vpg.locator(".pdf").scroll_into_view_if_needed()
    vpg.screenshot(path=str(out / "pdf-phone-390.png"))
    check("phone: room for a page number of four digits", vpg.get_by_label("頁碼").evaluate(
        "e => { const old = e.value; e.value = '2713'; const fits = e.scrollWidth <= e.clientWidth; e.value = old; return fits }"))
    vpg.get_by_role("button", name="全畫面", exact=True).click()
    check("phone: fills the window", lambda: vpg.locator(".pdf").bounding_box()["height"] == 844)
    vpg.screenshot(path=str(out / "pdf-phone-full-390.png"))

    # ---- Signed out while reading
    gone = b.new_context().request.get(f"{BASE}/api/documents/{book}/download/", headers={"Range": "bytes=0-9"})
    check("a visitor gets nothing", gone.status in (401, 403))

    for document in (book, scan, chinese):
        c.request.delete(f"{BASE}/api/documents/{document}/", headers=headers)
    b.close()
finish(expected=["status of 400 (Bad Request)"])  # the locked and the damaged file
