"""External tools for `piggyback kit`: REA observation and Craft Anything evidence.

Each tool is a child process: argv list, no shell, stdin closed, a minimal environment, a deadline
and capped stdout, killed and reaped on every path. Tool output is untrusted and is validated here.
Only execution metadata, validated motion values and receipts leave capture. No source is published.
"""

import contextlib
import hashlib
import json
import os
import platform
import queue
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from . import __version__
from .fingerprint import page_text
from .measure import _host, kill_tree, publish_json, read_plain

PINS = {
    "impeccable": {
        "version": "4.11.1",
        "install": "npm install --global --ignore-scripts impeccable@4.11.1",
        "hashes": {
            "linux-x64": "01c642862b0e505277bb8810b1a74aacc42b2b38eb24bc69bc0bcf324089be77",
            "linux-arm64": "fd488471ae6df728e260bb54c26d0f7fa9235765777f8ee2ff28e9d3dba0dc6b",
            "darwin-arm64": "0d96cf802af6c52f3ed0925a409c7f4a1eda6a4c4b8274ff545b1d23e8dd6ae6",
            "darwin-x64": "af28d77242fc345f11ade5075c304beef2e938a3df70905a95f9864708ee0a2a",
        },
    },
    "rea": {
        "version": "6.10.1",
        "install": "npm install --global --ignore-scripts rea-agents@6.10.1",
        "sha256": "029dbe9918c9af46f724915f255c94712b53afb8707a829fea35527a4d6a5576",
    },
    "craft-anything-cli": {
        "version": "0.6.1",
        "install": "release v0.6.1: https://github.com/storytold/craft-anything/releases/tag/v0.6.1",
        "hashes": {
            "linux-x64": "48272fc45ba816c773eaf3d4bf82105d3157c3a61f53be640d949d95ddccf99b",
            "darwin-universal": "025da1b7ca4c7e63b0d845ffab744131cc3c92dbea799b1ddd23cee4033f0091",
        },
    },
}


class _Unverified(Exception):
    """A fixed identity refusal reason, distinct from filesystem and parse failures."""


def _read_package(directory):
    package = directory / "package.json"
    try:
        raw = read_plain(package, 1024 * 1024)
        if raw is None:
            if os.path.lexists(package):
                raise _Unverified("installation identity could not be read")
            return None
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else None
    except RecursionError:
        raise _Unverified("installation identity could not be read") from None
    except (OSError, UnicodeError, ValueError):
        return None


def _find_package(path, name):
    for directory in (path.parent, *path.parents):
        data = _read_package(directory)
        if data and data.get("name") == ("rea-agents" if name == "rea" else name):
            return directory
    return None


HASH_MAX_BYTES = 512 * 1024 * 1024


def _file_hash(path):
    digest = hashlib.sha256()
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    with os.fdopen(descriptor, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise ValueError("identity artifact is not a regular file")
        size = 0
        while chunk := handle.read(min(1024 * 1024, HASH_MAX_BYTES - size + 1)):
            size += len(chunk)
            if size > HASH_MAX_BYTES:
                raise ValueError("file exceeds identity hash limit")
            digest.update(chunk)
    return digest.hexdigest()


def _impeccable_identity(path, pin, key, arch):
    pkg = _find_package(path, "impeccable")
    package = _read_package(pkg) if pkg else None
    if package is None or package.get("version") != pin["version"]:
        raise _Unverified("package version does not match the pin")
    engine = next(
        (
            candidate
            for parent in (pkg, *pkg.parents)
            if (
                candidate := parent
                / "node_modules"
                / "@impeccable"
                / f"cli-{key}-{arch}"
                / "bin"
                / "impeccable"
            ).is_file()
        ),
        None,
    )
    if engine is None:
        raise _Unverified("pinned engine package is missing")
    if not os.access(engine, os.X_OK):
        raise _Unverified("pinned engine is not executable")
    return pin["hashes"].get(f"{key}-{arch}"), engine


def _rea_identity(path, pin):
    pkg = _find_package(path, "rea")
    package = _read_package(pkg) if pkg else None
    if package is None or package.get("version") != pin["version"]:
        raise _Unverified("package version does not match the pin")
    entry = pkg / "scripts" / "rea.mjs"
    if not entry.is_file():
        raise _Unverified("pinned entry point is missing")
    return pin["sha256"], entry


def _craft_identity(path, pin, key, arch):
    expected = pin["hashes"].get(f"{key}-{('universal' if key == 'darwin' else arch)}")
    return expected, path


def _pinned_file(name, path, pin, key, arch):
    expected, file_to_hash = {
        "impeccable": lambda: _impeccable_identity(path, pin, key, arch),
        "rea": lambda: _rea_identity(path, pin),
        "craft-anything-cli": lambda: _craft_identity(path, pin, key, arch),
    }[name]()
    return expected, file_to_hash.resolve()


WINDOWS_UNVERIFIED = "add-on tools aren't verified on Windows yet"


def _platform_key(name):
    if sys.platform == "win32":
        return None, WINDOWS_UNVERIFIED
    key = {"linux": "linux", "darwin": "darwin"}.get(sys.platform)
    machine = platform.machine().lower()
    arch = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "arm64": "arm64"}.get(machine)
    if key is None or arch is None:
        return None, "platform isn't verified"
    if name == "craft-anything-cli":
        arch = "universal" if key == "darwin" else arch
    if PINS[name].get("hashes") is not None and PINS[name]["hashes"].get(f"{key}-{arch}") is None:
        return None, "no pinned build for this platform"
    return (key, arch), None


