"""Gap between a reference and a build: numbered pins on anchors both pages have.

Page-level comparison only. Pins never claim that one element matches another; each anchor is
compared with itself, and a missing anchor is reported as not found, never guessed.
"""

import hashlib
import re
from dataclasses import dataclass

from . import fingerprint as fp
from .glossary import note

# anchor -> (label, glossary concept): each anchor explains its own type, never another's.
ANCHORS = {
    "heading": ("Heading", "heading_type"),
    "body": ("Body text", "body_type"),
    "cta": ("Primary button", "button_type"),
    "nav": ("Navigation", "nav_type"),
    "card": ("Repeated card", "card_type"),
}
CONCEPT_ANCHORS = frozenset(concept for _, concept in ANCHORS.values())
PX_TOLERANCE = 1.0  # the plan's pin gate: a value within 1px is right
SHARE_TOLERANCE = 0.02  # ... and a share within 2% is right
TRACKING_TOLERANCE = 0.01  # em
MATCHED_IN_BUILD = "\nmatched in the build:\n"  # the screen cuts a pin's detail here
FENCED_DETAIL = ("motion_only_one_page", "motion_reach")
GROUPED_DETAIL = "reduced_motion"  # inline count, followed by a fence only for measured groups


DIFFERENCES_HEADING = "## Differences (build → reference)"


@dataclass(frozen=True)
class Pin:
    number: int | None  # None for a "not found" entry
    concept: str | None  # None for a "not found" entry: nothing to explain, nothing to compare
    detail: str
    ref_box: dict | None
    build_box: dict | None
    limit: bool = False  # unnumbered only: a comparison limit (couldn't compare), not an absence


def _absent(label, ref_value, build_value):
    """Not-found text naming the side(s) that lack the value. Call only when one side is None."""
    sides = [
        side for side, value in (("reference", ref_value), ("build", build_value)) if value is None
    ]
    return f"{label}: not found on the {' and the '.join(sides)} — can't compare"


def _type_gap(label, location, ref_anchor, build_anchor, sizes):
    """Pin detail when an anchor's type or tracking differs by more than tolerance, else None.

    The pin reads current build -> reference target, as the plan's examples do.
    """
    rf, bf = sizes
    rl, bl = _metric(ref_anchor, "line_height"), _metric(build_anchor, "line_height")
    rt, bt = _metric(ref_anchor, "letter_spacing"), _metric(build_anchor, "letter_spacing")
    size_differs = abs(rf - bf) > PX_TOLERANCE
    # A metric either page left unmeasured is never compared; `_lost` notices the build's.
    line_differs = rl is not None and bl is not None and abs(rl - bl) > PX_TOLERANCE
    tracking_differs = (
        rt is not None and bt is not None and abs(rt / rf - bt / bf) > TRACKING_TOLERANCE
    )
    if not (size_differs or line_differs or tracking_differs):
        return None

    def type_text(size, line):
        return f"{fp.fmt(size)}/{'normal' if line is None else fp.fmt(line)}"

    detail = f"{label} at {location}: {type_text(bf, bl)} → {type_text(rf, rl)}"
    if tracking_differs:
        detail += f", tracking {bt / bf:.2f}em → {rt / rf:.2f}em"
    return detail


def anchor_digests(build):
    return {
        concept: hashlib.sha256(
            (
                f"{anchor.get('tag', '')}\0"
                + (
                    ""
                    if isinstance(anchor.get("text_digest"), str)
                    and re.fullmatch(r"[0-9a-f]{16}", anchor["text_digest"])
                    else str(anchor.get("text", ""))
                )
                + (
                    f"\0{anchor['text_digest']}"
                    if isinstance(anchor.get("text_digest"), str)
                    and re.fullmatch(r"[0-9a-f]{16}", anchor["text_digest"])
                    else ""
                )
                + (f"\0{anchor['path']}" if anchor.get("path") is not None else "")
            ).encode("utf-8")
        ).hexdigest()[:16]
        for name, (_, concept) in ANCHORS.items()
        if (anchor := fp.anchor(build, name)) is not None
    }


