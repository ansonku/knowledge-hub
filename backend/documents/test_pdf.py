import subprocess
from pathlib import Path
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.exceptions import ValidationError

from . import limits, maintenance, pdf, search
from .models import ArticlePublication, Document, Version
from .pdf_samples import sample
from .test_images import ImageFixture


class PdfFixture(ImageFixture):
    def send(self, data, name="sheet.pdf", client=None, document=None, **fields):
        url = f"/api/documents/{document}/versions/" if document else "/api/documents/"
        return (client or self.admin_client).post(url, {"file": SimpleUploadedFile(name, data), **fields})

    def added(self, *pages, document=None):
        response = self.send(sample(pages), document=document)
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()

    def files(self):
        return sorted(str(path.relative_to(self.storage)) for path in Path(self.storage).rglob("*") if path.is_file())


class PdfUploadTests(PdfFixture):
    def test_text_is_kept_by_page(self):
        created = self.added("Watchdog timer", "", "Second (half)")
        self.assertEqual((created["format"], created["title"]), ("pdf", "sheet"))
        self.assertEqual(created["current_version"]["page_count"], 3)
        self.assertEqual(Version.objects.get(pk=created["current_version"]["id"]).search_text, "Watchdog timer\f\fSecond (half)")

    def test_chinese_text(self):
        created = self.added("看門狗計時器", "第二頁")
        self.assertEqual(Version.objects.get(pk=created["current_version"]["id"]).search_text, "看門狗計時器\f第二頁")
        found = self.client.get("/api/documents/", {"q": "計時器", "file_format": "pdf"}).json()
        self.assertEqual([row["id"] for row in found["results"]], [created["id"]])

    def test_only_admins_upload(self):
        for client in (self.client, self.as_user(self.viewer)):
            self.assertEqual(self.send(sample(["x"]), client=client).status_code, 403)
        refused = self.send(sample(["x"]), client=self.client).json()
        self.assertEqual(refused["detail"], "PDF 文件只限管理員上傳。")
        self.assertTrue(refused["pdf_admin_only"])
        created = self.added("x")
        self.assertEqual(self.send(sample(["y"]), client=self.client, document=created["id"]).status_code, 403)
        self.assertEqual(Version.objects.filter(document_id=created["id"]).count(), 1)

    def test_files_that_cannot_be_read_leave_nothing_behind(self):
        before, count = self.files(), Document.objects.count()
        for data, message in (
            (sample(["secret"], password="abc"), pdf.LOCKED),
            (b"just text", pdf.INVALID),
            (b"\xff\xfe\x00 not text either", pdf.INVALID),
            (b"%PDF-1.7\n" + b"\x93\x01rubbish" * 50, pdf.INVALID),
        ):
            response = self.send(data)
            self.assertEqual((response.status_code, response.json()["file"]), (400, message))
        self.assertEqual((self.files(), Document.objects.count()), (before, count))

    def test_a_file_that_only_forbids_copying_is_accepted(self):
        response = self.send(sample(["readable"], no_copying=True))
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(Version.objects.get(pk=response.json()["current_version"]["id"]).search_text, "readable")

    def test_too_long_or_too_much(self):
        before = self.files()
        with patch("documents.pdf.subprocess.run", side_effect=subprocess.TimeoutExpired("pdftotext", 30)):
            self.assertEqual(self.send(sample(["x"])).json()["file"], pdf.TOO_HEAVY)
        with patch("documents.pdf.MAX_TEXT", 1000):  # the real limit, enforced by the system
            self.assertEqual(self.send(sample(["some words"] * 200)).json()["file"], pdf.TOO_HEAVY)
        with patch("documents.pdf.MEMORY", 1024 * 1024):
            self.assertEqual(self.send(sample(["x"])).json()["file"], pdf.TOO_HEAVY)
        self.assertEqual(self.files(), before)

    def test_size_limit(self):
        members = self.client.get("/api/auth/me").json()["limits"]
        self.assertEqual(members["pdf_bytes"], 50 * limits.MB)
        response = self.admin_client.put("/api/admin/storage/", {"file_limits": {"pdf": 1}}, content_type="application/json")
        self.assertEqual(response.json()["file_limits"]["pdf"]["mb"], 1)
        with patch("documents.limits.MB", 100):
            self.assertEqual(self.send(sample(["x"])).json()["file"], "PDF 文件超過上限 1 MB。")
        too_high = self.admin_client.put("/api/admin/storage/", {"file_limits": {"pdf": 101}}, content_type="application/json")
        self.assertEqual(too_high.status_code, 400)

    def test_duplicates_ask_first(self):
        self.added("same")
        self.assertEqual(self.send(sample(["same"])).status_code, 409)
        self.assertEqual(self.send(sample(["same"]), force="true").status_code, 201)

    def test_a_scan_says_it_has_no_text(self):
        scan, normal = self.added("", ""), self.added("words")
        self.assertEqual(scan["current_version"]["page_count"], 2)
        for document, expected in ((scan["id"], False), (normal["id"], True), (self.doc, True)):
            self.assertIs(self.client.get(f"/api/documents/{document}/").json()["has_text"], expected)