def platform_supports(name):
    """Whether the pin table has a build Piggyback may run on this platform."""
    return _platform_key(name)[0] is not None


def platform_support(name):
    """Return whether a pinned build is supported and the pin table's reason otherwise."""
    key, reason = _platform_key(name)
    return key is not None, reason


def tool_identity(name, executable):
    """Return (identity, reason, launch); never invoke the executable to discover its identity."""
    platform_key, reason = _platform_key(name)
    if reason:
        return None, reason, None
    key, arch = platform_key
    path, pin = Path(os.path.realpath(executable)), PINS[name]
    try:
        expected, file_to_hash = _pinned_file(name, path, pin, key, arch)
        if name == "rea" and path != file_to_hash:
            return None, "launcher is not the pinned entry point", None
        actual = _file_hash(file_to_hash)
        if expected is None:
            return None, "platform isn't verified", None
        if actual != expected:
            return None, "SHA-256 does not match the pin", None
        return {"version": pin["version"], "sha256": actual}, None, str(file_to_hash)
    except _Unverified as exc:
        return None, str(exc), None
    except (OSError, ValueError, json.JSONDecodeError):
        return None, "installation identity could not be read", None


def mismatch_digests(name, executable):
    """Digests for a pin mismatch only; never invoke the executable."""
    platform_key, _ = _platform_key(name)
    if platform_key is None:
        return None
    key, arch = platform_key
    path, pin = Path(os.path.realpath(executable)), PINS[name]
    try:
        expected, file_to_hash = _pinned_file(name, path, pin, key, arch)
        if name == "rea" and path != file_to_hash:
            return None
        actual = _file_hash(file_to_hash)
        if expected is not None and actual != expected:
            # ponytail: hashes again on the mismatch path only; a skipped stage is rare
            return {"expected_sha256": expected, "sha256": actual}
    except (_Unverified, OSError, ValueError, json.JSONDecodeError):
        return None
    return None


