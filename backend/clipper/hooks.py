"""What the rest of the site asks the web clipper. Imports only models, so documents.* can import it at the top of a module."""
from urllib.parse import urlsplit

from .models import ClippedArticle, ClipSettings


def enabled():
    return ClipSettings.current().enabled


def is_clipped(document):
    """For good, also while the clipper is switched off: the article is still somebody else's."""
    return ClippedArticle.objects.filter(document=document).exists()


def source_of(document):
    article = ClippedArticle.objects.filter(document=document).first()
    return None if article is None else {
        "url": article.url, "site": urlsplit(article.url).hostname, "author": article.author, "published_on": article.published_on,
        "clipped_at": article.clipped_at}
