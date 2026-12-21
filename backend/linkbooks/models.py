"""Link books (docs/docs/LINK_BOOKS_PLAN.md).

A book is a Document with presentation "links"; the links in it are not part of any version, so a star does not make a
new version. Only admins may know that a book exists: see hooks.visible."""
import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone


class LinkSettings(models.Model):
    """One row (pk=1)."""
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    enabled = models.BooleanField(default=False)
    updated_at = models.DateTimeField(null=True, blank=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    @classmethod
    def current(cls):
        return cls.objects.filter(pk=1).first() or cls()


class LinkGroup(models.Model):
    """A heading within one book. It goes when nothing is under it any more (services.tidy)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    document = models.ForeignKey("documents.Document", on_delete=models.CASCADE, related_name="link_groups")
    name = models.CharField(max_length=40)
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["position", "name", "pk"]
        constraints = [models.UniqueConstraint("document", Lower("name"), name="link_group_name")]


class LinkConnection(models.Model):
    """One AI tool on one computer (docs/docs/LINK_CONNECT_PLAN.md). Links belong to it, not to a sign-in: signing in
    again gives it a new `grant_id` and leaves its links alone."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="link_connections")
    # Which tool: the id of its OAuth client (connections.TOOLS). Never changes.
    client = models.CharField(max_length=100)
    name = models.CharField(max_length=40)
    books = models.ManyToManyField("documents.Document", related_name="+")
    default_book = models.ForeignKey("documents.Document", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    # The sign-in in force, as allauth writes it on every token; empty when stopped.
    grant_id = models.CharField(max_length=64, blank=True)
    expires_at = models.DateTimeField()
    last_used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["created_at", "pk"]
        constraints = [
            models.UniqueConstraint("user", "client", Lower("name"), name="link_connection_name"),
            models.UniqueConstraint(fields=["grant_id"], condition=~Q(grant_id=""), name="link_connection_grant"),
        ]


class LinkItem(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "使用中"
        OLD = "old", "舊版"
        BROKEN = "broken", "打不開了"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    document = models.ForeignKey("documents.Document", on_delete=models.CASCADE, related_name="link_items")
    group = models.ForeignKey(LinkGroup, null=True, blank=True, on_delete=models.SET_NULL, related_name="items")
    title = models.CharField(max_length=240)
    purpose = models.CharField(max_length=300, blank=True)
    # As it was pasted: what people see and open. `url_key` (urls.key_of) is only for telling two addresses apart.
    url = models.CharField(max_length=2000)
    url_key = models.CharField(max_length=64)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.ACTIVE)
    starred = models.BooleanField(default=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    # The only connection that may update it; none for links people added themselves.
    connection = models.ForeignKey(LinkConnection, null=True, blank=True, on_delete=models.SET_NULL, related_name="items")
    # The words a connection last wrote here. Different words now, or none here, mean a person wrote them: they stay.
    sent_title = models.CharField(max_length=240, blank=True, default="")
    sent_purpose = models.CharField(max_length=300, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)
    # The title, the purpose or the address changed; stars, groups and states leave it alone.
    content_updated_at = models.DateTimeField(default=timezone.now)
    # Goes up with content_updated_at, so two people editing at once find out instead of overwriting each other.
    revision = models.PositiveIntegerField(default=0)
    # Hidden at once; gone for good a day later (services.purge).
    deleted_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        ordering = ["-content_updated_at", "pk"]
        indexes = [models.Index(fields=["document", "-content_updated_at"], name="link_document_recent")]
        # Links in a book that lies in the trash still count: restoring the book must never make a pair.
        constraints = [models.UniqueConstraint(fields=["url_key"], condition=Q(deleted_at=None), name="link_one_per_address")]


class LinkPreviousUrl(models.Model):
    item = models.ForeignKey(LinkItem, on_delete=models.CASCADE, related_name="previous")
    url = models.CharField(max_length=2000)
    url_key = models.CharField(max_length=64, db_index=True)
    used_until = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-used_until", "-pk"]
