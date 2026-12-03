import json
import secrets
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .company_models import Company, Membership
from .device_auth import secret_digest
from .models import APIToken, SOP, Schedule, Task, TaskTemplate


class ResourceAPITests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.student = get_user_model().objects.create_user("student")
        cls.other = get_user_model().objects.create_user("other")

    def setUp(self):
        self.token = self.issue_token(self.student)

    @staticmethod
    def issue_token(user):
        token = secrets.token_urlsafe(32)
        APIToken.objects.create(
            user=user,
            digest=secret_digest("api-token", token),
            expires_at=timezone.now() + timedelta(days=1),
        )
        return token

    def request(self, method, resource, pk=None, *, company=None, **data):
        if pk is None:
            url = reverse(f"api-{resource}-list")
        else:
            url = reverse(f"api-{resource}-detail", kwargs={"pk": pk})
        headers = {"Authorization": f"Bearer {self.token}"}
        if company is not None:
            headers["X-OpsWorkbox-Company"] = str(company)
        return self.client.generic(
            method,
            url,
            data=json.dumps(data),
            content_type="application/json",
            headers=headers,
        )

    def create(self, resource, **data):
        response = self.request("POST", resource, **data)
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()

    def test_sop_template_task_crud(self):
        sop = self.create("sops", title="Ship an issue", body="Review the draft.")
        template = self.create("templates", title="Check links", sop=sop["id"], instructions="Use the preview.")
        task = self.create("tasks", template=template["id"], due_on="2027-01-02")
        self.assertEqual(task["title"], "Check links")
        self.assertEqual(task["instructions"], "Use the preview.")
        self.assertEqual(task["due_on"], "2027-01-02")
        self.assertFalse(task["completed"])
        self.assertEqual(task["template"], template["id"])

        self.assertEqual(
            self.request("GET", "sops", sop["id"]).json(),
            sop,
        )
        self.assertEqual(
            self.request("GET", "templates").json()["results"],
            [template],
        )
        response = self.request("PATCH", "tasks", task["id"], completed=True, due_on=None)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json(), {**task, "due_on": None, "completed": True})

        response = self.request("PATCH", "tasks", task["id"], completed=False)
        self.assertFalse(response.json()["completed"])

        self.assertEqual(self.request("DELETE", "sops", sop["id"]).status_code, 204)
        self.assertIsNone(self.request("GET", "templates", template["id"]).json()["sop"])
        self.assertEqual(self.request("DELETE", "templates", template["id"]).status_code, 204)
        self.assertIsNone(self.request("GET", "tasks", task["id"]).json()["template"])
        self.assertEqual(self.request("DELETE", "tasks", task["id"]).status_code, 204)
        self.assertEqual(self.request("GET", "tasks", task["id"]).status_code, 404)

    def test_schedule_with_template_creates_one_occurrence(self):
        today = timezone.localdate()
        template = self.create("templates", title="Check inbox", instructions="File receipts.")
        schedule = self.create("schedules", template=template["id"], frequency="weekly", starts_on=today.isoformat())
        self.assertEqual(schedule["next_due"], today.isoformat())
        self.assertTrue(schedule["active"])

        response = self.request("GET", "tasks")
        task, = response.json()["results"]
        self.assertEqual(task["title"], template["title"])
        self.assertEqual(task["instructions"], template["instructions"])
        self.assertEqual(task["scheduled_for"], today.isoformat())
        self.assertEqual(task["schedule"], schedule["id"])
        self.assertEqual(self.request("GET", "tasks").json()["results"], [task])

        response = self.request("PATCH", "schedules", schedule["id"], active=False)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(response.json()["active"])
        self.assertEqual(response.json()["next_due"], (today + timedelta(days=7)).isoformat())

        self.assertEqual(self.request("DELETE", "schedules", schedule["id"]).status_code, 204)
        self.assertIsNone(self.request("GET", "tasks", task["id"]).json()["schedule"])

    def test_account_scope_covers_records_links_and_generation(self):
        sop = SOP.objects.create(owner=self.other, title="Private SOP", body="Private details.")
        template = TaskTemplate.objects.create(owner=self.other, title="Private template", sop=sop)
        task = Task.objects.create(owner=self.other, title="Private task", template=template)
        today = timezone.localdate()
        schedule = Schedule.objects.create(
            owner=self.other, title="Private schedule", frequency="weekly", starts_on=today, next_due=today,
        )
        for resource, record in (("sops", sop), ("templates", template), ("tasks", task), ("schedules", schedule)):
            with self.subTest(resource=resource):
                self.assertEqual(self.request("GET", resource).json()["results"], [])
                self.assertEqual(self.request("GET", resource, record.id).status_code, 404)
                self.assertEqual(self.request("PATCH", resource, record.id, title="changed").status_code, 404)
                self.assertEqual(self.request("DELETE", resource, record.id).status_code, 404)

        self.assertEqual(self.request("POST", "templates", title="New template", sop=sop.id).status_code, 400)
        self.assertEqual(self.request("POST", "tasks", template=template.id).status_code, 400)
        self.assertEqual(self.request("POST", "schedules", frequency="weekly", template=template.id).status_code, 400)
        schedule.refresh_from_db()
        self.assertEqual(schedule.next_due, today)
        self.assertFalse(Task.objects.filter(schedule=schedule).exists())

    def test_validation_preserves_existing_data_and_requires_bearer_auth(self):
        task = self.create("tasks", title="Ad hoc")
        for field, value in (("completed", "false"), ("title", False), ("due_on", "20270102"), ("template", 1)):
            with self.subTest(field=field):
                response = self.request("PATCH", "tasks", task["id"], **{field: value})
                self.assertEqual(response.status_code, 400)
                self.assertIn(field, response.json()["fields"])
        self.assertEqual(self.request("GET", "tasks", task["id"]).json(), task)

        invalid_json = self.client.post(
            reverse("api-tasks-list"), "[]", content_type="application/json",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(invalid_json.status_code, 400)
        self.assertEqual(invalid_json.json(), {"error": "invalid_json"})

        self.client.force_login(self.student)
        response = self.client.get(reverse("api-tasks-list"))
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response["WWW-Authenticate"], "Bearer")
        self.assertIn("no-store", response["Cache-Control"])

    def test_company_members_share_records_without_exposing_personal_work(self):
        company = Company.objects.create(name="Shared ops")
        Membership.objects.create(company=company, user=self.student, role="admin")
        Membership.objects.create(company=company, user=self.other)

        private_sop = SOP.objects.create(owner=self.student, title="Personal", body="Keep private.")
        response = self.request(
            "POST", "templates", company=company.id, title="Rejected", sop=private_sop.id,
        )
        self.assertEqual(response.status_code, 400, response.content)
        response = self.request("POST", "sops", company=company.id, title="Shared SOP", body="Shared steps.")
        self.assertEqual(response.status_code, 201, response.content)
        sop_id = response.json()["id"]
        self.assertEqual(self.request("GET", "sops", sop_id).status_code, 404)

        self.token = self.issue_token(self.other)
        response = self.request("PATCH", "sops", sop_id, company=company.id, title="Updated shared SOP")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["title"], "Updated shared SOP")
        response = self.request(
            "POST", "templates", company=company.id, title="Repeat shared work", sop=sop_id,
        )
        self.assertEqual(response.status_code, 201, response.content)
        template_id = response.json()["id"]
        response = self.request(
            "POST", "schedules", company=company.id, template=template_id, frequency="daily",
        )
        self.assertEqual(response.status_code, 201, response.content)

        self.token = self.issue_token(self.student)
        response = self.request("GET", "tasks", company=company.id)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual([task["title"] for task in response.json()["results"]], ["Repeat shared work"])
        self.assertEqual(self.request("GET", "tasks").json()["results"], [])

        outsider = get_user_model().objects.create_user("outsider")
        self.token = self.issue_token(outsider)
        response = self.request("GET", "sops", company=company.id)
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.request("DELETE", "sops", sop_id, company=company.id).status_code, 404)
