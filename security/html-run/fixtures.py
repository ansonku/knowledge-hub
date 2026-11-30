# P27d: accounts for the security gate's throwaway site (run with `manage.py shell`). Never on a real site.
from django.utils import timezone
from allauth.account.models import EmailAddress
from users.models import SetupState, User
from documents.models import SiteSettings

for name, role in (("gate-admin", "admin"), ("gate-viewer", "viewer")):
    user = User.objects.create_user(name, f"{name}@example.test", role=role)
    user.set_password("Gate-Test-Password-42")
    user.save()
    EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)
SetupState.objects.update_or_create(pk=1, defaults={"completed_at": timezone.now()})
SiteSettings.objects.update_or_create(pk=1, defaults={"html_run_enabled": True})
print("gate fixtures ready")
