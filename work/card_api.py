import re
from functools import wraps

from django.contrib.auth import get_user_model
from django.core.exceptions import RequestDataTooBig
from django.db.models import Q, Value
from django.db.models.functions import Concat, Length, Trim
from django.http import HttpResponse, JsonResponse
from django.utils.http import content_disposition_header
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt, csrf_protect

from . import card_domain as workflow
from .api import error, read_payload, scope, valid_id, workflow_error
from .board_config import BoardSettingsError, board_stage_labels, save_board_stage_labels
from .company import work_records
from .models import Card, Task
from .sop_tree import SOPTreeError


TASK_ACTIONS = (
    "complete", "resolve-done", "reopen", "skip", "unskip", "mark-waiting", "unblock",
    "unblocked", "response-received", "follow-up-sent", "snooze", "unsnooze", "add-note",
    "schedule", "reschedule", "link-card", "checklist-check", "checklist-uncheck",
)


def card_endpoint(methods):
    def decorate(view):
        @never_cache
        def serve(request, *args, browser=False, **kwargs):
            access = scope(request, browser=browser)
            if isinstance(access, JsonResponse):
                return access
            if request.method not in methods:
                return error("method_not_allowed", 405, headers={"Allow": ", ".join(methods)})
            user, company = access
            try:
                return view(request, user, company, *args, **kwargs)
            except (workflow.CardValidationError, SOPTreeError) as exc:
                return workflow_error(exc)
            except Card.DoesNotExist:
                return error("not_found", 404)

        @csrf_exempt
        @wraps(view)
        def handle(request, *args, **kwargs):
            return serve(request, *args, **kwargs)

        @csrf_protect
        @wraps(view)
        def browser_handle(request, *args, **kwargs):
            return serve(request, *args, browser=True, **kwargs)

        handle.browser = browser_handle
        return handle

    return decorate


def card_scope(user, company):
    return work_records(Card, user, company).select_related("template", "owner")


def find_record(queryset, pk):
    return queryset.filter(pk=pk).first() if valid_id(pk) else None


def card_detail(card, *, status=200):
    tasks = list(workflow.card_tasks(card))
    return JsonResponse({
        "card": workflow.serialize_card(card, tasks=tasks),
        "tasks": [workflow.serialize_task(task) for task in tasks],
    }, status=status)


def filter_cards_by_owner(queryset, user, company, value):
    """Apply the DataOps owner=me|team|unassigned|member filter within the workspace."""
    if value is None:
        return queryset
    reference = value.strip()
    if not reference or len(reference) > 200:
        raise workflow.CardValidationError("owner must be me, team, unassigned, or a team member")
    if reference == "me":
        return queryset.filter(owner=user)
    if reference == "unassigned":
        return queryset.filter(owner__isnull=True)
    if reference == "team":
        active = queryset.filter(owner__is_active=True)
        return active.filter(owner__company_memberships__company=company) if company else active
    owner_id = positive_record_id(reference)
    if owner_id is not None:
        return queryset.filter(owner_id=owner_id)

    users = get_user_model().objects
    if company is None:
        users = users.filter(pk=user.pk)
    else:
        users = users.filter(company_memberships__company=company)
    matches = list(
        users.annotate(display_name=Trim(Concat("first_name", Value(" "), "last_name")))
        .filter(
            Q(username__iexact=reference) | Q(display_name__iexact=reference)
            | Q(email__iexact=reference) | Q(email__istartswith=f"{reference}@")
        )
        .order_by("pk")
        .values_list("pk", flat=True)[:2]
    )
    if len(matches) > 1:
        raise workflow.CardValidationError("More than one team member matches owner; use an ID.")
    return queryset.filter(owner_id=matches[0]) if matches else queryset.none()


@card_endpoint(("GET", "HEAD", "POST"))
def cards(request, user, company):
    if request.method in ("GET", "HEAD"):
        queryset = card_scope(user, company).prefetch_related("tasks")
        status = request.GET.get("status")
        if status is not None:
            if status not in Card.Status.values:
                return error("validation_error", 400, fields={"status": ["Use active, parked, or archived."]})
            queryset = queryset.filter(status=status)
        elif request.GET.get("excludeArchived") == "true":
            queryset = queryset.exclude(status=Card.Status.ARCHIVED)

        stage = request.GET.get("stage")
        if stage is not None:
            if stage not in Card.Stage.values:
                return error("validation_error", 400, fields={"stage": ["Use preparation, announced, after-event, or done."]})
            queryset = queryset.filter(stage=stage)
        queryset = filter_cards_by_owner(queryset, user, company, request.GET.get("owner"))
        raw_limit = request.GET.get("limit")
        if raw_limit is not None:
            limit = positive_record_id(raw_limit)
            if limit is None:
                return error("validation_error", 400, fields={"limit": ["Enter a positive limit."]})
            queryset = queryset[:limit]
        return JsonResponse({"results": [workflow.serialize_card(card, tasks=card.tasks.all()) for card in queryset]})

    data = read_payload(request)
    if isinstance(data, JsonResponse):
        return data
    return card_detail(workflow.create_card(user, company, data), status=201)


