from uuid import UUID

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import URLValidator
from django.db import IntegrityError, connection, transaction
from django.db.models import Count, Exists, F, OuterRef, Q, Subquery
from django.utils import timezone
from django.db.models.deletion import ProtectedError
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.views.decorators.cache import never_cache
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from comments.models import CommentSettings
from clipper import hooks as clipper
from linkbooks import hooks as linkbooks
from mistakes import hooks as mistakes
from users.lifecycle import audit
from users.models import User
from users.permissions import CanReadLibrary, IsAdmin, acts_as_admin

from . import activity, cover_crop, htmlrun, images, limits, search, services, storage, trash
from .kinds import KINDS
from .models import (
    AUTO_COLLECTION_COLORS, ArticlePublication, Category, Document, DocumentActivity, DocumentView, Favorite, SiteSettings, Tag,
    Version,
)
from .public_html import readable_html
from .publication import album_filter, published_articles, version_body
from .ranges import file_response
from .serializers import (
    ActivitySerializer,
    BulkChange,
    CategoryMove,
    CategorySerializer,
    DeleteVersion,
    DocumentListSerializer,
    DocumentMetadata,
    DocumentSerializer,
    MarkdownEdit,
    NewMarkdown,
    NewUpload,
    RestoreVersion,
    TagSerializer,
    VersionSerializer,
    VersionUpload,
)
from .visibility import visible


def document_list(user=None):
    return (
        services.active_documents(user)
        .select_related("category", "current_version__created_by", "current_version__restored_from", "cover_image")
        .defer("current_version__search_text", "current_version__restored_from__search_text")
        .prefetch_related("tags")
    )


def with_member_fields(query, user):
    """Annotate list fields that depend on the viewer (favourites) or on publication state."""
    return query.annotate(
        is_public=Exists(ArticlePublication.objects.filter(document_id=OuterRef("pk"))),
        published_version=Subquery(
            ArticlePublication.objects.filter(document_id=OuterRef("pk")).values("version__number")[:1],
        ),
        is_favorite=Exists(Favorite.objects.filter(document_id=OuterRef("pk"), user=user)),
    )


ORDERING = {
    "-updated_at": ("-updated_at", "id"),
    "updated_at": ("updated_at", "id"),
    "title": ("title", "id"),
    "-title": ("-title", "id"),
}


def ids_in_subtree(parent):
    children = {}
    for category_id, parent_id in Category.objects.values_list("id", "parent_id"):
        children.setdefault(parent_id, []).append(category_id)
    pending = [parent]
    descendants = set()
    while pending:
        node = pending.pop()
        if node not in descendants:
            descendants.add(node)
            pending.extend(children.get(node, []))
    return descendants


