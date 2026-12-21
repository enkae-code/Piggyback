#!/usr/bin/env python3
"""Exercise the installed Piggyback skill from a fresh HOME."""

import argparse
import functools
import hashlib
import http.server
import json
import os
import platform
import re
import shlex
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib
from pathlib import Path, PureWindowsPath
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from piggyback import gap as gap_mod  # noqa: E402
from piggyback import kit as kit_mod  # noqa: E402
from piggyback import tools  # noqa: E402
from piggyback.glossary import CIRCLED, TERMS  # noqa: E402
from piggyback.kit import plain_directory  # noqa: E402


def pinned_spec(skill_text, version):
    found = re.findall(
        r'uvx\s+--from\s+"(piggyback-design\[measure\]==[^"\s]+)"\s+piggyback\b', skill_text
    )
    if not found or len(set(found)) != 1 or found[0] != f"piggyback-design[measure]=={version}":
        raise ValueError("skill does not have one consistent pinned engine spec")
    return found[0]


def browser_install_argv(doctor_output, spec):
    lines = [
        line.partition("Install the browser with: ")[2]
        for line in doctor_output.splitlines()
        if "Install the browser with: " in line
    ]
    expected = ["uvx", "--from", spec, "playwright", "install", "chromium"]
    if len(lines) != 1:
        raise ValueError("expected one browser install command")
    try:
        argv = shlex.split(lines[0])
    except ValueError:
        raise ValueError("invalid browser install command") from None
    if argv != expected:
        raise ValueError("unexpected browser install command")
    return argv


def npm_pins(tools_source):
    return set(
        re.findall(
            r'"install"\s*:\s*"npm install --global --ignore-scripts ([^"\s]+)"', tools_source
        )
    )


def plug_install_argv(line, pins):
    marker = "install with: "
    if marker not in line:
        raise ValueError("no npm install command")
    try:
        argv = shlex.split(line.split(marker, 1)[1])
    except ValueError:
        raise ValueError("invalid npm install command") from None
    if (
        len(argv) != 5
        or argv[:4] != ["npm", "install", "--global", "--ignore-scripts"]
        or argv[4] not in pins
    ):
        raise ValueError("unexpected npm install command")
    return argv


def windows_plug_install_argv(name):
    try:
        argv = shlex.split(tools.PINS[name]["install"])
    except (KeyError, ValueError):
        raise ValueError("unexpected pinned plug install command") from None
    if len(argv) != 5 or argv[:4] != ["npm", "install", "--global", "--ignore-scripts"]:
        raise ValueError("unexpected pinned plug install command")
    return argv


def inherited_plug_findings(output, root):
    return [
        f"doctor-cold: {name} came from outside the clean HOME: {path}"
        for name, path in re.findall(
            r"^(\S+): found at (.+), (?:verified|unverified)", output, re.M
        )
        if not Path(path).is_relative_to(root)
    ]


FOOTPRINT_LABEL = (
    "unique file bytes after the cold pass (each hard-linked file once, links not followed), "
    "not network bytes or allocated disk blocks"
)


def file_snapshot(root):
    """Every regular file under root as (normcased path, identity, size); links are skipped."""
    files = []
    for folder, _dirs, names in os.walk(Path(root).resolve()):  # never enters symlinked dirs
        for name in names:
            path = os.path.join(folder, name)
            info = os.lstat(path)
            if stat.S_ISREG(info.st_mode):
                # some Windows filesystems report st_ino 0; such files count by path
                identity = (info.st_dev, info.st_ino) if info.st_ino else path
                files.append((os.path.normcase(path), identity, info.st_size))
    return files


def unique_bytes(files, folder):
    """Bytes of the snapshot's files under the resolved folder, each identity once."""
    folder = os.path.normcase(str(folder))
    return sum(
        {
            identity: size
            for path, identity, size in files
            if path == folder or path.startswith(folder + os.sep)
        }.values()
    )


def component_footprints(root, files, uv_cache, browsers, npm_prefix, npm_cache):
    components = {}
    for name, folder in (
        ("uv_cache", uv_cache),
        ("browsers", browsers),
        ("npm_prefix", npm_prefix),
        ("npm_cache", npm_cache),
    ):
        folder = Path(folder).resolve()
        item = {"path": str(folder), "size_bytes": None}
        if not folder.is_relative_to(Path(root).resolve()):
            item["outside_clean_root"] = True
        elif not folder.is_dir():
            item["missing"] = True
        else:
            item["size_bytes"] = unique_bytes(files, folder)
        components[name] = item
    return components


