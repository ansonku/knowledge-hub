import gzip
from datetime import datetime, timedelta, timezone as dt_timezone
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.sessions.backends.db import SessionStore
from django.contrib.sessions.models import Session
from django.test import Client, TestCase
from django.utils import timezone

from documents.models import ArticleViewDaily, Document
from messaging import hooks
from messaging.models import NotificationSettings, Outbox, TelegramLink
from users.lifecycle import audit
from users.models import AuditLog, User

from . import schedule, storage, worker
from .fingerprint import IGNORED_COLUMNS, IGNORED_TABLES, fingerprint
from .models import BackupJob, BackupRecord, BackupSchedule, Source
from .test_api import URL, online
from .tests import BackupTestCase, fake_dump

TAIPEI = ZoneInfo("Asia/Taipei")


def at(text, zone=TAIPEI):
    return datetime.fromisoformat(text).replace(tzinfo=zone)


class SlotTests(TestCase):
    def check(self, moment, before, after, **fields):
        row = BackupSchedule(**fields)
        found = [f"{schedule.slot(row, at(moment), direction):%Y-%m-%d %H:%M}" for direction in (-1, 1)]
        self.assertEqual(found, [before, after])

    def test_times(self):
        # 2026-12-13 is a Sunday.
        self.check("2026-12-13 02:59", "2026-12-12 03:00", "2026-12-13 03:00", every="day")
        self.check("2026-12-13 03:00", "2026-12-13 03:00", "2026-12-14 03:00", every="day")
        self.check("2026-12-13 12:00", "2026-12-13 03:00", "2026-12-20 03:00", every="week")
        self.check("2026-12-13 12:00", "2026-12-09 03:00", "2026-12-16 03:00", every="week", weekday=2)
        self.check("2026-12-13 12:00", "2026-11-28 03:00", "2026-12-28 03:00", every="month", day=28)
        self.check("2026-03-01 00:00", "2026-02-28 03:00", "2026-03-28 03:00", every="month", day=28)


class FingerprintTests(BackupTestCase):
    def changes(self):
        before = self.last
        self.last = fingerprint()
        return self.last != before

    def test_what_counts_as_a_change(self):
        self.last = fingerprint()
        self.assertFalse(self.changes())
        # Signing in, reading and the services' own records do not.
        SessionStore().create()
        User.objects.filter(pk=self.admin.pk).update(last_login=timezone.now())
        audit("login", self.admin, actor=self.admin)
        document = Document.objects.create(title="一", format="md", created_by=self.admin)
        self.assertTrue(self.changes())
        ArticleViewDaily.objects.create(document=document, day=timezone.localdate(), count=3)
        BackupJob.objects.create(kind="create", source=Source.ADMIN)
        self.write("staging/another", b"half")
        self.assertFalse(self.changes())
        Document.objects.update(title="二")
        self.assertTrue(self.changes())
        self.write("images/d1/i2.png", b"new")
        self.assertTrue(self.changes())
        (self.documents / "images/d1/i2.png").unlink()
        self.assertTrue(self.changes())

    def test_the_lists_name_real_tables_and_columns(self):
        from django.db import connection
        with connection.cursor() as cursor:
            tables = set(connection.introspection.table_names(cursor))
            self.assertEqual(IGNORED_TABLES - tables, {"hub_security_cache"} - tables)
            for table, columns in IGNORED_COLUMNS.items():
                found = {column.name for column in connection.introspection.get_table_description(cursor, table)}
                self.assertLessEqual(set(columns), found, table)


class DumpTests(BackupTestCase):
    def test_sign_ins_stay_out_of_the_dump(self):
        session = SessionStore()
        session["who"] = "x"
        session.create()
        with storage.exclusive():
            name = storage.create(Source.ADMIN)
        with gzip.open(self.root / name / "db.sql.gz", "rt") as dump:
            text = dump.read()
        self.assertIn("CREATE TABLE public.django_session", text)
        self.assertNotIn("COPY public.django_session", text)
        self.assertIn("COPY public.users_user", text)
        self.assertTrue(Session.objects.filter(pk=session.session_key).exists())


