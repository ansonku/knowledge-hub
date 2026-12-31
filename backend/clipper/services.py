"""Clipped articles: pictures first, then the text, then one document with everything in it."""
import hashlib
import os
import re
import shutil
import uuid
from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.http import Http404
from django.utils import timezone
from rest_framework.exceptions import APIException, ValidationError

from documents import images, limits, quota, storage
from documents import services as documents
from documents.models import Document, DocumentImage
from linkbooks import addresses

from .models import ClipDraft, ClipDraftImage, ClippedArticle

KEEP_DRAFTS = timedelta(hours=24)
MAX_IMAGES = 100
MAX_DRAFTS = 10
# How the text names a picture sent before it: ![…](clip-image:<id>)
PLACE = re.compile(r"clip-image:([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})")


class AlreadyClipped(APIException):
    status_code = 409
    default_code = "already_clipped"

    def __init__(self, found):
        super().__init__({"detail": "這個網址收藏過了。", "clipped": found})


def address(value):
    try:
        return addresses.checked(value)
    except addresses.BadAddress as error:
        raise ValidationError({"url": str(error)}) from None


def clipped_before(actor, url):
    """The latest document made from this address, unless it is in the trash."""
    article = ClippedArticle.objects.filter(url_key=addresses.key_of(url), document__in=documents.active_documents(actor))\
        .select_related("document__category").order_by("-clipped_at").first()
    return None if article is None else {
        "id": str(article.document_id), "title": article.document.title, "clipped_at": article.clipped_at,
        "category_name": article.document.category.name if article.document.category_id else None}


# ---- Drafts -----------------------------------------------------------------------------------------------------
def folder(draft_id):
    return storage.root() / "staging" / f"clip-{draft_id}"


def file_of(image):
    return folder(image.draft_id) / f"{image.pk}.{image.format}"


def forget_files(draft_ids):
    for pk in draft_ids:
        shutil.rmtree(folder(pk), ignore_errors=True)


@transaction.atomic
def begin(connection):
    purge()
    type(connection).objects.select_for_update().get(pk=connection.pk)
    if connection.drafts.filter(document=None).count() >= MAX_DRAFTS:
        raise ValidationError({"detail": "還有太多沒收藏完的文章，請先完成或取消。"})
    return ClipDraft.objects.create(connection=connection)


def draft_of(connection, draft_id, *, lock=False):
    rows = ClipDraft.objects.select_for_update() if lock else ClipDraft.objects
    draft = rows.filter(connection=connection, pk=draft_id, created_at__gt=timezone.now() - KEEP_DRAFTS).first()
    if draft is None:
        raise Http404
    return draft


def add_image(connection, draft_id, upload):
    draft_of(connection, draft_id)
    quota.check_space(upload.size)
    encoded, name, width, height, _ = images.reencode(images.read_limited(upload))  # slow, so before the lock
    with transaction.atomic():
        draft = draft_of(connection, draft_id, lock=True)
        if draft.document_id:
            raise ValidationError({"detail": "這篇文章已經收藏好了。"})
        if draft.images.count() >= MAX_IMAGES:
            raise ValidationError({"detail": f"一篇文章最多 {MAX_IMAGES} 張圖片。"})
        image = ClipDraftImage(draft=draft, sha256=hashlib.sha256(encoded).hexdigest(), format=name, width=width, height=height, size=len(encoded))
        folder(draft.pk).mkdir(mode=0o700, parents=True, exist_ok=True)
        path = file_of(image)
        with open(path, "xb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            image.save(force_insert=True)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
    return image


@transaction.atomic
def cancel(connection, draft_id):
    draft = draft_of(connection, draft_id, lock=True)
    if draft.document_id:  # finished already: that document is not the extension's to remove
        raise ValidationError({"detail": "這篇文章已經收藏好了。"})
    pk = draft.pk
    draft.delete()
    transaction.on_commit(lambda: forget_files([pk]))


def purge(now=None):
    """Drafts begun a day ago and more, whether they became a document or not."""
    victims = list(ClipDraft.objects.filter(created_at__lte=(now or timezone.now()) - KEEP_DRAFTS).values_list("pk", flat=True))
    if victims:
        ClipDraft.objects.filter(pk__in=victims).delete()
        transaction.on_commit(lambda: forget_files(victims))
    return len(victims)


# ---- The document -----------------------------------------------------------------------------------------------
def move_images(draft, document, used, actor):
    """{id in the draft: the document's image}. One picture sent twice becomes one."""
    placed, by_digest = {}, {}
    for picture in draft.images.filter(pk__in=used):
        image = by_digest.get(picture.sha256)
        if image is None:
            image = by_digest[picture.sha256] = DocumentImage(
                document=document, sha256=picture.sha256, format=picture.format, width=picture.width, height=picture.height, size=picture.size,
                created_by=actor)
            try:
                encoded = file_of(picture).read_bytes()
            except FileNotFoundError:  # a restore brings drafts back without their files
                raise ValidationError({"detail": "圖片已經不在了，請重新收藏一次。"}) from None
            images.write_file(image, encoded)
            image.save(force_insert=True)
        placed[str(picture.pk)] = image
    return placed


def finish(actor, connection, draft_id, data):
    """(document, whether it is new). Asking twice gives the same document."""
    url, title = address(data["url"]), " ".join(data["title"].split())
    if not title:
        raise ValidationError({"title": "請輸入標題。"})
    made = []
    try:
        with transaction.atomic():
            draft = draft_of(connection, draft_id, lock=True)
            if draft.document_id:
                return draft.document, False
            if not data["again"] and (found := clipped_before(actor, url)):
                raise AlreadyClipped(found)
            used = set(PLACE.findall(data["markdown"]))
            if len(used) != draft.images.filter(pk__in=used).count():
                raise ValidationError({"markdown": "內文用到沒有上傳的圖片。"})
            document_id = uuid.uuid4()
            made.append(document_id)
            # The title comes first, as in a document written in the editor (documents.services.create_markdown).
            document = Document(id=document_id, title=title, format=Document.Format.MARKDOWN, category=data.get("category"), created_by=actor)
            document.save(force_insert=True)
            document.tags.set(data.get("tags", []))
            images.lock_storage(shared=True)
            placed = move_images(draft, document, used, actor)
            body = PLACE.sub(lambda match: f"/api/images/{placed[match[1]].pk}/", data["markdown"]).strip()
            filename = documents.markdown_filename(title)
            text = SimpleUploadedFile(filename, f"# {title}\n\n{body}\n".encode())
            limit = limits.max_bytes("markdown")
            if text.size > limit:
                raise ValidationError({"markdown": limits.too_big("markdown")})
            quota.check_space(text.size)
            with storage.stage(text, max_bytes=limit) as (temporary, sha256, size):
                documents.lock_storage(sha256)
                documents.publish_version(document, actor, temporary, sha256, size, 1, filename, "", "clip")
            ClippedArticle.objects.create(
                document=document, url=url, url_key=addresses.key_of(url), author=" ".join(data.get("author", "").split()),
                published_on=data.get("published_on"), connection=connection)
            draft.document = document
            draft.save(update_fields=["document"])
            draft.images.all().delete()
            transaction.on_commit(lambda: forget_files([draft.pk]))
            return document, True
    except BaseException:
        # Nobody else knows this id: files put in place before it failed belong to nothing.
        for document_id in made:
            for kind in ("images", "versions"):
                shutil.rmtree(storage.root() / kind / str(document_id), ignore_errors=True)
        raise
