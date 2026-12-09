"""P29b: the author chooses which part of the cover the cards show, in the site's card shape (4:3 unless changed)."""
import io

from PIL import Image

from . import storage
from .images import COVER_WIDTH, collect_unused_images, crop_files
from .cover_crop import centre
from .models import Document, DocumentActivity, DocumentImage
from .test_images import ImageFixture, picture


class CropFixture(ImageFixture):
    def setUp(self):
        super().setUp()
        self.image = self.uploaded(picture(size=(900, 1200)))

    def patch(self, data, client=None):
        return (client or self.client).patch(f"/api/documents/{self.doc}/", data, content_type="application/json")

    def crop(self, x=100, y=50, width=600, **extra):
        return self.patch({"cover_image": self.image["id"], "cover_crop": {"x": x, "y": y, "width": width}, **extra})

    def files(self):
        return [path.name for path in crop_files(self.doc, self.image["id"])]


class CoverCropTests(CropFixture):

    def test_set_change_and_back_to_automatic(self):
        saved = self.crop()
        self.assertEqual(saved.status_code, 200, saved.content)
        cover = saved.json()["cover_image"]
        self.assertEqual(cover["crop"], {"x": 100, "y": 50, "width": 600})
        self.assertEqual(cover["cropped"], f"/api/images/{self.image['id']}/cover/?v=100-50-600-4x3")
        self.assertEqual(Document.objects.get(pk=self.doc).cover_crop, {"cx": 400, "cy": 275, "width": 600})  # centre and width
        self.assertEqual(self.client.get(cover["cropped"]).status_code, 200)
        self.assertEqual(len(self.files()), 1)
        cover = self.crop(y=60).json()["cover_image"]
        self.assertEqual(self.files(), [])  # the previous part's file is gone
        self.assertEqual(self.client.get(cover["cropped"]).status_code, 200)
        cover = self.patch({"cover_crop": None}).json()["cover_image"]
        self.assertEqual((cover["id"], cover["crop"], cover["cropped"]), (self.image["id"], None, None))
        self.assertEqual(self.client.get(f"/api/images/{self.image['id']}/cover/").status_code, 404)
        self.assertEqual(self.files(), [])
        rows = DocumentActivity.objects.filter(document_id=self.doc, action="metadata").order_by("created_at")
        self.assertEqual([row.detail for row in rows], [
            {"cover": {"from": False, "to": True}}, {"cover_crop": {"from": True, "to": True}}, {"cover_crop": {"from": True, "to": False}}])

    def test_the_picture_is_that_part_of_the_original(self):
        source = Image.new("RGB", (1600, 2400), (255, 0, 0))
        source.paste((0, 0, 255), (200, 1000, 1400, 1900))
        buffer = io.BytesIO()
        source.save(buffer, "PNG")
        self.image = self.uploaded(buffer.getvalue())
        response = self.client.get(self.crop(200, 1000, 1200).json()["cover_image"]["cropped"])
        self.assertEqual(response["Content-Type"], "image/webp")
        result = Image.open(io.BytesIO(b"".join(response.streaming_content))).convert("RGB")
        self.assertEqual(result.size, (COVER_WIDTH, COVER_WIDTH * 3 // 4))
        for point in ((3, 3), (636, 3), (3, 476), (636, 476), (320, 240)):
            red, _, blue = result.getpixel(point)
            self.assertTrue(blue > 200 and red < 60, (point, red, blue))

    def test_refuses_parts_that_do_not_fit(self):
        for x, y, width in ((0, 0, 319), (301, 0, 600), (0, 751, 600), (0, 0, 901)):
            self.assertEqual(self.crop(x, y, width).status_code, 400, (x, y, width))
        for bad in ({"x": -1, "y": 0, "width": 600}, {"x": 0, "y": 0}, {"x": "a", "y": 0, "width": 600}, [1, 2, 3]):
            self.assertEqual(self.patch({"cover_image": self.image["id"], "cover_crop": bad}).status_code, 400, bad)
        self.assertIsNone(Document.objects.get(pk=self.doc).cover_image_id)  # nothing was half saved
        self.assertEqual(self.patch({"cover_crop": {"x": 0, "y": 0, "width": 600}}).status_code, 400)  # no cover
        self.assertEqual(self.crop(0, 0, 900).status_code, 200)
        self.image = self.uploaded(picture(size=(200, 100)))
        self.assertEqual(self.crop(0, 0, 133).status_code, 200)  # all a small picture has
        self.assertEqual(self.patch({"cover_crop": None}, self.as_user(self.viewer)).status_code, 403)

    def test_another_cover_is_automatic_again(self):
        self.crop()
        other = self.uploaded(picture(size=(800, 500), color=(1, 2, 3)))
        self.assertIsNone(self.patch({"cover_image": other["id"]}).json()["cover_image"]["crop"])
        self.crop()
        self.assertEqual(self.patch({"cover_image": self.image["id"]}).json()["cover_image"]["crop"]["width"], 600)  # the same cover
        self.patch({"cover_image": None})
        self.assertIsNone(self.patch({"cover_image": self.image["id"]}).json()["cover_image"]["crop"])

    def test_cards_and_visitors(self):
        url = self.crop().json()["cover_image"]["cropped"]
        visitor = self.as_user()
        self.assertEqual(visitor.get(url).status_code, 404)
        self.publish(self.current())
        card = next(row for row in visitor.get("/api/public/articles/").json()["results"] if str(row["document_id"]) == self.doc)
        self.assertEqual(card["cover"], {"url": url, "count": None, "width": 600, "height": 450})
        self.assertEqual(visitor.get(url).status_code, 200)
        self.admin_client.delete(f"/api/documents/{self.doc}/publication/")
        self.assertEqual(visitor.get(url).status_code, 404)

    def test_the_file_goes_with_the_picture(self):
        self.client.get(self.crop().json()["cover_image"]["cropped"])
        Document.objects.filter(pk=self.doc).update(cover_image=None)
        DocumentImage.objects.filter(pk=self.image["id"]).update(uploaded_at="2020-01-01T00:00:00Z")
        self.assertEqual(collect_unused_images()[0], 1)
        self.assertFalse((storage.root() / "images" / self.doc).exists())

    def test_album_without_a_chosen_cover(self):
        url = f"/api/documents/{self.doc}/album-cover/"
        self.assertIsNone(self.client.get(url).json()["image"])
        second = self.uploaded(picture(size=(800, 500), color=(1, 2, 3)))
        self.edit(f":::gallery\n![a]({second['url']})\n![b]({self.image['url']})\n:::\n")
        image = self.client.get(url).json()["image"]
        self.assertEqual((image["id"], image["width"], image["height"]), (second["id"], 800, 500))
        self.assertIn(self.as_user().get(url).status_code, (401, 403))


class CoverRatioTests(CropFixture):
    """The card shape is a site setting; a chosen part keeps its centre and width in every shape."""

    def ratio(self, value, client=None):
        return (client or self.admin_client).put("/api/site/cover/", {"ratio": value}, content_type="application/json")

    def test_only_admins_choose_from_three_shapes(self):
        self.assertEqual(self.client.get("/api/site/").json()["cover_ratio"], "4:3")
        self.assertEqual(self.ratio("3:2", self.client).status_code, 403)
        for bad in ("16:9", "", "1:1"):
            self.assertEqual(self.ratio(bad).status_code, 400, bad)
        self.assertEqual(self.ratio("16:10").json()["cover_ratio"], "16:10")
        self.assertEqual(self.as_user().get("/api/site/").json()["cover_ratio"], "16:10")

    def test_switching_keeps_the_centre(self):
        url = self.crop().json()["cover_image"]["cropped"]
        self.client.get(url)
        self.assertEqual(len(self.files()), 1)
        self.ratio("3:2")
        self.assertEqual(self.files(), [])  # cut in the old shape: removed, made again on request
        cover = self.patch({}).json()["cover_image"]
        self.assertEqual(cover["crop"], {"x": 100, "y": 75, "width": 600})  # centre (400, 275), 600 × 400
        self.assertEqual(cover["cropped"], f"/api/images/{self.image['id']}/cover/?v=100-75-600-3x2")
        response = self.client.get(cover["cropped"])
        result = Image.open(io.BytesIO(b"".join(response.streaming_content)))
        self.assertEqual(result.size, (600, 400))  # smaller than COVER_WIDTH: not enlarged
        self.publish(self.current())
        card = next(row for row in self.as_user().get("/api/public/articles/").json()["results"] if str(row["document_id"]) == self.doc)
        self.assertEqual((card["cover"]["width"], card["cover"]["height"]), (600, 400))
        # A part drawn in the new shape is checked in that shape.
        self.assertEqual(self.crop(0, 800, 600).status_code, 200)  # 600 × 400 reaches the bottom exactly
        self.assertEqual(self.crop(0, 801, 600).status_code, 400)

    def test_a_part_moves_back_inside_the_picture(self):
        self.ratio("16:10")
        self.crop(0, 825, 600)  # 600 × 375 at the bottom edge
        self.ratio("4:3")
        self.assertEqual(self.patch({}).json()["cover_image"]["crop"], {"x": 0, "y": 750, "width": 600})  # 450 tall: moved up

    def test_parts_saved_before_the_setting(self):
        self.assertEqual(centre({"x": 100, "y": 50, "width": 600}), (400, 275, 600))
        self.crop()
        Document.objects.filter(pk=self.doc).update(cover_crop={"x": 100, "y": 50, "width": 600})
        self.assertEqual(self.patch({}).json()["cover_image"]["crop"], {"x": 100, "y": 50, "width": 600})

    def test_the_change_is_audited(self):
        from users.models import AuditLog
        self.ratio("3:2")
        self.ratio("3:2")  # no change, no entry
        events = AuditLog.objects.filter(action="site_cover_ratio_updated")
        self.assertEqual([event.metadata.get("cover_ratio") for event in events], [{"from": "4:3", "to": "3:2"}])
