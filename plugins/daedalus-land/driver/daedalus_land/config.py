"""The daedalus-land config, read at the merge base with the target and never from the PR head.

The repo's agent-skills section names the file, as it does for the review config of
`daedalus-core:code-review`: a `### Quality gate` block in the root `AGENTS.md` or `CLAUDE.md`, in a file one
of them imports with `@<path>`, or in a file under `.claude/rules/`. Without a pointer, the first of
DEFAULT_PATHS that the base holds is read. `### PR review` and `docs/agents/pr-review.yml` are the names of
versions before 0.5.0, and they still work.

The file is YAML. The driver uses only the standard library, so it reads the subset the config needs:
nested mappings of scalars. Anything else stops the round with the line that is not covered.
"""
import copy
import re

from .gitio import Stop, git, show

DEFAULT_PATHS = ("docs/agents/quality-gate.yml", "docs/agents/pr-review.yml")
POINTER = re.compile(r"^###[ \t]+(?:Quality gate|PR review)[ \t]*$(.*?)(?=^#{1,3}[ \t]|\Z)", re.M | re.S | re.I)
POINTER_PATH = re.compile(r"`([^`\s]+\.ya?ml)`")
IMPORT = re.compile(r"^@(\S+)[ \t]*$", re.M)
DEFAULTS = {
    "path": "workflow",
    "models": {"review": {"full": "claude-opus-5-5", "delta": "claude-opus-5-5"}, "judge": "claude-haiku-5-5"},
    "budget": {"fullUsd": 20, "deltaUsd": 15},  # provisional, see the README
    "forge": {},
    "post": {"language": "en", "badgeUrl": None, "iconUrl": None},
    "spec": {"repos": {}},
    "review": {"stack": None},
}
KEY = re.compile(r"([A-Za-z_][\w-]*):(?:[ ]+(.*))?")
# What goes into the state comment as it is: no character that ends a Markdown link or an HTML attribute.
HTTPS_URL = re.compile(r"https://[^\s<>()\[\]\"'`\\]+")
LANGUAGES = ("en",)  # the bot's own text is written in English only
NUMBER = re.compile(r"-?\d+(\.\d+)?")
WORDS = {"null": None, "~": None, "true": True, "false": False}
SPEC_REPO_KEYS = {"url", "ref", "subdir", "refFrom"}
# A ref becomes an argument of `git fetch`, so it may not start with a dash; `{1}` is a group of `refFrom`.
REF = re.compile(r"[A-Za-z0-9{][A-Za-z0-9._/+{}-]*")
PLACEHOLDER = re.compile(r"\{(\d+)\}")
PLUGIN_NAME = re.compile(r"[a-z0-9][a-z0-9-]*")
ALWAYS_LOADED = ("daedalus-core", "daedalus-land")


def scalar(text):
    """Return the value of a YAML scalar, or raise ValueError for what the subset does not cover."""
    if text[0] in "\"'":
        closed = re.fullmatch(r"""(["'])((?:(?!\1).)*)\1\s*(?:#.*)?""", text)
        if not closed or closed[1] == '"' and "\\" in closed[2]:
            raise ValueError  # a double-quoted escape; in single quotes a backslash is itself, as a pattern needs
        return closed[2]
    text = re.split(r"\s+#", text)[0].strip()
    if text[0] in "[{&*!|>%@`-" and not NUMBER.fullmatch(text) or ": " in text:
        raise ValueError
    if text in WORDS:
        return WORDS[text]
    return (float(text) if "." in text else int(text)) if NUMBER.fullmatch(text) else text


def parse(text, name):
    """Parse the YAML subset: nested `key: value` mappings of scalars, and `#` comments."""
    root = {}
    stack = [[-1, root, None]]  # the key's indent, its mapping, and the indent of the mapping's keys
    for number, raw in enumerate(text.split("\n"), 1):
        line = raw.rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        where = f"{name} line {number}"
        indent = len(line) - len(line.lstrip(" "))
        if line[indent] == "\t":
            raise Stop(f"{where}: tabs are not allowed in indentation")
        entry = KEY.fullmatch(line.strip())
        try:
            value = scalar(entry[2]) if entry and entry[2] and not entry[2].startswith("#") else {}
        except ValueError:
            entry = None
        if not entry:
            raise Stop(f"{where}: only `key: value` mappings of scalars are supported")
        while stack[-1][0] >= indent:
            stack.pop()
        if stack[-1][2] not in (None, indent):
            raise Stop(f"{where}: indentation does not match the keys above")
        stack[-1][2] = indent
        if entry[1] in stack[-1][1]:
            raise Stop(f"{where}: duplicate key `{entry[1]}`")
        stack[-1][1][entry[1]] = value
        if value == {}:
            stack.append([indent, value, None])
    return root


