"""AI tools connected to link books: signing in, what the token opens (nothing else), and the rules for registering."""
import base64
import gzip
import hashlib
import json
import secrets
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from importlib import import_module
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

from allauth.idp.oidc.models import Client as OAuthClient
from allauth.idp.oidc.models import Token
from django.apps import apps
from django.core.cache import cache
from django.db import connection as database
from django.db import connections as databases
from django.test import Client, TestCase, TransactionTestCase
from django.urls import get_resolver
from django.utils import timezone

from backups import storage
from backups.fingerprint import fingerprint
from documents.models import Document, SiteSettings
from users.models import AuditLog, User

from . import connections, mcp, registering
from .models import LinkConnection, LinkGroup, LinkItem, LinkSettings
from .tests import JSON, BookFixture, routes

CALLBACK = "http://localhost:47123/callback"
MCP = "/api/connect/mcp"
RESOURCE = f"http://testserver{MCP}"
AUTHORIZE, TOKEN, REVOKE = "/identity/o/authorize", "/identity/o/api/token", "/identity/o/api/revoke"
PASSWORD = "Connect-Me-2026"
URL = "https://claude.ai/artifact/JJZwu85foKMkyggSd5FtSe"


class ConnectFixture(BookFixture):
    def setUp(self):
        super().setUp()
        cache.clear()
        import_module("linkbooks.migrations.0003_claude_code").add(apps, None)  # gone after a test that empties tables
        self.owner = User.objects.get(pk=self.admin_client.session["_auth_user_id"])
        self.owner.set_password(PASSWORD)
        self.owner.save()
        self.admin_client.force_login(self.owner)
        self.admin_client.defaults["HTTP_X_HUB_CLIENT_IP"] = "192.0.2.1"  # as nginx sends it
        self.second = self.new_book("工具連結")

    # ---- signing in
    def asked(self, **changes):
        self.verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest()).rstrip(b"=").decode()
        values = {"response_type": "code", "client_id": "claude-code", "redirect_uri": CALLBACK, "scope": "connect", "state": "s1",
                  "code_challenge": challenge, "code_challenge_method": "S256", "resource": RESOURCE, **changes}
        return f"{AUTHORIZE}?{urlencode({key: value for key, value in values.items() if value is not None})}"

    def consent(self, client=None, action="grant", asked=None, **fields):
        client, address = client or self.admin_client, self.asked(**(asked or {}))
        page = client.get(address)
        self.assertEqual(page.status_code, 200, page.content.decode())
        values = {"request": page.context["form"].get_initial_for_field(page.context["form"].fields["request"], "request"), "scopes": "connect",
                  "connection": "", "name": "筆電", "books": [self.book], "default_book": self.book, "days": 90, "password": PASSWORD,
                  "action": action, **fields}
        return client.post(address, values)

    def code_of(self, response):
        self.assertEqual(response.status_code, 302, response.content.decode())
        self.assertTrue(response["Location"].startswith(CALLBACK), response["Location"])
        return parse_qs(urlsplit(response["Location"]).query)["code"][0]

    def exchange(self, code, **changes):
        return Client().post(TOKEN, {"grant_type": "authorization_code", "client_id": "claude-code", "code": code, "redirect_uri": CALLBACK,
                                     "code_verifier": self.verifier, "resource": RESOURCE, **changes})

    def refresh(self, tokens, **changes):
        return Client().post(TOKEN, {"grant_type": "refresh_token", "client_id": "claude-code", "refresh_token": tokens["refresh_token"], **changes})

    def sign_in(self, **fields):
        response = self.exchange(self.code_of(self.consent(**fields)))
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def connect(self, name="筆電", **fields):
        tokens = self.sign_in(name=name, **fields)
        return tokens, LinkConnection.objects.get(user=self.owner, client="claude-code", name=name)

    # ---- calling
    def send_message(self, tokens, message, client=None, **more):
        headers = {"Authorization": f"Bearer {tokens['access_token']}"} if tokens else {}
        return (client or Client()).post(MCP, message, headers=headers, **JSON, **more)

    def rpc(self, tokens, method, params=None):
        return self.send_message(tokens, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})

    def tool(self, tokens, name, wrong=False, **arguments):
        response = self.rpc(tokens, "tools/call", {"name": name, "arguments": arguments})
        self.assertEqual(response.status_code, 200, response.content)
        result = response.json()["result"]
        self.assertEqual(result["isError"], wrong, result)
        return result["content"][0]["text"]

    def register(self, tokens, url=URL, title="報告", wrong=False, **more):
        return self.tool(tokens, "register_link", wrong=wrong, url=url, title=title, **more)

    def assertOut(self, tokens):
        response = self.rpc(tokens, "ping")
        self.assertEqual(response.status_code, 401)
        self.assertIn("/.well-known/oauth-protected-resource/api/connect/mcp", response["WWW-Authenticate"])
        self.assertEqual(self.refresh(tokens).json(), {"error": "invalid_grant"})


