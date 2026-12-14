import json
import threading
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from users.models import User

from . import config, linking, notify, service
from .channels.telegram import Client, TelegramError
from .models import MessengerState, Outbox, TelegramConfig, TelegramLink

TOKEN = "123456789:AAH" + "x" * 32


class FakeClient:
    """Stands in for Telegram: hands out scripted updates and records what was sent."""
    instances = []

    def __init__(self, token):
        self.token = token
        self.updates = []
        self.sent = []
        self.send_errors = []
        self.poll_errors = []
        self.me = {"username": "hub_test_bot"}
        FakeClient.instances.append(self)

    def get_me(self):
        if isinstance(self.me, Exception):
            raise self.me
        return self.me

    def get_updates(self, offset, timeout):
        if self.poll_errors:
            raise self.poll_errors.pop(0)
        batch = [update for update in self.updates if update["update_id"] >= offset]
        self.updates = []
        return batch

    def answer_callback(self, callback_id, text=""):
        pass

    def send_message(self, chat_id, text, markup=None):
        if self.send_errors:
            raise self.send_errors.pop(0)
        self.sent.append((chat_id, text))


def update(update_id, text, user_id=7001, chat_type="private", first_name="Some", username="someone"):
    return {"update_id": update_id, "message": {
        "message_id": update_id, "text": text,
        "from": {"id": user_id, "is_bot": False, "first_name": first_name, "username": username},
        "chat": {"id": user_id, "type": chat_type},
    }}


