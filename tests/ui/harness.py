"""What every UI test shares: the site's address, signing in, checks that wait, and the result.

A test is an ordinary script: `python <test>.py <credentials file> <output folder>`. The credentials file has one
"<role> <email> <password>" per line for admin, editor and viewer. UI_BASE overrides the address of the site.
run.sh starts a throwaway site and runs the tests against it; see README.md."""
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

BASE = os.environ.get("UI_BASE", "http://127.0.0.1:18096")
if len(sys.argv) != 3:
    sys.exit(f"usage: python {Path(sys.argv[0]).name} <credentials file> <output folder>")
creds = {line.split()[0]: line.split()[1:] for line in Path(sys.argv[1]).read_text().splitlines() if line.strip()}
out = Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
stamp = int(time.time())  # in every title a test creates, so runs do not meet each other's documents
results = []
errors = []  # console errors of the pages opened by login() and visit()
pages = []
WAIT = 8


def check(name, ok, detail=""):
    """Record one check. Give a function for anything on a page or the server: it is asked again until it is true
    or WAIT seconds have passed, so a slow machine does not fail the test."""
    problem = ""
    if callable(ok):
        question, deadline = ok, time.monotonic() + WAIT
        while True:
            try:
                ok, problem = question(), ""
            except Exception as error:  # e.g. an element that is not there yet
                ok, problem = False, f"{type(error).__name__}: {error}".splitlines()[0]
            if ok or time.monotonic() > deadline:
                break
            pause()
    results.append(bool(ok))
    if ok:
        print(f"PASS {name}", flush=True)
        return
    try:
        detail = detail() if callable(detail) else detail
    except Exception as error:
        detail = f"no detail: {type(error).__name__}"
    print(f"FAIL {name} ({problem or detail})", flush=True)
    screenshots(f"fail-{len(results)}")


def pause():
    """Wait through a page where possible: Playwright handles its events (dialogs, responses) only then."""
    for page in reversed(pages):
        if not page.is_closed():
            page.wait_for_timeout(100)
            return
    time.sleep(0.1)


def screenshots(name):
    for index, page in enumerate(page for page in pages if not page.is_closed()):
        try:
            page.screenshot(path=str(out / f"{Path(sys.argv[0]).stem}-{name}-{index}.png"), timeout=5000)
        except Exception as error:
            print(f"  no screenshot: {type(error).__name__}")


def watch(page, who, ignore=()):
    """Record this page's console errors, except those containing one of `ignore`, and screenshot it on failures."""
    pages.append(page)
    page.on("console", lambda message: message.type == "error"
            and not any(text in message.text for text in ignore) and errors.append(f"{who}: {message.text} {message.location.get('url', '')}"))
    page.on("pageerror", lambda error: errors.append(f"{who}: {error}"))
    return page


def visit(browser, w=1280, h=900, **options):
    """Someone who is not signed in: (context, page)."""
    context = browser.new_context(viewport={"width": w, "height": h}, **options)
    return context, watch(context.new_page(), "visitor")


def login(browser, who, w=1440, h=900, dark=False, ignore=(), init=None, **options):
    """Sign in and return (context, page, headers for writing requests)."""
    context = browser.new_context(
        viewport={"width": w, "height": h}, color_scheme="dark" if dark else "light", **options)
    if init:
        context.add_init_script(init)
    page = watch(context.new_page(), who, ignore)
    email, password = creds[who]
    page.goto(f"{BASE}/accounts/login/?next=/app/")
    page.fill("input[name=login]", email)
    page.fill("input[name=password]", password)
    page.click("button.login-action")
    # Not a glob: "**/app/" also matches the login page's own address, ?next=/app/.
    page.wait_for_url(lambda url: urlsplit(url).path == "/app/")
    token = next(cookie["value"] for cookie in context.cookies() if cookie["name"] == "csrftoken")
    return context, page, {"X-CSRFToken": token, "Referer": f"{BASE}/app/"}


def finish(expected=()):
    """The last line of a test. `expected`: texts of console errors that are part of what it does."""
    unexpected = [error for error in dict.fromkeys(errors) if not any(text in error for text in expected)]
    check("no console errors", not unexpected, "; ".join(unexpected)[:600])
    print(f"{sum(results)}/{len(results)} passed")
    sys.exit(0 if all(results) else 1)
