from django.core.management.base import BaseCommand

from users.setup import close_setup, has_admin, open_setup


class Command(BaseCommand):
    help = "P24: at start-up, open first-run setup with a new setup code while no active admin exists."

    def handle(self, *args, **options):
        if has_admin():
            close_setup()
            return
        path = open_setup()
        # Never print the code itself: logs are not a place for secrets.
        self.stdout.write(
            f"首次設定已開放，需要設定碼。在主機上執行 `sudo ./start.sh code` 取得設定連結；"
            f"沒有 start.sh 時用 `docker compose exec backend cat {path}` 查看。"
        )
