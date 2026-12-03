import json
import secrets
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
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
            url = reverse(f"api-{resource}-detail", kwargs={("slug" if resource == "sops" else "pk"): pk})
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
        template = self.create("templates", title="Check links", sop=sop["slug"], instructions="Use the preview.")
        task = self.create("tasks", template=template["id"], due_on="2027-01-02")
        self.assertEqual(task["title"], "Check links")
        self.assertEqual(task["instructions"], "Use the preview.")
        self.assertEqual(task["due_on"], "2027-01-02")
        self.assertFalse(task["completed"])
        self.assertEqual(task["template"], template["id"])

        self.assertEqual(
            self.request("GET", "sops", sop["slug"]).json(),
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

        self.assertEqual(self.request("DELETE", "sops", sop["slug"]).status_code, 204)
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
        sop = SOP.objects.create(owner=self.other, title="Private SOP", slug="private-sop", body="Private details.")
        template = TaskTemplate.objects.create(owner=self.other, title="Private template", sop=sop)
        task = Task.objects.create(owner=self.other, title="Private task", template=template)
        today = timezone.localdate()
        schedule = Schedule.objects.create(
            owner=self.other, title="Private schedule", frequency="weekly", starts_on=today, next_due=today,
        )
        for resource, record in (("sops", sop), ("templates", template), ("tasks", task), ("schedules", schedule)):
            with self.subTest(resource=resource):
                self.assertEqual(self.request("GET", resource).json()["results"], [])
                key = record.slug if resource == "sops" else record.id
                self.assertEqual(self.request("GET", resource, key).status_code, 404)
                self.assertEqual(self.request("PATCH", resource, key, title="changed").status_code, 404)
                self.assertEqual(self.request("DELETE", resource, key).status_code, 404)

        self.assertEqual(self.request("POST", "templates", title="New template", sop=sop.slug).status_code, 400)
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

        private_sop = SOP.objects.create(owner=self.student, title="Personal", slug="personal", body="Keep private.")
        response = self.request(
            "POST", "templates", company=company.id, title="Rejected", sop=private_sop.slug,
        )
        self.assertEqual(response.status_code, 400, response.content)
        response = self.request("POST", "sops", company=company.id, title="Shared SOP", body="Shared steps.")
        self.assertEqual(response.status_code, 201, response.content)
        sop_slug = response.json()["slug"]
        self.assertEqual(self.request("GET", "sops", sop_slug).status_code, 404)

        self.token = self.issue_token(self.other)
        response = self.request("PATCH", "sops", sop_slug, company=company.id, title="Updated shared SOP")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["title"], "Updated shared SOP")
        response = self.request(
            "POST", "templates", company=company.id, title="Repeat shared work", sop=sop_slug,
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
        self.assertEqual(self.request("DELETE", "sops", sop_slug, company=company.id).status_code, 404)


    def card_template(self):
        return self.create(
            "templates", name="Run a review", type="review",
            taskDefinitions=[{
                "refId": "review", "description": "Review", "offsetDays": -1,
                "checklistItems": ["Check the report"], "requiresFile": True,
            }],
        )

    def action(self, name, pk=None, **data):
        url = reverse(name, kwargs={"pk": pk} if pk is not None else None)
        return self.client.post(url, data, content_type="application/json", headers={"Authorization": f"Bearer {self.token}"})

    def test_api_card_checklist_attachment_and_lifecycle(self):
        template = self.card_template()
        created = self.create("cards", templateId=template["id"], title="Friday review", anchorDate="2027-01-08")
        card, tasks = created["card"], created["tasks"]
        task, = tasks
        self.assertEqual(task["date"], "2027-01-07")
        self.assertEqual(task["templateTaskRef"], "review")
        self.assertEqual(self.request("GET", "cards").json()["results"][0]["openTaskCount"], 1)

        early = self.action("api-task-complete", task["id"], expectedVersion=task["version"])
        self.assertEqual(early.status_code, 400)
        checked = self.action("api-task-checklist-check", task["id"], expectedVersion=task["version"], itemId="1")
        self.assertEqual(checked.status_code, 200, checked.content)
        attachment_url = reverse("api-task-attachments", kwargs={"pk": task["id"]})
        uploaded = self.client.post(
            attachment_url,
            {
                "file": SimpleUploadedFile("review.txt", b"proof", content_type="text/plain"),
                "expectedVersion": str(checked.json()["version"]),
            },
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(uploaded.status_code, 201, uploaded.content)
        attachment = uploaded.json()
        self.assertEqual(attachment["size"], 5)
        download_url = reverse("api-task-attachment", kwargs={"pk": task["id"], "attachment_id": attachment["id"]})
        download = self.client.get(download_url, headers={"Authorization": f"Bearer {self.token}"})
        self.assertEqual(download.content, b"proof")
        self.assertEqual(download["Content-Type"], "application/octet-stream")

        latest = self.request("GET", "tasks", task["id"]).json()
        completed = self.action("api-task-complete", task["id"], expectedVersion=latest["version"])
        self.assertEqual(completed.status_code, 200, completed.content)
        archived = self.request("GET", "cards", card["id"]).json()["card"]
        self.assertEqual(archived["status"], "archived")
        self.assertEqual(self.request("DELETE", "cards", card["id"], expectedVersion=archived["version"]).status_code, 403)

    def test_batch_preview_and_apply_isolate_missing_cards(self):
        template = self.card_template()
        card_id = self.create("cards", templateId=template["id"], title="Friday review", anchorDate="2027-01-08")["card"]["id"]
        changed = self.request(
            "PUT", "templates", template["id"], expectedVersion=template["version"],
            definition={"name": "Run a reviewed release"},
        )
        self.assertEqual(changed.status_code, 200, changed.content)
        preview = self.action("api-card-batch-preview", cardIds=[str(card_id), "999"])
        self.assertEqual(preview.status_code, 207, preview.content)
        first, second = preview.json()["results"]
        self.assertEqual(first["status"], "ready")
        self.assertEqual(second["httpStatus"], 404)
        apply = self.action("api-card-batch-apply", updates=[
            {"cardId": card_id, "previewToken": first["preview"]["previewToken"]},
            {"cardId": 999, "previewToken": "0"*64},
        ])
        self.assertEqual(apply.status_code, 207, apply.content)
        self.assertEqual([row["status"] for row in apply.json()["results"]], ["applied", "failed"])

    def test_browser_workflow_api_requires_session_csrf_and_current_workspace(self):
        browser = Client(enforce_csrf_checks=True)
        self.assertEqual(browser.get("/ui/cards/", headers={"Authorization": f"Bearer {self.token}"}).status_code, 401)
        browser.force_login(self.student)
        self.assertEqual(browser.get("/ui/cards/").status_code, 200)
        fields = {"title": "Friday review", "anchorDate": "2027-01-08", "templateId": self.card_template()["id"]}
        self.assertEqual(browser.post("/ui/cards/", fields, content_type="application/json").status_code, 403)
        browser.get("/cards/")
        token = browser.cookies["csrftoken"].value
        stale = browser.post("/ui/cards/", fields, content_type="application/json",
                             headers={"X-CSRFToken": token, "X-OpsWorkbox-Company": "999"})
        self.assertEqual(stale.status_code, 409)
        created = browser.post("/ui/cards/", fields, content_type="application/json",
                                headers={"X-CSRFToken": token, "X-OpsWorkbox-Company": "personal"})
        self.assertEqual(created.status_code, 201, created.content)

    def test_cards_list_filters_stay_within_workspace(self):
        company = Company.objects.create(name="Shared review")
        Membership.objects.create(company=company, user=self.student, role="admin")
        Membership.objects.create(company=company, user=self.other)
        template = self.request(
            "POST", "templates", company=company.id, name="Review",
            taskDefinitions=[{"refId": "review", "description": "Review", "offsetDays": 0}],
        ).json()

        def create(name, day, owner_id):
            response = self.request("POST", "cards", company=company.id, templateId=template["id"],
                                    title=name, anchorDate=f"2027-01-0{day}", ownerId=owner_id)
            self.assertEqual(response.status_code, 201, response.content)
            return response.json()

        create("Mine", 2, self.student.id)
        theirs = create("Theirs", 1, self.other.id)
        create("Nobody's", 3, None)
        task = theirs["tasks"][0]
        self.client.post(
            reverse("api-task-complete", args=[task["id"]]), {"expectedVersion": task["version"]},
            content_type="application/json",
            headers={"Authorization": f"Bearer {self.token}", "X-OpsWorkbox-Company": str(company.id)},
        )

        def listed(filters):
            response = self.client.get(
                reverse("api-cards-list"), filters,
                headers={"Authorization": f"Bearer {self.token}", "X-OpsWorkbox-Company": str(company.id)},
            )
            self.assertEqual(response.status_code, 200, response.content)
            return [card["title"] for card in response.json()["results"]]

        self.assertEqual(listed({"owner": "me"}), ["Mine"])
        self.assertEqual(listed({"owner": "other", "stage": "done"}), ["Theirs"])
        self.assertEqual(listed({"owner": "unassigned", "status": "active"}), ["Nobody's"])
        self.assertEqual(listed({"owner": "team", "excludeArchived": "true", "limit": 1}), ["Mine"])
        self.assertEqual(listed({"stage": "done", "status": "archived"}), ["Theirs"])
        self.assertEqual(listed({"owner": "not-a-member"}), [])

    def test_board_settings_are_workspace_scoped_and_only_admins_can_rename_company_stages(self):
        company = Company.objects.create(name="Shared board")
        Membership.objects.create(company=company, user=self.student, role="admin")
        Membership.objects.create(company=company, user=self.other)
        settings_path = reverse("api-card-settings")
        original = {"preparation": "To do", "announced": "In progress", "after-event": "Wrap up"}
        changed = {"preparation": "Queued", "announced": "Executing", "after-event": "Review"}

        admin = {"Authorization": f"Bearer {self.token}", "X-OpsWorkbox-Company": str(company.pk)}
        self.assertEqual(self.client.get(settings_path, headers=admin).json(), {"stageLabels": original})
        updated = self.client.patch(settings_path, {"stageLabels": changed}, content_type="application/json", headers=admin)
        self.assertEqual(updated.status_code, 200, updated.content)
        self.assertEqual(updated.json(), {"stageLabels": changed})
        self.assertEqual(
            self.client.get(settings_path, headers={"Authorization": f"Bearer {self.token}"}).json(),
            {"stageLabels": original},
        )

        member = {**admin, "Authorization": f"Bearer {self.issue_token(self.other)}"}
        self.assertEqual(self.client.get(settings_path, headers=member).json(), {"stageLabels": changed})
        denied = self.client.patch(settings_path, {"stageLabels": original}, content_type="application/json", headers=member)
        self.assertEqual(denied.status_code, 403)
        partial = self.client.patch(
            settings_path, {"stageLabels": {"preparation": "New"}}, content_type="application/json", headers=admin,
        )
        self.assertEqual(partial.status_code, 400)
        self.assertEqual(self.client.get(settings_path, headers=admin).json(), {"stageLabels": changed})
