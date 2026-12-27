"""A line-based recursive-descent parser for numpydoc docstrings.

The format is decided by lines: a paragraph start followed by a matching
underline opens a section, and indentation separates an entry from its
description.  Text inside descriptions is left as reStructuredText.
"""

from __future__ import annotations

import difflib
import inspect
import re
from collections.abc import Iterable, Sequence
from typing import Any

from ._types import parse_type, split_top_level
from .nodes import (
    Block,
    Citation,
    CodeExample,
    Deprecation,
    Diagnostic,
    Docstring,
    ExamplesSection,
    IndexSection,
    Line,
    Parameter,
    ParameterSection,
    Position,
    Prose,
    Reference,
    ReferencesSection,
    Section,
    SeeAlsoItem,
    SeeAlsoSection,
    Span,
    Text,
)

NAMED_SECTIONS = ("Parameters", "Other Parameters", "Attributes", "Methods")
#: Sections where a lone word is a type, not a name.
TYPED_SECTIONS = ("Returns", "Yields", "Receives", "Raises", "Warns")
TEXT_SECTIONS = ("Warnings", "Notes")
KNOWN_SECTIONS = (
    *NAMED_SECTIONS,
    *TYPED_SECTIONS,
    *TEXT_SECTIONS,
    "See Also",
    "References",
    "Examples",
)

_SIGNATURE = re.compile(r"([\w., ]+=)?\s*[\w.]+\(.*\)$")
_COMMA = re.compile(",")
_MISSING_SPACE = re.compile(r"\*{0,2}\w+(\s*,\s*\*{0,2}\w+)*: ")
_REFERENCE = re.compile(
    r":(?P<role>(?:py:)?\w+):`(?P<target>(?:~\w+\.)?[a-zA-Z0-9_.-]+)`|(?P<plain>[a-zA-Z0-9_.-]+)"
)
_NEXT = re.compile(r",\s+")
_SEE_ALSO_TAIL = re.compile(r"(?P<trailing>[,.])?(?:\s*:(?:\s+(?P<description>\S.*))?)?\s*$")
_CITATION = re.compile(r"\.\.\s+\[(?P<label>[^\]]+)\]")
_DEPRECATED = re.compile(r"\.\.\s+deprecated::")


def parse(text: str, *, cleaned: bool = False) -> Docstring:
    """Parse a docstring.

    Parameters
    ----------
    text : str
        The docstring, either as written in the source, where the first line
        is not indented like the others, or already cleaned.
    cleaned : bool, default False
        Set this when indentation was already removed, for example by
        `inspect.getdoc`, so that the first line counts like any other.

    Returns
    -------
    Docstring
        The tree.  Problems are listed in its ``diagnostics``.
    """
    lines = [Line(line.removesuffix("\r"), row) for row, line in enumerate(text.split("\n"))]
    if cleaned:
        lines = _dedent(lines)
    else:
        lines = [lines[0].drop(lines[0].indent), *_dedent(lines[1:])]
    return _Parser(lines).parse()


def parse_object(obj: Any) -> Docstring:
    """Parse the docstring of a live object, following inheritance."""
    return parse(inspect.getdoc(obj) or "", cleaned=True)


def _dedent(lines: Iterable[Line]) -> list[Line]:
    lines = list(lines)
    # The common prefix of all lines is that of the smallest and the largest.
    texts = [ln.text for ln in lines if not ln.blank]
    if not texts:
        margin = 0
    else:
        first, last = min(texts), max(texts)
        margin = len(first) - len(first.lstrip())
        while not last.startswith(first[:margin]):
            margin -= 1
    if margin == 0:
        # Most calls: nothing to remove except the content of blank lines.
        return [Line("", ln.row, ln.column) if ln.text.isspace() else ln for ln in lines]
    return [
        Line("", ln.row, ln.column)
        if ln.blank
        else Line(ln.text[margin:], ln.row, ln.column + margin)
        for ln in lines
    ]


