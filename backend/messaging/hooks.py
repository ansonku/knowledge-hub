"""C1.3: where events come from (docs/docs/MESSAGING_PLAN.md, 通知事件與開關).

Most hang off records the site already writes (the audit log, new documents, publication history), so the code
that writes them does not change. Backups and restores call in from the backup service; the disk and the backup
service's heartbeat are checked by the messenger every minute."""
import functools
import logging
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.signals import user_login_failed
from django.db import transaction
from django.db.models import Q
from django.db.models.signals import post_save
from django.utils import timezone

from . import notify
from .models import AlertState

logger = logging.getLogger(__name__)
MAINTENANCE = "/app/admin/maintenance/"
AUDIT = "/app/admin/audit/"
LOGIN_WINDOW = timedelta(minutes=10)
LOGIN_FAILURES = 5
LOGIN_COOLDOWN = timedelta(hours=1)
# allauth removes the authenticator and the recovery codes one by one: one message for both.
MFA_COOLDOWN = timedelta(minutes=2)
WORKER_SILENT = timedelta(minutes=2)


def safe(handler):
    """A message that cannot be queued never breaks what the site was doing: its own savepoint, logged."""
    @functools.wraps(handler)
    def run(*args, **kwargs):
        try:
            with transaction.atomic():
                return handler(*args, **kwargs)
        except Exception:
            logger.exception("Could not queue the message for %s.", handler.__name__)
            return None
    return run


def name_of(user):
    return (user.display_name or user.username) if user else "指令"


def member_url(user):
    return f"/app/admin/members/{user.pk}/"


# ---- the audit log ----------------------------------------------------------------------------------------
@safe
def audit_written(sender, instance, created, raw=False, **kwargs):
    if not created or raw:
        return
    action, target, actor, data = instance.action, instance.target, instance.actor, instance.metadata or {}
    if action == "role_changed" and data.get("role") == "admin" and data.get("old_role") != "admin":
        notify.notify("admin_added", "有人被設成管理員", f"{name_of(target)} 由 {name_of(actor)} 設成管理員。", member_url(target))
    elif action in ("admin_bootstrapped", "setup_takeover"):
        how = "首次設定精靈建立" if action == "admin_bootstrapped" else "從備份還原後接手"
        notify.notify("admin_added", "有人被設成管理員", f"{name_of(target)}（{how}）。", member_url(target))
    elif action in ("mfa_disabled", "mfa_admin_reset", "mfa_command_reset"):
        if action == "mfa_disabled":
            how = "本人關閉了自己的雙因素驗證"
        elif action == "mfa_admin_reset":
            how = f"的雙因素驗證被 {name_of(actor)} 重設"
        else:
            how = "的雙因素驗證在主機上用指令重設"
        notify.notify_at_most(f"mfa:{target.pk}", MFA_COOLDOWN, "mfa_disabled", "有人關閉了雙因素驗證",
                              f"{name_of(target)} {how}。", AUDIT)
    elif action == "activated":
        notify.notify("member_activated", "新成員啟用了帳號", f"{name_of(target)}（{target.get_role_display()}）。",
                      member_url(target), actor=target)


# ---- documents and the public site ------------------------------------------------------------------------
@safe
def document_saved(sender, instance, created, raw=False, **kwargs):
    if not created or raw:
        return
    where = f"，在「{instance.category.name}」" if instance.category_id else ""
    notify.notify("document_created", "新文件", f"〈{instance.title}〉由 {name_of(instance.created_by)} 新增{where}。",
                  f"/app/docs/{instance.pk}/", actor=instance.created_by, link_text="開啟文件")


@safe
def publication_recorded(sender, instance, created, raw=False, **kwargs):
    if not created or raw or instance.action not in ("published", "withdrawn"):
        return
    if instance.action == "published":
        notify.notify("publication_changed", "公開文章上線", f"〈{instance.title}〉由 {name_of(instance.actor)} 公開。",
                      f"/articles/{instance.document_id}/", actor=instance.actor, link_text="開啟公開文章")
    else:
        notify.notify("publication_changed", "公開文章下線", f"〈{instance.title}〉由 {name_of(instance.actor)} 取消公開。",
                      f"/app/docs/{instance.document_id}/", actor=instance.actor, link_text="開啟文件")


@safe
def comment_added(sender, instance, created, raw=False, **kwargs):
    if not created or raw:
        return
    from .comments import added
    added(instance)