@override_settings(TELEGRAM_BOT_TOKEN="")
class MessengerTests(TestCase):
    def setUp(self):
        FakeClient.instances = []
        self.admin = User.objects.create_user("admin", "admin@example.test", role=User.Role.ADMIN, display_name="安神")
        config.save(self.admin, TOKEN, "hub_test_bot")
        self.messenger = service.Messenger(client_class=FakeClient, say=lambda text: None, poll_seconds=0)
        self.assertTrue(self.messenger.reload())
        self.client = self.messenger.client

    def deliver(self, *updates):
        self.client.updates = list(updates)
        self.messenger.receive()
        self.messenger.send_due()

    def test_a_lost_connection_is_forgotten_once_it_is_back(self):
        self.client.poll_errors = [TelegramError(0, "無法連線到 Telegram：reset")]
        self.messenger.receive()
        state = MessengerState.current()
        self.assertEqual((state.bot_status, state.last_error), ("error", "無法連線到 Telegram：reset"))
        self.messenger.receive()
        state = MessengerState.current()
        self.assertEqual((state.bot_status, state.last_error), ("ok", ""))

    def test_reload_reads_the_bot_and_reports_problems(self):
        self.assertEqual(MessengerState.current().bot_status, "ok")
        config.clear(self.admin)
        self.assertFalse(self.messenger.reload())
        self.assertEqual(MessengerState.current().bot_status, "missing")

        class Refused(FakeClient):
            def get_me(self):
                raise TelegramError(401, "Unauthorized")
        config.save(self.admin, TOKEN, "hub_test_bot")
        refused = service.Messenger(client_class=Refused, say=lambda text: None)
        self.assertFalse(refused.reload())
        self.assertEqual(MessengerState.current().bot_status, "invalid")

    def test_linking_through_start(self):
        code, _ = linking.create_code(self.admin)
        self.deliver(update(1, f"/start {code}", user_id=5001, first_name="Anson", username="anson_tg"))
        self.assertEqual(TelegramLink.objects.get().user, self.admin)
        self.assertEqual(self.client.sent[0][0], 5001)
        self.assertIn("綁定完成", self.client.sent[0][1])
        self.assertEqual(MessengerState.current().update_offset, 2)

    def test_strangers_get_one_reply_and_nothing_is_kept(self):
        photo = update(3, "", user_id=9001)
        photo["message"]["photo"] = [{"file_id": "secret-file", "width": 90, "height": 90}]
        self.deliver(update(1, "/start", user_id=9001), update(2, "/status", user_id=9001), photo,
                     update(4, "/start made-up-code", user_id=9001))
        self.assertEqual(self.client.sent, [(9001, f"<b>{service.STRANGER_REPLY}</b>")])
        self.assertEqual(service.ignored_last_day(), 4)
        self.assertFalse(Outbox.objects.filter(text__contains="status").exists())
        self.assertFalse(Outbox.objects.filter(text__contains="secret-file").exists())

    def test_floods_are_not_even_counted(self):
        self.deliver(*[update(n, "hi", user_id=9002) for n in range(1, 31)])
        self.assertEqual(service.ignored_last_day(), service.STRANGER_PER_MINUTE)
        self.assertEqual(len(self.client.sent), 1)

    def test_groups_are_ignored(self):
        code, _ = linking.create_code(self.admin)
        self.deliver(update(1, f"/start {code}", user_id=5001, chat_type="group"))
        self.assertFalse(TelegramLink.objects.exists())
        self.assertEqual(self.client.sent, [])

    def test_linked_admins_get_help_and_a_used_link_is_explained(self):
        code, _ = linking.create_code(self.admin)
        self.deliver(update(1, f"/start {code}", user_id=5001))
        self.client.sent.clear()
        self.deliver(update(2, f"/start {code}", user_id=5001), update(3, "hello", user_id=5001))
        self.assertIn("連結已失效", self.client.sent[0][1])
        self.assertIn(service.HELP, self.client.sent[1][1])

    def test_retries_then_gives_up(self):
        TelegramLink.objects.create(user=self.admin, telegram_user_id=5001, chat_id=5001, bot_username="hub_test_bot")
        notify.notify("backup_failed", "備份失敗")
        message = Outbox.objects.get()
        now = timezone.now()
        for attempt, wait in enumerate(service.BACKOFF, start=1):
            self.client.send_errors = [TelegramError(502, "Bad Gateway")]
            self.messenger.send_due(now)
            message.refresh_from_db()
            self.assertEqual((message.status, message.attempts), ("pending", attempt))
            self.assertEqual(message.next_attempt_at, now + wait)
            now = message.next_attempt_at
        self.client.send_errors = [TelegramError(502, "Bad Gateway")]
        self.messenger.send_due(now)
        message.refresh_from_db()
        self.assertEqual(message.status, "failed")

    def test_rate_limits_wait_and_blocked_chats_fail(self):
        TelegramLink.objects.create(user=self.admin, telegram_user_id=5001, chat_id=5001, bot_username="hub_test_bot")
        notify.notify("backup_failed", "備份失敗")
        now = timezone.now()
        self.client.send_errors = [TelegramError(429, "Too Many Requests", retry_after=17)]
        self.messenger.send_due(now)
        message = Outbox.objects.get()
        self.assertEqual((message.status, message.attempts, message.next_attempt_at), ("pending", 0, now + timedelta(seconds=17)))
        self.client.send_errors = [TelegramError(403, "Forbidden: bot was blocked by the user")]
        self.messenger.send_due(now + timedelta(seconds=17))
        message.refresh_from_db()
        self.assertEqual(message.status, "failed")
        self.assertIn("blocked", message.error)

    def test_a_revoked_token_keeps_the_message(self):
        TelegramLink.objects.create(user=self.admin, telegram_user_id=5001, chat_id=5001, bot_username="hub_test_bot")
        notify.notify("backup_failed", "備份失敗")
        self.client.send_errors = [TelegramError(401, "Unauthorized")]
        self.messenger.send_due()
        self.assertEqual(Outbox.objects.get().status, "pending")
        self.assertIsNone(self.messenger.client)
        self.assertEqual(MessengerState.current().bot_status, "invalid")

    def test_events_only_reach_current_admins(self):
        TelegramLink.objects.create(user=self.admin, telegram_user_id=5001, chat_id=5001, bot_username="hub_test_bot")
        notify.notify("backup_failed", "備份失敗")
        User.objects.filter(pk=self.admin.pk).update(role=User.Role.EDITOR)
        self.messenger.send_due()
        # The link went, the event was not sent; the notice that it was unlinked was.
        self.assertFalse(TelegramLink.objects.exists())
        self.assertEqual(Outbox.objects.get(event="backup_failed").status, "failed")
        self.assertEqual([event for event, in Outbox.objects.filter(status="sent").values_list("event")], ["unlinked"])

    def test_another_bot_starts_from_its_own_offset(self):
        MessengerState.objects.filter(pk=1).update(update_offset=500, offset_bot="old_bot")
        self.deliver(update(1, "/start", user_id=9001))
        self.assertEqual(MessengerState.current().update_offset, 2)

    def test_housekeeping_forgets_old_strangers(self):
        self.messenger.strangers = {1: {"replied": timezone.now() - timedelta(days=2), "minute": "", "count": 0}}
        self.messenger.housekeeping()
        self.assertEqual(self.messenger.strangers, {})


