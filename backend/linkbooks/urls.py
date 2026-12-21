from django.urls import path

from . import api, mcp

urlpatterns = [
    path("linkbooks/", api.overview),
    path("linkbooks/search/", api.search),
    path("linkbooks/shelf/", api.shelf),
    path("linkbooks/<uuid:document_id>/", api.book),
    path("linkbooks/<uuid:document_id>/items/", api.new_item),
    path("linkbooks/<uuid:document_id>/check/", api.check),
    path("linkbooks/<uuid:document_id>/import/", api.import_items),
    path("linkbooks/<uuid:document_id>/groups/", api.groups),
    path("linkbooks/items/change/", api.change_many),
    path("linkbooks/items/remove/", api.remove_many),
    path("linkbooks/items/restore/", api.restore_many),
    path("linkbooks/items/<uuid:item_id>/", api.item_detail),
    path("linkbooks/items/<uuid:item_id>/restore/", api.item_restore),
    path("linkbooks/connections/", api.connection_list),
    path("linkbooks/connections/<uuid:connection_id>/", api.connection_detail),
    path("linkbooks/connections/<uuid:connection_id>/stop/", api.connection_stop),
    path("connect/mcp", mcp.endpoint, name="connect_mcp"),
    path("admin/linkbooks/", api.site_settings),
]
