"""M7c R2: maintenance mode and the restore/reset engine. The database steps (recreate, import, migrate) are
replaced here; the isolated deployment runs the real ones."""
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.test import Client, TestCase, override_settings

from users.models import User

from . import engine, state, storage, worker
from .models import BackupJob, BackupRecord, Source
from .tests import BackupTestCase, fake_dump


class StateTestCase(BackupTestCase):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = Path(folder.name)
        settings = override_settings(STATE_DIR=str(self.state))
        settings.enable()
        self.addCleanup(settings.disable)


class MaintenanceTests(StateTestCase):
    def test_everything_but_health_and_the_page_waits(self):
        client = Client()
        self.assertEqual(client.get("/api/maintenance").json(), {"active": False, "finished_at": None})
        state.write(state.LAST_OPERATION, {"operation": "restore", "status": "done", "finished_at": "2026-12-05T10:31:00+08:00",
                                           "backup": "full-secret"})
        self.assertEqual(client.get("/api/maintenance").json(), {"active": False, "finished_at": "2026-12-05T10:31:00+08:00"})
        self.assertEqual(client.get("/maintenance/").status_code, 302)
        state.write(state.MAINTENANCE, {"operation": "restore", "step": "database"})
        response = client.get("/api/documents/")
        self.assertEqual(response.status_code, 503)
        self.assertTrue(response.json()["maintenance"])
        self.assertEqual(client.get("/articles/").headers["Location"], "/maintenance/")
        self.assertEqual(client.get("/api/health").status_code, 200)
        status = client.get("/api/maintenance").json()
        self.assertEqual([step["state"] for step in status["steps"]], ["done", "done", "now", "todo", "todo"])
        page = client.get("/maintenance/")
        self.assertEqual(page.status_code, 503)
        self.assertContains(page, "還原資料庫", status_code=503)
        self.assertNotContains(page, "full-", status_code=503)  # no backup names or paths on a public page

    def test_the_page_does_not_touch_the_database(self):
        state.write(state.MAINTENANCE, {"operation": "reset", "step": "database"})
        with self.assertNumQueries(0):
            self.assertEqual(Client().get("/maintenance/").status_code, 503)
            self.assertEqual(Client().get("/api/maintenance").status_code, 200)

    def test_the_status_says_nothing_secret(self):
        state.write(state.MAINTENANCE, {"operation": "reset", "step": "backup", "backup": "full-20261201-000001",
                                        "pre": "pre-reset-20261201-000002", "actor": "管理員"})
        text = json.dumps(Client().get("/api/maintenance").json(), ensure_ascii=False)
        for secret in ("full-", "pre-reset-", "管理員"):
            self.assertNotIn(secret, text)


class DocumentSwapTests(StateTestCase):
    def test_empty_and_fill_keep_the_mounted_videos_folder(self):
        videos = self.documents / "videos"
        inode = videos.stat().st_ino
        name = self.make()
        trash = self.root / ".trash-test"
        engine.empty_documents(trash)
        self.assertEqual(sorted(p.name for p in self.documents.iterdir()), ["videos"])
        self.assertEqual(list(videos.iterdir()), [])
        self.assertEqual(videos.stat().st_ino, inode)
        self.assertTrue((trash / "versions/d1/v1").exists())
        engine.fill_documents(self.root / name / "documents")
        self.assertEqual((self.documents / "versions/d1/v1").read_bytes(), b"# one\n")
        self.assertTrue((videos / "d1/v1.mp4").exists())
        self.assertEqual(videos.stat().st_ino, inode)
        self.assertEqual(videos.stat().st_mode & 0o777, 0o750)

    def test_put_back_undoes_emptying(self):
        trash = self.root / ".trash-test"
        engine.empty_documents(trash)
        engine.put_back(trash)
        self.assertEqual((self.documents / "versions/d1/v1").read_bytes(), b"# one\n")
        self.assertTrue((self.documents / "videos/d1/v1.mp4").exists())


