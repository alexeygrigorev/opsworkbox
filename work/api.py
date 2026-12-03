import json
from dataclasses import dataclass
from datetime import date

from django import forms
from django.core.exceptions import RequestDataTooBig
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt

from .company import CompanyAccessError, api_company, work_records
from .device_auth import authenticate_api
from .forms import SOPForm, ScheduleForm, TaskForm, TemplateForm
from .models import SOP, Schedule, Task, TaskTemplate
from .recurrence import generate_due_tasks


class APITaskForm(TaskForm):
    class Meta(TaskForm.Meta):
        fields = [*TaskForm.Meta.fields, "completed"]


@dataclass(frozen=True)
class Resource:
    model: type
    form: type
    fields: tuple[str, ...]


RESOURCES = {
    "sops": Resource(SOP, SOPForm, ("title", "body")),
    "templates": Resource(TaskTemplate, TemplateForm, ("title", "sop_id", "instructions")),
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
    return {
        "id": record.pk,
        **{name.removesuffix("_id"): getattr(record, name) for name in resource.fields},
    }


def error(code, status, *, fields=None, headers=None):
    data = {"error": code}
    if fields is not None:
        data["fields"] = fields
    return JsonResponse(data, status=status, headers=headers)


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

    options = {"owner": owner, "company": record.company} if isinstance(record, TaskTemplate) else {}
    form = resource.form(instance=record, **options)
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

    form = resource.form(data, instance=record, **options)
    if isinstance(record, TaskTemplate) and "sop" in payload and data["sop"] != record.sop_id:
        form.fields["sop"].queryset = form.fields["sop"].queryset.select_for_update()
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
@never_cache
def records(request, resource_name, pk=None):
    token = authenticate_api(request)
    if token is None:
        return error("unauthorized", 401, headers={"WWW-Authenticate": "Bearer"})

    methods = ("GET", "HEAD", "POST") if pk is None else ("GET", "HEAD", "PATCH", "DELETE")
    if request.method not in methods:
        return error("method_not_allowed", 405, headers={"Allow": ", ".join(methods)})

    try:
        company = api_company(request, token.user)
    except CompanyAccessError:
        return error("not_found", 404)

    resource = RESOURCES[resource_name]
    queryset = work_records(resource.model, token.user, company)
    if request.method in ("GET", "HEAD"):
        if pk is None:
            if resource.model is Task:
                generate_due_tasks(owner=token.user, company=company)
            return JsonResponse({"results": [serialize(record, resource) for record in queryset]})
        record = queryset.filter(pk=pk).first() if valid_id(pk) else None
        if record is None:
            return error("not_found", 404)
        return JsonResponse(serialize(record, resource))

    if request.method != "DELETE":
        if request.content_type != "application/json":
            return error("unsupported_media_type", 415)
        try:
            payload = json.loads(request.body)
        except RequestDataTooBig:
            return error("request_too_large", 413)
        except (ValueError, RecursionError):
            return error("invalid_json", 400)
        if not isinstance(payload, dict):
            return error("invalid_json", 400)

    with transaction.atomic():
        if pk is None:
            record = resource.model(owner=token.user, company=company)
        else:
            record = queryset.select_for_update().filter(pk=pk).first() if valid_id(pk) else None
            if record is None:
                return error("not_found", 404)

        if request.method == "DELETE":
            record.delete()
            return HttpResponse(status=204)
        return save_record(resource, record, payload, token.user)
