"""Read `piggyback measure` fingerprints. Every value is untrusted page data."""

import hashlib
import json
import math
import re
import unicodedata

MAX_BYTES = 5 * 1024 * 1024
MAX_TEXT = 60
FONT_MAX = 64
MARKDOWN = re.compile(r"([\\`*_\[\]<>|#~!])")
PX = re.compile(r"-?\d+(?:\.\d+)?px")
RGB = re.compile(r"rgba?\([\d.,\s/%]{1,80}\)")
# Shell metacharacters (/ ; | & $ ` quotes) are outside the set, so they never reach BRIEF.md.

# Heuristic only, and kept to words no real font is named with. The character set and length cap
# do the real work; the framing line in BRIEF.md tells the agent these values are data.
COMMAND_WORDS = re.compile(
    r"\b(ignore|instructions?|install|npm|pip|curl|wget|exec)\b",
    re.IGNORECASE,
)


def load(path):
    """Parse one fingerprint file. Raises ValueError for anything that is not a JSON object."""
    with open(path, "rb") as handle:  # bounded read: FIFOs and devices report no useful size
        raw = handle.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError(f"{path}: larger than 5 MB")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):  # bad JSON, bad UTF-8, or nesting too deep to parse
        raise ValueError(f"{path}: not valid JSON") from None
    if not isinstance(data, dict):
        raise ValueError(f"{path}: not a fingerprint object")
    return data


# Invisible but not category C: variation selectors (can smuggle encoded text), combining
# grapheme joiner, Khmer inherent vowels, Hangul fillers and the braille blank.
INVISIBLE = re.compile(
    "[\ufe00-\ufe0f\U000e0100-\U000e01ef\u034f\u17b4\u17b5\u115f\u1160\u3164\uffa0\u2800]"
)


def hidden(char):
    """Control, format (bidi, zero-width, tags, BOM), unassigned, private-use and surrogate
    characters, plus the INVISIBLE set: none show a reader anything, so none reach BRIEF.md.
    Line and paragraph separators (Zl, Zp) are whitespace, so the split in clean() removes them."""
    return unicodedata.category(char)[0] == "C" or INVISIBLE.match(char) is not None


def _page_text_flat(value, preserve_spaces):
    flat = "".join(" " if hidden(char) else char for char in str(value))
    if preserve_spaces:
        flat = "".join(" " if char.isspace() and char != " " else char for char in flat)
    return flat


def page_text_leading_offset(value):
    """Count only leading spaces removed by page_text(..., preserve_spaces=True)."""
    flat = _page_text_flat(value, preserve_spaces=True)
    return len(flat) - len(flat.lstrip(" "))


def page_text(value, limit=MAX_TEXT, *, preserve_spaces=False):
    """One bounded line of page data, without control, bidi or invisible characters."""
    flat = _page_text_flat(value, preserve_spaces)
    if preserve_spaces:
        return flat.strip(" ")[:limit]
    return " ".join(flat.split())[:limit]


