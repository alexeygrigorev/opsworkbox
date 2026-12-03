import os
import secrets
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from .analytics import UmamiSender, record
from .device_auth import secret_digest
from .models import APIToken, DeviceAuthorization

UMAMI_URL = "https://umami.example.test"
WEBSITE_ID = "fb31d666-0d06-4ce8-84cf-cba1a034fb27"


@patch.dict(os.environ, {"UMAMI_URL": UMAMI_URL, "UMAMI_WEBSITE_ID": WEBSITE_ID})
class AnalyticsTests(TestCase):
    def setUp(self):
        self.submit = self.enterContext(patch("work.analytics.sender.submit"))

    def events(self):
        events = []
        for call in self.submit.call_args_list:
            endpoint, event = call.args
            self.assertEqual(endpoint, UMAMI_URL + "/api/send")
            self.assertEqual(event["type"], "event")
            payload = event["payload"]
            self.assertEqual(payload["website"], WEBSITE_ID)
            self.assertEqual(payload["hostname"], "opsworkbox.com")
            self.assertEqual(payload["url"], "/")
            self.assertEqual(set(payload), {"website", "hostname", "url", "title", "name", "data"})
            self.assertEqual(set(payload["data"]), {"client", "resource", "operation", "status"})
            data = payload["data"]
            events.append((payload["name"], data["client"], data["resource"], data["operation"], data["status"]))
        return events

    def test_browser_signup_and_login_are_counted(self):
        username = "private-user-name"
        password = "Purple-Harbor_78-Fiction"
        signup = self.client.post(
            reverse("account_signup"), {"username": username, "password1": password, "password2": password}
        )
        self.assertEqual(signup.status_code, 302)
        self.client.logout()
        logged_in = self.client.post(reverse("account_login"), {"login": username, "password": password})
        self.assertEqual(logged_in.status_code, 302)
        self.client.logout()
        self.client.post(reverse("account_login"), {"login": username, "password": "failed-sign-in"})

        self.assertEqual(
            self.events(),
            [
                ("signup", "web", "accounts", "signup", "success"),
                ("login", "web", "accounts", "login", "success"),
                ("login", "web", "accounts", "login", "success"),
            ],
        )
        self.assertNotIn(username, str(self.submit.call_args_list))
        self.assertNotIn(password, str(self.submit.call_args_list))

    def test_api_logs_fixed_resource_fields_for_cli_mcp_and_direct_clients(self):
        user = get_user_model().objects.create_user("from-test")
        token = secrets.token_urlsafe(32)
        APIToken.objects.create(
            user=user,
            digest=secret_digest("api-token", token),
            expires_at=timezone.now() + timedelta(days=1),
        )
        headers = {"Authorization": f"Bearer {token}", "X-OpsWorkbox-Client": "cli"}
        created = self.client.post(
            reverse("api-tasks-list"),
            {"title": "a private task title"},
            content_type="application/json",
            headers=headers,
            REMOTE_ADDR="172.24.9.9",
        )
        self.assertEqual(created.status_code, 201)
        detail = reverse("api-tasks-detail", args=[created.json()["id"]])
        self.client.get(detail + "?secret=excluded-query", headers={**headers, "X-OpsWorkbox-Client": "mcp"})
        self.client.get(reverse("api-tasks-list"), headers={"X-OpsWorkbox-Client": "not-a-known-client"})
        self.client.get("/invitations/not-a-real-private-token/")

        self.assertEqual(
            self.events(),
            [
                ("api_request", "cli", "tasks", "create", "2xx"),
                ("api_request", "mcp", "tasks", "read", "2xx"),
                ("api_request", "api", "tasks", "list", "4xx"),
            ],
        )
        for value in (token, "a private task title", "excluded-query", "172.24.9.9", "not-a-real-private-token"):
            self.assertNotIn(value, str(self.submit.call_args_list))

    def test_device_login_counts_successful_exchange_once(self):
        user = get_user_model().objects.create_user("another-test")
        headers = {"X-OpsWorkbox-Client": "cli"}
        now = timezone.now()
        started = self.client.post(reverse("device-start"), {}, content_type="application/json", headers=headers)
        self.assertEqual(started.status_code, 200)
        device_code = started.json()["device_code"]
        data = {"device_code": device_code}
        poll = reverse("device-poll")
        grant = DeviceAuthorization.objects.get(device_digest=secret_digest("device-code", device_code))
        DeviceAuthorization.objects.filter(pk=grant.pk).update(next_poll_at=now)
        pending = self.client.post(poll, data, content_type="application/json", headers=headers)
        self.assertEqual(pending.json()["error"], "authorization_pending")
        DeviceAuthorization.objects.filter(pk=grant.pk).update(next_poll_at=now, approved_by=user)
        authorized = self.client.post(poll, data, content_type="application/json", headers=headers)
        self.assertEqual(authorized.status_code, 200)
        self.client.post(poll, data, content_type="application/json", headers=headers)

        self.assertEqual(self.events(), [("device_login", "cli", "device", "login", "success")])
        self.assertNotIn(device_code, str(self.submit.call_args_list))
        self.assertNotIn(authorized.json()["access_token"], str(self.submit.call_args_list))


class UmamiSenderTests(SimpleTestCase):
    def test_missing_configuration_disables_delivery(self):
        with patch.dict(os.environ, {"UMAMI_URL": "", "UMAMI_WEBSITE_ID": ""}):
            with patch("work.analytics.sender.submit") as submit:
                record("login", "web", "accounts", "login", "success")
        submit.assert_not_called()

    def test_backlog_is_bounded_and_full_queue_drops_new_events(self):
        sender = UmamiSender()
        sender.worker = object()
        for index in range(sender.queue.maxsize + 1):
            sender.submit("https://umami.example.test/api/send", {"event": index})
        queued_events = [sender.queue.get_nowait()[1]["event"] for _ in range(sender.queue.qsize())]
        self.assertEqual(queued_events, list(range(sender.queue.maxsize)))
