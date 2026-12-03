from datetime import date
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import SOP, Schedule, Task, TaskTemplate
from .recurrence import generate_due_tasks


class WorkspaceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.student = get_user_model().objects.create_user("student")
        cls.other = get_user_model().objects.create_user("other")

    def setUp(self):
        self.client.force_login(self.student)

    def test_sop_to_template_to_task_and_ad_hoc_task(self):
        response = self.client.post(reverse("sop-new"), {"title": "Publish an issue", "body": "Proofread."})
        self.assertRedirects(response, reverse("sop-detail", args=["publish-an-issue"]))
        sop = SOP.objects.get()
        self.assertContains(self.client.get(reverse("sop-detail", args=[sop.slug])), "Proofread.")

        response = self.client.post(
            reverse("template-new"),
            {"name": "Prepare newsletter", "sop": sop.slug, "instructions": "Check the links.", "type": "operations",
             "task_definitions": '[{"refId":"links","description":"Check the links","offsetDays":0}]', "workspace": "personal"},
        )
        template = TaskTemplate.objects.get()
        self.assertRedirects(response, reverse("template-detail", args=[template.pk]))
        self.assertEqual(template.sop, sop)

        url = reverse("template-task", args=[template.pk])
        self.assertContains(self.client.get(url), "Check the links.")
        self.assertRedirects(
            self.client.post(url, {"title": template.title, "instructions": template.instructions}),
            reverse("tasks"),
        )
        self.assertRedirects(self.client.post(reverse("task-new"), {"title": "Reply to email"}), reverse("tasks"))
        task = Task.objects.get(template=template)
        self.assertEqual(Task.objects.get(title="Reply to email").template, None)
        self.assertContains(self.client.get(reverse("tasks")), "Check the links.")

        self.client.post(reverse("task-complete", args=[task.pk]), {"completed": "true"})
        task.refresh_from_db()
        self.assertTrue(task.completed)

    def test_records_cannot_be_accessed_or_linked_by_another_user(self):
        sop = SOP.objects.create(owner=self.other, title="Private SOP", slug="private-sop", body="Private details.")
        template = TaskTemplate.objects.create(owner=self.other, title="Private template", sop=sop)
        task = Task.objects.create(owner=self.other, title="Private task", template=template)

        self.assertNotContains(self.client.get(reverse("tasks")), task.title)
        self.assertEqual(self.client.get(reverse("sop-detail", args=[sop.slug])).status_code, 404)
        self.assertEqual(self.client.get(reverse("template-task", args=[template.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("task-delete", args=[task.pk])).status_code, 404)
        response = self.client.post(reverse("template-new"), {"name": "Forged link", "sop": sop.slug, "type": "operations", "task_definitions": "[]", "workspace": "personal"})
        self.assertContains(response, "Select a valid choice")
        self.assertFalse(TaskTemplate.objects.filter(title="Forged link").exists())

    def test_recurring_template_flows_through_the_web_and_command(self):
        template = TaskTemplate.objects.create(owner=self.student, title="Check inbox", instructions="File receipts.")
        url = reverse("template-schedule", args=[template.pk])
        self.assertContains(self.client.get(url), "File receipts.")
        self.assertRedirects(
            self.client.post(
                url,
                {
                    "title": template.title,
                    "instructions": template.instructions,
                    "frequency": "weekly",
                    "starts_on": timezone.localdate().isoformat(),
                    "active": True,
                },
            ),
            reverse("schedules"),
        )
        self.assertContains(self.client.get(reverse("tasks")), "File receipts.")
        output = StringIO()
        call_command("generate_recurring", stdout=output)
        self.assertIn("Created 0 recurring task(s).", output.getvalue())
        task = Task.objects.get()
        self.assertEqual(task.template, template)
        self.assertEqual(task.due_on, timezone.localdate())
        self.assertIsNotNone(task.schedule_id)
        self.client.post(reverse("schedule-delete", args=[task.schedule_id]))
        task.refresh_from_db()
        self.assertIsNone(task.schedule_id)


class RecurrenceTests(TestCase):
    def test_month_end_catch_up_and_repeated_runs(self):
        owner = get_user_model().objects.create_user("student")
        schedule = Schedule.objects.create(
            owner=owner, title="Close the books", frequency="monthly",
            starts_on=date(2028, 1, 31), next_due=date(2028, 1, 31),
        )
        self.assertEqual(generate_due_tasks(date(2028, 3, 31)), 3)
        self.assertEqual(generate_due_tasks(date(2028, 3, 31)), 0)
        self.assertEqual(
            list(Task.objects.order_by("due_on").values_list("due_on", flat=True)),
            [date(2028, 1, 31), date(2028, 2, 29), date(2028, 3, 31)],
        )
        schedule.refresh_from_db()
        self.assertEqual(schedule.next_due, date(2028, 4, 30))

    def test_paused_schedules_and_owner_filter(self):
        owner = get_user_model().objects.create_user("student")
        another = get_user_model().objects.create_user("another")
        today = date(2026, 12, 3)
        Schedule.objects.create(
            owner=owner, title="Check inventory", frequency="daily", starts_on=today, next_due=today, active=False,
        )
        Schedule.objects.create(
            owner=another, title="Check stock", frequency="daily", starts_on=today, next_due=today,
        )
        self.assertEqual(generate_due_tasks(today, owner=owner), 0)
        self.assertEqual(generate_due_tasks(today), 1)
        self.assertEqual(Task.objects.get().owner, another)
