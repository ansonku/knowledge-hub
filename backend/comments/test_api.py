import json
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import patch

from django.core import signing
from django.core.cache import cache
from django.test import Client, LiveServerTestCase, override_settings
from django.utils import timezone

from documents.models import Document, SiteSettings
from users.models import User

from . import api, guard, rules, services
from .models import BlockedCount, Comment, Visitor
from .tests import CommentFixture, Fixture


class ApiFixture(CommentFixture):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.guest = Client()
        self.address = 0

    def url(self, document=None):
        return f"/api/public/articles/{(document or self.document).pk}/comments/"

    def get(self, client=None, document=None, **query):
        return (client or self.guest).get(self.url(document), query)

    def form_token(self, age=10, document=None):
        with patch("comments.guard.time.time", return_value=time.time() - age):
            return guard.issue_token((document or self.document).pk)

    def send(self, client=None, text="你好", name="小阿姨", address=None, document=None, **more):
        """From a new address each time unless one is given, so only the limit tests meet the limits."""
        self.address += 1
        payload = {"text": text, "name": name, "token": self.form_token(document=document), **more}
        return (client or self.guest).post(
            self.url(document), payload, content_type="application/json",
            headers={"X-Hub-Client-IP": address or f"198.51.100.{self.address}"})

    def blocked(self):
        return dict(BlockedCount.objects.values_list("reason", "count"))


class ReadTests(ApiFixture):
    def test_nothing_while_the_site_has_them_off(self):
        self.say()
        self.configure(enabled=False)
        self.assertEqual(self.get().json(), {"enabled": False})
        self.assertEqual(self.send().status_code, 404)
        self.assertEqual(self.guest.post(f"{self.url()}token/").status_code, 404)

    def test_only_published_documents(self):
        private = self.article("內部", publish=False)
        for response in (self.get(document=private), self.send(document=private), self.guest.post(f"{self.url(private)}token/"),
                         self.get(self.client, document=private)):
            self.assertEqual(response.status_code, 404)

    def test_a_closed_article_keeps_its_comments(self):
        self.member()
        Document.objects.filter(pk=self.document.pk).update(comments_enabled=False)
        data = self.get().json()
        self.assertEqual((data["enabled"], data["open"], data["total"]), (True, False, 1))
        self.assertEqual(self.send().status_code, 400)
        self.assertEqual(self.guest.post(f"{self.url()}token/").status_code, 404)

    def test_answers_say_nothing_private(self):
        services.trust([self.visitor.pk])
        self.say()
        self.member(user=self.editor)
        services.block([self.visitor.pk])
        body = self.get().content.decode()
        for secret in ("login", "example.test", str(self.admin.pk), str(self.editor.pk), self.visitor.token_hash, "trust", "block"):
            self.assertNotIn(secret, body)
        self.assertEqual(set(self.get().json()["threads"][0]),
                         {"id", "deleted", "name", "badge", "color", "created_at", "text", "reply_to", "mine", "pending", "replies"})
        self.assertNotIn(api.COOKIE, self.guest.cookies)  # reading sets no cookie
        self.assertIn("no-store", self.get()["Cache-Control"])

    def test_waiting_comments_show_to_their_writer_and_to_admins(self):
        self.assertTrue(self.send(text="等等我").json()["comment"]["pending"])
        self.assertEqual([row["text"] for row in self.get().json()["threads"]], ["等等我"])
        self.assertEqual(self.get().json()["total"], 0)
        editor = Client()
        editor.force_login(self.editor)
        for client in (Client(), editor):
            data = self.get(client).json()
            self.assertEqual((data["threads"], data["waiting"], data["moderator"]), ([], 0, False))
        data = self.get(self.client).json()
        self.assertEqual((len(data["threads"]), data["waiting"], data["moderator"]), (1, 1, True))
        self.assertFalse(data["threads"][0]["mine"])

    def test_an_admin_held_back_by_two_factor_is_no_moderator(self):
        self.say()
        SiteSettings.objects.update_or_create(pk=1, defaults={"require_admin_mfa": True})
        data = self.get(self.client).json()
        self.assertEqual((data["threads"], data["moderator"]), ([], False))

    def test_threads_newest_first_replies_oldest_first(self):
        first, second = self.member("一"), self.member("二")
        reply = self.member("三", reply_to=first.pk)
        self.member("四", reply_to=reply.pk)
        data = self.get().json()
        self.assertEqual([(row["text"], [r["text"] for r in row["replies"]]) for row in data["threads"]], [("二", []), ("一", ["三", "四"])])
        self.assertEqual([r["reply_to"] for r in data["threads"][1]["replies"]], [None, {"id": str(reply.pk), "name": "阿哲"}])
        self.assertEqual(data["total"], 4)
        services.delete([second.pk])
        self.assertEqual(len(self.get().json()["threads"]), 1)

    def test_deleted_comments(self):
        root = self.member("秘密")
        reply = self.member("一", reply_to=root.pk)
        answer = self.member("二", reply_to=reply.pk)
        services.delete([root.pk, reply.pk])
        for moment in (None, timezone.now() + timedelta(hours=25)):
            if moment:
                services.purge(moment)
            response = self.get()
            self.assertNotIn("秘密", response.content.decode())
            thread = response.json()["threads"][0]
            self.assertEqual((thread["deleted"], "name" in thread, len(thread["replies"])), (True, False, 1))
            self.assertEqual(thread["replies"][0]["reply_to"], {"id": None, "name": None})
        services.delete([answer.pk])
        self.assertEqual(self.get().json()["threads"], [])

    def test_a_deleted_comment_with_only_waiting_replies_is_gone_for_others(self):
        root = self.member()
        self.say(reply_to=root.pk)
        services.delete([root.pk])
        self.assertEqual(self.get().json()["threads"], [])

    def test_pages(self):
        for number in range(api.PAGE_SIZE + 2):
            self.member(str(number))
        first, second = self.get().json(), self.get(page=2).json()
        self.assertEqual((len(first["threads"]), first["more"], len(second["threads"]), second["more"]), (api.PAGE_SIZE, True, 2, False))
        self.assertEqual(self.get(page="x").status_code, 400)

    def test_the_same_number_of_queries_however_many_comments(self):
        def count():
            from django.db import connection
            from django.test.utils import CaptureQueriesContext
            with CaptureQueriesContext(connection) as queries:
                self.get()
            return len(queries)
        root = self.member()
        self.say(reply_to=root.pk)
        services.approve(Comment.objects.values_list("pk", flat=True), self.admin)
        before = count()
        for _ in range(4):
            self.member(reply_to=self.member().pk)
        self.assertEqual(count(), before)


