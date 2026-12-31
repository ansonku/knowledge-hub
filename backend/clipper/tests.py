"""The web clipper: signing in, what its token opens (nothing else), and turning what it sends into a document."""
import base64
import hashlib
import io
import json
import re
import secrets
import shutil
from datetime import timedelta
from importlib import import_module
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

from allauth.idp.oidc.models import Client as OAuthClient
from allauth.idp.oidc.models import Token
from django.apps import apps
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import get_resolver
from django.utils import timezone

from backups.fingerprint import fingerprint
from documents import images, storage
from documents.models import ArticlePublication, Category, Document, DocumentImage, SiteSettings, Tag, Version
from documents.test_images import ImageFixture, picture
from linkbooks.models import LinkConnection, LinkSettings
from linkbooks.tests import routes
from users.models import AuditLog, User

from . import services
from .models import ClipConnection, ClipDraft, ClipDraftImage, ClippedArticle, ClipSettings

JSON = {"content_type": "application/json"}
CALLBACK = "https://mbnlgpdmielkeelgephcgpcipgjkhaeb.chromiumapp.org/"
AUTHORIZE, LINK_AUTHORIZE, TOKEN = "/identity/clip/authorize", "/identity/o/authorize", "/identity/o/api/token"
PASSWORD = "Connect-Me-2026"
URL = "https://blog.example.com/lamp?p=1"


class ClipFixture(ImageFixture):
    def setUp(self):
        super().setUp()
        cache.clear()
        import_module("clipper.migrations.0002_chrome").add(apps, None)  # gone after a test that empties tables
        self.switch(True)
        self.owner = User.objects.get(pk=self.admin_client.session["_auth_user_id"])
        self.owner.set_password(PASSWORD)
        self.owner.save()
        self.admin_client.force_login(self.owner)
        self.admin_client.defaults["HTTP_X_HUB_CLIENT_IP"] = "192.0.2.1"

    def switch(self, on):
        ClipSettings.objects.update_or_create(pk=1, defaults={"enabled": on})

    # ---- signing in
    def asked(self, **changes):
        self.verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest()).rstrip(b"=").decode()
        values = {"response_type": "code", "client_id": "chrome-clipper", "redirect_uri": CALLBACK, "scope": "clip", "state": "s1",
                  "code_challenge": challenge, "code_challenge_method": "S256", **changes}
        return f"{AUTHORIZE}?{urlencode({key: value for key, value in values.items() if value is not None})}"

    def consent(self, **fields):
        address = self.asked()
        page = self.admin_client.get(address)
        self.assertEqual(page.status_code, 200, page.content.decode())
        form = page.context["form"]
        return self.admin_client.post(address, {
            "request": form.get_initial_for_field(form.fields["request"], "request"), "scopes": "clip", "connection": "", "name": "筆電", "days": 90,
            "password": PASSWORD, "action": "grant", **fields})

    def exchange(self, response):
        self.assertEqual(response.status_code, 302, response.content.decode())
        self.assertTrue(response["Location"].startswith(CALLBACK + "?"), response["Location"])
        code = parse_qs(urlsplit(response["Location"]).query)["code"][0]
        return Client().post(TOKEN, {"grant_type": "authorization_code", "client_id": "chrome-clipper", "code": code, "redirect_uri": CALLBACK,
                                     "code_verifier": self.verifier})

    def sign_in(self, **fields):
        response = self.exchange(self.consent(**fields))
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def refresh(self, tokens):
        return Client().post(TOKEN, {"grant_type": "refresh_token", "client_id": "chrome-clipper", "refresh_token": tokens["refresh_token"]})

    # ---- calling
    def call(self, tokens, method, path, data=None, **more):
        more = more or JSON
        return getattr(Client(), method)(f"/api/clipper/{path}", data, headers={"Authorization": f"Bearer {tokens['access_token']}"}, **more)

    def draft(self, tokens):
        response = self.call(tokens, "post", "drafts/", {})
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()["id"]

    def send_image(self, tokens, draft, data=None):
        return Client().post(f"/api/clipper/drafts/{draft}/images/", {"file": SimpleUploadedFile("x", data or picture())},
                             headers={"Authorization": f"Bearer {tokens['access_token']}"})

    def finish(self, tokens, draft, **changes):
        with self.captureOnCommitCallbacks(execute=True):
            return self.call(tokens, "post", f"drafts/{draft}/finish/", {"url": URL, "title": "燈塔的一天", "markdown": "## 清晨\n\n燈亮了。", **changes})

    def clip(self, tokens, **changes):
        response = self.finish(tokens, self.draft(tokens), **changes)
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()["id"]

    def assertOut(self, tokens):
        response = self.call(tokens, "get", "options/")
        self.assertEqual((response.status_code, response["WWW-Authenticate"]), (401, 'Bearer scope="clip"'))
        self.assertEqual(self.refresh(tokens).json(), {"error": "invalid_grant"})


