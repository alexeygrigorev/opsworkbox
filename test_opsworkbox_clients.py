import asyncio
import io
import os
import stat
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from unittest import TestCase
from unittest.mock import Mock, patch

from mcp import Client as MCPClient

from opsworkbox_cli import build_parser, definition_file, execute, login
from opsworkbox_client import APIError, Client, ClientError
from opsworkbox_mcp import server


class ClientTests(TestCase):
    def test_device_login_polls_then_stores_origin_scoped_private_token(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {"XDG_CONFIG_HOME": directory}, clear=True
        ):
            client = Client()
            challenge = {
                "user_code": "ABCD-EFGH",
                "device_code": "private-device-code",
                "verification_uri": f"{client.origin}/device/",
                "interval": 1,
                "expires_in": 60,
            }
            token = "issued-api-token"
            with (
                patch.object(client, "request", side_effect=[
                    challenge,
                    APIError(400, {"error": "authorization_pending"}),
                    {"access_token": token, "token_type": "Bearer", "expires_in": 3600},
                ]) as request,
                patch("opsworkbox_cli.time.sleep"),
                redirect_stdout(io.StringIO()) as output,
                redirect_stderr(io.StringIO()) as instructions,
            ):
                login(client)
            self.assertIn("ABCD-EFGH", instructions.getvalue())
            self.assertNotIn("private-device-code", instructions.getvalue())
            self.assertNotIn(token, output.getvalue())
            self.assertEqual(request.call_count, 3)
            self.assertEqual(Client().access_token(), token)
            self.assertEqual(stat.S_IMODE(client.credential_path.stat().st_mode), 0o600)
            with self.assertRaises(ClientError):
                Client("https://work.example").access_token()

    def test_redirect_is_blocked_without_forwarding_credentials(self):
        paths = []

        class RedirectingAPI(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                paths.append(self.path)
                self.send_response(302)
                self.send_header("Location", "/different")
                self.end_headers()

        with ThreadingHTTPServer(("127.0.0.1", 0), RedirectingAPI) as http_server:
            thread = Thread(target=http_server.serve_forever, kwargs={"poll_interval": 0.02})
            thread.start()
            try:
                with patch.dict(os.environ, {"OPSWORKBOX_TOKEN": "api-token"}, clear=True):
                    with self.assertRaisesRegex(ClientError, "redirected"):
                        Client(f"http://127.0.0.1:{http_server.server_port}").list("tasks")
            finally:
                http_server.shutdown()
                thread.join()
        self.assertEqual(paths, ["/api/v1/tasks/"])

    def test_login_refuses_remote_plain_http(self):
        with self.assertRaisesRegex(ClientError, "HTTPS"):
            Client("http://work.example")

    def test_cli_can_clear_optional_fields_and_reopen_tasks(self):
        args = vars(build_parser().parse_args(["--company", "4", "tasks", "update", "2", "--clear-due-on", "--no-completed"]))
        self.assertEqual(args.pop("company"), 4)
        args.pop("url")
        client = Mock()
        execute(args, client)
        client.update.assert_called_once_with("tasks", 2, {"due_on": None, "completed": False})

    def test_template_import_reads_yaml_and_keeps_dates_as_strings(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml") as definition:
            definition.write("anchorDate: 2027-01-05\ntaskDefinitions:\n  - refId: step\n")
            definition.flush()
            self.assertEqual(definition_file(definition.name), {
                "anchorDate": "2027-01-05", "taskDefinitions": [{"refId": "step"}],
            })

    def test_cli_builds_source_card_request_and_sop_slug_route(self):
        args = vars(build_parser().parse_args(["cards", "create", "--template", "review", "--date", "2027-01-08"]))
        args.pop("url")
        args.pop("company")
        client = Mock()
        client.template_id.return_value = 7
        execute(args, client)
        client.create.assert_called_once_with("cards", {"templateId": 7, "anchorDate": "2027-01-08"})

        client = Client()
        with patch.object(client, "request") as request:
            client.show("sops", "/sops/week-one/session-two/")
            request.assert_called_once_with("GET", "sops/week-one/session-two/", use_company=True)
            with self.assertRaises(ClientError):
                client.show("sops", "../session-two")

    def test_cards_cli_list_uses_the_source_archive_default_and_filters(self):
        args = vars(build_parser().parse_args(["cards", "list", "--mine", "--stage", "announced", "--limit", "3"]))
        args.pop("url")
        args.pop("company")
        client = Client()
        with patch.object(client, "list") as request:
            execute(args, client)
            request.assert_called_once_with("cards", {"owner": "me", "stage": "announced", "limit": 3, "excludeArchived": "true"})

        args = vars(build_parser().parse_args(["cards", "list", "--all", "--owner", "team"]))
        args.pop("url")
        args.pop("company")
        with patch.object(client, "list") as request:
            execute(args, client)
            request.assert_called_once_with("cards", {"owner": "team", "limit": 200})

    def test_board_rename_keeps_stage_keys_and_cli_aliases_use_canonical_values(self):
        args = vars(build_parser().parse_args([
            "cards", "rename-stages", "--first", "Queued", "--second", "Executing", "--third", "Review",
        ]))
        args.pop("url")
        args.pop("company")
        client = Client()
        with patch.object(client, "request") as request:
            execute(args, client)
            request.assert_called_once_with("PATCH", "cards/settings/", {
                "stageLabels": {"preparation": "Queued", "announced": "Executing", "after-event": "Review"},
            }, use_company=True)
        args = vars(build_parser().parse_args(["cards", "list", "--stage", "wrap-up"]))
        self.assertEqual(args["stage"], "after-event")

    def test_reviewed_card_change_carries_preview_token(self):
        client = Client()
        with (
            patch.object(client, "versioned", return_value={"counts": {"sessions": 2}, "expectedVersion": 3}),
            patch.object(client, "preview_card_template_update", return_value={"preview": {"previewToken": "a" * 64}}) as preview,
            patch.object(client, "card_action") as action,
        ):
            client.apply_card_template_update(2, {"counts": {"sessions": 2}})
            preview.assert_called_once_with(2, {"counts": {"sessions": 2}})
            action.assert_called_once_with(
                2, "template-update", {"counts": {"sessions": 2}, "expectedVersion": 3, "previewToken": "a" * 64},
            )

    def test_accept_invitation_checks_origin_when_pasting_a_url(self):
        client = Client("https://work.example")
        with patch.object(client, "request") as request:
            with self.assertRaisesRegex(ClientError, "another OpsWorkbox server"):
                client.accept_invitation("https://other.example/invitations/secret-code/")
            request.assert_not_called()
            client.accept_invitation("https://work.example/invitations/secret-code/")
            request.assert_called_once_with("POST", "invitations/accept/", {"code": "secret-code"})


class MCPTests(TestCase):
    def test_tool_discovery_and_task_update(self):
        expected = {
            f"{verb}_{noun}"
            for noun in ("sop", "template", "task", "schedule")
            for verb in ("get", "create", "update", "delete")
        }
        expected.update(f"list_{noun}" for noun in ("sops", "templates", "tasks", "schedules"))
        expected.update({
            "list_companies", "create_company", "list_company_members", "create_company_invitation", "accept_invitation",
            "list_cards", "get_card", "get_board_settings", "update_board_stage_labels",
            "create_card", "update_card", "delete_card", "park_card", "resume_card",
            "list_card_tasks", "create_card_task", "preview_card_template_update", "apply_card_template_update",
            "preview_card_template_updates", "apply_card_template_updates", "preview_card_task_redate",
            "redate_card_tasks", "update_card_task", "perform_card_task_action", "list_task_attachments",
            "upload_task_attachment", "download_task_attachment", "delete_task_attachment",
        })

        async def interact():
            async with MCPClient(server) as mcp:
                tools = await mcp.list_tools()
                result = await mcp.call_tool(
                    "update_task", {"company_id": 4, "task_id": 9, "completed": True, "clear_due_on": True}
                )
                return tools, result

        with patch("opsworkbox_mcp.Client") as factory:
            factory.return_value.update.return_value = {"id": 9, "completed": True}
            tools, result = asyncio.run(interact())
        self.assertEqual({tool.name for tool in tools.tools}, expected)
        self.assertFalse(result.is_error)
        factory.assert_called_once_with(company_id=4, client_name="mcp")
        factory.return_value.update.assert_called_once_with("tasks", 9, {"completed": True, "due_on": None})
