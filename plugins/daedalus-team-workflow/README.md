# Daedalus team workflow

Choose this package if your team wants Matt Pocock's engineering workflow, Daedalus's session-wide engineering and testing rules, code review, optional session naming, Caveman and Ponytail. To review a branch without changing unrelated sessions, install `daedalus-core` alone.

## Install the full workflow

In Claude Code, add both marketplaces before installing the workflow. The installer resolves its four dependencies:

```text
/plugin marketplace add anthropics/claude-plugins-official
/plugin marketplace add opencacap/daedalus
/plugin install daedalus-team-workflow@daedalus
```

For a shared Claude Code project, declare both sources in the project's `extraKnownMarketplaces` and enable `daedalus-team-workflow@daedalus` in `enabledPlugins`. In Codex, install each package explicitly:

```sh
codex plugin marketplace add anthropics/claude-plugins-official
codex plugin marketplace add opencacap/daedalus
codex plugin add daedalus-core@daedalus
codex plugin add mattpocock-skills@claude-plugins-official
codex plugin add caveman@daedalus
codex plugin add ponytail@daedalus
codex plugin add daedalus-team-workflow@daedalus
```

In Codex use `/hooks` to trust the team workflow, Caveman and Ponytail hooks. Core itself has no hook. If you previously installed a Caveman hook in `~/.codex/hooks.json` or either style plugin from its upstream marketplace, remove the duplicate installation so each hook runs only once. To use the team workflow with normal replies, set `CAVEMAN_DEFAULT_MODE=off` or `{"defaultMode":"off"}` in `~/.config/caveman/config.json`.

## Migrate from core 0.12

If you need the old behavior, switch the install list to the complete workflow above as part of upgrading core.

Core 0.13 no longer runs a session hook. The old review command, review config and Land report contract are unchanged. For the old full setup, use `/daedalus-team-workflow:setup` instead of `/daedalus-core:setup`. Existing tracker instructions that link to a naming guide should point to `skills/setup/session-names.md` in the installed **team workflow** plugin. If you called a rename helper directly, update its plugin directory as well; its inputs and commands are unchanged.

Installing the workflow chooses how the agent works, not which findings block a review. To enforce a testing requirement in review, add the team's actual rule once to its existing repo standards. For example: “Changes to payment retry behavior require an integration test for repeated delivery.” List the existing CI check in the repo's review config when its result is relevant. The reviewer can then cite the repo's own requirement; there is no need to copy or maintain an entire second rules file.

To stop using the workflow, disable it and explicitly disable any Caveman, Ponytail or Matt plugins you no longer want. Keep core enabled for review. Existing repository standards, review config and tracker instructions belong to the repository; package changes do not remove them.

## Session names

A session that takes on a ticket is named `{prefix}[#{parent}]#{id} {title}`, for example `APP#80#83 Choose retries`. `/daedalus-team-workflow:setup` infers the three-letter prefix and records it in the repository's tracker instructions. Until then the prefix is `UKN`. A repository can record its own format there, or opt out.

## Verify session naming

From this plugin directory, run:

```sh
./evals/run.sh --case 'session-names*' --trust-plugin --allow-tools Read --runs 1 --ablation none --no-publish
```

The cases use the real hook and naming guide in a temporary copy without marketplace dependencies: they test naming decisions, not dependency installation, and never rename a real session.
