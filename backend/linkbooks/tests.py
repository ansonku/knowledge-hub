"""Link books: what they do, and that nobody but an admin can tell they exist."""
import re
import uuid
from datetime import timedelta
from unittest import TestCase as PlainTestCase
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import URLPattern, URLResolver, get_resolver
from django.utils import timezone

from documents.models import Category, Document, SiteSettings, Tag
from documents.services import active_documents
from documents.test_images import ImageFixture, picture
from users.models import AuditLog, User

from . import addresses, hooks, services
from .models import LinkGroup, LinkItem, LinkSettings

JSON = {"content_type": "application/json"}
SHORT = "https://claude.ai/artifact/JJZwu85foKMkyggSd5FtSe"
LONG = "https://claude.ai/code/artifact/8c1f4e2a-1234-4abc-9def-0123456789ab"


class AddressTests(PlainTestCase):
    def same(self, *urls):
        return len({addresses.key_of(url) for url in urls}) == 1

    def test_one_page_written_differently(self):
        self.assertTrue(self.same("https://Example.test/a/", "https://example.test/a", "https://example.test:443/a#part", "http://example.test:80/a"))

    def test_different_pages(self):
        for other in ("https://example.test/A", "https://example.test/a?x=1", "https://example.test:8443/a", "https://www.example.test/a",
                      "https://example.test/a#/route", "https://example.test/a#!route"):
            self.assertFalse(self.same("https://example.test/a", other), other)

    def test_claude_short_and_long_addresses_are_one_document(self):
        self.assertTrue(self.same(SHORT, LONG, LONG.upper().replace("HTTPS://CLAUDE.AI/CODE/ARTIFACT", "https://claude.ai/code/artifact"),
                                  SHORT + "#slide-2", SHORT + "?x=1", SHORT + "/", SHORT.replace("/artifact", "/code/artifact")))
        self.assertFalse(self.same(SHORT, "https://claude.ai/artifact/CA7i3cMSLUGmeYMWL1F8yM"))
        self.assertFalse(self.same(SHORT, SHORT.replace("claude.ai", "claude.example")))

    def test_claude_addresses_that_are_not_documents_stay_ordinary(self):
        for name in ("short", "0OIl0OIl0OIl0OIl0OIl", "z" * 22):
            self.assertFalse(self.same(f"https://claude.ai/artifact/{name}", f"https://claude.ai/code/artifact/{name}"), name)

    def test_only_plain_web_addresses(self):
        for url in ("https://example.test/a?b=c#d", "http://wiki/page", "http://192.0.2.7:8080/", "https://例子.test/頁", "HTTPS://EXAMPLE.TEST"):
            self.assertEqual(addresses.checked(f"  {url} "), url)
        for url in ("", "   ", "example.test", "javascript:alert(1)", "JavaScript:alert(1)", "java\nscript:alert(1)", "data:text/html,x",
                    "file:///etc/passwd", "ftp://example.test/", "//example.test/", "https://", "https:///a", "https://user:pw@example.test/",
                    "https://user@example.test/", "https://example.test/a b", "https://example.test/\\evil", "https://example.test:99999/",
                    "https://[bad/", "https://example.test/\x00", 'https://example.test/"', "https://example.test/" + "a" * 2000):
            with self.assertRaises(addresses.BadAddress, msg=url):
                addresses.checked(url)


class BookFixture(ImageFixture):
    def setUp(self):
        super().setUp()
        self.switch(True)
        self.reader = self.as_user(self.viewer)
        self.book = self.new_book("規格連結")
        self.counter = 0

    def switch(self, on):
        LinkSettings.objects.update_or_create(pk=1, defaults={"enabled": on})

    def new_book(self, title, **more):
        response = self.admin_client.post("/api/linkbooks/", {"title": title, **more}, **JSON)
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()["id"]

    def send(self, book=None, client=None, **fields):
        self.counter += 1
        values = {"url": f"https://example.test/{self.counter}", "title": f"連結 {self.counter}", **fields}
        return (client or self.admin_client).post(f"/api/linkbooks/{book or self.book}/items/", values, **JSON)

    def add(self, book=None, **fields):
        response = self.send(book, **fields)
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()

    def change(self, item, client=None, **fields):
        return (client or self.admin_client).patch(f"/api/linkbooks/items/{item['id']}/", fields, **JSON)

    def remove(self, item):
        response = self.admin_client.delete(f"/api/linkbooks/items/{item['id']}/")
        self.assertEqual(response.status_code, 204, response.content)

    def restore(self, item):
        return self.admin_client.post(f"/api/linkbooks/items/{item['id']}/restore/")

    def opened(self, book=None):
        response = self.admin_client.get(f"/api/linkbooks/{book or self.book}/")
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def titles(self, book=None):
        return [row["title"] for row in self.opened(book)["items"]]

    def groups(self, book=None):
        return [row["name"] for row in self.opened(book)["groups"]]

    def arrange(self, *rows, book=None):
        return self.admin_client.put(f"/api/linkbooks/{book or self.book}/groups/", {"groups": list(rows)}, **JSON)

    def later(self, **delta):
        return patch("django.utils.timezone.now", return_value=timezone.now() + timedelta(**delta))