class SignInTests(ConnectFixture, TestCase):
    def test_where_things_are(self):
        self.assertEqual(self.rpc(None, "initialize").status_code, 401)
        resource = Client().get("/.well-known/oauth-protected-resource/api/connect/mcp").json()
        self.assertEqual((resource["resource"], resource["authorization_servers"]), (RESOURCE, ["http://testserver"]))
        server = Client().get("/.well-known/oauth-authorization-server").json()
        self.assertEqual((server["issuer"], server["code_challenge_methods_supported"]), ("http://testserver", ["S256"]))
        self.assertEqual([urlsplit(server[f"{name}_endpoint"]).path for name in ("authorization", "token", "revocation")],
                         [AUTHORIZE, TOKEN, REVOKE])
        self.assertNotIn("registration_endpoint", server)

    def test_the_rest_of_the_provider_is_not_there(self):
        for path in ("/identity/o/device", "/identity/o/logout", "/identity/o/api/clients", "/identity/o/api/userinfo", "/identity/o/api/introspect",
                     "/identity/o/api/device/code", "/.well-known/openid-configuration", "/.well-known/jwks.json"):
            self.assertEqual((Client().get(path).status_code, Client().post(path).status_code), (404, 404), path)

    def test_signing_in(self):
        tokens, connection = self.connect(days=30, books=[self.book, self.second], default_book=self.second)
        self.assertEqual((tokens["token_type"], tokens["expires_in"], tokens["scope"]), ("Bearer", 3600, "connect"))
        self.assertAlmostEqual(connection.expires_at, timezone.now() + timedelta(days=30), delta=timedelta(minutes=1))
        self.assertEqual(json.loads(self.tool(tokens, "list_books"))["books"], [
            {"id": self.second, "title": "工具連結", "default": True, "groups": []}, {"id": self.book, "title": "規格連結", "default": False, "groups": []}])
        self.assertIn("register_link", self.rpc(tokens, "initialize", {"protocolVersion": "2025-06-18"}).json()["result"]["instructions"])
        self.assertEqual(len(self.rpc(tokens, "tools/list").json()["result"]["tools"]), 5)
        stored = json.dumps(list(Token.objects.values("hash", "data")), default=str)
        for value in (tokens["access_token"], tokens["refresh_token"]):
            self.assertNotIn(value, stored)
        self.assertEqual(AuditLog.objects.get(action="link_connection_added").metadata, {"link_connection": "筆電"})

    def test_without_what_the_tool_must_send(self):
        for changes in ({"code_challenge": None}, {"code_challenge_method": "plain"}, {"scope": "openid"}, {"response_type": "token"}):
            response = self.admin_client.get(self.asked(**changes))
            self.assertEqual(response.status_code, 302, changes)
            self.assertIn("error=", response["Location"], changes)
        for changes in ({"redirect_uri": "http://127.0.0.1:47124/callback"}, {"redirect_uri": "http://localhost:1/callback"}, {"redirect_uri": None},
                        {"redirect_uri": "https://evil.example/callback"}, {"redirect_uri": CALLBACK + "?x=1"}, {"client_id": "codex"}, {"client_id": "claude\x00code"},
                        {"client_id": None}, {"prompt": "none"}, {"resource": "https://evil.example/mcp"}):
            response = self.admin_client.get(self.asked(**changes))
            self.assertNotEqual(response.status_code, 302, changes)
            self.assertNotIn('name="request"', response.content.decode(), changes)
        self.assertEqual(LinkConnection.objects.count(), 0)

    def test_the_page_names_the_books(self):
        page = self.admin_client.get(self.asked()).content.decode()
        self.assertRegex(page, f'name="books" value="{self.book}"[^>]*>\\s*<span>規格連結</span>')
        self.assertNotIn("Document object", page)

    def test_the_page_after_a_mistake_keeps_what_was_chosen(self):
        page = self.consent(password="wrong", books=[self.second], default_book=self.second, name="新筆電", days=365).content.decode()
        self.assertRegex(page, f'name="books" value="{self.second}" checked')
        self.assertRegex(page, f'name="default_book" value="{self.second}" checked')
        self.assertNotRegex(page, f'name="books" value="{self.book}" checked')
        self.assertIn('value="新筆電"', page)
        self.assertIn('<option value="365" selected>', page)
        self.assertNotIn("wrong", page)

    def test_the_other_callback(self):
        response = self.consent(asked={"redirect_uri": "http://127.0.0.1:47123/callback"})
        self.assertTrue(response["Location"].startswith("http://127.0.0.1:47123/callback?"))

    def test_who_may_allow(self):
        self.assertIn("/accounts/login/", Client().get(self.asked())["Location"])
        for client in (self.client, self.reader):
            self.assertEqual(client.get(self.asked()).status_code, 404)
        self.switch(False)
        self.assertEqual(self.admin_client.get(self.asked()).status_code, 403)
        self.switch(True)
        SiteSettings.objects.update_or_create(pk=1, defaults={"require_admin_mfa": True})
        self.assertEqual(self.admin_client.get(self.asked()).status_code, 403)

    def test_a_wrong_password_allows_nothing(self):
        response = self.consent(password="wrong")
        self.assertEqual(response.status_code, 200)
        self.assertIn("密碼不正確", response.content.decode())
        self.assertEqual((LinkConnection.objects.count(), Token.objects.count()), (0, 0))

    def test_what_the_form_refuses(self):
        for fields, said in (({"name": " "}, "請輸入連線名稱"), ({"books": []}, "請至少勾選一本"), ({"default_book": self.second}, "必須是勾選的"),
                             ({"days": 9999}, ""), ({"connection": "00000000-0000-0000-0000-000000000000"}, "")):
            response = self.consent(**fields)
            self.assertEqual(response.status_code, 200, fields)
            self.assertIn(said, response.content.decode())
        self.assertEqual(LinkConnection.objects.count(), 0)

    def test_saying_no(self):
        response = self.consent(action="deny")
        self.assertIn("error=access_denied", response["Location"])
        self.assertEqual(LinkConnection.objects.count(), 0)

    def test_the_form_needs_its_csrf_token(self):
        browser = Client(enforce_csrf_checks=True)
        browser.defaults["HTTP_X_HUB_CLIENT_IP"] = "192.0.2.1"
        browser.force_login(self.owner)
        page = browser.get(self.asked())
        request = page.context["form"].get_initial_for_field(page.context["form"].fields["request"], "request")
        response = browser.post(AUTHORIZE, {"request": request, "action": "grant", "scopes": "connect", "name": "x", "books": [self.book],
                                            "default_book": self.book, "days": 90, "password": PASSWORD})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(LinkConnection.objects.count(), 0)

    def test_a_code_works_once(self):
        code = self.code_of(self.consent())
        self.assertEqual(self.exchange(code, code_verifier="x" * 50).status_code, 400)
        self.assertEqual(self.exchange(code, redirect_uri="http://127.0.0.1:47123/callback").status_code, 400)
        with self.captureOnCommitCallbacks(execute=True):
            tokens = self.exchange(code).json()
        self.assertEqual(self.rpc(tokens, "ping").status_code, 200)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.exchange(code).status_code, 400)
        self.assertOut(tokens)  # somebody else had the code: what it gave is taken back

    def test_refreshing(self):
        tokens, connection = self.connect()
        fresh = self.refresh(tokens).json()
        self.assertEqual(self.rpc(fresh, "ping").status_code, 200)
        self.assertEqual(self.refresh(tokens).status_code, 400)
        self.assertEqual(LinkConnection.objects.get().expires_at, connection.expires_at)
        self.assertEqual(self.refresh(fresh, resource="https://evil.example/").json(), {"error": "invalid_target"})
        for grant in ("password", "client_credentials", "urn:ietf:params:oauth:grant-type:device_code", ""):
            self.assertEqual(self.refresh(fresh, grant_type=grant).json(), {"error": "unsupported_grant_type"})

    def test_an_access_token_ends_after_an_hour(self):
        tokens, _ = self.connect()
        with self.later(minutes=61):
            self.assertEqual(self.rpc(tokens, "ping").status_code, 401)
            self.assertEqual(self.rpc(self.refresh(tokens).json(), "ping").status_code, 200)

    def test_the_tool_signing_out(self):
        tokens, _ = self.connect()
        self.assertEqual(Client().post(REVOKE, {"client_id": "claude-code", "token": tokens["refresh_token"]}).status_code, 200)
        self.assertOut(tokens)
        self.assertEqual(self.listed()[0]["state"], "signed_out")

    def listed(self):
        return self.admin_client.get("/api/linkbooks/connections/").json()["connections"]

    def test_ten_at_most_and_old_ones_can_still_sign_in(self):
        for number in range(10):
            LinkConnection.objects.create(user=self.owner, client="claude-code", name=f"第 {number}", expires_at=timezone.now())
        self.assertIn("已經有 10 個連線", self.consent().content.decode())
        self.assertEqual(LinkConnection.objects.count(), 10)
        self.sign_in(connection=str(LinkConnection.objects.get(name="第 3").pk))
        self.assertEqual(LinkConnection.objects.count(), 10)

    def test_signing_in_again_keeps_the_links(self):
        tokens, connection = self.connect()
        self.register(tokens)
        again = self.sign_in(connection=str(connection.pk), name="", days=365)
        self.assertOut(tokens)
        self.assertIn("已更新", self.register(again, title="報告二"))
        self.assertEqual((LinkConnection.objects.count(), LinkItem.objects.get().title), (1, "報告二"))
        self.assertIn("已經有同名的連線", self.consent(name="筆電").content.decode())

    def test_only_a_connection_of_the_same_tool_and_person(self):
        other_tool = LinkConnection.objects.create(user=self.owner, client="codex", name="筆電", expires_at=timezone.now())
        other_person = LinkConnection.objects.create(user=self.viewer, client="claude-code", name="別人", expires_at=timezone.now())
        for row in (other_tool, other_person):
            self.assertEqual(self.consent(connection=str(row.pk)).status_code, 200)
            row.refresh_from_db()
            self.assertEqual(row.grant_id, "")
        self.connect("筆電")  # another tool may have the same name

    def test_too_many_tries(self):
        with patch("linkbooks.limits.stretch", return_value=1):
            answers = [Client().post(TOKEN, {"grant_type": "refresh_token", "refresh_token": "x"}).status_code for _ in range(61)]
        self.assertEqual((answers[59], answers[60]), (400, 429))


