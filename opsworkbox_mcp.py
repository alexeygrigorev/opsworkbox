"""OpsWorkbox MCP server for local stdio hosts."""

from base64 import b64decode, b64encode
from binascii import Error as Base64Error
from typing import Literal

from mcp.server import MCPServer
from mcp.types import ToolAnnotations

from opsworkbox_client import Client, ClientError, MAX_ATTACHMENT_BYTES, supplied_fields

server = MCPServer("OpsWorkbox")
READ = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
CREATE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
UPDATE = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False)
DELETE = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False)
Frequency = Literal["daily", "weekly", "monthly"]
CardStatus = Literal["active", "parked", "archived"]
CardStage = Literal["preparation", "announced", "after-event", "done", "todo", "in-progress", "wrap-up"]
TaskAction = Literal[
    "complete", "resolve-done", "reopen", "skip", "unskip", "mark-waiting", "unblock",
    "unblocked", "response-received", "follow-up-sent", "snooze", "unsnooze", "add-note",
    "schedule", "reschedule", "link-card", "checklist-check", "checklist-uncheck",
]



def _api(company_id=None):
    return Client(company_id=company_id, client_name="mcp")


def _delete(resource, record_id, company_id):
    _api(company_id).delete(resource, record_id)
    return {"id": record_id, "deleted": True}


@server.tool(annotations=READ)
def list_companies() -> list[dict]:
    """List the companies you belong to and your role in each company."""
    return _api().list("companies")


@server.tool(annotations=CREATE)
def create_company(name: str) -> dict:
    """Create a company and become its administrator."""
    return _api().create("companies", {"name": name})


@server.tool(annotations=READ)
def list_company_members(company_id: int) -> list[dict]:
    """List members and roles in the selected company."""
    return _api().list_company_members(company_id)


@server.tool(annotations=CREATE)
def create_company_invitation(company_id: int, email: str | None = None) -> dict:
    """Create a company invitation link and optionally email it to a recipient."""
    return _api().create_company_invitation(company_id, email)


@server.tool(annotations=CREATE)
def accept_invitation(code_or_url: str) -> dict:
    """Join a company using an invitation link or code."""
    return _api().accept_invitation(code_or_url)


@server.tool(annotations=READ)
def list_sops(company_id: int | None = None) -> list[dict]:
    """List standard operating procedures in a company."""
    return _api(company_id).list("sops")


@server.tool(annotations=READ)
def get_sop(sop_slug: str, company_id: int | None = None) -> dict:
    """Read an SOP by its stable slug or full nested path."""
    return _api(company_id).show("sops", sop_slug)


@server.tool(annotations=CREATE)
def create_sop(
    title: str, body: str, parent_slug: str | None = None, company_id: int | None = None,
) -> dict:
    """Create a root SOP or a subpage under the parent slug or path."""
    return _api(company_id).create("sops", supplied_fields(title=title, body=body, parent=parent_slug))


@server.tool(annotations=UPDATE)
def update_sop(
    sop_slug: str,
    title: str | None = None,
    body: str | None = None,
    parent_slug: str | None = None,
    move_to_root: bool = False,
    company_id: int | None = None,
) -> dict:
    """Update or move an SOP identified by its slug or path."""
    if parent_slug is not None and move_to_root:
        raise ClientError("Specify parent_slug or move_to_root.")
    data = supplied_fields(title=title, body=body, parent=parent_slug)
    if move_to_root:
        data["parent"] = None
    return _api(company_id).update("sops", sop_slug, data)


@server.tool(annotations=DELETE)
def delete_sop(sop_slug: str, company_id: int | None = None) -> dict:
    """Delete an SOP by slug or path after its subpages have been moved."""
    _api(company_id).delete("sops", sop_slug)
    return {"slug": sop_slug, "deleted": True}


@server.tool(annotations=READ)
def list_templates(company_id: int | None = None) -> list[dict]:
    """List reusable task templates in a company."""
    return _api(company_id).list("templates")


@server.tool(annotations=READ)
def get_template(template_id: int, company_id: int | None = None) -> dict:
    """Read a task template, including its SOP link and instructions."""
    return _api(company_id).show("templates", template_id)


@server.tool(annotations=CREATE)
def create_template(
    title: str | None = None,
    instructions: str | None = None,
    sop_slug: str | None = None,
    definition: dict | None = None,
    company_id: int | None = None,
) -> dict:
    """Create a reusable Card Template. Supply DataOps fields such as name, type, taskDefinitions, and references in definition."""
    data = {**(definition or {}), **supplied_fields(title=title, instructions=instructions, sop=sop_slug)}
    return _api(company_id).create("templates", data)


