import logging

from django.apps import AppConfig


class WorkConfig(AppConfig):
    name = "work"

    def ready(self):
        from .private_logs import PrivateRequestFilter

        for logger in ("django.request", "django.server", "django.security.csrf"):
            logging.getLogger(logger).addFilter(PrivateRequestFilter())
        from . import analytics  # noqa: F401
