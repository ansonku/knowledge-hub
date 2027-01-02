"""M7c R4: restore a backup from the first-run setup wizard, then take over one of its admin accounts.

Two proofs, because the database (and every session in it) is replaced half way:

1. Before: the setup code (always, even within the free hour: a restore brings back every account and
   document), or the one-time pass an admin received when resetting from the admin pages. Either grants a
   restore permit in this browser's session.
2. After: a takeover cookie set with the restore request. Only its hash travels, through the job into
   state/last-operation.json, which survives the restore. It is good once, for two hours, and only if that
   restore succeeded.
"""
import hashlib
import secrets
from datetime import datetime, timedelta

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from django.views.decorators.cache import never_cache
from rest_framework import serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from users import setup
from users.lifecycle import audit
from users.models import User

from . import state
from .api import PASS_COOKIE, queue_job, worker_online
from .models import BackupJob, BackupRecord, BackupState, Source

PERMIT_KEY = "setup_restore_permit_until"
PERMIT = timedelta(minutes=30)
TAKEOVER_COOKIE = "hub_takeover"
TAKEOVER_HOURS = 2


def digest(token):
    return hashlib.sha256((token or "").encode()).hexdigest()


def used(kind, hashed):
    return bool(cache.get(f"setup-{kind}-used:{hashed}"))


def use(kind, hashed):
    cache.set(f"setup-{kind}-used:{hashed}", True, 7 * 24 * 3600)


def matching(request, cookie, kind, operation):
    """The last operation when the cookie belongs to it, is unexpired and unused; otherwise None."""
    token = request.COOKIES.get(cookie)
    last = state.read(state.LAST_OPERATION)
    if not token or last is None or last.get("operation") != operation:
        return None
    hashed, expires = last.get(f"{kind}_hash"), last.get(f"{kind}_expires")
    if not hashed or hashed != digest(token) or used(kind, hashed):
        return None
    try:
        if datetime.fromisoformat(expires) < timezone.now():
            return None
    except (TypeError, ValueError):
        return None
    return last


def pass_valid(request):
    last = matching(request, PASS_COOKIE, "pass", "reset")
    return bool(last and last.get("status") == "done")


def use_pass(request):
    """A pass works once, for a new site or for restoring a backup."""
    use("pass", digest(request.COOKIES.get(PASS_COOKIE)))


def permitted(request):
    until = request.session.get(PERMIT_KEY)
    return bool(until) and timezone.now().timestamp() < until


def wizard_status(request):
    """For the wizard's status: whether restoring is possible here, and whether this browser may skip the code."""
    last = state.read(state.LAST_OPERATION) or {}
    return {
        "backups": BackupRecord.objects.count(),
        "worker_online": worker_online(BackupState.current()),
        "permitted": permitted(request),
        "pass": pass_valid(request),
        "reset_at": last.get("finished_at") if last.get("operation") == "reset" and last.get("status") == "done" else None,
    }


def require_pending():
    if not setup.pending():
        raise PermissionDenied({"detail": "首次設定已經完成。", "setup_done": True})


def require_permit(request):
    require_pending()
    if not permitted(request):
        raise PermissionDenied({"detail": "還原許可已過期，請重新輸入設定碼。", "permit_expired": True})


class CodeInput(serializers.Serializer):
    code = serializers.CharField(required=False, allow_blank=True, max_length=40)


@never_cache
@api_view(["POST"])
@permission_classes([AllowAny])
def restore_verify(request):
    """The setup code, or (no code given) the pass from an admin's reset in this browser."""
    require_pending()
    payload = CodeInput(data=request.data)
    payload.is_valid(raise_exception=True)
    code = payload.validated_data.get("code", "")
    if not code and pass_valid(request):
        use_pass(request)
    else:
        setup.check_setup_code(request, code)
    request.session[PERMIT_KEY] = (timezone.now() + PERMIT).timestamp()
    return Response({"permitted": True})


def record_data(record):
    return {
        "name": record.name, "kind": record.kind, "source": record.source, "created_at": record.created_at,
        "revision": record.revision[:7], "file_count": record.file_count, "file_bytes": record.file_bytes,
        "imported": None if record.imported_at is None else {"at": record.imported_at, "file": record.imported_from},
        "counts": None if record.members is None else {"members": record.members, "admins": record.admins, "documents": record.documents},
    }