class PdfVersionTests(PdfFixture):
    def test_versions_keep_the_format_and_can_be_restored(self):
        created = self.added("First")
        document, first = created["id"], created["current_version"]["id"]
        second = self.added("Second", "More", document=document)["current_version"]
        self.assertEqual((second["number"], second["page_count"]), (2, 2))
        self.assertEqual(self.send(b"# text", "a.md", document=document).status_code, 400)
        self.assertEqual(self.send(sample(["x"]), document=self.doc).status_code, 400)
        # Editors may restore, as with HTML: an admin uploaded these bytes before. They are not read again.
        with patch("documents.pdf.extract", side_effect=AssertionError):
            response = self.client.post(f"/api/documents/{document}/versions/{first}/restore/",
                                        {"base_version": second["id"]}, content_type="application/json")
        self.assertEqual(response.status_code, 201, response.content)
        restored = Version.objects.get(pk=response.json()["current_version"]["id"])
        self.assertEqual((restored.number, restored.search_text, restored.page_count), (3, "First", 1))

    def test_it_cannot_be_edited_as_markdown(self):
        created = self.added("First")
        response = self.admin_client.post(f"/api/documents/{created['id']}/markdown/", {
            "file": SimpleUploadedFile("a.pdf", sample(["x"])), "base_version": created["current_version"]["id"]})
        self.assertEqual(response.status_code, 400)

    def test_missing_text_is_read_by_maintenance(self):
        version = self.added("Later")["current_version"]["id"]
        Version.objects.filter(pk=version).update(search_text=None)
        self.assertEqual(maintenance.index_missing(), {"indexed": 1, "failed": 0})
        self.assertEqual(Version.objects.get(pk=version).search_text, "Later")
        Version.objects.filter(pk=version).update(search_text=None)
        with patch("documents.pdf.extract", side_effect=ValidationError("x")):
            self.assertEqual(maintenance.index_missing(), {"indexed": 0, "failed": 1})


