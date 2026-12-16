"""Verify that daedalus-land reads its config at the merge base with the target, never from the PR head."""
import tempfile
import unittest
from pathlib import Path

from land_fixtures import Repo, core_report, numbered, recorded, run_round

POINTER = "## Agent skills\n\n### Quality gate\n\nConfig for `daedalus-land`. See `docs/agents/land.yml`.\n"
# The example of the spec, with other values, so that a default never passes for a value that was read.
CONFIG = """\
path: skill                    # or: workflow
models:
  review:
    full: model-full
    delta: model-delta
  judge: model-judge           # matcher tier 2 and reply classifier
budget:
  fullUsd: 7
  deltaUsd: 2.5
forge:
  github:
    credential:
      kind: github-app         # or: token
      appId: 123456
      privateKey: env:DAEDALUS_LAND_GH_APP_KEY   # or file:<path> | keychain:<name>
  gitlab:
    credential:
      kind: token
      token: "env:DAEDALUS_LAND_GL_TOKEN"
post:
  language: en                 # the bot's own fixed text only
  badgeUrl: null
  iconUrl: null
"""


class ConfigCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()

    def repo(self, **base_files):
        """A repo whose target branch holds `base_files`, with a PR that adds one line to src/app.py."""
        repo = Repo(self.tmp / "repo", {"src/app.py": numbered(20), **base_files})
        repo.commit(**{"src/app.py": numbered(21)})
        return repo

    def run_round(self, repo, name="r1", state=None, replay=None):
        replay = [recorded(core_report())] if replay is None else replay
        return run_round(repo, self.tmp / name, replay=replay, state=state and self.tmp / state)

    def call(self, repo):
        result = self.run_round(repo)
        self.assertEqual(result.done.returncode, 0, result.done.stderr)
        return result.report["calls"][0], result.report


class ConfigAtMergeBaseTest(ConfigCase):
    def test_the_config_the_agent_skills_section_names_is_read_at_the_merge_base(self):
        repo = self.repo(**{"AGENTS.md": POINTER, "docs/agents/land.yml": CONFIG})

        call, report = self.call(repo)

        self.assertEqual((call["model"], call["budgetUsd"], call["path"]), ("model-full", 7, "skill"))
        self.assertEqual(report["config"], "docs/agents/land.yml")
        self.assertEqual(report["notes"], [])

    def test_a_delta_round_uses_the_delta_model_and_budget(self):
        repo = self.repo(**{"AGENTS.md": POINTER, "docs/agents/land.yml": CONFIG})
        self.run_round(repo)
        repo.commit(**{"src/app.py": numbered(22)})

        call = self.run_round(repo, "r2", state="r1").report["calls"][0]

        self.assertEqual((call["model"], call["budgetUsd"]), ("model-delta", 2.5))

    def test_a_config_changed_on_the_pr_head_is_ignored(self):
        repo = self.repo(**{"AGENTS.md": POINTER, "docs/agents/land.yml": CONFIG})
        repo.commit(**{"docs/agents/land.yml": CONFIG.replace("model-full", "model-from-the-pr").replace("7", "700")})

        call, report = self.call(repo)

        self.assertEqual((call["model"], call["budgetUsd"]), ("model-full", 7))
        self.assertEqual(report["notes"], ["this PR changes the quality gate config; the base version was used"])

    def test_a_config_added_on_the_pr_head_is_ignored(self):
        repo = self.repo()
        repo.commit(**{"AGENTS.md": POINTER, "docs/agents/land.yml": CONFIG})

        call, report = self.call(repo)

        self.assertEqual((call["model"], call["budgetUsd"], call["path"]), ("claude-opus-5-5", 20, "workflow"))
        self.assertIsNone(report["config"])

    def test_a_config_that_the_base_names_but_only_the_pr_head_holds_is_ignored_with_a_note(self):
        repo = self.repo(**{"AGENTS.md": POINTER})
        repo.commit(**{"docs/agents/land.yml": CONFIG})

        call, report = self.call(repo)

        self.assertEqual(call["model"], "claude-opus-5-5")
        self.assertEqual(report["notes"],
                         ["quality gate config docs/agents/land.yml is not on the base branch; defaults used"])

    def test_a_pointer_moved_on_the_pr_head_is_ignored(self):
        repo = self.repo(**{"AGENTS.md": POINTER, "docs/agents/land.yml": CONFIG})
        repo.commit(**{"AGENTS.md": POINTER.replace("land.yml", "mine.yml"), "docs/agents/mine.yml": "path: workflow\n"})

        call, _ = self.call(repo)

        self.assertEqual((call["model"], call["path"]), ("model-full", "skill"))

    def test_the_pointer_is_found_through_an_import_and_in_claude_rules(self):
        for name, files in {
            "import": {"CLAUDE.md": "@docs/agents/index.md\n", "docs/agents/index.md": POINTER},
            "rules": {".claude/rules/review.md": POINTER},
        }.items():
            with self.subTest(pointer=name):
                repo = Repo(self.tmp / name, {"src/app.py": numbered(20), "docs/agents/land.yml": CONFIG, **files})
                repo.commit(**{"src/app.py": numbered(21)})

                self.assertEqual(self.call(repo)[0]["model"], "model-full")

    def test_the_pointer_and_the_default_path_of_earlier_versions_still_work(self):
        legacy = "## Agent skills\n\n### PR review\n\nSee `docs/agents/land.yml`.\n"
        for name, files in {
            "pointer": {"AGENTS.md": legacy, "docs/agents/land.yml": CONFIG},
            "default path": {"docs/agents/pr-review.yml": CONFIG},
        }.items():
            with self.subTest(legacy=name):
                repo = Repo(self.tmp / name.replace(" ", "-"), {"src/app.py": numbered(20), **files})
                repo.commit(**{"src/app.py": numbered(21)})

                self.assertEqual(self.call(repo)[0]["model"], "model-full")

    def test_without_a_pointer_the_default_path_is_read(self):
        repo = self.repo(**{"docs/agents/quality-gate.yml": "models:\n  review:\n    full: model-at-default-path\n"})

        call, report = self.call(repo)

        self.assertEqual((call["model"], call["budgetUsd"]), ("model-at-default-path", 20))
        self.assertEqual(report["config"], "docs/agents/quality-gate.yml")

    def test_no_config_means_defaults(self):
        call, report = self.call(self.repo())

        self.assertEqual((call["model"], call["budgetUsd"], call["path"]), ("claude-opus-5-5", 20, "workflow"))
        self.assertEqual((report["config"], report["notes"]), (None, []))


