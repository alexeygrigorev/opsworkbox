from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/", include("allauth.urls")),
    path("", include("work.device_urls")),
    path("", include("work.company_urls")),
    path("api/v1/", include("work.api_urls")),
    path("", include("work.urls")),
]
