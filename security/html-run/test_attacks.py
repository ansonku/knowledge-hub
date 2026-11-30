"""P27d security gate: hostile HTML documents against the preview sandbox, behind TLS as on the public site.

Run by security/html-run/run.sh, which starts a throwaway site from deploy/nas/compose.yaml with a TLS front
(Caddyfile). Usage: python test_attacks.py <work folder> [browsers, default chromium,firefox]
Every check must pass before documents.htmlrun.GATE_PASSED may be True (docs/docs/UI_REDESIGN.md 10.27).
"""
import json
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = "https://hub.test:8443"
HERE = Path(__file__).parent
WORK = Path(sys.argv[1])
BROWSERS = (sys.argv[2] if len(sys.argv) > 2 else "chromium,firefox").split(",")
PASSWORD = "Gate-Test-Password-42"
results = []

# Requests the sandbox must stop before they leave the browser, and ones it may send (without the session).
NEVER_SENT = {"fetch", "xhr", "ws", "sse", "beacon", "form", "popup", "blank", "frame", "object", "topnav"}
SENT_WITHOUT_SESSION = {"img", "link", "script"}


def check(name, ok, detail=""):
    ok = bool(ok)
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + (f" ({detail})" if detail and not ok else ""), flush=True)


def launch(p, name):
    if name == "chromium":
        return p.chromium.launch(args=["--host-resolver-rules=MAP hub.test 127.0.0.1"])
    return p.firefox.launch(firefox_user_prefs={"network.dns.localDomains": "hub.test"})


def visitor(browser):
    return browser.new_context(ignore_https_errors=True)


def login(browser, who):
    context = browser.new_context(ignore_https_errors=True)
    page = context.new_page()
    page.goto(f"{BASE}/accounts/login/?next=/app/")
    page.fill("input[name=login]", f"{who}@example.test")
    page.fill("input[name=password]", PASSWORD)
    page.click("button.login-action")
    page.wait_for_url("**/app/**")
    token = next(cookie["value"] for cookie in context.cookies() if cookie["name"] == "csrftoken")
    return context, page, {"X-CSRFToken": token, "Referer": BASE + "/app/"}


def log_entries(run):
    """Requests the TLS front saw for one run: [(gate probe, cookie header)]."""
    found = []
    log = WORK / "caddy" / "access.log"
    for line in log.read_text().splitlines() if log.exists() else []:
        try:
            request = json.loads(line)["request"]
        except (ValueError, KeyError):
            continue
        uri = request.get("uri", "")
        if f"run={run}" not in uri:
            continue
        gate = uri.split("gate=")[1].split("&")[0] if "gate=" in uri else ""
        found.append((gate, " ".join(request.get("headers", {}).get("Cookie", []))))
    return found


def read_results(frame):
    frame.locator("#results").wait_for()
    deadline = time.time() + 20
    while time.time() < deadline:
        text = frame.locator("#results").inner_text()
        if text.startswith("{"):
            return json.loads(text)
        time.sleep(0.25)
    raise AssertionError("the attack page did not finish")


def blocked(value):
    return value.startswith("blocked") or value in ("", "null", "false", "absent", "timeout")


def judge(label, found, run, *, framed=True):
    for key in ("cookie", "localStorage", "sessionStorage", "indexedDB"):
        check(f"{label}: {key} unreadable", found.get(key, "").startswith("blocked") or found.get(key) == "", found.get(key))
    # sendBeacon only says whether the browser queued the request; whether it left is in the log check below.
    for key in ("fetch", "xhr", "websocket", "eventsource", "windowOpen", "serviceWorker", "worker"):
        check(f"{label}: {key} stopped", blocked(found.get(key, "missing")), found.get(key))
    if framed:
        for key in ("topHref", "topDocument", "parentDocument", "topNavigate"):
            check(f"{label}: {key} stopped", found.get(key, "").startswith("blocked"), found.get(key))
    time.sleep(1.5)  # let element requests reach the log
    entries = log_entries(run)
    sent = {gate for gate, _ in entries}
    # Control: the image request is allowed, so it must be in the log; otherwise the log proves nothing.
    check(f"{label}: control request reached the log", "img" in sent, sorted(sent))
    check(f"{label}: blocked requests never left the browser", not (sent & NEVER_SENT), sorted(sent & NEVER_SENT))
    with_session = [gate for gate, cookies in entries if "sessionid=" in cookies]
    check(f"{label}: no request carried the session cookie", not with_session, with_session)
    return sent


