"""Photos sent to the bot as questions in a mistake notebook (docs/docs/MISTAKES_PLAN.md, 用 Telegram 傳照片).

Choosing one with /mistake sends every later photo there until /album chooses an album again. Receiving, grouping
and the limits are those of albums (uploads.py); each photo then becomes one question, its caption the note."""
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.files.uploadedfile import SimpleUploadedFile

from mistakes import hooks, services

from . import notify, uploads
from .models import TelegramLink

OFF = "錯題本目前沒有開放"
OFF_BODY = "管理員可以在「系統 › 網站設定」開啟。要把相片放進相簿，用 /album 選一本。"


def notebooks(query=""):
    found = services.notebooks()
    if query:
        found = found.filter(title__icontains=query)
    return found.order_by("-updated_at")


def usable(document_id):
    """The notebook with this id (buttons come from Telegram), or None."""
    try:
        return notebooks().filter(pk=document_id).first() if document_id else None
    except (ValueError, DjangoValidationError):
        return None


def chosen(link):
    """Whether photos go to a notebook now. It may be gone since: then they go nowhere, never into an album."""
    return link.uploads_to == TelegramLink.Target.MISTAKES


def current(link):
    return usable(link.current_notebook_id) if chosen(link) else None


def keyboard(link, documents, search=False):
    rows = [[uploads.button(document, current(link), "mistake")] for document in documents]
    if search:
        rows.append([{"text": "搜尋…", "callback_data": "mistake:search"}])
    return {"inline_keyboard": rows} if rows else None


def show(link, query=""):
    if not hooks.enabled():
        return notify.queue(link, "reply", OFF, OFF_BODY)
    if query:
        found = list(notebooks(query)[:uploads.FOUND])
        if not found:
            return notify.queue(link, "reply", f"找不到「{query}」", "換個關鍵字再試，或用 /mistake 看最近的錯題本。")
        return notify.queue(link, "reply", f"「{query}」找到 {len(found)} 本", "點一下就切換。", markup=keyboard(link, found))
    found = list(notebooks()[:uploads.RECENT + 1])
    if not found:
        return notify.queue(link, "reply", "還沒有錯題本", "先在網站的集合頁按「新增錯題本」，再回來用 /mistake 選。",
                            url="/app/", link_text="開啟網站")
    more, found = len(found) > uploads.RECENT, found[:uploads.RECENT]
    now = current(link)
    if now and now not in found:
        found.insert(0, now)
    title = f"目前：錯題本〈{now.title}〉" if now else "要放進哪一本錯題本？"
    return notify.queue(link, "reply", title, "點一下就切換。之後傳的相片，一張就是一題。", markup=keyboard(link, found, search=more))


def choose(link, document_id):
    if not hooks.enabled():
        return notify.queue(link, "reply", OFF, OFF_BODY)
    document = usable(document_id)
    if document is None:
        return notify.queue(link, "reply", "這本錯題本已經不存在", "用 /mistake 重新選擇。")
    link.uploads_to, link.current_notebook = TelegramLink.Target.MISTAKES, document
    link.save(update_fields=["uploads_to", "current_notebook"])
    return notify.queue(link, "reply", "已切換到錯題本",
                        f"之後的相片會放進〈{document.title}〉，一張就是一題，說明文字會存成筆記。\n"
                        "題目的字比較小時，請用「檔案」方式傳送。\n要改回相簿，用 /album。",
                        url=f"/app/docs/{document.pk}/", link_text="開啟錯題本")


def ranges(numbers):
    """[3, 4, 5, 8] -> 第 3–5、8 題"""
    parts = []
    for number in sorted(numbers):
        if parts and parts[-1][1] == number - 1:
            parts[-1][1] = number
        else:
            parts.append([number, number])
    return f"第 {'、'.join(str(a) if a == b else f'{a}–{b}' for a, b in parts)} 題"


def add_group(client, link, items):
    """Every photo is a question of its own, in the order they were sent."""
    if not hooks.enabled():
        return notify.queue(link, "reply", OFF, f"{len(items)} 張沒有上傳。{OFF_BODY}")
    notebook = current(link)
    if notebook is None:
        return notify.queue(link, "reply", "選好的錯題本已經不存在",
                            f"{len(items)} 張沒有上傳。用 /mistake 選另一本，或用 /album 選相簿，再傳一次。")
    added, failed, compressed = [], [], False
    for item in items:
        try:
            upload = SimpleUploadedFile("telegram-photo", uploads.fetch(client, item))
            added.append(services.add_item(link.user, notebook.pk, upload, {"note": item.caption}))
        except Exception as failure:  # noqa: BLE001 — every reason is told back, the rest still go in
            failed.append(uploads.told(failure))
            continue
        compressed = compressed or not item.as_file
    lines = []
    if added:
        numbers = services.numbered([notebook.pk])
        lines.append(f"已加入〈{notebook.title}〉{ranges(numbers[item.pk] for item in added if item.pk in numbers)}。"
                     "重要性和為什麼錯，可以到網站上填。")
    if failed:
        lines.append(f"{len(failed)} 張沒有上傳：{'；'.join(sorted(set(failed)))}")
    if compressed:
        lines.append(uploads.COMPRESSED)
    title = "已加入錯題本" if added and not failed else ("部分沒有上傳" if added else "沒有上傳")
    url = f"/app/docs/{notebook.pk}/" + (f"questions/{added[0].pk}/" if len(added) == 1 else "") if added else ""
    return notify.queue(link, "reply", title, "\n".join(lines), url=url, link_text="開啟這題" if len(added) == 1 else "開啟錯題本")
