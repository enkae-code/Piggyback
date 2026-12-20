"""`piggyback kit`: one folder from one reference URL, for an agent to build from.

The whole kit is built in a private staging folder beside --out, then renamed into place as one
step. --out holds a complete kit or nothing: a failed stage removes the staging folder.
"""

import contextlib
import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
from decimal import Decimal, DecimalException, localcontext
from pathlib import Path
from urllib.parse import urlsplit

from . import __version__, glossary, tools
from . import brief as brief_mod
from . import fingerprint as fingerprints
from . import gap as gap_mod
from . import motion as motion_mod
from .measure import (
    MAX_HEIGHT,
    MAX_WIDTH,
    MIN_HEIGHT,
    MIN_WIDTH,
    MeasureError,
    check_url,
    publish_json,
    publish_text,
    read_plain,
    refuse_links,
    write_measure,
)
from .server import write_new

SCHEMA = 1
MAX_REQUEST = 500
CAP = 3  # correction attempts per build; the attempt that reaches it ends the history
CAP_REACHED = f"correction cap reached ({CAP} attempts): restart with a new build"
UNSUMMARISED = "present (not summarised)"
DETECT_MAX = 64  # findings listed per attempt
WARNINGS_TOTAL_MAX = 100_000
DETECT_S = 120
TEXT_MAX = 120  # one finding's name, file or snippet, in CHECK.md
WORKSPACE_MAX = 50 * 1024 * 1024  # bytes read from the workspace in total
WORKSPACE_ENTRIES = 5000  # files and folders
WORKSPACE_DEPTH = 32
SKIPPED_WORKSPACE = "skipped: workspace too large"
DESIGN_MAX = 1024 * 1024
KIT_JSON_MAX = 1024 * 1024
BRIEF_MAX = 1024 * 1024
MOTION_MAX = 1024 * 1024
CHECK_MAX = 4 * 1024 * 1024
FROZEN = (
    "fingerprint.json",
    "DESIGN.md",
    "BRIEF.md",
    "MOTION.md",
)  # every file kit.json pins; get_kit names no others
FROZEN_MAX = {
    "fingerprint.json": fingerprints.MAX_BYTES,
    "DESIGN.md": DESIGN_MAX,
    "BRIEF.md": BRIEF_MAX,
    "MOTION.md": MOTION_MAX,
}
MEASURE_FAILED = {  # a kit-mode check's failure: fixed sentences for our kinds, never their text
    "timeout": "the build measurement timed out",
    "address": "the build address is not allowed",
    "data": "the build produced too much measurement data",
    "load": "the build page could not be loaded",
}
UNMEASURED = "the build could not be measured"
KIT_ARTIFACTS = (  # logical names only: get_kit reports which exist, never a path
    "screenshot.png",
    *(f"scroll/frame-{n}.png" for n in range(6)),
    "BRIEF.md",
    "DESIGN.md",
    "MOTION.md",
    "BUILD-PROMPT.md",
    "CHECK.md",
)
HISTORY_UNREADABLE = "Earlier history in CHECK.md could not be read; starting attempt 1."
IDS = ("open", "fixed", "uncomparable")
CONCEPTS = frozenset(glossary.TERMS)
ROOT = r"(?:[A-Za-z]:\\|~/|/)"
RUN = r"""[^<>"'`()\r\n]*"""  # a literal root takes the path to a delimiter or end of line
# A quoted path runs through the quote that opened it, so the other quote may sit inside it. An
# unquoted path starts after whitespace, stops at whitespace, and needs a path-like first segment,
# so markup ("</div>"), URLs ("https://"), "url(/x)", "1 /2" and "//" are not paths.
ABS_PATH = re.compile(
    rf"""(?P<q>["'`]){ROOT}[^\r\n]*?(?P=q)"""
    rf"""|(?<![^\s]){ROOT}[\w.~-][^\s"'`<>()]*[\\/][^\s"'`<>()]*"""
)
MARKER = "<!-- piggyback-check "
CHECK_NOT_RUN = (
    "# Check\n\nNot run. Measure your build against this kit's frozen reference:\n"
    "`piggyback kit check --kit <this folder> --build <build URL> [--workspace <project folder>]`\n"
)
PROMPT_START = (
    "Build one complete, responsive single-page website in this folder as index.html "
    "(plus any local CSS/JS files): "
)
PROMPT_END = (
    ". The kit folder holds images of a reference site: screenshot.png (first screen, "
    "1440x900) and scroll/frame-0.png to scroll/frame-5.png (the page at six scroll positions). "
    "Use the images for layout. Use BRIEF.md (measured type, colour, spacing and motion of the "
    "reference) for exact values. If MOTION.md is present, use it for the reference's measured "
    "scroll and motion; rows labelled inferred or not measured are not values. "
    "Match the reference's design direction and its scroll and motion feel for this new content. "
    "Write your own text, code and placeholder visuals; do not copy anything from the reference. "
    "Use accessible semantic HTML and respect prefers-reduced-motion. "
    "Keep every script, font and image inside this folder (the page is viewed offline). "
    "If craft/HANDOFF.md is present, it lists which scroll stops change after arriving. "
    "Do not ask questions. Stop when the page is runnable."
)


def check_request(request):
    """The user's request, stripped, or ValueError. It is stored and printed as data only."""
    text = request.strip()
    if not 1 <= len(text) <= MAX_REQUEST:
        raise ValueError(f"--request must be 1 to {MAX_REQUEST} characters")
    return text


def build_prompt(request):
    # ponytail: PROMPT_END opens with a full stop; a request that already ends in one skips it.
    end = PROMPT_END[1:] if request.endswith(".") else PROMPT_END
    return PROMPT_START + request + end


def _fresh_folder(out):
    refuse_links(out)
    if os.path.lexists(out) and (not os.path.isdir(out) or os.listdir(out)):
        raise ValueError(f"{out} must be a new or empty folder")


