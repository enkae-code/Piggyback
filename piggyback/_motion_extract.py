"""Inert literal matcher, not a JS interpreter. Ambiguous lexical goals abstain."""

import bisect
import json
import math
import re

MAX_ROWS = 256
MAX_SOURCE = 1024 * 1024
MAX_REPLY = 96 * 1024
_JS_RESERVED_WORDS = frozenset(
    "break case catch continue debugger default do else finally for function if return "
    "switch throw try var const while with new this super class extends export import "
    "null true false undefined NaN Infinity in instanceof typeof void delete enum "
    "implements interface "
    "package private protected public static".split()
) - {"this", "super"}
_TIME = {"duration", "delay", "stagger"}
_SPRING = {"stiffness", "mass", "damping"}
_GSAP = _TIME | {"ease"}
_SCROLL = {"start", "end", "scrub"}
_MOTION = {"duration", "delay", "ease"} | _SPRING
# With `inherit` and no `type`, any of these may mean an inherited spring's clamp (B25/B27).
_SPRING_KEYS = _SPRING | {"bounce", "visualDuration"}
# Keys only Motion components take; a `transition` object is Motion only beside or under one.
_MOTION_STATE = re.compile(r"animate|initial|exit|while[A-Z]\w*")
_MOTION_PROP = re.compile(_MOTION_STATE.pattern + r"|variants|layoutId|drag")
# Motion's `layout` values; Nuxt's page option `layout:'blog'` is not one.
_MOTION_LAYOUT = {"position", "size", "preserve-aspect", "x", "y"}
# ponytail: common tags only (the worker runs standalone, so measure.TAGS can't be imported);
# an unlisted motion.<tag> is counted, not read. Add tags when a real site needs one.
_MOTION_TAGS = set(
    "div span p a img picture video canvas svg path circle rect g line polyline polygon "
    "ellipse text main header footer nav section article aside h1 h2 h3 h4 h5 h6 ul ol li "
    "button form input label textarea select figure figcaption blockquote "
    "tr td th table thead tbody tfoot caption dl dt dd strong em small i b u s hr pre code "
    "iframe dialog option optgroup details summary fieldset legend menu output progress meter "
    "time mark abbr cite q sub sup stop mask use tspan defs linearGradient radialGradient "
    "clipPath foreignObject pattern symbol image marker filter".split()
)
# Callees whose second argument is always element props (round 43, B14), `_` dropped.
_ELEMENT_FACTORIES = frozenset(
    (
        "createElement",
        "jsx",
        "jsxs",
        "jsxDEV",
        "h",
        "createVNode",
        "createElementVNode",
        "createBlock",
        "createElementBlock",
    )
)
# Under shared vocabulary only, a time of 10 or more is another library's milliseconds
# (one frame is 16 ms); a Motion component's times are seconds at any size (round 39, B6).
_MOTION_TIMES = {"duration", "delay", "repeatDelay"}
# The modules whose imported `animate` is Motion's: options in seconds (round 46, B22).
_MOTION_MODULES = {"motion", "framer-motion", "motion/react"}
# The same packages from a CDN, as in Motion's quick-start (round 47, B23). No nested quantifiers.
_MOTION_CDN = re.compile(
    r"https://(?:cdn\.jsdelivr\.net/npm/|unpkg\.com/|esm\.sh/)(?:framer-)?motion"
    r"(?:@[\w.^~-]+)?(?:/\+esm|/dist/[\w./-]+)?"
)
# The shorthand component each timing longhand sets, camelCase or kebab (round 44, B16).
_TIMING_LONGHANDS = {
    shorthand: {
        shorthand + suffix: part
        for part, camel, kebab in (
            ("duration", "Duration", "-duration"),
            ("delay", "Delay", "-delay"),
            ("ease", "TimingFunction", "-timing-function"),
        )
        for suffix in (camel, kebab)
    }
    for shorthand in ("transition", "animation")
}
_KEBAB_LONGHANDS = {name for names in _TIMING_LONGHANDS.values() for name in names if "-" in name}
_MOTION_TRANSITION_OPTIONS = set(
    "type duration delay ease times repeat repeatType repeatDelay stiffness damping mass bounce "
    "visualDuration velocity restSpeed restDelta power timeConstant modifyTarget min max "
    "bounceStiffness bounceDamping inherit from when delayChildren staggerChildren "
    "staggerDirection".split()
)
# Lenis options checked against its README: https://github.com/darkroomengineering/lenis
_LENIS_ONLY = set(
    "eventsTarget smoothWheel syncTouch syncTouchLerp touchInertiaExponent "
    "gestureOrientation touchMultiplier wheelMultiplier virtualScroll autoRaf "
    "allowNestedScroll naiveDimensions stopInertiaOnNavigate respectReducedMotion".split()
)
# Given both, the wheel takes lerp in every @studio-freight/lenis and in lenis <=1.1.2, and
# duration from lenis 1.1.3 (published bundles; round 53, B31). Only an exact version counts.
_LENIS_SPECIFIER = re.compile(
    r"(?:https://(?:cdn\.jsdelivr\.net/npm/|unpkg\.com/|esm\.sh/))?"
    r"(?:(@studio-freight/)lenis(?:@[\w.^~-]+)?|lenis@(\d+)\.(\d+)\.(\d+))(?:/[\w./+-]*)?"
)
_MOTION_EASE = set(
    "linear easeIn easeOut easeInOut circIn circOut circInOut backIn backOut backInOut "
    "anticipate".split()
)
_EASE = _MOTION_EASE | {"none", "ease", "ease-in", "ease-out", "ease-in-out"}
_EASE.update(
    f"{a}.{b}"
    for a in "power1 power2 power3 power4 sine expo circ back bounce elastic".split()
    for b in ("in", "out", "inOut")
)
_FAMILIES = (
    "Linear Power0 Power1 Power2 Power3 Power4 Quad Cubic Quart Quint Strong "
    "Sine Expo Circ Back Bounce Elastic"
).split()
_REGISTERED_EASE = {
    name
    for family in _FAMILIES
    for name in (
        family.lower(),
        *(f"{family.lower()}.{suffix}" for suffix in ("in", "out", "inOut")),
        *(f"{family}.ease{direction}" for direction in ("In", "Out", "InOut")),
    )
}
_BACK_CONFIG = {name for name in _REGISTERED_EASE if name.lower().startswith("back")}
_ELASTIC_CONFIG = {name for name in _REGISTERED_EASE if name.lower().startswith("elastic")}
SELECTOR_MAX = 60  # equals fingerprint.MAX_TEXT, the cap publish_rea and MOTION.md apply
_SELECTOR = re.compile(r"[.#]?[a-zA-Z_][a-zA-Z_0-9-]{0,63}")
_NUM = r"-?(?:(?:0|[1-9][0-9]*)(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
_CSS_NUM = r"-?(?:(?:0|[1-9][0-9]*)(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
_JS_DIGITS = r"[0-9](?:_?[0-9])*"
_JS_NUM_LITERAL = re.compile(
    rf"(?:0[xX][0-9a-fA-F](?:_?[0-9a-fA-F])*|0[oO][0-7](?:_?[0-7])*|"
    rf"0[bB][01](?:_?[01])*|(?:{_JS_DIGITS}(?:\.(?:{_JS_DIGITS})?)?|\.{_JS_DIGITS})"
    rf"(?:[eE][+-]?{_JS_DIGITS})?)"
)
_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def _ascii_lower(text):
    return text.translate(_ASCII_LOWER)


_TIME_TOKEN = re.compile(f"({_CSS_NUM})(ms|s)", re.I | re.A)
_VECTOR = re.compile(r"\s*" + r"\s*,\s*".join([f"({_NUM})"] * 4) + r"\s*")
_CSS_SPACE = r" \t\n\r\f"
_CSS_VECTOR = re.compile(
    rf"[{_CSS_SPACE}]*"
    + (rf"[{_CSS_SPACE}]*,[{_CSS_SPACE}]*").join([f"({_CSS_NUM})"] * 4)
    + rf"[{_CSS_SPACE}]*"
)
_ESCAPE = r"\\u(?:[0-9a-fA-F]{4}|\{[0-9a-fA-F]+\})"
_WORD = rf"(?:[\w$]|{_ESCAPE}|[^\x00-\x7f\s\ufeff])++"
_TOKEN = re.compile(
    r"(?P<skip>[\s\ufeff]+|//[^\n\r\u2028\u2029]*|/\*.*?\*/)|"
    r""""(?:[^"\\\r\n]|\\(?:\r\n|.))*+"|'(?:[^'\\\r\n]|\\(?:\r\n|.))*+'|"""
    r"(?P<bad><!--|-->|\#!|/\*|[\"'])|" + _WORD + r"|(?P<escape>\\)|=>|\+\+|--|\.\.\.|<<|<=|.",
    re.S,
)
_CLOSE = {"(": ")", "[": "]", "{": "}", "${": "}"}
_NL = re.compile(r"[\r\n\u2028\u2029]")
_REGEX_LITERAL = re.compile(
    r"/(?:\\[^\r\n\u2028\u2029]|\[(?:\\[^\r\n\u2028\u2029]|[^\]\\\r\n\u2028\u2029])*+\]"
    r"|[^/\\\[\r\n\u2028\u2029])++/[a-zA-Z]*"
)
_QUASI = re.compile(r"(?:\\.|\$(?!\{)|[^$`\\])*+(`|\$\{)", re.S)
_CONTROL = {"if", "for", "while", "with", "catch", "switch"}
_CONTEXTUAL = {"of", "await", "yield", "break", "continue", "debugger"}
_PREFIX = set(
    "return throw case delete void typeof new in instanceof else do extends default".split()
)
_GROUP_PREFIX = set("return throw case delete void typeof in instanceof else do default".split())
_OPERATOR = set("=,:([{;!?&|+-*/%^~<>") | {"", "${", "=>", "...", "<<", "<="}
_OBJECT_PREFIX = _OPERATOR - {":", "", ";", "{"}


