"""The mistake notebook: what it does, who may do it, and that the rest of the site leaves its photos alone."""
from datetime import timedelta
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.models import F
from django.utils import timezone

from documents import images, linkcheck, quota
from documents.maintenance import STEPS
from documents.models import Document, DocumentImage, SiteSettings
from documents.test_images import ImageFixture, picture
from faces.api import progress
from faces.service import waiting
from messaging import uploads
from users.models import AuditLog

from . import services
from .models import MistakeItem, MistakeSettings

JSON = {"content_type": "application/json"}
LONG_AGO = timedelta(days=3)


class NotebookFixture(ImageFixture):
    def setUp(self):
        super().setUp()
        self.switch(True)
        self.reader = self.as_user(self.viewer)
        self.book = self.notebook("第二次段考錯題")
        self.shade = 0

    def switch(self, on):
        MistakeSettings.objects.update_or_create(pk=1, defaults={"enabled": on})

    def notebook(self, title, **more):
        response = self.client.post("/api/mistakes/books/", {"title": title, **more}, **JSON)
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()["id"]

    def photo(self):
        """Different every time."""
        self.shade += 1
        return picture(color=(self.shade, 0, 0))

    def send(self, data=None, book=None, client=None, **fields):
        return (client or self.client).post(
            f"/api/mistakes/books/{book or self.book}/items/", {"file": SimpleUploadedFile("q.png", data or self.photo()), **fields})

    def add(self, data=None, book=None, **fields):
        response = self.send(data, book, **fields)
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()

    def change(self, item, client=None, **fields):
        return (client or self.client).patch(f"/api/mistakes/items/{item['id']}/", fields, **JSON)

    def learn(self, item, value=True, client=None):
        return (client or self.client).put(f"/api/mistakes/items/{item['id']}/learned/", {"learned": value}, **JSON)

    def remove(self, item, client=None):
        return (client or self.client).delete(f"/api/mistakes/items/{item['id']}/")

    def restore(self, item, client=None):
        return (client or self.client).post(f"/api/mistakes/items/{item['id']}/restore/")

    def order(self, *items, client=None):
        return (client or self.client).put(f"/api/mistakes/books/{self.book}/order/", {"items": [item["id"] for item in items]}, **JSON)

    def opened(self, client=None, book=None):
        return (client or self.client).get(f"/api/mistakes/books/{book or self.book}/").json()

    def numbers(self):
        return {row["id"]: row["number"] for row in self.opened()["items"]}

    def find(self, **query):
        return self.client.get("/api/mistakes/find/", query).json()

    def age(self):
        """As if everything had been uploaded, and removed, days ago."""
        DocumentImage.objects.update(uploaded_at=timezone.now() - LONG_AGO)
        MistakeItem.objects.exclude(deleted_at=None).update(deleted_at=timezone.now() - LONG_AGO)

    def maintain(self):
        for _, step in STEPS:
            step()


