"""Set the calling session's display name from one line of standard input."""

import argparse
import asyncio
import json
import os
import sys


async def rename_codex(thread_id, title):
    server = await asyncio.create_subprocess_exec(
        'codex', 'app-server', '--stdio',
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
    )

    async def send(message):
        server.stdin.write((json.dumps(message) + '\n').encode())
        await server.stdin.drain()

    async def request(number, method, params):
        await send({'id': number, 'method': method, 'params': params})
        while line := await server.stdout.readline():
            message = json.loads(line)
            if message.get('id') == number:
                if 'error' in message:
                    raise RuntimeError(f"{method}: {message['error']['message']}")
                return message['result']
        raise RuntimeError(f'Codex disconnected during {method}')

    try:
        await request(1, 'initialize', {'clientInfo': {'name': 'daedalus', 'version': '1'}})
        await send({'method': 'initialized'})
        await request(2, 'thread/name/set', {'threadId': thread_id, 'name': title})
        result = await request(3, 'thread/read', {'threadId': thread_id, 'includeTurns': False})
        if result['thread'].get('name') != title:
            raise RuntimeError('Codex did not return the requested name')
    finally:
        server.stdin.close()
        try:
            await asyncio.wait_for(server.wait(), 2)
        except asyncio.TimeoutError:
            server.kill()
            await server.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('host', choices=('claude', 'codex'))
    host = parser.parse_args().host
    title = sys.stdin.read().rstrip('\r\n')
    if not title.strip() or '\n' in title or '\r' in title:
        parser.error('expected one nonblank line on stdin')
    variable = 'CODEX_THREAD_ID' if host == 'codex' else 'CLAUDE_CODE_SESSION_ID'
    session = os.environ.get(variable)
    if not session:
        parser.error(f'{variable} is missing in the calling session')
    if host == 'codex':
        asyncio.run(asyncio.wait_for(rename_codex(session, title), 20))
    else:
        from claude_agent_sdk import rename_session
        rename_session(session, title)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, ImportError, RuntimeError, asyncio.TimeoutError) as exc:
        sys.exit(f'Session rename failed: {exc or type(exc).__name__}')
