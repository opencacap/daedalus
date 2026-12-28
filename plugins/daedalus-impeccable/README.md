# Daedalus Impeccable

Opt-in packaging of [Impeccable 4.13.21](https://github.com/pbakaus/impeccable/tree/2160106898cabc7f9ba307d0dc02f1facd055cd2),
vendored from its `plugin/` distribution. One skill exposes 24 design commands,
including `shape`, `critique`, `audit`, `bolder`, `typeset`, and `live`.
The package includes its reference library, five agent definitions, launcher,
engine checksums, browser helper assets, and detector hooks.

## Install and invoke

After adding the Daedalus marketplace as described in the [root README](../../README.md), install in Claude Code:

```text
/plugin install daedalus-impeccable@daedalus
/daedalus-impeccable:impeccable critique the checkout flow
```

In Codex:

```text
codex plugin add daedalus-impeccable@daedalus
```

Select this plugin's `impeccable` skill. Trust its hooks through `/hooks`, again
after hook updates. Hooks run at session start, after edits (including
`apply_patch`), and at turn end. Do not also install upstream project/global hooks.
No other Daedalus plugin requires this one.

Use Impeccable as the design workflow when selected, instead of running the
Anthropic `frontend-design` workflow too. Follow the user's brief and the
project's engineering and review conventions.

## Runtime and host compatibility

The bundled launcher downloads engine 0.1.56, the version in `scripts/VERSION` from GitHub
releases on first use if an engine is not already available. It checks downloaded
binaries against `engine-checksums.txt`. No Node runtime is required. The download
needs network access and a writable cache (normally `~/.impeccable`; set
`IMPECCABLE_HOME` for another location). Upstream also accepts an explicitly
configured `IMPECCABLE_BIN` or an installed engine; use the pinned version when
reproducing a result. Browser workflows need a supported browser; screenshots
and generated imagery depend on the tools available in the host.

The skill resolves its own absolute directory instead of relying on Claude-only
environment variables. Claude Code loads custom agents from `agents/`. Hosts
without registered custom agents use general subagents given those files, or
the supplied sequential fallback instructions when no subagents exist.

The detector runs locally. Other commands may make network requests: upstream
version checks, design-direction selection at `impeccable.style`, font/asset
retrieval, and optional image generation. See the upstream
[runtime disclosure](https://github.com/pbakaus/impeccable/blob/2160106898cabc7f9ba307d0dc02f1facd055cd2/docs/openai-plugin-submission.md).
Do not describe the complete workflow as offline.

## Local adaptations

- Both launchers force `IMPECCABLE_LIVE_COPY_AGENT=chat`, preserving explicit
  `off`, `none`, `0`, or `false`. Live Apply waits for the chat agent instead of
  spawning a fallback CLI with sandbox/approvals disabled. Use the bundled
  launcher for every command; a separately started upstream live server does
  not inherit this policy. Stop an existing server and restart through this
  launcher before using Apply.
- The hook detects Claude/Codex from the event instead of forcing VS Code, and
  its edit matcher includes Codex's `apply_patch`.
- Manage installation and updates through Daedalus. Upstream hook-install,
  pin/unpin, and self-update commands assume a different installation layout.
  Do not invoke them against this vendored package.

This package retains the upstream Apache-2.0 license and NOTICE. Revision and
update guidance are in [the source record](../../docs/upstream-skills.md).
