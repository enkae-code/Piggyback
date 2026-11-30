import hashlib
import platform
import sys
from pathlib import Path
from unittest import mock

from piggyback import tools


def impeccable_engine_key():
    return f"{'linux' if sys.platform == 'linux' else 'darwin'}-{_arch()}"


def craft_key():
    return f"linux-{_arch()}" if sys.platform == "linux" else "darwin-universal"


def impeccable_engine(package_dir):
    return (
        package_dir
        / "node_modules"
        / "@impeccable"
        / f"cli-{impeccable_engine_key()}"
        / "bin"
        / "impeccable"
    )


def verify_fake(name, executable, *, engine=None):
    """Patch the shared pins to accept one isolated fake install in the test scope."""
    pin = dict(tools.PINS[name])
    if name == "craft-anything-cli":
        pin["hashes"] = {**pin["hashes"], craft_key(): _hash(executable)}
    elif name == "rea":
        pin["sha256"] = _hash(executable)
    elif name == "impeccable":
        pin["hashes"] = {**pin["hashes"], impeccable_engine_key(): _hash(engine)}
    pins = dict(tools.PINS)
    pins[name] = pin
    return mock.patch.object(tools, "PINS", pins)


def _hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _arch():
    return {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "arm64": "arm64"}.get(
        platform.machine().lower(), "unknown"
    )
