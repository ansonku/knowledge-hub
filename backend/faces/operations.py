"""What admins do with faces and people (docs/docs/AI_SERVICE_PLAN.md). The admin pages (F3–F5) call these.

Each change records FaceChange rows so the faces service brings its vectors up to date, and recomputes the
centroids of the people it touches: the mean of their confirmed faces' vectors."""
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from users.lifecycle import audit

from . import changes, packages
from .matching import from_bytes, to_bytes, unit_mean
from .models import Face, FaceChange, FaceJob, FaceRejection, FaceServiceState, FaceSettings, ImageFaceState, Person

MAX_NAME = 60


def clean_name(name):
    name = " ".join((name or "").split())
    if not name:
        raise ValidationError("請輸入名字。")
    if len(name) > MAX_NAME:
        raise ValidationError(f"名字最多 {MAX_NAME} 個字。")
    return name


def recompute(person_ids):
    """Centroids of these people from their confirmed faces made by the current recognizer."""
    recognizer = packages.recognizer(FaceSettings.current().package)
    for person in Person.objects.filter(pk__in=[pk for pk in set(person_ids) if pk]):
        confirmed = Face.objects.filter(person=person, state=Face.State.CONFIRMED)
        vectors = [from_bytes(data) for data in confirmed.filter(recognizer=recognizer, manual=False).values_list("embedding", flat=True)]
        centroid = unit_mean(vectors)
        person.centroid = to_bytes(centroid) if centroid is not None else None
        person.centroid_model = recognizer if centroid is not None else ""
        person.confirmed_count = confirmed.count()
        if person.cover_face_id and not confirmed.filter(pk=person.cover_face_id).exists():
            person.cover_face = None
        person.save(update_fields=["centroid", "centroid_model", "confirmed_count", "cover_face", "updated_at"])
    changes.people(person_ids)


def _faces(face_ids):
    faces = list(Face.objects.select_for_update().filter(pk__in=face_ids))
    if len(faces) != len(set(face_ids)):
        raise ValidationError("有些臉已經不存在，請重新整理。")
    return faces


@transaction.atomic
def confirm(actor, face_ids, person):
    """These faces are this person."""
    faces = _faces(face_ids)
    touched = {person.pk} | {face.person_id for face in faces}
    now = timezone.now()
    Face.objects.filter(pk__in=face_ids).update(
        state=Face.State.CONFIRMED, person=person, suggested_person=None, suggested_score=None, second_score=None,
        confirmed_by=actor, confirmed_at=now,
    )
    FaceRejection.objects.filter(face_id__in=face_ids, person=person).delete()
    changes.faces(face_ids)
    recompute(touched)
    if person.cover_face_id is None:
        Person.objects.filter(pk=person.pk).update(cover_face_id=_best(person))
    return person


def _best(person):
    """The clearest confirmed face: the default picture of a person."""
    return (Face.objects.filter(person=person, state=Face.State.CONFIRMED).order_by("-usable", "-size", "-blur")
            .values_list("pk", flat=True).first())


@transaction.atomic
def name(actor, face_ids, text):
    """These faces are the person called text, made when there is none yet."""
    person, created = Person.objects.get_or_create(name=clean_name(text), defaults={"created_by": actor})
    if created:
        audit("face_person_created", actor, actor, person=person.pk, name=person.name)
    return confirm(actor, face_ids, person)


@transaction.atomic
def reject(actor, face_ids, person):
    """These faces are not this person: never suggest it for them again, and undo a confirmation."""
    faces = _faces(face_ids)
    FaceRejection.objects.bulk_create([FaceRejection(face=face, person=person) for face in faces], ignore_conflicts=True)
    for face in faces:
        if face.person_id == person.pk or face.suggested_person_id == person.pk:
            face.state, face.person = Face.State.UNNAMED, None
            face.suggested_person, face.suggested_score, face.second_score = None, None, None
            face.confirmed_by, face.confirmed_at = None, None
            face.save()
    changes.faces(face_ids)
    recompute([person.pk])


@transaction.atomic
def unassign(actor, face_ids):
    """Back to 未命名 (移出): the faces stay, their person loses them."""
    faces = _faces(face_ids)
    touched = {face.person_id for face in faces}
    Face.objects.filter(pk__in=face_ids).update(state=Face.State.UNNAMED, person=None, confirmed_by=None, confirmed_at=None)
    changes.faces(face_ids)
    recompute(touched)