# ---- signing in -------------------------------------------------------------------------------------------
@safe
def login_failed(sender, credentials, request=None, **kwargs):
    """Count failures per existing account; names that match no account are not counted (nothing to warn about)."""
    from users.models import User
    given = next((str(credentials[key]) for key in ("email", "username", "login") if credentials.get(key)), "")
    if not given:
        return
    user = User.objects.filter(Q(email__iexact=given) | Q(username__iexact=given)).first()
    if user is None:
        return
    now = timezone.now()
    with transaction.atomic():
        state, _ = AlertState.objects.select_for_update().get_or_create(key=f"login:{user.pk}")
        if not state.window_start or now - state.window_start > LOGIN_WINDOW:
            state.window_start, state.count = now, 0
        state.count += 1
        state.save(update_fields=["window_start", "count"])
        count = state.count
    if count == LOGIN_FAILURES:
        address = ""
        if request is not None:
            address = request.META.get("HTTP_X_HUB_CLIENT_IP") or request.META.get("REMOTE_ADDR", "")
        notify.notify_at_most(f"login-notified:{user.pk}", LOGIN_COOLDOWN, "login_failures", "登入連續失敗",
                              f"{name_of(user)} 的帳號在 10 分鐘內登入失敗 {count} 次"
                              f"{f'，來源 IP {address}' if address else ''}。", AUDIT)


# ---- the backup service -----------------------------------------------------------------------------------
@safe
def backup_finished(job):
    """Called by backups.worker after a create job ends, done or failed."""
    from backups.models import BackupJob, Source
    if job.kind != BackupJob.Kind.CREATE:
        return
    name = job.name or "備份"
    if job.status == BackupJob.Status.FAILED:
        notify.raise_alert("backup", "backup_failed", "備份失敗", f"{name} 沒有完成：{job.error}", MAINTENANCE)
        return
    notify.resolve_alert("backup", "backup_failed", "備份", f"{name} 完成。", MAINTENANCE)
    source = Source(job.source).label if job.source in Source.values else job.source
    notify.notify("backup_done", "備份完成", f"{name}（{source}）。", MAINTENANCE)


@safe
def site_operation_finished(kind, result):
    """Called by backups.worker after a restore or reset (the database may just have been replaced)."""
    what = "還原" if kind == "restore" else "重設網站"
    if result.get("status") == "done":
        body = f"還原到 {result.get('backup', '')}。" if kind == "restore" else "網站已清空，首次設定精靈已開啟。"
        notify.notify("site_operation_done", f"{what}完成", body, MAINTENANCE)
    else:
        undone = {"rolled_back": "已自動換回原本的狀態。", "nothing_changed": "網站維持原本的狀態。"}.get(result.get("undone"), "")
        notify.notify("site_operation_done", f"{what}沒有成功", f"{result.get('error', '')}{undone}", MAINTENANCE)


# ---- checked by the messenger every minute ----------------------------------------------------------------
@safe
def check_disk():
    from backups.models import BackupState
    from backups.storage import human
    state = BackupState.current()
    if state.disk_free_bytes is None:
        return
    least = 2 * settings.UPLOAD_MIN_FREE_BYTES
    if state.disk_free_bytes < least:
        notify.raise_alert("disk", "disk_low", "硬碟剩餘空間不足",
                           f"剩 {human(state.disk_free_bytes)}，低於 {human(least)}。空間不夠時無法上傳與備份。", MAINTENANCE)
    else:
        notify.resolve_alert("disk", "disk_low", "硬碟空間", f"剩 {human(state.disk_free_bytes)}。", MAINTENANCE)


@safe
def check_backup_worker():
    from backups.models import BackupState
    seen = BackupState.current().worker_seen_at
    if seen is None:
        return
    if timezone.now() - seen > WORKER_SILENT:
        notify.raise_alert("backup_worker", "backup_worker_down", "backup 服務停止回應",
                           "超過兩分鐘沒有回報，備份與還原目前無法執行。請在主機上執行 sudo ./start.sh。", MAINTENANCE)
    else:
        notify.resolve_alert("backup_worker", "backup_worker_down", "backup 服務", "又開始回報了。", MAINTENANCE)


@safe
def check_backup_schedule():
    from backups.models import BackupSchedule
    from backups.schedule import overdue
    row = BackupSchedule.current()
    if overdue(row):
        notify.raise_alert("backup_overdue", "backup_overdue", "太久沒有成功備份",
                           "自動備份已經超過兩個週期沒有成功。", MAINTENANCE)
    else:
        notify.resolve_alert("backup_overdue", "backup_overdue", "自動備份", "又正常了。", MAINTENANCE)


@safe
def check_comments():
    from .comments import flush
    flush()


CHECKS = [check_disk, check_backup_worker, check_backup_schedule, check_comments]


def register():
    from comments.models import Comment
    from documents.models import ArticlePublicationAudit, Document
    from users.models import AuditLog
    post_save.connect(audit_written, sender=AuditLog, dispatch_uid="messaging.audit")
    post_save.connect(document_saved, sender=Document, dispatch_uid="messaging.document")
    post_save.connect(publication_recorded, sender=ArticlePublicationAudit, dispatch_uid="messaging.publication")
    post_save.connect(comment_added, sender=Comment, dispatch_uid="messaging.comment")
    user_login_failed.connect(login_failed, dispatch_uid="messaging.login_failed")