class NotebookTests(NotebookFixture):
    def test_a_notebook_is_a_document(self):
        document = Document.objects.get(pk=self.book)
        self.assertEqual((document.presentation, document.format, document.current_version.number), ("mistakes", "md", 1))
        self.add()
        rows = {row["title"]: row for row in self.client.get("/api/documents/").json()["results"]}
        self.assertEqual(rows["第二次段考錯題"]["question_count"], 1)
        self.assertNotIn("question_count", rows["doc"])

    def test_questions_are_numbered_in_the_order_added(self):
        first = self.add(stars=4, reason="concept", note="頂點是 +3")
        second = self.add()
        self.assertEqual((first["number"], first["stars"], first["reason"], first["note"], first["learned"]), (1, 4, "concept", "頂點是 +3", False))
        self.assertEqual((second["number"], second["stars"], second["reason"], second["note"]), (2, 0, "", ""))
        self.assertEqual([row["id"] for row in self.opened()["items"]], [first["id"], second["id"]])
        self.assertEqual(self.client.get(second["image"]["url"]).status_code, 200)

    def test_bad_values_store_nothing(self):
        for fields in ({"stars": 6}, {"stars": -1}, {"reason": "lazy"}, {"note": "字" * 5001}):
            with self.subTest(fields):
                self.assertEqual(self.send(**fields).status_code, 400)
        self.assertEqual(self.send(b"not a picture").status_code, 400)
        self.assertEqual(self.client.post(f"/api/mistakes/books/{self.book}/items/").status_code, 400)
        self.assertFalse(DocumentImage.objects.exists())
        self.assertFalse(MistakeItem.objects.exists())

    def test_one_bad_photo_leaves_the_others(self):
        codes = [self.send(b"broken" if index == 7 else None).status_code for index in range(20)]
        self.assertEqual((codes.count(201), codes[7]), (19, 400))
        self.assertEqual(self.add()["number"], 20)

    def test_the_same_photo_twice_is_refused(self):
        data = self.photo()
        self.add()
        first = self.add(data)
        response = self.send(data)
        self.assertEqual(response.status_code, 409)
        self.assertIn("第 2 題", response.json()["detail"])
        self.add(data, self.notebook("另一份"))  # another notebook may have it
        self.remove(first)
        again = self.add(data)
        self.assertEqual(self.restore(first).status_code, 409)
        self.remove(again)
        self.assertEqual(self.restore(first).status_code, 200)

    def test_full_notebook(self):
        first = self.add()
        with patch.object(services, "MAX_ITEMS", 1):
            self.assertEqual(self.send().status_code, 400)
            self.assertEqual(DocumentImage.objects.count(), 1)
            self.remove(first)
            self.add()
            self.assertEqual(self.restore(first).status_code, 400)

    def test_marks_and_rotation(self):
        item = self.add()
        body = self.change(item, stars=5, reason="careless", rotation=90).json()
        self.assertEqual((body["stars"], body["reason"], body["rotation"], body["note_revision"]), (5, "careless", 90, 0))
        self.assertEqual(self.change(item, stars=0, reason="").json()["stars"], 0)
        for bad in ({"stars": 6}, {"rotation": 45}, {"reason": "x"}, {"note": "沒有版本"}):
            self.assertEqual(self.change(item, **bad).status_code, 400, bad)
        self.assertFalse(self.change(item, learned=True).json()["learned"])  # has its own address
        self.assertTrue(self.learn(item).json()["learned"])
        self.assertFalse(self.learn(item, False).json()["learned"])

    def test_a_note_written_by_two_people_is_not_overwritten(self):
        item = self.add()
        self.assertEqual(self.change(item, note="甲", note_revision=0).json()["note_revision"], 1)
        self.change(item, stars=3)  # marks do not get in the way of a note
        response = self.change(item, note="乙", note_revision=0, stars=1)
        self.assertEqual(response.status_code, 409)
        self.assertEqual((response.json()["item"]["note"], response.json()["item"]["note_revision"]), ("甲", 1))
        row = MistakeItem.objects.get()
        self.assertEqual((row.note, row.stars), ("甲", 3))
        self.assertEqual(self.change(item, note="乙", note_revision=1).json()["note"], "乙")
        # Sending what is already there, such as a retry, is not a conflict.
        self.assertEqual(self.change(item, note="乙", note_revision=1).status_code, 200)

    def test_order(self):
        a, b, c = self.add(), self.add(), self.add()
        self.assertEqual(self.order(c, a, b).status_code, 204)
        self.assertEqual(self.numbers(), {c["id"]: 1, a["id"]: 2, b["id"]: 3})
        for wrong in ((a, b), (a, b, b), (a, b, c, c)):
            self.assertEqual(self.order(*wrong).status_code, 409)
        self.assertEqual(self.add()["number"], 4)

    def test_remove_and_undo(self):
        a, b, c = self.add(), self.add(), self.add()
        self.assertEqual(self.remove(b).status_code, 204)
        self.assertEqual(self.numbers(), {a["id"]: 1, c["id"]: 2})
        self.assertEqual([row["id"] for row in self.opened()["removed"]], [b["id"]])
        for response in (self.remove(b), self.change(b, stars=1), self.learn(b), self.client.get(f"/api/mistakes/items/{b['id']}/")):
            self.assertEqual(response.status_code, 404)
        self.assertEqual(self.restore(b).json()["number"], 2)
        self.assertEqual(self.numbers(), {a["id"]: 1, b["id"]: 2, c["id"]: 3})
        self.assertEqual(self.restore(b).status_code, 404)

    def test_another_photo_for_a_question(self):
        data = self.photo()
        other, item = self.add(data), self.add(rotation=0, note="留著")
        self.change(item, rotation=180)
        address = f"/api/mistakes/items/{item['id']}/photo/"
        self.assertEqual(self.client.post(address, {"file": SimpleUploadedFile("q.png", data)}).status_code, 409)
        body = self.client.post(address, {"file": SimpleUploadedFile("q.png", self.photo())}).json()
        self.assertNotIn(body["image"]["id"], (item["image"]["id"], other["image"]["id"]))
        self.assertEqual((body["rotation"], body["note"], body["number"]), (0, "留著", 2))
        self.age()
        self.maintain()
        self.assertFalse(DocumentImage.objects.filter(pk=item["image"]["id"]).exists())
        self.assertTrue(DocumentImage.objects.filter(pk=body["image"]["id"]).exists())

    def test_find(self):
        math = self.client.post("/api/categories/", {"name": "數學", "parent": None}, **JSON).json()["id"]
        sub = self.client.post("/api/categories/", {"name": "二次函數", "parent": math}, **JSON).json()["id"]
        deep = self.notebook("函數", category=sub)
        four = self.add(book=deep, stars=4, reason="concept", note="配方法 100%")
        five = self.add(book=deep, stars=5)
        loose = self.add(stars=3, note="時態")
        ids = lambda **query: [row["id"] for row in self.find(**query)["results"]]  # noqa: E731
        self.assertEqual(ids(), [five["id"], four["id"], loose["id"]])
        self.assertEqual(ids(category=math), [five["id"], four["id"]])
        self.assertEqual(ids(category="uncategorized"), [loose["id"]])
        self.assertEqual(ids(stars=5), [five["id"]])
        self.assertEqual(ids(reason="concept"), [four["id"]])
        self.assertEqual(ids(q="函數 配方"), [four["id"]])
        self.assertEqual(ids(q="0%"), [four["id"]])  # % is a plain character
        self.learn(five)
        self.assertEqual(ids(category=math, stars=4, unlearned=1), [four["id"]])
        row = self.find(q="配方")["results"][0]
        self.assertEqual((row["number"], row["title"], row["category_name"]), (1, "函數", "二次函數"))
        self.remove(four)
        self.client.delete(f"/api/documents/{self.book}/")
        self.assertEqual(ids(), [five["id"]])
        self.assertEqual(self.client.get("/api/mistakes/find/", {"stars": 9}).status_code, 400)


