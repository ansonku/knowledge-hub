"""M7c: restore a backup or reset the site from inside the backup service (docs/docs/RESET_RESTORE_PLAN.md).

No container is stopped and nothing needs root. While it runs, state/maintenance.json makes the web app answer
with the maintenance page. The order is the one start.sh uses:

    restore: check → pre-restore backup → recreate the database and import the dump → swap documents/ → migrate
    reset:   pre-reset backup (unless skipped) → recreate the database → empty documents/ → migrate, reopen setup

Anything that fails after the site has started to change is undone from the backup made at the start. How it
ended goes to state/last-operation.json, since the database the job row lived in may be gone.

documents/ and documents/videos/ are mount points (the backend mounts the first, nginx the second), so they are
never renamed: their contents move instead.
"""
import errno
import gzip
import io
import os
import shutil
import subprocess
from datetime import datetime

from django.core.management import call_command
from django.db import connection
from django.utils import timezone

from . import state, storage
from .models import BackupJob, BackupSchedule, BackupState, Source

MOUNTED = {"videos"}  # folders under documents/ that another container mounts by themselves
PRE = {"restore": Source.PRE_RESTORE, "reset": Source.PRE_RESET}
CHANGED = ("database", "files", "migrate")


def stamp():
    return datetime.now(storage.local_zone()).strftime("%Y%m%d-%H%M%S")


def now():
    return storage.now().isoformat(timespec="seconds")


# ---- Database --------------------------------------------------------------------------------------------
def psql(database, *arguments):
    db = connection.settings_dict
    command = ["psql", "-q", "-v", "ON_ERROR_STOP=1", "-h", db["HOST"] or "localhost", "-U", db["USER"], "-d", database]
    if db.get("PORT"):
        command += ["-p", str(db["PORT"])]
    return command + list(arguments), {**os.environ, "PGPASSWORD": db["PASSWORD"] or ""}


def recreate_database():
    name = connection.settings_dict["NAME"]
    connection.close()
    command, env = psql("postgres", "-c", f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)', "-c", f'CREATE DATABASE "{name}"')
    done = subprocess.run(command, env=env, stdin=subprocess.DEVNULL, capture_output=True)
    if done.returncode:
        raise storage.BackupError(f"無法重建資料庫：{done.stderr.decode(errors='replace').strip()[-300:]}")


def import_dump(path):
    command, env = psql(connection.settings_dict["NAME"])
    with gzip.open(path) as dump, subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                                    stderr=subprocess.PIPE) as process:
        try:
            shutil.copyfileobj(dump, process.stdin, 1 << 20)
        except BrokenPipeError:
            pass  # psql stopped at an error; its message says which
        process.stdin.close()
        error = process.stderr.read().decode(errors="replace").strip()
    if process.returncode:
        raise storage.BackupError(f"匯入資料庫失敗：{error[-300:] or process.returncode}")


def after_database():
    """What the backend does at start, now that its database changed under it; everyone signs in again."""
    from django.contrib.sessions.models import Session

    call_command("migrate", interactive=False, verbosity=0)
    call_command("createcachetable", verbosity=0)
    Session.objects.all().delete()
    call_command("prepare_setup", stdout=io.StringIO())
    call_command("prepare_video_storage", stdout=io.StringIO())
    settle_jobs()
    storage.refresh()
    # The restored schedule is of backup time: what came due since then is past.
    BackupSchedule.objects.filter(pk=1).update(
        handled_until=None, next_run_at=None, retries=0, retry_at=None, prune_now=False, last_ok_at=timezone.now())
    # The restored state row says when the service was seen at backup time; it is here now.
    BackupState.objects.filter(pk=1).update(worker_seen_at=timezone.now())


