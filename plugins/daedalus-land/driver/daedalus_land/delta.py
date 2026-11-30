"""The delta of a later round: the interdiff of the PR diff, and the patch a delta round reviews.

The PR diff at a head is `merge-base(target, head)..head`. The interdiff compares the PR diff at the last
reviewed head with the PR diff now, by line content and never by line number, so a base merge, a rebase
that keeps the patch, and a line shift add nothing.
"""
import re
from collections import Counter

from .gitio import Stop, git, show

CONTEXT = 3  # lines of HEAD kept around each delta line
DIFF = ("diff", "--no-color", "--no-ext-diff", "--no-textconv", "--src-prefix=a/", "--dst-prefix=b/", "-M")
HUNK = re.compile(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
# Header lines that say what happened to the file as a whole, apart from its changed lines.
FILE_CHANGE = ("new file mode", "deleted file mode", "rename from", "old mode", "new mode")


def pr_diff(repo, base, head):
    """Return the PR diff as {path: {"header", "change", "hunks"}}, with a renamed file under its new path."""
    names = git(repo, *DIFF, "--name-status", "-z", base, head).split("\0")
    paths = []
    while len(names) > 1:
        paths.append(names[2] if names[0][0] in "RC" else names[1])
        names = names[3:] if names[0][0] in "RC" else names[2:]
    entries = re.split(r"^(?=diff --git )", git(repo, *DIFF, "-U0", base, head), flags=re.M)[1:]
    if len(entries) != len(paths):
        raise Stop(f"cannot read the diff {base[:7]}..{head[:7]}: {len(paths)} files but {len(entries)} patches")
    return dict(zip(paths, map(parse_entry, entries)))


def parse_entry(text):
    """Parse one file of a `-U0` diff. A hunk holds its removed lines, its added lines, and where they sit in HEAD."""
    lines = text.split("\n")
    first = next((i for i, line in enumerate(lines) if line.startswith("@@")), len(lines))
    header = [line for line in lines[:first] if line]
    binary = any(line.startswith(("Binary files", "GIT binary patch")) for line in header)
    hunks = []
    for line in [] if binary else lines[first:]:
        at = HUNK.match(line)
        if at:
            hunks.append({"start": int(at[1]), "count": int(at[2] or 1), "minus": [], "plus": []})
        elif line[:1] in ("-", "+"):
            hunks[-1]["minus" if line[0] == "-" else "plus"].append(line[1:])
    change = tuple(line for line in header if line.startswith(FILE_CHANGE) or (binary and line.startswith("index ")))
    return {"header": header, "change": change, "hunks": hunks}


def changed_lines(entry):
    """The file's PR diff as signed lines with no line numbers: `+text` for an added line, `-text` for a removed one."""
    return Counter(sign + line for hunk in entry["hunks"]
                   for sign, key in (("-", "minus"), ("+", "plus")) for line in hunk[key])


def file_patch(repo, head, path, entry, known):
    """Return the delta patch of one file, its number of delta lines, the HEAD line ranges of its hunks, and
    its number of added delta lines. `known` counts the old PR diff's lines.

    Delta lines stay `+` or `-`. Other `+` lines are plain HEAD lines, so they become context. Other `-`
    lines are dropped. The `-` side therefore no longer matches the merge base: the patch is for reading,
    not for `git apply`.
    """
    plus, minus, known = set(), {}, Counter(known)

    def is_delta(signed):
        # Each copy of a line beyond its count in the old PR diff is a delta line, the first copies being the known ones.
        known[signed] -= 1
        return known[signed] < 0

    for hunk in entry["hunks"]:
        # With no added line, git gives the HEAD line the removal comes after.
        before = hunk["start"] if hunk["count"] else hunk["start"] + 1
        minus.setdefault(before, []).extend(line for line in hunk["minus"] if is_delta("-" + line))
        plus.update(hunk["start"] + i for i, line in enumerate(hunk["plus"]) if is_delta("+" + line))
    minus = {before: lines for before, lines in minus.items() if lines}
    if not plus and not minus:
        # A file with no line to show is still named when it changed as a whole: a rename, a mode, a binary.
        return ("\n".join(entry["header"]) + "\n" if not entry["hunks"] else "", 0, [], 0)

    content = (show(repo, head, path) or "").split("\n")
    content = content[:-1] if content[-1] == "" else content
    shown = set(minus)
    for line in plus:
        shown.update(range(line - CONTEXT, line + CONTEXT + 1))
    for before in minus:
        shown.update(range(before - CONTEXT, before + CONTEXT))
    out, shift, run, ranges = list(entry["header"]), 0, [], []
    for position in range(1, len(content) + 3):
        if position in shown and (position <= len(content) or position in minus):
            run.append(position)
            continue
        if run:
            body, old, new = [], 0, 0
            for at in run:
                body += ["-" + line for line in minus.get(at, [])]
                old += len(minus.get(at, []))
                if at <= len(content):
                    body.append(("+" if at in plus else " ") + content[at - 1])
                    new += 1
                    old += at not in plus
            out.append(f"@@ -{run[0] + shift - (old == 0)},{old} +{run[0] - (new == 0)},{new} @@")
            out += body
            ranges.append([run[0] - (new == 0), run[0] + max(new, 1) - 1])
            shift += old - new
            run = []
    return "\n".join(out) + "\n", len(plus) + sum(map(len, minus.values())), ranges, len(plus)


def renames(repo, old, head):
    """Return {old path: new path} for the files git sees as renamed between two commits."""
    names, moved = git(repo, *DIFF, "--name-status", "--diff-filter=R", "-z", old, head).split("\0"), {}
    while len(names) > 2:
        moved[names[1]], names = names[2], names[3:]
    return moved


def interdiff(repo, old_base, old, base, head):
    """Compare the PR diff at the last reviewed head with the PR diff now.

    Returns `files`, the paths whose part of the PR diff changed in either direction; `patch`, the delta
    patch (empty when a push only removed lines the PR had added); `lines`, its number of delta lines;
    `regions`, per file the HEAD line ranges of the patch's hunks, or None where the change cannot be
    placed (lines that left the PR diff, or a file changed as a whole); and `added`, per file its number
    of added delta lines.
    """
    before, now = pr_diff(repo, old_base, old), pr_diff(repo, base, head)
    files = sorted(
        path for path in before.keys() | now.keys()
        if path not in before or path not in now
        or (before[path]["change"], changed_lines(before[path])) != (now[path]["change"], changed_lines(now[path]))
    )
    patch, lines, regions, added = "", 0, dict.fromkeys(files), dict.fromkeys(files, 0)
    for path in files:
        if path in now:
            # A new, deleted, or renamed file is in the delta whole: none of its lines counts as known.
            same_kind = path in before and before[path]["change"] == now[path]["change"]
            known = changed_lines(before[path]) if same_kind else Counter()
            text, count, ranges, added[path] = file_patch(repo, head, path, now[path], known)
            patch, lines = patch + text, lines + count
            # A line that left the PR diff is in no hunk, so a change to this file can be anywhere in it.
            regions[path] = ranges if ranges and not known - changed_lines(now[path]) else None
    return {"files": files, "patch": patch, "lines": lines, "regions": regions, "added": added}