def _grouped_expression(words, index):
    if index < 0:
        return True
    word = words[index]
    if word in _OPERATOR:
        return True
    member = index > 0 and (
        words[index - 1] in (".", "#") or words[index - 2 : index] == ["?", "."]
    )
    return (
        word in _GROUP_PREFIX
        and not member
        and (word != "default" or index > 0 and words[index - 1] == "export")
    )


def _finite(x):
    if type(x) is int:
        return x.bit_length() < 1024
    return type(x) is float and math.isfinite(x)


def valid_target(target):
    return type(target) is str and len(target) <= SELECTOR_MAX and bool(_SELECTOR.fullmatch(target))


def _ease_config_parts(name, args):
    if name == "steps":
        return [args]
    if name not in _BACK_CONFIG | _ELASTIC_CONFIG:
        return None
    parts = args.split(",")
    limit = 2 if name in _ELASTIC_CONFIG else 1
    return parts if 1 <= len(parts) <= limit else None


def _ease_config_numbers(name, args):
    parts = _ease_config_parts(name, args)
    if not parts or not all(re.fullmatch(rf"\s*{_NUM}\s*", part) for part in parts):
        return None
    try:
        numbers = [float(part) for part in parts]
    except ValueError:
        return None
    return numbers if all(math.isfinite(number) for number in numbers) else None


def _valid_ease_config(value):
    # GSAP ease docs: https://gsap.com/docs/v3/Eases/ lists these configs.
    config = re.fullmatch(r"([a-zA-Z.]+)\(\s*([^()]*)\s*\)", value)
    if not config:
        return False
    name, args = config.groups()
    numbers = _ease_config_numbers(name, args)
    return numbers is not None and (
        name != "steps" or 1 <= numbers[0] <= 9999 and numbers[0].is_integer()
    )


def _valid_ease(value, unit):
    if unit == "name":
        return (
            type(value) is str
            and len(value) <= 64
            and (value in _EASE or value in _REGISTERED_EASE or _valid_ease_config(value))
        )
    return unit == "bezier" and type(value) is list and len(value) == 4 and all(map(_finite, value))


def _valid_position(value, unit):
    if unit == "position":
        if type(value) is not str or len(value) > 64:
            return False
        # ScrollTrigger position grammar: https://gsap.com/docs/v3/Plugins/ScrollTrigger/
        side = rf"(?:top|center|bottom|left|right|{_NUM}(?:px|%)?)(?:[+-]={_NUM}(?:px|%)?)?"
        match = re.fullmatch(rf"{side} {side}", value)
        if not match:
            return False
        return all(math.isfinite(float(number)) for number in re.findall(_NUM, value))
    return unit in ("px", "relative-px") and _finite(value)


def _valid_offset(value):
    if type(value) is not list or len(value) != 2:
        return False
    side = rf"(?:start|center|end|{_NUM}(?:px|%|vh|vw)?)"
    pattern = re.compile(rf"{side} {side}")
    for item in value:
        if type(item) is not str or len(item) > 32 or not pattern.fullmatch(item):
            return False
        if any(not math.isfinite(float(number)) for number in re.findall(_NUM, item)):
            return False
    return True


def valid_value(property, value, unit):
    """Parent-side schema only: no coercion and no source text required."""
    if type(property) is not str or type(unit) is not str:
        return False
    if property == "scrub" and unit == "boolean":
        return type(value) is bool
    if property in ("offset", "ease", "start", "end"):
        return {
            "offset": unit == "intersections" and _valid_offset(value),
            "ease": _valid_ease(value, unit),
            "start": _valid_position(value, unit),
            "end": _valid_position(value, unit),
        }[property]
    return (
        unit == _NUM_UNITS.get(property)
        and _finite(value)
        and (property != "duration" or value >= 0)
    )


_NUM_UNITS = {
    **dict.fromkeys(_TIME | {"scrub"}, "s"),
    **dict.fromkeys(_SPRING | {"lerp"}, "number"),
}


class _Lexer:
    def __init__(self, text):
        self.text = text
        self.words, self.offsets, self.ends, self.openers, self.owners = [], [], {}, {}, {}
        self.parents = {}
        self.line_starts = set()
        self.templates = {}
        self.template_open = []
        self.stack = []
        self.closed_goal = None  # True: statement/regexp; False: expression/division
        self.closed_opener = 0
        self.quasi = False

    def previous(self, n=1):
        return self.words[-n] if len(self.words) >= n else ""

    def newline(self, n, end):
        start = self.offsets[-n] + len(self.words[-n])
        return _NL.search(self.text, start, end) is not None

    def brace_goal(self, start):
        prev = self.previous()
        if prev == ";":
            return self.after_semicolon()
        if prev in ("", "else", "do", "try", "finally", "catch"):
            return True
        if prev == ")":
            return True if self.closed_goal else self.function_goal()
        if prev in ("}", "{"):
            goal = self.stack[-1][1] if prev == "{" else self.closed_goal
            return True if goal else None
        if prev == "return":
            return self.newline(1, start)
        if prev in _OBJECT_PREFIX:
            return False
        # Label/case vs property/conditional; class declaration vs expression.
        return None

    def after_semicolon(self):
        # A semicolon in a for head introduces another expression, not a statement.
        return not self.stack or self.words[self.stack[-1][0]] != "("

    def function_index(self):
        i = self.closed_opener - 1
        if i >= 0 and self.words[i] != "function" and self.words[i].isidentifier():
            i -= 1
        if i >= 0 and self.words[i] == "*":
            i -= 1
        return i

    def function_goal(self):
        # Look behind the matched parameter list, not through its contents.
        i = self.function_index()
        if i < 0 or self.words[i] != "function":
            return None
        if i and self.words[i - 1] == "async":
            if _NL.search(self.text, self.offsets[i - 1] + 5, self.offsets[i]):
                return True  # ASI after the identifier, not an async function expression
            i -= 1
        before = self.words[i - 1] if i else ""
        if before == ";":
            return self.after_semicolon()
        if before in ("", "{", "}", "export", "default"):
            return True
        return False if before in ("=", "(", ",", "[", "!") else None

    def after_group(self, tok, start):
        if tok == "{":
            return self.brace_goal(start)
        if tok == "(":
            prev = self.previous()
            if prev == "await" and self.previous(2) == "for":
                return True
            return prev in _CONTROL and self.previous(2) not in (".", "#")
        return False

    def after_close(self, start):
        if self.previous() == "}" and self.words[self.closed_opener - 1 : self.closed_opener] == [
            "=>"
        ]:
            # Block-bodied arrows need parentheses to be the lhs of division.
            return True if self.newline(1, start) else None
        return self.closed_goal

    def slash_goal(self, start):
        prev = self.previous()
        if prev in (")", "}", "]"):
            return self.after_close(start)
        if prev in _OPERATOR:
            return True
        if self.previous(2) in (".", "#"):
            return False
        if prev in _PREFIX:
            return True
        # Contextual keywords, prefix vs postfix updates and implicit statement
        # boundaries may require a parser. Refuse at the slash, not at the word.
        if prev in _CONTEXTUAL:
            return None
        if prev in ("++", "--"):
            return self.update_goal()
        return None if self.newline(1, start) else False

    def update_goal(self):
        operand = self.previous(2)
        if (
            operand.isidentifier()
            and operand not in _PREFIX
            and operand not in _CONTEXTUAL
            and not self.newline(2, self.offsets[-1])
        ):
            return False
        return None

    def read_slash(self, start):
        goal = self.slash_goal(start)
        if goal is False:
            return "/", start + 1
        if goal and (m := _REGEX_LITERAL.match(self.text, start)):
            return m[0], m.end()
        raise ValueError("ambiguous slash or malformed regexp")

    def read_quasi(self, pos):
        # Only substitution delimiters and the final backtick enter the token
        # stream. Raw text is never code. The ordinary stack handles nesting.
        if not (m := _QUASI.match(self.text, pos)):
            raise ValueError("unterminated template")
        self.quasi = False
        if m[1] == "`" and self.template_open:
            opening = self.template_open.pop()
            self.templates[m.start(1)] = (opening, m.end(1))
        return m[1], m.start(1), m.end()

    def lex_token(self, pos):
        if self.quasi:
            return self.read_quasi(pos)
        match = _TOKEN.match(self.text, pos)
        assert match is not None  # final alternative matches any character
        start, pos = pos, match.end()
        if match.lastgroup == "skip":
            if _NL.search(match[0]):
                self.line_starts.add(len(self.words))
            return None, pos
        if match.lastgroup:
            raise ValueError("unsupported JS lexical context")
        tok = match[0]
        if tok == "`":
            self.template_open.append(start)
            return self.read_quasi(pos)
        if tok == "/":
            tok, pos = self.read_slash(start)
        return tok, start, pos

    def lex(self):
        pos = 0
        while pos < len(self.text):
            token = self.lex_token(pos)
            if len(token) == 2:
                pos = token[1]
                continue
            tok, start, pos = token
            self.record(tok, start)
        if self.stack or self.quasi:
            raise ValueError("unclosed JS delimiter")
        return (
            self.words,
            self.offsets,
            self.ends,
            self.openers,
            self.owners,
            self.line_starts,
            self.parents,
            self.templates,
        )

    def record(self, tok, start):
        i = len(self.words)
        self.parents[i] = self.stack[-1][0] if self.stack else None
        if tok in _CLOSE:
            self.stack.append((i, self.after_group(tok, start)))
        elif tok in (")", "]", "}"):
            if not self.stack:
                raise ValueError("unbalanced JS delimiter")
            opener, self.closed_goal = self.stack.pop()
            self.closed_opener = opener
            if _CLOSE[self.words[opener]] != tok:
                raise ValueError("unbalanced JS delimiter")
            self.ends[opener] = i
            self.openers[i] = opener
            self.quasi = self.words[opener] == "${"
        elif self.stack and (_string(tok) or tok) in ("transition", "animation"):
            self.owners[i] = self.stack[-1][0]
        self.words.append(tok)
        self.offsets.append(start)


