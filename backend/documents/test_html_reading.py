import tempfile
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TransactionTestCase, override_settings

from users.models import User

from .models import Version


class HtmlReadingCopyTests(TransactionTestCase):
    """P26: the workspace shows the script-free reading copy of an HTML version where preview is off."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.storage = Path(temporary.name)
        settings = override_settings(DOCUMENT_STORAGE=str(self.storage))
        settings.enable()
        self.addCleanup(settings.disable)
        self.admin = User.objects.create_user("admin", "admin@example.test", role=User.Role.ADMIN)
        self.editor = User.objects.create_user("editor", "editor@example.test", role=User.Role.EDITOR)
        self.viewer = User.objects.create_user("reader", "reader@example.test")
        self.client.force_login(self.editor)

    def upload(self, content, name="page.html", url="/api/documents/"):
        client = self.client
        if name.endswith(".html"):  # P27a: only admins add HTML
            client = Client()
            client.force_login(self.admin)
        response = client.post(url, {"file": SimpleUploadedFile(name, content)})
        self.assertIn(response.status_code, (200, 201), response.content)
        return response.json()

    def reading_url(self, document_id, version_id):
        return f"/api/documents/{document_id}/versions/{version_id}/reading/"

    def reader(self):
        client = Client()
        client.force_login(self.viewer)
        return client

    def test_returns_the_sanitised_copy_of_each_version(self):
        first = self.upload(
            b"<html><head><script src='https://cdn.example.test/x.js'></script></head><body>"
            b"<h1>Title</h1><p onclick='steal()'>First <img src='https://tracker.example.test/p.gif'></p>"
            b"<script>alert(1)</script><svg viewBox='0 0 10 10'><rect width='10' height='10'/></svg></body></html>"
        )
        document_id, first_version = first["id"], first["current_version"]["id"]
        second = self.upload(b"<p>Second version</p>", url=f"/api/documents/{document_id}/versions/")
        second_version = second["current_version"]["id"]

        response = self.reader().get(self.reading_url(document_id, first_version))
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response["Cache-Control"])
        body = response.json()["body"]
        self.assertIn("<h1>Title</h1>", body)
        self.assertIn("<svg", body)
        for removed in ("<script", "onclick", "alert(1)", "cdn.example.test", "tracker.example.test", "<img"):
            self.assertNotIn(removed, body)
        self.assertIn("Second version", self.reader().get(self.reading_url(document_id, second_version)).json()["body"])

    def test_members_only_and_scoped_to_the_document(self):
        page = self.upload(b"<p>Page</p>")
        other = self.upload(b"<p>Other</p>", name="other.html")
        markdown = self.upload(b"# Notes", name="notes.md")
        url = self.reading_url(page["id"], page["current_version"]["id"])
        self.assertEqual(Client().get(url).status_code, 403)
        self.assertEqual(self.reader().get(url).status_code, 200)
        # Another document's version, a Markdown document and an unknown version are all not found.
        self.assertEqual(self.reader().get(self.reading_url(page["id"], other["current_version"]["id"])).status_code, 404)
        self.assertEqual(self.reader().get(self.reading_url(markdown["id"], markdown["current_version"]["id"])).status_code, 404)
        self.assertEqual(self.reader().get(self.reading_url(page["id"], "00000000-0000-0000-0000-000000000000")).status_code, 404)
        self.assertEqual(self.reader().post(url).status_code, 405)

    def test_trashed_documents_are_not_found(self):
        page = self.upload(b"<p>Page</p>")
        self.assertEqual(self.client.delete(f"/api/documents/{page['id']}/").status_code, 204)
        self.assertEqual(self.reader().get(self.reading_url(page["id"], page["current_version"]["id"])).status_code, 404)

    def test_a_changed_file_fails_the_integrity_check(self):
        page = self.upload(b"<p>Page</p>")
        version = Version.objects.get(pk=page["current_version"]["id"])
        (self.storage / version.path).write_bytes(b"<p>Tampered</p>")
        response = self.reader().get(self.reading_url(page["id"], version.pk))
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("Tampered", response.content.decode())
