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


def comment_body(state, gate, notes=(), post=None):
    """Return the state comment: the gate summary, the latest round, the round history, and the marker.

    `post` is the `post` section of the config. Its icon and its badge go on a line of their own above the
    summary, so that nothing else in the comment is read as part of a URL.
    """
    rounds, post = state["rounds"], post or {}
    images = [f'<img src="{post["iconUrl"]}" alt="" height="20">'] if post.get("iconUrl") else []
    images += [f"![]({post['badgeUrl']})"] if post.get("badgeUrl") else []
    lines = ([" ".join(images), ""] if images else []) + [f"## PR review: {gate['summary']}", ""]
    lines += [round_line(rounds[-1], state["findings"]), ""]
    lines += [f"- {note}" for note in notes] + ([""] if notes else [])
    lines += ["<details><summary>Round history</summary>", ""]
    lines += [f"- Rounds 1 to {rounds[0]['n'] - 1} are no longer kept."] if rounds[0]["n"] > 1 else []
    lines += [f"- {round_line(record, state['findings'])}" for record in rounds]
    lines += ["", "</details>", ""]
    return neutral("\n".join(lines)) + "\n" + encode(state) + "\n"
