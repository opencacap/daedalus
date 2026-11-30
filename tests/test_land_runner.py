"""Verify the daedalus-land runner that calls `claude -p`: its command line, and how it reads each result.

A fake `claude` executable stands in for the CLI. It records its arguments and prints a recorded
stream-json output, so these tests need no model and no network.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from land_fixtures import DRIVER, GIT_ENV, Repo, Round, core_report, finding, numbered

FAKE_CLAUDE = """\
#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

calls = Path(os.environ["FAKE_CLAUDE_DIR"])
number = len(list(calls.glob("argv-*.json"))) + 1
(calls / f"argv-{number}.json").write_text(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd()}))
reply = json.loads((calls / "replies.json").read_text())[number - 1]
sys.stdout.write(reply["stdout"])
sys.exit(reply.get("status", 0))
"""
INIT = {"type": "system", "subtype": "init", "plugins": [{"name": "daedalus-core"}]}
STOPPED = {"version": 1, "status": "stopped",
           "reason": "Review stopped: the code-review workflow cannot run here. Rerun without --workflow."}


def stream(*events):
    return "".join(json.dumps(event) + "\n" for event in events)


def success(reply, cost=1.5, **fields):
    text = reply if isinstance(reply, str) else json.dumps(reply)
    return {"type": "result", "subtype": "success", "is_error": False, "result": text, "total_cost_usd": cost,
            "terminal_reason": "completed", "api_error_status": None, "permission_denials": [], **fields}


def failure(subtype="error_during_execution", cost=0.2, **fields):
    return {"type": "result", "subtype": subtype, "is_error": True, "total_cost_usd": cost, "errors": [],
            "permission_denials": [], **fields}


def agent_started():
    return {"type": "system", "subtype": "task_progress",
            "workflow_progress": [{"type": "workflow_agent", "agentId": "a1", "state": "running"}]}


@unittest.skipUnless(os.name == "posix", "the fake claude executable needs POSIX exec bits")
class ClaudeRunnerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.repo = Repo(self.tmp / "repo", {"src/app.py": numbered(20)})
        self.repo.commit(**{"src/app.py": numbered(21)})
        self.calls = self.tmp / "calls"
        self.calls.mkdir()
        self.claude = self.tmp / "claude"
        self.claude.write_text(FAKE_CLAUDE, encoding="utf-8")
        self.claude.chmod(0o755)
        self.core = self.tmp / "daedalus-core"
        (self.core / ".claude-plugin").mkdir(parents=True)
        (self.core / ".claude-plugin/plugin.json").write_text('{"name": "daedalus-core", "version": "0.8.0"}')

    def run_round(self, *replies, args=(), name="out"):
        """Run round 1 with the real runner against the fake claude, which gives `replies` in order."""
        (self.calls / "replies.json").write_text(json.dumps(
            [reply if isinstance(reply, dict) else {"stdout": reply} for reply in replies]), encoding="utf-8")
        for old in self.calls.glob("argv-*.json"):
            old.unlink()
        command = [sys.executable, "-B", str(DRIVER), "--target", "main", "--state-file", str(self.tmp / "none.json"),
                   "--dry-run", str(self.tmp / name), "--core-plugin-dir", str(self.core), *args]
        env = {**GIT_ENV, "DAEDALUS_LAND_CLAUDE": str(self.claude), "FAKE_CLAUDE_DIR": str(self.calls)}
        done = subprocess.run(command, cwd=self.repo.root, env=env, capture_output=True, text=True)
        return Round(done, self.tmp / name)

    def argv(self, number=1):
        return json.loads((self.calls / f"argv-{number}.json").read_text())

    def reasons(self, *replies, **options):
        result = self.run_round(*replies, **options)
        self.assertEqual(result.done.returncode, 0, result.done.stderr)
        return result.gate["reasons"]

    def test_the_review_runs_claude_in_the_checkout_with_both_plugins_and_a_narrow_allowlist(self):
        result = self.run_round(stream(INIT, success(core_report(finding(line="21")))))

        self.assertEqual(result.done.returncode, 0, result.done.stderr)
        call = self.argv()
        argv = call["argv"]
        self.assertEqual(call["cwd"], str(self.repo.root))
        self.assertEqual(argv[:2], ["-p", "/daedalus-core:code-review main --json --spec none --workflow"])
        plugin_dirs = [argv[i + 1] for i, arg in enumerate(argv) if arg == "--plugin-dir"]
        self.assertEqual(plugin_dirs, [str(self.core), str(DRIVER.parents[1])])
        for flag, value in (("--model", "claude-opus-5-5"), ("--permission-mode", "dontAsk"),
                            ("--max-budget-usd", "20.00"), ("--output-format", "stream-json")):
            self.assertEqual(argv[argv.index(flag) + 1], value)
        allowed = argv[argv.index("--allowedTools") + 1:]
        allowed = allowed[:next((i for i, arg in enumerate(allowed) if arg.startswith("--")), len(allowed))]
        self.assertEqual(allowed, ["Bash(git diff *)", "Bash(git log *)", "Bash(git show *)", "Workflow"])
        self.assertNotIn("--bare", argv)
        self.assertNotIn("--fallback-model", argv)
        self.assertEqual(result.state["rounds"][0]["cost"], 1.5)
        self.assertEqual(result.gate["state"], "blocked")

    def test_the_skill_path_does_not_allow_the_workflow_tool(self):
        self.run_round(stream(INIT, success(core_report())), args=["--path", "skill"])

        argv = self.argv()["argv"]
        self.assertEqual(argv[1], "/daedalus-core:code-review main --json --spec none")
        self.assertNotIn("Workflow", argv)

    def test_a_delta_round_lets_the_session_read_the_patch_directory(self):
        self.run_round(stream(INIT, success(core_report())), name="r1")
        self.repo.commit(**{"src/app.py": numbered(22)})

        self.run_round(stream(INIT, success(core_report())), name="r2",
                       args=["--state-file", str(self.tmp / "r1/state.json")])

        argv = self.argv()["argv"]
        self.assertIn(f"--diff {self.tmp / 'r2/delta.patch'}", argv[1])
        self.assertEqual(argv[argv.index("--add-dir") + 1], str(self.tmp / "r2"))

    def test_the_report_is_read_from_a_reply_with_text_or_a_code_fence_around_it(self):
        report = json.dumps(core_report(finding(line="21", claim="A brace } inside a string.")))
        for name, reply in {"text": f"Here is the report.\n{report}\nDone.", "fence": f"```json\n{report}\n```"}.items():
            with self.subTest(reply=name):
                result = self.run_round(stream(INIT, success(reply)), name=name)

                self.assertEqual(result.state["findings"][0]["claim"], "A brace } inside a string.")

    def test_the_last_result_event_counts(self):
        result = self.run_round(stream(INIT, success("working on it", cost=0.5), success(core_report(), cost=2.0)))

        self.assertEqual((result.gate["state"], result.state["rounds"][0]["cost"]), ("pass", 2.0))

    def test_each_result_shape_becomes_its_error_kind(self):
        limit = {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": 1796139900}}
        allowed = {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "overageStatus": "rejected"}}
        overloaded = stream(INIT, success("API Error: Repeated 529 Overloaded errors", is_error=True, api_error_status=529))
        shapes = {
            "budget exceeded ($20.40 of $20.00)": [{
                "stdout": stream(INIT, failure("error_max_budget_usd", 20.4, terminal_reason="budget_exhausted",
                                               errors=["Reached maximum budget ($20)"])),
                "status": 1,
            }],
            "usage limit, resets at 2026-12-01T15:45:00Z": [stream(INIT, limit, success("limit", is_error=True))],
            "usage limit, resets at 3:45pm": [
                stream(INIT, success("You've hit your session limit · resets 3:45pm", is_error=True, api_error_status=429))
            ],
            "model overloaded after 3 attempts": [overloaded] * 3,
            "review failed: Reached maximum number of turns": [
                {"stdout": stream(INIT, failure("error_max_turns", errors=["Reached maximum number of turns"])), "status": 1}
            ],
            "review failed: claude printed no result (exit status 1)": [{"stdout": "Error: unknown option\n", "status": 1}],
            "review failed: the reply is not a code review report": [stream(INIT, allowed, success("I could not do it."))],
            "review failed: plugin daedalus-core did not load: dependency missing": [stream(
                {**INIT, "plugin_errors": [{"plugin": "daedalus-core", "type": "dependency", "message": "dependency missing"}]},
                success(core_report()),
            )],
        }
        for reason, replies in shapes.items():
            with self.subTest(reason=reason):
                self.assertEqual(self.reasons(*replies, name=str(len(reason))), [reason])

    def test_a_workflow_refused_before_any_agent_started_falls_back_to_the_skill_path(self):
        refusals = {
            "the Workflow tool was denied": success(
                STOPPED, cost=0.1, permission_denials=[{"tool_name": "Workflow", "tool_use_id": "t1", "tool_input": {}}]
            ),
            "the code-review workflow cannot run here": success(STOPPED, cost=0.1),
        }
        for detail, refused in refusals.items():
            with self.subTest(detail=detail):
                result = self.run_round(stream(INIT, refused), stream(INIT, success(core_report(), cost=1.0)), name=detail[:12])

                self.assertEqual([call["path"] for call in result.report["calls"]], ["workflow", "skill"])
                self.assertNotIn("Workflow", self.argv(2)["argv"])
                self.assertEqual(self.argv(2)["argv"][self.argv(2)["argv"].index("--max-budget-usd") + 1], "19.90")
                self.assertEqual(result.gate["state"], "pass")
                self.assertIn(detail, result.report["notes"][0])

    def test_a_workflow_that_stops_after_an_agent_started_never_falls_back(self):
        result = self.run_round(stream(INIT, agent_started(), success(STOPPED)))

        self.assertEqual(len(result.report["calls"]), 1)
        self.assertEqual(result.gate["reasons"], [STOPPED["reason"]])

    def test_denied_tool_calls_are_recorded_in_the_round_report(self):
        denied = [{"tool_name": "Bash", "tool_use_id": "t1", "tool_input": {"command": "git status --porcelain"}}]

        result = self.run_round(stream(INIT, success(core_report(), permission_denials=denied)))

        self.assertEqual(result.report["calls"][0]["denials"], ["Bash(git status --porcelain)"])

    def test_a_core_plugin_without_the_json_option_stops_the_round(self):
        (self.core / ".claude-plugin/plugin.json").write_text('{"name": "daedalus-core", "version": "0.7.0"}')

        done = self.run_round(stream(INIT, success(core_report()))).done

        self.assertEqual(done.returncode, 2)
        self.assertIn("daedalus-core 0.7.0 is too old: daedalus-land needs 0.8.0 or later", done.stderr)


if __name__ == "__main__":
    unittest.main()
