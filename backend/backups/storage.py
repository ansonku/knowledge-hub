"""M7a: make, list, check and delete site backups (docs/docs/BACKUP_PLAN.md).

Layout under settings.BACKUP_ROOT:

    full-20261201-153012/          made from the admin pages or `start.sh backup`
        manifest.json
        db.sql.gz                  pg_dump --no-owner
        documents/                 hard links to every file under DOCUMENT_STORAGE
        imported.json              only on a backup brought in by `start.sh backup-import`
    pre-restore-20261201-160233/   made by `start.sh backup-restore` before it restores
    pre-reset-20261205-110402/     made by `start.sh reset` before it empties the site
    full-….part/                   a backup being made, or being imported; removed if it fails
    .lock                          held while a backup is made, deleted or restored

Files under DOCUMENT_STORAGE are never rewritten in place (docs/docs/ARCHITECTURE.md, File storage), so a
hard link is a faithful snapshot that costs nothing until the site deletes the file. Links only work within
one mount, so BACKUP_ROOT and DOCUMENT_STORAGE must sit under the same mount; if they do not, the snapshot
copies the files instead and the manifest says so.
"""
import errno
import fcntl
import gzip
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import time
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone as dt_timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import connection, transaction
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.recorder import MigrationRecorder
from django.utils import timezone

from .fingerprint import fingerprint
from .models import BackupRecord, BackupSchedule, BackupState, Source

NAME = re.compile(r"^(full|pre-restore|pre-reset)-\d{8}-\d{6}$")
KINDS = {Source.ADMIN: "full", Source.COMMAND: "full", Source.PRE_RESTORE: "pre-restore", Source.PRE_RESET: "pre-reset",
         Source.SCHEDULE: "full"}
KEEP = {"full": 7, "pre-restore": 3, "pre-reset": 3}
# Not part of a backup: uploads still being checked, and the first-run setup code.
SKIPPED = {"staging", "setup-code.txt"}
MANIFEST = "manifest.json"
# Written by `backup adopt` next to the manifest, which stays as it was made: {"imported_at", "file"}.
IMPORTED = "imported.json"
DUMP = "db.sql.gz"
# Their rows stay out of the dump: sign-ins still in force (people's and connected AI tools') and rate limits. A restore
# signs everybody out anyway, and an old backup must not bring back a sign-in stopped since. start.sh leaves the tokens
# out of its dumps as well.
EMPTIED = ("django_session", "hub_security_cache", "allauth_idp_oidc_token")
FORMAT = 1


class BackupError(Exception):
    """A failure to show to the person who asked, in their words."""


class BackupBusy(BackupError):
    def __init__(self):
        super().__init__("另一個備份、刪除或還原正在進行，請稍後再試。")


def root():
    return Path(settings.BACKUP_ROOT)


def documents():
    return Path(settings.DOCUMENT_STORAGE)


def human(size):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024


@contextmanager
def exclusive(wait=False):
    """One backup, deletion or restore at a time. start.sh takes the same lock with flock(1)."""
    root().mkdir(parents=True, exist_ok=True)
    with open(root() / ".lock", "a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            raise BackupBusy() from None
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def local_zone():
    """The host's time zone (the backup service mounts its /etc/localtime). Not datetime.astimezone(): Django
    points the process at settings.TIME_ZONE, which is not the host's."""
    try:
        with open("/etc/localtime", "rb") as stream:
            return ZoneInfo.from_file(stream, key="localtime")
    except (OSError, ValueError):
        return dt_timezone.utc


def now():
    return datetime.now(local_zone())


def new_name(kind):
    while True:
        name = f"{kind}-{now():%Y%m%d-%H%M%S}"
        if not (root() / name).exists() and not (root() / f"{name}.part").exists():
            return name
        time.sleep(1)


def database_size():
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_database_size(current_database())")
        return cursor.fetchone()[0]


def space():
    """(free, need): a backup must leave UPLOAD_MIN_FREE_BYTES free. The dump is compressed and the snapshot is
    links, so the database size is a generous estimate of what it takes."""
    return shutil.disk_usage(root()).free, settings.UPLOAD_MIN_FREE_BYTES + database_size()


def check_space():
    free, need = space()
    if free < need:
        raise BackupError(f"磁碟剩餘空間不足：剩 {human(free)}，備份至少需要 {human(need)}。")


def dump_database(target):
    """pg_dump the database Django is connected to (in tests, the test database) into a gzip file."""
    db = connection.settings_dict
    command = ["pg_dump", "--no-owner", "-h", db["HOST"] or "localhost", "-U", db["USER"], "-d", db["NAME"],
               *(f"--exclude-table-data=public.{table}" for table in EMPTIED)]
    if db.get("PORT"):
        command += ["-p", str(db["PORT"])]
    env = {**os.environ, "PGPASSWORD": db["PASSWORD"] or ""}
    with open(os.devnull, "wb") as nowhere, gzip.open(target, "wb") as out:
        try:
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=nowhere, env=env)
        except FileNotFoundError:
            raise BackupError("找不到 pg_dump，請更新到包含備份功能的映像檔。") from None
        with process:
            shutil.copyfileobj(process.stdout, out, 1 << 20)
            error = process.stderr.read().decode(errors="replace").strip()
    if process.returncode:
        raise BackupError(f"匯出資料庫失敗：{error[-300:] or process.returncode}")


