"""The mistake notebook's API. Members read; Editors and Admins change; every member marks 學會了."""
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.cache import never_cache
from rest_framework import serializers, status
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from documents import images, search
from documents.serializers import DocumentSerializer, NewMarkdown
from documents.services import require_editor
from documents.views import ids_in_subtree
from users.lifecycle import audit
from users.models import User
from users.permissions import CanReadLibrary, IsAdmin, has_role

from . import hooks, services
from .models import MistakeItem, MistakeSettings

PAGE_SIZE = 24
WRITE_FIELDS = ("stars", "reason", "note")


# ---- What goes out --------------------------------------------------------------------------------------------
def item_payload(item, number=None):
    image = item.image
    return {
        "id": str(item.pk), "document": str(item.document_id), "number": number,
        "image": {"id": str(image.pk), "url": f"/api/images/{image.pk}/", "thumb": f"/api/images/{image.pk}/thumb/",
                  "width": image.width, "height": image.height},
        "rotation": item.rotation, "stars": item.stars, "learned": item.learned, "reason": item.reason,
        "note": item.note, "note_revision": item.note_revision, "created_at": item.created_at, "updated_at": item.updated_at,
    }


def answer(item, code=status.HTTP_200_OK):
    return Response(item_payload(item, services.numbered([item.document_id]).get(item.pk)), status=code)


# ---- What comes in --------------------------------------------------------------------------------------------
class ItemInput(serializers.Serializer):
    stars = serializers.IntegerField(min_value=0, max_value=5, required=False)
    reason = serializers.ChoiceField(MistakeItem.Reason.choices, allow_blank=True, required=False)
    note = serializers.CharField(max_length=services.MAX_NOTE, allow_blank=True, trim_whitespace=False, required=False)


class ItemChange(ItemInput):
    rotation = serializers.ChoiceField([0, 90, 180, 270], required=False)
    note_revision = serializers.IntegerField(min_value=0, required=False)

    def validate(self, data):
        if "note" in data and "note_revision" not in data:
            raise serializers.ValidationError({"note_revision": "請提供筆記的版本。"})
        return data


class LearnedInput(serializers.Serializer):
    learned = serializers.BooleanField()


class OrderInput(serializers.Serializer):
    items = serializers.ListField(child=serializers.UUIDField(), max_length=services.MAX_ITEMS)


class EnabledInput(serializers.Serializer):
    enabled = serializers.BooleanField()


class FindInput(serializers.Serializer):
    category = serializers.CharField(required=False)
    stars = serializers.IntegerField(min_value=0, max_value=5, default=0)
    unlearned = serializers.BooleanField(default=False)
    reason = serializers.ChoiceField(MistakeItem.Reason.choices, required=False)
    q = serializers.CharField(max_length=240, allow_blank=True, default="")
    page = serializers.IntegerField(min_value=1, max_value=1_000_000, default=1)


def checked(form, data):
    payload = form(data=data)
    payload.is_valid(raise_exception=True)
    return payload.validated_data


def photo_of(request):
    upload = request.FILES.get("file")
    if upload is None:
        raise ValidationError({"file": "請選擇照片。"})
    return upload


# ---- Members --------------------------------------------------------------------------------------------------
@never_cache
@api_view(["GET"])
@permission_classes([CanReadLibrary])
def overview(request):
    """Whether to show notebooks at all, and the choices the pages need."""
    return Response({
        "enabled": hooks.enabled(),
        "reasons": [{"value": value, "label": label} for value, label in MistakeItem.Reason.choices],
        "max_items": services.MAX_ITEMS, "max_note": services.MAX_NOTE,
    })


@never_cache
@api_view(["POST"])
@permission_classes([CanReadLibrary])
def new_notebook(request):
    require_editor(request.user)
    services.require_enabled()
    document = services.create_notebook(request.user, checked(NewMarkdown, request.data))
    return Response(DocumentSerializer(document).data, status=status.HTTP_201_CREATED)


@never_cache
@api_view(["GET"])
@permission_classes([CanReadLibrary])
def notebook(request, document_id):
    document = get_object_or_404(
        services.notebooks().select_related("category", "current_version__created_by", "cover_image").prefetch_related("tags"), pk=document_id)
    items = hooks.active_items().filter(document=document).select_related("image")
    payload = {
        "document": DocumentSerializer(document).data,
        "items": [item_payload(item, number) for number, item in enumerate(items, 1)],
    }
    if has_role(request.user, User.Role.ADMIN, User.Role.EDITOR):
        removed = services.removed_items().filter(document=document).select_related("image").order_by("-deleted_at", "pk")
        payload["removed"] = [{**item_payload(item), "until": item.deleted_at + services.KEEP_REMOVED} for item in removed]
    return Response(payload)


