import re
import unicodedata
from codecs import iterdecode
from html.parser import HTMLParser

from django.contrib.postgres.search import SearchQuery, SearchVector
from django.db.models import Case, Exists, IntegerField, OuterRef, Q, TextField, Value, When
from django.db.models.functions import Coalesce, Left

from mistakes import hooks as mistakes

SKIPPED = {"script", "style", "template", "head"}
BLOCKS = {"p", "div", "article", "section", "li", "br", "td", "th", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "hr"}


class VisibleText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = []
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in SKIPPED:
            self.hidden.append(tag)
        elif not self.hidden and tag in BLOCKS:
            self.parts.append(" ")
        elif tag == "title" and self.hidden == ["head"]:
            self.hidden.append(tag)

    def handle_endtag(self, tag):
        if self.hidden and tag == self.hidden[-1]:
            self.hidden.pop()
        elif not self.hidden and tag in BLOCKS:
            self.parts.append(" ")

    def handle_data(self, data):
        if not self.hidden or self.hidden == ["head", "title"]:
            self.parts.append(data)


def normalize(text):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text).replace("\x00", " ")).strip()


def extract(stream, document_format):
    if document_format != "html":
        return normalize(stream.read().decode("utf-8-sig"))
    parser = VisibleText()
    for text in iterdecode(iter(lambda: stream.read(64 * 1024), b""), "utf-8-sig"):
        parser.feed(text)
    parser.close()
    return normalize("".join(parser.parts))


MAX_TERMS = 10


def terms_of(keywords):
    """Search words: whitespace-separated, every one must match (AND). Capped to bound the query."""
    return normalize(keywords).split()[:MAX_TERMS]


def pdf_spellings(term):
    """The ways a word may be written in the text of a PDF. Some datasheets draw the underscores of a name as lines, so
    REG_A_LOCK on the page is "REG A LOCK" in the text."""
    drawn = re.sub("_+", " ", term)
    return [term, drawn] if drawn != term and drawn.strip() else [term]


def body_contains(term, prefix=""):
    """The word is in the document's current text."""
    text = f"{prefix}current_version__search_text__icontains"
    found = Q(**{text: term})
    for drawn in pdf_spellings(term)[1:]:
        found |= Q(**{f"{prefix}format": "pdf", text: drawn})
    return found


def filter_documents(query, keywords):
    terms = terms_of(keywords)
    if not terms:
        return query
    # The bounded PostgreSQL vector handles lexical matches; substring matching also finds unsegmented Chinese.
    query = query.alias(
        full_text=SearchVector(
            "title", Coalesce("category__name", Value("")),
            Left(Coalesce("current_version__search_text", Value("", output_field=TextField())), 120_000),
            config="simple",
        )
    )
    for term in terms:
        query = query.filter(
            Q(title__icontains=term)
            | Q(category__name__icontains=term)
            | Q(tags__name__icontains=term)
            | body_contains(term)
            | Q(mistakes.note_contains(term))
            | Q(full_text=SearchQuery(term, config="simple")),
        )
    return query.distinct()


# ---- P16a: relevance and match details ---------------------------------------------------------------
# Points per word: a title hit outweighs tags and the collection, which outweigh the body.
TITLE_POINTS, LABEL_POINTS, BODY_POINTS = 8, 3, 1


def hit(condition, points):
    return Case(When(condition, then=Value(points)), default=Value(0), output_field=IntegerField())


def document_relevance(terms, *, prefix=""):
    """Score for Document rows (workspace, reading portal). `prefix` reaches a Document through a relation."""
    from .models import Tag

    score = Value(0, output_field=IntegerField())
    for term in terms:
        tagged = Exists(Tag.objects.filter(document=OuterRef(f"{prefix}pk"), name__icontains=term))
        score = score + hit(Q(**{f"{prefix}title__icontains": term}), TITLE_POINTS) \
            + hit(Q(**{f"{prefix}category__name__icontains": term}) | Q(tagged), LABEL_POINTS) \
            + hit(body_contains(term, prefix) | Q(mistakes.note_contains(term, prefix)), BODY_POINTS)
    return score


def publication_relevance(terms):
    """Score for ArticlePublication rows: the published title and body only."""
    score = Value(0, output_field=IntegerField())
    for term in terms:
        score = score + hit(Q(title__icontains=term), TITLE_POINTS) + hit(Q(search_text__icontains=term), BODY_POINTS)
    return score


