"""Face recognition (docs/docs/AI_SERVICE_PLAN.md, 資料表).

The ai service computes; these rows keep what it found. Every face keeps the vector its recognizer gave and the
names of the models that made it; people keep the mean of their confirmed faces' vectors. Admins only."""
from django.conf import settings
from django.db import models
from django.utils import timezone

DEFAULT_PACKAGE = "buffalo_l"


class FaceSettings(models.Model):
    """One row (pk=1)."""
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    enabled = models.BooleanField(default=False)
    package = models.CharField(max_length=32, default=DEFAULT_PACKAGE)
    # 「可能是」: the best person's similarity reaches threshold and beats the second best by margin.
    threshold = models.FloatField(default=0.50)
    margin = models.FloatField(default=0.05)
    # Faces narrower than this (pixels of the stored picture) are kept but never matched automatically.
    min_size = models.PositiveSmallIntegerField(default=50)
    paused = models.BooleanField(default=False)
    updated_at = models.DateTimeField(null=True, blank=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    @classmethod
    def current(cls):
        return cls.objects.get_or_create(pk=1)[0]


class FaceServiceState(models.Model):
    """One row (pk=1): what the faces service last reported."""
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    seen_at = models.DateTimeField(null=True, blank=True)
    # "ok", "unreachable", "model_missing", "disabled", "paused" or "error".
    ai_state = models.CharField(max_length=16, blank=True)
    ai_detail = models.TextField(blank=True)
    ai_memory_bytes = models.BigIntegerField(null=True, blank=True)
    ai_loaded = models.BooleanField(default=False)

    @classmethod
    def current(cls):
        return cls.objects.get_or_create(pk=1)[0]


class ImageFaceState(models.Model):
    """An image the faces service has looked at. Images without one are waiting."""

    class Status(models.TextChoices):
        DONE = "done"
        RETRY = "retry"
        FAILED = "failed"

    image = models.OneToOneField("documents.DocumentImage", primary_key=True, on_delete=models.CASCADE, related_name="face_state")
    status = models.CharField(max_length=8, choices=Status.choices)
    package = models.CharField(max_length=32)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    error = models.TextField(blank=True)
    processed_at = models.DateTimeField(default=timezone.now)
    duration_ms = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["status", "next_attempt_at"]), models.Index(fields=["processed_at"])]


class Person(models.Model):
    name = models.CharField(max_length=60, unique=True)
    hidden = models.BooleanField(default=False)
    cover_face = models.ForeignKey("Face", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    # Mean of the confirmed faces' vectors (length 1, float32), and the recognizer that made them.
    centroid = models.BinaryField(null=True, blank=True)
    centroid_model = models.CharField(max_length=64, blank=True)
    confirmed_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")


class Face(models.Model):
    class State(models.TextChoices):
        UNNAMED = "unnamed"
        SUGGESTED = "suggested"
        CONFIRMED = "confirmed"
        IGNORED = "ignored"

    image = models.ForeignKey("documents.DocumentImage", on_delete=models.CASCADE, related_name="faces")
    # Fractions of the picture: left, top, width, height; five (x, y) landmarks.
    x = models.FloatField()
    y = models.FloatField()
    width = models.FloatField()
    height = models.FloatField()
    landmarks = models.JSONField(default=list)
    score = models.FloatField()
    # Width in pixels of the stored picture, sharpness and left-right turn (docs: face.quality).
    size = models.PositiveIntegerField()
    blur = models.FloatField()
    yaw = models.FloatField()
    # Clear enough to be matched automatically.
    usable = models.BooleanField()
    embedding = models.BinaryField()
    detector = models.CharField(max_length=64)
    recognizer = models.CharField(max_length=64)
    # Drawn by hand: no vector from the ai service yet.
    manual = models.BooleanField(default=False)
    state = models.CharField(max_length=10, choices=State.choices, default=State.UNNAMED)
    person = models.ForeignKey(Person, null=True, blank=True, on_delete=models.SET_NULL, related_name="faces")
    suggested_person = models.ForeignKey(Person, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    suggested_score = models.FloatField(null=True, blank=True)
    second_score = models.FloatField(null=True, blank=True)
    confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["state"]), models.Index(fields=["person", "state"])]


class FaceRejection(models.Model):
    """「不是某某」: never suggest this person for this face again."""
    face = models.ForeignKey(Face, on_delete=models.CASCADE, related_name="rejections")
    person = models.ForeignKey(Person, on_delete=models.CASCADE, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["face", "person"], name="unique_face_rejection")]


class FaceChange(models.Model):
    """What changed, in order: the faces service reads past its last id to keep its vectors in memory current."""

    class Kind(models.TextChoices):
        FACE = "face"  # added, changed or deleted: read it again
        PERSON = "person"  # its centroid, or the person, changed or went
        RESET = "reset"  # load everything again

    kind = models.CharField(max_length=8, choices=Kind.choices)
    face_id = models.BigIntegerField(null=True, blank=True)
    person_id = models.BigIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class FaceJob(models.Model):
    """Work the admin pages ask of the faces service, which holds the vectors: find a person's other faces."""

    class Status(models.TextChoices):
        PENDING = "pending"
        DONE = "done"
        FAILED = "failed"

    person = models.ForeignKey(Person, on_delete=models.CASCADE, related_name="+")
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.PENDING)
    # [{"face": id, "score": 0.61}, …], most similar first.
    result = models.JSONField(default=list, blank=True)
    # 至少相似: lower than the threshold for suggestions, to look further. Empty: the threshold.
    threshold = models.FloatField(null=True, blank=True)
    error = models.TextField(blank=True)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
