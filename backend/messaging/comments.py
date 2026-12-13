"""L4: new comments in Telegram, with buttons to publish or delete them (docs/docs/COMMENTS_PLAN.md, Telegram).

The one message that carries what somebody wrote: without it nobody could decide there. The buttons do what the
review page does (comments.review), checked again at every press, and the message then says what became of it."""
from datetime import timedelta
from html import escape
from uuid import UUID

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from comments import review
from comments.models import Comment
from users.models import User
from users.permissions import acts_as_admin

from . import notify
from .models import AlertState

EVENT = "comment_new"
REVIEW_PAGE = "/app/admin/comments/"
# One by one up to EACH in WINDOW; what comes after that is counted and sent as one message when the window ends.
WINDOW = timedelta(minutes=10)
EACH = 5
STATE = "comments:new"
MAX_TEXT = 300
MAX_QUOTE = 60
LINK_TEXT = "到網站查看"
HANDLED = "這則已經處理過了。"
NOT_NOW = "管理員需要先開啟雙因素驗證，才能使用管理功能。"


def clip(text, length):
    return text if len(text) <= length else f"{text[:length]}…"


def author(comment):
    """For admins: who it really is, also when the site name signs for them in public."""
    if comment.user is None:
        return comment.visitor_name or "訪客"
    name = comment.user.display_name or comment.user.username
    return f"{name}（{'管理員' if comment.user.role == User.Role.ADMIN else '成員'}）"


def buttons(comment):
    if comment.status != Comment.Status.PENDING:
        return None
    return {"inline_keyboard": [[
        {"text": "核准", "callback_data": f"comment:approve:{comment.pk}"},
        {"text": "刪除", "callback_data": f"comment:delete:{comment.pk}"},
    ]]}


def describe(comment):
    """(body, link) of the message about a comment."""
    lines = [f"{author(comment)} 在〈{comment.document.title}〉"]
    target = comment.reply_to or (None if comment.reply_to_deleted else comment.parent)
    if target is not None and not target.deleted_at:
        lines.append(f"回覆 {author(target)}：「{clip(' '.join(target.text.split()), MAX_QUOTE)}」")
    lines += ["", clip(comment.text, MAX_TEXT)]
    waits = comment.status == Comment.Status.PENDING or comment.deleted_at
    return "\n".join(lines), REVIEW_PAGE if waits else f"/articles/{comment.document_id}/#comments"


def find(comment_id):
    return Comment.objects.select_related(
        "document", "user", "parent__user", "reply_to__user").filter(pk=comment_id).first()


# ---- new ones ---------------------------------------------------------------------------------------------
def added(comment):
    """Called once for every new comment, inside its transaction."""
    if not notify.enabled(EVENT):
        return
    comment = find(comment.pk)
    # Admins answering visitors would use up the window for the comments that need them.
    if not (comment.user and comment.user.role == User.Role.ADMIN) and not count_one():
        return
    title = "新留言，等你審核" if comment.status == Comment.Status.PENDING else "新留言"
    body, url = describe(comment)
    notify.notify(EVENT, title, body, url, comment.user, LINK_TEXT, buttons(comment), f"{title}：{body.splitlines()[0]}")


@transaction.atomic
def count_one(now=None):
    """Whether this one still gets a message of its own."""
    now = now or timezone.now()
    state = AlertState.objects.select_for_update().get_or_create(key=STATE)[0]
    if state.window_start and now - state.window_start >= WINDOW:
        close(state, now)
    if state.window_start is None:
        state.window_start, state.count = now, 0
    state.count += 1
    state.save(update_fields=["window_start", "count"])
    return state.count <= EACH


def close(state, now):
    """The window is over: one message for those that got none."""
    more = state.count - EACH
    state.window_start, state.count = None, 0
    state.save(update_fields=["window_start", "count"])
    if more <= 0:
        return
    waiting = Comment.objects.filter(status=Comment.Status.PENDING, deleted_at=None, document__is_trashed=False).count()
    notify.notify(EVENT, f"另外還有 {more} 則新留言",
                  f"短時間內留言較多，沒有逐則通知。目前共有 {waiting} 則待審核。" if waiting else "短時間內留言較多，沒有逐則通知。目前沒有待審核的留言。",
                  REVIEW_PAGE if waiting else f"{REVIEW_PAGE}?tab=approved", link_text=LINK_TEXT)


@transaction.atomic
def flush(now=None):
    """Run by the messenger every minute."""
    now = now or timezone.now()
    state = AlertState.objects.select_for_update().filter(key=STATE, window_start__lte=now - WINDOW).first()
    if state:
        close(state, now)


# ---- the buttons ------------------------------------------------------------------------------------------
def press(user, data, shown=""):
    """A button under one of these messages. Returns (a short answer, the message's new text or None, its buttons).

    `shown` is the message as Telegram has it, for when the comment itself is gone."""
    if not acts_as_admin(user):
        return NOT_NOW, None, None
    action, _, value = data.partition(":")
    if action == "undo":
        return undo(user, value, shown)
    try:
        comment_id = UUID(value)
    except ValueError:
        return "", None, None
    if action not in ("approve", "delete"):
        return "", None, None
    # Only while it waits: somebody may have published it on the site since this message was sent.
    result = review.act("approve_trust" if action == "approve" else "delete", [comment_id], user, waiting_only=True)
    comment = find(comment_id)
    if not result["changed"]:
        return HANDLED, outcome(comment, state_of(comment), shown), None
    if action == "approve":
        done = "已核准，這位訪客之後免審核。" if result["visitors"] else "已核准，留言已公開。"
    else:
        done = "已刪除。"
    return done, outcome(comment, done, shown), {"inline_keyboard": [[
        {"text": "復原（10 分鐘內）", "callback_data": f"comment:undo:{result['undo']}"}]]}


def undo(user, code, shown):
    ids = review.undo_comments(code, user)
    try:
        result = review.undo(code, user)
    except ValidationError:
        comment = find(ids[0]) if ids else None
        return review.UNDO_GONE, outcome(comment, state_of(comment), shown) if comment else escape(shown) or None, None
    comment = find(ids[0]) if ids else None
    if comment is None or not result["changed"]:
        return "之後已經有變動，沒有復原。", outcome(comment, state_of(comment), shown), None
    body, url = describe(comment)
    return "已復原。", notify.render("新留言，等你審核", body, url, LINK_TEXT), buttons(comment)


def state_of(comment):
    if comment is None or comment.deleted_at:
        return "這則留言已經刪除。"
    return HANDLED if comment.status == Comment.Status.APPROVED else "這則留言還在等待審核。"


def outcome(comment, line, shown):
    """The same message with what became of it on top."""
    if comment is None:
        return f"<b>{escape(line)}</b>\n{escape(shown)}".strip()
    body, url = describe(comment)
    return notify.render(line, body, url, LINK_TEXT)
