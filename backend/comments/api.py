"""Comments on the public site (docs/docs/COMMENTS_PLAN.md, API › 公開).

Anyone may read what is published. A visitor also gets their own waiting comments (known by a cookie that is
only set once they comment), an admin every waiting one. Never in an answer: usernames, emails, member ids, the
visitor's token, or whether somebody else is trusted."""
from django.conf import settings as django_settings
from django.db.models import Exists, OuterRef, Q
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.views.decorators.cache import never_cache
from rest_framework import serializers, status
from rest_framework.decorators import api_view, parser_classes, permission_classes
from rest_framework.parsers import JSONParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from documents.publication import published_articles
from users.permissions import acts_as_admin

from . import guard, services
from .models import Comment, CommentSettings, Visitor

COOKIE = "hub_commenter"
COOKIE_PATH = "/api/public/"
COOKIE_SECONDS = 365 * 86400
PAGE_SIZE = 20
COLORS = 5


class PageQuery(serializers.Serializer):
    page = serializers.IntegerField(min_value=1, max_value=1000, required=False, default=1)


class CommentInput(serializers.Serializer):
    # Lengths are checked after cleaning (rules.py); these only keep nonsense out.
    text = serializers.CharField(max_length=5000, allow_blank=True, trim_whitespace=False)
    name = serializers.CharField(max_length=200, allow_blank=True, trim_whitespace=False, required=False, default="")
    reply_to = serializers.UUIDField(required=False, allow_null=True)
    token = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")
    # Not shown on the page: only a machine fills it in.
    subject = serializers.CharField(max_length=5000, allow_blank=True, required=False, default="")


class Reader:
    """Who is asking, and what that lets them see."""

    def __init__(self, request):
        self.user = request.user if request.user.is_authenticated else None
        self.moderator = self.user is not None and acts_as_admin(self.user)
        # Signed in, the account counts and not what this browser wrote before.
        self.visitor = None if self.user else services.find_visitor(request.COOKIES.get(COOKIE))
        self.settings = CommentSettings.current()
        self.site_name = services.site_name()

    def visible(self):
        shown = Q(status=Comment.Status.APPROVED)
        if self.moderator:
            shown = Q()
        elif self.visitor:
            shown |= Q(visitor=self.visitor)
        return shown & Q(deleted_at=None)

    def wrote(self, comment):
        if self.user:
            return comment.user_id == self.user.pk
        return self.visitor is not None and comment.visitor_id == self.visitor.pk

    def author(self, comment):
        return services.shown_author(comment, self.settings, self.site_name)

    def answered(self, comment):
        """Whom a reply answers; null when it answers the comment that starts the thread."""
        if comment.reply_to is None:
            return {"id": None, "name": None} if comment.reply_to_deleted else None
        if comment.reply_to.deleted_at:
            return {"id": None, "name": None}
        return {"id": str(comment.reply_to_id), "name": self.author(comment.reply_to)[0]}

    def row(self, comment):
        if comment.deleted_at:
            return {"id": str(comment.pk), "deleted": True}
        name, badge = self.author(comment)
        return {
            "id": str(comment.pk), "deleted": False, "name": name, "badge": badge, "color": color(comment.visitor),
            "created_at": comment.created_at, "text": comment.text, "reply_to": self.answered(comment),
            "mine": self.wrote(comment), "pending": comment.status == Comment.Status.PENDING,
        }


def color(visitor):
    """Tells two visitors with one nickname apart, most of the time. 0 for members."""
    return 1 + int(visitor.token_hash[:8], 16) % COLORS if visitor else 0


def published_document(document_id):
    return get_object_or_404(published_articles().select_related("document"), document_id=document_id).document


