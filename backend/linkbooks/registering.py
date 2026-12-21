"""What a connected AI tool may do with links (docs/docs/LINK_CONNECT_PLAN.md, 登記的規則).

It sees the books ticked for its connection and, in those, only the links it added. Anything else it runs into gets one
answer, TAKEN, with no title and no place. Locks: the connection, then the book, then the link."""
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.utils import timezone

from . import addresses, connections, hooks, services
from .models import LinkItem, LinkPreviousUrl

TAKEN = "這個網址已經存過，不能由這個連線更新。要改由這個連線更新，請到網站編輯那個連結。"
NOT_MINE = "找不到這個連線加過的連結。"
MAX_FOUND = 50


class Refused(Exception):
    """Nothing was saved; the text says why."""


def books_of(connection):
    return services.books(connection.user).filter(pk__in=connection.books.values("pk"))


def mine(connection):
    return hooks.active_items().filter(connection=connection, document__in=books_of(connection))


def held(connection):
    """The connection, locked and still signed in the same way."""
    try:
        row = connections.locked(connection.user, connection.pk)
    except Http404:
        row = None
    if row is None or row.grant_id != connection.grant_id:
        raise Refused("這個連線已經停用。")
    return row


def lock_book(connection, book_id):
    try:
        return services.locked_books(connection.user, book_id)[book_id]
    except Http404:  # trashed just now
        raise Refused("這本連結本現在不能使用。") from None


# ---- Reading ----------------------------------------------------------------------------------------------------
def list_books(connection):
    names = {}
    for group in services.groups_of(books_of(connection)):
        names.setdefault(group.document_id, []).append(group.name)
    return [{"id": str(book.pk), "title": book.title, "default": book.pk == connection.default_book_id, "groups": names.get(book.pk, [])}
            for book in books_of(connection).order_by("title", "pk")]


def item_data(item):
    return {"title": item.title, "purpose": item.purpose, "url": item.url, "book": item.document.title, "status": item.status,
            "updated_at": item.content_updated_at.isoformat(timespec="seconds")}


def find_links(connection, query="", limit=20):
    rows = mine(connection)
    for term in services.clean(query).split()[:10]:
        rows = rows.filter(Q(title__icontains=term) | Q(purpose__icontains=term) | Q(url__icontains=term))
    return {"count": rows.count(), "links": [item_data(item) for item in rows.select_related("document")[:min(limit, MAX_FOUND)]]}


# ---- Writing ----------------------------------------------------------------------------------------------------
def choose_book(connection, wanted):
    books = {book.pk: book for book in books_of(connection)}
    if not wanted:
        if book := books.get(connection.default_book_id):
            return book
        raise Refused("預設的連結本現在不能使用，請指定要放進哪一本，或到網站的個人設定更改。")
    found = [book for book in books.values() if wanted == str(book.pk)] or [
        book for book in books.values() if book.title.casefold() == services.clean(wanted).casefold()]
    if len(found) != 1:
        raise Refused("找不到這本連結本，或有兩本同名。請先用 list_books 查看，再用它的 id 指定。")
    return found[0]


def in_the_way(connection, key):
    """Why an address with no link in use can still not be added."""
    allowed = set(books_of(connection).values_list("pk", flat=True))
    earlier = LinkPreviousUrl.objects.filter(url_key=key, item__in=mine(connection)).select_related("item").first()
    if earlier:
        return f"這是「{earlier.item.title}」以前的網址，現在用的是 {earlier.item.url}"
    removed = LinkItem.objects.filter(url_key=key, deleted_at__gt=timezone.now() - services.KEEP_REMOVED).order_by("-deleted_at").first()
    if removed:
        own = removed.connection_id == connection.pk and removed.document_id in allowed
        return "這個連結剛在網站上移除。要留著它，請到網站復原。" if own else TAKEN
    return None