_PLAIN_INDEX = re.compile(r"0|[1-9][0-9]*")
_UNICODE_ESCAPE = re.compile(r"\\u(?:([0-9a-fA-F]{4})|\{([0-9a-fA-F]{1,6})\})")


def _decode_key(word):
    out = []
    end = 0
    for match in _UNICODE_ESCAPE.finditer(word):
        if "\\u" in word[end : match.start()]:
            return None
        codepoint = int(match.group(1) or match.group(2), 16)
        if codepoint > 0x10FFFF or 0xD800 <= codepoint <= 0xDFFF:
            return None
        out.extend((word[end : match.start()], chr(codepoint)))
        end = match.end()
    if "\\u" in word[end:]:
        return None
    out.append(word[end:])
    return "".join(out)


def _string(word):
    return word[1:-1] if word.startswith(('"', "'")) else None


def _motion_module(name):
    return name is not None and (name in _MOTION_MODULES or bool(_MOTION_CDN.fullmatch(name)))


def _lenis_version(name):
    """'legacy' or 'current' when a module specifier establishes Lenis's precedence, else None."""
    m = _LENIS_SPECIFIER.fullmatch(name) if name is not None else None
    if m is None:
        return None
    return "legacy" if m[1] or tuple(map(int, m.groups()[1:])) < (1, 1, 3) else "current"


def _vector(raw):
    m = _VECTOR.fullmatch(raw)
    if m:
        return list(map(float, m.groups()))
    return None


def _ease(raw, library=None):
    quoted = _string(raw)
    if quoted is None:
        return (
            _vector(raw[1:-1])
            if library in (None, "motion") and raw.startswith("[") and raw.endswith("]")
            else None,
            "bezier",
        )
    if (
        library == "gsap"
        and quoted not in _REGISTERED_EASE | {"none"}
        and not _valid_ease_config(quoted)
    ):
        return None, "name"
    if library == "motion" and quoted not in _MOTION_EASE:
        return None, "name"
    return quoted, "name"


def _position(raw):
    if re.fullmatch(_NUM, raw):
        return float(raw), "px"
    quoted = _string(raw)
    if quoted and (match := re.fullmatch(rf"([+-])=({_NUM})(px)?", quoted)):
        number = float(match[2]) * (1 if match[1] == "+" else -1)
        if math.isfinite(number):
            return number, "relative-px"
    return quoted, "position"


def _literal(p, raw, library=None):
    if p == "offset":
        try:
            value = json.loads(raw)
        except (ValueError, TypeError):
            return None, None
        # Framer Motion useScroll: https://motion.dev/docs/react-use-scroll
        return (value, "intersections") if _valid_offset(value) else (None, None)
    if p == "ease":
        return _ease(raw, library)
    if p in ("start", "end"):
        return _position(raw)
    if p == "scrub" and raw in ("true", "false"):
        return raw == "true", "boolean"
    if re.fullmatch(_NUM, raw):
        return float(raw), _NUM_UNITS[p]
    return None, None


def span_value(prop, text):
    if text.startswith(('"', "'")) and not text.endswith(text[0]):
        return None, None
    if m := _TIME_TOKEN.fullmatch(text):
        return float(m[1]) / (1000 if _ascii_lower(m[2]) == "ms" else 1), "s"
    if prop == "ease" and not text.startswith(('"', "'", "[")):
        return _css_ease(_ascii_lower(text))
    return _literal(prop, text)


_CSS_EASE = set("linear ease ease-in ease-out ease-in-out".split())
_ANIM_FLAGS = {
    word: group
    for group in (
        "both forwards backwards",
        "alternate reverse alternate-reverse",
        "infinite",
        "running paused",
    )
    for word in group.split()
}
_CSS_WORD = re.compile(rf"cubic-bezier\([^()]*\)(?=[{_CSS_SPACE}]|$)|[^{_CSS_SPACE}]+", re.I | re.A)


def _keyword_group(key, word):
    folded = _ascii_lower(word)
    if folded in ("step-start", "step-end"):
        return None
    if key == "animation" and folded in _ANIM_FLAGS:
        return _ANIM_FLAGS[folded]
    if folded in ("inherit", "unset", "initial", "revert", "revert-layer", "default"):
        return None
    return "name" if re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_-]*", word) else None


def _css_ease(word):
    if word.startswith("cubic-bezier(") and word.endswith(")"):
        match = _CSS_VECTOR.fullmatch(word[13:-1])
        v = list(map(float, match.groups())) if match else None
        u = "bezier"
    else:
        v, u = _ease('"' + word + '"')
    if u == "bezier" and not (v and 0 <= v[0] <= 1 and 0 <= v[2] <= 1):
        return None, u
    return v, u


def _css_time(m, index):
    value = float(m[1]) / (1000 if _ascii_lower(m[2]) == "ms" else 1)
    return value if index or value >= 0 else None


def _css_parts(raw, key):
    # ponytail: a single shorthand; reject lists and ambiguous tokens as a unit.
    times = 0
    keywords = set()
    ease = False
    parts = []
    for m in _CSS_WORD.finditer(raw):
        word = m[0]
        time = _TIME_TOKEN.fullmatch(word)
        if time and times < 2:
            p = ("duration", "delay")[times]
            v, u = _css_time(time, times), "s"
            times += 1
        elif _ascii_lower(word) in _CSS_EASE or _ascii_lower(word).startswith("cubic-bezier("):
            if ease:
                return []
            ease = True
            p = "ease"
            v, u = _css_ease(_ascii_lower(word))
        else:
            group = _keyword_group(key, word)
            if not group or group in keywords:
                return []
            keywords.add(group)
            continue
        parts.append((p, v, u, m.start(), m.end()))
    return parts


def _literal_key(raw):
    """The decoded string a lone quoted or backtick literal (no `${`) spells; else None."""
    if len(raw) < 2 or raw[0] != raw[-1] or raw[0] not in "'\"`":
        return None
    if raw[0] == "`":
        literal = None if "${" in raw else raw[1:-1]
    else:
        literal = _string(raw)
    if literal is None:
        return None
    return _decode_key(literal) if "\\u" in literal else literal


def _valid_receiver(receiver):
    decoded = _decode_key(receiver) if "\\u" in receiver else receiver
    return (
        decoded is not None
        and decoded.replace("$", "a").isidentifier()
        and decoded not in _JS_RESERVED_WORDS
    )