def _digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _craft_stage(folder, host, samples):
    """Craft compares each stop's arrival and late frames. A failure is a stage, not a crash: its
    folder is removed and the stage says why."""
    supported, reason = tools.platform_support("craft-anything-cli")
    if not supported:
        return {"state": "skipped", "reason": f"unverified: {reason}"}
    binary = tools.find("PIGGYBACK_CRAFT", "craft-anything-cli")
    if binary is None:
        return {"state": "missing"}
    identity, reason, launch = tools.tool_identity("craft-anything-cli", binary)
    if identity is None:
        digests = (
            tools.mismatch_digests("craft-anything-cli", binary)
            if reason == "SHA-256 does not match the pin"
            else None
        )
        return {
            "tool": "craft-anything-cli",
            "state": "skipped",
            "reason": f"unverified: {reason}",
            **(digests or {}),
        }
    stops = [
        (
            step["step"],
            step["target_scroll_y"],
            folder / "scroll" / f"frame-{step['step']}-arrival.png",
            folder / "scroll" / f"frame-{step['step']}.png",
        )
        for step in samples["steps"]
    ]
    stage = folder / "craft"
    try:
        version = tools.craft_version(launch)
        changed = tools.craft_steps(launch, stage, host, stops)
    except tools.ToolError as exc:
        tools.remove_tree(stage)
        return {
            "state": "failed",
            "reason": exc.reason,
            "version": identity["version"],
            "identity": identity,
        }
    return {"state": "done", "version": version, "identity": identity, "changed_steps": changed}


def _rea_stage(folder, rea):
    """REA's stage result. A failed or unsafe REA loses its folder and keeps a failed record."""
    if rea["state"] == "captured" and os.path.lexists(folder / "rea"):
        rea = {"state": "failed", "version": rea.get("version"), "reason": "unsafe output"}
    if rea["state"] == "failed":
        tools.remove_tree(folder / "rea")
        record = {"tool": "rea", "state": "failed", "reason": rea["reason"]}
        try:
            publish_json(folder / "rea-observation.json", record)
        except MeasureError:
            pass
    return rea


def _impeccable_stage():
    supported, reason = tools.platform_support("impeccable")
    if not supported:
        return {"state": "skipped", "reason": f"unverified: {reason}"}
    binary = tools.find("PIGGYBACK_IMPECCABLE", "impeccable")
    if binary is not None:
        identity, reason, _ = tools.tool_identity("impeccable", binary)
        if identity is not None:
            return {"state": "done", "version": identity["version"], "identity": identity}
        digests = (
            tools.mismatch_digests("impeccable", binary)
            if reason == "SHA-256 does not match the pin"
            else None
        )
        return {
            "tool": "impeccable",
            "state": "skipped",
            "reason": f"unverified: {reason}",
            **(digests or {}),
        }
    return {"state": "missing"}


def _rea_reference(url, folder, allow_loopback, rea_binary):
    supported, unsupported_reason = tools.platform_support("rea")
    rea_identity, rea_reason, rea_launch = (
        tools.tool_identity("rea", rea_binary) if rea_binary else (None, None, None)
    )
    write_measure(
        url,
        folder,
        allow_loopback=allow_loopback,
        scroll=True,
        rea_binary=rea_launch if rea_identity else None,
    )
    fp = fingerprints.load(folder / "fingerprint.json")
    if not supported:
        fp["rea"] = {
            "tool": "rea",
            "state": "skipped",
            "reason": f"unverified: {unsupported_reason}",
        }
        publish_json(folder / "fingerprint.json", fp)
        return fp, None
    if rea_binary and not rea_identity:
        digests = (
            tools.mismatch_digests("rea", rea_binary)
            if rea_reason == "SHA-256 does not match the pin"
            else None
        )
        fp["rea"] = {
            "tool": "rea",
            "state": "skipped",
            "reason": f"unverified: {rea_reason}",
            **(digests or {}),
        }
        publish_json(folder / "fingerprint.json", fp)
    return fp, rea_identity


def _build(url, folder, text, allow_loopback):
    """Every stage, into folder. A failed stage raises; the caller removes folder."""
    rea_binary = tools.find("PIGGYBACK_REA", "rea")
    fp, rea_identity = _rea_reference(url, folder, allow_loopback, rea_binary)
    viewport = viewport_record(fp["capture"])
    refuse_viewport(viewport)
    write_new(folder / "BRIEF.md", brief_mod.brief([fp]))
    write_new(folder / "BUILD-PROMPT.md", build_prompt(text))
    samples = fingerprints.load(folder / "scroll-samples.json")

    write_new(folder / "CHECK.md", CHECK_NOT_RUN)
    craft = _craft_stage(folder, urlsplit(fp["url"]).hostname or "", samples)
    rea = _rea_stage(folder, fp.get("rea", {"state": "missing"}))
    if rea_identity is not None and rea.get("state") not in ("missing", "skipped"):
        rea["version"] = rea_identity["version"]
        rea["identity"] = rea_identity
    recon = None
    if rea["state"] == "captured":
        raw = _read(folder, "rea-observation.json", tools.REA_OUT_MAX)
        recon = tools._json(raw).get("recon")
    write_new(folder / "MOTION.md", motion_mod.build(samples) + motion_mod.recon_section(recon))
    write_new(
        folder / "DESIGN.md",
        brief_mod.design_md(fp, fonts=False) + "\n" + motion_mod.design_section(samples, recon),
    )
    impeccable = _impeccable_stage()
    if tools.unsafe_tree(folder):  # a link outside the optional stages: the whole kit is refused
        raise MeasureError("the kit folder holds a symbolic link or a special file")
    kit = {
        "schema": SCHEMA,
        "url": fp["url"],
        "request": text,
        "piggyback": __version__,
        "browser": fp["capture"],
        "viewport": viewport,
        "stages": {
            "measure": "done",
            "scroll": samples["coverage"]["scroll"],
            "brief": "done",
            "design": "done",
            "prompt": "done",
            "craft": craft,
            "rea": rea,
            "motion": "done",
            "impeccable": impeccable,
        },
        # CHECK.md is mutable; all other kit artifacts are frozen at publication.
        "artifacts": {
            path.relative_to(folder).as_posix(): _digest(path)
            for path in sorted(folder.rglob("*"))
            if path.is_file() and path != folder / "CHECK.md"  # the one file a check rewrites
        },
    }
    publish_json(folder / "kit.json", kit)  # last: its presence marks the kit complete


