"""C1: linking an admin's Telegram account (docs/docs/MESSAGING_PLAN.md, 綁定).

The admin asks the site for a one-time code (after confirming who they are), opens t.me/<bot>?start=<code> and
presses Start; the messenger service redeems the code. Only active admins, only in a private chat."""
import hashlib
import secrets
from dataclasses import dataclass
from datetime import timedelta

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from users.lifecycle import audit
from users.models import User

from . import notify
from .models import LinkCode, TelegramConfig, TelegramLink

VALID_FOR = timedelta(minutes=10)


def digest(code):
    return hashlib.sha256(code.encode()).hexdigest()


def is_linkable(user):
    return bool(user and user.is_active and user.role == User.Role.ADMIN)


@transaction.atomic
def create_code(user):
    """A new code for `user`, replacing any unused one. Returns (code, LinkCode); only the hash is stored."""
    if not is_linkable(user):
        raise PermissionDenied("只有管理員可以綁定 Telegram。")
    now = timezone.now()
    LinkCode.objects.filter(user=user, used_at__isnull=True).delete()
    # Telegram's start parameter takes up to 64 characters of A–Z, a–z, 0–9, _ and -.
    code = secrets.token_urlsafe(24)
    return code, LinkCode.objects.create(user=user, code_hash=digest(code), expires_at=now + VALID_FOR)


def start_url(code):
    bot = TelegramConfig.current().bot_username
    return f"https://t.me/{bot}?start={code}" if bot else ""


@dataclass(frozen=True)
class Sender:
    """Who wrote to the bot, as Telegram reports it (it fills `id`; the sender cannot choose it)."""
    id: int
    chat_id: int
    chat_type: str
    display_name: str = ""
    username: str = ""


@transaction.atomic
def redeem(code, sender):
    """Link `sender` to the account that asked for `code`. Returns the new TelegramLink, or None for any code that
    is unknown, used, expired or for an account that may no longer link (the caller answers all of those alike)."""
    if sender.chat_type != "private" or not code:
        return None
    now = timezone.now()
    entry = LinkCode.objects.select_for_update().select_related("user").filter(code_hash=digest(code)).first()
    if entry is None or entry.used_at or entry.expires_at <= now or not is_linkable(entry.user):
        return None
    entry.used_at, entry.used_by_telegram_id = now, sender.id
    entry.save(update_fields=["used_at", "used_by_telegram_id"])
    user = entry.user
    bot = TelegramConfig.current().bot_username

    # One Telegram account per site account and the other way round.
    previous = TelegramLink.objects.select_for_update().filter(user=user).first()
    if previous and previous.telegram_user_id != sender.id:
        notify.queue(previous.chat_id, "relinked", "已改綁到其他 Telegram",
                     f"{user.display_name or user.username} 的網站帳號綁定了新的 Telegram（{label(sender)}），這個帳號已解除綁定。"
                     "不是你做的話，請立刻登入網站檢查。", user=user)
        previous.delete()
    elif previous:
        previous.delete()
    taken = TelegramLink.objects.select_for_update().select_related("user").filter(telegram_user_id=sender.id).first()
    if taken:
        audit("telegram_unlinked", taken.user, user, reason="linked_elsewhere", telegram=label(sender))
        taken.delete()
    link = TelegramLink.objects.create(
        user=user, telegram_user_id=sender.id, chat_id=sender.chat_id, display_name=sender.display_name[:128],
        username=sender.username[:64], bot_username=bot,
    )
    audit("telegram_linked", user, user, telegram=label(sender))
    notify.queue(link, "linked", "綁定完成",
                 f"這個 Telegram 帳號已綁定到 Knowledge Hub 的 {user.display_name or user.username}（管理員）。"
                 "要解除，在網站的「系統 › 通知」按「解除綁定」。")
    return link


def label(sender):
    name = sender.display_name or ""
    return f"{name}・@{sender.username}" if sender.username and name else (f"@{sender.username}" if sender.username else name)


@transaction.atomic
def unlink(user, actor, reason="self"):
    link = TelegramLink.objects.select_for_update().filter(user=user).first()
    if link is None:
        return False
    audit("telegram_unlinked", user, actor, reason=reason, telegram=link.username or link.display_name)
    notify.queue(link.chat_id, "unlinked", "已解除綁定", "這個 Telegram 帳號不會再收到 Knowledge Hub 的訊息。", user=user)
    link.delete()
    return True


def prune_links():
    """Accounts disabled or no longer admins lose their link (the messenger runs this before sending)."""
    removed = 0
    for link in TelegramLink.objects.select_related("user").exclude(user__is_active=True, user__role=User.Role.ADMIN):
        removed += unlink(link.user, None, reason="not_admin")
    return removed


def prune_codes(now=None):
    return LinkCode.objects.filter(expires_at__lt=(now or timezone.now()) - timedelta(days=1)).delete()[0]
