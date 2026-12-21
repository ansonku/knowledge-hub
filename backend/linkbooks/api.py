"""The link books' API. Admins only: to anybody else, and while the switch is off, a book does not exist."""
from django.db import transaction
from django.db.models import Count, IntegerField, Q, Value
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.cache import never_cache
from rest_framework import serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from backups.api import confirm_identity
from documents import search as words
from documents.serializers import DocumentSerializer, NewMarkdown
from documents.views import ids_in_subtree
from users.lifecycle import audit
from users.models import User
from users.permissions import IsAdmin, has_role

from . import connections, hooks, oauth, services
from .models import LinkItem, LinkSettings

SEARCH_LIMIT = 20


class BookAdmin(IsAdmin):
    """404 instead of 403 for anybody who is not an admin. An admin who still has to set up two-factor is told so."""
    def has_permission(self, request, view):
        if not has_role(request.user, User.Role.ADMIN):
            raise Http404
        return super().has_permission(request, view)


# ---- What goes out ----------------------------------------------------------------------------------------------
def item_payload(item):
    return {
        "id": str(item.pk), "document": str(item.document_id), "group": str(item.group_id) if item.group_id else None,
        "title": item.title, "purpose": item.purpose, "url": item.url, "status": item.status, "starred": item.starred,
        "created_at": item.created_at, "updated_at": item.content_updated_at, "revision": item.revision,
        "connection": None if item.connection_id is None else {
            "id": str(item.connection_id), "name": item.connection.name, "tool": connections.tool_name(item.connection.client)},
        "previous": [{"url": row.url, "used_until": row.used_until} for row in item.previous.all()],
    }


def with_book(item):
    """For an answer about a link that may be in another book."""
    return {**item_payload(item), "book": item.document.title, "group_name": item.group.name if item.group_id else ""}


def twin_payload(twin):
    return {"state": twin["state"], "item": with_book(twin["item"])} if twin else {}


def answer(item, code=status.HTTP_200_OK):
    return Response(item_payload(item), status=code)


def answering(change, code=status.HTTP_200_OK):
    """Run a change to one link; an address that is kept already, or a link changed meanwhile, answers with what is there."""
    try:
        return answer(change(), code)
    except services.DuplicateLink as found:
        return Response({"detail": found.detail, "code": found.default_code, **twin_payload(found.twin)}, status=found.status_code)
    except services.LinkConflict as conflict:
        return Response({"detail": "這個連結已經被別人改過。請確認後再存。", "code": "link_changed", "item": item_payload(conflict.item)},
                        status=status.HTTP_409_CONFLICT)


# ---- What comes in ----------------------------------------------------------------------------------------------
class ItemInput(serializers.Serializer):
    # Addresses are checked in services.address, which can say what is wrong; the limits here only bound the work.
    url = serializers.CharField(max_length=4000)
    title = serializers.CharField(max_length=240)
    purpose = serializers.CharField(max_length=300, allow_blank=True, required=False)
    group = serializers.CharField(max_length=40, allow_blank=True, required=False)
    status = serializers.ChoiceField(LinkItem.Status.choices, required=False)
    starred = serializers.BooleanField(required=False)


class ItemChange(ItemInput):
    url = serializers.CharField(max_length=4000, required=False)
    title = serializers.CharField(max_length=240, required=False)
    document = serializers.UUIDField(required=False)
    connection = serializers.UUIDField(required=False, allow_null=True)
    revision = serializers.IntegerField(min_value=0, required=False)


class ManyRow(serializers.Serializer):
    id = serializers.UUIDField()
    group = serializers.CharField(max_length=40, allow_blank=True, required=False)
    status = serializers.ChoiceField(LinkItem.Status.choices, required=False)
    document = serializers.UUIDField(required=False)


class ManyInput(serializers.Serializer):
    items = serializers.ListField(child=ManyRow(), min_length=1, max_length=services.MAX_ITEMS)
    order = serializers.ListField(child=serializers.CharField(max_length=40), max_length=services.MAX_ITEMS, required=False)


class IdsInput(serializers.Serializer):
    ids = serializers.ListField(child=serializers.UUIDField(), min_length=1, max_length=2 * services.MAX_ITEMS)


class ImportRow(serializers.Serializer):
    url = serializers.CharField(max_length=4000, allow_blank=True)
    title = serializers.CharField(max_length=240, allow_blank=True)
    purpose = serializers.CharField(max_length=300, allow_blank=True, required=False)
    group = serializers.CharField(max_length=40, allow_blank=True, required=False)
    starred = serializers.BooleanField(required=False)


class ImportInput(serializers.Serializer):
    items = serializers.ListField(child=ImportRow(), min_length=1, max_length=services.MAX_IMPORT)


class CheckInput(serializers.Serializer):
    urls = serializers.ListField(child=serializers.CharField(max_length=4000, allow_blank=True), min_length=1, max_length=services.MAX_IMPORT)


