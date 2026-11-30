"""Run one daedalus-land review round and write the dry-run directory.

Usage: land.py --target <ref> --state-file <path> --dry-run <dir> [--full] [--budget <usd>] [--path workflow|skill]
"""
import argparse
import json
import os
import sys
from pathlib import Path

from . import rounds, runner, state
from .gitio import Stop, git

LAND_DIR = Path(__file__).resolve().parents[2]


def write_dry_run(out, result):
    """Write what the round would post: the payload, the state comment, the decoded state, and the gate."""
    out.mkdir(parents=True, exist_ok=True)
    for name, value in (("payload", result["payload"]), ("gate", result["gate"]), ("round", result["report"]),
                        ("state", result["state"])):
        (out / f"{name}.json").write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    (out / "state-comment.md").write_text(result["comment"], encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="land.py", description=__doc__.splitlines()[0])
    parser.add_argument("pr", nargs="?", help="the PR or MR URL (needs a forge adapter; use --state-file until then)")
    parser.add_argument("--dry-run", metavar="DIR", help="write the round to this directory and touch no forge")
    parser.add_argument("--state-file", metavar="PATH", help="read the state from this file instead of a forge")
    parser.add_argument("--target", metavar="REF", help="the target branch, with --state-file")
    parser.add_argument("--full", action="store_true", help="run a full round")
    parser.add_argument("--budget", type=float, metavar="USD", help="replace the config's budget for this round")
    parser.add_argument("--path", choices=("workflow", "skill"), help="replace the config's review path")
    parser.add_argument("--spec", metavar="VALUE", help="the spec of a full round: a path, an issue, or none")
    parser.add_argument("--core-plugin-dir", metavar="DIR", default=os.environ.get("DAEDALUS_LAND_CORE_PLUGIN_DIR"),
                        help="the daedalus-core plugin directory (default: the one next to this plugin)")
    parser.add_argument("--replay", metavar="FILE", help="replay recorded runner results instead of calling claude")
    args = parser.parse_args(argv)
    if not (args.dry_run and args.state_file and args.target):
        parser.error("no forge adapter is available yet: pass --state-file, --target, and --dry-run")
    if args.budget is not None and args.budget <= 0:
        parser.error("--budget must be above 0")

    try:
        repo = git(Path.cwd(), "rev-parse", "--show-toplevel").strip()
        out = Path(args.dry_run).resolve()
        out.mkdir(parents=True, exist_ok=True)
        if args.replay:
            run = runner.replay_runner(args.replay)
        else:
            core = runner.core_plugin_dir(args.core_plugin_dir, LAND_DIR)
            run = runner.claude_runner(repo, [core, LAND_DIR], [out], os.environ.get("DAEDALUS_LAND_CLAUDE", "claude"))
        options = {"full": args.full, "budget": args.budget, "path": args.path, "spec": args.spec}
        result = rounds.run_round(repo, args.target, state.load(args.state_file), options, run, out)
        write_dry_run(out, result)
    except Stop as stop:
        print(f"land.py: {stop}", file=sys.stderr)
        return 2
    report = result["report"]
    print(f"Round {report['round']} ({report['kind']}): {result['gate']['summary']}")
    print(f"Dry run written to {out}")
    return 0
