"""The quality gate state: its shape, and how it travels inside the state comment.

The state lives in one hidden marker of the bot's state comment, as gzipped, base64 JSON. This module
owns the shape and the encoding. Reading and writing the comment on a forge belongs to the forge adapters.
"""
import base64
import gzip
import json
import re
import zlib
from pathlib import Path

from .gitio import SHA, Stop

VERSION = 1
STATE_MARKER = "<!-- daedalus-land:state"
# The marker counts only as the last thing in the comment, where the driver writes it.
MARKER = re.compile(r"<!-- daedalus-land:state v1 ([A-Za-z0-9+/=]+) -->\s*\Z")
FINDING_MARKER = re.compile(r"<!-- daedalus-land:(F(\d+)) -->")  # the finding's id, and its number
SEVERITIES = ("C", "H", "M", "L")
LINE = re.compile(r"\d+(-\d+)?")  # a finding's line: `<line>` or `<start>-<end>`
# The states of a finding. A ruling's kind is also the state of the finding it closes.
OPEN_STATES = ("open", "cannot tell", "withdrawal proposed")
RULINGS = ("accept", "defer", "dismiss")
ENDED_STATES = ("fixed", "code removed")  # closed for good: no round follows, matches, or reopens such a finding
CLOSED_STATES = (*ENDED_STATES, "withdrawn", *RULINGS)
# provisional: the longest state comment, in characters, under GitHub's 65,536. A forge adapter passes its own limit.
STATE_LIMIT = 60000
ID_ROOM_CHARS = 160  # provisional: what the comment ids of one posted finding add to the state comment
REASON_CHARS = 300  # provisional: the longest reason, note, or quote, any of which may come from a model
MAX_NOTES = 20  # provisional: the most notes, and the most reasons, of one round


def new_state():
    return {
        "version": VERSION,
        "revision": 0,
        "lastReviewedSha": None,
        "nextFindingNumber": 1,
        "identity": None,
        "gate": {"state": "pending", "head": None},
        "rounds": [],
        "findings": [],
        "held": [],
        "rulings": [],
        "replyCursor": None,
    }


def neutral(text):
    """Return `text` with no HTML comment in it, so text from a model or a runner can never pass for a marker."""
    return str(text).replace("<!--", "&lt;!--").replace("-->", "--&gt;")


def one_line(text):
    """Return `text` on one line and with no marker in it. Reasons, notes, and titles go through this."""
    return neutral(" ".join(str(text).split()))


def brief(text):
    """Return a reason, a note, or a quote on one line, with no marker in it, and cut to REASON_CHARS."""
    text = one_line(text)
    return text if len(text) <= REASON_CHARS else text[:REASON_CHARS - 1] + "…"


def capped(lines, most=MAX_NOTES):
    """Return at most `most` of `lines`: the first ones, and a last line that counts the rest."""
    return lines if len(lines) <= most else lines[:most - 1] + [f"and {len(lines) - most + 1} more"]


def finding_marker(finding_id):
    """Return the hidden marker that the comment of a posted finding carries."""
    return f"<!-- daedalus-land:{finding_id} -->"


def next_round(state):
    """Return the number of the round that comes after those in `state`. The history may have lost its oldest rounds."""
    return state["rounds"][-1]["n"] + 1 if state["rounds"] else 1


