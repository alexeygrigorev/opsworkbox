"""Audit OpsWorkbox forms with the canonical Dakit checker and synthetic fixtures."""

import argparse
from collections import Counter
import importlib.util
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
from wsgiref.simple_server import make_server, WSGIRequestHandler

from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[1]
ACTIONS = "button[type=submit], button:not([type]), input[type=submit]"
FIELDS = ":scope > .dk-field, :scope > p:has(input:not([type=hidden]), select, textarea)"
BLOCK = "--dk-gap-block"

# Source guard for server forms and JS-rendered native forms. The account
# provider's templates are pinned by uv.lock; runtime checks below audit them.
FORM_SOURCES = {
    "templates/account/_entry.html": 1,
    "templates/allauth/elements/form.html": 1,
    "templates/account/login.html": 1,
    "templates/account/signup.html": 1,
    "templates/work/base.html": 1,
    "templates/work/board_settings.html": 1,
    "templates/work/companies.html": 3,
    "templates/work/company.html": 2,
    "templates/work/delete.html": 1,
    "templates/work/device_login.html": 3,
    "templates/work/device_sessions.html": 1,
    "templates/work/form.html": 1,
    "templates/work/invitation.html": 1,
    "templates/work/sop_catalog.html": 1,
    "templates/work/sop_delete.html": 1,
    "templates/work/sop_editor.html": 1,
    "templates/work/tasks.html": 1,
    "templates/work/workflow_forms/delete.html": 1,
    "templates/work/workflow_forms/editor.html": 1,
    "static/work/cards/surfaces/work-detail/dialog.js": 3,
    "static/work/cards/surfaces/work-detail/task-linked-card.js": 1,
}


def check_sources():
    marker = re.compile(r'<form\b|(?:createElement|element)\(\s*["\']form["\']')
    actual = {}
    for folder, extension in (("templates", "html"), ("static/work", "js")):
        for path in (ROOT / "work" / folder).rglob(f"*.{extension}"):
            count = len(marker.findall(path.read_text(encoding="utf-8")))
            if count:
                actual[path.relative_to(ROOT / "work").as_posix()] = count
    differences = [
        f"{name}: expected {FORM_SOURCES.get(name, 0)}, found {actual.get(name, 0)}"
        for name in sorted(actual.keys() | FORM_SOURCES.keys())
        if actual.get(name, 0) != FORM_SOURCES.get(name, 0)
    ]
    if differences:
        raise RuntimeError("Update the rendered audit for changed form sources:\n" + "\n".join(differences))


class QuietHandler(WSGIRequestHandler):
    def log_message(self, fmt, *args):
        pass