@never_cache
@api_view(["POST"])
@permission_classes([CanReadLibrary])
@throttle_classes([images.ImageUploadThrottle])
def new_item(request, document_id):
    require_editor(request.user)
    values = checked(ItemInput, {key: request.data[key] for key in WRITE_FIELDS if key in request.data})
    item = services.add_item(request.user, document_id, photo_of(request), values)
    images.collect_occasionally()
    return answer(item, status.HTTP_201_CREATED)


@never_cache
@api_view(["PUT"])
@permission_classes([CanReadLibrary])
def order(request, document_id):
    require_editor(request.user)
    services.reorder(request.user, document_id, checked(OrderInput, request.data)["items"])
    return Response(status=status.HTTP_204_NO_CONTENT)


@never_cache
@api_view(["GET", "PATCH", "DELETE"])
@permission_classes([CanReadLibrary])
def item_detail(request, item_id):
    if request.method == "GET":
        return answer(services.item_of(item_id))
    require_editor(request.user)
    if request.method == "DELETE":
        services.remove_item(request.user, item_id)
        return Response(status=status.HTTP_204_NO_CONTENT)
    try:
        return answer(services.change_item(request.user, item_id, checked(ItemChange, request.data)))
    except services.NoteConflict as conflict:
        item = conflict.item
        return Response({
            "detail": "筆記已經被別人改過。請確認後再存。",
            "item": item_payload(item, services.numbered([item.document_id]).get(item.pk)),
        }, status=status.HTTP_409_CONFLICT)


@never_cache
@api_view(["PUT"])
@permission_classes([CanReadLibrary])
def item_learned(request, item_id):
    return answer(services.set_learned(item_id, checked(LearnedInput, request.data)["learned"]))


@never_cache
@api_view(["POST"])
@permission_classes([CanReadLibrary])
@throttle_classes([images.ImageUploadThrottle])
def item_photo(request, item_id):
    require_editor(request.user)
    return answer(services.replace_photo(request.user, item_id, photo_of(request)))


@never_cache
@api_view(["POST"])
@permission_classes([CanReadLibrary])
def item_restore(request, item_id):
    require_editor(request.user)
    return answer(services.restore_item(request.user, item_id))


@never_cache
@api_view(["GET"])
@permission_classes([CanReadLibrary])
def find(request):
    """找錯題: questions from every notebook, the most important first."""
    services.require_enabled()
    data = checked(FindInput, {key: value for key, value in request.query_params.items() if value != ""})
    rows = hooks.active_items().filter(document__in=services.notebooks(), stars__gte=data["stars"])
    if category := data.get("category"):
        if category == "uncategorized":
            rows = rows.filter(document__category=None)
        else:
            rows = rows.filter(document__category__in=ids_in_subtree(serializers.UUIDField().run_validation(category)))
    if data["unlearned"]:
        rows = rows.filter(learned=False)
    if "reason" in data:
        rows = rows.filter(reason=data["reason"])
    for term in search.terms_of(data["q"]):
        rows = rows.filter(Q(note__icontains=term) | Q(document__title__icontains=term))
    start = (data["page"] - 1) * PAGE_SIZE
    page = list(rows.select_related("image", "document__category").order_by("-stars", "-created_at", "pk")[start:start + PAGE_SIZE])
    numbers = services.numbered({item.document_id for item in page})
    return Response({
        "count": rows.count(), "page": data["page"], "page_size": PAGE_SIZE,
        "results": [{
            **item_payload(item, numbers.get(item.pk)), "title": item.document.title,
            "category": item.document.category_id,
            "category_name": item.document.category.name if item.document.category_id else None,
        } for item in page],
    })


# ---- Admins ---------------------------------------------------------------------------------------------------
@never_cache
@api_view(["GET", "PUT"])
@permission_classes([IsAdmin])
def site_settings(request):
    """The switch. Off hides every notebook and keeps all of them."""
    if request.method == "PUT":
        value = checked(EnabledInput, request.data)["enabled"]
        with transaction.atomic():
            MistakeSettings.objects.get_or_create(pk=1)
            settings = MistakeSettings.objects.select_for_update().get(pk=1)
            if settings.enabled != value:
                settings.enabled, settings.updated_at, settings.updated_by = value, timezone.now(), request.user
                settings.save()
                audit("mistake_settings_updated", request.user, actor=request.user, mistakes={"from": not value, "to": value})
    return Response({"enabled": hooks.enabled()})