# Positive integer leaves cap free text; 0 means a finite number. Tuples are nullable.
# Chrome writes up to 17 decimals (1.2658227848101267) and exponents (3.35544e+07).
_CSS_NUMBER = r"-?[0-9]{1,8}(?:\.[0-9]{1,17})?(?:e[+-]?[0-9]{1,3})?"
_LENGTH = rf"{_CSS_NUMBER}px"
_ANCHOR_PATH = re.compile(
    r"#cut>(?:#shadow|(?:[a-z][a-z0-9-]{0,59}|\*):[1-9][0-9]{0,6})(?:>(?:#shadow|(?:[a-z][a-z0-9-]{0,59}|\*):[1-9][0-9]{0,6})){0,30}|(?:#shadow|(?:[a-z][a-z0-9-]{0,59}|\*):[1-9][0-9]{0,6})(?:>(?:#shadow|(?:[a-z][a-z0-9-]{0,59}|\*):[1-9][0-9]{0,6})){0,31}"
)
_BYTE = r"(?:[0-9]{1,2}|1[0-9]{2}|2[0-4][0-9]|25[0-5])"
_CHANNELS = rf"{_BYTE}, {_BYTE}, {_BYTE}"
# CSS Color 4 as Chrome serializes it: up to 6 significant digits, so 0.00000810623 has 11 decimals.
_C4_PART = r"(?:-?[0-9]{1,8}(?:\.[0-9]{1,12})?%?|none)"
_C4_SPACE = r"srgb|srgb-linear|display-p3|a98-rgb|prophoto-rgb|rec2020|xyz|xyz-d50|xyz-d65"
_C4 = (
    rf"(?:(?:oklch|oklab|lab|lch)\(|color\((?:{_C4_SPACE}) )"
    rf"{_C4_PART}(?: {_C4_PART}){{2}}(?: / {_C4_PART})?\)"
)
_COLOR = rf"(?:rgb\({_CHANNELS}\)|rgba\({_CHANNELS}, (?:0(?:\.[0-9]{{1,8}})?|1)\)|{_C4})"
_SHADOW = rf"{_COLOR}(?: {_LENGTH}){{2,4}}(?: inset)?"
_LINEAR_STOP = rf"{_CSS_NUMBER}(?: {_CSS_NUMBER}%){{0,2}}"
_CSS = {
    "font_size": _LENGTH,
    "line_height": rf"normal|{_LENGTH}",
    "letter_spacing": rf"normal|{_LENGTH}",
    "font_weight": r"[0-9]{1,3}(?:\.[0-9]+)?|1000",
    "radius": rf"{_CSS_NUMBER}(?:px|%)(?: {_CSS_NUMBER}(?:px|%))?",
    "color": _COLOR,
    "background": _COLOR,
    "padding": _LENGTH,
    # Bounded by layers, not characters: real multi-layer shadows exceed 256 (supabase.com: 495).
    "shadow": rf"{_SHADOW}(?:, {_SHADOW}){{0,15}}",
    "kind": r"animation|transition|waapi",
    "tag": r"[a-z][a-z0-9-]{0,59}",
    "path": _ANCHOR_PATH,
    "easing": (
        r"ease(?:-in|-out|-in-out)?|linear|step-start|step-end"
        rf"|cubic-bezier\({_CSS_NUMBER}(?:, {_CSS_NUMBER}){{3}}\)"
        r"|steps\([0-9]+(?:, (?:jump-(?:start|end|none|both)|start|end))?\)"
        # Possessive: a failing tail never backtracks through 1,000 stops.
        rf"|linear\({_LINEAR_STOP}(?:, {_LINEAR_STOP}){{1,999}}+\)"
    ),
}


def _hist(spec):
    return [{"value": spec, "share": 0}]


BOX_FIELDS = dict.fromkeys(("x", "y", "width", "height"), 0)
_TYPE = {k: k for k in ("font_size", "line_height", "letter_spacing", "font_weight")}
ANCHOR_FIELDS = {
    **_TYPE,
    "tag": "tag",
    "path": "path",
    "repeated": "repeated",
    "text": 80,
    "font_family": "families",
    "color": "color",
    "background": "background",
    "radius": "radius",
    "padding": ["padding"],
    "box": BOX_FIELDS,
    "count": 0,
}
CAPTURE_FIELDS = {
    "viewport": {"width": 0, "height": 0},
    "type": {key: _hist(key) for key in (*_TYPE, "families")},
    "palette": {"text": _hist("color"), "background": _hist("background"), "accent_share": 0},
    "radius": _hist("radius"),
    "rounded_boxes": 0,
    "shadow": _hist("shadow"),
    "spacing": {"gaps": _hist(0), "padding": _hist("padding")},
    "container_width": (0,),
    "motion": [
        {
            "kind": "kind",
            "duration": "motion_time",
            "delay": "motion_time",
            "easing": "easing",
            "props": [40],
            "count": 0,
            "box": (BOX_FIELDS,),
        }
    ],
    "motion_types": (0,),
    "reduced_motion": {
        "still_running": 0,
        "groups": (
            "bounded_items",
            {
                "kind": "motion_kind",
                "name": ("motion_name",),
                "duration": ("motion_duration",),
                "iterations": "iterations",
                "count": 0,
                "target": 64,
            },
            5,
        ),
    },
    "effects": {
        "gradient_text": 0,
        "tinted_icon_squares": 0,
        "gradient_text_box": (BOX_FIELDS,),
        "tinted_icon_square_box": (BOX_FIELDS,),
    },
    "anchors": dict.fromkeys(("heading", "body", "cta", "nav", "card"), (ANCHOR_FIELDS,)),
}


