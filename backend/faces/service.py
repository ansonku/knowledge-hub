"""The faces service (docs/docs/AI_SERVICE_PLAN.md, 處理流程): `python manage.py faces`.

One process, held by a database advisory lock, because the vectors it compares live in its memory. It sends each
picture waiting to the ai service, stores the faces, suggests who they probably are, keeps suggestions current as
admins confirm faces, and answers 找出其他照片 jobs. One picture at a time, newest first."""
import io
import time
from datetime import timedelta

from django.db import OperationalError, close_old_connections, connections, transaction
from django.utils import timezone
from PIL import Image, UnidentifiedImageError

from documents import storage
from documents.models import Document, DocumentImage

from . import changes, packages
from .client import Client, Refused, Unreachable
from .matching import NONE, Index, to_bytes
from .models import Face, FaceChange, FaceJob, FaceServiceState, FaceSettings, ImageFaceState

LOCK_KEY = 0x4B48_4643  # "KHFC"
SEND_SIDE = 1600
JPEG_QUALITY = 90
# A face is matched automatically only when it is clear enough (docs: face.quality).
MIN_SCORE = 0.6
MIN_BLUR = 25.0
MAX_YAW = 45.0
RETRIES = [timedelta(minutes=1), timedelta(minutes=10), timedelta(hours=1)]
IDLE_SECONDS = 10
WAIT_SECONDS = 30
HEARTBEAT_SECONDS = 15
HEALTH_SECONDS = 30
HOUSEKEEPING_SECONDS = 3600
KEEP_CHANGES = timedelta(days=1)
# Boxes from two looks at the same picture overlapping this much are the same face.
SAME_FACE = 0.5


def overlap(face, box):
    """Intersection over union of a stored face and a box (fractions of the picture)."""
    x, y, width, height = box
    left, top = max(face.x, x), max(face.y, y)
    right, bottom = min(face.x + face.width, x + width), min(face.y + face.height, y + height)
    inter = max(0.0, right - left) * max(0.0, bottom - top)
    union = face.width * face.height + width * height - inter
    return inter / union if union > 0 else 0.0


def is_usable(score, size, blur, yaw, settings):
    return score >= MIN_SCORE and size >= settings.min_size and blur >= MIN_BLUR and abs(yaw) <= MAX_YAW


def prepared(image):
    """The stored picture as a JPEG of at most SEND_SIDE pixels, and how many stored pixels one sent pixel is."""
    with Image.open(storage.root() / image.path) as source:
        source.seek(0)  # the first frame of an animation
        picture = source.convert("RGB")
    width = picture.width
    picture.thumbnail((SEND_SIDE, SEND_SIDE))
    output = io.BytesIO()
    picture.save(output, "JPEG", quality=JPEG_QUALITY)
    return output.getvalue(), width / picture.width


def waiting():
    """The next picture to look at: never looked at (newest first), then retries that are due.
    Photos of exam questions are left out: whoever is printed on them is nobody to name."""
    fresh = DocumentImage.objects.filter(face_state__isnull=True).exclude(document__presentation=Document.Presentation.MISTAKES).order_by("-created_at").first()
    if fresh:
        return fresh
    due = (ImageFaceState.objects.filter(status=ImageFaceState.Status.RETRY, next_attempt_at__lte=timezone.now())
           .select_related("image").order_by("next_attempt_at").first())
    return due.image if due else None