class TickTests(BackupTestCase):
    def setUp(self):
        super().setUp()
        patch.object(storage, "dump_database", side_effect=fake_dump).start()
        self.addCleanup(patch.stopall)
        NotificationSettings.current()  # made the first time something is sent
        self.start = at("2026-12-13 12:00")
        self.set(enabled=True, every="day", handled_until=self.start)

    def set(self, **fields):
        BackupSchedule.current()
        BackupSchedule.objects.filter(pk=1).update(**fields)

    def run_at(self, moment):
        """What the service does at that time. Returns the job it ran."""
        with patch.object(storage, "now", return_value=moment):
            schedule.tick()
            job = worker.claim()
            if job:
                worker.execute(job)
                schedule.finished(job)
        return job

    @property
    def row(self):
        return BackupSchedule.objects.get(pk=1)

    def test_backs_up_when_it_is_time_and_only_once(self):
        self.assertIsNone(self.run_at(self.start))
        self.assertEqual(self.row.next_run_at, at("2026-12-14 03:00"))
        self.assertEqual(self.row.utc_offset_minutes, 480)
        job = self.run_at(at("2026-12-14 03:00"))
        self.assertEqual((job.status, job.source, job.requested_by), ("done", "schedule", None))
        self.assertTrue(job.name.startswith("full-"))
        self.assertEqual(storage.read_manifest(self.root / job.name)["actor"], "")
        self.assertEqual((self.row.last_outcome, self.row.last_name), ("done", job.name))
        self.assertEqual(self.row.next_run_at, at("2026-12-15 03:00"))
        self.assertIsNone(self.run_at(at("2026-12-14 03:01")))

    def test_nothing_changed_nothing_made(self):
        first = self.run_at(at("2026-12-14 03:00"))
        self.assertIsNone(self.run_at(at("2026-12-15 03:00")))
        self.assertEqual((self.row.last_outcome, self.row.last_name), ("unchanged", first.name))
        self.write("images/d1/new.png", b"new")
        self.assertIsNotNone(self.run_at(at("2026-12-16 03:00")))

    def test_imported_and_older_backups_do_not_count(self):
        first = self.run_at(at("2026-12-14 03:00"))
        storage.mark_imported(first.name, "x.tar")
        self.assertIsNotNone(self.run_at(at("2026-12-15 03:00")))

    def test_off_at_the_time_made_up_for_once(self):
        self.assertIsNotNone(self.run_at(at("2026-12-20 09:00")))
        self.write("images/d1/new.png", b"new")
        self.assertIsNone(self.run_at(at("2026-12-20 09:05")))

    def test_switched_off(self):
        self.set(enabled=False)
        self.assertIsNone(self.run_at(at("2026-12-14 03:00")))

    def test_waits_for_another_job(self):
        other = BackupJob.objects.create(kind="create", source=Source.ADMIN, status="running")
        with patch.object(storage, "now", return_value=at("2026-12-14 03:00")):
            self.assertIsNone(schedule.tick())
            other.delete()
            self.assertIsNotNone(schedule.tick())

    def test_a_failure_is_tried_again_a_few_times(self):
        now = at("2026-12-14 03:00")
        with patch.object(storage, "create", side_effect=storage.BackupError("滿了")):
            for attempt in range(schedule.RETRIES + 1):
                job = self.run_at(now)
                self.assertEqual(job.status, "failed", attempt)
                self.assertIsNone(self.run_at(now + timedelta(minutes=5)))
                self.set(retry_at=now if self.row.retry_at else None)
        self.assertIsNone(self.row.retry_at)
        self.assertIsNone(self.run_at(now))
        self.assertIsNotNone(self.run_at(at("2026-12-15 03:00")))
        self.assertEqual((self.row.last_outcome, self.row.retries), ("done", 0))

    def test_cut_short_by_a_restart(self):
        BackupJob.objects.create(kind="create", source=Source.SCHEDULE, status="running")
        worker.recover()
        self.assertEqual(self.row.last_outcome, "failed")
        self.assertIsNotNone(self.row.retry_at)

    def make_automatic(self, *days):
        for day in days:
            self.write(f"images/d1/{day}.png", b"x")
            self.assertIsNotNone(self.run_at(at(f"2026-12-{day} 03:00")))

    def test_its_own_number_is_kept_apart_from_the_others(self):
        with self.sequential_names(), storage.exclusive():
            manual = [storage.create(Source.ADMIN) for _ in range(8)][1:]
        self.make_automatic(14, 15, 16, 17)
        automatic = [name for name in storage.backups("full") if storage.is_automatic(name)]
        self.assertEqual([name[:13] for name in automatic], ["full-20261217", "full-20261216", "full-20261215"])
        self.assertLessEqual(set(manual), set(storage.backups("full")))
        self.assertEqual(len(storage.backups("full")), 10)

    def test_fewer_go_only_when_asked(self):
        self.set(keep=5)
        self.make_automatic(14, 15, 16)
        self.set(keep=1)  # as after a restore to a time with another number
        schedule.tick(now=at("2026-12-16 04:00"))
        self.assertEqual(len(storage.backups("full")), 3)
        self.set(prune_now=True)
        with storage.exclusive():
            schedule.tick(now=at("2026-12-16 04:00"))
        self.assertTrue(self.row.prune_now)
        schedule.tick(now=at("2026-12-16 04:00"))
        self.assertEqual((storage.backups("full"), self.row.prune_now), (["full-20261216-030000"], False))

    def test_overdue(self):
        now = timezone.now()
        self.set(last_ok_at=now - timedelta(days=2))
        self.assertFalse(schedule.overdue(self.row))
        self.set(last_ok_at=now - timedelta(days=4))
        self.assertTrue(schedule.overdue(self.row))
        TelegramLink.objects.create(user=self.admin, telegram_user_id=1, chat_id=1)
        hooks.check_backup_schedule()
        hooks.check_backup_schedule()
        self.assertEqual(Outbox.objects.filter(event="backup_overdue").count(), 1)
        self.set(last_ok_at=now)
        hooks.check_backup_schedule()
        self.assertIn("已恢復", Outbox.objects.latest("pk").summary)
        self.set(enabled=False, last_ok_at=now - timedelta(days=99))
        self.assertFalse(schedule.overdue(self.row))


class ScheduleApiTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("admin", "admin@example.test", role=User.Role.ADMIN)
        self.client.force_login(self.admin)

    def put(self, client=None, **data):
        return (client or self.client).put(f"{URL}schedule/", data, content_type="application/json")

    def test_only_admins(self):
        editor = Client()
        editor.force_login(User.objects.create_user("editor", "editor@example.test", role=User.Role.EDITOR))
        for client in (editor, Client()):
            self.assertEqual(self.put(client, enabled=True).status_code, 403)

    def test_defaults_and_changes(self):
        online()
        data = self.client.get(URL).json()["schedule"]
        self.assertEqual((data["enabled"], data["every"], data["weekday"], data["time"]), (False, "week", 6, "03:00"))
        data = self.put(enabled=True, every="month", day=5, time="04:30").json()["schedule"]
        self.assertEqual((data["enabled"], data["every"], data["day"], data["time"], data["next_run_at"]), (True, "month", 5, "04:30", None))
        row = BackupSchedule.objects.get()
        self.assertEqual(row.updated_by, self.admin)
        self.assertIsNotNone(row.handled_until)
        entry = AuditLog.objects.get(action="backup_schedule_updated")
        self.assertEqual(entry.metadata["backup_schedule"]["time"], {"from": "03:00", "to": "04:30"})
        self.put(enabled=True)
        self.assertEqual(AuditLog.objects.filter(action="backup_schedule_updated").count(), 1)

    def test_keeping_fewer_says_what_goes_first(self):
        for day in (11, 12, 13):
            BackupRecord.objects.create(
                name=f"full-202612{day}-030000", kind="full", source=Source.SCHEDULE, created_at=timezone.now(),
                db_bytes=1, file_count=1, file_bytes=1, frees_bytes=1, mode="link")
        BackupSchedule.current()
        BackupSchedule.objects.update(handled_until=at("2026-12-13 12:00"))
        answer = self.put(keep=2)
        self.assertEqual((answer.status_code, answer.json()["prune"]), (409, ["full-20261211-030000"]))
        self.assertEqual(BackupSchedule.objects.get().keep, 3)
        self.assertEqual(self.put(keep=2, confirm_prune=["full-20261212-030000"]).status_code, 409)
        self.assertEqual(self.put(keep=2, confirm_prune=answer.json()["prune"]).json()["schedule"]["keep"], 2)
        row = BackupSchedule.objects.get()
        self.assertEqual((row.prune_now, row.handled_until), (True, at("2026-12-13 12:00")))
        self.put(keep=30)
        self.assertFalse(BackupSchedule.objects.get().prune_now)

    def test_bad_values(self):
        for data in ({"every": "hour"}, {"weekday": 7}, {"day": 0}, {"day": 29}, {"time": "25:00"}, {"enabled": None},
                     {"keep": 0}, {"keep": 31}):
            self.assertEqual(self.put(**data).status_code, 400, data)

    def test_the_host_clock_may_differ(self):
        row = BackupSchedule.current()
        with patch.object(storage, "now", return_value=at("2026-12-13 12:00", dt_timezone.utc)):
            schedule.tick()
        row.refresh_from_db()
        self.assertEqual((row.next_run_at.isoformat(), row.utc_offset_minutes), ("2026-12-20T03:00:00+00:00", 0))
