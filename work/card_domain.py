"""Transactional DataOps-style Cards, Templates, and their Tasks.

Ports the workflow rules in DataOps' createCard.ts, taskDependencies.ts,
taskCardLifecycle.ts, routes/tasks.ts, and cardTemplateUpdates.ts at a747fdb9.
All writes use the database and hold the Card row while mutating its graph.
"""
from collections import Counter, defaultdict, deque
from copy import deepcopy
import hashlib
import json
import re
from uuid import NAMESPACE_URL, uuid4, uuid5

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models import Max, Prefetch
from django.db.models.functions import Length
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .card_projection import (
    ACTIVE_STAGES,
    INSTANCE_REF,
    OPEN_STATUSES,
    STEP_METADATA,
    TEMPLATE_METADATA,
    CardValidationError,
    available_groups,
    boolean,
    card_counts,
    card_template_snapshot,
    checklist_items,
    date_from_offset,
    expand_task_definitions,
    find_cycle,
    integer,
    iso_date,
    list_value,
    named_links,
    normalize_definitions,
    normalize_template_metadata,
    object_value,
    optional_groups,
    record_id,
    step_metadata,
    string_list,
    task_snapshot,
    text,
    url,
)
from .company import work_records
from .company_models import Membership
from .models import Card, SOP, Task, TaskAttachment, TaskTemplate

# Workflow fields that can be copied into an existing Task from a reviewed Template.
PROJECTED_FIELDS = (
    "description", "date", "templateOffsetDays", "templateAnchor", "templateTaskOrder",
    *STEP_METADATA, "sourceDocIds", "assigneeId", "dependsOnRefs", "checklistItems",
)
CARD_OVERRIDES = ("references", "cardLinks", "tags", "sourceDocIds")
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024


def _check_version(record, data, resource, *, required=True):
    if "version" in data:
        raise CardValidationError("version is response-only; use expectedVersion")
    if not required and "expectedVersion" not in data:
        return
    version = integer(data.get("expectedVersion"), "expectedVersion", minimum=1)
    if record.version != version:
        raise CardValidationError(
            f"{resource} changed. Review the current version and retry.",
            status=409, code=f"{resource.lower()}_version_conflict",
        )


def _locked(model, pk, label):
    record = model.objects.select_for_update().filter(pk=pk).first()
    if record is None:
        raise CardValidationError(f"{label} not found", status=404, code=f"{label.lower()}_not_found")
    return record


def _scoped_user(owner, company, user_id, field):
    if user_id is None:
        return None
    user_id = record_id(user_id, field)
    users = get_user_model().objects.filter(is_active=True)
    if company is None:
        result = users.filter(pk=user_id).first() if owner and user_id == owner.pk else None
    else:
        result = users.filter(pk=user_id, company_memberships__company=company).first()
    if result is None:
        raise CardValidationError(f"{field} must reference an active workspace member")
    return result


def _owner_access(user, company):
    return user.is_staff or (
        company is not None
        and Membership.objects.filter(user=user, company=company, role=Membership.Role.ADMIN).exists()
    )


def _require_card_admin(card, user, action):
    if user is None or (user.pk != card.owner_id and not _owner_access(user, card.company)):
        raise CardValidationError(
            f"{action} requires the Card owner or an admin", status=403, code="card_admin_required"
        )


def _sop(user, company, value):
    if value in (None, ""):
        return None
    if type(value) is int:
        result = work_records(SOP, user, company).filter(pk=value).first()
    else:
        from .sop_tree import SOPTreeError, resolve_sop

        try:
            result = resolve_sop(user, company, text(value, "sop", required=True, limit=500))
        except SOPTreeError:
            result = None
    if result is None:
        raise CardValidationError("SOP not found in this workspace")
    return result


def _template_revision(template):
    return template.workflow.get("revision") or uuid5(NAMESPACE_URL, f"opsworkbox:template:{template.pk}").hex


def _check_template_revision(template, data):
    if "revision" in data and data["revision"] != _template_revision(template):
        raise CardValidationError("Template revision changed. Review the current Template and retry.",
                                  status=409, code="template_revision_conflict")


def _template_kind_exists(template, user, company, kind):
    return kind and work_records(TaskTemplate, user, company).filter(kind=kind).exclude(pk=template.pk).exists()


def _duplicate_kind(kind):
    return CardValidationError(f"Template type '{kind}' already exists", status=409, code="template_type_exists")


@transaction.atomic
def save_workflow_template(user, company, data, *, template=None):
    """Use one validated write path for a complete or partial Template definition."""
    object_value(data, "Template")
    if template is None:
        template = TaskTemplate(owner=user, company=company)
    else:
        siblings = work_records(TaskTemplate, user, company)
        template = siblings.select_for_update().filter(pk=template.pk).first()
        if template is None:
            raise CardValidationError("Template not found", status=404, code="template_not_found")
        exact = "definition" in data or any(key in data for key in (*TEMPLATE_METADATA, "taskDefinitions", "name", "type"))
        _check_version(template, data, "Template", required=exact)
        _check_template_revision(template, data)

    if "definition" in data:
        raw = object_value(data["definition"], "definition")
        if "version" in raw or "expectedVersion" in raw:
            raise CardValidationError("Template definition must not contain a version")
    else:
        raw = data
    if template._state.adding and any(key in data for key in ("version", "expectedVersion")):
        raise CardValidationError("version is assigned when a Template is created")
    title = raw.get("name", raw.get("title", template.title))
    template.title = text(title, "name", required=True, limit=180)
    if "instructions" in raw:
        template.instructions = text(raw["instructions"], "instructions", limit=20_000)
    if "type" in raw:
        kind = text(raw["type"] or "", "type", limit=100)
        if template.kind and kind != template.kind:
            raise CardValidationError("Template type cannot be changed")
        if _template_kind_exists(template, user, company, kind):
            raise _duplicate_kind(kind)
        template.kind = kind
    if "sop" in raw:
        template.sop = _sop(user, company, raw["sop"])
    metadata = normalize_template_metadata(raw, template.workflow)
    if template._state.adding:
        metadata["revision"] = uuid4().hex
    if "triggerSchedule" in metadata or metadata.get("triggerType") == "automatic":
        from .card_schedule import parse_cron_expression

        if parse_cron_expression(metadata.get("triggerSchedule")) is None:
            raise CardValidationError("triggerSchedule must be a five-field cron expression")
    if metadata.get("triggerType", "manual") not in ("manual", "automatic"):
        raise CardValidationError("triggerType must be manual or automatic")
    prior_metadata = template.workflow
    template.workflow = metadata
    if "taskDefinitions" in raw or prior_metadata.get("countFields") != metadata.get("countFields"):
        definitions = normalize_definitions(
            raw.get("taskDefinitions", template.task_definitions), metadata.get("countFields", [])
        )
        for definition in definitions:
            if "assigneeId" in definition:
                _scoped_user(user, company, definition["assigneeId"], "assigneeId")
        template.task_definitions = definitions
    if not template._state.adding:
        template.version += 1
    try:
        with transaction.atomic():
            template.save()
    except IntegrityError:
        if _template_kind_exists(template, user, company, template.kind):
            raise _duplicate_kind(template.kind) from None
        raise
    return template


@transaction.atomic
def delete_workflow_template(template, data):
    template = _locked(TaskTemplate, template.pk, "Template")
    _check_version(template, data, "Template")
    _check_template_revision(template, data)
    if template.cards.exists():
        raise CardValidationError("This Template is still in use by Cards", status=409, code="template_in_use")
    template.delete()


def serialize_template(template):
    return {
        **deepcopy(template.workflow),
        "id": template.pk,
        "version": template.version,
        "revision": _template_revision(template),
        "name": template.title,
        "title": template.title,
        "instructions": template.instructions,
        "sop": template.sop.slug if template.sop_id else None,
        "type": template.kind,
        "origin": "custom",
        "taskDefinitions": deepcopy(template.task_definitions),
        "optionalGroups": available_groups(template.task_definitions),
    }