class SendTests(ApiFixture):
    def test_a_visitor_from_first_comment_to_trusted(self):
        self.assertTrue(self.get().json()["review"])
        response = self.send()
        self.assertEqual(response.status_code, 201, response.content)
        cookie = response.cookies[api.COOKIE]
        self.assertTrue(cookie["httponly"])
        self.assertEqual((cookie["samesite"], cookie["path"]), ("Lax", "/api/public/"))
        comment = Comment.objects.get()
        services.approve([comment.pk], self.admin, trust=True)
        self.assertFalse(self.get().json()["review"])
        self.assertFalse(self.send(text="又是我").json()["comment"]["pending"])
        self.assertEqual(comment.visitor, Comment.objects.latest("created_at").visitor)
        self.assertEqual(Visitor.objects.exclude(pk=self.visitor.pk).count(), 1)

    @override_settings(SESSION_COOKIE_SECURE=True)
    def test_the_cookie_is_secure_where_the_site_is(self):
        self.assertTrue(self.send().cookies[api.COOKIE]["secure"])

    def test_members_need_no_name_or_token(self):
        response = self.client.post(self.url(), {"text": "看 example.com"}, content_type="application/json")
        self.assertEqual(response.status_code, 201, response.content)
        row = response.json()["comment"]
        self.assertEqual((row["name"], row["badge"], row["mine"], row["pending"], row["color"]), ("阿哲", "admin", True, False, 0))
        self.assertNotIn(api.COOKIE, response.cookies)
        self.assertEqual(self.get(self.client).json()["me"], {"name": "阿哲", "badge": "admin"})

    def test_signed_in_requests_need_the_csrf_token(self):
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.admin)
        self.assertEqual(strict.post(self.url(), {"text": "x"}, content_type="application/json").status_code, 403)

    def test_other_sites_cannot_send(self):
        response = self.guest.post(self.url(), {"text": "x"}, content_type="application/json", headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.guest.post(self.url(), {"text": "x"}).status_code, 415)  # forms other sites could post

    def test_replies(self):
        root = self.member()
        response = self.send(reply_to=str(root.pk))
        self.assertEqual(response.json()["parent"], str(root.pk))
        waiting = response.json()["comment"]["id"]
        self.assertEqual(self.send(text="再", reply_to=waiting).status_code, 400)

    def test_nonsense_is_an_answer_not_a_crash(self):
        for payload in ("[]", "null", '{"text": null}', '{"text": {"a": 1}}', "{", '{"text": "x", "reply_to": "y"}'):
            with self.subTest(payload):
                self.assertEqual(self.guest.post(self.url(), payload, content_type="application/json").status_code, 400)
        for field in ("text", "name", "token"):
            body = {"text": "好", "name": "小", "token": self.form_token(), field: "\ud800"}
            response = self.guest.post(self.url(), json.dumps(body), content_type="application/json")
            self.assertEqual(response.status_code, 400, field)

    def test_taking_back_ones_own(self):
        mine = self.send().json()["comment"]["id"]
        theirs = self.say(name="別人")
        url = "/api/public/comments/{}/".format
        self.assertEqual(Client().delete(url(mine)).status_code, 404)
        self.assertEqual(self.guest.delete(url(theirs.pk)).status_code, 404)
        self.configure(enabled=False)  # still possible
        self.assertEqual(self.guest.delete(url(mine)).status_code, 204)
        self.assertEqual(self.guest.delete(url(mine)).status_code, 404)
        own = Comment.objects.create(document=self.document, user=self.editor, text="x", status="approved")
        self.assertEqual(self.client.delete(url(own.pk)).status_code, 404)  # admins delete others' elsewhere
        self.client.force_login(self.editor)
        self.assertEqual(self.client.delete(url(own.pk)).status_code, 204)


