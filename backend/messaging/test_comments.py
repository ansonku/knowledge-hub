from datetime import timedelta

from django.core.cache import cache
from django.db import transaction
from django.test import override_settings
from django.utils import timezone

from comments import review, services
from comments.models import Comment
from comments.tests import CommentFixture
from documents.models import Document, SiteSettings
from users.models import AuditLog, User

from . import comments, config, hooks, service
from .channels.telegram import TelegramError
from .models import AlertState, NotificationSettings, Outbox, TelegramLink
from .test_service import TOKEN, FakeClient


class CommentClient(FakeClient):
    def __init__(self, token):
        super().__init__(token)
        self.answers, self.edits, self.edit_error = [], [], None

    def answer_callback(self, callback_id, text=""):
        self.answers.append(text)

    def edit_message(self, chat_id, message_id, text, markup=None):
        if self.edit_error:
            raise self.edit_error
        self.edits.append((chat_id, message_id, text, markup))


@override_settings(TELEGRAM_BOT_TOKEN="")
class CommentNoticeTests(CommentFixture):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.other = User.objects.create_user("second", "second@example.test", role=User.Role.ADMIN, display_name="管理員二")
        TelegramLink.objects.create(user=self.admin, telegram_user_id=5001, chat_id=5001, bot_username="hub_test_bot")
        TelegramLink.objects.create(user=self.other, telegram_user_id=5002, chat_id=5002, bot_username="hub_test_bot")
        config.save(self.admin, TOKEN, "hub_test_bot")
        self.messenger = service.Messenger(client_class=CommentClient, say=lambda text: None, poll_seconds=0)
        self.messenger.reload()
        self.telegram = self.messenger.client

    def messages(self, chat=5001):
        return list(Outbox.objects.filter(event="comment_new", chat_id=chat).order_by("pk"))

    def press(self, data, person=5001, text="原本的訊息"):
        """Returns (the short answer, the edit or None)."""
        self.telegram.answers, self.telegram.edits = [], []
        self.telegram.updates = [{"update_id": 1, "callback_query": {
            "id": "9", "from": {"id": person}, "data": data,
            "message": {"message_id": 77, "text": text, "chat": {"id": person, "type": "private"}}}}]
        service.MessengerState.objects.filter(pk=1).update(update_offset=0)
        self.messenger.receive()
        self.assertEqual(len(self.telegram.answers), 1)  # always, or the button stays busy
        return self.telegram.answers[0], self.telegram.edits[0] if self.telegram.edits else None

    def button(self, comment, label):
        row = (comments.buttons(comment) or {"inline_keyboard": [[]]})["inline_keyboard"][0]
        return next(item["callback_data"] for item in row if item["text"] == label)

    # ---- messages ----
    def test_a_waiting_comment_with_buttons(self):
        comment = self.say("<b>拍得真好</b> & 謝謝\n第二行")
        message = self.messages()[0]
        self.assertEqual(len(self.messages(5002)), 1)
        self.assertIn("&lt;b&gt;拍得真好&lt;/b&gt; &amp; 謝謝\n第二行", message.text)
        self.assertIn("小阿姨 在〈花蓮〉", message.text)
        self.assertIn("/app/admin/comments/", message.text)
        data = [item["callback_data"] for item in message.markup["inline_keyboard"][0]]
        self.assertEqual(data, [f"comment:approve:{comment.pk}", f"comment:delete:{comment.pk}"])
        self.assertTrue(all(len(item) <= 64 for item in data))  # Telegram's limit
        # The list of recent messages on the admin page names it without quoting it.
        self.assertEqual(message.summary, "新留言，等你審核：小阿姨 在〈花蓮〉")

    def test_published_ones_have_a_link_only(self):
        services.trust([self.visitor.pk])
        self.say()
        self.assertIsNone(self.messages()[0].markup)
        self.assertIn(f"/articles/{self.document.pk}/#comments", self.messages()[0].text)

    def test_replies_quote_and_long_texts_are_cut(self):
        first = self.member("七星潭那張\n" + "長" * 100)
        self.say("字" * 500, reply_to=first.pk)
        text = self.messages()[-1].text
        self.assertIn("回覆 阿哲（管理員）：「七星潭那張 ", text)
        self.assertIn("字" * 300 + "…", text)
        self.assertNotIn("字" * 301, text)

    def test_own_comments_are_not_sent_back(self):
        self.member("我自己的")
        self.assertEqual((len(self.messages(5001)), len(self.messages(5002))), (0, 1))
        self.member("成員的", user=self.editor)
        self.assertIn("editor-login（成員）", self.messages(5001)[0].text)

    def test_the_switch_and_refused_comments(self):
        with self.assertRaises(Exception), transaction.atomic():
            self.say("a.com b.com c.com")
        self.assertEqual(self.messages(), [])
        NotificationSettings.objects.update_or_create(pk=1, defaults={"events": {"comment_new": False}})
        self.say()
        self.assertEqual(self.messages(), [])
        self.assertFalse(AlertState.objects.filter(key=comments.STATE).exists())

    # ---- many at once ----
    def test_many_are_summed_up(self):
        for number in range(8):
            self.say(f"第 {number} 則")
        self.member("管理員的不佔名額")
        self.assertEqual(len(self.messages()), 5)
        hooks.check_comments()
        self.assertEqual(len(self.messages()), 5)  # the window is still open
        AlertState.objects.filter(key=comments.STATE).update(window_start=timezone.now() - timedelta(minutes=11))
        hooks.check_comments()
        hooks.check_comments()
        self.assertEqual(len(self.messages()), 6)
        self.assertIn("另外還有 3 則新留言", self.messages()[-1].text)
        self.assertIn("共有 8 則待審核", self.messages()[-1].text)
        self.say("新的一輪")
        self.assertIn("新的一輪", self.messages()[-1].text)

    def test_the_next_comment_closes_an_old_window(self):
        for number in range(6):
            self.say(f"第 {number} 則")
        AlertState.objects.filter(key=comments.STATE).update(window_start=timezone.now() - timedelta(minutes=11))
        self.say("之後的")
        self.assertIn("另外還有 1 則新留言", self.messages()[-2].text)
        self.assertIn("之後的", self.messages()[-1].text)
        self.assertEqual(AlertState.objects.get(key=comments.STATE).count, 1)

    # ---- the buttons ----
    def test_approve_trusts_and_can_be_undone(self):
        comment = self.say()
        answer, edit = self.press(self.button(comment, "核准"))
        self.assertIn("之後免審核", answer)
        comment.refresh_from_db()
        self.assertEqual((comment.status, comment.approved_by), ("approved", self.admin))
        chat, message_id, text, markup = edit
        self.assertEqual((chat, message_id), (5001, 77))
        self.assertIn("已核准", text)
        self.assertIn("你好", text)
        self.assertTrue(AuditLog.objects.filter(action="comments_approve_trust", actor=self.admin).exists())
        back = markup["inline_keyboard"][0][0]["callback_data"]
        self.assertLessEqual(len(back), 64)
        answer, edit = self.press(back)
        self.assertEqual((answer, edit[3]), ("已復原。", comments.buttons(Comment.objects.get())))
        self.visitor.refresh_from_db()
        self.assertEqual((Comment.objects.get().status, self.visitor.trusted_at), ("pending", None))
        answer, edit = self.press(back)  # pressed again
        self.assertEqual(answer, review.UNDO_GONE)

    def test_approve_does_not_trust_where_every_one_is_reviewed(self):
        self.configure(review="every")
        answer, _ = self.press(self.button(self.say(), "核准"))
        self.visitor.refresh_from_db()
        self.assertEqual((answer, self.visitor.trusted_at), ("已核准，留言已公開。", None))

    def test_delete(self):
        comment = self.say()
        answer, edit = self.press(self.button(comment, "刪除"))
        comment.refresh_from_db()
        self.assertEqual((answer, comment.deleted_by), ("已刪除。", self.admin))
        self.press(edit[3]["inline_keyboard"][0][0]["callback_data"])
        comment.refresh_from_db()
        self.assertIsNone(comment.deleted_at)

    def test_somebody_else_was_first(self):
        comment = self.say()
        approve, delete = self.button(comment, "核准"), self.button(comment, "刪除")
        self.press(approve, person=5002)
        # Published on the site or by another admin: this old button must not delete it.
        answer, edit = self.press(delete)
        self.assertEqual((answer, edit[3]), (comments.HANDLED, None))
        comment.refresh_from_db()
        self.assertEqual((comment.status, comment.deleted_at), ("approved", None))
        services.delete([comment.pk], self.other)
        answer, edit = self.press(approve)
        self.assertIn("已經刪除", edit[2])
        Comment.objects.all().delete()
        answer, edit = self.press(approve, text="舊的 <訊息>")
        self.assertEqual((answer, edit[2]), (comments.HANDLED, "<b>這則留言已經刪除。</b>\n舊的 &lt;訊息&gt;"))

    def test_who_may_press(self):
        comment = self.say()
        data = self.button(comment, "核准")
        self.assertEqual(self.press(data, person=9001), ("", None))  # a stranger
        SiteSettings.objects.update_or_create(pk=1, defaults={"require_admin_mfa": True})
        self.assertEqual(self.press(data), (comments.NOT_NOW, None))
        SiteSettings.objects.filter(pk=1).update(require_admin_mfa=False)
        User.objects.filter(pk=self.admin.pk).update(role=User.Role.EDITOR)
        self.assertEqual(self.press(data), ("", None))
        comment.refresh_from_db()
        self.assertEqual(comment.status, "pending")

    def test_an_undo_belongs_to_one_admin(self):
        comment = self.say()
        _, edit = self.press(self.button(comment, "刪除"))
        self.assertEqual(self.press(edit[3]["inline_keyboard"][0][0]["callback_data"], person=5002)[0], review.UNDO_GONE)
        comment.refresh_from_db()
        self.assertIsNotNone(comment.deleted_at)

    def test_nonsense_and_a_message_that_cannot_be_edited(self):
        comment = self.say()
        for data in ("comment:", "comment:approve:", "comment:approve:1", f"comment:publish:{comment.pk}", "comment:undo:"):
            self.press(data)
        comment.refresh_from_db()
        self.assertEqual(comment.status, "pending")
        self.telegram.edit_error = TelegramError(400, "message can't be edited")
        self.press(self.button(comment, "核准"))
        comment.refresh_from_db()
        self.assertEqual(comment.status, "approved")

    def test_unpublished_documents_still_work(self):
        comment = self.say()
        Document.objects.filter(pk=self.document.pk).update(is_trashed=True)
        self.assertEqual(self.press(self.button(comment, "刪除"))[0], "已刪除。")
