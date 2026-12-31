from django.apps import AppConfig


class ClipperConfig(AppConfig):
    name = "clipper"
    verbose_name = "網頁剪藏"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from django.conf import settings
        from django.db.models.signals import post_save

        from .connections import stop_for_former_admin
        post_save.connect(stop_for_former_admin, sender=settings.AUTH_USER_MODEL, dispatch_uid="clipper.former_admin")
