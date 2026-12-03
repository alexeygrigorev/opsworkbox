# OpsWorkbox

OpsWorkbox is the workspace for the Business OS course. Write an SOP, link reusable task templates to it, and create tasks from those templates. You can also create a template without an SOP or a task without a template.

## Run locally

Install Python 3.12 or later and [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run manage.py migrate
uv run manage.py createsuperuser
uv run manage.py runserver
```

Open <http://127.0.0.1:8000/> and log in. An administrator can create additional student accounts at <http://127.0.0.1:8000/admin/>. Each account sees its own records. SOPs are plain text and their content is stored in the database with templates, tasks, recurrence rules, and accounts.

Local development uses SQLite by default. To use PostgreSQL, create a database and set `DATABASE_URL` before migrating. Use the same environment for the web process and the recurrence command.

```sh
export DATABASE_URL='postgresql://opsworkbox:password@localhost:5432/opsworkbox'
uv run manage.py migrate
```

For a deployed site, set `DJANGO_DEBUG=0`, `DJANGO_SECRET_KEY`, and `DJANGO_ALLOWED_HOSTS` to the hostname. `DJANGO_TIME_ZONE` controls when the calendar day rolls over and defaults to UTC.

## Recurring tasks

Create a daily, weekly, or monthly schedule from scratch or from a template. The schedule copies the template's current title and instructions so it can be edited independently. Monthly schedules use their original day where possible and the last day in shorter months.

Opening Tasks generates your due occurrences. To generate tasks while nobody is using the site, run the following command daily from the host scheduler. It catches up missed dates and can be run repeatedly without creating duplicates.

```sh
uv run manage.py generate_recurring
```

A paused schedule skips generation while paused and catches up when resumed. Deleting a schedule stops future occurrences and keeps tasks already created.

## Tests

```sh
uv run manage.py test
```
