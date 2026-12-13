from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from django.core.cache import cache
from django.db import connection
from django.test import Client, TransactionTestCase
from django.utils import timezone

from documents.models import Document, DocumentActivity, SiteSettings
from messaging import notify
from users.models import AuditLog, User

from . import review, services
from .models import BlockedCount, Comment, CommentSettings, Visitor
from .tests import CommentFixture, Fixture

URL = "/api/admin/comments/"


class AdminFixture(CommentFixture):
    def setUp(self):
        super().setUp()
        cache.clear()

    def send(self, path, data, client=None, method="post"):
        return getattr(client or self.client, method)(f"{URL}{path}", data, content_type="application/json")

    def act(self, action, *targets, client=None):
        response = self.send("actions/", {"action": action, "ids": [str(getattr(item, "pk", item)) for item in targets]}, client)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def undo(self, code, client=None):
        return self.send("undo/", {"undo": code}, client)

    def list(self, tab="pending", **query):
        return self.client.get(URL, {"tab": tab, **query}).json()

    def other_admin(self):
        client = Client()
        client.force_login(User.objects.create_user("second", "second@example.test", role=User.Role.ADMIN))
        return client

    def stranger(self):
        return services.new_visitor()[0]


class PermissionTests(AdminFixture):
    def test_only_admins(self):
        comment = self.say()
        viewer = User.objects.create_user("reader", "reader@example.test")
        calls = [("get", URL), ("get", f"{URL}summary/"), ("get", f"{URL}settings/"), ("put", f"{URL}settings/"), ("post", f"{URL}actions/"),
                 ("post", f"{URL}undo/"), ("post", f"{URL}{comment.pk}/reply/"), ("put", f"/api/documents/{self.document.pk}/comments-enabled/")]
        for user in (None, viewer, self.editor):
            client = Client()
            if user:
                client.force_login(user)
            for method, url in calls:
                with self.subTest(user=user and user.username, url=url):
                    self.assertEqual(getattr(client, method)(url, {}, content_type="application/json").status_code, 403)
        SiteSettings.objects.update_or_create(pk=1, defaults={"require_admin_mfa": True})
        for method, url in calls:  # an admin held back by two-factor
            with self.subTest(url=url):
                response = getattr(self.client, method)(url, {}, content_type="application/json")
                self.assertEqual((response.status_code, str(response.json()["mfa_required"])), (403, "True"))
        comment.refresh_from_db()
        self.assertEqual(comment.status, "pending")

    def test_needs_the_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        response = client.post(f"{URL}actions/", {"action": "approve", "ids": [str(self.say().pk)]}, content_type="application/json")
        self.assertEqual(response.status_code, 403)