def clear_unreadable_mfa():
    """Two-factor secrets are encrypted with MFA_ENCRYPTION_KEY from .env. A backup from a site with another key
    (a new host without the old .env) restores secrets nobody can check: remove every authenticator, so that people
    set two-factor up again instead of being locked out. Returns whether that happened."""
    from allauth.mfa.models import Authenticator

    from users.security import mfa_cipher
    cipher = mfa_cipher()
    for authenticator in Authenticator.objects.filter(type=Authenticator.Type.TOTP):
        try:
            cipher.decrypt(str(authenticator.data.get("secret", "")).encode())
        except Exception:  # noqa: BLE001 - InvalidToken, or a secret that is not even a token
            Authenticator.objects.all().delete()
            return True
    return False


def settle_jobs():
    """A restored database still holds the jobs that were running when its dump was taken."""
    finished = set(storage.backups())
    for job in BackupJob.objects.filter(status=BackupJob.Status.RUNNING):
        done = job.kind == BackupJob.Kind.CREATE and job.name in finished
        BackupJob.objects.filter(pk=job.pk).update(
            status=BackupJob.Status.DONE if done else BackupJob.Status.FAILED,
            error="" if done else "這筆工作在還原或重設時中斷。", finished_at=storage.now())


# ---- Files -------------------------------------------------------------------------------------------------
def place(source, target):
    try:
        os.link(source, target)
    except OSError as failure:
        if failure.errno != errno.EXDEV:
            raise
        shutil.copy2(source, target)


def empty_documents(trash):
    """Move everything under documents/ into trash (the same filesystem, so these are renames)."""
    trash.mkdir(parents=True, exist_ok=True)
    root = storage.documents()
    for entry in list(root.iterdir()):
        if entry.name in MOUNTED and entry.is_dir():
            (trash / entry.name).mkdir(exist_ok=True)
            for item in list(entry.iterdir()):
                shutil.move(str(item), str(trash / entry.name / item.name))
        else:
            shutil.move(str(entry), str(trash / entry.name))


def fill_documents(snapshot):
    """Link a backup's documents/ into the emptied documents/."""
    root = storage.documents()
    for entry in snapshot.iterdir():
        target = root / entry.name
        if entry.is_dir():
            if entry.name in MOUNTED and target.is_dir():
                for item in entry.iterdir():
                    if item.is_dir():
                        storage.snapshot(item, target / item.name)
                    else:
                        place(item, target / item.name)
                os.chmod(target, os.stat(entry).st_mode & 0o7777)
            else:
                storage.snapshot(entry, target)
        else:
            place(entry, target)


def put_back(trash):
    """Undo empty_documents() when nothing else is available (a reset without a backup)."""
    root = storage.documents()
    for entry in list(trash.iterdir()):
        if entry.name in MOUNTED and (root / entry.name).is_dir():
            for item in list(entry.iterdir()):
                shutil.move(str(item), str(root / entry.name / item.name))
        elif not (root / entry.name).exists():
            shutil.move(str(entry), str(root / entry.name))


# ---- Running ------------------------------------------------------------------------------------------------
def bring_back(name, trash):
    """Make the site exactly the given backup: database and documents."""
    folder = storage.path_of(name)
    recreate_database()
    import_dump(folder / storage.DUMP)
    empty_documents(trash)
    fill_documents(folder / "documents")
    after_database()


def check(name):
    problems, unknown = storage.check(name)
    if problems:
        raise storage.BackupError(f"{name} 不完整，不能用來還原：{' '.join(problems)}")
    if unknown:
        raise storage.BackupError(f"{name} 比目前的程式新（有目前程式沒有的資料庫遷移），請先更新到備份時的版本再還原。")


