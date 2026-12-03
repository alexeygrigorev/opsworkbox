from django.urls import path

from .api import RESOURCES, records

urlpatterns = []
for resource in RESOURCES:
    urlpatterns += [
        path(f"{resource}/", records, {"resource_name": resource}, name=f"api-{resource}-list"),
        path(f"{resource}/<int:pk>/", records, {"resource_name": resource}, name=f"api-{resource}-detail"),
    ]
