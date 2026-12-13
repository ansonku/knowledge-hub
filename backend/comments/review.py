"""What admins do with comments, and taking it back (docs/docs/COMMENTS_PLAN.md, API › 管理).

An action reports what it really changed: somebody else may have handled a comment first, on the site or in
Telegram. Undo puts back only that, and only where nothing happened since. Times tell: every row an action
touches gets the same moment, so a later change shows."""
import secrets
from datetime import datetime

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from documents.models import Document
from users.lifecycle import audit

from . import services
from .models import Comment, CommentSettings, Visitor

UNDO_SECONDS = 600
UNDO_GONE = "已經不能復原了。"
COMMENT_ACTIONS = ("approve", "approve_trust", "delete", "delete_block")
VISITOR_ACTIONS = ("untrust", "unblock")
ACTIONS = (*COMMENT_ACTIONS, *VISITOR_ACTIONS)
# Titles kept in the audit trail; the number of documents is always right.
AUDIT_TITLES = 5


def lock_visitors(ids):
    """Their state before the action, locked always in the same order. Threads are locked before visitors."""
    return list(Visitor.objects.select_for_update().filter(pk__in=ids).order_by("pk"))


def before(visitors):
    return [{"id": item.pk, "trusted_at": stamp(item.trusted_at), "blocked_at": stamp(item.blocked_at)} for item in visitors]


def stamp(moment):
    return moment.isoformat() if moment else None


def moment(value):
    return datetime.fromisoformat(value) if value else None


def record(name, actor, comments, visitors, **more):
    """One entry for the whole batch: numbers and documents, never what a comment says or who wrote it."""
    titles = list(Document.objects.filter(pk__in={item.document_id for item in comments}).order_by("title", "pk").values_list("title", flat=True))
    audit(f"comments_{name}", actor, actor=actor, comments={
        "count": len(comments), "visitors": visitors, "documents": titles[:AUDIT_TITLES], "document_count": len(titles), **more})


@transaction.atomic
def act(action, ids, actor, *, waiting_only=False):
    """Returns {changed, skipped, visitors, undo}. `ids` are comments, or visitors for "untrust" and "unblock".

    With `waiting_only`, comments already published are left alone (a deletion takes those too otherwise)."""
    now, comments, changed = timezone.now(), [], []
    if action == "approve_trust" and CommentSettings.current().review != CommentSettings.Review.FIRST:
        action = "approve"  # trust has no say in the other settings, and must not wait there unseen
    if action in COMMENT_ACTIONS:
        wanted = ids
        if waiting_only:
            ids = list(services.live(ids).filter(status=Comment.Status.PENDING).values_list("pk", flat=True))
        if action in ("approve", "approve_trust"):
            comments = services.approve(ids, actor, now=now)
        else:
            comments = services.delete(ids, actor, now=now)
        visitors = {item.visitor_id for item in comments if item.visitor_id}
        if action == "approve_trust":
            changed = before(item for item in lock_visitors(visitors) if not item.trusted_at and not item.blocked_at)
            services.trust([item["id"] for item in changed], now)
        elif action == "delete_block":
            changed = before(item for item in lock_visitors(visitors) if not item.blocked_at)
            services.block([item["id"] for item in changed], now)
        done = len(comments)
    else:
        wanted = ids
        field = "trusted_at" if action == "untrust" else "blocked_at"
        changed = before(item for item in lock_visitors(ids) if getattr(item, field))
        (services.untrust if action == "untrust" else services.unblock)([item["id"] for item in changed])
        done = len(changed)
    undo = None
    if done:
        record(action, actor, comments, len(changed))
        undo = secrets.token_urlsafe(16)
        cache.set(undo_key(actor, undo), {
            "action": action, "at": stamp(now), "comments": [str(item.pk) for item in comments], "visitors": changed}, UNDO_SECONDS)
    return {"changed": done, "skipped": len(set(wanted)) - done, "visitors": len(changed), "undo": undo}


def undo_key(actor, code):
    return f"comments:undo:{actor.pk}:{code}"


def undo_comments(code, actor):
    """The comments an undo code of this admin is about."""
    return (cache.get(undo_key(actor, code)) or {}).get("comments", [])


@transaction.atomic
def undo(code, actor):
    """Take back one action of the same admin. Returns {changed, skipped}."""
    key = undo_key(actor, code)
    data = cache.get(key)
    # Whoever removes it does it: pressing twice undoes once.
    if data is None or not cache.delete(key):
        raise ValidationError({"detail": UNDO_GONE})
    action, at = data["action"], moment(data["at"])
    comments = []
    if data["comments"]:
        services.lock_threads(Comment.objects.filter(pk__in=data["comments"]).only("pk", "parent_id"))
        rows = Comment.objects.select_for_update().filter(pk__in=data["comments"]).order_by("pk")
        if action in ("approve", "approve_trust"):
            rows = rows.filter(status=Comment.Status.APPROVED, approved_at=at, deleted_at=None)
            # Somebody answered it: hiding it now would pull the ground from under the answer.
            below = Comment.objects.filter(deleted_at=None)
            answered = {*below.filter(parent__in=data["comments"]).values_list("parent_id", flat=True),
                        *below.filter(reply_to__in=data["comments"]).values_list("reply_to_id", flat=True)}
            comments = [item for item in rows if item.pk not in answered]
            values = {"status": Comment.Status.PENDING, "approved_at": None, "approved_by": None}
        else:
            comments = list(rows.filter(deleted_at=at))
            values = {"deleted_at": None, "deleted_by": None}
        Comment.objects.filter(pk__in=[item.pk for item in comments]).update(**values)
    visitors = undo_visitors(action, at, data["visitors"])
    if action in COMMENT_ACTIONS:
        done, wanted = len(comments), len(data["comments"])
    else:
        done, wanted = visitors, len(data["visitors"])
    if done or visitors:
        record("undone", actor, comments, visitors, action=action)
    return {"changed": done, "skipped": wanted - done}


def undo_visitors(action, at, changed):
    rows = {item.pk: item for item in lock_visitors([item["id"] for item in changed])}
    done = 0
    for item in changed:
        visitor = rows.get(item["id"])
        if visitor is None:
            continue
        now = {
            "approve_trust": visitor.trusted_at == at,
            "delete_block": visitor.blocked_at == at,
            "untrust": visitor.trusted_at is None and visitor.blocked_at is None,
            "unblock": visitor.blocked_at is None and visitor.trusted_at is None,
        }[action]
        if now:
            visitor.trusted_at, visitor.blocked_at = moment(item["trusted_at"]), moment(item["blocked_at"])
            visitor.save(update_fields=["trusted_at", "blocked_at"])
            done += 1
    return done
