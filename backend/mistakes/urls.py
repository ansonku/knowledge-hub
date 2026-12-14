from django.urls import path

from . import api

urlpatterns = [
    path("mistakes/", api.overview),
    path("mistakes/find/", api.find),
    path("mistakes/books/", api.new_notebook),
    path("mistakes/books/<uuid:document_id>/", api.notebook),
    path("mistakes/books/<uuid:document_id>/items/", api.new_item),
    path("mistakes/books/<uuid:document_id>/order/", api.order),
    path("mistakes/items/<uuid:item_id>/", api.item_detail),
    path("mistakes/items/<uuid:item_id>/learned/", api.item_learned),
    path("mistakes/items/<uuid:item_id>/photo/", api.item_photo),
    path("mistakes/items/<uuid:item_id>/restore/", api.item_restore),
    path("admin/mistakes/", api.site_settings),
]
