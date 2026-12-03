import json
from dataclasses import dataclass
from datetime import date

from django import forms
from django.core.exceptions import RequestDataTooBig, ValidationError
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt, csrf_protect

from . import card_domain as workflow, sop_tree
from .company import CompanyAccessError, api_company, current_company, work_records
from .device_auth import authenticate_api
from .forms import ScheduleForm, TaskForm
from .models import Card, SOP, Schedule, Task, TaskTemplate
from .recurrence import generate_due_tasks


class APITaskForm(TaskForm):
    class Meta(TaskForm.Meta):
        fields = [*TaskForm.Meta.fields, "completed"]


@dataclass(frozen=True)
class Resource:
    model: type
    form: type | None
    fields: tuple[str, ...]


RESOURCES = {
    "sops": Resource(SOP, None, ()),
    "templates": Resource(TaskTemplate, None, ()),
    "tasks": Resource(
        Task, APITaskForm,
        ("title", "template_id", "schedule_id", "instructions", "due_on", "scheduled_for", "completed"),
    ),
    "schedules": Resource(
        Schedule, ScheduleForm,
        ("title", "template_id", "instructions", "frequency", "starts_on", "next_due", "active"),
    ),
}

MAX_ID = 2**63 - 1


def serialize(record, resource):
    if isinstance(record, SOP):
        return sop_tree.sop_payload(record)
    if isinstance(record, TaskTemplate):
        return {
            **workflow.serialize_template(record),
            "title": record.title,
            "sop": record.sop.slug if record.sop_id else None,
            "instructions": record.instructions,
        }
    if isinstance(record, Task) and record.card_id:
        return workflow.serialize_task(record)
    return {
        "id": record.pk,
        **{name.removesuffix("_id"): getattr(record, name) for name in resource.fields},
    }


def error(code, status, *, fields=None, headers=None, message=None):
    data = {"error": code}
    if message:
        data["message"] = message
    if fields is not None:
        data["fields"] = fields
    return JsonResponse(data, status=status, headers=headers)


def workflow_error(exc):
    status = getattr(exc, "status", 400)
    code = getattr(exc, "code", "validation_error") or "validation_error"
    messages = exc.messages if isinstance(exc, ValidationError) else [str(exc)]
    fields = getattr(exc, "message_dict", None)
    field = getattr(exc, "field", None)
    if fields is None and field:
        fields = {field: messages}
    return error(code, status, fields=fields, message=" ".join(messages))


def scope(request, *, browser=False):
    if browser:
        if not request.user.is_authenticated:
            return error("unauthorized", 401)
        company = current_company(request)
        selected = request.headers.get("X-OpsWorkbox-Company")
        if selected is not None and selected != (str(company.pk) if company else "personal"):
            return error("workspace_changed", 409, message="The active workspace changed. Reload this page.")
        return request.user, company

    token = authenticate_api(request)
    if token is None:
        return error("unauthorized", 401, headers={"WWW-Authenticate": "Bearer"})
    try:
        return token.user, api_company(request, token.user)
    except CompanyAccessError:
        return error("not_found", 404)


def read_payload(request, *, allow_empty=False):
    try:
        body = request.body
        if allow_empty and not body:
            return {}
        if request.content_type != "application/json":
            return error("unsupported_media_type", 415)
        data = json.loads(body)
    except RequestDataTooBig:
        return error("request_too_large", 413)
    except (ValueError, RecursionError):
        return error("invalid_json", 400)
    return data if isinstance(data, dict) else error("invalid_json", 400)


def valid_id(value):
    return type(value) is int and 0 < value <= MAX_ID


def parse_field(field, value):
    if isinstance(field, forms.BooleanField):
        if type(value) is not bool:
            raise ValueError("Enter a JSON boolean.")
    elif isinstance(field, forms.ModelChoiceField):
        if value is not None and not valid_id(value):
            raise ValueError("Enter a positive integer ID or null.")
    elif isinstance(field, forms.DateField):
        if value is None and not field.required:
            return None
        try:
            if isinstance(value, str) and date.fromisoformat(value).isoformat() == value:
                return value
        except ValueError:
            pass
        raise ValueError("Enter a date in YYYY-MM-DD format.")
    elif not isinstance(value, str):
        raise ValueError("Enter a JSON string.")
    return value


def save_record(resource, record, payload, owner):
    payload = payload.copy()
    creating = record.pk is None
    if creating and isinstance(record, (Task, Schedule)) and "template" in payload:
        template_id = payload.pop("template")
        if template_id is not None:
            if not valid_id(template_id):
                return error("validation_error", 400, fields={"template": ["Enter a positive integer ID or null."]})
            template = (
                work_records(TaskTemplate, owner, record.company)
                .select_for_update()
                .filter(pk=template_id)
                .first()
            )
            if template is None:
                return error("validation_error", 400, fields={"template": ["Select an available template."]})
            record.template = template
            record.title = template.title
            record.instructions = template.instructions

    form = resource.form(instance=record)
    field_errors = {}
    data = {name: form.initial.get(name) for name in form.fields}
    for name, value in payload.items():
        field = form.fields.get(name)
        if field is None:
            field_errors[name] = ["This field cannot be written."]
            continue
        try:
            data[name] = parse_field(field, value)
        except ValueError as exc:
            field_errors[name] = [str(exc)]
    if field_errors:
        return error("validation_error", 400, fields=field_errors)

    form = resource.form(data, instance=record)
    if not form.is_valid():
        return error("validation_error", 400, fields=dict(form.errors))

    record = form.save(commit=False)
    if creating:
        if isinstance(record, Schedule):
            record.next_due = record.starts_on
        record.save()
    elif form.changed_data:
        record.save(update_fields=form.changed_data)
    return JsonResponse(serialize(record, resource), status=201 if creating else 200)


