---
name: setup
description: Configure which specs and read-only checks Daedalus code review should use for this repository.
disable-model-invocation: true
---

# Set up code review

Read the repository's existing agent instructions and their imports, review config, and test and CI commands. Preserve existing settings. If the defaults meet the team's needs, no configuration files or other plugins are required.

For missing settings, use the [review config format](../code-review/references/review-config.md). Derive spec sources and read-only check commands from the project. Show proposed changes, link the config from the repository's canonical agent instructions, and verify each path or command against the project. Do not change the team's test policy, issue tracker, or session names.

Teams migrating the full pre-0.13 workflow can install `daedalus-team-workflow` and use its `setup` skill instead. It includes this review setup.