def _cut_anchor_concepts(build):
    return {
        concept
        for name, (_, concept) in ANCHORS.items()
        if (anchor := fp.anchor(build, name)) is not None
        and (path := anchor.get("path")) is not None
        and path.startswith("#cut>")
    }


def _unnamed_anchor_concepts(build):
    return {
        concept
        for name, (_, concept) in ANCHORS.items()
        if (anchor := fp.anchor(build, name)) is not None
        and (path := anchor.get("path")) is not None
        and not path.startswith("#cut>")
        and path.startswith("html:1>")
        and any(step.startswith("*:") for step in path.split(">"))
    }


def _repeated_anchor_concepts(build):
    return {
        concept
        for name, (_, concept) in ANCHORS.items()
        if (anchor := fp.anchor(build, name)) is not None and anchor.get("repeated") is True
    }


def anchor_refused(build):
    return (
        _cut_anchor_concepts(build)
        | _unnamed_anchor_concepts(build)
        | _repeated_anchor_concepts(build)
    )


def _anchor_rows(ref, build):
    """Type gaps on anchors both pages have, and (limit, text) unnumbered entries for the rest."""
    rows, absent = [], []
    for name, (label, concept) in ANCHORS.items():
        ref_anchor, build_anchor = fp.anchor(ref, name), fp.anchor(build, name)
        if ref_anchor is None or build_anchor is None:
            absent.append((False, _absent(label, ref_anchor, build_anchor)))
            continue
        if not (_sized(ref, name) and _sized(build, name)):
            absent.append((True, f"{label}: font size not measured — can't compare"))
            continue
        rf, bf = fp.px(ref_anchor.get("font_size")), fp.px(build_anchor.get("font_size"))
        detail = _type_gap(label, name + " anchor", ref_anchor, build_anchor, (rf, bf))
        if detail:
            tag = build_anchor.get("tag") or "unknown tag"
            detail += MATCHED_IN_BUILD + fp.page_data(
                [f'{tag} "{build_anchor.get("text", "")}"'],
                limit=fp.ANCHOR_FIELDS["text"] + len(tag) + 3,
            )
            boxes = (fp.box(ref_anchor.get("box")), fp.box(build_anchor.get("box")))
            rows.append((concept, detail, *boxes))
        absent += [
            (True, f"{label}: {metric.replace('_', ' ')} not measured on the build — can't compare")
            for metric in _lost(ref, build, name)
        ]
    return rows, absent


def _page_rows(ref, build):
    """Accent share and container width, compared at page level, so they carry no boxes."""
    rows, absent = [], []
    ref_share, build_share = (fp.share(fp.get(d, "palette", "accent_share")) for d in (ref, build))
    if ref_share is None or build_share is None:
        absent.append((False, _absent("Accent share", ref_share, build_share)))
    elif abs(round(ref_share - build_share, 4)) > SHARE_TOLERANCE:
        now, target = round(build_share * 100, 1), round(ref_share * 100, 1)
        rows.append(("accent", f"accent share at first screen: {now:g}% → {target:g}%", None, None))

    ref_width, build_width = (fp.number(fp.get(d, "container_width")) for d in (ref, build))
    if ref_width is None or build_width is None:
        absent.append((False, _absent("Container width", ref_width, build_width)))
    elif abs(ref_width - build_width) > PX_TOLERANCE:
        rows.append(
            (
                "container",
                f"Container width at main content column: {fp.fmt(build_width)}px "
                f"→ {fp.fmt(ref_width)}px",
                None,
                None,
            )
        )
    return rows, absent


# Above the longest easing the projection keeps (1,000 linear() stops, about 102,000 characters),
# so two distinct kept easings never both read as None and compare equal.
_IDENTITY_TEXT_MAX = 131_072


