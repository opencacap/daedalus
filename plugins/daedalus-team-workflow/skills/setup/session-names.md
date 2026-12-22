# Name the session for its primary work item

Only the main session sets its name. Use the single format recorded in the repository's tracker instructions for every skill. If they record no format, use the default format below with the prefix `UKN`. If they opt out, keep the current name.

## Choose the work item

Use the item the user asked the session to work on. Read its ID and exact title from its tracker entry or canonical project file. When creating an item or acquiring it through a claim, wait for publication or claim to succeed. A backlog listing, a failed claim or a batch of peers without a primary item leaves the current name alone.

Keep the same primary item while reading blockers, creating or delegating children, or opening an integration PR. If the user explicitly switches to another item, apply the rule again to that item.

## Render and apply the name

The default format is `{prefix}[#{parent}]#{id} {title}`; square brackets mark an optional segment. With the prefix `APP`, ticket 83 is `APP#83 Choose retries` on its own and `APP#80#83 Choose retries` under item 80. Implementing, triaging or claiming that child produces the same name.

`UKN` means that the repository has not recorded a prefix. Do not guess another one while naming a session; `setup` infers and records it.

If the format includes a parent, resolve the item's direct parent from the tracker relationship or the project's documented parent field. Include the optional segment, with its separator, when that parent exists. Omit the entire segment when the source confirms the item is standalone. Mentions, blockers and linked PRs alone do not establish parentage. If the lookup fails, leave the name alone and continue the work.

Use the owning repository's prefix and copy the item's exact title. In the default format, an ID is the tracker's reference without a leading `#`, such as `83` or `OPS-17`. When the recorded prefix is the tracker's own project key, use the number alone: `OPS#17`, not `OPS#OPS-17`.

Choose the helper for the surface that displays the name, not just the model provider. Set `$scripts` to the `scripts/` directory beside this guide and `$helper` to its `rename_session.py`. Pass the rendered title as one UTF-8 line on stdin. Use a structured subprocess input or pipe a serializer's rendered output to it. Keep tracker text out of shell source. Preserve the project working directory and the session ID supplied by the host.

| Host | Command to receive the rendered title on stdin | Prerequisite |
| --- | --- | --- |
| Local VS Code Agent Host (macOS/Linux) | `uv run --script "$scripts/rename_vscode_session.py" "$session_uri"` | VS Code CLI with `code agent ps --json` and `code agent endpoints`; uv (or Python 3.9+ with websockets 15.0.1) |
| Codex outside VS Code Agent Host | `python3 "$helper" codex` | Python 3.8+, `codex` with app-server `thread/name/set`, and `CODEX_THREAD_ID` |
| Claude Code | `python3 "$helper" claude` | A Python interpreter with `claude_agent_sdk.rename_session`, and `CLAUDE_CODE_SESSION_ID` |

For VS Code Agent Host, get the current main session’s exact `ahp-session:/…` URI from `get_current_session` (the `session` field, not `openLink`). Use the VS Code row even if the provider is Codex or Claude. Do not derive this URI from a provider thread ID, the workspace path, the title or the first session in a list.

The helper locates the editor, authenticates to its local socket, dispatches the [AHP title action](https://github.com/microsoft/agent-host-protocol/blob/main/types/channels-session/actions.ts), and checks the title in the editor’s session catalog. Keep discovery inside the helper: the endpoint inventory contains connection credentials. With websockets already installed, run the same script with Python instead of uv. If the URI or local transport is unavailable, report that the editor title was not changed. Do not use desktop automation or treat a provider-only rename as success.

For Claude Code, check the chosen interpreter with `python3 -c 'from claude_agent_sdk import rename_session'`. If it lacks the SDK and uv is available, provision the optional dependency in uv's isolated environment with `uv run --no-project --isolated --with claude-agent-sdk==0.2.189 python -c 'from claude_agent_sdk import rename_session'`. Use the same uv command prefix followed by `python "$helper" claude` when naming a session. Keep this tooling out of application dependencies.

Codex reads the name back from the app-server. Claude Code persists the custom session title through the SDK. An already open sidebar may refresh later. If a prerequisite or the rename fails, report the error separately and continue the work.