class LinkTests(BookFixture):
    def test_adds_a_link(self):
        item = self.add(title="  報告\n  一 ", purpose=" 測試 結果 ", group="報告", starred=True)
        self.assertEqual((item["title"], item["purpose"], item["status"], item["starred"], item["revision"], item["previous"]),
                         ("報告 一", "測試 結果", "active", True, 0, []))
        self.assertEqual(item["created_at"], item["updated_at"])
        page = self.opened()
        self.assertEqual(page["items"], [item])
        self.assertEqual(page["groups"], [{"id": item["group"], "name": "報告"}])

    def test_refuses_bad_input(self):
        for fields, key in (({"url": "javascript:alert(1)"}, "url"), ({"url": "https://a:b@example.test/"}, "url"), ({"title": "  "}, "title"),
                            ({"status": "gone"}, "status"), ({"title": "a" * 241}, "title")):
            response = self.send(**fields)
            self.assertEqual(response.status_code, 400, fields)
            self.assertIn(key, response.json())
        self.assertEqual(LinkItem.objects.count(), 0)
        self.assertEqual(LinkGroup.objects.count(), 0)

    def test_an_address_is_kept_once_in_all_books(self):
        kept = self.add(url=SHORT, title="原本", group="報告")
        response = self.send(self.new_book("另一本"), url=LONG, group="新的")
        self.assertEqual(response.status_code, 409)
        body = response.json()
        self.assertEqual((body["code"], body["state"], body["item"]["id"], body["item"]["book"]), ("duplicate_link", "active", kept["id"], "規格連結"))
        self.assertEqual(body["item"]["group_name"], "報告")
        self.assertFalse(LinkGroup.objects.filter(name="新的").exists(), "a refused link leaves no group behind")

    def test_the_database_has_the_last_word_on_duplicates(self):
        """Two people adding one address at once: neither sees the other before saving."""
        kept = self.add(url=SHORT)
        real, calls = services.twin_of, []

        def blind_at_first(*args, **kwargs):
            calls.append(args)
            return None if len(calls) == 1 else real(*args, **kwargs)
        with patch.object(services, "twin_of", blind_at_first):
            response = self.send(url=LONG)
        self.assertEqual((response.status_code, response.json()["item"]["id"]), (409, kept["id"]))
        self.assertEqual(LinkItem.objects.count(), 1)

    def test_a_removed_link_is_offered_back(self):
        kept = self.add(url=SHORT, group="報告")
        self.remove(kept)
        self.assertEqual(self.groups(), [], "a group without links is not shown")
        response = self.send(url=LONG)
        self.assertEqual((response.status_code, response.json()["state"]), (409, "removed"))
        self.assertEqual(self.restore(kept).status_code, 200)
        self.assertEqual((self.titles(), self.groups()), ([kept["title"]], ["報告"]))

    def test_a_removed_link_goes_after_a_day(self):
        kept = self.add(url=SHORT, group="報告")
        self.remove(kept)
        self.assertEqual(len(self.opened()["removed"]), 1)
        with self.later(hours=25):
            self.assertEqual(self.opened()["removed"], [])
            self.assertEqual(self.restore(kept).status_code, 404)
            self.assertEqual(services.purge(), 1)
        self.assertEqual((LinkItem.objects.count(), LinkGroup.objects.count()), (0, 0))
        self.add(url=SHORT)

    def test_maintenance_clears_removed_links(self):
        from documents.images import collect_unused_images
        self.remove(self.add())
        with self.later(hours=25):
            collect_unused_images(dry_run=True)
            self.assertEqual(LinkItem.objects.count(), 1)
            collect_unused_images()
        self.assertEqual(LinkItem.objects.count(), 0)

    def test_restoring_does_not_make_a_pair(self):
        first, second = self.add(url=SHORT), self.add()
        self.remove(first)
        self.assertEqual(self.change(second, url=LONG, revision=0).status_code, 200)
        response = self.restore(first)
        self.assertEqual((response.status_code, response.json()["item"]["id"]), (409, second["id"]))
        self.assertEqual(len(self.opened()["removed"]), 1)

    def test_a_new_address_keeps_the_earlier_one(self):
        item = self.add(url="https://example.test/first")
        changed = self.change(item, url="https://example.test/second", revision=0).json()
        self.assertEqual([row["url"] for row in changed["previous"]], ["https://example.test/first"])
        # The earlier address leads to the link that replaced it, and may still be added by itself.
        found = self.admin_client.post(f"/api/linkbooks/{self.book}/check/", {"urls": ["https://example.test/first"]}, **JSON).json()["results"][0]
        self.assertEqual((found["state"], found["item"]["id"]), ("previous", item["id"]))
        # Going back swaps the two.
        back = self.change(item, url="https://example.test/first", revision=1).json()
        self.assertEqual([row["url"] for row in back["previous"]], ["https://example.test/second"])
        self.add(url="https://example.test/second")

    def test_writing_the_same_address_another_way_is_no_new_address(self):
        item = self.add(url=SHORT)
        changed = self.change(item, url=LONG, revision=0).json()
        self.assertEqual((changed["url"], changed["previous"]), (LONG, []))

    def test_an_address_cannot_change_to_one_that_is_kept(self):
        self.add(url=SHORT)
        other = self.add(url="https://example.test/other")
        self.assertEqual(self.change(other, url=LONG, revision=0).status_code, 409)
        row = self.opened()["items"][0]
        self.assertEqual((row["url"], row["previous"], row["revision"]), ("https://example.test/other", [], 0))

    def test_only_content_counts_as_an_update(self):
        item = self.add()
        with self.later(hours=1):
            same = self.change(item, starred=True, status="old", group="工具", title=item["title"]).json()
            self.assertEqual((same["updated_at"], same["revision"], same["starred"], same["status"]), (item["updated_at"], 0, True, "old"))
            changed = self.change(item, purpose="新的用途", revision=0).json()
        self.assertGreater(changed["updated_at"], item["updated_at"])
        self.assertEqual((changed["created_at"], changed["revision"]), (item["created_at"], 1))

    def test_two_people_editing_find_out(self):
        item = self.add(title="原本")
        self.assertEqual(self.change(item, title="先存的", revision=0).status_code, 200)
        for fields in ({"revision": 0}, {}):
            response = self.change(item, title="後存的", **fields)
            self.assertEqual((response.status_code, response.json()["code"], response.json()["item"]["title"]), (409, "link_changed", "先存的"))
        self.assertEqual(self.titles(), ["先存的"])

    def test_moving_to_another_book(self):
        other = self.new_book("另一本")
        self.add(other, group="報告")
        item = self.add(group="報告")
        moved = self.change(item, document=other).json()
        self.assertEqual((moved["document"], self.groups(), self.titles()), (other, [], []))
        self.assertEqual(self.groups(other), ["報告"], "the group of the same name takes it")
        self.assertEqual(len(self.opened(other)["items"]), 2)
        back = self.change(item, document=self.book, group="新的組").json()
        self.assertEqual((back["document"], self.groups()), (self.book, ["新的組"]))

    def test_cannot_move_to_something_that_is_not_an_open_book(self):
        item, other = self.add(), self.new_book("另一本")
        self.admin_client.delete(f"/api/documents/{other}/")
        for target in (self.doc, other, str(uuid.uuid4())):
            self.assertEqual(self.change(item, document=target).status_code, 404)

    def test_a_full_book(self):
        with patch.object(services, "MAX_ITEMS", 2):
            first = self.add()
            self.remove(first)
            self.add()
            self.add()
            self.assertEqual(self.send().status_code, 400)
            self.assertEqual(self.restore(first).status_code, 400)
            other = self.add(self.new_book("另一本"))
            self.assertEqual(self.change(other, document=self.book).status_code, 400)
        self.assertEqual(len(self.titles()), 2)