@never_cache
@api_view(["GET"])
@permission_classes([AllowAny])
def restore_backups(request):
    require_permit(request)
    records = sorted(BackupRecord.objects.all(), key=lambda record: record.name[-15:], reverse=True)
    # The backup made by the reset that led here goes first.
    records.sort(key=lambda record: record.kind != "pre-reset")
    return Response({"backups": [record_data(record) for record in records],
                     "worker_online": worker_online(BackupState.current()), "revision": settings.HUB_REVISION[:7]})


class RestoreInput(serializers.Serializer):
    name = serializers.CharField(max_length=64)


@never_cache
@api_view(["POST"])
@permission_classes([AllowAny])
def restore_start(request):
    require_permit(request)
    payload = RestoreInput(data=request.data)
    payload.is_valid(raise_exception=True)
    record = BackupRecord.objects.filter(name=payload.validated_data["name"]).first()
    if record is None:
        raise ValidationError({"name": "找不到這份備份。"})
    token = secrets.token_urlsafe(32)
    queue_job(None, kind=BackupJob.Kind.RESTORE, name=record.name, source=Source.ADMIN, options={
        "actor": "首次設定精靈", "takeover_hash": digest(token),
        "takeover_expires": (timezone.now() + timedelta(hours=TAKEOVER_HOURS)).isoformat()})
    response = Response({"queued": True}, status=status.HTTP_202_ACCEPTED)
    response.set_cookie(TAKEOVER_COOKIE, token, max_age=TAKEOVER_HOURS * 3600, httponly=True, samesite="Lax",
                        secure=settings.PUBLIC_ORIGIN.startswith("https://"))
    return response


# ---- After the restore: take over an admin account ---------------------------------------------------
def takeover_last(request):
    return matching(request, TAKEOVER_COOKIE, "takeover", "restore")


def takeover_valid(request):
    last = takeover_last(request)
    return bool(last and last.get("status") == "done")


def admins():
    from allauth.mfa.models import Authenticator
    with_mfa = set(Authenticator.objects.values_list("user_id", flat=True))
    return [{"id": str(user.pk), "display_name": user.display_name or user.username, "username": user.username,
             "mfa": user.pk in with_mfa, "last_login": user.last_login}
            for user in User.objects.filter(role=User.Role.ADMIN, is_active=True).order_by("-last_login", "username")]


class TakeoverInput(serializers.Serializer):
    user = serializers.UUIDField()
    password = serializers.CharField(max_length=4096, trim_whitespace=False)
    reset_mfa = serializers.BooleanField(required=False, default=False)


@never_cache
@api_view(["GET", "POST"])
@permission_classes([AllowAny])
def takeover(request):
    last = takeover_last(request)
    if last is None:
        raise PermissionDenied({"detail": "沒有可以接手的還原，或接手的時限已過。", "takeover": False})
    if last.get("status") != "done":
        return Response({"failed": True, "error": last.get("error", ""), "undone": last.get("undone")})
    if request.method == "GET":
        return Response({"admins": admins(), "backup": last.get("backup"), "finished_at": last.get("finished_at"),
                         "mfa_cleared": bool(last.get("mfa_cleared")), "missing": last.get("missing", 0)})
    payload = TakeoverInput(data=request.data)
    payload.is_valid(raise_exception=True)
    data = payload.validated_data
    with transaction.atomic():
        user = User.objects.select_for_update().filter(pk=data["user"], role=User.Role.ADMIN, is_active=True).first()
        if user is None:
            raise ValidationError({"user": "請選擇備份裡的一位管理員。"})
        try:
            validate_password(data["password"], user)
        except DjangoValidationError as error:
            raise ValidationError({"password": error.messages}) from None
        user.set_password(data["password"])
        user.save(update_fields=["password", "updated_at"])
        if data["reset_mfa"]:
            from allauth.mfa.models import Authenticator
            Authenticator.objects.filter(user=user).delete()
        use("takeover", last["takeover_hash"])
        audit("setup_takeover", user, actor=user, backup=last.get("backup"), reset_mfa=data["reset_mfa"])
    response = Response({"done": True, "next": "/accounts/login/?next=/app/admin/maintenance/"})
    response.delete_cookie(TAKEOVER_COOKIE)
    return response

