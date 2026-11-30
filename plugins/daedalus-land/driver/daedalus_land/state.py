"""The PR review state: its shape, and how it travels inside the state comment.

The state lives in one hidden marker of the bot's state comment, as gzipped, base64 JSON. This module
owns the shape and the encoding. Reading and writing the comment on a forge belongs to the forge adapters.
"""
import base64
import gzip
import json
import re
import zlib
from pathlib import Path

from .gitio import Stop

VERSION = 1
STATE_MARKER = "<!-- daedalus-land:state"
# The marker counts only as the last thing in the comment, where the driver writes it.
MARKER = re.compile(r"<!-- daedalus-land:state v1 ([A-Za-z0-9+/=]+) -->\s*\Z")
OPEN_STATES = ("open", "cannot tell", "withdrawal proposed")
CLOSED_STATES = ("fixed", "code removed", "withdrawn", "dismiss", "accept", "defer")
# provisional: the longest state comment, in characters, under GitHub's 65,536. A forge adapter passes its own limit.
STATE_LIMIT = 60000
ID_ROOM_CHARS = 160  # provisional: what the comment ids of one posted finding add to the state comment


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

    `body(state)` renders the state comment. Returns the number of held findings dropped, and whether the
    comment fits now. A posted finding is never dropped: a caller makes the round incomplete instead.
    """
    dropped = 0
    while state["held"] and len(body(state)) > limit:
        state["held"].remove(min(state["held"], key=lambda item: item["firstRound"]))
        dropped += 1
    return dropped, len(body(state)) <= limit


def money(usd):
    return f"${usd:.2f}"


def round_line(record, findings):
    """One line for a round: what it reviewed, what it posted, what it left outside, and its cost."""
    severity = {f["id"]: f["severity"] for f in findings}
    head = record["head"][:7]
    if record["kind"] == "skipped":
        return f"Round {record['n']} (skipped at {head}): no new changes."
    line = f"Round {record['n']} ({record['kind']} round at {head}): "
    if record["complete"]:
        posted = record["posted"]
        line += f"{len(posted)} new finding{'' if len(posted) == 1 else 's'}"
        line += f" ({', '.join(f'{i} {severity[i]}' for i in posted)})." if posted else "."
    else:
        line += "incomplete."
    outside = record["outside"]
    count = outside["known"] + outside["new"]
    if count:
        line += f" {count} outside this round: {outside['known']} known ({outside['held']} held),"
        line += f" {outside['new']} new, not posted."
    return f"{line} Cost: {money(record['cost'])} (estimate)."


def comment_body(state, gate, notes=()):
    """Return the state comment: the gate summary, the latest round, the round history, and the marker."""
    rounds = state["rounds"]
    lines = [f"## PR review: {gate['summary']}", ""]
    lines += [round_line(rounds[-1], state["findings"]), ""]
    lines += [f"- {note}" for note in notes] + ([""] if notes else [])
    lines += ["<details><summary>Round history</summary>", ""]
    lines += [f"- {round_line(record, state['findings'])}" for record in rounds]
    lines += ["", "</details>", ""]
    return neutral("\n".join(lines)) + "\n" + encode(state) + "\n"