class GroupTests(BookFixture):
    def rows(self):
        return self.opened()["groups"]

    def test_names_ignore_case_and_spaces(self):
        self.add(group="Tools")
        self.add(group="  tools ")
        self.assertEqual(self.groups(), ["Tools"])

    def test_renames_and_reorders(self):
        for name in ("甲", "乙", "丙"):
            self.add(group=name)
        a, b, c = self.rows()
        response = self.arrange({"id": c["id"], "name": "丙"}, {"id": a["id"], "name": "乙"}, {"id": b["id"], "name": "甲"})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual([(row["id"], row["name"]) for row in self.rows()], [(c["id"], "丙"), (a["id"], "乙"), (b["id"], "甲")])

    def test_one_name_makes_one_group(self):
        self.add(group="報告")
        self.add(group="Report")
        first, second = self.rows()
        self.assertEqual(self.arrange({"id": first["id"], "name": "report"}, second).status_code, 200)
        self.assertEqual(self.groups(), ["report"])
        self.assertEqual({row["group"] for row in self.opened()["items"]}, {first["id"]})

    def test_a_group_waiting_for_a_removed_link_joins_in(self):
        gone = self.add(group="報告")
        self.add(group="工具")
        self.remove(gone)
        tools, = self.rows()
        self.assertEqual(self.arrange({"id": tools["id"], "name": "報告"}).status_code, 200)
        self.assertEqual(self.restore(gone).status_code, 200)
        self.assertEqual(self.groups(), ["報告"])

    def test_refuses_what_does_not_match(self):
        self.add(group="甲")
        self.add(group="乙")
        a, b = self.rows()
        for rows, code in (([a], 409), ([a, a], 409), ([a, b, {"id": str(uuid.uuid4()), "name": "丙"}], 409), ([a, {**b, "name": " "}], 400)):
            self.assertEqual(self.arrange(*rows).status_code, code, rows)
        self.assertEqual(self.groups(), ["甲", "乙"])

    def test_goes_with_its_last_link(self):
        item = self.add(group="甲")
        self.change(item, group="")
        self.assertEqual((self.groups(), LinkGroup.objects.count()), ([], 0))