def _bounded(value, default):
    return value if isinstance(value, str) and len(value) <= _IDENTITY_TEXT_MAX else default


def _identity(row):
    """Kind, properties and timing: what a motion row is. Its count is shown, not compared."""
    raw_props = row.get("props") if isinstance(row.get("props"), list) else []
    props = tuple(sorted(prop for prop in raw_props if isinstance(prop, str) and len(prop) <= 4096))
    return (
        _bounded(row.get("kind", "unknown"), "unknown"),
        props,
        fp.number(row.get("duration")),
        fp.number(row.get("delay")),
        _bounded(row.get("easing"), None),
    )


def _counts(rows):
    """Element count per identity; rows sharing an identity add up. None when a count is missing."""
    totals = {}
    for row in rows:
        key, count = _identity(row), fp.number(row.get("count"))
        prior = totals.get(key, 0)
        totals[key] = None if count is None or prior is None else prior + count
    return totals


MOTION_PROPERTY_PREVIEW_LIMIT = (
    170  # protects timing and counts from render's 512-character page-data cap
)


def _property_preview(names, custom_text):
    shown = []
    for name in names:
        candidate = shown + [name]
        omitted = len(names) - len(candidate)
        preview = candidate + ([f"{omitted} more"] if omitted else [])
        if custom_text:
            preview.append(custom_text)
        if len(", ".join(preview)) > MOTION_PROPERTY_PREVIEW_LIMIT:
            break
        shown.append(name)
    omitted = len(names) - len(shown)
    if omitted:
        shown.append(f"{omitted} more")
    return ", ".join(shown + ([custom_text] if custom_text else []))


def _signature_props(props):
    names = [fp.page_text(prop, 40) for prop in props if not prop.startswith("--")]
    custom = sum(prop.startswith("--") for prop in props)
    custom_text = f"{custom} custom propert{'y' if custom == 1 else 'ies'}" if custom else None
    return _property_preview(names, custom_text) or "properties not measured"


def _signature_timing(duration, delay):
    if duration is None or delay is None:
        return "timing not measured"
    return f"{fp.fmt(duration)}ms duration, {fp.fmt(delay)}ms delay"


def _signature_base(identity):
    """A motion signature's first line without its count or separate easing line."""
    kind, props, duration, delay, _ = identity
    return (
        f"{fp.page_text(kind, 30)}, {_signature_props(props)}, {_signature_timing(duration, delay)}"
    )


EASING_PREVIEW_LIMIT = 256


def _signature_easing(identity):
    """A longer easing shows its start as a labelled preview, with an id from the whole value so
    two curves that differ later still read differently."""
    easing = identity[4]
    if easing is None:
        return "easing not measured"
    preview = fp.page_text(easing, EASING_PREVIEW_LIMIT)
    if len(easing) <= EASING_PREVIEW_LIMIT:
        return f"easing: {preview}"
    digest = hashlib.sha256(easing.encode("utf-8", "surrogatepass")).hexdigest()[:12]
    return (
        f"easing preview, first {EASING_PREVIEW_LIMIT} of {len(easing)} characters, "
        f"sha256 {digest}: {preview}…"
    )


def _signature_text(identity, count):
    count_text = "count not measured" if count is None else f"{fp.fmt(count)} elements"
    return f"{_signature_base(identity)}, {count_text}\n{_signature_easing(identity)}"


def _valid_motion(page):
    """The page's motion rows that are objects; anything else counts as no motion."""
    rows = fp.get(page, "motion")
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _motion_capped(page):
    rows = _valid_motion(page)
    total = fp.number(fp.get(page, "motion_types"))
    return total > len(rows) if total is not None else len(rows) >= 20


