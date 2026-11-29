"""Verify that browser checks do not leave dev-server children behind."""

import os
from pathlib import Path
import shlex
import socket
import subprocess
import sys
import tempfile
import time
import unittest


HELPER = (Path(__file__).resolve().parents[1] /
          'plugins/daedalus-frontend/skills/webapp-testing/scripts/with_server.py')


@unittest.skipUnless(os.name == 'posix', 'POSIX process-group cleanup')
class WebappServerTest(unittest.TestCase):
    def test_cleans_up_child_after_success_and_failed_check(self):
        for check_exit in [0, 9]:
            with self.subTest(check_exit=check_exit), tempfile.TemporaryDirectory() as directory:
                with socket.socket() as listener:
                    listener.bind(('127.0.0.1', 0))
                    port = listener.getsockname()[1]
                server = Path(directory) / 'server.py'
                server.write_text(
                    'import socket, sys, time\n'
                    's = socket.socket()\n'
                    "s.bind(('127.0.0.1', int(sys.argv[1])))\n"
                    's.listen()\n'
                    "print('x' * 200000, flush=True)\n"
                    'while True:\n'
                    '    c, _ = s.accept()\n'
                    '    c.sendall(b"ready")\n'
                    '    c.close()\n'
                )
                # A shell with a background child reproduces npm/shell process trees.
                command = f'{shlex.quote(sys.executable)} {shlex.quote(str(server))} {port} & wait'
                check = (f"import socket, sys; s=socket.create_connection(('127.0.0.1', {port}), 3); "
                         f"assert s.recv(5) == b'ready'; sys.exit({check_exit})")
                result = subprocess.run([sys.executable, str(HELPER), '--server', command,
                    '--port', str(port), '--timeout', '5', '--', sys.executable, '-c', check],
                    capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, check_exit, result.stderr)
                # The child's socket must close even if the shell exits first.
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    with socket.socket() as probe:
                        probe.settimeout(0.1)
                        if probe.connect_ex(('127.0.0.1', port)) != 0:
                            break
                    time.sleep(0.05)
                else:
                    self.fail('Dev-server child still listens after helper exit')

    def test_server_startup_failure_does_not_run_check(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / 'ran'
            with socket.socket() as listener:
                listener.bind(('127.0.0.1', 0))
                port = listener.getsockname()[1]
            result = subprocess.run([sys.executable, str(HELPER), '--server', 'exit 3',
                '--port', str(port), '--timeout', '1', '--', sys.executable, '-c',
                f'from pathlib import Path; Path({str(marker)!r}).touch()'],
                capture_output=True, text=True, timeout=10)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(marker.exists())


if __name__ == '__main__':
    unittest.main()