@csrf_exempt
def records(request, resource_name, pk=None, slug=None):
    return _records(request, resource_name, pk, slug)


@csrf_protect
def browser_records(request, resource_name, pk=None):
    return _records(request, resource_name, pk, browser=True)


@never_cache
def _records(request, resource_name, pk, slug=None, *, browser=False):
    access = scope(request, browser=browser)
    if isinstance(access, JsonResponse):
        return access
    user, company = access
    detail = pk is not None or slug is not None
    methods = ("GET", "HEAD", "PUT", "PATCH", "DELETE") if detail else ("GET", "HEAD", "POST")
    if request.method not in methods:
        return error("method_not_allowed", 405, headers={"Allow": ", ".join(methods)})

    resource = RESOURCES[resource_name]
    queryset = work_records(resource.model, user, company)
    if resource.model is TaskTemplate:
        queryset = queryset.select_related("sop")
    card_id = request.GET.get("cardId")
    if resource.model is Task and not detail and card_id is not None:
        if not card_id.isascii() or not card_id.isdecimal() or len(card_id) > 19 or not valid_id(int(card_id)):
            return error("validation_error", 400, fields={"cardId": ["Enter a positive card ID."]})
        queryset = queryset.filter(card_id=int(card_id)).order_by("position", "pk")

    try:
        if request.method in ("GET", "HEAD"):
            if not detail:
                if resource.model is Task and card_id is None:
                    generate_due_tasks(owner=user, company=company)
                return JsonResponse({"results": [serialize(record, resource) for record in queryset]})
            record = find_record(user, company, queryset, pk, slug)
            return JsonResponse(serialize(record, resource)) if record else error("not_found", 404)

        data = read_payload(request, allow_empty=request.method == "DELETE")
        if isinstance(data, JsonResponse):
            return data
        with transaction.atomic():
            if detail:
                record = find_record(user, company, queryset, pk, slug)
                if record is None:
                    return error("not_found", 404)
                if isinstance(record, Schedule) or isinstance(record, Task) and not record.card_id:
                    record = queryset.select_for_update().filter(pk=record.pk).first()
                    if record is None:
                        return error("not_found", 404)
            else:
                record = resource.model(owner=user, company=company)

            if request.method == "DELETE":
                if isinstance(record, SOP):
                    sop_tree.delete_sop(user, company, record)
                elif isinstance(record, TaskTemplate):
                    data.setdefault("expectedVersion", record.version)
                    workflow.delete_workflow_template(record, data)
                elif isinstance(record, Task) and record.card_id:
                    workflow.delete_card_task(record, data, user=user)
                else:
                    record.delete()
                return HttpResponse(status=204)

            if isinstance(record, SOP):
                sop = sop_tree.save_sop(user, company, data, sop=record if detail else None)
                return JsonResponse(serialize(sop, resource), status=200 if detail else 201)
            if isinstance(record, TaskTemplate):
                return save_template(user, company, record, data)
            if isinstance(record, Task):
                if not detail and "cardId" in data:
                    scoped_cards = work_records(Card, user, company)
                    parent_id = data.pop("cardId")
                    if isinstance(parent_id, str) and parent_id.isascii() and parent_id.isdecimal() and len(parent_id) <= 19:
                        parent_id = int(parent_id)
                    parent = find_record(user, company, scoped_cards, parent_id, None)
                    if parent is None:
                        return error("not_found", 404)
                    task = workflow.create_card_task(parent, user, data)
                    return JsonResponse(workflow.serialize_task(task), status=201)
                if record.card_id:
                    task = workflow.update_card_task(record, data, user=user)
                    return JsonResponse(workflow.serialize_task(task))
            return save_record(resource, record, data, user)
    except (ValidationError, sop_tree.SOPTreeError) as exc:
        return workflow_error(exc)


def find_record(user, company, queryset, pk, slug):
    if slug is not None:
        record = sop_tree.resolve_sop(user, company, slug)
        return queryset.filter(pk=record.pk).first() if record else None
    return queryset.filter(pk=pk).first() if valid_id(pk) else None


def save_template(user, company, record, data):
    definition = data.get("definition", data)
    if isinstance(definition, dict):
        sop = definition.get("sop")
        if sop is not None and not isinstance(sop, str):
            return error("validation_error", 400, fields={"sop": ["Select an SOP by slug or path."]})
    creating = record.pk is None
    template = workflow.save_workflow_template(user, company, data, template=None if creating else record)
    return JsonResponse(serialize(template, RESOURCES["templates"]), status=201 if creating else 200)
