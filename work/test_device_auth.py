from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .device_auth import secret_digest
from .models import APIToken, DeviceAuthorization


class DeviceAuthorizationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.student = get_user_model().objects.create_user("student", email="student@example.com")
        cls.other = get_user_model().objects.create_user("other", email="other@example.com")

    def start(self, **headers):
        response = self.client.post(
            reverse("device-start"), {"device_name": "Teaching laptop"}, content_type="application/json", **headers,
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response.headers["Cache-Control"])
        return response.json()

    def poll(self, device_code):
        return self.client.post(reverse("device-poll"), {"device_code": device_code}, content_type="application/json")

    def ready_to_poll(self):
        DeviceAuthorization.objects.update(next_poll_at=timezone.now() - timedelta(seconds=1))

    def review(self, challenge, **headers):
        return self.client.post(
            reverse("device-login"), {"action": "review", "user_code": challenge["user_code"]}, **headers,
        )

    def decide(self, action, challenge, review, **headers):
        return self.client.post(
            reverse("device-login"),
            {
                "action": action,
                "user_code": challenge["user_code"],
                "review_token": review.context["review_token"],
            },
            **headers,
        )

    def test_device_sign_in_issues_one_token_and_api_can_revoke_it(self):
        challenge = self.start()
        self.assertEqual(challenge["expires_in"], 600)
        self.assertEqual(challenge["interval"], 5)
        self.assertEqual(urlsplit(challenge["verification_uri"]).path, "/device/")
        verification_link = urlsplit(challenge["verification_uri_complete"])
        self.assertEqual(parse_qs(verification_link.query), {"code": [challenge["user_code"]]})

        grant = DeviceAuthorization.objects.get()
        self.assertNotEqual(grant.device_digest, challenge["device_code"])
        self.assertNotEqual(grant.user_code_digest, challenge["user_code"])
        self.assertEqual(self.poll(challenge["device_code"]).json()["error"], "slow_down")
        self.ready_to_poll()
        self.assertEqual(self.poll(challenge["device_code"]).json()["error"], "authorization_pending")

        self.assertEqual(self.client.get(reverse("device-login")).status_code, 302)
        self.client.force_login(self.student)
        self.assertContains(self.client.get(verification_link.geturl()), challenge["user_code"])
        self.assertIsNone(DeviceAuthorization.objects.get().approved_by)
        review = self.review(challenge)
        self.assertContains(review, "Authorize this device?")
        self.assertContains(review, "Teaching laptop")
        self.assertContains(review, "student@example.com")
        self.assertContains(self.decide("approve", challenge, review), "Device authorized")
        self.ready_to_poll()
        result = self.poll(challenge["device_code"])
        self.assertEqual(result.status_code, 200)
        access_token = result.json()["access_token"]
        self.assertIn("no-store", result.headers["Cache-Control"])
        self.assertEqual(result.json()["token_type"], "Bearer")
        token = APIToken.objects.get()
        self.assertEqual(token.user, self.student)
        self.assertEqual(token.device_name, "Teaching laptop")
        self.assertEqual(token.digest, secret_digest("api-token", access_token))
        self.assertEqual(self.poll(challenge["device_code"]).json()["error"], "expired_token")
        self.assertEqual(APIToken.objects.count(), 1)

        headers = {"HTTP_AUTHORIZATION": f"Bearer {access_token}"}
        self.assertEqual(self.client.post(reverse("device-revoke"), **headers).status_code, 204)
        self.assertEqual(self.client.post(reverse("device-revoke"), **headers).status_code, 401)

    def test_device_can_be_denied_and_expired_codes_share_generic_browser_error(self):
        challenge = self.start()
        self.client.force_login(self.student)
        review = self.review(challenge)
        self.assertContains(self.decide("deny", challenge, review), "Request denied")
        self.assertEqual(self.poll(challenge["device_code"]).json()["error"], "access_denied")
        self.assertEqual(self.review(challenge).status_code, 404)
        self.assertFalse(APIToken.objects.exists())

        challenge = self.start()
        DeviceAuthorization.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.poll(challenge["device_code"]).json()["error"], "expired_token")
        self.assertContains(self.review(challenge), "Code not found", status_code=404)

    def test_approval_is_tied_to_reviewing_account_and_requires_network_acknowledgement(self):
        challenge = self.start(REMOTE_ADDR="192.0.2.1")
        self.client.force_login(self.student)
        review = self.review(challenge, REMOTE_ADDR="192.0.2.2")
        self.assertContains(review, "different network address")
        self.client.force_login(self.other)
        response = self.decide("approve", challenge, review, REMOTE_ADDR="192.0.2.2")
        self.assertContains(response, "Code not found", status_code=404)
        self.client.force_login(self.student)
        response = self.decide("approve", challenge, review, REMOTE_ADDR="192.0.2.2")
        self.assertContains(response, "Confirm that you started", status_code=400)
        self.assertIsNone(DeviceAuthorization.objects.get().approved_by)
        response = self.client.post(
            reverse("device-login"),
            {
                "action": "approve",
                "user_code": challenge["user_code"],
                "review_token": review.context["review_token"],
                "acknowledge": "yes",
            },
            REMOTE_ADDR="192.0.2.2",
        )
        self.assertContains(response, "Device authorized")

    def test_browser_approval_requires_csrf_and_sessions_are_scoped_to_owner(self):
        challenge = self.start()
        browser = Client(enforce_csrf_checks=True)
        browser.force_login(self.student)
        rejected = browser.post(reverse("device-login"), {"action": "review", "user_code": challenge["user_code"]})
        self.assertEqual(rejected.status_code, 403)

        my_token = APIToken.objects.create(
            user=self.student, digest="1" * 64, device_name="Student laptop",
            expires_at=timezone.now() + timedelta(days=1),
        )
        other_token = APIToken.objects.create(
            user=self.other, digest="2" * 64, device_name="Other device",
            expires_at=timezone.now() + timedelta(days=1),
        )
        self.client.force_login(self.student)
        response = self.client.get(reverse("device-sessions"))
        self.assertContains(response, "Student laptop")
        self.assertNotContains(response, "Other device")
        self.assertEqual(self.client.post(reverse("device-sessions"), {"token_id": other_token.pk}).status_code, 404)
        self.assertRedirects(
            self.client.post(reverse("device-sessions"), {"token_id": my_token.pk}), reverse("device-sessions"),
        )
        self.assertEqual(list(APIToken.objects.all()), [other_token])
