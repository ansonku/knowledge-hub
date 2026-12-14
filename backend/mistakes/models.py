"""The mistake notebook (docs/docs/MISTAKES_PLAN.md).

A notebook is a Document with presentation "mistakes"; every photo in it is one question. Questions are not part of
any version, so marking one does not make a new version."""
import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q


class MistakeSettings(models.Model):
    """One row (pk=1)."""
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    enabled = models.BooleanField(default=False)
    updated_at = models.DateTimeField(null=True, blank=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    @classmethod
    def current(cls):
        return cls.objects.filter(pk=1).first() or cls()


class MistakeItem(models.Model):
    class Reason(models.TextChoices):
        CONCEPT = "concept", "觀念不清"
        CALCULATION = "calculation", "計算錯誤"
        CARELESS = "careless", "粗心"
        MISREAD = "misread", "看錯題目"
        UNKNOWN = "unknown", "不會寫"
        OTHER = "other", "其他"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    document = models.ForeignKey("documents.Document", on_delete=models.CASCADE, related_name="mistakes")
    # RESTRICT: the photo of a question only goes away together with the question (see hooks.image_ids).
    image = models.ForeignKey("documents.DocumentImage", on_delete=models.RESTRICT, related_name="mistakes")
    # Order within the notebook. Removed questions keep theirs, so gaps are normal; people see 1, 2, 3 (services.numbered).
    position = models.PositiveIntegerField()
    # How important, not how hard; 0 is not rated yet.
    stars = models.PositiveSmallIntegerField(default=0)
    learned = models.BooleanField(default=False)
    reason = models.CharField(max_length=12, choices=Reason.choices, blank=True)
    note = models.TextField(blank=True)
    # Goes up when the note changes, so two people writing at once find out instead of overwriting each other.
    note_revision = models.PositiveIntegerField(default=0)
    # Clockwise, for showing only; the stored photo stays as it is.
    rotation = models.PositiveSmallIntegerField(default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    # Hidden at once; gone for good a day later (services.purge).
    deleted_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        ordering = ["position", "created_at", "pk"]
        indexes = [models.Index(fields=["document", "position"], name="mistake_document_position")]
        constraints = [
            models.CheckConstraint(condition=Q(stars__lte=5), name="mistake_stars"),
            models.CheckConstraint(condition=Q(rotation__in=[0, 90, 180, 270]), name="mistake_rotation"),
            models.UniqueConstraint(fields=["image"], condition=Q(deleted_at=None), name="mistake_one_per_photo"),
        ]
