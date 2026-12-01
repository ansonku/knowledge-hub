"""M7c: small files the backup service and the web app share, outside the database.

A restore or reset replaces the database, so what must survive it lives here, in settings.STATE_DIR
(the deployment's state/ folder; the backup service writes it, the web app mounts it read-only):

    maintenance.json      present while a restore or reset runs: the web app answers with the maintenance page
    last-operation.json   how the last restore or reset ended, shown in the admin pages and the setup wizard
"""
import json
import os
import tempfile
from pathlib import Path

from django.conf import settings

MAINTENANCE = "maintenance.json"
LAST_OPERATION = "last-operation.json"


def folder():
    return Path(settings.STATE_DIR)


def read(name):
    try:
        data = json.loads((folder() / name).read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write(name, data):
    """Replace the file in one step, so a reader never sees half of it."""
    folder().mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=folder(), prefix=f".{name}.")
    with os.fdopen(handle, "w") as stream:
        json.dump(data, stream, ensure_ascii=False, default=str)
    os.chmod(temporary, 0o640)
    os.replace(temporary, folder() / name)


def remove(name):
    (folder() / name).unlink(missing_ok=True)


def in_maintenance():
    return (folder() / MAINTENANCE).exists()
