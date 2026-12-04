from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse


class AppLandingTests(TestCase):
    def test_signed_out_page_links_to_real_account_routes(self):
        response = self.client.get(reverse("app-landing"))
        self.assertTemplateUsed(response, "work/landing.html")
        self.assertContains(response, f'href="{reverse("account_signup")}"')
        self.assertContains(response, f'href="{reverse("account_login")}"')
        self.assertContains(response, "cards-desktop.webp")
        self.assertIn("no-store", response.headers["Cache-Control"])

    def test_signed_in_page_still_redirects_to_cards(self):
        self.client.force_login(get_user_model().objects.create_user(username="landing-test"))
        response = self.client.get(reverse("app-landing"))
        self.assertRedirects(response, reverse("cards"), fetch_redirect_response=False)
        self.assertIn("no-store", response.headers["Cache-Control"])

    def test_cards_still_requires_sign_in(self):
        response = self.client.get(reverse("cards"))
        self.assertRedirects(
            response, f'{reverse("account_login")}?next={reverse("cards")}', fetch_redirect_response=False
        )
