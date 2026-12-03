import io
import json
from unittest import mock
from urllib.error import HTTPError, URLError

from django.test import SimpleTestCase

from .relay_email import NoRedirect, RelayEmailError, send_invitation


class RelayEmailTests(SimpleTestCase):
    def setUp(self):
        env = mock.patch.dict(
            "os.environ",
            {"OPSWORKBOX_RELAY_API_KEY": "test-key", "OPSWORKBOX_RELAY_URL": "https://relay.example.test/"},
            clear=True,
        )
        env.start()
        self.addCleanup(env.stop)
        opener = mock.patch("work.relay_email.build_opener")
        self.addCleanup(opener.stop)
        self.build = opener.start()
        self.open = self.build.return_value.open

    def send(self):
        return send_invitation(
            "student@example.test",
            "Course Team",
            "https://workbox.example.test/invitations/ada-secret/",
            invitation_id=14,
        )

    def response(self, message):
        self.open.return_value = io.BytesIO(json.dumps({"message": message}).encode())

    def test_posts_template_context_and_uses_stable_idempotency_key(self):
        self.response({"id": 31, "status": "queued"})
        self.assertEqual(self.send(), "31")
        self.response({"id": 31, "status": "sent"})
        self.assertEqual(self.send(), "31")
        for call in self.open.call_args_list:
            request = call.args[0]
            self.assertEqual(request.method, "POST")
            self.assertEqual(request.full_url, "https://relay.example.test/api/transactional/send")
            self.assertEqual(request.get_header("Authorization"), "Bearer test-key")
            self.assertEqual(json.loads(request.data), {
                "email": "student@example.test",
                "from_email": "invites",
                "template_key": "opsworkbox-company-invitation",
                "idempotency_key": "opsworkbox-company-invitation-14",
                "context": {
                    "company_name": "Course Team",
                    "invite_url": "https://workbox.example.test/invitations/ada-secret/",
                },
            })
        self.assertIsInstance(self.build.call_args.args[0], NoRedirect)

    def test_company_name_is_safe_to_interpolate_in_the_message_subject(self):
        self.response({"id": 31, "status": "queued"})
        send_invitation("student@example.test", "Course\r\nTeam\u2028One", "https://workbox.example.test/", invitation_id=14)
        payload = json.loads(self.open.call_args.args[0].data)
        self.assertEqual(payload["context"]["company_name"], "Course Team One")

    def test_rejects_missing_key_and_insecure_url_before_network_call(self):
        with mock.patch.dict("os.environ", {"OPSWORKBOX_RELAY_API_KEY": ""}):
            with self.assertRaisesMessage(RelayEmailError, "not configured"):
                self.send()
        with mock.patch.dict("os.environ", {"OPSWORKBOX_RELAY_URL": "http://relay.example.test"}):
            with self.assertRaisesMessage(RelayEmailError, "HTTPS origin"):
                self.send()
        self.open.assert_not_called()

    def test_handles_rate_limit_and_network_problem_without_exposing_response_body(self):
        self.open.side_effect = HTTPError(
            "https://relay.example.test", 429, "busy", {}, io.BytesIO(b"private provider response"),
        )
        with self.assertRaises(RelayEmailError) as limited:
            self.send()
        self.assertTrue(limited.exception.retryable)
        self.assertNotIn("private", str(limited.exception))
        self.open.side_effect = URLError("private network error")
        with self.assertRaises(RelayEmailError) as network:
            self.send()
        self.assertTrue(network.exception.retryable)
        self.assertNotIn("private", str(network.exception))

    def test_handles_suppression_and_suppressed_idempotent_replays(self):
        self.open.side_effect = HTTPError("https://relay.example.test", 409, "suppressed", {}, io.BytesIO())
        with self.assertRaises(RelayEmailError) as initial:
            self.send()
        self.assertFalse(initial.exception.retryable)
        self.open.side_effect = None
        self.response({"id": 31, "status": "skipped"})
        with self.assertRaises(RelayEmailError) as replay:
            self.send()
        self.assertFalse(replay.exception.retryable)
