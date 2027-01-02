"""M7c R4: restoring a backup from the first-run setup wizard, and taking over an admin account afterwards."""
from datetime import timedelta

from allauth.mfa.models import Authenticator
from django.core.cache import cache
from django.test import Client, override_settings
from django.utils import timezone

from users import setup
from users.models import AuditLog, User
from users.security import mfa_cipher

from . import api, engine, setup_restore, state
from .models import BackupJob, BackupRecord, BackupState, Source
from .test_engine import StateTestCase

FAST_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
NEW_PASSWORD = "bottle-jigsaw-branch-parcel-8080"


def record(name, kind="full", **counts):
    return BackupRecord.objects.create(
        name=name, kind=kind, source=Source.ADMIN, created_at=timezone.now(), db_bytes=1, file_count=1, file_bytes=1,
        frees_bytes=1, mode="link", **counts)


@override_settings(PASSWORD_HASHERS=FAST_HASHERS, ALLAUTH_TRUSTED_CLIENT_IP_HEADER=None)
class WizardRestoreTests(StateTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.addCleanup(setup.reset_cache)
        User.objects.all().delete()  # an empty site, as after a reset
        setup.open_setup()
        self.code = setup.code_file().read_text().strip()
        row = BackupState.current()
        row.worker_seen_at = timezone.now()
        row.save()
        record("full-20261204-211502", members=5, admins=2, documents=42)
        record("pre-reset-20261205-110402", kind="pre-reset")
        self.client = Client()

    def status(self):
        return self.client.get("/api/setup/").json()

    def verify(self, code=None):
        return self.client.post("/api/setup/restore/verify", {"code": code} if code is not None else {}, content_type="application/json")

    def test_the_wizard_learns_there_are_backups(self):
        restore = self.status()["restore"]
        self.assertEqual((restore["backups"], restore["permitted"], restore["pass"]), (2, False, False))

    def test_the_code_is_needed(self):
        self.assertEqual(self.client.get("/api/setup/restore/backups").status_code, 403)
        self.assertEqual(self.verify().status_code, 400)
        self.assertEqual(self.verify("WRONG-CODE-123").status_code, 400)
        self.assertEqual(self.verify(self.code).status_code, 200)
        names = [row["name"] for row in self.client.get("/api/setup/restore/backups").json()["backups"]]
        self.assertEqual(names, ["pre-reset-20261205-110402", "full-20261204-211502"])

    def test_the_pass_from_an_admin_reset_replaces_the_code_once(self):
        token = "one-time-token"
        state.write(state.LAST_OPERATION, {"operation": "reset", "status": "done", "finished_at": "x",
                                           "pass_hash": setup_restore.digest(token),
                                           "pass_expires": (timezone.now() + timedelta(minutes=5)).isoformat()})
        self.client.cookies[api.PASS_COOKIE] = token
        self.assertTrue(self.status()["restore"]["pass"])
        self.assertEqual(self.verify().status_code, 200)
        self.assertFalse(self.status()["restore"]["pass"])
        other = Client()
        other.cookies[api.PASS_COOKIE] = token
        self.assertEqual(other.post("/api/setup/restore/verify", {}, content_type="application/json").status_code, 400)

    def test_the_pass_also_starts_a_new_site_once(self):
        token = "one-time-token"
        state.write(state.LAST_OPERATION, {"operation": "reset", "status": "done", "finished_at": "x",
                                           "pass_hash": setup_restore.digest(token),
                                           "pass_expires": (timezone.now() + timedelta(minutes=5)).isoformat()})

        def begin(client):
            return client.post("/api/setup/verify", {}, content_type="application/json").status_code

        self.assertEqual(begin(self.client), 400)  # another browser, without the cookie
        self.client.cookies[api.PASS_COOKIE] = token
        self.assertFalse(self.status()["code_required"])
        self.assertEqual(begin(self.client), 200)
        self.assertTrue(self.status()["permitted"])
        other = Client()
        other.cookies[api.PASS_COOKIE] = token
        self.assertTrue(other.get("/api/setup/").json()["code_required"])
        self.assertEqual(begin(other), 400)
        self.assertEqual(self.verify().status_code, 400)  # nor for a restore

    def test_an_expired_pass_does_not_count(self):
        state.write(state.LAST_OPERATION, {"operation": "reset", "status": "done",
                                           "pass_hash": setup_restore.digest("t"), "pass_expires": (timezone.now() - timedelta(seconds=1)).isoformat()})
        self.client.cookies[api.PASS_COOKIE] = "t"
        self.assertFalse(self.status()["restore"]["pass"])
        self.assertTrue(self.status()["code_required"])

    def test_restoring_queues_with_a_takeover_cookie(self):
        self.verify(self.code)
        self.assertEqual(self.client.post("/api/setup/restore", {"name": "full-x"}, content_type="application/json").status_code, 400)
        response = self.client.post("/api/setup/restore", {"name": "full-20261204-211502"}, content_type="application/json")
        self.assertEqual(response.status_code, 202, response.content)
        job = BackupJob.objects.get()
        token = response.cookies[setup_restore.TAKEOVER_COOKIE]
        self.assertTrue(token["httponly"])
        self.assertEqual((job.kind, job.name, job.requested_by, job.options["actor"]), ("restore", "full-20261204-211502", None, "首次設定精靈"))
        self.assertEqual(job.options["takeover_hash"], setup_restore.digest(token.value))

    def test_nothing_without_the_permit_or_after_setup(self):
        self.assertEqual(self.client.post("/api/setup/restore", {"name": "full-20261204-211502"}, content_type="application/json").status_code, 403)
        self.verify(self.code)
        setup.close_setup()
        self.assertEqual(self.client.post("/api/setup/restore", {"name": "full-20261204-211502"}, content_type="application/json").status_code, 403)


@override_settings(PASSWORD_HASHERS=FAST_HASHERS)
class TakeoverTests(StateTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.addCleanup(setup.reset_cache)
        setup.close_setup()
        self.other = User.objects.create_user("ops", "ops@example.test", role=User.Role.ADMIN)
        User.objects.create_user("viewer", "viewer@example.test")
        Authenticator.objects.create(user=self.admin, type=Authenticator.Type.TOTP,
                                     data={"secret": mfa_cipher().encrypt(b"JBSWY3DPEHPK3PXP").decode()})
        self.token = "takeover-token"
        self.finish("done")
        self.client = Client()
        self.client.cookies[setup_restore.TAKEOVER_COOKIE] = self.token

    def finish(self, status, **more):
        state.write(state.LAST_OPERATION, {"operation": "restore", "status": status, "backup": "full-20261204-211502",
                                           "finished_at": "2026-12-05T10:31:00+08:00", "takeover_hash": setup_restore.digest(self.token),
                                           "takeover_expires": (timezone.now() + timedelta(hours=1)).isoformat(), **more})

    def take(self, **data):
        return self.client.post("/api/setup/takeover", data, content_type="application/json")

    def test_only_with_the_cookie(self):
        self.assertEqual(Client().get("/api/setup/takeover").status_code, 403)
        self.assertEqual(Client().get("/api/setup/").json(), {"required": False})
        status = self.client.get("/api/setup/").json()
        self.assertEqual((status["required"], status["takeover"]), (False, True))
        self.assertIn("terms", status["about"])

    def test_the_admins_of_the_backup_are_listed(self):
        data = self.client.get("/api/setup/takeover").json()
        listed = {row["username"]: row["mfa"] for row in data["admins"]}
        self.assertEqual(listed, {"admin": True, "ops": False})
        self.assertFalse(data["mfa_cleared"])

    def test_taking_over_sets_the_password_once(self):
        self.assertEqual(self.take(user=str(self.admin.pk), password="short").status_code, 400)
        response = self.take(user=str(self.admin.pk), password=NEW_PASSWORD, reset_mfa=True)
        self.assertEqual(response.status_code, 200, response.content)
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.check_password(NEW_PASSWORD))
        self.assertFalse(Authenticator.objects.filter(user=self.admin).exists())
        self.assertTrue(AuditLog.objects.filter(action="setup_takeover", target=self.admin).exists())
        self.assertEqual(self.take(user=str(self.other.pk), password=NEW_PASSWORD).status_code, 403)
        self.assertEqual(self.client.get("/api/setup/").json(), {"required": False})

    def test_two_factor_stays_unless_asked(self):
        self.take(user=str(self.admin.pk), password=NEW_PASSWORD)
        self.assertTrue(Authenticator.objects.filter(user=self.admin).exists())

    def test_viewers_cannot_be_taken_over(self):
        viewer = User.objects.get(username="viewer")
        self.assertEqual(self.take(user=str(viewer.pk), password=NEW_PASSWORD).status_code, 400)

    def test_a_failed_restore_says_why(self):
        self.finish("failed", error="匯入資料庫失敗", undone="rolled_back")
        self.assertEqual(self.client.get("/api/setup/takeover").json(),
                         {"failed": True, "error": "匯入資料庫失敗", "undone": "rolled_back"})
        self.assertEqual(self.take(user=str(self.admin.pk), password=NEW_PASSWORD).status_code, 200)  # answers, changes nothing
        self.admin.refresh_from_db()
        self.assertFalse(self.admin.check_password(NEW_PASSWORD))


class UnreadableMfaTests(StateTestCase):
    def test_secrets_from_another_key_are_cleared(self):
        Authenticator.objects.create(user=self.admin, type=Authenticator.Type.TOTP,
                                     data={"secret": mfa_cipher().encrypt(b"JBSWY3DPEHPK3PXP").decode()})
        self.assertFalse(engine.clear_unreadable_mfa())
        other = User.objects.create_user("ops", "ops@example.test", role=User.Role.ADMIN)
        Authenticator.objects.create(user=other, type=Authenticator.Type.TOTP, data={"secret": "gAAAAAnot-from-this-key"})
        self.assertTrue(engine.clear_unreadable_mfa())
        self.assertFalse(Authenticator.objects.exists())