def _snapshot_parts(template, card, definitions):
    return {
        definition["refId"]: task_snapshot(template, definition, card.anchor_date, card.end_date)
        for definition in definitions
    }


def _task_from_snapshot(card, ref, snapshot):
    assignment = snapshot.get("assigneeId")
    # The source assignment policy discards stale template assignees.
    try:
        assignee = _scoped_user(card.owner, card.company, assignment, "assigneeId")
    except CardValidationError:
        assignee = None
    return Task(
        owner=card.owner, company=card.company, card=card, template=card.template, assignee=assignee,
        title=snapshot["description"], due_on=iso_date(snapshot["date"], "date"),
        instructions=snapshot.get("instructions", card.template.instructions),
        position=snapshot["templateTaskOrder"], definition_ref=ref,
        definition_snapshot=deepcopy(snapshot),
        workflow={
            **{key: deepcopy(snapshot[key]) for key in STEP_METADATA if key in snapshot},
            "source": "template", "templateVersion": card.template.version,
            **{key: deepcopy(snapshot[key]) for key in ("tags", "sourceDocIds", "checklistItems") if key in snapshot},
        },
    )


def _replace_dependencies(task, dependencies):
    task.depends_on.set(dependencies)
    task._prefetched_objects_cache = {}


def _create_template_tasks(card, snapshots):
    tasks = Task.objects.bulk_create([_task_from_snapshot(card, ref, snapshot) for ref, snapshot in snapshots.items()])
    by_ref = {task.definition_ref: task for task in tasks}
    rows = []
    through = Task.depends_on.through
    for ref, snapshot in snapshots.items():
        for prerequisite in snapshot["dependsOnRefs"]:
            target = by_ref.get(prerequisite)
            if target is None:
                raise CardValidationError(f"Template Task {ref} depends on {prerequisite}, which this Card has no Task for")
            rows.append(through(from_task_id=by_ref[ref].pk, to_task_id=target.pk))
    through.objects.bulk_create(rows)


def _card_title(data, template):
    title = text(data.get("title", ""), "title", limit=180)
    if title:
        return title
    pattern = template.workflow.get("cardTitle")
    if not pattern:
        raise CardValidationError("Missing required field: title")
    # The template may name a card using a supplied field, e.g. "Issue {issueNumber}".
    # None of the application-specific event parsers are needed for custom templates.
    def substitute(match):
        value = data.get(match.group(1), "")
        return str(value) if isinstance(value, (str, int)) and not isinstance(value, bool) else ""
    return text(re.sub(r"\{([A-Za-z][A-Za-z0-9]*)\}", substitute, pattern).strip() or template.title, "title", limit=180)


def _card_metadata(data, snapshot, current=None):
    metadata = deepcopy(current or {})
    if current is None:
        metadata.update({key: deepcopy(snapshot[key]) for key in ("type", "icon", "phases", "tags", "references", "sourceDocIds") if key in snapshot})
        metadata["cardLinks"] = [{"name": link["name"], "url": ""} for link in snapshot.get("cardLinkDefinitions", [])]
    for key in CARD_OVERRIDES:
        if key in data:
            value = data[key]
            if key in ("references", "cardLinks"):
                metadata[key] = named_links(value, key)
            else:
                metadata[key] = string_list(value, key, limit=100)
    for key in ("people", "secondarySponsors"):
        if key in data:
            metadata[key] = string_list(data[key], key, limit=20)
    if "sponsor" in data:
        metadata["sponsor"] = None if data["sponsor"] is None else text(data["sponsor"], "sponsor", limit=180)
    if "issueNumber" in data:
        value = data["issueNumber"]
        metadata["issueNumber"] = (
            None if value is None else text(str(value) if type(value) is int else value, "issueNumber", limit=50)
        )
    if "sponsored" in data:
        metadata["sponsored"] = boolean(data["sponsored"], "sponsored")
    return metadata


def _active_stage(value):
    if value not in ACTIVE_STAGES:
        raise CardValidationError(f"Invalid stage value. Must be one of: {', '.join(ACTIVE_STAGES)}")
    return value


def _reject_system_fields(data, fields):
    field = next((name for name in fields if name in data), None)
    if field:
        raise CardValidationError(f"{field} is system-owned and cannot be supplied")


def _validate_workflow_selection(data):
    if "optionalGroups" in data and not isinstance(data["optionalGroups"], list):
        raise CardValidationError("optionalGroups must be an array of strings", code="invalid-optional-groups")
    if "counts" in data and not isinstance(data["counts"], dict):
        raise CardValidationError("counts must be an object of numbers", code="invalid-counts")


@transaction.atomic
def create_card(user, company, data):
    """Instantiate a Card and its Tasks in one transaction, exactly once per request."""
    object_value(data, "Card")
    _reject_system_fields(data, (
        "version", "expectedVersion", "status", "taskCount", "openTaskCount", "templateVersion",
        "completedAt", "completedBy", "activeStageBeforeCompletion", "selectedOptionalGroups",
    ))
    if data.get("templateId") in (None, ""):
        raise CardValidationError("Missing required field: templateId", code="template-required")
    template_id = record_id(data["templateId"], "templateId")
    template = work_records(TaskTemplate, user, company).select_for_update().filter(pk=template_id).first()
    if template is None:
        raise CardValidationError("Template not found", status=404, code="template_not_found")
    owner = user
    if "ownerId" in data:
        owner = _scoped_user(user, company, data["ownerId"], "ownerId")
        if (owner is None or owner.pk != user.pk) and not _owner_access(user, company):
            raise CardValidationError("Setting a Card owner requires an admin", status=403, code="card_admin_required")
        if owner is None and company is None:
            raise CardValidationError("A personal Card must keep its workspace owner")
    start = iso_date(data.get("anchorDate"), "anchorDate")
    end = iso_date(data.get("endDate"), "endDate", nullable=True)
    if end is None and any(definition.get("anchor") == "end" for definition in template.task_definitions):
        raise CardValidationError(
            "Template anchors Tasks to the END date: endDate is required", code="missing-end-date"
        )
    _validate_workflow_selection(data)
    groups = optional_groups(template.task_definitions, data.get("optionalGroups"))
    counts = card_counts(template.workflow.get("countFields", []), data.get("counts"))
    definitions = expand_task_definitions(template.task_definitions, groups, counts)
    snapshot = card_template_snapshot(template, definitions)
    metadata = _card_metadata(data, snapshot)
    metadata.update(selectedOptionalGroups=groups, counts=counts)
    card = Card.objects.create(
        owner=owner, company=company, title=_card_title(data, template), description=text(data.get("description") or "", "description", limit=20_000),
        template=template, template_version=template.version, template_snapshot=snapshot,
        anchor_date=start, end_date=end, stage=_active_stage(data.get("stage", Card.Stage.PREPARATION)), metadata=metadata,
    )
    _create_template_tasks(card, _snapshot_parts(template, card, definitions))
    return card


