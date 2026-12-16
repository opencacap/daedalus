---
name: review
description: Run one daedalus-land PR review round on a pull request or merge request. Round 1 reviews the whole PR, later rounds review only what changed since the last reviewed head, and the result is one gate. Use when asked to review a PR or MR in rounds, to preview a round with a dry run, or with /loop to keep a PR reviewed.
argument-hint: "[PR or MR URL] [--dry-run <dir>] [--state-file <path> --target <ref>] [--full] [--budget <usd>] [--path workflow|skill] [--spec <path | issue | none>]"
---

# PR review round

You run the `daedalus-land` driver for one review round and report what it printed. The driver does the whole round: it decides the round kind, calls the code review, assigns finding ids, and computes the gate. You never review code yourself here, and you never edit a state file or a dry-run directory.

Arguments: `$ARGUMENTS`

## 1. Build the command

The driver is `${CLAUDE_SKILL_DIR}/../../driver/land.py`. If your host does not expand `${CLAUDE_SKILL_DIR}`, it is `driver/land.py` in the plugin that holds this skill.

Pass the arguments through as they are. When the request is in plain language, map it to flags, and say which command you ran:

| The person asks for | Flag |
| --- | --- |
| a preview, or "do not post" | `--dry-run <dir>`. With no directory named, use a new directory outside the repository, so that the checkout stays clean. |
| a full round, "review everything again" | `--full` |
| more budget for this round | `--budget <usd>` |
| the skill path, or "no workflow" | `--path skill` |
| a spec for a full round | `--spec <path, issue reference, or none>` |

With a GitHub pull request URL or a GitLab merge request URL, the driver reads the PR, posts the round with the credential that the repository's config names, and sets the status check. With `--dry-run <dir>` it reads the PR and writes nothing to the forge. Never pass a token, and never set one in the environment: when the driver says that no credential is configured, relay that.

Without a URL, the driver runs only as a dry run from a state file: `--dry-run <dir> --state-file <path> --target <target branch>`. For the next round of the same PR, the state file is `state.json` in the previous round's dry-run directory.

## 2. Run it

Run one command from the repository root, with your shell tool's longest timeout:

```text
python3 -B "${CLAUDE_SKILL_DIR}/../../driver/land.py" <arguments>
```

A round can take several minutes. If your shell tool cannot wait that long, run the command in the background and wait for it to end. Never run it twice for one request: a second run is a second round.

## 3. Report

- **Exit status 0:** the round ran. Reply with the driver's first line, which is the round and the gate (`pass`, `blocked`, or `incomplete`, with the reasons), and its second line: the link to the state comment, the dry-run directory, or that only the status check was set because no round has completed yet. Name the directory's files when the person asked for a preview: `payload.json`, `state-comment.md`, `state.json`, `gate.json`, `round.json`.
- **Exit status 1:** the round ran and was not posted, or not in full. Reply with the driver's message, which follows `land.py:`.
- **Exit status 2:** the round could not start. Reply with the driver's message, which follows `land.py:`.

Do not retry an `incomplete` round by yourself, do not raise the budget unless the person asks, and do not offer to fix findings.
