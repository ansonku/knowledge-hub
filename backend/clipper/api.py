"""The web clipper's API: what the extension calls with its own token, and what an admin manages on the site.

The token opens only the first part, and nothing in the first part takes a browser's sign-in. No CORS headers are sent:
the extension has permission for the site, and no other page should read these."""
from allauth.idp.oidc.models import Token
from django.db import transaction
from django.db.models import Count
from django.http import Http404
from django.utils import timezone
from django.views.decorators.cache import never_cache
from rest_framework import serializers, status
from rest_framework.authentication import BaseAuthentication
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied, Throttled, ValidationError
from rest_framework.permissions import BasePermission
from rest_framework.response import Response

from documents import limits as sizes
from documents.models import Category, SiteSettings, Tag
from linkbooks import limits
from linkbooks.api import BookAdmin, EnabledInput, checked
from linkbooks.connections import signed_in, state_of
from users.lifecycle import audit
from users.permissions import IsAdmin, ensure_admin_mfa

from . import connections, hooks, services
from .models import ClipSettings

# Raise it when an older extension could no longer save.
MIN_VERSION = "0.2.0"
PER_HOUR = {"read": 600, "image": 2000, "save": 120}


# ---- The extension ----------------------------------------------------------------------------------------------
class ClipToken(BaseAuthentication):
    """`request.auth` is the connection."""
    def authenticate(self, request):
        kind, _, value = request.headers.get("Authorization", "").partition(" ")
        token = Token.objects.select_related("user").lookup(Token.Type.ACCESS_TOKEN, value.strip()) if kind.lower() == "bearer" and value else None
        connection = connections.live(token)
        if connection is None:
            raise AuthenticationFailed("需要重新登入。")
        return connection.user, connection

    def authenticate_header(self, request):
        return f'Bearer scope="{connections.SCOPE}"'


class MayClip(BasePermission):
    def has_permission(self, request, view):
        ensure_admin_mfa(request.user)
        if not hooks.enabled():
            raise PermissionDenied("網站的網頁剪藏目前是關閉的。")
        connections.note_use(request.auth)
        return True


def for_extension(*methods, counts):
    """A view for the extension's token, counted per connection under `counts`."""
    def wrap(view):
        def counted(request, *args, **kwargs):
            if not limits.allowed(f"clip-{counts}", request.auth.pk, PER_HOUR[counts], 3600):
                raise Throttled(detail="一小時內用了太多次，請晚點再試。")
            return view(request, *args, **kwargs)
        counted.__name__, counted.__doc__ = view.__name__, view.__doc__
        return never_cache(api_view(list(methods))(authentication_classes([ClipToken])(permission_classes([MayClip])(counted))))
    return wrap


class Address(serializers.Serializer):
    url = serializers.CharField(max_length=4000)


class Article(Address):
    title = serializers.CharField(max_length=240)
    markdown = serializers.CharField(trim_whitespace=False)
    category = serializers.PrimaryKeyRelatedField(queryset=Category.objects.all(), allow_null=True, required=False)
    tags = serializers.PrimaryKeyRelatedField(queryset=Tag.objects.all(), many=True, required=False)
    author = serializers.CharField(max_length=100, allow_blank=True, required=False)
    published_on = serializers.DateField(allow_null=True, required=False)
    # The person was told that the address was clipped before, and wants another copy.
    again = serializers.BooleanField(default=False)


@for_extension("GET", counts="read")
def options(request):
    """What the extension's window needs before saving."""
    return Response({
        "connection": {"name": request.auth.name, "expires_at": request.auth.expires_at}, "min_version": MIN_VERSION,
        "site_name": SiteSettings.current().name,
        "categories": list(Category.objects.values("id", "name", "parent")), "tags": list(Tag.objects.order_by("name").values("id", "name")),
        "max_images": services.MAX_IMAGES, "image_bytes": sizes.max_bytes("image"), "markdown_bytes": sizes.max_bytes("markdown"),
    })


@for_extension("POST", counts="read")
def check(request):
    """POST, so that the address a person reads stays out of the server's logs."""
    return Response({"clipped": services.clipped_before(request.user, services.address(checked(Address, request.data)["url"]))})


@for_extension("POST", counts="save")
def new_draft(request):
    return Response({"id": str(services.begin(request.auth).pk)}, status=status.HTTP_201_CREATED)


@for_extension("DELETE", counts="read")
def draft(request, draft_id):
    services.cancel(request.auth, draft_id)
    return Response(status=status.HTTP_204_NO_CONTENT)


@for_extension("POST", counts="image")
def draft_image(request, draft_id):
    upload = request.FILES.get("file")
    if upload is None:
        raise ValidationError({"file": "請選擇圖片。"})
    return Response({"id": str(services.add_image(request.auth, draft_id, upload).pk)}, status=status.HTTP_201_CREATED)


@for_extension("POST", counts="read")
def finish(request, draft_id):
    document, new = services.finish(request.user, request.auth, draft_id, checked(Article, request.data))
    return Response({"id": str(document.pk), "title": document.title, "category_name": document.category.name if document.category_id else None},
                    status=status.HTTP_201_CREATED if new else status.HTTP_200_OK)


# ---- The site ---------------------------------------------------------------------------------------------------
def connections_payload(user):
    rows = list(connections.of(user).annotate(count=Count("articles")))
    active = signed_in(rows)
    return {"max": connections.MAX, "connections": [{
        "id": str(row.pk), "name": row.name, "tool": connections.tool_name(row.client), "state": state_of(row, active), "articles": row.count,
        "last_used_at": row.last_used_at, "expires_at": row.expires_at, "created_at": row.created_at} for row in rows]}


def require_enabled():
    if not hooks.enabled():
        raise Http404


@never_cache
@api_view(["GET"])
@permission_classes([BookAdmin])
def connection_list(request):
    """The admin's own; nobody sees another person's."""
    require_enabled()
    return Response(connections_payload(request.user))


@never_cache
@api_view(["DELETE"])
@permission_classes([BookAdmin])
def connection_detail(request, connection_id):
    require_enabled()
    connections.remove(request.user, connection_id)
    return Response(connections_payload(request.user))


@never_cache
@api_view(["POST"])
@permission_classes([BookAdmin])
def connection_stop(request, connection_id):
    require_enabled()
    connections.stop(request.user, connection_id)
    return Response(connections_payload(request.user))


@never_cache
@api_view(["GET", "PUT"])
@permission_classes([IsAdmin])
def site_settings(request):
    """Off stops every connection from saving; articles stay as they are."""
    if request.method == "PUT":
        value = checked(EnabledInput, request.data)["enabled"]
        with transaction.atomic():
            ClipSettings.objects.get_or_create(pk=1)
            settings = ClipSettings.objects.select_for_update().get(pk=1)
            if settings.enabled != value:
                settings.enabled, settings.updated_at, settings.updated_by = value, timezone.now(), request.user
                settings.save()
                audit("clipper_settings_updated", request.user, actor=request.user, clipper={"from": not value, "to": value})
    return Response({"enabled": hooks.enabled()})
