import json
import tempfile
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TransactionTestCase, override_settings

from documents.models import Document, DocumentImage, DocumentVideo, PendingDocumentDeletion, Version
from users.models import User


class SystemStatusTests(TransactionTestCase):
    """P4e: the Admin system status report."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.storage = Path(temporary.name)
        settings = override_settings(DOCUMENT_STORAGE=str(self.storage), EMAIL_HOST="", MFA_ENCRYPTION_KEY=None)
        settings.enable()
        self.addCleanup(settings.disable)
        self.admin = User.objects.create_user("admin", "admin@example.test", role=User.Role.ADMIN)
        self.editor = User.objects.create_user("editor", "editor@example.test", role=User.Role.EDITOR)
        self.viewer = User.objects.create_user("reader", "reader@example.test")
        User.objects.create_user("invitee", "invitee@example.test", is_active=False, pending_activation=True)
        self.client.force_login(self.admin)

    def report(self):
        response = self.client.get("/api/admin/system/")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn("no-store", response["Cache-Control"])
        return response.json()

    def test_only_admins(self):
        self.assertEqual(Client().get("/api/admin/system/").status_code, 403)
        for user in (self.viewer, self.editor):
            client = Client()
            client.force_login(user)
            self.assertEqual(client.get("/api/admin/system/").status_code, 403)

    def test_counts_jobs_flags_and_no_paths_or_secrets(self):
        editor = Client()
        editor.force_login(self.editor)
        ids = [editor.post("/api/documents/", {"file": SimpleUploadedFile("a.md", content)}).json()["id"]
               for content in (b"first", b"second!")]
        editor.delete(f"/api/documents/{ids[1]}/")
        Version.objects.filter(document_id=ids[0]).update(search_text=None)
        PendingDocumentDeletion.objects.create(document_id=ids[1])

        report = self.report()
        self.assertEqual(report["content"] | {}, {"documents": 1, "trashed": 1, "versions": 2, "published": 0,
                                                 "collections": 0, "tags": 0, "images": 0, "videos": 0,
                                                 "kinds": self.kinds(md=(1, 0))})
        self.assertEqual(report["storage"]["versions_bytes"], len(b"first") + len(b"second!"))
        self.assertGreater(report["storage"]["database_bytes"], 0)
        self.assertGreater(report["storage"]["disk"]["total_bytes"], 0)
        self.assertEqual(report["members"] | {}, {
            "total": 4, "active": 3, "pending": 1, "disabled": 0,
            "by_role": {"admin": 1, "editor": 1, "viewer": 2}, "active_admins": 1, "mfa_enabled": 0,
        })
        self.assertEqual(report["jobs"]["pending_deletions"], 1)
        self.assertIsNotNone(report["jobs"]["oldest_pending_deletion"])
        self.assertEqual(report["jobs"]["unindexed_documents"], 1)
        self.assertEqual(report["config"]["smtp"], False)
        self.assertEqual(report["config"]["https"], False)
        keys = {note["key"] for note in report["warnings"]}
        self.assertEqual(keys, {"pending_deletions", "unindexed", "single_admin", "smtp"})
        dumped = json.dumps(report)
        for leak in (str(self.storage), "SECRET", "secret", "/var/lib", "@example.test"):
            self.assertNotIn(leak, dumped)

    @staticmethod
    def kinds(**some):
        return {kind: dict(zip(("documents", "published"), some.get(kind, (0, 0)), strict=True))
                for kind in ("md", "html", "pdf", "gallery", "mistakes", "links")}

    def test_every_document_counts_as_one_kind(self):
        def add(name, presentation="article", published=False, trashed=False):
            row = self.client.post("/api/documents/", {"file": SimpleUploadedFile(name, f"<p>{name}</p>".encode())}).json()
            document = Document.objects.get(pk=row["id"])
            if published:
                response = self.client.post(f"/api/documents/{document.pk}/publication/", {
                    "title": document.title, "version": str(document.current_version_id)}, content_type="application/json")
                self.assertIn(response.status_code, (200, 201), response.content)
            Document.objects.filter(pk=document.pk).update(presentation=presentation, is_trashed=trashed)

        add("a.md", published=True)
        add("b.md", published=True)
        add("c.md")
        add("gone.md", published=True, trashed=True)
        add("album.md", presentation="gallery", published=True)
        add("album2.md", presentation="gallery")
        add("wrong.md", presentation="mistakes")
        add("links.md", presentation="links")
        add("page.html", published=True)
        content = self.report()["content"]
        self.assertEqual(content["kinds"], self.kinds(md=(3, 2), gallery=(2, 1), mistakes=(1, 0), links=(1, 0), html=(1, 1)))
        self.assertEqual(sum(kind["documents"] for kind in content["kinds"].values()), content["documents"])
        self.assertEqual(sum(kind["published"] for kind in content["kinds"].values()), content["published"])

    def test_pictures_and_videos_are_counted_without_the_trash_but_their_bytes_with_it(self):
        for name, trashed in (("kept", False), ("gone", True)):
            document = Document.objects.create(title=name, format="md", is_trashed=trashed)
            DocumentImage.objects.create(document=document, sha256="0" * 64, format="png", width=1, height=1, size=10)
            DocumentVideo.objects.create(document=document, sha256="0" * 64, format="mp4", size=100)
        report = self.report()
        self.assertEqual((report["content"]["images"], report["content"]["videos"]), (1, 1))
        self.assertEqual((report["storage"]["images_bytes"], report["storage"]["videos_bytes"]), (20, 200))

    def test_https_without_mfa_key_is_flagged(self):
        with override_settings(PUBLIC_ORIGIN="https://hub.example.test", EMAIL_HOST="smtp.example.test"):
            keys = {note["key"] for note in self.report()["warnings"]}
        self.assertIn("mfa_key", keys)
        self.assertNotIn("smtp", keys)
