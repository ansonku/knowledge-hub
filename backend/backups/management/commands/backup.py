"""M7a: what start.sh runs inside the backup service (`docker compose exec backup python manage.py backup …`).

    backup create [--source command|pre_restore|pre_reset]   make a backup now, printing each step
    backup space                                    exit 4 when there is not room for a backup, saying how much
    backup list                                     every backup, newest first, and the space they take
    backup info NAME                                one backup, for start.sh to show before deleting or restoring
    backup delete NAME                              delete one backup (start.sh asks for confirmation first)
    backup check NAME                               exit 1 if the backup is damaged, 3 if it is newer than this code
    backup adopt NAME --file FILE                   mark a backup start.sh backup-import just put in place
"""
import unicodedata
from datetime import datetime

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from backups import storage
from backups.models import BackupJob, BackupRecord, BackupState, Source
from backups.worker import execute

SOURCES = {"command": Source.COMMAND, "pre_restore": Source.PRE_RESTORE, "pre_reset": Source.PRE_RESET}
NEWER = 3
NO_ROOM = 4


def when(value):
    """In the host's local time (the backup service mounts /etc/localtime), like the backup names."""
    return value.astimezone(storage.local_zone()).strftime("%Y-%m-%d %H:%M") if isinstance(value, datetime) else value


def pad(text, width, right=False):
    """Pad to a terminal width: CJK characters take two columns."""
    used = sum(2 if unicodedata.east_asian_width(char) in "WF" else 1 for char in text)
    space = " " * max(0, width - used)
    return space + text if right else text + space


def source_label(value):
    try:
        return Source(value).label
    except ValueError:
        return value


class Command(BaseCommand):
    help = "Make, list, check and delete site backups (docs/docs/BACKUP_PLAN.md)."

    def add_arguments(self, parser):
        actions = parser.add_subparsers(dest="action", required=True)
        create = actions.add_parser("create")
        create.add_argument("--source", choices=sorted(SOURCES), default="command")
        # start.sh backup-restore: keep the backup about to be restored even if retention would drop it.
        create.add_argument("--protect", default="")
        actions.add_parser("list")
        actions.add_parser("space")
        for name in ("info", "delete", "check"):
            actions.add_parser(name).add_argument("name")
        adopt = actions.add_parser("adopt")
        adopt.add_argument("name")
        adopt.add_argument("--file", default="")

    def say(self, text):
        self.stdout.write(text)
        self.stdout.flush()

    def handle(self, *args, action, **options):
        try:
            getattr(self, f"do_{action}")(**options)
        except storage.BackupError as failure:
            raise CommandError(str(failure)) from None

    def job(self, protect=(), **fields):
        job = BackupJob.objects.create(status=BackupJob.Status.RUNNING, started_at=timezone.now(), **fields)
        execute(job, wait=True, say=lambda text: self.say(f"==> {text}"), protect=protect)
        if job.status == BackupJob.Status.FAILED:
            raise CommandError(job.error)
        return job

    def do_create(self, source, protect, **_):
        job = self.job(kind=BackupJob.Kind.CREATE, source=SOURCES[source], protect={protect} if protect else ())
        record = BackupRecord.objects.get(name=job.name)
        self.say(f"完成：{job.name}")
        self.say(f"    資料庫 {storage.human(record.db_bytes)}，{record.file_count} 個檔案（{storage.human(record.file_bytes)}），"
                 f"刪除可釋出 {storage.human(record.frees_bytes)}")

    def do_list(self, **_):
        storage.refresh()
        records = sorted(BackupRecord.objects.all(), key=lambda record: record.name[-15:], reverse=True)
        if not records:
            self.say("還沒有任何備份。")
        else:
            columns = [(30, False), (12, False), (9, False), (10, True), (24, True), (12, True)]

            def row(*cells):
                self.say("  ".join(pad(cell, width, right) for cell, (width, right) in zip(cells, columns)).rstrip())

            row("名稱", "建立方式", "版本", "資料庫", "檔案", "刪除可釋出")
            for record in records:
                made = "匯入" if record.imported_at else source_label(record.source)
                row(record.name, made, (record.revision or "-")[:7], storage.human(record.db_bytes),
                    f"{record.file_count} 個，{storage.human(record.file_bytes)}", storage.human(record.frees_bytes))
            if any(record.imported_at for record in records):
                self.say("匯入的備份不算在保留份數裡，也不會自動刪除；不需要時用 sudo ./start.sh backup-delete <名稱> 刪除。")
        state = BackupState.current()
        line = f"\n備份合計占用 {storage.human(state.used_bytes)}"
        if state.disk_free_bytes is not None:
            line += f"，磁碟剩餘 {storage.human(state.disk_free_bytes)} / 共 {storage.human(state.disk_total_bytes)}"
        self.say(line)

    def do_space(self, **_):
        storage.root().mkdir(parents=True, exist_ok=True)
        free, need = storage.space()
        self.say(f"磁碟剩餘 {storage.human(free)}，備份至少需要 {storage.human(need)}")
        if free < need:
            raise CommandError("空間不夠備份。", returncode=NO_ROOM)

    def do_info(self, name, **_):
        storage.path_of(name)
        storage.refresh()
        record = BackupRecord.objects.filter(name=name).first()
        if record is None:
            raise CommandError(f"{name} 的 manifest.json 不存在或無法讀取。")
        self.say(f"名稱：      {record.name}")
        self.say(f"建立時間：  {when(record.created_at)}")
        self.say(f"建立方式：  {source_label(record.source)}{f'（{record.actor}）' if record.actor else ''}")
        if record.imported_at:
            self.say(f"匯入：      {when(record.imported_at)}，從 {record.imported_from or '未知的檔案'}；不會自動刪除")
        self.say(f"程式版本：  {record.revision or '未知'}（HUB_VERSION={record.hub_version or '未知'}）")
        self.say(f"資料庫：    {storage.human(record.db_bytes)}")
        self.say(f"檔案：      {record.file_count} 個，{storage.human(record.file_bytes)}")
        self.say(f"刪除可釋出：{storage.human(record.frees_bytes)}")

    def do_delete(self, name, **_):
        storage.path_of(name)
        self.job(kind=BackupJob.Kind.DELETE, source=Source.COMMAND, name=name)
        self.say(f"已刪除 {name}")

    def do_adopt(self, name, file, **_):
        storage.mark_imported(name, file)
        storage.refresh()
        self.say(f"已登記 {name} 為匯入的備份")

    def do_check(self, name, **_):
        try:
            problems, unknown = storage.check(name)
        except storage.BackupError as failure:
            raise CommandError(str(failure)) from None
        for problem in problems:
            self.stderr.write(f"!! {problem}")
        if problems:
            raise CommandError(f"{name} 不完整，不能用來還原。")
        if unknown:
            self.stderr.write(f"!! 這份備份比目前的程式新，它有目前程式沒有的資料庫遷移：{', '.join(unknown)}")
            revision = (storage.read_manifest(storage.path_of(name)) or {}).get("revision", "")
            version = f"sha-{revision[:12]}" if revision else "備份時的版本"
            raise CommandError(f"先把 .env 的 HUB_VERSION 改成 {version} 並執行 sudo ./start.sh，再還原。", returncode=NEWER)
        self.say(f"{name} 完整，可以還原。")
