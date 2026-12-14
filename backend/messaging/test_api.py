from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from documents.models import SiteSettings
from users.models import AuditLog, User

from . import linking
from .channels.telegram import TelegramError
from .models import LinkCode, MessengerState, NotificationSettings, Outbox, TelegramConfig, TelegramLink

TOKEN = "123456789:AAH" + "x" * 32
URL = "/api/admin/messaging/"
PASSWORD = "correct-horse-battery"


@override_settings(TELEGRAM_BOT_TOKEN="", ALLAUTH_TRUSTED_CLIENT_IP_HEADER=None)
class MessagingApiTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("admin", "admin@example.test", PASSWORD, role=User.Role.ADMIN, display_name="安神")
        self.editor = User.objects.create_user("editor", "editor@example.test", PASSWORD, role=User.Role.EDITOR)
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.get_me = patch("messaging.api.Client.get_me", return_value={"username": "hub_test_bot"})
        self.get_me.start()
        self.addCleanup(self.get_me.stop)

    def put_token(self, token=TOKEN, password=PASSWORD):
        return self.client.put(f"{URL}token/", {"token": token, "password": password}, format="json")

    def test_admins_only(self):
        other = APIClient()
        other.force_authenticate(self.editor)
        for method, path in (("get", ""), ("put", "token/"), ("post", "link/"), ("put", "events/"), ("post", "test/")):
            self.assertEqual(getattr(other, method)(f"{URL}{path}", {}, format="json").status_code, 403)

    def test_overview(self):
        data = self.client.get(URL).json()
        self.assertEqual(data["bot"]["state"], "missing")
        self.assertEqual([row["name"] for row in data["admins"]], ["安神"])
        self.assertEqual(len(data["events"]), 13)
        self.assertEqual({row["key"] for row in data["categories"]}, {"system", "security", "content", "members"})

    def test_token_is_checked_saved_and_never_returned(self):
        self.assertEqual(self.put_token(password="wrong").status_code, 403)
        self.assertEqual(self.put_token("not-a-token").status_code, 400)
        MessengerState.objects.update_or_create(pk=1, defaults={"seen_at": timezone.now()})
        response = self.put_token()
        self.assertEqual(response.status_code, 200, response.content.decode())
        self.assertNotIn(TOKEN, response.content.decode())
        self.assertEqual(response.json()["bot"], {"state": "ok", "source": "site", "tail": TOKEN[-4:], "username": "hub_test_bot", "error": ""})
        self.assertNotIn(TOKEN, self.client.get(URL).content.decode())

    def test_a_stopped_messenger_does_not_show_its_last_error(self):
        self.put_token()

        def bot(age, status, error=""):
            MessengerState.objects.update_or_create(pk=1, defaults={
                "seen_at": timezone.now() - timedelta(minutes=age), "bot_status": status, "last_error": error})
            data = self.client.get(URL).json()["bot"]
            return data["state"], data["error"]

        self.assertEqual(bot(0, "error", "reset"), ("error", "reset"))
        self.assertEqual(bot(5, "error", "reset"), ("offline", ""))
        self.assertEqual(bot(5, "ok"), ("offline", ""))
        # A refused token stays refused, whether the messenger runs or not.
        self.assertEqual(bot(5, "invalid", "Unauthorized"), ("invalid", "Unauthorized"))

    def test_telegram_refuses_the_token(self):
        with patch("messaging.api.Client.get_me", side_effect=TelegramError(401, "Unauthorized")):
            response = self.put_token()
        self.assertEqual(response.status_code, 400)
        self.assertIn("Telegram 不接受", response.json()["detail"])
        self.assertFalse(TelegramConfig.current().token_encrypted)

    def test_remove_needs_identity(self):
        self.put_token()
        self.assertEqual(self.client.delete(f"{URL}token/", {"password": "wrong"}, format="json").status_code, 403)
        self.assertEqual(self.client.delete(f"{URL}token/", {"password": PASSWORD}, format="json").json()["bot"]["state"], "missing")

    def test_env_token_cannot_be_changed(self):
        with override_settings(TELEGRAM_BOT_TOKEN=TOKEN):
            self.assertEqual(self.client.get(URL).json()["bot"]["source"], "env")
            self.assertEqual(self.put_token().status_code, 400)

    def test_linking_flow(self):
        self.assertEqual(self.client.post(f"{URL}link/", {"password": PASSWORD}, format="json").status_code, 400)
        self.put_token()
        self.assertEqual(self.client.post(f"{URL}link/", {"password": "wrong"}, format="json").status_code, 403)
        created = self.client.post(f"{URL}link/", {"password": PASSWORD}, format="json").json()
        self.assertTrue(created["url"].startswith("https://t.me/hub_test_bot?start="))
        self.assertTrue(created["qr"].startswith("data:image/svg+xml"))
        status = f"{URL}link/{created['id']}/"
        self.assertEqual(self.client.get(status).json()["status"], "waiting")
        code = created["url"].split("start=")[1]
        linking.redeem(code, linking.Sender(id=5001, chat_id=5001, chat_type="private", display_name="Anson", username="anson_tg"))
        self.assertEqual(self.client.get(status).json(), {"status": "linked", "link": self.client.get(URL).json()["admins"][0]["link"]})
        self.assertEqual(self.client.post(f"{URL}test/").status_code, 201)
        self.assertTrue(Outbox.objects.filter(event="test").exists())
        self.client.delete(f"{URL}link/")
        self.assertFalse(TelegramLink.objects.exists())
        self.assertEqual(self.client.post(f"{URL}test/").status_code, 400)

    def test_someone_elses_code_is_not_visible(self):
        other = User.objects.create_user("admin2", "admin2@example.test", PASSWORD, role=User.Role.ADMIN)
        TelegramConfig.objects.update_or_create(pk=1, defaults={"bot_username": "hub_test_bot"})
        _, entry = linking.create_code(other)
        self.assertEqual(self.client.get(f"{URL}link/{entry.pk}/").status_code, 404)
        self.assertTrue(LinkCode.objects.filter(pk=entry.pk).exists())

    def test_switches(self):
        response = self.client.put(f"{URL}events/", {"events": {"backup_done": True, "backup_failed": False}, "include_own": True}, format="json")
        events = {row["key"]: row["enabled"] for row in response.json()["events"]}
        self.assertEqual((events["backup_done"], events["backup_failed"], events["disk_low"]), (True, False, True))
        self.assertTrue(NotificationSettings.current().include_own)
        self.assertTrue(AuditLog.objects.filter(action="notifications_updated", metadata__changed={"backup_failed": False, "backup_done": True}).exists())
        self.assertEqual(self.client.put(f"{URL}events/", {"events": {"made_up": True}, "include_own": False}, format="json").status_code, 400)

    def test_system_status_warns(self):
        MessengerState.objects.update_or_create(pk=1, defaults={"seen_at": timezone.now() - timedelta(minutes=5)})
        keys = [note["key"] for note in self.client.get("/api/admin/system/").json()["warnings"]]
        self.assertIn("messenger_stopped", keys)

    def test_mfa_admins_confirm_with_a_code(self):
        SiteSettings.current()
        self.assertFalse(self.client.get(URL).json()["mfa"])