class EndTests(ConnectFixture, TestCase):
    """Everything that ends a connection ends it at once."""

    def setUp(self):
        super().setUp()
        self.tokens, self.connection = self.connect()
        self.register(self.tokens)

    def test_stopping(self):
        other, _ = self.connect("桌機")
        answer = self.admin_client.post(f"/api/linkbooks/connections/{self.connection.pk}/stop/").json()
        self.assertEqual([row["state"] for row in answer["connections"]], ["signed_out", "active"])
        self.assertOut(self.tokens)
        self.assertEqual(self.rpc(other, "ping").status_code, 200)
        self.assertEqual(LinkItem.objects.get().connection, self.connection)

    def test_deleting_leaves_the_links_to_nobody(self):
        self.assertEqual(self.admin_client.delete(f"/api/linkbooks/connections/{self.connection.pk}/").json()["connections"], [])
        self.assertOut(self.tokens)
        self.assertIsNone(LinkItem.objects.get().connection)

    def test_running_out(self):
        LinkConnection.objects.update(expires_at=timezone.now())
        self.assertOut(self.tokens)

    def test_no_longer_an_admin(self):
        self.owner.role = User.Role.EDITOR
        self.owner.save()
        self.assertOut(self.tokens)
        self.owner.role = User.Role.ADMIN
        self.owner.save()
        self.assertOut(self.tokens)

    def test_account_switched_off(self):
        self.owner.is_active = False
        self.owner.save(update_fields=["is_active"])
        self.assertOut(self.tokens)
        self.owner.is_active = True
        self.owner.save(update_fields=["is_active"])
        self.assertOut(self.tokens)

    def test_two_factor_missing_or_books_off_does_nothing_until_put_right(self):
        SiteSettings.objects.update_or_create(pk=1, defaults={"require_admin_mfa": True})
        for name, arguments in (("list_books", {}), ("find_links", {}), ("register_link", {"url": URL, "title": "x"})):
            self.assertIn("雙因素", self.tool(self.tokens, name, wrong=True, **arguments))
        SiteSettings.objects.update(require_admin_mfa=False)
        self.switch(False)
        for name, arguments in (("list_books", {}), ("find_links", {}), ("register_link", {"url": URL, "title": "x"})):
            self.assertIn("關閉", self.tool(self.tokens, name, wrong=True, **arguments))
        self.switch(True)
        self.assertEqual(LinkItem.objects.get().title, "報告")
        self.tool(self.tokens, "list_books")

    def test_another_address_of_the_site(self):
        response = self.send_message(self.tokens, {"jsonrpc": "2.0", "id": 1, "method": "ping"}, HTTP_HOST="localhost")
        self.assertEqual(response.status_code, 401)