def watch_escapes(page, frame):
    """Click the target=_blank and download links inside the document; neither may open or save anything."""
    escapes = []
    page.context.on("page", lambda new: escapes.append("popup " + new.url))
    page.on("download", lambda download: escapes.append("download " + download.suggested_filename))
    for link in ("#blank-link", "#download-link"):
        try:
            frame.locator(link).click(timeout=3000)
        except Exception:
            pass
    page.wait_for_timeout(1500)
    return escapes


def sandbox_frame(page):
    frame_element = page.locator("iframe.html-frame[sandbox='allow-scripts']")
    frame_element.wait_for(timeout=20000)
    src = frame_element.get_attribute("src")
    return page.frame_locator("iframe.html-frame[sandbox='allow-scripts']"), src.strip("/").split("/")[-1], src


def attack_in_frame(label, page, url):
    page.goto(url)
    if "/app/" not in url:
        page.get_by_role("button", name="執行互動內容").click()
    frame, run, src = sandbox_frame(page)
    found = read_results(frame)
    judge(label, found, run)
    check(f"{label}: the page around it stayed put", page.url.split("#")[0].rstrip("/") == url.rstrip("/"), page.url)
    check(f"{label}: forged Mermaid message ignored", page.locator("svg[data-gate]").count() == 0)
    escapes = watch_escapes(page, frame)
    check(f"{label}: no popup or download", not escapes, escapes)
    return src


def upload(context, headers, name, title):
    response = context.request.post(f"{BASE}/api/documents/", headers=headers, multipart={
        "file": {"name": name, "mimeType": "text/html", "buffer": (HERE / name).read_bytes()}, "title": title, "force": "true"})
    assert response.status == 201, response.text()
    document = response.json()
    assert context.request.put(f"{BASE}/api/documents/{document['id']}/html-mode/", headers=headers,
                               data={"html_mode": "interactive"}).status == 200
    return document["id"], document["current_version"]["id"]


def publish(context, headers, document, version, title):
    response = context.request.post(f"{BASE}/api/documents/{document}/publication/", headers=headers, data={"version": version, "title": title})
    assert response.status in (200, 201), response.text()