class ManyTests(BookFixture):
    def change_all(self, *rows, client=None, **more):
        return (client or self.admin_client).post("/api/linkbooks/items/change/", {"items": list(rows), **more}, **JSON)

    def group_of(self, item, book=None):
        """The name of its group as people see it."""
        book = self.opened(book)
        names = {row["id"]: row["name"] for row in book["groups"]}
        return next(names.get(row["group"], "") for row in book["items"] if row["id"] == item["id"])

    def test_moves_links_to_a_group(self):
        one, two, three = self.add(group="報告"), self.add(), self.add()
        before = self.opened()
        response = self.change_all(*({"id": item["id"], "group": " 新的  組 "} for item in (one, two)))
        self.assertEqual((response.status_code, response.json()), (200, {"count": 2}))
        self.assertEqual([self.group_of(item) for item in (one, two, three)], ["新的 組", "新的 組", ""])
        self.assertEqual(self.groups(), ["新的 組"])  # 報告 went with its last link
        after = self.opened()
        self.assertEqual([(row["id"], row["updated_at"], row["revision"]) for row in after["items"]],
                         [(row["id"], row["updated_at"], row["revision"]) for row in before["items"]])
        self.assertEqual(after["document"]["updated_at"], before["document"]["updated_at"])
        self.assertEqual(self.change_all({"id": one["id"], "group": ""}).status_code, 200)
        self.assertEqual(self.group_of(one), "")

    def test_putting_back_gives_the_groups_their_places(self):
        items = [self.add(group=name) for name in ("甲", "乙", "丙")]
        self.change_all(*({"id": item["id"], "group": "新"} for item in items[:2]))
        self.assertEqual(self.groups(), ["丙", "新"])
        back = self.change_all(*({"id": item["id"], "group": name} for item, name in zip(items, ("甲", "乙"))), order=["甲", "乙", "丙"])
        self.assertEqual(back.status_code, 200, back.content)
        self.assertEqual(self.groups(), ["甲", "乙", "丙"])

    def test_changes_states(self):
        items = [self.add() for _ in range(3)]
        self.assertEqual(self.change_all(*({"id": item["id"], "status": "old"} for item in items[:2])).status_code, 200)
        self.assertEqual(sorted(row["status"] for row in self.opened()["items"]), ["active", "old", "old"])

    def test_moves_links_to_another_book_with_their_groups(self):
        other = self.new_book("工具")
        self.add(other, group="報告")
        one, two = self.add(group="報告"), self.add()
        self.assertEqual(self.change_all(*({"id": item["id"], "document": other} for item in (one, two))).status_code, 200)
        self.assertEqual((self.titles(), self.groups(), len(self.titles(other)), self.groups(other)), ([], [], 3, ["報告"]))
        self.assertEqual((self.group_of(one, other), self.group_of(two, other)), ("報告", ""))
        back = self.change_all({"id": one["id"], "document": self.book, "group": "報告"}, {"id": two["id"], "document": self.book, "group": ""}, order=["報告"])
        self.assertEqual(back.status_code, 200, back.content)
        self.assertEqual((len(self.titles()), self.groups(), len(self.titles(other))), (2, ["報告"], 1))

    def test_all_or_nothing(self):
        other, hidden = self.new_book("工具"), self.new_book("丟掉的")
        one, gone, lost = self.add(), self.add(), self.add(hidden)
        self.remove(gone)
        self.admin_client.delete(f"/api/documents/{hidden}/")
        for bad in (gone["id"], lost["id"], str(uuid.uuid4())):
            response = self.change_all({"id": one["id"], "group": "新"}, {"id": bad, "group": "新"})
            self.assertEqual((response.status_code, "還沒有改" in response.json()["detail"]), (409, True))
        for document in (hidden, str(uuid.uuid4())):
            self.assertEqual(self.change_all({"id": one["id"], "document": document}).status_code, 404)
        for rows in ([], [{"id": one["id"], "status": "nothing"}], [{"id": one["id"], "group": "x" * 41}], [{"id": one["id"]}, {"id": one["id"]}]):
            self.assertEqual(self.change_all(*rows).status_code, 400, rows)
        with patch.object(services, "MAX_ITEMS", 1):
            self.add(other)
            response = self.change_all({"id": one["id"], "document": other})
        self.assertEqual((response.status_code, response.json()["detail"]), (400, services.FULL))
        self.assertEqual((self.titles(), self.groups()), ([one["title"]], []))

    def many(self, action, *items, client=None):
        return (client or self.admin_client).post(f"/api/linkbooks/items/{action}/", {"ids": [item["id"] for item in items]}, **JSON)

    def test_removes_and_brings_back(self):
        one, two, three = self.add(group="甲"), self.add(group="乙"), self.add(group="丙")
        response = self.many("remove", one, two)
        self.assertEqual((response.status_code, response.json()), (200, {"count": 2}))
        self.assertEqual((self.titles(), self.groups(), len(self.opened()["removed"])), ([three["title"]], ["丙"], 2))
        response = self.many("restore", one, two)
        self.assertEqual((response.status_code, response.json()), (200, {"count": 2, "skipped": []}))
        self.assertEqual((len(self.titles()), self.groups(), self.opened()["removed"]), (3, ["甲", "乙", "丙"], []))
        self.assertEqual(self.many("restore", one).status_code, 409)

    def test_removes_all_or_none(self):
        one, gone = self.add(), self.add()
        self.remove(gone)
        self.assertEqual(self.many("remove", one, gone).status_code, 409)
        self.assertEqual(self.many("remove").status_code, 400)
        self.assertEqual(self.titles(), [one["title"]])

    def test_an_address_added_again_stays_as_it_is(self):
        first, other = self.add(url="https://example.test/same", title="較早的"), self.add()
        self.many("remove", first)
        with self.later(minutes=1):
            second = self.change_id(first, title="較晚的")
            self.many("remove", second, other)
        response = self.many("restore", first, second, other)
        self.assertEqual(response.json(), {"count": 2, "skipped": ["較早的"]})
        self.assertEqual(set(self.titles()), {"較晚的", other["title"]})
        self.assertEqual(self.many("restore", first).json(), {"count": 0, "skipped": ["較早的"]})

    def change_id(self, item, **fields):
        """Another link with the address of a removed one, as a connection or an import a day later may leave it."""
        old = LinkItem.objects.get(pk=item["id"])
        return {"id": str(LinkItem.objects.create(document=old.document, url=old.url, url_key=old.url_key, **fields).pk)}

    def test_bringing_back_needs_room_and_time(self):
        one, two = self.add(), self.add()
        self.many("remove", one)
        with patch.object(services, "MAX_ITEMS", 1):
            self.assertEqual(self.many("restore", one).json()["detail"], services.FULL)
        with self.later(hours=25):
            self.assertEqual(self.many("restore", one).status_code, 409)
        self.assertEqual(self.titles(), [two["title"]])

    def test_admins_only_and_while_books_are_on(self):
        one, gone = self.add(), self.add()
        self.remove(gone)
        calls = [lambda client: self.change_all({"id": one["id"], "group": "新"}, client=client), lambda client: self.many("remove", one, client=client),
                 lambda client: self.many("restore", gone, client=client)]
        for call in calls:
            for client in (self.client, self.reader, Client()):
                self.assertEqual(call(client).status_code, 404)
            self.switch(False)
            self.assertEqual(call(self.admin_client).status_code, 404)
            self.switch(True)
        self.assertEqual((self.titles(), self.groups()), ([one["title"]], []))


