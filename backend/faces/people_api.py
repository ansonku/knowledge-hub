"""F5: the people pages (docs/docs/AI_SERVICE_PLAN.md, 畫面 4–5). Admins only, never public.

Naming happens here: the faces nobody named yet are listed on the overview, and a person's 待確認 tab confirms or
rejects the faces suggested for them. Pictures of documents in the trash are left out everywhere."""
import hashlib

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Count, F, Q
from django.db.models.functions import Coalesce
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.views.decorators.cache import never_cache
from rest_framework import serializers
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from documents import images as image_files, storage
from documents.models import DocumentImage
from users.permissions import IsAdmin

from . import operations, service
from .models import Face, FaceJob, FaceSettings, Person

PAGE = 60
MAX_PAGE = 200
MAX_OFFSET = 1_000_000_000
FACE_SIDE = 160
# Around the face: a square this many times the face's longer side, so hair and chin show.
FACE_MARGIN = 1.6

VISIBLE = Q(image__document__is_trashed=False)
CONFIRMED = Q(state=Face.State.CONFIRMED) & VISIBLE


def invalid(failure):
    return ValidationError({"detail": failure.messages[0]})


def number_list(text, limit=10):
    try:
        return [int(part) for part in str(text or "").split(",") if part.strip()][:limit]
    except ValueError:
        raise ValidationError({"detail": "人物的編號不正確。"}) from None


def page_args(request):
    try:
        offset = min(MAX_OFFSET, max(0, int(request.query_params.get("offset", 0))))
        limit = min(MAX_PAGE, max(1, int(request.query_params.get("limit", PAGE))))
    except ValueError:
        raise ValidationError({"detail": "分頁參數不正確。"}) from None
    return offset, limit


# ---- What the pages get --------------------------------------------------------------------------------------
def reason(face, settings):
    """Why a face is not matched automatically, in a few words."""
    if face.usable:
        return ""
    if face.manual:
        return "手動框選"
    if face.size < settings.min_size:
        return "太小"
    if face.blur < service.MIN_BLUR:
        return "太模糊"
    if abs(face.yaw) > service.MAX_YAW:
        return "側臉"
    if face.score < service.MIN_SCORE:
        return "不確定是臉"
    return "不清楚"


def person_brief(person):
    return None if person is None else {"id": person.pk, "name": person.name}


def face_data(face, settings, score=None):
    return {
        "id": face.pk, "image": str(face.image_id), "document": str(face.image.document_id),
        "title": face.image.document.title, "state": face.state, "usable": face.usable, "reason": reason(face, settings),
        "person": person_brief(face.person), "suggested": person_brief(face.suggested_person),
        "score": score if score is not None else face.suggested_score, "second_score": face.second_score,
    }


def faces_query():
    return Face.objects.select_related("image__document", "person", "suggested_person")


def cover_of(person):
    return person.cover_face_id


def summary():
    """Counts for the sidebar and the overview."""
    settings = FaceSettings.current()
    return {
        "enabled": settings.enabled,
        "has_data": Person.objects.exists() or Face.objects.exists(),
        "pending": Face.objects.filter(VISIBLE, state=Face.State.SUGGESTED, suggested_person__hidden=False).count(),
        "unnamed": Face.objects.filter(VISIBLE, state=Face.State.UNNAMED).count(),
    }


def people_rows(hidden):
    people = Person.objects.annotate(
        photos=Count("faces__image", filter=Q(faces__state=Face.State.CONFIRMED, faces__image__document__is_trashed=False), distinct=True),
    )
    if not hidden:
        people = people.filter(hidden=False)
    pending = dict(Face.objects.filter(VISIBLE, state=Face.State.SUGGESTED).values("suggested_person")
                   .annotate(count=Count("pk")).values_list("suggested_person", "count"))
    return [
        {"id": person.pk, "name": person.name, "hidden": person.hidden, "photos": person.photos,
         "pending": pending.get(person.pk, 0), "cover": cover_of(person)}
        for person in people.order_by("-photos", "name")
    ]


# ---- Overview ----------------------------------------------------------------------------------------------------
@never_cache
@api_view(["GET"])
@permission_classes([IsAdmin])
def status(request):
    return Response(summary())


@never_cache
@api_view(["GET"])
@permission_classes([IsAdmin])
def people(request):
    return Response({**summary(), "people": people_rows(request.query_params.get("hidden") == "1")})


@never_cache
@api_view(["GET"])
@permission_classes([IsAdmin])
def unnamed(request):
    """Faces nobody named yet, the clearest first."""
    offset, limit = page_args(request)
    settings = FaceSettings.current()
    rows = faces_query().filter(VISIBLE, state=Face.State.UNNAMED).order_by("-usable", "-size", "-pk")
    return Response({
        "total": rows.count(),
        "faces": [face_data(face, settings) for face in rows[offset:offset + limit]],
    })


