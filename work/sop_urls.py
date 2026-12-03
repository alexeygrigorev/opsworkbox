from django.urls import path

from . import sop_views

urlpatterns = [
    path("sops/", sop_views.catalog, name="sops"),
    path("sops/new/", sop_views.edit, name="sop-new"),
    path("sops/<path:sop_path>/edit/", sop_views.edit, name="sop-edit"),
    path("sops/<path:sop_path>/delete/", sop_views.delete, name="sop-delete"),
    path("sops/<path:sop_path>/", sop_views.detail, name="sop-detail"),
    path("ui/sops/move/", sop_views.move, name="sop-move"),
]