class SignInTests(ClipFixture, TestCase):
    def test_signing_in(self):
        tokens = self.sign_in(days=30)
        self.assertEqual(tokens["scope"], "clip")
        row = ClipConnection.objects.get()
        self.assertAlmostEqual(row.expires_at, timezone.now() + timedelta(days=30), delta=timedelta(minutes=1))
        options = self.call(tokens, "get", "options/").json()
        self.assertEqual((options["connection"]["name"], options["site_name"]), ("筆電", "Knowledge Hub"))
        SiteSettings.objects.update_or_create(pk=1, defaults={"name": "研發知識庫"})
        self.assertEqual(self.call(tokens, "get", "options/").json()["site_name"], "研發知識庫")
        self.assertEqual(self.call(self.refresh(tokens).json(), "get", "options/").status_code, 200)
        self.assertEqual(AuditLog.objects.get(action="clip_connection_added").metadata, {"clip_connection": "筆電"})

    def test_the_client_is_the_extension(self):
        """The address of the sign-in comes from the key that gives the extension its id."""
        manifest = Path(__file__).resolve().parents[2] / "extension" / "manifest.json"
        if not manifest.exists():
            self.skipTest("the image holds only the backend")
        digest = hashlib.sha256(base64.b64decode(json.loads(manifest.read_text())["key"])).hexdigest()[:32]
        extension = "".join(chr(ord("a") + int(letter, 16)) for letter in digest)
        self.assertEqual(OAuthClient.objects.get(pk="chrome-clipper").get_redirect_uris(), [f"https://{extension}.chromiumapp.org/"])

    def test_what_is_refused(self):
        for changes in ({"redirect_uri": "https://evil.chromiumapp.org/"}, {"redirect_uri": CALLBACK + "x"}, {"redirect_uri": None},
                        {"client_id": "claude-code"}, {"client_id": None}, {"prompt": "none"}):
            response = self.admin_client.get(self.asked(**changes))
            self.assertNotEqual(response.status_code, 302, changes)
            self.assertNotIn('name="request"', response.content.decode(), changes)
        for changes in ({"code_challenge": None}, {"scope": "connect"}, {"scope": "openid"}):
            response = self.admin_client.get(self.asked(**changes))
            self.assertIn("error=", response["Location"], changes)
        self.assertIn("密碼不正確", self.consent(password="wrong").content.decode())
        self.assertIn("請輸入連線名稱", self.consent(name=" ").content.decode())
        self.assertEqual((ClipConnection.objects.count(), Token.objects.count()), (0, 0))

    def test_who_may_allow(self):
        self.assertIn("/accounts/login/", Client().get(self.asked())["Location"])
        for client in (self.client, self.as_user(self.viewer)):
            self.assertEqual(client.get(self.asked()).status_code, 404)
        self.switch(False)
        self.assertEqual(self.admin_client.get(self.asked()).status_code, 403)
        self.switch(True)
        SiteSettings.objects.update_or_create(pk=1, defaults={"require_admin_mfa": True})
        self.assertEqual(self.admin_client.get(self.asked()).status_code, 403)

    def test_the_form_of_one_page_does_not_work_on_the_other(self):
        page = self.admin_client.get(self.asked())
        request = page.context["form"].get_initial_for_field(page.context["form"].fields["request"], "request")
        LinkSettings.objects.update_or_create(pk=1, defaults={"enabled": True})
        book = self.admin_client.post("/api/linkbooks/", {"title": "規格"}, **JSON).json()["id"]
        response = self.admin_client.post(LINK_AUTHORIZE, {"request": request, "scopes": "clip", "connection": "", "name": "x", "books": [book],
                                                          "default_book": book, "days": 90, "password": PASSWORD, "action": "grant"})
        self.assertEqual(response.status_code, 404)
        self.assertEqual((LinkConnection.objects.count(), Token.objects.count()), (0, 0))

    def test_signing_in_again_keeps_the_connection(self):
        tokens = self.sign_in()
        self.clip(tokens)
        row = ClipConnection.objects.get()
        again = self.sign_in(connection=str(row.pk), name="")
        self.assertOut(tokens)
        self.assertEqual(self.call(again, "get", "options/").status_code, 200)
        listed = self.admin_client.get("/api/clipper/connections/").json()["connections"]
        self.assertEqual([(one["name"], one["state"], one["articles"]) for one in listed], [("筆電", "active", 1)])
        self.assertIn("已經有同名的連線", self.consent().content.decode())

    def test_ten_at_most(self):
        for number in range(10):
            ClipConnection.objects.create(user=self.owner, client="chrome-clipper", name=f"第 {number}", expires_at=timezone.now())
        self.assertIn("已經有 10 個連線", self.consent().content.decode())
        self.sign_in(connection=str(ClipConnection.objects.get(name="第 3").pk))
        self.assertEqual(ClipConnection.objects.count(), 10)


