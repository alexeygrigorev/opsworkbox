"""The automatic Template Card pass from DataOps, backed by Django transactions."""
from collections import defaultdict
from datetime import timedelta
import logging
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone

from .card_domain import CardValidationError, create_card
from .card_schedule import move_weekend_to_monday, parse_cron_expression, schedule_dates_occurring_on
from .company_models import Membership
from .models import Card, TaskTemplate

logger = logging.getLogger(__name__)
BERLIN_ZONE = ZoneInfo("Europe/Berlin")


def _template_actor(template):
    if template.owner is not None and template.owner.is_active:
        if template.company_id is None or Membership.objects.filter(
            company_id=template.company_id, user_id=template.owner_id,
        ).exists():
            return template.owner
    if template.company_id is not None:
        membership = Membership.objects.select_related("user").filter(
            company_id=template.company_id, role=Membership.Role.ADMIN, user__is_active=True,
        ).order_by("pk").first()
        if membership:
            return membership.user
    return None


def _occurrences(template, today):
    definition = template.workflow
    if definition.get("triggerType") != "automatic" or definition.get("triggerEnabled") is False:
        return {}
    cron = parse_cron_expression(definition.get("triggerSchedule"))
    if cron is None:
        return {}
    lead_days = definition.get("triggerLeadDays", 0)
    if type(lead_days) is not int:
        return {}
    dates_by_anchor = defaultdict(list)
    for date in schedule_dates_occurring_on(cron, today):
        anchor = move_weekend_to_monday(date + timedelta(days=lead_days))
        dates_by_anchor[anchor].append(date)
    return dates_by_anchor


def generate_automatic_cards(today=None):
    today = today or timezone.localdate(timezone=BERLIN_ZONE)
    templates = TaskTemplate.objects.filter(workflow__triggerType="automatic").values_list("pk", flat=True)
    created = 0
    for template_id in list(templates):
        try:
            with transaction.atomic():
                # Card creation takes the same row lock. Automatic runs share
                # the duplicate check even when multiple workers wake at once.
                template = TaskTemplate.objects.select_for_update().filter(pk=template_id).first()
                if template is None:
                    continue
                actor = _template_actor(template)
                if actor is None:
                    continue
                occurrences_created = 0
                for anchor, dates in _occurrences(template, today).items():
                    dates_to_check = {anchor, *(date for date in dates if date.weekday() >= 5)}
                    if Card.objects.filter(template=template, anchor_date__in=dates_to_check).exists():
                        continue
                    label = f"{anchor:%b} {anchor.day}"
                    title = f"{template.title[:180 - len(label) - 3]} - {label}"
                    create_card(actor, template.company, {"templateId": template.pk, "title": title, "anchorDate": anchor.isoformat()})
                    occurrences_created += 1
            created += occurrences_created
        except (CardValidationError, OverflowError):
            logger.warning("Automatic card creation skipped an invalid template", extra={"template_id": template_id})
    return created
