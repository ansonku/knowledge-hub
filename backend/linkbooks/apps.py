from django.apps import AppConfig


class LinkbooksConfig(AppConfig):
    name = "linkbooks"
    verbose_name = "連結本"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from django.conf import settings
        from django.db.models.signals import post_save

        from .connections import stop_for_former_admin
        post_save.connect(stop_for_former_admin, sender=settings.AUTH_USER_MODEL, dispatch_uid="linkbooks.former_admin")
