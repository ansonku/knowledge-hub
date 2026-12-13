"""What a comment and a nickname may be (docs/docs/COMMENTS_PLAN.md, 行為).

Comments are plain text; nothing here makes HTML. Texts are compared in a folded form, so full-width letters,
capitals and invisible characters do not get around a rule."""
import hashlib
import re
import unicodedata

from rest_framework.exceptions import ValidationError

from documents.models import SiteSettings
from users.models import User

MAX_TEXT = 500
MAX_NAME = 20
MAX_LINKS = 2
# Direction marks and overrides can make a text read as something else; the others are simply invisible.
REMOVED = dict.fromkeys([
    0x061C, 0x200B, 0x200E, 0x200F, *range(0x202A, 0x202F), 0x2060, *range(0x2066, 0x206A), 0xFEFF,
    # Letters and symbols that show as blank space.
    0x115F, 0x1160, 0x2800, 0x3164, 0xFFA0,
])
# Nobody but the site speaks under these, whatever its members are called.
RESERVED_NAMES = ("管理員", "成員", "站長", "admin", "administrator")
NAME_REFUSED = "這個暱稱不能使用，請換一個。"
WORD_REFUSED = "留言含有不能使用的文字。"

TOP_LEVEL = "com|net|org|info|biz|xyz|top|site|online|shop|store|club|vip|app|dev|io|co|me|cc|tv|link|live|tw|cn|hk|jp|ru"
# The rest of an address: printable ASCII but no comma, so the next address after a comma or a Chinese mark counts too.
TAIL = r"[!-+\--~]"
LINK = re.compile(
    rf"https?://(?:(?!https?://){TAIL})*"
    rf"|(?<![a-z0-9@.-])www\.[a-z0-9-]+{TAIL}*"
    rf"|(?<![a-z0-9@._-])(?:[a-z0-9-]+\.)+(?:{TOP_LEVEL})(?![a-z0-9-])(?:[/?#:]{TAIL}*)?",
)


class Refused(ValidationError):
    """Turned away as likely spam: counted under `reason` (BlockedCount), unlike an ordinary mistake."""

    def __init__(self, detail, reason, status_code=400):
        super().__init__(detail)
        self.reason = reason
        self.status_code = status_code


def fold(text):
    """For comparing only: full-width to half-width, no capitals, nothing invisible."""
    text = unicodedata.normalize("NFKC", text).translate(REMOVED).casefold()
    return "".join(char for char in text if unicodedata.category(char) != "Cf")


def squeeze(text):
    return re.sub(r"\s+", "", fold(text))


def strip_controls(text, keep=""):
    text = text.translate(REMOVED)
    return "".join(char for char in text if char in keep or unicodedata.category(char) not in ("Cc", "Cs"))


def clean_text(value):
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    text = strip_controls(text, keep="\n")
    text = re.sub(r"[^\S\n]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not squeeze(text):
        raise ValidationError({"text": "請先寫留言內容。"})
    if len(text) > MAX_TEXT:
        raise ValidationError({"text": f"留言最多 {MAX_TEXT} 字。"})
    return text


def clean_name(value):
    name = re.sub(r"\s+", " ", strip_controls(re.sub(r"\s", " ", str(value)))).strip()
    if not squeeze(name):
        raise ValidationError({"name": "請先填暱稱。"})
    if len(name) > MAX_NAME:
        raise ValidationError({"name": f"暱稱最多 {MAX_NAME} 個字。"})
    return name


def check_visitor_name(name):
    """A visitor cannot use the name of a member or of the site. The answer never says why: it would tell who is a member."""
    wanted = squeeze(name)
    taken = {squeeze(reserved) for reserved in RESERVED_NAMES}
    taken.add(squeeze(SiteSettings.current().name))
    for names in User.objects.filter(is_active=True).values_list("display_name", "username"):
        taken.update(squeeze(item) for item in names)
    if wanted in taken:
        raise ValidationError({"name": NAME_REFUSED})


def blocked_words(settings):
    return [word for word in (fold(line).strip() for line in settings.blocked_words.splitlines()) if word]


def check_words(settings, text, name):
    words = blocked_words(settings)
    if any(word in fold(text) for word in words):
        raise Refused({"text": WORD_REFUSED}, "words")
    if any(word in fold(name) for word in words):
        raise Refused({"name": NAME_REFUSED}, "words")


def count_links(text):
    # Browsers also take the Chinese full stop for a dot.
    return len(LINK.findall(re.sub(r"(?<=[a-z0-9])[。｡](?=[a-z0-9])", ".", fold(text))))


def text_hash(text):
    return hashlib.sha256(squeeze(text).encode()).hexdigest()
