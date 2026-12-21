"""AI tools connected to link books: the page that asks, the card in 個人設定, one connection's settings, who updates a
link, stopping, signing in again, deleting, the limit, the audit log, phone. The test plays the tool's part itself.
Switches link books on (and leaves them on). Its books and connections are deleted at the end."""
import base64
import hashlib
import re
import secrets
from urllib.parse import parse_qs, urlencode, urlsplit

from playwright.sync_api import sync_playwright

from harness import BASE, check, creds, finish, login, out, stamp

CALLBACK = "http://localhost:47123/callback"
MCP = f"{BASE}/api/connect/mcp"


def overflow(pg):
    return pg.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")


def dialog_overflow(pg):
    return pg.evaluate("(d => d.scrollWidth - d.clientWidth)(document.querySelector('.p-dialog'))")


def shot(pg, name, **options):
    pg.wait_for_timeout(400)  # dialogs and toasts slide in
    pg.screenshot(path=str(out / f"connections-{name}.png"), **options)


class Tool:
    """What Claude Code does: opens the browser, takes the code that comes back, and calls the tools."""

    def __init__(self, context):
        self.request = context.request

    def address(self):
        self.verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest()).rstrip(b"=").decode()
        return f"{BASE}/identity/o/authorize?" + urlencode({
            "response_type": "code", "client_id": "claude-code", "redirect_uri": CALLBACK, "scope": "connect", "state": "s1",
            "code_challenge": challenge, "code_challenge_method": "S256", "resource": MCP})

    def finish(self, callback):
        answer = self.request.post(f"{BASE}/identity/o/api/token", form={
            "grant_type": "authorization_code", "client_id": "claude-code", "code": parse_qs(urlsplit(callback).query)["code"][0],
            "redirect_uri": CALLBACK, "code_verifier": self.verifier, "resource": MCP})
        self.token = answer.json()["access_token"]

    def rpc(self, method, params):
        return self.request.post(MCP, headers={"Authorization": f"Bearer {self.token}", "Accept": "application/json, text/event-stream"},
                                 data={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})

    def call(self, name, **arguments):
        return self.rpc("tools/call", {"name": name, "arguments": arguments})


def says(answer, text):
    result = answer.json().get("result", {})
    return not result.get("isError", True) and text in "".join(part["text"] for part in result["content"])


def press(pg, name):
    """Press a button that leads to the tool's own address, where nothing listens here; that address."""
    with pg.expect_request(lambda request: request.url.startswith(CALLBACK)) as sent:
        pg.get_by_role("button", name=name, exact=True).click()
    url = sent.value.url
    pg.wait_for_timeout(300)
    return url


def row(pg, name):
    return pg.locator(f'[data-connection="{name}"]')


def settings(pg):
    pg.goto(f"{BASE}/app/settings/")
    pg.get_by_role("button", name="查看連接指令").wait_for()