class FakeDatabase:
    """Stands in for recreate/import/migrate: remembers what the site's database 'holds'."""

    def __init__(self, test, fail_import=False):
        self.holds = "current"
        self.calls = []
        self.fail_import = fail_import
        test.patches = [patch.object(engine, "recreate_database", side_effect=self.recreate),
                        patch.object(engine, "import_dump", side_effect=self.imported),
                        patch.object(engine, "after_database", side_effect=lambda: self.calls.append("after")),
                        patch.object(storage, "dump_database", side_effect=fake_dump)]
        for item in test.patches:
            item.start()
            test.addCleanup(item.stop)

    def recreate(self):
        self.calls.append("recreate")
        self.holds = "empty"

    def imported(self, path):
        self.calls.append(f"import {path.parent.name}")
        if self.fail_import and not path.parent.name.startswith("pre-"):
            raise storage.BackupError("匯入資料庫失敗：測試")
        self.holds = path.parent.name


@patch("documents.consistency.inspect_storage", return_value=(3, [], ["x"]))
class EngineTests(StateTestCase):
    def test_restore(self, _):
        name = self.make()
        (self.documents / "versions/d1/v2").write_bytes(b"later")
        db = FakeDatabase(self)
        seen = []
        result = engine.run("restore", name=name, actor="管理員", say=seen.append)
        self.assertEqual(result["status"], "done")
        self.assertEqual(db.holds, name)
        self.assertFalse((self.documents / "versions/d1/v2").exists())
        self.assertTrue(result["pre"].startswith("pre-restore-"))
        self.assertEqual((result["missing"], result["extra"]), (0, 1))
        self.assertFalse(state.in_maintenance())
        self.assertEqual(state.read(state.LAST_OPERATION)["status"], "done")
        self.assertEqual(seen, ["備份目前的狀態", "資料庫", "檔案", "資料庫結構"])
        self.assertEqual(list(self.root.glob(".trash-*")), [])

    def test_a_failed_import_rolls_back_to_the_pre_restore_backup(self, _):
        name = self.make()
        (self.documents / "versions/d1/v2").write_bytes(b"later")
        db = FakeDatabase(self, fail_import=True)
        result = engine.run("restore", name=name)
        self.assertEqual((result["status"], result["undone"]), ("failed", "rolled_back"))
        self.assertIn("測試", result["error"])
        self.assertEqual(db.holds, result["pre"])
        self.assertEqual((self.documents / "versions/d1/v2").read_bytes(), b"later")
        self.assertFalse(state.in_maintenance())

    def test_a_damaged_backup_changes_nothing(self, _):
        name = self.make()
        (self.root / name / "db.sql.gz").write_bytes(b"x")
        db = FakeDatabase(self)
        result = engine.run("restore", name=name)
        self.assertEqual((result["status"], result["undone"]), ("failed", "nothing_changed"))
        self.assertIn("不完整", result["error"])
        self.assertEqual(db.calls, [])
        self.assertEqual(state.read(state.LAST_OPERATION)["status"], "failed")
        self.assertFalse(state.in_maintenance())

    def test_reset(self, _):
        db = FakeDatabase(self)
        result = engine.run("reset", actor="管理員")
        self.assertEqual(result["status"], "done")
        self.assertTrue(result["pre"].startswith("pre-reset-"))
        self.assertEqual(db.holds, "empty")
        self.assertEqual(sorted(p.name for p in self.documents.iterdir()), ["videos"])
        self.assertTrue((self.root / result["pre"] / "documents/versions/d1/v1").exists())

    def test_reset_without_a_backup(self, _):
        FakeDatabase(self)
        result = engine.run("reset", skip_backup=True)
        self.assertEqual((result["status"], result["pre"]), ("done", None))
        self.assertFalse(any(name.startswith("pre-reset-") for name in self.names()))

    def test_recover_undoes_an_interrupted_operation(self, _):
        db = FakeDatabase(self)
        pre = self.make(Source.PRE_RESTORE)
        state.write(state.MAINTENANCE, {"operation": "restore", "step": "files", "backup": "full-x", "pre": pre})
        result = engine.recover()
        self.assertEqual(result["undone"], "rolled_back")
        self.assertEqual(db.holds, pre)
        self.assertFalse(state.in_maintenance())
        self.assertIsNone(engine.recover())