@never_cache
@api_view(["GET", "POST"])
@permission_classes([CanReadLibrary])
def documents(request):
    if request.method == "POST":
        services.require_editor(request.user)
        form = NewUpload(data=request.data)
        form.is_valid(raise_exception=True)
        document = services.add_upload(request.user, form.validated_data)
        return Response(DocumentSerializer(document).data, status=201)
    filters = request.query_params
    keywords = serializers.CharField(max_length=240, allow_blank=True).run_validation(filters.get("q", ""))
    terms = search.terms_of(keywords)
    # P16a: with search words the default order is relevance; any order can still be asked for.
    ordering = serializers.ChoiceField([*ORDERING, "relevance"]).run_validation(
        filters.get("ordering") or ("relevance" if terms else "-updated_at"))
    query = with_member_fields(document_list(request.user), request.user)
    if terms:
        query = search.filter_documents(query, keywords)
    if ordering == "relevance" and terms:
        query = query.annotate(relevance=search.document_relevance(terms)).order_by("-relevance", "-updated_at", "id")
    else:
        query = query.order_by(*ORDERING.get(ordering, ORDERING["-updated_at"]))
    if category := filters.get("category"):
        if category == "uncategorized":
            query = query.filter(category__isnull=True)
        else:
            category_id = serializers.UUIDField().run_validation(category)
            # P17: the document picker lists one level at a time; sub-collections are opened in its tree.
            scope = serializers.ChoiceField(["subtree", "direct"]).run_validation(filters.get("category_scope", "subtree"))
            query = query.filter(category_id=category_id) if scope == "direct" \
                else query.filter(category_id__in=ids_in_subtree(category_id))
    if document_format := filters.get("file_format"):
        query = query.filter(format=serializers.ChoiceField(Document.Format.values).run_validation(document_format))
    if kind := filters.get("kind"):
        query = query.filter(KINDS[serializers.ChoiceField(list(KINDS)).run_validation(kind)])
    if tag := filters.get("tag"):
        query = query.filter(tags=serializers.UUIDField().run_validation(tag))
    if visibility := filters.get("visibility"):
        visibility = serializers.ChoiceField(["public", "private", "lagging"]).run_validation(visibility)
        if visibility == "private":
            query = query.filter(is_public=False)
        elif visibility == "public":
            query = query.filter(is_public=True)
        else:
            query = query.filter(published_version__lt=F("current_version__number"))
    if filters.get("favorite") in ("1", "true"):
        query = query.filter(is_favorite=True)
    page = serializers.IntegerField(min_value=1, max_value=1_000_000).run_validation(filters.get("page", 1))
    size = 25
    count = query.count()
    results = DocumentListSerializer(query[(page - 1) * size:page * size], many=True).data
    questions = mistakes.counts([row["id"] for row in results if row["presentation"] == mistakes.NOTEBOOK])
    for row in results:
        if row["presentation"] == mistakes.NOTEBOOK:
            row["question_count"] = questions.get(UUID(str(row["id"])), 0)
    links = linkbooks.counts([row["id"] for row in results if row["presentation"] == linkbooks.BOOK])
    for row in results:
        if row["presentation"] == linkbooks.BOOK:
            row["link_count"] = links.get(UUID(str(row["id"])), 0)
    if terms:
        matches = search.document_matches([row["id"] for row in results], terms)
        for row in results:
            row["matches"] = matches.get(UUID(str(row["id"])), {"fields": [], "snippets": []})
    return Response({
        "count": count,
        "page": page,
        "page_size": size,
        "ordering": ordering,
        "results": results,
        "limits": limits.for_members(),
    })


@never_cache
@api_view(["GET", "PATCH", "DELETE"])
@permission_classes([CanReadLibrary])
def document_detail(request, document_id):
    if request.method == "DELETE":
        services.change_document(request.user, document_id)
        return Response(status=status.HTTP_204_NO_CONTENT)
    if request.method == "PATCH":
        services.require_editor(request.user)
        form = DocumentMetadata(data=request.data)
        form.is_valid(raise_exception=True)
        document = services.change_document(request.user, document_id, form.validated_data)
    else:
        document = get_object_or_404(with_member_fields(document_list(request.user), request.user), pk=document_id)
    payload = DocumentSerializer(document).data
    if request.method == "GET":
        payload |= {
            "is_favorite": document.is_favorite, "is_public": document.is_public,
            "published_version": document.published_version,
        }
    return Response({
        **payload,
        "preview_available": htmlrun.member_can_run(request, document),
        # P27b: whether the site lets admins run HTML at all, so the document settings can say so.
        "html_run_site_enabled": htmlrun.site_allows(),
        "comments_site_enabled": CommentSettings.current().enabled,
        # False for a PDF without any text (a scan): its words cannot be searched.
        "has_text": document.format != Document.Format.PDF
        or not Version.objects.filter(pk=document.current_version_id, search_text="").exists(),
        "clipped": clipper.source_of(document),  # where a clipped article came from, or null
    })


@never_cache
@api_view(["GET"])
@permission_classes([CanReadLibrary])
def matching_pages(request, document_id):
    """Every page of a PDF with the search words, for a result that shows only the best of them."""
    document = get_object_or_404(services.active_documents(request.user), pk=document_id, format=Document.Format.PDF)
    terms = search.terms_of(serializers.CharField(max_length=240).run_validation(request.query_params.get("q", "")))
    page = serializers.IntegerField(min_value=1, max_value=1_000_000).run_validation(request.query_params.get("page", 1))
    text = Version.objects.filter(pk=document.current_version_id).values_list("search_text", flat=True).first()
    return Response(search.pdf_pages(text or "", terms, page))


# ---- Member workspace: favourites, recent views, activity, bulk changes ----

RECENT_LIMIT = 50


