"""C1: the bot token (docs/docs/MESSAGING_PLAN.md, Bot token).

Set from the admin pages, kept encrypted with MFA_ENCRYPTION_KEY and never read back; TELEGRAM_BOT_TOKEN in .env
wins when set. A backup restored on a host with another key cannot decrypt it, so that host stays silent instead
of competing with the original one for the bot's messages."""
import re
from dataclasses import dataclass

from cryptography.fernet import InvalidToken
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from users.lifecycle import audit
from users.security import mfa_cipher

from .models import TelegramConfig, TelegramLink

TOKEN = re.compile(r"^\d{5,16}:[A-Za-z0-9_-]{30,64}$")


@dataclass(frozen=True)
class Token:
    value: str | None
    # "env", "site" or "" (none set)
    source: str
    # "ok", "missing" or "undecryptable"
    state: str
    tail: str
    bot_username: str


def env_token():
    return (getattr(settings, "TELEGRAM_BOT_TOKEN", "") or "").strip()


def current():
    config = TelegramConfig.current()
    if env_token():
        value = env_token()
        return Token(value, "env", "ok", value[-4:], config.bot_username)
    if not config.token_encrypted:
        return Token(None, "", "missing", "", "")
    try:
        value = mfa_cipher().decrypt(config.token_encrypted.encode()).decode()
    except InvalidToken:
        return Token(None, "site", "undecryptable", config.token_tail, config.bot_username)
    return Token(value, "site", "ok", config.token_tail, config.bot_username)


def check_format(value):
    value = (value or "").strip()
    if not TOKEN.match(value):
        raise ValidationError("這不像是 Bot token。格式是「數字:英數字串」，在 @BotFather 建立 bot 時取得。")
    return value


@transaction.atomic
def save(actor, value, bot_username):
    """Store a token Telegram has just accepted (the caller checked it with getMe). Returns the links removed.

    The same bot with a new token (/revoke) keeps the links. Another bot cannot message the chats the old one
    had, so its links go and the admins link again."""
    if env_token():
        raise ValidationError("Bot token 由 .env 的 TELEGRAM_BOT_TOKEN 設定，請在主機上修改。")
    value = check_format(value)
    config = TelegramConfig.objects.select_for_update().get_or_create(pk=1)[0]
    changed_bot = bool(config.bot_username) and config.bot_username.lower() != bot_username.lower()
    config.token_encrypted = mfa_cipher().encrypt(value.encode()).decode()
    config.token_tail = value[-4:]
    config.bot_username = bot_username
    config.updated_at = timezone.now()
    config.updated_by = actor
    config.save()
    removed = []
    stale = TelegramLink.objects.exclude(bot_username__iexact=bot_username) if changed_bot else TelegramLink.objects.none()
    for link in stale.select_related("user"):
        removed.append(link.user)
        audit("telegram_unlinked", link.user, actor, reason="bot_changed", telegram=link.username or link.display_name)
        link.delete()
    audit("telegram_token_updated", actor, actor, bot=bot_username, tail=config.token_tail, unlinked=len(removed))
    return removed


@transaction.atomic
def clear(actor):
    if env_token():
        raise ValidationError("Bot token 由 .env 的 TELEGRAM_BOT_TOKEN 設定，請在主機上修改。")
    config = TelegramConfig.objects.select_for_update().get_or_create(pk=1)[0]
    if not config.token_encrypted:
        return
    tail = config.token_tail
    config.token_encrypted = ""
    config.token_tail = ""
    config.updated_at = timezone.now()
    config.updated_by = actor
    # The bot name stays: putting back a token for the same bot keeps the links.
    config.save()
    audit("telegram_token_removed", actor, actor, tail=tail)


def remember_bot(bot_username):
    """The messenger learns the bot's name from getMe when the token comes from .env."""
    TelegramConfig.objects.get_or_create(pk=1)
    TelegramConfig.objects.filter(pk=1).exclude(bot_username=bot_username).update(bot_username=bot_username)
