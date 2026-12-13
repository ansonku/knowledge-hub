"""C1: queue messages for the linked admins (docs/docs/MESSAGING_PLAN.md, 通知事件與開關, Outbox).

Writing a row is all the web app does; the messenger service sends it. A message queued inside a transaction
that rolls back is never sent."""
from datetime import timedelta
from html import escape

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from users.lifecycle import audit
from users.models import User

from .events import EVENTS, PERSONAL, SERVICE
from .models import AlertState, NotificationSettings, Outbox, TelegramLink

RECOVERED = "已恢復："


def enabled(key):
    event = EVENTS[key]
    return bool(NotificationSettings.current().events.get(key, event.default))


@transaction.atomic
def switch(actor, events, include_own=None):
    """Turn events on or off, from the notifications page or another page that shows one of the switches."""
    row = NotificationSettings.objects.select_for_update().get_or_create(pk=1)[0]
    before = {key: bool(row.events.get(key, event.default)) for key, event in EVENTS.items()}
    row.events = {**row.events, **events}
    if include_own is not None:
        row.include_own = include_own
    row.updated_at, row.updated_by = timezone.now(), actor
    row.save()
    after = {key: bool(row.events.get(key, event.default)) for key, event in EVENTS.items()}
    changed = {key: after[key] for key in EVENTS if before[key] != after[key]}
    audit("notifications_updated", actor, actor, changed=changed, include_own=row.include_own)


def absolute(url):
    if not url:
        return ""
    if url.startswith("/"):
        return f"{settings.PUBLIC_ORIGIN}{url}"
    if url.startswith(f"{settings.PUBLIC_ORIGIN}/"):
        return url
    raise ValueError(f"Only links to this site go into messages: {url}")


def render(title, body="", url="", link_text="開啟 Knowledge Hub"):
    """Telegram HTML: the title in bold, the body as text, the link on its own line. Everything is escaped."""
    parts = [f"<b>{escape(title)}</b>"]
    if body:
        parts.append(escape(body))
    if url:
        parts.append(f'<a href="{escape(absolute(url), quote=True)}">{escape(link_text)}</a>')
    return "\n".join(parts)


def admin_links():
    """Links of accounts that may still receive messages: active admins."""
    return TelegramLink.objects.select_related("user").filter(user__is_active=True, user__role=User.Role.ADMIN)


def queue(link_or_chat, event, title, body="", url="", link_text="開啟 Knowledge Hub", user=None, markup=None,
          summary=""):
    chat_id = link_or_chat.chat_id if isinstance(link_or_chat, TelegramLink) else link_or_chat
    if isinstance(link_or_chat, TelegramLink):
        user = link_or_chat.user
    return Outbox.objects.create(
        user=user, chat_id=chat_id, event=event, summary=(summary or f"{title}{'：' + body if body else ''}")[:200],
        text=render(title, body, url, link_text), next_attempt_at=timezone.now(), markup=markup,
    )


def notify(key, title, body="", url="", actor=None, link_text="開啟 Knowledge Hub", markup=None, summary=""):
    """Queue an event for every linked admin, if its switch is on. Returns how many were queued."""
    event = EVENTS[key]
    if not enabled(key):
        return 0
    links = admin_links()
    if event.category in PERSONAL and actor is not None and not NotificationSettings.current().include_own:
        links = links.exclude(user=actor)
    return len([queue(link, key, title, body, url, link_text, markup=markup, summary=summary) for link in links])


def send_test(user):
    link = TelegramLink.objects.select_related("user").filter(user=user).first()
    if link is None:
        return None
    return queue(link, "test", "測試通知", "從管理中心送出。看到這則表示通知設定正常。")


@transaction.atomic
def raise_alert(alert, key, title, body="", url=""):
    """A condition started (`alert` names it, `key` is its event). Sent once until resolve_alert()."""
    state, _ = AlertState.objects.select_for_update().get_or_create(key=alert)
    if state.active:
        return 0
    state.active, state.since, state.notified_at = True, timezone.now(), timezone.now()
    state.save()
    return notify(key, title, body, url)


@transaction.atomic
def resolve_alert(alert, key, title, body="", url=""):
    state = AlertState.objects.select_for_update().filter(key=alert, active=True).first()
    if state is None:
        return 0
    state.active, state.notified_at = False, timezone.now()
    state.save()
    return notify(key, f"{RECOVERED}{title}", body, url)


@transaction.atomic
def notify_at_most(alert, every, key, title, body="", url="", actor=None):
    """For repeated events (login failures): at most one message per `every` for the same `alert`."""
    state, _ = AlertState.objects.select_for_update().get_or_create(key=alert)
    now = timezone.now()
    if state.notified_at and now - state.notified_at < every:
        return 0
    state.notified_at = now
    state.save()
    return notify(key, title, body, url, actor)


def prune(now=None, keep=timedelta(days=30)):
    return Outbox.objects.filter(created_at__lt=(now or timezone.now()) - keep).delete()[0]


assert SERVICE.isdisjoint(EVENTS)
