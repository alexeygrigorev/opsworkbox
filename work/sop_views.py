import json

from django import forms
from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from .company import current_company, work_records
from .models import TaskTemplate
from .sop_tree import (
    MAX_SOP_DEPTH, SOPTreeError, delete_sop, resolve_sop, save_sop, sop_key, sop_lineage, sop_payload, sop_records, sop_url,
)


class SOPPageForm(forms.Form):
    title = forms.CharField(max_length=180)
    body = forms.CharField(required=False, widget=forms.Textarea)
    parent = forms.ChoiceField(required=False, label="Parent page")


def _page(request, path):
    try:
        return resolve_sop(request.user, current_company(request), path, strict_path=True)
    except SOPTreeError as error:
        raise Http404 from error


def catalog_documents(user, company):
    return [
        {
            "id": sop.slug,
            "title": sop.title,
            "path": sop_url(sop),
            "parent_id": sop.parent.slug if sop.parent else "",
        }
        for sop in sop_records(user, company)
    ]


@login_required
def catalog(request):
    return render(request, "work/sop_catalog.html", {"docs": catalog_documents(request.user, current_company(request))})


@login_required
def detail(request, sop_path):
    company = current_company(request)
    sop = _page(request, sop_path)
    return render(request, "work/sop.html", {
        "sop": sop,
        "key": sop_key(sop),
        "ancestors": [{"title": item.title, "path": sop_url(item)} for item in sop_lineage(sop)[:-1]],
        "subpages": [{"title": child.title, "path": sop_url(child)} for child in sop.subpages.all()],
        "can_add_subpage": len(sop_lineage(sop)) < MAX_SOP_DEPTH,
        "templates": work_records(TaskTemplate, request.user, company).filter(sop=sop),
    })


@login_required
@require_http_methods(["GET", "POST"])
def edit(request, sop_path=None):
    company = current_company(request)
    sop = _page(request, sop_path) if sop_path else None
    initial = sop_payload(sop) if sop else {"parent": request.GET.get("parent", "")}
    form = SOPPageForm(request.POST if request.method == "POST" else None, initial=initial)
    choices = [("", "Top-level / No parent")]
    for candidate in sop_records(request.user, company):
        lineage = sop_lineage(candidate)
        if len(lineage) < MAX_SOP_DEPTH and (sop is None or all(item.pk != sop.pk for item in lineage)):
            choices.append((candidate.slug, " / ".join(item.title for item in lineage)))
    form.fields["parent"].choices = choices
    if request.method == "POST" and form.is_valid():
        try:
            item = save_sop(request.user, company, form.cleaned_data, sop=sop)
        except SOPTreeError as error:
            form.add_error(error.field, str(error))
        else:
            return redirect(sop_url(item))
    return render(request, "work/sop_editor.html", {"form": form, "sop": sop, "key": sop_path})


@login_required
@require_http_methods(["GET", "POST"])
def delete(request, sop_path):
    company = current_company(request)
    sop = _page(request, sop_path)
    error = None
    if request.method == "POST":
        try:
            delete_sop(request.user, company, sop)
        except SOPTreeError as exception:
            error = str(exception)
        else:
            return redirect("sops")
    return render(request, "work/sop_delete.html", {"sop": sop, "error": error, "key": sop_path}, status=409 if error else 200)


@require_POST
@never_cache
def move(request):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Login required."}, status=401)
    company = current_company(request)
    workspace = str(company.pk) if company else "personal"
    if request.headers.get("X-OpsWorkbox-Company") != workspace:
        return JsonResponse({"error": "The active workspace changed. Reload the page."}, status=409)
    try:
        data = json.loads(request.body)
        if not isinstance(data, dict) or set(data) != {"path", "new_parent"}:
            raise ValueError
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({"error": "Enter a page and its new parent."}, status=400)
    try:
        item = resolve_sop(request.user, company, data["path"], strict_path=True)
        item = save_sop(request.user, company, {"parent": data["new_parent"]}, sop=item)
    except SOPTreeError as error:
        return JsonResponse({"error": str(error)}, status=error.status)
    return JsonResponse({"page": sop_payload(item)})
