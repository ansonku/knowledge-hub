from datetime import timedelta

import numpy as np
from django.core.exceptions import ValidationError
from django.utils import timezone

from documents.models import DocumentImage
from documents.test_images import ImageFixture, animated_gif, picture
from users.models import AuditLog

from . import operations
from .client import Refused, Unreachable
from .matching import Index, from_bytes
from .models import Face, FaceChange, FaceJob, FaceRejection, FaceServiceState, FaceSettings, ImageFaceState, Person
from .service import FaceService, waiting

MODEL = {"detector": "buffalo_l/det_10g", "recognizer": "buffalo_l/w600k_r50"}
RNG = np.random.default_rng(7)
BASES = {name: vector / np.linalg.norm(vector) for name, vector in
         ((name, RNG.normal(size=512).astype(np.float32)) for name in ("mom", "dad", "kid", "twin", "stranger"))}
# A twin close to kid, to show the margin.
BASES["twin"] = (BASES["kid"] * 0.8 + BASES["twin"] * 0.2) / np.linalg.norm(BASES["kid"] * 0.8 + BASES["twin"] * 0.2)


def like(name, noise=0.35):
    vector = BASES[name] + RNG.normal(size=512).astype(np.float32) * noise / np.sqrt(512)
    return (vector / np.linalg.norm(vector)).astype(np.float32)


def found(vector, box=(0.1, 0.1, 0.3, 0.4), size=120, score=0.9, blur=200.0, yaw=5.0):
    return {"box": list(box), "landmarks": [[0.2, 0.2]] * 5, "score": score,
            "quality": {"size": size, "blur": blur, "yaw": yaw}, "embedding": vector}


class FakeClient:
    """Stands in for the ai service: answers health and hands out scripted results, one per picture."""

    def __init__(self):
        self.results = []
        self.sent = []
        self.downloaded = True
        self.failure = None

    def health(self):
        if isinstance(self.failure, Unreachable):
            raise self.failure
        return {"models": {"buffalo_l": {"downloaded": self.downloaded, "loaded": True}}, "memory_bytes": 450_000_000}

    def analyze(self, package, jpeg):
        self.sent.append(jpeg)
        if self.failure:
            raise self.failure
        faces = self.results.pop(0) if self.results else []
        return {"model": MODEL, "width": 1600, "height": 1200, "faces": faces}


class FaceFixture(ImageFixture):
    def setUp(self):
        super().setUp()
        settings = FaceSettings.current()
        settings.enabled = True
        settings.save()
        self.ai = FakeClient()
        self.service = FaceService(client=self.ai, say=lambda text: None, sleep=lambda seconds: None)

    def image(self, color=(10, 20, 30), size=(64, 48)):
        return DocumentImage.objects.get(pk=self.uploaded(picture("PNG", size=size, color=color))["id"])

    def look(self, *faces, color=None):
        """Upload a picture and let the service look at it, finding these faces."""
        image = self.image(color or tuple(int(v) for v in RNG.integers(0, 255, 3)))
        self.ai.results.append(list(faces))
        self.work()
        return list(Face.objects.filter(image=image).order_by("pk"))

    def work(self, rounds=3):
        for _ in range(rounds):
            self.service.step()

    def person(self, name, *faces):
        person = operations.name(self.admin, [face.pk for face in faces], name)
        self.work(1)
        person.refresh_from_db()
        return person


