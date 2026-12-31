"""M7b: whether the site changed since a backup (docs/docs/OFFSITE_BACKUP_PLAN.md, 怎樣算有變動).

A hash of the files (path and size: a file never changes once written) and of every table. What changes without
anybody changing the site is left out below; a new table counts until it is listed, since an extra backup does no
harm and a missed change does."""
import hashlib
import os

from django.db import connection

IGNORED_TABLES = {
    # Signing in, rate limits, one-time links.
    "django_session", "hub_security_cache", "allauth_idp_oidc_token", "users_auditlog", "documents_previewticket", "messaging_linkcode",
    # Articles on their way in from the web clipper; gone after a day.
    "clipper_clipdraft", "clipper_clipdraftimage",
    # Reading the site.
    "documents_documentview", "documents_articleviewdaily",
    # The services' own state, and messages passing through.
    "backups_backupjob", "backups_backuprecord", "backups_backupstate", "backups_backupschedule",
    "messaging_outbox", "messaging_messengerstate", "messaging_alertstate", "messaging_pendingphoto",
    "faces_faceservicestate", "faces_facejob", "comments_blockedcount",
}
IGNORED_COLUMNS = {
    "users_user": ["last_login"],
    "mfa_authenticator": ["last_used_at"],
    "comments_visitor": ["last_seen_at"],
    "linkbooks_linkconnection": ["last_used_at"],
    "clipper_clipconnection": ["last_used_at"],
    "messaging_telegramlink": ["awaiting", "awaiting_until", "uploads_day", "uploads_count"],
}


def database_lines():
    with connection.cursor() as cursor:
        cursor.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename")
        for (table,) in cursor.fetchall():
            if table in IGNORED_TABLES:
                continue
            # Rows in no particular order: an update moves a row without changing what the table says.
            cursor.execute(
                f"SELECT count(*), md5(coalesce(string_agg(line, '' ORDER BY line), '')) FROM "
                f"(SELECT md5((to_jsonb(t) - %s::text[])::text) AS line FROM public.{connection.ops.quote_name(table)} t) lines",
                [IGNORED_COLUMNS.get(table, [])])
            yield "{} {} {}".format(table, *cursor.fetchone())


def file_lines(source, skipped):
    for directory, folders, names in os.walk(source):
        if directory == str(source):
            folders[:] = [name for name in folders if name not in skipped]
            names = [name for name in names if name not in skipped]
        for name in names:
            path = os.path.join(directory, name)
            try:
                yield f"{os.path.relpath(path, source)} {os.lstat(path).st_size}"
            except FileNotFoundError:  # deleted just now
                continue


def fingerprint():
    from .storage import SKIPPED, documents
    digest = hashlib.sha256()
    for line in [*database_lines(), *sorted(file_lines(documents(), SKIPPED))]:
        digest.update(f"{line}\n".encode())
    return digest.hexdigest()
