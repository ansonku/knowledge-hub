"""Reviewing comments and their settings, for admins (docs/docs/COMMENTS_PLAN.md, API › 管理)."""
from datetime import timedelta

from django.db import transaction
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.cache import never_cache
from rest_framework import serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from documents import activity
from documents.publication import published_articles
from documents.services import active_documents
from messaging import notify
from messaging.comments import EVENT as TELEGRAM_EVENT
from messaging.models import TelegramLink
from users.lifecycle import audit
from users.permissions import IsAdmin

from . import api, guard, review, rules, services
from .models import BlockedCount, Comment, CommentSettings, Visitor

PAGE_SIZE = 50
MAX_ACTION = 200
EXCERPT = 60
MAX_WORDS, MAX_WORD = 200, 50
GONE = "這則留言已經被刪除了，請重新整理。"


# ---- lists ------------------------------------------------------------------------------------------------
class ListQuery(serializers.Serializer):
    tab = serializers.ChoiceField(["pending", "approved", "trusted", "blocked"], required=False, default="pending")
    page = serializers.IntegerField(min_value=1, max_value=1000, required=False, default=1)


def listed(state):
    """Comments of documents in the recycle bin come back with the document."""
    return Comment.objects.filter(status=state, deleted_at=None, document__is_trashed=False)


def counts():
    return {
        "pending": listed(Comment.Status.PENDING).count(), "approved": listed(Comment.Status.APPROVED).count(),
        "trusted": Visitor.objects.filter(trusted_at__isnull=False).count(),
        "blocked": Visitor.objects.filter(blocked_at__isnull=False).count(),
    }


def turned_away():
    """In the last 24 hours, as near as counts by the hour can tell."""
    return BlockedCount.objects.filter(hour__gt=timezone.now() - timedelta(hours=24)).aggregate(total=Sum("count"))["total"] or 0


def comment_row(comment, settings, site_name, published):
    name, badge = services.shown_author(comment, settings, site_name)
    target = comment.reply_to or (None if comment.reply_to_deleted else comment.parent)
    answers = None
    if comment.parent_id:
        gone = target is None or target.deleted_at
        answers = {"name": None, "text": None} if gone else {
            "name": services.shown_author(target, settings, site_name)[0], "text": excerpt(target.text)}
    user, visitor = comment.user, comment.visitor
    return {
        "id": str(comment.pk), "name": name, "badge": badge, "color": api.color(visitor), "text": comment.text,
        "has_link": comment.has_link, "created_at": comment.created_at, "pending": comment.status == Comment.Status.PENDING,
        "reply_to": answers,
        # Who it really is when the site name stands for the admins.
        "member": {"id": str(user.pk), "name": user.display_name or user.username} if user else None,
        "visitor": {"id": visitor.pk, "trusted": visitor.trusted_at is not None, "blocked": visitor.blocked_at is not None} if visitor else None,
        "document": {"id": str(comment.document_id), "title": comment.document.title,
                     "album": comment.document.presentation == "gallery", "published": comment.document_id in published},
    }


def excerpt(text):
    line = " ".join(text.split())
    return line if len(line) <= EXCERPT else f"{line[:EXCERPT]}…"


def visitor_row(visitor):
    return {
        "id": visitor.pk, "name": visitor.name, "color": api.color(visitor), "comments": visitor.shown,
        "since": visitor.trusted_at or visitor.blocked_at, "last_seen_at": visitor.last_seen_at,
    }