class ApartTests(ConnectFixture, TestCase):
    """The token opens this endpoint and nothing else; signing in to the site opens everything but this."""

    def paths(self):
        import re
        ids = {"document_id": self.book, "version_id": str(Document.objects.get(pk=self.book).current_version_id), "item_id": self.item["id"],
               "connection_id": str(self.connection.pk)}
        for route in routes(get_resolver().url_patterns):
            path = re.sub(r"<(?:\w+:)?(\w+)>", lambda match: str(ids.get(match[1], self.book if "uuid" in match[0] else 1)), route)
            path = re.sub(r"\(\?P<(\w+)>[^)]*\)", lambda match: self.book, path)
            yield "/" + re.sub(r"[\^$\\?]|\(\)", "", path)

    def test_the_token_is_nothing_to_the_rest_of_the_site(self):
        self.tokens, self.connection = self.connect()
        self.item = self.add()
        paths = [path for path in sorted(set(self.paths())) if path != MCP]
        self.assertGreater(len(paths), 100)
        header = {"Authorization": f"Bearer {self.tokens['access_token']}"}
        for path in paths:
            for method in ("get", "post", "put", "patch", "delete"):
                with self.subTest(path=path, method=method):
                    options = {} if method == "get" else {"data": {}, **JSON}
                    cache.clear()
                    plain = getattr(Client(raise_request_exception=False), method)(path, **options)
                    cache.clear()
                    given = getattr(Client(raise_request_exception=False), method)(path, headers=header, **options)
                    self.assertEqual(plain.status_code, given.status_code)
                    self.assertNotIn("規格連結", "" if given.streaming else given.content.decode("utf-8", "replace"))
                    self.assertFalse(path.startswith(("/api/documents", "/api/linkbooks", "/api/admin")) and given.status_code < 400)

    def test_a_browser_that_is_signed_in_gets_nowhere_here(self):
        for method in ("ping", "initialize", "tools/list", "tools/call"):
            response = self.send_message(None, {"jsonrpc": "2.0", "id": 1, "method": method}, client=self.admin_client)
            self.assertEqual(response.status_code, 401)
        self.assertEqual(self.admin_client.get(MCP).status_code, 401)

    def test_only_an_access_token_in_the_header(self):
        tokens, _ = self.connect()
        self.assertEqual(self.rpc({"access_token": tokens["refresh_token"]}, "ping").status_code, 401)
        body = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        self.assertEqual(Client().post(f"{MCP}?access_token={tokens['access_token']}", body, **JSON).status_code, 401)
        self.assertEqual(Client().post(MCP, body, headers={"Authorization": f"Basic {tokens['access_token']}"}, **JSON).status_code, 401)