@never_cache
@api_view(["GET"])
@permission_classes([IsAdmin])
def together(request):
    """Pictures with every one of these people (一起出現)."""
    ids = number_list(request.query_params.get("people"))
    if len(ids) < 2:
        raise ValidationError({"detail": "至少選兩個人。"})
    offset, limit = page_args(request)
    rows = photo_rows(ids)
    return Response({"total": rows.count(), "photos": [photo_data(image) for image in rows[offset:offset + limit]]})


# ---- One person -------------------------------------------------------------------------------------------------
def photo_rows(person_ids):
    rows = DocumentImage.objects.filter(document__is_trashed=False)
    for person_id in person_ids:
        rows = rows.filter(pk__in=Face.objects.filter(person_id=person_id, state=Face.State.CONFIRMED).values("image_id"))
    return rows.select_related("document").annotate(when=Coalesce("taken_at", "uploaded_at")).order_by(F("when").desc(), "pk")


def photo_data(image):
    return {
        "image": str(image.pk), "document": str(image.document_id), "title": image.document.title,
        "width": image.width, "height": image.height,
        # A taken date is the camera's wall clock stored as UTC; an upload date is a real moment.
        "date": image.taken_at or image.uploaded_at, "taken": image.taken_at is not None,
    }


def person_data(person):
    confirmed = Face.objects.filter(CONFIRMED, person=person)
    photos = photo_rows([person.pk])
    first = photos.order_by("when").values_list("when", flat=True).first()
    return {
        "id": person.pk, "name": person.name, "hidden": person.hidden, "cover": cover_of(person),
        "confirmed": confirmed.count(), "photos": photos.count(),
        "albums": photos.values("document_id").distinct().count(),
        "pending": Face.objects.filter(VISIBLE, state=Face.State.SUGGESTED, suggested_person=person).count(),
        "since": first,
    }


class PersonInput(serializers.Serializer):
    name = serializers.CharField(required=False, allow_blank=True, max_length=200)
    hidden = serializers.BooleanField(required=False)
    cover = serializers.IntegerField(required=False)


@never_cache
@api_view(["GET", "PATCH", "DELETE"])
@permission_classes([IsAdmin])
def person(request, person_id):
    row = get_object_or_404(Person, pk=person_id)
    if request.method == "DELETE":
        operations.delete_person(request.user, row)
        return Response(status=204)
    if request.method == "PATCH":
        payload = PersonInput(data=request.data)
        payload.is_valid(raise_exception=True)
        values = payload.validated_data
        try:
            if "name" in values:
                operations.rename(request.user, row, values["name"])
            if "hidden" in values:
                operations.hide(request.user, row, values["hidden"])
            if "cover" in values:
                operations.set_cover(request.user, row, get_object_or_404(Face, pk=values["cover"]))
        except DjangoValidationError as failure:
            raise invalid(failure) from None
        row.refresh_from_db()
    return Response(person_data(row))


@never_cache
@api_view(["POST"])
@permission_classes([IsAdmin])
def merge(request, person_id):
    source = get_object_or_404(Person, pk=person_id)
    target = get_object_or_404(Person, pk=request.data.get("into"))
    try:
        operations.merge(request.user, source, target)
    except DjangoValidationError as failure:
        raise invalid(failure) from None
    target.refresh_from_db()
    return Response(person_data(target))


@never_cache
@api_view(["GET"])
@permission_classes([IsAdmin])
def person_photos(request, person_id):
    """This person's pictures, newest first, optionally only those with some other people too (和誰一起)."""
    row = get_object_or_404(Person, pk=person_id)
    offset, limit = page_args(request)
    others = [pk for pk in number_list(request.query_params.get("with")) if pk != row.pk]
    rows = photo_rows([row.pk, *others])
    mine = Face.objects.filter(person=row, state=Face.State.CONFIRMED).values("image_id")
    company = (Face.objects.filter(CONFIRMED, image_id__in=mine).exclude(person=row)
               .values("person", "person__name").annotate(count=Count("image", distinct=True)).order_by("-count", "person__name")[:20])
    return Response({
        "total": rows.count(),
        "photos": [photo_data(image) for image in rows[offset:offset + limit]],
        "together": [{"id": item["person"], "name": item["person__name"], "count": item["count"]} for item in company],
    })


