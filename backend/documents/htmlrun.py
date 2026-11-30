"""P27: when an HTML document may run its scripts, always inside the preview sandbox (documents/preview.py).

Two switches, both admin-only: the site-wide SiteSettings.html_run_enabled and each document's html_mode. Local
development keeps its own rule (local_preview_enabled). Running HTML on the public site needs the security gate
(P27d: the threat model and adversarial browser tests in ARCHITECTURE.md). GATE_PASSED records that it passed
(181 of 181 checks, 2026-11-30); while it is False the site switch is hidden and off, whatever the database says.
It may stay True only while security/html-run/run.sh passes (CI runs it).
"""
from urllib.parse import urlsplit

from django.conf import settings
from django.http.request import split_domain_port

from .models import Document, SiteSettings

LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]"}

GATE_PASSED = True


def local_preview_enabled(request):
    configured_origin = urlsplit(settings.PUBLIC_ORIGIN)
    host, _ = split_domain_port(request.get_host())
    return (
        settings.LOCAL_HTML_PREVIEW
        and configured_origin.scheme == "http"
        and split_domain_port(configured_origin.netloc)[0] in LOCAL_HOSTS
        and host in LOCAL_HOSTS
        and not request.is_secure()
        and request.headers.get("X-Forwarded-Proto") != "https"
        and "CF-Connecting-IP" not in request.headers
    )


def site_allows():
    return GATE_PASSED and SiteSettings.current().html_run_enabled


def document_allows(document):
    return document.format == Document.Format.HTML and document.html_mode == Document.HtmlMode.INTERACTIVE and site_allows()


def member_can_run(request, document):
    """The workspace and the member reading portal: local development, or both switches on."""
    if document.format != Document.Format.HTML:
        return False
    return local_preview_enabled(request) or document_allows(document)


def public_can_run(document):
    """The public article page: both switches on (local development does not change what visitors get)."""
    return document_allows(document)
