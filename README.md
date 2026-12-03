# OpsWorkbox

OpsWorkbox is the workspace for the Business OS course. Write an SOP, link reusable task templates to it, and create tasks from those templates. You can also create a template without an SOP or a task without a template.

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
uv run python -m opsworkbox_cli --company 1 tasks list
uv run python -m opsworkbox_cli --company 1 tasks create --title "Check the links"
uv run python -m opsworkbox_cli logout
```

The default server is `http://127.0.0.1:8743`. Select another server with `--url` or `OPSWORKBOX_URL`. Set `OPSWORKBOX_COMPANY` or pass `--company` for company work. Omitting both selects the personal workspace. The account menu's **Connected devices** page can revoke access from a lost device.

Configure your MCP client to run the following command over stdio with the OpsWorkbox checkout as its working directory. Reuse the CLI login or pass `OPSWORKBOX_TOKEN` through the MCP client's secret environment configuration.

```sh
uv run python -m opsworkbox_mcp
```

The web interface, CLI, and MCP all support creating, reading, updating, and deleting SOPs, templates, tasks, and recurring schedules. Each supports listing or creating companies, listing members, creating invitations, and accepting them.

## JSON API

Use an OpsWorkbox bearer token obtained from the device endpoints. Start with `POST /api/v1/device/start/`, approve the returned code in the browser, and poll `POST /api/v1/device/poll/` with the returned `device_code` at the supplied interval. Revoke a token with `POST /api/v1/device/revoke/`.

Under `/api/v1/`, the `sops/`, `templates/`, `tasks/`, and `schedules/` collections support `GET` and `POST`. A record URL such as `tasks/1/` supports `GET`, `PATCH`, and `DELETE`. Pass `X-OpsWorkbox-Company` with the company ID to work on shared records.

The company endpoints are `GET|POST companies/`, `GET companies/<id>/members/`, `POST companies/<id>/invitations/`, and `POST invitations/accept/`. Creating an invitation accepts optional `email`. Accepting one takes its `code`.

## Recurring tasks

Set up a daily, weekly, or monthly task from scratch or from a template. Monthly schedules use their original day where possible and the last day in shorter months. Opening Tasks generates due occurrences for that workspace. A paused schedule catches up when resumed. Deleting a schedule stops future occurrences and keeps tasks already created.

To generate tasks while nobody is using the site, run `uv run manage.py generate_recurring` daily. Repeated runs create one task per scheduled date.

## Deployment and analytics

See [Contabo deployment](deploy/README.md) for the application service. The public content site lives in the [opsworkbox.com repository](https://github.com/alexeygrigorev/opsworkbox.com).

Set `UMAMI_URL` and `UMAMI_WEBSITE_ID` to record signups, browser logins, device logins, and CLI, MCP, or API operations. Events use fixed labels for the client and operation. Workspace content and account details stay in OpsWorkbox.

## Verification

```sh
uv run manage.py test
uv run manage.py makemigrations --check --dry-run
node work/static/work/dakit/sync.mjs --check --dest work/static/work/dakit
```
