from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .company_models import Invitation, Membership
from .models import SOP
from .relay_email import RelayEmailError


class CompanyWorkspaceTests(TestCase):
    def setUp(self):
        users = get_user_model().objects
        self.admin = users.create_user("test-admin", is_staff=True)
        self.teammate = users.create_user("teammate")
        self.outsider = users.create_user("outsider")
        self.client.force_login(self.admin)
        self.client.post(reverse("companies"), {"name": "Juniper Studio"})
        self.company = Membership.objects.get(user=self.admin).company

    def invitation_path(self, response):
        from urllib.parse import urlsplit
        return urlsplit(response.context["invite_url"]).path

    def test_company_invitation_shares_company_work_only(self):
        self.client.post(reverse("sop-new"), {"title": "Shared SOP", "body": "Shared instructions."})
        personal = SOP.objects.create(owner=self.admin, title="Personal SOP", slug="personal-sop", body="Private.")
        response = self.client.post(reverse("company-detail", args=[self.company.pk]))
        path = self.invitation_path(response)
        self.client.force_login(self.teammate)
        self.assertContains(self.client.get(path), "Join Juniper Studio")
        self.assertRedirects(self.client.post(path), reverse("company-detail", args=[self.company.pk]))
        self.assertContains(self.client.get(reverse("sops")), "Shared SOP")
        self.assertEqual(self.client.get(reverse("sop-detail", args=[personal.slug])).status_code, 404)
        self.assertEqual(self.client.post(reverse("company-detail", args=[self.company.pk])).status_code, 404)
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.post(path).status_code, 404)
        self.assertFalse(Membership.objects.filter(user=self.outsider).exists())

    @patch("work.company_views.send_invitation", side_effect=RelayEmailError("Temporarily unavailable."))
    def test_failed_email_still_displays_a_valid_invitation(self, send):
        response = self.client.post(reverse("company-detail", args=[self.company.pk]), {"email": "team@example.com"})
        self.assertContains(response, "Temporarily unavailable.")
        path = self.invitation_path(response)
        invitation = Invitation.objects.get()
        send.assert_called_once_with(
            "team@example.com", self.company.name, f"http://testserver{path}", invitation_id=invitation.token_hash
        )
        self.assertNotEqual(path.rstrip("/").rsplit("/", 1)[-1], invitation.token_hash)
        self.client.force_login(self.teammate)
        self.assertContains(self.client.get(path), "Join Juniper Studio")

    def test_public_workspace_routes_require_login_and_login_uses_dakit(self):
        self.client.logout()
        response = self.client.get(reverse("tasks"), follow=True)
        self.assertContains(response, "work/dakit/dakit.css")
        self.assertContains(response, 'class="dk-auth-page"')
        self.assertContains(response, '<label class="dk-label" for="id_login">Username</label>', html=True)
        self.assertContains(response, 'autocomplete="current-password" class="dk-input"')
        self.assertEqual(self.client.get(reverse("companies")).status_code, 302)
