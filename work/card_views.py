from django import forms
from django.contrib.auth.decorators import login_required
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from . import card_domain as workflow
from .board_config import board_stage_labels
from .company import current_company, work_records
from .company_models import Membership
from .forms import DateInput
from .models import Card, Task, TaskAttachment, TaskTemplate
from .sop_tree import sop_records
from .sop_views import catalog_documents


class CardCreationForm(forms.Form):
    template_id = forms.ModelChoiceField(label="Template", queryset=TaskTemplate.objects.none())
    title = forms.CharField(label="Card title", required=False, max_length=180)
    anchor_date = forms.DateField(label="Date", widget=DateInput())
    end_date = forms.DateField(label="End date", required=False, widget=DateInput())
    description = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 4}))


class CardEditForm(forms.Form):
    version = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    title = forms.CharField(label="Card title", max_length=180)
    anchor_date = forms.DateField(label="Date", required=False, widget=DateInput())
    end_date = forms.DateField(label="End date", required=False, widget=DateInput())
    description = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 5}))


class CardTaskForm(forms.Form):
    description = forms.CharField(label="Task title", max_length=180)
    date = forms.DateField(label="Due date", required=False, widget=DateInput())
    instructions = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 5}))
    instructions_url = forms.URLField(label="Instructions link", required=False)
    required_link_name = forms.CharField(label="Required card link", required=False, max_length=180)
    requires_file = forms.BooleanField(label="Require a file before completion", required=False)


class WorkflowTemplateForm(forms.Form):
    name = forms.CharField(max_length=180)
    type = forms.CharField(label="Type", max_length=100)
    instructions = forms.CharField(label="Instructions", required=False, widget=forms.Textarea(attrs={"rows": 4}))
    sop = forms.ChoiceField(label="SOP", required=False)
    task_definitions = forms.JSONField(
        label="Task definitions",
        initial=[{"refId": "step-1", "description": "First task", "offsetDays": 0}],
        widget=forms.Textarea(attrs={"rows": 12, "spellcheck": "false"}),
    )


def _templates(request, company):
    return work_records(TaskTemplate, request.user, company).select_related("sop")


def _cards(request, company):
    return work_records(Card, request.user, company).select_related("template", "owner")


def _task_query():
    return Task.objects.order_by("position", "pk").prefetch_related(
        "depends_on", Prefetch("attachments", queryset=TaskAttachment.objects.defer("content")),
    ).select_related("assignee")


def _surface_data(request, company, *, card=None, selected=None, archived=False):
    cards = _cards(request, company).prefetch_related(Prefetch("tasks", queryset=_task_query()))
    tasks_by_card = {}
    cards_by_id = {}
    for item in cards:
        tasks = list(item.tasks.all())
        tasks_by_card[str(item.pk)] = [workflow.serialize_task(task) for task in tasks]
        cards_by_id[item.pk] = workflow.serialize_card(item, tasks)
    members = [{"id": request.user.pk, "name": request.user.get_username()}]
    if company:
        members = [
            {"id": membership.user_id, "name": membership.user.get_username()}
            for membership in Membership.objects.filter(company=company, user__is_active=True)
            .select_related("user").order_by("user__username")
        ]
    can_manage = request.user.is_staff or bool(company and Membership.objects.filter(
        company=company, user=request.user, role=Membership.Role.ADMIN,
    ).exists())
    return {
        "members": members,
        "canManage": can_manage,
        "currentUserId": request.user.pk,
        "stageLabels": board_stage_labels(request.user, company),
        "cards": list(cards_by_id.values()),
        "templates": [workflow.serialize_template(item) for item in _templates(request, company)],
        "cardTasks": tasks_by_card,
        "card": cards_by_id.get(card.pk) if card else None,
        "tasks": tasks_by_card.get(str(card.pk), []) if card else [],
        "selectedTemplateId": selected.pk if selected else None,
        "archived": archived,
        "companyId": company.pk if company else None,
        "today": timezone.localdate().isoformat(),
        "sops": catalog_documents(request.user, company),
    }


def _browser_form(request, form, title, back, *, extra=None):
    company = current_company(request)
    workspace = str(company.pk) if company else "personal"
    context = {"form": form, "title": title, "back_url": back if back.startswith("/") else reverse(back),
               "workspace": workspace}
    context.update(extra or {})
    return render(request, "work/workflow_forms/editor.html", context)


def _unchanged_workspace(request, form, company):
    valid = form.is_valid()
    workspace = str(company.pk) if company else "personal"
    if request.POST.get("workspace") != workspace:
        form.add_error(None, "The active workspace changed. Reload the page before saving.")
        return False
    return valid


def _validation(form, error):
    for message in error.messages:
        form.add_error(None, message)


@login_required
@never_cache
@require_safe
def board(request, archived=False):
    company = current_company(request)
    card_id = request.GET.get("cardId")
    if card_id and card_id.isascii() and card_id.isdecimal() and len(card_id) <= 18:
        card = get_object_or_404(_cards(request, company), pk=int(card_id))
        return redirect(reverse("card-detail", kwargs={"pk": card.pk}, query={"taskId": request.GET["taskId"]}
                                if request.GET.get("taskId") else None))
    context = {"surface_data": _surface_data(request, company, archived=archived)}
    return render(request, "work/cards.html", context)