def _trim(lines: Sequence[Line]) -> Sequence[Line]:
    """Remove leading and trailing blank lines."""
    start, end = 0, len(lines)
    while start < end and lines[start].blank:
        start += 1
    while end > start and lines[end - 1].blank:
        end -= 1
    return lines[start:end]


def _block(lines: Iterable[Line]) -> Block:
    return Block(tuple(_trim(_dedent(lines))))


def canonical_name(title: str) -> str:
    return " ".join(word.capitalize() for word in title.split())


class _Parser:
    def __init__(self, lines: list[Line]) -> None:
        self.lines = lines
        self.diagnostics: list[Diagnostic] = []
        self.checked_underlines: set[int] = set()

    def report(self, code: str, severity: str, message: str, span: Span) -> None:
        self.diagnostics.append(Diagnostic(code, severity, message, span))

    def parse(self) -> Docstring:
        row = self._skip_blank(0)
        signatures, summary, row = self._parse_opening(row)
        extended = Block()
        if row < len(self.lines) and not self._starts_section(row):
            lines, row = self._read_chunk(row)
            extended = _block(lines)

        chunks = []
        while row < len(self.lines):
            lines, row = self._read_chunk(row)
            chunks.append(_dedent(lines))

        sections = tuple(self._parse_section(chunk) for chunk in chunks)
        self._check_sections(sections)
        return Docstring(
            signatures=signatures,
            summary=summary,
            extended_summary=extended,
            deprecated=_find_deprecation(summary) or _find_deprecation(extended),
            sections=sections,
            diagnostics=tuple(self.diagnostics),
        )

    # Splitting into sections

    def _skip_blank(self, row: int) -> int:
        while row < len(self.lines) and self.lines[row].blank:
            row += 1
        return row

    def _paragraph_end(self, row: int) -> int:
        while row < len(self.lines) and not self.lines[row].blank:
            row += 1
        return row

    def _starts_section(self, row: int) -> bool:
        """Whether the paragraph starting at ``row`` opens a section."""
        title = self.lines[row].stripped()
        if title.value.startswith(".. index::"):
            return True
        if row + 1 == len(self.lines):
            return False
        underline = self.lines[row + 1].stripped()
        if set(underline.value) not in ({"-"}, {"="}):
            return False
        actual, expected = len(underline.value), len(title.value)
        if actual >= 3 and actual != expected and row not in self.checked_underlines:
            self.checked_underlines.add(row)
            self.report(
                "underline-length",
                "warning",
                f"The underline of {title.value!r} has {actual} characters instead of {expected}",
                Span(title.span.start, underline.span.end),
            )
        return actual >= expected

    def _read_chunk(self, row: int) -> tuple[list[Line], int]:
        """Read from ``row`` up to the next section.

        A literal block may show a docstring as an example, so headings inside
        one do not count.
        """
        start = row
        end = row = self._paragraph_end(row)
        while True:
            last = self.lines[end - 1]
            if last.text.rstrip().endswith("::"):
                row = self._skip_blank(end)
                while row < len(self.lines) and (
                    self.lines[row].blank or self.lines[row].indent > last.indent
                ):
                    if not self.lines[row].blank:
                        end = row + 1
                    row += 1
            row = self._skip_blank(end)
            if row == len(self.lines) or self._starts_section(row):
                return self.lines[start:end], row
            end = self._paragraph_end(row)

    def _parse_opening(self, row: int) -> tuple[tuple[Block, ...], Block, int]:
        """Read any signatures, then the summary paragraph."""
        signatures: list[Block] = []
        while row < len(self.lines) and not self._starts_section(row):
            end = self._paragraph_end(row)
            paragraph = Block(tuple(self.lines[row:end]))
            row = self._skip_blank(end)
            if not _SIGNATURE.match(" ".join(ln.text.strip() for ln in paragraph.lines)):
                return tuple(signatures), paragraph, row
            signatures.append(paragraph)
        return tuple(signatures), Block(), row

    # Sections

    def _parse_section(self, lines: list[Line]) -> Section:
        title = lines[0].stripped()
        if title.value.startswith(".. index::"):
            return _parse_index(title, lines)
        name = canonical_name(title.value)
        content = tuple(_trim(lines[2:]))
        common: dict[str, Any] = {
            "name": name,
            "title": title,
            "underline": lines[1].stripped(),
            "content": Block(content),
            "known": name in KNOWN_SECTIONS,
        }
        if name in NAMED_SECTIONS or name in TYPED_SECTIONS:
            items = self._parse_parameters(content, typed=name in TYPED_SECTIONS)
            return ParameterSection(**common, items=items)
        if name == "See Also":
            return SeeAlsoSection(**common, items=self._parse_see_also(content))
        if name == "References":
            return ReferencesSection(**common, items=_parse_citations(content))
        if name == "Examples":
            return ExamplesSection(**common, items=_parse_examples(content))
        return Section(**common)

    def _parse_parameters(self, lines: Sequence[Line], typed: bool) -> tuple[Parameter, ...]:
        return tuple(
            self._parse_parameter(header, body, typed) for header, body in _entries(_dedent(lines))
        )

    def _parse_parameter(self, line: Line, body: list[Line], typed: bool) -> Parameter:
        header = line.stripped()
        text = line.text.rstrip()
        names, colon, _ = text.partition(" : ")
        type_: Text | None = None
        if colon:
            type_ = line.slice(len(names) + 3, len(text))
        else:
            names = text.removesuffix(" :")
            if typed:
                type_ = line.slice(0, len(names))
                names = ""
            elif _MISSING_SPACE.match(header.value):
                self.report(
                    "missing-space-before-colon",
                    "warning",
                    f"Parameter {header.value!r} has no space before the colon",
                    header.span,
                )
        parts = [line.slice(a, b) for a, b in split_top_level(names, _COMMA)]
        return Parameter(
            header=header,
            names=tuple(name for name in parts if name.value),
            type=parse_type(type_) if type_ and type_.value else None,
            description=_block(body),
        )

    def _parse_see_also(self, lines: Sequence[Line]) -> tuple[SeeAlsoItem, ...]:
        items = []
        for line, body in _entries(_dedent(lines)):
            references, tail = _parse_references(line)
            if tail is None:
                self.report(
                    "invalid-see-also",
                    "error",
                    f"Error parsing See Also entry {line.text!r}",
                    line.stripped().span,
                )
                continue
            if tail["trailing"] and tail["description"]:
                self.report(
                    "see-also-punctuation",
                    "warning",
                    "Unexpected comma or period after function list at index "
                    f'{tail.end("trailing")} of line "{line.text}"',
                    line.stripped().span,
                )
            description = list(_block(body).lines)
            if tail["description"]:
                first = line.slice(*tail.span("description"))
                description.insert(0, Line(first.value, line.row, first.span.start.column))
            items.append(SeeAlsoItem(references, Block(tuple(description))))
        return tuple(items)

    def _check_sections(self, sections: Sequence[Section]) -> None:
        seen = set()
        for section in sections:
            if not section.known:
                close = difflib.get_close_matches(section.name, KNOWN_SECTIONS, 1, 0.8)
                hint = f", did you mean {close[0]!r}?" if close else ""
                self.report(
                    "unknown-section",
                    "warning",
                    f"Unknown section {section.name!r}{hint}",
                    section.title.span,
                )
            if section.name in seen:
                self.report(
                    "duplicate-section",
                    "error",
                    f"The section {section.name!r} appears twice",
                    section.title.span,
                )
            seen.add(section.name)
            if section.name == "Receives" and not any(s.name == "Yields" for s in sections):
                self.report(
                    "receives-without-yields",
                    "error",
                    "A 'Receives' section needs a 'Yields' section",
                    section.title.span,
                )


