from django.urls import path

from . import card_api
from .api import RESOURCES, records

urlpatterns = [
    path("cards/template-updates/preview/", card_api.batch_card_template_update, name="api-card-batch-preview"),
    path("cards/template-updates/apply/", card_api.batch_card_template_update, {"apply": True}, name="api-card-batch-apply"),
    path("tasks/<int:pk>/attachments/", card_api.task_attachments, name="api-task-attachments"),
    path("tasks/<int:pk>/attachments/<int:attachment_id>/", card_api.task_attachment_record, name="api-task-attachment"),
    path("cards/", card_api.cards, name="api-cards-list"),
    path("cards/settings/", card_api.board_settings, name="api-card-settings"),
    path("cards/<int:pk>/", card_api.card_record, name="api-cards-detail"),
    path("cards/<int:pk>/tasks/", card_api.card_tasks, name="api-card-tasks"),
    path("cards/<int:pk>/template-update/", card_api.card_template_update, name="api-card-template-update"),
    path("cards/<int:pk>/redate-tasks/", card_api.card_redate_tasks, name="api-card-redate-tasks"),
    path("sops/<path:slug>/", records, {"resource_name": "sops"}, name="api-sops-detail"),
]

for action in ("park", "resume"):
    urlpatterns.append(path(
        f"cards/<int:pk>/{action}/", card_api.card_transition, {"action": action}, name=f"api-card-{action}"
    ))
for action in card_api.TASK_ACTIONS:
    urlpatterns.append(path(
        f"tasks/<int:pk>/{action}/", card_api.card_task_transition, {"action": action}, name=f"api-task-{action}"
    ))
for resource in RESOURCES:
    urlpatterns.append(path(f"{resource}/", records, {"resource_name": resource}, name=f"api-{resource}-list"))
    if resource != "sops":
        urlpatterns.append(path(
            f"{resource}/<int:pk>/", records, {"resource_name": resource}, name=f"api-{resource}-detail"
        ))
