from calendar import monthrange
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from .models import Schedule, Task


def next_date(date, frequency, anchor_day):
    if frequency == Schedule.Frequency.DAILY:
        return date + timedelta(days=1)
    if frequency == Schedule.Frequency.WEEKLY:
        return date + timedelta(weeks=1)
    year, month = divmod(date.year * 12 + date.month, 12)
    month += 1
    return date.replace(year=year, month=month, day=min(anchor_day, monthrange(year, month)[1]))


def generate_due_tasks(through=None, *, owner=None, company=None):
    """Create each due occurrence once, including dates missed while offline."""
    through = through or timezone.localdate()
    due_schedules = Schedule.objects.filter(active=True, next_due__lte=through)
    if company is not None:
        due_schedules = due_schedules.filter(company=company)
    elif owner is not None:
        due_schedules = due_schedules.filter(owner=owner, company__isnull=True)
    schedule_ids = list(due_schedules.values_list("pk", flat=True))
    created = 0
    for schedule_id in schedule_ids:
        with transaction.atomic():
            schedule = (
                Schedule.objects.select_for_update()
                .filter(pk=schedule_id, active=True, next_due__lte=through)
                .first()
            )
            if schedule is None:
                continue
            due = schedule.next_due
            while due <= through:
                _, is_new = Task.objects.get_or_create(
                    schedule=schedule,
                    scheduled_for=due,
                    defaults={
                        "owner": schedule.owner,
                        "company": schedule.company,
                        "template": schedule.template,
                        "title": schedule.title,
                        "instructions": schedule.instructions,
                        "due_on": due,
                    },
                )
                created += is_new
                due = next_date(due, schedule.frequency, schedule.starts_on.day)
            schedule.next_due = due
            schedule.save(update_fields=["next_due"])
    return created
