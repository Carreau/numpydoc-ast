"""Best-effort reading of numpydoc type lines."""

from __future__ import annotations

import re

from .nodes import Text, TypeSpec

_OPEN = "([{"
_CLOSE = ")]}"

_OPTIONAL = re.compile(r"optional\b\s*(?:\((?P<rest>.*)\))?$", re.I)
_DEFAULT = re.compile(
    r"(?:the\s+)?(?:by\s+)?defaults?\b(?!\s+or\b)\s*(?:is\b|to\b|[:=])?\s*(?P<value>.+)$", re.I
)
# "int (default 5)" and "int (optional)"
_PARENTHESISED = re.compile(
    r"\s*\((?P<inner>(?:optional\b|defaults?\b)[^()]*(?:\([^()]*\))?)\)$", re.I
)
_SHAPE = re.compile(r"(?:^|\s+(?:of|with)\s+|\s+)shape\s*[:=]?\s*(?P<shape>[(\[].*[)\]])$")
# "(M, N) array_like", but not "(M,) or (M, N) array_like"
_LEADING_SHAPE = re.compile(r"(?P<shape>\([^()]*\))\s+(?=[\w`{])(?!(?:or|and|if)\b)(?!.*\bor\s+\()")


def split_top_level(text: str, separator: re.Pattern[str]) -> list[tuple[int, int]]:
    """Ranges of ``text`` between separators outside brackets and quotes."""
    if not separator.search(text):
        return [(0, len(text))]
    ranges, start, depth, i = [], 0, 0, 0
    while i < len(text):
        char = text[i]
        if char in "'\"" and (i == 0 or not text[i - 1].isalnum()):
            closing = text.find(char, i + 1)
            if closing > 0:
                i = closing + 1
                continue
        if char in _OPEN:
            depth += 1
        elif char in _CLOSE:
            depth = max(depth - 1, 0)
        elif depth == 0 and (match := separator.match(text, i)):
            ranges.append((start, i))
            start = i = match.end()
            continue
        i += 1
    ranges.append((start, len(text)))
    return ranges


_COMMA = re.compile(",")
_OR = re.compile(r"\s+or\s+|\s*\|\s*")
_OR_COMMA = re.compile(r"\s*,\s*(?:or\s+)?|\s+or\s+|\s*\|\s*")


def _split(text: str, separator: re.Pattern[str]) -> list[str]:
    parts = (text[a:b].strip() for a, b in split_top_level(text, separator))
    return [part for part in parts if part]


def parse_type(source: Text) -> TypeSpec:
    # A backslash-continued line leaves runs of spaces behind.
    text = re.sub(r"\s{2,}", " ", source.value)
    optional = False
    default = shape = None
    kept: list[str] = []

    pending = _split(text, _COMMA)
    while pending:
        part = pending.pop(0)
        if match := _OPTIONAL.match(part):
            optional = True
            if match["rest"]:
                pending.insert(0, match["rest"])
        elif match := _DEFAULT.match(part):
            default = match["value"].strip()
        elif match := _PARENTHESISED.search(part):
            pending[:0] = [p for p in (part[: match.start()], match["inner"]) if p]
        else:
            if shape is None and (match := _SHAPE.search(part)):
                shape = match["shape"]
                part = part[: match.start()].strip()
            elif shape is None and not kept and (match := _LEADING_SHAPE.match(part)):
                shape = match["shape"]
                part = part[match.end() :]
            if part:
                kept.append(part)

    expression = ", ".join(kept)
    alternatives = _split(expression, _OR)
    if len(alternatives) > 1:  # "int, float or None"
        alternatives = _split(expression, _OR_COMMA)
    choices: list[str] = []
    for option in alternatives:
        if option.startswith("{") and option.endswith("}"):
            choices = _split(option[1:-1], _COMMA)
            break
    return TypeSpec(
        text=source.value,
        span=source.span,
        expression=expression,
        alternatives=tuple(alternatives),
        choices=tuple(choices),
        optional=optional,
        default=default,
        shape=shape,
    )