@never_cache
@api_view(["PUT", "DELETE"])
@permission_classes([CanReadLibrary])
def favorite(request, document_id):
    document = get_object_or_404(services.active_documents(request.user), pk=document_id)
    if request.method == "PUT":
        Favorite.objects.get_or_create(user=request.user, document=document)
    else:
        Favorite.objects.filter(user=request.user, document=document).delete()
    return Response(status=status.HTTP_204_NO_CONTENT)


@never_cache
@api_view(["POST"])
@permission_classes([CanReadLibrary])
@transaction.atomic
def record_view(request, document_id):
    document = get_object_or_404(services.active_documents(request.user), pk=document_id)
    DocumentView.objects.update_or_create(user=request.user, document=document, defaults={"viewed_at": timezone.now()})
    stale = DocumentView.objects.filter(user=request.user).order_by("-viewed_at").values_list("pk", flat=True)[RECENT_LIMIT:]
    DocumentView.objects.filter(pk__in=list(stale)).delete()
    return Response(status=status.HTTP_204_NO_CONTENT)


@never_cache
@api_view(["GET"])
@permission_classes([CanReadLibrary])
def recent(request):
    limit = serializers.IntegerField(min_value=1, max_value=RECENT_LIMIT).run_validation(request.query_params.get("limit", 10))
    views = DocumentView.objects.filter(visible(request.user, "document__"), user=request.user, document__is_trashed=False).order_by("-viewed_at")[:limit]
    viewed = {view.document_id: view.viewed_at for view in views}
    documents = {doc.pk: doc for doc in with_member_fields(document_list(request.user), request.user).filter(pk__in=viewed)}
    ordered = [documents[pk] for pk in viewed if pk in documents]
    return Response({"results": [
        {**DocumentListSerializer(doc).data, "viewed_at": viewed[doc.pk]} for doc in ordered
    ]})


def activity_page(request, query):
    page = serializers.IntegerField(min_value=1, max_value=10_000).run_validation(request.query_params.get("page", 1))
    size = 20
    rows = list(query.select_related("actor", "document").filter(visible(request.user, "document__"), document__is_trashed=False)[(page - 1) * size:page * size + 1])
    return Response({"page": page, "has_more": len(rows) > size, "results": ActivitySerializer(rows[:size], many=True).data})


@never_cache
@api_view(["GET"])
@permission_classes([CanReadLibrary])
def document_activity(request, document_id):
    get_object_or_404(services.active_documents(request.user), pk=document_id)
    return activity_page(request, DocumentActivity.objects.filter(document_id=document_id))


@never_cache
@api_view(["GET"])
@permission_classes([CanReadLibrary])
def activity_feed(request):
    scope = serializers.ChoiceField(["all", "mine", "publish"]).run_validation(request.query_params.get("scope", "all"))
    query = DocumentActivity.objects.all()
    if scope == "mine":
        query = query.filter(actor=request.user)
    elif scope == "publish":
        query = query.filter(action__in=[DocumentActivity.Action.PUBLISHED, DocumentActivity.Action.WITHDRAWN])
    return activity_page(request, query)


@never_cache
@api_view(["POST"])
@permission_classes([CanReadLibrary])
def bulk(request):
    services.require_editor(request.user)
    form = BulkChange(data=request.data)
    form.is_valid(raise_exception=True)
    data = form.validated_data
    count = services.bulk_change(
        request.user, data["ids"], data["action"], category=data.get("category"), tags=data.get("tags", []),
        # A missing category leaves collections alone; an explicit null means "uncategorised".
        set_category="category" in data,
    )
    return Response({"count": count})


@never_cache
@api_view(["POST"])
@permission_classes([CanReadLibrary])
def new_markdown(request):
    services.require_editor(request.user)
    form = NewMarkdown(data=request.data)
    form.is_valid(raise_exception=True)
    document = services.create_markdown(request.user, form.validated_data)
    return Response(DocumentSerializer(document).data, status=201)


@never_cache
@api_view(["GET", "POST"])
@permission_classes([CanReadLibrary])
def new_version(request, document_id, edit=False):
    if request.method in ("GET", "HEAD"):
        if edit:
            return Response(status=status.HTTP_405_METHOD_NOT_ALLOWED)
        return version_history(request, document_id)
    services.require_editor(request.user)
    form = (MarkdownEdit if edit else VersionUpload)(data=request.data)
    form.is_valid(raise_exception=True)
    document = services.add_upload(request.user, form.validated_data, document_id)
    return Response(DocumentSerializer(document).data, status=201)


