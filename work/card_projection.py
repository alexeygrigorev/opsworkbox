"""Pure template projection ported from DataOps.

Sources: backend/src/templates/{taskDependencyGraph,repeatedTasks,cardTemplateProjection}.ts
and backend/src/cards/cardTitlePattern.ts at a747fdb9. Storage and integrations
are deliberately kept out of this module.
"""
import re
from copy import deepcopy
from datetime import date, timedelta

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator

ACTIVE_STAGES = ("preparation", "announced", "after-event")
OPEN_STATUSES = ("todo", "waiting")
MAX_COUNT = 50
MAX_TASKS = 1000
DEFINITION_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,119}\Z")
INSTANCE_REF = re.compile(r"(.+)#(\d+)\Z")
DATE_VALUE = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
HTTP_URL = URLValidator(schemes=["http", "https"])

CARD_TEMPLATE_FIELDS = ("type", "icon", "phases", "tags", "sourceDocIds", "references", "cardLinkDefinitions")
STEP_METADATA = (
    "isMilestone", "stageOnComplete", "instructionsUrl", "instructionDocId", "instructionStepId",
    "phase", "requires", "browserRequirement", "requiredLinkName", "requiresFile", "proofRequirement",
    "tags", "ownerRole", "taskKind", "tools", "instructionExemptReason", "closure", "validation",
    "instructions", "linkCard",
)
TEMPLATE_METADATA = (
    "icon", "cardTitle", "outcome", "department", "businessSystem", "ownerRole", "criticality", "description",
    "status", "triggerType", "triggerSchedule", "triggerLeadDays", "triggerEnabled", "tools",
    "tags", "phases", "sourceDocIds", "references", "cardLinkDefinitions", "countFields",
)


class CardValidationError(ValidationError):
    def __init__(self, message, *, status=400, code="invalid-card-workflow"):
        super().__init__(message)
        self.status = status
        self.code = code


def object_value(value, field):
    if not isinstance(value, dict):
        raise CardValidationError(f"{field} must be an object")
    return value


def text(value, field, *, required=False, limit=5000):
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        requirement = "a non-empty string" if required else "a string"
        raise CardValidationError(f"{field} must be {requirement} of at most {limit} characters")
    return value.strip()


def integer(value, field, *, minimum=None, maximum=None):
    if type(value) is not int or (minimum is not None and value < minimum) or (maximum is not None and value > maximum):
        if minimum is not None and maximum is not None:
            raise CardValidationError(f"{field} must be a whole number from {minimum} to {maximum}")
        raise CardValidationError(f"{field} must be a whole number")
    return value


def record_id(value, field):
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 19:
        value = int(value)
    return integer(value, field, minimum=1, maximum=2**63 - 1)


def boolean(value, field):
    if type(value) is not bool:
        raise CardValidationError(f"{field} must be a boolean")
    return value


def list_value(value, field, *, limit=MAX_TASKS):
    if not isinstance(value, list) or len(value) > limit:
        raise CardValidationError(f"{field} must be an array of up to {limit} items")
    return value


def string_list(value, field, *, limit=MAX_TASKS):
    return [text(item, field, required=True, limit=180) for item in list_value(value, field, limit=limit)]


