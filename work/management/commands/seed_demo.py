from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from work.card_domain import card_action, create_card, save_workflow_template
from work.company_models import Company, Membership
from work.models import Card, SOP, Schedule, Task, TaskTemplate
from work.sop_tree import save_sop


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
            company=company, slug="publish-the-studio-newsletter",
            defaults={
                "owner": user,
                "title": "Publish the studio newsletter",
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
        studio = SOP.objects.filter(company=company, slug="studio-operations").first()
        if studio is None:
            studio = save_sop(user, company, {"title": "Studio operations", "body": "Operating procedures for Juniper Studio."})
        content = SOP.objects.filter(company=company, slug="content").first()
        if content is None:
            content = save_sop(user, company, {"title": "Content", "body": "Procedures for publishing studio updates.", "parent": studio.slug})
        review = SOP.objects.filter(company=company, slug="proofread-an-issue").first()
        if review is None:
            review = save_sop(user, company, {
                "title": "Proofread an issue", "parent": content.slug,
                "body": "Read the copy aloud. Open each link. Compare published times with the calendar.",
            })

        workflow = TaskTemplate.objects.filter(company=company, title="Publish a studio newsletter", kind="newsletter").first()
        if workflow is None:
            workflow = save_workflow_template(user, company, {
                "name": "Publish a studio newsletter", "type": "newsletter", "icon": "newspaper",
                "sop": review.slug, "cardLinkDefinitions": [{"name": "Published issue"}],
                "taskDefinitions": [
                    {"refId": "draft", "description": "Draft the issue", "offsetDays": -4},
                    {
                        "refId": "proofread", "description": "Proofread the issue", "offsetDays": -2,
                        "dependsOn": ["draft"], "instructionDocId": review.slug,
                        "checklistItems": [
                            {"id": "copy", "text": "Read the copy aloud"},
                            {"id": "links", "text": "Open every link"},
                        ],
                    },
                    {
                        "refId": "publish", "description": "Publish the issue", "offsetDays": 0,
                        "dependsOn": ["proofread"], "isMilestone": True,
                        "stageOnComplete": "after-event", "requiredLinkName": "Published issue",
                    },
                    {
                        "refId": "review", "description": "Review the results", "offsetDays": 3,
                        "dependsOn": ["publish"], "optionalGroup": "follow-up",
                    },
                ],
            })
        for title, offset, parked in (("Publish the next studio newsletter", 5, False), ("Spring studio newsletter", 30, True)):
            if not Card.objects.filter(company=company, template=workflow, title=title).exists():
                card = create_card(user, company, {
                    "title": title, "templateId": workflow.pk, "anchorDate": (today + timedelta(days=offset)).isoformat(),
                    "optionalGroups": ["follow-up"],
                })
                if parked:
                    card_action(card, "park", {"expectedVersion": card.version}, user=user)
        self.stdout.write(f"Demo company ready: {company.name} (ID {company.pk}).")