@card_endpoint(("GET", "HEAD", "PATCH"))
def board_settings(request, user, company):
    try:
        if request.method in ("GET", "HEAD"):
            labels = board_stage_labels(user, company)
        else:
            data = read_payload(request)
            if isinstance(data, JsonResponse):
                return data
            if set(data) != {"stageLabels"} or not isinstance(data["stageLabels"], dict):
                return error("validation_error", 400, fields={"stageLabels": ["Supply the three board stage labels."]})
            labels = save_board_stage_labels(user, company, data["stageLabels"])
    except BoardSettingsError as exc:
        return workflow_error(exc)
    return JsonResponse({"stageLabels": labels})


@card_endpoint(("GET", "HEAD", "PUT", "PATCH", "DELETE"))
def card_record(request, user, company, pk):
    card = find_record(card_scope(user, company), pk)
    if card is None:
        return error("not_found", 404)
    if request.method in ("GET", "HEAD"):
        return card_detail(card)

    data = read_payload(request)
    if isinstance(data, JsonResponse):
        return data
    if request.method == "DELETE":
        workflow.delete_card(card, data, user=user)
        return HttpResponse(status=204)
    return card_detail(workflow.update_card(card, data, user=user))


@card_endpoint(("POST",))
def card_transition(request, user, company, pk, action):
    card = find_record(card_scope(user, company), pk)
    if card is None:
        return error("not_found", 404)
    data = read_payload(request)
    if isinstance(data, JsonResponse):
        return data
    return card_detail(workflow.card_action(card, action, data, user=user))


@card_endpoint(("GET", "HEAD", "POST"))
def card_tasks(request, user, company, pk):
    card = find_record(card_scope(user, company), pk)
    if card is None:
        return error("not_found", 404)
    if request.method in ("GET", "HEAD"):
        return JsonResponse({"results": [workflow.serialize_task(task) for task in workflow.card_tasks(card)]})
    data = read_payload(request)
    if isinstance(data, JsonResponse):
        return data
    return JsonResponse(workflow.serialize_task(workflow.create_card_task(card, user, data)), status=201)


@card_endpoint(("GET", "HEAD", "POST"))
def card_template_update(request, user, company, pk):
    card = find_record(card_scope(user, company), pk)
    if card is None:
        return error("not_found", 404)
    if request.method in ("GET", "HEAD"):
        return JsonResponse({"preview": workflow.preview_template_update(card)})
    data = read_payload(request)
    if isinstance(data, JsonResponse):
        return data
    if "previewOnly" in data and type(data["previewOnly"]) is not bool:
        return error("validation_error", 400, fields={"previewOnly": ["Enter a JSON boolean."]})
    if data.pop("previewOnly", False):
        return JsonResponse({"preview": workflow.preview_template_update(card, data)})
    return JsonResponse(workflow.apply_template_update(card, data, user=user))


@card_endpoint(("GET", "HEAD", "POST"))
def card_redate_tasks(request, user, company, pk):
    card = find_record(card_scope(user, company), pk)
    if card is None:
        return error("not_found", 404)
    if request.method in ("GET", "HEAD"):
        return JsonResponse(workflow.redate_card_tasks(card, {"dryRun": True}, user=user))
    data = read_payload(request)
    if isinstance(data, JsonResponse):
        return data
    return JsonResponse(workflow.redate_card_tasks(card, data, user=user))


@card_endpoint(("POST",))
def card_task_transition(request, user, company, pk, action):
    task = find_record(work_records(Task, user, company).filter(card__isnull=False), pk)
    if task is None:
        return error("not_found", 404)
    data = read_payload(request)
    if isinstance(data, JsonResponse):
        return data
    return JsonResponse(workflow.serialize_task(workflow.task_action(task, action, data, user=user)))