def _absent_rows(counts, other, side):
    """Signatures in `counts` that `other` lacks, as motion rows labelled with `side`."""
    rows = []
    for identity in sorted(counts.keys() - other.keys(), key=str):
        text = _signature_text(identity, counts[identity])
        rows.append(("motion_only_one_page", f"motion signature in whole document, {side}: {text}"))
    return rows


def _count_rows(build_counts, ref_counts):
    """Signatures on both pages whose element counts differ; a missing count is not compared."""
    rows = []
    for identity in sorted(build_counts.keys() & ref_counts.keys(), key=str):
        build_n, ref_n = build_counts[identity], ref_counts[identity]
        if build_n is not None and ref_n is not None and build_n != ref_n:
            rows.append(
                (
                    "motion_reach",
                    f"motion count differs in whole document: {_signature_base(identity)}, "
                    f"{fp.fmt(build_n)} → {fp.fmt(ref_n)} elements\n"
                    f"{_signature_easing(identity)}",
                )
            )
    return rows


def _still(page):
    return fp.number(fp.get(page, "reduced_motion", "still_running"))


def _still_rows(ref, build):
    """Animations still running under reduced motion; only more than the reference is a fix."""
    ref_still, build_still = _still(ref), _still(build)
    if ref_still is not None and build_still is not None and build_still > ref_still:
        groups = fp.get(build, "reduced_motion", "groups") or []
        details = [_still_group_text(group) for group in groups]
        detail = (
            "fix the build: more animations still running with reduced motion requested — "
            f"build: {fp.fmt(build_still)}, reference: {fp.fmt(ref_still)} (whole document)"
            + ("\n" + fp.page_data(details, 512) if details else "")
        )
        return [(GROUPED_DETAIL, detail)]
    return []


def _still_group_text(group):
    duration = group.get("duration")
    duration_text = (
        f"{fp.fmt(duration)}ms" if fp.number(duration) is not None else "unknown duration"
    )
    return (
        f"{group.get('kind')}: {group.get('name') or 'unnamed'}, {duration_text}, "
        f"{group.get('iterations')} iterations — {group.get('count')} elements at "
        f"{group.get('target')}"
    )


def _motion_rows(ref, build):
    """Evidence-shaped motion differences; signatures are compared by kind and properties."""
    ref_rows, build_rows = _valid_motion(ref), _valid_motion(build)
    skipped = _skipped(ref, build)
    ref_counts, build_counts = (
        {key: n for key, n in _counts(page_rows).items() if key not in skipped}
        for page_rows in (ref_rows, build_rows)
    )
    rows = _motion_total_rows(ref, build, ref_rows, build_rows)
    rows += _motion_absence_rows(ref, build, ref_counts, build_counts)
    rows += _count_rows(build_counts, ref_counts)
    rows.extend(
        (
            None,
            f"Motion: the {side} capture has motion whose easing or properties were too long "
            "to record, or whose timing isn't a fixed number of milliseconds, so motion "
            "signatures it could match weren't compared.",
        )
        for page, side in ((ref, "reference"), (build, "build"))
        if skipped and _lossy(page)
    )
    return rows + _still_rows(ref, build)


def _motion_total_rows(ref, build, ref_rows, build_rows):
    rows = []
    ref_total, build_total = (
        fp.number(fp.get(ref, "motion_types")),
        fp.number(fp.get(build, "motion_types")),
    )
    if ref_total is not None and build_total is not None:
        if ref_total != build_total:
            rows.append(
                (
                    "motion_total",
                    "motion signatures in whole document: "
                    f"{fp.fmt(build_total)} → {fp.fmt(ref_total)}",
                )
            )
    elif not _motion_capped(ref) and not _motion_capped(build) and len(ref_rows) != len(build_rows):
        rows.append(
            (
                "motion_total",
                f"motion signatures in whole document: {len(build_rows)} → {len(ref_rows)}",
            )
        )
    return rows