def run(b):
    password = creds["admin"][1]
    c, pg, headers = login(b, "admin")
    c.request.put(f"{BASE}/api/admin/linkbooks/", data={"enabled": True}, headers=headers)
    first, second = (c.request.post(f"{BASE}/api/linkbooks/", data={"title": f"{name} {stamp}"}, headers=headers).json()["id"] for name in ("報告", "工具"))
    listed = lambda: c.request.get(f"{BASE}/api/linkbooks/connections/").json()  # noqa: E731
    laptop, desktop = f"筆電 {stamp}", f"桌機 {stamp}"
    try:
        # --- the card, before anything is connected
        pg.goto(f"{BASE}/app/admin/site/")
        pg.locator("#linkbooks").scroll_into_view_if_needed()
        shot(pg, "admin")
        pg.locator("#linkbooks").get_by_role("link", name="AI 工具連線").click()
        pg.get_by_role("button", name="查看連接指令").wait_for()
        check("the site settings lead to it", lambda: pg.evaluate("(r => r.top >= 0 && r.bottom <= innerHeight)(document.querySelector('#connections').getBoundingClientRect())"))
        card = pg.locator("#connections")
        check("nothing yet", lambda: "還沒有連線" in card.inner_text())
        card.get_by_role("button", name="查看連接指令").click()
        d = pg.locator(".p-dialog", has_text="連接 Claude Code")
        check("the command names this site", lambda: f"knowledge-hub {MCP} && claude mcp login knowledge-hub" in d.inner_text())
        shot(pg, "command")
        d.get_by_role("button", name="知道了").click()
        d.wait_for(state="detached")

        # --- the page that asks
        tool, ask = Tool(c), c.new_page()
        ask.goto(tool.address())
        shot(ask, "ask", full_page=True)
        box = lambda title: ask.locator(".pick", has_text=f"{title} {stamp}").locator("input[name=books]")  # noqa: E731
        standard = lambda title: ask.locator(".pick", has_text=f"{title} {stamp}").locator("input[name=default_book]")  # noqa: E731
        check("says when it ends", lambda: re.search(r"90 天（\d{4}/\d+/\d+）", ask.locator("#id_days").inner_text()))
        ask.locator("#id_name").fill(laptop)
        box("報告").check()
        check("the first book ticked is the default", lambda: standard("報告").is_checked())
        box("工具").check()
        ask.locator(".pick", has_text=f"工具 {stamp}").locator(".default").click()
        check("another can be", lambda: standard("工具").is_checked())
        box("工具").uncheck()
        check("only a ticked one", lambda: standard("報告").is_checked())
        ask.locator("#id_password").fill("wrong")
        ask.get_by_role("button", name="允許", exact=True).click()
        ask.locator(".errorlist").wait_for()
        check("a mistake keeps the choices", lambda: ask.locator("#id_name").input_value() == laptop and box("報告").is_checked() and not box("工具").is_checked())
        shot(ask, "ask-mistake", full_page=True)
        check("no connection from that", lambda: listed()["connections"] == [])
        ask.locator("#id_password").fill(password)
        tool.finish(press(ask, "允許"))
        check("a tool may sign in, and sees the ticked book only", lambda: says(tool.call("list_books"), f"報告 {stamp}") and not says(tool.call("list_books"), f"工具 {stamp}"))
        ask.goto(Tool(c).address())
        check("refusing sends it back", "error=access_denied" in press(ask, "不允許"))

        # --- what it registers, and who may update that
        answer = tool.call("register_link", url="https://claude.ai/artifact/MZp7connectionsTestOnly", title="自動登記的", purpose="測試")
        check("a link is registered", lambda: answer.status == 200 and listed()["connections"][0]["links"] == 1, lambda: answer.text()[:300])
        pg.goto(f"{BASE}/app/docs/{first}/")
        check("the book says who updates it", lambda: f"由「{laptop}」更新" in pg.locator(".link").first.inner_text())
        pg.get_by_role("button", name="編輯：自動登記的").last.click()
        d = pg.locator(".p-dialog", has_text="編輯連結")
        check("and the link itself", lambda: laptop in d.locator(".p-select:has(#link-updater)").inner_text())
        d.locator(".p-select:has(#link-updater)").scroll_into_view_if_needed()
        shot(pg, "updater")
        for choice in ("不指定", f"{laptop}（Claude Code）"):
            d.locator(".p-select:has(#link-updater)").click()
            pg.get_by_role("option", name=choice, exact=True).click()
            d.get_by_role("button", name="儲存").click()
            d.wait_for(state="detached")
            check(f"updated by: {choice}", lambda: pg.locator(".link .by").count() == (0 if choice == "不指定" else 1))
            pg.get_by_role("button", name="編輯：自動登記的").last.click()
            d.locator("#link-title").wait_for()
        pg.keyboard.press("Escape")

        # --- its settings
        settings(pg)
        check("on the card", lambda: "1 個連結" in row(pg, laptop).inner_text() and f"報告 {stamp}（預設）" in row(pg, laptop).inner_text())
        row(pg, laptop).get_by_role("button", name="設定").click()
        d = pg.locator(".p-dialog", has_text="的設定")
        d.get_by_label(f"工具 {stamp}", exact=True).check()
        check("more books ask who it is", lambda: d.locator("#identity-password").is_visible() and d.get_by_role("button", name="儲存").is_disabled())
        d.get_by_role("button", name=f"設為預設：工具 {stamp}").click()
        d.locator("#identity-password").fill("wrong")
        d.get_by_role("button", name="儲存").click()
        check("a wrong password is told", lambda: d.locator(".identity .error").is_visible())
        shot(pg, "settings")
        d.locator("#identity-password").fill(password)
        d.get_by_role("button", name="儲存").click()
        d.wait_for(state="detached")
        check("both books, another default", lambda: f"工具 {stamp}（預設）" in row(pg, laptop).inner_text())
        row(pg, laptop).get_by_role("button", name="設定").click()
        d.get_by_label(f"報告 {stamp}", exact=True).uncheck()
        check("says what stays behind", lambda: "有 1 個連結" in d.inner_text())
        check("fewer books need no password", lambda: d.locator("#identity-password").count() == 0 and d.get_by_role("button", name="儲存").is_enabled())
        d.get_by_role("button", name="取消").click()
        d.wait_for(state="detached")

        # --- stopping, and signing in again
        row(pg, laptop).get_by_role("button", name="停用").click()
        d = pg.locator(".p-dialog", has_text="停用「")
        shot(pg, "stop")
        d.get_by_role("button", name="停用", exact=True).click()
        d.wait_for(state="detached")
        check("stopped", lambda: "已登出" in row(pg, laptop).inner_text() and tool.call("list_books").status == 401)
        ask.goto(tool.address())
        ask.get_by_label(laptop).check()
        check("no name to give", lambda: not ask.locator("#id_name").is_visible())
        check("starts from the books it had", lambda: box("報告").is_checked() and standard("工具").is_checked())
        shot(ask, "ask-again", full_page=True)
        ask.locator("#id_password").fill(password)
        tool.finish(press(ask, "允許"))
        settings(pg)
        check("the same connection goes on", lambda: len(listed()["connections"]) == 1 and "1 個連結" in row(pg, laptop).inner_text()
              and row(pg, laptop).get_by_role("button", name="停用").is_visible())

        # --- as many as there may be
        for number in range(2, 11):
            ask.goto(Tool(c).address())
            ask.locator("#id_name").fill(desktop if number == 2 else f"第 {number} 台 {stamp}")
            box("報告").check()
            ask.locator("#id_password").fill(password)
            press(ask, "允許")
        ask.goto(tool.address())
        check("full: says so", lambda: "已經有 10 個連線" in ask.locator("[role=alert]").inner_text())
        check("full: no new one", lambda: ask.get_by_label("新的連線").is_disabled() and ask.get_by_role("button", name="允許", exact=True).is_disabled())
        shot(ask, "ask-full", full_page=True)
        ask.get_by_label(laptop).check()
        check("full: an old one may", lambda: ask.get_by_role("button", name="允許", exact=True).is_enabled())

        # --- phone, dark
        cp, phone, _ = login(b, "admin", w=390, h=844, dark=True)
        phone.goto(f"{BASE}/app/admin/site/")
        phone.locator("#linkbooks a").scroll_into_view_if_needed()
        shot(phone, "phone-admin")
        phone.goto(f"{BASE}/app/settings/#connections")
        row(phone, laptop).wait_for()
        check("phone: fits", lambda: overflow(phone) <= 0, lambda: overflow(phone))
        shot(phone, "phone", full_page=True)
        row(phone, laptop).get_by_role("button", name="設定").click()
        phone.locator("#connection-name").wait_for()
        check("phone: settings fit", lambda: dialog_overflow(phone) <= 0)
        shot(phone, "phone-settings")
        phone.keyboard.press("Escape")
        phone.locator(".p-dialog").wait_for(state="detached")
        phone.get_by_role("button", name="查看連接指令").click()
        phone.locator(".p-dialog .code").first.wait_for()
        check("phone: the command fits", lambda: dialog_overflow(phone) <= 0)
        shot(phone, "phone-command")
        phone.goto(tool.address())
        check("phone: the page that asks fits", lambda: overflow(phone) <= 0, lambda: overflow(phone))
        shot(phone, "phone-ask", full_page=True)
        cp.close()

        # --- deleting, and what the log says
        settings(pg)
        row(pg, laptop).get_by_role("button", name="設定").click()
        pg.locator(".p-dialog").get_by_role("button", name="刪除這個連線").click()
        d = pg.locator(".p-dialog", has_text="刪除「")
        shot(pg, "delete")
        d.get_by_role("button", name="刪除這個連線").click()
        d.wait_for(state="detached")
        check("deleted", lambda: row(pg, laptop).count() == 0 and tool.call("list_books").status == 401)
        pg.goto(f"{BASE}/app/docs/{first}/")
        pg.locator("a.title").first.wait_for()
        check("its link stays, given to nobody", lambda: "自動登記的" in pg.locator(".link").first.inner_text() and pg.locator(".link .by").count() == 0)
        pg.goto(f"{BASE}/app/admin/audit/")
        check("the log names it", lambda: f"連線「{laptop}」" in pg.locator("main").inner_text())
        shot(pg, "audit")

        # --- an editor
        ce, editor, _ = login(b, "editor")
        editor.goto(f"{BASE}/app/settings/")
        editor.locator("#security-title").wait_for()
        editor.wait_for_timeout(500)
        check("editor: no card", lambda: editor.locator("#connections").count() == 0)
        ce.close()
    finally:
        for connection in listed()["connections"]:
            c.request.delete(f"{BASE}/api/linkbooks/connections/{connection['id']}/", headers=headers)
        for book, name in ((first, "報告"), (second, "工具")):
            c.request.delete(f"{BASE}/api/documents/{book}/", headers=headers)
            gone = c.request.post(f"{BASE}/api/trash/{book}/delete/", data={"title": f"{name} {stamp}", "confirm": True}, headers=headers)
            check("cleaned up", gone.status in (202, 204), gone.status)


with sync_playwright() as p:
    browser = p.chromium.launch()
    try:
        run(browser)
    finally:
        browser.close()
finish(expected=["403", "ERR_CONNECTION_REFUSED"])
