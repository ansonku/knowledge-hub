"""The page that lets a browser's extension in. The token endpoint is the one AI tools use (linkbooks.oauth)."""
from linkbooks import oauth

from . import connections, hooks


class AllowForm(oauth.AllowForm):
    service = connections


class AuthorizationView(oauth.AuthorizationView):
    form_class = AllowForm
    template_name = "clipper/connect.html"
    service = connections
    unknown = "這個擴充功能沒有登記在這個網站。請從個人設定重新下載，再試一次。"

    def not_ready(self, request):
        if not hooks.enabled():
            return "網頁剪藏目前是關閉的，請先到系統管理打開。"
