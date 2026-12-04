from django.urls import path
from django.views.generic import RedirectView

from . import card_views
from .landing import landing

urlpatterns = [
    path("", landing, name="app-landing"),
    path("cards/", card_views.board, name="cards"),
    path("cards/archive/", card_views.board, {"archived": True}, name="cards-archive"),
    path("cards/new/", card_views.card_create, name="card-new"),
    path("cards/<int:pk>/", card_views.card_detail, name="card-detail"),
    path("cards/<int:pk>/edit/", card_views.card_edit, name="card-edit"),
    path("cards/<int:pk>/tasks/new/", card_views.card_task_create, name="card-task-new"),
    path("templates/", card_views.templates, name="templates"),
    path("templates/new/", card_views.template_new, name="template-new"),
    path("templates/<int:pk>/", card_views.templates, name="template-detail"),
    path("templates/<int:pk>/edit/", RedirectView.as_view(pattern_name="template-detail"), name="template-edit"),
    path("templates/<int:pk>/delete/", card_views.template_delete, name="template-delete"),
]
