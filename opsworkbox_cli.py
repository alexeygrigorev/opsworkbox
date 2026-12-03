"""Manage OpsWorkbox records from a terminal."""

import argparse
import json
import mimetypes
import sys
import time
import webbrowser
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

import yaml

from opsworkbox_client import (
    APIError, Client, ClientError, ConnectionError, MAX_ATTACHMENT_BYTES, canonical_stage, server_origin,
)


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


class DefinitionLoader(yaml.SafeLoader):
    # Keep date-like values as strings, as they are in JSON definitions.
    yaml_implicit_resolvers = {
        letter: [(tag, pattern) for tag, pattern in rules if tag != "tag:yaml.org,2002:timestamp"]
        for letter, rules in yaml.SafeLoader.yaml_implicit_resolvers.items()
    }


def definition_file(path):
    try:
        text = file_text(path)
        if Path(path).suffix.lower() in {".yaml", ".yml"}:
            value = yaml.load(text, Loader=DefinitionLoader)
        else:
            value = json.loads(text)
        if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
            raise ValueError
        json.dumps(value, allow_nan=False)
    except (ValueError, TypeError, RecursionError, yaml.YAMLError) as exc:
        raise argparse.ArgumentTypeError(f"{path} must contain a JSON or YAML definition object") from exc
    return value


def add_json_option(parser):
    parser.add_argument("--from-file", dest="data_file", type=definition_file, default=argparse.SUPPRESS,
                        metavar="YAML_OR_JSON", help="Read a complete definition or additional fields from a file.")


def add_version_option(parser):
    parser.add_argument("--expected-version", type=positive_int, default=argparse.SUPPRESS,
                        help="Require this version. Defaults to the version read before the write.")


def record_data(args):
    return {**args.pop("data_file", {}), **args}


def add_record_options(parser, resource, action):
    creating = action == "create"
    parser.add_argument("--title", required=creating and resource == "sops", default=argparse.SUPPRESS)
    if resource == "sops":
        add_text_argument(parser, "body", required=creating)
        add_nullable_argument(parser, "parent", str)
        return
    add_text_argument(parser, "instructions")
    if resource == "templates":
        add_nullable_argument(parser, "sop", str)
        parser.add_argument("--name", default=argparse.SUPPRESS)
        parser.add_argument("--type", default=argparse.SUPPRESS)
        parser.add_argument("--icon", default=argparse.SUPPRESS)
        add_json_option(parser)
        if not creating:
            add_version_option(parser)
    if creating and resource in ("tasks", "schedules"):
        parser.add_argument("--template", type=positive_int, default=argparse.SUPPRESS)
    if resource == "tasks":
        add_nullable_argument(parser, "due-on", iso_date)
        parser.add_argument("--completed", action=argparse.BooleanOptionalAction, default=argparse.SUPPRESS)
        add_json_option(parser)
        if not creating:
            add_version_option(parser)
    if resource == "schedules":
        parser.add_argument(
            "--frequency", choices=("daily", "weekly", "monthly"), required=creating, default=argparse.SUPPRESS
        )
        if creating:
            parser.add_argument("--starts-on", type=iso_date, default=argparse.SUPPRESS)
        parser.add_argument("--active", action=argparse.BooleanOptionalAction, default=argparse.SUPPRESS)


TASK_ACTIONS = (
    "complete", "resolve-done", "reopen", "skip", "unskip", "mark-waiting", "unblock",
    "unblocked", "response-received", "follow-up-sent", "snooze", "unsnooze", "add-note",
    "schedule", "reschedule", "link-card", "checklist-check", "checklist-uncheck",
)
FILE_ACTIONS = ("attachments", "add-file", "download-file", "delete-file")