ENV_KEYS = ("PATH", "HOME")
CRAFT_TIMEOUT_S = 60
CRAFT_OUT_MAX = 1024 * 1024
REA_OUT_MAX = 32 * 1024 * 1024  # REA may return 32 MiB of sources; over the cap fails the stage
MAX_SCRIPTS = 40
MAX_FUNCTIONS = 40
MAX_RANGES = 40
MAX_COUNT = 10**9
CHANGE = 0.01  # ponytail: 1% of pixels, a fixed threshold; tune on fixtures before trusting it.
TOLERANCE = 8
FUNCTION_NAME = re.compile(r"[A-Za-z_$][A-Za-z0-9_$.]{0,80}")
EVIDENCE_ID = re.compile(r"ev_[0-9a-f]{64}")
ENDPOINT = re.compile(r"http://127\.0\.0\.1:\d{1,5}")
PORT = re.compile(r"\d{1,5}")
BROWSER_PATH = re.compile(r"/devtools/browser/[A-Za-z0-9_-]{1,128}")
TARGET_ID = re.compile(r"[A-Za-z0-9]{1,128}")
ORIGIN = re.compile(r"https?://[A-Za-z0-9.-]{1,253}(:\d{1,5})?")
CRAFT_VERSION = re.compile(r"craft-anything-cli (\d+\.\d+\.\d+)")
IMPECCABLE_TIMEOUT_S = 60
IMPECCABLE_OUT_MAX = 1024 * 1024  # `detect --json` on a whole project: a long list still fits
REA_VERSION = re.compile(r"\d+\.\d+\.\d+")
REA_TARGETS_MAX = 1024 * 1024
MCP_DEADLINE_S = 60  # the whole Craft stage: a hung Craft is killed, never waited on
MCP_LINE_MAX = 1024 * 1024  # one JSON-RPC line from Craft
MCP_TOTAL_MAX = 16 * 1024 * 1024  # all Craft output in one stage
MCP_PROTOCOL = "2025-06-18"
MCP_TOOLS = frozenset(
    {"core_brief_write", "web_pixels_compare", "core_hypothesis_record", "core_handoff_write"}
)


class ToolError(RuntimeError):
    """A failed tool stage. reason is one fixed phrase, safe to publish in kit.json."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def find(env_name, name):
    """The tool's absolute path: env_name if set (an executable file), else PATH."""
    configured = os.environ.get(env_name, "")
    if configured:
        usable = os.path.isabs(configured) and os.path.isfile(configured)
        return configured if usable and os.access(configured, os.X_OK) else None
    found = shutil.which(name)
    return os.path.abspath(found) if found and os.path.isfile(found) else None


def _spawn(argv, *, stdin, stdout, cwd=None):
    """A child with PATH and HOME only and stderr discarded, leading its own process group so a
    kill reaches whatever it starts. A start failure is a stage error."""
    env = {key: os.environ[key] for key in ENV_KEYS if key in os.environ}
    try:
        return subprocess.Popen(
            argv,
            stdin=stdin,
            stdout=stdout,
            stderr=subprocess.DEVNULL,
            env=env,
            cwd=cwd,
            start_new_session=True,
        )
    except OSError:
        raise ToolError("cannot start") from None


def _reap(proc):
    """Kill the child's whole process group unless it was already reaped, then wait for it: no
    path leaves a child or anything it started behind. Unreaped, the group id is still ours."""
    if proc.returncode is None:
        kill_tree(proc)
    proc.wait()


