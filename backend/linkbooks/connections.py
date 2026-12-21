"""AI tools connected to link books (docs/docs/LINK_CONNECT_PLAN.md): one connection is one tool on one computer.

allauth keeps the tokens (only their hashes); every token of one sign-in carries the same grant id, and a connection
holds the grant id in force. So a token works only while its connection says so, whatever its own expiry."""
from datetime import timedelta

from allauth.idp.oidc.models import Token
from django.db import transaction
from django.db.models.functions import Now
from django.http import Http404
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from users.lifecycle import audit
from users.models import User

from . import services
from .models import LinkConnection

# {OAuth client id: name}. A tool joins once it has been tried for real, with a migration that makes its client.
TOOLS = {"claude-code": "Claude Code"}
MAX = 10
DAYS = (30, 90, 365)
DEFAULT_DAYS = 90
NOTE_USE_EVERY = timedelta(minutes=1)
FULL = f"已經有 {MAX} 個連線，不能再加新的。請先到個人設定刪除不用的連線。"


def tool_name(client):
    return TOOLS.get(client, client)


def commands(url):
    """What to run on the computer: the first time, and to sign in again. No secrets in either."""
    login = "claude mcp login knowledge-hub"
    return {"connect": f"claude mcp add --transport http --scope user --client-id claude-code --callback-port 47123 knowledge-hub {url} && {login}",
            "login": login}


def of(user):
    return LinkConnection.objects.filter(user=user).prefetch_related("books")


def tokens_of(*connections):
    return Token.objects.filter(data__grant_id__in=[row.grant_id for row in connections if row.grant_id])


def live(token):
    """The connection this token belongs to, or None when it was stopped, ran out or signed in again since."""
    if token is None or not token.get_grant_id() or not token.user_id or not token.user.is_active:
        return None
    return LinkConnection.objects.filter(
        grant_id=token.get_grant_id(), user_id=token.user_id, client=token.client_id, client__in=TOOLS,
        expires_at__gt=timezone.now()).first()


def signed_in(connections):
    """The ids of those that can still get a token. A restore brings connections back without any."""
    grants = {token.get_grant_id() for token in tokens_of(*connections).filter(type=Token.Type.REFRESH_TOKEN)}
    return {row.pk for row in connections if row.grant_id in grants}


def state_of(connection, signed_in_ids):
    if connection.expires_at <= timezone.now():
        return "expired"
    return "active" if connection.pk in signed_in_ids else "signed_out"


def note_use(connection):
    now = timezone.now()
    if connection.last_used_at is None or connection.last_used_at < now - NOTE_USE_EVERY:
        LinkConnection.objects.filter(pk=connection.pk).update(last_used_at=now)


# ---- Changing ---------------------------------------------------------------------------------------------------
def locked(user, connection_id):
    """The admin's own connection, or 404. Taken before any book (services.locked_books). NO KEY, so that giving a link
    to this connection on the site does not wait for it while holding the book."""
    row = LinkConnection.objects.select_for_update(no_key=True).filter(user=user, pk=connection_id).first()
    if row is None:
        raise Http404
    return row


def named(user, client, value, besides=None):
    name = services.clean(value)
    if not name:
        raise ValidationError({"name": "請輸入連線名稱。"})
    if LinkConnection.objects.filter(user=user, client=client, name__iexact=name).exclude(pk=besides).exists():
        raise ValidationError({"name": "已經有同名的連線。要重新登入，請選原來那一個；要另外新增，請換一個名稱。"})
    return name


def chosen(user, ids, default):
    """The ticked books and the default among them."""
    books = {book.pk: book for book in services.books(user).filter(pk__in=ids)}
    if not books:
        raise ValidationError({"books": "請至少勾選一本連結本。"})
    if set(ids) - set(books):
        raise ValidationError({"books": "有些連結本已經不在了，請重新整理後再選。"})
    if default not in books:
        raise ValidationError({"default_book": "預設的連結本必須是勾選的其中一本。"})
    return books


def room(user):
    return LinkConnection.objects.filter(user=user).count() < MAX


def check_allowed(user, client, *, connection_id, name, books, default_book):
    """What `allow` would refuse, for a form to say before anybody types a code."""
    chosen(user, books, default_book)
    if connection_id:
        if not LinkConnection.objects.filter(user=user, client=client, pk=connection_id).exists():
            raise ValidationError({"connection": "找不到這個連線，請重新選擇。"})
        return
    if not room(user):
        raise ValidationError({"connection": FULL})
    named(user, client, name)


@transaction.atomic
def allow(user, client, *, connection_id, name, books, default_book, days):
    """A new connection, or signing an old one in again. `bind` gives it the grant once there is one."""
    User.objects.select_for_update(no_key=True).get(pk=user.pk)  # two at once must not make an eleventh
    check_allowed(user, client, connection_id=connection_id, name=name, books=books, default_book=default_book)
    if connection_id:
        row = locked(user, connection_id)
        tokens_of(row).delete()
        row.grant_id = ""
    else:
        row = LinkConnection(user=user, client=client, name=named(user, client, name))
    row.default_book_id = default_book
    row.expires_at = timezone.now() + timedelta(days=days)
    row.save()
    row.books.set(books)
    audit("link_connection_signed_in" if connection_id else "link_connection_added", user, actor=user, link_connection=row.name)
    return row


def bind(connection, grant_id):
    connection.grant_id = grant_id
    connection.save(update_fields=["grant_id"])


@transaction.atomic
def change(user, connection_id, data, confirm):
    """`confirm` checks who is asking; only more books need it."""
    row = locked(user, connection_id)
    if "name" in data:
        row.name = named(user, row.client, data["name"], besides=row.pk)
    # A ticked book that lies in the trash, or was opened to nobody, is not on the page: leave it as it is.
    before = set(row.books.values_list("pk", flat=True))
    shown = set(services.books(user).filter(pk__in=before).values_list("pk", flat=True))
    ticked = set(data.get("books", shown))
    if "books" in data or "default_book" in data:
        default = data.get("default_book", row.default_book_id)
        chosen(user, ticked, default)
        if ticked - before:
            confirm()
        row.books.set(ticked | (before - shown))
        row.default_book_id = default
    row.save(update_fields=["name", "default_book"])
    audit("link_connection_changed", user, actor=user, link_connection=row.name)
    return row


def sign_out(*connections):
    tokens_of(*connections).delete()
    LinkConnection.objects.filter(pk__in=[row.pk for row in connections]).update(grant_id="")


@transaction.atomic
def stop(user, connection_id):
    row = locked(user, connection_id)
    sign_out(row)
    audit("link_connection_stopped", user, actor=user, link_connection=row.name)


@transaction.atomic
def remove(user, connection_id):
    """Its links stay, given to nobody."""
    row = locked(user, connection_id)
    sign_out(row)
    audit("link_connection_removed", user, actor=user, link_connection=row.name)
    row.delete()


def stop_for_former_admin(sender, instance, raw=False, **kwargs):
    """Whoever is no longer an active admin, however that came about, has no connections; being one again later does
    not bring them back."""
    if raw or (instance.is_active and instance.role == User.Role.ADMIN):
        return
    if rows := list(LinkConnection.objects.filter(user=instance).exclude(grant_id="")):
        sign_out(*rows)


def forget_expired(user):
    Token.objects.filter(user=user, expires_at__lt=Now()).delete()
