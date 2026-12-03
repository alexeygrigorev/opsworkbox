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