@patch("documents.consistency.inspect_storage", return_value=(3, [], []))
class WorkerSiteTests(StateTestCase):
    def test_a_queued_restore_runs_and_is_audited(self, _):
        name = self.make()
        FakeDatabase(self)
        job = BackupJob.objects.create(kind=BackupJob.Kind.RESTORE, source=Source.ADMIN, name=name, requested_by=self.admin)
        worker.execute(worker.claim())
        job.refresh_from_db()
        self.assertEqual(job.status, "done")
        self.assertTrue(self.admin.__class__.objects.filter(pk=self.admin.pk).exists())
        from users.models import AuditLog
        self.assertTrue(AuditLog.objects.filter(action="site_restore", metadata__backup=name).exists())

    def test_a_reset_job_honours_skip_backup(self, _):
        FakeDatabase(self)
        BackupJob.objects.create(kind=BackupJob.Kind.RESET, source=Source.ADMIN, options={"skip_backup": True})
        job = worker.execute(worker.claim())
        self.assertEqual(job.status, "done")
        self.assertIsNone(state.read(state.LAST_OPERATION)["pre"])


class CountsTests(BackupTestCase):
    def test_backups_record_what_they_hold(self):
        User.objects.create_user("viewer", "viewer@example.test", role=User.Role.VIEWER)
        name = self.make()
        manifest = json.loads((self.root / name / "manifest.json").read_text())
        self.assertEqual(manifest["counts"], {"members": 2, "admins": 1, "documents": 0})
        storage.refresh()
        record = BackupRecord.objects.get(name=name)
        self.assertEqual((record.members, record.admins, record.documents), (2, 1, 0))


class FormerBackupsTests(TestCase):
    def test_a_manifest_without_counts_still_lists(self):
        with tempfile.TemporaryDirectory() as root, override_settings(BACKUP_ROOT=root):
            folder = Path(root) / "full-20261201-000001"
            (folder / "documents").mkdir(parents=True)
            (folder / "db.sql.gz").write_bytes(b"")
            (folder / "manifest.json").write_text(json.dumps({
                "format": 1, "name": folder.name, "kind": "full", "source": "command", "created_at": "2026-12-01T00:00:01+08:00",
                "database": {"bytes": 0, "sha256": ""}, "documents": {"files": 0, "bytes": 0, "mode": "link"}}))
            storage.refresh()
            self.assertIsNone(BackupRecord.objects.get().members)


class SetupAfterResetTests(StateTestCase):
    def test_a_reset_reopens_setup_in_a_process_that_keeps_running(self):
        from users import setup
        from users.models import SetupState

        self.addCleanup(setup.reset_cache)
        setup.close_setup()
        self.assertFalse(setup.pending())
        SetupState.objects.filter(pk=1).update(completed_at=None)  # what a reset leaves behind
        self.assertFalse(setup.pending())  # remembered while nothing was restored or reset
        state.write(state.LAST_OPERATION, {"operation": "reset", "status": "done"})
        self.assertTrue(setup.pending())


class AfterDatabaseTests(StateTestCase):
    @patch("backups.engine.call_command")
    def test_the_service_counts_as_seen_after_a_restore(self, _):
        from datetime import timedelta

        from django.utils import timezone

        from .models import BackupState
        stale = BackupState.current()
        stale.worker_seen_at = timezone.now() - timedelta(hours=3)  # what the restored row says
        stale.save()
        engine.after_database()
        self.assertGreater(BackupState.current().worker_seen_at, timezone.now() - timedelta(minutes=1))
