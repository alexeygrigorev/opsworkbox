# Account entry design

The first sign-in screen put a generic card inside the DAKit shell. Each
input repeated its label as placeholder text. The password reset link and
checkbox took their layout and capitalization from the form library. A
footer rule surrounded a single navigation action.

Use the DAKit account shell with a single column on the page surface. Keep
the wordmark in the shell and align headings, labels, fields, and actions
to the start of the form. Use the same layout for sign-in and signup.

- Inter at 22px bold for the heading, 12px bold for labels, and 14px regular
  for body and actions. Use the 16px DAKit control size where it applies on
  mobile. IBM Plex Mono is reserved for machine values.
- Use DAKit semantic colors. The page is white in light and #0d1117 in
  dark. Primary text is #24292f and #e6edf3. Heading text is #0f172a and
  #f0f6fc. Muted text is #57606a and #9198a1. The control border is #d0d7de
  and #30363d. The single accent is #315f8f and #58a6ff. Use the DAKit
  danger text and surface pair for form-level errors.
- Start at 375px with 16px gutters and 44px touch targets. Limit the form
  to 384px. Use 24px between sections, 16px between fields and 4px from a
  label to its field. Let DAKit size controls and draw their 6px corners,
  neutral 1px borders and keyboard focus rings.
- Password submission is the full-width primary action. Google is
  secondary and appears when configured. Use text links for account
  switching and password recovery. Show field errors with their fields and
  keep password requirements available in a disclosure.
- Omit decorative panels, shadows, dividers, pills, taglines, repeated
  field labels, and extra icons. Sign-in needs no tables or dialogs.

## Workspace settings form

Keep the card board's column names in one form. Use Dakit's block stack between the section heading and the form, between field groups, and before the save action. Keep the existing label and input spacing inside each field. The save button is the only primary action for this form.

Validate the rendered page with the canonical [Dakit form spacing checker](https://github.com/DataTalksClub/dakit/blob/main/scripts/check-form-spacing.py). Supply a Playwright storage-state file from a test session when checking an authenticated route. Keep that file local.

```sh
uv run --with playwright python /path/to/dakit/scripts/check-form-spacing.py \
  http://127.0.0.1:8743/workspaces/settings/ \
  'section[aria-labelledby=card-columns-title] form' --storage-state /path/to/local-test-state.json
```

The check compares field-to-field and final field-to-action gaps with `--dk-gap-block` at three viewport widths and in both themes. For another stacked form, override `--fields`, `--actions`, or `--token` to match its markup and spacing role.

## Form spacing regression check

The App checks workflow runs the Chromium form audit on every push. The audit uses a synthetic workspace and the checker from a pinned Dakit revision. It measures each visible form at 360, 768 and 1280 pixels in light and dark. Open the **Dakit form spacing** job for the results and any screenshots.

Run the same check locally after installing Chromium.

```sh
uv sync --frozen --python 3.12
uv run --locked --with playwright==1.65.2 playwright install chromium
uv run --locked --with playwright==1.65.2 python scripts/check-app-form-spacing.py \
  --checker ../dakit/scripts/check-form-spacing.py \
  --screenshots /tmp/opsworkbox-form-audit
```

Add a case when you add a form or introduce a new visual state. For field stacks, use the semantic spacing role that matches the layout. After a successful push and deployment, inspect the changed screens at phone and desktop widths using the normal app flow. The browser check measures spacing, while the screenshots show alignment and the layout as a whole.
