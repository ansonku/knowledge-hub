from datetime import timedelta
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase, override_settings
from django.utils import timezone

from users.models import AuditLog, User

from . import config, linking, notify
from .models import LinkCode, NotificationSettings, Outbox, TelegramConfig, TelegramLink

TOKEN = "123456789:AAH" + "x" * 32
OTHER = "987654321:BBH" + "y" * 32


def sender(telegram_id=5001, chat_type="private", name="Anson", username="anson_tg"):
    return linking.Sender(id=telegram_id, chat_id=telegram_id, chat_type=chat_type, display_name=name, username=username)


class Base(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("admin", "admin@example.test", role=User.Role.ADMIN, display_name="安神")
        self.other_admin = User.objects.create_user("admin2", "admin2@example.test", role=User.Role.ADMIN, display_name="管理員二")
        self.editor = User.objects.create_user("editor", "editor@example.test", role=User.Role.EDITOR, display_name="編輯者")
        TelegramConfig.objects.create(pk=1, bot_username="hub_test_bot")

    def link(self, user, telegram_id=5001):
        code, _ = linking.create_code(user)
        return linking.redeem(code, sender(telegram_id))


@override_settings(TELEGRAM_BOT_TOKEN="")
class TokenTests(Base):
    def test_saved_encrypted_and_only_the_tail_is_readable(self):
        config.save(self.admin, TOKEN, "hub_test_bot")
        stored = TelegramConfig.current()
        self.assertNotIn(TOKEN, stored.token_encrypted)
        self.assertEqual(stored.token_tail, TOKEN[-4:])
        current = config.current()
        self.assertEqual((current.value, current.source, current.state), (TOKEN, "site", "ok"))
        self.assertTrue(AuditLog.objects.filter(action="telegram_token_updated", metadata__tail=TOKEN[-4:]).exists())

    def test_rejects_what_is_not_a_token(self):
        for value in ("", "hello", "123:short", f"{TOKEN} extra"):
            with self.assertRaises(ValidationError):
                config.save(self.admin, value, "hub_test_bot")

    def test_another_key_cannot_decrypt_it(self):
        config.save(self.admin, TOKEN, "hub_test_bot")
        with override_settings(MFA_ENCRYPTION_KEY=Fernet.generate_key().decode()):
            current = config.current()
        self.assertEqual((current.value, current.state), (None, "undecryptable"))
        self.assertEqual(current.tail, TOKEN[-4:])

    def test_env_wins_and_cannot_be_changed_here(self):
        with override_settings(TELEGRAM_BOT_TOKEN=OTHER):
            self.assertEqual((config.current().value, config.current().source), (OTHER, "env"))
            with self.assertRaises(ValidationError):
                config.save(self.admin, TOKEN, "hub_test_bot")
            with self.assertRaises(ValidationError):
                config.clear(self.admin)

    def test_clear_keeps_the_bot_name(self):
        config.save(self.admin, TOKEN, "hub_test_bot")
        config.clear(self.admin)
        self.assertEqual(config.current().state, "missing")
        self.assertEqual(TelegramConfig.current().bot_username, "hub_test_bot")

    def test_same_bot_keeps_links_another_bot_drops_them(self):
        config.save(self.admin, TOKEN, "hub_test_bot")
        self.link(self.admin)
        self.assertEqual(config.save(self.admin, TOKEN[:-1] + "z", "hub_test_bot"), [])
        self.assertTrue(TelegramLink.objects.exists())
        self.assertEqual(config.save(self.admin, OTHER, "another_bot"), [self.admin])
        self.assertFalse(TelegramLink.objects.exists())
        self.assertTrue(AuditLog.objects.filter(action="telegram_unlinked", metadata__reason="bot_changed").exists())


class LinkTests(Base):
    def test_admin_links_with_a_fresh_code(self):
        code, entry = linking.create_code(self.admin)
        self.assertNotEqual(entry.code_hash, code)
        self.assertEqual(linking.start_url(code), f"https://t.me/hub_test_bot?start={code}")
        link = linking.redeem(code, sender())
        self.assertEqual((link.user, link.telegram_user_id, link.bot_username), (self.admin, 5001, "hub_test_bot"))
        self.assertTrue(AuditLog.objects.filter(action="telegram_linked", target=self.admin).exists())
        self.assertEqual(Outbox.objects.get().event, "linked")

    def test_codes_work_once_in_private_chats_before_they_expire(self):
        code, _ = linking.create_code(self.admin)
        self.assertIsNone(linking.redeem(code, sender(chat_type="group")))
        self.assertIsNotNone(linking.redeem(code, sender()))
        self.assertIsNone(linking.redeem(code, sender(6001)))
        code, entry = linking.create_code(self.admin)
        LinkCode.objects.filter(pk=entry.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertIsNone(linking.redeem(code, sender(6001)))
        self.assertIsNone(linking.redeem("made-up", sender(6001)))

    def test_a_new_code_replaces_the_unused_one(self):
        first, _ = linking.create_code(self.admin)
        linking.create_code(self.admin)
        self.assertIsNone(linking.redeem(first, sender()))

    def test_only_active_admins(self):
        with self.assertRaises(PermissionDenied):
            linking.create_code(self.editor)
        code, _ = linking.create_code(self.admin)
        User.objects.filter(pk=self.admin.pk).update(role=User.Role.EDITOR)
        self.assertIsNone(linking.redeem(code, sender()))

    def test_relinking_moves_it_and_tells_the_old_account(self):
        self.link(self.admin, 5001)
        self.link(self.admin, 5002)
        self.assertEqual(TelegramLink.objects.get(user=self.admin).telegram_user_id, 5002)
        self.assertTrue(Outbox.objects.filter(chat_id=5001, event="relinked").exists())

    def test_one_telegram_account_per_site_account(self):
        self.link(self.admin, 5001)
        self.link(self.other_admin, 5001)
        self.assertEqual(list(TelegramLink.objects.values_list("user__username", flat=True)), ["admin2"])

    def test_unlink_and_prune(self):
        self.link(self.admin, 5001)
        self.link(self.other_admin, 5002)
        self.assertTrue(linking.unlink(self.admin, self.admin))
        self.assertTrue(Outbox.objects.filter(chat_id=5001, event="unlinked").exists())
        self.assertFalse(linking.unlink(self.admin, self.admin))
        User.objects.filter(pk=self.other_admin.pk).update(is_active=False)
        self.assertEqual(linking.prune_links(), 1)
        self.assertFalse(TelegramLink.objects.exists())


class NotifyTests(Base):
    def setUp(self):
        super().setUp()
        self.link(self.admin, 5001)
        self.link(self.other_admin, 5002)
        Outbox.objects.all().delete()

    def test_on_by_default_goes_to_every_linked_admin(self):
        self.assertEqual(notify.notify("backup_failed", "備份失敗", "磁碟剩餘空間不足", "/app/admin/maintenance/"), 2)
        message = Outbox.objects.first()
        self.assertIn("<b>備份失敗</b>", message.text)
        self.assertIn('href="http://', message.text)
        self.assertEqual(message.summary, "備份失敗：磁碟剩餘空間不足")

    def test_off_by_default_and_switches(self):
        self.assertEqual(notify.notify("backup_done", "備份完成"), 0)
        NotificationSettings.objects.update_or_create(pk=1, defaults={"events": {"backup_done": True, "backup_failed": False}})
        self.assertEqual(notify.notify("backup_done", "備份完成"), 2)
        self.assertEqual(notify.notify("backup_failed", "備份失敗"), 0)

    def test_own_actions_are_not_sent_back_unless_asked(self):
        NotificationSettings.objects.update_or_create(pk=1, defaults={"events": {"document_created": True}})
        self.assertEqual(notify.notify("document_created", "新文件", actor=self.admin), 1)
        self.assertEqual(Outbox.objects.get().user, self.other_admin)
        NotificationSettings.objects.filter(pk=1).update(include_own=True)
        self.assertEqual(notify.notify("document_created", "新文件", actor=self.admin), 2)
        # Security events always go to everyone.
        self.assertEqual(notify.notify("mfa_disabled", "關閉雙因素", actor=self.admin), 2)

    def test_not_to_accounts_no_longer_admins(self):
        User.objects.filter(pk=self.other_admin.pk).update(role=User.Role.EDITOR)
        self.assertEqual(notify.notify("backup_failed", "備份失敗"), 1)

    def test_text_is_escaped_and_links_stay_on_this_site(self):
        notify.notify("backup_failed", "<script>", "a & b")
        self.assertIn("&lt;script&gt;", Outbox.objects.first().text)
        self.assertIn("a &amp; b", Outbox.objects.first().text)
        with self.assertRaises(ValueError):
            notify.notify("backup_failed", "x", url="https://evil.example/")

    def test_alerts_send_the_start_and_the_end_once(self):
        self.assertEqual(notify.raise_alert("backup", "backup_failed", "備份失敗"), 2)
        self.assertEqual(notify.raise_alert("backup", "backup_failed", "備份失敗"), 0)
        self.assertEqual(notify.resolve_alert("backup", "backup_failed", "備份"), 2)
        self.assertEqual(notify.resolve_alert("backup", "backup_failed", "備份"), 0)
        self.assertTrue(Outbox.objects.filter(summary__startswith="已恢復：備份").exists())

    def test_at_most_once_per_window(self):
        every = timedelta(hours=1)
        self.assertEqual(notify.notify_at_most("login:editor", every, "login_failures", "登入連續失敗"), 2)
        self.assertEqual(notify.notify_at_most("login:editor", every, "login_failures", "登入連續失敗"), 0)
        later = timezone.now() + timedelta(hours=2)
        with patch("django.utils.timezone.now", return_value=later):
            self.assertEqual(notify.notify_at_most("login:editor", every, "login_failures", "登入連續失敗"), 2)

    def test_test_message_ignores_switches_and_needs_a_link(self):
        NotificationSettings.objects.update_or_create(pk=1, defaults={"events": {"backup_failed": False}})
        self.assertEqual(notify.send_test(self.admin).event, "test")
        self.assertIsNone(notify.send_test(self.editor))

    def test_prune_after_thirty_days(self):
        notify.notify("backup_failed", "備份失敗")
        Outbox.objects.update(created_at=timezone.now() - timedelta(days=31))
        self.assertEqual(notify.prune(), 2)
