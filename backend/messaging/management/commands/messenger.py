from django.core.management.base import BaseCommand

from messaging.service import Messenger


class Command(BaseCommand):
    help = "C1: the messenger service. Sends queued Telegram messages and receives what people write to the bot."

    def handle(self, *args, **options):
        Messenger(say=lambda text: self.stdout.write(text) or self.stdout.flush()).run_forever()
