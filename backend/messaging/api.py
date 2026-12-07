"""C1.4: 管理中心 › 系統 › 通知 (docs/docs/MESSAGING_PLAN.md, 管理中心：系統 › 通知). Admins only.

The token goes in and never comes back out: only its last four characters and the bot's name are shown."""
from datetime import timedelta

from django.db import transaction
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied, ValidationError as DjangoValidationError
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.cache import never_cache
from rest_framework import serializers
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from backups.api import confirm_identity, has_mfa
from users.lifecycle import audit
from users.models import User
from users.permissions import IsAdmin

from documents.models import Category, Document

from . import config, linking, notify, service, uploads
from .channels.telegram import Client, TelegramError
from .events import CATEGORIES, EVENTS
from .models import LinkCode, MessengerState, NotificationSettings, Outbox, TelegramConfig, TelegramLink

OFFLINE_AFTER = timedelta(minutes=2)
RECENT = 20


def messenger_online(state):
    return bool(state.seen_at and timezone.now() - state.seen_at < OFFLINE_AFTER)


def bot_state(token, state):
    """What the admin pages show: missing, undecryptable, ok, invalid (Telegram refused it) or error."""
    if token.state != "ok":
        return token.state
    return state.bot_status if state.bot_status in ("invalid", "error") else "ok"


def health():
    """For 系統狀態: warn when the messenger stopped, or a token is set but unusable."""
    token, state = config.current(), MessengerState.current()
    current = bot_state(token, state)
    return {
        "messenger_stopped": bool(state.seen_at) and not messenger_online(state),
        "bot_problem": current if current in ("undecryptable", "invalid") else None,
    }


def link_data(link):
    return None if link is None else {
        "display_name": link.display_name, "username": link.username, "linked_at": link.linked_at,
    }


def overview(user):
    token, state = config.current(), MessengerState.current()
    settings_row = NotificationSettings.current()
    links = {link.user_id: link for link in TelegramLink.objects.all()}
    admins = User.objects.filter(role=User.Role.ADMIN, is_active=True).order_by("date_joined")
    return {
        "bot": {
            "state": bot_state(token, state), "source": token.source, "tail": token.tail,
            "username": token.bot_username, "error": state.last_error if state.bot_status in ("invalid", "error") else "",
        },
        "messenger": {
            "online": messenger_online(state), "seen_at": state.seen_at,
            "pending": Outbox.objects.filter(status=Outbox.Status.PENDING).count(),
            "ignored": service.ignored_last_day(),
        },
        "admins": [
            {"id": admin.pk, "name": admin.display_name or admin.username, "me": admin.pk == user.pk,
             "link": link_data(links.get(admin.pk))}
            for admin in admins
        ],
        "categories": [{"key": key, "label": label} for key, label in CATEGORIES],
        "events": [
            {"key": event.key, "category": event.category, "label": event.label, "hint": event.hint,
             "default": event.default, "enabled": bool(settings_row.events.get(event.key, event.default))}
            for event in EVENTS.values()
        ],
        "include_own": settings_row.include_own,
        "recent": [
            {"id": row.id, "created_at": row.created_at, "summary": row.summary, "event": row.event,
             "label": EVENTS[row.event].label if row.event in EVENTS else SERVICE_LABELS.get(row.event, row.event),
             "status": row.status, "attempts": row.attempts, "error": row.error,
             "to": (row.user.display_name or row.user.username) if row.user else ""}
            for row in Outbox.objects.select_related("user").order_by("-created_at", "-pk")[:RECENT]
        ],
        "mfa": has_mfa(user),
        "uploads": uploads_data(),
    }


def category_paths():
    """Every collection with its full path, in the order of the sidebar."""
    children = {}
    for row in Category.objects.all():
        children.setdefault(row.parent_id, []).append(row)

    def walk(parent, prefix):
        for row in children.get(parent, []):
            name = f"{prefix}{row.name}"
            yield {"id": str(row.pk), "name": name}
            yield from walk(row.pk, f"{name} › ")
    return list(walk(None, ""))


def uploads_data():
    config_row = TelegramConfig.current()
    return {
        "enabled": config_row.uploads_enabled,
        "default_album": str(config_row.default_album_id) if uploads.usable(config_row.default_album) else None,
        "new_album_category": str(config_row.new_album_category_id) if config_row.new_album_category_id else None,
        "albums": [{"id": str(row.pk), "title": row.title} for row in uploads.albums()[:200]],
        "categories": category_paths(),
        "daily": uploads.DAILY, "max_mb": uploads.MAX_BYTES // (1024 * 1024), "collection": uploads.NEW_COLLECTION,
    }


SERVICE_LABELS = {"test": "測試通知", "linked": "綁定", "unlinked": "解除綁定", "relinked": "改綁",
                  "reply": "回覆", "stranger": "未綁定的帳號"}


@never_cache
@api_view(["GET"])
@permission_classes([IsAdmin])
def messaging(request):
    return Response(overview(request.user))


class TokenInput(serializers.Serializer):
    token = serializers.CharField(max_length=200)


