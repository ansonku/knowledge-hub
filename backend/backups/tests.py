import errno
import gzip
import io
import json
import os
import shutil
import tempfile
from collections import namedtuple
from itertools import count
from pathlib import Path
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from users.models import AuditLog, User

from . import storage, worker
from .models import BackupJob, BackupRecord, BackupState, Source


def fake_dump(target):
    with gzip.open(target, "wb") as stream:
        stream.write(b"-- dump\n")


class BackupTestCase(TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name)
        self.documents = base / "documents"
        self.root = base / "backups" / "site"
        self.root.mkdir(parents=True)
        settings = override_settings(DOCUMENT_STORAGE=str(self.documents), BACKUP_ROOT=str(self.root), UPLOAD_MIN_FREE_BYTES=0)
        settings.enable()
        self.addCleanup(settings.disable)
        self.write("versions/d1/v1", b"# one\n")
        self.write("images/d1/i1.png", b"png" * 100)
        self.write("videos/d1/v1.mp4", b"mp4" * 1000)
        self.write("staging/upload", b"half")
        self.write("setup-code.txt", b"123456")
        os.chmod(self.documents / "videos", 0o750)
        self.admin = User.objects.create_user("admin", "admin@example.test", role=User.Role.ADMIN, display_name="管理員")

    def write(self, relative, content):
        path = self.documents / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def names(self):
        return sorted(path.name for path in self.root.iterdir() if not path.name.startswith("."))

    def make(self, source=Source.COMMAND):
        with storage.exclusive():
            return storage.create(source)

    def sequential_names(self):
        numbers = count(1)
        return patch.object(storage, "new_name", side_effect=lambda kind: f"{kind}-20261201-{next(numbers):06d}")


class CreateTests(BackupTestCase):
    def test_a_backup_has_the_database_a_snapshot_and_a_manifest(self):
        name = self.make()
        self.assertRegex(name, r"^full-\d{8}-\d{6}$")
        self.assertEqual(self.names(), [name])
        folder = self.root / name
        with gzip.open(folder / "db.sql.gz") as stream:
            self.assertIn(b"CREATE TABLE", stream.read())
        snapshot = folder / "documents"
        for relative in ("versions/d1/v1", "images/d1/i1.png", "videos/d1/v1.mp4"):
            self.assertEqual((snapshot / relative).stat().st_ino, (self.documents / relative).stat().st_ino, relative)
        self.assertFalse((snapshot / "staging").exists())
        self.assertFalse((snapshot / "setup-code.txt").exists())
        self.assertEqual((snapshot / "videos").stat().st_mode & 0o777, 0o750)
        manifest = json.loads((folder / "manifest.json").read_text())
        self.assertEqual(manifest["kind"], "full")
        self.assertEqual(manifest["source"], "command")
        self.assertEqual(manifest["documents"], {"files": 3, "bytes": 6 + 300 + 3000, "mode": "link"})
        self.assertEqual(manifest["database"]["sha256"], storage.sha256(folder / "db.sql.gz"))
        self.assertIn("backups.0001_initial", manifest["migrations"])

    def test_pre_restore_backups_have_their_own_name(self):
        self.assertTrue(self.make(Source.PRE_RESTORE).startswith("pre-restore-"))

    def test_pre_reset_backups_are_kept_apart(self):
        with self.sequential_names(), patch.object(storage, "dump_database", side_effect=fake_dump):
            for _ in range(4):
                self.make(Source.PRE_RESET)
            self.make()
        names = self.names()
        self.assertEqual([n for n in names if n.startswith("pre-reset-")], [f"pre-reset-20261201-{n:06d}" for n in range(2, 5)])
        self.assertEqual(len([n for n in names if n.startswith("full-")]), 1)
        self.assertEqual(storage.path_of(names[-1]).name, names[-1])

    def test_files_are_copied_when_links_cannot_cross_mounts(self):
        with patch.object(storage.os, "link", side_effect=OSError(errno.EXDEV, "cross-device")):
            name = self.make()
        copied = self.root / name / "documents" / "versions/d1/v1"
        self.assertEqual(copied.read_bytes(), b"# one\n")
        self.assertNotEqual(copied.stat().st_ino, (self.documents / "versions/d1/v1").stat().st_ino)
        self.assertEqual(json.loads((self.root / name / "manifest.json").read_text())["documents"]["mode"], "copy")

    def test_a_failure_leaves_nothing_behind(self):
        with patch.object(storage, "snapshot", side_effect=OSError("disk gone")), self.assertRaises(OSError):
            self.make()
        self.assertEqual(self.names(), [])

    def test_too_little_disk_space_is_refused(self):
        Usage = namedtuple("Usage", "total used free")
        with patch.object(storage.shutil, "disk_usage", return_value=Usage(10, 9, 1)), \
                self.assertRaisesMessage(storage.BackupError, "磁碟剩餘空間不足"):
            self.make()
        self.assertEqual(self.names(), [])

    def test_keeps_seven_full_and_three_pre_restore_backups(self):
        with self.sequential_names(), patch.object(storage, "dump_database", side_effect=fake_dump):
            for _ in range(4):
                self.make(Source.PRE_RESTORE)
            for _ in range(9):
                self.make()
        names = self.names()
        self.assertEqual([name for name in names if name.startswith("full-")], [f"full-20261201-{n:06d}" for n in range(7, 14)])
        self.assertEqual([name for name in names if name.startswith("pre-restore-")], [f"pre-restore-20261201-{n:06d}" for n in range(2, 5)])

    def test_the_backup_about_to_be_restored_is_kept(self):
        with self.sequential_names(), patch.object(storage, "dump_database", side_effect=fake_dump):
            oldest = self.make(Source.PRE_RESTORE)
            for _ in range(2):
                self.make(Source.PRE_RESTORE)
            with storage.exclusive():
                storage.create(Source.PRE_RESTORE, protect={oldest})
        self.assertIn(oldest, self.names())
        self.assertEqual(len([name for name in self.names() if name.startswith("pre-restore-")]), 4)