@server.tool(annotations=UPDATE)
def update_template(
    template_id: int,
    title: str | None = None,
    instructions: str | None = None,
    sop_slug: str | None = None,
    clear_sop: bool = False,
    definition: dict | None = None,
    expected_version: int | None = None,
    company_id: int | None = None,
) -> dict:
    """Edit a Template's ordered task definitions, dates, and references. Set clear_sop to unlink an SOP."""
    if clear_sop and sop_slug is not None:
        raise ClientError("Specify sop_slug or clear_sop.")
    data = {**(definition or {}), **supplied_fields(title=title, instructions=instructions, sop=sop_slug)}
    if clear_sop:
        data["sop"] = None
    client = _api(company_id)
    payload = client.versioned("templates", template_id, {"definition": data}, expected_version)
    return client.update("templates", template_id, payload, method="PUT")


@server.tool(annotations=DELETE)
def delete_template(template_id: int, expected_version: int | None = None, company_id: int | None = None) -> dict:
    """Delete a Template if no Card uses it."""
    client = _api(company_id)
    client.delete("templates", template_id, client.versioned("templates", template_id, expected_version=expected_version))
    return {"id": template_id, "deleted": True}


@server.tool(annotations=READ)
def list_cards(
    status: CardStatus | None = None, stage: CardStage | None = None, owner: str | None = None,
    mine: bool = False, include_archived: bool = False, limit: int = 200, company_id: int | None = None,
) -> list[dict]:
    """List Cards filtered by status, workflow stage, or owner (me, team, unassigned, ID, or name)."""
    return _api(company_id).list_cards(
        status=status, stage=stage, owner=owner, mine=mine, include_archived=include_archived, limit=limit,
    )


@server.tool(annotations=READ)
def get_board_settings(company_id: int | None = None) -> dict:
    """Read the three open stage labels for the selected workspace."""
    return _api(company_id).board_settings()


@server.tool(annotations=UPDATE)
def update_board_stage_labels(first: str, second: str, third: str, company_id: int | None = None) -> dict:
    """Rename all three open stages without changing Card state or workflow behavior."""
    return _api(company_id).update_board_stage_labels(first, second, third)


@server.tool(annotations=READ)
def get_card(card_id: int, company_id: int | None = None) -> dict:
    """Read a Card and its Tasks."""
    return _api(company_id).show("cards", card_id)


@server.tool(annotations=CREATE)
def create_card(
    template: int | str,
    anchor_date: str,
    title: str | None = None,
    description: str | None = None,
    end_date: str | None = None,
    optional_groups: list[str] | None = None,
    fields: dict | None = None,
    company_id: int | None = None,
) -> dict:
    """Create a Card with scheduled Tasks from a Template ID, type, or name."""
    client = _api(company_id)
    data = {
        **(fields or {}),
        **supplied_fields(
            templateId=client.template_id(template), anchorDate=anchor_date, endDate=end_date,
            title=title, description=description, optionalGroups=optional_groups,
        ),
    }
    return client.create("cards", data)


@server.tool(annotations=UPDATE)
def update_card(card_id: int, fields: dict, expected_version: int | None = None, company_id: int | None = None) -> dict:
    """Update Card dates, stage, description, references, or links using their camelCase field names."""
    client = _api(company_id)
    return client.update("cards", card_id, client.versioned("cards", card_id, fields, expected_version), method="PUT")


@server.tool(annotations=DELETE)
def delete_card(card_id: int, expected_version: int | None = None, company_id: int | None = None) -> dict:
    """Permanently delete a Card and its Tasks. Requires a workspace administrator."""
    client = _api(company_id)
    client.delete("cards", card_id, client.versioned("cards", card_id, expected_version=expected_version))
    return {"id": card_id, "deleted": True}


@server.tool(annotations=UPDATE)
def park_card(card_id: int, expected_version: int | None = None, company_id: int | None = None) -> dict:
    """Park an active Card without changing Task dates or status."""
    client = _api(company_id)
    return client.card_action(card_id, "park", client.versioned("cards", card_id, expected_version=expected_version))


@server.tool(annotations=UPDATE)
def resume_card(card_id: int, expected_version: int | None = None, company_id: int | None = None) -> dict:
    """Restore a parked Card to the active board."""
    client = _api(company_id)
    return client.card_action(card_id, "resume", client.versioned("cards", card_id, expected_version=expected_version))


