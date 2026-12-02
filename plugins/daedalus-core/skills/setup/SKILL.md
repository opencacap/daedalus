---
name: setup
description: Configure or update Daedalus for the current repository, including Matt Pocock's engineering skills, code review, and optional Wayfinder session names in Codex and Claude Code.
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
- If the project uses Wayfinder, offer automatic session naming after a successful ticket claim. Ask once for the team's format or example unless the user already supplied it. Show one rendered example. Store the choice beside the repo's claim instructions, including an explicit opt-out if selected. Preserve literal prefixes, punctuation and the tracker's own identifiers. Teams own their format.
- When enabled, add this instruction beside the format: after the main session claims the child, render the name using the map, child and exact tracker title, then follow the installed `daedalus-core:setup` skill's `session-names.md`. Apply this only to the driving session. A rename error is reported separately and the claim remains valid. Do not rename while charting or on failed claims.
- Check the chosen hosts' prerequisites in [session-names.md](session-names.md) when naming is enabled. Show missing items alongside the proposed changes. After writing, verify the instruction links, plugin settings and rendered example. Report local files separately from user-level installs and remote tracker changes.
