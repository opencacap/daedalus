# JSON report

With `--json`, the whole reply is one JSON object: no Markdown, no code fence, and no text before `{` or after `}`. It carries the same review as the Markdown report, decided by the rules of `report-template.md`: the tags, the three finding sections, the verdict, the verification status, and the scope gaps.

## Stopped

Every stop becomes this object, with the whole stop message as `reason`:

```json
{"version": 1, "status": "stopped", "reason": "Review stopped: base ref 'v9' does not resolve to a commit."}
```

With `--json` the review never asks a question. Where it would ask for the spec, it stops with `Review stopped: no spec found; pass --spec <path | issue | none>.`

## Reviewed

```json
{
  "version": 1,
  "status": "reviewed",
  "base": "<BASE SHA>",
  "mergeBase": "<merge-base SHA>",
  "head": "<HEAD SHA>",
  "verdict": {"value": "<BLOCKING | NOT BLOCKING>", "reason": "<reason>"},
  "verification": {"status": "<COMPLETE | INCOMPLETE>", "reasons": ["<verification gap>"]},
  "findings": [
    {
      "section": "<introduced | needs-human | pre-existing>",
      "tag": "<tag>",
      "lenses": ["<lens id>"],
      "file": "<file>",
      "line": "<line number, or start-end>",
      "severity": "<C | H | M | L>",
      "origin": "<introduced | pre-existing>",
      "verdict": "<CONFIRMED | UNCERTAIN>",
      "title": "<title>",
      "code": "<quoted code>",
      "claim": "<claim>",
      "failure": "<failure scenario>",
      "rule": "<cited rules>",
      "fix": "<suggested fix>",
      "citation": "<the verifier's citation>"
    }
  ],
  "recheck": [
    {
      "id": "<id>",
      "result": "<fixed | open | refuted | cannot tell>",
      "file": "<file>",
      "line": "<line number, or start-end>",
      "code": "<quoted code>",
      "citation": "<the recheck verifier's citation>"
    }
  ],
  "coverage": {
    "source": "<SPEC SOURCE>",
    "rows": [{"requirement": "<requirement>", "status": "<status>", "evidence": "<evidence>"}]
  },
  "checks": [{"command": "<command>", "status": "<PASS | FAIL | NOT RUN>", "output": "<output>", "reason": "<reason>"}],
  "lenses": {"run": ["<lens id>"], "skipped": [{"id": "<lens id>", "reason": "<skip reason>"}]},
  "counts": {
    "introduced": {"C": 0, "H": 0, "M": 0, "L": 0},
    "needs-human": {"C": 0, "H": 0, "M": 0, "L": 0},
    "pre-existing": {"C": 0, "H": 0, "M": 0, "L": 0},
    "dropped": {"suppressed": 0, "refuted": 0, "uncertain": 0}
  },
  "config": "<path>",
  "scope": {"files": 0, "uncommitted": false, "diff": "<patch file>"},
  "scopeGaps": ["<scope gap>"]
}
```

## Rules

- Keep every key, in this order. A list with nothing in it is `[]`. A line is a string, such as `"13"` or `"10-12"`. Escape strings as JSON requires: `\"`, `\\`, and `\n`.
- `verdict.reason` is the reason of the Markdown verdict line, word for word: `H1 is confirmed and introduced by this diff.`, for example, or `no confirmed C or H finding introduced by this diff.`, also in a recheck-only review.
- `verification.reasons` holds the verification gaps, one string each. It is `[]` when the status is `COMPLETE`.
- `findings` holds every reported finding, in report order: `introduced`, then `needs-human`, then `pre-existing`. `origin` and `verdict` come from the verifier. `rule` is `null` when the finding cites none. Refuted, suppressed, and dropped uncertain findings are not listed: `counts.dropped` counts them.
- `recheck` is `null` without `--recheck`. Otherwise it has one entry per known finding, in the order of the findings file, with the `file`, `line`, and `code` of the recheck verifier's `LOCATION` and `CODE` lines.
- `coverage` is `null` where the Markdown report says `No spec available.` Its `status` is the status of the coverage table, with `(unverified)` after it where the table has that. `rows` is `[]` when the spec lens returned no coverage table.
- `checks` is the string `"skipped"` with `--no-checks`, and `[]` when no check is configured. `output` is the failure lines of a `FAIL`, otherwise `null`. `reason` says why a check is `NOT RUN`, otherwise `null`.
- `counts` counts the listed findings by section and severity. `dropped.uncertain` counts the uncertain M and L findings.
- `config` is the review config's path, or `null` without one.
- `scope.files` is the number of changed files under review. `scope.diff` is the absolute path of the `--diff` patch file, or `null` without one.
