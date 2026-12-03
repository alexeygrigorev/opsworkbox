from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase

from .automatic_cards import generate_automatic_cards
from .card_domain import create_card, save_workflow_template
from .card_schedule import parse_cron_expression, schedule_dates_occurring_on
from .models import Card


class AutomaticCardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("weekly-editor")

    def template(self, expression, *, lead=0):
        return save_workflow_template(self.user, None, {
            "name": "Weekly review", "type": "operations", "triggerType": "automatic",
            "triggerSchedule": expression, "triggerLeadDays": lead,
            "taskDefinitions": [{"refId": "review", "description": "Review changes", "offsetDays": -1}],
        })

    def test_weekend_matches_converge_and_retries_do_not_duplicate_cards(self):
        self.template("0 9 * * *")
        self.assertEqual(generate_automatic_cards(date(2026, 12, 6)), 0)
        self.assertEqual(generate_automatic_cards(date(2026, 12, 7)), 1)
        self.assertEqual(generate_automatic_cards(date(2026, 12, 7)), 0)
        card = Card.objects.get()
        self.assertEqual(card.anchor_date, date(2026, 12, 7))
        self.assertEqual(card.tasks.get().due_on, date(2026, 12, 6))

    def test_existing_manual_weekend_card_skips_automatic_occurrence(self):
        template = self.template("0 9 * * 6")
        create_card(self.user, None, {"title": "Manual run", "templateId": template.pk, "anchorDate": "2026-12-05"})
        self.assertEqual(generate_automatic_cards(date(2026, 12, 7)), 0)

    def test_lead_days_move_anchor_off_weekend(self):
        self.template("0 9 * * 4", lead=2)
        self.assertEqual(generate_automatic_cards(date(2026, 12, 3)), 1)
        self.assertEqual(Card.objects.get().anchor_date, date(2026, 12, 7))

    def test_dataops_cron_day_fields_are_jointly_required(self):
        self.assertIsNone(parse_cron_expression("60 9 * * *"))
        cron = parse_cron_expression("0 9 2-30/2 12 0,7")
        self.assertEqual(schedule_dates_occurring_on(cron, date(2026, 12, 7)), [date(2026, 12, 6)])
