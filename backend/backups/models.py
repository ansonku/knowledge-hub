"""M7a: backup work requested from the admin pages or start.sh, and a cache of the backups on disk.

The backups themselves live under settings.BACKUP_ROOT, each with its own manifest.json; that is the source
of truth. BackupRecord only mirrors it for the admin pages, because restoring the database would otherwise
also roll back the list of backups. The backup service rebuilds it on start and after every change.
"""
from datetime import time

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class Source(models.TextChoices):
    ADMIN = "admin", "管理中心"
    COMMAND = "command", "指令"
    PRE_RESTORE = "pre_restore", "還原前自動"
    PRE_RESET = "pre_reset", "重設前自動"
    SCHEDULE = "schedule", "自動"


class BackupJob(models.Model):
    class Kind(models.TextChoices):
        CREATE = "create"
        DELETE = "delete"
        RESTORE = "restore"  # M7c: put the site back to the backup `name`
        RESET = "reset"  # M7c: empty the site and reopen the setup wizard

    class Status(models.TextChoices):
        QUEUED = "queued"
        RUNNING = "running"
        DONE = "done"
        FAILED = "failed"

    class Step(models.TextChoices):
        QUEUED = "queued"
        DUMP = "dump"
        SNAPSHOT = "snapshot"
        FINISH = "finish"

    kind = models.CharField(max_length=16, choices=Kind.choices)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.QUEUED)
    step = models.CharField(max_length=16, choices=Step.choices, default=Step.QUEUED)
    source = models.CharField(max_length=16, choices=Source.choices)
    # The backup this job made or deletes; set when a create starts.
    name = models.CharField(max_length=64, blank=True)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    error = models.TextField(blank=True)
    # M7c: {"skip_backup": true} for a reset without room for its pre-reset backup.
    options = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["status", "created_at"])]


class BackupRecord(models.Model):
    """One backup found on disk (a copy of its manifest plus the space it would free)."""
    name = models.CharField(max_length=64, unique=True)
    kind = models.CharField(max_length=16)  # "full", "pre-restore" or "pre-reset"
    source = models.CharField(max_length=16)
    actor = models.CharField(max_length=150, blank=True)
    created_at = models.DateTimeField()
    hub_version = models.CharField(max_length=80, blank=True)
    revision = models.CharField(max_length=40, blank=True)
    db_bytes = models.BigIntegerField()
    file_count = models.IntegerField()
    file_bytes = models.BigIntegerField()
    frees_bytes = models.BigIntegerField()
    # "link" (hard-link snapshot) or "copy" (the snapshot had to copy the files).
    mode = models.CharField(max_length=8)
    # M7c: what the backup holds, so a backup can be chosen on an empty site. None for backups made before.
    members = models.IntegerField(null=True)
    admins = models.IntegerField(null=True)
    documents = models.IntegerField(null=True)
    # Brought in by `start.sh backup-import` (imported.json): kept until deleted by hand, outside the KEEP counts.
    imported_at = models.DateTimeField(null=True, blank=True)
    imported_from = models.CharField(max_length=255, blank=True)


class BackupSchedule(models.Model):
    """M7b: one row (pk=1), when the backup service makes a backup by itself (backups.schedule)."""
    class Every(models.TextChoices):
        DAY = "day"
        WEEK = "week"
        MONTH = "month"

    class Outcome(models.TextChoices):
        DONE = "done"
        UNCHANGED = "unchanged"
        FAILED = "failed"

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    enabled = models.BooleanField(default=False)
    every = models.CharField(max_length=8, choices=Every.choices, default=Every.WEEK)
    # Monday is 0, as in datetime.weekday(). The day stops at 28, so that every month has one.
    weekday = models.PositiveSmallIntegerField(default=6, validators=[MaxValueValidator(6)])
    day = models.PositiveSmallIntegerField(default=1, validators=[MinValueValidator(1), MaxValueValidator(28)])
    # In the host's time zone, which only the backup service knows.
    time = models.TimeField(default=time(3, 0))
    # How many of its own backups stay; those people make are counted apart (backups.storage.KEEP).
    keep = models.PositiveSmallIntegerField(default=3, validators=[MinValueValidator(1), MaxValueValidator(30)])
    # Set together with a smaller `keep`, once the admin agreed to what goes: the backup service deletes it then.
    prune_now = models.BooleanField(default=False)
    updated_at = models.DateTimeField(null=True, blank=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    # Kept by the backup service. Times up to handled_until are dealt with; null: count from now.
    handled_until = models.DateTimeField(null=True, blank=True)
    next_run_at = models.DateTimeField(null=True, blank=True)
    utc_offset_minutes = models.SmallIntegerField(null=True, blank=True)
    retries = models.PositiveSmallIntegerField(default=0)
    retry_at = models.DateTimeField(null=True, blank=True)
    last_run_at = models.DateTimeField(null=True, blank=True)
    last_outcome = models.CharField(max_length=16, choices=Outcome.choices, blank=True)
    last_name = models.CharField(max_length=64, blank=True)
    # The last time all was well (backed up, or nothing to back up), or when it was switched on.
    last_ok_at = models.DateTimeField(null=True, blank=True)

    @classmethod
    def current(cls):
        return cls.objects.get_or_create(pk=1)[0]


class BackupState(models.Model):
    """One row (pk=1): the last scan of BACKUP_ROOT and when the backup service was last seen."""
    scanned_at = models.DateTimeField(null=True, blank=True)
    used_bytes = models.BigIntegerField(default=0)
    disk_total_bytes = models.BigIntegerField(null=True, blank=True)
    disk_free_bytes = models.BigIntegerField(null=True, blank=True)
    worker_seen_at = models.DateTimeField(null=True, blank=True)

    @classmethod
    def current(cls):
        return cls.objects.get_or_create(pk=1)[0]
