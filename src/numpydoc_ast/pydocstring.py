"""Experimental: build our tree from the one of pydocstring, a parser written in Rust.

Only what the linter reads is filled in: headings, parameters, free text and
underline lengths. See https://github.com/ryumasai/pydocstring.
"""

from __future__ import annotations

from bisect import bisect_right

import pydocstring as rust

from ._types import parse_type
from .nodes import (
    Block,
    Diagnostic,
    Docstring,
    Line,
    Parameter,
    ParameterSection,
    Position,
    Section,
    Span,
    Text,
    TypeSpec,
)
from .parser import KNOWN_SECTIONS, NAMED_SECTIONS, TYPED_SECTIONS, canonical_name


def parse(text: str) -> Docstring:
    """Parse a docstring as written in the source."""
    return _Converter(text).convert()


class _Converter:
    def __init__(self, text: str) -> None:
        self.document = rust.Document(rust.parse_numpy(text))
        self.lines = text.split("\n")
        self.ascii = text.isascii()
        #: Where each line starts, in UTF-8 bytes.
        self.starts = [0]
        for line in self.lines:
            size = len(line) if self.ascii else len(line.encode())
            self.starts.append(self.starts[-1] + size + 1)

    def position(self, offset: int) -> Position:
        row = bisect_right(self.starts, offset) - 1
        column = offset - self.starts[row]
        if not self.ascii:
            column = len(self.lines[row].encode()[:column].decode())
        return Position(row, column)

    def text(self, row: int, start: int, end: int) -> Text:
        return Text(self.lines[row][start:end], Span(Position(row, start), Position(row, end)))

    def block(self, start: int, end: int) -> Block:
        """Whole lines, without their common indentation."""
        rows = [(row, self.lines[row].rstrip()) for row in range(start, end)]
        margin = min((len(t) - len(t.lstrip()) for row, t in rows if t and row), default=0)
        return Block(
            tuple(
                Line(text[margin:], row, margin) if row else Line(text.lstrip(), 0, _indent(text))
                for row, text in rows
            )
        )

    def convert(self) -> Docstring:
        diagnostics = []
        headings = []
        for section in self.document.sections:
            header = section.syntax.find_node(rust.SyntaxKind.SECTION_HEADER)
            assert header is not None
            name = header.find_token(rust.SyntaxKind.NAME)
            underline = header.find_token(rust.SyntaxKind.UNDERLINE)
            if name is None or underline is None:
                continue
            title = self.fragment(name.range)
            below = self.fragment(underline.range)
            row = title.span.start.line
            # numpydoc does not see a heading that directly follows text.
            if row and self.lines[row - 1].strip():
                continue
            headings.append((section, title, below))
            actual, expected = len(below.value), len(title.value)
            if actual >= 3 and actual != expected:
                message = (
                    f"The underline of {title.value!r} has {actual} characters "
                    f"instead of {expected}"
                )
                span = Span(title.span.start, below.span.end)
                diagnostics.append(Diagnostic("underline-length", "warning", message, span))
        ends = [title.span.start.line for _, title, _ in headings] + [len(self.lines)]
        return Docstring(
            signatures=(),
            summary=self.block(0, ends[0]),
            extended_summary=Block(),
            deprecated=None,
            sections=tuple(self.section(*parts, end) for parts, end in zip(headings, ends[1:])),
            diagnostics=tuple(diagnostics),
        )

    def fragment(self, range_: rust.TextRange) -> Text:
        """A node that is on a single line."""
        row, start = self.position(range_.start)
        return self.text(row, start, self.position(range_.end).column)

    def section(self, section: rust.Section, title: Text, underline: Text, end: int) -> Section:
        name = canonical_name(title.value)
        content = self.block(underline.span.start.line + 1, end)
        known = name in KNOWN_SECTIONS
        if name not in NAMED_SECTIONS and name not in TYPED_SECTIONS:
            return Section(name, title, underline, content, known)
        items = tuple(map(self.parameter, section.entries))
        return ParameterSection(name, title, underline, content, known, items)

    def parameter(self, entry: rust.Entry) -> Parameter:
        row, start = self.position(entry.range.start)
        end = len(self.lines[row].rstrip())
        header = self.text(row, start, end)
        type_: TypeSpec | None = None
        names = tuple(self.fragment(name.range) for name in entry.names)
        colon = entry.syntax.find_token(rust.SyntaxKind.COLON)
        if colon is not None:
            at = self.position(colon.range.start).column
            if at > start and not self.lines[row][at - 1].isspace():
                # Our linter reports "x: int", which numpydoc takes for a name.
                names = (header,)
            elif rest := self.lines[row][at + 1 : end].lstrip():
                type_ = parse_type(self.text(row, end - len(rest), end))
        return Parameter(header, names, type_, Block())


def _indent(text: str) -> int:
    return len(text) - len(text.lstrip())
