from datetime import timedelta

from django.utils import timezone

from documents import services as documents
from documents.models import DocumentImage
from mistakes import services
from mistakes.models import MistakeItem, MistakeSettings
from users.models import User

from . import notebooks, uploads
from .models import Outbox, PendingPhoto, TelegramConfig, TelegramLink
from .test_uploads import UploadFixture, jpeg, photo, press, text


class NotebookUploadTests(UploadFixture):
    def setUp(self):
        super().setUp()
        self.switch(True)
        self.book = services.create_notebook(self.admin, {"title": "二次函數"})
        for number, name in enumerate("abcde"):
            self.client.files[name] = jpeg((number * 40, 90, 120))

    def switch(self, on):
        MistakeSettings.objects.update_or_create(pk=1, defaults={"enabled": on})

    def pick(self):
        self.messenger.handle(press(1, f"mistake:{self.book.pk}"))
        self.messenger.send_due(timezone.now() + timedelta(seconds=10))

    def items(self, book=None):
        return list(MistakeItem.objects.filter(document=book or self.book, deleted_at=None))

    def labels(self):
        markup = Outbox.objects.filter(event="reply").order_by("pk").last().markup or {"inline_keyboard": []}
        return [button["text"] for row in markup["inline_keyboard"] for button in row]

    def test_choosing(self):
        self.deliver(text(1, "/mistake"))
        self.assertEqual(self.labels(), ["二次函數"])  # no albums, and no 搜尋… for this few
        self.pick()
        self.assertIn("之後的相片會放進〈二次函數〉", self.last_reply())
        self.deliver(text(2, "/mistake"))
        self.assertEqual(self.labels(), ["二次函數（目前）"])
        self.deliver(text(3, "/mistake 三角"))
        self.assertIn("找不到「三角」", self.last_reply())
        for number in range(uploads.RECENT):
            services.create_notebook(self.admin, {"title": f"三角 {number}"})
        self.deliver(text(4, "/mistake"))
        self.assertEqual((len(self.labels()), self.labels()[0], self.labels()[-1]), (uploads.RECENT + 2, "二次函數（目前）", "搜尋…"))
        self.deliver(press(5, "mistake:search"), text(6, "三角 3"))
        self.assertEqual(self.labels(), ["三角 3"])
        self.deliver(press(7, f"mistake:{self.album.pk}"))
        self.assertIn("已經不存在", self.last_reply())
        self.deliver(press(8, "mistake:not-a-uuid"))
        self.assertIn("已經不存在", self.last_reply())
        self.assertEqual(TelegramLink.objects.get(pk=self.link.pk).current_notebook, self.book)

    def test_each_photo_is_a_question_in_order(self):
        self.pick()
        self.deliver(photo(12, "b", group="g"), photo(11, "a", group="g", caption="第 5 題\n忘了 [負號]"), photo(13, "c", group="g"))
        found = self.items()
        self.assertEqual([item.note for item in found], ["第 5 題\n忘了 [負號]", "", ""])
        self.assertEqual({item.created_by for item in found}, {self.admin})
        self.assertIn("已加入〈二次函數〉第 1–3 題", self.last_reply())
        self.assertIn("壓縮", self.last_reply())
        self.deliver(photo(14, "d", as_file=True))
        item = self.items()[3]
        self.assertIn("第 4 題", self.last_reply())
        self.assertIn(f"/app/docs/{self.book.pk}/questions/{item.pk}/", self.last_reply())
        self.assertNotIn("壓縮", self.last_reply())
        self.assertEqual((self.album.versions.count(), self.book.versions.count()), (1, 1))
        self.assertEqual(PendingPhoto.objects.count(), 0)

    def test_failures_are_told_and_the_rest_go_in(self):
        self.pick()
        self.client.files["bad"] = b"not a picture"
        self.deliver(photo(1, "a"))
        self.deliver(photo(2, "a", group="g"), photo(3, "bad", group="g"), photo(4, "b", group="g"), photo(5, "gone", group="g"))
        reply = self.last_reply()
        for words in ("部分沒有上傳", "第 2 題", "3 張沒有上傳", "這張照片已經是第 1 題", "只接受 PNG、JPEG、GIF 或 WebP"):
            self.assertIn(words, reply)
        self.assertEqual(len(self.items()), 2)

    def test_back_to_an_album(self):
        self.pick()
        self.deliver(text(1, "/album"))
        self.assertIn("目前放進錯題本", self.last_reply())
        self.deliver(press(2, f"album:{self.album.pk}"), photo(3, "a"))
        self.assertIn("已加入 1 張到〈2026 日本旅行〉", self.last_reply())
        self.assertEqual(self.items(), [])
        self.pick()
        self.deliver(press(4, "album:new"), text(5, "社團"), photo(6, "b"))
        self.assertIn("已加入 1 張到〈社團〉", self.last_reply())
        self.assertEqual(self.items(), [])

    def test_photos_sent_before_switching_stay_where_they_were_meant(self):
        self.pick()
        other = services.create_notebook(self.admin, {"title": "英文"})
        self.deliver(photo(1, "a", group="g"), photo(2, "b", group="g"), press(3, f"mistake:{other.pk}"), photo(4, "c"),
                     press(5, f"album:{self.album.pk}"), photo(6, "d"), press(7, "album:new"), text(8, "新的"))
        self.assertEqual((len(self.items()), len(self.items(other))), (2, 1))
        self.assertEqual(DocumentImage.objects.filter(document=self.album).count(), 1)

    def test_a_missing_notebook_never_turns_to_an_album(self):
        TelegramConfig.objects.filter(pk=1).update(default_album=self.album)
        self.choose_album()
        self.pick()
        self.switch(False)
        self.deliver(photo(1, "a"), photo(2, "b"))
        self.assertIn("錯題本目前沒有開放", self.last_reply())
        self.switch(True)
        documents.change_document(self.admin, self.book.pk, None)  # to the trash
        self.deliver(photo(3, "a"))
        self.assertIn("選好的錯題本已經不存在", self.last_reply())
        TelegramLink.objects.filter(pk=self.link.pk).update(current_notebook=None)  # what deleting it for good leaves
        self.deliver(photo(4, "a"))
        self.assertIn("選好的錯題本已經不存在", self.last_reply())
        self.assertEqual(DocumentImage.objects.count(), 0)
        self.assertEqual(self.client.downloaded, [])

    def test_switched_off(self):
        self.switch(False)
        self.deliver(text(1, "/mistake"))
        self.assertIn("錯題本目前沒有開放", self.last_reply())
        self.pick()
        self.assertIn("錯題本目前沒有開放", self.last_reply())
        self.deliver(text(2, "/help"))
        self.assertNotIn("/mistake", self.last_reply())
        self.switch(True)
        self.deliver(text(3, "/help"))
        self.assertIn("/mistake", self.last_reply())
        self.assertEqual(TelegramLink.objects.get(pk=self.link.pk).uploads_to, "album")

    def test_only_linked_admins(self):
        self.pick()
        self.deliver(press(1, f"mistake:{self.book.pk}", user_id=9009), photo(2, "a", user_id=9009))
        User.objects.filter(pk=self.admin.pk).update(role=User.Role.EDITOR)
        self.deliver(photo(3, "a"))
        self.assertEqual((self.items(), self.client.downloaded), ([], []))

    def test_the_shared_limits(self):
        self.pick()
        TelegramLink.objects.filter(pk=self.link.pk).update(uploads_day=timezone.localdate(), uploads_count=uploads.DAILY)
        self.deliver(photo(1, "a"))
        self.assertIn("今天的上傳已達上限", self.last_reply())
        TelegramConfig.objects.filter(pk=1).update(uploads_enabled=False)
        self.deliver(photo(2, "a"))
        self.assertIn("目前沒有開放上傳", self.last_reply())
        self.assertEqual(self.items(), [])

    def test_ranges(self):
        self.assertEqual(notebooks.ranges([8, 3, 4, 5]), "第 3–5、8 題")
        self.assertEqual(notebooks.ranges([7]), "第 7 題")

    def test_a_group_still_arriving_waits(self):
        self.pick()
        self.deliver(photo(1, "a", group="g"), later=False)
        self.assertEqual(uploads.flush(self.client, timezone.now()), 0)
        self.assertEqual(uploads.flush(self.client, timezone.now() + timedelta(seconds=10)), 1)
        self.assertEqual(len(self.items()), 1)