class ImportedTests(BackupTestCase):
    """Backups brought in by start.sh backup-import (imported.json)."""

    def test_imported_backups_are_not_counted_or_pruned(self):
        with self.sequential_names(), patch.object(storage, "dump_database", side_effect=fake_dump):
            oldest = self.make()
            storage.mark_imported(oldest, "/mnt/usb/knowledge-hub-full.tar")
            for _ in range(9):
                self.make()
        names = [name for name in self.names() if name.startswith("full-")]
        self.assertIn(oldest, names)
        # Seven ordinary ones besides the imported one.
        self.assertEqual(len(names), 8)
        self.assertEqual(names[1:], [f"full-20261201-{n:06d}" for n in range(4, 11)])

    def test_the_marker_reaches_the_list_and_the_api(self):
        name = self.make()
        storage.refresh()
        self.assertIsNone(BackupRecord.objects.get(name=name).imported_at)
        storage.mark_imported(name, "/somewhere/knowledge-hub-full.tar")
        storage.refresh()
        record = BackupRecord.objects.get(name=name)
        self.assertIsNotNone(record.imported_at)
        self.assertEqual(record.imported_from, "knowledge-hub-full.tar")
        # The manifest is left as it was made, and the backup still checks out.
        self.assertNotIn("imported", json.loads((self.root / name / "manifest.json").read_text()))
        self.assertEqual(storage.check(name), ([], []))
        from .api import record_data
        self.assertEqual(record_data(record)["imported"]["file"], "knowledge-hub-full.tar")

    def test_a_broken_marker_is_ignored(self):
        name = self.make()
        (self.root / name / storage.IMPORTED).write_text("not json")
        storage.refresh()
        self.assertIsNone(BackupRecord.objects.get(name=name).imported_at)

    def test_marking_needs_a_real_backup(self):
        with self.assertRaisesMessage(storage.BackupError, "找不到備份"):
            storage.mark_imported("full-20261201-000001", "x.tar")
        (self.root / "full-20261201-000002").mkdir()
        with self.assertRaisesMessage(storage.BackupError, "manifest.json"):
            storage.mark_imported("full-20261201-000002", "x.tar")