class GroupInput(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField(max_length=40)


class GroupsInput(serializers.Serializer):
    groups = serializers.ListField(child=GroupInput(), max_length=services.MAX_ITEMS)


class EnabledInput(serializers.Serializer):
    enabled = serializers.BooleanField()


def checked(form, data):
    payload = form(data=data)
    payload.is_valid(raise_exception=True)
    return payload.validated_data


# ---- Books ------------------------------------------------------------------------------------------------------
@never_cache
@api_view(["GET", "POST"])
@permission_classes([BookAdmin])
def overview(request):
    """Whether to show books at all, and the choices the pages need; POST makes a book."""
    if request.method == "POST":
        services.require_enabled()
        document = services.create_book(request.user, checked(NewMarkdown, request.data))
        return Response(DocumentSerializer(document).data, status=status.HTTP_201_CREATED)
    return Response({
        "enabled": hooks.enabled(),
        "statuses": [{"value": value, "label": label} for value, label in LinkItem.Status.choices],
        "max_items": services.MAX_ITEMS, "max_import": services.MAX_IMPORT,
    })


@never_cache
@api_view(["GET"])
@permission_classes([BookAdmin])
def shelf(request):
    """Every book with its groups: where a link can be moved to."""
    services.require_enabled()
    groups = {}
    for group in services.groups_of(services.books(request.user)):
        groups.setdefault(group.document_id, []).append(group.name)
    return Response({"books": [
        {"id": str(pk), "title": title, "groups": groups.get(pk, [])}
        for pk, title in services.books(request.user).order_by("title", "pk").values_list("pk", "title")
    ]})


def group_rows(document):
    return [{"id": str(group.pk), "name": group.name} for group in services.groups_of([document])]


@never_cache
@api_view(["GET"])
@permission_classes([BookAdmin])
def book(request, document_id):
    rows = services.books(request.user).select_related("category", "current_version__created_by", "cover_image").prefetch_related("tags")
    document = get_object_or_404(rows, pk=document_id)
    removed = services.removed_items().filter(document=document).select_related("connection").prefetch_related("previous").order_by("-deleted_at", "pk")
    return Response({
        "document": DocumentSerializer(document).data, "groups": group_rows(document),
        "items": [item_payload(item) for item in hooks.active_items().filter(document=document).select_related("connection").prefetch_related("previous")],
        "removed": [{**item_payload(item), "until": item.deleted_at + services.KEEP_REMOVED} for item in removed],
    })


@never_cache
@api_view(["PUT"])
@permission_classes([BookAdmin])
def groups(request, document_id):
    services.arrange_groups(request.user, document_id, checked(GroupsInput, request.data)["groups"])
    return Response({"groups": group_rows(document_id)})


# ---- Links ------------------------------------------------------------------------------------------------------
@never_cache
@api_view(["POST"])
@permission_classes([BookAdmin])
def new_item(request, document_id):
    values = checked(ItemInput, request.data)
    return answering(lambda: services.add_item(request.user, document_id, values), status.HTTP_201_CREATED)


@never_cache
@api_view(["POST"])
@permission_classes([BookAdmin])
def check(request, document_id):
    """What would happen to these addresses. Saves nothing."""
    get_object_or_404(services.books(request.user), pk=document_id)
    rows = services.check(checked(CheckInput, request.data)["urls"])
    return Response({"results": [{**row, "item": with_book(row["item"]) if row.get("item") else None} for row in rows]})


@never_cache
@api_view(["POST"])
@permission_classes([BookAdmin])
def import_items(request, document_id):
    items = services.import_items(request.user, document_id, checked(ImportInput, request.data)["items"])
    return Response({"count": len(items)}, status=status.HTTP_201_CREATED)


@never_cache
@api_view(["POST"])
@permission_classes([BookAdmin])
def change_many(request):
    """Group, state and book of many links at once."""
    services.require_enabled()
    data = checked(ManyInput, request.data)
    return Response({"count": services.change_many(request.user, data["items"], data.get("order", ()))})


@never_cache
@api_view(["POST"])
@permission_classes([BookAdmin])
def remove_many(request):
    services.require_enabled()
    return Response({"count": services.remove_many(request.user, checked(IdsInput, request.data)["ids"])})


@never_cache
@api_view(["POST"])
@permission_classes([BookAdmin])
def restore_many(request):
    """`skipped`: titles of links that stay removed, since their address was added again."""
    services.require_enabled()
    count, skipped = services.restore_many(request.user, checked(IdsInput, request.data)["ids"])
    return Response({"count": count, "skipped": skipped})


@never_cache
@api_view(["GET", "PATCH", "DELETE"])
@permission_classes([BookAdmin])
def item_detail(request, item_id):
    if request.method == "GET":
        return answer(services.item_of(request.user, item_id))
    if request.method == "DELETE":
        services.remove_item(request.user, item_id)
        return Response(status=status.HTTP_204_NO_CONTENT)
    data = checked(ItemChange, request.data)
    return answering(lambda: services.change_item(request.user, item_id, data))


@never_cache
@api_view(["POST"])
@permission_classes([BookAdmin])
def item_restore(request, item_id):
    return answering(lambda: services.restore_item(request.user, item_id))


@never_cache
@api_view(["GET"])
@permission_classes([BookAdmin])
def search(request):
    """Links that have all the words, from every book or those in one collection (and below it). Those in use come
    first; then a word in the title counts most, and one in the name of the book least."""
    services.require_enabled()
    query = serializers.CharField(max_length=240, allow_blank=True).run_validation(request.query_params.get("q", ""))
    terms = words.terms_of(query)
    if not terms:
        return Response({"count": 0, "results": []})
    rows = hooks.active_items().filter(document__in=services.books(request.user))
    if category := request.query_params.get("category"):
        if category == "uncategorized":
            rows = rows.filter(document__category=None)
        else:
            rows = rows.filter(document__category__in=ids_in_subtree(serializers.UUIDField().run_validation(category)))
    score = Value(0, output_field=IntegerField())
    for term in terms:
        score = score + words.hit(Q(title__icontains=term), 8) + words.hit(Q(purpose__icontains=term), 3) + words.hit(Q(url__icontains=term), 1)
        rows = rows.filter(Q(title__icontains=term) | Q(purpose__icontains=term) | Q(url__icontains=term) | Q(document__title__icontains=term))
    in_use = Q(status=LinkItem.Status.ACTIVE)
    found = rows.select_related("document", "group", "connection").prefetch_related("previous").annotate(in_use=in_use, score=score).order_by("-in_use", "-score", "-content_updated_at", "pk")
    return Response({"count": rows.count(), "results": [with_book(item) for item in found[:SEARCH_LIMIT]]})


# ---- Connections of AI tools (docs/docs/LINK_CONNECT_PLAN.md) ------------------------------------------------------
class ConnectionChange(serializers.Serializer):
    name = serializers.CharField(max_length=40, required=False)
    books = serializers.ListField(child=serializers.UUIDField(), max_length=500, required=False)
    default_book = serializers.UUIDField(required=False)
    # Only asked for when books are added; checked by backups.api.confirm_identity.
    code = serializers.CharField(max_length=20, allow_blank=True, required=False)
    password = serializers.CharField(max_length=512, allow_blank=True, required=False, trim_whitespace=False)


def connections_payload(request):
    user = request.user
    rows = list(connections.of(user))
    links = {}
    for owner, book, count in hooks.active_items().filter(connection__in=rows).order_by().values_list("connection", "document").annotate(n=Count("pk")):
        links.setdefault(owner, {})[str(book)] = count
    signed_in, open_books = connections.signed_in(rows), dict(services.books(user).values_list("pk", "title"))
    return {"max": connections.MAX, "commands": connections.commands(oauth.endpoint_url(request)), "connections": [{
        "id": str(row.pk), "name": row.name, "tool": connections.tool_name(row.client),
        "state": connections.state_of(row, signed_in),
        "books": [{"id": str(book.pk), "title": book.title} for book in row.books.all() if book.pk in open_books],
        "default_book": str(row.default_book_id) if row.default_book_id in open_books else None,
        # Books it may no longer use as well: what it added there is still its own.
        "links": sum(links.get(row.pk, {}).values()), "links_in": links.get(row.pk, {}),
        "last_used_at": row.last_used_at, "expires_at": row.expires_at, "created_at": row.created_at,
    } for row in rows]}


@never_cache
@api_view(["GET"])
@permission_classes([BookAdmin])
def connection_list(request):
    """The admin's own; nobody sees another person's."""
    services.require_enabled()
    return Response(connections_payload(request))


@never_cache
@api_view(["PATCH", "DELETE"])
@permission_classes([BookAdmin])
def connection_detail(request, connection_id):
    services.require_enabled()
    if request.method == "DELETE":
        connections.remove(request.user, connection_id)
    else:
        connections.change(request.user, connection_id, checked(ConnectionChange, request.data), lambda: confirm_identity(request))
    return Response(connections_payload(request))


@never_cache
@api_view(["POST"])
@permission_classes([BookAdmin])
def connection_stop(request, connection_id):
    services.require_enabled()
    connections.stop(request.user, connection_id)
    return Response(connections_payload(request))


# ---- The switch -------------------------------------------------------------------------------------------------
@never_cache
@api_view(["GET", "PUT"])
@permission_classes([IsAdmin])
def site_settings(request):
    """Off hides every book and keeps all of them."""
    if request.method == "PUT":
        value = checked(EnabledInput, request.data)["enabled"]
        with transaction.atomic():
            LinkSettings.objects.get_or_create(pk=1)
            settings = LinkSettings.objects.select_for_update().get(pk=1)
            if settings.enabled != value:
                settings.enabled, settings.updated_at, settings.updated_by = value, timezone.now(), request.user
                settings.save()
                audit("linkbook_settings_updated", request.user, actor=request.user, linkbooks={"from": not value, "to": value})
    return Response({"enabled": hooks.enabled()})
