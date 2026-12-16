"""The runner interface: every model step of a round goes through one function.

    run(step, model, budget, schema, prompt, workflow=False) -> {"json", "cost", "error", "detail", "denials"}

`step` is `review`, `judge`, or `classify`. `budget` is the round budget that is left, in USD. `schema` is
a JSON schema for the reply, or None when the step's reply is a `daedalus-core:code-review --json` report.
`error` is None, `budget`, `usage-limit`, `overload`, `refused`, or `failed`, and `detail` explains it. `cost`
is always the call's cost in USD.
"""
import datetime
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from .gitio import Stop, git

# The only built-in tools a review session has. Without this, the model has every tool that needs no
# permission, such as ScheduleWakeup, which keeps `claude -p` open and reruns the review later.
SESSION_TOOLS = ("Bash", "Read", "Glob", "Grep", "Agent", "Skill")
# The spec's allowlist, plus `git rev-parse`: Claude Code's built-in read-only set runs core's other scope
# commands (merge-base, status, ls-files, branch --show-current) in every permission mode, but it refuses
# `git rev-parse --verify --quiet "<base>^{commit}"`, with which core resolves the base.
REVIEW_COMMANDS = ("diff", "log", "show")
REVIEW_TOOLS = (*(f"Bash(git {command} *)" for command in REVIEW_COMMANDS), "Bash(git rev-parse *)")
# A deny rule wins over every allow rule, the user's own included. Denied: an option before the subcommand
# (`git -c diff.external=<program> diff` runs a program), `git config`, and the options of the allowed
# commands that write a file (--output), read outside the repository (--no-index), or run a configured
# program (--ext-diff, --textconv), each cut to the shortest abbreviation git accepts.
DENIED_OPTIONS = ("--ou", "--no-inde", "--ext", "--textc")
DENIED_TOOLS = ("Bash(git -*)", "Bash(git config *)") + tuple(
    f"Bash(git {command} *{option}*)" for command in REVIEW_COMMANDS for option in DENIED_OPTIONS
)
# The checkout is the PR head, so nothing in it may configure the session: no project or local settings,
# no hook of theirs, and no MCP server from .mcp.json.
ISOLATION = ("--setting-sources", "user", "--strict-mcp-config")
TIMEOUT_SECONDS = 3600  # provisional: one model step
# Where forge tools keep a credential. The driver reads none of them, and the model session gets none of them.
FORGE_ENV = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN", "GITLAB_TOKEN",
             "GITLAB_ACCESS_TOKEN", "CI_JOB_TOKEN")
WORKFLOW_STOP = "the code-review workflow cannot run here"
BUDGET_STOP = "Budget limit reached"
CORE_VERSION = (0, 8, 0)  # the first daedalus-core with --json, --diff, --recheck, and --no-checks
USAGE_LIMIT = re.compile(r"hit your [\w ]*limit(?: · resets ([^\n]+))?")


def result(reply=None, cost=0.0, error=None, detail=None, denials=()):
    return {"json": reply, "cost": cost, "error": error, "detail": detail, "denials": list(denials)}


def replay_runner(path):
    """Return a fake runner that replays the recorded results in the JSON array at `path`, in order."""
    recorded = json.loads(Path(path).read_text(encoding="utf-8"))

    def run(step, model, budget, schema, prompt, workflow=False):
        if not recorded:
            raise Stop(f"replay file {path} has no recorded result left for this {step} call")
        entry = recorded.pop(0)
        return result(entry.get("json"), entry.get("cost", 0.0), entry.get("error"), entry.get("detail"))

    return run


def json_object(text):
    """Return the first JSON object in `text` that is a mapping, or None. A reply may carry text around it."""
    decoder = json.JSONDecoder()
    for start in (at.start() for at in re.finditer(r"\{", text)):
        try:
            value = decoder.raw_decode(text, start)[0]
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    return None


