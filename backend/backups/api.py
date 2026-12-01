"""M7a.2: the admin pages' view of backups (系統 › 維護與備份). Admin only.

The web app never touches BACKUP_ROOT: it reads the mirror the backup service keeps (BackupRecord, BackupState)
and queues jobs for it. Restoring is not offered here; the page shows the start.sh command instead.
"""
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.cache import never_cache
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.response import Response

from users.permissions import IsAdmin

from .models import BackupJob, BackupRecord, BackupState, Source
from .storage import KEEP

# The service writes a heartbeat every 15 seconds.
OFFLINE_AFTER = timedelta(minutes=2)
FAILURES_SHOWN = 10
ACTIVE = (BackupJob.Status.QUEUED, BackupJob.Status.RUNNING)


class BackupConflict(APIException):
    status_code = 409
    default_code = "backup_busy"


def worker_online(state):
    return bool(state.worker_seen_at and timezone.now() - state.worker_seen_at < OFFLINE_AFTER)


def health():
    """For the system status warnings: the last backup failed, or the service stopped answering."""
    state = BackupState.current()
    last = (BackupJob.objects.filter(kind=BackupJob.Kind.CREATE).exclude(status__in=ACTIVE)
            .order_by("-finished_at", "-pk").first())
    return {
        "last_failed": last.error if last and last.status == BackupJob.Status.FAILED else None,
        # Only once it has been seen: before the first start there is nothing to warn about yet.
        "worker_stopped": bool(state.worker_seen_at) and not worker_online(state),
    }


def person(user):
    return (user.display_name or user.username) if user else None


def job_data(job):
    return {
        "id": job.pk, "kind": job.kind, "status": job.status, "step": job.step, "name": job.name, "error": job.error,
        "requested_by": person(job.requested_by), "created_at": job.created_at, "finished_at": job.finished_at,
    }


def record_data(record):
    return {
        "name": record.name, "kind": record.kind, "source": record.source, "actor": record.actor,
        "created_at": record.created_at, "revision": record.revision[:7], "hub_version": record.hub_version,
        "db_bytes": record.db_bytes, "file_count": record.file_count, "file_bytes": record.file_bytes,
        "frees_bytes": record.frees_bytes, "mode": record.mode,
        "counts": None if record.members is None else {"members": record.members, "admins": record.admins, "documents": record.documents},
    }


def overview():
    state = BackupState.current()
    jobs = BackupJob.objects.select_related("requested_by")
    active = jobs.filter(status__in=ACTIVE).order_by("created_at").first()
    finished = jobs.exclude(status__in=ACTIVE).order_by("-finished_at", "-pk")
    last = finished.first()
    return {
        "backups": [record_data(record) for record in sorted(BackupRecord.objects.all(), key=lambda r: r.name[-15:], reverse=True)],
        "job": job_data(active) if active else None,
        "last_job": job_data(last) if last else None,
        "failures": [job_data(job) for job in finished.filter(kind=BackupJob.Kind.CREATE, status=BackupJob.Status.FAILED)[:FAILURES_SHOWN]],
        "state": {
            "scanned_at": state.scanned_at, "used_bytes": state.used_bytes, "disk_total_bytes": state.disk_total_bytes,
            "disk_free_bytes": state.disk_free_bytes, "worker_online": worker_online(state),
        },
        "keep": {"full": KEEP["full"], "pre_restore": KEEP["pre-restore"], "pre_reset": KEEP["pre-reset"]},
        "revision": settings.HUB_REVISION[:7],
    }


def queue(request, **fields):
    """One job at a time, and only while the backup service is there to pick it up."""
    if not worker_online(BackupState.current()):
        raise BackupConflict("backup 服務沒有在執行，無法備份或刪除。請在主機上執行 sudo ./start.sh。")
    with transaction.atomic():
        # Serialise concurrent requests on the state row.
        BackupState.objects.select_for_update().get(pk=1)
        if BackupJob.objects.filter(status__in=ACTIVE).exists():
            raise BackupConflict("已經有備份或刪除在進行，請等它完成。")
        BackupJob.objects.create(requested_by=request.user, source=Source.ADMIN, **fields)
    return Response(overview(), status=status.HTTP_202_ACCEPTED)


@never_cache
@api_view(["GET", "POST"])
@permission_classes([IsAdmin])
def backups(request):
    if request.method == "POST":
        return queue(request, kind=BackupJob.Kind.CREATE)
    return Response(overview())


@never_cache
@api_view(["DELETE"])
@permission_classes([IsAdmin])
def backup(request, name):
    record = get_object_or_404(BackupRecord, name=name)
    if request.data.get("confirm") != record.name:
        raise ValidationError({"confirm": "請輸入完整的備份名稱。"})
    return queue(request, kind=BackupJob.Kind.DELETE, name=record.name)


@never_cache
@api_view(["DELETE"])
@permission_classes([IsAdmin])
def failure(request, job_id):
    """Dismiss a failed backup from the list (nothing of it is on disk)."""
    job = get_object_or_404(BackupJob, pk=job_id, kind=BackupJob.Kind.CREATE, status=BackupJob.Status.FAILED)
    job.delete()
    return Response(overview())
