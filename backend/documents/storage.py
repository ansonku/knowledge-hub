import codecs
import hashlib
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

from django.conf import settings
from django.http import Http404
from rest_framework.exceptions import ValidationError


def root():
    return Path(settings.DOCUMENT_STORAGE)


@contextmanager
def stage(upload, *, max_bytes, too_big="檔案超過大小上限。", text=True):
    """A checked copy of an upload in staging/, removed afterwards. `text`: it must be UTF-8 (everything but a PDF)."""
    limit = max_bytes
    directory = root() / "staging"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    sha = hashlib.sha256()
    decoder = codecs.getincrementaldecoder("utf-8")()
    size = 0
    with tempfile.NamedTemporaryFile(dir=directory) as temporary:
        try:
            for chunk in upload.chunks():
                size += len(chunk)
                if size > limit:
                    raise ValidationError({"file": too_big})
                if text:
                    decoder.decode(chunk)
                sha.update(chunk)
                temporary.write(chunk)
            decoder.decode(b"", final=True)
        except UnicodeError:
            raise ValidationError({"file": "檔案必須使用 UTF-8 編碼。"}) from None
        if not size:
            raise ValidationError({"file": "檔案不得為空。"})
        temporary.flush()
        os.fsync(temporary.fileno())
        yield Path(temporary.name), sha.hexdigest(), size


def sync_directory(path):
    descriptor = os.open(path, os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def publish(temporary, document_id, version_id):
    directory = root() / "versions"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder = directory / str(document_id)
    folder.mkdir(mode=0o700, exist_ok=True)
    destination = folder / str(version_id)
    os.link(temporary, destination)
    sync_directory(folder)
    sync_directory(directory)
    sync_directory(root())
    return str(destination.relative_to(root()))


def open_version(version, document_id):
    expected = f"versions/{document_id}/{version.pk}"
    if version.document_id != document_id or version.path != expected:
        raise Http404
    try:
        return (root() / expected).open("rb")
    except FileNotFoundError:
        raise Http404 from None
