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
import json, os, sys, time
from pathlib import Path

calls = Path(os.environ["FAKE_CLAUDE_DIR"])
number = len(list(calls.glob("argv-*.json"))) + 1
argv = sys.argv[1:]
# The plugin directories exist only while the driver runs, so what they hold is recorded now.
plugins = [
    {"dir": argv[i + 1], "manifest": json.loads(Path(argv[i + 1], ".claude-plugin/plugin.json").read_text()),
     "skills": sorted(str(p.relative_to(argv[i + 1])) for p in Path(argv[i + 1]).glob("skills/*/SKILL.md"))}
    for i, arg in enumerate(argv) if arg == "--plugin-dir"
]
settings = json.loads(Path(argv[argv.index("--settings") + 1]).read_text()) if "--settings" in argv else None
git_env = {name: value for name, value in os.environ.items() if name.startswith("GIT_")}
(calls / f"argv-{number}.json").write_text(json.dumps(
    {"argv": argv, "cwd": os.getcwd(), "plugins": plugins, "settings": settings, "git_env": git_env}))
reply = json.loads((calls / "replies.json").read_text())[number - 1]
time.sleep(reply.get("sleep", 0))
# A real review cites files of the core plugin by the path it was loaded from.
sys.stdout.write(reply["stdout"].replace("{CORE}", plugins[0]["dir"] if plugins else ""))
sys.stderr.write(reply.get("stderr", ""))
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
        (self.core / ".claude-plugin/plugin.json").write_text(
            '{"name": "daedalus-core", "version": "0.8.0", "dependencies": ["a-plugin-that-is-not-installed"]}')
        (self.core / "skills/code-review").mkdir(parents=True)
        (self.core / "skills/code-review/SKILL.md").write_text("# Code review\n")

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

    def values(self, argv, flag):
        """The values that follow `flag`, up to the next flag."""
        rest = argv[argv.index(flag) + 1:]
        return rest[:next((i for i, arg in enumerate(rest) if arg.startswith("--")), len(rest))]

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
        self.assertEqual(argv[:2], ["-p", "/daedalus-core:code-review main --json --no-checks --workflow"])
        core, land = call["plugins"]
        self.assertEqual((core["manifest"]["name"], core["skills"]), ("daedalus-core", ["skills/code-review/SKILL.md"]))
        self.assertEqual((land["manifest"]["name"], land["skills"]), ("daedalus-land", ["skills/review/SKILL.md"]))
        for flag, value in (("--model", "claude-opus-5-5"), ("--permission-mode", "dontAsk"),
                            ("--max-budget-usd", "20.00"), ("--output-format", "stream-json")):
            self.assertEqual(argv[argv.index(flag) + 1], value)
        self.assertEqual(self.values(argv, "--allowedTools"), [
            "Bash(git diff *)", "Bash(git log *)", "Bash(git show *)", "Bash(git rev-parse *)", "Workflow",
        ])
        # The session may read the review's reference files, the delta patch, and the spec snapshot, which sit
        # outside the checkout.
        out, spec_dir, core_dir = self.values(argv, "--add-dir")
        self.assertEqual((out, core_dir), (str(self.tmp / "out"), core["dir"]))
        self.assertTrue(Path(spec_dir).name.startswith("daedalus-land-spec-"), spec_dir)
        self.assertNotIn("--bare", argv)
        self.assertNotIn("--fallback-model", argv)
        self.assertEqual(result.state["rounds"][0]["cost"], 1.5)
        self.assertEqual(result.gate["state"], "blocked")

    def test_the_checkout_under_review_cannot_configure_the_session(self):
        self.run_round(stream(INIT, success(core_report())))

        argv = self.argv()["argv"]
        # Project and local settings, their hooks, and .mcp.json all come from the PR head: none is loaded.
        self.assertEqual(self.values(argv, "--setting-sources"), ["user"])
        self.assertIn("--strict-mcp-config", argv)
        self.assertNotIn("--mcp-config", argv)

    def test_every_shell_command_of_the_review_runs_in_the_os_sandbox_or_not_at_all(self):
        self.run_round(stream(INIT, success(core_report())))

        call = self.argv()
        sandbox = call["settings"]["sandbox"]
        self.assertEqual({key: sandbox[key] for key in ("enabled", "failIfUnavailable", "allowUnsandboxedCommands",
                                                        "autoAllowBashIfSandboxed")},
                         {"enabled": True, "failIfUnavailable": True, "allowUnsandboxedCommands": False,
                          "autoAllowBashIfSandboxed": False})
        # Nothing under the home directory is readable but the checkout, its git directory, the dry-run
        # directory, the spec snapshot, and the plugin copies. No host is reachable.
        self.assertEqual(sandbox["filesystem"]["denyRead"], [str(Path.home())])
        readable = sandbox["filesystem"]["allowRead"]
        self.assertEqual(readable[:3] + readable[4:],
                         [str(self.repo.root), str(self.repo.root / ".git"), str(self.tmp / "out"),
                          str(Path(call["plugins"][0]["dir"]).parent)])
        self.assertTrue(Path(readable[3]).name.startswith("daedalus-land-spec-"), readable[3])
        self.assertEqual(sandbox["network"], {"allowedDomains": [], "strictAllowlist": True})

    def test_git_in_the_session_reads_no_user_or_system_config_and_has_no_external_diff(self):
        (self.calls / "replies.json").write_text(json.dumps([{"stdout": stream(INIT, success(core_report()))}]))
        command = [sys.executable, "-B", str(DRIVER), "--target", "main", "--state-file", str(self.tmp / "none.json"),
                   "--dry-run", str(self.tmp / "out"), "--core-plugin-dir", str(self.core)]
        env = {**GIT_ENV, "DAEDALUS_LAND_CLAUDE": str(self.claude), "FAKE_CLAUDE_DIR": str(self.calls),
               "GIT_EXTERNAL_DIFF": "a-program", "GIT_CONFIG_GLOBAL": str(self.tmp / "gitconfig"),
               "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "diff.external", "GIT_CONFIG_VALUE_0": "a-program"}
        (self.tmp / "gitconfig").write_text("")

        done = subprocess.run(command, cwd=self.repo.root, env=env, capture_output=True, text=True)

        self.assertEqual(done.returncode, 0, done.stderr)
        git_env = self.argv()["git_env"]
        self.assertEqual({name: value for name, value in git_env.items() if name.startswith("GIT_CONFIG") or "DIFF" in name}, {
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_COUNT": "2",
            "GIT_CONFIG_KEY_0": "core.attributesFile", "GIT_CONFIG_VALUE_0": os.devnull,
            "GIT_CONFIG_KEY_1": "core.excludesFile", "GIT_CONFIG_VALUE_1": os.devnull,
        })

    def test_git_options_that_write_files_read_outside_the_repo_or_run_programs_are_denied(self):
        self.run_round(stream(INIT, success(core_report())))

        denied = self.values(self.argv()["argv"], "--disallowedTools")
        # An option before the subcommand (`git -c diff.external=<program> diff`) and `git config` can make
        # git run a program, whatever else is allowed.
        self.assertEqual(denied, ["Bash(git -*)", "Bash(git config *)"] + [
            f"Bash(git {command} *{option}*)"
            for command in ("diff", "log", "show")
            # --output, --no-index, --ext-diff, --textconv, and the abbreviations git accepts for them
            for option in ("--ou", "--no-inde", "--ext", "--textc")
        ])

    def test_the_plugins_load_where_their_dependencies_are_not_installed(self):
        self.run_round(stream(INIT, success(core_report())))

        for plugin in self.argv()["plugins"]:
            self.assertNotIn("dependencies", plugin["manifest"])
            self.assertNotIn(plugin["dir"], (str(self.core), str(DRIVER.parents[1])))
            self.assertFalse(Path(plugin["dir"]).exists(), "the copies are removed when the round ends")

    def stacked(self, stack):
        """Make the round's repo one whose base config names `stack`."""
        config = f"review:\n  stack: {stack}\n"
        self.repo = Repo(self.tmp / "stacked", {"src/app.py": numbered(20), "docs/agents/quality-gate.yml": config})
        self.repo.commit(**{"src/app.py": numbered(21)})

    def test_the_stack_plugins_the_config_names_load_into_the_review(self):
        self.stacked("daedalus-python, daedalus-fastapi")

        result = self.run_round(stream(INIT, success(core_report())))

        self.assertEqual(result.done.returncode, 0, result.done.stderr)
        loaded = [plugin["manifest"]["name"] for plugin in self.argv()["plugins"]]
        self.assertEqual(loaded, ["daedalus-core", "daedalus-land", "daedalus-python", "daedalus-fastapi"])

    def test_a_stack_plugin_that_is_not_installed_stops_the_round(self):
        self.stacked("daedalus-cobol")

        done = self.run_round(stream(INIT, success(core_report()))).done

        self.assertEqual(done.returncode, 2)
        self.assertIn("stack plugin daedalus-cobol not found next to daedalus-land", done.stderr)

    def test_a_judge_or_classifier_step_runs_with_no_tool_outside_the_checkout(self):
        sys.path.insert(0, str(DRIVER.parent))
        self.addCleanup(sys.path.remove, str(DRIVER.parent))
        from daedalus_land.runner import claude_runner

        reply = stream(INIT, success("done", cost=0.01, structured_output={"N1": "new"}))
        (self.calls / "replies.json").write_text(json.dumps([{"stdout": reply}]), encoding="utf-8")
        os.environ["FAKE_CLAUDE_DIR"] = str(self.calls)
        self.addCleanup(os.environ.pop, "FAKE_CLAUDE_DIR")
        run = claude_runner(self.repo.root, [self.core], [], str(self.claude))

        result = run("judge", "claude-haiku-5-5", 2.0, {"type": "object"}, "Match these findings.")

        call = self.argv()
        argv = call["argv"]
        self.assertEqual((result["json"], result["cost"], result["error"]), ({"N1": "new"}, 0.01, None))
        self.assertNotEqual(Path(call["cwd"]).resolve(), self.repo.root)
        self.assertEqual(self.values(argv, "--tools"), [""])
        self.assertEqual(self.values(argv, "--json-schema"), ['{"type": "object"}'])
        self.assertEqual(self.values(argv, "--setting-sources"), ["user"])
        self.assertIn("--strict-mcp-config", argv)
        for flag in ("--plugin-dir", "--add-dir", "--allowedTools"):
            self.assertNotIn(flag, argv)

    def test_the_review_session_has_only_the_tools_a_code_review_uses(self):
        # Seen on a real run: with every built-in tool at hand, the model scheduled a wakeup while it
        # waited for the Workflow, which kept `claude -p` open after the report.
        self.run_round(stream(INIT, success(core_report())))

        self.assertEqual(self.values(self.argv()["argv"], "--tools"), ["Bash,Read,Glob,Grep,Agent,Skill,Workflow"])

    def test_the_skill_path_does_not_have_the_workflow_tool(self):
        self.run_round(stream(INIT, success(core_report())), args=["--path", "skill"])

        argv = self.argv()["argv"]
        self.assertEqual(argv[1], "/daedalus-core:code-review main --json --no-checks")
        self.assertEqual(self.values(argv, "--tools"), ["Bash,Read,Glob,Grep,Agent,Skill"])
        self.assertNotIn("Workflow", self.values(argv, "--allowedTools"))

    def test_a_delta_round_lets_the_session_read_the_patch_directory(self):
        self.run_round(stream(INIT, success(core_report())), name="r1")
        self.repo.commit(**{"src/app.py": numbered(22)})

        self.run_round(stream(INIT, success(core_report())), name="r2",
                       args=["--state-file", str(self.tmp / "r1/state.json")])

        argv = self.argv()["argv"]
        self.assertIn(f"--diff {self.tmp / 'r2/delta.patch'}", argv[1])
        self.assertEqual(self.values(argv, "--add-dir")[0], str(self.tmp / "r2"))

    def test_the_report_is_read_from_a_reply_with_text_or_a_code_fence_around_it(self):
        report = json.dumps(core_report(finding(line="21", claim="A brace } inside a string.")))
        for name, reply in {"text": f"Here is the report.\n{report}\nDone.", "fence": f"```json\n{report}\n```"}.items():
            with self.subTest(reply=name):
                result = self.run_round(stream(INIT, success(reply)), name=name)

                self.assertEqual(result.state["findings"][0]["claim"], "A brace } inside a string.")

    def test_a_rule_cited_from_the_core_plugin_does_not_carry_the_path_of_its_temporary_copy(self):
        rule = '{CORE}/rules/testing.md — "Write the test first"'

        result = self.run_round(stream(INIT, success(core_report(finding(line="21", rule=rule)))))

        self.assertEqual(result.state["findings"][0]["rule"], 'daedalus-core/rules/testing.md — "Write the test first"')
        self.assertIn("**Rule:** daedalus-core/rules/testing.md", result.payload["block"]["comments"][0]["body"])

    def test_a_workflow_stopped_by_the_budget_cap_is_a_budget_failure(self):
        # Seen on Claude Code 2.1.326: the cap stops the Workflow's agents, the run ends with the turn that
        # was waiting for them as a `success` result, and only stderr says why.
        waiting = stream(INIT, success("The workflow is running in the background.", cost=0.62))
        stderr = "Budget limit reached ($0.62 of $0.6); stopping background agents.\n"

        reasons = self.reasons({"stdout": waiting, "stderr": stderr}, args=["--budget", "0.6"])
        under = self.reasons({"stdout": waiting, "stderr": stderr}, args=["--budget", "0.7"], name="under")

        self.assertEqual(reasons, ["budget exceeded ($0.62 of $0.60)"])
        self.assertEqual(under, ["budget exceeded ($0.62 of $0.70)"])

    def test_a_model_step_that_passes_the_step_timeout_makes_the_round_incomplete(self):
        slow = {"stdout": stream(INIT, success(core_report())), "sleep": 30}

        reasons = self.reasons(slow, args=("--step-timeout", "1"))

        self.assertEqual(reasons, ["review failed: claude timed out after 1 seconds"])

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
            # Where the sandbox cannot run, Claude Code refuses to start, and stderr says why.
            "review failed: claude printed no result (exit status 1): Error: the sandbox is not available": [
                {"stdout": "", "stderr": "Starting.\nError: the sandbox is not available\n\n", "status": 1}
            ],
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
        denied = [{"tool_name": "Bash", "tool_use_id": "t1", "tool_input": {"command": "git status --porcelain"}},
                  {"tool_name": "Read", "tool_use_id": "t2", "tool_input": {"file_path": "/etc/hosts"}},
                  {"tool_name": "Agent", "tool_use_id": "t3", "tool_input": {"prompt": "long"}}]

        # A Workflow's turn ends before its agents do, so the denials can sit in an earlier result.
        result = self.run_round(stream(INIT, success("waiting", permission_denials=denied), success(core_report())))

        self.assertEqual(result.report["calls"][0]["denials"],
                         ["Bash(git status --porcelain)", "Read(/etc/hosts)", "Agent"])

    def test_the_newest_installed_core_plugin_is_found_in_the_plugin_cache(self):
        sys.path.insert(0, str(DRIVER.parent))
        self.addCleanup(sys.path.remove, str(DRIVER.parent))
        from daedalus_land.runner import core_plugin_dir

        cache = self.tmp / "cache/daedalus"
        for version in ("0.8.0", "0.10.0", "0.9.1"):
            manifest = cache / "daedalus-core" / version / ".claude-plugin/plugin.json"
            manifest.parent.mkdir(parents=True)
            manifest.write_text(json.dumps({"name": "daedalus-core", "version": version}))
        (cache / "daedalus-land/0.1.0").mkdir(parents=True)

        self.assertEqual(core_plugin_dir(None, cache / "daedalus-land/0.1.0"), cache / "daedalus-core/0.10.0")

    def test_a_core_plugin_without_the_json_option_stops_the_round(self):
        (self.core / ".claude-plugin/plugin.json").write_text('{"name": "daedalus-core", "version": "0.7.0"}')

        done = self.run_round(stream(INIT, success(core_report()))).done

        self.assertEqual(done.returncode, 2)
        self.assertIn("daedalus-core 0.7.0 is too old: daedalus-land needs 0.8.0 or later", done.stderr)


if __name__ == "__main__":
    unittest.main()