def make(url, out, request, *, allow_loopback=False):
    """Write one kit into out (new or empty), all at once. Returns kit.json's path."""
    text = check_request(request)
    url = check_url(url, allow_loopback)
    out_dir = Path(out)
    _fresh_folder(out_dir)
    out_dir.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(dir=out_dir.parent, prefix=".kit-"))  # owner-only: 0700
    try:
        _build(url, staging, text, allow_loopback)
        try:
            # rmdir removes only an empty folder, so a folder that filled up is never clobbered.
            # Windows' rename refuses any existing folder, so the empty one must go first.
            with contextlib.suppress(FileNotFoundError):
                os.rmdir(out_dir)
            os.rename(staging, out_dir)  # one step; fails if out_dir has become non-empty
        except OSError as exc:
            raise ValueError(f"{out} must be a new or empty folder ({exc.strerror})") from None
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return out_dir / "kit.json"


def ref_viewport(ref):
    width = fingerprints.get(ref, "capture", "viewport", "width")
    height = fingerprints.get(ref, "capture", "viewport", "height")
    if type(width) is not int or type(height) is not int:
        raise ValueError("the reference has no viewport size")
    # The fingerprint is agent-writable: an absurd size would reach the browser, so it is bounded.
    if not (MIN_WIDTH <= width <= MAX_WIDTH and MIN_HEIGHT <= height <= MAX_HEIGHT):
        raise ValueError("the reference viewport is out of range")
    return width, height


def viewport_record(capture):
    """Project a checked capture into kit.json's requested/effective viewport record."""
    requested = capture["viewport"]
    effective = capture["effective_viewport"]
    return {
        "requested": [requested["width"], requested["height"]],
        "window": effective["window"],
        "layout_width": effective["layout_width"],
        "dpr": effective["dpr"],
    }


def refuse_viewport(record):
    if record["window"][0] != record["requested"][0]:
        raise ValueError(
            f"The page rendered at a window width of {record['window'][0]} px, "
            f"not the requested {record['requested'][0]} px. Nothing was saved."
        )


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def utf8_text(raw, name):
    """A kit text file as text. One decode rule for startup and both getters: strict UTF-8."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"{name} is not UTF-8: this kit can't be checked") from None


def measure_message(exc):
    """The fixed sentence a kit-mode check shows for a failed measure, never the error's text."""
    return MEASURE_FAILED.get(getattr(exc, "kind", None), UNMEASURED)


def _measure_build(url, viewport, allow_loopback):
    with tempfile.TemporaryDirectory() as tmp:
        path, _ = write_measure(
            url, Path(tmp) / "build", viewport=viewport, allow_loopback=allow_loopback
        )
        return fingerprints.load(path)


def _read(folder, name, cap):
    """A kit file's bytes. A link, a special file or a file with another name refuses the check."""
    try:
        data = read_plain(folder / name, cap)
    except OSError:
        raise ValueError(f"{name} is missing or unreadable: this kit can't be checked") from None
    if data is None:
        raise ValueError(f"{name} is not a plain file: this kit can't be checked")
    return data


def parse_fingerprint(raw):
    """The reference fingerprint from checked bytes, with the rules of fingerprints.load."""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        raise ValueError("fingerprint.json is not valid JSON: this kit can't be checked") from None
    if not isinstance(data, dict):
        raise ValueError("fingerprint.json is not an object: this kit can't be checked")
    return data


def _kit_json(raw):
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        raise ValueError("kit.json is not valid JSON: this kit can't be checked") from None
    if not isinstance(data, dict):
        raise ValueError("kit.json is not an object: this kit can't be checked")
    return data


def _frozen(kit_data, files):
    """Refuse unless each file still has the digest kit.json recorded when the kit was made.

    ponytail: kit.json sits in the folder the agent writes, so a rewrite of kit.json together with
    the reference passes. Upgrade: keep the digests in operator state outside the kit.
    """
    artifacts = kit_data.get("artifacts")
    for name, raw in files.items():
        digest = hashlib.sha256(raw).hexdigest()
        if not isinstance(artifacts, dict) or artifacts.get(name) != digest:
            raise ValueError(f"{name} changed since the kit was made: this kit can't be checked")


def plain_directory(path):
    try:
        info = Path(path).lstat()
    except OSError:
        return None
    tag = getattr(info, "st_reparse_tag", None)
    if tag is None:
        reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        is_link = bool(getattr(info, "st_file_attributes", 0) & reparse)
    else:
        is_link = bool(tag & 0x20000000)
    return stat.S_ISDIR(info.st_mode) and not is_link


def verified(kit_dir, names):
    """{name: bytes} for names, plus kit.json's bytes, each checked against kit.json's digests.

    Shared by kit check and the MCP kit mode. The kit folder is agent-writable, so every use
    checks again.
    """
    folder = Path(kit_dir)
    plain = plain_directory(folder)
    if plain is None:
        raise ValueError("the kit folder can't be read: this kit can't be checked")
    if not plain:
        raise ValueError("the kit must be a real folder, not a link")
    files = {name: _read(folder, name, FROZEN_MAX[name]) for name in names}
    kit_raw = _read(folder, "kit.json", KIT_JSON_MAX)
    _kit_data = _kit_json(kit_raw)
    if _kit_data.get("piggyback") != __version__:
        raise ValueError("kit made by another Piggyback version; make a new kit")
    _frozen(_kit_data, files)
    return {**files, "kit.json": kit_raw}


def _is_file(folder, name):
    """A plain file at name in folder. Every folder on the way must be a real directory, not a link.

    ponytail: these are path-based lstat calls, so a folder swapped for a link between a check and
    the read keeps a small race. Upgrade: openat from a directory descriptor (dir_fd).
    """
    path = folder
    try:
        for part in name.split("/")[:-1]:
            path = path / part
            if not stat.S_ISDIR(os.lstat(path).st_mode):
                return False
        return stat.S_ISREG(os.lstat(folder / name).st_mode)
    except OSError:
        return False


