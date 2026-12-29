"""M7c R3: restoring and resetting from the admin pages."""
import hashlib
import time
from unittest.mock import patch

from allauth.mfa.models import Authenticator
from allauth.mfa.totp.internal.auth import format_hotp_value, generate_totp_secret, hotp_value
from django.core.cache import cache
from django.test import Client, override_settings
from django.utils import timezone

from documents.models import SiteSettings
from users.models import User
from users.security import mfa_cipher

from . import api, state
from .models import BackupJob, BackupRecord, BackupState, Source
from .test_engine import StateTestCase

PASSWORD = "sable-track-trout-acorn-flowers"
FAST_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]


def online():
    state_row = BackupState.current()
    state_row.worker_seen_at = timezone.now()
    state_row.save()


@override_settings(PASSWORD_HASHERS=FAST_HASHERS, ALLAUTH_TRUSTED_CLIENT_IP_HEADER=None)
class SiteApiTests(StateTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.admin.set_password(PASSWORD)
        self.admin.save()
        self.client.force_login(self.admin)
        online()
        self.record = BackupRecord.objects.create(
            name="full-20261204-211502", kind="full", source=Source.ADMIN, created_at=timezone.now(), db_bytes=1,
            file_count=1, file_bytes=1, frees_bytes=1, mode="link")
        settings_row = SiteSettings.current()
        settings_row.name = "Knowledge Hub"
        settings_row.save()

    def restore(self, **data):
        return self.client.post(f"/api/admin/backups/{self.record.name}/restore", data, content_type="application/json")

    def reset(self, **data):
        return self.client.post("/api/admin/site/reset", data, content_type="application/json")

    def enable_mfa(self):
        secret = generate_totp_secret()
        Authenticator.objects.create(user=self.admin, type=Authenticator.Type.TOTP,
                                     data={"secret": mfa_cipher().encrypt(secret.encode()).decode()})
        return format_hotp_value(hotp_value(secret, int(time.time()) // 30))

    def test_only_admins(self):
        editor = Client()
        editor.force_login(User.objects.create_user("editor", "editor@example.test", role=User.Role.EDITOR))
        for client in (editor, Client()):
            self.assertEqual(client.get("/api/admin/site/").status_code, 403)
            self.assertEqual(client.post("/api/admin/site/reset", {}, content_type="application/json").status_code, 403)
            self.assertEqual(client.post(f"/api/admin/backups/{self.record.name}/restore", {}, content_type="application/json").status_code, 403)

    def test_the_dialog_learns_what_to_ask(self):
        data = self.client.get("/api/admin/site/").json()
        self.assertEqual((data["site_name"], data["mfa"], data["worker_online"]), ("Knowledge Hub", False, True))
        self.assertIn("enough", data["space"])

    def test_restore_needs_the_name_and_the_password(self):
        self.assertEqual(self.restore(confirm="full-2026", password=PASSWORD).status_code, 400)
        wrong = self.restore(confirm=self.record.name, password="nope")
        self.assertEqual(wrong.status_code, 403)
        self.assertTrue(wrong.json()["identity"])
        self.assertFalse(BackupJob.objects.exists())
        self.assertEqual(self.restore(confirm=self.record.name, password=PASSWORD).status_code, 202)
        job = BackupJob.objects.get()
        self.assertEqual((job.kind, job.name, job.requested_by), ("restore", self.record.name, self.admin))

    def test_with_two_factor_the_code_is_asked_instead(self):
        code = self.enable_mfa()
        self.assertTrue(self.client.get("/api/admin/site/").json()["mfa"])
        self.assertEqual(self.restore(confirm=self.record.name, password=PASSWORD).status_code, 403)
        self.assertEqual(self.restore(confirm=self.record.name, code="000000").status_code, 403)
        self.assertEqual(self.restore(confirm=self.record.name, code=f" {code[:3]} {code[3:]} ").status_code, 202)

    def test_too_many_wrong_attempts_are_refused(self):
        statuses = [self.restore(confirm=self.record.name, password="nope").status_code for _ in range(8)]
        self.assertEqual(statuses[-1], 429)

    def test_reset_queues_with_a_one_time_pass(self):
        self.assertEqual(self.reset(confirm="Knowledge", password=PASSWORD).status_code, 400)
        response = self.reset(confirm="Knowledge Hub", password=PASSWORD)
        self.assertEqual(response.status_code, 202)
        job = BackupJob.objects.get()
        token = response.cookies[api.PASS_COOKIE]
        self.assertTrue(token["httponly"])
        self.assertEqual(job.kind, "reset")
        self.assertFalse(job.options["skip_backup"])
        self.assertEqual(job.options["pass_hash"], hashlib.sha256(token.value.encode()).hexdigest())

    def test_without_room_a_reset_needs_skip_backup(self):
        with patch.object(api, "space", return_value={"free_bytes": 1, "need_bytes": 2, "enough": False}):
            refused = self.reset(confirm="Knowledge Hub", password=PASSWORD)
            self.assertEqual(refused.status_code, 409)
            self.assertFalse(BackupJob.objects.exists())
            self.assertEqual(self.reset(confirm="Knowledge Hub", password=PASSWORD, skip_backup=True).status_code, 202)
        self.assertTrue(BackupJob.objects.get().options["skip_backup"])

    def test_one_operation_at_a_time(self):
        BackupJob.objects.create(kind="create", source=Source.ADMIN, status="running")
        self.assertEqual(self.restore(confirm=self.record.name, password=PASSWORD).status_code, 409)

    def test_the_last_operation_is_shown_without_the_pass(self):
        state.write(state.LAST_OPERATION, {"operation": "reset", "status": "done", "pass_hash": "x", "pass_expires": "y",
                                           "takeover_hash": "x", "takeover_expires": "y"})
        shown = self.client.get("/api/admin/backups/").json()["last_operation"]
        self.assertEqual(shown, {"operation": "reset", "status": "done"})


class PassReachesTheResultTests(StateTestCase):
    @patch("backups.engine.run", return_value={"status": "done"})
    def test_the_worker_hands_the_pass_to_the_engine(self, run):
        from . import worker
        BackupJob.objects.create(kind="reset", source=Source.ADMIN, options={"skip_backup": False, "pass_hash": "h", "pass_expires": "e"})
        worker.execute(worker.claim())
        self.assertEqual(run.call_args.kwargs["extra"], {"pass_hash": "h", "pass_expires": "e"})
