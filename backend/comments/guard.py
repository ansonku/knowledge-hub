"""Keeping machines and floods out of visitors' comments (docs/docs/COMMENTS_PLAN.md, 防垃圾留言).

Nothing here is stored with a comment. Addresses are only counted, in the cache, under a keyed hash: a plain
hash of an IPv4 address can be undone by trying them all."""
import ipaddress
import secrets
import time
from datetime import timedelta

from django.core import signing
from django.core.cache import cache
from django.db import connection, transaction
from django.db.models import F, Q
from django.utils import timezone
from django.utils.crypto import salted_hmac
from rest_framework.exceptions import ValidationError

from . import rules, services
from .models import BlockedCount, Comment, CommentSettings

TOKEN_SALT = "comments.token"
TOKEN_SECONDS = 2 * 3600
LEAST_SECONDS = 3
TEN_MINUTES, DAY = 600, 86400
# Every try from one address, right or wrong: enough for mistakes, too few to try out names.
ATTEMPTS = 30
MEMBER_PER_MINUTE = 10
# The same words from two people are normal when short (「好漂亮」), not when long.
COPIED_LENGTH = 20
LOCK_KEY = "comments:visitor-submit"
TOO_OFTEN = "留言太頻繁了，請稍後再試。"
FULL = "目前暫停接受新留言，請晚點再來。"
DUPLICATE = "這則留言已經送出過了。"
EXPIRED = "停留太久了，請再送出一次。"


# ---- the token a form is sent with ------------------------------------------------------------------------
def issue_token(document_id):
    return signing.dumps({"d": str(document_id), "n": secrets.token_urlsafe(12), "t": time.time()}, salt=TOKEN_SALT)


def read_token(token, document_id):
    """The token's nonce, once its signature, article and age are right."""
    try:
        data = signing.loads(token, salt=TOKEN_SALT)
    except (signing.BadSignature, ValueError):
        raise rules.Refused({"detail": services.REFUSED}, "token") from None
    age = time.time() - data["t"]
    if data["d"] != str(document_id):
        raise rules.Refused({"detail": services.REFUSED}, "token")
    if age > TOKEN_SECONDS:
        # A page left open: the form gets a new one and sends again.
        raise ValidationError({"detail": EXPIRED, "code": "token_expired"})
    if age < LEAST_SECONDS:
        raise rules.Refused({"detail": services.REFUSED}, "too_fast")
    return data["n"]


# ---- counting ---------------------------------------------------------------------------------------------
def address_key(request):
    """Stands for the client's address (its /64 for IPv6). Nginx overwrites X-Hub-Client-IP with the real one."""
    address = request.META.get("HTTP_X_HUB_CLIENT_IP") or request.META.get("REMOTE_ADDR", "")
    try:
        parsed = ipaddress.ip_address(address)
        if parsed.version == 6:
            parsed = parsed.ipv4_mapped or ipaddress.ip_network((parsed, 64), strict=False).network_address
        address = str(parsed)
    except ValueError:
        pass
    return salted_hmac("comments.address", address, algorithm="sha256").hexdigest()


def recent(key, window, now):
    return [moment for moment in cache.get(key, []) if now - moment < window]


def record(key, window, now):
    cache.set(key, [*recent(key, window, now), now], window)


def within(key, limit, window):
    """Count one more unless the limit is reached."""
    now = time.time()
    if len(recent(key, window, now)) >= limit:
        return False
    record(key, window, now)
    return True


def count_blocked(reason, now=None):
    hour = (now or timezone.now()).replace(minute=0, second=0, microsecond=0)
    BlockedCount.objects.get_or_create(hour=hour, reason=reason)
    BlockedCount.objects.filter(hour=hour, reason=reason).update(count=F("count") + 1)


# ---- sending ----------------------------------------------------------------------------------------------
def is_copy(document_id, text, visitor, now):
    """Sent already in the last day, and not taken back by whoever wrote it."""
    text = rules.clean_text(text)
    same = Comment.objects.filter(
        Q(deleted_at=None) | Q(deleted_by__isnull=False), document_id=document_id, text_hash=rules.text_hash(text),
        visitor__isnull=False, created_at__gt=now - timedelta(days=1),
    )
    if len(rules.squeeze(text)) < COPIED_LENGTH:
        return visitor is not None and same.filter(visitor=visitor).exists()
    return same.exists()


@transaction.atomic
def accept(request, document_id, data, nonce, visitor_token):
    """Returns (comment, the visitor's token). One visitor's comment at a time on the whole site, so the limits are
    exact; when anything is refused, the counts and the used token roll back with the rest."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", [LOCK_KEY])
    settings, now, clock = CommentSettings.current(), timezone.now(), time.time()
    if not cache.add(f"comments:used-token:{nonce}", 1, TOKEN_SECONDS):
        raise rules.Refused({"detail": services.REFUSED}, "token")
    key = f"comments:sent:{address_key(request)}"
    sent = recent(key, DAY, clock)
    if len(sent) >= settings.per_day or len([at for at in sent if clock - at < TEN_MINUTES]) >= settings.per_10_minutes:
        raise rules.Refused({"detail": TOO_OFTEN}, "rate", 429)
    if Comment.objects.filter(status=Comment.Status.PENDING, deleted_at=None).count() >= settings.pending_limit:
        raise rules.Refused({"detail": FULL}, "full", 409)
    visitor = services.find_visitor(visitor_token)
    if is_copy(document_id, data["text"], visitor, now):
        raise rules.Refused({"text": DUPLICATE}, "duplicate")
    if visitor is None:
        visitor, visitor_token = services.new_visitor(now)
    comment = services.add_comment(
        document_id, data["text"], visitor=visitor, name=data["name"], reply_to=data.get("reply_to"), now=now)
    record(key, DAY, clock)
    return comment, visitor_token


def submit(request, document_id, data, visitor_token):
    """A visitor's comment, through every check. What is refused as spam is counted."""
    try:
        if not within(f"comments:tries:{address_key(request)}", ATTEMPTS, TEN_MINUTES):
            raise rules.Refused({"detail": TOO_OFTEN}, "rate", 429)
        if data["subject"]:
            raise rules.Refused({"detail": services.REFUSED}, "hidden_field")
        nonce = read_token(data["token"], document_id)
        return accept(request, document_id, data, nonce, visitor_token)
    except rules.Refused as refused:
        count_blocked(refused.reason)
        raise


def submit_member(user, document_id, data):
    if not within(f"comments:member:{user.pk}", MEMBER_PER_MINUTE, 60):
        raise rules.Refused({"detail": TOO_OFTEN}, "rate", 429)
    return services.add_comment(document_id, data["text"], user=user, reply_to=data.get("reply_to"))