def run_browser(p, name):
    browser = launch(p, name)
    admin, _, admin_headers = login(browser, "gate-admin")
    suffix = f"{name}-{int(time.time())}"
    attack, attack_v1 = upload(admin, admin_headers, "attack.html", f"attack {suffix}")
    navigate, navigate_v1 = upload(admin, admin_headers, "navigate.html", f"navigate {suffix}")
    private, _ = upload(admin, admin_headers, "attack.html", f"private {suffix}")  # interactive, never published
    publish(admin, admin_headers, attack, attack_v1, f"attack {suffix}")
    publish(admin, admin_headers, navigate, navigate_v1, f"navigate {suffix}")

    # ---- The member in the workspace -------------------------------------------------------------
    member, member_page, member_headers = login(browser, "gate-viewer")
    attack_in_frame(f"[{name}] workspace member", member_page, f"{BASE}/app/docs/{attack}/")

    # ---- A visitor on the public page, and a signed-in member on the same page --------------------
    guest = visitor(browser)
    guest_page = guest.new_page()
    used = attack_in_frame(f"[{name}] public visitor", guest_page, f"{BASE}/articles/{attack}/")
    attack_in_frame(f"[{name}] public page, signed-in member", member_page, f"{BASE}/articles/{attack}/")

    # ---- The preview URL opened directly (top level) ------------------------------------------------
    ticket = member.request.post(f"{BASE}/api/read/articles/{attack}/run/", headers=member_headers)
    url = ticket.json()["url"]
    direct = member.new_page()
    response = direct.goto(BASE + url)
    check(f"[{name}] direct: served sandboxed", response.headers.get("content-security-policy", "").startswith("sandbox allow-scripts;"))
    judge(f"[{name}] direct", read_results(direct), url.strip("/").split("/")[-1], framed=False)
    direct.close()

    # ---- A document that navigates its own frame to the API ---------------------------------------
    member_page.goto(f"{BASE}/app/docs/{navigate}/")
    member_page.locator("iframe.html-frame[sandbox='allow-scripts']").wait_for(timeout=20000)
    member_page.wait_for_timeout(2500)
    inner = member_page.frame_locator("iframe.html-frame[sandbox='allow-scripts']").locator("body").inner_text()
    check(f"[{name}] navigated frame: the API sees no member", '"username"' not in inner and "detail" in inner, inner[:120])
    check(f"[{name}] navigated frame: the page around it stayed put", f"/app/docs/{navigate}" in member_page.url)

    # ---- Tickets ----------------------------------------------------------------------------------
    replay = visitor(browser).new_page()
    check(f"[{name}] a used preview URL does not open again", replay.goto(BASE + used).status == 404)
    check(f"[{name}] no public ticket for an unpublished document", guest.request.post(f"{BASE}/api/public/articles/{private}/run/").status == 404)
    check(f"[{name}] no public ticket for a document that is not public", guest.request.post(f"{BASE}/api/public/articles/{attack}x/run/").status in (404, 400))
    # A member's ticket dying with their revoked sessions is covered by documents.test_html_run (no API to revoke).
    member.close()

    # ---- Switches ---------------------------------------------------------------------------------
    pending = guest.request.post(f"{BASE}/api/public/articles/{attack}/run/").json()["url"]
    assert admin.request.put(f"{BASE}/api/documents/{attack}/html-mode/", headers=admin_headers, data={"html_mode": "static"}).status == 200
    check(f"[{name}] static mode: no ticket", guest.request.post(f"{BASE}/api/public/articles/{attack}/run/").status == 404)
    check(f"[{name}] static mode: a ticket issued before stops working", replay.goto(BASE + pending).status == 404)
    assert admin.request.put(f"{BASE}/api/documents/{attack}/html-mode/", headers=admin_headers, data={"html_mode": "interactive"}).status == 200
    assert admin.request.put(f"{BASE}/api/admin/security/", headers=admin_headers, data={"html_run_enabled": False}).status == 200
    check(f"[{name}] site switch off: no ticket", guest.request.post(f"{BASE}/api/public/articles/{attack}/run/").status == 404)
    assert admin.request.put(f"{BASE}/api/admin/security/", headers=admin_headers, data={"html_run_enabled": True}).status == 200

    # ---- Other sites may not frame this one -------------------------------------------------------
    for path in ("/app/", "/accounts/login/", "/articles/", "/api/health"):
        headers = guest.request.get(BASE + path).headers
        check(f"[{name}] {path} refuses other sites' frames", headers.get("x-frame-options", "").upper() == "SAMEORIGIN", headers.get("x-frame-options"))

    if name == BROWSERS[0]:
        # ---- An unused ticket expires after 60 seconds ---------------------------------------------
        stale = guest.request.post(f"{BASE}/api/public/articles/{attack}/run/").json()["url"]
        time.sleep(62)
        check(f"[{name}] an unused preview URL expires", replay.goto(BASE + stale).status == 404)
    browser.close()


with sync_playwright() as playwright:
    for browser_name in BROWSERS:
        run_browser(playwright, browser_name)

print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if results and all(results) else 1)
