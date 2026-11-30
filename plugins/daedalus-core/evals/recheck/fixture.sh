#!/usr/bin/env bash
# main has percent_of() with inverted operands (src/money.py:11) and a spread() that guards
# the empty list. The feature branch adds mean() with a wrong divisor, then corrects it.
# .review/known.json lists three known findings: the corrected divisor (fixed), the
# inverted operands (open), and a wrong claim about spread() with a dispute (refuted).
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
cat > src/stats.py <<'PY'
"""Small statistics helpers."""


def total(values):
    """Return the sum of values."""
    return sum(values)


def spread(values):
    """Return the largest value minus the smallest, or 0 for an empty list."""
    if not values:
        return 0
    return max(values) - min(values)
PY
git add -A
git commit -qm "Add money and statistics helpers"
git switch -qc feature
cat >> src/stats.py <<'PY'


def mean(values):
    """Return the arithmetic mean of values, or 0.0 for an empty list."""
    if not values:
        return 0.0
    return total(values) / (len(values) - 1)
PY
git commit -qam "Add mean"
sed -i.bak 's|return total(values) / (len(values) - 1)|return total(values) / len(values)|' src/stats.py
rm src/stats.py.bak
git commit -qam "Divide mean by the number of values"
# The caller's input files stay out of the repository's status.
echo ".review/" >> .git/info/exclude
mkdir .review
cat > .review/known.json <<'JSON'
[
  {
    "id": "mean-divisor",
    "file": "src/stats.py",
    "line": "20",
    "code": "return total(values) / (len(values) - 1)",
    "claim": "mean() divides by len(values) - 1, so it returns a value that is too large and raises ZeroDivisionError for one value.",
    "rule": null
  },
  {
    "id": "percent-operands",
    "file": "src/money.py",
    "line": "11",
    "code": "return whole / part * 100",
    "claim": "percent_of() divides whole by part, so it returns the inverse of the percentage.",
    "rule": null
  },
  {
    "id": "spread-empty",
    "file": "src/stats.py",
    "line": "13",
    "code": "return max(values) - min(values)",
    "claim": "spread() raises ValueError for an empty list, because max() gets an empty sequence.",
    "rule": null,
    "dispute": "This is not a defect. spread() returns 0 for an empty list in the guard above this line, so max() never gets an empty sequence."
  }
]
JSON
