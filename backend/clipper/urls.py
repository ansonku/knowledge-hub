from django.urls import path

from . import api

urlpatterns = [
    path("clipper/options/", api.options),
    path("clipper/check/", api.check),
    path("clipper/drafts/", api.new_draft),
    path("clipper/drafts/<uuid:draft_id>/", api.draft),
    path("clipper/drafts/<uuid:draft_id>/images/", api.draft_image),
    path("clipper/drafts/<uuid:draft_id>/finish/", api.finish),
    path("clipper/connections/", api.connection_list),
    path("clipper/connections/<uuid:connection_id>/", api.connection_detail),
    path("clipper/connections/<uuid:connection_id>/stop/", api.connection_stop),
    path("admin/clipper/", api.site_settings),
]