def _entries(lines: Sequence[Line]) -> list[tuple[Line, list[Line]]]:
    """Group each unindented line with the indented lines below it."""
    entries: list[tuple[Line, list[Line]]] = []
    for line in _trim(lines):
        if entries and (line.blank or line.indent):
            entries[-1][1].append(line)
        else:
            entries.append((line, []))
    return entries


def _parse_references(line: Line) -> tuple[tuple[Reference, ...], re.Match[str] | None]:
    """Read ``name, :role:`name```; the match covers the rest of the line."""
    references = []
    at = line.indent
    while match := _REFERENCE.match(line.text, at):
        span = Span(
            Position(line.row, line.column + match.start()),
            Position(line.row, line.column + match.end()),
        )
        name = match["plain"] or match["target"]
        references.append(Reference(name, match["role"], span))
        at = match.end()
        comma = _NEXT.match(line.text, at)
        if comma is None or not _REFERENCE.match(line.text, comma.end()):
            return tuple(references), _SEE_ALSO_TAIL.match(line.text, at)
        at = comma.end()
    return (), None


def _parse_index(title: Text, lines: Sequence[Line]) -> IndexSection:
    entries = []
    for line in lines[1:]:
        _, *fields = line.text.split(":")
        if len(fields) >= 2:
            entries.append((fields[0], tuple(v.strip() for v in fields[1].split(","))))
    return IndexSection(
        name="index",
        title=title,
        underline=None,
        content=Block(tuple(_trim(lines[1:]))),
        known=True,
        default=title.value.split("::")[1].split(",")[0].strip(),
        entries=tuple(entries),
    )