def cold_browser_findings(output, allow_preinstalled=False):
    return (
        ["doctor-cold-browser-present"]
        if "browser: starts with sandbox" in output and not allow_preinstalled
        else []
    )


def browser_status(output):
    lines = [line for line in output.splitlines() if line.startswith("browser: ")]
    if len(lines) != 1:
        return None, None
    line = lines[0]
    label = re.search(r"browser: starts with sandbox \(([^)]+)\)", line)
    return line, label.group(1) if label else None


def browser_outcome(cold, install_record, after, after_exit_code=None):
    cold_line, cold_label = browser_status(cold)
    present = (
        cold_line is not None
        and cold_line.startswith("browser: starts with sandbox")
        and cold_label is not None
    )
    browser_label = cold_label or "missing"
    if present:
        return f"preinstalled ({browser_label}), not a cold install", False
    if install_record["argv"] is None:
        report = (
            "missing; browser install not run"
            if "Install the browser with: " in cold
            else "present but did not start; browser install not run"
        )
        return report, False
    if install_record["exit_code"] != 0:
        return "missing, and the browser install failed", False
    after_line, after_label = browser_status(after)
    if (
        after_exit_code == 0
        and after_line is not None
        and after_label is not None
        and after_label.partition(",")[0].strip() == "bundled chromium"
    ):
        return "installed cold", True
    if after_line is not None and after_line.startswith("browser: starts with sandbox"):
        if after_exit_code != 0:
            return "installed, but doctor did not confirm the browser after install", False
        name = after_label or "unnamed"
        return f"installed, but a different browser ({name}) started after install", False
    if after_exit_code != 0 or after_exit_code is None:
        return "installed, but doctor did not confirm the browser after install", False
    return "installed, but the browser did not start after install", False


def doctor_plug_findings(output, root, pins, windows):
    failed = []
    for name, version in sorted(pins.items()):
        prefix = f"{name}: found at "
        lines = [line for line in output.splitlines() if line.startswith(prefix)]
        if len(lines) != 1:
            failed.append(f"doctor-after-{name}")
            continue
        line = lines[0]
        path = line[len(prefix) :].split(",", 1)[0]
        path_type = PureWindowsPath if windows else Path
        if not path_type(path).is_relative_to(path_type(root)):
            failed.append(f"doctor-after-{name}")
        elif windows:
            clause = line[len(prefix) :].partition(",")[2].lstrip()
            if not clause.startswith("unverified: add-on tools aren't verified on Windows yet;"):
                failed.append(f"doctor-after-{name}")
        elif not re.fullmatch(
            re.escape(prefix) + r".+, verified \(" + re.escape(version) + r"\)", line
        ):
            failed.append(f"doctor-after-{name}")
    return failed


def required_image_findings(kit, artifacts):
    required = ("screenshot.png", *(f"scroll/frame-{i}.png" for i in range(6)))
    failures = []
    if not plain_directory(kit) or not plain_directory(kit / "scroll"):
        return list(required)
    if not isinstance(artifacts, dict):
        return list(required)
    for name in required:
        expected = artifacts.get(name)
        if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
            failures.append(name)
            continue
        descriptor = None
        try:
            path = kit / name
            if stat.S_ISLNK(path.lstat().st_mode):
                failures.append(name)
                continue
            descriptor = os.open(
                path,
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0),
            )
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                failures.append(name)
                continue
            digest = hashlib.sha256()
            size = 0
            header = bytearray()
            with os.fdopen(descriptor, "rb") as image:
                descriptor = None
                while chunk := image.read(1024 * 1024):
                    size += len(chunk)
                    digest.update(chunk)
                    if len(header) < 33:
                        header.extend(chunk[: 33 - len(header)])
            png = bytes(header)
            valid_png = (
                len(png) >= 33
                and png[:8] == b"\x89PNG\r\n\x1a\n"
                and struct.unpack(">I", png[8:12])[0] == 13
                and png[12:16] == b"IHDR"
                and zlib.crc32(png[12:29]) == struct.unpack(">I", png[29:33])[0]
                and all(struct.unpack(">II", png[16:24]))
            )
            if not size or digest.hexdigest() != expected or not valid_png:
                failures.append(name)
        except OSError:
            failures.append(name)
        finally:
            if descriptor is not None:
                os.close(descriptor)
    return failures


