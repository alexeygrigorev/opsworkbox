from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase

from .card_domain import (
    CardValidationError,
    add_task_attachment,
    apply_template_update,
    card_action,
    card_tasks,
    create_card,
    create_card_task,
    delete_card,
    delete_card_task,
    delete_workflow_template,
    preview_template_update,
    redate_card_tasks,
    save_workflow_template,
    serialize_card,
    serialize_task,
    task_action,
    update_card,
    update_card_task,
)
from .company import create_company
from .company_models import Membership
from .models import Card, Task


def step(ref, **fields):
    return {"refId": ref, "description": fields.pop("description", ref.capitalize()), "offsetDays": fields.pop("offsetDays", 0), **fields}


class CardDomainTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.actor = get_user_model().objects.create_user("trainer")
        cls.member = get_user_model().objects.create_user("student")
        cls.company = create_company(cls.actor, "Studio").company
        Membership.objects.create(company=cls.company, user=cls.member)

    def template(self, definitions, **fields):
        return save_workflow_template(self.actor, self.company, {
            "name": "Course delivery", "taskDefinitions": definitions, **fields,
        })

    def card(self, template, **fields):
        return create_card(self.actor, self.company, {
            "title": "December cohort", "anchorDate": "2026-12-07", "templateId": template.pk, **fields,
        })

    def act(self, task, action, **data):
        return task_action(task, action, {"expectedVersion": task.version, **data}, user=self.actor)

    def test_expands_optional_and_repeated_definitions_with_end_anchor(self):
        template = self.template([
            step("prepare", offsetDays=-7),
            step("teach", description="Workshop {n}", repeat={"countField": "workshops"}, dependsOn=["prepare"]),
            step("publish", repeat={"countField": "workshops"}, dependsOn=["teach"]),
            step("survey", anchor="end", offsetDays=2, optionalGroup="feedback"),
        ], countFields=[{"id": "workshops", "label": "Workshops", "default": 1, "min": 0, "max": 8}])
        with self.assertRaisesMessage(CardValidationError, "endDate is required"):
            self.card(template)
        self.assertFalse(Card.objects.exists())
        card = self.card(template, endDate="2026-12-20", counts={"workshops": 2}, optionalGroups=["feedback"])
        tasks = list(card_tasks(card))
        self.assertEqual([task.definition_ref for task in tasks], ["prepare", "teach#1", "publish#1", "teach#2", "publish#2", "survey"])
        self.assertEqual(tasks[0].due_on, date(2026, 11, 30))
        self.assertEqual(tasks[-1].due_on, date(2026, 12, 22))
        self.assertEqual(tasks[3].title, "Workshop 2")
        self.assertEqual(list(tasks[4].depends_on.all()), [tasks[3]])
        self.assertEqual(preview_template_update(card)["state"], "current")

    def test_rejects_cycles_and_optional_group_dependency(self):
        with self.assertRaisesMessage(CardValidationError, "form a cycle"):
            self.template([step("a", dependsOn=["b"]), step("b", dependsOn=["a"])])
        with self.assertRaisesMessage(CardValidationError, "only depend on ungrouped tasks"):
            self.template([step("a", optionalGroup="extra"), step("b", dependsOn=["a"])])

    def test_tasks_control_card_lifecycle_and_dependency_guards(self):
        template = self.template([step("prepare", stageOnComplete="announced"), step("deliver", dependsOn=["prepare"])])
        card = self.card(template)
        prepare, deliver = card_tasks(card)
        with self.assertRaisesMessage(CardValidationError, "unresolved prerequisites"):
            self.act(deliver, "complete")
        prepare = self.act(prepare, "complete")
        card.refresh_from_db()
        self.assertEqual(card.stage, Card.Stage.ANNOUNCED)
        card = card_action(card, "park", {"expectedVersion": card.version}, user=self.actor)
        deliver = self.act(deliver, "complete")
        card.refresh_from_db()
        self.assertEqual((card.status, card.stage), (Card.Status.ARCHIVED, Card.Stage.DONE))
        self.assertEqual(serialize_card(card)["completedBy"], str(self.actor.pk))
        with self.assertRaisesMessage(CardValidationError, "completed"):
            self.act(prepare, "reopen")
        self.act(deliver, "reopen")
        card.refresh_from_db()
        self.assertEqual((card.status, card.stage), (Card.Status.ACTIVE, Card.Stage.ANNOUNCED))
        self.assertEqual(serialize_card(card)["openTaskCount"], 1)

    def test_checklists_attachment_gates_and_link_projection(self):
        card = self.card(self.template([
            step("finish", checklistItems=["Review draft"], requiresFile=True, requiredLinkName="Report"),
        ], cardLinkDefinitions=[{"name": "Report"}]))
        task = card_tasks(card).get()
        with self.assertRaisesMessage(CardValidationError, "checklist items"):
            self.act(task, "complete")
        task = self.act(task, "checklist-check", itemId="1", note="Checked against source.")
        self.assertTrue(serialize_task(task)["checklistItems"][0]["checked"])
        with self.assertRaisesMessage(CardValidationError, "required file"):
            self.act(task, "complete", link="https://example.com/report")
        attachment = add_task_attachment(task, "../report.txt", "text/plain", b"proof", {"expectedVersion": task.version}, user=self.actor)
        self.assertEqual(attachment.filename, "report.txt")
        task.refresh_from_db()
        task = self.act(task, "complete", link="https://example.com/report")
        card.refresh_from_db()
        self.assertEqual(card.metadata["cardLinks"], [{"name": "Report", "url": "https://example.com/report"}])
        self.assertEqual(serialize_task(task)["attachments"][0]["size"], 5)

    def test_explicit_redate_leaves_resolved_and_end_anchored_tasks_unchanged(self):
        card = self.card(self.template([
            step("start", offsetDays=-2), step("resolved"), step("end", anchor="end"),
        ]), endDate="2026-12-20")
        start, resolved, end = card_tasks(card)
        self.act(resolved, "skip", reason="Not needed this time")
        card.refresh_from_db()
        card = update_card(card, {"expectedVersion": card.version, "anchorDate": "2026-12-10"}, user=self.actor)
        self.assertEqual(card.tasks.get(pk=start.pk).due_on, date(2026, 12, 5))
        preview = redate_card_tasks(card, {"dryRun": True})
        self.assertEqual([change["taskId"] for change in preview["changes"]], [start.pk])
        self.assertEqual(redate_card_tasks(card, {}, user=self.actor)["updatedCount"], 1)
        self.assertEqual([task.due_on for task in card_tasks(card)], [date(2026, 12, 8), date(2026, 12, 7), date(2026, 12, 20)])

    def test_completion_matches_card_link_case_and_keeps_the_existing_slot_name(self):
        template = self.template([
            step("publish", requiredLinkName="report", validation={"requiredCardLinks": ["REPORT"]}),
        ], cardLinkDefinitions=[{"name": "Report"}])
        report_url = "https://example.com/report"
        card = self.card(template, cardLinks=[{"name": "Report", "url": report_url}])
        inherited = self.act(card_tasks(card).get(), "complete")
        self.assertEqual(inherited.workflow["link"], report_url)
        card.refresh_from_db()
        self.assertEqual(card.metadata["cardLinks"], [{"name": "Report", "url": report_url}])

        card = self.card(template)
        self.act(card_tasks(card).get(), "complete", link=report_url)
        card.refresh_from_db()
        self.assertEqual(card.metadata["cardLinks"], [{"name": "Report", "url": report_url}])

    def test_review_apply_preserves_resolved_work_and_reuses_renamed_step(self):
        template = self.template(
            [step("prepare"), step("obsolete"), step("finished")],
            cardLinkDefinitions=[{"name": "Result"}],
        )
        card = self.card(template, cardLinks=[{"name": "Result", "url": "https://example.com/result"}])
        prepare, obsolete, finished = card_tasks(card)
        self.act(finished, "complete")
        save_workflow_template(self.actor, self.company, {
            "expectedVersion": template.version, "taskDefinitions": [
                step("setup", description="Prepare", offsetDays=-1), step("added", dependsOn=["setup"]),
                step("finished", description="Revised finished title"),
            ],
            "cardLinkDefinitions": [{"name": "New link"}],
        }, template=template)
        preview = preview_template_update(card)
        self.assertEqual({row["taskRef"]: row["action"] for row in preview["taskChanges"]}, {
            "setup": "update", "added": "add", "finished": "retain-completed", "obsolete": "skip-removed",
        })
        applied = apply_template_update(card, {"previewToken": preview["previewToken"]}, user=self.actor)
        self.assertTrue(applied["applied"])
        self.assertEqual(applied["card"]["cardLinks"], [{"name": "New link", "url": ""}, {"name": "Result", "url": "https://example.com/result"}])
        prepare.refresh_from_db()
        obsolete.refresh_from_db()
        finished.refresh_from_db()
        self.assertEqual((prepare.definition_ref, prepare.due_on), ("setup", date(2026, 12, 6)))
        self.assertEqual(obsolete.status, Task.Status.SKIPPED)
        self.assertEqual((finished.status, finished.title), (Task.Status.DONE, "Finished"))
        self.assertTrue(apply_template_update(card, {"previewToken": preview["previewToken"]}, user=self.actor)["idempotent"])

    def test_stale_review_and_mutations_are_rejected(self):
        template = self.template([step("a")])
        card = self.card(template)
        task = card_tasks(card).get()
        preview = preview_template_update(card)
        self.act(task, "add-note", note="Current")
        with self.assertRaisesMessage(CardValidationError, "preview is stale"):
            apply_template_update(card, {"previewToken": preview["previewToken"]}, user=self.actor)
        with self.assertRaisesMessage(CardValidationError, "Task changed"):
            self.act(task, "skip", reason="Stale")

    def test_only_admin_deletes_card_and_template_in_use_is_guarded(self):
        template = self.template([])
        card = self.card(template)
        first = create_card_task(card, self.actor, {"description": "First"})
        second = create_card_task(card, self.member, {"description": "Second", "dependsOn": [first.pk]})
        with self.assertRaisesMessage(CardValidationError, "depends on it"):
            delete_card_task(first, {"expectedVersion": first.version}, user=self.actor)
        with self.assertRaisesMessage(CardValidationError, "form a cycle"):
            update_card_task(first, {"expectedVersion": first.version, "dependsOn": [second.pk]}, user=self.actor)
        with self.assertRaisesMessage(CardValidationError, "still in use"):
            delete_workflow_template(template, {"expectedVersion": template.version})
        card.refresh_from_db()
        with self.assertRaisesMessage(CardValidationError, "requires an admin"):
            delete_card(card, {"expectedVersion": card.version}, user=self.member)
        delete_card(card, {"expectedVersion": card.version}, user=self.actor)
        self.assertFalse(Task.objects.exists())

    def test_ad_hoc_assignment_defaults_to_author_and_requires_admin_to_change(self):
        card = self.card(self.template([]))
        task = create_card_task(card, self.member, {"description": "Review requests"})
        self.assertEqual(task.assignee, self.member)
        with self.assertRaisesMessage(CardValidationError, "teammate requires an admin"):
            create_card_task(card, self.member, {"description": "Second task", "assigneeId": self.actor.pk})
        with self.assertRaisesMessage(CardValidationError, "assignee requires an admin"):
            update_card_task(task, {"expectedVersion": task.version, "assigneeId": self.actor.pk}, user=self.member)
        task = update_card_task(task, {
            "expectedVersion": task.version, "assigneeId": self.member.pk, "instructions": "Check the queue."
        }, user=self.member)
        self.assertEqual(task.instructions, "Check the queue.")
        changed = update_card_task(task, {"expectedVersion": task.version, "assigneeId": self.actor.pk}, user=self.actor)
        self.assertEqual(changed.assignee, self.actor)