@server.tool(annotations=READ)
def list_card_tasks(card_id: int, company_id: int | None = None) -> list[dict]:
    """Read a Card's ordered Tasks and their dependencies."""
    return _api(company_id).card_tasks(card_id)


@server.tool(annotations=CREATE)
def create_card_task(
    card_id: int, description: str, date: str, fields: dict | None = None, company_id: int | None = None,
) -> dict:
    """Add an ad hoc Task to a Card, optionally with instructions or a checklist."""
    return _api(company_id).create_card_task(card_id, {**(fields or {}), "description": description, "date": date})


@server.tool(annotations=READ)
def preview_card_template_update(card_id: int, fields: dict | None = None, company_id: int | None = None) -> dict:
    """Compare a Card with its current Template, optionally changing optionalGroups or counts."""
    return _api(company_id).preview_card_template_update(card_id, fields)


@server.tool(annotations=UPDATE)
def apply_card_template_update(
    card_id: int, fields: dict | None = None, expected_version: int | None = None, company_id: int | None = None,
) -> dict:
    """Apply the current Template definition to the Card using a preview's update options."""
    return _api(company_id).apply_card_template_update(card_id, fields, expected_version)


@server.tool(annotations=READ)
def preview_card_template_updates(card_ids: list[int], company_id: int | None = None) -> dict:
    """Preview updates for up to 25 Cards, with each Card reviewed separately."""
    return _api(company_id).preview_card_template_updates(card_ids)


@server.tool(annotations=UPDATE)
def apply_card_template_updates(updates: list[dict], company_id: int | None = None) -> dict:
    """Apply separately reviewed updates. Each item must have cardId and previewToken."""
    return _api(company_id).apply_card_template_updates(updates)


@server.tool(annotations=READ)
def preview_card_task_redate(card_id: int, company_id: int | None = None) -> dict:
    """Preview due-date changes for open Tasks based on the Card's anchor date."""
    return _api(company_id).card_action(card_id, "redate-tasks")


@server.tool(annotations=UPDATE)
def redate_card_tasks(card_id: int, expected_version: int | None = None, company_id: int | None = None) -> dict:
    """Apply the Card Template's offsets to open, start-anchored Tasks."""
    client = _api(company_id)
    return client.card_action(card_id, "redate-tasks", client.versioned("cards", card_id, expected_version=expected_version))


@server.tool(annotations=UPDATE)
def update_card_task(
    task_id: int, fields: dict, expected_version: int | None = None, company_id: int | None = None,
) -> dict:
    """Edit a Card Task by continuing to use its DataOps-style fields and optimistic version."""
    client = _api(company_id)
    return client.update("tasks", task_id, client.versioned("tasks", task_id, fields, expected_version), method="PUT")


@server.tool(annotations=UPDATE)
def perform_card_task_action(
    task_id: int,
    action: TaskAction,
    fields: dict | None = None,
    expected_version: int | None = None,
    company_id: int | None = None,
) -> dict:
    """Complete, reopen, skip, wait, unblock, or check a Card Task. Checklist actions take fields.itemId."""
    client = _api(company_id)
    return client.task_action(task_id, action, client.versioned("tasks", task_id, fields, expected_version))


@server.tool(annotations=READ)
def list_task_attachments(task_id: int, company_id: int | None = None) -> list[dict]:
    """List evidence files stored on a Card Task."""
    return _api(company_id).task_attachments(task_id)


@server.tool(annotations=CREATE)
def upload_task_attachment(
    task_id: int, filename: str, data_base64: str, content_type: str = "application/octet-stream",
    expected_version: int | None = None, company_id: int | None = None,
) -> dict:
    """Store supplied base64 bytes as a Card Task attachment, up to 10 MiB."""
    if len(data_base64) > 4 * ((MAX_ATTACHMENT_BYTES + 2) // 3):
        raise ClientError("An attachment must contain 1 byte to 10 MiB.")
    try:
        content = b64decode(data_base64, validate=True)
    except (ValueError, Base64Error) as exc:
        raise ClientError("Supply the attachment bytes as base64.") from exc
    return _api(company_id).upload_task_attachment(task_id, filename, content, content_type, expected_version)


@server.tool(annotations=READ)
def download_task_attachment(task_id: int, attachment_id: int, company_id: int | None = None) -> dict:
    """Read the bytes of a Card Task attachment as base64."""
    content = _api(company_id).download_task_attachment(task_id, attachment_id)
    return {"id": attachment_id, "data_base64": b64encode(content).decode("ascii")}


@server.tool(annotations=DELETE)
def delete_task_attachment(
    task_id: int, attachment_id: int, expected_version: int | None = None, company_id: int | None = None,
) -> dict:
    """Remove a Card Task attachment, subject to outstanding proof requirements."""
    _api(company_id).delete_task_attachment(task_id, attachment_id, expected_version)
    return {"id": attachment_id, "deleted": True}


@server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False))
def list_tasks(company_id: int | None = None) -> list[dict]:
    """List tasks in a company, generating any due recurring tasks first."""
    return _api(company_id).list("tasks")


