"""The runner interface: every model step of a round goes through one function.

    run(step, model, budget, schema, prompt, workflow=False) -> {"json", "cost", "error", "detail", "denials"}

`step` is `review`, `judge`, or `classify`. `budget` is the round budget that is left, in USD. `schema` is
a JSON schema for the reply, or None when the step's reply is a `daedalus-core:code-review --json` report.
`error` is None or one of ERROR_KINDS, and `detail` explains it. `cost` is always the call's cost in USD.
"""
import json
from pathlib import Path

from .gitio import Stop

ERROR_KINDS = ("budget", "usage-limit", "overload", "refused", "failed")


def result(reply=None, cost=0.0, error=None, detail=None, denials=()):
    return {"json": reply, "cost": cost, "error": error, "detail": detail, "denials": list(denials)}


def replay_runner(path):
    """Return a fake runner that replays the recorded results in the JSON array at `path`, in order."""
    recorded = json.loads(Path(path).read_text(encoding="utf-8"))

    def run(step, model, budget, schema, prompt, workflow=False):
        if not recorded:
            raise Stop(f"replay file {path} has no recorded result left for this {step} call")
        entry = recorded.pop(0)
        return result(entry.get("json"), entry.get("cost", 0.0), entry.get("error"), entry.get("detail"))

    return run
