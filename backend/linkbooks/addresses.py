"""Which addresses a book takes, and when two of them are the same page. Nothing here ever connects to one."""
import re
import uuid
from hashlib import sha256
from urllib.parse import urlsplit

MAX_LENGTH = 2000
DEFAULT_PORTS = {"http": 80, "https": 443}
UNSAFE = re.compile(r"[\s\x00-\x1f\x7f\\<>\"]")

CLAUDE_HOSTS = {"claude.ai", "www.claude.ai"}
CLAUDE_PATH = re.compile(r"/(?:code/)?artifact/([^/]+)/?")
BASE58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


class BadAddress(ValueError):
    """The message is for the person who typed it."""


def parts_of(url):
    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018 -- reading it is what checks it
    except ValueError:
        raise BadAddress("這不是正確的網址。") from None
    return parts


def checked(value):
    """The address without spaces around it, or BadAddress. Single names (http://wiki/) are fine: many are internal."""
    url = value.strip()
    if not url:
        raise BadAddress("請輸入網址。")
    if len(url) > MAX_LENGTH:
        raise BadAddress(f"網址最長 {MAX_LENGTH} 個字。")
    if UNSAFE.search(url):
        raise BadAddress("網址裡不能有空白或特殊符號。")
    parts = parts_of(url)
    if parts.scheme.lower() not in DEFAULT_PORTS:
        raise BadAddress("只能使用 http 或 https 開頭的網址。")
    if not parts.hostname:
        raise BadAddress("這不是正確的網址。")
    if "@" in parts.netloc:
        raise BadAddress("網址裡不能有帳號或密碼。")
    return url


def claude_document(parts):
    """claude.ai names one document in two ways: its UUID, or the same number written in Base58."""
    if parts.hostname not in CLAUDE_HOSTS or not (found := CLAUDE_PATH.fullmatch(parts.path)):
        return None
    name = found[1]
    try:
        return uuid.UUID(name)
    except ValueError:
        pass
    if not 16 <= len(name) <= 22 or any(letter not in BASE58 for letter in name):
        return None
    number = 0
    for letter in name:
        number = number * 58 + BASE58.index(letter)
    return uuid.UUID(int=number) if number < 1 << 128 else None


def key_of(url):
    """The same for two addresses of one page. The query stays, as many sites tell pages apart by it, and so does a
    fragment that is a route of the page's own (#/…, #!…)."""
    parts = parts_of(url)
    if document := claude_document(parts):
        plain = f"claude:{document}"
    else:
        port = "" if parts.port in (None, DEFAULT_PORTS[parts.scheme.lower()]) else f":{parts.port}"
        plain = f"{parts.hostname}{port}{parts.path.rstrip('/')}"
        if parts.query:
            plain += f"?{parts.query}"
        if parts.fragment.startswith(("/", "!")):
            plain += f"#{parts.fragment}"
    return sha256(plain.encode("utf-8", "surrogatepass")).hexdigest()
