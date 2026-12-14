import io
import tempfile
from datetime import timedelta
from pathlib import Path

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image

from documents import publication, services
from documents.models import Category, Document, DocumentImage
from users.models import User

from . import service, uploads
from .channels.telegram import TelegramError
from .models import Outbox, PendingPhoto, TelegramConfig, TelegramLink
from .test_service import FakeClient


def jpeg(color=(200, 80, 40), size=(64, 48)):
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "JPEG")
    return out.getvalue()


class PhotoClient(FakeClient):
    """FakeClient that also serves files: file id -> bytes (or an exception)."""
    def __init__(self, token):
        super().__init__(token)
        self.files = {}
        self.downloaded = []
        self.answered = []

    def answer_callback(self, callback_id, text=""):
        self.answered.append(callback_id)

    def get_file(self, file_id):
        if file_id not in self.files:
            raise TelegramError(400, "Bad Request: invalid file_id")
        return {"file_path": f"photos/{file_id}.jpg"}

    def download(self, file_path, max_bytes):
        file_id = file_path.split("/")[-1].removesuffix(".jpg")
        self.downloaded.append(file_id)
        return self.files[file_id]


def photo(update_id, file_id, user_id=5001, group=None, caption=None, as_file=False, size=1000):
    message = {"message_id": update_id, "from": {"id": user_id, "is_bot": False, "first_name": "Anson"},
               "chat": {"id": user_id, "type": "private"}}
    if as_file:
        message["document"] = {"file_id": file_id, "mime_type": "image/jpeg", "file_size": size}
    else:
        message["photo"] = [{"file_id": f"{file_id}-small", "width": 90, "height": 60, "file_size": 10},
                            {"file_id": file_id, "width": 1280, "height": 960, "file_size": size}]
    if group:
        message["media_group_id"] = group
    if caption:
        message["caption"] = caption
    return {"update_id": update_id, "message": message}


def text(update_id, value, user_id=5001):
    return {"update_id": update_id, "message": {"message_id": update_id, "text": value,
            "from": {"id": user_id, "is_bot": False, "first_name": "X"}, "chat": {"id": user_id, "type": "private"}}}


def press(update_id, data, user_id=5001):
    return {"update_id": update_id, "callback_query": {"id": f"cb{update_id}", "data": data, "from": {"id": user_id},
                                                       "message": {"chat": {"id": user_id, "type": "private"}}}}