class ListTests(AdminFixture):
    def test_rows(self):
        root = self.say("七星潭那張好漂亮，\n可以放大印出來嗎？" + "長" * 60)
        services.approve([root.pk], self.admin)
        answer = self.member("可以", reply_to=root.pk)
        self.say("我也要 example.com", reply_to=answer.pk)
        data = self.list()
        self.assertEqual(data["counts"], {"pending": 1, "approved": 2, "trusted": 0, "blocked": 0})
        row = data["results"][0]
        self.assertEqual((row["has_link"], row["reply_to"], row["member"]), (True, {"name": "阿哲", "text": "可以"}, None))
        self.assertEqual(row["visitor"], {"id": self.visitor.pk, "trusted": False, "blocked": False})
        self.assertEqual(row["document"], {"id": str(self.document.pk), "title": "花蓮", "album": False, "published": True})
        reply, first = self.list("approved")["results"]
        self.assertEqual((reply["reply_to"]["name"], len(reply["reply_to"]["text"])), ("小阿姨", 61))
        self.assertNotIn("\n", reply["reply_to"]["text"])
        self.assertIsNone(first["reply_to"])
        # The site speaks; who wrote it stays known here.
        self.configure(admin_name="site")
        reply = self.list("approved")["results"][0]
        self.assertEqual((reply["name"], reply["member"]["name"]), (SiteSettings.current().name, "阿哲"))
        services.delete([root.pk], self.admin)
        self.assertEqual(self.list("approved")["results"][0]["reply_to"], {"name": None, "text": None})
        self.assertNotIn(self.visitor.token_hash, self.client.get(URL).content.decode())

    def test_recycle_bin_and_unpublished(self):
        self.say()
        self.client.delete(f"/api/documents/{self.document.pk}/publication/")
        self.assertFalse(self.list()["results"][0]["document"]["published"])
        Document.objects.filter(pk=self.document.pk).update(is_trashed=True)
        data = self.list()
        self.assertEqual((data["results"], data["counts"]["pending"]), ([], 0))
        self.assertEqual(self.client.get(f"{URL}summary/").json(), {"pending": 0})

    def test_pages_newest_first(self):
        now = timezone.now()
        for number in range(51):
            Comment.objects.filter(pk=self.say(str(number)).pk).update(created_at=now - timedelta(minutes=number))
        first, second = self.list(), self.list(page=2)
        self.assertEqual((first["results"][0]["text"], len(first["results"]), first["more"]), ("0", 50, True))
        self.assertEqual(([row["text"] for row in second["results"]], second["more"]), (["50"], False))
        self.assertEqual(self.client.get(URL, {"tab": "nope"}).status_code, 400)

    def test_visitors(self):
        self.say()
        stranger = self.stranger()
        services.approve([self.say(name="表哥", visitor=stranger).pk], self.admin)
        services.trust([stranger.pk])
        services.block([self.visitor.pk])
        trusted, blocked = self.list("trusted")["results"], self.list("blocked")["results"]
        self.assertEqual([(row["id"], row["name"], row["comments"]) for row in trusted], [(stranger.pk, "表哥", 1)])
        self.assertEqual([(row["id"], row["comments"]) for row in blocked], [(self.visitor.pk, 0)])

    def test_turned_away_in_the_last_day(self):
        hour = timezone.now().replace(minute=0, second=0, microsecond=0)
        for ago, reason, count in ((0, "rate", 2), (3, "token", 3), (25, "rate", 90)):
            BlockedCount.objects.create(hour=hour - timedelta(hours=ago), reason=reason, count=count)
        self.assertEqual(self.list()["turned_away"], 5)


