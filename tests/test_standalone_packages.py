"""Installation contracts for independently selectable marketplace packages."""

import json
import unittest
from pathlib import Path


PLUGINS = Path(__file__).resolve().parents[1] / 'plugins'


class StandalonePackageTest(unittest.TestCase):
    def test_writing_installs_without_engineering_plugins_or_session_hooks(self):
        package = PLUGINS / 'daedalus-writing'
        manifest = json.loads((package / '.claude-plugin/plugin.json').read_text())
        self.assertEqual(manifest.get('dependencies', []), [])
        self.assertNotIn('hooks', manifest)
        self.assertFalse((package / 'hooks/hooks.json').exists())
        self.assertTrue((package / 'skills/natural-japanese/SKILL.md').is_file())

    def test_stack_and_design_guides_install_without_companion_plugins(self):
        for name in ('java', 'springboot', 'frontend', 'typescript', 'nextjs',
                     'python', 'fastapi', 'react', 'infra', 'postgres', 'impeccable'):
            with self.subTest(package=name):
                manifest = PLUGINS / f'daedalus-{name}' / '.claude-plugin/plugin.json'
                self.assertEqual(json.loads(manifest.read_text()).get('dependencies', []), [])
