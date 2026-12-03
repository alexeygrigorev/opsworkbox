import json
import logging
import os
from http.client import HTTPException
from queue import Full, Queue
from threading import Lock, Thread
from time import monotonic
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from uuid import UUID

from allauth.account.signals import user_signed_up
from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver

COLLECTION_OPERATIONS = {"GET": "list", "HEAD": "list", "POST": "create"}
DETAIL_OPERATIONS = {"GET": "read", "HEAD": "read", "PATCH": "update", "PUT": "update", "DELETE": "delete"}
RESOURCE_ROUTES = {
    f"api-{resource}-{kind}": (resource, operations)
    for resource in ("sops", "templates", "tasks", "schedules", "cards")
    for kind, operations in (("list", COLLECTION_OPERATIONS), ("detail", DETAIL_OPERATIONS))
}
RESOURCE_ROUTES.update({
    "device-revoke": ("device", {"POST": "revoke"}),
    "api-card-tasks": ("tasks", COLLECTION_OPERATIONS),
    "api-card-settings": ("board_settings", DETAIL_OPERATIONS),
    "api-card-park": ("cards", {"POST": "park"}),
    "api-card-resume": ("cards", {"POST": "resume"}),
    "api-card-template-update": ("cards", {"GET": "preview-template-update", "POST": "apply-template-update"}),
    "api-card-batch-preview": ("cards", {"POST": "preview-template-updates"}),
    "api-card-batch-apply": ("cards", {"POST": "apply-template-updates"}),
    "api-card-redate-tasks": ("cards", {"GET": "preview-redate", "POST": "redate"}),
    "api-task-attachments": ("attachments", COLLECTION_OPERATIONS),
    "api-task-attachment": ("attachments", DETAIL_OPERATIONS),
})

COMPANY_ROUTES = {
    "api/v1/companies/": ("companies", COLLECTION_OPERATIONS),
    "api/v1/companies/<int:pk>/invitations/": ("invitations", {"POST": "invite"}),
    "api/v1/companies/<int:pk>/members/": ("members", {"GET": "list", "HEAD": "list"}),
    "api/v1/invitations/accept/": ("invitations", {"POST": "accept"}),
}


logger = logging.getLogger(__name__)
# The collector requires a browser-shaped user agent. It is the same for every event.
COLLECTOR_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class UmamiSender:
    def __init__(self):
        self.queue = Queue(maxsize=128)
        self.worker = None
        self.lock = Lock()
        self.paused_until = 0

    def submit(self, endpoint, data):
        if monotonic() < self.paused_until:
            return

        # Start inside the serving process, including when Gunicorn preloads Django.
        if self.worker is None:
            with self.lock:
                if self.worker is None:
                    worker = Thread(target=self.deliver, name="opsworkbox-umami", daemon=True)
                    try:
                        worker.start()
                    except RuntimeError:
                        return
                    self.worker = worker
        try:
            self.queue.put_nowait((endpoint, data))
        except Full:
            pass

    def deliver(self):
        while True:
            endpoint, data = self.queue.get()
            try:
                if monotonic() < self.paused_until:
                    continue
                request = Request(
                    endpoint,
                    data=json.dumps(data, separators=(",", ":")).encode(),
                    headers={"Content-Type": "application/json", "User-Agent": COLLECTOR_USER_AGENT},
                )
                with urlopen(request, timeout=2):
                    pass
            except (OSError, HTTPException, ValueError):
                self.paused_until = monotonic() + 60
                logger.warning("Pausing analytics delivery after an Umami connection error")
            finally:
                self.queue.task_done()


sender = UmamiSender()


def record(event, client, resource, operation, status):
    url = os.environ.get("UMAMI_URL", "").rstrip("/")
    try:
        website = str(UUID(os.environ.get("UMAMI_WEBSITE_ID", "")))
        parsed_url = urlsplit(url)
        if parsed_url.scheme not in ("http", "https") or not parsed_url.hostname or parsed_url.username is not None:
            return
        if parsed_url.query or parsed_url.fragment:
            return
    except ValueError:
        return

    sender.submit(
        url + "/api/send",
        {
            "type": "event",
            "payload": {
                "website": website,
                "hostname": "opsworkbox.com",
                "url": "/",
                "title": "OpsWorkbox",
                "name": event,
                "data": {"client": client, "resource": resource, "operation": operation, "status": status},
            },
        },
    )


@receiver(user_signed_up, dispatch_uid="opsworkbox.analytics.signup")
def on_signup(sender, request, **kwargs):
    if request is not None and request.resolver_match is not None:
        record("signup", "web", "accounts", "signup", "success")


@receiver(user_logged_in, dispatch_uid="opsworkbox.analytics.login")
def on_login(sender, request, **kwargs):
    if request is not None and request.resolver_match is not None:
        record("login", "web", "accounts", "login", "success")


class AnalyticsMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        match = request.resolver_match
        if match is None:
            return response

        client = request.headers.get("X-OpsWorkbox-Client")
        if client not in ("cli", "mcp"):
            client = "api"

        if match.url_name == "device-poll":
            if request.method == "POST" and response.status_code == 200:
                record("device_login", client, "device", "login", "success")
            return response

        action = RESOURCE_ROUTES.get(match.url_name) or COMPANY_ROUTES.get(match.route)
        if action is None and (match.url_name or "").startswith("api-task-"):
            action = ("tasks", {"POST": "transition"})
        if action is not None:
            resource, operations = action
            operation = operations.get(request.method, "other")
            status = f"{response.status_code // 100}xx"
            record("api_request", client, resource, operation, status)
        return response