def run(operation, *, name="", actor="", skip_backup=False, say=lambda text: None, extra=None):
    """Restore `name` or reset the site. The caller holds storage.exclusive(). Returns the result it also saves.

    Every failure is reported in the result (a backup that cannot be restored changes nothing), and undone once
    the site has started to change. A restore always backs up first."""
    if operation not in ("restore", "reset"):
        raise ValueError(operation)
    if operation == "restore":
        skip_backup = False
    flag = {"operation": operation, "step": None, "backup": name, "pre": None, "actor": actor, "started_at": now()}
    result = {"operation": operation, "backup": name, "actor": actor, "started_at": flag["started_at"], "status": "failed"}
    trash = storage.root() / f".trash-{stamp()}"
    labels = {"backup": "備份目前的狀態", "database": "資料庫", "files": "檔案", "migrate": "資料庫結構", "rollback": "換回原本的狀態"}

    def step(key):
        flag["step"] = key
        state.write(state.MAINTENANCE, flag)
        say(labels[key])

    state.remove(state.LAST_OPERATION)
    try:
        if operation == "restore":
            check(name)
        if not skip_backup:
            step("backup")
            flag["pre"] = storage.create(PRE[operation], actor or "管理中心", protect={name} if name else ())
            state.write(state.MAINTENANCE, flag)
        step("database")
        recreate_database()
        if operation == "restore":
            import_dump(storage.path_of(name) / storage.DUMP)
        step("files")
        empty_documents(trash)
        if operation == "restore":
            fill_documents(storage.path_of(name) / "documents")
        step("migrate")
        after_database()
        if operation == "restore":
            result["mfa_cleared"] = clear_unreadable_mfa()
        from documents.consistency import inspect_storage
        _, missing, unreferenced = inspect_storage()
        result.update(status="done", missing=len(missing), extra=len(unreferenced))
        shutil.rmtree(trash, ignore_errors=True)
    except Exception as failure:  # noqa: BLE001 - every failure is reported, and undone where possible
        result["error"] = str(failure) if isinstance(failure, storage.BackupError) else f"發生未預期的錯誤：{failure}"
        if flag["step"] in CHANGED or flag["step"] == "rollback":
            result.update(undo(operation, flag, trash, step))
        else:
            result["undone"] = "nothing_changed"
    finally:
        result["pre"] = flag["pre"]
        result["finished_at"] = now()
        if extra:
            result.update(extra)
        state.write(state.LAST_OPERATION, result)
        state.remove(state.MAINTENANCE)
    return result


def undo(operation, flag, trash, step):
    """After a failure part way: back to the backup made at the start, or (a reset without one) finish emptying."""
    try:
        if flag["pre"]:
            step("rollback")
            bring_back(flag["pre"], trash.with_name(trash.name + "-rollback"))
            shutil.rmtree(trash, ignore_errors=True)
            shutil.rmtree(trash.with_name(trash.name + "-rollback"), ignore_errors=True)
            return {"undone": "rolled_back"}
        if operation == "reset":
            recreate_database()
            empty_documents(trash)
            after_database()
            return {"undone": "finished_reset", "kept": trash.name}
        put_back(trash)
        return {"undone": "files_put_back"}
    except Exception as failure:  # noqa: BLE001
        return {"undone": "failed", "undo_error": str(failure), "kept": trash.name}


def recover(say=lambda text: None):
    """At start: a restore or reset that was cut short (the service stopped) is undone like a failure."""
    flag = state.read(state.MAINTENANCE)
    if flag is None:
        return None
    operation = flag.get("operation", "restore")
    result = {"operation": operation, "backup": flag.get("backup", ""), "actor": flag.get("actor", ""),
              "started_at": flag.get("started_at"), "status": "failed", "pre": flag.get("pre"),
              "error": "backup 服務在進行中重新啟動，這次的操作沒有完成。"}
    trash = storage.root() / f".trash-{stamp()}"

    def step(key):
        flag["step"] = key
        state.write(state.MAINTENANCE, flag)
        say(key)

    if flag.get("step") in CHANGED or flag.get("step") == "rollback":
        result.update(undo(operation, flag, trash, step))
    else:
        result["undone"] = "nothing_changed"
    result["finished_at"] = now()
    state.write(state.LAST_OPERATION, result)
    state.remove(state.MAINTENANCE)
    return result