@never_cache
@api_view(["GET"])
@permission_classes([IsAdmin])
def comment_list(request):
    query = ListQuery(data=request.query_params)
    query.is_valid(raise_exception=True)
    tab, page = query.validated_data["tab"], query.validated_data["page"]
    start = (page - 1) * PAGE_SIZE
    settings = CommentSettings.current()
    if tab in ("pending", "approved"):
        rows = list(listed(tab).select_related(
            "document", "user", "visitor", "parent__user", "parent__visitor", "reply_to__user", "reply_to__visitor",
        ).order_by("-created_at", "-pk")[start:start + PAGE_SIZE + 1])
        published = set(published_articles().filter(document__in={row.document_id for row in rows}).values_list("document_id", flat=True))
        site_name = services.site_name()
        results = [comment_row(row, settings, site_name, published) for row in rows[:PAGE_SIZE]]
    else:
        field = f"{tab}_at"
        rows = list(Visitor.objects.filter(**{f"{field}__isnull": False}).annotate(
            shown=Count("comments", filter=Q(comments__status=Comment.Status.APPROVED, comments__deleted_at=None)),
        ).order_by(f"-{field}", "-pk")[start:start + PAGE_SIZE + 1])
        results = [visitor_row(row) for row in rows[:PAGE_SIZE]]
    return Response({
        "tab": tab, "page": page, "more": len(rows) > PAGE_SIZE, "results": results, "counts": counts(),
        "turned_away": turned_away(), "enabled": settings.enabled, "review": settings.review,
    })


@never_cache
@api_view(["GET"])
@permission_classes([IsAdmin])
def summary(request):
    return Response({"pending": listed(Comment.Status.PENDING).count()})


# ---- actions ----------------------------------------------------------------------------------------------
class ActionInput(serializers.Serializer):
    action = serializers.ChoiceField(review.ACTIONS)
    ids = serializers.ListField(min_length=1, max_length=MAX_ACTION)

    def validate(self, data):
        kind = serializers.IntegerField(min_value=1, max_value=2**63 - 1) if data["action"] in review.VISITOR_ACTIONS else serializers.UUIDField()
        try:
            data["ids"] = list(dict.fromkeys(kind.run_validation(item) for item in data["ids"]))
        except serializers.ValidationError:
            raise serializers.ValidationError({"ids": "選取的項目不正確，請重新整理。"}) from None
        return data


class UndoInput(serializers.Serializer):
    undo = serializers.CharField(max_length=64)


class ReplyInput(serializers.Serializer):
    text = serializers.CharField(max_length=5000, allow_blank=True, trim_whitespace=False)
    # When the comment still waits: whether its writer is trusted from now on, like "approve_trust".
    trust = serializers.BooleanField(required=False, default=False)


@never_cache
@api_view(["POST"])
@permission_classes([IsAdmin])
def actions(request):
    payload = ActionInput(data=request.data)
    payload.is_valid(raise_exception=True)
    data = payload.validated_data
    return Response({**review.act(data["action"], data["ids"], request.user), "counts": counts()})


@never_cache
@api_view(["POST"])
@permission_classes([IsAdmin])
def undo(request):
    payload = UndoInput(data=request.data)
    payload.is_valid(raise_exception=True)
    return Response({**review.undo(payload.validated_data["undo"], request.user), "counts": counts()})


@never_cache
@api_view(["POST"])
@permission_classes([IsAdmin])
@transaction.atomic
def reply(request, comment_id):
    """Answer a comment; one that still waits is approved with it, or neither happens."""
    payload = ReplyInput(data=request.data)
    payload.is_valid(raise_exception=True)
    target = Comment.objects.filter(pk=comment_id, deleted_at=None).first()
    if target is None:
        raise serializers.ValidationError({"detail": GONE})
    approved = 0
    if target.status == Comment.Status.PENDING:
        approved = review.act("approve_trust" if payload.validated_data["trust"] else "approve", [target.pk], request.user)["changed"]
    comment = guard.submit_member(request.user, target.document_id, {"text": payload.validated_data["text"], "reply_to": target.pk})
    return Response({"comment": api.Reader(request).row(comment), "parent": str(comment.parent_id), "approved": bool(approved)},
                    status=status.HTTP_201_CREATED)