class FaceService:
    def __init__(self, client=None, say=print, sleep=time.sleep):
        self.client = client or Client()
        self.say = say
        self.sleep = sleep
        self.index = None
        self.lock_connection = None
        self.timers = {}
        self.ready = False

    # ---- the lock ---------------------------------------------------------------------------------------
    def acquire(self):
        try:
            if self.lock_connection is not None:
                with self.lock_connection.cursor() as cursor:
                    cursor.execute("SELECT 1")
                return True
        except Exception:
            self.release()
        connection = connections.create_connection("default")
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_try_advisory_lock(%s)", [LOCK_KEY])
                held = cursor.fetchone()[0]
        except OperationalError:
            connection.close()
            return False
        if not held:
            connection.close()
            return False
        self.lock_connection = connection
        return True

    def release(self):
        if self.lock_connection is not None:
            try:
                self.lock_connection.close()
            except Exception:
                pass
        self.lock_connection = None

    def due(self, name, every):
        moment = time.monotonic()
        if moment - self.timers.get(name, -every) >= every:
            self.timers[name] = moment
            return True
        return False

    # ---- state ------------------------------------------------------------------------------------------
    def report(self, state, detail="", **extra):
        FaceServiceState.current()
        FaceServiceState.objects.filter(pk=1).update(ai_state=state, ai_detail=detail[:500], **extra)

    def check_ai(self, settings):
        """True when the ai service answers and has the package's models."""
        try:
            health = self.client.health()
        except Unreachable as failure:
            self.report("unreachable", str(failure))
            return False
        model = health.get("models", {}).get(settings.package, {})
        extra = {"ai_memory_bytes": health.get("memory_bytes"), "ai_loaded": bool(model.get("loaded"))}
        if not model.get("downloaded"):
            self.report("model_missing", **extra)
            return False
        self.report("ok", **extra)
        return True

    # ---- the index --------------------------------------------------------------------------------------
    def current_index(self, settings):
        recognizer = packages.recognizer(settings.package)
        if self.index is None or self.index.recognizer != recognizer:
            self.index = Index()
            self.index.load(recognizer)
            self.refresh(settings)
        return self.index

    def catch_up(self, settings):
        if self.index.catch_up():
            self.refresh(settings)

    def refresh(self, settings):
        """Store the suggestions that changed since people's centroids did."""
        changed = self.index.refresh(settings)
        if not changed:
            return 0
        faces = list(Face.objects.filter(pk__in=changed, state__in=[Face.State.UNNAMED, Face.State.SUGGESTED]))
        for face in faces:
            suggestion = changed[face.pk]
            face.suggested_person_id, face.suggested_score, face.second_score = suggestion.person, suggestion.score, suggestion.second
            face.state = Face.State.SUGGESTED if suggestion.person else Face.State.UNNAMED
            self.index.faces[face.pk].state = face.state
        Face.objects.bulk_update(faces, ["state", "suggested_person", "suggested_score", "second_score"], batch_size=500)
        return len(faces)

    # ---- pictures ---------------------------------------------------------------------------------------
    def process(self, image, settings):
        """Look at one picture. Returns False when the ai service could not take it (try again later)."""
        started = time.monotonic()
        try:
            jpeg, scale = prepared(image)
        except (FileNotFoundError, UnidentifiedImageError, OSError, ValueError) as failure:
            self.finish(image, settings, ImageFaceState.Status.FAILED, f"無法讀取圖片：{type(failure).__name__}")
            return True
        try:
            result = self.client.analyze(settings.package, jpeg)
        except Unreachable as failure:
            self.report("unreachable", str(failure))
            return False
        except Refused as failure:
            if failure.code == "model_missing":
                self.report("model_missing")
                return False
            if failure.code == "bad_image":
                self.finish(image, settings, ImageFaceState.Status.FAILED, failure.detail or "ai 服務無法讀取這張圖片")
            else:
                self.retry(image, settings, f"ai 服務回應 {failure.status} {failure.code}")
            return True
        self.store(image, result, scale, settings, int((time.monotonic() - started) * 1000))
        return True

    @transaction.atomic
    def store(self, image, result, scale, settings, duration):
        if not DocumentImage.objects.filter(pk=image.pk).exists():
            return  # deleted meanwhile
        # Looked at before (全部重新處理, another model): a new face over an old one keeps the old one's row and
        # what admins said about it (docs: 換模型); old faces nobody named go; named ones nothing matched stay.
        old = list(Face.objects.filter(image=image, manual=False))
        taken, touched, saved = set(), set(), []
        for found in result["faces"]:
            quality = found["quality"]
            size = round(quality["size"] * scale)
            usable = is_usable(found["score"], size, quality["blur"], quality["yaw"], settings)
            match = max((face for face in old if face.pk not in taken), default=None,
                        key=lambda face: overlap(face, found["box"]))
            if match is not None and overlap(match, found["box"]) >= SAME_FACE:
                face = match
                taken.add(face.pk)
                touched.add(face.person_id)
            else:
                face = Face(image=image)
            face.x, face.y, face.width, face.height = found["box"]
            face.landmarks, face.score, face.size = found["landmarks"], found["score"], size
            face.blur, face.yaw, face.usable = quality["blur"], quality["yaw"], usable
            face.embedding = to_bytes(found["embedding"])
            face.detector, face.recognizer = result["model"]["detector"], result["model"]["recognizer"]
            if face.state in (Face.State.UNNAMED, Face.State.SUGGESTED):
                rejected = frozenset(face.rejections.values_list("person_id", flat=True)) if face.pk else frozenset()
                suggestion = self.index.suggest(found["embedding"], rejected, settings) if usable else NONE
                face.state = Face.State.SUGGESTED if suggestion.person else Face.State.UNNAMED
                face.suggested_person_id, face.suggested_score, face.second_score = suggestion.person, suggestion.score, suggestion.second
            face.save()
            saved.append(face.pk)
        gone = [face.pk for face in old if face.pk not in taken and face.state in (Face.State.UNNAMED, Face.State.SUGGESTED)]
        Face.objects.filter(pk__in=gone).delete()
        changes.faces(saved)
        if touched - {None}:
            from .operations import recompute
            recompute(touched)
        self.finish(image, settings, ImageFaceState.Status.DONE, duration=duration)

    def finish(self, image, settings, status, error="", duration=None):
        ImageFaceState.objects.update_or_create(image=image, defaults={
            "status": status, "package": settings.package, "error": error[:500], "processed_at": timezone.now(),
            "duration_ms": duration, "next_attempt_at": None,
        })

    def retry(self, image, settings, error):
        state = ImageFaceState.objects.filter(image=image).first()
        attempts = (state.attempts if state and state.status == ImageFaceState.Status.RETRY else 0) + 1
        if attempts > len(RETRIES):
            ImageFaceState.objects.filter(image=image).update(status=ImageFaceState.Status.FAILED, attempts=attempts,
                                                              error=error[:500], next_attempt_at=None)
            return
        ImageFaceState.objects.update_or_create(image=image, defaults={
            "status": ImageFaceState.Status.RETRY, "package": settings.package, "attempts": attempts, "error": error[:500],
            "next_attempt_at": timezone.now() + RETRIES[attempts - 1], "processed_at": timezone.now(),
        })

    # ---- jobs -------------------------------------------------------------------------------------------
    def jobs(self, settings):
        for job in FaceJob.objects.filter(status=FaceJob.Status.PENDING).order_by("pk")[:10]:
            found = self.index.similar(job.person_id, job.threshold if job.threshold is not None else settings.threshold)
            job.result = [{"face": face, "score": score} for face, score in found]
            job.status, job.finished_at = FaceJob.Status.DONE, timezone.now()
            job.save(update_fields=["result", "status", "finished_at"])

    def fail_jobs(self, reason):
        FaceJob.objects.filter(status=FaceJob.Status.PENDING).update(
            status=FaceJob.Status.FAILED, error=reason, finished_at=timezone.now())

    def housekeeping(self):
        now = timezone.now()
        seen = self.index.seen if self.index else 0
        FaceChange.objects.filter(created_at__lt=now - KEEP_CHANGES, pk__lte=seen).delete()
        FaceJob.objects.filter(created_at__lt=now - timedelta(days=1)).delete()

    # ---- the loop ---------------------------------------------------------------------------------------
    def step(self):
        """One round. Returns how long to wait before the next."""
        close_old_connections()
        if self.due("heartbeat", HEARTBEAT_SECONDS):
            FaceServiceState.current()
            FaceServiceState.objects.filter(pk=1).update(seen_at=timezone.now())
        settings = FaceSettings.current()
        if not settings.enabled:
            self.report("disabled")
            self.fail_jobs("人臉辨識已關閉")
            self.index, self.ready = None, False
            return WAIT_SECONDS
        index = self.current_index(settings)
        self.catch_up(settings)
        self.jobs(settings)
        if self.due("housekeeping", HOUSEKEEPING_SECONDS):
            self.housekeeping()
        if settings.paused:
            self.report("paused")
            return IDLE_SECONDS
        if not self.ready or self.due("health", HEALTH_SECONDS):
            self.ready = self.check_ai(settings)
            if not self.ready:
                return WAIT_SECONDS
        image = waiting()
        if image is None:
            return IDLE_SECONDS
        if not self.process(image, settings):
            self.ready = False
            return WAIT_SECONDS
        index.catch_up()
        return 0

    def run_forever(self):
        self.say("faces 服務已啟動")
        while not self.acquire():
            self.say("另一個 faces 服務正在執行，30 秒後再試")
            self.sleep(WAIT_SECONDS)
        try:
            while True:
                if not self.acquire():
                    self.sleep(WAIT_SECONDS)
                    continue
                try:
                    pause = self.step()
                except Exception as failure:  # keep running; the next round starts afresh
                    self.say(f"faces 服務發生錯誤：{type(failure).__name__}: {failure}")
                    self.index, self.ready = None, False
                    pause = WAIT_SECONDS
                if pause:
                    self.sleep(pause)
        finally:
            self.release()