def run(argv, *, timeout, cap, ok=(0,)):
    """Stdout of one child process, read while it runs. ToolError on timeout, on output over cap
    (the child is killed as soon as the cap is passed), on an exit outside ok or a start failure."""
    proc = _spawn(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
    deadline = time.monotonic() + timeout
    out = bytearray()
    done = threading.Event()

    def pump():
        try:
            while len(out) <= cap:
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk:
                    break
                out.extend(chunk)
        except OSError:
            pass
        finally:
            proc.stdout.close()
            done.set()

    threading.Thread(target=pump, daemon=True).start()
    try:
        if not done.wait(max(deadline - time.monotonic(), 0)):
            raise ToolError("timeout")
        if len(out) > cap:
            raise ToolError("output too large")
        try:
            code = proc.wait(timeout=max(deadline - time.monotonic(), 0))
        except subprocess.TimeoutExpired:
            raise ToolError("timeout") from None
        # ponytail: the leader's pid can be reused once reaped. A group that still has members keeps
        # the id, and an empty one answers ESRCH. Upgrade: pidfd or a job object.
        kill_tree(proc)
    finally:
        _reap(proc)
    if code not in ok:
        raise ToolError("exit status")
    return bytes(out)


def unsafe_entry(entry):
    """True for a link, a special file, or a file with another name (a hard link)."""
    if entry.is_symlink() or not (entry.is_file() or entry.is_dir()):
        return True
    return entry.is_file() and entry.stat().st_nlink > 1


def unsafe_tree(path):
    """True unless path is a real folder and everything under it is plain: a tool may have left a
    link out of the tree, or a file where a folder should be."""
    path = Path(path)
    if path.is_symlink() or not path.is_dir():
        return True
    return any(unsafe_entry(entry) for entry in path.rglob("*"))


def remove_tree(path):
    """Remove a folder tree without following links. A link or file at path is unlinked itself."""
    if os.path.lexists(path) and (os.path.islink(path) or not os.path.isdir(path)):
        os.unlink(path)
        return
    shutil.rmtree(path, ignore_errors=True)


def _no_constant(name):
    raise ValueError(name)


def _parse(raw):
    try:
        return json.loads(raw, parse_constant=_no_constant)
    except (ValueError, RecursionError):  # bad text, non-finite numbers, nesting too deep
        raise ToolError("bad output") from None


def _json(raw):
    return _dict(_parse(raw))


def json_list(raw):
    return _list(_parse(raw))


def _dict(value):
    if not isinstance(value, dict):
        raise ToolError("bad output")
    return value


def _list(value):
    if not isinstance(value, list):
        raise ToolError("bad output")
    return value


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _host_of(url):
    try:
        host = urlsplit(url).hostname if isinstance(url, str) else None
    except ValueError:
        host = None
    return _host(host) if host else "other"


def _clamp(value):
    if not _is_int(value):
        return 0
    return min(max(value, 0), MAX_COUNT)


def _function(raw):
    raw = _dict(raw)
    name = raw.get("name")
    if not (isinstance(name, str) and FUNCTION_NAME.fullmatch(name)):
        name = "(anonymous)"
    ranges = [_dict(r) for r in _list(raw.get("ranges", []))]
    counts = [_clamp(r.get("count")) for r in ranges]
    spans = [
        {"start": _clamp(r.get("start_offset")), "end": _clamp(r.get("end_offset"))} for r in ranges
    ]
    return {"name": name, "count": max(counts, default=0), "ranges": spans[:MAX_RANGES]}


def _script_id(raw):
    value = raw.get("script_id")
    if isinstance(value, str) or _is_int(value):
        return str(value)
    return None


def _script(raw):
    raw = _dict(raw)
    functions = [_function(f) for f in _list(raw.get("functions"))]
    ran = [f for f in functions if f["count"] > 0]
    ran.sort(key=lambda f: -f["count"])
    return {
        "script_id": _script_id(raw),
        "host": _host_of(raw.get("reported_url")),
        "functions": ran[:MAX_FUNCTIONS],
        "truncated": len(ran) > MAX_FUNCTIONS,
    }


def _sources_by_script(normalized):
    sources = {}
    for entry in _list(normalized.get("sources", [])):
        entry = _dict(entry)
        source = _dict(entry.get("source", {}))
        script_id = _script_id(entry)
        text = source.pop("text", None)
        if script_id is not None and isinstance(text, str):
            complete = not (source.get("truncated") or entry.get("truncated"))
            sources.setdefault(script_id, (text, complete))
    return sources


def _source_receipt(text):
    return {
        "utf16_length": len(text.encode("utf-16-le", "replace")) // 2,
        "sha256": hashlib.sha256(text.encode("utf-8", "replace")).hexdigest(),
    }


def clean_rea(raw, version, window_ms, pending=None, deadline=float("inf")):
    """Keep only execution metadata and receipts; never publish a page script."""
    normalized = _dict(_json(raw).get("normalized_result"))
    sources = _sources_by_script(normalized)
    scripts = [_script(s) for s in _list(_dict(normalized.get("coverage")).get("scripts"))]
    scripts = [s for s in scripts if s["functions"]]
    scripts.sort(key=lambda s: -sum(f["count"] for f in s["functions"]))
    truncated = len(scripts) > MAX_SCRIPTS
    observed = scripts[:MAX_SCRIPTS]
    texts = []
    for script in observed:
        truncated |= script.pop("truncated")
        text, complete = sources.get(script.pop("script_id"), (None, False))
        script["source"] = _source_receipt(text) if text is not None else {"dropped": "no text"}
        if complete:
            texts.append(text)
    observation = {
        "tool": "rea",
        "version": version,
        "state": "captured",
        "window_ms": window_ms,
        "scripts": observed,
        "requests": len(_list(normalized.get("requests"))),
        "truncated": truncated,
    }
    if pending is not None:
        from .recon import recover

        # Keep candidates separate from publishable observations until the page thread confirms.
        pending.update(recover(texts, uuid.uuid4().hex, deadline=deadline))
        pending["unmeasured_scripts"] += len(scripts) - len(texts)
    return observation


def publish_rea(folder, observation):
    for row in observation.get("recon", {}).get("values", []):
        row["target"] = page_text(row["target"])
    publish_json(Path(folder) / "rea-observation.json", observation)
    return {"state": "captured", "version": observation["version"]}


def _origin(url):
    parts = urlsplit(url)
    origin = f"{parts.scheme}://{parts.netloc}"
    if not ORIGIN.fullmatch(origin):
        raise ValueError("bad rea arguments")
    return origin


def rea_version(binary, timeout_s):
    text = run([binary, "--version"], timeout=timeout_s, cap=4096).decode("utf-8", "replace")
    text = text.strip()
    if not REA_VERSION.fullmatch(text):
        raise ToolError("bad output")
    return text


def rea_target(binary, endpoint, url, timeout_s):
    """The one page target at url, from REA's list. Zero or several matches fail the stage."""
    if not ENDPOINT.fullmatch(endpoint):
        raise ValueError("bad rea arguments")
    raw = run(
        [binary, "list-browser-targets", endpoint, "--format", "json"],
        timeout=timeout_s,
        cap=REA_TARGETS_MAX,
    )
    targets = _list(_dict(_json(raw).get("normalized_result")).get("targets"))
    pages = [t for t in targets if isinstance(t, dict) and t.get("url") == url]
    pages = [t for t in pages if t.get("type") == "page"]
    if len(pages) != 1:
        raise ToolError("no target")
    target_id = pages[0].get("target_id")
    if not (isinstance(target_id, str) and TARGET_ID.fullmatch(target_id)):
        raise ToolError("bad output")
    return target_id


def rea_observe(binary, *, endpoint, target_id, url, window_ms, timeout_s):
    """REA's observation stdout for one page. The endpoint is the run's own loopback CDP."""
    if not (ENDPOINT.fullmatch(endpoint) and TARGET_ID.fullmatch(target_id)):
        raise ValueError("bad rea arguments")
    argv = [
        binary,
        "observe-web-execution",
        endpoint,
        target_id,
        "--observation-ms",
        str(int(window_ms)),
        "--allowed-origins",
        _origin(url),
        "--format",
        "json",
    ]
    return run(argv, timeout=timeout_s, cap=REA_OUT_MAX)


def devtools_endpoint(profile, deadline):
    """(endpoint, browser path) from the DevToolsActivePort that Chromium wrote into its profile.

    Polls until the stage deadline (monotonic); a file still missing then is a timeout.
    ponytail: the file is read once it exists; a half-written file reads as bad output.
    """
    path = Path(profile) / "DevToolsActivePort"
    while not path.exists():
        left = deadline - time.monotonic()
        if left <= 0:
            raise ToolError("timeout")
        time.sleep(min(0.1, left))
    try:
        lines = path.read_text(encoding="utf-8").split("\n")
    except (OSError, UnicodeDecodeError):
        raise ToolError("bad output") from None
    if len(lines) < 2 or not PORT.fullmatch(lines[0]) or not BROWSER_PATH.fullmatch(lines[1]):
        raise ToolError("bad output")
    port = int(lines[0])
    if not 0 < port <= 65535:
        raise ToolError("bad output")
    return f"http://127.0.0.1:{port}", lines[1]


def verify_browser(endpoint, path, deadline):
    """Raise unless the listener on endpoint is the browser that wrote path (loopback, no proxy)."""
    left = deadline - time.monotonic()
    if left <= 0:
        raise ToolError("timeout")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"{endpoint}/json/version", timeout=min(5, left)) as reply:
            data = json.loads(reply.read(65536), parse_constant=_no_constant)
    except (OSError, ValueError, RecursionError) as exc:
        reason = getattr(exc, "reason", None)  # a URLError wraps the socket's timeout
        timed_out = isinstance(exc, TimeoutError) or isinstance(reason, TimeoutError)
        raise ToolError("timeout" if timed_out else "not our browser") from None
    url = data.get("webSocketDebuggerUrl") if isinstance(data, dict) else None
    port = endpoint.rsplit(":", 1)[1]
    if url != f"ws://127.0.0.1:{port}{path}":
        raise ToolError("not our browser")