class ActionTests(AdminFixture):
    def state(self, comment):
        comment.refresh_from_db()
        return comment.status, comment.deleted_at is not None

    def visitor_state(self, visitor=None):
        visitor = visitor or self.visitor
        visitor.refresh_from_db()
        return visitor.trusted_at is not None, visitor.blocked_at is not None

    def test_approve_only_this_one(self):
        comment = self.say()
        data = self.act("approve", comment)
        self.assertEqual((data["changed"], data["skipped"], data["visitors"], data["counts"]["pending"]), (1, 0, 0, 0))
        self.assertEqual((self.state(comment), self.visitor_state()), (("approved", False), (False, False)))
        self.assertEqual(self.undo(data["undo"]).json()["changed"], 1)
        self.assertEqual(self.state(comment), ("pending", False))
        self.assertIsNone(comment.approved_by)

    def test_approve_and_trust(self):
        comment = self.say()
        data = self.act("approve_trust", comment)
        self.assertEqual((data["visitors"], self.visitor_state()), (1, (True, False)))
        self.assertEqual(self.say("再一則").status, "approved")
        self.undo(data["undo"])
        self.assertEqual((self.state(comment), self.visitor_state()), (("pending", False), (False, False)))

    def test_trust_only_where_it_counts(self):
        for setting in ("every", "none"):
            self.configure(review=setting)
            self.act("approve_trust", self.say("看 example.com"))
            self.assertEqual(self.visitor_state(), (False, False))

    def test_undo_keeps_trust_given_earlier(self):
        services.trust([self.visitor.pk])
        data = self.act("approve_trust", self.say("看 example.com"))
        self.assertEqual(data["visitors"], 0)
        self.undo(data["undo"])
        self.assertEqual(self.visitor_state(), (True, False))

    def test_delete_and_block(self):
        services.trust([self.visitor.pk])
        kept, spam, other = self.say("正常"), self.say("廣告 a.com"), self.member("成員的")
        data = self.act("delete_block", spam, other)
        self.assertEqual((data["changed"], data["visitors"]), (2, 1))
        self.assertEqual((self.state(kept), self.state(spam), self.state(other)), (("approved", False), ("pending", True), ("approved", True)))
        self.assertEqual(self.visitor_state(), (False, True))
        self.undo(data["undo"])
        self.assertEqual((self.state(spam), self.state(other), self.visitor_state()), (("pending", False), ("approved", False), (True, False)))

    def test_visitors(self):
        services.trust([self.visitor.pk])
        data = self.act("untrust", self.visitor)
        self.assertEqual((data["changed"], self.visitor_state()), (1, (False, False)))
        self.undo(data["undo"])
        self.assertEqual(self.visitor_state(), (True, False))
        services.block([self.visitor.pk])
        data = self.act("unblock", self.visitor)
        self.assertEqual(self.visitor_state(), (False, False))
        self.undo(data["undo"])
        self.assertEqual(self.visitor_state(), (False, True))

    def test_what_others_handled_is_left_out(self):
        waiting, done, gone = self.say("一"), self.say("二"), self.say("三")
        services.approve([done.pk], self.admin)
        services.delete([gone.pk], self.admin)
        data = self.act("approve", waiting, done, gone, "00000000-0000-0000-0000-000000000000", waiting)
        self.assertEqual((data["changed"], data["skipped"]), (1, 3))
        again = self.act("approve", waiting)
        self.assertEqual((again["changed"], again["undo"]), (0, None))
        self.undo(data["undo"])
        self.assertEqual(self.state(done)[0], "approved")

    def test_undo_once_by_the_same_admin_in_time(self):
        comment = self.say()
        code = self.act("delete", comment)["undo"]
        self.assertEqual(self.undo(code, self.other_admin()).status_code, 400)
        self.assertEqual(self.undo("nonsense").status_code, 400)
        self.assertEqual(self.undo(code).status_code, 200)
        self.assertEqual(self.undo(code).json(), {"detail": review.UNDO_GONE})

    def test_undo_leaves_what_changed_since(self):
        comment = self.say()
        data = self.act("approve_trust", comment)
        self.member("回覆", reply_to=comment.pk)  # answered: it stays
        services.block([self.visitor.pk])  # blocked: not touched
        self.assertEqual({**self.undo(data["undo"]).json(), "counts": None}, {"changed": 0, "skipped": 1, "counts": None})
        self.assertEqual((self.state(comment), self.visitor_state()), (("approved", False), (False, True)))
        # Deleted again by somebody else after it was brought back.
        data = self.act("delete", comment)
        Comment.objects.filter(pk=comment.pk).update(deleted_at=timezone.now())
        self.assertEqual(self.undo(data["undo"]).json()["changed"], 0)
        # Answered within the thread.
        first = self.member("主留言")
        reply = self.say("回覆", reply_to=first.pk, visitor=self.stranger())
        data = self.act("approve", reply)
        self.member("再回覆", reply_to=reply.pk)
        self.assertEqual(self.undo(data["undo"]).json()["skipped"], 1)

    def test_bad_input(self):
        comment = str(self.say().pk)
        for data in ({"action": "publish", "ids": [comment]}, {"action": "approve", "ids": []}, {"action": "approve", "ids": ["1"]},
                     {"action": "untrust", "ids": [comment]}, {"action": "untrust", "ids": [2**70]}, {"action": "approve", "ids": [comment] * 201}, {}):
            self.assertEqual(self.send("actions/", data).status_code, 400, data)

    def test_audit_has_numbers_and_no_words(self):
        data = self.act("delete_block", self.say("很私密的內容", name="某某人"), self.say("第二則", name="某某人"))
        self.undo(data["undo"])
        self.act("approve", "00000000-0000-0000-0000-000000000000")  # nothing done, nothing written
        rows = [row for row in self.client.get("/api/admin/audit/").json()["results"] if row["action"].startswith("comments_")]
        self.assertEqual([row["action"] for row in rows], ["comments_undone", "comments_delete_block"])
        self.assertEqual(rows[1]["detail"]["comments"], {"count": 2, "visitors": 1, "documents": ["花蓮"], "document_count": 1})
        self.assertEqual(rows[0]["detail"]["comments"]["action"], "delete_block")
        stored = str(list(AuditLog.objects.values_list("metadata", flat=True)))
        self.assertNotIn("私密", stored)
        self.assertNotIn("某某人", stored)


