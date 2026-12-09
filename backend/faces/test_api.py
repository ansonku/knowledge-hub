from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from documents.models import DocumentImage
from users.models import AuditLog, User

from .client import Unreachable
from .models import Face, FaceChange, FaceServiceState, FaceSettings, ImageFaceState
from .tests import FaceFixture, found, like

URL = "/api/admin/faces/"


class FakeAi:
    calls = []
    away = False

    def __init__(self, *args):
        pass

    def models(self):
        if FakeAi.away:
            raise Unreachable("down")
        return {"models": [{"name": "buffalo_l", "title": "InsightFace buffalo_l", "license": "只限非商業研究用途",
                            "downloaded": False, "download": {"state": "idle", "received": 0, "total": 1, "error": ""}}]}

    def download(self, package):
        FakeAi.calls.append(package)
        if FakeAi.away:
            raise Unreachable("down")
        return {"state": "downloading"}


class AccessTests(TestCase):
    def test_only_admins(self):
        for role in (User.Role.EDITOR, User.Role.VIEWER):
            user = User.objects.create_user(f"u-{role}", f"{role}@example.test", role=role)
            self.client.force_login(user)
            for method in ("get", "put", "delete"):
                self.assertEqual(getattr(self.client, method)(URL, content_type="application/json").status_code, 403)
            self.assertEqual(self.client.post(f"{URL}reprocess/").status_code, 403)
        self.client.logout()
        self.assertIn(self.client.get(URL).status_code, (401, 403))


@patch("faces.api.Client", FakeAi)
@override_settings(ALLAUTH_TRUSTED_CLIENT_IP_HEADER=None)
class SettingsApiTests(FaceFixture):
    def setUp(self):
        super().setUp()
        FakeAi.calls, FakeAi.away = [], False
        self.admin.set_password("secret-pass-1")
        self.admin.save()
        self.api = self.as_user(self.admin)
        settings = FaceSettings.current()
        settings.enabled = False
        settings.save()

    def put(self, **data):
        return self.api.put(URL, data, content_type="application/json")

    def test_overview_shows_settings_model_and_progress(self):
        self.image((1, 2, 3))
        body = self.api.get(URL).json()
        self.assertEqual(body["settings"]["enabled"], False)
        self.assertEqual(body["model"]["license"], "只限非商業研究用途")
        self.assertEqual(body["package"]["recognizer"], "buffalo_l/w600k_r50")
        self.assertEqual((body["progress"]["images"], body["progress"]["waiting"]), (1, 1))
        FakeAi.away = True
        self.assertIsNone(self.api.get(URL).json()["model"])

    def test_turning_on_starts_the_download_and_is_audited(self):
        body = self.put(enabled=True).json()
        self.assertTrue(body["settings"]["enabled"])
        self.assertEqual(FakeAi.calls, ["buffalo_l"])
        self.assertTrue(AuditLog.objects.filter(action="face_recognition_enabled").exists())
        self.put(enabled=False)
        self.assertTrue(AuditLog.objects.filter(action="face_recognition_disabled").exists())

    def test_turning_on_while_the_ai_service_is_away_says_so(self):
        FakeAi.away = True
        response = self.put(enabled=True)
        self.assertEqual(response.status_code, 400)
        self.assertIn("ai 服務", response.json()["detail"])
        self.assertTrue(FaceSettings.current().enabled)

    def test_settings_are_checked_and_matching_changes_reload_the_service(self):
        self.assertEqual(self.put(threshold=0.95).status_code, 400)
        self.assertEqual(self.put(min_size=5).status_code, 400)
        before = FaceChange.objects.count()
        self.put(threshold=0.55, margin=0.08)
        settings = FaceSettings.current()
        self.assertEqual((settings.threshold, settings.margin), (0.55, 0.08))
        self.assertEqual(FaceChange.objects.filter(kind="reset").count(), 1)
        self.assertGreater(FaceChange.objects.count(), before)
        self.put(paused=True)
        self.assertEqual(FaceChange.objects.filter(kind="reset").count(), 1)

    def test_a_larger_minimum_size_makes_small_faces_unclear(self):
        settings = FaceSettings.current()
        settings.enabled = True
        settings.save()
        small, large = self.look(found(like("mom"), size=60), found(like("dad"), size=200, box=(0.5, 0.1, 0.3, 0.4)))
        self.assertTrue(small.usable and large.usable)
        self.put(min_size=100)
        small.refresh_from_db()
        large.refresh_from_db()
        self.assertEqual((small.usable, large.usable), (False, True))

    def test_reprocess_failed_or_everything(self):
        settings = FaceSettings.current()
        settings.enabled = True
        settings.save()
        self.look(found(like("mom")))
        broken = self.image((9, 9, 9))
        ImageFaceState.objects.create(image=broken, status="failed", package="buffalo_l", error="壞掉")
        body = self.api.get(URL).json()["progress"]
        self.assertEqual((body["done"], body["failed"], body["failures"][0]["error"]), (1, 1, "壞掉"))
        self.api.post(f"{URL}reprocess/", {"scope": "failed"}, content_type="application/json")
        self.assertEqual(ImageFaceState.objects.count(), 1)
        self.api.post(f"{URL}reprocess/", {"scope": "all"}, content_type="application/json")
        self.assertEqual(ImageFaceState.objects.count(), 0)
        self.assertEqual(Face.objects.count(), 1)
        self.assertTrue(AuditLog.objects.filter(action="face_reprocess_all").exists())

    def test_delete_all_needs_the_password(self):
        settings = FaceSettings.current()
        settings.enabled = True
        settings.save()
        self.look(found(like("mom")))
        response = self.api.delete(URL, {"password": "wrong"}, content_type="application/json")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Face.objects.count(), 1)
        response = self.api.delete(URL, {"password": "secret-pass-1"}, content_type="application/json")
        self.assertEqual(response.status_code, 200, response.content.decode())
        self.assertEqual((Face.objects.count(), response.json()["settings"]["enabled"]), (0, False))
        self.assertTrue(DocumentImage.objects.exists())

    def test_system_status_warns_about_the_faces_service(self):
        settings = FaceSettings.current()
        settings.enabled = True
        settings.save()
        FaceServiceState.objects.update_or_create(pk=1, defaults={"seen_at": timezone.now() - timedelta(minutes=5),
                                                                  "ai_state": "unreachable"})
        keys = {note["key"] for note in self.api.get("/api/admin/system/").json()["warnings"]}
        self.assertTrue({"faces_stopped", "ai_unreachable"} <= keys)
        settings.enabled = False
        settings.save()
        keys = {note["key"] for note in self.api.get("/api/admin/system/").json()["warnings"]}
        self.assertFalse({"faces_stopped", "ai_unreachable"} & keys)