def add_card_commands(resources):
    cards = resources.add_parser("cards", help="Create and run Cards from reusable Templates.")
    actions = cards.add_subparsers(dest="action", required=True)
    listing = actions.add_parser("list")
    listing.add_argument("--status", choices=("active", "parked", "archived"))
    listing.add_argument(
        "--stage", type=canonical_stage, choices=("preparation", "announced", "after-event", "done"),
        help="Choose a workflow stage. Aliases: todo, in-progress, wrap-up.",
    )
    ownership = listing.add_mutually_exclusive_group()
    ownership.add_argument("--mine", action="store_true")
    ownership.add_argument("--owner")
    listing.add_argument("--all", action="store_true", dest="include_archived", help="Include archived Cards.")
    listing.add_argument("--limit", type=positive_int, default=200)
    actions.add_parser("settings", help="Show the stage labels in this workspace.")
    rename = actions.add_parser("rename-stages", help="Change all three board stage labels.")
    rename.add_argument("--first", required=True)
    rename.add_argument("--second", required=True)
    rename.add_argument("--third", required=True)
    actions.add_parser("template-updates-preview").add_argument("card_ids", nargs="+", type=positive_int)
    batch_apply = actions.add_parser("template-updates-apply")
    batch_apply.add_argument("--from-file", dest="data_file", type=definition_file, required=True, metavar="YAML_OR_JSON")
    for action in ("show", "create", "update", "delete", "park", "resume", "tasks",
                   "add-task", "template-update", "redate-tasks"):
        parser = actions.add_parser(action)
        if action != "create":
            parser.add_argument("id", type=positive_int)
        if action in ("update", "delete", "park", "resume", "template-update", "redate-tasks"):
            add_version_option(parser)
        if action in ("create", "update", "add-task", "template-update", "redate-tasks"):
            add_json_option(parser)
        if action == "delete":
            parser.add_argument("--yes", action="store_true", required=True, help="Confirm deletion of the Card and its Tasks.")
        if action in ("create", "update"):
            parser.add_argument("--title", default=argparse.SUPPRESS)
            parser.add_argument("--description", default=argparse.SUPPRESS)
            parser.add_argument("--date", "--anchor-date", dest="anchorDate", type=iso_date, default=argparse.SUPPRESS)
            parser.add_argument("--end-date", dest="endDate", type=iso_date, default=argparse.SUPPRESS)
            parser.add_argument(
                "--stage", type=canonical_stage, choices=("preparation", "announced", "after-event"),
                default=argparse.SUPPRESS, help="Choose a stage or alias: todo, in-progress, wrap-up.",
            )
        if action == "create":
            parser.add_argument("--template", dest="templateId", default=argparse.SUPPRESS, metavar="ID|TYPE|NAME")
        if action == "add-task":
            parser.add_argument("--description", default=argparse.SUPPRESS)
            parser.add_argument("--date", type=iso_date, default=argparse.SUPPRESS)
        if action in ("template-update", "redate-tasks"):
            parser.add_argument("--apply", action="store_true", help="Apply the previewed changes.")


def build_parser():
    parser = argparse.ArgumentParser(description="Manage OpsWorkbox Cards, Templates, SOPs, and standalone work.")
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

    add_card_commands(resources)
    resources_help = {
        "sops": "Manage standard operating procedures.",
        "templates": "Manage reusable Card definitions and their task steps.",
        "tasks": "Manage work and mark tasks complete.",
        "schedules": "Manage recurring work.",
    }
    for resource, help_text in resources_help.items():
        actions = resources.add_parser(resource, help=help_text).add_subparsers(dest="action", required=True)
        for action in ("list", "show", "create", "update", "delete"):
            action_parser = actions.add_parser(action)
            if action in ("show", "update", "delete"):
                options = {} if resource == "sops" else {"type": positive_int}
                action_parser.add_argument("id", metavar="SLUG_OR_PATH" if resource == "sops" else "ID", **options)
            if action in ("create", "update"):
                add_record_options(action_parser, resource, action)
            if action == "delete" and resource in ("tasks", "templates"):
                add_version_option(action_parser)
        if resource == "tasks":
            for action in TASK_ACTIONS:
                action_parser = actions.add_parser(action)
                action_parser.add_argument("id", type=positive_int)
                add_version_option(action_parser)
                add_json_option(action_parser)
                if action.startswith("checklist-"):
                    action_parser.add_argument("--item", dest="itemId", default=argparse.SUPPRESS)
                action_parser.add_argument("--reason", default=argparse.SUPPRESS)
                action_parser.add_argument("--note", default=argparse.SUPPRESS)
                if action in ("complete", "resolve-done"):
                    action_parser.add_argument("--force", action="store_true", default=argparse.SUPPRESS)
            for action in FILE_ACTIONS:
                action_parser = actions.add_parser(action)
                action_parser.add_argument("id", type=positive_int)
                if action in ("download-file", "delete-file"):
                    action_parser.add_argument("attachment_id", type=positive_int)
                if action == "download-file":
                    action_parser.add_argument("--output", required=True, type=Path)
                if action == "add-file":
                    action_parser.add_argument("--file", required=True, type=Path)
                if action in ("add-file", "delete-file"):
                    add_version_option(action_parser)
    return parser


