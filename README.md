# OpsWorkbox

OpsWorkbox is the workspace for the Business OS course. Create a **Template** for a repeatable workflow, start a **Card** from it, and execute its ordered **Tasks**. Ad hoc tasks and SOPs are also available. SOPs can be nested three levels and have paths such as `/sops/operations/newsletter/proofread/`.

## Cards and Templates

- Cards start with three columns named **To do**, **In progress**, and **Wrap up**. Rename them in **Workspace settings**. Each column keeps its position and workflow behavior when renamed. The Archive separates completed Cards from parked Cards. Completing the last open Task archives its Card. Reopening a Task puts the Card back in its previous stage.
- Template steps support dates relative to the start or end of a Card, prerequisites, milestone stage transitions, optional groups, counted repeats, assignments, checklists, and required links or attachments. Card attachments are stored in the database.
- A Card retains the Template definition it started with. When that Template changes, preview the differences and apply the reviewed update. Changing the Card date and re-dating its open Tasks are separate actions.
- Automatic Template Cards use the DataOps five-field cron format on Berlin calendar dates. Weekend occurrences move to Monday. Repeated passes avoid creating duplicate Cards for the same Template and anchor date.

The Card board, Template inspector, Task checklist, and SOP catalog reuse rendering modules and components from [DataOps](https://github.com/DataTalksClub/dataops/tree/a747fdb9d1d081e06b719f87ef4bccf92f16dad1). Django persists the workflow definitions and execution state in SQLite or PostgreSQL.

## Run locally

Install Python 3.12 or later and [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run manage.py migrate
uv run manage.py runserver 127.0.0.1:8743
```

Open <http://127.0.0.1:8743/> and create a password account. In **Workspaces**, create a company. Company admins can invite teammates using a one-time link. Members can work on the same SOPs, templates, tasks, and schedules. The personal workspace is separate.

Create an administrator and optionally load a synthetic company with example work.

```sh
uv run manage.py createsuperuser --username opsworkbox-admin
uv run manage.py seed_demo --username opsworkbox-admin
```

Open **Personal workspace → Juniper Studio** after signing in. The Django admin is at <http://127.0.0.1:8743/admin/>.

SQLite is the default. To use PostgreSQL, create a database and set `DATABASE_URL` before migrating. Use the same database configuration for the web process and the recurrence command.

## Sign-in and invitations

Password login works out of the box. To show **Continue with Google**, configure an OAuth web client and set `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`. Register the applicable Google callback URL.

- Local: `http://127.0.0.1:8743/accounts/google/login/callback/`
- Production: `https://app.opsworkbox.com/accounts/google/login/callback/`

Set `OPSWORKBOX_RELAY_API_KEY` to an OpsWorkbox-scoped Relay client key to email company invitations. The default Relay origin is `https://relay.datatalks.club` and the template key is `opsworkbox-company-invitation`. The client needs a verified sender with the ID `invites`. Staff and accounts with a verified email can send up to 10 invitation emails per day. Any company admin can share a one-time link.

## CLI and MCP

With the web server running, authorize your CLI in the browser.

```sh
uv run python -m opsworkbox_cli login --open-browser
uv run python -m opsworkbox_cli companies list
uv run python -m opsworkbox_cli --company 1 cards list
uv run python -m opsworkbox_cli --company 1 cards show 1
uv run python -m opsworkbox_cli --company 1 cards rename-stages --first "Queued" --second "Working" --third "Review"
uv run python -m opsworkbox_cli --company 1 sops show operations/newsletter/proofread
uv run python -m opsworkbox_cli logout
```

The default server is `http://127.0.0.1:8743`. Select another server with `--url` or `OPSWORKBOX_URL`. Set `OPSWORKBOX_COMPANY` or pass `--company` for company work. Omitting both selects the personal workspace. The account menu's **Connected devices** page can revoke access from a lost device.

Configure your MCP client to run the following command over stdio with the OpsWorkbox checkout as its working directory. Reuse the CLI login or pass `OPSWORKBOX_TOKEN` through the MCP client's secret environment configuration.

```sh
uv run python -m opsworkbox_mcp
```

The web interface, CLI, and MCP can work with Cards, Templates, SOPs, Tasks, and recurring schedules. Each supports listing or creating companies, listing members, creating invitations, and accepting them.

## JSON API

Use an OpsWorkbox bearer token obtained from the device endpoints. Start with `POST /api/v1/device/start/`, approve the returned code in the browser, and poll `POST /api/v1/device/poll/` with the returned `device_code` at the supplied interval. Revoke a token with `POST /api/v1/device/revoke/`.

Under `/api/v1/`, use `cards/` and `templates/` to list and create workflows. A card response includes the Card and its Tasks. Use `cards/<id>/tasks/` for the execution checklist, `cards/<id>/park/` and `resume/` for the Archive, and `cards/<id>/template-update/` for reviewed Template changes. Card mutations use the current `expectedVersion` or reviewed preview token, as appropriate. Use `GET|PATCH cards/settings/` to read or replace the workspace's three display labels.

SOP routes use slugs or nested paths, such as `sops/newsletter/proofread/`. The `parent` field uses an SOP slug and a Template’s `sop` field links an SOP by slug. Use `tasks/` for ad hoc tasks and `schedules/` for recurring tasks. Pass `X-OpsWorkbox-Company` with the company ID for shared records.

The company endpoints are `GET|POST companies/`, `GET companies/<id>/members/`, `POST companies/<id>/invitations/`, and `POST invitations/accept/`. Creating an invitation accepts optional `email`. Accepting one takes its `code`.

## Recurring tasks

Set up a daily, weekly, or monthly task from scratch or from a template. Monthly schedules use their original day where possible and the last day in shorter months. Opening Tasks generates due occurrences for that workspace. A paused schedule catches up when resumed. Deleting a schedule stops future occurrences and keeps tasks already created.

To generate recurring Tasks and automatic Template Cards while nobody is using the site, run `uv run manage.py generate_recurring` daily. The deployed recurrence service runs this logic automatically.

## Deployment and analytics

See [Contabo deployment](deploy/README.md) for the application service. The public content site lives in the [opsworkbox.com repository](https://github.com/alexeygrigorev/opsworkbox.com).

Set `UMAMI_URL` and `UMAMI_WEBSITE_ID` to record signups, browser logins, device logins, and CLI, MCP, or API operations. Events use fixed labels for the client and operation. Workspace content and account details stay in OpsWorkbox.

## Verification

```sh
uv run manage.py test
uv run manage.py makemigrations --check --dry-run
node work/static/work/dakit/sync.mjs --check --dest work/static/work/dakit
```