class ImportTests(BookFixture):
    def send_all(self, *items, book=None):
        return self.admin_client.post(f"/api/linkbooks/{book or self.book}/import/", {"items": list(items)}, **JSON)

    def test_keeps_the_order_that_was_pasted(self):
        rows = [{"url": f"https://example.test/p{i}", "title": f"第 {i} 個", "group": "報告" if i % 2 else ""} for i in range(70)]
        response = self.send_all(*rows)
        self.assertEqual((response.status_code, response.json()), (201, {"count": 70}))
        self.assertEqual(self.titles(), [row["title"] for row in rows])
        self.assertEqual(self.groups(), ["報告"])

    def test_all_or_nothing(self):
        self.add(url=SHORT)
        response = self.send_all({"url": "https://example.test/ok", "title": "可以", "group": "新的"}, {"url": LONG, "title": "存過"},
                                 {"url": "https://example.test/ok#x", "title": "重複"}, {"url": "javascript:x", "title": "壞的"},
                                 {"url": "https://example.test/no", "title": " "})
        self.assertEqual(response.status_code, 400)
        self.assertEqual([row["index"] for row in response.json()["items"]], ["1", "2", "3", "4"])
        self.assertEqual((LinkItem.objects.count(), LinkGroup.objects.count()), (1, 0))

    def test_limits(self):
        row = {"url": "https://example.test/x", "title": "x"}
        self.assertEqual(self.send_all(*[row] * (services.MAX_IMPORT + 1)).status_code, 400)
        self.assertEqual(self.send_all().status_code, 400)
        with patch.object(services, "MAX_ITEMS", 1):
            self.assertEqual(self.send_all(row, {**row, "url": "https://example.test/y"}).status_code, 400)

    def test_check_says_what_would_happen(self):
        kept, gone = self.add(url=SHORT), self.add(url="https://example.test/gone")
        self.remove(gone)
        shelved = self.new_book("收起來的")
        self.add(shelved, url="https://example.test/shelved")
        self.admin_client.delete(f"/api/documents/{shelved}/")
        response = self.admin_client.post(f"/api/linkbooks/{self.book}/check/", {"urls": [
            "https://example.test/new", "https://example.test/new/", LONG, "https://example.test/gone", "https://example.test/shelved", "沒有網址", ""]}, **JSON)
        rows = response.json()["results"]
        self.assertEqual([row["state"] for row in rows], ["new", "repeated", "active", "removed", "trashed", "invalid", "invalid"])
        self.assertEqual((rows[2]["item"]["id"], rows[4]["item"]["book"]), (kept["id"], "收起來的"))
        self.assertEqual(LinkItem.objects.count(), 3)


