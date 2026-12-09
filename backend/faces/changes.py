"""FaceChange rows: what the faces service must read again (docs/docs/AI_SERVICE_PLAN.md, 比對).

Writes made with .update() record their changes themselves; deletions, cascaded ones included, are caught here."""
from django.db.models.signals import post_delete

from .models import Face, FaceChange, Person


def faces(ids):
    FaceChange.objects.bulk_create([FaceChange(kind=FaceChange.Kind.FACE, face_id=pk) for pk in set(ids)])


def people(ids):
    FaceChange.objects.bulk_create([FaceChange(kind=FaceChange.Kind.PERSON, person_id=pk) for pk in set(ids) if pk])


def reset():
    FaceChange.objects.create(kind=FaceChange.Kind.RESET)


def face_deleted(sender, instance, **kwargs):
    faces([instance.pk])


def person_deleted(sender, instance, **kwargs):
    people([instance.pk])


def register():
    post_delete.connect(face_deleted, sender=Face, dispatch_uid="faces.face_deleted")
    post_delete.connect(person_deleted, sender=Person, dispatch_uid="faces.person_deleted")