class ProcessingTests(FaceFixture):
    def test_pictures_are_looked_at_newest_first_and_faces_stored(self):
        older = self.image((1, 1, 1))
        newer = self.image((2, 2, 2))
        self.assertEqual(waiting(), newer)
        self.ai.results = [[found(like("mom"), size=40)], []]
        self.work(2)
        self.assertIsNone(waiting())
        face = Face.objects.get()
        self.assertEqual(face.image, newer)
        self.assertEqual((face.detector, face.recognizer), (MODEL["detector"], MODEL["recognizer"]))
        np.testing.assert_allclose(from_bytes(face.embedding), BASES["mom"], atol=0.1)
        state = ImageFaceState.objects.get(image=older)
        self.assertEqual((state.status, state.package), ("done", "buffalo_l"))
        self.assertIsNotNone(state.duration_ms)
        self.assertEqual(FaceServiceState.current().ai_state, "ok")

    def test_small_pictures_are_sent_whole_and_sizes_count_in_stored_pixels(self):
        image = DocumentImage.objects.get(pk=self.uploaded(picture("JPEG", size=(3200, 1000)))["id"])
        self.ai.results = [[found(like("mom"), size=30)]]
        self.work(1)
        from PIL import Image
        import io
        with Image.open(io.BytesIO(self.ai.sent[-1])) as sent:
            self.assertEqual(sent.size, (1600, 500))
        face = Face.objects.get(image=image)
        # 30 sent pixels are 60 stored ones: wide enough (50).
        self.assertEqual((face.size, face.usable), (60, True))

    def test_unclear_faces_are_kept_but_not_matched(self):
        cases = [found(like("mom"), size=20), found(like("mom"), score=0.5), found(like("mom"), blur=3.0),
                 found(like("mom"), yaw=70.0), found(like("mom"))]
        faces = self.look(*cases)
        self.assertEqual([face.usable for face in faces], [False, False, False, False, True])

    def test_an_animation_sends_its_first_frame(self):
        DocumentImage.objects.get(pk=self.uploaded(animated_gif())["id"])
        self.work(1)
        self.assertEqual(len(self.ai.sent), 1)
        self.assertEqual(ImageFaceState.objects.get().status, "done")

    def test_a_missing_file_fails_without_the_ai_service(self):
        image = self.image()
        (self.storage / image.path).unlink()
        self.work(1)
        self.assertEqual(ImageFaceState.objects.get(image=image).status, "failed")
        self.assertEqual(self.ai.sent, [])

    def test_the_ai_service_away_or_without_models_leaves_pictures_waiting(self):
        image = self.image()
        self.ai.failure = Unreachable("connection refused")
        self.work()
        self.assertEqual(FaceServiceState.current().ai_state, "unreachable")
        self.ai.failure, self.ai.downloaded = None, False
        self.service.ready = False
        self.work()
        self.assertEqual(FaceServiceState.current().ai_state, "model_missing")
        self.assertFalse(ImageFaceState.objects.exists())
        self.ai.downloaded = True
        self.service.ready = False
        self.work()
        self.assertEqual(ImageFaceState.objects.get(image=image).status, "done")

    def test_refused_pictures_fail_and_errors_are_retried_three_times(self):
        bad = self.image((5, 5, 5))
        self.ai.failure = Refused(422, "bad_image", "圖片無法讀取")
        self.work(1)
        self.assertEqual((ImageFaceState.objects.get(image=bad).status, ImageFaceState.objects.get(image=bad).error),
                         ("failed", "圖片無法讀取"))
        flaky = self.image((6, 6, 6))
        self.ai.failure = Refused(500, "")
        for attempt in range(1, 5):
            self.work(1)
            state = ImageFaceState.objects.get(image=flaky)
            if attempt <= 3:
                self.assertEqual((state.status, state.attempts), ("retry", attempt))
                ImageFaceState.objects.filter(image=flaky).update(next_attempt_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(state.status, "failed")

    def test_nothing_happens_while_off_or_paused(self):
        self.image()
        settings = FaceSettings.current()
        settings.enabled = False
        settings.save()
        person = Person.objects.create(name="媽媽")
        job = operations.request_similar(self.admin, person)
        self.work()
        self.assertEqual(self.ai.sent, [])
        self.assertEqual(FaceServiceState.current().ai_state, "disabled")
        job.refresh_from_db()
        self.assertEqual((job.status, job.error), ("failed", "人臉辨識已關閉"))
        settings.enabled, settings.paused = True, True
        settings.save()
        self.work()
        self.assertEqual((self.ai.sent, FaceServiceState.current().ai_state), ([], "paused"))

    def test_only_one_service_runs(self):
        other = FaceService(client=self.ai)
        self.assertTrue(self.service.acquire())
        self.assertFalse(other.acquire())
        self.service.release()
        self.assertTrue(other.acquire())
        other.release()


class MatchingTests(FaceFixture):
    def test_confirmed_faces_make_a_centroid_and_similar_new_faces_are_suggested(self):
        first = self.look(found(like("mom")))[0]
        self.assertEqual(first.state, "unnamed")
        mom = self.person("媽媽", first, self.look(found(like("mom")))[0])
        self.assertEqual(mom.confirmed_count, 2)
        np.testing.assert_allclose(np.linalg.norm(from_bytes(mom.centroid)), 1.0, atol=1e-5)
        self.assertEqual(mom.cover_face_id is not None, True)
        new, stranger = self.look(found(like("mom")), found(like("stranger"), box=(0.6, 0.1, 0.2, 0.3)))
        self.assertEqual((new.state, new.suggested_person, stranger.state), ("suggested", mom, "unnamed"))
        self.assertGreater(new.suggested_score, 0.5)
        self.assertLess(new.second_score, 0.01)

    def test_a_close_second_person_means_no_suggestion(self):
        self.person("小明", self.look(found(like("kid")))[0])
        self.person("雙胞胎", self.look(found(like("twin")))[0])
        face = self.look(found(like("kid")))[0]
        self.assertEqual(face.state, "unnamed")
        self.assertIsNone(face.suggested_person)

    def test_existing_faces_get_suggestions_when_someone_is_named(self):
        waiting_faces = [self.look(found(like("dad")))[0] for _ in range(3)]
        self.assertTrue(all(face.state == "unnamed" for face in waiting_faces))
        dad = self.person("爸爸", waiting_faces[0])
        self.work(1)
        states = {face.pk: face.state for face in Face.objects.filter(pk__in=[face.pk for face in waiting_faces[1:]])}
        self.assertEqual(set(states.values()), {"suggested"})
        self.assertEqual(set(Face.objects.filter(pk__in=states).values_list("suggested_person", flat=True)), {dad.pk})

    def test_rejected_people_are_never_suggested_again(self):
        mom = self.person("媽媽", self.look(found(like("mom")))[0])
        face = self.look(found(like("mom")))[0]
        self.assertEqual(face.suggested_person, mom)
        operations.reject(self.admin, [face.pk], mom)
        self.work(1)
        face.refresh_from_db()
        self.assertEqual((face.state, face.suggested_person), ("unnamed", None))
        self.assertTrue(FaceRejection.objects.filter(face=face, person=mom).exists())
        # Naming more of her keeps it unnamed.
        operations.confirm(self.admin, [self.look(found(like("mom")))[0].pk], mom)
        self.work(1)
        face.refresh_from_db()
        self.assertEqual(face.state, "unnamed")

    def test_find_similar_lists_unconfirmed_faces_most_similar_first(self):
        mom = self.person("媽媽", self.look(found(like("mom")))[0])
        near = self.look(found(like("mom", 0.2)))[0]
        far = self.look(found(like("mom", 0.6)))[0]
        self.look(found(like("dad")))
        rejected = self.look(found(like("mom")))[0]
        operations.reject(self.admin, [rejected.pk], mom)
        job = operations.request_similar(self.admin, mom)
        self.work(1)
        job.refresh_from_db()
        self.assertEqual(job.status, "done")
        self.assertEqual([row["face"] for row in job.result], [near.pk, far.pk])
        self.assertGreater(job.result[0]["score"], job.result[1]["score"])

    def test_unassign_ignore_merge_and_delete_person(self):
        a, b = self.look(found(like("mom"))), self.look(found(like("mom")))
        mom = self.person("媽媽", a[0], b[0])
        operations.unassign(self.admin, [b[0].pk])
        mom.refresh_from_db()
        self.assertEqual(mom.confirmed_count, 1)
        operations.ignore(self.admin, [b[0].pk])
        self.work(1)
        b[0].refresh_from_db()
        self.assertEqual(b[0].state, "ignored")
        self.assertNotIn(b[0].pk, self.service.index.matrix()[0].tolist())
        operations.ignore(self.admin, [b[0].pk], ignored=False)
        mama = self.person("Mama", self.look(found(like("mom")))[0])
        operations.merge(self.admin, mama, mom)
        mom.refresh_from_db()
        self.assertEqual((mom.confirmed_count, Person.objects.filter(name="Mama").exists()), (2, False))
        self.assertTrue(AuditLog.objects.filter(action="face_people_merged").exists())
        operations.delete_person(self.admin, mom)
        self.assertEqual(set(Face.objects.values_list("state", flat=True)), {"unnamed"})
        self.work(1)
        self.assertEqual(self.service.index.people, {})

    def test_names_are_cleaned_and_must_stay_unique(self):
        face = self.look(found(like("mom")))[0]
        mom = self.person("  媽   媽 ", face)
        self.assertEqual(mom.name, "媽 媽")
        dad = self.person("爸爸", self.look(found(like("dad")))[0])
        with self.assertRaises(ValidationError):
            operations.rename(self.admin, dad, "媽 媽")
        with self.assertRaises(ValidationError):
            operations.name(self.admin, [face.pk], " ")
        with self.assertRaises(ValidationError):
            operations.set_cover(self.admin, dad, face)

    def test_delete_all_removes_everything_and_turns_recognition_off(self):
        mom = self.person("媽媽", self.look(found(like("mom")))[0])
        operations.request_similar(self.admin, mom)
        operations.delete_all(self.admin)
        self.assertEqual((Face.objects.count(), Person.objects.count(), ImageFaceState.objects.count(), FaceJob.objects.count()),
                         (0, 0, 0, 0))
        self.assertFalse(FaceSettings.current().enabled)
        self.assertTrue(DocumentImage.objects.exists())
        self.assertTrue(AuditLog.objects.filter(action="face_data_deleted").exists())

    def test_looking_again_keeps_named_faces_and_drops_unnamed_ones(self):
        image_faces = self.look(found(like("mom"), box=(0.1, 0.1, 0.2, 0.3)), found(like("stranger"), box=(0.6, 0.1, 0.2, 0.3)),
                                found(like("dad"), box=(0.4, 0.5, 0.1, 0.1)))
        mom = self.person("媽媽", image_faces[0])
        named_far = image_faces[2]
        dad = self.person("爸爸", named_far)
        image = image_faces[0].image
        ImageFaceState.objects.filter(image=image).delete()
        # The new look finds mom slightly moved and nothing else.
        self.ai.results.append([found(like("mom"), box=(0.11, 0.1, 0.2, 0.3))])
        self.work()
        kept = Face.objects.get(pk=image_faces[0].pk)
        self.assertEqual((kept.state, kept.person, round(kept.x, 2)), ("confirmed", mom, 0.11))
        self.assertFalse(Face.objects.filter(pk=image_faces[1].pk).exists())
        self.assertEqual(Face.objects.get(pk=named_far.pk).person, dad)


class IndexTests(FaceFixture):
    def test_the_index_follows_changes_and_reloads_after_a_reset(self):
        face = self.look(found(like("mom")))[0]
        index = Index()
        index.load(MODEL["recognizer"])
        self.assertIn(face.pk, index.faces)
        later = self.look(found(like("dad")))[0]
        index.catch_up()
        self.assertIn(later.pk, index.faces)
        DocumentImage.objects.filter(pk=later.image_id).delete()
        index.catch_up()
        self.assertNotIn(later.pk, index.faces)
        mom = self.person("媽媽", face)
        self.assertEqual(index.catch_up(), {mom.pk})
        self.assertIn(mom.pk, index.people)
        operations.delete_all(self.admin)
        self.assertIs(index.catch_up(), True)
        self.assertEqual((index.faces, index.people), ({}, {}))

    def test_changes_pruned_before_being_read_mean_a_full_reload(self):
        self.look(found(like("mom")))
        index = Index()
        index.load(MODEL["recognizer"])
        self.look(found(like("dad")))
        self.look(found(like("kid")))
        FaceChange.objects.filter(pk__lte=FaceChange.objects.order_by("-pk")[0].pk - 1).delete()
        self.assertIs(index.catch_up(), True)
        self.assertEqual(len(index.faces), 3)

    def test_changes_are_pruned_once_read_and_old(self):
        self.look(found(like("mom")))
        FaceChange.objects.update(created_at=timezone.now() - timedelta(days=2))
        self.service.housekeeping()
        self.assertFalse(FaceChange.objects.exists())
