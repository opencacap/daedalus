"""Verify the spec of a full round: the PR's description and snapshots of the spec repositories the config names."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from land_fixtures import DRIVER, Repo, core_report, numbered, recorded, run_round

import sys

if str(DRIVER.parent) not in sys.path:
    sys.path.insert(0, str(DRIVER.parent))
from daedalus_land import rounds, runner, state as states  # noqa: E402

POINTER = "## Agent skills\n\n### Quality gate\n\nSee `docs/agents/quality-gate.yml`.\n"
PR = {"title": "Show the screen's total", "body": "Implements SS0101 No.3: the total row."}


def spec_config(**repos):
    """The config text of `spec.repos`, one repository per keyword: name=(url, ref, subdir, refFrom)."""
    lines = ["spec:", "  repos:"]
    for name, (url, ref, subdir, ref_from) in repos.items():
        lines += [f"    {name}:", f"      url: {url}", f"      ref: '{ref}'"]
        if subdir:
            lines.append(f"      subdir: {subdir}")
        if ref_from:
            lines += ["      refFrom:", f"        file: {ref_from[0]}", f"        pattern: '{ref_from[1]}'"]
    return "\n".join(lines) + "\n"


class SpecCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        # A spec repository, reached through an https URL that git rewrites to the local path.
        self.docs = Repo(self.tmp / "docs", {"docs/screen.md": "The total row sums every line.\n", "other/skip.md": "x\n"})
        self.docs.git("switch", "-q", "main")
        self.env = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": f"url.{self.docs.root.as_uri()}.insteadOf",
                    "GIT_CONFIG_VALUE_0": "https://spec.test/docs"}

    def code_repo(self, config, **head_files):
        repo = Repo(self.tmp / "repo", {"src/app.py": numbered(20), "AGENTS.md": POINTER,
                                        "docs/agents/quality-gate.yml": config})
        repo.commit(**{"src/app.py": numbered(21), **head_files})
        return repo

    def round(self, repo, **options):
        """Run one full round in process, and return its result, the prompt, and the spec the review got."""
        seen = {}

        def replay(step, model, budget, schema, prompt, workflow=False):
            seen["prompt"] = prompt
            spec = Path(options["specDir"]) / "SPEC.md"
            seen["spec"] = spec.read_text(encoding="utf-8") if spec.exists() else None
            seen["files"] = sorted(str(p.relative_to(options["specDir"])) for p in Path(options["specDir"]).rglob("*")
                                   if p.is_file())
            return runner.result(core_report())

        options.setdefault("specDir", str(self.tmp / "spec"))
        Path(options["specDir"]).mkdir(exist_ok=True)
        with mock.patch.dict(os.environ, self.env):
            result = rounds.run_round(str(repo.root), "main", states.new_state(), options, replay, str(self.tmp / "out"))
        return result, seen


class SpecSnapshotTest(SpecCase):
    def test_a_full_round_reviews_against_the_pr_description_and_a_snapshot_of_each_spec_repo(self):
        repo = self.code_repo(spec_config(docs=("https://spec.test/docs", "main", "docs", None)))
        sha = self.docs.git("rev-parse", "HEAD")

        result, seen = self.round(repo, pr=PR)

        self.assertIn(f"--spec {self.tmp / 'spec' / 'SPEC.md'}", seen["prompt"])
        self.assertIn(PR["title"], seen["spec"])
        self.assertIn(PR["body"], seen["spec"])
        self.assertIn(f"https://spec.test/docs at `main` ({sha[:12]})", seen["spec"])
        self.assertIn("docs/docs/screen.md", seen["files"])
        self.assertNotIn("docs/other/skip.md", seen["files"], "only the configured subdirectory is copied")
        self.assertIn(f"spec: the PR description, docs at main ({sha[:7]})", result["report"]["notes"])
        self.assertIn(f"Round 1 reviewed the whole PR at `{result['state']['rounds'][-1]['head'][:7]}` against the PR "
                      f"description, docs at main ({sha[:7]}).", result["comment"])

    def test_ref_from_takes_the_ref_from_a_file_of_the_pr_head(self):
        tagged = self.docs.commit(**{"docs/screen.md": "Version 72 of the screen.\n"})
        self.docs.git("tag", "v1.0.0-DEV.72")
        self.docs.commit(**{"docs/screen.md": "A later version.\n"})
        config = spec_config(docs=("https://spec.test/docs", "v{1}-DEV.{2}", "docs",
                                   ("pyproject.toml", r"pkg==([0-9.]+)\.dev([0-9]+)")))
        repo = self.code_repo(config, **{"pyproject.toml": 'dependencies = ["pkg==1.0.0.dev72"]\n'})

        _, seen = self.round(repo, pr=PR)

        self.assertIn(f"at `v1.0.0-DEV.72` ({tagged[:12]})", seen["spec"])
        text = (self.tmp / "spec" / "docs" / "docs" / "screen.md").read_text(encoding="utf-8")
        self.assertEqual(text, "Version 72 of the screen.\n")

    def test_a_spec_repo_that_cannot_be_read_makes_the_round_incomplete_and_runs_no_review(self):
        repo = self.code_repo(spec_config(docs=("https://spec.test/missing", "main", None, None)))

        result, seen = self.round(repo, pr=PR)

        self.assertEqual(result["gate"]["state"], "incomplete")
        self.assertTrue(any(r.startswith("spec repo `docs` could not be read") for r in result["gate"]["reasons"]))
        self.assertEqual(seen, {}, "no review runs without its spec")

    def test_a_ref_from_pattern_that_matches_nothing_makes_the_round_incomplete(self):
        config = spec_config(docs=("https://spec.test/docs", "v{1}", None, ("pyproject.toml", r"pkg==([0-9.]+)")))
        repo = self.code_repo(config, **{"pyproject.toml": "nothing pinned\n"})

        result, _ = self.round(repo, pr=PR)

        self.assertTrue(any("matches nothing in pyproject.toml" in r for r in result["gate"]["reasons"]))

    def test_without_spec_repos_the_pr_description_alone_is_the_spec(self):
        repo = self.code_repo("path: workflow\n")

        _, seen = self.round(repo, pr=PR)

        self.assertIn("--spec ", seen["prompt"])
        self.assertIn(PR["body"], seen["spec"])
        self.assertEqual(seen["files"], ["SPEC.md"])

    def test_with_nothing_to_say_the_review_looks_for_the_spec_itself(self):
        repo = self.code_repo("path: workflow\n")

        _, seen = self.round(repo, pr={"title": "", "body": ""})

        self.assertNotIn("--spec", seen["prompt"])

    def test_a_spec_on_the_command_line_wins_and_nothing_is_fetched(self):
        repo = self.code_repo(spec_config(docs=("https://spec.test/missing", "main", None, None)))

        result, seen = self.round(repo, pr=PR, spec="docs/spec.md")

        self.assertIn("--spec docs/spec.md", seen["prompt"])
        self.assertEqual(result["gate"]["reasons"], [])


class SpecConfigTest(unittest.TestCase):
    def test_a_spec_repo_entry_is_checked(self):
        rejected = {
            "spec:\n  repos:\n    docs:\n      url: http://spec.test/docs\n      ref: main\n":
                "`spec.repos.docs.url` must be an https URL",
            "spec:\n  repos:\n    docs:\n      url: https://spec.test/docs\n":
                "`spec.repos.docs.ref` must be a string",
            "spec:\n  repos:\n    docs:\n      url: https://spec.test/docs\n      ref: main\n      branch: x\n":
                "unknown key `spec.repos.docs.branch`",
            "spec:\n  repos:\n    docs:\n      url: https://spec.test/docs\n      ref: main\n      subdir: ../up\n":
                "`spec.repos.docs.subdir` must be a path inside the repository",
            "spec:\n  repos:\n    docs:\n      url: https://spec.test/docs\n      ref: '-main'\n":
                "`spec.repos.docs.ref` must be a branch or tag name",
            "spec:\n  repos:\n    docs:\n      url: https://spec.test/docs\n      ref: v{1}\n":
                "`spec.repos.docs.ref` has a {1} and no `refFrom`",
            "spec:\n  repos:\n    docs: main\n": "`spec.repos.docs` must be a mapping",
        }
        for number, (text, message) in enumerate(rejected.items()):
            with self.subTest(config=text), tempfile.TemporaryDirectory() as tmp:
                repo = Repo(Path(tmp) / "repo", {"src/app.py": numbered(20), "docs/agents/quality-gate.yml": text})
                repo.commit(**{"src/app.py": numbered(21)})

                done = run_round(repo, Path(tmp) / "out", replay=[recorded(core_report())]).done

                self.assertEqual(done.returncode, 2)
                self.assertIn(f"land.py: docs/agents/quality-gate.yml: {message}", done.stderr)


if __name__ == "__main__":
    unittest.main()