class PermissionTests(NotebookFixture):
    def test_viewers_read_and_mark_learned_only(self):
        item, other = self.add(), self.add()
        gone = self.add()
        self.remove(gone)
        body = self.opened(self.reader)
        self.assertEqual(len(body["items"]), 2)
        self.assertNotIn("removed", body)
        self.assertEqual(self.reader.get(item["image"]["url"]).status_code, 200)
        self.assertTrue(self.learn(item, client=self.reader).json()["learned"])
        upload = {"file": SimpleUploadedFile("q.png", self.photo())}
        for response in (
            self.send(client=self.reader), self.change(item, self.reader, stars=1),
            self.change(item, self.reader, note="x", note_revision=0), self.remove(item, self.reader),
            self.restore(gone, self.reader), self.order(other, item, client=self.reader),
            self.reader.post(f"/api/mistakes/items/{item['id']}/photo/", upload),
            self.reader.post("/api/mistakes/books/", {"title": "x"}, **JSON),
            self.reader.put("/api/admin/mistakes/", {"enabled": False}, **JSON),
        ):
            self.assertEqual(response.status_code, 403)
        row = MistakeItem.objects.get(pk=item["id"])
        self.assertEqual((row.stars, row.note, row.deleted_at), (0, "", None))

    def test_visitors_get_nothing(self):
        item, visitor = self.add(), self.as_user()
        for address in ("/api/mistakes/", "/api/mistakes/find/", f"/api/mistakes/books/{self.book}/", f"/api/mistakes/items/{item['id']}/"):
            self.assertEqual(visitor.get(address).status_code, 403)
        self.assertEqual(self.learn(item, client=visitor).status_code, 403)
        for address in (item["image"]["url"], item["image"]["thumb"]):
            self.assertEqual(visitor.get(address).status_code, 404)

    def test_notebooks_in_the_trash(self):
        item = self.add()
        self.client.delete(f"/api/documents/{self.book}/")
        self.assertEqual(self.client.get(f"/api/mistakes/books/{self.book}/").status_code, 404)
        self.assertEqual((self.learn(item).status_code, self.change(item, stars=1).status_code, self.send().status_code), (404, 404, 404))
        self.age()
        self.maintain()
        self.assertEqual([row["presentation"] for row in self.client.get("/api/trash/").json()["results"]], ["mistakes"])
        self.assertEqual(self.client.post(f"/api/trash/{self.book}/restore/").status_code, 200)
        self.assertEqual(self.numbers(), {item["id"]: 1})
        self.assertEqual(self.client.get(item["image"]["url"]).status_code, 200)

    def test_deleted_for_good(self):
        item = self.add()
        self.remove(self.add())
        path = self.storage / DocumentImage.objects.get(pk=item["image"]["id"]).path
        self.assertTrue(path.is_file())
        self.client.delete(f"/api/documents/{self.book}/")
        response = self.admin_client.post(f"/api/trash/{self.book}/delete/", {"title": "第二次段考錯題", "confirm": True}, **JSON)
        self.assertEqual(response.status_code, 204, response.content)
        self.assertFalse(MistakeItem.objects.exists())
        self.assertFalse(path.exists())


