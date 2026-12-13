"""M7b: backups by themselves (docs/docs/OFFSITE_BACKUP_PLAN.md, 每次備份做什麼). Run by the backup service.

A time that came while the host was off is made up for once, when the service is back. Nothing changed since the
last backup: none is made, and that is what the page says."""
from datetime import datetime, timedelta

from django.db import transaction
from django.utils import timezone

from . import storage
from .fingerprint import fingerprint
from .models import BackupJob, BackupSchedule, BackupState, Source

RETRY_AFTER = timedelta(hours=1)
RETRIES = 3
PERIODS = {"day": timedelta(days=1), "week": timedelta(days=7), "month": timedelta(days=31)}
ACTIVE = (BackupJob.Status.QUEUED, BackupJob.Status.RUNNING)


def slot(row, moment, direction):
    """The scheduled time at or before `moment` (direction -1), or the first one after it (1), on the host's clock."""
    day = moment.date()
    for _ in range(64):
        at = datetime.combine(day, row.time, tzinfo=moment.tzinfo)
        fits = (row.every == "day" or (row.every == "week" and day.weekday() == row.weekday)
                or (row.every == "month" and day.day == row.day))
        if fits and (at <= moment if direction < 0 else at > moment):
            return at
        day += timedelta(days=direction)
    raise ValueError("no such time")


def unchanged():
    """The name of the newest backup when the site is still exactly what it holds. Imported ones do not count."""
    for name in storage.backups("full"):
        if storage.read_imported(storage.root() / name) is None:
            manifest = storage.read_manifest(storage.root() / name) or {}
            return name if manifest.get("fingerprint") and manifest["fingerprint"] == fingerprint() else None
    return None


def prune_asked(say=lambda text: None):
    """Fewer are kept from now on, and the admin agreed to what goes. Not simply "more than keep": after a restore
    the number is the one of that time, which is no reason to delete backups."""
    if not BackupSchedule.objects.filter(pk=1, prune_now=True).exists():
        return
    try:
        with storage.exclusive():
            storage.prune("full", automatic=True)
            storage.refresh()
    except storage.BackupBusy:
        return  # in a moment
    BackupSchedule.objects.filter(pk=1).update(prune_now=False)
    say("已刪除超過保留份數的自動備份")


def tick(say=lambda text: None, now=None):
    """Called every few seconds: queue the backup that is due. Returns the job, if any."""
    now = now or storage.now()
    BackupSchedule.current()
    prune_asked(say)
    with transaction.atomic():
        row = BackupSchedule.objects.select_for_update().get(pk=1)
        if row.handled_until is None:
            row.handled_until = now
        offset = int(now.utcoffset().total_seconds() // 60)
        if row.next_run_at is None or row.utc_offset_minutes != offset:
            row.next_run_at, row.utc_offset_minutes = slot(row, now, 1), offset
        due = row.enabled and (slot(row, now, -1) > row.handled_until or (row.retry_at is not None and row.retry_at <= now))
        row.save()
    if not due:
        return None
    same = unchanged()
    with transaction.atomic():
        # The same lock as backups.api.queue_job: one job at a time.
        BackupState.objects.select_for_update().get_or_create(pk=1)
        if BackupJob.objects.filter(status__in=ACTIVE).exists():
            return None  # looked at again once that is done
        row = BackupSchedule.objects.select_for_update().get(pk=1)
        if not row.enabled:
            return None
        latest = slot(row, now, -1)
        if latest > (row.handled_until or now):
            row.handled_until, row.retries = latest, 0
        row.retry_at, row.next_run_at = None, slot(row, now, 1)
        if same:
            row.last_run_at = row.last_ok_at = now
            row.last_outcome, row.last_name, row.retries = BackupSchedule.Outcome.UNCHANGED, same, 0
        row.save()
        job = None if same else BackupJob.objects.create(kind=BackupJob.Kind.CREATE, source=Source.SCHEDULE)
    say(f"自動備份：內容和 {same} 相同，這次略過" if same else "自動備份：時間到了")
    return job


@transaction.atomic
def finished(job):
    """How a scheduled backup ended. A failed one is tried again, a few times."""
    if job.source != Source.SCHEDULE or job.kind != BackupJob.Kind.CREATE:
        return
    BackupSchedule.current()
    row = BackupSchedule.objects.select_for_update().get(pk=1)
    now = storage.now()
    row.last_run_at, row.last_name, row.retry_at = now, job.name, None
    if job.status == BackupJob.Status.DONE:
        row.last_outcome, row.last_ok_at, row.retries = BackupSchedule.Outcome.DONE, now, 0
    else:
        row.last_outcome = BackupSchedule.Outcome.FAILED
        if row.enabled and row.retries < RETRIES:
            row.retries, row.retry_at = row.retries + 1, now + RETRY_AFTER
    row.save()


def overdue(row, now=None):
    """Nothing made it for two periods (and a day, for a backup that takes long or is tried again)."""
    return bool(row.enabled and row.last_ok_at
                and (now or timezone.now()) - row.last_ok_at > 2 * PERIODS[row.every] + timedelta(days=1))
