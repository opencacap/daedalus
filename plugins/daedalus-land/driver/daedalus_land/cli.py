"""Run one daedalus-land review round on a PR, or in dry run from a state file.

Usage: land.py <PR URL> [--dry-run <dir>] [--target <ref>] [--full] [--budget <usd>] [--path workflow|skill]
       land.py --state-file <path> --target <ref> --dry-run <dir> [--full] [--budget <usd>] [--path workflow|skill]
       land.py <PR URL> --phase pending [--target <ref>]
       land.py <PR URL> --phase review --dry-run <dir> --read-credential <env:NAME | file:PATH> --bot <login> [...]
       land.py <PR URL> --phase publish --dry-run <dir> [--target <ref>]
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
PENDING = "pending: a review round is running"
NO_ROUND = "review job produced no round"


def write_dry_run(out, result):
    """Write what the round would post: the payload, the state comment, the decoded state, and the gate."""
    out.mkdir(parents=True, exist_ok=True)
    for name, value in (("payload", result["payload"]), ("gate", result["gate"]), ("round", result["report"]),
                        ("state", result["state"])):
        (out / f"{name}.json").write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    (out / "state-comment.md").write_text(result["comment"], encoding="utf-8")


def settings_at(repo, ref, section):
    """Return a section of the config at the merge base of `ref` and HEAD, or None without a merge base."""
    base = merge_base(repo, ref, "HEAD") if commit(repo, ref) else None
    return base and config.load(repo, base, commit(repo, "HEAD"))[0][section]


def forge_settings(repo, ref):
    return settings_at(repo, ref, "forge")


def connect(repo, url, named_target, read_credential=None):
    """Connect to the PR's forge. Return the adapter, the forge settings, and the ref at which they were read.

    The credential is named in the config, and the config is read at the merge base with the target, which
    only the forge knows. So the forge settings come first from `--target`, or from the remote's default
    branch, and `settled_target` checks that they are the same at the PR's real target. With
    `read_credential`, the review phase's own token is used, and the config's credential is not resolved.
    """
    first = named_target or DEFAULT_BRANCH
    settings = forge_settings(repo, first)
    if settings is None:
        raise Stop(f"'{first}' does not resolve to a commit that shares history with HEAD: pass --target <ref>, "
                   "the ref at which the config with the forge credential is read")
    if read_credential:
        credential.resolve(read_credential, "--read-credential")  # a message that names the option, not a config key
    adapter = forge.connect(url, settings, read_credential=read_credential)
    # The model session inherits this process's environment, and it must never see a forge credential.
    for name in credential.env_names({"config": settings, "read": read_credential}):
        os.environ.pop(name, None)
    return adapter, settings, first


def settled_target(repo, pr, named_target, settings, first):
    """Return the ref of the PR's target branch, once the forge settings there are the ones that were used."""
    target = named_target or next((ref for ref in (f"origin/{pr['target']}", pr["targetSha"]) if commit(repo, ref)), None)
    if not target or not merge_base(repo, target, "HEAD"):
        raise Stop(f"the PR's target branch {pr['target']} is not in this checkout: "
                   f"run `git fetch origin {pr['target']}`, or pass --target <ref>")
    if forge_settings(repo, target) != settings:
        raise Stop(f"the forge settings at {target} are not those at {first}: pass --target {target}")
    return target


def where(adapter, posted):
    """Return the line that says where a posted round went."""
    if posted["comment"] is None:
        return "Status check set; no state comment until a round completes"
    return f"Posted to {adapter.link(posted['comment'])}"


def pending_phase(url, named_target):
    """Set the status check of the PR's head to `pending`, and return the exit status. No model runs here.

    It is the first job of a CI run, so a review job that dies leaves a head that is not passing.
    """
    try:
        repo = git(Path.cwd(), "rev-parse", "--show-toplevel").strip()
        adapter, settings, first = connect(repo, url, named_target)
        pr = adapter.pull_request()
        settled_target(repo, pr, named_target, settings, first)
        if not pr["open"]:
            raise Stop("the pull request is closed")
        adapter.set_status(pr["head"], "pending", PENDING)
    except Stop as stop:
        print(f"land.py: {stop}", file=sys.stderr)
        return 2
    print(f"{PENDING}, on {pr['head'][:7]}")
    return 0


def publish_phase(url, named_target, directory):
    """Post the round that the review phase wrote to `directory`, and return the exit status. No model runs here.

    With no directory, or an empty one, the review job failed or was cut off before it wrote a round. The
    PR's head then gets `incomplete`, so it does not stay `pending`.
    """
    reached = False
    try:
        repo = git(Path.cwd(), "rev-parse", "--show-toplevel").strip()
        adapter, settings, first = connect(repo, url, named_target)
        pr = adapter.pull_request()
        target = settled_target(repo, pr, named_target, settings, first)
        reached = True
        if Path(directory).is_dir() and any(Path(directory).iterdir()):
            posted = publish.publish(adapter, directory, settings_at(repo, target, "post"))
        else:
            adapter.set_status(pr["head"], "incomplete", f"incomplete: {NO_ROUND}")
            posted = {"posted": False, "reasons": [NO_ROUND]}
    except Stop as stop:
        print(f"land.py: {stop}", file=sys.stderr)
        return 1 if reached else 2  # 1: the round ran in the review phase, and posting it failed
    if not posted["posted"]:
        print(f"land.py: the round was not posted: {'; '.join(posted['reasons'])}", file=sys.stderr)
        return 1
    print(posted["gate"]["summary"])
    print(where(adapter, posted))
    return 0