def reset_time(events, text):
    """Return when a usage limit resets, as the stream or the message gives it, or None."""
    for event in events:
        info = event.get("rate_limit_info") or {}
        if event.get("type") == "rate_limit_event" and info.get("status") == "rejected":
            at = info.get("resetsAt")
            if isinstance(at, (int, float)):
                at = at / 1000 if at > 1e12 else at  # seconds, or milliseconds
                return datetime.datetime.fromtimestamp(at, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    said = USAGE_LIMIT.search(text)
    return said[1].strip() if said and said[1] else None


def read_stream(stdout, status, schema, workflow, stderr=""):
    """Turn the stream-json output of one `claude -p` call into a runner result."""
    events = []
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            events.append(event)
    results = [event for event in events if event.get("type") == "result"]
    if not results:
        said = [line.strip() for line in stderr.splitlines() if line.strip()]
        return result(error="failed", detail=f"claude printed no result (exit status {status})"
                                             + (f": {said[-1]}" if said else ""))
    # A task notification can start another turn after a result, so the last result is the run's result.
    last = results[-1]
    cost = last.get("total_cost_usd") or 0.0
    text = last.get("result") if isinstance(last.get("result"), str) else "; ".join(last.get("errors") or [])
    denied = [item for event in results for item in event.get("permission_denials") or []]
    denials = []
    for item in denied:
        asked = item.get("tool_input") or {}
        asked = asked.get("command") or asked.get("file_path")
        denials.append(f"{item.get('tool_name')}({asked})" if asked else str(item.get("tool_name")))

    def failed(kind, detail=None):
        return result(None, cost, kind, detail, denials)

    for event in events:
        for error in event.get("plugin_errors") or []:
            return failed("failed", f"plugin {error.get('plugin')} did not load: {error.get('message')}")
    # When the cap stops a Workflow's agents, the run ends with a `success` result and only stderr says why.
    if (last.get("subtype") == "error_max_budget_usd" or last.get("terminal_reason") == "budget_exhausted"
            or BUDGET_STOP in stderr):
        return failed("budget", text)
    rejected = any(
        event.get("type") == "rate_limit_event" and (event.get("rate_limit_info") or {}).get("status") == "rejected"
        for event in events
    )
    if rejected or USAGE_LIMIT.search(text):
        return failed("usage-limit", reset_time(events, text))
    if last.get("api_error_status") in (429, 529):
        return failed("overload", text)
    if last.get("is_error") or last.get("subtype") != "success":
        return failed("failed", text or f"claude ended with {last.get('subtype')}")
    reply = last.get("structured_output") if schema else json_object(text)
    if workflow:
        started = any(
            item.get("type") == "workflow_agent" and item.get("agentId")
            for event in events for item in event.get("workflow_progress") or []
        )
        stopped = isinstance(reply, dict) and reply.get("status") == "stopped" and WORKFLOW_STOP in str(reply.get("reason"))
        if not started and any(item.get("tool_name") == "Workflow" for item in denied):
            return failed("refused", "the Workflow tool was denied")
        if not started and stopped:
            return failed("refused", WORKFLOW_STOP)
    if schema and reply is None:
        return failed("failed", "the reply has no structured output")
    return result(reply, cost, None, None, denials)


def without_dependencies(plugin_dir, into):
    """Copy a plugin into `into` without its `dependencies`, and return the copy.

    Claude Code does not load a plugin whose dependencies are not installed, which is the case in a CI
    job. The review needs only the plugin's own files, so it runs from this copy, as core's evals do.
    """
    manifest = json.loads((Path(plugin_dir) / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
    copy = Path(into) / str(manifest.get("name") or Path(plugin_dir).name)
    shutil.copytree(plugin_dir, copy, ignore=shutil.ignore_patterns("evals", "driver", "__pycache__"))
    manifest.pop("dependencies", None)
    (copy / ".claude-plugin/plugin.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return copy


def sandbox_settings(readable):
    """Return the settings of a review session: every shell command runs in Claude Code's OS sandbox, or not at all.

    The sandbox is the boundary; the allow and deny rules are defense in depth. A sandboxed command can write
    only in the checkout and the temporary directory, can read nothing under the home directory but
    `readable`, and reaches no host. Where the sandbox cannot run, Claude Code refuses to start.
    """
    return {"sandbox": {
        "enabled": True,
        "failIfUnavailable": True,
        "allowUnsandboxedCommands": False,
        "autoAllowBashIfSandboxed": False,  # the allowlist still decides which commands run
        "filesystem": {"denyRead": [str(Path.home())], "allowRead": [str(path) for path in readable]},
        "network": {"allowedDomains": [], "strictAllowlist": True},
    }}


def session_env():
    """Return the environment of a `claude` call: no forge credential, and git reads no user or system config.

    `--ext-diff` and `--textconv` then have no program to run, and no global attributes file can name one.
    The checkout's own `.git/config` still applies: keep credentials and programs out of it.
    """
    env = {name: value for name, value in os.environ.items()
           if name != "GIT_EXTERNAL_DIFF" and not name.startswith("GIT_CONFIG_") and name not in FORGE_ENV}
    env.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_COUNT": "2",
                "GIT_CONFIG_KEY_0": "core.attributesFile", "GIT_CONFIG_VALUE_0": os.devnull,
                "GIT_CONFIG_KEY_1": "core.excludesFile", "GIT_CONFIG_VALUE_1": os.devnull})
    return env


def claude_runner(repo, plugin_dirs, add_dirs, claude="claude", timeout=TIMEOUT_SECONDS):
    """Return the runner that calls `claude -p` in `repo`, under the caller's own Claude Code login.

    A call that runs longer than `timeout` seconds is stopped, and its step has failed.

    A review runs in the checkout, loads the plugins in `plugin_dirs`, and may read the directories in
    `add_dirs` and the plugins' own files. A judge or a classifier gets no tool at all and runs in an
    empty directory. `--bare` is never used: it would ignore an OAuth login.
    """

    copies = tempfile.TemporaryDirectory(prefix="daedalus-land-")  # removed when the runner goes away
    plugin_dirs = [without_dependencies(path, copies.name) for path in plugin_dirs]
    git_dir = git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    settings = Path(copies.name) / "settings.json"
    settings.write_text(json.dumps(sandbox_settings([repo, git_dir, *add_dirs, copies.name])), encoding="utf-8")

    def run(step, model, budget, schema, prompt, workflow=False):
        args = [claude, "-p", prompt, "--model", model, "--max-budget-usd", f"{budget:.2f}",
                "--permission-mode", "dontAsk", "--output-format", "stream-json", "--verbose", *ISOLATION]
        if schema:
            args += ["--json-schema", json.dumps(schema)]
        if step == "review":
            for path in plugin_dirs:
                args += ["--plugin-dir", str(path)]
            # The review's reference files are in the core plugin, outside the checkout.
            args += ["--add-dir", *map(str, [*add_dirs, plugin_dirs[0]])]
            args += ["--tools", ",".join(SESSION_TOOLS + (("Workflow",) if workflow else ()))]
            args += ["--allowedTools", *REVIEW_TOOLS, *(["Workflow"] if workflow else [])]
            args += ["--disallowedTools", *DENIED_TOOLS]
            args += ["--settings", str(settings)]
        else:
            args += ["--tools", ""]
        try:
            with tempfile.TemporaryDirectory() as empty:
                done = subprocess.run(args, cwd=repo if step == "review" else empty, env=session_env(),
                                      capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return result(error="failed", detail=f"claude timed out after {timeout} seconds")
        except OSError as error:
            raise Stop(f"cannot run {claude}: {error}")
        # The review cites core's rule files by path. The copy's path changes with every run, so it is cut
        # down to the plugin's name, which lets a later round match the same rule.
        stdout = done.stdout
        for prefix in {str(Path(copies.name).resolve()), copies.name}:
            stdout = stdout.replace(prefix + "/", "")
        return read_stream(stdout, done.returncode, schema, workflow, done.stderr)

    return run


def core_plugin_dir(named, land_dir):
    """Return the daedalus-core plugin directory: the one named, or the one next to this plugin."""
    land_dir = Path(land_dir)
    # In a checkout the plugins are siblings. An installed plugin sits in <marketplace>/<plugin>/<version>.
    found = [Path(named)] if named else [land_dir.parent / "daedalus-core"]
    found += [] if named else sorted(land_dir.parent.parent.glob("daedalus-core/*"), key=version_of, reverse=True)
    for path in found:
        if (path / ".claude-plugin/plugin.json").is_file():
            if version_of(path) < CORE_VERSION:
                raise Stop(f"daedalus-core {'.'.join(map(str, version_of(path)))} is too old: "
                           f"daedalus-land needs {'.'.join(map(str, CORE_VERSION))} or later")
            return path.resolve()
    raise Stop("daedalus-core plugin not found: pass --core-plugin-dir or set DAEDALUS_LAND_CORE_PLUGIN_DIR")


def stack_plugin_dirs(names, land_dir):
    """Return the directory of each stack plugin in `names`: the sibling of this plugin in a checkout, or the
    latest installed version in this plugin's marketplace. A name is never a path, so nothing outside the
    marketplace loads."""
    land_dir, found = Path(land_dir), []
    for name in names:
        candidates = [land_dir.parent / name, *sorted(land_dir.parent.parent.glob(f"{name}/*"), key=version_of, reverse=True)]
        path = next((path for path in candidates if (path / ".claude-plugin/plugin.json").is_file()), None)
        if path is None:
            raise Stop(f"stack plugin {name} not found next to daedalus-land: install it from the same marketplace")
        found.append(path.resolve())
    return found


def version_of(plugin_dir):
    try:
        manifest = json.loads((Path(plugin_dir) / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
        return tuple(int(part) for part in str(manifest.get("version")).split("."))
    except (OSError, ValueError):
        return (0,)
