"""Git access for the driver. Every call names the repository and never touches the working tree.

All of it reads, but for `fetch`, which adds one commit to the object store.
"""
import os
import re
import subprocess

GIT_TIMEOUT_SECONDS = 120  # provisional: one git command, a fetch included
REMOTE = "origin"  # the remote of the PR's repository, as in `origin/<target branch>`
SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


class Stop(Exception):
    """The round cannot run. The message is the whole explanation, shown to the person who started it."""


def git(repo, *args, check=True, env=None):
    """Return the stdout of one git command, or None when it fails and `check` is off. A command that hangs stops the round.

    `env` adds to the environment, such as the header that `spec` fetches a private repository with.
    """
    try:
        done = subprocess.run(
            ["git", "-c", "core.quotepath=off", *args],
            cwd=repo, capture_output=True, text=True, encoding="utf-8", errors="replace",
            # No command may wait for a person: a fetch that needs a password fails instead.
            stdin=subprocess.DEVNULL, env={**os.environ, "GIT_TERMINAL_PROMPT": "0", **(env or {})},
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        raise Stop(f"git {' '.join(args)} timed out after {GIT_TIMEOUT_SECONDS} seconds") from None
    if done.returncode:
        if check:
            raise Stop(f"git {' '.join(args)} failed: {done.stderr.strip() or done.stdout.strip()}")
        return None
    return done.stdout


def commit(repo, ref):
    """Return the SHA of the commit `ref` names, or None when the repository does not have it."""
    out = git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False)
    return out.strip() if out else None


def fetch(repo, sha):
    """Ask REMOTE once for the commit `sha`, and return its SHA, or None when the repository still lacks it.

    After a rebase, a clone has the new head only, and the forge still has the last reviewed one. The fetch
    uses what the checkout's own git can reach: where it cannot, the caller goes on without the commit.
    """
    if not SHA.fullmatch(str(sha)):
        return None  # the SHA comes from the state, and it becomes an argument of git
    try:
        git(repo, "fetch", "--quiet", "--no-tags", REMOTE, sha, check=False)
    except Stop:
        pass  # a fetch that timed out is a commit that cannot be fetched
    return commit(repo, sha)


def merge_base(repo, target, head):
    out = git(repo, "merge-base", target, head, check=False)
    return out.strip() if out else None


def show(repo, rev, path):
    """Return the text of `path` at `rev`, or None when the file is not there."""
    return git(repo, "show", f"{rev}:{path}", check=False)