def document_versions(document_id):
    return Version.objects.filter(visible(prefix="document__"), document_id=document_id, document__is_trashed=False).select_related(
        "created_by",
    ).defer("search_text")


def version_history(request, document_id):
    current = get_object_or_404(services.active_documents().only("current_version"), pk=document_id).current_version_id
    page = serializers.IntegerField(min_value=1, max_value=1_000_000).run_validation(request.query_params.get("page", 1))
    size = 25
    query = document_versions(document_id).order_by("-number")
    deleted = DocumentActivity.objects.filter(
        document_id=document_id, action=DocumentActivity.Action.VERSION_DELETED,
    ).select_related("actor").order_by("-version_number")
    return Response({
        "current": current, "count": query.count(), "page_size": size,
        "results": VersionSerializer(query[(page - 1) * size:page * size], many=True).data,
        # Where deleted versions were, so the history keeps its numbering.
        "deleted": [{
            "number": entry.version_number, "deleted_at": entry.created_at,
            "deleted_by": (entry.actor.display_name or entry.actor.username) if entry.actor else None,
            "reason": entry.detail.get("reason", ""),
        } for entry in deleted],
    })


@never_cache
@api_view(["GET"])
@permission_classes([CanReadLibrary])
def version_detail(request, document_id, version_id):
    return Response(VersionSerializer(get_object_or_404(document_versions(document_id), pk=version_id)).data)


@never_cache
@api_view(["GET"])
@permission_classes([CanReadLibrary])
def version_reading(request, document_id, version_id):
    """P26: the script-free reading copy of an HTML version, the same as the public page shows, for the
    workspace where executable preview is off (the public site)."""
    versions = document_versions(document_id).filter(document__format=Document.Format.HTML)
    version = get_object_or_404(versions, pk=version_id)
    return Response({"body": readable_html(version_body(version))})


class HtmlModeInput(serializers.Serializer):
    html_mode = serializers.ChoiceField(Document.HtmlMode.choices)


@never_cache
@api_view(["PUT"])
@permission_classes([IsAdmin])
def html_mode(request, document_id):
    """P27b: an admin chooses whether an HTML document reads as the static copy or runs (when the site allows)."""
    payload = HtmlModeInput(data=request.data)
    payload.is_valid(raise_exception=True)
    value = payload.validated_data["html_mode"]
    with transaction.atomic():
        document = get_object_or_404(services.active_documents().select_for_update(), pk=document_id)
        if document.format != Document.Format.HTML:
            return Response({"html_mode": "只有 HTML 文件可以選擇顯示方式。"}, status=status.HTTP_400_BAD_REQUEST)
        if document.html_mode != value:
            activity.record(document.pk, request.user, activity.Action.METADATA,
                            html_mode={"from": document.html_mode, "to": value})
            document.html_mode = value
            document.save(update_fields=["html_mode", "updated_at"])
    return Response({"html_mode": document.html_mode, "html_run_site_enabled": htmlrun.site_allows()})


def version_attachment(request, version, document_id):
    file = storage.open_version(version, document_id)
    # In parts when asked: the PDF reader fetches what it shows.
    response = file_response(
        request, file, version.size, version.sha256,
        as_attachment=True, filename=version.filename, content_type="application/octet-stream",
    )
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "sandbox; default-src 'none'"
    return response


@never_cache
@api_view(["GET"])
@permission_classes([CanReadLibrary])
def download(request, document_id):
    document = get_object_or_404(document_list(), pk=document_id)
    version = document.current_version
    if not version:
        raise Http404
    requested = request.query_params.get("version")
    if requested and requested != str(version.pk):
        return Response({"detail": "文件已有新版本，請重新載入。"}, status=status.HTTP_409_CONFLICT)
    return version_attachment(request, version, document_id)


@never_cache
@api_view(["GET"])
@permission_classes([CanReadLibrary])
def download_version(request, document_id, version_id):
    return version_attachment(request, get_object_or_404(document_versions(document_id), pk=version_id), document_id)


