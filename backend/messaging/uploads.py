"""C3: photos sent to the bot go into albums (docs/docs/MESSAGING_PLAN.md, C3：用 Telegram 上傳相片到相簿).

An album is a Markdown document shown as a gallery. Each photo goes through documents.images.add_image, exactly
as a picture pasted in the editor, and the batch is added to the end of the document as one new version."""
import re
from datetime import timedelta

from django.core.exceptions import PermissionDenied as DjangoPermissionDenied, ValidationError as DjangoValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import APIException

from documents import images, publication, services
from documents.models import Category, Document, SiteSettings

from . import notebooks, notify
from .models import PendingPhoto, TelegramConfig, TelegramLink

# Bot API: getFile only serves files up to 20 MB.
MAX_BYTES = 20 * 1024 * 1024
DAILY = 200
QUIET = timedelta(seconds=3)
STALE = timedelta(hours=1)
AWAIT = timedelta(minutes=5)
RECENT = 6
FOUND = 8
NEW_COLLECTION = "Telegram 上傳"
CONFLICT_RETRIES = 2
UNSUPPORTED = "目前只支援相片。影片和其他檔案請從網站上傳。"
COMPRESSED = "以「相片」方式傳送的已被 Telegram 壓縮；要原圖請用「檔案」方式傳送。"
# The same rules as frontend/src/gallery.ts: a block opens with `:::gallery [layout]` and closes with `:::`
# (or runs to the end), neither indented four spaces or more, and nothing inside a code fence counts.
OPEN = re.compile(r"^:::[ \t]*gallery(?:[ \t]+(\S+))?[ \t]*$", re.IGNORECASE)
CLOSE = re.compile(r"^:::[ \t]*$")
FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
PICTURE = re.compile(r"^!\[[^\]]*\]\([^)\s]*\)$")
LAYOUTS = [(value, label) for value, label in Document.GalleryLayout.choices if value]


def albums(query=""):
    found = Document.objects.filter(format=Document.Format.MARKDOWN, presentation=Document.Presentation.GALLERY,
                                    is_trashed=False)
    if query:
        found = found.filter(title__icontains=query)
    return found.order_by("-updated_at")


def find(document_id):
    """The document a button names; None for anything that is not one (buttons come from Telegram)."""
    try:
        return Document.objects.filter(pk=document_id).first()
    except (ValueError, DjangoValidationError):
        return None


def usable(document):
    return document if document and albums().filter(pk=document.pk).exists() else None


def album_of(link):
    """The album photos go into now: the one chosen with /album, else the site's default."""
    return usable(link.current_album) or usable(TelegramConfig.current().default_album)


# ---- choosing -----------------------------------------------------------------------------------------
def button(document, current=None, kind="album"):
    mark = "（目前）" if current and document.pk == current.pk else ""
    title = document.title if len(document.title) <= 36 else f"{document.title[:35]}…"
    return {"text": f"{title}{mark}", "callback_data": f"{kind}:{document.pk}"}


def keyboard(documents, current=None, extras=True):
    rows = [[button(document, current)] for document in documents]
    if extras:
        rows.append([{"text": "搜尋…", "callback_data": "album:search"}, {"text": "新相簿…", "callback_data": "album:new"}])
    return {"inline_keyboard": rows}


def show_albums(link, query=""):
    to_notebook = notebooks.chosen(link)
    current = None if to_notebook else album_of(link)
    if query:
        found = list(albums(query)[:FOUND])
        if not found:
            return notify.queue(link, "reply", f"找不到「{query}」", "換個關鍵字再試，或按「新相簿…」建立。",
                                markup=keyboard([], current))
        return notify.queue(link, "reply", f"「{query}」找到 {len(found)} 本", "點一下就切換。", markup=keyboard(found, current))
    found = list(albums()[:RECENT])
    if current and current not in found:
        found.insert(0, current)
    title = f"目前：〈{current.title}〉" if current else ("目前放進錯題本" if to_notebook else "還沒有選相簿")
    body = "要換到哪一本？" if found else "還沒有任何相簿。按「新相簿…」建立一本。"
    return notify.queue(link, "reply", title, body, markup=keyboard(found, current))


