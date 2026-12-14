"""C1: the messenger service (docs/docs/MESSAGING_PLAN.md, 新的 messenger 服務, 陌生人與安全, Outbox).

One process: it sends what the site queued in Outbox and long-polls Telegram for what people write to the bot.
Only one may receive for a token, so it holds a database advisory lock while it runs."""
import time
from datetime import timedelta

from django.db import OperationalError, close_old_connections, connections, transaction
from django.utils import timezone

from comments.services import purge as purge_comments
from mistakes import hooks as mistakes

from . import comments, config, linking, notebooks, notify, uploads
from .channels.telegram import Client, TelegramError
from .events import EVENTS
from .models import MessengerState, Outbox, PendingPhoto, TelegramLink

LOCK_KEY = 0x4B48_4D53  # "KHMS"
POLL_SECONDS = 10
HEARTBEAT_SECONDS = 15
RELOAD_SECONDS = 30
IDLE_SECONDS = 30
HOUSEKEEPING_SECONDS = 3600
BATCH = 20
# Waits after the 1st…5th failed attempt; after the 5th retry the message is marked failed.
BACKOFF = [timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=30), timedelta(hours=2), timedelta(hours=6)]
# Telegram accounts that are not linked: one reply per day each, and at most this many counted per minute.
STRANGER_REPLY_EVERY = timedelta(hours=24)
STRANGER_PER_MINUTE = 20
STRANGER_REPLY = "這個 bot 不對外開放。"
HELP = ("直接傳相片，就會加到目前的相簿（以「檔案」方式傳送可保留原圖）。\n"
        "/album　切換相簿，或建立新相簿\n/album 關鍵字　搜尋相簿")
HELP_MISTAKES = "\n/mistake　改放進錯題本，一張就是一題\n/mistake 關鍵字　搜尋錯題本"
CHECK_SECONDS = 60


def hour_key(moment):
    return moment.strftime("%Y-%m-%dT%H")


def count_ignored(now=None):
    now = now or timezone.now()
    with transaction.atomic():
        state = MessengerState.objects.select_for_update().get_or_create(pk=1)[0]
        oldest = hour_key(now - timedelta(hours=24))
        counts = {key: value for key, value in state.ignored.items() if key > oldest}
        counts[hour_key(now)] = counts.get(hour_key(now), 0) + 1
        state.ignored = counts
        state.save(update_fields=["ignored"])


def ignored_last_day(now=None):
    oldest = hour_key((now or timezone.now()) - timedelta(hours=24))
    return sum(value for key, value in MessengerState.current().ignored.items() if key > oldest)