def snapshot(source, target):
    """Recreate source under target with hard links (or copies across mounts). Returns (files, bytes, mode)."""
    totals = {"files": 0, "bytes": 0, "mode": "link"}

    def place(path, destination):
        if totals["mode"] == "link":
            try:
                os.link(path, destination)
                return
            except OSError as failure:
                if failure.errno != errno.EXDEV:
                    raise
                totals["mode"] = "copy"
        shutil.copy2(path, destination)

    def walk(directory, destination, top):
        destination.mkdir()
        with os.scandir(directory) as entries:
            for entry in entries:
                if top and entry.name in SKIPPED:
                    continue
                if entry.is_dir(follow_symlinks=False):
                    walk(entry.path, destination / entry.name, False)
                elif entry.is_file(follow_symlinks=False):
                    place(entry.path, destination / entry.name)
                    totals["files"] += 1
                    totals["bytes"] += entry.stat(follow_symlinks=False).st_size
        # Last, in case the mode takes away write access.
        os.chmod(destination, stat.S_IMODE(os.stat(directory).st_mode))

    walk(source, target, True)
    return totals["files"], totals["bytes"], totals["mode"]


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def counts():
    """Members, active admins and documents (not in the trash) at backup time."""
    from documents.models import Document
    from users.models import User

    return {
        "members": User.objects.count(),
        "admins": User.objects.filter(role=User.Role.ADMIN, is_active=True).count(),
        "documents": Document.objects.filter(is_trashed=False).count(),
    }


def applied_migrations():
    return sorted(f"{app}.{name}" for app, name in MigrationRecorder(connection).applied_migrations())


def create(source, actor="", progress=lambda step: None, named=lambda name: None, protect=()):
    """Make one backup. The caller holds exclusive(). Returns its name; leaves nothing behind on failure.

    named(name) is called before the database is dumped, so the dump already knows which backup it belongs to.
    protect: backups the retention rule must keep this time (the one about to be restored)."""
    kind = KINDS[source]
    check_space()
    name = new_name(kind)
    named(name)
    part = root() / f"{name}.part"
    part.mkdir(mode=0o700)
    try:
        progress("dump")
        migrations = applied_migrations()
        # Before the dump: whatever changes meanwhile counts as a change next time.
        contents = fingerprint()
        dump_database(part / DUMP)
        progress("snapshot")
        files, size, mode = snapshot(documents(), part / "documents")
        progress("finish")
        manifest = {
            "format": FORMAT,
            "name": name,
            "kind": kind,
            "source": str(source),
            "actor": actor,
            "created_at": now().isoformat(timespec="seconds"),
            "hub_version": os.environ.get("HUB_VERSION", ""),
            "revision": settings.HUB_REVISION,
            "migrations": migrations,
            "database": {"file": DUMP, "bytes": (part / DUMP).stat().st_size, "sha256": sha256(part / DUMP)},
            "documents": {"files": files, "bytes": size, "mode": mode},
            "counts": counts(),
            "fingerprint": contents,
        }
        (part / MANIFEST).write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
        part.rename(root() / name)
    except BaseException:
        shutil.rmtree(part, ignore_errors=True)
        raise
    prune(kind, protect, automatic=source == Source.SCHEDULE)
    return name


def backups(kind=None):
    """Names of the finished backups, newest first."""
    if not root().is_dir():
        return []
    found = [path.name for path in root().iterdir() if NAME.match(path.name) and path.is_dir()]
    if kind:
        found = [name for name in found if name.startswith(f"{kind}-")]
    return sorted(found, key=lambda name: name[-15:], reverse=True)  # by the time stamp at the end


def is_automatic(name):
    return (read_manifest(root() / name) or {}).get("source") == Source.SCHEDULE


def prune(kind, protect=(), automatic=False):
    """Drop the oldest beyond what is kept: KEEP, or for those the schedule made its own number. The two are
    counted apart, so that neither pushes out the other. Imported backups are neither counted nor dropped: an older
    one brought in from elsewhere would otherwise be the first to go at the next backup."""
    kept = [name for name in backups(kind) if name not in protect and read_imported(root() / name) is None
            and is_automatic(name) == automatic]
    for name in kept[BackupSchedule.current().keep if automatic else KEEP[kind]:]:
        remove(name)


def path_of(name):
    if not NAME.match(name or ""):
        raise BackupError(f"備份名稱不正確：{name}")
    path = root() / name
    if not path.is_dir():
        raise BackupError(f"找不到備份 {name}。")
    return path


def remove(name):
    shutil.rmtree(path_of(name))


def remove_unfinished():
    """A backup cut short (the service stopped half way) leaves a .part folder."""
    if root().is_dir():
        for path in root().glob("*.part"):
            shutil.rmtree(path, ignore_errors=True)


