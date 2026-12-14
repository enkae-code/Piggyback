"""BRIEF.md: the measured design of 1 to 3 reference pages. Each reference stays separate."""

import json
import math

from . import fingerprint as fp
from .glossary import TERMS, note

MAX_REFS = 3
NOTE_CHARS = 200
VERDICTS = ("borrow", "avoid")
CONCEPTS = ("type_scale", "palette", "accent", "radius", "spacing", "container", "fonts", "motion")
MAX_NOTES = MAX_REFS * len(CONCEPTS)  # one note per measured row: the screen can never exceed it
TOP = 6
FONT_CAP = 3  # primary families only, most visible first
PALETTE_CAP = 5  # the dominant colours only; a long tail reads as noise
NEAR_RGB = 16  # colours this close in RGB distance read as one colour
NOT_MEASURED = "not measured"
PILL_PX = 999  # radii this large draw a pill whatever the element height
FRAMING = (
    "These are measurements of the public reference pages, not a specification: the agent "
    "decides which values to match."
)
HANDOFF = (
    "These are measurements of the reference pages, not a target. If you use a design skill such "
    "as Impeccable, Hallmark or taste-skill, use it for the method and check its output against "
    "these measurements."
)
MOTION_LIMITS = (
    "- Read without scrolling: motion that starts on scroll is not seen.",
    "- Reduced motion is emulated on the loaded page without a reload: a script that read "
    "matchMedia at load does not reflect it.",
)


def _sizes(rows):
    sizes = [fp.length(value) for value, _ in fp.pairs(rows)]
    # Dedupe after rounding: 13.3333 and 13.34 both print 13.3 (a repeat, or a YAML key clash).
    return sorted({float(fp.fmt(size)) for size in sizes if size is not None}, reverse=True)[:TOP]


def _lengths(rows):
    return ", ".join(f"{fp.fmt(size)}px" for size in _sizes(rows))


def _percent(share):
    return "<1%" if share < 0.01 else f"{round(share * 100)}%"


def _hex(colour):
    red, green, blue, alpha = colour
    text = "#" + "".join(f"{round(channel):02x}" for channel in (red, green, blue))
    return text if alpha >= 1 else f"{text} at {round(alpha * 100)}% opacity"


def _clusters(rows):
    """Near-duplicate colours merged (the first, largest one is kept): [(colour, share)]."""
    found = []
    for value, weight in fp.pairs(rows):
        colour = fp.rgba(value)
        if colour is None:
            continue
        for index, (kept, total) in enumerate(found):
            if math.dist(kept[:3], colour[:3]) <= NEAR_RGB:
                found[index] = (kept, total + weight)
                break
        else:
            found.append((colour, weight))
    return found


def _ranked(ref):
    """(share, role, colour) for the dominant text and background colours, largest first, capped."""
    ranked = [
        (share, role, colour)
        for role, rows in (("background", "background"), ("text", "text"))
        for colour, share in _clusters(fp.get(ref, "palette", rows))
        if share >= 0.005
    ]
    ranked.sort(key=lambda row: -row[0])
    return ranked[:PALETTE_CAP]


def _palette(ref):
    """The few dominant text and background colours by area, roles named, capped at PALETTE_CAP."""
    kept = {"background": [], "text": []}
    for share, role, colour in _ranked(ref):
        kept[role].append(f"{_hex(colour)} ({_percent(share)})")
    return "; ".join(f"{role} {', '.join(items)}" for role, items in kept.items() if items)


def _font_names(rows):
    """Primary family of each stack, most visible first, capped. Fallback names are not listed."""
    shares = {}
    for value, weight in fp.pairs(rows):
        name = fp.primary_font(value)
        if name is not None:
            shares[name] = shares.get(name, 0) + weight
    return sorted(shares, key=lambda name: -shares[name])[:FONT_CAP]


def _fonts(rows, page_blocks):
    names = _font_names(rows)
    if names and page_blocks:
        return "\n" + fp.page_data(", ".join(names), 200, preserve_spaces=True)
    return ", ".join(fp.clean(name, 64, preserve_spaces=True) for name in names)


def _accent(ref):
    found = fp.share(fp.get(ref, "palette", "accent_share"))
    return None if found is None else f"{round(found * 100, 1):g}% of the first screen"


def _container(ref):
    found = fp.number(fp.get(ref, "container_width"))
    return None if found is None else f"{fp.fmt(found)}px"


def _or_unmeasured(value):
    return value or NOT_MEASURED


def _source(ref):
    url = fp.get(ref, "url")
    return url if isinstance(url, str) else "unknown source"


def source_title(ref):
    return fp.clean(_source(ref), 120)


def _text(value, limit):
    return fp.page_text(value, limit) if isinstance(value, str) and value else NOT_MEASURED