class _Scan:
    def __init__(self, text):
        self.text = text
        (
            self.w,
            self.at,
            self.ends,
            self.openers,
            self.owners,
            self.line_starts,
            self.parents,
            self.templates,
        ) = _Lexer(text).lex()
        self.rows = []
        self.missed = 0
        self.motion_import = None
        self.lenis_versions = None
        self.objects = {}
        self.chains = {}
        self.held = {}
        self.survives = {}
        self.arguments = {}
        self.optional = {}
        self.optional_skips = {}
        self.timeline_names = None
        self.candidate = None
        self.css_fields = set()
        self.style_value_owners = self.mark_style_values()

    def mark_style_fields(self, group, owners):
        keys = set()
        valid = True
        for start, end in self.fields(group):
            key = self.field_key(start, end)
            if key == "style" and start + 2 < end and self.w[start + 1] == ":":
                if self.w[start + 2] == "{":
                    owners.add(start + 2)
            if key is None or key == "?" or key == "__proto__" or key in keys:
                valid = False
            else:
                keys.add(key)
        return valid

    def mark_style_values(self):
        owners = set()
        self.valid_objects = set()
        for group, word in enumerate(self.w):
            if word == "{" and self.mark_style_fields(group, owners):
                self.valid_objects.add(group)
        return owners

    def fields(self, group):
        first = i = group + 1
        end = self.ends[group]
        while i < end:
            if self.w[i] == ",":
                yield first, i
                first = i + 1
            i = self.ends.get(i, i) + 1
        if first < end:
            yield first, end

    def object(self, a, b):
        return a < b and self.w[a] == "{" and self.ends[a] == b - 1

    def target(self, a, b):
        t = _string(self.w[a]) if b == a + 1 else None
        return t if valid_target(t) else "unknown"

    def items(self, g):
        if g in self.objects:
            return self.objects[g]
        items = {}
        for a, b in self.fields(g):
            key = _string(self.w[a]) or self.w[a]
            if not (
                a + 2 < b
                and self.w[a + 1] == ":"
                and (key.isidentifier() or key in _KEBAB_LONGHANDS)
                and key not in items
                and key != "__proto__"
            ):
                # Spreads/computed/duplicate keys can replace even an earlier literal value.
                self.missed += 1
                items.clear()
                break
            items[key] = (key, a + 2, b)
        self.objects[g] = items.values()
        return self.objects[g]

    def emit(self, t, p, v, u, a, b):
        if not valid_value(p, v, u):
            self.missed += 1
            return
        self.rows.append([t, p, v, u, a, b])
        # Skipped candidate rows are removed by run; cap only retained rows.
        if len(self.rows) >= MAX_ROWS and not self.skipped_by_optional_chain(self.candidate):
            raise ValueError("motion row limit")

    def prop(self, t, p, a, b, library=None):
        start, end = self.at[a], self.at[b - 1] + len(self.w[b - 1])
        raw = self.text[start:end] if end - start <= 256 else ""
        v, u = _literal(p, raw, library)
        self.emit(t, p, v, u, start, end)

    def motion_allowed(self, motion_type, has_type, physics, visual_duration=False):
        if motion_type == "spring":
            return {"delay", *_SPRING} | (
                {"duration"} if not physics and not visual_duration else set()
            )
        if motion_type in {"inertia", "decay"} or has_type and motion_type is None:
            return {"delay"}
        return {"duration", "delay", "ease"}

    def motion_override(self, items, animated_keys=()):
        return "?" in animated_keys or any(
            key == "default"
            or key in animated_keys
            or self.object(a, b)
            or key not in _MOTION_TRANSITION_OPTIONS
            and not (key.startswith("on") and len(key) > 2 and key[2].isupper())
            for key, a, b in items
        )

    def withhold_motion_overrides(self, items, animated_keys=()):
        if not self.motion_override(items, animated_keys):
            return False
        self.missed += sum(key in _MOTION for key, _, _ in items)
        return True

    def motion_props(self, g, t, animated_keys=()):
        items = list(self.items(g))
        if self.withhold_motion_overrides(items, animated_keys):
            return
        self.motion_values(items, t)

    def motion_values(self, items, t):
        options = {key: (a, b) for key, a, b in items}
        type_option = options.get("type")
        motion_type = (
            _string(self.w[type_option[0]])
            if type_option
            and type_option[1] == type_option[0] + 1
            and "\\" not in self.w[type_option[0]]
            else None
        )
        allowed = self.motion_allowed(
            motion_type,
            type_option is not None,
            any(key in options for key in _SPRING),
            "visualDuration" in options,
        ) - self.clamped_duration(motion_type, options)
        for p, a, b in items:
            if p in _MOTION:
                if p in allowed:
                    self.prop(t, p, a, b, "motion" if p == "ease" else None)
                else:
                    self.missed += 1

    def clamped_duration(self, motion_type, options):
        """motion-dom 12.43.0 clamps a duration-based spring to 0.01-10 s, so one outside that
        is not what plays: withhold it (rounds 49-50, B25/B27). Without `type` Motion plays a
        tween of the stated duration, spring keys or not, unless `inherit` merges a parent's
        `type` (JSAnimation.mjs:63-66, resolve-transition.mjs:7-9)."""
        inherited = motion_type is None and "inherit" in options
        spring = motion_type == "spring" or inherited and any(k in options for k in _SPRING_KEYS)
        duration = options.get("duration")
        value = self.numeric_value(duration) if spring and duration else None
        return {"duration"} if value is not None and not 0.01 <= value <= 10 else set()

    def props(self, g, t, allowed, library=None):
        for p, a, b in self.items(g):
            if p in allowed:
                self.prop(t, p, a, b, library if p == "ease" else None)

    def scroll_target(self, g):
        items = list(self.items(g))
        for key, a, b in items:
            if key == "trigger":
                return self.target(a, b)
        for key, a, b in items:
            if key == "pin" and b == a + 1 and _string(self.w[a]) is not None:
                return self.target(a, b)
        return "unknown"

    def scroll_end_target(self, g, target, a, b):
        raw = _string(self.w[a]) if b == a + 1 else None
        if self.numeric_argument((a, b)) or (raw and raw.startswith("+=") and " " not in raw):
            return target
        for key, x, y in self.items(g):
            if key == "endTrigger":
                return self.target(x, y)
        return target

    def scroll(self, g):
        t = self.scroll_target(g)
        for p, a, b in self.items(g):
            if p in _SCROLL:
                if p == "end" and self.falsy_scroll_end(a, b):
                    self.missed += 1
                    continue
                self.prop(self.scroll_end_target(g, t, a, b) if p == "end" else t, p, a, b)

    def falsy_scroll_end(self, a, b):
        return (
            self.numeric_argument((a, b))
            and self.numeric_value((a, b)) == 0
            or b == a + 1
            and (self.w[a] in {"null", "false", "undefined"} or _string(self.w[a]) == "")
        )

    def numeric_value(self, arg):
        if not self.numeric_argument(arg):
            return None
        a, b = arg
        sign = 1
        while a < b and self.w[a] in {"(", "+", "-"}:
            if self.w[a] == "-":
                sign = -sign
            a += 1
        while a < b and self.w[b - 1] == ")":
            b -= 1
        start, end = self.at[a], self.at[b - 1] + len(self.w[b - 1])
        literal = self.text[start:end].replace("_", "")
        try:
            if literal.lower().startswith(("0x", "0o", "0b")):
                return sign * int(literal, 0)
            return sign * float(literal)
        except (ValueError, OverflowError):
            return None

    def numeric_argument(self, arg):
        # Signs and parentheses around a literal still give a number, and GSAP picks its
        # overload by the runtime type; `1.` is a number too. Tokens, so comments don't count.
        a, b = arg
        while a < b and self.w[a] in {"(", "+", "-"}:
            a += 1
        while a < b and self.w[b - 1] == ")":
            b -= 1
        if a == b:
            return False
        start, end = self.at[a], self.at[b - 1] + len(self.w[b - 1])
        return bool(_JS_NUM_LITERAL.fullmatch(self.text[start:end]))

    def string_literal(self, arg):
        a, b = arg
        return b == a + 1 and _string(self.w[a]) is not None

    def position_literal(self, arg):
        return self.string_literal(arg) or self.numeric_argument(arg)

    def modern_position_from_to(self, args):
        second_is_number = self.numeric_argument(args[1])
        return not second_is_number and self.object(*args[-2]) and self.position_literal(args[-1])

    def legacy_tween(self, args):
        return not (
            self.object(*args[1])
            and not self.object(*args[-1])
            or self.modern_position_from_to(args)
        )

    def receiver(self, i):
        if i >= 3 and self.w[i - 2] == "?":
            return self.w[i - 3]
        return self.w[i - 2] if i >= 2 else ""

    def legacy_timeline_form(self, i, args, method, arity):
        if len(args) != arity + 2 or not self.numeric_argument(args[1]):
            return False
        receiver = self.receiver(i)
        if method == "fromTo" or receiver in {"gsap", "TweenMax", "TweenLite"}:
            self.missed += 1
        return True

    def tween(self, i, args, method):
        arity = 3 if method == "fromTo" else 2
        if self.legacy_timeline_form(i, args, method, arity):
            return
        if len(args) not in (arity, arity + 1):
            return
        self.tween_options(i, args, method, arity)

    def tween_options(self, i, args, method, arity):
        # ponytail: renamed receivers hide variable options; add resolution if misses matter.
        receiver = self.receiver(i)
        clearly_gsap = method == "fromTo" or receiver in {"gsap", "TweenMax", "TweenLite"}
        if len(args) == arity + 1 and self.legacy_tween(args):
            if clearly_gsap:
                self.missed += 1
            return
        if not self.object(*args[arity - 1]):
            if clearly_gsap:
                self.missed += 1
            return
        t = self.target(*args[0])
        # GSAP applies a fromTo start object as a zero-length set.
        self.gsap(args[arity - 1][0], t, clearly_gsap)

    def gsap(self, g, t, clearly_gsap=False):
        items = self.items(g)
        keyframed, overrides_ease = self.keyframe_options(items)
        withheld = (
            {"duration"}
            if keyframed
            and any(key == "duration" and self.numeric_value((a, b)) == 0 for key, a, b in items)
            else set()
        )
        if overrides_ease and any(key == "ease" for key, _, _ in items):
            withheld.add("ease")
            self.missed += 1
        self.props(g, t, _GSAP - withheld, "gsap")
        self.missed += "duration" in withheld
        self.gsap_nested(g, t, clearly_gsap, keyframed=keyframed)

    def falsy_keyframes(self, keyframes):
        a, b = keyframes
        return (
            a + 1 == b and (self.w[a] in {"null", "false", "undefined"} or _string(self.w[a]) == "")
        ) or self.numeric_value(keyframes) == 0

    def has_proto_key(self, fields):
        return any(
            self.w[start] == "__proto__" or _string(self.w[start]) == "__proto__"
            for start, _ in fields
        )

    def keyframes_is_array(self, a, b):
        return a < b and self.w[a] == "[" and self.ends[a] == b - 1

    def keyframes_override_ease(self, a, b, outer_ease):
        if self.keyframes_is_array(a, b):
            return False
        if not self.object(a, b):
            return True
        fields = list(self.fields(a))
        missed = self.missed
        items = list(self.items(a))
        unreadable = bool(fields) and not items
        if unreadable:
            self.missed = missed
        return self.keyframes_items_override(items, fields, unreadable, outer_ease)

    def keyframes_items_override(self, items, fields, unreadable, outer_ease):
        return (
            any(key == "ease" for key, _, _ in items)
            or self.has_proto_key(fields)
            or (unreadable and outer_ease)
        )

    def keyframe_options(self, items):
        keyframes = next(((a, b) for key, a, b in items if key == "keyframes"), None)
        keyframed = keyframes is not None and not self.falsy_keyframes(keyframes)
        outer_ease = any(key == "ease" for key, _, _ in items)
        overrides_ease = keyframed and self.keyframes_override_ease(*keyframes, outer_ease)
        return keyframed, overrides_ease

    def timeline(self, g, t, clearly_gsap=False):
        self.props(g, t, {"delay"}, "gsap")
        self.missed += sum(key in _GSAP - {"delay"} for key, _, _ in self.items(g))
        self.gsap_nested(g, t, clearly_gsap, timeline=True)

    def gsap_nested(self, g, t, clearly_gsap, timeline=False, keyframed=False):
        for key, x, y in self.items(g):
            if not self.object(x, y):
                if clearly_gsap and key in {"scrollTrigger", "defaults"}:
                    value = self.w[x]
                    if key != "scrollTrigger" or y != x + 1 or not _string(value):
                        self.missed += 1
                continue
            if key == "scrollTrigger":
                self.scroll(x)
            elif key == "defaults":
                self.gsap_defaults(x, t, timeline, keyframed)

    def gsap_defaults(self, defaults, target, timeline, keyframed):
        if timeline:
            self.props(defaults, target, _GSAP, "gsap")
        elif keyframed:
            self.missed += sum(key in _GSAP for key, _, _ in self.items(defaults))

    def lenis_props(self, g):
        options = {key: (a, b) for key, a, b in self.items(g)}
        duration, lerp = options.get("duration"), options.get("lerp")
        if duration is not None and self.numeric_value(duration) == 0:
            self.lenis_zero_duration(lerp)
        elif duration is not None and lerp is not None and self.lenis_import() != "current":
            self.lenis_unestablished(g, lerp)
        else:
            self.lenis_other_mode(g, options, duration, lerp)

    def lenis_zero_duration(self, lerp):
        self.missed += 1
        if lerp is None:
            return
        if self.numeric_argument(lerp) and self.numeric_value(lerp) != 0:
            self.prop("unknown", "lerp", *lerp)
        else:
            self.missed += 1

    def lenis_import(self):
        """The precedence this script's Lenis import or require establishes; None if none or
        they disagree. ponytail: script-wide, like Motion's import (a shadowing name counts)."""
        if self.lenis_versions is None:
            self.lenis_versions = {
                _lenis_version(_string(self.w[k + 1]))
                for k, word in enumerate(self.w[:-1])
                if word in ("from", "import")
                or word == "("
                and self.w[k - 1 : k] in (["require"], ["import"])
            } - {None}
        return next(iter(self.lenis_versions)) if len(self.lenis_versions) == 1 else None

    def lenis_unestablished(self, g, lerp):
        """Both options without lenis>=1.1.3: the wheel may take lerp, so duration is unread;
        legacy Lenis takes a nonzero lerp, as when it is alone (round 53, B31)."""
        self.missed += 1
        if self.lenis_import() == "legacy" and self.numeric_value(lerp) != 0:
            self.props(g, "unknown", {"lerp"})
        else:
            self.missed += 1

    def lenis_other_mode(self, g, options, duration, lerp):
        if "duration" in options or "easing" in options:
            if lerp is not None:
                self.missed += 1
            if duration is not None:
                self.prop("unknown", "duration", *duration)
        elif lerp is not None and self.numeric_value(lerp) == 0:
            self.missed += 1
        else:
            self.props(g, "unknown", {"lerp", "duration"})

    def lenis_call(self, args, name):
        g = args[0][0]
        keys = {self.w[a] for a, b in self.fields(g) if a + 1 < b and self.w[a + 1] == ":"}
        if name == "Lenis" or keys & {"lerp", "duration"} and keys & _LENIS_ONLY:
            self.lenis_props(g)

    def unwrap_parens(self, a, b):
        while a < b and self.w[a] == "(" and self.ends.get(a) == b - 1:
            a, b = a + 1, b - 1
        return a, b

    def field_key(self, start, end):
        """A field's key: `key:`, `'key':` or shorthand `key`; '?' if it may be any; else None."""
        word = self.w[start]
        if word in ("...", "["):
            return self.computed_field_key(start, end)
        raw = _string(word)
        key = raw if raw is not None else word
        if "\\u" in key:
            key = _decode_key(key)
            if key is None:
                return "?"
        if raw is not None and "\\" in key:
            return "?"
        if not key.isidentifier():
            return None
        return key if end == start + 1 or self.w[start + 1] == ":" else None

    def computed_field_key(self, start, end):
        """`[<one string literal>]:` names that key; a spread or other computed key may be any."""
        close = self.ends.get(start)
        if close is None or close + 1 >= end or self.w[close + 1] != ":":
            return "?"
        key = _literal_key(self.text[self.at[start] + 1 : self.at[close]].strip())
        return key if key and "\\" not in key and key.isidentifier() else "?"

    def motion_keyframe_keys(self, arg):
        a, b = self.unwrap_parens(*arg)
        if not self.object(a, b):
            return set()
        return {self.field_key(start, end) for start, end in self.fields(a)} - {None}

    def motion_animate(self, i, args):
        # B6's tiers for the options too (round 46, B22): only Motion's own `animate` is tier S;
        # moofx's `.animate(prop, value, {duration:500})` is milliseconds.
        tier = "S" if self.motion_animate_binding(i) else "W"
        if not self.seconds(tier, args[2][0]):
            self.missed += 1
            return
        animated_keys = self.motion_keyframe_keys(args[1])
        self.motion_props(args[2][0], self.target(*args[0]), animated_keys)

    def motion_animate_binding(self, i):
        """Whether the `animate` at word i is Motion's (rounds 46-49, B22/B25): a bare call
        bound by a Motion import or the UMD `Motion` global destructured, or a member call on
        `Motion`, `window.Motion`, `globalThis.Motion` or a Motion namespace import.
        ponytail: a local `animate` or namespace name shadowing that binding still counts."""
        bare, namespaces = self.motion_bindings()
        if i == 0 or self.w[i - 1] not in (".", "#"):
            return bare
        if self.w[i - 1] != "." or i < 2:
            return False
        receiver = i - 2
        if self.w[receiver] in namespaces and (receiver == 0 or self.w[receiver - 1] != "."):
            return True
        return self.motion_global(receiver)

    def motion_global(self, j):
        """`Motion`, `window.Motion` or `globalThis.Motion` at word j, not itself a member."""
        if self.w[j] != "Motion":
            return False
        if j >= 2 and self.w[j - 1] == "." and self.w[j - 2] in ("window", "globalThis"):
            j -= 2
        return j == 0 or self.w[j - 1] not in (".", "#")

    def motion_bindings(self):
        """(whether a bare `animate` is bound to Motion's, the Motion namespace import names)."""
        if self.motion_import is None:
            namespaces = set()
            bare = [self.binds_motion(k, word, namespaces) for k, word in enumerate(self.w[:-1])]
            self.motion_import = any(bare), namespaces
        return self.motion_import

    def binds_motion(self, k, word, namespaces):
        """Whether word k binds a bare `animate` to Motion's; collects Motion namespace names."""
        if word == "from" and _motion_module(_string(self.w[k + 1])):
            if k >= 4 and self.w[k - 4 : k - 1] == ["import", "*", "as"]:
                namespaces.add(self.w[k - 1])
            return self.motion_import_clause(k)
        return word == "=" and k > 0 and self.w[k - 1] == "}" and self.motion_destructure(k)

    def binds_animate(self, o, close):
        names = [",", *self.w[o + 1 : close], ","]
        return any(names[j - 1 : j + 2] == [",", "animate", ","] for j in range(1, len(names)))

    def motion_import_clause(self, k):
        o = self.openers.get(k - 1)
        if o is None or self.w[k - 1] != "}":
            return False
        default = (
            o >= 3 and self.w[o - 2].isidentifier() and self.w[o - 3 : o : 2] == ["import", ","]
        )
        return self.binds_animate(o, k - 1) and (self.w[o - 1 : o] == ["import"] or default)

    def motion_destructure(self, k):
        """Motion's UMD include, `const {…, animate, …} = Motion` (or `window.`/`globalThis.`),
        ending at `;`, the end of the source or a line break before the next statement."""
        o = self.openers.get(k - 1)
        if o is None:
            return False
        end = k + 2 if self.w[k + 1] == "Motion" else k + 4
        if end == k + 4 and not (
            self.w[k + 1 : k + 3] in (["window", "."], ["globalThis", "."])
            and self.w[k + 3 : k + 4] == ["Motion"]
        ):
            return False
        # `const {…} = Motion, cube = …` (Terser's join_vars): with the pattern first in its
        # declaration, a comma after the one-word initializer separates declarators (B27).
        declares = self.w[o - 1 : o] in (["const"], ["let"], ["var"])
        return self.statement_ends(end, declares) and self.binds_animate(o, k - 1)

    def statement_ends(self, end, declarator=False):
        """Whether the expression before word `end` ends there: `;`, the end of the source, a
        `,` before the next declarator, or a line break before a name other than `in` or
        `instanceof`, which cannot continue it (automatic semicolon insertion).
        ponytail: other line terminators and `$`-names abstain; add them if a real site needs."""
        if end >= len(self.w) or self.w[end] == ";" or declarator and self.w[end] == ",":
            return True
        gap = self.text[self.at[end - 1] + len(self.w[end - 1]) : self.at[end]]
        continues = self.w[end] in ("in", "instanceof")
        return "\n" in gap and self.w[end][:1].isidentifier() and not continues

    def call_method(self, i, name, args):
        if name in ("to", "from", "fromTo"):
            self.tween(i, args, name)
        elif name == "timeline":
            receiver = self.receiver(i)
            self.timeline(args[-1][0], "unknown", receiver == "gsap")
        elif name == "create":
            self.scroll(args[0][0])
        elif name == "animate" and len(args) == 3:
            self.motion_animate(i, args)
        elif i > 0 and self.w[i - 1] == "new" and len(args) == 1:
            self.lenis_call(args, name)

    def member_dot(self, i):
        return self.w[i] == "." or (
            self.w[i] == "?" and i + 1 < len(self.w) and self.w[i + 1] == "."
        )

    def browser_global_scrolltrigger(self, i):
        trigger = i - 3 if self.w[i - 2] == "?" else i - 2
        dot = trigger - 1
        receiver = dot - (2 if self.w[dot - 1] == "?" else 1)
        return (
            receiver >= 0
            and self.w[receiver] in {"window", "globalThis", "self"}
            and (receiver == 0 or not self.member_dot(receiver - 1))
            and self.member_dot(dot)
        )

    def bundled_scrolltrigger(self, i, args):
        """A qualified two-argument call is GSAP's own bundled code (round 8), unless the
        qualifier is a browser global."""
        trigger = i - 3 if self.w[i - 2] == "?" else i - 2
        qualified = trigger >= 2 and self.member_dot(trigger - 1)
        return len(args) == 2 and qualified and not self.browser_global_scrolltrigger(i)

    def unread_scroll_options(self, i, args):
        trigger = i - 3 if self.w[i - 2] == "?" else i - 2
        if trigger < 0 or self.w[trigger] != "ScrollTrigger" or not self.member_dot(trigger + 1):
            return None
        if len(args) not in (1, 2) or self.bundled_scrolltrigger(i, args):
            return None
        if self.object(*args[0]):
            return False
        if self.string_literal(args[0]):
            return True  # GSAP reads a string as the trigger: there are no options to read
        self.missed += 1
        return True

    def unread_known_options(self, i, name, args):
        scroll = self.unread_scroll_options(i, args) if name == "create" else None
        if scroll is not None:
            return scroll
        if len(args) != 1 or self.object(*args[0]):
            return False
        receiver = self.receiver(i)
        is_new = i > 0 and self.w[i - 1] == "new"
        if (receiver, name) == ("gsap", "timeline") or (is_new and name == "Lenis"):
            self.missed += 1
            return True
        return False

    def call_has_options(self, name, args):
        return bool(args) and (
            name in ("to", "from", "fromTo")
            or (name == "create" and self.object(*args[0]))
            or (name != "create" and self.object(*args[-1]))
        )

    def non_gsap_timeline(self, j):
        """Whether word j is an invoked `.timeline(` not on `gsap`: Anime.js `anime.timeline`
        options are milliseconds (round 50, B28). An uninvoked `this.timeline` is a name that
        the binding rule resolves (round 51, B29). ponytail: a renamed `gsap`
        (`const g = gsap`) also abstains; add binding resolution if real sites need it."""
        return (
            j > 0
            and self.w[j - 1 : j + 1] == [".", "timeline"]
            and (self.w[j + 1 : j + 2] == ["("] or self.w[j + 1 : j + 4] == ["?", ".", "("])
            and self.receiver(j) != "gsap"
        )

    def timeline_bindings(self):
        """Names assigned from a chain holding a non-GSAP `.timeline(` (round 51, B28b).
        ponytail: any binding of the name anywhere taints it in the whole script, and aliases
        (`const b = tl`) are not followed; add scope or alias tracking if real sites need it."""
        names = set()
        for k in range(1, len(self.w)):
            if not self.non_gsap_timeline(k):
                continue
            root = end = k
            while end is not None and end >= 0:
                root = end
                end, verdict = self.receiver_step(end)
                if verdict is not None:
                    break
            if root >= 2 and self.w[root - 1] == "=" and _valid_receiver(self.w[root - 2]):
                names.add(self.w[root - 2])
        return names

    def on_unverified_timeline(self, i):
        """The one receiver gate for every member call (rounds 50-51, B28/B28b): the call at
        word i, or a receiver in its chain, is a non-GSAP `.timeline` or a name bound to one."""
        if self.timeline_names is None:
            self.timeline_names = self.timeline_bindings()
        j = i
        while j is not None and j >= 0:
            if self.non_gsap_timeline(j) or (j != i and self.w[j] in self.timeline_names):
                return True
            j, verdict = self.receiver_step(j)
            if verdict is not None:
                return False
        return False

    def call(self, i, name, group):
        rows, missed = len(self.rows), self.missed
        self.read_call(i, name, group)
        read = len(self.rows) > rows or self.missed > missed
        if read and self.on_unverified_timeline(i):
            del self.rows[rows:]
            self.missed = missed + 1

    def read_call(self, i, name, group):
        args = list(self.fields(group))
        if name == "useScroll":
            if len(args) == 1 and self.object(*args[0]):
                self.props(args[0][0], "unknown", {"offset"})
        elif self.unread_known_options(i, name, args):
            return
        elif self.call_has_options(name, args):
            self.call_method(i, name, args)
        elif name == "animate" and len(args) == 3 and self.motion_animate_binding(i):
            self.missed += 1  # Motion's options in a variable are unread (round 49, B25)

    def css_literal(self, i, end):
        if end != i + 1:
            return None, None
        if self.w[i].startswith(("'", '"')):
            return self.w[i][1:-1], self.at[i] + 1
        if self.w[i] == "`" and self.at[i] in self.templates:
            opening, closing = self.templates[self.at[i]]
            return self.text[opening + 1 : closing - 1], opening + 1
        return None, None

    def css(self, i, end, key, overridden=()):
        raw, pos = self.css_literal(i, end)
        parts = _css_parts(raw, key) if raw is not None and len(raw) <= 512 else []
        if not parts or not all(valid_value(p, v, u) for p, v, u, _, _ in parts):
            self.missed += 1
            return
        kept = [part for part in parts if part[0] not in overridden]
        self.missed += len(kept) < len(parts)
        for p, v, u, a, b in kept:
            self.emit("unknown", p, v, u, pos + a, pos + b)

    def overridden(self, g, value, key):
        """The components a timing longhand after `value` in literal g sets over its `key`
        shorthand; a longhand before it is reset by the shorthand (round 44, B16)."""
        starts, keys, _, _ = self.held_fields(g)
        longhands = _TIMING_LONGHANDS[key]
        return {longhands[k] for k in keys[bisect.bisect_right(starts, value) :] if k in longhands}

    def css_value_end(self, start):
        i = start
        while i < len(self.w):
            if self.w[i] in (",", "}", "]", ")", ";"):
                break
            i = self.ends.get(i, i) + 1
        return i

    def style_target(self, arg):
        a, b = arg
        return b - a >= 3 and self.w[b - 2 : b] == [".", "style"]

    def object_assign_style(self, args):
        if len(args) < 2 or not self.style_target(args[0]):
            return
        last = len(args) - 1
        for n, (a, b) in enumerate(args[1:], 1):
            if not self.object(a, b):
                continue
            for key, value, end in self.items(a):
                if key in {"transition", "animation"}:
                    # A later argument can replace it (round 42, B12): one unread.
                    if n == last:
                        self.css(value, end, key, self.overridden(a, value, key))
                    else:
                        self.missed += 1
                    self.css_fields.add(value - 2)

    def literal_string(self, a, b):
        if b == a + 1 and self.w[a].startswith(("'", '"')):
            raw = self.w[a][1:-1]
            return _decode_key(raw) if "\\u" in raw else raw
        if b == a + 1 and self.w[a] == "`" and self.at[a] in self.templates:
            opening, closing = self.templates[self.at[a]]
            raw = self.text[opening + 1 : closing - 1]
            return None if "${" in raw else (_decode_key(raw) if "\\u" in raw else raw)
        return None

    def set_property(self, args):
        if len(args) < 2:
            return
        key = self.literal_string(*args[0])
        if key in {"transition", "animation"}:
            self.css(args[1][0], args[1][1], key)

    def style_field(self, i):
        if self.w[i + 1] == "=":
            return self.w[max(0, i - 2) : i] == ["style", "."]
        owner = self.owners.get(i)
        # A transition or animation, CSS string or Motion object, is guarded from its own
        # literal, wherever it sits (rounds 42-43, B11-B13).
        return (
            owner is not None
            and self.w[owner] == "{"
            and any(a == i + 2 for _, a, _ in self.items(owner))
            and self.enclosing_objects_survive(owner)
        )

    def enclosing_objects_survive(self, owner):
        """A caller's spread or a merge call can replace a whole `style`/`animate`/variants
        value, or the literal holding a transition or animation, so every literal around owner
        must keep it, and the outermost must be element props (rounds 41-43, B8-B13). An
        abstention is one unread."""
        if self.literal_survives(owner):
            return True
        self.missed += 1
        return False

    def literal_survives(self, g):
        """Walk out through every enclosing object or array literal; memoised per literal."""
        walked = []
        while True:
            if g in self.survives:
                verdict = self.survives[g]
                break
            walked.append(g)
            g, verdict = self.enclosing_step(g)
            if verdict is not None:
                break
        self.survives.update(dict.fromkeys(walked, verdict))
        return verdict

    def enclosing_step(self, c):
        """(the literal or merge call enclosing c, None), or (None, verdict) at the top. c is a
        literal's opener, or the `(` of a merge call whose last argument held the value."""
        p = self.parents[c]
        if p is not None and self.w[p] == "[":
            # A later element can replace it (style arrays: later entries win; round 42, B12).
            end = self.ends[p] - (self.w[self.ends[p] - 1] == ",")
            return (p, None) if self.ends[c] + 1 == end else (None, False)
        if p is not None and self.w[p] == "{":
            held = self.held_safely(p, c)
            if held is not None:
                return (p, None) if held else (None, False)
        if p is None or self.w[p] != "(":
            return None, True
        return self.argument_step(c, p)

    def held_safely(self, g, c):
        """Whether object g keeps the literal c it holds; None when c is not a field value (g is
        a block or class body, so c is the outermost literal)."""
        starts, keys, colons, counts = self.held_fields(g)
        i = bisect.bisect_right(starts, c) - 1
        if colons[i] is None:
            return False if self.w[starts[i]] == "..." else None
        return c > colons[i] and None not in counts and counts[keys[i]] == 1

    def held_fields(self, g):
        """Field starts, keys, key colons and key counts of object g; cached."""
        if g not in self.held:
            starts, keys, colons, counts = [], [], [], {}
            for a, b in self.fields(g):
                key, colon = self.held_key(a, b)
                starts.append(a)
                keys.append(key)
                colons.append(colon)
                counts[key] = counts.get(key, 0) + 1
            self.held[g] = starts, keys, colons, counts
        return self.held[g]

    def held_key(self, start, end):
        """(the key a field sets, its `:` index or None). The key is None when the field may
        set any key: a spread, unknown computed key, `__proto__`, method, getter or setter."""
        key = self.field_key(start, end)
        word = self.w[start]
        colon = self.ends.get(start, end) + 1 if word == "[" else start + 1
        if colon >= end or self.w[colon] != ":":
            colon = None
        if key is None and colon is not None:
            # A quoted key may be any string; a plain integer key equals its string form.
            raw = _string(word)
            if raw is not None:
                key = None if "\\" in raw else raw
            elif _PLAIN_INDEX.fullmatch(word):
                key = word
        return (None if key in ("?", "__proto__") else key), colon

    def argument_step(self, c, p):
        """Judge c as an argument of the call (or grouping parentheses) at p (round 42, B10).
        The only argument publishes. A merge (Object.assign, mergeProps, or a first argument
        that is an object literal or a call) keeps c only as its last argument, and is then
        judged where it sits. Element props (`jsx(C,{…})`, `createElement("div",{…},children)`)
        are the second argument after a string, identifier or member first, when the callee is
        a known element factory or nothing after c can set a field (round 43, B14): an unknown
        `f(e,{…},more)` may be a merge, so it abstains. Anything else abstains."""
        starts, ends, merge, element, factory = self.call_arguments(p)
        i = bisect.bisect_right(starts, c) - 1
        whole = starts[i] == c if self.w[c] != "(" else self.call_paren_of(starts[i], ends[i]) == c
        if not whole or ends[i] != self.ends[c] + 1:
            return None, False
        if len(starts) == 1:
            return None, True
        if merge:
            return (p, None) if i == len(starts) - 1 else (None, False)
        later = zip(starts[i + 1 :], ends[i + 1 :], strict=True)
        return None, element and i == 1 and (factory or all(map(self.inert_argument, later)))

    def inert_argument(self, arg):
        """Whether arg is a string, number, null, undefined, `void 0` or boolean literal."""
        a, b = arg
        inert = self.w[a:b] in (["null"], ["undefined"], ["void", "0"], ["true"], ["false"])
        return inert or self.string_literal(arg) or self.numeric_argument(arg)

    def call_arguments(self, p):
        """Argument starts and ends of the call at p, and its merge, element and element-factory
        shapes; cached."""
        if p not in self.arguments:
            args = list(self.fields(p))
            q = self.before_bracket(p)
            assign = self.w[max(0, q - 2) : q + 1] == ["Object", ".", "assign"]
            name = self.callee_name(q)
            a, b = args[0]
            merge = assign or name == "mergeProps" or self.object(a, b)
            merge = merge or self.call_paren_of(a, b) is not None
            element = b == a + 1 and _string(self.w[a]) is not None or self.dotted(a, b)
            factory = name in _ELEMENT_FACTORIES
            self.arguments[p] = [a for a, _ in args], [b for _, b in args], merge, element, factory
        return self.arguments[p]

    def callee_name(self, q):
        """The callee's final name, one leading `_` dropped, when token q (left of a call's `(`)
        ends `name`, `x.name` or `(0,x.name)`; else None."""
        if q >= 0 and self.w[q] == ")":
            o = self.openers[q]
            q = q - 1 if self.w[o + 1 : o + 3] == ["0", ","] and self.dotted(o + 3, q) else -1
        name = self.w[q] if q >= 0 else ""
        return name.removeprefix("_") if name.isidentifier() else None

    def call_paren_of(self, a, b):
        """The `(` of the call when tokens a..b-1 are exactly `callee(…)`, with a dotted or
        parenthesised callee (`__assign(`, `Object.assign(`, `(0,n.A)(`); else None."""
        if b - a < 3 or self.w[b - 1] != ")":
            return None
        p = self.openers[b - 1]
        q = self.before_bracket(p)
        if q >= a and (self.dotted(a, q + 1) or self.w[a] == "(" and self.ends[a] == q):
            return p
        return None

    def dotted(self, a, b):
        """Whether tokens a..b-1 are an identifier or a member chain `a.b.c`."""
        return (b - a) % 2 == 1 and all(
            self.w[k].isidentifier() if (k - a) % 2 == 0 else self.w[k] == "." for k in range(a, b)
        )

    def style_value_object(self, owner):
        return owner in self.style_value_owners

    def value_key(self, g):
        """The key whose value is the object at g, when g is a whole `key:{...}` field value."""
        p = self.parents.get(g)
        if p is None or self.w[p] != "{" or self.w[g - 1] != ":":
            return None
        if g - 3 != p and self.w[g - 3] != ",":
            return None
        return _string(self.w[g - 2]) or self.w[g - 2]

    def motion_owner(self, owner):
        """Motion evidence for the object holding a `transition:{...}` (rounds 37-40): "S" when
        it is, or sits in, a Motion component's props; "W" for shared vocabulary only; else None.
        animate() is no evidence: Motion's animate options have no `transition` (round 40, B7).
        """
        # 2: the value of animate/initial/exit/while…, or of a variants entry; the props
        # around it decide the tier.
        props = self.state_props(owner)
        if props is not None:
            return self.motion_component_props(props) or "W"
        # 3: the props of a Motion component.
        if tier := self.motion_component_props(owner):
            return tier
        # 1: a sibling prop only Motion components take.
        return "W" if any(self.motion_prop(k, a, b) for k, a, b in self.items(owner)) else None

    def state_props(self, owner):
        """The props holding owner when it is a Motion state value or variants entry, else None."""
        key = self.value_key(owner)
        if key and _MOTION_STATE.fullmatch(key):
            return self.parents[owner]
        if key and self.value_key(self.parents[owner]) == "variants":
            return self.parents[self.parents[owner]]
        return None

    def motion_prop(self, key, a, b):
        if key == "layout":
            return self.w[a:b] in (["true"], ["!", "0"]) or (
                b == a + 1 and _string(self.w[a]) in _MOTION_LAYOUT
            )
        return bool(_MOTION_PROP.fullmatch(key))

    def motion_animate_callee(self, p):
        """Bare `animate(`, `motion.animate(` or the bundler's `(0,<id>.animate)(`."""
        before = self.w[max(0, p - 3) : p - 1]
        if self.w[p - 1] == "animate":
            return before[-1:] not in (["."], ["#"]) or before == ["motion", "."]
        q = self.openers.get(p - 1, p)
        return (
            q == p - 7
            and self.w[q + 1 : p - 1] == ["0", ",", self.w[q + 3], ".", "animate"]
            and _valid_receiver(self.w[q + 3])
        )

    def motion_component_props(self, owner):
        """Tier "S" for the props of motion.<tag>, m.<tag> or MotionConfig; "W" for the call form
        m.<tag>({...}), which Motion lacks and react-pose's posed.<tag>(config) shares; else None.
        """
        p = self.parents.get(owner)
        if not p or self.w[p] != "(":
            return None
        if owner == p + 1:
            receiver = self.w[max(0, p - 3) : p - 1]
            call_form = receiver in (["motion", "."], ["m", "."]) and self.w[p - 1] in _MOTION_TAGS
            return "W" if call_form else None
        component = not self.motion_animate_callee(p) and self.motion_component(p, owner)
        return "S" if component else None

    def motion_component(self, p, owner):
        # The component is the first argument; the slice stays O(1) on wide calls.
        component = self.w[p + 1 : owner] if owner - p in (3, 5) else []
        if component[-2:] == ["MotionConfig", ","]:
            return component[:-2] == [] or component[1] == "." and _valid_receiver(component[0])
        return (
            component[:2] in (["motion", "."], ["m", "."])
            and component[3:] == [","]
            and component[2] in _MOTION_TAGS
        )

    def motion_seconds(self, owner, g):
        return self.seconds(self.motion_owner(owner), g)

    def seconds(self, tier, g):
        """Tier S reads any time; tier W only when every time is below 10 (round 39, B6)."""
        if tier != "W":
            return tier == "S"
        return all(
            key not in _MOTION_TIMES or abs(self.numeric_value((a, b)) or 0) < 10
            for key, a, b in self.items(g)
        )

    def style_object_setting(self, i, key, value):
        owner = self.owners.get(i)
        if owner is not None and self.style_value_object(owner):
            end = next((b for a, b in self.fields(owner) if a == i), value + 1)
            self.css(value, end, key)
        elif (
            key == "transition"
            and self.w[self.ends[value] + 1 : self.ends[value] + 2] in ([","], ["}"], ["]"])
            and self.motion_seconds(owner, value)
        ):
            self.motion_props(value, "unknown")
        else:
            self.missed += 1

    def setting(self, i, key):
        if i in self.css_fields or not self.style_field(i):
            return
        value = i + 2
        css_assignment = self.w[max(0, i - 2) : i] == ["style", "."]
        if css_assignment:
            self.css(value, self.css_value_end(value), key)
        elif self.w[value] == "{" and key in {"transition", "animation"}:
            self.style_object_setting(i, key, value)
        else:
            owner = self.owners[i]
            self.css(value, self.css_value_end(value), key, self.overridden(owner, value, key))

    def is_scrolltrigger_create(self, i):
        trigger = i - 3 if self.w[i - 2] == "?" else i - 2
        return trigger >= 0 and self.w[trigger] == "ScrollTrigger" and self.member_dot(trigger + 1)

    def before_dot(self, dot):
        """The token left of the `.` at `dot`, past the `?` of an optional `?.`."""
        return dot - 2 if dot > 0 and self.w[dot - 1] == "?" else dot - 1

    def before_bracket(self, opening):
        """The token left of a `(` or `[`, past the `?.` of an optional call or index."""
        if opening > 1 and self.w[opening - 1] == "." and self.w[opening - 2] == "?":
            return opening - 3
        return opening - 1

    def receiver_bracket_step(self, end):
        opening = self.openers[end]
        if opening in self.line_starts:
            return None, False
        # ponytail: grouped receivers are counted, never read; add when a real site needs it.
        return self.before_bracket(opening), None

    def receiver_step(self, end):
        """One step left along a receiver chain: (next end, None), or (None, verdict) at its root.

        A name after `.`, `?.` or `#` is a member, never a keyword or root, so `obj.if(x)`
        is a call. A `(` is a call only when a step or identifier precedes it.
        """
        word = self.w[end]
        if word in (")", "]"):
            return self.receiver_bracket_step(end)
        if word[:1].isdigit():
            return None, False
        return self.receiver_member_step(end, word)

    def receiver_member_step(self, end, word):
        previous = self.w[end - 1] if end else ""
        if previous == "#":
            if end > 1 and self.w[end - 2] == ".":
                return self.before_dot(end - 2), None
            return None, False
        if previous == ".":
            return self.before_dot(end - 1), None
        # `of`, `await` and `yield` can head a group that is not a call (`for await (...)`)
        return None, word in {"this", "super"} or (
            _valid_receiver(word) and word not in _CONTEXTUAL
        )

    def accepted_receiver_chain(self, end):
        """Whether the receiver chain ending at token `end` walks back to an identifier root.

        The walk is a loop and memoised per scan, so a long chain costs each token once.
        """
        walked = []
        accepted = False
        while end >= 0:
            if end in self.chains:
                accepted = self.chains[end]
                break
            walked.append(end)
            end, verdict = self.receiver_step(end)
            if verdict is not None:
                accepted = verdict
                break
        self.chains.update(dict.fromkeys(walked, accepted))
        return accepted

    def hop_is_optional(self, nxt):
        return nxt + 1 < len(self.w) and self.w[nxt + 1] == "?"

    def chain_is_optional(self, end):
        walked = []
        optional = False
        while end >= 0:
            if end in self.optional:
                optional = self.optional[end]
                break
            walked.append(end)
            if self.w[end] in (")", "]"):
                end = self.before_bracket(self.openers[end])
                verdict = None
            else:
                end, verdict = self.receiver_step(end)
            if verdict is not None:
                break
            if self.hop_is_optional(end):
                optional = True
                break
        self.optional.update(dict.fromkeys(walked, optional))
        return optional

    def rejects_optional_bracket(self, opening):
        if self.w[opening] not in ("(", "["):
            return None
        receiver = self.before_bracket(opening)
        return self.receiver_is_skipped(opening, receiver) if receiver >= 0 else None

    def optional_receiver_step(self, opening, receiver):
        return (
            self.hop_is_optional(receiver)
            or self.w[receiver] in (")", "]")
            or _valid_receiver(self.w[receiver])
            or (
                self.w[opening] == "["
                and self.w[receiver] in {"null", "undefined", "true", "false"}
            )
            or self.w[receiver - 1] in (".", "#")
        )

    def receiver_is_skipped(self, opening, receiver):
        is_step = self.optional_receiver_step(opening, receiver)
        optional = self.hop_is_optional(receiver) or self.chain_is_optional(receiver)
        return is_step and optional and not self.accepted_receiver_chain(receiver)

    def css_receiver_skipped(self, i):
        receiver = i - 2
        return (
            receiver >= 0
            and self.w[i - 1] == "."
            and self.w[receiver] == "style"
            and self.chain_is_optional(receiver)
            and not self.accepted_receiver_chain(receiver)
        )

    def skipped_by_optional_chain(self, i):
        p = self.parents[i]
        walked = []
        while p is not None and p not in self.optional_skips:
            walked.append(p)
            p = self.parents[p]
        certainty = self.optional_skips[p] if p is not None else None
        for group in reversed(walked):
            own = self.rejects_optional_bracket(group)
            certainty = own or certainty  # any skipped ancestor withholds
            self.optional_skips[group] = certainty
        return self.optional_skips.get(self.parents[i])

    def literal_member_receiver(self, receiver):
        return not self.accepted_receiver_chain(receiver)

    def rejects_literal_member_receiver(self, i):
        receiver = (
            i - 3
            if i > 2 and self.w[i - 2 : i] == ["?", "."]
            else i - 2
            if i > 1 and self.w[i - 1] == "."
            else None
        )
        if receiver is None:
            return False
        rejected = self.literal_member_receiver(receiver)
        if rejected and self.call_paren(i) is not None:
            self.missed += 1
        return rejected

    def rejects_call_receiver(self, i, name):
        if name == "create":
            if not self.is_scrolltrigger_create(i):
                return False
            paren = self.call_paren(i)
            args = list(self.fields(paren)) if paren is not None else []
            if not args or not self.object(*args[0]):
                return False
        return self.rejects_literal_member_receiver(i)

    def rejects_receiver_call(self, i, name):
        return self.rejects_call_receiver(i, name)

    def is_call(self, i, name):
        if name in ("useScroll", "to", "from", "fromTo", "timeline", "animate", "create"):
            if self.rejects_receiver_call(i, name):
                return False
        if name == "useScroll":
            return i == 0 or self.w[i - 1] != "function"
        if name in ("to", "from", "fromTo", "timeline"):
            return i > 0 and self.w[i - 1] == "."
        if name == "create":
            return self.is_scrolltrigger_create(i)
        if name == "animate":
            return True
        return i > 0 and self.w[i - 1] == "new"

    def indirect_scroll(self, i, word):
        if not (
            word == "useScroll"
            and i >= 5
            and self.w[i - 5 : i - 2] == ["(", "0", ","]
            and self.w[i - 1 : i + 2] == [".", "useScroll", ")"]
        ):
            return None
        j = i - 6
        if not _valid_receiver(self.w[i - 2]):
            if self.call_paren(i + 1) is not None:
                self.missed += 1
            return None
        if not _grouped_expression(self.w, j):
            if self.call_paren(i + 1) is not None:
                self.missed += 1
            return None
        return self.call_paren(i + 1)

    def call_paren(self, i):
        """The `(` opening a call on word i: `name(` or the optional `name?.(`."""
        if self.w[i + 1 : i + 2] == ["("]:
            return i + 1
        return i + 3 if self.w[i + 1 : i + 4] == ["?", ".", "("] else None

    def read_css_call(self, i, key, paren):
        if paren is None:
            return
        args = list(self.fields(paren))
        if key == "assign" and i >= 2 and self.w[i - 2 : i] == ["Object", "."]:
            self.object_assign_style(args)
        elif key == "setProperty" and i >= 2 and self.w[i - 2 : i] == ["style", "."]:
            self.set_property(args)

    def read_candidate(self, i, word):
        key = _string(word) or word
        paren = self.call_paren(i)
        self.read_css_call(i, key, paren)
        if paren is not None and self.is_call(i, word):
            self.call(i, word, paren)

        elif (paren := self.indirect_scroll(i, word)) is not None:
            self.call(i, word, paren)
        elif (
            key in ("transition", "animation")
            and self.w[i + 1] in (":", "=")
            and i + 2 < len(self.w)
        ):
            self.setting(i, key)

    def run(self):
        for i, word in enumerate(self.w[:-1]):
            before = len(self.rows)
            missed_before = self.missed
            self.candidate = i
            self.read_candidate(i, word)
            if (len(self.rows) > before or self.missed > missed_before) and (
                self.skipped_by_optional_chain(i) or self.css_receiver_skipped(i)
            ):
                withheld = len(self.rows) - before
                del self.rows[before:]
                self.missed += withheld
        self.rows.sort(key=lambda r: r[4])
        self.utf16_offsets()
        return self.rows, self.missed

    def utf16_offsets(self):
        # Translate just the reported boundaries, in a single pass over the source.
        last = extra = 0
        offsets = {}
        for pos in sorted({n for row in self.rows for n in row[4:]}):
            extra += sum(ord(c) > 0xFFFF for c in self.text[last:pos])
            offsets[pos] = pos + extra
            last = pos
        for row in self.rows:
            row[4:] = [offsets[n] for n in row[4:]]


