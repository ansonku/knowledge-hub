"""Rules for the links in a book.

Every function takes the admin who asks and finds books through `books(actor)`, so nobody else gets anywhere.
Locks are taken in one order: the books (by id), then the link."""
import unicodedata
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import Max
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import APIException, ValidationError

from documents import services as documents
from documents.models import Document

from . import addresses, hooks
from .models import LinkConnection, LinkGroup, LinkItem, LinkPreviousUrl

# A removed link can come back for this long; then it goes for good.
KEEP_REMOVED = timedelta(hours=24)
MAX_ITEMS = 500
MAX_IMPORT = 200

FULL = f"一本最多 {MAX_ITEMS} 個連結，請另外建立一本。"


class DuplicateLink(APIException):
    """The address is kept already; `twin` says where (see `twin_of`)."""
    status_code = status.HTTP_409_CONFLICT
    default_code = "duplicate_link"
    default_detail = "這個網址已經存過了。"

    def __init__(self, twin=None):
        super().__init__()
        self.twin = twin


class LinkConflict(Exception):
    """Somebody else changed the link meanwhile; `item` is the link as it is now."""

    def __init__(self, item):
        super().__init__()
        self.item = item


class LinksChanged(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_code = "links_changed"
    default_detail = "有些連結已經被移除或搬走，全部都還沒有改。請重新整理後再試一次。"


class GroupsChanged(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_code = "groups_changed"
    default_detail = "分組已經有變動，請重新整理後再調整。"


# ---- Finding ----------------------------------------------------------------------------------------------------
def require_enabled():
    if not hooks.enabled():
        raise Http404


def books(actor):
    """Books this person can open: none unless they may act as an admin, and none while the site has them off."""
    return documents.active_documents(actor).filter(presentation=hooks.BOOK)


def locked_books(actor, *ids):
    """{id: book}, all of them or 404."""
    found = {book.pk: book for book in books(actor).select_for_update().filter(pk__in=ids).order_by("pk")}
    if set(ids) - set(found):
        raise Http404
    return found


def removed_items():
    """Removed, and still able to come back."""
    return LinkItem.objects.filter(deleted_at__gt=timezone.now() - KEEP_REMOVED)


def item_of(actor, item_id, rows=None):
    rows = hooks.active_items() if rows is None else rows
    return get_object_or_404(rows.filter(document__in=books(actor)), pk=item_id)


def groups_of(documents):
    """The groups people see: those with a link under them. One whose links are all removed waits out of sight."""
    return LinkGroup.objects.filter(document__in=documents, items__in=hooks.active_items()).distinct()


def twin_of(key, *, besides=None):
    """Where this address is kept: {"state": active | trashed | removed | previous, "item": …}, or None."""
    rows = LinkItem.objects.select_related("document", "group").exclude(pk=besides)
    if item := rows.filter(url_key=key, deleted_at=None).first():
        return {"state": "trashed" if item.document.is_trashed else "active", "item": item}
    removed = removed_items().select_related("document", "group").exclude(pk=besides).filter(url_key=key, document__is_trashed=False)
    if item := removed.order_by("-deleted_at").first():
        return {"state": "removed", "item": item}
    earlier = LinkPreviousUrl.objects.filter(url_key=key, item__deleted_at=None, item__document__is_trashed=False)
    if row := earlier.exclude(item=besides).select_related("item__document", "item__group").first():
        return {"state": "previous", "item": row.item}
    return None


# ---- What people type -------------------------------------------------------------------------------------------
def clean(text):
    """One line, in the form search words take, so that text typed on another system is still found."""
    return " ".join(unicodedata.normalize("NFC", text).split())


def address(value):
    try:
        return addresses.checked(value)
    except addresses.BadAddress as error:
        raise ValidationError({"url": str(error)}) from None


def title_of(value):
    if title := clean(value):
        return title
    raise ValidationError({"title": "請輸入標題。"})


# ---- Changing ---------------------------------------------------------------------------------------------------
def touched(*ids):
    Document.objects.filter(pk__in=ids).update(updated_at=timezone.now())


def group_named(document, name):
    """The group with this name in the book, made at the end when there is none; no name, no group."""
    name = clean(name)
    if not name:
        return None
    rows = LinkGroup.objects.filter(document=document)
    if found := rows.filter(name__iexact=name).first():
        return found
    last = rows.aggregate(last=Max("position"))["last"]
    return LinkGroup.objects.create(document=document, name=name, position=0 if last is None else last + 1)


def tidy(*ids):
    """Groups go with their last link. A removed link still holds its group, so that it comes back to it."""
    LinkGroup.objects.filter(document__in=ids, items=None).delete()


def check_room(document, more=1):
    if hooks.active_items().filter(document=document).count() + more > MAX_ITEMS:
        raise ValidationError({"detail": FULL})


def create_book(actor, data):
    require_enabled()
    return documents.create_markdown(actor, data, presentation=hooks.BOOK)


def new_item(actor, document, values, when):
    url = address(values["url"])
    return LinkItem(
        document=document, group=group_named(document, values.get("group", "")), title=title_of(values["title"]),
        purpose=clean(values.get("purpose", "")), url=url, url_key=addresses.key_of(url),
        status=values.get("status", LinkItem.Status.ACTIVE), starred=values.get("starred", False),
        created_by=actor, created_at=when, content_updated_at=when,
    )


def saved(item, **options):
    """Save, or say where the address is kept. The database decides, so two people adding it at once make one."""
    try:
        with transaction.atomic():
            item.save(**options)
    except IntegrityError:
        raise DuplicateLink(twin_of(item.url_key, besides=item.pk)) from None
    return item


@transaction.atomic
def add_item(actor, document_id, values):
    document = locked_books(actor, document_id)[document_id]
    purge()
    check_room(document)
    item = new_item(actor, document, values, timezone.now())
    twin = twin_of(item.url_key)
    if twin and twin["state"] != "previous":
        raise DuplicateLink(twin)
    saved(item, force_insert=True)
    touched(document_id)
    return item


def check(urls):
    """What would happen to each address, in order; nothing is saved."""
    seen, result = set(), []
    for value in urls:
        try:
            key = addresses.key_of(addresses.checked(value))
        except addresses.BadAddress as error:
            result.append({"url": value, "state": "invalid", "detail": str(error)})
            continue
        twin = twin_of(key)
        state = "repeated" if key in seen else twin["state"] if twin else "new"
        seen.add(key)
        result.append({"url": value, "state": state, "item": twin["item"] if twin else None})
    return result


@transaction.atomic
def import_items(actor, document_id, rows):
    """All of them, or none and what is wrong with each. The first line counts as the newest, so a list sorted by
    time reads in the order it was pasted."""
    document = locked_books(actor, document_id)[document_id]
    purge()
    check_room(document, len(rows))
    now, items, errors, seen = timezone.now(), [], [], set()
    for index, values in enumerate(rows):
        try:
            item = new_item(actor, document, values, now - timedelta(microseconds=index))
        except ValidationError as error:
            errors.append({"index": index, "detail": " ".join(str(text) for texts in error.detail.values() for text in texts)})
            continue
        twin = twin_of(item.url_key)
        if item.url_key in seen or twin and twin["state"] != "previous":
            errors.append({"index": index, "detail": DuplicateLink.default_detail})
        seen.add(item.url_key)
        items.append(item)
    if errors:
        raise ValidationError({"detail": "有些連結不能加入，全部都還沒有存。", "items": errors})
    try:
        with transaction.atomic():
            LinkItem.objects.bulk_create(items)
    except IntegrityError:
        raise DuplicateLink() from None
    touched(document_id)
    return items


CONTENT = ("title", "purpose", "url")


@transaction.atomic
def change_item(actor, item_id, data):
    source_id = item_of(actor, item_id).document_id
    target_id = data.get("document", source_id)
    found = locked_books(actor, *{source_id, target_id})
    item = item_of(actor, item_id, hooks.active_items().select_for_update(of=("self",)))
    if item.document_id != source_id:  # moved by somebody else between the two reads
        raise LinkConflict(item)
    old_url, old_key, old_group = item.url, item.url_key, item.group
    if "title" in data:
        item.title = title_of(data["title"])
    if "purpose" in data:
        item.purpose = clean(data["purpose"])
    if "url" in data:
        item.url = address(data["url"])
        item.url_key = addresses.key_of(item.url)
    before = LinkItem.objects.get(pk=item.pk)
    content = any(getattr(before, field) != getattr(item, field) for field in CONTENT)
    if content:
        if data.get("revision") != before.revision:
            raise LinkConflict(before)
        item.revision, item.content_updated_at = before.revision + 1, timezone.now()
    if target_id != source_id:
        check_room(found[target_id])
        item.document = found[target_id]
        item.group = group_named(item.document, old_group.name if old_group else "")
    if "group" in data:
        item.group = group_named(item.document, data["group"])
    for field in ("status", "starred"):
        if field in data:
            setattr(item, field, data[field])
    if "connection" in data and data["connection"] != item.connection_id:
        # Their own connections only: whoever takes a link over is told its title and address.
        mine = LinkConnection.objects.filter(user=actor, pk=data["connection"]).first()
        if data["connection"] and mine is None:
            raise ValidationError({"connection": "找不到這個連線。"})
        item.connection = mine
    if item.url_key != old_key:
        twin = twin_of(item.url_key, besides=item.pk)
        if twin and twin["state"] in ("active", "trashed"):
            raise DuplicateLink(twin)
    saved(item)
    if item.url_key != old_key:
        # Going back to an earlier address takes it off the list again.
        item.previous.filter(url_key=item.url_key).delete()
        LinkPreviousUrl.objects.create(item=item, url=old_url, url_key=old_key)
    tidy(source_id, target_id)
    if content or target_id != source_id:
        touched(source_id, target_id)
    return item


@transaction.atomic
def change_many(actor, rows, order=()):
    """Group, state and book of many links: all of them or none. Each row names its own link and values, so putting
    them back is one more call. A link that moves takes its group along, unless the row names another.

    `order`: the names of the groups in their order, for the books the links end up in. A group goes with its last
    link, so putting links back has to put the group where it was."""
    ids, sources = {row["id"] for row in rows}, {}
    if len(ids) != len(rows):
        raise ValidationError({"items": "同一個連結不能出現兩次。"})
    for pk, document_id in hooks.active_items().filter(pk__in=ids, document__in=books(actor)).values_list("pk", "document_id"):
        sources[pk] = document_id
    if len(sources) != len(ids):
        raise LinksChanged()
    targets = {row.get("document", sources[row["id"]]) for row in rows}
    found = locked_books(actor, *{*sources.values(), *targets})
    items = {item.pk: item for item in hooks.active_items().filter(pk__in=ids).select_related("group").select_for_update(of=("self",)).order_by("pk")}
    if {pk: item.document_id for pk, item in items.items()} != sources:  # removed or moved between the two reads
        raise LinksChanged()
    groups, moved = {}, set()
    for row in rows:
        item, target = items[row["id"]], row.get("document", sources[row["id"]])
        name = row.get("group", item.group.name if item.group_id else "")
        if target != item.document_id:
            moved |= {target, item.document_id}
            item.document = found[target]
        if "group" in row or target != sources[item.pk]:
            key = (target, clean(name).casefold())
            if key not in groups:
                groups[key] = group_named(found[target], name)
            item.group = groups[key]
        item.status = row.get("status", item.status)
    LinkItem.objects.bulk_update(items.values(), ["document", "group", "status"])
    for target in targets & moved:
        check_room(found[target], 0)
    tidy(*found)
    if order:
        place = {clean(name).casefold(): index for index, name in enumerate(order)}
        for target in targets:
            kept = sorted(LinkGroup.objects.filter(document=target), key=lambda group: place.get(group.name.casefold(), len(place)))
            for position, group in enumerate(kept):
                group.position = position
            LinkGroup.objects.bulk_update(kept, ["position"])
    if moved:
        touched(*moved)
    return len(items)


@transaction.atomic
def remove_item(actor, item_id):
    document_id = item_of(actor, item_id).document_id
    locked_books(actor, document_id)
    purge()
    item = item_of(actor, item_id, hooks.active_items().select_for_update(of=("self",)))
    item.deleted_at = timezone.now()
    item.save(update_fields=["deleted_at"])
    touched(document_id)
    return item


@transaction.atomic
def restore_item(actor, item_id):
    document_id = item_of(actor, item_id, removed_items()).document_id
    document = locked_books(actor, document_id)[document_id]
    item = item_of(actor, item_id, removed_items().select_for_update(of=("self",)))
    check_room(document)
    item.deleted_at = None
    saved(item, update_fields=["deleted_at"])
    touched(document_id)
    return item


@transaction.atomic
def remove_many(actor, ids):
    """All of them or none. Their groups wait for them, as with one link."""
    ids = set(ids)
    sources = dict(hooks.active_items().filter(pk__in=ids, document__in=books(actor)).values_list("pk", "document_id"))
    if len(sources) != len(ids):
        raise LinksChanged()
    locked_books(actor, *sources.values())
    purge()
    items = hooks.active_items().filter(pk__in=ids).select_for_update().order_by("pk")
    if {item.pk: item.document_id for item in items} != sources:  # removed or moved between the two reads
        raise LinksChanged()
    LinkItem.objects.filter(pk__in=ids).update(deleted_at=timezone.now())
    touched(*sources.values())
    return len(ids)


@transaction.atomic
def restore_many(actor, ids):
    """Those that can come back, and the titles of those whose address was added again meanwhile. Of two removed links
    with one address, the last one removed comes back."""
    rows = removed_items().filter(pk__in=ids, document__in=books(actor))
    locked_books(actor, *rows.values_list("document_id", flat=True))
    items = list(rows.select_for_update(of=("self",)).order_by("-deleted_at", "pk"))
    taken = set(hooks.active_items().filter(url_key__in=[item.url_key for item in items]).values_list("url_key", flat=True))
    back, skipped = [], []
    for item in items:
        (skipped if item.url_key in taken else back).append(item)
        taken.add(item.url_key)
    if not items:
        raise LinksChanged("這些連結已經復原或清掉了，請重新整理。")
    for document in Document.objects.filter(pk__in={item.document_id for item in back}):
        check_room(document, sum(item.document_id == document.pk for item in back))
    try:
        with transaction.atomic():
            LinkItem.objects.filter(pk__in=[item.pk for item in back]).update(deleted_at=None)
    except IntegrityError:
        raise LinksChanged("有些網址剛剛又被加進來，全部都還沒有復原。請再試一次。") from None
    touched(*{item.document_id for item in back})
    return len(back), [item.title for item in skipped]


@transaction.atomic
def arrange_groups(actor, document_id, rows):
    """`rows` is every group people see, in the new order with its new name; two with one name become one. If somebody
    added or removed a group meanwhile, nothing changes."""
    document = locked_books(actor, document_id)[document_id]
    shown = {group.pk: group for group in groups_of([document])}
    if len(rows) != len(shown) or {row["id"] for row in rows} != set(shown):
        raise GroupsChanged()
    waiting = LinkGroup.objects.filter(document=document).exclude(pk__in=shown)
    keep = {}
    for group, name in [*((shown[row["id"]], clean(row["name"])) for row in rows), *((group, group.name) for group in waiting)]:
        if not name:
            raise ValidationError({"name": "請輸入分組名稱。"})
        first = keep.setdefault(name.casefold(), (group, name))[0]
        if first is not group:
            LinkItem.objects.filter(group=group).update(group=first)
            group.delete()
    # Two groups may be trading names: every old one makes way before the new ones are written.
    for group, _ in keep.values():
        group.name = group.pk.hex
    LinkGroup.objects.bulk_update([group for group, _ in keep.values()], ["name"])
    for position, (group, name) in enumerate(keep.values()):
        group.name, group.position = name, position
    LinkGroup.objects.bulk_update([group for group, _ in keep.values()], ["name", "position"])


def purge(now=None):
    """Links removed a day ago and more. Runs whenever links are added or removed, and with the picture cleanup."""
    _, deleted = LinkItem.objects.filter(deleted_at__lte=(now or timezone.now()) - KEEP_REMOVED).delete()
    if removed := deleted.get("linkbooks.LinkItem", 0):
        LinkGroup.objects.filter(items=None).delete()
        return removed
    return 0