def app_fixture(directory):
    sys.path.insert(0, str(ROOT))
    os.environ.update({
        "DJANGO_SETTINGS_MODULE": "config.settings",
        "DATABASE_URL": f"sqlite:///{directory / 'audit.sqlite3'}",
        "DJANGO_DEBUG": "1",
        "DJANGO_ALLOWED_HOSTS": "127.0.0.1,testserver",
        "DJANGO_SECRET_KEY": "opsworkbox-render-audit",
        "GOOGLE_CLIENT_ID": "audit.apps.googleusercontent.com",
        "GOOGLE_CLIENT_SECRET": "offline-audit-only",
        "UMAMI_URL": "",
        "UMAMI_WEBSITE_ID": "",
        "OPSWORKBOX_RELAY_API_KEY": "",
    })
    import django
    django.setup()
    from datetime import timedelta
    from allauth.account.models import EmailAddress, EmailConfirmationHMAC
    from allauth.account.forms import default_token_generator
    from allauth.account.utils import user_pk_to_url_str
    from django.conf import settings
    from django.contrib.auth import get_user_model
    from django.core.management import call_command
    from django.core.wsgi import get_wsgi_application
    from django.test import Client
    from django.urls import reverse
    from django.utils import timezone
    from django.contrib.staticfiles.handlers import StaticFilesHandler
    from work.card_domain import create_card, save_workflow_template
    from work.company import create_company, create_invitation
    from work.device_auth import secret_digest
    from work.models import APIToken, Card, DeviceAuthorization, SOP, Schedule, Task, TaskTemplate

    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    settings.OPSWORKBOX_RELAY_API_KEY = ""
    call_command("migrate", interactive=False, verbosity=0)
    users = get_user_model()
    user = users.objects.create_user("layout-reviewer", "layout-reviewer@example.com", "Spacing-audit-password-1")
    social = users.objects.create_user("layout-social", "layout-social@example.com")
    EmailAddress.objects.create(user=user, email=user.email, primary=True, verified=True)
    pending = EmailAddress.objects.create(user=user, email="pending@example.com")
    membership = create_company(user, "Sample workspace")
    invitation, _ = create_invitation(membership)
    sop = SOP.objects.create(owner=user, company=membership.company, title="Sample instructions", slug="sample", body="Sample procedure.")
    today = timezone.localdate()
    template = save_workflow_template(user, membership.company, {
        "name": "Sample template",
        "countFields": [{"id": "reviewers", "label": "Reviewers", "min": 1, "max": 8, "default": 2}],
        "taskDefinitions": [
            {"refId": "main", "description": "Review sample", "anchor": "end",
             "repeat": {"countField": "reviewers"}},
            {"refId": "extra", "description": "Optional review", "optionalGroup": "extra"},
        ],
    })
    spare = TaskTemplate.objects.create(owner=user, company=membership.company, title="Unused layout fixture")
    card = create_card(user, membership.company, {
        "title": "Sample card", "templateId": template.pk, "anchorDate": today.isoformat(),
        "endDate": today.isoformat(), "optionalGroups": ["extra"],
    })
    task = Task.objects.create(
        owner=user, company=membership.company, title="Sample open task", card=card,
        workflow={"linkCard": {"templateType": "sample-layout-card"}},
    )
    standalone = Task.objects.create(owner=user, company=membership.company, title="Sample standalone task")
    waiting = Task.objects.create(
        owner=user, company=membership.company, title="Sample waiting task", card=card, status=Task.Status.WAITING,
        workflow={"waitingFor": "Sample reviewer", "followUpAt": timezone.localdate().isoformat()},
    )
    schedule = Schedule.objects.create(
        owner=user, company=membership.company, title="Sample schedule", template=template,
        frequency=Schedule.Frequency.DAILY, next_due=timezone.localdate(),
    )
    code = "BCDF-GHJK"
    DeviceAuthorization.objects.create(
        device_digest=secret_digest("device-code", "spacing-audit-device"),
        user_code_digest=secret_digest("user-code", code.replace("-", "")),
        requested_from="192.0.2.1", device_name="Sample terminal", next_poll_at=timezone.now(), poll_interval=5,
        expires_at=timezone.now() + timedelta(minutes=45),
    )
    APIToken.objects.create(
        user=user, digest="spacing-audit", device_name="Sample terminal",
        expires_at=timezone.now() + timedelta(days=1),
    )
    client = Client()
    client.force_login(user)
    session = client.session
    session["opsworkbox_company"] = membership.company_id
    session.save()
    social_client = Client()
    social_client.force_login(social)
    server = make_server("127.0.0.1", 0, StaticFilesHandler(get_wsgi_application()), handler_class=QuietHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    routes = {
        "account sign-in": ("public", reverse("account_login")),
        "account signup": ("public", reverse("account_signup")),
        "Google sign-in confirmation": ("public", reverse("google_login")),
        "account menu": ("member", reverse("board-settings")),
        "password reset request": ("public", reverse("account_reset_password")),
        "password reset": ("public", reverse("account_reset_password_from_key", kwargs={
            "uidb36": user_pk_to_url_str(user), "key": default_token_generator.make_token(user),
        })),
        "password change": ("member", reverse("account_change_password")),
        "password set": ("social", reverse("account_set_password")),
        "account email": ("member", reverse("account_email")),
        "email confirmation": ("public", reverse("account_confirm_email", args=[EmailConfirmationHMAC(pending).key])),
        "reauthenticate": ("member", reverse("account_reauthenticate")),
        "logout confirmation": ("member", reverse("account_logout")),
        "workspace settings": ("member", reverse("board-settings")),
        "workspace create": ("member", reverse("companies")),
        "company invitation form": ("member", reverse("company-detail", args=[membership.company_id])),
        "invitation acceptance": ("member", reverse("company-invite-accept", args=[invitation])),
        "device entry": ("member", reverse("device-login")),
        "device review": ("member", reverse("device-login")),
        "device sessions": ("member", reverse("device-sessions")),
        "tasks": ("member", reverse("tasks")),
        "task create": ("member", reverse("task-new")),
        "task edit": ("member", reverse("task-edit", args=[standalone.pk])),
        "task from template": ("member", reverse("template-task", args=[template.pk])),
        "task delete": ("member", reverse("task-delete", args=[standalone.pk])),
        "schedule create": ("member", reverse("schedule-new")),
        "schedule edit": ("member", reverse("schedule-edit", args=[schedule.pk])),
        "schedule from template": ("member", reverse("template-schedule", args=[template.pk])),
        "schedule delete": ("member", reverse("schedule-delete", args=[schedule.pk])),
        "card create": ("member", reverse("card-new")),
        "card create with options": ("member", reverse("card-new", query={"template": template.pk})),
        "card edit": ("member", reverse("card-edit", args=[card.pk])),
        "card task create": ("member", reverse("card-task-new", args=[card.pk])),
        "open card task": ("member", reverse("card-detail", args=[card.pk], query={"taskId": task.pk})),
        "waiting card task": ("member", reverse("card-detail", args=[card.pk], query={"taskId": waiting.pk})),
        "card template options": ("member", reverse("card-detail", args=[card.pk])),
        "template definition": ("member", reverse("template-detail", args=[template.pk])),
        "template create": ("member", reverse("template-new")),
        "template delete": ("member", reverse("template-delete", args=[spare.pk])),
        "SOP catalog": ("member", reverse("sops")),
        "SOP create": ("member", reverse("sop-new")),
        "SOP edit": ("member", reverse("sop-edit", args=[sop.slug])),
        "SOP delete": ("member", reverse("sop-delete", args=[sop.slug])),
    }
    return server, routes, {
        "member": client.cookies[settings.SESSION_COOKIE_NAME].value,
        "social": social_client.cookies[settings.SESSION_COOKIE_NAME].value,
    }, code


def reveal_scene(page, name, code):
    if name == "account menu":
        page.get_by_role("button", name="Account", exact=True).click()
        page.locator("#account-menu form").wait_for()
    elif name == "device review":
        page.locator("#device-code").fill(code)
        page.get_by_role("button", name="Continue", exact=True).click()
        page.locator("#device-review").wait_for()
    elif name.endswith("card task"):
        page.get_by_role("button", name="Back to card").wait_for()
        if name == "open card task":
            page.locator("dialog[open] .task-linked-card-form").wait_for()
        page.locator("dialog[open] details:has(form) > summary").evaluate_all(
            "(summaries) => summaries.forEach(summary => summary.parentElement.open = true)"
        )
        page.locator("dialog[open] .task-prerequisite-editor > summary").first.click()
        page.get_by_role("button", name="Save prerequisites").first.wait_for()
    elif name == "card template options":
        page.locator("dialog[open] .card-options").wait_for()
        assert page.locator(".card-count-field.workflow-field > input.dk-input").count() > 0
    elif name == "template definition":
        page.get_by_text("Edit definition", exact=True).click()
    elif name == "card create with options":
        page.locator("#card-template-options").wait_for()
    elif name == "account signup":
        page.locator("details.dk-details summary").click()


# Every native form encountered must match a scoped rule with an explicit
# field selector. Button-only and inline forms are classified separately.
def spacing_rule(form, name):
    form_id = form.get_attribute("id")
    classes = (form.get_attribute("class") or "").split()
    if name == "account sign-in" and form.get_attribute("action") == "/accounts/login/":
        return ":scope > div:has(input:not([type=hidden]))", BLOCK
    if name == "account signup" and form.get_attribute("action") == "/accounts/signup/":
        return ":scope > div:has(input:not([type=hidden]))", BLOCK
    if form_id == "device-enter":
        return ":scope > div:has(#device-code)", BLOCK
    if form_id == "device-review":
        return ":scope > .dk-dl, :scope > #device-warning", BLOCK
    if "workflow-fields" in classes:
        return ":scope > .workflow-field", BLOCK
    if "task-linked-card-form" in classes:
        return None  # The input and action form an inline control group.
    if "editor" in classes:
        return ":scope > .dk-field, :scope > #card-template-options > .dk-field", BLOCK
    if name in {"workspace settings", "account menu"} and "dk-stack" in classes:
        return FIELDS, BLOCK
    if name in {"password reset request", "password reset", "password change", "password set", "account email", "reauthenticate"}:
        if form.locator("input:not([type=hidden], [type=submit]), textarea, select").count():
            return FIELDS, BLOCK
    if not form.locator("input:not([type=hidden], [type=submit]), textarea, select").count():
        return None  # Disclosure, menu, confirmation, switch, hidden transport or click-only action.
    raise AssertionError(f"Unclassified form on {name}: id={form_id!r}, class={classes!r}")


def run_audit(checker, artifacts, widths, themes):
    with tempfile.TemporaryDirectory(prefix="opsworkbox-form-audit-") as tmp:
        server, routes, sessions, code = app_fixture(Path(tmp))
        base = f"http://127.0.0.1:{server.server_port}"
        failures = []
        audited = Counter()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                for width in widths:
                    for theme in themes:
                        for name, (identity, path) in routes.items():
                            with browser.new_context(viewport={"width": width, "height": 800}, color_scheme=theme) as context:
                                context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base + "/") else route.abort())
                                if identity != "public":
                                    context.add_cookies([{"name": "sessionid", "value": sessions[identity], "url": base}])
                                context.set_default_timeout(5000)
                                page = context.new_page()
                                tag = f"{name} / {width}px {theme}"
                                try:
                                    response = page.goto(base + path, wait_until="load")
                                    assert response and response.ok, f"Could not open {path} (HTTP {getattr(response, 'status', None)})"
                                    reveal_scene(page, name, code)
                                    page.evaluate("document.fonts.ready")
                                    assert page.locator("html").get_attribute("data-theme") == theme, "Requested Dakit theme did not render"
                                    failures.extend(audit_page(page, checker, tag, name, audited))
                                    if artifacts:
                                        filename = re.sub(r"[^a-z0-9]+", "-", tag.lower()).strip("-")
                                        page.screenshot(path=artifacts / f"{filename}.png", full_page=True)
                                except Exception as error:
                                    failures.append(f"{tag}: {error}")
                        print(f"Checked {len(routes)} states at {width}px {theme}", flush=True)
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
        for failure in failures:
            print(f"FAIL {failure}")
        print(f"{len(routes)} states × {len(widths)} widths × {len(themes)} themes; {sum(audited.values())} rendered form checks, {len(failures)} failures")
        for name, count in sorted(audited.items()):
            print(f"  {name}: {count}")
        return bool(failures)


