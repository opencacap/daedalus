"""Run the code-review Workflow script under node with stubbed agents and read its report."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "plugins/daedalus-core/workflows/code-review-workflow.js"

# The Workflow host runs the script as an async function body with these globals.
# An agent's result is looked up by its label, then by its kind (the label's prefix).
HARNESS = """
const fs = require('fs')
const source = fs.readFileSync(process.argv[1], 'utf8').replace('export const meta', 'const meta')
const { args, agents } = JSON.parse(fs.readFileSync(0, 'utf8'))
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor
const agent = async (prompt, { label }) => (label in agents ? agents[label] : agents[label.split(':')[0]])
const parallel = (tasks) => Promise.all(tasks.map((task) => task()))
new AsyncFunction('args', 'phase', 'parallel', 'agent', source)(args, () => {}, parallel, agent).then((report) =>
  process.stdout.write(report),
)
"""

NOT_BLOCKING = "**Verdict: NOT BLOCKING** — no confirmed C or H finding introduced by this diff."
ARGS = {
    "refs": "/plugin/skills/code-review/references",
    "rules": "/plugin/rules",
    "checklist": "/plugin/skills/security-review/SKILL.md",
    "base": "main",
    "mergeBase": "0000000",
    "diff": "git diff 0000000 HEAD",
    "read": "working tree",
    "files": 1,
    "lenses": ["correctness-a", "security"],
}
AGENTS = {
    "finder": {"status": "no issues", "findings": []},
    "normalize": {"suppressed": [], "groups": []},
    "verify": {"verdict": "CONFIRMED", "origin": "introduced", "citation": "`src/stats.py:13` shows it."},
}


def finding(severity="M"):
    return {
        "lens": "correctness-a",
        "file": "src/stats.py",
        "line": "13",
        "severity": severity,
        "origin": "introduced",
        "title": "Something is wrong",
        "code": "x",
        "claim": "It is wrong.",
        "failure": "It breaks.",
        "rule": "none",
        "fix": "Fix it.",
    }


def review(agents=None, **args):
    result = subprocess.run(
        ["node", "-e", HARNESS, str(SCRIPT)],
        input=json.dumps({"args": {**ARGS, **args}, "agents": {**AGENTS, **(agents or {})}}),
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode:
        raise AssertionError(result.stderr)
    return result.stdout


def status_lines(report):
    """Return the verdict line and the verification line that follows it."""
    lines = report.split("\n")
    return lines[2], lines[4]


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class VerificationStatusTest(unittest.TestCase):
    def test_finder_without_a_result_makes_a_not_blocking_review_incomplete(self):
        verdict, verification = status_lines(review(agents={"finder:security": None}))
        self.assertEqual(verdict, NOT_BLOCKING)
        self.assertEqual(verification, "**Verification: INCOMPLETE** — security returned no result.")

    def test_review_with_every_result_and_passing_checks_is_complete(self):
        checks = [{"command": "npm test", "status": "PASS"}]
        verdict, verification = status_lines(review(agents={"finder:security": {"status": "findings", "findings": [finding()]}}, checks=checks))
        self.assertEqual(verdict, NOT_BLOCKING)
        self.assertEqual(
            verification,
            "**Verification: COMPLETE** — every required check passed, and every finder and verifier returned a result.",
        )

    def test_failed_check_makes_the_review_incomplete_and_is_named(self):
        checks = [{"command": "npm run lint", "status": "PASS"}, {"command": "npm test", "status": "FAIL", "output": "1 failed"}]
        verdict, verification = status_lines(review(checks=checks))
        self.assertEqual(verdict, NOT_BLOCKING)
        self.assertEqual(verification, "**Verification: INCOMPLETE** — check `npm test` failed.")

    def test_check_that_did_not_run_makes_the_review_incomplete_with_its_reason(self):
        checks = [{"command": "npm test", "status": "NOT RUN", "reason": "the host refused it"}]
        _, verification = status_lines(review(checks=checks))
        self.assertEqual(verification, "**Verification: INCOMPLETE** — check `npm test` not run: the host refused it.")

    def test_verifier_without_a_verdict_makes_the_review_incomplete_and_names_the_finding(self):
        agents = {"finder:correctness-a": {"status": "findings", "findings": [finding()]}, "verify": None}
        verdict, verification = status_lines(review(agents=agents))
        self.assertEqual(verdict, NOT_BLOCKING)
        self.assertEqual(verification, "**Verification: INCOMPLETE** — verifier for `src/stats.py:13` returned no result.")

    def test_incomplete_blocking_review_keeps_its_verdict_and_names_every_reason(self):
        agents = {
            "finder:correctness-a": {"status": "findings", "findings": [finding("H")]},
            "finder:security": {"status": "no result", "reason": "the diff command\nwas refused"},
        }
        verdict, verification = status_lines(review(agents=agents, checks=[{"command": "npm test", "status": "FAIL"}]))
        self.assertEqual(verdict, "**Verdict: BLOCKING** — H1 is confirmed and introduced by this diff.")
        self.assertEqual(
            verification,
            "**Verification: INCOMPLETE** — check `npm test` failed; security returned no result (the diff command was refused).",
        )


if __name__ == "__main__":
    unittest.main()