@transaction.atomic
def update_card(card, data, *, user=None):
    object_value(data, "Card")
    card = _locked(Card, card.pk, "Card")
    _require_card_admin(card, user, "Editing this Card")
    _check_version(card, data, "Card")
    _reject_system_fields(data, (
        "status", "taskCount", "openTaskCount", "completedAt", "completedBy",
        "activeStageBeforeCompletion", "selectedOptionalGroups", "counts", "templateId", "templateVersion",
    ))
    if "title" in data:
        card.title = text(data["title"], "title", required=True, limit=180)
    if "description" in data:
        card.description = text(data["description"] or "", "description", limit=20_000)
    if "anchorDate" in data:
        card.anchor_date = iso_date(data["anchorDate"], "anchorDate", nullable=True)
    if "endDate" in data:
        card.end_date = iso_date(data["endDate"], "endDate", nullable=True)
    if "stage" in data:
        if card.status == Card.Status.ARCHIVED:
            raise CardValidationError("stage is system-owned while a Card is completed")
        card.stage = _active_stage(data["stage"])
    if "ownerId" in data:
        if user is None:
            raise CardValidationError("Changing a Card owner requires an admin", status=403, code="card_admin_required")
        owner = _scoped_user(user, card.company, data["ownerId"], "ownerId")
        if (owner.pk if owner else None) != card.owner_id and not _owner_access(user, card.company):
            raise CardValidationError("Changing a Card owner requires an admin", status=403, code="card_admin_required")
        if card.company is None and owner is None:
            raise CardValidationError("A personal Card must keep its workspace owner")
        card.owner = owner
    card.metadata = _card_metadata(data, card.template_snapshot, card.metadata)
    _bump_card(card)
    return card


@transaction.atomic
def card_action(card, action, data, *, user=None):
    card = _locked(Card, card.pk, "Card")
    _require_card_admin(card, user, "Administering this Card")
    _check_version(card, data, "Card")
    transitions = {"park": (Card.Status.ACTIVE, Card.Status.PARKED), "resume": (Card.Status.PARKED, Card.Status.ACTIVE)}
    if action not in transitions:
        raise CardValidationError(f"Unknown Card action: {action}")
    before, after = transitions[action]
    if card.status != before:
        raise CardValidationError(
            f"Cannot {action} a {card.status} Card", status=409, code="card_status_conflict"
        )
    card.status = after
    _bump_card(card)
    return card


@transaction.atomic
def delete_card(card, data, *, user):
    card = _locked(Card, card.pk, "Card")
    _check_version(card, data, "Card")
    if not _owner_access(user, card.company):
        raise CardValidationError("Deleting a Card requires an admin", status=403, code="card_admin_required")
    if card.company_id is None:
        links = Task.objects.filter(company__isnull=True, owner_id=card.owner_id, workflow__linkedCardId=card.pk)
    else:
        links = Task.objects.filter(company_id=card.company_id, workflow__linkedCardId=card.pk)
    for task in links.exclude(card=card).select_for_update().order_by("pk"):
        task.workflow.pop("linkedCardId", None)
        task.version += 1
        task.save(update_fields=["workflow", "version"])
    card.delete()


def _bump_card(card):
    card.version += 1
    card.save()


def _aggregate(card, *, user=None, stage_hint=None, link_update=None):
    """Archive or reactivate by open Task count, ported from taskCardLifecycle.ts."""
    counts = Counter(card.tasks.values_list("status", flat=True))
    should_complete = bool(counts) and not any(counts[status] for status in OPEN_STATUSES)
    if link_update:
        name, url_value = link_update
        links = card.metadata.setdefault("cardLinks", [])
        if any(link["name"] == name for link in links):
            for link in links:
                if link["name"] == name:
                    link["url"] = url_value
        else:
            links.append({"name": name, "url": url_value})
    if card.status in (Card.Status.ACTIVE, Card.Status.PARKED) and should_complete:
        card.prior_stage = card.stage
        card.stage = Card.Stage.DONE
        card.status = Card.Status.ARCHIVED
        card.completed_at = timezone.now()
        card.completed_by = user
    elif card.status == Card.Status.ARCHIVED and not should_complete:
        card.stage = card.prior_stage or Card.Stage.PREPARATION
        card.status = Card.Status.ACTIVE
        card.prior_stage = ""
        card.completed_at = None
        card.completed_by = None
    elif card.status == Card.Status.ACTIVE and stage_hint in ACTIVE_STAGES:
        if ACTIVE_STAGES.index(stage_hint) > ACTIVE_STAGES.index(card.stage):
            card.stage = stage_hint
    _bump_card(card)


def _iso(value):
    return value.isoformat() if value is not None else None


def serialize_card(card, tasks=None):
    counts = Counter(task.status for task in tasks) if tasks is not None else Counter(card.tasks.values_list("status", flat=True))
    return {
        **deepcopy(card.metadata),
        "id": card.pk, "version": card.version, "title": card.title, "description": card.description,
        "templateId": card.template_id, "templateVersion": card.template_version,
        "templateDefinitionSnapshot": deepcopy(card.template_snapshot),
        "anchorDate": _iso(card.anchor_date), "endDate": _iso(card.end_date),
        "stage": card.stage, "status": card.status,
        "taskCount": sum(counts.values()), "openTaskCount": sum(counts[status] for status in OPEN_STATUSES),
        "ownerId": card.owner_id,
        "createdAt": _iso(card.created_at), "updatedAt": _iso(card.updated_at),
        "completedAt": _iso(card.completed_at),
        "completedBy": (str(card.completed_by_id or "system:task-lifecycle") if card.completed_at else None),
        **({"activeStageBeforeCompletion": card.prior_stage} if card.prior_stage else {}),
    }


def card_tasks(card):
    attachments = TaskAttachment.objects.defer("content").annotate(content_bytes=Length("content")).order_by("pk")
    return card.tasks.order_by("position", "pk").prefetch_related("depends_on", Prefetch("attachments", queryset=attachments))


def serialize_task(task, *, prerequisites=None):
    dependencies = list(task.depends_on.all()) if prerequisites is None else prerequisites
    cached = getattr(task, "_prefetched_objects_cache", {})
    attachments = cached.get("attachments")
    if attachments is None:
        attachments = task.attachments.defer("content").annotate(content_bytes=Length("content")).order_by("pk")
    status = task.status if task.card_id is not None else "done" if task.completed else task.status
    return {
        "taskHistory": [], **deepcopy(task.workflow),
        "id": task.pk, "cardId": task.card_id, "version": task.version,
        "title": task.title, "description": task.title, "date": _iso(task.due_on),
        "instructions": task.instructions, "status": status, "completed": task.completed,
        "assigneeId": task.assignee_id, "templateId": task.template_id,
        "templateTaskRef": task.definition_ref or None,
        "templateTaskOrder": task.position if task.definition_ref else None,
        "templateOffsetDays": task.definition_snapshot.get("templateOffsetDays"),
        "templateAnchor": task.definition_snapshot.get("templateAnchor"),
        "templateDefinitionSnapshot": deepcopy(task.definition_snapshot),
        "dependsOn": [item.pk for item in dependencies],
        "prerequisites": [
            {"id": item.pk, "description": item.title, "status": item.status, "date": _iso(item.due_on)}
            for item in dependencies
        ],
        "blocked": any(item.status in OPEN_STATUSES for item in dependencies),
        "attachments": [serialize_attachment(attachment) for attachment in attachments],
    }


def _locked_task_pair(task, linked_card_id=None):
    card_ids = {pk for pk in (task.card_id, linked_card_id) if pk is not None}
    locked_cards = {pk: _locked(Card, pk, "Card") for pk in sorted(card_ids)}
    card = locked_cards.get(task.card_id)
    task = _locked(Task, task.pk, "Task")
    if task.card_id != (card.pk if card else None):
        raise CardValidationError("Task changed Cards. Review the current version and retry.", status=409, code="task_version_conflict")
    return card, task


def _dependencies(task, value):
    values = [] if value is None else list_value(value, "dependsOn", limit=100)
    ids = [record_id(item, "dependsOn") for item in values]
    if len(set(ids)) != len(ids):
        raise CardValidationError("dependsOn lists a Task more than once", code="duplicate-dependency")
    if task.pk in ids:
        raise CardValidationError("A Task cannot depend on itself", code="self-dependency")
    if ids and not task.card_id:
        raise CardValidationError("Only a Task on a Card can depend on other Tasks", code="dependencies-require-card")
    if task.pk and task.status == Task.Status.DONE and set(ids) != set(task.depends_on.values_list("pk", flat=True)):
        raise CardValidationError(
            "A completed Task keeps its prerequisites; reopen it before changing them",
            code="dependencies-locked", status=409,
        )
    tasks = list(task.card.tasks.prefetch_related("depends_on")) if task.card_id else []
    by_id = {item.pk: item for item in tasks}
    for task_id in ids:
        if task_id not in by_id:
            raise CardValidationError("Prerequisite Tasks must belong to this Card", code="cross-card-dependency")
    edges = {item.pk: [target.pk for target in item.depends_on.all()] for item in tasks}
    edges[task.pk] = ids
    if find_cycle(edges):
        raise CardValidationError("Task dependencies form a cycle", code="cyclic-dependency")
    return [by_id[pk] for pk in ids]