class BookTests(BookFixture):
    def test_is_a_document_to_admins(self):
        category = Category.objects.create(name="工作")
        self.admin_client.patch(f"/api/documents/{self.book}/", {"category": str(category.pk), "title": "改名"}, **JSON)
        self.add()
        self.add(status="old")
        row = next(row for row in self.admin_client.get("/api/documents/").json()["results"] if row["id"] == self.book)
        self.assertEqual((row["title"], row["presentation"], row["link_count"]), ("改名", "links", 1))
        self.assertEqual(self.admin_client.get("/api/categories/").json()[0]["document_count"], 1)
        self.assertEqual(self.admin_client.put(f"/api/documents/{self.book}/favorite/").status_code, 204)
        self.assertEqual(self.admin_client.post(f"/api/documents/{self.book}/view/").status_code, 204)
        self.assertEqual([row["id"] for row in self.admin_client.get("/api/me/recent/").json()["results"]], [self.book])
        self.assertIn("改名", self.admin_client.get("/api/activity/").content.decode())

    def test_the_trash_keeps_everything(self):
        item = self.add(url=SHORT, group="報告", starred=True)
        self.assertEqual(self.admin_client.delete(f"/api/documents/{self.book}/").status_code, 204)
        self.assertEqual(self.admin_client.get(f"/api/linkbooks/{self.book}/").status_code, 404)
        self.assertEqual(self.change(item, starred=False).status_code, 404)
        response = self.send(self.new_book("另一本"), url=LONG)
        self.assertEqual((response.status_code, response.json()["state"]), (409, "trashed"))
        self.assertEqual(self.admin_client.post(f"/api/trash/{self.book}/restore/").status_code, 200)
        self.assertEqual((self.opened()["items"], self.groups()), ([item], ["報告"]))

    def test_permanent_deletion_frees_the_addresses(self):
        self.add(url=SHORT, group="報告")
        self.admin_client.delete(f"/api/documents/{self.book}/")
        response = self.admin_client.post(f"/api/trash/{self.book}/delete/", {"title": "規格連結", "confirm": True}, **JSON)
        self.assertIn(response.status_code, (202, 204))
        self.assertEqual((LinkItem.objects.count(), LinkGroup.objects.count()), (0, 0))
        self.add(self.new_book("另一本"), url=LONG)

    def test_is_never_public_and_never_text(self):
        version = str(Document.objects.get(pk=self.book).current_version_id)
        publish = self.admin_client.post(f"/api/documents/{self.book}/publication/", {"version": version, "title": "規格連結"}, **JSON)
        self.assertEqual(publish.status_code, 400)
        edit = self.admin_client.post(f"/api/documents/{self.book}/markdown/", {"file": SimpleUploadedFile("a.md", b"x"), "base_version": version})
        self.assertEqual(edit.status_code, 404)
        for document, value in ((self.book, "article"), (self.book, "mistakes"), (self.doc, "links")):
            self.assertEqual(self.admin_client.patch(f"/api/documents/{document}/", {"presentation": value}, **JSON).status_code, 400, value)
        self.assertEqual(Document.objects.get(pk=self.book).versions.count(), 1)

    def test_the_shelf_lists_books_and_groups(self):
        self.add(group="報告")
        self.add(group="工具")
        other = self.new_book("另一本")
        self.admin_client.delete(f"/api/documents/{self.new_book('丟掉的')}/")
        self.assertEqual(self.admin_client.get("/api/linkbooks/shelf/").json()["books"],
                         [{"id": other, "title": "另一本", "groups": []}, {"id": self.book, "title": "規格連結", "groups": ["報告", "工具"]}])

    def test_search_finds_links(self):
        self.add(title="燒錄流程", purpose="步驟")
        self.add(title="舊的燒錄流程", status="old")
        self.add(title="別的", url="https://example.test/燒錄")
        find = lambda q: [row["title"] for row in self.admin_client.get("/api/linkbooks/search/", {"q": q}).json()["results"]]  # noqa: E731
        self.assertEqual(find("燒錄"), ["燒錄流程", "別的", "舊的燒錄流程"], "the title counts most, and links in use come first")
        self.assertEqual(find("燒錄 步驟"), ["燒錄流程"])
        self.assertEqual(len(find("規格連結")), 3, "the name of the book counts")
        self.assertEqual(find(" "), [])

    def test_search_within_a_collection(self):
        parent = Category.objects.create(name="工作")
        child = Category.objects.create(name="規格", parent=parent)
        self.add(title="燒錄一")
        self.add(self.new_book("裡面的", category=str(child.pk)), title="燒錄二")
        for category, expected in ((parent.pk, ["燒錄二"]), (child.pk, ["燒錄二"]), ("uncategorized", ["燒錄一"]), ("", ["燒錄二", "燒錄一"])):
            found = self.admin_client.get("/api/linkbooks/search/", {"q": "燒錄", "category": str(category)}).json()
            self.assertEqual(([row["title"] for row in found["results"]], found["count"]), (expected, len(expected)), category)
        self.assertEqual(self.admin_client.get("/api/linkbooks/search/", {"q": "a", "category": "x"}).status_code, 400)

    def test_the_switch(self):
        self.add()
        off = self.admin_client.put("/api/admin/linkbooks/", {"enabled": False}, **JSON)
        self.assertEqual(off.json(), {"enabled": False})
        self.assertEqual(self.admin_client.get("/api/linkbooks/").json()["enabled"], False)
        for path in (f"/api/linkbooks/{self.book}/", f"/api/documents/{self.book}/", "/api/linkbooks/search/?q=a", "/api/linkbooks/shelf/"):
            self.assertEqual(self.admin_client.get(path).status_code, 404, path)
        self.assertEqual(self.admin_client.post("/api/linkbooks/", {"title": "x"}, **JSON).status_code, 404)
        self.assertNotIn(self.book, self.admin_client.get("/api/documents/").content.decode())
        self.admin_client.put("/api/admin/linkbooks/", {"enabled": True}, **JSON)
        self.assertEqual(len(self.titles()), 1)
        self.assertEqual(AuditLog.objects.filter(action="linkbook_settings_updated").count(), 2)
        feed = self.admin_client.get("/api/admin/audit/").json()["results"]
        self.assertIn({"linkbooks": {"from": True, "to": False}}, [row["detail"] for row in feed])

    def test_is_off_until_an_admin_turns_it_on(self):
        LinkSettings.objects.all().delete()
        self.assertFalse(hooks.enabled())
        self.assertFalse(active_documents(self.admin).filter(pk=self.book).exists())


SECRETS = ("MarkOfTheBook", "MarkOfTheLink", "mark-of-the-address", "MarkOfTheGroup", "MarkOfThePurpose")


def routes(patterns, prefix=""):
    for entry in patterns:
        path = prefix + str(entry.pattern)
        if isinstance(entry, URLResolver):
            yield from routes(entry.url_patterns, path)
        elif isinstance(entry, URLPattern):
            yield path