class SpaceTests(BackupTestCase):
    def test_sizes_read_naturally(self):
        self.assertEqual([storage.human(n) for n in (512, 1536, 5 * 1024**3, int(14.4 * 1024**4))],
                         ["512 B", "1.5 KB", "5.0 GB", "14.4 TB"])

    def test_freed_and_used_space_count_each_file_once(self):
        with self.sequential_names():
            first = self.make()
            gone = self.write("versions/d1/v2", b"x" * 5000)
            second = self.make()
        (self.documents / "videos/d1/v1.mp4").unlink()  # in both backups
        gone.unlink()  # only in the second
        storage.refresh()
        records = {record.name: record for record in BackupRecord.objects.all()}
        own = {name: sum((self.root / name / item).stat().st_size for item in ("db.sql.gz", "manifest.json")) for name in (first, second)}
        self.assertEqual(records[first].frees_bytes, own[first])
        self.assertEqual(records[second].frees_bytes, own[second] + 5000)
        self.assertEqual(BackupState.current().used_bytes, own[first] + own[second] + 5000 + 3000)

    def test_a_copied_folder_is_listed_under_its_own_name(self):
        name = self.make()
        copy = self.root / "full-20261201-000001"
        shutil.copytree(self.root / name, copy)
        storage.refresh()
        self.assertEqual(sorted(BackupRecord.objects.values_list("name", flat=True)), sorted([name, copy.name]))

    def test_a_folder_without_a_manifest_is_not_listed(self):
        (self.root / "full-20261201-000001").mkdir()
        storage.refresh()
        self.assertFalse(BackupRecord.objects.exists())


class CheckTests(BackupTestCase):
    def test_a_sound_backup_passes(self):
        self.assertEqual(storage.check(self.make()), ([], []))

    def test_a_damaged_dump_or_missing_file_is_reported(self):
        name = self.make()
        (self.root / name / "db.sql.gz").write_bytes(b"not gzip")
        (self.root / name / "documents/versions/d1/v1").unlink()
        problems, _ = storage.check(name)
        self.assertEqual(len(problems), 3, problems)

    def test_migrations_this_code_lacks_are_reported(self):
        name = self.make()
        manifest_path = self.root / name / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["migrations"].append("documents.9999_from_the_future")
        manifest_path.write_text(json.dumps(manifest))
        self.assertEqual(storage.check(name), ([], ["documents.9999_from_the_future"]))

    def test_names_outside_the_pattern_are_refused(self):
        for name in ("../documents", "full-1", "", "full-20261201-000001/.."):
            with self.assertRaises(storage.BackupError):
                storage.path_of(name)


