"""The gate: one status for the PR's latest head, decided from daedalus-land's own finding states.

Core's `Verdict:` line is never read. Order: `blocked`, then `incomplete`, then `pass`.
"""
from .state import OPEN_STATES

BLOCKING_SEVERITIES = ("C", "H")


def listed(findings):
    return ", ".join(f"{f['id']} {f['severity']}" for f in findings)


def decide(findings, reasons, head):
    """Return the gate for `head`. `findings` are the posted findings; `reasons` say why the round is incomplete."""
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
        "summary": summary,
        "blocking": [f["id"] for f in blocking],
        "reasons": list(reasons),
    }