def _validate_reopen(task):
    dependent = task.dependents.filter(status=Task.Status.DONE).first()
    if dependent:
        raise CardValidationError(
            f'Cannot reopen "{task.title}": completed "{dependent.title}" depends on it',
            status=409, code="prerequisite-of-completed-task",
        )


def _read_follow_up(value, name):
    if isinstance(value, str) and "T" in value:
        try:
            moment = parse_datetime(value)
        except ValueError:
            moment = None
        if moment and timezone.is_aware(moment):
            return moment.isoformat()
    return iso_date(value, name).isoformat()


def _task_fields(task, data, user):
    if "description" in data or "title" in data:
        task.title = text(data.get("description", data.get("title")), "description", required=True, limit=180)
    if "date" in data or "due_on" in data:
        task.due_on = iso_date(data.get("date", data.get("due_on")), "date", nullable=task.card_id is None)
    if "assigneeId" in data:
        requested = data["assigneeId"]
        assignee = user if task.pk is None and requested is None else _scoped_user(
            user or task.owner, task.company, requested, "assigneeId"
        )
        if (assignee.pk if assignee else None) != task.assignee_id:
            if user is None or not _owner_access(user, task.company):
                message = (
                    "Changing a Task assignee requires an admin" if task.pk is not None
                    else "Assigning a Task to another teammate requires an admin"
                )
                raise CardValidationError(message, status=403, code="task_assignment_admin_required")
        task.assignee = assignee
    if "instructions" in data:
        task.instructions = text(data["instructions"], "instructions", limit=20_000)
    if "comment" in data:
        task.workflow["comment"] = text(data["comment"] or "", "comment", limit=20_000)
    if "externalStatus" in data:
        task.workflow["externalStatus"] = text(data["externalStatus"] or "", "externalStatus", limit=180)
    if "link" in data:
        task.workflow["link"] = url(data["link"] or "", "link")
    if "checklistItems" in data:
        if task.pk and task.status not in OPEN_STATUSES:
            raise CardValidationError("Reopen or unskip the Task before changing its checklist")
        task.workflow["checklistItems"] = checklist_items(data["checklistItems"])
    task.workflow.update(step_metadata({key: value for key, value in data.items() if key != "instructions"}))


def _history(task, action, actor=None, **details):
    entry = {
        "id": uuid4().hex,
        "action": action,
        "createdAt": timezone.now().isoformat(),
        **({"taskId": task.pk} if task.pk else {}),
        **({"cardId": task.card_id} if task.card_id else {}),
        **({"actorId": str(actor.pk)} if actor else {}),
        **details,
    }
    task.workflow.setdefault("taskHistory", []).append(entry)


def _require_state(task, statuses, explanation):
    if task.status not in statuses:
        raise CardValidationError(explanation)


def _clear_workflow(task, *keys):
    for key in keys:
        task.workflow.pop(key, None)


def _note(task, user, value):
    note = text(value, "note", required=True, limit=500)
    task.workflow.setdefault("notesLog", []).append({
        "id": uuid4().hex, "text": note, "createdAt": timezone.now().isoformat(),
        **({"authorId": str(user.pk)} if user else {}),
    })
    return note


def _card_links(card):
    links = {}
    for link in card.metadata.get("cardLinks", []) if card else []:
        links.setdefault(link["name"].strip().lower(), link)
    return links


def _validate_completion(task, card, data, dependencies):
    force = boolean(data["force"], "force") if "force" in data else False
    reason = text(data.get("reason", ""), "reason", limit=500)
    if force != bool(reason):
        raise CardValidationError("--force requires a non-empty --reason" if force else "--reason requires --force")
    items = task.workflow.get("checklistItems", [])
    checked = sum(item["checked"] for item in items)
    if checked < len(items) and not force:
        raise CardValidationError(
            f"Cannot mark Task as done: {checked}/{len(items)} checklist items are complete. "
            "Check the remaining items or use --force --reason to override."
        )
    blocked_by = [item.title for item in dependencies if item.status in OPEN_STATUSES]
    if blocked_by:
        raise CardValidationError(
            f'Cannot complete "{task.title}": unresolved prerequisites: {", ".join(blocked_by)}',
            status=409, code="unresolved-prerequisites",
        )
    named_url = task.workflow.get("requiredLinkName")
    card_links = _card_links(card)
    named_key = named_url.strip().lower() if named_url else ""
    matching_slot = card_links.get(named_key, {})
    link = task.workflow.get("link") or matching_slot.get("url")
    if named_url and not link:
        raise CardValidationError(f"Cannot mark task as done: required link '{named_url}' is not filled")
    if link:
        task.workflow["link"] = link
    if task.workflow.get("requiresFile") and not task.attachments.exists():
        raise CardValidationError("Cannot mark task as done: required file has not been uploaded")
    if task.workflow.get("linkCard") and not task.workflow.get("linkedCardId"):
        raise CardValidationError("Cannot mark task as done: a linked Card is required", code="linked-card-required")
    validation = task.workflow.get("validation")
    if isinstance(validation, dict) and isinstance(validation.get("requiredCardLinks"), list):
        for name in validation["requiredCardLinks"]:
            if not isinstance(name, str) or not name.strip():
                continue
            key = name.strip().lower()
            if not card_links.get(key, {}).get("url") and not (key == named_key and link):
                raise CardValidationError(f"Cannot mark task as done: required card link '{name}' is not filled")
    proof = task.workflow.get("proofRequirement", {})
    kind = proof.get("type")
    if proof.get("required", True):
        available = {
            "url": bool(link), "comment": bool(task.workflow.get("comment") or task.workflow.get("notesLog")),
            "external-status": bool(task.workflow.get("externalStatus")),
        }
        if kind in ("file", "artifact"):
            available[kind] = task.attachments.exists()
        if kind in available and not available[kind]:
            label = f" ({proof['label']})" if proof.get("label") else ""
            raise CardValidationError(f"Cannot mark task as done: required {kind} proof{label} is missing")
    return (matching_slot.get("name", named_url), link) if card and named_url and link else None


def _set_completed(task, card, data, user, dependencies, *, resolving=False):
    link_update = _validate_completion(task, card, data, dependencies)
    task.status = Task.Status.DONE
    task.workflow["completedAt"] = timezone.now().isoformat()
    task.workflow["completedBy"] = str(user.pk) if user else "system"
    _clear_workflow(task, "waitingFor", "followUpAt", "followUpChannel")
    note = data.get("note")
    if note:
        _note(task, user, note)
    reason = data.get("reason")
    open_count = sum(not item["checked"] for item in task.workflow.get("checklistItems", []))
    if open_count and data.get("force") and reason:
        note = f"Forced completion with {open_count} checklist items open: {reason.strip()}"
    _history(task, "resolved" if resolving else "completed", user, **({"note": note} if note else {}))
    return link_update


def _save_task(task):
    task.version += 1
    task.completed = task.status == Task.Status.DONE
    task.save()


