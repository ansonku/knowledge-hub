from django.core.management.base import BaseCommand

from backups.worker import run_forever


class Command(BaseCommand):
    help = "M7a: the backup service. Carries out backup jobs queued from the admin pages, one at a time."

    def handle(self, *args, **options):
        run_forever(say=lambda text: self.stdout.write(text) or self.stdout.flush())