@never_cache
@api_view(["POST"])
@permission_classes([CanReadLibrary])
def restore_version(request, document_id, version_id):
    services.require_editor(request.user)
    form = RestoreVersion(data=request.data)
    form.is_valid(raise_exception=True)
    document = services.restore_version(request.user, document_id, version_id, **form.validated_data)
    return Response(DocumentSerializer(document).data, status=201)


@never_cache
@api_view(["POST"])
@permission_classes([IsAdmin])
def delete_version(request, document_id, version_id):
    form = DeleteVersion(data=request.data)
    form.is_valid(raise_exception=True)
    services.delete_version(request.user, document_id, version_id, **form.validated_data)
    return Response(status=204)


class PermanentDeletion(serializers.Serializer):
    title = serializers.CharField(max_length=240, trim_whitespace=False)
    confirm = serializers.BooleanField()


@never_cache
@api_view(["GET"])
@permission_classes([CanReadLibrary])
def trash_list(request):
    services.require_editor(request.user)
    page = serializers.IntegerField(min_value=1, max_value=1_000_000).run_validation(request.query_params.get("page", 1))
    size = 25
    last_trash = DocumentActivity.objects.filter(
        document_id=OuterRef("pk"), action=DocumentActivity.Action.TRASHED,
    ).order_by("-created_at", "-id")
    documents = Document.objects.filter(linkbooks.allowed(request.user), is_trashed=True).select_related("category").annotate(
        version_count=Count("versions"), trashed_by_id=Subquery(last_trash.values("actor_id")[:1]),
    ).order_by("-trashed_at", "-updated_at", "id")
    rows = list(documents[(page - 1) * size:page * size])
    actors = {user.pk: user for user in User.objects.filter(pk__in={doc.trashed_by_id for doc in rows} - {None})}
    return Response({
        "count": documents.count(), "page_size": size, "results": [
            {
                "id": doc.pk, "title": doc.title, "format": doc.format, "presentation": doc.presentation,
                # "category" stays the collection name for the legacy trash page; the new page uses category_id.
                "category": doc.category.name if doc.category else None, "category_id": doc.category_id,
                "trashed_at": doc.trashed_at or doc.updated_at, "version_count": doc.version_count,
                "trashed_by": display_name(actors.get(doc.trashed_by_id)),
            }
            for doc in rows
        ],
    })


def display_name(user):
    return (user.display_name or user.username) if user else None


@never_cache
@api_view(["POST"])
@permission_classes([CanReadLibrary])
def restore_trashed_document(request, document_id):
    document = trash.restore_document(request.user, document_id)
    return Response(DocumentSerializer(document).data)


@never_cache
@api_view(["POST"])
@permission_classes([IsAdmin])
def delete_trashed_document(request, document_id):
    confirmation = PermanentDeletion(data=request.data)
    confirmation.is_valid(raise_exception=True)
    trash.queue_permanent_deletion(request.user, document_id, **confirmation.validated_data)
    if not trash.finish_permanent_deletion(document_id):
        return Response({"detail": "已永久移除文件紀錄，檔案清理等待重試。"}, status=202)
    return Response(status=status.HTTP_204_NO_CONTENT)


class TagMerge(serializers.Serializer):
    sources = serializers.ListField(child=serializers.UUIDField(), allow_empty=False, max_length=services.MERGE_LIMIT)
    target = serializers.UUIDField()


class TaxonomyViewSet(viewsets.ModelViewSet):
    permission_classes = [CanReadLibrary]
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            services.require_editor(request.user)

    def perform_create(self, serializer):
        self.save_object(serializer)

    def perform_update(self, serializer):
        self.save_object(serializer)

    @transaction.atomic
    def save_object(self, serializer):
        try:
            serializer.save()
        except IntegrityError:
            raise serializers.ValidationError({"name": "名稱已被使用，或相關資料已變更。"}) from None

    def perform_destroy(self, instance):
        try:
            instance.delete()
        except ProtectedError:
            raise serializers.ValidationError({"detail": "尚有文件或子分類使用此分類。"}) from None


def next_collection_color():
    """The least used automatic colour, so new collections are easy to tell apart."""
    used = dict(Category.objects.filter(color__in=AUTO_COLLECTION_COLORS).values_list("color").annotate(n=Count("pk")))
    return min(AUTO_COLLECTION_COLORS, key=lambda color: (used.get(color, 0), AUTO_COLLECTION_COLORS.index(color)))


