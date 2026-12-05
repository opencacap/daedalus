# Name the session for its primary work item

Only the main session sets its name. Read the repository's tracker instructions. If naming is off for the repository, keep the current name. Otherwise use the format enabled for this kind of work. A Wayfinder-specific format or opt-out takes precedence for claims and applies only to them. Without an applicable format, keep the current name.

## Choose the work item

Use the item the user asked the session to work on. Rename once its tracker entry or canonical project file (such as a numbered ADR) confirms its ID and exact title, or once a successful publish returns the ID for the item the session was creating.

| Work | When to set the name |
| --- | --- |
| Implement or triage one ticket, review one PR/MR, or work on another identified item | Use the selected item's ID and title. A backlog listing, an ambiguous reference or a batch of peers without a primary item keeps the current name. |
| Publish a spec (`to-spec`) | Use the published spec once it has an ID. A draft or failed publish keeps the current name. |
| Split or implement a spec (`to-tickets`, `implement-spec`) | Use the parent spec if it has an ID. Creating children, delegating tickets and opening an integration PR all belong to that spec. |
| Claim a Wayfinder ticket | Wait until the main session successfully claims the child. Use its ID and title with the map ID if the claim format calls for it. Charting and failed claims keep the current name. |

Keep the name while reading blockers, running a nested skill or delegating work. Subagents skip the rename. If the user explicitly switches the session to a different primary item, apply the rule again for that item.

## Render and apply the name

Preserve the repository's literal prefixes and punctuation. In the suggested `{id} · {title}` format, use the source's display reference, such as `#42` for a GitHub issue, `PR #91` for a GitHub pull request or `OPS-17` for Linear. Use the project's scoped reference when a local ticket number is unique only within its parent. Copy the title from the source verbatim. For example, `#80 / #83 · Choose the retry limit` uses a Wayfinder claim format of `{map} / {id} · {title}`.

Resolve `scripts/rename_session.py` relative to this file in the active core plugin. Pass the rendered title as one UTF-8 line on stdin. Use a structured subprocess input or pipe a serializer's rendered output to it. Keep tracker text out of shell source. Preserve the project working directory and the session ID supplied by the host.

| Host | Command to receive the rendered title on stdin | Prerequisite |
| --- | --- | --- |
| Codex | `python3 "$helper" codex` | Python 3.8+, `codex` with app-server `thread/name/set`, and `CODEX_THREAD_ID` |
| Claude Code | `python3 "$helper" claude` | A Python interpreter with `claude_agent_sdk.rename_session`, and `CLAUDE_CODE_SESSION_ID` |

For Claude Code, check the chosen interpreter with `python3 -c 'from claude_agent_sdk import rename_session'`. If it lacks the SDK and uv is available, provision the optional dependency in uv's isolated environment with `uv run --no-project --isolated --with claude-agent-sdk==0.2.189 python -c 'from claude_agent_sdk import rename_session'`. Use the same uv command prefix followed by `python "$helper" claude` when naming a session. Keep this tooling out of application dependencies.

Codex reads the name back from the app-server. Claude Code persists the custom session title through the SDK. An already open sidebar may refresh later. If a prerequisite or the rename fails, report the error separately and continue the work. A successful ticket claim remains valid.