class TokenTests(ClipFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.tokens = self.sign_in()

    def test_the_token_opens_nothing_else(self):
        bearer = {"Authorization": f"Bearer {self.tokens['access_token']}"}
        opened = set()
        for path in routes(get_resolver().url_patterns):
            address = "/" + re.sub(r"<(\w+:)?\w+>", lambda found: {"uuid:": "00000000-0000-0000-0000-000000000000", "int:": "1"}.get(found[1], "x"), path)
            if not address.startswith("/api/") or address in ("/api/health", "/api/maintenance"):
                continue
            for method in ("get", "post", "put", "patch", "delete"):
                cache.clear()
                with_token = getattr(Client(raise_request_exception=False), method)(address, headers=bearer)
                without = getattr(Client(raise_request_exception=False), method)(address)
                if with_token.status_code != without.status_code:
                    opened.add(address)
        self.assertTrue(opened)
        self.assertEqual({address for address in opened if not re.match(r"/api/clipper/(options|check|drafts)/", address)}, set())

    def test_the_two_kinds_of_token_stay_apart(self):
        response = Client().post("/api/connect/mcp", {"jsonrpc": "2.0", "id": 1, "method": "ping"},
                                 headers={"Authorization": f"Bearer {self.tokens['access_token']}"}, **JSON)
        self.assertEqual(response.status_code, 401)
        token = Token.objects.get(type=Token.Type.ACCESS_TOKEN)
        token.set_scopes(["connect"])
        token.save()
        self.assertEqual(self.call(self.tokens, "get", "options/").status_code, 401)

    def test_a_browsers_sign_in_does_not_count(self):
        self.assertEqual(self.admin_client.get("/api/clipper/options/").status_code, 401)
        self.assertEqual(self.admin_client.post("/api/clipper/drafts/", {}, **JSON).status_code, 401)

    def test_what_ends_it(self):
        ClipConnection.objects.update(expires_at=timezone.now())
        self.assertOut(self.tokens)

    def test_stopping_and_deleting(self):
        row = ClipConnection.objects.get()
        document = self.clip(self.tokens)
        answer = self.admin_client.post(f"/api/clipper/connections/{row.pk}/stop/").json()
        self.assertEqual(answer["connections"][0]["state"], "signed_out")
        self.assertOut(self.tokens)
        self.assertEqual(self.as_user(self.viewer).get("/api/clipper/connections/").status_code, 404)
        self.assertEqual(self.admin_client.delete(f"/api/clipper/connections/{row.pk}/").json()["connections"], [])
        self.assertIsNone(ClippedArticle.objects.get(document=document).connection)

    def test_another_admins_connection_is_not_there(self):
        other = User.objects.create_user("second", "second@example.test", role=User.Role.ADMIN)
        row = ClipConnection.objects.get()
        client = self.as_user(other)
        self.assertEqual(client.get("/api/clipper/connections/").json()["connections"], [])
        self.assertEqual(client.delete(f"/api/clipper/connections/{row.pk}/").status_code, 404)
        self.assertEqual(client.post(f"/api/clipper/connections/{row.pk}/stop/").status_code, 404)

    def test_no_longer_an_admin(self):
        for change in ({"role": User.Role.EDITOR}, {"is_active": False}):
            User.objects.filter(pk=self.owner.pk).update(role=User.Role.ADMIN, is_active=True)
            tokens = self.sign_in(connection=str(ClipConnection.objects.get().pk))
            self.owner.refresh_from_db()
            for name, value in change.items():
                setattr(self.owner, name, value)
            self.owner.save()
            self.assertOut(tokens)

    def test_switched_off_or_two_factor_missing(self):
        self.switch(False)
        self.assertEqual(self.call(self.tokens, "get", "options/").status_code, 403)
        self.assertEqual(self.admin_client.get("/api/clipper/connections/").status_code, 404)
        self.switch(True)
        SiteSettings.objects.update_or_create(pk=1, defaults={"require_admin_mfa": True})
        self.assertEqual(self.call(self.tokens, "post", "drafts/", {}).status_code, 403)
        SiteSettings.objects.update(require_admin_mfa=False)
        self.assertEqual(self.call(self.tokens, "get", "options/").status_code, 200)

    def test_too_many_calls(self):
        with patch("clipper.api.PER_HOUR", {"read": 2, "image": 2, "save": 2}):
            answers = [self.call(self.tokens, "get", "options/").status_code for _ in range(3)]
        self.assertEqual(answers, [200, 200, 429])


class ClippingTests(ClipFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.tokens = self.sign_in()

    def body(self, document):
        version = Version.objects.get(document=document)
        with storage.open_version(version, version.document_id) as stream:
            return stream.read().decode()

    def folders(self):
        return [path.name for path in (storage.root() / "staging").glob("clip-*")]

    def test_an_article_with_pictures(self):
        guides, arm = Category.objects.create(name="技術文章"), Tag.objects.create(name="Arm")
        self.assertEqual([row["name"] for row in self.call(self.tokens, "get", "options/").json()["categories"]], ["技術文章"])
        draft = self.draft(self.tokens)
        first, same, unused = (self.send_image(self.tokens, draft, data).json()["id"] for data in (picture(), picture(), picture(color=(1, 2, 3))))
        self.assertEqual(self.folders(), [f"clip-{draft}"])
        markdown = f"## 清晨\n\n![燈](clip-image:{first})\n\n![又一次](clip-image:{same})\n"
        response = self.finish(self.tokens, draft, markdown=markdown, category=str(guides.pk), tags=[str(arm.pk)], author=" 海邊的人 ",
                               published_on="2022-07-05", title=" 燈塔的\n一天 ")
        self.assertEqual(response.status_code, 201, response.content)
        document = Document.objects.get(pk=response.json()["id"])
        image = DocumentImage.objects.get(document=document)  # one file for the same picture, none for the unused one
        self.assertEqual(self.body(document), f"# 燈塔的 一天\n\n## 清晨\n\n![燈](/api/images/{image.pk}/)\n\n![又一次](/api/images/{image.pk}/)\n")
        self.assertEqual((document.category, list(document.tags.all()), document.created_by, document.presentation), (guides, [arm], self.owner, "article"))
        self.assertTrue(image.references.exists())
        shown = self.as_user(self.viewer).get(f"/api/images/{image.pk}/")
        self.assertEqual((shown.status_code, shown["Content-Type"]), (200, "image/png"))
        self.assertEqual((self.folders(), ClipDraftImage.objects.count()), ([], 0))
        source = self.as_user(self.viewer).get(f"/api/documents/{document.pk}/").json()["clipped"]
        self.assertEqual((source["url"], source["site"], source["author"], source["published_on"]), (URL, "blog.example.com", "海邊的人", "2022-07-05"))
        listed = self.as_user(self.viewer).get("/api/documents/", {"q": "清晨"}).json()["results"]
        self.assertEqual([row["id"] for row in listed], [str(document.pk)])

    def test_asking_twice_makes_one(self):
        draft = self.draft(self.tokens)
        first, again = self.finish(self.tokens, draft), self.finish(self.tokens, draft)
        self.assertEqual((first.status_code, again.status_code), (201, 200))
        self.assertEqual(first.json(), again.json())
        self.assertEqual(Document.objects.filter(title="燈塔的一天").count(), 1)
        self.assertEqual(self.call(self.tokens, "delete", f"drafts/{draft}/").status_code, 400)
        self.assertEqual(self.send_image(self.tokens, draft).status_code, 400)

    def test_clipped_before(self):
        ask = lambda url=URL: self.call(self.tokens, "post", "check/", {"url": url}).json()["clipped"]  # noqa: E731
        self.assertIsNone(ask())
        document = self.clip(self.tokens)
        self.assertEqual((ask()["id"], ask("http://blog.example.com/lamp/?p=1#top")["title"]), (document, "燈塔的一天"))
        self.assertIsNone(ask("https://blog.example.com/lamp?p=2"))
        draft = self.draft(self.tokens)
        refused = self.finish(self.tokens, draft)
        self.assertEqual((refused.status_code, refused.json()["clipped"]["id"]), (409, document))
        self.assertEqual(self.finish(self.tokens, draft, again=True).status_code, 201)
        Document.objects.update(is_trashed=True)
        self.assertIsNone(ask())

    def test_it_cannot_be_published(self):
        document = self.clip(self.tokens)
        for on in (True, False):
            self.switch(on)
            version = Version.objects.get(document=document)
            response = self.admin_client.post(f"/api/documents/{document}/publication/", {"version": str(version.pk), "title": "燈塔的一天"}, **JSON)
            self.assertEqual(response.status_code, 400)
            self.assertIn("收藏的文章不能公開", response.json()["detail"])
        self.assertFalse(ArticlePublication.objects.exists())
        self.assertIsNone(self.admin_client.get(f"/api/documents/{self.doc}/").json()["clipped"])

    def test_what_is_refused(self):
        draft = self.draft(self.tokens)
        for changes in ({"url": "javascript:alert(1)"}, {"url": "https://user:pw@example.com/"}, {"title": " \n "}, {"title": "x" * 241}, {"markdown": ""},
                        {"markdown": "![x](clip-image:00000000-0000-0000-0000-000000000000)"}, {"category": "00000000-0000-0000-0000-000000000000"},
                        {"published_on": "yesterday"}):
            self.assertEqual(self.finish(self.tokens, draft, **changes).status_code, 400, changes)
        self.assertFalse(Document.objects.filter(title="燈塔的一天").exists())
        for data in (b"<svg xmlns='http://www.w3.org/2000/svg'/>", b"<html>", b"\x89PNG\r\n\x1a\nbroken"):
            self.assertEqual(self.send_image(self.tokens, draft, data).status_code, 400)
        self.assertEqual(ClipDraftImage.objects.count(), 0)
        with patch("clipper.services.limits.max_bytes", return_value=20):
            self.assertEqual(self.finish(self.tokens, draft).status_code, 400)
        self.assertEqual(self.finish(self.tokens, draft).status_code, 201)

    def test_a_failure_leaves_nothing_behind(self):
        draft = self.draft(self.tokens)
        image = self.send_image(self.tokens, draft).json()["id"]
        before = {str(path) for path in storage.root().rglob("*")}
        with patch("clipper.services.ClippedArticle.objects.create", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.finish(self.tokens, draft, markdown=f"![](clip-image:{image})")
        after = {str(path) for path in storage.root().rglob("*")}
        self.assertEqual({path for path in after - before if Path(path).name not in ("images", "versions", "staging")}, set())
        self.assertFalse(Document.objects.filter(title="燈塔的一天").exists())
        self.assertEqual(self.finish(self.tokens, draft, markdown=f"![](clip-image:{image})").status_code, 201)

    def test_files_gone_after_a_restore(self):
        draft = self.draft(self.tokens)
        image = self.send_image(self.tokens, draft).json()["id"]
        shutil.rmtree(services.folder(draft))
        response = self.finish(self.tokens, draft, markdown=f"![](clip-image:{image})")
        self.assertIn("請重新收藏一次", response.json()["detail"])

    def test_another_connections_draft_is_not_there(self):
        draft = self.draft(self.tokens)
        other = self.sign_in(name="桌機")
        self.assertEqual(self.finish(other, draft).status_code, 404)
        self.assertEqual(self.send_image(other, draft).status_code, 404)
        self.assertEqual(self.call(other, "delete", f"drafts/{draft}/").status_code, 404)

    def test_cancelling_and_the_daily_cleaning(self):
        for clean in (lambda draft: self.call(self.tokens, "delete", f"drafts/{draft}/"),
                      lambda draft: (ClipDraft.objects.update(created_at=timezone.now() - timedelta(hours=25)), images.collect_unused_images())):
            draft = self.draft(self.tokens)
            self.send_image(self.tokens, draft)
            self.assertEqual(self.folders(), [f"clip-{draft}"])
            with self.captureOnCommitCallbacks(execute=True):
                clean(draft)
            self.assertEqual((ClipDraft.objects.count(), self.folders()), (0, []))

    def test_limits(self):
        draft = self.draft(self.tokens)
        with patch("clipper.services.MAX_IMAGES", 1):
            self.assertEqual([self.send_image(self.tokens, draft).status_code for _ in range(2)], [201, 400])
        with patch("clipper.services.MAX_DRAFTS", 1):
            self.assertEqual(self.call(self.tokens, "post", "drafts/", {}).status_code, 400)

    def test_animated_pictures_stay_animated(self):
        from PIL import Image
        from documents.test_images import animated_gif
        draft = self.draft(self.tokens)
        image = self.send_image(self.tokens, draft, animated_gif()).json()["id"]
        self.finish(self.tokens, draft, markdown=f"![](clip-image:{image})")
        stored = DocumentImage.objects.get()
        self.assertEqual(Image.open(io.BytesIO((storage.root() / stored.path).read_bytes())).n_frames, 3)

    def test_drafts_and_use_do_not_ask_for_a_backup(self):
        before = fingerprint()
        self.draft(self.tokens)
        ClipConnection.objects.update(last_used_at=timezone.now())
        self.assertEqual(fingerprint(), before)
        self.clip(self.tokens)
        self.assertNotEqual(fingerprint(), before)


class SwitchTests(ClipFixture, TestCase):
    def test_the_switch(self):
        ClipSettings.objects.all().delete()
        self.assertEqual(self.admin_client.get("/api/admin/clipper/").json(), {"enabled": False})
        self.assertEqual(self.as_user(self.viewer).put("/api/admin/clipper/", {"enabled": True}, **JSON).status_code, 403)
        self.assertEqual(self.admin_client.put("/api/admin/clipper/", {"enabled": True}, **JSON).json(), {"enabled": True})
        self.assertEqual(AuditLog.objects.get(action="clipper_settings_updated").metadata, {"clipper": {"from": False, "to": True}})
