from django.urls import path

from . import card_api
from .api import browser_records

urlpatterns = [
    path("cards/template-updates/preview/", card_api.batch_card_template_update.browser),
    path("cards/template-updates/apply/", card_api.batch_card_template_update.browser, {"apply": True}),
    path("tasks/<int:pk>/attachments/", card_api.task_attachments.browser),
    path("tasks/<int:pk>/attachments/<int:attachment_id>/", card_api.task_attachment_record.browser),
    path("cards/", card_api.cards.browser),
    path("cards/<int:pk>/", card_api.card_record.browser),
    path("cards/<int:pk>/tasks/", card_api.card_tasks.browser),
    path("cards/<int:pk>/template-update/", card_api.card_template_update.browser),
    path("cards/<int:pk>/redate-tasks/", card_api.card_redate_tasks.browser),
]
for action in ("park", "resume"):
    urlpatterns.append(path(f"cards/<int:pk>/{action}/", card_api.card_transition.browser, {"action": action}))
for action in card_api.TASK_ACTIONS:
    urlpatterns.append(path(f"tasks/<int:pk>/{action}/", card_api.card_task_transition.browser, {"action": action}))
for resource in ("tasks", "templates"):
    urlpatterns.extend((
        path(f"{resource}/", browser_records, {"resource_name": resource}),
        path(f"{resource}/<int:pk>/", browser_records, {"resource_name": resource}),
    ))