def encode(state):
    """Return the hidden marker that carries `state`. The same state always gives the same marker."""
    data = json.dumps(state, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return f"<!-- daedalus-land:state v1 {base64.b64encode(gzip.compress(data, mtime=0)).decode('ascii')} -->"


def decode(body):
    """Return the state inside a state comment body, or None when the body has no readable marker.

    A body with more than one state marker, or with anything after the marker, is unreadable state.
    """
    marker = MARKER.search(body)
    if not marker or body.count(STATE_MARKER) != 1:
        return None
    try:
        state = json.loads(gzip.decompress(base64.b64decode(marker[1])))
    except (ValueError, OSError, EOFError, zlib.error):  # zlib.error: the compressed data is corrupt
        return None
    return state if isinstance(state, dict) and state.get("version") == VERSION else None


def load(path):
    """Read `--state-file`: the decoded state or a state comment body. A missing file is a PR with no state."""
    path = Path(path)
    if not path.is_file():
        return new_state()
    text = path.read_text(encoding="utf-8")
    state = decode(text)
    if state is None:
        try:
            state = json.loads(text)
        except ValueError:
            state = None
    if not isinstance(state, dict) or state.get("version") != VERSION:
        raise Stop(f"state file {path} holds no daedalus-land state of version {VERSION}")
    return state


def fit(state, body, limit=STATE_LIMIT):
    """Drop held findings from `state`, oldest first, until the state comment has at most `limit` characters.

    When no held finding is left, the oldest rounds leave the history, down to the latest one. `body(state)`
    renders the state comment. Returns the number of held findings dropped, and whether the comment fits
    now. A posted finding and a ruling are never dropped: a caller makes the round incomplete instead.
    """
    dropped = 0
    while state["held"] and len(body(state)) > limit:
        state["held"].remove(min(state["held"], key=lambda item: item["firstRound"]))
        dropped += 1
    while len(state["rounds"]) > 1 and len(body(state)) > limit:
        del state["rounds"][0]
    return dropped, len(body(state)) <= limit


def money(usd):
    return f"${usd:.2f}"


TITLE = "AI Quality Gate"
# The verdict of each gate state, and the GitHub and GitLab alert that sets it apart.
VERDICTS = {"pass": ("Passed", "TIP"), "blocked": ("Blocked", "CAUTION"), "incomplete": ("Incomplete", "WARNING")}
SEVERITY_NAMES = {"C": "**Critical**", "H": "**High**", "M": "Medium", "L": "Low"}
SPEC_NOTE = "spec: "  # how the round's note on its spec starts
TITLE_CHARS = 120


def plural(count, noun):
    return f"{count} {noun}{'' if count == 1 else 's'}"


def reviewed_since(rounds, index):
    """Return the round before `rounds[index]` that reviewed code and finished, or None."""
    return next((record for record in reversed(rounds[:index])
                 if record["complete"] and record["kind"] != "skipped"), None)


def scope(rounds, index):
    """What the round at `index` reviewed, in words, with its range of commits."""
    record = rounds[index]
    head = record["head"][:7]
    if record["kind"] == "skipped":
        return "skipped", f"found no new changes at `{head}`"
    since = reviewed_since(rounds, index)
    if record["kind"] == "delta" and since:
        return f"changes since round {since['n']}", f"the changes since round {since['n']} (`{since['head'][:7]}..{head}`)"
    if record["kind"] == "delta":
        return "changes since the last reviewed head", f"the changes since the last reviewed head, up to `{head}`"
    return "whole PR", f"the whole PR at `{head}`"


def result(record):
    """A round's result in the round history."""
    if record["kind"] == "skipped":
        return "no new changes"
    if not record["complete"]:
        return "did not finish"
    posted = record["posted"]
    text = plural(len(posted), "new issue") + (f" ({', '.join(posted)})" if posted else "")
    outside = record["outside"]["known"] + record["outside"]["new"]
    return text + (f"; {outside} outside this round, not posted" if outside else "")


def title_of(finding):
    """A finding's title for the issue table: the one the review gave, or the start of its claim."""
    text = one_line(finding.get("title") or re.split(r"(?<=[.!?])\s", one_line(finding["claim"]), maxsplit=1)[0])
    text = text if len(text) <= TITLE_CHARS else text[:TITLE_CHARS - 1] + "…"
    return text.replace("|", "\\|")


def headline(gate, still_open):
    head, blocking = gate["head"][:7], len(gate["blocking"])
    if blocking:
        return f"**{plural(blocking, 'blocking issue')}**, {len(still_open)} open in all."
    if gate["state"] == "incomplete":
        return f"**The review did not finish**, so `{head}` has no verdict."
    if still_open:
        return f"**No blocking issues**, {plural(len(still_open), 'open issue')}."
    return f"**No open issues** on `{head}`."


ISSUE_TABLE = "| Issue | Severity | Status | What is wrong | Resolution |\n|---|---|---|---|---|"
STATUS_NAMES = {"open": "Open", "cannot tell": "Cannot tell", "withdrawal proposed": "Withdrawal proposed",
                "fixed": "Fixed", "code removed": "Code removed", "withdrawn": "Withdrawn",
                "accept": "Accepted", "defer": "Deferred", "dismiss": "Dismissed"}


def seen_head(state, finding):
    """Return the head of the last round that saw `finding`, or None once that round has left the history."""
    return next((r["head"] for r in state["rounds"] if r["n"] == finding.get("lastSeen")), None)


def resolution(state, finding, commit_url=None):
    """A finding's Resolution cell: the reviewed head that verified its fix, or who ruled on it and why.

    A fixed finding was last seen in the round that verified the fix. Once that round has left the history,
    and for every other state, the cell is a dash. The state may come from an untrusted dry-run directory, so a
    head that is not a full SHA never goes into a link.
    """
    head = seen_head(state, finding)
    if finding["state"] == "fixed" and isinstance(head, str) and SHA.fullmatch(head):
        return f"Verified at [{head[:7]}]({commit_url}{head})" if commit_url else f"Verified at `{head[:7]}`"
    ruling = next((r for r in reversed(state["rulings"]) if r["findingId"] == finding["id"]), None)
    if finding["state"] in RULINGS and ruling and ruling["kind"] == finding["state"]:
        return f"By {ruling['user']}: {ruling['reason']}".replace("|", "\\|")
    return "—"


def issue_row(state, finding, commit_url=None):
    return (f"| {finding['id']} | {SEVERITY_NAMES[finding['severity']]} | {STATUS_NAMES[finding['state']]} | "
            f"{title_of(finding)} | {resolution(state, finding, commit_url)} |")


def comment_body(state, gate, notes=(), post=None, commit_url=None):
    """Return the state comment: the verdict, what the round reviewed, every posted finding, the round history,
    and the marker.

    `post` is the `post` section of the config. Its icon and its badge go on a line of their own above the
    verdict, so that nothing else in the comment is read as part of a URL. `commit_url`, the forge's URL prefix
    for a commit, links the head that verified a fix; without it the head is plain text.

    The issue table is there in every round, with the same columns: open findings first, then closed ones, each
    by severity. Only its rows change.
    """
    rounds, post = state["rounds"], post or {}
    images = [f'<img src="{post["iconUrl"]}" alt="" height="20">'] if post.get("iconUrl") else []
    images += [f"![]({post['badgeUrl']})"] if post.get("badgeUrl") else []
    verdict, alert = VERDICTS[gate["state"]]
    still_open = sorted((f for f in state["findings"] if f["state"] in OPEN_STATES),
                        key=lambda f: (SEVERITIES.index(f["severity"]), int(f["id"][1:])))
    unfinished = "This round did not finish: " if gate["blocking"] else ""
    lines = ([" ".join(images), ""] if images else []) + [f"## {TITLE}: {verdict}", ""]
    lines += [f"> [!{alert}]", f"> {headline(gate, still_open)}"]
    lines += [f"> - {unfinished}{reason}" for reason in gate["reasons"]]
    lines += [f"> - {detail}" for detail in gate.get("details", [])]
    spec = [note[len(SPEC_NOTE):] for note in notes if note.startswith(SPEC_NOTE)]
    did = "reviewed" if rounds[-1]["complete"] else "tried to review"
    words = scope(rounds, len(rounds) - 1)[1]
    overview = f"Round {rounds[-1]['n']} {words}." if rounds[-1]["kind"] == "skipped" else f"Round {rounds[-1]['n']} {did} {words}"
    overview += f" against {spec[0]}." if spec and not overview.endswith(".") else ("" if overview.endswith(".") else ".")
    lines += ["", overview, ""]
    others = [note for note in notes if not note.startswith(SPEC_NOTE)]
    lines += [f"- {note}" for note in others] + ([""] if others else [])
    findings = sorted(state["findings"], key=lambda f: (f["state"] not in OPEN_STATES, SEVERITIES.index(f["severity"]),
                                                       int(f["id"][1:])))
    lines += [ISSUE_TABLE] + [issue_row(state, f, commit_url) for f in findings] + [""]
    lines += ["<details><summary>Round history</summary>", ""]
    lines += [f"Rounds 1 to {rounds[0]['n'] - 1} are no longer kept.", ""] if rounds[0]["n"] > 1 else []
    lines += ["| Round | Review | Head | Result | Cost |", "|---|---|---|---|---|"]
    lines += [f"| {record['n']} | {scope(rounds, index)[0]} | `{record['head'][:7]}` | {result(record)} | "
              f"{money(record['cost'])} |" for index, record in enumerate(rounds)]
    lines += ["", "</details>", ""]
    return neutral("\n".join(lines)) + "\n" + encode(state) + "\n"