@transaction.atomic
def create_card_task(card, user, data):
    card = _locked(Card, card.pk, "Card")
    _check_version(card, data, "Card", required=False)
    position = card.tasks.aggregate(last=Max("position"))["last"]
    task = Task(owner=user, company=card.company, card=card, assignee=user, position=0 if position is None else position + 1)
    task.workflow["source"] = "manual"
    task.due_on = card.anchor_date or timezone.localdate()
    _task_fields(task, data, user)
    if not task.title:
        raise CardValidationError("Missing required field: description")
    dependencies = _dependencies(task, data.get("dependsOn"))
    requested = data.get("status", Task.Status.TODO)
    link_update = None
    if requested == Task.Status.WAITING:
        _set_waiting(task, data, user)
    elif requested == Task.Status.DONE:
        link_update = _set_completed(task, card, data, user, dependencies)
    elif requested != Task.Status.TODO:
        raise CardValidationError("New Tasks must be todo, waiting, or done")
    task.completed = task.status == Task.Status.DONE
    task.save()
    _replace_dependencies(task, dependencies)
    _aggregate(card, user=user, link_update=link_update)
    return task


@transaction.atomic
def update_card_task(task, data, *, user=None):
    card, task = _locked_task_pair(task)
    _check_version(task, data, "Task")
    old_status = task.status
    old_dependencies = list(task.depends_on.all())
    dependencies = _dependencies(task, data["dependsOn"]) if "dependsOn" in data else old_dependencies
    if old_status == Task.Status.SKIPPED and any(key in data for key in ("status", "completed", "waitingFor", "followUpAt")):
        raise CardValidationError("A skipped Task keeps its status and has no follow-up; unskip it first")
    _task_fields(task, data, user)
    desired = data.get("status", task.status)
    if "completed" in data:
        desired = Task.Status.DONE if boolean(data["completed"], "completed") else Task.Status.TODO
    link_update = None
    if desired != old_status:
        if old_status == Task.Status.WAITING:
            raise CardValidationError("Waiting tasks must use a follow-up action before changing status")
        if desired == Task.Status.DONE:
            link_update = _set_completed(task, card, data, user, dependencies)
        elif desired == Task.Status.TODO and old_status == Task.Status.DONE:
            _reopen_task(task, user)
        else:
            raise CardValidationError("Use the appropriate Task action to move it to this status")
    elif desired == Task.Status.DONE and {"link", "requiredLinkName"}.intersection(data):
        link_update = _validate_completion(task, card, data, dependencies)
    _save_task(task)
    edges_changed = {item.pk for item in dependencies} != {item.pk for item in old_dependencies}
    if "dependsOn" in data and edges_changed:
        _replace_dependencies(task, dependencies)
    if card and (desired != old_status or edges_changed or link_update):
        hint = task.workflow.get("stageOnComplete") if desired == Task.Status.DONE and old_status in OPEN_STATUSES and task.definition_ref else None
        _aggregate(card, user=user, stage_hint=hint, link_update=link_update)
    return task


def _reopen_task(task, user):
    _validate_reopen(task)
    was_skipped = task.status == Task.Status.SKIPPED
    task.status = Task.Status.TODO
    _clear_workflow(task, "completedAt", "completedBy", "skipReason", "skippedAt", "skippedBy", "templateRetiredReason", "templateRetiredAt")
    _history(task, "unskipped" if was_skipped else "reopened", user)


def _set_waiting(task, data, user):
    _require_state(task, OPEN_STATUSES, "Completed or skipped tasks must be reopened before marking waiting")
    waiting_for = text(data.get("waitingFor"), "waitingFor", required=True, limit=160)
    follow_up = _read_follow_up(data.get("followUpAt"), "followUpAt")
    channel = text(data.get("channel", data.get("followUpChannel")), "channel", required=True, limit=60)
    note = text(data.get("note", data.get("comment")), "note", required=True, limit=500)
    task.status = Task.Status.WAITING
    task.workflow.update(waitingFor=waiting_for, followUpAt=follow_up, followUpChannel=channel)
    _history(task, "waiting-started", user, waitingFor=waiting_for, followUpAt=follow_up, channel=channel, note=note)


def _adjust_checklist(task, action, data, user):
    _require_state(task, OPEN_STATUSES, "Reopen or unskip the Task before changing its checklist")
    item_id = text(data.get("itemId"), "itemId", required=True, limit=120)
    item = next((entry for entry in task.workflow.get("checklistItems", []) if entry["id"] == item_id), None)
    if item is None:
        raise CardValidationError(f"Checklist item {item_id} not found", status=404, code="checklist_item_not_found")
    checked = action == "checklist-check"
    if item["checked"] == checked:
        raise CardValidationError(f"Checklist item is already {'checked' if checked else 'unchecked'}")
    for field in ("checkedAt", "checkedBy", "link", "note"):
        item.pop(field, None)
    item["checked"] = checked
    if checked:
        item["checkedAt"] = timezone.now().isoformat()
        if user:
            item["checkedBy"] = str(user.pk)
        if data.get("link"):
            item["link"] = url(data["link"], "link", required=True)
        if data.get("note"):
            item["note"] = text(data["note"], "note", required=True, limit=500)
    _history(task, "checklist-item-checked" if checked else "checklist-item-unchecked", user, checklistItemId=item_id)


def _reschedule(task, data, user):
    value = data.get("date", data.get("to"))
    planned = iso_date(value, "date")
    old = task.due_on
    if old == planned:
        return
    task.due_on = planned
    _history(task, "scheduled", user, date=_iso(planned), previousDate=_iso(old))
    if not task.card_id or old is None:
        return
    delta = (planned - old).days
    children = defaultdict(list)
    for sibling in task.card.tasks.prefetch_related("depends_on"):
        for parent in sibling.depends_on.all():
            children[parent.pk].append(sibling)
    seen = {task.pk}
    queue = deque([task.pk])
    while queue:
        for dependent in children[queue.popleft()]:
            if dependent.pk in seen:
                continue
            seen.add(dependent.pk)
            queue.append(dependent.pk)
            if dependent.due_on and dependent.status in OPEN_STATUSES:
                before = dependent.due_on
                dependent.due_on = date_from_offset(before, delta)
                _history(dependent, "scheduled", user, previousDate=_iso(before), date=_iso(dependent.due_on))
                _save_task(dependent)


