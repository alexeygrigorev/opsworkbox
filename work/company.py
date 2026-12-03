import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from .company_models import Company, Invitation, Membership


class CompanyAccessError(Exception):
    pass


class InvitationError(Exception):
    pass


def work_records(model, user, company):
    if company is None:
        return model.objects.filter(company__isnull=True, owner=user)
    return model.objects.filter(company=company)


def company_membership(user, company_id):
    if not isinstance(company_id, (int, str)) or not str(company_id).isascii() or not str(company_id).isdecimal():
        raise CompanyAccessError
    company_id = str(company_id).lstrip("0") or "0"
    if len(company_id) > 19 or int(company_id) > 2**63 - 1:
        raise CompanyAccessError
    membership = Membership.objects.select_related("company").filter(user=user, company_id=company_id).first()
    if membership is None:
        raise CompanyAccessError
    return membership


def api_company(request, user):
    company_id = request.headers.get("X-OpsWorkbox-Company")
    return company_membership(user, company_id).company if company_id is not None else None


def current_company(request):
    if not hasattr(request, "_opsworkbox_company"):
        company_id = request.session.get("opsworkbox_company")
        try:
            company = company_membership(request.user, company_id).company if company_id else None
        except CompanyAccessError:
            request.session.pop("opsworkbox_company", None)
            company = None
        request._opsworkbox_company = company
    return request._opsworkbox_company


def workspace_context(request):
    context = {"google_sign_in_enabled": settings.GOOGLE_SIGN_IN_ENABLED}
    if request.user.is_authenticated:
        context["current_company"] = current_company(request)
    return context


@transaction.atomic
def create_company(user, name):
    company = Company.objects.create(name=name)
    return Membership.objects.create(company=company, user=user, role=Membership.Role.ADMIN)


def _token_hash(code):
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def create_invitation(membership):
    if membership.role != Membership.Role.ADMIN:
        raise CompanyAccessError
    code = secrets.token_urlsafe(32)
    invitation = Invitation.objects.create(
        company=membership.company, token_hash=_token_hash(code), expires_at=timezone.now() + timedelta(days=7)
    )
    return code, invitation


@transaction.atomic
def reserve_invitation_email(invitation, user):
    get_user_model().objects.select_for_update().get(pk=user.pk)
    now = timezone.now()
    attempts = Invitation.objects.filter(email_requested_by=user, email_requested_at__gt=now - timedelta(days=1))
    if attempts.count() >= 10:
        return False
    invitation.email_requested_by = user
    invitation.email_requested_at = now
    invitation.save(update_fields=["email_requested_by", "email_requested_at"])
    return True


def find_invitation(code):
    if len(code) > 64:
        raise InvitationError
    invitation = Invitation.objects.select_related("company").filter(token_hash=_token_hash(code)).first()
    if invitation is None or invitation.accepted_at is not None or invitation.expires_at <= timezone.now():
        raise InvitationError
    return invitation


@transaction.atomic
def accept_invitation(user, code):
    if len(code) > 64:
        raise InvitationError
    invitation = Invitation.objects.select_for_update().filter(token_hash=_token_hash(code)).first()
    now = timezone.now()
    if invitation is None or invitation.expires_at <= now:
        raise InvitationError
    membership = Membership.objects.filter(user=user, company_id=invitation.company_id).first()
    if invitation.accepted_at is not None:
        if invitation.accepted_by_id == user.pk and membership is not None:
            return membership
        raise InvitationError
    if membership is not None:
        return membership
    membership, _ = Membership.objects.get_or_create(company=invitation.company, user=user)
    invitation.accepted_at = now
    invitation.accepted_by = user
    invitation.save(update_fields=["accepted_at", "accepted_by"])
    return membership
