"""Bounded, inert script recon. Only the worker sees source as code-shaped input.

The worker has no URL, kit path, capture ID or browser handle. The parent binds
its typed rows to the exact stdin bytes and confirms literal targets on the page.
"""

import hashlib
import json
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from . import _motion_extract as schema

WORKER = Path(schema.__file__).resolve()
TOTAL_BYTES = 4 * schema.MAX_SOURCE
TOTAL_ROWS = 1024
SCRIPT_SECONDS = 1.5
TOTAL_SECONDS = 5.0
# Worker values are capped at 512 code points (_Scan.css; _Scan.props uses 256).
SPAN_MAX = 1024


def _exchange(source, timeout):
    # The worker consumes stdin before emitting a reply. The timer also covers
    # a blocked pipe write/read. Never buffer unbounded stdout or log stderr.
    deadline = time.monotonic() + timeout
    with (
        tempfile.TemporaryDirectory() as cwd,
        subprocess.Popen(
            [sys.executable, "-I", "-S", "-B", str(WORKER)],
            cwd=cwd,
            env={},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ) as proc,
    ):
        timer = threading.Timer(deadline - time.monotonic(), proc.kill)
        timer.start()
        try:
            proc.stdin.write(source)
            proc.stdin.close()
            reply = proc.stdout.read(schema.MAX_REPLY + 1)
            if len(reply) > schema.MAX_REPLY or proc.wait() != 0:
                raise ValueError("worker did not return a bounded reply")
            return json.loads(reply)
        finally:
            proc.kill()
            timer.cancel()
            timer.join()


def _span_matches(prop, value, unit, a, b, units):
    if b - a > SPAN_MAX:
        return False
    try:
        text = units[2 * a : 2 * b].decode("utf-16-le", errors="strict")
    except UnicodeDecodeError:
        return False
    return schema.span_value(prop, text) == (value, unit)


def _row(raw, length, units, capture, sha):
    if not isinstance(raw, list) or len(raw) != 6:
        return None
    target, prop, v, unit, a, b = raw
    if not (schema.valid_target(target) and schema.valid_value(prop, v, unit)):
        return None
    if not (type(a) is int and type(b) is int and 0 <= a < b <= length):
        return None
    if not _span_matches(prop, v, unit, a, b, units):
        return None
    return dict(
        capture_id=capture,
        target=target,
        property=prop,
        value=v,
        unit=unit,
        source_sha256=sha,
        span=[a, b],
    )


def _validate(reply, data, capture):
    if not isinstance(reply, list) or len(reply) != 3:
        raise ValueError("bad envelope")
    sha, items, missed = reply
    # Equality to our own hexdigest also enforces exactly 64 lowercase hex digits.
    if sha != hashlib.sha256(data).hexdigest():
        raise ValueError("source mismatch")
    if not (type(missed) is int and 0 <= missed <= len(data)):
        raise ValueError("bad count")
    if not (isinstance(items, list) and len(items) < schema.MAX_ROWS):
        raise ValueError("row limit")
    units = data.decode("utf-8").encode("utf-16-le")
    length = len(units) // 2
    rows = [row for raw in items if (row := _row(raw, length, units, capture, sha)) is not None]
    return rows, missed + len(items) - len(rows)


def _source_bytes(source, remaining):
    if type(source) not in (bytes, str) or len(source) > min(remaining, schema.MAX_SOURCE):
        raise ValueError("source limit")
    data = source.encode("utf-8") if isinstance(source, str) else source
    if len(data) > min(remaining, schema.MAX_SOURCE):
        raise ValueError("source limit")
    return data


def confirm(result, confirm_targets):
    rows = result["values"]
    selectors = sorted({row["target"] for row in rows} - {"unknown"})
    try:
        confirmed = set(confirm_targets(selectors)) if selectors else set()
    except Exception:
        confirmed = set()  # a detached/navigating page is not selector evidence
    for row in rows:
        if row["target"] not in confirmed:
            row["target"] = "unknown"
    return result


def recover(scripts, capture_id, *, deadline=float("inf")):
    """Abstain per whole script on failure/cap; never return a partial parse of it."""
    if not re.fullmatch("[0-9a-f]{32}", capture_id):
        raise ValueError("invalid capture id")
    rows = []
    lost = missed = 0
    remaining = TOTAL_BYTES
    deadline = min(deadline, time.monotonic() + TOTAL_SECONDS)
    for source in scripts:
        try:
            data = _source_bytes(source, remaining)
            remaining -= len(data)
            timeout = min(SCRIPT_SECONDS, deadline - time.monotonic())
            if timeout < 0.001:  # Don't spawn a worker with less than one stage clock tick.
                raise ValueError("time limit")
            new, dropped = _validate(_exchange(data, timeout), data, capture_id)
            if len(rows) + len(new) > TOTAL_ROWS:
                raise ValueError("total row limit")
        except (ValueError, OSError, RecursionError, subprocess.SubprocessError):
            lost += 1
            continue
        rows.extend(new)
        missed += dropped
    return {"values": rows, "unvalidated": missed, "unmeasured_scripts": lost}
