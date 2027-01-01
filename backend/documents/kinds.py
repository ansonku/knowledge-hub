"""What a document is to the people using the site. Albums, mistake notebooks and link books are Markdown files too, so
the file format alone does not tell them apart. Every document is exactly one kind."""
from django.db.models import Count, Q

from .models import Document

KINDS = {
    "md": Q(format=Document.Format.MARKDOWN, presentation=Document.Presentation.ARTICLE),
    "html": Q(format=Document.Format.HTML),
    "pdf": Q(format=Document.Format.PDF),
    **{value: Q(format=Document.Format.MARKDOWN, presentation=value) for value in (
        Document.Presentation.GALLERY.value, Document.Presentation.MISTAKES.value, Document.Presentation.LINKS.value)},
}


def counts():
    """{kind: {"documents": …, "published": …}}, without the trash."""
    found = Document.objects.filter(is_trashed=False).aggregate(
        **{f"{kind}_documents": Count("pk", filter=condition) for kind, condition in KINDS.items()},
        **{f"{kind}_published": Count("articlepublication", filter=condition) for kind, condition in KINDS.items()},
    )
    return {kind: {"documents": found[f"{kind}_documents"], "published": found[f"{kind}_published"]} for kind in KINDS}