@never_cache
@api_view(["GET"])
@permission_classes([IsAdmin])
def person_faces(request, person_id):
    """待確認 (the faces suggested for this person) or 已確認的臉."""
    row = get_object_or_404(Person, pk=person_id)
    settings = FaceSettings.current()
    offset, limit = page_args(request)
    if request.query_params.get("state") == "confirmed":
        rows = faces_query().filter(CONFIRMED, person=row).order_by("-confirmed_at", "-pk")
    else:
        rows = faces_query().filter(VISIBLE, state=Face.State.SUGGESTED, suggested_person=row).order_by("-suggested_score", "-pk")
    return Response({"total": rows.count(), "threshold": settings.threshold,
                     "faces": [face_data(face, settings) for face in rows[offset:offset + limit]]})


@never_cache
@api_view(["POST"])
@permission_classes([IsAdmin])
def similar(request, person_id):
    """找出更多: ask the faces service for faces like this person, down to threshold."""
    row = get_object_or_404(Person, pk=person_id)
    threshold = serializers.FloatField(min_value=0.2, max_value=0.9).run_validation(
        request.data.get("threshold", FaceSettings.current().threshold))
    if not row.confirmed_count:
        raise ValidationError({"detail": "先確認至少一張這個人的臉，才能找相似的。"})
    job = operations.request_similar(request.user, row, threshold)
    return Response(job_data(job), status=202)


def job_data(job):
    data = {"id": job.pk, "status": job.status, "error": job.error, "faces": []}
    if job.status != FaceJob.Status.DONE:
        return data
    settings = FaceSettings.current()
    scores = {item["face"]: item["score"] for item in job.result}
    found = {face.pk: face for face in faces_query().filter(VISIBLE, pk__in=scores)
             .exclude(state__in=[Face.State.CONFIRMED, Face.State.IGNORED])}
    data["faces"] = [face_data(found[pk], settings, score) for pk, score in scores.items() if pk in found]
    return data


@never_cache
@api_view(["GET"])
@permission_classes([IsAdmin])
def job(request, job_id):
    return Response(job_data(get_object_or_404(FaceJob, pk=job_id)))


# ---- Faces -------------------------------------------------------------------------------------------------------
class ActionInput(serializers.Serializer):
    action = serializers.ChoiceField(["confirm", "reject", "name", "unassign", "ignore", "unignore"])
    faces = serializers.ListField(child=serializers.IntegerField(), min_length=1, max_length=500)
    person = serializers.IntegerField(required=False)
    name = serializers.CharField(required=False, allow_blank=True, max_length=200)


@never_cache
@api_view(["POST"])
@permission_classes([IsAdmin])
def face_action(request):
    """確認是、不是、命名、移出、忽略 for one face or many."""
    payload = ActionInput(data=request.data)
    payload.is_valid(raise_exception=True)
    values = payload.validated_data
    action, ids = values["action"], values["faces"]
    try:
        if action in ("confirm", "reject"):
            target = get_object_or_404(Person, pk=values.get("person"))
            (operations.confirm if action == "confirm" else operations.reject)(request.user, ids, target)
        elif action == "name":
            if values.get("person"):
                operations.confirm(request.user, ids, get_object_or_404(Person, pk=values["person"]))
            else:
                target = operations.name(request.user, ids, values.get("name", ""))
        elif action == "unassign":
            operations.unassign(request.user, ids)
        else:
            operations.ignore(request.user, ids, action == "ignore")
    except DjangoValidationError as failure:
        raise invalid(failure) from None
    result = {"done": len(ids)}
    if action == "name":
        named = Person.objects.get(pk=values["person"]) if values.get("person") else target
        result["person"] = person_brief(named)
    return Response(result)


def crop_box(face, image):
    """A square around the face in the stored picture's pixels, kept inside the picture."""
    width, height = image.width, image.height
    side = max(1, round(min(max(face.width * width, face.height * height) * FACE_MARGIN, width, height)))
    centre_x, centre_y = (face.x + face.width / 2) * width, (face.y + face.height / 2) * height
    left = min(max(0, round(centre_x - side / 2)), width - side)
    top = min(max(0, round(centre_y - side / 2)), height - side)
    return left, top, left + side, top + side


@api_view(["GET"])
@permission_classes([IsAdmin])
def face_crop(request, face_id):
    """A small square picture of one face, cut from the original once and kept next to the thumbnails."""
    face = Face.objects.select_related("image__document").filter(pk=face_id).first()
    if face is None or face.image.document.is_trashed:
        raise Http404
    image = face.image
    box = crop_box(face, image)
    key = hashlib.sha256(repr(box).encode()).hexdigest()[:12]
    destination = storage.root() / f"images/{image.document_id}/thumbs/{image.pk}.face-{key}.webp"
    return image_files.small_picture(image, lambda: image_files.write_webp(image, destination, FACE_SIDE, box))