class WorkerTests(BackupTestCase):
    def queue(self, kind=BackupJob.Kind.CREATE, **fields):
        return BackupJob.objects.create(kind=kind, source=Source.ADMIN, requested_by=self.admin, **fields)

    def test_a_queued_backup_is_made_and_audited(self):
        self.queue()
        job = worker.claim()
        self.assertEqual(job.status, BackupJob.Status.RUNNING)
        self.assertIsNone(worker.claim())
        worker.execute(job)
        job.refresh_from_db()
        self.assertEqual((job.status, job.step), (BackupJob.Status.DONE, BackupJob.Step.FINISH))
        self.assertEqual(self.names(), [job.name])
        record = BackupRecord.objects.get(name=job.name)
        self.assertEqual((record.source, record.actor), ("admin", "管理員"))
        entry = AuditLog.objects.get(action="backup_create")
        self.assertEqual((entry.actor, entry.metadata), (self.admin, {"backup": job.name}))

    def test_a_queued_deletion_removes_the_backup(self):
        name = self.make()
        self.queue(BackupJob.Kind.DELETE, name=name)
        worker.execute(worker.claim())
        self.assertEqual(self.names(), [])
        self.assertFalse(BackupRecord.objects.exists())
        self.assertTrue(AuditLog.objects.filter(action="backup_delete", metadata__backup=name).exists())

    def test_a_failure_is_recorded_with_its_reason(self):
        self.queue()
        with patch.object(storage, "dump_database", side_effect=storage.BackupError("匯出資料庫失敗：連不上")):
            job = worker.execute(worker.claim())
        self.assertEqual((job.status, job.error), (BackupJob.Status.FAILED, "匯出資料庫失敗：連不上"))
        self.assertEqual(self.names(), [])
        self.assertTrue(AuditLog.objects.filter(action="backup_create_failed", metadata__error="匯出資料庫失敗：連不上").exists())

    def test_one_job_at_a_time(self):
        self.queue()
        job = worker.claim()
        with storage.exclusive():
            worker.execute(job, wait=False)
        self.assertEqual(job.status, BackupJob.Status.FAILED)
        self.assertIn("正在進行", job.error)

    def test_after_a_restore_the_job_that_made_the_backup_counts_as_done(self):
        name = self.make()
        made = self.queue(status=BackupJob.Status.RUNNING, name=name)
        worker.recover()
        made.refresh_from_db()
        self.assertEqual((made.status, made.error), (BackupJob.Status.DONE, ""))

    def test_the_name_is_recorded_before_the_dump(self):
        self.queue()
        job = worker.claim()
        seen = []
        with patch.object(storage, "dump_database", side_effect=lambda target: (seen.append(BackupJob.objects.get(pk=job.pk).name), fake_dump(target))):
            worker.execute(job)
        self.assertEqual(seen, [job.name])

    def test_recovering_after_a_restart(self):
        running = self.queue(status=BackupJob.Status.RUNNING)
        (self.root / "full-20261201-000001.part").mkdir()
        worker.recover()
        running.refresh_from_db()
        self.assertEqual((running.status, running.error), (BackupJob.Status.FAILED, worker.INTERRUPTED))
        self.assertEqual(self.names(), [])
        self.assertIsNotNone(BackupState.current().scanned_at)


class CommandTests(BackupTestCase):
    def run_command(self, *args):
        out = io.StringIO()
        call_command("backup", *args, stdout=out, stderr=io.StringIO(), skip_checks=False)
        return out.getvalue()

    def test_create_list_info_delete(self):
        output = self.run_command("create")
        self.assertIn("==> 匯出資料庫", output)
        self.assertIn("完成：full-", output)
        name = self.names()[0]
        self.assertEqual(BackupRecord.objects.get().source, "command")
        self.assertIn(name, self.run_command("list"))
        self.assertIn("刪除可釋出", self.run_command("info", name))
        self.assertIn("可以還原", self.run_command("check", name))
        self.assertIn(f"已刪除 {name}", self.run_command("delete", name))
        self.assertEqual(self.names(), [])
        self.assertIn("還沒有任何備份", self.run_command("list"))

    def test_adopt_marks_an_imported_backup(self):
        name = self.make()
        self.assertIn(f"已登記 {name}", self.run_command("adopt", name, "--file", "/mnt/usb/knowledge-hub-x.tar"))
        listing = self.run_command("list")
        self.assertIn("匯入", listing)
        self.assertIn("不會自動刪除", listing)
        self.assertIn("從 knowledge-hub-x.tar", self.run_command("info", name))
        with self.assertRaisesMessage(CommandError, "找不到備份"):
            self.run_command("adopt", "full-20261201-000009")

    def test_space_says_whether_a_backup_fits(self):
        self.assertIn("備份至少需要", self.run_command("space"))
        with patch.object(storage, "space", return_value=(1024**3, 3 * 1024**3)), self.assertRaises(CommandError) as raised:
            self.run_command("space")
        self.assertEqual(raised.exception.returncode, 4)

    def test_a_failed_create_exits_with_the_reason(self):
        with patch.object(storage, "dump_database", side_effect=storage.BackupError("匯出資料庫失敗：連不上")), \
                self.assertRaisesMessage(CommandError, "匯出資料庫失敗：連不上"):
            self.run_command("create")

    def test_unknown_backups_and_newer_backups(self):
        with self.assertRaisesMessage(CommandError, "找不到備份"):
            self.run_command("delete", "full-20261201-000001")
        name = self.make()
        manifest_path = self.root / name / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["migrations"].append("documents.9999_from_the_future")
        manifest_path.write_text(json.dumps(manifest))
        with self.assertRaises(CommandError) as raised:
            self.run_command("check", name)
        self.assertEqual(raised.exception.returncode, 3)
