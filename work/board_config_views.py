from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .board_config import DEFAULT_STAGE_LABELS, BoardSettingsError, board_stage_labels, save_board_stage_labels
from .company import current_company
from .company_models import Membership


class BoardSettingsForm(forms.Form):
    first = forms.CharField(label="First column", max_length=48)
    second = forms.CharField(label="Second column", max_length=48)
    third = forms.CharField(label="Third column", max_length=48)

    fields_by_stage = dict(zip(DEFAULT_STAGE_LABELS, ("first", "second", "third"), strict=True))

    def stage_labels(self):
        return {stage: self.cleaned_data[field] for stage, field in self.fields_by_stage.items()}


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def board_settings(request):
    company = current_company(request)
    workspace = str(company.pk) if company else "personal"
    can_edit = company is None or request.user.is_staff or Membership.objects.filter(
        company=company, user=request.user, role=Membership.Role.ADMIN,
    ).exists()
    labels = board_stage_labels(request.user, company)
    form = BoardSettingsForm(
        request.POST if request.method == "POST" else None,
        initial={field: labels[stage] for stage, field in BoardSettingsForm.fields_by_stage.items()},
    )
    status = 200
    if request.method == "POST":
        if request.POST.get("workspace") != workspace:
            form.add_error(None, "The active workspace changed. Reload the page before saving.")
            status = 409
        elif form.is_valid():
            try:
                save_board_stage_labels(request.user, company, form.stage_labels())
            except BoardSettingsError as error:
                form.add_error(BoardSettingsForm.fields_by_stage.get(error.field), str(error))
                status = error.status
            else:
                messages.success(request, "Card board column names saved.")
                return redirect("board-settings")
    return render(request, "work/board_settings.html", {
        "form": form, "stage_labels": [labels[stage] for stage in DEFAULT_STAGE_LABELS],
        "workspace": workspace, "can_edit": can_edit,
    }, status=status)
