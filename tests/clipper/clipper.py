"""The browser extension in a real Chromium, on pages made up to have the same awkward parts as real sites."""
import http.server
import json
import shutil
import struct
import sys
import tempfile
import threading
import time
import zlib
from pathlib import Path

from playwright.sync_api import sync_playwright

EXTENSION, HERE, OUT = Path("/extension"), Path(__file__).parent, Path(sys.argv[1])
asked = []
# Enough of a KM site for the window to show what it found; tests/ui/clipper.py saves to a real one.
OPTIONS = {"connection": {"name": "筆電"}, "min_version": "0.2.0", "categories": [], "tags": [], "max_images": 100, "image_bytes": 10**7}


def png(width=60, height=30):
    def part(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = (b"\0" + b"\x1d\x4e\xd8" * width) * height
    return b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) + part(b"IDAT", zlib.compress(rows)) + part(b"IEND", b"")


class Site(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        host = self.headers["Host"]
        asked.append((host, self.path, self.headers.get("Referer"), self.headers.get("Cookie")))
        if self.path == "/api/clipper/options/":
            return self.answer(200, "application/json", json.dumps(OPTIONS).encode())
        page = HERE / "pages" / f"{self.path.strip('/')}.html"
        if self.path.endswith(".png") and not (self.path.startswith("/guarded/") and self.headers.get("Referer")):
            self.answer(200, "image/png", png())
        elif page.is_file():
            self.answer(200, "text/html; charset=utf-8", page.read_bytes())
        else:
            self.answer(403 if "guarded" in self.path else 404, "text/html", b"no")

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.answer(200, "application/json", b'{"clipped": null}')

    def answer(self, status, kind, body):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Set-Cookie", "seen=1; Path=/")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def build(folder, allowed):
    """A copy for the tests: nobody is there to press Chrome's own permission window."""
    shutil.copytree(EXTENSION, folder)
    manifest = json.loads((folder / "manifest.json").read_text())
    if allowed:
        manifest["host_permissions"] = manifest.pop("optional_host_permissions")
    else:
        manifest["host_permissions"] = ["http://bread.example.com/*"]  # in place of pressing the icon
    (folder / "manifest.json").write_text(json.dumps(manifest))
    return folder


class Browser:
    def __init__(self, play, work, port, allowed=True):
        folder = build(Path(work) / f"extension-{allowed}", allowed)
        self.context = play.chromium.launch_persistent_context(
            str(Path(work) / f"profile-{allowed}"), channel="chromium", viewport={"width": 900, "height": 700},
            args=[f"--disable-extensions-except={folder}", f"--load-extension={folder}", f"--host-resolver-rules=MAP * 127.0.0.1:{port}"])
        self.context.set_default_timeout(8000)
        listing = self.context.new_page()
        listing.goto("chrome://extensions")
        self.id = listing.evaluate("async () => (await chrome.management.getAll()).map(one => one.id)")[0]
        listing.goto(f"chrome-extension://{self.id}/popup.html")
        # As 0.2 kept it, when there was one site: it must go on without a new sign-in.
        listing.evaluate("old => chrome.storage.local.set(old)", {"name": "麵包店", "category": "c1", "hub": {
            "origin": "http://bread.example.com", "access": "a", "refresh": "r", "until": 9e12}})
        listing.close()

    def open(self, host, name, before=None):
        """The page, and the extension's window reading it."""
        page = self.context.new_page()
        page.goto(f"http://{host}/{name}")
        if before:
            page.evaluate(before)
        window = self.context.new_page()
        window.on("pageerror", lambda error: print("  error in the window:", error))
        window.set_viewport_size({"width": 440, "height": 600})
        window.goto(f"chrome-extension://{self.id}/popup.html")
        tab = window.evaluate("async address => (await chrome.tabs.query({})).find(tab => tab.url === address)?.id ?? null", page.url)
        window.goto(f"chrome-extension://{self.id}/popup.html?tab={tab}")
        until(window, "['preview', 'message', 'permission'].some(id => !document.getElementById(id).hidden)")
        self.page, self.window, self.tab = page, window, tab
        return window

    def clip(self, mode="article"):
        clip = self.window.evaluate("""async ([tabId, mode]) => (await chrome.scripting.executeScript(
            {target: {tabId}, func: wanted => globalThis.kmCapture(wanted), args: [mode]}))[0].result""", [self.tab, mode])
        for index, address in enumerate(clip.get("images", [])):
            clip["markdown"] = clip["markdown"].replace(f"(km-image:{index})", f"({address})")
        return clip


def until(window, condition):
    """wait_for_function does not work here: the extension's own rules forbid eval."""
    end = time.monotonic() + 8
    while not window.evaluate(condition):
        assert time.monotonic() < end, f"never happened: {condition}\n{window.inner_text('body')[:600]}"
        time.sleep(0.05)


def has(text, *parts):
    for part in parts:
        assert part in text, f"missing {part!r} in:\n{text}"


def lacks(text, *parts):
    for part in parts:
        assert part not in text, f"unwanted {part!r} in:\n{text}"


def lazy(browser):
    window = browser.open("bbs.huaweicloud.com", "lazy")
    clip = browser.clip()
    assert (clip["title"], clip["author"], clip["published"]) == ("燈塔的一天", "海邊的人", "2022-07-05"), clip
    has(clip["markdown"], "## 1 清晨", "## 3 晚上", "```bash\nmake clean\nmake lamp\n```", "原文链接", r"\$5 到 \$8")
    lacks(clip["markdown"], "廣告", "推薦閱讀", "版权声明", "loading.gif", "登入", "公司資訊")
    assert clip["images"] == ["http://pics.example.com/guarded/lamp.png"], clip["images"]
    until(window, "document.querySelector('#pictures').textContent === '1 張圖都下載得到'")
    assert window.evaluate("document.querySelector('#preview img').naturalWidth") == 60
    sent = [row for row in asked if row[1] == "/guarded/lamp.png"]
    assert sent and all(row[2] is None and row[3] is None for row in sent), sent
    window.screenshot(path=OUT / "lazy.png")


def bold(browser):
    window = browser.open("bread.example.com", "bold")
    clip = browser.clip()
    text = clip["markdown"]
    assert (clip["title"], clip["published"]) == ("How bread rises", "2020-02-09"), clip
    has(text, "**The first rise**", "**The second rise**", "*A loaf, cut open*", "| Step | Hours |", "![A loaf](http://bread.example.com/pics/loaf.png)")
    lacks(text, "****", "javascript:", "Cheat Sheet", "none.avif", "### How bread rises")
    until(window, "document.querySelector('#pictures').textContent === '2 張圖，有 1 張下載不到'")
    # The page asks for it itself, as its own picture; the extension must not.
    assert not [row for row in asked if row[0].startswith("192.168.") and not row[2]], "asked an address inside the network"
    shown = window.inner_text("#preview")
    has(shown, "<script>alert(2)</script>", "圖片下載不到：http://192.168.1.1/router.png")
    lacks(shown, "**")
    assert not window.query_selector("#preview script")
    box = window.evaluate("[document.documentElement.scrollWidth, document.body.getBoundingClientRect().height]")
    assert box[0] <= 440 and box[1] <= 600, box
    window.screenshot(path=OUT / "bold.png")


def numbers(browser):
    browser.open("sheep.example.com", "numbers")
    text = browser.clip()["markdown"]
    has(text, "```asm\nmov x8, #64\n    svc #0\n```", "```python\nfor sheep in flock:\n    count += 1\n```",
        "```cpp\nint sheep = 0;\nsheep += 42;\n```", "```\n10\n20\n```")
    has(text, "![Sheep](http://sheep.example.com/pics/large.png)")
    lacks(text, "Subscribe", "small.png")


def selection(browser):
    window = browser.open("bread.example.com", "bold", "getSelection().selectAllChildren(document.querySelectorAll('article p')[1])")
    window.click("#selection")
    until(window, "document.querySelector('#selection').ariaPressed === 'true' && document.querySelector('#pictures').textContent === '沒有圖片'")
    has(window.inner_text("#preview"), "The first rise", "Leave the dough")
    lacks(window.inner_text("#preview"), "The second rise")


# The colour of one point of a picture in the window, drawn 100 dots wide for each 100 of the page.
DOT = """async ([index, x, y]) => {
    const image = document.querySelectorAll('#preview img')[index]
    await image.decode()
    const canvas = new OffscreenCanvas(image.naturalWidth, image.naturalHeight), pen = canvas.getContext('2d')
    pen.drawImage(image, 0, 0)
    return [...pen.getImageData(x, y, 1, 1).data].slice(0, 3)
}"""
RED, BLUE, PAPER = [200, 30, 40], [30, 60, 200], [250, 245, 230]


def framed(browser):
    """The article is two pages inside the page, with a drawing, its legend, and titles made with styles alone."""
    window = browser.open("bread.example.com", "framed")
    until(window, "document.querySelector('#pictures').textContent === '2 張圖都下載得到'")
    assert window.input_value("#title") == "The harbour at night", window.input_value("#title")
    shown = window.inner_text("#preview")
    has(shown, "Ships read the shore", "Oil for a week", "A dry match", "painted again")
    lacks(shown, "Share", "Left wall")
    titles = window.evaluate("[...document.querySelectorAll('#preview h2, #preview h3')].map(one => one.nodeName + ' ' + one.textContent)")
    assert titles == ["H2 The entrance", "H2 What the keepers say", "H3 A lamp goes out", "H3 Fog comes in"], titles
    names = window.evaluate("[...document.querySelectorAll('#preview img')].map(one => one.alt)")
    assert names == ["Both walls from above", "圖例：Left wall；Right wall"], names
    dots = [window.evaluate(DOT, at) for at in ([0, 50, 50], [0, 350, 50], [0, 120, 20])]
    assert dots == [RED, BLUE, PAPER], dots
    row = [window.evaluate(DOT, [1, x, y]) for x in range(0, 160, 2) for y in (14, 18, 22)]
    assert RED in row and BLUE in row and row[0] == PAPER, row
    window.screenshot(path=OUT / "framed.png")
    window.evaluate("document.querySelector('#preview img').scrollIntoView()")
    window.screenshot(path=OUT / "framed-drawing.png")


def nothing(browser):
    window = browser.open("bread.example.com", "home")
    has(window.inner_text("#message"), "找不到完整的文章")
    assert window.is_disabled("#selection") and window.is_hidden("#actions") and window.is_hidden("#preview")
    window = browser.open("bread.example.com", "bold", "document.body.dataset.before = document.body.innerHTML")
    browser.clip()
    assert browser.page.evaluate("(() => { const was = document.body.dataset.before; return was === document.body.innerHTML })()"), "the page changed"


def moved(browser):
    window = browser.open("bread.example.com", "bold")
    until(window, "!document.querySelector('#save').disabled")
    kept = window.evaluate("chrome.storage.local.get(null)")
    assert kept["site:http://bread.example.com"]["refresh"] == "r" and kept["current"] == "http://bread.example.com", kept
    assert kept["name:http://bread.example.com"] == "麵包店" and kept["category:http://bread.example.com"] == "c1", kept
    assert not {"hub", "name", "category"} & set(kept), kept


def private(browser):
    has_private = browser.context.new_page()
    has_private.goto(f"chrome-extension://{browser.id}/popup.html")
    wrong = has_private.evaluate("""async () => { const {isPrivate} = await import('./pictures.js')
        const inside = ['localhost', '127.0.0.1', '10.1.2.3', '172.16.0.1', '172.31.9.9', '192.168.1.1', '169.254.169.254', '100.64.0.1', '[::1]', '[fd00::1]', '[fe80::1]', '[::ffff:7f00:1]', 'nas', 'nas.local', 'router.lan', '0.0.0.0']
        const outside = ['example.com', '8.8.8.8', '172.32.0.1', '100.128.0.1', '[2606:4700::1111]', 'local.example.com']
        return [...inside.filter(host => !isPrivate(host)), ...outside.filter(isPrivate)] }""")
    assert not wrong, wrong


def not_allowed(browser):
    window = browser.open("bread.example.com", "bold")
    window.wait_for_selector("#permission:not([hidden])")
    has(window.inner_text("#pictures"), "2 張圖，允許後才會下載")
    window.screenshot(path=OUT / "not-allowed.png")
    window = browser.open("bread.example.com", "framed")
    window.wait_for_selector("#permission:not([hidden])")
    has(window.inner_text("#permission"), "內嵌的網頁", "允許讀取內容")
    assert window.is_hidden("#message") and window.is_hidden("#actions")
    window.screenshot(path=OUT / "not-allowed-inside.png")


def main():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    failed = 0
    with sync_playwright() as play, tempfile.TemporaryDirectory() as work:
        for allowed, tests in ((True, [lazy, bold, numbers, selection, framed, nothing, moved, private]), (False, [not_allowed])):
            browser = Browser(play, work, server.server_port, allowed)
            for test in tests:
                asked.clear()
                try:
                    test(browser)
                    print("ok  ", test.__name__)
                except Exception as error:
                    failed += 1
                    print("FAIL", test.__name__, error)
                for page in browser.context.pages[1:]:
                    page.close()  # two tabs with one address would be mixed up
            browser.context.close()
    sys.exit(bool(failed))


main()
