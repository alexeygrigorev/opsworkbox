"""Shared HTTP transport and credential storage for the CLI and MCP server."""

import ipaddress
import json
import os
import re
import tempfile
import time
from hashlib import sha256
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

DEFAULT_URL = "http://127.0.0.1:8743"
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
STAGE_ALIASES = {"todo": "preparation", "in-progress": "announced", "wrap-up": "after-event"}
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9._~+/-]+=*")


class ClientError(Exception):
    """An API request or local configuration failed."""


class ConnectionError(ClientError):
    """The API could not be reached."""


class APIError(ClientError):
    def __init__(self, status, payload):
        self.status = status
        self.code = payload.get("error")
        self.details = payload.get("fields") or payload.get("errors")
        message = payload.get("error_description") or payload.get("message") or self.code
        if status == 401 and self.code not in ("authorization_pending", "slow_down"):
            message = f"{message}. Run opsworkbox_cli login again" if message else "Run opsworkbox_cli login"
        super().__init__(f"HTTP {status}: {message}" if message else f"HTTP {status}")
        if self.details:
            self.args = (f"{self.args[0]} ({json.dumps(self.details, ensure_ascii=False)})",)


def server_origin(url):
    try:
        parts = urlsplit(url)
        hostname = parts.hostname
        port = parts.port
    except ValueError as exc:
        raise ClientError("Invalid OpsWorkbox URL.") from exc
    if (
        not hostname
        or parts.username is not None
        or parts.password is not None
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
        or parts.scheme not in ("http", "https")
        or any(character.isspace() for character in url)
    ):
        raise ClientError("Use the OpsWorkbox server origin, such as https://opsworkbox.example.")
    if parts.scheme == "http":
        try:
            loopback = ipaddress.ip_address(hostname).is_loopback
        except ValueError:
            loopback = hostname == "localhost"
        if not loopback:
            raise ClientError("Use HTTPS for an OpsWorkbox server outside this computer.")
    try:
        display_host = f"[{hostname}]" if ":" in hostname else hostname.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise ClientError("Invalid OpsWorkbox hostname.") from exc
    default_port = 80 if parts.scheme == "http" else 443
    authority = f"{display_host}:{port}" if port is not None and port != default_port else display_host
    return f"{parts.scheme}://{authority}"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Client:
    def __init__(self, url=None, company_id=None, *, client_name=None):
        self.origin = server_origin(url if url is not None else os.environ.get("OPSWORKBOX_URL", DEFAULT_URL))
        self.client_name = client_name
        # A local HTTP server should be contacted directly, even with a system proxy configured.
        self.opener = (
            build_opener(NoRedirect(), ProxyHandler({}))
            if self.origin.startswith("http://")
            else build_opener(NoRedirect())
        )
        self.company_id = company_id if company_id is not None else os.environ.get("OPSWORKBOX_COMPANY")
        if self.company_id is not None:
            try:
                self.company_id = int(self.company_id)
            except ValueError as exc:
                raise ClientError("The company ID must be a positive integer.") from exc
            if self.company_id < 1:
                raise ClientError("The company ID must be a positive integer.")

    @property
    def credential_path(self):
        config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        origin_hash = sha256(self.origin.encode()).hexdigest()
        return config / "opsworkbox" / f"{origin_hash}.json"

    def read_credential(self):
        try:
            data = json.loads(self.credential_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, UnicodeError, ValueError) as exc:
            raise ClientError("Could not read the saved login. Run login to replace it.") from exc
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("token"), str)
            or type(data.get("expires_at")) not in (float, int)
        ):
            raise ClientError("The saved login is invalid. Run login to replace it.")
        return data

    def save_credential(self, token, lifetime):
        if not isinstance(token, str) or not TOKEN_PATTERN.fullmatch(token):
            raise ClientError("The server returned an invalid token.")
        if type(lifetime) is not int or lifetime <= 0:
            raise ClientError("The server returned an invalid token lifetime.")
        path = self.credential_path
        temporary_path = None
        try:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=path.parent, delete=False
            ) as file:
                temporary_path = Path(file.name)
                json.dump({"token": token, "expires_at": time.time() + lifetime}, file)
            temporary_path.replace(path)
        except OSError as exc:
            raise ClientError("Could not save your OpsWorkbox login.") from exc
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)

    def access_token(self):
        token = os.environ.get("OPSWORKBOX_TOKEN")
        if token:
            return token
        credential = self.read_credential()
        if credential is None or credential["expires_at"] <= time.time():
            raise ClientError("Run opsworkbox_cli login for this server or set OPSWORKBOX_TOKEN.")
        return credential["token"]

    def revoke_login(self):
        environment_token = os.environ.get("OPSWORKBOX_TOKEN")
        credential = self.read_credential() if not environment_token else None
        if environment_token or (credential and credential["expires_at"] > time.time()):
            try:
                self.request("POST", "device/revoke/", {}, auth=True)
            except APIError as exc:
                if exc.status != 401:
                    raise
        if not environment_token:
            try:
                self.credential_path.unlink(missing_ok=True)
            except OSError as exc:
                raise ClientError("Could not remove the saved login.") from exc

    def request(self, method, path, body=None, *, auth=True, use_company=False, multipart=None, download=False):
        headers = {"Accept": "application/json"}
        if self.client_name is not None:
            headers["X-OpsWorkbox-Client"] = self.client_name
        if use_company and self.company_id is not None:
            headers["X-OpsWorkbox-Company"] = str(self.company_id)
        data = None
        if multipart is not None:
            data, headers["Content-Type"] = multipart
        elif body is not None:
            try:
                data = json.dumps(body, allow_nan=False).encode()
            except (TypeError, ValueError, RecursionError) as exc:
                raise ClientError("Use JSON-compatible fields.") from exc
            headers["Content-Type"] = "application/json"
        if auth:
            token = self.access_token()
            if not TOKEN_PATTERN.fullmatch(token):
                raise ClientError("The OpsWorkbox token format is invalid.")
            headers["Authorization"] = f"Bearer {token}"
        request = Request(f"{self.origin}/api/v1/{path}", method=method, headers=headers, data=data)
        try:
            with self.opener.open(request, timeout=15) as response:
                if response.status == 204:
                    return None
                if download:
                    content = response.read(MAX_ATTACHMENT_BYTES + 1)
                    if len(content) > MAX_ATTACHMENT_BYTES:
                        raise ClientError("The attachment exceeds 10 MiB.")
                    return content
                result = json.load(response)
        except HTTPError as exc:
            with exc:
                try:
                    error = json.load(exc)
                except (ValueError, UnicodeError):
                    error = {}
            if 300 <= exc.code < 400:
                raise ClientError("The server redirected. Set the canonical OpsWorkbox URL.") from None
            raise APIError(exc.code, error if isinstance(error, dict) else {}) from None
        except (URLError, TimeoutError) as exc:
            raise ConnectionError(f"Could not reach OpsWorkbox at {self.origin}.") from exc
        except (ValueError, UnicodeError) as exc:
            raise ClientError("The server did not return valid JSON.") from exc
        if not isinstance(result, dict):
            raise ClientError("The server did not return a JSON object.")
        return result

    def list(self, resource, filters=None):
        path = f"{resource}/"
        if filters:
            path += "?" + urlencode(filters)
        return self.records(self.request("GET", path, use_company=resource != "companies"))

    @staticmethod
    def records(response):
        records = response.get("results")
        if not isinstance(records, list):
            raise ClientError("The server did not return a list of records.")
        return records

    def show(self, resource, record_id):
        return self.request("GET", resource_path(resource, record_id), use_company=True)

    def create(self, resource, data):
        return self.request("POST", f"{resource}/", data, use_company=resource != "companies")

    def update(self, resource, record_id, data, *, method="PATCH"):
        return self.request(method, resource_path(resource, record_id), data, use_company=True)

    def delete(self, resource, record_id, data=None):
        self.request("DELETE", resource_path(resource, record_id), data, use_company=True)

    def versioned(self, resource, record_id, data=None, expected_version=None):
        payload = dict(data or {})
        if expected_version is None:
            expected_version = payload.get("expectedVersion")
        if expected_version is None:
            record = self.show(resource, record_id)
            if resource == "cards":
                record = record.get("card", {})
            expected_version = record.get("version")
        if type(expected_version) is not int or expected_version < 1:
            raise ClientError("The server did not return a valid version. Supply --expected-version.")
        payload["expectedVersion"] = expected_version
        return payload

    def list_cards(self, *, status=None, stage=None, owner=None, mine=False, include_archived=False, limit=200):
        if mine and owner is not None:
            raise ClientError("Specify mine or owner.")
        filters = supplied_fields(
            status=status, stage=canonical_stage(stage), owner="me" if mine else owner, limit=limit,
            excludeArchived=None if include_archived or status else "true",
        )
        return self.list("cards", filters)

    def board_settings(self):
        return self.request("GET", "cards/settings/", use_company=True)

    def update_board_stage_labels(self, first, second, third):
        labels = {"preparation": first, "announced": second, "after-event": third}
        return self.request("PATCH", "cards/settings/", {"stageLabels": labels}, use_company=True)

    def card_tasks(self, card_id):
        return self.records(self.request("GET", f"cards/{card_id}/tasks/", use_company=True))

    def create_card_task(self, card_id, data):
        return self.request("POST", f"cards/{card_id}/tasks/", data, use_company=True)

    def card_action(self, card_id, action, data=None):
        method = "GET" if data is None else "POST"
        return self.request(method, f"cards/{card_id}/{action}/", data, use_company=True)

    def preview_card_template_update(self, card_id, target=None):
        data = {**target, "previewOnly": True} if target else None
        return self.card_action(card_id, "template-update", data)

    def apply_card_template_update(self, card_id, fields=None, expected_version=None):
        data = self.versioned("cards", card_id, fields, expected_version)
        if "previewToken" not in data:
            target = {key: data[key] for key in ("optionalGroups", "counts") if key in data}
            preview = self.preview_card_template_update(card_id, target).get("preview")
            token = preview.get("previewToken") if isinstance(preview, dict) else None
            if not isinstance(token, str):
                raise ClientError("The server did not return a Template update preview token.")
            data["previewToken"] = token
        return self.card_action(card_id, "template-update", data)

    def preview_card_template_updates(self, card_ids):
        return self.request("POST", "cards/template-updates/preview/", {"cardIds": card_ids}, use_company=True)

    def apply_card_template_updates(self, updates):
        return self.request("POST", "cards/template-updates/apply/", {"updates": updates}, use_company=True)

    def task_action(self, task_id, action, data):
        return self.request("POST", f"tasks/{task_id}/{action}/", data, use_company=True)

    def task_attachments(self, task_id):
        return self.records(self.request("GET", f"tasks/{task_id}/attachments/", use_company=True))

    def download_task_attachment(self, task_id, attachment_id):
        return self.request("GET", f"tasks/{task_id}/attachments/{attachment_id}/", use_company=True, download=True)

    def upload_task_attachment(self, task_id, filename, content, content_type, expected_version=None):
        if not isinstance(content, bytes) or not 1 <= len(content) <= MAX_ATTACHMENT_BYTES:
            raise ClientError("An attachment must contain 1 byte to 10 MiB.")
        if not filename or len(filename) > 255 or any(c in filename for c in ('\r', '\n', '\x00', '"', '/', '\\')):
            raise ClientError("Use a plain attachment filename.")
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.+_-]*/[a-zA-Z0-9][a-zA-Z0-9.+_-]*", content_type):
            raise ClientError("Use a valid attachment content type.")
        version = self.versioned("tasks", task_id, expected_version=expected_version)["expectedVersion"]
        boundary = uuid4().hex
        prefix = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="expectedVersion"\r\n\r\n{version}\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            f'Content-Type: {content_type}\r\n\r\n'
        ).encode()
        raw = prefix + content + f'\r\n--{boundary}--\r\n'.encode()
        return self.request(
            "POST", f"tasks/{task_id}/attachments/", use_company=True,
            multipart=(raw, f"multipart/form-data; boundary={boundary}"),
        )

    def delete_task_attachment(self, task_id, attachment_id, expected_version=None):
        data = self.versioned("tasks", task_id, expected_version=expected_version)
        return self.request("DELETE", f"tasks/{task_id}/attachments/{attachment_id}/", data, use_company=True)

    def template_id(self, reference):
        if type(reference) is int and reference > 0:
            return reference
        if not isinstance(reference, str) or not reference.strip():
            raise ClientError("Specify a template ID, type, or name.")
        if reference.isascii() and reference.isdecimal() and len(reference) <= 19 and int(reference) > 0:
            return int(reference)
        folded = reference.strip().casefold()
        matches = [
            template for template in self.list("templates")
            if folded in {str(template.get(field, "")).casefold() for field in ("name", "title", "type")}
        ]
        if len(matches) != 1:
            raise ClientError("Select exactly one template by ID, type, or name.")
        return matches[0]["id"]

    def list_company_members(self, company_id):
        response = self.request("GET", f"companies/{company_id}/members/")
        records = response.get("results")
        if not isinstance(records, list):
            raise ClientError("The server did not return a list of members.")
        return records

    def create_company_invitation(self, company_id, email=None):
        data = {"email": email} if email is not None else {}
        return self.request("POST", f"companies/{company_id}/invitations/", data)

    def accept_invitation(self, code_or_url):
        code = code_or_url.strip()
        try:
            parts = urlsplit(code)
            if parts.scheme or parts.netloc:
                origin = server_origin(f"{parts.scheme}://{parts.netloc}")
                if origin != self.origin:
                    raise ClientError("The invitation is for another OpsWorkbox server.")
                prefix = "/invitations/"
                if not parts.path.startswith(prefix):
                    raise ClientError("Use an OpsWorkbox invitation link or code.")
                code = parts.path[len(prefix):].rstrip("/")
        except ValueError as exc:
            raise ClientError("Use an OpsWorkbox invitation link or code.") from exc
        if not re.fullmatch(r"[A-Za-z0-9._~-]+", code):
            raise ClientError("Use an OpsWorkbox invitation link or code.")
        return self.request("POST", "invitations/accept/", {"code": code})


def resource_path(resource, record_id):
    if resource == "sops":
        if not isinstance(record_id, str):
            raise ClientError("Specify an SOP slug or path.")
        record_id = record_id.strip("/")
        if record_id.startswith("sops/"):
            record_id = record_id[len("sops/"):]
        if not re.fullmatch(r"[a-z0-9_-]+(?:/[a-z0-9_-]+){0,2}", record_id):
            raise ClientError("Specify an SOP slug or path with at most three levels.")
    elif type(record_id) is not int or record_id < 1:
        raise ClientError("Specify a positive record ID.")
    return f"{resource}/{record_id}/"


def canonical_stage(value):
    return STAGE_ALIASES.get(value, value)


def supplied_fields(**kwargs):
    return {name: value for name, value in kwargs.items() if value is not None}
