"""AI tools signing in for link books (docs/docs/LINK_CONNECT_PLAN.md): OAuth 2.1 with PKCE, on allauth's provider.

Only what a tool needs is there: the consent page, the token and revoke endpoints, and two documents that say where they
are. No client registration, device codes, userinfo or introspection. The clients come with migrations.

The web clipper (clipper.oauth) signs in the same way, with a consent page, a scope and connections of its own."""
from urllib.parse import parse_qs, urlsplit

from allauth.idp.oidc import views as provider
from allauth.idp.oidc.adapter import DefaultOIDCAdapter
from allauth.idp.oidc.forms import AuthorizationForm
from allauth.idp.oidc.models import Client, Token
from django import forms
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST
from rest_framework.exceptions import APIException

from backups.api import confirm_user, has_mfa
from clipper import connections as clips
from users.models import User
from users.permissions import MFA_REQUIRED, has_role, mfa_required_for

from . import connections, hooks, limits, services

SCOPE = "connect"
GRANTS = {"authorization_code": ("code", Token.Type.AUTHORIZATION_CODE), "refresh_token": ("refresh_token", Token.Type.REFRESH_TOKEN)}


def endpoint_url(request):
    return request.build_absolute_uri(reverse("connect_mcp"))


class Adapter(DefaultOIDCAdapter):
    scope_display = {SCOPE: "登記連結", clips.SCOPE: "收藏文章"}

    def validate_resource_uris(self, *, uris, **kwargs):
        if any(uri != endpoint_url(self.request) for uri in uris):
            raise ValidationError("Unknown resource.")


# ---- Where things are -------------------------------------------------------------------------------------------
@require_GET
def protected_resource(request):
    return JsonResponse({
        "resource": endpoint_url(request), "authorization_servers": [request.build_absolute_uri("/").rstrip("/")],
        "scopes_supported": [SCOPE], "bearer_methods_supported": ["header"], "resource_name": "Knowledge Hub",
    })


@require_GET
def server_metadata(request):
    return JsonResponse({
        "issuer": request.build_absolute_uri("/").rstrip("/"),
        "authorization_endpoint": request.build_absolute_uri(reverse("idp:oidc:authorization")),
        "token_endpoint": request.build_absolute_uri(reverse("idp:oidc:token")),
        "revocation_endpoint": request.build_absolute_uri(reverse("idp:oidc:revoke")),
        "scopes_supported": [SCOPE], "response_types_supported": ["code"], "grant_types_supported": sorted(GRANTS),
        "code_challenge_methods_supported": ["S256"], "token_endpoint_auth_methods_supported": ["none"],
        "revocation_endpoint_auth_methods_supported": ["none"],
    })


# ---- The consent page -------------------------------------------------------------------------------------------
def words_of(error):
    detail = error.detail
    if isinstance(detail, dict):
        detail = detail.get("detail") or next(iter(detail.values()))
    return str(detail[0] if isinstance(detail, list) else detail)


class AllowForm(AuthorizationForm):
    """Which connection, for how long, and who is asking. `service` keeps the connections: this app's or the clipper's."""
    service = connections
    connection = forms.ChoiceField(required=False)
    name = forms.CharField(max_length=40, required=False)
    days = forms.TypedChoiceField(choices=[(days, f"{days} 天") for days in connections.DAYS], coerce=int, initial=connections.DEFAULT_DAYS)
    # Not "code": the request already has one.
    otp = forms.CharField(max_length=20, required=False)
    password = forms.CharField(max_length=512, required=False, strip=False, widget=forms.PasswordInput)

    def __init__(self, *args, client, **kwargs):
        self.user, self.client = kwargs["user"], client
        super().__init__(*args, **kwargs)
        self.fields["scopes"].widget = forms.MultipleHiddenInput()
        self.rows = [row for row in self.service.of(self.user) if row.client == client]
        self.fields["connection"].choices = [("", "新的連線"), *((str(row.pk), row.name) for row in self.rows)]

    # ---- What the page draws itself, with what was sent (after a mistake) or a first guess
    def rows_shown(self):
        chosen, signed_in = self["connection"].value(), connections.signed_in(self.rows)
        return [{"id": str(row.pk), "name": row.name, "state": connections.state_of(row, signed_in), "chosen": str(row.pk) == chosen,
                 **self.row_extra(row)} for row in self.rows]

    def row_extra(self, row):
        return {}

    def wanted(self):
        return {"connection_id": self.cleaned_data["connection"] or None, "name": self.cleaned_data["name"]}

    def clean(self):
        data = super().clean()
        if self.errors:
            return data
        try:
            self.service.check_allowed(self.user, self.client, **self.wanted())
        except APIException as error:
            self.add_error(next(iter(error.detail)), words_of(error))
            return data
        # Last, since a code works once.
        try:
            confirm_user(self.user, {"code": data["otp"], "password": data["password"]})
        except APIException as error:
            self.add_error("otp" if has_mfa(self.user) else "password", words_of(error))
        return data


