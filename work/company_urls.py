from django.urls import path

from . import company_views as views
from .board_config_views import board_settings

urlpatterns = [
    path("companies/", views.companies, name="companies"),
    path("workspaces/settings/", board_settings, name="board-settings"),
    path("companies/select/", views.switch_company, name="company-switch"),
    path("companies/<int:pk>/", views.company_detail, name="company-detail"),
    path("invitations/<str:code>/", views.invitation_page, name="company-invite-accept"),
    path("api/v1/companies/", views.api_companies),
    path("api/v1/companies/<int:pk>/invitations/", views.api_invite),
    path("api/v1/companies/<int:pk>/members/", views.api_members),
    path("api/v1/invitations/accept/", views.api_accept),
]
