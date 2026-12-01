from datetime import timedelta

from django.test import Client, TestCase
from django.utils import timezone

from users.models import User

from .models import BackupJob, BackupRecord, BackupState, Source

URL = "/api/admin/backups/"


def online(seconds_ago=0):
    state = BackupState.current()
    state.worker_seen_at = timezone.now() - timedelta(seconds=seconds_ago)
    state.save()


class BackupApiTests(TestCase):
    """M7a.2: the backup section of 系統 › 維護與備份."""

    def setUp(self):
        self.admin = User.objects.create_user("admin", "admin@example.test", role=User.Role.ADMIN, display_name="管理員")
        self.client.force_login(self.admin)
        self.record = BackupRecord.objects.create(
            name="full-20261201-153012", kind="full", source=Source.ADMIN, actor="管理員", created_at=timezone.now(),
            hub_version="main", revision="e0c02c9a1b2c3d4e", db_bytes=4_000_000, file_count=1284, file_bytes=2_300_000_000,
            frees_bytes=18_000_000, mode="link",
        )

    def test_only_admins(self):
        editor = Client()
        editor.force_login(User.objects.create_user("editor", "editor@example.test", role=User.Role.EDITOR))
        for client in (editor, Client()):
            self.assertEqual(client.get(URL).status_code, 403)
            self.assertEqual(client.post(URL).status_code, 403)
            self.assertEqual(client.delete(f"{URL}{self.record.name}/", {"confirm": self.record.name}, content_type="application/json").status_code, 403)

    def test_overview(self):
        online()
        data = self.client.get(URL).json()
        self.assertEqual([row["name"] for row in data["backups"]], [self.record.name])
        self.assertEqual(data["backups"][0]["revision"], "e0c02c9")
        self.assertEqual(data["keep"], {"full": 7, "pre_restore": 3, "pre_reset": 3})
        self.assertTrue(data["state"]["worker_online"])
        self.assertIsNone(data["job"])

    def test_backing_up_queues_one_job(self):
        online()
        response = self.client.post(URL)
        self.assertEqual(response.status_code, 202, response.content)
        job = BackupJob.objects.get()
        self.assertEqual((job.kind, job.status, job.source, job.requested_by), ("create", "queued", "admin", self.admin))
        self.assertEqual(response.json()["job"]["id"], job.pk)
        again = self.client.post(URL)
        self.assertEqual(again.status_code, 409)
        self.assertIn("已經有備份", again.json()["detail"])
        self.assertEqual(BackupJob.objects.count(), 1)

    def test_nothing_is_queued_while_the_service_is_away(self):
        for state in (None, 600):
            if state is not None:
                online(state)
            response = self.client.post(URL)
            self.assertEqual(response.status_code, 409)
            self.assertIn("backup 服務沒有在執行", response.json()["detail"])
        self.assertFalse(BackupJob.objects.exists())

    def test_deleting_needs_the_full_name(self):
        online()
        url = f"{URL}{self.record.name}/"
        self.assertEqual(self.client.delete(url, {"confirm": "full-2026"}, content_type="application/json").status_code, 400)
        self.assertEqual(self.client.delete(f"{URL}full-20261201-000000/", {"confirm": "full-20261201-000000"},
                                            content_type="application/json").status_code, 404)
        response = self.client.delete(url, {"confirm": self.record.name}, content_type="application/json")
        self.assertEqual(response.status_code, 202, response.content)
        job = BackupJob.objects.get()
        self.assertEqual((job.kind, job.name), ("delete", self.record.name))

    def test_failures_are_listed_and_can_be_dismissed(self):
        failed = BackupJob.objects.create(kind="create", source=Source.ADMIN, status="failed", error="磁碟剩餘空間不足",
                                          requested_by=self.admin, finished_at=timezone.now())
        data = self.client.get(URL).json()
        self.assertEqual([(row["id"], row["error"], row["requested_by"]) for row in data["failures"]],
                         [(failed.pk, "磁碟剩餘空間不足", "管理員")])
        self.assertEqual(data["last_job"]["id"], failed.pk)
        self.assertEqual(self.client.delete(f"{URL}failures/{failed.pk}/").status_code, 200)
        self.assertFalse(BackupJob.objects.exists())

    def test_system_status_warns_about_failed_backups_and_a_stopped_service(self):
        def keys():
            return {note["key"] for note in self.client.get("/api/admin/system/").json()["warnings"]}

        self.assertFalse(keys() & {"backup_failed", "backup_service"})
        BackupJob.objects.create(kind="create", source=Source.ADMIN, status="failed", error="x", finished_at=timezone.now())
        online(600)
        self.assertTrue({"backup_failed", "backup_service"} <= keys())
        BackupJob.objects.create(kind="create", source=Source.COMMAND, status="done", finished_at=timezone.now() + timedelta(seconds=1))
        online()
        self.assertFalse(keys() & {"backup_failed", "backup_service"})
