import ipaddress
import json
import re
import secrets
from datetime import timedelta
from urllib.parse import urlencode

from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import redirect_to_login
from django.core import signing
from django.db import IntegrityError, transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods, require_POST

from .models import APIToken, DeviceAuthorization

DEVICE_SECONDS = 10 * 60
TOKEN_SECONDS = 30 * 24 * 60 * 60
POLL_INTERVAL = 5
USER_CODE_ALPHABET = "BCDFGHJKMNPQRSTWXZ23456789"
USER_CODE_RE = re.compile(f"[{USER_CODE_ALPHABET}]{{8}}")
USER_CODE_SEPARATORS = re.compile(r"[\s\-‐-―−._]")
OPAQUE_CODE_RE = re.compile(r"[A-Za-z0-9_-]{43}")
REVIEW_SALT = "opsworkbox.device-review"


def secret_digest(purpose, value):
    return salted_hmac(f"opsworkbox.{purpose}", value, algorithm="sha256").hexdigest()


def request_ip(request):
    try:
        return str(ipaddress.ip_address(request.META.get("REMOTE_ADDR", "")))
    except ValueError:
        return None


def read_object(request):
    try:
        data = json.loads(request.body or b"{}")
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def normalize_code(value):
    code = USER_CODE_SEPARATORS.sub("", value).upper()
    return code if USER_CODE_RE.fullmatch(code) else ""


def formatted_code(code):
    return f"{code[:4]}-{code[4:]}" if code else ""


def device_url(code):
    url = reverse("device-login")
    return f"{url}?{urlencode({'code': formatted_code(code)})}" if code else url


@sensitive_variables("authorization", "value")
def authenticate_api(request):
    authorization = request.headers.get("Authorization", "")
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() != "bearer" or not OPAQUE_CODE_RE.fullmatch(value):
        return None
    return (
        APIToken.objects.select_related("user")
        .filter(digest=secret_digest("api-token", value), expires_at__gt=timezone.now(), user__is_active=True)
        .first()
    )


def api_error(error, status=400):
    return JsonResponse({"error": error}, status=status)


@csrf_exempt
@never_cache
@require_POST
@sensitive_variables("device_code", "user_code")
def device_start(request):
    data = read_object(request)
    device_name = data.get("device_name", "") if data is not None else None
    if not isinstance(device_name, str) or len(device_name) > 120:
        return api_error("invalid_request")
    device_name = "".join(char for char in device_name if char.isprintable()).strip()
    now = timezone.now()
    for _ in range(3):
        device_code = secrets.token_urlsafe(32)
        user_code = "".join(secrets.choice(USER_CODE_ALPHABET) for _ in range(8))
        try:
            with transaction.atomic():
                DeviceAuthorization.objects.create(
                    device_digest=secret_digest("device-code", device_code),
                    user_code_digest=secret_digest("user-code", user_code),
                    device_name=device_name,
                    requested_from=request_ip(request),
                    created_at=now,
                    expires_at=now + timedelta(seconds=DEVICE_SECONDS),
                    next_poll_at=now + timedelta(seconds=POLL_INTERVAL),
                    poll_interval=POLL_INTERVAL,
                )
        except IntegrityError:
            continue
        return JsonResponse({
            "device_code": device_code,
            "user_code": formatted_code(user_code),
            "verification_uri": request.build_absolute_uri(device_url("")),
            "verification_uri_complete": request.build_absolute_uri(device_url(user_code)),
            "expires_in": DEVICE_SECONDS,
            "interval": POLL_INTERVAL,
        })
    return api_error("temporarily_unavailable", status=503)