def choose(link, document_id):
    document = usable(find(document_id))
    if document is None:
        return notify.queue(link, "reply", "這本相簿已經不存在", "用 /album 重新選擇。")
    use(link, document)
    return notify.queue(link, "reply", "已切換", f"之後的相片會放進〈{document.title}〉。", url=f"/app/docs/{document.pk}/",
                        link_text="開啟相簿")


def use(link, album):
    link.current_album, link.uploads_to = album, TelegramLink.Target.ALBUM
    link.save(update_fields=["current_album", "uploads_to"])


def wait_for(link, what):
    link.awaiting, link.awaiting_until = what, timezone.now() + AWAIT
    link.save(update_fields=["awaiting", "awaiting_until"])
    prompt = {"album_name": "新相簿的名稱？", "album_search": "要搜尋的相簿名稱？", "mistake_search": "要搜尋的錯題本名稱？"}[what]
    return notify.queue(link, "reply", prompt, "直接回覆這則訊息，5 分鐘內有效。", markup={"force_reply": True})


def cancel_wait(link):
    if link.awaiting:
        link.awaiting, link.awaiting_until = "", None
        link.save(update_fields=["awaiting", "awaiting_until"])


def awaited(link, text, now=None):
    """Text the bot asked for (a new album's name, a search). Returns False when nothing was awaited."""
    now = now or timezone.now()
    what = link.awaiting if link.awaiting_until and link.awaiting_until > now else ""
    cancel_wait(link)
    if not what:
        return False
    if what == "album_search":
        show_albums(link, text.strip()[:60])
    elif what == "mistake_search":
        notebooks.show(link, text.strip()[:60])
    else:
        create_album(link, text)
    return True


def collection():
    chosen = TelegramConfig.current().new_album_category
    if chosen:
        return chosen
    existing = Category.objects.filter(name=NEW_COLLECTION, parent=None).first()
    return existing or Category.objects.create(name=NEW_COLLECTION)


def layout_keyboard(document):
    default = dict(Document.GalleryLayout.choices).get(SiteSettings.current().gallery_layout, "齊邊")
    rows = [[{"text": f"跟隨系統預設（目前：{default}）", "callback_data": f"layout:{document.pk}:default"}]]
    buttons = [{"text": label, "callback_data": f"layout:{document.pk}:{value}"} for value, label in LAYOUTS]
    rows += [buttons[:3], buttons[3:]]
    return {"inline_keyboard": rows}


def create_album(link, title):
    title = " ".join(title.split())[:120]
    if not title:
        return notify.queue(link, "reply", "沒有收到名稱", "用 /album 再按一次「新相簿…」。")
    try:
        with transaction.atomic():
            document = services.create_markdown(link.user, {"title": title, "category": collection()})
            services.change_document(link.user, document.pk, {"presentation": Document.Presentation.GALLERY})
    except (APIException, DjangoPermissionDenied) as failure:
        return notify.queue(link, "reply", "無法建立相簿", reason(failure))
    use(link, document)
    return notify.queue(link, "reply", "已建立相簿",
                        f"〈{document.title}〉在「{document.category.name}」，之後的相片會放進這本。\n要用哪種版面？不選就跟隨系統預設。",
                        url=f"/app/docs/{document.pk}/", link_text="開啟相簿", markup=layout_keyboard(document))


def set_layout(link, document_id, key):
    """A layout picked under 已建立相簿: the document's setting and, if the block exists already, its first line."""
    value = "" if key == "default" else key
    document = usable(find(document_id))
    if document is None or value not in dict(Document.GalleryLayout.choices):
        return notify.queue(link, "reply", "這本相簿已經不存在", "用 /album 重新選擇。")
    try:
        with transaction.atomic():
            services.change_document(link.user, document.pk, {"gallery_layout": value})
            save_text(link.user, document, lambda text: relabel(text, value), "Telegram：相簿版面")
    except (APIException, DjangoPermissionDenied) as failure:
        return notify.queue(link, "reply", "無法設定版面", reason(failure))
    label = dict(Document.GalleryLayout.choices)[value]
    return notify.queue(link, "reply", "已設定版面", f"〈{document.title}〉：{label}。之後可以在網站的文件資訊裡修改。")


