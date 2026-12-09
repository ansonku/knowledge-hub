from django.core.management.base import BaseCommand

from faces.service import FaceService


class Command(BaseCommand):
    help = "The faces service: sends waiting pictures to the ai service, stores faces and suggests who they are."

    def handle(self, *args, **options):
        FaceService(say=lambda text: self.stdout.write(text) or self.stdout.flush()).run_forever()