@login_required
@never_cache
@require_safe
def card_detail(request, pk):
    company = current_company(request)
    card = get_object_or_404(_cards(request, company), pk=pk)
    return render(request, "work/card_detail.html", {"surface_data": _surface_data(request, company, card=card)})


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def card_create(request):
    company = current_company(request)
    templates = _templates(request, company)
    form = CardCreationForm(
        request.POST if request.method == "POST" else None,
        initial={"template_id": request.GET.get("template") or None, "anchor_date": timezone.localdate()},
    )
    form.fields["template_id"].queryset = templates
    if request.method == "POST" and _unchanged_workspace(request, form, company):
        data = form.cleaned_data
        selected = workflow.serialize_template(data["template_id"])
        try:
            counts = {field["id"]: int(request.POST[f"count_{field['id']}"]) for field in selected.get("countFields", [])
                      if request.POST.get(f"count_{field['id']}", "")}
        except ValueError:
            form.add_error(None, "Enter a whole number for each repeat count.")
        else:
            payload = {
                "templateId": data["template_id"].pk,
                "title": data["title"],
                "anchorDate": data["anchor_date"].isoformat(),
                "description": data["description"],
                "optionalGroups": request.POST.getlist("optional_group"),
                "counts": counts,
            }
            if data["end_date"]:
                payload["endDate"] = data["end_date"].isoformat()
            try:
                card = workflow.create_card(request.user, company, payload)
            except workflow.CardValidationError as error:
                _validation(form, error)
            else:
                return redirect("card-detail", pk=card.pk)
    return _browser_form(request, form, "Create card", "cards", extra={
        "template_options": [workflow.serialize_template(item) for item in templates],
        "button_label": "Create card",
        "selected_groups": request.POST.getlist("optional_group"),
        "count_values": {key[6:]: value for key, value in request.POST.items() if key.startswith("count_")},
    })


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def card_edit(request, pk):
    company = current_company(request)
    card = get_object_or_404(_cards(request, company), pk=pk)
    form = CardEditForm(request.POST if request.method == "POST" else None, initial={
        "version": card.version, "title": card.title, "description": card.description,
        "anchor_date": card.anchor_date, "end_date": card.end_date,
    })
    if request.method == "POST" and _unchanged_workspace(request, form, company):
        data = form.cleaned_data
        payload = {"expectedVersion": data["version"], "title": data["title"], "description": data["description"]}
        for field, key in (("anchor_date", "anchorDate"), ("end_date", "endDate")):
            if data[field] != getattr(card, field):
                payload[key] = data[field].isoformat() if data[field] else None
        try:
            workflow.update_card(card, payload, user=request.user)
        except workflow.CardValidationError as error:
            _validation(form, error)
        else:
            return redirect("card-detail", pk=card.pk)
    return _browser_form(request, form, "Edit card", reverse("card-detail", kwargs={"pk": pk}))


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def card_task_create(request, pk):
    company = current_company(request)
    card = get_object_or_404(_cards(request, company), pk=pk)
    form = CardTaskForm(
        request.POST if request.method == "POST" else None,
        initial={"date": card.anchor_date or timezone.localdate()},
    )
    if request.method == "POST" and _unchanged_workspace(request, form, company):
        data = form.cleaned_data
        payload = {
            "description": data["description"], "instructions": data["instructions"],
            "requiresFile": data["requires_file"],
        }
        optional = {
            "date": data["date"].isoformat() if data["date"] else "",
            "instructionsUrl": data["instructions_url"],
            "requiredLinkName": data["required_link_name"],
        }
        payload.update({key: value for key, value in optional.items() if value})
        try:
            workflow.create_card_task(card, request.user, payload)
        except workflow.CardValidationError as error:
            _validation(form, error)
        else:
            return redirect("card-detail", pk=card.pk)
    return _browser_form(request, form, "Add task", reverse("card-detail", kwargs={"pk": pk}))


@login_required
@never_cache
@require_safe
def templates(request, pk=None):
    company = current_company(request)
    template_id = request.GET.get("templateId")
    if pk is None and template_id and template_id.isascii() and template_id.isdecimal() and len(template_id) <= 18:
        return redirect("template-detail", pk=int(template_id))
    selected = get_object_or_404(_templates(request, company), pk=pk) if pk else None
    return render(request, "work/workflow_templates.html", {"surface_data": _surface_data(request, company, selected=selected)})


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def template_new(request):
    company = current_company(request)
    form = WorkflowTemplateForm(request.POST if request.method == "POST" else None)
    form.fields["sop"].choices = [("", "No SOP"), *[(sop.slug, sop.title) for sop in sop_records(request.user, company)]]
    if request.method == "POST" and _unchanged_workspace(request, form, company):
        data = form.cleaned_data
        payload = {
            "name": data["name"], "type": data["type"], "instructions": data["instructions"],
            "taskDefinitions": data["task_definitions"], "sop": data["sop"] or None,
        }
        try:
            template = workflow.save_workflow_template(request.user, company, payload)
        except workflow.CardValidationError as error:
            _validation(form, error)
        else:
            return redirect("template-detail", pk=template.pk)
    return _browser_form(request, form, "New template", "templates", extra={"button_label": "Create template"})


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def template_delete(request, pk):
    company = current_company(request)
    template = get_object_or_404(_templates(request, company), pk=pk)
    error = None
    workspace = str(company.pk) if company else "personal"
    if request.method == "POST":
        if request.POST.get("workspace") != workspace:
            error = "The active workspace changed. Reload the page before deleting."
        else:
            try:
                version = int(request.POST.get("version", ""))
                workflow.delete_workflow_template(template, {"expectedVersion": version})
            except workflow.CardValidationError as exception:
                error = " ".join(exception.messages)
            except ValueError:
                error = "Refresh the template and try again."
            else:
                return redirect("templates")
    return render(request, "work/workflow_forms/delete.html", {
        "record": template, "error": error, "back": "templates", "workspace": workspace,
    }, status=409 if error else 200)
