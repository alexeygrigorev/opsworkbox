import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .company import create_company
from .models import SOP
from .sop_tree import SOPTreeError, delete_sop, resolve_sop, save_sop, sop_payload


class SOPTreeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("author")
        cls.other = get_user_model().objects.create_user("outsider")

    def page(self, title, parent=None):
        return save_sop(self.user, None, {"title": title, "body": "Instructions.", "parent": parent})

    def test_three_levels_pretty_paths_and_stable_slugs(self):
        top = self.page("Content Operations")
        second = self.page("Weekly Review", top.slug)
        leaf = self.page("Check Links", "content-operations/weekly-review")
        self.assertEqual(
            sop_payload(leaf)["path"], "/sops/content-operations/weekly-review/check-links/"
        )
        with self.assertRaisesRegex(SOPTreeError, "three levels"):
            self.page("Fourth level", leaf.slug)
        with self.assertRaisesRegex(SOPTreeError, "under itself"):
            save_sop(self.user, None, {"parent": leaf.slug}, sop=top)
        with self.assertRaisesRegex(SOPTreeError, "Move the sub-pages"):
            delete_sop(self.user, None, second)

        save_sop(self.user, None, {"parent": None, "title": "Weekly publishing"}, sop=second)
        moved = resolve_sop(self.user, None, leaf.slug)
        self.assertEqual(sop_payload(moved)["path"], "/sops/weekly-review/check-links/")
        with self.assertRaises(SOPTreeError):
            resolve_sop(self.user, None, "/sops/content-operations/weekly-review/check-links/", strict_path=True)
        self.assertEqual(self.page("Weekly Review").slug, "weekly-review-2")
        self.assertEqual(self.page("New").slug, "new-2")

    def test_browser_opens_path_and_only_current_workspace_can_move_it(self):
        top = self.page("Top level")
        child = self.page("Child page")
        self.client.force_login(self.user)
        self.assertContains(self.client.get(reverse("sops")), "sop-documents")
        response = self.client.post(
            reverse("sop-move"),
            json.dumps({"path": sop_payload(child)["path"], "new_parent": top.slug}),
            content_type="application/json",
            headers={"X-OpsWorkbox-Company": "personal"},
        )
        self.assertEqual(response.status_code, 200)
        page_path = response.json()["page"]["path"]
        self.assertContains(self.client.get(page_path), "Top level")
        self.assertEqual(self.client.get(f"/sops/{child.pk}/").status_code, 404)

        self.client.force_login(self.other)
        self.assertEqual(self.client.get(page_path).status_code, 404)
        company = create_company(self.user, "Shared space").company
        self.client.force_login(self.user)
        self.client.post(reverse("company-switch"), {"company": company.pk})
        self.assertEqual(self.client.get(page_path).status_code, 404)
        response = self.client.post(
            reverse("sop-move"),
            json.dumps({"path": page_path, "new_parent": None}),
            content_type="application/json",
            headers={"X-OpsWorkbox-Company": "personal"},
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(SOP.objects.get(slug=child.slug).parent_id, top.pk)