class CategoryViewSet(TaxonomyViewSet):
    queryset = Category.objects.all()
    serializer_class = CategorySerializer

    def get_queryset(self):
        # Django leaves out Meta.ordering once a query is grouped, so the order is spelled out.
        counted = Category.objects.annotate(document_count=Count("document", filter=Q(document__in=services.active_documents(self.request.user))))
        return counted.order_by(*Category._meta.ordering)

    @staticmethod
    def lock():
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ["knowledge-hub:categories"])

    @staticmethod
    def check_parent(category, parent):
        if parent and parent.pk in ids_in_subtree(category.pk):
            raise serializers.ValidationError({"parent": "不能將集合移到自己或自己的子集合底下。"})

    @transaction.atomic
    def save_object(self, serializer):
        self.lock()
        if not serializer.instance and not serializer.validated_data.get("color"):
            serializer.validated_data["color"] = next_collection_color()
        if serializer.instance:
            category = get_object_or_404(Category, pk=serializer.instance.pk)
            parent = serializer.validated_data.get("parent", category.parent)
            self.check_parent(category, parent)
            if parent != category.parent:
                serializer.validated_data["position"] = Category.next_position(parent)
            serializer.instance = category
        super().save_object(serializer)

    @action(detail=True, methods=["post"])
    def move(self, request, pk=None):
        """P28: put a collection (with everything in it) somewhere else. Answers with all collections in their new order.

        The place is named by the collection that follows, not by a number, so it stays right when somebody else
        adds or removes collections meanwhile."""
        payload = CategoryMove(data=request.data)
        payload.is_valid(raise_exception=True)
        parent, before = payload.validated_data["parent"], payload.validated_data["before"]
        try:
            with transaction.atomic():
                self.lock()
                category = get_object_or_404(Category, pk=self.get_object().pk)
                self.check_parent(category, parent)
                siblings = list(Category.objects.filter(parent=parent).exclude(pk=category.pk))
                index = len(siblings)
                if before is not None:
                    index = next((i for i, row in enumerate(siblings) if row.pk == before), None)
                    if index is None:
                        raise serializers.ValidationError({"before": "集合的順序已經被改過，請重新整理後再試一次。"})
                siblings.insert(index, category)
                category.parent = parent
                for position, row in enumerate(siblings):
                    if row is category or row.position != position:
                        row.position = position
                        row.save(update_fields=["parent", "position"] if row is category else ["position"])
        except IntegrityError:
            where = f"「{parent.name}」裡" if parent else "最上層"
            raise serializers.ValidationError({"parent": f"{where}已經有同名的集合，或集合已經變更。"}) from None
        return Response(self.get_serializer(self.get_queryset(), many=True).data)


class TagViewSet(TaxonomyViewSet):
    queryset = Tag.objects.all()
    serializer_class = TagSerializer

    def get_queryset(self):
        counted = Tag.objects.annotate(document_count=Count("document", filter=Q(document__in=services.active_documents(self.request.user))))
        return counted.order_by(*Tag._meta.ordering)

    @action(detail=False, methods=["post"], permission_classes=[IsAdmin])
    def merge(self, request):
        payload = TagMerge(data=request.data)
        payload.is_valid(raise_exception=True)
        result = services.merge_tags(request.user, payload.validated_data["sources"], payload.validated_data["target"])
        return Response(result)


# ---- Site settings -------------------------------------------------------------------------------------------

class SiteSettingsInput(serializers.Serializer):
    name = serializers.CharField(max_length=60)
    tagline = serializers.CharField(max_length=160, allow_blank=True)


def gallery_payload(site):
    return {
        "effect": site.lightbox_effect, "speed": site.lightbox_speed, "backdrop": site.lightbox_backdrop,
        "layout": site.gallery_layout, "member_download": site.member_download,
        "respect_reduced_motion": site.lightbox_reduced_motion, "interval": site.lightbox_interval,
    }


def shown_kind(site):
    """The words the public site uses: the chosen kind, or under "auto" what is published (articles, albums or both)."""
    if site.content_kind != SiteSettings.ContentKind.AUTO:
        return site.content_kind
    counts = published_articles().aggregate(total=Count("pk"), albums=Count("pk", filter=album_filter("document__")))
    if counts["albums"] and counts["total"] > counts["albums"]:
        return SiteSettings.ContentKind.MIXED
    return SiteSettings.ContentKind.ALBUM if counts["albums"] else SiteSettings.ContentKind.ARTICLE