@transaction.atomic
def task_action(task, action, data, *, user=None):
    target_id = data.get("cardId") if action == "link-card" else None
    if target_id is not None:
        target_id = record_id(target_id, "cardId")
        # Check scope before taking both Card locks. Taking locks in a stable
        # order also fences unlink/cascade races when two Cards refer to each other.
        if not work_records(Card, user or task.owner, task.company).filter(pk=target_id).exists():
            raise CardValidationError("Linked Card not found", status=404, code="card_not_found")
    card, task = _locked_task_pair(task, linked_card_id=target_id)
    _check_version(task, data, "Task")
    before = task.status
    link_update = None
    if action in ("complete", "resolve-done"):
        _require_state(
            task, (Task.Status.WAITING,) if action == "resolve-done" else (Task.Status.TODO,),
            "Waiting Tasks must use Resolve as done; completed or skipped Tasks must be reopened",
        )
        _task_fields(task, {key: value for key, value in data.items() if key in ("link", "comment", "externalStatus")}, user)
        link_update = _set_completed(task, card, data, user, task.depends_on.all(), resolving=action == "resolve-done")
    elif action in ("reopen", "unskip"):
        _require_state(task, (Task.Status.DONE,) if action == "reopen" else (Task.Status.SKIPPED,), "Task is not in the requested resolved state")
        _reopen_task(task, user)
    elif action == "skip":
        _require_state(task, OPEN_STATUSES, "Only an open Task can be skipped")
        reason = text(data.get("reason"), "reason", required=True, limit=500)
        task.status = Task.Status.SKIPPED
        task.workflow.update(skipReason=reason, skippedAt=timezone.now().isoformat(), skippedBy=str(user.pk) if user else "system")
        _clear_workflow(task, "waitingFor", "followUpAt", "followUpChannel")
        _history(task, "skipped", user, note=reason)
    elif action in ("checklist-check", "checklist-uncheck"):
        _adjust_checklist(task, action, data, user)
    elif action == "mark-waiting":
        _set_waiting(task, data, user)
    elif action in ("unblock", "unblocked", "response-received"):
        _require_state(task, (Task.Status.WAITING,), "Task must be waiting before it can be unblocked")
        note = text(data.get("note"), "note", required=True, limit=500)
        task.status = Task.Status.TODO
        _clear_workflow(task, "waitingFor", "followUpAt", "followUpChannel")
        _history(task, "response-received" if action == "response-received" else "unblocked", user, note=note)
    elif action == "follow-up-sent":
        _require_state(task, (Task.Status.WAITING,), "Task must be waiting before recording a follow-up")
        follow_up = _read_follow_up(data.get("nextFollowUpAt", data.get("followUpAt")), "nextFollowUpAt")
        channel = text(data.get("channel"), "channel", required=True, limit=60)
        note = text(data.get("note"), "note", required=True, limit=500)
        task.workflow.update(followUpAt=follow_up, followUpChannel=channel)
        _history(task, "follow-up-sent", user, followUpAt=follow_up, channel=channel, note=note)
    elif action in ("snooze", "unsnooze"):
        _require_state(task, OPEN_STATUSES, "Completed or skipped Tasks cannot be snoozed")
        if action == "snooze":
            until = iso_date(data.get("snoozedUntil"), "snoozedUntil").isoformat()
            reason = text(data.get("reason"), "reason", required=True, limit=500)
            task.workflow.update(snoozedUntil=until, snoozeReason=reason)
            _history(task, "snoozed", user, note=reason, followUpAt=until)
        elif task.workflow.get("snoozedUntil"):
            _clear_workflow(task, "snoozedUntil", "snoozeReason")
            _history(task, "unsnoozed", user)
        else:
            raise CardValidationError("Task is not snoozed")
    elif action == "add-note":
        note = _note(task, user, data.get("note"))
        _history(task, "noted", user, note=note)
    elif action in ("schedule", "reschedule"):
        _reschedule(task, data, user)
    elif action == "link-card":
        if card is None:
            raise CardValidationError("Only Tasks on a Card can link another Card")
        if data.get("cardId") is None:
            _clear_workflow(task, "linkedCardId")
        else:
            target = work_records(Card, user or task.owner, card.company).filter(pk=target_id).first()
            if target is None:
                raise CardValidationError("Linked Card not found", status=404, code="card_not_found")
            if target.pk == card.pk:
                raise CardValidationError("A Task cannot link its own Card")
            kind = task.workflow.get("linkCard", {}).get("templateType")
            if kind and kind != target.template.kind:
                raise CardValidationError(f"Linked Card must use a Template of type '{kind}'")
            task.workflow["linkedCardId"] = target.pk
        _history(task, "card-linked" if task.workflow.get("linkedCardId") else "card-unlinked", user)
    else:
        raise CardValidationError(f"Unknown Task action: {action}")
    _save_task(task)
    if card and (before != task.status or link_update):
        hint = task.workflow.get("stageOnComplete") if task.status == Task.Status.DONE and before in OPEN_STATUSES and task.definition_ref else None
        _aggregate(card, user=user, stage_hint=hint, link_update=link_update)
    return task


@transaction.atomic
def delete_card_task(task, data, *, user=None):
    card, task = _locked_task_pair(task)
    _check_version(task, data, "Task")
    dependent = task.dependents.first()
    if dependent:
        raise CardValidationError(
            f'Cannot delete "{task.title}": "{dependent.title}" depends on it. Remove the dependency first',
            status=409, code="has-dependents",
        )
    task.delete()
    if card:
        _aggregate(card, user=user)


@transaction.atomic
def redate_card_tasks(card, data, *, user=None):
    """Align the Card's open start-anchored Template Tasks to the current date."""
    card = _locked(Card, card.pk, "Card")
    _check_version(card, data, "Card", required=False)
    dry_run = boolean(data.get("dryRun", False), "dryRun")
    if card.anchor_date is None:
        raise CardValidationError("Card has no anchorDate to re-date Tasks from.")
    changes = []
    for task in card.tasks.filter(status__in=OPEN_STATUSES).exclude(definition_ref="").order_by("position", "pk"):
        snapshot = task.definition_snapshot
        offset = snapshot.get("templateOffsetDays")
        if type(offset) is not int or snapshot.get("templateAnchor") == "end":
            continue
        target = date_from_offset(card.anchor_date, offset)
        if target == task.due_on:
            continue
        old_date = _iso(task.due_on)
        changes.append({
            "taskId": task.pk, "description": task.title, "status": task.status,
            "templateTaskRef": task.definition_ref, "templateOffsetDays": offset, "from": old_date, "to": _iso(target),
        })
        if not dry_run:
            task.due_on = target
            snapshot["date"] = _iso(target)
            note = data.get("reason") or f"Re-dated to Card anchor {card.anchor_date} ({offset:+}d): {old_date} -> {target}"
            _history(task, "scheduled", user, note=text(note, "reason", limit=500))
            _save_task(task)
    return {
        "cardId": card.pk, "anchorDate": _iso(card.anchor_date), "dryRun": dry_run,
        "changes": changes, "updatedCount": 0 if dry_run else len(changes),
    }


@transaction.atomic
def add_task_attachment(task, filename, content_type, content, data, *, user=None):
    _, task = _locked_task_pair(task)
    _check_version(task, data, "Task")
    filename = text(filename, "filename", required=True, limit=255).replace("\\", "/").rsplit("/", 1)[-1]
    if filename in ("", ".", "..") or re.search(r"[\x00-\x1f\x7f]", filename):
        raise CardValidationError("Invalid filename")
    mime = text(content_type or "application/octet-stream", "contentType", limit=128)
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.+_-]*/[a-zA-Z0-9][a-zA-Z0-9.+_-]*", mime):
        raise CardValidationError("Invalid content type")
    if not isinstance(content, bytes) or not 1 <= len(content) <= MAX_ATTACHMENT_BYTES:
        raise CardValidationError("Attachment must contain 1 byte to 10 MiB", status=413, code="attachment_too_large")
    attachment = TaskAttachment.objects.create(task=task, filename=filename, content_type=mime, content=content)
    _history(task, "file-added", user, attachmentId=attachment.pk)
    _save_task(task)
    return attachment


@transaction.atomic
def delete_task_attachment(task, attachment_id, data, *, user=None):
    _, task = _locked_task_pair(task)
    _check_version(task, data, "Task")
    attachment = task.attachments.filter(pk=record_id(attachment_id, "attachmentId")).first()
    if attachment is None:
        raise CardValidationError("Attachment not found", status=404, code="attachment_not_found")
    proof = task.workflow.get("proofRequirement", {})
    if task.status == Task.Status.DONE and (
        task.workflow.get("requiresFile") or proof.get("type") in ("file", "artifact") and proof.get("required", True)
    ) and not task.attachments.exclude(pk=attachment.pk).exists():
        raise CardValidationError("Reopen the Task before removing its required evidence", status=409)
    _history(task, "file-removed", user, attachmentId=attachment.pk)
    attachment.delete()
    _save_task(task)


def serialize_attachment(attachment):
    size = getattr(attachment, "content_bytes", None)
    return {
        "id": attachment.pk, "filename": attachment.filename, "contentType": attachment.content_type,
        "size": len(attachment.content) if size is None else size, "createdAt": _iso(attachment.created_at),
    }


def _field_changes(fields, current, previous, target):
    changes = []
    for field in dict.fromkeys(fields):
        before = current.get(field)
        source = previous.get(field)
        after = target.get(field)
        if field == "assigneeId" and after is None:
            continue
        if source != after:
            changes.append({"field": field, "before": before, "after": after, "operatorOverride": before != source})
    return changes