def craft_version(binary):
    text = run([binary, "--version"], timeout=CRAFT_TIMEOUT_S, cap=4096).decode("utf-8", "replace")
    match = CRAFT_VERSION.search(text)
    if not match:
        raise ToolError("bad output")
    return match[1]


def write_new_bytes(path, data):
    """A new file with mode 0600, never through a link: O_EXCL refuses any existing name."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags, 0o600), "wb") as handle:
        handle.write(data)


class _McpSession:
    """One Craft MCP stdio session: a fixed tool allowlist, one child, one deadline.

    Craft keeps evidence in the process that wrote it, so every call of a kit runs in this session.
    The child is reaped on every exit: a stage that fails at start, mid-call or at close.
    ponytail: one reader thread and one writer thread per message; fine for one short run.
    """

    def __init__(self, binary, project):
        self.binary = binary
        self.project = str(project)
        self.proc = None
        self.lines = queue.Queue()
        self.total = 0
        self.next_id = 1
        self.deadline = time.monotonic() + MCP_DEADLINE_S

    def __enter__(self):
        try:
            self.proc = _spawn(
                [self.binary, "--project", self.project, "mcp"],
                cwd=Path(self.project).parent,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
            )
            threading.Thread(target=self._read, daemon=True).start()
            self._request(
                "initialize",
                {
                    "protocolVersion": MCP_PROTOCOL,
                    "capabilities": {},
                    "clientInfo": {"name": "piggyback", "version": __version__},
                },
            )
            self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        except BaseException:
            if self.proc is not None:
                self._stop()
            raise
        return self

    def __exit__(self, *_):
        self._stop()

    def _stop(self):
        """Kill and reap the child, then close its pipes. Always a kill: a graceful close would wait
        on a stdin write still blocked in another thread. Craft writes each evidence file before its
        reply, so nothing is lost.
        ponytail: a kill at exit; add a graceful shutdown if Craft defers writes."""
        _reap(self.proc)
        with contextlib.suppress(OSError):
            self.proc.stdin.close()
        self.proc.stdout.close()

    def _left(self):
        return max(self.deadline - time.monotonic(), 0)

    def _read(self):
        """Each stdout line goes on the queue. Reads stop at the line cap and at the total cap."""
        try:
            while True:
                line = self.proc.stdout.readline(MCP_LINE_MAX + 1)
                if not line:
                    break
                if len(line) > MCP_LINE_MAX:  # readline stopped at the cap: no newline came
                    self.lines.put(ToolError("output too large"))
                    return
                self.total += len(line)  # charged as the bytes arrive, not after queueing
                if self.total > MCP_TOTAL_MAX:
                    self.lines.put(ToolError("output too large"))
                    return
                self.lines.put(line)
        except (OSError, ValueError):  # stdout closed under us: the session is over
            pass
        self.lines.put(None)

    def _send(self, message):
        data = (json.dumps(message) + "\n").encode("utf-8")
        failed = []

        def write():
            try:
                self.proc.stdin.write(data)
                self.proc.stdin.flush()
            except (OSError, ValueError):
                failed.append(True)

        writer = threading.Thread(target=write, daemon=True)
        writer.start()
        writer.join(self._left())
        if writer.is_alive():
            raise ToolError("timeout")
        if failed:
            raise ToolError("craft error")

    def _request(self, method, params):
        request_id = self.next_id
        self.next_id += 1
        self._send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        while True:
            try:
                line = self.lines.get(timeout=self._left())
            except queue.Empty:
                raise ToolError("timeout") from None
            if isinstance(line, ToolError):
                raise line
            if line is None:
                raise ToolError("craft error")
            reply = _json(line)
            if not _is_int(reply.get("id")) or reply["id"] != request_id:
                continue
            if "error" in reply:
                raise ToolError("craft error")
            return _dict(reply.get("result"))

    def tool(self, name, arguments):
        """The structured result of one allowlisted tool, validated as an object."""
        if name not in MCP_TOOLS:
            raise ValueError("tool not allowed")
        result = self._request("tools/call", {"name": name, "arguments": arguments})
        if result.get("isError") is True:
            raise ToolError("craft error")
        if "structuredContent" in result:
            return _dict(result["structuredContent"])
        content = _list(result.get("content"))
        text = content[0].get("text") if content and isinstance(content[0], dict) else None
        if not isinstance(text, str):
            raise ToolError("bad output")
        return _json(text)


def _changed_box(result, fraction):
    """The changed bounding box, or None for identical frames (Craft sends null there)."""
    box = result.get("changed_bounding_box")
    if box is None:
        if fraction > 0:
            raise ToolError("bad output")
        return None
    box = _dict(box)
    if not all(_is_int(box.get(key)) for key in ("x", "y", "width", "height")):
        raise ToolError("bad output")
    return box


def _compare(found):
    """(evidence id, difference fraction, changed box or None) from web-pixels-compare."""
    evidence = found.get("id")
    result = _dict(found.get("result"))
    if not (isinstance(evidence, str) and EVIDENCE_ID.fullmatch(evidence)):
        raise ToolError("bad output")
    if result.get("comparable") is not True:
        raise ToolError("not comparable")
    fraction = result.get("difference_fraction")
    if isinstance(fraction, bool) or not isinstance(fraction, (int, float)):
        raise ToolError("bad output")
    if not 0 <= fraction <= 1:
        raise ToolError("bad output")
    return evidence, float(fraction), _changed_box(result, fraction)


def craft_steps(binary, folder, host, stops):
    """Compare each stop's arrival frame with its late frame in one Craft MCP session.

    stops: (step, scroll_y, arrival_png, late_png). Returns the step numbers whose frames changed.
    Creates folder exclusively, with only Piggyback's numeric HANDOFF.md.
    """
    try:
        with tempfile.TemporaryDirectory(prefix="piggyback-craft-") as scratch:
            changed, text = _craft_compare(binary, Path(scratch) / "recon.cany", host, stops)
            if unsafe_tree(scratch):
                raise ToolError("unsafe output")
    except OSError:
        raise ToolError("cannot start") from None
    try:
        folder.mkdir()
    except OSError:  # never publish into an existing folder or through a link
        raise ToolError("cannot start") from None
    _write_exclusive(folder / "HANDOFF.md", text)
    return changed


def _craft_compare(binary, project, host, stops):
    changed, lines = [], []
    with _McpSession(binary, project) as mcp:
        mcp.tool(
            "core_brief_write",
            {
                "question": f"What changes after arriving at each scroll stop on {host}?",
                "purpose": "motion recon for a build kit",
                "targets": [host],
                "constraints": ["offline", "frame pixels only"],
                "done_when": "every scroll stop has an arrival frame and a late frame compared",
            },
        )
        for step, scroll_y, arrival, late in stops:
            found = mcp.tool(
                "web_pixels_compare",
                {
                    "before": {"path": os.path.abspath(arrival)},
                    "after": {"path": os.path.abspath(late)},
                    "tolerance": TOLERANCE,
                },
            )
            evidence, fraction, box = _compare(found)
            lines.append(f"- stop {step} (scroll y {scroll_y}): {fraction:.2%} of pixels changed")
            if fraction < CHANGE:
                continue
            changed.append(step)
            mcp.tool(
                "core_hypothesis_record",
                {
                    "claim": (
                        f"Stop {step} (scroll y {scroll_y}) changes after arrival in box "
                        f"x={box['x']} y={box['y']} w={box['width']} h={box['height']}"
                    ),
                    "prediction": "the late frame differs from the arrival frame at that scroll",
                    "evidence_for": [evidence],
                },
            )
        text = "Stops that change after arriving (pixel comparison, not a motion oracle):\n" + (
            "\n".join(lines) + "\n"
        )
        mcp.tool("core_handoff_write", {"text": text})
    return changed, text


def _write_exclusive(path, text):
    """A new file with mode 0600, never through a link: O_EXCL refuses any existing name."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags, 0o600)
    except OSError:
        raise ToolError("craft error") from None
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