class ProtocolTests(ConnectFixture, TestCase):
    def test_messages(self):
        tokens, connection = self.connect()
        self.assertIsNone(connection.last_used_at)
        self.assertEqual(self.rpc(tokens, "initialize", {"protocolVersion": "1999-01-01"}).json()["result"]["protocolVersion"], mcp.VERSIONS[0])
        self.assertIsNotNone(LinkConnection.objects.get().last_used_at)
        self.assertEqual(self.rpc(tokens, "server/discover").json()["error"]["code"], -32601)
        self.assertEqual(self.send_message(tokens, {"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code, 202)
        self.assertEqual(self.rpc(tokens, "tools/call", {"name": "delete_everything"}).json()["error"]["code"], -32602)
        self.assertEqual(self.rpc(tokens, "tools/call", {"name": "list_books", "arguments": [1]}).json()["error"]["code"], -32602)
        for message in ([], [{"jsonrpc": "2.0", "id": 1, "method": "ping"}], "x", {"id": 1}, {"id": 1, "method": "ping", "params": []}):
            self.assertEqual(self.send_message(tokens, json.dumps(message)).status_code, 400, message)
        self.assertEqual(self.send_message(tokens, "{").status_code, 400)
        self.assertEqual(Client().get(MCP, headers={"Authorization": f"Bearer {tokens['access_token']}"}).status_code, 405)

    def test_what_the_tools_say_they_take(self):
        tokens, _ = self.connect()
        for tool in self.rpc(tokens, "tools/list").json()["result"]["tools"]:
            form = mcp.TOOLS[tool["name"]][2]()
            self.assertEqual(set(tool["inputSchema"]["properties"]), set(form.fields), tool["name"])

    def test_so_many_an_hour(self):
        tokens, _ = self.connect()
        other, _ = self.connect("桌機")
        with patch.object(mcp, "WRITES_PER_HOUR", 2), patch("linkbooks.limits.stretch", return_value=1):
            self.register(tokens)
            self.register(tokens)
            self.assertIn("太多次", self.register(tokens, wrong=True))
            self.tool(tokens, "list_books")
            self.register(other, "https://example.test/other")


class RegisterTests(ConnectFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.tokens, self.connection = self.connect()

    def test_adds_one_and_updates_it_after(self):
        self.assertEqual(self.register(self.tokens, purpose="給自己看"), "已存進「規格連結」：報告")
        item = LinkItem.objects.get()
        self.assertEqual((item.connection, item.created_by, str(item.document_id), item.purpose), (self.connection, self.owner, self.book, "給自己看"))
        with self.later(minutes=50):
            self.assertIn("沒有多存一個", self.register(self.tokens, URL + "#part", "報告 2", purpose="給大家看", book="工具連結"))
        after = LinkItem.objects.get()
        self.assertEqual((after.title, after.purpose, str(after.document_id), after.created_at), ("報告 2", "給大家看", self.book, item.created_at))
        self.assertGreater(after.content_updated_at, item.content_updated_at + timedelta(minutes=49))

    def test_no_purpose_leaves_the_one_there(self):
        self.register(self.tokens, purpose="用途")
        self.register(self.tokens)
        self.assertEqual(LinkItem.objects.get().purpose, "用途")

    def test_words_changed_on_the_site_stay(self):
        self.register(self.tokens, purpose="甲")
        row = self.opened()["items"][0]
        self.change(row, title="我的標題", revision=row["revision"])
        # The tool says exactly the person's words once; they are still the person's.
        for title in ("報告 2", "我的標題", "報告 3"):
            text = self.register(self.tokens, title=title, purpose="乙")
        self.assertIn("標題在網站上改過", text)
        item = LinkItem.objects.get()
        self.assertEqual((item.title, item.purpose), ("我的標題", "乙"))

    def test_times_of_the_source(self):
        now = timezone.now()
        self.register(self.tokens, updated_at=(now - timedelta(days=3)).isoformat())
        self.assertAlmostEqual(LinkItem.objects.get().content_updated_at, now - timedelta(days=3), delta=timedelta(seconds=1))
        self.register(self.tokens, updated_at=(now + timedelta(days=3)).isoformat())
        latest = LinkItem.objects.get().content_updated_at
        self.assertAlmostEqual(latest, now, delta=timedelta(minutes=1))
        self.register(self.tokens, updated_at=(now - timedelta(days=30)).isoformat())
        self.assertEqual(LinkItem.objects.get().content_updated_at, latest)

    def test_takes_over_a_link_given_to_nobody(self):
        self.add(url=URL, title="手動貼的", purpose="我寫的")
        self.assertIn("之後由這個連線更新", self.register(self.tokens, purpose="它寫的"))
        self.register(self.tokens, title="又一次")
        item = LinkItem.objects.get()
        self.assertEqual((item.connection, item.title, item.purpose), (self.connection, "手動貼的", "我寫的"))

    def test_books_and_groups(self):
        self.add(url="https://example.test/g", group="報告")
        self.assertIn("找不到這本連結本", self.register(self.tokens, wrong=True, book="工具連結"))
        self.assertIn("找不到這本連結本", self.register(self.tokens, wrong=True, book=self.second))
        self.register(self.tokens, "https://example.test/h", group="報告", book=self.book)
        self.assertEqual(LinkItem.objects.get(url="https://example.test/h").group.name, "報告")
        self.assertEqual(self.groups(), ["報告"])
        self.assertEqual(json.loads(self.tool(self.tokens, "list_books"))["books"][0]["groups"], ["報告"])

    def test_makes_a_group_that_is_not_there(self):
        self.assertEqual(self.register(self.tokens, group=" 新的  Group "), "已存進「規格連結」：報告（新增了「新的 Group」分組）")
        self.assertEqual(self.register(self.tokens, "https://example.test/h", group="新的 GROUP"), "已存進「規格連結」：報告")
        self.assertEqual(self.groups(), ["新的 Group"])
        # Refused: no group is left behind.
        self.register(self.tokens, "https://example.test/i", title=" ", wrong=True, group="留下的")
        self.assertFalse(LinkGroup.objects.filter(name="留下的").exists())

    def test_a_group_made_for_a_link_somebody_else_just_added_goes_too(self):
        with patch.object(registering.services, "saved", side_effect=registering.services.DuplicateLink(None)):
            self.assertIn("同時有別的變動", self.register(self.tokens, wrong=True, group="留下的"))
        self.assertFalse(LinkGroup.objects.exists())

    def test_only_a_link_in_no_group_is_put_in_one(self):
        self.register(self.tokens)
        self.assertIn("；新增了「甲」分組並放進去", self.register(self.tokens, group="甲"))
        self.assertEqual(LinkItem.objects.get().revision, 1)
        self.assertIn("；它已經在「甲」分組，沒有移動", self.register(self.tokens, group="乙"))
        self.assertEqual(self.register(self.tokens, group="甲"), "已更新「報告」，沒有多存一個")
        self.register(self.tokens, "https://example.test/h")
        self.assertIn("；放進「甲」分組", self.register(self.tokens, "https://example.test/h", group="甲"))
        self.assertEqual((self.groups(), LinkGroup.objects.count()), (["甲"], 1))

    def test_refuses_bad_input(self):
        for arguments in ({"url": "javascript:alert(1)"}, {"title": " "}, {"title": "a" * 241}, {"url": "http://user:pw@example.test/"}):
            self.assertTrue(self.register(self.tokens, wrong=True, **arguments).startswith("沒有登記："))
        self.assertEqual(LinkItem.objects.count(), 0)

    def test_anything_of_others_gets_one_answer(self):
        other, _ = self.connect("SecretMachine")
        self.register(other, title="SecretTitle")
        self.add(self.second, url="https://example.test/unticked", title="SecretTitle")
        answers = {self.register(self.tokens, url, wrong=True) for url in (URL, "https://example.test/unticked")}
        self.assertEqual(len(answers), 1)
        for name, arguments in (("replace_link", {"old_url": URL, "new_url": "https://example.test/n"}), ("set_link_status", {"url": URL, "status": "old"}),
                                ("find_links", {"query": "Secret"}), ("find_links", {}), ("list_books", {}),
                                ("replace_link", {"old_url": "https://example.test/none", "new_url": URL})):
            answers.add(self.tool(self.tokens, name, wrong=name not in ("find_links", "list_books"), **arguments))
        for text in answers:
            for secret in ("SecretTitle", "SecretMachine", "工具連結"):
                self.assertNotIn(secret, text)
        self.assertEqual(json.loads(self.tool(self.tokens, "find_links"))["count"], 0)

    def test_removed_or_in_the_trash_does_not_come_back(self):
        self.register(self.tokens)
        self.remove(self.opened()["items"][0])
        self.assertIn("剛在網站上移除", self.register(self.tokens, wrong=True))
        with self.later(hours=25):
            LinkConnection.objects.update(expires_at=timezone.now() + timedelta(days=9))
            self.register(self.refresh(self.tokens).json())
        Document.objects.filter(pk=self.book).update(is_trashed=True)
        tokens, _ = self.connect("桌機", books=[self.second], default_book=self.second)
        self.assertIn("已經存過", self.register(tokens, wrong=True))
        self.assertIn("已經存過", self.register(self.tokens, wrong=True))

    def test_a_new_address(self):
        self.register(self.tokens)
        new = "https://example.test/new"
        for said in ("已換成新網址", "已經是新網址"):
            self.assertIn(said, self.tool(self.tokens, "replace_link", old_url=URL, new_url=new))
        self.assertEqual([row.url for row in LinkItem.objects.get().previous.all()], [URL])
        self.assertIn(new, self.register(self.tokens, wrong=True))
        self.register(self.tokens, "https://example.test/third", "第三")
        self.assertIn("已經存過", self.tool(self.tokens, "replace_link", wrong=True, old_url=new, new_url="https://example.test/third"))
        self.assertEqual(LinkItem.objects.count(), 2)

    def test_status_and_finding(self):
        self.register(self.tokens, purpose="每週進度")
        self.assertIn("舊版", self.tool(self.tokens, "set_link_status", url=URL, status="old"))
        self.tool(self.tokens, "set_link_status", wrong=True, url=URL, status="gone")
        found = json.loads(self.tool(self.tokens, "find_links", query="進度 報告"))
        self.assertEqual((found["count"], found["links"][0]["status"], found["links"][0]["book"]), (1, "old", "規格連結"))
        self.assertIn("標示為「舊版」", self.register(self.tokens))


class SettingsTests(ConnectFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.tokens, self.connection = self.connect()
        self.register(self.tokens)

    def patch_connection(self, client=None, **data):
        return (client or self.admin_client).patch(f"/api/linkbooks/connections/{self.connection.pk}/", data, **JSON)

    def test_the_list(self):
        row = self.admin_client.get("/api/linkbooks/connections/").json()["connections"][0]
        self.assertEqual((row["name"], row["tool"], row["state"], row["links"], row["default_book"], row["books"]),
                         ("筆電", "Claude Code", "active", 1, self.book, [{"id": self.book, "title": "規格連結"}]))
        self.assertEqual(row["links_in"], {self.book: 1})
        self.assertIn(f"{RESOURCE} && claude mcp login", self.admin_client.get("/api/linkbooks/connections/").json()["commands"]["connect"])
        for client in (self.client, self.reader, Client()):
            self.assertIn(client.get("/api/linkbooks/connections/").status_code, (403, 404))
            self.assertIn(self.patch_connection(client, name="x").status_code, (403, 404))

    def test_only_ones_own(self):
        other = self.as_user(User.objects.create_user(username="admin2", email="admin2@example.test", password=PASSWORD, role=User.Role.ADMIN))
        self.assertEqual(other.get("/api/linkbooks/connections/").json()["connections"], [])
        self.assertEqual(self.patch_connection(other, name="x").status_code, 404)
        self.assertEqual(other.post(f"/api/linkbooks/connections/{self.connection.pk}/stop/").status_code, 404)
        self.assertEqual(other.delete(f"/api/linkbooks/connections/{self.connection.pk}/").status_code, 404)
        self.assertEqual(self.change(self.opened()["items"][0], other, connection=str(self.connection.pk)).status_code, 200)  # no change
        loose = self.add()
        self.assertEqual(self.change(loose, other, connection=str(self.connection.pk)).status_code, 400)

    def test_more_books_need_to_know_who_asks(self):
        both = {"books": [self.book, self.second]}
        for extra in ({}, {"password": "wrong"}):
            self.assertEqual(self.patch_connection(**both, **extra).status_code, 403)
        self.assertEqual(self.connection.books.count(), 1)
        self.assertEqual(self.patch_connection(**both, password=PASSWORD).status_code, 200)
        self.assertEqual(self.patch_connection(name="新名稱", default_book=self.second).status_code, 200)
        self.assertEqual(self.patch_connection(books=[self.second]).status_code, 200)
        self.assertEqual(self.patch_connection(books=[]).status_code, 400)
        self.assertEqual(self.patch_connection(default_book=self.book).status_code, 400)
        self.connection.refresh_from_db()
        self.assertEqual((self.connection.name, str(self.connection.default_book_id)), ("新名稱", self.second))

    def test_a_book_ticked_off_and_on_again(self):
        self.patch_connection(books=[self.second], default_book=self.second, password=PASSWORD)
        self.assertEqual(json.loads(self.tool(self.tokens, "find_links"))["count"], 0)
        self.assertIn("已經存過", self.register(self.tokens, wrong=True))
        self.assertEqual(LinkItem.objects.get().connection, self.connection)
        self.assertEqual(self.patch_connection(books=[self.second, self.book], password=PASSWORD).status_code, 200)
        self.register(self.tokens, title="又能更新")
        self.assertEqual(LinkItem.objects.get().title, "又能更新")

    def test_a_book_in_the_trash_is_not_lost_by_saving(self):
        self.patch_connection(books=[self.book, self.second], password=PASSWORD)
        Document.objects.filter(pk=self.second).update(is_trashed=True)
        self.assertEqual(self.patch_connection(books=[self.book], default_book=self.book, name="改名").status_code, 200)
        self.assertEqual(self.connection.books.count(), 2)

    def test_giving_a_link_to_another(self):
        other, target = self.connect("桌機")
        item = self.opened()["items"][0]
        self.assertEqual(item["connection"], {"id": str(self.connection.pk), "name": "筆電", "tool": "Claude Code"})
        self.assertEqual(self.change(item, connection=str(target.pk)).json()["connection"]["name"], "桌機")
        self.assertIn("已經存過", self.register(self.tokens, wrong=True))
        self.register(other, title="接手")
        self.assertIsNone(self.change(item, connection=None).json()["connection"])


class BackupTests(ConnectFixture, TransactionTestCase):
    def test_signing_in_is_not_in_a_backup_and_use_is_no_change(self):
        tokens, connection = self.connect()
        before = fingerprint()
        self.tool(tokens, "list_books")
        tokens = self.refresh(tokens).json()
        self.assertEqual(fingerprint(), before)
        with tempfile.TemporaryDirectory() as folder:
            storage.dump_database(Path(folder) / "db.sql.gz")
            dump = gzip.open(Path(folder) / "db.sql.gz", "rt").read()
        self.assertIn("COPY public.linkbooks_linkconnection ", dump)
        self.assertNotIn("COPY public.allauth_idp_oidc_token ", dump)
        for token in Token.objects.all():
            self.assertNotIn(token.hash, dump)
        Token.objects.all().delete()  # what a restored database looks like
        self.assertOut(tokens)
        self.assertEqual(self.admin_client.get("/api/linkbooks/connections/").json()["connections"][0]["state"], "signed_out")
        self.sign_in(connection=str(connection.pk))
        self.assertEqual(OAuthClient.objects.filter(pk="claude-code").count(), 1)


class TogetherTests(ConnectFixture, TransactionTestCase):
    def together(self, *calls):
        def run(call):
            try:
                return call()
            finally:
                databases.close_all()
        with ThreadPoolExecutor(len(calls)) as pool:
            return [future.result(timeout=30) for future in [pool.submit(run, call) for call in calls]]

    def test_the_same_address_eight_times_at_once(self):
        tokens, _ = self.connect()
        texts = self.together(*[lambda: self.register(tokens)] * 8)
        self.assertEqual(LinkItem.objects.count(), 1)
        self.assertEqual(sum(text.startswith("已存進") for text in texts), 1, texts)

    def test_two_connections_and_a_person_at_once(self):
        (one, _), (two, _) = self.connect(), self.connect("桌機")
        call = {"name": "register_link", "arguments": {"url": URL, "title": "報告"}}
        self.together(*[lambda: self.rpc(one, "tools/call", call), lambda: self.rpc(two, "tools/call", call), lambda: self.send(url=URL)] * 2)
        self.assertEqual(LinkItem.objects.count(), 1)

    def test_an_eleventh_at_once(self):
        for number in range(9):
            LinkConnection.objects.create(user=self.owner, client="claude-code", name=f"第 {number}", expires_at=timezone.now())

        def allow(name):
            try:
                connections.allow(self.owner, "claude-code", connection_id=None, name=name, books=[Document.objects.get(pk=self.book).pk],
                                  default_book=Document.objects.get(pk=self.book).pk, days=30)
            except Exception as error:  # noqa: BLE001 - counted below
                return type(error).__name__
        self.assertEqual(sorted(map(str, self.together(*[lambda name=name: allow(name) for name in "甲乙丙丁"]))), ["None"] + ["ValidationError"] * 3)
        self.assertEqual(LinkConnection.objects.count(), 10)
        self.assertFalse(database.in_atomic_block)
        self.assertTrue(LinkSettings.current().enabled)
