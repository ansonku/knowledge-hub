"""The three addresses of allauth's provider that AI tools use, under the names allauth looks them up by. The web clipper
has a consent page of its own and shares the other two."""
from django.urls import include, path

from clipper import oauth as clipper

from . import oauth

endpoints = [
    path("o/authorize", oauth.AuthorizationView.as_view(), name="authorization"),
    path("o/api/token", oauth.token, name="token"),
    path("o/api/revoke", oauth.revoke, name="revoke"),
]
app_name = "idp"
urlpatterns = [path("clip/authorize", clipper.AuthorizationView.as_view()), path("", include((endpoints, "oidc")))]
