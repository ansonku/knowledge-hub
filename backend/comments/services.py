"""Adding, reviewing and deleting comments (docs/docs/COMMENTS_PLAN.md).

Everything that changes a thread locks the comment that starts it first, so a reply, a deletion and the clean-up
cannot cross. Who may call what is the API's business; these functions keep the rules between the rows."""
import hashlib
import secrets
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import NotFound, ValidationError

from documents.models import SiteSettings
from documents.publication import published_articles
from users.models import User

from . import rules
from .models import BlockedCount, Comment, CommentSettings, Visitor

# A deleted comment can be brought back until then; afterwards its content is gone.
PURGE_AFTER = timedelta(hours=24)
FORGET_VISITOR_AFTER = timedelta(days=90)
KEEP_COUNTS = timedelta(days=30)
CLOSED = "這裡目前不能留言。"
REFUSED = "無法送出，請重新整理後再試。"
REPLY_GONE = "要回覆的留言已經不在了，請重新整理。"


# ---- visitors ---------------------------------------------------------------------------------------------
def hash_token(token):
    return hashlib.sha256(token.encode(errors="replace")).hexdigest()


def new_visitor(now=None):
    """A visitor and the token for its cookie. The token is not kept."""
    token = secrets.token_urlsafe(32)
    return Visitor.objects.create(token_hash=hash_token(token), last_seen_at=now or timezone.now()), token


def find_visitor(token):
    return Visitor.objects.filter(token_hash=hash_token(token)).first() if token else None


# ---- who is shown -----------------------------------------------------------------------------------------
def shown_author(comment, settings, site_name):
    """(name, badge) for the public site; badge is "admin", "member" or "".

    Never falls back to a username: that is what a member signs in with."""
    if comment.user is None:
        return (comment.visitor_name, "") if comment.visitor_id else ("成員", "member")
    return shown_member(comment.user, settings, site_name)


def shown_member(user, settings, site_name):
    if user.role == User.Role.ADMIN:
        if settings.admin_name == CommentSettings.AdminName.SITE:
            return site_name, "admin"
        return user.display_name.strip() or "管理員", "admin"
    return user.display_name.strip() or "成員", "member"


def site_name():
    return SiteSettings.current().name


# ---- adding -----------------------------------------------------------------------------------------------
def is_open(document, settings):
    return settings.enabled and document.comments_enabled


def needs_review(settings, visitor, has_link):
    """Only visitors' comments wait. One with a link always does."""
    if has_link or settings.review == CommentSettings.Review.EVERY:
        return True
    return settings.review == CommentSettings.Review.FIRST and visitor.trusted_at is None


def lock_threads(comments):
    """Lock the comments that start these comments' threads, always in the same order."""
    roots = sorted({comment.parent_id or comment.pk for comment in comments})
    return {root.pk: root for root in Comment.objects.select_for_update().filter(pk__in=roots).order_by("pk")}


def find_thread(document, reply_to):
    """(parent, reply_to) to store for an answer to the comment with this id."""
    target = Comment.objects.filter(pk=reply_to, document=document).first()
    if target is None:
        raise ValidationError({"reply_to": REPLY_GONE})
    root = lock_threads([target]).get(target.parent_id or target.pk)
    if root is not None:
        # Read again under the lock.
        target = Comment.objects.filter(
            pk=reply_to, document=document, status=Comment.Status.APPROVED, deleted_at=None).first()
    if root is None or target is None:
        raise ValidationError({"reply_to": REPLY_GONE})
    return root, (target if target.parent_id else None)


@transaction.atomic
def add_comment(document_id, text, *, user=None, visitor=None, name="", reply_to=None, now=None):
    """Add a comment by a member (user) or a visitor (visitor and a nickname)."""
    if (user is None) == (visitor is None):
        raise ValueError("A comment has one author: a member or a visitor.")
    now = now or timezone.now()
    publication = published_articles().select_related("document").filter(document_id=document_id).first()
    if publication is None:
        raise NotFound()
    document, settings = publication.document, CommentSettings.current()
    if not is_open(document, settings):
        raise ValidationError({"detail": CLOSED})
    text = rules.clean_text(text)
    links = rules.count_links(text)
    # The thread before the visitor, the order approve() takes them in.
    parent, answered = find_thread(document, reply_to) if reply_to else (None, None)
    pending = False
    if visitor is not None:
        visitor = Visitor.objects.select_for_update().get(pk=visitor.pk)
        if visitor.blocked_at:
            raise rules.Refused({"detail": REFUSED}, "blocked")
        name = rules.clean_name(name)
        rules.check_visitor_name(name)
        rules.check_words(settings, text, name)
        if links > rules.MAX_LINKS:
            raise rules.Refused({"text": f"留言最多只能放 {rules.MAX_LINKS} 個網址。"}, "links")
        pending = needs_review(settings, visitor, bool(links))
    comment = Comment.objects.create(
        document=document, parent=parent, reply_to=answered, user=user, visitor=visitor,
        visitor_name=name if visitor else "", text=text, text_hash=rules.text_hash(text), has_link=bool(links),
        status=Comment.Status.PENDING if pending else Comment.Status.APPROVED, approved_at=None if pending else now,
    )
    if visitor is not None:
        visitor.name, visitor.last_seen_at = name, now
        visitor.save(update_fields=["name", "last_seen_at"])
    return comment


