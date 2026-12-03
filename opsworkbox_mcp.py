"""OpsWorkbox MCP server for local stdio hosts."""

from typing import Literal

from mcp.server import MCPServer
from mcp.types import ToolAnnotations

from opsworkbox_client import Client, ClientError, supplied_fields

server = MCPServer("OpsWorkbox")
READ = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
CREATE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
UPDATE = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False)
DELETE = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False)
Frequency = Literal["daily", "weekly", "monthly"]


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
def get_sop(sop_id: int, company_id: int | None = None) -> dict:
    """Read an SOP, including its body."""
    return _api(company_id).show("sops", sop_id)


@server.tool(annotations=CREATE)
def create_sop(title: str, body: str, company_id: int | None = None) -> dict:
    """Create a standard operating procedure."""
    return _api(company_id).create("sops", {"title": title, "body": body})


@server.tool(annotations=UPDATE)
def update_sop(
    sop_id: int, title: str | None = None, body: str | None = None, company_id: int | None = None,
) -> dict:
    """Update an SOP title or body."""
    return _api(company_id).update("sops", sop_id, supplied_fields(title=title, body=body))


@server.tool(annotations=DELETE)
def delete_sop(sop_id: int, company_id: int | None = None) -> dict:
    """Delete an SOP and unlink its templates."""
    return _delete("sops", sop_id, company_id)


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
    title: str, instructions: str | None = None, sop_id: int | None = None, company_id: int | None = None,
) -> dict:
    """Create a reusable task template and optionally link it to an SOP."""
    data = supplied_fields(title=title, instructions=instructions, sop=sop_id)
    return _api(company_id).create("templates", data)


@server.tool(annotations=UPDATE)
def update_template(
    template_id: int,
    title: str | None = None,
    instructions: str | None = None,
    sop_id: int | None = None,
    clear_sop: bool = False,
    company_id: int | None = None,
) -> dict:
    """Update a template. Set clear_sop to remove the existing SOP link."""
    if clear_sop and sop_id is not None:
        raise ClientError("Specify sop_id or clear_sop.")
    data = supplied_fields(title=title, instructions=instructions, sop=sop_id)
    if clear_sop:
        data["sop"] = None
    return _api(company_id).update("templates", template_id, data)


@server.tool(annotations=DELETE)
def delete_template(template_id: int, company_id: int | None = None) -> dict:
    """Delete a template and keep its existing tasks and schedules."""
    return _delete("templates", template_id, company_id)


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
def delete_task(task_id: int, company_id: int | None = None) -> dict:
    """Delete a single task."""
    return _delete("tasks", task_id, company_id)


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