def site_payload(site, request=None):
    # The gallery settings are public: the public site's lightbox and galleries follow them too.
    payload = {"name": site.name, "tagline": site.tagline, "notice": site.active_notice(), "gallery": gallery_payload(site),
               "cover_ratio": site.cover_ratio,
               "wording": {"kind": site.content_kind, "shown": shown_kind(site), "eyebrow": site.home_eyebrow,
                           "eyebrow_hidden": site.home_eyebrow_hidden}}
    # A yes/no check: IsAdmin raises for an admin held back by the two-factor requirement (P25).
    if request is not None and acts_as_admin(request.user):
        # The editor needs the stored announcement even when it is off or outside its window.
        payload["notice_settings"] = {
            "enabled": site.notice_enabled, "text": site.notice_text, "link": site.notice_link,
            "level": site.notice_level, "starts_at": site.notice_starts_at, "ends_at": site.notice_ends_at,
        }
    return payload


def safe_notice_link(value):
    """Plain http(s) URLs or same-site paths only: never javascript:, data: or protocol-relative links."""
    value = value.strip()
    if not value:
        return ""
    if value.startswith("/") and not value.startswith("//") and "\\" not in value:
        return value
    try:
        URLValidator(schemes=["http", "https"])(value)
    except DjangoValidationError:
        raise serializers.ValidationError("連結必須是 http(s) 網址，或以 / 開頭的站內路徑。") from None
    return value


class NoticeInput(serializers.Serializer):
    enabled = serializers.BooleanField()
    text = serializers.CharField(max_length=120, allow_blank=True)
    link = serializers.CharField(max_length=300, allow_blank=True, required=False, default="")
    level = serializers.ChoiceField(SiteSettings.NoticeLevel.values)
    starts_at = serializers.DateTimeField(allow_null=True, required=False, default=None)
    ends_at = serializers.DateTimeField(allow_null=True, required=False, default=None)

    def validate_text(self, value):
        # Plain text on one line; the banner never renders markup.
        return " ".join(value.split())

    def validate_link(self, value):
        return safe_notice_link(value)

    def validate(self, data):
        if data["enabled"] and not data["text"]:
            raise serializers.ValidationError({"text": "開啟公告時必須填寫內容。"})
        if data["starts_at"] and data["ends_at"] and data["ends_at"] <= data["starts_at"]:
            raise serializers.ValidationError({"ends_at": "結束時間必須晚於開始時間。"})
        return data


class GallerySettingsInput(serializers.Serializer):
    effect = serializers.ChoiceField(SiteSettings.LightboxEffect.values)
    speed = serializers.ChoiceField(SiteSettings.LightboxSpeed.values)
    backdrop = serializers.IntegerField(min_value=60, max_value=100)
    layout = serializers.ChoiceField([value for value in Document.GalleryLayout.values if value])
    member_download = serializers.BooleanField()
    respect_reduced_motion = serializers.BooleanField()
    # P20. Optional so that older pages saving the other settings keep working; left out, it stays as it is.
    interval = serializers.ChoiceField([3, 5, 8, 12], required=False)


GALLERY_FIELDS = {"effect": "lightbox_effect", "speed": "lightbox_speed", "backdrop": "lightbox_backdrop",
                  "layout": "gallery_layout", "member_download": "member_download",
                  "respect_reduced_motion": "lightbox_reduced_motion", "interval": "lightbox_interval"}


@never_cache
@api_view(["PUT"])
@permission_classes([IsAdmin])
def site_gallery(request):
    """P11d: Admins choose how the lightbox opens and which gallery layout is the default."""
    payload = GallerySettingsInput(data=request.data)
    payload.is_valid(raise_exception=True)
    with transaction.atomic():
        site, _ = SiteSettings.objects.select_for_update().get_or_create(pk=1)
        changes = {}
        for key, field in GALLERY_FIELDS.items():
            if key not in payload.validated_data:
                continue
            value = payload.validated_data[key]
            if getattr(site, field) != value:
                changes[key] = {"from": getattr(site, field), "to": value}
                setattr(site, field, value)
        if changes:
            site.updated_by = request.user
            site.save()
            audit("site_gallery_updated", request.user, actor=request.user, gallery=changes)
    return Response(site_payload(site, request))


