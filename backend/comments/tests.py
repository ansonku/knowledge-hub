import tempfile
from datetime import timedelta
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import NotFound, ValidationError

from documents.models import Document, SiteSettings
from users.models import User

from . import rules, services
from .models import Comment, CommentSettings, Visitor


class TextRuleTests(SimpleTestCase):
    def test_text_is_plain_and_keeps_line_breaks(self):
        self.assertEqual(rules.clean_text("  一\r\n\r\n\r\n\r\n二\t三  \n"), "一\n\n二 三")
        self.assertEqual(rules.clean_text("<b>粗</b>"), "<b>粗</b>")  # shown as typed, never as HTML
        self.assertEqual(rules.clean_text("a\x00\x07b\ud800‮c​"), "abc")
        self.assertEqual(rules.clean_text("👨‍👩‍👧"), "👨‍👩‍👧")
        for empty in ("", " \n ", "​ㅤ", "‮"):
            with self.assertRaises(ValidationError):
                rules.clean_text(empty)
        self.assertEqual(len(rules.clean_text("字" * 500)), 500)
        with self.assertRaises(ValidationError):
            rules.clean_text("字" * 501)

    def test_names_are_one_short_line(self):
        self.assertEqual(rules.clean_name("  小\n 阿姨 "), "小 阿姨")
        for bad in ("", "⠀", "名" * 21):
            with self.assertRaises(ValidationError):
                rules.clean_name(bad)

    def test_links_are_counted_however_they_are_written(self):
        for text, count in [
            ("沒有網址。真的", 0), ("版本 1.2.3，檔案 a.txt", 0), ("寫信到 me@example.com", 0), ("看https://example.org/a?b=1 喔", 1),
            ("請看example.com吧", 1), ("WWW.Example.TW", 1), ("ｅｘａｍｐｌｅ．ｃｏｍ", 1), ("example。com", 1),
            ("http://a.com http://b.com、c.net", 3), ("http://a.comhttp://b.com", 2), ("http://a.com,www.b.com", 2), ("https://a.com/x，c.net", 2), ("exam​ple.com", 1),
        ]:
            with self.subTest(text):
                self.assertEqual(rules.count_links(text), count)

    def test_same_text_has_the_same_hash(self):
        self.assertEqual(rules.text_hash("Hello 世界"), rules.text_hash("ｈｅｌｌｏ世\n界"))
        self.assertNotEqual(rules.text_hash("a"), rules.text_hash("b"))


