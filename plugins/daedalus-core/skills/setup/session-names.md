# Name the session after a successful Wayfinder claim

Use the format from the repository's tracker instructions. Without an enabled format, leave the current name alone. The helper receives the finished title and the host. It does not choose a tracker, fetch issues or infer a prefix.

Run the helper from the main session that made the claim. Resolve `scripts/rename_session.py` relative to this file in the active core plugin. Pass the title as one UTF-8 line on stdin. Use a structured subprocess input or pipe a serializer's rendered output to it. Keep tracker text out of shell source. Preserve the project working directory and the session ID supplied by the host.

| Host | Command to receive the rendered title on stdin | Prerequisite |
| --- | --- | --- |
| Codex | `python3 "$helper" codex` | Python 3.8+, `codex` with app-server `thread/name/set`, and `CODEX_THREAD_ID` |
| Claude Code | `python3 "$helper" claude` | A Python interpreter with `claude_agent_sdk.rename_session`, and `CLAUDE_CODE_SESSION_ID` |

For Claude Code, check the chosen interpreter with `python3 -c 'from claude_agent_sdk import rename_session'`. If it lacks the SDK and uv is available, provision the optional dependency in uv's isolated environment with `uv run --no-project --isolated --with claude-agent-sdk==0.2.189 python -c 'from claude_agent_sdk import rename_session'`. Use the same uv command prefix followed by `python "$helper" claude` at claim time. Keep this tooling out of application dependencies.

Codex reads the name back from the app-server. Claude Code persists the custom session title through the SDK. An already open sidebar may refresh later. If a prerequisite or the rename fails, surface the error and continue the claimed ticket.