SNIPPET_SOURCE = 200_000  # characters of body text read per result
SNIPPET_WIDTH = 80
SNIPPET_COUNT = 2
# Like the card excerpt's cleanup, but images keep their alt text: it is body text a search can match.
SNIPPET_NOISE = [
    (re.compile(r"!\[([^\]]*)\]\([^)]*\)"), r" \1 "),     # images and videos: keep the alt text
    (re.compile(r"\[([^\]]*)\]\([^)]*\)"), r"\1"),         # links keep their text
    (re.compile(r"(^|\s):::\s*gallery\b(?:[ \t]+(?:justified|grid|masonry|vertical|carousel)\b)?|(^|\s):::(?=\s|$)"), " "),  # gallery fences and their layout
    (re.compile(r"(^|\s)(?:```|~~~)[\w+-]*"), " "),          # code fence markers (the code stays searchable)
    (re.compile(r"(^|\s)#{1,6}\s+"), " "),                    # heading markers
    (re.compile(r"(^|\s)(?:>|[-*+]|\d+\.)\s+(?:\[[ xX]\]\s+)?"), " "),  # quotes, list and task markers
    (re.compile(r"\|"), " "),                                # table pipes
    (re.compile(r"(^|\s):?-{3,}:?(?=\s|$)"), " "),            # table separators and rules
    (re.compile(r"[*`~]+"), ""),                             # emphasis and inline code marks
    (re.compile(r"(?<!\w)_+|_+(?!\w)"), ""),                 # _emphasis_, but not snake_case
    (re.compile(r"<[^>]+>"), " "),                           # inline HTML tags
]


def readable_text(text, document_format):
    if document_format == "md":
        for pattern, replacement in SNIPPET_NOISE:
            text = pattern.sub(replacement, text)
    return normalize(text)