@server.tool(annotations=READ)
def get_task(task_id: int, company_id: int | None = None) -> dict:
    """Read a task, including its due date, instructions, and completion state."""
    return _api(company_id).show("tasks", task_id)


@server.tool(annotations=CREATE)
def create_task(
    title: str | None = None,
    instructions: str | None = None,
    due_on: str | None = None,
    template_id: int | None = None,
    completed: bool | None = None,
    company_id: int | None = None,
) -> dict:
    """Create an ad hoc task or use a template. Supply due_on in YYYY-MM-DD format."""
    data = supplied_fields(
        title=title, instructions=instructions, due_on=due_on, template=template_id, completed=completed,
    )
    return _api(company_id).create("tasks", data)


@server.tool(annotations=UPDATE)
def update_task(
    task_id: int,
    title: str | None = None,
    instructions: str | None = None,
    due_on: str | None = None,
    clear_due_on: bool = False,
    completed: bool | None = None,
    company_id: int | None = None,
) -> dict:
    """Edit a task or set completed to true or false. Dates use YYYY-MM-DD."""
    if clear_due_on and due_on is not None:
        raise ClientError("Specify due_on or clear_due_on.")
    data = supplied_fields(title=title, instructions=instructions, due_on=due_on, completed=completed)
    if clear_due_on:
        data["due_on"] = None
    return _api(company_id).update("tasks", task_id, data)


@server.tool(annotations=DELETE)
def delete_task(task_id: int, company_id: int | None = None, expected_version: int | None = None) -> dict:
    """Delete a standalone Task or use the current version to remove an allowed Card Task."""
    client = _api(company_id)
    task = client.show("tasks", task_id)
    if task.get("cardId"):
        client.delete("tasks", task_id, client.versioned("tasks", task_id, expected_version=expected_version or task.get("version")))
    else:
        client.delete("tasks", task_id)
    return {"id": task_id, "deleted": True}


@server.tool(annotations=READ)
def list_schedules(company_id: int | None = None) -> list[dict]:
    """List recurring schedules, including paused ones and their next due dates."""
    return _api(company_id).list("schedules")


@server.tool(annotations=READ)
def get_schedule(schedule_id: int, company_id: int | None = None) -> dict:
    """Read a recurring schedule and its current status."""
    return _api(company_id).show("schedules", schedule_id)


@server.tool(annotations=CREATE)
def create_schedule(
    frequency: Frequency,
    title: str | None = None,
    instructions: str | None = None,
    starts_on: str | None = None,
    template_id: int | None = None,
    active: bool | None = None,
    company_id: int | None = None,
) -> dict:
    """Create a recurring schedule from scratch or a template. Dates use YYYY-MM-DD."""
    data = supplied_fields(
        frequency=frequency, title=title, instructions=instructions, starts_on=starts_on,
        template=template_id, active=active,
    )
    return _api(company_id).create("schedules", data)


@server.tool(annotations=UPDATE)
def update_schedule(
    schedule_id: int,
    title: str | None = None,
    instructions: str | None = None,
    frequency: Frequency | None = None,
    active: bool | None = None,
    company_id: int | None = None,
) -> dict:
    """Edit a schedule or pause or resume it with the active flag."""
    data = supplied_fields(title=title, instructions=instructions, frequency=frequency, active=active)
    return _api(company_id).update("schedules", schedule_id, data)


@server.tool(annotations=DELETE)
def delete_schedule(schedule_id: int, company_id: int | None = None) -> dict:
    """Stop a schedule and keep the tasks it already generated."""
    return _delete("schedules", schedule_id, company_id)


if __name__ == "__main__":
    server.run(transport="stdio")