def _receipt(ref):
    """The capture receipt as one page-data block, or None when the fingerprint carries none."""
    if not isinstance(fp.get(ref, "capture"), dict):
        return None
    status = fp.number(fp.get(ref, "capture", "status"))
    width, height = (
        fp.number(fp.get(ref, "capture", "viewport", axis)) for axis in ("width", "height")
    )
    screen = (
        NOT_MEASURED if width is None or height is None else f"{fp.fmt(width)}×{fp.fmt(height)}"
    )
    receipt = (
        f"HTTP {NOT_MEASURED if status is None else fp.fmt(status)}, "
        f"final URL {_text(fp.get(ref, 'capture', 'final_url'), 120)}, "
        f"{_text(fp.get(ref, 'capture', 'browser'), 40)} "
        f"{_text(fp.get(ref, 'capture', 'browser_version'), 20)} on "
        f"{_text(fp.get(ref, 'capture', 'os'), 40)}, viewport {screen}, "
        f"captured {_text(fp.get(ref, 'capture', 'captured_at'), 40)}"
    )
    return "- Capture:\n" + fp.page_data(receipt, 400)


def _scope(ref):
    """Where the measurements were read: the first screen at the captured size, or the page."""
    width, height = (fp.number(fp.get(ref, "viewport", axis)) for axis in ("width", "height"))
    screen = "first screen"
    if width is not None and height is not None:
        screen += f" ({fp.fmt(width)}×{fp.fmt(height)})"
    return (
        f"- Scope: type, palette, radius, anchors and container width in the {screen}; "
        "container width weighted by visible area; spacing and motion over the whole document."
    )


def _motion_line(row):
    """One motion signature as a brief bullet, or None when it is not fully measured."""
    if not isinstance(row, dict):
        return None
    kind = fp.page_text(row.get("kind", ""), 30)
    duration, delay, count = (fp.number(row.get(key)) for key in ("duration", "delay", "count"))
    if not (kind and duration is not None and delay is not None and count is not None):
        return None
    easing = fp.easing(row.get("easing"))
    return fp.page_data(
        f"{kind}: {fp.fmt(duration)}ms duration, {fp.fmt(delay)}ms delay, "
        f"{easing or NOT_MEASURED}; {fp.motion_props(row.get('props')) or NOT_MEASURED}; "
        f"{fp.fmt(count)} elements",
        512,
    )


def _motion(ref):
    """Measured motion signatures and the reduced-motion count, as plain facts, then the limits."""
    lines = []
    rows = fp.get(ref, "motion")
    for row in rows if isinstance(rows, list) else []:
        line = _motion_line(row)
        if line:
            lines.append(line)
    still = fp.number(fp.get(ref, "reduced_motion", "still_running"))
    if still is not None and still >= 0:
        noun = "animation" if still == 1 else "animations"
        lines.append(
            f"- {fp.fmt(still)} {noun} still run with reduced motion requested (whole document)"
        )
    return (lines or [f"- {NOT_MEASURED}"]) + list(MOTION_LIMITS)


def _rows(ref, *, page_blocks=False):
    """(title, [(concept, detail)]) for one reference: the measured rows, before any markdown."""
    title = fp.page_data(_source(ref), 120) if page_blocks else source_title(ref)
    motion = fp.get(ref, "motion")
    motion = motion if isinstance(motion, list) else []
    entries = (
        ("type_scale", _lengths(fp.get(ref, "type", "font_size"))),
        ("palette", _or_unmeasured(_palette(ref))),
        ("accent", _accent(ref)),
        ("radius", _lengths(fp.get(ref, "radius"))),
        ("spacing", _lengths(fp.get(ref, "spacing", "gaps"))),
        ("container", _container(ref)),
        ("fonts", _fonts(fp.get(ref, "type", "families"), page_blocks)),
        (
            "motion",
            f"{sum(bool(_motion_line(row)) for row in motion)} measured motion timings"
            if any(_motion_line(row) for row in motion)
            else NOT_MEASURED,
        ),
    )
    return title, [(concept, _or_unmeasured(detail)) for concept, detail in entries]


def _check_count(refs):
    if not 1 <= len(refs) <= MAX_REFS:
        raise ValueError(
            f"give 1 to {MAX_REFS} references, not {len(refs)}: more would be averaged away"
        )


def sections(refs):
    """The rows brief() renders, as data for the screen: [(title, [(concept, detail)])]."""
    _check_count(refs)
    return [_rows(ref) for ref in refs]


def _note_text(text):
    if not isinstance(text, str):
        raise ValueError("a note's text must be a string")
    text = text.strip()
    if len(text) > NOTE_CHARS:
        raise ValueError(f"a note's text is at most {NOTE_CHARS} characters")
    return text


