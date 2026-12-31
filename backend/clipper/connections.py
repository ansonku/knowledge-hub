"""Browsers connected to the web clipper: like linkbooks.connections, whose tokens and states these share, but without
books and with a scope of their own. A token of one kind means nothing to the other."""
from datetime import timedelta

from django.db import transaction
from django.http import Http404
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from linkbooks import connections as shared
from linkbooks.services import clean
from users.lifecycle import audit
from users.models import User

from .models import ClipConnection

SCOPE = "clip"
CLIENT = "chrome-clipper"
TOOLS = {CLIENT: "Chrome"}
MAX = 10
FULL = f"已經有 {MAX} 個連線，不能再加新的。請先到個人設定刪除不用的連線。"


def tool_name(client):
    return TOOLS.get(client, client)


def of(user):
    return ClipConnection.objects.filter(user=user)


def live(token):
    """The connection this token belongs to, or None when it was stopped, ran out or signed in again since."""
    if token is None or not token.get_grant_id() or not token.user_id or not token.user.is_active or SCOPE not in token.get_scopes():
        return None
    return ClipConnection.objects.select_related("user").filter(
        grant_id=token.get_grant_id(), user_id=token.user_id, client=token.client_id, client__in=TOOLS, expires_at__gt=timezone.now()).first()


def note_use(connection):
    now = timezone.now()
    if connection.last_used_at is None or connection.last_used_at < now - shared.NOTE_USE_EVERY:
        ClipConnection.objects.filter(pk=connection.pk).update(last_used_at=now)


def room(user):
    return of(user).count() < MAX


def named(user, client, value):
    name = clean(value)
    if not name:
        raise ValidationError({"name": "請輸入連線名稱。"})
    if of(user).filter(client=client, name__iexact=name).exists():
        raise ValidationError({"name": "已經有同名的連線。要重新登入，請選原來那一個；要另外新增，請換一個名稱。"})
    return name


def check_allowed(user, client, *, connection_id, name):
    """What `allow` would refuse, for a form to say before anybody types a code."""
    if connection_id:
        if not of(user).filter(client=client, pk=connection_id).exists():
            raise ValidationError({"connection": "找不到這個連線，請重新選擇。"})
        return
    if not room(user):
        raise ValidationError({"connection": FULL})
    named(user, client, name)


def locked(user, connection_id):
    row = of(user).select_for_update().filter(pk=connection_id).first()
    if row is None:
        raise Http404
    return row


@transaction.atomic
def allow(user, client, *, connection_id, name, days):
    """A new connection, or signing an old one in again. `bind` gives it the grant once there is one."""
    User.objects.select_for_update(no_key=True).get(pk=user.pk)  # two at once must not make an eleventh
    check_allowed(user, client, connection_id=connection_id, name=name)
    if connection_id:
        row = locked(user, connection_id)
        shared.tokens_of(row).delete()
        row.grant_id = ""
    else:
        row = ClipConnection(user=user, client=client, name=named(user, client, name))
    row.expires_at = timezone.now() + timedelta(days=days)
    row.save()
    audit("clip_connection_signed_in" if connection_id else "clip_connection_added", user, actor=user, clip_connection=row.name)
    return row


bind = shared.bind


def sign_out(*connections):
    shared.tokens_of(*connections).delete()
    ClipConnection.objects.filter(pk__in=[row.pk for row in connections]).update(grant_id="")


@transaction.atomic
def stop(user, connection_id):
    row = locked(user, connection_id)
    sign_out(row)
    audit("clip_connection_stopped", user, actor=user, clip_connection=row.name)


@transaction.atomic
def remove(user, connection_id):
    """The articles stay."""
    row = locked(user, connection_id)
    sign_out(row)
    audit("clip_connection_removed", user, actor=user, clip_connection=row.name)
    row.delete()


def stop_for_former_admin(sender, instance, raw=False, **kwargs):
    """As for link books: being an admin again later does not bring a connection back."""
    if raw or (instance.is_active and instance.role == User.Role.ADMIN):
        return
    if rows := list(of(instance).exclude(grant_id="")):
        sign_out(*rows)