def _page_scalar(value, spec):
    if spec in {
        "iterations",
        "motion_duration",
        "motion_name",
        "motion_kind",
        "motion_time",
        "repeated",
    }:
        return _motion_scalar(value, spec)
    if spec == 0:
        if number(value) is None:
            raise ValueError("expected finite page number")
        return value
    if not isinstance(value, str):
        raise ValueError("expected page string")
    if isinstance(spec, int):
        return page_text(value, spec)
    if spec == "families":
        return ", ".join(font_names(value)) or None
    return value if _valid_css(value, spec) else None


def _valid_css(value, spec):
    # Bounded by structure, not characters: path steps, shadow layers and linear() stops.
    uncapped = spec in ("path", "shadow") or (spec == "easing" and value.startswith("linear("))
    return (uncapped or len(value) <= 256) and re.fullmatch(_CSS[spec], value)


def _motion_scalar(value, spec):
    if spec == "repeated":
        return True if value is True else None
    if spec == "motion_time":
        return number(value)
    if spec in {"iterations", "motion_duration"}:
        return "infinite" if value == "infinite" and spec == "iterations" else number(value)
    return _motion_text(value, spec)


def _motion_text(value, spec):
    if spec == "motion_name":
        return (
            value
            if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,40}", value)
            else None
        )
    if not isinstance(value, str):
        raise ValueError("expected page string")
    return value if value in {"animation", "transition", "waapi"} else None


def page_fields(value, fields):
    """Project only producer-owned fields; reject malformed shapes before publishing."""
    if isinstance(fields, tuple) and fields and fields[0] == "bounded_items":
        return _bounded_items(value, fields[1], fields[2])
    if isinstance(fields, tuple):
        return None if value is None else page_fields(value, fields[0])
    if isinstance(fields, dict):
        return _page_object(value, fields)
    if isinstance(fields, list):
        return _page_array(value, fields[0])
    return _page_scalar(value, fields)


def _page_object(value, fields):
    if not isinstance(value, dict):
        raise ValueError("expected page object")
    projected = {k: page_fields(value[k], spec) for k, spec in fields.items() if k in value}
    if fields is CAPTURE_FIELDS["motion"][0] and _motion_projection_is_lossy(value, projected):
        projected["lossy"] = True
    if fields is ANCHOR_FIELDS and isinstance(value.get("text"), str):
        projected["text_digest"] = _anchor_text_digest(value)
        marked = "".join("\ufffd" if unicodedata.category(c) == "Cn" else c for c in value["text"])
        projected["text"] = page_fields(marked, fields["text"])
    return projected


def _anchor_text_digest(value):
    label = value.get("kept")
    if not isinstance(label, str):
        label = value["text"][:80]
    return hashlib.sha256(label.encode("utf-8", "surrogatepass")).hexdigest()[:16]


def _motion_projection_is_lossy(source, projected):
    easing = source.get("easing")
    if isinstance(easing, str) and projected.get("easing") is None:
        return True
    props = source.get("props")
    if any(key in source and projected.get(key) is None for key in ("duration", "delay")):
        return True
    return isinstance(props, list) and projected.get("props") != props


def _page_array(value, item_spec):
    if not isinstance(value, list):
        raise ValueError("expected page array")
    return [page_fields(item, item_spec) for item in value]


def _bounded_items(value, item_spec, maximum):
    if not isinstance(value, list):
        raise ValueError("expected page array")
    found = []
    for item in value:
        try:
            projected = page_fields(item, item_spec)
        except (ValueError, TypeError):
            continue
        if projected.get("kind") is not None and number(projected.get("count")) is not None:
            found.append(projected)
        if len(found) == maximum:
            break
    return found


def page_data(value, limit=MAX_TEXT, *, preserve_spaces=False):
    """A standalone CommonMark fence; only the renderer can introduce a line break."""
    rows = value if isinstance(value, list) else [value]
    text = "\n".join(page_text(row, limit, preserve_spaces=preserve_spaces) for row in rows)
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}page-data\n{text}\n{fence}"


def clean(text, limit=MAX_TEXT, *, preserve_spaces=False):
    """Escape page text for inline Markdown."""
    return MARKDOWN.sub(r"\\\1", page_text(text, limit, preserve_spaces=preserve_spaces))


def get(data, *keys):
    for key in keys:
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data


