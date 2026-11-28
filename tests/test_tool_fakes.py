import hashlib
import platform
import sys
from pathlib import Path
from unittest import mock

from piggyback import tools


def verify_fake(name, executable, *, engine=None):
    """Patch the shared pins to accept one isolated fake install in the test scope."""
    pin = dict(tools.PINS[name])
    if name == "craft-anything-cli":
        key = "linux-x64" if sys.platform == "linux" else "darwin-universal"
        pin["hashes"] = {**pin["hashes"], key: _hash(executable)}
    elif name == "rea":
        pin["sha256"] = _hash(executable)
    elif name == "impeccable":
        key = f"{'linux' if sys.platform == 'linux' else 'darwin'}-{_arch()}"
        pin["hashes"] = {**pin["hashes"], key: _hash(engine)}
    pins = dict(tools.PINS)
    pins[name] = pin
    return mock.patch.object(tools, "PINS", pins)


def _hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _arch():
    return {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "arm64": "arm64"}.get(
        platform.machine().lower(), "unknown"
    )