def merged(defaults, values, name, prefix=""):
    """Return `defaults` with `values` over them. A key the config does not have, or a wrong type, stops the round."""
    out = copy.deepcopy(defaults)
    for key, value in values.items():
        label = prefix + key
        if key not in defaults:
            raise Stop(f"{name}: unknown key `{label}`")
        default = defaults[key]
        if value == {} or value is None and default is not None:
            continue  # an empty value keeps the default
        if isinstance(default, dict):
            if not isinstance(value, dict):
                raise Stop(f"{name}: `{label}` must be a mapping")
            if label == "spec.repos":
                out[key] = {repo: spec_repo(entry, name, f"{label}.{repo}") for repo, entry in value.items()}
            else:
                out[key] = value if label == "forge" else merged(default, value, name, label + ".")
        elif label == "path":
            if value not in ("workflow", "skill"):
                raise Stop(f"{name}: `path` must be workflow or skill")
            out[key] = value
        elif isinstance(default, (int, float)):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
                raise Stop(f"{name}: `{label}` must be a number above 0")
            out[key] = value
        elif label == "post.language":
            if value not in LANGUAGES:
                raise Stop(f"{name}: `post.language` must be en: the bot's own text has no other language yet")
            out[key] = value
        elif label in ("post.badgeUrl", "post.iconUrl"):
            if value is not None and not (isinstance(value, str) and HTTPS_URL.fullmatch(value)):
                raise Stop(f"{name}: `{label}` must be an https URL, with no space, quote, bracket, or backslash in it")
            out[key] = value
        elif label == "review.stack":
            out[key] = stack(value, name)
        elif value is not None and not isinstance(value, str):
            raise Stop(f"{name}: `{label}` must be a string")
        else:
            out[key] = value
    return out


def stack(value, name):
    """Return the plugin names of `review.stack`, a comma-separated list, checked."""
    names = [part.strip() for part in value.split(",")] if isinstance(value, str) else [None]
    if not all(isinstance(part, str) and PLUGIN_NAME.fullmatch(part) for part in names):
        raise Stop(f"{name}: `review.stack` must be plugin names separated by commas")
    for part in names:
        if part in ALWAYS_LOADED:
            raise Stop(f"{name}: `review.stack` names {part}, which every round loads")
    return list(dict.fromkeys(names))


def spec_repo(entry, name, label):
    """Return one `spec.repos` entry, checked: its url, ref, and optional subdir and refFrom."""
    if not isinstance(entry, dict):
        raise Stop(f"{name}: `{label}` must be a mapping")
    for key in sorted(set(entry) - SPEC_REPO_KEYS):
        raise Stop(f"{name}: unknown key `{label}.{key}`")
    url, ref, subdir, ref_from = (entry.get(key) for key in ("url", "ref", "subdir", "refFrom"))
    if not (isinstance(url, str) and HTTPS_URL.fullmatch(url)):
        raise Stop(f"{name}: `{label}.url` must be an https URL")
    if not isinstance(ref, str):
        raise Stop(f"{name}: `{label}.ref` must be a string")
    if not REF.fullmatch(ref) or ".." in ref:
        raise Stop(f"{name}: `{label}.ref` must be a branch or tag name")
    if subdir is not None and (not isinstance(subdir, str) or subdir.startswith("/") or ".." in subdir.split("/")):
        raise Stop(f"{name}: `{label}.subdir` must be a path inside the repository")
    if ref_from in (None, {}):
        if PLACEHOLDER.search(ref):
            raise Stop(f"{name}: `{label}.ref` has a {{{PLACEHOLDER.search(ref)[1]}}} and no `refFrom`")
        return {"url": url, "ref": ref, "subdir": subdir, "refFrom": None}
    if not isinstance(ref_from, dict) or set(ref_from) != {"file", "pattern"} or not all(
            isinstance(value, str) for value in ref_from.values()):
        raise Stop(f"{name}: `{label}.refFrom` must be a mapping of `file` and `pattern`")
    try:
        groups = re.compile(ref_from["pattern"]).groups
    except re.error:
        raise Stop(f"{name}: `{label}.refFrom.pattern` is not a regular expression") from None
    if any(int(number) > groups or number == "0" for number in PLACEHOLDER.findall(ref)):
        raise Stop(f"{name}: `{label}.ref` names a group that `refFrom.pattern` does not have")
    return {"url": url, "ref": ref, "subdir": subdir, "refFrom": ref_from}


def find_path(repo, base):
    """Return the config path that the agent-skills section names at `base`, or a default path."""
    names = git(repo, "ls-tree", "-r", "--name-only", base, "--", "AGENTS.md", "CLAUDE.md", ".claude/rules").split("\n")
    texts = [show(repo, base, name) or "" for name in names if name]
    texts += [show(repo, base, path) or "" for text in list(texts) for path in IMPORT.findall(text)]
    for text in texts:
        for section in POINTER.findall(text):
            named = POINTER_PATH.search(section)
            if named:
                return named[1]
    return next((path for path in DEFAULT_PATHS if show(repo, base, path) is not None), DEFAULT_PATHS[0])


def load(repo, base, head):
    """Return the config at `base`, its path (None when defaults apply), and notes for the round report."""
    path = find_path(repo, base)
    text, at_head = show(repo, base, path), show(repo, head, path)
    if text is None:
        notes = [f"quality gate config {path} is not on the base branch; defaults used"] if at_head is not None else []
        return copy.deepcopy(DEFAULTS), None, notes
    notes = ["this PR changes the quality gate config; the base version was used"] if at_head != text else []
    return merged(DEFAULTS, parse(text, path), path), path, notes