def _motion_cap_note(page, side):
    if not _motion_capped(page):
        return None
    total = fp.number(fp.get(page, "motion_types"))
    suffix = f" ({fp.fmt(total)} in all)" if total is not None else ""
    return (
        None,
        f"Motion: the {side} capture lists only the 20 motion types used by the most "
        f"elements{suffix}, so types beyond those weren't compared.",
    )


def _motion_absence_rows(ref, build, ref_counts, build_counts):
    rows = []
    for page, counts, other, side in (
        (ref, build_counts, ref_counts, "reference"),
        (build, ref_counts, build_counts, "build"),
    ):
        cap_note = _motion_cap_note(page, side)
        if cap_note:
            rows.append(cap_note)
        else:
            rows += _absent_rows(
                counts,
                other,
                f"present in {'build' if page is ref else 'reference'}, absent in {side}",
            )
    return rows


def gap(ref, build):
    """Pins for the differences between a reference and a build fingerprint."""
    anchor_rows, anchor_absent = _anchor_rows(ref, build)
    page_rows, page_absent = _page_rows(ref, build)
    motion = _motion_rows(ref, build)
    motion_rows = [(concept, detail, None, None) for concept, detail in motion if concept]
    # Motion's unnumbered rows are all comparison limits: cut rows and the 20-type cap.
    unnumbered = (
        anchor_absent + page_absent + [(True, detail) for concept, detail in motion if not concept]
    )
    pins = [
        Pin(number, *row) for number, row in enumerate(anchor_rows + page_rows + motion_rows, 1)
    ]
    return pins + [Pin(None, None, text, None, None, limit) for limit, text in unnumbered]


def _sized(page, name):
    anchor = fp.anchor(page, name)
    size = fp.px(anchor.get("font_size")) if anchor else None
    return size is not None and size > 0


def _has_motion(page):
    """A page with no `motion` list is not comparable; an empty list is."""
    return isinstance(fp.get(page, "motion"), list)


def _counts_known(ref, build):
    """Every signature on both pages has a numeric count on both sides."""
    ref_counts, build_counts = _counts(_valid_motion(ref)), _counts(_valid_motion(build))
    if _capped_motion_missing(ref_counts, build_counts, ref, build):
        return False
    return all(
        ref_counts[key] is not None and build_counts[key] is not None
        for key in ref_counts.keys() & build_counts.keys()
    )


def _lossy(page):
    """A motion row whose easing, properties, or timing the projection dropped or cut."""
    return any(row.get("lossy") is True for row in _valid_motion(page))


def _agrees(cut, identity):
    """A cut row agrees with a signature on every field it kept; a lost (None) field matches all."""
    return all(kept is None or kept == field for kept, field in zip(cut, identity, strict=True))


def _cut(page):
    return [_identity(row) for row in _valid_motion(page) if row.get("lossy") is True]


def _matched(cut, keys):
    return {key for key in keys if any(_agrees(lost, key) for lost in cut)}


def _skipped(ref, build):
    """Signatures on either page that a cut row on either page could be: never compared, so two
    rows that differ only in a lost field never compare equal. A capture compared with itself is
    exact."""
    if ref is build:
        return set()
    rows = _valid_motion(ref) + _valid_motion(build)
    return _matched(_cut(ref) + _cut(build), map(_identity, rows))


def _signatures_compared(ref, build):
    """Motion signatures compare unless all of them were skipped, or a build cut row skipped one
    no reference cut row could match. The reference is frozen across checks, so what its own cut
    rows skip was skipped at every check and never pinned; a signature only a build cut row
    skips may hide a pin an earlier check opened, which must never count as fixed."""
    skipped = _skipped(ref, build)
    keys = set(map(_identity, _valid_motion(ref) + _valid_motion(build)))
    return not skipped or (bool(keys - skipped) and skipped <= _matched(_cut(ref), skipped))