def add(connection, values, key, now, when):
    book = lock_book(connection, choose_book(connection, values.get("book", "")).pk)
    services.purge()
    services.check_room(book)
    # Only groups that are there: a new heading is for people to make.
    wanted = services.clean(values.get("group", ""))
    group = services.groups_of([book]).filter(name__iexact=wanted).first() if wanted else None
    item = services.new_item(connection.user, book, {**values, "group": group.name if group else ""}, now)
    item.connection, item.content_updated_at = connection, when
    item.sent_title, item.sent_purpose = item.title, item.purpose
    services.saved(item, force_insert=True)
    services.touched(book.pk)
    note = f"（沒有「{wanted}」這個分組，所以放在分組外）" if wanted and not group else ""
    return f"已存進「{book.title}」：{item.title}{note}"


def update(connection, item, values, when):
    """Write what no person has changed since; keep the rest."""
    taken_over, item.connection = item.connection_id is None, connection
    title, purpose = services.title_of(values["title"]), services.clean(values.get("purpose", ""))
    kept, changed = [], False
    ours = bool(item.sent_title)  # a link pasted by hand has no words of ours: all of it was written by a person
    for field, label, value in (("title", "標題", title), ("purpose", "用途", purpose)):
        if field == "purpose" and "purpose" not in values or getattr(item, field) == value:
            continue
        if ours and getattr(item, field) == getattr(item, f"sent_{field}"):
            setattr(item, field, value)
            setattr(item, f"sent_{field}", value)
            changed = True
        else:
            kept.append(label)
    item.content_updated_at = max(item.content_updated_at, when)
    if changed:
        item.revision += 1
    item.save()
    services.touched(item.document_id)
    text = f"已更新「{item.title}」，沒有多存一個"
    if taken_over:
        text += "；之後由這個連線更新"
    if kept:
        text += f"。{'和'.join(kept)}在網站上改過，保留網站上的"
    if item.status != LinkItem.Status.ACTIVE:
        text += f"。它在網站上標示為「{item.get_status_display()}」"
    return text


@transaction.atomic
def register(connection, values):
    """Add the address, or update the link that has it. Doing it again changes nothing more."""
    connection = held(connection)
    key, now = addresses.key_of(services.address(values["url"])), timezone.now()
    services.title_of(values["title"])
    when = min(values.get("updated_at") or now, now)
    for _ in range(3):  # somebody may add, move or remove the same address between looking and locking
        item = hooks.active_items().filter(url_key=key).first()
        if item is None:
            if reason := in_the_way(connection, key):
                raise Refused(reason)
            try:
                return add(connection, values, key, now, when)
            except services.DuplicateLink:
                continue
        allowed = {book.pk for book in books_of(connection)}
        if item.document_id not in allowed or item.connection_id not in (None, connection.pk):
            raise Refused(TAKEN)
        lock_book(connection, item.document_id)
        again = hooks.active_items().select_for_update(of=("self",)).filter(pk=item.pk, url_key=key, document=item.document_id).first()
        if again and again.connection_id == item.connection_id:
            return update(connection, again, values, when)
    raise Refused("這個網址同時有別的變動，請再試一次。")


def own_item(connection, url):
    return mine(connection).filter(url_key=addresses.key_of(services.address(url))).first()


def changing(connection, item, data):
    try:
        return services.change_item(connection.user, item.pk, {**data, "revision": item.revision})
    except services.DuplicateLink:
        raise Refused("新網址已經存過，所以沒有更換。") from None
    except (services.LinkConflict, Http404):
        raise Refused("這個連結同時有別的變動，請再試一次。") from None


@transaction.atomic
def replace(connection, old_url, new_url):
    connection = held(connection)
    new_key = addresses.key_of(services.address(new_url))
    item = own_item(connection, old_url)
    if item is None:
        # The answer to an earlier try may have been lost on the way.
        done = mine(connection).filter(url_key=new_key, previous__url_key=addresses.key_of(services.address(old_url))).first()
        if done:
            return f"「{done.title}」已經是新網址"
        raise Refused(NOT_MINE)
    return f"「{changing(connection, item, {'url': new_url}).title}」已換成新網址，舊網址留在紀錄裡"


@transaction.atomic
def set_status(connection, url, status):
    connection = held(connection)
    item = own_item(connection, url)
    if item is None:
        raise Refused(NOT_MINE)
    item = changing(connection, item, {"status": status})
    return f"「{item.title}」已標示為「{item.get_status_display()}」"
