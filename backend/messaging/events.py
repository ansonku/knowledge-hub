"""C1: every event the admin pages can switch on or off (docs/docs/MESSAGING_PLAN.md, 通知事件與開關).

Add one here and call messaging.notify.notify() where it happens; the switch shows up by itself."""
from dataclasses import dataclass

SYSTEM, SECURITY, CONTENT, MEMBERS = "system", "security", "content", "members"
CATEGORIES = [(SYSTEM, "系統"), (SECURITY, "安全"), (CONTENT, "內容"), (MEMBERS, "成員")]
# Not sent to the admin who did it, unless 自己做的也通知我 is on.
PERSONAL = {CONTENT, MEMBERS}


@dataclass(frozen=True)
class Event:
    key: str
    category: str
    label: str
    hint: str
    default: bool


EVENTS = {event.key: event for event in [
    Event("backup_failed", SYSTEM, "備份失敗", "排程或手動備份沒有完成", True),
    Event("disk_low", SYSTEM, "硬碟剩餘空間不足", "低於上傳保留空間的兩倍時", True),
    Event("backup_worker_down", SYSTEM, "backup 服務停止回應", "超過兩分鐘沒有回報", True),
    Event("backup_overdue", SYSTEM, "太久沒有成功備份", "自動備份超過兩個週期沒有成功", True),
    Event("backup_done", SYSTEM, "備份完成", "每次備份成功都通知", False),
    Event("site_operation_done", SYSTEM, "還原或重設網站完成", "包括失敗時自動換回", False),
    Event("admin_added", SECURITY, "有人被設成管理員", "包括首次設定精靈接手的管理員", True),
    Event("mfa_disabled", SECURITY, "有人關閉了雙因素驗證", "本人關閉或管理員重設", True),
    Event("login_failures", SECURITY, "登入連續失敗", "同一個帳號 10 分鐘內失敗 5 次", True),
    Event("comment_new", CONTENT, "公開站有新留言", "暱稱、文章與留言內容；待審核的可以直接核准或刪除", True),
    Event("document_created", CONTENT, "有人新增了文件", "標題、集合與連結", False),
    Event("publication_changed", CONTENT, "公開文章上線或下線", "標題與公開網址", False),
    Event("member_activated", MEMBERS, "新成員啟用了帳號", "名稱與角色", False),
]}

# Messages that are not events: always sent, whatever the switches say.
SERVICE = {"test", "linked", "unlinked", "relinked", "reply", "stranger"}
