from django.test import override_settings

from documents.models import Document
from users.models import AuditLog

from .models import Face, FaceJob, FaceRejection, Person
from .tests import FaceFixture, found, like

API = "/api/faces/"


@override_settings(ALLAUTH_TRUSTED_CLIENT_IP_HEADER=None)
class PeopleApiTests(FaceFixture):
    def setUp(self):
        super().setUp()
        self.api = self.as_user(self.admin)

    def post(self, path, data):
        return self.api.post(f"{API}{path}", data, content_type="application/json")

    def family(self):
        """Mom named on two pictures, dad on one with her, and a third picture of mom waiting for a decision."""
        (mom1,) = self.look(found(like("mom")))
        mom2, dad1 = self.look(found(like("mom")), found(like("dad"), box=(0.5, 0.1, 0.3, 0.4)))
        mom = self.person("媽媽", mom1, mom2)
        dad = self.person("爸爸", dad1)
        (mom3,) = self.look(found(like("mom")))
        return mom, dad, mom3

    def test_only_admins(self):
        mom, _, face = self.family()
        for user in (self.editor, self.viewer):
            client = self.as_user(user)
            for path in ("status/", "people/", f"people/{mom.pk}/", f"people/{mom.pk}/photos/", "unnamed/",
                         f"faces/{face.pk}/crop/"):
                self.assertEqual(client.get(f"{API}{path}").status_code, 403, path)
            response = client.post(f"{API}faces/", {"action": "ignore", "faces": [face.pk]}, content_type="application/json")
            self.assertEqual(response.status_code, 403)
        self.client.logout()
        self.assertIn(self.client.get(f"{API}people/").status_code, (401, 403))

    def test_overview_counts_people_and_pending(self):
        mom, dad, mom3 = self.family()
        self.look(found(like("stranger")))
        body = self.api.get(f"{API}people/").json()
        self.assertEqual((body["enabled"], body["pending"], body["unnamed"]), (True, 1, 1))
        rows = {row["name"]: row for row in body["people"]}
        self.assertEqual((rows["媽媽"]["photos"], rows["媽媽"]["pending"]), (2, 1))
        self.assertEqual(rows["爸爸"]["photos"], 1)
        self.assertEqual(body["people"][0]["name"], "媽媽")
        self.assertIsNotNone(rows["媽媽"]["cover"])
        self.assertEqual(self.api.get(f"{API}status/").json()["pending"], 1)

    def test_unnamed_faces_clearest_first_and_naming_them(self):
        small, clear = self.look(found(like("kid"), size=30), found(like("kid"), box=(0.5, 0.1, 0.3, 0.4)))
        body = self.api.get(f"{API}unnamed/").json()
        self.assertEqual([face["id"] for face in body["faces"]], [clear.pk, small.pk])
        self.assertEqual(body["faces"][1]["reason"], "太小")
        response = self.post("faces/", {"action": "name", "faces": [clear.pk], "name": "  小明 "})
        self.assertEqual(response.json()["person"]["name"], "小明")
        kid = Person.objects.get(name="小明")
        self.post("faces/", {"action": "name", "faces": [small.pk], "person": kid.pk})
        self.assertEqual(Face.objects.filter(person=kid, state="confirmed").count(), 2)
        self.assertEqual(self.post("faces/", {"action": "name", "faces": [clear.pk], "name": " "}).status_code, 400)
        self.post("faces/", {"action": "ignore", "faces": [small.pk]})
        small.refresh_from_db()
        self.assertEqual((small.state, small.person_id), ("ignored", None))

    def test_pending_confirm_and_reject(self):
        mom, _, mom3 = self.family()
        pending = self.api.get(f"{API}people/{mom.pk}/faces/").json()
        self.assertEqual([face["id"] for face in pending["faces"]], [mom3.pk])
        self.assertGreater(pending["faces"][0]["score"], 0.5)
        self.post("faces/", {"action": "reject", "faces": [mom3.pk], "person": mom.pk})
        self.assertTrue(FaceRejection.objects.filter(face=mom3, person=mom).exists())
        self.post("faces/", {"action": "confirm", "faces": [mom3.pk], "person": mom.pk})
        confirmed = self.api.get(f"{API}people/{mom.pk}/faces/?state=confirmed").json()
        self.assertEqual(confirmed["total"], 3)
        self.assertFalse(FaceRejection.objects.filter(face=mom3, person=mom).exists())

    def test_photos_together_and_dates(self):
        mom, dad, _ = self.family()
        body = self.api.get(f"{API}people/{mom.pk}/photos/").json()
        self.assertEqual(body["total"], 2)
        self.assertEqual(body["together"], [{"id": dad.pk, "name": "爸爸", "count": 1}])
        self.assertFalse(body["photos"][0]["taken"])
        both = self.api.get(f"{API}people/{mom.pk}/photos/?with={dad.pk}").json()
        self.assertEqual(both["total"], 1)
        self.assertEqual(self.api.get(f"{API}together/?people={mom.pk},{dad.pk}").json()["total"], 1)
        self.assertEqual(self.api.get(f"{API}together/?people={mom.pk}").status_code, 400)
        detail = self.api.get(f"{API}people/{mom.pk}/").json()
        self.assertEqual((detail["photos"], detail["confirmed"], detail["albums"], detail["pending"]), (2, 2, 1, 1))

    def test_trashed_documents_are_left_out(self):
        mom, dad, mom3 = self.family()
        Document.objects.filter(images__faces=mom3).update(is_trashed=True)
        self.assertEqual(self.api.get(f"{API}people/{mom.pk}/faces/").json()["total"], 0)
        self.assertEqual(self.api.get(f"{API}faces/{mom3.pk}/crop/").status_code, 404)
        self.assertEqual(self.api.get(f"{API}status/").json()["pending"], 0)

    def test_rename_hide_cover_merge_and_delete(self):
        mom, dad, _ = self.family()
        self.assertEqual(self.api.patch(f"{API}people/{dad.pk}/", {"name": "媽媽"}, content_type="application/json").status_code, 400)
        body = self.api.patch(f"{API}people/{dad.pk}/", {"name": "老爸", "hidden": True}, content_type="application/json").json()
        self.assertEqual((body["name"], body["hidden"]), ("老爸", True))
        self.assertNotIn("老爸", [row["name"] for row in self.api.get(f"{API}people/").json()["people"]])
        self.assertIn("老爸", [row["name"] for row in self.api.get(f"{API}people/?hidden=1").json()["people"]])
        other = Face.objects.filter(person=mom).order_by("-pk").first()
        self.assertEqual(self.api.patch(f"{API}people/{mom.pk}/", {"cover": other.pk}, content_type="application/json").json()["cover"], other.pk)
        dads_face = Face.objects.get(person=dad)
        self.assertEqual(self.api.patch(f"{API}people/{mom.pk}/", {"cover": dads_face.pk}, content_type="application/json").status_code, 400)
        merged = self.post(f"people/{dad.pk}/merge/", {"into": mom.pk}).json()
        self.assertEqual(merged["confirmed"], 3)
        self.assertFalse(Person.objects.filter(pk=dad.pk).exists())
        self.assertEqual(self.api.delete(f"{API}people/{mom.pk}/").status_code, 204)
        self.assertEqual(Face.objects.filter(state="confirmed").count(), 0)
        self.assertTrue(AuditLog.objects.filter(action="face_person_deleted").exists())

    def test_find_more_runs_as_a_job(self):
        mom, _, mom3 = self.family()
        (far,) = self.look(found(like("mom", noise=2.4)))
        response = self.post(f"people/{mom.pk}/similar/", {"threshold": 0.2})
        self.assertEqual(response.status_code, 202)
        job = response.json()
        self.assertEqual(job["status"], "pending")
        self.work(1)
        done = self.api.get(f"{API}jobs/{job['id']}/").json()
        self.assertEqual(done["status"], "done")
        ids = [face["id"] for face in done["faces"]]
        self.assertIn(mom3.pk, ids)
        self.assertIn(far.pk, ids)
        self.assertEqual(FaceJob.objects.get().threshold, 0.2)
        nobody = Person.objects.create(name="沒有臉")
        self.assertEqual(self.post(f"people/{nobody.pk}/similar/", {}).status_code, 400)

    def test_face_crop_is_a_small_square(self):
        from io import BytesIO

        from PIL import Image
        (face,) = self.look(found(like("mom")))
        response = self.api.get(f"{API}faces/{face.pk}/crop/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/webp")
        with Image.open(BytesIO(b"".join(response.streaming_content))) as crop:
            self.assertEqual(crop.width, crop.height)
