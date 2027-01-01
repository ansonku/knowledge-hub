"""The web clipper from end to end: the real extension in Chromium signs in to the site, saves articles with their
pictures, and meets what can go wrong. The articles are the made-up pages of tests/clipper."""
import http.server
import io
import json
import re
import shutil
import struct
import tempfile
import threading
import zipfile
import zlib
from pathlib import Path

from playwright.sync_api import sync_playwright

from harness import BASE, check, creds, finish, login, out, watch

held = threading.Event()  # while clear, /pics/ and /guarded/ wait: a slow site
held.set()


def png(width, height, shade):
    def part(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = (b"\0" + bytes((29, 78, shade)) * width) * height
    return b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) + part(b"IDAT", zlib.compress(rows)) + part(b"IEND", b"")


VECTOR = """<!DOCTYPE html><meta charset="utf-8"><title>Drawn by hand</title><article><h1>Drawn by hand</h1>
<p>A picture made of lines can be drawn at any size, which is why many people like it for diagrams that have to stay sharp.</p>
<p><img src="/pics/lines.svg" alt="lines"></p>
<p><img src="/pics/fake.png" alt="fake"></p>
<p>It is text inside, though, and text can carry programs, so a careful site turns it into dots before keeping it.</p></article>"""


class Web(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        name = self.path.strip("/")
        if name == "vector":
            self.answer(200, "text/html; charset=utf-8", VECTOR.encode())
        elif (page := Path("/pages") / f"{name}.html").is_file():
            self.answer(200, "text/html; charset=utf-8", page.read_bytes())
        elif name.endswith(".svg"):
            self.answer(200, "image/svg+xml", b'<svg xmlns="http://www.w3.org/2000/svg" width="80" height="40"><path d="M0 0L80 40" stroke="red"/></svg>')
        elif name.endswith("fake.png"):
            self.answer(200, "image/png", b"<html>please sign in</html>")
        elif name.endswith(".png") and not ("guarded" in name and self.headers.get("Referer")):
            held.wait(20)
            self.answer(200, "image/png", png(60, 30, len(name)))
        else:
            self.answer(404, "text/html", b"no")

    def answer(self, status, kind, body):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass

    def log_message(self, *args):
        pass


def the_extension(work):
    folder = Path(work) / "extension"
    shutil.copytree("/extension", folder)
    manifest = json.loads((folder / "manifest.json").read_text())
    manifest["host_permissions"] = manifest.pop("optional_host_permissions")  # nobody can press Chrome's own question
    (folder / "manifest.json").write_text(json.dumps(manifest))
    return folder


class Reader:
    """A person with the extension: opens an article, presses the icon."""

    def __init__(self, play, work, port):
        folder = the_extension(work)
        self.context = play.chromium.launch_persistent_context(
            str(Path(work) / "profile"), channel="chromium", viewport={"width": 900, "height": 700},
            args=[f"--disable-extensions-except={folder}", f"--load-extension={folder}", f"--host-resolver-rules=MAP *.example.com 127.0.0.1:{port}"])
        self.context.set_default_timeout(15000)
        listing = self.context.new_page()
        listing.goto("chrome://extensions")
        self.id = listing.evaluate("async () => (await chrome.management.getAll()).map(one => one.id)")[0]
        listing.close()

    def press(self, address):
        for page in self.context.pages[1:]:
            page.close()
        page = self.context.new_page()
        page.goto(address, wait_until="domcontentloaded")
        return self.window(page.url)

    def window(self, address):
        window = watch(self.context.new_page(), "extension", ignore=("Failed to load resource",))
        window.set_viewport_size({"width": 440, "height": 600})
        workers = self.context.service_workers
        if not workers:  # Chrome starts it when a window asks something
            window.goto(f"chrome-extension://{self.id}/popup.html")
        tab = (workers[0] if workers else window).evaluate("async address => (await chrome.tabs.query({})).find(tab => tab.url === address).id", address)
        window.goto(f"chrome-extension://{self.id}/popup.html?tab={tab}")
        return window


def allow(reader, window, name=None, site=BASE):
    """Press 登入並連接, then do what the site's window asks."""
    window.fill("#site", site)
    with reader.context.expect_page() as opened:
        window.click("#connect button")
    page = opened.value
    page.wait_for_selector("input[name=login], input[name=password]")
    if page.locator("input[name=login]").count():
        page.fill("input[name=login]", creds["admin"][0])
        page.fill("input[name=password]", creds["admin"][1])
        page.click("button.login-action")
        page.wait_for_selector(".connect form")
    check("the page says what it may do", "不能打開、修改或刪除" in page.inner_text(".connect"))
    if name:
        page.fill("#id_name", name)
    else:
        page.locator("input[name=connection]").last.check()
    page.fill("#id_password", creds["admin"][1])
    page.screenshot(path=str(out / f"clipper-allow-{'new' if name else 'again'}.png"), full_page=True)
    page.click("button.allow")


def main():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Web)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with sync_playwright() as play, tempfile.TemporaryDirectory() as work:
        browser = play.chromium.launch()
        c, pg, headers = login(browser, "admin")
        c.request.put(f"{BASE}/api/admin/clipper/", data={"enabled": True}, headers=headers)
        document = lambda pk: c.request.get(f"{BASE}/api/documents/{pk}/").json()  # noqa: E731
        body = lambda pk: c.request.get(f"{BASE}/api/documents/{pk}/versions/{document(pk)['current_version']['id']}/download/").text()  # noqa: E731
        titled = lambda title: [row["id"] for row in c.request.get(f"{BASE}/api/documents/").json()["results"] if row["title"] == title]  # noqa: E731
        reader = Reader(play, work, server.server_port)
        lamp, bread = "http://blog.example.com/lazy", "http://bread.example.com/bold"

        window = reader.press(lamp)
        title = lambda: window.evaluate("chrome.action.getTitle({})")  # noqa: E731
        chosen = lambda: window.eval_on_selector("#hub", "one => one.selectedOptions[0].label")  # noqa: E731
        check("its own name before a site is connected", lambda: window.inner_text("#heading") == title() == "Knowledge Hub 網頁剪藏")
        check("it asks to connect first", lambda: window.is_visible("#connect") and window.is_hidden("#clip"))
        window.screenshot(path=str(out / "clipper-connect.png"))
        window.fill("#site", "http://hub.example.com")
        window.click("#connect button")
        check("plain http is refused", lambda: "https" in window.inner_text("#connect-why"))
        allow(reader, window, "筆電")
        check("connected, and the article is there", lambda: "筆電" in window.inner_text("#who") and window.input_value("#title") == "燈塔的一天")
        check("then the site's name", lambda: chosen() == "Knowledge Hub" and window.title() == title() == "收藏到 Knowledge Hub")
        check("the picture is there", lambda: "1 張圖都下載得到" in window.inner_text("#pictures"))
        window.select_option("#category", label="UI 測試")
        window.fill("#tag", "UI 測試標籤")
        check("a tag is chosen", lambda: "UI 測試標籤" in window.inner_text("#chosen"))
        size = window.evaluate("[document.documentElement.scrollWidth, document.body.getBoundingClientRect().height]")
        check("it fits Chrome's window", size[0] <= 440 and size[1] <= 600, str(size))
        window.screenshot(path=str(out / "clipper-window.png"))
        window.click("#save")
        check("saved", lambda: "已收藏到「UI 測試」，1 張圖都存好了" in window.inner_text("#job-text"))
        window.screenshot(path=str(out / "clipper-saved.png"))
        pk = titled("燈塔的一天")[0]
        saved, text = document(pk), body(pk)
        check("with its collection, tag and source", saved["category_name"] == "UI 測試" and [tag["name"] for tag in saved["tags"]] == ["UI 測試標籤"]
              and saved["clipped"]["url"] == lamp and saved["clipped"]["published_on"] == "2022-07-05", str(saved))
        check("the text has the picture in KM", re.search(r"!\[燈\]\(/api/images/[0-9a-f-]{36}/\)", text) and "廣告" not in text and "example.com/guarded" not in text, text)
        with reader.context.expect_page() as opened:
            window.click("button:text-is('在 KM 打開')")
        check("it opens there", opened.value.url == f"{BASE}/app/docs/{pk}/", opened.value.url)
        pg.goto(f"{BASE}/app/docs/{pk}/")
        check("the picture shows", lambda: pg.evaluate("[...document.querySelectorAll('img')].some(image => image.src.includes('/api/images/') && image.naturalWidth === 60)"))
        pg.screenshot(path=str(out / "clipper-document.png"))
        source = pg.locator(".source")
        check("its page says where it came from", lambda: all(part in source.inner_text() for part in ("blog.example.com", "作者：海邊的人", "2022/7/5 發布", "收藏"))
              and source.locator("a").get_attribute("href") == lamp)
        pg.get_by_role("tab", name="發布").click()
        check("the publish tab says no", lambda: pg.get_by_text("從網路收藏的文章，不能公開").is_visible())
        pg.screenshot(path=str(out / "clipper-publish.png"))
        refused = c.request.post(f"{BASE}/api/documents/{pk}/publication/", data={"version": saved["current_version"]["id"], "title": saved["title"]}, headers=headers)
        check("it cannot be published", refused.status == 400 and "不能公開" in refused.text(), refused.text())

        window = reader.press(lamp)
        check("the same page tells the result first", lambda: "已收藏" in window.inner_text("#job-text"))
        window.click("button:text-is('關閉')")
        check("it says it was clipped before", lambda: "收藏過這篇，放在「UI 測試」" in window.inner_text("#before"))
        check("the collection is remembered", lambda: window.eval_on_selector("#category", "one => one.selectedOptions[0].label") == "UI 測試")
        check("another copy is a choice", lambda: window.inner_text("#save") == "再存一份" and window.is_enabled("#save"))
        window.screenshot(path=str(out / "clipper-before.png"))
        window.click("#save")
        check("another copy", lambda: "已收藏" in window.inner_text("#job-text") and len(titled("燈塔的一天")) == 2)

        window = reader.press(bread)
        check("a picture is lost", lambda: "2 張圖，有 1 張下載不到" in window.inner_text("#pictures"))
        window.click("#save")
        check("it asks before saving without it", lambda: "2 張圖有 1 張下載不到，文章還沒存" in window.inner_text("#job-text") and not titled("How bread rises"))
        window.screenshot(path=str(out / "clipper-lost.png"))
        window.click("button:text-is('再試一次')")
        check("still lost", lambda: "下載不到" in window.inner_text("#job-text"))
        window.click("button:text-is('先存文章')")
        check("saved without it", lambda: "有 1 張圖沒有存到" in window.inner_text("#job-text"))
        text = body(titled("How bread rises")[0])
        check("the text says so", "（圖片沒有存到：[inside](http://192.168.1.1/router.png)）" in text and "km-image" not in text and "clip-image" not in text, text)

        window = reader.press("http://draw.example.com/vector")
        check("an SVG is found, a page posing as a picture is not", lambda: "2 張圖，有 1 張下載不到" in window.inner_text("#pictures"))
        window.click("#save")
        window.click("button:text-is('先存文章')")
        check("an SVG is kept as dots", lambda: "有 1 張圖沒有存到" in window.inner_text("#job-text"))
        text = body(titled("Drawn by hand")[0])
        check("only the other one is missing", "![lines](/api/images/" in text and "沒有存到：[fake]" in text, text)

        window = reader.press("http://sheep.example.com/numbers")
        check("ready", lambda: "1 張圖都下載得到" in window.inner_text("#pictures") and window.is_enabled("#save"))
        held.clear()
        window.click("#save")
        check("saving", lambda: window.is_visible("#job"))
        window.close()  # as Chrome does when the person clicks elsewhere
        held.set()
        check("it goes on without the window", lambda: len(titled("Counting sheep in code")) == 1)

        # Stopped on the site while an article is on its way.
        connection = c.request.get(f"{BASE}/api/clipper/connections/").json()["connections"][0]
        check("the site counts the articles", connection["articles"] == 5 and connection["state"] == "active", str(connection))
        window = reader.press("http://other.example.com/numbers")
        check("ready again", lambda: window.is_enabled("#save") and "1 張圖都下載得到" in window.inner_text("#pictures"))
        c.request.post(f"{BASE}/api/clipper/connections/{connection['id']}/stop/", headers=headers)
        window.click("#save")
        check("it wants a new sign-in", lambda: "需要重新登入" in window.inner_text("#job-text"))
        window.screenshot(path=str(out / "clipper-signin.png"))
        window.click("button:text-is('重新登入')")
        allow(reader, window)
        check("and then saves the same article", lambda: "已收藏" in window.inner_text("#job-text"))
        check("still one connection", len(c.request.get(f"{BASE}/api/clipper/connections/").json()["connections"]) == 1)

        # A second site. It is the same one under its other address, which the extension cannot know.
        other = BASE.replace("127.0.0.1", "localhost")
        hosts = [address.split("//")[1] for address in (BASE, other)]
        window = reader.press("http://two.example.com/numbers")
        check("ready for a second site", lambda: window.is_enabled("#save"))
        window.select_option("#hub", "another")
        check("it asks for the address", lambda: window.is_visible("#connect") and window.input_value("#site") == "")
        window.screenshot(path=str(out / "clipper-another.png"))
        window.click("#back")
        check("or goes back", lambda: window.is_visible("#clip") and chosen() == "Knowledge Hub" and window.is_enabled("#save"))
        window.select_option("#hub", "another")
        allow(reader, window, "第二站", other)
        check("two sites with one name show their addresses", lambda: "第二站" in window.inner_text("#who") and chosen() == f"Knowledge Hub（{hosts[1]}）" and window.title() == title() == f"收藏到 Knowledge Hub（{hosts[1]}）")
        check("each has its own last collection", lambda: window.is_enabled("#save") and window.input_value("#category") == "")
        check("two sites fit", window.evaluate("document.documentElement.scrollWidth") <= 440)
        window.screenshot(path=str(out / "clipper-two.png"))
        window.fill("#title", "Changed by hand")
        window.select_option("#hub", BASE)
        check("the first again, and the article as it was", lambda: "筆電" in window.inner_text("#who") and window.is_enabled("#save")
              and window.input_value("#title") == "Changed by hand" and window.eval_on_selector("#category", "one => one.selectedOptions[0].label") == "UI 測試")
        window.select_option("#hub", other)
        check("the second again", lambda: "第二站" in window.inner_text("#who") and window.is_enabled("#save"))
        window = reader.press("http://two.example.com/numbers")
        check("the choice is remembered", lambda: "第二站" in window.inner_text("#who") and window.is_enabled("#save") and "都下載得到" in window.inner_text("#pictures"))
        articles = lambda: {row["name"]: row["articles"] for row in c.request.get(f"{BASE}/api/clipper/connections/").json()["connections"]}  # noqa: E731
        window.click("#save")
        check("saved to the chosen one", lambda: "已收藏" in window.inner_text("#job-text") and articles() == {"筆電": 6, "第二站": 1})
        check("it says where", lambda: window.inner_text("#heading") == f"收藏到 Knowledge Hub（{hosts[1]}）")
        with reader.context.expect_page() as opened:
            window.click("button:text-is('在 KM 打開')")
        check("and opens it there", opened.value.url.startswith(f"{other}/app/docs/"), opened.value.url)

        # An article waiting for one site must not go to another.
        window = reader.press("http://three.example.com/numbers")
        check("ready to be stopped", lambda: window.is_enabled("#save") and "都下載得到" in window.inner_text("#pictures"))
        second = next(row for row in c.request.get(f"{BASE}/api/clipper/connections/").json()["connections"] if row["name"] == "第二站")
        c.request.post(f"{BASE}/api/clipper/connections/{second['id']}/stop/", headers=headers)
        window.click("#save")
        check("the second wants a new sign-in", lambda: "需要重新登入" in window.inner_text("#job-text"))
        window.click("button:text-is('重新登入')")
        check("for that site", lambda: window.input_value("#site") == other and window.is_hidden("#where"))
        window.fill("#site", BASE)
        window.click("#connect button")
        check("the first does not get it", lambda: "需要重新登入" in window.inner_text("#job-text") and articles() == {"筆電": 6, "第二站": 1})
        window.click("#job-actions button:text-is('取消')")
        check("the first is chosen", lambda: "筆電" in window.inner_text("#who") and window.is_enabled("#save"))
        window.select_option("#hub", other)
        check("the second waits for a sign-in", lambda: window.is_visible("#connect") and window.input_value("#site") == other and window.inner_text("#who") == "移除")
        window.click("#who button")
        check("removed, the first is left", lambda: window.is_visible("#clip") and chosen() == "Knowledge Hub" and window.locator("#hub option").count() == 2)
        c.request.delete(f"{BASE}/api/clipper/connections/{second['id']}/", headers=headers)

        # An article in a page inside the page, with a drawing that has no address.
        framed = "http://blog.example.com/framed"
        window = reader.press(framed)
        check("found inside", lambda: window.is_enabled("#save") and "2 張圖都下載得到" in window.inner_text("#pictures"))
        window.click("#save")
        check("the drawing and its legend are kept", lambda: "2 張圖都存好了" in window.inner_text("#job-text"))
        pk = titled("The harbour at night")[0]
        text = body(pk)
        check("as pictures in KM", len(re.findall(r"!\[(?:Both walls from above|圖例：Left wall；Right wall)\]\(/api/images/[0-9a-f-]{36}/\)", text)) == 2
              and "### Fog comes in" in text and "drawing.invalid" not in text, text)
        check("the source is the page the person saw", document(pk)["clipped"]["url"] == framed)

        c.request.put(f"{BASE}/api/admin/clipper/", data={"enabled": False}, headers=headers)
        window = reader.press("http://new.example.com/bold")
        check("switched off on the site", lambda: "目前是關閉的" in window.inner_text("#message") and window.is_disabled("#save"))
        c.request.put(f"{BASE}/api/admin/clipper/", data={"enabled": True}, headers=headers)

        window = reader.press("http://new.example.com/bold")
        check("signing out", lambda: window.is_visible("#who button"))
        site = c.request.get(f"{BASE}/api/site/").json()
        renamed = "研發部門的知識庫與所有技術文件和操作手冊總整理"
        check("the site is renamed", c.request.patch(f"{BASE}/api/site/", data={"name": renamed, "tagline": site["tagline"]}, headers=headers).ok)
        window = reader.press("http://new.example.com/bold")
        check("a renamed site", lambda: chosen() == renamed and window.title() == title() == f"收藏到 {renamed}")
        check("a long name fits", lambda: window.evaluate("document.documentElement.scrollWidth") <= 440 and window.is_visible("#who button"))
        window.screenshot(path=str(out / "clipper-renamed.png"))
        c.request.patch(f"{BASE}/api/site/", data={"name": site["name"], "tagline": site["tagline"]}, headers=headers)
        window.click("#who button")
        check("signed out, its own name again", lambda: window.inner_text("#heading") == title() == "Knowledge Hub 網頁剪藏")
        check("asks to connect again", lambda: window.is_visible("#connect") and window.input_value("#site") == BASE)
        check("the site knows", lambda: c.request.get(f"{BASE}/api/clipper/connections/").json()["connections"][0]["state"] == "signed_out")
        reader.context.close()

        # The site's own pages.
        pg.goto(f"{BASE}/app/settings/")
        card = pg.locator("#clipper")
        check("個人設定 lists it", lambda: "收藏了 7 篇" in card.inner_text() and "已登出" in card.inner_text())
        card.screenshot(path=str(out / "clipper-card.png"))
        card.get_by_role("button", name="下載與安裝").click()
        check("how to install", lambda: BASE in pg.locator(".p-dialog").inner_text())
        pg.locator(".p-dialog").get_by_role("button", name="知道了").click()
        card.get_by_role("button", name="刪除：筆電").click()
        pg.get_by_role("button", name="刪除這個連線").click()
        check("deleted", lambda: "還沒有連線" in card.inner_text() and len(titled("燈塔的一天")) == 2)
        pg.goto(f"{BASE}/app/admin/site/#clipper")
        switch = pg.locator("#clipper")
        check("網站設定 has the switch, on", lambda: "開啟" in switch.locator(".notice-state").inner_text())
        switch.scroll_into_view_if_needed()
        switch.screenshot(path=str(out / "clipper-switch.png"))
        packed = c.request.get(BASE + switch.locator("a[download]").get_attribute("href"))
        files = zipfile.ZipFile(io.BytesIO(packed.body())) if packed.ok else None
        check("the download is this extension", files and files.read("knowledge-hub-clipper/manifest.json") == Path("/extension/manifest.json").read_bytes()
              and "knowledge-hub-clipper/vendor/Readability.js" in files.namelist(), str(packed.status))
        switch.locator("input[type=checkbox]").click()
        check("switched off", lambda: "關閉" in switch.locator(".notice-state").inner_text()
              and c.request.get(f"{BASE}/api/admin/clipper/").json() == {"enabled": False})
        pg.goto(f"{BASE}/app/settings/")
        check("then 個人設定 has no card", lambda: pg.locator("h1").count() and pg.locator("#clipper").count() == 0)
        pg.goto(f"{BASE}/app/admin/audit/")
        check("the audit log reads well", lambda: "使用網頁剪藏：開 → 關" in pg.inner_text("main") and "刪除網頁剪藏連線" in pg.inner_text("main")
              and "clip_" not in pg.inner_text("main"))
        c.request.put(f"{BASE}/api/admin/clipper/", data={"enabled": True}, headers=headers)
        pg.set_viewport_size({"width": 390, "height": 800})
        for name, address in (("document", f"docs/{pk}/"), ("settings", "settings/"), ("site", "admin/site/#clipper")):
            pg.goto(f"{BASE}/app/{address}")
            pg.locator(".source" if name == "document" else "#clipper").wait_for()
            pg.locator(".source" if name == "document" else "#clipper").scroll_into_view_if_needed()
            check(f"phone: {name} fits", lambda: pg.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth"))
            pg.screenshot(path=str(out / f"clipper-phone-{name}.png"))
        finish(expected=("status of 400",))


main()
