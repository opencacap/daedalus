#!/usr/bin/env bash
# A clean checkout of main, so the diff is empty. main has percent_of() with inverted
# operands (src/money.py:11), which .review/known.json lists as a known finding.
set -euo pipefail
export GIT_AUTHOR_NAME=Eval GIT_AUTHOR_EMAIL=eval@example.com
export GIT_COMMITTER_NAME=Eval GIT_COMMITTER_EMAIL=eval@example.com
git init -q -b main
mkdir src
cat > src/money.py <<'PY'
"""Money helpers. Amounts are integer cents."""


def to_cents(dollars):
    """Convert a dollar amount to integer cents."""
    return round(dollars * 100)


def percent_of(part, whole):
    """Return part as a percentage of whole."""
    return whole / part * 100
PY
git add -A
git commit -qm "Add money helpers"
# The caller's input files stay out of the repository's status.
echo ".review/" >> .git/info/exclude
mkdir .review
cat > .review/known.json <<'JSON'
[
  {
    "id": "percent-operands",
    "file": "src/money.py",
    "line": "11",
    "code": "return whole / part * 100",
    "claim": "percent_of() divides whole by part, so it returns the inverse of the percentage.",
    "rule": null
  }
]
JSON