def _parse_citations(lines: Sequence[Line]) -> tuple[Citation, ...]:
    citations = []
    for line, body in _entries(_dedent(lines)):
        if match := _CITATION.match(line.text):
            first = line.slice(match.end(), len(line.text))
            rest = list(_dedent(body))
            if first.value:
                rest.insert(0, Line(first.value, line.row, first.span.start.column))
            citations.append(Citation(line.slice(*match.span("label")), Block(tuple(_trim(rest)))))
    return tuple(citations)


def _parse_examples(lines: Sequence[Line]) -> tuple[Prose | CodeExample, ...]:
    items: list[Prose | CodeExample] = []
    prose: list[Line] = []

    def flush() -> None:
        if body := _trim(prose):
            items.append(Prose(Block(tuple(body))))
        prose.clear()

    i = 0
    while i < len(lines):
        line = lines[i]
        if not _has_prompt(line, ">>>"):
            prose.append(line)
            i += 1
            continue
        flush()
        source = [_drop_prompt(line)]
        i += 1
        while i < len(lines) and _has_prompt(lines[i], "..."):
            source.append(_drop_prompt(lines[i]))
            i += 1
        output = []
        while i < len(lines) and not lines[i].blank and not _has_prompt(lines[i], ">>>"):
            output.append(lines[i])
            i += 1
        items.append(CodeExample(Block(tuple(source)), Block(tuple(_dedent(output)))))
    flush()
    return tuple(items)


def _has_prompt(line: Line, prompt: str) -> bool:
    text = line.text.strip()
    return text == prompt or text.startswith(prompt + " ")


def _drop_prompt(line: Line) -> Line:
    return line.drop(min(line.indent + 4, len(line.text)))


def _find_deprecation(block: Block) -> Deprecation | None:
    for i, line in enumerate(block.lines):
        if match := _DEPRECATED.match(line.text.lstrip()):
            end = i + 1
            while end < len(block.lines) and (
                block.lines[end].blank or block.lines[end].indent > line.indent
            ):
                end += 1
            version = line.slice(line.indent + match.end(), len(line.text))
            return Deprecation(version, _block(block.lines[i + 1 : end]))
    return None
