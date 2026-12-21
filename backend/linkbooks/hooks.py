"""What the rest of the site asks the link books. Nothing else outside this app knows their rules.

Imports only models, so documents.* can import it at the top of a module."""
from django.db.models import Count, Exists, Q

from documents.models import Document
from users.permissions import acts_as_admin

from .models import LinkItem, LinkSettings

BOOK = Document.Presentation.LINKS


def enabled():
    return LinkSettings.current().enabled


def is_book(document):
    return document.presentation == BOOK


def allowed(user=None, prefix=""):
    """A condition on Document rows (`prefix` reaches them through a relation): books only for an admin who may act as
    one. Without a user there are none, so a caller that forgets to say who is asking shows too little, never too much."""
    return Q() if user is not None and acts_as_admin(user) else ~Q(**{f"{prefix}presentation": BOOK})


def visible(user=None, prefix=""):
    """`allowed`, and only while the site has books switched on. The trash uses `allowed` alone."""
    condition = allowed(user, prefix)
    if not condition:
        condition = ~Q(**{f"{prefix}presentation": BOOK}) | Exists(LinkSettings.objects.filter(pk=1, enabled=True))
    return condition


def active_items():
    return LinkItem.objects.filter(deleted_at=None)


def counts(document_ids):
    """{document id: how many of its links are in use}"""
    rows = active_items().filter(document__in=document_ids, status=LinkItem.Status.ACTIVE)
    return dict(rows.order_by().values_list("document_id").annotate(n=Count("pk")))
