from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from .company import current_company, work_records
from .forms import ScheduleForm, SOPForm, TaskForm, TemplateForm
from .models import SOP, Schedule, Task, TaskTemplate
from .recurrence import generate_due_tasks


@login_required
def tasks(request):
    company = current_company(request)
    generate_due_tasks(owner=request.user, company=company)
    records = work_records(Task, request.user, company).select_related("template", "schedule")
    return render(request, "work/tasks.html", {"tasks": records})


@login_required
def sops(request):
    return render(request, "work/sops.html", {"sops": work_records(SOP, request.user, current_company(request))})


@login_required
def templates(request):
    records = work_records(TaskTemplate, request.user, current_company(request)).select_related("sop")
    return render(request, "work/templates.html", {"templates": records})


@login_required
def schedules(request):
    records = work_records(Schedule, request.user, current_company(request)).select_related("template")
    return render(request, "work/schedules.html", {"schedules": records})


def record_form(request, form_class, instance, title, back, *, delete=None, **form_options):
    form = form_class(request.POST if request.method == "POST" else None, instance=instance, **form_options)
    if request.method == "POST" and form.is_valid():
        record = form.save(commit=False)
        if record.pk is None:
            if isinstance(record, Schedule):
                record.next_due = record.starts_on
            record.save()
        elif form.changed_data:
            record.save(update_fields=form.changed_data)
        return redirect(back)
    delete_url = reverse(delete, args=[instance.pk]) if delete and instance.pk else None
    return render(
        request, "work/form.html", {"form": form, "title": title, "back": back, "delete_url": delete_url}
    )


@login_required
@require_http_methods(["GET", "POST"])
def sop_form(request, pk=None):
    sop = get_object_or_404(work_records(SOP, request.user, current_company(request)), pk=pk) if pk else SOP(
        owner=request.user, company=current_company(request)
    )
    return record_form(request, SOPForm, sop, "Edit SOP" if pk else "New SOP", "sops", delete="sop-delete")


@login_required
def sop_detail(request, pk):
    company = current_company(request)
    sop = get_object_or_404(work_records(SOP, request.user, company), pk=pk)
    linked_templates = work_records(TaskTemplate, request.user, company).filter(sop=sop)
    return render(request, "work/sop.html", {"sop": sop, "templates": linked_templates})


@login_required
@require_http_methods(["GET", "POST"])
def template_form(request, pk=None):
    company = current_company(request)
    template = (
        get_object_or_404(work_records(TaskTemplate, request.user, company), pk=pk)
        if pk else TaskTemplate(owner=request.user, company=company)
    )
    return record_form(
        request, TemplateForm, template, "Edit template" if pk else "New template", "templates",
        delete="template-delete", owner=request.user, company=company,
    )


def work_instance(request, model, pk, template_id):
    company = current_company(request)
    if pk:
        return get_object_or_404(work_records(model, request.user, company), pk=pk)
    if template_id:
        template = get_object_or_404(work_records(TaskTemplate, request.user, company), pk=template_id)
        return model(
            owner=request.user, company=company, template=template,
            title=template.title, instructions=template.instructions,
        )
    return model(owner=request.user, company=company)


@login_required
@require_http_methods(["GET", "POST"])
def task_form(request, pk=None, template_id=None):
    task = work_instance(request, Task, pk, template_id)
    return record_form(request, TaskForm, task, "Edit task" if pk else "New task", "tasks", delete="task-delete")


@login_required
@require_http_methods(["GET", "POST"])
def schedule_form(request, pk=None, template_id=None):
    schedule = work_instance(request, Schedule, pk, template_id)
    title = "Edit recurring task" if pk else "New recurring task"
    return record_form(request, ScheduleForm, schedule, title, "schedules", delete="schedule-delete")


@login_required
@require_POST
def set_task_completion(request, pk):
    task = get_object_or_404(work_records(Task, request.user, current_company(request)), pk=pk)
    task.completed = request.POST.get("completed") == "true"
    task.save(update_fields=["completed"])
    return redirect("tasks")


@login_required
@require_http_methods(["GET", "POST"])
def delete_record(request, pk, model, back):
    record = get_object_or_404(work_records(model, request.user, current_company(request)), pk=pk)
    if request.method == "POST":
        record.delete()
        return redirect(back)
    return render(request, "work/delete.html", {"record": record, "back": back})
