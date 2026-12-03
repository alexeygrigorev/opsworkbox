import json

from allauth.account.models import EmailAddress
from django import forms
from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST

from .company import (
    CompanyAccessError,
    InvitationError,
    accept_invitation,
    company_membership,
    create_company,
    create_invitation,
    find_invitation,
    reserve_invitation_email,
)
from .company_models import Membership
from .device_auth import authenticate_api
from .relay_email import RelayEmailError, send_invitation


class CompanyForm(forms.Form):
    name = forms.CharField(max_length=180, widget=forms.TextInput(attrs={"class": "dk-input"}))


class InvitationForm(forms.Form):
    email = forms.EmailField(required=False, label="Email address (optional)")


def _issue_invitation(request, membership, email):
    code, invitation = create_invitation(membership)
    url = request.build_absolute_uri(reverse("company-invite-accept", args=[code]))
    delivery = {}
    if email:
        user = membership.user
        if not (user.is_staff or EmailAddress.objects.filter(user=user, verified=True).exists()):
            delivery = {"email_status": "failed", "email_error": "Verify your own email to send invitation emails."}
        elif not reserve_invitation_email(invitation, user):
            delivery = {"email_status": "failed", "email_error": "You have reached the daily invitation email limit."}
        else:
            try:
                send_invitation(email, membership.company.name, url, invitation_id=invitation.token_hash)
            except RelayEmailError as error:
                delivery = {"email_status": "failed", "email_error": str(error)}
            else:
                delivery = {"email_status": "queued"}
    return url, invitation.expires_at, delivery


@login_required
@require_http_methods(["GET", "POST"])
def companies(request):
    form = CompanyForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        membership = create_company(request.user, form.cleaned_data["name"])
        request.session["opsworkbox_company"] = membership.company_id
        return redirect("company-detail", pk=membership.company_id)
    memberships = Membership.objects.filter(user=request.user).select_related("company").order_by("company__name")
    return render(request, "work/companies.html", {"memberships": memberships, "form": form})


def _web_membership(user, pk):
    try:
        return company_membership(user, pk)
    except CompanyAccessError as error:
        raise Http404 from error


def _members(company):
    return Membership.objects.filter(company=company).select_related("user").order_by("user__username", "pk")


@login_required
@require_http_methods(["GET", "POST"])
@never_cache
def company_detail(request, pk):
    membership = _web_membership(request.user, pk)
    form = InvitationForm(request.POST if request.method == "POST" else None)
    context = {"membership": membership, "members": _members(membership.company), "form": form}
    if request.method == "POST":
        if membership.role != Membership.Role.ADMIN:
            raise Http404
        if form.is_valid():
            url, expires_at, delivery = _issue_invitation(request, membership, form.cleaned_data["email"])
            context.update(invite_url=url, invite_expires=expires_at, **delivery)
    return render(request, "work/company.html", context)


@login_required
@require_POST
def switch_company(request):
    company_id = request.POST.get("company")
    if company_id:
        membership = _web_membership(request.user, company_id)
        request.session["opsworkbox_company"] = membership.company_id
    else:
        request.session.pop("opsworkbox_company", None)
    return redirect("cards")


@login_required
@require_http_methods(["GET", "POST"])
@never_cache
def invitation_page(request, code):
    try:
        if request.method == "POST":
            membership = accept_invitation(request.user, code)
            request.session["opsworkbox_company"] = membership.company_id
            return redirect("company-detail", pk=membership.company_id)
        invitation = find_invitation(code)
    except InvitationError:
        return render(request, "work/invitation.html", status=404)
    return render(request, "work/invitation.html", {"invitation": invitation})


def _membership_data(membership):
    return {"id": membership.company_id, "name": membership.company.name, "role": membership.role}


def _body(request):
    try:
        value = json.loads(request.body)
    except (ValueError, UnicodeDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _api_user(request):
    token = authenticate_api(request)
    return token.user if token else None


def _unauthorized():
    response = JsonResponse({"error": "unauthorized"}, status=401)
    response["WWW-Authenticate"] = "Bearer"
    return response


@csrf_exempt
@require_http_methods(["GET", "POST"])
@never_cache
def api_companies(request):
    user = _api_user(request)
    if user is None:
        return _unauthorized()
    if request.method == "GET":
        memberships = Membership.objects.filter(user=user).select_related("company").order_by("company__name")
        return JsonResponse({"results": [_membership_data(membership) for membership in memberships]})
    name = _body(request).get("name")
    form = CompanyForm({"name": name if isinstance(name, str) else ""})
    if not form.is_valid():
        return JsonResponse({"error": "validation_error", "fields": dict(form.errors)}, status=400)
    return JsonResponse(_membership_data(create_company(user, form.cleaned_data["name"])), status=201)


@csrf_exempt
@require_POST
@never_cache
def api_invite(request, pk):
    user = _api_user(request)
    if user is None:
        return _unauthorized()
    try:
        membership = company_membership(user, pk)
    except CompanyAccessError:
        return JsonResponse({"error": "not_found"}, status=404)
    if membership.role != Membership.Role.ADMIN:
        return JsonResponse({"error": "not_found"}, status=404)
    email = _body(request).get("email", "")
    if not isinstance(email, str):
        return JsonResponse({"error": "validation_error", "fields": {"email": ["Enter a valid email address."]}}, status=400)
    form = InvitationForm({"email": email})
    if not form.is_valid():
        return JsonResponse({"error": "validation_error", "fields": dict(form.errors)}, status=400)
    url, expires_at, delivery = _issue_invitation(request, membership, form.cleaned_data["email"])
    return JsonResponse({"url": url, "expires_at": expires_at, **delivery}, status=201)


@csrf_exempt
@require_POST
@never_cache
def api_accept(request):
    user = _api_user(request)
    if user is None:
        return _unauthorized()
    code = _body(request).get("code")
    if not isinstance(code, str) or not code:
        return JsonResponse({"error": "validation_error", "fields": {"code": ["Enter an invitation code."]}}, status=400)
    try:
        membership = accept_invitation(user, code)
    except InvitationError:
        return JsonResponse({"error": "not_found"}, status=404)
    return JsonResponse(_membership_data(membership))


@require_http_methods(["GET"])
@never_cache
def api_members(request, pk):
    user = _api_user(request)
    if user is None:
        return _unauthorized()
    try:
        membership = company_membership(user, pk)
    except CompanyAccessError:
        return JsonResponse({"error": "not_found"}, status=404)
    return JsonResponse({
        "results": [
            {"id": member.user_id, "username": member.user.get_username(), "role": member.role}
            for member in _members(membership.company)
        ],
    })
