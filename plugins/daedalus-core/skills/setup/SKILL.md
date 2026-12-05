---
name: setup
description: Configure or update Daedalus for the current repository, including Matt Pocock's engineering skills, code review, and optional session names for identified work items in Codex and Claude Code.
disable-model-invocation: true
---

# Set up Daedalus for a repository

Run from the target repository. Read its instructions, including imports, the agent docs they reference, Git remotes, build and CI commands, plugin settings and stack manifests. Treat documented team choices as answers. Show a short list of missing or conflicting settings. On a rerun, keep working settings and user edits. If everything is configured, report that and stop.

## Configure Matt Pocock's skills

Calling this setup includes `mattpocock-skills:setup-matt-pocock-skills`. Do not ask whether to include it. Read its **installed** SKILL.md and use its adjacent templates for any missing configuration. When the host hides user-invoked skills from the model's list, locate `skills/engineering/setup-matt-pocock-skills/SKILL.md` in the active Matt plugin installation and follow it directly. If that dependency is missing, report how to install it using the Daedalus install guide and finish the independent steps.

Check whether the agent instructions already lead to the issue tracker, the domain layout and, when triage is installed, the five triage label mappings. Inline mappings, cross-repository glossaries, custom paths and canonical files imported by CLAUDE.md all count. Keep them where the team maintains them. For missing pieces, follow Matt's exploration, questions, draft and write sequence. Confirm the tracker on first setup, ask about labels only when triage is installed and the vocabulary is undecided, and ask about domain layout only when the repository presents a real choice. Preview new tracker labels with the draft. Honour the project's label creation policy. Never make the user run a second setup command to finish this step.

## Configure the repository

- Match stack plugins to the stack the repository actually uses. Preserve unrelated settings. Use the marketplace and dependency instructions in the Daedalus README for the chosen hosts. Claude Code has project settings; Codex plugin installs affect the user profile. Explain that scope when proposing a missing install.
- For code review, follow the installed core skill's `skills/code-review/references/review-config.md`. Link the review config from the canonical agent instructions. Derive spec sources and read-only check commands from the project. Keep existing gates and docs.

### Session names

Offer automatic naming for work on an issue, spec, PR/MR or another item whose tracker entry or canonical project file supplies a stable ID and title. When the repo has no recorded choice, ask once whether to use `{id} · {title}`, use a custom format, or leave naming off. Preview a rendered example with the project's own identifiers, such as `#42 · Retry failed deliveries` on GitHub. Use any format the team already supplied.

If the repo uses Wayfinder and naming for claims is undecided, include `{map} / {id} · {title}` for successful claims in the same preview. Record the choice and its scope in the tracker instructions linked from the repository's canonical agent instructions. For an opt-out, record where naming is off. When enabled, record the format and direct the main session to follow `skills/setup/session-names.md` in the installed `daedalus-core` plugin.

On a rerun, keep existing formats, scope and opt-outs. A legacy Wayfinder-only choice still applies to claims. If the choice for other work is missing, offer it separately and save the answer beside the existing choice. A repository-wide opt-out already covers both.

When naming is enabled, check the chosen hosts' prerequisites in [session-names.md](session-names.md). Show missing items alongside the proposed changes. After writing, verify the instruction links, plugin settings and rendered example. Report local files separately from user-level installs and remote tracker changes.
