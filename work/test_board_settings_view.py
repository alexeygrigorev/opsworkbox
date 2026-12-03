from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .company import create_company
from .company_models import Membership


class BoardSettingsViewTests(TestCase):
    def setUp(self):
        accounts = get_user_model().objects
        self.admin = accounts.create_user("board-admin")
        self.member = accounts.create_user("board-member")
        self.company = create_company(self.admin, "One company").company
        Membership.objects.create(company=self.company, user=self.member)
        self.client.force_login(self.admin)

    def form(self, workspace):
        return {"workspace": workspace, "first": "Queued", "second": "Working", "third": "Ready"}

    def choose_company(self, user):
        self.client.force_login(user)
        self.client.post(reverse("company-switch"), {"company": self.company.pk})

    def test_company_labels_appear_on_board_and_do_not_rename_personal_columns(self):
        settings = reverse("board-settings")
        cards = reverse("cards")
        self.choose_company(self.admin)
        self.assertContains(self.client.get(settings), 'value="To do"')
        self.assertRedirects(self.client.post(settings, self.form(self.company.pk)), settings)
        self.assertContains(self.client.get(cards), '"preparation": "Queued"')
        self.client.post(reverse("company-switch"), {"company": ""})
        self.assertContains(self.client.get(cards), '"preparation": "To do"')

        self.choose_company(self.member)
        self.assertContains(self.client.get(settings), "A workspace admin can rename")
        self.assertEqual(self.client.post(settings, {**self.form(self.company.pk), "third": "Closed"}).status_code, 403)

    def test_stale_workspace_post_cannot_change_active_labels(self):
        self.choose_company(self.admin)
        response = self.client.post(reverse("board-settings"), self.form("personal"))
        self.assertContains(response, "The active workspace changed", status_code=409)
        self.assertContains(self.client.get(reverse("cards")), '"preparation": "To do"')
