"""face.compare (docs/docs/AI_SERVICE_PLAN.md, 比對).

Vectors have length 1, so a dot product is the cosine similarity; numpy does it with the CPU's vector instructions.
The faces service keeps one Index in memory and brings it up to date from FaceChange rows; the admin pages never
load vectors themselves."""
from dataclasses import dataclass

import numpy as np

from .models import Face, FaceChange, FaceRejection, FaceSettings, Person

DIMENSIONS = 512


def to_bytes(vector):
    return np.asarray(vector, dtype="<f4").tobytes()


def from_bytes(data):
    return np.frombuffer(bytes(data), dtype="<f4")


def unit_mean(vectors):
    """The mean of some unit vectors, scaled back to length 1; None for none."""
    if not len(vectors):
        return None
    mean = np.mean(np.asarray(vectors, dtype=np.float32), axis=0)
    norm = float(np.linalg.norm(mean))
    return mean / norm if norm > 1e-9 else None


@dataclass
class Entry:
    vector: np.ndarray
    recognizer: str
    state: str
    person: int | None
    usable: bool
    rejected: frozenset


@dataclass(frozen=True)
class Suggestion:
    person: int | None
    score: float | None
    second: float | None


NONE = Suggestion(None, None, None)


class Index:
    def __init__(self, recognizer=""):
        self.recognizer = recognizer
        self.faces = {}
        self.people = {}
        self.seen = 0
        self._matrix = None

    # ---- loading ----------------------------------------------------------------------------------------
    def load(self, recognizer):
        """Everything again: at start, after a reset or a model change, or when changes were pruned unread."""
        self.recognizer = recognizer
        self.seen = FaceChange.objects.order_by("-pk").values_list("pk", flat=True).first() or 0
        self.faces, self.people = {}, {}
        self.read_faces(Face.objects.all())
        self.read_people(Person.objects.all())
        self._matrix = None

    def read_faces(self, query):
        rows = list(query.exclude(manual=True).values("pk", "embedding", "recognizer", "state", "person_id", "usable"))
        rejected = {}
        for face, person in FaceRejection.objects.filter(face_id__in=[row["pk"] for row in rows]).values_list("face_id", "person_id"):
            rejected.setdefault(face, set()).add(person)
        for row in rows:
            self.faces[row["pk"]] = Entry(from_bytes(row["embedding"]), row["recognizer"], row["state"], row["person_id"],
                                          row["usable"], frozenset(rejected.get(row["pk"], ())))
        return {row["pk"] for row in rows}

    def read_people(self, query):
        for pk, centroid, model in query.values_list("pk", "centroid", "centroid_model"):
            if centroid and model == self.recognizer:
                self.people[pk] = from_bytes(centroid)
            else:
                self.people.pop(pk, None)

    def catch_up(self):
        """Apply what changed since the last call. Returns the ids of people whose centroid changed (or True for
        everything), so the caller knows suggestions need another look."""
        changes = list(FaceChange.objects.filter(pk__gt=self.seen).order_by("pk").values_list("pk", "kind", "face_id", "person_id")[:50_000])
        if not changes:
            return set()
        oldest = FaceChange.objects.order_by("pk").values_list("pk", flat=True).first()
        if any(kind == FaceChange.Kind.RESET for _, kind, _, _ in changes) or (oldest and oldest > self.seen + 1 and self.seen):
            self.load(self.recognizer)
            return True
        faces = {face for _, kind, face, _ in changes if kind == FaceChange.Kind.FACE and face}
        people = {person for _, kind, _, person in changes if kind == FaceChange.Kind.PERSON and person}
        found = self.read_faces(Face.objects.filter(pk__in=faces))
        for gone in faces - found:
            self.faces.pop(gone, None)
        before = {pk: self.people.get(pk) for pk in people}
        self.read_people(Person.objects.filter(pk__in=people))
        for pk in people:
            if not Person.objects.filter(pk=pk).exists():
                self.people.pop(pk, None)
        self.seen = changes[-1][0]
        self._matrix = None
        return {pk for pk in people if not _same(before[pk], self.people.get(pk))}

    # ---- comparing --------------------------------------------------------------------------------------
    def suggest(self, vector, rejected=frozenset(), settings=None):
        """The person this vector probably is, if one is clearly the most similar."""
        settings = settings or FaceSettings.current()
        candidates = [(pk, centroid) for pk, centroid in self.people.items() if pk not in rejected]
        if not candidates:
            return NONE
        scores = np.stack([centroid for _, centroid in candidates]) @ vector
        order = np.argsort(scores)[::-1]
        best = float(scores[order[0]])
        second = float(scores[order[1]]) if len(order) > 1 else 0.0
        if best >= settings.threshold and best - second >= settings.margin:
            return Suggestion(candidates[order[0]][0], round(best, 4), round(second, 4))
        return NONE

    def matrix(self):
        """Faces that may be matched, as (ids, vectors)."""
        if self._matrix is None:
            ids = [pk for pk, entry in self.faces.items()
                   if entry.usable and entry.recognizer == self.recognizer and entry.state != Face.State.IGNORED]
            vectors = np.stack([self.faces[pk].vector for pk in ids]) if ids else np.zeros((0, DIMENSIONS), np.float32)
            self._matrix = (np.array(ids, dtype=np.int64), vectors)
        return self._matrix

    def similar(self, person, threshold, limit=500):
        """Faces not confirmed as this person, most similar to them first: [(face id, score)]."""
        centroid = self.people.get(person)
        if centroid is None:
            return []
        ids, vectors = self.matrix()
        if not len(ids):
            return []
        scores = vectors @ centroid
        found = []
        for row in np.argsort(scores)[::-1]:
            score = float(scores[row])
            if score < threshold or len(found) >= limit:
                break
            entry = self.faces[int(ids[row])]
            if entry.state == Face.State.CONFIRMED or person in entry.rejected:
                continue
            found.append((int(ids[row]), round(score, 4)))
        return found

    def refresh(self, settings=None):
        """Suggestions for every face not confirmed or ignored, compared with what is stored: {face id: Suggestion}
        for those that differ."""
        settings = settings or FaceSettings.current()
        stored = dict((pk, (person, score)) for pk, person, score in Face.objects.filter(
            state__in=[Face.State.UNNAMED, Face.State.SUGGESTED]).values_list("pk", "suggested_person_id", "suggested_score"))
        changed = {}
        for pk, entry in self.faces.items():
            if pk not in stored or entry.state not in (Face.State.UNNAMED, Face.State.SUGGESTED):
                continue
            new = self.suggest(entry.vector, entry.rejected, settings) if entry.usable and entry.recognizer == self.recognizer else NONE
            if (new.person, new.score) != stored[pk]:
                changed[pk] = new
        return changed


def _same(a, b):
    if a is None or b is None:
        return a is b
    return np.array_equal(a, b)