def _capped_motion_missing(ref_counts, build_counts, ref, build):
    return bool(
        (ref_counts.keys() - build_counts.keys() and _motion_capped(build))
        or (build_counts.keys() - ref_counts.keys() and _motion_capped(ref))
    )


def _motion_compared(ref, build):
    found = set()
    if _has_motion(ref) and _has_motion(build):
        found |= _motion_concepts_compared(ref, build)
    if _still(ref) is not None and _still(build) is not None:
        found.add("reduced_motion")
    return found


def _motion_concepts_compared(ref, build):
    total = {"motion_total"} if _totals_known(ref, build) or _both_uncapped(ref, build) else set()
    exact = _signatures_compared(ref, build)
    signatures = {"motion_only_one_page"} if exact and _same_or_uncapped(ref, build) else set()
    reach = {"motion_reach"} if _counts_known(ref, build) and exact else set()
    return total | signatures | reach


def _totals_known(ref, build):
    return all(fp.number(fp.get(page, "motion_types")) is not None for page in (ref, build))


def _same_or_uncapped(ref, build):
    """A capture compared with itself is complete."""
    return ref is build or _both_uncapped(ref, build)


def _both_uncapped(ref, build):
    return not _motion_capped(ref) and not _motion_capped(build)


def _metric(anchor, metric):
    """An anchor's line height or letter spacing in px, None when unmeasured. CSS letter-spacing
    `normal` computes to zero, and Chrome reports a zero as `normal`; line-height `normal` depends
    on the font, so only it stays unmeasured."""
    value = anchor.get(metric)
    return 0.0 if metric == "letter_spacing" and value == "normal" else fp.px(value)


def _lost(ref, build, name):
    """The line-height and letter-spacing the reference reports and the build no longer does.
    A metric that went missing is not comparable, so a difference it hid is never counted fixed."""
    ref_anchor, build_anchor = fp.anchor(ref, name), fp.anchor(build, name)
    return [
        metric
        for metric in ("line_height", "letter_spacing")
        if _metric(ref_anchor, metric) is not None and _metric(build_anchor, metric) is None
    ]


def compared(ref, build):
    """Concepts both pages can be compared on, whether or not they differ."""
    found = {
        concept
        for name, (_, concept) in ANCHORS.items()
        if _sized(ref, name) and _sized(build, name) and not _lost(ref, build, name)
    }
    if fp.share(fp.get(ref, "palette", "accent_share")) is not None:
        if fp.share(fp.get(build, "palette", "accent_share")) is not None:
            found.add("accent")
    if fp.number(fp.get(ref, "container_width")) is not None:
        if fp.number(fp.get(build, "container_width")) is not None:
            found.add("container")
    return found | _motion_compared(ref, build)


def partly_compared(ref, build):
    """Signature concepts a cut row kept from being compared in full. They can still open or
    earn fix credit (`compared`), but this check never cleared the signatures it skipped."""
    return {"motion_only_one_page", "motion_reach"} if _skipped(ref, build) else set()


def differing(pins):
    """Concepts with an open difference: what the next check compares against."""
    return {pin.concept for pin in pins if pin.concept is not None}


def fixed(before, now, ref, build):
    """Concepts open at the last check that are closed now, and can still be compared.

    A pin whose element vanished is not fixed: it is not in `compared`.
    """
    return (before - now) & compared(ref, build)


def render(pins):
    """The differences as markdown, numbered to match the pins. Each concept explains once."""
    lines, explained = [], set()
    for pin in pins:
        if pin.number is None:
            lines.append(f"- {pin.detail}")
            continue
        detail = pin.detail
        if pin.concept in FENCED_DETAIL:
            detail = "\n" + fp.page_data(detail.split("\n"), 512)
        lines.append(note(pin.concept, detail, pin.number, why=pin.concept not in explained))
        explained.add(pin.concept)
    body = "\n".join(lines) or "No differences above the thresholds."
    return f"{DIFFERENCES_HEADING}\n\n{body}\n"
