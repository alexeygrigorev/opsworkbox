from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from work.company_models import Company, Membership
from work.models import SOP, Schedule, Task, TaskTemplate


class Command(BaseCommand):
    help = "Add a synthetic example company and work to an existing account."

    def add_arguments(self, parser):
        parser.add_argument("--username", required=True)

    @transaction.atomic
    def handle(self, *args, **options):
        user = get_user_model().objects.filter(username=options["username"]).first()
        if user is None:
            raise CommandError("Create the test account before seeding it.")

        company = Company.objects.filter(name="Juniper Studio", memberships__user=user).first()
        if company is None:
            company = Company.objects.create(name="Juniper Studio")
            Membership.objects.create(company=company, user=user, role=Membership.Role.ADMIN)
        sop, _ = SOP.objects.get_or_create(
            company=company, title="Publish the studio newsletter",
            defaults={
                "owner": user,
                "body": "Draft the update.\nCheck links and dates.\nAsk a teammate to proofread.\nSchedule the issue.",
            },
        )
        TaskTemplate.objects.get_or_create(
            company=company, title="Schedule the newsletter",
            defaults={"owner": user, "sop": sop, "instructions": "Confirm the send time and preview the issue."},
        )
        template, _ = TaskTemplate.objects.get_or_create(
            company=company, title="Proofread the newsletter",
            defaults={"owner": user, "sop": sop, "instructions": "Check the copy, links, and event dates."},
        )
        today = timezone.localdate()
        Task.objects.get_or_create(
            company=company, title="Proofread the December issue",
            defaults={"owner": user, "template": template, "instructions": template.instructions, "due_on": today},
        )
        Task.objects.get_or_create(
            company=company, title="Reply to the venue",
            defaults={"owner": user, "instructions": "Confirm the room layout.", "due_on": today + timedelta(days=1)},
        )
        Task.objects.get_or_create(
            company=company, title="Review last month's newsletter",
            defaults={"owner": user, "instructions": "Capture one improvement for the next issue.", "completed": True},
        )
        Schedule.objects.get_or_create(
            company=company, title="Proofread the weekly newsletter",
            defaults={
                "owner": user, "template": template, "instructions": template.instructions,
                "frequency": Schedule.Frequency.WEEKLY, "starts_on": today, "next_due": today,
            },
        )
        self.stdout.write(f"Demo company ready: {company.name} (ID {company.pk}).")