@never_cache
@api_view(["PUT", "DELETE"])
@permission_classes([IsAdmin])
def token(request):
    if config.env_token():
        raise ValidationError({"detail": "Bot token 由 .env 的 TELEGRAM_BOT_TOKEN 設定，請在主機上修改。"})
    if request.method == "DELETE":
        confirm_identity(request)
        config.clear(request.user)
        return Response(overview(request.user))
    payload = TokenInput(data=request.data)
    payload.is_valid(raise_exception=True)
    try:
        value = config.check_format(payload.validated_data["token"])
    except DjangoValidationError as failure:
        raise ValidationError({"detail": failure.messages[0]}) from None
    confirm_identity(request)
    try:
        me = Client(value).get_me()
    except TelegramError as failure:
        detail = "Telegram 不接受這個 token，請確認是否複製完整，或在 @BotFather 用 /token 重新取得。" if failure.unauthorized \
            else f"現在無法連到 Telegram 確認 token：{failure.description or '請稍後再試'}"
        raise ValidationError({"detail": detail}) from None
    if not me.get("username"):
        raise ValidationError({"detail": "Telegram 沒有回傳 bot 的名稱，請稍後再試。"})
    removed = config.save(request.user, value, me["username"])
    result = overview(request.user)
    result["unlinked"] = len(removed)
    return Response(result)


@never_cache
@api_view(["POST", "DELETE"])
@permission_classes([IsAdmin])
def link(request):
    if request.method == "DELETE":
        linking.unlink(request.user, request.user)
        return Response(overview(request.user))
    if config.current().state != "ok" or not config.current().bot_username:
        raise ValidationError({"detail": "請先設定 Bot token。"})
    confirm_identity(request)
    try:
        code, entry = linking.create_code(request.user)
    except DjangoPermissionDenied as failure:
        raise ValidationError({"detail": str(failure)}) from None
    import segno
    url = linking.start_url(code)
    return Response({
        "id": entry.pk, "url": url, "expires_at": entry.expires_at,
        "qr": segno.make(url, error="m").svg_data_uri(scale=4, border=2, dark="#101828"),
    }, status=201)


@never_cache
@api_view(["GET"])
@permission_classes([IsAdmin])
def link_status(request, code_id):
    entry = get_object_or_404(LinkCode, pk=code_id, user=request.user)
    current = TelegramLink.objects.filter(user=request.user).first()
    if entry.used_at and current and current.telegram_user_id == entry.used_by_telegram_id:
        return Response({"status": "linked", "link": link_data(current)})
    if entry.used_at or entry.expires_at <= timezone.now():
        return Response({"status": "expired"})
    return Response({"status": "waiting", "expires_at": entry.expires_at})


class EventsInput(serializers.Serializer):
    events = serializers.DictField(child=serializers.BooleanField())
    include_own = serializers.BooleanField()


@never_cache
@api_view(["PUT"])
@permission_classes([IsAdmin])
@transaction.atomic
def events(request):
    payload = EventsInput(data=request.data)
    payload.is_valid(raise_exception=True)
    unknown = set(payload.validated_data["events"]) - set(EVENTS)
    if unknown:
        raise ValidationError({"detail": f"不認得的事件：{', '.join(sorted(unknown))}"})
    row = NotificationSettings.objects.select_for_update().get_or_create(pk=1)[0]
    before = {key: bool(row.events.get(key, event.default)) for key, event in EVENTS.items()}
    row.events = {**row.events, **payload.validated_data["events"]}
    row.include_own = payload.validated_data["include_own"]
    row.updated_at, row.updated_by = timezone.now(), request.user
    row.save()
    after = {key: bool(row.events.get(key, event.default)) for key, event in EVENTS.items()}
    changed = {key: after[key] for key in EVENTS if before[key] != after[key]}
    audit("notifications_updated", request.user, request.user, changed=changed, include_own=row.include_own)
    return Response(overview(request.user))


@never_cache
@api_view(["POST"])
@permission_classes([IsAdmin])
def test(request):
    if notify.send_test(request.user) is None:
        raise ValidationError({"detail": "請先綁定你的 Telegram。"})
    return Response(overview(request.user), status=201)


class UploadsInput(serializers.Serializer):
    enabled = serializers.BooleanField()
    default_album = serializers.UUIDField(allow_null=True)
    new_album_category = serializers.UUIDField(allow_null=True)


@never_cache
@api_view(["PUT"])
@permission_classes([IsAdmin])
@transaction.atomic
def uploads_settings(request):
    payload = UploadsInput(data=request.data)
    payload.is_valid(raise_exception=True)
    data = payload.validated_data
    album = None
    if data["default_album"]:
        album = uploads.usable(Document.objects.filter(pk=data["default_album"]).first())
        if album is None:
            raise ValidationError({"detail": "預設相簿只能選呈現方式是「相簿」的 Markdown 文件。"})
    category = None
    if data["new_album_category"]:
        category = Category.objects.filter(pk=data["new_album_category"]).first()
        if category is None:
            raise ValidationError({"detail": "找不到這個集合。"})
    row = TelegramConfig.objects.select_for_update().get_or_create(pk=1)[0]
    row.uploads_enabled, row.default_album, row.new_album_category = data["enabled"], album, category
    row.save(update_fields=["uploads_enabled", "default_album", "new_album_category"])
    audit("telegram_uploads_updated", request.user, request.user, enabled=row.uploads_enabled,
          default_album=album.title if album else "", collection=category.name if category else "")
    return Response(overview(request.user))