class SwitchTests(NotebookFixture):
    def test_off_from_the_start(self):
        MistakeSettings.objects.all().delete()
        self.assertFalse(self.client.get("/api/mistakes/").json()["enabled"])
        self.assertEqual(self.client.post("/api/mistakes/books/", {"title": "x"}, **JSON).status_code, 404)
        self.assertEqual(self.client.get("/api/mistakes/find/").status_code, 404)

    def test_admins_switch_it(self):
        self.assertEqual(self.client.put("/api/admin/mistakes/", {"enabled": False}, **JSON).status_code, 403)
        self.assertEqual(self.admin_client.put("/api/admin/mistakes/", {"enabled": False}, **JSON).json(), {"enabled": False})
        self.admin_client.put("/api/admin/mistakes/", {"enabled": False}, **JSON)
        self.assertEqual(AuditLog.objects.get(action="mistake_settings_updated").metadata, {"mistakes": {"from": True, "to": False}})
        feed = self.admin_client.get("/api/admin/audit/").json()["results"]
        self.assertIn({"mistakes": {"from": True, "to": False}}, [row["detail"] for row in feed])

    def test_off_hides_everything_and_keeps_it(self):
        category = self.client.post("/api/categories/", {"name": "數學", "parent": None}, **JSON).json()["id"]
        self.client.patch(f"/api/documents/{self.book}/", {"category": category}, **JSON)
        item = self.add(note="配方法")
        self.client.post(f"/api/documents/{self.book}/view/")
        version = self.current(self.book)
        self.switch(False)
        for address in (
            f"/api/mistakes/books/{self.book}/", f"/api/mistakes/items/{item['id']}/", f"/api/documents/{self.book}/",
            f"/api/documents/{self.book}/versions/{version}/", f"/api/documents/{self.book}/download/",
            f"/api/read/articles/{self.book}/", item["image"]["url"], item["image"]["thumb"],
        ):
            self.assertEqual(self.client.get(address).status_code, 404, address)
        self.assertEqual((self.send().status_code, self.learn(item).status_code, self.change(item, stars=1).status_code,
                          self.remove(item).status_code), (404, 404, 404, 404))
        for address in ("/api/documents/", "/api/documents/?q=配方法", "/api/me/recent/", "/api/activity/", "/api/read/nav/", "/api/read/articles/",
                        f"/api/documents/resolve/?ids={self.book}"):
            self.assertNotContains(self.client.get(address), "第二次段考錯題")
        self.assertEqual(self.client.get("/api/categories/").json()[0]["document_count"], 0)
        self.age()
        self.maintain()
        self.switch(True)
        self.assertEqual(self.opened()["items"][0]["note"], "配方法")
        self.assertEqual(self.client.get(item["image"]["url"]).status_code, 200)
        self.assertEqual(self.client.get("/api/categories/").json()[0]["document_count"], 1)


