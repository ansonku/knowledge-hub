"""M7a: carry out backup jobs. Runs in the separate `backup` service (manage.py backup_worker) and in
`manage.py backup` for start.sh; the web app only queues jobs and never touches BACKUP_ROOT."""
import logging
import shutil
import time

from django.db import close_old_connections, transaction
from django.utils import timezone

from users.lifecycle import audit

from . import engine, schedule, storage
from .models import BackupJob, BackupState, Source

logger = logging.getLogger(__name__)

POLL_SECONDS = 3
HEARTBEAT_SECONDS = 15
INTERRUPTED = "備份服務在工作進行中重新啟動，這次的工作沒有完成。"


def actor_name(user):
    return (user.display_name or user.username) if user else ""


def record(job, **changes):
    """Update the job row, if it still exists: a restore or reset replaces the database it lived in."""
    for field, value in changes.items():
        setattr(job, field, value)
    BackupJob.objects.filter(pk=job.pk).update(**changes)


def execute(job, wait=True, say=lambda text: None, protect=()):
    """Run one job that is already marked running. Never raises for an expected failure: the job says why."""
    labels = {"dump": "匯出資料庫", "snapshot": "建立檔案快照", "finish": "檢查並完成"}

    def progress(step):
        record(job, step=step)
        say(labels[step])

    if job.kind in (BackupJob.Kind.RESTORE, BackupJob.Kind.RESET):
        return run_site_operation(job, wait, say)
    try:
        if wait and storage_busy():
            say("等待其他備份、刪除或還原完成…")
        with storage.exclusive(wait=wait):
            if job.kind == BackupJob.Kind.CREATE:
                storage.create(job.source, actor_name(job.requested_by) or ("" if job.source == Source.SCHEDULE else "start.sh"), progress,
                               named=lambda name: record(job, name=name), protect=protect)
            else:
                storage.remove(job.name)
            storage.refresh()
    except storage.BackupError as failure:
        fail(job, str(failure))
        tell(job)
        return job
    except Exception:
        logger.exception("Backup job %s failed.", job.pk)
        fail(job, "發生未預期的錯誤，詳情請看 backup 服務的日誌。")
        tell(job)
        return job
    record(job, status=BackupJob.Status.DONE, finished_at=timezone.now())
    tell(job)
    if job.requested_by:
        action = "backup_create" if job.kind == BackupJob.Kind.CREATE else "backup_delete"
        audit(action, job.requested_by, actor=job.requested_by, backup=job.name)
    return job


def run_site_operation(job, wait, say):
    """M7c: restore or reset through backups.engine. The result is in state/last-operation.json; the job row (and
    the person who asked) may be gone afterwards, so both are written only if they still exist."""
    requester = job.requested_by
    try:
        with storage.exclusive(wait=wait):
            result = engine.run(job.kind, name=job.name, actor=actor_name(requester) or job.options.get("actor", ""),
                                skip_backup=bool(job.options.get("skip_backup")), say=say,
                                extra={key: value for key, value in job.options.items() if key.startswith(("pass_", "takeover_"))})
    except storage.BackupError as failure:
        fail(job, str(failure))
        return job
    except Exception:
        logger.exception("Site %s %s failed.", job.kind, job.pk)
        fail(job, "發生未預期的錯誤，詳情請看 backup 服務的日誌。")
        return job
    done = result["status"] == "done"
    told(job.kind, result)
    record(job, status=BackupJob.Status.DONE if done else BackupJob.Status.FAILED, error=result.get("error", ""),
           finished_at=timezone.now())
    from users.models import User
    if requester and User.objects.filter(pk=requester.pk).exists():
        action = f"site_{job.kind}" if done else f"site_{job.kind}_failed"
        audit(action, requester, actor=requester, backup=job.name or result.get("pre") or "", error=result.get("error", ""))
    return job


def tell(job):
    """C1.3: Telegram messages for the linked admins (messaging.hooks). A failure there never fails the job."""
    try:
        from messaging.hooks import backup_finished
        backup_finished(job)
    except Exception:
        logger.exception("Could not queue the message for backup job %s.", job.pk)


def told(kind, result):
    try:
        from messaging.hooks import site_operation_finished
        site_operation_finished(kind, result)
    except Exception:
        logger.exception("Could not queue the message for the site %s.", kind)


def storage_busy():
    try:
        with storage.exclusive():
            return False
    except storage.BackupBusy:
        return True


def fail(job, message):
    record(job, status=BackupJob.Status.FAILED, error=message, finished_at=timezone.now())
    if job.requested_by:
        action = "backup_create_failed" if job.kind == BackupJob.Kind.CREATE else "backup_delete_failed"
        audit(action, job.requested_by, actor=job.requested_by, backup=job.name, error=message)


def start(job):
    record(job, status=BackupJob.Status.RUNNING, started_at=timezone.now())


def claim():
    with transaction.atomic():
        job = (BackupJob.objects.select_for_update(skip_locked=True, of=("self",)).filter(status=BackupJob.Status.QUEUED)
               .select_related("requested_by").order_by("created_at").first())
        if job:
            start(job)
        return job


def recover():
    """After a restart: jobs that were running are lost, and their half-made backups too.

    After a restore the database also holds the job that was making that very backup, still "running" because the
    dump was taken half way through it; that backup is on disk, so the job is marked done instead."""
    with storage.exclusive(wait=True):
        result = engine.recover()
        if result is not None:
            told(result.get("operation", "restore"), result)
        storage.remove_unfinished()
        finished = set(storage.backups())
        for job in BackupJob.objects.filter(status=BackupJob.Status.RUNNING):
            if job.kind == BackupJob.Kind.CREATE and job.name in finished:
                record(job, status=BackupJob.Status.DONE, step=BackupJob.Step.FINISH, finished_at=timezone.now())
            else:
                record(job, status=BackupJob.Status.FAILED, error=INTERRUPTED, finished_at=timezone.now())
            schedule.finished(job)
        storage.refresh()


def heartbeat():
    BackupState.current()
    changes = {"worker_seen_at": timezone.now()}
    # C1.3: the messenger has no folders mounted and warns about the disk from these.
    try:
        disk = shutil.disk_usage(storage.root())
        changes.update(disk_total_bytes=disk.total, disk_free_bytes=disk.free)
    except OSError:
        pass
    BackupState.objects.filter(pk=1).update(**changes)


def run_forever(say=print):
    recover()
    say("backup 服務已啟動")
    beat = 0.0
    while True:
        close_old_connections()
        if time.monotonic() - beat >= HEARTBEAT_SECONDS:
            heartbeat()
            beat = time.monotonic()
        try:
            schedule.tick(say)
        except Exception:  # noqa: BLE001 - the jobs people ask for go on
            logger.exception("The backup schedule could not be checked.")
        job = claim()
        if job is None:
            time.sleep(POLL_SECONDS)
            continue
        say(f"開始工作 {job.pk}（{job.kind}）")
        execute(job)
        schedule.finished(job)
        say(f"工作 {job.pk}：{job.status} {job.name} {job.error}".rstrip())