class ReplyTests(AdminFixture):
    def reply(self, comment, text="謝謝", **more):
        return self.send(f"{comment.pk}/reply/", {"text": text, **more})

    def test_approves_first(self):
        comment = self.say()
        data = self.reply(comment).json()
        self.assertEqual((data["approved"], data["parent"], data["comment"]["badge"]), (True, str(comment.pk), "admin"))
        self.assertEqual(Comment.objects.filter(status="approved").count(), 2)
        self.visitor.refresh_from_db()
        self.assertIsNone(self.visitor.trusted_at)
        self.assertTrue(AuditLog.objects.filter(action="comments_approve").exists())
        self.assertFalse(self.reply(comment).json()["approved"])
        self.reply(self.say("第二則"), trust=True)
        self.visitor.refresh_from_db()
        self.assertIsNotNone(self.visitor.trusted_at)

    def test_both_or_neither(self):
        comment = self.say()
        self.assertEqual(self.reply(comment, " ").json(), {"text": "請先寫留言內容。"})
        Document.objects.filter(pk=self.document.pk).update(comments_enabled=False)
        self.assertEqual(self.reply(comment).status_code, 400)
        self.client.delete(f"/api/documents/{self.document.pk}/publication/")
        self.assertEqual(self.reply(comment).status_code, 404)
        comment.refresh_from_db()
        self.assertEqual((comment.status, AuditLog.objects.filter(action="comments_approve").count()), ("pending", 0))

    def test_gone(self):
        comment = self.say()
        services.delete([comment.pk], self.admin)
        self.assertEqual(self.reply(comment).status_code, 400)


class SettingsTests(AdminFixture):
    def put(self, **data):
        return self.send("settings/", data, method="put")

    def test_read(self):
        data = self.client.get(f"{URL}settings/").json()
        self.assertEqual((data["enabled"], data["review"], data["per_10_minutes"], data["per_day"], data["pending_limit"]), (True, "first", 3, 20, 200))
        self.assertEqual(data["names"], {"name": "阿哲", "site": SiteSettings.current().name})

    def test_change_some_fields(self):
        CommentSettings.objects.all().delete()
        data = self.put(enabled=True, review="every").json()
        self.assertEqual((data["enabled"], data["review"], data["admin_name"]), (True, "every", "name"))
        self.put(enabled=True)  # nothing new, nothing written
        row = AuditLog.objects.get(action="comment_settings_updated")
        self.assertEqual(row.metadata, {"comment_settings": {"enabled": {"from": False, "to": True}, "review": {"from": "first", "to": "every"}}})
        self.assertEqual(CommentSettings.current().updated_by, self.admin)

    def test_blocked_words_are_tidied_and_not_logged(self):
        self.assertEqual(self.put(blocked_words=" 貸款 \n\nCasino\r\nｃａｓｉｎｏ\n").json()["blocked_words"], "貸款\nCasino")
        self.refused("text", text="casino")
        self.assertEqual(AuditLog.objects.get(action="comment_settings_updated").metadata, {"comment_settings": {"blocked_words": {"from": 0, "to": 2}}})
        self.assertEqual(self.put(blocked_words="").json()["blocked_words"], "")

    def test_bad_values(self):
        for data in ({"review": "maybe"}, {"admin_name": "x"}, {"per_10_minutes": 0}, {"per_day": 1001}, {"pending_limit": 5}, {"enabled": None},
                     {"blocked_words": "字" * 51}, {"blocked_words": "\n".join(map(str, range(201)))}):
            self.assertEqual(self.put(**data).status_code, 400, data)
        self.assertFalse(AuditLog.objects.filter(action="comment_settings_updated").exists())

    def test_the_telegram_switch_is_the_one_of_the_notifications_page(self):
        data = self.client.get(f"{URL}settings/").json()
        self.assertEqual((data["telegram_notify"], data["telegram_linked"]), (True, False))
        self.assertFalse(self.put(telegram_notify=False).json()["telegram_notify"])
        self.assertFalse(notify.enabled("comment_new"))
        self.put(telegram_notify=False, per_day=30)  # no change, so nothing more in the audit log
        self.assertEqual(AuditLog.objects.get(action="notifications_updated").metadata["changed"], {"comment_new": False})


