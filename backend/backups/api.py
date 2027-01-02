"""M7a.2: the admin pages' view of backups (系統 › 維護與備份). Admin only.

The web app never touches BACKUP_ROOT: it reads the mirror the backup service keeps (BackupRecord, BackupState)
and queues jobs for it. Restoring is not offered here; the page shows the start.sh command instead.
"""
import hashlib
import secrets
import shutil
from datetime import timedelta

from allauth.mfa.base.internal.flows import check_rate_limit
from allauth.mfa.models import Authenticator
from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.cache import never_cache
from rest_framework import serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import APIException, PermissionDenied, Throttled, ValidationError
from rest_framework.response import Response

from users.lifecycle import audit
from users.permissions import IsAdmin

from . import state
from .models import BackupJob, BackupRecord, BackupSchedule, BackupState, Source
from .schedule import overdue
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
        "overdue": overdue(BackupSchedule.current()),
    }


def person(user):
    return (user.display_name or user.username) if user else None


def job_data(job):
    return {
        "id": job.pk, "kind": job.kind, "source": job.source, "status": job.status, "step": job.step, "name": job.name, "error": job.error,
        "requested_by": person(job.requested_by), "created_at": job.created_at, "finished_at": job.finished_at,
    }


def record_data(record):
    return {
        "name": record.name, "kind": record.kind, "source": record.source, "actor": record.actor,
        "created_at": record.created_at, "revision": record.revision[:7], "hub_version": record.hub_version,
        "db_bytes": record.db_bytes, "file_count": record.file_count, "file_bytes": record.file_bytes,
        "frees_bytes": record.frees_bytes, "mode": record.mode,
        "imported": None if record.imported_at is None else {"at": record.imported_at, "file": record.imported_from},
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
        "last_operation": last_operation(),
        "schedule": schedule_data(BackupSchedule.current()),
    }


def schedule_data(row):
    return {
        "enabled": row.enabled, "every": row.every, "weekday": row.weekday, "day": row.day, "time": f"{row.time:%H:%M}",
        "keep": row.keep,
        "next_run_at": row.next_run_at if row.enabled else None, "utc_offset_minutes": row.utc_offset_minutes,
        "last_run_at": row.last_run_at, "last_outcome": row.last_outcome, "last_name": row.last_name, "retry_at": row.retry_at,
    }


def last_operation():
    """M7c: how the last restore or reset ended (state/last-operation.json), without what proves who may take over."""
    result = state.read(state.LAST_OPERATION)
    if result is None:
        return None
    return {key: value for key, value in result.items() if not key.startswith(("pass_", "takeover_"))}


def queue(request, **fields):
    return queue_job(request.user, **fields)


def queue_job(user, source=Source.ADMIN, **fields):
    """One job at a time, and only while the backup service is there to pick it up. Returns the job."""
    if not worker_online(BackupState.current()):
        raise BackupConflict("backup 服務沒有在執行，現在無法備份、刪除、還原或重設。請在主機上執行 sudo ./start.sh。")
    with transaction.atomic():
        # Serialise concurrent requests on the state row.
        BackupState.objects.select_for_update().get(pk=1)
        if BackupJob.objects.filter(status__in=ACTIVE).exists():
            raise BackupConflict("已經有備份、刪除、還原或重設在進行，請等它完成。")
        return BackupJob.objects.create(requested_by=user, source=source, **fields)


@never_cache
@api_view(["GET", "POST"])
@permission_classes([IsAdmin])
def backups(request):
    if request.method == "POST":
        queue(request, kind=BackupJob.Kind.CREATE)
        return Response(overview(), status=status.HTTP_202_ACCEPTED)
    return Response(overview())


@never_cache
@api_view(["DELETE"])
@permission_classes([IsAdmin])
def backup(request, name):
    record = get_object_or_404(BackupRecord, name=name)
    if request.data.get("confirm") != record.name:
        raise ValidationError({"confirm": "請輸入完整的備份名稱。"})
    queue(request, kind=BackupJob.Kind.DELETE, name=record.name)
    return Response(overview(), status=status.HTTP_202_ACCEPTED)


@never_cache
@api_view(["DELETE"])
@permission_classes([IsAdmin])
def failure(request, job_id):
    """Dismiss a failed backup from the list (nothing of it is on disk)."""
    job = get_object_or_404(BackupJob, pk=job_id, kind=BackupJob.Kind.CREATE, status=BackupJob.Status.FAILED)
    job.delete()
    return Response(overview())


class ScheduleInput(serializers.ModelSerializer):
    time = serializers.TimeField(format="%H:%M", input_formats=["%H:%M"])

    class Meta:
        model = BackupSchedule
        fields = ["enabled", "every", "weekday", "day", "time", "keep"]