class PdfReadingTests(PdfFixture):
    def setUp(self):
        super().setUp()
        self.data = sample(["Watchdog timer", "Second"])
        created = self.added("Watchdog timer", "Second")
        self.pdf, self.version = created["id"], created["current_version"]["id"]
        self.url = f"/api/documents/{self.pdf}/versions/{self.version}/download/"

    def part(self, value, client=None, **headers):
        response = (client or self.client).get(self.url, headers={"Range": value, **headers})
        return response, b"".join(response.streaming_content) if response.streaming else response.content

    def test_parts_of_the_file(self):
        size = len(self.data)
        for value, first, last in (("bytes=0-9", 0, 9), ("bytes=100-199", 100, 199), (f"bytes={size - 5}-", size - 5, size - 1),
                                   ("bytes=-7", size - 7, size - 1), (f"bytes=10-{size * 9}", 10, size - 1),
                                   (f"bytes=-{size * 9}", 0, size - 1)):
            response, body = self.part(value)
            self.assertEqual((response.status_code, body), (206, self.data[first:last + 1]), value)
            self.assertEqual(response["Content-Range"], f"bytes {first}-{last}/{size}")
            self.assertEqual(response["Content-Length"], str(last - first + 1))
            self.assertEqual(response["X-Content-Type-Options"], "nosniff")
            self.assertIn("attachment", response["Content-Disposition"])

    def test_the_whole_file_when_no_part_is_meant(self):
        for value in ("", "bytes=", "bytes=-", "bytes=9-2", "bytes=0-1,5-6", "items=0-5", "bytes=a-b"):
            response, body = self.part(value)
            self.assertEqual((response.status_code, body), (200, self.data), value)
            self.assertEqual((response["Accept-Ranges"], response["Content-Length"]), ("bytes", str(len(self.data))))
        for value in (f"bytes={len(self.data)}-", "bytes=-0"):
            response, _ = self.part(value)
            self.assertEqual((response.status_code, response["Content-Range"]), (416, f"bytes */{len(self.data)}"))

    def test_a_part_of_another_edition_is_not_sent(self):
        tag = self.client.get(self.url)["ETag"]
        self.assertEqual(self.part("bytes=0-3", **{"If-Range": tag})[0].status_code, 206)
        self.assertEqual(self.part("bytes=0-3", **{"If-Range": '"other"'})[0].status_code, 200)

    def test_only_members_get_the_file(self):
        self.assertEqual(self.part("bytes=0-9", client=self.as_user(self.viewer))[0].status_code, 206)
        self.assertIn(self.part("bytes=0-9", client=self.as_user())[0].status_code, (401, 403))
        self.client.delete(f"/api/documents/{self.pdf}/")
        self.assertEqual(self.part("bytes=0-9")[0].status_code, 404)

    def test_the_reading_portal(self):
        reader = self.as_user(self.viewer)
        article = reader.get(f"/api/read/articles/{self.pdf}/").json()
        self.assertEqual((article["format"], article["body"], article["page_count"], article["reading_minutes"]), ("pdf", "", 2, None))
        self.assertEqual(article["version_id"], self.version)
        cards = {card["document_id"]: card for card in reader.get("/api/read/articles/").json()["results"]}
        self.assertEqual((cards[self.pdf]["page_count"], cards[self.pdf]["reading_minutes"]), (2, None))
        self.assertEqual(cards[self.pdf]["excerpt"], "Watchdog timer Second")
        self.assertEqual((cards[self.doc]["page_count"], cards[self.doc]["reading_minutes"]), (None, 1))

    def test_it_cannot_be_published(self):
        response = self.admin_client.post(f"/api/documents/{self.pdf}/publication/", {"version": self.version, "title": "sheet"},
                                          content_type="application/json")
        self.assertEqual((response.status_code, response.json()["detail"]), (400, "PDF 文件不能公開，只有登入的成員看得到。"))
        self.assertFalse(ArticlePublication.objects.exists())
        self.assertEqual(self.as_user().get("/api/public/articles/", {"q": "Watchdog"}).json()["count"], 0)

    def test_html_previews_refuse_it(self):
        for path in ("preview/", f"versions/{self.version}/preview/"):
            response = self.admin_client.post(f"/api/documents/{self.pdf}/{path}", {"version": self.version}, content_type="application/json")
            self.assertEqual(response.status_code, 404, path)
        self.assertEqual(self.client.get(f"/api/documents/{self.pdf}/versions/{self.version}/reading/").status_code, 404)