def execute_card(action, card_id, args, client):
    expected = args.pop("expected_version", None)
    if action == "list":
        return client.list_cards(**args)
    if action == "settings":
        return client.board_settings()
    if action == "rename-stages":
        return client.update_board_stage_labels(**args)
    if action == "template-updates-preview":
        return client.preview_card_template_updates(args["card_ids"])
    if action == "template-updates-apply":
        updates = args["data_file"].get("updates")
        if not isinstance(updates, list):
            raise ClientError("Supply the reviewed Cards under an updates list.")
        return client.apply_card_template_updates(updates)
    if action == "show":
        return client.show("cards", card_id)
    if action == "tasks":
        return client.card_tasks(card_id)
    if action == "create":
        data = record_data(args)
        if "templateId" in data:
            data["templateId"] = client.template_id(data["templateId"])
        return client.create("cards", data)
    if action == "add-task":
        return client.create_card_task(card_id, record_data(args))
    if action == "template-update":
        applying = args.pop("apply")
        data = record_data(args)
        if applying:
            return client.apply_card_template_update(card_id, data, expected)
        return client.preview_card_template_update(card_id, data)
    if action == "redate-tasks" and not args.pop("apply"):
        return client.card_action(card_id, action)
    if action == "delete":
        args.pop("yes")

    data = client.versioned("cards", card_id, record_data(args), expected)
    if action == "update":
        return client.update("cards", card_id, data, method="PUT")
    if action == "delete":
        client.delete("cards", card_id, data)
        return {"id": card_id, "deleted": True}
    return client.card_action(card_id, action, data)


def execute_attachment(client, action, task_id, args, expected):
    if action == "attachments":
        return client.task_attachments(task_id)
    if action == "delete-file":
        client.delete_task_attachment(task_id, args["attachment_id"], expected)
        return {"id": args["attachment_id"], "deleted": True}
    if action == "download-file":
        path = args["output"]
        try:
            content = client.download_task_attachment(task_id, args["attachment_id"])
            with path.open("xb") as output:
                output.write(content)
        except OSError as exc:
            raise ClientError(f"Could not write {path}. Choose a new output file.") from exc
        return {"id": args["attachment_id"], "output": str(path)}
    path = args["file"]
    try:
        with path.open("rb") as source:
            content = source.read(MAX_ATTACHMENT_BYTES + 1)
    except OSError as exc:
        raise ClientError(f"Could not read {path}.") from exc
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return client.upload_task_attachment(task_id, path.name, content, mime, expected)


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
    if resource == "cards":
        return execute_card(action, record_id, args, client)
    expected = args.pop("expected_version", None)
    if action in TASK_ACTIONS:
        return client.task_action(record_id, action, client.versioned("tasks", record_id, record_data(args), expected))
    if action in FILE_ACTIONS:
        return execute_attachment(client, action, record_id, args, expected)
    if action == "list":
        return client.list(resource)
    if action == "show":
        return client.show(resource, record_id)
    if action == "create":
        return client.create(resource, record_data(args))
    if action == "update":
        from_definition = "data_file" in args
        data = record_data(args)
        if not data:
            raise ClientError("Supply at least one field to update.")
        if resource == "templates":
            payload = client.versioned(resource, record_id, {"definition": data}, expected)
            return client.update(resource, record_id, payload, method="PUT")
        if resource == "tasks" and from_definition:
            data = client.versioned(resource, record_id, data, expected)
        elif expected is not None:
            data["expectedVersion"] = expected
        return client.update(resource, record_id, data)
    if resource == "templates" or expected is not None:
        client.delete(resource, record_id, client.versioned(resource, record_id, expected_version=expected))
    elif resource == "tasks":
        record = client.show(resource, record_id)
        if record.get("cardId"):
            client.delete(resource, record_id, client.versioned(resource, record_id, expected_version=record.get("version")))
        else:
            client.delete(resource, record_id)
    else:
        client.delete(resource, record_id)
    return {("slug" if resource == "sops" else "id"): record_id, "deleted": True}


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