def _one_note(item, count):
    """((reference number, concept), (verdict, text)) for one note. ValueError on a bad shape."""
    if not isinstance(item, dict):
        raise ValueError("each note must be an object")
    number, concept, verdict = (item.get(key) for key in ("ref", "concept", "verdict"))
    if not (isinstance(number, int) and not isinstance(number, bool) and 1 <= number <= count):
        raise ValueError(f"a note must name a reference from 1 to {count}")
    if concept not in CONCEPTS:
        raise ValueError("a note must name one measured row of the reference")
    if verdict not in VERDICTS:
        raise ValueError("a note's verdict must be borrow or avoid")
    return (number, concept), (verdict, _note_text(item.get("text", "")))


def _check_borrow_rules(checked, key, mark):
    if mark[0] == "borrow" and any(
        concept == key[1] and verdict == "borrow" and reference != key[0]
        for (reference, concept), (verdict, _) in checked.items()
    ):
        raise ValueError("borrow each row from one reference only")
    type_refs = {
        reference
        for (reference, concept), (verdict, _) in (*checked.items(), (key, mark))
        if concept in ("type_scale", "fonts") and verdict == "borrow"
    }
    if len(type_refs) > 1:
        raise ValueError("borrow type scale and fonts from the same reference")


def _checked(refs, notes):
    """{(reference number, concept): (verdict, text)} for the notes. ValueError on a bad shape."""
    if notes is None:
        return {}
    if not isinstance(notes, list):
        raise ValueError("notes must be a list")
    if len(notes) > MAX_NOTES:
        raise ValueError(f"at most {MAX_NOTES} notes, not {len(notes)}")
    checked = {}
    for item in notes:
        key, mark = _one_note(item, len(refs))
        if key in checked:
            raise ValueError("one note per reference and measured row")
        _check_borrow_rules(checked, key, mark)
        checked[key] = mark
    return checked


def _marked_lines(entries, index, marks, verdict):
    lines = []
    for concept, detail in entries:
        mark = marks.get((index, concept))
        if mark is None or mark[0] != verdict or detail == NOT_MEASURED:
            continue
        text = f" — {fp.clean(mark[1], NOTE_CHARS)}" if mark[1] else ""
        if text and concept == "fonts":
            text = "\n" + text.lstrip()
        suffix = (
            " (targets unknown; don't apply to a guessed component)"
            if concept == "motion" and verdict == "borrow"
            else ""
        )
        lines.append(f"- {TERMS[concept][0]}: {detail}{text}{suffix}")
    return lines


def _verdict_lists(entries, index, marks):
    """### Borrow and ### Avoid lists for one reference, in row order. Unmeasured rows drop out."""
    blocks = []
    for verdict in VERDICTS:
        lines = _marked_lines(entries, index, marks, verdict)
        if lines:
            blocks.append(f"### {verdict.capitalize()}\n\n" + "\n".join(lines))
    return blocks


def _section(ref, index, marks):
    title, entries = _rows(ref, page_blocks=True)
    header = [line for line in (_receipt(ref), _scope(ref)) if line]
    lines = header + [note(concept, detail) for concept, detail in entries]
    lines += _verdict_lists(entries, index, marks)
    lines.append("## Motion\n\n" + "\n".join(_motion(ref)))
    return f"## Reference {index}:\n{title}\n\n" + "\n".join(lines)


def _direction(refs, marks):
    rows = [_rows(ref)[1] for ref in refs]
    lines = []
    for concept in CONCEPTS:
        picked = next(
            (
                index
                for index in range(1, len(refs) + 1)
                if marks.get((index, concept), (None,))[0] == "borrow"
                and dict(rows[index - 1])[concept] != NOT_MEASURED
            ),
            None,
        )
        if picked is not None:
            title = fp.page_data(_source(refs[picked - 1]), 120)
            lines.append(f"- {TERMS[concept][0]}: from Reference {picked}: {title}")
    return "## Direction\n\n" + "\n".join(lines) if lines else None


def brief(refs, notes=None):
    """BRIEF.md text for 1 to 3 reference fingerprints. `notes` attach Borrow/Avoid to rows."""
    _check_count(refs)
    marks = _checked(refs, notes)
    intro = (
        f"Measured from {len(refs)} reference page(s). Each one is listed on its own; "
        f"none are averaged. {FRAMING}"
    )
    blocks = ["# Design brief\n\n" + intro]
    direction = _direction(refs, marks)
    if direction:
        blocks.append(direction)
    blocks += [_section(ref, index, marks) for index, ref in enumerate(refs, 1)]
    blocks.append(HANDOFF)
    return "\n\n".join(blocks) + "\n"


