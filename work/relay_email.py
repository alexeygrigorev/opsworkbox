import http.client
import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from django.views.decorators.debug import sensitive_variables

DEFAULT_RELAY_URL = "https://relay.datatalks.club"
DEFAULT_TEMPLATE = "opsworkbox-company-invitation"
TIMEOUT_SECONDS = 8
MAX_RESPONSE_BYTES = 64 * 1024


class RelayEmailError(Exception):
    def __init__(self, message, *, retryable=False):
        super().__init__(message)
        self.retryable = retryable


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        return None


def relay_origin():
    url = os.environ.get("OPSWORKBOX_RELAY_URL", DEFAULT_RELAY_URL).strip().rstrip("/")
    try:
        origin = urlsplit(url)
        if (
            origin.scheme == "https"
            and origin.hostname
            and origin.username is None
            and origin.password is None
            and not (origin.path or origin.query or origin.fragment)
        ):
            return url
    except ValueError:
        pass
    raise RelayEmailError("The invitation email service URL must be an HTTPS origin.")


@sensitive_variables("api_key", "recipient", "invite_url", "request", "payload")
def send_invitation(recipient, company_name, invite_url, *, invitation_id):
    """Submit one invitation to Relay and return its message ID."""
    api_key = os.environ.get("OPSWORKBOX_RELAY_API_KEY", "").strip()
    if not api_key:
        raise RelayEmailError("The invitation email service is not configured.")
    template = os.environ.get("OPSWORKBOX_RELAY_TEMPLATE_KEY", DEFAULT_TEMPLATE).strip()
    if not template:
        raise RelayEmailError("The invitation email template is not configured.")

    payload = {
        "email": recipient,
        "from_email": "invites",
        "template_key": template,
        "idempotency_key": f"opsworkbox-company-invitation-{invitation_id}",
        "context": {"company_name": " ".join(company_name.splitlines()), "invite_url": invite_url},
    }
    request = Request(
        f"{relay_origin()}/api/transactional/send",
        data=json.dumps(payload).encode(),
        headers={
            "Accept": "application/json",
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with build_opener(NoRedirect()).open(request, timeout=TIMEOUT_SECONDS) as response:
            content = response.read(MAX_RESPONSE_BYTES + 1)
            if len(content) > MAX_RESPONSE_BYTES:
                raise ValueError("Unexpected response size")
            result = json.loads(content)
    except HTTPError as exc:
        exc.close()
        if exc.code in {408, 429} or exc.code >= 500:
            raise RelayEmailError("The invitation email service is temporarily unavailable.", retryable=True) from None
        if exc.code == 409:
            raise RelayEmailError("The invitation email could not be sent to this address.") from None
        raise RelayEmailError(f"The invitation email service rejected the request ({exc.code}).") from None
    except (URLError, OSError, http.client.HTTPException):
        raise RelayEmailError("The invitation email service could not be reached.", retryable=True) from None
    except ValueError:
        raise RelayEmailError("The invitation email service returned an invalid response.", retryable=True) from None

    message = result.get("message") if isinstance(result, dict) else None
    message_id = message.get("id") if isinstance(message, dict) else None
    if isinstance(message_id, bool) or not isinstance(message_id, (int, str)) or not message_id:
        raise RelayEmailError("The invitation email service returned an invalid response.", retryable=True)
    if message.get("status") in ("failed", "skipped", "bounced", "complained"):
        raise RelayEmailError("The invitation email could not be sent to this address.")
    return str(message_id)