@transaction.atomic
def ignore(actor, face_ids, ignored=True):
    """A stranger or a face not worth naming (忽略); it is never matched. ignored=False takes it back."""
    faces = _faces(face_ids)
    touched = {face.person_id for face in faces}
    if ignored:
        Face.objects.filter(pk__in=face_ids).update(
            state=Face.State.IGNORED, person=None, suggested_person=None, suggested_score=None, second_score=None,
            confirmed_by=None, confirmed_at=None,
        )
    else:
        Face.objects.filter(pk__in=face_ids, state=Face.State.IGNORED).update(state=Face.State.UNNAMED)
    changes.faces(face_ids)
    recompute(touched)


@transaction.atomic
def rename(actor, person, text):
    text = clean_name(text)
    if Person.objects.filter(name=text).exclude(pk=person.pk).exists():
        raise ValidationError("已經有人叫這個名字；要把兩個人合在一起，請用「合併到…」。")
    old, person.name = person.name, text
    person.save(update_fields=["name", "updated_at"])
    audit("face_person_renamed", actor, actor, person=person.pk, old=old, name=text)


@transaction.atomic
def hide(actor, person, hidden=True):
    person.hidden = hidden
    person.save(update_fields=["hidden", "updated_at"])


@transaction.atomic
def set_cover(actor, person, face):
    if face.person_id != person.pk or face.state != Face.State.CONFIRMED:
        raise ValidationError("只能選這個人已確認的臉。")
    person.cover_face = face
    person.save(update_fields=["cover_face", "updated_at"])


@transaction.atomic
def merge(actor, source, target):
    """Everything of source becomes target's; source goes."""
    if source.pk == target.pk:
        raise ValidationError("不能合併到同一個人。")
    moved = list(Face.objects.filter(person=source).values_list("pk", flat=True))
    Face.objects.filter(person=source).update(person=target)
    pointed = list(Face.objects.filter(suggested_person=source).values_list("pk", flat=True))
    Face.objects.filter(suggested_person=source).update(state=Face.State.UNNAMED, suggested_person=None,
                                                         suggested_score=None, second_score=None)
    for face, person in FaceRejection.objects.filter(person=source).values_list("face_id", "person_id"):
        FaceRejection.objects.get_or_create(face_id=face, person=target)
    audit("face_people_merged", actor, actor, merged=source.pk, merged_name=source.name, person=target.pk, name=target.name)
    source.delete()
    changes.faces(moved + pointed)
    recompute([target.pk])


@transaction.atomic
def delete_person(actor, person):
    """The person goes; their faces go back to 未命名."""
    faces = list(Face.objects.filter(person=person).values_list("pk", flat=True))
    faces += list(Face.objects.filter(suggested_person=person).values_list("pk", flat=True))
    Face.objects.filter(person=person).update(state=Face.State.UNNAMED, person=None, confirmed_by=None, confirmed_at=None)
    Face.objects.filter(suggested_person=person).update(state=Face.State.UNNAMED, suggested_person=None,
                                                        suggested_score=None, second_score=None)
    audit("face_person_deleted", actor, actor, person=person.pk, name=person.name, faces=len(faces))
    person.delete()
    changes.faces(faces)


@transaction.atomic
def delete_all(actor):
    """Every face, vector, person and mark goes, and face recognition is turned off. Pictures stay."""
    counts = {"faces": Face.objects.count(), "people": Person.objects.count()}
    Person.objects.update(cover_face=None)
    FaceJob.objects.all().delete()
    FaceRejection.objects.all().delete()
    Face.objects.all()._raw_delete(Face.objects.db)
    Person.objects.all()._raw_delete(Person.objects.db)
    ImageFaceState.objects.all().delete()
    FaceChange.objects.all().delete()
    changes.reset()
    settings = FaceSettings.current()
    settings.enabled, settings.updated_at, settings.updated_by = False, timezone.now(), actor
    settings.save()
    FaceServiceState.objects.filter(pk=1).update(ai_state="disabled")
    audit("face_data_deleted", actor, actor, **counts)


def request_similar(actor, person, threshold=None):
    """Ask the faces service for this person's other faces; the admin page polls the job."""
    return FaceJob.objects.create(person=person, requested_by=actor, threshold=threshold)

