"""Pure status mapping for the prototype's read-only Plugs panel."""

import re

from .kit import CHECK_NOT_RUN

_ATTEMPTS = re.compile(r"(?m)^## Attempt \d+\s*$")
_IMPECCABLE = re.compile(r"(?m)^Impeccable: (skipped|failed): ([^\r\n]*)$")
_LISTED = re.compile(r"(?:All (\d+) listed\.|(\d+) of (\d+) listed\.)")


def _stage(stage, *, craft=False):
    state = stage.get("state")
    if state == "done":
        if not craft:
            return "done", stage.get("version", "")
        changed = stage.get("changed_steps", [])
        return ("done, findings", str(len(changed))) if changed else ("done, no findings", "")
    if state == "captured":
        return "done", stage.get("version", "")
    if state in ("skipped", "failed"):
        return state, stage.get("reason", "")
    if state == "missing":
        return "not installed when the kit was made", ""
    return "not installed when the kit was made", ""


def _attempt_impeccable(text):
    status = _IMPECCABLE.search(text)
    if status:
        return status[1], status[2]
    lines = [
        line for line in text.splitlines() if line.startswith("Impeccable") or " listed." in line
    ]
    listed = _LISTED.search("\n".join(lines))
    if not listed:
        return "failed", "unrecognized check result"
    total = int(listed[1] or listed[3])
    return ("done, no findings", "") if total == 0 else ("done, findings", str(total))


def _check_impeccable(check_md):
    if not check_md or check_md == CHECK_NOT_RUN:
        return None
    attempts = list(_ATTEMPTS.finditer(check_md))
    return _attempt_impeccable(check_md[attempts[-1].start() :]) if attempts else None


def kit_plug_states(stages, check_md):
    """Map kit-time stages and the last CHECK.md attempt to one state per tool."""
    stages = stages if isinstance(stages, dict) else {}
    impeccable = _stage(stages.get("impeccable", {}))
    checked = _check_impeccable(check_md)
    return {
        "craft-anything-cli": _stage(stages.get("craft", {}), craft=True),
        "rea": _stage(stages.get("rea", {})),
        "impeccable": checked
        or (("not in this kit's check", impeccable[1]) if impeccable[0] == "done" else impeccable),
    }
