from django.urls import path

from . import views
from .models import Schedule, Task, TaskTemplate

urlpatterns = [
    path("tasks/", views.tasks, name="tasks"),
    path("tasks/new/", views.task_form, name="task-new"),
    path("tasks/<int:pk>/edit/", views.task_form, name="task-edit"),
    path("tasks/<int:pk>/complete/", views.set_task_completion, name="task-complete"),
    path("tasks/<int:pk>/delete/", views.delete_record, {"model": Task, "back": "tasks"}, name="task-delete"),
    path("templates/<int:template_id>/task/", views.task_form, name="template-task"),
    path("templates/<int:template_id>/recurring/", views.schedule_form, name="template-schedule"),
    path("recurring/", views.schedules, name="schedules"),
    path("recurring/new/", views.schedule_form, name="schedule-new"),
    path("recurring/<int:pk>/edit/", views.schedule_form, name="schedule-edit"),
    path("recurring/<int:pk>/delete/", views.delete_record, {"model": Schedule, "back": "schedules"}, name="schedule-delete"),
]
