"""The gate: one status for the PR's latest head, decided from daedalus-land's own finding states.

Core's `Verdict:` line is never read. Order: `blocked`, then `incomplete`, then `pass`.
"""
from .state import OPEN_STATES

BLOCKING_SEVERITIES = ("C", "H")
RULED = {"accept": "accepted", "defer": "deferred", "dismiss": "dismissed"}


def listed(findings):
    return ", ".join(f"{f['id']} {f['severity']}" for f in findings)


def ruled(findings, rulings):
    """Return the summary's part on rulings: who cleared each C or H finding, and why. The latest ruling counts."""
    latest = {ruling["findingId"]: ruling for ruling in rulings}
    return "".join(
        f"; {f['id']} ({f['severity']}) {RULED[f['state']]} by {latest[f['id']]['user']}: {latest[f['id']]['reason']}"
        for f in findings
        if f["severity"] in BLOCKING_SEVERITIES and f["state"] in RULED and latest.get(f["id"], {}).get("kind") == f["state"])


def decide(findings, reasons, head, rulings=()):
    """Return the gate for `head`. `findings` are the posted findings; `reasons` say why the round is incomplete.

    A ruling closes its finding, so a ruled C or H finding does not block, and the summary names who ruled.
    """
    still_open = [f for f in findings if f["state"] in OPEN_STATES]
    blocking = [f for f in still_open if f["severity"] in BLOCKING_SEVERITIES]
    if blocking:
        state, summary = "blocked", f"blocked: {len(blocking)} blocking ({listed(blocking)})"
        if reasons:
            summary += f"; round incomplete: {'; '.join(reasons)}"
    elif reasons:
        state, summary = "incomplete", f"incomplete: {'; '.join(reasons)}"
    else:
        state, summary = "pass", f"pass: 0 blocking, {len(still_open)} non-blocking open"
        if still_open:
            summary += f" ({listed(still_open)})"
    return {
        "state": state,
        "head": head,
        "summary": summary + ruled(findings, rulings),
        "blocking": [f["id"] for f in blocking],
        "reasons": list(reasons),
    }
