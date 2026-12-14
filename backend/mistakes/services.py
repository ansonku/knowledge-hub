"""Rules for questions in a notebook.

Locks are taken in one order: the notebook, then the question. Marking a question as learned takes only the question."""
import unicodedata
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import Max
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import APIException, ValidationError

from documents import images
from documents import services as documents
from documents.models import Document

from . import hooks
from .models import MistakeItem

# A removed question can come back for this long; then it goes for good, and its photo with it.
KEEP_REMOVED = timedelta(hours=24)
MAX_ITEMS = 500
MAX_NOTE = 5000

FULL = f"一份錯題本最多 {MAX_ITEMS} 題，請另外建立一份。"


class DuplicatePhoto(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_code = "duplicate_photo"
    default_detail = "這張照片已經在這份錯題本裡。"


class OrderChanged(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_code = "order_changed"
    default_detail = "題目已經有變動，請重新整理後再調整順序。"


class NoteConflict(Exception):
    """Somebody else changed the note meanwhile; `item` is the question as it is now."""

    def __init__(self, item):
        super().__init__()
        self.item = item


def notebooks():
    """Notebooks members can open: not in the trash, and none while the site has them off."""
    return documents.active_documents().filter(presentation=hooks.NOTEBOOK)


def require_enabled():
    if not hooks.enabled():
        raise Http404


def create_notebook(actor, data):
    require_enabled()
    return documents.create_markdown(actor, data, presentation=hooks.NOTEBOOK)


def locked_notebook(document_id):
    return get_object_or_404(notebooks().select_for_update(), pk=document_id)


def item_of(item_id, rows=None):
    return get_object_or_404((hooks.active_items() if rows is None else rows).filter(document__in=notebooks()), pk=item_id)


def touched(document):
    Document.objects.filter(pk=document.pk).update(updated_at=timezone.now())


def numbered(document_ids):
    """{question id: its number in its notebook}, counting from 1 without removed questions."""
    found, seen = {}, {}
    rows = hooks.active_items().filter(document__in=document_ids).order_by("document", "position", "created_at", "pk")
    for pk, document_id in rows.values_list("pk", "document_id"):
        seen[document_id] = found[pk] = seen.get(document_id, 0) + 1
    return found


def check_photo(image, *, besides=None):
    twin = hooks.active_items().filter(image=image).exclude(pk=besides).first()
    if twin:
        raise DuplicatePhoto(f"這張照片已經是第 {numbered([twin.document_id])[twin.pk]} 題。")


def check_room(document):
    if hooks.active_items().filter(document=document).count() >= MAX_ITEMS:
        raise ValidationError({"file": FULL})


def add_item(actor, document_id, upload, values):
    """One photo, one question, at the end."""
    documents.require_editor(actor)
    check_room(get_object_or_404(notebooks(), pk=document_id))  # before reading the photo
    # Saved on its own first. Should the rest fail, the usual cleanup takes the unused photo a day later.
    image, _ = images.add_image(actor, document_id, upload)
    try:
        with transaction.atomic():
            document = locked_notebook(document_id)
            check_room(document)
            check_photo(image)
            last = MistakeItem.objects.filter(document=document).aggregate(last=Max("position"))["last"]
            item = MistakeItem.objects.create(
                document=document, image=image, position=0 if last is None else last + 1, created_by=actor,
                stars=values.get("stars", 0), reason=values.get("reason", ""), note=clean_note(values.get("note", "")),
            )
            touched(document)
    except IntegrityError:
        raise DuplicatePhoto() from None
    return item


def clean_note(text):
    """The same form search words take, so that a note typed on another system is still found."""
    return unicodedata.normalize("NFC", text)


FIELDS = ("stars", "reason", "rotation")


@transaction.atomic
def change_item(actor, item_id, data):
    documents.require_editor(actor)
    found = item_of(item_id)
    document = locked_notebook(found.document_id)
    item = item_of(item_id, hooks.active_items().select_for_update(of=("self",)))
    changed = []
    if "note" in data:
        note = clean_note(data["note"])
        if note != item.note:
            if data["note_revision"] != item.note_revision:
                raise NoteConflict(item)
            item.note, item.note_revision = note, item.note_revision + 1
            changed += ["note", "note_revision"]
    for field in FIELDS:
        if field in data and data[field] != getattr(item, field):
            setattr(item, field, data[field])
            changed.append(field)
    if changed:
        item.save(update_fields=[*changed, "updated_at"])
        touched(document)
    return item


@transaction.atomic
def set_learned(item_id, learned):
    """Any member, Viewers too: children mark their own progress. The notebook does not count as updated."""
    item = item_of(item_id, hooks.active_items().select_for_update(of=("self",)))
    if item.learned != learned:
        item.learned = learned
        item.save(update_fields=["learned", "updated_at"])
    return item


def replace_photo(actor, item_id, upload):
    """Another photo for the same question. The cleanup takes the old one once nothing uses it."""
    documents.require_editor(actor)
    document_id = item_of(item_id).document_id
    image, _ = images.add_image(actor, document_id, upload)
    try:
        with transaction.atomic():
            document = locked_notebook(document_id)
            item = item_of(item_id, hooks.active_items().select_for_update(of=("self",)))
            if item.image_id != image.pk:
                check_photo(image, besides=item.pk)
                item.image, item.rotation = image, 0
                item.save(update_fields=["image", "rotation", "updated_at"])
                touched(document)
    except IntegrityError:
        raise DuplicatePhoto() from None
    return item


@transaction.atomic
def remove_item(actor, item_id):
    documents.require_editor(actor)
    document = locked_notebook(item_of(item_id).document_id)
    item = item_of(item_id, hooks.active_items().select_for_update(of=("self",)))
    item.deleted_at = timezone.now()
    item.save(update_fields=["deleted_at", "updated_at"])
    touched(document)
    return item


def removed_items():
    """Removed, and still able to come back."""
    return MistakeItem.objects.filter(deleted_at__gt=timezone.now() - KEEP_REMOVED)


@transaction.atomic
def restore_item(actor, item_id):
    documents.require_editor(actor)
    document = locked_notebook(item_of(item_id, removed_items()).document_id)
    item = item_of(item_id, removed_items().select_for_update(of=("self",)))
    check_room(document)
    check_photo(item.image)
    item.deleted_at = None
    item.save(update_fields=["deleted_at", "updated_at"])
    touched(document)
    return item


@transaction.atomic
def reorder(actor, document_id, ids):
    """`ids` is every question in its new order; if somebody added or removed one meanwhile, nothing changes."""
    documents.require_editor(actor)
    document = locked_notebook(document_id)
    items = {item.pk: item for item in hooks.active_items().filter(document=document).select_for_update(of=("self",)).order_by("pk")}
    if len(ids) != len(items) or set(ids) != set(items):
        raise OrderChanged()
    moved = []
    for position, pk in enumerate(ids):
        if items[pk].position != position:
            items[pk].position = position
            moved.append(items[pk])
    if moved:
        MistakeItem.objects.bulk_update(moved, ["position"])
        touched(document)


def purge(now=None):
    """Questions removed a day ago and more. Runs before every photo cleanup, which then takes their photos."""
    _, deleted = MistakeItem.objects.filter(deleted_at__lte=(now or timezone.now()) - KEEP_REMOVED).delete()
    return deleted.get("mistakes.MistakeItem", 0)
