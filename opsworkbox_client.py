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
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

DEFAULT_URL = "http://127.0.0.1:8743"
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

    def request(self, method, path, body=None, *, auth=True, use_company=False):
        headers = {"Accept": "application/json"}
        if self.client_name is not None:
            headers["X-OpsWorkbox-Client"] = self.client_name
        if use_company and self.company_id is not None:
            headers["X-OpsWorkbox-Company"] = str(self.company_id)
        data = None
        if body is not None:
            data = json.dumps(body).encode()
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

    def list(self, resource):
        response = self.request(
            "GET", f"{resource}/", use_company=resource != "companies"
        )
        records = response.get("results")
        if not isinstance(records, list):
            raise ClientError("The server did not return a list of records.")
        return records

    def show(self, resource, record_id):
        return self.request("GET", f"{resource}/{record_id}/", use_company=True)

    def create(self, resource, data):
        return self.request("POST", f"{resource}/", data, use_company=resource != "companies")

    def update(self, resource, record_id, data):
        return self.request("PATCH", f"{resource}/{record_id}/", data, use_company=True)

    def delete(self, resource, record_id):
        self.request("DELETE", f"{resource}/{record_id}/", use_company=True)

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


def supplied_fields(**kwargs):
    return {name: value for name, value in kwargs.items() if value is not None}