class PdfSearchTests(PdfFixture):
    def find(self, words, **filters):
        return self.client.get("/api/documents/", {"q": words, **filters}).json()["results"]

    def test_a_match_far_into_the_file_has_its_page(self):
        # Further in than the 200,000 characters read of other formats.
        text = "\f".join(["filler " * 100] * 399 + ["The watchdog timer resets the chip."])
        created = self.added("x")
        Version.objects.filter(pk=created["current_version"]["id"]).update(search_text=text)
        row, = self.find("WATCHDOG")
        self.assertEqual(row["matches"], {"fields": ["body"], "snippets": ["The watchdog timer resets the chip."], "pages": [400], "page_total": 1})
        card, = self.as_user(self.viewer).get("/api/read/articles/", {"q": "watchdog"}).json()["results"]
        self.assertEqual(card["matches"]["pages"], [400])

    def test_the_page_with_every_word_comes_first(self):
        self.added("watchdog", "timeout", "watchdog timeout", "watchdog")
        self.assertEqual(self.find("watchdog timeout")[0]["matches"]["pages"], [3, 1])

    def test_words_standing_together_win(self):
        apart = "reset " + "x " * 200 + "hot"
        pieces, pages = search.pdf_snippets(f"{apart}\f{apart} " + "y " * 100 + "after a hot reset event", ["hot", "reset"])
        self.assertEqual(pages, [2, 1])
        self.assertIn("after a hot reset event", pieces[0])

    def test_words_on_different_pages_both_show(self):
        self.added("watchdog", "watchdog", "timeout")
        self.assertEqual(self.find("watchdog timeout")[0]["matches"]["pages"], [1, 3])

    def test_a_table_of_contents_comes_after_the_text(self):
        contents = " ".join(f"{n} Part . . . . . . . . {n}" for n in range(8))
        self.assertEqual(search.pdf_snippets(f"{contents} Watchdog\fother\fWatchdog here", ["watchdog"])[1], [3, 1])
        self.assertEqual(search.pdf_snippets(f"{contents} Watchdog\fother", ["watchdog"])[1], [1])

    def test_one_page_may_show_two_pieces(self):
        pieces, pages = search.pdf_snippets("a\fwatchdog " + "x " * 200 + "timeout", ["watchdog", "timeout"])
        self.assertEqual((len(pieces), pages), (2, [2, 2]))

    def test_underscores_drawn_as_lines(self):
        created = self.added("first", "REG A LOCK resets")
        # Further in than the full-text search reads, which takes such a name apart in any format.
        far = "filler " * 20_000
        Version.objects.filter(pk=created["current_version"]["id"]).update(search_text=f"{far}\fREG A LOCK resets")
        self.create(f"# Note\n\n{far} REG A LOCK\n", "note.md")
        row, = self.find("reg_a_lock")
        self.assertEqual((row["id"], row["matches"]["pages"], row["matches"]["snippets"]), (created["id"], [2], ["REG A LOCK resets"]))
        written = self.added("real REG_A_LOCK")
        self.assertEqual({row["id"] for row in self.find("REG_A_LOCK")}, {created["id"], written["id"]})
        self.assertEqual(self.find("_", file_format="pdf"), [row for row in self.find("_") if row["id"] == written["id"]])

    def test_chinese_and_a_title_match(self):
        created = self.added("前言", "看門狗計時器")
        self.assertEqual(self.find("計時器")[0]["matches"]["pages"], [2])
        self.client.patch(f"/api/documents/{created['id']}/", {"title": "Aurora"}, content_type="application/json")
        self.assertEqual(self.find("aurora")[0]["matches"], {"fields": ["title"], "snippets": [], "pages": [], "page_total": 0})

    def test_every_page_with_the_words(self):
        created = self.added("x")
        text = "\f".join(["watchdog alone", *["the watchdog timer"] * 25, "timer alone"])
        Version.objects.filter(pk=created["current_version"]["id"]).update(search_text=text)
        # A word that is only in the title does not empty the list.
        self.client.patch(f"/api/documents/{created['id']}/", {"title": "Aurora"}, content_type="application/json")
        for words in ("watchdog timer", "aurora watchdog timer"):
            self.assertEqual(self.find(words)[0]["matches"]["page_total"], 25, words)
        url = f"/api/documents/{created['id']}/pages/"
        reader = self.as_user(self.viewer)
        first = reader.get(url, {"q": "watchdog timer"}).json()
        self.assertEqual((first["count"], first["page_size"], [row["page"] for row in first["results"]]), (25, 20, list(range(2, 22))))
        self.assertEqual(first["results"][0]["snippet"], "the watchdog timer")
        last = reader.get(url, {"q": "watchdog timer", "page": 2}).json()
        self.assertEqual([row["page"] for row in last["results"]], list(range(22, 27)))
        self.assertEqual(reader.get(url, {"q": "aurora"}).json()["count"], 0)
        self.assertEqual(reader.get(url, {"q": ""}).status_code, 400)
        self.assertEqual(reader.get(f"/api/documents/{self.doc}/pages/", {"q": "x"}).status_code, 404)
        self.assertIn(self.as_user().get(url, {"q": "watchdog"}).status_code, (401, 403))
        self.client.delete(f"/api/documents/{created['id']}/")
        self.assertEqual(reader.get(url, {"q": "watchdog"}).status_code, 404)

    def test_words_never_on_one_page(self):
        self.added("watchdog", "timeout")
        matches = self.find("watchdog timeout")[0]["matches"]
        self.assertEqual((matches["pages"], matches["page_total"]), ([1, 2], 0))