class RestOfTheSiteTests(NotebookFixture):
    """MISTAKES_PLAN.md, 現有功能要配合的地方."""

    def test_the_cleanup_leaves_photos_of_questions(self):
        kept, removed = self.add(), self.add()
        unused = self.uploaded(self.photo(), self.book)
        self.remove(removed)
        DocumentImage.objects.update(uploaded_at=timezone.now() - LONG_AGO)
        self.maintain()  # removed a moment ago: still able to come back
        self.assertFalse(DocumentImage.objects.filter(pk=unused["id"]).exists())
        self.assertEqual(self.restore(removed).status_code, 200)
        self.assertEqual(self.client.get(removed["image"]["url"]).status_code, 200)
        self.remove(removed)
        self.age()
        self.assertEqual(images.collect_unused_images(dry_run=True)[0], 0)
        self.assertEqual(MistakeItem.objects.count(), 2)  # a dry run changes nothing
        self.maintain()
        self.assertEqual([str(pk) for pk in DocumentImage.objects.values_list("pk", flat=True)], [kept["image"]["id"]])
        self.assertEqual(self.client.get(kept["image"]["url"]).status_code, 200)
        self.assertEqual(self.restore(removed).status_code, 404)

    def test_never_public(self):
        item = self.add()
        for version in (self.current(self.book),):
            response = self.admin_client.post(f"/api/documents/{self.book}/publication/", {"version": version, "title": "第二次段考錯題"}, **JSON)
            self.assertEqual(response.status_code, 400)
        self.client.patch(f"/api/documents/{self.book}/", {"cover_image": item["image"]["id"]}, **JSON)
        self.assertEqual(self.as_user().get(item["image"]["url"]).status_code, 404)
        self.assertEqual(self.as_user().get(f"/api/public/articles/{self.book}/").status_code, 404)

    def test_stays_a_notebook_without_an_editor(self):
        edit = {"file": SimpleUploadedFile("a.md", b"# x"), "base_version": self.current(self.book)}
        self.assertEqual(self.client.post(f"/api/documents/{self.book}/markdown/", edit).status_code, 400)
        upload = {"file": SimpleUploadedFile("a.md", b"# x")}
        self.assertEqual(self.client.post(f"/api/documents/{self.book}/versions/", upload).status_code, 400)
        for document, kind in ((self.book, "article"), (self.book, "gallery"), (self.doc, "mistakes")):
            self.assertEqual(self.client.patch(f"/api/documents/{document}/", {"presentation": kind}, **JSON).status_code, 400)
        # Saving its settings with what it already is, is fine.
        response = self.client.patch(f"/api/documents/{self.book}/", {"title": "新名字", "presentation": "mistakes"}, **JSON)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Document.objects.filter(pk=self.book, current_version__number=F("current_version__number")).count(), 1)

    def test_faces_skip_photos_of_questions(self):
        self.add()
        self.assertIsNone(waiting())
        self.assertEqual(progress()["images"], 0)
        other = self.uploaded(self.photo())
        self.assertEqual(str(waiting().pk), other["id"])

    def test_storage_counts_them_as_in_use(self):
        kept, removed = self.add(), self.add()
        self.remove(removed)
        parts = quota.usage()["images"]
        self.assertEqual((parts["current"], parts["unused"]), (kept_size(kept) + kept_size(removed), 0))
        self.assertEqual(linkcheck.scan()["storage"]["unused"]["images"], 0)
        self.assertEqual(linkcheck.scan()["summary"]["broken"], 0)
        self.client.delete(f"/api/documents/{self.book}/")
        self.assertEqual(quota.usage()["images"]["current"], 0)

    def test_the_storage_limit_applies(self):
        SiteSettings.objects.update_or_create(pk=1, defaults={"storage_limit": 1})
        self.assertEqual(self.send().status_code, 413)
        self.assertFalse(MistakeItem.objects.exists())

    def test_search_reads_the_notes(self):
        self.add(note="頂點的 x 是 +3")
        gone = self.add(note="移除的祕密")
        self.remove(gone)
        for address in ("/api/documents/", "/api/read/articles/"):
            rows = self.client.get(address, {"q": "頂點"}).json()["results"]
            self.assertEqual(len(rows), 1, address)
            self.assertEqual(rows[0]["matches"], {"fields": ["body"], "snippets": ["頂點的 x 是 +3"]})
            self.assertEqual(self.client.get(address, {"q": "移除的祕密"}).json()["count"], 0)
        self.assertEqual(self.client.get("/api/documents/", {"q": "段考 頂點"}).json()["count"], 1)

    def test_the_reading_portal_tells_them_apart(self):
        self.add()
        self.remove(self.add())
        listed = {row["title"]: row for row in self.client.get("/api/read/articles/").json()["results"]}
        self.assertEqual((listed["第二次段考錯題"]["questions"], listed["第二次段考錯題"]["excerpt"]), (1, "錯題本 · 1 題"))
        self.assertTrue(all("questions" not in row for title, row in listed.items() if title != "第二次段考錯題"))
        found = {row["document_id"]: row.get("questions") for row in self.client.get("/api/read/nav/").json()["articles"]}
        self.assertEqual((found[self.book], found[self.doc]), (1, None))
        for kind in ("article", "album"):
            rows = self.client.get("/api/read/articles/", {"kind": kind}).json()["results"]
            self.assertNotIn(self.book, [row["document_id"] for row in rows])
        self.assertEqual(self.client.get(f"/api/read/articles/{self.book}/").json()["presentation"], "mistakes")

    def test_telegram_does_not_offer_them_as_albums(self):
        self.client.patch(f"/api/documents/{self.doc}/", {"presentation": "gallery"}, **JSON)
        self.assertEqual([str(album.pk) for album in uploads.albums()], [self.doc])
        self.assertIsNone(uploads.usable(Document.objects.get(pk=self.book)))


def kept_size(item):
    return DocumentImage.objects.get(pk=item["image"]["id"]).size
