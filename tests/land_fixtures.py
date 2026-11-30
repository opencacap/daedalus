"""Builders for the daedalus-land driver tests: a synthetic git repo, recorded runner output, and the CLI."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

DRIVER = Path(__file__).resolve().parents[1] / "plugins/daedalus-land/driver/land.py"

# Git must not read the developer's own config (signing, hooks, diff options) in a fixture repo.
GIT_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "Eval",
    "GIT_AUTHOR_EMAIL": "eval@example.com",
    "GIT_COMMITTER_NAME": "Eval",
    "GIT_COMMITTER_EMAIL": "eval@example.com",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
}


def numbered(count, prefix="line"):
    return "".join(f"{prefix} {i}\n" for i in range(1, count + 1))


class Repo:
    """A git repo in `root` with one commit on `main` and a `pr` branch checked out."""

    def __init__(self, root, files=None):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.git("init", "-q", "-b", "main")
        for path, text in (files or {"README.md": "# Fixture\n"}).items():
            self.write(path, text)
        self.commit("Initial commit")
        self.git("switch", "-q", "-c", "pr")

    def git(self, *args):
        done = subprocess.run(["git", *args], cwd=self.root, env=GIT_ENV, capture_output=True, text=True)
        if done.returncode:
            raise AssertionError(f"git {' '.join(args)}: {done.stderr}")
        return done.stdout.strip()

    def write(self, path, text):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def commit(self, message="Change", **files):
        """Write `files` (path=text), commit everything, and return the new HEAD SHA."""
        for path, text in files.items():
            self.write(path, text)
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")


def finding(file="src/app.py", line="2", severity="H", section="introduced", **fields):
    return {
        "section": section,
        "tag": f"{severity}1",
        "lenses": ["correctness-a"],
        "file": file,
        "line": line,
        "severity": severity,
        "origin": "pre-existing" if section == "pre-existing" else "introduced",
        "verdict": "UNCERTAIN" if section == "needs-human" else "CONFIRMED",
        "title": "Something is wrong",
        "code": "return a - b",
        "claim": "The operands are swapped.",
        "failure": "add(1, 2) returns -1.",
        "rule": None,
        "fix": "Return a + b.",
        "citation": f"{file}:{line} shows it.",
        **fields,
    }


def rechecked(finding_id, result="open", file="src/app.py", line="22", code="return a - b", citation=None):
    """One entry of a report's `recheck`: what a fresh verifier says about a known finding."""
    return {"id": finding_id, "result": result, "file": file, "line": line, "code": code,
            "citation": citation or f"{file}:{line} — the code shows it."}


def core_report(*findings, verification=None, skipped=(), recheck=None):
    """A `daedalus-core:code-review --json` report, as the runner returns it."""
    return {
        "version": 1,
        "status": "reviewed",
        "verdict": {"value": "NOT BLOCKING", "reason": "no confirmed C or H finding introduced by this diff."},
        "verification": verification or {"status": "COMPLETE", "reasons": []},
        "findings": list(findings),
        "recheck": recheck,
        "lenses": {"run": ["correctness-a", "correctness-b"], "skipped": list(skipped)},
        "scopeGaps": [],
    }


def recorded(report=None, cost=1.0, error=None, detail=None):
    """One recorded runner result for a `--replay` file."""
    return {"json": report, "cost": cost, "error": error, "detail": detail}


class Round:
    """The outcome of one driver run: the process result and the dry-run directory, read back."""

    def __init__(self, done, out):
        self.done, self.out = done, Path(out)

    def read(self, name):
        return json.loads((self.out / name).read_text(encoding="utf-8"))

    def text(self, name):
        return (self.out / name).read_text(encoding="utf-8")

    @property
    def state(self):
        return self.read("state.json")

    @property
    def gate(self):
        return self.read("gate.json")

    @property
    def payload(self):
        return self.read("payload.json")

    @property
    def report(self):
        return self.read("round.json")


def run_round(repo, out, *args, replay=(), state=None, env=None):
    """Run one round in dry run with the replay runner. `state` is the earlier round's dry-run directory."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    replay_file = out.parent / f"{out.name}.replay.json"
    replay_file.write_text(json.dumps(list(replay)), encoding="utf-8")
    state_file = Path(state) / "state.json" if state else out.parent / "no-state.json"
    command = [sys.executable, "-B", str(DRIVER), "--target", "main", "--state-file", str(state_file)]
    command += ["--dry-run", str(out), "--replay", str(replay_file), *args]
    done = subprocess.run(command, cwd=repo.root, env={**GIT_ENV, **(env or {})}, capture_output=True, text=True)
    return Round(done, out)


def round_in_process(repo, workdir, state, replies, **options):
    """Run one round through the driver's own interface, and return what it returns.

    This is for the inputs a round takes that the command line does not carry: `disputes`, which a caller can
    pass on top of those the reply classifier reads, and `stateLimit`, which a forge adapter supplies.
    """
    if str(DRIVER.parent) not in sys.path:
        sys.path.insert(0, str(DRIVER.parent))
    from daedalus_land import rounds, runner

    replies = list(replies)

    def replay(step, model, budget, schema, prompt, workflow=False):
        entry = replies.pop(0)
        return runner.result(entry.get("json"), entry.get("cost", 0.0), entry.get("error"), entry.get("detail"))

    Path(workdir).mkdir(parents=True, exist_ok=True)
    return rounds.run_round(str(repo.root), "main", state, options, replay, workdir)


class RoundCase(unittest.TestCase):
    """A fixture repo whose `pr` branch is checked out, and rounds that run on it in dry run."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.repo = Repo(self.tmp / "repo", {"src/app.py": numbered(20), "docs/old.md": "old\n"})

    def out(self, name):
        return self.tmp / "runs" / name

    def push(self, **files):
        return self.repo.commit(**files)

    def round(self, name, *args, replay=(), state=None):
        result = run_round(self.repo, self.out(name), *args, replay=replay, state=state and self.out(state))
        self.assertEqual(result.done.returncode, 0, result.done.stderr)
        return result