class ConsentForm(AllowForm):
    books = forms.ModelMultipleChoiceField(None, error_messages={"required": "請至少勾選一本連結本。"})
    default_book = forms.ModelChoiceField(None, error_messages={"required": "請選一本預設的連結本。"})

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["books"].queryset = self.fields["default_book"].queryset = services.books(self.user).order_by("title", "pk")

    def row_extra(self, row):
        return {"books": " ".join(str(book.pk) for book in row.books.all()), "default": row.default_book_id or ""}

    def books_shown(self):
        books = list(self.fields["books"].queryset)
        only = [str(book.pk) for book in books] if len(books) == 1 else []
        ticked = self["books"].value() if self.is_bound else only
        default = self["default_book"].value() if self.is_bound else "".join(only)
        return [{"id": str(book.pk), "title": book.title, "ticked": str(book.pk) in ticked, "default": str(book.pk) == default} for book in books]

    def wanted(self):
        return {**super().wanted(), "books": [book.pk for book in self.cleaned_data["books"]], "default_book": self.cleaned_data["default_book"].pk}


def refusal(request, title, text, status, link=None):
    return render(request, "linkbooks/connect_refused.html", {"title": title, "text": text, "link": link}, status=status)


@method_decorator(never_cache, name="dispatch")
class AuthorizationView(provider.AuthorizationView):
    form_class = ConsentForm
    template_name = "linkbooks/connect.html"
    service = connections
    unknown = "這個工具沒有登記在這個網站，或指令裡的埠號改過。請從個人設定複製指令，再試一次。"

    def not_ready(self, request):
        """Why nothing can be allowed yet, if so."""
        if not hooks.enabled():
            return "連結本目前是關閉的，請先到系統管理打開。"
        if not services.books(request.user).exists():
            return "還沒有連結本。請先建立一本，再回到終端機重新執行登入指令。"

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not has_role(request.user, User.Role.ADMIN):
            raise Http404
        if mfa_required_for(request.user):
            return refusal(request, "還不能連接", MFA_REQUIRED, 403, (reverse("mfa_index"), "設定雙因素驗證"))
        if why := self.not_ready(request):
            return refusal(request, "還不能連接", why, 403)
        if request.method == "POST":
            if not limits.address_allowed(request, "consent", 20):
                return refusal(request, "請稍後再試", "嘗試次數太多，請稍後再試。", 429)
        else:
            client_id = request.GET.get("client_id", "")
            client = Client.objects.filter(pk=client_id).first() if client_id in self.service.TOOLS else None
            # allauth lets 127.0.0.1 have any port; here an address must be exactly one of those known beforehand.
            if client is None or request.GET.get("redirect_uri") not in client.get_redirect_uris():
                return refusal(request, "不能連接", self.unknown, 400)
            if "none" in request.GET.get("prompt", "").split():
                return refusal(request, "不能連接", "連接一定要由你在這個頁面按「允許」。", 400)
        return super().dispatch(request, *args, **kwargs)

    def get_form_kwargs(self):
        client = self._request_info["client_id"]
        if client not in self.service.TOOLS:  # a form made by the other consent page
            raise Http404
        return {**super().get_form_kwargs(), "client": client}

    def get_context_data(self, **kwargs):
        return {**super().get_context_data(**kwargs), "tool": self.service.tool_name(self._request_info["client_id"]),
                "has_mfa": has_mfa(self.request.user), "room": self.service.room(self.request.user), "max": self.service.MAX,
                "new_connection": not kwargs.get("form") or not kwargs["form"]["connection"].value()}

    @transaction.atomic
    def form_valid(self, form):
        try:
            with transaction.atomic():
                connection = self.service.allow(self.request.user, form.client, days=form.cleaned_data["days"], **form.wanted())
        except APIException as error:  # changed in another window since the form was checked
            form.add_error(None, words_of(error))
            return self.form_invalid(form)
        response = super().form_valid(form)
        code = parse_qs(urlsplit(response.get("Location", "")).query).get("code")
        token = Token.objects.by_value(code[0]).filter(type=Token.Type.AUTHORIZATION_CODE, user=self.request.user).first() if code else None
        if token is None:
            transaction.set_rollback(True)
        else:
            self.service.bind(connection, token.get_grant_id())
        return response


# ---- Tokens -----------------------------------------------------------------------------------------------------
def problem(error, status=400):
    response = JsonResponse({"error": error}, status=status)
    response["Cache-Control"] = "no-store"
    return response


@csrf_exempt
@require_POST
def token(request):
    """Only for a connection still in force: refreshing never makes it last longer."""
    if not limits.address_allowed(request, "token", 60):
        return problem("temporarily_unavailable", 429)
    if request.POST.get("grant_type") not in GRANTS:
        return problem("unsupported_grant_type")
    field, kind = GRANTS[request.POST["grant_type"]]
    given = Token.objects.select_related("user").lookup(kind, request.POST.get(field, ""))
    if connections.live(given) is None and clips.live(given) is None:
        return problem("invalid_grant")
    try:
        response = provider.token(request)
    except ValidationError:
        return problem("invalid_target")
    connections.forget_expired(given.user)
    return response


@csrf_exempt
@require_POST
def revoke(request):
    if not limits.address_allowed(request, "token", 60):
        return problem("temporarily_unavailable", 429)
    return provider.revoke(request)