def kit_stage_findings(stages, windows):
    if not isinstance(stages, dict):
        return ["kit-stages"]
    expected = (
        {"rea": "skipped", "impeccable": "skipped", "craft": "skipped"}
        if windows
        else {"rea": "captured", "impeccable": "done", "craft": "missing"}
    )
    for name, state in expected.items():
        value = stages.get(name)
        actual = value.get("state") if isinstance(value, dict) else value
        reason = value.get("reason") if isinstance(value, dict) else None
        if actual != state or (windows and reason != WINDOWS_IMPECCABLE_REASON):
            return ["kit-stages"]
    return []


WINDOWS_IMPECCABLE_REASON = f"unverified: {tools.WINDOWS_UNVERIFIED}"  # as kit.py writes it


def check_validation_findings(raw, url, windows, *, plugs):
    invalid = ["check-validation"]
    if raw is None or not isinstance(state := kit_mod._parse_state(raw), dict):
        return invalid
    text = raw.decode("utf-8", "replace").replace("\r\n", "\n")
    if any(char != "\n" and len(f"a{char}b".splitlines()) > 1 for char in text):
        return invalid
    lines = text.removesuffix("\n").split("\n")
    attempts = kit_mod._attempts(state.get("attempts"))
    if not lines or not lines[-1].startswith(kit_mod.MARKER):
        return invalid
    if not isinstance(attempts, list) or len(attempts) != 1:
        return invalid
    if state.get("build") != hashlib.sha256(url.encode("utf-8")).hexdigest():
        return invalid

    footer = len(lines) - 1
    structure = [True] * footer
    fence = None
    records = set()
    page_data = set()
    closing_fences = set()
    for index, line in enumerate(lines[:footer]):
        if fence is not None:
            if re.fullmatch(r"`{3,}page-data", line):
                return invalid
            structure[index] = False
            if line == fence:
                fence = None
                closing_fences.add(index)
            elif fence in line:
                # page_data chooses a fence longer than every backtick run in the data.
                return invalid
            continue
        opening = re.fullmatch(r"(`{3,})page-data", line)
        if opening is None:
            if line.lstrip().startswith(("```", "~~~")):
                return invalid
            continue
        fence = opening.group(1)
        page_data.add(index)
        structure[index] = False
        if index == 0 or not lines[index - 1].startswith(
            ("Borrow conflict:", "Possible borrow conflict:")
        ):
            records.add(index)
    if fence is not None:
        return invalid
    for opening in page_data:
        closing = min((i for i in closing_fences if i > opening), default=None)
        if closing is None or not any(lines[i].strip() for i in range(opening + 1, closing)):
            return invalid
    if any(
        structure[i] and line.startswith(kit_mod.MARKER) for i, line in enumerate(lines[:footer])
    ):
        return invalid

    section_starts = [
        i for i, line in enumerate(lines[:footer]) if structure[i] and line.startswith("## ")
    ]
    sections = [
        (
            lines[start],
            start + 1,
            section_starts[n + 1] if n + 1 < len(section_starts) else footer,
        )
        for n, start in enumerate(section_starts)
    ]
    attempt_sections = [item for item in sections if item[0].startswith("## Attempt")]
    if len(attempt_sections) != 1 or attempt_sections[0][0] != "## Attempt 1":
        return invalid
    try:
        attempt_index = next(i for i, item in enumerate(sections) if item[0] == "## Attempt 1")
        differences_index = next(
            i for i, item in enumerate(sections) if item[0] == gap_mod.DIFFERENCES_HEADING
        )
        impeccable_index = next(
            i for i, item in enumerate(sections) if item[0] == "## Impeccable detect"
        )
    except StopIteration:
        return invalid
    if (differences_index, impeccable_index) != (attempt_index + 1, attempt_index + 2):
        return invalid
    if len(sections) != impeccable_index + 1:
        return invalid
    differences_start, differences_end = sections[differences_index][1:]
    matched_line = gap_mod.MATCHED_IN_BUILD.strip()
    no_differences_line = gap_mod.render([]).split("\n")[2]
    unnumbered_labels = {label for label, _ in gap_mod.ANCHORS.values()} | {
        "Accent share",
        "Container width",
        "Motion",
    }
    rendered_open = set(attempts[0]["open"])
    if not rendered_open <= TERMS.keys():
        return invalid
    rendered_open_labels = {TERMS[concept][0]: concept for concept in rendered_open}
    observed_open = set()
    expected_number = 1
    index = differences_start
    while index < differences_end:
        # Without numbered pins, standalone page data is still opaque to the row checks.
        if not rendered_open and not structure[index]:
            index += 1
            continue
        line = lines[index]
        index += 1
        if not line:
            continue
        if line == no_differences_line:
            if rendered_open:
                return invalid
            # Every raw line, fences included: the writer puts nothing beside the all-clear.
            rows = [lines[i] for i in range(differences_start, differences_end) if lines[i].strip()]
            if rows != [no_differences_line]:
                return invalid
            continue
        if any(line.startswith(f"- {label}: ") for label in unnumbered_labels):
            continue

        numbered = re.fullmatch(r"- (\S+) ([^:]+): (.*)", line)
        if not numbered:
            return invalid
        marker, label, detail = numbered.groups()
        expected_marker = (
            CIRCLED[expected_number - 1]
            if expected_number <= len(CIRCLED)
            else f"({expected_number})"
        )
        if marker != expected_marker or label not in rendered_open_labels:
            return invalid
        expected_number += 1
        concept = rendered_open_labels[label]
        detail = detail.strip()
        fenced = concept in gap_mod.FENCED_DETAIL
        if fenced:
            if detail or index not in page_data:
                return invalid
        else:
            if not detail:
                return invalid
            if concept in gap_mod.CONCEPT_ANCHORS:
                if lines[index] != matched_line or index + 1 not in page_data:
                    return invalid
                index += 1
                fenced = True
            elif concept == gap_mod.GROUPED_DETAIL:
                fenced = index in page_data

        if fenced:
            # The first pass paired each opener with its own closer, even for wider fences.
            index += 1
            while index < differences_end and index not in closing_fences:
                index += 1
            index += 1
        if concept not in observed_open:
            if not re.fullmatch(r"  - Why it matters: \S.*", lines[index]):
                return invalid
            index += 1
            observed_open.add(concept)
    if observed_open != rendered_open:
        return invalid
    if not any(
        structure[i] and lines[i].strip() for i in range(differences_start, differences_end)
    ):
        return invalid

    attempt = attempts[0]
    # Only the prefix through the Differences heading is fixed by the URL and footer.
    heading = gap_mod.DIFFERENCES_HEADING
    report = kit_mod._check_text(
        state["build"],
        [],
        {**attempt, "diffs": heading, "impeccable": "ran", "warnings": []},
        "",
        urlsplit(url).hostname or "",
    )
    if not text.startswith(report.partition(heading)[0] + heading + "\n"):
        return invalid

    _, section_start, section_end = sections[impeccable_index]
    top = [i for i in range(section_start, section_end) if structure[i]]
    top = sorted(set(top) | {i for i in records if section_start <= i < section_end})
    content = [i for i in top if structure[i] and lines[i].strip()]
    if len(content) < 2:
        return invalid
    status_index, terminal_index = content[0], content[-1]
    expected_terminal = kit_mod.stop_line({key: attempt[key] for key in ("n", *kit_mod.IDS)})
    if lines[terminal_index] != expected_terminal:
        return invalid
    terminals = [i for i in top if re.match(r"(?:Stop|Next):", lines[i])]
    if terminals != [terminal_index]:
        return invalid

    if windows and (lines[status_index] == f"Impeccable: skipped: {WINDOWS_IMPECCABLE_REASON}"):
        if attempt.get("warnings") != 0:
            return invalid
        section_records = [i for i in records if section_start <= i < section_end]
        if len(content) != 2 or section_records:
            return invalid
        return []
    if not plugs and lines[status_index].startswith(
        ("Impeccable: not run: ", "Impeccable: skipped: ")
    ):
        section_records = [i for i in records if section_start <= i < section_end]
        return (
            []
            if attempt.get("warnings") == 0 and len(content) == 2 and not section_records
            else invalid
        )
    if windows:
        return invalid

    count_line = lines[status_index]
    prefix = "Impeccable's own findings, a separate tool from Piggyback's reference check. "
    match = re.fullmatch(re.escape(prefix) + r"(?:All (\d+)|(\d+) of (\d+)) listed\.", count_line)
    if match is None:
        return invalid
    if not isinstance(attempt.get("warnings"), int):
        return invalid
    total = attempt["warnings"]
    section_records = [i for i in records if section_start <= i < section_end]
    if any(not status_index < index < terminal_index for index in section_records):
        return invalid
    unreadable_records = [i for i in top if lines[i] == "unreadable finding"]
    count = len(section_records)
    count += len(unreadable_records)
    expected = min(total, kit_mod.DETECT_MAX)
    valid_count = count == expected
    if match.group(1) is not None:
        valid_count = valid_count and expected == total and int(match.group(1)) == expected
    else:
        valid_count = (
            valid_count
            and expected < total
            and int(match.group(2)) == expected
            and int(match.group(3)) == total
        )
    allowed = {status_index, terminal_index}
    mark_indices = set()
    previous_item = None
    for i in top:
        if i in allowed or not lines[i].strip():
            continue
        if lines[i].startswith(("Borrow conflict:", "Possible borrow conflict:")):
            if (
                (previous_item not in section_records and previous_item not in mark_indices)
                or i - 1 not in closing_fences | mark_indices
                or i + 1 not in page_data
            ):
                return invalid
            allowed.add(i)
            mark_indices.add(i)
            previous_item = i
        elif lines[i] == "unreadable finding":
            allowed.add(i)
            previous_item = i
        elif i in section_records:
            previous_item = i
        else:
            return invalid
    return [] if valid_count else invalid


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