def _check_summary(folder):
    """The latest attempt's number and counts from CHECK.md's validated footer record."""
    if not os.path.lexists(folder / "CHECK.md"):
        return None
    try:
        raw = read_plain(folder / "CHECK.md", CHECK_MAX)
    except (OSError, ValueError):
        return UNSUMMARISED
    if raw is not None and raw.replace(b"\r\n", b"\n") == CHECK_NOT_RUN.encode("utf-8"):
        return None
    state = _state(folder)
    if not isinstance(state, dict):
        return UNSUMMARISED
    attempts = _attempts(state.get("attempts"))
    if attempts is None or not attempts:
        return UNSUMMARISED
    latest = attempts[-1]
    return (
        f"Attempt {latest['n']}: open {len(latest['open'])}, fixed {len(latest['fixed'])}, "
        f"uncomparable {len(latest['uncomparable'])}"
    )


def readiness(kit_dir, files):
    """What get_kit shows and what startup checks, from one verified snapshot: files is what
    verified(kit_dir, FROZEN) returned. Nothing here is a path, free text or a whole file."""
    folder = Path(kit_dir)
    data = _kit_json(files["kit.json"])
    ref_viewport(parse_fingerprint(files["fingerprint.json"]))  # refuse a kit it cannot serve
    utf8_text(files["DESIGN.md"], "DESIGN.md")
    brief = utf8_text(files["BRIEF.md"], "BRIEF.md")
    motion = files["MOTION.md"].decode("utf-8", "replace").splitlines()
    return {
        "schema": data.get("schema"),
        "piggyback": data.get("piggyback"),
        "artifacts": [n for n in KIT_ARTIFACTS if n not in FROZEN and _is_file(folder, n)],
        "brief_lines": len(brief.splitlines()),
        "brief_bytes": len(files["BRIEF.md"]),
        "motion_rows": sum(line.startswith("| M") for line in motion),
        "check": _check_summary(folder),
    }


class WorkspaceTooLarge(ValueError):
    """Over a workspace bound: Impeccable is skipped and the gap check still runs."""


def _write_name(path, data):
    """Write one staged file. A failure names the file only, never the temp path."""
    try:
        tools.write_new_bytes(path, data)
    except OSError:
        raise ValueError(f"{path.name} could not be written: this check can't run") from None


def _copy_file(entry, dest_dir, state):
    try:
        data = read_plain(Path(entry.path), WORKSPACE_MAX - state["bytes"])
    except ValueError:  # over the byte bound
        raise WorkspaceTooLarge(SKIPPED_WORKSPACE) from None
    except OSError:
        state["skipped"] += 1
        return
    if data is None:
        state["skipped"] += 1
        return
    state["bytes"] += len(data)
    _write_name(dest_dir / entry.name, data)


def _copy_entry(entry, rel, target, state, folders):
    """One workspace entry: counted against the bound, then a folder to walk or a file to copy.
    A name already in the stage is the kit's frozen DESIGN.md and wins, checked before any read."""
    state["entries"] += 1
    if state["entries"] > WORKSPACE_ENTRIES:
        raise WorkspaceTooLarge(SKIPPED_WORKSPACE)
    if os.path.lexists(target / rel / entry.name):
        state["design"] = True
    elif entry.is_dir(follow_symlinks=False):
        if not plain_directory(Path(entry.path)):
            state["skipped"] += 1
            return
        folders.append(rel / entry.name)
        (target / rel / entry.name).mkdir(exist_ok=True)
    else:
        _copy_file(entry, target / rel, state)


def _copy_tree(source, target):
    """Copy the workspace's plain files into target. Every byte comes from a checked descriptor.
    Returns the notes for CHECK.md. Links, special files and unreadable entries are skipped and
    counted. The walk is one folder at a time through os.scandir, so the entry bound stops it early.

    ponytail: a folder swapped for a link during the walk is not caught. Upgrade: os.fwalk with
    directory descriptors.
    """
    if not plain_directory(source):
        raise ValueError("the workspace must be a real folder, not a link")
    state = {"bytes": 0, "entries": 0, "skipped": 0, "design": False}
    folders = [Path()]
    while folders:
        rel = folders.pop()
        if len(rel.parts) > WORKSPACE_DEPTH:
            raise WorkspaceTooLarge(SKIPPED_WORKSPACE)
        try:
            listing = os.scandir(source / rel)
        except OSError:
            state["skipped"] += 1
            continue
        with listing:
            for entry in listing:
                _copy_entry(entry, rel, target, state, folders)
    notes = []
    if state["design"]:
        notes.append("workspace DESIGN.md ignored; the kit's frozen DESIGN.md is used.")
    if state["skipped"]:
        notes.append(f"{state['skipped']} workspace files skipped (links, special, unreadable).")
    return " ".join(notes)


def _text(value, limit=TEXT_MAX, roots=()):
    """Detector text as one safe cell: the roots (staging and home folders) and absolute paths
    removed, markdown escaped, length capped."""
    text = value if isinstance(value, str) else "?"
    for root in roots:
        if len(root) > 1:
            text = re.sub(re.escape(root) + RUN, "[path]", text)
    return fingerprints.clean(ABS_PATH.sub("[path]", text), limit)


def _page_text(value, limit=TEXT_MAX, roots=(), *, preserve_spaces=False):
    """Page-data text with the same path redaction as _text, but no Markdown escaping."""
    text = value if isinstance(value, str) else "?"
    for root in roots:
        if len(root) > 1:
            text = re.sub(re.escape(root) + RUN, "[path]", text)
    return fingerprints.page_text(
        ABS_PATH.sub("[path]", text), limit, preserve_spaces=preserve_spaces
    )


def _raw_page_text(value, roots=()):
    text = value if isinstance(value, str) else "?"
    for root in roots:
        if len(root) > 1:
            text = re.sub(re.escape(root) + RUN, "[path]", text)
    return ABS_PATH.sub("[path]", text)


def redact(message, limit=TEXT_MAX):
    """An error message safe for a kit-mode reply: absolute paths removed, markdown escaped."""
    return _text(str(message), limit)


def _relative(path, stage):
    """The finding's file inside the stage. A relative name is taken as the stage's, and a name
    outside the stage falls back to its last part, so no absolute path is shown."""
    if not isinstance(path, str) or not path:
        return "?"
    candidate = Path(path) if Path(path).is_absolute() else stage / path
    try:
        return candidate.resolve().relative_to(stage.resolve()).as_posix()
    except (OSError, ValueError):
        return Path(path).name or "?"