class Fixture:
    """A published article, comments switched on, an Admin, an Editor and a visitor."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        storage = override_settings(DOCUMENT_STORAGE=str(Path(temporary.name)))
        storage.enable()
        self.addCleanup(storage.disable)
        self.admin = User.objects.create_user("boss-login", "admin@example.test", role=User.Role.ADMIN, display_name="阿哲")
        self.editor = User.objects.create_user("editor-login", "editor@example.test", role=User.Role.EDITOR)
        self.client.force_login(self.admin)
        self.document = self.article("花蓮")
        self.configure(enabled=True)
        self.visitor, self.token = services.new_visitor()

    def article(self, title, publish=True):
        pk = self.client.post("/api/documents/", {"file": SimpleUploadedFile("a.md", title.encode()), "title": title}).json()["id"]
        document = Document.objects.get(pk=pk)
        if publish:
            response = self.client.post(f"/api/documents/{pk}/publication/", {"version": str(document.current_version_id), "title": title},
                                        content_type="application/json")
            self.assertEqual(response.status_code, 200, response.content)
        return document

    def configure(self, **values):
        CommentSettings.objects.update_or_create(pk=1, defaults=values)

    def say(self, text="你好", name="小阿姨", visitor=None, document=None, **more):
        return services.add_comment((document or self.document).pk, text, visitor=visitor or self.visitor, name=name, **more)

    def member(self, text="你好", user=None, **more):
        return services.add_comment(self.document.pk, text, user=user or self.admin, **more)

    def refused(self, field, message=None, **more):
        with self.assertRaises(ValidationError) as caught, transaction.atomic():
            self.say(**more)
        self.assertIn(field, caught.exception.detail)
        if message:
            self.assertEqual(str(caught.exception.detail[field]), message)


class CommentFixture(Fixture, TestCase):
    pass


class AddTests(CommentFixture):
    def test_off_until_the_site_allows_it(self):
        CommentSettings.objects.all().delete()
        self.assertFalse(CommentSettings.current().enabled)
        self.refused("detail", services.CLOSED)
        self.configure(enabled=True)
        Document.objects.filter(pk=self.document.pk).update(comments_enabled=False)
        self.refused("detail", services.CLOSED)

    def test_only_published_documents(self):
        private = self.article("內部", publish=False)
        with self.assertRaises(NotFound):
            self.say(document=private)
        self.say()
        Document.objects.filter(pk=self.document.pk).update(is_trashed=True)
        with self.assertRaises(NotFound):
            self.say()

    def test_comments_survive_a_new_publication_and_go_with_the_document(self):
        self.say()
        self.client.delete(f"/api/documents/{self.document.pk}/publication/")
        self.assertEqual(Comment.objects.count(), 1)
        Document.objects.filter(pk=self.document.pk).update(current_version=None)
        self.document.versions.all().delete()
        Document.objects.get(pk=self.document.pk).delete()
        self.assertEqual(Comment.objects.count(), 0)

    def test_visitors_wait_and_members_do_not(self):
        comment = self.say()
        self.assertEqual((comment.status, comment.approved_at, comment.visitor_name), ("pending", None, "小阿姨"))
        for user in (self.admin, self.editor):
            comment = self.member("看 https://example.com", user=user)
            self.assertEqual((comment.status, comment.visitor_name), ("approved", ""))
            self.assertIsNotNone(comment.approved_at)

    def test_review_settings(self):
        services.trust([self.visitor.pk])
        stranger, _ = services.new_visitor()
        for review, trusted, unknown in (("first", "approved", "pending"), ("every", "pending", "pending"), ("none", "approved", "approved")):
            with self.subTest(review):
                self.configure(review=review)
                self.assertEqual(self.say().status, trusted)
                self.assertEqual(self.say(visitor=stranger).status, unknown)
                self.assertEqual(self.say("看 example.com").status, "pending")  # a link always waits

    def test_too_many_links(self):
        self.say("a.com b.com")
        self.refused("text", text="a.com b.com c.com")

    def test_names_of_members_and_of_the_site_are_taken(self):
        SiteSettings.objects.update_or_create(pk=1, defaults={"name": "家族相簿"})
        User.objects.create_user("gone", "gone@example.test", display_name="離開的人", is_active=False)
        for name in ("阿哲", " 阿 哲", "Editor-Login", "ＢＯＳＳ-ｌｏｇｉｎ", "家族相簿", "管理員", "Admin"):
            with self.subTest(name):
                self.refused("name", rules.NAME_REFUSED, name=name)
        self.assertEqual(self.say(name="離開的人").visitor_name, "離開的人")

    def test_blocked_words(self):
        self.configure(blocked_words="貸款\n\n Casino \n")
        self.refused("text", rules.WORD_REFUSED, text="低利貸​款")
        self.refused("text", rules.WORD_REFUSED, text="best ＣＡＳＩＮＯ")
        self.refused("name", rules.NAME_REFUSED, name="casino88")
        self.say("正常的留言")
        self.member("討論貸款")  # members are not filtered

    def test_blocked_visitors_are_refused_without_saying_so(self):
        services.block([self.visitor.pk])
        self.refused("detail", services.REFUSED)

    def test_visitor_tokens_are_kept_as_hashes(self):
        self.assertEqual(services.find_visitor(self.token), self.visitor)
        self.assertNotIn(self.token, Visitor.objects.values_list("token_hash", flat=True))
        for wrong in ("", None, "x", self.visitor.token_hash):
            self.assertIsNone(services.find_visitor(wrong))

    def test_one_author(self):
        for authors in ({}, {"user": self.admin, "visitor": self.visitor}):
            with self.assertRaises(ValueError):
                services.add_comment(self.document.pk, "x", name="x", **authors)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Comment.objects.create(document=self.document, user=self.admin, visitor=self.visitor, text="x")


class AuthorTests(CommentFixture):
    def shown(self, comment):
        return services.shown_author(Comment.objects.get(pk=comment.pk), CommentSettings.current(), "家族相簿")

    def test_usernames_never_show(self):
        mine, theirs = self.member(), self.member(user=self.editor)
        self.assertEqual(self.shown(mine), ("阿哲", "admin"))
        self.assertEqual(self.shown(theirs), ("成員", "member"))
        User.objects.filter(pk=self.admin.pk).update(display_name=" ")
        self.assertEqual(self.shown(mine), ("管理員", "admin"))
        self.assertEqual(self.shown(self.say()), ("小阿姨", ""))

    def test_admins_can_answer_as_the_site(self):
        mine, theirs = self.member(), self.member(user=self.editor)
        self.configure(admin_name="site")
        self.assertEqual(self.shown(mine), ("家族相簿", "admin"))  # earlier comments too
        self.assertEqual(self.shown(theirs), ("成員", "member"))


class ThreadTests(CommentFixture):
    def test_replies_are_one_level_deep(self):
        root = self.member()
        first = self.member("一", reply_to=root.pk)
        second = self.member("二", reply_to=first.pk)
        third = self.member("三", reply_to=second.pk)
        self.assertEqual([(c.parent_id, c.reply_to_id) for c in (root, first, second, third)],
                         [(None, None), (root.pk, None), (root.pk, first.pk), (root.pk, second.pk)])

    def test_only_visible_comments_on_the_same_article_can_be_answered(self):
        waiting, deleted = self.say(), self.member()
        services.delete([deleted.pk])
        other = services.add_comment(self.article("另一篇").pk, "x", user=self.admin)
        for target in (waiting, deleted, other):
            self.refused("reply_to", reply_to=target.pk)

    def test_a_reply_in_a_deleted_thread_can_still_be_answered(self):
        root = self.member()
        reply = self.member(reply_to=root.pk)
        services.delete([root.pk])
        self.assertEqual(self.member(reply_to=reply.pk).parent_id, root.pk)


class ReviewTests(CommentFixture):
    def test_approve_once(self):
        comment = self.say()
        self.assertEqual([c.pk for c in services.approve([comment.pk], self.admin)], [comment.pk])
        comment.refresh_from_db()
        self.assertEqual((comment.status, comment.approved_by), ("approved", self.admin))
        self.assertEqual(services.approve([comment.pk], self.editor), [])  # someone was faster
        self.assertEqual(self.say().status, "pending")  # this one only

    def test_approve_and_trust(self):
        services.approve([self.say().pk], self.admin, trust=True)
        self.assertEqual(self.say().status, "approved")
        services.untrust([self.visitor.pk])
        self.assertEqual(self.say().status, "pending")

    def test_blocking_takes_trust_and_trust_does_not_unblock(self):
        comment = self.say()
        services.trust([self.visitor.pk])
        self.assertEqual(services.block([self.visitor.pk]), 1)
        services.approve([comment.pk], self.admin, trust=True)
        self.visitor.refresh_from_db()
        self.assertIsNone(self.visitor.trusted_at)
        self.assertIsNotNone(self.visitor.blocked_at)
        services.unblock([self.visitor.pk])
        self.assertEqual(self.say().status, "pending")

    def test_visitors_delete_only_their_own(self):
        mine, theirs = self.say(), self.say(visitor=services.new_visitor()[0])
        self.assertEqual([c.pk for c in services.delete([mine.pk, theirs.pk], visitor=self.visitor)], [mine.pk])
        self.assertEqual(services.delete([mine.pk], visitor=self.visitor), [])
        self.assertEqual(services.approve([mine.pk], self.admin), [])  # deleted while waiting


class PurgeTests(CommentFixture):
    later = timedelta(hours=25)

    def test_content_goes_after_a_day(self):
        comment = self.say()
        services.delete([comment.pk])
        self.assertEqual(services.purge(), 0)
        self.assertTrue(Comment.objects.filter(pk=comment.pk).exists())
        self.assertEqual(services.purge(timezone.now() + self.later), 1)
        self.assertFalse(Comment.objects.exists())

    def test_a_first_comment_with_replies_keeps_its_place(self):
        root = services.approve([self.say("秘密").pk], self.admin)[0]
        reply = self.member(reply_to=root.pk)
        services.delete([root.pk])
        moment = timezone.now() + self.later
        self.assertEqual(services.purge(moment), 1)
        root.refresh_from_db()
        self.assertEqual((root.text, root.text_hash, root.visitor_name, root.visitor), ("", "", "", None))
        self.assertEqual(services.purge(moment), 0)
        services.delete([reply.pk])
        self.assertEqual(services.purge(moment), 2)  # nothing left to hold the place for
        self.assertFalse(Comment.objects.exists())

    def test_answers_remember_that_what_they_answered_is_gone(self):
        root = self.member()
        first = self.member(reply_to=root.pk)
        second = self.member(reply_to=first.pk)
        services.delete([first.pk])
        services.purge(timezone.now() + self.later)
        second.refresh_from_db()
        self.assertEqual((second.reply_to, second.reply_to_deleted), (None, True))

    def test_forgets_visitors_nothing_depends_on(self):
        self.say()
        idle, trusted, blocked = (services.new_visitor()[0] for _ in range(3))
        services.trust([trusted.pk])
        services.block([blocked.pk])
        services.purge(timezone.now() + timedelta(days=89))
        self.assertTrue(Visitor.objects.filter(pk=idle.pk).exists())
        services.purge(timezone.now() + timedelta(days=91))
        self.assertEqual(set(Visitor.objects.values_list("pk", flat=True)), {self.visitor.pk, trusted.pk, blocked.pk})

    def test_the_messenger_cleans_up(self):
        from messaging.service import Messenger
        services.delete([self.say().pk])
        Messenger(say=lambda text: None).housekeeping(timezone.now() + self.later)
        self.assertFalse(Comment.objects.exists())
