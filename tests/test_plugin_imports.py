"""Exercise the imported launcher's policy without downloading an engine."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / 'plugins/daedalus-impeccable'
LAUNCHER = PLUGIN / 'skills/impeccable/scripts/impeccable'


@unittest.skipUnless(os.name == 'posix', 'POSIX launcher integration')
class ImpeccableLauncherTest(unittest.TestCase):
    def test_engine_has_matching_checksums_for_every_target(self):
        version = (LAUNCHER.parent / 'VERSION').read_text().strip()
        targets = []
        for line in (LAUNCHER.parent / 'engine-checksums.txt').read_text().splitlines():
            if not line or line.startswith('#'):
                continue
            release, asset, digest = line.split()
            self.assertEqual(release, version)
            self.assertRegex(digest, r'^[0-9a-f]{64}$')
            targets.append(asset)
        self.assertCountEqual(targets, [
            'impeccable-darwin-arm64', 'impeccable-darwin-x64',
            'impeccable-linux-arm64', 'impeccable-linux-x64', 'impeccable-windows-x64.exe',
        ])

    def test_apply_policy_arguments_and_exit_status_reach_engine(self):
        with tempfile.TemporaryDirectory(prefix='impeccable test ') as directory:
            engine = Path(directory) / 'fake engine'
            engine.write_text(
                '#!/bin/sh\n'
                'printf "%s\\n" "$IMPECCABLE_LIVE_COPY_AGENT" "$IMPECCABLE_SKILL_DIR" "$PWD" "$@"\n'
                'exit 7\n'
            )
            engine.chmod(0o755)
            for mode, expected in [(None, 'chat'), ('auto', 'chat'), ('codex', 'chat'),
                                   ('claude', 'chat'), ('off', 'off'), ('false', 'false')]:
                with self.subTest(mode=mode):
                    env = dict(os.environ, IMPECCABLE_BIN=str(engine))
                    for key in ['IMPECCABLE_LIVE_COPY_AGENT', 'IMPECCABLE_SKILL_DIR', 'IMPECCABLE_SELF']:
                        env.pop(key, None)
                    if mode is not None:
                        env['IMPECCABLE_LIVE_COPY_AGENT'] = mode
                    result = subprocess.run(
                        ['sh', str(LAUNCHER), 'live', 'a target with spaces'],
                        env=env, cwd=directory, capture_output=True, text=True, timeout=10,
                    )
                    self.assertEqual(result.returncode, 7, result.stderr)
                    mode_seen, skill_dir, working_dir, *args = result.stdout.splitlines()
                    self.assertEqual(mode_seen, expected)
                    self.assertEqual(skill_dir, str(LAUNCHER.parent.parent))
                    self.assertTrue(os.path.samefile(working_dir, directory))
                    self.assertEqual(args, ['live', 'a target with spaces'])

    def test_each_hook_forwards_payload_through_bundled_launcher(self):
        hooks = json.loads((PLUGIN / 'hooks/hooks.json').read_text())['hooks']
        with tempfile.TemporaryDirectory() as directory:
            engine = Path(directory) / 'engine'
            engine.write_text('#!/bin/sh\nprintf "%s\\n" "$1" "$IMPECCABLE_LIVE_COPY_AGENT"\ncat\n')
            engine.chmod(0o755)
            env = dict(os.environ, IMPECCABLE_BIN=str(engine), CLAUDE_PLUGIN_ROOT=str(PLUGIN))
            for event, groups in hooks.items():
                with self.subTest(event=event):
                    command = groups[0]['hooks'][0]['command']
                    payload = json.dumps({'hook_event_name': event, 'turn_id': 'codex-test'})
                    result = subprocess.run(['sh', '-c', command], input=payload,
                        env=env, cwd=directory, capture_output=True, text=True, timeout=10)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, 'hook\nchat\n' + payload)


if __name__ == '__main__':
    unittest.main()