def read_manifest(path):
    try:
        manifest = json.loads((path / MANIFEST).read_text())
    except (OSError, ValueError):
        return None
    return manifest if isinstance(manifest, dict) and manifest.get("format") == FORMAT else None


def read_imported(path):
    try:
        imported = json.loads((path / IMPORTED).read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(imported, dict):
        return None
    try:
        imported["imported_at"] = datetime.fromisoformat(imported["imported_at"])
    except (KeyError, TypeError, ValueError):
        return None
    imported["file"] = str(imported.get("file") or "")[:255]
    return imported


def mark_imported(name, file):
    """Record that `name` came from start.sh backup-import, so retention leaves it alone."""
    path = path_of(name)
    if read_manifest(path) is None:
        raise BackupError(f"{name} 的 manifest.json 不存在或無法讀取。")
    record = {"imported_at": now().isoformat(timespec="seconds"), "file": os.path.basename(file or "")}
    temporary = path / f"{IMPORTED}.part"
    temporary.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(path / IMPORTED)


def files_under(path):
    for directory, _, names in os.walk(path):
        for name in names:
            yield os.path.join(directory, name)


def scan():
    """Read every backup on disk: [(manifest, frees_bytes)], plus the space all of them take together.

    A file only in this backup (link count 1) is freed by deleting it. The total counts each file once, and only
    files the site itself no longer has: every link to them is inside BACKUP_ROOT."""
    found, used = [], 0
    seen = Counter()
    sizes = {}
    for name in backups():
        path = root() / name
        manifest = read_manifest(path)
        if manifest is None:
            continue
        # The folder name is what start.sh and the admin pages use; a copied folder may carry another name inside.
        manifest["name"] = name
        manifest["imported"] = read_imported(path)
        own = sum((path / item).stat().st_size for item in (MANIFEST, DUMP) if (path / item).exists())
        used += own
        frees = own
        for file in files_under(path / "documents"):
            info = os.lstat(file)
            key = (info.st_dev, info.st_ino)
            seen[key] += 1
            sizes[key] = (info.st_nlink, info.st_size)
            if info.st_nlink == 1:
                frees += info.st_size
        found.append((manifest, frees))
    used += sum(size for key, (links, size) in sizes.items() if seen[key] >= links)
    return found, used


def refresh():
    """Mirror the backups on disk into BackupRecord and BackupState for the admin pages."""
    found, used = scan()
    try:
        disk = shutil.disk_usage(root())
    except OSError:
        disk = None
    BackupState.current()
    with transaction.atomic():
        # One refresh at a time (the service and a start.sh command may scan together); hold the state row.
        state = BackupState.objects.select_for_update().get(pk=1)
        BackupRecord.objects.all().delete()
        BackupRecord.objects.bulk_create(BackupRecord(
            name=manifest["name"], kind=manifest["kind"], source=manifest["source"], actor=manifest.get("actor", ""),
            created_at=datetime.fromisoformat(manifest["created_at"]), hub_version=manifest.get("hub_version", ""),
            revision=manifest.get("revision", ""), db_bytes=manifest["database"]["bytes"],
            file_count=manifest["documents"]["files"], file_bytes=manifest["documents"]["bytes"], frees_bytes=frees,
            mode=manifest["documents"]["mode"], members=manifest.get("counts", {}).get("members"),
            admins=manifest.get("counts", {}).get("admins"), documents=manifest.get("counts", {}).get("documents"),
            imported_at=(manifest["imported"] or {}).get("imported_at"),
            imported_from=(manifest["imported"] or {}).get("file", ""),
        ) for manifest, frees in found)
        state.scanned_at = timezone.now()
        state.used_bytes = used
        state.disk_total_bytes = disk.total if disk else None
        state.disk_free_bytes = disk.free if disk else None
        state.save(update_fields=["scanned_at", "used_bytes", "disk_total_bytes", "disk_free_bytes"])
    return found, used


def check(name):
    """Problems that make a backup unusable (empty when it is sound), and its migrations the code lacks."""
    path = path_of(name)
    manifest = read_manifest(path)
    if manifest is None:
        return ["manifest.json 不存在或無法讀取。"], []
    problems = []
    dump = path / DUMP
    if not dump.is_file():
        problems.append("缺少 db.sql.gz。")
    else:
        if sha256(dump) != manifest["database"]["sha256"]:
            problems.append("db.sql.gz 的 SHA-256 和 manifest 不符。")
        try:
            with gzip.open(dump) as stream:
                while stream.read(1 << 20):
                    pass
        except (OSError, EOFError):
            problems.append("db.sql.gz 不是完整的 gzip 檔。")
    count = sum(1 for _ in files_under(path / "documents"))
    if count != manifest["documents"]["files"]:
        problems.append(f"documents/ 有 {count} 個檔案，manifest 記錄的是 {manifest['documents']['files']} 個。")
    known = {f"{app}.{migration}" for app, migration in MigrationLoader(None, ignore_no_migrations=True).disk_migrations}
    unknown = sorted(set(manifest.get("migrations", [])) - known)
    return problems, unknown
