from django.apps import AppConfig


class FacesConfig(AppConfig):
    name = "faces"
    verbose_name = "人臉辨識"

    def ready(self):
        from . import changes
        changes.register()