@override_settings(TELEGRAM_BOT_TOKEN="123456789:AAH" + "x" * 32)
class UploadFixture(TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        storage = override_settings(DOCUMENT_STORAGE=str(Path(temporary.name)))
        storage.enable()
        self.addCleanup(storage.disable)
        cache.clear()
        self.admin = User.objects.create_user("admin", "admin@example.test", role=User.Role.ADMIN, display_name="安神")
        TelegramConfig.objects.update_or_create(pk=1, defaults={"bot_username": "hub_test_bot"})
        self.link = TelegramLink.objects.create(user=self.admin, telegram_user_id=5001, chat_id=5001, bot_username="hub_test_bot")
        self.album = self.make_album("2026 日本旅行")
        self.messenger = service.Messenger(client_class=PhotoClient, say=lambda line: None, poll_seconds=0)
        self.assertTrue(self.messenger.reload())
        self.client = self.messenger.client

    def make_album(self, title):
        document = services.create_markdown(self.admin, {"title": title})
        return services.change_document(self.admin, document.pk, {"presentation": "gallery"})

    def deliver(self, *updates, later=True):
        self.client.updates = list(updates)
        self.messenger.receive()
        if later:
            uploads.flush(self.client, timezone.now() + timedelta(seconds=10))
        self.messenger.send_due(timezone.now() + timedelta(seconds=10))

    def body(self, document=None):
        document = Document.objects.get(pk=(document or self.album).pk)
        return publication.version_body(document.versions.get(pk=document.current_version_id))

    def last_reply(self):
        return self.client.sent[-1][1]

    def choose_album(self):
        self.link.current_album = self.album
        self.link.save()


class UploadTests(UploadFixture):
    # ---- choosing ----
    def test_album_lists_buttons_and_switches(self):
        other = self.make_album("風景")
        self.deliver(text(1, "/album"))
        self.assertEqual(Outbox.objects.filter(event="reply").count(), 1)
        markup = Outbox.objects.get(event="reply").markup
        labels = [row[0]["text"] for row in markup["inline_keyboard"][:-1]]
        self.assertEqual(set(labels), {"風景", "2026 日本旅行"})
        self.assertEqual(markup["inline_keyboard"][-1][1]["callback_data"], "album:new")
        self.deliver(press(2, f"album:{other.pk}"))
        self.assertEqual(self.client.answered, ["cb2"])
        self.link.refresh_from_db()
        self.assertEqual(self.link.current_album, other)
        self.assertIn("之後的相片會放進〈風景〉", self.last_reply())

    def test_search_and_articles_are_not_albums(self):
        services.create_markdown(self.admin, {"title": "日本 出差紀錄"})
        self.deliver(text(1, "/album 日本"))
        markup = Outbox.objects.filter(event="reply").last().markup
        self.assertEqual([row[0]["text"] for row in markup["inline_keyboard"][:-1]], ["2026 日本旅行"])
        self.deliver(press(2, "album:search"), text(3, "沒有這本"))
        self.assertIn("找不到「沒有這本」", self.last_reply())

    def test_new_album_in_the_telegram_collection(self):
        self.deliver(press(1, "album:new"))
        self.assertEqual(Outbox.objects.filter(event="reply").last().markup, {"force_reply": True})
        self.deliver(text(2, "  社團   活動 "))
        created = Document.objects.get(title="社團 活動")
        self.assertEqual((created.presentation, created.category.name), ("gallery", "Telegram 上傳"))
        self.link.refresh_from_db()
        self.assertEqual(self.link.current_album, created)
        chosen = Category.objects.create(name="相簿")
        TelegramConfig.objects.filter(pk=1).update(new_album_category=chosen)
        self.deliver(press(3, "album:new"), text(4, "人像"))
        self.assertEqual(Document.objects.get(title="人像").category, chosen)

    def test_new_album_asks_the_layout(self):
        self.deliver(press(1, "album:new"), text(2, "社團"))
        created = Document.objects.get(title="社團")
        markup = Outbox.objects.filter(event="reply").last().markup
        data = [button["callback_data"] for row in markup["inline_keyboard"] for button in row]
        self.assertEqual(data[0], f"layout:{created.pk}:default")
        self.assertIn(f"layout:{created.pk}:masonry", data)
        self.client.files["a"] = jpeg()
        self.deliver(photo(3, "a"))
        self.deliver(press(4, f"layout:{created.pk}:masonry"))
        created.refresh_from_db()
        self.assertEqual(created.gallery_layout, "masonry")
        self.assertIn(":::gallery masonry\n", self.body(created))
        self.assertIn("已設定版面", self.last_reply())
        # Chosen before any photo: the block is written with it.
        self.deliver(press(5, "album:new"), text(6, "旅行"))
        trip = Document.objects.get(title="旅行")
        self.deliver(press(7, f"layout:{trip.pk}:carousel"), photo(8, "a"))
        self.assertIn(":::gallery carousel\n![", self.body(trip))
        self.deliver(press(9, "layout:not-a-uuid:grid"), press(10, f"layout:{trip.pk}:bogus"))
        self.assertIn("已經不存在", self.last_reply())

    def test_the_question_expires_and_commands_cancel_it(self):
        self.deliver(press(1, "album:new"))
        TelegramLink.objects.filter(pk=self.link.pk).update(awaiting_until=timezone.now() - timedelta(seconds=1))
        self.deliver(text(2, "晚了"))
        self.assertFalse(Document.objects.filter(title="晚了").exists())
        self.deliver(press(3, "album:new"), text(4, "/album"))
        self.link.refresh_from_db()
        self.assertEqual(self.link.awaiting, "")

    # ---- uploading ----
    def test_a_group_becomes_one_version(self):
        self.choose_album()
        versions = self.album.versions.count()
        for name in ("a", "b", "c"):
            self.client.files[name] = jpeg((ord(name) * 3 % 255, 10, 10))
        self.deliver(photo(1, "a", group="g1", caption="清水寺 [夕陽]\n第一天"), photo(2, "b", group="g1"), later=False)
        self.assertEqual(PendingPhoto.objects.count(), 2)
        self.assertEqual(uploads.flush(self.client, timezone.now()), 0)  # still within the quiet time
        self.deliver(photo(3, "c", group="g1"))
        self.assertEqual(self.album.versions.count(), versions + 1)
        self.assertEqual(DocumentImage.objects.filter(document=self.album).count(), 3)
        body = self.body()
        self.assertEqual(body.count("](/api/images/"), 3)
        self.assertIn("![清水寺 夕陽 第一天](/api/images/", body)
        self.assertEqual(body.count(":::gallery"), 1)
        # A second upload goes into the same block.
        self.client.files["d"] = jpeg((1, 2, 3))
        self.deliver(photo(4, "d"))
        body = self.body()
        self.assertEqual((body.count(":::gallery"), body.count("](/api/images/")), (1, 4))
        self.assertTrue(body.rstrip().endswith(":::"))
        self.assertEqual(self.client.downloaded, ["a", "b", "c", "d"])  # the largest size, not the thumbnail
        self.assertTrue(any("已加入 3 張到〈2026 日本旅行〉" in sent for _, sent in self.client.sent))
        self.assertIn("壓縮", self.last_reply())
        self.assertEqual(PendingPhoto.objects.count(), 0)
        version = Document.objects.get(pk=self.album.pk).versions.get(pk=Document.objects.get(pk=self.album.pk).current_version_id)
        self.assertIn(version.note, ("Telegram 上傳 1 張",))
        self.assertEqual(version.created_by, self.admin)

    def test_files_keep_the_original_and_skip_the_compression_note(self):
        self.choose_album()
        self.client.files["f"] = jpeg()
        self.deliver(photo(1, "f", as_file=True))
        self.assertNotIn("壓縮", self.last_reply())
        self.assertEqual(self.body().count("/api/images/"), 1)

    def test_default_album_and_none_chosen(self):
        self.client.files["a"] = jpeg()
        self.deliver(photo(1, "a"))
        self.assertIn("還沒有選相簿", self.last_reply())
        self.assertEqual(self.client.downloaded, [])
        TelegramConfig.objects.filter(pk=1).update(default_album=self.album)
        self.deliver(photo(2, "a"))
        self.assertIn("已加入 1 張", self.last_reply())

    def test_bad_photos_are_reported_the_rest_go_in(self):
        self.choose_album()
        self.client.files["good"] = jpeg()
        self.client.files["bad"] = b"not a picture"
        self.deliver(photo(1, "good", group="g"), photo(2, "bad", group="g"), photo(3, "gone", group="g"))
        reply = self.last_reply()
        self.assertIn("已加入 1 張", reply)
        self.assertIn("2 張沒有上傳", reply)
        self.assertIn("只接受 PNG、JPEG、GIF 或 WebP", reply)

    def test_videos_big_files_and_switched_off(self):
        self.choose_album()
        video = text(1, "")
        video["message"]["video"] = {"file_id": "v"}
        self.deliver(video)
        self.assertIn("目前只支援相片", self.last_reply())
        self.deliver(photo(2, "huge", size=uploads.MAX_BYTES + 1))
        self.assertIn("超過 20 MB", self.last_reply())
        TelegramConfig.objects.filter(pk=1).update(uploads_enabled=False)
        self.deliver(photo(3, "a"))
        self.assertIn("目前沒有開放上傳", self.last_reply())
        self.assertEqual(self.client.downloaded, [])

    def test_daily_limit(self):
        self.choose_album()
        TelegramLink.objects.filter(pk=self.link.pk).update(uploads_day=timezone.localdate(), uploads_count=uploads.DAILY)
        self.deliver(photo(1, "a"))
        self.assertIn("今天的上傳已達上限", self.last_reply())
        self.assertEqual(PendingPhoto.objects.count(), 0)

    def test_a_conflicting_save_is_retried(self):
        self.choose_album()
        self.client.files["a"] = jpeg()
        real = services.add_upload
        calls = []

        def busy(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise services.VersionConflict()
            return real(*args, **kwargs)
        from unittest.mock import patch
        with patch.object(services, "add_upload", side_effect=busy):
            self.deliver(photo(1, "a"))
        self.assertEqual(len(calls), 2)
        self.assertIn("已加入 1 張", self.last_reply())

    def test_strangers_photos_are_never_downloaded(self):
        self.choose_album()
        self.client.files["a"] = jpeg()
        self.deliver(photo(1, "a", user_id=9009), press(2, f"album:{self.album.pk}", user_id=9009))
        self.assertEqual(self.client.downloaded, [])
        self.assertEqual(PendingPhoto.objects.count(), 0)
        self.assertEqual(service.ignored_last_day(), 2)

    def test_trashed_albums_are_not_used(self):
        self.choose_album()
        services.change_document(self.admin, self.album.pk, None)
        self.client.files["a"] = jpeg()
        self.deliver(photo(1, "a"))
        self.assertIn("還沒有選相簿", self.last_reply())

    def test_stale_pending_rows_are_dropped(self):
        PendingPhoto.objects.create(link=self.link, group="g", file_id="x", message_id=1)
        PendingPhoto.objects.update(received_at=timezone.now() - timedelta(hours=2))
        self.assertEqual(uploads.prune(), 1)


class BlockTests(TestCase):
    P = ["![a](/api/images/1/)", "![b](/api/images/2/)"]

    def test_new_block_at_the_end(self):
        self.assertEqual(uploads.add_pictures("# 標題\n", self.P), "# 標題\n\n:::gallery\n![a](/api/images/1/)\n![b](/api/images/2/)\n:::\n")
        self.assertTrue(uploads.add_pictures("# 標題", self.P, "masonry").count(":::gallery masonry"))

    def test_into_the_last_block_before_text_after_it(self):
        text = ":::gallery\n![x](/api/images/0/)\n:::\n\n:::gallery grid\n![y](/api/images/9/)\n:::\n\n後記\n"
        result = uploads.add_pictures(text, self.P)
        self.assertEqual(result.count(":::gallery"), 2)
        self.assertIn("![y](/api/images/9/)\n![a](/api/images/1/)\n![b](/api/images/2/)\n:::\n\n後記", result)

    def test_text_inside_the_block_stays_a_separate_paragraph(self):
        result = uploads.add_pictures(":::gallery\n![y](/api/images/9/)\n\n說明文字\n:::\n", self.P)
        self.assertIn("說明文字\n\n![a](/api/images/1/)", result)

    def test_unclosed_block_and_code_fences(self):
        self.assertEqual(uploads.add_pictures(":::gallery\n![y](/api/images/9/)", self.P),
                         ":::gallery\n![y](/api/images/9/)\n![a](/api/images/1/)\n![b](/api/images/2/)\n:::\n")
        fenced = "```\n:::gallery\n:::\n```\n"
        self.assertEqual(uploads.add_pictures(fenced, self.P).count(":::gallery\n![a]"), 1)
        self.assertTrue(uploads.add_pictures(fenced, self.P).startswith(fenced))
        indented = "    :::gallery\n"
        self.assertEqual(uploads.last_block(indented.split("\n")), None)

    def test_relabel(self):
        self.assertIsNone(uploads.relabel("# 沒有區塊\n", "grid"))
        self.assertEqual(uploads.relabel(":::gallery\n:::\n", "grid"), ":::gallery grid\n:::\n")
        self.assertIsNone(uploads.relabel(":::gallery grid\n:::\n", "grid"))
        self.assertEqual(uploads.relabel(":::gallery grid\n:::\n", ""), ":::gallery\n:::\n")
