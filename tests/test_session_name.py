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


PLUGINS = Path(__file__).resolve().parents[1] / 'plugins'
TEAM = PLUGINS / 'daedalus-team-workflow'
SCRIPT = TEAM / 'skills/setup/scripts/rename_session.py'
TITLE = 'Design / #7 · Decide whether to keep "$HOME" and `examples`'


def rename(host, title):
    with patch.object(sys, 'argv', [str(SCRIPT), host]), patch.object(sys, 'stdin', io.StringIO(title)):
        runpy.run_path(str(SCRIPT), run_name='__main__')


class SessionNameTest(unittest.TestCase):
    def test_review_can_load_without_installing_the_team_workflow(self):
        core = PLUGINS / 'daedalus-core'
        manifest = json.loads((core / '.claude-plugin/plugin.json').read_text())
        self.assertFalse(manifest.get('dependencies'))
        self.assertFalse(manifest.get('hooks'))
        self.assertFalse((core / 'hooks/hooks.json').exists())

    def test_marketplace_can_install_the_complete_workflow(self):
        marketplace = json.loads((PLUGINS.parent / '.claude-plugin/marketplace.json').read_text())
        entries = {p['name']: p for p in marketplace['plugins']}
        for name in ('caveman', 'ponytail', 'mattpocock-skills'):
            with self.subTest(name=name):
                self.assertRegex(entries[name]['source']['sha'], r'^[a-f0-9]{40}$')
        entry = entries[TEAM.name]
        package = PLUGINS.parent / entry['source']
        manifest = json.loads((package / '.claude-plugin/plugin.json').read_text())
        self.assertCountEqual(manifest['dependencies'], [
            'daedalus-core', 'mattpocock-skills', 'caveman', 'ponytail',
        ])

    def test_session_start_points_workflows_to_the_installed_naming_guide(self):
        hooks = json.loads((TEAM / 'hooks/hooks.json').read_text())['hooks']['SessionStart']
        with tempfile.TemporaryDirectory() as repo:
            instructions = ''.join(
                subprocess.check_output(
                    ['sh', '-c', hook['command']], cwd=repo,
                    env={'PATH': os.defpath, 'CLAUDE_PLUGIN_ROOT': str(TEAM)},
                    text=True, timeout=5,
                )
                for group in hooks for hook in group['hooks'] if hook['type'] == 'command'
            )
        guide = 'skills/setup/session-names.md'
        self.assertIn(str(TEAM / guide), instructions, 'SessionStart must locate the installed guide')
        self.assertTrue((TEAM / guide).is_file())
        self.assertIn('Minimum Test Coverage: 80%', instructions)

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