def threads(document, reader, page):
    rows = Comment.objects.filter(document=document).select_related("user", "visitor", "reply_to__user", "reply_to__visitor")
    replies = rows.filter(reader.visible(), parent__isnull=False)
    # A deleted first comment keeps its place while somebody can see a reply.
    roots = rows.filter(parent=None).filter(
        reader.visible() | Q(deleted_at__isnull=False) & Exists(replies.filter(parent=OuterRef("pk"))))
    start = (page - 1) * PAGE_SIZE
    shown = list(roots.order_by("-created_at", "-pk")[start:start + PAGE_SIZE + 1])
    more, shown = len(shown) > PAGE_SIZE, shown[:PAGE_SIZE]
    below = {}
    for reply in replies.filter(parent__in=[root.pk for root in shown]).order_by("created_at", "pk"):
        below.setdefault(reply.parent_id, []).append(reader.row(reply))
    return [{**reader.row(root), "replies": below.get(root.pk, [])} for root in shown], more


def comment_list(request, document):
    query = PageQuery(data=request.query_params)
    query.is_valid(raise_exception=True)
    reader = Reader(request)
    if not reader.settings.enabled:
        return Response({"enabled": False})
    rows, more = threads(document, reader, query.validated_data["page"])
    there = Comment.objects.filter(document=document, deleted_at=None)
    name, badge = services.shown_member(reader.user, reader.settings, reader.site_name) if reader.user else ("", "")
    return Response({
        "enabled": True, "open": services.is_open(document, reader.settings),
        "total": there.filter(status=Comment.Status.APPROVED).count(),
        "waiting": there.filter(status=Comment.Status.PENDING).count() if reader.moderator else 0,
        "moderator": reader.moderator,
        # How the next comment would be signed, and whether it would wait.
        "me": {"name": name, "badge": badge} if reader.user else None,
        "review": reader.user is None and services.needs_review(reader.settings, reader.visitor or Visitor(), False),
        "threads": rows, "more": more,
    })


def add(request, document):
    if not CommentSettings.current().enabled:
        raise Http404
    payload = CommentInput(data=request.data)
    payload.is_valid(raise_exception=True)
    data = payload.validated_data
    visitor_token = None
    if request.user.is_authenticated:
        comment = guard.submit_member(request.user, document.pk, data)
    else:
        comment, visitor_token = guard.submit(request, document.pk, data, request.COOKIES.get(COOKIE))
    # Read again, now with the visitor's cookie in mind.
    reader = Reader(request)
    reader.visitor = comment.visitor
    response = Response({"comment": reader.row(comment), "parent": str(comment.parent_id) if comment.parent_id else None},
                        status=status.HTTP_201_CREATED)
    if visitor_token:
        response.set_cookie(
            COOKIE, visitor_token, max_age=COOKIE_SECONDS, path=COOKIE_PATH, httponly=True, samesite="Lax",
            secure=django_settings.SESSION_COOKIE_SECURE)
    return response


@never_cache
@api_view(["GET", "POST"])
@permission_classes([AllowAny])
@parser_classes([JSONParser])
def comments(request, document_id):
    document = published_document(document_id)
    return add(request, document) if request.method == "POST" else comment_list(request, document)


@never_cache
@api_view(["POST"])
@permission_classes([AllowAny])
@parser_classes([JSONParser])
def token(request, document_id):
    """Asked for when somebody starts to write; sent along with the comment (visitors only)."""
    if not services.is_open(published_document(document_id), CommentSettings.current()):
        raise Http404
    return Response({"token": guard.issue_token(document_id), "least_seconds": guard.LEAST_SECONDS})


@never_cache
@api_view(["DELETE"])
@permission_classes([AllowAny])
def own_comment(request, comment_id):
    """Taking back one's own comment; this works even after comments were switched off."""
    if request.user.is_authenticated:
        deleted = services.delete([comment_id], request.user, author=request.user)
    else:
        visitor = services.find_visitor(request.COOKIES.get(COOKIE))
        deleted = services.delete([comment_id], visitor=visitor) if visitor else []
    if not deleted:
        raise Http404
    return Response(status=status.HTTP_204_NO_CONTENT)