def check_phase(parser, args):
    """Refuse the options that a CI phase cannot run with. Nothing about a phase is read from the environment."""
    review = args.phase == "review"
    if args.phase == "pending" and not args.pr:
        parser.error("--phase pending needs a PR URL")
    if args.phase in ("review", "publish") and not (args.pr and args.dry_run):
        parser.error(f"--phase {args.phase} needs a PR URL and --dry-run <dir>, the directory that the review phase "
                     "writes and the publish phase posts")
    if review and not (args.read_credential and args.bot):
        parser.error("--phase review needs --read-credential and --bot")
    if not review and (args.read_credential or args.bot):
        parser.error("--read-credential and --bot go with --phase review only")


def begin(repo, url, named_target, read_credential=None, bot=None):
    """Connect to the PR's forge and read what the round starts from. Return the adapter, the start, and the target.

    `bot` is the identity that posts, where the credential that reads is another one: see `connect`.
    """
    adapter, settings, first = connect(repo, url, named_target, read_credential)
    start = publish.read(adapter, repo, bot)
    pr = start["pr"]
    if not pr["open"]:
        raise Stop("the pull request is closed")
    head = commit(repo, "HEAD")
    if head != pr["head"]:
        raise Stop(f"the checkout is at {head[:7]}, and the PR head is {pr['head'][:7]}: check out the PR head, then run again")
    if git(repo, "status", "--porcelain", "--untracked-files=no").strip():
        raise Stop("the checkout has uncommitted changes: a round reviews the PR head only")
    return adapter, start, settled_target(repo, pr, named_target, settings, first)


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
    parser.add_argument("--step-timeout", type=int, metavar="SECONDS",
                        help=f"stop a model step after this long (default: {runner.TIMEOUT_SECONDS}); the round is then incomplete")
    parser.add_argument("--phase", choices=("pending", "review", "publish"),
                        help="in CI: `pending` sets the status check to pending; `review` writes the round to --dry-run "
                             "and posts nothing; `publish` posts that directory")
    parser.add_argument("--read-credential", metavar="REF",
                        help="with --phase review: the read-only token to read the forge with, as env:<NAME> or file:<path>")
    parser.add_argument("--bot", metavar="LOGIN", help="with --phase review: the identity that posts, whose state is read")
    args = parser.parse_args(argv)
    check_phase(parser, args)
    if args.pr and args.state_file:
        parser.error("pass a PR URL or --state-file, not both")
    if not args.pr and not (args.dry_run and args.state_file and args.target):
        parser.error("pass a PR URL, or --state-file with --target and --dry-run")
    if args.budget is not None and args.budget <= 0:
        parser.error("--budget must be above 0")
    if args.step_timeout is not None and args.step_timeout <= 0:
        parser.error("--step-timeout must be above 0")
    if args.phase == "pending":
        return pending_phase(args.pr, args.target)
    if args.phase == "publish":
        return publish_phase(args.pr, args.target, args.dry_run)

    result = posted = None
    try:
        repo = git(Path.cwd(), "rev-parse", "--show-toplevel").strip()
        options = {"full": args.full, "budget": args.budget, "path": args.path, "spec": args.spec}
        adapter, before, target = None, None, args.target
        if args.pr:
            adapter, start, target = begin(repo, args.pr, args.target, args.read_credential, args.bot)
            before = start["state"]
            options.update(notes=start["notes"], reasons=start["reasons"], stateLimit=adapter.comment_limit,
                           hints=adapter.hints)
            if not start["reasons"]:
                options["replies"] = rulings.fetch(adapter, start)
        elif args.replies_file:
            try:
                options["replies"] = json.loads(Path(args.replies_file).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raise Stop(f"replies file {args.replies_file} is missing or is not JSON") from None
        # Without --dry-run the round is still written to a directory, and that directory is what is posted.
        # The spec snapshot has its own directory, which the review may read and which is never posted.
        with tempfile.TemporaryDirectory(prefix="daedalus-land-round-") as scratch, \
                tempfile.TemporaryDirectory(prefix="daedalus-land-spec-") as spec_dir:
            out = Path(args.dry_run or scratch).resolve()
            out.mkdir(parents=True, exist_ok=True)
            spec_dir = Path(spec_dir).resolve()
            options.update(specDir=str(spec_dir), pr=start["pr"] if adapter else None,
                           gitAuth=adapter.git_auth if adapter else None)
            if args.replay:
                run = runner.replay_runner(args.replay)
            else:
                core = runner.core_plugin_dir(args.core_plugin_dir, LAND_DIR)
                stack = runner.stack_plugin_dirs((settings_at(repo, target, "review") or {}).get("stack") or (), LAND_DIR)
                run = runner.claude_runner(repo, [core, LAND_DIR, *stack], [out, spec_dir],
                                           os.environ.get("DAEDALUS_LAND_CLAUDE", "claude"),
                                           args.step_timeout or runner.TIMEOUT_SECONDS)
            if adapter and not args.dry_run and before["gate"]["head"] != start["pr"]["head"]:
                adapter.set_status(start["pr"]["head"], "pending", PENDING)
            result = rounds.run_round(repo, target, before or state.load(args.state_file), options, run, out)
            write_dry_run(out, result)
            if adapter and not args.dry_run:
                posted = publish.publish(adapter, out, settings_at(repo, target, "post"))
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
    print(where(adapter, posted))
    return 0