class Messenger:
    def __init__(self, client_class=Client, say=print, poll_seconds=POLL_SECONDS):
        self.client_class = client_class
        self.say = say
        self.poll_seconds = poll_seconds
        self.client = None
        self.token = None
        self.bot = ""
        self.lock_connection = None
        self.strangers = {}  # telegram id -> {"replied": datetime, "minute": str, "count": int}
        self.timers = {}

    # ---- the lock ---------------------------------------------------------------------------------------
    def acquire(self):
        """True when this process holds the lock (on its own connection, so closing the others keeps it)."""
        try:
            if self.lock_connection is not None:
                with self.lock_connection.cursor() as cursor:
                    cursor.execute("SELECT 1")
                return True
        except Exception:
            self.release()
        connection = connections.create_connection("default")
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_try_advisory_lock(%s)", [LOCK_KEY])
                held = cursor.fetchone()[0]
        except OperationalError:
            connection.close()
            return False
        if not held:
            connection.close()
            return False
        self.lock_connection = connection
        return True

    def release(self):
        if self.lock_connection is not None:
            try:
                self.lock_connection.close()
            except Exception:
                pass
        self.lock_connection = None

    # ---- the token ----------------------------------------------------------------------------------------
    def status(self, value, error=""):
        MessengerState.current()
        MessengerState.objects.filter(pk=1).update(bot_status=value, last_error=error[:500])

    def reload(self):
        token = config.current()
        if token.state != "ok":
            self.client, self.token = None, None
            self.status(token.state)
            return False
        if token.value == self.token and self.client is not None:
            return True
        client = self.client_class(token.value)
        try:
            me = client.get_me()
        except TelegramError as failure:
            self.client, self.token = None, None
            self.status("invalid" if failure.unauthorized else "error", failure.description)
            return False
        self.client, self.token, self.bot = client, token.value, me.get("username", "")
        config.remember_bot(self.bot)
        self.status("ok")
        self.say(f"已連線到 bot @{self.bot}")
        return True

    # ---- sending ------------------------------------------------------------------------------------------
    def allowed(self, message):
        """Events only reach accounts that are still active admins; service messages (unlinked…) always go."""
        if message.event not in EVENTS:
            return True
        user = message.user
        return bool(user and linking.is_linkable(user) and TelegramLink.objects.filter(user=user, chat_id=message.chat_id).exists())

    def send_due(self, now=None):
        linking.prune_links()
        now = now or timezone.now()
        sent = 0
        due = Outbox.objects.select_related("user").filter(status=Outbox.Status.PENDING, next_attempt_at__lte=now)
        for message in due.order_by("created_at")[:BATCH]:
            if not self.allowed(message):
                self.finish(message, Outbox.Status.FAILED, "收件人已不是管理員或已解除綁定")
                continue
            try:
                self.client.send_message(message.chat_id, message.text, message.markup)
            except TelegramError as failure:
                if failure.unauthorized:
                    # The token stopped working: keep the message and look at the token again.
                    self.client, self.token = None, None
                    self.status("invalid", failure.description)
                    break
                self.failed(message, failure, now)
                continue
            self.finish(message, Outbox.Status.SENT)
            sent += 1
        return sent

    def finish(self, message, status, error=""):
        message.status = status
        message.error = error[:500]
        if status == Outbox.Status.SENT:
            message.sent_at = timezone.now()
        message.save(update_fields=["status", "error", "sent_at"])

    def failed(self, message, failure, now):
        message.error = failure.description[:500] or str(failure)
        if failure.undeliverable:
            message.status = Outbox.Status.FAILED
        elif failure.retry_after:
            message.next_attempt_at = now + timedelta(seconds=int(failure.retry_after))
        else:
            message.attempts += 1
            if message.attempts > len(BACKOFF):
                message.status = Outbox.Status.FAILED
            else:
                message.next_attempt_at = now + BACKOFF[message.attempts - 1]
        message.save(update_fields=["status", "error", "attempts", "next_attempt_at"])

    # ---- receiving ----------------------------------------------------------------------------------------
    def receive(self, short=False):
        state = MessengerState.current()
        offset = state.update_offset if state.offset_bot == self.bot else 0
        try:
            updates = self.client.get_updates(offset, min(self.poll_seconds, 1) if short else self.poll_seconds)
        except TelegramError as failure:
            if failure.unauthorized:
                self.client, self.token = None, None
                self.status("invalid", failure.description)
            elif failure.status == 409:
                self.status("error", "另一個程式正在接收這個 bot 的訊息（開發站和正式站要用不同的 bot）")
                time.sleep(self.poll_seconds)
            else:
                self.status("error", failure.description)
                time.sleep(min(self.poll_seconds, 5))
            return 0
        if state.bot_status == "error":
            self.status("ok")  # the connection is back: an old error must not stay on the admin page
        for update in updates:
            try:
                self.handle(update)
            except Exception as failure:  # one bad update must not stop the others
                self.say(f"略過一則無法處理的訊息：{type(failure).__name__}")
            offset = update["update_id"] + 1
        if updates:
            MessengerState.objects.filter(pk=1).update(update_offset=offset, offset_bot=self.bot)
        return len(updates)

    def handle(self, update, now=None):
        if update.get("callback_query"):
            return self.handle_button(update["callback_query"], now)
        message = update.get("message") or {}
        person, chat = message.get("from") or {}, message.get("chat") or {}
        if not person.get("id") or person.get("is_bot") or not chat.get("id"):
            return
        sender = linking.Sender(
            id=person["id"], chat_id=chat["id"], chat_type=chat.get("type", ""),
            display_name=" ".join(part for part in (person.get("first_name"), person.get("last_name")) if part),
            username=person.get("username", ""),
        )
        if sender.chat_type != "private":
            count_ignored(now)
            return
        text = (message.get("text") or "").strip()
        link = TelegramLink.objects.select_related("user").filter(telegram_user_id=sender.id).first()
        if text.startswith("/start"):
            parts = text.split(maxsplit=1)
            if len(parts) == 2 and linking.redeem(parts[1], sender):
                return
            if link and linking.is_linkable(link.user):
                if len(parts) == 2:
                    notify.queue(link, "reply", "連結已失效", "請回到網站的「系統 › 通知」重新按「綁定我的 Telegram」。")
                else:
                    notify.queue(link, "reply", "已綁定", f"這個 Telegram 帳號綁定在 {link.user.display_name or link.user.username}。")
                return
        if link is None or not linking.is_linkable(link.user):
            self.stranger(sender, now)
            return
        # C3: photos, /album, /mistake and the answer to a question the bot asked.
        if text.startswith("/"):
            uploads.cancel_wait(link)
        if uploads.is_media(message):
            uploads.receive(link, message, now)
        elif text.startswith("/album"):
            parts = text.split(maxsplit=1)
            uploads.show_albums(link, parts[1].strip()[:60] if len(parts) == 2 else "")
        elif text.split(maxsplit=1)[:1] in (["/mistake"], ["/mistakes"]):
            notebooks.show(link, text.partition(" ")[2].strip()[:60])
        elif text and not text.startswith("/") and self.answered(link, text, now):
            pass
        else:
            notify.queue(link, "reply", "Knowledge Hub", HELP + (HELP_MISTAKES if mistakes.enabled() else ""))

    def answered(self, link, text, now):
        if link.awaiting == "album_name":  # a new album is where photos go from then on
            uploads.settle(self.client, link)
        return uploads.awaited(link, text, now)

    def handle_button(self, callback, now=None):
        """A press on one of the bot's buttons. Strangers' presses are counted like their messages."""
        person = callback.get("from") or {}
        chat = (callback.get("message") or {}).get("chat") or {}
        data = str(callback.get("data") or "")
        link = TelegramLink.objects.select_related("user").filter(telegram_user_id=person.get("id")).first()
        if link is None or not linking.is_linkable(link.user) or chat.get("type") != "private":
            self.answer(callback)
            count_ignored(now)
            return
        if data.startswith("comment:"):
            self.handle_comment(callback, link, data.removeprefix("comment:"))
            return
        self.answer(callback)
        if data == "album:search":
            uploads.wait_for(link, "album_search")
        elif data == "album:new":
            uploads.wait_for(link, "album_name")
        elif data == "mistake:search":
            uploads.wait_for(link, "mistake_search")
        elif data.startswith("mistake:"):
            uploads.settle(self.client, link)
            notebooks.choose(link, data.removeprefix("mistake:"))
        elif data.startswith("album:"):
            uploads.settle(self.client, link)
            uploads.choose(link, data.removeprefix("album:"))
        elif data.startswith("layout:"):
            document_id, _, key = data.removeprefix("layout:").partition(":")
            uploads.set_layout(link, document_id, key)

    def answer(self, callback, text=""):
        """Telegram shows the button as busy until it is answered."""
        try:
            self.client.answer_callback(callback.get("id", ""), text)
        except TelegramError:
            pass

    def handle_comment(self, callback, link, data):
        """L4: 核准, 刪除 and 復原 under a message about a comment."""
        message = callback.get("message") or {}
        try:
            text, edited, markup = comments.press(link.user, data, message.get("text") or "")
        except Exception:
            self.answer(callback, "無法完成操作，請到網站處理。")
            raise
        self.answer(callback, text)
        if edited and message.get("message_id"):
            try:
                self.client.edit_message(link.chat_id, message["message_id"], edited, markup)
            except TelegramError as failure:  # what was asked is done; only the message stays as it was
                self.say(f"無法更新留言通知：{failure.description}")

    def stranger(self, sender, now=None):
        """Count it, answer once a day, store nothing it sent."""
        now = now or timezone.now()
        entry = self.strangers.setdefault(sender.id, {"replied": None, "minute": "", "count": 0})
        minute = now.strftime("%Y-%m-%dT%H:%M")
        if entry["minute"] != minute:
            entry["minute"], entry["count"] = minute, 0
        entry["count"] += 1
        if entry["count"] > STRANGER_PER_MINUTE:
            return
        count_ignored(now)
        if entry["replied"] is None or now - entry["replied"] >= STRANGER_REPLY_EVERY:
            entry["replied"] = now
            notify.queue(sender.chat_id, "stranger", STRANGER_REPLY)

    # ---- the loop -----------------------------------------------------------------------------------------
    def due(self, name, every):
        moment = time.monotonic()
        if moment - self.timers.get(name, -every) >= every:
            self.timers[name] = moment
            return True
        return False

    def housekeeping(self, now=None):
        now = now or timezone.now()
        notify.prune(now)
        linking.prune_codes(now)
        uploads.prune(now)
        purge_comments(now)
        self.strangers = {key: value for key, value in self.strangers.items()
                          if value["replied"] and now - value["replied"] < STRANGER_REPLY_EVERY}

    def step(self):
        close_old_connections()
        if self.due("heartbeat", HEARTBEAT_SECONDS):
            MessengerState.current()
            MessengerState.objects.filter(pk=1).update(seen_at=timezone.now())
        if self.due("checks", CHECK_SECONDS):
            from .hooks import CHECKS
            for check in CHECKS:
                try:
                    check()
                except Exception as failure:
                    self.say(f"定期檢查 {getattr(check, '__name__', check)} 失敗：{failure}")
        if self.due("housekeeping", HOUSEKEEPING_SECONDS):
            self.housekeeping()
        # Read the token again now and then: it may have been changed or removed in the admin pages.
        if self.due("reload", RELOAD_SECONDS):
            self.reload()
        if self.client is None:
            time.sleep(1)
            return
        self.send_due()
        # Photos sent together are added a few seconds after the last one: poll briefly while some wait.
        self.receive(short=PendingPhoto.objects.exists())
        uploads.flush(self.client)

    def run_forever(self):
        self.say("messenger 服務已啟動")
        while not self.acquire():
            self.say("另一個 messenger 正在執行，30 秒後再試")
            time.sleep(IDLE_SECONDS)
        try:
            while True:
                if not self.acquire():
                    self.say("失去了執行鎖，等待重新取得")
                    time.sleep(IDLE_SECONDS)
                    continue
                self.step()
        finally:
            self.release()