class GuardTests(ApiFixture):
    def refuse(self, response, status, reason=None, text=None):
        self.assertEqual(response.status_code, status, response.content)
        if reason:
            self.assertEqual(self.blocked().get(reason), 1, self.blocked())
        else:
            self.assertEqual(self.blocked(), {})
        if text:
            self.assertIn(text, str(response.json()))
        self.assertFalse(Comment.objects.exists())

    def test_the_hidden_field(self):
        self.refuse(self.send(subject="Hi"), 400, "hidden_field", services.REFUSED)

    def test_a_token_is_needed(self):
        self.refuse(self.send(token=""), 400, "token")

    def test_a_token_is_for_one_article(self):
        self.refuse(self.send(token=self.form_token(document=self.article("另一篇"))), 400, "token")

    def test_a_forged_token(self):
        self.refuse(self.send(token=signing.dumps({"d": str(self.document.pk), "n": "x", "t": 0}, salt="other")), 400, "token")

    def test_faster_than_a_person(self):
        self.refuse(self.send(token=self.form_token(age=1)), 400, "too_fast")

    def test_an_old_token_is_not_spam(self):
        response = self.send(token=self.form_token(age=7300))
        self.refuse(response, 400, None, "token_expired")

    def test_a_token_works_once_and_a_mistake_does_not_use_it(self):
        token = self.form_token()
        self.refuse(self.send(token=token, name="阿哲"), 400, None, rules.NAME_REFUSED)
        self.assertEqual(self.send(token=token).status_code, 201)
        self.assertEqual(self.send(token=token, text="再來").status_code, 400)
        self.assertEqual(self.blocked(), {"token": 1})

    def test_a_refused_comment_leaves_no_visitor(self):
        before = Visitor.objects.count()
        self.refuse(self.send(text="a.com b.com c.com"), 400, "links")
        self.assertEqual(Visitor.objects.count(), before)

    def test_blocked_words_and_visitors(self):
        self.configure(blocked_words="貸款")
        self.refuse(self.send(text="貸款"), 400, "words")
        self.send()
        services.block([Comment.objects.get().visitor_id])
        response = self.send(text="又來了")
        self.assertEqual((response.status_code, response.json()), (400, {"detail": services.REFUSED}))
        self.assertEqual(self.blocked(), {"words": 1, "blocked": 1})

    def test_three_in_ten_minutes_per_address(self):
        here = {"address": "203.0.113.7"}
        for number in range(3):
            self.assertEqual(self.send(text=f"第 {number} 則", **here).status_code, 201)
        self.assertEqual(self.send(Client(), text="換瀏覽器", **here).status_code, 429)
        self.assertEqual(self.send(text="換地址").status_code, 201)
        with patch("comments.guard.time.time", return_value=time.time() + 601):
            response = self.guest.post(self.url(), {"text": "十分鐘後", "name": "小阿姨", "token": self.form_token()},
                                       content_type="application/json", headers={"X-Hub-Client-IP": "203.0.113.7"})
        self.assertEqual(response.status_code, 201, response.content)

    def test_per_day(self):
        self.configure(per_10_minutes=100, per_day=2)
        codes = [self.send(text=f"第 {number} 則", address="203.0.113.7").status_code for number in range(3)]
        self.assertEqual(codes, [201, 201, 429])

    def test_ipv6_counts_by_network(self):
        self.configure(per_10_minutes=1)
        codes = [self.send(text=address, address=address).status_code
                 for address in ("2001:db8:1:2::1", "2001:db8:1:2:ffff::9", "2001:db8:1:3::1")]
        self.assertEqual(codes, [201, 429, 201])

    def test_mistakes_run_out_too(self):
        codes = [self.send(name="阿哲", address="203.0.113.7").status_code for _ in range(guard.ATTEMPTS + 1)]
        self.assertEqual((codes[-2], codes[-1]), (400, 429))

    def test_addresses_are_not_kept(self):
        from django.db import connection
        self.send(address="203.0.113.7")
        with connection.cursor() as cursor:
            cursor.execute("SELECT cache_key, value FROM hub_security_cache")
            self.assertNotIn("203.0.113.7", str(cursor.fetchall()))
        self.assertNotIn("203.0.113.7", str(list(Comment.objects.values()) + list(Visitor.objects.values())))

    def test_full(self):
        self.configure(pending_limit=1)
        self.say()
        response = self.send()
        self.assertEqual((response.status_code, response.json()["detail"]), (409, guard.FULL))
        self.assertEqual(self.client.post(self.url(), {"text": "成員"}, content_type="application/json").status_code, 201)

    def test_copies(self):
        long = "這是一則很長很長而且一字不差的廣告留言請大家告訴大家"
        self.assertEqual(self.send(text=long).status_code, 201)
        self.assertEqual(self.send(Client(), text=f" {long}\x07").status_code, 400)
        self.assertEqual(self.send(text="好漂亮").status_code, 201)
        self.assertEqual(self.send(text="好漂亮").status_code, 400)
        self.assertEqual(self.send(Client(), text="好漂亮").status_code, 201)  # two people may say the same short thing
        self.assertEqual(self.blocked(), {"duplicate": 2})
        services.delete(Comment.objects.filter(text="好漂亮").values_list("pk", flat=True))
        self.assertEqual(self.send(text="好漂亮").status_code, 201)  # took it back, says it again
        services.delete(Comment.objects.filter(text=long).values_list("pk", flat=True), self.admin)
        self.assertEqual(self.send(Client(), text=long).status_code, 400)  # an admin removed it

    def test_members_have_a_limit_of_their_own(self):
        codes = [self.client.post(self.url(), {"text": str(number)}, content_type="application/json").status_code
                 for number in range(guard.MEMBER_PER_MINUTE + 1)]
        self.assertEqual((codes[0], codes[-2], codes[-1]), (201, 201, 429))

    def test_counts_are_kept_for_a_month(self):
        self.send(subject="x")
        services.purge(timezone.now() + timedelta(days=29))
        self.assertEqual(self.blocked(), {"hidden_field": 1})
        services.purge(timezone.now() + timedelta(days=31))
        self.assertEqual(self.blocked(), {})

    def test_site_name_is_taken(self):
        SiteSettings.objects.update_or_create(pk=1, defaults={"name": "家族相簿"})
        User.objects.filter(pk=self.admin.pk).update(display_name="")
        for name in ("家族相簿", "boss-login"):
            self.assertEqual(self.send(name=name).json(), {"name": rules.NAME_REFUSED})


# The live test server serves static files itself and stops without these.
@override_settings(STATIC_URL="/static/", MEDIA_URL="/media/")
class SameMomentTests(Fixture, LiveServerTestCase):
    """Over real connections: what is sent at the same moment meets the limits one by one."""

    def setUp(self):
        super().setUp()
        cache.clear()

    def test_the_limit_holds(self):
        def send(number):
            request = urllib.request.Request(
                f"{self.live_server_url}/api/public/articles/{self.document.pk}/comments/",
                json.dumps({"text": f"第 {number} 則", "name": "小阿姨", "token": tokens[number]}).encode(),
                {"Content-Type": "application/json", "X-Hub-Client-IP": "203.0.113.7"})
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    return response.status
            except urllib.error.HTTPError as error:
                return error.code

        with patch("comments.guard.time.time", return_value=time.time() - 10):
            tokens = [guard.issue_token(self.document.pk) for _ in range(8)]
        with ThreadPoolExecutor(8) as pool:
            codes = sorted(pool.map(send, range(8)))
        self.assertEqual(codes, [201] * 3 + [429] * 5)
        self.assertEqual(Comment.objects.count(), 3)