@override_settings(TELEGRAM_BOT_TOKEN="", ALLAUTH_TRUSTED_CLIENT_IP_HEADER=None)
class UploadSettingsTests(TestCase):
    def setUp(self):
        from documents import services
        self.admin = User.objects.create_user("admin", "admin@example.test", PASSWORD, role=User.Role.ADMIN)
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.album = services.create_markdown(self.admin, {"title": "風景"})
        services.change_document(self.admin, self.album.pk, {"presentation": "gallery"})
        self.article = services.create_markdown(self.admin, {"title": "一般文章"})

    def put(self, **data):
        body = {"enabled": True, "default_album": None, "new_album_category": None, **data}
        return self.client.put(f"{URL}uploads/", body, format="json")

    def test_only_albums_are_listed_and_accepted(self):
        data = self.client.get(URL).json()["uploads"]
        self.assertEqual([row["title"] for row in data["albums"]], ["風景"])
        self.assertEqual(self.put(default_album=str(self.article.pk)).status_code, 400)
        saved = self.put(default_album=str(self.album.pk), enabled=False).json()["uploads"]
        self.assertEqual((saved["default_album"], saved["enabled"]), (str(self.album.pk), False))
        self.assertTrue(AuditLog.objects.filter(action="telegram_uploads_updated", metadata__default_album="風景").exists())

    def test_collections_with_their_path(self):
        from documents.models import Category
        parent = Category.objects.create(name="相簿")
        child = Category.objects.create(name="旅行", parent=parent)
        names = [row["name"] for row in self.client.get(URL).json()["uploads"]["categories"]]
        self.assertIn("相簿 › 旅行", names)
        self.assertEqual(self.put(new_album_category=str(child.pk)).json()["uploads"]["new_album_category"], str(child.pk))
        self.assertEqual(self.put(new_album_category="6f1d3c1e-0000-4000-8000-000000000009").status_code, 400)