def _colour(value):
    """A supported opaque CSS colour as lowercase #rrggbb, or None."""
    if not isinstance(value, str):
        return None
    if colour := _hex_colour(value):
        return colour
    match = _rgb_match(value)
    return _decimal_colour(match) if match else None


def _decimal_colour(match):
    try:
        values = _rgb_channels(match)
        if values is None:
            return None
        alpha_value, alpha_percent = match.group(7, 8)
        if alpha_value is not None and Decimal(alpha_value) != (
            Decimal(100) if alpha_percent else Decimal(1)
        ):
            return None
        red, green, blue = values
        return f"#{red:02x}{green:02x}{blue:02x}"
    except DecimalException:
        return None


def _hex_colour(value):
    if re.fullmatch(r"#[0-9a-fA-F]{3}(?:[fF])?", value):
        digits = value[1:4].lower()
        if len(value) == 5 and value[-1].lower() != "f":
            return None
        return "#" + "".join(char * 2 for char in digits)
    if re.fullmatch(r"#[0-9a-fA-F]{6}(?:[fF]{2})?", value):
        return "#" + value[1:7].lower()
    return None


def _rgb_match(value):
    number = r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
    whitespace = r"[ \t\n\r\f]"
    channel = rf"({number})(%)?"
    alpha = rf"({number})(%)?"
    return re.fullmatch(
        rf"rgba?\({whitespace}*{channel}{whitespace}*,{whitespace}*{channel}{whitespace}*,{whitespace}*{channel}(?:{whitespace}*,{whitespace}*{alpha})?{whitespace}*\)",
        value,
        re.I,
    ) or re.fullmatch(
        rf"rgba?\({whitespace}*{channel}{whitespace}+{channel}{whitespace}+{channel}(?:{whitespace}*/{whitespace}*{alpha})?{whitespace}*\)",
        value,
        re.I,
    )


def _rgb_channels(match):
    channels = match.group(1, 3, 5)
    percentages = match.group(2, 4, 6)
    values = _rgb_values(channels, percentages)
    return tuple(map(int, values)) if values is not None else None


def _rgb_values(channels, percentages):
    # ponytail: mixed percentage/number channels abstain rather than risk a false mark.
    if any(percentages) and not all(percentages):
        return None
    numbers = tuple(map(Decimal, channels))
    maximum = Decimal(100) if all(percentages) else Decimal(255)
    if not _rgb_in_range(numbers, maximum):
        return None
    values = _rgb_scaled(numbers, channels, percentages)
    return values if all(item == item.to_integral_value() for item in values) else None


def _rgb_in_range(numbers, maximum):
    return all(
        0 <= number <= maximum and (not number or number.adjusted() >= -2) for number in numbers
    )


def _rgb_scaled(numbers, channels, percentages):
    with localcontext() as context:
        context.prec = max(28, *(len(item.replace(".", "").lstrip("+-")) + 4 for item in channels))
        return [
            number * Decimal(255) / Decimal(100) if percent else number
            for number, percent in zip(numbers, percentages, strict=True)
        ]


def _reference_values(reference):
    families = fingerprints.get(reference, "type", "families")
    palette = fingerprints.get(reference, "palette")
    fonts = []
    seen_fonts = set()
    for value, _ in fingerprints.pairs(families):
        family = fingerprints.primary_font(value)
        if family and family.casefold() not in seen_fonts:
            fonts.append(family)
            seen_fonts.add(family.casefold())
    colours = (
        [
            value
            for key in ("text", "background")
            for value, _ in fingerprints.pairs(palette.get(key, []))
        ]
        if isinstance(palette, dict)
        else []
    )
    return fonts, {colour for value in colours if (colour := _colour(value))}


def _family_item_parts(text):
    quote = None
    start = 0
    items = []
    for index, char in enumerate(text):
        if char in "'\"":
            if quote is None:
                quote = char
            elif quote == char:
                quote = None
            else:
                return ()
        elif char in ";}" and quote is not None:
            return ()
        elif char == "," and quote is None:
            items.append(text[start:index].strip(" "))
            start = index + 1
    if quote is not None:
        return ()
    items.append(text[start:].strip(" "))
    return tuple(items)


def _family_items(text):
    items = _family_item_parts(text)
    return items if items and all(_valid_family_item(item) for item in items) else ()


def _valid_family_item(item):
    if item.startswith(("'", '"')):
        if len(item) < 2 or item[-1] != item[0]:
            return False
        item = item[1:-1]
    return bool(item) and all(
        char.isascii() and (char.isalnum() or char in " ._-") for char in item
    )


def _name_family_lists(name):
    leading = len(name) - len(name.lstrip(" \t\r\n\f"))
    bare = name[leading:].rstrip(" \t\r\n\f")
    lists = [(name, bare, leading)] if bare and re.fullmatch(r"[A-Za-z0-9 ._-]+", bare) else []
    label = re.match(r"(?:[A-Za-z]+[ ]+)*font:[ ]*", bare, re.I)
    if label:
        lists.append((name, bare[label.end() :], leading + label.end()))
    return lists


def _scan_family_snippet(snippet, leading):
    quote = None
    label_end = None
    lists = []
    for index in range(leading, len(snippet)):
        char = snippet[index]
        if char in "'\"":
            if quote is None:
                quote = char
            elif quote == char:
                quote = None
        elif quote is None:
            label_end = _family_snippet_boundary(snippet, index, leading, label_end, lists)
    if label_end is not None:
        lists.append((snippet, snippet[label_end:], label_end))
    return lists


def _family_snippet_boundary(snippet, index, leading, label_end, lists):
    char = snippet[index]
    if char in ";}":
        if label_end is not None:
            lists.append((snippet, snippet[label_end:index], label_end))
        return None
    if index == leading or snippet[index - 1] in ";{":
        # Match in place: slicing snippet[index:] per label copied the rest of the field (n**2).
        match = re.compile(r"(?:[A-Za-z]+[ ]+)*font(?:-family)?[ ]*:[ ]*", re.I).match(
            snippet, index
        )
        if match:
            return match.end()
    return label_end


def _snippet_family_lists(snippet):
    leading = len(snippet) - len(snippet.lstrip(" \t\r\n\f"))
    return _scan_family_snippet(snippet, leading)


