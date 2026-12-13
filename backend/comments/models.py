"""Comments on public articles and albums (docs/docs/COMMENTS_PLAN.md).

Visitors leave a nickname, members use their account. No address, email or browser detail is stored."""
import uuid

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q


class CommentSettings(models.Model):
    """One row (pk=1)."""

    class Review(models.TextChoices):
        FIRST = "first", "第一次要審核"
        EVERY = "every", "每則都要審核"
        NONE = "none", "不審核"

    class AdminName(models.TextChoices):
        NAME = "name", "管理員的名字"
        SITE = "site", "網站名稱"

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    enabled = models.BooleanField(default=False)
    review = models.CharField(max_length=8, choices=Review.choices, default=Review.FIRST)
    admin_name = models.CharField(max_length=8, choices=AdminName.choices, default=AdminName.NAME)
    # One per line; a visitor's comment or nickname containing any of them is refused.
    blocked_words = models.TextField(blank=True)
    # Visitors' comments per client address, and how many may wait for review before new ones are refused.
    per_10_minutes = models.PositiveSmallIntegerField(default=3, validators=[MinValueValidator(1), MaxValueValidator(100)])
    per_day = models.PositiveSmallIntegerField(default=20, validators=[MinValueValidator(1), MaxValueValidator(1000)])
    pending_limit = models.PositiveSmallIntegerField(default=200, validators=[MinValueValidator(10), MaxValueValidator(5000)])
    updated_at = models.DateTimeField(null=True, blank=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    @classmethod
    def current(cls):
        return cls.objects.get_or_create(pk=1)[0]


class Visitor(models.Model):
    """A browser that commented without an account. It holds a random token in a cookie; only the hash is here."""
    token_hash = models.CharField(max_length=64, unique=True)
    name = models.CharField(max_length=20, blank=True)
    trusted_at = models.DateTimeField(null=True, blank=True)
    blocked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField()


class Comment(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "待審核"
        APPROVED = "approved", "已公開"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # On the document, not the publication: comments stay when it is published again.
    document = models.ForeignKey("documents.Document", on_delete=models.CASCADE, related_name="comments")
    # The comment that starts the thread; null for that comment itself. Threads are one level deep.
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.CASCADE, related_name="replies")
    # The reply this one answers; null when it answers the comment that starts the thread.
    reply_to = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="answers")
    # It answered a reply whose row is gone.
    reply_to_deleted = models.BooleanField(default=False)
    # One of the two; neither once the content is cleared, or when the member's account is gone.
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    visitor = models.ForeignKey(Visitor, null=True, blank=True, on_delete=models.SET_NULL, related_name="comments")
    # The visitor's nickname for this comment. Members' names are looked up when shown.
    visitor_name = models.CharField(max_length=20, blank=True)
    text = models.CharField(max_length=500, blank=True)
    # Same text apart from case, width and spaces: same hash.
    text_hash = models.CharField(max_length=64, blank=True)
    has_link = models.BooleanField(default=False)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    # Hidden at once; the content goes for good later (services.purge).
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        indexes = [
            models.Index(fields=["document", "status", "created_at"]),
            models.Index(fields=["status", "created_at"]),
            models.Index(fields=["deleted_at"]),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(user=None) | Q(visitor=None), name="comment_one_author"),
            models.CheckConstraint(condition=Q(reply_to=None) | Q(parent__isnull=False), name="comment_reply_in_thread"),
        ]


class BlockedCount(models.Model):
    """How many comments were turned away automatically, per hour and reason. Nothing about what or who."""
    hour = models.DateTimeField()
    reason = models.CharField(max_length=16)
    count = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["hour", "reason"], name="comment_blocked_hour_reason")]