@never_cache
@api_view(["PUT"])
@permission_classes([IsAdmin])
@transaction.atomic
def schedule(request):
    BackupSchedule.current()
    row = BackupSchedule.objects.select_for_update().get(pk=1)
    payload = ScheduleInput(row, data=request.data, partial=True)
    payload.is_valid(raise_exception=True)
    before = ScheduleInput(row).data
    for field, value in payload.validated_data.items():
        setattr(row, field, value)
    after = ScheduleInput(row).data
    changes = {field: {"from": before[field], "to": after[field]} for field in after if before[field] != after[field]}
    if changes:
        now = timezone.now()
        if "keep" in changes:
            extra = [record.name for record in sorted(
                BackupRecord.objects.filter(source=Source.SCHEDULE, imported_at=None), key=lambda r: r.name[-15:], reverse=True)][row.keep:]
            if extra and request.data.get("confirm_prune") != extra:
                return Response({"detail": f"會刪除 {len(extra)} 份較舊的自動備份，請先確認。", "prune": extra}, status=409)
            row.prune_now = bool(extra)
        row.updated_at, row.updated_by = now, request.user
        if changes.keys() - {"keep"}:
            # Counted from now, so a change never sets off a backup for a time already past.
            row.handled_until, row.next_run_at, row.retries, row.retry_at = now, None, 0, None
            row.last_ok_at = now
        row.save()
        audit("backup_schedule_updated", request.user, actor=request.user, backup_schedule=changes)
    return Response(overview())


# ---- M7c R3: restore and reset from the admin pages -----------------------------------------------------
PASS_COOKIE = "hub_setup_pass"
PASS_MINUTES = 30


def has_mfa(user):
    return Authenticator.objects.filter(user=user, type=Authenticator.Type.TOTP).exists()


def confirm_identity(request):
    confirm_user(request.user, request.data)


def confirm_user(user, data):
    """The authenticator code for an account with two-factor, otherwise the password. Recovery codes are not
    taken here. Failed attempts count towards the same limit as signing in with a code."""
    try:
        clear = check_rate_limit(user)
    except DjangoValidationError:
        raise Throttled(detail="嘗試次數太多，請稍後再試。") from None
    authenticator = Authenticator.objects.filter(user=user, type=Authenticator.Type.TOTP).first()
    if authenticator:
        code = "".join(str(data.get("code", "")).split())
        valid = bool(code) and authenticator.wrap().validate_code(code)
        message = "驗證碼不正確。"
    else:
        valid = user.check_password(str(data.get("password", "")))
        message = "密碼不正確。"
    if not valid:
        raise PermissionDenied({"detail": message, "identity": True})
    clear()


def site_name():
    from documents.models import SiteSettings
    return SiteSettings.current().name


def space():
    """Whether a backup fits before a reset (the same rule as backups.storage.space, seen from the web app)."""
    from hub.system import database_size
    try:
        free = shutil.disk_usage(settings.DOCUMENT_STORAGE).free
    except OSError:
        return None
    need = settings.UPLOAD_MIN_FREE_BYTES + (database_size() or 0)
    return {"free_bytes": free, "need_bytes": need, "enough": free >= need}


@never_cache
@api_view(["GET"])
@permission_classes([IsAdmin])
def site(request):
    """What the reset dialog needs: the name to type, which factor to ask for and whether a backup fits."""
    return Response({"site_name": site_name(), "mfa": has_mfa(request.user), "space": space(),
                     "worker_online": worker_online(BackupState.current())})


@never_cache
@api_view(["POST"])
@permission_classes([IsAdmin])
def restore(request, name):
    record = get_object_or_404(BackupRecord, name=name)
    if request.data.get("confirm") != record.name:
        raise ValidationError({"confirm": "請輸入完整的備份名稱。"})
    confirm_identity(request)
    queue(request, kind=BackupJob.Kind.RESTORE, name=record.name)
    return Response({"queued": True}, status=status.HTTP_202_ACCEPTED)


@never_cache
@api_view(["POST"])
@permission_classes([IsAdmin])
def reset(request):
    if request.data.get("confirm") != site_name():
        raise ValidationError({"confirm": "請輸入完整的網站名稱。"})
    skip = bool(request.data.get("skip_backup"))
    room = space()
    if room and not room["enough"] and not skip:
        raise BackupConflict("磁碟空間不夠先備份；要不備份直接重設，請勾選確認。")
    confirm_identity(request)
    # The person resetting may go through the setup wizard (a new site or a backup) without the setup code (R4): a one-time pass,
    # kept as a hash in state/last-operation.json since the database is about to be emptied.
    token = secrets.token_urlsafe(32)
    expires = timezone.now() + timedelta(minutes=PASS_MINUTES)
    queue(request, kind=BackupJob.Kind.RESET, options={
        "skip_backup": skip, "pass_hash": hashlib.sha256(token.encode()).hexdigest(), "pass_expires": expires.isoformat()})
    response = Response({"queued": True}, status=status.HTTP_202_ACCEPTED)
    response.set_cookie(PASS_COOKIE, token, max_age=PASS_MINUTES * 60, httponly=True, samesite="Lax",
                        secure=settings.PUBLIC_ORIGIN.startswith("https://"))
    return response