def _family_lists(name, snippet):
    return [*_name_family_lists(name), *_snippet_family_lists(snippet)]


def _font_marks(fonts, name, snippet, display):
    marked = set()
    for field, text, offset in _family_lists(name, snippet):
        _display_offset, display_end, was_cut = display[field]
        cursor = 0
        for item in _family_items(text):
            content = item[1:-1] if item.startswith(("'", '"')) else item
            item_offset = text.find(item, cursor)
            cursor = item_offset + len(item)
            for family in fonts:
                if content.casefold() == family.casefold():
                    end = offset + item_offset + len(item)
                    if not was_cut or end <= display_end:
                        marked.add(family.casefold())
    return [
        f"Borrow conflict: the reference's frozen fingerprint.json uses this font:\n"
        f"{fingerprints.page_data(family, limit=fingerprints.FONT_MAX, preserve_spaces=True)}"
        for family in fonts
        if family.casefold() in marked
    ]


def _displayed_offset(text):
    return fingerprints.page_text_leading_offset(text)


def _colour_scan_text(candidate, offset):
    return candidate[: min(len(candidate), offset + TEXT_MAX + 64)]


def _colour_marks(colour_text, colours, offsets=None):
    """Mark complete reference colours that survive each field's display cut."""
    pattern = (
        r"#[0-9a-fA-F]{3,8}(?![0-9A-Za-z_\\\-]|[^\x00-\x7f])|"
        r"(?<![0-9A-Za-z_\-\x80-\U0010ffff])(?<!#)(?<!\\)(?<!\\.)rgba?\([^)]*\)"
    )
    offsets = offsets or {
        candidate: _displayed_offset(candidate) for candidate in {item[1] for item in colour_text}
    }
    bounded = {
        candidate: _colour_scan_text(candidate, offset) for candidate, offset in offsets.items()
    }
    marked = dict.fromkeys(
        colour
        for shown, candidate in colour_text
        for match in re.finditer(pattern, bounded[candidate], re.I | re.A)
        if match.end() - offsets[candidate] <= TEXT_MAX
        if (colour := _colour(match.group())) in colours
    )
    return [
        "Possible borrow conflict: the reference's frozen fingerprint.json "
        f"uses this colour:\n{fingerprints.page_data(colour)}"
        for colour in marked
    ]


def _finding(item, stage, reference=None):
    """One finding's page-data block plus any borrow-conflict marks."""
    if not isinstance(item, dict):
        return "unreadable finding"
    roots = (str(stage), str(stage.resolve()), str(Path.home()))
    where = fingerprints.page_text(
        ABS_PATH.sub("[path]", _relative(item.get("file"), stage)), TEXT_MAX
    )
    name = _page_text(item.get("name"), roots=roots, preserve_spaces=True)
    severity = fingerprints.page_text(
        ABS_PATH.sub(
            "[path]", item.get("severity") if isinstance(item.get("severity"), str) else "?"
        ),
        20,
    )
    snippet = _page_text(item.get("snippet"), roots=roots, preserve_spaces=True)
    finding = f"{name} ({severity}) at {where}: {snippet}"
    fonts, colours = _reference_values(reference or {})

    fields = {"name": name, "snippet": snippet}
    colour_text = tuple(
        (shown, _raw_page_text(item[key], roots=roots))
        for key, shown in fields.items()
        if isinstance(item.get(key), str)
    )
    display = {}
    for key in ("name", "snippet"):
        field = _raw_page_text(item.get(key), roots=roots)
        offset = _displayed_offset(field)
        visible = fields[key]
        display[field] = (offset, offset + len(visible), len(field[offset:].rstrip(" ")) > TEXT_MAX)
    marks = _font_marks(
        fonts,
        _raw_page_text(item.get("name"), roots=roots),
        _raw_page_text(item.get("snippet"), roots=roots),
        display,
    )
    marks.extend(
        _colour_marks(colour_text, colours, {field: data[0] for field, data in display.items()})
    )
    return "\n".join([fingerprints.page_data(finding, 6 * TEXT_MAX, preserve_spaces=True), *marks])


def _detect(stage, workspace, skipped, reference):
    """Impeccable's findings for the staged site, with the kit's DESIGN.md beside the copy."""
    if workspace is None:
        return {"impeccable": "not run: no --workspace", "warnings": [], "warning_total": 0}
    if skipped:
        return {"impeccable": skipped, "warnings": [], "warning_total": 0}
    binary = tools.find("PIGGYBACK_IMPECCABLE", "impeccable")
    if binary is None:
        return {"impeccable": "not run: impeccable not found", "warnings": [], "warning_total": 0}
    identity, reason, launch = tools.tool_identity("impeccable", binary)
    if identity is None:
        return {"impeccable": f"skipped: unverified: {reason}", "warnings": [], "warning_total": 0}
    try:
        raw = tools.run(
            [launch, "detect", "--json", str(stage)],
            timeout=DETECT_S,
            cap=tools.IMPECCABLE_OUT_MAX,
            ok=(0, 2),  # 2: primary findings; 1: a target could not be scanned
        )
        all_items = tools.json_list(raw)
    except tools.ToolError as exc:
        return {"impeccable": f"failed: {exc.reason}", "warnings": [], "warning_total": 0}
    return {
        "impeccable": "ran",
        "warnings": [_finding(item, stage, reference) for item in all_items[:DETECT_MAX]],
        "warning_total": len(all_items),
    }


def _ids(value):
    return (
        isinstance(value, list)
        and len(value) <= len(CONCEPTS)
        and all(isinstance(item, str) and item in CONCEPTS for item in value)
    )


def _anchor_digests_valid(anchors):
    return isinstance(anchors, dict) and all(
        key in gap_mod.CONCEPT_ANCHORS
        and isinstance(value, str)
        and re.fullmatch(r"[0-9a-f]{16}", value)
        for key, value in anchors.items()
    )


def _stored_anchor_uncomparable(item):
    concepts = item.get("anchor_uncomparable", [])
    return concepts if _ids(concepts) else None


def _stored_attempt_number(item, number):
    return isinstance(item, dict) and type(item.get("n")) is int and item["n"] == number