class SwitchTests(AdminFixture):
    def switch(self, value, document=None):
        return self.client.put(f"/api/documents/{(document or self.document).pk}/comments-enabled/", {"comments_enabled": value}, content_type="application/json")

    def test_at_once_and_not_an_update(self):
        before = Document.objects.get(pk=self.document.pk).updated_at
        self.assertEqual(self.switch(False).json(), {"comments_enabled": False, "comments_site_enabled": True})
        self.switch(False)
        self.refused("detail", services.CLOSED)
        self.assertEqual(Document.objects.get(pk=self.document.pk).updated_at, before)
        change = DocumentActivity.objects.get(document=self.document, action="metadata")
        self.assertEqual(change.detail, {"comments_enabled": {"from": True, "to": False}})
        detail = self.client.get(f"/api/documents/{self.document.pk}/").json()
        self.assertEqual((detail["comments_enabled"], detail["comments_site_enabled"]), (False, True))

    def test_not_in_the_recycle_bin(self):
        Document.objects.filter(pk=self.document.pk).update(is_trashed=True)
        self.assertEqual(self.switch(False).status_code, 404)


class TogetherTests(Fixture, TransactionTestCase):
    """Two admins at once: each comment is handled by one of them, and undo works once."""

    def setUp(self):
        super().setUp()
        cache.clear()
        self.second = User.objects.create_user("second", "second@example.test", role=User.Role.ADMIN)

    def both(self, *calls):
        def run(call):
            try:
                return call()
            except Exception as error:
                return error
            finally:
                connection.close()
        with ThreadPoolExecutor(len(calls)) as pool:
            return list(pool.map(run, calls))

    def test_the_same_comments(self):
        visitors = [services.new_visitor()[0] for _ in range(4)]
        ids = [self.say(str(number), visitor=visitor).pk for number, visitor in enumerate(visitors)]
        results = self.both(lambda: review.act("approve_trust", ids, self.admin), lambda: review.act("delete_block", ids[::-1], self.second))
        changed = [item["changed"] for item in results]
        # Deleting also takes what was approved just before; approving never takes what is gone.
        self.assertIn(changed, ([4, 4], [0, 4]))
        self.assertEqual(Comment.objects.filter(deleted_at=None).count(), 0)
        self.assertEqual(Visitor.objects.filter(blocked_at__isnull=False, trusted_at=None).count(), 4)

    def test_undo_pressed_twice(self):
        code = review.act("delete", [self.say().pk], self.admin)["undo"]
        results = self.both(*[lambda: review.undo(code, self.admin)] * 2)
        self.assertEqual(sorted(isinstance(item, Exception) for item in results), [False, True])