def measure_linked_card_group(form):
    return form.evaluate("""form => {
        const label = form.querySelector('label').getBoundingClientRect();
        const button = form.querySelector('button').getBoundingClientRect();
        const probe = document.createElement('span');
        probe.style.cssText = 'position:absolute;visibility:hidden;width:var(--dk-gap-control)';
        form.append(probe);
        const required = probe.getBoundingClientRect().width;
        probe.remove();
        if (required <= 0) throw new Error('Undefined Dakit control-gap token');
        return {
            required,
            gap: button.top >= label.bottom ? button.top - label.bottom : button.left - label.right
        };
    }""")


def audit_page(page, checker, tag, name, audited):
    failures = []
    actual = 0
    for form in page.locator("form:visible").all():
        rule = spacing_rule(form, name)
        if not rule:
            if "task-linked-card-form" in (form.get_attribute("class") or "").split():
                control = measure_linked_card_group(form)
                audited[f"{name} (linked card controls)"] += 1
                if control["gap"] + 0.5 < control["required"]:
                    failures.append(
                        f"{tag}: linked Card input to action = {control['gap']:g}px "
                        f"(minimum {control['required']:g}px, --dk-gap-control)"
                    )
            continue
        fields, token = rule
        measured = checker.measure_form(form, fields, ACTIONS, token)
        audited[name] += 1
        actual += 1
        if name == "account email":
            actions = form.locator(":scope > .dk-cluster button")
            assert actions.count() > 0, "Email actions are missing the Dakit action cluster"
            assert all("dk-button" in (item.get_attribute("class") or "") for item in actions.all()), "Email actions are missing Dakit button styles"
        for gap in measured["gaps"]:
            if gap["pixels"] + 0.5 < measured["required"]:
                failures.append(
                    f"{tag}: {gap['between']} = {gap['pixels']:g}px "
                    f"(minimum {measured['required']:g}px, {token})"
                )
    for container, fields, actions in FORM_LIKE.get(name, []):
        panel = page.locator(container).first
        measured = checker.measure_form(panel, fields, actions, BLOCK)
        audited[name] += 1
        for gap in measured["gaps"]:
            if gap["pixels"] + 0.5 < measured["required"]:
                failures.append(
                    f"{tag} ({container}): {gap['between']} = {gap['pixels']:g}px "
                    f"(minimum {measured['required']:g}px, {BLOCK})"
                )
    if name in EXPECTED_STACKS and actual != EXPECTED_STACKS[name]:
        failures.append(f"{tag}: expected {EXPECTED_STACKS[name]} measured forms, found {actual}")
    return failures


