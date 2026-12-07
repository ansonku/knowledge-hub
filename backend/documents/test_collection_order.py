import importlib
import uuid

from django.apps import apps
from django.test import Client, TestCase

from messaging.api import category_paths
from messaging.uploads import collection as telegram_collection
from users.models import User

from .models import Category
from .publication import category_index, collection_tree


class CollectionOrderTests(TestCase):
    """P28a: collections keep an order of their own, and one call moves them."""

    def setUp(self):
        self.editor = User.objects.create_user("editor", "editor@example.test", role=User.Role.EDITOR)
        self.viewer = User.objects.create_user("reader", "reader@example.test")
        self.client.force_login(self.editor)
        # Not in name order on purpose.
        self.guides, self.albums, self.specs = (Category.objects.create(name=name) for name in ("guides", "albums", "specs"))
        self.net, self.backup = (Category.objects.create(name=name, parent=self.guides) for name in ("net", "backup"))

    def move(self, category, parent=None, before=None, client=None):
        return (client or self.client).post(f"/api/categories/{category.pk}/move/", {
            "parent": str(parent.pk) if parent else None, "before": str(getattr(before, "pk", before)) if before else None,
        }, content_type="application/json")

    def names(self, parent=None):
        return list(Category.objects.filter(parent=parent).values_list("name", flat=True))

    def assert_refused(self, response, text):
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn(text, response.content.decode())
        self.assertEqual((self.names(), self.names(self.guides)), (["guides", "albums", "specs"], ["net", "backup"]))

    def test_first_middle_and_last(self):
        self.assertEqual(self.move(self.specs, before=self.guides).status_code, 200)
        self.assertEqual(self.names(), ["specs", "guides", "albums"])
        self.move(self.specs, before=self.albums)
        self.assertEqual(self.names(), ["guides", "specs", "albums"])
        self.move(self.guides)
        self.assertEqual(self.names(), ["specs", "albums", "guides"])
        self.assertEqual(list(Category.objects.filter(parent=None).values_list("position", flat=True)), [0, 1, 2])

    def test_under_another_collection_with_its_children_and_back_to_the_top(self):
        rows = self.move(self.guides, self.albums).json()
        self.assertEqual([row["name"] for row in rows if row["parent"] is None], ["albums", "specs"])
        self.assertEqual(self.names(self.albums), ["guides"])
        self.assertEqual(self.names(self.guides), ["net", "backup"])
        self.move(self.backup, self.guides, self.net)
        self.assertEqual(self.names(self.guides), ["backup", "net"])
        self.move(self.net, None, self.specs)
        self.assertEqual(self.names(), ["albums", "net", "specs"])

    def test_not_under_itself_or_its_own_children(self):
        for parent in (self.guides, self.net):
            with self.subTest(parent=parent.name):
                self.assert_refused(self.move(self.guides, parent), "自己的子集合")

    def test_not_next_to_the_same_name(self):
        twin = Category.objects.create(name="NET", parent=self.albums)
        self.assert_refused(self.move(twin, self.guides, self.net), "「guides」裡已經有同名的集合")
        twin.refresh_from_db()
        self.assertEqual(twin.parent, self.albums)

    def test_the_following_collection_must_still_be_there(self):
        for before in (self.net, self.specs, uuid.uuid4()):
            with self.subTest(before=before):
                self.assert_refused(self.move(self.specs, None, before), "重新整理")

    def test_both_places_must_be_given_and_unknown_collections_are_404(self):
        url = f"/api/categories/{self.specs.pk}/move/"
        self.assertEqual(self.client.post(url, {"parent": None}, content_type="application/json").status_code, 400)
        self.assertEqual(self.client.post(url, {"before": None}, content_type="application/json").status_code, 400)
        missing = Category(name="missing")
        self.assertEqual(self.move(missing).status_code, 404)

    def test_viewers_and_visitors_cannot_move(self):
        reader = Client()
        reader.force_login(self.viewer)
        for client in (reader, Client()):
            self.assertEqual(self.move(self.specs, before=self.guides, client=client).status_code, 403)
        self.assertEqual(self.names(), ["guides", "albums", "specs"])

    def test_new_collections_go_last_also_from_telegram(self):
        self.client.post("/api/categories/", {"name": "a new one"}, content_type="application/json")
        telegram_collection()
        self.assertEqual(self.names(), ["guides", "albums", "specs", "a new one", "Telegram 上傳"])

    def test_editing_moves_only_when_the_parent_changes(self):
        def patch(category, **data):
            response = self.client.patch(f"/api/categories/{category.pk}/", data, content_type="application/json")
            self.assertEqual(response.status_code, 200, response.content)
        patch(self.albums, name="zebra", parent=None, color="red", position=9)
        self.assertEqual(self.names(), ["guides", "zebra", "specs"])
        patch(self.albums, parent=str(self.guides.pk))
        self.assertEqual(self.names(self.guides), ["net", "backup", "zebra"])
        patch(self.net, parent=None)
        self.assertEqual(self.names(), ["guides", "specs", "net"])

    def test_the_same_order_everywhere(self):
        self.move(self.specs, before=self.guides)
        tree = ["specs", "guides", "net", "backup", "albums"]
        index = category_index()
        self.assertEqual([node["name"] for node in collection_tree(dict.fromkeys(index, 1), index)], tree)
        self.assertEqual([row["name"].split(" › ")[-1] for row in category_paths()], tree)
        rows = self.client.get("/api/categories/").json()
        self.assertEqual([row["name"] for row in rows if row["parent"] is None], ["specs", "guides", "albums"])
        self.assertEqual([row["name"] for row in rows if row["parent"] == str(self.guides.pk)], ["net", "backup"])

    def test_migration_keeps_the_name_order(self):
        Category.objects.update(position=0)
        importlib.import_module("documents.migrations.0027_category_position").number_siblings(apps, None)
        self.assertEqual(self.names(), ["albums", "guides", "specs"])
        self.assertEqual(self.names(self.guides), ["backup", "net"])
        self.assertEqual(list(Category.objects.filter(parent=None).values_list("position", flat=True)), [0, 1, 2])