def _actual_projection(task):
    return {
        **task.workflow,
        "description": task.title,
        "date": _iso(task.due_on),
        "instructions": task.instructions,
        "assigneeId": task.assignee_id,
        "templateTaskOrder": task.position,
        "templateAnchor": task.definition_snapshot.get("templateAnchor"),
        "templateOffsetDays": task.definition_snapshot.get("templateOffsetDays"),
        "dependsOnRefs": [item.definition_ref or f"task:{item.pk}" for item in task.depends_on.all()],
    }


def _update_token(card, template, tasks, groups, counts):
    body = {
        "card": [card.pk, card.version], "template": [template.pk, template.version],
        "tasks": sorted((task.pk, task.version) for task in tasks),
        "selectedGroups": groups, "counts": counts,
    }
    return hashlib.sha256(json.dumps(body, separators=(",", ":"), sort_keys=True).encode()).hexdigest()


def _repeat_retention(definitions, counts, tasks):
    repeated = {definition["refId"]: definition["repeat"]["countField"] for definition in definitions if definition.get("repeat")}
    retained = defaultdict(set)
    for task in tasks:
        match = INSTANCE_REF.fullmatch(task.definition_ref)
        if match and (task.status == Task.Status.DONE or task.workflow.get("linkedCardId")):
            field = repeated.get(match[1])
            index = int(match[2])
            if field and index > counts.get(field, 0):
                retained[field].add(index)
    return repeated, retained


def _invalid_update(message, code="invalid-template-update"):
    return CardValidationError(message, status=409, code=code)


def _template_update_plan(card, template, tasks, data):
    if card.anchor_date is None:
        raise _invalid_update("Template Card has no anchor date")
    _validate_workflow_selection(data)
    saved_groups = sorted(card.metadata.get("selectedOptionalGroups", []))
    saved_counts = card.metadata.get("counts", {})
    groups = sorted(optional_groups(template.task_definitions, data.get("optionalGroups"), current=saved_groups))
    counts = card_counts(template.workflow.get("countFields", []), data.get("counts"), saved_counts)
    by_ref = {task.definition_ref: task for task in tasks if task.definition_ref}
    repeated, retained = _repeat_retention(template.task_definitions, counts, by_ref.values())
    definitions = expand_task_definitions(template.task_definitions, groups, counts, retained)
    target = _snapshot_parts(template, card, definitions)
    card_snapshot = card_template_snapshot(template, definitions)
    card_fields = ("tags", "sourceDocIds", "references", "cardLinkDefinitions", "icon", "phases")
    current = {
        **card.metadata,
        "cardLinkDefinitions": [{"name": link["name"]} for link in card.metadata.get("cardLinks", [])],
    }
    card_changes = _field_changes(card_fields, current, card.template_snapshot, card_snapshot)
    changes, actions = [], []
    labels = Counter(snapshot["description"].casefold() for snapshot in target.values())
    known = set(card.template_snapshot.get("taskRefs", []))
    chosen = set()
    retained_source = card.template_version == template.version

    def add_action(action, ref, task=None, snapshot=None, fields=(), reason=""):
        changed_fields = [item["field"] for item in fields]
        actions.append((action, ref, task, snapshot, changed_fields))
        preview = {
            "action": action, "taskRef": ref, "changes": list(fields),
            "operatorOverrideFields": [item["field"] for item in fields if item["operatorOverride"]],
        }
        if task:
            preview.update(taskId=task.pk, currentLabel=task.title)
        if snapshot:
            preview["targetLabel"] = snapshot["description"]
        if reason:
            preview["reason"] = reason
        changes.append(preview)

    for ref, snapshot in target.items():
        task = by_ref.get(ref)
        label = snapshot["description"].casefold()
        if task is None and ref in known:
            continue  # Work previously removed deliberately stays removed.
        if task is None:
            manual = [item for item in tasks if not item.definition_ref and item.title.casefold() == label and item.pk not in chosen]
            if manual:
                first = manual[0]
                if len(manual) == 1 and labels[label] == 1 and first.status in OPEN_STATUSES:
                    chosen.add(first.pk)
                    add_action("adopt", ref, first, snapshot)
                else:
                    add_action("conflict", ref, first, snapshot, reason="Matching manual work is resolved or ambiguous; resolve it before applying")
                continue
            candidates = [
                candidate for previous_ref, candidate in by_ref.items()
                if previous_ref not in target and candidate.pk not in chosen and candidate.title.casefold() == label
                and not (INSTANCE_REF.fullmatch(previous_ref) and INSTANCE_REF.fullmatch(previous_ref)[1] in repeated)
            ]
            live = [candidate for candidate in candidates if not candidate.workflow.get("templateRetiredReason")]
            if labels[label] == 1 and (len(live) == 1 or not live and len(candidates) == 1):
                task = (live or candidates)[0]
            else:
                add_action("add", ref, snapshot=snapshot)
                continue
        chosen.add(task.pk)
        retired = task.workflow.get("templateRetiredReason")
        if retired and retained_source and task.definition_ref == ref and groups == saved_groups:
            continue
        fields = _field_changes(PROJECTED_FIELDS, _actual_projection(task), task.definition_snapshot, snapshot)
        restore = retired == "removed" and task.status == Task.Status.SKIPPED and task.workflow.get("skippedAt") == task.workflow.get("templateRetiredAt")
        renamed = task.definition_ref != ref
        if restore:
            action = "restore"
        elif renamed and (not fields or task.status not in OPEN_STATUSES):
            action = "adopt"
            fields = []
        elif not fields and task.workflow.get("templateVersion") == template.version and not retired:
            continue
        elif not fields:
            action = "refresh-provenance"
        elif task.status == Task.Status.DONE:
            action = "retain-completed"
        else:
            action = "update"
        add_action(action, ref, task, snapshot, fields)

    for ref, task in by_ref.items():
        if task.pk in chosen or ref in target or retained_source and task.workflow.get("templateRetiredReason"):
            continue
        match = INSTANCE_REF.fullmatch(ref)
        if match and match[1] in repeated:
            action = "remove"
        else:
            action = "skip-removed" if task.status in OPEN_STATUSES else "retain-completed"
        add_action(action, ref, task)

    removed = {task.pk for action, _, task, _, _ in actions if action == "remove"}
    edges = {
        task.pk: [dependency.pk for dependency in task.depends_on.all()]
        for task in tasks if task.pk not in removed
    }
    for task in tasks:
        if task.pk in edges and set(edges[task.pk]).intersection(removed):
            raise _invalid_update(f'Task "{task.title}" depends on a Task the lower count would remove; remove that dependency first')
    new_ids = {ref: task.pk for ref, task in by_ref.items() if task.pk not in removed}
    for action, ref, task, _, _ in actions:
        if action in ("add", "adopt", "update", "restore"):
            new_ids[ref] = task.pk if task else f"added:{ref}"
    for action, ref, task, snapshot, fields in actions:
        if action == "add" or action in ("update", "restore") and "dependsOnRefs" in fields:
            try:
                edges[new_ids[ref]] = [new_ids[dependency] for dependency in snapshot.get("dependsOnRefs", [])]
            except KeyError as error:
                raise _invalid_update(f"Template Task {ref} depends on missing Task {error.args[0]}") from None
    if find_cycle(edges):
        raise _invalid_update("Template update and existing Task dependencies would form a cycle")
    changed = card.template_version != template.version or groups != saved_groups or counts != saved_counts or card_changes or changes
    action_counts = Counter(change["action"] for change in changes)
    preview = {
        "cardId": card.pk, "cardVersion": card.version, "templateId": template.pk,
        "state": "update-available" if changed else "current", "sourceTemplateVersion": card.template_version,
        "targetTemplateVersion": template.version, "sourceRevision": None, "targetRevision": None,
        "previewToken": _update_token(card, template, tasks, groups, counts),
        "availableOptionalGroups": available_groups(template.task_definitions),
        "selectedOptionalGroups": saved_groups, "targetOptionalGroups": groups,
        "countFields": template.workflow.get("countFields", []), "currentCounts": saved_counts, "targetCounts": counts,
        "cardChanges": card_changes, "taskChanges": changes,
        "counts": {
            "cardFields": len(card_changes), "added": action_counts["add"], "updated": action_counts["update"] + action_counts["restore"],
            "skipped": action_counts["skip-removed"], "removed": action_counts["remove"],
            "retainedCompleted": action_counts["retain-completed"],
            "reordered": sum(any(field["field"] == "templateTaskOrder" for field in change["changes"]) for change in changes),
            "operatorOverrides": sum(change["operatorOverride"] for change in card_changes)
            + sum(len(change["operatorOverrideFields"]) for change in changes),
        },
    }
    return preview, card_snapshot, actions


