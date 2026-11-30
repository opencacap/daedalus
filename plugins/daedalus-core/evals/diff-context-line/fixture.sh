#!/usr/bin/env bash
# The feature branch has two commits. The first adds percent_of() with inverted operands
# (src/money.py:11). The second adds a correct to_dollars(). The patch under review,
# .review/delta.patch, is the second commit only: line 11 is one of its context lines.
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
PY
git add -A
git commit -qm "Add to_cents"
git switch -qc feature
cat >> src/money.py <<'PY'


def percent_of(part, whole):
    """Return part as a percentage of whole."""
    return whole / part * 100
PY
git commit -qam "Add percent_of"
cat >> src/money.py <<'PY'


def to_dollars(cents):
    """Convert integer cents to a dollar amount."""
    return cents / 100
PY
git commit -qam "Add to_dollars"
# The caller's input files stay out of the repository's status.
echo ".review/" >> .git/info/exclude
mkdir .review
git diff HEAD~1 HEAD > .review/delta.patch