FORM_LIKE = {
    "open card task": [
        (".task-prerequisite-options", ":scope > label", "button"),
    ],
    "waiting card task": [
        (".task-prerequisite-options", ":scope > label", "button"),
    ],
    "card template options": [
        ("dialog[open] .card-options", ":scope > label", "button"),
    ],
    "template definition": [
        (".runtime-template-editor > .dk-stack", ":scope > textarea", ".runtime-template-editor-actions button"),
    ],
}


EXPECTED_STACKS = {
    "account sign-in": 1, "account signup": 1, "password reset request": 1, "password reset": 1,
    "password change": 1, "password set": 1, "account email": 2, "reauthenticate": 1,
    "workspace settings": 1, "account menu": 1, "workspace create": 1, "company invitation form": 1, "device entry": 1,
    "device review": 1, "task create": 1, "task edit": 1, "task from template": 1, "schedule create": 1,
    "schedule edit": 1, "schedule from template": 1, "card create": 1, "card create with options": 1,
    "card edit": 1, "card task create": 1, "open card task": 7,
    "waiting card task": 9, "template create": 1, "SOP create": 1, "SOP edit": 1,
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checker", type=Path, required=True)
    parser.add_argument("--screenshots", "--artifacts", dest="artifacts", type=Path)
    parser.add_argument("--width", type=int, action="append", choices=(360, 768, 1280))
    parser.add_argument("--theme", action="append", choices=("light", "dark"))
    args = parser.parse_args()
    check_sources()
    spec = importlib.util.spec_from_file_location("dakit_form_checker", args.checker.resolve())
    if not spec or not spec.loader:
        raise RuntimeError("Could not import the Dakit form checker")
    checker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(checker)
    if args.artifacts:
        args.artifacts.mkdir(parents=True, exist_ok=True)
    return run_audit(checker, args.artifacts, args.width or (360, 768, 1280), args.theme or ("light", "dark"))


if __name__ == "__main__":
    raise SystemExit(main())
