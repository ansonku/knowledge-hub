import tempfile
from pathlib import Path
from unittest.mock import patch

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TransactionTestCase, override_settings

from users.models import AuditLog, User

from .models import Document, DocumentActivity, SiteSettings

# The test client's host ("testserver") is not a local host, so local development's preview rule never applies:
# these requests behave like the public site.
FIRST = b"<h1>First</h1><script>document.title='x'</script>"
SECOND = b"<h1>Second</h1>"


class HtmlRunTests(TransactionTestCase):
    """P27b: the site switch and each document's mode decide whether HTML runs (in the preview sandbox)."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        settings = override_settings(DOCUMENT_STORAGE=str(Path(temporary.name)))
        settings.enable()
        self.addCleanup(settings.disable)
        cache.clear()
        self.admin_user = User.objects.create_user("admin", "admin@example.test", role=User.Role.ADMIN)
        self.editor_user = User.objects.create_user("editor", "editor@example.test", role=User.Role.EDITOR)
        self.viewer_user = User.objects.create_user("reader", "reader@example.test")
        self.admin = self.client_for(self.admin_user)
        self.editor = self.client_for(self.editor_user)
        self.viewer = self.client_for(self.viewer_user)
        created = self.admin.post("/api/documents/", {"file": SimpleUploadedFile("page.html", FIRST)}).json()
        self.doc, self.v1 = created["id"], created["current_version"]["id"]

    def client_for(self, user):
        client = Client()
        client.force_login(user)
        return client

    def gate(self, passed=True):
        patcher = patch("documents.htmlrun.GATE_PASSED", passed)
        patcher.start()
        self.addCleanup(patcher.stop)

    def set_mode(self, mode, client=None):
        return (client or self.admin).put(f"/api/documents/{self.doc}/html-mode/", {"html_mode": mode}, content_type="application/json")

    def set_site(self, on):
        return self.admin.put("/api/admin/security/", {"html_run_enabled": on}, content_type="application/json")

    def publish(self, version):
        response = self.admin.post(f"/api/documents/{self.doc}/publication/", {"version": version, "title": "page"},
                                   content_type="application/json")
        self.assertIn(response.status_code, (200, 201), response.content)

    def workspace_ticket(self, client=None):
        return (client or self.viewer).post(f"/api/documents/{self.doc}/preview/", {"version": self.current()}, content_type="application/json")

    def current(self):
        return str(Document.objects.get(pk=self.doc).current_version_id)

    def everything_on(self):
        self.gate()
        self.assertEqual(self.set_site(True).status_code, 200)
        self.assertEqual(self.set_mode("interactive").status_code, 200)

    # ---- The switches -------------------------------------------------------------------------------

    def test_defaults_are_static_and_the_site_switch_waits_for_the_gate(self):
        self.gate(False)
        self.assertEqual(Document.objects.get(pk=self.doc).html_mode, "static")
        found = self.admin.get("/api/admin/security/").json()
        self.assertFalse(found["html_run_available"])
        self.assertNotIn("html_run_enabled", found)
        refused = self.set_site(True)
        self.assertEqual(refused.status_code, 400)
        self.assertIn("html_run_enabled", refused.json())
        self.assertFalse(SiteSettings.current().html_run_enabled)

    def test_only_admins_choose_the_mode_of_html_documents(self):
        self.gate(False)
        self.assertEqual(self.set_mode("interactive", self.editor).status_code, 403)
        self.assertEqual(self.set_mode("interactive", self.viewer).status_code, 403)
        self.assertEqual(self.set_mode("bogus").status_code, 400)
        markdown = self.editor.post("/api/documents/", {"file": SimpleUploadedFile("notes.md", b"# Notes")}).json()["id"]
        self.assertEqual(self.admin.put(f"/api/documents/{markdown}/html-mode/", {"html_mode": "interactive"},
                                        content_type="application/json").status_code, 400)
        answer = self.set_mode("interactive")
        self.assertEqual(answer.json(), {"html_mode": "interactive", "html_run_site_enabled": False})
        detail = self.viewer.get(f"/api/documents/{self.doc}/").json()
        self.assertEqual(detail["html_mode"], "interactive")
        self.assertFalse(detail["html_run_site_enabled"])
        change = DocumentActivity.objects.filter(document_id=self.doc, action="metadata").latest("created_at")
        self.assertEqual(change.detail, {"html_mode": {"from": "static", "to": "interactive"}})
        self.assertEqual(change.actor, self.admin_user)
        self.editor.delete(f"/api/documents/{self.doc}/")
        self.assertEqual(self.set_mode("static").status_code, 404)

    def test_the_site_switch_is_admin_only_and_audited_once_the_gate_passed(self):
        self.gate()
        self.assertEqual(self.editor.put("/api/admin/security/", {"html_run_enabled": True}, content_type="application/json").status_code, 403)
        self.assertEqual(self.admin.put("/api/admin/security/", {}, content_type="application/json").status_code, 400)
        found = self.set_site(True).json()
        self.assertTrue(found["html_run_available"])
        self.assertTrue(found["html_run_enabled"])
        self.assertFalse(found["require_admin_mfa"])
        log = AuditLog.objects.get(action="site_security_updated")
        self.assertEqual(log.metadata, {"html_run_enabled": {"from": False, "to": True}})
        self.set_site(True)
        self.assertEqual(AuditLog.objects.filter(action="site_security_updated").count(), 1)

    # ---- The workspace --------------------------------------------------------------------------------

    def test_the_workspace_runs_only_when_both_switches_are_on(self):
        self.gate()
        cases = [(False, "static"), (True, "static"), (False, "interactive")]
        for site_on, mode in cases:
            SiteSettings.objects.update_or_create(pk=1, defaults={"html_run_enabled": site_on})
            Document.objects.filter(pk=self.doc).update(html_mode=mode)
            self.assertFalse(self.viewer.get(f"/api/documents/{self.doc}/").json()["preview_available"], (site_on, mode))
            self.assertEqual(self.workspace_ticket().status_code, 404, (site_on, mode))
        SiteSettings.objects.update_or_create(pk=1, defaults={"html_run_enabled": True})
        self.assertTrue(self.viewer.get(f"/api/documents/{self.doc}/").json()["preview_available"])
        url = self.workspace_ticket().json()["url"]
        served = Client(HTTP_X_FORWARDED_PROTO="https", HTTP_CF_CONNECTING_IP="203.0.113.7").get(url)
        self.assertEqual(served.status_code, 200)
        self.assertTrue(served["Content-Security-Policy"].startswith("sandbox allow-scripts;"))
        self.assertEqual(b"".join(served.streaming_content), FIRST)
        self.assertEqual(Client().get(url).status_code, 404)  # single use

    def test_without_the_gate_the_database_switch_changes_nothing(self):
        self.gate(False)
        SiteSettings.objects.update_or_create(pk=1, defaults={"html_run_enabled": True})
        Document.objects.filter(pk=self.doc).update(html_mode="interactive")
        self.assertFalse(self.viewer.get(f"/api/documents/{self.doc}/").json()["preview_available"])
        self.assertEqual(self.workspace_ticket().status_code, 404)
        self.assertEqual(Client().post(f"/api/public/articles/{self.doc}/run/").status_code, 404)

    def test_turning_a_switch_off_stops_tickets_already_issued(self):
        self.everything_on()
        first, second = self.workspace_ticket().json()["url"], self.workspace_ticket().json()["url"]
        self.set_mode("static")
        self.assertEqual(Client().get(first).status_code, 404)
        self.set_mode("interactive")
        self.set_site(False)
        self.assertEqual(Client().get(second).status_code, 404)

    # ---- The public page and the member reading portal -------------------------------------------------

    def test_public_runs_only_the_published_version_of_an_interactive_article(self):
        self.everything_on()
        visitor = Client()
        self.assertFalse(visitor.get(f"/api/public/articles/{self.doc}/").status_code == 200)
        self.assertEqual(visitor.post(f"/api/public/articles/{self.doc}/run/").status_code, 404)  # not published
        self.publish(self.v1)
        self.admin.post(f"/api/documents/{self.doc}/versions/", {"file": SimpleUploadedFile("page.html", SECOND)})
        self.assertTrue(visitor.get(f"/api/public/articles/{self.doc}/").json()["interactive"])
        ticket = visitor.post(f"/api/public/articles/{self.doc}/run/")
        self.assertEqual(ticket.status_code, 201)
        served = visitor.get(ticket.json()["url"])
        self.assertEqual(b"".join(served.streaming_content), FIRST)  # the published v1, not the newer v2
        self.assertTrue(served["Content-Security-Policy"].startswith("sandbox allow-scripts;"))
        self.assertEqual(visitor.get(ticket.json()["url"]).status_code, 404)

        self.set_mode("static")
        self.assertFalse(visitor.get(f"/api/public/articles/{self.doc}/").json()["interactive"])
        self.assertEqual(visitor.post(f"/api/public/articles/{self.doc}/run/").status_code, 404)
        self.set_mode("interactive")
        later = visitor.post(f"/api/public/articles/{self.doc}/run/").json()["url"]
        self.admin.delete(f"/api/documents/{self.doc}/publication/")
        self.assertEqual(visitor.get(later).status_code, 404)  # withdrawn after the ticket was issued
        self.assertEqual(visitor.post(f"/api/public/articles/{self.doc}/run/").status_code, 404)

    def test_public_tickets_are_rate_limited_per_address(self):
        self.everything_on()
        self.publish(self.v1)
        visitor = Client(HTTP_X_HUB_CLIENT_IP="198.51.100.9")
        codes = [visitor.post(f"/api/public/articles/{self.doc}/run/").status_code for _ in range(21)]
        self.assertEqual(codes[:20], [201] * 20)
        self.assertEqual(codes[20], 429)
        self.assertEqual(Client(HTTP_X_HUB_CLIENT_IP="198.51.100.10").post(f"/api/public/articles/{self.doc}/run/").status_code, 201)

    def test_the_reading_portal_runs_the_current_version_for_members(self):
        self.everything_on()
        self.admin.post(f"/api/documents/{self.doc}/versions/", {"file": SimpleUploadedFile("page.html", SECOND)})
        self.assertTrue(self.viewer.get(f"/api/read/articles/{self.doc}/").json()["interactive"])
        self.assertEqual(Client().post(f"/api/read/articles/{self.doc}/run/").status_code, 403)
        url = self.viewer.post(f"/api/read/articles/{self.doc}/run/").json()["url"]
        self.assertEqual(b"".join(Client().get(url).streaming_content), SECOND)
        # A member's ticket dies with their sessions.
        url = self.viewer.post(f"/api/read/articles/{self.doc}/run/").json()["url"]
        User.objects.filter(pk=self.viewer_user.pk).update(session_version=self.viewer_user.session_version + 1)
        self.assertEqual(Client().get(url).status_code, 404)
        self.viewer = self.client_for(User.objects.get(pk=self.viewer_user.pk))  # signed in again
        self.set_mode("static")
        self.assertFalse(self.viewer.get(f"/api/read/articles/{self.doc}/").json()["interactive"])
        self.assertEqual(self.viewer.post(f"/api/read/articles/{self.doc}/run/").status_code, 404)