@csrf_exempt
@never_cache
@require_POST
@sensitive_variables("data", "device_code", "access_token")
def device_poll(request):
    data = read_object(request)
    device_code = data.get("device_code") if data is not None else None
    if not isinstance(device_code, str) or not OPAQUE_CODE_RE.fullmatch(device_code):
        return api_error("invalid_request")

    with transaction.atomic():
        grant = (
            DeviceAuthorization.objects.select_for_update()
            .filter(device_digest=secret_digest("device-code", device_code))
            .first()
        )
        now = timezone.now()
        if grant is None or grant.expires_at <= now or grant.redeemed:
            return api_error("expired_token")
        if grant.denied:
            return api_error("access_denied")
        if now < grant.next_poll_at:
            grant.poll_interval = min(grant.poll_interval + POLL_INTERVAL, DEVICE_SECONDS)
            grant.next_poll_at = now + timedelta(seconds=grant.poll_interval)
            grant.save(update_fields=["poll_interval", "next_poll_at"])
            return api_error("slow_down")
        if not grant.approved_by_id:
            grant.next_poll_at = now + timedelta(seconds=grant.poll_interval)
            grant.save(update_fields=["next_poll_at"])
            return api_error("authorization_pending")
        if not grant.approved_by.is_active:
            return api_error("access_denied")

        access_token = secrets.token_urlsafe(32)
        APIToken.objects.create(
            user=grant.approved_by,
            digest=secret_digest("api-token", access_token),
            device_name=grant.device_name,
            expires_at=now + timedelta(seconds=TOKEN_SECONDS),
        )
        grant.redeemed = True
        grant.save(update_fields=["redeemed"])
    return JsonResponse({"access_token": access_token, "token_type": "Bearer", "expires_in": TOKEN_SECONDS})


@csrf_exempt
@never_cache
@require_POST
def device_revoke(request):
    token = authenticate_api(request)
    if token is None:
        response = api_error("invalid_token", status=401)
        response["WWW-Authenticate"] = 'Bearer error="invalid_token"'
        return response
    token.delete()
    return HttpResponse(status=204)


def has_different_ip(request, grant):
    browser_ip = request_ip(request)
    return bool(browser_ip and grant.requested_from and browser_ip != grant.requested_from)


def review_context(request, grant, code, *, acknowledgement_required=False):
    return {
        "confirmation_code": formatted_code(code),
        "review_token": signing.dumps([request.user.pk, grant.pk], salt=REVIEW_SALT),
        "grant": grant,
        "different_ip": has_different_ip(request, grant),
        "acknowledgement_required": acknowledgement_required,
        "expires_in": max(0, int((grant.expires_at - timezone.now()).total_seconds())),
        "token_days": TOKEN_SECONDS // 86400,
    }


def confirmed_review(request, grant):
    try:
        confirmation = signing.loads(request.POST.get("review_token", ""), salt=REVIEW_SALT, max_age=DEVICE_SECONDS)
    except signing.BadSignature:
        return False
    return confirmation == [request.user.pk, grant.pk]


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
@sensitive_post_parameters("user_code", "review_token")
@sensitive_variables("code", "context")
def device_login(request):
    if request.method == "GET":
        code = normalize_code(request.GET.get("code", ""))
        return render(
            request, "work/device_login.html",
            {"prefill": formatted_code(code), "expired": request.GET.get("expired") == "1"},
        )

    code = normalize_code(request.POST.get("user_code", ""))
    action = request.POST.get("action", "")
    if code and action in {"review", "approve", "deny"}:
        with transaction.atomic():
            grant = (
                DeviceAuthorization.objects.select_for_update()
                .filter(
                    user_code_digest=secret_digest("user-code", code),
                    expires_at__gt=timezone.now(),
                    approved_by__isnull=True,
                    denied=False,
                )
                .first()
            )
            if grant is not None and action == "review":
                context = review_context(request, grant, code)
                return render(request, "work/device_login.html", context)
            if grant is not None and confirmed_review(request, grant):
                if action == "approve":
                    if has_different_ip(request, grant) and request.POST.get("acknowledge") != "yes":
                        context = review_context(request, grant, code, acknowledgement_required=True)
                        return render(request, "work/device_login.html", context, status=400)
                    grant.approved_by = request.user
                    grant.save(update_fields=["approved_by"])
                else:
                    grant.denied = True
                    grant.save(update_fields=["denied"])
                return render(request, "work/device_login.html", {"decision": action})

    return render(request, "work/device_login.html", {"invalid_code": True}, status=404)


@never_cache
@login_required
@require_POST
@sensitive_post_parameters("user_code")
def device_switch_account(request):
    target = device_url(normalize_code(request.POST.get("user_code", "")))
    logout(request)
    return redirect_to_login(target)


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def device_sessions(request):
    tokens = APIToken.objects.filter(user=request.user, expires_at__gt=timezone.now())
    if request.method == "POST":
        token_id = request.POST.get("token_id", "")
        if not re.fullmatch(r"[0-9]{1,18}", token_id):
            return HttpResponse(status=400)
        get_object_or_404(tokens, pk=token_id).delete()
        return redirect("device-sessions")
    return render(request, "work/device_sessions.html", {"tokens": tokens})