# ---- receiving ----------------------------------------------------------------------------------------
def photo_of(message):
    """(file id, size, as_file) for a photo or an image sent as a file; None for anything else."""
    if message.get("photo"):
        largest = max(message["photo"], key=lambda size: (size.get("width", 0) * size.get("height", 0), size.get("file_size", 0)))
        return largest["file_id"], largest.get("file_size"), False
    document = message.get("document") or {}
    if document and str(document.get("mime_type", "")).startswith("image/"):
        return document["file_id"], document.get("file_size"), True
    return None


def is_media(message):
    return any(message.get(key) for key in ("photo", "document", "video", "animation", "video_note", "audio", "voice", "sticker"))


def receive(link, message, now=None):
    """Keep a photo for adding (see flush). Replies straight away when it will not be added."""
    now = now or timezone.now()
    if not TelegramConfig.current().uploads_enabled:
        return notify.queue(link, "reply", "目前沒有開放上傳", "管理員可以在「系統 › 通知」開啟。")
    photo = photo_of(message)
    if photo is None:
        return notify.queue(link, "reply", "沒有上傳", UNSUPPORTED)
    file_id, size, as_file = photo
    if size and size > MAX_BYTES:
        return notify.queue(link, "reply", "沒有上傳", "檔案超過 20 MB（Telegram 的限制）。請從網站上傳。")
    today = timezone.localdate(now)
    if link.uploads_day != today:
        link.uploads_day, link.uploads_count = today, 0
    if link.uploads_count >= DAILY:
        return notify.queue(link, "reply", "今天的上傳已達上限", f"每天最多 {DAILY} 張，明天再傳，或從網站上傳。")
    link.uploads_count += 1
    link.save(update_fields=["uploads_day", "uploads_count"])
    group = message.get("media_group_id") or f"single:{message.get('message_id')}"
    PendingPhoto.objects.create(link=link, group=str(group)[:64], file_id=file_id, file_size=size, as_file=as_file,
                                caption=(message.get("caption") or "")[:1024], message_id=message.get("message_id") or 0)
    return None


def ready_groups(now=None):
    """Groups whose last photo came in more than QUIET ago (or single photos)."""
    now = now or timezone.now()
    latest = {}
    for group, link_id, received in PendingPhoto.objects.values_list("group", "link_id", "received_at"):
        key = (link_id, group)
        latest[key] = max(latest.get(key, received), received)
    return [key for key, received in latest.items() if key[1].startswith("single:") or now - received >= QUIET]


def reason(failure):
    detail = getattr(failure, "detail", None) or getattr(failure, "messages", None) or str(failure)
    if isinstance(detail, dict):
        detail = next(iter(detail.values()), "")
    if isinstance(detail, list):
        detail = detail[0] if detail else ""
    return str(detail) or "無法處理"


def alt(caption):
    return " ".join(re.sub(r"[\[\]\r\n]+", " ", caption).split())[:200]


def settle(client, link):
    """Before photos go somewhere else: those already sent go where they were meant to, without waiting for more."""
    flush(client, timezone.now() + QUIET, link)


def flush(client, now=None, only=None):
    """Add every ready group (`only` one account's) to its album or notebook. Returns how many groups were handled."""
    handled = 0
    for link_id, group in ready_groups(now):
        if only and link_id != only.pk:
            continue
        items = list(PendingPhoto.objects.select_related("link__user").filter(link_id=link_id, group=group).order_by("message_id", "pk"))
        if not items:
            continue
        try:
            link = items[0].link
            if notebooks.chosen(link):
                notebooks.add_group(client, link, items)
            else:
                add_group(client, link, items)
        finally:
            PendingPhoto.objects.filter(pk__in=[item.pk for item in items]).delete()
        handled += 1
    return handled


def fetch(client, item):
    return client.download(client.get_file(item.file_id)["file_path"], MAX_BYTES)


def told(failure):
    """Why one photo did not go in, in words for the person who sent it."""
    return (failure.description or "下載失敗") if hasattr(failure, "description") else reason(failure)


