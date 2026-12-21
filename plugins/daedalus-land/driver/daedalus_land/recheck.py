"""The recheck of known findings: which findings a round sends to `--recheck`, and what each result does.

For each finding, a fresh verifier of the code review says `fixed`, `open`, `refuted`, or `cannot tell`.
This module decides the finding's next state from that answer. Two verifiers that disagree on code nobody
changed are run-to-run variance, so such an answer never closes a finding.
"""
import re

from .gate import BLOCKING_SEVERITIES
from .state import LINE, OPEN_STATES

FILE_NAME = "recheck.json"
RESULTS = ("fixed", "open", "refuted", "cannot tell")
CITATION = re.compile(r"\s*`?(.+?):(\d+)(?:-(\d+))?")


def due(findings, files, disputes, resolved=()):
    """Return the findings a round rechecks: the open ones whose file is in the delta, that have a new dispute,
    or whose thread a person resolved since a verifier last saw them (`resolved`, by finding id)."""
    return [f for f in findings
            if f["state"] in OPEN_STATES and (f["file"] in files or f["id"] in disputes or f["id"] in resolved)]


def merged(*maps):
    """Return the union of delta regions: per file its HEAD line ranges, or None where any change can be anywhere."""
    out = {}
    for regions in maps:
        for path, ranges in regions.items():
            out[path] = None if ranges is None or (path in out and out[path] is None) else [*out.get(path, []), *ranges]
    return out


def entries(findings, disputes):
    """Return the `--recheck` findings file. A dispute travels with its finding, as an unverified claim."""
    return [
        {"id": f["id"], "file": f["file"], "line": f["line"], "code": f["code"], "claim": f["claim"], "rule": f["rule"],
         **({"dispute": disputes[f["id"]]} if f["id"] in disputes else {})}
        for f in findings
    ]


def results(report, findings):
    """Return the report's recheck entries by finding id, and the first of `findings` that has no valid one."""
    found = {
        entry.get("id"): entry for entry in report.get("recheck") or []
        if isinstance(entry, dict) and entry.get("result") in RESULTS
    }
    return found, next((f["id"] for f in findings if f["id"] not in found), None)


def cites_delta(citation, regions):
    """Say whether a verifier's citation (`<file>:<line> — ...`) points in or next to a hunk of the delta.

    `regions` gives the hunks of the delta patch per file, as HEAD line ranges. A hunk holds the context
    lines around its delta lines, which is what "next to" means here.
    """
    at = CITATION.match(str(citation or ""))
    if not at:
        return False
    path = next((path for path in regions if at[1] == path or at[1].endswith("/" + path)), None)
    if path is None:
        return False
    start, end = int(at[2]), int(at[3] or at[2])
    return regions[path] is None or any(low <= end and start <= high for low, high in regions[path])


def settle(finding, entry, dispute, unchanged, regions, reported_again, head):
    """Apply one recheck result to `finding`, and return the line it adds to the round report, or None.

    `dispute` is the reply that argues against the finding, if the round has one. `unchanged` says that the
    finding's code is at HEAD as it was. `regions` are the changes since a verifier or a review last saw the
    finding, which is this round's delta unless the finding sat out earlier rounds. `reported_again` says that
    this round's review found it again.
    """
    name, result = finding["id"], entry["result"]
    if result == "refuted" and dispute:
        # A serious finding never disappears through argument alone: a person confirms the dismissal.
        finding["state"] = "withdrawal proposed" if finding["severity"] in BLOCKING_SEVERITIES else "withdrawn"
        return f"{name}: refuted after a dispute, {finding['state']}"
    if result == "refuted":
        return f"{name}: recheck refuted without a dispute, kept open"
    if result == "fixed":
        if reported_again:
            return f"{name}: fixed claimed, but this round reported it again, kept open"
        if not dispute and unchanged and not cites_delta(entry.get("citation"), regions):
            return f"{name}: fixed claimed, no change in delta"
        finding["state"] = "fixed"
        return f"{name}: fixed at {head[:7]}"
    # A finding that is still there takes the verifier's current code and location as its anchor.
    if isinstance(entry.get("file"), str) and entry["file"] and LINE.fullmatch(str(entry.get("line"))):
        finding["file"], finding["line"] = entry["file"], str(entry["line"])
        finding["code"] = entry.get("code") or finding["code"]
    if finding["state"] != "withdrawal proposed" or dispute:
        finding["state"] = result
    return f"{name}: recheck cannot tell" if result == "cannot tell" else None
