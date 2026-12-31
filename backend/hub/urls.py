from django.urls import include, path

from backups import api as backups_api
from comments import admin_api as comments_admin, api as comments_api
from faces import api as faces_api, people_api
from linkbooks import oauth
from messaging import api as messaging_api
from backups import setup_restore
from backups.maintenance import maintenance_page, maintenance_status
from documents.preview import html_preview
from users import setup
from documents.publication import public_article_page, public_site_page

from . import onboarding
from .audit import audit_feed
from .maintenance import run_maintenance
from .system import system_status
from .views import health, site_root

urlpatterns = [
    path("", site_root, name="site_root"),
    path("api/health", health, name="health"),
    path("api/maintenance", maintenance_status, name="maintenance_status"),
    path("maintenance/", maintenance_page, name="maintenance_page"),
    path("api/setup/", setup.setup_status, name="setup_status"),
    path("api/setup/verify", setup.setup_verify, name="setup_verify"),
    path("api/setup/complete", setup.setup_complete, name="setup_complete"),
    path("api/setup/restore/verify", setup_restore.restore_verify, name="setup_restore_verify"),
    path("api/setup/restore/backups", setup_restore.restore_backups, name="setup_restore_backups"),
    path("api/setup/restore", setup_restore.restore_start, name="setup_restore"),
    path("api/setup/takeover", setup_restore.takeover, name="setup_takeover"),
    path("api/admin/audit/", audit_feed, name="audit_feed"),
    path("api/admin/system/", system_status, name="system_status"),
    path("api/admin/about/", onboarding.about_page, name="about_page"),
    path("api/admin/getting-started/", onboarding.getting_started, name="getting_started"),
    path("api/admin/system/maintenance/", run_maintenance, name="run_maintenance"),
    path("api/admin/backups/", backups_api.backups, name="backups"),
    path("api/admin/backups/schedule/", backups_api.schedule),
    path("api/admin/faces/", faces_api.faces_settings, name="faces_settings"),
    path("api/admin/faces/download/", faces_api.download, name="faces_download"),
    path("api/admin/faces/reprocess/", faces_api.reprocess, name="faces_reprocess"),
    path("api/faces/status/", people_api.status, name="faces_status"),
    path("api/faces/people/", people_api.people, name="faces_people"),
    path("api/faces/people/<int:person_id>/", people_api.person, name="faces_person"),
    path("api/faces/people/<int:person_id>/merge/", people_api.merge, name="faces_person_merge"),
    path("api/faces/people/<int:person_id>/photos/", people_api.person_photos, name="faces_person_photos"),
    path("api/faces/people/<int:person_id>/faces/", people_api.person_faces, name="faces_person_faces"),
    path("api/faces/people/<int:person_id>/similar/", people_api.similar, name="faces_person_similar"),
    path("api/faces/jobs/<int:job_id>/", people_api.job, name="faces_job"),
    path("api/faces/unnamed/", people_api.unnamed, name="faces_unnamed"),
    path("api/faces/together/", people_api.together, name="faces_together"),
    path("api/faces/faces/", people_api.face_action, name="faces_action"),
    path("api/faces/faces/<int:face_id>/crop/", people_api.face_crop, name="faces_crop"),
    path("api/admin/messaging/", messaging_api.messaging, name="messaging"),
    path("api/admin/messaging/token/", messaging_api.token, name="messaging_token"),
    path("api/admin/messaging/link/", messaging_api.link, name="messaging_link"),
    path("api/admin/messaging/link/<int:code_id>/", messaging_api.link_status, name="messaging_link_status"),
    path("api/admin/messaging/events/", messaging_api.events, name="messaging_events"),
    path("api/admin/messaging/test/", messaging_api.test, name="messaging_test"),
    path("api/admin/messaging/uploads/", messaging_api.uploads_settings, name="messaging_uploads"),
    path("api/admin/backups/failures/<int:job_id>/", backups_api.failure, name="backup_failure"),
    path("api/admin/backups/<str:name>/restore", backups_api.restore, name="backup_restore"),
    path("api/admin/site/", backups_api.site, name="site_admin"),
    path("api/admin/site/reset", backups_api.reset, name="site_reset"),
    path("api/admin/backups/<str:name>/", backups_api.backup, name="backup"),
    path("api/public/articles/<uuid:document_id>/comments/", comments_api.comments, name="comments"),
    path("api/public/articles/<uuid:document_id>/comments/token/", comments_api.token, name="comments_token"),
    path("api/public/comments/<uuid:comment_id>/", comments_api.own_comment, name="own_comment"),
    path("api/admin/comments/", comments_admin.comment_list, name="comments_admin"),
    path("api/admin/comments/summary/", comments_admin.summary, name="comments_summary"),
    path("api/admin/comments/actions/", comments_admin.actions, name="comments_actions"),
    path("api/admin/comments/undo/", comments_admin.undo, name="comments_undo"),
    path("api/admin/comments/settings/", comments_admin.site_settings, name="comments_settings"),
    path("api/admin/comments/<uuid:comment_id>/reply/", comments_admin.reply, name="comments_reply"),
    path("api/documents/<uuid:document_id>/comments-enabled/", comments_admin.document_switch, name="comments_enabled"),
    path("articles/", public_site_page),
    path("articles/<uuid:document_id>/", public_article_page),
    # AI tools signing in for link books. The two documents are where the tools look for them.
    path(".well-known/oauth-protected-resource/api/connect/mcp", oauth.protected_resource, name="connect_resource"),
    path(".well-known/oauth-authorization-server", oauth.server_metadata, name="connect_server"),
    path("identity/", include("linkbooks.oauth_urls")),
    path("", include("users.urls")),
    path("api/", include("documents.urls")),
    path("api/", include("mistakes.urls")),
    path("api/", include("linkbooks.urls")),
    path("api/", include("clipper.urls")),
    path("preview/<slug:token>/", html_preview, name="html-preview"),
]
