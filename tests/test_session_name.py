"""Exercise the plugin's session-name helper without touching real conversations."""

import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


CORE = Path(__file__).resolve().parents[1] / 'plugins/daedalus-core'
SCRIPT = CORE / 'skills/setup/scripts/rename_session.py'
TITLE = 'Design / #7 · Decide whether to keep "$HOME" and `examples`'


def rename(host, title):
    with patch.object(sys, 'argv', [str(SCRIPT), host]), patch.object(sys, 'stdin', io.StringIO(title)):
        runpy.run_path(str(SCRIPT), run_name='__main__')


class SessionNameTest(unittest.TestCase):
    def test_session_start_points_workflows_to_the_installed_naming_guide(self):
        hooks = json.loads((CORE / 'hooks/hooks.json').read_text())['hooks']['SessionStart']
        with tempfile.TemporaryDirectory() as repo:
            instructions = ''.join(
                subprocess.check_output(
                    ['sh', '-c', hook['command']], cwd=repo,
                    env={'PATH': os.defpath, 'CLAUDE_PLUGIN_ROOT': str(CORE)},
                    text=True, timeout=5,
                )
                for group in hooks for hook in group['hooks'] if hook['type'] == 'command'
            )
        guide = 'skills/setup/session-names.md'
        self.assertTrue(guide in instructions, 'SessionStart did not expose the naming guide')
        self.assertTrue((CORE / guide).is_file())

    def test_codex_round_trip_preserves_repo_supplied_title(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp, 'codex')
            exe.write_text('#!' + sys.executable + '\n' + """
import json, sys
assert sys.argv[1:] == ['app-server', '--stdio']
def read(): return json.loads(sys.stdin.readline())
def reply(req, value): print(json.dumps({'id': req['id'], 'result': value}), flush=True)
req = read()
assert req['method'] == 'initialize'
reply(req, {})
assert read()['method'] == 'initialized'
req = read()
assert req['method'] == 'thread/name/set' and req['params']['threadId'] == 'codex-session'
title = req['params']['name']
assert title == 'Design / #7 · Decide whether to keep "$HOME" and `examples`'
print(json.dumps({'method':'thread/name/updated'}), flush=True)
reply(req, {})
req = read()
assert req['method'] == 'thread/read' and req['params']['threadId'] == 'codex-session'
reply(req, {'thread': {'name': title}})
""")
            exe.chmod(0o755)
            with patch.dict(os.environ, PATH=tmp + os.pathsep + os.environ['PATH'],
                            CODEX_THREAD_ID='codex-session'):
                rename('codex', TITLE)

    def test_claude_uses_current_session_and_preserves_title(self):
        from unittest.mock import Mock
        sdk = Mock()
        with patch.dict(sys.modules, claude_agent_sdk=sdk), patch.dict(os.environ, CLAUDE_CODE_SESSION_ID='current'):
            rename('claude', TITLE)
        sdk.rename_session.assert_called_once_with('current', TITLE)

    def test_rejects_blank_title_and_missing_host_id(self):
        for host, title in [('claude', '  '), ('codex', TITLE), ('claude', TITLE)]:
            with self.subTest(host=host, title=title), patch.dict(os.environ, {}, clear=True):
                with self.assertRaises(SystemExit) as failed:
                    rename(host, title)
                self.assertNotEqual(failed.exception.code, 0)
