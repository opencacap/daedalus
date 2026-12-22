---
name: setup
description: Configure or update Daedalus for the current repository, including Matt Pocock's engineering skills, code review, and optional session names for identified work items in Codex and Claude Code.
disable-model-invocation: true
---

# Set up the Daedalus team workflow

Run from the target repository. Read its instructions, including imports, the agent docs they reference, Git remotes, build and CI commands, plugin settings and stack manifests. Treat documented team choices as answers. Show a short list of missing or conflicting settings. On a rerun, keep working settings and user edits. If everything is configured, report that and stop.

## Configure Matt Pocock's skills

Calling this setup includes `mattpocock-skills:setup-matt-pocock-skills`. Do not ask whether to include it. Read its **installed** SKILL.md and use its adjacent templates for any missing configuration. When the host hides user-invoked skills from the model's list, locate `skills/engineering/setup-matt-pocock-skills/SKILL.md` in the active Matt plugin installation and follow it directly. If that dependency is missing, report how to install it using the Daedalus install guide and finish the independent steps.

Check whether the agent instructions already lead to the issue tracker, the domain layout and, when triage is installed, the five triage label mappings. Inline mappings, cross-repository glossaries, custom paths and canonical files imported by CLAUDE.md all count. Keep them where the team maintains them. For missing pieces, follow Matt's exploration, questions, draft and write sequence. Confirm the tracker on first setup, ask about labels only when triage is installed and the vocabulary is undecided, and ask about domain layout only when the repository presents a real choice. Preview new tracker labels with the draft. Honour the project's label creation policy. Never make the user run a second setup command to finish this step.

## Configure the repository

- Match stack plugins to the stack the repository actually uses. Preserve unrelated settings. Use the marketplace and dependency instructions in the Daedalus README for the chosen hosts. Claude Code has project settings; Codex plugin installs affect the user profile. Explain that scope when proposing a missing install.
- For code review, follow the installed `daedalus-core:setup` instructions. Do not replace a project's existing gates or standards. If the team wants review findings for a coverage target or missing tests, record the specific requirement it adopts in its existing repo standards, not a second copy of this plugin's rules. Without an explicit repo standard, the session's testing preferences are not a review gate.

### Session names

Configure one format for the main session across all skills. Use the team's supplied format. For a new setup, offer `{prefix}[#{parent}]#{id} {title}`, a custom format or an opt-out. Square brackets mark an optional segment. Show how the same ticket renders on its own and under a parent, using the project's identifiers.

Infer the prefix instead of asking for it, and show it in the rendered example so the user can correct it. Take the first that applies:

1. The tracker's project key, such as `OPS` for `OPS-17`.
2. A short code the repository already uses for itself in its docs, branch names or commit messages.
3. Three uppercase letters that suggest the repository's name, such as `PAY` for `payments-api`. Avoid the prefix of a sibling repository you can see.

Record that single choice in the tracker instructions linked from the repository's canonical agent instructions. When enabled, include the format with its literal prefix, and a pointer to `skills/setup/session-names.md` in the installed `daedalus-team-workflow` plugin.

On a rerun, reuse a repository-wide choice, including an opt-out. To migrate older per-skill instructions, use a map/child example as a parent/item example. If the team has already approved a common rule, replace the old naming instructions with it in the same edit. Otherwise preview the combined format and confirm it before broadening a previous opt-in or changing an opt-out. Preserve the workflow's claim and publication steps.

When naming is enabled, check the chosen hosts' prerequisites in [session-names.md](session-names.md). Show missing items alongside the proposed changes. After writing, verify the instruction links, plugin settings and rendered example. Report local files separately from user-level installs and remote tracker changes.