# ---- reviewing --------------------------------------------------------------------------------------------
def live(ids):
    """Comments with these ids that are still there, their threads locked. Call inside a transaction."""
    lock_threads(Comment.objects.filter(pk__in=ids).only("pk", "parent_id"))
    return Comment.objects.select_for_update().filter(pk__in=ids, deleted_at=None).order_by("pk")


@transaction.atomic
def approve(ids, actor, *, trust=False, now=None):
    """Publish waiting comments; those already handled are left out. Returns the ones published."""
    now = now or timezone.now()
    comments = list(live(ids).filter(status=Comment.Status.PENDING))
    Comment.objects.filter(pk__in=[comment.pk for comment in comments]).update(
        status=Comment.Status.APPROVED, approved_at=now, approved_by=actor)
    if trust:
        Visitor.objects.filter(comments__in=comments, trusted_at=None, blocked_at=None).update(trusted_at=now)
    return comments


@transaction.atomic
def delete(ids, actor=None, *, visitor=None, author=None, now=None):
    """Hide comments at once (purge() clears them later). With `visitor` or `author`, only that person's own."""
    comments = live(ids)
    if visitor is not None:
        comments = comments.filter(visitor=visitor)
    if author is not None:
        comments = comments.filter(user=author)
    comments = list(comments)
    Comment.objects.filter(pk__in=[comment.pk for comment in comments]).update(deleted_at=now or timezone.now(), deleted_by=actor)
    return comments


def trust(visitor_ids, now=None):
    return Visitor.objects.filter(pk__in=visitor_ids, trusted_at=None, blocked_at=None).update(trusted_at=now or timezone.now())


def untrust(visitor_ids):
    return Visitor.objects.filter(pk__in=visitor_ids, trusted_at__isnull=False).update(trusted_at=None)


def block(visitor_ids, now=None):
    """Their published comments stay; trust goes."""
    return Visitor.objects.filter(pk__in=visitor_ids, blocked_at=None).update(blocked_at=now or timezone.now(), trusted_at=None)


def unblock(visitor_ids):
    return Visitor.objects.filter(pk__in=visitor_ids, blocked_at__isnull=False).update(blocked_at=None)


# ---- cleaning up ------------------------------------------------------------------------------------------
@transaction.atomic
def purge_thread(root_id, before):
    """Remove what was deleted before then. A deleted first comment keeps its place, emptied, while it has replies."""
    root = Comment.objects.select_for_update().filter(pk=root_id).first()
    if root is None:
        return 0
    old = list(Comment.objects.filter(parent=root, deleted_at__lt=before).values_list("pk", flat=True))
    Comment.objects.filter(reply_to__in=old).update(reply_to_deleted=True)
    Comment.objects.filter(pk__in=old).delete()
    cleared = len(old)
    if root.deleted_at and root.deleted_at < before:
        if not root.replies.exists():
            root.delete()
            cleared += 1
        elif root.text:
            Comment.objects.filter(pk=root.pk).update(
                text="", text_hash="", visitor_name="", has_link=False, user=None, visitor=None, approved_by=None, deleted_by=None)
            cleared += 1
    return cleared


def purge(now=None):
    """Clear comments deleted a day ago, then forget visitors nothing depends on. Returns how many comments."""
    now = now or timezone.now()
    before = now - PURGE_AFTER
    rows = Comment.objects.filter(deleted_at__lt=before).values_list("parent_id", "pk")
    cleared = sum(purge_thread(root, before) for root in sorted({parent or pk for parent, pk in rows}))
    Visitor.objects.filter(
        comments=None, trusted_at=None, blocked_at=None, last_seen_at__lt=now - FORGET_VISITOR_AFTER).delete()
    BlockedCount.objects.filter(hour__lt=now - KEEP_COUNTS).delete()
    return cleared
