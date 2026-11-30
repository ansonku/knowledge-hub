import hashlib
import secrets
from datetime import timedelta

from django.db import transaction
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from rest_framework.decorators import api_view, authentication_classes, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle

from users.models import User
from users.permissions import CanReadLibrary, has_role

from . import htmlrun, storage
from .htmlrun import local_preview_enabled  # noqa: F401  (imported from here by views and hub.system)
from .models import ArticlePublication, Document, PreviewTicket, Version

TICKET_LIFETIME = timedelta(seconds=60)
PREVIEW_POLICY = "; ".join([
    "sandbox allow-scripts",
    "default-src 'none'",
    "script-src https: 'unsafe-inline'",
    "style-src https: 'unsafe-inline'",
    "img-src https: data: blob:",
    "font-src https: data:",
    "media-src https: data: blob:",
    "connect-src 'none'",
    "form-action 'none'",
    "base-uri 'none'",
    "object-src 'none'",
    "frame-src 'none'",
    "worker-src 'none'",
    "frame-ancestors 'self'",
])


def ticket_digest(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def issue_ticket(version_id, *, user=None, allow_historical=False, public=False):
    now = timezone.now()
    PreviewTicket.objects.filter(expires_at__lte=now).delete()
    token = secrets.token_urlsafe(32)
    PreviewTicket.objects.create(
        digest=ticket_digest(token), version_id=version_id, user=user, allow_historical=allow_historical,
        session_version=user.session_version if user else None, public=public, expires_at=now + TICKET_LIFETIME,
    )
    return Response({"url": reverse("html-preview", kwargs={"token": token})}, status=201)


@never_cache
@api_view(["POST"])
@permission_classes([CanReadLibrary])
def issue_preview(request, document_id, version_id=None):
    """The workspace: any version of a document the member may run (P27b: local development or both switches)."""
    document = get_object_or_404(Document, pk=document_id, format=Document.Format.HTML, is_trashed=False)
    if not htmlrun.member_can_run(request, document):
        raise Http404
    allow_historical = version_id is not None
    if version_id is not None:
        get_object_or_404(Version, pk=version_id, document=document)
    else:
        version_id = document.current_version_id
        if not version_id or str(version_id) != request.data.get("version"):
            return Response({"detail": "文件已有新版本，請重新載入。"}, status=409)
    return issue_ticket(version_id, user=request.user, allow_historical=allow_historical)


@never_cache
@api_view(["POST"])
@permission_classes([CanReadLibrary])
def issue_reader_run(request, document_id):
    """P27b: the member reading portal runs the current version, on request."""
    document = get_object_or_404(Document, pk=document_id, format=Document.Format.HTML, is_trashed=False)
    if not htmlrun.member_can_run(request, document) or not document.current_version_id:
        raise Http404
    return issue_ticket(document.current_version_id, user=request.user)


class PublicRunThrottle(SimpleRateThrottle):
    scope = "public_html_run"
    rate = "20/min"

    def get_cache_key(self, request, view):
        # Nginx overwrites X-Hub-Client-IP with the real peer address (CF-Connecting-IP behind cloudflared).
        address = request.META.get("HTTP_X_HUB_CLIENT_IP") or request.META.get("REMOTE_ADDR", "")
        return self.cache_format % {"scope": self.scope, "ident": address}


@never_cache
@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([PublicRunThrottle])
def issue_public_run(request, document_id):
    """P27b: a visitor runs a published article's published version, on request. The ticket names no one."""
    publication = get_object_or_404(
        ArticlePublication.objects.select_related("document"), document_id=document_id, document__is_trashed=False,
    )
    if not htmlrun.public_can_run(publication.document):
        raise Http404
    return issue_ticket(publication.version_id, public=True)


def ticket_allows(request, ticket):
    """Whether a ticket may still be used now. Every switch is checked again: turning one off stops new runs."""
    version = ticket.version
    document = version.document
    if document.format != Document.Format.HTML or document.is_trashed or version.path != f"versions/{document.id}/{version.id}":
        return False
    if ticket.public:
        publication = ArticlePublication.objects.filter(document=document).only("version_id").first()
        return publication is not None and publication.version_id == version.pk and htmlrun.public_can_run(document)
    return (
        ticket.user is not None
        and has_role(ticket.user, *User.Role.values)
        and ticket.user.session_version == ticket.session_version
        and (ticket.allow_historical or document.current_version_id == version.pk)
        and htmlrun.member_can_run(request, document)
    )


@never_cache
@require_GET
def html_preview(request, token):
    if len(token) != 43 or not token.isascii():
        raise Http404

    with transaction.atomic():
        ticket = (
            PreviewTicket.objects.select_related("version__document", "user")
            .defer("version__search_text")
            .select_for_update(of=("self",))
            .filter(pk=ticket_digest(token), expires_at__gt=timezone.now())
            .first()
        )
        if ticket is None:
            raise Http404
        allowed = ticket_allows(request, ticket)
        version = ticket.version
        ticket.delete()
    if not allowed:
        raise Http404

    file = storage.open_version(version, version.document_id)
    response = FileResponse(file, content_type="text/html; charset=utf-8")
    response["Content-Security-Policy"] = PREVIEW_POLICY
    response["Content-Disposition"] = "inline"
    response["Referrer-Policy"] = "no-referrer"
    response["X-Content-Type-Options"] = "nosniff"
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=(), fullscreen=()"
    return response
