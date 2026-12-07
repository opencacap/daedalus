"""Exercise VS Code session naming without requiring an editor or websocket package."""

import asyncio
import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, patch


SCRIPT = (Path(__file__).resolve().parents[1] / "plugins/daedalus-team-workflow/skills/setup"
          / "scripts/rename_vscode_session.py")
spec = importlib.util.spec_from_file_location("rename_vscode_session", SCRIPT)
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)
SESSION = "ahp-session:/main"
HOST = {"type": "editor", "instanceId": "window", "pid": 2, "address": "/test/editor.sock"}
TITLE = 'APP#7 · Decide whether to keep "$HOME" and `examples`'


class VSCodeSessionNameTest(unittest.TestCase):
    def test_discovery_selects_the_exact_resource_not_the_title(self):
        host = {"host": HOST, "sessions": [{"resource": SESSION, "title": TITLE}]}
        other = {"host": {**HOST, "pid": 1}, "sessions": [{"resource": "other", "title": TITLE}]}
        with patch.object(helper, "code_json", return_value=[other, host]):
            self.assertEqual(helper.locate(SESSION), (HOST, TITLE))
        for hosts in ([other], [host, host]):
            with self.subTest(hosts=hosts), patch.object(helper, "code_json", return_value=hosts):
                with self.assertRaisesRegex(RuntimeError, "exactly one"):
                    helper.locate(SESSION)

    def test_endpoint_is_bound_to_the_discovered_editor_and_socket(self):
        endpoint = {**HOST, "endpoint": {"type": "socket", "path": HOST["address"]},
                    "connectionToken": "test-only"}
        for override in ({"pid": 1}, {"instanceId": "other"},
                         {"endpoint": {"type": "socket", "path": "/other"}},
                         {"endpoint": {"type": "tcp", "host": "localhost", "port": 123}}):
            with self.subTest(override=override), patch.object(
                    helper, "code_json", return_value={"endpoints": [{**endpoint, **override}]}):
                with self.assertRaisesRegex(RuntimeError, "socket"):
                    helper.socket_endpoint(HOST)

    def test_only_the_requested_session_can_acknowledge_the_title_change(self):
        for rejected in (False, True):
            with self.subTest(rejected=rejected), patch.object(helper, "uuid4", return_value="client"):
                action = {"type": "session/titleChanged", "title": TITLE}
                event = {"channel": SESSION, "action": action,
                         "origin": {"clientId": "client", "clientSeq": 1}}
                ws = AsyncMock()
                ws.recv.side_effect = map(json.dumps, [
                    {"id": 1, "result": {"snapshots": [{"resource": SESSION}]}},
                    {"method": "action", "params": {**event, "channel": "other"}},
                    {"method": "action", "params": {**event, "origin": None}},
                    {"method": "action", "params": {**event, "rejectionReason": "denied"} if rejected else event},
                ])
                if rejected:
                    with self.assertRaisesRegex(RuntimeError, "rejected"):
                        asyncio.run(helper.set_title(ws, SESSION, TITLE))
                else:
                    asyncio.run(helper.set_title(ws, SESSION, TITLE))
                init, dispatch = [json.loads(call.args[0]) for call in ws.send.await_args_list]
                self.assertEqual(init["params"]["initialSubscriptions"], [SESSION])
                self.assertEqual(dispatch["method"], "dispatchAction")
                self.assertEqual(dispatch["params"], {"channel": SESSION, "action": action, "clientSeq": 1})
                self.assertEqual(ws.recv.await_count, 4)

    def test_success_requires_the_editor_catalog_to_reflect_the_change(self):
        with patch.object(helper, "locate", return_value=(HOST, "old")), patch.object(
                helper, "socket_endpoint", return_value=(HOST["address"], "token")), patch.object(
                helper, "dispatch_title", new_callable=AsyncMock):
            with self.assertRaisesRegex(RuntimeError, "did not return"):
                helper.rename(SESSION, TITLE)

    def test_already_named_session_does_not_request_credentials(self):
        with patch.object(helper, "locate", return_value=(HOST, TITLE)), patch.object(
                helper, "socket_endpoint") as endpoint:
            helper.rename(SESSION, TITLE)
            endpoint.assert_not_called()


if __name__ == "__main__":
    unittest.main()
