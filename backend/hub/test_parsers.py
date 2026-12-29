"""Input nobody means to send must be answered with a 400, never a 500."""
import bz2

from django.core.cache import cache
from django.test import Client, TestCase

from documents.models import SiteSettings
from users.models import User

JSON = "application/json"


class OddInputTests(TestCase):
    def setUp(self):
        cache.clear()
        self.admin = User.objects.create_user("admin", "admin@example.test", role=User.Role.ADMIN)
        self.client = Client(raise_request_exception=False)
        self.client.force_login(self.admin)

    def patch_me(self, body, content_type=JSON):
        return self.client.generic("PATCH", "/api/auth/me", body, content_type=content_type)

    def test_only_json_objects_are_taken(self):
        for body in ("[]", "[1]", '"x"', "1", "null", "{", "[" * 100_000):
            response = self.patch_me(body)
            self.assertEqual(response.status_code, 400, body[:20])
            self.assertIn("detail", response.json())
        self.assertEqual(self.patch_me('{"display_name": "Ada 😀"}').status_code, 200)

    def test_half_characters_are_refused(self):
        self.assertEqual(self.patch_me(r'{"display_name": "\ud800"}').status_code, 400)
        self.assertEqual(self.client.post("/api/categories/", r'{"name": "a", "parent": "\ud800"}', content_type=JSON).status_code, 400)

    def test_a_compressed_body_is_not_unpacked(self):
        """CVE-2026-114136: the charset may only name a way to write text."""
        response = self.patch_me(bz2.compress(b'{"display_name": "Ada"}'), f"{JSON}; charset=bz2_codec")
        self.assertIn(response.status_code, (400, 415))
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.display_name, "")

    def test_odd_queries(self):
        self.assertEqual(self.client.get("/api/users/?q=a%00b").status_code, 200)
        self.assertEqual(self.client.get("/api/faces/unnamed/?offset=99999999999999999999").status_code, 200)

    def test_a_limit_too_big_to_store(self):
        response = self.client.put("/api/admin/storage/", {"limit": 10**30}, content_type=JSON)
        self.assertEqual(response.status_code, 400)
        self.assertIsNone(SiteSettings.current().storage_limit)
