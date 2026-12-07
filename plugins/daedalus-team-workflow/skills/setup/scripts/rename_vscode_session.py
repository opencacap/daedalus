# /// script
# requires-python = ">=3.9"
# dependencies = ["websockets==15.0.1"]
# ///
"""Rename one local VS Code editor session using its Agent Host Protocol URI."""

import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
from urllib.parse import urlencode
from uuid import uuid4


def code_json(*args):
    # Both commands return machine-readable JSON. The endpoint inventory contains
    # connection tokens: never inherit stdout/stderr or include either in errors.
    result = subprocess.run(
        ["code", "agent", *args, "--log", "off"], capture_output=True, timeout=10,
    )
    if result.returncode:
        raise RuntimeError(f"code agent {args[0]} failed (exit {result.returncode})")
    return json.loads(result.stdout)


def locate(session):
    matches = [
        (entry["host"], item["title"])
        for entry in code_json("ps", "--json")
        for item in entry["sessions"] if item["resource"] == session
    ]
    if len(matches) != 1 or matches[0][0]["type"] != "editor":
        raise RuntimeError("Expected exactly one local editor hosting the current session")
    return matches[0]


def socket_endpoint(host):
    for entry in code_json("endpoints")["endpoints"]:
        if all(entry[key] == host[key] for key in ("type", "pid", "instanceId")):
            endpoint = entry["endpoint"]
            if endpoint["type"] == "socket" and endpoint["path"] == host["address"]:
                return endpoint["path"], entry["connectionToken"]
    raise RuntimeError("The editor's local socket changed or is no longer available")


async def set_title(ws, session, title):
    client_id = str(uuid4())
    await ws.send(json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"channel": "ahp-root://", "protocolVersions": ["1.0.0"],
                   "clientId": client_id, "initialSubscriptions": [session]},
    }))
    while True:
        message = json.loads(await ws.recv())
        if message.get("id") == 1:
            break
    if not any(s["resource"] == session for s in message.get("result", {}).get("snapshots", [])):
        raise RuntimeError("The editor did not subscribe to the requested session")

    action = {"type": "session/titleChanged", "title": title}
    await ws.send(json.dumps({
        "jsonrpc": "2.0", "method": "dispatchAction",
        "params": {"channel": session, "clientSeq": 1, "action": action},
    }))
    while True:
        message = json.loads(await ws.recv())
        event = message.get("params", {})
        if (message.get("method") == "action" and event.get("channel") == session
                and event.get("origin") == {"clientId": client_id, "clientSeq": 1}):
            if event.get("rejectionReason") or event.get("action") != action:
                raise RuntimeError("The editor rejected the session rename")
            return


async def dispatch_title(path, token, session, title):
    from websockets.asyncio.client import unix_connect
    from websockets.exceptions import WebSocketException

    uri = "ws://localhost/?" + urlencode({"tkn": token})
    try:
        async with unix_connect(path, uri=uri, open_timeout=5, close_timeout=1) as ws:
            await set_title(ws, session, title)
    except WebSocketException as exc:
        raise RuntimeError(f"Editor connection failed ({type(exc).__name__})") from None


def rename(session, title):
    host, old_title = locate(session)
    if old_title == title:
        return
    path, token = socket_endpoint(host)
    asyncio.run(asyncio.wait_for(dispatch_title(path, token, session, title), 15))
    verified_host, actual = locate(session)
    if verified_host != host or actual != title:
        raise RuntimeError("VS Code did not return the requested session title")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", help="The session URI from get_current_session, not CODEX_THREAD_ID")
    args = parser.parse_args()
    if os.name != "posix":
        parser.error("this helper supports local macOS and Linux editor sockets")
    if not re.fullmatch(r"ahp-session:/[a-zA-Z0-9-]+", args.session):
        parser.error("expected an ahp-session:/ URI for the current main session")
    title = sys.stdin.read().rstrip("\r\n")
    if not title.strip() or "\n" in title or "\r" in title:
        parser.error("expected one nonblank line on stdin")
    rename(args.session, title)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, ImportError, RuntimeError,
            subprocess.TimeoutExpired, asyncio.TimeoutError) as exc:
        sys.exit(f"Session rename failed: {exc or type(exc).__name__}")
