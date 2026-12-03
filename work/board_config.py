"""Workspace board labels are presentation; Card stages keep their stored keys."""
from django.db import transaction

from .company_models import Membership, WorkspaceBoardSettings

DEFAULT_STAGE_LABELS = {
    "preparation": "To do",
    "announced": "In progress",
    "after-event": "Wrap up",
}
MAX_STAGE_LABEL_LENGTH = 48


class BoardSettingsError(ValueError):
    def __init__(self, message, *, status=400, field=None):
        super().__init__(message)
        self.status = status
        self.field = field


def _settings_scope(user, company, *, writing=False):
    if user is None or user.pk is None or not user.is_active:
        raise BoardSettingsError("Board settings require an active workspace account.", status=403)
    if company is None:
        return {"company": None, "owner": user}

    memberships = Membership.objects.filter(user=user, company=company)
    if writing:
        memberships = memberships.select_for_update()
    membership = memberships.only("role").first()
    if membership is None:
        raise BoardSettingsError("Board settings require company membership.", status=403)
    if writing and membership.role != Membership.Role.ADMIN and not user.is_staff:
        raise BoardSettingsError("Only company admins can edit board labels.", status=403)
    return {"company": company, "owner": None}


def _validate_stage_labels(labels):
    if not isinstance(labels, dict) or set(labels) != set(DEFAULT_STAGE_LABELS):
        raise BoardSettingsError("Provide one label for each board stage.", field="labels")
    normalized = {}
    seen = set()
    for stage in DEFAULT_STAGE_LABELS:
        value = labels[stage]
        label = value.strip() if isinstance(value, str) else ""
        if not label or len(label) > MAX_STAGE_LABEL_LENGTH:
            raise BoardSettingsError(
                f"Each board label must contain 1 to {MAX_STAGE_LABEL_LENGTH} characters.", field=stage,
            )
        folded = label.casefold()
        if folded in seen:
            raise BoardSettingsError("Board stage labels must be unique.", field=stage)
        seen.add(folded)
        normalized[stage] = label
    return normalized


def board_stage_labels(user, company):
    scope = _settings_scope(user, company)
    labels = WorkspaceBoardSettings.objects.filter(**scope).values_list("stage_labels", flat=True).first()
    return dict(DEFAULT_STAGE_LABELS if labels is None else labels)


@transaction.atomic
def save_board_stage_labels(user, company, labels):
    scope = _settings_scope(user, company, writing=True)
    labels = _validate_stage_labels(labels)
    WorkspaceBoardSettings.objects.update_or_create(**scope, defaults={"stage_labels": labels})
    return labels
