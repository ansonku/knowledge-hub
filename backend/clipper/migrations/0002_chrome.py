from django.contrib.auth.hashers import make_password
from django.db import migrations


def add(apps, schema_editor):
    """The extension as an OAuth client that is known beforehand. Its id comes from the key in extension/manifest.json,
    and Chrome hands this address to that extension alone (chrome.identity.launchWebAuthFlow)."""
    apps.get_model("allauth_idp_oidc", "Client").objects.update_or_create(id="chrome-clipper", defaults={
        "name": "Chrome", "type": "public", "secret": make_password(None), "scopes": "clip", "default_scopes": "clip",
        "grant_types": "authorization_code\nrefresh_token", "response_types": "code",
        "redirect_uris": "https://mbnlgpdmielkeelgephcgpcipgjkhaeb.chromiumapp.org/",
    })


def remove(apps, schema_editor):
    apps.get_model("allauth_idp_oidc", "Client").objects.filter(id="chrome-clipper").delete()


class Migration(migrations.Migration):
    dependencies = [("clipper", "0001_initial"), ("allauth_idp_oidc", "0003_client_allow_uri_wildcards")]
    operations = [migrations.RunPython(add, remove)]