def extract(text):
    """Return (typed rows with UTF-16 half-open evidence spans, unsupported count)."""
    return _Scan(text).run()


def _worker():
    # Run as a standalone file under -I -S -B; all imports precede the descriptor limit.
    import hashlib
    import json
    import resource
    import sys

    for kind, limit in (
        (resource.RLIMIT_CORE, 0),
        (resource.RLIMIT_CPU, 1),
        (resource.RLIMIT_AS, 192 * 1024 * 1024),
        (resource.RLIMIT_FSIZE, 0),
        (resource.RLIMIT_NOFILE, 0),  # cannot open files or sockets; only stdin/out/err inherited
    ):
        # ponytail: macOS refuses address-space and data caps below what Python already maps,
        # so there memory is bounded only by MAX_SOURCE, the CPU limit and the parent's timeout.
        # Add a SIGPROF watchdog on ru_maxrss if that bound proves too loose.
        if kind == resource.RLIMIT_AS and sys.platform == "darwin":
            continue
        resource.setrlimit(kind, (limit, limit))
    source = sys.stdin.buffer.read(MAX_SOURCE + 1)
    if len(source) > MAX_SOURCE:
        return 1
    rows, missed = extract(source.decode("utf-8"))
    data = json.dumps([hashlib.sha256(source).hexdigest(), rows, missed], allow_nan=False).encode()
    if len(data) > MAX_REPLY:
        return 1
    sys.stdout.buffer.write(data)
    return 0


if __name__ == "__main__":
    # Unsupported syntax or a resource refusal is an abstention; never print the exception.
    try:
        raise SystemExit(_worker())
    except (ValueError, OSError, MemoryError):
        raise SystemExit(1) from None