@card_endpoint(("GET", "HEAD", "POST"))
def task_attachments(request, user, company, pk):
    task = find_record(work_records(Task, user, company).filter(card__isnull=False), pk)
    if task is None:
        return error("not_found", 404)
    if request.method in ("GET", "HEAD"):
        attachments = task.attachments.order_by("pk").defer("content").annotate(content_bytes=Length("content"))
        return JsonResponse({"results": [workflow.serialize_attachment(attachment) for attachment in attachments]})
    if request.content_type != "multipart/form-data":
        return error("unsupported_media_type", 415)
    try:
        upload = request.FILES.get("file")
        raw_version = request.POST.get("expectedVersion", "")
    except RequestDataTooBig:
        return error("request_too_large", 413)
    if upload is None:
        return error("validation_error", 400, fields={"file": ["Attach the file to upload."]})
    if upload.size > workflow.MAX_ATTACHMENT_BYTES:
        return error("attachment_too_large", 413)
    if not raw_version.isascii() or not raw_version.isdecimal() or len(raw_version) > 19 or not valid_id(int(raw_version)):
        return error("validation_error", 400, fields={"expectedVersion": ["Enter a positive Task version."]})
    attachment = workflow.add_task_attachment(
        task, upload.name, upload.content_type, upload.read(workflow.MAX_ATTACHMENT_BYTES + 1),
        {"expectedVersion": int(raw_version)}, user=user,
    )
    return JsonResponse(workflow.serialize_attachment(attachment), status=201)


@card_endpoint(("GET", "HEAD", "DELETE"))
def task_attachment_record(request, user, company, pk, attachment_id):
    task = find_record(work_records(Task, user, company).filter(card__isnull=False), pk)
    if task is None or not valid_id(attachment_id):
        return error("not_found", 404)
    if request.method == "DELETE":
        data = read_payload(request)
        if isinstance(data, JsonResponse):
            return data
        workflow.delete_task_attachment(task, attachment_id, data, user=user)
        return HttpResponse(status=204)
    attachment = task.attachments.filter(pk=attachment_id).first()
    if attachment is None:
        return error("not_found", 404)
    return HttpResponse(
        bytes(attachment.content) if request.method == "GET" else b"",
        content_type="application/octet-stream",
        headers={
            "Content-Disposition": content_disposition_header(True, attachment.filename),
            "Content-Length": str(len(attachment.content)),
            "X-Content-Type-Options": "nosniff",
        },
    )



def positive_record_id(value):
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 19:
        value = int(value)
    return value if valid_id(value) else None


@card_endpoint(("POST",))
def batch_card_template_update(request, user, company, *, apply=False):
    """Review or apply the explicit selection, with one result per Card."""
    data = read_payload(request)
    if isinstance(data, JsonResponse):
        return data
    field = "updates" if apply else "cardIds"
    selection = data.get(field)
    if not isinstance(selection, list) or not 1 <= len(selection) <= 25:
        return error("invalid-update-selection" if apply else "invalid-card-selection", 400,
                     fields={field: ["Select between 1 and 25 Cards."]})
    if apply and any(
        not isinstance(update, dict) or not isinstance(update.get("previewToken"), str)
        or not re.fullmatch(r"[a-f0-9]{64}", update["previewToken"])
        for update in selection
    ):
        return error("invalid-update-selection", 400, fields={field: ["Each update needs a Card ID and a preview token."]})
    ids = [positive_record_id(item.get("cardId") if apply else item) for item in selection]
    if None in ids or len(ids) != len(set(ids)):
        return error("invalid-update-selection" if apply else "invalid-card-selection", 400,
                     fields={field: ["Choose unique positive Card IDs."]})

    cards = card_scope(user, company).in_bulk(ids)
    results = []
    for card_id, options in zip(ids, selection, strict=True):
        item = {"cardId": card_id}
        card = cards.get(card_id)
        try:
            if card is None:
                raise Card.DoesNotExist
            if apply:
                change = workflow.apply_template_update(card, options, user=user)
                item.update(
                    status="applied" if change["applied"] else "unchanged",
                    cardVersion=change["card"]["version"],
                    idempotent=change["idempotent"],
                    auditEventId=change["auditEvent"]["id"] if change["auditEvent"] else None,
                )
            else:
                item.update(status="ready", preview=workflow.preview_template_update(card))
        except (workflow.CardValidationError, SOPTreeError) as exc:
            messages = getattr(exc, "messages", [str(exc)])
            item.update(status="failed", httpStatus=exc.status, error=" ".join(messages),
                        code=getattr(exc, "code", "validation_error"))
        except Card.DoesNotExist:
            item.update(status="failed", httpStatus=404, error="Card not found", code="card_not_found")
        results.append(item)
    return JsonResponse({"results": results}, status=207 if any(row["status"] == "failed" for row in results) else 200)
