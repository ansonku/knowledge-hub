"""What the rest of the site asks the mistake notebook. Nothing else outside this app knows its rules.

Imports only models, so documents.* can import it at the top of a module."""
from django.db.models import Count, Exists, OuterRef, Q

from documents.models import Document

from .models import MistakeItem, MistakeSettings

NOTEBOOK = Document.Presentation.MISTAKES


def enabled():
    return MistakeSettings.current().enabled


def is_notebook(document):
    return document.presentation == NOTEBOOK


def visible(prefix=""):
    """A condition on Document rows (`prefix` reaches them through a relation): everything, but notebooks only while
    the site has them switched on."""
    return ~Q(**{f"{prefix}presentation": NOTEBOOK}) | Exists(MistakeSettings.objects.filter(pk=1, enabled=True))


def image_ids():
    """Photos that questions use, as a subquery. Removed questions count until they are gone, and the switch does not
    matter: switching notebooks off must never let the cleanup take their photos."""
    return MistakeItem.objects.order_by().values("image")


def active_items():
    return MistakeItem.objects.filter(deleted_at=None)


def note_contains(term, prefix=""):
    """Document rows with a question whose note contains the word."""
    return Exists(active_items().filter(document=OuterRef(f"{prefix}pk"), note__icontains=term))


def notes(document_ids):
    """{document id: every note in it, in order}: what a search result shows for a notebook."""
    found = {}
    for document_id, note in active_items().filter(document__in=document_ids).exclude(note="").values_list("document_id", "note"):
        found.setdefault(document_id, []).append(note)
    return {document_id: " ".join(texts) for document_id, texts in found.items()}


def counts(document_ids):
    return dict(active_items().filter(document__in=document_ids).order_by().values_list("document_id").annotate(n=Count("pk")))