def add_group(client, link, items):
    album = album_of(link)
    if album is None:
        return notify.queue(link, "reply", "還沒有選相簿", f"{len(items)} 張沒有上傳。先用 /album 選一本相簿，再傳一次。")
    added, failed = [], []
    for item in items:
        try:
            image, _ = images.add_image(link.user, album.pk, SimpleUploadedFile("telegram-photo", fetch(client, item)))
        except Exception as failure:  # noqa: BLE001 — every reason is told back, the rest still go in
            failed.append(told(failure))
            continue
        added.append((image, alt(item.caption), item.as_file))
    if added:
        try:
            append(link.user, album, added)
        except Exception as failure:  # noqa: BLE001
            return notify.queue(link, "reply", "沒有加入相簿", f"存版本失敗：{reason(failure)}")
    lines = []
    if added:
        lines.append(f"已加入 {len(added)} 張到〈{album.title}〉。")
    if failed:
        lines.append(f"{len(failed)} 張沒有上傳：{'；'.join(sorted(set(failed)))}")
    if any(not as_file for _, _, as_file in added):
        lines.append(COMPRESSED)
    title = "已加入相簿" if added and not failed else ("部分沒有上傳" if added else "沒有上傳")
    return notify.queue(link, "reply", title, "\n".join(lines), url=f"/app/docs/{album.pk}/" if added else "", link_text="開啟相簿")


def indent(line):
    return len(line.expandtabs(4)) - len(line.expandtabs(4).lstrip(" "))


def last_block(lines):
    """(opening line, closing line or None) of the document's last gallery block, or None."""
    found, fence, index = None, "", 0
    while index < len(lines):
        line = lines[index]
        marker = FENCE.match(line)
        if marker and (not fence or marker.group(1)[0] == fence[0]):
            fence = "" if fence else marker.group(1)
            index += 1
            continue
        if fence or indent(line) >= 4 or not OPEN.match(line.strip()):
            index += 1
            continue
        close = next((later for later in range(index + 1, len(lines))
                      if indent(lines[later]) < 4 and CLOSE.match(lines[later].strip())), None)
        found = (index, close)
        index = close + 1 if close is not None else len(lines)
    return found


def opening(layout):
    return f":::gallery {layout}" if layout else ":::gallery"


def add_pictures(text, pictures, layout=""):
    """The pictures at the end of the last gallery block; a new block at the end when there is none.

    One block per album: every upload goes into the same one."""
    lines = text.rstrip("\n").split("\n") if text.strip() else []
    block = last_block(lines)
    if block is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines += [opening(layout), *pictures, ":::"]
        return "\n".join(lines) + "\n"
    start, close = block
    at = close if close is not None else len(lines)
    previous = lines[at - 1].strip() if at - 1 > start else ""
    # Pictures only make a gallery as a paragraph of their own: keep them off a line of text.
    new = ["", *pictures] if previous and not PICTURE.match(previous) else list(pictures)
    lines[at:at] = new
    if close is None:
        lines.append(":::")
    return "\n".join(lines) + "\n"


def relabel(text, layout):
    """The last block's first line naming `layout`, or the text unchanged when there is no block yet."""
    lines = text.rstrip("\n").split("\n")
    block = last_block(lines)
    if block is None or lines[block[0]].strip() == opening(layout):
        return None
    lines[block[0]] = opening(layout)
    return "\n".join(lines) + "\n"


def save_text(user, album, change, note):
    """A new version made by change(current text) (None: nothing to save). Retried when someone saved meanwhile."""
    for attempt in range(CONFLICT_RETRIES + 1):
        document = Document.objects.get(pk=album.pk)
        current = document.versions.defer("search_text").get(pk=document.current_version_id)
        content = change(publication.version_body(current))
        if content is None:
            return None
        upload = SimpleUploadedFile(current.filename, content.encode())
        try:
            return services.add_upload(user, {"file": upload, "base_version": current.pk, "force": True, "note": note}, album.pk)
        except services.VersionConflict:
            if attempt == CONFLICT_RETRIES:
                raise
    return None


def append(user, album, added):
    """One new version with the pictures added to the album's gallery block."""
    pictures = [f"![{caption}](/api/images/{image.pk}/)" for image, caption, _ in added]
    layout = Document.objects.get(pk=album.pk).gallery_layout
    return save_text(user, album, lambda text: add_pictures(text, pictures, layout), f"Telegram 上傳 {len(added)} 張")


def prune(now=None):
    return PendingPhoto.objects.filter(received_at__lt=(now or timezone.now()) - STALE).delete()[0]

