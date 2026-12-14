"""F3: 管理中心 › 系統 › AI (docs/docs/AI_SERVICE_PLAN.md, 管理中心 › AI). Admins only."""
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.views.decorators.cache import never_cache
from rest_framework import serializers
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from backups.api import confirm_identity, has_mfa
from documents.models import Document, DocumentImage
from users.lifecycle import audit
from users.permissions import IsAdmin

from . import changes, operations, packages, service
from .client import Client, Refused, Unreachable
from .models import Face, FaceServiceState, FaceSettings, ImageFaceState, Person

OFFLINE_AFTER = timedelta(minutes=2)
RECENT_FOR_SPEED = 200
FAILED_SHOWN = 20


def service_online(state):
    return bool(state.seen_at and timezone.now() - state.seen_at < OFFLINE_AFTER)


def health():
    """For 系統狀態: warn when recognition is on but the faces service stopped or cannot reach the ai service."""
    settings, state = FaceSettings.current(), FaceServiceState.current()
    if not settings.enabled:
        return {"faces_stopped": False, "ai_problem": None}
    return {
        "faces_stopped": bool(state.seen_at) and not service_online(state),
        "ai_problem": state.ai_state if state.ai_state in ("unreachable", "model_missing") else None,
    }


def model_info(package):
    """What the ai service says about the package; None when it does not answer."""
    try:
        listed = Client().models()
    except (Unreachable, Refused):
        return None
    return next((row for row in listed.get("models", []) if row["name"] == package), None)


def progress():
    states = ImageFaceState.objects
    total = DocumentImage.objects.exclude(document__presentation=Document.Presentation.MISTAKES).count()
    done = states.filter(status=ImageFaceState.Status.DONE).count()
    failed = states.filter(status=ImageFaceState.Status.FAILED).count()
    retrying = states.filter(status=ImageFaceState.Status.RETRY).count()
    waiting = max(0, total - done - failed)
    recent = list(states.filter(status=ImageFaceState.Status.DONE, duration_ms__isnull=False)
                  .order_by("-processed_at").values_list("duration_ms", flat=True)[:RECENT_FOR_SPEED])
    average = sum(recent) / len(recent) if recent else None
    return {
        "images": total, "done": done, "failed": failed, "retrying": retrying, "waiting": waiting,
        "average_ms": round(average) if average else None,
        "remaining_seconds": round(waiting * average / 1000) if average and waiting else 0,
        "faces": Face.objects.count(),
        "unclear": Face.objects.filter(usable=False).count(),
        "people": Person.objects.count(),
        "suggested": Face.objects.filter(state=Face.State.SUGGESTED).count(),
        "failures": [
            {"image": str(row.image_id), "document": str(row.image.document_id), "title": row.image.document.title,
             "error": row.error, "at": row.processed_at}
            for row in states.filter(status=ImageFaceState.Status.FAILED).select_related("image__document")
            .order_by("-processed_at")[:FAILED_SHOWN]
        ],
    }


def overview(user):
    settings, state = FaceSettings.current(), FaceServiceState.current()
    package = packages.PACKAGES.get(settings.package, {})
    return {
        "settings": {
            "enabled": settings.enabled, "paused": settings.paused, "package": settings.package,
            "threshold": settings.threshold, "margin": settings.margin, "min_size": settings.min_size,
        },
        "service": {
            "online": service_online(state), "seen_at": state.seen_at, "ai_state": state.ai_state,
            "ai_detail": state.ai_detail, "memory_bytes": state.ai_memory_bytes, "loaded": state.ai_loaded,
        },
        "model": model_info(settings.package),
        "package": {"name": settings.package, "size": package.get("size"),
                    "detector": package.get("detector", ""), "recognizer": package.get("recognizer", "")},
        "limits": {"min_score": service.MIN_SCORE, "min_blur": service.MIN_BLUR, "max_yaw": service.MAX_YAW},
        "progress": progress(),
        "mfa": has_mfa(user),
    }


class SettingsInput(serializers.Serializer):
    enabled = serializers.BooleanField(required=False)
    paused = serializers.BooleanField(required=False)
    threshold = serializers.FloatField(required=False, min_value=0.3, max_value=0.8)
    margin = serializers.FloatField(required=False, min_value=0.0, max_value=0.2)
    min_size = serializers.IntegerField(required=False, min_value=20, max_value=400)


def recompute_usable(settings):
    """Which faces are clear enough follows min_size: store it again for every face."""
    clear = Q(score__gte=service.MIN_SCORE, size__gte=settings.min_size, blur__gte=service.MIN_BLUR,
              yaw__gte=-service.MAX_YAW, yaw__lte=service.MAX_YAW)
    Face.objects.filter(clear).exclude(usable=True).update(usable=True)
    Face.objects.exclude(clear).exclude(usable=False).update(usable=False)


@never_cache
@api_view(["GET", "PUT", "DELETE"])
@permission_classes([IsAdmin])
def faces_settings(request):
    if request.method == "GET":
        return Response(overview(request.user))
    if request.method == "DELETE":
        confirm_identity(request)
        operations.delete_all(request.user)
        return Response(overview(request.user))
    payload = SettingsInput(data=request.data)
    payload.is_valid(raise_exception=True)
    values = payload.validated_data
    with transaction.atomic():
        settings = FaceSettings.objects.select_for_update().get_or_create(pk=1)[0]
        before = {key: getattr(settings, key) for key in values}
        for key, value in values.items():
            setattr(settings, key, value)
        settings.updated_at, settings.updated_by = timezone.now(), request.user
        settings.save()
        changed = {key for key in values if before[key] != values[key]}
        if "min_size" in changed:
            recompute_usable(settings)
        # Suggestions follow the threshold, the margin and which faces are clear: the faces service loads again.
        if changed & {"threshold", "margin", "min_size"}:
            changes.reset()
        if "enabled" in changed:
            audit("face_recognition_enabled" if settings.enabled else "face_recognition_disabled", request.user, request.user)
        elif changed:
            audit("face_settings_updated", request.user, request.user, **{key: values[key] for key in changed})
    if settings.enabled and "enabled" in changed:
        start_download(settings.package)
    return Response(overview(request.user))


def start_download(package):
    try:
        Client().download(package)
    except Unreachable:
        raise ValidationError({"detail": "已開啟，但現在連不到 ai 服務，無法下載模型。請確認主機上的 ai 服務在執行（sudo ./start.sh）。"}) from None
    except Refused as failure:
        raise ValidationError({"detail": f"ai 服務無法下載模型：{failure}"}) from None


@never_cache
@api_view(["POST"])
@permission_classes([IsAdmin])
def download(request):
    start_download(FaceSettings.current().package)
    return Response(overview(request.user))


@never_cache
@api_view(["POST"])
@permission_classes([IsAdmin])
def reprocess(request):
    """全部重新處理 (scope "all") or 重試失敗的圖片 (scope "failed"). Named faces keep their names."""
    scope = serializers.ChoiceField(["all", "failed"]).run_validation(request.data.get("scope", "failed"))
    states = ImageFaceState.objects.all() if scope == "all" else ImageFaceState.objects.filter(status=ImageFaceState.Status.FAILED)
    count, _ = states.delete()
    if scope == "all":
        audit("face_reprocess_all", request.user, request.user, images=count)
    return Response(overview(request.user))