class LockTests(TransactionTestCase):
    def test_only_one_messenger_receives(self):
        first = service.Messenger(client_class=FakeClient, say=lambda text: None)
        second = service.Messenger(client_class=FakeClient, say=lambda text: None)
        try:
            self.assertTrue(first.acquire())
            self.assertFalse(second.acquire())
            first.release()
            self.assertTrue(second.acquire())
        finally:
            first.release()
            second.release()


class Handler(BaseHTTPRequestHandler):
    replies = {}
    seen = []

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        Handler.seen.append((self.path, json.loads(self.rfile.read(length) or b"{}")))
        status, body = Handler.replies.get(self.path.rsplit("/", 1)[-1], (200, {"ok": True, "result": True}))
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


class ClientTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        super().tearDownClass()

    def setUp(self):
        Handler.replies, Handler.seen = {}, []
        self.client = Client(TOKEN, base=self.base)

    def test_calls_and_results(self):
        Handler.replies["getMe"] = (200, {"ok": True, "result": {"username": "hub_test_bot"}})
        self.assertEqual(self.client.get_me(), {"username": "hub_test_bot"})
        self.client.send_message(5001, "x" * 5000)
        path, params = Handler.seen[-1]
        self.assertEqual(path, f"/bot{TOKEN}/sendMessage")
        self.assertEqual((params["chat_id"], len(params["text"]), params["parse_mode"]), (5001, 4096, "HTML"))
        self.client.edit_message(5001, 7, "done")
        path, params = Handler.seen[-1]
        self.assertEqual((path, params["message_id"], "reply_markup" in params), (f"/bot{TOKEN}/editMessageText", 7, False))
        self.client.get_updates(42, 0)
        self.assertEqual(Handler.seen[-1][1], {"offset": 42, "timeout": 0, "allowed_updates": ["message", "callback_query"]})

    def test_errors_never_show_the_token(self):
        Handler.replies["getMe"] = (401, {"ok": False, "error_code": 401, "description": "Unauthorized"})
        with self.assertRaises(TelegramError) as raised:
            self.client.get_me()
        self.assertTrue(raised.exception.unauthorized)
        self.assertNotIn(TOKEN, str(raised.exception))
        Handler.replies["sendMessage"] = (429, {"ok": False, "error_code": 429, "description": "Too Many Requests",
                                                "parameters": {"retry_after": 9}})
        with self.assertRaises(TelegramError) as raised:
            self.client.send_message(1, "hi")
        self.assertEqual(raised.exception.retry_after, 9)

    def test_unreachable(self):
        with self.assertRaises(TelegramError) as raised:
            Client(TOKEN, base="http://127.0.0.1:9").get_me()
        self.assertEqual(raised.exception.status, 0)
        self.assertNotIn(TOKEN, str(raised.exception))


class ConfigRemembersTheBot(TestCase):
    def test_remember_bot(self):
        config.remember_bot("from_env_bot")
        self.assertEqual(TelegramConfig.current().bot_username, "from_env_bot")
