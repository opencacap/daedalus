"""The forge credential: read only from where the config points, and never from anywhere else.

The config holds a reference to a secret, never the secret: `env:<NAME>`, `file:<path>`, or
`keychain:<name>` (macOS). The driver does not look at `gh`, `GH_TOKEN`, `GITHUB_TOKEN`, or a git credential
helper. No function here puts a secret in an error message.
"""
import base64
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from .gitio import Stop

REFERENCE = re.compile(r"(env|file|keychain):(\S.*)")
JWT_SECONDS = 540  # GitHub takes at most 10 minutes; the token is used at once
TOOL_TIMEOUT_SECONDS = 30


def resolve(reference, key):
    """Return the secret that the config value at `key` refers to."""
    found = REFERENCE.fullmatch(reference) if isinstance(reference, str) else None
    if not found:
        # The value may be a secret that someone pasted into the config, so it is not shown.
        raise Stop(f"{key} must be env:<NAME>, file:<path>, or keychain:<name>; a secret is never written in the config")
    kind, name = found.groups()
    if kind == "env":
        value = os.environ.get(name)
        if value is None:
            raise Stop(f"{key}: the environment variable {name} is not set")
    elif kind == "file":
        try:
            value = Path(name).expanduser().read_text(encoding="utf-8")
        except (OSError, ValueError) as error:
            raise Stop(f"{key}: cannot read {name}: {getattr(error, 'strerror', None) or 'not text'}") from None
    elif sys.platform != "darwin":
        raise Stop(f"{key}: a keychain: reference works on macOS only; use env: or file: here")
    else:
        try:
            done = subprocess.run(["security", "find-generic-password", "-s", name, "-w"],
                                  capture_output=True, text=True, timeout=TOOL_TIMEOUT_SECONDS)
        except (OSError, subprocess.TimeoutExpired):
            raise Stop(f"{key}: cannot run `security` to read the keychain item {name}") from None
        if done.returncode:
            raise Stop(f"{key}: the keychain has no generic password with the service name {name}")
        value = done.stdout
    if not value.strip():
        raise Stop(f"{key}: the secret that {kind}:{name} names is empty")
    return value.strip()


def env_names(settings):
    """Return every environment variable that an `env:` reference in the forge settings names."""
    if isinstance(settings, dict):
        return {name for value in settings.values() for name in env_names(value)}
    found = REFERENCE.fullmatch(settings) if isinstance(settings, str) else None
    return {found[2]} if found and found[1] == "env" else set()


def encoded(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def app_jwt(app_id, private_key, now):
    """Return the RS256 JSON web token with which a GitHub App asks for an installation token.

    Python's standard library has no RSA, so `openssl` signs. It reads the key from a file that only this
    user can read, in a directory that is removed right after.
    """
    claims = {"iat": int(now) - 60, "exp": int(now) + JWT_SECONDS, "iss": str(app_id)}
    signing = ".".join(encoded(json.dumps(part, separators=(",", ":")).encode("utf-8"))
                       for part in ({"alg": "RS256", "typ": "JWT"}, claims))
    with tempfile.TemporaryDirectory(prefix="daedalus-land-key-") as folder:
        key_file = Path(folder) / "key.pem"
        key_file.touch(mode=0o600)
        key_file.write_text(private_key + "\n", encoding="utf-8")
        try:
            done = subprocess.run(["openssl", "dgst", "-sha256", "-sign", str(key_file)], input=signing.encode("ascii"),
                                  capture_output=True, timeout=TOOL_TIMEOUT_SECONDS)
        except (OSError, subprocess.TimeoutExpired):
            raise Stop("cannot run `openssl`, which signs the GitHub App's token request: install it, or use a token") from None
    if done.returncode or not done.stdout:
        raise Stop("openssl could not sign with the GitHub App's private key: privateKey must name a PEM RSA key")
    return f"{signing}.{encoded(done.stdout)}"
