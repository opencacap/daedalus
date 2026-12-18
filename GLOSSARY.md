# Daedalus

Daedalus is a plugin marketplace for independently installable capabilities and an optional team workflow in Claude Code and Codex.

## Language

**Shared rules**:
The engineering rules loaded at session start when the team opts into `daedalus-team-workflow`. Installing a capability on its own does not activate them.
_Avoid_: core rules, daedalus rules, baseline

**Repo standards**:
A project's own documented conventions, such as its `CLAUDE.md`, `AGENTS.md`, coding standards, contributing guide, and ADRs. They win over the shared rules.
_Avoid_: project standards, project docs, documented standards

**Review config**:
A project's optional settings for code review: where specs live, which checks to run, which lenses are off, and which findings not to report.
_Avoid_: review policy, review settings

**Code review**:
One stateless review of a set of changes by `daedalus-core:code-review`. It reports findings on a diff, and it knows nothing about a pull request or about earlier runs.
_Avoid_: review run, AI review

**PR review**:
The review of one pull request or merge request over its whole life, which `daedalus-land` runs in review rounds on top of code review. It is done when the gate passes on the latest head.
_Avoid_: MR review, review loop, multi-round review

**Review round**:
One run of a PR review on one head of the pull request. It is a full round, a delta round, or skipped when nothing changed.
_Avoid_: iteration, pass, review run

**Full round**:
A review round on the whole diff of the pull request against its target branch. Round 1 is always a full round.
_Avoid_: full review, re-review

**Delta round**:
A review round on only what changed in the pull request's diff since the last reviewed head.
_Avoid_: incremental review, follow-up review, re-review

**Ruling**:
A decision on a finding that the pull request's author, or someone with write access, gives in a reply with a reason: `dismiss` (the finding is wrong), `accept` (correct, and the risk is accepted), or `defer` (correct, and handled later). "Fixed" is not a ruling. A reply that asks to reopen a finding ends its ruling. It is recorded beside the rulings, and it is not itself a ruling.
_Avoid_: verdict, resolution, waiver

**Dispute**:
A reply that argues that a finding is wrong without deciding anything. It sends the finding to a fresh recheck, which may withdraw it. It is not a ruling.
_Avoid_: rebuttal, objection, pushback

**Gate**:
The one status of a PR review for the pull request's latest head: `pass`, `blocked`, `incomplete`, or `pending`.
_Avoid_: verdict, approval, AI gate

**Blocking finding**:
A finding that keeps the gate from passing: it is posted, still open, at severity C or H, and has no ruling.
_Avoid_: blocker, must-fix

**State comment**:
The bot's comment with the current state marker. It shows the gate and the latest review round, and it carries everything a PR review remembers between rounds. Earlier round summaries keep their visible results but no state marker.
_Avoid_: summary comment, status comment, sticky comment

**Spec snapshot**:
The spec that a full round reviews against: the pull request's description, and copies of the spec repositories that the PR review config names, taken by the driver at a ref before the review. The review session reads the copies only, never the repositories.
_Avoid_: spec bundle, spec cache

**Held finding**:
A finding first reported outside a delta round's changes that matches no known finding. It is remembered without an id, and it is not posted, ruled on, or blocking until a later round's changes reach it.
_Avoid_: pending finding, hidden finding, deferred finding
