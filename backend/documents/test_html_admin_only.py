import tempfile
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TransactionTestCase, override_settings

from users.models import User

from .models import Document, SiteSettings, Version


class HtmlAdminOnlyTests(TransactionTestCase):
    """P27a: HTML may run scripts once an admin allows it, so only admins add HTML documents or versions."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        settings = override_settings(DOCUMENT_STORAGE=str(Path(temporary.name)))
        settings.enable()
        self.addCleanup(settings.disable)
        self.admin = User.objects.create_user("admin", "admin@example.test", role=User.Role.ADMIN)
        self.editor = User.objects.create_user("editor", "editor@example.test", role=User.Role.EDITOR)
        self.viewer = User.objects.create_user("reader", "reader@example.test")

    def client_for(self, user):
        client = Client()
        client.force_login(user)
        return client

    def post(self, user, content, name, url="/api/documents/"):
        return self.client_for(user).post(url, {"file": SimpleUploadedFile(name, content)})

    def test_editors_cannot_add_html_documents(self):
        response = self.post(self.editor, b"<p>Page</p>", "page.html")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], "HTML 文件只限管理員上傳。")
        self.assertTrue(response.json()["html_admin_only"])
        self.assertFalse(Document.objects.exists())
        # Markdown is unchanged, and the admin can add HTML.
        self.assertEqual(self.post(self.editor, b"# Notes", "notes.md").status_code, 201)
        self.assertEqual(self.post(self.admin, b"<p>Page</p>", "page.html").status_code, 201)
        self.assertEqual(self.post(self.viewer, b"# Notes", "other.md").status_code, 403)

    def test_editors_cannot_add_html_versions_but_can_restore(self):
        created = self.post(self.admin, b"<p>First</p>", "page.html").json()
        document_id, first = created["id"], created["current_version"]["id"]
        url = f"/api/documents/{document_id}/versions/"
        refused = self.post(self.editor, b"<p>Edited</p>", "page.html", url)
        self.assertEqual(refused.status_code, 403)
        self.assertTrue(refused.json()["html_admin_only"])
        self.assertEqual(Version.objects.filter(document_id=document_id).count(), 1)
        second = self.post(self.admin, b"<p>Second</p>", "page.html", url)
        self.assertEqual(second.status_code, 201)
        # Restoring copies content an admin already uploaded, so editors may still do it.
        restored = self.client_for(self.editor).post(
            f"/api/documents/{document_id}/versions/{first}/restore/",
            {"base_version": second.json()["current_version"]["id"]}, content_type="application/json")
        self.assertIn(restored.status_code, (200, 201), restored.content)
        self.assertEqual(Version.objects.filter(document_id=document_id).count(), 3)

    def test_admins_held_back_by_two_factor_cannot_add_html(self):
        SiteSettings.objects.update_or_create(pk=1, defaults={"require_admin_mfa": True})
        response = self.post(self.admin, b"<p>Page</p>", "page.html")
        self.assertEqual(response.status_code, 403)
        self.assertTrue(response.json()["mfa_required"])
        # Markdown stays a workspace feature (P25).
        self.assertEqual(self.post(self.admin, b"# Notes", "notes.md").status_code, 201)
