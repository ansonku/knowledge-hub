"""C1: the Telegram messaging module (docs/docs/MESSAGING_PLAN.md).

The web app only writes rows here (Outbox above all); the messenger service talks to Telegram.
"""
from django.conf import settings
from django.db import models


class TelegramConfig(models.Model):
    """One row (pk=1): the bot token set from the admin pages, encrypted with MFA_ENCRYPTION_KEY.

    TELEGRAM_BOT_TOKEN in .env takes precedence over it (messaging.config)."""
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    token_encrypted = models.TextField(blank=True)
    token_tail = models.CharField(max_length=4, blank=True)
    bot_username = models.CharField(max_length=64, blank=True)
    updated_at = models.DateTimeField(null=True, blank=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    # C3: photos sent to the bot go into albums (Markdown documents shown as galleries).
    uploads_enabled = models.BooleanField(default=True)
    default_album = models.ForeignKey("documents.Document", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    # Where 新相簿… creates albums; none: a 「Telegram 上傳」 collection made the first time.
    new_album_category = models.ForeignKey("documents.Category", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    @classmethod
    def current(cls):
        return cls.objects.get_or_create(pk=1)[0]


class TelegramLink(models.Model):
    """An admin's own Telegram account. One each way: a site account has one, a Telegram account one site account."""
    class Target(models.TextChoices):
        ALBUM = "album"
        MISTAKES = "mistakes"

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="telegram_link")
    telegram_user_id = models.BigIntegerField(unique=True)
    chat_id = models.BigIntegerField()
    display_name = models.CharField(max_length=128, blank=True)
    username = models.CharField(max_length=64, blank=True)
    # The bot it was made with: a different bot cannot message this chat until the person starts it.
    bot_username = models.CharField(max_length=64, blank=True)
    linked_at = models.DateTimeField(auto_now_add=True)
    # C3: the album photos go into, what the bot is waiting for ("album_name", "album_search", "mistake_search") and until when,
    # and how many photos came in today.
    current_album = models.ForeignKey("documents.Document", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    # Where photos go: an album, or the mistake notebook chosen with /mistake. Kept apart from the notebook itself, so
    # that photos do not turn to an album when it is deleted.
    uploads_to = models.CharField(max_length=8, choices=Target.choices, default=Target.ALBUM)
    current_notebook = models.ForeignKey("documents.Document", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    awaiting = models.CharField(max_length=16, blank=True)
    awaiting_until = models.DateTimeField(null=True, blank=True)
    uploads_day = models.DateField(null=True, blank=True)
    uploads_count = models.PositiveIntegerField(default=0)


class PendingPhoto(models.Model):
    """C3: a photo received and not yet added (photos sent together arrive one message at a time).

    Only Telegram's file id, the caption and when it came: the picture itself is downloaded when the group is
    added, and the row goes then."""
    link = models.ForeignKey(TelegramLink, on_delete=models.CASCADE, related_name="pending")
    group = models.CharField(max_length=64)
    file_id = models.CharField(max_length=256)
    file_size = models.BigIntegerField(null=True, blank=True)
    # Sent as a file (kept as it was) rather than as a photo (Telegram compresses it).
    as_file = models.BooleanField(default=False)
    caption = models.CharField(max_length=1024, blank=True)
    message_id = models.BigIntegerField()
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["group"])]


class LinkCode(models.Model):
    """A one-time code for t.me/<bot>?start=<code>. Only its hash is kept."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    code_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    used_by_telegram_id = models.BigIntegerField(null=True, blank=True)


class NotificationSettings(models.Model):
    """One row (pk=1): which events to send, for every linked admin. Events not in `events` use their default."""
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    events = models.JSONField(default=dict, blank=True)
    include_own = models.BooleanField(default=False)
    updated_at = models.DateTimeField(null=True, blank=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    @classmethod
    def current(cls):
        return cls.objects.get_or_create(pk=1)[0]


class AlertState(models.Model):
    """A condition that is either happening or not (backup failing, disk low…), or a cooldown for a repeated one.

    Only the start and the end of a condition are sent."""
    key = models.CharField(max_length=96, unique=True)
    active = models.BooleanField(default=False)
    since = models.DateTimeField(null=True, blank=True)
    notified_at = models.DateTimeField(null=True, blank=True)
    # For counted events (login failures): how many in the window that started at window_start.
    count = models.PositiveIntegerField(default=0)
    window_start = models.DateTimeField(null=True, blank=True)


class Outbox(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending"
        SENT = "sent"
        FAILED = "failed"

    # Kept after an unlink so 最近的訊息 still shows who it was for.
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    chat_id = models.BigIntegerField()
    event = models.CharField(max_length=48)
    # A short line for the admin pages, and the message itself (Telegram HTML).
    summary = models.CharField(max_length=200)
    text = models.TextField()
    # C3: buttons under the message (Telegram reply_markup), for /album.
    markup = models.JSONField(null=True, blank=True)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.PENDING)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField()
    sent_at = models.DateTimeField(null=True, blank=True)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["status", "next_attempt_at"]), models.Index(fields=["created_at"])]


class MessengerState(models.Model):
    """One row (pk=1): what the messenger service last reported."""
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    seen_at = models.DateTimeField(null=True, blank=True)
    update_offset = models.BigIntegerField(default=0)
    # The bot the offset belongs to: another bot's updates are numbered on their own.
    offset_bot = models.CharField(max_length=64, blank=True)
    # Messages from Telegram accounts that are not linked, per hour: {"2026-12-01T21": 3}. Counts only, no content.
    ignored = models.JSONField(default=dict, blank=True)
    # "ok", "missing", "undecryptable", "invalid" (Telegram refused the token) or "error".
    bot_status = models.CharField(max_length=16, blank=True)
    last_error = models.TextField(blank=True)

    @classmethod
    def current(cls):
        return cls.objects.get_or_create(pk=1)[0]