def preview_template_update(card, data=None):
    """Describe the exact Task changes that applying the latest Template will make."""
    fresh = Card.objects.select_related("template").filter(pk=card.pk).first()
    if fresh is None:
        raise CardValidationError("Card not found", status=404, code="card_not_found")
    preview, _, _ = _template_update_plan(fresh, fresh.template, list(card_tasks(fresh)), data or {})
    return preview


def _projected_card_links(current, previous, target):
    from_names = {link["name"] for link in previous.get("cardLinkDefinitions", [])}
    to_names = {link["name"] for link in target.get("cardLinkDefinitions", [])}
    urls = {link["name"]: link["url"] for link in current}
    projected = [{"name": link["name"], "url": urls.get(link["name"], "")} for link in target.get("cardLinkDefinitions", [])]
    projected.extend(link for link in current if link["name"] not in to_names and (link["name"] not in from_names or link["url"]))
    return projected


def _update_existing_projection(task, snapshot, card, fields):
    task.title = snapshot["description"]
    task.due_on = iso_date(snapshot["date"], "date")
    task.position = snapshot["templateTaskOrder"]
    task.instructions = snapshot.get("instructions", card.template.instructions)
    if snapshot.get("assigneeId"):
        try:
            task.assignee = _scoped_user(card.owner, card.company, snapshot["assigneeId"], "assigneeId")
        except CardValidationError:
            pass
    for field in (*STEP_METADATA, "sourceDocIds"):
        if field == "instructions":
            continue
        if field in snapshot:
            task.workflow[field] = deepcopy(snapshot[field])
        else:
            task.workflow.pop(field, None)
    if "checklistItems" in fields:
        # Keep evidence for durable row IDs when just the definition text changes.
        existing = {item["id"]: item for item in task.workflow.get("checklistItems", [])}
        revised = []
        for definition in snapshot.get("checklistItems", []):
            prior = existing.get(definition["id"])
            if prior:
                revised.append({**definition, **{key: prior[key] for key in ("checked", "checkedAt", "checkedBy", "link", "note") if key in prior}})
            else:
                revised.append(deepcopy(definition))
        task.workflow["checklistItems"] = revised


def _applied_task(task, action, ref, snapshot, fields, card, user):
    if action in ("skip-removed", "retain-completed"):
        now = timezone.now().isoformat()
        if action == "skip-removed":
            task.status = Task.Status.SKIPPED
            task.workflow.update(skipReason="Task removed by reviewed Template update", skippedAt=now, skippedBy=str(user.pk) if user else "system")
            _clear_workflow(task, "waitingFor", "followUpAt", "followUpChannel")
        task.workflow.update(templateRetiredAt=now, templateRetiredReason="completed-modified" if snapshot else "removed")
        _history(task, "template-retired", user)
    else:
        task.template = card.template
        task.definition_ref = ref
        task.definition_snapshot = deepcopy(snapshot)
        task.workflow.update(source="template", templateVersion=card.template.version)
        if action in ("update", "restore"):
            _update_existing_projection(task, snapshot, card, fields)
        if action == "restore":
            task.status = Task.Status.TODO
            _clear_workflow(task, "skipReason", "skippedAt", "skippedBy")
            _history(task, "template-restored", user)
        _clear_workflow(task, "templateRetiredReason", "templateRetiredAt")
    _save_task(task)
    return task


@transaction.atomic
def apply_template_update(card, data, *, user=None):
    """Apply the exact reviewed version and selection. Replays are idempotent."""
    card = _locked(Card, card.pk, "Card")
    _require_card_admin(card, user, "Applying a Template update")
    template = _locked(TaskTemplate, card.template_id, "Template")
    card.template = template
    token = data.get("previewToken")
    if not isinstance(token, str) or not re.fullmatch(r"[a-f0-9]{64}", token):
        raise CardValidationError("previewToken must be a SHA-256 digest", code="invalid-preview-token")
    tasks = list(card_tasks(card))
    preview, snapshot, actions = _template_update_plan(card, template, tasks, data)
    audits = card.metadata.setdefault("templateUpdateHistory", [])
    prior = next((entry for entry in audits if entry["previewToken"] == token), None)
    if prior:
        return {
            "preview": preview, "card": serialize_card(card, tasks), "tasks": [serialize_task(task) for task in tasks],
            "auditEvent": prior, "applied": False, "idempotent": True,
        }
    if token != preview["previewToken"]:
        raise _invalid_update("The preview is stale. Review the current Card and Template and retry.", "template-update-conflict")
    if any(action == "conflict" for action, *_ in actions):
        raise _invalid_update("Matching manual work is resolved or ambiguous; resolve preview conflicts before applying", "template-update-conflict")
    if preview["state"] == "current":
        return {
            "preview": preview, "card": serialize_card(card, tasks), "tasks": [serialize_task(task) for task in tasks],
            "auditEvent": None, "applied": False, "idempotent": True,
        }
    by_ref = {task.definition_ref: task for task in tasks if task.definition_ref}
    edges = []
    for action, ref, task, target, fields in actions:
        if action == "remove":
            task.delete()
            by_ref.pop(ref, None)
            continue
        if action == "add":
            task = _task_from_snapshot(card, ref, target)
            task.save()
        else:
            previous_ref = task.definition_ref
            task = _applied_task(task, action, ref, target, fields, card, user)
            if task.definition_ref != previous_ref:
                by_ref.pop(previous_ref, None)
        by_ref[ref] = task
        if action == "add" or action in ("update", "restore") and "dependsOnRefs" in fields:
            edges.append((task, target["dependsOnRefs"]))
    for task, prerequisites in edges:
        _replace_dependencies(task, [by_ref[ref] for ref in prerequisites])
    links = _projected_card_links(card.metadata.get("cardLinks", []), card.template_snapshot, snapshot)
    for key in ("tags", "references", "sourceDocIds", "icon", "phases"):
        if key in snapshot:
            card.metadata[key] = deepcopy(snapshot[key])
        else:
            card.metadata.pop(key, None)
    card.metadata.update(
        selectedOptionalGroups=preview["targetOptionalGroups"], counts=preview["targetCounts"], cardLinks=links
    )
    card.template_version = template.version
    card.template_snapshot = snapshot
    audit = {
        "id": uuid4().hex, "action": "card-template-update-applied", "createdAt": timezone.now().isoformat(),
        "previewToken": token, "cardId": card.pk, "templateId": template.pk,
        "sourceTemplateVersion": preview["sourceTemplateVersion"], "targetTemplateVersion": template.version,
        "previewCounts": preview["counts"], "result": "applied",
        **({"actorId": str(user.pk)} if user else {}),
    }
    audits.append(audit)
    _aggregate(card, user=user)
    tasks = list(card_tasks(card))
    return {
        "preview": preview, "card": serialize_card(card, tasks), "tasks": [serialize_task(task) for task in tasks],
        "auditEvent": audit, "applied": True, "idempotent": False,
    }
