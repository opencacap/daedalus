"""Read-only git access for the driver. Every call names the repository and never touches the working tree."""
import subprocess


class Stop(Exception):
    """The round cannot run. The message is the whole explanation, shown to the person who started it."""


def git(repo, *args, check=True):
    """Return the stdout of one git command, or None when it fails and `check` is off."""
    done = subprocess.run(
        ["git", "-c", "core.quotepath=off", *args],
        cwd=repo, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if done.returncode:
        if check:
            raise Stop(f"git {' '.join(args)} failed: {done.stderr.strip() or done.stdout.strip()}")
        return None
    return done.stdout


def commit(repo, ref):
    """Return the SHA of the commit `ref` names, or None when the repository does not have it."""
    out = git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False)
    return out.strip() if out else None


def merge_base(repo, target, head):
    out = git(repo, "merge-base", target, head, check=False)
    return out.strip() if out else None


def show(repo, rev, path):
    """Return the text of `path` at `rev`, or None when the file is not there."""
    return git(repo, "show", f"{rev}:{path}", check=False)