def _stored_attempt_data(item):
    return (
        _anchor_digests_valid(item.get("anchors", {}))
        and all(_ids(item.get(key)) for key in IDS)
        and type(item.get("warnings")) is int
        and 0 <= item["warnings"] <= WARNINGS_TOTAL_MAX
        and _stored_anchor_uncomparable(item) is not None
        and _ids(item.get("anchor_repeated", []))
        and ("tracked" not in item or _ids(item["tracked"]))
    )


def _stored_attempt(item, number):
    """One stored attempt rebuilt from its known fields, or None if any field is not well formed."""
    if not _stored_attempt_number(item, number) or not _stored_attempt_data(item):
        return None
    warnings = item["warnings"]
    anchors = item.get("anchors", {})
    anchor_uncomparable = _stored_anchor_uncomparable(item)
    return {
        "n": number,
        **{key: item[key] for key in IDS},
        "warnings": warnings,
        "anchors": anchors,
        "anchor_uncomparable": anchor_uncomparable,
        "anchor_repeated": item.get("anchor_repeated", []),
        "tracked": item.get("tracked", sorted(set(item["open"]) | set(anchor_uncomparable))),
    }


def _attempts(raw):
    """The stored attempts, or None unless the list is at most CAP long and every item is well
    formed: numbered 1, 2, ... in order, concept ids the glossary knows, and a warning count."""
    if not isinstance(raw, list) or len(raw) > CAP:
        return None
    clean = [_stored_attempt(item, number) for number, item in enumerate(raw, 1)]
    return None if None in clean else clean


def _valid_build_digest(build):
    return isinstance(build, str) and re.fullmatch("[0-9a-f]{64}", build) is not None


def _state(folder):
    """CHECK.md's marker as a dict. None when there is no marker; False when it cannot be read."""
    try:
        raw = read_plain(folder / "CHECK.md", CHECK_MAX)
    except (OSError, ValueError):
        return False
    return False if raw is None else _parse_state(raw)


def _parse_state(raw):
    """The marker in CHECK.md's bytes, as `_state` returns it; the clean-install check reuses it."""
    lines = raw.decode("utf-8", "replace").splitlines()
    if not (lines and lines[-1].startswith(MARKER) and lines[-1].endswith(" -->")):
        return None
    try:
        state = json.loads(lines[-1][len(MARKER) : -len(" -->")])
    except (ValueError, RecursionError):
        return False
    if not isinstance(state, dict) or not _valid_build_digest(state.get("build")):
        return False
    return state


def _history(folder, digest):
    """(stored attempts, note) for this build. No history, or another build's, starts attempt 1
    silently. A malformed or unreadable one starts it with a note, and nothing from it is shown.
    ponytail: two checks at once on one kit can interleave attempts. Upgrade: a kit lock file.
    """
    if not os.path.lexists(folder / "CHECK.md"):
        return [], ""
    state = _state(folder)
    if state is None or (state is not False and state.get("build") != digest):
        return [], ""
    if state is False:
        return [], HISTORY_UNREADABLE
    attempts = _attempts(state.get("attempts"))
    return (attempts, "") if attempts is not None else ([], HISTORY_UNREADABLE)


def _names(ids):
    return ", ".join(ids) or "none"


def _summary(attempt):
    return (
        f"open: {_names(attempt['open'])}; fixed: {_names(attempt['fixed'])}; "
        f"uncomparable: {_names(attempt['uncomparable'])}"
    )


def stop_line(attempt):
    if not attempt["open"] and not attempt["uncomparable"]:
        return "Stop: no actionable gaps remain."
    if attempt["n"] >= CAP:
        return f"Stop: correction cap reached ({CAP} attempts). Review the build by hand."
    if attempt["open"]:
        return "Next: fix the open differences, then rerun this check against the same kit."
    return "Stop: nothing open, but some items could not be compared. Check them by hand."


def attempt_text(attempt):
    total = attempt.get("warning_total", len(attempt["warnings"]))
    lines = [
        f"## Attempt {attempt['n']}",
        "",
        f"Fixed: {_names(attempt['fixed'])}",
        f"Still open: {_names(attempt['open'])}",
        f"Uncomparable: {_names(attempt['uncomparable'])}",
        "",
        attempt["diffs"],
        "## Impeccable detect",
        "",
        (
            f"Impeccable's own findings, a separate tool from Piggyback's reference check. "
            f"{len(attempt['warnings'])} of {total} listed."
            if attempt["impeccable"] == "ran" and len(attempt["warnings"]) < total
            else f"Impeccable's own findings, a separate tool from Piggyback's reference check. "
            f"All {total} listed."
            if attempt["impeccable"] == "ran"
            else f"Impeccable: {attempt['impeccable']}"
        ),
        *attempt["warnings"],
        "",
    ]
    return "\n".join(lines) + "\n"


def tracked_differences(attempt):
    """Keep open, anchor-blocked, or previously tracked uncomparable concepts eligible."""
    return set(attempt.get("tracked", ())) or (
        set(attempt["open"]) | set(attempt.get("anchor_uncomparable", ()))
    )


def _stored(attempt):
    """What a later check needs from an attempt: ids and counts, never page or tool text."""
    return {
        **{key: attempt[key] for key in ("n", *IDS)},
        "warnings": min(
            attempt.get("warning_total", len(attempt.get("warnings", []))), WARNINGS_TOTAL_MAX
        ),
        "anchors": attempt.get("anchors", {}),
        "anchor_uncomparable": sorted(attempt.get("anchor_uncomparable", ())),
        "anchor_repeated": sorted(attempt.get("anchor_repeated", ())),
        "tracked": sorted(attempt.get("tracked", ())),
    }


def _check_text(digest, earlier, current, note, host):
    past = [f"Attempt {a['n']} (earlier): {_summary(a)}" for a in earlier]
    head = (
        f"# Check\n\nBuild:\n{fingerprints.page_data(host)}\n\nFrozen reference: "
        "fingerprint.json (checks never refresh it).\n\n"
    )
    body = head + "".join(f"{line}\n" for line in past) + ("\n" if past else "")
    body += (f"{note}\n\n" if note else "") + attempt_text(current) + stop_line(current) + "\n"
    state = {"build": digest, "attempts": [*earlier, _stored(current)]}
    return body + MARKER + json.dumps(state) + " -->\n"


