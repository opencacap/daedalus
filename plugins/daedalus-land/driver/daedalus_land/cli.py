"""Run one daedalus-land review round on a PR, or in dry run from a state file.

Usage: land.py <PR URL> [--dry-run <dir>] [--target <ref>] [--full] [--budget <usd>] [--path workflow|skill]
       land.py --state-file <path> --target <ref> --dry-run <dir> [--full] [--budget <usd>] [--path workflow|skill]
"""
import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

from . import config, credential, forge, publish, rounds, rulings, runner, state
from .gitio import Stop, commit, git, merge_base

LAND_DIR = Path(__file__).resolve().parents[2]
DEFAULT_BRANCH = "origin/HEAD"


def write_dry_run(out, result):
    """Write what the round would post: the payload, the state comment, the decoded state, and the gate."""
    out.mkdir(parents=True, exist_ok=True)
    for name, value in (("payload", result["payload"]), ("gate", result["gate"]), ("round", result["report"]),
                        ("state", result["state"])):
        (out / f"{name}.json").write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    (out / "state-comment.md").write_text(result["comment"], encoding="utf-8")


def forge_settings(repo, ref):
    """Return the `forge` section of the config at the merge base of `ref` and HEAD, or None without one."""
    base = merge_base(repo, ref, "HEAD") if commit(repo, ref) else None
    return base and config.load(repo, base, commit(repo, "HEAD"))[0]["forge"]


def begin(repo, url, named_target):
    """Connect to the PR's forge and read what the round starts from. Return the adapter, the start, and the target.

    The credential is named in the config, and the config is read at the merge base with the target, which
    only the forge knows. So the forge settings come first from `--target`, or from the remote's default
    branch, and they must be the same at the PR's real target.
    """
    first = named_target or DEFAULT_BRANCH
    settings = forge_settings(repo, first)
    if settings is None:
        raise Stop(f"'{first}' does not resolve to a commit that shares history with HEAD: pass --target <ref>, "
                   "the ref at which the config with the forge credential is read")
    adapter = forge.connect(url, settings)
    # The model session inherits this process's environment, and it must never see a forge credential.
    for name in credential.env_names(settings):
        os.environ.pop(name, None)
    start = publish.read(adapter, repo)
    pr = start["pr"]
    if not pr["open"]:
        raise Stop("the pull request is closed")
    head = commit(repo, "HEAD")
    if head != pr["head"]:
        raise Stop(f"the checkout is at {head[:7]}, and the PR head is {pr['head'][:7]}: check out the PR head, then run again")
    if git(repo, "status", "--porcelain", "--untracked-files=no").strip():
        raise Stop("the checkout has uncommitted changes: a round reviews the PR head only")
    target = named_target or next((ref for ref in (f"origin/{pr['target']}", pr["targetSha"]) if commit(repo, ref)), None)
    if not target or not merge_base(repo, target, head):
        raise Stop(f"the PR's target branch {pr['target']} is not in this checkout: "
                   f"run `git fetch origin {pr['target']}`, or pass --target <ref>")
    if forge_settings(repo, target) != settings:
        raise Stop(f"the forge settings at {target} are not those at {first}: pass --target {target}")
    return adapter, start, target


def main(argv=None):
    parser = argparse.ArgumentParser(prog="land.py", description=__doc__.splitlines()[0])
    parser.add_argument("pr", nargs="?", help="the pull request URL; without it, pass --state-file")
    parser.add_argument("--dry-run", metavar="DIR", help="write the round to this directory and write nothing to the forge")
    parser.add_argument("--state-file", metavar="PATH", help="read the state from this file instead of a forge")
    parser.add_argument("--target", metavar="REF", help="the target branch; with a PR URL, the default is the PR's own")
    parser.add_argument("--full", action="store_true", help="run a full round")
    parser.add_argument("--budget", type=float, metavar="USD", help="replace the config's budget for this round")
    parser.add_argument("--path", choices=("workflow", "skill"), help="replace the config's review path")
    parser.add_argument("--spec", metavar="VALUE", help="the spec of a full round: a path, an issue, or none")
    parser.add_argument("--core-plugin-dir", metavar="DIR", default=os.environ.get("DAEDALUS_LAND_CORE_PLUGIN_DIR"),
                        help="the daedalus-core plugin directory (default: the one next to this plugin)")
    parser.add_argument("--replay", metavar="FILE", help="replay recorded runner results instead of calling claude")
    parser.add_argument("--replies-file", metavar="PATH", help="with --state-file: read the new replies from this file")
    args = parser.parse_args(argv)
    if args.pr and args.state_file:
        parser.error("pass a PR URL or --state-file, not both")
    if not args.pr and not (args.dry_run and args.state_file and args.target):
        parser.error("pass a PR URL, or --state-file with --target and --dry-run")
    if args.budget is not None and args.budget <= 0:
        parser.error("--budget must be above 0")

    result = posted = None
    try:
        repo = git(Path.cwd(), "rev-parse", "--show-toplevel").strip()
        options = {"full": args.full, "budget": args.budget, "path": args.path, "spec": args.spec}
        adapter, before, target = None, None, args.target
        if args.pr:
            adapter, start, target = begin(repo, args.pr, args.target)
            before = start["state"]
            options.update(notes=start["notes"], reasons=start["reasons"], stateLimit=adapter.comment_limit)
            if not start["reasons"]:
                options["replies"] = rulings.fetch(adapter, start)
        elif args.replies_file:
            try:
                options["replies"] = json.loads(Path(args.replies_file).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raise Stop(f"replies file {args.replies_file} is missing or is not JSON") from None
        # Without --dry-run the round is still written to a directory, and that directory is what is posted.
        with tempfile.TemporaryDirectory(prefix="daedalus-land-round-") as scratch:
            out = Path(args.dry_run or scratch).resolve()
            out.mkdir(parents=True, exist_ok=True)
            if args.replay:
                run = runner.replay_runner(args.replay)
            else:
                core = runner.core_plugin_dir(args.core_plugin_dir, LAND_DIR)
                run = runner.claude_runner(repo, [core, LAND_DIR], [out], os.environ.get("DAEDALUS_LAND_CLAUDE", "claude"))
            if adapter and not args.dry_run and before["gate"]["head"] != start["pr"]["head"]:
                adapter.set_status(start["pr"]["head"], "pending", "pending: a review round is running")
            result = rounds.run_round(repo, target, before or state.load(args.state_file), options, run, out)
            write_dry_run(out, result)
            if adapter and not args.dry_run:
                posted = publish.publish(adapter, out)
    except Stop as stop:
        print(f"land.py: {stop}", file=sys.stderr)
        return 1 if result else 2  # 1: the round ran, and posting it failed
    report = result["report"]
    if posted is None:
        print(f"Round {report['round']} ({report['kind']}): {result['gate']['summary']}")
        print(f"Dry run written to {out}")
        return 0
    if not posted["posted"]:
        print(f"land.py: round {report['round']} was not posted: {'; '.join(posted['reasons'])}", file=sys.stderr)
        return 1
    print(f"Round {report['round']} ({report['kind']}): {posted['gate']['summary']}")
    print(f"Posted to {adapter.link(posted['comment'])}")
    return 0
