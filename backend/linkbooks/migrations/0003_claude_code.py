from django.contrib.auth.hashers import make_password
from django.db import migrations


def add(apps, schema_editor):
    """Claude Code as an OAuth client that is known beforehand, so nobody has to be able to register one."""
    apps.get_model("allauth_idp_oidc", "Client").objects.update_or_create(id="claude-code", defaults={
        "name": "Claude Code", "type": "public", "secret": make_password(None), "scopes": "connect", "default_scopes": "connect",
        "grant_types": "authorization_code\nrefresh_token", "response_types": "code",
        "redirect_uris": "http://localhost:47123/callback\nhttp://127.0.0.1:47123/callback",
    })


def remove(apps, schema_editor):
    apps.get_model("allauth_idp_oidc", "Client").objects.filter(id="claude-code").delete()


class Migration(migrations.Migration):
    dependencies = [("linkbooks", "0002_connections"), ("allauth_idp_oidc", "0003_client_allow_uri_wildcards")]
    operations = [migrations.RunPython(add, remove)]