class CoverRatioInput(serializers.Serializer):
    ratio = serializers.ChoiceField(list(cover_crop.RATIOS))


@never_cache
@api_view(["PUT"])
@permission_classes([IsAdmin])
def site_cover(request):
    """Admins choose the shape of card covers. Chosen parts keep their centre and width (cover_crop.py)."""
    payload = CoverRatioInput(data=request.data)
    payload.is_valid(raise_exception=True)
    ratio = payload.validated_data["ratio"]
    with transaction.atomic():
        site, _ = SiteSettings.objects.select_for_update().get_or_create(pk=1)
        if site.cover_ratio != ratio:
            before, site.cover_ratio, site.updated_by = site.cover_ratio, ratio, request.user
            site.save()
            audit("site_cover_ratio_updated", request.user, actor=request.user, cover_ratio={"from": before, "to": ratio})
            # Parts cut in the old shape are never asked for again; new ones are made on the first request.
            transaction.on_commit(images.remove_cover_files)
    return Response(site_payload(site, request))


class WordingInput(serializers.Serializer):
    kind = serializers.ChoiceField(SiteSettings.ContentKind.values)
    eyebrow = serializers.CharField(max_length=20, allow_blank=True, trim_whitespace=True)
    eyebrow_hidden = serializers.BooleanField()


WORDING_FIELDS = {"kind": "content_kind", "eyebrow": "home_eyebrow", "eyebrow_hidden": "home_eyebrow_hidden"}


@never_cache
@api_view(["PUT"])
@permission_classes([IsAdmin])
def site_wording(request):
    """What the public site calls its content (articles, albums or both) and the line above the site name."""
    payload = WordingInput(data=request.data)
    payload.is_valid(raise_exception=True)
    with transaction.atomic():
        site, _ = SiteSettings.objects.select_for_update().get_or_create(pk=1)
        changes = {}
        for key, field in WORDING_FIELDS.items():
            value = payload.validated_data[key]
            if getattr(site, field) != value:
                changes[key] = {"from": getattr(site, field), "to": value}
                setattr(site, field, value)
        if changes:
            site.updated_by = request.user
            site.save()
            audit("site_wording_updated", request.user, actor=request.user, wording=changes)
    return Response(site_payload(site, request))


@never_cache
@api_view(["PUT"])
@permission_classes([IsAdmin])
def site_notice(request):
    """P6c: Admins edit the announcement banner shown on every page."""
    payload = NoticeInput(data=request.data)
    payload.is_valid(raise_exception=True)
    data = payload.validated_data
    with transaction.atomic():
        site, _ = SiteSettings.objects.select_for_update().get_or_create(pk=1)
        was_enabled = site.notice_enabled
        site.notice_enabled, site.notice_text, site.notice_link = data["enabled"], data["text"], data["link"]
        site.notice_level, site.notice_starts_at, site.notice_ends_at = data["level"], data["starts_at"], data["ends_at"]
        site.notice_updated_at = timezone.now()
        site.updated_by = request.user
        site.save()
        action = ("site_notice_enabled" if data["enabled"] else "site_notice_disabled") if was_enabled != data["enabled"] else "site_notice_updated"
        audit(action, request.user, actor=request.user)
    return Response(site_payload(site, request))


@never_cache
@api_view(["GET", "PATCH"])
@permission_classes([AllowAny])
def site_settings(request):
    """Anyone can read the site name and tagline (the public site shows them); only Admins change them."""
    if request.method == "PATCH":
        if not IsAdmin().has_permission(request, None):
            raise PermissionDenied
        payload = SiteSettingsInput(data=request.data)
        payload.is_valid(raise_exception=True)
        with transaction.atomic():
            site, _ = SiteSettings.objects.select_for_update().get_or_create(pk=1)
            site.name = payload.validated_data["name"].strip() or SiteSettings.DEFAULT_NAME
            site.tagline = payload.validated_data["tagline"].strip()
            site.updated_by = request.user
            site.save()
        return Response(site_payload(site, request))
    return Response(site_payload(SiteSettings.current(), request))