# ---- settings ---------------------------------------------------------------------------------------------
class SettingsInput(serializers.ModelSerializer):
    blocked_words = serializers.CharField(max_length=MAX_WORDS * (MAX_WORD + 2), allow_blank=True)

    class Meta:
        model = CommentSettings
        fields = ["enabled", "review", "admin_name", "blocked_words", "per_10_minutes", "per_day", "pending_limit"]

    def validate_blocked_words(self, value):
        """One per line, without blanks and repeats, as typed."""
        words = {}
        for line in value.splitlines():
            if folded := rules.fold(line).strip():
                words.setdefault(folded, line.strip())
        if len(words) > MAX_WORDS:
            raise serializers.ValidationError(f"封鎖詞最多 {MAX_WORDS} 個。")
        if any(len(word) > MAX_WORD for word in words.values()):
            raise serializers.ValidationError(f"每個封鎖詞最多 {MAX_WORD} 個字。")
        return "\n".join(words.values())


def settings_payload(settings, user):
    return {
        **SettingsInput(settings).data,
        # How this admin's comments are signed either way, for the two choices.
        "names": {choice: services.shown_member(user, CommentSettings(admin_name=choice), services.site_name())[0]
                  for choice in CommentSettings.AdminName.values},
        # The same switch as on 系統 › 通知, and whether this admin would get anything.
        "telegram_notify": notify.enabled(TELEGRAM_EVENT),
        "telegram_linked": TelegramLink.objects.filter(user=user).exists(),
        "updated_at": settings.updated_at,
    }


@never_cache
@api_view(["GET", "PUT"])
@permission_classes([IsAdmin])
def site_settings(request):
    """PUT changes the fields that are sent; the page has two cards."""
    if request.method == "GET":
        return Response(settings_payload(CommentSettings.current(), request.user))
    with transaction.atomic():
        CommentSettings.current()
        settings = CommentSettings.objects.select_for_update().get(pk=1)
        payload = SettingsInput(settings, data=request.data, partial=True)
        payload.is_valid(raise_exception=True)
        notices = NotifyInput(data=request.data)
        notices.is_valid(raise_exception=True)
        changes = {}
        for field, value in payload.validated_data.items():
            old = getattr(settings, field)
            if old != value:
                # The words themselves stay out of the audit trail; their number is enough.
                changes[field] = {"from": len(old.splitlines()), "to": len(value.splitlines())} if field == "blocked_words" else {"from": old, "to": value}
                setattr(settings, field, value)
        if changes:
            settings.updated_at, settings.updated_by = timezone.now(), request.user
            settings.save()
            audit("comment_settings_updated", request.user, actor=request.user, comment_settings=changes)
        wanted = notices.validated_data.get("telegram_notify")
        if wanted is not None and wanted != notify.enabled(TELEGRAM_EVENT):
            notify.switch(request.user, {TELEGRAM_EVENT: wanted})
    return Response(settings_payload(settings, request.user))


class NotifyInput(serializers.Serializer):
    telegram_notify = serializers.BooleanField(required=False)


class SwitchInput(serializers.Serializer):
    comments_enabled = serializers.BooleanField()


@never_cache
@api_view(["PUT"])
@permission_classes([IsAdmin])
def document_switch(request, document_id):
    """Whether one article takes new comments. At once, without a new version; the document does not count as updated."""
    payload = SwitchInput(data=request.data)
    payload.is_valid(raise_exception=True)
    value = payload.validated_data["comments_enabled"]
    with transaction.atomic():
        document = get_object_or_404(active_documents().select_for_update(), pk=document_id)
        if document.comments_enabled != value:
            activity.record(document.pk, request.user, activity.Action.METADATA,
                            comments_enabled={"from": document.comments_enabled, "to": value})
            document.comments_enabled = value
            document.save(update_fields=["comments_enabled"])
    return Response({"comments_enabled": document.comments_enabled, "comments_site_enabled": CommentSettings.current().enabled})
