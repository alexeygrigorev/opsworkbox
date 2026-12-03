from django.urls import path

from . import device_auth

urlpatterns = [
    path("device/", device_auth.device_login, name="device-login"),
    path("device/sessions/", device_auth.device_sessions, name="device-sessions"),
    path("device/switch/", device_auth.device_switch_account, name="device-switch-account"),
    path("api/v1/device/start/", device_auth.device_start, name="device-start"),
    path("api/v1/device/poll/", device_auth.device_poll, name="device-poll"),
    path("api/v1/device/revoke/", device_auth.device_revoke, name="device-revoke"),
]