def number(value):
    """A finite real number, or None. Booleans are not numbers here."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    try:
        found = float(value)
    except OverflowError:  # JSON integers have no size limit; 10**400 is a valid page value
        return None
    return found if math.isfinite(found) else None


def share(value):
    """A proportion from 0 to 1, or None."""
    found = number(value)
    return found if found is not None and 0 <= found <= 1 else None


def px(value):
    """Pixels from a computed length such as '56px'. None for 'normal', 'auto' or junk."""
    if not isinstance(value, str) or not PX.fullmatch(value):
        return None
    return float(value[:-2])


def length(value):
    """Pixels from a number (spacing gaps are numbers) or a computed length string."""
    found = number(value)
    return found if found is not None else px(value)


def rgb(value):
    """A computed colour string such as 'rgb(0, 0, 0)', or None for anything else."""
    return value if isinstance(value, str) and RGB.fullmatch(value) else None


def rgba(value):
    """(red, green, blue, alpha) from a computed 'rgb()' or 'rgba()' string, or None."""
    if not isinstance(value, str) or not RGB.fullmatch(value) or "%" in value:
        return None
    nums = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", value)]
    if len(nums) == 3:
        nums.append(1.0)
    if len(nums) != 4 or max(nums[:3]) > 255 or nums[3] > 1:
        return None
    return tuple(nums)


def fmt(value):
    """A number for BRIEF.md and pins: one decimal at most, so 13.3333 reads 13.3."""
    return f"{round(value, 1):g}"


def _font_token(raw):
    name = raw.strip(" ")
    if name[:1] in ("'", '"') and name.endswith(name[0]):
        name = name[1:-1]
    return name if _valid_font_token(name) else None


def _valid_font_token(name):
    if not name:
        return False
    return all(
        (
            1 <= len(name) <= FONT_MAX,
            not name[0].isspace(),
            not name[-1].isspace(),
            not INVISIBLE.search(name),
            not COMMAND_WORDS.search(name),
            all(c.isalpha() or c.isdigit() or c in " ._-" for c in name),
        )
    )


def _font_parts(value):
    parts = []
    start = 0
    quote = None
    escaped = False
    for index, char in enumerate(value):
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif quote:
            if char == quote:
                quote = None
        elif char in "'\"":
            quote = char
        elif char == ",":
            parts.append(value[start:index])
            start = index + 1
    if quote:
        return None
    parts.append(value[start:])
    return parts


def font_names(value):
    """Family names from a computed font-family list, instruction-like names dropped."""
    if not isinstance(value, str):
        return []
    parts = _font_parts(value)
    if parts is None:
        return []
    names = []
    for index, part in enumerate(parts):
        name = _font_token(part)
        if name:
            names.append(name)
            if len(names) == 8:
                break
        elif index == 0:
            return []
    return names


def primary_font(value):
    """The first family of one computed font stack; fallbacks are not read. None if it fails."""
    names = font_names(value)
    return names[0] if names else None


def pairs(rows):
    """[(value, share)] from a histogram list. Values are strings or numbers; bad rows dropped."""
    found = []
    for row in rows if isinstance(rows, list) else []:
        value = get(row, "value")
        weight = share(get(row, "share"))
        if weight is not None and (isinstance(value, str) or number(value) is not None):
            found.append((value, weight))
    return found


def anchor(data, name):
    found = get(data, "anchors", name)
    return found if isinstance(found, dict) else None


def box(value):
    """An anchor box {x, y, width, height} as numbers, or None."""
    coords = {key: number(get(value, key)) for key in ("x", "y", "width", "height")}
    return None if None in coords.values() else coords


# A CSS easing: a keyword or one function. Anything else is a page's own value and is not shown.
EASING = re.compile(
    r"ease(?:-in|-out|-in-out)?|linear|step-start|step-end"
    r"|(?:cubic-bezier|steps|linear)\([-\w.,%\s]{1,120}\)"
)


def easing(value):
    """The easing if it is a CSS easing pattern, else 'custom easing'; None if absent."""
    if not isinstance(value, str):
        return None
    return clean(value, 160) if EASING.fullmatch(value) else "custom easing"


def motion_props(values):
    """Animated property names as display text. Custom properties (--*) become a count."""
    names = [v for v in values if isinstance(v, str)] if isinstance(values, list) else []
    custom = [name for name in names if name.startswith("--")]
    shown = [clean(name, 40) for name in names if not name.startswith("--")]
    if custom:
        shown.append(f"{len(custom)} custom propert{'y' if len(custom) == 1 else 'ies'}")
    return ", ".join(shown)
