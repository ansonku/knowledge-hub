"""M7c: while the backup service restores or resets the site, every request gets the maintenance page.

The flag is a file in STATE_DIR (backups.state), not a database row: the database is what is being replaced.
Workspace pages are served by nginx without Django; the frontend follows the 503 from the API there.
"""
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse
from django.template.loader import render_to_string
from django.views.decorators.cache import never_cache

from . import state

# The health check keeps Docker from restarting the backend mid-restore; the page and its status stay reachable.
OPEN_PATHS = ("/api/health", "/api/maintenance", "/maintenance/", "/assets/", "/favicon")
STEPS = {
    "restore": [("check", "檢查備份"), ("backup", "備份目前的狀態"), ("database", "還原資料庫"), ("files", "換回文件與影片"),
                ("migrate", "更新資料庫結構並檢查")],
    "reset": [("backup", "備份目前的狀態"), ("database", "清空資料庫"), ("files", "清空文件與影片"), ("migrate", "建立新的資料庫結構")],
}
TITLES = {"restore": "正在還原資料", "reset": "正在重設網站"}


class MaintenanceMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path_info
        if path.startswith(OPEN_PATHS) or not state.in_maintenance():
            return self.get_response(request)
        if path.startswith("/api/"):
            return JsonResponse({"detail": "網站正在維護，請稍後再試。", "maintenance": True}, status=503)
        return HttpResponseRedirect("/maintenance/")


def progress():
    """What the maintenance page shows: the operation, its steps and where it is. No names, paths or errors.

    When nothing runs, only when the last restore or reset finished: a page that asked for one can tell it is
    over even if it never saw it running (a small site restores in about a second)."""
    flag = state.read(state.MAINTENANCE)
    if flag is None:
        return {"active": False, "finished_at": (state.read(state.LAST_OPERATION) or {}).get("finished_at")}
    operation = flag.get("operation", "restore")
    current = flag.get("step")
    keys = [key for key, _ in STEPS.get(operation, [])]
    reached = keys.index(current) if current in keys else -1
    return {
        "active": True,
        "operation": operation,
        "title": TITLES.get(operation, "網站維護中"),
        "rolling_back": current == "rollback",
        "steps": [{"label": label, "state": "done" if i < reached else "now" if i == reached else "todo"}
                  for i, (_, label) in enumerate(STEPS.get(operation, []))],
    }


@never_cache
def maintenance_status(request):
    return JsonResponse(progress())


@never_cache
def maintenance_page(request):
    status = progress()
    if not status["active"]:
        return HttpResponseRedirect("/")
    # Without the request: context processors read the database, which may be mid-way through being recreated.
    return HttpResponse(render_to_string("backups/maintenance.html", {"status": status}), status=503)