class ConfigFormatTest(ConfigCase):
    def test_what_the_yaml_subset_does_not_cover_stops_the_round_with_the_line(self):
        rejected = {
            "models:\n  review: [a, b]\n": "docs/agents/quality-gate.yml line 2: only `key: value` mappings of scalars",
            "models:\n  - review\n": "docs/agents/quality-gate.yml line 2: only `key: value` mappings of scalars",
            "path: |\n  workflow\n": "docs/agents/quality-gate.yml line 1: only `key: value` mappings of scalars",
            "budget:\n\tfullUsd: 5\n": "docs/agents/quality-gate.yml line 2: tabs are not allowed in indentation",
            "budget:\n    fullUsd: 5\n  deltaUsd: 3\n": "docs/agents/quality-gate.yml line 3: indentation does not match",
            "path: workflow\npath: skill\n": "docs/agents/quality-gate.yml line 2: duplicate key `path`",
            "budgets:\n  fullUsd: 5\n": "docs/agents/quality-gate.yml: unknown key `budgets`",
            "budget:\n  fullUsd: lots\n": "docs/agents/quality-gate.yml: `budget.fullUsd` must be a number above 0",
            "budget: 5\n": "docs/agents/quality-gate.yml: `budget` must be a mapping",
            "path: fast\n": "docs/agents/quality-gate.yml: `path` must be workflow or skill",
            "models:\n  judge: \"a\\\\b\"\n": "docs/agents/quality-gate.yml line 2: only `key: value` mappings of scalars",
            "models:\n  judge: 5\n": "docs/agents/quality-gate.yml: `models.judge` must be a string",
            "post:\n  language: ja\n": "docs/agents/quality-gate.yml: `post.language` must be en: the bot's own text has no "
                                       "other language yet",
            "post:\n  badgeUrl: http://example.com/b.svg\n": "docs/agents/quality-gate.yml: `post.badgeUrl` must be an https URL",
            "post:\n  iconUrl: https://example.com/i.png?a=(1)\n": "docs/agents/quality-gate.yml: `post.iconUrl` must be an https URL",
            "post:\n  iconUrl: 5\n": "docs/agents/quality-gate.yml: `post.iconUrl` must be an https URL",
            "review:\n  stack: 5\n": "docs/agents/quality-gate.yml: `review.stack` must be plugin names separated by commas",
            "review:\n  stack: daedalus-python, ../x\n": "docs/agents/quality-gate.yml: `review.stack` must be plugin names "
                                                       "separated by commas",
            "review:\n  stack: daedalus-core\n": "docs/agents/quality-gate.yml: `review.stack` names daedalus-core, "
                                                 "which every round loads",
        }
        for number, (text, message) in enumerate(rejected.items()):
            with self.subTest(config=text):
                repo = Repo(self.tmp / str(number), {"src/app.py": numbered(20), "docs/agents/quality-gate.yml": text})
                repo.commit(**{"src/app.py": numbered(21)})

                done = self.run_round(repo, f"out-{number}").done

                self.assertEqual(done.returncode, 2)
                self.assertIn(f"land.py: {message}", done.stderr)

    def test_quotes_comments_and_empty_values_are_read_as_yaml_reads_them(self):
        text = "# top\n\nmodels:\n  review:\n    full: 'model # one'   # a comment\n    delta: \"model-two\"\npost:\n  badgeUrl:\nforge:\n"
        repo = self.repo(**{"docs/agents/quality-gate.yml": text})

        call, _ = self.call(repo)

        self.assertEqual(call["model"], "model # one")


if __name__ == "__main__":
    unittest.main()
