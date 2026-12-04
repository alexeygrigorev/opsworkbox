# Rendered form spacing audit

Run the app audit with the canonical Dakit checker.

```sh
uv sync --frozen
uv run --frozen --with playwright==1.65.2 playwright install chromium
uv run --frozen --with playwright==1.65.2 python scripts/check-app-form-spacing.py \
  --checker /path/to/dakit/scripts/check-form-spacing.py \
  --screenshots /tmp/opsworkbox-form-audit
```

The runner starts the real Django app against a temporary SQLite database and
opens Chromium at 360, 768 and 1280 pixels in light and dark. It creates sample
accounts, a workspace, cards, tasks, an SOP, a schedule and a local device
authorization. The runner intercepts external browser requests. Email stays
in memory, while Relay and outbound analytics use empty settings.

| Area | States |
| --- | --- |
| Accounts | Sign-in, signup with expanded password requirements, Google sign-in confirmation, account menu and logout, email changes and confirmation, password reset and reset key, set and change password, reauthentication |
| Workspaces and devices | Create or switch workspace, board-column settings, invite and accept, enter and review a device code, connected sessions |
| Editors and confirmations | Create and edit standalone tasks, edit their schedules, start either from a template, and open their delete confirmations. Create and edit cards, add a card task, create and delete a template, create and edit SOPs, and open SOP delete confirmation. |
| Card and template disclosures | Optional card-creation fields, mark waiting, respond, unblock, follow up, skip, snooze, reschedule, notes, upload, inline edit and assign, link a Card, edit prerequisites, review template options, and edit a template definition. |

The default vertical threshold is Dakit's 16 px block gap. The linked Card
input and action use the 12 px control gap in the same row or when they wrap.
Menu actions, single-action confirmation forms and hidden transport forms have
no field-to-action relationship. Their routes are included where they render.
Django admin is a vendor-maintained surface outside the OpsWorkbox UI. Allauth
phone, passkey and login-by-code states are disabled in the application
configuration. The audit never executes a vendor OAuth flow or sends an
invitation.

The runner inventories the source files that create native forms and checks
the measured form counts in each rendering state. When adding a form or
disclosure, update the inventory, fixture or scene and its spacing role
together. Review screenshots for qualitative changes such as wrapped rows,
alignment and the distinction between adjacent controls.