_run_state = {}


def main():
    _run_state.clear()
    try:
        return _main()
    except Exception as exc:
        out = _run_state.get("out")
        if out is None:
            print(f"harness error: {type(exc).__name__}: {exc}", file=sys.stderr)
        else:
            records = _run_state.get("records", [])
            failures = sorted(
                set(
                    _run_state.get("failures", []) + [f"harness-error: {type(exc).__name__}: {exc}"]
                )
            )
            summary = _run_state.get("summary", {})
            summary.update(steps=records, failures=failures)
            try:
                (out / "clean-install.json").write_text(
                    json.dumps(summary, indent=2) + "\n", encoding="utf-8"
                )
            except OSError:
                print(f"harness error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        root = _run_state.get("root")
        if root is not None:
            shutil.rmtree(root, ignore_errors=True)


def _main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--wheel-dir", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--plugs", action="store_true")
    parser.add_argument("--allow-preinstalled-browser", action="store_true")
    args = parser.parse_args()
    repo, wheel_dir, out = (p.resolve() for p in (args.repo, args.wheel_dir, args.out))
    wheels = (
        list(wheel_dir.glob("piggyback_design-*-py3-none-any.whl")) if wheel_dir.is_dir() else []
    )
    if len(wheels) != 1 or out.exists():
        parser.error("wheel-dir must contain exactly one matching wheel and out must not exist")
    match = re.fullmatch(r"piggyback_design-(.+)-py3-none-any\.whl", wheels[0].name)
    if not match:
        parser.error("invalid wheel filename")
    version = match.group(1)
    out.mkdir(parents=True)
    _run_state["out"] = out
    root = Path(tempfile.mkdtemp(prefix="pb-clean-"))
    _run_state["root"] = root
    for name in ("home", "tmp", "project", "site"):
        (root / name).mkdir()
    home = root / "home"
    prefix = home / ".npm-global"
    env = {
        key: os.environ[key]
        for key in ("PATH", "SYSTEMROOT", "COMSPEC", "PATHEXT", "WINDIR")
        if key in os.environ and (key == "PATH" or os.name == "nt")
    }
    inherited = set(env)
    env.update(
        HOME=str(home),
        TMPDIR=str(root / "tmp"),
        TEMP=str(root / "tmp"),
        TMP=str(root / "tmp"),
        UV_FIND_LINKS=str(wheel_dir),
        npm_config_prefix=str(prefix),
        npm_config_update_notifier="false",
        DISABLE_TELEMETRY="1",
    )
    if os.name == "nt":
        env.update(
            USERPROFILE=str(home),
            APPDATA=str(home / "AppData/Roaming"),
            LOCALAPPDATA=str(home / "AppData/Local"),
        )
        npm_bin = prefix
    else:
        env["LANG"] = "C.UTF-8"
        npm_bin = prefix / "bin"
    env["PATH"] = str(npm_bin) + os.pathsep + env.get("PATH", "")
    for path in (prefix, home / "AppData/Roaming", home / "AppData/Local"):
        if path != prefix and os.name != "nt":
            continue
        path.mkdir(parents=True, exist_ok=True)

    records, failures = [], []
    _run_state.update(
        records=records,
        failures=failures,
        summary={
            "version": version,
            "environment_keys": sorted(env),
            "environment_values": {k: v for k, v in env.items() if k not in inherited},
            "findings": [],
            "node": "unavailable",
            "uv": "unavailable",
            "platform": platform.platform(),
            "browser_cold": False,
            "home_sizes_bytes": {
                "label": FOOTPRINT_LABEL,
                "entries": {},
                "total": 0,
            },
            "component_footprints_bytes": {},
            "spans_seconds": {},
        },
    )

    def step(
        name, argv=None, *, cwd=root / "project", timeout=300, input_text=None, acceptable=(0,)
    ):
        started = time.monotonic()
        record = {"name": name, "argv": argv, "exit_code": None, "seconds": 0.0, "output": ""}
        try:
            if argv is not None:
                result = subprocess.run(
                    argv,
                    cwd=cwd,
                    env=env,
                    input=input_text,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    timeout=timeout,
                    check=False,
                )
                record.update(exit_code=result.returncode, output=result.stdout)
                if result.returncode not in acceptable:
                    failures.append(name)
            else:  # a step with no command: acceptable=() records why it could not run
                record.update(exit_code=0 if acceptable else None, output=input_text or "")
                if input_text is None or not acceptable:
                    failures.append(name)
        except subprocess.TimeoutExpired as exc:
            record.update(
                output=(
                    (exc.stdout or b"").decode("utf-8", "replace")
                    if isinstance(exc.stdout, bytes)
                    else (exc.stdout or "")
                )
                + "\ntimed out",
                exit_code=None,
            )
            failures.append(name)
        except (OSError, TypeError) as exc:
            record.update(output=f"failed to start: {exc}", exit_code=None)
            failures.append(name)
        record["seconds"] = round(time.monotonic() - started, 3)
        record["state"] = "failed" if name in failures else "passed"
        records.append(record)
        (out / f"{len(records):02d}-{name}.log").write_text(
            json.dumps(record["argv"])
            + "\n"
            + str(record["exit_code"])
            + "\n"
            + str(record["seconds"])
            + "\n"
            + record["output"],
            encoding="utf-8",
        )
        return record["output"]

    spans = {}
    t = time.monotonic()
    npx = shutil.which("npx", path=env["PATH"])
    step(
        "skills-add",
        [
            npx,
            "--yes",
            "skills@1.9.0",
            "add",
            str(repo),
            "--skill",
            "piggyback",
            "-a",
            "claude-code",
            "-y",
        ]
        if npx
        else None,
        cwd=root / "project",
        timeout=900,
    )
    installed = root / "project/.claude/skills/piggyback/SKILL.md"
    try:
        if installed.read_bytes() != (repo / "skills/piggyback/SKILL.md").read_bytes():
            raise ValueError("installed skill differs")
        spec = pinned_spec(installed.read_text(encoding="utf-8"), version)
        step("spec", input_text=spec)
    except (OSError, ValueError) as exc:
        spec = None
        step("spec", input_text=str(exc), acceptable=())
    engine = f"piggyback-design[measure] @ {wheels[0].as_uri()}"
    doctor_cmd = ["uvx", "--from", engine, "piggyback", "doctor"] if spec else None
    cold = step("doctor-cold", doctor_cmd, timeout=300, acceptable=(0, 1)) if doctor_cmd else ""
    browser_present = "browser: starts with sandbox" in cold
    cold_exit = records[-1]["exit_code"]
    cold_status, _ = browser_status(cold)
    browser_diagnosed_missing = (
        cold_exit == 1
        and cold_status is not None
        and cold_status.startswith("browser: FAILED ")
        and "executable doesn't exist" in cold_status.partition("bundled chromium:")[2].lower()
    )
    label = re.search(r"browser: starts with sandbox \(([^)]+)\)", cold)
    browser_label = label.group(1) if label else "missing"
    findings = cold_browser_findings(cold, args.allow_preinstalled_browser)
    if (
        not browser_present
        and not args.allow_preinstalled_browser
        and not browser_diagnosed_missing
    ):
        findings.append("doctor-cold-browser-missing-diagnosis")
    failures.extend(findings)
    inherited_findings = inherited_plug_findings(cold, root)
    findings.extend(inherited_findings)
    if args.plugs:
        failures.extend(inherited_findings)
    if browser_present:
        state = (
            f"browser preinstalled ({browser_label}); allowed by --allow-preinstalled-browser"
            if args.allow_preinstalled_browser
            else "browser already present"
        )
        step("browser-install", input_text=state)
    elif not browser_diagnosed_missing:
        step(
            "browser-install",
            input_text="not run: doctor did not report a missing bundled browser",
            acceptable=(),
        )
    else:
        try:
            argv = browser_install_argv(cold, spec)
        except ValueError as exc:
            step("browser-install", input_text=f"not run: {exc}", acceptable=())
        else:
            step("browser-install", argv, timeout=900)
    pins = npm_pins((repo / "piggyback/tools.py").read_text(encoding="utf-8"))
    if args.plugs:
        npm = shutil.which("npm", path=env["PATH"]) or "npm"
        if os.name == "nt":
            for name in ("impeccable", "rea"):
                argv = windows_plug_install_argv(name)
                step("plug-" + argv[-1].split("@")[0], [npm, *argv[1:]], timeout=900)
        else:
            for line in cold.splitlines():
                if "missing (optional stage); install with:" not in line:
                    continue
                if "craft-anything-cli" in line:
                    step(
                        "plug-craft-anything-cli",
                        input_text=(
                            "not installed by the gate: doctor prints a release link, not a command"
                        ),
                    )
                    continue
                try:
                    argv = plug_install_argv(line, pins)
                except ValueError as exc:
                    step("plug-invalid", input_text=str(exc), acceptable=())
                else:
                    step("plug-" + argv[-1].split("@")[0], [npm, *argv[1:]], timeout=900)
    after = step("doctor-after", doctor_cmd, timeout=300) if doctor_cmd else ""
    after_exit_code = records[-1]["exit_code"] if doctor_cmd else None
    after_line, after_label = browser_status(after)
    if not (
        after_line is not None
        and after_line.startswith("browser: starts with sandbox")
        and (
            after_label is not None
            and after_label.partition(",")[0].strip() == "bundled chromium"
            or args.allow_preinstalled_browser
        )
    ):
        failures.append("doctor-after-browser")
    if args.plugs:
        plug_versions = {
            name: next(package.partition("@")[2] for package in pins if package.startswith(prefix))
            for name, prefix in (("impeccable", "impeccable@"), ("rea", "rea-agents@"))
        }
        failed_plugs = doctor_plug_findings(after, root, plug_versions, windows=os.name == "nt")
        failures.extend(failed_plugs)
    spans["setup"] = round(time.monotonic() - t, 3)

    shutil.copyfile(repo / "tests/fixtures/kit-motion.html", root / "site/index.html")
    server = http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), functools.partial(QuietHandler, directory=str(root / "site"))
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/"
    node = shutil.which("node", path=env["PATH"])
    uv = shutil.which("uv", path=env["PATH"])
    versions = {}
    for name, executable in (("node", node), ("uv", uv)):
        if executable:
            try:
                result = subprocess.run(
                    [executable, "--version"],
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=30,
                    check=False,
                )
                versions[name] = result.stdout.strip()
            except (OSError, subprocess.TimeoutExpired):
                versions[name] = "unavailable"
        else:
            versions[name] = "missing"
    t = time.monotonic()
    sizes = {}
    home_total = 0
    components = {}
    cold_manifest_snapshot = None
    cold_check_snapshot = None
    for label, folder in (("cold", "kit-1"), ("warm", "kit-2")):
        kit = root / folder
        cmd = (
            [
                "uvx",
                "--from",
                engine,
                "piggyback",
                "kit",
                url,
                "--allow-loopback",
                "--out",
                str(kit),
                "--request",
                "Build this page",
            ]
            if spec
            else None
        )
        step(f"kit-{label}", cmd, timeout=600) if cmd else None
        manifest_snapshot = None
        stages_passed = False
        try:
            if not plain_directory(kit):
                raise ValueError("kit root is not a plain directory")
            raw_manifest = kit_mod.read_plain(kit / "kit.json", kit_mod.KIT_JSON_MAX)
            if raw_manifest is None:
                raise ValueError("kit.json is not a plain file")
            data = kit_mod._kit_json(raw_manifest)
            if data.get("piggyback") != version:
                raise ValueError("kit version mismatch")
            records[-1]["stages"] = data.get("stages", {})
            stages_passed = True
            if args.plugs:
                stages_passed = not kit_stage_findings(
                    data.get("stages", {}), windows=os.name == "nt"
                )
                if not stages_passed:
                    failures.append(f"kit-{label}-stages")
            manifest_snapshot = raw_manifest
        except (OSError, ValueError):
            failures.append(f"kit-{label}-validation")
            if records and records[-1]["name"] == f"kit-{label}":
                records[-1]["stage_state"] = "failed"
        if manifest_snapshot is not None:
            image_failures = required_image_findings(kit, data.get("artifacts"))
            if image_failures:
                failures.append(f"kit-{label}-images")
                records[-1]["images"] = image_failures
        check_cmd = (
            [
                "uvx",
                "--from",
                engine,
                "piggyback",
                "kit",
                "check",
                "--kit",
                str(kit),
                "--build",
                url,
                "--allow-loopback",
                "--workspace",
                str(root / "site"),
            ]
            if spec and plain_directory(kit)
            else None
        )
        if spec and check_cmd is None:
            failures.append(f"kit-{label}-validation")
        step(f"check-{label}", check_cmd, timeout=600) if check_cmd else None
        try:
            check_snapshot = (
                kit_mod.read_plain(kit / "CHECK.md", kit_mod.CHECK_MAX)
                if plain_directory(kit)
                else None
            )
        except (OSError, ValueError):
            check_snapshot = None
        check_valid = check_snapshot is not None and not check_validation_findings(
            check_snapshot,
            url,
            windows=os.name == "nt",
            plugs=args.plugs,
        )
        if not check_valid:
            failures.append(f"check-{label}-validation")
        check_step_passed = f"check-{label}" not in failures
        spans[label] = round(time.monotonic() - t, 3)
        if label == "cold":
            cold_manifest_snapshot = (
                manifest_snapshot
                if manifest_snapshot is not None
                and f"kit-{label}" not in failures
                and "kit-cold-images" not in failures
                and stages_passed
                else None
            )
            cold_check_snapshot = check_snapshot if check_valid and check_step_passed else None

            def configured_path(argv, fallback):
                executable = shutil.which(argv[0], path=env["PATH"])
                if not executable:
                    return fallback
                try:
                    result = subprocess.run(
                        [executable, *argv[1:]],
                        env=env,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=30,
                        check=False,
                    )
                except (OSError, subprocess.TimeoutExpired):
                    return fallback
                return (
                    Path(result.stdout.strip())
                    if result.returncode == 0 and result.stdout.strip()
                    else fallback
                )

            uv_cache = configured_path(["uv", "cache", "dir"], root / "uv-cache-missing")
            npm_cache = configured_path(
                ["npm", "config", "get", "cache"], root / "npm-cache-missing"
            )
            browser_dirs = list(root.rglob("ms-playwright"))
            browsers = browser_dirs[0] if browser_dirs else root / "ms-playwright-missing"
            files = file_snapshot(root)  # one walk after the cache probes feeds every total
            real_home = home.resolve()
            sizes = {item.name: unique_bytes(files, item) for item in real_home.iterdir()}
            home_total = unique_bytes(files, real_home)
            components = component_footprints(root, files, uv_cache, browsers, prefix, npm_cache)
            t = time.monotonic()  # the warm pass starts after cold footprint collection
    server.shutdown()
    server.server_close()

    browser_install = next(record for record in records if record["name"] == "browser-install")
    browser_report_text, browser_is_cold = browser_outcome(
        cold, browser_install, after, after_exit_code
    )
    summary = {
        "version": version,
        "environment_keys": sorted(env),
        "environment_values": {k: v for k, v in env.items() if k not in inherited},
        "findings": findings,
        "node": versions["node"],
        "uv": versions["uv"],
        "platform": platform.platform(),
        "browser_cold": browser_is_cold,
        "home_sizes_bytes": {
            "label": FOOTPRINT_LABEL,
            "entries": sizes,
            "total": home_total,
        },
        "component_footprints_bytes": components,
        "spans_seconds": spans,
        "steps": records,
        "failures": sorted(set(failures)),
    }
    _run_state["summary"] = summary
    if cold_check_snapshot is not None:
        (out / "CHECK.md").write_bytes(cold_check_snapshot)
    if cold_manifest_snapshot is not None:
        (out / "kit.json").write_bytes(cold_manifest_snapshot)
    (out / "clean-install.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    rows = []
    for record in records:
        output = record["output"].strip().replace("|", "&#124;").replace("\n", "<br>")
        rows.append(
            f"| {record['name']} | {record['exit_code']} | {record['seconds']} | {output} |"
        )
    component_lines = [
        f"- {name}: "
        + (
            f"{item['size_bytes']} bytes ({item['path']})"
            if item["size_bytes"] is not None
            else (
                "not measured (outside clean root): "
                if item.get("outside_clean_root")
                else "not measured (missing): "
            )
            + item["path"]
        )
        for name, item in components.items()
    ]
    (out / "clean-install.md").write_text(
        "# Clean install\n\nBrowser: "
        + browser_report_text
        + "\n\nHosted runner images are not bare machines. Sizes are "
        + FOOTPRINT_LABEL
        + ". HOME total: "
        + str(summary["home_sizes_bytes"]["total"])
        + " bytes.\n\nComponent footprint:\n"
        + "\n".join(component_lines)
        + "\n\n| Step | Exit | Seconds | Output / state |\n"
        "|---|---:|---:|---|\n" + "\n".join(rows) + "\n",
        encoding="utf-8",
    )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
