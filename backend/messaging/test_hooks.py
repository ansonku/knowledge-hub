from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import authenticate
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone

from backups.models import BackupJob, BackupState, Source
from documents.models import ArticlePublicationAudit, Category, Document
from users.lifecycle import audit
from users.models import User

from . import hooks
from .models import NotificationSettings, Outbox, TelegramLink


class HookTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("admin", "admin@example.test", "pw-123456789", role=User.Role.ADMIN, display_name="安神")
        self.other = User.objects.create_user("admin2", "admin2@example.test", role=User.Role.ADMIN, display_name="管理員二")
        self.editor = User.objects.create_user("editor", "editor@example.test", "pw-123456789", role=User.Role.EDITOR, display_name="編輯者")
        TelegramLink.objects.create(user=self.admin, telegram_user_id=5001, chat_id=5001)
        TelegramLink.objects.create(user=self.other, telegram_user_id=5002, chat_id=5002)

    def switch_on(self, *keys):
        NotificationSettings.objects.update_or_create(pk=1, defaults={"events": {key: True for key in keys}})

    def events(self):
        return list(Outbox.objects.order_by("pk").values_list("event", flat=True))

    def summaries(self, event):
        return list(Outbox.objects.filter(event=event).values_list("summary", flat=True))

    # ---- audit log ----
    def test_new_admins(self):
        audit("role_changed", self.editor, self.admin, old_role="editor", role="admin")
        audit("role_changed", self.editor, self.admin, old_role="viewer", role="editor")
        audit("admin_bootstrapped", self.editor, self.editor)
        self.assertEqual(self.events(), ["admin_added"] * 4)
        self.assertIn("編輯者 由 安神 設成管理員", self.summaries("admin_added")[0])
        self.assertIn("首次設定精靈", self.summaries("admin_added")[-1])

    def test_mfa_off_once_for_the_authenticator_and_its_recovery_codes(self):
        audit("mfa_disabled", self.editor, self.editor)
        audit("mfa_disabled", self.editor, self.editor)
        audit("mfa_admin_reset", self.other, self.admin)
        self.assertEqual(self.events(), ["mfa_disabled"] * 4)
        self.assertIn("被 安神 重設", self.summaries("mfa_disabled")[-1])

    def test_activated_members_off_by_default(self):
        audit("activated", self.editor, self.editor)
        self.assertEqual(self.events(), [])
        self.switch_on("member_activated")
        audit("activated", self.editor, self.editor)
        self.assertEqual(self.events(), ["member_activated"] * 2)

    # ---- documents ----
    def test_new_documents_skip_who_made_them(self):
        self.switch_on("document_created")
        category = Category.objects.create(name="BMC")
        Document.objects.create(title="韌體更新", format="md", category=category, created_by=self.admin)
        self.assertEqual(list(Outbox.objects.values_list("user__username", flat=True)), ["admin2"])
        self.assertIn("〈韌體更新〉由 安神 新增，在「BMC」", Outbox.objects.get().summary)
        self.assertIn("/app/docs/", Outbox.objects.get().text)

    def test_publication_up_and_down_not_republished(self):
        self.switch_on("publication_changed")
        common = {"document_id": "6f1d3c1e-0000-4000-8000-000000000001", "version_id": "6f1d3c1e-0000-4000-8000-000000000002",
                  "version_number": 1, "title": "公開的", "actor": self.editor}
        for action in ("published", "republished", "withdrawn"):
            ArticlePublicationAudit.objects.create(action=action, **common)
        self.assertEqual(len(self.summaries("publication_changed")), 4)
        self.assertIn("/articles/", Outbox.objects.filter(summary__startswith="公開文章上線").first().text)

    # ---- signing in ----
    def test_five_failures_in_ten_minutes_once_an_hour(self):
        request = RequestFactory().post("/accounts/login/", REMOTE_ADDR="203.0.113.7")
        for _ in range(7):
            authenticate(request, username="editor", password="wrong")
        self.assertEqual(self.events(), ["login_failures"] * 2)
        self.assertIn("失敗 5 次，來源 IP 203.0.113.7", self.summaries("login_failures")[0])
        later = timezone.now() + timedelta(minutes=11)
        with patch("django.utils.timezone.now", return_value=later):
            for _ in range(5):
                authenticate(request, username="editor", password="wrong")
        self.assertEqual(len(self.summaries("login_failures")), 2)

    def test_unknown_names_are_not_counted(self):
        for _ in range(6):
            authenticate(None, username="nobody", password="wrong")
        self.assertEqual(self.events(), [])

    # ---- backups ----
    def job(self, status, error=""):
        return BackupJob.objects.create(kind=BackupJob.Kind.CREATE, status=status, source=Source.ADMIN,
                                        name="full-20261201-030000", error=error)

    def test_backup_failure_then_recovery(self):
        hooks.backup_finished(self.job(BackupJob.Status.FAILED, "磁碟剩餘空間不足"))
        hooks.backup_finished(self.job(BackupJob.Status.FAILED, "磁碟剩餘空間不足"))
        self.assertEqual(self.events(), ["backup_failed"] * 2)
        hooks.backup_finished(self.job(BackupJob.Status.DONE))
        self.assertEqual(self.events(), ["backup_failed"] * 4)
        self.assertTrue(self.summaries("backup_failed")[-1].startswith("已恢復：備份"))
        self.switch_on("backup_done")
        hooks.backup_finished(self.job(BackupJob.Status.DONE))
        self.assertEqual(self.events()[-2:], ["backup_done"] * 2)

    def test_deletes_are_not_backups(self):
        hooks.backup_finished(BackupJob.objects.create(kind=BackupJob.Kind.DELETE, status=BackupJob.Status.FAILED,
                                                       source=Source.ADMIN, name="x", error="y"))
        self.assertEqual(self.events(), [])

    def test_restores_and_resets(self):
        self.switch_on("site_operation_done")
        hooks.site_operation_finished("restore", {"status": "done", "backup": "full-20261201-030000"})
        hooks.site_operation_finished("reset", {"status": "failed", "error": "空間不足。", "undone": "rolled_back"})
        summaries = self.summaries("site_operation_done")
        self.assertIn("還原完成：還原到 full-20261201-030000", summaries[0])
        self.assertIn("重設網站沒有成功：空間不足。已自動換回原本的狀態。", summaries[-1])

    @override_settings(UPLOAD_MIN_FREE_BYTES=1024 ** 3)
    def test_disk_low_and_back(self):
        BackupState.objects.update_or_create(pk=1, defaults={"disk_free_bytes": 1024 ** 3})
        hooks.check_disk()
        hooks.check_disk()
        self.assertEqual(self.events(), ["disk_low"] * 2)
        BackupState.objects.filter(pk=1).update(disk_free_bytes=5 * 1024 ** 3)
        hooks.check_disk()
        self.assertTrue(self.summaries("disk_low")[-1].startswith("已恢復：硬碟空間"))

    def test_backup_worker_silent_and_back(self):
        BackupState.objects.update_or_create(pk=1, defaults={"worker_seen_at": None})
        hooks.check_backup_worker()
        self.assertEqual(self.events(), [])
        BackupState.objects.filter(pk=1).update(worker_seen_at=timezone.now() - timedelta(minutes=3))
        hooks.check_backup_worker()
        hooks.check_backup_worker()
        BackupState.objects.filter(pk=1).update(worker_seen_at=timezone.now())
        hooks.check_backup_worker()
        self.assertEqual(self.events(), ["backup_worker_down"] * 4)
        self.assertTrue(self.summaries("backup_worker_down")[-1].startswith("已恢復：backup 服務"))

    def test_a_broken_hook_never_fails_the_backup_job(self):
        from backups import worker
        with patch("messaging.hooks.backup_finished", side_effect=RuntimeError("boom")), \
                self.assertLogs("backups.worker", "ERROR"):
            worker.tell(self.job(BackupJob.Status.DONE))

    def test_a_broken_hook_never_fails_what_the_site_does(self):
        self.switch_on("document_created")
        with patch("messaging.notify.render", side_effect=RuntimeError("boom")), self.assertLogs("messaging.hooks", "ERROR"):
            document = Document.objects.create(title="照樣建立", format="md", created_by=self.editor)
        self.assertTrue(Document.objects.filter(pk=document.pk).exists())
        self.assertEqual(self.events(), [])
