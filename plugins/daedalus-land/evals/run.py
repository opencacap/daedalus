#!/usr/bin/env python3
"""Run the multi-round evals of daedalus-land: every round of each PR, in dry run, one after the other.

Usage: run.py --out <dir> [--fixture <name>]... [--plan <plan.json>] [--model <id>] [--judge <id>]
              [--path workflow|skill] [--budget <usd>] [--replay <dir>]

Each PR gets `<out>/<name>/r<n>/`, the dry-run directory of its round n, which `score.py` reads. Without
`--replay`, every round calls `claude` and costs money: `--budget` caps each round.

`--plan` replays PRs that are not in this repository. The file maps a name to
`{"repo": <path>, "target": <ref>, "rounds": [{"commit": <sha>, "args": [<driver flag>, ...]}]}`, with an
optional `"state": <state file>` to start from, and `--replies-file <file>` among a round's flags. Each round
checks its commit out in that repository, so name a clone you can throw away, and keep it, the plan, and
`--out` outside this repository.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

import fixtures

DRIVER = Path(__file__).resolve().parents[1] / "driver/land.py"


def run_pr(name, plan, out, budget, replay):
    """Run each round of one PR on its commit. A round reads the state that the round before it wrote."""
    recorded = json.loads(replay.read_text(encoding="utf-8")) if replay else {}
    state = Path(plan.get("state") or out / "no-state.json")  # a plan may start from the state of earlier rounds
    for number, entry in enumerate(plan["rounds"], 1):
        fixtures.git(plan["repo"], "checkout", "-q", "--detach", entry["commit"])
        directory = out / f"r{number}"
        command = [sys.executable, "-B", str(DRIVER), "--target", plan["target"], "--state-file", str(state),
                   "--dry-run", str(directory), *entry.get("args", [])]
        command += ["--budget", str(budget)] if budget else []
        if replay:
            replay_file = out / f"r{number}.replay.json"
            replay_file.write_text(json.dumps(recorded.get(str(number), [])), encoding="utf-8")
            command += ["--replay", str(replay_file)]
        done = subprocess.run(command, cwd=plan["repo"], env=fixtures.GIT_ENV, capture_output=True, text=True)
        print(f"{name} r{number}: {done.stdout.strip().splitlines()[0] if done.stdout.strip() else done.stderr.strip()}",
              flush=True)
        if done.returncode:
            return False
        state = directory / "state.json"
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(prog="run.py", description=__doc__.splitlines()[0])
    parser.add_argument("--out", required=True, metavar="DIR", help="where the dry-run directories go")
    parser.add_argument("--fixture", action="append", choices=sorted(fixtures.FIXTURES), help="default: every fixture")
    parser.add_argument("--plan", metavar="FILE", help="PRs outside this repository, in place of the fixtures")
    parser.add_argument("--model", default="claude-sonnet-5-5", help="the review model of the fixtures' config")
    parser.add_argument("--judge", default="claude-haiku-5-5", help="the judge model of the fixtures' config")
    parser.add_argument("--path", default="workflow", choices=("workflow", "skill"))
    parser.add_argument("--budget", type=float, metavar="USD", help="the cap of each round")
    parser.add_argument("--replay", metavar="DIR", help="replay <DIR>/<name>.json instead of calling claude")
    args = parser.parse_args(argv)
    out = Path(args.out).resolve()
    if not args.replay and not args.budget:
        parser.error("a real run needs --budget, the cap of each round in USD")

    if args.plan:
        plans = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    else:
        plans = {}
        for name in args.fixture or sorted(fixtures.FIXTURES):
            if (out / name).exists():
                parser.error(f"{out / name} exists: name an empty --out")
            plans[name] = fixtures.build(name, out / name / "repo", args.model, args.judge, args.path)
    ok = True
    for name, plan in plans.items():
        (out / name).mkdir(parents=True, exist_ok=True)
        replay = Path(args.replay) / f"{name}.json" if args.replay else None
        ok = run_pr(name, plan, out / name, args.budget, replay) and ok
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
