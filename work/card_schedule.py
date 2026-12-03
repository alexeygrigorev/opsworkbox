"""Civil-date matchers ported from DataOps backend/src/cron/cronMatch.ts."""
from datetime import timedelta
import re

CRON_FIELDS = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))
CRON_TERM = re.compile(r"(\*|[0-9]+(?:-[0-9]+)?)(?:/([0-9]+))?")


def _parse_field(field, minimum, maximum):
    values = set()
    for term in field.split(","):
        match = CRON_TERM.fullmatch(term)
        if not match:
            return None
        bounds, step_text = match.groups()
        step = int(step_text) if step_text is not None else 1
        if step < 1:
            return None
        if bounds == "*":
            values.update(value for value in range(minimum, maximum + 1) if value % step == 0)
            continue
        limits = bounds.split("-", 1)
        first, last = int(limits[0]), int(limits[-1])
        if not minimum <= first <= last <= maximum:
            return None
        values.update(range(first, last + 1, step))
    return frozenset(values)


def parse_cron_expression(expression):
    if not isinstance(expression, str) or len(expression) > 160:
        return None
    fields = expression.split()
    if len(fields) != len(CRON_FIELDS):
        return None
    matchers = tuple(_parse_field(field, *bounds) for field, bounds in zip(fields, CRON_FIELDS, strict=True))
    return matchers if all(field is not None for field in matchers) else None


def move_weekend_to_monday(date):
    weekday = date.weekday()
    return date + timedelta(days=7 - weekday) if weekday >= 5 else date


def _matches_day(cron, date):
    weekday = (date.weekday() + 1) % 7
    return (
        date.day in cron[2]
        and date.month in cron[3]
        and (weekday in cron[4] or (weekday == 0 and 7 in cron[4]))
    )


def schedule_dates_occurring_on(cron, date):
    candidates = (date + timedelta(days=days) for days in (-2, -1, 0))
    return [day for day in candidates if move_weekend_to_monday(day) == date and _matches_day(cron, day)]
