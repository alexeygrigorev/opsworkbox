"""Manage OpsWorkbox records from a terminal."""

import argparse
import json
import sys
import time
import webbrowser
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from opsworkbox_client import APIError, Client, ClientError, ConnectionError, server_origin


def login(client, open_browser=False):
    challenge = client.request("POST", "device/start/", {}, auth=False)
    try:
        verification_uri = challenge["verification_uri"]
        verification = urlsplit(verification_uri)
        verification_origin = server_origin(f"{verification.scheme}://{verification.netloc}")
        if verification_origin != client.origin or not verification.path:
            raise ClientError("The device approval URL points outside this OpsWorkbox server.")
        user_code = challenge["user_code"]
        device_code = challenge["device_code"]
        interval = int(challenge["interval"])
        lifetime = int(challenge["expires_in"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ClientError("The server returned an invalid device login challenge.") from exc
    if not isinstance(user_code, str) or not isinstance(device_code, str) or interval < 1 or lifetime < 1:
        raise ClientError("The server returned an invalid device login challenge.")
    deadline = time.monotonic() + lifetime
    print(f"Open {verification_uri} and enter code {user_code}.", file=sys.stderr, flush=True)
    if open_browser:
        webbrowser.open(verification_uri)

    while (remaining := deadline - time.monotonic()) > interval:
        time.sleep(interval)
        try:
            result = client.request("POST", "device/poll/", {"device_code": device_code}, auth=False)
        except APIError as exc:
            if exc.code == "slow_down":
                interval += 5
            elif exc.code == "expired_token":
                break
            elif exc.code == "access_denied":
                raise ClientError("Device login was denied in the browser.") from None
            elif exc.code != "authorization_pending":
                raise
            continue
        except ConnectionError:
            interval += 5
            continue
        if str(result.get("token_type")).lower() != "bearer":
            raise ClientError("The server returned an unsupported token type.")
        client.save_credential(result.get("access_token"), result.get("expires_in"))
        print("Signed in to OpsWorkbox.")
        return
    raise ClientError("Device login expired. Run login to get a new code.")


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def iso_date(value):
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise argparse.ArgumentTypeError("use a date in YYYY-MM-DD format") from exc


def file_text(path):
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise argparse.ArgumentTypeError(f"cannot read {path} as UTF-8") from exc


def add_text_argument(parser, field, *, required=False):
    options = parser.add_mutually_exclusive_group(required=required)
    options.add_argument(f"--{field}", default=argparse.SUPPRESS)
    options.add_argument(
        f"--{field}-file", dest=field, type=file_text, default=argparse.SUPPRESS,
        help="Read this field from a UTF-8 text file.",
    )


def add_nullable_argument(parser, option, argument_type):
    options = parser.add_mutually_exclusive_group()
    field = option.replace("-", "_")
    options.add_argument(f"--{option}", type=argument_type, default=argparse.SUPPRESS)
    options.add_argument(f"--clear-{option}", dest=field, action="store_const", const=None, default=argparse.SUPPRESS)


def add_record_options(parser, resource, action):
    creating = action == "create"
    parser.add_argument("--title", required=creating and resource in ("sops", "templates"), default=argparse.SUPPRESS)
    if resource == "sops":
        add_text_argument(parser, "body", required=creating)
        return
    add_text_argument(parser, "instructions")
    if resource == "templates":
        add_nullable_argument(parser, "sop", positive_int)
    if creating and resource in ("tasks", "schedules"):
        parser.add_argument("--template", type=positive_int, default=argparse.SUPPRESS)
    if resource == "tasks":
        add_nullable_argument(parser, "due-on", iso_date)
        parser.add_argument("--completed", action=argparse.BooleanOptionalAction, default=argparse.SUPPRESS)
    if resource == "schedules":
        parser.add_argument(
            "--frequency", choices=("daily", "weekly", "monthly"), required=creating, default=argparse.SUPPRESS
        )
        if creating:
            parser.add_argument("--starts-on", type=iso_date, default=argparse.SUPPRESS)
        parser.add_argument("--active", action=argparse.BooleanOptionalAction, default=argparse.SUPPRESS)


def build_parser():
    parser = argparse.ArgumentParser(description="Manage OpsWorkbox SOPs, templates, tasks, and schedules.")
    parser.add_argument("--url", help="OpsWorkbox server origin. Defaults to OPSWORKBOX_URL or http://127.0.0.1:8743.")
    parser.add_argument("--company", type=positive_int, help="Company ID. Defaults to OPSWORKBOX_COMPANY.")
    resources = parser.add_subparsers(dest="resource", required=True, metavar="COMMAND")
    sign_in = resources.add_parser("login", help="Approve a device code in your browser.")
    sign_in.add_argument("--open-browser", action="store_true", help="Open the verification page automatically.")
    resources.add_parser("logout", help="Revoke the current API token.")
    companies = resources.add_parser("companies", help="List and manage companies.")
    company_actions = companies.add_subparsers(dest="action", required=True)
    company_actions.add_parser("list")
    company_actions.add_parser("create").add_argument("--name", required=True)
    company_actions.add_parser("members").add_argument("company_id", type=positive_int)
    invite = company_actions.add_parser("invite")
    invite.add_argument("company_id", type=positive_int)
    invite.add_argument("--email", help="Send the invitation link to this email address.")

    invitations = resources.add_parser("invitations", help="Accept a company invitation.")
    invitation_actions = invitations.add_subparsers(dest="action", required=True)
    invitation_actions.add_parser("accept").add_argument("code_or_url")

    resources_help = {
        "sops": "Manage standard operating procedures.",
        "templates": "Manage reusable task templates.",
        "tasks": "Manage work and mark tasks complete.",
        "schedules": "Manage recurring work.",
    }
    for resource, help_text in resources_help.items():
        actions = resources.add_parser(resource, help=help_text).add_subparsers(dest="action", required=True)
        for action in ("list", "show", "create", "update", "delete"):
            action_parser = actions.add_parser(action)
            if action in ("show", "update", "delete"):
                action_parser.add_argument("id", type=positive_int)
            if action in ("create", "update"):
                add_record_options(action_parser, resource, action)
    return parser


def execute(args, client):
    resource = args.pop("resource")
    if resource == "login":
        login(client, args["open_browser"])
        return None
    if resource == "logout":
        client.revoke_login()
        return {"signed_out": True}

    action = args.pop("action")
    if resource == "companies":
        if action == "members":
            return client.list_company_members(args["company_id"])
        if action == "invite":
            return client.create_company_invitation(args["company_id"], args["email"])
    if resource == "invitations":
        return client.accept_invitation(args["code_or_url"])
    record_id = args.pop("id", None)
    if action == "list":
        return client.list(resource)
    if action == "show":
        return client.show(resource, record_id)
    if action == "create":
        return client.create(resource, args)
    if action == "update":
        if not args:
            raise ClientError("Supply at least one field to update.")
        return client.update(resource, record_id, args)
    client.delete(resource, record_id)
    return {"id": record_id, "deleted": True}


def main(argv=None):
    args = vars(build_parser().parse_args(argv))
    try:
        client = Client(args.pop("url"), args.pop("company"), client_name="cli")
        result = execute(args, client)
    except ClientError as exc:
        print(f"OpsWorkbox: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("OpsWorkbox: cancelled.", file=sys.stderr)
        return 130
    if result is not None:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
