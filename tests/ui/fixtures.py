# Accounts and the few shared things the UI tests expect, for their throwaway site (run with `manage.py shell`).
# Never on a real site.
import os

from allauth.account.models import EmailAddress
from django.utils import timezone

from documents.models import Category, SiteSettings, Tag
from users.models import SetupState, User

for role in ("admin", "editor", "viewer"):
    user = User.objects.create_user(f"uitest-{role}", f"uitest-{role}@example.test", role=role, display_name=f"UI 測試 {role}")
    user.set_password(os.environ["UI_PASSWORD"])
    user.save()
    EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)
SetupState.objects.update_or_create(pk=1, defaults={"completed_at": timezone.now()})
SiteSettings.objects.get_or_create(pk=1)
Category.objects.create(name="UI 測試")
Tag.objects.create(name="UI 測試標籤")
print("fixtures ready")