class PictureTests(BookFixture):
    def test_pictures_of_a_book_are_for_admins_while_books_are_on(self):
        # Nothing adds pictures to a book today; should one ever have some, they are as hidden as the book.
        address = f"/api/images/{self.uploaded(picture())['id']}/"
        Document.objects.filter(pk=self.doc).update(presentation=hooks.BOOK)
        for path in (address, f"{address}thumb/"):
            self.assertEqual(self.admin_client.get(path).status_code, 200, path)
            for client in (self.client, self.reader, Client()):
                self.assertEqual(client.get(path).status_code, 404, path)
        self.switch(False)
        self.assertEqual(self.admin_client.get(address).status_code, 404)


class HiddenTests(BookFixture):
    """Editors, Viewers and visitors must not find out that a book exists."""

    def setUp(self):
        super().setUp()
        self.category, self.tag = Category.objects.create(name="工作"), Tag.objects.create(name="標籤")
        self.secret = self.new_book("MarkOfTheBook", category=str(self.category.pk), tags=[str(self.tag.pk)])
        self.item = self.add(self.secret, title="MarkOfTheLink", url="https://example.test/mark-of-the-address", group="MarkOfTheGroup",
                             purpose="MarkOfThePurpose")
        self.version = str(Document.objects.get(pk=self.secret).current_version_id)
        self.others = {"editor": self.client, "viewer": self.reader, "visitor": Client(raise_request_exception=False)}

    def paths(self, document=None, version=None):
        """Every address of the site that answers GET, about the secret book (or `document`) wherever it takes an id."""
        ids = {"document_id": document or self.secret, "version_id": version or self.version, "item_id": self.item["id"]}
        found = set()
        for route in routes(get_resolver().url_patterns):
            if route.startswith("admin/"):
                continue
            path = re.sub(r"<(?:\w+:)?(\w+)>", lambda match: str(ids.get(match[1], uuid.uuid4() if "uuid" in match[0] else 1)), route)
            path = re.sub(r"\(\?P<(\w+)>[^)]*\)", lambda match: str(ids.get(match[1], self.category.pk)), path)
            found.add("/" + re.sub(r"[\^$\\?]|\(\)", "", path))
        return sorted(found)

    def body(self, response):
        return (b"".join(response.streaming_content) if response.streaming else response.content).decode("utf-8", "replace")

    def assertHidden(self, name, path, response):
        body = self.body(response)
        for secret in (*SECRETS, *([] if self.secret in path else [self.secret])):
            self.assertNotIn(secret, body, f"{name} {path}")

    def test_no_address_of_the_site_tells(self):
        paths = self.paths()
        self.assertGreater(len(paths), 100)
        self.assertIn(f"/api/documents/{self.secret}/", paths)
        self.assertIn(f"/api/documents/{self.secret}/versions/{self.version}/download/", paths)
        self.assertIn(f"/api/linkbooks/items/{self.item['id']}/", paths)
        for name, client in self.others.items():
            for path in paths:
                with self.subTest(who=name, path=path):
                    self.assertHidden(name, path, client.get(path))

    def test_a_document_that_links_to_a_book_tells_nothing_about_it(self):
        """The writer's own words and the address are there for everybody; the title of the book is not."""
        text = f"# 筆記\n\n[看這裡](/app/docs/{self.secret}/)\n"
        linking = self.create(text, "linking.md")
        self.publish_as(linking)
        version = self.current(linking)
        for trashed in (False, True):
            if trashed:
                self.admin_client.delete(f"/api/documents/{self.secret}/")
            for name, client in self.others.items():
                for path in self.paths(linking, version):
                    with self.subTest(who=name, path=path, trashed=trashed):
                        body = self.body(client.get(path))
                        for secret in SECRETS:
                            self.assertNotIn(secret, body)
            self.assertIn("MarkOfTheBook", self.admin_client.get("/api/admin/broken-links/").content.decode())

    def publish_as(self, document):
        title = Document.objects.get(pk=document).title
        response = self.admin_client.post(f"/api/documents/{document}/publication/", {"version": self.current(document), "title": title}, **JSON)
        self.assertEqual(response.status_code, 200, response.content)

    def test_no_filter_or_search_tells(self):
        words = "MarkOfTheBook"
        for name, client in self.others.items():
            for path in (f"/api/documents/?q={words}", f"/api/documents/?q=MarkOfTheLink&category={self.category.pk}", "/api/documents/?visibility=private",
                         f"/api/documents/?tag={self.tag.pk}", f"/api/read/articles/?q={words}", f"/api/read/articles/?collection={self.category.pk}",
                         f"/api/public/articles/?q={words}", f"/api/documents/resolve/?ids={self.secret}", f"/api/documents/incoming-links/?ids={self.secret}",
                         f"/api/linkbooks/search/?q={words}", "/api/activity/?scope=all", "/api/me/recent/?limit=50"):
                with self.subTest(who=name, path=path):
                    response = client.get(path)
                    body = self.body(response)
                    self.assertNotIn(words, body)
                    if response.status_code == 200 and "count" in response.json():
                        self.assertEqual(response.json()["count"], 1 if path.endswith("visibility=private") else 0, path)
                    if "resolve" in path and response.status_code == 200:
                        self.assertIn("missing", body)

    def test_counts_leave_books_out(self):
        for client in (self.client, self.reader):
            self.assertEqual([row["document_count"] for row in client.get("/api/categories/").json()], [0])
            self.assertEqual([row["document_count"] for row in client.get("/api/tags/").json()], [0])
            self.assertEqual(client.get("/api/documents/").json()["count"], 1)
        self.assertEqual([row["document_count"] for row in self.admin_client.get("/api/categories/").json()], [1])

    def test_the_reading_portal_has_no_books_even_for_admins(self):
        for path in ("/api/read/nav/", "/api/read/articles/", "/api/read/articles/?q=MarkOfTheBook", f"/api/read/articles/{self.secret}/"):
            self.assertNotIn("MarkOfTheBook", self.body(self.admin_client.get(path)), path)

    def test_everything_answers_as_if_it_did_not_exist(self):
        document, item = f"/api/documents/{self.secret}/", f"/api/linkbooks/items/{self.item['id']}/"
        nothing = str(uuid.uuid4())
        for client in (self.client, self.reader):
            for path in (document, f"{document}versions/", f"{document}versions/{self.version}/", f"{document}download/", f"{document}activity/", f"{document}links/"):
                self.assertEqual(client.get(path).status_code, 404, path)
                missing = client.get(path.replace(self.secret, nothing))
                self.assertEqual(client.get(path).content, missing.content, path)
            self.assertEqual(client.put(f"{document}favorite/").status_code, 404)
            self.assertEqual(client.post(f"{document}view/").status_code, 404)
        self.assertEqual(self.client.patch(document, {"title": "x"}, **JSON).status_code, 404)
        self.assertEqual(self.client.delete(document).status_code, 404)
        self.assertEqual(self.client.post(f"{document}versions/{self.version}/restore/", {"base_version": self.version}, **JSON).status_code, 404)
        self.assertEqual(self.client.post(f"{document}markdown/", {"file": SimpleUploadedFile("a.md", b"x"), "base_version": self.version}).status_code, 404)
        for client in self.others.values():
            for method, path in (("post", "/api/linkbooks/"), ("post", f"/api/linkbooks/{self.secret}/items/"), ("post", f"/api/linkbooks/{self.secret}/check/"),
                                 ("post", f"/api/linkbooks/{self.secret}/import/"), ("put", f"/api/linkbooks/{self.secret}/groups/"),
                                 ("patch", item), ("delete", item), ("post", f"{item}restore/"), ("post", "/api/linkbooks/items/change/"),
                                 ("post", "/api/linkbooks/items/remove/"), ("post", "/api/linkbooks/items/restore/")):
                self.assertEqual(getattr(client, method)(path, {}, **JSON).status_code, 404, path)
            self.assertEqual(client.put("/api/admin/linkbooks/", {"enabled": False}, **JSON).status_code, 403)
        self.assertEqual(self.opened(self.secret)["items"], [self.item])

    def test_a_bulk_change_names_it_like_a_missing_document(self):
        answers = [self.client.post("/api/documents/bulk/", {"ids": [pk], "action": "trash"}, **JSON) for pk in (self.secret, str(uuid.uuid4()))]
        self.assertEqual([row.status_code for row in answers], [400, 400])
        self.assertEqual(answers[0].json()["ids"], answers[1].json()["ids"])

    def test_a_file_with_the_same_text_is_no_hint(self):
        response = self.client.post("/api/documents/", {"file": SimpleUploadedFile("a.md", "# MarkOfTheBook\n\n".encode())})
        self.assertEqual(response.status_code, 201)

    def test_the_trash(self):
        self.admin_client.delete(f"/api/documents/{self.secret}/")
        page = self.client.get("/api/trash/").json()
        self.assertEqual((page["count"], page["results"]), (0, []))
        self.assertEqual(self.client.post(f"/api/trash/{self.secret}/restore/").status_code, 404)
        self.assertIn("missing", self.client.get(f"/api/documents/resolve/?ids={self.secret}").content.decode())
        self.assertEqual(self.admin_client.get("/api/trash/").json()["count"], 1)
        self.switch(False)
        self.assertEqual(self.client.get("/api/trash/").json()["count"], 0)

    def test_an_admin_who_becomes_an_editor(self):
        self.admin_client.put(f"/api/documents/{self.secret}/favorite/")
        self.admin_client.post(f"/api/documents/{self.secret}/view/")
        User.objects.filter(pk=self.admin.pk).update(role=User.Role.EDITOR)
        demoted = self.as_user(User.objects.get(pk=self.admin.pk))
        for path in ("/api/documents/", "/api/documents/?favorite=1", "/api/me/recent/", "/api/activity/?scope=mine", f"/api/documents/{self.secret}/"):
            self.assertNotIn("MarkOfTheBook", demoted.get(path).content.decode(), path)
        self.assertEqual(demoted.get(f"/api/linkbooks/{self.secret}/").status_code, 404)

    def test_an_admin_still_without_two_factor(self):
        SiteSettings.objects.update_or_create(pk=1, defaults={"require_admin_mfa": True})
        for path in ("/api/documents/", "/api/categories/", "/api/activity/", f"/api/documents/{self.secret}/", "/api/trash/", f"/api/linkbooks/{self.secret}/"):
            self.assertNotIn("MarkOfTheBook", self.admin_client.get(path).content.decode(), path)

    def test_a_caller_that_does_not_say_who_asks_gets_no_books(self):
        self.assertFalse(active_documents().filter(presentation=hooks.BOOK).exists())
        self.assertTrue(active_documents(self.admin).filter(presentation=hooks.BOOK).exists())
        for user in (self.editor, self.viewer):
            self.assertFalse(active_documents(user).filter(presentation=hooks.BOOK).exists())
