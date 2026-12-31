"""The web clipper (docs/docs/WEB_CLIPPER_PLAN.md): articles that a browser extension sends in.

A clipped article is an ordinary Markdown document with a ClippedArticle beside it, which says where it came from and
keeps it from being published."""
import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone


class ClipSettings(models.Model):
    """One row (pk=1)."""
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    enabled = models.BooleanField(default=False)
    updated_at = models.DateTimeField(null=True, blank=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    @classmethod
    def current(cls):
        return cls.objects.filter(pk=1).first() or cls()


class ClipConnection(models.Model):
    """The extension in one browser. Signing in again gives it a new `grant_id`."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="clip_connections")
    client = models.CharField(max_length=100)
    name = models.CharField(max_length=40)
    # The sign-in in force, as allauth writes it on every token; empty when stopped.
    grant_id = models.CharField(max_length=64, blank=True)
    expires_at = models.DateTimeField()
    last_used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["created_at", "pk"]
        constraints = [
            models.UniqueConstraint("user", "client", Lower("name"), name="clip_connection_name"),
            models.UniqueConstraint(fields=["grant_id"], condition=~Q(grant_id=""), name="clip_connection_grant"),
        ]


class ClippedArticle(models.Model):
    document = models.OneToOneField("documents.Document", primary_key=True, on_delete=models.CASCADE, related_name="clipped")
    url = models.CharField(max_length=2000)
    # linkbooks.addresses.key_of. Not unique: the same page may be clipped again on purpose.
    url_key = models.CharField(max_length=64, db_index=True)
    author = models.CharField(max_length=100, blank=True)
    published_on = models.DateField(null=True, blank=True)
    connection = models.ForeignKey(ClipConnection, null=True, blank=True, on_delete=models.SET_NULL, related_name="articles")
    clipped_at = models.DateTimeField(default=timezone.now)


class ClipDraft(models.Model):
    """An article on its way in: its pictures come one by one, then the text turns them into a document at once. It stays
    until services.purge, so that an extension that missed the answer can ask again without making a second document."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    connection = models.ForeignKey(ClipConnection, on_delete=models.CASCADE, related_name="drafts")
    document = models.ForeignKey("documents.Document", null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    created_at = models.DateTimeField(default=timezone.now, db_index=True)


class ClipDraftImage(models.Model):
    """A picture already checked and re-encoded, as documents.images does. Its file is under staging/, which backups skip."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    draft = models.ForeignKey(ClipDraft, on_delete=models.CASCADE, related_name="images")
    sha256 = models.CharField(max_length=64)
    format = models.CharField(max_length=8)
    width = models.PositiveIntegerField()
    height = models.PositiveIntegerField()
    size = models.PositiveBigIntegerField()