def window(text, match_start, width):
    """(start, end) of a piece of about `width` characters around a match."""
    end = min(len(text), max(0, match_start - width // 3) + width)
    start = max(0, end - width)
    # Do not cut a Latin word in half.
    if start > 0 and text[start - 1].isascii() and text[start - 1].isalnum():
        space = text.find(" ", start, match_start)
        if space != -1:
            start = space + 1
    return start, end


def piece(text, start, end):
    return ("…" if start else "") + text[start:end].strip() + ("…" if end < len(text) else "")


def snippets(text, terms, *, count=SNIPPET_COUNT, width=SNIPPET_WIDTH):
    """Up to `count` pieces of `text` around matches, each about `width` characters, with … where cut.
    The first occurrence of every word comes first, so two words far apart both show."""
    if not text or not terms:
        return []
    pattern = re.compile("|".join(re.escape(term) for term in sorted(set(terms), key=len, reverse=True)), re.IGNORECASE)
    found = list(pattern.finditer(text))
    if not found:
        return []
    firsts, seen = [], set()
    for match in found:
        key = match.group(0).casefold()
        if key not in seen:
            seen.add(key)
            firsts.append(match)
    windows = []
    for match in firsts + found:
        if len(windows) == count:
            break
        # Skip matches inside, or just after, a piece already chosen: two pieces should not run into each other.
        if any(start <= match.start() < end + width // 3 for start, end in windows):
            continue
        windows.append(window(text, match.start(), width))
    merged = []
    for start, end in sorted(windows):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return [piece(text, start, end) for start, end in merged]


# A page of the table of contents: entries joined to their page numbers by rows of dots.
DOT_LEADER = re.compile(r"(?:\. ?){5}")
CONTENTS_ENTRIES = 5


def closest(page, words, width=SNIPPET_WIDTH * 2 // 3):
    """(how many different words, where) for the place on a page where the most of them stand together."""
    found = sorted((match.start(), index) for index, word in enumerate(words) for match in word.finditer(page))
    best, first = (0, 0), 0
    for last, (position, _) in enumerate(found):
        while position - found[first][0] > width:
            first += 1
        together = len({index for _, index in found[first:last + 1]})
        if together > best[0]:
            best = (together, found[first][0])
    return best


def pdf_words(terms):
    return [re.compile("|".join(map(re.escape, pdf_spellings(term))), re.IGNORECASE) for term in terms]


def pages_with_all(text, terms):
    """[(page number, its text)] in the order of the file: the pages with every word. Words nowhere in the text (they
    are in the title or a tag) do not count."""
    words = [word for word in pdf_words(terms) if word.search(text)]
    return [(number, page) for number, page in enumerate(text.split("\f"), 1) if all(word.search(page) for word in words)] \
        if words else []


PAGES_SHOWN = 20


def pdf_pages(text, terms, page):
    """One part of the full list of pages with every word, each with the piece where the words stand closest."""
    found = pages_with_all(text, terms)
    words = pdf_words(terms)
    return {
        "count": len(found), "page": page, "page_size": PAGES_SHOWN,
        "results": [{"page": number, "snippet": piece(body, *window(body, closest(body, words)[1], SNIPPET_WIDTH))}
                    for number, body in found[(page - 1) * PAGES_SHOWN:page * PAGES_SHOWN]],
    }


def pdf_snippets(text, terms, *, count=SNIPPET_COUNT):
    """(pieces, their page numbers) for a PDF's text, best page first: the one with the most of the words, and with them
    closest together; then the one with the most of those still missing. Otherwise earlier pages win, and a table of
    contents comes after the rest."""
    words = pdf_words(terms)
    pages = []
    for number, page in enumerate(text.split("\f"), 1):
        if found := {index for index, word in enumerate(words) if word.search(page)}:
            together, place = closest(page, words) if len(found) > 1 else (1, None)
            pages.append((number, page, found, len(DOT_LEADER.findall(page)) >= CONTENTS_ENTRIES, together, place))
    chosen, missing = [], set(range(len(words)))
    while pages and len(chosen) < count:
        best = max(pages, key=lambda entry: (len(entry[2] & missing), len(entry[2]), not entry[3], entry[4], -entry[0]))
        pages.remove(best)
        missing -= best[2]
        chosen.append(best)
    spellings = [spelling for term in terms for spelling in pdf_spellings(term)]
    pieces, numbers = [], []
    for number, page, found, _, together, place in chosen:
        if place is not None and (together == len(found) or len(chosen) > 1):
            texts = [piece(page, *window(page, place, SNIPPET_WIDTH))]
        else:
            # The only page with a match may show two pieces of it.
            texts = snippets(page, spellings, count=count if len(chosen) == 1 else 1)
        pieces += texts
        numbers += [number] * len(texts)
    return pieces, numbers


def contains(value, term):
    return term.casefold() in (value or "").casefold()


def match_details(terms, *, title, body, document_format, collection="", tags=()):
    """Which fields matched, and body snippets, for one result; for a PDF also the page of each snippet. Only text this reader may see is passed in."""
    fields = []
    if any(contains(title, term) for term in terms):
        fields.append("title")
    if any(contains(collection, term) for term in terms):
        fields.append("collection")
    if any(contains(tag, term) for tag in tags for term in terms):
        fields.append("tags")
    if document_format == "pdf":
        pieces, pages = pdf_snippets(body or "", terms)
        return {"fields": [*fields, "body"] if pieces else fields, "snippets": pieces, "pages": pages,
                "page_total": len(pages_with_all(body or "", terms))}
    text = readable_text(body or "", document_format)
    # Many documents open by repeating their title, which the result already shows.
    if title and text.startswith(title):
        text = text[len(title):].lstrip(" :：-—")
    pieces = snippets(text, [term for term in terms if contains(text, term)])
    if pieces:
        fields.append("body")
    return {"fields": fields, "snippets": pieces}


def document_matches(ids, terms):
    """match_details for Document rows (workspace, reading portal), keyed by document id."""
    from .models import Document, Version

    if not terms or not ids:
        return {}
    empty = Value("", output_field=TextField())
    rows = Document.objects.filter(pk__in=ids).annotate(body=Case(
        When(format=Document.Format.PDF, then=empty),
        default=Left(Coalesce("current_version__search_text", empty), SNIPPET_SOURCE), output_field=TextField(),
    )).values("pk", "title", "format", "category__name", "body", "presentation", "current_version_id")
    # A notebook's body is the notes on its questions.
    notebooks = [row["pk"] for row in rows if row["presentation"] == mistakes.NOTEBOOK]
    notes = mistakes.notes(notebooks) if notebooks else {}
    for row in rows:
        if row["presentation"] == mistakes.NOTEBOOK:
            row["body"], row["format"] = notes.get(row["pk"], "")[:SNIPPET_SOURCE], "text"
    tags = {}
    for document_id, name in Document.tags.through.objects.filter(document_id__in=ids).values_list("document_id", "tag__name"):
        tags.setdefault(document_id, []).append(name)
    found = {}
    for row in rows:
        body = row["body"]
        if row["format"] == Document.Format.PDF:
            # The whole text, as the match may be on page 2,000: millions of characters, so one document at a time.
            body = Version.objects.filter(pk=row["current_version_id"]).values_list("search_text", flat=True).first()
        found[row["pk"]] = match_details(terms, title=row["title"], body=body, document_format=row["format"],
                                         collection=row["category__name"] or "", tags=tags.get(row["pk"], ()))
    return found


def publication_matches(ids, terms):
    """match_details for published articles: only the published title and body."""
    from .models import ArticlePublication

    if not terms or not ids:
        return {}
    rows = ArticlePublication.objects.filter(document_id__in=ids).annotate(snippet_source=Left("search_text", SNIPPET_SOURCE)) \
        .values("document_id", "title", "format", "snippet_source")
    return {row["document_id"]: match_details(terms, title=row["title"], body=row["snippet_source"], document_format=row["format"])
            for row in rows}