def _quote(text):
    """One-line YAML double-quoted scalar. JSON escapes are valid YAML: no value opens a block."""
    return json.dumps(text, ensure_ascii=False)


def _colour_tokens(ref):
    """Opaque dominant colours as [(key, hex)], e.g. background-1. Translucent ones are left out."""
    found, counts = [], {}
    for _, role, colour in _ranked(ref):
        if colour[3] >= 1:
            counts[role] = counts.get(role, 0) + 1
            found.append((f"{role}-{counts[role]}", _hex(colour)))
    return found


def _typography_lines(ref, *, fonts=True):
    sizes = [f"{fp.fmt(size)}px" for size in _sizes(fp.get(ref, "type", "font_size"))]
    names = _font_names(fp.get(ref, "type", "families")) if fonts else []
    lines = []
    if sizes:
        lines += ["  scale:"] + [f"    {_quote(px[:-2])}: {_quote(px)}" for px in sizes]
    if names:
        lines += ["  body:", f"    fontFamily: {_quote(', '.join(names))}"]
    return ["typography:"] + lines if lines else []


def _front_ref(ref, selected):
    return ref if selected is None else selected


def _front(ref, *, fonts=True, palette_ref=None, typography_ref=None, radius_ref=None):
    """YAML frontmatter: only the tokens Impeccable reads (colors, typography, rounded)."""
    palette_ref = _front_ref(ref, palette_ref)
    typography_ref = _front_ref(ref, typography_ref)
    radius_ref = _front_ref(ref, radius_ref)
    lines = ['name: "Reference"']
    colours = [f"  {key}: {_quote(hex_)}" for key, hex_ in _colour_tokens(palette_ref)]
    if colours:
        lines += ["colors:"] + colours
    lines += _typography_lines(typography_ref, fonts=fonts)
    radii = _sizes(fp.get(radius_ref, "radius"))
    # Impeccable treats a radius as a pill only under the key "full"; one pill token is enough.
    rounded = [("full", radii[0])] if radii and radii[0] >= PILL_PX else []
    rounded += [
        (f"radius-{n}", size) for n, size in enumerate((s for s in radii if s < PILL_PX), 1)
    ]
    if rounded:
        lines += ["rounded:"] + [f"  {key}: {_quote(fp.fmt(size) + 'px')}" for key, size in rounded]
    return lines


BODY_SECTIONS = (
    ("Colors", (("palette", "Palette"), ("accent", "Accent"))),
    ("Typography", (("type_scale", "Type scale"), ("fonts", "Fonts"))),
    ("Layout", (("spacing", "Gaps"), ("container", "Container width"))),
    ("Shapes", (("radius", "Radius"),)),
)


def _body(ref):
    title, entries = _rows(ref, page_blocks=True)
    detail = dict(entries)
    blocks = [FRAMING, f"Source:\n{title}", _scope(ref)]
    for heading, items in BODY_SECTIONS:
        lines = [f"- {label}: {detail[concept]}" for concept, label in items]
        lines = [line for line in lines if not line.endswith(f": {NOT_MEASURED}")]
        if lines:
            blocks.append(f"## {heading}\n\n" + "\n".join(lines))
    return "\n\n".join(blocks)


def design_md(ref, *, fonts=True):
    """DESIGN.md for ONE reference: measured tokens in frontmatter, then a short markdown body."""
    return "---\n" + "\n".join(_front(ref, fonts=fonts)) + "\n---\n\n" + _body(ref) + "\n"


def design_md_mixed(refs, notes):
    """Create-only DESIGN.md seed with borrowed token groups and reference-one body."""
    _check_count(refs)
    marks = _checked(refs, notes)
    if not any(verdict == "borrow" for verdict, _ in marks.values()):
        return design_md(refs[0])
    picked = {
        concept: next(
            (
                refs[index - 1]
                for (index, row), (verdict, _) in marks.items()
                if row in concepts and verdict == "borrow"
            ),
            refs[0],
        )
        for concept, concepts in (
            ("palette", {"palette"}),
            ("typography", {"type_scale", "fonts"}),
            ("radius", {"radius"}),
        )
    }
    front = _front(
        refs[0],
        palette_ref=picked["palette"],
        typography_ref=picked["typography"],
        radius_ref=picked["radius"],
    )
    return "---\n" + "\n".join(front) + "\n---\n\n" + _body(refs[0]) + "\n"


def stage_design(ref, frozen_text):
    """Restore Impeccable's measured font token in a frozen kit DESIGN.md copy."""
    closing = frozen_text.find("\n---\n", 4) if frozen_text.startswith("---\n") else -1
    if closing < 0:
        return frozen_text
    body = frozen_text[closing + len("\n---\n") :]
    return "---\n" + "\n".join(_front(ref)) + "\n---\n" + body