_anchor_digests = gap_mod.anchor_digests


def _cut_anchor_concepts(build):
    return {
        concept
        for name, (_, concept) in gap_mod.ANCHORS.items()
        if (anchor := fingerprints.anchor(build, name)) is not None
        and (path := anchor.get("path")) is not None
        and path.startswith("#cut>")
    }


def _unnamed_anchor_concepts(build):
    return {
        concept
        for name, (_, concept) in gap_mod.ANCHORS.items()
        if (anchor := fingerprints.anchor(build, name)) is not None
        and (path := anchor.get("path")) is not None
        and not path.startswith("#cut>")
        and path.startswith("html:1>")
        and any(step.startswith("*:") for step in path.split(">"))
    }


def _repeated_anchor_concepts(build):
    return {
        concept
        for name, (_, concept) in gap_mod.ANCHORS.items()
        if (anchor := fingerprints.anchor(build, name)) is not None
        and anchor.get("repeated") is True
    }


def _anchor_notes(build, fixed, prior_anchors, digests):
    moved = {
        concept
        for concept in fixed
        if concept in digests
        and prior_anchors is not None
        and concept in prior_anchors
        and prior_anchors[concept] != digests[concept]
    }
    cut = _cut_anchor_concepts(build) & fixed
    unnamed = _unnamed_anchor_concepts(build) & fixed
    repeated = _repeated_anchor_concepts(build) & fixed
    labels = {concept: label for _, (label, concept) in gap_mod.ANCHORS.items()}
    notes = _anchor_note_lines(
        labels,
        moved,
        "can't compare this round. The check matched a different build element than last time; "
        "the next check compares again.",
    )
    notes += _anchor_note_lines(
        labels,
        cut,
        "can't compare. The matched build element sits more than 32 levels deep, "
        "so the check can't tell it is the same element.",
    )
    notes += _anchor_note_lines(
        labels,
        unnamed,
        "can't compare. A tag name on the matched build element's path was too long or unusual "
        "to record, so the check can't tell it is the same element.",
    )
    notes += _anchor_note_lines(
        labels,
        repeated,
        "can't compare. Another build element has the same tag and text, "
        "so the check can't tell it is the same element.",
    )
    return moved, cut | unnamed | repeated, notes


def _anchor_note_lines(labels, concepts, message):
    return "".join(f"- {labels[concept]}: {message}{chr(10)}" for concept in sorted(concepts))


def compare(ref, build, before, prior_anchors=None, prior_repeated=()):
    """The gap check: differences open now, those fixed since before, and those not comparable.
    An open difference is actionable even when another metric of it is missing."""
    pins = gap_mod.gap(ref, build)
    now = gap_mod.differing(pins)
    fixed = gap_mod.fixed(before, now, ref, build)
    digests = _anchor_digests(build)
    if prior_anchors is not None:
        digests.update(
            {
                concept: digest
                for concept, digest in prior_anchors.items()
                if concept in before and concept not in digests
            }
        )
    moved, cut, notes = _anchor_notes(build, fixed, prior_anchors, digests)
    repeated = _repeated_anchor_concepts(build)
    newly_unique = (set(prior_repeated) - repeated) & fixed
    labels = {concept: label for _, (label, concept) in gap_mod.ANCHORS.items()}
    notes += _anchor_note_lines(
        labels,
        newly_unique,
        "can't compare this round. The check matched a different build element than last time; "
        "the next check compares again.",
    )
    moved |= newly_unique
    uncomparable = gap_mod.compared(ref, ref) - gap_mod.compared(ref, build) - now
    uncomparable |= moved | cut
    fixed -= moved | cut
    tracked = now | moved | cut | (set(before) & uncomparable)
    carried = (repeated | (set(prior_repeated) & (uncomparable - newly_unique))) & tracked
    diffs = gap_mod.render(pins) + notes
    return {
        "open": sorted(now),
        "fixed": sorted(fixed),
        "uncomparable": sorted(uncomparable),
        "anchor_uncomparable": sorted(moved | cut),
        "anchor_repeated": sorted(carried),
        "tracked": sorted(tracked),
        "diffs": diffs,
        "anchors": digests,
    }


def check(kit_dir, build_url, *, workspace=None, allow_loopback=False):
    """Measure a build against the kit's frozen fingerprint, run Impeccable on the workspace and
    write CHECK.md (atomically). Returns CHECK.md's path. Operator-only: a build URL and a
    workspace path come from the person running it, never from a page or an agent.

    Every kit file is read through a checked descriptor and must match kit.json's digest. The
    workspace is copied and bounded before the build is measured.
    """
    folder = Path(kit_dir)
    files = verified(folder, FROZEN)
    ref = parse_fingerprint(files["fingerprint.json"])
    viewport = ref_viewport(ref)
    url = check_url(build_url, allow_loopback)
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()
    earlier, note = _history(folder, digest)
    if len(earlier) >= CAP:
        raise ValueError(CAP_REACHED)
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp) / "site"
        stage.mkdir()
        _write_name(
            stage / "DESIGN.md",
            brief_mod.stage_design(ref, utf8_text(files["DESIGN.md"], "DESIGN.md")).encode("utf-8"),
        )
        skipped = None
        copy_notes = ""
        if workspace is not None:
            try:
                copy_notes = _copy_tree(Path(workspace), stage)
            except WorkspaceTooLarge as exc:
                skipped = str(exc)
        build = _measure_build(url, viewport, allow_loopback)
        build_viewport = viewport_record(build["capture"])
        refuse_viewport(build_viewport)
        before = tracked_differences(earlier[-1]) if earlier else set()
        current = {
            "n": len(earlier) + 1,
            **compare(
                ref,
                build,
                before,
                earlier[-1].get("anchors") if earlier else None,
                earlier[-1].get("anchor_repeated", ()) if earlier else (),
            ),
            **_detect(stage, workspace, skipped, ref),
        }
    notes = " ".join(filter(None, [note, copy_notes]))
    text = _check_text(digest, earlier, current, notes, urlsplit(url).hostname or "")
    publish_text(folder / "CHECK.md", text)
    return folder / "CHECK.md"