def iso_date(value, field, *, nullable=False):
    if nullable and value is None:
        return None
    if isinstance(value, date) and type(value) is date:
        return value
    if isinstance(value, str) and DATE_VALUE.fullmatch(value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise CardValidationError(f"Invalid {field} format, expected YYYY-MM-DD")


def url(value, field, *, required=False):
    value = text(value, field, required=required, limit=2000)
    if value:
        try:
            HTTP_URL(value)
        except ValidationError:
            raise CardValidationError(f"{field} must be an HTTP or HTTPS URL") from None
    return value


def named_links(value, field, *, definitions=False):
    links = []
    names = set()
    for entry in list_value(value, field, limit=100):
        object_value(entry, field)
        name = text(entry.get("name"), f"{field}.name", required=True, limit=120)
        if name in names:
            raise CardValidationError(f"{field} repeats the name {name}")
        names.add(name)
        link = {"name": name}
        if not definitions:
            link["url"] = url(entry.get("url", ""), f"{field}.url", required=(field == "references"))
        links.append(link)
    return links


def count_fields(value):
    fields = []
    seen = set()
    for raw in list_value(value, "countFields", limit=20):
        object_value(raw, "countFields")
        key = text(raw.get("id"), "countFields.id", required=True, limit=100)
        if not DEFINITION_REF.fullmatch(key) or key in seen:
            raise CardValidationError("Count field IDs must be unique identifiers")
        seen.add(key)
        minimum = integer(raw.get("min", 0), f"countFields.{key}.min", minimum=0, maximum=MAX_COUNT)
        maximum = integer(raw.get("max", MAX_COUNT), f"countFields.{key}.max", minimum=minimum, maximum=MAX_COUNT)
        default = integer(raw.get("default", minimum), f"countFields.{key}.default", minimum=minimum, maximum=maximum)
        label = text(raw.get("label", key), f"countFields.{key}.label", required=True, limit=180)
        fields.append({"id": key, "label": label, "default": default, "min": minimum, "max": maximum})
    return fields


def template_dependency_issues(definitions):
    """Report the same dependency rules as DataOps' templateDependencyIssues."""
    issues = []
    by_ref = {definition["refId"]: definition for definition in definitions}
    for definition in definitions:
        task_ref = definition["refId"]
        seen = set()
        for ref in definition.get("dependsOn", []):
            if ref in seen:
                issues.append(f"task '{task_ref}' lists dependency '{ref}' more than once")
            seen.add(ref)
            if ref == task_ref:
                issues.append(f"task '{task_ref}' cannot depend on itself")
                continue
            target = by_ref.get(ref)
            if target is None:
                issues.append(f"task '{task_ref}' depends on unknown task '{ref}'")
                continue
            group = target.get("optionalGroup")
            if group and group != definition.get("optionalGroup"):
                issues.append(
                    f"task '{task_ref}' depends on '{ref}' from optional group '{group}'; "
                    "a task may only depend on ungrouped tasks or tasks in its own group"
                )
            field = target.get("repeat", {}).get("countField")
            if field and field != definition.get("repeat", {}).get("countField"):
                issues.append(
                    f"task '{task_ref}' depends on repeated task '{ref}'; only a task repeated by '{field}' may depend on it"
                )

    cycle = find_cycle({ref: definition.get("dependsOn", []) for ref, definition in by_ref.items()})
    if cycle:
        issues.append(f"task dependencies form a cycle: {' -> '.join(cycle)}")
    return issues


def find_cycle(edges):
    """First closed dependency path, using an explicit stack for large boards."""
    finished = set()
    for start in edges:
        if start in finished:
            continue
        path = [start]
        positions = {start: 0}
        stack = [iter(edges[start])]
        while stack:
            ref = next(stack[-1], None)
            if ref is None:
                stack.pop()
                current = path.pop()
                positions.pop(current)
                finished.add(current)
            elif ref in positions:
                return path[positions[ref]:] + [ref]
            elif ref in edges and ref not in finished:
                positions[ref] = len(path)
                path.append(ref)
                stack.append(iter(edges[ref]))
    return []


def checklist_items(value):
    items = []
    seen = set()
    for index, raw in enumerate(list_value(value, "checklistItems", limit=100), start=1):
        if isinstance(raw, str):
            raw = {"text": raw}
        object_value(raw, "checklistItems")
        item_id = text(raw.get("id", str(index)), "checklistItems.id", required=True, limit=120)
        if item_id in seen:
            raise CardValidationError("Checklist item IDs must be unique")
        seen.add(item_id)
        item = {"id": item_id, "text": text(raw.get("text"), "checklistItems.text", required=True, limit=500), "checked": False}
        for key in ("instructionDocId", "instructionStepId", "sourceStepId"):
            if key in raw:
                item[key] = text(raw[key], key, required=True, limit=180)
        items.append(item)
    return items


def step_metadata(raw):
    step = {}
    for key in STEP_METADATA:
        if key not in raw or raw[key] is None:
            continue
        value = raw[key]
        if key in ("isMilestone", "requiresFile"):
            value = boolean(value, key)
        elif key == "instructionsUrl":
            value = url(value, key)
        elif key in ("tags", "tools", "requires"):
            value = string_list(value, key, limit=100)
        elif key in ("closure", "proofRequirement", "linkCard"):
            value = deepcopy(object_value(value, key))
            if key == "proofRequirement" and value.get("type") not in ("url", "file", "comment", "external-status", "artifact"):
                raise CardValidationError("Unknown proofRequirement.type")
            if key == "proofRequirement" and "required" in value:
                boolean(value["required"], "proofRequirement.required")
            if key == "linkCard":
                value["templateType"] = text(value.get("templateType"), "linkCard.templateType", required=True, limit=100)
        elif key == "validation":
            if not isinstance(value, (str, dict)):
                raise CardValidationError("validation must be a string or an object")
            value = deepcopy(value)
        else:
            value = text(value, key, limit=20_000 if key == "instructions" else 200)
        if key == "stageOnComplete" and value not in (*ACTIVE_STAGES, ""):
            raise CardValidationError("Unknown stageOnComplete")
        if key == "browserRequirement" and value not in ("required", "headless", ""):
            raise CardValidationError("Unknown browserRequirement")
        step[key] = value
    return step


def normalize_definitions(value, fields):
    by_field = {field["id"] for field in fields}
    definitions = []
    seen = set()
    for raw in list_value(value, "taskDefinitions", limit=100):
        object_value(raw, "taskDefinitions")
        ref = text(raw.get("refId"), "refId", required=True, limit=120)
        if not DEFINITION_REF.fullmatch(ref) or ref in seen:
            raise CardValidationError("Task refId values must be unique identifiers without #")
        seen.add(ref)
        definition = {
            "refId": ref,
            "description": text(raw.get("description"), "description", required=True, limit=180),
            "offsetDays": integer(raw.get("offsetDays", 0), "offsetDays", minimum=-36500, maximum=36500),
        }
        anchor = raw.get("anchor")
        if anchor not in (None, "start", "end"):
            raise CardValidationError("Task anchor must be start or end")
        if anchor is not None:
            definition["anchor"] = anchor
        if raw.get("optionalGroup"):
            definition["optionalGroup"] = text(raw["optionalGroup"], "optionalGroup", required=True, limit=120)
        if raw.get("repeat") is not None:
            field = object_value(raw["repeat"], "repeat").get("countField")
            if not isinstance(field, str) or field not in by_field:
                raise CardValidationError(f"Task '{ref}' repeats an unknown count field")
            definition["repeat"] = {"countField": field}
        if "dependsOn" in raw:
            definition["dependsOn"] = string_list(raw["dependsOn"], "dependsOn", limit=100)
        if "assigneeId" in raw:
            definition["assigneeId"] = None if raw["assigneeId"] is None else record_id(raw["assigneeId"], "assigneeId")
        if "checklistItems" in raw:
            definition["checklistItems"] = checklist_items(raw["checklistItems"])
        definitions.append({**definition, **step_metadata(raw)})
    issues = template_dependency_issues(definitions)
    if issues:
        raise CardValidationError("; ".join(issues), code="invalid-dependencies")
    return definitions


def normalize_template_metadata(raw, current):
    result = deepcopy(current)
    for field in TEMPLATE_METADATA:
        if field not in raw:
            continue
        value = raw[field]
        if value is None:
            result.pop(field, None)
            continue
        if field in ("tags", "sourceDocIds", "tools"):
            value = string_list(value, field, limit=100)
        elif field == "references":
            value = named_links(value, field)
        elif field == "cardLinkDefinitions":
            value = named_links(value, field, definitions=True)
        elif field == "countFields":
            value = count_fields(value)
        elif field == "phases":
            value = [deepcopy(object_value(phase, field)) for phase in list_value(value, field, limit=50)]
        elif field == "triggerEnabled":
            value = boolean(value, field)
        elif field == "triggerLeadDays":
            value = integer(value, field, minimum=0, maximum=365)
        else:
            value = text(value, field, limit=5000)
        result[field] = value
    return result


def card_counts(fields, given=None, existing=None):
    values = {} if given is None else object_value(given, "counts")
    by_id = {field["id"]: field for field in fields}
    for key, count in values.items():
        field = by_id.get(key)
        if field is None:
            raise CardValidationError(f"Unknown count field: {key}", code="invalid-counts")
        integer(count, f"counts.{key}", minimum=field["min"], maximum=field["max"])
    defaults = {
        key: (existing or {}).get(key, field["default"]) for key, field in by_id.items()
    }
    return {**defaults, **values}


def available_groups(definitions):
    return sorted({definition["optionalGroup"] for definition in definitions if definition.get("optionalGroup")})


def optional_groups(definitions, values, *, current=None):
    known = available_groups(definitions)
    if values is None:
        return [group for group in current or [] if group in known]
    requested = list(dict.fromkeys(string_list(values, "optionalGroups", limit=100)))
    for group in requested:
        if group not in known:
            raise CardValidationError(f"Unknown optional task group: {group}", code="unknown-optional-group")
    return requested


def expand_task_definitions(definitions, groups, counts, retained=None):
    """Interleave consecutive repeated definitions, matching DataOps repeatedTasks.ts."""
    definitions = [definition for definition in definitions if not definition.get("optionalGroup") or definition["optionalGroup"] in groups]
    repeated_refs = {definition["refId"] for definition in definitions if definition.get("repeat")}
    expanded = []
    start = 0
    while start < len(definitions):
        first = definitions[start]
        field = first.get("repeat", {}).get("countField")
        if not field:
            expanded.append({**first, "order": start})
            start += 1
            continue
        end = start + 1
        while end < len(definitions) and definitions[end].get("repeat", {}).get("countField") == field:
            end += 1
        group = definitions[start:end]
        indexes = sorted(set(range(1, counts.get(field, 0) + 1)) | set((retained or {}).get(field, [])))
        for index in indexes:
            for position, definition in enumerate(group):
                description = definition["description"]
                expanded.append({
                    **definition,
                    "refId": f"{definition['refId']}#{index}",
                    "description": description.replace("{n}", str(index)) if "{n}" in description else f"{description} {index}",
                    "dependsOn": [f"{ref}#{index}" if ref in repeated_refs else ref for ref in definition.get("dependsOn", [])],
                    "order": start + (index * len(group) + position) / 100_000,
                })
        start = end
    if len(expanded) > MAX_TASKS:
        raise CardValidationError(f"A Card can have at most {MAX_TASKS} Template tasks")
    return expanded


def date_from_offset(anchor_date, offset_days):
    try:
        return anchor_date + timedelta(days=offset_days)
    except OverflowError:
        raise CardValidationError("A task offset places its date outside the supported range") from None


def task_snapshot(template, definition, anchor_date, end_date):
    use_end = definition.get("anchor") == "end"
    if use_end and end_date is None:
        raise CardValidationError(
            "Template anchors Tasks to the END date: endDate is required", code="missing-end-date"
        )
    date_value = date_from_offset(end_date if use_end else anchor_date, definition["offsetDays"])
    snapshot = {
        "description": text(definition["description"], "description", required=True, limit=180),
        "date": date_value.isoformat(),
        "templateOffsetDays": definition["offsetDays"],
        "templateTaskOrder": definition["order"],
        "dependsOnRefs": deepcopy(definition.get("dependsOn", [])),
        "tags": list(dict.fromkeys(template.workflow.get("tags", []) + definition.get("tags", []))),
    }
    if use_end:
        snapshot["templateAnchor"] = "end"
    snapshot.update({key: deepcopy(definition[key]) for key in STEP_METADATA if key in definition and key != "tags"})
    if "sourceDocIds" in template.workflow:
        snapshot["sourceDocIds"] = deepcopy(template.workflow["sourceDocIds"])
    if "assigneeId" in definition:
        snapshot["assigneeId"] = definition["assigneeId"]
    if "checklistItems" in definition:
        snapshot["checklistItems"] = deepcopy(definition["checklistItems"])
    return snapshot


def card_template_snapshot(template, definitions):
    return {
        "tags": [], "references": [], "sourceDocIds": [], "cardLinkDefinitions": [],
        **{field: deepcopy(template.workflow[field]) for field in CARD_TEMPLATE_FIELDS if field in template.workflow},
        "type": template.kind,
        "taskRefs": sorted({definition["refId"] for definition in definitions}),
    }
